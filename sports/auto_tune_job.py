"""auto-tune-1221 on the sports service: the daily self-refit of the shown chances (gradecore/autotune.py) for NBA, NFL, soccer,
tennis and the new sports (NHL, MLB, WNBA, CBB, CFB, Valorant, CoD), as the scheduler job `auto-tune` (a child process).

    python -m sports.auto_tune_job run [--force]   what the scheduler runs (exits 0 at once unless due)
    python -m sports.auto_tune_job status          the admin view (also GET /api/sports/admin/auto_tune)

Started ON DEMAND by the scheduler (trigger(): once per game-day, retried at most every 30 min while not due).
Due: AUTO_TUNE on; once per game-day per sport (autotune.daily keeps the per-sport day); after today's grades-daily finished
(model/daily_state.json last_day = today) or after AUTO_TUNE_AFTER_UTC_H (13) UTC; never while grades-daily's calibration
attempt is running or the model scorecard is behind (sports.model.daily.scorecard_hold). The scheduler never runs it beside
grades-daily / settle-post / model-report (shared model-daily lock) or model-forward (exclusive).

Rows (read-only, last WINDOW_DAYS days, the RAW chance each hook receives):
  NBA / NFL   model/learning.db scorecard (sm-1, PrizePicks / Underdog, superseded = 0, win / loss, no push): the last
              forecast per (event, platform, offer, stat, line) - the cal-mi row rule (sports/model/cal.py
              _learning_winners) on a bounded window; key "<stat>|full_game" (board_view.calibrated's key).
  soccer /    expansion/<sport>/forecasts.db: each forecast's latest review (over / under; push and no-answer dropped), the
  tennis      last per (event, player, stat, period, platform, line); the chance AFTER px-1 (offer_contracts.expansion_px,
              the layer offer_contracts.expansion_cal_tier receives); lines whose payout is not published skipped (the hook
              never maps them); projection - actual logged as the projection bias.
  new sports  new_sports/forecast-receipts.db (status ok, made before the start; last per platform / offer / line) joined to
              settlement-receipts.db (latest receipt of the offer); key "<market>|<period>" (new_sports_policy.grade's key).
Writes only <SPORTS_DATA_DIR>/auto_tune/ (gradecore.autotune.default_dir).
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from gradecore import autotune as at

NEW_SPORTS = ("nhl", "mlb", "wnba", "cbb", "cfb", "valorant", "cod")
AFTER_ENV = "AUTO_TUNE_AFTER_UTC_H"


def after_hour():
    try:
        return max(0, min(23, int(os.environ.get(AFTER_ENV, "13"))))
    except ValueError:
        return 13


def _ro(path):
    p = Path(path)
    if not p.exists():
        return None
    con = sqlite3.connect(Path(p.as_posix()).resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
    return con


def _cutoff(now):
    return (now - timedelta(days=at.WINDOW_DAYS + 1)).strftime("%Y-%m-%dT%H:%M:%S")


def _favoured(po, pu):
    try:
        po, pu = float(po), float(pu)
    except (TypeError, ValueError):
        return None
    if not (po >= 0 and pu >= 0) or po + pu <= 0:
        return None
    q = po / (po + pu)
    return ("over", q) if q >= 0.5 else ("under", 1 - q)


# ------------------------------------------------------------------------------------------------------------ NBA / NFL
def sm1_rows(learning, inputs, league, now):
    """Settled sm-1 rows of one league in the window (see the module note). Memory ~ one tuple per chosen prop."""
    lcon = _ro(learning)
    if lcon is None:
        return []
    from .model.cal import _offer_id
    icon = _ro(inputs)
    last = {}
    try:
        q = ("SELECT forecast_id, league, stat, event_id, platform, line, p_over, p_under, status, value, forecast_at, "
             "settled_at FROM scorecard WHERE superseded = 0 AND model_version = 'sm-1' AND settled_at >= ?")
        for fid, lg, st, ev, plat, line, po, pu, status, value, fat, sat in lcon.execute(q, (_cutoff(now),)):
            if lg != league or plat not in ("prizepicks", "underdog") or value is None or line is None \
                    or status not in ("win", "loss") or float(value) == float(line) or po is None or pu is None:
                continue
            rid = None
            if icon is not None:
                x = icon.execute("SELECT offer_record_id FROM inputs WHERE forecast_id = ?", (fid,)).fetchone()
                rid = x[0] if x else None
            key = (ev, plat, _offer_id(rid, plat) if rid else fid, st, float(line))
            cur = last.get(key)
            if cur is None or (fat or "") > (cur[5] or ""):
                last[key] = (st, float(line), po, pu, float(value), fat, sat)
    finally:
        lcon.close()
        if icon is not None:
            icon.close()
    out = []
    for st, line, po, pu, value, fat, sat in last.values():
        fv = _favoured(po, pu)
        if fv is None:
            continue
        side, p = fv
        won = (value > line) if side == "over" else (value < line)
        out.append({"key": f"{st}|full_game", "side": side, "p": p, "y": 1 if won else 0, "t": sat or fat,
                    "actual": value})
    return out


def sm1_seed(league):
    """Today's shown NBA / NFL chance (sports/board_view.calibrated_base: pc-1 / cal-tier / ac-2, without a market chance)."""
    from . import board_view

    def seed(key, side, q):
        stat = key.split("|")[0] if key else None
        if stat is None:
            return None
        po = q if side == "over" else 1 - q
        ca = board_view.calibrated_base(league, stat, po, 1 - po, 0.0, "sm-1", None)
        if not ca:
            return None
        live = ca["po"] + ca["pu"]
        return None if live <= 0 else (ca["po"] / live if side == "over" else ca["pu"] / live)
    try:                                                # the markets cal-tier serves on its own (review 2026-12-21)
        from gradecore import cal_tier
        block = cal_tier.live(league)
        seed.keys = tuple((block or {}).get("keys") or ())
    except Exception:                                   # noqa: BLE001
        seed.keys = ()
    return seed


# ------------------------------------------------------------------------------------------------------- soccer / tennis
def expansion_rows(sport, now):
    from . import expansion_board as boards
    from offer_contracts import expansion_px, expansion_reliability as reliability
    con = _ro(boards.root(sport) / "forecasts.db")
    if con is None:
        return []
    last = {}
    try:
        cur = con.cursor()
        cur.execute("SELECT f.payload, json_extract(r.payload, '$.outcome'), json_extract(r.payload, '$.actual') "
                    "FROM forecasts f JOIN reviews r ON r.rowid = (SELECT max(x.rowid) FROM reviews x WHERE x.forecast_id = f.id) "
                    "WHERE json_extract(f.payload, '$.made_at') >= ?", (_cutoff(now),))
        while True:
            batch = cur.fetchmany(500)
            if not batch:
                break
            for payload, outcome, actual in batch:
                if outcome not in ("over", "under"):
                    continue
                try:
                    f = json.loads(payload)
                except ValueError:
                    continue
                if f.get("letter_basis") == "chance_payout_unknown":
                    continue                            # the hook never maps a line whose payout is not published
                ident = f.get("identity") or {}
                key = "\x1f".join(map(str, (ident.get("event_id"), ident.get("player_id"), f.get("stat"), f.get("scope"),
                                            f.get("platform"), f.get("line"))))   # one flat string: ~3x less memory
                old = last.get(key)
                if old is not None and str(old[0]) >= str(f.get("made_at")):
                    continue
                try:
                    g = expansion_px.correct(f, lambda p: None)
                except (KeyError, TypeError, ValueError):
                    continue
                if reliability.protected(g) or reliability.applies(g):
                    last[key] = (f.get("made_at"), None)    # the hook never maps a row the reliability hold withholds (and
                    continue                                # the latest revision decides: an older shown one is not used)
                try:
                    po, pu = float(g["p_over"]), float(g["p_under"])
                except (KeyError, TypeError, ValueError):
                    continue
                fv = _favoured(po, pu)
                if fv is None:
                    last[key] = (f.get("made_at"), None)
                    continue
                last[key] = (f.get("made_at"), (sys.intern(f"{f.get('stat')}|{f.get('scope')}"), fv[0] == "over", fv[1],
                                                outcome == fv[0], g.get("projection"), actual))
    finally:
        con.close()
    out = []
    while last:                                         # popped as built: the dedupe map and the rows never both peak
        made, row = last.popitem()[1]
        if row is None:
            continue
        key, over, p, won, proj, actual = row
        out.append({"key": key, "side": "over" if over else "under", "p": p, "y": 1 if won else 0, "t": made,
                    "proj": proj, "actual": actual})
    out.reverse()
    return out


def cal_tier_seed(sport):
    from gradecore import cal_tier
    block = cal_tier.live(sport)
    if not block:
        return None

    def seed(key, side, q):
        return cal_tier.side_chance(sport, key, q, block=block) if key else None
    seed.keys = tuple(block.get("keys") or ())          # every market cal-tier serves gets its own first table
    return seed


# ------------------------------------------------------------------------------------------------------------ new sports
def new_sport_rows(root, sport, now):
    from .new_sports.history import number              # the line as settlement receipts key it (member.settle_answers)
    fcon = _ro(Path(root) / "forecast-receipts.db")
    scon = _ro(Path(root) / "settlement-receipts.db")
    if fcon is None or scon is None:
        for c in (fcon, scon):
            if c is not None:
                c.close()
        return []
    last = {}
    out = []
    try:
        for payload, in fcon.execute("SELECT payload FROM forecasts WHERE sport = ? AND status = 'ok' AND forecast_at >= ?",
                                     (sport, _cutoff(now))):
            try:
                r = json.loads(payload)
            except ValueError:
                continue
            if not r.get("forecast_at") or not r.get("start_at") or str(r["forecast_at"]) >= str(r["start_at"]):
                continue
            key = (r.get("platform"), str(r.get("offer_id")), number(r.get("line")))
            old = last.get(key)
            if old is None or str(r["forecast_at"]) > str(old["forecast_at"]):
                last[key] = {k: r.get(k) for k in ("platform", "offer_id", "line", "market", "period", "forecast_at",
                                                   "outcome_probs")}
        for (plat, oid, line), r in last.items():
            p = r.get("outcome_probs") or {}
            fv = _favoured(p.get("over"), p.get("under"))
            if fv is None:
                continue
            side, q = fv
            outcome, at_t = None, None
            for s in (side, "under" if side == "over" else "over"):
                k = "|".join(str(x) for x in (sport, plat, oid, s, line))
                row = scon.execute("SELECT payload FROM receipts WHERE offer_key = ? ORDER BY seq DESC LIMIT 1", (k,)).fetchone()
                if not row:
                    continue
                rec = json.loads(row[0])
                if rec.get("status") in ("win", "loss") and rec.get("outcome") in ("over", "under"):
                    outcome, at_t = rec["outcome"], rec.get("settled_at")
                    break
            if outcome is None:
                continue
            out.append({"key": f"{r.get('market')}|{r.get('period')}", "side": side, "p": q, "y": 1 if outcome == side else 0,
                        "t": at_t or r["forecast_at"]})
    finally:
        fcon.close()
        scon.close()
    return out


# ------------------------------------------------------------------------------------------------------------ the run
def _paths():
    from . import config
    from .model import daily
    return config.DATA_DIR, daily.paths()


def due(now, dp=None):
    """-> (True, None) or (False, why). Cheap: two small json reads."""
    from .model import daily
    if not at.enabled():
        return False, "AUTO_TUNE off"
    dp = dp or daily.paths()
    st = daily._read_json(dp["state"]) or {}
    day = daily.game_day(now)
    if st.get("attempt_day") == day and (st.get("cal_attempt") or {}).get("status") == "running":
        return False, "grades-daily is fitting"
    if st.get("last_day") != day and now.hour < after_hour():
        return False, f"waiting for today's grades-daily (or {after_hour():02d}:00 UTC)"
    held = daily.scorecard_hold(now, dp)
    if held:
        return False, held
    return True, None


RETRY_S = 1800
MAX_TRIES = 3                                           # review 2026-12-21: a sport that keeps failing gets 3 runs a game-day,
                                                        # not a heavy run every 30 min all day (the rest wait for tomorrow)
TRIGGER_MEMO_S = 10.0
BOOT_QUIET_S = 1800.0                                   # no refit in the scheduler's first 30 min (the deploy catch-up rush;
_T0 = time.time()                                       # replay: a refit owed at boot perturbed model-report / settle)
_TRIG = {"t": 0.0, "v": False}


def _age_s(iso, now):
    try:
        t = datetime.strptime(str(iso), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None
    return (now - t).total_seconds()


def trigger(now=None):
    """The scheduler's on-demand check (sports/scheduler.auto_tune_due): True when today's refit is owed - AUTO_TUNE on, the
    run marker in auto_tune/state.json is not today's, no attempt in the last RETRY_S, and today's grades-daily finished or
    it is past AUTO_TUNE_AFTER_UTC_H. Two tiny json reads, memoised TRIGGER_MEMO_S. Never raises."""
    t = time.time()
    if now is None and not _TRIG["v"] and t - _TRIG["t"] < TRIGGER_MEMO_S:
        return False                                    # only "not owed" is memoised: True is re-read every time, so a
                                                        # child that just wrote its run marker is never started again
    v = False
    if now is None and t - _T0 < BOOT_QUIET_S:
        _TRIG.update(t=t, v=False)
        return False
    try:
        if at.enabled():
            from . import config
            now = now or datetime.now(timezone.utc)
            day = at.game_day(now)
            run = (at._read_json(at.default_dir() / "state.json") or {}).get("_run") or {}
            age = _age_s(run.get("at"), now)
            if run.get("day") != day and (age is None or age >= RETRY_S):
                ds = at._read_json(config.DATA_DIR / "model" / "daily_state.json") or {}
                v = ds.get("last_day") == day or now.hour >= after_hour()
    except Exception:                                   # noqa: BLE001 - a trigger never breaks the scheduler
        v = False
    _TRIG.update(t=t, v=v)                              # stays True until the child writes its run marker (a child that
    return v                                            # dies first is backed off by the scheduler, 30 s doubling to 15 min)


def _mark_run(now, day=None):
    """auto_tune/state.json "_run": when the last child started (the trigger waits RETRY_S after it) and the game-day whose
    refit finished for every sport (the trigger is then quiet until the next game-day)."""
    d = at.default_dir()
    state = at._read_json(d / "state.json") or {}
    run = dict(state.get("_run") or {})
    run["at"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    if day:
        run["day"] = day
    state["_run"] = run
    at._atomic(d / "state.json", state)
    return run


def _count_try(now):
    """One more full attempt for this game-day (a due run). -> the count."""
    d = at.default_dir()
    state = at._read_json(d / "state.json") or {}
    run = dict(state.get("_run") or {})
    day = at.game_day(now)
    n = int(run.get("tries", 0)) + 1 if run.get("tries_day") == day else 1
    run.update(tries_day=day, tries=n)
    state["_run"] = run
    at._atomic(d / "state.json", state)
    return n


def sports_list():
    lg = [x for x in os.environ.get("SPORTS_LEAGUES", "nba nfl").split() if x in ("nba", "nfl")]
    return lg + ["soccer", "tennis"] + list(NEW_SPORTS)


def run(now=None, force=False, log=print):
    now = now or datetime.now(timezone.utc)
    if not at.enabled():
        return {"ran": False, "why": "AUTO_TUNE off"}
    ok, why = (True, None) if force else due(now)
    _mark_run(now)
    if not ok:
        return {"ran": False, "why": why}
    base, dp = _paths()
    tries = _count_try(now)
    d = at.default_dir()
    state = at._read_json(d / "state.json") or {}
    day = at.game_day(now)
    out = {"ran": True, "day": day, "sports": {}, "try": tries}
    t0 = time.time()
    for sport in sports_list():
        if not at.enabled(sport):
            out["sports"][sport] = {"skip": f"AUTO_TUNE_{sport.upper()}=0"}
            continue
        if not force and (state.get(sport) or {}).get("last_day") == day:
            out["sports"][sport] = {"skip": "done today"}
            continue
        try:
            if sport in ("nba", "nfl"):
                rows, seed = sm1_rows(dp["learning"], dp["inputs"], sport, now), sm1_seed(sport)
            elif sport in ("soccer", "tennis"):
                rows, seed = expansion_rows(sport, now), cal_tier_seed(sport)
            else:
                rows, seed = new_sport_rows(Path(base) / "new_sports", sport, now), None
        except Exception as e:                          # noqa: BLE001 - one sport's read never stops the others
            out["sports"][sport] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
            continue
        res = at.daily(sport, rows, d=d, now=now, seed=seed, force=force)
        out["sports"][sport] = {k: res.get(k) for k in ("event", "live", "prev", "rows", "why", "error", "reverted")
                                if res.get(k) is not None}
        if res.get("judge"):
            out["sports"][sport]["judge"] = res["judge"].get("verdict")
        del rows
    out["run_s"] = round(time.time() - t0, 1)
    errors = any("error" in v for v in out["sports"].values())
    if not errors or tries >= MAX_TRIES:
        _mark_run(now, day)                             # every sport done (or MAX_TRIES used): the trigger rests until tomorrow
    return out


def admin_view():
    return at.status()


def http_admin(req):
    """GET /api/sports/admin/auto_tune (ADMIN): the full status."""
    return 200, at.status()


def http_served(req):
    """GET /api/sports/auto_tune: the live soccer / tennis versions (tables only) the web service applies to member rows.
    Read every 10 min by the web service's auto-tune thread, never by a member page."""
    from . import web
    if not at.enabled():
        return 200, {"version": at.VERSION, "sports": {}, "on": []}  # off here = off on the web service too
    on = tuple(s for s in ("soccer", "tennis") if at.enabled(s))

    def build():
        ptr = at._pointer(at.default_dir())
        return {"version": at.VERSION, "sports": at.served_blocks(on), "on": list(on),
                "pointers": {s: ptr[s] for s in on if s in ptr}}   # null = reverted: the web service drops it (merge_remote)
    return 200, web.cached(("auto_tune_served", on, at._mtime(at.default_dir() / "current.json")), build, ttl=60)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m sports.auto_tune_job")
    ap.add_argument("cmd", choices=["run", "status"])
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "status":
        print(json.dumps(admin_view(), indent=1, default=float))
        return 0
    res = run(force=a.force)
    print(json.dumps(res, indent=1, default=float), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
