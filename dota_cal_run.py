"""Owner tools: export the settled DOTA-REL-1 legs for the DOTA-CAL-1 walk-forward check (CAL_PROTOCOL_1211.md).

One run, in low-priority child processes:
  python -m dota_release_export --out <temp rows.jsonl> --db       (the release check's own export, unchanged, read-only)
  python -m dota_cal_export --rows <temp rows> --out <release dir>/cal/legs_latest.json
It never runs `gradecore dota-release`: no look is spent and no look file or ledger is touched. Nothing here grades.
POST /admin/dota/cal_legs_run starts it; GET /admin/dota/cal_legs.json returns the run state and the saved legs file.
"""
import json
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import dota_release_run as R

MAX_BYTES = 8 * 1024 * 1024
_LOCK = threading.Lock()
_S = {"running": False, "step": None, "started_at": None, "finished_at": None, "result": None, "tail": {}, "admission": None}


def legs_path():
    return R.release_dir() / "cal" / "legs_latest.json"


def commands(rows, out):
    return [("export", [sys.executable, "-m", "dota_release_export", "--out", str(rows), "--db"]),
            ("legs", [sys.executable, "-m", "dota_cal_export", "--rows", str(rows), "--out", str(out)])]


def status():
    return {k: (dict(v) if isinstance(v, dict) else v) for k, v in _S.items()}


def saved():
    p = legs_path()
    try:
        if p.stat().st_size > MAX_BYTES:
            return {"state": "too_large"}
        return {"state": "ok", **json.loads(p.read_text(encoding="utf-8"))}
    except FileNotFoundError:
        return {"state": "not_run"}
    except (OSError, ValueError):
        return {"state": "unreadable"}


def start(run=None, admission=None):
    with _LOCK:
        if _S["running"] or R.status().get("running"):
            return {"started": False, "reason": "a Dota export is already running", **status()}
        adm = (admission or R._admission)()
        _S["admission"] = adm
        if not adm.get("allowed"):
            return {"started": False, "reason": "memory pressure: try again later", **status()}
        _S.update(running=True, step="export", started_at=R._iso(), finished_at=None, result=None, tail={})
    threading.Thread(target=_run, args=(run or subprocess.run,), daemon=True, name="dota-cal-legs").start()
    return {"started": True, **status()}


def _run(run):
    try:
        out = legs_path()
        out.parent.mkdir(parents=True, exist_ok=True)
        with R.in_turn(_S) as turn, tempfile.TemporaryDirectory(prefix="dota-cal-") as td:
            if turn is None:
                return
            for step, cmd in commands(Path(td) / "rows.jsonl", out):
                _S["step"] = step
                p = run(cmd, cwd=str(R.ROOT), capture_output=True, text=True, timeout=R.TIMEOUT_S,
                        preexec_fn=R._nice if R.os.name == "posix" else None)
                _S["tail"][step] = {"exit": p.returncode, "stdout": (p.stdout or "")[-R.TAIL:], "stderr": (p.stderr or "")[-R.TAIL:]}
                if p.returncode:
                    _S["result"] = f"{step} failed (exit {p.returncode})"
                    return
        _S["result"] = "ok"
    except subprocess.TimeoutExpired:
        _S["result"] = f"{_S['step']} timed out after {R.TIMEOUT_S} s"
    except Exception as e:                                  # never raises into the server
        _S["result"] = f"{type(e).__name__}: {e}"[:300]
    finally:
        _S.update(running=False, step=None, finished_at=R._iso())
