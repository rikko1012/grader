"""member_delete.py - the sports service's part of "Delete account" (delacct-1224; the web service's part is account_delete.py there).

  POST /api/sports/account/delete   {"at": <when the member deleted>, "until": <rows from before this second go>, "late": true|false}
                                    -> {"done": true} everything is gone | {"done": false} still at it, ask again
                                   {"ask": true} -> {"ready": true}, and nothing else happens: the web service asks before it deletes anything

The route is there unless SCOUT_DELETE_ACCOUNT=0 on THIS service (then unknown, 404, as in a version before it). The web service calls it with a token it minted for that
member and for this very order: the body stands in the token too, word for word, and without that nothing is done. A member's own token, which
every browser can get, starts no deletion. Who is deleted is the token's subject and nothing else. Deleted: tracked picks and their results (picks.db), loaded / copied events
(slips.db), questions and answers (assistant.db), and the same member's lines in both spools, blanked at equal length because the worker keeps
byte offsets into those files. Kept: copied slips (nameless), today's question count (the daily limit; the assistant's own purge takes it).

A token lives up to 15 minutes, so one from before the deletion could still write here: member_deleted.db holds (subject, at) and service.py
refuses such tokens until they have all expired. The web service calls a second time (late) after that.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone

import scout_flags

from . import authtoken, config

ROUTE = "/api/sports/account/delete"
KEEP_S = 2 * 86400              # far longer than a token (authtoken.MAX_TTL_S)
WAIT_S = 2.5                    # the answer waits this long for the work; then "still at it"
_LOCK = threading.Lock()
_GONE = {"path": None, "at": {}}
_RUNS = {}                      # (subject, late, when they deleted) -> the thread at work for it


def on() -> bool:
    return scout_flags.unless_off("SCOUT_DELETE_ACCOUNT")


def _path():
    return config.DATA_DIR / "member_deleted.db"


@contextmanager
def _db(path, write=True):
    con = sqlite3.connect(path, timeout=20, isolation_level=None)
    try:
        con.execute("PRAGMA secure_delete=ON")
        con.execute("BEGIN IMMEDIATE")
        try:
            yield con
        except BaseException:
            con.execute("ROLLBACK")
            raise
        con.execute("COMMIT")
    finally:
        con.close()


def _load():
    """The refusals, read once per data folder. Raises when the file is there and cannot be read."""
    p = _path()
    if _GONE["path"] == str(p):
        return _GONE["at"]
    with _LOCK:
        if _GONE["path"] != str(p):
            at = {}
            if p.exists():
                with _db(p) as con:
                    con.execute("CREATE TABLE IF NOT EXISTS gone (sub TEXT PRIMARY KEY, at INTEGER NOT NULL)")
                    con.execute("DELETE FROM gone WHERE at < ?", (int(time.time()) - KEEP_S,))
                    at = dict(con.execute("SELECT sub, at FROM gone"))
            _GONE.update(path=str(p), at=at)
        return _GONE["at"]


def refused(sub, iat) -> bool:
    """service.py: is this token from before its member deleted the account data?"""
    if not on() or not sub:
        return False
    try:
        at = _load().get(sub)
    except (sqlite3.Error, OSError):
        return False
    return at is not None and iat <= at


def _remember(sub, at):
    _load()
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        with _db(p) as con:
            con.execute("CREATE TABLE IF NOT EXISTS gone (sub TEXT PRIMARY KEY, at INTEGER NOT NULL)")
            con.execute("INSERT INTO gone VALUES (?,?) ON CONFLICT(sub) DO UPDATE SET at=MAX(at, excluded.at)", (sub, at))
        _GONE["at"][sub] = max(at, _GONE["at"].get(sub, 0))


# ------------------------------------------------------------------------------------------------------ the stores
def _blank(folder, mhash, stamp, until):
    """The member's lines in one spool become spaces of the same length. Read line by line; nothing else in the file moves."""
    mark = f'"{mhash}"'.encode()
    for f in sorted(folder.glob("*.jsonl")) if folder.exists() else []:
        with open(f, "r+b") as fh:
            at = 0
            while True:
                fh.seek(at)
                raw = fh.readline()
                if not raw.endswith(b"\n"):             # the end, or a line that is being written now (the late call sees it)
                    break
                if mark in raw:
                    try:
                        r = json.loads(raw)
                    except ValueError:
                        r = {}
                    if r.get("member") == mhash and str(r.get(stamp) or "") < until:
                        fh.seek(at)
                        fh.write(b" " * (len(raw.rstrip(b"\r\n"))))
                        fh.flush()
                at += len(raw)


def _picks(sub, until):
    from . import picks
    picks.drain(5.0)
    mh = picks.member_hash(sub)
    _blank(picks.spool_dir(), mh, "tracked_at", until)
    if not picks.db_path().exists():
        return
    picks.connect().close()                             # its schema, its trigger
    with _db(picks.db_path()) as con:
        con.execute("DROP TRIGGER IF EXISTS picks_nodel")
        con.execute("DELETE FROM settlements WHERE pick_id IN (SELECT pick_id FROM picks WHERE member=? AND tracked_at < ?)", (mh, until))
        con.execute("DELETE FROM picks WHERE member=? AND tracked_at < ?", (mh, until))
        con.execute("DELETE FROM settlements WHERE pick_id NOT IN (SELECT pick_id FROM picks)")     # settled while its pick went
        con.execute(next(s for s in picks.SCHEMA if "picks_nodel" in s))


def _slips(sub, until):
    from .slips import log
    log.drain(5.0)
    mh = log.member_hash(sub)
    _blank(log.spool_dir(), mh, "logged_at", until)
    if not log.db_path().exists():
        return
    log.connect().close()
    with _db(log.db_path()) as con:
        con.execute("DELETE FROM events WHERE member=? AND logged_at < ?", (mh, until))


def _assistant(sub, until):
    from .assistant import runs
    if not runs.path().exists():
        return
    who = ("member:" + sub, "admin:" + sub)
    with runs.opened() as con:
        open_runs = [r[0] for r in con.execute("SELECT run_id FROM runs WHERE member IN (?,?) AND created_at < ? AND state IN "
                                               "('queued','running')", (*who, until))]
        for rid in open_runs:                           # the runner stops at its next step
            runs.request_cancel(con, rid)
    with _db(runs.path()) as con:
        mine = "SELECT run_id FROM runs WHERE member IN (?,?) AND created_at < ?"
        con.execute(f"DELETE FROM events WHERE run_id IN ({mine})", (*who, until))
        con.execute("DELETE FROM runs WHERE member IN (?,?) AND created_at < ?", (*who, until))
        con.execute("DELETE FROM events WHERE run_id NOT IN (SELECT run_id FROM runs)")             # written while its run went
        con.execute("DELETE FROM quota WHERE member IN (?,?) AND day < ?", (*who, runs.utc_day()))


STORES = (_picks, _slips, _assistant)


def delete(sub, until: int) -> bool:
    """Everything of this member from before `until`. Safe to run again. -> True when every store is done."""
    stamp = datetime.fromtimestamp(until, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    ok = True
    for store in STORES:
        try:
            store(sub, stamp)
        except Exception as e:                          # noqa: BLE001 - the others now, this one with the next call
            sys.stderr.write(f"  member delete: {store.__name__[1:]}: {type(e).__name__}\n")        # never who
            ok = False
    return ok


# ------------------------------------------------------------------------------------------------------- the route
def route(req):
    if req.delete is None or req.delete != req.json():
        return 403, {"error": "not_allowed"}
    body = req.delete
    if body == {"ask": True}:
        _load()                                         # a record that cannot be read is no yes (the answer is an error then)
        return 200, {"ready": True}
    at, until, now = (body.get("at"), body.get("until"), time.time()) if isinstance(body, dict) else (None, None, 0)
    if not all(type(x) is int for x in (at, until)) or not at <= until <= now + authtoken.LEEWAY_S:
        return 400, {"error": "bad_request"}
    if not req.member:
        return 401, {"error": "member_identity_required"}
    _remember(req.member, at)
    key = (req.member, body.get("late") is True, at)
    with _LOCK:
        for k in [k for k, r in _RUNS.items() if k[0] == req.member and k != key and not r["t"].is_alive()]:
            del _RUNS[k]                                # finished, and nobody came for the answer
        run = _RUNS.get(key)                            # still at it, or finished since the last call asked
        if run is None:
            run = _RUNS[key] = {"ok": False}

            def work():
                run["ok"] = delete(req.member, until)
            run["t"] = threading.Thread(target=work, daemon=True, name="member-delete")
            run["t"].start()
    run["t"].join(WAIT_S)
    if run["t"].is_alive():
        return 200, {"done": False}
    with _LOCK:
        if _RUNS.get(key) is run:
            del _RUNS[key]
    return 200, {"done": run["ok"]}
