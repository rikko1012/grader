"""Bounded, read-only provider status for ops; a successful worker exit isn't feed success."""
import json
import math
import os
import time
from pathlib import Path

MAX_BYTES = 65536
MEMBER_TTL_S = 300      # = member.QUOTE_MAX_AGE_S (not imported: member pulls in gradecore; pinned by a test)
EMPTY_LIMIT_S = 1200    # PrizePicks empty rows under quotes' 15 min empty backoff (900 s + queue/pacing margin)


# Process totals, counted once per uncached renewal attempt. The only writer
# holds the NHL board lock. Swap a complete snapshot for concurrent admin reads.
_NHL_RENEWALS = {}


def note_nhl_renewal(reason, over, both, issued_over, issued_both):
    global _NHL_RENEWALS
    if reason not in ("no_receipt", "revision", "clock", "predecessor", "unverified",
                      "ambiguous", "budget", "capacity", "no_match", "invalid",
                      "same", "one_update", "two_updates"):
        return
    if not all(type(n) is int and 0 <= n <= 100000 for n in (over, both, issued_over, issued_both)):
        return
    counts = _NHL_RENEWALS.copy()
    for key, n in ((reason, 1), ("over_rows", over), ("both_rows", both),
                   ("issued_over", issued_over), ("issued_both", issued_both)):
        counts[key] = counts.get(key, 0) + n
    _NHL_RENEWALS = counts


def status(root, *, env=None, now=None):
    env = os.environ if env is None else env
    now = time.time() if now is None else now
    from .offers import PP_LEAGUES
    from . import source_counts
    from .underdog import SPORT_IDS
    out = []
    for platform, suffix, sports, flag in (
        ('prizepicks', 'quote-status.json', PP_LEAGUES, 'SCOUT_NEW_SPORTS_PRIZEPICKS'),
        ('underdog', 'underdog-quote-status.json', SPORT_IDS, 'SCOUT_NEW_SPORTS_UNDERDOG'),
    ):
        if env.get(flag, env.get('SCOUT_NEW_SPORTS_HISTORY', '0')) != '1':
            continue
        for sport in sports:
            row = {'platform':platform, 'sport':sport}
            if sport == "nhl" and platform == "prizepicks" and _NHL_RENEWALS:
                row["nhl_renewals"] = _NHL_RENEWALS.copy()
            p = Path(root) / sport / suffix
            try:
                with p.open('rb') as f:
                    raw = f.read(MAX_BYTES + 1)
                if len(raw) > MAX_BYTES:
                    raise ValueError('oversized status')
                data = json.loads(raw)
                stamp = data['checked_at']
                if isinstance(stamp, bool) or not isinstance(stamp, (int,float)) or not math.isfinite(stamp):
                    raise ValueError('invalid timestamp')
                age = now - stamp
                if age < -5 or data.get('sport') != sport:
                    raise ValueError('future timestamp or wrong sport')
                row['age_s'] = round(max(0,age))
                # Counts from the provider poll, separately from the last published
                # snapshot. An empty source and a join failure are different problems.
                if data.get('status') == 'captured':
                    for key in ('received', 'offers'):
                        if type(data.get(key)) is int and data[key] >= 0:
                            row[key] = data[key]
                    excluded = data.get('excluded')
                    if isinstance(excluded, dict):
                        row['excluded'] = {k: v for k, v in list(excluded.items())[:32]
                                           if k.isidentifier() and len(k) <= 64 and type(v) is int and v >= 0}
                    row.update(source_counts.status(data))
                    # Operator-only signal. A skipped optional check cannot
                    # change the health or age of a successful price write.
                    if sport == "nhl" and platform == "prizepicks":
                        reason, ms = data.get("nhl_continuity"), data.get("nhl_continuity_ms")
                        if (reason in ("recorded", "seed", "size", "memory", "time", "inventory", "missing",
                                      "duplicate", "previous_duplicate", "previous_invalid", "error")
                                and type(ms) is int and 0 <= ms <= 60000):
                            row.update(nhl_continuity=reason, nhl_continuity_ms=ms)
                    if platform == "prizepicks" and data.get("source") == "combined":
                        from offer_contracts import new_sports_prices as wire
                        n = data.get("price_capacity")
                        if wire.enabled(wire.PP) and type(n) is int and 0 < n <= 100000:
                            row["price_capacity"] = n
                        period = wire.period_counts(data.get("period_prices"))
                        if sport in wire.PERIOD_SCOPE and wire.periods_on() and period:
                            row["period_prices"] = period
                    row['within_quote_window'] = 0 <= age <= MEMBER_TTL_S
                    row['over_member_ttl'] = age > MEMBER_TTL_S
                if data.get('status') == 'retry_scheduled':
                    row.update(state='provider_retry', error=data.get('error'), retry_at=data.get('retry_at'))
                elif data.get('status') != 'captured':
                    row['state'] = 'invalid_status'
                elif data.get('history_error'):
                    row.update(state='history_write_failed', error=data['history_error'])
                else:
                    # Empty source polls are valid results, but still need refresh.
                    empty = data.get('received') == 0
                    limit = 600
                    if data.get('source') in ('combined','own'):    # own = left out of the one list, read on its own
                        limit = MEMBER_TTL_S
                        row['source']=data['source']
                    elif empty and platform == 'prizepicks' and env.get('SCOUT_NEW_SPORTS_EMPTY_BACKOFF', '1') != '0':
                        limit = EMPTY_LIMIT_S       # nsx-empty-1212: an off-season league is rechecked every 15 min
                    row.update(state='stale' if age > limit else ('empty' if empty else 'fresh'), limit_s=limit)
            except FileNotFoundError:
                row['state'] = 'missing'
            except (OSError, ValueError, TypeError, KeyError):
                row['state'] = 'unreadable'
            out.append(row)
    return out


def alerts(rows, uptime_s=0):
    from offer_contracts import new_sports_prices as wire
    out = []
    for row in rows:
        state = row.get('state')
        detail = wire.price_warning(row)
        if detail:
            out.append({"level":"warn", "code":"new_sports_price_coverage", "detail":detail})
        if state in ('fresh', 'empty') and (row.get('accounted') is False
                or row.get('market_counts_invalid') or row.get('market_truncated')):
            detail = {k: row[k] for k in ('platform', 'sport', 'observed_at', 'received', 'offers',
                      'unaccounted', 'overcounted', 'market_truncated', 'market_counts_invalid',
                      'price_ids_missing', 'price_ids_extra') if k in row}
            code = 'new_sports_capture_loss' if row.get('accounted') is False else 'new_sports_capture_incomplete'
            out.append({'level': 'warn', 'code': code, 'detail': detail})
        if state in ('fresh','empty') or (state == 'missing' and uptime_s <= 1800):
            continue
        out.append({'level':'warn', 'code':'new_sports_capture_unhealthy', 'detail':row})
    return out


def receipt_alerts(row):
    """Owner diagnostics only. Warn before new offers start being skipped."""
    status = row.get("status")
    lost = int(row.get("capture", {}).get("archive_required", 0))
    if status in ("storage_corrupt", "archive_required") or lost:
        return [{"level": "page", "code": "new_sports_receipt_storage",
                 "detail": {"status": status, "skipped": lost, "observed": row.get("now")}}]
    out = []
    for name, stop in row.get("store_write_stop_mb", {}).items():
        used = row.get("store_live_mb", {}).get(name)
        if stop > 0 and used is not None and used >= .8 * stop:
            out.append({"level": "warn", "code": "new_sports_receipt_headroom",
                        "detail": {"store": name, "used_mb": used, "stop_mb": stop}})
    return out


def shadow_status(root):
    """Read just the last complete bounded run summary. No row data or errors."""
    try:
        with (Path(root) / "shadow-runs.jsonl").open("rb") as f:
            f.seek(max(0, f.seek(0, 2) - MAX_BYTES))
            lines = f.read(MAX_BYTES).split(b"\n")[:-1]
    except OSError:
        return {}

    def metrics(values):
        if not isinstance(values, dict):
            return {}
        return {k: round(v, 3) for k, v in values.items() if len(k) <= 80
                and type(v) in (int, float) and 0 <= v <= 1e10}

    for line in reversed(lines):
        try:
            row = json.loads(line)
            if not isinstance(row, dict) or not isinstance(row.get("now"), str):
                continue
            out = {"now": row["now"][:40], "status": str(row.get("status"))[:32]}
            out.update(metrics({k: row.get(k) for k in ("elapsed_s", "rss_peak_mb", "forecasts_attempted", "prior_cache_mb")}))
            population = row.get("population")
            if isinstance(population, dict):
                from .catalog import NEW_SPORTS
                summary = {}
                for sport in NEW_SPORTS:
                    st = population.get(sport)
                    if not isinstance(st, dict):
                        continue
                    fields = ("loads", "load_s", "key_s", "priors_seeded", "priors_computed")
                    detail = metrics({k: st.get(k) for k in fields})
                    if st.get("cache") in ("cold", "source_changed", "unknown_rows", "hit", "miss"):
                        detail["cache"] = st["cache"]
                    if st.get("cache_error"):
                        detail["cache_failed"] = True
                    for flag in ("stored", "changed_mid_run"):
                        if type(st.get(flag)) is bool:
                            detail[flag] = st[flag]
                    if detail:
                        summary[sport] = detail
                if summary:
                    out["population"] = summary
            for k in ("capture", "settle", "phase_s", "store_live_mb", "warm_s"):
                out[k] = metrics(row.get(k))
            for k in ("store_caps_mb", "store_write_stop_mb"):
                if k in row:
                    out[k] = {name: n for name, n in metrics(row[k]).items()
                              if name in ("forecasts", "settlements", "ledger")}
            for k in ("queue_overdue", "queue_due_taken", "queue_rows", "settlements_attempted"):
                if type(row.get(k)) is int and row[k] >= 0:
                    out[k] = row[k]
            if isinstance(row.get("early_finals"), dict):
                out["early_finals"] = {k:v for k,v in metrics(row["early_finals"]).items()
                                       if k in ("inspected","eligible","invalid","ms")}
                out["early_finals"]["failed"] = bool(row["early_finals"].get("error"))
            inv = row.get("receipt_inventory")
            if isinstance(inv, dict):
                from .early_finals import SOURCES, FIELDS
                state = inv.get("state")
                if state in ("complete","missing","event_budget","segment_budget","unavailable"):
                    out["receipt_inventory"] = {"state":state}
                    data = inv.get("sports")
                    if state == "complete" and isinstance(data,dict) and set(data)==set(SOURCES):
                        out["receipt_inventory"]["sports"] = {
                            s:{k:v for k,v in metrics(data[s]).items() if k in FIELDS} for s in SOURCES}
            if "feedback" in row:
                out["feedback"] = {k:v for k,v in metrics(row["feedback"]).items()
                                   if k in ("learned", "predicted", "invalid", "cache_bytes")}
                if isinstance(row["feedback"], dict):
                    out["feedback"]["partial"] = bool(row["feedback"].get("partial"))
                    out["feedback"]["failed"] = bool(row["feedback"].get("error"))
            # Aggregate research diagnostics only. Never return offers, payloads or exception text.
            if isinstance(row.get("linked_results"), dict):
                out["linked_results"] = {k:v for k, v in metrics(row["linked_results"]).items() if k in
                    ("settled","corrected","checked","rejected","refreshed_verified","errors","deferred",
                     "same_outcome","outcome_timing","unmatched")}
            for arm in ("workload", "workload_retry", "one_side"):
                raw = row.get(arm)
                if not isinstance(raw, dict):
                    continue
                values = {k: v for k,v in metrics(raw).items() if k in
                          ("deferred", "deferred_results", "forecast", "bytes", "reserve_full", "late",
                           "settled", "corrected", "same_outcome", "outcome_timing", "unmatched")}
                for stage in ("capture","results","excluded"):
                    info = raw.get(stage)
                    if not isinstance(info, dict):
                        continue
                    keys = ("forecast","late","remaining","scanned","repeat","bytes","checked","rejected",
                            "refreshed_verified","deferred","reserve_full","settled","corrected","same_outcome",
                            "outcome_timing","unmatched")
                    values[stage] = {k:v for k,v in metrics(info).items() if k in keys}
                    if stage == "excluded":
                        values[stage] = sum(metrics(info).values())
                values["failed"] = bool(raw.get("error"))
                out[arm] = values
            sports = row.get("capture_by_sport")
            if isinstance(sports, dict):
                out["capture_by_sport"] = {k: metrics(v) for k, v in sports.items() if len(k) <= 20}
            return out
        except (ValueError, RecursionError):
            continue
    return {}
