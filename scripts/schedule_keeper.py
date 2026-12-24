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
from datetime import datetime, timezone

API = "https://api.github.com"
BRANCH = "main"

# workflow file -> minimum seconds between starts
TARGETS = {
    "hardrock-collector.yml": 5 * 60,
    "sport-history-backfill.yml": 60 * 60,
    "site-watch.yml": 10 * 60,          # sw-1: looks at the site from outside, and brings this keeper back when it has died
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


def _runs(wf: str, per_page: int = 10) -> tuple[int, list[dict]]:
    code, body = _req("GET", f"/actions/workflows/{wf}/runs?branch={BRANCH}&per_page={per_page}")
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


# --- history delivery recovery (delivery-auto-1211) ---------------------------
# GitHub does not create `workflow_run` events for runs started by
# GITHUB_TOKEN. Every backfill this keeper dispatches is such a run, so the
# continuation's workflow_run trigger never fired (failed runs 48784279080,
# 48794122599, 48804732910, 48816163741, 48827584574: 0 continuations).
# The keeper therefore starts recovery itself, through workflow_dispatch, which
# GITHUB_TOKEN is allowed to create.
#
#   recover():   the NEWEST completed main backfill failed/cancelled/timed out
#                -> one continuation for the sports whose handoff step did not
#                finish caught_up. Marker 'backfill-<run id>' in the run name
#                (durable, read back from the API) = at most one per failed run.
#                Older failures are superseded: state chains through the cache,
#                and the continuation always restores the newest state.
#   reconcile(): every RECONCILE_EVERY_S, the newest delivery attempt per
#                sport (backfill handoff step or continuation delivery step).
#                Sports that are behind get one continuation; when all are
#                caught up it only reads (a few API calls, seconds).
#
# Both: nothing while a backfill or continuation is queued/running (one
# pending job per concurrency group; a newer pending job cancels the older),
# MAX_DISPATCH_PER_HOUR across both, never an empty sports list. A sport whose
# store does not exist ('no_history') is never dispatched: delivery cannot
# create rows. It is a collection problem and is only logged.
BACKFILL = "sport-history-backfill.yml"
CONTINUATION = "history-delivery-continuation.yml"
RELAY_SPORTS = ("mlb", "nhl", "wnba", "cbb", "cfb", "valorant", "cod")
HANDOFF_STEP = "Hand off new-sport history after collection"       # backfill job step
DELIVER_STEP = "Resume delivery without collecting or regrading"    # continuation job step
NO_HISTORY_STEP = "Delivery state no_history"                       # runs only for that state
FAILED = ("failure", "cancelled", "timed_out")
IN_FLIGHT = ("queued", "in_progress", "waiting", "pending", "requested")
RECOVER_EVERY_S = 180
RECONCILE_EVERY_S = 2 * 3600
SETTLE_S = 60                 # let a just-finished run's job data settle
RECOVER_MAX_AGE_S = 3 * 3600  # older failures are left to reconcile
MAX_DISPATCH_PER_HOUR = 2
CONFIRM_S = 240               # an unconfirmed dispatch is retried only after this
MAX_TRIES = 2                 # per marker; then reconcile owns it
RECONCILE_SCAN = 8            # newest completed runs read per reconcile


def job_sport(job: dict) -> str | None:
    name = str(job.get("name") or "")
    for prefix in ("Backfill ", "Finish delivery "):
        if name.startswith(prefix):
            sport = name[len(prefix):].strip()
            return sport if sport in RELAY_SPORTS else None
    return None


def delivery_state(job: dict) -> str | None:
    """caught_up | no_history | behind, or None when delivery never ran."""
    steps = {s.get("name"): s.get("conclusion") for s in job.get("steps") or []
             if isinstance(s, dict)}
    step = HANDOFF_STEP if HANDOFF_STEP in steps else DELIVER_STEP
    outcome = steps.get(step)
    if outcome in (None, "skipped"):
        return None
    if outcome == "success":
        return "caught_up"
    if steps.get(NO_HISTORY_STEP) == "success":
        return "no_history"
    return "behind"


def run_states(jobs: list[dict]) -> dict:
    out = {}
    for job in jobs:
        sport = job_sport(job) if isinstance(job, dict) else None
        if sport:
            state = delivery_state(job)
            if state:
                out[sport] = state
    return out


def _marker_seen(runs: list[dict], marker: str) -> bool:
    return any(marker in str(r.get("display_title") or "").split() for r in runs)


def _created_within(runs: list[dict], now: float, seconds: float) -> int:
    n = 0
    for r in runs:
        try:
            n += now - _ts(r["created_at"]) < seconds
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return n


def _completed(runs: list[dict]) -> list[dict]:
    done = []
    for r in runs:
        try:
            if r.get("status") == "completed" and r.get("head_branch") == BRANCH:
                done.append((_ts(r["updated_at"]), r))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return [r for _, r in sorted(done, key=lambda x: x[0], reverse=True)]


class Recovery:
    def __init__(self):
        self.handled: set[str] = set()
        self.tries: dict[str, tuple[int, float]] = {}
        self.sent: list[float] = []        # dispatch times not yet visible via the API
        self.next_recover = 0.0
        self.next_reconcile = 0.0

    def _jobs(self, run_id) -> tuple[int, list[dict]]:
        code, body = _req("GET", f"/actions/runs/{run_id}/jobs?per_page=100")
        jobs = body.get("jobs") if isinstance(body, dict) else None
        if code != 200 or not isinstance(jobs, list):
            return code or -1, []
        return 200, jobs

    def _dispatch(self, sports: list[str], marker: str, now: float, conts: list[dict], log) -> str:
        if not sports:
            return "nothing_to_deliver"
        self.sent = [t for t in self.sent if now - t < 3600]
        visible = _created_within(conts, now, 3600)
        if max(visible, len(self.sent)) >= MAX_DISPATCH_PER_HOUR:
            log(f"delivery: {marker} held, {MAX_DISPATCH_PER_HOUR} continuations already started this hour")
            return "capped"
        n, last = self.tries.get(marker, (0, 0.0))
        if n and now - last < CONFIRM_S:
            return "awaiting_confirmation"
        if n >= MAX_TRIES:
            self.handled.add(marker)
            log(f"delivery: {marker} not confirmed after {n} dispatches; reconcile will retry")
            return "gave_up"
        body = {"ref": BRANCH, "inputs": {"sports": json.dumps(sorted(sports)), "source": marker}}
        code, _ = _req("POST", f"/actions/workflows/{CONTINUATION}/dispatches", body)
        self.tries[marker] = (n + 1, now)
        self.sent.append(now)
        log(f"delivery: continuation {marker} for {','.join(sorted(sports))} (HTTP {code})")
        if code == 204:
            self.handled.add(marker)
            return "dispatched"
        return f"dispatch_unconfirmed_{code}"

    def recover(self, now: float, log=print) -> str:
        code, runs = _runs(BACKFILL)
        if code != 200:
            return "read_failed"
        if any(r.get("status") in IN_FLIGHT for r in runs):
            return "backfill_running"
        done = _completed(runs)
        if not done or done[0].get("conclusion") not in FAILED:
            return "idle"
        src = done[0]
        marker = f"backfill-{src.get('id')}"
        if marker in self.handled:
            return "idle"
        age = now - _ts(src["updated_at"])
        if age < SETTLE_S:
            return "settling"
        if age > RECOVER_MAX_AGE_S:
            self.handled.add(marker)
            return "too_old"
        code, conts = _runs(CONTINUATION, 30)
        if code != 200:
            return "read_failed"
        if _marker_seen(conts, marker):
            self.handled.add(marker)
            return "already_started"
        if any(r.get("status") in IN_FLIGHT for r in conts):
            return "continuation_running"
        code, jobs = self._jobs(src["id"])
        if code != 200:
            return "read_failed"
        states = run_states(jobs)
        for sport in sorted(s for s, v in states.items() if v == "no_history"):
            log(f"delivery: {sport} has no history store (collection problem); not dispatched")
        behind = [s for s, v in states.items() if v == "behind"]
        if not behind:
            self.handled.add(marker)
            return "nothing_to_deliver"
        return self._dispatch(behind, marker, now, conts, log)

    def reconcile(self, now: float, log=print) -> str:
        # A run dispatched moments ago may not be listed yet: treat it as in
        # flight, or recover + reconcile in one step would dispatch twice.
        if any(now - t < CONFIRM_S for t in self.sent):
            return "busy"
        code, bruns = _runs(BACKFILL)
        if code != 200:
            return "read_failed"
        code, conts = _runs(CONTINUATION, 30)
        if code != 200:
            return "read_failed"
        if any(r.get("status") in IN_FLIGHT for r in bruns + conts):
            return "busy"
        states: dict = {}
        for run in _completed(bruns + conts)[:RECONCILE_SCAN]:
            code, jobs = self._jobs(run["id"])
            if code != 200:
                return "read_failed"
            for sport, state in run_states(jobs).items():
                states.setdefault(sport, state)
            if len(states) == len(RELAY_SPORTS):
                break
        for sport in sorted(s for s, v in states.items() if v == "no_history"):
            log(f"delivery: {sport} has no history store (collection problem); not dispatched")
        behind = [s for s, v in states.items() if v == "behind"]
        if not behind:
            return "all_caught_up"
        stamp = datetime.fromtimestamp(now, tz=timezone.utc).strftime("%Y%m%dT%H%M")
        return self._dispatch(behind, f"reconcile-{stamp}", now, conts, log)

    def step(self, now: float, log=print) -> dict:
        """Called every tick; never raises, never blocks the scheduler."""
        out = {}
        if now >= self.next_recover:
            self.next_recover = now + RECOVER_EVERY_S
            try:
                out["recover"] = self.recover(now, log)
            except Exception as e:
                log(f"delivery recover error {type(e).__name__}")
                out["recover"] = "error"
            if now >= self.next_reconcile:
                try:
                    out["reconcile"] = self.reconcile(now, log)
                except Exception as e:
                    log(f"delivery reconcile error {type(e).__name__}")
                    out["reconcile"] = "error"
                # busy/unreadable: try again at the next recover slot
                if out["reconcile"] not in ("busy", "read_failed", "error"):
                    self.next_reconcile = now + RECONCILE_EVERY_S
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
    recovery = Recovery()
    while time.monotonic() - start < run_for:
        try:
            tick(time.time())
        except Exception as e:
            print(f"tick error {type(e).__name__}; continuing")
        if os.environ.get("KEEPER_DELIVERY_RECOVERY", "1") == "1":
            try:
                recovery.step(time.time())
            except Exception as e:
                print(f"delivery recovery error {type(e).__name__}; continuing")
        time.sleep(TICK_S)
    return 0 if handoff(os.environ.get("GITHUB_RUN_ID", "")) else 1


if __name__ == "__main__":
    sys.exit(main())
