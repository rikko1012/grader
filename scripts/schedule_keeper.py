"""Schedule keeper: one dispatcher for workflows whose GitHub cron never fires.

GitHub had not run a single `schedule` event in this repository as of Dec 11
2026 (0 ever, still 0 after a cron edit and a disable/enable). This keeper
runs inside one long GitHub job. Every minute it asks GitHub when each target
workflow last started on main (any event) and dispatches the target only when
it is due. A run started another way, including native cron, counts toward
"recently started". This makes duplicates rare but not impossible: a native
cron firing between our read and our dispatch can race. Target workflows keep
their own concurrency groups and idempotent collection for that case.

Before the job's time limit it hands off to a new keeper run, using bounded
retries. After any ambiguous dispatch it checks by run id that no successor
already exists. (GitHub does create workflow_dispatch runs from GITHUB_TOKEN.)

LIMITATION: if every handoff attempt fails, the chain STOPS. Until someone
dispatches "Schedule keeper" again (or native cron starts working), it will
not restart itself. The job then exits non-zero so the failure is visible.

Standard library only. The token is read from the environment and never
printed.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

API = "https://api.github.com"
BRANCH = "main"

# workflow file -> minimum seconds between starts
TARGETS = {
    "hardrock-collector.yml": 5 * 60,
    "sport-history-backfill.yml": 60 * 60,
}
SELF = "schedule-keeper.yml"
TICK_S = 60
RUN_S = 330 * 60        # loop time; leaves >= 20 min of the 355 min limit for handoff
SLACK_S = 20            # dispatch slightly early: runs take time to register
HANDOFF_TRIES = 6       # bounded retries for the successor dispatch
HANDOFF_WAIT_S = 30     # base backoff between handoff attempts (x attempt)
CONFIRM_WAIT_S = 10     # time for a dispatched run to appear before checking

TRANSIENT = (urllib.error.URLError, TimeoutError, ConnectionError, OSError,
             ValueError)  # URLError subclasses OSError; ValueError covers bad JSON


def _req(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    """HTTP call. Never raises: (status, json) or (0, {}) on a transport error."""
    repo = os.environ["GITHUB_REPOSITORY"]
    url = f"{API}/repos/{repo}{path}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        return e.code, {}
    except TRANSIENT:
        return 0, {}


def _ts(s: str) -> float:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def last_start(runs: list[dict]) -> float | None:
    """Newest created_at among main-branch runs (any event, any status)."""
    stamps = [_ts(r["created_at"]) for r in runs
              if r.get("created_at") and r.get("head_branch", BRANCH) == BRANCH]
    return max(stamps) if stamps else None


def due(last: float | None, every_s: int, now: float) -> bool:
    """Due when the target never ran on main or its last start is old enough."""
    return last is None or now - last >= every_s - SLACK_S


def _runs(wf: str, extra: str = "") -> tuple[int, list[dict]]:
    code, body = _req("GET", f"/actions/workflows/{wf}/runs?branch={BRANCH}&per_page=10{extra}")
    runs = body.get("workflow_runs") if isinstance(body, dict) else None
    if code != 200:
        return code or 0, []
    if not isinstance(runs, list):  # 200 with a malformed body: treat as unread
        return -1, []
    return 200, runs


def tick(now: float, log=print) -> dict:
    out = {}
    for wf, every in TARGETS.items():
        try:
            code, runs = _runs(wf)
            if code != 200:
                log(f"{wf}: could not read runs (HTTP {code}); skipped this tick")
                out[wf] = "read_failed"
                continue
            if not due(last_start(runs), every, now):
                out[wf] = "not_due"
                continue
            code, _ = _req("POST", f"/actions/workflows/{wf}/dispatches", {"ref": BRANCH})
            log(f"{wf}: dispatched (HTTP {code})")
            out[wf] = "dispatched" if code == 204 else f"dispatch_failed_{code}"
        except Exception as e:  # never let one target end the chain
            log(f"{wf}: tick error {type(e).__name__}; skipped this tick")
            out[wf] = "error"
    return out


def successor_exists(since: float, own_id: str) -> bool:
    """A pending/running successor, never a cancelled or finished attempt."""
    code, runs = _runs(SELF)
    if code != 200:
        return False
    for r in runs:
        if not isinstance(r, dict) or r.get('head_branch') != BRANCH:
            continue
        if r.get('status') not in ('queued','in_progress','waiting','pending','requested'):
            continue
        if not str(r.get('id','')).isdigit() or str(r['id']) == str(own_id):
            continue
        try:
            if _ts(r['created_at']) >= since - 5:
                return True
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return False


def handoff(own_id: str, log=print, sleep=time.sleep, clock=time.time) -> bool:
    """Request a successor with bounded retries and identity confirmation.

    Before every retry it checks whether an earlier, ambiguous attempt already
    created a successor, so a lost 204 does not produce two successors.
    """
    since = clock()
    for attempt in range(1, HANDOFF_TRIES + 1):
        if attempt > 1:
            sleep(CONFIRM_WAIT_S)
            if successor_exists(since, own_id):
                log("successor keeper confirmed after an ambiguous dispatch")
                return True
        code, _ = _req("POST", f"/actions/workflows/{SELF}/dispatches", {"ref": BRANCH})
        if code == 204:
            log(f"next keeper dispatched (attempt {attempt})")
            return True
        log(f"successor dispatch attempt {attempt} failed (HTTP {code})")
        sleep(HANDOFF_WAIT_S * attempt)
    sleep(CONFIRM_WAIT_S)
    if successor_exists(since, own_id):
        log("successor keeper confirmed after retries")
        return True
    log("KEEPER CHAIN STOPPED: no successor could be dispatched. "
        "Re-run 'Schedule keeper' (workflow_dispatch) to restart it.")
    return False


def main() -> int:
    run_for = int(os.environ.get("KEEPER_RUN_S", str(RUN_S)))
    start = time.monotonic()
    while time.monotonic() - start < run_for:
        try:
            tick(time.time())
        except Exception as e:
            print(f"tick error {type(e).__name__}; continuing")
        time.sleep(TICK_S)
    return 0 if handoff(os.environ.get("GITHUB_RUN_ID", "")) else 1


if __name__ == "__main__":
    sys.exit(main())
