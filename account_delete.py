"""account_delete.py - a member deletes the account data (delacct-1224; Apple App Review Guideline 5.1.1(v)).

ON; SCOUT_DELETE_ACCOUNT=0 is the undo (read per request here). The sports service keeps member rows on its own disk and reads the same
switch: set it on both. The two services restart at different moments, so sports is asked first (ready()): while it runs an older version, is
switched off or does not answer, nothing is deleted, nobody is signed out, and the page says to try again in a minute. With 0 a deletion that
had begun rests too, and goes on when the switch is back.

  GET  /?account=delete      the screen: what goes, what stays, that a plan keeps running; then the word DELETE and the button
  POST /api/account/delete   {"word": "DELETE", "member": <the member key the screen was made for>}
  GET  /?account=deleted     the last page; it also empties this browser's own storage

Who is deleted comes from the signed session, never from the request; "member" can only stop a deletion (another account signed in since).

How it survives a crash: the first thing written is one row in account_deleted.db, in one commit with the note that refuses every sign-in
from before now. Each store is then a step of its own that can run twice, and the row goes when all of them are done. What a request that was
already under way writes a moment later is taken by a second pass: 90 seconds later, or just before a member who signs in again is let in.
From that sign-in on the data is new and never touched. Once the first row is written the answer is never an error: what fails is tried again.

  gone  a code made from the account id + when it was deleted, KEEP_S (no sign-in lasts that long)
  jobs  the account id and which steps are done, only until the deletion is finished
"""
import base64
import hashlib
import html
import json
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import whop_auth

ROUTE = "/api/account/delete"
PAGE = "/?account=delete"
LAST = "/?account=deleted"
AGAIN = "/auth/login?fresh=1&next=" + "%2F%3Faccount%3Ddelete"
WORD = "DELETE"
BODY_MAX = 1024
PER_MIN = 6
RECENT_S = 15 * 60              # a sign-in older than this has to be made again first
KEEP_S = 200 * 86400            # longer than any sign-in lasts (whop_auth.STAY_DAYS, apple_purchase.SESSION_S: 180 days)
SECOND_WEB_S = 90               # what was still under way here has ended by then
SECOND_SPORTS_S = 20 * 60       # the longest life of a sports token is 15 minutes
SPORTS_WAIT_S = 6.0
RETRY_S = (5, 20, 60, 300, 900)
RECORD_WAIT_S = 5.0             # how long a write waits for a locked record
READ_WAIT_S = 0.5               # and a request that reads it for the first time
DONE_COOKIE = "pg_deleted"      # the last page's own note, 15 minutes: a code, no name
MEMBERSHIPS = "https://whop.com/@me/settings/memberships"          # the address the account card uses
WHOP_ACCOUNT = "https://whop.com/@me/settings/"                     # where Whop closes an account ("Danger zone")
APPLE_PLANS = "https://apps.apple.com/account/subscriptions"
_HITS = {}
_LOCK = threading.RLock()
_ST = {"path": None, "gone": {}, "jobs": {}, "tried": 0.0, "worker": None, "srv": None}
_WAKE = threading.Event()


def on():
    return whop_auth.delete_on()


def asked(q):
    """The two pages: "/" with ?account=delete or ?account=deleted."""
    return on() and q.get("account") in ("delete", "deleted")


# ---------------------------------------------------------------------------------------------------------------- the record
SCHEMA = ("CREATE TABLE IF NOT EXISTS gone(who TEXT PRIMARY KEY, at INTEGER NOT NULL) WITHOUT ROWID",
          "CREATE TABLE IF NOT EXISTS jobs(user TEXT PRIMARY KEY, at INTEGER NOT NULL, steps TEXT NOT NULL DEFAULT '', web_at REAL, "
          "again INTEGER NOT NULL DEFAULT 0, sports INTEGER NOT NULL DEFAULT 0, back INTEGER NOT NULL DEFAULT 0) WITHOUT ROWID")


def _path():
    import workspace_api
    return Path(workspace_api.data_dir()) / "account_deleted.db"


def code(user):
    return hashlib.sha256(("account-deleted|" + str(user)).encode("utf-8")).hexdigest()


@contextmanager
def _db():
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(p), timeout=RECORD_WAIT_S, isolation_level=None)
    try:
        con.execute("PRAGMA synchronous=FULL")
        con.execute("PRAGMA secure_delete=ON")          # the account id of a finished job is overwritten, not only unlinked
        for s in SCHEMA:
            con.execute(s)
        con.execute("BEGIN IMMEDIATE")
        try:
            yield con
        except BaseException:
            con.execute("ROLLBACK")
            raise
        con.execute("COMMIT")
    finally:
        con.close()


class Job:
    """One deletion that is not finished. sports: 0 nothing yet, 1 deleted there, 2 the late look is done too."""
    # back: when the member signed in again (0 = not yet). Everything from then on is new and stays. hold: no other try to let them in before.
    __slots__ = ("user", "at", "steps", "web_at", "again", "sports", "back", "tries", "next", "hold", "run")

    def __init__(self, user, at, steps="", web_at=None, again=0, sports=0, back=0):
        self.user, self.at, self.steps, self.web_at = user, at, set(filter(None, steps.split(","))), web_at
        self.again, self.sports, self.back, self.tries, self.next, self.hold = bool(again), sports, int(back), 0, 0.0, 0.0
        self.run = threading.RLock()

    def web_done(self):
        return self.web_at is not None

    def told(self):
        """Everything is deleted; only the late looks are still to come."""
        return self.web_done() and self.sports >= 1

    def finished(self):
        return self.web_done() and self.again and self.sports == 2

    def due(self):
        """When there is something to do next."""
        if not self.web_done() or self.sports == 0:
            return self.next
        ends = ([] if self.again else [self.web_at + SECOND_WEB_S]) + ([] if self.sports == 2 else [self.web_at + SECOND_SPORTS_S])
        return max(self.next, min(ends)) if ends else 0.0


def _load():
    """The notes and open jobs, read once per data folder. False: they could not be read now, asked again in a few seconds."""
    p = str(_path())
    if _ST["path"] == p:
        return True
    with _LOCK:
        if _ST["path"] == p:
            return True
        if time.time() - _ST["tried"] < 3:
            return False
        gone, jobs, old = {}, {}, int(time.time()) - KEEP_S
        try:
            if os.path.exists(p):                       # only read: a full disk must not make the server forget who is signed out
                con = sqlite3.connect(p, timeout=READ_WAIT_S, isolation_level=None)
                try:
                    have = _tables(con)
                    gone = dict(con.execute("SELECT who, at FROM gone")) if "gone" in have else {}
                    jobs = {r[0]: Job(*r) for r in con.execute("SELECT user, at, steps, web_at, again, sports, back FROM jobs")} if "jobs" in have else {}
                finally:
                    con.close()
        except (sqlite3.Error, OSError) as e:
            _ST["tried"] = time.time()
            _say("the record cannot be read: " + type(e).__name__)
            return False
        if any(at < old for at in gone.values()):
            gone = {who: at for who, at in gone.items() if at >= old}
            try:
                with _db() as con:
                    con.execute("DELETE FROM gone WHERE at < ?", (old,))
            except (sqlite3.Error, OSError) as e:       # with the next start
                _say("old notes stay for now: " + type(e).__name__)
        _ST.update(gone=gone, jobs=jobs, tried=0.0)
        _ST["path"] = p
        return True


def _save(job, **new):
    """These fields change on the disk first and only then here: what could not be written has not happened, and is done again."""
    was = {k: getattr(job, k) for k in new}
    for k, v in new.items():
        setattr(job, k, v)
    try:
        with _db() as con:
            if job.finished():
                con.execute("DELETE FROM jobs WHERE user=? AND at=?", (job.user, job.at))
            else:
                con.execute("UPDATE jobs SET steps=?, web_at=?, again=?, sports=?, back=? WHERE user=? AND at=?",
                            (",".join(sorted(job.steps)), job.web_at, int(job.again), job.sports, job.back, job.user, job.at))
    except BaseException:
        for k, v in was.items():
            setattr(job, k, v)
        raise
    if job.finished():
        with _LOCK:
            if _ST["jobs"].get(job.user) is job:
                del _ST["jobs"][job.user]


def _say(what):
    """A line for the log: never who."""
    sys.stderr.write("  account deletion: " + what + "\n")


def was_deleted(user):
    """This account's data was deleted at some time (KEEP_S): the app may not open a new one by itself (apple_purchase.exchange).
    None = the list cannot be read at the moment."""
    return code(user) in _ST["gone"] if _load() else None


def refused(user, at):
    """whop_auth and apple_purchase ask this for every cookie they open: is this sign-in from before the deletion?"""
    if not _load() or not _ST["gone"]:
        return False
    was = _ST["gone"].get(code(user))
    if was is None:
        return False
    if at <= was:
        return True
    job = _ST["jobs"].get(user)
    if job is None:
        return False
    if not job.web_done():                  # the old data is still being deleted: nobody starts anew in the middle of it
        return True
    if not job.back:
        with job.run:                       # a second pass under way ends first
            return not (job.back or (job.web_done() and _let_in(job, at)))
    return False


def _let_in(job, at):
    """The member signed in again and this is the first request that says so: whatever is in a store now is older and goes here. From then on
    the data is new and no later pass may touch it, so the note about it comes first; without it they are asked to sign in once more."""
    if time.time() < job.hold:
        return False
    try:
        if job.again or _steps(job, only_missing=False):
            _save(job, back=int(at))
            return True
    except (sqlite3.Error, OSError) as e:
        _say("the return was not saved: " + type(e).__name__)
    job.hold = time.time() + RETRY_S[0]
    return False


# ---------------------------------------------------------------------------------------------------------------- the stores of this service
def _sid(user):
    return "whop:" + user                   # server.studio_member(), which says None for somebody whose plan has ended


def _tables(con):
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


@contextmanager
def _unlocked(con, tables):
    """The append-only tables refuse a DELETE. Their triggers are away inside this one transaction and stand again when it ends."""
    held = [(r[0], r[1]) for r in con.execute("SELECT name, sql FROM sqlite_master WHERE type='trigger' AND tbl_name IN (%s)" % ",".join("?" * len(tables)), tables)
            if re.search(r"\bBEFORE\s+DELETE\b", r[1], re.I)]
    for name, _ in held:
        con.execute(f'DROP TRIGGER "{name}"')
    yield
    for _, sql in held:
        con.execute(sql)


def _workspace(user):
    """workspace.db: tracked picks, their results, slips, saved settings, saved game lines; a reported line stays without its member and note."""
    import workspace_api as wa
    if not (Path(wa.data_dir()) / "workspace.db").exists():
        return
    member, store = wa.member_key(_sid(user)), wa.store()

    def op(con):
        have = _tables(con)
        with _unlocked(con, ("receipts", "settlements", "slips")):
            con.execute("DELETE FROM settlements WHERE receipt_id IN (SELECT receipt_id FROM receipts WHERE member=?)", (member,))
            con.execute("DELETE FROM receipts WHERE member=?", (member,))
            con.execute("DELETE FROM slips WHERE member=?", (member,))
        for t in ("member_state", "member_rev", "research_tickets"):
            if t in have:
                con.execute(f"DELETE FROM {t} WHERE member=?", (member,))
        if "data_issues" in have:
            con.execute("UPDATE data_issues SET member='', note=NULL WHERE member=?", (member,))
        store._op_revs[("rev", member)] = store._op_revs[("state", member)] = None        # what the store remembers of them
    store.submit(op, wait=15.0)
    mine = lambda k: isinstance(k, tuple) and member in k
    wa._PRIVATE.drop(mine)
    if sys.modules.get("distinct_api") and sys.modules["distinct_api"]._CACHE is not None:
        sys.modules["distinct_api"]._CACHE.drop(mine)
    if sys.modules.get("review_ask"):
        ra = sys.modules["review_ask"]
        with ra._CACHE_LOCK:
            ra._CACHE.pop(member, None)


def _late_results():
    """The settler can write a result for a pick that was deleted between its read and its write: a result without a pick."""
    import workspace_api as wa
    if not (Path(wa.data_dir()) / "workspace.db").exists():
        return
    lost = "receipt_id NOT IN (SELECT receipt_id FROM receipts)"
    store = wa.store()
    with store.reader(wait=5.0) as con:
        if con.execute(f"SELECT 1 FROM settlements WHERE {lost} LIMIT 1").fetchone() is None:
            return

    def op(con):
        with _unlocked(con, ("settlements",)):
            con.execute(f"DELETE FROM settlements WHERE {lost}")
    store.submit(op, wait=15.0)


def _community(user):
    """community.db: shared slips (with everybody's likes and reports on them), own likes, reports and hidden members, the member number. A
    limit the owner set stays (stopped), and so do the marker of a slip that was taken away, until its games are over, the last day's share
    times (the daily limit; the next share of anybody takes the old ones) and other members' choice to hide this one: the same account comes
    back under the same key."""
    import community_slips as cs
    import workspace_api as wa
    member = wa.member_key(_sid(user))
    import reviewer_account
    if reviewer_account.is_user(user):
        cs.forget_demo(member)
        return
    st = cs._state()
    if not st.path.exists():
        return
    now = time.time()
    with cs._writer(st) as con:
        slips = con.execute("SELECT id, same, state, last_lock FROM slips WHERE member=?", (member,)).fetchall()
        con.execute("DELETE FROM kept_away WHERE last_lock <= ?", (now,))
        con.execute("INSERT OR REPLACE INTO taken(member, slip, at) SELECT member, '', MAX(at) FROM taken WHERE member=? GROUP BY member", (member,))
        con.execute("DELETE FROM taken WHERE member=? AND slip <> ''", (member,))
        for r in slips:
            if r["state"] and r["last_lock"] > now:
                con.execute("INSERT OR REPLACE INTO kept_away(member, same, state, last_lock) VALUES(?,?,?,?)", (member, r["same"], r["state"], r["last_lock"]))
            for sql in ("DELETE FROM likes WHERE slip=?", "DELETE FROM reports WHERE slip=?", "DELETE FROM taken WHERE slip=?", "DELETE FROM slips WHERE id=?"):
                con.execute(sql, (r["id"],))
        for sql in ("DELETE FROM likes WHERE member=?", "DELETE FROM reports WHERE member=?", "DELETE FROM hidden WHERE member=?",
                    "DELETE FROM people WHERE member=?1 AND NOT EXISTS (SELECT 1 FROM stopped WHERE member=?1)"):
            con.execute(sql, (member,))
        con.execute("DELETE FROM shares WHERE member=? AND at <= ?", (member, now - 86400))
    for r in slips:
        st.legs.pop(r["id"], None)
        st.frags.pop(r["id"], None)
        cs._leave(st, r["id"])
    cs._changed(st, member)


def _reviews(user):
    """reviews.db and review_photos/: the review, every photo (also one that was never attached) and the member's reports of others."""
    import reviews
    con = reviews._connect()
    if con is None:
        return
    try:
        photos = [r[0] for r in con.execute("SELECT id FROM photos WHERE user_id=?", (user,))]
        keys = con.execute("SELECT review_id, report_id FROM review_keys").fetchall()
    finally:
        con.close()
    for pid in photos:                      # the files first: a stop after the rows were gone would leave pictures nobody owns
        reviews._unlink_photo(pid)
        if any(f.exists() for f in reviews._photo_files(pid)):         # it says nothing when it could not: the row still knows whose it is
            raise OSError("a photo is still there")
    reviews.delete_own(user)
    for pid in photos:
        reviews.delete_own_photo(user, pid)
    with reviews._WRITE:
        con = reviews._connect()
        try:
            with con:
                con.executemany("DELETE FROM review_reports WHERE review_id=? AND reporter=?", [(r["review_id"], reviews._member_tag(r["report_id"], user)) for r in keys])
                con.executemany("DELETE FROM photo_checks WHERE photo=?", [(p,) for p in photos])
                con.execute("DELETE FROM photo_checks WHERE author=?", (reviews._member_tag("photo", user),))      # and of photos that were removed before
        finally:
            con.close()
        reviews._bump()


def _alerts(user):
    """workspace_alerts.db: the notifications and what was sent."""
    import workspace_alerts
    import workspace_api as wa
    root = wa.data_dir()
    if (Path(root) / "workspace_alerts.db").exists():
        workspace_alerts.subscription(root, wa.member_key(_sid(user)), False)
        import notify
        with workspace_alerts.connect(root) as db:                   # the choices, what was told and what still waits; makes no table of its own
            notify.forget(db, wa.member_key(_sid(user)), everything=True)
        try:
            import notify_devices
        except ImportError:                                          # no device channel in this build
            return
        notify_devices.remove(root, member=wa.member_key(_sid(user)))


def _genie(user):
    """genie.db: how many questions a day. Today's number stays, so that a deletion is no way round the daily limit; it goes with the old days.
    The answer to "may Google read what you ask" goes as well, and the old counts of those calls."""
    import genie_ai
    import workspace_api as wa
    import workspace_genie as wg
    if not (Path(wa.data_dir()) / "genie.db").exists():
        return
    with wg._DB_LOCK:
        wg._con(wa.data_dir()).execute("DELETE FROM quota WHERE member=? AND day<>?", (wa.member_key(_sid(user)), wg.utc_day()))
    genie_ai.forget(wa.data_dir(), wa.member_key(_sid(user)))       # takes the same lock itself


def _studio(user):
    """slip_studio.db: the slips built for this member, and a share link the owner put on one of them (ud_tails.json)."""
    import slip_builder as sb
    import ud_tails
    if not Path(sb.DB_PATH).exists():
        return
    mine = "(SELECT batch_id FROM batches WHERE owner=?)"
    owner = sb._owner(_sid(user))
    with sb._db() as con:
        slips = {r[0] for r in con.execute(f"SELECT slip_id FROM slips WHERE batch_id IN {mine}", (owner,))}
    if slips:
        with ud_tails._LOCK:
            links = ud_tails._read()
            if slips & set(links):
                ud_tails._write({k: v for k, v in links.items() if k not in slips})
    with sb._db(write=True) as con:
        with _unlocked(con, ("slips", "builds", "events", "batches")):
            for t in ("events", "slips", "builds"):
                con.execute(f"DELETE FROM {t} WHERE batch_id IN {mine}", (owner,))
            con.execute("DELETE FROM batches WHERE owner=?", (owner,))


STEPS = {"workspace": _workspace, "community": _community, "reviews": _reviews, "alerts": _alerts, "genie": _genie, "studio": _studio}


# ---------------------------------------------------------------------------------------------------------------- the sports service
class _Hook:
    """What server.Handler._sports_route reads of a request (as workspace_sports._Hook), for the member whose data goes. It mints a
    short-lived token for this order alone: the sports service knows members by the code in it, and does nothing the token does not name."""
    headers = {}

    def __init__(self, user):
        self.user, self.out = user, None

    def member(self):
        return {"user": self.user}

    def allowed(self):
        return True

    def authed(self, token):
        return False

    def send(self, code_, body=b"", ctype="application/json", headers=None):
        self.out = (code_, body)


def _post(url, token, body):
    req = urllib.request.Request(url + ROUTE_SPORTS, data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=SPORTS_WAIT_S) as r:
        return json.loads(r.read(65536))


ROUTE_SPORTS = "/api/sports/account/delete"


def _reach(srv, user, body):
    """-> (what, the answer). "ok": it answered. "no": another answer or none. "none": this server knows of no sports service at all.
    "unset": a setting is missing here, or sports is switched off here for a while."""
    import workspace_sports
    env = lambda k: (os.environ.get(k) or "").strip()                                                     # noqa: E731
    bases = [b for b in (workspace_sports.internal_base(), env("SPORTS_API_BASE").rstrip("/") or env("SPORTS_UPSTREAM").rstrip("/")) if b]
    bases = [b if "://" in b else "http://" + b for b in bases]          # the proxy's upstream is host:port
    if not bases:
        if env("SPORTS_API_MODE").lower() == "inprocess" or not any(env(k).lower() in ("1", "true", "yes", "on", "owner") for k in ("SPORTS_API", "SPORTS_UI")):
            return "none", {}               # no sports here, or inside this process (a developer's machine only)
        _say("sports is on, but its address is not set")
        return "unset", {}
    hk = _Hook(user)
    srv.Handler._sports_route(hk, urlparse("/api/sports/token"), {}, delete=body)
    if not hk.out or hk.out[0] != 200:
        _say("no sports token")
        return "unset", {}
    token = json.loads(hk.out[1])["token"]
    for i, base in enumerate(bases):
        try:
            doc = _post(base, token, body)
            return "ok", doc if isinstance(doc, dict) else {}
        except urllib.error.HTTPError as e:
            _say(f"the sports service answered {e.code}" + (" (an older version, or SCOUT_DELETE_ACCOUNT=0 there)" if e.code == 404 else ""))
            return "no", {}
        except (urllib.error.URLError, OSError, ValueError) as e:
            if i + 1 == len(bases) or isinstance(e, TimeoutError):
                _say("the sports service did not answer: " + type(e).__name__)
                return "no", {}


def _sports(srv, job, late):
    """True: deleted there, or there is no sports service. Everything else is tried again, a missing setting too: the member's picks can lie
    on that service's disk while it is switched off here."""
    what, doc = _reach(srv, job.user, {"at": job.at, "until": max(job.at, job.back or int(time.time())), "late": late})
    return what == "none" or doc.get("done") is True


def ready(srv, user):
    """Asked before the first thing is written: can the sports service do its part now? At a release one of the two services is the older one
    for a while, and there a deletion would stay half done until the other has followed. A missing setting here is no reason to refuse: that
    can last for days, and the deletion waits for it by itself."""
    try:
        what, doc = _reach(srv, user, {"ask": True})
    except Exception as e:                              # noqa: BLE001
        _say("sports: " + type(e).__name__)
        return False
    return what in ("none", "unset") or doc.get("ready") is True


# ---------------------------------------------------------------------------------------------------------------- the work
def _steps(job, only_missing=True):
    ok = True
    for name, fn in STEPS.items():
        if only_missing and name in job.steps:
            continue
        try:
            fn(job.user)
        except Exception as e:                          # noqa: BLE001 - this store later, the others now
            _say(f"{name}: {type(e).__name__}")
            ok = False
            continue
        if only_missing:
            _save(job, steps=job.steps | {name})
    return ok


def _pass(job, srv):
    """-> True when nothing of what is due now is left. Raises when the record cannot be written."""
    now, ok = time.time(), True
    if not job.web_done():
        ok = _steps(job)
        if ok:
            _save(job, web_at=time.time())
    elif not job.again and now >= job.web_at + SECOND_WEB_S:
        try:
            _late_results()
        except Exception as e:                          # noqa: BLE001
            _say("late results: " + type(e).__name__)
            ok = False
        ok = (job.back or _steps(job, only_missing=False)) and ok
        if ok:
            _save(job, again=True)
    try:
        if job.sports == 0:
            sent = _sports(srv, job, False)
        elif job.sports == 1 and job.web_done() and now >= job.web_at + SECOND_SPORTS_S:
            sent = _sports(srv, job, True)
        else:
            sent = None
    except Exception as e:                              # noqa: BLE001
        _say("sports: " + type(e).__name__)
        sent = False
    if sent:
        _save(job, sports=job.sports + 1)
    return ok and sent is not False


def _work(job, srv):
    """Whatever this deletion needs now. Safe to call twice and from two threads. What fails, the record itself too, is due again later."""
    with job.run:
        if job.finished():
            return
        try:
            ok = _pass(job, srv)
        except Exception as e:                          # noqa: BLE001 - e.g. the disk is full
            _say("the record: " + type(e).__name__)
            ok = False
        if ok:
            job.next, job.tries = 0.0, 0
        else:
            job.next = time.time() + RETRY_S[min(job.tries, len(RETRY_S) - 1)]
            job.tries += 1


def _loop():
    wait = 1.0
    while True:
        if not _load():                                 # locked at the start: open deletions wait for it, not for the next restart
            _WAKE.wait(wait)
            _WAKE.clear()
            wait = min(wait * 2, 60.0)
            continue
        with _LOCK:
            jobs = list(_ST["jobs"].values())
            if not jobs:
                _ST["worker"] = None
                return
        now = time.time()
        for job in jobs:
            if job.due() <= now:
                _work(job, _ST["srv"])
        with _LOCK:
            waits = [j.due() for j in _ST["jobs"].values()]
        _WAKE.wait(max(0.5, min([w - time.time() for w in waits] + [60.0])))
        _WAKE.clear()


def begin(srv):
    """At the server's start, and with every deletion: open jobs are finished by one thread. Nothing runs while there is none."""
    _ST["srv"] = srv
    if not on():
        return
    read = _load()
    with _LOCK:
        if (read and not _ST["jobs"]) or (_ST["worker"] and _ST["worker"].is_alive()):
            _WAKE.set()
            return
        _ST["worker"] = threading.Thread(target=_loop, daemon=True, name="account-delete")
        _ST["worker"].start()


def delete(user, srv):
    """Delete this member's account data now. -> the job; job.told() says whether all of it is gone already. An error from here means that
    nothing was deleted and nobody was signed out: only the first write of the record can give one."""
    if not _load():
        raise OSError("the record cannot be read")
    at = int(time.time())
    with _db() as con:                                  # first of all: signed out everywhere, and what is to be done
        con.execute("INSERT OR REPLACE INTO gone(who, at) VALUES(?,?)", (code(user), at))
        con.execute("INSERT OR REPLACE INTO jobs(user, at) VALUES(?,?)", (user, at))
    job = Job(user, at)
    with _LOCK:
        _ST["jobs"][user] = job
        _ST["gone"][code(user)] = at
    try:
        _work(job, srv)
    finally:
        try:
            begin(srv)
        except RuntimeError as e:                       # no thread to be had: the next deletion or the next start begins one
            _say("no worker: " + type(e).__name__)
    return job


def reset():
    """Tests: forget what is in memory, as a restart does."""
    with _LOCK:
        _ST.update(path=None, gone={}, jobs={}, tried=0.0)
    _HITS.clear()
    _WAKE.set()


# ---------------------------------------------------------------------------------------------------------------- the route
def _member(user):
    import workspace_api
    return workspace_api.member_key(_sid(user))


def _just_signed_in(h):
    at = whop_auth.signed_in_at(h.cookie(whop_auth.COOKIE))
    return -60 <= time.time() - at <= RECENT_S


def _recent(h):
    sess = h.member() or {}
    if sess.get("billing_provider") == "apple" and sess.get("ok") is False:
        return True                                     # ended or not paid: Apple gives no new sign-in without a new subscription
    return _just_signed_in(h)


def _named(h):
    """Who this browser's sign-in names, also one that has ended. None: there is none."""
    s = whop_auth._content(h.cookie(whop_auth.COOKIE))
    if not isinstance(s, dict):
        return None
    import apple_purchase
    return s.get("u") or (apple_purchase._user(s) if s.get("apple") and s.get("env") else None)


def _open_job(h, note):
    """The deletion this browser began, while it is open (20 minutes at least): by the note of its answer, or by the sign-in it ended, when
    that answer never arrived."""
    user = _named(h)
    return next((j for j in list(_ST["jobs"].values()) if code(j.user) == note.get("gone") or j.user == user), None)


def drop_note(h):
    """The Set-Cookie that takes the last page's note away, for a browser that has one: with a sign-in, a sign-out and for whoever is signed in."""
    return [f"{DONE_COOKIE}=; Max-Age=0; Path=/"] if h.cookie(DONE_COOKIE) else []


def _cookies(h, user):
    import reviews
    names = [whop_auth.PKCE_COOKIE, reviews.NEXT_COOKIE, whop_auth.APPLE_NOTE, "pg_from", "scout_design", "scout_v3", "_wuid"]
    demo = user.startswith("demo_")
    note = whop_auth._sign({"gone": code(user), "t": int(time.time()), **({"demo": True} if demo else {})})
    if demo:
        import reviewer_account
        return [reviewer_account.forget_install(),
                f"{DONE_COOKIE}={note}; Max-Age=900; Path=/; HttpOnly; Secure; SameSite=Lax"]
    secure = "Secure; " if (h.headers.get("X-Forwarded-Proto") or "").lower() == "https" else ""       # a copy without https: WebKit keeps no Secure cookie there
    return [f"{n}=; Max-Age=0; Path=/; Secure; SameSite=Lax" for n in names] + [f"{DONE_COOKIE}={note}; Max-Age=900; Path=/; HttpOnly; {secure}SameSite=Lax"]


@contextmanager
def _with_cookies(h, cookies):
    """send() takes one Set-Cookie. These go out with the same answer."""
    end = h.end_headers

    def ended():
        for c in cookies:
            h.send_header("Set-Cookie", c)
        end()
    h.end_headers = ended
    try:
        yield
    finally:
        del h.end_headers


def handle_post(h, srv, n):
    """Asked only while the switch is on. Everything that can be refused without the body is refused unread."""
    import reviews
    import smoke_ns
    no = reviews._refuse
    if smoke_ns.active() or h.load_test():
        return no(h, 403, {"error": "not for test members"})
    user = (h.member() or {}).get("user") if whop_auth.enabled() else None
    if not user:
        return no(h, 401, {"error": "members_only"})
    if not reviews.same_origin(h) or (h.headers.get("Sec-Fetch-Site") or "same-origin").lower() != "same-origin":
        return no(h, 403, {"error": "cross-origin request refused"})
    if h.headers.get("Transfer-Encoding") or n > BODY_MAX:
        return no(h, 413, {"error": "request too large"})
    if not srv.studio_rate_ok(user, None, bucket=_HITS, limit=PER_MIN):
        return no(h, 429, {"error": "too many tries"})
    d, sent = reviews._read_json(h, n)
    if d is None:
        return sent
    if not isinstance(d, dict) or set(d) != {"word", "member"} or d["word"] != WORD:
        return h.send(400, {"error": "word"})
    if d["member"] != _member(user):
        return h.send(409, {"error": "account_changed"})
    if not _recent(h):
        return h.send(409, {"error": "sign_in_again"})
    if not ready(srv, user):                            # nothing was written: the member stays signed in and all the data stands
        return h.send(503, {"error": "in_a_minute"})
    # The sports readiness call can wait. The session returned by h.member() is
    # cached for the request, so confirm the sign-in still belongs to this user.
    token = h.cookie(whop_auth.COOKIE)
    if whop_auth.cookie_user(token) != user:
        return h.send(409, {"error": "account_changed"})
    if not _just_signed_in(h):
        if (h.member() or {}).get("billing_provider") != "apple":
            return h.send(409, {"error": "sign_in_again"})
        # An old login is allowed only when Apple still confirms an ended or
        # unpaid plan. Perform this check after the last external preflight.
        import apple_purchase
        now = apple_purchase.state_now(token)
        if now not in ("ended", "due"):
            return h.send(409, {"error": "sign_in_again"}) if now == "yes" else h.send(503, {"error": "in_a_minute"})
    try:
        job = delete(user, srv)
    except (sqlite3.Error, OSError) as e:               # nothing was deleted and nobody was signed out: the page says so for this word only
        _say("not started: " + type(e).__name__)
        return h.send(503, {"error": "nothing_deleted"})
    whop_auth.end_session(h.cookie(whop_auth.COOKIE))
    h._sess, h._renew = None, ("", 0)                   # this answer takes the sign-in away
    with _with_cookies(h, _cookies(h, user)):
        return h.send(200, {"ok": True, "done": job.told(), "next": LAST})


# ---------------------------------------------------------------------------------------------------------------- the pages
_PAGE = {}


def _page(state, **fill):
    f = Path(__file__).with_name("web") / "account" / "delete.html"
    mt = f.stat().st_mtime_ns
    held = _PAGE.get("page")
    if not held or held[0] != mt:
        held = _PAGE["page"] = (mt, f.read_text(encoding="utf-8").replace("\r\n", "\n"))
    # one file, a block per state: <!--[a b]--> ... <!--[/]-->
    now = set(state.split())
    if now & {"done", "finishing"} and "demo" not in now:
        now.add("plan-reminder")
    out = re.sub(r"<!--\[([a-z -]+)\]-->(.*?)<!--\[/\]-->\n?", lambda m: m.group(2) if now & set(m.group(1).split()) else "", held[1], flags=re.S)
    for k, v in {"MEMBERSHIPS": MEMBERSHIPS, "WHOP_ACCOUNT": WHOP_ACCOUNT, "APPLE_PLANS": APPLE_PLANS, "AGAIN": AGAIN, "PAGE": PAGE, "LAST": LAST, "ROUTE": ROUTE, "WORD": WORD,
                 "RECENT": str(RECENT_S // 60), "KEEP": str(KEEP_S // 86400), "NAME": "", "MEMBER": "", **fill}.items():
        out = out.replace("{{" + k + "}}", html.escape(v, quote=True))
    hashes = " ".join("'sha256-" + base64.b64encode(hashlib.sha256(s.encode("utf-8")).digest()).decode() + "'" for s in re.findall(r"<script>(.*?)</script>", out, re.S))
    policy = (f"default-src 'none'; script-src {hashes}; style-src 'unsafe-inline'; font-src 'self'; img-src 'self' data:; connect-src 'self'; "
              "base-uri 'none'; form-action 'none'; frame-ancestors 'self'")
    return out.encode("utf-8"), policy


def _show(h, state, **fill):
    body, policy = _page(state, **fill)
    return h.send(200, body, "text/html; charset=utf-8",
                  {"Cache-Control": "private, no-store", "Content-Security-Policy": policy, "X-Robots-Tag": "noindex, nofollow"})


def handle_get(h, srv, q):
    """-> True when the page was sent. A test member, and a server without a sign-in, get the page of before."""
    import smoke_ns
    if not whop_auth.enabled() or smoke_ns.active() or h.load_test():
        return False
    home = whop_auth.member_origin(h.headers.get("Host"))
    if home:                                            # the sign-in lives on the member address only
        h.redirect(home + (PAGE if q["account"] == "delete" else LAST))
        return True
    note = whop_auth._unsign(h.cookie(DONE_COOKIE)) or {}
    if not note.get("gone") or not 0 <= time.time() - note.get("t", 0) <= 900:
        note = {}
    last, sess, named = q["account"] == "deleted", h.member() or {}, _named(h)
    if sess.get("user") or (named and code(named) != note.get("gone")):
        note = {}                                       # somebody is signed in, or the last sign-in here was another member's: not their deletion
    read, job = _load(), _open_job(h, note)
    ended = job and not job.back and not sess.get("user")       # and not back yet: they may never have seen the last page, on either address
    if last and not note and not ended:
        h.redirect("/", drop_note(h))
        return True
    if last or ended or (note and not read):            # a record that cannot be read now does not say that all is done
        state = "done" if read and (job is None or job.told()) else "finishing"
        demo = note.get("demo") is True or bool(job and job.user.startswith("demo_"))
        _show(h, state + (" demo" if demo else ""))
        return True
    if not sess.get("user"):
        _show(h, "out")
        return True
    apple = sess.get("billing_provider") == "apple"
    state = "form" if _recent(h) else "again"
    if sess.get("reviewer") and sess.get("billing_provider") == "demo":
        _show(h, state + "-demo", NAME=sess["name"], MEMBER=_member(sess["user"]))
        return True
    who = "Subscribed through Apple" if apple else "Signed in with Whop" + (" · " + sess["name"] if sess.get("name") else "")
    way = " way-plan" if sess.get("ok") else " way-none"
    _show(h, state + ("-apple" if apple else "-whop") + (way if state == "again" and not apple else ""), NAME=who, MEMBER=_member(sess["user"]))
    return True
