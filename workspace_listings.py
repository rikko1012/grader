"""Read-only members' view of confirmed NBA / NFL periods and extra markets.

No vendor calls, projections, changes to the actionable index or slip reads.
The normal board can always be served if the additional inventory is absent.
"""

from concurrent.futures import Future
from datetime import datetime, timezone
import hashlib
import gzip
import itertools
import json
import math
import os
import re
import threading
import time

import workspace_sports as core
import workspace_points
from game_day import game_day
from history_point import derived_forecast, offer_stats, period_forecast, weighted
from history_point import ladders as pp_ladders
from history_point.offer_stats import binding as _binding


LIVE = {}
# Keep just the same compressed inventory already held by shared(), one per league.
# A 304 saves a potentially multi-MB transfer. It never extends an offer's lifetime.
_SOURCES = {}
_MERGES = {}  # Only in-flight joins of a specific snapshot and compressed inventory.
_MERGE_LOCK = threading.Lock()
_MERGE_ORDER = itertools.count()
_PUBLISHED = {}  # Last successful merge order per league, including empty withdrawals.
APPS = ("prizepicks", "underdog")
FRESH = 225                           # how long one merged view stands before it is worked out again
KEEP_S = 900                          # an app's lines stand this long after its list was read. The lists are read every 120 s, but a read that
#                                       fails or comes late is no word that a line is gone: that is said by two lists in a row (_pulled)
LATE_S = 240                          # a row's own end lies this much behind it: a kept answer is sent up to 45 s late (workspace_ready.GRACE_S)
#                                       and an open NBA / NFL page asks again every 120 to 150 s
MAX_COUNT = 16000
MAX_BYTES = 27_000_000
READ_TTL = 20
SKIP_S = 120                          # a view worked out this long ago is worked out again, changed or not


def keep_s():
    """SCOUT_LISTED_KEEP=0: an app's lines leave the board 225 s after its last list, as before."""
    return KEEP_S if os.environ.get("SCOUT_LISTED_KEEP", "1") != "0" else FRESH


def enabled():
    return os.environ.get("SCOUT_PERIOD_LISTINGS", "1") != "0"


def canonical_names_on():
    # sweep-1220 D9: a listing row bound to an ESPN player id shows the main board's name for that id.
    return os.environ.get("SCOUT_LISTING_CANON_NAMES", "1") != "0"


def _names(snap):
    """player key -> the one display name the main board uses (display only; a key with two names keeps neither)."""
    out = {}
    if not canonical_names_on():
        return out
    for x in (snap or {}).get("index", {}).values():
        k, n = x.get("pkey"), x.get("name")
        if isinstance(k, str) and k and isinstance(n, str) and n and len(n) <= 160 and "|" not in n:
            out[k] = n if out.get(k, n) == n else None
    return {k: n for k, n in out.items() if n}


def _ts(v):
    try:
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return int(dt.timestamp()) if dt.tzinfo else 0
    except (ValueError, OverflowError, OSError):
        return 0


def _iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


def _val(v):
    return type(v) in (int, float) and math.isfinite(v)


def _dump(data):
    return json.dumps(data, allow_nan=False, separators=(",", ":")).encode()


def _team(lg, t):
    if lg == "nfl":
        t = {"JAC": "JAX", "LA": "LAR"}.get(t, t)
    return core.team_code(lg, t)


def _offered(side):
    return side is True or (_val(side) and side > 0)


def _side(a):
    return {"offered": _offered(a), "payout": a if _val(a) and a > 0 else None, "price": None}


def _maps(lg, snap):
    pairs = {}
    identities = {}
    for x in (snap or {}).get("index", {}).values():
        e = x.get("e")
        if not e or e in pairs or not x.get("start"):
            continue
        try:
            r = json.loads(x["rec"])
            event = r["event"]
            # The chosen row may carry a provider-specific lock. It does not
            # belong to this canonical event's other books, props or periods.
            if x.get("lock_utc") and x["lock_utc"] == event.get("lock_utc") and x["start"] == event.get("start_utc"):
                event = dict(event, lock_utc=x["start"])
            key = (_ts(x["start"]), tuple(sorted(_team(lg, a) for a in event["teams"])))
            if key[0] and len(key[1]) == 2:
                pairs[e] = key
                identities[key] = None if key in identities else event
        except (TypeError, KeyError, ValueError):
            continue
    return identities


def _combo_groups(lg, rows, events, now):
    """Board filter only. A pair keeps its own event, line, and history identities."""
    if not events or lg not in ("nba", "nfl") or os.getenv("SCOUT_PP_COMBO_GAMES", "1") != "1":
        return {}
    fixtures, sides, pairs = {}, {}, []
    try:
        for r in rows:
            if not isinstance(r, list) or len(r) != 15 or not _val(r[1]) or r[1] <= now:
                continue
            gid = r[2]
            if not (isinstance(gid, str) and gid.isascii() and gid.isdigit() and len(gid) <= 20
                    and r[12] is True and r[13] is True):
                continue
            if r[14] == 1:
                if (r[8].startswith("pp_combo_") and " + " in r[4] and " @ " in r[6]
                        and len(r[5].split("/")) == 2 and sorted(r[5].split("/")) == sorted(r[6].split(" @ "))):
                    pairs.append(r)
                continue
            if r[14] != 0 or r[10] != "full_game":
                continue
            teams = tuple(sorted((r[5], r[6])))
            stamp = r[1], teams
            if fixtures.setdefault(gid, stamp) != stamp:
                fixtures[gid] = None
            sides.setdefault(gid, set()).add(r[5])
        out = {}
        for r in pairs:
            gid, clubs = r[2], tuple(sorted(r[5].split("/")))
            if fixtures.get(gid) != (r[1], clubs) or len(sides[gid]) != 2:
                continue
            key = r[1], tuple(sorted(_team(lg, t) for t in clubs))
            event = events.get(key)
            if (not event or event.get("id_kind") != "canonical" or event.get("status") != "scheduled"
                    or _ts(event.get("start_utc")) != r[1] or _ts(event.get("lock_utc")) != r[1]):
                continue
            eid = event["id"]
            if eid.startswith(lg + ":espn:") and eid.split(":")[-1].isdigit() and eid.count(":") == 2:
                out[r[0], gid, r[1], r[5], r[6]] = eid
        return out
    except (KeyError, TypeError, AttributeError, ValueError, IndexError):
        return {}


_NFIELDS = {
    "runner": ("Carries", "Rush yds", "Targets", "Catches", "Rec yds", "Rush + rec TD"),
    "receiver": ("Targets", "Catches", "Rec yds", "Rec TD", "Rush yds", "Rush TD"),
    "passer": ("Attempts", "Pass yds", "Pass TD", "INT thrown", "Rush yds", "Rush TD"),
    "defense": ("Tackles", "Solo", "Sacks", "INT", "Def TD"),
}


def _support(r, proof, now):
    """Separate schema. A component is never a result to compare to the line."""
    try:
        if r[14] or r[10] != "full_game" or os.environ.get("SPORTS_LISTED_NFL_BOXES", "1").strip().lower() not in ("1","true","on","yes"):
            return
        if (r[8], r[9]) == (offer_stats.UD_POINTS, "Fantasy Points"):
            view = {"QB": "passer", "RB": "runner", "FB": "runner", "WR": "receiver", "TE": "receiver"}.get(r[7])
        elif (r[8], r[9]) == ("rush_rec_td", "Anytime TD") and r[7] in (
            "S", "SS", "FS", "SAF", "CB", "DB", "LB", "ILB", "OLB", "DE", "DT", "NT", "DL"
        ):
            view = "defense"
        else:
            return
        item = (proof.get("supporting") or {}).get(_binding("nfl", r))
        if not item or not view:
            return
        pid, kind, gid, aid, games = item
        if (not isinstance(pid, str) or not pid.isdigit() or not 1 <= len(pid) <= 20 or kind != view
                or not all(isinstance(x, str) and 0 < len(x) <= 90 for x in (gid, aid)) or (gid, aid) != (r[2], r[3])
                or not isinstance(games, list) or not 1 <= len(games) <= 10):
            return
        labels = _NFIELDS[view]
        recent = []
        for date, opp, values in games:
            if (not isinstance(date, str) or len(date) != 10
                    or not 0 < _ts(date+"T00:00:00Z") < min(proof["at"], now, r[1])
                    or (recent and date >= recent[-1][0])
                    or not isinstance(opp, str) or not 2 <= len(opp) <= 4 or not opp.isalpha()
                    or not isinstance(values, list) or len(values) != len(labels)
                    or not any(_val(v) for v in values)
                    or any(v is not None and (not _val(v) or abs(v) > 2000
                           or (v < 0 and not label.endswith("yds"))
                           or (label == "Sacks" and int(2*v) != 2*v) or (label != "Sacks" and v != int(v))) for label, v in zip(labels, values))):
                return
            recent.append([date, _team("nfl", opp), values])
        return {"kind": view, "labels": labels, "games": recent}
    except (KeyError, AttributeError, TypeError, ValueError, OverflowError):
        return


def _box_rows(data, opponent):
    group = "Recorded game averages"
    rows = [{"group": group, "label": "Source", "value": "ESPN final boxes"}]
    games = data["games"]
    for i, label in enumerate(data["labels"]):
        vals = [g[2][i] for g in games if g[2][i] is not None]
        if vals:
            rows.append({"group": group, "label": label + " · " + str(len(vals)) + (" game" if len(vals)==1 else " games"),
                         "value": round(sum(vals)/len(vals), 2)})
    same = [g for g in games if g[1] == opponent]
    if same:
        rows.append({"group":group, "label":"Games vs " + opponent, "value": len(same)})
    return rows


def newest_on():
    """truth-1231: a list row shows the same finished games as the board row of its prop (sports/listed_newest.py). 0 = its own first list."""
    return os.environ.get("SCOUT_LISTED_NEWEST_1231", "1").strip().lower() not in ("0", "false", "off", "no")


def newest_grades_on():
    """SCOUT_LISTED_NEWEST_GRADES_1231=1: grades, chances and projections read those games too. Off: only the results on the card do."""
    return newest_on() and os.environ.get("SCOUT_LISTED_NEWEST_GRADES_1231", "0").strip() == "1"


# the stats of the history file (sports/markets.MARKETS): for these alone listed_newest can tell whether a list misses a game
_WHOLE = {"nba": frozenset(("points", "rebounds", "assists", "threes", "pra", "pr", "pa", "ra", "steals", "blocks", "stocks", "turnovers")),
          "nfl": frozenset(("pass_yds", "pass_att", "pass_cmp", "pass_td", "pass_int", "rush_yds", "rush_att", "rec", "rec_yds",
                            "rush_rec_yds", "pass_rush_yds", "targets"))}


def _part(lg, stat, period):
    """The games of this list were never compared with the player's own game log (touchdowns, longest plays, quarters, fantasy points):
    some can be missing, so no sentence may call them his last ones."""
    return newest_on() and lg in _WHOLE and (period != "full_game" or stat not in _WHOLE[lg])


def _newest(lg, r, proof, now, app, base):
    """The completed game log of a row whose own list (`base`, _history's answer) misses finished games, or None. Display only."""
    if not base[0] or not base[1] or not newest_on() or newest_grades_on() or r[14] or not isinstance(proof.get("newest"), dict):
        return None
    got = _completed(lg, r, proof, now, base[0])
    return got[1] if got and got[1] != base[1] else None


def _completed(lg, r, proof, now, pid):
    item = (proof.get("newest") or {}).get(_binding(lg, r))
    if not isinstance(item, list) or len(item) != 2:
        return None
    got = _checked(lg, r, [pid.rsplit(":", 1)[-1], *item], now)
    return got if got[0] == pid and got[1] else None


def _history(lg, r, proof, now, app=None):
    """history-p1 is computed upstream. No guessing at previously unbound facts."""
    if r[14] or not isinstance(proof, dict) or not offer_stats.accepts(lg, r, app):
        return None, [], None
    item = (proof.get("series") or {}).get(_binding(lg, r))
    if item is None and lg == "nba" and app == "prizepicks":
        from history_point import nba_forms
        item = nba_forms.lookup(proof, r, now)
    got = _checked(lg, r, item, now)
    return (newest_grades_on() and got[1] and _completed(lg, r, proof, now, got[0])) or got


def _checked(lg, r, item, now):
    if not item or not isinstance(item, list) or len(item) != 3:
        return None, [], None
    pid, series, point = item
    if not str(pid).isdigit() or not isinstance(series, list) or len(series) > 20:
        return None, [], None
    games = []
    prev = None
    try:
        for date, opp, value in series:
            if (
                not _val(value)
                or not isinstance(opp, str)
                or not opp
                or not isinstance(date, str)
                or len(date) != 10
                or not 0 < _ts(date + "T00:00:00Z") < min(now, r[1])
                or prev
                and date > prev
            ):
                return None, [], None
            # Consecutive NBA games can start early and late on one UTC
            # date. The worker orders by full start and checks event IDs.
            # Keep both only with two distinct, normalized opponents.
            club = _team(lg, opp)
            if date == prev and (
                lg != "nba" or not club or not games[-1][1] or games[-1][1] == club
                or (len(games) > 1 and games[-2][0] == date)
            ):
                return None, [], None
            prev = date
            games.append([date, club, value])
    except (TypeError, ValueError):
        return None, [], None
    if not (
        isinstance(point, dict)
        and games
        and point.get("n") == len(games)
        and point.get("through") == games[0][0]
    ):
        point = None
    if point and r[8] in offer_stats.EXACT:
        expected = weighted([game[2] for game in games])
        if expected is None or point.get("projection") != round(expected, 2):
            point = None
    return lg + ":player:espn:" + str(pid), games, point


def _tallies(series, line, period, period_label):
    values = [g[2] for g in series]
    history = {
        "scope": period,
        "scope_label": period_label,
        "recent": None,
        "avg": sum(values[:10]) / len(values[:10]) if values else None,
    }
    for n in (5, 10, 20):
        xs = values[:n]
        history["l" + str(n)] = (
            {
                "n": len(xs),
                "over": sum(x > line for x in xs),
                "under": sum(x < line for x in xs),
                "push": sum(x == line for x in xs),
            }
            if xs
            else None
        )
    return history


def _record(lg, app, at, r, events, proof, now, names=None, *,
            variant="standard", public_id=None, verified=None, newest=None):
    key, start, gid, aid, who, club, opp, role, stat, label, period, line, o, u, combo = r[:15]
    lock = r[15] if len(r) == 16 else start
    if not _val(lock) or not now < lock <= start:
        return
    if (
        not _val(start)
        or start <= now
        or not _val(line)
        or not (_offered(o) or _offered(u))
        or not all(
            isinstance(x, str) and x and len(x) <= 160 and "|" not in x
            for x in (key, gid, aid, who, club, opp, stat, label)
        )
        or not isinstance(role, str)
        or period not in core.PERIOD
        or combo not in (0, 1)
    ):
        return
    team, other = (_team(lg, club), _team(lg, opp)) if not combo else (club, opp)
    pair = tuple(sorted((team, other)))
    event = events.get((start, pair)) if not combo else None
    if event and (
        event.get("status") != "scheduled" or _ts(event.get("lock_utc") or event.get("start_utc")) <= now
    ):
        return
    if not event:
        tag = "combo" if combo else "fixture"
        eid = lg + ":" + tag + ":" + core._hash(start, pair, app if combo else "", gid if combo else "")
        event = {
            "id": eid,
            "id_kind": "provider",
            "start_utc": _iso(start),
            "lock_utc": _iso(start),
            "status": "scheduled",
            "label": other if combo else " vs ".join(pair),
            "teams": list(pair) if not combo else club.split("/"),
            "competition": lg.upper(),
            "best_of": None,
        }
    if lock < start and lock < _ts(event.get("lock_utc") or event.get("start_utc")):
        event = {**event, "lock_utc": _iso(lock)}
    if verified is None:
        verified = _history(lg, r, proof, now, app)
        newest = _newest(lg, r, proof, now, app, verified) if isinstance(proof, dict) else None
    pid, series, point = verified
    period_form = None
    if (lg == "nfl" and app == "prizepicks" and role == "QB" and not pid and not series
            and not combo and isinstance(proof, dict) and proof.get("nfl_period_forms") and 0 <= now - at < FRESH):
        from history_point import nfl_period_form
        period_form = nfl_period_form.checked(proof, r, event, now, _team, _ts)
        if period_form:
            pid = period_form[0]
    bound = pid is not None
    pid = pid or lg + ":" + app + ":" + aid
    pkey = core._norm(pid)
    if bound and names:
        # The app may drop a suffix or accents (Nikola Jokic, Marvin Harrison). Same id, same name.
        who = names.get(pkey) or who
    side_kind = core.line_type_of(dict(p=app, v=variant, o=[_offered(o), _offered(u)]))
    rid = public_id or "i-" + hashlib.sha256(_dump([lg, app, key, aid, gid, stat, period])).hexdigest()[:24]
    revision = "d-" + (core._hash(key, line, o, u, start, lock) if variant == "standard"
                       else core._hash(key, line, o, u, start, lock, variant))
    offer = {
        "platform": app,
        "platform_label": core.book_label(app),
        "offer_id": rid,
        "revision": revision,
        "revision_kind": "exact",
        "line": line,
        "seen_at": _iso(at),
        "over": _side(o),
        "under": _side(u),
        "moved_from": None,
        "moved_at": None,
    }
    period_label = core.PERIOD[period]
    history = _tallies(series, line, period, period_label)
    short = "Research" if series else "Line only"
    if combo:
        reason = "Combined line for the listed players. Individual player grades do not apply."
    elif series:
        reason = "Results use this stat and period. This line has no verified grade."
    else:
        reason = "The app lists this line. Matching results are not available for this stat and period."
    scout = {
        "side": None,
        "p_side": None,
        "p_over": None,
        "p_under": None,
        "p_push": None,
        "grade": None,
        "units": None,
        "projection": None,
        "range80": None,
        "stake_reason": None,
        "model_version": None,
        "forecast_at": None,
        "read_rev": "line-only",
        "hold": {
            "label": short if side_kind == "standard" else side_kind.capitalize(),
            "short": short,
            "reason": reason,
        },
        "validation": {"kind": "no_forecast", "label": short, "detail": reason},
    }
    rec = {
        "sport": lg,
        "key": "|".join([event["id"], pkey, stat, period, str(line)]),
        "event": event,
        "player": {
            "id": pid,
            "key": pkey,
            "name": who,
            "team": team,
            "opponent": other,
            "role": "" if combo else role,
            "team_abbr": team,
        },
        "market": {
            "stat": stat,
            "stat_label": label,
            "period": period,
            "period_label": period_label,
            "line_type": side_kind,
        },
        "offer": offer,
        "scout": scout,
        "history": history,
        "market_chance": None,
        "state": {"kind": "ok", "reason": None},
        "research_only": True,
        "slip_ok": False,
        "view_only": not series,
        "inventory_only": True,
        "inventory_until": int(at + keep_s() + (LATE_S if keep_s() != FRESH else 0)),
    }
    if point:
        workspace_points.attach(rec, point)
    if period_form:
        nfl_period_form.bind(rec, period_form, now, _ts, FRESH)
    if series and _part(lg, stat, period):
        rec["history_part"] = True
    if newest:
        # The grade reads `history`. grade_every.view puts these counts in its place once the row is read.
        rec["history_newest"] = _tallies(newest, line, period, period_label)
    return rid, rec, newest or series


def ruled_out_on():
    """fix-labels-1220 (D7): a listed row of a player Sports holds as ruled out for this game (av-1) states that fact
    (default ON; SCOUT_LISTED_RULED_OUT=0 = the row's research wording as before)."""
    return os.environ.get("SCOUT_LISTED_RULED_OUT", "1") != "0"


def _ruled_out(index, snap=None):
    """{(event id, player id): (av-1 code, text)} from the primary board's own quotes (workspace_sports stamps x["av"] on a
    quote whose only Sports signal is the av-1 hold), then - sweep-1220 D7 - Sports' per-game av-1 list (snap["av_events"],
    the same availability.hold call) for a player with no primary quote at all. A quote's own code wins where both name him."""
    out = {}
    if not ruled_out_on():
        return out
    av = (snap or {}).get("av_events") if isinstance(snap, dict) else None
    for eid, held in (av.items() if isinstance(av, dict) else ()):
        # workspace_sports._av_events_of stores (code, text) pairs; anything else (a raw {"b", "t"} dict from a foreign
        # snapshot) is skipped, never raised: one bad entry must not cost the whole listings build (view() -> 503)
        for pid, hit in (held.items() if isinstance(held, dict) else ()):
            if isinstance(hit, (tuple, list)) and len(hit) == 2 and hit[0] in core.HOLD_SHORT:
                out[(eid, pid)] = (hit[0], hit[1])
    for x in (index or {}).values():
        code = x.get("av") if isinstance(x, dict) else None
        if code in core.HOLD_SHORT and x.get("e") and x.get("pid"):
            out[(x["e"], x["pid"])] = (code, x.get("av_t"))
    return out


def _twin_point(lg, r, proof):
    """Today's average of the same player and stat in the other period (first quarter, first half), or None."""
    twin = list(r)
    twin[10] = "q1" if r[10] == "first_half" else "first_half"
    item = (proof.get("series") or {}).get(_binding(lg, twin))
    return item[2] if isinstance(item, list) and len(item) == 3 else None


def _touchdowns(lg, app, r, proof, now):
    """The player's touchdowns in each of his last full games, checked as the row's own history is, or None."""
    if lg != "nfl" or r[8] != "rush_rec_td":
        return None
    twin = list(r)
    twin[10] = "full_game"
    return [g[2] for g in _history(lg, twin, proof, now, app)[1]] or None


def _apply_ruled_out(rec, ruled):
    hit = ruled.get((rec["event"]["id"], rec["player"]["id"])) if ruled else None
    if not hit:
        return
    code, text = hit
    short, reason = core.HOLD_SHORT[code], text or core.HOLD_SHORT[code]
    sc = rec["scout"]
    sc["hold"] = dict(sc["hold"], short=short, reason=reason)
    sc["validation"] = dict(sc["validation"], label=short, detail=reason)
    rec.pop("point_estimate", None)       # no form projection for a player ruled out of this game
    rec.pop("pair_form", None)
    rec.pop("nfl_period_form", None)


def _base_id(app, key):
    return core.row_id_of(app, ("pp:" if app == "prizepicks" else "ud:") + key)


def promotion_terms(rec):
    """A matching provider key alone is insufficient if a fixture or participant was replaced."""
    try:
        event, pl, market, o = rec["event"], rec["player"], rec["market"], rec["offer"]
        if (not event["id"].startswith("nba:espn:") or not event["id"][9:].isdecimal()
                or not pl["id"].startswith("nba:player:espn:") or not pl["id"].split(":")[-1].isdecimal()
                or not pl["team"] or not pl["opponent"] or event.get("status") != "scheduled"
                or market["period"] != "full_game" or market["line_type"] != "standard"
                or o["platform"] != "prizepicks" or o["revision_kind"] != "exact" or not o["revision"]
                or not all(o[k]["offered"] is True and o[k].get("payout") is None and o[k].get("price") is None
                           for k in ("over", "under"))):
            return None
        return (event["id"], event["start_utc"], event["lock_utc"], pl["id"], pl["team"], pl["opponent"],
                market["stat"], o["line"])
    except (KeyError, TypeError, AttributeError, IndexError):
        return None  # optional retirement proof cannot hide an ordinary offer


def _provider_start(x, r, book):
    """Match the exact earlier PP/UD start only on the same primary single-player offer."""
    lock = x.get("lock_utc")
    if (not lock or book not in ("prizepicks", "underdog") or book != x.get("p") or r[14] != 0
            or x.get("line_type") != "standard" or not _val(r[1]) or not 0 < r[1] < _ts(x.get("start"))
            or not isinstance(r[0], str) or not r[0] or _base_id(book, r[0]) != x.get("rid")
            or not all(isinstance(a, str) and a for a in (r[4], r[5], r[6], x.get("name")))
            or r[4].casefold() != x["name"].casefold()):
        return False
    # Neither the time the price was seen nor a 16th-field expiry proves a new fixture.
    typed = core._pickem_start({"source_start_utc": lock, "p": book})
    if not typed or typed.timestamp() != r[1]:
        return False
    try:
        rec = json.loads(x["rec"])
        event, player = rec["event"], rec["player"]
        lg = event["competition"].lower()
        return (lg in ("nba", "nfl") and event["status"] == "scheduled"
                and event["id"] == x["e"] and event["start_utc"] == x["start"] and event["lock_utc"] == lock
                and rec["offer"]["offer_id"] == x["rid"] and rec["offer"]["platform"] == book
                and player["name"] == x["name"]
                and _team(lg, r[5]) == _team(lg, player["team"])
                and _team(lg, r[6]) == _team(lg, player["opponent"]))
    except (KeyError, ValueError, TypeError, AttributeError):
        return False


def _same(x, r, snap, book):
    """The app's newest list still shows this board row: the same number, game time and sides."""
    healthy = (snap.get("feeds") or {}).get(book, {}).get("state", "ok") == "ok"
    return healthy and (
        len(r) == 15
        and x.get("l") == r[11]
        and x.get("scope") == r[10]
        and x.get("st") == r[8]
        and (_ts(x.get("start")) == r[1] or _provider_start(x, r, book))
        and list(map(bool, x.get("o") or [])) == list(map(_offered, r[12:14]))
    )


def _skip(x, r, at, snap, book):
    """Prefer an exact active primary row. Never transfer a grade to another number."""
    if x.get("started") or "rec" not in x:
        return True
    if _same(x, r, snap, book):
        return True
    old = json.loads(x["rec"])
    return _ts(old["offer"]["seen_at"]) >= at


def seen_again_on():
    """SCOUT_LISTED_SEEN=0: a board row keeps the time of the last full board, although the app listed it again since."""
    return os.environ.get("SCOUT_LISTED_SEEN", "1") != "0"


def _seen(rec):
    """(first byte, last byte, epoch seconds) of the offer's read time inside a record's bytes, or None."""
    i = rec.find(b'"seen_at":"', max(0, rec.find(b'"offer":{')))
    j = rec.find(b'"', i + 11) if i >= 0 else -1
    return None if j < 0 else (i + 11, j, _ts(rec[i + 11:j].decode("ascii", "replace")))


def _restamp(rec, at):
    """(record bytes read at `at`, True) of a row the app's newest list shows unchanged; (rec, False) when the row is as new already."""
    got = _seen(rec)
    if not got or got[2] >= int(at):
        return rec, False
    return rec[:got[0]] + _iso(int(at)).encode() + rec[got[1]:], True


def _payouts(rec, r):
    """(over, under) of the app's newest list when an Underdog multiplier changed under the same number, else None."""
    old, new = rec.get("offer") or {}, [_side(v)["payout"] for v in r[12:14]]
    was = [(old.get(k) or {}).get("payout") for k in ("over", "under")]
    return tuple(new) if new != was and all((a is None) == (b is None) for a, b in zip(new, was)) else None


def _reprice_revision(x, offer, pays):
    """Use the full board's revision for the exact new pair, never the display clock."""
    base = offer.get("revision")
    q = dict(r=x.get("r"), l=x.get("l"), v=x.get("variant"), o=x.get("o"), m=x.get("m"), d=x.get("d"))
    if base and core.offer_rev(q) == base:
        return core.offer_rev(dict(q, m=pays))
    # A legacy snapshot may not contain the native fields. Bind its full
    # revision to both payouts instead of guessing any missing values.
    return "d-" + core._hash("repriced", base, offer.get("offer_id"), offer.get("line"), pays)


def _with_payout(rec, pays, revision=None):
    """That row at its new payout: the break-even, the edge and the parity block are worked out again from it. The side, chance,
    letter and stake belong to the number and stay."""
    import board_parity
    import payout_modifiers
    o = rec["offer"]
    rec = dict(rec, offer=dict(o, revision=revision or _reprice_revision({}, o, pays),
                                **{k: dict(o[k], payout=p) for k, p in zip(("over", "under"), pays) if o.get(k)}))
    board_parity.attach(rec)
    payout_modifiers.attach(rec)
    return rec


PULLED_S, PULLED_MIN_SHARE, NOW_S = 90, 0.6, 300


def pulled_on():
    """SCOUT_LISTED_PULLED=0: a line the app took down stays on the board until the next full board, as before."""
    return os.environ.get("SCOUT_LISTED_PULLED", "1") != "0"


def _pulled(lg, index, stats, seen, at_of):
    """({board row the app's newest list no longer shows: since when}, {those taken off the board}). A row leaves only when two different
    lists in a row, 90 s or more apart, lack it, and those lists show most of the board's other rows of that app (a short or half-read
    list never empties a board). Regular lines only: the lists carry no goblins, demons or boosts."""
    was = (LIVE.get(lg) or {}).get("missing") or {}
    missing, total = {}, {}
    for key, x in index.items():
        app = key[0]
        if app not in at_of or "rec" not in x or x.get("started"):
            continue
        total[app] = total.get(app, 0) + 1
        if key in seen:
            continue
        kind = "missing_standard" if b'"line_type":"standard"' in x["rec"] else "missing_other"
        stats[app][kind] = stats[app].get(kind, 0) + 1
        read = _seen(x["rec"])
        if kind == "missing_standard" and read and read[2] < int(at_of[app]):
            missing[key] = was.get(key, at_of[app])
    whole = {a for a, n in total.items() if stats[a]["again"] + stats[a]["replaced"] >= PULLED_MIN_SHARE * n}
    gone = {k for k, since in missing.items() if k[0] in whole and at_of[k[0]] - since >= PULLED_S} if pulled_on() else set()
    for key in gone:
        stats[key[0]]["pulled"] = stats[key[0]].get("pulled", 0) + 1
    return missing, gone


def _now(lg):
    """The newest merged view, while it is new enough to say what the apps show at this moment."""
    v = LIVE.get(lg)
    return v if v and time.time() - v["at"] < NOW_S else None


def gone(lg, book, rid):
    """The app took this board row down (or moved it to another number) since the last full board."""
    v = _now(lg)
    return bool(v) and (book, rid) in v["omit"]


def card_omissions(lg, book, rid, snap=None):
    """Exact withdrawals affecting the opened row or its printed companion lines.

    A first absence is only in missing. Both moves and confirmed withdrawals
    are in omit. With no pinned source, filter the answer's actual rows.
    """
    omitted = (_now(lg) or {}).get("omit")
    if not omitted:
        return ()
    if snap is None:
        return omitted
    key = book, rid
    if key in omitted:
        return (key,)
    x = snap["index"].get(key)
    if not x:
        return ()
    prop = x["e"], x["pkey"], x["st"], x["scope"]
    return tuple((b, i) for b, i in snap.get("props", {}).get(prop, ()) if (b, i) in omitted)


def now_row(lg, book, rid):
    """The row members read in place of board row `rid`, whose line its app has moved since the last full board, or the extra row with
    that id itself; None = there is none (pulled, or the board row still stands). One lookup, nothing is built."""
    v = _now(lg)
    entry = v["cards"].get((book, (v.get("moved") or {}).get((book, rid), rid))) if v else None
    return json.loads(entry[0]) if entry else None


def drop_legs(lg, legs):
    """Auto-build's legs without the ones the app has pulled, moved or repriced since the last full board (the same list when none)."""
    v = _now(lg) if lg in ("nba", "nfl") else None
    out = (v["omit"] | set(v.get("payouts") or ())) if v else ()
    legs = [x for x in legs if (x.get("book"), x.get("row_id")) not in out] if out else legs
    if lg in ("nba", "nfl") and any(str(x.get("row_id")).startswith("i-") for x in legs):       # gen-2: a line only those lists have
        legs = [x for x in legs if not str(x.get("row_id")).startswith("i-") or _still(v, x)]
    return legs


def _still(v, leg):
    """The app's newest list has this very offer (its number and both multipliers are in the revision), read recently enough to be tracked."""
    entry = v["cards"].get((leg.get("book"), leg.get("row_id"))) if v and time.time() < v["stop"] else None
    return bool(entry and leg.get("revision")) and b'"revision":' + _dump(leg["revision"]) in entry[0]


def confirmed(lg, book, rid):
    """When the app's newest list showed this board row unchanged (epoch seconds), or None."""
    v = LIVE.get(lg)
    return (v.get("again") or {}).get((book, rid)) if v and seen_again_on() else None


def payout(lg, book, rid):
    """(over, under) multipliers the app shows now when they changed since the last full board, else None."""
    v = _now(lg)
    return (v.get("payouts") or {}).get((book, rid)) if v and seen_again_on() else None


def confirm(lg, book, rid, doc, *, view=None):
    """The card's answer with the time the app last listed its line, and the payout it shows now (the document itself is shared and
    stays as it is)."""
    # Read time, multipliers and revision must belong to a single publication.
    v = LIVE.get(lg) if view is None else view
    key = book, rid
    at = (v.get("again") or {}).get(key) if v and seen_again_on() else None
    r = doc.get("record") if isinstance(doc, dict) else None
    o = (r or {}).get("offer") or {}
    if (not at or not o.get("seen_at") or _ts(o["seen_at"]) >= int(at)
            or o.get("platform", book) != book or o.get("offer_id", rid) != rid):
        return doc
    pays, now = (v.get("payouts") or {}).get(key), {"seen_at": _iso(int(at))}
    proof = (v.get("payout_revisions") or {}).get(key)
    if pays and (time.time() - v["at"] >= NOW_S or (proof and (proof[0] != o.get("revision") or proof[2] != pays))):
        return doc
    r = dict(r, offer=dict(o, **now))
    if pays:
        r = _with_payout(r, pays, proof[1] if proof else None)
    mine = dict(now, **({k: r["offer"][k] for k in ("over", "under")} if pays else {}))
    rows = []
    for b in doc.get("books") or ():
        if (isinstance(b, dict) and b.get("row_id") == rid and b.get("platform", book) == book
                and b.get("line", o.get("line")) == o.get("line")
                and b.get("revision", o.get("revision")) == o.get("revision")):
            b = dict(b, **mine)
            if pays and "revision" in b:
                b["revision"] = r["offer"]["revision"]
        rows.append(b)
    return dict(doc, record=r, **({"books": rows} if doc.get("books") else {}))


def current_primary(lg, snap, book, x):
    """Resolve a saved native pick against the same terms the member sees.

    A different publication, an expired reprice, or an unresolved revision
    must not revive the old payout. Never mutate the shared index.
    """
    if book != "underdog":
        return x
    v = LIVE.get(lg) or {}
    key = book, x["rid"]
    if key in (v.get("omit") or ()):
        return None
    pays = (v.get("payouts") or {}).get(key)
    if not pays or not seen_again_on():
        return x
    proof = (v.get("payout_revisions") or {}).get(key)
    if (not proof or v.get("gen") != snap.get("gen") or proof[0] != x.get("rev") or proof[2] != pays
            or time.time() - v["at"] >= NOW_S or "rec" not in x):
        return None
    rec = confirm(lg, *key, {"record": json.loads(x["rec"])}, view=v)["record"]
    o = rec["offer"]
    if o["revision"] != proof[1] or tuple(o[k].get("payout") for k in ("over", "under")) != pays:
        return None
    return dict(x, rev=proof[1], m=list(pays), rec=_dump(rec))


def state():
    """For the admin page: what the apps' newest lists say about the rows on the board."""
    now = time.time()
    return {"on": enabled(), "seen_again": seen_again_on(),
            "pulled": pulled_on(), **{lg: {"age_s": round(now - v["at"]), "apps": v.get("stats")} for lg, v in list(LIVE.items()) if v}}


def _period_portrait(verified, lg, app, row, rec, evidence):
    """Index photo references privately. Do not change the offer or its research identity."""
    pid = rec["player"]["id"]
    if pid != f"{lg}:{app}:{row[3]}" or row[14] or not row[7]:
        return
    ev = rec["event"]["id"]
    if not ev.startswith(lg + ":espn:"):
        return
    token = hashlib.sha256(_dump([lg, app, *row[:9], row[10]])).hexdigest()[:24]
    athlete = evidence.get(token)
    if not isinstance(athlete, str) or not athlete.isascii() or not athlete.isdigit() or not 1 <= len(athlete) <= 12:
        return
    link = (lg + ":player:espn:" + athlete, ev)
    if verified.setdefault(pid, link) != link:
        verified[pid] = None


def _card_groups(lg, body, extra, players, index, omit, stamped):
    """Byte ranges in this exact listing, in board order. No extra copy of the records.

    Group more broadly than grade_every.person so every spelling, provider,
    period and namesake participates in the same identity checks. A player key
    crossing names cannot safely be split. Leave those cards to the full board.
    """
    import grade_every

    def rows():
        for i, row in enumerate(extra):
            # Only the additional ladder leads are assembled outside this pass.
            if i < len(players):
                yield (*players[i], row)
            else:
                player = json.loads(row)["player"]
                yield player["key"], player["name"], row
        for key, x in index.items():
            if key not in omit:
                yield x["pkey"], x["name"], stamped.get(key) or x["rec"]

    try:
        start = body.index(b'"records":[') + len(b'"records":[')
        groups, seen, blocked = {}, {}, set()
        for key, name, row in rows():
            if not key or not name or not body.startswith(row, start):
                return None
            who = grade_every._name(lg, name)
            first = seen.setdefault(key, who)
            if first != who or " + " in name:
                blocked.update((who, first))
            end = start + len(row)
            groups.setdefault(who, []).append((start, end))
            start = end + 1
        if body[start - 1:start] != b"]":
            return None
        for who in blocked:
            groups.pop(who, None)
        return body, groups
    except (ValueError, KeyError, TypeError, AttributeError, IndexError):
        return None  # Older or incomplete indexes still use the full-board pass.


def build(lg, snap, src, now):
    """Create once per refresh. Reuse the canonical bytes of every unaffected record."""
    if not isinstance(src, dict) or not isinstance(src.get("books"), list):
        return None
    proof = src.get("research")
    if (
        not isinstance(proof, dict)
        or proof.get("league") != lg
        or proof.get("v") != 1
        or not _val(proof.get("at"))
        or not 0 <= now - proof["at"] < 2400
        or not isinstance(proof.get("series"), dict)
    ):
        proof = {}
    events = _maps(lg, snap)
    names = _names(snap)
    index = (snap or {}).get("index", {})
    ruled = _ruled_out(index, snap)
    full_games = period_forecast.full_games(index) if lg in ("nba", "nfl") and derived_forecast.on(lg) else None
    sums = proof.get("period_sums") or {}
    counts = {}
    keep = keep_s()
    limit = math.inf                                     # the first moment a shown extra line has to leave
    # the first moment anything here can come out differently: a list or a history gets too old, a game day begins, a line locks
    hold = (now // 86400 + 1) * 86400
    pair_until = math.inf
    proof_until = proof["at"] + 2400 if proof else None
    if proof_until is not None:
        # An already assembled view must not extend its proof across a cache hit.
        # Rebuilding can keep the same open offers without the expired research.
        limit = min(limit, proof_until)
    seen = set()
    omit = set()
    moved = {}                                           # board row -> the extra row that stands in its place (the app's new number)
    again, stamped, stats, payouts, at_of = {}, {}, {}, {}, {}
    payout_revisions = {}
    cards = {}
    pp_sources = {}
    prove_pp = lg == "nba" and os.environ.get("SCOUT_PP_PROMOTION_1229", "1") != "0"
    supporting = {}
    pair_details = {}
    fantasy_details = {}
    pp_extra = None
    display_games = {}
    ladders, ladder_cards = {}, {}
    extra, players = [], []
    allocated = 0
    portraits = {}
    import major_portraits
    portrait_rows = set()
    witnesses = {}
    verified = {}
    evidence = proof.get("photo_ids")
    if (not isinstance(evidence, dict) or len(evidence) > 2048
            or os.environ.get("SCOUT_PERIOD_PORTRAITS", "1") == "0"):
        evidence = {}
    for entry in src["books"]:
        if not isinstance(entry, dict):
            continue
        app, at, rows = entry.get("book"), entry.get("at"), entry.get("rows")
        if _val(at):
            hold = min(hold, at + keep) if now - at < keep else hold
            if at > now:
                hold = now
        if (
            app not in APPS
            or entry.get("league") != lg
            or entry.get("v") != 1
            or not _val(at)
            or not 0 <= now - at < keep
            or not isinstance(rows, list)
            or len(rows) > MAX_COUNT
            or app in counts
        ):
            continue
        counts[app] = 0
        groups = _combo_groups(lg, rows, events, now) if (
            app == "prizepicks" and now - at < FRESH and not src.get("_no_groups")
        ) else {}
        if app == "prizepicks" and entry.get("ladders"):
            pp_extra = entry
        if app == "prizepicks" and os.environ.get("SCOUT_PERIOD_PORTRAITS", "1") != "0":
            witnesses = major_portraits.witnesses(lg, entry, snap)
        duo = {}
        if lg in ("nba", "nfl") and app == "prizepicks" and proof.get("pair_games"):
            from history_point import paired_games
            duo = paired_games.cards(rows, proof, index, events, now, lambda t: _team(lg, t), _ts, lg, entry)
        got = stats[app] = dict(read_at=int(at), listed=len(rows), again=0, replaced=0, payout_moved=0)
        pair_counts = None
        if lg in ("nba", "nfl") and app == "prizepicks":
            # Same-build counters for the private app list status. The card
            # has separate pair receipts, never a single-player history.
            staged = proof.get("pair_games")
            pair_counts = got["pairs_at_build"] = dict(
                proof_at=proof.get("at"), staged=len(staged) if isinstance(staged, dict) else 0,
                confirmed=len(duo), listed=0, cards=0, shared_games=0)
        at_of[app] = at
        last = LIVE.get(lg) or {}                   # the same read against the same board: its payout changes are known already
        known = (last.get("payouts") or {}) if last.get("gen") == (snap or {}).get("gen") and (
            (last.get("stats") or {}).get(app) or {}).get("read_at") == int(at) else None
        for r in rows:
            try:
                if not isinstance(r, list) or len(r) not in (15, 16):
                    continue
                if app == "prizepicks" and not pp_ladders.current_clock(entry, r, now):
                    continue
                orig = app, _base_id(app, r[0])
                if orig in seen:
                    continue
                seen.add(orig)
                x = index.get(orig)
                if x and _skip(x, r, at, snap, app):
                    if "rec" in x and not x.get("started") and _same(x, r, snap, app):
                        got["again"] += 1
                        fresh, newer = _restamp(x["rec"], at) if seen_again_on() else (None, False)
                        if newer:
                            again[orig], stamped[orig] = at, fresh
                            if app == "underdog" and (known is None or orig in known):
                                rec = json.loads(fresh)
                                pays = _payouts(rec, r)
                                if pays:
                                    rev = _reprice_revision(x, rec["offer"], pays)
                                    payout_revisions[orig] = rec["offer"]["revision"], rev, pays
                                    payouts[orig], stamped[orig] = pays, _dump(_with_payout(rec, pays, rev))
                                    got["payout_moved"] += 1
                    continue
                item = _record(lg, app, at, r, events, proof, now, names)
                if not item:
                    continue
                rid, rec, series = item
                pair_shared = None
                if r[14] and groups:
                    game = groups.get((r[0], r[2], r[1], r[5], r[6]))
                    if game:
                        rec["board_game"] = game
                        display_games[rec["event"]["id"]] = game
                if r[14] and app=="prizepicks" and not series:
                    # The worker has already computed both components. A missing
                    # extension must leave the original line-only record intact.
                    from history_point import paired
                    if duo and (detail := duo.get(paired.signature(lg, r))):
                        chart = detail[1]
                        if lg == "nfl":
                            # Individual NFL rows use JAX. Keep the exact PP fixture,
                            # pair, price and revision while joining these same slots.
                            if "JAC" in r[5].split("/") and paired.parse(lg, r, now):
                                clubs = "/".join(p["team"] for p in chart["players"])
                                if clubs == "/".join(_team(lg, c) for c in r[5].split("/")):
                                    rec["player"].update(team=clubs, team_abbr=clubs)
                            chart = dict(chart, valid_until=detail[0], offer_id=rid, market=r[8],
                                         revision=rec["offer"]["revision"], event=rec["event"]["id"])
                        pair_details[app, rid] = detail[0], _dump(chart)
                        pair_shared = bool(chart.get("common"))
                    form=paired.checked(lg,app,r,src.get("pair_forms"),now)
                    if form and form["valid_until"] > now + READ_TTL and allocated + 1800*len(rows) < MAX_BYTES:
                        pair_until = min(pair_until, form["valid_until"])
                        if lg == "nfl":
                            form = dict(form, offer_id=rid, revision=rec["offer"]["revision"],
                                        event=rec["event"]["id"], market=r[8], line=r[11])
                        rec["pair_form"]=form
                        why="Sum of two players’ recent form for this stat. No grade or stake."
                        rec["scout"]["hold"].update(label="Form total",short="Form total",reason=why)
                        rec["scout"]["validation"].update(label="Form total",detail=why)
                if lg == "nfl" and app == "underdog" and not series:
                    boxes = _support(r, proof, now)
                    if boxes:
                        # Preserve provider links and keys. Do not join a different player card or offer.
                        reason = ("Defensive results only. Return TDs do not measure rushing or receiving TDs."
                                  if boxes["kind"] == "defense" else
                                  # fix-labels-1220 (D4): a definite fact, never hedge wording on a member page
                                  "Individual stats shown. No grade for this fantasy line.")
                        rec["scout"]["hold"].update(short="Player stats", reason=reason)
                        rec["scout"]["validation"].update(label="Player stats", detail=reason)
                        rec["related_games"] = len(boxes["games"])
                        supporting[app,rid] = _dump(boxes)
                if not r[14]:
                    _apply_ruled_out(rec, ruled)
                    if full_games and rec.get("point_estimate"):
                        derived_forecast.attach(rec, full_games, sums.get(_binding(lg, r)),
                                                _twin_point(lg, r, proof) if r[10] in period_forecast.PERIODS else None,
                                                _touchdowns(lg, app, r, proof, now))
                blob = _dump(rec)
                if allocated + len(blob) > MAX_BYTES:
                    if display_games:
                        return build(lg, snap, dict(src, _no_groups=True), now)
                    if src.get("pair_forms"):
                        # Preserve the whole ordinary board before any optional extension.
                        return build(lg, snap, dict(src, pair_forms=None), now)
                    raise OverflowError("oversize extra inventory")
                allocated += len(blob)
                if x:
                    omit.add(orig)
                    moved[orig] = rid
                    got["replaced"] += 1
                cards[app, rid] = (blob, _dump(series), r[0])     # r[0]: the app's own id of this offer (a link only)
                if prove_pp and app == "prizepicks" and not r[14] and len(pp_sources) < 2048:
                    # Opaque source key already derived from the app's native id.
                    # No raw card, player data payload or alternate label survives here.
                    if terms := promotion_terms(rec):
                        pp_sources[rid] = (orig[1], int(at), terms)
                if series and r[8] in offer_stats.FANTASY and proof.get("fantasy_parts"):
                    from history_point import fantasy
                    evidence_row = fantasy.capture(lg, app, r, proof, rec, cards[app, rid], now, _team)
                    if evidence_row:
                        fantasy_details[app, rid] = evidence_row
                extra.append(blob)
                players.append((rec["player"]["key"], rec["player"]["name"]))
                portrait_rows.add(major_portraits.row(rec))
                if app == "prizepicks" and witnesses:
                    major_portraits.observe(verified, witnesses, lg, r, rec)
                # Keep artwork separate from the member record, keyed by the ID we actually displayed.
                if isinstance(entry.get("images"), dict):
                    pid = rec["player"]["id"]
                    urls = entry["images"].get(f"{lg}:{app}:{r[3]}")
                    if isinstance(urls, list):
                        portraits.setdefault(pid, []).extend(u for u in urls[:2] if isinstance(u, str) and len(u) <= 600
                                                               and bool(r[14]) == ("/CMBO_group_" in u)
                                                               and u not in portraits.get(pid, ()) and len(portraits[pid]) < 2)
                if evidence:
                    try:
                        _period_portrait(verified, lg, app, r, rec, evidence)
                    except (TypeError, ValueError, IndexError, KeyError, AttributeError):
                        pass  # Optional art cannot cost a row or compromise its expiry.
                counts[app] += 1
                if pair_counts is not None and r[14]:
                    pair_counts["listed"] += 1
                    if pair_shared is not None:
                        pair_counts["cards"] += 1
                        if pair_shared:
                            pair_counts["shared_games"] += 1
                limit = min(limit, at + keep, _ts(rec["event"].get("lock_utc") or rec["event"]["start_utc"]))
            except (TypeError, ValueError, IndexError, KeyError, AttributeError):
                continue
    missing, pulled = _pulled(lg, index, stats, seen, at_of)
    omit |= pulled
    if pp_extra:
        # First assemble ordinary lines, activity and withdrawal decisions. A
        # discounted line must not change any of those or evict another app.
        import workspace_ladders
        try:
            def lead_portrait(row, record):
                portrait_rows.add(major_portraits.row(record))
                if witnesses:
                    major_portraits.observe(verified, witnesses, lg, row, record)

            pack = workspace_ladders.collect(lg, pp_extra, snap, events, proof, now, names, ruled,
                                             cards, moved, MAX_BYTES - allocated, renewed=stamped, lead_index=ladder_cards,
                                             lead_portrait=lead_portrait)
            if pack:
                ladders, additional, pictures, expiry, result = pack
                if display_games:
                    # Alternate-only leads share the provider event ID only
                    # when game, clock and team order all agree. No re-keying.
                    for i, raw in enumerate(additional):
                        if b':combo:' not in raw:
                            continue
                        rec = json.loads(raw)
                        game = display_games.get(rec["event"]["id"])
                        if game:
                            additional[i] = _dump(dict(rec, board_game=game))
                            result["board_bytes"] += len(additional[i]) - len(raw)
                    if (result["ignored"].get("board_room")
                            or result["board_bytes"] > min(MAX_BYTES - allocated, workspace_ladders.MAX_BOARD)):
                        return build(lg, snap, dict(src, _no_groups=True), now)
                counts["prizepicks"] += len(additional)
                stats["prizepicks"]["ladders"] = result
                extra.extend(additional)
                for pid, urls in pictures.items():
                    if urls:
                        portraits.setdefault(pid, urls)
                limit = min(limit, expiry)
        except (TypeError, ValueError, KeyError, AttributeError, IndexError, OverflowError):
            stats["prizepicks"]["ladders"] = {"error": "invalid_inventory"}
    if not cards and not stamped and not missing and not ladders:
        return None
    if snap and snap.get("body"):
        raw = snap["body"]
        first, boundary, rest = raw.partition(b'"records":[')
        if not boundary:
            return None
        if not omit and not stamped:                       # the board's own bytes, with the extra rows in front
            body = b"".join((first, boundary, b",".join(extra), b"" if rest.startswith(b"]") else b",", rest))
        else:
            # workspace_sports emits the index in the same order as its body.
            # Decline replacement on an older/foreign schema rather than drop a market.
            records = [x["rec"] for x in index.values()]
            length = sum(map(len, records)) + max(0, len(records) - 1)
            if rest[length : length + 1] != b"]":
                return None
            cursor = 0
            for record in records:
                if not rest.startswith(record, cursor):
                    return None
                cursor += len(record) + 1
            body = b"".join(
                (
                    first,
                    boundary,
                    b",".join(extra + [stamped.get(k) or x["rec"] for k, x in index.items() if k not in omit]),
                    rest[length:],
                )
            )
    else:
        body = b'{"sport":' + _dump(lg) + b',"feeds":{},"platforms":{},"records":[' + b",".join(extra) + b"]}"
    # Keep recovered catches off the board. A plain history average on a
    # board row is a grade input, even in the absence of a projected point.
    catch_logs = {}
    if lg == "nfl" and proof.get("nfl_catch_games"):
        from history_point import nfl_catch
        catch_logs = nfl_catch.bind(src["books"], proof, events, now, _team, _ts, FRESH)
    return {
        "body": body,
        **({"nfl_catch_games": catch_logs} if catch_logs else {}),
        "card_groups": _card_groups(lg, body, extra, players, index, omit, stamped) if snap else None,
        "images": portraits,
        "portrait_rows": frozenset(portrait_rows),
        "period_portraits": verified,
        "cards": cards,
        "pp_sources": pp_sources,
        "ladders": ladders,
        "ladder_cards": ladder_cards,
        "supporting": supporting,
        "fantasy_details": fantasy_details,
        "pair_details": pair_details,
        "game_days": _game_days(lg, proof),
        "proof_until": proof_until,
        "stop": min(now + FRESH, limit),
        "limit": limit,
        "hold": min(hold, limit, pair_until - READ_TTL),
        # A pair starts its refresh one poll early. Only this interval is
        # distinguishable from all other holds, and never beyond the form.
        "pair_refresh": ((pair_until - READ_TTL, min(hold, limit, pair_until))
                         if pair_until - READ_TTL < min(hold, limit) else None),
        "full_at": now,
        "counts": counts,
        "omit": omit,
        "moved": moved,
        "again": again,
        "payouts": payouts,
        "payout_revisions": payout_revisions,
        "missing": missing,
        "stats": stats,
        "gen": (snap or {}).get("gen"),
        "at": now,
    }


def skip_on():
    """SCOUT_LISTED_SKIP=0: the merged board is worked out again every 20 s although neither the app lists nor the board changed."""
    return os.environ.get("SCOUT_LISTED_SKIP", "1") != "0"


def _again(cur, gen, tag, now):
    """The view of now when the sports service said "not modified", the board is the same and no line reached a time limit: what
    build() would answer, without unpacking and joining 15 MB of text. None = build it."""
    if not skip_on() or not cur or tag is None or cur.get("tag") != tag or gen is None or cur["gen"] != gen:
        return None
    if not cur["full_at"] <= now < min(cur["hold"], cur["full_at"] + SKIP_S):
        return None
    stop = min(now + FRESH, cur["limit"])
    return dict(cur, at=now, stop=stop, _poll_chain=core._poll_chain(cur, now, stop))


def _carry(lg, src, prior):
    """The sports service leaves an app's list out of its answer 225 s after the read. The list of the last answer stands in for it while
    it is young enough (keep_s), so a late or failed read never empties the board of that app's lines."""
    if prior is None or keep_s() == FRESH:
        return src
    have = {b.get("book") for b in src["books"] if isinstance(b, dict)}
    if have >= set(APPS):
        return src
    try:
        old, now = json.loads(gzip.decompress(prior)), time.time()
        kept = [b for b in old["books"] if b.get("book") in APPS and b["book"] not in have and _val(b.get("at")) and 0 <= now - b["at"] < KEEP_S]
    except (OSError, EOFError, ValueError, KeyError, TypeError, AttributeError):
        return src
    if not kept:
        return src
    return dict(src, books=[*src["books"], *kept], **({"research": old["research"]} if not src.get("research") and old.get("research") else {}))


def view(srv, lg, snap):
    if lg not in ("nba", "nfl") or not enabled():
        return None
    key = ("ws_period_listings", lg)
    gen = (snap or {}).get("gen")

    def fetch():
        tag, prior = _SOURCES.get(lg, (None, None))
        src, got = core.call(srv, "/api/sports/board", {"league": lg, "part": "inventory"}, etag=tag, timeout=2)
        if src is core._NOT_MODIFIED and tag and prior is not None:
            return 200, prior
        if not isinstance(src, dict) or not isinstance(src.get("books"), list):
            # An older server can return a different board part. No usable
            # inventory. Negative-cache it for the normal polling interval.
            _SOURCES.pop(lg, None)
            return 404, b""
        src = _carry(lg, src, prior)
        raw = gzip.compress(_dump(src), compresslevel=1)
        if got:
            _SOURCES[lg] = (got, raw)
        else:
            _SOURCES.pop(lg, None)
        return 200, raw

    def merge(raw, order):
        try:
            src = _SOURCES.get(lg)
            if src and src[1] is not raw:
                return 503, b""  # A new source superseded this one while a reader waited.
            tag = src[0] if src else None
            new = _again(LIVE.get(lg), gen, tag, time.time())
            if new is None:
                new = build(lg, snap, json.loads(gzip.decompress(raw)), time.time())
                if new:
                    new["tag"] = tag
        except Exception:
            return 503, b""
        current = LIVE.get(lg)
        # Preserve byte identity for exact matches. Keep large comparisons
        # outside the lock that protects publication order.
        if current and new and current["body"] == new["body"]:
            new["body"] = current["body"]
            if new.get("card_groups"):
                new["card_groups"] = new["body"], new["card_groups"][1]
        with _MERGE_LOCK:
            current = LIVE.get(lg)
            if current and (current["gen"] or 0) > (gen or 0) and current["stop"] > time.time():
                return 503, b""
            published_gen, published_order = _PUBLISHED.get(lg, (None, -1))
            if published_order > order and (published_gen or 0) >= (gen or 0):
                # A later merge already replaced this exact board's listing,
                # possibly removing its last offer. Keep that newer result.
                return (200 if published_gen == gen else 503), b""
            LIVE[lg] = new
            _PUBLISHED[lg] = gen, order
        return 200, b""

    def refresh():
        # Keep the original turn across source waits and any expiry recheck.
        order = next(_MERGE_ORDER)
        try:
            # One upstream read per sport, independent of which browser,
            # price-age rebuild or UI generation got here first.
            reply = srv.shared(key + ("source",), fetch, ttl=READ_TTL)
            code, raw = reply
            if code != 200:
                # Preserve the identity of a skipped optional read through
                # both shared keys. A provider failure keeps its backoff.
                return reply if reply is getattr(srv, "_ADMISSION_BUSY", None) else (code, b"")
        except Exception:
            return 503, b""
        # A refresh already running at kickoff and an expiring reader use
        # different outer cache keys. Join only identical work, retaining no
        # inventory or answer after the merge. A changed source runs separately.
        identity = lg, gen, id(snap), id(raw)
        with _MERGE_LOCK:
            pending = _MERGES.get(identity)
            if pending is None:
                _MERGES[identity] = flight = Future()
        if pending is not None:
            reply = pending.result()
            current = LIVE.get(lg)
            if (reply[0] == 200 and current and current["gen"] == gen
                    and time.time() >= min(current["stop"], current["hold"])):
                # The merge itself crossed an expiry. Re-evaluate with the
                # caller's clock so unaffected offers can still be shown.
                return merge(raw, order)
            return reply
        try:
            reply = merge(raw, order)
            flight.set_result(reply)
            return reply
        finally:
            with _MERGE_LOCK:
                _MERGES.pop(identity, None)
            if not flight.done():
                flight.set_result((503, b""))

    prev = LIVE.get(lg)
    # A quote can cross the age limit inside a shared cache window.
    # Keep the remaining app available without carrying the older book.
    expiring = prev and prev["gen"] == gen and prev["stop"] <= time.time()
    try:
        merge_key = key + ((gen, prev["stop"]) if expiring else (gen,))
        srv.shared(merge_key, refresh, ttl=5 if expiring else READ_TTL)
        if prev and gen is not None and prev["gen"] == gen and LIVE.get(lg) is prev:
            import workspace_ready
            workspace_ready.join_ending_listing(srv, merge_key, prev)
    except Exception:
        pass
    v = LIVE.get(lg)
    if v and v["gen"] == gen and v["at"] <= time.time() < v["stop"]:
        return v


def line(view, book, rid):
    if book == "prizepicks" and (str(rid).startswith("i-v-") or (view and rid in (view.get("ladders") or {}))):
        import workspace_ladders
        if workspace_ladders.special(rid):
            view = workspace_ladders.resolve(view, rid, time.time())
            if view is None:
                return None
        return workspace_ladders.attach(view, rid, _line(view, book, rid))
    return _line(view, book, rid)


def _game_days(lg, proof):
    """{UTC day: ((away, home, the day at the arena), ...)} of the research file's games. {} = a file from before."""
    out = {}
    raw = proof.get("game_days")
    for day, games in (raw.items() if isinstance(raw, dict) else ()):
        got = []
        for g in games if isinstance(games, list) and len(games) <= 64 else ():
            m = re.fullmatch(r"([^@ ]+)@([^@ ]+) (\d\d:\d\d)", g if isinstance(g, str) else "")
            if m:
                got.append((_team(lg, m[1]), _team(lg, m[2]), game_day(f"{day}T{m[3]}:00+00:00", lg)))
        if got:
            out[day] = tuple(got)
    return out


def _dated(days, game, team, *, row=None):
    """One printed game with its own calendar day, and home / away where this one match says it. The stored series keeps the UTC day (every
    proof is bound to it); a game the file does not name, or names twice with two answers, stays as it was."""
    day, opp = row[:2] if row else (game["date"], game["opponent"])
    hits = [g for g in days.get(day, ()) if opp and opp in g[:2]]
    if len(hits) > 1:
        hits = [g for g in hits if team in g[:2] and team != opp] or hits
    if hits and len({g[2] for g in hits}) == 1:
        day = hits[0][2]
        if row:
            return [day, *row[1:]]
        return dict(game, date=day, **({"home": hits[0][0] == opp} if len(hits) == 1 else {}))
    return row or game


def _line(view, book, rid):
    entry = (view or {}).get("cards", {}).get((book, rid))
    if not entry or time.time() >= view["stop"]:
        return None
    r = json.loads(entry[0])
    if _ts(r["event"].get("lock_utc") or r["event"]["start_utc"]) <= time.time():
        return None
    results = r.get("history_newest") or r["history"]
    games = [dict(date=g[0], opponent=g[1], value=g[2]) for g in json.loads(entry[1])]
    recovered = False
    if not games and view.get("nfl_catch_games") and time.time() < (view.get("proof_until") or 0):
        from history_point import nfl_catch
        proof = nfl_catch.detail(view["nfl_catch_games"], book, entry[2], r, time.time())
        if proof:
            games = [dict(date=g[0], opponent=g[1], value=g[2]) for g in proof]
            recovered = True
    market = r["market"]
    period = market["period"]
    context = [{"label": "Period", "value": market["period_label"], "group": "Game log"}]
    if games:
        context.append(
            {
                "label": "Source",
                "value": "ESPN final box scores"
                if period == "full_game"
                else "ESPN plays matched to final box scores",
                "group": "Game log",
            }
        )
        context.append({"label": "Recorded games", "value": len(games), "group": "Game log"})
        if recovered:
            context.append({"label": "Latest game", "group": "Game log",
                            "value": "Catch before a fumble verified against both passing and receiving totals."})
    pair=r.get("pair_form")
    if pair and time.time()>=pair["valid_until"]:
        r.pop("pair_form")
        why="Combined line for the listed players. Individual player grades do not apply."
        r["scout"]["hold"].update(label="Line only",short="Line only",reason=why)
        r["scout"]["validation"].update(label="Line only",detail=why)
    elif pair:
        context.extend({"group":"Form total","label":part["name"],
                        "value":f'{part["mean"]:.2f} · {part["n"]} games'}      # "through" is a UTC day: an evening game reads a day late
                       for part in pair["components"])
    if r["player"]["role"] and not pair:
        context.append({"label": "Role", "value": r["player"]["role"], "group": "Player"})
    import workspace_h2h

    opp = r["player"]["opponent"]
    other = view.get("supporting", {}).get((book, rid))
    if other and not games:
        context.extend(_box_rows(json.loads(other), opp))
    meetings = [g for g in games if g["opponent"] == opp]
    hh = workspace_h2h.h2h(meetings, opp, r["offer"]["line"]) if meetings else None
    doc = {
        "record": r,
        "forecast": None,
        "history": {
            "series": games,
            "tally": results["l10"],
            "avg": results["avg"],
            "scope": period,
        },
        "context": {"rows": context},
        "books": [
            {
                **r["offer"],
                "row_id": rid,
                "key": r["key"],
                "line_type": market["line_type"],
                "scout_side": None,
                "p_side": None,
                "grade": None,
            }
        ],
        "market_books": {"same": [], "other": []},
        "h2h": hh,
        "market": {"available": False, "reason": "No verified price for this exact market."},
    }
    if recovered:
        # The opened card uses the current cut. Leave r and its grading
        # inputs, player ID, quote revision and hold entirely unchanged.
        sample, line = [g["value"] for g in games[:10]], r["offer"]["line"]
        doc["history"].update(avg=sum(sample) / len(sample), tally=dict(
            n=len(sample), over=sum(x > line for x in sample),
            under=sum(x < line for x in sample), push=sum(x == line for x in sample)))
    if other and not games:
        doc["related_boxes"] = json.loads(other)
        doc["history"]["unavailable"] = r["scout"]["validation"]["detail"]
    audit = view.get("fantasy_details", {}).get((book, rid))
    if audit and games:
        from history_point import fantasy
        fantasy.explain(doc, entry, audit, time.time())
        if detail := doc["history"].get("fantasy"):
            for row in context:
                if row["label"] == "Source":
                    row["value"] = detail["source"]
    # Last: every check above compares the stored UTC days. The card prints the arena's day, as its research tabs do (game_day.py).
    if days := view.get("game_days"):
        team = r["player"]["team"]
        games[:] = [_dated(days, g, team) for g in games]
        if hh:
            doc["h2h"] = workspace_h2h.h2h([g for g in games if g["opponent"] == opp], opp, r["offer"]["line"])
        if boxes := doc.get("related_boxes"):
            boxes["games"] = [_dated(days, None, team, row=g) for g in boxes["games"]]
    detail = view.get("pair_details", {}).get((book, rid))
    if detail and not games and time.time() < detail[0]:
        doc["pair_history"] = pair = json.loads(detail[1])
        if pair["common"]:
            context.append(dict(group="Shared games", label="Combined totals",
                                value=" · ".join(str(g["value"]) for g in pair["common"])))
        context.extend(dict(group="Individual games", label=p["name"],
                            value=" · ".join(str(g["value"]) for g in p["games"])) for p in pair["players"])
    import role_context
    return 200, _dump(role_context.enrich(workspace_h2h.enrich(doc)))
