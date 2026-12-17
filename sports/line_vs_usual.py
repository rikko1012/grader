"""lu-1 for NBA / NFL: the line vs the player's usual line, and the dated pre-game CHANGE that points the way it moved.

Owner 2026-11-29: "if a line is higher than usual there must be a reason; we must figure out that reason whenever we grade."
Weight 0: nothing here is read by a side, chance, letter, stake, units, settlement, record, forecast id or model tag. The
definitions are the shared core's (sports/line_usual.py = the esports line_usual.py word for word; the sports package never
imports an esports module - sports/tests/test_line_vs_usual.py checks the two files are identical).

The parts, all in the WORKER (members only read the prebuilt player file):

1. Closings index (fill(): a bounded step of the existing settle-post job, sports/worker._post_settle - a scheduler job of its
   own moved the replayed board / prebuilt cadence, sports/tests/test_sports_stall_1108.py; manual: python -m
   sports.line_vs_usual fill nba nfl): <SPORTS_DATA_DIR>/line_usual.db table `closings`, one row
   per (platform, offer identity, event) - the CLOSING line of that offer = the last non-late revision known at or before the
   game's REAL start (canonical event record, a delayed game carries its new start), by the settled-pick note's rule
   (sports/line_moves.of_rows: nothing when the first revision came after the start, when more revisions exist than were
   read, or when a different line shows after the start). Only pick'em boards (PrizePicks / Underdog), only standard lines
   (stored variant standard / balanced, and since lc-4 one_sided = the same standard threshold with one side offered -
   never goblin / demon / alternate / Kalshi rungs / promotional). Until lc-4 an Underdog closing also had to offer both
   sides; owner 2026-11-29 item 1 removed that gate (the sides offered are recorded instead, see 7). An event is read once it started
   SETTLE_H ago (its post-start revisions are in) and marked done in `closings_done`; a pass stops at its time budget and
   the next one resumes (rows are INSERT OR IGNORE). An event that the deadline stops while it was the FIRST event of its
   pass AND had spent at least TRY_SHARE of a slice of at least MIN_TRY_S seconds on its own reads (a pass cut short by
   the event listing or a tiny manual --budget never counts) records an attempt in `closings_tries`; after MAX_TRIES such
   attempts it is marked done
   with skipped = 1 (counted as "skipped" in the pass summary and the admin route), so one slow event never stalls the
   older ones behind it. The same pass walks back LOOKBACK_D days, newest first, so the first passes are the bounded
   one-time backfill (archived offers read through records_all and the archive's bounded LRU, exactly as line_moves
   reads them).
   lc-3 (2026-11-29, prod: two settle-post passes spent the whole 120 s slice and wrote 0 closings). Mechanism measured
   on a production-scale local fixture; the prod cause is unconfirmed (no settle-post had run on lf-2, so its stage
   summary did not exist yet when this was written - check settle_post_stages.line_closings after deploy): the
   per-event identity listing ("platform IN (...)") was served from records_feed_seen (kind, platform) - every hot
   PrizePicks / Underdog revision of every league, row by row, for EACH event (local fixture, 2.05 M hot pick'em rows:
   12.4 M SQLite VM steps and 3.3 s warm / 34 s cold per event; prod holds up to 5.25 M hot rows on a slower disk). A
   listing longer than the 60 s per-league slice is interrupted by the deadline before one identity is read (on the
   fixture at a 3 s slice the old code wrote 0 closings in 3 passes; at 60 s it read 16 events per pass).
   Now +platform (IDENTS_SQL: the event index, ~0.1 M steps, ~5 ms). Discovery is inside the budget too and never lists
   every event: `fill_events` (append-only) holds the event revisions read from the canonical store in DISC_PAGE pages
   (index records_league) through two persisted cursors in `fill_cursor` (append-only history, latest row per league /
   cursor is current): 'head' forward from its known time (each pass re-reads HEAD_OVERLAP_H before it, and the lc-4
   revisit queue re-reads discovered not-final games, so a revision stored late with an earlier known time is not
   lost), 'back' backward from where the head started to LOOKBACK_D days ago. A pass: comparison slice, el-1 re-checks,
   head pages (until HEAD_SHARE), then the newest discovered final unread game first, one back page whenever none is
   pending; only FINAL games are read (el-1).

1b. Eligibility el-1 (ELIG_DEFINITION; table `closings_elig`, append-only, insert-on-change per (rule, league, event,
   offer); offer '' = the event): a prior game's closing counts toward the usual line only when the game's canonical
   record is final with an ESPN start before now, equal to the start its closings were read against (a rescheduled game
   counts at its new start), and the line was not void under sports/settlement.py (every current settled side void, or
   the player's final participation did-not-play without played). Postponed / cancelled / suspended / not-final games and
   void lines never count; a closing with no el-1 event row is not counted. Discovery writes the event rows; check_event
   writes them for read events (and the line exceptions); lc-5 re-checks a read game of ANY age when a settlement or
   box-score revision of it is stored after its last check (reconcile, see 8). The closings
   rows are never changed: BoardPass reads them through eligible_filter (coverage `prior_excluded` counts by reason).

2. Board pass (BoardPass, inside snapshots.build): per offered standard pick'em line on the board (game not started), the
   usual line = line_usual.usual() over that key's closings (same player id / stat / scope / platform, current event
   excluded, events started before now), and the facts - each a CHANGE between tonight and the exact games behind the usual
   line, from data known before the game as of this build:
     teammate_out      a current teammate ESPN has definitely ruled out of tonight's game (the av-1 ruling: status out / IR /
                       suspended with ESPN's own designation and a return date after the game, or the NFL inactive list),
                       whose CURRENT injury record (the one the ruling is read from) was observed before both the build and
                       the start - not the first-ever listing: earlier revisions are not read - and who played in at least
                       half of those games (game store box scores)
     player_returning  the player missed the last RETURN_MISSED+ games (box-score did-not-play) after those games
     role_up           started each of the last 3 completed games vs started at most a third of those games (game store starter flag)
     minutes_up        NBA minutes over the last 3 games vs those games
     usage_up          NBA FGA + 0.44 FTA + TOV per game / NFL targets, carries or pass attempts over the last 3 vs those games
     form_up/form_down the average over the last FORM_N games vs the usual line
     rest_change       NBA second night of a back-to-back tonight vs rested in those games (or the reverse)
     pace_up/pace_down game total tonight vs the median total of those games (ESPN pickcenter as of each start)
     favourite_more /  the team's moneyline win chance tonight vs the median in those games (same rows)
     underdog_more
     team_changed      NOT emitted (no data-derived direction: copying the move's direction would explain every trade)
     slate_repriced    the platform moved most other lines on this game the same way (line_usual.slate_shift)
   Box-score facts (form / minutes / usage / returning / rest / team) read only snapshots.player_games rows - final stat
   observations known at or before the build (obs.final, known_at <= now) of games that started before the build - and
   _facts re-checks start and observed_at against the build time; the game-store fact (role_up) reads only completed games
   (completed = 1) that started before the build.
   The block (line_usual.block) goes into the player file as `line_vs_usual` (a list of {"p", "e", "stat", "scope", "b"}) for
   MOVED lines only (dir set: an unmoved line has nothing to show, so it stays out of the member /api/sports/player payload;
   the side store still logs it); the board rows and quotes are never touched. Member text = fixed templates of numbers and
   dates, gender-neutral, filtered by HEDGE. Every reason has used = False: no lu-1 fact is proven to be an input of the
   model version live on the board row (owner grading-factor rule: weight 0 until a walk-forward test passes).

3. Side store (BoardPass.finish): table `side` in the same file, append-only (triggers abort UPDATE / DELETE). The shared
   lu-1 rule: a row is INSERTED when no row exists yet for (sport, key, event, line) or when the LATEST row for it differs in
   any of dir, codes, usual, n, gap, explained - so A -> B -> A writes three rows and the latest row always equals what the
   card shows now; a line that stops being moved gets a row too (dir NULL). key = platform|player|stat|scope. Rows carry the
   event start (ISO, `start`) and the pass time (`at`), plus - for the research/eval_1129/PREREG_LX2.md join - the forecast
   attached to that quote at that pass (`forecast_id`, `model_version`) and that forecast's board lean (`model_side`,
   results_public.lean_side: over / under / NULL, the rule the record scores). Those three are NOT part of the change test
   (the shared rule), so the latest row's forecast_id is the one attached when that state was first recorded: the
   registration takes the model's live side from the line's settled record (sport record by platform, event, player, stat,
   scope, line) and uses the row's forecast_id only as a cross-check. Summaries (admin route /api/sports/admin/line_usual,
   sports/api_line_usual.py) read the latest row per (sport, key, event, line).
   2026-11-29 (PREREG_LX2_AMEND1 #3-#7): a new row also carries the GRADED quote's own offer_id, offer_revision,
   offer_observed_at and variant (columns added by ADD COLUMN; older rows keep NULL, never updated). model_side is computed
   once, at that pass, from that forecast revision's own saved chances - the original side, never recomputed. Table side_fc
   (append-only) keeps every forecast revision attached to a logged line (forecast id, model version, its side, forecast_at,
   for_revision, offer id / revision / observed time, pass time) whenever it differs from that line's latest side_fc row,
   so a later revision never rewrites an earlier one. The player file entry names the forecast it was built beside ("f");
   the card shows the block only beside that same forecast (workspace_sports.line_vs_usual).

4. Closing comparison (compare_done, run by fill after each pass's events, own store only; label "line movement after the
   grade, relative to the original side"). For each logged line of a READ event: its latest side row graded before the
   event's real start, with the original side stored on that row, against the verified closing of the SAME offer
   (platform, offer id, event, player, stat, scope, standard variant; known at or before the real start; never a later
   price, never another offer id). movement = closing - line at grade; toward_side = movement for an Over, -movement for
   an Under. No closing = status 'unavailable' with a reason (no_closing / post_lock_only / alternate_only / variant_unknown
   / ambiguous / graded_after_lock; fill records why an offer had no closing in closings_miss), never 0 movement; a row
   whose forecast had no side is 'excluded' (no_original_side). Rows are written once per (side row, CMP_RULE) and frozen;
   a corrected rule appends under a new tag. The admin route only aggregates them (unavailable / pending / not started
   counted apart). It describes line movement, nothing more: it is not evidence of returns, and a reason is not evidence of
   better forecasts. The lx-2 study is observational (no automatic promotion); W48 and earlier weeks are development
   evidence, not a holdout.

5. Coverage (BoardPass, admin only): per pass the unique pick'em lines seen, standard lines, with a usual line, moved
   above / below, explained / unexplained, and lines without a usual line by reason (COVERAGE_REASONS), in the manifest
   and in table `coverage` (appended when the counts change). lc-3: a period line (1h / 1q ...) is matched scope-exact
   and filled like a full-game line, so it gets the same history reason (unsupported_period stays 0 for NBA / NFL; the
   2026-11-29 "unsupported" counts were period lines with no closings yet); `period_lines` counts them apart, and
   `prior_excluded` counts prior closings left out by el-1.

6. Two comparisons, kept apart (lc-3, admin route): `usual_line` = "current line vs prior games' closing lines" (side
   rows: current_line, usual_line, prior_events_n, prior_events / prior_through_start = side.usual_events / usual_through,
   usual_as_of = the pass time) and `closing_comparison` = "this pick's original line at grade vs this event's closing
   line" (closing_cmp rows: line_at_grade, graded_at, original_side, closing_line, closing_known_at). Different labels,
   field names and timestamps; neither is evidence of accuracy or returns.

Reasons are context: every reason is weight 0 and no forecast revision records a contribution from any of them
(forecast_view "contributions" is None), so nothing here says a reason influenced a projection.

7. lc-4 (owner 2026-11-29 round 4; data consistency and reliability only, weight 0, no accuracy claim):
   - one-sided standard lines (item 1): a verified standard pick'em line counts as a closing / current line whichever
     sides it offered (standard_threshold: stored standard / balanced / one_sided, not promotional; goblin / demon /
     alternate / ladder rungs stay out). closings.sides_available and side.sides_available (ADD COLUMN) record the sides
     offered; only the line value is averaged, and the card block names no side. When one game has a two-sided and a
     one-sided closing of a key, the two-sided one is that game's line (prior_rows). Identities refused before lc-4 only
     for their sides are re-read once (reread_one_sided, persisted 'os_reread' cursor over closings_miss ids); their
     comparison waits for it. The only lu-1 computation needing both prices is the moneyline win chance (_win_prob),
     which already returns nothing without both teams' prices.
   - closing comparison lc-2 (item 3): every unit gets the usual line's el-1 rule (cmp_exclusion): did_not_play,
     void_settlement, not_final, start_changed, postponed / cancelled / suspended, not_checked ... -> status 'excluded'
     with that reason, base_status / base_reason = the comparison without it (ADD COLUMN). check_event also writes el-1
     line rows for the logged lines' offers. A later el-1 change appends a cmp_excl row (insert-on-change); closing_cmp
     rows (lc-1 and lc-2) are never changed, and lc-1 rows are reported apart (older_rules).
   - revisit queue (item 4): replaces refresh_open's 4-day cutoff for not-final games (table revisit, see
     process_revisit). The comparison refreshes a game's el-1 rows right before it compares it.
   - coverage by platform (item 7): unique players, unique keys (player, stat, period, platform), DISTINCT eligible prior
     games per key (0 / 1 / 2 / 3+), lines, qualifying lines and moved lines (coverage.by_platform); one game counts once
     however many revisions, offer ids, books or markets it has. Thresholds unchanged (line_usual.MIN_EVENTS / MAX_EVENTS).

8. lc-5 (owner 2026-11-30; weight 0, display / admin data only, no accuracy claim):
   - late corrections (item 1): the 4-day re-check window (ELIG_RECHECK_D) is gone. reconcile() walks the settlement and
     box-score revisions stored since the last pass through two persisted cursors per league (fill_cursor
     'recon_settlement' / 'recon_stat'), bounded (RECON_PAGE x RECON_PAGES revisions per kind, at most the pass's el-1
     game budget re-checked, RECON_LAG_M behind the pass), resumable, and re-checks only the read games those revisions
     belong to whose last check could not see them (elig_recon.seen_rid). A change appends closings_elig / cmp_excl /
     cmp_result rows; nothing is updated. Counts per pass: fill()["eligibility"]["reconcile"] (settle-post stages
     line_closings.<league>.eligibility.reconcile), table recon_pass and the admin route (closings.<league>.reconcile).
   - unit records (item 3): cmp_result keeps each lc-2 unit's actual result as read (settlement revision and status of the
     original side, box value, outcome / status at the unit's own line, participation), insert-on-change, written at
     compare time, by the reconciliation and once for units compared before lc-5. The admin route lists units of every
     status (closing_comparison.units, or every unit of one event) with the saved closing line, line at grade, original
     side, result and its earlier rows, the exclusion and every appended cmp_excl row.
   - identity audit (item 2): admin usual_line.identity_audit checks every closing behind each current moved line against
     the line's own identity (platform, player id, stat, period, stored variant, sides offered) and recomputes the usual
     line from those rows; a two-sided-only recompute is reported apart (display only: lc-4 counts one-sided standard
     lines by owner decision).

9. lc-6 (owner 2026-11-30: "keep legitimate one-sided offers in their own category"; weight 0, display / admin only):
   - line category (line_category): every closing and every current line is two_sided_standard, one_sided_over,
     one_sided_under or unverified_sides, read from ONE stored record - its platform, stored variant, the sides that
     record offered. PrizePicks lists its own sides (no per-side suspension), so its offered sides are its listing
     (SPORTS_PP_ONESIDED is never read here). Underdog marks a one-listed line one_sided (adapters.ud_offers, since
     ab0c8934); a 'balanced' record offering one side cannot be told from a suspension (the record names no adapter
     version, the rule's deploy time is not recorded) and is unverified unless an earlier revision of the same offer at
     the same line offered both. A NULL recorded before lc-4 is unverified on EVERY platform - never inferred from the
     filter that admitted it.
   - side availability backfill (sides_backfill, inside fill, SIDES_SHARE of the pass; compare_done does a game's own
     closings first): each closing whose own columns leave it unverified is read from its OWN stored offer revision
     (records_all by the offer identity + the closing revision; up to EVIDENCE_REVS earlier same-line revisions when that
     one is not conclusive) and the result is APPENDED to closings_sides (category, sides, evidence rid / revision /
     field, or the reason it stays unverified); closings rows are never changed. Persisted cursors 'sides_back' (newest
     game first) and 'sides_new' (rows written later); a cursor never passes a row it did not handle.
   - usual line (prior_sets): only el-1 eligible prior closings of the SAME verified category as the current line;
     unverified priors are preserved but out of the verified usual line, the moved-line headline and its denominator.
     The card block, the side row and the moved counts use the verified usual line only; a current line that is itself
     unverified gets none. A line whose latest side row still carries a usual line and that has none now gets a
     withdrawn side row (usual / dir NULL), so the latest side row always matches the card (admin counts it apart).
   - admin coverage (coverage.<sport>.latest.lc6, per platform and per platform|period): lines by category, verified
     comparisons (lines, moved), uncertain historical comparisons (lines whose usual would need unverified priors, and
     how many moved under them), the lc-4 rule's moved lines split by outcome (verified_moved_same_dir /
     depended_on_unverified_priors / depended_on_category_mixing / current_line_unverified), prior closings excluded by
     reason. usual_line.closings.<league>.line_category: closings by category, unverified reasons, backfill cursors.
   - closing comparison rule lc-6 (lc-2 rows stay as written, older_rules): an available unit also needs the same
     verified category at grade (graded_category: the side row's recorded sides, else the graded quote's own stored
     revision) and at close; a change is excluded as category_changed (never a movement), an unestablished end as
     sides_unverified - reported apart as uncertain_historical. Each unit's result row carries settlement_check (the
     settlement is the unit's own offer for the same player / stat / event in a decided status; compatible_other_line
     when settled at a line other than the closing line) and a new result row is appended only when the result's
     CONTENT changes (RESULT_CONTENT: a re-stored identical correction appends nothing).
   - the admin route's cache key carries the correction generation (generation(): newest row ids of closings_elig /
     cmp_excl / cmp_result / closings_sides), so a correction is in the next admin read.

SCOUT_LINE_USUAL: on unless set to "0". Off = no closings pass, no player-file key, no side row, no manifest key.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sqlite3
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median

from . import availability, capabilities, config, line_moves, line_usual, store

FLAG = "SCOUT_LINE_USUAL"
VERSION = line_usual.VERSION
PICKEM = ("prizepicks", "underdog")
STD_VARIANTS = ("standard", "balanced")         # stored variants that are a pick'em board's standard line
SETTLE_H = 3.0                                  # an event's closings are read this long after its real start
LOOKBACK_D = float(os.environ.get("SCOUT_LINE_USUAL_LOOKBACK_D", "45"))
PASS_BUDGET_S = 150.0
EVENTS_PER_PASS = 60
PROGRESS_OPS = 20000                            # SQLite VM steps between deadline checks
MAX_TRIES = 3                                   # passes an event may stop as its pass's first event before it is skipped
MIN_TRY_S, TRY_SHARE = 10.0, 0.5                # an attempt = the event alone used >= half of a slice of >= 10 s
SEEN_COMMIT = 25                                # lf-2: identities read between commits of an event's progress
PRIOR_READ = 40                                 # closings read per key (newest first) - usual() keeps the last 10
SIDE_MAX_ROWS = 2_000_000                       # the side store stops growing here (admin shows it)
MISS_MAX_ROWS = 3_000_000                       # closings_miss / side_fc / closing_cmp / coverage stop growing here
CMP_RULE = "lc-6"                               # closing comparison rule tag (a corrected rule appends under a new tag;
                                                # lc-6 = the line-category + settlement-compatibility rule, see 9)
CMP_OLD_RULES = ("lc-1", "lc-2")                # earlier rule tags - their rows stay as written, reported apart
# lc-4 (owner 2026-11-29 item 3): a comparison unit whose game / line is not el-1 eligible is excluded, by this reason
CMP_EXCL = {"player_did_not_play": "did_not_play", "void_settlement": "void_settlement", "status_not_final": "not_final",
            "start_not_before_now": "not_final", "start_changed": "start_changed", "status_postponed": "postponed",
            "status_cancelled": "cancelled", "status_suspended": "suspended", "no_event_record": "no_event_record",
            "no_real_start": "no_real_start", "not_checked": "not_checked"}
CMP_EXCL_REASONS = tuple(dict.fromkeys(CMP_EXCL.values()))
# lc-4 (owner item 1): a verified standard threshold with one side offered is a closing too ('one_sided' is set by the
# Underdog adapter only on a balanced line and by capabilities.variant_of only on a PrizePicks standard line)
CLOSING_VARIANTS = STD_VARIANTS + ("one_sided",)
# lc-6 (owner 2026-11-30): the LINE CATEGORY of every closing and every current line (see 9). A usual line uses only prior
# closings of the SAME verified category; a closing comparison needs the same category at grade and at close.
TWO_SIDED, ONE_OVER, ONE_UNDER, UNVERIFIED = "two_sided_standard", "one_sided_over", "one_sided_under", "unverified_sides"
CATEGORIES = (TWO_SIDED, ONE_OVER, ONE_UNDER, UNVERIFIED)
VERIFIED_CATEGORIES = (TWO_SIDED, ONE_OVER, ONE_UNDER)
# Underdog stores a line that LISTS one side as variant one_sided only since ab0c8934 (committed 2026-11-06T04:47Z, first
# on origin/main 2026-11-07T15:41Z); before it such a line was stored 'balanced' with the unlisted side not offered - the
# same record as a two-sided line with one side suspended. The record carries no adapter version and the deploy time of
# that rule is not recorded anywhere, so a 'balanced' revision offering one side is unverified WHENEVER it was stored,
# unless an earlier revision of the same offer at the same line and variant offered both (owner 2026-11-30: never infer
# side availability from the code that admitted a record).
UNVERIFIED_REASONS = ("sides_not_recorded", "single_side_listing_unknown", "no_side_offered", "one_sided_side_not_offered",
                      "inconsistent_sides", "revision_not_found", "payload_unreadable", "no_side_information",
                      "not_a_pickem_line")
CMP_IDENT_REASONS = ("sides_unverified", "category_changed")    # lc-6 comparison exclusions (identity, not el-1)
EVIDENCE_REVS = 8                               # earlier revisions' payloads read per closing when its own is not conclusive
REREAD_SHARE, REREAD_PER_PASS = 0.25, 3000      # lc-4: one-time re-read of identities refused only for one side offered
CMP_EVENTS_PER_PASS = 200                       # read events compared per fill pass (the rest next pass)
CMP_ROWS_MAX = 20000                            # side rows read per event (bounded)
CMP_SHARE = 0.1                                 # share of a fill pass reserved (first) for the comparison of read events
CMP_LABEL = "line movement after the grade, relative to the original side"
CMP_REASONS = ("no_closing", "post_lock_only", "alternate_only", "variant_unknown", "ambiguous", "graded_after_lock")
COVERAGE_REASONS = ("fewer_than_3_events", "alternate_line", "unsupported_period", "no_history_source", "identity_unresolved",
                    "stale_or_missing_price", "sides_unverified")
# member pages never show unsure wording: the esports card_grade_inputs.HEDGE word for word (parity test)
HEDGE = re.compile(r"\b(unconfirmed|may|likely|pending|unknown|questionable|doubtful|probable|day[-_ ]to[-_ ]day|uncertain|not validated|no bet|not available|yet)\b", re.I)

# frozen thresholds (2026-11-29, before any lu-1 row was saved)
RECENT_N = 3
FORM_N = 5
FORM_ABS, FORM_REL = 1.0, 0.15
MIN_ABS, MIN_REL = 4.0, 0.15
USAGE_REL = 0.20
USAGE_ABS = {"usg": 2.0, "targets": 2.0, "rush_att": 3.0, "pass_att": 5.0}
ROLE_MAX_SHARE = 1.0 / 3.0
B2B_DAYS = 1.6
REST_DAYS = 2.0
B2B_RARE, B2B_COMMON = 0.2, 0.5
TEAM_SHARE = 0.5
MATE_SHARE, MATE_MIN = 0.5, 2
NFL_OFFENSE_POS = {"QB", "RB", "FB", "WR", "TE"}   # tp-1: the only NFL teammates whose absence can explain an offensive line
RETURN_MISSED = 2
PACE_ABS = {"nba": 6.0, "nfl": 3.0}
WIN_DIFF = 0.10
MIN_GAMES = 3                                   # those-games side of a comparison needs at least this many games
NFL_OPP = (("rec", "targets", "Targets"), ("rush", "rush_att", "Carries"), ("pass", "pass_att", "Pass attempts"))

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS closings (
         id INTEGER PRIMARY KEY, league TEXT NOT NULL, platform TEXT NOT NULL, offer_id TEXT NOT NULL,
         player_id TEXT NOT NULL, stat TEXT NOT NULL, scope TEXT NOT NULL, variant TEXT, event_id TEXT NOT NULL,
         start TEXT NOT NULL, line REAL NOT NULL, known_at TEXT NOT NULL, revision INTEGER NOT NULL, filled_at TEXT NOT NULL,
         sides_available TEXT, UNIQUE (platform, offer_id, event_id))""",
    "CREATE INDEX IF NOT EXISTS closings_key ON closings (player_id, stat, scope, platform, start)",
    """CREATE TABLE IF NOT EXISTS closings_done (
         league TEXT NOT NULL, event_id TEXT NOT NULL, start TEXT NOT NULL, offers INTEGER NOT NULL,
         closings INTEGER NOT NULL, done_at TEXT NOT NULL, skipped INTEGER NOT NULL DEFAULT 0,
         PRIMARY KEY (league, event_id))""",
    """CREATE TABLE IF NOT EXISTS closings_tries (
         id INTEGER PRIMARY KEY, league TEXT NOT NULL, event_id TEXT NOT NULL, at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS closings_tries_ev ON closings_tries (league, event_id)",
    # lf-2: identities of an event already read (closing written, or no closing / alternate / other game) - a pass that the
    # deadline stops mid-event keeps its progress and the next pass resumes after them (an event is never re-read from 0)
    """CREATE TABLE IF NOT EXISTS closings_seen (
         league TEXT NOT NULL, event_id TEXT NOT NULL, source TEXT NOT NULL, source_key TEXT NOT NULL, at TEXT NOT NULL,
         PRIMARY KEY (league, event_id, source, source_key))""",
    """CREATE TABLE IF NOT EXISTS side (
         id INTEGER PRIMARY KEY, version TEXT NOT NULL, sport TEXT NOT NULL, key TEXT NOT NULL, event TEXT NOT NULL,
         start TEXT, platform TEXT, player_id TEXT, stat TEXT, scope TEXT, line REAL NOT NULL, usual REAL, n INTEGER,
         gap REAL, dir TEXT, explained INTEGER, codes TEXT NOT NULL DEFAULT '', at TEXT NOT NULL, forecast_id TEXT,
         model_version TEXT, model_side TEXT, offer_id TEXT, offer_revision INTEGER, offer_observed_at TEXT, variant TEXT,
         usual_events TEXT, usual_through TEXT, sides_available TEXT, line_category TEXT, category_reason TEXT)""",
    "CREATE INDEX IF NOT EXISTS side_key ON side (sport, event, key, line, id)",
    "CREATE INDEX IF NOT EXISTS side_at ON side (sport, at)",
    "CREATE INDEX IF NOT EXISTS side_start ON side (sport, start)",
    "CREATE INDEX IF NOT EXISTS closings_ev ON closings (league, event_id)",
    # every forecast revision attached to a logged line, with the side THAT revision chose when it was graded (the six-field
    # side rule ignores forecast fields, so a new forecast on an unchanged state is kept here, never by rewriting a side row)
    """CREATE TABLE IF NOT EXISTS side_fc (
         id INTEGER PRIMARY KEY, sport TEXT NOT NULL, key TEXT NOT NULL, event TEXT NOT NULL, line REAL NOT NULL,
         forecast_id TEXT, model_version TEXT, model_side TEXT, forecast_at TEXT, for_revision INTEGER, offer_id TEXT,
         offer_revision INTEGER, offer_observed_at TEXT, at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS side_fc_key ON side_fc (sport, event, key, line, id)",
    # why an offer identity of a read event has no closing (written by fill from the reads it already made)
    """CREATE TABLE IF NOT EXISTS closings_miss (
         id INTEGER PRIMARY KEY, league TEXT NOT NULL, platform TEXT NOT NULL, offer_id TEXT NOT NULL, event_id TEXT NOT NULL,
         player_id TEXT, stat TEXT, scope TEXT, variant TEXT, reason TEXT NOT NULL, filled_at TEXT NOT NULL,
         UNIQUE (platform, offer_id, event_id))""",
    "CREATE INDEX IF NOT EXISTS closings_miss_ev ON closings_miss (league, event_id)",
    # the closing comparison of each logged line, written ONCE per (side row, rule) after the event's closings were read;
    # a corrected rule appends rows under its own tag (never an UPDATE)
    """CREATE TABLE IF NOT EXISTS closing_cmp (
         id INTEGER PRIMARY KEY, rule TEXT NOT NULL, side_id INTEGER NOT NULL, sport TEXT NOT NULL, key TEXT NOT NULL,
         event TEXT NOT NULL, platform TEXT, player_id TEXT, stat TEXT, scope TEXT, line REAL NOT NULL, start TEXT,
         graded_at TEXT, forecast_id TEXT, model_version TEXT, model_side TEXT, offer_id TEXT, offer_revision INTEGER,
         offer_observed_at TEXT, dir TEXT, explained INTEGER, codes TEXT, status TEXT NOT NULL, reason TEXT, detail TEXT,
         closing REAL, closing_known_at TEXT, closing_revision INTEGER, closing_offer_id TEXT, movement REAL,
         toward_side REAL, fc_revisions INTEGER, fc_sides TEXT, computed_at TEXT NOT NULL, base_status TEXT, base_reason TEXT,
         grade_category TEXT, close_category TEXT, category_detail TEXT, usual REAL, UNIQUE (side_id, rule))""",
    "CREATE INDEX IF NOT EXISTS closing_cmp_ev ON closing_cmp (sport, event)",
    "CREATE INDEX IF NOT EXISTS closing_cmp_start ON closing_cmp (rule, sport, start)",
    # board coverage per pass (insert-on-change of the counts), admin only
    """CREATE TABLE IF NOT EXISTS coverage (
         id INTEGER PRIMARY KEY, sport TEXT NOT NULL, at TEXT NOT NULL, counts TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS coverage_sport ON coverage (sport, id)",
    # lc-3: the events the fill pass has discovered (append-only; a row when an event's newest revision seen so far is
    # newer than its latest row) - read from the canonical store in bounded pages, so discovery never lists every event
    """CREATE TABLE IF NOT EXISTS fill_events (
         id INTEGER PRIMARY KEY, league TEXT NOT NULL, event_id TEXT NOT NULL, revision INTEGER NOT NULL, start TEXT,
         start_source TEXT, status TEXT, rescheduled INTEGER NOT NULL DEFAULT 0, known_at TEXT NOT NULL, seen_at TEXT NOT NULL,
         UNIQUE (league, event_id, revision))""",
    "CREATE INDEX IF NOT EXISTS fill_events_ev ON fill_events (league, event_id, revision)",
    "CREATE INDEX IF NOT EXISTS fill_events_start ON fill_events (league, start)",
    # lc-3: the discovery cursors (append-only history; the latest row per (league, cursor) is the current one):
    # 'head' walks event revisions forward from the newest known time it has read, 'back' walks the lookback backwards
    """CREATE TABLE IF NOT EXISTS fill_cursor (
         id INTEGER PRIMARY KEY, league TEXT NOT NULL, cursor TEXT NOT NULL, known_at TEXT NOT NULL, rid INTEGER NOT NULL,
         done INTEGER NOT NULL DEFAULT 0, rows INTEGER NOT NULL DEFAULT 0, at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS fill_cursor_lg ON fill_cursor (league, cursor, id)",
    # lc-3: event-status / settlement eligibility of the closings (append-only, insert-on-change per (rule, league, event,
    # offer); offer_id '' = the event itself). The closings rows are never touched: usual() input reads them through this.
    """CREATE TABLE IF NOT EXISTS closings_elig (
         id INTEGER PRIMARY KEY, rule TEXT NOT NULL, league TEXT NOT NULL, event_id TEXT NOT NULL,
         platform TEXT NOT NULL DEFAULT '', offer_id TEXT NOT NULL DEFAULT '', eligible INTEGER NOT NULL, reason TEXT,
         event_status TEXT, real_start TEXT, evidence TEXT, checked_at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS closings_elig_ev ON closings_elig (rule, league, event_id, id)",
    # lc-4 (owner item 4): the revisit queue of discovered games that are not final yet (append-only; the latest row per
    # (league, event) is its state): 'queued' with next_check_at / attempts (backoff), 'resolved' once the canonical record
    # is final or cancelled, 'abandoned' with its reason after REVISIT_MAX_D days - never dropped silently
    """CREATE TABLE IF NOT EXISTS revisit (
         id INTEGER PRIMARY KEY, league TEXT NOT NULL, event_id TEXT NOT NULL, state TEXT NOT NULL, attempts INTEGER NOT NULL,
         next_check_at TEXT, start TEXT, status TEXT, reason TEXT, at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS revisit_ev ON revisit (league, event_id, id)",
    # lc-4 (owner item 3): a later el-1 change of a frozen comparison unit (insert-on-change per (rule, side row)); the
    # closing_cmp row itself is never changed - the admin summary reads the latest row here when one exists
    """CREATE TABLE IF NOT EXISTS cmp_excl (
         id INTEGER PRIMARY KEY, rule TEXT NOT NULL, side_id INTEGER NOT NULL, sport TEXT NOT NULL, event TEXT NOT NULL,
         excluded INTEGER NOT NULL, reason TEXT, detail TEXT, at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS cmp_excl_side ON cmp_excl (rule, side_id, id)",
    # lc-5 (owner 2026-11-30): the late-correction reconciliation. elig_recon = one row per game re-checked (what stored
    # revision triggered it, the newest store rid the check could see, the rows it appended); recon_pass = the per-pass
    # counts (admin + the settle-post stages file). Cursors are fill_cursor rows 'recon_settlement' / 'recon_stat'.
    """CREATE TABLE IF NOT EXISTS elig_recon (
         id INTEGER PRIMARY KEY, league TEXT NOT NULL, event_id TEXT NOT NULL, trigger TEXT NOT NULL, trigger_rid INTEGER,
         trigger_known_at TEXT, seen_rid INTEGER NOT NULL, elig_rows INTEGER NOT NULL DEFAULT 0,
         cmp_rows INTEGER NOT NULL DEFAULT 0, result_rows INTEGER NOT NULL DEFAULT 0,
         result_changed INTEGER NOT NULL DEFAULT 0, at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS elig_recon_ev ON elig_recon (league, event_id, id)",
    """CREATE TABLE IF NOT EXISTS recon_pass (
         id INTEGER PRIMARY KEY, league TEXT NOT NULL, at TEXT NOT NULL, counts TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS recon_pass_lg ON recon_pass (league, id)",
    # lc-5 (owner item 3): the actual result of each lc-2 comparison unit as the worker read it (the settlement revision of
    # the unit's offer for its original side, the box value, the status at the unit's own line) - insert-on-change per
    # (rule, side row); a later settlement correction appends a row, the earlier rows stay. Admin only, weight 0.
    """CREATE TABLE IF NOT EXISTS cmp_result (
         id INTEGER PRIMARY KEY, rule TEXT NOT NULL, side_id INTEGER NOT NULL, sport TEXT NOT NULL, event TEXT NOT NULL,
         platform TEXT, offer_id TEXT, side TEXT, line_at_grade REAL, settlement_id TEXT, settlement_revision INTEGER,
         settlement_status TEXT, settlement_line REAL, settlement_known_at TEXT, source_value REAL, outcome_at_grade TEXT,
         status_at_grade TEXT, participation TEXT, reason TEXT, at TEXT NOT NULL, settlement_check TEXT)""",
    "CREATE INDEX IF NOT EXISTS cmp_result_side ON cmp_result (rule, side_id, id)",
    "CREATE INDEX IF NOT EXISTS cmp_result_ev ON cmp_result (sport, event)",
    # lc-6 (owner 2026-11-30): the side availability of a closing established from its OWN stored offer revision (or an
    # earlier revision of the same offer at the same line), appended - never by changing the closings row. The latest row
    # per closing_id is its category; evidence_rid / evidence_revision / evidence_field name the record it was read from;
    # an unverified row carries the reason (revision_not_found, no_side_information, single_side_listing_unknown ...).
    """CREATE TABLE IF NOT EXISTS closings_sides (
         id INTEGER PRIMARY KEY, league TEXT NOT NULL, closing_id INTEGER NOT NULL, platform TEXT NOT NULL,
         offer_id TEXT NOT NULL, event_id TEXT NOT NULL, revision INTEGER, sides TEXT, category TEXT NOT NULL, reason TEXT,
         evidence_rid INTEGER, evidence_revision INTEGER, evidence_field TEXT, at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS closings_sides_cl ON closings_sides (closing_id, id)",
    "CREATE INDEX IF NOT EXISTS closings_lg_start ON closings (league, start, id)",
) + tuple(f"CREATE TRIGGER IF NOT EXISTS {t}_no_{op} BEFORE {op.upper()} ON {t} BEGIN SELECT RAISE(ABORT, '{t} is append-only'); END"
          for t in ("closings", "closings_done", "closings_tries", "closings_seen", "side", "side_fc", "closings_miss", "closing_cmp",
                    "coverage", "fill_events", "fill_cursor", "closings_elig", "revisit", "cmp_excl",
                    "elig_recon", "recon_pass", "cmp_result", "closings_sides")
          for op in ("update", "delete"))
# columns added after the first lu-1 build: a store made before them gains them (ADD COLUMN is not an UPDATE)
ADDED = (("closings_done", "skipped", "INTEGER NOT NULL DEFAULT 0"), ("side", "forecast_id", "TEXT"),
         ("side", "model_version", "TEXT"), ("side", "model_side", "TEXT"), ("side", "offer_id", "TEXT"),
         ("side", "offer_revision", "INTEGER"), ("side", "offer_observed_at", "TEXT"), ("side", "variant", "TEXT"),
         ("side", "usual_events", "TEXT"), ("side", "usual_through", "TEXT"),
         # lc-4: the sides offered at the closing revision / on the logged quote ("over,under", "over", "under", "" = none
         # offered at that revision; NULL = recorded before lc-4); the comparison's result without the el-1 exclusion
         ("closings", "sides_available", "TEXT"), ("side", "sides_available", "TEXT"),
         ("closing_cmp", "base_status", "TEXT"), ("closing_cmp", "base_reason", "TEXT"),
         # lc-6: the line category of the logged quote / of both ends of a comparison; the settlement compatibility check
         ("side", "line_category", "TEXT"), ("side", "category_reason", "TEXT"), ("closing_cmp", "grade_category", "TEXT"),
         ("closing_cmp", "close_category", "TEXT"), ("closing_cmp", "category_detail", "TEXT"), ("closing_cmp", "usual", "REAL"),
         ("cmp_result", "settlement_check", "TEXT"))


def enabled():
    return os.environ.get(FLAG, "1").strip() != "0"


def db_path() -> Path:
    return Path(os.environ.get("SCOUT_LINE_USUAL_DB") or config.DATA_DIR / "line_usual.db")


def connect(read_only=False):
    p = db_path()
    if read_only:
        if not p.exists():
            return None
        con = sqlite3.connect(Path(p.as_posix()).resolve().as_uri() + "?mode=ro", uri=True, timeout=10, check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA busy_timeout = 10000")
        return con
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p, timeout=30, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=30000")
    for t, c, decl in ADDED:
        if con.execute(f"SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = '{t}'").fetchone() and \
                c not in {r[1] for r in con.execute(f"PRAGMA table_info({t})")}:
            con.execute(f"ALTER TABLE {t} ADD COLUMN {c} {decl}")
    for s in SCHEMA:
        con.execute(s)
    con.commit()
    return con


def _iso(t):
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dt(s):
    if not s:
        return None
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _g(x):
    return f"{x:.1f}".rstrip("0").rstrip(".") if _num(x) else str(x)


# ------------------------------------------------------------------------------------------------------ 1. closings index
DISC_PAGE = 400                                 # event revisions read per discovery page (one indexed range read)
HEAD_START_H = 48.0                             # a new store's head cursor starts this long before now; back walks older
HEAD_SHARE, ELIG_SHARE = 0.35, 0.2              # head discovery ends by this share of the pass; el-1 re-checks by this one
HEAD_OVERLAP_H = 6.0                            # each pass's head re-reads this much before its cursor: a revision stored
                                                # late with an earlier known time is still found (idempotent rows)
OPEN_MAX = 100                                  # discovered, not-final recent games re-read per pass (one indexed read each)


def _cursor(lcon, league, name):
    r = lcon.execute("SELECT known_at, rid, done FROM fill_cursor WHERE league = ? AND cursor = ? ORDER BY id DESC LIMIT 1",
                     (league, name)).fetchone()
    return (r["known_at"], r["rid"], r["done"]) if r else None


def _save_cursor(lcon, league, name, known_at, rid, done, rows, now):
    lcon.execute("INSERT INTO fill_cursor (league, cursor, known_at, rid, done, rows, at) VALUES (?,?,?,?,?,?,?)",
                 (league, name, known_at, int(rid), int(bool(done)), int(rows), now))


def _record_events(lcon, league, page, now):
    """Append fill_events rows for the decoded event revisions of one page that are newer than the event's latest row, and
    the el-1 event row of each (insert-on-change). -> rows appended."""
    if not page:
        return 0
    eids = sorted({e.event_id for _, _, e in page})
    have = {}
    for i in range(0, len(eids), 400):
        part = eids[i:i + 400]
        for r in lcon.execute(f"SELECT event_id, MAX(revision) FROM fill_events WHERE league = ? AND event_id IN "
                              f"({','.join('?' * len(part))}) GROUP BY event_id", (league, *part)):
            have[r[0]] = r[1]
    best = {}
    for rev, known, e in page:
        if rev > have.get(e.event_id, 0) and rev > best.get(e.event_id, (0,))[0]:
            best[e.event_id] = (rev, known, e)
    rows = [(league, e.event_id, rev, e.start_utc, e.start_source, e.status, 1 if getattr(e, "reschedules", ()) else 0, known, now)
            for rev, known, e in best.values()]
    if rows:
        lcon.executemany("INSERT OR IGNORE INTO fill_events (league, event_id, revision, start, start_source, status, rescheduled, "
                         "known_at, seen_at) VALUES (?,?,?,?,?,?,?,?,?)", rows)
        lo = _iso(_dt(now) - timedelta(days=LOOKBACK_D))
        started = [e for _, _, e in best.values() if not e.start_utc or lo <= e.start_utc <= now]   # prior-game candidates
        if started:
            last = _latest_elig(lcon, league, [e.event_id for e in started])
            _append_elig(lcon, [r for r in (_event_row(lcon, league, e.event_id, e, now, last)[0] for e in started) if r], now)
        # lc-4: a game that is not final enters the revisit queue; a queued game that is final / cancelled now leaves it
        _append_revisit(lcon, _queue_rows(lcon, league, [(e.event_id, e.status, e.start_utc) for _, _, e in best.values()], now))
    return len(rows)


def _decode_events(rows):
    from .contracts import from_dict
    out = []
    for r in rows:
        try:
            e = from_dict(store._unpack(r["payload"]))
        except Exception:                               # noqa: BLE001 - an unreadable revision is skipped
            continue
        if getattr(e, "event_id", None):
            out.append((int(r["revision"]), r["known_at"], e))
    return out


def discover(scon, lcon, league, now, deadline, which="head", page=None, start_at=None):
    """lc-3: one bounded discovery page of the league's canonical ESPN event revisions (hot store, index records_league:
    kind, league, known_at) - 'head' reads forward from its cursor (new revisions: the newest games first), 'back' reads
    backward from where the head started down to LOOKBACK_D days before now (the one-time backfill, resumable). Each page
    appends its cursor row when it moves the cursor forward (head) / back (back), so the next pass resumes after it, never
    from zero. start_at (head only): (known_at, rid) to read from instead of the cursor (the pass's overlap re-read); the
    persisted cursor never moves backwards. -> {"rows", "events", "done", "at": (known_at, rid) after this page}."""
    page = page or DISC_PAGE
    lo = _iso(_dt(now) - timedelta(days=LOOKBACK_D))
    head = _cursor(lcon, league, "head")
    if head is None:                                    # a new store: both cursors start HEAD_START_H before now
        start = _iso(_dt(now) - timedelta(hours=HEAD_START_H))
        _save_cursor(lcon, league, "head", start, 0, False, 0, now)
        _save_cursor(lcon, league, "back", start, 0, False, 0, now)
        lcon.commit()
        head = (start, 0, 0)
    if time.time() > deadline:
        return {"rows": 0, "events": 0, "done": False}
    base = "SELECT rid, revision, known_at, payload FROM records WHERE kind = 'event' AND league = ? AND +source = 'espn' AND " \
           f"{store.CURRENT_SQL} AND "
    if which == "head":
        k, rid = start_at if start_at else head[:2]
        rows = scon.execute(base + "known_at >= ? AND known_at <= ? AND (known_at > ? OR rid > ?) ORDER BY known_at, rid "
                            "LIMIT ?", (league, k, now, k, rid, page)).fetchall()     # a plain range: records_league seeks to k
        n = _record_events(lcon, league, _decode_events(rows), now)
        done = len(rows) < page
        at = (rows[-1]["known_at"], rows[-1]["rid"]) if rows else (k, rid)
        if rows and at > (head[0], head[1]):
            _save_cursor(lcon, league, "head", at[0], at[1], done, len(rows), now)
        lcon.commit()
        return {"rows": len(rows), "events": n, "done": done, "at": at}
    back = _cursor(lcon, league, "back")
    k, rid, bdone = back
    if bdone and k <= lo:
        return {"rows": 0, "events": 0, "done": True}
    rows = scon.execute(base + "known_at >= ? AND known_at <= ? AND (known_at < ? OR rid < ?) ORDER BY known_at DESC, "
                        "rid DESC LIMIT ?", (league, lo, k, k, rid if rid else 1 << 62, page)).fetchall()
    n = _record_events(lcon, league, _decode_events(rows), now)
    done = len(rows) < page
    _save_cursor(lcon, league, "back", rows[-1]["known_at"] if rows else lo, rows[-1]["rid"] if rows else 0, done, len(rows), now)
    lcon.commit()
    return {"rows": len(rows), "events": n, "done": done}


# lc-4 (owner 2026-11-29 item 4): the revisit queue replaces refresh_open's 4-day cutoff (a final stored more
# than HEAD_OVERLAP_H behind the head cursor, for a game more than 4 days old, was never re-read). Every discovered game
# that is not final gets a queue row; each pass re-reads at most REVISIT_PER_PASS DUE games from their canonical record
# (one indexed read each, oldest due first); a game still not final is re-queued with backoff (REVISIT_BASE_H doubling,
# at most REVISIT_CAP_H); it leaves the queue with an explicit row: 'resolved' (final / cancelled) or 'abandoned'
# (REVISIT_MAX_D days after its start, the lookback, with its last status). No history scan: only due rows are read, and
# the one-time seed of games discovered before lc-4 walks fill_events once through a persisted cursor ('revisit_seed').
REVISIT_PER_PASS = OPEN_MAX
REVISIT_BASE_H, REVISIT_CAP_H = 0.5, 24.0
REVISIT_MAX_D = LOOKBACK_D
REVISIT_DONE = ("final", "cancelled")           # a canonical status that decides the game (counts / never counts)


def _latest_revisit(lcon, league, eids):
    out = {}
    eids = sorted(set(eids))
    for i in range(0, len(eids), 400):
        part = eids[i:i + 400]
        for r in lcon.execute(f"SELECT * FROM revisit WHERE league = ? AND event_id IN ({','.join('?' * len(part))}) "
                              f"ORDER BY id", (league, *part)):
            out[r["event_id"]] = r
    return out


def _backoff_h(attempts):
    return min(REVISIT_CAP_H, REVISIT_BASE_H * (2 ** max(0, attempts - 1)))


def _queue_rows(lcon, league, seen, now):
    """seen: [(event_id, status, start)] - the newest known state of each game. -> revisit rows to append: a game that is
    not final enters the queue (next check SETTLE_H after its start, or now); a queued game whose state is now final /
    cancelled gets its 'resolved' row. Games older than REVISIT_MAX_D never enter (they cannot be read any more)."""
    if not seen:
        return []
    lo = _iso(_dt(now) - timedelta(days=REVISIT_MAX_D))
    last = _latest_revisit(lcon, league, [e for e, _, _ in seen])
    rows = []
    for eid, status, start in seen:
        r = last.get(eid)
        if status in REVISIT_DONE:
            if r is not None and r["state"] == "queued":
                rows.append((league, eid, "resolved", r["attempts"], None, start, status, f"status_{status}", now))
        elif start and start >= lo and (r is None or r["state"] == "resolved"):
            due = max(_iso(_dt(start) + timedelta(hours=SETTLE_H)), now)
            rows.append((league, eid, "queued", 0, due, start, status, None, now))
    return rows


def _append_revisit(lcon, rows):
    if rows and (lcon.execute("SELECT MAX(id) FROM revisit").fetchone()[0] or 0) < MISS_MAX_ROWS:
        lcon.executemany("INSERT INTO revisit (league, event_id, state, attempts, next_check_at, start, status, reason, at) "
                         "VALUES (?,?,?,?,?,?,?,?,?)", rows)
        return len(rows)
    return 0


def seed_revisit(lcon, league, now, page=DISC_PAGE):
    """One bounded page of the one-time seed: games discovered before lc-4 (fill_events, by id through the persisted
    'revisit_seed' cursor) whose latest discovered revision is not final enter the queue. -> rows read (0 once done)."""
    cur = _cursor(lcon, league, "revisit_seed")
    if cur is not None and cur[2]:
        return 0
    rid = cur[1] if cur else 0
    rows = lcon.execute("SELECT id, event_id FROM fill_events WHERE league = ? AND id > ? ORDER BY id LIMIT ?",
                        (league, rid, int(page))).fetchall()
    eids = sorted({r["event_id"] for r in rows})
    seen = []
    for i in range(0, len(eids), 400):
        part = eids[i:i + 400]
        for r in lcon.execute(f"SELECT f.event_id, f.status, f.start FROM fill_events f JOIN (SELECT event_id, MAX(revision) rv "
                              f"FROM fill_events WHERE league = ? AND event_id IN ({','.join('?' * len(part))}) GROUP BY "
                              f"event_id) m ON m.event_id = f.event_id AND m.rv = f.revision WHERE f.league = ?",
                              (league, *part, league)):
            seen.append((r["event_id"], r["status"], r["start"]))
    _append_revisit(lcon, _queue_rows(lcon, league, seen, now))
    _save_cursor(lcon, league, "revisit_seed", now, rows[-1]["id"] if rows else rid, len(rows) < page, len(rows), now)
    lcon.commit()
    return len(rows)


def process_revisit(scon, lcon, league, now, deadline, limit=None):
    """The due games of the queue (latest row 'queued', next_check_at <= now), oldest due first, at most `limit`, each
    re-read from its canonical record (one indexed read): a newer revision is recorded (fill_events + el-1, and its
    resolved row when it is final / cancelled); a game still undecided is re-queued with backoff, or abandoned with its
    reason once REVISIT_MAX_D days after its start. -> {"due", "checked", "found", "resolved", "requeued", "abandoned"}."""
    out = {"due": 0, "checked": 0, "found": 0, "resolved": 0, "requeued": 0, "abandoned": 0}
    limit = REVISIT_PER_PASS if limit is None else limit
    due = lcon.execute("SELECT r.* FROM revisit r JOIN (SELECT MAX(id) id FROM revisit WHERE league = ? GROUP BY event_id) m "
                       "ON m.id = r.id WHERE r.state = 'queued' AND r.next_check_at <= ? ORDER BY r.next_check_at, r.id "
                       "LIMIT ?", (league, now, int(limit))).fetchall()
    out["due"] = len(due)
    lo = _iso(_dt(now) - timedelta(days=REVISIT_MAX_D))
    for q in due:
        if time.time() > deadline:
            break
        eid = q["event_id"]
        got = _event_now(scon, eid)
        out["checked"] += 1
        have = lcon.execute("SELECT MAX(revision) FROM fill_events WHERE league = ? AND event_id = ?", (league, eid)).fetchone()[0]
        if got and got[1] > (have or 0):
            out["found"] += _record_events(lcon, league, [(got[1], got[2], got[0])], now)
        cur = _latest_revisit(lcon, league, [eid]).get(eid)
        if cur is not None and cur["state"] != "queued":
            out["resolved"] += 1                        # the new revision decided it (_record_events wrote the row)
            continue
        e = got[0] if got else None
        status, start = getattr(e, "status", None), getattr(e, "start_utc", None) or q["start"]
        if status in REVISIT_DONE:
            row = (league, eid, "resolved", q["attempts"], None, start, status, f"status_{status}", now)
            out["resolved"] += 1
        elif not start or start < lo:
            row = (league, eid, "abandoned", q["attempts"], None, start, status,
                   f"not_final_after_{int(REVISIT_MAX_D)}d" if start else "no_start", now)
            out["abandoned"] += 1
        else:
            n = q["attempts"] + 1
            nxt = max(_iso(_dt(now) + timedelta(hours=_backoff_h(n))), _iso(_dt(start) + timedelta(hours=SETTLE_H)))
            row = (league, eid, "queued", n, nxt, start, status if e is not None else q["status"],
                   None if e is not None else "no_event_record", now)
            out["requeued"] += 1
        _append_revisit(lcon, [row])
    lcon.commit()
    return out


def revisit_summary(lcon, league):
    """Admin: the queue's latest state per game (queued / resolved / abandoned with reasons) and the due count now."""
    if "revisit" not in {r[0] for r in lcon.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}:
        return None
    out = {"queued": 0, "resolved": 0, "abandoned": 0, "abandoned_reasons": {}, "max_attempts": 0, "next_check_at": None}
    for r in lcon.execute("SELECT r.state, r.reason, r.attempts, r.next_check_at FROM revisit r JOIN (SELECT MAX(id) id FROM "
                          "revisit WHERE league = ? GROUP BY event_id) m ON m.id = r.id", (league,)):
        out[r["state"]] = out.get(r["state"], 0) + 1
        out["max_attempts"] = max(out["max_attempts"], r["attempts"] or 0)
        if r["state"] == "abandoned":
            out["abandoned_reasons"][r["reason"]] = out["abandoned_reasons"].get(r["reason"], 0) + 1
        if r["state"] == "queued" and (out["next_check_at"] is None or (r["next_check_at"] or "") < out["next_check_at"]):
            out["next_check_at"] = r["next_check_at"]
    seed = _cursor(lcon, league, "revisit_seed") if "fill_cursor" in {
        r[0] for r in lcon.execute("SELECT name FROM sqlite_master WHERE type = 'table'")} else None
    out["seed_done"] = bool(seed and seed[2])
    return out


def pending_events(lcon, league, now, done, limit=EVENTS_PER_PASS):
    """(event_id, start) of discovered games, newest first, whose LATEST discovered revision is final with an ESPN start
    between LOOKBACK_D days and SETTLE_H hours ago and that are not read yet (el-1: only a final game is read)."""
    t = _dt(now)
    lo, hi = _iso(t - timedelta(days=LOOKBACK_D)), _iso(t - timedelta(hours=SETTLE_H))
    out = []
    for r in lcon.execute("SELECT f.event_id, f.start, f.status, f.start_source FROM fill_events f JOIN (SELECT event_id, "
                          "MAX(revision) rv FROM fill_events WHERE league = ? GROUP BY event_id) m ON m.event_id = f.event_id "
                          "AND m.rv = f.revision WHERE f.league = ? AND f.start >= ? AND f.start <= ? ORDER BY f.start DESC",
                          (league, league, lo, hi)):
        if r["status"] != "final" or r["start_source"] != "espn" or r["event_id"] in done:
            continue
        out.append((r["event_id"], r["start"]))
        if len(out) >= limit:
            break
    return out


def closing_of(rows, start):
    """The closing revision row of one offer identity (rows oldest first: rid, revision, line, late, known_at), or None.
    line_moves.of_rows decides whether the closing line is certain; the row returned is the last non-late revision known
    at or before the start (a late revision is never a closing)."""
    if line_moves.of_rows(rows, start) is None:
        return None
    st = line_moves._ts(start)
    pre = [r for r in rows if not r["late"] and r["line"] is not None and line_moves._ts(r["known_at"]) is not None
           and line_moves._ts(r["known_at"]) <= st]
    return pre[-1] if pre else None


def sides_available(d):
    """The sides a stored offer payload OFFERS ('sides' list): "over,under", "over", "under" or "" (none offered at that
    revision - e.g. both suspended at the lock). lc-4: recorded on the closing row; never used to pick a side."""
    on = {s.get("side") for s in (d.get("sides") or ()) if isinstance(s, dict) and s.get("offered")}
    return ",".join(s for s in ("over", "under") if s in on)


def two_sided(d):
    """True when the stored offer payload offers BOTH the Over and the Under (its 'sides' list)."""
    return sides_available(d) == "over,under"


def line_category(platform, variant, offered, known_at=None):
    """lc-6 (owner 2026-11-30): the line category of one standard pick'em line from ONE stored revision (or board quote):
    its platform, stored variant, the sides that revision offered ("over,under" / "over" / "under" / "" / None = not
    recorded); known_at is accepted for the callers' record shape and never changes the answer (no time-based
    inference). -> (category, reason): reason None for a verified category, else why its side availability cannot be
    established from this record (UNVERIFIED_REASONS). Never reads a flag: PrizePicks lists its sides itself
    (allowed_wager_types; no per-side suspension), so its offered sides ARE its listing whatever SPORTS_PP_ONESIDED
    says; Underdog marks a one-listed line one_sided (adapters.ud_offers); a 'balanced' Underdog record offering one
    side is a suspension OR a one-listed line stored before that rule - unverified. Never used to pick, grade or hide
    a side - it only decides which prior closings are like for like."""
    if offered is None:
        return UNVERIFIED, "sides_not_recorded"
    one = offered if offered in ("over", "under") else None
    if platform == "prizepicks" and variant in (None, "", "standard", "one_sided"):
        if offered == "over,under":
            return TWO_SIDED, None
        if one:
            return (ONE_OVER if one == "over" else ONE_UNDER), None
        return UNVERIFIED, "no_side_offered"
    if platform == "underdog" and variant == "one_sided":
        if one:
            return (ONE_OVER if one == "over" else ONE_UNDER), None
        return UNVERIFIED, ("inconsistent_sides" if offered == "over,under" else "one_sided_side_not_offered")
    if platform == "underdog" and variant == "balanced":
        if offered == "over,under":
            return TWO_SIDED, None
        return UNVERIFIED, ("single_side_listing_unknown" if one else "no_side_offered")
    return UNVERIFIED, "not_a_pickem_line"


def quote_category(platform, q, known_at):
    """The category of a CURRENT board quote (its stored variant + the sides it offers now)."""
    sides = q.get("sides")
    offered = sides_available({"sides": sides}) if isinstance(sides, (list, tuple)) else None
    return line_category(platform, q.get("variant"), offered, known_at)


def standard_threshold(src, d, v):
    """lc-4 (owner 2026-11-29 item 1): True when this stored pick'em offer is a verified STANDARD line - stored variant
    standard / balanced, or one_sided (the same standard threshold with only one side offered: the Underdog adapter sets it
    only on a balanced line, capabilities.variant_of only on a PrizePicks standard line) - and not promotional. Goblin /
    demon / alternate / ladder rungs / promotional lines stay excluded. Which sides were offered never decides it."""
    if d.get("promotional") or v not in CLOSING_VARIANTS:
        return False
    if v == "one_sided" and src == "underdog":
        lt = next((x[1] for x in d.get("extras") or () if isinstance(x, (list, tuple)) and len(x) == 2 and x[0] == "line_type"),
                  "balanced")
        return lt == "balanced"
    return True


def no_close_reason(rows, start):
    """Why line_moves.of_rows gave no closing: 'post_lock_only' when no non-late revision was known at or before the start
    (every line of this offer was recorded after the lock), else 'uncertain' (more revisions than read, the first revision
    missing, or a different line after the start)."""
    st = line_moves._ts(start)
    pre = [r for r in rows if not r["late"] and r["line"] is not None and line_moves._ts(r["known_at"]) is not None
           and st is not None and line_moves._ts(r["known_at"]) <= st]
    return "uncertain" if pre else "post_lock_only"


def _payload(scon, rid):
    pr = scon.execute("SELECT payload FROM records_all WHERE rid = ?", (rid,)).fetchone()
    try:
        return store._unpack(pr[0]) if pr else None
    except (ValueError, TypeError, OSError):
        return None


IDENTS_SQL = ("SELECT source, source_key FROM records_meta_all WHERE kind = 'offer' AND event_id = ? AND +platform IN "
              f"({','.join('?' * len(PICKEM))}) GROUP BY source, source_key")     # +platform: see _fill_event


def _fill_event(scon, lcon, league, eid, start, now, deadline):
    """-> (identities, closings of this event) when every identity of the event has been read, or {"stopped": True,
    "progress": n} when the deadline stopped it (lf-2: the n identities read this pass are kept in closings_seen, committed
    every SEEN_COMMIT, and the next pass resumes after them - an event is never read again from its first identity).
    An identity with a known player / stat and no closing gets one closings_miss row (alternate / variant_unknown /
    post_lock_only / uncertain) from the payloads this pass reads anyway - the closing comparison's reason codes. The
    closings written are exactly as before.
    lc-3 (the 0-row passes of 2026-11-29): with "platform IN (...)" SQLite (no ANALYZE stats) served the hot arm of this
    read from records_feed_seen (kind, platform) - every stored PrizePicks + Underdog revision of every league in the 72 h
    hot window, table row by row - so a listing longer than the slice is interrupted by the progress handler before one
    identity is read (measured locally; the prod stage summary was not written yet). Unary + keeps platform out of the
    index choice (the books-slow 2026-11-11 rule, store.iter_offers): the event index (records_event /
    archive_rows_event / arch_segs_event) serves it; the rows returned are the same."""
    idents = scon.execute(IDENTS_SQL, (eid, *PICKEM)).fetchall()
    seen = {(r[0], r[1]) for r in lcon.execute("SELECT source, source_key FROM closings_seen WHERE league = ? AND event_id = ?",
                                               (league, eid))}
    misses, marks, progress = [], [], 0

    def flush():
        if misses and (lcon.execute("SELECT MAX(id) FROM closings_miss").fetchone()[0] or 0) < MISS_MAX_ROWS:
            lcon.executemany("INSERT OR IGNORE INTO closings_miss (league, platform, offer_id, event_id, player_id, stat, "
                             "scope, variant, reason, filled_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                             [(league, src, key, eid, d["player_id"], d["stat"], d.get("scope") or "full_game", v, why, now)
                              for src, key, d, v, why in misses])
        if marks:
            lcon.executemany("INSERT OR IGNORE INTO closings_seen (league, event_id, source, source_key, at) VALUES (?,?,?,?,?)",
                             [(league, eid, src, key, now) for src, key in marks])
        lcon.commit()
        misses.clear()
        marks.clear()

    for src, key in idents:
        if (src, key) in seen:
            continue
        if time.time() > deadline:
            flush()
            return {"stopped": True, "progress": progress}
        try:
            _fill_identity(scon, lcon, league, eid, start, now, src, key, misses)
        except sqlite3.OperationalError as ex:          # the SQLite deadline interrupt inside this identity's reads
            if "interrupt" not in str(ex).lower():
                raise
            flush()
            return {"stopped": True, "progress": progress}
        marks.append((src, key))
        progress += 1
        if len(marks) >= SEEN_COMMIT:
            flush()
    flush()
    n = lcon.execute("SELECT COUNT(*) FROM closings WHERE league = ? AND event_id = ?", (league, eid)).fetchone()[0]
    return len(idents), n


def _fill_identity(scon, lcon, league, eid, start, now, src, key, misses):
    """Read one offer identity of the event: its closing row (written) or its reason for having none (appended to misses)."""
    rows = [dict(r) for r in scon.execute(
        "SELECT rid, revision, line, late, known_at, event_id FROM records_all WHERE kind = 'offer' AND source = ? AND "
        "source_key = ? ORDER BY revision LIMIT ?", (src, key, line_moves.REVS_MAX))]
    if not rows or next((r["event_id"] for r in reversed(rows) if r.get("event_id")), None) != eid:
        return                                          # the identity's newest revision belongs to another game
    c = closing_of(rows, start)
    if c is None:
        d = _payload(scon, rows[-1]["rid"])             # one read of the newest revision: why there is no closing
        if isinstance(d, dict) and d.get("player_id") and d.get("stat") and d.get("event_id") == eid:
            v = capabilities.variant_of(d)
            why = ("variant_unknown" if v is None and not d.get("promotional")
                   else "alternate" if not standard_threshold(src, d, v) else no_close_reason(rows, start))
            misses.append((src, key, d, v, why))
        return
    d = _payload(scon, c["rid"])
    if not isinstance(d, dict) or not d.get("player_id") or not d.get("stat"):
        return
    v = capabilities.variant_of(d)
    if not standard_threshold(src, d, v) or d.get("event_id") != eid:
        if d.get("event_id") == eid:                    # goblin / demon / alternate / promo: never a usual line
            misses.append((src, key, d, v, "variant_unknown" if v is None and not d.get("promotional") else "alternate"))
        return
    # lc-4 (owner item 1): a verified standard closing counts whichever sides it offered (the earlier Underdog two-sided
    # gate is gone); the sides offered at the closing revision are recorded, and only the line value is ever averaged
    sa = sides_available(d)
    if sa == "":                                        # none offered at the lock (both suspended): the sides of the latest
        st = line_moves._ts(start)                      # earlier pre-start, non-late revision at the same line (bounded:
        for r in reversed(rows):                        # the revisions already read, line_moves.REVS_MAX)
            t = line_moves._ts(r["known_at"])
            if r["rid"] == c["rid"] or r["late"] or r["line"] != c["line"] or t is None or st is None or t > st:
                continue
            e = _payload(scon, r["rid"])
            if isinstance(e, dict) and sides_available(e):
                sa = sides_available(e)
                break
    lcon.execute(
        "INSERT OR IGNORE INTO closings (league, platform, offer_id, player_id, stat, scope, variant, event_id, start, line, "
        "known_at, revision, filled_at, sides_available) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (league, src, key, d["player_id"], d["stat"], d.get("scope") or "full_game", d.get("variant"), eid, start,
         float(c["line"]), c["known_at"], int(c["revision"]), now, sa))


# ------------------------------------------------------------------------------------- 1c. side availability (lc-6)
SIDES_SHARE = 0.3                               # share of a fill pass the side-availability backfill may use (before reads)
SIDES_PAGE = 200                                # closings rows per backfill page (one indexed range read)
SIDES_ESTABLISH = ("single_side_listing_unknown", "no_side_offered", "one_sided_side_not_offered")


def _col(r, k):
    try:
        return r[k]
    except (KeyError, IndexError):
        return None


def _has(lcon, table):
    return lcon.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone() is not None


def row_category(r):
    """(category, reason) of a closings row from its own columns: variant, sides_available (recorded at fill time from
    the closing revision itself; NULL = recorded before lc-4) and known_at."""
    return line_category(_col(r, "platform"), _col(r, "variant"), _col(r, "sides_available"), _col(r, "known_at"))


def sides_evidence(lcon, ids):
    """{closing id: latest closings_sides row}; {} on a store made before lc-6 (read-only BoardPass never runs SCHEMA)."""
    out = {}
    ids = sorted({int(i) for i in ids if i is not None})
    if not ids or not _has(lcon, "closings_sides"):
        return out
    for i in range(0, len(ids), 400):
        part = ids[i:i + 400]
        for r in lcon.execute(f"SELECT * FROM closings_sides WHERE closing_id IN ({','.join('?' * len(part))}) ORDER BY id",
                              part):
            out[r["closing_id"]] = r
    return out


def closing_categories(lcon, rows, ev=None):
    """{closing id: (category, reason, source)} for closings rows. A row whose own columns give a verified category keeps
    it (source 'row': read from its closing revision at fill time); otherwise its latest closings_sides row decides
    (source 'evidence'); with neither it is unverified (source 'row', its reason). Fail closed: never assumed two-sided."""
    rows = list(rows)
    need = [_col(r, "id") for r in rows if row_category(r)[0] == UNVERIFIED]
    ev = sides_evidence(lcon, need) if ev is None else ev
    out = {}
    for r in rows:
        cat, why = row_category(r)
        if cat == UNVERIFIED and _col(r, "id") in ev:
            e = ev[_col(r, "id")]
            out[_col(r, "id")] = (e["category"], e["reason"], "evidence")
        else:
            out[_col(r, "id")] = (cat, why, "row")
    return out


def _evidence_of(scon, r):
    """Read one closing's side availability from the records store: its closing revision (the offer identity's revision
    metadata, one indexed read of at most line_moves.REVS_MAX rows, + that revision's payload), then - only when that
    revision is not conclusive - up to EVIDENCE_REVS earlier pre-start, non-late revisions of the same offer at the same
    line and stored variant, newest first. -> (category, reason, sides, evidence_rid, evidence_revision, evidence_field)."""
    revs = [dict(x) for x in scon.execute(
        "SELECT rid, revision, line, late, known_at FROM records_all WHERE kind = 'offer' AND source = ? AND source_key = ? "
        "ORDER BY revision LIMIT ?", (r["platform"], r["offer_id"], line_moves.REVS_MAX))]
    c = next((x for x in revs if x["revision"] == r["revision"]), None)
    if c is None:
        return UNVERIFIED, "revision_not_found", None, None, None, None
    d = _payload(scon, c["rid"])
    if not isinstance(d, dict):
        return UNVERIFIED, "payload_unreadable", None, c["rid"], c["revision"], None
    if not isinstance(d.get("sides"), (list, tuple)):
        return UNVERIFIED, "no_side_information", None, c["rid"], c["revision"], None
    off = sides_available(d)
    cat, why = line_category(r["platform"], d.get("variant"), off, c["known_at"])
    if cat != UNVERIFIED or why not in SIDES_ESTABLISH:
        return cat, why, off, c["rid"], c["revision"], "sides"
    st, reads = line_moves._ts(r["start"]), 0
    for e in reversed(revs):
        t = line_moves._ts(e["known_at"])
        if e["revision"] >= c["revision"] or e["late"] or e["line"] != c["line"] or t is None or st is None or t > st:
            continue
        if reads >= EVIDENCE_REVS:
            break
        reads += 1
        d2 = _payload(scon, e["rid"])
        if not isinstance(d2, dict) or d2.get("variant") != d.get("variant") or not isinstance(d2.get("sides"), (list, tuple)):
            continue
        c2, _ = line_category(r["platform"], d2.get("variant"), sides_available(d2), e["known_at"])
        if c2 != UNVERIFIED:
            return c2, None, sides_available(d2), e["rid"], e["revision"], "sides@earlier_revision_same_line"
    return cat, why, off, c["rid"], c["revision"], "sides"


def establish_sides(scon, lcon, league, rows, now, deadline=None, out=None):
    """lc-6: append the side availability of each closings row whose own columns leave it unverified and that has no
    VERIFIED closings_sides row yet (_evidence_of), insert-on-change per closing (a repeated identical result appends
    nothing). Rows are handled in the order given; an interrupt / the deadline stops between rows (the caller's cursor
    then stops at the last row handled). -> counts {"read", "verified", "unverified", "appended", "stopped", "last"}."""
    out = out if out is not None else {"read": 0, "verified": 0, "unverified": 0, "appended": 0, "stopped": False,
                                       "reasons": {}}
    out.setdefault("last", None)
    rows = list(rows)
    ev = sides_evidence(lcon, [_col(r, "id") for r in rows])
    for r in rows:
        if deadline is not None and time.time() > deadline:
            out["stopped"] = True
            break
        cat0, _ = row_category(r)
        prev = ev.get(r["id"])
        if cat0 != UNVERIFIED or (prev is not None and prev["category"] != UNVERIFIED):
            out["last"] = r
            continue
        try:
            cat, why, sides, erid, erev, field = _evidence_of(scon, r)
        except sqlite3.OperationalError as ex:           # the SQLite deadline interrupt: this row is read again next pass
            if "interrupt" not in str(ex).lower():
                raise
            out["stopped"] = True
            break
        out["read"] += 1
        out["verified" if cat != UNVERIFIED else "unverified"] += 1
        if why:
            out["reasons"][why] = out["reasons"].get(why, 0) + 1
        if prev is None or (prev["category"], prev["reason"], prev["evidence_rid"]) != (cat, why, erid):
            if (lcon.execute("SELECT MAX(id) FROM closings_sides").fetchone()[0] or 0) < MISS_MAX_ROWS:
                lcon.execute("INSERT INTO closings_sides (league, closing_id, platform, offer_id, event_id, revision, sides, "
                             "category, reason, evidence_rid, evidence_revision, evidence_field, at) VALUES "
                             "(?,?,?,?,?,?,?,?,?,?,?,?,?)", (league, r["id"], r["platform"], r["offer_id"], r["event_id"],
                                                             r["revision"], sides, cat, why, erid, erev, field, now))
                out["appended"] += 1
        out["last"] = r
    lcon.commit()
    return out


def sides_backfill(scon, lcon, league, now, deadline, page=SIDES_PAGE):
    """lc-6, bounded and resumable: the side availability of the closings written before lc-6 (newest game first, so the
    keys on the board recover first) through the persisted 'sides_back' cursor (known_at = start, rid = closing id,
    walking (start, id) downwards over ids at or below the 'sides_new' cursor's first id), then of the closings written
    later through 'sides_new' (ids upwards). A cursor moves only past rows handled; an unreadable / pruned revision gets
    an unverified evidence row with its reason. -> counts + cursors + done."""
    out = {"read": 0, "verified": 0, "unverified": 0, "appended": 0, "stopped": False, "reasons": {}, "pages": 0}
    new = _cursor(lcon, league, "sides_new")
    if new is None:
        hi = lcon.execute("SELECT MAX(id) FROM closings WHERE league = ?", (league,)).fetchone()[0] or 0
        _save_cursor(lcon, league, "sides_new", now, hi, False, 0, now)
        _save_cursor(lcon, league, "sides_back", "9999-12-31T23:59:59Z", (1 << 62), hi == 0, 0, now)
        lcon.commit()
        new = (now, hi, 0)
    hi0 = lcon.execute("SELECT rid FROM fill_cursor WHERE league = ? AND cursor = 'sides_new' ORDER BY id LIMIT 1",
                       (league,)).fetchone()[0]
    back = _cursor(lcon, league, "sides_back")
    while not back[2] and time.time() < deadline:
        rows = lcon.execute("SELECT * FROM closings WHERE league = ? AND id <= ? AND (start < ? OR (start = ? AND id < ?)) "
                            "ORDER BY start DESC, id DESC LIMIT ?", (league, hi0, back[0], back[0], back[1], page)).fetchall()
        out["pages"] += 1
        res = establish_sides(scon, lcon, league, rows, now, deadline, out)
        last = res.pop("last", None)
        done = not res["stopped"] and len(rows) < page
        if last is not None or done:
            back = (last["start"] if last is not None else back[0], last["id"] if last is not None else back[1], int(done))
            _save_cursor(lcon, league, "sides_back", back[0], back[1], done, len(rows), now)
            lcon.commit()
        if res["stopped"]:
            break
    out["back_done"] = bool(back[2])
    while back[2] and not out["stopped"] and time.time() < deadline:
        rows = lcon.execute("SELECT * FROM closings WHERE league = ? AND id > ? ORDER BY id LIMIT ?",
                            (league, new[1], page)).fetchall()
        if not rows:
            break
        out["pages"] += 1
        res = establish_sides(scon, lcon, league, rows, now, deadline, out)
        last = res.pop("last", None)
        if last is not None:
            new = (now, last["id"], 0)
            _save_cursor(lcon, league, "sides_new", now, last["id"], False, len(rows), now)
            lcon.commit()
        if res["stopped"] or len(rows) < page:
            break
    out["cursor"] = {"back": {"start": back[0], "id": back[1], "done": bool(back[2])}, "new_id": new[1]}
    return out


def sides_summary(lcon, league):
    """Admin: the closings of the league by line category (row columns + appended evidence) and the backfill cursors.
    Counted in SQL (GROUP BY platform / variant / sides_available, then - only for the groups whose own columns leave them
    unverified - GROUP BY their latest closings_sides row): no closings row is pulled into the web process."""
    if not _has(lcon, "closings"):
        return None
    have = _cols(lcon, "closings")
    col = {c: (c if c in have else "NULL") for c in ("platform", "variant", "sides_available")}
    by = defaultdict(lambda: defaultdict(int))
    reasons = defaultdict(lambda: defaultdict(int))
    src = defaultdict(int)
    ev = _has(lcon, "closings_sides")
    for plat, var, sa, n in lcon.execute(f"SELECT {col['platform']}, {col['variant']}, {col['sides_available']}, COUNT(*) "
                                         f"FROM closings WHERE league = ? GROUP BY 1, 2, 3", (league,)).fetchall():
        cat, why = line_category(plat, var, sa)
        if cat != UNVERIFIED or not ev:
            by[plat][cat] += n
            src["row"] += n
            if why:
                reasons[plat][why] += n
            continue
        for ecat, ewhy, m in lcon.execute(
                f"SELECT s.category, s.reason, COUNT(*) FROM closings c LEFT JOIN closings_sides s ON s.id = (SELECT MAX(x.id) "
                f"FROM closings_sides x WHERE x.closing_id = c.id) WHERE c.league = ? AND c.platform IS ? AND "
                f"{'c.variant' if 'variant' in have else 'NULL'} IS ? AND "
                f"{'c.sides_available' if 'sides_available' in have else 'NULL'} IS ? GROUP BY 1, 2",
                (league, plat, var, sa)).fetchall():
            c_, w_ = (ecat, ewhy) if ecat is not None else (cat, why)
            by[plat][c_] += m
            src["evidence" if ecat is not None else "row"] += m
            if w_:
                reasons[plat][w_] += m
    out = {"rule": "lc-6", "by_platform": {p: dict(v) for p, v in sorted(by.items(), key=lambda kv: str(kv[0]))},
           "unverified_reasons": {p: dict(v) for p, v in sorted(reasons.items(), key=lambda kv: str(kv[0]))},
           "source": dict(src)}
    if _has(lcon, "fill_cursor"):
        b, n = _cursor(lcon, league, "sides_back"), _cursor(lcon, league, "sides_new")
        out["backfill"] = {"back_done": bool(b and b[2]), "back_at_start": b[0] if b else None, "new_through_id": n[1] if n else None}
    return out


def _read_event(scon, lcon, league, eid, start, now, deadline, first, budget_s, out):
    """Read one discovered event's closings (resumable, lf-2) and mark it done. -> True when finished, False when the
    deadline stopped it (the stall rule: one attempt only when it was the pass's first event, used a real share of a real
    slice and read no identity)."""
    t_ev = time.time()
    try:
        res = _fill_event(scon, lcon, league, eid, start, now, deadline)
    except sqlite3.OperationalError as ex:
        if "interrupt" not in str(ex).lower():
            raise
        res = None                                      # stopped at the deadline: this event resumes next pass
    if res is None or isinstance(res, dict):
        out["stopped"] = True
        prog = (res or {}).get("progress") or 0
        out["idents_read"] += prog
        out["stopped_event"] = {"event_id": eid, "progress": prog}
        if first and prog == 0 and budget_s >= MIN_TRY_S and time.time() - t_ev >= TRY_SHARE * budget_s:
            lcon.execute("INSERT INTO closings_tries (league, event_id, at) VALUES (?,?,?)", (league, eid, now))
            tries = lcon.execute("SELECT COUNT(*) FROM closings_tries WHERE league = ? AND event_id = ?",
                                 (league, eid)).fetchone()[0]
            if tries >= MAX_TRIES:                      # bounded: skip it so the older events behind it get read
                lcon.execute("INSERT OR IGNORE INTO closings_done (league, event_id, start, offers, closings, done_at, "
                             "skipped) VALUES (?,?,?,?,?,?,1)", (league, eid, start, 0, 0, now))
                out["skipped"] += 1
        lcon.commit()
        return False
    try:                                                # el-1 line rows BEFORE the done mark: a void / did-not-play
        n_el = checked(scon, lcon, league, eid, now, "read", closings_start=start)["elig_rows"]   # line of a backfilled game is never
    except sqlite3.OperationalError as ex:              # left unchecked (the re-check window only covers recent games)
        if "interrupt" not in str(ex).lower():
            raise
        out["stopped"] = True                           # not done: next pass finds every identity seen and re-checks
        out["stopped_event"] = {"event_id": eid, "progress": res[0], "at": "eligibility"}
        return False
    out["elig_rows"] += n_el
    lcon.execute("INSERT OR IGNORE INTO closings_done (league, event_id, start, offers, closings, done_at) "
                 "VALUES (?,?,?,?,?,?)", (league, eid, start, res[0], res[1], now))
    lcon.commit()
    out["events"] += 1
    out["offers"] += res[0]
    out["closings"] += res[1]
    out["idents_read"] += res[0]
    return True


REREAD_SQL = ("SELECT m.id, m.platform, m.offer_id, m.event_id, COALESCE(d.start, (SELECT f.start FROM fill_events f WHERE "
              "f.league = m.league AND f.event_id = m.event_id ORDER BY f.revision DESC LIMIT 1)) AS start FROM closings_miss m "
              "LEFT JOIN closings_done d ON d.league = m.league AND d.event_id = m.event_id WHERE m.league = ? AND m.id > ? "
              "AND m.reason = 'alternate' AND m.variant IN ('balanced', 'one_sided', 'standard') ORDER BY m.id LIMIT ?")
# (a game read only partly at deploy has its refused identities in closings_seen, so its resumed read skips them: the
# re-read covers it too, at the start its read uses - closings_done's, else the latest discovered revision's)


def _reread_cursor(lcon, league):
    c = _cursor(lcon, league, "os_reread")
    return (c[1], bool(c[2])) if c else (0, False)


def reread_one_sided(scon, lcon, league, now, deadline, limit=None):
    """lc-4 (owner item 1), one-time and resumable: identities of games read BEFORE lc-4 that were refused as 'alternate'
    while their stored variant was a standard family (balanced / one_sided / standard - the Underdog two-sided gate and
    the one_sided refusal) are read again under the lc-4 rule, in closings_miss id order through the persisted 'os_reread'
    cursor. Goblin / demon / promotional identities are refused again by the same standard_threshold check (a repeated
    reason is INSERT OR IGNORE). Each touched game's el-1 line rows are re-checked. Nothing is changed: a recovered
    closing is a new closings row; the earlier closings_miss row stays. -> {"read", "recovered", "done"}."""
    limit = REREAD_PER_PASS if limit is None else limit
    rid, done = _reread_cursor(lcon, league)
    out = {"read": 0, "recovered": 0, "done": done}
    if done:
        return out
    rows = lcon.execute(REREAD_SQL, (league, rid, int(limit))).fetchall()
    if not rows:
        _save_cursor(lcon, league, "os_reread", now, rid, True, 0, now)
        lcon.commit()
        return dict(out, done=True)
    touched, misses, last = {}, [], rid
    n0 = lcon.execute("SELECT COUNT(*) FROM closings WHERE league = ?", (league,)).fetchone()[0]
    try:
        for r in rows:
            if time.time() > deadline:
                break
            if r["start"]:                              # no known start (never discovered): nothing to read it against
                _fill_identity(scon, lcon, league, r["event_id"], r["start"], now, r["platform"], r["offer_id"], misses)
            touched[r["event_id"]] = r["start"]
            last = r["id"]
            out["read"] += 1
    except sqlite3.OperationalError as ex:
        if "interrupt" not in str(ex).lower():
            raise
    if misses and (lcon.execute("SELECT MAX(id) FROM closings_miss").fetchone()[0] or 0) < MISS_MAX_ROWS:
        lcon.executemany("INSERT OR IGNORE INTO closings_miss (league, platform, offer_id, event_id, player_id, stat, scope, "
                         "variant, reason, filled_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                         [(league, src, key, d["event_id"], d["player_id"], d["stat"], d.get("scope") or "full_game", v, why,
                           now) for src, key, d, v, why in misses])
    out["recovered"] = lcon.execute("SELECT COUNT(*) FROM closings WHERE league = ?", (league,)).fetchone()[0] - n0
    for eid, st in touched.items():                     # el-1 line rows for the recovered closings (void / did-not-play)
        if time.time() > deadline:
            last = min(last, min(r["id"] for r in rows if r["event_id"] == eid) - 1)
            break
        try:
            check_event(scon, lcon, league, eid, now, closings_start=st)
        except sqlite3.OperationalError as ex:
            if "interrupt" not in str(ex).lower():
                raise
            last = min(last, min(r["id"] for r in rows if r["event_id"] == eid) - 1)
            break
    out["done"] = len(rows) < limit and last == rows[-1]["id"]
    if last != rid or out["done"]:
        _save_cursor(lcon, league, "os_reread", now, last, out["done"], out["read"], now)
    lcon.commit()
    return out


def fill(league, now=None, budget_s=PASS_BUDGET_S, max_events=EVENTS_PER_PASS, scon=None, lcon=None):
    """One bounded, resumable pass for one league. -> summary dict. lc-3 (prod 2026-11-29: two passes spent the whole slice
    and wrote 0 closings): EVERYTHING is inside the budget, in this order -
      1. the closing comparison of events read by earlier passes (first CMP_SHARE of the budget);
      2. el-1 eligibility of read events without an el-1 row / inside the re-check window (until ELIG_SHARE);
      3. head discovery: bounded pages of NEW canonical event revisions from the persisted head cursor (until HEAD_SHARE);
      4. the newest discovered final, unread games first (resumable per identity, lf-2), and - once none is pending - one
         backfill discovery page at a time from the persisted back cursor (LOOKBACK_D days), then the games it found;
      5. the comparison of this pass's newly read events, in the time left.
    No full event listing: discovery reads at most DISC_PAGE revisions per page, so a pass always reaches step 4."""
    if not enabled():
        return {"league": league, "on": False}
    from .contracts import now_utc
    now = now or now_utc()
    t0 = time.time()
    deadline = t0 + budget_s
    own_s, own_l = scon is None, lcon is None
    scon = scon or store.connect(read_only=True)
    lcon = lcon or connect()
    out = {"league": league, "on": True, "events": 0, "offers": 0, "closings": 0, "stopped": False, "skipped": 0,
           "idents_read": 0, "elig_rows": 0, "discovery": {"head_rows": 0, "back_rows": 0, "events_found": 0, "pages": 0}}
    try:                                                # reserved slice first: events read by earlier passes are compared
        out["compared"] = compare_done(lcon, league, now, t0 + CMP_SHARE * budget_s, scon=scon)   # even when reads use the rest
    except Exception as ex:                             # noqa: BLE001 - own store only; never breaks the closings pass
        out["compared"], out["compare_error"] = 0, f"{type(ex).__name__}: {str(ex)[:120]}"
    out["compare_s"] = round(time.time() - t0, 2)
    # a hard stop inside any one statement too (an archived offer's revisions decode files): SQLite interrupts it at the deadline
    scon.set_progress_handler(lambda: 1 if time.time() > deadline else 0, PROGRESS_OPS)
    disc = out["discovery"]
    try:
        t_e = time.time()
        try:
            out["eligibility"] = check_eligibility(scon, lcon, league, now, min(deadline, t0 + ELIG_SHARE * budget_s))
        except sqlite3.OperationalError as ex:
            if "interrupt" not in str(ex).lower():
                raise
        out["elig_s"] = round(time.time() - t_e, 2)
        t_l = time.time()
        head_end = min(deadline, t0 + HEAD_SHARE * budget_s)
        h0 = _cursor(lcon, league, "head")
        at = None                                       # first page: HEAD_OVERLAP_H before the cursor (idempotent re-read)
        if h0 is not None:
            at = (max(_iso(_dt(now) - timedelta(days=LOOKBACK_D)), _iso(_dt(h0[0]) - timedelta(hours=HEAD_OVERLAP_H))), 0)
        while time.time() < head_end:
            d = discover(scon, lcon, league, now, head_end, "head", start_at=at)
            disc["pages"] += 1
            disc["head_rows"] += d["rows"]
            disc["events_found"] += d["events"]
            if d["done"]:
                break
            at = d.get("at")
        if time.time() < head_end:                      # lc-4: the revisit queue (replaces refresh_open's 4-day cutoff)
            seed_revisit(lcon, league, now)
            rv = process_revisit(scon, lcon, league, now, head_end)
            out["revisit"] = rv
            disc["events_found"] += rv["found"]
        out["listing_s"] = round(time.time() - t_l, 2)
        if time.time() < deadline:                      # lc-4: one-time re-read of one-sided standard identities
            out["reread"] = reread_one_sided(scon, lcon, league, now, min(deadline, time.time() + REREAD_SHARE * budget_s))
        if time.time() < deadline:                      # lc-6: side availability of closings from their own revisions
            out["sides"] = sides_backfill(scon, lcon, league, now, min(deadline, time.time() + SIDES_SHARE * budget_s))
        done = {r[0] for r in lcon.execute("SELECT event_id FROM closings_done WHERE league = ?", (league,))}
        first, n_ev = True, 0
        while time.time() < deadline and n_ev < max_events:
            todo = pending_events(lcon, league, now, done, limit=1)
            if not todo:
                b = _cursor(lcon, league, "back")
                if b is not None and b[2] and b[0] <= _iso(_dt(now) - timedelta(days=LOOKBACK_D)):
                    disc["back_done"] = True
                    break
                d = discover(scon, lcon, league, now, deadline, "back")
                disc["pages"] += 1
                disc["back_rows"] += d["rows"]
                disc["events_found"] += d["events"]
                continue
            eid, start = todo[0]
            if not _read_event(scon, lcon, league, eid, start, now, deadline, first, budget_s, out):
                break
            done.add(eid)
            first = False
            n_ev += 1
        out["pending"] = len(pending_events(lcon, league, now, done, limit=10 ** 6))
        if time.time() >= deadline and (out["pending"] or not disc.get("back_done")):
            out["stopped"] = True                       # the budget ended with work left: the next pass resumes it
    except sqlite3.OperationalError as ex:              # a discovery page itself ran past the deadline
        if "interrupt" not in str(ex).lower():
            raise
        out["stopped"] = True
    finally:
        scon.set_progress_handler(None, 0)
        try:
            lcon.commit()
        except sqlite3.Error:
            pass
        try:                                            # then this pass's newly read events, in the time left
            out["compared"] += compare_done(lcon, league, now, deadline, scon=scon)
        except Exception as ex:                         # noqa: BLE001
            out["compare_error"] = f"{type(ex).__name__}: {str(ex)[:120]}"
        if own_s:
            scon.close()
        if own_l:
            lcon.close()
    out["seconds"] = round(time.time() - t0, 2)
    return out


# --------------------------------------------------------------------------------------------- 1b. eligibility (lc-3)
ELIG_RULE = "el-1"
ELIG_EVENT_REASONS = ("no_event_record", "no_real_start", "status_postponed", "status_cancelled", "status_suspended",
                      "status_not_final", "start_not_before_now", "start_changed", "not_checked")
ELIG_LINE_REASONS = ("void_settlement", "player_did_not_play")
ELIG_EVENTS_PER_PASS = 60                       # events checked per fill pass (bounded: 3 indexed reads each)
ELIG_MAX_ROWS = 2_000_000
ELIG_DEFINITION = (
    "el-1: a prior game's closing counts toward the usual line only when (1) the game's canonical ESPN event record, as of "
    "the check, has status final, an ESPN start, and that start is before now and equal to the start the closing was "
    "read against (a rescheduled game counts at its new start once final); postponed, cancelled, suspended, scheduled, "
    "in-progress or unknown games never count; and (2) the line was not void under the settlement rules: the current "
    "settlement revision of every settled side of that offer is not void, and the player's final box-score participation "
    "for that game is not did-not-play without a played entry (sports/settlement.py voids exactly that). A line with no "
    "settlement and no box-score row still counts (the game was played and the line closed). Closings rows are never "
    "changed: eligibility is appended to closings_elig and read at usual() input time; a closing with no el-1 event row "
    "is not counted (not_checked).")


def event_eligibility(e, now):
    """(eligible 0/1, reason or None) of a canonical event record for the usual line (el-1, ELIG_DEFINITION)."""
    if e is None:
        return 0, "no_event_record"
    if getattr(e, "start_source", None) != "espn" or not getattr(e, "start_utc", None):
        return 0, "no_real_start"
    st = getattr(e, "status", None)
    if st in ("postponed", "cancelled", "suspended"):
        return 0, f"status_{st}"
    if st != "final":
        return 0, "status_not_final"
    if e.start_utc >= now:
        return 0, "start_not_before_now"
    return 1, None


def line_eligibility(settlements, participation):
    """(eligible, reason) of one closing line from the CURRENT settlement revision of each side of its offer (statuses) and
    the player's final box-score participation set in that game. Void under the settlement rules = not counted."""
    if settlements and all(s == "void" for s in settlements):
        return 0, "void_settlement"
    if participation and "did_not_play" in participation and "played" not in participation:
        return 0, "player_did_not_play"
    return 1, None


def _event_now(scon, eid):
    """(event, revision, known_at) of the canonical event record's newest non-late revision (one indexed read), or None."""
    row = scon.execute(f"SELECT payload, revision, known_at FROM records WHERE kind = 'event' AND source = 'espn' AND "
                       f"source_key = ? AND {store.CURRENT_SQL} ORDER BY revision DESC LIMIT 1", (eid,)).fetchone()
    if row is None:
        return None
    try:
        from .contracts import from_dict
        return from_dict(store._unpack(row[0])), int(row[1]), row[2]
    except Exception:                                   # noqa: BLE001 - an unreadable record is "no event record"
        return None


def _event_settlement_rows(scon, eid):
    """{(platform, offer_id): {side: settlement dict + "_known_at" / "_revision"}} - the CURRENT (highest) settlement
    revision per side of each offer of one event (settlements are never archived; one indexed read)."""
    best = {}
    for r in scon.execute("SELECT source, source_key, revision, known_at, payload FROM records WHERE kind = 'settlement' AND late=0 AND "
                          "event_id = ?", (eid,)):
        k = (r["source"], r["source_key"])
        if k not in best or r["revision"] > best[k][0]:
            best[k] = (r["revision"], r["payload"], r["known_at"])
    out = defaultdict(dict)
    for (src, skey), (rev, pay, known) in best.items():
        try:
            d = store._unpack(pay)
        except (ValueError, TypeError, OSError):
            continue
        if isinstance(d, dict) and d.get("offer_id"):
            out[(src, d["offer_id"])][d.get("side") or str(skey).rsplit("|", 1)[-1]] = dict(d, _known_at=known, _revision=rev)
    return out


def _event_settlements(scon, eid, rows=None):
    """{(platform, offer_id): [current settlement status per side]} of one event (settlements are never archived)."""
    rows = _event_settlement_rows(scon, eid) if rows is None else rows
    return defaultdict(list, {k: [d.get("status") for d in v.values()] for k, v in rows.items()})


def _reads(scon, eid, reads):
    """(settlement rows, participation) of one game, read once per check when `reads` (a dict) is given."""
    if reads is None:
        return _event_settlement_rows(scon, eid), _event_participation(scon, eid)
    if "sett" not in reads:
        reads["sett"], reads["part"] = _event_settlement_rows(scon, eid), _event_participation(scon, eid)
    return reads["sett"], reads["part"]


def _event_participation(scon, eid):
    """{player_id: {participation}} from the event's final stat observations (latest revision per identity)."""
    best = {}
    for r in scon.execute(f"SELECT source, source_key, revision, payload FROM records WHERE kind = 'stat' AND event_id = ? "
                          f"AND {store.CURRENT_SQL}", (eid,)):
        k = (r["source"], r["source_key"])
        if k not in best or r["revision"] > best[k][0]:
            best[k] = (r["revision"], r["payload"])
    out = defaultdict(set)
    for _, pay in best.values():
        try:
            d = store._unpack(pay)
        except (ValueError, TypeError, OSError):
            continue
        if isinstance(d, dict) and d.get("final") and d.get("participant_type") == "player" and d.get("participant_id"):
            out[d["participant_id"]].add(d.get("participation"))
    return out


def _latest_elig(lcon, league, eids=None):
    """{(event_id, platform, offer_id): row} - the latest el-1 row per key (offer_id '' = the event)."""
    out = {}
    q = "SELECT * FROM closings_elig WHERE rule = ? AND league = ?"
    a = [ELIG_RULE, league]
    if eids is not None:
        eids = sorted(set(eids))
        for i in range(0, len(eids), 400):
            part = eids[i:i + 400]
            for r in lcon.execute(q + f" AND event_id IN ({','.join('?' * len(part))}) ORDER BY id", a + part):
                out[(r["event_id"], r["platform"], r["offer_id"])] = r
        return out
    for r in lcon.execute(q + " ORDER BY id LIMIT ?", a + [ELIG_MAX_ROWS]):
        out[(r["event_id"], r["platform"], r["offer_id"])] = r
    return out


def _event_row(lcon, league, eid, e, now, last, extra_starts=()):
    """The ONE el-1 event-row rule (discovery and check_event both use it): eligibility of the event record `e` (None = no
    record), 'start_changed' when the event's closings were read against another start than the record's, and the row
    to append when it differs from the latest row in (eligible, reason, real start) - else None. -> (row or None, ok)."""
    ok, why = event_eligibility(e, now)
    real = getattr(e, "start_utc", None) if e is not None else None
    starts = {r[0] for r in lcon.execute("SELECT DISTINCT start FROM closings WHERE league = ? AND event_id = ?", (league, eid))}
    starts |= {x for x in extra_starts if x}
    if ok and starts and any(x != real for x in starts):
        ok, why = 0, "start_changed"                    # the closings were read against another start: never counted
    r = last.get((eid, "", ""))
    if r is not None and (r["eligible"], r["reason"], r["real_start"]) == (ok, why, real):
        return None, ok
    ev_ = {"rescheduled": 1} if e is not None and getattr(e, "reschedules", ()) else None
    return (ELIG_RULE, league, eid, "", "", ok, why, getattr(e, "status", None) if e is not None else None, real,
            json.dumps(ev_, sort_keys=True) if ev_ else None, now), ok


def _append_elig(lcon, rows, now=None, counts=None):
    """Append el-1 rows; lc-4: the frozen comparison units of those games then get a cmp_excl row where the el-1 change
    alters their exclusion (re_exclude), so a later cancellation / void / did-not-play is recorded, never edited in.
    counts (lc-5): a dict that gets the cmp_excl rows appended under "cmp_excl"."""
    if rows and (lcon.execute("SELECT MAX(id) FROM closings_elig").fetchone()[0] or 0) < ELIG_MAX_ROWS:
        lcon.executemany("INSERT INTO closings_elig (rule, league, event_id, platform, offer_id, eligible, reason, "
                         "event_status, real_start, evidence, checked_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
        by = defaultdict(set)
        for r in rows:
            by[r[1]].add(r[2])
        for lg, eids in by.items():
            n = re_exclude(lcon, lg, eids, now or rows[0][-1])
            if counts is not None:
                counts["cmp_excl"] = counts.get("cmp_excl", 0) + n
        return len(rows)
    return 0


def check_event(scon, lcon, league, eid, now, closings_start=None, counts=None, reads=None):
    """Append the el-1 rows of one event that differ from its latest rows: the event row (_event_row), then (an eligible
    event with closings) one row per closing line whose eligibility differs from its latest row (no row = eligible, so
    only void lines and lines turning back are written). Closings rows are never touched. -> rows appended.
    counts (lc-5): a dict that gets the cmp_excl rows the change appended ("cmp_excl"). reads (lc-5): a dict that keeps
    this game's settlement / box-score reads for record_results right after (one read of each per check)."""
    got = _event_now(scon, eid)
    e = got[0] if got else None
    cl = [dict(r) for r in lcon.execute("SELECT platform, offer_id, player_id, start FROM closings WHERE league = ? AND "
                                        "event_id = ?", (league, eid))]
    # lc-4 (item 3): the logged lines of the game too (side rows with their quote's offer id), so the closing comparison
    # excludes a did-not-play / void line even when that offer has no closing; usual() only looks up closings' rows
    have = {(c["platform"], c["offer_id"]) for c in cl}
    for r in lcon.execute("SELECT DISTINCT platform, offer_id, player_id FROM side WHERE sport = ? AND event = ? AND "
                          "offer_id IS NOT NULL LIMIT ?", (league, eid, CMP_ROWS_MAX)):
        if (r["platform"], r["offer_id"]) not in have:
            have.add((r["platform"], r["offer_id"]))
            cl.append({"platform": r["platform"], "offer_id": r["offer_id"], "player_id": r["player_id"], "start": None})
    last = _latest_elig(lcon, league, [eid])
    rows = []
    real = getattr(e, "start_utc", None) if e is not None else None
    status = getattr(e, "status", None) if e is not None else None
    ev_row, ok = _event_row(lcon, league, eid, e, now, last, (closings_start,))
    if ev_row:
        rows.append(ev_row)

    def want(platform, offer_id, ok_, why_, evidence=None):
        r = last.get((eid, platform, offer_id))
        if r is None and ok_:
            return                                      # a line without a row is eligible: only exceptions are written
        if r is not None and (r["eligible"], r["reason"]) == (ok_, why_):
            return
        rows.append((ELIG_RULE, league, eid, platform, offer_id, ok_, why_, status, real,
                     json.dumps(evidence, sort_keys=True) if evidence else None, now))
    if ok and cl:
        sr, part = _reads(scon, eid, reads)
        sett = _event_settlements(scon, eid, sr)
        for c in cl:
            s = sett.get((c["platform"], c["offer_id"])) or []
            p = part.get(c["player_id"]) or set()
            lok, lwhy = line_eligibility(s, p)
            want(c["platform"], c["offer_id"], lok, lwhy,
                 {"settlements": sorted(x for x in s if x), "participation": sorted(x for x in p if x)} if not lok else None)
    n = _append_elig(lcon, rows, counts=counts)
    lcon.commit()
    return n


def check_eligibility(scon, lcon, league, now, deadline=None, max_events=ELIG_EVENTS_PER_PASS):
    """Worker step (inside fill): el-1 rows for the read events (closings_done) that have no el-1 event row yet, then the
    lc-5 reconciliation (reconcile: late settlement / box-score corrections at ANY age, through a persisted cursor over
    the revisions stored since the last check - it replaces the earlier 4-day re-check window), at most max_events games
    per pass in all, stopping at the deadline. -> {"checked": n, "rows": appended, "reconcile": reconcile counts}."""
    have = {r[0] for r in lcon.execute("SELECT DISTINCT event_id FROM closings_elig WHERE rule = ? AND league = ? AND "
                                       "offer_id = ''", (ELIG_RULE, league))}
    done = lcon.execute("SELECT event_id, start FROM closings_done WHERE league = ? AND skipped = 0 ORDER BY start DESC",
                        (league,)).fetchall()
    todo = [(e, s) for e, s in done if e not in have]
    n = rows = 0
    for eid, st in todo[:max_events]:
        if deadline is not None and time.time() > deadline:
            break
        rows += checked(scon, lcon, league, eid, now, "no_event_row")["elig_rows"]
        n += 1
    # lc-5: compared games whose units have no recorded result yet (compared before lc-5, or interrupted) - once each
    nres = 0
    if max_events - n > 0 and (deadline is None or time.time() < deadline):
        for (eid,) in lcon.execute(
                "SELECT c.event FROM closing_cmp c WHERE c.rule = ? AND c.sport = ? AND NOT EXISTS (SELECT 1 FROM cmp_result r "
                "WHERE r.rule = c.rule AND r.sport = c.sport AND r.event = c.event) GROUP BY c.event ORDER BY MAX(c.start) DESC "
                "LIMIT ?", (CMP_RULE, league, max(0, (max_events - n) // 2))).fetchall():
            if deadline is not None and time.time() > deadline:
                break
            checked(scon, lcon, league, eid, now, "results_backlog")
            nres += 1
    rec = reconcile(scon, lcon, league, now, deadline, max_events=max(0, max_events - n - nres))
    return {"checked": n, "rows": rows, "results_backlog": nres, "reconcile": rec}


# ------------------------------------------------------------------------------- lc-5: late-correction reconciliation
# Owner 2026-11-30: "pick up settlement corrections older than four days through a bounded reconciliation process; append
# corrections without overwriting history". Every settlement revision (sports/settlement.record: a changed result is a new
# revision, known_at = the settle run's time) and every box-score stat revision (adapters.espn_box, known_at = the fetch
# time) is stored with known_at at about its storage time, in the hot store (neither kind is ever archived), and indexed
# by records_league (kind, league, known_at) - settlements carry no league (NULL). Per league, two persisted cursors
# (fill_cursor 'recon_settlement' / 'recon_stat', append-only) walk those revisions forward in (known_at, rid) order, in
# RECON_PAGE pages, at most RECON_PAGES per kind per pass, up to RECON_LAG_M minutes before the pass (a revision stored a
# little after its known time is still read). A revision of a game this league has READ (closings_done, not skipped)
# that the game's last check could not have seen (rid > elig_recon.seen_rid) re-checks that game only: el-1 event + line
# rows (check_event: insert-on-change; a change appends cmp_excl rows for its frozen comparison units) and the units'
# actual results (record_results: insert-on-change cmp_result rows). Nothing is ever updated. At most max_events games
# are re-checked per pass; a cursor never moves past a revision whose game was not re-checked, so the next pass resumes
# there. A new store's cursors start RECON_START_D days back (corrections stored before this release are read once).
RECON_KINDS = ("settlement", "stat")            # settlements first: void / did-not-play corrections
RECON_PAGE = 2000                               # revisions read per page (one indexed range read: rid, known_at, event_id)
RECON_PAGES = 25                                # pages per kind per pass (<= 50,000 revisions per kind per pass; a local
                                                # 400k-row store read 10,000 in 25 ms - the game cap / deadline bound the rest)
RECON_LAG_M = 10.0                              # revisions known in the last minutes before the pass wait for the next one
RECON_START_D = LOOKBACK_D


def _recon_rows(scon, kind, league, k, rid, upto, page):
    lg = "league IS NULL" if kind == "settlement" else "league = ?"
    args = (kind,) + (() if kind == "settlement" else (league,)) + (k, upto, k, rid, page)
    return scon.execute(f"SELECT rid, known_at, event_id FROM records WHERE kind = ? AND {lg} AND known_at >= ? AND "
                        f"known_at <= ? AND (known_at > ? OR rid > ?) ORDER BY known_at, rid LIMIT ?", args).fetchall()


def _seen_rid(lcon, league, eids):
    out = {}
    eids = sorted(set(eids))
    for i in range(0, len(eids), 400):
        part = eids[i:i + 400]
        for r in lcon.execute(f"SELECT event_id, MAX(seen_rid) FROM elig_recon WHERE league = ? AND event_id IN "
                              f"({','.join('?' * len(part))}) GROUP BY event_id", (league, *part)):
            out[r[0]] = r[1] or 0
    return out


def _read_events(lcon, league, eids):
    out = {}
    eids = sorted({e for e in eids if e})
    for i in range(0, len(eids), 400):
        part = eids[i:i + 400]
        for r in lcon.execute(f"SELECT event_id, start FROM closings_done WHERE league = ? AND skipped = 0 AND event_id IN "
                              f"({','.join('?' * len(part))})", (league, *part)):
            out[r[0]] = r[1]
    return out


def checked(scon, lcon, league, eid, now, trigger, closings_start=None, trigger_rid=None, trigger_known_at=None):
    """lc-5: one el-1 check of a game (check_event) + its comparison units' results (record_results), logged in elig_recon
    with the newest store rid the check could see (read BEFORE the check's own reads, so every revision at or below it was
    visible to them). -> {"elig_rows", "cmp_rows", "result_rows", "result_changed", "seen_rid"}."""
    seen = _max_rid(scon)
    c = {}
    rd = {}
    n_el = check_event(scon, lcon, league, eid, now, closings_start=closings_start, counts=c, reads=rd)
    res = record_results(scon, lcon, league, eid, now, reads=rd)
    return _log_check(lcon, league, eid, trigger, seen, n_el, c, res, now, trigger_rid, trigger_known_at)


def _max_rid(scon):
    return scon.execute("SELECT MAX(rid) FROM records").fetchone()[0] or 0


def _log_check(lcon, league, eid, trigger, seen, n_el, c, res, now, trigger_rid=None, trigger_known_at=None):
    row = {"elig_rows": n_el, "cmp_rows": c.get("cmp_excl", 0), "result_rows": res["rows"], "result_changed": res["changed"],
           "seen_rid": seen}
    if (lcon.execute("SELECT MAX(id) FROM elig_recon").fetchone()[0] or 0) < MISS_MAX_ROWS:
        lcon.execute("INSERT INTO elig_recon (league, event_id, trigger, trigger_rid, trigger_known_at, seen_rid, elig_rows, "
                     "cmp_rows, result_rows, result_changed, at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (league, eid, trigger, trigger_rid, trigger_known_at, seen, n_el, row["cmp_rows"], res["rows"],
                      res["changed"], now))
    lcon.commit()
    return row


def reconcile(scon, lcon, league, now, deadline=None, max_events=ELIG_EVENTS_PER_PASS, page=None, pages=None):
    """lc-5: one bounded, resumable reconciliation pass (see above). -> counts: revisions read per kind, games touched (read
    games with a revision their last check could not see), games re-checked, corrections found (re-checks that appended
    an el-1 row, a cmp_excl row or a changed result), rows appended by table, the cursors and whether each kind is caught
    up. Appended to recon_pass when the pass read or checked anything."""
    page, pages = page or RECON_PAGE, pages or RECON_PAGES
    upto = _iso(_dt(now) - timedelta(minutes=RECON_LAG_M))
    out = {"read": {}, "touched": 0, "checked": 0, "corrections": 0,
           "appended": {"closings_elig": 0, "cmp_excl": 0, "cmp_result": 0}, "results_changed": 0, "caught_up": {},
           "cursor": {}, "stopped": None}
    budget, touched = max(0, int(max_events)), set()
    for kind in RECON_KINDS:
        name = f"recon_{kind}"
        cur = _cursor(lcon, league, name)
        if cur is None:
            cur = (_iso(_dt(now) - timedelta(days=RECON_START_D)), 0, 0)
            _save_cursor(lcon, league, name, cur[0], 0, False, 0, now)
            lcon.commit()
        k, rid = cur[0], cur[1]
        out["read"][kind] = 0
        out["caught_up"][kind] = False
        stop = None
        for _ in range(pages):
            if deadline is not None and time.time() > deadline:
                stop = "deadline"
                break
            rows = _recon_rows(scon, kind, league, k, rid, upto, page)
            out["read"][kind] += len(rows)
            ours = _read_events(lcon, league, [r["event_id"] for r in rows])
            seen = _seen_rid(lcon, league, ours)
            last = (k, rid)
            for r in rows:
                e = r["event_id"]
                if e in ours and r["rid"] > seen.get(e, 0):
                    touched.add(e)
                    if budget <= 0:
                        stop = "max_events"
                        break
                    if deadline is not None and time.time() > deadline:
                        stop = "deadline"
                        break
                    got = checked(scon, lcon, league, e, now, kind, trigger_rid=r["rid"], trigger_known_at=r["known_at"])
                    seen[e] = got["seen_rid"]
                    budget -= 1
                    out["checked"] += 1
                    out["appended"]["closings_elig"] += got["elig_rows"]
                    out["appended"]["cmp_excl"] += got["cmp_rows"]
                    out["appended"]["cmp_result"] += got["result_rows"]
                    out["results_changed"] += got["result_changed"]
                    if got["elig_rows"] or got["cmp_rows"] or got["result_changed"]:
                        out["corrections"] += 1
                last = (r["known_at"], r["rid"])
            caught = stop is None and len(rows) < page
            if last != (k, rid) or caught != bool(cur[2]):
                _save_cursor(lcon, league, name, last[0], last[1], caught, len(rows), now)
                lcon.commit()
                cur = (last[0], last[1], int(caught))
            k, rid = last
            if stop or len(rows) < page:
                out["caught_up"][kind] = caught
                break
        out["cursor"][kind] = {"known_at": k, "rid": rid}
        if stop:
            out["stopped"] = stop
            if stop == "deadline":
                break
    out["touched"] = len(touched)
    if (any(out["read"].values()) or out["checked"]) and \
            (lcon.execute("SELECT MAX(id) FROM recon_pass").fetchone()[0] or 0) < MISS_MAX_ROWS:
        lcon.execute("INSERT INTO recon_pass (league, at, counts) VALUES (?,?,?)", (league, now, json.dumps(out, sort_keys=True)))
        lcon.commit()
    return out


RESULT_FIELDS = ("settlement_id", "settlement_revision", "settlement_status", "settlement_line", "settlement_known_at",
                 "source_value", "outcome_at_grade", "status_at_grade", "participation", "reason", "settlement_check")
# lc-6 (owner 2026-11-30, duplicate corrections): a unit gets a new result row only when its CONTENT changes - a new
# settlement revision with the same status / value / line (a rule_version bump, the same correction stored twice) is the
# same result, so it is appended once; the revision ids are provenance, not content
RESULT_CONTENT = tuple(f for f in RESULT_FIELDS if f not in ("settlement_id", "settlement_revision", "settlement_known_at"))
SETTLEMENT_CHECKS = ("compatible", "compatible_other_line", "player_mismatch", "stat_mismatch", "event_mismatch",
                     "not_settled", "no_settlement")


def settlement_check(s, unit):
    """lc-6 settlement compatibility of one comparison unit: its settlement must be the unit's own offer identity (looked
    up by platform + offer id) for the same player, stat and event, in a decided status (win / loss / push / void - void
    and did-not-play handled as before by el-1). 'compatible_other_line': settled at a line other than the unit's closing
    line (the outcome at grade is read from the box value at the unit's own line). Recorded, never a grade."""
    if s is None:
        return "no_settlement"
    unit = unit or {}
    if unit.get("player_id") and s.get("player_id") and s["player_id"] != unit["player_id"]:
        return "player_mismatch"
    if unit.get("stat") and s.get("stat") and s["stat"] != unit["stat"]:
        return "stat_mismatch"
    if unit.get("event") and s.get("event_id") and s["event_id"] != unit["event"]:
        return "event_mismatch"
    if s.get("status") not in ("win", "loss", "push", "void"):
        return "not_settled"
    c, ln = unit.get("closing"), s.get("line")
    if _num(c) and _num(ln) and abs(float(c) - float(ln)) > 1e-9:
        return "compatible_other_line"
    return "compatible"


def unit_result(sides, side, line, participation, unit=None):
    """lc-5 (owner item 3): the actual result of one comparison unit from its offer's current settlement revisions
    ({side: settlement dict}): the original side's settlement (another side's when it has none - the box value is the
    same), its box value (source_value), the outcome at the unit's OWN line at grade (over / under / push) and the status
    of the original side at that line (settlement.at_line's rule: void / unresolved stay as settled). No settlement =
    reason 'no_settlement'. A description for the admin check only: never a record, a grade or a stake."""
    sides = sides or {}
    s = sides.get(side) or next((sides[k] for k in sorted(sides)), None)
    out = dict.fromkeys(RESULT_FIELDS)
    out["participation"] = ",".join(sorted(x for x in participation or () if x)) or None
    out["settlement_check"] = settlement_check(s, unit)
    if s is None:
        out["reason"] = "no_settlement"
        return out
    v, ln = s.get("source_value"), s.get("line")
    out.update(settlement_id=s.get("settlement_id"), settlement_revision=s.get("_revision"), settlement_status=s.get("status"),
               settlement_line=float(ln) if _num(ln) else None, settlement_known_at=s.get("_known_at"),
               source_value=float(v) if _num(v) else None)
    if not sides.get(side):
        out["reason"] = "other_side_settlement"
    if _num(v) and _num(line):
        out["outcome_at_grade"] = "over" if float(v) > float(line) else "under" if float(v) < float(line) else "push"
    st = s.get("status")
    if st in ("void", "unresolved"):
        out["status_at_grade"] = st
    elif out["outcome_at_grade"] is None:
        out["status_at_grade"] = "unresolved"
    elif side in ("over", "under"):
        o = out["outcome_at_grade"]
        out["status_at_grade"] = "push" if o == "push" else ("win" if o == side else "loss")
    return out


def record_results(scon, lcon, league, eid, now, reads=None):
    """lc-5: append a cmp_result row for each lc-2 unit of this game whose actual result (unit_result) differs from its
    latest row (insert-on-change; earlier rows stay). Two indexed store reads (settlements, box score) plus the game's
    units. -> {"rows": appended, "changed": appended rows that follow an earlier, different result}."""
    units = [dict(r) for r in lcon.execute("SELECT side_id, platform, offer_id, player_id, stat, event, closing, line, "
                                           "model_side FROM closing_cmp WHERE rule = ? AND sport = ? AND event = ? LIMIT ?",
                                           (CMP_RULE, league, eid, CMP_ROWS_MAX))]
    if not units:
        return {"rows": 0, "changed": 0}
    sett, part = _reads(scon, eid, reads)
    last = {}
    for r in lcon.execute("SELECT * FROM cmp_result WHERE rule = ? AND sport = ? AND event = ? ORDER BY id",
                          (CMP_RULE, league, eid)):
        last[r["side_id"]] = r
    rows, changed = [], 0
    for u in units:
        res = unit_result(sett.get((u["platform"], u["offer_id"])), u["model_side"], u["line"], part.get(u["player_id"]), u)
        prev = last.get(u["side_id"])
        if prev is not None and all(prev[f] == res[f] for f in RESULT_CONTENT):
            continue
        changed += prev is not None
        rows.append((CMP_RULE, u["side_id"], league, eid, u["platform"], u["offer_id"], u["model_side"], u["line"],
                     *(res[f] for f in RESULT_FIELDS), now))
    if rows and (lcon.execute("SELECT MAX(id) FROM cmp_result").fetchone()[0] or 0) < MISS_MAX_ROWS:
        lcon.executemany(f"INSERT INTO cmp_result (rule, side_id, sport, event, platform, offer_id, side, line_at_grade, "
                         f"{', '.join(RESULT_FIELDS)}, at) VALUES ({','.join('?' * (9 + len(RESULT_FIELDS)))})", rows)
        return {"rows": len(rows), "changed": changed}
    return {"rows": 0, "changed": 0}


def eligible_filter(elig):
    """-> f(closing row dict with event / start / platform / offer_id) -> None (counts) or the el-1 reason it does not."""
    def f(c):
        ev = elig.get((c["event"], "", ""))
        if ev is None:
            return "not_checked"
        if not ev["eligible"]:
            return ev["reason"] or "status_not_final"
        if ev["real_start"] and c.get("start") and ev["real_start"] != c["start"]:
            return "start_changed"
        ln = elig.get((c["event"], c.get("platform") or "", c.get("offer_id") or ""))
        if ln is not None and not ln["eligible"]:
            return ln["reason"] or "void_settlement"
        return None
    return f


# ------------------------------------------------------------------------------------------------------- 2. board pass
def prior_sets(lcon, pid, stat, scope, platform, before, category, elig=None, cats=None):
    """lc-6 (owner 2026-11-30): the key's closings (newest first, at most PRIOR_READ) split by line category against the
    CURRENT line's `category`, as usual() input (each p: event / start / line / seen / line_type; a one-sided row is
    passed as its platform's standard family so the shared core counts it):
      verified   el-1 eligible closings of the SAME verified category - the only usual-line input (card, side store);
      uncertain  verified + the el-1 eligible closings whose side availability is not established (research context:
                 what the usual would be if those counted; never on a card);
      legacy     the lc-4 input (every category, a one-sided row dropped when its game has another one) - kept only to
                 measure which moved lines depended on mixing (admin coverage), never shown.
    excluded: {reason: n} - the el-1 reasons, 'category_mismatch' (a verified other category) and 'unverified_sides';
    unverified_reasons: {reason: n}. A current line that is itself unverified gets no verified input at all.
    cats: {closing id: (category, reason, source)} when the caller already has them (closing_categories)."""
    out = {"verified": [], "uncertain": [], "legacy": [], "excluded": {}, "unverified_reasons": {}}
    rows = [dict(r) for r in lcon.execute(
        "SELECT * FROM closings WHERE player_id = ? AND stat = ? AND scope = ? AND platform = ? AND start < ? "
        "ORDER BY start DESC LIMIT ?", (pid, stat, scope, platform, before, PRIOR_READ))]
    fam = "balanced" if platform == "underdog" else "standard"
    cats = closing_categories(lcon, rows) if cats is None else cats
    ex = out["excluded"]

    def one_side(r):                                    # the lc-4 rule (legacy measurement only)
        sa = r.get("sides_available")
        return r.get("variant") == "one_sided" or sa in ("over", "under")
    kept = []
    for r in rows:
        p = {"event": r["event_id"], "start": r["start"], "line": r["line"], "seen": r["known_at"],
             "line_type": fam if r.get("variant") == "one_sided" else r.get("variant")}
        if elig is not None:
            why = elig(dict(p, platform=r["platform"], offer_id=r["offer_id"]))
            if why:
                ex[why] = ex.get(why, 0) + 1
                continue
        kept.append((r, p))
    two = {r["event_id"] for r, _ in kept if not one_side(r)}
    for r, p in kept:
        if not (one_side(r) and r["event_id"] in two):
            out["legacy"].append(p)
        cat, why, _src = cats.get(r["id"]) or (row_category(r) + ("row",))
        if cat == UNVERIFIED:
            ex["unverified_sides"] = ex.get("unverified_sides", 0) + 1
            out["unverified_reasons"][why] = out["unverified_reasons"].get(why, 0) + 1
            if category in VERIFIED_CATEGORIES:
                out["uncertain"].append(p)
        elif cat != category:
            ex["category_mismatch"] = ex.get("category_mismatch", 0) + 1
        elif category in VERIFIED_CATEGORIES:
            out["verified"].append(p)
            out["uncertain"].append(p)
    return out


def prior_rows(lcon, pid, stat, scope, platform, before, elig=None, excluded=None, category=TWO_SIDED, cats=None):
    """The VERIFIED same-category usual() input of a key (prior_sets "verified"); excluded (a dict) gets the reasons."""
    s = prior_sets(lcon, pid, stat, scope, platform, before, category, elig, cats)
    if excluded is not None:
        for k, v in s["excluded"].items():
            excluded[k] = excluded.get(k, 0) + v
    return s["verified"]


def prior_event_count(prior, current_event, now):
    """lc-4 coverage: DISTINCT prior games behind this key (the usual() filter, no MAX_EVENTS cut) - several revisions,
    offer ids or rows of one game count once."""
    seen = set()
    for p in prior or ():
        ev, st = p.get("event"), p.get("start")
        if ev is None or not _num(p.get("line")) or not st or not line_usual.is_standard(p.get("line_type")):
            continue
        if (current_event is not None and str(ev) == str(current_event)) or (now is not None and st >= now):
            continue
        seen.add(str(ev))
    return len(seen)


def usual_events(prior, current_event, now):
    """The event ids behind line_usual.usual() for the same arguments, oldest first (the same filter, dedupe and cut)."""
    per = {}
    for p in prior or ():
        ev, st = p.get("event"), p.get("start")
        if ev is None or not _num(p.get("line")) or not st or not line_usual.is_standard(p.get("line_type")):
            continue
        if current_event is not None and str(ev) == str(current_event):
            continue
        if now is not None and st >= now:
            continue
        per[str(ev)] = st
    return [e for e, _ in sorted(per.items(), key=lambda x: x[1])][-line_usual.MAX_EVENTS:]


def _espn(x):
    return str(x).rsplit(":", 1)[-1] if x else None


def _win_prob(row, home):
    """No-vig moneyline win chance of the home (home=True) or away team from one pickcenter row, or None."""
    def imp(ml):
        if not _num(ml) or ml == 0:
            return None
        return 100.0 / (ml + 100.0) if ml > 0 else -ml / (-ml + 100.0)
    h, a = imp(row.get("home_ml")), imp(row.get("away_ml"))
    if h is None or a is None or h + a <= 0:
        return None
    p = h / (h + a)
    return p if home else 1.0 - p


class GameStore:
    """Bounded reads of the game store (sports/games): starter / played flags and the pickcenter row as of a time. Every read
    is one indexed query; a missing or failing store answers nothing (no fact), never an error."""

    def __init__(self, league, as_of=None):
        # as_of: the build time; a game the history handoff added after it is not read (games/imported.py)
        self.league, self.db, self.as_of, self._imp = league, None, as_of, None
        try:
            if os.environ.get("SPORTS_DB_DSN") or (config.DATA_DIR / "games.db").exists():
                from .games import store as game_store
                self.db = game_store.connect()
        except Exception:                               # noqa: BLE001
            self.db = None
        self._pc, self._games = {}, {}

    def _late(self, as_of):
        """Event ids handed off after as_of (and after the store's own as_of); empty without a handoff ledger. A ledger
        that cannot be read raises (the callers answer nothing, never a fact that was not yet held)."""
        from .games import imported
        if self._imp is None:
            self._imp = imported.imports(self.db, self.league)
        if not self._imp:
            return frozenset()
        return imported.hidden(self._imp, as_of) | imported.hidden(self._imp, self.as_of)

    def close(self):
        try:
            if self.db is not None:
                self.db.close()
        except Exception:                               # noqa: BLE001
            pass

    def player_rows(self, pid, before, limit=40):
        """[{event, start, starter, played, team}] newest first, COMPLETED games (completed = 1) that started before
        `before` (a game in progress never feeds a fact)."""
        if self.db is None:
            return []
        try:
            late = self._late(before)
            return [{"event": r["event_id"], "start": r["start"], "starter": r["starter"], "played": r["played"],
                     "team": r["team_id"]}
                    for r in self.db.all("SELECT p.event_id, p.starter, p.played, p.team_id, g.start FROM sports_game_players p "
                                         "JOIN sports_game_games g ON g.league = p.league AND g.event_id = p.event_id "
                                         "WHERE p.league = ? AND p.athlete_id = ? AND g.start < ? AND g.completed = 1 "
                                         "ORDER BY g.start DESC LIMIT ?",
                                         (self.league, _espn(pid), before, limit + len(late)))
                    if str(r["event_id"]) not in late][:limit]
        except Exception:                               # noqa: BLE001
            return []

    def played(self, athletes, events):
        """{(espn athlete id, espn event id): played flag} for these players in these games."""
        out = {}
        if self.db is None or not athletes or not events:
            return out
        try:
            late = self._late(None)
            ev, ath = sorted(e for e in events if str(e) not in late), sorted(athletes)
            for i in range(0, len(ev), 200):
                part = ev[i:i + 200]
                for r in self.db.all(f"SELECT event_id, athlete_id, played FROM sports_game_players WHERE league = ? AND "
                                     f"event_id IN ({','.join('?' * len(part))}) AND athlete_id IN ({','.join('?' * len(ath))})",
                                     (self.league, *part, *ath)):
                    out[(str(r["athlete_id"]), str(r["event_id"]))] = r["played"]
        except Exception:                               # noqa: BLE001
            return {}
        return out

    def game(self, espn_event):
        if espn_event in self._games:
            return self._games[espn_event]
        g = None
        if self.db is not None:
            try:
                g = None if str(espn_event) in self._late(None) else self.db.one(
                    "SELECT home_id, away_id, start FROM sports_game_games WHERE league = ? AND event_id = ?",
                    (self.league, espn_event))
            except Exception:                           # noqa: BLE001
                g = None
        self._games[espn_event] = g
        return g

    def pickcenter(self, espn_event, cut):
        """The newest priced pickcenter row observed at or before `cut` (never after the game's start), or None."""
        k = (espn_event, cut)
        if k in self._pc:
            return self._pc[k]
        row = None
        if self.db is not None:
            try:
                from .game_lines import _row
                for s in self.db.all("SELECT observed_at, data FROM sports_game_snapshots WHERE league = ? AND event_id = ? "
                                     "AND kind = 'pickcenter' AND late = 0 AND observed_at <= ? ORDER BY id DESC LIMIT 12",
                                     (self.league, espn_event, cut)):
                    try:
                        r = _row(json.loads(s["data"]))
                    except (TypeError, ValueError):
                        continue
                    if any(r[x] is not None for x in ("spread", "total", "home_ml", "away_ml")):
                        row = dict(r, observed_at=s["observed_at"])
                        break
            except Exception:                           # noqa: BLE001
                row = None
        self._pc[k] = row
        return row


def _mean(xs):
    xs = [x for x in xs if _num(x)]
    return sum(xs) / len(xs) if xs else None


def _usage(league, stat, parts):
    if league == "nba":
        f, ft, to = parts.get("fga"), parts.get("fta"), parts.get("tov")
        return ("usg", f + 0.44 * ft + to) if all(_num(x) for x in (f, ft, to)) else ("usg", None)
    for pre, part, _ in NFL_OPP:
        if stat.startswith(pre):
            return part, parts.get(part)
    return None, None


def _lc6_counts():
    return {"lines": 0, "by_category": {}, "current_unverified_reasons": {}, "verified": {"lines": 0, "moved": 0},
            "uncertain": {"lines": 0, "moved": 0},
            "legacy_lc4": {"lines": 0, "moved": 0, "moved_by_outcome": {"verified_moved_same_dir": 0,
                                                                       "depended_on_unverified_priors": 0,
                                                                       "depended_on_category_mixing": 0,
                                                                       "current_line_unverified": 0}},
            "prior_excluded": {}, "prior_unverified_reasons": {}}


def _lc6_plain(c):
    return json.loads(json.dumps(c))


class BoardPass:
    """One board build's lu-1 work (snapshots.build). Holds one read-only closings connection and one game-store connection
    for the whole build; per player it returns the player file's `line_vs_usual` list and collects the side rows."""

    def __init__(self, league, now, events, teams, cur_team, team_players, inj_cur, av_desig, av_lineup, names, position=None):
        self.position = position or (lambda _pid: None)   # tp-1: roster position of a player id (None = unknown)
        self.league, self.now = league, now
        self.events, self.teams, self.cur_team, self.team_players = events, teams, cur_team, team_players
        self.inj_cur, self.av_desig, self.av_lineup, self.names = inj_cur, av_desig or {}, av_lineup or {}, names
        self.t0 = time.time()
        self.keys = {}               # (pid, stat, scope, platform, eid, line) -> (prior usual dict, usual events)
        self.fc = {}                 # same key -> (forecast_id, model_version, lean side) of that quote at this pass
        self.offer = {}              # same key -> offer identity + forecast revision of that quote at this pass (offer_of)
        # admin coverage of this pass (unique lines): standard pick'em lines seen, with a usual line, and why not
        self.cov = {"lines_seen": 0, "standard_lines": 0, "with_usual": 0, "above": 0, "below": 0, "explained": 0,
                    "unexplained": 0, "without_usual": {r: 0 for r in COVERAGE_REASONS},
                    "prior_excluded": {},         # lc-3: prior closings left out of usual() by el-1 reason (per read)
                    "period_lines": {"standard": 0, "with_usual": 0, "without_usual": 0}}
        self._cov_seen = set()
        self.cat = {}                # lc-6: same key -> (line category, reason) of that quote at this pass
        self.no_usual = set()        # lc-6: keys with no verified usual line at this pass (withdrawn rows, see write_side)
        # lc-6 (owner 2026-11-30) per platform: lines by category, verified comparisons, uncertain historical comparisons
        # (the usual would need prior closings whose sides are not established), and the lc-4 rule's moved lines split by
        # what they depended on - admin only, never a card
        self.lc6 = defaultdict(_lc6_counts)
        self.lc6_scope = defaultdict(_lc6_counts)
        # lc-4 (owner item 7): per platform - unique players with a standard board line, unique keys (player, stat,
        # period, platform), DISTINCT eligible prior games per key (0 / 1 / 2 / 3+), lines and qualifying lines (>= 3
        # distinct eligible prior games = a usual line), moved lines
        self.kcov = defaultdict(lambda: {"players": set(), "keys": {}, "lines": 0, "qualifying_lines": 0, "moved_lines": 0})
        self.peers = defaultdict(lambda: defaultdict(list))   # (eid, platform) -> pid -> [rel gap of each of his lines]
        self.side = []
        self.stats = {"lines": 0, "with_usual": 0, "moved": 0, "explained": 0, "codes": defaultdict(int)}
        self.gs = None
        self.played_idx = {}
        self.state = "ok"
        self._by_pid = None
        self.spent = 0.0                                # seconds inside this pass's own calls (load + player + finish)

    # -- pre-pass: every usual line on the board (the slate re-pricing check needs the peers' gaps first)
    def load(self, markets_rows, forecasts=None):
        """forecasts: the build's forecast views by id (only read for the side rows' forecast_id / model_side)."""
        t0 = time.time()
        try:
            return self._load(markets_rows, forecasts or {})
        finally:
            self.spent += time.time() - t0

    def _load(self, markets_rows, forecasts):
        lcon = connect(read_only=True)
        if lcon is None:
            self.state = "no closings yet"
            return self
        try:
            has_elig = lcon.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'closings_elig'").fetchone()
            # lc-3 el-1: only closings of eligible prior games feed usual() (no el-1 table yet = nothing is checked)
            elig = eligible_filter(_latest_elig(lcon, self.league) if has_elig else {})
            for row in markets_rows.values():
                ev = self.events.get(row["event_id"])
                if ev is not None and ev[1].start_utc <= self.now:
                    continue                            # started games: no block, no side row (pre-start values only)
                scope = row.get("scope") or "full_game"
                # coverage only (admin): pick'em alternates / promotional lines never get a usual line
                for q in (row.get("alternates") or []) + (row.get("promotional") or []):
                    if q.get("platform") in PICKEM:
                        self._cov_line(("alt", row.get("player_id"), row.get("stat"), scope, q.get("platform"),
                                        row.get("event_id"), q.get("line"), q.get("variant")), "alternate_line")
                for q in row["quotes"]:
                    if q["platform"] not in PICKEM:
                        continue
                    # lc-4 (owner item 1): a standard line with one side offered (one_sided) is a standard line too; the
                    # block it gets names no side (line vs usual only) and its side row records the sides offered
                    if q.get("variant") not in CLOSING_VARIANTS or q.get("promotional"):
                        self._cov_line(("alt", row.get("player_id"), row.get("stat"), scope, q["platform"],
                                        row.get("event_id"), q.get("line"), q.get("variant")), "alternate_line")
                        continue
                    if ev is None or not row.get("player_id") or not row.get("stat"):
                        self._cov_line(("std", row.get("player_id"), row.get("stat"), scope, q["platform"],
                                        row.get("event_id"), q.get("line")), "identity_unresolved")
                        continue
                    if not _num(q.get("line")):
                        self._cov_line(("std", row["player_id"], row["stat"], scope, q["platform"], row["event_id"],
                                        q.get("line")), "stale_or_missing_price")
                        continue
                    self.stats["lines"] += 1
                    k = (row["player_id"], row["stat"], scope, q["platform"], row["event_id"],
                         float(q["line"]))
                    if k in self.keys or k in self.fc:
                        continue
                    self.fc[k] = forecast_of(q, forecasts)
                    self.offer[k] = offer_of(q, forecasts)
                    one = self.offer[k].get("sides_available")
                    if one in ("over", "under") and self.fc[k][2] not in (None, one):
                        self.fc[k] = (self.fc[k][0], self.fc[k][1], None)   # lc-4: never log a side that is not offered
                    # lc-6 (owner 2026-11-30): the current line's category; its usual line reads ONLY verified prior
                    # closings of the same category (two-sided vs two-sided, Over-only vs Over-only)
                    cat = quote_category(q["platform"], q, q.get("observed_at") or self.now)
                    self.cat[k] = cat
                    ps = prior_sets(lcon, k[0], k[1], k[2], k[3], self.now, cat[0], elig)
                    for why_, n_ in ps["excluded"].items():
                        self.cov["prior_excluded"][why_] = self.cov["prior_excluded"].get(why_, 0) + n_
                    prior = ps["verified"]
                    u = line_usual.usual(prior, current_event=k[4], now=self.now)
                    self._measure(k, cat, ps, u)
                    self._cov_key(k, prior_event_count(prior, k[4], self.now), bool(u))
                    if not u:
                        self.no_usual.add(k)                # a line logged earlier with a usual line gets a withdrawn row
                        n_ev = len(usual_events(prior, k[4], self.now))
                        offered = any(s.get("offered") for s in q.get("sides") or () if isinstance(s, dict))
                        # lc-3: a period line (1h / 1q ...) is NOT unsupported - its closings are filled and matched
                        # scope-exact like a full-game line - so it gets the same history reason (unsupported_period
                        # stays 0 here; the 150 NBA / 418 NFL "unsupported" lines of 2026-11-29 were period lines with no
                        # closings yet); period_lines counts them apart. lc-6: a current line whose own side availability
                        # is not established is sides_unverified
                        self._cov_line(("std",) + k, "stale_or_missing_price" if q.get("sides") is not None and not offered
                                       else "sides_unverified" if cat[0] == UNVERIFIED
                                       else "no_history_source" if n_ev == 0 else "fewer_than_3_events", period=scope != "full_game")
                        continue
                    self._cov_line(("std",) + k, None, period=scope != "full_game")
                    evs = usual_events(prior, k[4], self.now)
                    self.keys[k] = (u, evs, {p["event"]: p["start"] for p in prior})
                    self.stats["with_usual"] += 1
                    self.peers[(k[4], k[3])][k[0]].append((k[5] - u["usual"]) / max(abs(u["usual"]), 1.0))
        finally:
            lcon.close()
        if self.keys:
            self.gs = GameStore(self.league, self.now)
            self._load_mates()
        return self

    def _cov_line(self, ident, reason, period=False):
        """Count one unique line of this pass for the admin coverage: ident[0] 'std' (a standard pick'em line) or 'alt'
        (alternate / promotional); reason None = it has a usual line, else one of COVERAGE_REASONS. period: a standard
        line of a period other than the full game (counted again in period_lines)."""
        if ident in self._cov_seen:
            return
        self._cov_seen.add(ident)
        if period:
            pl = self.cov["period_lines"]
            pl["standard"] += 1
            pl["with_usual" if reason is None else "without_usual"] += 1
        self.cov["lines_seen"] += 1
        if ident[0] == "std":
            self.cov["standard_lines"] += 1
        if reason is None:
            self.cov["with_usual"] += 1
        else:
            self.cov["without_usual"][reason] += 1

    def _cov_key(self, k, n_prior, qualifies):
        """lc-4: one unique standard line k = (pid, stat, scope, platform, event, line) with n_prior distinct eligible
        prior games (prior_event_count) - the key's count is the largest over its current lines (its next game)."""
        c = self.kcov[k[3]]
        c["players"].add(k[0])
        key = k[:4]
        c["keys"][key] = max(c["keys"].get(key, 0), int(n_prior))
        c["lines"] += 1
        c["qualifying_lines"] += 1 if qualifies else 0

    def _measure(self, k, cat, ps, u):
        """lc-6 admin counts of one unique standard line k (see self.lc6): its category, whether it has a VERIFIED usual
        line and moved under it, whether its usual would need unverified priors (uncertain) and moved under that, and -
        for a line the lc-4 rule (every category mixed) called moved - what that move depended on."""
        line = k[5]
        dv = line_usual.moved(line, u) if u else None
        ul = line_usual.usual(ps["legacy"], current_event=k[4], now=self.now)
        dl = line_usual.moved(line, ul) if ul else None
        uu = line_usual.usual(ps["uncertain"], current_event=k[4], now=self.now) if cat[0] in VERIFIED_CATEGORIES else None
        needs = bool(uu) and bool(set(usual_events(ps["uncertain"], k[4], self.now)) -
                                  set(usual_events(ps["verified"], k[4], self.now)))
        du = line_usual.moved(line, uu) if uu else None
        for m in (self.lc6[k[3]], self.lc6_scope[f"{k[3]}|{k[2]}"]):
            m["lines"] += 1
            m["by_category"][cat[0]] = m["by_category"].get(cat[0], 0) + 1
            if cat[0] == UNVERIFIED:
                m["current_unverified_reasons"][cat[1]] = m["current_unverified_reasons"].get(cat[1], 0) + 1
            m["verified"]["lines"] += bool(u)
            m["verified"]["moved"] += bool(dv)
            m["uncertain"]["lines"] += needs
            m["uncertain"]["moved"] += needs and bool(du)
            m["legacy_lc4"]["lines"] += bool(ul)
            if dl:
                m["legacy_lc4"]["moved"] += 1
                b = ("verified_moved_same_dir" if dv == dl else "current_line_unverified" if cat[0] == UNVERIFIED
                     else "depended_on_unverified_priors" if needs and du == dl else "depended_on_category_mixing")
                m["legacy_lc4"]["moved_by_outcome"][b] += 1
            for why_, n_ in ps["excluded"].items():
                if why_ in ("unverified_sides", "category_mismatch"):
                    m["prior_excluded"][why_] = m["prior_excluded"].get(why_, 0) + n_
            for why_, n_ in ps["unverified_reasons"].items():
                m["prior_unverified_reasons"][why_] = m["prior_unverified_reasons"].get(why_, 0) + n_

    def lc6_coverage(self):
        return {"rule": "lc-6", "by_platform": {p: _lc6_plain(c) for p, c in sorted(self.lc6.items())},
                "by_platform_scope": {p: _lc6_plain(c) for p, c in sorted(self.lc6_scope.items())}}

    def key_coverage(self):
        out = {}
        for plat, c in sorted(self.kcov.items()):
            dist = {"0": 0, "1": 0, "2": 0, "3+": 0}
            for n in c["keys"].values():
                dist["3+" if n >= 3 else str(n)] += 1
            out[plat] = {"players": len(c["players"]), "keys": len(c["keys"]), "prior_games": dist, "lines": c["lines"],
                         "qualifying_lines": c["qualifying_lines"], "moved_lines": c["moved_lines"]}
        return out

    def _definite_out(self, mate, eid, start):
        """(av code, first seen, listed date) when ESPN has definitely ruled this teammate out of tonight's game and that
        was first seen before both the build and the start, else None (an entry seen after the start is never used)."""
        rec = self.inj_cur.get(mate)
        lineup = self.av_lineup.get((mate, _espn(eid)))
        code = availability.ruling(rec, self.av_desig.get(mate), start, lineup)
        if code is None:
            return None
        if code == "av_inactive":
            seen = (lineup or {}).get("observed_at")
            listed = seen
        else:
            seen = getattr(rec, "observed_at", None)
            listed = getattr(rec, "as_of", None) or seen
        if not seen or seen > self.now or seen >= start:
            return None                                 # first listed after the build / the start: never a pre-game fact
        return code, seen, str(listed)[:10]

    def _load_mates(self):
        """Played flags of every definitely-out current teammate in the games behind his teammates' usual lines."""
        need_ev, need_ath = set(), set()
        for (pid, _, _, _, eid, _), (_, evs, _) in self.keys.items():
            tid = self.cur_team.get(pid)
            start = self.events[eid][1].start_utc
            for mate in self.team_players.get(tid, ()):
                if mate != pid and self._definite_out(mate, eid, start):
                    need_ath.add(_espn(mate))
                    need_ev.update(_espn(e) for e in evs)
        if need_ath:
            self.played_idx = self.gs.played(need_ath, need_ev)

    # -- per player (inside the build's player loop, after his history is read)
    def player(self, pid, games):
        if not self.keys:
            return []
        t0 = time.time()
        try:
            return self._player(pid, games)
        finally:
            self.spent += time.time() - t0

    def _player(self, pid, games):
        if self._by_pid is None:
            self._by_pid = defaultdict(list)
            for k in self.keys:
                self._by_pid[k[0]].append(k)
        mine = self._by_pid.get(pid)
        if not mine:
            return []
        gs_rows = self.gs.player_rows(pid, self.now) if self.gs is not None else []
        out = []
        # facts only for his NEXT game: "his last 3 games" / rest / the injury report describe the game before any other on
        # the slate (NFL looks 8 days ahead); a later game shows its gap and the slate check only
        nxt = min((self.events[k[4]][1].start_utc, k[4]) for k in mine)[1]
        for k in sorted(mine, key=lambda k: (k[4], k[1], k[2], k[3], k[5])):
            u, evs, starts = self.keys[k]
            direction = line_usual.moved(k[5], u)
            facts = self._facts(k, u, evs, starts, games, gs_rows, direction) if direction and k[4] == nxt else []
            # one gap per OTHER player (the median of his lines), so "N other players" counts players, not lines
            peers = [median(gs) for p, gs in (self.peers.get((k[4], k[3])) or {}).items() if p != pid and gs]
            b = line_usual.block(k[5], u, facts, peers, basis=f"{k[3]} closing lines", hedge=HEDGE)
            if not b:
                continue
            self.side.append((k, b))                    # every line with a usual line, moved or not
            if not b["dir"]:
                continue                                # nothing to show: kept out of the member player file
            # "f": the forecast attached to this quote at this build - the card shows the block only beside that same
            # forecast revision (workspace_sports.line_vs_usual), so reasons never sit beside a later forecast
            out.append({"p": k[3], "e": k[4], "stat": k[1], "scope": k[2], "f": (self.fc.get(k) or (None,))[0], "b": b})
            if b["dir"]:
                self.kcov[k[3]]["moved_lines"] += 1
                self.stats["moved"] += 1
                self.cov[b["dir"]] += 1
                self.cov["explained" if b["explained"] else "unexplained"] += 1
                if b["explained"]:
                    self.stats["explained"] += 1
                for r in b["reasons"]:
                    self.stats["codes"][r["code"]] += 1
        return out

    def _facts(self, k, u, evs, starts, games, gs_rows, direction):
        pid, stat, scope, platform, eid, line = k
        lg = self.league
        start = self.events[eid][1].start_utc
        evset = set(evs)
        espn_evs = {_espn(e) for e in evs}              # once per line: the box-score rows below are compared against it
        n = len(evs)
        facts = []

        def add(code, text, source, as_of=None, points=None):
            # used = False: no lu-1 fact is proven to be an input of the model version live on the board row
            f = {"code": code, "text": text, "source": source, "as_of": as_of, "used": False}
            if points:
                f["points"] = points
            facts.append(f)

        # box scores before tonight, newest first: only games that started before THIS BUILD and whose final stats were
        # observed by it (player_games keeps final observations known at or before the build; re-checked here)
        before = [g for g in games if g["start_utc"] < start and g["start_utc"] < self.now
                  and (not g.get("observed_at") or g["observed_at"] <= self.now)]
        played = [g for g in before if g["participation"] == "played"]
        those = [g for g in played if g["event_id"] in evset]

        # teammate_out
        tid = self.cur_team.get(pid)
        for mate in sorted(self.team_players.get(tid, ())):
            if mate == pid:
                continue
            got = self._definite_out(mate, eid, start)
            if not got:
                continue
            code, seen, listed = got
            pos = (self.position(mate) or "").strip().upper()
            if self.league == "nfl" and pos not in NFL_OFFENSE_POS:
                continue                    # tp-1: a defensive / special-teams / unknown-position teammate never explains an
                                            # offensive prop's line (NFL props are all offense: pass / rush / receiving)
            fl = [self.played_idx.get((_espn(mate), _espn(e))) for e in evs]
            k_played = sum(1 for x in fl if x == 1)
            if k_played >= max(MATE_MIN, math.ceil(MATE_SHARE * n)):
                add("teammate_out", f"{self.names(mate)}{f' ({pos})' if pos else ''}: {availability.TEXT[code[3:]]}, listed {listed}; played in "
                                    f"{k_played} of the {n} games behind the usual line",
                    "ESPN game-day list" if code == "av_inactive" else "ESPN injury report", seen)

        # player_returning
        miss = 0
        for g in before:
            if g["participation"] == "did_not_play":
                miss += 1
            else:
                break
        if miss >= RETURN_MISSED and evs and all(starts.get(e, "") < before[miss - 1]["start_utc"] for e in evs):
            add("player_returning", f"Missed the last {miss} games ({before[miss - 1]['start_utc'][:10]} to "
                                    f"{before[0]['start_utc'][:10]})", "box scores", before[0]["start_utc"])

        # role_up (game store starter flags)
        gp = [r for r in gs_rows if r["played"] == 1 and r["start"] and r["start"] < start]
        last = gp[:RECENT_N]
        th = [r for r in gp if _espn(r["event"]) in espn_evs and r["starter"] is not None]
        if len(last) == RECENT_N and all(r["starter"] == 1 for r in last) and len(th) >= MIN_GAMES:
            s = sum(1 for r in th if r["starter"] == 1)
            if s <= ROLE_MAX_SHARE * len(th):
                add("role_up", f"Started the last {RECENT_N} games; started {s} of the {len(th)} games behind the usual line",
                    "box scores", last[0]["start"])

        recent = played[:RECENT_N]
        if len(recent) == RECENT_N and len(those) >= MIN_GAMES:
            # minutes_up (NBA)
            if lg == "nba":
                a, b = _mean([g["parts"].get("min") for g in recent]), _mean([g["parts"].get("min") for g in those])
                if a is not None and b is not None and a - b >= MIN_ABS and a >= b * (1 + MIN_REL):
                    add("minutes_up", f"{_g(a)} minutes a game over the last {RECENT_N} vs {_g(b)} in the games behind the "
                                      f"usual line", "box scores", recent[0]["start_utc"])
            # usage_up
            part, _ = _usage(lg, stat, {})
            if part:
                ra = _mean([_usage(lg, stat, g["parts"])[1] for g in recent])
                rb = _mean([_usage(lg, stat, g["parts"])[1] for g in those])
                if ra is not None and rb is not None and ra - rb >= USAGE_ABS[part] and ra >= rb * (1 + USAGE_REL):
                    label = "FGA + 0.44 FTA + turnovers" if part == "usg" else next(x[2] for x in NFL_OPP if x[1] == part)
                    add("usage_up", f"{label}: {_g(ra)} a game over the last {RECENT_N} vs {_g(rb)} in the games behind the "
                                    f"usual line", "box scores", recent[0]["start_utc"])

        # form_up / form_down
        vals = [g["values"].get(stat) for g in played[:FORM_N]] if scope == "full_game" else []
        vals = [v for v in vals if _num(v)]
        if len(vals) == FORM_N:
            m = sum(vals) / FORM_N
            d = max(FORM_ABS, FORM_REL * abs(u["usual"]))
            if m >= u["usual"] + d:
                add("form_up", f"Averaged {_g(m)} over the last {FORM_N} games vs the usual line {_g(u['usual'])}",
                    "box scores", played[0]["start_utc"])
            elif m <= u["usual"] - d:
                add("form_down", f"Averaged {_g(m)} over the last {FORM_N} games vs the usual line {_g(u['usual'])}",
                    "box scores", played[0]["start_utc"])

        # rest_change (NBA back-to-back)
        if lg == "nba" and played:
            rest = (_dt(start) - _dt(played[0]["start_utc"])).total_seconds() / 86400.0
            seq = sorted(played, key=lambda g: g["start_utc"])
            b2b = []
            for i, g in enumerate(seq):
                if g["event_id"] in evset and i > 0:
                    b2b.append((_dt(g["start_utc"]) - _dt(seq[i - 1]["start_utc"])).total_seconds() / 86400.0 < B2B_DAYS)
            if len(b2b) >= MIN_GAMES:
                share = sum(b2b) / len(b2b)
                if rest < B2B_DAYS and share <= B2B_RARE:
                    add("rest_change", f"Second night of a back-to-back (last game {played[0]['start_utc'][:10]}); "
                                       f"{sum(b2b)} of the {len(b2b)} games behind the usual line were", "schedule",
                        played[0]["start_utc"], points="down")
                elif rest >= REST_DAYS and share >= B2B_COMMON:
                    add("rest_change", f"{_g(rest)} days of rest; {sum(b2b)} of the {len(b2b)} games behind the usual line "
                                       f"were the second night of a back-to-back", "schedule", played[0]["start_utc"],
                        points="up")

        # team_changed: NOT emitted. A team change has no direction of its own in the data here; giving it the direction the
        # line moved would make it explain every move of a traded player (an invented reason, the LoL review's blocking
        # finding). It comes back only with a data-derived direction and its own dated as_of.

        # pace / favourite (ESPN pickcenter as of each start)
        if self.gs is not None and tid:
            e = self.events[eid][1]
            day = availability._local_date(start) or start[:10]
            tonight = self.gs.pickcenter(_espn(eid), self.now)
            home = tid == e.home_team_id
            if tonight and tid in (e.home_team_id, e.away_team_id):
                prov = tonight.get("provider") or "ESPN"
                past = []
                for pe in evs:
                    g = self.gs.game(_espn(pe))
                    st = starts.get(pe)
                    if not g or not st:
                        continue
                    pc = self.gs.pickcenter(_espn(pe), st)
                    mine = [x for x in gs_rows if _espn(x["event"]) == _espn(pe)]
                    team = str(mine[0]["team"]) if mine and mine[0]["team"] else None
                    if pc is None or team is None or _espn(team) not in (str(g["home_id"]), str(g["away_id"])):
                        continue
                    past.append((pc, _espn(team) == str(g["home_id"])))
                tot = [pc["total"] for pc, _ in past if _num(pc.get("total"))]
                if _num(tonight.get("total")) and len(tot) >= MIN_GAMES:
                    m = median(tot)
                    if tonight["total"] - m >= PACE_ABS[lg]:
                        add("pace_up", f"Game total {_g(tonight['total'])} on {day} ({prov}) vs {_g(m)} median in the "
                                       f"{len(tot)} games behind the usual line", "ESPN pickcenter", tonight["observed_at"])
                    elif m - tonight["total"] >= PACE_ABS[lg]:
                        add("pace_down", f"Game total {_g(tonight['total'])} on {day} ({prov}) vs {_g(m)} median in the "
                                         f"{len(tot)} games behind the usual line", "ESPN pickcenter", tonight["observed_at"])
                wp = _win_prob(tonight, home)
                pw = [w for w in (_win_prob(pc, h) for pc, h in past) if w is not None]
                if wp is not None and len(pw) >= MIN_GAMES:
                    m = median(pw)
                    if wp - m >= WIN_DIFF:
                        add("favourite_more", f"Team win chance {wp * 100:.1f}% on {day} (moneyline, {prov}) vs {m * 100:.1f}% "
                                              f"median in the {len(pw)} games behind the usual line", "ESPN pickcenter",
                            tonight["observed_at"])
                    elif m - wp >= WIN_DIFF:
                        add("underdog_more", f"Team win chance {wp * 100:.1f}% on {day} (moneyline, {prov}) vs {m * 100:.1f}% "
                                             f"median in the {len(pw)} games behind the usual line", "ESPN pickcenter",
                            tonight["observed_at"])
        return facts

    # -- 3. side store
    def finish(self):
        """Append the side rows (insert-on-change) in one transaction. Never raises. -> manifest summary."""
        t0 = time.time()
        if self.gs is not None:
            self.gs.close()
        wrote, err = 0, None
        try:
            if self.side:
                wrote = write_side(self.league, self.side, self.events, self.now, self.fc, self.offer,
                                   {k: (v[1], max((v[2].get(e) or '' for e in v[1]), default=None) or None)
                                    for k, v in self.keys.items()}, cats=self.cat, withdrawn=self.no_usual)
            elif self.no_usual and self.state == "ok":
                wrote = write_side(self.league, [], self.events, self.now, self.fc, self.offer, {}, cats=self.cat,
                                   withdrawn=self.no_usual)
        except Exception as ex:                        # noqa: BLE001 - the side store never breaks a build
            err = f"{type(ex).__name__}: {str(ex)[:120]}"
        cov = dict(self.cov, without_usual=dict(self.cov["without_usual"]), prior_excluded=dict(self.cov["prior_excluded"]),
                   period_lines=dict(self.cov["period_lines"]), by_platform=self.key_coverage(), lc6=self.lc6_coverage())
        try:
            if self.state == "ok":
                write_coverage(self.league, cov, self.now)
        except Exception:                               # noqa: BLE001 - admin coverage never breaks a build
            pass
        self.spent += time.time() - t0
        st = dict(self.stats, codes=dict(self.stats["codes"]))
        return {"version": VERSION, "state": self.state, **st, "side_rows": wrote, "coverage": cov,
                **({"side_error": err} if err else {}), "seconds": round(self.spent, 3)}


def _key(k):
    return f"{k[3]}|{k[0]}|{k[1]}|{k[2]}"


def forecast_of(q, forecasts):
    """(forecast_id, model_version, model_side) of the forecast attached to this board quote, or (None, None, None).
    model_side = the board lean of that forecast (results_public.lean_side, the rule the record scores): over / under / None.
    Computed ONCE, at this pass, from that forecast revision's own saved chances: the ORIGINAL side, never recomputed later."""
    fid = q.get("forecast_id")
    f = forecasts.get(fid) if fid else None
    if not isinstance(f, dict):
        return (fid, None, None)
    try:
        from .results_public import lean_side
        side = lean_side({"p_over": f.get("p_over"), "p_under": f.get("p_under"), "mean": f.get("projection_mean"),
                          "line": f.get("line"), "model": f.get("model_version")})
    except Exception:                                   # noqa: BLE001 - a side row never breaks a build
        side = None
    return (fid, f.get("model_version"), side)


def offer_of(q, forecasts=None):
    """The graded quote's own identity at this pass: {offer_id, offer_revision, offer_observed_at, variant} of THAT offer
    (the board quote, not the forecast's offer: one forecast can serve several offers at one line), plus the attached
    forecast's forecast_at / for_revision (kept apart)."""
    f = (forecasts or {}).get(q.get("forecast_id")) if q.get("forecast_id") else None
    f = f if isinstance(f, dict) else {}
    rev = q.get("revision")
    sides = q.get("sides")
    return {"offer_id": q.get("offer_id"), "offer_revision": int(rev) if isinstance(rev, int) and not isinstance(rev, bool) else None,
            "offer_observed_at": q.get("observed_at"), "variant": q.get("variant"),
            "sides_available": sides_available({"sides": sides}) if isinstance(sides, (list, tuple)) else None,
            "forecast_at": f.get("forecast_at"),
            "for_revision": f.get("for_revision") if isinstance(f.get("for_revision"), int) else None}


def _f(x):
    return None if x is None else float(x)


def _state(dir_, codes, usual, n, gap, explained):
    """The six fields the shared side-store rule compares (latest row vs this pass), normalised the same way on both sides."""
    return (dir_ or None, codes or "", _f(usual), None if n is None else int(n), _f(gap),
            None if explained is None else int(bool(explained)))


def _cols(con, table):
    return {r[1] for r in con.execute(f"PRAGMA table_info({table})")}


def write_side(league, items, events, now, fcs=None, offers=None, usual_evs=None, cats=None, withdrawn=()):
    """items: [(key tuple, block)]; fcs: key tuple -> (forecast_id, model_version, model_side); offers: key tuple ->
    offer_of(). The shared lu-1 side-store rule: a row is INSERTED when (league, key, event, line) has no row yet or when
    its LATEST row differs in any of dir, codes, usual, n, gap, explained (A -> B -> A = three rows; a line that stops being
    moved gets a dir NULL row). Every line with a usual line is logged, moved or not (PREREG_LX2 scores all seen lines).
    A new row carries the forecast attached at this pass, its original side and the graded offer's own id / revision /
    observed time. side_fc gets a row whenever the forecast revision, its side or the offer revision attached to a logged
    line differs from that line's latest side_fc row - so every forecast revision and the side it chose at its grade time
    is kept even while the six-field state does not change. Never UPDATE / DELETE. Bounded: one read of the rows of the
    board's events (the newest per line wins), one transaction, nothing once SIDE_MAX_ROWS exist.
    lc-6: each new row records the quote's line category (cats: key -> (category, reason)); withdrawn = keys with NO
    verified usual line at this pass - a line whose latest row still carries a usual line gets a withdrawn row (usual,
    n, gap, dir, explained NULL, codes ''), so the latest row always equals what the card shows now (no block)."""
    fcs, offers, usual_evs, cats = fcs or {}, offers or {}, usual_evs or {}, cats or {}
    items = list(items) + [(k, None) for k in sorted(set(withdrawn) - {k for k, _ in items}, key=str)]
    lcon = connect()
    try:
        if (lcon.execute("SELECT MAX(id) FROM side").fetchone()[0] or 0) >= SIDE_MAX_ROWS:
            return 0
        evs = sorted({k[4] for k, _ in items})
        last, last_fc = {}, {}
        for i in range(0, len(evs), 400):
            part = evs[i:i + 400]
            qs = ','.join('?' * len(part))
            for r in lcon.execute(f"SELECT key, event, line, dir, codes, usual, n, gap, explained FROM side WHERE sport = ? "
                                  f"AND event IN ({qs}) ORDER BY id", (league, *part)):
                last[(r["key"], r["event"], float(r["line"]))] = _state(r["dir"], r["codes"], r["usual"], r["n"], r["gap"],
                                                                         r["explained"])
            for r in lcon.execute(f"SELECT key, event, line, forecast_id, model_version, model_side, offer_revision FROM "
                                  f"side_fc WHERE sport = ? AND event IN ({qs}) ORDER BY id", (league, *part)):
                last_fc[(r["key"], r["event"], float(r["line"]))] = (r["forecast_id"], r["model_version"], r["model_side"],
                                                                      r["offer_revision"])
        rows, fc_rows = [], []
        for k, b in items:
            if b is None:                               # lc-6 withdrawn: only after a row that carried a usual line
                row = {"version": VERSION, "sport": league, "key": _key(k), "event": str(k[4]), "line": float(k[5]),
                       "usual": None, "n": None, "gap": None, "dir": None, "explained": None, "codes": "", "at": now}
                ident = (row["key"], row["event"], float(row["line"]))
                if ident not in last or last[ident][2] is None:
                    continue
            else:
                row = line_usual.side_row(league, _key(k), k[4], b, now)
            ident = (row["key"], row["event"], float(row["line"]))
            fid, mv, side = fcs.get(k) or (None, None, None)
            off = offers.get(k) or {}
            fst = (fid, mv, side, off.get("offer_revision"))
            if last_fc.get(ident) != fst and (fid is not None or ident in last_fc):
                last_fc[ident] = fst
                fc_rows.append((league, row["key"], row["event"], row["line"], fid, mv, side, off.get("forecast_at"),
                                off.get("for_revision"), off.get("offer_id"), off.get("offer_revision"),
                                off.get("offer_observed_at"), now))
            st = _state(row["dir"], row["codes"], row["usual"], row["n"], row["gap"], row["explained"])
            if last.get(ident) == st:
                continue                                # the latest row already says this
            last[ident] = st
            rows.append((row["version"], league, row["key"], row["event"], events[k[4]][1].start_utc, k[3], k[0], k[1], k[2],
                         row["line"], row["usual"], row["n"], row["gap"], row["dir"], st[5], row["codes"], now, fid, mv,
                         side, off.get("offer_id"), off.get("offer_revision"), off.get("offer_observed_at"),
                         off.get("variant"), ",".join((usual_evs.get(k) or ((), None))[0]) or None,
                         (usual_evs.get(k) or ((), None))[1], off.get("sides_available"),
                         (cats.get(k) or (None, None))[0], (cats.get(k) or (None, None))[1]))
        if rows or fc_rows:
            with lcon:
                if rows:
                    lcon.executemany("INSERT INTO side (version, sport, key, event, start, platform, player_id, stat, scope, "
                                     "line, usual, n, gap, dir, explained, codes, at, forecast_id, model_version, model_side, "
                                     "offer_id, offer_revision, offer_observed_at, variant, usual_events, usual_through, "
                                     "sides_available, line_category, category_reason) VALUES "
                                     "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
                if fc_rows and (lcon.execute("SELECT MAX(id) FROM side_fc").fetchone()[0] or 0) < MISS_MAX_ROWS:
                    lcon.executemany("INSERT INTO side_fc (sport, key, event, line, forecast_id, model_version, model_side, "
                                     "forecast_at, for_revision, offer_id, offer_revision, offer_observed_at, at) "
                                     "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", fc_rows)
        return len(rows)
    finally:
        lcon.close()


def write_coverage(league, counts, now):
    """Admin coverage of one board pass: appended when the counts differ from the sport's latest coverage row."""
    lcon = connect()
    try:
        body = json.dumps(counts, sort_keys=True, separators=(",", ":"))
        last = lcon.execute("SELECT counts FROM coverage WHERE sport = ? ORDER BY id DESC LIMIT 1", (league,)).fetchone()
        if last and last[0] == body:
            return 0
        if (lcon.execute("SELECT MAX(id) FROM coverage").fetchone()[0] or 0) >= MISS_MAX_ROWS:
            return 0
        with lcon:
            lcon.execute("INSERT INTO coverage (sport, at, counts) VALUES (?,?,?)", (league, now, body))
        return 1
    finally:
        lcon.close()


# ------------------------------------------------------------------------------------------------ closing comparison
def toward(side, movement):
    """Movement of the line after the grade in the direction of the ORIGINAL side. movement = closing - line at grade.
    Over: a closing line ABOVE the graded line means the market moved toward Over -> +movement. Under: a closing line BELOW
    the graded line means the market moved toward Under -> -movement. 0 = the line did not move (a real, available 0)."""
    if side == "over":
        return movement + 0.0
    if side == "under":
        return -movement + 0.0                          # + 0.0: an unmoved Under line is 0.0, never -0.0
    return None


def _ts(s):
    return line_moves._ts(s)


def cmp_exclusion(elig, eid, start, platform, offer_id):
    """lc-4 (owner item 3): the el-1 reason this comparison unit is excluded (CMP_EXCL code), or None when its game and line
    are eligible - the SAME rule as the usual line's prior games (eligible_filter): game final with its ESPN start before
    now and equal to the start the closings were read against; line not void; player not did-not-play. No el-1 row for
    the game = not_checked (excluded until checked)."""
    why = eligible_filter(elig)({"event": eid, "start": start, "platform": platform or "", "offer_id": offer_id or ""})
    return None if why is None else CMP_EXCL.get(why, why)


def graded_category(scon, r):
    """lc-6: (category, reason, evidence dict) of the graded quote of a side row - from the row's own sides_available
    (recorded from the board quote at that pass), else (scon given) from the quote's OWN stored offer revision
    (offer_id + offer_revision); never assumed."""
    cat, why = line_category(r.get("platform"), r.get("variant"), r.get("sides_available"),
                             r.get("offer_observed_at") or r.get("at"))
    if cat != UNVERIFIED or scon is None or not r.get("offer_id") or r.get("offer_revision") is None:
        return cat, why, {"source": "side_row"}
    row = scon.execute("SELECT rid, known_at FROM records_all WHERE kind = 'offer' AND source = ? AND source_key = ? AND "
                       "revision = ? LIMIT 1", (r.get("platform"), r["offer_id"], int(r["offer_revision"]))).fetchone()
    if row is None:
        return UNVERIFIED, "revision_not_found", {"source": "offer_revision"}
    d = _payload(scon, row["rid"])
    if not isinstance(d, dict) or not isinstance(d.get("sides"), (list, tuple)):
        return UNVERIFIED, "no_side_information" if isinstance(d, dict) else "payload_unreadable", \
            {"source": "offer_revision", "rid": row["rid"]}
    cat, why = line_category(r.get("platform"), d.get("variant"), sides_available(d), row["known_at"])
    return cat, why, {"source": "offer_revision", "rid": row["rid"], "sides": sides_available(d)}


def compare_event(lcon, league, eid, real_start, skipped, now, elig=None, scon=None):
    """The closing comparison rows of one READ event (closings_done): for each logged line (sport, key, event, line) its
    LATEST side row graded before the event's real start (closings_done.start: a delayed game carries its new start), with
    the ORIGINAL side stored on that row, against the verified closing of the SAME offer (platform, offer id, event, player,
    stat, scope, standard variant) known at or before that start. Nothing recorded after the start is ever used. Status
    'available' (closing, movement, toward_side) or 'unavailable' with a reason (CMP_REASONS), or 'excluded' /
    no_original_side (the forecast revision had no side: kept out of every movement number, counted apart).
    lc-6 (owner 2026-11-30): an available unit also needs the SAME verified line category at grade (graded_category)
    and at close (closing_categories): a category that changed between them is 'excluded' / category_changed (never a
    movement), and a side availability that cannot be established at either end is 'excluded' / sides_unverified - an
    uncertain historical comparison, reported apart (its movement stays on the row for that report only)."""
    st = _ts(real_start)
    side = [dict(r) for r in lcon.execute("SELECT * FROM side WHERE sport = ? AND event = ? ORDER BY id LIMIT ?",
                                          (league, eid, CMP_ROWS_MAX))]
    latest, post = {}, {}
    for r in side:
        ident = (r["key"], float(r["line"]))
        if st is not None and _ts(r["at"]) is not None and _ts(r["at"]) < st:
            latest[ident] = r
        else:
            post[ident] = r
    closings = [dict(r) for r in lcon.execute("SELECT * FROM closings WHERE league = ? AND event_id = ?", (league, eid))]
    misses = [dict(r) for r in lcon.execute("SELECT * FROM closings_miss WHERE league = ? AND event_id = ?", (league, eid))]
    fcs = defaultdict(list)
    for r in lcon.execute("SELECT key, line, forecast_id, model_side, at FROM side_fc WHERE sport = ? AND event = ? ORDER BY id",
                          (league, eid)):
        if st is not None and _ts(r["at"]) is not None and _ts(r["at"]) < st:
            fcs[(r["key"], float(r["line"]))].append(r)
    out = []
    for ident in sorted(set(latest) | set(post)):
        r = latest.get(ident)
        cats_, cdet = None, None
        res = {"status": "unavailable", "reason": None, "detail": None, "closing": None, "closing_known_at": None,
               "closing_revision": None, "closing_offer_id": None, "movement": None, "toward_side": None}
        if r is None:
            r = post[ident]
            res["reason"] = "graded_after_lock"         # every row of this line was written at or after the real start
        elif r.get("model_side") not in ("over", "under"):
            res.update(status="excluded", reason="no_original_side")
        elif skipped:
            res.update(reason="no_closing", detail="event_skipped")
        else:
            same = [c for c in closings if c["platform"] == r["platform"] and c["player_id"] == r["player_id"]
                    and c["stat"] == r["stat"] and c["scope"] == r["scope"] and c["variant"] in CLOSING_VARIANTS]
            oid = r.get("offer_id")
            cand = [c for c in same if c["offer_id"] == oid] if oid else same
            if len(cand) == 1:
                c = cand[0]
                kt = _ts(c["known_at"])
                if kt is None or st is None or kt > st or (_ts(c["start"]) is not None and kt > _ts(c["start"])):
                    res["reason"] = "post_lock_only"
                else:
                    mv = round(float(c["line"]) - float(r["line"]), 4)
                    res.update(status="available", closing=float(c["line"]), closing_known_at=c["known_at"],
                               closing_revision=c["revision"], closing_offer_id=c["offer_id"], movement=mv,
                               toward_side=toward(r["model_side"], mv))
                    gcat = graded_category(scon, r)
                    ccat = closing_categories(lcon, [c])[c["id"]]
                    cats_ = (gcat[0], ccat[0])
                    cdet = {"grade": dict(gcat[2], category=gcat[0], reason=gcat[1]),
                            "close": {"source": ccat[2], "category": ccat[0], "reason": ccat[1], "closing_id": c["id"]}}
                    if UNVERIFIED in cats_:
                        res.update(status="excluded", reason="sides_unverified",
                                   detail="grade" if gcat[0] == UNVERIFIED and ccat[0] != UNVERIFIED
                                   else "close" if gcat[0] != UNVERIFIED else "grade_and_close")
                    elif gcat[0] != ccat[0]:
                        res.update(status="excluded", reason="category_changed", detail=f"{gcat[0]} -> {ccat[0]}")
            elif len(cand) > 1:
                res.update(reason="ambiguous", detail=f"{len(cand)} standard closings for this key")
            else:
                ms = [m for m in misses if m["platform"] == r["platform"] and (m["offer_id"] == oid if oid else (
                    m["player_id"] == r["player_id"] and m["stat"] == r["stat"] and m["scope"] == r["scope"]))]
                why = {m["reason"] for m in ms}
                res["reason"] = ("post_lock_only" if "post_lock_only" in why else "variant_unknown" if "variant_unknown" in why
                                 else "alternate_only" if why == {"alternate"} else "no_closing")
                if res["reason"] == "no_closing":
                    res["detail"] = ("closing_uncertain" if "uncertain" in why else "other_offer_only" if same
                                     else "no_offer_read")
        hist = fcs.get(ident) or []
        sides = sorted({h["model_side"] for h in hist if h["model_side"]})
        base_status, base_reason = res["status"], res["reason"]
        if cats_ is None and r.get("model_side") in ("over", "under"):
            g0 = line_category(r.get("platform"), r.get("variant"), r.get("sides_available"), r.get("offer_observed_at") or r.get("at"))
            cats_, cdet = (g0[0], None), {"grade": {"source": "side_row", "category": g0[0], "reason": g0[1]}}
        if elig is not None:                            # lc-4: el-1 exclusion first (did_not_play, void_settlement, ...)
            ex = cmp_exclusion(elig, eid, real_start, r.get("platform"), r.get("offer_id"))
            if ex:
                res.update(status="excluded", reason=ex, detail=f"el-1 {ELIG_RULE}; comparison without it: {base_status}"
                           + (f"/{base_reason}" if base_reason else ""))
        out.append((CMP_RULE, r["id"], league, r["key"], eid, r.get("platform"), r.get("player_id"), r.get("stat"),
                    r.get("scope"), float(r["line"]), real_start, r["at"], r.get("forecast_id"), r.get("model_version"),
                    r.get("model_side"), r.get("offer_id"), r.get("offer_revision"), r.get("offer_observed_at"), r["dir"],
                    r["explained"], r["codes"], res["status"], res["reason"], res["detail"], res["closing"],
                    res["closing_known_at"], res["closing_revision"], res["closing_offer_id"], res["movement"],
                    res["toward_side"], len({h["forecast_id"] for h in hist if h["forecast_id"]}), ",".join(sides), now,
                    base_status, base_reason, (cats_ or (None, None))[0], (cats_ or (None, None))[1],
                    json.dumps(cdet, sort_keys=True) if cdet else None, r.get("usual")))
    return out


CMP_COLS = ("rule, side_id, sport, key, event, platform, player_id, stat, scope, line, start, graded_at, forecast_id, "
            "model_version, model_side, offer_id, offer_revision, offer_observed_at, dir, explained, codes, status, reason, "
            "detail, closing, closing_known_at, closing_revision, closing_offer_id, movement, toward_side, fc_revisions, "
            "fc_sides, computed_at, base_status, base_reason, grade_category, close_category, category_detail, usual")
CMP_NCOLS = CMP_COLS.count(",") + 1


def compare_done(lcon, league, now, deadline=None, max_events=CMP_EVENTS_PER_PASS, scon=None):
    """Worker step (inside fill, own store only): the closing comparison of the READ events (closings_done) that have side
    rows and no comparison under CMP_RULE yet, newest first, at most max_events per pass and stopping at the deadline. Each
    event is written once in one transaction (INSERT OR IGNORE per (side row, rule)): frozen afterwards. -> events done.
    lc-4: rule lc-2 applies el-1 to every unit (cmp_exclusion; excluded units keep their reason, and base_status /
    base_reason say what the comparison was without it); scon given: the game's el-1 rows are refreshed first (check_event,
    3 indexed reads). An event whose one-time one-sided re-read (reread_one_sided) has not reached it yet waits. lc-1
    rows are never touched."""
    if (lcon.execute("SELECT MAX(id) FROM closing_cmp").fetchone()[0] or 0) >= MISS_MAX_ROWS:
        return 0
    rr, rr_done = _reread_cursor(lcon, league)
    todo = lcon.execute(
        "SELECT d.event_id, d.start, d.skipped FROM closings_done d WHERE d.league = ? AND EXISTS (SELECT 1 FROM side s "
        "WHERE s.sport = d.league AND s.event = d.event_id) AND NOT EXISTS (SELECT 1 FROM closing_cmp c WHERE c.rule = ? "
        "AND c.sport = d.league AND c.event = d.event_id) AND (? OR NOT EXISTS (SELECT 1 FROM closings_miss m WHERE "
        "m.league = d.league AND m.event_id = d.event_id AND m.id > ? AND m.reason = 'alternate' AND m.variant IN "
        "('balanced', 'one_sided', 'standard'))) ORDER BY d.start DESC LIMIT ?",
        (league, CMP_RULE, 1 if rr_done else 0, rr, max_events)).fetchall()
    n = 0
    for eid, start, skipped in todo:
        if deadline is not None and time.time() > deadline:
            break
        seen, c, n_el, rd = None, {}, 0, {}
        if scon is not None:
            try:
                seen = _max_rid(scon)
                n_el = check_event(scon, lcon, league, eid, now, closings_start=start, counts=c, reads=rd)
            except sqlite3.OperationalError as ex:      # interrupted: compare it next pass, with its el-1 rows fresh
                if "interrupt" not in str(ex).lower():
                    raise
                break
        if scon is not None:                            # lc-6: the side availability of this game's closings first
            try:
                est = establish_sides(scon, lcon, league, lcon.execute(
                    "SELECT * FROM closings WHERE league = ? AND event_id = ? ORDER BY id", (league, eid)).fetchall(),
                    now, deadline)
            except sqlite3.OperationalError as ex:
                if "interrupt" not in str(ex).lower():
                    raise
                break
            if est["stopped"]:
                break                                   # compared next pass, once every closing of it was read
        elig = _latest_elig(lcon, league, [eid])
        try:
            rows = compare_event(lcon, league, eid, start, bool(skipped), now, elig=elig, scon=scon)
        except sqlite3.OperationalError as ex:          # interrupted inside a graded revision read: next pass
            if "interrupt" not in str(ex).lower():
                raise
            break
        if rows:
            with lcon:
                lcon.executemany(f"INSERT OR IGNORE INTO closing_cmp ({CMP_COLS}) VALUES ({','.join('?' * CMP_NCOLS)})", rows)
        if scon is not None:                            # lc-5: each unit's actual result as read now (insert-on-change)
            try:
                res = record_results(scon, lcon, league, eid, now, reads=rd)
            except sqlite3.OperationalError as ex:      # interrupted: the reconciliation records it on a later pass
                if "interrupt" not in str(ex).lower():
                    raise
                res = None
            if res is not None:
                _log_check(lcon, league, eid, "compare", seen, n_el, c, res, now)
        n += 1
    return n


def _cmp_state(row, ov):
    """The effective (excluded 0/1, reason) of one lc-2 unit: its latest cmp_excl row when one exists, else the row's own."""
    if ov is not None:
        return ov["excluded"], ov["reason"]
    if row["status"] == "excluded" and row["reason"] in CMP_EXCL_REASONS:
        return 1, row["reason"]
    return 0, None


def _latest_cmp_excl(lcon, side_ids):
    out = {}
    ids = sorted(set(side_ids))
    for i in range(0, len(ids), 400):
        part = ids[i:i + 400]
        for r in lcon.execute(f"SELECT * FROM cmp_excl WHERE rule = ? AND side_id IN ({','.join('?' * len(part))}) ORDER BY id",
                              (CMP_RULE, *part)):
            out[r["side_id"]] = r
    return out


def re_exclude(lcon, league, eids, now):
    """lc-4: after el-1 rows of these games were appended, each lc-2 unit of theirs whose exclusion now differs from its
    effective state gets a cmp_excl row (insert-on-change). The closing_cmp rows are never changed. -> rows appended."""
    if "cmp_excl" not in {r[0] for r in lcon.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}:
        return 0
    eids = sorted(set(eids))
    units = []
    for i in range(0, len(eids), 400):
        part = eids[i:i + 400]
        units += [dict(r) for r in lcon.execute(
            f"SELECT side_id, sport, event, start, platform, offer_id, status, reason FROM closing_cmp WHERE rule = ? AND "
            f"sport = ? AND event IN ({','.join('?' * len(part))}) LIMIT ?", (CMP_RULE, league, *part, CMP_ROWS_MAX))]
    if not units:
        return 0
    elig = _latest_elig(lcon, league, {u["event"] for u in units})
    ov = _latest_cmp_excl(lcon, [u["side_id"] for u in units])
    rows = []
    for u in units:
        ex = cmp_exclusion(elig, u["event"], u["start"], u["platform"], u["offer_id"])
        new = (1, ex) if ex else (0, None)
        if new != _cmp_state(u, ov.get(u["side_id"])):
            rows.append((CMP_RULE, u["side_id"], league, u["event"], new[0], new[1], f"el-1 {ELIG_RULE} change", now))
    if rows and (lcon.execute("SELECT MAX(id) FROM cmp_excl").fetchone()[0] or 0) < MISS_MAX_ROWS:
        lcon.executemany("INSERT INTO cmp_excl (rule, side_id, sport, event, excluded, reason, detail, at) VALUES "
                         "(?,?,?,?,?,?,?,?)", rows)
        return len(rows)
    return 0


def _stats(xs):
    xs = [x for x in xs if _num(x)]
    if not xs:
        return {"n": 0, "mean": None, "median": None, "toward": 0, "zero": 0, "away": 0}
    return {"n": len(xs), "mean": round(sum(xs) / len(xs), 4), "median": round(median(xs), 4),
            "toward": sum(1 for x in xs if x > 0), "zero": sum(1 for x in xs if x == 0), "away": sum(1 for x in xs if x < 0)}


def closing_summary(lcon, since, now, latest_rows, done):
    """Admin aggregate of the frozen comparison rows (CMP_RULE, events that started since `since`) plus the logged lines
    whose comparison does not exist yet: event_not_started (start after now) and pending_fill (started, closings not read
    yet). Per sport: available / unavailable by reason / excluded, toward_side mean / median with n, by dir x explained."""
    out = {"label": CMP_LABEL, "rule": CMP_RULE,
           "definition": "movement = closing line - line at grade (same platform, offer id, event, player, stat, period, "
                         "standard line; closing known at or before the real start); toward_side = movement for an Over, "
                         "-movement for an Under (positive = the line moved the way of the original side). Unavailable "
                         "lines are never counted as 0. This is a description of line movement, not a measure of returns.",
           "sports": {}}
    if "closing_cmp" not in {r[0] for r in lcon.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}:
        return out
    out["exclusion"] = ("a unit whose game or line is not el-1 eligible (the usual line's own rule: did_not_play, "
                        "void_settlement, not_final, start_changed, postponed, cancelled, suspended, not_checked ...) is "
                        "excluded by that reason and never counted in movement; lc-6: so is a unit whose line category "
                        "changed between grade and close (category_changed) or whose side availability cannot be "
                        "established at either end (sides_unverified: reported apart as uncertain_historical); the "
                        "earlier lc-1 / lc-2 rows are kept as written (older_rules)")
    per = {}

    def sp(s):
        return per.setdefault(s, {"available": 0, "unavailable": {r: 0 for r in CMP_REASONS}, "excluded_no_original_side": 0,
                                  "excluded": {r: 0 for r in CMP_EXCL_REASONS + CMP_IDENT_REASONS},
                                  "event_not_started": 0, "pending_fill": 0, "unavailable_detail": {}, "by_platform": {},
                                  "_all": [], "_cell": defaultdict(list),
                                  "_side": defaultdict(list), "_unc": [], "_unc_pl": defaultdict(list),
                                  "category_changed_detail": {}})
    tables = {r[0] for r in lcon.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    cols = _cols(lcon, "closing_cmp")
    sel = "side_id, sport, platform, status, reason, detail, dir, explained, model_side, toward_side" + (
        ", base_status, base_reason" if "base_status" in cols else "") + (", usual" if "usual" in cols else "")
    rows = [dict(r) for r in lcon.execute(f"SELECT {sel} FROM closing_cmp WHERE rule = ? AND start >= ? LIMIT 500000",
                                          (CMP_RULE, since))]
    ov = _latest_cmp_excl(lcon, [r["side_id"] for r in rows]) if "cmp_excl" in tables else {}
    out["older_rules"] = {t: lcon.execute("SELECT COUNT(*) FROM closing_cmp WHERE rule = ? AND start >= ?", (t, since)).fetchone()[0]
                          for t in CMP_OLD_RULES}
    for r in rows:
        # lc-4: the effective el-1 state (a later cmp_excl row wins); an excluded unit is counted by its reason only
        exc, why = _cmp_state(r, ov.get(r["side_id"]))
        if exc:
            r = dict(r, status="excluded", reason=why)
        elif r["status"] == "excluded" and r["reason"] in CMP_EXCL_REASONS:
            r = dict(r, status=r.get("base_status") or "unavailable", reason=r.get("base_reason"))
        d = sp(r["sport"])
        pl = d["by_platform"].setdefault(r["platform"] or "", {"available": 0, "unavailable": 0, "excluded": 0,
                                                                "_t": []})
        pl[r["status"] if r["status"] in ("available", "excluded") else "unavailable"] += 1
        if r["status"] == "available":
            pl["_t"].append(r["toward_side"])
        elif r["status"] == "unavailable" and r["detail"]:
            d["unavailable_detail"][r["detail"]] = d["unavailable_detail"].get(r["detail"], 0) + 1
        if r["status"] == "available":
            d["available"] += 1
            d["_all"].append(r["toward_side"])
            nm = "no_usual" if "usual" in r and r["usual"] is None else "not_moved"     # lc-6: a withdrawn usual line
            cell = f"{r['dir'] or nm}|{'explained' if r['explained'] == 1 else 'unexplained' if r['dir'] else '-'}"
            d["_cell"][cell].append(r["toward_side"])
            d["_side"][r["model_side"]].append(r["toward_side"])
        elif r["status"] == "excluded":
            if r["reason"] in CMP_EXCL_REASONS + CMP_IDENT_REASONS:
                d["excluded"][r["reason"]] += 1
            else:
                d["excluded_no_original_side"] += 1
            if r["reason"] == "sides_unverified" and _num(r["toward_side"]):     # lc-6: uncertain, reported apart
                d["_unc"].append(r["toward_side"])
                d["_unc_pl"][r["platform"] or ""].append(r["toward_side"])
            elif r["reason"] == "category_changed":
                d["category_changed_detail"][r["detail"] or ""] = d["category_changed_detail"].get(r["detail"] or "", 0) + 1
        else:
            d["unavailable"][r["reason"] if r["reason"] in CMP_REASONS else "no_closing"] += 1
    for r in latest_rows:
        if (r["start"] or "") > now:
            sp(r["sport"])["event_not_started"] += 1
        elif r["event"] not in done.get(r["sport"], ()):
            sp(r["sport"])["pending_fill"] += 1
    for s, d in per.items():
        out["sports"][s] = {k: v for k, v in d.items() if not k.startswith("_")}
        out["sports"][s]["toward_side"] = _stats(d["_all"])
        out["sports"][s]["by_dir_explained"] = {c: _stats(v) for c, v in sorted(d["_cell"].items())}
        out["sports"][s]["by_original_side"] = {c: _stats(v) for c, v in sorted(d["_side"].items())}
        out["sports"][s]["by_platform"] = {p_: dict({k: v for k, v in x.items() if k != "_t"}, toward_side=_stats(x["_t"]))
                                           for p_, x in sorted(d["by_platform"].items())}
        # lc-6: verified comparisons (above: same verified category at grade and close) vs uncertain historical ones
        out["sports"][s]["verified_comparisons"] = {"units": d["available"], "toward_side": out["sports"][s]["toward_side"]}
        out["sports"][s]["uncertain_historical"] = {
            "label": "side availability not established at grade or close (preserved, never in the headline)",
            "units": d["excluded"]["sides_unverified"], "with_movement": len(d["_unc"]), "toward_side": _stats(d["_unc"]),
            "by_platform": {p_: _stats(v) for p_, v in sorted(d["_unc_pl"].items())}}
    return out


def coverage_summary(lcon, history=12):
    """Latest board-pass coverage per sport plus the last `history` coverage rows (admin only)."""
    out = {}
    if "coverage" not in {r[0] for r in lcon.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}:
        return out
    for sport in ("nba", "nfl"):
        rows = lcon.execute("SELECT at, counts FROM coverage WHERE sport = ? ORDER BY id DESC LIMIT ?",
                            (sport, int(history))).fetchall()
        if rows:
            out[sport] = {"latest": dict(json.loads(rows[0]["counts"]), at=rows[0]["at"]),
                          "history": [dict(json.loads(r["counts"]), at=r["at"]) for r in rows[1:]]}
            out[sport]["status"] = coverage_status(lcon, sport, out[sport]["latest"])
    return out


def coverage_status(lcon, league, latest):
    """lc-4: the plain status of a sport's card baselines from its latest coverage row (counts, never a quality claim):
    no qualifying line yet -> "backfill advancing; no qualifying card baselines yet" (or "backfill complete; ..." once the
    back cursor reached the lookback)."""
    q = latest.get("with_usual") or 0
    b = None
    if "fill_cursor" in {r[0] for r in lcon.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}:
        b = _cursor(lcon, league, "back")
    back_done = bool(b and b[2])
    if q:
        return f"{q} standard lines with a usual line (3+ distinct eligible prior games)" + (
            "" if back_done else "; backfill advancing")
    return ("backfill complete" if back_done else "backfill advancing") + "; no qualifying card baselines yet"


# ------------------------------------------------------------------------------------------------------------- admin
LATEST_SQL = ("WITH latest AS (SELECT MAX(id) AS id FROM side WHERE sport IN ('nba', 'nfl') AND "
              "start >= ? GROUP BY sport, key, event, line) SELECT s.* FROM side s JOIN latest ON latest.id = s.id")


USUAL_LABEL = "current line vs prior games' closing lines"
USUAL_DEFINITION = ("usual line = the mean of the last 10 prior games' closing standard lines of the same key (platform, "
                    "player, stat, period; current event excluded; at least 3 eligible prior games, el-1), computed by the "
                    "board pass at `usual_as_of` for the line offered then (`current_line`). It describes the current line "
                    "against earlier games; it says nothing about how this event's line closed (that is closing_comparison).")
CMP_COMPARES = ("this pick's original line at grade (`line_at_grade`, graded at `graded_at`, original side `original_side`) "
                "vs this event's closing line (`closing_line`, known at `closing_known_at`)")


def _usual_row(r):
    """One latest side row in the usual-line vocabulary (admin): its own field names and timestamps."""
    def g(k):
        return r[k] if k in r.keys() else None
    ev = g("usual_events")
    return {"sport": g("sport"), "key": g("key"), "event": g("event"), "event_start": g("start"), "platform": g("platform"),
            "player_id": g("player_id"), "stat": g("stat"), "scope": g("scope"), "current_line": g("line"),
            "usual_line": g("usual"), "prior_events_n": g("n"), "prior_events": ev.split(",") if ev else None,
            "prior_through_start": g("usual_through"), "gap": g("gap"), "dir": g("dir"), "usual_as_of": g("at"),
            "forecast_id": g("forecast_id"), "model_version": g("model_version"), "offer_id": g("offer_id"),
            "offer_revision": g("offer_revision"), "offer_observed_at": g("offer_observed_at"),
            "variant": g("variant"), "sides_available": g("sides_available")}     # lc-5: the line's own identity


def admin_summary(limit=50, days=30, event=None):
    """Bounded read for /api/sports/admin/line_usual over the lines of games that started in the last `days` (or later).
    Two comparisons, kept apart (lc-3, owner item 5) - each with its own label, field names and timestamps:
      usual_line          "current line vs prior games' closing lines": per sport the LATEST side row per (sport, key, event,
                          line) - lines, moved, explained / unexplained, the unexplained rate, the reason-code counts, the
                          latest unexplained moved lines (at most `limit`: current_line, usual_line, prior_events_n,
                          prior_events, usual_as_of), the closings index per league (events done / skipped, el-1
                          eligibility counts, discovery cursors) and the board coverage per pass;
      closing_comparison  "this pick's original line at grade vs this event's closing line" (closing_summary: line movement
                          after the grade, relative to the original side; unavailable counted apart, never 0; `latest`:
                          line_at_grade, graded_at, original_side, closing_line, closing_known_at).
    Reasons are context (weight 0): no forecast revision records a contribution from any of them."""
    lcon = connect(read_only=True)
    if lcon is None:
        return {"version": VERSION, "on": enabled(), "db": False}
    try:
        now_dt = datetime.now(timezone.utc)
        since, now = _iso(now_dt - timedelta(days=days)), _iso(now_dt)
        u = {"label": USUAL_LABEL, "definition": USUAL_DEFINITION, "eligibility": ELIG_DEFINITION,
             "rule": "latest row per (sport, key, event, line)",
             "reasons_role": "context, weight 0 - no recorded contribution to any projection", "sports": {}, "closings": {}}
        out = {"version": VERSION, "on": enabled(), "db": True, "since": since, "usual_line": u}
        codes = defaultdict(lambda: defaultdict(int))
        unex, latest_rows = [], []
        for r in lcon.execute(LATEST_SQL, (since,)):
            latest_rows.append({"sport": r["sport"], "event": r["event"], "start": r["start"]})
            d = u["sports"].setdefault(r["sport"], {"lines": 0, "moved": 0, "explained": 0, "unexplained": 0, "withdrawn": 0})
            if r["usual"] is None:                      # lc-6: the line's usual line was withdrawn (no verified input)
                d["withdrawn"] += 1
                continue
            d["lines"] += 1
            if r["dir"] is None:
                continue
            d["moved"] += 1
            if r["explained"] == 1:
                d["explained"] += 1
            else:
                d["unexplained"] += 1
                unex.append(r)
            for c in (r["codes"] or "").split(","):
                if c:
                    codes[r["sport"]][c] += 1
        for sp, d in u["sports"].items():
            d["unexplained_rate"] = round(d["unexplained"] / d["moved"], 4) if d["moved"] else None
            d["codes"] = dict(codes.get(sp) or {})
        for r in lcon.execute("SELECT sport, COUNT(*) n, MIN(at) first, MAX(at) last FROM side WHERE "
                              "sport IN ('nba', 'nfl') AND start >= ? GROUP BY sport", (since,)):
            u["sports"].setdefault(r["sport"], {}).update(rows=r["n"], first_usual_as_of=r["first"], last_usual_as_of=r["last"])
        unex.sort(key=lambda r: r["id"], reverse=True)
        u["latest_unexplained"] = [_usual_row(r) for r in unex[:int(limit)]]
        for r in lcon.execute("SELECT league, COUNT(*) n, MIN(start) first, MAX(start) last FROM closings GROUP BY league"):
            u["closings"][r["league"]] = {"rows": r["n"], "first_start": r["first"], "last_start": r["last"]}
        done = defaultdict(set)
        for r in lcon.execute("SELECT league, event_id FROM closings_done WHERE start >= ?", (since,)):
            done[r["league"]].add(r["event_id"])
        for r in lcon.execute("SELECT league, COUNT(*) n, SUM(skipped) sk FROM closings_done GROUP BY league"):
            u["closings"].setdefault(r["league"], {}).update(events_done=r["n"], events_skipped=r["sk"] or 0)
        tables0 = {r[0] for r in lcon.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        for lg in ("nba", "nfl"):
            el = elig_counts(lcon, lg)
            if el:
                u["closings"].setdefault(lg, {})["eligibility"] = el
            cur = cursor_summary(lcon, lg)
            if cur:
                u["closings"].setdefault(lg, {})["discovery"] = cur
            rc = reconcile_summary(lcon, lg)               # lc-5: late settlement / box-score corrections
            if rc:
                u["closings"].setdefault(lg, {})["reconcile"] = rc
            rv = revisit_summary(lcon, lg)                 # lc-4: revisit queue + one-time one-sided re-read
            if rv:
                u["closings"].setdefault(lg, {})["revisit"] = rv
            if "fill_cursor" in tables0:
                rr, rr_done = _reread_cursor(lcon, lg)
                u["closings"].setdefault(lg, {})["one_sided_reread"] = {"through_miss_id": rr, "done": rr_done}
            sd = sides_summary(lcon, lg) if "closings" in tables0 else None    # lc-6: closings by line category
            if sd:
                u["closings"].setdefault(lg, {})["line_category"] = sd
            if "closings" in tables0 and "sides_available" in _cols(lcon, "closings"):
                u["closings"].setdefault(lg, {})["closings_by_sides"] = {
                    (r[0] if r[0] is not None else "not_recorded"): r[1] for r in lcon.execute(
                        "SELECT sides_available, COUNT(*) FROM closings WHERE league = ? GROUP BY sides_available", (lg,))}
        cmp_ = closing_summary(lcon, since, now, latest_rows, done)
        cmp_["compares"] = CMP_COMPARES
        out["closing_comparison"] = cmp_
        tables = {r[0] for r in lcon.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if cmp_["sports"] or latest_rows:
            cmp_ev = defaultdict(set)
            if "closing_cmp" in tables:
                for r in lcon.execute("SELECT DISTINCT sport, event FROM closing_cmp WHERE rule = ? AND start >= ?",
                                      (CMP_RULE, since)):
                    cmp_ev[r["sport"]].add(r["event"])
            for r in latest_rows:                       # read, not compared yet (the next fill pass compares them)
                if r["event"] in done.get(r["sport"], ()) and r["event"] not in cmp_ev.get(r["sport"], ()):
                    d = cmp_["sports"].setdefault(r["sport"], {})
                    d["pending_compare"] = d.get("pending_compare", 0) + 1
        cmp_["latest"] = [cmp_row(r) for r in lcon.execute(
            "SELECT * FROM closing_cmp WHERE rule = ? AND start >= ? AND status = 'available' ORDER BY id DESC LIMIT ?",
            (CMP_RULE, since, min(int(limit), 20)))] if "closing_cmp" in tables else []
        u["coverage"] = coverage_summary(lcon)
        u["identity_audit"] = identity_audit(lcon, now)     # lc-5: moved lines vs the closings behind them (admin only)
        cmp_["results"] = result_counts(lcon, since)       # lc-5: each unit's actual result as the worker read it
        cmp_["units"] = cmp_units(lcon, since, limit, event)
        return out
    finally:
        lcon.close()


GENERATION_TABLES = ("closings_elig", "cmp_excl", "cmp_result", "closings_sides")


def generation():
    """lc-6: the store's correction generation for the admin cache key - the newest row id of each append-only table a
    correction lands in (MAX(rowid): an index seek per table), or None without a store. Never raises."""
    try:
        lcon = connect(read_only=True)
    except sqlite3.Error:
        return None
    if lcon is None:
        return None
    try:
        have = {r[0] for r in lcon.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        return tuple(lcon.execute(f"SELECT MAX(rowid) FROM {t}").fetchone()[0] if t in have else None
                     for t in GENERATION_TABLES)
    except sqlite3.Error:
        return None
    finally:
        lcon.close()


def cmp_row(r):
    """One frozen closing comparison row in its own vocabulary (admin): line_at_grade / graded_at / original_side vs
    closing_line / closing_known_at - never the usual-line field names."""
    return {"sport": r["sport"], "event": r["event"], "event_start": r["start"], "platform": r["platform"],
            "player_id": r["player_id"], "stat": r["stat"], "scope": r["scope"], "offer_id": r["offer_id"],
            "line_at_grade": r["line"], "graded_at": r["graded_at"], "original_side": r["model_side"],
            "forecast_id": r["forecast_id"], "closing_line": r["closing"], "closing_known_at": r["closing_known_at"],
            "movement": r["movement"], "toward_side": r["toward_side"], "status": r["status"], "reason": r["reason"],
            "computed_at": r["computed_at"]}


def elig_counts(lcon, league):
    """el-1 counts of the league: events by latest eligibility (eligible / by reason) and closing lines excluded by reason."""
    if "closings_elig" not in {r[0] for r in lcon.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}:
        return None
    lat = _latest_elig(lcon, league)
    if not lat:
        return None
    ev, ln = defaultdict(int), defaultdict(int)
    for (eid, platform, oid), r in lat.items():
        if oid == "":
            ev["eligible" if r["eligible"] else r["reason"]] += 1
        elif not r["eligible"]:
            ln[r["reason"]] += 1
    return {"rule": ELIG_RULE, "events": dict(ev), "lines_excluded": dict(ln)}


def cursor_summary(lcon, league):
    """lc-3 discovery cursors of the league (latest row per cursor) and the events discovered."""
    if "fill_cursor" not in {r[0] for r in lcon.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}:
        return None
    out = {}
    for c in ("head", "back"):
        r = lcon.execute("SELECT known_at, rid, done, at FROM fill_cursor WHERE league = ? AND cursor = ? ORDER BY id DESC "
                         "LIMIT 1", (league, c)).fetchone()
        if r:
            out[c] = {"known_at": r["known_at"], "rid": r["rid"], "done": bool(r["done"]), "at": r["at"]}
    if out:
        out["events_discovered"] = lcon.execute("SELECT COUNT(DISTINCT event_id) FROM fill_events WHERE league = ?",
                                                (league,)).fetchone()[0]
    return out or None


def reconcile_summary(lcon, league, recent=5, examples=20):
    """lc-5: the late-correction reconciliation of the league (admin): both cursors, the last `recent` passes' counts, the
    re-checks logged per trigger (games checked, corrections found, rows appended) and the latest corrections with the age
    of the triggering revision relative to the game's start."""
    tables = {r[0] for r in lcon.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "elig_recon" not in tables:
        return None
    out = {"rule": "lc-5", "cursors": {}, "passes": [], "by_trigger": {}, "latest_corrections": []}
    for kind in RECON_KINDS:
        c = _cursor(lcon, league, f"recon_{kind}")
        if c:
            out["cursors"][kind] = {"known_at": c[0], "rid": c[1], "caught_up": bool(c[2])}
    for r in lcon.execute("SELECT at, counts FROM recon_pass WHERE league = ? ORDER BY id DESC LIMIT ?", (league, int(recent))):
        out["passes"].append(dict(json.loads(r["counts"]), at=r["at"]))
    for r in lcon.execute("SELECT trigger, COUNT(*) n, SUM(elig_rows) el, SUM(cmp_rows) cx, SUM(result_rows) rr, "
                          "SUM(result_changed) rc, SUM(CASE WHEN elig_rows > 0 OR cmp_rows > 0 OR result_changed > 0 THEN 1 "
                          "ELSE 0 END) corr FROM elig_recon WHERE league = ? GROUP BY trigger", (league,)):
        out["by_trigger"][r["trigger"]] = {"checks": r["n"], "corrections": r["corr"] or 0, "closings_elig_rows": r["el"] or 0,
                                           "cmp_excl_rows": r["cx"] or 0, "cmp_result_rows": r["rr"] or 0,
                                           "results_changed": r["rc"] or 0}
    for r in lcon.execute("SELECT e.*, d.start FROM elig_recon e LEFT JOIN closings_done d ON d.league = e.league AND "
                          "d.event_id = e.event_id WHERE e.league = ? AND e.trigger IN ('settlement', 'stat') AND "
                          "(e.elig_rows > 0 OR e.cmp_rows > 0 OR e.result_changed > 0) ORDER BY e.id DESC LIMIT ?",
                          (league, int(examples))):
        t, st = _ts(r["trigger_known_at"]), _ts(r["start"])
        out["latest_corrections"].append({
            "event": r["event_id"], "event_start": r["start"], "trigger": r["trigger"], "trigger_rid": r["trigger_rid"],
            "trigger_known_at": r["trigger_known_at"], "days_after_start": round((t - st) / 86400.0, 1) if t and st else None,
            "closings_elig_rows": r["elig_rows"], "cmp_excl_rows": r["cmp_rows"], "results_changed": r["result_changed"],
            "checked_at": r["at"]})
    return out


UNITS_MAX = 100


def cmp_units(lcon, since, limit=50, event=None):
    """lc-5 (owner item 3): the lc-2 comparison units one by one (every status, newest first, at most UNITS_MAX; or every
    unit of one `event`), each with what the orchestrator needs to verify it after the game: the saved closing line, the
    line at grade, the original side, the actual result the worker read (cmp_result: settlement revision + status, box
    value, outcome and status at the unit's own line, participation) with its earlier result rows, the el-1 exclusion
    (stored, effective, and every appended cmp_excl row) and the el-1 event / line rows behind it. Weight 0: a
    description of line movement, never a record."""
    tables = {r[0] for r in lcon.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "closing_cmp" not in tables:
        return []
    n = max(1, min(int(limit), UNITS_MAX))
    if event:
        rows = [dict(r) for r in lcon.execute("SELECT * FROM closing_cmp WHERE rule = ? AND event = ? ORDER BY id LIMIT ?",
                                              (CMP_RULE, str(event), CMP_ROWS_MAX))]
    else:
        rows = [dict(r) for r in lcon.execute("SELECT * FROM closing_cmp WHERE rule = ? AND start >= ? ORDER BY id DESC "
                                              "LIMIT ?", (CMP_RULE, since, n))]
    if not rows:
        return []
    ids = [r["side_id"] for r in rows]
    exs, res = defaultdict(list), defaultdict(list)
    for i in range(0, len(ids), 400):
        part = ids[i:i + 400]
        q = ",".join("?" * len(part))
        if "cmp_excl" in tables:
            for x in lcon.execute(f"SELECT * FROM cmp_excl WHERE rule = ? AND side_id IN ({q}) ORDER BY id", (CMP_RULE, *part)):
                exs[x["side_id"]].append({"excluded": x["excluded"], "reason": x["reason"], "detail": x["detail"], "at": x["at"]})
        if "cmp_result" in tables:
            for x in lcon.execute(f"SELECT * FROM cmp_result WHERE rule = ? AND side_id IN ({q}) ORDER BY id", (CMP_RULE, *part)):
                res[x["side_id"]].append(dict({f: x[f] for f in RESULT_FIELDS}, at=x["at"]))
    elig = {}
    for sp in {r["sport"] for r in rows}:
        elig.update({(sp,) + k: v for k, v in _latest_elig(lcon, sp, [r["event"] for r in rows if r["sport"] == sp]).items()})
    out = []
    for r in rows:
        d = cmp_row(r)
        ov = exs.get(r["side_id"])
        exc, why = _cmp_state(r, {"excluded": ov[-1]["excluded"], "reason": ov[-1]["reason"]} if ov else None)
        eff = ("excluded", why) if exc else ((r.get("base_status") or "unavailable", r.get("base_reason"))
                                             if r["status"] == "excluded" and r["reason"] in CMP_EXCL_REASONS
                                             else (r["status"], r["reason"]))
        ev = elig.get((r["sport"], r["event"], "", ""))
        ln = elig.get((r["sport"], r["event"], r["platform"] or "", r["offer_id"] or ""))
        d.update(side_id=r["side_id"], line_type=None, base_status=r.get("base_status"), base_reason=r.get("base_reason"),
                 detail=r["detail"], effective_status=eff[0], effective_reason=eff[1], exclusion_corrections=ov or [],
                 result=(res.get(r["side_id"]) or [None])[-1], result_history=(res.get(r["side_id"]) or [])[:-1][-5:],
                 el1_event={"eligible": ev["eligible"], "reason": ev["reason"], "status": ev["event_status"],
                            "real_start": ev["real_start"], "checked_at": ev["checked_at"]} if ev else None,
                 el1_line={"eligible": ln["eligible"], "reason": ln["reason"], "evidence": json.loads(ln["evidence"])
                           if ln["evidence"] else None, "checked_at": ln["checked_at"]} if ln else None)
        d.pop("line_type")
        out.append(d)
    return out


def result_counts(lcon, since):
    """lc-5: per sport, the lc-2 units (games since `since`) by recorded result: with a settlement, without one, with no
    result row yet, and how many units have more than one result row (a later settlement correction)."""
    tables = {r[0] for r in lcon.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "cmp_result" not in tables or "closing_cmp" not in tables:
        return {}
    out = {}
    for r in lcon.execute(
            "WITH u AS (SELECT c.sport, c.side_id, (SELECT COUNT(*) FROM cmp_result x WHERE x.rule = c.rule AND x.side_id = "
            "c.side_id) n, (SELECT x.reason FROM cmp_result x WHERE x.rule = c.rule AND x.side_id = c.side_id ORDER BY x.id "
            "DESC LIMIT 1) why FROM closing_cmp c WHERE c.rule = ? AND c.start >= ? LIMIT 500000) SELECT sport, "
            "SUM(n = 0) none_, SUM(n > 0 AND (why IS NULL OR why != 'no_settlement')) settled, SUM(why = 'no_settlement') "
            "unsettled, SUM(n > 1) corrected FROM u GROUP BY sport", (CMP_RULE, since)):
        out[r["sport"]] = {"with_settlement": r["settled"] or 0, "no_settlement": r["unsettled"] or 0,
                           "not_recorded_yet": r["none_"] or 0, "result_corrected": r["corrected"] or 0}
    return out


IDENT_AUDIT_MAX = 400                           # moved lines audited per sport per admin read (bounded, cached 300 s)


def _one_side(r):
    """One-sided standard line (lc-4): stored one_sided, or sides_available naming one side."""
    sa = r.get("sides_available")
    return r.get("variant") == "one_sided" or sa in ("over", "under")


def _sides_unverified(r, cats=None):
    """lc-6 (owner 2026-11-30): a closing whose side availability cannot be established (closing_categories: its own
    columns, else its appended closings_sides evidence). A NULL recorded before lc-4 is unverified on EVERY platform
    until its own stored revision establishes it - never inferred from the filter that admitted it (the earlier review
    treated pre-lc-4 Underdog rows as two-sided because the old gate required both sides; that inference is gone)."""
    if cats is not None and r.get("id") in cats:
        return cats[r["id"]][0] == UNVERIFIED
    return row_category(r)[0] == UNVERIFIED


def identity_audit(lcon, now, max_lines=IDENT_AUDIT_MAX, examples=8):
    """lc-5 (owner 2026-11-30): do the moved lines compare like with like? For the CURRENT lines (latest side row per
    (sport, key, event) of games not started yet), per moved line: its own identity (platform, player id, stat, period,
    stored variant, sides offered) against every closing behind its usual line (the side row's usual_events, read from
    the closings index by the same key) - counts of any prior whose platform / player / stat / period differs, whose offer
    id belongs to another platform, whose stored variant is not a standard pick'em line (alternate / goblin / demon /
    ladder never are), one-sided priors, games with more than one closing of the key, prior games with no closing row,
    and whether the usual line recomputed from those rows equals the stored one. The same player's other identities in
    those games (other stats / periods / platforms) are counted to show they exist and were kept apart. two_sided_only:
    the same moved lines recomputed now with one-sided lines left out on both sides, and PrizePicks closings recorded
    before lc-4 left out as unverified (_sides_unverified; checks.prior_sides_unverified) (display only - lc-4 counts them by
    owner decision; nothing here changes the board). drivers: per (platform, stat, period) the lines, moved, and for moved
    lines the median relative gap and the share whose current line is inside the prior closings' own range."""
    if "side" not in {r[0] for r in lcon.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}:
        return {}
    out = {}
    for sport in ("nba", "nfl"):
        rows = [dict(r) for r in lcon.execute(
            "WITH latest AS (SELECT MAX(id) AS id FROM side WHERE sport = ? AND start > ? GROUP BY key, event) "
            "SELECT s.* FROM side s JOIN latest ON latest.id = s.id ORDER BY s.id DESC", (sport, now))]
        if not rows:
            continue
        a = {"rule": "latest side row per (key, event) of games not started", "lines": len(rows), "moved": 0,
             "audited": 0, "by_platform": {},
             "withdrawn": 0,
             "checks": {k: 0 for k in ("key_mismatch", "offer_platform_mismatch", "prior_variant_not_standard",
                                       "current_variant_not_standard", "current_one_sided", "lines_with_one_sided_prior",
                                       "one_sided_priors", "prior_closings", "multi_closing_games", "missing_prior_games",
                                       "prior_sides_not_recorded", "prior_sides_unverified", "prior_category_mismatch",
                                       "current_sides_unverified", "usual_recomputed_equal", "usual_recomputed_differs",
                                       "other_identities_same_games")},
             # lc-6: the same moved lines recomputed now under the verified same-category rule (the board's own rule since
             # lc-6; a row logged before it may still carry an lc-4 usual line until its line's next board pass)
             "verified_same_category": {"still_moved_same_dir": 0, "not_moved": 0, "fewer_than_3": 0,
                                        "current_unverified": 0, "lines_with_unverified_prior": 0,
                                        "lines_with_category_mismatch_prior": 0},
             "drivers": {}, "examples": [], "mismatch_examples": []}
        for r in rows:
            if r["usual"] is None:                          # lc-6: a withdrawn usual line (no block on the card now)
                a["withdrawn"] += 1
                continue
            pl = a["by_platform"].setdefault(r["platform"] or "", {"lines": 0, "moved": 0, "verified_still_moved": 0})
            pl["lines"] += 1
            dk = f"{r['platform']}|{r['stat']}|{r['scope']}"
            dv = a["drivers"].setdefault(dk, {"lines": 0, "moved": 0, "above": 0, "below": 0, "_gap": [], "_inside": 0})
            dv["lines"] += 1
            if r["dir"] is None:
                continue
            a["moved"] += 1
            pl["moved"] += 1
            dv["moved"] += 1
            dv[r["dir"]] = dv.get(r["dir"], 0) + 1
            if r["usual"]:
                dv["_gap"].append(abs((r["line"] - r["usual"]) / max(abs(r["usual"]), 1.0)))
            if a["audited"] >= max_lines:
                continue
            a["audited"] += 1
            evs = [e for e in (r.get("usual_events") or "").split(",") if e]
            raw = [dict(c) for c in lcon.execute(
                "SELECT * FROM closings WHERE player_id = ? AND stat = ? AND scope = ? AND platform = ? AND start < ? "
                "ORDER BY start DESC LIMIT ?", (r["player_id"], r["stat"], r["scope"], r["platform"], r["at"], PRIOR_READ))]
            used = [c for c in raw if c["event_id"] in set(evs)]
            cats = closing_categories(lcon, raw)
            cur = ((r["line_category"], r["category_reason"]) if r.get("line_category") else
                   line_category(r["platform"], r.get("variant"), r.get("sides_available"), r.get("offer_observed_at") or r["at"]))
            a["checks"]["current_sides_unverified"] += cur[0] == UNVERIFIED
            mism = []
            for c in used:
                if (c["platform"], c["player_id"], c["stat"], c["scope"]) != (r["platform"], r["player_id"], r["stat"], r["scope"]):
                    a["checks"]["key_mismatch"] += 1
                    mism.append(("key", c))
                pre = {"prizepicks": "pp:", "underdog": "ud:"}.get(c["platform"])
                if pre and not str(c["offer_id"]).startswith(pre):
                    a["checks"]["offer_platform_mismatch"] += 1
                    mism.append(("offer_platform", c))
                if c["variant"] not in CLOSING_VARIANTS:
                    a["checks"]["prior_variant_not_standard"] += 1
                    mism.append(("variant", c))
            a["checks"]["prior_closings"] += len(used)
            if r.get("variant") is not None and r["variant"] not in CLOSING_VARIANTS:
                a["checks"]["current_variant_not_standard"] += 1
            one_cur = _one_side(r)
            a["checks"]["current_one_sided"] += one_cur
            n1 = sum(1 for c in used if _one_side(c))
            a["checks"]["one_sided_priors"] += n1
            a["checks"]["prior_sides_not_recorded"] += sum(1 for c in used if c.get("sides_available") is None)
            nu = sum(1 for c in used if _sides_unverified(c, cats))
            a["checks"]["prior_sides_unverified"] += nu
            nm = sum(1 for c in used if cats[c["id"]][0] not in (UNVERIFIED, cur[0]))
            a["checks"]["prior_category_mismatch"] += nm
            a["checks"]["lines_with_one_sided_prior"] += n1 > 0
            per = defaultdict(list)
            for c in used:
                per[c["event_id"]].append(c)
            a["checks"]["multi_closing_games"] += sum(1 for v in per.values() if len(v) > 1)
            a["checks"]["missing_prior_games"] += sum(1 for e in evs if e not in per)
            # the board's own input path (prior_rows: el-1 filter, one-sided row dropped when its game has a two-sided
            # one) restricted to the side row's usual_events, recomputed now
            el = eligible_filter(_latest_elig(lcon, sport, {c["event_id"] for c in raw}))
            ps = prior_sets(lcon, r["player_id"], r["stat"], r["scope"], r["platform"], r["at"], cur[0], el, cats)
            pri = [p_ for p_ in ps["legacy" if not r.get("line_category") else "verified"] if p_["event"] in set(evs)]
            u0 = line_usual.usual(pri, current_event=r["event"], now=r["at"])
            eq = bool(u0) and r["usual"] is not None and abs(u0["usual"] - float(r["usual"])) < 0.011
            a["checks"]["usual_recomputed_equal" if eq else "usual_recomputed_differs"] += 1
            if evs:
                a["checks"]["other_identities_same_games"] += lcon.execute(
                    f"SELECT COUNT(*) FROM closings WHERE player_id = ? AND event_id IN ({','.join('?' * len(evs))}) AND NOT "
                    f"(stat = ? AND scope = ? AND platform = ?)", (r["player_id"], *evs, r["stat"], r["scope"],
                                                                     r["platform"])).fetchone()[0]
            lines_ = [float(c["line"]) for c in used]
            if lines_ and min(lines_) <= r["line"] <= max(lines_):
                dv["_inside"] += 1
            # lc-6: the verified same-category rule now (the key's eligible closings of the current line's category)
            vs = a["verified_same_category"]
            vs["lines_with_unverified_prior"] += nu > 0
            vs["lines_with_category_mismatch_prior"] += nm > 0
            if cur[0] == UNVERIFIED:
                vs["current_unverified"] += 1
            else:
                u2 = line_usual.usual(ps["verified"], current_event=r["event"], now=r["at"])
                if not u2:
                    vs["fewer_than_3"] += 1
                elif line_usual.moved(r["line"], u2) == r["dir"]:
                    vs["still_moved_same_dir"] += 1
                    pl["verified_still_moved"] += 1
                else:
                    vs["not_moved"] += 1
            ident = {"platform": r["platform"], "player_id": r["player_id"], "stat": r["stat"], "scope": r["scope"],
                     "variant": r.get("variant"), "sides": r.get("sides_available"), "offer_id": r.get("offer_id"),
                     "line": r["line"], "usual": r["usual"], "dir": r["dir"], "event": r["event"],
                     "category": cur[0], "category_reason": cur[1],
                     "priors": [{"event": c["event_id"], "platform": c["platform"], "player_id": c["player_id"],
                                 "stat": c["stat"], "scope": c["scope"], "variant": c["variant"],
                                 "sides": c.get("sides_available"), "category": cats[c["id"]][0],
                                 "category_reason": cats[c["id"]][1], "offer_id": c["offer_id"], "line": c["line"],
                                 "start": c["start"]} for c in used]}
            if mism and len(a["mismatch_examples"]) < examples:
                a["mismatch_examples"].append(dict(ident, mismatch=sorted({m[0] for m in mism})))
            if len(a["examples"]) < examples and (sport == "nfl" or len(a["examples"]) < 3):
                a["examples"].append(ident)
        for dv in a["drivers"].values():
            g = sorted(dv.pop("_gap"))
            inside = dv.pop("_inside")
            dv["median_rel_gap"] = round(median(g), 4) if g else None
            dv["moved_inside_prior_range"] = inside
        a["drivers"] = dict(sorted(a["drivers"].items(), key=lambda kv: -kv[1]["lines"]))
        out[sport] = a
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m sports.line_vs_usual")
    ap.add_argument("cmd", choices=("fill", "stats"))
    ap.add_argument("leagues", nargs="*", default=["nba", "nfl"])
    ap.add_argument("--budget", type=float, default=PASS_BUDGET_S)
    ap.add_argument("--now")
    a = ap.parse_args(argv)
    if a.cmd == "stats":
        print(json.dumps(admin_summary(), indent=1, default=str))
        return 0
    if not enabled():
        print(json.dumps({"on": False}))
        return 0
    per = a.budget / max(1, len(a.leagues))
    for lg in a.leagues:
        print(json.dumps(fill(lg, now=a.now, budget_s=per)))
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
