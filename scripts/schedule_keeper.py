"""Schedule keeper: one dispatcher for workflows whose GitHub cron never fires.

GitHub has not run a single `schedule` event in this repository (checked
Dec 11 2026: 0 scheduled runs ever, after a cron edit and a disable/enable).
This keeper runs inside one long GitHub job. Every few minutes it asks
GitHub when each target workflow was last started (by any event) and
dispatches it only when it is due. A run started any other way, including a
working cron, counts, so nothing is ever started twice.

Shortly before the job's time limit it dispatches the next keeper run. The
GITHUB_TOKEN may do this: GitHub creates runs for workflow_dispatch events
made with GITHUB_TOKEN.

Only the standard library is used. The token is read from the environment
and never printed.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

API = "https://api.github.com"

# workflow file -> minimum seconds between starts
TARGETS = {
    "hardrock-collector.yml": 5 * 60,
    "sport-history-backfill.yml": 60 * 60,
}
SELF = "schedule-keeper.yml"
TICK_S = 60
SLACK_S = 20  # dispatch a little early: a run takes time to register


def _req(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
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


def _ts(s: str) -> float:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def last_start(runs: list[dict]) -> float | None:
    """Newest created_at among runs (any event, any status)."""
    stamps = [_ts(r["created_at"]) for r in runs if r.get("created_at")]
    return max(stamps) if stamps else None


def due(last: float | None, every_s: int, now: float) -> bool:
    """A target is due when it never ran or its last start is old enough."""
    return last is None or now - last >= every_s - SLACK_S


def tick(now: float, log=print) -> dict:
    out = {}
    for wf, every in TARGETS.items():
        code, body = _req("GET", f"/actions/workflows/{wf}/runs?per_page=5")
        if code != 200:
            log(f"{wf}: could not read runs (HTTP {code}); skipped this tick")
            out[wf] = "read_failed"
            continue
        last = last_start(body.get("workflow_runs", []))
        if not due(last, every, now):
            out[wf] = "not_due"
            continue
        code, _ = _req("POST", f"/actions/workflows/{wf}/dispatches", {"ref": "main"})
        log(f"{wf}: dispatched (HTTP {code})")
        out[wf] = "dispatched" if code == 204 else f"dispatch_failed_{code}"
    return out


def main() -> int:
    run_for = int(os.environ.get("KEEPER_RUN_S", str(340 * 60)))
    start = time.time()
    while time.time() - start < run_for:
        tick(time.time())
        time.sleep(TICK_S)
    code, _ = _req("POST", f"/actions/workflows/{SELF}/dispatches", {"ref": "main"})
    print(f"next keeper dispatched (HTTP {code})")
    return 0 if code == 204 else 1


if __name__ == "__main__":
    sys.exit(main())
