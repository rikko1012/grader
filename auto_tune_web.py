"""auto-tune-1221 on the web service (cs2-scout.onrender.com, the iPhone app's server too): the daily self-refit of the shown
CS2 and LoL chances (gradecore/autotune.py), the soccer / tennis versions pulled from the sports service, and the owner page.

    python -m auto_tune_web run [--force]     one daily step for CS2 + LoL (what the server's thread spawns; exits 0 unless due)
    python -m auto_tune_web status            the local status

start(srv) (server.py, one daemon thread): every PULL_S (600 s) reads GET /api/sports/auto_tune through the private sports
connection (workspace_sports.call) into <dir>/remote.json - a failed read keeps the last good copy, so a sports blip never changes
a grade; every CHECK_EVERY_S (3600 s) spawns the child above (nice 15) when membudget.worker_headroom allows, under a file lock so
one server process runs it. Members trigger nothing: grading reads the cached version (gradecore.autotune.live).

Rows (read-only, last WINDOW_DAYS days, the RAW chance each hook receives):
  CS2   the learning DB's stored P1 export (meta p1_units; gradecore.chance_cal.rows_from_cs2_p1): key "<prop>|<scope>" (the
        esports_cal key), side = the model's side, p = its raw chance, t = the match start.
  LoL   lol/center/lol.db (gradecore.chance_cal.LOL_ROWS_SQL + rows_from_lol): key "<stat>|<scope>" (lol/cal.auto's key).
Seed (the first version steps from what members see today): ec-1 when SCOUT_CAL_CHANCE is on, else CS2's cal-tier when live,
else the raw chance. After a CS2 version change the public record's forward map gets a new entry (esports_cal.mark_live).
"""
from __future__ import annotations

import argparse
import html
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from gradecore import autotune as at
from gradecore import cal_tier as ct
from gradecore import chance_cal as cc

PULL_S = 600
CHECK_EVERY_S = 3600
AFTER_ENV = "AUTO_TUNE_WEB_AFTER_UTC_H"
STATE = {"pulled_at": None, "pull_error": None, "pulled": None, "child_at": None, "child_rc": None, "child_out": None,
         "admission": None, "thread": False}


def data_dir():
    return Path(os.environ.get("CS2_DATA_DIR") or Path(__file__).resolve().parent)


def after_hour():
    try:
        return max(0, min(23, int(os.environ.get(AFTER_ENV, "12"))))
    except ValueError:
        return 12


def _ro(path):
    p = Path(path)
    if not p.exists():
        return None
    return sqlite3.connect(Path(p.as_posix()).resolve().as_uri() + "?mode=ro", uri=True, timeout=30)


# ------------------------------------------------------------------------------------------------------------ rows
def cs2_rows(db=None):
    con = _ro(db or data_dir() / ".cache" / "learning.db")
    if con is None:
        return []
    try:
        row = con.execute("SELECT v FROM meta WHERE k = 'p1_units'").fetchone()
    except sqlite3.Error:
        row = None
    finally:
        con.close()
    rs = cc.rows_from_cs2_p1(json.loads(row[0]) if row and row[0] else {})
    # review 2: ev = the match (the judge's cluster); P1 rows are standard offered lines only (cls std); the export carries no
    # settlement time, so known = the match start
    return [{"key": f"{r['stat']}|{r.get('scope') or '12'}", "side": r["side"], "p": r["p"], "y": int(r["win"]), "t": r["t"],
             "ev": f"cs2:{r['match']}" if r.get("match") not in (None, "", "None") else None, "cls": "std"}
            for r in rs]


def lol_rows(db=None):
    path = db or os.environ.get("LOL_CENTER_DB") or data_dir() / "lol" / "center" / "lol.db"
    con = _ro(path)
    if con is None:
        return []
    con.row_factory = sqlite3.Row
    try:
        rs = cc.rows_from_lol([dict(r) for r in con.execute(cc.LOL_ROWS_SQL)])
    except sqlite3.Error:
        rs = []
    finally:
        con.close()
    # review 2: ev = the series (sid); cls = the line's odds type (specials are their own class, never pooled)
    return [{"key": f"{r['stat']}|{r.get('scope')}", "side": r["side"], "p": r["p"], "y": int(r["win"]), "t": r["t"],
             "ev": f"lol:{r['match']}" if r.get("match") not in (None, "", "None") else None,
             "cls": at.line_class(r.get("odds_type"))}
            for r in rs]


def seed_for(sport):
    if cc.enabled():
        obj = cc.load()
        if obj:
            def seed(key, side, q):
                return cc.side_chance(sport, key.split("|")[0], side, q, obj) if key else None
            return seed
    if sport == "cs2":
        block = ct.live("cs2")
        if block:
            def seed(key, side, q):
                return ct.side_chance("cs2", key, q, block=block) if key else None
            seed.keys = tuple(block.get("keys") or ())      # every market cal-tier serves gets its own first table
            return seed
    return None


# ------------------------------------------------------------------------------------------------------------ the run
def due(now):
    if not at.enabled():
        return False, "AUTO_TUNE off"
    if now.hour < after_hour():
        return False, f"before {after_hour():02d}:00 UTC"
    return True, None


def run(now=None, force=False):
    now = now or datetime.now(timezone.utc)
    ok, why = (True, None) if force else due(now)
    if not ok:
        return {"ran": False, "why": why}
    d = at.default_dir()
    state = at._read_json(d / "state.json") or {}
    day = at.game_day(now)
    out = {"ran": True, "day": day, "sports": {}}
    for sport, reader in (("cs2", cs2_rows), ("lol", lol_rows)):
        if not at.enabled(sport):
            out["sports"][sport] = {"skip": f"AUTO_TUNE_{sport.upper()}=0"}
            continue
        if not force and (state.get(sport) or {}).get("last_day") == day:
            out["sports"][sport] = {"skip": "done today"}
            continue
        try:
            rows = reader()
        except Exception as e:                          # noqa: BLE001 - one sport's read never stops the other
            out["sports"][sport] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
            continue
        res = at.daily(sport, rows, d=d, now=now, seed=seed_for(sport), force=force)
        out["sports"][sport] = {k: res.get(k) for k in ("event", "live", "prev", "rows", "why", "error", "reverted")
                                if res.get(k) is not None}
        if sport == "cs2" and res.get("event") in ("fit", "revert", "expire"):
            try:                                        # the public record maps rows logged from now on at this version
                import esports_cal
                esports_cal.mark_live(data_dir(), now)
            except Exception as e:                      # noqa: BLE001
                out["sports"][sport]["mark_live_error"] = type(e).__name__
    return out


# ------------------------------------------------------------------------------------------------------------ server thread
def pull_remote(srv):
    """The sports service's live soccer / tennis versions -> remote.json. Any failure keeps the last good copy."""
    if not at.enabled():
        return None
    try:
        import workspace_sports
        doc, _ = workspace_sports.call(srv, "/api/sports/auto_tune")
        if not isinstance(doc, dict) or not isinstance(doc.get("sports"), dict):
            raise ValueError("not an auto-tune answer")
        STATE["pulled"] = at.write_remote(at.merge_remote(doc))   # a sport missing for a blip keeps its last copy
        STATE.update(pulled_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), pull_error=None)
    except Exception as e:                              # noqa: BLE001 - the transient-failure rule: keep the last grade
        STATE["pull_error"] = f"{type(e).__name__}: {str(e)[:120]}"
    return STATE["pulled"]


def _lock():
    d = at.default_dir()
    d.mkdir(parents=True, exist_ok=True)
    fh = open(d / "web.lock", "a+")
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fh
    except OSError:
        fh.close()
        return None


def _unlock(fh):
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:
        pass
    finally:
        fh.close()


def run_child():
    """One child run (nice 15) when memory allows and no other server process runs one. -> True when it ran."""
    if not at.enabled() or not due(datetime.now(timezone.utc))[0]:
        return False
    fh = _lock()
    if fh is None:
        return False
    try:
        try:
            import membudget
            adm = membudget.worker_headroom(membudget.process_memory())
            STATE["admission"] = adm
            if not adm.get("allowed"):
                return False
        except Exception:                               # noqa: BLE001 - no reading = no extra child
            return False
        cmd = [sys.executable, "-m", "auto_tune_web", "run"]
        if os.name == "posix":
            cmd = ["nice", "-n", "15"] + cmd
        try:
            p = subprocess.run(cmd, cwd=str(Path(__file__).resolve().parent), capture_output=True, text=True, timeout=900)
            STATE.update(child_rc=p.returncode, child_out=(p.stdout or p.stderr or "")[-2000:])
        except Exception as e:                          # noqa: BLE001
            STATE.update(child_rc=None, child_out=f"{type(e).__name__}: {str(e)[:200]}")
        STATE["child_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        at.reset_cache()
        return True
    finally:
        _unlock(fh)


def forever(srv):
    STATE["thread"] = True
    time.sleep(int(os.environ.get("AUTO_TUNE_START_DELAY_S", "300")))
    last_child = 0.0
    while True:
        try:
            pull_remote(srv)
            if time.time() - last_child >= CHECK_EVERY_S:
                last_child = time.time()
                run_child()
        except Exception:                               # noqa: BLE001 - the thread never dies
            pass
        time.sleep(PULL_S)


def start(srv):
    if not at.enabled():
        return None
    t = threading.Thread(target=forever, args=(srv,), daemon=True, name="auto-tune")
    t.start()
    return t


# ------------------------------------------------------------------------------------------------------------ owner page
def _sports_status(srv):
    base = os.getenv("SPORTS_API_BASE", "").rstrip("/")
    try:
        import urllib.request
        import workspace_sports
        token = workspace_sports.admin_token(srv)
        if not base.startswith("https://") or not token:
            return {"error": "sports connection unavailable"}

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None
        req = urllib.request.Request(base + "/api/sports/admin/auto_tune", headers={"Authorization": "Bearer " + token})
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=5) as r:
            raw = r.read(2_000_001)
        if len(raw) > 2_000_000:
            return {"error": "answer over budget"}
        return json.loads(raw)
    except Exception as e:                              # noqa: BLE001
        return {"error": f"sports status unavailable ({type(e).__name__})"}


def admin(srv):
    """Owner view: this service's status (CS2, LoL, the soccer / tennis copy) + the sports service's (NBA, NFL, soccer,
    tennis, new sports)."""
    return {"web": dict(at.status(), thread=dict(STATE)), "sports": _sports_status(srv)}


def admin_html(doc):
    e = html.escape
    parts = ["<!doctype html><meta charset=utf-8><title>Auto-tune</title><style>body{font:14px system-ui;margin:20px;"
             "background:#0d1117;color:#e6edf3}table{border-collapse:collapse;margin:8px 0 18px}td,th{border:1px solid #30363d;"
             "padding:3px 7px;text-align:right}th{background:#161b22}h2{margin-top:26px}.l{text-align:left}</style>",
             "<h1>Auto-tune: the grader re-fits itself every day</h1>",
             "<p>Each sport's shown chance is re-fitted once a day from settled results. Each chance moves at most "
             f"{at.max_step():.0%} a day, never flips a side, and Over and Under are fitted apart. A version is reverted "
             "automatically when the next settled results score worse than the map it replaced. Switches: AUTO_TUNE=0 "
             "(everything as before), AUTO_TUNE_&lt;SPORT&gt;=0.</p>"]
    for where in ("web", "sports"):
        s = doc.get(where) or {}
        if s.get("error"):
            parts.append(f"<h2>{e(where)} service</h2><p>{e(s['error'])}</p>")
            continue
        parts.append(f"<h2>{e(where)} service</h2><p>on: {e(str((s.get('flag') or {}).get('on')))}</p>")
        for sport, v in sorted((s.get("live") or {}).items()):
            if not v:
                parts.append(f"<h3>{e(sport)}: no live version (the previous layer serves)</h3>")
                continue
            parts.append(f"<h3>{e(sport)}: {e(v['version'])} (fitted {e(str(v.get('fitted_at')))}, {v.get('rows')} rows, "
                         f"previous {e(str(v.get('prev')))})</h3><table><tr><th class=l>side</th><th>n</th><th>share</th>"
                         "<th>hit</th><th>stated before</th><th>stated after</th><th>log loss before</th><th>after</th></tr>")
            for side, x in (v.get("sides") or {}).items():
                b, a = x.get("before") or {}, x.get("after") or {}
                parts.append(f"<tr><td class=l>{e(side)}</td><td>{x.get('n')}</td><td>{x.get('share')}</td><td>{b.get('hit')}</td>"
                             f"<td>{b.get('stated')}</td><td>{a.get('stated')}</td><td>{b.get('log_loss')}</td>"
                             f"<td>{a.get('log_loss')}</td></tr>")
            parts.append("</table><table><tr><th class=l>map</th>")
            tables = v.get("tables") or {}
            xs = next(iter(tables.values()), {}).get("x") or []
            parts.append("".join(f"<th>{x:.3f}</th>" for x in xs) + "</tr>")
            for g, t in tables.items():
                for k in ("before", "after"):
                    parts.append(f"<tr><td class=l>{e(g)} {k}</td>" + "".join(f"<td>{y:.3f}</td>" for y in t.get(k) or [])
                                 + "</tr>")
            parts.append("</table>")
        parts.append("<h3>log (newest last)</h3><table><tr><th class=l>at</th><th class=l>sport</th><th class=l>event</th>"
                     "<th class=l>version</th><th class=l>judge</th><th class=l>why / error</th></tr>")
        for x in (s.get("log") or [])[-40:]:
            j = (x.get("judge") or {})
            parts.append(f"<tr><td class=l>{e(str(x.get('at')))}</td><td class=l>{e(str(x.get('sport')))}</td>"
                         f"<td class=l>{e(str(x.get('event')))}</td><td class=l>{e(str(x.get('live')))}</td>"
                         f"<td class=l>{e(str(j.get('verdict')))} {e(str((j.get('current') or {}).get('log_loss')))} vs "
                         f"{e(str((j.get('previous') or {}).get('log_loss')))}</td>"
                         f"<td class=l>{e(str(x.get('why') or x.get('error') or ''))}</td></tr>")
        parts.append("</table>")
    return "".join(parts)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m auto_tune_web")
    ap.add_argument("cmd", choices=["run", "status"])
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "status":
        print(json.dumps(at.status(), indent=1, default=float))
        return 0
    print(json.dumps(run(force=a.force), indent=1, default=float), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
