"""Display-only Underdog first-period NHL shots on the exact linked skater.

A forward can be listed at centre on one roster and wing on another. Never
resolve a name by position. Require the original full-game identity proof
and the independent current roster check. Never reuse the full-game values.
"""
import hashlib
import json
import re
import sqlite3
import time

from . import identity, splits

BOOK = {"LW": "L", "RW": "R", "C": "C"}
FIELDS = ("sport", "platform", "player_id", "event_id", "player", "role", "stat", "team", "team_name",
          "opponent", "opponent_name", "teams", "match", "start", "observed_at", "variant")
SOURCE = ("sport", "source", "player_id", "event_id", "role", "team_id", "opponent_id", "source_start")
FAIL = (KeyError, TypeError, ValueError, IndexError, AttributeError, OSError, sqlite3.Error, OverflowError)


def _revision(o):
    # Both independent UD parser receipts must include the same book role.
    payload = {k: v for k, v in o.items() if k not in ("observed_at", "opponent_name", "source_updated_at", "revision")}
    payload["identity_status"] = "provider_only"
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest() == o["revision"]


def _target(row, proof, anchor, players, events, at):
    o = row["offer"]
    main, prior = anchor
    other = main["offer"]
    pid, eid = proof["player_id"], proof["event_id"]
    stamp = identity.instant(at)
    if (not prior["resolved"] or not proof["resolved"] or proof["source"] != "nhl"
            or proof["checked_at"] != at or proof["sport"] != "nhl" or o["sport"] != "nhl"
            or proof["role"] not in BOOK.values() or o["role"] not in BOOK or BOOK[o["role"]] == proof["role"]
            or any(proof[k] != prior[k] for k in SOURCE)
            or not proof["team_id"] or not proof["opponent_id"] or proof["team_id"] == proof["opponent_id"]
            or not all(re.fullmatch("nhl:nhl:[1-9][0-9]{0,19}", v) for v in (pid, eid))
            or row.get("link") != {"event_id": eid, "player_id": pid}
            or o["platform"] != "underdog" or o["stat"] != "shots_on_goal" or o["scope"] != "first_period"
            or o["label"] != "1st Period Shots on Goal" or o["variant"] != "standard"
            or o["line"] != .5 or set(o["sides"]) != {"over"} or "forecast" in row or row.get("source_lock")
            or not row["quote"]["fresh"] or row["quote"].get("missing_reason") or row["quote"]["evaluated_at"] != at
            or other["scope"] != "full_game" or other["label"] != "Shots on Goal"
            or o["offer_id"] == other["offer_id"] or not _revision(o) or not _revision(other)
            or any(o[k] != other[k] for k in FIELDS)
            or main.get("inferred_roster") or main.get("source_lock") or not main["join"]["quote_fresh"]
            or main["join"]["offer_revision"] != other["revision"] or main["join"]["evaluated_at"] != at
            or main["join"]["forecast_receipt_id"] != main["forecast"]["id"]
            or not identity.instant(prior["checked_at"]) <= stamp
            or main["identity"]["checked_at"] != prior["checked_at"]
            or main["identity"]["proof_sha256"] != hashlib.sha256(json.dumps(
                prior, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
            or not identity.instant(o["observed_at"]) <= stamp < identity.instant(o["start"])
            or identity.instant(proof["source_start"]) != identity.instant(o["start"])):
        return False
    for evidence in (prior["proof"], proof["proof"]):
        if (evidence.get("roster_basis") or evidence["provider_player_id"] != o["player_id"]
                or evidence["provider_event_id"] != o["event_id"] or
                any(not 0 <= (stamp - identity.instant(evidence[k])).total_seconds() < 21600 - 180
                    for k in ("event_observed_at", "player_observed_at"))):
            return False
    # Ambiguity and stale duplicate rows are vetoes even for a matching ID.
    found_players = [p for p in players if p["id"] == pid]
    found_events = [e for e in events if e["id"] == eid]
    if len(found_players) != 1 or len(found_events) != 1:
        return False
    player, event = found_players[0], found_events[0]
    return (identity.key(player["name"]) == identity.key(o["player"]) != "" and player["role"] == proof["role"]
            and player["team_id"] == proof["team_id"] and event["status"] == "scheduled"
            and not player.get("roster_basis") and event["source"] == "nhl")


def stage(rows, candidates, pending, players, events, history, path, split_path, at, end):
    peek = getattr(history, "warm_nhl", None)
    if not peek or not candidates or time.monotonic() >= end:
        return
    from offer_contracts import nhl_position
    stop = min(end, time.monotonic() + min(.08, pending.remaining))
    identities = pending.position_links
    anchors = {}
    for row in rows:
        if row.get("row_id") in identities:
            other = row["offer"]
            key = (other["event_id"], other["player_id"])
            anchors[key] = None if key in anchors else (row, identities[row["row_id"]])
    for row, proof in candidates:
        if time.monotonic() >= stop:
            break
        try:
            o = row["offer"]
            anchor = anchors.get((o["event_id"], o["player_id"]))
            if not anchor or not _target(row, proof, anchor, players, events, at):
                continue
            pid = proof["player_id"]
            boxes = peek(path, pid, as_of=at)
            detail = peek(split_path, pid, as_of=at, period=True) if boxes else None
            if not detail:
                continue
            games = splits.games("nhl", o, proof, boxes, detail, at)
            if not games or any(g["context"].get("position") not in BOOK.values() for g in games):
                continue
            data = [[g["event_id"], g["start"], g["opponent"], g["value"]] for g in games[:20]]
            packet = nhl_position.packet(row, anchor[0], data, proof["role"], at)
            if packet and time.monotonic() < stop:
                pending.position_forms.append((row, packet))
        except FAIL:
            continue
