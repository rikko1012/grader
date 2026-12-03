"""nic-1: NBA pregame input capture for the minutes-first model track (SHADOW, flag default OFF).

Why. The holdout test of a minutes-first NBA projection needs, for every forecast that reached a target line, the
inputs that were known BEFORE the game, with their time. Most already exist:
  - the full feature row of every sm-1 forecast: model/forecasts.db `inputs.row_json` (as of `forecast_at`);
  - ESPN injury reads: store `context` records and pgn-1 `pregame_news.db` (time-stamped, but linked to no forecast).
What does NOT exist anywhere is the link, per forecast and per run, of
  1. the player's OWN injury status as read by the run (sm-1 never reads it, and it is not part of the forecast's
     input key, so an own-status change creates no new forecast);
  2. the ids of the teammates / opponents the report lists Out (sm-1 keeps only the team's summed minutes share);
  3. the time of the newest injury read the run used;
  4. the offer (record id, platform, stat, variant, line, offered sides), the stored forecast id and the game start,
  together with the minutes / per-minute-rate inputs of the same row, so a later scorer can read one table.

What this does. When SPORTS_NBA_INPUT_CAPTURE=1, forward.forecast_league (NBA only) hands each sm-1 forecast it
stores or re-confirms to a Recorder. The Recorder writes, to its OWN SQLite file (<DATA_DIR>/model/nba_capture.db):
  rows   one compact subset of the feature row per data_version (ROW_FIELDS), stored once;
  links  one row per (offer revision, content) - written every run but CHANGE-ONLY: a run whose captured content for
         an offer equals the last one written for it writes nothing. The injury report's newest-read time is stored
         but NOT part of the content (every ESPN ingest moves it). Append-only (UPDATE / DELETE abort by trigger).
  runs   one row per forecast run: run time, the injury read it used, offers seen, links written / unchanged - so an
         unchanged link is known to have been re-confirmed by every later run (a scorer reads the last run before
         a game's start, not only the last link).
  last   the last content hash per offer revision (what makes writes change-only);
  meta   counters (budget_skipped, errors).
Nothing here is read by a grade, a chance, a stake, a slip, a board, a card or any member page. It never touches the
store transaction, the forecast, its id or its row. Any error disables the recorder for the rest of the run and is
counted; the forecast run continues unchanged.

Bounded. About 0.4-0.6 KB per link row and 0.6 KB per feature-row subset (measured in tests/test_nba_capture.py);
change-only writes keep it to the new offer revisions plus status / Out-list changes per day (estimate in
sports/research/nba_mf1/PROTOCOL.md). Hard budget SPORTS_NBA_INPUT_CAPTURE_MAX_MB (default 512: >= 80 days of links
at the high 5.8 MB/day estimate - the minimum 7 days before registration + the 45-day holdout + 2 days to settle is 54
days, the rest is margin for a later registration). Links and feature rows stop at LINK_BUDGET_FRAC of
the budget; run markers use the rest, so a budget stop is itself recorded per run (budget_skipped). At the hard budget
everything is skipped and counted; nothing is ever deleted (same rule as pgn-1).

Comparator pin. Each link stores, beside the sm-1 chances, the forecast's model_version, artifact_version,
calibration_version, reason codes and the PRE-calibration model mean (`model_mean`; SPORTS_FIX_PROJ_MEAN changes only
the stored projection_mean), so a scorer can refuse rows from another artifact / tw-1 / a changed mean definition.

Read path: page(after, limit, kind) - cursor-paged, read-only, at most PAGE_MAX rows (admin route
GET /api/sports/admin/model/nba-capture?after=<cursor>&limit=<n>[&kind=runs]).
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from pathlib import Path

VERSION = "nic-1"
FLAG = "SPORTS_NBA_INPUT_CAPTURE"
PAGE_MAX = 500
REPORT_MAX_AGE_H = 24          # same bound forward.listed_injuries / availability.current use
DEFAULT_MAX_MB = 512
LINK_BUDGET_FRAC = 0.97        # links + rows stop here; run markers may use the last 3% (a budget stop stays visible)

# minutes, per-minute rates and context of the ds-1 row (featurize.nba_frame); everything a minutes-first projection
# reads, nothing else
ROW_FIELDS = ("game_id", "player_id", "team", "opp", "home", "position", "pos_g", "start_utc", "prior_n",
              "ew_min", "w_min_n", "l5_min", "l10_min", "starter_lag", "starter_rate10",
              "S_min", "S_pts", "S_reb", "S_ast", "S_fg3m", "S_fg3a", "S_fga", "S_fta", "S_tov", "S_usage",
              "absent_share", "absent_share_lag", "rest_days", "pace_l10", "opp_pace_l10", "spread_home", "total_line")

SCHEMA = """
CREATE TABLE IF NOT EXISTS rows (data_version TEXT PRIMARY KEY, row_json TEXT NOT NULL, first_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS links (id INTEGER PRIMARY KEY AUTOINCREMENT, logged_at TEXT NOT NULL,
  run_forecast_at TEXT NOT NULL, forecast_id TEXT NOT NULL, put_status TEXT, offer_record_id TEXT NOT NULL,
  platform TEXT, stat TEXT, scope TEXT, variant TEXT, line REAL, sides TEXT, event_id TEXT, player_id TEXT,
  start_utc TEXT,
  data_version TEXT, report_read_at TEXT, report_state TEXT, own_json TEXT, team_out TEXT, opp_out TEXT,
  sm1_json TEXT, content_hash TEXT NOT NULL, version TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS links_start ON links (start_utc);
CREATE INDEX IF NOT EXISTS links_forecast ON links (forecast_id);
CREATE TRIGGER IF NOT EXISTS links_no_update BEFORE UPDATE ON links
  BEGIN SELECT RAISE(ABORT, 'nba capture is append-only'); END;
CREATE TRIGGER IF NOT EXISTS links_no_delete BEFORE DELETE ON links
  BEGIN SELECT RAISE(ABORT, 'nba capture is append-only'); END;
CREATE TABLE IF NOT EXISTS last (offer_record_id TEXT PRIMARY KEY, content_hash TEXT NOT NULL, link_id INTEGER);
CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY AUTOINCREMENT, run_forecast_at TEXT NOT NULL,
  logged_at TEXT NOT NULL, report_read_at TEXT, report_state TEXT, offers_seen INTEGER, links_written INTEGER,
  links_unchanged INTEGER, budget_skipped INTEGER, errors INTEGER, version TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS runs_no_update BEFORE UPDATE ON runs
  BEGIN SELECT RAISE(ABORT, 'nba capture is append-only'); END;
CREATE TRIGGER IF NOT EXISTS runs_no_delete BEFORE DELETE ON runs
  BEGIN SELECT RAISE(ABORT, 'nba capture is append-only'); END;
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
"""


def enabled() -> bool:
    return os.environ.get(FLAG, "").strip().lower() in ("1", "true", "yes", "on")


def max_bytes() -> int:
    try:
        return int(float(os.environ.get(FLAG + "_MAX_MB", str(DEFAULT_MAX_MB))) * 1_000_000)
    except ValueError:
        return DEFAULT_MAX_MB * 1_000_000


def db_path() -> Path:
    from .. import config
    return Path(os.environ.get(FLAG + "_DB") or config.DATA_DIR / "model" / "nba_capture.db")


def connect(path=None) -> sqlite3.Connection:
    p = Path(path or db_path())
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p, timeout=10, check_same_thread=False)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con


def _size(con) -> int:
    return con.execute("PRAGMA page_count").fetchone()[0] * con.execute("PRAGMA page_size").fetchone()[0]


def _bump(con, k, n=1):
    con.execute("INSERT INTO meta (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = CAST(v AS INTEGER) + ?",
                (k, str(n), n))


def _clean(v):
    """JSON-safe scalar: NaN -> None, numpy -> python, floats to 6 decimals (inputs, not outputs: no model reads it)."""
    if hasattr(v, "item"):
        v = v.item()
    if isinstance(v, float):
        return None if v != v else round(v, 6)
    return v


def _canon(d) -> str:
    return json.dumps(d, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)


def injury_read(scon, league, at):
    """(newest injury read time or None, {player id: injury record}) as of `at` - the same records and rule as
    forward.listed_injuries (store context rows, availability.current), but keeping the newest-read time."""
    from .. import availability, store
    recs = []
    for r in store._latest_rows(scon, "context", "league = ?", [league], at, 20000):
        if (r["source_key"] or "").split("|", 1)[0] != "injury":
            continue
        try:
            ls = r["last_seen_at"]
        except (KeyError, IndexError):
            ls = None
        recs.append((store._rec(r), ls))
    return availability.current(recs, at)


class Recorder:
    def __init__(self, scon, league, forecast_at, absences, path=None, injury=None):
        self.league, self.at = league, forecast_at
        self.absences = absences or {}
        self.stats = {"version": VERSION, "offers_seen": 0, "links_written": 0, "links_unchanged": 0,
                      "rows_written": 0, "budget_skipped": 0, "errors": 0}
        self.dead = False
        self.buf = []
        # injury: forward's own (newest, listed) read of this run, reused (one decode per run); else read here
        self.newest, self.listed = injury if injury is not None else injury_read(scon, league, forecast_at)
        self.report_state = ("none" if self.newest is None else ("fresh" if self.listed else "stale"))
        self.con = connect(path)

    def _own(self, pid):
        c = self.listed.get(pid)
        if c is None:
            # newest read fresh and the player not in it = not listed; no / stale read = unknown
            return {"listed": False} if self.report_state == "fresh" else None
        return {"listed": True, "status": c.status, "present": c.present, "detail": c.detail,
                "as_of": getattr(c, "as_of", None), "observed_at": getattr(c, "observed_at", None)}

    def add(self, res, fc, offer, row, start_utc, model_mean=None):
        """One stored / re-confirmed sm-1 forecast (model_mean: the pre-calibration model mean). Never raises."""
        if self.dead:
            return
        try:
            gid, team, opp = row.get("game_id"), row.get("team"), row.get("opp")
            tout, oout = self.absences.get((gid, team)), self.absences.get((gid, opp))
            sub = {k: _clean(row.get(k)) for k in ROW_FIELDS}
            link = {"forecast_id": res["record_id"], "offer_record_id": fc.offer_snapshot_ids[0],
                    "platform": offer.platform, "stat": offer.stat, "scope": offer.scope,
                    "variant": getattr(offer, "variant", None), "line": offer.line,
                    "sides": ",".join(offer.offered_sides()), "event_id": offer.event_id,
                    "player_id": offer.player_id, "start_utc": start_utc, "data_version": fc.data_version,
                    "report_read_at": self.newest, "report_state": self.report_state,
                    "own_json": _canon(self._own(row.get("player_id"))),
                    "team_out": None if tout is None else _canon(sorted(tout)),
                    "opp_out": None if oout is None else _canon(sorted(oout)),
                    "sm1_json": _canon({"mean": fc.projection_mean, "p_over": fc.p_over, "p_under": fc.p_under,
                                        "p_push": fc.p_push, "artifact": fc.artifact_version,
                                        "model_version": fc.model_version,
                                        "calibration_version": fc.calibration_version,
                                        "codes": list(fc.reason_codes or ()),
                                        "model_mean": None if model_mean is None else round(float(model_mean), 6)})}
            # the read time moves with every ESPN ingest: kept in the row, never in the change test
            link["content_hash"] = hashlib.sha256(_canon({k: v for k, v in link.items() if k != "report_read_at"})
                                                  .encode()).hexdigest()[:32]
            self.stats["offers_seen"] += 1
            self.buf.append((link, fc.data_version, _canon(sub), res.get("status")))
        except Exception:                                  # noqa: BLE001 - a capture error never touches sm-1
            self._fail()

    def flush(self):
        if self.dead or not self.buf:
            self.buf = []
            return
        buf, self.buf = self.buf, []
        try:
            from ..contracts import now_utc
            logged = now_utc()
            with self.con:
                if _size(self.con) >= LINK_BUDGET_FRAC * max_bytes():
                    _bump(self.con, "budget_skipped", len(buf))
                    self.stats["budget_skipped"] += len(buf)
                    return
                for link, dv, sub, put_status in buf:
                    last = self.con.execute("SELECT content_hash FROM last WHERE offer_record_id = ?",
                                            (link["offer_record_id"],)).fetchone()
                    if last and last[0] == link["content_hash"]:
                        self.stats["links_unchanged"] += 1
                        continue
                    if self.con.execute("INSERT OR IGNORE INTO rows VALUES (?,?,?)", (dv, sub, self.at)).rowcount:
                        self.stats["rows_written"] += 1
                    cur = self.con.execute(
                        "INSERT INTO links (logged_at, run_forecast_at, forecast_id, put_status, offer_record_id, "
                        "platform, stat, scope, variant, line, sides, event_id, player_id, start_utc, data_version, "
                        "report_read_at, report_state, own_json, team_out, opp_out, sm1_json, content_hash, version) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (logged, self.at, link["forecast_id"], put_status, link["offer_record_id"], link["platform"],
                         link["stat"], link["scope"], link["variant"], link["line"], link["sides"], link["event_id"],
                         link["player_id"], link["start_utc"], link["data_version"], link["report_read_at"],
                         link["report_state"], link["own_json"], link["team_out"], link["opp_out"], link["sm1_json"],
                         link["content_hash"], VERSION))
                    self.con.execute("INSERT INTO last VALUES (?,?,?) ON CONFLICT(offer_record_id) DO UPDATE SET "
                                     "content_hash = excluded.content_hash, link_id = excluded.link_id",
                                     (link["offer_record_id"], link["content_hash"], cur.lastrowid))
                    self.stats["links_written"] += 1
        except Exception:                                  # noqa: BLE001
            self._fail()

    def _fail(self):
        self.dead = True
        self.buf = []
        self.stats["errors"] += 1
        try:
            with self.con:
                _bump(self.con, "errors")
        except Exception:                                  # noqa: BLE001
            pass

    def close(self):
        self.flush()
        try:
            from ..contracts import now_utc
            with self.con:
                if _size(self.con) >= max_bytes():
                    _bump(self.con, "runs_skipped")
                else:
                    self.con.execute("INSERT INTO runs (run_forecast_at, logged_at, report_read_at, report_state, "
                                     "offers_seen, links_written, links_unchanged, budget_skipped, errors, version) "
                                     "VALUES (?,?,?,?,?,?,?,?,?,?)",
                                     (self.at, now_utc(), self.newest, self.report_state, self.stats["offers_seen"],
                                      self.stats["links_written"], self.stats["links_unchanged"],
                                      self.stats["budget_skipped"], self.stats["errors"], VERSION))
        except Exception:                                  # noqa: BLE001
            self.stats["errors"] += 1
        try:
            self.con.close()
        except Exception:                                  # noqa: BLE001
            pass
        return dict(self.stats, report_state=self.report_state, report_read_at=self.newest)


def recorder(scon, league, forecast_at, absences, injury=None):
    """The nic-1 recorder for NBA when SPORTS_NBA_INPUT_CAPTURE=1, else None. Any setup error -> None (sm-1 unaffected)."""
    if league != "nba" or not enabled():
        return None
    try:
        return Recorder(scon, league, forecast_at, absences, injury=injury)
    except Exception:                                      # noqa: BLE001
        return None


def page(after=None, limit=200, path=None, kind="links") -> dict:
    """Read-only cursor page (ascending id > after) of captured links (each with its row subset) or of run markers
    (kind="runs"). Never writes."""
    limit = max(1, min(int(limit), PAGE_MAX))
    after = int(after) if after not in (None, "") else 0
    if kind not in ("links", "runs"):
        raise ValueError("kind must be links or runs")
    p = Path(path or db_path())
    empty = {"version": VERSION, "kind": kind, "rows": [], "state": "not_capturing", "next_after": None}
    if not p.exists():
        return empty
    db = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    try:                                            # closed explicitly: `with connect()` only ends a transaction
        db.execute("PRAGMA query_only=ON")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (kind,)).fetchone():
            return empty
        cols = [d[1] for d in db.execute(f"PRAGMA table_info({kind})").fetchall()]
        if kind == "links":
            rows = db.execute("SELECT l.*, r.row_json FROM links l LEFT JOIN rows r ON r.data_version = "
                              "l.data_version WHERE l.id > ? ORDER BY l.id LIMIT ?", (after, limit)).fetchall()
            cols = cols + ["row_json"]
        else:
            rows = db.execute("SELECT * FROM runs WHERE id > ? ORDER BY id LIMIT ?", (after, limit)).fetchall()
        meta = dict(db.execute("SELECT k, v FROM meta").fetchall())
    finally:
        db.close()
    out = []
    for r in rows:
        d = dict(zip(cols, r))
        for k in ("own_json", "team_out", "opp_out", "sm1_json", "row_json"):
            if k in d:
                d[k] = json.loads(d[k]) if d.get(k) else None
        out.append(d)
    return {"version": VERSION, "kind": kind, "rows": out, "state": "capturing" if out or after else "empty",
            "next_after": rows[-1][0] if len(rows) == limit else None, "meta": meta,
            "note": "Shadow capture: no grade, chance, stake or member page reads it."}
