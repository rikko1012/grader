"""orderly_stop.py (Dec 25 2026): the note a process of the website leaves when it is asked to stop.

Saving a setting in Render, a restart by hand and Render's own maintenance all end the process the same way: Render asks it to stop
(SIGTERM) and waits about 30 seconds. A crash and a process the system kills for its memory end without being asked. The next process
reads this note as its very first act, and the site watch (site_watch.boot) tells the owner about a restart without a release unless the
note proves that the stop was an orderly one. Dec 25, 03:52 UTC: the owner saved a setting and got an alarm for it.

Being asked is not proof enough. Render also restarts a site whose health check has failed for 60 seconds, and it asks that one in the
same way. So the note says as well whether the site was answering (doubt()). Whatever is not proven is told:
  - no note: a crash, a kill, a full disk, a stop asked for before Python could hear it;
  - a note with a doubt in it;
  - a note of another process than the one before this one. The note is read once and deleted at that moment, so a process that dies early
    has used it up and its own end is told. Processes that were stopped before they were noted themselves are carried along (ids).

The note is written by a thread of its own the moment the signal arrives, before anything else is saved: neither a slow stop, nor a start
that is still under way, nor Render killing the process in the end keeps it from the disk. Off: SCOUT_ORDERLY_STOP=0 (site_watch) = every
restart without a release is told, as before. Standard library only."""
import _thread
import http.client
import json
import os
import threading
import time
from pathlib import Path

NAME = "site_stop.json"
FAILS_S = 60                    # Render restarts a site whose health check has failed for this long; it asks every few seconds
GAP_S = 50                      # /health not answered for this long = it may have been that
LATELY_S = 180                  # such a gap, or a process killed by the system, this short before the stop leaves a doubt
ASK_S = 5.0                     # Render's own limit for one answer
DOOR_S = 4.0                    # the last question at the own door: a little less, so that its answer is on the disk before the process ends
KEEP_IDS = 5
EVENTS = "/sys/fs/cgroup/memory.events"
ID = f"{os.getpid()}-{time.time_ns()}"          # this process: the site watch keeps it in its record

_ME = {"born": time.monotonic(), "pid": None, "path": None, "port": None, "before": None, "asked": False,
       "answered": None, "stumbled": None, "kills": None, "killed": None}
_WRITTEN = threading.Event()


def _kills():
    """How many processes of this container the system has killed for memory so far, None = cannot be read."""
    try:
        with open(EVENTS, encoding="ascii") as f:
            return next((int(v) for k, v in (line.split() for line in f) if k == "oom_kill"), None)
    except (OSError, ValueError):
        return None


def begin(folder):
    """The first act of the server: take the note of the process before this one off the disk, and know where the own one goes."""
    _ME.update(pid=os.getpid(), path=Path(folder) / NAME if folder else None, before=None, kills=_kills())
    if not folder:
        return None
    path = _ME["path"]
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        raw = None
    try:
        path.unlink(missing_ok=True)
        doc = json.loads(raw) if raw else None
    except (OSError, ValueError):                       # a note that cannot be deleted would be read twice: it does not count
        doc = None
    if isinstance(doc, dict) and isinstance(doc.get("ids"), list) and doc["ids"] and isinstance(doc.get("doubt"), str):
        _ME["before"] = doc
    return _ME["before"]


def doubt_about(who):
    """How the process `who` ended: "" = a proven orderly stop, words = it was asked to stop, but; None = nobody asked it, as far as we know."""
    doc = _ME["before"]
    if doc is None or not who or who not in doc["ids"]:
        return None
    return doc["doubt"]


def door(port):
    """The server listens here from now on."""
    _ME["port"] = port


# ------------------------------------------------------------------------------------------------------- was the site answering?

def answered(now=None):
    """/health was just answered. Costs two assignments."""
    now, last = time.monotonic() if now is None else now, _ME["answered"]
    if last is not None and now - last >= GAP_S:
        _ME["stumbled"] = now
    _ME["answered"] = now


def stumbled():
    """The front door took longer than Render waits (site_watch.pulse, once a minute)."""
    _ME["stumbled"] = time.monotonic()


def look():
    """Once a minute: has the system killed a process of this container since the last time?"""
    n = _kills()
    if n is not None and _ME["kills"] is not None and n > _ME["kills"]:
        _ME["killed"] = time.monotonic()
    _ME["kills"] = n if n is not None else _ME["kills"]


def _seen_doubt():
    """What is known at the moment of the signal, without asking anybody."""
    look()
    now = time.monotonic()
    late = lambda k: _ME[k] is not None and now - _ME[k] < LATELY_S      # noqa: E731
    if late("killed"):
        return "the system had just killed one of its processes for memory"
    if now - _ME["born"] < FAILS_S:
        return ""                                       # not even up for as long as a health check has to fail
    if _ME["answered"] is None or now - _ME["answered"] >= GAP_S or late("stumbled"):
        return "it had not been answering the health check in time"
    return ""


def _door_doubt():
    """The question Render asks, at the own front door."""
    if time.monotonic() - _ME["born"] < FAILS_S:
        return ""
    t0 = time.monotonic()
    try:
        c = http.client.HTTPConnection("127.0.0.1", int(_ME["port"]), timeout=DOOR_S)
        try:
            c.request("GET", "/health", headers={"User-Agent": "orderly stop"})
            r = c.getresponse()
            r.read(100_000)
        finally:
            c.close()
        if r.status == 200 and time.monotonic() - t0 <= DOOR_S:
            return ""
    except (OSError, ValueError, TypeError, http.client.HTTPException):
        pass
    return "it did not answer the health check when it was asked to stop"


# ------------------------------------------------------------------------------------------------------------------------ the note

def _write(doubt, at):
    before = _ME["before"]
    ids = [ID, *(before["ids"] if before and not before["doubt"] else ())][:KEEP_IDS]
    path = _ME["path"]
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"ids": ids, "at": at, "doubt": doubt}, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _note():
    try:
        at = round(time.time())
        doubt = _seen_doubt()
        _write(doubt or "it could not be checked whether it was still answering", at)
        if not doubt:
            _write(_door_doubt(), at)
    except Exception:                                   # noqa: BLE001 - no note: the restart is told
        pass
    finally:
        _WRITTEN.set()


def asked():
    """Inside the signal handler: only starts the thread. _thread and not threading, whose locks the interrupted code may be holding. A
    process that was split off from this one inherits the handler and says nothing."""
    if _ME["asked"] or _ME["path"] is None or _ME["pid"] != os.getpid():
        return
    _ME["asked"] = True
    try:
        _thread.start_new_thread(_note, ())
    except RuntimeError:                                # no thread to be had: no note
        _WRITTEN.set()


def wait(seconds):
    """The end of the process waits for the note, this long at most."""
    if _ME["asked"]:
        _WRITTEN.wait(max(0.0, seconds))
