"""lu-1 for soccer and tennis: closing lines, the "line vs usual" block per standard offer, and the side store.

Owner 2026-11-29: "if a line is higher than usual there must be a reason; we must figure out that reason whenever we grade."

Worker only (expansion_research._publish, after the research queue): nothing here runs on a member request, reads a provider
or moves a side, chance, letter, stake, forecast id or model tag (every reason is weight 0, owner grading-factor rule).

- closings: one row per change of a STANDARD line (PrizePicks standard, Underdog balanced; demons / goblins never) per
  platform x canonical player x stat x scope x canonical event, observed while the offer is on the board (always before its
  listed start). Each row keeps the grade-time facts of that event (ctx: best_of, opponent rank, last match date),
  so a later "vs those matches" comparison reads what was known then, never a later file. The usual line of an event is
  its latest row (line_usual.usual: latest seen per event).
- side: the append-only research / admin record (line_usual.side_row columns + the event start). A row is inserted when no row
  exists yet for (sport, key, event, line) or when the LATEST row of that (sport, key, event, line) differs in any of dir, codes,
  usual, n, gap, explained (A -> B -> A writes three rows; a line that stops being moved gets a row with dir NULL), so the latest
  row always equals what the card shows now. Never updated or deleted; summaries read the latest row per (sport, key, event, line).
- One SQLite file per sport (<expansion>/<sport>/line-usual.db), apart from quotes.db (its 250 MB cap pauses or skips
  revisions; standard closings must never pause with it). Bounded: indexed, small rows, closings older than KEEP_DAYS pruned; side rows are never deleted.

lu-2 additions (owner 2026-11-29, research/eval_1129/PREREG_LX2_AMEND1.md), by ADD COLUMN / new tables only (no existing row
is touched):
- each side row carries the exact forecast revision on the published board at grade time (forecast id, model version, the
  ORIGINAL selected side, the offer id + revision and its observed time), read from forecasts.json and never recomputed. A new
  forecast id, side or offer revision is a change, so the latest row always names the revision the card shows;
- closings carry the market variant, offer id and revision; sightings keep the last pre-start observation of each
  (platform, player, stat, scope, event, variant): the proof that a closing line was still on the board near the start;
- closing_compare: the original side vs the verified closing of the SAME book, event, player, stat, period and variant,
  observed at or before the start - "available" with the movement, else "unavailable" with a reason code (never zero
  movement). It describes line movement after the grade, relative to the original side; it is not evidence of profit or
  accuracy;
- coverage: every pre-start board line of a pass lands in exactly one bucket (with a usual line, or why it has none).
The report (summary + closing comparison + the last coverage passes) is built in this worker pass at most every
REPORT_EVERY_S and saved to <dir>/line-usual-report.json; the admin route serves that file and never queries the store.

lc-3 (owner 2026-11-29, items 2 and 5), new tables only:
- eligibility: a prior closing counts toward the usual line only when its event has a definite final status at the stored
  start and the player was not voided as did-not-play (rules + sources at ELIGIBLE_STATUS below); fail closed, closings rows
  unchanged, each status change appended;
- closing_compare: the closing comparison ("this pick's original line versus this event's closing line") is its own
  append-on-change record with its own timestamps, apart from the side rows ("current line versus prior games' closing
  lines"); the report labels both (COMPARISONS).

lc-4 (owner 2026-11-29 round 4, items 1, 3 and 7), ADD COLUMN only:
- available sides: closings and sightings carry `sides` and side rows `offered_sides` (the sides the book lists on that exact
  line: "over", "under" or "over,under"). A one-sided standard line is kept (its line value is the book's standard line, the
  closing-line history uses it); a NULL stored before lc-4 is never a change (no rewrite burst). A side row never names an
  original side the line does not offer (the expansion grader grades offered sides only; this is a second guard), so no
  unavailable side reaches the closing comparison or an export. Nothing in lu-1 computes a no-vig chance or needs both prices.
- closing comparison exclusions: a compared line whose event is not eligible under the usual-line rule (eligible(): not a
  definite final at its stored start, cancelled / postponed / walkover / retired ..., or the player voided as did-not-play), or
  whose original side is not offered, keeps its classifier result unchanged and gets `excluded` = that reason code; excluded
  lines stay out of the movement stats and are counted by reason (pending = no definite status yet, apart from definite
  ineligible outcomes). The report refreshes the comparison events' statuses itself (bounded, the same readers).
- actual coverage (stats["coverage"]["actual"], kept with each pass): per platform, unique players with a pre-start line,
  unique resolved standard keys (player, stat, period, platform), each key's number of DISTINCT eligible prior events (events,
  never rows / revisions / books / markets; 0 / 1 / 2 / 3+), lines with a usual line (>= MIN_EVENTS such events) and moved lines.

lc-6 (owner 2026-11-30: "keep legitimate one-sided offers in their own category"), new table + ADD COLUMN only:
- line category of every closing and current line from the sides that exact line LISTS (sides / offered_sides):
  two_sided_standard ("over,under"), one_sided_over / one_sided_under, or unverified_sides (no side information - a row
  stored before lc-4 - unless its OWN quote revision in quotes.db establishes it: closings_sides, appended with the
  revision it was read from, at most SIDES_PER_PASS closings per pass, never by changing a closings row). A usual line
  reads ONLY prior events whose closing (the latest row per event, the row usual() uses) is of the SAME verified
  category; unverified priors are preserved and left out of the verified usual line, its moved count and its
  denominator. stats["coverage"]["lc6"] per platform: lines by category, verified lines / moved, uncertain lines (the
  usual would need unverified priors) / moved under them, the lc-4 rule's moved lines split by what they depended on,
  prior events excluded by reason. A line whose earlier side row carried a usual line and that has none now gets a
  withdrawn side row (usual / dir NULL), so the latest side row always matches the card.
- closing comparison: a compared line also needs the same verified category at grade (offered_sides) and at close
  (the closing row's sides): category_changed / sides_unverified are exclusions (never a movement); the unverified
  ones are reported apart as uncertain_historical. New comparison rows carry rule 'lc-6'.

SCOUT_LINE_USUAL=0 switches it off: nothing is read or written and research.json / the board bytes are as before.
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

from . import line_usual as lu

FLAG = "SCOUT_LINE_USUAL"
DB_NAME = "line-usual.db"
BUDGET_S = 3.0              # the post-pass's own cap inside research publish (one bulk read + the writes)
KEEP_DAYS = 120             # closings older than this are pruned (the usual line needs the last 10 events only)
PARAMS = 400                # SQLite parameters per IN (...) chunk
BLOCK_BYTES = 250_000       # research.json budget of the line_usual map (inside saved()'s 4,000,000-byte read limit)
LATEST_UNEXPLAINED = 60
REPORT_FILE = "line-usual-report.json"
REPORT_EVERY_S = 300        # the admin report is rebuilt at most every 5 minutes, in this worker pass (never per request)
REPORT_DAYS = 45            # closing comparison: lines of events that start in the last 45 days (or later)
REPORT_LIMIT = 20000        # ... at most this many lines per sport
REPORT_SAMPLE = 60          # rows listed per status in the report (the counts cover every line)
VERIFY_MIN = 120            # a closing is verified only when that line was still seen within 120 min before the start
COVERAGE_PASSES = 48        # per-pass coverage kept in the report
UNAVAILABLE = ("no_closing", "post_lock_only", "alternate_only", "variant_unknown", "event_not_started")
# coverage buckets: every pre-start board line of a pass lands in exactly one (with_usual, or the reason it has none)
COVERAGE = ("with_usual", "fewer_than_3_events", "alternate_line", "unsupported_period", "no_history_source",
            "identity_unresolved", "stale_or_missing_price", "folded_duplicate", "budget_not_reached", "sides_unverified")
LABEL = "line movement after the grade, relative to the original side"
# lc-3 (owner item 5): the two comparisons are kept apart - their own records, labels and timestamps
USUAL_LABEL = "current line versus prior games' closing lines"
CLOSE_LABEL = "this pick's original line versus this event's closing line"
COMPARISONS = {
    "usual_line": {"label": USUAL_LABEL, "record": "side (append-only; one row per change of a line's usual-line block)",
                   "inputs": "closings of PRIOR events (this event excluded) that pass the eligibility rule",
                   "timestamps": {"at": "the pass that computed the usual line (before the start)",
                                  "first / last": "starts of the earliest / latest prior event behind the usual",
                                  "start": "this event's listed start"},
                   "report_keys": ["summary", "coverage", "eligibility"]},
    "closing_comparison": {"label": CLOSE_LABEL,
                           "record": "closing_compare (append-only; one row per change of a line's comparison)",
                           "inputs": "the side row's original line and side at grade vs THIS event's verified closing",
                           "timestamps": {"graded_at": "when the original line was graded (the side row's at)",
                                          "closing_seen": "when the closing line was observed (at or before the start)",
                                          "last_seen": "the last pre-start sighting that verifies the closing",
                                          "compared_at": "when this comparison was computed"},
                           "report_keys": ["closing_comparison"]}}
MOVEMENT_DEF = ("movement = closing line - line at grade; toward_side = movement for an original Over, -movement for an "
                "original Under (positive = the line moved the way the original side pointed). Not evidence of profit or accuracy.")

# The member-text hedge list (card_grade_inputs.HEDGE; this package imports no hub module, a test pins the two equal).
HEDGE = re.compile(r"\b(unconfirmed|may|likely|pending|unknown|questionable|doubtful|probable|day[-_ ]to[-_ ]day|uncertain|"
                   r"not validated|no bet|not available|yet)\b", re.I)

# Stats where a weaker opponent means MORE of the stat for the player (tennis). Totals of both players (games_played,
# sets_played, tie_breakers_played) and errors (double_faults) are left out: the direction is not one-way.
OPPONENT_UP = {"aces", "games_won", "breakpoints_won", "sets_won", "fantasy_tennis"}
FORM_ABS, FORM_REL = 0.5, 0.10      # form_up / form_down: last-5 average vs the usual line, at least this far
REST_MIN_DAYS = 3                   # rest_change: this match's days since the last stored match vs the usual-line games' median
RANK_RATIO, RANK_MIN = 2.0, 20      # opponent_weaker / stronger: rank at least 2x (and 20 places) away from those opponents' median

SCHEMA = """
CREATE TABLE IF NOT EXISTS closings (id INTEGER PRIMARY KEY, platform TEXT NOT NULL, player TEXT NOT NULL, stat TEXT NOT NULL,
    scope TEXT NOT NULL, event TEXT NOT NULL, start TEXT NOT NULL, line REAL NOT NULL, seen TEXT NOT NULL, ctx TEXT);
CREATE INDEX IF NOT EXISTS closings_key ON closings (player, stat, scope, platform, start);
CREATE INDEX IF NOT EXISTS closings_event ON closings (event);
CREATE TABLE IF NOT EXISTS side (id INTEGER PRIMARY KEY, version TEXT, sport TEXT NOT NULL, key TEXT NOT NULL, event TEXT NOT NULL,
    line REAL, usual REAL, n INTEGER, gap REAL, dir TEXT, explained INTEGER, codes TEXT, at TEXT NOT NULL, start TEXT);
DROP INDEX IF EXISTS side_once;
CREATE INDEX IF NOT EXISTS side_at ON side (sport, at);
CREATE TRIGGER IF NOT EXISTS side_no_update BEFORE UPDATE ON side BEGIN SELECT RAISE(ABORT, 'side is append-only'); END;
CREATE TRIGGER IF NOT EXISTS side_no_delete BEFORE DELETE ON side BEGIN SELECT RAISE(ABORT, 'side is append-only'); END;
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS sightings (platform TEXT NOT NULL, player TEXT NOT NULL, stat TEXT NOT NULL, scope TEXT NOT NULL,
    event TEXT NOT NULL, variant TEXT NOT NULL, line REAL, offer_id TEXT, revision TEXT, start TEXT, last_seen TEXT NOT NULL,
    PRIMARY KEY (platform, player, stat, scope, event, variant));
CREATE INDEX IF NOT EXISTS sightings_event ON sightings (event);
CREATE TABLE IF NOT EXISTS eligibility (id INTEGER PRIMARY KEY, event TEXT NOT NULL, player TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL, detail TEXT, source TEXT NOT NULL, start TEXT, known_at TEXT, checked_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS eligibility_key ON eligibility (event, player, id);
CREATE TRIGGER IF NOT EXISTS eligibility_no_update BEFORE UPDATE ON eligibility BEGIN SELECT RAISE(ABORT, 'eligibility is append-only'); END;
CREATE TRIGGER IF NOT EXISTS eligibility_no_delete BEFORE DELETE ON eligibility BEGIN SELECT RAISE(ABORT, 'eligibility is append-only'); END;
CREATE TABLE IF NOT EXISTS closing_compare (id INTEGER PRIMARY KEY, sport TEXT NOT NULL, key TEXT NOT NULL, event TEXT NOT NULL,
    line_at_grade REAL, forecast_id TEXT, side TEXT, variant TEXT, graded_at TEXT, start TEXT, status TEXT NOT NULL, reason TEXT,
    detail TEXT, closing REAL, closing_seen TEXT, last_seen TEXT, movement REAL, toward_side REAL, event_status TEXT,
    compared_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS closing_compare_key ON closing_compare (sport, key, event, line_at_grade, id);
CREATE TABLE IF NOT EXISTS closings_sides (id INTEGER PRIMARY KEY, closing_id INTEGER NOT NULL, platform TEXT, offer_id TEXT,
    revision TEXT, sides TEXT, category TEXT NOT NULL, reason TEXT, source TEXT, at TEXT NOT NULL, evidence_rid INTEGER,
    evidence_field TEXT);
CREATE INDEX IF NOT EXISTS closings_sides_cl ON closings_sides (closing_id, id);
CREATE TRIGGER IF NOT EXISTS closings_sides_no_update BEFORE UPDATE ON closings_sides BEGIN SELECT RAISE(ABORT, 'closings_sides is append-only'); END;
CREATE TRIGGER IF NOT EXISTS closings_sides_no_delete BEFORE DELETE ON closings_sides BEGIN SELECT RAISE(ABORT, 'closings_sides is append-only'); END;
CREATE TRIGGER IF NOT EXISTS closing_compare_no_update BEFORE UPDATE ON closing_compare BEGIN SELECT RAISE(ABORT, 'closing_compare is append-only'); END;
CREATE TRIGGER IF NOT EXISTS closing_compare_no_delete BEFORE DELETE ON closing_compare BEGIN SELECT RAISE(ABORT, 'closing_compare is append-only'); END;
"""
SIDE_ADD = {"variant": "TEXT", "offer_id": "TEXT", "offer_revision": "TEXT", "observed_at": "TEXT", "forecast_id": "TEXT",
            "model_version": "TEXT", "side": "TEXT", "offered_sides": "TEXT"}
CLOSINGS_ADD = {"variant": "TEXT", "offer_id": "TEXT", "revision": "TEXT", "sides": "TEXT"}
SIGHTINGS_ADD = {"sides": "TEXT"}
COMPARE_ADD = {"excluded": "TEXT", "rule": "TEXT", "grade_category": "TEXT", "close_category": "TEXT"}
# lc-4: closing-comparison exclusions with no definite status yet (re-read every report) vs definite ineligible outcomes
PENDING = ("no_status_source", "no_record", "not_final", "start_unknown")


def on():
    return os.environ.get(FLAG, "1") != "0"


def z(s):
    """Any ISO UTC time -> 'YYYY-MM-DDTHH:MM:SSZ' (string comparisons in line_usual.usual need one format)."""
    if not s:
        return None
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    d = d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _days(a, b):
    try:
        return (datetime.fromisoformat(a.replace("Z", "+00:00")) - datetime.fromisoformat(b.replace("Z", "+00:00"))).total_seconds() / 86400
    except (AttributeError, ValueError, TypeError):
        return None


def connect(directory):
    p = Path(directory)
    p.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(p / DB_NAME), timeout=10)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    side_migrate(con)
    return con


SIDE_CMP = ("dir", "codes", "usual", "n", "gap", "explained", "forecast_id", "side", "offer_revision")
SIDE_EXTRA = ("variant", "offer_id", "offer_revision", "observed_at", "forecast_id", "model_version", "side", "offered_sides")


def sides_of(offer):
    """lc-4: the sides this exact line lists ('over', 'under' or 'over,under'), or None when the offer names none."""
    got = sorted(k for k in (offer.get("sides") or {}) if k in ("over", "under"))
    return ",".join(got) or None


TWO_SIDED, ONE_OVER, ONE_UNDER, UNVERIFIED = "two_sided_standard", "one_sided_over", "one_sided_under", "unverified_sides"
VERIFIED = (TWO_SIDED, ONE_OVER, ONE_UNDER)
CMP_RULE = "lc-6"
SIDES_PER_PASS = 200        # closings without recorded sides established from quotes.db per pass (bounded, newest first)


def line_category(platform, sides):
    """lc-6: (category, reason) of one exact line from the sides its stored record names ("over,under" / "over" / "under";
    None = not recorded). PrizePicks: the record's sides are its LISTING (allowed_wager_types - no per-side suspension),
    so one side is a verified one-sided line. Underdog: expansion_offers keeps only the ACTIVE options, so one stored side
    is a one-listed line OR a two-listed line with the other side suspended - the record cannot tell: unverified
    ('single_side_listing_unknown'), never assumed either way. reason None = verified."""
    if sides is None:
        return UNVERIFIED, "sides_not_recorded"
    got = set(str(sides).split(",")) & {"over", "under"}
    if got == {"over", "under"}:
        return TWO_SIDED, None
    if len(got) != 1:
        return UNVERIFIED, "no_side_offered"
    if platform == "underdog":
        return UNVERIFIED, "single_side_listing_unknown"
    return (ONE_OVER if got == {"over"} else ONE_UNDER), None


def category_of(sides, platform):
    """lc-6: the line category of one exact line (line_category without the reason)."""
    return line_category(platform, sides)[0]


def _sides_evidence(con, ids):
    out = {}
    ids = sorted({int(i) for i in ids if i is not None})
    for i in range(0, len(ids), PARAMS):
        part = ids[i:i + PARAMS]
        for cid, sides, cat, why in con.execute(f"SELECT closing_id, sides, category, reason FROM closings_sides WHERE "
                                                f"closing_id IN ({','.join('?' * len(part))}) ORDER BY id", part):
            out[cid] = (sides, cat, why)
    return out


def establish_sides(con, directory, now, limit=SIDES_PER_PASS, deadline=None):
    """lc-6: closings stored before lc-4 (sides NULL) with an offer id + revision get their listed sides from their OWN
    quote revision in <directory>/quotes.db (read-only; the revision the closing row names), appended to closings_sides
    once per closing (newest start first, at most `limit` per pass) with the quotes.db row it was read from (evidence_rid =
    revisions.id, evidence_field = 'payload.sides'); a revision no longer in the hot quote history (moved to the verified
    archive after expansion_board.QUOTE_COLD_H, or never stored) is recorded as unverified, reason not_in_hot_quote_history
    (the archive has no bounded by-revision read; a later archive reader can select exactly these rows by that reason). A TRANSIENT failure (quotes.db missing, locked or
    unreadable at this pass) appends nothing, so the closing is read again on a later pass; the deadline stops between
    closings and the batch is appended in one transaction (an exception appends nothing). -> counts."""
    out = {"read": 0, "verified": 0, "unverified": 0, "reasons": {}}
    rows = con.execute("SELECT c.id, c.platform, c.offer_id, c.revision FROM closings c WHERE c.sides IS NULL AND NOT EXISTS "
                       "(SELECT 1 FROM closings_sides s WHERE s.closing_id = c.id) ORDER BY c.start DESC, c.id DESC LIMIT ?",
                       (int(limit),)).fetchall()
    if not rows:
        return out
    q = Path(directory) / "quotes.db"
    qcon = None
    if q.exists():
        try:
            qcon = sqlite3.connect(Path(q.as_posix()).resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
        except sqlite3.Error:
            qcon = None
    add = []
    try:
        for cid, platform, oid, rev in rows:
            if deadline is not None and time.monotonic() > deadline:
                break
            sides, why, erid = None, None, None
            if not oid or rev is None:
                why = "revision_not_recorded"
            elif qcon is None:
                out["transient"] = out.get("transient", 0) + 1      # read again on a later pass (nothing appended)
                continue
            else:
                try:
                    r = qcon.execute("SELECT id, payload FROM revisions WHERE platform = ? AND offer_id = ? AND revision = ? "
                                     "ORDER BY id DESC LIMIT 1", (platform, str(oid), str(rev))).fetchone()
                except sqlite3.Error:
                    out["transient"] = out.get("transient", 0) + 1
                    continue
                if r is None:
                    why = "not_in_hot_quote_history"     # archived after QUOTE_COLD_H (no bounded by-revision archive read) or never stored
                else:
                    erid = r[0]
                    try:
                        d = json.loads(r[1])
                    except (TypeError, ValueError):
                        d = None
                    if not isinstance(d, dict) or not isinstance(d.get("sides"), dict):
                        why = "no_side_information"
                    else:
                        sides = sides_of(d)
                        why = None if sides else "no_side_information"
            cat, why = line_category(platform, sides) if why is None else (UNVERIFIED, why)
            out["read"] += 1
            out["verified" if cat != UNVERIFIED else "unverified"] += 1
            if why:
                out["reasons"][why] = out["reasons"].get(why, 0) + 1
            add.append((cid, platform, oid, rev, sides, cat, why, "quotes.db revision" if erid is not None else None, now,
                        erid, "payload.sides" if erid is not None else None))
    finally:
        if qcon is not None:
            qcon.close()
    if add:
        with con:
            con.executemany("INSERT INTO closings_sides (closing_id, platform, offer_id, revision, sides, category, reason, source, "
                            "at, evidence_rid, evidence_field) VALUES (?,?,?,?,?,?,?,?,?,?,?)", add)
    return out


def split_priors(prior, cur_cat):
    """lc-6: the usual() input of one current line from its key's eligible prior closing rows: the latest row per event
    (the row usual() would use) decides that event's category. -> (verified same category, uncertain = verified +
    unverified, excluded {reason: events})."""
    per = {}
    for p in prior:
        cur = per.get(p["event"])
        if cur is None or (p.get("seen") or "") > (cur.get("seen") or ""):
            per[p["event"]] = p
    ver, unc, ex = [], [], {}
    for p in per.values():
        c = p.get("category") or UNVERIFIED
        if c == UNVERIFIED:
            ex["unverified_sides"] = ex.get("unverified_sides", 0) + 1
            if cur_cat in VERIFIED:
                unc.append(p)
        elif c != cur_cat:
            ex["category_mismatch"] = ex.get("category_mismatch", 0) + 1
        elif cur_cat in VERIFIED:
            ver.append(p)
            unc.append(p)
    return ver, unc, ex


def _lc6_row():
    return {"lines": 0, "by_category": {}, "verified": {"lines": 0, "moved": 0}, "uncertain": {"lines": 0, "moved": 0},
            "legacy_lc4": {"lines": 0, "moved": 0, "moved_by_outcome": {"verified_moved_same_dir": 0,
                                                                       "depended_on_unverified_priors": 0,
                                                                       "depended_on_category_mixing": 0,
                                                                       "current_line_unverified": 0}},
            "prior_excluded": {}, "current_unverified_reasons": {}}


def side_migrate(con):
    """Older side / closings tables (earlier lu-1 builds): ADD COLUMN only (old rows keep NULL - no UPDATE) + the indexes."""
    have = {r[1] for r in con.execute("PRAGMA table_info(side)")}
    for col, typ in (("start", "TEXT"),) + tuple(SIDE_ADD.items()):
        if col not in have:
            con.execute(f"ALTER TABLE side ADD COLUMN {col} {typ}")
    for table, add in (("closings", CLOSINGS_ADD), ("sightings", SIGHTINGS_ADD), ("closing_compare", COMPARE_ADD)):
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
            None if gap is None else float(gap), None if x is None else int(bool(x)), fid or None, side or None, rev or None)


def side_write(con, rows):
    """The shared side-store rule (insert-on-change vs the LATEST row). rows: line_usual.side_row dicts + "start". -> rows
    inserted. One bulk read of the latest row per (sport, key, event, line) of this pass's events; the in-memory latest is
    updated after each insert (two offers on one canonical key + line in the same pass write once)."""
    latest, groups = {}, {}
    for r in rows:
        groups.setdefault(r["sport"], set()).add(r["event"])
    for sport, events in groups.items():
        evs = sorted(events)
        for i in range(0, len(evs), PARAMS):
            part = evs[i:i + PARAMS]
            for row in con.execute(
                    "SELECT key, event, line, dir, codes, usual, n, gap, explained, forecast_id, side, offer_revision, offered_sides "
                    "FROM side WHERE id IN (SELECT MAX(id) FROM side "
                    f"WHERE sport = ? AND event IN ({','.join('?' * len(part))}) GROUP BY key, event, line)", [sport] + part):
                latest[(sport, row[0], row[1], row[2])] = (_state(row[3:12]), row[12])
    n = 0
    with con:
        for r in rows:
            k, st = (r["sport"], r["key"], r["event"], r["line"]), _state([r.get(c) for c in SIDE_CMP])
            old = latest.get(k)
            if r.get("_withdraw") and (old is None or old[0][2] is None):
                continue                            # lc-6: withdrawn rows only after a row that carried a usual line
            # lc-4: a change of the listed sides is a change; a row stored before lc-4 (NULL) is not compared on it
            if old is not None and old[0] == st and (old[1] is None or old[1] == r.get("offered_sides")):
                continue
            con.execute("INSERT INTO side (version, sport, key, event, start, line, usual, n, gap, dir, explained, codes, at, "
                        f"{', '.join(SIDE_EXTRA)}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?{',?' * len(SIDE_EXTRA)})",
                        (r["version"], r["sport"], r["key"], r["event"], r.get("start"), r["line"], r["usual"], r["n"], r["gap"],
                         st[0], st[5], st[1], r["at"]) + tuple(r.get(c) for c in SIDE_EXTRA))
            latest[k] = (st, r.get("offered_sides"))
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


def is_standard(offer):
    v = offer.get("variant")
    return v == "standard" or (offer.get("platform") == "underdog" and v == "balanced")


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


# ------------------------------------------------------------------------------------------------ grade-time facts

def grade_ctx(sport, offer, entry, contexts):
    """The facts of this event known at grade time, saved with its closing row (small: a few keys)."""
    out = {}
    if offer.get("scope") == "full_game":
        if sport == "tennis":
            bo = (entry.get("context") or {}).get("best_of") or (entry.get("format_rule") or {}).get("best_of")
            if bo in (3, 5):
                out["bo"] = bo
    if sport == "tennis":
        ident = entry.get("identity") or {}
        players = ((contexts or {}).get(ident.get("event_id")) or {}).get("players") or {}
        other = [p for pid, p in players.items() if pid != ident.get("player_id")]
        if len(players) == 2 and len(other) == 1 and isinstance(other[0].get("rank"), int):
            out["opp_rank"] = other[0]["rank"]
            out["rank_at"] = (z(((contexts or {}).get(ident.get("event_id")) or {}).get("known_at")) or "")[:10] or None
    games = entry.get("games") or entry.get("model_games") or []
    if games and games[0].get("date"):
        out["last"] = z(games[0]["date"])
    return out


def _median(xs):
    xs = [x for x in xs if _num(x)]
    return median(xs) if xs else None


def facts(sport, offer, entry, ctx_now, used_rows, u, direction):
    """Definite, dated pre-game facts that CHANGED vs the games behind the usual line (line_usual Fact dicts). Every value
    comes from the saved grade-time ctx of those events or this event's research entry (as of this grade)."""
    out = []
    n = len(used_rows)
    full = offer.get("scope") == "full_game"
    priors = [r["ctx"] for r in used_rows]
    # format: only when EVERY usual-line match has a known format and all share one value different from this match's (no
    # median / mode: the text states the exact count)
    known = {c.get("bo") for c in priors}
    if full and sport == "tennis" and ctx_now.get("bo") in (3, 5) and n and n == u.get("n") and len(known) == 1 \
            and known <= {3, 5} and ctx_now["bo"] not in known:
        base = next(iter(known))
        out.append({"code": "format_longer" if ctx_now["bo"] > base else "format_shorter", "source": "match format",
                    "text": f"Best of {ctx_now['bo']} sets for this match; the last {n} usual-line matches were best of {base}"})
    # soccer extra time: not a reason (expansion_scope.rule's "possible" also covers stages it has not seen, so "extra time can
    # be played in this match" would not be a definite fact) - left out until a definite knockout-stage source exists
    if sport == "tennis" and offer.get("stat") in OPPONENT_UP and isinstance(ctx_now.get("opp_rank"), int):
        ranks = [c["opp_rank"] for c in priors if isinstance(c.get("opp_rank"), int)]
        if len(ranks) >= lu.MIN_EVENTS:
            m, r = _median(ranks), ctx_now["opp_rank"]
            day = ctx_now.get("rank_at") or ""
            when = f" ({day})" if day else ""
            if r >= RANK_RATIO * m and r - m >= RANK_MIN:
                out.append({"code": "opponent_weaker", "source": "theScore ranking", "as_of": ctx_now.get("rank_at"),
                            "text": f"Opponent ranked {r}{when} vs a median rank of {m:g} for the opponents behind the usual"})
            elif m >= RANK_RATIO * r and m - r >= RANK_MIN:
                out.append({"code": "opponent_stronger", "source": "theScore ranking", "as_of": ctx_now.get("rank_at"),
                            "text": f"Opponent ranked {r}{when} vs a median rank of {m:g} for the opponents behind the usual"})
    if ctx_now.get("last") and offer.get("start"):
        rest = _days(z(offer["start"]), ctx_now["last"])
        before = [_days(r["start"], r["ctx"]["last"]) for r in used_rows if r["ctx"].get("last")]
        before = [b for b in before if b is not None and b >= 0]
        if rest is not None and rest >= 0 and len(before) >= lu.MIN_EVENTS:
            m = _median(before)
            unit = "match" if sport == "tennis" else "game"
            text = (f"{rest:.0f} days since the last stored {unit} in this competition vs a median of {m:.0f} days "
                    f"before the {len(before)} {unit}s behind the usual")
            # rule (registered here): a longer rest than before those games points up, a shorter one down
            if rest - m >= REST_MIN_DAYS and rest >= 2 * max(m, 1):
                out.append({"code": "rest_change", "points": "up", "source": "game dates", "text": text})
            elif m - rest >= REST_MIN_DAYS and m >= 2 * max(rest, 1):
                out.append({"code": "rest_change", "points": "down", "source": "game dates", "text": text})
    games = [g for g in (entry.get("games") or []) if _num(g.get("value"))][:5]
    if len(games) == 5:
        avg = sum(g["value"] for g in games) / 5
        need = max(FORM_ABS, FORM_REL * abs(u["usual"]))
        span = f"{str(games[-1].get('date'))[:10]} to {str(games[0].get('date'))[:10]}"
        text = f"Last 5 games average {avg:.1f} ({span}) vs the usual line {u['usual']:g}"
        if sport == "tennis":
            text = text.replace("games average", "matches average")
        if avg - u["usual"] >= need:
            out.append({"code": "form_up", "source": "game log", "text": text})
        elif u["usual"] - avg >= need:
            out.append({"code": "form_down", "source": "game log", "text": text})
    for f in out:
        f.setdefault("used", False)
    return out


# ------------------------------------------------------------------------------------------------ the pass

def _latest(con, keys):
    """{(platform, player, stat, scope, event): (line, ctx json, sides)} - the latest closing of each current event."""
    out = {}
    events = sorted({k[4] for k in keys})
    for i in range(0, len(events), PARAMS):
        part = events[i:i + PARAMS]
        for platform, player, stat, scope, event, line, ctx, sides in con.execute(
                "SELECT platform, player, stat, scope, event, line, ctx, sides FROM closings WHERE event IN "
                f"({','.join('?' * len(part))}) ORDER BY id", part):
            out[(platform, player, stat, scope, event)] = (line, ctx, sides)
    return out


def _priors(con, players, now):
    """{(platform, player, stat, scope): [closing rows]} for the board's players, last KEEP_DAYS, started before now."""
    lo = z((datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).isoformat())
    out = {}
    ps = sorted(players)
    for i in range(0, len(ps), PARAMS):
        part = ps[i:i + PARAMS]
        got = con.execute(f"SELECT platform, player, stat, scope, event, start, line, seen, ctx, sides, id FROM closings WHERE "
                          f"player IN ({','.join('?' * len(part))}) AND start >= ? AND start < ?", part + [lo, now]).fetchall()
        ev = _sides_evidence(con, [r[10] for r in got if r[9] is None])
        for platform, player, stat, scope, event, start, line, seen, ctx, sides, cid in got:
            try:
                c = json.loads(ctx) if ctx else {}
            except ValueError:
                c = {}
            cat = category_of(sides, platform) if sides is not None else (ev[cid][1] if cid in ev else UNVERIFIED)
            out.setdefault((platform, player, stat, scope), []).append(
                {"event": event, "start": start, "line": line, "seen": seen, "line_type": "standard", "ctx": c,
                 "sides": sides, "category": cat})
    return out


def _used(rows, u):
    """The closing rows usual() used (latest seen per event, the events it kept)."""
    per = {}
    for r in rows:
        cur = per.get(r["event"])
        if cur is None or r["seen"] > cur["seen"]:
            per[r["event"]] = r
    rows = sorted((r for r in per.values() if u["first"] <= r["start"] <= u["last"]), key=lambda r: r["start"])
    return rows[-lu.MAX_EVENTS:]


# ------------------------------------------------------------------------------------------------ eligibility (lc-3)
# Owner 2026-11-29: cancelled, postponed-without-play and void records must not silently count as completed games. A prior
# closing counts toward the usual line ONLY when a definite "played to completion" status exists for its event (fail closed:
# no source, an unreadable source or a source not read yet = it does not count, with a reason code). The closings rows
# themselves are never changed; the status is its own append-only record (eligibility table: one row per change of an event's
# or a player's status, latest wins, corrections appended), so a usual line does not shift when matches.json prunes at 100
# days (closings keep KEEP_DAYS).
# Sources (the definite statuses the expansion collectors already write; nothing new is fetched):
# - event: the competition store's Event record (<dir>/<competition>/canonical.db, read-only, latest revision known at now).
#   ESPN (expansion.parse_scoreboard) marks a match "final" only when completed with STATUS_FINAL / STATUS_FULL_TIME and no
#   retired / walkover / suspended / cancelled / postponed / abandoned / defaulted marker; every other ended state is stored
#   as "unknown". 365Scores (expansion_challenger) stores "final" (Ended) or "scheduled" and skips retired / walkover /
#   cancelled / abandoned / defaulted games entirely, so such a game keeps its pre-game "scheduled" record and never counts.
#   An "unknown" ESPN event is resolved with matches.json's raw source_status (bounded reads per pass): a soccer
#   STATUS_FINAL_AET / STATUS_FINAL_PEN match was played (extra time / penalties) and counts; POSTPONED / CANCELED /
#   ABANDONED / SUSPENDED / RETIRED / WALKOVER / DEFAULT / FORFEIT get their own reason; anything else stays "abnormal".
#   Tennis: every retired / walkover / defaulted match is excluded, a mid-match retirement included (the collectors' rule).
#   Doubles fixtures: doubles-matches.json status (same ESPN rule).
# - the stored start: a closing row whose start is more than START_TOL_S from the event's final start was priced for a date
#   the match was not played on (postponed, then played later): it does not count (start_moved).
# - player: the forecast store's settlement reviews (forecasts.db, read-only, latest review per forecast by rowid, the rule
#   expansion_settle reads): a did-not-play void (actual None, participation ['did_not_play']) with no numeric actual for
#   that player and event = player_did_not_play; a later played_unsettled / numeric review supersedes it.
ELIGIBLE_STATUS = "final"
INELIGIBLE = ("no_status_source", "no_record", "not_final", "postponed", "cancelled", "abandoned", "suspended", "retired",
              "walkover", "defaulted", "forfeit", "abnormal", "start_unknown", "start_moved", "player_did_not_play")
START_TOL_S = 7200          # the expansion pairing window (expansion_tennis._pair_event): a start further off is another date
RECHECK_DAYS = 7            # a final is re-read while its start is this recent (expansion_forecasts.CORRECTION_DAYS)
ELIG_BUDGET_S = 1.2         # the status reads' share of the post-pass budget
CATALOG_READS = 2           # matches.json files read per pass (only for "unknown" ESPN events)
ABNORMAL = (("POSTPON", "postponed"), ("CANCEL", "cancelled"), ("ABANDON", "abandoned"), ("SUSPEND", "suspended"),
            ("RETIR", "retired"), ("WALK", "walkover"), ("DEFAULT", "defaulted"), ("FORFEIT", "forfeit"))
PLAYED_EXTRA = {"STATUS_FINAL_AET", "STATUS_FINAL_PEN"}       # soccer: played to a result after extra time / penalties
ELIG_LABEL = ("a prior closing counts only when its event has a definite final status (played to completion) at the "
              "stored start and the player was not voided as did-not-play; closings rows are kept unchanged")


def _competition(event):
    parts = str(event).split(":")
    return parts[2] if len(parts) >= 5 else None


def status_of(state, source_status=None, sport=None):
    """(status, detail) of one source record. state: the stored Event / fixture status ('final', 'scheduled', 'in_progress',
    'unknown', 'postponed', 'cancelled', 'suspended'); source_status: the raw provider status name when known."""
    name = str(source_status or "").upper()
    if state == ELIGIBLE_STATUS:
        return ELIGIBLE_STATUS, name or None
    if state in ("scheduled", "in_progress"):
        return "not_final", state
    if state in ("postponed", "cancelled", "suspended"):
        return state, name or None
    if sport == "soccer" and state == "unknown" and name in PLAYED_EXTRA:
        return ELIGIBLE_STATUS, name
    for frag, code in ABNORMAL:
        if frag in name:
            return code, name
    return "abnormal", name or (state or None)


def eligible(row, ev, pl=None, tol_s=START_TOL_S):
    """None when the prior closing row counts, else the reason code (INELIGIBLE). row: {"start"}; ev: the event's latest
    eligibility record {"status", "start"} or None; pl: the player's latest status ("did_not_play" / "played" / None)."""
    if not ev:
        return "no_status_source"
    if ev.get("status") != ELIGIBLE_STATUS:
        return ev.get("status") if ev.get("status") in INELIGIBLE else "abnormal"
    if not ev.get("start") or not row.get("start"):
        return "start_unknown"
    d = _days(z(row["start"]), z(ev["start"]))
    if d is None:
        return "start_unknown"
    if abs(d) * 86400 > tol_s:
        return "start_moved"
    if pl == "did_not_play":
        return "player_did_not_play"
    return None


def read_status(directory, sport, events, now, deadline, catalog_reads=CATALOG_READS):
    """{event: {"status", "detail", "source", "start", "known_at"}} for the events whose source was read this pass (an event
    missing from the result was not read: its stored record, if any, stays). Read-only, bounded (one IN query per
    competition chunk; matches.json only for "unknown" ESPN events, at most catalog_reads files)."""
    from .expansion import COMPETITIONS
    from . import store
    out, by = {}, {}
    for e in events:
        by.setdefault(_competition(e), []).append(e)
    reads = 0
    for comp in sorted(by, key=lambda c: c or ""):
        if time.monotonic() > deadline:
            break
        evs = sorted(by[comp])
        if comp and comp.endswith("_doubles"):
            from .expansion_doubles import load
            fx = load(directory)
            for e in evs:
                m = fx.get(e)
                if m:
                    st, det = status_of(m.get("status"), None, sport)
                    out[e] = {"status": st, "detail": det, "source": "doubles-matches.json", "start": z(m.get("start")),
                              "known_at": z(m.get("observed_at"))}
                else:
                    out[e] = {"status": "no_record", "detail": None, "source": "doubles-matches.json", "start": None,
                              "known_at": None}
            continue
        if comp not in COMPETITIONS or COMPETITIONS[comp][0] != sport:
            for e in evs:
                out[e] = {"status": "no_record", "detail": "unknown_competition", "source": "none", "start": None,
                          "known_at": None}
            continue
        path = Path(directory) / comp / "canonical.db"
        if not path.exists():
            for e in evs:                                   # recorded only for an event with nothing stored (refresh_eligibility)
                out[e] = {"status": "no_record", "detail": "no_store", "source": "canonical.db", "start": None, "known_at": None}
            continue
        got, want = {}, set(evs)
        try:
            con = store.connect(path, read_only=True)
            try:
                for i in range(0, len(evs), PARAMS):
                    part = evs[i:i + PARAMS]
                    for r in store._latest_rows(con, "event", f"event_id IN ({','.join('?' * len(part))})", part, now,
                                                4 * len(part)):
                        rec = store._rec(r)
                        if rec is None or getattr(rec, "event_id", None) not in want:
                            continue
                        prev = got.get(rec.event_id)
                        if prev is None or (rec.known_at or "") > (prev.known_at or ""):
                            got[rec.event_id] = rec
            finally:
                con.close()
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
            continue                                        # unreadable this pass: nothing recorded, the stored record stays
        catalog = None
        for e in evs:
            rec = got.get(e)
            if rec is None:
                out[e] = {"status": "no_record", "detail": None, "source": "canonical.db", "start": None, "known_at": None}
                continue
            raw = None
            if rec.status == "unknown":
                if catalog is None:
                    if reads >= catalog_reads or time.monotonic() > deadline:
                        continue                            # not resolved this pass: nothing recorded (never a guess)
                    reads += 1
                    try:
                        p = path.parent / "matches.json"
                        catalog = json.loads(p.read_text(encoding="utf-8")) if p.stat().st_size <= 5_000_000 else {}
                    except (OSError, ValueError):
                        catalog = {}
                raw = ((catalog or {}).get(e) or {}).get("source_status")
            st, det = status_of(rec.status, raw, sport)
            out[e] = {"status": st, "detail": det, "source": f"canonical.db:{rec.start_source}", "start": z(rec.start_utc),
                      "known_at": z(rec.known_at)}
    return out


def read_participation(directory, keys, deadline):
    """{(event, player): "did_not_play" | "played"} from forecasts.db settlement reviews (read-only; latest review per
    forecast by rowid). keys: (event, player) pairs. A pair with no review is left out; a read past the deadline = {}."""
    path = Path(directory) / "forecasts.db"
    if not keys or not path.exists():
        return {}
    want = set(keys)
    by = {}
    for e, _ in want:
        c = _competition(e)
        by.setdefault(str(e).split(":")[0] if c and c.endswith("_doubles") else c, set()).add(e)
    fids, latest = {}, {}
    try:
        con = sqlite3.connect(Path(path.as_posix()).resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
        try:
            for comp, evs in by.items():
                evs = sorted(evs)
                for i in range(0, len(evs), PARAMS):
                    if time.monotonic() > deadline:
                        return {}
                    part = evs[i:i + PARAMS]
                    for fid, ev, pl in con.execute(
                            "SELECT id, event_id, json_extract(payload, '$.identity.player_id') FROM forecasts WHERE "
                            f"competition = ? AND event_id IN ({','.join('?' * len(part))})", [comp] + part):
                        if (ev, pl) in want:
                            fids[fid] = (ev, pl)
            ids = sorted(fids)
            for i in range(0, len(ids), PARAMS):
                if time.monotonic() > deadline:
                    return {}
                part = ids[i:i + PARAMS]
                for rid, fid, payload in con.execute(
                        f"SELECT rowid, forecast_id, payload FROM reviews WHERE forecast_id IN ({','.join('?' * len(part))})", part):
                    if fid not in latest or rid > latest[fid][0]:
                        latest[fid] = (rid, payload)
        finally:
            con.close()
    except sqlite3.Error:
        return {}
    found = {}
    for fid, (_, payload) in latest.items():
        try:
            rv = json.loads(payload)
        except (TypeError, ValueError):
            continue
        k = fids[fid]
        if _num(rv.get("actual")) or rv.get("participation") == ["played_unsettled"]:
            found[k] = "played"
        elif rv.get("actual") is None and rv.get("participation") == ["did_not_play"] and found.get(k) != "played":
            found[k] = "did_not_play"
    return found


def _elig_latest(con, events):
    out = {}
    evs = sorted(events)
    for i in range(0, len(evs), PARAMS):
        part = evs[i:i + PARAMS]
        for event, player, status, detail, source, start, known, checked in con.execute(
                "SELECT event, player, status, detail, source, start, known_at, checked_at FROM eligibility WHERE id IN "
                f"(SELECT MAX(id) FROM eligibility WHERE event IN ({','.join('?' * len(part))}) GROUP BY event, player)", part):
            out[(event, player)] = {"status": status, "detail": detail, "source": source, "start": start, "known_at": known,
                                    "checked_at": checked}
    return out


def refresh_eligibility(con, directory, sport, pairs, now, budget_s=ELIG_BUDGET_S, reader=None, participation=None):
    """pairs: {(event, player)} of the prior closings in this pass. Re-reads the events with no stored final (and finals
    started in the last RECHECK_DAYS), appends a row per changed status, and returns ({event: record}, {(event, player):
    status}, stats). A source not read leaves the event as stored (or absent = it does not count)."""
    t0 = time.monotonic()
    deadline = t0 + budget_s
    reader = reader or read_status
    participation = participation or read_participation
    events = {e for e, _ in pairs}
    stored = _elig_latest(con, events)
    lo = z((datetime.fromisoformat(now.replace("Z", "+00:00")) - timedelta(days=RECHECK_DAYS)).isoformat())
    due = sorted(e for e in events if (stored.get((e, "")) or {}).get("status") != ELIGIBLE_STATUS
                 or ((stored.get((e, "")) or {}).get("start") or "") >= lo)
    read = reader(directory, sport, due, now, deadline) if due else {}
    finals = {e for e in events if (read.get(e) or stored.get((e, "")) or {}).get("status") == ELIGIBLE_STATUS}
    recent = {e for e in finals if ((read.get(e) or stored.get((e, "")) or {}).get("start") or "") >= lo}
    # player reviews: re-read while the event is inside RECHECK_DAYS (settlement lands then), and whenever a void is stored
    # (a later review can supersede it at any time)
    pl_due = {(e, p) for e, p in pairs if e in finals and p and (e in recent
                                                                  or (stored.get((e, p)) or {}).get("status") == "did_not_play")}
    plays = participation(directory, pl_due, deadline) if pl_due and time.monotonic() <= deadline else {}
    stats = {"events": len(events), "due": len(due), "read": len(read), "written": 0}
    with con:
        for e, rec in sorted(read.items()):
            old = stored.get((e, ""))
            if old and all(old.get(k) == rec.get(k) for k in ("status", "detail", "source", "start")):
                continue
            if old and rec["status"] == "no_record":
                continue                    # a source that no longer has the event (a store gone, a pruned file) never
                #                             replaces a stored definite status: only a new status from a source does
            con.execute("INSERT INTO eligibility (event, player, status, detail, source, start, known_at, checked_at) "
                        "VALUES (?,?,?,?,?,?,?,?)", (e, "", rec["status"], rec.get("detail"), rec["source"], rec.get("start"),
                                                      rec.get("known_at"), now))
            stored[(e, "")] = dict(rec, checked_at=now)
            stats["written"] += 1
        for (e, p), st in sorted(plays.items()):
            old = (stored.get((e, p)) or {}).get("status")
            if old == st or (old is None and st != "did_not_play"):
                continue                    # a player row is kept only once a void was seen (and for its reversal)
            con.execute("INSERT INTO eligibility (event, player, status, detail, source, start, known_at, checked_at) "
                        "VALUES (?,?,?,?,?,?,?,?)", (e, p, st, None, "forecasts.db:reviews", None, None, now))
            stored[(e, p)] = {"status": st, "source": "forecasts.db:reviews", "checked_at": now}
            stats["written"] += 1
    stats["seconds"] = round(time.monotonic() - t0, 3)
    evs = {e: stored[(e, "")] for e in events if (e, "") in stored}
    pls = {(e, p): stored[(e, p)]["status"] for e, p in pairs if p and (e, p) in stored}
    return evs, pls, stats


def filter_eligible(prior, player, evs, pls, excluded=None):
    """The prior closing rows that count (eligible() is None), in order; excluded: {reason: set of events} filled in place."""
    out = []
    for r in prior:
        why = eligible(r, evs.get(r["event"]), pls.get((r["event"], player)))
        if why is None:
            out.append(r)
        elif excluded is not None:
            excluded.setdefault(why, set()).add(r["event"])
    return out


def _forecast_of(o, entry, forecasts, okey):
    """The forecast revision published for this exact offer revision at grade time (forecasts.json, the board's own entry):
    {forecast_id, model_version, side} or {}. Never recomputed; a revision / line / identity mismatch = none (the row then has
    no original side and stays out of the closing comparison)."""
    if not forecasts or okey is None:
        return {}
    try:
        f = forecasts.get(okey(o))
    except (KeyError, TypeError, ValueError):
        return {}
    if (not isinstance(f, dict) or f.get("offer_revision") != o.get("revision") or f.get("line") != o.get("line")
            or f.get("side") not in ("over", "under") or f.get("identity") != entry.get("identity") or not f.get("id")):
        return {}
    out = {"forecast_id": f["id"], "model_version": f.get("model_version"), "side": f["side"]}
    if o.get("sides") and f["side"] not in o["sides"]:
        out["side"] = None          # lc-4: never an original side the line does not offer (the block keeps its revision id)
    return out


def _offer_key():
    from .expansion_forecasts import offer_key
    return offer_key


def annotate(sport, offers, players, research_key, directory, contexts=None, now=None, budget_s=BUDGET_S, forecasts=None,
             offer_key=None):
    """-> ({research key: block}, stats). offers: the board's offers; players: research entries by research key; forecasts:
    the published forecasts.json map (offer key -> entry) read once by the caller, for the forecast revision on the board.
    Writes closings (insert-on-change), sightings and side rows, and (at most every REPORT_EVERY_S) the admin report; never
    raises (a failure = no blocks this run). stats["coverage"]: every pre-start board line of this pass in one bucket."""
    t0 = time.monotonic()
    now = z(now) if now else z(datetime.now(timezone.utc).isoformat())
    okey = offer_key or (_offer_key() if forecasts else None)
    stats = {"version": lu.VERSION, "standard": 0, "resolved": 0, "closings_written": 0, "with_usual": 0, "moved": 0,
             "explained": 0, "side_written": 0}
    cov = dict.fromkeys(COVERAGE, 0)
    cov.update(seen=0, started=0, above=0, below=0, unmoved=0, explained=0, unexplained=0, with_forecast_side=0)
    stats["coverage"] = cov
    cur, alts, candidates = {}, [], 0
    book_players = {}                           # lc-4 actual coverage: platform -> book player ids with a pre-start line
    for o in offers:
        if o.get("sport") != sport:
            continue
        st = z(o.get("start"))
        if st is not None and st <= now:
            cov["started"] += 1                     # on the board but started: not a pre-game line (not counted as seen)
            continue
        cov["seen"] += 1
        book_players.setdefault(str(o.get("platform")), set()).add(o.get("player_id"))
        k = research_key(o)
        entry = players.get(k) or {}
        ident = entry.get("identity") or {}
        resolved = bool(ident.get("player_id") and ident.get("event_id"))
        if not is_standard(o):
            cov["alternate_line"] += 1
            if resolved and st and _num(o.get("line")) and o.get("scope") and o.get("variant"):
                alts.append((o, ident, st))
            continue
        if not o.get("scope"):
            cov["unsupported_period"] += 1
            continue
        if not _num(o.get("line")):
            cov["stale_or_missing_price"] += 1
            continue
        if st is None or not resolved:
            cov["identity_unresolved"] += 1
            continue
        stats["standard"] += 1
        candidates += 1
        prev = cur.get(k)
        if prev is None or (o.get("observed_at") or "") > (prev[0].get("observed_at") or ""):
            cur[k] = (o, entry)
    cov["folded_duplicate"] = candidates - len(cur)
    stats["resolved"] = len(cur)
    cov["actual"] = {p: _actual_row(len(ids)) for p, ids in sorted(book_players.items())}
    if not cur and not alts:
        return {}, stats
    try:
        con = connect(directory)
    except (OSError, sqlite3.Error) as e:
        stats["error"] = f"{type(e).__name__}: {str(e)[:120]}"
        return {}, stats
    blocks, side_rows = {}, []
    try:
        rows = {}
        for k, (o, entry) in cur.items():
            ident = entry["identity"]
            ckey = (o["platform"], ident["player_id"], o["stat"], o["scope"], ident["event_id"])
            rows[k] = (ckey, grade_ctx(sport, o, entry, contexts))
        latest = _latest(con, [r[0] for r in rows.values()])
        with con:
            for k, (ckey, ctx) in rows.items():
                o = cur[k][0]
                seen = z(o.get("observed_at")) or now
                # sightings: the last pre-start observation of this exact key + variant (a closing is verified against it)
                sides = sides_of(o)
                con.execute("INSERT INTO sightings (platform, player, stat, scope, event, variant, line, offer_id, revision, start, "
                            "last_seen, sides) VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT (platform, player, stat, scope, event, "
                            "variant) DO UPDATE SET line = excluded.line, offer_id = excluded.offer_id, revision = excluded.revision, "
                            "start = excluded.start, last_seen = excluded.last_seen, sides = excluded.sides "
                            "WHERE excluded.last_seen >= sightings.last_seen",
                            ckey[:5] + (o.get("variant"), float(o["line"]), _s(o.get("offer_id")), _s(o.get("revision")),
                                        z(o["start"]), seen, sides))
                c = json.dumps(ctx, sort_keys=True, separators=(",", ":"))
                prev = latest.get(ckey)
                # lc-4: a one-sided standard line is a closing like any other (its line is the book's standard line); a
                # change of the listed sides is a new row, a row stored before lc-4 (sides NULL) is compared on line + ctx only
                if prev is not None and prev[:2] == (float(o["line"]), c) and (prev[2] is None or prev[2] == sides):
                    continue
                con.execute("INSERT INTO closings (platform, player, stat, scope, event, start, line, seen, ctx, variant, offer_id, "
                            "revision, sides) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            ckey[:5] + (z(o["start"]), float(o["line"]), seen, c, o.get("variant"), _s(o.get("offer_id")),
                                        _s(o.get("revision")), sides))
                stats["closings_written"] += 1
            for o, ident, st in alts:               # an alternate (demon / goblin) sighting: never a closing, only evidence
                con.execute("INSERT INTO sightings (platform, player, stat, scope, event, variant, line, offer_id, revision, start, "
                            "last_seen, sides) VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT (platform, player, stat, scope, event, "
                            "variant) DO UPDATE SET line = excluded.line, last_seen = excluded.last_seen, sides = excluded.sides "
                            "WHERE excluded.last_seen >= sightings.last_seen",
                            (o["platform"], ident["player_id"], o["stat"], o["scope"], ident["event_id"], str(o["variant"]),
                             float(o["line"]), _s(o.get("offer_id")), _s(o.get("revision")), st, z(o.get("observed_at")) or now,
                             sides_of(o)))
        priors = _priors(con, {r[0][1] for r in rows.values()}, now)
        # lc-3 eligibility: only closings of events with a definite final status count (fail closed); the rows stay as stored
        pairs = {(p["event"], pk[1]) for pk, rs in priors.items() for p in rs}
        evs, pls, est = refresh_eligibility(con, directory, sport, pairs, now, budget_s=min(ELIG_BUDGET_S, budget_s / 2))
        stats["eligibility"] = est
        excluded = {}
        priors = {pk: filter_eligible(rs, pk[1], evs, pls, excluded) for pk, rs in priors.items()}
        cov["ineligible_events"] = {why: len(x) for why, x in sorted(excluded.items())}
        # lc-4 actual coverage: DISTINCT eligible prior events per key (every line, budget or not; rows / revisions / books /
        # markets of one event count once - the same count usual() needs MIN_EVENTS of)
        # lc-6: each line's verified same-category priors (the latest row per prior event decides its category)
        split, lc6, cur_why = {}, {}, {}
        for k, (ckey, ctx) in rows.items():
            cat, cwhy = line_category(cur[k][0].get("platform"), sides_of(cur[k][0]))
            cur_why[k] = cwhy
            pr = [p for p in priors.get(ckey[:4]) or () if p["event"] != ckey[4] and p["start"] < now]
            split[k] = (cat, pr) + split_priors(pr, cat)
        prior_events = {k: len({p["event"] for p in v[2]}) for k, v in split.items()}
        found, done, withdraw = {}, 0, []
        for k, (ckey, ctx) in rows.items():
            if time.monotonic() - t0 > budget_s:
                stats["budget_hit"] = True
                break
            done += 1
            o = cur[k][0]
            cat, legacy, prior, uncertain, ex = split[k]
            u = lu.usual(prior, current_event=ckey[4], now=now)
            m = lc6.setdefault(str(ckey[0]), _lc6_row())
            m["lines"] += 1
            m["by_category"][cat] = m["by_category"].get(cat, 0) + 1
            if cur_why.get(k):
                m["current_unverified_reasons"][cur_why[k]] = m["current_unverified_reasons"].get(cur_why[k], 0) + 1
            for why_, n_ in ex.items():
                m["prior_excluded"][why_] = m["prior_excluded"].get(why_, 0) + n_
            ul, uu = lu.usual(legacy, current_event=ckey[4], now=now), lu.usual(uncertain, current_event=ckey[4], now=now)
            needs = bool(uu) and len(uncertain) > len(prior)
            dv, dl, du = (lu.moved(o["line"], x) if x else None for x in (u, ul, uu))
            m["verified"]["lines"] += bool(u)
            m["verified"]["moved"] += bool(dv)
            m["uncertain"]["lines"] += needs
            m["uncertain"]["moved"] += needs and bool(du)
            m["legacy_lc4"]["lines"] += bool(ul)
            if dl:
                m["legacy_lc4"]["moved"] += 1
                m["legacy_lc4"]["moved_by_outcome"]["verified_moved_same_dir" if dv == dl else "current_line_unverified"
                                                     if cat == UNVERIFIED else "depended_on_unverified_priors"
                                                     if needs and du == dl else "depended_on_category_mixing"] += 1
            if not u:
                cov["sides_unverified" if cat == UNVERIFIED else "no_history_source" if not legacy
                    else "fewer_than_3_events"] += 1
                withdraw.append((k, o, ckey))
                continue
            found[k] = (o, ckey, ctx, u, prior)
        cov["lc6"] = lc6
        cov["budget_not_reached"] = len(rows) - done
        # slate re-pricing: the other players' relative gaps on the same event + platform (standard, each vs their own usual)
        rel = {}
        for k, (o, ckey, ctx, u, prior) in found.items():
            rel.setdefault((ckey[4], ckey[0]), []).append((k, (float(o["line"]) - u["usual"]) / max(abs(u["usual"]), 1.0)))
        for k, (o, ckey, ctx, u, prior) in found.items():
            direction = lu.moved(o["line"], u)
            fs = facts(sport, o, cur[k][1], ctx, _used(prior, u), u, direction) if direction else []
            peers = [g for kk, g in rel.get((ckey[4], ckey[0]), []) if kk != k]
            b = lu.block(o["line"], u, fs, peers, basis=f"{o['platform']} standard closing lines", hedge=HEDGE)
            if b is None:
                continue
            fc = _forecast_of(o, cur[k][1], forecasts, okey)
            b["headline"] = headline(b)
            b["first"], b["last"] = u["first"][:10], u["last"][:10]
            b["forecast_id"] = fc.get("forecast_id")           # the card shows the block only beside this exact revision
            blocks[k] = b
            stats["with_usual"] += 1
            cov["with_usual"] += 1
            cov[b["dir"] or "unmoved"] += 1
            if b["dir"]:
                stats["moved"] += 1
                stats["explained"] += bool(b["explained"])
                cov["explained" if b["explained"] else "unexplained"] += 1
            cov["with_forecast_side"] += bool(fc.get("side"))   # lc-4: an unoffered side is not one
            row = lu.side_row(sport, "|".join(ckey[:4]), ckey[4], b, now)
            if row:
                row.update(start=z(o["start"]), variant=o.get("variant"), offer_id=_s(o.get("offer_id")),
                           offer_revision=_s(o.get("revision")), observed_at=z(o.get("observed_at")), offered_sides=sides_of(o),
                           **fc)
                side_rows.append(row)
        for k, o, ckey in withdraw:                 # lc-6: a line that had a usual line and has none now (no block)
            fc = _forecast_of(o, cur[k][1], forecasts, okey)
            side_rows.append(dict(version=lu.VERSION, sport=sport, key="|".join(ckey[:4]), event=str(ckey[4]),
                                  line=float(o["line"]), usual=None, n=None, gap=None, dir=None, explained=None, codes="", at=now,
                                  start=z(o["start"]), variant=o.get("variant"), offer_id=_s(o.get("offer_id")),
                                  offer_revision=_s(o.get("revision")), observed_at=z(o.get("observed_at")),
                                  offered_sides=sides_of(o), _withdraw=True, **fc))
        stats["side_written"] = side_write(con, side_rows)
        if time.monotonic() - t0 < budget_s:       # lc-6: side availability of closings stored before lc-4 (bounded)
            stats["sides"] = establish_sides(con, directory, now, deadline=t0 + budget_s)
        _actual_fill(cov["actual"], rows, prior_events, blocks)
        _prune(con, now)
        _coverage_pass(con, now, cov)
        if time.monotonic() - t0 < budget_s:
            stats["report"] = maybe_report(con, directory, sport, now)
    except (sqlite3.Error, ValueError, KeyError, TypeError, OSError) as e:
        stats["error"] = f"{type(e).__name__}: {str(e)[:120]}"
        return {}, stats
    finally:
        con.close()
    stats["seconds"] = round(time.monotonic() - t0, 3)
    return blocks, stats


def _s(x):
    return None if x is None else str(x)


def _actual_row(players=0):
    return {"players_with_line": players, "resolved_players": 0, "keys": 0, "lines": 0,
            "prior_events": {"0": 0, "1": 0, "2": 0, "3+": 0}, "qualifying_lines": 0, "moved_lines": 0}


def _actual_fill(actual, rows, prior_events, blocks):
    """lc-4 item 7: per platform - resolved players, unique keys, each key's distinct eligible prior events (0 / 1 / 2 / 3+, the
    most any line of that key has), lines with a usual line (>= MIN_EVENTS such events; usual() is the one rule) and moved."""
    per = {}
    for k, (ckey, _) in rows.items():
        p = str(ckey[0])
        a = actual.setdefault(p, _actual_row())
        a["lines"] += 1
        d = per.setdefault(p, {"players": set(), "keys": {}})
        d["players"].add(ckey[1])
        d["keys"][ckey[:4]] = max(d["keys"].get(ckey[:4], 0), prior_events.get(k, 0))
        if k in blocks:
            a["qualifying_lines"] += 1
            a["moved_lines"] += bool(blocks[k].get("dir"))
    for p, d in per.items():
        a = actual[p]
        a["resolved_players"], a["keys"] = len(d["players"]), len(d["keys"])
        for n in d["keys"].values():
            a["prior_events"]["3+" if n >= lu.MIN_EVENTS else str(n)] += 1


def _prune(con, now):
    """At most daily: drop closings older than KEEP_DAYS (bounded store). Side rows are the forward evidence: never deleted."""
    last = con.execute("SELECT v FROM meta WHERE k = 'pruned_at'").fetchone()
    if last and (_days(now, last[0]) or 0) < 1:
        return
    lo = z((datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).isoformat())
    with con:
        con.execute("DELETE FROM closings WHERE start < ?", (lo,))
        con.execute("INSERT INTO meta (k, v) VALUES ('pruned_at', ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v", (now,))


def fit_blocks(blocks, limit=BLOCK_BYTES):
    """Bound the research.json line_usual map: MOVED lines only (an unmoved line shows nothing on the card), until the byte
    budget is used."""
    out, used = {}, 0
    for k in sorted(k for k in blocks if blocks[k].get("dir")):
        size = len(json.dumps(k)) + 2 + len(json.dumps(blocks[k], separators=(",", ":")))
        if used + size > limit:
            continue
        out[k] = blocks[k]
        used += size
    return out


# ------------------------------------------------------------------------------------------------ admin

def _summary(con, sport, limit=LATEST_UNEXPLAINED):
    last = "id IN (SELECT MAX(id) FROM side WHERE sport = ? GROUP BY key, event, line)"   # the latest row per line = what the card shows
    n, moved, unexplained = con.execute(
        f"SELECT COUNT(*), SUM(dir IS NOT NULL), SUM(dir IS NOT NULL AND explained = 0) FROM side WHERE {last}", (sport,)).fetchone()
    closings = con.execute("SELECT COUNT(*), MIN(start), MAX(start) FROM closings").fetchone()
    codes = {}
    for (c,) in con.execute(f"SELECT codes FROM side WHERE {last} AND dir IS NOT NULL AND codes != '' ORDER BY id DESC LIMIT 5000", (sport,)):
        for x in c.split(","):
            codes[x] = codes.get(x, 0) + 1
    latest = [dict(zip(("key", "event", "line", "usual", "n", "gap", "dir", "at", "forecast_id", "side"), r)) for r in con.execute(
        f"SELECT key, event, line, usual, n, gap, dir, at, forecast_id, side FROM side WHERE {last} AND dir IS NOT NULL AND explained = 0 "
        "ORDER BY id DESC LIMIT ?", (sport, int(limit)))]
    moved, unexplained = moved or 0, unexplained or 0
    return {"sport": sport, "version": lu.VERSION, "kind": "usual_line", "compares": USUAL_LABEL, "rows": n, "moved": moved,
            "unexplained": unexplained,
            "unexplained_rate": round(unexplained / moved, 4) if moved else None, "codes": codes,
            # every reason is context (weight 0): no model contribution is recorded for any forecast revision
            "reasons_role": "context", "model_contribution_recorded": False,
            "closings": {"rows": closings[0], "first_start": closings[1], "last_start": closings[2]},
            "latest_unexplained": latest}


def summary(directory, sport, limit=LATEST_UNEXPLAINED):
    """Bounded admin view of one sport's side store (read-only connection; tools and tests - the route serves the report file)."""
    path = Path(directory) / DB_NAME
    if not path.exists():
        return {"sport": sport, "rows": 0, "note": "not written yet"}
    con = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
    try:
        return _summary(con, sport, limit)
    finally:
        con.close()


def _split_key(key):
    """side key 'platform|player|stat|scope' -> (platform, player, stat, scope) (a '|' inside the player id stays in it)."""
    parts = str(key).split("|")
    if len(parts) < 4:
        return None
    return parts[0], "|".join(parts[1:-2]), parts[-2], parts[-1]


def _minutes(a, b):
    d = _days(a, b)
    return None if d is None else round(d * 1440, 1)


def classify(row, closings, sightings, now, verify_min=VERIFY_MIN):
    """One logged line (the latest pre-start side row that names an original side) vs its closing. row: dict with key, event,
    line, start, variant, side, ...; closings: this key + event's closing rows [{variant, line, seen, revision}] (every variant
    stored, standard only by the writer); sightings: {variant: {line, last_seen, revision}} for this key + event.
    -> {"status": "available", "closing", "movement", "toward_side", ...} or {"status": "unavailable", "reason": code}."""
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
        # verified: the same line was still on the board within verify_min before the start (never a later observation)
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


def _categories(row, closings, res):
    """lc-6: the two line categories of an available comparison (classify stays the LoL classifier's exact twin, a LoL test pins
    the two bodies): the graded line's from its own offered sides, the closing's from the closing classify chose (the latest
    exact-variant closing seen at or before the start)."""
    if res.get("status") != "available":
        return res
    pre = [c for c in closings if c.get("variant") == row["variant"] and c["seen"] and c["seen"] <= row["start"]]
    c = max(pre, key=lambda c: (c["seen"], c.get("id") or 0))
    return dict(res, grade_category=category_of(row.get("offered_sides"), str(row["key"]).split("|")[0]),
                close_category=c.get("category") or UNVERIFIED)


def _std_variant(v):
    return v in ("standard", "balanced")


def _stats(xs):
    xs = [x for x in xs if _num(x)]
    if not xs:
        return {"n": 0, "mean": None, "median": None}
    return {"n": len(xs), "mean": round(sum(xs) / len(xs), 4), "median": round(median(xs), 4),
            "toward": sum(x > 0 for x in xs), "away": sum(x < 0 for x in xs), "unchanged": sum(x == 0 for x in xs)}


def aggregate(results, without_side, sample=REPORT_SAMPLE):
    """Counts by status / reason, toward_side stats with n (overall, by dir x explained, by original side), samples. lc-4: an
    excluded line (r["excluded"]) keeps its status in the counts and samples but is left out of every toward_side stat;
    excluded counts are listed by reason (pending = no definite status yet)."""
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


EXCLUDED_RULE = ("the usual-line eligibility rule on the line's own event (definite final at the stored start, player not voided "
                 "as did-not-play), an offered original side and (lc-6) the same verified line category at grade and close "
                 "(category_changed / sides_unverified); an excluded line keeps its status and values here and is left "
                 "out of every toward_side stat (counted = available and not excluded)")


SIDE_COLS = ("id", "key", "event", "line", "dir", "explained", "codes", "at", "start", "variant", "offer_id", "offer_revision",
             "observed_at", "forecast_id", "model_version", "side", "offered_sides")


def exclusion(r, ev, pl):
    """lc-4 (owner item 3): why a compared line stays out of the movement stats, or None. The usual-line eligibility rule
    (eligible(): definite final at the stored start, player not voided as did-not-play) on the line's own event, and the
    original side must be one the line offered. The classifier's result on the row is kept as it is."""
    if r.get("offered_sides") and r.get("side") not in str(r["offered_sides"]).split(","):
        return "side_not_offered"
    if r.get("reason") == "event_not_started":
        return None
    why = eligible({"start": r.get("start")}, ev, pl)
    if why is None and r.get("status") == "available":   # lc-6: the same verified category at grade and close
        g, c = r.get("grade_category"), r.get("close_category")
        if UNVERIFIED in (g, c):
            return "sides_unverified"
        if g != c:
            return "category_changed"
    return why


def closing_compare(con, sport, now, days=REPORT_DAYS, limit=REPORT_LIMIT, verify_min=VERIFY_MIN, results_out=None,
                    directory=None, budget_s=ELIG_BUDGET_S):
    """The closing comparison of one sport (bounded: events starting in the last `days` or later, at most `limit` lines).
    Unit: the latest pre-start side row per (sport, key, event, line) that names an original side - its stored side, line and
    revision, never a later forecast. Lines whose rows name no side are counted (without_original_side), not compared."""
    lo = z((datetime.fromisoformat(now.replace("Z", "+00:00")) - timedelta(days=days)).isoformat())
    rows = [dict(zip(SIDE_COLS, r)) for r in con.execute(
        f"SELECT {', '.join(SIDE_COLS)} FROM side WHERE id IN (SELECT MAX(id) FROM side WHERE sport = ? AND start >= ? AND "
        "at < start GROUP BY key, event, line) ORDER BY id DESC LIMIT ?", (sport, lo, int(limit)))]
    truncated = len(rows) >= int(limit)
    # the unit is the LATEST pre-start row of each line: when it names no side (no forecast for that revision, a display
    # hold) the line is counted apart, never compared on an earlier row's side the board had withdrawn
    without = sum(1 for r in rows if r["side"] not in ("over", "under"))
    rows = [r for r in rows if r["side"] in ("over", "under")]
    closings, sights = {}, {}
    events = sorted({r["event"] for r in rows})
    for i in range(0, len(events), PARAMS):
        part = events[i:i + PARAMS]
        q = ",".join("?" * len(part))
        got = con.execute(f"SELECT id, platform, player, stat, scope, event, variant, line, seen, revision, sides FROM closings "
                          f"WHERE event IN ({q})", part).fetchall()
        evd = _sides_evidence(con, [g[0] for g in got if g[10] is None])
        for cid, platform, player, stat, scope, event, variant, line, seen, rev, sides in got:
            closings.setdefault((platform, player, stat, scope, event), []).append(
                {"id": cid, "variant": variant, "line": line, "seen": seen, "revision": rev,
                 "category": category_of(sides, platform) if sides is not None else (evd[cid][1] if cid in evd else UNVERIFIED)})
        for platform, player, stat, scope, event, variant, line, last, rev in con.execute(
                f"SELECT platform, player, stat, scope, event, variant, line, last_seen, revision FROM sightings WHERE event IN ({q})", part):
            sights.setdefault((platform, player, stat, scope, event), {})[variant] = {"line": line, "last_seen": last, "revision": rev}
    results = []
    for r in rows:
        k = _split_key(r["key"])
        if k is None:
            continue
        r["explained"] = None if r["explained"] is None else bool(r["explained"])
        cls = closings.get(k + (r["event"],), [])
        results.append(dict(_categories(r, cls, classify(r, cls, sights.get(k + (r["event"],), {}), now, verify_min)),
                            offered_sides=r.get("offered_sides")))
    # lc-3: the event's latest eligibility status rides along as a field (availability is the classifier's alone)
    pairs = {(r["event"], _split_key(r["key"])[1]) for r in results if r["start"] and r["start"] <= now}
    if directory is not None and pairs:
        # lc-4: the comparison's own events are refreshed with the usual-line readers (bounded; a source not read stays)
        evs, pls, _ = refresh_eligibility(con, directory, sport, pairs, now, budget_s=budget_s)
    else:
        stored = _elig_latest(con, {e for e, _ in pairs} | {r["event"] for r in results})
        evs = {e: rec for (e, p), rec in stored.items() if p == ""}
        pls = {(e, p): rec["status"] for (e, p), rec in stored.items() if p}
    for r in results:
        r["event_status"] = (evs.get(r["event"]) or {}).get("status")
        r["compared_at"] = now
        r["excluded"] = exclusion(r, evs.get(r["event"]), pls.get((r["event"], _split_key(r["key"])[1])))
    out = aggregate(results, without)
    # lc-6 (kept outside aggregate, the LoL twin a LoL test pins): verified vs uncertain historical comparisons, apart
    unc = [r["toward_side"] for r in results if r.get("excluded") == "sides_unverified" and r["status"] == "available"]
    out["rule"] = CMP_RULE
    out["verified_comparisons"] = {"units": out["counted"]}
    out["uncertain_historical"] = {"label": "side availability not established at grade or close (preserved, never in "
                                            "the headline)", "units": len(unc), "toward_side": _stats(unc)}
    out.update(sport=sport, at=now, window_days=days, verify_min=verify_min, limit=limit, truncated=truncated,
               kind="closing_comparison", compares=CLOSE_LABEL, compared_at=now,
               by_event_status=_count(r.get("event_status") or "none" for r in results))
    if results_out is not None:
        results_out.extend(results)
    return out


def _count(xs):
    out = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return dict(sorted(out.items()))


CMP_COLS = ("sport", "key", "event", "line_at_grade", "forecast_id", "side", "variant", "graded_at", "start", "status", "reason",
            "detail", "closing", "closing_seen", "last_seen", "movement", "toward_side", "event_status", "excluded", "rule",
            "grade_category", "close_category")
CMP_STATE = ("forecast_id", "side", "status", "reason", "detail", "closing", "closing_seen", "last_seen", "movement",
             "toward_side", "event_status", "excluded")


def _cmp_val(rec, c):
    v = rec.get(c)
    return None if v is None else str(v) if c == "forecast_id" else v


def compare_write(con, sport, results, now):
    """The closing comparison's own append-only record (closing_compare table): a row per (sport, key, event, line at grade)
    when none exists or the latest differs in any of CMP_STATE. Separate from the side rows (the usual-line record), with its
    own timestamps (graded_at = the side row's grade time, closing_seen, last_seen, compared_at). -> rows inserted."""
    latest = {}
    evs = sorted({r["event"] for r in results})
    for i in range(0, len(evs), PARAMS):
        part = evs[i:i + PARAMS]
        for row in con.execute(
                f"SELECT key, event, line_at_grade, {', '.join(CMP_STATE)} FROM closing_compare WHERE id IN (SELECT MAX(id) "
                f"FROM closing_compare WHERE sport = ? AND event IN ({','.join('?' * len(part))}) GROUP BY key, event, "
                "line_at_grade)", [sport] + part):
            latest[(row[0], row[1], row[2])] = tuple(row[3:])
    n = 0
    with con:
        for r in results:
            rec = dict(r, sport=sport, rule=CMP_RULE)
            k = (rec["key"], rec["event"], rec["line_at_grade"])
            st = tuple(_cmp_val(rec, c) for c in CMP_STATE)
            if latest.get(k) == st:
                continue
            con.execute(f"INSERT INTO closing_compare ({', '.join(CMP_COLS)}, compared_at) VALUES "
                        f"({','.join('?' * len(CMP_COLS))},?)", tuple(_cmp_val(rec, c) for c in CMP_COLS) + (now,))
            latest[k] = st
            n += 1
    return n


def _coverage_pass(con, now, cov):
    passes = []
    r = con.execute("SELECT v FROM meta WHERE k = 'coverage_passes'").fetchone()
    try:
        passes = json.loads(r[0]) if r else []
    except ValueError:
        passes = []
    passes = (passes + [{"at": now, **cov}])[-COVERAGE_PASSES:]
    with con:
        con.execute("INSERT INTO meta (k, v) VALUES ('coverage_passes', ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
                    (json.dumps(passes, separators=(",", ":")),))


def maybe_report(con, directory, sport, now, every_s=REPORT_EVERY_S, force=False):
    """Build and save the admin report (summary + closing comparison + coverage passes) when the last one is at least
    every_s old. -> 'written' / 'fresh'. The admin route serves the saved file only."""
    r = con.execute("SELECT v FROM meta WHERE k = 'report_at'").fetchone()
    if not force and r and (_days(now, r[0]) or 0) * 86400 < every_s and (Path(directory) / REPORT_FILE).exists():
        return "fresh"
    row = con.execute("SELECT v FROM meta WHERE k = 'coverage_passes'").fetchone()
    try:
        passes = json.loads(row[0]) if row else []
    except ValueError:
        passes = []
    results = []
    cmp_doc = closing_compare(con, sport, now, results_out=results, directory=directory)
    cmp_doc["records_written"] = compare_write(con, sport, results, now)
    cmp_doc["records"] = con.execute("SELECT COUNT(*) FROM closing_compare WHERE sport = ?", (sport,)).fetchone()[0]
    doc = {"sport": sport, "version": lu.VERSION, "at": now, "comparisons": COMPARISONS, "summary": _summary(con, sport),
           "eligibility": eligibility_summary(con), "closing_comparison": cmp_doc, "line_category": category_summary(con),
           "coverage": {"buckets": list(COVERAGE), "passes": passes,
                        "actual": (passes[-1].get("actual") if passes else None), "actual_rule": ACTUAL_RULE,
                        "lc6": (passes[-1].get("lc6") if passes else None)}}
    from .expansion_history import atomic_json
    atomic_json(Path(directory) / REPORT_FILE, doc)
    with con:
        con.execute("INSERT INTO meta (k, v) VALUES ('report_at', ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v", (now,))
    return "written"


def category_summary(con):
    """lc-6 admin: the stored closings by line category per platform - from the row's own sides, else its latest
    closings_sides row - the unverified reasons, and how many pre-lc-4 closings still wait for the backfill. SQL GROUP BY
    only (no closings row is pulled into the process)."""
    by, reasons = {}, {}
    for platform, sides, ecat, ewhy, n in con.execute(
            "SELECT c.platform, c.sides, s.category, s.reason, COUNT(*) FROM closings c LEFT JOIN closings_sides s ON c.sides IS "
            "NULL AND s.id = (SELECT MAX(x.id) FROM closings_sides x WHERE x.closing_id = c.id) GROUP BY 1, 2, 3, 4"):
        cat, why = line_category(platform, sides) if sides is not None or ecat is None else (ecat, ewhy)
        if sides is None and ecat is None:
            why = "backfill_pending"
        p = str(platform)
        by.setdefault(p, {})[cat] = by.setdefault(p, {}).get(cat, 0) + n
        if why:
            reasons.setdefault(p, {})[why] = reasons.setdefault(p, {}).get(why, 0) + n
    return {"rule": CMP_RULE, "by_platform": dict(sorted(by.items())), "unverified_reasons": dict(sorted(reasons.items()))}


ACTUAL_RULE = ("per platform: players with a pre-start line (book ids), resolved players and standard keys (player, stat, "
               "period, platform); prior_events = each key's DISTINCT eligible prior events (rows, revisions, books and "
               "markets of one event count once); qualifying_lines = lines with a usual line (at least 3 such events)")


def eligibility_summary(con, sample=REPORT_SAMPLE):
    """Latest eligibility status per event (and the player voids): counts by status and the latest events that do not count."""
    rows = con.execute("SELECT event, player, status, detail, source, start, checked_at FROM eligibility WHERE id IN "
                       "(SELECT MAX(id) FROM eligibility GROUP BY event, player) ORDER BY id DESC").fetchall()
    ev = [r for r in rows if r[1] == ""]
    return {"rule": ELIG_LABEL, "events": len(ev), "by_status": _count(r[2] for r in ev),
            "player_did_not_play": sum(1 for r in rows if r[1] != "" and r[2] == "did_not_play"),
            "history_rows": con.execute("SELECT COUNT(*) FROM eligibility").fetchone()[0],
            "latest_not_counted": [dict(zip(("event", "status", "detail", "source", "start", "checked_at"),
                                            (r[0],) + tuple(r[2:]))) for r in ev if r[2] != ELIGIBLE_STATUS][:sample]}


def read_report(directory, sport):
    """The saved report (bounded file read), or a note when none is saved yet. Never opens the store."""
    path = Path(directory) / REPORT_FILE
    try:
        if path.stat().st_size > 8_000_000:
            return {"sport": sport, "error": "report too large"}
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"sport": sport, "rows": 0, "note": "not written yet"}
    except (OSError, ValueError) as e:
        return {"sport": sport, "error": f"{type(e).__name__}: {str(e)[:120]}"}


def http_admin(req):
    """GET /api/sports/admin/expansion/line_usual[?sport=soccer|tennis] - admin only (sports/web.py ROUTES). Serves the report
    the worker pass saved (at most REPORT_EVERY_S old while the pass runs); never queries the store on a request."""
    from . import expansion_board as boards
    want = req.query.get("sport")
    sports = [want] if want else list(boards.SPORTS)
    if any(s not in boards.SPORTS for s in sports):
        return 404, {"error": "not found"}
    out = {"flag": on(), "sports": {}}
    for s in sports:
        out["sports"][s] = read_report(boards.root(s), s)
    return 200, out
