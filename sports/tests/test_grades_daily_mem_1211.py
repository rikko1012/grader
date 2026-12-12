"""gd-mem-1211: the grades-daily job (sports/model/daily.py) was killed at its 540 MB cap on every run from 2026-12-11.
gradecheck.load_rows and cal.rows_from_learning kept every sm-1 scorecard revision (with its saved inputs) and every
non-sm-1 scorecard row in memory before keeping the last forecast per prop. They now choose the last forecast first and
read inputs / market chances for the chosen forecasts only.

1. Equivalence: verbatim copies of the previous loaders (below) are the oracle - same rows in the same order, and the
   whole daily run writes byte-identical model/*.json files (clock frozen).
2. Memory: a child process runs `python -m sports.model.daily run --force` on a synthetic production-scale store
   (60,300 props, 3 revisions each, market + mc-1 rows beside them: 482,400 scorecard rows) and reports its own peak
   (VmHWM on Linux via lol.rss); it must stay well under the job's 540 MB kill (300 MB x 1.8)."""
import json
import random
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

from sports import capabilities, config, containment
from sports.model import cal, daily, gradecheck as gc
from sports.model.cal import _logit, _offer_id, _sig, cond_over   # noqa: F401 (the previous loaders read them)
from sports.model.gradecheck import TARGETS, _attach_store, _ts   # noqa: F401 (the previous loaders read them)
from sports.tests.test_gradecheck import IN_DDL, SC_DDL

ROOT = Path(__file__).resolve().parents[2]
T0 = datetime(2026, 11, 2, 23, 0, tzinfo=timezone.utc)


def _iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def build(model_dir, keys=600, days=8, revs=3, mkts=1, seed=1211, edge_cases=True, pmf_len=31):
    """learning.db + forecasts.db: `keys` props per league (an int, or {league: n}) over `days` game-days, `revs` sm-1 revisions per prop (each
    its own forecast, scorecard row and inputs row, the same offer), `mkts` mkt-* forecasts + an mc-1 forecast on every
    other revision at the same offer and forecast_at. edge_cases: forecast_at ties between revisions, a missing inputs
    row, a NULL offer id, NULL / zero market chances, a market forecast with two live settlements, push / void /
    unsettled props, an off-board platform, unreadable row_json, no PMF."""
    rnd = random.Random(seed)
    model_dir.mkdir(parents=True, exist_ok=True)
    lc, ic = sqlite3.connect(model_dir / "learning.db"), sqlite3.connect(model_dir / "forecasts.db")
    lc.execute(SC_DDL)
    ic.execute(IN_DDL)
    ic.execute("CREATE INDEX inputs_offer ON inputs (offer_record_id)")
    sc, inp, n = [], [], 0
    feat = {f"f{i:02d}": 0.5 for i in range(40)}
    for lg in ("nba", "nfl"):
        stats = capabilities.SUPPORTED[lg]
        nk = keys[lg] if isinstance(keys, dict) else keys
        for k in range(nk):
            d = k * days // nk
            start = T0 + timedelta(days=d)
            ev = f"{lg}:espn:{start:%m%d}{(k // 40) % 10:02d}"
            st = stats[k % len(stats)]
            plat = ("prizepicks", "underdog", "sleeper")[k % 3] if edge_cases and k % 17 == 0 else \
                ("prizepicks", "underdog")[k % 2]
            line = 10.5 + (k % 15) + (0.5 if edge_cases and k % 29 == 0 else 0.0)    # .0 lines: pushes
            u = rnd.random()
            value = None if (edge_cases and u < 0.04) else float(int(line) + rnd.choice((-3, -1, 1, 2)))
            if edge_cases and k % 29 == 0 and value is not None:
                value = line
            status_over = None
            oid = f"{plat}:{lg}{k:06d}"
            fats = []
            for r in range(revs):
                n += 1
                if edge_cases and r and k % 5 == 0:
                    fat = fats[-1]                                         # a tie with the previous revision
                else:
                    fat = _iso(start - timedelta(hours=20 - 4 * r, minutes=rnd.randint(0, 59)))
                fats.append(fat)
                po = min(max(0.5 + rnd.gauss(0, 0.08), 0.05), 0.95)
                pp = 0.0 if lg == "nfl" else (0.04 if line == int(line) else 0.0)
                po, pu = po * (1 - pp), (1 - po) * (1 - pp)
                if edge_cases and k % 31 == 0 and r == 0:
                    po = None                                              # an unusable forecast
                side = "over" if (po or 0) >= pu else "under"
                fid = f"fc:sm-1:{lg}:{n:08d}"
                rid = f"offer:{plat}:{oid}:r{r + 1}:{rnd.getrandbits(32):08x}"
                if value is None:
                    status = outcome = None
                elif value == line:
                    status, outcome = "push", "push"
                else:
                    outcome = "over" if value > line else "under"
                    status = "win" if outcome == side else "loss"
                if edge_cases and k % 43 == 0 and value is not None:
                    status, outcome = "void", None
                status_over = status
                sat = None if status is None else _iso(start + timedelta(hours=4))
                sc.append((fid, "st:" + fid, "sm-1", lg, st, ev, plat, line, side, max(po or 0, pu), po, pu, pp,
                           status, outcome, value, None, fat, sat))
                if edge_cases and k % 23 == 0 and r == revs - 1:
                    continue                                               # no inputs row saved
                mean = line + rnd.uniform(-2, 2)
                row = dict(feat, home=float(k % 2), rest_days=1.0 + (k % 3), start_utc=_iso(start), prior_n=20,
                           player_id=f"{lg}:p{k % 300}")
                row_json = "{not json" if edge_cases and k % 37 == 0 else json.dumps(row)
                pmf = None if edge_cases and k % 19 == 0 else [round(1 / pmf_len, 6)] * pmf_len
                inp.append((fid, "sm-1", lg, st, None if edge_cases and k % 41 == 0 else rid, "sha1", fat, row_json,
                            None, int(mean) - pmf_len // 2, json.dumps(pmf) if pmf else None, "{}", fat))
                for m in range(mkts + (1 if r % 2 == 0 else 0)):
                    n += 1
                    mv = f"mkt-b{m}" if m < mkts else "mc-1"
                    mfid = f"fc:{mv}:{lg}:{n:08d}"
                    q = min(max((po or 0.5) / ((po or 0.5) + pu) + rnd.gauss(0, 0.04), 0.05), 0.95)
                    mpo, mpu = q, 1 - q
                    if edge_cases and k % 13 == 0 and m == 0:
                        mpo = None                                         # no market chance
                    if edge_cases and k % 47 == 0 and mv == "mc-1":
                        mpo = mpu = 0.0                                    # cond_over -> None
                    sc.append((mfid, "st:" + mfid, mv, lg, st, ev, plat, line, "over", 0.5, mpo, mpu, 0.0, status_over,
                               None, value, None, fat, sat))
                    if edge_cases and k % 11 == 0 and m == 0:              # a second live settlement: last row wins
                        sc.append((mfid, "st2:" + mfid, mv, lg, st, ev, plat, line, "over", 0.5, 0.3, 0.7, 0.0,
                                   status_over, None, value, None, fat, sat))
                    inp.append((mfid, mv, lg, st, rid, None, fat, "{}", None, None, None, "{}", fat))
            if len(sc) > 20000:
                lc.executemany("INSERT INTO scorecard VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)", sc)
                ic.executemany("INSERT INTO inputs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", inp)
                sc, inp = [], []
    lc.executemany("INSERT INTO scorecard VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)", sc)
    ic.executemany("INSERT INTO inputs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", inp)
    lc.commit()
    ic.commit()
    lc.close()
    ic.close()
    return model_dir


def _ro(p):
    con = sqlite3.connect(Path(p).resolve().as_uri() + "?mode=ro", uri=True)
    return con


# --------------------------------------------------------------------------------------------- 1. equivalence
def test_loaders_return_the_previous_rows_in_the_same_order(tmp_path):
    m = build(tmp_path / "model", mkts=2)
    lcon, icon = _ro(m / "learning.db"), _ro(m / "forecasts.db")
    old = old_rows_from_learning(lcon, icon)
    assert len(old) > 500 and any(r["pm"] is not None for r in old) and any(r["pm"] is None for r in old)
    assert cal.rows_from_learning(lcon, icon) == old
    for lg in ("nba", "nfl"):                                       # the league filter = the full result filtered
        assert cal.rows_from_learning(lcon, icon, league=lg) == [r for r in old if r["league"] == lg]
    assert cal.rows_from_learning(lcon, None) == old_rows_from_learning(lcon, None)
    lcon.row_factory = icon.row_factory = sqlite3.Row               # gradecheck reads through sqlite3.Row
    for lg in ("nba", "nfl", None):
        for kw in ({}, {"days": 4, "now": "2026-11-09T12:00:00Z"}):
            want = old_load_rows(lcon, icon, None, lg, **kw)
            got = gc.load_rows(lcon, icon, None, lg, **kw)
            assert got == want and [r["fid"] for r in got[0]] == [r["fid"] for r in want[0]]
    assert gc.load_rows(lcon, None, None, "nba") == old_load_rows(lcon, None, None, "nba")
    assert old_rows_from_learning(lcon, icon) == old                 # cal reads Row the same way
    rows, meta = gc.load_rows(lcon, icon, None, "nba")
    assert meta["sm1_rows"] > len(rows) and any(r.get("n_src") == 2 for r in rows) and any("iv" in r for r in rows)


class _Frozen(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 11, 11, 12, 0, 0, tzinfo=timezone.utc)


def _daily_files(data, old):
    """One forced daily run (cal-mi fit -> gradecheck -> containment -> admin copy) on `data`, clock frozen. old: the
    previous loaders. -> (the run's result without its duration, {path: bytes} of every file it wrote)."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(config, "DATA_DIR", data)
        for mod in (cal, gc, daily, containment):
            mp.setattr(mod, "datetime", _Frozen)
        if old:
            mp.setattr(gc, "load_rows", old_load_rows)
            mp.setattr(cal, "rows_from_learning", lambda lcon, icon=None, league=None: [
                r for r in old_rows_from_learning(lcon, icon) if league is None or r["league"] == league])
        cal.reset_cache()
        containment.reset_cache()
        out = daily.run(now=_Frozen.now(), force=True, log=lambda *a: None)
        cal.reset_cache()
        containment.reset_cache()
    out.pop("run_s", None)
    files = {p.relative_to(data).as_posix(): p.read_bytes() for p in sorted(data.rglob("*"))
             if p.is_file() and p.suffix not in (".db", ".db-wal", ".db-shm")}
    return out, files


def test_the_daily_run_writes_byte_identical_files(tmp_path):
    build(tmp_path / "src" / "model", keys=500, days=10, mkts=2)
    work = tmp_path / "data"                            # one path: the gradecheck JSON records its source paths
    shutil.copytree(tmp_path / "src", work)
    out_old, files_old = _daily_files(work, old=True)
    shutil.rmtree(work)
    shutil.copytree(tmp_path / "src", work)
    out_new, files_new = _daily_files(work, old=False)
    assert out_new == out_old and out_new["ran"] and not out_new.get("error"), out_new
    assert {"model/cal_mi.json", "model/gradecheck.json", "model/cal_mi_log.jsonl",
            "model/daily_state.json"} <= set(files_new)
    assert files_new.keys() == files_old.keys()
    for k in files_new:
        assert files_new[k] == files_old[k], k
    w = json.loads(files_new["model/cal_mi.json"])
    assert w["rows"] > 500 and w["params"]
    g = json.loads(files_new["model/gradecheck.json"])
    assert g["leagues"]["nba"]["counts"]["with_market_chance"] > 0


# --------------------------------------------------------------------------------------------- 2. memory
CHILD = """
import json, sys, warnings
warnings.filterwarnings("ignore", category=RuntimeWarning)
from pathlib import Path
from sports import config
config.DATA_DIR = Path(sys.argv[1])
from sports.model import daily
from lol.rss import peak_rss_mb
res = daily.run(force=True, log=lambda *a: None)
print(json.dumps({"peak_mb": peak_rss_mb(), "ran": res.get("ran"), "error": res.get("error"),
                  "rows": (res.get("cal") or {}).get("rows"), "gradecheck": res.get("gradecheck")}))
"""


def test_daily_run_at_production_scale_stays_well_under_its_kill(tmp_path):
    """Production shape on 2026-12-11 (cal rows 57,923 live): 39,500 NBA + 20,800 NFL props, 3 sm-1 revisions each,
    one mkt + an mc-1 forecast beside them -> 482,400 scorecard rows. Before gd-mem-1211 this measured 468 MB
    (gradecheck) / 322 MB (autofit) peak working set on Windows, 541-551 MB VmHWM live; the kill is 540 MB."""
    from sports import scheduler
    cap = scheduler.default_jobs()["grades-daily"]["cap_mb"] * 1.8          # the Standard-plan scale (cap_scale 1.8)
    assert cap == 540
    m = tmp_path / "data" / "model"
    build_scaled(m)
    r = subprocess.run([sys.executable, "-c", CHILD, str(tmp_path / "data")], cwd=ROOT, capture_output=True,
                       text=True, timeout=1800)
    assert r.returncode == 0, r.stderr[-2000:]
    got = json.loads(r.stdout.strip().splitlines()[-1])
    assert got["ran"] and not got["error"] and got["rows"] > 50000, got
    assert got["peak_mb"] is not None and got["peak_mb"] < 0.6 * cap, got   # < 324 MB: real headroom under 540


def build_scaled(model_dir):
    """The production-scale store: production rows, few game-days (memory follows rows; the walk-forward refits once
    per game-day, so few days keep the test's run time short without changing what is held in memory)."""
    return build(model_dir, keys={"nba": 39500, "nfl": 20800}, days=4, revs=3, mkts=1, edge_cases=False)


# --------------------------------------------------------------------------------------------- the previous loaders
# Verbatim copies of gradecheck.load_rows and cal.rows_from_learning at origin/main 0f2d2f7b (before gd-mem-1211).


def old_load_rows(lcon, icon=None, scon=None, league=None, days=None, now=None):
    """-> (rows, meta). One row per (event, platform, offer, stat, line): the last pre-start sm-1 forecast with its
    saved inputs, market chance at the same offer and forecast_at (A8 1), store and game context when reachable."""
    q = ("SELECT forecast_id, model_version, league, stat, event_id, platform, line, side, p_side, p_over, p_under, "
         "p_push, status, outcome, value, forecast_at, settled_at FROM scorecard WHERE superseded = 0")
    cutoff = None
    if days:
        cutoff = (_ts(now) if now else datetime.now(timezone.utc)) - timedelta(days=float(days))
        cutoff = cutoff.strftime("%Y-%m-%dT%H:%M:%SZ")
    sm, probs, n_read = [], {}, 0
    for r in lcon.execute(q):
        n_read += 1
        if r["model_version"] != "sm-1":
            if r["p_over"] is not None and r["p_under"] is not None:
                probs[r["forecast_id"]] = (r["model_version"], r["p_over"], r["p_under"])
            continue
        if league and r["league"] != league:
            continue
        if r["platform"] not in TARGETS or r["p_over"] is None or r["p_under"] is None:
            continue
        if cutoff and (r["forecast_at"] or "") < cutoff:
            continue
        sm.append({"fid": r["forecast_id"], "league": r["league"], "stat": r["stat"], "event": r["event_id"],
                   "platform": r["platform"], "line": float(r["line"]), "po": float(r["p_over"]),
                   "pu": float(r["p_under"]), "pp": float(r["p_push"] or 0.0), "status": r["status"],
                   "value": r["value"], "chosen": r["side"], "forecast_at": r["forecast_at"],
                   "settled_at": r["settled_at"]})
    meta = {"scorecard_rows_read": n_read, "sm1_rows": len(sm), "inputs": icon is not None, "store": scon is not None}
    last = {}
    for r in sm:
        rid = None
        if icon is not None:
            x = icon.execute("SELECT offer_record_id, artifact_sha, row_json, pmf_lo, pmf_json FROM inputs WHERE "
                             "forecast_id = ?", (r["fid"],)).fetchone()
            if x:
                rid = x["offer_record_id"]
                r["sha"] = x["artifact_sha"]
                row = {}
                try:
                    row = json.loads(x["row_json"] or "{}") or {}
                except ValueError:
                    row = {}
                r["home"] = row.get("home")
                r["rest_days"] = row.get("rest_days")
                r["start_utc"] = row.get("start_utc")
                r["prior_n"] = row.get("prior_n")
                r["player_id"] = row.get("player_id")
                if x["pmf_json"] and x["pmf_lo"] is not None:
                    try:
                        pmf = np.asarray(json.loads(x["pmf_json"]), float)
                        ks = np.arange(int(x["pmf_lo"]), int(x["pmf_lo"]) + len(pmf), dtype=float)
                        r["mean"] = float(pmf @ ks)
                        c = np.cumsum(pmf)
                        r["iv"] = [float(ks[min(int((c < 0.1).sum()), len(ks) - 1)]),
                                   float(ks[min(int((c < 0.9).sum()), len(ks) - 1)])]
                    except (ValueError, TypeError):
                        pass
                ls, mc = [], None
                for m in icon.execute("SELECT forecast_id, model_version FROM inputs WHERE offer_record_id = ? AND "
                                      "forecast_at = ?", (rid, r["forecast_at"])):
                    pr = probs.get(m["forecast_id"])
                    if pr is None:
                        continue
                    c = cal.cond_over(pr[1], pr[2])
                    if c is None:
                        continue
                    if m["model_version"].startswith("mkt-"):
                        ls.append(cal._logit(c))
                    elif m["model_version"] == "mc-1":
                        mc = c
                if ls:
                    pm = cal._sig(sum(ls) / len(ls))
                    r["pm"], r["n_src"] = pm, len(ls)
                elif mc is not None:
                    r["pm"], r["n_src"] = mc, 1
        r["rid"] = rid
        r["ps"] = cal.cond_over(r["po"], r["pu"])
        key = (r["event"], r["platform"], cal._offer_id(rid, r["platform"]) if rid else r["fid"], r["stat"], r["line"])
        if key not in last or r["forecast_at"] > last[key]["forecast_at"]:
            last[key] = r
    rows = sorted(last.values(), key=lambda r: r["forecast_at"])
    if scon is not None:
        _attach_store(scon, rows, meta)
    return rows, meta


def old_rows_from_learning(lcon, icon=None):
    """A8 3: settled sm-1 target-board props + the market chance at the same offer and forecast_at (A8 1)."""
    q = ("SELECT forecast_id, model_version, league, stat, event_id, platform, line, p_over, p_under, p_push, status, "
         "value, forecast_at, settled_at FROM scorecard WHERE superseded = 0")
    sm, probs = [], {}
    for r in lcon.execute(q):
        fid, mv, lg, st, ev, plat, line, po, pu, pp, status, value, fat, sat = r
        if mv != "sm-1":
            if po is not None and pu is not None:
                probs[fid] = (mv, po, pu)
            continue
        if plat not in ("prizepicks", "underdog") or value is None or status not in ("win", "loss") \
                or float(value) == float(line) or po is None or pu is None:
            continue
        sm.append({"fid": fid, "league": lg, "stat": st, "event": ev, "platform": plat, "line": float(line),
                   "po": po, "pu": pu, "pp": pp or 0.0, "hit": 1.0 if float(value) > float(line) else 0.0,
                   "forecast_at": fat, "settled_at": sat})
    last = {}
    for r in sm:
        rid = None
        pm = None
        if icon is not None:
            x = icon.execute("SELECT offer_record_id FROM inputs WHERE forecast_id = ?", (r["fid"],)).fetchone()
            rid = x[0] if x else None
            if rid:
                ls = []
                mc = None
                for mfid, mmv in icon.execute("SELECT forecast_id, model_version FROM inputs WHERE offer_record_id = ? "
                                              "AND forecast_at = ?", (rid, r["forecast_at"])):
                    pr = probs.get(mfid)
                    if pr is None:
                        continue
                    c = cond_over(pr[1], pr[2])
                    if c is None:
                        continue
                    if mmv.startswith("mkt-"):
                        ls.append(_logit(c))
                    elif mmv == "mc-1":
                        mc = c
                pm = _sig(sum(ls) / len(ls)) if ls else mc
        r["pm"] = pm
        r["ps"] = cond_over(r["po"], r["pu"])
        key = (r["event"], r["platform"], _offer_id(rid, r["platform"]) if rid else r["fid"], r["stat"], r["line"])
        if key not in last or r["forecast_at"] > last[key]["forecast_at"]:
            last[key] = r
    return sorted(last.values(), key=lambda r: r["forecast_at"])
