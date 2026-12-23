"""site_watch.py (sw-1, Dec 23 2026): the watch that needs no PC and no person.

One quiet thread inside cs2-scout looks every LOOK_S seconds at what both services already know about themselves
(server.ops_checks and the sports service's admin ops document), judges each thing by its one row in RULES, repairs the few
things that are safe to repair, and keeps what is wrong on disk so a restart never resets the clock.

How one row reads
  good     inside its first limit.
  look     past the first limit, or wrong in a way members do not see. Shown on /admin/watch, never sent to anyone.
  wrong    past the second limit: members see it. After wait_s the owner gets one message, and one when it is over.
  unknown  could not be read this time. Never counted as good, never starts or ends a problem.
  off      switched off, no games, or an app that refused us. Nothing is expected and nothing is tried.

Who tells the owner: GET /health/watch gives the fixed sentences of the problems that are due and how long each has lasted, and
nothing else. The GitHub job .github/workflows/site-watch.yml reads it, opens one issue per problem and closes it when it is
over (scripts/site_watch_outside.py). It also notices when this service, or this watch, stops answering. No key is needed.

Two things the owner is told about although every page may still work: the site restarted without a release (boot(), noted by the new
process as it starts, so a site that keeps restarting is told too), and memory above MEM_WRONG of the limit in more than half of the last
ten one-minute readings (it swings by hundreds of MB as the site cleans up, so ten high readings in a row hardly ever happen).

What it may repair (due_repairs): end a LoL or Dota worker that hangs, so its own supervisor starts a fresh one, and ask again for
a CS2 settling run that was missed. At most once an hour each and REPAIRS_PER_DAY a day, never right after a restart. It never
changes a grade, a price, a member's data, a switch, a plan or money, never restarts a service, and has no read of a feed or a
sportsbook of its own: the site's own checks look at the two CS2 boards through the boards' own readers, which keep their own
schedule and every pause a provider asked for, whoever looks. Two things need no repair from here: a dead sportsbook lease is taken
over by the next run (sports/books/store.take_lease), and every board keeps its last good copy when a read fails.

Off switches: SCOUT_SITE_WATCH=0 = no thread, no reads, no writes, no messages. SCOUT_SITE_WATCH_REPAIR=0 = it looks and tells, and
repairs nothing."""
import gzip
import json
import os
import signal
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

VERSION = "sw-1"
FLAG, REPAIR_FLAG = "SCOUT_SITE_WATCH", "SCOUT_SITE_WATCH_REPAIR"
M, H = 60, 3600

LOOK_S = 5 * M                  # one look this often
FIRST_S = 5 * M                 # after the warm start: the first reads of every feed have had time to finish
WAIT_S = 4 * M                  # past the second limit on two looks in a row before the owner is told
CLEAR_S = 9 * M                 # good on three looks in a row before a problem the owner knows about is over
AGAIN_S = 3 * H                 # the same problem back within this time ...
AGAIN_WAIT_S = 29 * M           # ... has to last this long before a second message
GRACE_S = 45 * M                # a stamp nobody has ever seen is not judged this soon after a restart
CHECKS_WAIT_S = 60              # the watch waits this long for the site's own checks, then collects them at the next look
CHECKS_REST = 10                # they are asked for again only after this many times their own run time ...
CHECKS_REST_MAX_S = 12 * M      # ... but at least this often
CHECKS_OLD_S = 20 * M           # an answer older than this no longer describes the site
HTTP_S = 25                     # one read of the sports service's ops document
BUSY_S = 5                      # no answer after this long = the service is busy: its other address leads to the same busy service
READ_MAX = 8 * 1024 * 1024

REPAIR_EVERY_S = H              # one repair of a kind at most this often
REPAIRS_PER_DAY = 6             # all kinds together
REPAIR_MIN_UP_S = 20 * M        # none this soon after a restart
REPAIR_HOLD_S = 14 * M          # the message waits this long for a repair to work
SILENT_S = 15 * M               # a worker that has not reported for this long hangs (it reports every minute)

RESTART_S = H                   # a restart without a release stays on the list until the site has run this long
MEM_LOOK, MEM_WRONG = 0.8, 0.85 # memory the processes hold / the limit (what the system can take back at once is not counted)
MEM_WINDOW_S = 10 * M           # judged by the middle one of the one-minute samples of this long: a clean-up in between hides nothing
MEM_SAMPLES = 8                 # fewer samples than this in the window = not known yet

KEEP_LOG = 60                   # entries kept in the record (the owner's page shows them)
LOG_MAX_BYTES = 1024 * 1024     # the longer log on disk is halved past this


def _on(name, env):
    return ((os.environ if env is None else env).get(name) or "1").strip().lower() not in ("0", "off", "false", "no")


def enabled(env=None):
    return _on(FLAG, env)


def repairs_on(env=None):
    return enabled(env) and _on(REPAIR_FLAG, env)


# ------------------------------------------------------------------------------------------------------------------ the rules

class Rule(NamedTuple):
    id: str
    group: str
    name: str                       # what is watched
    wrong: str = ""                 # the sentence the owner gets; "" = never sent
    look_s: float = None            # older than this = look
    wrong_s: float = None           # older than this = wrong
    wait_s: float = WAIT_S
    side: str = "site"              # "sports" = read from the sports service (unknown while it does not answer)
    once: bool = False              # something that happened, not something that goes on: told at once


SITE, BOARDS, BOOKS, GRADES, RESULTS, STORE, WATCH = ("The site", "Boards and lines", "Sportsbooks", "Grades", "Results", "Storage",
                                                      "The watch itself")
GROUPS = (SITE, BOARDS, BOOKS, GRADES, RESULTS, STORE, WATCH)
LEAGUES = {"nba": "NBA", "nfl": "NFL"}
PICKEM = {"prizepicks": "PrizePicks", "underdog": "Underdog"}
NEWER = "NHL, college, WNBA, MLB, Valorant and CoD"
SPORTSBOOKS = {"fanduel": "FanDuel", "betrivers": "BetRivers", "bovada": "Bovada", "unibet_au": "Unibet (AU)",
               "pointsbet_au": "PointsBet (AU)", "hardrockbet": "Hard Rock"}
OTHER_APPS = {"sleeper": "Sleeper", "splash": "Splash", "hotstreak": "HotStreak", "kalshi_props": "Kalshi player props",
              "dabble": "Dabble", "epick": "EPICK"}
_S = "sports"

RULES = (
    # ---- the site
    Rule("web_errors", SITE, "Pages and taps", "The site is answering with errors"),
    Rule("site_restarted", SITE, "Restarts without a release", "The site restarted without a release", wait_s=0, once=True),
    Rule("sports_down", SITE, "Sports service", "The sports service does not answer", wait_s=9 * M),
    Rule("sports_errors", SITE, "Sports pages", "The sports service is answering with errors", side=_S),
    Rule("sports_jobs", SITE, "Sports job runner", "The sports service stopped starting its jobs", side=_S),
    Rule("jobs_behind", SITE, "Sports background jobs", "The sports service is far behind on its work", wait_s=9 * M, side=_S),
    Rule("member_alerts", SITE, "Phone alerts to members", "Phone alerts to members have stopped", 30 * M, 2 * H),
    # ---- boards and the lines on them
    Rule("cs2_underdog", BOARDS, "CS2 lines from Underdog", "CS2 lines from Underdog are old", 10 * M, 30 * M),
    Rule("cs2_prizepicks", BOARDS, "CS2 lines from PrizePicks", "CS2 lines from PrizePicks are old", 10 * M, 30 * M),
    Rule("cs2_odds", BOARDS, "CS2 match-winner prices", "CS2 match-winner prices are old", H, 3 * H),
    Rule("lol_underdog", BOARDS, "LoL lines from Underdog", "LoL lines from Underdog are old", 15 * M, 30 * M),
    Rule("lol_prizepicks", BOARDS, "LoL lines from PrizePicks", "LoL lines from PrizePicks are old", 15 * M, 30 * M),
    Rule("dota_underdog", BOARDS, "Dota lines from Underdog", "Dota lines from Underdog are old", 30 * M, 60 * M),
    Rule("dota_prizepicks", BOARDS, "Dota lines from PrizePicks", "Dota lines from PrizePicks are old", 15 * M, 30 * M),
    *(Rule(f"{lg}_board", BOARDS, f"{n} board", f"The {n} board is old", 30 * M, 45 * M, side=_S) for lg, n in LEAGUES.items()),
    *(Rule(f"{lg}_{bk}", BOARDS, f"{n} lines from {b}", f"{n} lines from {b} are old", 45 * M, 75 * M, side=_S)
      for lg, n in LEAGUES.items() for bk, b in PICKEM.items()),
    Rule("soccer_lines", BOARDS, "Soccer lines", "Soccer lines are old", 15 * M, 45 * M, side=_S),
    Rule("tennis_lines", BOARDS, "Tennis lines", "Tennis lines are old", 20 * M, 45 * M, side=_S),
    *(Rule(f"newer_{bk}", BOARDS, f"{NEWER} lines from {b}", f"{NEWER} lines from {b} are old", 15 * M, 45 * M, side=_S)
      for bk, b in PICKEM.items()),
    Rule("newer_boards", BOARDS, f"{NEWER} boards", f"The {NEWER} boards are old", 30 * M, 60 * M, side=_S),
    Rule("slip_list", BOARDS, "Ready-made slip list", "The ready-made slip list is old", 30 * M, 60 * M, side=_S),
    Rule("potd", BOARDS, "Pick of the Day", "Pick of the Day is not being refreshed", H, 6 * H),
    *(Rule(f"app_{k}", BOARDS, f"{n} lines", f"{n} lines are old", 45 * M, 3 * H) for k, n in OTHER_APPS.items()),
    # ---- sportsbooks and exchanges (NBA and NFL)
    Rule("books_all", BOOKS, "All sportsbooks together", "No sportsbook price is being read", 20 * M, 45 * M, side=_S),
    *(Rule(f"book_{k}", BOOKS, f"{n} prices", f"{n} prices are old", H, 3 * H, side=_S) for k, n in SPORTSBOOKS.items()),
    *(Rule(f"kalshi_{lg}", BOOKS, f"Kalshi {n} prices", f"Kalshi {n} prices are old", 2 * H, 6 * H, side=_S) for lg, n in LEAGUES.items()),
    Rule("polymarket", BOOKS, "Polymarket prices", "", 2 * H, side=_S),
    Rule("books_lease", BOOKS, "Sportsbook reader's turn", "", side=_S),
    # ---- grades
    Rule("cs2_grades", GRADES, "CS2 grades (the oldest one shown)", "CS2 grades are old", 45 * M, 3 * H, 9 * M),
    Rule("cs2_projections", GRADES, "CS2 projections", "CS2 projections are not being refreshed", 2 * H, 6 * H),
    Rule("cs2_model", GRADES, "CS2 model jobs", ""),
    Rule("hltv_db", GRADES, "HLTV data", "The HLTV data cannot be read", wait_s=14 * M),
    Rule("hltv_pages", GRADES, "HLTV collector", ""),
    Rule("lol_grades", GRADES, "LoL grades", "LoL grades are not being refreshed", 45 * M, 2 * H),
    Rule("lol_worker", GRADES, "LoL worker", "", 10 * M),
    Rule("lol_model", GRADES, "LoL model jobs", ""),
    Rule("dota_grades", GRADES, "Dota grades", "Dota grades are not being refreshed", 40 * M, 90 * M),
    Rule("dota_worker", GRADES, "Dota worker", "", 10 * M),
    Rule("dota_model", GRADES, "Dota model jobs", ""),
    Rule("dota_pages", GRADES, "Dota collector", ""),
    *(Rule(f"{lg}_grades", GRADES, f"{n} grades", f"{n} grades are not being refreshed", 90 * M, 150 * M, side=_S)
      for lg, n in LEAGUES.items()),
    Rule("soccer_grades", GRADES, "Soccer grades", "Soccer grades are not being refreshed", 30 * M, 60 * M, side=_S),
    Rule("tennis_grades", GRADES, "Tennis grades", "Tennis grades are not being refreshed", 30 * M, 60 * M, side=_S),
    Rule("newer_grades", GRADES, f"{NEWER} forecasts", "", 2 * H, side=_S),
    Rule("daily_check", GRADES, "Daily grading check", "The daily grading check has not run for two days", 30 * H, 50 * H, side=_S),
    Rule("self_check", GRADES, "Extreme-chance check of every board", "", 9 * H),
    # ---- results
    Rule("cs2_results", RESULTS, "CS2 results", "CS2 results are not being settled", H, 3 * H),
    Rule("lol_results", RESULTS, "LoL results", "LoL results are not being settled", 45 * M, 2 * H),
    Rule("slip_results", RESULTS, "Tracked picks and slips", "Tracked picks and slips are not being settled", 30 * M, 2 * H),
    Rule("sports_results", RESULTS, "NBA and NFL results", "NBA and NFL results are not being settled", H, 2 * H, side=_S),
    Rule("sports_slips", RESULTS, "NBA and NFL picks and slips", "NBA and NFL picks and slips are not being settled", H, 2 * H, side=_S),
    Rule("results_page", RESULTS, "NBA and NFL results page", "The NBA and NFL results page is old", 2 * H, 6 * H, side=_S),
    Rule("old_picks", RESULTS, "CS2 picks still open long after their match", ""),
    # ---- storage
    Rule("site_storage", STORE, "Site disk", "The site will run out of room to save within days", wait_s=19 * M),
    Rule("site_memory", STORE, "Site memory", "The site is close to running out of memory", wait_s=0),     # ten minutes are in the reading
    Rule("sports_disk", STORE, "Sports disk", "The sports disk is nearly full", wait_s=19 * M, side=_S),
    Rule("sports_store", STORE, "Room for new sports lines", "The sports store is nearly full, so new lines will stop", wait_s=19 * M, side=_S),
    Rule("sports_runway", STORE, "Days until a sports store is full", "A sports store will be full within days", wait_s=19 * M, side=_S),
    Rule("history_stores", STORE, "Soccer and tennis stores", "A soccer or tennis store is full", wait_s=19 * M, side=_S),
    # ---- the watch itself
    Rule("site_checks", WATCH, "The site's own checks", "The watch cannot read the site's own checks", 20 * M, H),
    Rule("sports_checks", WATCH, "The sports service's own checks", "The watch cannot read the sports service's own checks", 20 * M, H),
    Rule("outside_look", WATCH, "The look from GitHub", "", 45 * M),        # it runs about every 10 minutes
)
BY_ID = {r.id: r for r in RULES}

# server.ops_checks stage of each row that is one stage's age
STAGE = {"cs2_underdog": "feed_underdog", "cs2_prizepicks": "feed_prizepicks", "lol_underdog": "lol_markets_underdog",
         "lol_prizepicks": "lol_markets_prizepicks", "dota_prizepicks": "dota_pp_direct", "dota_underdog": "dota_capture_underdog",
         "cs2_projections": "cs2_preload", "lol_worker": "lol_worker", "lol_grades": "lol_forecasts", "dota_worker": "dota_worker",
         "dota_grades": "dota_forecast_pass", "cs2_results": "cs2_settle", "lol_results": "lol_settle", "slip_results": "workspace_settle"}
# rows made of several smaller stages: one of them past its own first limit = look, with its name beside it
STAGES = {
    "cs2_model": {"cs2_learning": "learning", "cs2_letters": "letters", "cs2_identity": "match names", "cm2_tables": "kills tables",
                  "perf_input": "performance input"},
    "lol_model": {"lol_ingest": "match data", "lol_riot": "schedule", "lol_calibration": "calibration"},
    "dota_model": {"dota_history": "match data", "dota_capture_prizepicks": "PrizePicks lines"},
    "hltv_pages": {"hltv_collector_schedule": "schedule", "hltv_collector_state": "player roles", "hltv_collector_match_pages": "match pages",
                   "hltv_collector_mapstats": "map stats"},
    "dota_pages": {"dota_collector_series": "series", "dota_collector_state": "its own state"},
}
SITE_ROWS = (*STAGE, *STAGES, "cs2_odds", "cs2_grades", "hltv_db", "old_picks", "site_storage")
PARENTS = ("sports_down", "sports_jobs")         # while one of these is wrong, the other sports rows are its effect, not news


class Seen(NamedTuple):
    level: str                      # good / look / wrong / unknown / off
    age_s: float = None
    note: str = ""                  # shown on the owner's page only, never sent


UNKNOWN, SWITCHED_OFF, NO_GAMES = Seen("unknown"), Seen("off", None, "Switched off"), Seen("off", None, "No games listed")


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v else None


def _ts(v):
    """ISO text or epoch seconds -> epoch seconds, else None."""
    n = _num(v)
    if n is not None:
        return n if n > 0 else None
    try:
        t = datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp()


def _d(v):
    return v if isinstance(v, dict) else {}


def age_text(s):
    if s is None:
        return ""
    s = max(0, int(s))
    if s < 90:
        return f"{s} s"
    m = s // 60
    if m < 90:
        return f"{m} min"
    h, m = divmod(m, 60)
    if h < 48:
        return f"{h} h {m} min" if m and h < 10 else f"{h} h"
    return f"{h // 24} d {h % 24} h" if h % 24 else f"{h // 24} d"


def by_age(rid, age, note=""):
    r = BY_ID[rid]
    level = "wrong" if r.wrong_s is not None and age > r.wrong_s else "look" if r.look_s is not None and age > r.look_s else "good"
    return Seen(level, age, note)


# ------------------------------------------------------------------------------------------------- what cs2-scout says about itself

def read_checks(doc, mem, now, up_s):
    """{row id: Seen} from server.ops_checks(), judged as of the moment those checks ran. mem["site"] keeps each stage's last good
    time, so a stamp that a restart threw away is counted on from where it was, not from zero."""
    checks, at = _d(_d(doc).get("checks")), _ts(_d(doc).get("at"))
    if not checks or at is None or now - at > CHECKS_OLD_S:
        blind = up_s if at is None else now - at
        return {**dict.fromkeys(SITE_ROWS, UNKNOWN), "site_checks": UNKNOWN if at is None and up_s < GRACE_S else by_age("site_checks", blind)}
    out, kept = {"site_checks": by_age("site_checks", max(0.0, now - at))}, mem.setdefault("site", {})

    def age_of(stage, field="age_s"):
        a = _num(_d(checks.get(stage)).get(field))
        if a is not None:
            kept[stage] = at - max(0.0, a)
        t = _num(kept.get(stage))
        return None if t is None else max(0.0, at - t)

    for rid, stage in STAGE.items():
        c = checks.get(stage)
        if not isinstance(c, dict):
            out[rid] = UNKNOWN
        elif c.get("enabled") is False:
            kept.pop(stage, None)
            out[rid] = SWITCHED_OFF
        elif age_of(stage) is not None:
            out[rid] = by_age(rid, age_of(stage))
        elif c.get("idle"):
            out[rid] = Seen("good", None, "Nothing listed")
        elif up_s < GRACE_S or c.get("starting"):
            out[rid] = Seen("unknown", None, "No good read seen yet")
        else:                                           # a warning without an age (e.g. "no Underdog read in 15 minutes") is no more than that
            out[rid] = Seen("look" if c.get("state") == "warn" or not BY_ID[rid].wrong_s else "wrong", None, "No good read since the restart")

    for rid, stages in STAGES.items():
        late, known = [], 0
        for stage, words in stages.items():
            c = _d(checks.get(stage))
            if not c or c.get("enabled") is False or c.get("observable") is False:
                continue
            age, limit = age_of(stage), _num(c.get("warn_s"))
            if age is not None and limit is not None:
                known += 1
                if age > limit:
                    late.append(f"{words} {age_text(age)}")
            elif not (c.get("starting") or c.get("missing")):
                known += 1
                if c.get("state") in ("warn", "fail"):
                    late.append(words)
        out[rid] = UNKNOWN if not known else Seen("look", None, "Late: " + ", ".join(late)) if late else Seen("good")

    odds = {"Polymarket": age_of("odds_polymarket"), "Kalshi": age_of("odds_kalshi")}
    ages = [a for a in odds.values() if a is not None]
    out["cs2_odds"] = by_age("cs2_odds", min(ages)) if ages else UNKNOWN
    late = [n for n, a in {**odds, "Thunderpick": age_of("odds_thunderpick", "upstream_age_s")}.items() if a is not None and a > H]
    if late and out["cs2_odds"].level == "good":
        out["cs2_odds"] = Seen("look", min(ages), "Late: " + ", ".join(late))

    b = _d(checks.get("grading_backlog"))
    age, listed, graded = _num(b.get("oldest_grade_age_s")), _num(b.get("listed")), int(_num(b.get("graded")) or 0)
    if listed is None:
        out["cs2_grades"] = UNKNOWN
    elif not listed:
        out["cs2_grades"] = Seen("good", None, "No lines listed")
    elif age is None:
        out["cs2_grades"] = Seen("unknown" if up_s < GRACE_S else "look", None, "No line has a grade yet")
    else:
        out["cs2_grades"] = by_age("cs2_grades", age, f"{graded} of {int(listed)} lines graded")

    h = _d(checks.get("hltv_db"))
    days = _num(h.get("latest_match_day_age_d"))
    out["hltv_db"] = UNKNOWN if not h or "error" in h else Seen(
        {"fail": "wrong", "warn": "look"}.get(h.get("state"), "good"), None, "" if days is None else f"Newest match day: {int(days)} d ago")
    lag = _d(checks.get("settlement_lag"))
    n, old = _num(lag.get("open_after_8h")), _num(lag.get("unresolved")) or 0
    out["old_picks"] = UNKNOWN if n is None else Seen("look" if n > old and lag.get("state") != "ok" else "good", None,
                                                      f"{int(n)} open, {int(old)} of them for over two weeks" if n else "")
    s = _d(checks.get("storage_runway"))
    out["site_storage"] = Seen("off", None, "Not measured here") if not s else UNKNOWN if "error" in s else Seen(
        {"fail": "wrong", "warn": "look"}.get(s.get("state"), "good"))
    return out


def read_memory(doc, now, was_wrong=False):
    """doc: {"limit_mb", "samples": [(time, MB held)]}, the numbers /health and its history show. Wrong once it was wrong until it is
    back under the first limit, so a value that swings around the second one is one problem and not ten."""
    limit = _num(_d(doc).get("limit_mb"))
    got = sorted(mb for t, mb in _d(doc).get("samples") or () if _num(mb) is not None and _num(t) and now - MEM_WINDOW_S - 30 <= t <= now + M)
    if not limit or len(got) < MEM_SAMPLES:
        return UNKNOWN
    share = got[(len(got) - 1) // 2] / limit                # more than half of the ten minutes was at or above this
    return Seen("wrong" if share > (MEM_LOOK if was_wrong else MEM_WRONG) else "look" if share > MEM_LOOK else "good", None,
                f"{round(share * 100)}% of the limit over the last ten minutes, {round(got[-1] / limit * 100)}% at the highest")


def read_restarts(state, now):
    times = [t for t in state["restarts"] if now - t < 24 * H]
    note = f"{len(times)} in the last 24 hours, the last one {age_text(now - times[-1])} ago" if times else ""
    return Seen("wrong" if times and now - times[-1] < RESTART_S else "good", None, note)


def errors_seen(prev, cur, where=""):
    """Failed answers since the last look. prev / cur: {"since", "requests", "errors"}; a restart in between starts the count over."""
    if not cur:
        return UNKNOWN
    if not prev or prev.get("since") != cur["since"] or cur["requests"] < prev["requests"]:
        return Seen("unknown", None, "Counting since the last look")
    n, bad = cur["requests"] - prev["requests"], max(0, cur["errors"] - prev["errors"])
    level = "wrong" if bad >= 10 and bad >= 0.02 * n else "look" if bad >= 5 else "good"
    return Seen(level, None, f"{bad} of {n} answers failed since the last look" + (f", most on {where}" if where else "") if bad else "")


def read_apps(rows, mem, now, up_s):
    """The other pick'em apps (book_providers.health): age of the last good read. An app that has refused us for a day is off."""
    out, kept = {}, mem.setdefault("site", {})
    rows = {r.get("id"): r for r in rows or () if isinstance(r, dict)}
    for k in OTHER_APPS:
        rid, r = f"app_{k}", rows.get(k)
        if not r:
            out[rid] = UNKNOWN
            continue
        if not r.get("enabled"):
            kept.pop(rid, None)
            out[rid] = SWITCHED_OFF
            continue
        t = max([x for x in (_ts(r.get("last_ok")), _num(kept.get(rid))) if x is not None], default=None)
        if t is not None:
            kept[rid] = t
        waiting = r.get("state") in ("refused", "backoff", "blocked")
        if waiting and (t is None or now - t > 24 * H):
            out[rid] = Seen("off", None, "This app refuses our reads")
        elif t is None:
            out[rid] = Seen("unknown" if up_s < GRACE_S else "look", None, "No good read since the restart")
        else:
            out[rid] = by_age(rid, max(0.0, now - t), "Waiting, as the app asked" if waiting else "")
    return out


def read_site_jobs(jobs, mem, now, up_s):
    """Jobs of this service that its own checks do not cover. jobs: {row id: (switched on, last good run)}."""
    out, kept = {}, mem.setdefault("site", {})
    for rid in ("member_alerts", "potd"):
        on, t = _d(jobs).get(rid) or (None, None)
        if not on:
            kept.pop(rid, None)
            out[rid] = UNKNOWN if on is None else SWITCHED_OFF
            continue
        t = _ts(t) or _num(kept.get(rid))
        if t is not None:
            kept[rid] = t
        out[rid] = by_age(rid, max(0.0, now - t)) if t is not None else Seen("unknown" if up_s < GRACE_S else "look", None, "No finished run seen yet")
    return out


# --------------------------------------------------------------------------------------------- what the sports service says about itself

def _job_age(jobs, mem, name, now):
    """(age of the job's last good run, note), or (None, "") when it is off. The newest good run ever seen is kept in mem: the service
    forgets it at every restart. A job nobody has seen finish is counted from the first look at it."""
    j = _d(jobs.get(name))
    if not j.get("enabled"):
        return None, ""
    best = max([t for t in (_ts(j.get("last_ok_at")), _num(mem.setdefault("ok", {}).get(name))) if t is not None], default=None)
    if best is not None:
        mem["ok"][name] = best
        return max(0.0, now - best), ""
    return max(0.0, now - mem.setdefault("first", {}).setdefault(name, now)), "No finished run seen yet"


def read_sports_doc(doc, mem, now, up=False):
    """{row id: Seen} from the sports service's ops document. doc None = its report did not load; up = does it answer at all?
    mem: what earlier looks remember, changed in place."""
    if not isinstance(doc, dict) or not isinstance(doc.get("scheduler"), dict):
        return {**{r.id: UNKNOWN for r in RULES if r.side == _S},
                "sports_down": Seen("look", None, "It answers, but its own report does not load") if up else Seen("wrong"),
                "sports_checks": by_age("sports_checks", max(0.0, now - mem.setdefault("sports_read", now)))}
    jobs, feeds, builds = _d(doc["scheduler"].get("jobs")), _d(doc.get("feeds")), _d(doc.get("board_builds"))
    alive = doc.get("scheduler_alive")
    out = {"sports_down": Seen("good"), "sports_checks": by_age("sports_checks", 0.0),
           "sports_jobs": Seen("wrong" if alive is False else "good" if alive else "unknown")}

    def job(rid, *names):
        """The one that is furthest behind decides: each of the jobs does its own part."""
        got = [g for g in (_job_age(jobs, mem, n, now) for n in names) if g[0] is not None]
        out[rid] = by_age(rid, *max(got)) if got else SWITCHED_OFF

    def saved(rid, stamp, name=None):
        """A time the service saved on its disk (it survives a restart), or the job's last good run when that is newer."""
        if name and not _d(jobs.get(name)).get("enabled"):
            out[rid] = SWITCHED_OFF
            return
        t, ran = _ts(stamp), _job_age(jobs, mem, name, now) if name else (None, "")
        ages = ([max(0.0, now - t)] if t is not None else []) + ([ran[0]] if ran[0] is not None and not ran[1] else [])
        out[rid] = by_age(rid, min(ages)) if ages else by_age(rid, *ran) if ran[0] is not None else UNKNOWN

    late = []
    for name, j in sorted(jobs.items()):
        every = _num(_d(j).get("every_s"))
        age = _job_age(jobs, mem, name, now)[0] if every else None
        if age is not None and age > (max(4 * every, 2 * H) if every < 6 * H else 2 * every + 6 * H):
            late.append((age, name))
    late.sort(reverse=True)
    out["jobs_behind"] = Seen("wrong" if len(late) >= 5 else "look" if late else "good", None,
                              f"{len(late)} late: " + ", ".join(f"{n} {age_text(a)}" for a, n in late[:6]) if late else "")

    playing = {}                                        # are there games on this league's board? None = not known
    for lg in LEAGUES:
        b = _d(builds.get(lg))
        fresh, counts = _d(b.get("freshness")), _d(b.get("counts"))
        games, age = _num(counts.get("events")), _num(_d(fresh.get("snapshot")).get("age_s"))
        playing[lg] = None if games is None else games > 0
        rid = f"{lg}_board"
        if age is None:
            out[rid] = by_age(rid, max(0.0, now - mem.setdefault("first", {}).setdefault(rid, now)), "No finished board seen yet")
        else:
            mem.setdefault("first", {}).pop(rid, None)
            out[rid] = by_age(rid, age, "No games listed" if playing[lg] is False else "")
            if playing[lg] and _num(counts.get("offers")) == 0:
                out[rid] = Seen("wrong", age, "Games are listed, but the board has no lines")
        for bk in PICKEM:
            a = _num(_d(_d(fresh.get("source")).get(bk)).get("age_s"))
            out[f"{lg}_{bk}"] = NO_GAMES if playing[lg] is False else UNKNOWN if age is None else Seen("off", None, "No lines listed") if a is None \
                else Seen("unknown", None, "The board itself is old") if out[rid].level != "good" else by_age(f"{lg}_{bk}", a)
        saved(f"{lg}_grades", _d(_d(doc.get("forward_leagues")).get(lg)).get("ok_at"))

    for sport in ("soccer", "tennis"):
        job(f"{sport}_lines", f"{sport}-quotes")
        row = _d(_d(doc.get("expansion_learning")).get(sport))
        a = _num(row.get("forecasts_age_s"))
        out[f"{sport}_grades"] = SWITCHED_OFF if row and not row.get("enabled") else UNKNOWN if a is None else by_age(f"{sport}_grades", a)

    capture = [r for r in doc.get("new_sports_capture") or () if isinstance(r, dict)]
    for bk in PICKEM:
        ages = {str(r.get("sport"))[:12]: _num(r.get("age_s")) for r in capture if r.get("platform") == bk and _num(r.get("age_s")) is not None}
        s = by_age(f"newer_{bk}", min(ages.values())) if ages else UNKNOWN
        behind = sorted(k for k, a in ages.items() if a > 45 * M)
        out[f"newer_{bk}"] = Seen("look", s.age_s, "Late for " + ", ".join(behind)) if behind and s.level == "good" else s
    job("newer_boards", "new-sports-member")
    job("newer_grades", "new-sports-shadow")
    a = _num(_d(_d(_d(doc.get("prebuilt")).get("snapshots")).get("slips_pool")).get("age_s"))
    out["slip_list"] = UNKNOWN if a is None else by_age("slip_list", a)
    saved("daily_check", _d(doc.get("grades_daily")).get("last_run_at"))
    saved("sports_results", _d(doc.get("settle_stages")).get("at"), "settle")
    job("sports_slips", "picks-settle", "slips-settle")
    saved("results_page", _d(_d(doc.get("results_stages")).get("last_ok")).get("started_at"), "results-public")
    _books(out, doc, jobs, feeds, [lg for lg in LEAGUES if playing[lg] is not False], now)
    _stores(out, doc, feeds)
    mem["sports_read"] = now
    return out


def _books(out, doc, jobs, feeds, leagues, now):
    worker, newest = _d(feeds.get("books_worker")), []
    quiet = SWITCHED_OFF if not _d(jobs.get("books")).get("enabled") else None if leagues else NO_GAMES
    for k in SPORTSBOOKS:
        rid, p = f"book_{k}", _d(_d(worker.get("providers")).get(k))
        got = {lg: max(0.0, now - t) for lg, t in ((lg, _ts(_d(p.get("last_ok_by_league")).get(lg))) for lg in leagues) if t is not None}
        if got:
            newest.append(min(got.values()))
        if quiet or not p:
            out[rid] = quiet or UNKNOWN
        elif p.get("blocked"):
            out[rid] = Seen("off", None, "This book refuses our reads")
        elif not got or min(got.values()) > 7 * 24 * H:
            out[rid] = Seen("off", None, "Not read")
        else:
            lg, age = max(got.items(), key=lambda x: x[1])
            hold = _ts(p.get("cooldown_until"))
            out[rid] = by_age(rid, age, "Waiting, as the book asked" if hold and hold > now else f"Oldest: {LEAGUES[lg]}" if age > H else "")
    out["books_all"] = quiet or (by_age("books_all", min(newest)) if newest else UNKNOWN)
    kalshi = _d(_d(_d(doc.get("kalshi_pacing")).get("props")).get("sports"))
    for lg in LEAGUES:
        t = _ts(_d(kalshi.get(lg)).get("last_series_ok"))
        out[f"kalshi_{lg}"] = SWITCHED_OFF if not _d(jobs.get("ingest-kalshi")).get("enabled") else NO_GAMES if lg not in leagues \
            else UNKNOWN if t is None else by_age(f"kalshi_{lg}", max(0.0, now - t))
    a = _num(_d(_d(feeds.get("platforms")).get("polymarket")).get("age_min"))
    out["polymarket"] = UNKNOWN if a is None else by_age("polymarket", a * 60)
    left = _num(_d(worker.get("lease")).get("expires_in_s"))
    out["books_lease"] = UNKNOWN if not worker or worker.get("error") else Seen(
        "look", None, "Held by a run that ended, and no run has taken over") if left is not None and left < -15 * M else Seen("good")


def _stores(out, doc, feeds):
    def share(rid, part, look_at, wrong_at, words):
        out[rid] = UNKNOWN if part is None else Seen("wrong" if part >= wrong_at else "look" if part >= look_at else "good", None,
                                                     f"{round(part * 100)}% {words}")
    pct = _num(_d(feeds.get("disk")).get("used_pct"))
    share("sports_disk", None if pct is None else pct / 100, 0.8, 0.9, "used")
    used = sum(v for v in map(_num, _d(feeds.get("data_mb")).values()) if v is not None)
    cap = _num(_d(feeds.get("store_cap")).get("cap_mb"))
    share("sports_store", used / cap if used and cap else None, 0.8, 0.95, "of the room used")
    stores = _d(_d(doc.get("storage_runway")).get("stores"))
    bad = {k: _d(v) for k, v in sorted(stores.items()) if _d(v).get("state") in ("page", "warn")}
    out["sports_runway"] = UNKNOWN if not stores else Seen(
        "wrong" if any(v["state"] == "page" for v in bad.values()) else "look" if bad else "good", None,
        ", ".join(f"{k} ({v.get('days_left')} days)" for k, v in list(bad.items())[:4]))
    kept, parts, full = _d(doc.get("expansion_storage")), {}, False
    for sport in ("soccer", "tennis"):
        st = _d(kept.get(sport))
        full = full or st.get("state") == "full"
        if st.get("state") in ("full", "backfill_paused", "warn"):
            parts[f"{sport} history"] = 0.8
        for name, side in _d(st.get("side_stores")).items():       # judged by its real stop, not by its tidy-up size
            live, hard = _num(_d(side).get("live_mb")), _num(_d(side).get("hard_mb"))
            full = full or bool(_d(side).get("full"))
            parts[f"{sport} {str(name)[:20]}"] = live / hard if live and hard else 1.0 if _d(side).get("full") else 0.0
    worst = max(parts.values(), default=0.0)
    out["history_stores"] = UNKNOWN if not kept else Seen(
        "wrong" if full or worst >= 0.95 else "look" if worst >= 0.8 else "good", None, ", ".join(k for k, p in parts.items() if p >= 0.8))


# ------------------------------------------------------------------------------------------------------------- one look, judged (pure)

def _part(read, doc, *rest):
    """One report judged. A report of a shape nobody expected counts as not read, and the rest of the look goes on."""
    try:
        return read(doc, *rest)
    except Exception:                                   # noqa: BLE001
        traceback.print_exc()
        return read(None, *rest)


def judge(facts, state, now):
    """{row id: Seen} for every row of RULES. facts: what gather() read. Pure apart from state["mem"]."""
    up_s, mem, prev, cur = facts.get("up_s") or 0.0, state["mem"], state["counts"], _d(facts.get("counts"))
    seen = {**_part(read_checks, facts.get("checks"), mem, now, up_s), **_part(read_apps, facts.get("apps"), mem, now, up_s),
            **_part(read_site_jobs, facts.get("jobs"), mem, now, up_s)}
    if facts.get("sports"):
        seen.update(_part(read_sports_doc, facts.get("ops"), mem, now, facts.get("sports_up")))
        seen["sports_errors"] = errors_seen(prev.get("sports"), cur.get("sports"))
    else:
        seen.update({r.id: Seen("off", None, "No sports service here") for r in RULES if r.side == _S or r.id in ("sports_down", "sports_checks")})
    seen["web_errors"] = errors_seen(prev.get("site"), cur.get("site"), facts.get("failing") or "")
    a = facts.get("audit_at")                           # None = switched off, 0 = no run known yet
    seen["self_check"] = by_age("self_check", max(0.0, now - a)) if a else SWITCHED_OFF if a is None else UNKNOWN
    o = _num(state.get("outside_at"))
    seen["outside_look"] = by_age("outside_look", max(0.0, now - o)) if o else Seen("unknown" if up_s < GRACE_S else "look", None, "Not seen yet")
    seen["site_memory"] = _part(read_memory, facts.get("memory"), now, "site_memory" in state["open"])
    seen["site_restarted"] = read_restarts(state, now)
    return {r.id: seen.get(r.id, UNKNOWN) for r in RULES}


# --------------------------------------------------------------------------------------------------------- what is wrong, and since when

def fresh_state():
    return {"version": VERSION, "looked_at": None, "looks": 0, "open": {}, "over": {}, "mem": {}, "counts": {}, "repairs": {}, "log": [],
            "outside_at": None, "seen": {}, "boot": {}, "restarts": []}


def _effect(rid, rows):
    """Is this row only the effect of a bigger problem that is there as well? Then the bigger one is told, once."""
    if rid in PARENTS:
        return False
    return ((BY_ID[rid].side == _S or rid == "sports_checks") and any(x in rows for x in PARENTS)) or (rid.startswith("book_") and "books_all" in rows)


def update(state, seen, now, repairs=False):
    """One look folded into the record. -> [(kind, row id)] with kind "wrong" (the owner is told) or "over"."""
    events, rows = [], state["open"]
    for rid, s in seen.items():
        r, p = BY_ID[rid], rows.get(rid)
        if s.level == "unknown":
            continue                                    # not read: a problem neither starts nor ends
        if s.level == "wrong":
            if p is None:
                past = s.age_s - r.wrong_s if s.age_s is not None and r.wrong_s is not None else 0
                p = rows[rid] = {"first": now, "since": now - max(0, past), "told": None}
            p["good"] = None
        elif p is not None:
            p["good"] = p.get("good") or now
            if p["told"] is None:
                del rows[rid]                           # nobody was told: nothing to take back
            elif now - p["good"] >= CLEAR_S:
                del rows[rid]
                state["over"][rid] = now
                events.append(("over", rid))
    held = {rid for k, r in state["repairs"].items() if repairs and k in HELPS and now - max(r["times"], default=0) < REPAIR_HOLD_S for rid in HELPS[k]}
    for rid, p in rows.items():
        r = BY_ID[rid]
        if p["told"] is not None or not r.wrong or rid in held or _effect(rid, rows) or seen.get(rid, UNKNOWN).level != "wrong":
            continue                                    # told only on a look that read it as wrong once more, never on time alone
        if now - p["first"] >= (max(r.wait_s, AGAIN_WAIT_S) if now - state["over"].get(rid, 0) < AGAIN_S else r.wait_s):
            p["told"] = now
            events.append(("wrong", rid))
    state["over"] = {k: t for k, t in state["over"].items() if now - t < 24 * H}
    return events


# ------------------------------------------------------------------------------------------------------------------------ repairs

WORKERS = {"lol_worker": "lol_grades", "dota_worker": "dota_grades"}
HELPS = {"lol_worker": ("lol_grades", "lol_underdog", "lol_prizepicks", "lol_results"), "dota_worker": ("dota_grades",),
         "cs2_results": ("cs2_results",)}                # rows that a repair may bring back: their message waits for it
WHY = {"silent": "had not reported for 15 minutes", "idle": "was running, but its grades were not being refreshed"}


def due_repairs(seen, state, now, up_s, running):
    """[(row id, why)] this look asks for. running: {row id: seconds that worker has been up, None = not running}.
    Every one needs the same trouble on this look and on the one before, and still getting older."""
    done = [t for r in state["repairs"].values() for t in r["times"] if now - t < 24 * H]
    if up_s < REPAIR_MIN_UP_S or len(done) >= REPAIRS_PER_DAY:
        return []

    def twice(rid, limit):
        s, before = seen[rid], _num((state["seen"].get(rid) or (None, None))[1])
        return s.age_s is not None and before is not None and before > limit and s.age_s - before >= M

    out = []
    for rid, grades in WORKERS.items():
        up = running.get(rid)
        if up is None:
            continue                                    # not running: its supervisor is already on it
        if up >= H and twice(rid, SILENT_S):            # younger than an hour = left alone: ending it would double its supervisor's pause
            out.append((rid, "silent"))
        elif up >= 2 * H and twice(grades, BY_ID[grades].wrong_s):
            out.append((rid, "idle"))
    if twice("cs2_results", BY_ID["cs2_results"].look_s):
        out.append(("cs2_results", "missed"))
    return [x for x in out if now - max(_d(state["repairs"].get(x[0])).get("times") or [0]) >= REPAIR_EVERY_S][:REPAIRS_PER_DAY - len(done)]


def _proc_stat(pid, root="/proc"):
    """(parent pid, start time) of a process on Linux, else None."""
    try:
        f = (Path(root) / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()
        return int(f[1]), f[19]
    except (OSError, ValueError, IndexError):
        return None


def _children_of(pid, root="/proc"):
    try:
        got = [(int(p.name), _proc_stat(p.name, root)) for p in Path(root).iterdir() if p.name.isdigit()]
    except OSError:
        return []
    return [(p, s[1]) for p, s in got if s and s[0] == pid]


def end_worker(proc, wait=10.0):
    """End one worker process and the job it had started, which would otherwise keep the lock the next one needs. -> was it running?"""
    if proc is None or proc.poll() is not None:
        return False
    kids = _children_of(proc.pid)
    proc.terminate()
    try:
        proc.wait(wait)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(wait)
    for pid, started in kids:
        if (_proc_stat(pid) or (0, None))[1] == started:        # the same process, not a new one that got its number
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
    return True


def _worker(srv, rid):
    """(supervisor table, the worker's own report file). The Dota module is never imported here: not loaded = not supervised here."""
    if rid == "lol_worker":
        return getattr(srv, "LOL_SUP", None) or {}, Path(getattr(srv, "LOL_CENTER", "")) / "status.json"
    dota = sys.modules.get("dota_forecast_worker")
    return (dota.SUP, dota.cap.journal_dir() / "status.json") if dota else ({}, Path("status.json"))


def _running(srv, now):
    out = {}
    for rid in WORKERS:
        sup = _worker(srv, rid)[0]
        p, t = sup.get("proc"), _ts(sup.get("started_at"))
        out[rid] = now - t if p is not None and t is not None and p.poll() is None else None
    return out


def repair(srv, rid, why):
    """Do one repair. -> the line for the log, if it does not write its own. May raise: the caller writes that down too."""
    name = BY_ID[rid].name
    if rid in WORKERS:
        sup, report = _worker(srv, rid)
        if why == "silent" and report.exists() and time.time() - report.stat().st_mtime < SILENT_S:
            return f"{name}: reported again just before the repair, so nothing was done"
        if why == "idle" and _d(_d(_quiet(lambda: json.loads(report.read_text(encoding="utf-8")))).get("room")).get("since"):
            return f"{name}: waits until the server has memory free (lol/center/worker.room), so nothing was done"      # a fresh one would need more
        ended = end_worker(sup.get("proc"))
        return f"{name} {WHY[why]}: " + ("ended, and a fresh one starts by itself" if ended else "it was no longer running")
    if rid == "cs2_results":
        threading.Thread(target=_settle_once, args=(srv,), daemon=True, name="site-watch-settle").start()
        return None                                     # it writes its own lines: what it does and what came of it
    raise KeyError(rid)


def _settle_once(srv):
    note("repair", "cs2_results", "A CS2 settling run was missed: asking for one")
    try:
        n = srv.settle_pass()                           # behind the loop's own lock: None = a run is going already
        note("repair", "cs2_results", "A CS2 settling run was going already" if n is None else f"The CS2 settling run finished: {n} picks settled")
    except Exception as e:                              # noqa: BLE001
        note("repair", "cs2_results", f"The CS2 settling run failed ({type(e).__name__})")


# ------------------------------------------------------------------------------------------------------------------- record and log

_LOCK = threading.RLock()                               # the record; never held while a file is written or a service is read
_MEM = {}


def reset():
    """Forget everything held in memory (tests)."""
    with _LOCK:
        _MEM.clear()
        _MEM.update(state=None, public=None, thread=None, error=None, checks=None, checks_next=0.0, checks_took=None, outside_at=None, sides={})


reset()


def _dir():
    if os.environ.get("CS2_DATA_DIR"):
        return Path(os.environ["CS2_DATA_DIR"])
    import workspace_api
    return workspace_api.data_dir()


def path():
    return _dir() / "site_watch.json"


def log_path():
    return _dir() / "site_watch_log.jsonl"


def _iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if t else None


def _loaded(doc):
    """The record as saved, or as much of it as makes sense."""
    st = fresh_state()
    for k, v in _d(doc).items():
        if k in st and (st[k] is None or isinstance(v, type(st[k]))):
            st[k] = v
    st["looked_at"], st["outside_at"] = _num(st["looked_at"]), _num(st["outside_at"])
    st["open"] = {k: {"told": None, **p} for k, p in st["open"].items() if k in BY_ID and isinstance(p, dict) and _num(p.get("first")) and _num(p.get("since"))}
    st["over"] = {k: t for k, t in st["over"].items() if _num(t)}
    st["repairs"] = {k: {"times": [t for t in _d(r).get("times") or [] if _num(t)]} for k, r in st["repairs"].items()}
    st["log"] = [e for e in st["log"] if isinstance(e, dict)][-KEEP_LOG:]
    st["restarts"] = sorted(t for t in st["restarts"] if _num(t))
    return st


def state():
    """The record, read from disk once: what was wrong before a restart is still wrong after it."""
    with _LOCK:
        if _MEM["state"] is None:
            try:
                doc = json.loads(path().read_text(encoding="utf-8"))
            except Exception:                           # noqa: BLE001 - no file yet, or unreadable: start empty
                doc = None
            _MEM["state"] = _loaded(doc)
            _publish()
        return _MEM["state"]


def save():
    with _LOCK:
        raw = json.dumps(state(), separators=(",", ":"), default=str)
    p = path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(raw, encoding="utf-8")
        os.replace(tmp, p)
        return True
    except OSError:                                     # a full disk: it goes on from memory
        return False


def note(kind, rid, text, now=None):
    """One line in the small log: the record keeps the last KEEP_LOG, the file on disk keeps more."""
    t = time.time() if now is None else now
    e = {"t": round(t), "at": _iso(t), "kind": kind, "id": rid, "text": str(text)[:300]}
    with _LOCK:
        st = state()
        st["log"] = (st["log"] + [e])[-KEEP_LOG:]
    p = log_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists() and p.stat().st_size > LOG_MAX_BYTES:
            lines = p.read_text(encoding="utf-8").splitlines()
            p.write_text("\n".join(lines[len(lines) // 2:]) + "\n", encoding="utf-8")
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(e, separators=(",", ":")) + "\n")
    except OSError:
        pass


# ------------------------------------------------------------------------------------------------------------------- what others may read

def _publish():
    st = _MEM["state"]
    _MEM["public"] = (st["looked_at"], tuple((r.id, r.wrong, st["open"][r.id]["since"]) for r in RULES if _d(st["open"].get(r.id)).get("told")),
                      tuple(r.id for r in RULES if r.id in st["open"] and r.wrong and not st["open"][r.id].get("told")))


def public(up_s=None, now=None):
    """GET /health/watch: safe for anyone. Fixed sentences from RULES, how long, and when the last look was. No notes, no numbers from
    inside, no addresses, no error text. Answered from memory: it never waits for a look or for the disk.
    wrong = due to be told; watching = seen, not told yet (a problem that is watched is not over)."""
    if not enabled():
        return {"on": False}
    if _MEM["public"] is None:
        state()
    looked, wrong, watching = _MEM["public"]
    now = time.time() if now is None else now
    return {"on": True, "repairs": repairs_on(), "looked_at": _iso(looked), "look_age_s": None if looked is None else max(0, round(now - looked)),
            "up_s": None if up_s is None else max(0, round(up_s)), "state": "wrong" if wrong else "ok",
            "wrong": [{"id": i, "text": t, "for_s": max(0, round(now - since))} for i, t, since in wrong], "watching": list(watching)}


def note_outside(now=None):
    """The GitHub look has just read public(); written into the record at the next look."""
    _MEM["outside_at"] = time.time() if now is None else now


def status(up_s=None, now=None):
    """The owner's record (/admin/watch, admin only)."""
    if not enabled():
        return {"on": False}
    now = time.time() if now is None else now
    with _LOCK:
        st = json.loads(json.dumps(state(), default=str))
    t = _MEM["thread"]
    rows = []
    for r in RULES:
        level, age, words = (st["seen"].get(r.id) or ["unknown", None, ""])[:3]
        rows.append({"id": r.id, "group": r.group, "name": r.name, "level": level, "age_s": age, "note": words, "look_s": r.look_s,
                     "wrong_s": r.wrong_s, "sent": bool(r.wrong)})
    return {**public(up_s, now), "version": VERSION, "every_s": LOOK_S, "looks": st["looks"], "running": bool(t and t.is_alive()),
            "last_error": _MEM["error"], "checks_took_s": _MEM["checks_took"], "outside_look_at": _iso(_MEM["outside_at"] or st["outside_at"]),
            "open": {k: {**p, "text": BY_ID[k].wrong or BY_ID[k].name} for k, p in st["open"].items()}, "log": st["log"][::-1], "rows": rows}


# ------------------------------------------------------------------------------------------------------------------------- one look

class _Side:
    """One slow read on its own thread. The watch waits at most `wait` seconds; an answer that comes later is collected at the next
    look, and a second read never starts beside one that is still running."""

    def __init__(self, name):
        self.name, self.thread, self.box = name, None, None

    def read(self, fn, wait):
        if self.thread is None:
            box = self.box = {}

            def run():
                t0 = time.monotonic()
                try:
                    box["value"] = fn()
                except Exception as e:                  # noqa: BLE001
                    box["error"] = type(e).__name__
                box["took"] = time.monotonic() - t0
            self.thread = threading.Thread(target=run, daemon=True, name="site-watch-" + self.name)
            self.thread.start()
        self.thread.join(wait)
        if self.thread.is_alive():
            return {}
        self.thread, box, self.box = None, self.box, None              # the report is not kept until the next look
        return box


def _side(name):
    return _MEM["sides"].setdefault(name, _Side(name))


def _read_checks_doc(srv, now):
    """server.ops_checks(), asked for again only after CHECKS_REST times its own run time: the watch is never the busy one."""
    if now >= _MEM["checks_next"]:
        box = _side("checks").read(srv.ops_checks, CHECKS_WAIT_S)
        if "value" in box:
            _MEM.update(checks=box["value"], checks_took=round(box["took"], 1), checks_next=now + min(CHECKS_REST * box["took"], CHECKS_REST_MAX_S))
    return _MEM["checks"]


def _http_json(url, token=None, timeout=HTTP_S):
    class Stay(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):            # the key never follows a redirect
            return None
    head = {"Accept-Encoding": "gzip", **({"Authorization": "Bearer " + token} if token else {})}
    with urllib.request.build_opener(Stay()).open(urllib.request.Request(url, headers=head), timeout=timeout) as r:
        raw = r.read(READ_MAX + 1)
        if len(raw) > READ_MAX:
            raise ValueError("too large")
        return json.loads(gzip.decompress(raw) if r.headers.get("Content-Encoding") == "gzip" else raw)


def read_sports(srv, get=_http_json):
    """(ops document or None, does the service answer at all?). Over the private network when there is one (no bandwidth cost), else
    its public address. Its own tries: the members' read path and its pauses are never touched. A busy service is asked for the
    document once a look, never twice."""
    import workspace_sports
    pub = (os.environ.get("SPORTS_API_BASE") or "").rstrip("/")
    bases = [b for b in (workspace_sports.internal_base(), pub if pub.startswith("https://") else "") if b]
    token = workspace_sports.admin_token(srv)
    for base in bases if token else ():
        t0 = time.monotonic()
        try:
            return get(base + "/api/sports/admin/ops", token), True
        except urllib.error.HTTPError:                  # it answered, only not with the report: the other address is the same service
            break
        except Exception:                               # noqa: BLE001 - the other address, else the short question below
            if time.monotonic() - t0 > BUSY_S:
                break
    for base in bases:
        try:
            get(base + "/api/sports/health", None, 10)
            return None, bool(token)                    # without a key no member reaches it either
        except Exception:                               # noqa: BLE001
            continue
    return None, False


def _counts(stats, ops, now):
    """Answers and failed answers so far, per service, with the start of the count (a restart starts it over)."""
    out = {}
    if _num(_d(stats).get("since")):
        out["site"] = {"since": round(stats["since"]), "requests": int(stats.get("requests") or 0), "errors": int(stats.get("errors_5xx") or 0)}
    s = _d(_d(ops).get("service"))
    if _num(s.get("uptime_s")) is not None:
        out["sports"] = {"since": now - s["uptime_s"], "requests": int(s.get("requests") or 0),
                         "errors": int(s.get("errors_5xx") or 0) + int(s.get("rejected_busy") or 0)}
    return out


def _same_start(prev, cur):
    """The sports service tells its age, not its start: less than two minutes apart is the same start."""
    p, c = _d(prev).get("sports"), _d(cur).get("sports")
    if p and c and abs(p["since"] - c["since"]) < 2 * M:
        c["since"] = p["since"]
    return cur


def _quiet(fn, default=None):
    try:
        return fn()
    except Exception:                                   # noqa: BLE001 - one thing that cannot be read never stops the look
        return default


def _audit_at():
    import self_audit
    return (_ts(self_audit.status().get("last_run_at")) or 0) if self_audit.enabled() else None


def _site_jobs():
    """{row id: (switched on, last good run)} from modules this process has loaded; never imports one."""
    alerts, potd = sys.modules.get("workspace_alerts"), sys.modules.get("potd")
    return {"member_alerts": (bool(alerts.configured()), alerts._STATUS.get("checked_at")) if alerts else None,
            "potd": (bool(potd.enabled()), potd.STATUS.get("last_at")) if potd else None}


def _memory():
    """The newest one-minute samples of membudget (the ones /admin/memprof.json shows) and the container's limit."""
    import membudget
    last = [membudget.HISTORY[-k] for k in range(min(12, len(membudget.HISTORY)), 0, -1)]
    return {"limit_mb": membudget.process_memory().get("container_limit_mb"), "samples": [(_ts(s.get("t")), s.get("anon")) for s in last]}


def _failing(srv, since):
    """The path most of the recent failed answers were on (shown to the owner only)."""
    got = Counter(e.get("path") for e in list(getattr(srv, "RECENT_5XX", ())) if (_ts(e.get("at")) or 0) >= since)
    return str(got.most_common(1)[0][0])[:60] if got else ""


def gather(srv, now):
    """Read everything one look needs. Never raises, no read of a feed or a book of its own, waits at most about two minutes."""
    stats = getattr(srv, "STATS", None) or {}
    before = _MEM["checks"]
    checks = _read_checks_doc(srv, now)
    sports = bool((os.environ.get("SPORTS_API_BASE") or "").strip())           # a dev checkout has no sports service to watch
    ops, up = _side("sports").read(lambda: read_sports(srv), 3 * HTTP_S).get("value", (None, False)) if sports else (None, None)

    def apps():
        import book_providers
        return book_providers.health(now)
    return {"up_s": max(0.0, now - (_num(stats.get("since")) or now)), "checks": checks, "checks_new": checks is not before, "sports": sports, "ops": ops,
            "sports_up": up, "apps": _quiet(apps), "jobs": _quiet(_site_jobs, {}), "counts": _counts(stats, ops, now),
            "failing": _quiet(lambda: _failing(srv, now - LOOK_S), ""), "audit_at": _quiet(_audit_at, 0), "memory": _quiet(_memory)}


def boot(srv, now=None):
    """Once per process, as it starts: a new process with the release number of the one before it is a restart without a release.
    Told from here and not from a look, because a site that keeps restarting never gets as far as its first look."""
    since, commit = _num(_d(getattr(srv, "STATS", None)).get("since")), (os.environ.get("RENDER_GIT_COMMIT") or "").strip()
    if not enabled() or since is None or not commit:
        return False
    now, due = time.time() if now is None else now, False
    with _LOCK:
        st = state()
        before, st["boot"] = st["boot"], {"since": since, "commit": commit}
        again = before.get("commit") == commit and before.get("since") != since
        if again:
            st["restarts"] = [t for t in st["restarts"] if since - t < 24 * H] + [since]
            seen = read_restarts(st, now)
            due = ("wrong", "site_restarted") in update(st, {"site_restarted": seen}, now)
            memory = (st["seen"].get("site_memory") or [None, None, ""])[2]
            st["seen"]["site_restarted"] = list(seen)
            _publish()
    if again:
        text = BY_ID["site_restarted"].wrong
        note("restart", "site_restarted", text + (f". Memory at the last look before it: {memory}" if memory else ""), now)
        if due:
            note("wrong", "site_restarted", text + ". A message is due.", now)
    save()
    return again


def look(srv, now=None):
    """One look: read, judge, repair, remember. -> {row id: Seen}, or None when switched off. It writes its own two files and nothing else."""
    if not enabled():
        return None
    now, mend = time.time() if now is None else now, repairs_on()
    facts = gather(srv, now)
    with _LOCK:
        st = state()
        st["outside_at"] = _MEM["outside_at"] or st["outside_at"]
        _same_start(st["counts"], facts["counts"])
        seen = judge(facts, st, now)
        st["counts"] = {**st["counts"], **facts["counts"]}
        asked = due_repairs(seen, st, now, facts["up_s"], _running(srv, now)) if mend else []
        for rid, _ in asked:                            # written down first: a repair that fails is not tried again for an hour
            times = _d(st["repairs"].get(rid)).get("times") or []
            st["repairs"][rid] = {"times": [t for t in times if now - t < 24 * H] + [now]}
    if asked:
        save()
    lines = []
    for rid, why in asked:
        try:
            text = repair(srv, rid, why)
        except Exception as e:                          # noqa: BLE001 - a repair that fails is a line in the log, never a crash
            text = f"{BY_ID[rid].name}: the repair failed ({type(e).__name__})"
        if text:
            lines.append(("repair", rid, text))
    with _LOCK:
        # rows read from the site's checks count only when those checks are new: one reading is never taken for two
        news = {k: s for k, s in seen.items() if facts["checks_new"] or k not in SITE_ROWS}
        for kind, rid in update(st, news, now, mend):
            lines.append((kind, rid, BY_ID[rid].wrong + (". A message is due." if kind == "wrong" else ": this is over.")))
        st.update(looked_at=now, looks=st["looks"] + 1,
                  seen={k: [s.level, None if s.age_s is None else round(s.age_s), s.note] for k, s in seen.items()})
        _publish()
    for kind, rid, text in lines:
        note(kind, rid, text, now)
    save()
    _MEM["error"] = None
    return seen


def forever(srv, ready=lambda: True, sleep=time.sleep, clock=time.time):
    try:
        boot(srv)
    except Exception:                                   # noqa: BLE001 - noting the start never keeps the watch from looking
        traceback.print_exc()
    t0 = clock()
    while not ready() and clock() - t0 < 20 * M:        # a warm start that never ends does not keep the watch away
        sleep(10)
    sleep(FIRST_S)
    while enabled():
        try:
            look(srv)
        except Exception as e:                          # noqa: BLE001 - the thread never dies; the next look tries again
            _MEM["error"] = type(e).__name__
            traceback.print_exc()
        sleep(LOOK_S)


def start(srv, ready=lambda: True):
    """Start the watch once. SCOUT_SITE_WATCH=0, or a copy without the service's data disk (a PC): nothing starts, is read or written."""
    if not enabled() or not os.environ.get("CS2_DATA_DIR"):
        return None
    with _LOCK:
        t = _MEM["thread"]
        if t is None or not t.is_alive():
            t = _MEM["thread"] = threading.Thread(target=forever, args=(srv, ready), daemon=True, name="site-watch")
            t.start()
        return t
