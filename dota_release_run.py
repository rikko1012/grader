"""Owner tools: run the DOTA-REL-1 release check on the server (dr-1209). Owner 2026-12-09: "we've had enough dota games
turn grades on" - the check (EVAL_PROTOCOL.md) had never run, because its only runner was the Render shell.

One run = the two registered steps, unchanged, in a low-priority child process each:
  python -m dota_release_export --out <temp rows.jsonl> --db      (reads the forecast journal + read-only Postgres)
  python -m gradecore dota-release --rows <rows> --out <release dir>   (wall clock ONLY: no --now, ever)
A wall-clock run after both minimums (7 days, 500 decided legs) is a registered look (write-once, at most four per cohort):
that is the point. Before them it writes progress only. The release folder is the one the member loader reads
(dota_estimates.release_dir()). Nothing here grades, promotes or sets SCOUT_DOTA_GRADES_PROMOTED - letters still need a
passing look AND that owner flag (gradecore.dota_policy). One run at a time; refused under memory pressure; mem-1223: its children
start only in their turn, never on top of the learning child, a Dota pass or a LoL build."""
import os
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RESERVE_MB = 600            # export holds the rows (~6k forecasts + line states + results) - kept well above the pass reserve
TIMEOUT_S = 1500
TAIL = 3000
WAIT_S, GIVE_UP_S = 1800, 3600      # its turn after the other helper jobs (membudget.job): asked by hand, nobody waits for it
_LOCK = threading.Lock()
_S = {"running": False, "step": None, "started_at": None, "finished_at": None, "result": None, "tail": {}, "admission": None}


def _iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def release_dir():
    import dota_estimates
    return Path(dota_estimates.release_dir())


def low(cmd):
    """The command at low priority. By the nice program, not by preexec_fn: Python code between fork and exec can hang in a process with
    many threads (Python's own warning for preexec_fn)."""
    return ["nice", "-n", "10", *cmd] if os.name == "posix" else list(cmd)


def commands(rows, out):
    return [("export", [sys.executable, "-m", "dota_release_export", "--out", str(rows), "--db"]),
            ("check", [sys.executable, "-m", "gradecore", "dota-release", "--rows", str(rows), "--out", str(out)])]


def status():
    return {k: (dict(v) if isinstance(v, dict) else v) for k, v in _S.items()}


def _admission():
    import membudget
    return membudget.worker_headroom(membudget.process_memory(), reserve_mb=RESERVE_MB)


@contextmanager
def in_turn(state):
    """Both exports (dota_cal_run too) run as one helper job; None = other jobs or the memory left no room for an hour, nothing ran."""
    import membudget
    state["step"] = "waiting for its turn"
    with membudget.job("dota-export", RESERVE_MB, max_wait_s=WAIT_S, give_up_s=GIVE_UP_S) as turn:
        if turn is None:
            state["result"] = "no room beside the other helper jobs: try again later"
        yield turn


def start(run=None, admission=None):
    """-> {"started": bool, ...}. Returns at once; the run goes on in a thread."""
    with _LOCK:
        if _S["running"]:
            return {"started": False, "reason": "a release check is already running", **status()}
        adm = (admission or _admission)()
        _S["admission"] = adm
        if not adm.get("allowed"):
            return {"started": False, "reason": "memory pressure: try again later", **status()}
        _S.update(running=True, step="export", started_at=_iso(), finished_at=None, result=None, tail={})
    threading.Thread(target=_run, args=(run or subprocess.run,), daemon=True, name="dota-release-run").start()
    return {"started": True, **status()}


def _run(run):
    try:
        out = release_dir()
        out.mkdir(parents=True, exist_ok=True)
        with in_turn(_S) as turn, tempfile.TemporaryDirectory(prefix="dota-release-") as td:
            if turn is None:
                return
            for step, cmd in commands(Path(td) / "rows.jsonl", out):
                _S["step"] = step
                p = run(low(cmd), cwd=str(ROOT), capture_output=True, text=True, timeout=TIMEOUT_S)
                _S["tail"][step] = {"exit": p.returncode, "stdout": (p.stdout or "")[-TAIL:], "stderr": (p.stderr or "")[-TAIL:]}
                if p.returncode:
                    _S["result"] = f"{step} failed (exit {p.returncode})"
                    return
        _S["result"] = "ok"
    except subprocess.TimeoutExpired:
        _S["result"] = f"{_S['step']} timed out after {TIMEOUT_S} s"
    except Exception as e:                                  # never raises into the server
        _S["result"] = f"{type(e).__name__}: {e}"[:300]
    finally:
        _S.update(running=False, step=None, finished_at=_iso())
