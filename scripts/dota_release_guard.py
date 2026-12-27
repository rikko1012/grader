"""Keep routine releases from interrupting Dota training on the shared web host.

Only an active fit or unfinished publication can delay a routine release.
Wait outside the ship lock for at most 20 minutes. Upcoming training and
unreadable status are advisory. Urgent releases and rollbacks never wait.
This module is used by the local release script, never the web process.
"""
import http.client
import json
import re
import time
from datetime import datetime

# The capture status is written every minute. A pass is killed at 25 min.
STATUS_AGE = 150
PASS_LIMIT = 25 * 60
BEFORE = 3 * 60
AFTER = 10 * 60
MAX_WAIT = 20 * 60
RETRAIN = 6 * 3600
POLL = 30
LIMIT = 256 * 1024
_TRUSTED = re.compile(r"(?:https://github\.com/|git@github\.com:)rikko1012/(?:grader|cs2-scout)(?:\.git)?/?", re.I)


def _number(value):
    return type(value) in (int, float) and 0 < value < float("inf")


def _epoch(value):
    if _number(value):
        return value
    if isinstance(value, str):
        try:
            t = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if t.tzinfo is not None:
                return t.timestamp()
        except (ValueError, OverflowError, OSError):
            pass
    return None


def _doc(value):
    return value if isinstance(value, dict) else {}


def status(doc, now):
    """Distinguish a live fit from an upcoming one, even on an empty slate."""
    if not _number(now) or not isinstance(doc, dict):
        return "unknown"
    if doc.get("enabled") is False:
        return "clear"
    supervisor = _doc(doc.get("supervisor"))
    s = _doc(doc.get("status"))
    if doc.get("enabled") is not True or supervisor.get("running") is not True:
        return "unknown"
    updated = _epoch(s.get("updated_at"))
    started = _epoch(supervisor.get("started_at"))
    fs = _doc(s.get("fit_state"))
    last = _doc(s.get("last_pass"))
    journal = s.get("fit_attempts")
    attempt = _doc(journal[-1]) if isinstance(journal, list) and journal else {}
    at = _epoch(attempt.get("started_at"))
    done = _epoch(last.get("finished_at"))
    running = _epoch(fs.get("started_at"))
    fresh = bool(updated and started and started <= updated <= now + 10 and now - updated <= STATUS_AGE)
    if not fresh:
        return "unknown"
    ok = _epoch(fs.get("ok_at")) if fs.get("state") == "ok" else None
    # The direct progress journal can lead the once-a-minute status file.
    # An old worker's unclosed entry alone is not a live fit.
    if started and started <= now + 10 and at and started <= at <= now + 10 and now - at <= PASS_LIMIT:
        if attempt.get("result") == "running" and not (ok and done and at <= ok <= done <= updated + 1):
            return "active"
        if attempt.get("result") in ("ok", "error") and (not done or done < at):
            return "active"  # the pass can publish from the prior model on errors
    if fs.get("state") == "running":
        if running and started <= running <= updated + 1 and now - running <= PASS_LIMIT:
            return "active"
        return "unknown"
    if fs.get("state") == "failed":
        failed = _epoch(fs.get("failed_at"))
        backoff = _doc(last.get("fit_backoff"))
        wait = backoff.get("wait_s")
        failures = fs.get("failures")
        if (not failed or not done or not failed <= done <= updated + 1
                or not _number(wait) or wait > RETRAIN or not fs.get("reason")
                or backoff.get("reason") != fs["reason"] or type(failures) is not int
                or failures < 0 or type(backoff.get("failures")) is not int
                or backoff["failures"] != failures):
            return "unknown"
        due = failed + wait
    elif fs.get("state") == "ok":
        if not ok or ok > updated + 1:
            return "unknown"
        if ok >= started and now - ok < PASS_LIMIT and (not done or done < ok):
            return "active"
        due = ok + RETRAIN
    else:
        return "unknown"
    return "due" if due - BEFORE <= now < due + AFTER else "clear"


def _read(path):
    # The existing ops key is only ever sent to this exact HTTPS origin.
    # http.client never follows redirects. No credential, response body or
    # exception text is printed, persisted, or passed to child processes.
    conn = None
    try:
        with path.open("rb") as fh:
            raw = fh.read(4097)
        if not 0 < len(raw) <= 4096:
            return None
        token = raw.decode("utf-8-sig").strip()
        if not token or not all(33 <= ord(c) < 127 for c in token):
            return None
        conn = http.client.HTTPSConnection("propsgrader.com", timeout=6)
        conn.request("GET", "/admin/dota/capture.json",
                     headers={"X-Admin-Token": token, "Accept": "application/json"})
        r = conn.getresponse()
        if r.status != 200:
            return None
        data = r.read(LIMIT + 1)
        return json.loads(data) if len(data) <= LIMIT else None
    except (OSError, ValueError, http.client.HTTPException, RecursionError, OverflowError):
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass


def wait(ops, remote):
    """Report whether the operator waited, so the caller rechecks main."""
    if not ops or not _TRUSTED.fullmatch(remote):
        return False
    path = ops / ".admin_token"
    if not path.is_file():
        return False
    deadline = time.monotonic() + MAX_WAIT
    waiting = False
    while time.monotonic() < deadline:
        state = status(_read(path), time.time())
        if state != "active":
            if state == "unknown":
                print("Dota training status unavailable. Continuing the release.", flush=True)
            elif state == "due":
                print("Dota training is due. No active run confirmed. Continuing the release.", flush=True)
            return waiting
        if not waiting:
            print("Dota training is in progress. Waiting up to 20 minutes before the web restart. "
                  "Emergency rollback is available.", flush=True)
        waiting = True
        time.sleep(max(0, min(POLL, deadline - time.monotonic())))
    print("Dota training wait reached 20 minutes. Continuing the release.", flush=True)
    return waiting
