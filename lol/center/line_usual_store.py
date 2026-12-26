"""lu-1 for LoL: closing lines, the "line vs usual" block per open standard line, and the esports side store.

Owner 2026-11-29: "if a line is higher than usual there must be a reason; we must figure out that reason whenever we grade."

Minimal esports side store of its own (the CS2 branch's store module is not on this branch): one SQLite file next to lol.db
(<center>/line_usual.db), never lol.db itself, so no saved forecast, link, settlement or state_sha changes. Worker only: one
pass per forecast cycle (worker.build_loop, its own stage after forecast.run, outside forecast_one, which the lpf-1 pre-pass
calls twice). Nothing here moves a side, chance, letter, stake, units, settlement, forecast id or model tag (weight 0).

- closings: one row per change of a STANDARD single-market line (PrizePicks standard, Underdog balanced; goblin / demon /
  promo / flash lines never) read from the append-only market_events archive by an id cursor (bounded chunk per cycle, the
  archive since 2026-10-17 included). Identity is resolved when read: the market's final matched link (market_links, the
  canonical pid), the event is that link's series (sid), and the closing is the market's last line seen before the
  series start (the EARLIER of scheduled_utc and first_game_utc). A relinked market therefore counts once, under the series it
  was finally linked to (lnk-1). Nullified / forfeited series (c_series.nullified / ff) never count toward the usual line.
- facts of a past series come only from that series' own pre-start saved forecast record (best_of, role, team, opponent
  factor, team_win); this match's from the line's latest saved forecast - never recomputed with today's data.
- side: append-only research / admin rows (line_usual.side_row columns + the series start). A row is inserted when no row exists
  yet for (sport, key, event, line) or when the LATEST row of that (sport, key, event, line) differs in any of dir, codes, usual,
  n, gap, explained (A -> B -> A writes three rows; a line that stops being moved gets a row with dir NULL), so the latest row
  always equals what the card shows now. Never updated or deleted; summaries read the latest row per (sport, key, event, line).
  Only lines whose series has not started get a block or a row.

lu-2 additions (owner 2026-11-29, research/eval_1129/PREREG_LX2_AMEND1.md), by ADD COLUMN / new tables only (no existing row
is touched):
- each side row carries the exact forecast revision the board shows for that line at grade time (lol_forecasts id, model
  version, the ORIGINAL selected side as forecast.shown() gives it, the quote event id it was made on; none while a display
  hold applies or when the latest forecast is at another line), the offer revision (the market's current market_events id),
  its observed time, the platform, market key and odds type. A new forecast id, side or offer revision is a change;
- alt_seen keeps the last sighting of each alternate (goblin / demon / promo / flash) market: evidence for "alternate_only";
- closing comparison (closing_compare): the original side vs the verified closing of the SAME book, series, player, stat,
  period and odds type, observed at or before the series start - "available" with the movement, else "unavailable" with a
  reason code (never zero movement). Line movement after the grade, relative to the original side; not evidence of profit
  or accuracy. Same rules as sports/expansion_line_usual.py (a test pins the two classifiers to one answer);
- coverage: every open board line of a cycle in exactly one bucket (with a usual line, or why it has none), kept in meta.
The admin summary (worker: line_usual.json) carries both; the closing comparison is rebuilt at most every REPORT_EVERY_S.

lc-3 (owner 2026-11-29, items 2 and 5), new tables only: eligibility (a prior series counts only when c_series has it
complete and neither nullified nor forfeited; each status change appended) and closing_compare (the closing comparison's own
append-on-change record, written in the worker when the comparison is rebuilt); the summary labels both (COMPARISONS).

lc-4 (owner 2026-11-29 round 4, items 1, 3 and 7), ADD COLUMN only:
- available sides: closings carry `sides` and side rows `offered_sides` (the sides the market lists on that exact line, read
  with forecast.side_offered: "over", "under" or "over,under"). A one-sided standard line was always collected (its line value
  is the book's standard line) and stays so; a NULL stored before lc-4 is never a change. A side row never names an original
  side the line does not offer (the os-1 one-sided rule leaves such a line ungraded; this guard keeps it out of the closing
  comparison), the block itself is unchanged. Nothing in lu-1 computes a no-vig chance or needs both prices.
- did-not-play: a prior series counts toward the usual line only when the player's latest settlements of that series are not
  all "dnp" (lol_settlements, read-only); the closing comparison excludes a line whose series is not complete / nullified /
  forfeited, whose own settlement unit's latest version is dnp / void / link_mismatch, or whose original side is not offered.
  The classifier result stays on the row; `excluded` names the reason and excluded lines stay out of the movement stats.
- actual coverage (coverage pass "actual"): per platform, players with an open pre-start line, resolved standard keys
  (player, stat, period, platform), each key's DISTINCT eligible prior series (0 / 1 / 2 / 3+; relisted markets, revisions
  and rows of one series count once), lines with a usual line and moved lines.

lc-6 (owner 2026-11-30 "one-sided lines"), new table / ADD COLUMN only:
- side category: every line is two_sided_standard / one_sided_over / one_sided_under / unverified_sides (core
  line_usual.side_category), read with ONE reader (listed_sides: the sides the market LISTS, forecast.one_sided's reading - a
  listed Underdog side that is suspended right now is still listed; PrizePicks' own offered flags, a flag the feed does not
  state = not established) from the stored market_events revision of that exact offer. A closing's category is the one of the
  market's LAST stored revision before the series start, from the closing's own revision on (closing_sides, append-only, one
  row per closing and start: before lc-4 a sides-only change wrote no closings row, so the closing row alone cannot say).
  Never inferred from what the old collection filter allowed.
- usual line: only prior closings of the current line's category count (line_usual.usual(category=...)); others stay stored
  and are counted in coverage["side_excluded"]. A key whose prior closings are not all resolved yet gets no block this cycle
  (coverage "sides_pending"), as a half-read archive gives none.
- closing comparison: the graded offer's category (its forecast quote revision, else its offer revision, market_events) vs the
  closing's (closing_sides): same = verified; different = excluded (side_category_differs, never a line move); either not
  established = uncertain - kept, counted apart with its own toward_side stats, never in the verified count or denominator.
- side rows carry side_category (the current line's category at the cycle); a moved line whose latest row has none was
  computed before this rule and is left out of the verified moved-line headline (summary "moved_lines").

SCOUT_LINE_USUAL=0 switches it off (read every cycle): nothing is read or written and board.json is byte-identical.
"""
import json
import math
import os
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median

from .. import line_usual as lu
from . import store

FLAG = "SCOUT_LINE_USUAL"
SPORT = "lol"
CHUNK = 20000               # market_events rows read per cycle (the cursor resumes; the archive back-fills over a few cycles)
PARAMS = 400
KEEP_DAYS = 240             # closings / links read back this far (LoL seasons: a usual line older than that is stale)
BUDGET_S = 5.0
LATEST_UNEXPLAINED = 60
SUMMARY_FILE = "line_usual.json"
SCOPE = {"maps_1": "1", "maps_1_2": "12", "maps_1_2_3": "123"}
SCOPE_LABEL = {"1": "Map 1", "12": "Maps 1-2", "123": "Maps 1-3"}
STATS = ("kills", "assists", "deaths")
FAV_MIN = 0.10              # favourite_more / underdog_more: team win chance at least 10 points from those series' median
OPP_REL = 0.10              # opponent factor at least 10% from those series' median
# kills by role (more kills higher): a move toward a carry role is a role_up for kills; assists: support / jungle highest
ROLE_RANK = {"kills": {"bot": 4, "mid": 4, "top": 3, "jungle": 3, "support": 1},
             "assists": {"support": 4, "jungle": 3, "mid": 2, "top": 1, "bot": 2}}
# team_changed is NOT emitted: a team change carries no direction of its own in the saved records, and copying the line's
# direction would mark every move of a moved player as explained (an invented reason).
HEDGE = re.compile(r"\b(unconfirmed|may|likely|pending|unknown|questionable|doubtful|probable|day[-_ ]to[-_ ]day|uncertain|"
                   r"not validated|no bet|not available|yet)\b", re.I)     # card_grade_inputs.HEDGE (a test pins the two equal)
REPORT_EVERY_S = 300        # the closing comparison is rebuilt at most every 5 minutes (worker only)
REPORT_DAYS = 45
REPORT_LIMIT = 20000
REPORT_SAMPLE = 60
VERIFY_MIN = 120            # a closing is verified only when that market was still seen within 120 min before the start
COVERAGE_PASSES = 48
UNAVAILABLE = ("no_closing", "post_lock_only", "alternate_only", "variant_unknown", "event_not_started")
COVERAGE = ("with_usual", "fewer_than_3_events", "alternate_line", "unsupported_period", "unsupported_market", "no_history_source",
            "identity_unresolved", "stale_or_missing_price", "budget_not_reached", "sides_pending")
LABEL = "line movement after the grade, relative to the original side"
# lc-3 (owner item 5): the two comparisons are kept apart - their own records, labels and timestamps
USUAL_LABEL = "current line versus prior games' closing lines"
CLOSE_LABEL = "this pick's original line versus this event's closing line"
COMPARISONS = {
    "usual_line": {"label": USUAL_LABEL, "record": "side (append-only; one row per change of a line's usual-line block)",
                   "inputs": "closings of PRIOR series (this series excluded) that pass the eligibility rule",
                   "timestamps": {"at": "the cycle that computed the usual line (before the series start)",
                                  "first / last": "starts of the earliest / latest prior series behind the usual",
                                  "start": "this series' start"},
                   "report_keys": ["rows", "moved", "unexplained", "coverage", "eligibility"]},
    "closing_comparison": {"label": CLOSE_LABEL,
                           "record": "closing_compare (append-only; one row per change of a line's comparison)",
                           "inputs": "the side row's original line and side at grade vs THIS series' verified closing",
                           "timestamps": {"graded_at": "when the original line was graded (the side row's at)",
                                          "closing_seen": "when the closing line was observed (at or before the start)",
                                          "last_seen": "the last pre-start sighting that verifies the closing",
                                          "compared_at": "when this comparison was computed"},
                           "report_keys": ["closing_comparison"]}}
# lc-3 (owner item 2): a prior series counts toward the usual line only when c_series says it was played to completion:
# status 'complete' and neither nullified nor forfeited (c_series.ff; build.py marks a forfeit 'complete', so ff is checked
# on its own). A series missing from c_series, scheduled / in progress after its start (postponed, not played), nullified or
# forfeited never counts. Closings rows are never changed; each series' status is its own append-only record (eligibility).
INELIGIBLE = ("no_status_source", "nullified", "forfeit", "not_completed")
ELIG_LABEL = ("a prior series counts only when c_series has it complete and neither nullified nor forfeited; closings rows "
              "are kept unchanged")


def series_status(status, nullified, ff):
    """(status, detail) of one c_series row: 'complete' counts; 'nullified' / 'forfeit' / 'not_completed' never do."""
    if nullified:
        return "nullified", status
    if ff:
        return "forfeit", status
    if status != "complete":
        return "not_completed", status
    return "complete", None


def elig_write(ul, statuses, now):
    """Append a row per series whose (status, detail, start) differs from its latest stored row. statuses: {sid: (status,
    detail, start)}. -> rows inserted."""
    latest = {}
    sids = sorted(statuses)
    for i in range(0, len(sids), PARAMS):
        part = sids[i:i + PARAMS]
        for e, st, det, start in ul.execute("SELECT event, status, detail, start FROM eligibility WHERE id IN (SELECT MAX(id) FROM "
                                            f"eligibility WHERE event IN ({','.join('?' * len(part))}) GROUP BY event)", part):
            latest[e] = (st, det, start)
    n = 0
    with ul:
        for sid in sids:
            if latest.get(sid) == tuple(statuses[sid]):
                continue
            ul.execute("INSERT INTO eligibility (event, status, detail, source, start, checked_at) VALUES (?,?,?,?,?,?)",
                       (sid, statuses[sid][0], statuses[sid][1], "c_series", statuses[sid][2], now))
            n += 1
    return n
MOVEMENT_DEF = ("movement = closing line - line at grade; toward_side = movement for an original Over, -movement for an "
                "original Under (positive = the line moved the way the original side pointed). Not evidence of profit or accuracy.")
REPORT = {"mono": None, "doc": None}
LAST = {"blocks": {}, "at": None}   # this worker's last cycle: {"platform|market_key": block} for board.json rows

SCHEMA = """
CREATE TABLE IF NOT EXISTS closings (id INTEGER PRIMARY KEY, platform TEXT NOT NULL, market_key TEXT NOT NULL, stat TEXT NOT NULL,
    scope TEXT NOT NULL, odds_type TEXT, line REAL NOT NULL, seen TEXT NOT NULL, ev_id INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS closings_market ON closings (platform, market_key, id);
CREATE INDEX IF NOT EXISTS closings_seen ON closings (seen);
CREATE TABLE IF NOT EXISTS side (id INTEGER PRIMARY KEY, version TEXT, sport TEXT NOT NULL, key TEXT NOT NULL, event TEXT NOT NULL,
    line REAL, usual REAL, n INTEGER, gap REAL, dir TEXT, explained INTEGER, codes TEXT, at TEXT NOT NULL, start TEXT);
DROP INDEX IF EXISTS side_once;
CREATE INDEX IF NOT EXISTS side_at ON side (sport, at);
CREATE TRIGGER IF NOT EXISTS side_no_update BEFORE UPDATE ON side BEGIN SELECT RAISE(ABORT, 'side is append-only'); END;
CREATE TRIGGER IF NOT EXISTS side_no_delete BEFORE DELETE ON side BEGIN SELECT RAISE(ABORT, 'side is append-only'); END;
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS alt_seen (platform TEXT NOT NULL, market_key TEXT NOT NULL, odds_type TEXT, stat TEXT, scope TEXT,
    line REAL, last_seen TEXT NOT NULL, PRIMARY KEY (platform, market_key));
CREATE TABLE IF NOT EXISTS eligibility (id INTEGER PRIMARY KEY, event TEXT NOT NULL, status TEXT NOT NULL, detail TEXT,
    source TEXT NOT NULL, start TEXT, checked_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS eligibility_key ON eligibility (event, id);
CREATE TRIGGER IF NOT EXISTS eligibility_no_update BEFORE UPDATE ON eligibility BEGIN SELECT RAISE(ABORT, 'eligibility is append-only'); END;
CREATE TRIGGER IF NOT EXISTS eligibility_no_delete BEFORE DELETE ON eligibility BEGIN SELECT RAISE(ABORT, 'eligibility is append-only'); END;
CREATE TABLE IF NOT EXISTS closing_compare (id INTEGER PRIMARY KEY, sport TEXT NOT NULL, key TEXT NOT NULL, event TEXT NOT NULL,
    line_at_grade REAL, forecast_id TEXT, side TEXT, variant TEXT, graded_at TEXT, start TEXT, status TEXT NOT NULL, reason TEXT,
    detail TEXT, closing REAL, closing_seen TEXT, last_seen TEXT, movement REAL, toward_side REAL, event_status TEXT,
    compared_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS closing_compare_key ON closing_compare (sport, key, event, line_at_grade, id);
CREATE TRIGGER IF NOT EXISTS closing_compare_no_update BEFORE UPDATE ON closing_compare BEGIN SELECT RAISE(ABORT, 'closing_compare is append-only'); END;
CREATE TRIGGER IF NOT EXISTS closing_compare_no_delete BEFORE DELETE ON closing_compare BEGIN SELECT RAISE(ABORT, 'closing_compare is append-only'); END;
CREATE TABLE IF NOT EXISTS closing_sides (id INTEGER PRIMARY KEY, closing_id INTEGER NOT NULL, start TEXT NOT NULL, platform TEXT,
    market_key TEXT, closing_ev_id INTEGER, source_ev_id INTEGER, category TEXT NOT NULL, over_listed INTEGER, under_listed INTEGER,
    basis TEXT NOT NULL, resolved_at TEXT NOT NULL, UNIQUE (closing_id, start));
CREATE TRIGGER IF NOT EXISTS closing_sides_no_update BEFORE UPDATE ON closing_sides BEGIN SELECT RAISE(ABORT, 'closing_sides is append-only'); END;
CREATE TRIGGER IF NOT EXISTS closing_sides_no_delete BEFORE DELETE ON closing_sides BEGIN SELECT RAISE(ABORT, 'closing_sides is append-only'); END;
"""
SIDE_ADD = {"variant": "TEXT", "platform": "TEXT", "market_key": "TEXT", "offer_revision": "TEXT", "observed_at": "TEXT",
            "forecast_id": "TEXT", "model_version": "TEXT", "side": "TEXT", "quote_event_id": "TEXT", "offered_sides": "TEXT",
            "side_category": "TEXT"}
TABLE_ADD = {"closings": {"sides": "TEXT"},
             "closing_compare": {"excluded": "TEXT", "graded_category": "TEXT", "closing_category": "TEXT", "sides_check": "TEXT"}}
SIDES_LOOKUPS = 4000        # lc-6: closings whose category one cycle resolves from market_events (resumable: stored once)
SIDES_BUDGET_S = 2.0
EV_SCAN = 500               # market_events of one market read back from the closing's revision (newest first)
VOID_UNIT = {"dnp": "player_did_not_play", "void": "void_settlement", "link_mismatch": "link_mismatch"}
PENDING = ("no_status_source", "not_completed")     # lc-4: no definite outcome yet (re-read every rebuild)


def on():
    return os.environ.get(FLAG, "1") != "0"


def db_path():
    return store.db_path().parent / "line_usual.db"


def connect(path=None):
    p = Path(path or db_path())
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(p), timeout=30)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    side_migrate(con)
    return con


SIDE_CMP = ("dir", "codes", "usual", "n", "gap", "explained", "forecast_id", "side", "offer_revision")
SIDE_EXTRA = tuple(SIDE_ADD)


def side_migrate(con):
    """An older side table (earlier lu-1 builds): ADD COLUMN only (old rows keep NULL - no UPDATE) and the indexes."""
    have = {r[1] for r in con.execute("PRAGMA table_info(side)")}
    for col, typ in (("start", "TEXT"),) + tuple(SIDE_ADD.items()):
        if col not in have:
            con.execute(f"ALTER TABLE side ADD COLUMN {col} {typ}")
    for table, add in TABLE_ADD.items():
        have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
        for col, typ in add.items():
            if col not in have:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
    con.execute("CREATE INDEX IF NOT EXISTS side_key ON side (sport, key, event, line, id)")
    con.execute("CREATE INDEX IF NOT EXISTS side_event ON side (sport, event)")      # side_write's latest-row lookup
    con.execute("CREATE INDEX IF NOT EXISTS side_start ON side (sport, start)")      # closing_compare's bounded window
    con.commit()


def _state(vals):
    """(dir, codes, usual, n, gap, explained, forecast id, side, offer revision) in one normal form ('' / NULL codes alike,
    explained 0 / 1 / None). A new forecast revision, side or offer revision is a change of state."""
    d, codes, usual, n, gap, x, fid, side, rev = (list(vals) + [None] * 9)[:9]
    return (d or None, codes or "", None if usual is None else float(usual), None if n is None else int(n),
            None if gap is None else float(gap), None if x is None else int(bool(x)), None if fid is None else str(fid),
            side or None, None if rev is None else str(rev))


def side_write(con, rows):
    """The shared side-store rule (insert-on-change vs the LATEST row). rows: line_usual.side_row dicts + "start". -> rows
    inserted. One bulk read of the latest row per (sport, key, event, line) of this pass's events; the in-memory latest is
    updated after each insert (two markets on one canonical key + line in the same pass write once)."""
    latest, groups = {}, {}
    for r in rows:
        groups.setdefault(r["sport"], set()).add(r["event"])
    for sport, events in groups.items():
        evs = sorted(events)
        for i in range(0, len(evs), PARAMS):
            part = evs[i:i + PARAMS]
            for row in con.execute(
                    "SELECT key, event, line, dir, codes, usual, n, gap, explained, forecast_id, side, offer_revision, offered_sides, "
                    "side_category FROM side WHERE id IN (SELECT MAX(id) FROM side "
                    f"WHERE sport = ? AND event IN ({','.join('?' * len(part))}) GROUP BY key, event, line)", [sport] + part):
                latest[(sport, row[0], row[1], row[2])] = (_state(row[3:12]), row[12], row[13])
    n = 0
    with con:
        for r in rows:
            k, st = (r["sport"], r["key"], r["event"], r["line"]), _state([r.get(c) for c in SIDE_CMP])
            old = latest.get(k)
            # lc-4: a change of the listed sides is a change; a row stored before lc-4 (NULL) is not compared on it
            # lc-6: the line's side category is a change (a row from before lc-6 has none: its next row states it once)
            if old is not None and old[0] == st and (old[1] is None or old[1] == r.get("offered_sides")) \
                    and old[2] == r.get("side_category"):
                continue
            con.execute("INSERT INTO side (version, sport, key, event, start, line, usual, n, gap, dir, explained, codes, at, "
                        f"{', '.join(SIDE_EXTRA)}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?{',?' * len(SIDE_EXTRA)})",
                        (r["version"], r["sport"], r["key"], r["event"], r.get("start"), r["line"], r["usual"], r["n"], r["gap"],
                         st[0], st[5], st[1], r["at"]) + tuple(None if r.get(c) is None else str(r[c]) if c.endswith(("_id", "revision"))
                                                              else r[c] for c in SIDE_EXTRA))
            latest[k] = (st, r.get("offered_sides"), r.get("side_category"))
            n += 1
    return n


def headline(b):
    """Member sentence for a moved line, numbers only, gender-neutral (the shared core wording)."""
    if not b or not b.get("dir"):
        return None
    word = "above" if b["dir"] == "above" else "below"
    # qa-boards-1210 (boards-17): one decimal at most, the gap from the printed usual (as the shared core's line_usual.gap_text)
    u = round(float(b["usual"]), 1)
    return f"Line {b['line']:g} is {round(abs(float(b['line']) - u), 1):g} {word} usual {u:g} (avg closing line, last {b['n']})"


def z(s):
    if not s:
        return None
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    d = d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def standard(odds_type, promo=None, flash=None):
    return lu.is_standard(odds_type) and not promo and flash is None


def offered_sides(platform, sides):
    """lc-4: the sides this line lists ('over', 'under' or 'over,under', forecast.side_offered's own reading), or None when the
    feed names none (an empty / unreadable sides field: not checked)."""
    from .forecast import side_offered
    if isinstance(sides, str):
        try:
            sides = json.loads(sides or "{}")
        except ValueError:
            return None
    if not isinstance(sides, dict) or not sides:
        return None
    got = [s for s in ("over", "under") if side_offered(platform, sides, s) is True]
    return ",".join(got) or None


def listed_sides(platform, sides):
    """lc-6: (over, under) as one stored market_events revision LISTS them - True / False / None (not established). Underdog:
    a listed option is listed (forecast.one_sided's reading: a suspended listed side is still listed). PrizePicks: the feed's
    own offered flags (markets.pp_sides: allowed_wager_types, or the feed's no-restriction rule on a standard line); a flag the
    feed does not state is None. An empty / unreadable sides field: (None, None)."""
    if isinstance(sides, str):
        try:
            sides = json.loads(sides or "{}")
        except ValueError:
            return None, None
    if not isinstance(sides, dict) or not sides:
        return None, None
    if platform == "underdog":
        return bool(sides.get("higher")), bool(sides.get("lower"))
    out = []
    for k in ("higher", "lower"):
        v = sides.get(k)
        v = v.get("offered") if isinstance(v, dict) else None
        out.append(v if isinstance(v, bool) else None)
    return tuple(out)


def side_category(platform, sides):
    """lc-6: the core category of one stored revision (listed_sides)."""
    return lu.side_category(*listed_sides(platform, sides))


def closing_categories(con, ul, items, now_s, budget_s=SIDES_BUDGET_S, max_lookups=SIDES_LOOKUPS):
    """lc-6: {(closing id, start): category} for items [(closing id, platform, market_key, closing ev_id, line, start)]. The
    category of a closing is the one of the market's last stored revision (market_events, not removed) from the closing's own
    revision up to (not including) the series start - the offer as it stood at the close. Stored once per (closing, start) in
    closing_sides (append-only); unresolved items are looked up at most max_lookups / budget_s per call (the rest wait for the
    next cycle: not in the answer). A revision whose line is not the closing's line, or none found, is unverified_sides."""
    want = {}
    for it in items:
        want[(int(it[0]), it[5])] = it
    out = {}
    ids = sorted({k[0] for k in want}) if ul is not None else []    # ul None: nothing stored is read or written (computed only)
    for i in range(0, len(ids), PARAMS):
        part = ids[i:i + PARAMS]
        for cid, st, cat in ul.execute(f"SELECT closing_id, start, category FROM closing_sides WHERE closing_id IN "
                                       f"({','.join('?' * len(part))})", part):
            if (cid, st) in want:
                out[(cid, st)] = cat
    todo = [k for k in sorted(want) if k not in out][:max(0, int(max_lookups))]
    if not todo:
        return out
    t0, rows = time.monotonic(), []
    for k in todo:
        if time.monotonic() - t0 > budget_s:
            break
        cid, platform, market, ev, line, start = want[k]
        src, over, under, basis = None, None, None, "no_revision_before_start"
        for eid, obs, eline, sides, event in con.execute(
                "SELECT id, observed_at, line, sides, event FROM market_events WHERE platform = ? AND market_key = ? AND id >= ? "
                "ORDER BY id DESC LIMIT ?", (platform, market, int(ev), EV_SCAN)):
            if event == "removed" or not z(obs) or z(obs) >= start:
                continue
            src = eid
            if _num(eline) and _num(line) and float(eline) == float(line):
                over, under = listed_sides(platform, sides)
                basis = "last_revision_before_start"
            else:
                basis = "revision_line_differs"
            break
        cat = lu.side_category(over, under)
        rows.append((cid, start, platform, market, int(ev), src, cat, None if over is None else int(over),
                     None if under is None else int(under), basis, now_s))
        out[k] = cat
    if rows and ul is not None:
        with ul:
            ul.executemany("INSERT OR IGNORE INTO closing_sides (closing_id, start, platform, market_key, closing_ev_id, source_ev_id, "
                           "category, over_listed, under_listed, basis, resolved_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    return out


def _meta(con, k, default=None):
    r = con.execute("SELECT v FROM meta WHERE k = ?", (k,)).fetchone()
    return json.loads(r[0]) if r else default


def _set_meta(con, k, v):
    con.execute("INSERT INTO meta (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v", (k, json.dumps(v)))


# ------------------------------------------------------------------------------------------------ closings (collection)

def collect(con, ul, chunk=CHUNK):
    """Read market_events after the cursor (one bounded chunk) into closings: standard single markets of a modelled stat,
    a numeric line, not removed; insert only when the market's line changed. -> (rows written, archive rows read)."""
    cursor = int(_meta(ul, "cursor", 0) or 0)
    rows = con.execute("SELECT id, platform, market_key, event, observed_at, stat, scope, market_type, odds_type, line, "
                       "json_extract(data, '$.extra.is_promo'), json_extract(data, '$.extra.flash_sale_line_score'), sides "
                       "FROM market_events WHERE id > ? ORDER BY id LIMIT ?", (cursor, chunk)).fetchall()
    if not rows:
        return 0, 0
    keep = [r for r in rows if r[3] != "removed" and r[7] == "single" and r[5] in STATS and SCOPE.get(r[6] or "")
            and _num(r[9]) and standard(r[8], r[10], r[11])]
    alts = [r for r in rows if r[3] != "removed" and r[7] == "single" and r[5] in STATS and SCOPE.get(r[6] or "")
            and _num(r[9]) and not standard(r[8], r[10], r[11])]
    last = {}
    keys = sorted({(r[1], r[2]) for r in keep})
    for i in range(0, len(keys), PARAMS // 2):
        part = keys[i:i + PARAMS // 2]
        cond = " OR ".join("(platform = ? AND market_key = ?)" for _ in part)
        for p, k, line, sides in ul.execute(f"SELECT platform, market_key, line, sides FROM closings WHERE id IN (SELECT MAX(id) "
                                            f"FROM closings WHERE {cond} GROUP BY platform, market_key)", [x for pk in part for x in pk]):
            last[(p, k)] = (line, sides)
    n = 0
    with ul:
        for r in keep:
            sides = offered_sides(r[1], r[12])
            prev = last.get((r[1], r[2]))
            # lc-4: a change of the listed sides is a new row; a row stored before lc-4 (sides NULL) compares on the line only
            if prev is not None and prev[0] == float(r[9]) and (prev[1] is None or prev[1] == sides):
                continue
            ul.execute("INSERT INTO closings (platform, market_key, stat, scope, odds_type, line, seen, ev_id, sides) "
                       "VALUES (?,?,?,?,?,?,?,?,?)", (r[1], r[2], r[5], SCOPE[r[6]], r[8], float(r[9]), z(r[4]), r[0], sides))
            last[(r[1], r[2])] = (float(r[9]), sides)
            n += 1
        for r in alts:              # an alternate market's last sighting: never a closing, only "alternate_only" evidence
            ul.execute("INSERT INTO alt_seen (platform, market_key, odds_type, stat, scope, line, last_seen) VALUES (?,?,?,?,?,?,?) "
                       "ON CONFLICT (platform, market_key) DO UPDATE SET odds_type = excluded.odds_type, line = excluded.line, "
                       "last_seen = excluded.last_seen WHERE excluded.last_seen >= alt_seen.last_seen",
                       (r[1], r[2], ("promo" if r[10] else "flash" if r[11] is not None else r[8]) or "alternate", r[5],
                        SCOPE[r[6]], float(r[9]), z(r[4])))
        _set_meta(ul, "cursor", rows[-1][0])
    return n, len(rows)


# ------------------------------------------------------------------------------------------------ the cycle

def _canon(con, cache, eid):
    if not eid:
        return eid
    if eid not in cache:
        cache[eid] = store.canonical_id(con, eid)
    return cache[eid]


def _forecast_ctx(con, platform, market_key, sid, before=None):
    """The latest saved forecast of this market (before `before` when given, same series): its own saved values only."""
    q = ("SELECT forecast_at, sid, tid, opp_tid, role, best_of, series_start, inputs FROM lol_forecasts WHERE platform = ? AND "
         "market_key = ?" + (" AND forecast_at < ?" if before else "") + " ORDER BY id DESC LIMIT 1")
    r = con.execute(q, (platform, market_key, before) if before else (platform, market_key)).fetchone()
    if not r or r[1] != sid:
        return None
    try:
        inp = json.loads(r[7] or "{}")
    except ValueError:
        inp = {}
    tw = inp.get("team_win") or {}
    mk = tw.get("market") or {}
    return {"at": r[0], "tid": r[2], "opp": r[3], "role": r[4], "bo": r[5], "elo": tw.get("elo"),
            "mkt": mk.get("p") if mk.get("found") and _num(mk.get("p")) else None,
            "opp_factor": inp.get("opp_factor") if _num(inp.get("opp_factor")) else None}


def _median(xs):
    xs = [x for x in xs if _num(x)]
    return median(xs) if xs else None


def _all_one(prior_ctx, n, k):
    """The one value of k shared by EVERY usual-line series (each with a saved pre-start record), else None."""
    pc = list(prior_ctx or ())
    if not n or len(pc) != n or not all(c for c in pc):
        return None
    vals = {c.get(k) for c in pc}
    return next(iter(vals)) if len(vals) == 1 and next(iter(vals)) not in (None, "") else None


def facts(stat, scope, now_ctx, prior_ctx, n, direction):
    """Definite pre-game facts that changed vs the series behind the usual line. now_ctx / prior_ctx: _forecast_ctx dicts
    (prior_ctx: one per usual-line series, None when that series has no saved pre-start record); n = usual-line series."""
    out = []
    pc = [c for c in prior_ctx if c]
    if not now_ctx or not pc:
        return out
    # format: only Maps 1-3 changes with the series length (3 maps always on a BO5, 2 or 3 on a BO3). Only when EVERY usual-line
    # series has a known format and all share one value different from this match's (the text states the exact count)
    base = _all_one(prior_ctx, n, "bo")
    if scope == "123" and now_ctx.get("bo") and isinstance(base, int) and now_ctx["bo"] != base:
        more = now_ctx["bo"] > base
        out.append({"code": "format_longer" if more else "format_shorter", "source": "series format",
                    "text": f"Best of {now_ctx['bo']} for this match ({'all 3 maps played' if more else 'Map 3 only if needed'}); "
                            f"the last {n} usual-line matches were best of {base}"})
    # win chance: market vs market when both exist, else Grader (Elo) vs Grader
    for k, label in (("mkt", "market"), ("elo", "Grader")):
        prior = [c[k] for c in pc if _num(c.get(k))]
        if _num(now_ctx.get(k)) and len(prior) >= lu.MIN_EVENTS:
            m = _median(prior)
            d = now_ctx[k] - m
            if abs(d) >= FAV_MIN:
                code = "favourite_more" if d > 0 else "underdog_more"
                more = (d > 0) != (stat == "deaths")       # deaths: a bigger favourite dies less
                out.append({"code": code, "points": "up" if more else "down", "source": "Polymarket" if k == "mkt" else "Grader Elo",
                            "as_of": now_ctx.get("at"),
                            "text": f"Team win chance {now_ctx[k] * 100:.1f}% ({label}) vs a median of {m * 100:.1f}% in those {len(prior)} series"})
            break
    # role change: only vs ONE role shared by every usual-line series
    ranks = ROLE_RANK.get(stat)
    role0 = _all_one(prior_ctx, n, "role")
    if ranks and now_ctx.get("role") and role0 and now_ctx["role"] != role0 and ranks.get(now_ctx["role"], 0) > ranks.get(role0, 0):
        out.append({"code": "role_up", "source": "lineup",
                    "text": f"Plays {now_ctx['role']} for this match; {role0} in each of the last {n} usual-line matches"})
    # opponent factor (Grader history: kills the opponent concedes per game for kills / assists, kills it scores for deaths)
    opp = [c["opp_factor"] for c in pc if _num(c.get("opp_factor"))]
    if _num(now_ctx.get("opp_factor")) and len(opp) >= lu.MIN_EVENTS:
        m = _median(opp)
        if m > 0 and abs(now_ctx["opp_factor"] / m - 1) >= OPP_REL:
            higher = now_ctx["opp_factor"] > m
            code = ("opponent_stronger" if higher else "opponent_weaker") if stat == "deaths" else ("opponent_weaker" if higher else "opponent_stronger")
            # the saved opp_factor is the Grader's own (shrunk) opponent estimate, not a raw rate: labelled as such
            out.append({"code": code, "points": "up" if higher else "down", "source": "Grader opponent factor", "as_of": now_ctx.get("at"),
                        "text": f"Grader opponent factor {now_ctx['opp_factor']:.2f} for this match vs a median of {m:.2f} in those {len(opp)} usual-line matches"})
    # a fact whose own direction contradicts its code's registered direction (deaths: a bigger favourite / a stronger opponent)
    # is not emitted: the card (card_grade_inputs.line_vs_usual) drops such a code by its registered set, so keeping it here
    # would log "explained" for a card that shows the gap alone
    out = [f for f in out if not (f.get("points") == "down" and f["code"] in lu.UP) and not (f.get("points") == "up" and f["code"] in lu.DOWN)]
    for f in out:
        f.setdefault("used", False)
    return out


OPEN_Q = ("SELECT s.platform, s.market_key, l.sid, l.pid, e.stat, e.scope, e.market_type, e.odds_type, e.line, "
          "json_extract(e.data, '$.extra.is_promo'), json_extract(e.data, '$.extra.flash_sale_line_score'), l.status, e.id, "
          "e.observed_at, e.sides, l.tid, l.opp_tid, l.role, c.best_of, c.team1, c.team2, c.nullified, c.ff FROM market_state s JOIN market_events e ON e.id = s.last_event_id LEFT JOIN market_links l ON "
          "l.platform = s.platform AND l.market_key = s.market_key LEFT JOIN c_series c ON c.sid = l.sid WHERE s.open = 1")


def _shown_forecast(con, c, holds):
    """The forecast revision the board shows for this open line (forecast.board's own rule: the market's latest saved
    forecast, none under a display hold) - only when it was made at this same line. {forecast_id, model_version, side,
    quote_event_id} or {}. Read only; never recomputed."""
    from . import forecast as fc
    r = con.execute("SELECT * FROM lol_forecasts WHERE platform = ? AND market_key = ? ORDER BY id DESC LIMIT 1",
                    (c["platform"], c["market_key"])).fetchone()
    if not r:
        return {}
    f = dict(r) if not isinstance(r, dict) else r
    if fc.display_hold(con, dict(c, link_status="matched", link_reason=None, pid=c["raw_pid"]), f, holds):
        return {}
    if not _num(f.get("line")) or float(f["line"]) != c["line"]:
        return {}
    side = fc.shown(f).get("side")
    if side not in ("over", "under"):
        return {}
    if c.get("offered_sides") and side not in c["offered_sides"].split(","):
        side = None                 # lc-4: never an original side the line does not offer (the block keeps its revision id)
    return {"forecast_id": f["id"], "model_version": f.get("model_version"), "side": side, "quote_event_id": f.get("quote_event_id")}


def cycle(con, now=None, path=None, budget_s=BUDGET_S, chunk=CHUNK):
    """One pass: collect closings, then a block for every open standard line with a usual line. -> stats. LAST holds the
    blocks for worker.attach_board. Never writes lol.db. stats["coverage"]: every open line in exactly one bucket."""
    if not on():
        LAST.update(blocks={}, at=None)
        return {"off": True}
    t0 = time.monotonic()
    now_s = z(now.isoformat()) if isinstance(now, datetime) else (z(now) or z(datetime.now(timezone.utc).isoformat()))
    stats = {"version": lu.VERSION, "open_standard": 0, "with_usual": 0, "moved": 0, "explained": 0, "side_written": 0}
    cov = dict.fromkeys(COVERAGE, 0)
    cov.update(seen=0, started=0, above=0, below=0, unmoved=0, explained=0, unexplained=0, with_forecast_side=0)
    ul = connect(path)
    try:
        stats["closings_written"], read = collect(con, ul, chunk)
        if read >= chunk:
            # still reading the archive back (a full chunk): no usual line from a half-read archive - no block, no side row
            stats["backfilling"] = True
            LAST.update(blocks={}, at=now_s)
            return stats
        stats["coverage"] = cov
        cache = {}
        open_rows = con.execute(OPEN_Q).fetchall()
        sids = sorted({r[2] for r in open_rows if r[11] == "matched" and r[2]})
        links = {}
        for p, k, sid, pid, tid in con.execute("SELECT platform, market_key, sid, pid, tid FROM market_links WHERE status = 'matched'"):
            links[(p, k)] = (sid, pid)
        sids = sorted(set(sids) | {v[0] for v in links.values() if v[0]})
        starts, void = {}, {}
        for i in range(0, len(sids), PARAMS):
            part = sids[i:i + PARAMS]
            for sid, a, b, nul, ff, sst in con.execute("SELECT sid, scheduled_utc, first_game_utc, nullified, ff, status FROM c_series "
                                                       f"WHERE sid IN ({','.join('?' * len(part))})", part):
                known = [t for t in (z(a), z(b)) if t]
                starts[sid] = min(known) if known else None      # the earlier one: a series that began early never lends an in-play line
                void[sid] = series_status(sst, nul, ff)          # lc-3: only 'complete' counts as a prior series
        cur = []
        actual = cov["actual"] = {}                      # lc-4 item 7 (filled below)
        book = {}
        for r in open_rows:
            if r[11] != "matched" or not r[2] or not r[3] or not starts.get(r[2]):
                cov["seen"] += 1
                cov["identity_unresolved"] += 1          # no matched series / player, or the series has no start time
                actual.setdefault(r[0], _actual_row())["unresolved_lines"] += 1
                continue
            if starts[r[2]] <= now_s:
                cov["started"] += 1                      # started: not a pre-game line (not counted as seen)
                continue
            cov["seen"] += 1
            book.setdefault(r[0], set()).add(_canon(con, cache, r[3]))
            if r[6] != "single" or r[4] not in STATS:
                cov["unsupported_market"] += 1
                continue
            if not standard(r[7], r[9], r[10]):
                cov["alternate_line"] += 1
                continue
            if not SCOPE.get(r[5] or ""):
                cov["unsupported_period"] += 1
                continue
            if not _num(r[8]):
                cov["stale_or_missing_price"] += 1
                continue
            cur.append({"platform": r[0], "market_key": r[1], "sid": r[2], "raw_pid": r[3], "pid": _canon(con, cache, r[3]),
                        "stat": r[4], "scope": SCOPE[r[5]], "line": float(r[8]), "odds_type": r[7], "rev": r[12], "observed_at": z(r[13]),
                        "offered_sides": offered_sides(r[0], r[14]), "category": side_category(r[0], r[14]),
                        "tid": r[15], "opp_tid": r[16], "role": r[17], "best_of": r[18],
                        "team1": r[19], "team2": r[20], "nullified": r[21], "ff": r[22]})
        for p, ids in book.items():
            actual.setdefault(p, _actual_row())["players_with_line"] = len(ids)
        stats["open_standard"] = len(cur)
        stats["open_prestart"] = len(cur)
        if not cur:
            _coverage_pass(ul, now_s, cov)
            LAST.update(blocks={}, at=now_s)
            return stats
        pids = {c["pid"] for c in cur}
        links = {pk: (sid, _canon(con, cache, pid)) for pk, (sid, pid) in links.items()}
        links = {pk: v for pk, v in links.items() if v[1] in pids}
        lo = z((datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).isoformat())
        prior, excluded, checked = {}, {}, {}
        keys = sorted(links)
        for i in range(0, len(keys), PARAMS // 2):
            part = keys[i:i + PARAMS // 2]
            cond = " OR ".join("(platform = ? AND market_key = ?)" for _ in part)
            for cid, ev_id, p, k, stat, scope, line, seen in ul.execute(
                    f"SELECT id, ev_id, platform, market_key, stat, scope, line, seen FROM closings WHERE seen >= ? AND ({cond}) "
                    "ORDER BY id", [lo] + [x for pk in part for x in pk]):
                sid, cp = links[(p, k)]
                st = starts.get(sid)
                if not st or seen >= st:
                    if sid not in starts:
                        excluded.setdefault("no_status_source", set()).add(sid)
                    continue            # seen at or after the series start: not a closing line
                if st < now_s:
                    checked[sid] = void[sid] + (st,)
                    if void[sid][0] != "complete":
                        excluded.setdefault(void[sid][0], set()).add(sid)
                        continue        # lc-3: nullified / forfeited / not completed: never counted
                prior.setdefault((cp, stat, scope, p), []).append(
                    {"event": sid, "start": st, "line": line, "seen": seen, "line_type": "standard", "market": k, "_cid": cid,
                     "_ev": ev_id, "_platform": p})
        # lc-4 (owner item 3): a prior series whose latest settlements of this player are all "dnp" never counts
        dnp = dnp_pairs(con, {r["event"] for rs in prior.values() for r in rs})
        for pk in list(prior):
            keep = [r for r in prior[pk] if (r["event"], pk[0]) not in dnp]
            for r in prior[pk]:
                if (r["event"], pk[0]) in dnp:
                    excluded.setdefault("player_did_not_play", set()).add(r["event"])
            prior[pk] = keep
        cov["ineligible_events"] = {why: len(x) for why, x in sorted(excluded.items())}
        # lc-6: each prior series' closing (the latest-seen row, line_usual.usual's own pick) gets the category of its own stored
        # revision at the close (closing_categories); a key with an unresolved one waits (no block this cycle)
        pending_keys = _side_pass(con, ul, prior, now_s, stats)
        stats["eligibility_written"] = elig_write(ul, checked, now_s)
        found, keys_ev = {}, {}
        for c in cur:
            rows = prior.get((c["pid"], c["stat"], c["scope"], c["platform"])) or []
            kk = (c["pid"], c["stat"], c["scope"], c["platform"])
            keys_ev[kk] = max(keys_ev.get(kk, 0), len({x["event"] for x in rows if x["event"] != c["sid"] and x["start"] < now_s}))
            a = actual.setdefault(c["platform"], _actual_row())
            a["lines"] += 1
            if kk in pending_keys:
                cov["sides_pending"] += 1
                continue
            u = lu.usual(rows, current_event=c["sid"], now=now_s, category=c["category"])
            for _, why in _side_excl(rows, c, now_s):
                se = cov.setdefault("side_excluded", dict.fromkeys(lu.SIDE_EXCLUSIONS, 0))
                se[why] += 1
            if u:
                found[f"{c['platform']}|{c['market_key']}"] = (c, u)
            else:
                evs = {x["event"] for x in rows if x["event"] != c["sid"] and x["start"] < now_s}
                cov["no_history_source" if not evs else "fewer_than_3_events"] += 1
        rel = {}
        for k, (c, u) in found.items():
            rel.setdefault((c["sid"], c["platform"]), []).append((k, (c["line"] - u["usual"]) / max(abs(u["usual"]), 1.0)))
        from . import forecast as fc
        holds = fc.avail_holds(con)
        blocks, side_rows, done = {}, [], 0
        for k, (c, u) in found.items():
            if time.monotonic() - t0 >= budget_s:
                stats["budget_hit"] = True          # out of time: no block and no side row for the rest (never a false "unexplained")
                break
            done += 1
            direction = lu.moved(c["line"], u)
            fs = []
            if direction:
                rows = prior[(c["pid"], c["stat"], c["scope"], c["platform"])]
                used = {}
                for r in rows:
                    if r["event"] != c["sid"] and u["first"] <= r["start"] <= u["last"]:
                        if r["event"] not in used or r["seen"] > used[r["event"]]["seen"]:
                            used[r["event"]] = r
                pctx = [_forecast_ctx(con, c["platform"], r["market"], r["event"], before=r["start"]) for r in used.values()]
                fs = facts(c["stat"], c["scope"], _forecast_ctx(con, c["platform"], c["market_key"], c["sid"]), pctx, len(used),
                           direction)
            peers = [g for kk, g in rel.get((c["sid"], c["platform"]), []) if kk != k]
            b = lu.block(c["line"], u, fs, peers, basis=f"{c['platform']} standard closing lines, {SCOPE_LABEL[c['scope']]}", hedge=HEDGE)
            if not b:
                continue
            actual[c["platform"]]["qualifying_lines"] += 1
            actual[c["platform"]]["moved_lines"] += bool(b["dir"])
            shown = _shown_forecast(con, c, holds)
            b["headline"] = headline(b)
            b["first"], b["last"] = u["first"][:10], u["last"][:10]
            b["forecast_id"] = shown.get("forecast_id")      # the card shows the block only beside this exact revision
            blocks[k] = b
            stats["with_usual"] += 1
            cov["with_usual"] += 1
            cov[b["dir"] or "unmoved"] += 1
            cov["with_forecast_side"] += bool(shown.get("side"))   # lc-4: an unoffered side is not one
            if b["dir"]:
                stats["moved"] += 1
                stats["explained"] += bool(b["explained"])
                cov["explained" if b["explained"] else "unexplained"] += 1
            row = lu.side_row(SPORT, f"{c['pid']}|{c['stat']}|{c['scope']}|{c['platform']}", c["sid"], b, now_s)
            if row:
                row.update(start=starts.get(c["sid"]), variant=c["odds_type"], platform=c["platform"], market_key=c["market_key"],
                           offer_revision=c["rev"], observed_at=c["observed_at"], offered_sides=c["offered_sides"],
                           side_category=c["category"], **shown)
                side_rows.append(row)
        cov["budget_not_reached"] = len(found) - done
        per = {}
        for (pid, _, _, platform), n_ev in keys_ev.items():
            d = per.setdefault(platform, set())
            d.add(pid)
            actual[platform]["keys"] += 1
            actual[platform]["prior_events"]["3+" if n_ev >= lu.MIN_EVENTS else str(n_ev)] += 1
        for platform, pids in per.items():
            actual[platform]["resolved_players"] = len(pids)
        stats["side_written"] = side_write(ul, side_rows)
        _coverage_pass(ul, now_s, cov)
        LAST.update(blocks=blocks, at=now_s)
        stats["seconds"] = round(time.monotonic() - t0, 3)
        return stats
    finally:
        ul.close()


def _latest_per_event(rows):
    """{event: row} - the latest-seen row of each event in `rows` order (line_usual.usual's own pick: a later row wins only when
    seen strictly later)."""
    per = {}
    for r in rows:
        cur = per.get(str(r["event"]))
        if cur is None or (r.get("seen") or "") > (cur.get("seen") or ""):
            per[str(r["event"])] = r
    return per


def _side_pass(con, ul, prior, now_s, stats):
    """lc-6: set "category" on the closing usual() will use for each prior series of every key (its own revision's category at
    the close). -> the keys with a closing not resolved this cycle (bounded lookups: they get no block until resolved)."""
    picks = []
    for rows in prior.values():   # only series that have started: their close is final (an open series is never a prior one)
        picks.extend(r for r in _latest_per_event(rows).values() if r.get("_cid") is not None and r["start"] < now_s)
    cats = closing_categories(con, ul, [(r["_cid"], r["_platform"], r["market"], r["_ev"], r["line"], r["start"]) for r in picks],
                              now_s, budget_s=SIDES_BUDGET_S, max_lookups=SIDES_LOOKUPS)
    pending = set()
    for pk, rows in prior.items():
        for r in _latest_per_event(rows).values():
            if r["start"] >= now_s:
                continue                                  # not a prior series yet (usual() leaves it out)
            got = cats.get((int(r["_cid"]), r["start"])) if r.get("_cid") is not None else lu.UNVERIFIED_SIDES
            if got is None:
                pending.add(pk)
            r["category"] = got
    stats["sides_resolved"] = len(cats)
    stats["sides_pending_keys"] = len(pending)
    return pending


def _side_excl(rows, c, now_s):
    """lc-6: [(event, reason)] of the prior series left out of this line's usual line by the side rule (coverage only)."""
    out = []
    for ev, r in _latest_per_event([x for x in rows if x["event"] != c["sid"] and x["start"] < now_s]).items():
        why = lu.side_exclusion(c["category"], r.get("category"))
        if why:
            out.append((ev, why))
    return out


def _actual_row():
    return {"players_with_line": 0, "unresolved_lines": 0, "resolved_players": 0, "keys": 0, "lines": 0,
            "prior_events": {"0": 0, "1": 0, "2": 0, "3+": 0}, "qualifying_lines": 0, "moved_lines": 0}


ACTUAL_RULE = ("per platform: players with an open pre-start line (canonical ids), resolved players and standard keys (player, "
               "stat, period, platform); prior_events = each key's DISTINCT eligible prior series (rows, revisions and relisted "
               "markets of one series count once); qualifying_lines = lines with a usual line (at least 3 such series)")


def _latest_units(con, sids):
    """{unit_key: (sid, pid, status)} - the latest settlement version of every unit of these series (lol_settlements,
    read-only, bounded IN chunks)."""
    out, ver = {}, {}
    ss = sorted(x for x in sids if x)
    for i in range(0, len(ss), PARAMS):
        part = ss[i:i + PARAMS]
        for unit, v, sid, pid, status in con.execute(
                f"SELECT unit_key, version, sid, pid, status FROM lol_settlements WHERE sid IN ({','.join('?' * len(part))})", part):
            if unit not in ver or v > ver[unit]:
                ver[unit], out[unit] = v, (sid, pid, status)
    return out


def dnp_pairs(con, sids):
    """{(sid, canonical pid)} whose latest settlements (every platform / market / line of that player in that series) are all
    'dnp': the player was in none of the games in scope (settle.py). One played or other unit = not a did-not-play."""
    by = {}
    for sid, pid, status in _latest_units(con, sids).values():
        by.setdefault((sid, pid), set()).add(status)
    return {k for k, sts in by.items() if sts == {"dnp"}}


def _coverage_pass(ul, now_s, cov):
    passes = (list(_meta(ul, "coverage_passes", []) or []) + [{"at": now_s, **cov}])[-COVERAGE_PASSES:]
    with ul:
        _set_meta(ul, "coverage_passes", passes)


def attach_board(b):
    """Copy this cycle's block onto each board.json row of the same market AND the same line (admin board + workspace_lol).
    Off / no blocks: the board dict is not touched."""
    if not on() or not isinstance(b, dict):
        return b
    blocks = LAST.get("blocks") or {}
    if not blocks:
        return b
    for r in b.get("rows") or []:
        x = blocks.get(f"{r.get('platform')}|{r.get('market_key')}")
        if x and _num(r.get("line")) and float(r["line"]) == x["line"]:
            r["line_vs_usual"] = x
    return b


def _days(a, b):
    try:
        return (datetime.fromisoformat(a.replace("Z", "+00:00")) - datetime.fromisoformat(b.replace("Z", "+00:00"))).total_seconds() / 86400
    except (AttributeError, ValueError, TypeError):
        return None


def _minutes(a, b):
    d = _days(a, b)
    return None if d is None else round(d * 1440, 1)


def _std_variant(v):
    return lu.is_standard(v) and v not in (None, "")


def classify(row, closings, sightings, now, verify_min=VERIFY_MIN):
    """One logged line (the latest pre-start side row that names an original side) vs its closing - the same rule as
    sports/expansion_line_usual.classify (a test pins the two to one answer). closings: [{variant, line, seen, revision}] of
    this key + series (every variant stored); sightings: {variant: {line, last_seen}} = the last observation at or before
    the start of the market that closed. -> "available" with movement / toward_side, or "unavailable" with a reason code."""
    out = {"key": row["key"], "event": row["event"], "line_at_grade": row["line"], "start": row["start"], "side": row["side"],
           "forecast_id": row.get("forecast_id"), "model_version": row.get("model_version"), "graded_at": row.get("at"),
           "observed_at": row.get("observed_at"), "offer_revision": row.get("offer_revision"), "variant": row.get("variant"),
           "dir": row.get("dir"), "explained": row.get("explained")}
    start = row["start"]
    if not start or start > now:
        return {**out, "status": "unavailable", "reason": "event_not_started"}
    if not row.get("variant"):
        return {**out, "status": "unavailable", "reason": "variant_unknown"}
    exact = [c for c in closings if c.get("variant") == row["variant"]]
    pre = [c for c in exact if c["seen"] and c["seen"] <= start]
    if pre:
        c = max(pre, key=lambda c: (c["seen"], c.get("id") or 0))
        s = sightings.get(row["variant"]) or {}
        last = s.get("last_seen")
        lead = _minutes(start, last) if last else None
        if not last or last > start or lead is None or lead > verify_min or s.get("line") != c["line"]:
            return {**out, "status": "unavailable", "reason": "no_closing", "detail": "not_seen_near_lock",
                    "closing_seen": c["seen"], "last_seen": last}
        movement = round(float(c["line"]) - float(row["line"]), 4)
        toward = movement if row["side"] == "over" else -movement
        return {**out, "status": "available", "closing": c["line"], "closing_seen": c["seen"], "closing_revision": c.get("revision"),
                "last_seen": last, "lead_min": lead, "movement": movement, "toward_side": round(toward, 4) + 0.0}
    if exact:
        return {**out, "status": "unavailable", "reason": "post_lock_only"}
    if any(not c.get("variant") for c in closings):
        return {**out, "status": "unavailable", "reason": "variant_unknown"}
    if any(v and not _std_variant(v) for v in sightings):
        return {**out, "status": "unavailable", "reason": "alternate_only"}
    return {**out, "status": "unavailable", "reason": "no_closing", "detail": "none_stored"}


def _stats(xs):
    xs = [x for x in xs if _num(x)]
    if not xs:
        return {"n": 0, "mean": None, "median": None}
    return {"n": len(xs), "mean": round(sum(xs) / len(xs), 4), "median": round(median(xs), 4),
            "toward": sum(x > 0 for x in xs), "away": sum(x < 0 for x in xs), "unchanged": sum(x == 0 for x in xs)}


def aggregate(results, without_side, sample=REPORT_SAMPLE):
    """Counts by status / reason, toward_side stats with n (overall, by dir x explained, by original side), samples. lc-4: an
    excluded line (r["excluded"]) keeps its status in the counts and samples but is left out of every toward_side stat."""
    excl = [r for r in results if r.get("excluded")]
    avail = [r for r in results if r["status"] == "available" and not r.get("excluded")]
    reasons = dict.fromkeys(UNAVAILABLE, 0)
    details = {}
    for r in results:
        if r["status"] == "unavailable":
            reasons[r["reason"]] = reasons.get(r["reason"], 0) + 1
            if r.get("detail"):
                details[f"{r['reason']}:{r['detail']}"] = details.get(f"{r['reason']}:{r['detail']}", 0) + 1
    by = {}
    for r in avail:
        k = f"{r['dir'] or 'unmoved'}|{'explained' if r['explained'] else ('unexplained' if r['dir'] else 'n/a')}"
        by.setdefault(k, []).append(r["toward_side"])
    sides = {}
    for r in avail:
        sides.setdefault(r["side"], []).append(r["toward_side"])
    by_ex = _count(r["excluded"] for r in excl)
    return {"label": LABEL, "definition": MOVEMENT_DEF, "lines": len(results) + without_side,
            "without_original_side": without_side, "compared": len(results),
            "available": sum(1 for r in results if r["status"] == "available"),
            "unavailable": sum(reasons.values()), "unavailable_by_reason": reasons, "unavailable_detail": details,
            "excluded": len(excl), "excluded_by_reason": by_ex,
            "excluded_pending": sum(v for k, v in by_ex.items() if k in PENDING),
            "excluded_ineligible": sum(v for k, v in by_ex.items() if k not in PENDING),
            "counted": len(avail), "excluded_rule": EXCLUDED_RULE,
            "toward_side": _stats([r["toward_side"] for r in avail]),
            "toward_side_by_dir_explained": {k: _stats(v) for k, v in sorted(by.items())},
            "toward_side_by_original_side": {k: _stats(v) for k, v in sorted(sides.items())},
            "latest_available": sorted(avail, key=lambda r: r["start"], reverse=True)[:sample],
            "latest_excluded": sorted(excl, key=lambda r: r["start"] or "", reverse=True)[:sample],
            "latest_unavailable": sorted((r for r in results if r["status"] == "unavailable"), key=lambda r: r["start"] or "",
                                         reverse=True)[:sample]}


SIDE_COLS = ("id", "key", "event", "line", "dir", "explained", "codes", "at", "start", "variant", "platform", "market_key",
             "offer_revision", "observed_at", "forecast_id", "model_version", "side", "quote_event_id", "offered_sides")
EXCLUDED_RULE = ("the line's own series must be complete and neither nullified nor forfeited (the usual-line rule), its own "
                 "settlement unit's latest version not dnp / void / link_mismatch, and its original side offered; an excluded "
                 "line keeps its status and values here and is left out of every toward_side stat (counted = available and not "
                 "excluded)")


def exclusion(r, unit):
    """lc-4 (owner item 3): why a compared line stays out of the movement stats, or None. r: a classify() result with
    event_status / offered_sides; unit: (sid, pid, status) of the line's own latest settlement or None."""
    if r.get("offered_sides") and r.get("side") not in str(r["offered_sides"]).split(","):
        return "side_not_offered"
    if r.get("reason") == "event_not_started":
        return None
    st = r.get("event_status")
    if st != "complete":
        return st if st in INELIGIBLE else "no_status_source"
    if unit and unit[2] in VOID_UNIT:
        return VOID_UNIT[unit[2]]
    return None


def _pairs(con, sql_head, keys, extra=()):
    """Rows of `sql_head WHERE (platform, market_key) IN keys` in bounded OR chunks."""
    out = []
    for i in range(0, len(keys), PARAMS // 2):
        part = keys[i:i + PARAMS // 2]
        cond = " OR ".join("(platform = ? AND market_key = ?)" for _ in part)
        out.extend(con.execute(f"{sql_head} ({cond}){extra[0] if extra else ''}", [x for pk in part for x in pk]).fetchall())
    return out


class Budget(Exception):
    """closing_compare ran past its deadline: the caller keeps the previous comparison."""


def closing_compare(con, ul, now, days=REPORT_DAYS, limit=REPORT_LIMIT, verify_min=VERIFY_MIN, results_out=None,
                    sides_con=None, sids=None, budget_s=BUDGET_S):
    """LoL closing comparison (bounded: series starting in the last `days` or later, at most `limit` lines). Unit: the latest
    pre-start side row per (sport, key, event, line) that names an original side - its stored side / line / revision only.
    The closing: the last standard line of the same platform, canonical player, stat, scope and odds type for that series
    (every market linked to it: a relisted market counts), seen at or before the series start; verified when that market was
    still observed within verify_min before the start (market_state.last_seen, a removal before then ends it)."""
    if sids is not None:            # r5 reconcile(): exactly these series, whatever their age (no window)
        evs = sorted({str(x) for x in sids})
        rows = []
        for i in range(0, len(evs), PARAMS):
            part = evs[i:i + PARAMS]
            rows.extend(dict(zip(SIDE_COLS, r)) for r in ul.execute(
                f"SELECT {', '.join(SIDE_COLS)} FROM side WHERE id IN (SELECT MAX(id) FROM side WHERE sport = ? AND event IN "
                f"({','.join('?' * len(part))}) AND at < start GROUP BY key, event, line) ORDER BY id DESC", [SPORT] + part))
    else:
        lo = z((datetime.fromisoformat(now.replace("Z", "+00:00")) - timedelta(days=days)).isoformat())
        rows = [dict(zip(SIDE_COLS, r)) for r in ul.execute(
            f"SELECT {', '.join(SIDE_COLS)} FROM side WHERE id IN (SELECT MAX(id) FROM side WHERE sport = ? AND start >= ? AND "
            "at < start GROUP BY key, event, line) ORDER BY id DESC LIMIT ?", (SPORT, lo, int(limit)))]
    truncated = len(rows) >= int(limit)
    # the unit is the LATEST pre-start row of each line: when it names no side (no forecast for that revision, a display
    # hold) the line is counted apart, never compared on an earlier row's side the board had withdrawn
    without = sum(1 for r in rows if r["side"] not in ("over", "under"))
    rows = [r for r in rows if r["side"] in ("over", "under")]
    t0 = time.monotonic()

    def check():
        if time.monotonic() - t0 > budget_s:
            raise Budget()
    sids = sorted({r["event"] for r in rows})
    want = {"|".join(str(r["key"]).split("|")[:-3]) for r in rows}          # only the logged players' markets are read
    links, cache = {}, {}
    for i in range(0, len(sids), PARAMS):
        part = sids[i:i + PARAMS]
        for p, k, sid, pid in con.execute(f"SELECT platform, market_key, sid, pid FROM market_links WHERE status = 'matched' AND sid IN "
                                          f"({','.join('?' * len(part))})", part):
            cp = _canon(con, cache, pid)
            if cp in want:
                links[(p, k)] = (sid, cp)
        check()
    keys = sorted(links)
    closings, by_market = {}, {}
    for cid, p, k, stat, scope, odds, line, seen, ev in _pairs(ul, "SELECT id, platform, market_key, stat, scope, odds_type, line, "
                                                                   "seen, ev_id FROM closings WHERE", keys):
        sid, pid = links[(p, k)]
        c = {"variant": odds, "line": line, "seen": seen, "revision": ev, "id": ev, "market": (p, k), "cid": cid}
        closings.setdefault((pid, stat, scope, p, sid), []).append(c)
    check()
    state = {(p, k): last for p, k, last in _pairs(con, "SELECT platform, market_key, last_seen FROM market_state WHERE", keys)}
    removed = {}
    for p, k, t in _pairs(con, "SELECT platform, market_key, observed_at FROM market_events WHERE event = 'removed' AND", keys):
        removed.setdefault((p, k), []).append(z(t))
    check()
    alts = {}
    for p, k, odds, stat, scope, last in _pairs(ul, "SELECT platform, market_key, odds_type, stat, scope, last_seen FROM alt_seen WHERE", keys):
        sid, pid = links[(p, k)]
        alts.setdefault((pid, stat, scope, p, sid), {})[odds or "alternate"] = {"line": None, "last_seen": last}
    results, keep_rows, chosen = [], [], []
    for r in rows:
        parts = str(r["key"]).split("|")
        if len(parts) < 4:
            continue
        keep_rows.append(r)
        pid, stat, scope, platform = "|".join(parts[:-3]), parts[-3], parts[-2], parts[-1]
        ck = (pid, stat, scope, platform, r["event"])
        cl = closings.get(ck, [])
        start = r["start"]
        sights = dict(alts.get(ck, {}))
        pre = [c for c in cl if c["variant"] == r["variant"] and c["seen"] and start and c["seen"] <= start]
        if pre:
            c = max(pre, key=lambda c: (c["seen"], c["id"] or 0))
            # the last moment the closing market was on the board, capped at the start: its last poll, or its first
            # removal after this closing was seen (a market relisted later keeps its earlier removals out of it)
            gone = [t for t in removed.get(c["market"], ()) if t and t >= c["seen"]]
            ends = [t for t in [z(state.get(c["market"]))] + ([min(gone)] if gone else []) if t]
            last = min(ends + [start]) if ends else None
            sights[r["variant"]] = {"line": c["line"], "last_seen": last}
        r["explained"] = None if r["explained"] is None else bool(r["explained"])
        chosen.append(c if pre else None)          # lc-6: the closing classify compares (same pick: max (seen, id))
        results.append(classify(r, [{k: v for k, v in c.items() if k not in ("market", "cid")} for c in cl], sights, now,
                                verify_min))
    # lc-3: the series' c_series status rides along as a field (availability is the classifier's alone)
    est = {}
    for i in range(0, len(sids), PARAMS):
        part = sids[i:i + PARAMS]
        for sid, nul, ff, sst in con.execute(f"SELECT sid, nullified, ff, status FROM c_series WHERE sid IN ({','.join('?' * len(part))})",
                                             part):
            est[sid] = series_status(sst, nul, ff)[0]
    units = _latest_units(con, sids)
    gcat = _graded_categories(con, keep_rows)
    ccat = closing_categories(con, sides_con, [(c["cid"], c["market"][0], c["market"][1], c["revision"], c["line"], r["start"])
                                               for r, c in zip(keep_rows, chosen) if c is not None and r["start"] and r["start"] <= now],
                              now) if any(chosen) else {}
    for r, src, c in zip(results, keep_rows, chosen):
        r["event_status"] = est.get(r["event"])
        r["compared_at"] = now
        r["offered_sides"] = src.get("offered_sides")
        r["excluded"] = exclusion(r, units.get(f"{src.get('platform')}|{src.get('market_key')}|{src.get('line')}"))
        # lc-6: the graded offer's and the closing's side categories, each from its own stored revision
        r["graded_category"] = gcat.get(src["id"], lu.UNVERIFIED_SIDES)
        r["closing_category"] = ccat.get((int(c["cid"]), src["start"])) if c is not None else None
        if r["status"] == "available":
            if r["closing_category"] is None:
                r["sides_check"], r["sides_uncertain"] = "uncertain", "closing_sides_pending"
            else:
                r["sides_check"] = lu.sides_check(r["graded_category"], r["closing_category"])
                if r["sides_check"] == "uncertain":
                    g_un = r["graded_category"] == lu.UNVERIFIED_SIDES
                    c_un = r["closing_category"] == lu.UNVERIFIED_SIDES
                    r["sides_uncertain"] = ("neither_recorded" if g_un and c_un else "graded_sides_not_recorded" if g_un
                                            else "closing_sides_not_recorded")
            if not r["excluded"] and r["sides_check"] == "differs":
                r["excluded"] = "side_category_differs"      # a one-sided offer is never a line move of a two-sided one
            elif not r["excluded"] and r["sides_check"] == "uncertain":
                r["excluded"] = "unverified_sides"           # reported apart (aggregate "uncertain"), never in the verified stats
    out = aggregate(results, without)
    # lc-6 (outside aggregate, which stays the shared spec): uncertain historical comparisons - a record that does not establish
    # its sides - apart from the verified ones, with their own count, reasons and toward_side; and the category pairs excluded
    unc = [r for r in results if r.get("excluded") == "unverified_sides" and r["status"] == "available"]
    out["uncertain"] = {"n": len(unc), "by_reason": _count(r.get("sides_uncertain") or "unknown" for r in unc),
                        "toward_side": _stats([r["toward_side"] for r in unc])}
    out["side_category_differs"] = _count(f"{r.get('graded_category')}|{r.get('closing_category')}" for r in results
                                          if r.get("excluded") == "side_category_differs")
    out.update(sport=SPORT, at=now, window_days=days, verify_min=verify_min, limit=limit, truncated=truncated,
               kind="closing_comparison", compares=CLOSE_LABEL, compared_at=now, sides_rule=SIDES_RULE,
               by_event_status=_count(r.get("event_status") or "none" for r in results))
    if results_out is not None:
        results_out.extend(results)
    return out


SIDES_RULE = ("lc-6: a line is compared only with a closing of the SAME side category, each read from its own stored "
              "market_events revision (listed_sides): the graded offer's quote revision (else its offer revision) and the closing's "
              "last revision before the start (closing_sides). Different categories: excluded side_category_differs (never a line "
              "move). Either not established: uncertain - excluded unverified_sides from every verified stat and counted apart "
              "(uncertain: n, by reason, its own toward_side).")


def _graded_categories(con, rows):
    """lc-6: {side row id: category} of the graded offer from its own stored revision: the forecast's quote event (the
    market_events row the forecast was made on), else the side row's offer revision (the market's revision at the cycle) - a
    revision counts only when it is a row of that same platform and market."""
    want = {}
    for r in rows:
        evs = []
        for v in (r.get("quote_event_id"), r.get("offer_revision")):
            try:
                evs.append(int(v))
            except (TypeError, ValueError):
                continue
        if evs:
            want[r["id"]] = (evs, (r.get("platform"), r.get("market_key")))
    ids = sorted({e for evs, _ in want.values() for e in evs})
    got = {}
    for i in range(0, len(ids), PARAMS):
        part = ids[i:i + PARAMS]
        for eid, platform, market, sides in con.execute(
                f"SELECT id, platform, market_key, sides FROM market_events WHERE id IN ({','.join('?' * len(part))})", part):
            got[eid] = ((platform, market), side_category(platform, sides))
    out = {}
    for rid, (evs, pm) in want.items():
        for e in evs:
            if e in got and got[e][0] == pm:
                out[rid] = got[e][1]
                break
    return out


RECON_PAGE = 2000           # r5: lol_settlements rows one reconcile() reads (its cursor resumes)
RECON_BUDGET_S = 10.0       # r5: one reconcile() comparison's time budget (the worker's summary step)
RECON_SKIP_AFTER = 3        # r5: a single settlement row whose comparison fails this many times at page size 1 is skipped (recorded)
RECON_SKIPPED_KEEP = 200


def reconcile(con, w, now, page=RECON_PAGE, days=REPORT_DAYS, budget_s=RECON_BUDGET_S):
    """r5 (owner 2026-11-30: settlement corrections older than four days through a bounded reconciliation, appended, never
    overwritten). The usual line re-reads every prior series' latest settlement each cycle (dnp_pairs: no age limit) and the
    closing comparison re-checks the lines of the last `days` days each rebuild; a correction to a line OLDER than that window
    is reached here: a persisted cursor (meta recon_settlement_id) walks lol_settlements (append-only, versioned, id order) one
    page per call; the series of the new versions whose logged lines start before the window are compared again (no window)
    and their closing_compare records appended on change (compare_write: a duplicate or re-applied correction appends
    nothing). The cursor moves only after the records are committed, so an interrupted call re-reads the same page and the
    append-on-change rule keeps every record exactly once. A page whose comparison fails (time budget, database error) keeps
    the cursor and is retried at half the size next call (meta recon_fail); a single row that still fails RECON_SKIP_AFTER
    times is skipped and listed (meta recon_skipped: id, series, error, time) so one bad row never pins the cursor. -> counts."""
    cur = int(_meta(w, "recon_settlement_id", 0) or 0)
    fail = _meta(w, "recon_fail", None) or {}
    tries = int(fail.get("n") or 0) if fail.get("cursor") == cur else 0
    size = max(1, int(page) >> min(tries, 30))
    got = con.execute("SELECT id, sid FROM lol_settlements WHERE id > ? ORDER BY id LIMIT ?", (cur, size)).fetchall()
    out = {"cursor": cur, "page": size, "read": len(got), "series": 0, "compared": 0, "appended": 0,
           "caught_up": len(got) < size, "skipped_total": len(_meta(w, "recon_skipped", []) or [])}
    if not got:
        return out
    lo = z((datetime.fromisoformat(now.replace("Z", "+00:00")) - timedelta(days=days)).isoformat())
    sids = sorted({sid for _, sid in got if sid})
    try:
        old = set()
        for i in range(0, len(sids), PARAMS):
            part = sids[i:i + PARAMS]
            old.update(r[0] for r in w.execute(f"SELECT DISTINCT event FROM side WHERE sport = ? AND start < ? AND event IN "
                                               f"({','.join('?' * len(part))})", [SPORT, lo] + part))
        out["series"] = len(old)
        if old:
            res = []
            closing_compare(con, w, now, results_out=res, sides_con=w, sids=old, budget_s=budget_s)
            out["compared"] = len(res)
            out["appended"] = compare_write(w, res, now)
    except (Budget, sqlite3.Error) as e:
        out["error"] = type(e).__name__
        if size == 1 and int(fail.get("n1") or 0) + 1 >= RECON_SKIP_AFTER and fail.get("cursor") == cur:
            skipped = (_meta(w, "recon_skipped", []) or []) + [{"id": got[0][0], "sid": got[0][1], "error": out["error"], "at": now}]
            with w:
                _set_meta(w, "recon_skipped", skipped[-RECON_SKIPPED_KEEP:])
                _set_meta(w, "recon_fail", None)
                _set_meta(w, "recon_settlement_id", got[0][0])
            out.update(cursor=got[0][0], skipped=got[0][0], skipped_total=len(skipped))
            return out
        n1 = int(fail.get("n1") or 0) + 1 if size == 1 and fail.get("cursor") == cur else 0
        with w:
            _set_meta(w, "recon_fail", {"cursor": cur, "n": tries + 1, "n1": n1, "error": out["error"], "at": now})
        return out
    with w:
        _set_meta(w, "recon_settlement_id", got[-1][0])
        _set_meta(w, "recon_fail", None)
    out["cursor"] = got[-1][0]
    return out


def _count(xs):
    out = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return dict(sorted(out.items()))


CMP_COLS = ("sport", "key", "event", "line_at_grade", "forecast_id", "side", "variant", "graded_at", "start", "status", "reason",
            "detail", "closing", "closing_seen", "last_seen", "movement", "toward_side", "event_status", "excluded",
            "graded_category", "closing_category", "sides_check")
CMP_STATE = ("forecast_id", "side", "status", "reason", "detail", "closing", "closing_seen", "last_seen", "movement",
             "toward_side", "event_status", "excluded", "sides_check")


def _cmp_val(rec, c):
    v = rec.get(c)
    return None if v is None else str(v) if c == "forecast_id" else v


def compare_write(ul, results, now):
    """The closing comparison's own append-only record (closing_compare table): a row per (key, series, line at grade) when
    none exists or the latest differs in any of CMP_STATE. Separate from the side rows (the usual-line record), with its own
    timestamps (graded_at = the side row's grade time, closing_seen, last_seen, compared_at). -> rows inserted."""
    latest = {}
    evs = sorted({r["event"] for r in results})
    for i in range(0, len(evs), PARAMS):
        part = evs[i:i + PARAMS]
        for row in ul.execute(
                f"SELECT key, event, line_at_grade, {', '.join(CMP_STATE)} FROM closing_compare WHERE id IN (SELECT MAX(id) "
                f"FROM closing_compare WHERE sport = ? AND event IN ({','.join('?' * len(part))}) GROUP BY key, event, "
                "line_at_grade)", [SPORT] + part):
            latest[(row[0], row[1], row[2])] = tuple(row[3:])
    n = 0
    with ul:
        for r in results:
            rec = dict(r, sport=SPORT)
            k = (rec["key"], rec["event"], rec["line_at_grade"])
            st = tuple(_cmp_val(rec, c) for c in CMP_STATE)
            if latest.get(k) == st:
                continue
            ul.execute(f"INSERT INTO closing_compare ({', '.join(CMP_COLS)}, compared_at) VALUES "
                       f"({','.join('?' * len(CMP_COLS))},?)", tuple(_cmp_val(rec, c) for c in CMP_COLS) + (now,))
            latest[k] = st
            n += 1
    return n


MOVED_RULE = ("lc-6: a moved line is in the verified headline when its latest side row was computed under the side rule "
              "(side_category stored: its usual line counts only prior closings of the line's own category); a row written before "
              "is kept unchanged and left out of the verified headline and its denominator (computed_before_side_rule).")


def _moved_split(ul, last):
    """lc-6 owner audit: the moved lines (latest row per line, dir set) - verified (side rule) vs excluded, with the reason."""
    out = {"rule": MOVED_RULE, "verified": {"moved": 0, "unexplained": 0, "by_side_category": {}}, "excluded": {}}
    if "side_category" not in {r[1] for r in ul.execute("PRAGMA table_info(side)")}:
        out["excluded"]["computed_before_side_rule"] = ul.execute(f"SELECT COUNT(*) FROM side WHERE {last} AND dir IS NOT NULL").fetchone()[0]
        return out
    for cat, expl, n in ul.execute(f"SELECT side_category, explained, COUNT(*) FROM side WHERE {last} AND dir IS NOT NULL "
                                   "GROUP BY side_category, explained"):
        if cat in lu.SIDE_CATEGORIES[:3]:
            v = out["verified"]
            v["moved"] += n
            v["unexplained"] += 0 if expl else n
            v["by_side_category"][cat] = v["by_side_category"].get(cat, 0) + n
        else:
            why = "computed_before_side_rule" if cat is None else lu.UNVERIFIED_SIDES
            out["excluded"][why] = out["excluded"].get(why, 0) + n
    v = out["verified"]
    v["unexplained_rate"] = round(v["unexplained"] / v["moved"], 4) if v["moved"] else None
    return out


def _has(ul, table):
    return ul.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone() is not None


def summary(path=None, limit=LATEST_UNEXPLAINED, con=None, now=None, every_s=REPORT_EVERY_S):
    """The bounded admin view (worker writes it as line_usual.json; /admin/lol/line_usual.json serves the file). With con
    (lol.db, worker only) it also carries the closing comparison, rebuilt at most every every_s (else the cached one)."""
    p = Path(path or db_path())
    if not p.exists():
        return {"sport": SPORT, "rows": 0, "note": "not written yet"}
    ul = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
    try:
        last = "id IN (SELECT MAX(id) FROM side GROUP BY sport, key, event, line)"   # the latest row per line = what the card shows
        n, moved, unexplained = ul.execute(f"SELECT COUNT(*), SUM(dir IS NOT NULL), SUM(dir IS NOT NULL AND explained = 0) FROM side WHERE {last}").fetchone()
        closings = ul.execute("SELECT COUNT(*), MIN(seen), MAX(seen) FROM closings").fetchone()
        codes = {}
        for (c,) in ul.execute(f"SELECT codes FROM side WHERE {last} AND dir IS NOT NULL AND codes != '' ORDER BY id DESC LIMIT 5000"):
            for x in c.split(","):
                codes[x] = codes.get(x, 0) + 1
        latest = [dict(zip(("key", "event", "line", "usual", "n", "gap", "dir", "at", "forecast_id", "side"), r)) for r in ul.execute(
            f"SELECT key, event, line, usual, n, gap, dir, at, forecast_id, side FROM side WHERE {last} AND dir IS NOT NULL AND explained = 0 "
            "ORDER BY id DESC LIMIT ?", (int(limit),))]
        passes = _meta(ul, "coverage_passes", []) or []
        erows = ul.execute("SELECT event, status, detail, start, checked_at FROM eligibility WHERE id IN (SELECT MAX(id) FROM "
                           "eligibility GROUP BY event) ORDER BY id DESC").fetchall() if _has(ul, "eligibility") else []
        elig = {"rule": ELIG_LABEL, "events": len(erows), "by_status": _count(r[1] for r in erows),
                "history_rows": ul.execute("SELECT COUNT(*) FROM eligibility").fetchone()[0] if erows else 0,
                "latest_not_counted": [dict(zip(("event", "status", "detail", "start", "checked_at"), r)) for r in erows
                                       if r[1] != "complete"][:REPORT_SAMPLE]}
        moved_split = _moved_split(ul, last)
        cs = ({"rule": SIDES_RULE, "by_category": dict(ul.execute("SELECT category, COUNT(*) FROM closing_sides GROUP BY category")
                                                       .fetchall()),
               "by_basis": dict(ul.execute("SELECT basis, COUNT(*) FROM closing_sides GROUP BY basis").fetchall())}
              if _has(ul, "closing_sides") else None)
        cmp_doc = REPORT.get("doc")
        if con is not None and (cmp_doc is None or REPORT.get("mono") is None or time.monotonic() - REPORT["mono"] >= every_s):
            try:
                at = z(now) if now else z(datetime.now(timezone.utc).isoformat())
                results = []
                # its own record (worker only: summary() reads the store read-only, the write has its own connection)
                w = connect(p)
                try:
                    cmp_doc = closing_compare(con, ul, at, results_out=results, sides_con=w)
                    cmp_doc["records_written"] = compare_write(w, results, at)
                    try:                                                  # r5: corrections to lines older than the window
                        cmp_doc["reconcile"] = reconcile(con, w, at)      # (its own failures are handled and recorded inside)
                    except sqlite3.Error as e:                            # e.g. lol_settlements unreadable: the window report stands
                        cmp_doc["reconcile"] = {"error": type(e).__name__}
                    cmp_doc["records"] = w.execute("SELECT COUNT(*) FROM closing_compare WHERE sport = ?", (SPORT,)).fetchone()[0]
                finally:
                    w.close()
                REPORT.update(mono=time.monotonic(), doc=cmp_doc)
            except Budget:          # past its deadline: the previous comparison stays (marked), retried next cycle
                REPORT["mono"] = time.monotonic()
                cmp_doc = dict(cmp_doc or {}, stale=True, note="last rebuild ran past its time budget")
    finally:
        ul.close()
    moved, unexplained = moved or 0, unexplained or 0
    out = {"sport": SPORT, "version": lu.VERSION, "flag": on(), "at": LAST.get("at"), "comparisons": COMPARISONS,
           "kind": "usual_line", "compares": USUAL_LABEL, "eligibility": elig, "rows": n, "moved": moved,
           "unexplained": unexplained, "unexplained_rate": round(unexplained / moved, 4) if moved else None, "codes": codes,
           # every reason is context (weight 0): no model contribution is recorded for any forecast revision
           "reasons_role": "context", "model_contribution_recorded": False,
           "closings": {"rows": closings[0], "first_seen": closings[1], "last_seen": closings[2]}, "latest_unexplained": latest,
           "moved_lines": moved_split, "closing_sides": cs,
           "coverage": {"buckets": list(COVERAGE), "passes": passes,
                        "actual": (passes[-1].get("actual") if passes else None), "actual_rule": ACTUAL_RULE}}
    if cmp_doc is not None:
        out["closing_comparison"] = cmp_doc
    return out
