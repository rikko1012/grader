"""Bridge verified provider inventory and the slower member snapshot.

Both views use the same files. A signed-in read never calls a provider,
opens a history store or computes a prediction. A different quote is ALWAYS
a quote-only row until the regular producer supplies an exact join.
"""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import threading

from . import member as m

SWITCH = "SCOUT_NEWSPORT_CURRENT_QUOTES"
_LOCKS = {sport: threading.Lock() for sport in m.NEW_SPORTS}
_CACHE = {}


def _stamp(path):
    try:
        st = path.stat()
        if st.st_size <= m.OFFER_FILE_MAX_BYTES:
            return st.st_ino, st.st_mtime_ns, st.st_size
    except OSError:
        pass
    return None


def _capture(path, sport, platform, now, base_at, *, repair=False):
    """Only atomic, complete collector responses may supersede a member feed.
    An explicit empty array retracts a slate. Missing or invalid never does.
    """
    try:
        with path.open("rb") as f:
            raw = f.read(m.OFFER_FILE_MAX_BYTES + 1)
        if len(raw) > m.OFFER_FILE_MAX_BYTES:
            return None
        doc = json.loads(raw)
        offers = doc["offers"]
        at = m._instant(doc["built_at"])
        if (doc["sport"] != sport or doc.get("inventory_v") != 1 or doc["platform"] != platform
                or not isinstance(offers, list) or len(offers) > m.OFFER_ROWS_MAX
                or type(doc.get("received")) is not int or doc["received"] < len(offers)
                or doc["inventory_rows"] != len(offers)
                or not 0 <= (now - at).total_seconds() < m.QUOTE_MAX_AGE_S
                or (base_at and (at < m._instant(base_at) if repair else at <= m._instant(base_at)))):
            return None
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return None
    current, conflicts = {}, set()
    for o in offers:
        try:
            if (not isinstance(o, dict) or not m._offer_ok(sport, platform, o, now, {})
                    or not m._num(o.get("line"))
                    or not all(isinstance(o.get(k), str) and o[k].startswith(sport + ":")
                               for k in ("event_id", "player_id"))
                    or not all(isinstance(o.get(k), str) and o[k] for k in ("stat", "scope", "player"))
                    or not all(isinstance(side, dict) for side in o["sides"].values())
                    or m._instant(o["observed_at"]) != at):
                continue
            rid = m.row_id(sport, platform, o["offer_id"])
            if rid in current and current[rid] != o:
                conflicts.add(rid)
            current[rid] = o
        except (ValueError, TypeError, KeyError, OverflowError):
            continue
    for rid in conflicts:
        current.pop(rid, None)
    return at, current


def _reconcile(sport, rid, offer, previous, lock, now):
    """Renew the *quote* clock only on an exact match. All independent
    limits, including an earlier verified event lock, remain binding.
    """
    seen = m._instant(offer["observed_at"])
    expiry = min(m._instant(offer["start"]), seen + timedelta(seconds=m.QUOTE_MAX_AGE_S))
    if lock is not None:
        expiry = min(expiry, lock)
    if expiry <= now:
        return None
    if previous and all(previous["offer"].get(k) == offer.get(k) for k in m.OFFER_KEYS if k != "observed_at"):
        field = "join" if "forecast" in previous else "quote"
        info = dict(previous[field])
        old_seen = m._instant(previous["offer"]["observed_at"])
        prior_expiry = m._instant(info["expires_at"])
        # A shorter lifetime is never extended by an offer refresh.
        limit = expiry
        if prior_expiry < old_seen + timedelta(seconds=m.QUOTE_MAX_AGE_S):
            limit = min(limit, prior_expiry)
        if field == "join":
            confirmed = m._instant(info["forecast_confirmed_at"])
            source = m._instant(info["source_checked_at"])
            limit = min(limit, confirmed + timedelta(seconds=m.FORECAST_MAX_AGE_S),
                        source + timedelta(seconds=m.SOURCE_MAX_AGE_S))
            if max(source, confirmed) > now:
                return None
            info.update(quote_observed_at=offer["observed_at"],
                        quote_age_s=round((now-seen).total_seconds(), 1),
                        forecast_age_s=round((now-confirmed).total_seconds(), 1),
                        source_age_s=round((now-source).total_seconds(), 1))
        else:
            info.update(observed_at=offer["observed_at"], age_s=round((now-seen).total_seconds(), 1))
        if old_seen <= seen and now < limit:
            info.update(expires_at=m._iso(limit), evaluated_at=m._iso(now))
            return {**previous, "offer": dict(previous["offer"], observed_at=offer["observed_at"]), field: info}
    row = m._bare_row(sport, rid, offer, now, pending=True)
    row["quote"]["expires_at"] = m._iso(expiry)
    if lock is not None and lock < m._instant(offer["start"]):
        row["source_lock"] = m._iso(lock)
    return row


def _combine(sport, base, prior, captures, now):
    feeds = dict(base.get("feeds", {})) if base else {}
    old = {r["row_id"]: r for r in base["rows"]} if base else {}
    rows = [r for r in old.values() if r["offer"]["platform"] not in captures]
    locks = {}
    # Even an expired analysis can only shorten the time a quote is visible.
    for r in (prior or {}).get("rows", ()):
        if r.get("source_lock"):
            o = r["offer"]
            k = (o["platform"], o["event_id"])
            lock = m._instant(r["source_lock"])
            locks[k] = min(locks.get(k, lock), lock)
    latest = max(at for at, _ in captures.values())
    if base:
        latest = max(latest, m._instant(base["built_at"]))
    if not 0 <= (now-latest).total_seconds() <= m.SNAPSHOT_MAX_AGE_S:
        return None
    for p, (at, inventory) in captures.items():
        feeds[p] = {"state": "ok", "at": m._iso(at)}
        for rid, o in inventory.items():
            try:
                row = _reconcile(sport, rid, o, old.get(rid), locks.get((p, o["event_id"])), now)
            except (KeyError, ValueError, TypeError, OverflowError):
                continue
            if row:
                rows.append(row)
    rows.sort(key=lambda r: (r["offer"]["start"], r["offer"]["platform"], str(r["offer"]["offer_id"])))
    counts = dict((base or {}).get("counts", {}))
    doc = {**(base or {}), "sport": sport, "schema": m.SCHEMA, "version": m.VERSION,
           "built_at": m._iso(latest), "expires_at": m._iso(latest + timedelta(seconds=m.SNAPSHOT_MAX_AGE_S)),
           "analysis_at": (base or {}).get("built_at"), "feeds": feeds, "rows": rows, "counts": counts}
    m.fit_rows(doc, m.MAX_ROWS, m.MAX_BYTES)
    counts.update(rows=len(rows), rows_joined=sum("forecast" in r for r in rows),
                  awaiting_analysis=sum(r.get("quote", {}).get("missing_reason") == "refresh_pending" for r in rows))
    return doc


def current(root, sport, env, now=None):
    now = m._instant(now) if now is not None else datetime.now(timezone.utc)
    if env.get(SWITCH, "1") == "0" or not m.snapshot_on(env):
        return m.read_snapshot(root, sport, now)
    directory = Path(root) / sport
    with _LOCKS[sport]:
        prior = m._load_snapshot(root, sport)
        base = prior if m._fresh(prior, now) else None
        stamps = tuple((p, name, _stamp(directory / name)) for p, name in m.SNAPSHOTS)
        key = (str(directory), bool(base), stamps)
        cached = _CACHE.get(sport)
        if cached and cached[0] == key and cached[1] is prior and m._fresh(cached[2], now):
            return cached[2]
        feeds = base.get("feeds", {}) if base else {}
        # A worker can finish a partial slate from the same quote file.
        # Reconcile that exact inventory too. Older captures never qualify.
        gap = (base or {}).get("counts") or {}
        repair = any(gap.get(k) for k in ("withheld_transient", "not_examined_budget", "over_byte_cap"))
        captures = {}
        for p, name, stamp in stamps:
            if stamp:
                source = feeds.get(p) or {}
                capture = _capture(directory/name, sport, p, now, source.get("at") if source.get("state") == "ok" else None,
                                   repair=repair)
                if capture is not None:
                    captures[p] = capture
        result = _combine(sport, base, prior, captures, now) if captures else base
        if result:
            _CACHE[sport] = (key, prior, result)
        else:
            _CACHE.pop(sport, None)
        return result
