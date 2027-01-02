"""ns-member-1: the web side of the hidden new sports (WNBA, CBB, CFB, MLB, NHL, Valorant, CoD) for the existing board, research
card, slip checks, tracking and settlement. Mirrors workspace_expansion's adapter contract; no new UI.

Switches (exact names, "1" = on, default OFF, read per call, zero I/O):
  SCOUT_NEWSPORT_MEMBER_<SPORT>   WNBA CBB CFB MLB NHL VALORANT COD - set on this web service AND the sports service. Off: the sport
                                  is not readable or slip-able here, its tab is absent from /me, and every route answers it exactly as an
                                  unknown sport. On: its rows come from the sports service's persisted member snapshot
                                  (/api/sports/newsports/board, sports/new_sports/member.py); a missing / stale snapshot shows no tab
                                  and the board answers 503 board_unavailable, as for the existing sports.

Nothing here grades, fits or forecasts: a row's letter / stake / slip_ok are the sports service's gradecore.new_sports_policy answer
for that row's exact cohort, and this side only ever REMOVES them (structural checks: sport, ids, revision, line, sides, variant,
ages). A slip leg is re-validated on the sports service (/api/sports/newsports/validate) against the current snapshot and policy;
a failed read refuses the leg (fail closed). Tracked legs settle from the sports service's append-only settlement receipts
(/api/sports/newsports/settle), also after a switch goes off.

ns-all-lines-1212 (owner 2026-12-12): every fresh offer of a switched-on sport is a row. An offer the snapshot could not join to a
forecast reads as main's ungraded rows ("No forecast" / "Stat not graded" / "Line not graded", workspace_sports.no_forecast): no
chance, view only. A joined row the policy gives no letter shows the model's own side and chances as soccer / tennis "Model
estimate" rows do (_estimate); letters, stakes and slips stay the policy's alone. The separate model_grade is only a
description of a shown probability. SCOUT_MODEL_BANDS=0 on either service rolls it back.
"""
import hashlib
import itertools
import json
import research_trends
import math
import os
import re
import time
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import lru_cache

from game_day import game_day
from offer_contracts import new_sports_prices as prices
from offer_contracts import cfb_fantasy_prices
from offer_contracts import pp_final, cfb_pairs
from price_contracts.nhl_clubs import _NHL_SHORT
import offer_sides
import units_all
import workspace_sports as remote

NEW_SPORTS = ("wnba", "cbb", "cfb", "mlb", "nhl", "valorant", "cod")
LABEL = {"wnba": "WNBA", "cbb": "CBB", "cfb": "CFB", "mlb": "MLB", "nhl": "NHL", "valorant": "Valorant", "cod": "CoD"}
ESPORTS = ("valorant", "cod")
SWITCH_PREFIX = "SCOUT_NEWSPORT_MEMBER_"
SCHEMA = "ns-member-snapshot-1"
Down = remote.Down
SNAP_TTL = 20                       # one shared read per sport per 20 s (single flight)
SNAPSHOT_MAX_AGE_S = 180            # = sports/new_sports/member.SNAPSHOT_MAX_AGE_S (pinned by a test)
SHOW_MAX_AGE_S = 120                # the tab shows only while the last good read is this recent
QUOTE_MAX_AGE_S = 300               # = member.QUOTE_MAX_AGE_S
FORECAST_MAX_AGE_S = 3 * 3600       # = member.FORECAST_MAX_AGE_S (the forecast's last confirmation)
SOURCE_MAX_AGE_S = 6 * 3600         # = member.SOURCE_MAX_AGE_S (the sport's history worker's last success)
MAX_ROWS = 7000                     # = sports/new_sports/member.MAX_ROWS (ns-estimates-1212: 2,000 clipped live CBB at 2,168 lines)
SETTLE_IDS = 40                     # = member.SETTLE_IDS_MAX
SETTLE_CALLS = 6
VARIANTS = ("standard",)
_FID_RE = re.compile(r"^nsf-[0-9a-f]{32}$")
_RID_RE = re.compile(r"^n-[0-9a-f]{24}$")
FULL = {"full_game": "Full game", "q1": "1st quarter", "first_half": "1st half", "first_period": "1st period"}
# ns-all-lines-1212: an unjoined row's coverage code (sports/new_sports/member.coverage) -> the pipeline text main's
# workspace_sports.no_forecast reads ("Stat not graded" / "Line not graded" / "No forecast")
NO_FORECAST = {"no_forecast": "", "stat_not_graded": "Market not supported", "line_not_graded": "Line not modelled"}
DISPLAY_MIN, DISPLAY_MAX = 0.001, 0.999   # = gradecore.dota_policy.DISPLAY_MIN / DISPLAY_MAX (pinned by a test)
_SNAP = {}
_PORTRAIT_GENERATIONS = itertools.count(1)
_PERIOD_LOCK = threading.Lock()


# /me is on the sign-in path. Never stack a remote timeout per enabled sport.
# One fixed pool and at most one outstanding task per sport for the entire
# process. The normal shared snapshot still owns its TTL, health and gate.
# Only two of the three allocation slots belong to discovery. A third
# inventory worker could consume the entire queue while the first two read,
# marking every later sport busy for two seconds without even starting it.
_INVENTORY_POOL = ThreadPoolExecutor(max_workers=2,thread_name_prefix="sport-inventory")
_INVENTORY_LOCK = threading.Lock()
_INVENTORY = {}


def me_nowait():
    """SCOUT_ME_NOWAIT (default on; "0" = as before): /me does not wait up to 1.5 s for a sport whose kept copy can be shown."""
    return os.environ.get("SCOUT_ME_NOWAIT", "1").strip().lower() not in ("0", "false", "off", "no")


def _readable(srv, sport):
    # This runs in the inventory pool, even after /me has returned. A member
    # opening the board takes priority over discovering another optional tab.
    import background_turn
    with background_turn.discovery():
        snap = snapshot(srv, sport)
        # A failed or deferred refresh can leave an older copy in _SNAP. An
        # open tab can stand by its own rules. A stale zero cannot end discovery.
        return snap is not None and (visible(sport) or (
            not background_turn.discovery_deferred() and 0 <= time.time() - snap["at"] < SNAP_TTL))


KNOWN_EMPTY_S = 300                 # a complete read without a single row stands this long as "nothing listed" while it is read again


def _known_empty(snap, now):
    """The last complete read ("at" moves on nothing else) listed nothing, and it is recent: every app that was read says so itself
    ("empty"). A missing copy, an app that was not read or whose lines only aged out ("failed", "stale") and an older zero stay unknown."""
    feeds = (snap or {}).get("feeds")
    return (bool(feeds) and not snap.get("rows") and not snap.get("index") and 0 <= now - snap["at"] < KNOWN_EMPTY_S
            and all(f.get("state") == "empty" for f in feeds.values()))


def inventory(srv, sports, budget=1.5, again=None):
    """(leagues listed now, one is still unread). `again`: a set that takes the leagues left out on a zero that is being read again."""
    from concurrent.futures import wait
    reads, listed = {}, set()
    for sport in sports:
        if sport not in enabled():
            continue
        snap = _SNAP.get(sport)
        now = time.time()
        if (snap is not None and 0 <= now - snap["at"] < SNAP_TTL
                and 0 <= now - snap["built_at"] <= SNAPSHOT_MAX_AGE_S):
            if visible(sport):
                listed.add(sport)
            continue
        shown = me_nowait() and snap is not None and visible(sport)
        empty = me_nowait() and _known_empty(snap, now)
        with _INVENTORY_LOCK:
            future = _INVENTORY.get(sport)
            if future is None or future.done():
                # mem-1223: the pool's answer is yes or no. It was the snapshot itself: a read that outlived the member's deadline
                # stayed here with a whole board (57 MB of college football) until that sport was asked for again.
                future = _INVENTORY_POOL.submit(_readable,srv,sport)
                _INVENTORY[sport] = future
        if shown:
            # The same test as after the timeout below, made before the wait: a tab with an open, in-date offer is listed now and its
            # copy is read again behind this answer. Not a retry: the member already has the tab.
            listed.add(sport)
        elif not empty:
            reads[sport] = future
        elif again is not None:         # empty a moment ago: read again behind this answer, and the page's own minute check finds it filled
            again.add(sport)
    if not reads:
        return listed, False
    done,pending=wait(reads.values(),timeout=max(0,budget))
    retry = bool(pending)
    for sport,future in reads.items():
        if future not in done:
            # The member deadline is shorter than a remote rebuild. Keep a tab
            # backed by an open, in-date offer while discovery finishes. Never
            # resurrect an empty, withdrawn, expired or switched-off snapshot.
            if sport in _SNAP and visible(sport):
                listed.add(sport)
            continue
        try:
            if not future.result():
                retry=True
            elif visible(sport):
                listed.add(sport)
        except Exception:
            retry=True
        finally:
            with _INVENTORY_LOCK:
                if _INVENTORY.get(sport) is future:
                    del _INVENTORY[sport]
    return listed,retry


def switch_name(sport):
    return SWITCH_PREFIX + sport.upper()


def enabled(env=None):
    """The new sports whose member switch is on (env only, no I/O)."""
    env = os.environ if env is None else env
    return tuple(s for s in NEW_SPORTS if (env.get(switch_name(s)) or "").strip() == "1")


def reset():
    _SNAP.clear()


def _ts(v):
    return _ts_text(v if type(v) is str else str(v))


@lru_cache(maxsize=8192)
def _ts_text(v):
    """boards-1223: a college football board reads 79,000 times and only some 4,000 different ones; each is worked out once."""
    try:
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return d.timestamp() if d.tzinfo is not None else None


def _num(v):
    return not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)


def period_label(scope):
    """full_game -> Full game; map1 -> Map 1; maps1_2 -> Maps 1-2 (the esports scopes the other esports show)."""
    if scope == "series":
        return "Full series"
    if scope in FULL:
        return FULL[scope]
    m = re.fullmatch(r"map(\d)", str(scope or ""))
    if m:
        return f"Map {m[1]}"
    m = re.fullmatch(r"maps(\d)_(\d)", str(scope or ""))
    if m:
        return f"Maps {m[1]}-{m[2]}"
    return str(scope)


def _bare_problem(row, sport, now, *, alternative=False):
    """ns-all-lines-1212: the same structural checks for an UNJOINED row (an offer with no forecast): sport, row id, provider ids,
    platform / variant, sides, start in the future, quote age, line. It never carries a chance, a letter or a leg."""
    try:
        o, qt = row["offer"], row["quote"]
        if o["sport"] != sport or not str(o["event_id"]).startswith(sport + ":") or not str(o["player_id"]).startswith(sport + ":"):
            return "cross_sport"
        if not _RID_RE.match(row["row_id"]) or row["row_id"] != "n-" + hashlib.sha256(
                f"{sport}|{o['platform']}|{o['offer_id']}".encode()).hexdigest()[:24]:
            return "row_id"
        if alternative:
            if (not row.get("price_ladder_only") or o["platform"] != prices.PP
                    or o["variant"] not in prices.ladders.TYPES or not prices.enabled(prices.PP)):
                return "variant"
        elif o["platform"] not in remote.PICKEM or o["variant"] not in VARIANTS:
            return "variant"
        sides = o["sides"]
        if not isinstance(sides, dict) or not sides or any(s not in ("over", "under") for s in sides):
            return "sides"
        if not isinstance(o["revision"], str) or not o["revision"] or row.get("no_forecast") not in NO_FORECAST:
            return "malformed"
        link = row.get("link") or {}
        if not isinstance(link, dict) or any(not str(v).startswith(sport + ":") for v in link.values()):
            return "cross_sport"
        start, seen, exp = _ts(o["start"]), _ts(o["observed_at"]), _ts(qt["expires_at"])
        if start is None or seen is None or exp is None or start <= now or exp <= now or not 0 <= now - seen <= QUOTE_MAX_AGE_S:
            return "expired"
        if not _num(o["line"]):
            return "line"
    except (KeyError, TypeError):
        return "malformed"
    return None


def _row_problem(row, sport, now):
    """None when a snapshot row is structurally this sport's current, fresh row (joined, or an unjoined offer); else why it is
    left off."""
    if isinstance(row, dict) and "forecast" not in row and "quote" in row:
        return _bare_problem(row, sport, now)
    try:
        o, f, j, pol, ident = row["offer"], row["forecast"], row["join"], row["policy"], row["identity"]
        if o["sport"] != sport or not str(ident["event_id"]).startswith(sport + ":") \
                or not str(ident["player_id"]).startswith(sport + ":"):
            return "cross_sport"
        if not _RID_RE.match(row["row_id"]) or row["row_id"] != "n-" + hashlib.sha256(
                f"{sport}|{o['platform']}|{o['offer_id']}".encode()).hexdigest()[:24]:
            return "row_id"
        if o["platform"] not in remote.PICKEM or o["variant"] not in VARIANTS:
            return "variant"
        sides = o["sides"]
        if not isinstance(sides, dict) or not sides or any(s not in ("over", "under") for s in sides):
            return "sides"
        if j["offer_revision"] != o["revision"] or j["forecast_receipt_id"] != f["id"] or not _FID_RE.match(f["id"]):
            return "join"
        if j["model_version"] != f["version"] or j["artifact_sha256"] != f["artifact_sha256"]:
            return "join"
        start, seen, exp = _ts(o["start"]), _ts(o["observed_at"]), _ts(j["expires_at"])
        if start is None or seen is None or exp is None or start <= now or exp <= now or not 0 <= now - seen <= QUOTE_MAX_AGE_S:
            return "expired"
        # the forecast and the source, each from its own timestamp (missing = stale, never fresh)
        conf, src = _ts(j.get("forecast_confirmed_at")), _ts(j.get("source_checked_at"))
        if conf is None or not 0 <= now - conf <= FORECAST_MAX_AGE_S:
            return "forecast_stale"
        if src is None or not 0 <= now - src <= SOURCE_MAX_AGE_S:
            return "source_stale"
        if not _num(o["line"]):
            return "line"
        ps = [f["p_over"], f["p_under"], f["p_push"]]
        if not all(_num(p) and 0 <= p <= 1 for p in ps) or abs(sum(ps) - 1) > 1e-6 or ps[2] >= 1:
            return "chances"
        if not isinstance(pol, dict):
            return "policy"
    except (KeyError, TypeError):
        return "malformed"
    return None


GA_MARK = "ga-1"                                  # = gradecore.open_grades.MARK (the sports service's policy["ga"])
GA_STAKE_TEXT = "No stake on this grade."         # = workspace_sports.GA_STAKE_TEXT


def _graded(row):
    """(letter, stake, side, p_side, slip_ok) only when the policy authorised this row, its side is offered AND the model's own
    side is offered (os-3 model_side_not_offered: offer_sides.model_side on the forecast's two chances); else None."""
    pol, o, f = row["policy"], row["offer"], row["forecast"]
    side = pol.get("chosen_side")
    opened = pol.get("ga") == GA_MARK and not pol.get("slip_ok") and pol.get("stake_units") == 0
    if not (pol.get("letters") and pol.get("letter") and (pol.get("slip_ok") or opened) and side in (o.get("sides") or {})
            and _num(pol.get("chosen_p")) and _num(pol.get("stake_units"))):
        return None
    ms, _ = offer_sides.model_side({"p_over": f.get("p_over"), "p_under": f.get("p_under")})
    if ms is not None and ms not in (o.get("sides") or {}):
        return None
    # A policy cannot supply its own probability independently of the
    # joined forecast. The policy excludes pushes when selecting a side.
    if pol.get("ga") and not opened:
        return None
    po, pu = f["p_over"], f["p_under"]
    if (side not in ("over", "under") or (ms and side != ms) or po + pu <= 0
            or not 0 <= pol["chosen_p"] <= 1
            or abs(pol["chosen_p"] - (po if side == "over" else pu) / (po + pu)) > 1e-6):
        return None
    return pol["letter"], float(pol["stake_units"]), side, float(pol["chosen_p"])


def shown_chance(p):
    """The chance a member sees (0.1% .. 99.9%, = gradecore.dota_policy.display_chance, pinned by a test). Display only."""
    return min(DISPLAY_MAX, max(DISPLAY_MIN, float(p)))


# Presentation only. Keep original IDs for all joins, forecasts and settlements.
# 2026-12-26 https://statsapi.mlb.com/api/v1/teams?sportId=1&season=2026
# https://api.nhle.com/stats/rest/en/team
# The league's own codes; _past_club gives the short ones the board prints (TB, LA, NJ, SJ).
_PAST_CLUBS = {
    "mlb": {
        "108": "LAA", "109": "AZ", "110": "BAL", "111": "BOS", "112": "CHC", "113": "CIN",
        "114": "CLE", "115": "COL", "116": "DET", "117": "HOU", "118": "KC", "119": "LAD",
        "120": "WSH", "121": "NYM", "133": "ATH", "134": "PIT", "135": "SD", "136": "SEA",
        "137": "SF", "138": "STL", "139": "TB", "140": "TEX", "141": "TOR", "142": "MIN",
        "143": "PHI", "144": "ATL", "145": "CWS", "146": "MIA", "147": "NYY", "158": "MIL",
    },
    "nhl": {
        "1": "NJD", "2": "NYI", "3": "NYR", "4": "PHI", "5": "PIT", "6": "BOS",
        "7": "BUF", "8": "MTL", "9": "OTT", "10": "TOR", "12": "CAR", "13": "FLA",
        "14": "TBL", "15": "WSH", "16": "CHI", "17": "DET", "18": "NSH", "19": "STL",
        "20": "CGY", "21": "COL", "22": "EDM", "23": "VAN", "24": "ANA", "25": "DAL",
        "26": "LAK", "27": "PHX", "28": "SJS", "29": "CBJ", "30": "MIN", "52": "WPG",
        "53": "ARI", "54": "VGK", "55": "SEA", "59": "UTA", "68": "UTA",
    },
}


def _past_club(sport, opponent):
    value = str(opponent or "").strip()
    if sport in _PAST_CLUBS and value.isdecimal():
        value = _PAST_CLUBS[sport].get(value, "")
    return _NHL_SHORT.get(value, value) if sport == "nhl" else value


def met(item, eid, sport):
    """{"opponent", "home"} of one shown game of a forecast row, from the box stored for that player and game. {} = not stored."""
    try:
        opp, home = item["teams"][eid]
    except (KeyError, TypeError, ValueError):
        return {}
    club = _past_club(sport, opp)                       # a bare provider number is no club
    return {**({"opponent": club} if club and not club.isdecimal() else {}),
            **({"home": home} if type(home) is bool else {})}


def _cold_fast_on():
    return os.environ.get("SCOUT_COLD_BOARD_FAST_0101", "1").strip().lower() not in ("0", "false", "no", "off")


def _past_games(row, sport):
    """Only the exact market in the verified snapshot. Never read a chance from a game log."""
    log = row.get("_nhl_reference") if sport == "nhl" and "_nhl_reference" in row else row.get("research_log")
    if not isinstance(log, dict):
        return []
    o = row["offer"]
    if o["stat"] in pp_final.ALL and pp_final.checked(row) is None:
        return []
    if sport == "nhl" and o.get("scope") == "first_period" and o.get("platform") == prices.PP:
        from offer_contracts import nhl_period
        if (not row.get("price_ladder_only") or not row.get("link")
                or not nhl_period.checked(o, log, (row.get("quote") or {}).get("evaluated_at"))):
            return []
    if sport == "nhl" and o["stat"] == "pp_skater_fantasy":
        from offer_contracts import nhl_market
        if not nhl_market.checked(row):
            return []
    link = row.get("link") or {}
    try:
        if (log["scope"], log["stat"]) != (o["scope"], o["stat"]):
            return []
        for k in ("player_id", "event_id"):
            if not str(log[k]).startswith(sport + ":") or (k in link and log[k] != link[k]):
                return []
        out, seen = [], set()
        fast = _cold_fast_on()
        eval_ts = _ts(row["quote"]["evaluated_at"]) if fast else None
        active_val = sport == "valorant" and log.get("active_series")
        pregame_ts = _ts(log.get("pregame_at")) if (fast and active_val) else None
        if fast and active_val and (not pregame_ts or not eval_ts or pregame_ts > eval_ts):
            return []
        prefix = sport + ":"
        for eid, date, opp, value in log["games"][:20]:
            if not str(eid).startswith(prefix) or eid == log["event_id"] or eid in seen or not _num(value):
                return []
            if fast:
                dts = _ts(date)
                if not dts or not eval_ts or dts >= eval_ts or (active_val and dts >= pregame_ts):
                    return []
            else:
                if active_val:
                    if (not _ts(log.get("pregame_at")) or not _ts(date) or _ts(date)>=_ts(log["pregame_at"])
                            or _ts(log["pregame_at"])>_ts(row["quote"]["evaluated_at"])):
                        return []
                if not _ts(date) or _ts(date) >= _ts(row["quote"]["evaluated_at"]):
                    return []
            seen.add(eid)
            out.append({"date": game_day(date, sport), "opponent": _past_club(sport, opp), "value": value, "source": eid.split(":")[1]})
        return out
    except (ValueError, KeyError, TypeError, IndexError):
        return []


def _past_tally(games, offer):
    values = [g["value"] for g in games]
    line = offer["line"]
    h = {"scope": offer["scope"], "scope_label": period_label(offer["scope"]), "recent": None,
         "avg": sum(values[:10]) / len(values[:10]) if values else None}
    for size in (5, 10, 20):
        xs = values[:size]
        h[f"l{size}"] = ({"n": len(xs), "over": sum(v > line for v in xs),
                          "under": sum(v < line for v in xs), "push": sum(v == line for v in xs)} if xs else None)
    h.update(research_trends.fields(games, line, h["l10"]))
    return h


# fix-labels-1220 (NS-8): a feed's match text that already names both sides ("SEN @ 100T"). PrizePicks esports send only the
# opponent plus the period ("100 Thieves MAPS 1-2"), which differs per team, so the match header depended on row order.
_MATCHUP = re.compile(r"\s(?:@|vs\.?|v)\s", re.IGNORECASE)


def _pair(o):
    team, opp = o.get("team"), o.get("opponent")
    return (team, opp) if all(isinstance(v, str) and v.strip() for v in (team, opp)) and team != opp else None


# launch 2.7 (SCOUT_ESPORTS_WORDS=0 = the feed's words): the two newer esports read like CS2, LoL and Dota 2. Words only: a line keeps its
# stat, its scope and its ids. A pick tracked under the old words is found by its offer id as before; the second way of distinct_core.watch_events
# (player, words, match) does not find it, so a pick whose offer got a new id says nothing until its game starts.
_ROLE_NONE = frozenset({"g", "gamer", "player"})
_ON_MAPS = re.compile(r"^(?:(?P<lead>maps?\s*\d(?:\s*[-+&]\s*\d)*)\s+)?(?P<stat>.*?\S)(?:\s+(?:on|in)\s+(?P<tail>maps?\s*\d(?:\s*[-+&]\s*\d)*))?$", re.IGNORECASE)


def _own_words(o):
    return o.get("sport") in ESPORTS and os.environ.get("SCOUT_ESPORTS_WORDS", "1").strip() != "0"


def _role(o):
    """The feed calls every esports player "Gamer" or "G": that is no role."""
    role = str(o.get("role") or "")
    return "" if _own_words(o) and role.strip().lower() in _ROLE_NONE else role


def _stat_label(o):
    """"Kills on Maps 1+2" and "MAPS 1-2 Kills" of a Maps 1-2 line -> "Kills" (the period stands beside it). A label that names other
    maps than the line's own scope stays as it is."""
    label = o.get("label") or o["stat"].replace("_", " ").title()
    if not _own_words(o):
        return label
    m, own = _ON_MAPS.fullmatch(label.strip()), re.findall(r"\d", str(o.get("scope") or ""))
    said = [re.findall(r"\d", v) for v in (m["lead"], m["tail"]) if v] if m else []
    if not said or any((v[0], v[-1]) != (own[0], own[-1]) for v in said if own) or not own:
        return label
    return m["stat"]


def _event_label(o):
    """One label per match whichever team's row is read: the feed's matchup text when it names both sides, else the two teams
    in a fixed (alphabetical) order. Display only."""
    match = o.get("match")
    if isinstance(match, str) and _MATCHUP.search(match):
        return re.sub(r"\s@\s", " vs ", match) if _own_words(o) else match
    pair = _pair(o)
    if pair:
        return " vs ".join(sorted(pair, key=str.casefold))
    return match or " vs ".join(v for v in (o.get("team"), o.get("opponent")) if v)


def _event_teams(o):
    """The two teams in one order per match: the feed's listed order when it lists exactly this pair, else alphabetical."""
    pair = _pair(o)
    if not pair:
        return [v for v in (o.get("team"), o.get("opponent")) if v]
    listed = o.get("teams")
    if (isinstance(listed, (list, tuple)) and len(listed) == 2 and all(isinstance(v, str) for v in listed)
            and sorted(listed) == sorted(pair)):
        return list(listed)
    return sorted(pair, key=str.casefold)


def _history_reason(row, sport, fallback):
    # Preserved separately from the price clock. Seeing the same quote again does not
    # extend a sample's lifetime, and a research log never supplies this count.
    quote = row.get("quote") or {}
    gap = quote.get("history_requirement")
    if quote.get("missing_reason") != "forecast_not_ok" or not isinstance(gap, dict):
        return fallback
    n, minimum = gap.get("usable_games"), gap.get("min_games")
    if (type(n) is not int or type(minimum) is not int or not 0 <= n < minimum
            or (_ts(gap.get("until")) or 0) <= time.time()):
        return fallback
    unit = "map" if sport in ("cod", "valorant") else "game"
    context = "in one mode" if sport == "cod" else "for this stat"
    return f"{n} usable {unit}{'' if n == 1 else 's'} {context}. The model needs {minimum}."


def _same_athlete(row, sport, rec):
    """The official id of this row's player, when the research log already proved it for this very game, or None (PC-02: an app's own id
    and the official one split one college player into two or three cards). Display grouping only: the record's key, the player's id and
    every join stay on the app's own ids. Never by name, never from a log that answers for another roster, partner or start time."""
    log = row.get("research_log")
    if (not isinstance(log, dict) or row.get("_nhl_reference") or row["offer"]["stat"] in cfb_pairs.LABELS
            or any(log.get(k) for k in ("prior_only", "participants", "schedule_difference", "late_roster_at"))
            or rec["event"]["id_kind"] != "canonical" or log.get("event_id") != rec["event"]["id"]):
        return None
    pid = log.get("player_id")
    if not isinstance(pid, str) or pid == rec["player"]["key"] or pid.split(":")[0] != sport or pid.split(":")[1:2] == [row["offer"]["platform"]]:
        return None
    return pid


def _bare_record(row, sport, *, verified_ids=None):
    """ns-all-lines-1212: an offer with no forecast, worded as main's ungraded rows (workspace_sports.no_forecast): "No forecast"
    / "Stat not graded" / "Line not graded". Point-only research cannot supply a chance, letter, stake or slip."""
    o, link = row["offer"], verified_ids or row.get("link") or {}
    eid, pid = link.get("event_id") or o["event_id"], link.get("player_id") or o["player_id"]   # a joined row's ids where bound
    stat_label = _stat_label(o)
    reason, short = remote.no_forecast(NO_FORECAST[row["no_forecast"]], stat_label)
    if row["no_forecast"] == "no_forecast":
        reason = {
            "quote_differs": "The saved forecast is for a different quote.",
            "forecast_stale": "The forecast expired before this board update.",
            "forecast_not_ok": "The model could not verify this offer with the available inputs.",
            "other_model": "This offer has no forecast from the current model.",
            "identity_not_bound": "The player and matchup could not be verified for this offer.",
        }.get((row.get("quote") or {}).get("missing_reason"), reason)
        reason = _history_reason(row, sport, reason)

    def side(name):
        v = (o.get("sides") or {}).get(name)
        return {"offered": v is not None, "payout": (v or {}).get("multiplier"), "price": None}
    pending = (row.get("quote") or {}).get("missing_reason") == "refresh_pending"
    if pending and not remote.no_status_labels_on():
        reason, short = "The book just updated this line. The next analysis runs automatically.", "Updating"
    games = _past_games(row, sport)
    if pending and remote.no_status_labels_on():
        # fix-labels-1220 (NS-1): a quote not yet joined to this snapshot - possibly a line whose saved forecast still exists
        # (member.py ns-sweep-1212) - states what the row shows, never "Updating" and never "No forecast"; the quote keeps
        # missing_reason for the ops counters
        reason, short = ("Past results at this stat and period.", "Research") if games else ("The app lists this line.", "Line only")
    if games and sport=="valorant" and row["research_log"].get("prior_only"):
        reason = ("Previous series only. PrizePicks and VLR list different start times."
                  if o["platform"] == "prizepicks" else
                  "Previous series only. This matchup or lineup has not been confirmed by VLR.")
    rec = {"sport": sport,
            "key": "|".join([eid, pid, o["stat"], o["scope"], str(o["line"])]),
            "event": {"id": eid, "id_kind": "canonical" if link.get("event_id") else "provider", "label": _event_label(o),
                      "teams": _event_teams(o),
                      "competition": LABEL[sport], "competition_label": LABEL[sport], "best_of": None,
                      "start_utc": o["start"], "lock_utc": row.get("source_lock") or o["start"], "status": "scheduled"},
            "player": {"id": pid, "key": pid, "name": o.get("player") or "",
                       "team": o.get("team") or "", "opponent": o.get("opponent") or "", "role": _role(o)},
            "market": {"stat": o["stat"], "stat_label": stat_label, "period": o["scope"], "period_label": period_label(o["scope"]),
                       "line_type": "standard"},
            "offer": {"platform": o["platform"], "platform_label": remote.LABEL.get(o["platform"], o["platform"]),
                      "offer_id": row["row_id"], "revision": o["revision"], "revision_kind": "exact", "line": o["line"],
                      "seen_at": o["observed_at"], "over": side("over"), "under": side("under"),
                      "moved_from": None, "moved_at": None},
            "scout": {"side": None, "read_rev": "no-forecast", "p_side": None, "p_over": None, "p_under": None, "p_push": None,
                      "projection": None, "range80": None, "grade": None, "units": None, "stake_reason": None,
                      "model_version": None, "forecast_at": None,
                      "hold": {"short": short, "reason": reason},
                      "validation": {"kind": "no_forecast", "label": short, "detail": reason}},
            "history": _past_tally(games, o),
            "market_chance": None, "state": {"kind": "ok", "reason": None}, "research_only": True, "slip_ok": False}
    if games and (same := _same_athlete(row, sport, rec)):
        rec["player"]["group"] = same
    if sport=="cfb" and o["stat"] in cfb_pairs.LABELS:
        proof = cfb_pairs.verified(row)
        rec["player"]["role"] = ""
        rec["event"]["teams"] = o["teams"]
        if proof:
            rec["pair_verified"] = [pid for pid,_ in proof[2]]
        else:
            rec["view_only"] = True
    # A prior NHL game or VLR series is not proof of today's lineup.
    # Carry that restriction into the shared adapter for both pick'em apps.
    if games and sport in ("valorant", "nhl") and (row.get("research_log") or {}).get("prior_only"):
        rec["history"]["prior_only"] = True
    if games and sport == "nhl" and row.get("_nhl_reference"):
        rec["history"]["nhl_linked_games" if row.get("_linked_games") else "nhl_position_reference"] = True
        rec["history_until"] = row["period_until"]
    current_form = False
    if (sport == "cfb" and games and (row.get("quote") or {}).get("missing_reason") == "quote_differs"
            and os.environ.get("SCOUT_CFB_PRICE_FORM", "1") == "1"):
        from history_point.cfb_form import verified
        current_form = verified(row)
    if games and not row.get("_nhl_reference") and not row["research_log"].get("prior_only") and not row["research_log"].get("late_roster_at") and (current_form or
            (row.get("quote") or {}).get("missing_reason") not in (
                "quote_differs", "forecast_stale", "identity_not_bound")):
        import workspace_points
        point = row["research_log"].get("point")
        if (isinstance(point, dict) and point.get("n") == len(games)
                # the point is dated by the UTC day (history_point.estimate), the card by the arena's day (game_day): like with like
                and point.get("through") == str(row["research_log"]["games"][0][1])[:10] and
                _ts(row["quote"]["evaluated_at"]) < (_ts(rec["event"]["lock_utc"]) or 0)):
            # proj-1227: only where the average itself may stand (offer, player, line-up and clock verified). SPORTS_PROJ_*_1227=0 = the average
            if row.get("sport_forecast") and not rec.get("view_only") and workspace_points.forecast(rec, row["sport_forecast"]):
                offer_sides.apply(rec)
                fact = rec["scout"].get("offer_fact")
                if fact and fact.get("actionable"):                    # one side offered and it is the model's: 0U for the model's own reason
                    fact.pop("stake", None)
                    rec["scout"].update(units=0.0, stake_reason=workspace_points.NO_STAKE)
                return rec
            workspace_points.attach(rec, point)
            if sport == "cfb" and rec.get("point_estimate") and row["research_log"].get("cfb_usage"):
                try:
                    from history_point.cfb_usage import display
                    display(rec, row)
                except (ImportError, OSError):
                    pass  # The existing form control remains available during rollback.
    return rec


def _estimate(rec, f, sides):
    """ns-all-lines-1212 (owner 2026-12-12 "grading logic connected for model estimates"): a joined row the policy gave no letter
    shows the model's own side and chances, as soccer / tennis "Model estimate" rows do (workspace_expansion._record): the model's
    side = the larger of its two chances (a tie = no side), p_side its chance, p_over / p_under conditional on a non-push result,
    shown 0.1% .. 99.9%. No letter, no Lean, no stake, never a slip leg. When the model's side is not offered (a one-sided line,
    os-3 model_side_not_offered) there is no side: offer_sides.apply adds "Model: Under 70.0% Â· only Over offered". ecw-1: a line
    the expansion ratio guard would hold (EXPANSION_RATIO_GUARD=1, default OFF) shows no chance, with the same fact."""
    decided = 1 - f["p_push"]
    po, pu = f["p_over"] / decided, f["p_under"] / decided
    ms = "over" if po > pu else "under" if pu > po else None
    side = ms if ms in sides else None
    sc = rec["scout"]
    sc.update(side=side, p_side=shown_chance(po if side == "over" else pu) if side else None,
              p_over=shown_chance(po), p_under=shown_chance(pu), p_push=f["p_push"])
    offer_sides.apply(rec)
    if side and units_all.ratio_guard_on() and units_all.expansion_chance_withhold_on():
        import workspace_expansion as wx
        held = {"side": side, "p_side": po if side == "over" else pu, "projection": f.get("projection"),
                "line": rec["offer"]["line"]}
        if wx.ratio_extreme(held):
            wx.withhold_record(rec, wx.hold_of("ratio", held, rec["sport"]))
        elif (rec["sport"] == "cbb" and sc.get("rotation")) or sc.get("workload_games"):
            held["projection"] = sc["projection"]
            if wx.ratio_extreme(held):
                wx.withhold_record(rec, wx.hold_of("ratio", held, rec["sport"]))
    return rec


def _college_projection(row, sc):
    """An expected total only. The policy and chance still come from the original receipt."""
    from history_point.rate_projection import descriptive_letter
    p, o, f = row.get("rotation"), row["offer"], row["forecast"]
    if (not isinstance(p, dict) or p.get("model") != "workload-1@ef187d29fe1a87f618c0"
            or f.get("version") != "ns-base-3" or o.get("sport") != "cbb"
            or o.get("stat") not in ("points", "pra", "pa", "pr") or o.get("scope") != "full_game"
            or o.get("variant") != "standard" or row.get("inferred_roster")
            or (row["policy"].get("letters") and not descriptive_letter(row["policy"]))
            or not _num(p.get("mean")) or not 0 < p["mean"] <= 200
            or not _num(p.get("minutes")) or not 0 < p["minutes"] <= 70
            or type(p.get("games")) is not int or not 3 <= p["games"] <= 20
            or not _num(p.get("starts")) or not 0 <= p["starts"] <= 1
            or type(p.get("five_fouls")) is not int or not 0 <= p["five_fouls"] <= p["games"]):
        return
    # The rotation uses only the game revisions known at the original forecast.
    # An unchanged quote can renew join.evaluated_at without a new projection.
    sc.update(projection=p["mean"], projection_model=p["model"], projection_at=f["forecast_at"],
              rotation={k: p[k] for k in ("minutes", "games", "starts", "five_fouls")})
    sc["read_rev"] = f["id"] + "-" + hashlib.sha256(json.dumps(p, sort_keys=True).encode()).hexdigest()[:12]
    msg = f"Minutes and scoring rates from {p['games']} games. The chance is worked out separately from this projection."
    sc["hold"]["reason"] = sc["validation"]["detail"] = msg


def _college_split(rec):
    """Describe opposing estimates without changing the recorded probability or offered side."""
    sc, o = rec["scout"], rec["offer"]
    side, total, line = sc.get("side"), sc.get("projection"), o.get("line")
    if (not (sc.get("rotation") or sc.get("workload_games")) or not sc.get("hold") or not _num(sc.get("p_side"))
            or sc.get("chance_withheld") or (sc.get("offer_fact") or {}).get("actionable") is False
            or side not in ("over", "under") or not o[side]["offered"] or not _num(total) or not _num(line)):
        return
    if (total - line) * (1 if side == "over" else -1) >= 0:
        return
    # Never turn a near miss into a tie or suggest six decimals of accuracy.
    value = f"{total:.1f}"
    if (float(value) - line) * (total - line) <= 0:
        value = f"{total:.2f}"
        if (float(value) - line) * (total - line) <= 0:
            value = f"just {'above' if total > line else 'below'} {line:g}"
    unit = {"points": "points", "pr": "points + rebounds", "pa": "points + assists",
            "pra": "points + rebounds + assists"}.get((rec.get("market") or {}).get("stat"), "total")
    if sc.get("workload_games"):
        unit = {"points": "points", "shots_on_goal": "shots on goal", "goals": "goals", "assists": "assists", "ra": "rebounds + assists",
                "threes": "made threes", "rebounds": "rebounds"}.get(rec["market"]["stat"], "total")
    source = "Workload" if sc.get("workload_games") else "Playing time"
    reason = (f"{source} suggests {value} {unit}. The probability model favors "
              f"{side.title()} {line:g}. No pick on this line.")
    sc["rotation_split"] = True
    sc["hold"].update(short="Models differ", reason=reason)
    sc["validation"]["detail"] = reason


def shared_workload_on():
    """sweep-1220 NS-4 rollback: SCOUT_CBB_SHARED_WORKLOAD=0 -> each CBB quote shows only its own workload point."""
    return os.environ.get("SCOUT_CBB_SHARED_WORKLOAD", "1") != "0"


def _line_key(row):
    o, i = row["offer"], row["identity"]
    return (i["event_id"], i["player_id"], o["stat"], o["scope"], o["variant"], o["line"], _ts(o["start"]))


def _same_forecast(row):
    f = row["forecast"]
    return (f["version"], f["artifact_sha256"], f["forecast_at"], f["p_over"], f["p_under"], f["p_push"], f["projection"])


def _shared_workload(rows, sport):
    """CBB only (sweep-1220 NS-4). One canonical line -> the verified workload point a sibling quote carries.

    When a quote has no own workload total, it can use a verified two-way
    quote on the exact same line and forecast. Single-sided totals stay
    with their own receipts. No chance, side, letter or stake is shared."""
    if sport != "cbb" or not shared_workload_on():
        return {}
    from history_point import rate_projection
    out = {}
    for row in rows:
        try:
            if ("forecast" not in row or not row.get("workload")
                    or set(row["offer"]["sides"]) != {"over", "under"}):
                continue
            measured = rate_projection.checked(row, sport)
            if not measured:
                continue
            k = _line_key(row)
            item = (_same_forecast(row), measured, row["workload"][0]["version"])
            out[k] = item if out.get(k, item) == item else None
        except (KeyError, TypeError, ValueError, AttributeError, IndexError):
            continue
    return {k: v for k, v in out.items() if v}


def _sibling_workload(row, sport, shared):
    """-> (measured, version) for a quote with no point of its own, or None.

    Requires the identical canonical line and the identical forecast (version, artifact, time, chances,
    base total), and the worker's eligibility checks on the actual receiving quote."""
    if not shared or sport != "cbb" or row.get("workload") or row.get("rotation"):
        return None
    try:
        item = shared.get(_line_key(row))
        if not item or item[0] != _same_forecast(row):
            return None
        from history_point import rate_projection
        if not rate_projection.supported(row):
            return None
        return item[1], item[2]
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        return None


def _use_workload(row, rec, sibling=None):
    """Use the checked point only on unlettered estimates, keeping the forecast receipt intact."""
    from history_point import rate_projection
    sc = rec["scout"]
    if (not rec.get("research_only") or rec.get("slip_ok") or sc.get("chance_withheld")
            or sc.get("rotation") or sc.get("grade") or sc.get("units") or not sc.get("hold")):
        return
    measured = rate_projection.checked(row, rec["sport"]) if row.get("workload") else None
    version = row["workload"][0]["version"] if measured else None
    if not measured and sibling:
        measured, version = sibling
    if not measured:
        return
    total, n, rev = measured
    source = "Ice time and recent performance" if rec["sport"] == "nhl" else "Playing time and recent performance"
    msg = f"{source} across {n} games inform this total. The chance is worked out separately from this projection."
    # rr-1221: read_rev follows what the card shows, not the sealed digest. The seal binds join.evaluated_at /
    # expires_at / *_age_s, which every renewal of an unchanged quote rewrites (~20 s snapshots vs a 60 s board
    # poll), so the card refused its own board row as "offer changed". SCOUT_NS_READREV_STABLE=0 = old digest.
    if os.environ.get("SCOUT_NS_READREV_STABLE", "1") != "0":
        rev = hashlib.sha256(json.dumps([version, n, total], sort_keys=True).encode()).hexdigest()
    sc.update(projection=total, projection_model=version, projection_at=row["forecast"]["forecast_at"],
              workload_games=n, read_rev=row["forecast"]["id"] + "-" + rev[:16])
    sc["hold"]["reason"] = sc["validation"]["detail"] = msg


def _record(row, sport, shared=None):
    if "forecast" not in row:
        return _bare_record(row, sport)
    o, f, h = row["offer"], row["forecast"], row.get("history") or {}
    ident = row["identity"]
    g = _graded(row)
    decided = 1 - f["p_push"]

    def side(name):
        v = (o.get("sides") or {}).get(name)
        return {"offered": v is not None, "payout": (v or {}).get("multiplier"), "price": None}
    windows = h.get("windows") or {}
    tally = {k: windows.get(k) or {"n": 0, "over": 0, "under": 0, "push": 0} for k in ("l5", "l10", "l20")}
    unit = "series" if sport in ESPORTS else "games"
    sample = f.get("sample") or 0
    rec = {"sport": sport,
           "key": "|".join([ident["event_id"], ident["player_id"], o["stat"], o["scope"], str(o["line"])]),
           "event": {"id": ident["event_id"], "id_kind": "canonical", "label": _event_label(o),
                     "teams": _event_teams(o),
                     "competition": LABEL[sport], "competition_label": LABEL[sport], "best_of": None,
                     "start_utc": o["start"], "lock_utc": row.get("source_lock") or o["start"], "status": "scheduled"},
           "player": {"id": ident["player_id"], "key": ident["player_id"], "name": o.get("player") or "",
                      "team": o.get("team") or "", "opponent": o.get("opponent") or "", "role": _role(o)},
           "market": {"stat": o["stat"], "stat_label": _stat_label(o),
                      "period": o["scope"], "period_label": period_label(o["scope"]), "line_type": "standard"},
           "offer": {"platform": o["platform"], "platform_label": remote.LABEL.get(o["platform"], o["platform"]),
                     "offer_id": row["row_id"], "revision": o["revision"], "revision_kind": "exact", "line": o["line"],
                     "seen_at": o["observed_at"], "over": side("over"), "under": side("under"),
                     "moved_from": None, "moved_at": None},
           "scout": {"side": None, "read_rev": f["id"], "p_side": None, "p_over": None, "p_under": None, "p_push": None,
                     "projection": f.get("projection"), "range80": None, "grade": None, "units": None, "stake_reason": None,
                     "model_version": f["version"], "forecast_at": f["forecast_at"],
                     # member wording = main's soccer / tennis rows (workspace_expansion._record): "Model estimate"; the reason
                     # states a fact, never a status label (no-unsure-labels, owner 2026-10-16)
                     "hold": {"short": "Model estimate", "reason": f"Model estimate from {sample} completed {unit} at the same stat and period."},
                     "validation": {"kind": "model_estimate", "label": "Model estimate",
                                    "detail": f"Model estimate from {sample} completed {unit} at the same stat and period."}},
           "history": {**tally, **research_trends.fields(h.get("games"), o["line"], tally["l10"]), "avg": h.get("avg"), "recent": None, "scope": o["scope"], "scope_label": period_label(o["scope"])},
           "market_chance": None, "state": {"kind": "ok", "reason": None}, "research_only": True, "slip_ok": False}
    # An opened research grade must not replace a verified point projection
    # with the original distribution mean or hide a disagreement on the card.
    workload_grade = g is not None and sport in ("cbb", "nhl") and row["policy"].get("ga") == GA_MARK
    if g is not None and not workload_grade:
        letter, stake, s, p = g
        rec["scout"].update(side=s, p_side=p, grade=letter, units=stake, stake_reason=f"Stake {stake:g}U", hold=None,
                            p_over=f["p_over"] / decided, p_under=f["p_under"] / decided, p_push=f["p_push"])
        rec["slip_ok"] = True
        if row["policy"].get("ga") == GA_MARK:
            # ga-1 (owner 2026-12-21, LETTERS ONLY): a letter only the open policy gives - shown with its chance at 0U, never a
            # slip leg, POTD, alert pick or staked row
            rec["scout"].update(units=0.0, stake_reason=GA_STAKE_TEXT, ga=GA_MARK)
            rec["slip_ok"] = False
        if f.get("shown_model"):                              # cfb-role-1: the model behind the letter, chance and projection
            rec["scout"].update(projection_model=f["shown_model"], projection_at=f["forecast_at"])
    else:
        if sport == "cbb" and row.get("rotation"):
            _college_projection(row, rec["scout"])
        sibling = _sibling_workload(row, sport, shared) if shared else None
        if (row.get("workload") or sibling) and sport in ("nhl", "cbb"):
            _use_workload(row, rec, sibling)
        _estimate(rec, f, o.get("sides") or {})
        # mw-1220 (mlb-wnba-1220): an MLB / WNBA row whose shown chance is mw-1 names that model and its matchup inputs
        if f.get("shown_model"):
            rec["scout"].update(projection_model=f["shown_model"], projection_at=f["forecast_at"],
                                **({"matchup": f["matchup"]} if isinstance(f.get("matchup"), dict) and f["matchup"] else {}))
        # /mw-1220
        if (sport == "cbb" and rec["scout"].get("rotation")) or rec["scout"].get("workload_games"):
            _college_split(rec)
        if row.get("inferred_roster"):
            rec["scout"]["hold"]["reason"] = "Roster inferred from PrizePicks and the last completed lineup. Research only."
            rec["scout"]["validation"]["detail"] = rec["scout"]["hold"]["reason"]
        sc = rec["scout"]
        if workload_grade:
            from history_point.rate_projection import descriptive_letter
            sc.update(ga=GA_MARK, units=0.0, stake_reason=GA_STAKE_TEXT)
            # The original hold and both numbers survive disagreement. Never
            # convert a failed identity, unavailable side or withheld reading.
            if (descriptive_letter(row["policy"]) and not row.get("inferred_roster")
                    and sc.get("side") == g[2] and rec["offer"][g[2]]["offered"]
                    and (sc.get("hold") or {}).get("short") == "Model estimate"
                    and not any(sc.get(k) for k in ("rotation_split", "chance_withheld", "reliability", "letter_held"))
                    and (sc.get("offer_fact") or {}).get("actionable") is not False
                    and _num(sc.get("p_side")) and 0.5 < g[3] < 1
                    and abs(f["p_" + g[2]] / decided - g[3]) < 1e-6):
                sc.update(grade=g[0], hold=None)
        if (os.environ.get("SCOUT_MODEL_BANDS", "1") == "1"
                and row.get("model_grade") in ("A+", "A", "A-", "B+", "B", "Lean")
                and row["policy"].get("letters") is False and not row.get("inferred_roster")
                and (sc.get("hold") or {}).get("short") == "Model estimate"
                and not any(sc.get(k) for k in ("rotation_split", "chance_withheld", "reliability", "letter_held"))
                and sc.get("side") in ("over", "under") and rec["offer"][sc["side"]]["offered"]
                and (sc.get("offer_fact") or {}).get("actionable") is not False
                and _num(sc.get("p_side")) and sc["p_side"] > 0.5):
            sc["model_grade"] = row["model_grade"]
    if sport == "cfb" and f.get("shown_model") == "cfb-role-cdf-1":
        # Keep the sealed forecast and settlement identity. The visible distribution may
        # change on upgrade, recalculation or rollback with the very same base receipt.
        visible = [f["shown_model"], f["p_over"], f["p_under"], f["p_push"], f.get("projection")]
        stamp = hashlib.sha256(json.dumps(visible, separators=(",", ":")).encode()).hexdigest()[:16]
        rec["scout"].update(read_rev=f["id"] + "-" + stamp, units=0., units_model=0.,
                            no_stake="model_zero", stake_reason=GA_STAKE_TEXT)
        rec["slip_ok"] = False
    return rec


def _offered_college(row, rec, now, built):
    """The worker's joined, offered-side probability only. Keep its no-pick policy."""
    try:
        import grade_every
        o, f, j, policy = row["offer"], row["forecast"], row["join"], row["policy"]
        if (not row.get("inferred_roster") and o["platform"] == "underdog" and o["scope"] == "full_game"
                and row["identity"]["source"] == "espn" and row["identity"]["proof_sha256"]
                and _ts(row["identity"]["checked_at"]) <= _ts(j["evaluated_at"])
                and set(o["sides"]) == {"over"} and f["version"] == "ns-base-3"
                and not policy.get("slip_ok") and not policy.get("stake_units") and not policy.get("letter")
                and _ts(f["forecast_at"]) <= _ts(j["forecast_confirmed_at"]) <= now
                and _ts(o["observed_at"]) == _ts(j["quote_observed_at"]) <= _ts(j["evaluated_at"]) <= now
                and j["quote_fresh"] is True and f["p_push"] == 0
                and policy["chances"]["over"] == f["p_over"] == rec["scout"]["p_over"]
                and rec["history"]["l20"]["n"] >= 5):
            at = max(built, _ts(j["evaluated_at"]), _ts(j["forecast_confirmed_at"]), _ts(j["source_checked_at"]))
            grade_every.bind_offered(rec, f["sample"], at, min(built + SNAPSHOT_MAX_AGE_S, _tab_deadline(row)))
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError):
        pass


def _tab_deadline(row):
    """Last instant this already-validated offer can keep its sport in the picker."""
    offer = row["offer"]
    joined = "forecast" in row
    meta = row["join" if joined else "quote"]
    deadline = min(_ts(offer["start"]), _ts(meta["expires_at"]), _ts(offer["observed_at"]) + QUOTE_MAX_AGE_S)
    if joined:
        deadline = min(deadline, _ts(meta["forecast_confirmed_at"]) + FORECAST_MAX_AGE_S,
                       _ts(meta["source_checked_at"]) + SOURCE_MAX_AGE_S)
    if row.get("source_lock"):
        deadline = min(deadline, _ts(row["source_lock"]) or 0)
    return deadline


def _held_until(rows, checked, now, periods=True):
    """How long a snapshot shows exactly these lines while the sports service still sends the same document: to the first time one of
    them ends. A row left off because one of its times lies ahead (a clock a second behind) = not at all: it is read again."""
    for row, why in checked:
        if why in ("expired", "forecast_stale", "source_stale") and not _over(row, now):
            return 0
    gaps = [_ts(((r.get("quote") or {}).get("history_requirement") or {}).get("until")) for r in rows
            if isinstance((r.get("quote") or {}).get("history_requirement"), dict)]        # when that count's own sentence ends
    if periods:
        gaps.extend(r["period_until"] for r in rows if "period_until" in r)
    return min([_tab_deadline(r) for r in rows] + [t for t in gaps if t and t > now], default=float("inf"))


def _over(row, now):
    """An ended row has every reading time behind it; only a new document can bring it back."""
    try:
        meta = row["join" if "forecast" in row else "quote"]
        times = [_ts(row["offer"]["observed_at"])] + [_ts(meta.get(k)) for k in ("forecast_confirmed_at", "source_checked_at") if k in meta]
        return all(t is None or t <= now for t in times)
    except (KeyError, TypeError):
        return False


_CFB_PP_RE = re.compile(r"cfb:prizepicks:[1-9]\d*")
_CFB_ESPN_RE = re.compile(r"cfb:espn:[1-9]\d*")


def _cfb_card_pairs(index, feed, now):
    """Only the card can link a PP-only standard to an ESPN-bound alternate.
    No identity, grade, routing key or history changes. Require independent
    canonical game and athlete receipts on BOTH rows in the same PP read.
    """
    if not prices.enabled(prices.PP) or not isinstance(feed, dict) or feed.get("state") != "ok":
        return
    seen = feed.get("at")
    seen_ts = _ts(seen)
    if not seen_ts or not 0 <= now - seen_ts < prices.LIFE:
        return
    groups, owners, bad = {}, {}, set()
    for (app, _), entry in index.items():
        if app != prices.PP:
            continue
        o, row, r = entry["offer"], entry["row"], entry["rec"]
        k = o["event_id"], o["player_id"]
        if not all(_CFB_PP_RE.fullmatch(item) for item in k):
            continue
        link, log = row.get("link") or {}, row.get("research_log") or {}
        ev, pl = r["event"], r["player"]
        if not isinstance(log, dict) or not isinstance(link, dict):
            bad.add(k)
            continue
        ids = {v for v in (link.get("player_id"), log.get("player_id"), pl.get("id"))
               if isinstance(v, str) and _CFB_ESPN_RE.fullmatch(v)}
        for pid in ids:
            owner = owners.setdefault((ev["id"], pid), k)
            if owner != k:
                bad.update((owner, k))
        if len(ids) > 1 or any(v is not None and v not in ids
                               for v in (link.get("player_id"), log.get("player_id"))):
            bad.add(k)
        if not (o.get("sport") == "cfb" and o.get("platform") == prices.PP
                and o.get("observed_at") == seen and ev["start_utc"] == o.get("start")
                and pl.get("name") == o.get("player") and pl.get("team") == o.get("team")
                and pl.get("opponent") == o.get("opponent") and pl.get("key") == pl.get("id")
                and _CFB_ESPN_RE.fullmatch(str(ev["id"]))
                and link.get("event_id") == ev["id"] and prices.valid(o)):
            bad.add(k)
            continue
        facts = (ev["id"], o["start"], o["team"], o["opponent"], o["player"])
        group = groups.setdefault(k, [facts, set(), [], []])
        if facts != group[0]:
            bad.add(k)
        group[1].update(ids)
        if (not ids or "forecast" in row or row.get("no_forecast") != "stat_not_graded"
                or (row.get("quote") or {}).get("missing_reason") or log.get("event_id") != ev["id"]):
            continue
        pid = next(iter(ids))
        if (log.get("player_id") != pid or log.get("stat") != o["stat"]
                or log.get("scope") != o["scope"] or not r.get("history", {}).get("l5")
                or now >= _tab_deadline(row)):
            continue
        if o["variant"] == "standard" and pl["id"] == k[1] and not r.get("price_ladder_only"):
            group[2].append((r, _tab_deadline(row)))
        elif (o["variant"] in ("goblin", "demon") and pl["id"] == link.get("player_id") == pid
              and r.get("price_ladder_only") and r.get("slip_ok") is False):
            group[3].append((r, _tab_deadline(row)))
    for k, (facts, ids, main, side) in groups.items():
        if k in bad or len(ids) != 1 or not main or not side:
            continue
        pid = next(iter(ids))
        token = prices.digest([k, facts, pid, seen])
        for r, end in main:
            r["pp_card_pair"] = [token, pid, int(1000 * end)]
        for r, end in side:
            r["pp_card_pair"] = [token, k[1], int(1000 * end)]


def _price_rows(doc, sport, index, now):
    """Add one real alternative only where that app lists no standard market."""
    data = doc.get("research_prices")
    if not isinstance(data, dict):
        return
    import workspace_ladders
    def key(o):
        return o["event_id"], o["player_id"], o["scope"], o["stat"]
    for app in (prices.PP, prices.UD):
        block, feed = data.get(app), doc["feeds"].get(app)
        if (not prices.enabled(app) or not isinstance(block, dict) or not isinstance(feed, dict)
                or block.get("sport") != sport or block.get("platform") != app or feed.get("state") != "ok"
                or not _ts(block.get("seen")) or _ts(block["seen"]) != _ts(feed.get("at"))
                or not 0 <= now - _ts(block["seen"]) < prices.LIFE):
            continue
        if isinstance(block.get("main"), dict):
            for rid, opts in block["main"].items():
                item = index.get((app, rid))
                if item and prices.public(opts, item["offer"], now, _tab_deadline(item["row"])):
                    item["price_data"] = opts
        if app != prices.PP or not isinstance(block.get("other"), list):
            continue
        if sport == "cfb" and cfb_fantasy_prices.FIELD in block:
            cfb_fantasy_prices.bind(block, index, now)
        covered = {key(v["offer"]) for (p, _), v in index.items() if p == app}
        room = workspace_ladders.MAX_BOARD
        prior = {}
        pending = []
        two_sided = []
        if sport == "nhl":
            import workspace_nhl_return
            from offer_contracts import nhl_full
            prior = workspace_nhl_return.prepare(doc, index, now)
        life = prices.proof_life(block)
        for item in prices.with_held(sport, block):
            if len(index) >= MAX_ROWS:
                break
            decoded = prices.extra(sport, block["seen"], item, now, life)
            if not decoded:
                continue                # over (start, lock, quote end) or broken: never ask again without the proof, it carries the lock
            row, opts = decoded
            o, rid = row["offer"], row["row_id"]
            if ((app, rid) in index or key(o) in covered or _bare_problem(row, sport, now, alternative=True)):
                continue
            if prior:
                row = workspace_nhl_return.attach(row, prior, doc["feeds"], now)
            try:
                rec = _ladder_record(row, sport, len(opts[1]), now=now)
                size = len(json.dumps(rec, separators=(",", ":"), allow_nan=False, check_circular=not _cold_fast_on())) + 1
                room -= size
            except (AttributeError, KeyError, IndexError, TypeError, ValueError, OverflowError):
                continue
            if room < 0:
                break
            covered.add(key(o))
            index[app, rid] = {"row": row, "rec": rec, "offer": o, "price_data": opts}
            if sport == "nhl" and o["scope"] == "full_game" and not row.get("research_log"):
                if nhl_full.BOTH_FIELD in block and prices.mask(o) == 3:
                    two_sided.append((index[app, rid], size, True))
                elif nhl_full.FIELD in block:
                    pending.append((index[app, rid], size, False))
            yield rec, _tab_deadline(row)
        # A detached log is last, after every accepted price and first period. Keep the
        # original public identity too: the alternate can't acquire a model by matching it.
        for entry, before, both in pending + two_sided:
            if room <= 0:
                break
            options = entry["price_data"]
            packet = block[nhl_full.BOTH_FIELD if both else nhl_full.FIELD]
            recovered = nhl_full.read(entry["row"], options, packet, now, both=both)
            if recovered:
                try:
                    games = _past_games(recovered, sport)
                    if not games or len(games) != len(recovered["research_log"]["games"]):
                        continue
                    rec = dict(entry["rec"], history=_past_tally(games, recovered["offer"]),
                               history_until=min(recovered["period_until"], _tab_deadline(recovered)))
                    delta = len(json.dumps(rec, separators=(",", ":"), allow_nan=False)) + 1 - before
                    if delta <= room:
                        entry["row"] = recovered
                        entry["rec"].update(rec)
                        room -= delta
                except (AttributeError, KeyError, IndexError, TypeError, ValueError, OverflowError):
                    continue


def _ladder_record(row, sport, count, *, now=None):
    import workspace_ladders
    rec = _bare_record(row, sport)
    rec["market"]["line_type"] = row["offer"]["variant"]
    until = _tab_deadline(row)
    rec["inventory_until"] = int(until)
    if sport == "nhl" and row["offer"]["scope"] == "first_period":
        rec["inventory_until"] = until
        rec["offer"]["expires_at"] = prices.iso(until)
    if "period_until" in row:
        rec["history_until"] = min(row["period_until"], until) if prices.proof_on() else row["period_until"]
        rec["history"]["listed_ids"] = [row["offer"]["event_id"], row["offer"]["player_id"]]
        # _bare_record counted only nhl_period.checked, identity-bound 1P
        # games. Compute the same point as history-p1 without altering the
        # sealed receipt. A renewed price cannot move its analysis clock.
        if sport == "nhl" and row["offer"]["scope"] == "first_period" and rec["history"].get("l20"):
            import history_point
            import workspace_points
            checked = row["quote"]["evaluated_at"]
            at = _ts(checked)
            period_end = at + prices.ANALYSIS_LIFE
            if prices.proof_on() and at < row["period_until"] <= at + prices.PROOF_LIFE:
                period_end = row["period_until"]            # extra() worked it out from the sealed proof
            tick = time.time() if now is None else now
            log = row["research_log"]
            if (log["verified_splits"] is True and rec["history"]["l20"]["n"] == len(log["games"])
                    and row["period_until"] == period_end and at <= tick < min(period_end, until)):
                point = history_point.estimate(((g[0], g[1], g[3]) for g in log["games"]),
                                               log["event_id"], before=checked)
                workspace_points.attach(rec, point)
    workspace_ladders._terms(rec, count)
    return rec


def _nhl_references(checked, now, feed=None):
    """Validate the exact forward and both live offers. Do not create a research_log."""
    from offer_contracts import nhl_position
    anchors, splits = {}, {}
    for row, why in checked:
        if not why and "forecast" in row and row["offer"]["platform"] == "underdog":
            rid = row["row_id"]
            anchors[rid] = None if rid in anchors else row
        if not why and "nhl_position_form" in row and len(splits) <= 16:
            try:
                if row["nhl_position_form"][1][0] == nhl_position.SPLIT:
                    o = row["offer"]
                    if isinstance(o["event_id"], str) and isinstance(o["player_id"], str):
                        splits[id(row)] = o["event_id"], o["player_id"]
            except (KeyError, IndexError, TypeError):
                continue
    groups = nhl_position.split_groups(checked, splits.values()) if 0 < len(splits) <= 16 else {}
    out = []
    for row, why in checked:
        if not why:
            key = splits.get(id(row))
            if "_nhl_reference" in row or "period_until" in row or "_peer_stamp" in row or "_linked_games" in row:
                row = {k: v for k, v in row.items() if k not in ("_nhl_reference", "period_until", "_peer_stamp", "_linked_games")}
            if "nhl_position_form" in row and os.getenv("SCOUT_NHL_POSITION_FORM_1227", "1") == "1":
                try:
                    main = anchors.get(row["nhl_position_form"][1][0])
                except (IndexError, KeyError, TypeError):
                    main = None
                if key is not None:
                    verified = nhl_position.checked_split(row, groups.get(key), feed, now)
                else:
                    verified = main and nhl_position.checked(row, main, now)
                if verified:
                    log, stop = verified
                    row = dict(row, _nhl_reference=log, period_until=stop)
        out.append((row, why))
    return out


def _nhl_peer_conflicts(doc, checked, pairs):
    """Check pre-deduplication receipts. Keep references for at most nhl_peer.MAX_PEERS pairs."""
    wanted = set()
    for left, right, _ in pairs:
        for row in (left["row"], right):
            o = row["offer"]
            wanted.add((o["platform"], o["offer_id"]))
            wanted.add((o["platform"], o["event_id"], o["player_id"]))
    seen, conflicts = {}, set()

    def remember(key, raw):
        if key in wanted and seen.setdefault(key, raw) != raw:
            conflicts.add(key)

    for row, _ in checked:
        o = row.get("offer") if isinstance(row, dict) else None
        if not isinstance(o, dict) or o.get("platform") != prices.UD:
            continue
        if isinstance(o.get("offer_id"), str):
            remember((prices.UD, o["offer_id"]), row)
        if isinstance(o.get("event_id"), str) and isinstance(o.get("player_id"), str):
            remember((prices.UD, o["event_id"], o["player_id"]), row)
    # Other game periods and stats for this PP athlete never count as a
    # conflict, unless the same provider offer ID labels two different rows.
    pos = prices.OFFER.index
    for raw in prices.groups("nhl", doc["research_prices"][prices.PP]["other"]):
        o = raw[0]
        oid, event, player = o[pos("offer_id")], o[pos("event_id")], o[pos("player_id")]
        if isinstance(oid, str):
            remember((prices.PP, oid), raw)
        if (o[pos("stat")] == "shots_on_goal" and o[pos("scope")] == "first_period"
                and isinstance(event, str) and isinstance(player, str)):
            remember((prices.PP, event, player), raw)
    return conflicts


def _match_nhl_forwards(index, now, doc, checked):
    """A provider-only 1P quote can show facts only from the same accepted snapshot."""
    from offer_contracts import nhl_peer
    feed = doc["feeds"].get(prices.UD)
    if not isinstance(feed, dict) or feed.get("state") != "ok":
        return
    seen = _ts(feed.get("at"))
    if seen is None or not 0 <= now - seen < prices.LIFE:
        return
    targets, corroborated = {}, {}
    for (book, _), item in index.items():
        row, o = item["row"], item["offer"]
        if book == prices.UD and "nhl_peer" in row:
            identity = nhl_peer.read(row, now)
            if identity and _ts(o["observed_at"]) == seen:
                k = identity[0]
                # Distinct IDs from one provider cannot share an official peer.
                targets[k] = None if k in targets else item
                if len(targets) > nhl_peer.MAX_PEERS:
                    return
        elif book == prices.PP and "period_until" in row and o["stat"] == "shots_on_goal" and o["scope"] == "first_period":
            link = row.get("link") or {}
            k = (link.get("event_id"), link.get("player_id"))
            if all(isinstance(v, str) for v in k):
                corroborated[k] = None if k in corroborated else row
    pairs = []
    for k, item in targets.items():
        if not item:
            continue
        other = corroborated.get(k)
        verified = other and nhl_peer.checked(item["row"], other, now)
        if verified:
            pairs.append((item, other, verified))
    if not pairs:
        return
    conflicts = _nhl_peer_conflicts(doc, checked, pairs)
    for item, other, (log, stop, stamp) in pairs:
        if any((o["platform"], o["offer_id"]) in conflicts or
               (o["platform"], o["event_id"], o["player_id"]) in conflicts
               for o in (item["offer"], other["offer"])):
            continue
        current = dict(item["row"], _nhl_reference=log, period_until=stop, _peer_stamp=stamp)
        # Only the facts and their expiry change. No player link, model or price crosses apps.
        view = _bare_record(current, "nhl")
        if view["history"].get("nhl_position_reference"):
            item["row"] = current
            item["rec"].update(history=view["history"], history_until=stop)


def _nhl_linked_games(index, now, doc, checked, *, reverified=False):
    """Recount game values at the target line. Only the display history and its expiry may change."""
    from offer_contracts.nhl_peer import BAD
    try:
        if reverified:
            from workspace_nhl_reverified import references
            refs = references(doc, checked, index, now, _tab_deadline, SOURCE_MAX_AGE_S, SNAPSHOT_MAX_AGE_S)
        else:
            from workspace_nhl_games import references
            refs = references(doc, checked, index, now, _tab_deadline)
        for item, (games, stop, stamp) in refs:
            source = dict(item["row"], _nhl_reference=games, _linked_games=True,
                          period_until=stop, _peer_stamp=stamp)
            series = _past_games(source, "nhl")
            if series and len(series) == len(games["games"]):
                tally = _past_tally(series, item["offer"])
                tally["nhl_linked_games"] = True
                if games.get("nhl_named_games") is True:
                    tally["nhl_named_games"] = True
                item["row"] = source
                item["rec"].update(history=tally, history_until=stop)
                if reverified:
                    item["_reverified"] = True  # private switch guard on a pinned card
    except BAD:
        return  # Optional game logs never block a fresh board.


def _without_period(row):
    if "_nhl_reference" in row:
        # Keep the independently verified full-game identity as before.
        return {k: v for k, v in row.items() if k not in ("_nhl_reference", "nhl_position_form", "period_until", "_peer_stamp", "nhl_peer", "_linked_games")}
    return {k: v for k, v in row.items() if k not in ("research_log", "link", "period_until")}


def _period_coverage(doc, sport, records, left, now):
    """Count offers, not groups. Expired captures never claim current coverage."""
    raw = doc.get("pp_period_prices")
    report = prices.period_counts(raw)
    scope = prices.PERIOD_SCOPE.get(sport)
    if not report or not scope or not prices.periods_on():
        return {}
    feed = doc["feeds"].get(prices.PP)
    seen = _ts(raw.get("seen"))
    sent = raw.get("sent")
    if (not isinstance(feed, dict) or feed.get("state") != "ok" or not seen
            or seen != _ts(feed.get("at")) or not 0 <= now-seen < prices.LIFE
            or type(sent) is not int or not 0 <= sent <= report["prices"]):
        return {}
    shown = sum(rec["ladder_size"] for rec in records if rec.get("price_ladder_only")
                and rec["market"]["period"] == scope)
    if shown > sent:
        return {}
    held = report["prices"] - shown
    if held:
        left["period_prices_held"] = held
    return {"period_prices":dict(report, sent=sent, shown=shown, held=held)}


def _board_bytes(sport, records, feeds, coverage):
    return json.dumps({"sport": sport, "records": records, "feeds": feeds, "coverage": coverage,
                       "platforms": {k: {"label": v, "kind": "pickem"} for k, v in remote.LABEL.items()}},
                      separators=(",", ":"), check_circular=not _cold_fast_on()).encode()


def _bind_research(previous, publication):
    """Invalidate prepared pages when a player's underlying research changes.

    CBB can receive ten verified games without a provider revision or a forecast.
    In hockey the same price can switch between a workload read and its baseline.
    A newer card shouldn't sit behind an older first page in either case. The
    existing hold revision is private to this process. Don't use it to change
    the quote, tell a model what to predict or renew a deadline.
    """
    if os.getenv("SCOUT_NS_RESEARCH_SYNC_1228", "1") != "1":
        return
    revision = (previous or {}).get("hold_rev", 0)
    if not previous or not revision:
        publication["hold_rev"] = 1
        return
    before, after = previous["index"], publication["index"]
    dirty = (previous.get("history_until") != publication.get("history_until")
             or len(before) != len(after))
    if not dirty and previous["body"] is not publication["body"]:
        for k, item in after.items():
            prev = before.get(k)
            if prev is None:
                dirty = True
                break
            a, b = prev["rec"], item["rec"]
            # Ignore a heartbeat with the same quote and same research. No
            # extra copy of the board or per-request scan is kept.
            if (a["offer"].get("revision") != b["offer"].get("revision")
                    or a["offer"].get("line") != b["offer"].get("line")
                    or a["offer"].get("over") != b["offer"].get("over")
                    or a["offer"].get("under") != b["offer"].get("under")
                    or a.get("player") != b.get("player") or a.get("market") != b.get("market")
                    or a.get("event") != b.get("event") or a.get("state") != b.get("state")
                    or a.get("slip_ok") != b.get("slip_ok")
                    or a.get("history") != b.get("history")
                    or a.get("research_sample") != b.get("research_sample")
                    or a.get("dfs_blocks") != b.get("dfs_blocks")
                    or any(a["scout"].get(f) != b["scout"].get(f) for f in
                           ("read_rev", "projection", "side", "p_side", "grade", "units", "units_model",
                            "chance_withheld", "model_version", "source_hold", "hold", "no_stake", "offer_fact"))):
                dirty = True
                break
    publication["hold_rev"] = (abs(revision) + 1 if dirty else revision)


def _publish_snapshot(sport, publication):
    """Only signal a changed hockey revision after it is visible to readers."""
    import league_cut
    previous = _SNAP.get(sport)
    league_cut.note(sport, previous, publication)       # what changed, line by line (cut-1231)
    _SNAP[sport] = publication
    if sport == "nhl" and previous:
        import league_ready
        changed = previous.get("hold_rev", 0) != publication.get("hold_rev", 0)
        if not changed and league_ready.follow_pub_on("nhl"):
            changed = (previous.get("body") is not publication.get("body")
                       and hash(previous.get("body")) != hash(publication.get("body")))
        if changed:
            league_ready.hockey_published(publication)


def _history_end(index):
    """The original proof limit of the records on this publication."""
    return min((x["row"].get("period_until", x["rec"]["history_until"])
                for x in index.values() if "history_until" in x["rec"]), default=math.inf)


def _period_limit(snap, due):
    # The grade and first-page caches already compare hold revisions. Do
    # not let the previous read survive a change in the proof window.
    snap["good_until"] = min(snap["quote_until"], due)
    if due == float("inf"):
        snap.pop("history_until", None)
        snap["hold_rev"] = -1
    else:
        snap.update(history_until=due, hold_rev=int(due * 1_000_000))


def _clock_records(index, built):
    """Bind a browser-visible lifetime to exactly the same proof as line_doc.

    Keep the provider's revision and observation time intact. One player can
    outlive another on a shared response. No renewal from the web cache.
    """
    if os.getenv("SCOUT_NS_CLOCK_1228", "1") != "1":
        return None
    stop = built + SNAPSHOT_MAX_AGE_S
    due = stop
    stamps = {}
    for item in index.values():
        # The server independently retires the snapshot at stop. A pinned
        # ladder keeps its actual offer lifetime even when a log ends first.
        end = _tab_deadline(item["row"])
        offer = item["rec"]["offer"]
        if offer.get("expires_at"):
            end = min(end, _ts(offer["expires_at"]) or 0)
        if end not in stamps:
            stamps[end] = datetime.fromtimestamp(end, timezone.utc).isoformat()
        offer["expires_at"] = stamps[end]
        item["until"] = end
        due = min(due, end)
    return due


def _bind_portraits(sport, snap):
    """A new board can change provider IDs to roster IDs without changing any of its prices."""
    snap.pop("portrait_preview", None)
    snap.pop("portrait_gen", None)
    if sport not in enabled():
        return
    snap["portrait_gen"] = next(_PORTRAIT_GENERATIONS)
    try:
        import img_index
        img_index.preview_roster(sport, snap)
    except Exception:  # Artwork is optional. Never hold up a publication for it.
        pass


def _retire_quotes(srv, sport):
    """Prune an elapsed per-line proof once, even if a refresh is late.

    Only a real worker publication can add back a row. Never refetch,
    republish a cached grade, or change deadlines for the other players.
    """
    with _PERIOD_LOCK:
        s, now = _SNAP.get(sport), time.time()
        if not s or now < s.get("price_due", math.inf):
            return s
        limit = s["built_at"] + SNAPSHOT_MAX_AGE_S
        if now >= limit:
            return None
        index = {k: item for k, item in s["index"].items() if now < item["until"]}
        removed = len(s["index"]) - len(index)
        if not removed:
            return s
        props = {k: keep for k, ids in s["props"].items() if (keep := [i for i in ids if i in index])}
        platforms = {k[0] for k in index}
        feeds = {k: (dict(v, state="stale", error=None) if k not in platforms and v.get("state") == "ok" else v)
                 for k, v in s["feeds"].items()}
        records = [i["rec"] for i in index.values()]
        got = sum(1 for i in index.values() if "forecast" in i["row"] or i["rec"]["history"]["l10"])
        coverage = dict(s["coverage"], current_offers=len(records), with_history=got,
                        pending_history=len(records)-got)
        # A ladder count is only valid on the capture that proved its scope.
        if "period_prices" in coverage and any(s["index"][k]["rec"].get("price_ladder_only")
                                                for k in s["index"].keys() - index.keys()):
            coverage.pop("period_prices")
        left = dict(s["left"], expired=s["left"].get("expired", 0) + removed)
        body = _board_bytes(sport, records, feeds, coverage)
        due = min(limit, min((i["until"] for i in index.values()), default=limit))
        # Never advance good_until: the next real read must be unconditional.
        fresh = dict(s, body=body, index=index, feeds=feeds, props=props, coverage=coverage,
                     rows=len(index), left=left, price_due=due, etag=None,
                     open_until=max((i["until"] for i in index.values()), default=0))
        if sport == "nhl" and "history_until" in s:
            # A removed quote must not trigger an identical second publication
            # when its games expire. Keep the old good_until and quote_until.
            stop = _history_end(index)
            if stop == math.inf:
                fresh.pop("history_until", None)
            else:
                fresh["history_until"] = stop
        _bind_research(s, fresh)
        _bind_portraits(sport, fresh)
        _swap_shared(srv, sport, s["body"], body)
        _publish_snapshot(sport, fresh)
        return fresh


def _swap_shared(srv, sport, before, after):
    # Only the current shared answer. Keep its original TTL and memory charge.
    if hasattr(srv, "_RG"):
        with srv._RG:
            key = ("ws_newsports", sport)
            hit = getattr(srv, "_RESULTS", {}).get(key)
            if hit and hit[2] is before:
                srv._RESULTS[key] = (*hit[:2], after, *hit[3:])


def _reverified_off(entry):
    if not entry.get("_reverified"):
        return False
    from workspace_nhl_reverified import enabled
    return not enabled()


def _retire_periods(srv):
    """One replacement per boundary. Keep the original quote, source clocks, locks and feed revision."""
    with _PERIOD_LOCK:
        s = _SNAP.get("nhl")
        now = time.time()
        if not s or (now < s.get("history_until", float("inf")) and not _reverified_off(s)):
            return s
        disabled = _reverified_off(s)
        index = dict(s["index"])
        due, retired = float("inf"), 0
        for key, item in index.items():
            stop = item["row"].get("period_until")
            if not stop:
                continue
            if now < stop and not (disabled and item.get("_reverified")):
                due = min(due, stop)
                continue
            row = _without_period(item["row"])
            rec = (_ladder_record(row, "nhl", len(item["price_data"][1]))
                   if row.get("price_ladder_only") else _bare_record(row, "nhl", verified_ids=item.get("_reprice_ids")))
            if "until" in item:
                rec["offer"]["expires_at"] = item["rec"]["offer"]["expires_at"]
            index[key] = dict(item, row=row, rec=rec)
            index[key].pop("_reverified", None)
            retired += bool(item["rec"]["history"]["l10"])
        coverage = dict(s["coverage"])
        coverage["with_history"] -= retired
        coverage["pending_history"] += retired
        body = _board_bytes("nhl", [x["rec"] for x in index.values()], s["feeds"], coverage)
        fresh = dict(s, index=index, body=body, coverage=coverage)
        if disabled:
            fresh.pop("_reverified", None)
            fresh["etag"] = None  # A later opt-in needs the worker packet again.
        _period_limit(fresh, due)
        _bind_research(s, fresh)
        _bind_portraits("nhl", fresh)
        _swap_shared(srv, "nhl", s["body"], body)
        _publish_snapshot("nhl", fresh)
        return fresh


def _price_flags(sport):
    """One publication signature for the board and the matching photo index."""
    base = prices.enabled(prices.PP), prices.enabled(prices.UD), prices.periods_on()
    if sport == "nhl":
        from offer_contracts import nhl_full
        from workspace_nhl_games import enabled
        from workspace_nhl_reverified import enabled as reverified
        from workspace_nhl_reprice import enabled as repriced
        return base + (nhl_full.enabled(), nhl_full.both_enabled(), repriced(), reverified(), enabled())
    if sport == "cbb":
        return base + (os.getenv("SCOUT_RESEARCH_1220") != "0" and os.getenv("SPORTS_CBB_DFS_BOXES_0101", "1") == "1",)
    return base + (cfb_fantasy_prices.enabled(),) if sport == "cfb" else base


def _retire_cbb_inputs(srv, expected):
    """Retire only elapsed box evidence. No new fetch or extension of the quote."""
    with _PERIOD_LOCK:
        s, now = _SNAP.get("cbb"), time.time()
        if s is not expected or now < s.get("dfs_until", math.inf):
            return s
        index = dict(s["index"])
        due, changed = math.inf, False
        for key, item in index.items():
            proof = item["rec"].get("dfs_blocks")
            if not proof:
                continue
            end = _ts(proof["expires_at"])
            if now < end:
                due = min(due, end)
                continue
            rec = dict(item["rec"])
            rec.pop("dfs_blocks")
            index[key] = dict(item, rec=rec)
            changed = True
        if not changed:
            # The normal price retirement already removed the parent.
            s["dfs_until"] = due
            return s
        body = _board_bytes("cbb", [item["rec"] for item in index.values()], s["feeds"], s["coverage"])
        fresh = dict(s, body=body, index=index, dfs_until=due)
        _bind_research(s, fresh)
        _swap_shared(srv, "cbb", s["body"], body)
        _publish_snapshot("cbb", fresh)
        return fresh


def _cbb_rotation_samples(packet, row, rec, rid, event, player, seen):
    """Recheck the exact rotation games omitted by a full research box quota."""
    f, j = row["forecast"], row["join"]
    samples = packet["rotation"]
    if (not isinstance(samples, dict) or not 1 <= len(samples) <= len(packet["rows"])
            or not samples.keys() <= packet["rows"].keys()
            or not isinstance(samples[rid], list) or len(samples[rid]) != 2):
        return
    fid, games = samples[rid]
    at = _ts(f["forecast_at"])
    if (not isinstance(fid,str) or not 0 < len(fid) <= 128 or fid != f["id"] or fid != j["forecast_receipt_id"]
            or f["version"] != j["model_version"] or f["version"] != "ns-base-3"
            or f["artifact_sha256"] != j["artifact_sha256"] or row["identity"]["source"] != "espn"
            or row["offer"]["platform"] not in ("prizepicks","underdog")
            or j["offer_revision"] != row["offer"]["revision"] or not at <= _ts(j["forecast_confirmed_at"])
            or rec["scout"]["projection_at"] != f["forecast_at"]
            or rec["scout"]["projection_model"] != row["rotation"]["model"]
            or not isinstance(games,list) or not 3 <= len(games) == f["sample"] <= 20
            or len(games) != rec["history"]["l20"]["n"] or len(games) != rec["scout"]["rotation"]["games"]
            or len(games) != len(row["history"]["games"])):
        return
    by = {g["event_id"]:g for g in row["history"]["games"]}
    values = []
    for eid, start, pts, blk, minutes, known, completed in games:
        g = by.pop(eid)
        if (completed is not True or eid == event or not isinstance(eid,str) or not re.fullmatch(r"cbb:espn:[1-9]\d{0,17}", eid)
                or start != g["start"] or pts != g["value"] or not _num(g["value"])
                or not all(_num(x) and 0 <= x < 1e6 and int(x) == x for x in (pts,blk))
                or not _num(minutes) or not 0 < minutes <= 70
                or "volume" in g and (g.get("unit") != "min" or g["volume"] != minutes)
                or not all(isinstance(t,str) and len(t) <= 40 for t in (start,known))
                or not _ts(start) < _ts(known) <= min(at,seen)):
            return
        values.append((eid,start,blk))
    return values


def _cbb_dfs_blocks(doc, index, now):
    """Allow only the worker's verified fantasy input on the very same public points row."""
    import history_point
    from offer_contracts import research_boxes

    due = float("inf")
    packet = doc.get("dfs_blocks")
    if (not isinstance(packet, dict) or doc.get("sport") != "cbb" or "analysis_at" in doc
            or not isinstance(packet.get("rows"), dict) or not 1 <= len(packet["rows"]) <= 16
            or packet.get("built_at") != doc.get("built_at") or not isinstance(doc.get("source"), dict)
            or packet.get("source_at") != doc["source"].get("last_success")):
        return due
    for rid, wire in packet["rows"].items():
        try:
            item = index.get(("prizepicks", rid)) or index.get(("underdog", rid))
            if not item:
                continue
            row, rec = item["row"], item["rec"]
            o, ident = row["offer"], row["identity" if "forecast" in row else "research_log"]
            meta = row["join" if "forecast" in row else "quote"]
            event, player = rec["event"]["id"], rec["player"]["id"]
            seen, built, source = _ts(o["observed_at"]), _ts(packet["built_at"]), _ts(packet["source_at"])
            stop = min(_ts(doc["expires_at"]), built + SNAPSHOT_MAX_AGE_S, source + SOURCE_MAX_AGE_S, _tab_deadline(row))
            if (not isinstance(wire["expires_at"], str) or len(wire["expires_at"]) > 40
                    or not isinstance(o["observed_at"], str) or len(o["observed_at"]) > 40 or len(o["revision"]) > 128
                    or not (source <= built <= now < _ts(wire["expires_at"]) <= stop and seen <= built)
                    or _ts(meta["evaluated_at"]) != built
                    or meta.get("quote_fresh" if "forecast" in row else "fresh") is not True
                    or meta.get("quote_observed_at" if "forecast" in row else "observed_at") != o["observed_at"]
                    or doc["feeds"][o["platform"]]["state"] != "ok"
                    or rec["event"]["id_kind"] != "canonical" or event != ident["event_id"] or player != ident["player_id"]
                    or o["stat"] != "points" or o["scope"] != "full_game" or o["variant"] != "standard"
                    or row.get("inferred_roster") or row.get("quote", {}).get("missing_reason")
                    or any(obj.get(k) for obj in (o, row, ident, meta, row.get("forecast", {}), row.get("history", {}))
                           for k in ("prior_only", "unsupported", "stale", "out", "withdrawn", "inactive", "cancelled"))
                    or rec["offer"]["offer_id"] != rid or rec["offer"]["seen_at"] != o["observed_at"]
                    or rec["offer"]["revision"] != o["revision"]):
                continue
            # Validate every published game against this precise row. A correction
            # that loses even one observed block invalidates the entire component.
            boxes = doc["research_boxes"]
            if isinstance(packet.get("rotation"),dict) and rid in packet["rotation"]:
                if not isinstance(boxes,dict) or not 0 < len(boxes) <= 96 or rid in boxes:
                    continue
                values = _cbb_rotation_samples(packet,row,rec,rid,event,player,seen)
                if not values:
                    continue
            else:
                past = boxes[rid][1]
                if not 3 <= len(past) <= 20 or len(past) != rec["history"]["l20"]["n"]:
                    continue
                by = {eid: {"series_id": eid, "value": v[1]} for eid, v in past.items()}
                research_boxes.merge("cbb", boxes, row, by)
                values = [(eid, past[eid][0], b["stats"]["blocks"]) for eid, b in by.items()]
            if any(not _num(x) or x != int(x) for _, _, x in values):
                continue
            point = history_point.estimate(values, event, before=o["observed_at"])
            expected = {"offer_id": rid, "row_id": rid, "player_id": player, "event_id": event,
                        "revision": o["revision"], "stat": "blocks", "scope": "full_game",
                        "observed_at": o["observed_at"], "expires_at": wire["expires_at"],
                        "source": "research_boxes", "point": point}
            if (point and wire == expected and _num(wire["point"]["projection"])
                    and type(wire["point"]["n"]) is int):
                rec["dfs_blocks"] = expected
                due = min(due, _ts(wire["expires_at"]))
        except (KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError):
            continue
    return due


def build_boot_body(sport, doc, saved_at, now=None):
    """G8c: rebuild a new-sport board body purely from a saved upstream doc at current `now`
    using the current process's code/policy without mutating _SNAP or publication_watch."""
    if sport not in enabled() or not isinstance(doc, dict):
        return None, None
    return _build(None, sport, boot_doc=(doc, saved_at, now))


def _build(srv, sport, *, boot_doc=None):
    query = {"sport": sport}
    import supplemental_books
    if sport in supplemental_books.panels() and os.getenv("SCOUT_RESEARCH_1220") != "0":
        query["supplemental"] = "1"
    # boards-1223: the sports service says "the same document as last time" in a few hundred bytes. Then the board stands as it is -
    # not read, built, graded and compressed again - as long as none of its lines has reached its own end.
    price_flags = _price_flags(sport)
    if boot_doc is not None:
        doc, saved_at, forced_now = boot_doc
        prev, etag = None, None
        now = time.time() if forced_now is None else float(forced_now)
    else:
        prev, path = _SNAP.get(sport), "/api/sports/newsports/board"
        same = (prev if remote.same_on() and prev and prev.get("etag") and prev["query"] == query and time.time() < prev.get("quote_until", prev["good_until"])
                and prev.get("price_flags", price_flags) == price_flags
                else None)
        doc, etag = remote.call(srv, path, query, **({"etag": same["etag"]} if same else {}))
        now = time.time()
        if doc is remote._NOT_MODIFIED:
            if now < same.get("quote_until", same["good_until"]) and 0 <= now - same["built_at"] <= SNAPSHOT_MAX_AGE_S:
                # Even a 304 spanning the evidence boundary can keep the exact quote.
                if sport == "cbb" and now >= same.get("dfs_until", math.inf):
                    same = _retire_cbb_inputs(srv, same)
                if sport == "nhl" and now >= same.get("history_until", float("inf")):
                    same = _retire_periods(srv)
                if same is not None:
                    same["at"] = now
                    return 200, same["body"]
            doc, etag = remote.call(srv, path, query)       # a line ended while we asked
            now = time.time()
    if (not isinstance(doc, dict) or doc.get("schema") != SCHEMA or doc.get("sport") != sport
            or not isinstance(doc.get("rows"), list) or not isinstance(doc.get("feeds"), dict)):
        if boot_doc is not None:
            return None, None
        raise remote.Down("wrong sport")
    built = _ts(doc.get("built_at"))
    if built is None or not 0 <= now - built <= SNAPSHOT_MAX_AGE_S:
        if boot_doc is not None:
            return None, None
        raise remote.Down("stale snapshot")
    if boot_doc is None and "supplemental" in query:
        supplemental_books.observe(sport, doc)
    records, index, props, left = [], {}, {}, {}
    open_until = 0
    shown, expired = {}, {}                  # per book: rows on the board / rows that aged out (newest observed_at)
    checked = [(row, _row_problem(row, sport, now)) for row in (doc.get("rows") or [])[:MAX_ROWS]]
    if sport == "nhl" and any(not why and ("nhl_position_form" in row or "_nhl_reference" in row or "period_until" in row
                                           or "_linked_games" in row or "_peer_stamp" in row)
                              for row, why in checked):
        checked = _nhl_references(checked, now, doc["feeds"].get(prices.UD))
    shared = _shared_workload([row for row, why in checked if not why], sport)
    for row, why in checked:
        if why:
            left[why] = left.get(why, 0) + 1
            if why == "expired":
                try:
                    p, t = row["offer"]["platform"], _ts(row["offer"]["observed_at"])
                except (KeyError, TypeError):
                    continue
                if p in remote.PICKEM and t is not None:
                    expired[p] = max(expired.get(p, t), t)
            continue
        try:
            rec = _record(row, sport, shared)
            if sport in ("cfb", "cbb") and (rec["scout"].get("offer_fact") or {}).get("kind") == "model_side_not_offered":
                _offered_college(row, rec, now, built)
        except (KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError):
            left["malformed"] = left.get("malformed", 0) + 1
            continue
        shown[row["offer"]["platform"]] = shown.get(row["offer"]["platform"], 0) + 1
        k = (row["offer"]["platform"], row["row_id"])
        if k in index:
            continue
        records.append(rec)
        open_until = max(open_until, _tab_deadline(row))
        index[k] = {"rec": rec, "row": row, "offer": row["offer"]}
        pk = (rec["event"]["id"], rec["player"]["key"], rec["market"]["stat"], rec["market"]["period"])
        props.setdefault(pk, []).append(k)
    for rec, until in _price_rows(doc, sport, index, now):
        records.append(rec)
        shown[prices.PP] = shown.get(prices.PP, 0) + 1
        open_until = max(open_until, until)
    if sport == "cfb":
        try:
            _cfb_card_pairs(index, doc["feeds"].get(prices.PP), now)
        except (TypeError, AttributeError, ValueError, KeyError, IndexError, OverflowError):
            pass  # Optional card links never block the board.
    if (sport == "nhl" and os.getenv("SCOUT_NHL_POSITION_FORM_1227", "1") == "1"
            and any(not why and "nhl_peer" in row for row, why in checked)):
        _match_nhl_forwards(index, now, doc, checked)
    if sport == "nhl" and price_flags[-1] and doc.get("research_prices"):
        _nhl_linked_games(index, now, doc, checked)
    if sport == "nhl" and price_flags[-2] and doc.get("nhl_reverified_games"):
        _nhl_linked_games(index, now, doc, checked, reverified=True)
    if sport == "nhl" and price_flags[-3] and doc.get("nhl_repriced_ids"):
        import workspace_nhl_reprice
        workspace_nhl_reprice.apply(doc, checked, index, props, now, SOURCE_MAX_AGE_S, SNAPSHOT_MAX_AGE_S)
    feeds = {p: {"state": v.get("state") if v.get("state") in ("ok", "stale", "failed") else "failed", "at": v.get("at"),
                 "error": None if v.get("state") == "ok" else "Source unavailable"}
             for p, v in (doc.get("feeds") or {}).items() if p in remote.PICKEM and isinstance(v, dict)}
    # ns-sweep-1212: a book never says 'ok' with nothing on the board. Every row of it aged out (quote older than
    # QUOTE_MAX_AGE_S) -> 'stale' since its newest read (the hub's "Lines older than ... stay off the board until the next good
    # read"); no row at all -> 'empty' (nothing listed), as the CS2 / books feeds.
    for p, f in feeds.items():
        if f["state"] != "ok" or shown.get(p):
            continue
        if p in expired:
            f.update(state="stale", at=datetime.fromtimestamp(expired[p], timezone.utc).isoformat(), error=None)
        else:
            f.update(state="empty", error=None)
    with_history=sum(1 for x in index.values() if "forecast" in x["row"] or x["rec"]["history"]["l10"])
    coverage = {"current_offers": len(records), **_period_coverage(doc, sport, records, left, now),
                "with_history": with_history, "pending_history": len(records)-with_history,
                "history_at": doc.get("analysis_at", doc.get("built_at"))}
    price_due = _clock_records(index, built)
    dfs_due = (_cbb_dfs_blocks(doc, index, now) if sport == "cbb" and price_flags[-1] and doc.get("dfs_blocks")
               else float("inf"))
    body = _board_bytes(sport, records, feeds, coverage)
    if boot_doc is not None:
        if not records:
            return None, None
        hard = built + SNAPSHOT_MAX_AGE_S
        if price_due is not None:
            hard = min(hard, price_due)
        if dfs_due < math.inf:
            hard = min(hard, dfs_due)
        if sport == "nhl":
            due = _history_end(index)
            if due < float("inf"):
                hard = min(hard, due)
        if open_until:
            hard = min(hard, open_until)
        if now >= hard:
            return None, None
        return body, {"saved_at": saved_at, "built_at": built, "until": hard}
    import spent                              # mem-1223: one player's games and match lie on dozens of lines; kept once from here on
    teams = doc.get("game_teams") if isinstance(doc.get("game_teams"), dict) else {}
    for x in index.values():
        if "forecast" in x["row"] and (own := teams.get((x["row"].get("identity") or {}).get("player_id"))):
            x["teams"] = own
    spent.equal([x["rec"] for x in index.values()])
    spent.equal([x["row"] for x in index.values()])
    for x in index.values():
        x["offer"] = x["row"]["offer"]
    if prev and prev["body"] == body:
        body = prev["body"]                             # the same bytes = the same object: nothing is graded or compressed again
    import primary_offer_parity
    import publication_watch
    gap = publication_watch.advance(prev, records, now)
    publication = {"body": body, "index": index, "props": props, "at": now, "built_at": built, "feeds": feeds,
                    "publication_watch": gap,
                    "primary_parity": primary_offer_parity.check(doc, records, index, now, checked=checked),
                    "etag": etag if isinstance(etag, str) else None, "query": query, "price_flags": price_flags,
                    "good_until": _held_until([x["row"] for x in index.values()], checked, now, periods=sport != "nhl"),
                    # Private input for /img/index only. Neither the offer nor the public card includes upstream URLs.
                    "images": doc["images"] if isinstance(doc.get("images"), dict) else {},
                    "period_photo_refs": doc["period_photo_refs"] if isinstance(doc.get("period_photo_refs"), dict) else {},
                    **({"research_weather": doc["research_weather"]} if sport == "cfb" and doc.get("research_weather") else {}),
                    **({"research_maps": doc["research_maps"]} if sport in ("valorant", "cod") and doc.get("research_maps") else {}),
                    **({"research_boxes": doc["research_boxes"]} if sport in ("wnba","cbb","nhl","mlb","cfb") and doc.get("research_boxes") else {}),
                    "rows": len(records), "left": left, "open_until": open_until}
    if price_due is not None:
        publication.update(price_due=price_due, coverage=coverage)
    if dfs_due < math.inf:
        publication.update(dfs_until=dfs_due, coverage=coverage)
    if sport == "nhl":
        # The proof's own end. A record's also stops at its quote, which moves with every price feed: read here, each feed would look
        # like new research and send the readers of the finished board away to wait for the next (league_ready._why_not).
        due = _history_end(index)
        if price_flags[-2] and doc.get("nhl_reverified_games") and any(x.get("_reverified") for x in index.values()):
            publication["_reverified"] = True
        publication["coverage"] = coverage
        publication["quote_until"] = publication["good_until"]
        _period_limit(publication, due)
    _bind_portraits(sport, publication)
    with _PERIOD_LOCK:
        _bind_research(_SNAP.get(sport), publication)
        _publish_snapshot(sport, publication)
    if not (prev and prev["body"] is body):
        import workspace_api
        workspace_api.pools_due()                       # gen-1: Auto-build's picks of this board are made behind the readers
    if records:
        try:
            import boot_boards
            boot_boards.save_newsports(sport, doc, now)
        except Exception:
            pass
    return 200, body


def snapshot(srv, sport):
    """The current snapshot of one switched-on new sport, or None (switch off, never read, or the last good file past its own
    SNAPSHOT_MAX_AGE_S). bugfix-1216: one failed read keeps the last good file inside that limit, as the NBA / NFL board does;
    it emptied the board and answered 503. A slip leg is still re-checked on the sports service (check_leg fails closed)."""
    if sport not in enabled():
        return None
    try:
        srv.shared(("ws_newsports", sport), lambda: _build(srv, sport), ttl=SNAP_TTL)
    except Exception:                                  # noqa: BLE001 - transient-failure rule: the age limit below decides
        pass
    s = _SNAP.get(sport)
    if s and time.time() >= s.get("price_due", math.inf):
        s = _retire_quotes(srv, sport)
    if sport == "cbb" and s and s.get("dfs_until", math.inf) <= time.time():
        s = _retire_cbb_inputs(srv, s)
    if (sport == "nhl" and s and time.time() <= s["built_at"] + SNAPSHOT_MAX_AGE_S
            and (s.get("history_until", float("inf")) <= time.time() or _reverified_off(s))):
        s = _retire_periods(srv)
    if s is None or not 0 <= time.time() - s["built_at"] <= SNAPSHOT_MAX_AGE_S:
        return None
    return s


def visible(sport):
    """The tab may show: switch on, and the last good read is recent, current and not empty (in memory only, no I/O)."""
    s = _SNAP.get(sport)
    now = time.time()
    return (sport in enabled() and s is not None and s["rows"] > 0 and now < s.get("open_until", 0)
            and 0 <= now - s["at"] <= SHOW_MAX_AGE_S
            and 0 <= now - s["built_at"] <= SNAPSHOT_MAX_AGE_S)


def _vlr_previous(row, games):
    """Show all-map context separately. Only the exact position can contribute to L10."""
    try:
        a, o = row["vlr_prior"], row["offer"]
        before = _ts(a["before"])
        n = a["count"]
        if (o["sport"] != "valorant" or o["platform"] != "prizepicks"
                or o["scope"] not in ("map2", "map3", "map4", "map5")
                or not before or not before <= _ts(row["quote"]["evaluated_at"]) < _ts(o["start"])
                or a["book_event"] != o["event_id"]
                or any(a[k] != o[k] for k in ("scope", "player_id", "offer_id", "stat"))
                or any(not a[k].startswith("valorant:vlr:") for k in ("athlete", "event"))
                or any(data.get(k, a[v]) != a[v] for data in (row.get("link") or {}, row.get("research_log") or {})
                       for k,v in (("event_id","event"),("player_id","athlete")))
                or type(n) is not int or not 1 <= n <= 10
                or not all(_num(a[k]) and a[k]>=0 for k in ("avg","per_round"))):
            return []
        label = o["stat"].replace("_", " ")
        return [
            {"group": "Game log", "label": "Later map",
             "value": ("Only previous series count here. No new pregame estimate after series start." if games else
                       "No prior result at this map number in the sample. Other maps are shown separately.")},
            {"group": "Game log", "label": f"All positions · {n} " + ("map" if n==1 else "maps"),
             "value": f"{a['avg']:.1f} {label} per map · {a['per_round']:.2f} per round before this series."},
        ]
    except (KeyError, TypeError, ValueError, AttributeError):
        return []


def price_state(snap, book, rid):
    """A pinned card cannot outlive a shorter price, even during the shared card TTL."""
    x = (snap.get("index") or {}).get((book, rid))
    if not x:
        return ()
    row = x["row"]
    now = time.time()
    key = ()
    if x.get("price_data"):
        current = prices.public(x["price_data"], row["offer"], now, _tab_deadline(row))
        key = (("prices", x["price_data"][0], len(current)),)
    if cfb_fantasy_prices.FIELD in x:
        panel = cfb_fantasy_prices.display(snap, x, now, _tab_deadline(row))
        key += ((cfb_fantasy_prices.FIELD, prices.digest(panel)),)
    if (ids := x.get("_reprice_ids")):
        key += (("nhl_repriced_ids", ids["event_id"], ids["player_id"]),)
    if now < row.get("period_until", 0) and not _reverified_off(x):
        if row.get("_nhl_reference"):
            key += (("position", row.get("_peer_stamp") or row["nhl_position_form"][0]),)
        elif (row.get("research_log") or {}).get("prior_only"):
            # A still-open full-game alternative can outlive either standard source.
            key += (("prior", row["period_until"], prices.digest(row["research_log"])),)
        elif (row.get("research_log") or {}).get("nhl_full"):
            key += (("full", row["research_log"]["nhl_full"]),)
        elif x.get("price_data"):
            key += (("period", row["research_log"]["nhl_1p"][0]),)
    return key


def line_doc(srv, sport, book, rid, snap=None):
    snap = (_SNAP.get(sport) or {}) if snap is None else snap
    x = snap.get("index", {}).get((book, rid))
    now = time.time()
    extra = x and x["row"].get("price_ladder_only")
    if not x or now >= x.get("until", math.inf) or (
            _bare_problem(x["row"], sport, now, alternative=True) if extra else _row_problem(x["row"], sport, now)):
        return 404, {"error": "offer_unavailable"}
    r, row = x["rec"], x["row"]
    ladder = prices.public(x["price_data"], row["offer"], now, _tab_deadline(row)) if x.get("price_data") else []
    if extra and not ladder:
        return 404, {"error": "offer_unavailable"}
    if (extra or row.get("_nhl_reference")) and "period_until" in row and (now >= row["period_until"] or _reverified_off(x)):
        # Drop only expired evidence, leaving the same still-open price.
        row = _without_period(row)
        r = (_ladder_record(row, sport, len(ladder)) if extra else
             _bare_record(row, sport, verified_ids=x.get("_reprice_ids")))
        if "until" in x:
            r["offer"]["expires_at"] = x["rec"]["offer"]["expires_at"]
    options = {"price_ladder": ladder} if ladder else {}
    if sport == "cfb" and book == prices.PP and cfb_fantasy_prices.FIELD in x:
        panel = cfb_fantasy_prices.display(snap, x, now, _tab_deadline(row))
        if panel:
            options[cfb_fantasy_prices.FIELD] = panel
    import workspace_h2h
    opp = r["player"].get("opponent")
    meetings = [{"date": game_day(g[1], sport), "opponent": opp, "value": g[3], "event_id":g[0]}
                for g in row.get("meetings", []) if isinstance(g, list) and len(g)==4 and _num(g[3])]
    hh = workspace_h2h.h2h(meetings, opp, r["offer"]["line"]) if meetings else None
    maps = row.get("map_mix", []) if sport == "cod" else []
    if "forecast" not in row:
        games = _past_games(row, sport)
        context = [{"label": "History period", "value": period_label(row["offer"]["scope"]), "group": "Game log"}]
        if sport=="valorant" and row.get("vlr_prior"):
            context.extend(_vlr_previous(row,games))
        if not games and sport=="cod" and row["offer"]["stat"]=="kills" and row.get("prior_modes"):
            try:
                info=row["prior_modes"]
                scope=row["offer"]["scope"]
                if (scope in ("map6","map7","map8","map9") and info["period"]==scope
                        and info["player_id"]==row["offer"]["player_id"]
                        and info["book_event"]==row["offer"]["event_id"]
                        and info["offer_id"]==row["offer"]["offer_id"]
                        and all(str(info[k]).startswith("cod:breakingpoint:") for k in ("athlete","event"))
                        and all((row.get("link") or {}).get(k,info[v])==info[v]
                                for k,v in (("player_id","athlete"),("event_id","event")))
                        and _ts(info["before"]) and _ts(info["before"])<_ts(row["quote"]["evaluated_at"])):
                    data=[{"label":mode,"value":f"{avg:.1f} kills per map · {n} maps","group":"Earlier maps by mode"}
                          for mode,n,avg in info["by_mode"][:6] if isinstance(mode,str) and len(mode)<=44
                          and type(n)is int and 0<n<=10 and _num(avg) and avg>=0]
                    if data:
                        context.append({"label":period_label(scope), "group":"Game log",
                            "value":"No earlier result for this map number on this title in the sample. Mode averages cover other map positions."})
                        context.extend(data)
            except (ValueError,KeyError,TypeError,IndexError,AttributeError,OverflowError):
                pass
        if games and sport == "nhl" and row.get("_linked_games"):
            platform = "PrizePicks" if book == prices.PP else "Underdog"
            context.append({"label":"NHL game log", "group":"Game log",
                            "value":f"Official results counted at this {platform} line. The game log is shown for comparison."})
        elif games and sport in ("cfb","nhl") and (row.get("_nhl_reference") or row["research_log"].get("verified_splits")):
            market = row["offer"]["stat"]
            if sport=="cfb":
                desc = ("Opening touchdown of the game. A pass goes to the receiver." if market=="first_td_scorer"
                        else "All touchdowns credited to the scorer, including returns and recoveries. Passing touchdowns are excluded."
                        if market == pp_final.ANY
                        else "Rushing and receiving touchdowns only." if market=="rush_rec_td"
                        else "Longest completed pass in the final box or verified play log." if market=="longest_completion"
                        else "Plays in the selected period, reconciled to each final box. Counts appearances in the game.")
                context.append({"label":"ESPN scoring log","value":desc,"group":"Game log"})
            else:
                desc = ("First goal of the game, excluding shootouts." if market=="first_goal_scorer"
                        else "Faceoffs won in the NHL skater report, matched to the final box." if market=="faceoffs_won"
                        else "PrizePicks skater scoring includes overtime and power-play assists. Shootout attempts are excluded."
                        if market=="pp_skater_fantasy"
                        else "First-period shots on goal, including goals. Only games with verified first-period ice time count."
                        if market=="shots_on_goal" and row["offer"]["scope"]=="first_period"
                        else f"First-period {market} from the NHL scoring log. Only games with verified first-period ice time count."
                        if market in ("goals", "assists", "points") and row["offer"]["scope"]=="first_period"
                        else "Goals and assists on the power play, excluding shootouts.")
                context.append({"label":"NHL scoring log","value":desc,"group":"Game log"})
                if row.get("_nhl_reference"):
                    context.append({"label":"Forward position", "group":"Game log",
                                    "value":"The NHL and Underdog list different forward positions. "
                                            "These shots are shown for comparison only."})
        if games and sport == "nhl" and (row.get("research_log") or {}).get("prior_only"):
            context.append({"label": "NHL game log", "group": "Game log",
                            "value": "Previous games only. Tonight’s lineup is unconfirmed."})
        if games and sport == "cod":
            if row["research_log"].get("active_series"):
                context.append({"label":"Series in progress","group":"Game log",
                                "value":"Earlier matches only. The lineup was confirmed after the original start time. No forecast or stake."})
            elif row["research_log"].get("late_roster_at"):
                context.append({"label":"Late lineup", "group":"Game log",
                                "value":"The lineup arrived after the listed series start. Only earlier matches are shown. No forecast or stake."})
            if row["research_log"].get("pregame_at"):
                context.append({"label":"Before the series", "group":"Game log",
                                "value":"Prior matches only. This series is excluded. The map counts only if played."})
            if row["research_log"].get("schedule_difference"):
                context.append({"label": "Start times differ", "value": "The earlier of both listed times is used for lock.", "group": "Game log"})
            metric = row["offer"]["stat"]
            if metric=="combo_kills":
                context.append({"label": "Combined kills", "value": "Both teammates played Maps 1 and 2 together.", "group": "Game log"})
            if metric=="kd_ratio":
                context.append({"label": "K/D", "value": "Total kills divided by total deaths over the selected period.", "group": "Game log"})
        if games and sport=="nhl" and row["offer"]["stat"]=="minutes":
            context.append({"label":"Time on ice","value":"Decimal minutes from official NHL games. 0.25 minutes is 15 seconds.","group":"Game log"})
        if games and sport == "valorant" and row["research_log"].get("prior_only"):
            context.append({"label": "Previous series only", "group": "Game log",
                            "value": ("PrizePicks and VLR list different start times. Earlier Maps 1–3 results only."
                                      if row["offer"]["platform"] == "prizepicks" else
                                      "VLR history for this player. The matchup or lineup is unconfirmed. No forecast or stake.")})
        if games and sport == "valorant" and row["research_log"].get("schedule_difference"):
            context.append({"label": "Start times differ", "value": "VLR and Underdog list different times. Player history only.", "group": "Game log"})
        if games:
            context.append({"label": "Verified results", "value": len(games), "group": "Game log"})
        if r["player"]["role"]:
            context.append({"label": "Role", "value": r["player"]["role"], "group": "Player"})
        history = {"series": games, "tally": r["history"]["l10"], "avg": r["history"]["avg"], "scope": row["offer"]["scope"]}
        if games and sport == "nhl" and row["offer"]["stat"] == "pp_skater_fantasy":
            from offer_contracts import nhl_market
            profile = nhl_market.explain(row, r, games)
            if profile:
                history["fantasy"] = profile
        if games and row["offer"]["stat"] in pp_final.WEIGHTS:
            profile = pp_final.explain(row, r, games)
            if profile:
                history["fantasy"] = profile
        if sport=="cfb" and r.get("pair_verified") and os.getenv("SCOUT_RESEARCH_1220")!="0" and cfb_pairs.bound(row,r):
            pair = cfb_pairs.card(row,game_day)
            if pair:
                options["pair_history"] = pair
                if pair["common"]:
                    context.append(dict(group="Shared games",label="Combined totals",
                                        value=" · ".join(str(g["value"]) for g in pair["common"])))
                context.extend(dict(group="Individual games",label=p["name"],
                                    value=" · ".join(str(g["value"]) for g in p["games"])) for p in pair["players"])
        return 200, {"record": r, "forecast": None, **options,
                     "history": history,
                     "context": {"rows": context}, "books": [{**r["offer"], "row_id": r["offer"]["offer_id"], "key": r["key"],
                                                               "line_type": r["market"]["line_type"], "scout_side": None,
                                                               "p_side": None, "grade": None}],
                     "market_books": {"same": [], "other": []}, "h2h": hh, "map_mix": maps,
                     "market": {"available": False, "reason": "No verified price for this exact player market."}}
    f, h = row["forecast"], row.get("history") or {}
    games = [{"date": game_day(g.get("start"), sport), "value": g.get("value"), "opponent": "",
              "source": str(g.get("event_id") or "").split(":")[1] if str(g.get("event_id") or "").count(":") >= 2 else ""}
             for g in (h.get("games") or [])[:20] if _num(g.get("value"))]
    for game, raw in zip(games, (g for g in (h.get("games") or [])[:20] if _num(g.get("value")))):
        game.update({k: raw[k] for k in ("volume", "unit", "splits") if k in raw})
        game.update(met(x, raw.get("event_id"), sport))
    unit = "series" if sport in ESPORTS else "games"
    # The projection on the card can come from the workload read, over its own games; the chance keeps the base forecast's.
    layer, base = r["scout"].get("workload_games"), f.get("sample") or 0
    context = [{"label": "History period", "value": period_label(row["offer"]["scope"]), "group": "Game log"},
               {"label": "Verified results", "value": len(games), "group": "Game log"},
               {"label": "Forecast sample", "value": f"{layer or base} completed {unit}", "group": "Used in forecast"}]
    if layer and base and layer != base and _num(r["scout"].get("p_side")):
        context.append({"label": "Chance sample", "value": f"{base} completed {unit}", "group": "Used in forecast"})
    if r["player"]["role"]:
        context.append({"label": "Role", "value": r["player"]["role"], "group": "Player"})
    # mw-1220 (mlb-wnba-1220): the matchup that moved an mw-1 chance (unknown parts are absent, never shown as 0)
    mu = f.get("matchup") if f.get("shown_model") and isinstance(f.get("matchup"), dict) else {}
    for label, k in (("Opposing starter", "opp_sp_name"), ("Opponent", "opp")):
        if isinstance(mu.get(k), str) and mu[k]:
            context.append({"label": label, "value": mu[k], "group": "Used in forecast"})
    for label, k in (("Opponent adjustment", "opp_factor"), ("Park adjustment", "park_factor")):
        if _num(mu.get(k)) and mu[k] > 0:
            context.append({"label": label, "value": f"{(mu[k] - 1) * 100:+.1f}%", "group": "Used in forecast"})
    hands = {"R": "Right", "L": "Left"}
    if mu.get("opp_sp_throws") in hands:
        context.append({"label": "Opposing starter throws", "value": hands[mu["opp_sp_throws"]], "group": "Matchup research"})
    for h in ("R", "L"):                                  # research beside the chance (weight 0), known hands only
        x = (mu.get("split") or {}).get(h) if isinstance(mu.get("split"), dict) else None
        if isinstance(x, dict) and _num(x.get("avg")) and isinstance(x.get("games"), int) and x["games"] > 0:
            context.append({"label": f"vs {h}HP", "value": f"{x['avg']:.2f} per game in {x['games']} starts",
                            "group": "Matchup research"})
    # /mw-1220
    pk = (r["event"]["id"], r["player"]["key"], r["market"]["stat"], r["market"]["period"])
    books = []
    for k in snap["props"].get(pk, []):
        item = snap["index"][k]["rec"]
        books.append({**item["offer"], "row_id": item["offer"]["offer_id"], "key": item["key"],
                      "line_type": item["market"]["line_type"], "scout_side": item["scout"]["side"],
                      "p_side": item["scout"]["p_side"], "grade": item["scout"]["grade"]})
    sc = r["scout"]
    fc = {"id": f["id"], "made_at": f["forecast_at"], "model_version": f["version"], "sample": f.get("sample") or 0,
          "side": sc["side"], "line": row["offer"]["line"], "projection": f.get("projection"), "grade": sc["grade"],
          **({k: sc[k] for k in ("projection", "projection_model", "projection_at", "rotation")}
             if sport == "cbb" and sc.get("rotation") else {}),
          **({k: sc[k] for k in ("projection", "projection_model", "projection_at", "workload_games")}
             if sc.get("workload_games") else {}),
          **({k: sc[k] for k in ("projection_model", "matchup") if k in sc} if f.get("shown_model") else {}),  # mw-1220
          # the card prints a chance exactly where the board shows one (a lettered row, or a model estimate on the model's side)
          **({"p_side": sc["p_side"]} if sc["p_side"] is not None else {})}
    doc = {"record": r, "forecast": fc, **options,
           "history": {"series": games, "tally": r["history"]["l10"], "avg": r["history"]["avg"], "scope": row["offer"]["scope"]},
           "context": {"rows": context}, "books": books, "market_books": {"same": [], "other": []}, "h2h": hh, "map_mix": maps,
           "market": {"available": False, "reason": "No verified price for this exact player market."}}
    return 200, doc


# ---------------------------------------------------------------------------------------------------------------- slips

def slip_team(rec):
    return (rec.get("player") or {}).get("team") or ""


VALIDATE_KEEP_S = 5                    # a board is read again every SNAP_TTL s: the same question within 5 s has the same answer


def _validate(srv, query):
    """The sports service's own word on one leg. gen-1: members who generate the same slips ask it once together (server.shared: one call,
    an answer that is not ok is not kept for the next one)."""
    import slip_quality

    def ask():
        doc, _ = remote.call(srv, "/api/sports/newsports/validate", query)
        ok = isinstance(doc, dict) and doc.get("ok") is True
        return (200, json.dumps(doc).encode()) if ok else (200, json.dumps(doc).encode(), 0.01)
    if not slip_quality.gen_all_on() or not hasattr(srv, "shared"):
        return remote.call(srv, "/api/sports/newsports/validate", query)[0]
    return json.loads(srv.shared(("ws_ns_validate",) + tuple(sorted(query.items())), ask, ttl=VALIDATE_KEEP_S)[1])


def check_leg(srv, leg, sport, now):
    """One new-sport leg: the local snapshot (structural), then the sports service's own re-validation against its current snapshot
    and the current policy. Any failed read refuses the leg."""
    from workspace_api import SIDE_WORD, _n, _pr, DISPLAY_MAX_GAP
    snap = snapshot(srv, sport)
    book, side = leg["book"], leg["side"]
    if snap is None:
        return {"ok": False, "problems": [_pr(1, "retry", "Grader could not check this line just now.", retry=True)], "current": None}
    x = snap["index"].get((book, leg["row_id"]))
    if x is None:
        return {"ok": False, "problems": [_pr(1, "gone", "This line is no longer on the board.")], "current": None}
    if book not in remote.PICKEM:
        return {"ok": False, "problems": [_pr(1, "gone", "Slips cover PrizePicks and Underdog.")], "current": None}
    r, row = x["rec"], x["row"]
    if r.get("price_ladder_only") or row.get("price_ladder_only"):
        return {"ok": False, "problems": [_pr(1, "withheld", "This alternate line is for research only.")], "current": None}
    o, sc, label = r["offer"], r["scout"], remote.LABEL.get(book, book)
    import grade_every
    seen = (grade_every.member_row(sport, r).get("scout") or {}).get("p_side")     # gen-1: the chance the board prints (CBB's is drawn to even)
    problems = []
    if (snap["feeds"].get(book) or {}).get("state") != "ok" or now.timestamp() - snap["at"] > 120:
        problems.append(_pr(1, "board_failed", f"Grader could not read the {LABEL[sport]} board just now.", retry=True))
    lock = remote._ts(r["event"].get("lock_utc"))
    if lock is None:
        problems.append(_pr(0, "start_unknown", "No start time on the feed for this line."))
    elif lock <= now:
        problems.append(_pr(0, "locked", "Match started."))
    moved = float(leg["line"]) != float(o["line"])
    if o["revision"] != leg.get("rev") or moved:
        problems.append(_pr(1, "moved", f"Line moved from {_n(leg['line'])} to {_n(o['line'])}." if moved else f"This offer changed on {label}.", swap=True))
    if not o[side]["offered"]:
        problems.append(_pr(1, "side", f"{SIDE_WORD[side]} is not offered on {label}."))
    if not r.get("slip_ok") or not sc.get("grade") or sc.get("side") not in ("over", "under"):
        problems.append(_pr(2, "no_forecast", "No graded forecast for this line, so it cannot be tracked."))
    elif side != sc["side"]:
        problems.append(_pr(2, "not_gradable", "Grader grades the other side of this line."))
    else:
        shown_p = leg.get("shown_p")
        near = shown_p is not None and any(_num(p) and abs(shown_p - p) <= DISPLAY_MAX_GAP for p in (sc["p_side"], seen))
        if leg.get("read_rev") != sc["read_rev"] or not near:
            import every_track
            import self_audit
            held = self_audit.held_record(sport, r)
            problems.append(_pr(2, "display_mismatch", every_track.HELD if held else
                                f"Grader's read changed: now {SIDE_WORD[side]} {(seen if _num(seen) else sc['p_side']) * 100:.1f}%.", **({} if held else {"swap": True})))
    if not problems:
        # the authority: the sports service re-checks this exact leg against ITS current snapshot and the current policy
        try:
            doc = _validate(srv, {"sport": sport, "id": leg["row_id"], "side": side, "rev": leg.get("rev") or "",
                                  "line": repr(float(leg["line"])), "variant": row["offer"]["variant"]})
        except Exception:
            doc = None
        if not isinstance(doc, dict) or doc.get("ok") is not True:
            codes = set((doc or {}).get("problems") or ["retry"])
            if "moved" in codes:
                problems.append(_pr(1, "moved", f"This offer changed on {label}.", swap=True))
            elif "side" in codes:
                problems.append(_pr(1, "side", f"{SIDE_WORD[side]} is not offered on {label}."))
            elif "variant" in codes:
                problems.append(_pr(1, "gone", "This line type is not on the board."))
            elif codes & {"started", "expired", "stale", "gone"}:
                problems.append(_pr(1, "gone", "This line is no longer on the board."))
            elif "withheld" in codes:
                problems.append(_pr(2, "no_forecast", "No graded forecast for this line, so it cannot be tracked."))
            else:
                problems.append(_pr(1, "retry", "Grader could not check this line just now.", retry=True))
    team = slip_team(r)
    return {"ok": not problems, "problems": problems,
            "current": {"row_id": o["offer_id"], "line": o["line"], "rev": o["revision"], "read_rev": sc.get("read_rev"),
                        "scout_side": sc.get("side"), "p_side": sc.get("p_side"), "forecast_id": (row.get("forecast") or {}).get("id"),
                        "forecast_at": sc.get("forecast_at"), "model_version": sc.get("model_version"),
                        "start_utc": r["event"].get("start_utc"), "lock_utc": r["event"].get("lock_utc")},
            "_x": x,
            "_ident": {"nick": r["player"]["key"], "prop": r["market"]["stat"], "scope": r["market"]["period"], "match_slug": r["event"]["id"],
                       "match_key": r["event"]["id"], "platform": book, "line": o["line"], "side": side},
            "_rule": {"sport": sport, "book": book, "team": f"{sport}:{team}" if team else "", "nick": r["player"]["name"], "side": side,
                      "event": f"{sport}|{r['event']['id']}"},
            "_ev": {"name": r["player"]["name"], "sport": sport, "match": r["event"]["id"], "line": o["line"],
                    "multiplier": o[side].get("payout"), "on_side": side == sc.get("side"), "p": sc.get("p_side"),
                    "tag": sc.get("model_version"), "prop": r["market"]["stat"], "scope": r["market"]["period"]}}


def payload(x, leg, e):
    r = x["rec"]
    sc, side = r["scout"], leg["side"]
    on = side == sc.get("side")
    grade = sc.get("grade") if on else None
    p = sc.get("p_side") if on else None
    return {"player": r["player"]["name"], "team": r["player"]["team"], "opponent": r["player"]["opponent"], "matchup": r["event"]["label"],
            "competition": r["event"]["competition_label"], "stat_label": r["market"]["stat_label"],
            "period_label": r["market"]["period_label"], "platform_label": r["offer"]["platform_label"], "scout_side": sc.get("side"),
            "on_side": on, "displayed_p": p, "grade": grade, "units": sc.get("units") if grade else None,
            "stake_reason": sc.get("stake_reason") if grade else None, "research": True, "hold": None,
            "projection": sc.get("projection"), "forecast_p": p, "forecast_at": sc.get("forecast_at"), "forecast_grade": grade,
            "forecast_units": sc.get("units") if grade else None, "l10": r["history"]["l10"], "feed_at": r["offer"]["seen_at"],
            "rules_version": e.get("rules_version"), "entry_type": e.get("entry_type"),
            # the exact join the member's leg was checked against (snapshot provenance, kept with the receipt)
            "join": {k: x["row"]["join"].get(k) for k in ("offer_revision", "forecast_receipt_id", "model_version", "artifact_sha256",
                                                          "protocol", "protocol_sha256", "quote_observed_at", "evaluated_at",
                                                          "expires_at")},
            "identity_sha256": x["row"]["identity"].get("proof_sha256")}


def receipt_fields(x, leg, sport, res, e):
    r, row = x["rec"], x["row"]
    o, side, fid = r["offer"], leg["side"], row["forecast"]["id"]
    return {"sport": sport, "row_id": o["offer_id"], "offer_rev": o["revision"], "side": side, "line": o["line"],
            "line_type": "standard", "pick_id": None, "forecast_id": fid, "match_slug": r["event"]["id"],
            "match_id": r["event"]["id"], "match_key": r["event"]["id"], "nick": r["player"]["key"], "prop": r["market"]["stat"],
            "scope": r["market"]["period"], "start_utc": r["event"].get("lock_utc") or r["event"].get("start_utc"),
            "model_version": r["scout"].get("model_version"), "payload": payload(x, leg, e),
            "settle_key": f"{sport}|{fid}|{side}|{o['line']}",
            "settle_ref": {"sport": sport, "forecast_id": fid, "platform": o["platform"], "offer_id": str(row["offer"]["offer_id"]),
                           "side": side, "line": o["line"]}}


def entry_link(x, side):
    return None


def entry_projection(x, side):
    o = x["offer"]
    if o.get("platform") != "prizepicks":
        return None
    return {"book": "prizepicks", "projection_id": str(o.get("offer_id")), "side": side, "line": o.get("line"),
            "odds_type": o.get("variant") or "standard"}


RESULT = {"win": "hit", "loss": "miss", "push": "push", "void": "void"}


def settle(srv, sport, rows, now=None):
    """Each due leg's result from the latest settlement receipt of its own forecast's offered side and line (sports service,
    append-only, read-through to the receipt archive). No receipt / pending = no answer: the leg stays pending. remote.Down raises."""
    if sport not in NEW_SPORTS:
        return {}
    now = now or datetime.now(timezone.utc)
    due = {}
    for w in rows:
        t, ref = remote._ts(w.get("start_utc")), w.get("ref") or {}
        if (t is not None and t <= now and ref.get("sport") == sport and _FID_RE.match(str(ref.get("forecast_id") or ""))
                and ref.get("side") in ("over", "under")):
            due.setdefault(ref["forecast_id"], []).append(w)
    out, ids = {}, list(due)
    for i in range(0, min(len(ids), SETTLE_IDS * SETTLE_CALLS), SETTLE_IDS):
        part = ids[i:i + SETTLE_IDS]
        doc, _ = remote.call(srv, "/api/sports/newsports/settle", {"sport": sport, "ids": ",".join(part)})
        if doc.get("sport") != sport:
            raise remote.Down("wrong sport")
        got = doc.get("results") or {}
        for fid in part:
            a = got.get(fid)
            if not isinstance(a, dict):
                continue
            for w in due[fid]:
                line, side = w["ref"].get("line"), w["ref"]["side"]
                if not _num(line) or a.get("line") != line:
                    continue                 # never settle a leg at a line its forecast did not hold
                s = (a.get("sides") or {}).get(side)
                if not isinstance(s, dict) or s.get("status") not in RESULT:
                    continue
                res = RESULT[s["status"]]
                actual = s.get("value") if _num(s.get("value")) else None
                if res != "void" and actual is None:
                    continue
                out[w["settle_key"]] = {"result": res, "actual": actual, "source": "grader-settlement",
                                        "settled_at": s.get("settled_at"), "final": True,
                                        "mark": remote._hash(res, actual, s.get("receipt_id"))}
    return out
