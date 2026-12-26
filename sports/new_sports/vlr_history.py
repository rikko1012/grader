"""Read-only previous VAL series for a known athlete before lineup confirmation.

This cannot create an event ID, forecast, or settlement join. The card stays on
the provider event until the normal VLR match check can take over.
"""

from collections import defaultdict
from datetime import timedelta
import json
import os
import sqlite3
import time

from . import research, settle, store, vlr_later
from .identity import instant, key

# Verified player identity only. Must also match a recently completed VLR
# record on that exact team and player ID. See VAL_NEUTRAL_1214.md.
_KNOWN = {
    "cb968f9e-dfd0-49c1-8206-0d261fed10fa": ("misaesports", "MISA", "merz", "21865"),
    "1aaefdb1-3ec7-4a74-ac7f-255a5eeb4d24": ("misaesports", "MISA", "fortres", "53094"),
    "88dd375c-0751-4dd3-913c-9690892f67c1": ("misaesports", "MISA", "tiyosta", "58766"),
    "a62f9d08-aa6f-41d3-9ddf-35ad24dab9fd": ("misaesports", "MISA", "ronniee", "55693"),
    "5d583e4b-6956-4048-b577-ce95bb71d344": ("misaesports", "MISA", "pawn1", "42008"),
    "f1b898d6-4f6f-4d14-beac-504baa5994ad": ("ghosts", "GHOS", "cned", "573"),
    "f388667d-315d-4067-a535-53d5c3f1277c": ("ghosts", "GHOS", "glovee", "7353"),
    "9a88a146-4559-48c5-b20f-b7534e773ce4": ("ghosts", "GHOS", "rensz", "39352"),
    "70f6e8ee-aa92-4a81-bf71-8e4bead981d9": ("9zglobant", "9ZG", "rubkkoide", "13860"),
    "3bd542d9-0a5a-456b-ac2b-8208428ce126": ("9zglobant", "9ZG", "melser", "1311"),
}


def _directory(d, now, deadline):
    """Build a small name index from previously seen complete pregame fives."""
    names = defaultdict(set)
    for eid, facts in vlr_later._catalog(d, now, deadline).items():
        if not eid.startswith("valorant:vlr:") or not {"roster", "event"} <= set(facts):
            continue
        at, e = facts["event"]
        rt, roster = facts["roster"]
        if (
            e["id"] != eid
            or e["sport"] != "valorant"
            or e["source"] != "vlr"
            or not max(at, rt) < instant(e["start"]) < now
            or len(e["teams"]) != 2
            or len({t["id"] for t in e["teams"]}) != 2
            or len(roster) != 10
            or len({p["id"] for p in roster}) != 10
        ):
            continue
        for team in e["teams"]:
            tag = team.get("history_tag")
            people = [
                p
                for p in roster
                if p["team_id"] == team["id"]
                and p.get("sport") == "valorant"
                and p["event_id"] == eid
                and p["id"].startswith("valorant:vlr:")
            ]
            if tag and len(people) == 5:
                for p in people:
                    names[(key(team["aliases"][0]), key(p["name"]))].add((p["id"], tag))
    return names


def _prior(o, names, history, as_of):
    who = o["player_id"]
    club, player = key(o["team_name"]), key(o["player"])
    if (
        not club
        or not player
        or not key(o.get("opponent_name"))
        or key(o.get("opponent_name")) == club
        or not who.startswith("valorant:underdog:")
        or not o["event_id"].startswith("valorant:underdog:")
    ):
        return
    choices = set(names.get((club, player), ()))
    known = _KNOWN.get(who.split(":")[-1])
    if known:
        if (club, player) != (known[0], known[2]):
            return
        choices.add(("valorant:vlr:" + known[3], known[1]))
    if len(choices) != 1:
        return
    pid, tag = choices.pop()
    return _log(o, pid, tag, history, as_of)


def _log(o, pid, tag, history, as_of, normalize=key):
    player = normalize(o["player"])
    now = instant(as_of)
    if not now < instant(o["start"]) or not 0 <= (now - instant(o["observed_at"])).total_seconds() <= 300:
        return
    # Without a verified current fixture, exclude the entire preceding day,
    # not just rows with the same book event (IDs differ between sources).
    cutoff = now - timedelta(days=1)
    logs = [
        g
        for g in history(pid)
        if g["source"] == "vlr"
        and g["player_id"] == pid
        and g["event_id"].startswith("valorant:vlr:")
        and instant(g["start"]) < cutoff
        and max(instant(g["known_at"]), instant(g["observed_at"])) <= now
    ]
    if not logs:
        return
    last = max(logs, key=lambda r: (instant(r["start"]), instant(r["known_at"])))
    if (
        normalize(last["name"]) != player
        or normalize(last["team"]) != normalize(tag)
        or now - instant(last["start"]) > timedelta(days=42)
        or last["context"].get("completed") is not True
    ):
        return
    card = research.card(
        logs,
        "valorant",
        pid,
        o["stat"],
        o["line"],
        o["scope"],
        positions=settle.positions(o["scope"]),
        before=as_of,
        known_by=as_of,
        context_filter={"completed": True},
    )
    games = [[g["event_id"], g["start"], g.get("opponent"), g["value"]] for g in card["games"][:20]]
    if games:
        return dict(
            player_id=pid,
            event_id=o["event_id"],
            scope=o["scope"],
            stat=o["stat"],
            games=games,
            prior_only=True,
            pregame_at=as_of,
        )


def attach(directory, rows, as_of, room, seconds):
    if (
        os.environ.get("SPORTS_VAL_PRIOR_ONLY", "1") == "0"
        or room < 256
        or seconds <= 0
        or not (directory / "history.db").is_file()
    ):
        return 0
    todo = []
    for row in rows:
        o = row.get("offer") or {}
        link = row.get("link") or {}
        if (
            not any(k in row for k in ("research_log", "forecast", "join", "source_lock"))
            and isinstance(link, dict)
            and (not link or (set(link) == {"event_id"} and str(link["event_id"]).startswith("valorant:vlr:")))
            and o.get("sport") == "valorant"
            and o.get("platform") == "underdog"
            and o.get("scope") in ("maps1_2", "maps1_3")
            and o.get("stat") == "kills"
            and o.get("variant") == "standard"
            and (row.get("quote") or {}).get("fresh") is True
        ):
            todo.append(row)
    deadline = time.monotonic() + min(0.5, seconds)
    names = _directory(directory, instant(as_of), deadline) if todo else {}
    count = 0
    with store.history_batch() as read:

        def lookup(pid):
            return read(directory / "history.db", "valorant", pid, 200, as_of=as_of)

        for row in todo[:64]:
            if room < 256 or time.monotonic() >= deadline:
                break
            try:
                log = _prior(row["offer"], names, lookup, as_of)
                if not log:
                    continue
                if row.get("link"):
                    # A separate verified teammate can establish only the game ID.
                    eid = row["link"]["event_id"]
                    if any(game[0] == eid for game in log["games"]):
                        continue
                    log["event_id"] = eid
                size = len(json.dumps(log, ensure_ascii=True, allow_nan=False).encode()) + 48
                if size <= room and time.monotonic() < deadline:
                    row["research_log"] = log
                    room -= size
                    count += 1
            except (KeyError, TypeError, ValueError, OSError, sqlite3.Error):
                continue
    if any((r.get("offer") or {}).get("platform") == "prizepicks" for r in rows):
        try:
            from . import vlr_pp
            count += vlr_pp.attach(directory, rows, as_of, room, deadline)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, sqlite3.Error):
            pass
    return count
