"""Retractions of previously confirmed NBA starters, for cached estimates only.

No availability or bench inference. Both fives must be in the committed
archive. Keep this producer independent of forecast and history imports.
"""
import json
import os
import re
import sqlite3
import tempfile
from collections import Counter
from datetime import timedelta
from pathlib import Path

from . import config, identity, nba_lineups as feed

MAX_BYTES = 32768
MAX_ROWS = 128
LOOKBACK = 12  # Within a single 60-minute pregame window, normally four passes.
SIDES = ("home", "away")
FIELDS = ("event", "player", "start", "home", "away", "team", "prior", "seen")
_INVALID = (ValueError, TypeError, AttributeError, OverflowError, KeyError, IndexError)


def _clock(value):
    t = feed.utc(value)
    if feed.iso(t) != value:
        raise ValueError("noncanonical news clock")
    return t


def _id(value):
    if feed._id(value) != value:
        raise ValueError("noncanonical identity")
    return value


def _verified(row, tip, pair, archive):
    seen, start, source, version, digest, raw = row
    at = _clock(seen)
    if (source != feed.PROVIDER or version != archive.VERSION or start != feed.iso(tip)
            or not tip - feed.WINDOW <= at < tip or archive._hash(raw) != digest):
        return None
    s = json.loads(raw)
    if (s.get("withdrawn") or s.get("absent") or s.get("truncated")
            or s["version"] != feed.KIND or s["platform"] != feed.PROVIDER
            or type(s["status"]) is not int or s["status"] != 1
            or s["start"] != start or s["day"] != feed.eastern(tip).strftime("%Y%m%d")
            or s["day"] != feed.eastern(at).strftime("%Y%m%d")
            or not re.fullmatch(r"[0-9]{10}", s["game"]) or not int(s["game"])):
        return None
    modified, response, scraped = (_clock(s[k]) for k in ("modified_at", "response_at", "scraped_at"))
    if not at - feed.AGE <= modified <= response <= scraped <= at:
        return None
    if (tuple((s[k]["abbr"], _id(s[k]["id"])) for k in SIDES) != pair
            or _id(s["home"]["nba"]) == _id(s["away"]["nba"])):
        return None
    # A verified five on one team does not require the other team's lineup.
    ids, nba = set(), set()
    for side in SIDES:
        if "starters" not in s[side]:
            continue
        five = s[side]["starters"]
        if not isinstance(five, list) or len(five) != 5 or {p["position"] for p in five} != feed.POSITIONS:
            return None
        for p in five:
            if (_id(p["espn"]) in ids or _id(p["nba"]) in nba
                    or not at - feed.AGE <= _clock(p["source_at"]) <= modified
                    or not at - timedelta(hours=12) <= _clock(p["roster_at"]) <= at):
                return None
            ids.add(p["espn"])
            nba.add(p["nba"])
    return s if ids else None


def _removed(old, new):
    if (old["game"] != new["game"] or any(old[k]["nba"] != new[k]["nba"] for k in SIDES)
            or old["modified_at"] >= new["modified_at"] or old["scraped_at"] >= new["scraped_at"]
            or old["response_at"] > new["response_at"]):
        return
    # A retained ID must identify the same person and team across sources.
    espn, nba = {}, {}
    for s in (old, new):
        for k in SIDES:
            for p in s[k].get("starters", ()):
                a, b = p["espn"], p["nba"]
                if espn.setdefault(a, (b, k)) != (b, k) or nba.setdefault(b, (a, k)) != (a, k):
                    return
    for side in SIDES:
        if "starters" not in old[side] or "starters" not in new[side]:
            continue
        before = {p["espn"]: p["source_at"] for p in old[side]["starters"]}
        after = {p["espn"]: p["source_at"] for p in new[side]["starters"]}
        leaving, entering = before.keys() - after.keys(), after.keys() - before.keys()
        if (not entering or any(after[k] < before[k] for k in before.keys() & after.keys())
                or min(after[k] for k in entering) <= max(before[k] for k in leaving)):
            continue
        for pid in sorted(leaving):
            yield side, identity.player_id("nba", pid)


def _starter_bound(con, eid, player, side, old, current, prior, following, archive):
    """A direct ESPN starter can supply nmr-1's clock just after the NBA five.

    The official substitution is already proved. Only extend its prior clock
    for the same starter, while that five was current, never past the incoming
    player's source time or across another official observation.
    """
    players = old[side]["starters"]
    previous = {p["espn"] for p in players}
    incoming = min(p["source_at"] for p in current[side]["starters"] if p["espn"] not in previous)
    end = min(following, incoming)
    if end <= prior:
        return prior
    try:
        rows = con.execute(
            """SELECT observed_at, start_at, source, version, content_hash, payload FROM news
               WHERE sport='sports' AND league='nba' AND subject=? AND kind='lineup' AND scope=? AND event=?
                 AND observed_at>? AND observed_at<? ORDER BY observed_at DESC, id DESC LIMIT 2""",
            (player, "event:nba:" + eid, eid, prior, end),
        ).fetchall()
        if not rows or (len(rows) == 2 and rows[0][0] == rows[1][0]):
            return prior
        seen, start, source, version, digest, raw = rows[0]
        at = _clock(seen)
        if (source != "espn summary" or start != old["start"] or version != archive.VERSION
                or archive._hash(raw) != digest or any(at - _clock(p["source_at"]) > feed.AGE for p in players)):
            return prior
        item = json.loads(raw)
        if (item.get("team") == old[side]["abbr"] and item.get("starter") is True
                and (item.get("active") is None or item["active"] is True)
                and (item.get("did_not_play") is None or item["did_not_play"] is False)
                and not any(item.get(k) for k in ("absent", "withdrawn", "truncated"))):
            return seen
    except (*_INVALID, sqlite3.Error):
        pass  # Optional corroboration must not cancel the official correction.
    return prior


def changes(con, eid, pair, tip, observed, snap, archive):
    """Read only committed rows. A repeated HTTP read never advances seen."""
    if con.in_transaction:
        return []
    subject = "nba:espn:" + _id(eid)
    rows = con.execute(
        """SELECT observed_at, start_at, source, version, content_hash, payload FROM news
           WHERE sport='sports' AND league='nba' AND subject=? AND kind=? AND scope=? AND event=?
             AND observed_at>=? ORDER BY observed_at DESC, id DESC LIMIT ?""",
        (subject, feed.KIND, "event:nba:" + eid, eid, feed.iso(tip - feed.WINDOW), LOOKBACK + 1),
    ).fetchall()
    if len(rows) < 2 or rows[0][-1] != archive._canon(snap):
        return []
    counts = Counter(r[0] for r in rows)
    seen = rows[0][0]
    if counts[seen] != 1 or _clock(seen) > observed:
        return []
    current = _verified(rows[0], tip, pair, archive)
    if not current:
        return []
    teams = {k: identity.team_id("nba", current[k]["id"]) for k in SIDES}
    result = []
    # Roster refreshes can create distinct starter_at clocks for the same five.
    for i, row in enumerate(rows[1:LOOKBACK], 1):
        prior = row[0]
        if prior >= seen or counts[prior] != 1:
            continue
        try:
            old = _verified(row, tip, pair, archive)
            if not old:
                continue
            for side, player in _removed(old, current):
                bound = _starter_bound(con, eid, player, side, old, current, prior, rows[i - 1][0], archive)
                result.append(dict(event=subject, player=player, start=current["start"], **teams,
                                   team=teams[side], prior=bound, seen=seen))
        except _INVALID:
            continue
    return result


def _keep(row, wall):
    try:
        if (set(row) != set(FIELDS) or row["home"] == row["away"] or row["team"] not in (row["home"], row["away"])
                or not re.fullmatch(r"nba:espn:[1-9][0-9]{0,11}", row["event"])
                or not re.fullmatch(r"nba:player:espn:[1-9][0-9]{0,11}", row["player"])
                or not all(re.fullmatch(r"nba:team:espn:[1-9][0-9]{0,11}", row[k]) for k in SIDES)):
            return False
        prior, seen, start = (_clock(row[k]) for k in ("prior", "seen", "start"))
        return start - feed.WINDOW <= prior < seen <= wall + timedelta(seconds=1) and seen < start and wall < start
    except _INVALID:
        return False


def publish(changes, wall):
    """Only the pregame writer publishes. Readers always see a complete file."""
    dest = config.DATA_DIR / "model" / "nba-starter-changes.json"
    original, previous = b"", []
    try:
        with dest.open("rb") as fh:
            original = fh.read(MAX_BYTES + 1)
        if len(original) <= MAX_BYTES:
            doc = json.loads(original)
            if type(doc["v"]) is int and doc["v"] == 1 and isinstance(doc["rows"], list):
                previous = doc["rows"][:MAX_ROWS]
    except (FileNotFoundError, KeyError, ValueError, TypeError):
        pass
    # First verified replacement for each original starter receipt wins.
    active = {}
    for row in (*previous, *changes):
        if _keep(row, wall):
            key = tuple(row[k] for k in FIELDS[:-1])
            active.setdefault(key, row)
    if not original and not active:
        return 0
    packed, size = [], len(b'{"v":1,"rows":[]}')
    for row in active.values():
        item = json.dumps(row, separators=(",", ":")).encode("ascii")
        size += len(item) + bool(packed)
        if len(packed) >= MAX_ROWS or size > MAX_BYTES:
            break
        packed.append(item)
    body = b'{"v":1,"rows":[' + b",".join(packed) + b"]}"
    if body != original:
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(dir=dest.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(body)
            os.replace(temp, dest)
        finally:
            Path(temp).unlink(missing_ok=True)
    return len(packed)
