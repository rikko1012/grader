"""Bridge verified provider inventory and the slower member snapshot.

Both views use the same files. A signed-in read never calls a provider,
opens a history store or computes a prediction. A different quote is ALWAYS
a non-actionable row until the regular producer supplies an exact join.
"""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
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


def _capture(path, sport, platform, now, base_at, *, repair=False, price_sources=None, through=None):
    """Only atomic, complete collector responses may supersede a member feed.
    An explicit empty array retracts a slate. Missing or invalid never does.
    """
    try:
        with path.open("rb") as f:
            raw = f.read(m.OFFER_FILE_MAX_BYTES + 1)
        if len(raw) > m.OFFER_FILE_MAX_BYTES:
            return None
        evidence = False
        if through is not None and sport == "nhl" and platform == "prizepicks":
            from . import nhl_full_witness
            doc, evidence = nhl_full_witness.decode_current(raw)
        else:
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
    if price_sources is not None:
        price_sources[platform] = doc.get("research_prices")
        if sport == "nhl" and platform == "prizepicks" and isinstance(price_sources[platform], dict):
            import hashlib
            if evidence:
                # Keep the unmodified inventory for a possible two-update
                # check. No second read or decode, no private data on the wire.
                through.update(doc=doc, size=len(raw))
                price_sources[platform] = dict(price_sources[platform])
            price_sources[platform]["_nhl_capture"] = hashlib.sha256(raw).hexdigest()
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
    if (previous and previous["offer"].get("pair") == offer.get("pair")
            and all(previous["offer"].get(k) == offer.get(k) for k in m.OFFER_KEYS if k != "observed_at")):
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
            renewed = {**previous, "offer": dict(previous["offer"], observed_at=offer["observed_at"]), field: info}
            if "workload" in renewed:
                # A current line can outlive one snapshot. Its optional point
                # was bound to ALL old fields, including the quote clock.
                # Check the original first. Never bless a damaged point by
                # recomputing its digest, nor loosen the reader's checks.
                from history_point import rate_projection
                point = renewed.pop("workload")
                if (field == "join" and sport in rate_projection.LIMITS
                        and previous["row_id"] == rid and old_seen <= seen <= now
                        and rate_projection.checked(previous, sport)
                        and rate_projection.supported(renewed)):
                    renewed["workload"] = [point[0], rate_projection.seal(renewed, point[0])]
            return renewed
    row = m._bare_row(sport, rid, offer, now, pending=True)
    row["quote"]["expires_at"] = m._iso(expiry)
    if lock is not None and lock < m._instant(offer["start"]):
        row["source_lock"] = m._iso(lock)
    return row


def _relist_key(row, sport):
    offer = row.get("offer") or {}
    # A display name is never a fallback for a missing provider identifier.
    keys = tuple(offer.get(k) for k in ("platform", "event_id", "player_id", "stat", "scope"))
    if (all(isinstance(k, str) and k for k in keys) and keys[0] == "underdog"
            and (keys[-1] == "full_game" or sport == "cfb" and keys[-1] in ("first_half", "q1"))):
        return keys


def _unique(rows, sport):
    index = {}
    for row in rows:
        key = _relist_key(row, sport)
        if key:
            index[key] = None if key in index else row
    return index


def _relisted(doc, old, pending, sport):
    """A line move may retire one ID and create another. No sibling or alternate may compete."""
    if (doc["counts"].get("over_row_cap") or doc["counts"].get("over_byte_cap")
            or not any(r["row_id"] not in old and _relist_key(r, sport) for r in pending)):
        return {}
    prior = _unique(old.values(), sport)
    current = _unique(doc["rows"], sport)
    live = {r["row_id"] for r in doc["rows"]}
    found = {}
    for row in pending:
        k = _relist_key(row, sport)
        before = prior.get(k)
        if (row["row_id"] not in old and before and current.get(k) is row and before["row_id"] not in live):
            found[row["row_id"]] = before
    return found


def _retired(old, row, now):
    a, b = old["offer"], row["offer"]
    if (a["platform"] != "underdog" or a["scope"] != "full_game" or a["variant"] != "standard"
            or a["stat"] not in ("shots_on_goal", "points", "goals", "assists", "blocked_shots", "plus_minus")
            or a["role"] not in ("C", "LW", "RW", "D") or not a["label"] or not a["player"]
            or a["line"] == b["line"] or a["revision"] == b["revision"] or a["offer_id"] == b["offer_id"]
            or not re.fullmatch(r"nhl:underdog:[1-9][0-9]*", a["event_id"])
            or not re.fullmatch(r"nhl:underdog:[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", a["player_id"])
            or not a["team"] or not a["opponent"] or a["team"] == a["opponent"]
            or len(a["teams"]) != 2 or set(a["teams"]) != {a["team"], a["opponent"]}
            or a["match"] != " @ ".join(a["teams"])
            or any(r["row_id"] != m.row_id("nhl", "underdog", r["offer"]["offer_id"])
                   or not m._offer_ok("nhl", "underdog", r["offer"], now, {}) for r in (old, row))):
        return False
    if "forecast" in old:
        identity = old["identity"]
        if (identity["source"] != "nhl" or not identity.get("proof_sha256")
                or old["join"]["quote_observed_at"] != a["observed_at"]
                or not 0 <= (now - m._instant(identity["checked_at"])).total_seconds() < m.SOURCE_MAX_AGE_S):
            return False
    else:
        identity = old["link"]
        if old["quote"]["observed_at"] != a["observed_at"]:
            return False
    return all(re.fullmatch(r"nhl:nhl:[1-9][0-9]*", identity[k]) for k in ("player_id", "event_id"))


def _cfb_retired(doc, previous, row, now):
    """Retired, still-live ESPN-backed CFB evidence and an exact fresh replacement."""
    from . import splits, ud_periods
    a, b = previous["offer"], row["offer"]
    feed = doc["feeds"]["underdog"]
    analysis = m._instant(doc["analysis_at"])
    published = m._instant(doc["source"]["last_success"])
    uuid = r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}"
    if (feed["state"] != "ok" or m._instant(feed["at"]) != m._instant(b["observed_at"])
            or not published <= analysis < m._instant(b["observed_at"]) <= now
            or (now-published).total_seconds() >= m.SOURCE_MAX_AGE_S
            or any(doc["counts"].get(k) for k in ("duplicate_conflict", "not_examined_budget", "prices_underdog_missing",
                                                 "prices_underdog_changed", "prices_underdog_extra", "prices_underdog_unexamined"))
            or any(x.get("pair") or x.get("variant") != "standard" or not re.fullmatch(uuid, x["offer_id"])
                   or not m._offer_ok("cfb", "underdog", x, now, {}) for x in (a,b))
            or any(x["row_id"] != m.row_id("cfb", "underdog", x["offer"]["offer_id"]) for x in (previous,row))
            or a["line"] == b["line"] or a["revision"] == b["revision"] or a["offer_id"] == b["offer_id"]
            or not re.fullmatch(r"cfb:underdog:[1-9][0-9]*", a["event_id"])
            or not re.fullmatch("cfb:underdog:" + uuid, a["player_id"])
            or not all(a.get(k) for k in ("team","opponent","team_name","opponent_name","player","label"))
            or a["team"] == a["opponent"] or len(a["teams"]) != 2 or set(a["teams"]) != {a["team"],a["opponent"]}
            or a["match"] != " @ ".join(a["teams"]) or " + " in a["player"]
            or a["role"] not in ("QB","WR","RB","TE","K")
            or row.get("link") or row.get("research_log") or row.get("forecast")
            or row["quote"]["missing_reason"] != "refresh_pending" or row["quote"]["observed_at"] != b["observed_at"]):
        return False
    label = {"full_game":"", "q1":"1Q ", "first_half":"1H "}[a["scope"]]
    split = (a["scope"], a["stat"]) in splits.KEYS["cfb"]
    if (not a["label"].startswith(label) or ud_periods._TITLES["cfb"].get(a["label"][len(label):]) != a["stat"]
            or (not split and a["scope"] != "full_game")):
        return False
    if "forecast" in previous:
        proof, info = previous["identity"], previous["join"]
        if (split or proof["source"] != "espn" or not proof["proof_sha256"] or info["quote_observed_at"] != a["observed_at"]
                or not 0 <= (now-m._instant(proof["checked_at"])).total_seconds() < m.SOURCE_MAX_AGE_S):
            return False
    else:
        proof, info = previous["research_log"], previous["quote"]
        if (info["observed_at"] != a["observed_at"] or proof.get("history_at") or previous.get("pair_log")
                or split != (proof.get("verified_splits") is True)):
            return False
    return (m._instant(info["evaluated_at"]) == analysis and
            all(re.fullmatch(r"cfb:espn:[1-9][0-9]*", proof[k]) for k in ("event_id","player_id")))


def _past(sport, row, previous, now, *, relisted=False, doc=None):
    """Copy completed game values only. A repriced row is never an exact forecast.

    The caller has already built a fresh, non-actionable quote and retained
    earlier event locks. Do not carry a point, tally, map pick, probability,
    identity proof, grade, availability, stake or source time over to that row.
    """
    if not previous or previous.get("inferred_roster") or row.get("source_lock"):
        return
    old, o = previous["offer"], row["offer"]
    if relisted:
        if sport == "cfb":
            if not doc or not _cfb_retired(doc, previous, row, now):
                return
        elif sport != "nhl" or not _retired(previous, row, now):
            return
    if (old["sport"] != sport or o["sport"] != sport
            or (not relisted and row["row_id"] != previous["row_id"]) or previous.get("source_lock")
            or any(old.get(k) != o.get(k) for k in m.OFFER_KEYS
                   if k not in ("observed_at","line","revision","sides") and not (relisted and k == "offer_id"))
            or not old.get("player_id") or not old.get("event_id") or not old.get("revision")
            or not o.get("revision") or not m._num(old["line"]) or not m._num(o["line"])
            or (old["line"] == o["line"] and old.get("sides") == o.get("sides"))
            or (sport == "nhl" and old["revision"] == o["revision"])
            or old.get("stat") in ("combo_kills","fantasy_points","pp_skater_fantasy")
            or (previous.get("research_log") or {}).get("pp_final")
            or not 0 < (m._instant(o["observed_at"]) - m._instant(old["observed_at"])).total_seconds()
            or not m._instant(o["observed_at"]) <= now < m._instant(o["start"])):
        return
    if "forecast" in previous:
        info = previous["join"]
        proof = previous["identity"]
        if (not info["quote_fresh"] or info["offer_revision"] != old["revision"]
                or not 0 <= (now-m._instant(info["source_checked_at"])).total_seconds() < m.SOURCE_MAX_AGE_S
                or not 0 <= (now-m._instant(info["forecast_confirmed_at"])).total_seconds() < m.FORECAST_MAX_AGE_S
                or info["forecast_receipt_id"] != previous["forecast"]["id"]):
            return
        games = [[r["event_id"], r["start"], None, r["value"]] for r in previous["history"]["games"][:20]]
        split = False
    else:
        info = previous["quote"]
        proof = previous["research_log"]
        if (not info["fresh"] or info.get("missing_reason") or proof.get("history_at")
                or proof.get("schedule_difference") or proof.get("prior_only")
                or proof.get("participants") or proof.get("late_roster_at") or proof.get("pregame_at")
                or (proof["stat"], proof["scope"]) != (o["stat"], o["scope"])
                or any((previous.get("link") or {}).get(k,proof[k]) != proof[k]
                       for k in ("player_id","event_id"))):
            return
        games = [list(g) for g in proof["games"][:20]]
        split = proof.get("verified_splits") is True
    evaluated = m._instant(info["evaluated_at"])
    eid, pid = proof["event_id"], proof["player_id"]
    if (not m._instant(old["observed_at"]) <= evaluated <= now < m._instant(info["expires_at"])
            or (now-evaluated).total_seconds() > m.SNAPSHOT_MAX_AGE_S or not games
            or not all(isinstance(k,str) and k.startswith(sport+":") for k in (eid,pid))):
        return
    seen = {eid}
    until = evaluated
    for key, start, rival, value in games:
        if (not key.startswith(sport+":") or key in seen or not m._num(value)
                or (relisted and not re.fullmatch(r"cfb:espn:[1-9][0-9]*" if sport == "cfb" else r"nhl:nhl:[1-9][0-9]*", key))
                or m._instant(start) >= until or (rival is not None and type(rival) not in (str,int))):
            return
        seen.add(key)
        until = m._instant(start)
    return dict(event_id=eid, player_id=pid, stat=o["stat"], scope=o["scope"], games=games,
                history_at=info["evaluated_at"], **({"verified_splits":True} if split else {}))


def _restore(sport, doc, old, now):
    # Reserve every line and all counters first. No optional log can evict an offer.
    pending = [r for r in doc["rows"] if r.get("quote",{}).get("missing_reason")=="refresh_pending"]
    if not pending:
        return
    free = m.MAX_BYTES - 512 - len(m._canon(doc).encode())
    relisted = _relisted(doc, old, pending, sport) if sport in ("nhl", "cfb") and free >= 256 else {}
    n = 0
    for row in pending:
        if free < 256:
            break
        try:
            rid = row["row_id"]
            item = _past(sport, row, old.get(rid) or relisted.get(rid), now, relisted=rid in relisted, doc=doc)
            if item:
                size = len(m._canon(item).encode()) + 24
                if size <= free:
                    row["research_log"] = item
                    free -= size
                    n += 1
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError, IndexError):
            continue
    if n:
        doc["counts"]["pending_history"] = n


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
    from . import row_parity
    expected = {}
    for p, (at, inventory) in captures.items():
        feeds[p] = {"state": "ok", "at": m._iso(at)}
        for rid, o in inventory.items():
            try:
                lock = locks.get((p, o["event_id"]))
                # The collector has already checked freshness and start. A
                # verified earlier venue lock can still close this quote.
                if lock is None or lock > now:
                    expected[rid] = row_parity.price(o)
                row = _reconcile(sport, rid, o, old.get(rid), lock, now)
            except (KeyError, ValueError, TypeError, OverflowError):
                continue
            if row:
                rows.append(row)
    rows.sort(key=lambda r: (r["offer"]["start"], r["offer"]["platform"], str(r["offer"]["offer_id"])))
    counts = dict((base or {}).get("counts", {}))
    if "prizepicks" in captures:
        counts.pop("confirmed_empty_pp_at", None)
    row_parity.record(counts, rows, expected, captures)
    doc = {**(base or {}), "sport": sport, "schema": m.SCHEMA, "version": m.VERSION,
           "built_at": m._iso(latest), "expires_at": m._iso(latest + timedelta(seconds=m.SNAPSHOT_MAX_AGE_S)),
           "analysis_at": (base or {}).get("built_at"), "feeds": feeds, "rows": rows, "counts": counts}
    doc.pop("research_weather", None)  # Leave every line and optional historical log its full budget.
    doc.pop("research_maps", None)
    doc.pop("research_boxes", None)
    doc.pop("dfs_blocks", None)  # No fantasy estimate is renewed by a newer quote.
    doc.pop("game_teams", None)
    doc.pop("research_prices", None)
    doc.pop("nhl_named_games", None)  # Always give existing offers, prices and logs first claim.
    doc.pop("nhl_reverified_games", None)
    doc.pop("_nhl_full_pass", None)  # never propagate the worker's private proofs into a new generation
    # These belong to the response, not the original worker join.
    counts.pop("nhl_pp_sent_logs", None)
    counts.pop("nhl_pp_1p_sent_logs", None)
    m.fit_rows(doc, m.MAX_ROWS, m.MAX_BYTES)
    counts.update(rows=len(rows), rows_joined=sum("forecast" in r for r in rows),
                  awaiting_analysis=sum(r.get("quote", {}).get("missing_reason") == "refresh_pending" for r in rows))
    return doc


def _cbb_base(base, captures, enabled, now):
    """Remove unproved prior joins before either quote renewal or history restoration."""
    if not base or (enabled and "underdog" not in captures):
        return base
    from .cbb_roster import renewable
    inventory = captures.get("underdog", (None, {}))[1]
    rows = []
    changed = False
    closed = 0
    for row in base["rows"]:
        old, rid = row["offer"], row["row_id"]
        if "forecast" in row and old["platform"] == "underdog":
            fresh = inventory.get(rid)
            if not renewable(fresh or old, row, enabled):
                changed = True
                # A new inventory supplies its own bare quote in _combine.
                # A disabled switch must also retract a cached join between captures.
                if "underdog" not in captures:
                    lock = m._instant(row["source_lock"]) if row.get("source_lock") else None
                    pending = _reconcile("cbb", rid, old, None, lock, now)
                    if pending:
                        rows.append(pending)
                    else:
                        closed += 1
                continue
        rows.append(row)
    if not changed:
        return base
    counts = dict(base.get("counts", {}), rows=len(rows), rows_joined=sum("forecast" in r for r in rows),
                  awaiting_analysis=sum(r.get("quote", {}).get("missing_reason") == "refresh_pending" for r in rows))
    if closed and "prices_underdog_expected" in counts:
        counts["prices_underdog_expected"] = max(0, counts["prices_underdog_expected"] - closed)
    return dict(base, rows=rows, counts=counts)


def current(root, sport, env, now=None):
    live_nhl = sport == "nhl" and now is None
    now = m._instant(now) if now is not None else datetime.now(timezone.utc)
    numbers = sport != "cbb" or (env.get("SPORTS_CBB_ROSTER_NUMBERS", "1") == "1"
                                 and os.environ.get("SPORTS_CBB_ROSTER_NUMBERS", "1") == "1")
    if env.get(SWITCH, "1") == "0" or not m.snapshot_on(env):
        base = m.read_snapshot(root, sport, now)
        if sport == "nhl" and base and "nhl_reverified_games" in base:
            base = dict(base)
            base.pop("nhl_reverified_games")
        return base if numbers else _cbb_base(base, {}, False, now)
    directory = Path(root) / sport
    with _LOCKS[sport]:
        # A waiting caller must evaluate the current generation after the
        # previous reader finishes. Explicit replay clocks stay deterministic.
        if live_nhl:
            now = datetime.now(timezone.utc)
        prior = m._load_snapshot(root, sport)
        base = prior if m._fresh(prior, now) else None
        stamps = tuple((p, name, _stamp(directory / name)) for p, name in m.SNAPSHOTS)
        histories = env.get("SCOUT_QUOTE_HISTORY","1") != "0"
        research_on = env.get("SCOUT_RESEARCH_1220") != "0"
        key = (str(directory), bool(base), stamps, histories, numbers, research_on)
        reverified_on = sport == "nhl" and m._reverified_on(env)
        if sport == "nhl":
            key += (reverified_on,)
        through = None
        detached = False
        if sport == "nhl" and prior and not base:
            # The finished games of first periods end with their own clock, not with this answer's (nhl-blink-1230).
            from offer_contracts import new_sports_prices as wire
            from offer_contracts import nhl_full as full_games
            from . import nhl_full, nhl_full_witness
            age = (now - m._instant(prior["built_at"])).total_seconds()
            detached = full_games.enabled() and wire.ANALYSIS_LIFE < age < full_games.LIFE
            if detached and histories and research_on and nhl_full.PASS in prior and nhl_full_witness.enabled():
                through = {}
            key += (wire.proof_on() and 0 <= age < wire.PROOF_LIFE, detached, full_games.both_enabled(), through is not None)
        game_file = reprice_file = None
        cbb_file = None
        college_file = None
        if sport in ("cfb", "cbb") and prior and not base and histories and research_on:
            from . import college_refresh
            college_file = college_refresh.key(directory, prior, env, now)
            key += (college_file,)
        if sport == "cbb" and histories and prior:
            from . import cbb_refresh
            if cbb_refresh.enabled(env):
                cbb_file = _stamp(directory / cbb_refresh.NAME)
                key += (cbb_file,)
        if sport == "nhl" and histories and prior:
            from . import nhl_refresh
            if env.get(nhl_refresh.SWITCH, "1") == "1":
                game_file = _stamp(directory / nhl_refresh.NAME)
                from . import nhl_reprice
                if game_file and base and nhl_reprice.enabled(env):
                    reprice_file = _stamp(directory / nhl_reprice.NAME)
                key += (game_file, reprice_file)
        cached = _CACHE.get(sport)
        same_input = cached and cached[0] == key and cached[1] is prior
        # On NHL only, the fourth slot is a one-time retry deadline for a
        # CPU/wall cut. The ordinary cache key still gates every single use.
        retrying = through is not None and same_input and cached[3] is not None
        if same_input and m._fresh(cached[2], now):
            if not (cbb_file or retrying) or now.timestamp() < cached[3]:
                return cached[2]
        cbb_due, cutoff = cbb_refresh.transitions(base, now) if cbb_file else (False, None)
        feeds = base.get("feeds", {}) if base else {}
        # A worker can finish a partial slate from the same quote file.
        # Reconcile that exact inventory too. Older captures never qualify.
        gap = (base or {}).get("counts") or {}
        repair = any(gap.get(k) for k in ("withheld_transient", "not_examined_budget", "over_byte_cap"))
        captures, price_sources = {}, {}
        for p, name, stamp in stamps:
            if stamp:
                source = feeds.get(p) or {}
                capture = _capture(directory/name, sport, p, now, source.get("at") if source.get("state") == "ok" else None,
                                   repair=repair or (cbb_due and p == "prizepicks"), price_sources=price_sources,
                                   **({"through": through} if through is not None and p == "prizepicks" else {}))
                if capture is not None:
                    captures[p] = capture
        if sport == "cbb":
            base = _cbb_base(base, captures, numbers, now)
        result = _combine(sport, base, prior, captures, now) if captures else base
        if sport == "nhl" and not captures and result and "nhl_reverified_games" in result:
            # A worker-only snapshot has no corresponding current pending rows.
            result = dict(result)
            result.pop("nhl_reverified_games")
        if histories and captures and base and result and result["counts"].get("awaiting_analysis"):
            _restore(sport, result, {r["row_id"]:r for r in base["rows"]}, now)
        if sport == "cfb" and captures and base and result and research_on:
            m.add_weather(result, base.get("research_weather"), m.MAX_BYTES)
        if sport in ("valorant", "cod") and captures and base and result and base.get("research_maps") and research_on:
            from offer_contracts import research_maps
            research_maps.attach(result, base["research_maps"], m.MAX_BYTES, m._canon)
        if sport in ("wnba","cbb","cfb","nhl","mlb") and captures and base and result and base.get("research_boxes") and research_on:
            from offer_contracts import research_maps
            research_maps.attach(result, base["research_boxes"], m.MAX_BYTES, m._canon, field="research_boxes")
        if captures and result and research_on and (any(price_sources.values()) or (base or {}).get("research_prices")):
            from . import price_options
            price_options.attach(result, price_sources, now, m.MAX_BYTES, previous=base, locks_from=prior)
        if game_file and captures and result and result["counts"].get("awaiting_analysis"):
            # Reserve every current price first. The old analysis is only a
            # generation fence, never a source of rows or clock extensions.
            nhl_refresh.restore(directory, result, prior.get("built_at"), now, base=base, captures=captures)
        if sport == "nhl" and not base and prior and histories and research_on and result and price_sources.get("prizepicks"):
            reason = nhl_full.renew(result, prior, price_sources["prizepicks"], now.timestamp(), m.MAX_BYTES, through=through)
            if detached and nhl_full_witness.enabled():
                try:
                    from . import capture_health
                    prices = result.get("research_prices", {}).get(wire.PP, {})
                    issued = prior[nhl_full.PASS][1] if nhl_full.PASS in prior else {}
                    both = full_games.BOTH_FIELD
                    capture_health.note_nhl_renewal(
                        reason, len(prices[full_games.FIELD][2]) if full_games.FIELD in prices else 0,
                        len(prices[both][2]) if both in prices else 0,
                        len(issued) - int(both in issued), len(issued.get(both, {})))
                except Exception:
                    pass  # Observability cannot delay a retry or block a quote.
            if through and through.get("renew_cut") and not retrying:
                # Never loop on a busy service. A second cut leaves a
                # complete price-only board until the next generation.
                # Start the cooldown at completion, not when the caller first
                # queued. Otherwise the next waiter could retry immediately.
                cutoff = (datetime.now(timezone.utc) if live_nhl else now).timestamp() + 1
        if cbb_file and result and result["counts"].get("awaiting_analysis"):
            result = cbb_refresh.restore(directory, result, prior, now)
        if college_file and captures and result and result["counts"].get("awaiting_analysis"):
            result = college_refresh.restore(directory, result, prior, captures, now, college_file)
        # One measurement for the optional tail under the quote lock. These
        # keys are absent after _combine. A new key costs its JSON object
        # minus two braces plus one comma in this non-empty response.
        used = None
        if captures and base and result and result is not base and research_on:
            for field in ("nhl_named_games", "game_teams"):
                if field == "nhl_named_games" and (sport != "nhl" or not histories):
                    continue
                if value := base.get(field):
                    if used is None:
                        used = m._size(result)
                    charge = m._size(value)
                    if used + charge + 128 <= m.MAX_BYTES:
                        result[field] = value
                        used += charge + m._size(field) + 2
        if (reverified_on and "underdog" in captures and base and result and result is not base
                and (packets := base.get("nhl_reverified_games")) and isinstance(packets, dict)):
            from offer_contracts import nhl_reverified as wire
            if len(packets) <= wire.LIMIT:
                # Bind even a newer capture to the original exact price. Web
                # checks it again along with source age and cross-row conflicts.
                feed_at = result["feeds"]["underdog"]["at"]
                matching = {r["row_id"]: packets[r["row_id"]] for r in result["rows"]
                            if r["row_id"] in packets and wire.checked(
                                r, packets[r["row_id"]], base["built_at"], feed_at, now.timestamp())}
                if matching:
                    m._append_reverified(result, matching, m.MAX_BYTES, used=used)
        if (reprice_file and "underdog" in captures and result and result is not base
                and result.get("counts", {}).get("awaiting_analysis")):
            nhl_reprice.attach(directory, result, base, now, None if "nhl_reverified_games" in result else used)
        if result:
            _CACHE[sport] = (key, prior, result, cutoff)
        else:
            _CACHE.pop(sport, None)
        return result
