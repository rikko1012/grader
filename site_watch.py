"""site_watch.py (sw-1, Dec 23 2026): the watch that needs no PC and no person.

One quiet thread inside cs2-scout looks every LOOK_S seconds at what both services already know about themselves
(server.ops_checks and the sports service's admin ops document), judges each thing by its one row in RULES, repairs the few
things that are safe to repair, and keeps what is wrong on disk so a restart never resets the clock.

How one row reads
  good     inside its first limit.
  look     past the first limit, or wrong in a way members do not see. Shown on /admin/watch, never sent to anyone.
  wrong    past the second limit: members see it. After wait_s the owner gets one message, and one when it is over.
  unknown  could not be read this time. Never counted as good, never starts or ends a problem.
  refused  an app or a book answers that we may not read it. Nothing is tried and its lines are not shown.
  off      switched off, no games, nothing listed. Nothing is expected and nothing is tried.
A problem the owner knows about ends as "over" only when it is read as fine again, was switched off or has no games left. A refusal
closes it in those words, and a row that only has nothing to say any more keeps it open for a day (_ends). A reading that is no better
and only not called wrong for now (Seen.still: a fresh board, but without a line) ends nothing. The longer a problem kept coming back that
day, the longer it has to be fine first (CLEAR_S).

Who tells the owner: GET /health/watch gives the fixed sentences of the problems that are due and how long each has lasted, and
nothing else. The GitHub job .github/workflows/site-watch.yml reads it, opens one issue per problem and closes it when it is
over (scripts/site_watch_outside.py). It also notices when this service, or this watch, stops answering. No key is needed.
That answer and those issues are public, so what would tell a stranger how close a server is to its limits (memory, restarts, errors,
storage) is one neutral sentence there (NEUTRAL). The detail is on /admin/watch only.

Told although every page may still work: a service restarted without a release (boot(), noted by the new process as it starts, so a site
that keeps restarting is told too, every time; not told, only in the log: a restart that Render asked for while the service was answering,
which is what a saved setting, a restart by hand and Render's own maintenance are, see orderly_stop.py), and memory above MEM_WRONG of the
limit in more than half of the last ten one-minute readings (it swings by hundreds of MB as the site cleans up, so ten high readings in a row hardly ever happen).

Told although nothing is broken: a member reported a review and nobody has looked at it yet (the row "reported_review"; the list and "Reports
looked at" are on /admin/reviews). Only that it is so: never the review, the reason or a name.

What it does not see: a grade that is wrong, and a page that looks wrong on a phone.

What it may repair (due_repairs): end a LoL or Dota worker that hangs, so its own supervisor starts a fresh one, and ask again for
a CS2 settling run that was missed. At most once an hour each and REPAIRS_PER_DAY a day, never right after a restart, and never a worker
that waits for free memory or for its turn, or is making its grades right now: a fresh one would need more, or wait longer. It never changes
a grade, a price, a member's data, a switch, a plan or money, never restarts a service, and has no read of a feed or a sportsbook of its
own: the site's own checks look at the two CS2 boards through the boards' own readers, which keep their own schedule and every pause a
provider asked for, whoever looks. Two things need no repair from here: a dead sportsbook lease is taken over by the next run
(sports/books/store.take_lease), and every board keeps its last good copy when a read fails.

Off switches: SCOUT_SITE_WATCH=0 = no thread, no reads, no writes, no messages. SCOUT_SITE_WATCH_REPAIR=0 = it looks and tells, and
repairs nothing. SCOUT_ORDERLY_STOP=0 = every restart without a release is told, an orderly one as well."""
import gzip
import http.client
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
from collections import Counter, deque
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

import orderly_stop
import member_coverage
import publication_watch

VERSION = "sw-1"
FLAG, REPAIR_FLAG, ORDERLY_FLAG = "SCOUT_SITE_WATCH", "SCOUT_SITE_WATCH_REPAIR", "SCOUT_ORDERLY_STOP"
M, H = 60, 3600
DAY = 24 * H

LOOK_S = 5 * M                  # one look this often
FIRST_S = 5 * M                 # after the warm start: the first reads of every feed have had time to finish
WAIT_S = 4 * M                  # past the second limit on two looks in a row before the owner is told
CLEAR_S = (9 * M, H, 3 * H)     # good this long before a problem the owner knows about is over: three looks in a row, and longer each
                                # time it came back within a day, so a row that swings around its limit is told three times and not fifty
AHEAD_S = 2 * M                 # a kept time further ahead than this came from a clock that was wrong: it is forgotten
GRACE_S = 45 * M                # a stamp nobody has ever seen is not judged this soon after a restart
CHECKS_WAIT_S = 60              # the watch waits this long for the site's own checks, then collects them at the next look
CHECKS_REST = 10                # they are asked for again only after this many times their own run time ...
CHECKS_REST_MAX_S = 12 * M      # ... but at least this often
CHECKS_OLD_S = 20 * M           # an answer older than this no longer describes the site
HTTP_S = 25                     # one read of the sports service's ops document
YOUNG_S = 35 * M                # a start without a first look yet is given this long (a slow warm start is waited for up to 20 minutes)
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
MEM_SAMPLES = 8                 # fewer samples than this in the window = sustained level not known yet
MEM_PEAK_LOOK, MEM_PEAK_WRONG = 0.95, 0.98     # near exhaustion, one minute is enough

PULSE_S, PULSE_WAIT_S = M, 30   # between two looks the watch asks the site's own front door for its smallest answer, once a minute
PACE_LOOK, PACE_WRONG = 2, 5    # seconds that answer takes in more than half of the last ones (it is a few milliseconds of work)
PACE_KEEP_S = 6 * M             # ... of this long: one look to the next
SHARE_LOOK, SHARE_WRONG = 0.3, 0.6      # of the /api/ answers of the last two looks took over 1.5 s. Dec 23, 19 to 20 h UTC, by the five
                                # minutes: 3 to 21%, and once 65% that was over five minutes later. So ten minutes, and not one bad moment
FEW = 40                        # fewer answers than this say nothing about a share
AWAY_LOOK, AWAY_WRONG = 0.4, 0.8        # of the people with a sign-in got nothing but refusals since the last look ...
SERVED_LEFT = 0.25              # ... and no more than this share of the last look's served people is left: at night a few old sign-ins are
                                # most of the visitors, and nobody is being turned away
FEW_PEOPLE = 8                  # fewer people than this say nothing
PEOPLE_MAX = 5000               # counted between two looks (one small number each)

MIN_GAMES = 3                   # so many games never leave a board together with their lines: a line goes at the start, the game hours later
MIN_LINES = 120                 # so many lines of CS2 never end in one step: they end match by match (one has up to about 60, a day 70 to 350)
MIN_ROWS = {"nba": 1000, "nfl": 500}        # more than the last games of an evening take with them when they begin (up to about 230 lines each)
LAST_START = (21, 5)            # UTC hours in which the last games of a day may begin. Lines that go in one step at another hour were lost
NO_LINES_S = 36 * H             # games listed and not one line for them: a night, or the day between two games, but not for this long
TOGETHER_S = 30 * M             # two lists that went within this long went for one reason
STAYS_S = 4 * H                 # a game that began stays in the sports report this long, with its offers, which get older
HELD_MANY = 25                  # lines the extreme-chance check holds back at once (0 to 3 in every run so far)
LATER_S = DAY                   # one line left out for its later start time at every read for this long is a fault after all
OLD_MORE = 10                   # more picks that never settled than a week ago (about one match)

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
    once: bool = False              # something that happened, not something that goes on: told at once, and again each time it happens


SITE, BOARDS, BOOKS, GRADES, RESULTS, STORE, WATCH = ("The site", "Boards and lines", "Sportsbooks", "Grades", "Results", "Storage",
                                                      "The watch itself")
GROUPS = (SITE, BOARDS, BOOKS, GRADES, RESULTS, STORE, WATCH)
LEAGUES = {"nba": "NBA", "nfl": "NFL"}
PICKEM = {"prizepicks": "PrizePicks", "underdog": "Underdog"}
NEWER = "NHL, college, WNBA, MLB, Valorant and CoD"
# Match capture_health.status on the other service. The web service does not import sports workers.
CAPTURE_SPORTS = {"prizepicks": ("nhl", "cbb", "cfb", "wnba", "mlb", "valorant", "cod"),
                  "underdog": ("nhl", "cbb", "cfb", "wnba", "valorant", "cod")}
SPORTSBOOKS = {"fanduel": "FanDuel", "betrivers": "BetRivers", "bovada": "Bovada", "unibet_au": "Unibet (AU)",
               "pointsbet_au": "PointsBet (AU)", "hardrockbet": "Hard Rock"}
OTHER_APPS = {"sleeper": "Sleeper", "splash": "Splash", "hotstreak": "HotStreak", "kalshi_props": "Kalshi player props",
              "dabble": "Dabble", "epick": "EPICK"}
_S = "sports"

RULES = (
    *(Rule(f"coverage_{sport}", BOARDS, f"{label} player data",
            f"Check the {label} board for missing or inconsistent player data", wait_s=5 * M)
      for sport, label in member_coverage.SPORTS.items()),
    Rule("cs2_map_data", RESULTS, "CS2 completed map data", "Check the headshot data for finished CS2 matches", wait_s=5 * M),
    Rule("cs2_map_source", RESULTS, "CS2 map archive", "Check the official CS2 map archive for gaps", wait_s=5 * M),
    # ---- the site
    Rule("web_errors", SITE, "Pages and taps", "The site is answering with errors"),
    Rule("site_slow", SITE, "How fast the site answers", "The site answers too slowly", wait_s=0),      # five minutes are in the reading
    Rule("web_refused", SITE, "Signed-in people turned away", "People who are signed in are being turned away"),
    Rule("site_restarted", SITE, "Restarts without a release", "The site restarted without a release", wait_s=0, once=True),
    Rule("sports_down", SITE, "Sports service", "The sports service does not answer", wait_s=9 * M),
    Rule("sports_restarted", SITE, "Sports service restarts without a release", "The sports service restarted without a release", wait_s=0,
         side=_S, once=True),
    Rule("sports_errors", SITE, "Sports pages", "The sports service is answering with errors", side=_S),
    Rule("sports_jobs", SITE, "Sports job runner", "The sports service stopped starting its jobs", side=_S),
    Rule("jobs_behind", SITE, "Sports background jobs", "The sports service is far behind on its work", wait_s=9 * M, side=_S),
    Rule("member_alerts", SITE, "Phone alerts to members", "Phone alerts to members have stopped", 30 * M, 2 * H),
    Rule("reported_review", SITE, "Reviews that members reported", "A review that a member reported is waiting for the owner"),
    # ---- boards and the lines on them
    Rule("cs2_underdog", BOARDS, "CS2 lines from Underdog", "CS2 lines from Underdog are old or missing", 10 * M, 30 * M),
    Rule("cs2_prizepicks", BOARDS, "CS2 lines from PrizePicks", "CS2 lines from PrizePicks are old or missing", 10 * M, 30 * M),
    Rule("cs2_odds", BOARDS, "CS2 match-winner prices", "CS2 match-winner prices are old", H, 3 * H),
    Rule("lol_underdog", BOARDS, "LoL lines from Underdog", "LoL lines from Underdog are old", 15 * M, 30 * M),
    Rule("lol_prizepicks", BOARDS, "LoL lines from PrizePicks", "LoL lines from PrizePicks are old", 15 * M, 30 * M),
    Rule("dota_underdog", BOARDS, "Dota lines from Underdog", "Dota lines from Underdog are old", 30 * M, 60 * M),
    Rule("dota_prizepicks", BOARDS, "Dota lines from PrizePicks", "Dota lines from PrizePicks are old", 15 * M, 30 * M),
    *(Rule(f"{lg}_board", BOARDS, f"{n} board", f"The {n} board is old or empty", 30 * M, 45 * M, side=_S) for lg, n in LEAGUES.items()),
    *(Rule(f"{lg}_{bk}", BOARDS, f"{n} lines from {b}", f"{n} lines from {b} are old or missing", 45 * M, 75 * M, side=_S)
      for lg, n in LEAGUES.items() for bk, b in PICKEM.items()),
    Rule("soccer_lines", BOARDS, "Soccer lines", "Soccer lines are old", 15 * M, 45 * M, side=_S),
    Rule("tennis_lines", BOARDS, "Tennis lines", "Tennis lines are old", 20 * M, 45 * M, side=_S),
    *(Rule(f"newer_{bk}", BOARDS, f"{NEWER} lines from {b}", f"Some newer sports lines from {b} are old or missing", 15 * M, 45 * M, side=_S)
      for bk, b in PICKEM.items()),
    Rule("newer_delivery", BOARDS, "Player history imports", "Player history delivery needs attention", 2 * M, 5 * M, side=_S),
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
    # a pause of the pages' own (they open a little and shut again) is no news: hours, not minutes
    Rule("cs2_headshots", GRADES, "CS2 headshot counts", "CS2 headshot counts are missing for matches played more than a day ago",
         wait_s=H),
    Rule("lol_grades", GRADES, "LoL grades", "LoL grades are not being refreshed", 45 * M, 2 * H),
    Rule("lol_worker", GRADES, "LoL worker", "", 10 * M),
    Rule("lol_model", GRADES, "LoL model jobs", ""),
    Rule("dota_grades", GRADES, "Dota grades", "Dota grades are not being refreshed", 40 * M, 90 * M),
    Rule("dota_worker", GRADES, "Dota worker", "", 10 * M),
    Rule("dota_model", GRADES, "Dota model jobs", ""),
    Rule("dota_pages", GRADES, "Dota collector", ""),
    *(Rule(f"{lg}_grades", GRADES, f"{n} grades", f"{n} grades are not being refreshed", 90 * M, 150 * M, side=_S)
      for lg, n in LEAGUES.items()),
    Rule("injuries", GRADES, "NBA and NFL injury reports", "The NBA or NFL injury report is not being read", 2 * H, 6 * H, side=_S),
    Rule("soccer_grades", GRADES, "Soccer grades", "Soccer grades are not being refreshed", 30 * M, 60 * M, side=_S),
    Rule("tennis_grades", GRADES, "Tennis grades", "Tennis grades are not being refreshed", 30 * M, 60 * M, side=_S),
    Rule("newer_grades", GRADES, f"{NEWER} forecasts", "", 2 * H, side=_S),
    Rule("daily_check", GRADES, "Daily grading check", "The daily grading check is incomplete or overdue", 30 * H, 50 * H, side=_S),
    Rule("self_check", GRADES, "Extreme-chance check of every board", "The check for extreme chances is failing or holds many lines back",
         9 * H, 15 * H),                                                                                 # it runs every three hours
    # ---- results
    Rule("cs2_results", RESULTS, "CS2 results", "CS2 results are not being settled", H, 3 * H),
    Rule("lol_results", RESULTS, "LoL results", "LoL results are not being settled", 45 * M, 2 * H),
    Rule("slip_results", RESULTS, "Tracked picks and slips", "Tracked picks and slips are not being settled", 30 * M, 2 * H),
    Rule("sports_results", RESULTS, "NBA and NFL results", "NBA and NFL results are not being settled", H, 2 * H, side=_S),
    Rule("sports_slips", RESULTS, "NBA and NFL picks and slips", "NBA and NFL picks and slips are not being settled", H, 2 * H, side=_S),
    Rule("results_page", RESULTS, "NBA and NFL results page", "The NBA and NFL results page is old", 2 * H, 6 * H, side=_S),
    Rule("old_picks", RESULTS, "CS2 picks still open long after their match", "Some CS2 picks still need results long after their match",
         wait_s=19 * M),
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
    Rule("outside_look", WATCH, "The look from outside", "", 45 * M),       # GitHub's job, about every 10 minutes; never sent: it is the sender
)
BY_ID = {r.id: r for r in RULES}
COVERAGE_ROWS = frozenset("coverage_" + sport for sport in member_coverage.SPORTS)
RECENT_PER_SPORT = 12  # after two same-day incidents CLEAR_S already requires three hours

# What the public answer and the public issues say instead of the sentences of these rows (Dec 23, 2026; /health stopped showing the same
# things to strangers on Dec 10). Every new start of one of them is still told by itself: public() gives the time and the number of them.
NEUTRAL = {"site_attention": "The site needs attention", "storage_attention": "The storage needs attention"}
BEHIND = {"site_attention": ("web_errors", "site_slow", "web_refused", "site_restarted", "sports_errors", "sports_restarted", "site_memory"),
          "storage_attention": ("site_storage", "sports_disk", "sports_store", "sports_runway", "history_stores")}
OUTSIDE = {rid: nid for nid, rids in BEHIND.items() for rid in rids}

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
SITE_ROWS = (*STAGE, *STAGES, "cs2_odds", "cs2_grades", "hltv_db", "cs2_headshots", "old_picks", "site_storage")
PARENTS = ("sports_down", "sports_jobs")         # while one of these is wrong, the other sports rows are its effect, not news


class Seen(NamedTuple):
    level: str                      # good / look / wrong / unknown / refused / off
    age_s: float = None
    note: str = ""                  # shown on the owner's page only, never sent
    times: tuple = ()               # rows of something that happens (Rule.once): when it did within a day
    still: bool = False             # look, and for all we know as bad as before: it does not end a problem the owner knows about


UNKNOWN, SWITCHED_OFF, NO_GAMES = Seen("unknown"), Seen("off", None, "Switched off"), Seen("off", None, "No games listed")
# Only assess()'s confirmed, current empty source reading has this meaning.
_EMPTY_BOARD = Seen("off", None, "No listed lines on current source reads")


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


def _past(v, now):
    """A time that has been, else None. A little ahead (two clocks) counts as now, more than AHEAD_S as no time at all."""
    t = _ts(v)
    return None if t is None or t > now + AHEAD_S else min(t, now)


def _d(v):
    return v if isinstance(v, dict) else {}


def refused_text(rid):
    """The closing words for an app or a book that refuses us: it is final for now, and it is not better."""
    r = BY_ID.get(rid)
    what = "prices" if rid.startswith("book_") else "lines"
    return f"{r.name.removesuffix(' ' + what)} refuses our reads, so its {what} are not shown" if r else "Refused"


def off_text(rid):
    """The closing words for a row that has had nothing to say for a day."""
    if rid == "app_epick":
        return "EPICK withdrew its board. Its lines stay hidden pending a successful recheck"
    return f"{BY_ID[rid].name}: nothing is listed any more, so it is not watched" if rid in BY_ID else "Not watched any more"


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


def _unseen(rid, age, note):
    """An expected report that has not arrived yet. Time alone cannot show that a known failure ended."""
    s = by_age(rid, age, note)
    return s._replace(level="unknown" if s.level == "good" else s.level, still=True)


def _worst(rows):
    # An unobserved part prevents a green result, but cannot silence a confirmed failure in another part.
    return max(rows, key=lambda s: (("off", "good", "unknown", "look", "wrong").index(s.level), s.age_s or 0), default=UNKNOWN)


def _tracked(outer, sports):
    """Each tracked sport can fail while the rest of the workspace pass keeps succeeding."""
    if outer.level == "off":
        return outer
    rows = [outer]
    for sport, row in _d(sports).items():
        c = _d(row)
        if c.get("enabled") is False:
            continue
        name = str(sport)[:16]
        a = _num(c.get("age_s"))
        if c.get("starting"):
            rows.append(Seen("unknown", None, f"{name} is starting"))
        elif a is None:
            rows.append(Seen("wrong" if c.get("state") == "fail" else "unknown", None, f"No finished read for {name}"))
        elif c.get("state") == "fail" or a > BY_ID["slip_results"].wrong_s:
            rows.append(Seen("wrong", a, f"Last good read for {name}"))
        elif c.get("error") or c.get("state") == "warn":
            rows.append(Seen("look", a, f"Check results for {name}", still=True))
        elif a > BY_ID["slip_results"].look_s:
            rows.append(by_age("slip_results", a, f"Last good read for {name}"))
    return _worst(rows)


def _emptied(mem, key, size, now, least):
    """Did a list of `least` or more go in one step? Lists end game by game, so that is a fault and not the end of a day.
    -> (for how long nothing has been on it, how much went in that one step, 0 = it ended by itself), or None: something is on it, nothing
    ever was, or it is not known now (size None)."""
    had = mem.setdefault("had", {})
    if size:
        had[key] = [now, size]
    t, n = had.get(key) or (None, 0)
    return None if size is None or size or t is None else (max(0.0, now - t), int(n) if n >= least else 0)


def _without_lines(mem, lg, games, rows, offers, now):
    """(level, note) of an NBA or NFL board without a single line, or None: it has lines, or that is not known. rows: the player lines of games
    that have not begun. games and offers: those and the games that began in the last four hours. So at the end of an evening the lines go
    first and the games and offers hours later. What goes together did not end by itself."""
    slate, lines, some = (_emptied(mem, key, n, now, least) for key, n, least in (
        (lg, games, MIN_GAMES), (f"{lg}_lines", rows, MIN_LINES), (f"{lg}_offers", offers, 1)))
    first, soon = mem.setdefault("first", {}), lambda x: bool(x and lines and lines[0] - x[0] < STAYS_S - H)       # not hours after the lines
    if not games or rows != 0:
        first.pop(f"{lg}_lines", None)
    if games == 0:
        n = slate[1] if soon(slate) else 0
        if n and slate[0] < DAY:
            return "wrong", f"All {n} games went from the board in one step"
        return ("off", "No games listed for a day") if n else ("good", "No games listed")       # nothing got better: never told as over
    if not games or rows != 0:
        return None
    n, began = lines[1] if lines else 0, first.setdefault(f"{lg}_lines", now)
    if n >= MIN_ROWS[lg] or n and (soon(some) or LAST_START[1] <= time.gmtime(now - lines[0]).tm_hour < LAST_START[0]):
        return "wrong", f"Games are listed, but all {n} lines went in one step"
    if lines and lines[0] >= NO_LINES_S and began - (now - lines[0]) < 2 * DAY:      # not after a break: the first games are listed days before a line
        return "wrong", f"Games are listed, but there has been no line for {age_text(lines[0])}"
    return "look", "Games are listed, but there are no lines for them yet"


# ------------------------------------------------------------------------------------------------- what cs2-scout says about itself

def read_checks(doc, mem, now, up_s):
    """{row id: Seen} from server.ops_checks(), judged as of the moment those checks ran. mem["site"] keeps each stage's last good
    time, so a stamp that a restart threw away is counted on from where it was, not from zero."""
    checks, at = _d(_d(doc).get("checks")), _past(_d(doc).get("at"), now)
    if not checks and at is not None:
        since = mem.setdefault("first", {}).setdefault("site_checks", now)
        return {**dict.fromkeys(SITE_ROWS, UNKNOWN), "site_checks": _unseen("site_checks", now - min(since, at), "Empty report")}
    if checks:
        mem.setdefault("first", {}).pop("site_checks", None)
    if not checks or at is None or now - at > CHECKS_OLD_S:
        blind = up_s if at is None else now - at
        return {**dict.fromkeys(SITE_ROWS, UNKNOWN), "site_checks": UNKNOWN if at is None and up_s < GRACE_S else by_age("site_checks", blind)}
    out, kept = {"site_checks": by_age("site_checks", max(0.0, now - at))}, mem.setdefault("site", {})

    def age_of(stage, field="age_s"):
        a = _num(_d(checks.get(stage)).get(field))
        if a is not None:
            kept[stage] = at - max(0.0, a)
        t = _past(kept.get(stage), at)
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
            out[rid] = Seen("look" if c.get("state") == "warn" or not BY_ID[rid].wrong_s else "wrong", None, "No good read since the restart", still=True)
    out["slip_results"] = _tracked(out["slip_results"], _d(checks.get("workspace_settle")).get("sports"))
    sizes, first = {rid: _num(_d(checks.get(STAGE[rid])).get("lines")) for rid in ("cs2_underdog", "cs2_prizepicks")}, mem.setdefault("first", {})
    gone = {rid: _emptied(mem, rid, size, at, MIN_LINES) for rid, size in sizes.items()}
    one, other = gone.values()                          # both known to be empty, and since the same moment
    both = one is not None and other is not None and abs(one[0] - other[0]) <= TOGETHER_S
    for rid, size in sizes.items():                     # read on time, and nothing on it although many matches were there
        for_s, n = gone[rid] or (0, 0)
        if size:
            first.pop(rid, None), first.pop(f"{rid}_new", None)
        elif size == 0 and rid not in first:
            first[rid] = at
            if at - for_s < now - up_s:                 # a new process: the site started between the last lines and the first look without any
                first[f"{rid}_new"] = at
        if n and for_s >= DAY and out[rid].level == "good":
            out[rid] = Seen("off", None, "No lines listed for a day")      # nothing got better: never told as over
        elif n and for_s < DAY and out[rid].level in ("good", "look"):
            # Both apps at once: the day's last matches have begun, several at the same time. After a release our reading may have broken with it.
            s = by_age(rid, for_s, f"All {n} lines went at once")
            out[rid] = s if s.level == "wrong" and not (both and f"{rid}_new" not in first) else s._replace(level="look", still=True)

    for rid, stages in STAGES.items():
        late, unread, known = [], [], 0
        for stage, words in stages.items():
            c = _d(checks.get(stage))
            if rid in ("hltv_pages", "dota_pages") and c.get("enabled") is not False and (
                    not c or c.get("observable") is False or c.get("missing") or c.get("error")):
                unread.append(words)
                continue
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
        if unread:
            out[rid] = Seen("look", None, (out[rid].note + ". " if late else "") + "Not checked: " + ", ".join(unread))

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
        out["cs2_grades"] = Seen("unknown" if up_s < GRACE_S else "look", None, "No line has a grade yet", still=True)
    else:
        out["cs2_grades"] = by_age("cs2_grades", age, f"{graded} of {int(listed)} lines graded")

    h = _d(checks.get("hltv_db"))
    days = _num(h.get("latest_match_day_age_d"))
    out["hltv_db"] = UNKNOWN if not h or "error" in h else Seen(
        {"fail": "wrong", "warn": "look"}.get(h.get("state"), "good"), None, "" if days is None else f"Newest match day: {int(days)} d ago")
    hs = _d(checks.get("hltv_headshots"))
    n, look, wrong = (_num(hs.get(k)) for k in ("waiting", "look", "wrong"))
    out["cs2_headshots"] = SWITCHED_OFF if hs.get("enabled") is False else UNKNOWN if None in (n, look, wrong) else Seen(
        "wrong" if n >= wrong else "look" if n >= look else "good", None, f"{int(n)} maps wait for theirs" if n else "")
    lag = _d(checks.get("settlement_lag"))
    n, old = _num(lag.get("open_after_8h")), _num(lag.get("unresolved")) or 0
    if n is None:
        out["old_picks"] = UNKNOWN
    else:                                               # the number itself moves with every match day; one that never settles stays for good
        days, today = mem.setdefault("old_open", {}), int(at // DAY)
        days[str(today)] = int(old)
        for k in [k for k in days if not today - 7 <= int(k) <= today]:
            del days[k]
        more = int(old) - min(days.values())
        need, held = _num(lag.get("needs_attention")), _num(lag.get("rule_pending"))
        split = need is not None and held is not None and 0 <= need <= n and need + held == n
        note = f"{int(n)} open, {int(old)} of them for over two weeks" if n else ""
        if split:
            # The split describes all open rows past eight hours. A deliberate rule hold is not a missing result.
            note += f", {int(need)} need attention, {int(held)} waiting on rules"
            unheld = _num(lag.get("unresolved_unheld")) or 0
            wrong, still, look = need >= OLD_MORE or (need > 0 and unheld > 0), bool(need), bool(need)
            own, board, waits = (_num(lag.get(k)) for k in ("attention_member", "attention_board", "held_member"))
            if (_on("SCOUT_WATCH_OLD_BOARD", None) and None not in (own, board, waits) and own >= 0 and board >= 0 and own + board == need
                    and 0 <= waits <= held):
                # A few lines of our own board concern nobody. A member's own pick does, also one that waits for a rule on forfeits.
                still = need >= OLD_MORE or own + waits > 0
                wrong, look = wrong and still, need + waits > 0
                note += f", {int(own + waits)} of them members' own picks"
            mem["lag_attention"] = still
            out["old_picks"] = Seen("wrong" if wrong else "look" if look else "good", None, note, still=still)
        else:
            # The bounded split can time out. Retain the legacy weekly alarm and show all unclassified rows.
            note += f", {more} more than a week ago" if more else ""
            if not n:
                mem.pop("lag_attention", None)
            out["old_picks"] = Seen("wrong" if more >= OLD_MORE else "look" if n else "good", None, note,
                                    still=bool(mem.get("lag_attention")))
    s = _d(checks.get("storage_runway"))
    out["site_storage"] = Seen("off", None, "Not measured here") if not s else UNKNOWN if "error" in s else Seen(
        {"fail": "wrong", "warn": "look"}.get(s.get("state"), "good"))
    return out


def read_memory(doc, now, was_wrong=False):
    """doc: {"limit_mb", "samples": [(time, MB held)]}, the numbers /health and its history show. Wrong once it was wrong until it is
    back under the first limit, so a value that swings around the second one is one problem and not ten."""
    limit = _num(_d(doc).get("limit_mb"))
    got = sorted(mb for t, mb in _d(doc).get("samples") or () if _num(mb) is not None and _num(t) and now - MEM_WINDOW_S - 30 <= t <= now + M)
    if not limit or limit <= 0 or not got:
        return UNKNOWN
    peak = got[-1] / limit
    note = f"{round(peak * 100, 1)}% at the highest"
    if len(got) < MEM_SAMPLES:
        if peak >= MEM_PEAK_LOOK:
            return Seen("wrong" if peak >= MEM_PEAK_WRONG else "look", None, note, still=True)
        return UNKNOWN
    share = got[(len(got) - 1) // 2] / limit                # more than half of the ten minutes was at or above this
    wrong = peak >= MEM_PEAK_WRONG or share > (MEM_LOOK if was_wrong else MEM_WRONG)
    return Seen("wrong" if wrong else "look" if peak >= MEM_PEAK_LOOK or share > MEM_LOOK else "good", None,
                f"{round(share * 100)}% of the limit over the last ten minutes, {note}", still=peak >= MEM_PEAK_LOOK)


def _happened(times, now):
    """Restarts of one service: wrong until it has run for RESTART_S again. times: epoch seconds, any order."""
    times = sorted(t for t in (_past(x, now) for x in times) if t is not None and now - t < DAY)
    note = f"{len(times)} in the last 24 hours, the last one {age_text(now - times[-1])} ago" if times else ""
    return Seen("wrong" if times and now - times[-1] < RESTART_S else "good", None, note, tuple(times))


def read_restarts(state, now):
    return _happened(state["restarts"], now)


def _own_restarts(boots, now):
    """The sports service's starts with the release of the start before them. boots: the last ones it wrote down on its disk, oldest first.
    Left out: a start after a stop that was asked for and has no doubt in it (sports/service_life.stop_doubt)."""
    boots = [b for b in boots or () if isinstance(b, dict) and b.get("commit")]

    def orderly(b):
        end = _d(b.get("previous_exit"))
        return end.get("reason") == "sigterm" and end.get("doubt") == "" and _on(ORDERLY_FLAG, None)
    return _happened([b.get("at") for a, b in zip(boots, boots[1:]) if a["commit"] == b["commit"] and not orderly(b)], now) if boots else UNKNOWN


def read_pace(doc, now):
    """How fast the site answers, seen twice: the smallest answer asked for at its own front door once a minute (it waits for its turn like
    everybody's request), and the share of the /api/ answers since the look before the last one that took over 1.5 s.
    doc: {"pulses": [(time, seconds)], "before", "after": the counters of the look before the last one and of this one}."""
    took = sorted(x for t, x in _d(doc).get("pulses") or () if now - PACE_KEEP_S <= t <= now + AHEAD_S)
    mid = took[(len(took) - 1) // 2] if len(took) >= 3 else None              # more than half took at least this long
    n, slow = _since_last(_d(doc).get("before"), _d(doc).get("after")) or (0, 0)
    share = slow / n if n >= FEW else None
    if mid is None and share is None:
        return Seen("unknown", None, "Counting since the last look")
    over = lambda a, b: (mid is not None and mid > a) or (share is not None and share >= b)      # noqa: E731
    note = [f"The smallest answer takes {mid:.1f} s"] * (mid is not None) + [f"{int(slow)} of {int(n)} answers took over 1.5 s"] * bool(n)
    return Seen("wrong" if over(PACE_WRONG, SHARE_WRONG) else "look" if over(PACE_LOOK, SHARE_LOOK) else "good", None, ", ".join(note))


def read_away(doc, mem, now):
    """People whose browser carries our sign-in and who got nothing but refusals (401, 403, 429) since the last look. An old sign-in ends that
    way too, so it is wrong only when the people who were served until now are gone as well. doc: {"all", "away"} people, None = not counted
    yet. mem["served"]: [time, people] of the last look that was fine; it is on the disk, so a release that breaks the sign-in is seen."""
    n, away = _num(_d(doc).get("all")), _num(_d(doc).get("away"))
    if n is None or away is None:
        return Seen("unknown", None, "Counting since the last look")
    share, (t, had) = away / n if n >= FEW_PEOPLE else 0, mem.get("served") or (0, 0)
    gone = had >= FEW_PEOPLE and now - t < DAY and n - away <= SERVED_LEFT * had
    if not (gone and share >= AWAY_WRONG):
        mem["served"] = [now, int(n - away)]
    return Seen("wrong" if gone and share >= AWAY_WRONG else "look" if share >= AWAY_LOOK else "good", None,
                f"{int(away)} of {int(n)} people with a sign-in got only refusals since the last look" if away else "")


def read_audit(doc, now, mem=None):
    """The extreme-chance check of every board (self_audit), every three hours. What it finds it holds back by itself, so a few held lines are
    its daily work. doc: {"on", "at", "unread": the sports it could not read, newest run first, "held"}, None = not known."""
    at = _past(_d(doc).get("at"), now)
    first = mem.setdefault("first", {}) if mem is not None else {}
    if _d(doc).get("on") is False:
        first.pop("self_check", None)
        return SWITCHED_OFF
    if at is None:
        if _d(doc).get("on") is True and doc.get("overdue") is True:
            return Seen("wrong", None, "The first audit is overdue", still=True)
        if mem is not None:
            return _unseen("self_check", now - first.setdefault("self_check", now), "Waiting for a completed audit")
        return UNKNOWN
    first["self_check"] = at
    runs, held = [set(map(str, u or ())) for u in list(_d(doc).get("unread") or ())[:2]], int(_num(doc.get("held")) or 0)
    twice, now_ = runs[0] & runs[1] if len(runs) > 1 else set(), runs[0] if runs else set()
    name = lambda x: ", ".join({"cs2": "CS2", "lol": "LoL", **LEAGUES}.get(k, k.capitalize()) for k in sorted(x))      # noqa: E731
    seen = by_age("self_check", max(0.0, now - at), f"{held} line{'s' * (held != 1)} held back" if held else "")
    if twice:
        return Seen("wrong", seen.age_s, f"Could not read {name(twice)} at the last two runs")
    if held >= HELD_MANY:
        return Seen("wrong", seen.age_s, seen.note)
    late = {lg for lg, n in _d(doc.get("rounds")).items() if n >= doc["round_runs"]}
    if late and not (doc.get("findings") or (False,))[0]:       # each run goes on where the last one stopped, so one round should be done by now
        return Seen("wrong", seen.age_s, f"No full round of the {name(late)} cards in {doc['round_runs']} runs"
                    + (f". {doc['findings'][2]}" if doc.get("findings") else ""), still=True)
    if seen.level != "wrong" and doc.get("findings"):
        urgent, incomplete, note = doc["findings"]
        return Seen("wrong" if urgent else "look", seen.age_s, note, still=incomplete)
    return Seen("look", seen.age_s, f"Could not read {name(now_)} at the last run") if now_ and seen.level == "good" else seen


def read_reports(doc, now):
    """Reported reviews nobody has looked at (reviews.waiting_reports). doc: [how many, when the oldest report came], None = not read."""
    if doc is None:
        return UNKNOWN
    n, t = int(doc[0]), _past(doc[1], now)
    if not n:
        return Seen("good")
    return Seen("wrong", None if t is None else max(0.0, now - t), f"{n} review{'s' * (n != 1)}, see /admin/reviews")


def _since_last(prev, cur):
    """(answers, those that count) since the last look, or None: a restart in between starts the count over.
    prev / cur: {"since", "requests", "errors"}."""
    if not cur or not prev or prev.get("since") != cur["since"] or cur["requests"] < prev["requests"]:
        return None
    return cur["requests"] - prev["requests"], max(0, cur["errors"] - prev["errors"])


def errors_seen(prev, cur, where=""):
    """Failed answers since the last look."""
    got = _since_last(prev, cur)
    if got is None:
        return Seen("unknown", None, "Counting since the last look") if cur else UNKNOWN
    n, bad = got
    level = "wrong" if bad >= 10 and bad >= 0.02 * n else "look" if bad >= 5 else "good"
    return Seen(level, None, f"{bad} of {n} answers failed since the last look" + (f", most on {where}" if where else "") if bad else "")


def _dabble_hold(row, now):
    """Owner diagnostics only. Use the real gate and never echo provider text."""
    from dabble_resume import _phase

    code = row.get("last_status")
    if type(code) is not int or code not in (401, 403, 429, 451):
        return ""
    phase = _phase(row.get("read_phase"))
    action = "rate limited the read" if code == 429 else "refused the read"
    message = f"Dabble {action}" + (f" at {phase}" if phase else "") + f" (HTTP {code})"
    gate = _num(row.get("backoff_until"))
    if gate and now < gate <= 253402300799:
        at = datetime.fromtimestamp(gate, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        message += f". Next check no earlier than {at}"
    return message


def read_apps(rows, mem, now, up_s):
    """The other pick'em apps (book_providers.health): age of the last good read. One that has refused us for a day is not waited for."""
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
        if k == "epick" and (r.get("withdrawn") is True
                              or (r.get("last_status") == 410 and r.get("state") == "backoff")):
            kept.pop(rid, None)
            retry = _past(r.get("withdrawn_retry_at"), now)
            if retry and now - retry > BY_ID[rid].look_s:
                out[rid] = by_age(rid, now - retry, "EPICK withdrew its board. The scheduled recheck is overdue")
            else:
                out[rid] = Seen("off", None, "EPICK withdrew its board (HTTP 410). Lines stay hidden pending a recheck")
            continue
        t = max([x for x in (_past(r.get("last_ok"), now), _past(kept.get(rid), now)) if x is not None], default=None)
        if t is not None:
            kept[rid] = t
        waiting = r.get("state") in ("refused", "backoff", "blocked")
        no = r.get("state") in ("refused", "blocked") or r.get("last_status") in (401, 403, 429)     # a pause after a fault is not a refusal
        note = _dabble_hold(r, now) if waiting and k == "dabble" else ""
        if waiting and no and (t is None or now - t > DAY):
            out[rid] = Seen("refused", None, note or "This app refuses our reads")
        elif t is None:
            retry = _past(r.get("recovery_retry_at"), now) if k == "dabble" and not waiting else None
            if retry and now - retry > BY_ID[rid].look_s:
                out[rid] = by_age(rid, now - retry, "Dabble's scheduled recovery check is overdue")
            else:
                out[rid] = Seen("unknown" if up_s < GRACE_S else "look", None, "No good read since the restart")
        else:
            out[rid] = by_age(rid, max(0.0, now - t), note or ("Waiting, as the app asked" if waiting else ""))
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
        t = _past(t, now) or _past(kept.get(rid), now)
        if t is not None:
            kept[rid] = t
        out[rid] = by_age(rid, max(0.0, now - t)) if t is not None else Seen("unknown" if up_s < GRACE_S else "look", None, "No finished run seen yet")
    return out


# --------------------------------------------------------------------------------------------- what the sports service says about itself

def _job_age(jobs, mem, name, now):
    """(age of the job's last good run, note), or (None, "") when it is off or not in the list. The newest good run ever seen is kept in mem:
    the service forgets it at every restart. A job nobody has seen finish is counted from the first look at it."""
    j = _d(jobs.get(name))
    if not j.get("enabled"):
        return None, ""
    best = max([t for t in (_past(j.get("last_ok_at"), now), _past(mem.setdefault("ok", {}).get(name), now)) if t is not None], default=None)
    if best is not None:
        mem["ok"][name] = best
        return max(0.0, now - best), ""
    return max(0.0, now - mem.setdefault("first", {}).setdefault(name, now)), "No finished run seen yet"


def _job_off(jobs, *names):
    """What a row says when none of its jobs is on: a job that is listed and off was switched off, one that is missing was not read."""
    return SWITCHED_OFF if all(isinstance(jobs.get(n), dict) for n in names) else UNKNOWN


def _capture_seen(bk, capture, mem, now):
    """Only a successful poll for the same sport can renew its clock. Empty polls have their own retry window."""
    from offer_contracts.new_sports_prices import price_warning
    rid, first = f"newer_{bk}", mem.setdefault("first", {})
    rows = {r["sport"]: r for r in capture if r.get("platform") == bk and r.get("sport") in CAPTURE_SPORTS[bk]}
    if not rows:
        return UNKNOWN                          # the service omits an entire platform when it is switched off
    seen, behind = [], []
    capacity = unavailable = 0
    for sport in CAPTURE_SPORTS[bk]:
        key, row = f"{rid}_{sport}", rows.get(sport, {})
        age, status = _num(row.get("age_s")), row.get("state")
        if row.get("accounted") is False or row.get("unaccounted") or row.get("overcounted"):
            s = Seen("wrong", age, "Source totals differ", still=True)
        elif row.get("market_counts_invalid") or row.get("market_truncated") or row.get("market_offers_truncated"):
            s = Seen("look", age, "Incomplete market audit", still=True)
        elif age is None or age < 0 or status not in (None, "fresh", "empty", "stale"):
            # The timestamp on a provider retry describes a failed attempt. Repeated attempts do not restart this wait.
            s = _unseen(rid, now - first.setdefault(key, now), "")
        else:
            first.pop(key, None)
            limit = _num(row.get("limit_s"))
            empty = status == "empty" and limit is not None and age <= limit
            s = by_age(rid, age)
            if empty and s.level == "look":
                s = Seen("good", age)
            elif not empty and s.level == "good" and (status == "stale" or row.get("over_member_ttl") or
                                                       (limit is not None and age > limit)):
                s = Seen("look", age, still=True)
        warning = price_warning(row)
        if warning:
            tab = warning.get("period_prices", {})
            capacity += warning["price_capacity"] + tab.get("capacity", 0)
            unavailable += tab.get("unavailable", 0)
            if s.level == "good":
                s = Seen("look", age, still=True)
        if s.level != "good":
            behind.append(sport)
        seen.append(s)
    result = _worst(seen)
    if not behind:
        return result
    note = "Check " + ", ".join(behind)
    if capacity:
        note += f". Prices over limit ({capacity})"
    if unavailable:
        note += f". Period prices unavailable ({unavailable})"
    return result._replace(note=note, still=True)


def _inventory_total(source, lg, bk):
    """Count the exact league and its period tabs in the splitter's own completed header."""
    if bk == "underdog":
        lines = source.get("lines")
        return lines.get(lg.upper(), 0) if isinstance(lines, dict) and source.get("state") == "current" else None
    tabs = source.get("leagues")
    if not isinstance(tabs, dict) or len(tabs) > 120:
        return None
    names = {lg.upper() + suffix for suffix in ("", "1Q", "2Q", "3Q", "4Q", "1H", "2H")}
    total = 0
    for pair in tabs.values():
        if (not isinstance(pair, list) or len(pair) != 2 or not isinstance(pair[0], str)
                or type(pair[1]) is not int or not 0 <= pair[1] <= 100000):
            return None
        if pair[0] in names:
            total += pair[1]
    return total


def _inventory_verdict(checks, lg, bk, stamp, total):
    """None means unread, empty text means verified. Only bounded counts may reach the owner page."""
    if not isinstance(checks, list) or len(checks) > 4:
        return None
    matches = [r for r in checks if _d(r).get("book") == bk and r.get("sport") in (lg, None)]
    if len(matches) != 1:
        return None
    r = matches[0]
    if r.get("sport") != lg or r.get("at") != stamp or r.get("source_rows") != total:
        return None
    failures = ("missing", "changed", "unexpected", "invalid", "duplicate", "truncated", "incomplete", "source_gap")
    terms = ("inactive", "no_side", "disabled", "invalid", "duplicate", "truncated", "expected")
    fields = ("received", "source_rows", "published", "same", *terms, *failures)
    if any(type(r.get(k)) is not int or not 0 <= r[k] <= 100000 for k in fields):
        return None
    if (r["received"] != sum(r[k] for k in terms) or abs(total - r["received"]) != r["source_gap"]
            or not r["incomplete"] and (r["published"] != r["same"] + r["changed"] + r["unexpected"]
                                       or r["expected"] != r["same"] + r["changed"] + r["missing"])):
        return None
    issues = [f"{k.replace('_', ' ')} {r[k]}" for k in failures if r[k]]
    if r.get("state") != ("partial" if issues else "ok"):
        return None
    return "Inventory check, " + ", ".join(issues) if issues else ""


def _one_later_quote(checks, lg, bk, stamp):
    """The only fault of this very read is one line whose own start time is later than its game's (listed_coverage calls it quote_later):
    the splitter leaves it out on purpose until the two agree. Two such lines, another reason or a proof of another read = a fault."""
    r = next(r for r in checks if _d(r).get("book") == bk and r.get("sport") == lg)
    gap = _d(r.get("last_gap"))
    return (r["missing"] == 1 and not any(r[k] for k in ("changed", "unexpected", "invalid", "duplicate", "truncated", "incomplete", "source_gap"))
            and gap.get("at") == stamp and gap.get("missing") == 1 and gap.get("observations") == {"quote_later": 1})


def _inventory_seen(doc, lg, bk, base, mem, now):
    """Overlay the same owner incident. A moving source clock cannot renew a lost verification file."""
    first, key = mem.setdefault("first", {}), f"inventory_{lg}_{bk}"
    expected = doc.get("major_inventory_expected")
    if (os.getenv("SCOUT_MAJOR_INVENTORY_WATCH", "1") != "1"
            or not isinstance(expected, list) or bk not in expected):
        first.pop(key, None)
        first.pop(key + "_later", None)
        return base
    source = _d(doc.get(bk + "_listed"))
    stamp = source.get("at")
    total = _inventory_total(source, lg, bk)
    if (type(stamp) not in (int, float) or not 0 <= now - stamp < 225
            or type(total) is not int or not 0 <= total <= 100000):
        # Provider freshness is already monitored. Old proof cannot start or clear a coverage incident.
        if base.level in ("wrong", "look", "refused") or base.level == "off" and key not in first:
            return base
        return Seen("unknown", None, "No current combined read")
    note = _inventory_verdict(doc.get("major_inventory"), lg, bk, stamp, total)
    if note is None and total:
        elapsed = max(0, now - first.setdefault(key, now))
        if base.level in ("wrong", "refused") or (base.level == "look" and elapsed < 15 * M):
            return base
        level = "wrong" if elapsed >= 15 * M else "look" if elapsed >= 5 * M else "unknown"
        return Seen(level, elapsed, "Inventory verification unavailable", still=True)
    first.pop(key, None)
    later = key + "_later"
    if note and _on("SCOUT_WATCH_QUOTE_LATER", None) and _one_later_quote(doc["major_inventory"], lg, bk, stamp):
        # Not a missing inventory. The report has no name for the line, so one that is there at every read for a day is looked at.
        since = first.setdefault(later, now)
        note = "1 line left out, its start time is later than its game's"
        if now - since < LATER_S:
            return base._replace(note=", ".join(filter(None, (base.note, note))))
        return base if base.level in ("wrong", "refused") else Seen("wrong", now - since, note + f", at every read for {age_text(now - since)}", still=True)
    first.pop(later, None)
    if note and base.level not in ("wrong", "refused"):
        return Seen("wrong", now - stamp, note, still=True)
    return base


def _upstream_alerts(out, doc, jobs, first, now):
    """A completed worker can still report a provider or publication failure.
    Use the service's classifications, never provider messages or identifiers."""
    def review(rid, note):
        if out[rid].level == "good":  # never downgrade an outage or revive a disabled check
            out[rid] = Seen("look", out[rid].age_s, note)

    for sport in ("soccer", "tennis"):
        row = _d(_d(doc.get("expansion_learning")).get(sport))
        if row.get("enabled") is False or _num(row.get("forecasts_age_s")) is not None:
            first.pop(f"missing_{sport}_forecasts", None)
    alerts = doc.get("alerts")
    for item in alerts[:512] if isinstance(alerts, list) else ():
        item = _d(item)
        code, detail = item.get("code"), _d(item.get("detail"))
        if item.get("level") not in ("warn", "page"):
            continue
        if code in ("job_failing", "job_over_cap", "job_starved", "grading_job_stale"):
            name = detail.get("job")
            if not isinstance(name, str) or _d(jobs.get(name)).get("enabled") is not True:
                continue
            review("jobs_behind", "The service flagged a delayed or failing job")
            sport, _, kind = name.partition("-")
            if sport in ("soccer", "tennis") and kind in ("quotes", "history", "learning"):
                rid = sport + ("_lines" if kind == "quotes" else "_grades")
                review(rid, "The service flagged a delayed or failing update")
        elif code in ("pp_soccer_tab_stale", "pp_soccer_tab_unmapped", "pp_soccer_tab_renamed"):
            review("soccer_lines", "A PrizePicks soccer tab needs review")
        elif code == "pp_soccer_board_drop":
            at = _past(detail.get("at"), now)
            if (at and now - at <= 15 * M and detail.get("cause") in
                    ("rate_limited", "read_failed", "partial_response", "not_reread", "unmapped", "state_lost")):
                review("soccer_lines", "A recent drop in PrizePicks soccer lines needs review")
        elif code in ("daily_grading_incomplete", "daily_grading_held", "daily_report_unpublished"):
            if _d(jobs.get("grades-daily")).get("enabled") is True:
                if item["level"] == "page" and code != "daily_report_unpublished":
                    out["daily_check"] = Seen("wrong", out["daily_check"].age_s, "The daily report is incomplete or held", still=True)
                else:
                    review("daily_check", "The daily report is awaiting publication")
        elif detail.get("sport") in ("soccer", "tennis"):
            sport = detail["sport"]
            rid = f"{sport}_grades"
            row = _d(_d(doc.get("expansion_learning")).get(sport))
            if row.get("enabled") is not True:
                continue
            if code in ("expansion_history_partial", "expansion_learning_step_error"):
                review(rid, "Part of the history or grading run failed")
            elif (code == "expansion_forecasts_stale" and item["level"] == "page"
                  and row.get("forecasts_age_s") is None):
                # Only the service knows whether forecast publication is required.
                age = now - first.setdefault(f"missing_{sport}_forecasts", now)
                out[rid] = Seen("wrong" if age > BY_ID[rid].wrong_s else "look", age,
                                "No required forecast publication was found", still=True)


def _delivery_seen(job, worker, first, now):
    """A completed import process does not establish that every batch arrived.
    Keep the age of the oldest queued packet independent from worker liveness.
    Do not silently clear a fault if the queue probe disappears on a restart.
    """
    rid, missing = "newer_delivery", "history_delivery_unread"
    if job.get("enabled") is not True:
        return worker
    probe = _d(job.get("delivery"))
    stamp, oldest = _past(probe.get("at"), now), _past(probe.get("oldest_at"), now)
    count = probe.get("pending")
    if (stamp is None or probe.get("unread") is not False
            or type(count) is not int or not 0 <= count <= 1000
            or (count and (oldest is None or oldest > stamp + AHEAD_S))
            or (not count and probe.get("oldest_at") is not None)):
        unseen = _unseen(rid, now - first.setdefault(missing, now),
                         "Cannot verify the player history queue")
        if probe.get("unread") is True and unseen.level == "unknown":
            unseen = unseen._replace(level="look")
        return _worst((worker, unseen))
    first.pop(missing, None)
    if now - stamp > BY_ID[rid].look_s:
        stale = _unseen(rid, now - stamp, "The player history queue check is late")
        return _worst((worker, stale))
    if count:
        waiting = by_age(rid, max(0, now - oldest), f"Player history batches waiting: {count}")
        if waiting.level == "look":
            waiting = waiting._replace(still=True)
        return _worst((waiting, worker))
    return worker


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
    first = mem.setdefault("first", {})
    if not jobs:
        out["sports_checks"] = _unseen("sports_checks", now - mem.setdefault("sports_read", now), "No jobs in the report")
    else:
        mem["sports_read"] = now

    def missing(rid, name):
        key = "absent_" + name
        if _d(jobs.get(name)).get("enabled") in (True, False):
            first.pop(key, None)
            return None
        if not jobs:
            return UNKNOWN                       # sports_checks covers the unreadable job list
        return _unseen(rid, now - first.setdefault(key, now), f"Missing job: {name}")

    def job(rid, *names):
        """All enabled jobs must have succeeded, and a missing entry is not a disabled job."""
        got = []
        for name in names:
            absent = missing(rid, name)
            if absent:
                got.append(absent)
                continue
            age, note = _job_age(jobs, mem, name, now)
            if age is not None:
                got.append(_unseen(rid, age, f"{name}: {note}") if note else by_age(rid, age))
        out[rid] = _worst(got) if got else SWITCHED_OFF

    def saved(rid, stamp, name=None):
        """Use the persisted output. A worker can exit successfully without writing that output."""
        t = _past(stamp, now)
        if not name:
            out[rid] = by_age(rid, now - t) if t is not None else UNKNOWN
            return
        absent = missing(rid, name)
        if not absent and not jobs[name]["enabled"]:
            first.pop(rid, None)
            out[rid] = SWITCHED_OFF
            return
        if t is not None:
            first[rid] = t
            s = by_age(rid, now - t)
        else:
            s = _unseen(rid, now - first.setdefault(rid, now), "No finished report")
        out[rid] = _worst((s, absent)) if absent else s

    late = []
    for name, j in sorted(jobs.items()):
        every = _num(_d(j).get("every_s"))
        age = _job_age(jobs, mem, name, now)[0] if every else None
        if age is not None and age > (max(4 * every, 2 * H) if every < 6 * H else 2 * every + 6 * H):
            late.append((age, name))
    late.sort(reverse=True)
    out["jobs_behind"] = UNKNOWN if not jobs else Seen("wrong" if len(late) >= 5 else "look" if late else "good", None,
                                                       f"{len(late)} late: " + ", ".join(f"{n} {age_text(a)}" for a, n in late[:6]) if late else "")
    out["sports_restarted"] = _own_restarts(doc.get("restarts"), now)

    playing = {}                                        # are there games on this league's board? None = not known
    for lg in LEAGUES:
        b, rid = _d(builds.get(lg)), f"{lg}_board"
        fresh, counts, built = _d(b.get("freshness")), _d(b.get("counts")), mem.setdefault("built", {})
        games, rows, age = _num(counts.get("events")), _num(counts.get("markets")), _num(_d(fresh.get("snapshot")).get("age_s"))
        if age is not None:
            built[lg] = now - max(0.0, age)
        elif _past(built.get(lg), now) is not None:     # its report did not load: the board we knew goes on getting older
            age = max(0.0, now - built[lg])
        empty, thin = _without_lines(mem, lg, games, rows, _num(counts.get("offers")), now), rows is not None and rows < MIN_LINES
        playing[lg] = None if games is None or (empty and empty[0] == "wrong") else games > 0
        if empty and empty[0] == "wrong":
            out[rid] = Seen("wrong", age, empty[1])
        elif age is None:
            t = now - mem.setdefault("first", {}).setdefault(rid, now)
            out[rid] = by_age(rid, t, "No finished board seen yet") if t > BY_ID[rid].look_s else Seen("unknown", None, "No finished board seen yet")
        else:
            mem.setdefault("first", {}).pop(rid, None)
            out[rid] = by_age(rid, age, empty[1] if empty else "")
            if empty and empty[0] == "look" and out[rid].level != "wrong":
                out[rid] = Seen("look", age, empty[1], still=True)
            elif empty and out[rid].level == "good":
                out[rid] = Seen(empty[0], None if empty[0] == "off" else age, empty[1])
            elif games is None and out[rid].level == "good":        # its report did not load: young, but nobody knows whether anything is on it
                out[rid] = Seen("unknown", age)
        for bk in PICKEM:                               # the last time a line of this app was read; "the job ran" would hide a source it left out
            key, src = f"{lg}_{bk}", _d(_d(fresh.get("source")).get(bk))
            a, listed = _num(src.get("age_s")), mem.setdefault("listed", {})
            on = a is not None and _num(src.get("offers")) != 0
            if on:
                listed[key] = now - max(0.0, a)
            t = _past(listed.get(key), now)
            if playing[lg] is False:
                out[key] = NO_GAMES
            elif playing[lg] is None or not b:
                out[key] = UNKNOWN
            elif out[rid].level != "good":
                out[key] = Seen("unknown", None, "The board itself has no lines" if rows == 0 else "The board itself is old")
            elif on:
                out[key] = by_age(key, a)
                if thin and out[key].level == "wrong" and a < STAYS_S + H:  # hardly a line of anybody for the next games: it may have none yet
                    out[key] = out[key]._replace(level="look", still=True)
            elif t is not None and now - t < DAY and not thin:
                out[key] = by_age(key, now - t, "None of its lines is on the board any more")
                if out[key].level != "wrong":
                    out[key] = out[key]._replace(level="look", still=True)
            else:
                out[key] = Seen("off", None, "No lines listed")
            out[key] = _inventory_seen(doc, lg, bk, out[key], mem, now)
        saved(f"{lg}_grades", _d(_d(doc.get("forward_leagues")).get(lg)).get("ok_at"))

    for sport in ("soccer", "tennis"):
        job(f"{sport}_lines", f"{sport}-quotes")
        row = _d(_d(doc.get("expansion_learning")).get(sport))
        a = _num(row.get("forecasts_age_s"))
        out[f"{sport}_grades"] = SWITCHED_OFF if row and not row.get("enabled") else UNKNOWN if a is None else by_age(f"{sport}_grades", a)

    capture = doc.get("new_sports_capture")
    capture = [r for r in capture if isinstance(r, dict)] if isinstance(capture, list) else []
    for bk in PICKEM:
        out[f"newer_{bk}"] = _capture_seen(bk, capture, mem, now)
    job("newer_boards", "new-sports-member")
    job("newer_delivery", "new-sports-import")
    out["newer_delivery"] = _delivery_seen(_d(jobs.get("new-sports-import")), out["newer_delivery"], first, now)
    job("newer_grades", "new-sports-shadow")
    a = _num(_d(_d(_d(doc.get("prebuilt")).get("snapshots")).get("slips_pool")).get("age_s"))
    out["slip_list"] = UNKNOWN if a is None else by_age("slip_list", a)
    saved("daily_check", _d(doc.get("grades_daily")).get("last_run_at"))
    _upstream_alerts(out, doc, jobs, first, now)
    settled = _d(doc.get("settle_stages"))
    saved("sports_results", settled.get("at") if settled.get("finished") is not False else None, "settle")
    job("sports_slips", "picks-settle", "slips-settle")
    saved("results_page", _d(_d(doc.get("results_stages")).get("last_ok")).get("started_at"), "results-public")
    leagues = [lg for lg in LEAGUES if playing[lg] is not False]
    _books(out, doc, jobs, feeds, leagues, now)
    _sources(out, doc, jobs, leagues, mem, now)
    _stores(out, doc, feeds)
    return out


def _books(out, doc, jobs, feeds, leagues, now):
    worker, newest = _d(feeds.get("books_worker")), []
    quiet = _job_off(jobs, "books") if not _d(jobs.get("books")).get("enabled") else None if leagues else NO_GAMES
    for k in SPORTSBOOKS:
        rid, p = f"book_{k}", _d(_d(worker.get("providers")).get(k))
        got = {lg: max(0.0, now - t) for lg, t in ((lg, _past(_d(p.get("last_ok_by_league")).get(lg), now)) for lg in leagues) if t is not None}
        if got:
            newest.append(min(got.values()))
        if quiet or not p:
            out[rid] = quiet or UNKNOWN
        elif p.get("blocked"):
            out[rid] = Seen("refused", None, "This book refuses our reads")
        elif not got or min(got.values()) > 7 * DAY:
            out[rid] = Seen("off", None, "Not read")
        else:
            lg, age = max(got.items(), key=lambda x: x[1])
            hold = _ts(p.get("cooldown_until"))
            out[rid] = by_age(rid, age, "Waiting, as the book asked" if hold and hold > now else f"Oldest: {LEAGUES[lg]}" if age > H else "")
    out["books_all"] = quiet or (by_age("books_all", min(newest)) if newest else UNKNOWN)
    kalshi = _d(_d(_d(doc.get("kalshi_pacing")).get("props")).get("sports"))
    for lg in LEAGUES:
        rid, series, price = f"kalshi_{lg}", *(_past(_d(kalshi.get(lg)).get(k), now) for k in ("last_series_ok", "last_player_price"))
        t = max(series or 0, price or 0)
        out[rid] = _job_off(jobs, "ingest-kalshi") if not _d(jobs.get("ingest-kalshi")).get("enabled") else NO_GAMES if lg not in leagues \
            else by_age(rid, now - t) if t else UNKNOWN
        if out[rid].level not in ("good", "look"):
            continue
        coverage = _d(_d(kalshi.get(lg)).get("series_6h"))
        at, read, expected = _past(coverage.get("at"), now), coverage.get("read"), coverage.get("expected")
        if (at and now - at <= 15 * M and type(read) is int and type(expected) is int
                and 0 <= read < expected <= 64):
            out[rid] = Seen("look", now - t, f"{read} of {expected} market series refreshed in the past 6 hours")
        elif now - (series or 0) > BY_ID[rid].wrong_s:
            note = f"Latest successful market series read was {age_text(now - series)} ago" if series else "No successful market series read recorded"
            out[rid] = Seen("look", now - t, note)
    a = _num(_d(_d(feeds.get("platforms")).get("polymarket")).get("age_min"))
    out["polymarket"] = UNKNOWN if a is None else by_age("polymarket", a * 60)
    left = _num(_d(worker.get("lease")).get("expires_in_s"))
    out["books_lease"] = UNKNOWN if not worker or worker.get("error") else Seen(
        "look", None, "Held by a run that ended, and no run has taken over") if left is not None and left < -15 * M else Seen("good")


def _sources(out, doc, jobs, leagues, mem, now):
    """Reads without a job of their own. The collector writes down how each source's last try went (sports/worker.py, OUTCOMES), so one that
    fails while its neighbours go on is seen here. A failed try keeps the time of the last good one. Notes much older than the collector's
    last good run are not being written any more (SPORTS_INGEST_ISOLATE=0): nothing is known then."""
    kept, on, notes = mem.setdefault("reads", {}), [lg for lg in leagues if _d(jobs.get(f"ingest-{lg}")).get("enabled")], {}
    for lg in on:
        tries = _d(_d(doc.get("ingest_sources")).get(lg))
        wrote = max((t for t in (_past(_d(r).get("at"), now) for r in tries.values()) if t is not None), default=None)
        if wrote is not None and (_past(jobs[f"ingest-{lg}"].get("last_ok_at"), now) or 0) - wrote < H:
            notes[lg] = tries
    for rid in ("injuries", "polymarket"):
        ages = {}
        for lg, tries in notes.items():
            r, key = _d(tries.get(rid)), f"{lg}_{rid}"
            t = _past(r.get("at"), now)
            if t is not None and (r.get("ok") is not False or key not in kept):         # no good one seen yet: from the first try on
                kept[key] = t
            if key in kept:
                ages[lg] = max(0.0, now - kept[key])
        if ages:
            lg, age = max(ages.items(), key=lambda x: x[1])
            out[rid] = by_age(rid, age, f"Oldest: {LEAGUES[lg]}" if age > H else "")
        elif rid not in out:
            out[rid] = NO_GAMES if not leagues else UNKNOWN if on else _job_off(jobs, *(f"ingest-{lg}" for lg in leagues))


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


def _coverage(facts, mem, up_s, now):
    results = {}
    facts = _d(facts)
    if facts.get("coverage") is False:
        results.update({f"coverage_{s}": SWITCHED_OFF for s in member_coverage.SPORTS})
    elif "coverage" in facts:
        checks = mem.setdefault("member_boards", {})
        for sport in member_coverage.SPORTS:
            try:
                level, detail, pending = member_coverage.assess(
                    sport, _d(facts["coverage"]).get(sport), checks.setdefault(sport, {}), now, up_s)
                level, detail, pending = publication_watch.judge(
                    sport, _d(facts["coverage"]).get(sport), mem, now, level, detail, pending, CLEAR_S[0],
                    read_until=facts.get("coverage_read_until"))
                results["coverage_" + sport] = Seen(level, None, detail, still=pending)
                _quiet(lambda: member_coverage.note_losses(_d(facts["coverage"]).get(sport), checks[sport], now))
            except Exception:                     # one broken board cannot hide the other thirteen
                results["coverage_" + sport] = Seen("wrong", None, "The board totals could not be checked", still=True)
    if "map_coverage" in facts:
        detail = _d(facts["map_coverage"])
        at = _num(detail.get("at"))
        level = detail.get("level")
        if level == "off":
            results["cs2_map_data"] = SWITCHED_OFF
            results["cs2_map_source"] = SWITCHED_OFF
        elif (not at or not -90 <= now - at <= 40 * M or level not in ("good", "look", "wrong") or
              detail.get("truncated") or _d(facts.get("walkovers")).get("state") == "unread"):
            blind = mem.setdefault("map_unread", now)
            results["cs2_map_data"] = Seen("wrong" if now - blind >= 20 * M else "unknown", None,
                                             "Waiting for a complete map and forfeit check", still=True)
        else:
            mem.pop("map_unread", None)
            results["cs2_map_data"] = Seen(level, _num(detail.get("oldest_s")), detail.get("note") or "",
                                             still=level != "good")
            archive = _d(detail.get("archive"))
            source_level = archive.get("level")
            if source_level in ("good", "look", "wrong"):
                mem.pop("archive_unread", None)
                results["cs2_map_source"] = Seen(source_level, None, archive.get("note") or "",
                                                 still=source_level != "good")
            else:
                first = mem.setdefault("archive_unread", now)
                results["cs2_map_source"] = Seen("wrong" if now - first >= 40 * M else "unknown", None,
                                                 "Waiting for the map archive", still=True)
    return results


def _dota_fit_note(report, coverage, now, up_s):
    """A forecast pass can succeed on an old bundle while training keeps failing."""
    if report is None:
        return ""  # this process does not supervise Dota training
    fit, last = _d(report.get("fit")), _d(report.get("last"))
    board = _d(_d(coverage).get("dota"))
    board_at = _past(board.get("at"), now)
    active = (board.get("state") == "read" and board_at and now - board_at <= 3 * LOOK_S
              and (_num(_d(board.get("counts")).get("listed")) or 0) > 0)
    finished = _past(last.get("finished_at"), now)
    books = _d(last.get("listed"))
    reads = [_past(_d(b).get("read_at"), now) for b in books.values()]
    fresh = [at and now - at <= 40 * M for at in reads]
    empty = bool(books) and all(fresh) and all(type(_d(b).get("offers")) is int and b["offers"] == 0
                                              for b in books.values())
    idle = last.get("idle") is True and (not books or any(fresh))
    quiet = (not active and finished and now - finished <= 40 * M and not last.get("failed")
             and not last.get("refused") and (idle or empty))
    state = fit.get("state")
    started = _past(fit.get("started_at"), now)
    if state == "running" and started:
        # Allow the 25-minute worker limit and one observation interval.
        elapsed = now - started
        return "" if quiet or elapsed <= 30 * M else f"Training has not finished in {age_text(elapsed)}"
    backoff = _d(last.get("fit_backoff"))
    failures = fit.get("failures", backoff.get("failures"))
    failures = failures if type(failures) is int and 0 <= failures <= 1_000_000 else 0
    reason = fit.get("reason", backoff.get("reason"))
    failed = _past(fit.get("failed_at"), now)
    saved = _past(_d(report.get("bundle")).get("fit_at"), now)
    if not saved and state == "ok":
        saved = _past(fit.get("ok_at"), now)
    wait = _num(backoff.get("wait_s"))
    waiting = (wait and 0 < wait <= DAY and failed and failed + wait > now
               and backoff.get("failures") == failures and backoff.get("reason", reason) == reason)
    # A fresh, empty slate excuses old model timestamps. A confirmed failed
    # attempt still in enforced backoff remains visible privately until retry.
    if quiet and not (state == "failed" and failures and reason and reason != "memory_admission"
                      and waiting and backoff.get("reason") == reason):
        return ""
    notes = []
    if ((state == "failed" or (not state and (failed or backoff)))
            and (failures or reason != "memory_admission")
            and not (failed and saved and saved > failed)):
        notes.append(f"{failures} consecutive training failures" if failures > 1 else "Training failed")
        if reason in ("interrupted", "pass_timeout_kill", "pass_exit_71"):
            notes.append({"interrupted":"Last run interrupted", "pass_timeout_kill":"Last run timed out",
                          "pass_exit_71":"Last run stopped at the memory limit"}[reason])
        if waiting:
            notes.append(f"Retry eligible in {age_text(failed + wait - now)}")
    if quiet:
        return ". ".join(notes)
    # Two six-hour fit cycles allow for the ordinary heavy-job queue and
    # memory admission. A fresh pass or new listing cannot reset this clock.
    if saved and now - saved > 12 * H:
        notes.append(f"Last saved training run {age_text(now - saved)} ago")
    elif not saved and up_s >= GRACE_S and not notes:
        notes.append("Cannot verify the last training time")
    return ". ".join(notes)


def judge(facts, state, now):
    """{row id: Seen} for every row of RULES. facts: what gather() read. Pure apart from state["mem"]."""
    up_s, mem, prev, cur = facts.get("up_s") or 0.0, state["mem"], state["counts"], _d(facts.get("counts"))
    seen = {**_part(read_checks, facts.get("checks"), mem, now, up_s), **_part(read_apps, facts.get("apps"), mem, now, up_s),
            **_part(read_site_jobs, facts.get("jobs"), mem, now, up_s)}
    # The existing model-jobs row is owner-only. Keep source warnings too.
    training = _quiet(lambda: _dota_fit_note(facts.get("dota_fit"), facts.get("coverage"), now, up_s),
                      "Cannot verify Dota training")
    if training:
        current = seen.get("dota_model", UNKNOWN)
        seen["dota_model"] = Seen("look", current.age_s, ". ".join(filter(None, (current.note, training))))
    # Keep the public feed messages unchanged. Only the owner sees the stage counts.
    for book in ("underdog", "prizepicks"):
        rid, key = "cs2_" + book, "line_gap_" + book
        cur_feed = seen.get(rid, UNKNOWN)
        if cur_feed.level != "good" or cur_feed.note:
            continue                         # stale or failed reads and a whole-board loss retain their existing treatment
        history = mem.setdefault("site", {})
        report = _d(facts.get("cs2_lines")).get(book)
        if not report or not facts.get("checks_new"):
            if key in history:
                seen[rid] = UNKNOWN           # a failed observation cannot resolve a known gap
            continue
        stamp, lost, detail, waiting = report
        level = "look" if waiting else "good"
        if lost:
            level = "unknown" if stamp <= history.get(key, 0) else "wrong"
            if level == "wrong":             # a second look at one read cannot confirm a drop
                history[key] = stamp
        elif waiting and key in history:
            level = "unknown"                # a delayed build is not evidence of recovery
        else:
            history.pop(key, None)
        seen[rid] = Seen(level, cur_feed.age_s, detail)
    if facts.get("sports"):
        seen.update(_part(read_sports_doc, facts.get("ops"), mem, now, facts.get("sports_up")))
        seen["sports_errors"] = errors_seen(prev.get("sports"), cur.get("sports"))
    else:
        seen.update({r.id: Seen("off", None, "No sports service here") for r in RULES if r.side == _S or r.id in ("sports_down", "sports_checks")})
    seen["web_errors"] = errors_seen(prev.get("site"), cur.get("site"), facts.get("failing") or "")
    seen["web_refused"] = _part(read_away, facts.get("people"), mem, now)
    seen["site_slow"] = _part(read_pace, {"pulses": facts.get("pulses"), "before": prev.get("pace_before"), "after": cur.get("pace")}, now)
    seen["self_check"] = _part(read_audit, facts.get("audit"), now, mem)
    seen["reported_review"] = _part(read_reports, facts.get("reports"), now)
    o = _past(state.get("outside_at"), now)
    seen["outside_look"] = by_age("outside_look", max(0.0, now - o), "Anybody can read it, so this is no proof that GitHub did") if o \
        else Seen("unknown" if up_s < GRACE_S else "look", None, "Not seen yet")
    seen["site_memory"] = _part(read_memory, facts.get("memory"), now, "site_memory" in state["open"])
    seen["site_restarted"] = read_restarts(state, now)
    seen.update(_part(_coverage, facts, mem, up_s, now))
    return {r.id: seen.get(r.id, UNKNOWN) for r in RULES}


# --------------------------------------------------------------------------------------------------------- what is wrong, and since when

def fresh_state():
    return {"version": VERSION, "looked_at": None, "looks": 0, "open": {}, "told": {}, "ended": {}, "mem": {}, "counts": {}, "repairs": {}, "log": [],
            "outside_at": None, "seen": {}, "boot": {}, "restarts": []}


def _told(state, rid, now):
    """When this row was told within a day (a row of something that happens: when it did)."""
    return [t for t in state["told"].get(rid) or [] if now - t < DAY]


def _ends(s):
    """(how a problem the owner knows about ends with this reading, how long the reading has to last; None = see CLEAR_S), or None: it goes
    on. "Over" is never said of a row that only has nothing to say any more."""
    if s.level in ("good", "look") or s in (SWITCHED_OFF, NO_GAMES):
        return "over", None
    return ("refused", CLEAR_S[0]) if s.level == "refused" else ("off", DAY) if s.level == "off" else None


def _effect(rid, rows):
    """Is this row only the effect of a bigger problem that is there as well? Then the bigger one is told, once."""
    if rid in PARENTS:
        return False
    return ((BY_ID[rid].side == _S or rid == "sports_checks") and any(x in rows for x in PARENTS)) or (rid.startswith("book_") and "books_all" in rows)


def _recoveries(state, now):
    """Bounded confirmed and closed incidents. Never retain a private observation here."""
    saved = _d(state["mem"].get("coverage_recovered"))
    out = {}
    for key in sorted(COVERAGE_ROWS):
        pairs = saved.get(key)
        if not isinstance(pairs, list):
            continue
        for pair in pairs[-RECENT_PER_SPORT:]:
            if (isinstance(pair, list) and len(pair) == 2 and all(type(t) in (int, float) for t in pair)
                    and 0 < pair[0] < pair[1] <= now and now - pair[0] < DAY
                    and pair[1] - pair[0] >= CLEAR_S[0]):
                out.setdefault(key, []).append(pair)
    return out


def update(state, seen, now, repairs=False):
    """One look folded into the record. -> [(kind, row id)] with kind "wrong" (the owner is told), "over", "refused" or "off"."""
    events, rows = [], state["open"]
    recovered = _recoveries(state, now)
    for rid, s in seen.items():
        r, p = BY_ID[rid], rows.get(rid)
        if s.level == "unknown":
            if p and p.get("good"):
                p["good"] = None                        # recovery needs consecutive good observations
            continue                                    # not read: a problem neither starts nor ends
        empty = rid in COVERAGE_ROWS and s == _EMPTY_BOARD
        if p and rid in COVERAGE_ROWS:
            if empty:
                p["empty_read"] = now
            else:
                p.pop("empty_read", None)
        if s.level == "wrong":
            if p is None:
                past = s.age_s - r.wrong_s if s.age_s is not None and r.wrong_s is not None else 0
                p = rows[rid] = {"first": now, "since": now - max(0, past), "told": None}
            p["good"], p["read"] = None, now
        elif p is not None and s.still and p["told"] is not None:
            p["good"], p["read"] = None, now            # no better: it goes on
        elif p is not None:
            how, wait = _ends(NO_GAMES if empty else s)
            if p.get("how") != how:                     # another ending than at the last look: it has to last as well
                p["good"], p["how"] = None, how
            p["good"] = p.get("good") or now
            if wait is None:
                wait = CLEAR_S[0 if r.once else min(max(len(_told(state, rid, now)), 1), len(CLEAR_S)) - 1]
            if p["told"] is None:
                del rows[rid]                           # nobody was told: nothing to take back
            elif now - p["good"] >= wait:
                del rows[rid]
                events.append((how, rid))
                if (rid in COVERAGE_ROWS and how == "over" and s.level in ("good", "look")
                        and p["told"] and 0 <= now - p["told"] < DAY):
                    # One outage can be caught during publication and again
                    # by a scheduled check. Report the overlapping span once.
                    start = p["told"]
                    spans = list(recovered.get(rid, ()))
                    while spans and spans[-1][1] >= start:
                        start = min(start, spans.pop()[0])
                    recovered[rid] = [*spans, [start, now]][-RECENT_PER_SPORT:]
                if how != "over":                       # the closing message says so, for as long as GitHub may need to fetch it
                    state["ended"][rid] = [how, now]
        if s.level not in ("refused", "off"):
            state["ended"].pop(rid, None)
    held = {rid for k, r in state["repairs"].items() if repairs and k in HELPS and now - max(r["times"], default=0) < REPAIR_HOLD_S for rid in HELPS[k]}
    for rid, p in rows.items():
        r, s = BY_ID[rid], seen.get(rid, UNKNOWN)
        if not r.wrong or rid in held or _effect(rid, rows) or s.level != "wrong":
            continue                                    # told only on a look that read it as wrong once more, never on time alone
        if r.once and s.times:                          # each time it happens is news, whether the last one is over or not
            if p["told"] is None or s.times[-1] > max(state["told"].get(rid) or [0]):
                p["told"], state["told"][rid] = now, list(s.times)
                events.append(("wrong", rid))
        elif p["told"] is None and now - p["first"] >= r.wait_s:
            p["told"], state["told"][rid] = now, [*_told(state, rid, now), now]
            events.append(("wrong", rid))
    state["told"] = {k: v for k, v in ((k, _told(state, k, now)) for k in state["told"]) if v}
    state["ended"] = {k: v for k, v in state["ended"].items() if now - v[1] < 7 * DAY}
    if recovered:
        state["mem"]["coverage_recovered"] = recovered
    else:
        state["mem"].pop("coverage_recovered", None)
    return events


def forget_future(st, now):
    """Times from a clock that was wrong would keep a row green, or a repair away, until that hour came. What was last seen is forgotten, what
    has begun counts from now. Done when the record is loaded and at every look."""
    was = lambda t: _past(t, now) is not None           # noqa: E731
    st["told"] = {k: [t for t in v if was(t)] for k, v in st["told"].items() if isinstance(v, list)}
    st["ended"] = {k: v for k, v in st["ended"].items() if isinstance(v, list) and len(v) == 2 and was(v[1])}
    st["restarts"] = [t for t in st["restarts"] if was(t)]
    st["repairs"] = {k: {"times": [t for t in _d(r).get("times") or [] if was(t)]} for k, r in st["repairs"].items()}
    for k in ("looked_at", "outside_at"):
        st[k] = _past(st[k], now)
    for p in st["open"].values():
        if "empty_read" in p and not 0 < (_num(p["empty_read"]) or 0) <= now:
            p.pop("empty_read")
        for k in ("first", "since", "told", "good", "read"):
            if _num(p.get(k)) is not None:
                p[k] = min(p[k], now)
    mem = st["mem"]
    if "coverage_recovered" in mem:
        mem["coverage_recovered"] = _recoveries(st, now)
    for part in ("site", "ok", "first", "built", "listed", "reads"):
        if part in mem:
            mem[part] = {k: t for k, t in _d(mem[part]).items() if was(t)}
    if "had" in mem:
        mem["had"] = {k: v for k, v in _d(mem["had"]).items() if isinstance(v, list) and len(v) == 2 and was(v[0]) and _num(v[1]) is not None}
    if "served" in mem and not (isinstance(mem["served"], list) and len(mem["served"]) == 2 and was(mem["served"][0]) and _num(mem["served"][1]) is not None):
        del mem["served"]
    if "old_open" in mem:
        mem["old_open"] = {k: n for k, n in _d(mem["old_open"]).items() if str(k).isdigit() and _num(n) is not None}
    if "sports_read" in mem and not was(mem["sports_read"]):
        del mem["sports_read"]
    if "map_unread" in mem and not was(mem["map_unread"]):
        del mem["map_unread"]
    if "archive_unread" in mem and not was(mem["archive_unread"]):
        del mem["archive_unread"]
    for evidence in _d(mem.get("member_boards")).values():
        if not isinstance(evidence, dict):
            continue
        for timer in ("blind", "price_loss"):
            if timer in evidence:
                evidence[timer] = _past(evidence[timer], now) or now
        for key in ("observed", "empty", "loss"):
            if key in evidence:
                evidence[key] = {k: v for k, v in _d(evidence[key]).items() if k in PICKEM and was(v)}
    return st


# ------------------------------------------------------------------------------------------------------------------------ repairs

WORKERS = {"lol_worker": "lol_grades", "dota_worker": "dota_grades"}
HELPS = {"lol_worker": ("lol_grades", "lol_underdog", "lol_prizepicks", "lol_results"), "dota_worker": ("dota_grades",),
         "cs2_results": ("cs2_results",)}                # rows that a repair may bring back: their message waits for it
TURNS = {"lol_worker": "lol-lpf1", "dota_worker": "dota-pass"}      # the helper job that makes its grades: one runs at a time (membudget.take_turn)
WHY = {"silent": "had not reported for 15 minutes", "idle": "was running, but its grades were not being refreshed"}


def due_repairs(seen, state, now, up_s, running):
    """[(row id, why)] this look asks for. running: {row id: seconds that worker has been up, None = not running}.
    Every one needs the same trouble on this look and on the one before, and still getting older."""
    done = [t for r in state["repairs"].values() for t in r["times"] if now - t < DAY]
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


def _spared(srv, rid, why):
    """Why this repair is not done after all, or None. A worker that reported again a moment ago does not hang. One that only waits for free
    memory is not helped by ending it, a fresh one would need more: the LoL worker says so in "room", the Dota worker by the check it makes
    before every pass ("admission"), and the pass by the one it makes itself. Nor is one that waits for its turn behind another helper job: a
    fresh one would wait from the beginning. And the job that makes the grades is ended by its own time limit when it hangs, never from here.
    Not a repair, so it uses up none and holds no message back."""
    if rid not in WORKERS:
        return None
    name, report = BY_ID[rid].name, _worker(srv, rid)[1]
    if why == "silent":
        fresh = _quiet(lambda: time.time() - report.stat().st_mtime < SILENT_S, False)
        return f"{name}: reported again just before the repair, so nothing was done" if fresh else None
    doc = _d(_quiet(lambda: json.loads(report.read_text(encoding="utf-8"))))
    waits = (_d(doc.get("room")).get("since") or _d(_d(doc.get("worker")).get("admission")).get("allowed") is False
             or _d(doc.get("last_pass")).get("refused") == "memory_admission")
    if waits:
        return f"{name}: waits until the server has memory free, so nothing was done"
    import membudget
    job = _d(_d(_quiet(membudget.jobs)).get(TURNS[rid])).get("state")
    return {"waiting": f"{name}: waits for its turn behind another job, so nothing was done",
            "running": f"{name}: its grades are being made right now, so nothing was done"}.get(job)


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
        ended = end_worker(_worker(srv, rid)[0].get("proc"))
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
        _MEM.update(state=None, public=None, thread=None, error=None, checks=None, checks_next=0.0, checks_took=None, outside_at=None, sides={},
                    pulses=deque(maxlen=10), people=None, spared={})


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


def _loaded(doc, now=None):
    """The record as saved, or as much of it as makes sense."""
    st = fresh_state()
    for k, v in _d(doc).items():
        if k in st and (st[k] is None or isinstance(v, type(st[k]))):
            st[k] = v
    st["open"] = {k: {"told": None, **p} for k, p in st["open"].items() if k in BY_ID and isinstance(p, dict) and _num(p.get("first")) and _num(p.get("since"))}
    st["log"] = [e for e in st["log"] if isinstance(e, dict)][-KEEP_LOG:]
    forget_future(st, time.time() if now is None else now)
    st["restarts"].sort()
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
    tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")        # two processes (a release) never write into one file
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(raw, encoding="utf-8")
        os.replace(tmp, p)
        return True
    except OSError:                                     # a full disk: it goes on from memory
        _quiet(tmp.unlink)
        return False


def _sweep():
    """Half-written copies of a process that was ended while it saved."""
    p = path()
    for x in _quiet(lambda: list(p.parent.glob(p.name + ".*.tmp")), []):
        if _quiet(lambda: time.time() - x.stat().st_mtime > H, False):
            _quiet(x.unlink)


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

def _checking_empty(st, rid, p):
    # An unread check resets the clear timer. Keep an existing issue open,
    # without sending a fresh loss alert solely because of that unread check.
    at, last = _num(p.get("empty_read")), _num(st["looked_at"])
    return (at and last and 0 <= last - at < member_coverage.SHIFT_S
            and isinstance(st["seen"].get(rid), list) and st["seen"][rid][:1] == ["unknown"])


def _publish():
    """What public() answers from, made once a look: (last look, {row id: its words, since when, last told, every time it was told, last read
    as wrong (None = not known, or only something that happened once)},
    ids that are watched, how rows ended that are not fine again). The rows of one neutral sentence are one thing here. It has lasted since
    the first row that is wrong right now. A row that was read as fine again and only waits to be over, and something that happened once,
    last no longer: when there is nothing else, the newest of them counts (Dec 25: a restart was told as "for 23 min", the age of a memory
    alarm that had been fine for four minutes)."""
    st, wrong, watching, going, past = _MEM["state"], {}, [], {}, {}
    for r in RULES:
        p, rid = _d(st["open"].get(r.id)), OUTSIDE.get(r.id, r.id)
        if p and p.get("told") and r.id in COVERAGE_ROWS and (p.get("good") or _checking_empty(st, r.id, p)):
            # Both old and new outside jobs keep an existing issue open, but
            # must not start a current-loss message after good reads resume.
            watching.append(rid)
        elif p and p.get("told"):
            times = sorted(t for k in BEHIND.get(rid, (r.id,)) for t in st["told"].get(k) or [])
            if r.once:
                past.setdefault(rid, []).append(max(st["told"].get(r.id) or [p["since"]]))
            else:
                (past if p.get("good") else going).setdefault(rid, []).append(p["since"])
            since = min(going[rid]) if rid in going else max(past[rid])
            told, read = wrong[rid][2::2] if rid in wrong else (0, None)
            read = max(read or 0, 0 if r.once else _num(p.get("read")) or 0) or None
            wrong[rid] = (NEUTRAL.get(rid) or r.wrong, since, max(told, p["told"]), times, read)
        elif p and r.wrong and rid not in watching:
            watching.append(rid)
        elif rid.startswith("coverage_") and isinstance(st["seen"].get(rid), list) and st["seen"][rid][:1] == ["unknown"]:
            # A missing state file must not close an existing outside issue.
            # Hold it without opening a new one until this board can be checked.
            watching.append(rid)
    resolved = {k: tuple(map(tuple, v)) for k, v in _recoveries(st, st["looked_at"] or 0).items()
                if k not in st["open"] and k not in watching and k not in st["ended"]
                and isinstance(st["seen"].get(k), list) and st["seen"][k][:1] in (["good"], ["look"])}
    _MEM["public"] = (st["looked_at"], wrong, tuple(watching),
                      {k: v[0] for k, v in st["ended"].items() if k not in OUTSIDE}, resolved)


def public(up_s=None, now=None):
    """GET /health/watch: safe for anyone. Fixed sentences from RULES and NEUTRAL, how long, and when the last look was. No notes, no numbers
    from inside, no uptime, no addresses, no error text. Answered from memory: it never waits for a look or for the disk.
    wrong = due to be told (last_s = since it was last told, times = how often within a day, read_s = since a look last read it as wrong: a
    record from before a restart may still name what was over by then); watching = pending confirmation or recovery;
    recovered = previously confirmed coverage checks, now cleared; ended = closed although it is not fine again;
    starting = a new process that has not looked yet."""
    if not enabled():
        return {"on": False}
    if _MEM["public"] is None:
        state()
    looked, wrong, watching, ended, resolved = _MEM["public"]
    now = time.time() if now is None else now
    ago = lambda t: max(0, round(now - t))              # noqa: E731
    recovered = [{"id": k, "day": _iso(end)[:10], "confirmed_s": ago(begin), "closed_s": ago(end)}
                 for k, events in resolved.items() for begin, end in events if end <= now and now - begin < DAY]
    return {"on": True, "repairs": repairs_on(), "looked_at": _iso(looked), "look_age_s": None if looked is None else ago(looked),
            "starting": up_s is not None and up_s < YOUNG_S and (looked is None or now - looked > up_s), "state": "wrong" if wrong else "ok",
            "wrong": [{"id": i, "text": text, "for_s": ago(since), "last_s": ago(told), "times": sum(now - t < DAY for t in times) or 1,
               "read_s": None if read is None else ago(read)} for i, (text, since, told, times, read) in wrong.items()],
            "watching": list(watching), "ended": dict(ended), **({"recovered": recovered} if recovered else {})}


def note_outside(now=None):
    """Somebody has just read public() at the address GitHub's look uses; written into the record at the next look. Anybody can, so this
    is no proof that GitHub did, and nothing says "you were told" because of it."""
    _MEM["outside_at"] = time.time() if now is None else now


def answered(who, code):
    """server.Handler.send(): one answer to an /api/ call of a browser that carries our sign-in. Kept until the next look as one number per
    person, never the sign-in itself. Costs a set.add; counts nothing until the watch runs."""
    box = _MEM["people"]
    if box is not None:
        away = box[code in (401, 403, 429)]
        if len(away) < PEOPLE_MAX:
            away.add(hash(who))


def _people():
    """{"all", "away"} people since the last call, None the first time: from then on they are counted."""
    box, _MEM["people"] = _MEM["people"], (set(), set())
    return None if box is None else {"all": len(box[0] | box[1]), "away": len(box[1] - box[0])}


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
    return {**public(up_s, now), "up_s": None if up_s is None else max(0, round(up_s)), "version": VERSION, "every_s": LOOK_S,
            "looks": st["looks"], "running": bool(t and t.is_alive()),
            "member_coverage": member_coverage.status() if _on("SCOUT_MEMBER_COVERAGE", None) else {},
            "lost_lines": {s: m["lost_lines"] for s, m in _d(st["mem"].get("member_boards")).items() if _d(m).get("lost_lines")}
            if member_coverage.names_on() else {},
            "map_coverage": _map_status(), "walkovers": _walkovers(),
            "last_error": _MEM["error"], "checks_took_s": _MEM["checks_took"], "outside_look_at": _iso(_MEM["outside_at"] or st["outside_at"]),
            "open": {k: {**p, "text": BY_ID[k].wrong or BY_ID[k].name, "effect": _effect(k, st["open"])} for k, p in st["open"].items()}, "log": st["log"][::-1], "rows": rows}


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


def _counts(stats, ops, now, routes=None):
    """Answers so far, per service, and the bad ones among them (pace: of the /api/ answers those over 1.5 s), with the start of the count
    (a restart starts it over). routes: cpumap.ROUTES, which counts every answer whether its page is switched on or not."""
    out = {}
    if _num(_d(stats).get("since")):
        out["site"] = {"since": round(stats["since"]), "requests": int(stats.get("requests") or 0), "errors": int(stats.get("errors_5xx") or 0)}
        rows = [v for k, v in list(_d(routes).items()) if " /api/" in k]
        out["pace"] = {"since": out["site"]["since"], "requests": sum(v[0] for v in rows), "errors": sum(v[3] for v in rows)}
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


def _audit():
    """The self-check's last runs, for read_audit()."""
    import self_audit
    st = _d(self_audit.status())
    if type(st.get("enabled")) is not bool:
        return None
    doc = {"on": st["enabled"], "at": st.get("last_run_at"), "held": st.get("held"),
           "unread": [list(_d(h).get("unread") or ()) for h in reversed((st.get("history") or [])[-2:])]}
    if st.get("rounds"):
        doc.update(rounds={lg: n for lg, n in _d(st["rounds"]).items() if lg in LEAGUES and type(n) is int}, round_runs=int(st["round_runs"]))
    if not doc["on"] or _ts(doc["at"]) is None:
        if st.get("overdue") is True:
            doc["overdue"] = True
        return doc
    # The last run has details the short history omits. Never copy a card
    # example, provider message or player key to the watch record.
    run = _d(st.get("last"))
    if not run:
        return doc
    if _ts(run.get("at")) != _ts(doc["at"]):
        doc["findings"] = (False, True, "The audit summary and details are from different runs")
        return doc

    def count(record, key):
        n = record.get(key)
        return n if type(n) is int and 0 < n <= 1_000_000 else 0

    cards = [_d(_d(run.get("cards")).get(sport)) for sport in ("nba", "nfl")]
    leaks = sum(count(c, "ladder_leak") for c in cards)
    outside = sum(count(c, "outside_validated_population") for c in cards)
    # "left": what no run of this round has read yet. The next run starts there. Without it (rounds off) every card of a run counts.
    unread = sum(max(count(c, "left" if "left" in c else "unread"), count(c, "failed")) for c in cards)
    dota = count(_d(_d(_d(run.get("sports")).get("dota")).get("counts")), "dota_fail")
    health = run.get("health") or []
    details = [f"{n} {label}" for n, label in (
        (leaks, "withheld probabilities shown"), (outside, "outside the validated population"),
        (unread, "cards not verified"), (dota, "Dota checks failed"),
        (len(health) if isinstance(health, list) else 1, "service checks flagged")) if n]
    if details:
        incomplete = bool(unread or (isinstance(health, list) and
                          any(k in ("nba_cards_unread", "nfl_cards_unread") for k in health[:128])))
        doc["findings"] = (bool(leaks or outside), incomplete, ", ".join(details))
    elif run.get("clean") is False and not doc["held"] and not run.get("unread") and not any(doc["unread"]):
        doc["findings"] = (False, True, "The last audit reported a failure without a breakdown")
    return doc


def _reports():
    import reviews
    return reviews.waiting_reports()


def _routes():
    import cpumap
    return cpumap.ROUTES


def pulse(srv):
    """The site's smallest answer, asked for at its own front door: it waits for its turn like every visitor's request. Kept: how long it
    took. No answer in PULSE_WAIT_S counts as that long; nobody listening (a start, an end) counts as nothing."""
    port, t0 = _num(getattr(srv, "PORT", None)), time.monotonic()
    if port:
        try:
            c = http.client.HTTPConnection("127.0.0.1", int(port), timeout=PULSE_WAIT_S)
            try:
                c.request("GET", "/health/watch", headers={"User-Agent": "site watch"})
                c.getresponse().read(100_000)
            finally:
                c.close()
        except TimeoutError:
            pass
        except (OSError, http.client.HTTPException):
            return
        took = time.monotonic() - t0
        _MEM["pulses"].append((time.time(), min(took, PULSE_WAIT_S)))
        if took > orderly_stop.ASK_S:
            orderly_stop.stumbled()


def _site_jobs():
    """{row id: (switched on, last good run)} from modules this process has loaded; never imports one."""
    alerts, potd = sys.modules.get("workspace_alerts"), sys.modules.get("potd")
    return {"member_alerts": (bool(alerts.configured()), alerts._STATUS.get("checked_at")) if alerts else None,
            "potd": (bool(potd.enabled()), potd.STATUS.get("last_at")) if potd else None}


def _memory():
    """The newest one-minute samples of membudget (the ones /admin/memprof.json shows) and the container's limit."""
    import membudget
    last = [membudget.HISTORY[-k] for k in range(min(12, len(membudget.HISTORY)), 0, -1)]
    return {"limit_mb": membudget.process_memory().get("container_limit_mb"),
            "samples": [(_ts(s.get("t")), s.get("held", s.get("anon"))) for s in last]}


def _failing(srv, since):
    """The path most of the recent failed answers were on (shown to the owner only)."""
    got = Counter(e.get("path") for e in list(getattr(srv, "RECENT_5XX", ())) if (_ts(e.get("at")) or 0) >= since)
    return str(got.most_common(1)[0][0])[:60] if got else ""


def _map_status():
    return _quiet(lambda: sys.modules["cs2_hs_coverage"].status(), {})


def _walkovers():
    return _quiet(lambda: sys.modules["cs2_walkover"].STATUS, {})


def _board_totals(now, wait=45.0):
    if not _on("SCOUT_MEMBER_COVERAGE", None):
        return False
    # A previous scan can finish after its deadline. Its source clocks and
    # prices belong to that old look. Drain it before asking for today's
    # evidence, sharing a single wait budget and never running two scans.
    side = _side("member-coverage")
    if side.thread is not None:
        started = time.monotonic()
        side.read(None, wait)
        wait -= time.monotonic() - started
        if side.thread is not None or wait <= 0:
            return {}
    return side.read(lambda: member_coverage.collect(now), wait).get("value", {})


def _dota_fit_report():
    """Read only small worker receipts. Never open a model, journal or database."""
    worker = sys.modules.get("dota_forecast_worker")
    if worker is None or not worker.enabled():
        return None
    root = worker.cap.journal_dir()
    def small(path, limit=4096):
        try:
            with path.open("rb") as stream:
                data = stream.read(limit + 1)
            return _d(json.loads(data)) if len(data) <= limit else {}
        except (OSError, ValueError, RecursionError):
            return {}
    status = small(root / "status.json", 65536)
    fit = small(root / "cache" / "fit_state.json")
    if fit.get("state") not in ("ok", "failed", "running") and not fit.get("failed_at"):
        fit = status.get("fit_state")
    return {"last": status.get("last_pass"), "fit": fit,
            "bundle": small(root / "cache" / "bundle_current.json")}


def gather(srv, now):
    """Read everything one look needs. Never raises, no read of a feed or a book of its own, waits at most about two minutes."""
    began = time.monotonic()
    stats = getattr(srv, "STATS", None) or {}
    before = _MEM["checks"]
    checks = _read_checks_doc(srv, now)
    sports = bool((os.environ.get("SPORTS_API_BASE") or "").strip())           # a dev checkout has no sports service to watch
    ops, up = _side("sports").read(lambda: read_sports(srv), 3 * HTTP_S).get("value", (None, False)) if sports else (None, None)

    def apps():
        import book_providers
        return book_providers.health(now)
    return {"up_s": max(0.0, now - (_num(stats.get("since")) or now)), "checks": checks, "checks_new": checks is not before, "sports": sports, "ops": ops,
            "sports_up": up, "apps": _quiet(apps), "jobs": _quiet(_site_jobs, {}), "counts": _counts(stats, ops, now, _quiet(_routes)),
            # The other checks may have completed a scheduled refresh while this look waited.
            "cs2_lines": _quiet(lambda: __import__("cs2_line_watch").report(srv, now + (time.monotonic() - began)), {}),
            "dota_fit": _quiet(_dota_fit_report, {}),
            "coverage": _quiet(lambda: _board_totals(now + time.monotonic() - began), {}),
            "coverage_read_until": _quiet(lambda: now + (time.monotonic() - began), now),
            "map_coverage": _map_status(), "walkovers": _walkovers(),
            "failing": _quiet(lambda: _failing(srv, now - LOOK_S), ""), "audit": _quiet(_audit), "reports": _quiet(_reports), "memory": _quiet(_memory),
            "pulses": list(_MEM["pulses"]), "people": _people()}


CALM = ("The site was asked to stop, was answering until then, and started again with the same release: a saved setting, a restart by hand or "
        "Render's own maintenance. No message")


def boot(srv, now=None):
    """Once per process, as it starts: a new process with the release number of the one before it is a restart without a release.
    Told from here and not from a look, because a site that keeps restarting never gets as far as its first look. The one before it left a
    note that proves an orderly stop (orderly_stop.py): one line in the log and nothing else, whatever is open stays as it was."""
    since, commit = _num(_d(getattr(srv, "STATS", None)).get("since")), (os.environ.get("RENDER_GIT_COMMIT") or "").strip()
    if not enabled() or since is None or not commit:
        return False
    _sweep()
    now, due = time.time() if now is None else now, False
    with _LOCK:
        st = state()
        before, st["boot"] = st["boot"], {"since": since, "commit": commit, "id": orderly_stop.ID}
        again = before.get("commit") == commit and before.get("since") != since
        doubt = orderly_stop.doubt_about(before.get("id"))
        calm = again and doubt == "" and _on(ORDERLY_FLAG, None)
        if again and not calm:
            st["restarts"] = [t for t in st["restarts"] if since - t < DAY] + [since]
            seen = read_restarts(st, now)
            due = ("wrong", "site_restarted") in update(st, {"site_restarted": seen}, now)
            memory = (st["seen"].get("site_memory") or [None, None, ""])[2]
            st["seen"]["site_restarted"] = list(seen)
            _publish()
    if calm:
        note("restart", "site_restarted", CALM, now)
    elif again:
        end = "Nobody had asked it to stop" if doubt is None else f"It was asked to stop, but {doubt}" if doubt else "It was asked to stop"
        note("restart", "site_restarted", f"{BY_ID['site_restarted'].wrong}. {end}" + (f". Memory at the last look before it: {memory}" if memory else ""), now)
        if due:
            note("wrong", "site_restarted", _said("wrong", "site_restarted"), now)
    save()
    return again and not calm


def _said(kind, rid):
    """The line in the log for one event of update()."""
    if kind == "wrong":
        n = len(state()["told"].get(rid) or ())
        return BY_ID[rid].wrong + (f" ({n} times in 24 hours)" if n > 1 else "") + ". A message is due."
    return {"refused": refused_text, "off": off_text}.get(kind, lambda x: BY_ID[x].wrong + ": this is over")(rid) + "."


def look(srv, now=None):
    """One look: read, judge, repair, remember. -> {row id: Seen}, or None when switched off. It writes its own two files and nothing else."""
    if not enabled():
        return None
    now, mend = time.time() if now is None else now, repairs_on()
    facts = gather(srv, now)
    with _LOCK:
        st = forget_future(state(), now)
        st["outside_at"] = _past(_MEM["outside_at"], now) or st["outside_at"]
        _same_start(st["counts"], facts["counts"])
        seen = judge(facts, st, now)
        st["counts"] = {**st["counts"], "pace_before": st["counts"].get("pace"), **facts["counts"]}
        asked = due_repairs(seen, st, now, facts["up_s"], _running(srv, now)) if mend else []
    lines, spared = [], {rid: _spared(srv, rid, why) for rid, why in asked}
    for rid, text in spared.items():
        if text and now - _MEM["spared"].get(rid, 0) >= REPAIR_EVERY_S:
            _MEM["spared"][rid] = now
            lines.append(("repair", rid, text))
    asked = [(rid, why) for rid, why in asked if not spared[rid]]
    with _LOCK:
        for rid, _ in asked:                            # written down first: a repair that fails is not tried again for an hour
            times = _d(st["repairs"].get(rid)).get("times") or []
            st["repairs"][rid] = {"times": [t for t in times if now - t < DAY] + [now]}
    if asked:
        save()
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
            lines.append((kind, rid, _said(kind, rid)))
        st.update(looked_at=now, looks=st["looks"] + 1,
                  seen={k: [s.level, None if s.age_s is None else round(s.age_s), s.note] for k, s in seen.items()})
        _publish()
    for kind, rid, text in lines:
        note(kind, rid, text, now)
    _MEM["error"] = None if save() else "Watch record not saved"
    return seen


def _startup_coverage(srv, now):
    """Inspect only local board caches. Never advance the full watch or run a repair."""
    if not enabled() or not _on("SCOUT_MEMBER_COVERAGE", None) or not member_coverage.reader_ready():
        return
    began = time.monotonic()
    coverage = _board_totals(now, wait=18.0)
    read_until = now + (time.monotonic() - began)
    since = _num(_d(getattr(srv, "STATS", None)).get("since"))
    if coverage is False or since is None or not enabled():
        return
    with _LOCK:
        st = state()
        seen = _coverage({"coverage": coverage, "coverage_read_until": read_until}, st["mem"], max(0, now - since), now)
        events = update(st, seen, now)
        st["seen"].update({k: [s.level, None, s.note] for k, s in seen.items()})
        _publish()
    for kind, rid in events:
        note(kind, rid, _said(kind, rid), now)
    _MEM["error"] = None if save() else "Watch record not saved"


def _warm_wait(srv, ready, sleep, clock):
    """Use the existing watch thread during warmup. Preserve the full-check deadline."""
    now = start = clock()
    full = None
    launched = _num(_d(getattr(srv, "STATS", None)).get("since"))
    due = start + PULSE_S if launched is not None else float("inf")
    while enabled():
        if full is None and (ready() or now - start >= 20 * M):
            full = now + FIRST_S
        if full is not None and max(due, now) >= full - PULSE_S:
            if now < full:
                sleep(full - now)
            return
        tick = now
        if now >= due:
            due = now + LOOK_S
            try:
                _startup_coverage(srv, now)
            except Exception as exc:  # noqa: BLE001 - an unavailable cache cannot prevent a full check
                _MEM["error"] = type(exc).__name__
                traceback.print_exc()
            now = clock()
        target = min(due, tick + 10 if full is None else full)
        if target > now:
            sleep(target - now)
        if target == full:
            return
        now = clock()


def forever(srv, ready=lambda: True, sleep=time.sleep, clock=time.time):
    try:
        boot(srv)
    except Exception:                                   # noqa: BLE001 - noting the start never keeps the watch from looking
        traceback.print_exc()
    _warm_wait(srv, ready, sleep, clock)
    while enabled():
        t0 = clock()
        try:
            look(srv)
        except Exception as e:                          # noqa: BLE001 - the thread never dies; the next look tries again
            _MEM["error"] = type(e).__name__
            traceback.print_exc()
        for _ in range(LOOK_S // PULSE_S):              # LOOK_S from start to start, however long the look and the pulses took
            left = t0 + LOOK_S - clock()
            if left <= 0 or not enabled():
                break
            sleep(min(PULSE_S, left))
            _quiet(lambda: pulse(srv))
            _quiet(orderly_stop.look)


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
