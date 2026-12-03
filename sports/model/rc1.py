"""rc-1: NFL role / expected-opportunity CAPTURE (shadow logger, research only). Default OFF.

    SPORTS_NFL_ROLE_CAPTURE=1          switch on (only 1 / true / yes / on; anything else or unset = off)
    SPORTS_NFL_ROLE_CAPTURE_MAX_MB     size cap of the capture file (default 150). At the cap no new revision row is
                                       written (skipped and counted); heartbeats continue for HEARTBEAT_HEADROOM_MB
                                       more, then only the meta counters change (capped_runs / capped_skips /
                                       last_capped_at). Nothing is ever deleted: there is no retention.
    SPORTS_NFL_ROLE_CAPTURE_BUDGET_S   wall-clock budget of one run's capture work (default 60 s); work left at the
                                       deadline is skipped and counted, the run is marked incomplete

Why: the role / availability inputs a registered NFL test needs (prior-week opportunity shares, team volume, pregame
injury / inactive / depth state) are not saved anywhere WITH the time they were known and linked to the offered line.
forecasts.db keeps the sm-1 row only for the first insert of a forecast, shadow.db keeps "Out" teammates only, and
pregame_news.db keeps the news but no link to a line. rc-1 writes, at forecast time, for every sm-1 NFL forecast:

    kind "team"   per (event, team): the team's last 8 games this season known before forecast_at (team opportunity
                  totals) + the per-game opportunity / production vectors of every player who had any opportunity in
                  them (targets, carries, pass_att, rec, rec_yds, rush_yds, pass_yds, offense_pct, dropbacks) + each
                  such player's pregame news as of forecast_at (injury / game_injury / lineup / depth, with observed_at)
    kind "player" per (event, player): the player's own games this season to date (any team, newest first, at most
                  25; zero-opportunity snap rows included as stored) + team totals of each
                  + his pregame news as of forecast_at
    kind "offer"  per (platform, offer_id): offer record id, line, variant, sides, the sm-1 forecast id and its store
                  chance (p_over / p_under / p_push, chosen side, projection mean, model / artifact version)
    rc1_runs      one heartbeat per run: forecast_at, written_at, counts, complete (every captured offer written, no
                  budget / cap / lock / error skip), elapsed_s, history file fetch time, news freshness, position rates

How it runs (no stall of the forecast run or of any shared writer):
  - add() only copies a few fields into memory (no I/O) inside the forecast loop.
  - close() does all the work after sm-1 has written its forecasts: one short-timeout connection to its OWN file
    (busy_timeout 2 s, no retry), read-only reads of history (the run's own connection) and pregame_news.db (mode=ro,
    never created), a wall-clock budget, and a breaker: the first locked / busy error rolls the run back and stops.
  - A news read error is recorded as unknown news (never cached as a result, never "nobody out"); after
    NEWS_ERR_MAX errors the run stops reading news and says why.
  - Every error is swallowed and counted in the run summary, so sm-1 is never affected.

Rows are CHANGE-ONLY, stored as zlib-compressed canonical JSON (export decodes them). A payload identical to the key's
last one only moves that row's last_seen_at, and ONLY when the key was also written at the previous heartbeat run;
a key absent from a run starts a new revision when it comes back. So a row's validity [first_seen_at, last_seen_at]
never spans a run at which the key was not seen, and the holdout scorer can take the revision current at a run.
History rows count only when games.known_at <= forecast_at AND the game started before this event (point-in-time);
pregame news is read through pregame_news.as_of (observed_at <= forecast_at). Unknown news is recorded as unknown
(news_status + reason), never as "nobody out".

Separate file <SPORTS_DATA_DIR>/model/role_capture.db. Nothing member-facing reads it: no grade, chance, stake, slip,
forecast or board reads rc-1.

Read paths (paged, hard caps; run them in the sports service Shell / SSH):
    python -m sports.model.rc1 status
    python -m sports.model.rc1 export --kind {runs,team,player,offer} --after-id 0 --limit 1000   # JSONL on stdout
    python -m sports.model.rc1 outcomes --after-event '' --max-events 10   # current settlement revisions of the
                                                                         # captured offers, JSONL; page marker on stderr
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .. import config

VERSION = "rc-1"
FLAG = "SPORTS_NFL_ROLE_CAPTURE"
_ON = ("1", "true", "yes", "on")
LAST_N = 8                 # team games per team row (rp-1 reads the last 8)
SEASON_MAX = 25            # player games per player row: season-to-date (rp-1 efficiency sums every prior game)
EXPORT_MAX = 5000
OUTCOME_EVENTS_MAX = 50
NEWS_MAX_AGE_H = 24
NEWS_ERR_MAX = 3
HEARTBEAT_HEADROOM_MB = 5  # heartbeats past the data cap (~1.8 KB x 48 runs/day: ~57 days), then meta counters only
PENDING_MAX = 20000        # offers held in memory per run (an NFL slate is ~1,200)
SIZE_CHECK_EVERY = 100     # inserts between file-size re-checks inside one run
BUSY_MS = 2000
KINDS = ("team", "player", "offer")
HASH_EXCLUDE = ("forecast_id",)
VEC = ("targets", "carries", "pass_att", "rec", "rec_yds", "rush_yds", "pass_yds", "offense_pct", "dropbacks")

SCHEMA = """
CREATE TABLE IF NOT EXISTS rc1_runs (id INTEGER PRIMARY KEY AUTOINCREMENT, version TEXT NOT NULL, forecast_at TEXT NOT NULL,
  written_at TEXT NOT NULL, summary TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rc1_rows (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, key TEXT NOT NULL,
  event_id TEXT, start_utc TEXT, first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL, content_hash TEXT NOT NULL,
  payload BLOB NOT NULL, version TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS rc1_rows_kind ON rc1_rows (kind, id);
CREATE INDEX IF NOT EXISTS rc1_rows_start ON rc1_rows (start_utc);
CREATE INDEX IF NOT EXISTS rc1_rows_event ON rc1_rows (kind, event_id);
CREATE TABLE IF NOT EXISTS rc1_last (kind TEXT NOT NULL, key TEXT NOT NULL, content_hash TEXT NOT NULL,
  row_id INTEGER NOT NULL, PRIMARY KEY (kind, key));
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
"""


class _Locked(Exception):
    """The capture file was locked / busy: the breaker trips, the run is rolled back."""


def enabled() -> bool:
    return os.environ.get(FLAG, "").strip().lower() in _ON


def _env_float(name, default):
    try:
        return float(os.environ.get(name, str(default)))
    except ValueError:
        return float(default)


def max_bytes() -> int:
    return int(_env_float(FLAG + "_MAX_MB", 150) * 1_000_000)


def budget_s() -> float:
    return max(1.0, _env_float(FLAG + "_BUDGET_S", 60))


def db_path() -> Path:
    return config.DATA_DIR / "model" / "role_capture.db"


def connect(path=None, busy_ms=BUSY_MS) -> sqlite3.Connection:
    p = Path(path) if path else db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(p), timeout=busy_ms / 1000, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute(f"PRAGMA busy_timeout = {int(busy_ms)}")
    try:
        con.execute("PRAGMA journal_mode = WAL")
        con.execute("PRAGMA synchronous = NORMAL")
        con.execute("PRAGMA journal_size_limit = 4000000")      # the WAL is truncated after a checkpoint
    except sqlite3.OperationalError:
        pass
    con.executescript(SCHEMA)
    return con


def _file_bytes(p: Path) -> int:
    n = 0
    for q in (p, Path(str(p) + "-wal")):
        try:
            n += q.stat().st_size
        except OSError:
            pass
    return n


def _canon(x) -> str:
    return json.dumps(x, sort_keys=True, separators=(",", ":"), default=str)


def _num(v):
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f else round(f, 4)


def _iso(dt) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _is_lock(e) -> bool:
    m = str(e).lower()
    return isinstance(e, sqlite3.OperationalError) and ("locked" in m or "busy" in m)


def news_path() -> Path:
    from .. import pregame_news
    return pregame_news.db_path()


def open_news(path=None):
    """Read-only handle on pregame_news.db -> (con or None, reason). Never creates the file."""
    p = Path(path) if path else news_path()
    if not p.exists():
        return None, "pregame_news.db missing"
    try:
        con = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=2, check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA busy_timeout = 2000")
        con.execute("SELECT 1 FROM news LIMIT 1").fetchall()
        return con, None
    except sqlite3.Error as e:
        return None, f"pregame_news.db unreadable: {type(e).__name__}"


class Recorder:
    """One per forecast run (NFL, flag on). add() per sm-1 forecast (memory only); close() does the I/O under a
    budget and returns the run summary. Every method swallows its own errors (counted) - the forecast run never sees
    an rc-1 exception."""

    def __init__(self, hcon, forecast_at, path=None, news_db=None, now=None, clock=None):
        self.hcon, self.at = hcon, forecast_at
        self.path = Path(path) if path else None
        self.news_db = news_db
        self.now = now
        self.clock = clock or time.monotonic
        self.sum = {"version": VERSION, "forecast_at": forecast_at, "offers_seen": 0, "inserted": {}, "unchanged": {},
                    "errors": {}, "capped_skips": 0, "budget_skips": 0, "complete": False}
        self.pending = []
        self.con = self.news = None
        self.capped = self.broken = False
        self.prev_at = None
        self._team_done, self._player_done, self._news_cache = set(), set(), {}
        self._news_errors = 0
        self._inserts = 0

    # ------------------------------------------------------------------------------------------- bookkeeping
    def _err(self, where, e):
        k = f"{where}: {type(e).__name__}"
        self.sum["errors"][k] = self.sum["errors"].get(k, 0) + 1
        msgs = self.sum.setdefault("error_samples", [])
        if len(msgs) < 3 and k not in [m.split(" | ")[0] for m in msgs]:
            msgs.append(f"{k} | {str(e)[:160]}")

    def _bump(self, d, kind):
        self.sum[d][kind] = self.sum[d].get(kind, 0) + 1

    def _put(self, kind, key, event_id, start_utc, payload):
        """Change-only write. HASH_EXCLUDE fields (the sm-1 forecast id, which moves with forecast_at every run) do not
        create a revision: the row keeps the id of the first forecast of an unchanged revision. An identical payload
        extends the last revision only when that revision was seen at the previous heartbeat run."""
        if self.con is None:
            return
        s = _canon(payload)
        h = hashlib.sha1(_canon({k: v for k, v in payload.items() if k not in HASH_EXCLUDE}).encode("utf-8")).hexdigest()
        try:
            last = self.con.execute("SELECT l.content_hash, l.row_id, r.last_seen_at FROM rc1_last l JOIN rc1_rows r "
                                    "ON r.id = l.row_id WHERE l.kind = ? AND l.key = ?", (kind, key)).fetchone()
            if last is not None and last["content_hash"] == h and (
                    self.prev_at is None or last["last_seen_at"] >= self.prev_at):
                self.con.execute("UPDATE rc1_rows SET last_seen_at = ? WHERE id = ? AND last_seen_at < ?",
                                 (self.at, last["row_id"], self.at))
                self._bump("unchanged", kind)
                return
            if self.capped:
                self.sum["capped_skips"] += 1
                return
            cur = self.con.execute("INSERT INTO rc1_rows (kind, key, event_id, start_utc, first_seen_at, last_seen_at, "
                                   "content_hash, payload, version) VALUES (?,?,?,?,?,?,?,?,?)",
                                   (kind, key, event_id, start_utc, self.at, self.at, h,
                                    zlib.compress(s.encode("utf-8"), 6), VERSION))
            self.con.execute("INSERT INTO rc1_last (kind, key, content_hash, row_id) VALUES (?,?,?,?) ON CONFLICT(kind, "
                             "key) DO UPDATE SET content_hash = excluded.content_hash, row_id = excluded.row_id",
                             (kind, key, h, cur.lastrowid))
        except sqlite3.OperationalError as e:
            if _is_lock(e):
                raise _Locked(str(e)) from e
            raise
        self._bump("inserted", kind)
        self._inserts += 1
        if self._inserts % SIZE_CHECK_EVERY == 0 and _file_bytes(self._p()) >= max_bytes():
            self.capped = True

    def _p(self) -> Path:
        return self.path or db_path()

    # ------------------------------------------------------------------------------------------- run context
    def _run_context(self):
        try:
            r = self.hcon.execute("SELECT name, fetched_at FROM files WHERE name LIKE 'stats_player_week_%' "
                                  "OR name LIKE 'snap_counts_%' ORDER BY name").fetchall()
            self.sum["history_files"] = {x[0]: x[1] for x in r}
        except Exception as e:                                    # noqa: BLE001
            self._err("history_files", e)
        if self.news is not None:
            try:
                q = ("SELECT MAX(last_seen_at) FROM current WHERE sport = 'sports' AND kind = ? AND scope LIKE ?")
                inj = self.news.execute(q, ("injury", "league:nfl")).fetchone()[0]
                dep = self.news.execute(q, ("depth", "team:nfl:%")).fetchone()[0]
                self.sum["news_injury_last_seen_at"], self.sum["news_depth_last_seen_at"] = inj, dep
                a, b = _parse(self.at), _parse(inj)
                if a is None or b is None:
                    self.sum["news_status"], self.sum["news_reason"] = "unknown", "no NFL injury report read"
                elif b <= a and a - b > timedelta(hours=NEWS_MAX_AGE_H):
                    self.sum["news_status"] = "stale"
                    self.sum["news_reason"] = f"newest NFL injury report read older than {NEWS_MAX_AGE_H} h"
            except Exception as e:                                # noqa: BLE001
                self._err("news_freshness", e)
                self.sum["news_status"], self.sum["news_reason"] = "unknown", "news freshness unreadable"

    def _season_rates(self, season, start):
        """Position-group opportunity -> yards / receptions sums over this season's games known before forecast_at."""
        out = {}
        for r in self.hcon.execute(
                "SELECT p.position AS pos, SUM(p.targets) t, SUM(p.rec) rec, SUM(p.rec_yds) ry, SUM(p.carries) c, "
                "SUM(p.rush_yds) rush, SUM(p.pass_att) pa, SUM(p.pass_yds) py FROM nfl_pg p JOIN games g ON "
                "g.league = 'nfl' AND g.game_id = p.game_id WHERE g.season = ? AND g.known_at <= ? AND g.start_utc < ? "
                "GROUP BY p.position", (season, self.at, start)):
            out[r[0] or ""] = [_num(r[i]) for i in range(1, 8)]
        return out

    # ------------------------------------------------------------------------------------------- inputs
    def _news(self, espn_id, event):
        """Pregame news of one player as of forecast_at -> list, or None when unknown. A read error is never cached."""
        if self.news is None or not espn_id:
            return None
        k = (str(espn_id), event)
        if k in self._news_cache:
            return self._news_cache[k]
        try:
            import pregame_news as core
            rows = core.as_of(self.news, "sports", f"nfl:player:espn:{espn_id}", self.at, event=event)
        except Exception as e:                                    # noqa: BLE001
            self._err("news_read", e)
            self._news_errors += 1
            self.sum["news_status"], self.sum["news_reason"] = "unknown", "pregame news read error(s) in this run"
            if self._news_errors >= NEWS_ERR_MAX:                 # stop reading news for the rest of the run
                try:
                    self.news.close()
                except Exception:                                 # noqa: BLE001
                    pass
                self.news = None
            return None
        self._news_cache[k] = [{"kind": r["kind"], "scope": r["scope"], "event": r["event"],
                                "observed_at": r["observed_at"], "news": r["news"]} for r in rows]
        return self._news_cache[k]

    def _team_games(self, team, season, start):
        return self.hcon.execute(
            "SELECT g.game_id, g.start_utc, g.known_at, t.targets, t.carries, t.pass_att FROM nfl_tg t JOIN games g ON "
            "g.league = 'nfl' AND g.game_id = t.game_id WHERE t.team = ? AND g.season = ? AND g.known_at <= ? AND "
            "g.start_utc < ? ORDER BY g.start_utc DESC LIMIT ?", (team, season, self.at, start, LAST_N)).fetchall()

    def team_payload(self, team, season, start, event):
        games = self._team_games(team, season, start)
        gids = [g[0] for g in games]
        players = {}
        if gids:
            qs = ",".join("?" * len(gids))
            for r in self.hcon.execute(
                    f"SELECT p.game_id, p.player_id, p.espn_id, p.position, p.targets, p.carries, p.pass_att, p.rec, "
                    f"p.rec_yds, p.rush_yds, p.pass_yds, p.offense_pct, {self._x[1]} FROM nfl_pg p {self._x[0]} "
                    f"WHERE p.team = ? AND p.game_id IN ({qs})",
                    [team] + gids):
                v = [_num(r[i]) for i in range(4, 13)]
                if not any((v[0] or 0, v[1] or 0, v[2] or 0)):
                    continue
                d = players.setdefault(r[1], {"espn": r[2], "pos": r[3], "g": {}})
                d["g"][r[0]] = v
        for d in players.values():
            n = self._news(d["espn"], event)
            d["news"] = n if n is not None else "unknown"
        return {"team": team, "season": season, "vec": list(VEC),
                "games": [{"game_id": g[0], "start_utc": g[1], "known_at": g[2],
                           "tot": [_num(g[3]), _num(g[4]), _num(g[5])]} for g in games],
                "players": players}

    def player_payload(self, pid, espn_id, season, start, event):
        hist = []
        for r in self.hcon.execute(
                "SELECT p.game_id, p.team, g.start_utc, g.known_at, p.targets, p.carries, p.pass_att, p.rec, p.rec_yds, "
                f"p.rush_yds, p.pass_yds, p.offense_pct, {self._x[1]}, t.targets, t.carries, t.pass_att FROM nfl_pg p "
                f"JOIN games g ON g.league = 'nfl' AND g.game_id = p.game_id {self._x[0]} "
                "LEFT JOIN nfl_tg t ON t.game_id = p.game_id AND t.team = p.team "
                "WHERE p.player_id = ? AND g.season = ? AND g.known_at <= ? AND g.start_utc < ? "
                "ORDER BY g.start_utc DESC LIMIT ?", (pid, season, self.at, start, SEASON_MAX)):
            hist.append({"game_id": r[0], "team": r[1], "start_utc": r[2], "known_at": r[3],
                         "v": [_num(r[i]) for i in range(4, 13)], "tot": [_num(r[i]) for i in range(13, 16)]})
        n = self._news(espn_id, event)
        return {"player_id": pid, "espn": espn_id, "season": season, "vec": list(VEC), "hist": hist,
                "news": n if n is not None else "unknown"}

    # ------------------------------------------------------------------------------------------- per forecast
    def add(self, offer, rid, fc, urow, start_utc):
        """One sm-1 NFL forecast (offer + its upcoming row): copies the fields it needs into memory. No I/O. Never
        raises."""
        try:
            self.sum["offers_seen"] += 1
            if len(self.pending) >= PENDING_MAX:
                self.sum["pending_cap_skips"] = self.sum.get("pending_cap_skips", 0) + 1
                return
            sides = getattr(offer, "offered_sides", None)
            o = {"platform": offer.platform, "offer_id": offer.offer_id, "event_id": offer.event_id,
                 "player_id": offer.player_id, "stat": offer.stat, "scope": offer.scope, "line": offer.line,
                 "variant": offer.variant, "promotional": offer.promotional,
                 "sides": list(sides()) if callable(sides) else None, "listed_start_utc": offer.listed_start_utc}
            f = {"forecast_id": fc.forecast_id, "model_version": fc.model_version,
                 "artifact_version": fc.artifact_version, "p_over": fc.p_over, "p_under": fc.p_under,
                 "p_push": fc.p_push, "chosen_side": fc.chosen_side, "projection_mean": fc.projection_mean}
            self.pending.append((o, rid, f, dict(urow) if urow is not None else None, start_utc))
        except Exception as e:                                    # noqa: BLE001
            self._err("add", e)

    def _record(self, o, rid, f, urow, start_utc):
        if urow is None:
            self.sum["no_upcoming_row"] = self.sum.get("no_upcoming_row", 0) + 1
            return
        season, team, opp = urow.get("season"), urow.get("team"), urow.get("opp")
        event = str(o["event_id"] or "").split(":")[-1]
        espn = str(o["player_id"] or "").split(":")[-1]
        if "rates" not in self.sum and season is not None:
            try:
                self.sum["position_rates"] = self._season_rates(season, start_utc)
                self.sum["rates"] = ["targets", "rec", "rec_yds", "carries", "rush_yds", "pass_att", "pass_yds"]
            except Exception as e:                                # noqa: BLE001
                self.sum["rates"] = None
                self._err("rates", e)
        for t in (team, opp):
            k = f"{o['event_id']}|{t}"
            if t and k not in self._team_done:
                self._team_done.add(k)
                self._put("team", k, o["event_id"], start_utc, self.team_payload(t, season, start_utc, event))
        k = f"{o['event_id']}|{o['player_id']}"
        if k not in self._player_done:
            self._player_done.add(k)
            p = self.player_payload(urow["player_id"], espn, season, start_utc, event)
            p.update(team=team, opp=opp, home=urow.get("home"), week=urow.get("week"),
                     season_type=urow.get("season_type"), position=urow.get("position"))
            self._put("player", k, o["event_id"], start_utc, p)
        self._put("offer", f"{o['platform']}|{o['offer_id']}", o["event_id"], start_utc, dict(
            o, offer_record_id=rid, gsis_id=urow["player_id"], start_utc=start_utc, **f))

    def _open(self):
        self.con = connect(self._p())
        r = self.con.execute("SELECT forecast_at FROM rc1_runs ORDER BY id DESC LIMIT 1").fetchone()
        self.prev_at = r[0] if r else None
        self.capped = _file_bytes(self._p()) >= max_bytes()
        self._x = ("LEFT JOIN nfl_pgx x ON x.game_id = p.game_id AND x.player_id = p.player_id", "x.dropbacks")
        try:                                                      # an older history.db without the ds-2 extras table
            if self.hcon.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'nfl_pgx'").fetchone() is None:
                self._x = ("", "NULL")
        except Exception as e:                                    # noqa: BLE001
            self._x = ("", "NULL")
            self._err("history", e)
        self.news, why = open_news(self.news_db)
        self.sum["news_status"] = "ok" if self.news is not None else "unknown"
        if why:
            self.sum["news_reason"] = why
        self._run_context()

    def close(self):
        """All the I/O: write the pending rows under the budget, then the heartbeat -> summary. Never raises."""
        t0 = self.clock()
        deadline = t0 + budget_s()
        done = 0
        try:
            self._open()
            for i, item in enumerate(self.pending):
                if self.clock() > deadline:
                    self.sum["budget_skips"] = len(self.pending) - i
                    break
                try:
                    self._record(*item)
                    done += 1
                except _Locked as e:
                    self.broken = True
                    self._err("capture_locked", e)
                    try:
                        self.con.rollback()
                    except Exception:                             # noqa: BLE001
                        pass
                    self.sum["lock_breaker"] = True
                    break
                except Exception as e:                            # noqa: BLE001
                    self._err("record", e)
            self.sum["pending"], self.sum["written_offers"] = len(self.pending), done
            self.sum["capped"] = self.capped
            self.sum["complete"] = (not self.broken and not self.capped and self.sum["budget_skips"] == 0
                                    and self.sum["capped_skips"] == 0 and not self.sum.get("pending_cap_skips")
                                    and done == len(self.pending) and not any(
                                        k.split(":")[0] in ("record", "add", "history", "rates") for k in self.sum["errors"]))
            self.sum["elapsed_s"] = round(self.clock() - t0, 3)
            if self.sum["capped_skips"]:
                self._meta_add("capped_skips", self.sum["capped_skips"])
            if _file_bytes(self._p()) < max_bytes() + HEARTBEAT_HEADROOM_MB * 1_000_000:
                self.con.execute("INSERT INTO rc1_runs (version, forecast_at, written_at, summary) VALUES (?,?,?,?)",
                                 (VERSION, self.at, _iso(datetime.now(timezone.utc)), _canon(self.sum)))
            else:                                                 # hard cap: no row at all, only counters move
                self._meta_add("capped_runs", 1)
                self.con.execute("INSERT INTO meta (k, v) VALUES ('last_capped_at', ?) ON CONFLICT(k) DO UPDATE SET "
                                 "v = excluded.v", (self.at,))
            self.con.commit()
        except Exception as e:                                    # noqa: BLE001
            self._err("close", e)
            self.sum["complete"] = False
            try:
                if self.con is not None:
                    self.con.rollback()
            except Exception:                                     # noqa: BLE001
                pass
        finally:
            for c in (self.con, self.news):
                try:
                    if c is not None:
                        c.close()
                except Exception:                                 # noqa: BLE001
                    pass
            self.con = self.news = None
            self.pending = []
        self.sum.setdefault("elapsed_s", round(self.clock() - t0, 3))
        return {k: v for k, v in self.sum.items() if k not in ("position_rates", "history_files")}

    def _meta_add(self, k, n):
        self.con.execute("INSERT INTO meta (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET "
                         "v = CAST(v AS INTEGER) + ?", (k, str(int(n)), int(n)))


# ------------------------------------------------------------------------------------------------- read path
def payload_of(blob):
    """A stored payload (zlib-compressed canonical JSON) -> dict."""
    return json.loads(zlib.decompress(blob).decode("utf-8"))


def _ro(p):
    con = sqlite3.connect(f"file:{Path(p).as_posix()}?mode=ro", uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    return con


def export(kind, after_id=0, limit=1000, path=None):
    """Keyset page of one table -> list of dicts (id > after_id, ascending, at most EXPORT_MAX)."""
    limit = max(1, min(int(limit), EXPORT_MAX))
    if kind != "runs" and kind not in KINDS:
        raise ValueError(f"unknown kind {kind!r}")
    p = Path(path) if path else db_path()
    if not p.exists():
        return []
    con = _ro(p)
    try:
        if kind == "runs":
            rows = con.execute("SELECT * FROM rc1_runs WHERE id > ? ORDER BY id LIMIT ?", (after_id, limit))
        else:
            rows = con.execute("SELECT * FROM rc1_rows WHERE kind = ? AND id > ? ORDER BY id LIMIT ?",
                               (kind, after_id, limit))
        out = []
        for r in rows:
            d = dict(r)
            if "payload" in d:
                d["payload"] = payload_of(d["payload"])
            if "summary" in d:
                d["summary"] = json.loads(d["summary"])
            out.append(d)
        return out
    finally:
        con.close()


def outcomes(after_event="", max_events=10, path=None, store_path=None):
    """Keyset page over the captured events (event_id > after_event, ascending, at most OUTCOME_EVENTS_MAX): the
    CURRENT settlement revision of every captured offer / side, read-only from the sports store (records_event index,
    one event per query). -> (rows, last event id of the page or None)."""
    from .. import store
    n = max(1, min(int(max_events), OUTCOME_EVENTS_MAX))
    p = Path(path) if path else db_path()
    if not p.exists():
        return [], None
    con = _ro(p)
    try:
        evs = [r[0] for r in con.execute("SELECT DISTINCT event_id FROM rc1_rows WHERE kind = 'offer' AND event_id > ? "
                                         "ORDER BY event_id LIMIT ?", (after_event or "", n))]
        keys = {ev: {r[0] for r in con.execute("SELECT DISTINCT key FROM rc1_rows WHERE kind = 'offer' AND event_id = ?",
                                               (ev,))} for ev in evs}
    finally:
        con.close()
    if not evs:
        return [], None
    scon = store.connect(store_path, read_only=True)
    out = []
    try:
        for ev in evs:
            cur = {}
            for r in scon.execute("SELECT source, source_key, revision, payload FROM records WHERE kind = 'settlement' "
                                  "AND event_id = ? ORDER BY source, source_key, revision", (ev,)):
                cur[(r["source"], r["source_key"])] = r                     # the highest revision wins
            for _, r in sorted(cur.items()):
                s = store._rec(r)
                if f"{s.platform}|{s.offer_id}" not in keys[ev]:
                    continue
                out.append({"event_id": s.event_id, "player_id": s.player_id, "stat": s.stat, "platform": s.platform,
                            "offer_id": s.offer_id, "side": s.side, "line": s.line, "status": s.status,
                            "outcome": s.outcome, "source_value": s.source_value, "reason": s.reason,
                            "rule_version": s.rule_version, "revision": s.revision, "settled_at": s.settled_at})
    finally:
        scon.close()
    return out, evs[-1]


def status(path=None):
    p = Path(path) if path else db_path()
    if not p.exists():
        return {"enabled": enabled(), "file": str(p), "exists": False}
    con = _ro(p)
    try:
        by = {r[0]: {"rows": r[1], "first": r[2], "last": r[3]} for r in con.execute(
            "SELECT kind, COUNT(*), MIN(first_seen_at), MAX(last_seen_at) FROM rc1_rows GROUP BY kind")}
        runs = con.execute("SELECT COUNT(*), MIN(forecast_at), MAX(forecast_at) FROM rc1_runs").fetchone()
        meta = dict(con.execute("SELECT k, v FROM meta").fetchall())
        last = con.execute("SELECT forecast_at, written_at, summary FROM rc1_runs ORDER BY id DESC LIMIT 1").fetchone()
        day = con.execute("SELECT COUNT(*), SUM(json_extract(summary, '$.complete') = 1) FROM rc1_runs WHERE "
                          "written_at >= ?", (_iso(datetime.now(timezone.utc) - timedelta(days=1)),)).fetchone()
    finally:
        con.close()
    ls = json.loads(last["summary"]) if last else {}
    return {"enabled": enabled(), "file": str(p), "bytes": _file_bytes(p), "max_bytes": max_bytes(),
            "rows": by, "runs": {"n": runs[0], "first": runs[1], "last": runs[2], "last_24h": day[0],
                                 "last_24h_complete": day[1] or 0}, "meta": meta,
            "last_run": {k: ls.get(k) for k in ("forecast_at", "complete", "elapsed_s", "offers_seen", "written_offers",
                                                "inserted", "unchanged", "errors", "news_status", "news_reason",
                                                "capped", "capped_skips", "budget_skips", "lock_breaker")}}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m sports.model.rc1")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    ex = sub.add_parser("export")
    ex.add_argument("--kind", required=True, choices=("runs",) + KINDS)
    ex.add_argument("--after-id", type=int, default=0)
    ex.add_argument("--limit", type=int, default=1000)
    oc = sub.add_parser("outcomes")
    oc.add_argument("--after-event", default="")
    oc.add_argument("--max-events", type=int, default=10)
    a = ap.parse_args(argv)
    if a.cmd == "status":
        print(json.dumps(status(), indent=1))
        return 0
    if a.cmd == "outcomes":
        rows, last = outcomes(a.after_event, a.max_events)
        for d in rows:
            sys.stdout.write(json.dumps(d, separators=(",", ":"), default=str) + "\n")
        sys.stderr.write(json.dumps({"page_last_event": last, "rows": len(rows)}) + "\n")
        return 0
    for d in export(a.kind, a.after_id, a.limit):
        sys.stdout.write(json.dumps(d, separators=(",", ":"), default=str) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
