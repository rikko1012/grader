"""ro-1 input recorder (SHADOW CAPTURE ONLY, plan cs2_scout_ops/logs/role_model_1204/PLAN.md sections 4-6, proposed A15).

What it does: inside the existing forward job, after sm-1 stored a market, it writes - for every PrizePicks / Underdog
NBA / NFL offer that got an sm-1 forecast - one append-only row linking THE EXACT LIVE sm-1 FORECAST REVISION (its
forecast id and made_at) to the pregame role inputs that were observable at a stated as-of time:
  pgn-1 archive (pregame_news.db, read-only)  injury report entry, depth chart rank (now and at the previous game),
                                              game injury list + lineup flags (starter / active / did not play),
                                              higher-ranked teammates at the same depth position and their status,
                                              rotation teammates listed Out (NBA)
  own box history (history.db, read-only)     previous game, team games missed since, team change, NBA starter /
                                              minutes of recent games; NFL snap share (TIMING-UNVERIFIED: the nflverse
                                              snap file has no first-fetch stamp until plan step 2 - never a test input)
Every input carries its source row (pgn-1 news id or box game id), observed_at, and the as-of time; age = as_of -
observed_at (derived at read, so unchanged inputs dedupe). An input with no row is listed in `missing` = UNKNOWN (never
0, never "healthy"). Write-time check: every observed_at <= as_of < event start, else the row is NOT written (counted).

Capture kinds (both point-in-time):
  revision   as_of = the live revision's own made_at (the forecast's forecast_at) - what that forecast could have known
  update     as_of = this run's forecast_at while the same live revision is still current, written ONLY when the inputs
             changed since the last row for that (revision, offer) - news that arrived after made_at (PLAN step 4)

It changes NOTHING else: no forecast, grade, chance, stake, board, card or member page reads these tables (ro1 is never
imported outside this module and forward.py's shadow hook; test_ro1 pins the board bytes with the switch off and on).
ro1_chances / artifact_sha are NULL on every row and are never filled later (append-only): there is no frozen ro-1
artifact, so every row written now is DEVELOPMENT data (PLAN 6.6). A frozen artifact's chances will go to a separate
append-only table keyed by (ro1_inputs.id, artifact_sha), defined with the A15 freeze; the A15 test clock starts only at
the first row scored by that frozen, registered artifact.

Storage: <SPORTS_DATA_DIR>/model/shadow.db
  ro1_snapshots  one row per distinct player input content (sha), append-only
  ro1_inputs     one row per (live revision, offer, as_of) that changed, append-only (UPDATE / DELETE abort by trigger)
  ro1_meta       counters (bytes written, budget / leak / time skips)
Bounded: change-only writes, per-snapshot JSON cap, SPORTS_RO1_MAX_MB byte budget (default 1000 = ~1% of the 105 GB
service disk; ~0.7 KB per offer row on disk (test_run_cost_is_bounded) x ~11k NBA + ~0.5k NFL sm-1 revisions a day
(median, Nov 5-28) plus change-only update rows is ~10 MB a day, so roughly 3 months; reached -> rows skipped and
counted, nothing deleted), SPORTS_RO1_MAX_S time budget per league run (default 60 s), bounded per-run caches.
Off switch SPORTS_SHADOW_RO1=0 (default on: capture only, no member or grading effect). Any error -> skipped and
counted; the sm-1 forecast is never affected.

    python -m sports.model.ro1 status        counts (admin, never member-facing)
    python -m sports.model.ro1 audit [--since ISO] [--out file]   PLAN step 0 coverage audit, read-only, counts only
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .. import config

VERSION = "ro-1"
INPUTS_VERSION = "ro1-inputs-1"
LEAGUES = ("nba", "nfl")
TARGETS = ("prizepicks", "underdog")
MAX_SNAPSHOT_BYTES = 6000
MAX_TEAMMATES = 12
LIST_MAX_AGE_H = 24          # a league injury list unchanged for longer than this is not evidence of "not listed"
ROTATION_GAMES = 10          # NBA rotation = players in the team's last 10 final games
_OFF = ("0", "false", "no", "off")


def enabled():
    return os.environ.get("SPORTS_SHADOW_RO1", "1").strip().lower() not in _OFF


def max_bytes():
    try:
        return int(float(os.environ.get("SPORTS_RO1_MAX_MB", "1000")) * 1_000_000)
    except ValueError:
        return 1_000_000_000


def max_seconds():
    try:
        return float(os.environ.get("SPORTS_RO1_MAX_S", "60"))
    except ValueError:
        return 60.0


def _sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")).hexdigest()


def _dt(s):
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _iso(t):
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _r(x):
    return round(float(x), 9) if isinstance(x, (int, float)) else x


def _raw_event(event_id):
    return str(event_id or "").rsplit(":", 1)[-1]


def ruled_out(payload, start_at=None, lineup=None):
    """The av-1 designation rule (sports/availability.py RULED, the same definite bar as the live hold), on one archived
    entry: True = ESPN ruled him out of this game (lineup inactive / did not play, or a RULED fantasyStatus with a return
    date after the game day); False = listed with a designation that is not a ruling (QUESTIONABLE, DOUBTFUL, GTD,
    IR-R ...) or ruled but expected back by this game; None = no designation (a bare "Out" is not a ruling) - unknown."""
    from .. import availability as av
    if isinstance(lineup, dict) and (lineup.get("active") is False or lineup.get("did_not_play") is True):
        return True
    if not isinstance(payload, dict):
        return None
    fs = str(payload.get("fantasy_status") or "").strip().upper()
    if not fs:
        return None
    if not (fs in av.RULED or fs.startswith("RESERVE")):
        return False
    rd = str(payload.get("return_date") or "").strip()[:10]
    day = av._local_date(start_at) if start_at else None
    if not rd or day is None:
        return None
    return day < rd


def _desig(p):
    """The raw ESPN fields of one entry kept with every derived out/not-out call (so a wrong call is re-derivable)."""
    return {k: (p or {}).get(k) for k in ("status", "fantasy_status", "return_date", "espn_date")}


# ----------------------------------------------------------------------------------------------------------- schema
SCHEMA = """
CREATE TABLE IF NOT EXISTS ro1_snapshots (inputs_sha TEXT PRIMARY KEY, schema TEXT NOT NULL, league TEXT NOT NULL,
  event_id TEXT NOT NULL, player_id TEXT NOT NULL, inputs TEXT NOT NULL, missing TEXT NOT NULL,
  unverified TEXT NOT NULL, role TEXT NOT NULL, first_as_of TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ro1_inputs (id INTEGER PRIMARY KEY AUTOINCREMENT, league TEXT NOT NULL,
  event_id TEXT NOT NULL, start_at TEXT NOT NULL, player_id TEXT NOT NULL, team TEXT, stat TEXT NOT NULL,
  offer_key TEXT NOT NULL, platform TEXT NOT NULL, line REAL NOT NULL, offer_revision TEXT,
  sm1_forecast_id TEXT NOT NULL, made_at TEXT NOT NULL, as_of TEXT NOT NULL, capture TEXT NOT NULL,
  recorded_at TEXT NOT NULL, inputs_sha TEXT NOT NULL, r_flags TEXT NOT NULL, guard_live TEXT,
  base_chances TEXT NOT NULL, ro1_chances TEXT, model_version TEXT NOT NULL, inputs_version TEXT NOT NULL,
  artifact_sha TEXT, sm1_sha TEXT NOT NULL, reads TEXT, UNIQUE (sm1_forecast_id, offer_key, as_of));
CREATE INDEX IF NOT EXISTS ro1_inputs_event ON ro1_inputs (league, event_id);
CREATE TRIGGER IF NOT EXISTS ro1_inputs_no_update BEFORE UPDATE ON ro1_inputs
  BEGIN SELECT RAISE(ABORT, 'ro1_inputs is append-only'); END;
CREATE TRIGGER IF NOT EXISTS ro1_inputs_no_delete BEFORE DELETE ON ro1_inputs
  BEGIN SELECT RAISE(ABORT, 'ro1_inputs is append-only'); END;
CREATE TRIGGER IF NOT EXISTS ro1_snapshots_no_update BEFORE UPDATE ON ro1_snapshots
  BEGIN SELECT RAISE(ABORT, 'ro1_snapshots is append-only'); END;
CREATE TRIGGER IF NOT EXISTS ro1_snapshots_no_delete BEFORE DELETE ON ro1_snapshots
  BEGIN SELECT RAISE(ABORT, 'ro1_snapshots is append-only'); END;
CREATE TABLE IF NOT EXISTS ro1_meta (k TEXT PRIMARY KEY, v TEXT);
CREATE VIEW IF NOT EXISTS ro1_inputs_full AS SELECT i.*, s.inputs, s.missing, s.unverified, s.role
  FROM ro1_inputs i JOIN ro1_snapshots s ON s.inputs_sha = i.inputs_sha;
"""


def db(path=None):
    from . import shadow
    con = shadow.db(path)
    con.executescript(SCHEMA)
    con.commit()
    return con


def _bump(con, k, n):
    if n:
        con.execute("INSERT INTO ro1_meta (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = CAST(v AS INTEGER) + ?",
                    (k, str(n), n))


def _meta(con, k):
    r = con.execute("SELECT v FROM ro1_meta WHERE k = ?", (k,)).fetchone()
    return int(r[0]) if r and str(r[0]).lstrip("-").isdigit() else 0


def news_con(path=None):
    """The pgn-1 archive READ-ONLY (mode=ro: no schema script, no WAL switch), or None when it does not exist."""
    from ..pregame_news import db_path
    p = Path(path) if path else db_path()
    if not p.exists():
        return None
    con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    con.execute("PRAGMA busy_timeout = 5000")
    con.execute("PRAGMA query_only = ON")
    return con


# ------------------------------------------------------------------------------------------------------ pgn-1 reads
class _Lru(dict):
    def __init__(self, cap):
        super().__init__()
        self.cap = cap

    def get_or(self, key, fn):
        if key not in self:
            if len(self) >= self.cap:
                self.pop(next(iter(self)))
            self[key] = fn()
        return self[key]


class News:
    """Point-in-time reads of the pgn-1 archive. Separate bounded caches per read kind (one league list per as-of time,
    one row set per event / team chart and as-of time); per-player reads are not cached (the recorder caches the whole
    player snapshot)."""

    def __init__(self, con, league):
        self.con, self.league = con, league
        self._inj, self._ev, self._td = _Lru(8), _Lru(256), _Lru(256)

    def _latest(self, where, args, at):
        """{(subject, event): row} newest row per subject (and event) observed at or before `at`; tombstones dropped."""
        out = {}
        if self.con is None:
            return out
        q = (f"SELECT id, subject, event, kind, scope, observed_at, payload FROM news WHERE id IN (SELECT MAX(id) FROM "
             f"news WHERE sport = 'sports' AND {where} AND observed_at <= ? GROUP BY subject, event)")
        for r in self.con.execute(q, list(args) + [at]):
            try:
                p = json.loads(r[6])
            except ValueError:
                continue
            if isinstance(p, dict) and not p.get("absent"):
                out[(r[1], r[2])] = {"news_id": r[0], "kind": r[3], "scope": r[4], "observed_at": r[5], "p": p}
        return out

    def injuries(self, at):
        """(league injury list as of `at` {player: row}, newest observed_at of any row of that list <= at)."""
        def f():
            scope = f"league:{self.league}"
            rows = {k[0]: v for k, v in self._latest("event = '' AND kind = 'injury' AND scope = ?", [scope],
                                                     at).items()}
            last = self.con.execute("SELECT MAX(observed_at) FROM news WHERE sport = 'sports' AND event = '' AND "
                                    "kind = 'injury' AND scope = ? AND observed_at <= ?",
                                    (scope, at)).fetchone()[0] if self.con else None
            return rows, last
        return self._inj.get_or(at, f)

    def event_rows(self, event_id, at):
        """({(kind, player): row} game_injury + lineup rows of one event as of `at`, newest observed_at of them)."""
        raw = _raw_event(event_id)

        def f():
            rows = {}
            for kind in ("game_injury", "lineup"):
                for (subj, _), v in self._latest("event = ? AND kind = ?", [raw, kind], at).items():
                    rows[(kind, subj)] = v
            last = self.con.execute("SELECT MAX(observed_at) FROM news WHERE sport = 'sports' AND event = ? AND "
                                    "kind IN ('game_injury', 'lineup') AND observed_at <= ?",
                                    (raw, at)).fetchone()[0] if self.con else None
            return rows, last
        return self._ev.get_or((raw, at), f)

    def depth_of(self, player_id, at):
        """The player's current depth row as of `at`: the newest row per team chart (scope), tombstones dropped, then
        the most recently observed of those (a traded player's old-team tombstone never hides his new-team row)."""
        if self.con is None:
            return None
        best = None
        for r in self.con.execute("SELECT id, scope, observed_at, payload FROM news WHERE id IN (SELECT MAX(id) FROM news "
                                  "WHERE sport = 'sports' AND subject = ? AND kind = 'depth' AND observed_at <= ? "
                                  "GROUP BY scope)", (str(player_id), at)):
            try:
                p = json.loads(r[3])
            except ValueError:
                continue
            if isinstance(p, dict) and not p.get("absent") and (best is None or (r[2], r[0]) > (best["observed_at"],
                                                                                              best["news_id"])):
                best = {"news_id": r[0], "scope": r[1], "observed_at": r[2], "p": p}
        return best

    def team_depth(self, scope, at):
        return self._td.get_or((scope, at), lambda: {k[0]: v for k, v in self._latest(
            "event = '' AND kind = 'depth' AND scope = ?", [scope], at).items()})


# --------------------------------------------------------------------------------------------------- box history
class Box:
    """Point-in-time own box history (history.db, read-only queries): only final games that started at least
    datasets.KNOWN_AFTER_H hours before the as-of time - sm-1's own rule for a known box row."""

    def __init__(self, hcon, league, cache_max=4096):
        from . import datasets
        self.hcon, self.league = hcon, league
        self.lag = timedelta(hours=datasets.KNOWN_AFTER_H[league])
        self._c, self.cache_max = {}, cache_max
        self._team_games = None

    def _cached(self, key, fn):
        if key not in self._c:
            if len(self._c) >= self.cache_max:
                self._c.pop(next(iter(self._c)))
            self._c[key] = fn()
        return self._c[key]

    def cut(self, at):
        return _iso(_dt(at) - self.lag)

    def player_games(self, box_pid, at, n=10):
        """Newest n known rows of the player: [(game_id, start_utc, team, starter, played, min | offense_pct, snaps)]."""
        cut = self.cut(at)

        def f():
            if self.league == "nba":
                q = ("SELECT p.game_id, g.start_utc, p.team, p.starter, p.played, p.min, NULL FROM nba_pg p JOIN games g "
                     "ON g.league = 'nba' AND g.game_id = p.game_id WHERE p.player_id = ? AND g.status = 'final' AND "
                     "g.start_utc <= ? ORDER BY g.start_utc DESC LIMIT ?")
            else:
                q = ("SELECT p.game_id, g.start_utc, p.team, NULL, NULL, p.offense_pct, p.offense_snaps FROM nfl_pg p "
                     "JOIN games g ON g.league = 'nfl' AND g.game_id = p.game_id WHERE p.player_id = ? AND "
                     "g.status = 'final' AND g.start_utc <= ? ORDER BY g.start_utc DESC LIMIT ?")
            return [tuple(r) for r in self.hcon.execute(q, (str(box_pid), cut, n))]
        return self._cached(("pg", str(box_pid), cut, n), f)

    def team_games(self, team, after, at):
        """Start times of the team's final games with after < start <= cut(at)."""
        if self._team_games is None:
            self._team_games = {}
            for s, h, a in self.hcon.execute("SELECT start_utc, home, away FROM games WHERE league = ? AND "
                                             "status = 'final' AND start_utc IS NOT NULL", (self.league,)):
                self._team_games.setdefault(h, []).append(s)
                self._team_games.setdefault(a, []).append(s)
        cut = self.cut(at)
        return [s for s in self._team_games.get(team, ()) if (after is None or s > after) and s <= cut]

    def rotation(self, team, at):
        """NBA: {player_id: mean minutes} over the team's last ROTATION_GAMES known games (played rows only)."""
        cut = self.cut(at)

        def f():
            gids = [r[0] for r in self.hcon.execute(
                "SELECT game_id FROM games WHERE league = 'nba' AND status = 'final' AND start_utc <= ? AND "
                "(home = ? OR away = ?) ORDER BY start_utc DESC LIMIT ?", (cut, team, team, ROTATION_GAMES))]
            if not gids:
                return {}, []
            tot, cnt = {}, {}
            for pid, mins, played in self.hcon.execute(
                    f"SELECT player_id, min, played FROM nba_pg WHERE team = ? AND game_id IN "
                    f"({','.join('?' * len(gids))})", [team] + gids):
                tot[pid] = tot.get(pid, 0.0) + (float(mins) if played and mins is not None else 0.0)
                cnt[pid] = cnt.get(pid, 0) + 1
            return {p: tot[p] / len(gids) for p in tot}, gids
        return self._cached(("rot", team, cut), f)


# ------------------------------------------------------------------------------------------------------- snapshot
def _src(kind, row):
    return {"src_kind": kind, "news_id": row["news_id"], "observed_at": row["observed_at"]}


def snapshot(league, news, box, player_id, box_pid, event_id, start_at, as_of, box_team=None):
    """The point-in-time role inputs of one (player, event) as of `as_of`.
    -> (inputs, missing, unverified, role, reads). inputs = {name: {value, src_kind, news_id | game_id, observed_at}};
    no age (derived at read: as_of - observed_at). `reads` = the newest change of the league injury list / of this
    event's game reads as of as_of: the evidence behind every "not_listed" value. It is kept OUT of the hashed snapshot
    (stored per row), so a change to an unrelated player's entry never rewrites every player's inputs."""
    inputs, missing, unverified, role = {}, [], [], {}
    # --- league injury report entry
    inj, list_last = news.injuries(as_of)
    fresh = bool(list_last and _dt(list_last) >= _dt(as_of) - timedelta(hours=LIST_MAX_AGE_H))
    row = inj.get(str(player_id))
    if row:
        p = row["p"]
        inputs["injury"] = {"value": {k: p.get(k) for k in ("status", "fantasy_status", "type", "detail", "return_date",
                                                              "espn_date")}, **_src("pgn1:injury", row)}
        role["injury_out"] = ruled_out(p, start_at)
    elif fresh:
        inputs["injury"] = {"value": "not_listed", "src_kind": "pgn1:injury_list", "news_id": None,
                            "observed_at": None, "evidence": "reads.injury_list_last_change_at"}
        role["injury_out"] = False
    else:
        missing.append("injury")
        role["injury_out"] = None
    # --- game injury list + lineup flags of this event
    ev_rows, ev_last = news.event_rows(event_id, as_of)
    gi = ev_rows.get(("game_injury", str(player_id)))
    lu = ev_rows.get(("lineup", str(player_id)))
    if gi:
        inputs["game_injury"] = {"value": {k: gi["p"].get(k) for k in ("status", "type", "detail")},
                                 **_src("pgn1:game_injury", gi)}
    elif ev_last:
        inputs["game_injury"] = {"value": "not_listed", "src_kind": "pgn1:event_read", "news_id": None,
                                 "observed_at": None, "evidence": "reads.event_last_change_at"}
    else:
        missing.append("game_injury")
    if lu:
        inputs["lineup"] = {"value": {k: lu["p"].get(k) for k in ("starter", "active", "did_not_play")},
                            **_src("pgn1:lineup", lu)}
        role["starter_now"] = lu["p"].get("starter")
        role["inactive"] = (lu["p"].get("active") is False) or bool(lu["p"].get("did_not_play"))
    else:
        missing.append("lineup")
        role["starter_now"], role["inactive"] = None, None
    # --- depth chart: now, and at his previous game
    games = box.player_games(box_pid, as_of)
    prev = games[0] if games else None
    d = news.depth_of(player_id, as_of)
    if d and d["p"]:
        inputs["depth"] = {"value": {k: d["p"].get(k) for k in ("team", "pos", "depth", "role")},
                           **_src("pgn1:depth", d), "scope": d["scope"]}
        role["depth_rank"], role["depth_pos"] = d["p"].get("depth"), d["p"].get("pos")
    else:
        missing.append("depth")
        role["depth_rank"] = role["depth_pos"] = None
    if prev:
        dp = news.depth_of(player_id, prev[1])
        if dp and dp["p"]:
            inputs["depth_prev_game"] = {"value": {k: dp["p"].get(k) for k in ("team", "pos", "depth")},
                                         **_src("pgn1:depth", dp), "at": prev[1]}
            role["depth_rank_prev"] = dp["p"].get("depth")
        else:
            missing.append("depth_prev_game")
            role["depth_rank_prev"] = None
    else:
        missing.append("depth_prev_game")
        role["depth_rank_prev"] = None
    # --- higher-ranked teammates at the same depth position (their own status as of as_of)
    if d and d["p"] and d["p"].get("depth") is not None:
        mates = []
        for subj, tr in news.team_depth(d["scope"], as_of).items():
            tp = tr["p"]
            if subj == str(player_id) or tp.get("pos") != d["p"].get("pos"):
                continue
            try:
                higher = float(tp.get("depth")) < float(d["p"].get("depth"))
            except (TypeError, ValueError):
                continue
            if not higher:
                continue
            ti = inj.get(subj)
            tl = ev_rows.get(("lineup", subj))
            out = ruled_out(ti["p"] if ti else None, start_at, tl["p"] if tl else None)
            if out is None and ti is None and tl is None and fresh:
                out = False                                     # not on a fresh list (evidence: reads)
            mates.append({"player_id": subj, "depth": tp.get("depth"), "depth_news_id": tr["news_id"],
                          "desig": _desig(ti["p"]) if ti else None,
                          "status_news_id": ti["news_id"] if ti else None,
                          "lineup_news_id": tl["news_id"] if tl else None, "out": out,
                          "observed_at": max(x for x in (tr["observed_at"], (ti or {}).get("observed_at"),
                                                         (tl or {}).get("observed_at")) if x)})
        mates = sorted(mates, key=lambda m: (m["depth"] if isinstance(m["depth"], (int, float)) else 99,
                                             m["player_id"]))[:MAX_TEAMMATES]
        inputs["higher_rank_teammates"] = {"value": mates, "src_kind": "pgn1:depth+injury+lineup", "news_id": None,
                                           "observed_at": max([m["observed_at"] for m in mates] + [d["observed_at"]])}
        outs = [m["out"] for m in mates]
        role["higher_rank_out"] = True if any(o is True for o in outs) else (None if any(o is None for o in outs)
                                                                            else False)
    else:
        role["higher_rank_out"] = None
    # --- own box history (PIT_OWN)
    if prev:
        team = box_team or prev[2]
        inputs["prev_game"] = {"value": {"game_id": prev[0], "team": prev[2]}, "src_kind": "box", "game_id": prev[0],
                               "observed_at": prev[1]}
        missed = box.team_games(team, prev[1], as_of) if team else None
        if missed is not None:
            inputs["team_games_missed"] = {"value": len(missed), "src_kind": "box:games", "game_id": None,
                                           "observed_at": max(missed) if missed else prev[1]}
        role["team_games_missed"] = len(missed) if missed is not None else None
        changed = [g for g in games if g[2] != team]
        role["team_change"] = bool(changed) if team else None
        if team and changed:
            first_new = [g for g in games if g[2] == team]
            inputs["team_change"] = {"value": {"from": changed[0][2], "to": team,
                                               "first_game_with_team": first_new[-1][1] if first_new else None},
                                     "src_kind": "box", "game_id": changed[0][0], "observed_at": changed[0][1]}
        if league == "nba":
            played = [g for g in games if g[4]]
            if played:
                inputs["starter_prev"] = {"value": played[0][3], "src_kind": "box", "game_id": played[0][0],
                                          "observed_at": played[0][1]}
                role["starter_prev"] = played[0][3]
                l3 = [g[5] for g in played[:3] if g[5] is not None]
                l10 = [g[5] for g in played[:10] if g[5] is not None]
                inputs["min_recent"] = {"value": {"l3": round(sum(l3) / len(l3), 3) if l3 else None,
                                                  "l10": round(sum(l10) / len(l10), 3) if l10 else None,
                                                  "n": len(l10)},
                                        "src_kind": "box", "game_id": played[0][0], "observed_at": played[0][1]}
            else:
                missing += ["starter_prev", "min_recent"]
                role["starter_prev"] = None
        else:
            snaps = [g[5] for g in games if g[5] is not None]
            if snaps:
                l3, ew = snaps[:3], snaps[:8]
                unverified.append({"name": "snap_share", "value": {"l3": round(sum(l3) / len(l3), 4),
                                                                   "l8": round(sum(ew) / len(ew), 4), "n": len(ew)},
                                   "src_kind": "nflverse snap_counts", "game_id": games[0][0],
                                   "timing": "retrospective, timing-unverified (no first-fetch stamp; plan step 2)"})
                role["snap_shift_unverified"] = round(sum(l3) / len(l3) - sum(ew) / len(ew), 4)
            else:
                missing.append("snap_share")
                role["snap_shift_unverified"] = None
    else:
        missing += ["prev_game", "team_games_missed"]
        role["team_games_missed"] = role["team_change"] = None
        if league == "nba":
            role["starter_prev"] = None
    # --- NBA rotation teammates listed Out (minutes share)
    if league == "nba":
        team = box_team or (prev[2] if prev else None)
        rot, gids = box.rotation(team, as_of) if team else ({}, [])
        if rot:
            total = sum(rot.values())
            outs, unknown, unk = [], 0.0, []
            for pid, m in sorted(rot.items(), key=lambda x: (-x[1], x[0])):
                if pid == str(box_pid) or m <= 0:
                    continue
                ti = inj.get(pid)
                tl = ev_rows.get(("lineup", pid))
                o = ruled_out(ti["p"] if ti else None, start_at, tl["p"] if tl else None)
                if o is None and ti is None and tl is None and fresh:
                    o = False                                   # not on a fresh list (evidence: reads)
                if o is None:
                    unknown += m
                    if ti is not None:                          # listed without a ruling: kept raw
                        unk.append({"player_id": pid, "min": round(m, 3), "desig": _desig(ti["p"]),
                                    "status_news_id": ti["news_id"], "observed_at": ti["observed_at"]})
                elif o:
                    outs.append({"player_id": pid, "min": round(m, 3), "desig": _desig(ti["p"]) if ti else None,
                                 "status_news_id": ti["news_id"] if ti else None,
                                 "lineup_news_id": tl["news_id"] if tl else None,
                                 "observed_at": max(x for x in ((ti or {}).get("observed_at"),
                                                                (tl or {}).get("observed_at")) if x)})
            share = round(sum(o["min"] for o in outs) / total, 4) if total > 0 else None
            inputs["teammates_out"] = {"value": {"out": outs[:MAX_TEAMMATES], "unknown": unk[:MAX_TEAMMATES],
                                                 "out_min_share": share,
                                                 "unknown_min_share": round(unknown / total, 4) if total else None,
                                                 "rotation_games": len(gids), "list_fresh": fresh},
                                       "src_kind": "pgn1:injury+lineup x box:minutes", "news_id": None,
                                       "observed_at": max([o["observed_at"] for o in outs + unk], default=None)}
            role["teammates_out_share"] = share if unknown == 0 else None     # any unknown status -> unknown share
        else:
            missing.append("teammates_out")
            role["teammates_out_share"] = None
    reads = {"injury_list_last_change_at": list_last, "event_last_change_at": ev_last}
    return inputs, sorted(set(missing)), unverified, role, reads


def check_times(inputs, as_of, start_at, reads=None):
    """The write-time leakage check (PLAN 5): every observed_at (and every read time behind a "not_listed") <= as_of <
    start_at. -> None or the failing name."""
    a, s = _dt(as_of), _dt(start_at)
    if a is None or s is None or not a < s:
        return "as_of_not_before_start"
    for name, t in (reads or {}).items():
        if t is not None and (_dt(t) is None or _dt(t) > a):
            return name
    for name, v in inputs.items():
        ob = v.get("observed_at")
        if ob is not None and (_dt(ob) is None or _dt(ob) > a):
            return name
        for m in (v.get("value") if isinstance(v.get("value"), list) else ()):
            if isinstance(m, dict) and m.get("observed_at") and _dt(m["observed_at"]) > a:
                return name
    return None


def rg_recompute(mu, line, chances):
    """The rg-1203 rule recomputed from the RAW sm-1 chance (the live board holds on its calibrated chance, so this is
    labelled basis raw_sm1). Thresholds read from board_view, the live source of truth; guard flag state recorded."""
    from .. import board_view as bv
    try:
        line = float(line)
        top = max((float(c) for c in chances if isinstance(c, (int, float))), default=None)
        code = None
        if mu is not None and line >= bv.ROLE_MIN_LINE and top is not None and top >= bv.ROLE_P - 1e-12:
            code = "role_low" if mu < bv.ROLE_LOW * line else ("role_high" if mu > bv.ROLE_HIGH * line else None)
        return {"rg_raw": code, "basis": "raw_sm1", "guard_on": bv.role_guard_on()}
    except Exception:                                                 # noqa: BLE001
        return None


# ----------------------------------------------------------------------------------------------------------- record
class Recorder:
    """One per NBA / NFL forecast_league call; market() after sm-1 stored that market's forecasts."""

    def __init__(self, league, hcon, forecast_at, sm1_sha, path=None, news_path=None):
        self.league, self.forecast_at, self.sm1_sha = league, forecast_at, sm1_sha
        self.written = {"revision": 0, "update": 0}
        self.counts = {"unchanged_inputs": 0, "leak_rejected": 0, "budget_skipped": 0, "time_skipped": 0,
                       "errors": 0, "snapshot_too_big": 0, "no_made_at": 0}
        self.skipped = {}
        self.t0 = time.monotonic()
        self.spent = 0.0
        self.con = db(path)
        self.ncon = news_con(news_path)
        self.news = News(self.ncon, league)
        self.box = Box(hcon, league)
        self._snap = {}
        self._made = {}
        self._flushed = {}
        self._bytes = _meta(self.con, "bytes_written")

    def _snapshot(self, o, box_pid, box_team, event_id, start_at, as_of):
        key = (event_id, o.player_id, as_of)
        if key not in self._snap:
            if len(self._snap) >= 4096:
                self._snap.pop(next(iter(self._snap)))
            inputs, missing, unverified, role, reads = snapshot(self.league, self.news, self.box, o.player_id,
                                                                box_pid, event_id, start_at, as_of, box_team)
            body = {"schema": INPUTS_VERSION, "league": self.league, "event_id": event_id, "player_id": o.player_id,
                    "inputs": inputs, "missing": missing, "unverified": unverified, "role": role}
            sha = _sha(body)[:32]                          # reads (list freshness times) deliberately not hashed
            self._snap[key] = (sha, body, check_times(inputs, as_of, start_at, reads), reads)
        return self._snap[key]

    def _made_at(self, scon, fid, status, fc):
        if status == "inserted":
            return fc.forecast_at
        if fid not in self._made:
            r = scon.execute("SELECT known_at FROM records WHERE record_id = ?", (fid,)).fetchone() if scon else None
            self._made[fid] = r[0] if r else None
        return self._made[fid]

    def _write(self, o, rid, fid, made_at, as_of, capture, start_at, team, snap, fc):
        sha, body, _, reads = snap
        enc = {k: json.dumps(body[k], sort_keys=True, separators=(",", ":"), default=str)
               for k in ("inputs", "missing", "unverified", "role")}
        size = sum(len(v) for v in enc.values())
        if size > MAX_SNAPSHOT_BYTES:
            self.counts["snapshot_too_big"] += 1
            enc["inputs"] = json.dumps({"truncated": True, "bytes": size, "sha": sha}, separators=(",", ":"))
        if self._bytes >= max_bytes():
            self.counts["budget_skipped"] += 1
            return False
        n = self.con.execute("INSERT OR IGNORE INTO ro1_snapshots VALUES (?,?,?,?,?,?,?,?,?,?)",
                             (sha, INPUTS_VERSION, self.league, body["event_id"], body["player_id"], enc["inputs"],
                              enc["missing"], enc["unverified"], enc["role"], as_of)).rowcount
        chances = (fc.p_over, fc.p_under, fc.p_over_given_no_push, fc.p_under_given_no_push)
        guard = rg_recompute(fc.projection_mean, o.line, chances)
        # per-offer flags only (H = the rg-1203 rule on this line + chance); the role-change components are raw values in
        # the snapshot's role block - R thresholds are frozen at A15 registration, never here
        r_flags = {"rg_raw": (guard or {}).get("rg_raw")}
        base = {"p_over": _r(fc.p_over), "p_under": _r(fc.p_under), "p_push": _r(fc.p_push),
                "mu": _r(fc.projection_mean), "chosen_side": fc.chosen_side}
        row = (self.league, o.event_id, start_at, o.player_id, team, o.stat, f"{o.platform}:{o.offer_id}",
               o.platform, float(o.line), rid, fid, made_at, as_of, capture, _now(), sha,
               json.dumps(r_flags, sort_keys=True), json.dumps(guard, sort_keys=True) if guard else None,
               json.dumps(base, sort_keys=True, default=float), None, VERSION, INPUTS_VERSION, None, self.sm1_sha,
               json.dumps(reads, sort_keys=True))
        m = self.con.execute("INSERT OR IGNORE INTO ro1_inputs (league, event_id, start_at, player_id, team, stat, "
                             "offer_key, platform, line, offer_revision, sm1_forecast_id, made_at, as_of, capture, "
                             "recorded_at, inputs_sha, r_flags, guard_live, base_chances, ro1_chances, model_version, "
                             "inputs_version, artifact_sha, sm1_sha, reads) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,"
                             "?,?,?,?,?)", row).rowcount
        added = (sum(len(v) for v in enc.values()) if n else 0) + (sum(len(str(x)) for x in row) if m else 0)
        self._bytes += added
        _bump(self.con, "bytes_written", added)
        if m:
            self.written[capture] += 1
        return bool(m)

    def market(self, scon, market, items, events):
        """items: [(offer record id, offer, (box game id, box player id), box team, sm-1 forecast id, put status,
        sm-1 Forecast)] - sm-1 rows of this market that were stored (inserted) or are the current live revision
        (unchanged). Reads only; writes only ro1_* tables."""
        if not items:
            return 0
        t = time.monotonic()
        n = 0
        try:
            for rid, o, gk, team, fid, status, fc in items:
                if self.spent + (time.monotonic() - t) >= max_seconds():
                    self.counts["time_skipped"] += 1
                    continue
                if o.platform not in TARGETS or status not in ("inserted", "unchanged", "duplicate"):
                    continue
                try:
                    ev = events.get(o.event_id)
                    start_at = ev.start_utc if ev else None
                    made_at = self._made_at(scon, fid, status, fc)
                    if _dt(made_at) is None:
                        self.counts["no_made_at"] += 1             # live revision not in the hot store (archived)
                        continue
                    if _dt(start_at) is None or _dt(made_at) >= _dt(start_at):
                        continue
                    last = self.con.execute("SELECT inputs_sha FROM ro1_inputs WHERE sm1_forecast_id = ? AND "
                                            "offer_key = ? ORDER BY id DESC LIMIT 1",
                                            (fid, f"{o.platform}:{o.offer_id}")).fetchone()
                    if last is None:                              # first sight of this revision: as of its made_at
                        snap = self._snapshot(o, gk[1], team, o.event_id, start_at, made_at)
                        if snap[2]:
                            self.counts["leak_rejected"] += 1
                            continue
                        n += self._write(o, rid, fid, made_at, made_at, "revision", start_at, team, snap, fc)
                        last = (snap[0],)
                    if _dt(self.forecast_at) != _dt(made_at) and _dt(self.forecast_at) < _dt(start_at):
                        snap = self._snapshot(o, gk[1], team, o.event_id, start_at, self.forecast_at)
                        if snap[2]:
                            self.counts["leak_rejected"] += 1
                        elif snap[0] != last[0]:
                            n += self._write(o, rid, fid, made_at, self.forecast_at, "update", start_at, team, snap,
                                             fc)
                        else:
                            self.counts["unchanged_inputs"] += 1
                except Exception as e:                            # noqa: BLE001 - one row never stops the rest
                    self.counts["errors"] += 1
                    self.skipped[market] = f"{type(e).__name__}: {str(e)[:160]}"
            self._flush()
            self.con.commit()
        except Exception as e:                                    # noqa: BLE001 - shadow never breaks sm-1
            self.skipped[market] = f"{type(e).__name__}: {str(e)[:160]}"
            try:
                self.con.rollback()
            except Exception:                                     # noqa: BLE001
                pass
        finally:
            self.spent += time.monotonic() - t
        return n

    def _flush(self):
        """Add this recorder's new skip / reject counts to ro1_meta (each increment once)."""
        for k in ("budget_skipped", "leak_rejected", "time_skipped", "errors"):
            _bump(self.con, k, self.counts[k] - self._flushed.get(k, 0))
            self._flushed[k] = self.counts[k]

    def close(self):
        for c in (self.con, self.ncon):
            try:
                if c is not None:
                    c.close()
            except Exception:                                     # noqa: BLE001
                pass
        return {"model_version": VERSION, "inputs_version": INPUTS_VERSION, "enabled": enabled(),
                "news_archive": self.ncon is not None, "written": dict(self.written), **self.counts,
                "skipped": self.skipped, "spent_s": round(self.spent, 3), "bytes_written_total": self._bytes,
                "budget_bytes": max_bytes()}


def rows(path=None, league=None, limit=1000):
    """Read helper (admin / research): ro1_inputs_full rows with age_s per input derived as as_of - observed_at."""
    p = Path(path) if path else config.DATA_DIR / "model" / "shadow.db"
    if not p.exists():
        return []
    con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'ro1_inputs_full'").fetchone():
            return []
        q = "SELECT * FROM ro1_inputs_full" + (" WHERE league = ?" if league else "") + " ORDER BY id LIMIT ?"
        out = []
        for r in con.execute(q, ([league] if league else []) + [limit]):
            d = dict(r)
            inp = json.loads(d["inputs"])
            a = _dt(d["as_of"])
            reads = json.loads(d["reads"]) if d.get("reads") else {}
            for v in inp.values():
                if not isinstance(v, dict):
                    continue
                ob = v.get("observed_at") or reads.get(str(v.get("evidence") or "").split(".", 1)[-1])
                if ob and _dt(ob):
                    v["age_s"] = int((a - _dt(ob)).total_seconds())
            d["inputs"] = inp
            for k in ("missing", "unverified", "role", "r_flags", "guard_live", "base_chances", "reads"):
                d[k] = json.loads(d[k]) if d.get(k) else None
            out.append(d)
        return out
    finally:
        con.close()


def status(path=None):
    out = {"model_version": VERSION, "inputs_version": INPUTS_VERSION, "enabled": enabled(),
           "display": "never (shadow capture only)", "artifact": None, "counts": {}, "meta": {}}
    p = Path(path) if path else config.DATA_DIR / "model" / "shadow.db"
    if not p.exists():
        return out
    con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'ro1_inputs'").fetchone():
            return out
        for lg, cap, n, ev, first, last in con.execute(
                "SELECT league, capture, COUNT(*), COUNT(DISTINCT event_id), MIN(recorded_at), MAX(recorded_at) "
                "FROM ro1_inputs GROUP BY 1, 2"):
            out["counts"][f"{lg}:{cap}"] = {"rows": n, "events": ev, "first": first, "last": last}
        out["snapshots"] = con.execute("SELECT COUNT(*) FROM ro1_snapshots").fetchone()[0]
        out["meta"] = {k: v for k, v in con.execute("SELECT k, v FROM ro1_meta")}
    finally:
        con.close()
    return out


# ---------------------------------------------------------------------------------------------- step 0 audit
def _q(xs, ps=(0.1, 0.25, 0.5, 0.75, 0.9)):
    xs = sorted(x for x in xs if x is not None)
    return {"n": len(xs), **{f"q{int(p * 100):02d}": round(xs[min(len(xs) - 1, int(p * len(xs)))], 1) for p in ps}} \
        if xs else {"n": 0}


def audit(data_dir=None, news_path=None, since="2026-11-05T00:00:00Z", leagues=LEAGUES, max_props=200000):
    """PLAN step 0 coverage audit - READ-ONLY, COUNTS ONLY (no outcome, settlement or grade is read).
    Population per league: the LAST sm-1 revision of every PrizePicks / Underdog offer identity (platform, offer id)
    made since `since` (model/forecasts.db inputs = stored revisions; sm-1 never forecasts a started event).
    Reports: pgn-1 rows per kind per day; per prop the depth / injury-list / lineup evidence observed at or before that
    revision's made_at and before the start, with ages (time since the row last CHANGED - the archive is change-only);
    per game the lineup / game-injury reads before the start, their lead, and whether ESPN filled starter flags
    pregame; the share of props whose last revision was made AFTER the event's first lineup read (step 4); the lag
    from an injury designation change to the next depth-chart change of that player; budget_skipped."""
    from .. import store
    root = Path(data_dir) if data_dir else config.DATA_DIR
    ncon = news_con(news_path)
    out = {"schema": "ro1-audit-1", "since": since, "generated_at": _now(), "news_archive": ncon is not None,
           "read_only": True, "outcomes_read": False, "leagues": {}}
    if ncon is None:
        return out
    out["pgn1_meta"] = {k: v for k, v in ncon.execute("SELECT k, v FROM meta")}
    fdb = root / "model" / "forecasts.db"
    icon = sqlite3.connect(fdb.resolve().as_uri() + "?mode=ro", uri=True) if fdb.exists() else None
    with store.opened(root / "canonical.db", read_only=True) as scon:
        for lg in leagues:
            L = out["leagues"][lg] = {}
            per_day = {}
            for kind, day, n in ncon.execute("SELECT kind, substr(observed_at, 1, 10), COUNT(*) FROM news WHERE "
                                             "sport = 'sports' AND league = ? AND observed_at >= ? GROUP BY 1, 2",
                                             (lg, since)):
                per_day.setdefault(kind, {})[day] = n
            L["rows_per_kind"] = {k: {"total": sum(v.values()), "days": len(v), "per_day": _q(list(v.values()))}
                                  for k, v in per_day.items()}
            if icon is None:
                L["props"] = "no forecasts.db"
                continue
            last = {}
            for rid, fat, pol in icon.execute("SELECT offer_record_id, forecast_at, policy_json FROM inputs WHERE "
                                              "model_version = 'sm-1' AND league = ? AND forecast_at >= ?", (lg, since)):
                parts = str(rid).split(":")
                ident = ":".join(parts[1:-2]) if len(parts) > 3 else str(rid)       # offer:<platform>:<id>:rN:<h>
                if ident not in last or fat > last[ident][1]:
                    last[ident] = (rid, fat, pol)
            starts = {e.event_id: e.start_utc for _, e in store.events(scon, lg)}
            ev_cache, props, games = {}, [], {}
            for ident, (rid, made, pol) in list(last.items())[:max_props]:
                r = scon.execute("SELECT event_id, player_id, platform, stat, line FROM records WHERE record_id = ?",
                                 (rid,)).fetchone() or store._archive().row_by_record_id(scon, rid)
                if r is None or r["platform"] not in TARGETS:
                    continue
                start = starts.get(r["event_id"])
                if not start or not made < start:
                    continue
                try:
                    side = (json.loads(pol) or {}).get("chosen_side") if pol else None
                except ValueError:
                    side = None
                raw = _raw_event(r["event_id"])
                if raw not in ev_cache:
                    rows_ev = ncon.execute("SELECT kind, subject, observed_at, payload FROM news WHERE sport = 'sports' "
                                           "AND event = ? AND kind IN ('lineup', 'game_injury') AND observed_at < ? "
                                           "ORDER BY observed_at", (raw, start)).fetchall()
                    first = {}
                    starter_filled = False
                    pl = {}
                    for kind, subj, obs, payload in rows_ev:
                        first.setdefault(kind, obs)
                        if kind == "lineup":
                            try:
                                p = json.loads(payload)
                            except ValueError:
                                p = {}
                            pl.setdefault(subj, []).append((obs, p.get("starter")))
                            starter_filled = starter_filled or p.get("starter") is not None
                    ev_cache[raw] = (first, starter_filled, pl)
                    lead = {k: (_dt(start) - _dt(v)).total_seconds() / 60 for k, v in first.items()}
                    games[raw] = {"lineup_lead_min": lead.get("lineup"), "game_injury_lead_min": lead.get("game_injury"),
                                  "starter_filled": starter_filled, "rows": len(rows_ev)}
                first, starter_filled, pl = ev_cache[raw]
                dep = ncon.execute("SELECT observed_at, payload FROM news WHERE sport = 'sports' AND subject = ? AND "
                                   "kind = 'depth' AND observed_at <= ? ORDER BY observed_at DESC, id DESC LIMIT 1",
                                   (r["player_id"], made)).fetchone()
                dep_ok = bool(dep) and not (json.loads(dep[1]) or {}).get("absent")
                inj = ncon.execute("SELECT observed_at, payload FROM news WHERE sport = 'sports' AND subject = ? AND "
                                   "kind = 'injury' AND observed_at <= ? ORDER BY observed_at DESC, id DESC LIMIT 1",
                                   (r["player_id"], made)).fetchone()
                inj_listed = bool(inj) and not (json.loads(inj[1]) or {}).get("absent")
                lst = ncon.execute("SELECT MAX(observed_at) FROM news WHERE sport = 'sports' AND event = '' AND "
                                   "kind = 'injury' AND scope = ? AND observed_at <= ?", (f"league:{lg}", made)).fetchone()[0]
                own = pl.get(r["player_id"], [])
                props.append({
                    "side": side is not None, "lead_min": (_dt(start) - _dt(made)).total_seconds() / 60,
                    "depth_at_made": dep_ok, "depth_age_h": (_dt(made) - _dt(dep[0])).total_seconds() / 3600 if dep_ok
                    else None,
                    "injury_listed_at_made": inj_listed,
                    "injury_list_fresh_24h": bool(lst) and _dt(lst) >= _dt(made) - timedelta(hours=LIST_MAX_AGE_H),
                    "list_age_h": (_dt(made) - _dt(lst)).total_seconds() / 3600 if lst else None,
                    "own_lineup_prestart": bool(own), "own_lineup_at_made": any(o <= made for o, _ in own),
                    "own_starter_flag_prestart": any(f is not None for _, f in own),
                    "event_lineup_prestart": "lineup" in first,
                    "made_after_first_lineup": "lineup" in first and made >= first["lineup"],
                    "made_after_first_game_injury": "game_injury" in first and made >= first["game_injury"]})

            def share(key, sub=None):
                rows_ = [p for p in props if sub is None or p["side"]]
                return round(sum(1 for p in rows_ if p[key]) / len(rows_), 4) if rows_ else None
            keys = ("depth_at_made", "injury_listed_at_made", "injury_list_fresh_24h", "own_lineup_prestart",
                    "own_lineup_at_made", "own_starter_flag_prestart", "event_lineup_prestart",
                    "made_after_first_lineup", "made_after_first_game_injury")
            L["props"] = {"n": len(props), "with_side": sum(1 for p in props if p["side"]),
                          "share_all": {k: share(k) for k in keys}, "share_with_side": {k: share(k, 1) for k in keys},
                          "last_revision_lead_min": _q([p["lead_min"] for p in props]),
                          "depth_age_h_at_made": _q([p["depth_age_h"] for p in props]),
                          "injury_list_age_h_at_made": _q([p["list_age_h"] for p in props])}
            gs = list(games.values())
            L["games"] = {"n": len(gs),
                          "with_lineup_prestart": sum(1 for g in gs if g["lineup_lead_min"] is not None),
                          "with_game_injury_prestart": sum(1 for g in gs if g["game_injury_lead_min"] is not None),
                          "starter_filled_prestart": sum(1 for g in gs if g["starter_filled"]),
                          "first_lineup_lead_min": _q([g["lineup_lead_min"] for g in gs]),
                          "first_game_injury_lead_min": _q([g["game_injury_lead_min"] for g in gs])}
            lags, never = [], 0
            chg = ncon.execute("SELECT subject, observed_at, payload FROM news WHERE sport = 'sports' AND league = ? AND "
                               "kind = 'injury' AND observed_at >= ? ORDER BY subject, observed_at, id",
                               (lg, since)).fetchall()
            prev = {}
            for subj, obs, payload in chg:
                try:
                    st = str((json.loads(payload) or {}).get("fantasy_status") or "").strip().upper()
                except ValueError:
                    continue
                from .. import availability as av
                ruled = st in av.RULED or st.startswith("RESERVE")
                was = prev.get(subj)
                prev[subj] = ruled
                if was is None or was or not ruled:              # only a change INTO a ruling designation
                    continue
                d = ncon.execute("SELECT observed_at FROM news WHERE sport = 'sports' AND subject = ? AND kind = "
                                 "'depth' AND observed_at > ? ORDER BY observed_at LIMIT 1", (subj, obs)).fetchone()
                if d and _dt(d[0]) - _dt(obs) <= timedelta(days=7):
                    lags.append((_dt(d[0]) - _dt(obs)).total_seconds() / 3600)
                else:
                    never += 1
            L["depth_change_after_ruled_out_h"] = {**_q(lags), "no_depth_change_within_7d": never}
    if icon is not None:
        icon.close()
    ncon.close()
    return out


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="python -m sports.model.ro1")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    au = sub.add_parser("audit")
    au.add_argument("--since", default="2026-11-05T00:00:00Z")
    au.add_argument("--out")
    a = ap.parse_args(argv)
    if a.cmd == "status":
        print(json.dumps(status(), indent=1, default=str))
    elif a.cmd == "audit":
        res = json.dumps(audit(since=a.since), indent=1, default=str)
        if a.out:
            Path(a.out).write_text(res, encoding="utf-8")
        print(res)


if __name__ == "__main__":
    main()
