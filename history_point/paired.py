"""Display contract for two independently observed full-game form means.

No historical result, payout, direction or letter is inferred for a pair.
"""

import hashlib
import json
import math
import os
import time
from datetime import date, datetime, timezone

VERSION = "paired-p1"
TTL = 225
DIRECTORY = "paired-forms-1214"
MAX_BYTES = 380_000
# Only exact, identified native stat + display-label pairs. No fantasy, TD
# participation, ranges, first or last events, discounts or partial games.
LABELS = {
    "nba": [
        ("Points", "Points", "points"),
        ("Rebounds", "Rebounds", "rebounds"),
        ("Assists", "Assists", "assists"),
        ("3-PT Made", "3PTM", "threes"),
    ],
    "nfl": [
        (lab, lab + " (Combo)", stat)
        for lab, stat in [
            ("Pass Yards", "pass_yds"),
            ("Receiving Yards", "rec_yds"),
            ("Rush Yards", "rush_yds"),
            ("INT", "pass_int"),
            ("FG Made", "field_goals"),
            ("Kicking Points", "kicking_points"),
            ("PAT Made", "extra_points"),
            ("Punts", "punts"),
        ]
    ],
}
TYPES = {
    (
        league,
        "pp_combo_" + hashlib.sha256((source + " (Combo)|" + label).encode()).hexdigest()[:16],
        label,
    ): stat
    for league, items in LABELS.items()
    for source, label, stat in items
}


def number(x):
    return type(x) in (int, float) and abs(x) < 1e12 and math.isfinite(x)


def active():
    return os.getenv("SPORTS_PAIRED_FORMS", "1") == "1"


def signature(league, r):
    return hashlib.sha256(
        json.dumps([league, "prizepicks", r], separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def parse(league, r, now):
    if not (
        type(r) is list
        and len(r) in (15, 16)
        and r[14] == 1
        and r[10] == "full_game"
        and r[12] is True
        and r[13] is True
        and number(r[1])
        and now + 5 < r[1] < now + 8 * 86400
        and (len(r) == 15 or number(r[15]) and now + 5 < r[15] <= r[1])
        and number(r[11])
        and 0 < r[11] < 5000
        and all(
            isinstance(r[i], str) and 0 < len(r[i]) <= 160 and r[i].strip() == r[i]
            for i in (0, 2, 3, 4, 5, 6, 8, 9)
        )
        and all(r[i].isdigit() and len(r[i]) <= 20 for i in (0, 2, 3))
    ):
        return
    stat = TYPES.get((league, r[8], r[9]))
    names = r[4].split(" + ")
    teams = r[5].split("/")
    event = r[6].split(" @ ")
    if not stat or len(names) != 2 or len(teams) != 2 or len(event) != 2 or set(teams) != set(event):
        return
    if len(set(teams)) != 2 or any(
        not t.isascii() or not 2 <= len(t) <= 5 or not t.isupper() or not t.isalpha() for t in teams
    ):
        return
    if league == "nba" and "LA" in teams:
        return
    if names[0].casefold() == names[1].casefold() or any(
        not n.strip() or n != n.strip() or "+" in n or len(n) > 80 for n in names
    ):
        return
    return stat, tuple(zip(names, teams))


def checked(league, app, r, proof, now):
    """A missing, expired or corrupt optional estimate leaves the line as is."""
    if app != "prizepicks" or not active() or not proof:
        return
    try:
        parsed = parse(league, r, now)
        if (
            not parsed
            or proof.get("v") != VERSION
            or proof.get("sport") != league
            or not number(proof["at"])
            or not 0 <= now - proof["at"] < TTL
        ):
            return
        item = proof["pairs"].get(signature(league, r))
        if not item:
            return
        stat, slots = parsed
        if (
            item["stat"] != stat
            or not number(item["seen"])
            or not item["seen"] <= proof["at"] <= now < item["seen"] + TTL
        ):
            return
        parts = item["players"]
        if not isinstance(parts, list) or len(parts) != 2:
            return
        clean = []
        for (name, team), term in zip(slots, parts):
            x = term["mean"]
            n = term["n"]
            if not (
                term["name"] == name
                and term["team"] == team
                and number(x)
                and abs(x) <= 2000
                and (x >= 0 or stat in ("rush_yds", "rec_yds", "pass_yds"))
                and type(n) is int
                and 3 <= n <= 20
                and type(term["through"]) is str
                and date.fromisoformat(term["through"])
                <= datetime.fromtimestamp(item["seen"], timezone.utc).date()
            ):
                return
            clean.append(dict(name=name, team=team, mean=round(x, 2), n=n, through=term["through"]))
        value = round(sum(x["mean"] for x in clean), 2)
        if not number(item["total"]) or value != item["total"]:
            return
        return dict(model=VERSION, projection=value, components=clean, valid_until=item["seen"] + TTL)
    except (AttributeError, TypeError, KeyError, IndexError, ValueError, OverflowError, OSError):
        return


def include(original, root, lg, read, now=None):
    """Read only the constant-size, short-lived extension. Never run trials on a page request."""
    if lg not in ("nba", "nfl") or not active():
        return original
    now = now if now is not None else time.time()
    try:
        status, raw, kind = original
        if (
            status != 200
            or not isinstance(raw, bytes)
            or not raw.startswith(b'{"books":[')
            or not raw.endswith(b"}")
        ):
            return original
        path = root / DIRECTORY / (lg + ".json")
        if path.stat().st_size > MAX_BYTES:
            return original
        payload = read(path)
        if len(payload) > MAX_BYTES:
            return original
        extra = json.loads(payload)
        if not (
            extra.get("sport") == lg
            and extra.get("v") == VERSION
            and number(extra.get("at"))
            and 0 <= now - extra["at"] < TTL
            and isinstance(extra.get("pairs"), dict)
            and extra["pairs"]
        ):
            return original
        return (
            status,
            raw[:-1]
            + b',"pair_forms":'
            + json.dumps(extra, separators=(",", ":"), allow_nan=False).encode()
            + b"}",
            kind,
        )
    except (ValueError, OSError, TypeError, AttributeError, OverflowError, RecursionError):
        return original
