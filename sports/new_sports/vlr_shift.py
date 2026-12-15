"""Map history for a rescheduled Underdog quote while VLR still shows the original start.

Keep the member line in Updating state. Only an independent VLR match can
restore a historical series log. Never substitute a forecast or identity.
"""

import os
import time

from . import discover, member, member_research, research, settle, store
from .identity import instant

LIMIT = 64
SECONDS = 0.5
RECOVERY_SECONDS = 4.0
PREVIOUS_MAX = 512 * 1024


def _allowance(directory, now, candidates, seconds):
    """Use a previous pass only to schedule work, never to supply data."""
    if (seconds <= SECONDS or candidates < 2
            or os.environ.get("SPORTS_VALORANT_WINDOW_RECOVERY", "1") != "1"):
        return min(seconds, SECONDS)
    try:
        if (directory / member.SNAPSHOT_NAME).stat().st_size <= PREVIOUS_MAX:
            last = member.read_snapshot(directory.parent, "valorant", now, cache=False)
            counts = (last or {}).get("counts")
            if isinstance(counts, dict) and counts.get("reschedule_candidates") == candidates:
                # A cold disk may repeatedly use half a second for the same
                # first two players. Busy workers still give up the time.
                return min(seconds, RECOVERY_SECONDS, SECONDS * candidates)
    except (OSError, ValueError, RecursionError, OverflowError):
        pass
    return SECONDS


def stage(queue, rid, offer, latest, now):
    """Require the last qualified quote to differ by schedule only."""
    if len(queue) >= LIMIT:
        return
    try:
        if (
            offer["sport"] != "valorant"
            or offer["platform"] != "underdog"
            or offer["variant"] != "standard"
            or offer["stat"] != "kills"
            or offer["scope"] not in ("maps1_2", "maps1_3")
            or not offer["event_id"].startswith("valorant:underdog:")
            or not offer["player_id"].startswith("valorant:underdog:")
        ):
            return
        old = latest["shadow"]["offer"]
        ident = latest["identity"]
        if (
            not old["revision"]
            or old["revision"] == offer["revision"]
            or any(
                old[k] != offer[k]
                for k in (
                    "sport",
                    "platform",
                    "offer_id",
                    "event_id",
                    "player_id",
                    "player",
                    "team",
                    "opponent",
                    "stat",
                    "scope",
                    "line",
                    "variant",
                    "sides",
                )
            )
            or not member._num(offer["line"])
            or latest["quote"].get("fresh") is not True
            or member.join_problem(old, latest, now)
            or ident["source"] != "vlr"
            or instant(ident["source_start"]) != instant(old["start"])
            or not instant(latest["forecast_at"])
            <= instant(latest["captured_at"])
            < instant(offer["observed_at"])
            <= now
            or not now < instant(old["start"]) < instant(offer["start"])
            or not 900 < (instant(offer["start"]) - instant(old["start"])).total_seconds() <= 7200
        ):
            return
        # The old receipt can veto a different event/player/team. Discard
        # all of its price, projection, history and probability data here.
        keys = ("event_id", "player_id", "team_id", "opponent_id", "source", "source_start")
        queue.append((rid, offer, {k: ident[k] for k in keys}))
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return


def _log(offer, proof, rows, as_of):
    """Use completed maps with every requested position in the same prior series."""
    import history_point

    pid, eid = proof["player_id"], proof["event_id"]
    matches = research.card(
        [
            r
            for r in rows
            if r["source"] == "vlr"
            and r["event_id"].startswith("valorant:vlr:")
            and r["context"].get("completed") is True
            and r["event_id"] != eid
        ],
        "valorant",
        pid,
        offer["stat"],
        offer["line"],
        offer["scope"],
        positions=settle.positions(offer["scope"]),
        before=as_of,
        known_by=as_of,
        game_limit=20,
    )
    games = [[g["event_id"], g["start"], g.get("opponent"), g["value"]] for g in matches["games"]]
    if not games:
        return None
    record = {
        "player_id": pid,
        "event_id": eid,
        "scope": offer["scope"],
        "stat": offer["stat"],
        "games": games,
        "schedule_difference": proof["source_start"],
    }
    point = history_point.estimate(((g[0], g[1], g[3]) for g in games), eid, before=as_of)
    if point:
        record["point"] = point
    return record


def attach(directory, doc, queue, now, max_rows, max_bytes, seconds):
    """Use only spare output room and time. No existing row can be evicted."""
    if (
        not queue
        or seconds <= 0
        or len(doc["rows"]) >= max_rows
        or not (directory / "history.db").is_file()
        or doc["source"]["age_s"] + member.SNAPSHOT_MAX_AGE_S >= member.SOURCE_MAX_AGE_S
    ):
        return
    started = time.monotonic()
    allowance = _allowance(directory, now, min(len(queue), LIMIT), seconds)
    end = started + allowance
    as_of = member._iso(now)
    events, players = discover.load(directory, as_of)
    if not events or not players:
        return
    room = max_bytes - len(member._canon(doc).encode()) - 256
    rows, locks = [], {}
    checked = proved = 0
    # Keep only complete raw player windows on an unchanged history file.
    # Repeat all receipt, VLR, clock and series checks on every build.
    with store.history_batch(reuse_vlr=True) as read:
        for rid, offer, old in queue[:LIMIT]:
            if time.monotonic() >= end or room < 256 or len(doc["rows"]) + len(rows) >= max_rows:
                break
            checked += 1
            try:
                proof = member_research._vlr_research(offer, events, players, as_of)
                if not proof or proof != old:
                    continue
                eid = proof["event_id"]
                observations = [e["observed_at"] for e in events if e["id"] == eid]
                observations.extend(p["observed_at"] for p in players if p.get("event_id") == eid)
                if len(observations) != 11 or any(
                    (now - instant(t)).total_seconds() + member.SNAPSHOT_MAX_AGE_S >= 21600 for t in observations
                ):
                    continue
                stamp = proof["source_start"]
                proved += 1
                locks[offer["event_id"]] = stamp
                history = read(directory / "history.db", "valorant", proof["player_id"], 120, as_of=as_of)
                log = _log(offer, proof, history, as_of)
                if not log:
                    continue
                row = member._bare_row("valorant", rid, offer, now, pending=True)
                row.update(research_log=log, source_lock=stamp)
                row["quote"]["expires_at"] = member._iso(min(instant(stamp), instant(row["quote"]["expires_at"])))
                size = len(member._canon(row).encode()) + 1
                if size <= room and time.monotonic() < end:
                    rows.append(row)
                    room -= size
            except (KeyError, ValueError, AttributeError, TypeError, OverflowError, IndexError):
                continue
    progress = {
        "reschedule_candidates": min(len(queue), LIMIT),
        "reschedule_checked": checked,
        "reschedule_budget_ms": round(allowance * 1000),
        "reschedule_elapsed_ms": round((time.monotonic() - started) * 1000),
        "reschedule_proved": proved,
        # Aggregate only. Do not expose player keys, source stamps or paths.
        "reschedule_reused": sum(w.reused for w in read.vlr_windows),
        "reschedule_loaded": sum(w.loaded for w in read.vlr_windows),
    }
    if not rows:
        if room >= 0:
            doc["counts"].update(progress)
        return
    # An earlier verified clock binds every sibling line, even one without
    # enough history. Never extend a shorter expiry or an existing lock.
    combined = []
    for row in doc["rows"] + rows:
        offer = row["offer"]
        lock = locks.get(offer["event_id"]) if offer["platform"] == "underdog" else None
        if lock and instant(lock) < instant(row.get("source_lock") or offer["start"]):
            field = "join" if "forecast" in row else "quote"
            expiry = min(instant(row[field]["expires_at"]), instant(lock))
            row = {**row, "source_lock": lock, field: {**row[field], "expires_at": member._iso(expiry)}}
        combined.append(row)
    combined.sort(key=lambda r: (r["offer"]["start"], r["offer"]["platform"], str(r["offer"]["offer_id"])))
    counts = {
        **doc["counts"],
        **progress,
        "rows": len(combined),
        "reschedule_logs": len(rows),
        "reschedule_points": sum("point" in r["research_log"] for r in rows),
        "research_logs": doc["counts"].get("research_logs", 0) + len(rows),
    }
    if len(member._canon({**doc, "rows": combined, "counts": counts}).encode()) <= max_bytes:
        doc.update(rows=combined, counts=counts)
