"""notify.py - notifications a member can switch on (owner 2026-12-27: "People should be able to turn notifications on and get notified on
board drops etc notified on starred players notified on if a prop hit etc").

One main switch and five kinds:
  drops    a batch of new lines went up (bell_feed.record_drop) in a sport the member picked, on an app the member shows
  starred  a starred player got a first standard line, or it moved
  results  a tracked pick settled, a tracked slip is finished
  saved    a saved filter found a new line (workspace_alerts._scan: the same matching and the same words as before)
  potd     the Pick of the Day is out

SCOUT_NOTIFY=1 (scout_flags, on in the running server). "0" in Render = workspace_alerts and the pages exactly as before: a member's saved-filter
subscription is its own row in `subscriptions` and stands there only while the member has the kind `saved` on, so the old job never writes
to somebody who switched on something else.

How a message is made. workspace_alerts' background thread does every step, never a member's request (but for "Send a test"):
  before()  app openings renew the 30 days, new results are read once for everybody (Settled, below)
  look()    the one board read of this minute: starred players' lines against the last look, saved filters
  flush()   plan() decides one message a member, the ledger is written, then it is sent; one after another, for FLUSH_S seconds at most, the
            rest in the next minute
plan() and the words are pure: no database, no clock, no network.

Rules kept here
  - at most one message per member per workspace_alerts.cooldown_s() (900 s) and workspace_alerts.daily_cap() (12) in 24 h, all kinds and the old
    job together (the table `deliveries`); drops use DROPS_A_DAY of them at most, so the results still have room.
  - the ledger row (member, kind, reference) stands before the send, so nothing is ever told twice; a send whose end we do not know is not
    repeated. Only a 429 is a certain "not sent": it is taken back and tried again after Retry-After.
  - results wait: quiet hours, the daily limit and the cooldown only delay them, and they go out as one message. Everything else has a short
    life (DROP_LIFE_S, STAR_LIFE_S, POTD_LIFE_S) and is dropped when it could not go out in it, or when it happened in the member's night.
  - a corrected result: only the FIRST settlement of a pick makes a message. A correction before it went out changes what it says (its newest
    result is read at the moment of sending; one that was reopened waits on). A correction afterwards sends nothing: My picks shows it.
  - the first look after switching on, after a restart or after a feed came back is a baseline: nothing is told from it.
  - every number comes from the data. A final number nobody has is left out.
Ways out: a device of the member (notify_devices.py: web push, iPhone) when there is one, else the member's Whop account.

A plan bought in the iPhone app with Apple (SCOUT_NOTIFY_APPLE=1, off until the owner sets it). Whop knows nothing of it, and what Apple said stands
only in the member's own sign-in, which this job does not have. So while notifications are on, the table notify_apple keeps the subscription's
number, its store and Apple's last answer, and apple_purchase.standing() says before every message whether the plan runs. Its rules are there. Here:
  - "ended" or "unknown" = nothing is sent and nothing is written off: results wait (WAIT_DAYS), and go out when the plan runs again
  - the row goes when the member switches notifications off or deletes the account, and APPLE_FORGET_S after the plan was over
  - the number is in no log, no answer to the page and no exception text
Without the switch there is no such table, and these members are not offered notifications.
"""
import json
import os
import re
import sqlite3
import threading
import time
from collections import deque
from contextlib import contextmanager
from datetime import datetime
from functools import lru_cache

FLAG = "SCOUT_NOTIFY"
KINDS = ("drops", "starred", "results", "saved", "potd")
FIRST = ("drops", "starred", "results")         # on when a member switches notifications on for the first time
NIGHT = (22, 8)                                 # quiet from 10 PM to 8 AM on the member's own clock
OPEN_DAYS = 30                                  # nothing is sent to somebody who has not opened the app for this long
APPLE_FORGET_S = OPEN_DAYS * 86400              # a plan of Apple's that is over for this long is forgotten: by then OPEN_DAYS stops every message anyway
FLUSH_S = 45.0
GAP_S = 0.12                                    # between two sends: Whop documents no limit, so no burst either
DROP_REST_S = 130                               # a drop still grows while the app puts lines up: told once a bell pass added nothing ...
DROP_WAIT_S = 480                               # ... or this long after its first line
DROP_LIFE_S = 1500
DROP_GAP_S = 7200                               # the same sport on the same app again after two hours at the earliest
DROPS_A_DAY = 6
STAR_GAP_S = 1800                               # one player again after half an hour at the earliest; the message then has the whole move
STAR_LIFE_S = 2100
STAR_STALE_S = 360                              # bell_feed.STALE_S: a feed not read for this long starts again from a baseline
GONE_KEEP_S = 6 * 3600
POTD_LIFE_S = 5400
RESULT_DAYS = 3                                 # a result recorded longer ago is no news
WAIT_DAYS = 7                                   # a reopened result that never came back
OVERLAP = 500                                   # settlements read again each time: account deletion can free the newest row numbers
READ_MOST = 4000
TOLD_DAYS = 120
WATCH_MAX = 100                                 # upgrade-hub.js keeps the newest 100 stars
NAMES = 3
TEST_GAP_S = 60
BODY_MAX = 1024
PER_MIN = 30
LIMITED_S = 60
FINAL = ("hit", "miss", "push", "void")
APP = {"prizepicks": "PrizePicks", "underdog": "Underdog", "sleeper": "Sleeper", "dabble": "Dabble", "splash": "Splash", "epick": "EPICK",
       "hotstreak": "HotStreak", "thunderpick": "Thunderpick"}
SPORT = {"cs2": "CS2", "lol": "LoL", "dota": "Dota 2", "nba": "NBA", "nfl": "NFL", "soccer": "Soccer", "tennis": "Tennis", "wnba": "WNBA", "cbb": "CBB",
         "cfb": "CFB", "mlb": "MLB", "nhl": "NHL", "valorant": "Valorant", "cod": "CoD"}
WHOLE = ("full_game", "full_match", "match", "game", "full")

TABLES = (
    "CREATE TABLE IF NOT EXISTS notify_people(member TEXT PRIMARY KEY, user TEXT NOT NULL, live INTEGER NOT NULL, kinds TEXT NOT NULL, quiet INTEGER NOT NULL, "
    "tz TEXT, sports TEXT NOT NULL, since TEXT NOT NULL, opened_at REAL NOT NULL, status TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS notify_told(member TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY(member,kind,ref)) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS notify_waiting(member TEXT NOT NULL, receipt TEXT NOT NULL, slip TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY(member,receipt)) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS notify_meta(k TEXT PRIMARY KEY, v TEXT)")
# apple_purchase.Ticket of a member. heard and word: Apple's last answer. until: paid until, or since when it is over. asked: the job's last question.
APPLE_TABLE = ("CREATE TABLE IF NOT EXISTS notify_apple(member TEXT PRIMARY KEY, number TEXT NOT NULL, store TEXT NOT NULL, heard REAL NOT NULL, word TEXT NOT NULL, "
               "until REAL NOT NULL, asked REAL NOT NULL DEFAULT 0) WITHOUT ROWID")

_LOCK = threading.Lock()
_SAVE = threading.Lock()                        # members' choices are written one after another: many at once would wait for the file by chance
_ME = {"root": None, "people": None}            # what /me says of a member, without a database read: {member: (live, tz)}
_OPENED = deque(maxlen=8192)
_SEEN = {}                                      # member -> the day (UTC) of the last opening that was written down
_PLANS = deque(maxlen=8192)                     # (member, Ticket) of openings, written by the next round
_PLAN_SEEN = {}                                 # member -> the day (UTC) an opening last put one there
_TESTS = {}
_TEST_SLOTS = threading.BoundedSemaphore(2)
STATUS = {"flushed_at": None, "sent": 0, "waiting": 0, "paused_until": 0.0, "last_error": None}


def on():
    return os.environ.get(FLAG, "").strip() == "1"


def apple_on():
    """Members who pay through Apple may have notifications too."""
    return os.environ.get("SCOUT_NOTIFY_APPLE", "").strip() == "1"


# ------------------------------------------------------------------------------------------------------------------ store

@contextmanager
def connect(root):
    """workspace_alerts.db: the same consent, cap and cooldown as the saved-filter job."""
    import workspace_alerts as wa
    with wa.connect(root) as db:
        for t in TABLES:
            db.execute(t)
        yield db


def _known(member, live, tz=None):
    with _LOCK:
        if _ME["people"] is not None:
            _ME["people"][member] = (bool(live), tz)


def forget(db, member, everything=False):
    """workspace_alerts._forget (switched off, unsubscribe link, account deletion): nothing more is sent. The ledger stays, so that switching on
    again tells nothing a second time; account deletion takes it as well (everything)."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='notify_people'").fetchone():
        db.execute("DELETE FROM notify_waiting WHERE member=?", (member,))
        if everything:
            for t in ("notify_people", "notify_told"):
                db.execute(f"DELETE FROM {t} WHERE member=?", (member,))
        else:
            db.execute("UPDATE notify_people SET live=0, user='', status='off' WHERE member=?", (member,))
    _drop_plans(db, "member=?", (member,))
    _known(member, False)


def _adopt(db, now):
    """The subscribers of before, in place: the main switch and `saved` on, every other kind off, no quiet hours, until the member says otherwise.
    The same for somebody who subscribed on the old page while SCOUT_NOTIFY was off."""
    # one read a round and a page: written only when there is somebody to take over
    if not db.execute("SELECT 1 FROM subscriptions s LEFT JOIN notify_people p ON p.member=s.member WHERE s.expires_at>? AND "
                      "(p.member IS NULL OR p.live=0 OR json_extract(p.kinds,'$.saved')=0) LIMIT 1", (now,)).fetchone():
        return
    none = json.dumps(dict.fromkeys(KINDS, False) | {"saved": True})
    db.execute("UPDATE notify_people SET kinds=json_set(kinds,'$.saved',json('true')), since=json_set(since,'$.saved',?) WHERE live=1 AND json_extract(kinds,'$.saved')=0 "
               "AND member IN (SELECT member FROM subscriptions WHERE expires_at>?)", (now, now))
    db.execute("INSERT OR IGNORE INTO notify_people SELECT member, destination, 1, ?, 0, NULL, sports, ?, expires_at - ?, 'enabled' FROM subscriptions WHERE expires_at > ?",
               (none, json.dumps(dict.fromkeys(KINDS, now)), OPEN_DAYS * 86400, now))
    db.execute("UPDATE notify_people SET live=1, kinds=?, since=?, status='enabled', user=(SELECT destination FROM subscriptions s WHERE s.member=notify_people.member), "
               "opened_at=? WHERE live=0 AND member IN (SELECT member FROM subscriptions WHERE expires_at > ?)", (none, json.dumps(dict.fromkeys(KINDS, now)), now, now))


def _person(r):
    return {"member": r["member"], "user": r["user"], "on": bool(r["live"]), "kinds": json.loads(r["kinds"]), "quiet": bool(r["quiet"]), "tz": r["tz"],
            "sports": json.loads(r["sports"]), "since": json.loads(r["since"]), "opened_at": r["opened_at"], "status": r["status"]}


def people(db, now, open_only=True):
    sql = "SELECT * FROM notify_people WHERE live=1" + (" AND opened_at > ?" if open_only else "")
    out = {}
    for r in db.execute(sql, (now - OPEN_DAYS * 86400,) if open_only else ()):
        out[r["member"]] = _person(r)
    return out


def me(root, member):
    """For /me, from memory: {"on", "tz"}. The people are read once per process."""
    with _LOCK:
        if _ME["people"] is None or _ME["root"] != str(root):
            with connect(root) as db:
                _adopt(db, time.time())
                _ME.update(root=str(root), people={r[0]: (bool(r[1]), r[2]) for r in db.execute("SELECT member, live, tz FROM notify_people")})
        live, tz = _ME["people"].get(member, (False, None))
    return {"on": live, "tz": tz}


def reset():
    """Tests: forget what this process remembers."""
    with _LOCK:
        _ME.update(root=None, people=None)
    _OPENED.clear()
    _SEEN.clear()
    _PLANS.clear()
    _PLAN_SEEN.clear()
    _TESTS.clear()
    _PREFS.clear()
    _SAVED.clear()
    STARS.clear()
    STATUS.update(flushed_at=None, sent=0, waiting=0, paused_until=0.0, last_error=None)
    _AT.update(member="")


def opened(root, member, user, sports, now=None):
    """The member opened the app: the 30 days start again. Remembered here and written by the background job, once a day per member. Only somebody
    who has notifications on; nobody is ever switched on by this."""
    now = time.time() if now is None else now
    day = int(now // 86400)
    if _SEEN.get(member) == day or not user or not me(root, member)["on"]:
        return
    if len(_SEEN) > 20000:
        _SEEN.clear()
    _SEEN[member] = day
    _OPENED.append((member, str(user), sorted(sports), now))


def _renew(db, now):
    while _OPENED:
        member, user, sports, at = _OPENED.popleft()
        r = db.execute("SELECT * FROM notify_people WHERE member=? AND live=1", (member,)).fetchone()
        if r is None:
            continue
        p = _person(r)
        back = at - p["opened_at"] >= OPEN_DAYS * 86400                                                   # after the 30 days: from here on
        since = dict.fromkeys(KINDS, at) if back else p["since"]
        db.execute("UPDATE notify_people SET opened_at=?, user=?, sports=?, since=? WHERE member=?", (at, user, json.dumps(sports), json.dumps(since), member))
        if p["kinds"].get("saved") and (back or sorted(p["sports"]) != sports):                            # or another board: its lines are no new matches
            for t in ("seen", "baselines"):
                db.execute(f"DELETE FROM {t} WHERE member=?", (member,))
        db.execute("UPDATE subscriptions SET expires_at=?, sports=? WHERE member=?", (at + OPEN_DAYS * 86400, json.dumps(sports), member))


# ------------------------------------------------------------------------------------------------- a plan bought through Apple

def _have_plans(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='notify_apple'").fetchone() is not None


def _drop_plans(db, where, args=()):
    if _have_plans(db):
        db.execute("PRAGMA secure_delete=ON")           # overwritten, not only unlinked
        db.execute("DELETE FROM notify_apple WHERE " + where, args)


def ticket_of(h, user):
    """What this member's own request says of their plan, None for everybody Whop knows and while SCOUT_NOTIFY_APPLE is off."""
    if not user or not apple_on() or str(user).startswith("user_"):
        return None
    import apple_purchase
    import whop_auth
    return apple_purchase.ticket(h.cookie(whop_auth.COOKIE), user)


def remember(h, root, member, user, daily=False):
    """A request of somebody who pays through Apple and has notifications on: what it says of the plan is written with the next round."""
    if not user or not apple_on() or str(user).startswith("user_"):
        return
    try:
        day = int(time.time() // 86400)
        if not me(root, member)["on"] or daily and _PLAN_SEEN.get(member) == day:
            return
        held = ticket_of(h, user)
        if held:
            if len(_PLAN_SEEN) > 20000:
                _PLAN_SEEN.clear()
            _PLAN_SEEN[member] = day
            _PLANS.append((member, held))
    except Exception as e:                              # noqa: BLE001 - the page goes on without it, the next opening says it again
        STATUS["last_error"] = "plan: " + type(e).__name__


def _keep_plan(db, member, held):
    """Written only when it says something newer than the row does."""
    if held is None:
        return
    db.execute(APPLE_TABLE)
    heard, word, paid = held.said
    db.execute("INSERT INTO notify_apple(member, number, store, heard, word, until) VALUES(?,?,?,?,?,?) ON CONFLICT(member) DO UPDATE SET number=excluded.number, "
               "store=excluded.store, heard=excluded.heard, word=excluded.word, until=CASE excluded.word WHEN 'yes' THEN excluded.until ELSE min(until, excluded.until) END "
               "WHERE excluded.heard > heard", (member, held.number, held.store, heard, word, paid if word == "yes" else heard))


def plans(db):
    """{member: row} of everybody who pays through Apple and has notifications on. Without SCOUT_NOTIFY_APPLE: nobody."""
    return {r["member"]: r for r in db.execute("SELECT * FROM notify_apple")} if apple_on() and _have_plans(db) else {}


def _runs(db, r, ask=True):
    """The plan of this row runs (apple_purchase.standing). Never waits for Apple. ask=False: nothing is to be sent. What is known by now is written
    down (the commit is the caller's), and Apple is asked only when a notice of its own came."""
    import apple_purchase

    def claim(before):                                  # one question, however many processes there are
        if not ask and before <= time.time() - apple_purchase.RECHECK_S:
            return False
        got = db.execute("UPDATE notify_apple SET asked=? WHERE member=? AND asked<=?", (time.time(), r["member"], before)).rowcount
        db.commit()
        return got == 1
    try:
        said = (r["heard"], r["word"], r["until"] if r["word"] == "yes" else 0)
        word, newest = apple_purchase.standing(apple_purchase.Ticket(r["number"], r["store"], said, r["asked"]), claim)
        if newest[0] > r["heard"]:
            _keep_plan(db, r["member"], apple_purchase.Ticket(r["number"], r["store"], newest))
            if ask:
                db.commit()
        return word == "runs"
    except Exception as e:                              # noqa: BLE001 - nobody can say it now: no message, and what waits goes on waiting
        STATUS["last_error"] = "plan: " + type(e).__name__
        return False


def _tidy_plans(db, now):
    """Once a round: what the openings, Apple's notices and the last questions brought, and away with every row that is no longer needed. A notice is
    only in memory: asked about now and written down in the next round, a refund is not forgotten by a restart before the next message."""
    if not apple_on():
        if _have_plans(db):                             # switched off again: so is what was kept for it
            db.execute("PRAGMA secure_delete=ON")
            db.execute("DROP TABLE notify_apple")
        _PLANS.clear()
        return
    while _PLANS:
        member, held = _PLANS.popleft()
        if db.execute("SELECT 1 FROM notify_people WHERE member=? AND live=1", (member,)).fetchone():
            _keep_plan(db, member, held)
    if _have_plans(db):
        db.commit()
        for r in plans(db).values():
            _runs(db, r, ask=False)
        _drop_plans(db, "until < ? OR member NOT IN (SELECT member FROM notify_people WHERE live=1)", (now - APPLE_FORGET_S,))
        db.commit()


# ----------------------------------------------------------------------------------------------------------- the settings

def _devices():
    """Builder P's notify_devices.py, once it is there and set up."""
    try:
        import notify_devices as nd
        return nd if any((nd.configured() or {}).values()) else None
    except Exception:                                   # noqa: BLE001 - not there, or not set up: the other way is used
        return None


def whop_way(user):
    import workspace_alerts as wa
    return bool(user and str(user).startswith("user_") and wa.configured())


def possible():
    """Some way out is set up on this server: the background job has something to do."""
    import workspace_alerts as wa
    return on() and bool(wa.configured() or _devices())


def served(user):
    """Whether this member may have notifications at all. Whop says whether a Whop plan still runs. For a plan bought through Apple Apple is asked
    (_runs), but only with SCOUT_NOTIFY_APPLE=1: without it these members are not offered the switch and get no message."""
    return str(user or "").startswith("user_") or (bool(user) and apple_on())


def ways(root, member, user):
    if not served(user):
        return {"whop": False, "device": False}
    nd = _devices()
    return {"whop": whop_way(user), "device": bool(nd and nd.has(root, member))}


def _doc(root, db, member, user, now):
    import workspace_alerts as wa
    r = db.execute("SELECT * FROM notify_people WHERE member=?", (member,)).fetchone()
    p = _person(r) if r else None
    kinds = p["kinds"] if p else {k: k in FIRST for k in KINDS}
    sent = db.execute("SELECT count(*) FROM deliveries WHERE member=? AND at>?", (member, now - 86400)).fetchone()[0]
    return {"on": bool(p and p["on"]), "kinds": {k: bool(kinds.get(k)) for k in KINDS}, "quiet": p["quiet"] if p else True, "tz": p["tz"] if p else None,
            **ways(root, member, user), "status": p["status"] if p else "off", "sent_24h": sent, "daily_cap": wa.daily_cap()}


def settings(root, member, user, now=None):
    now = time.time() if now is None else now
    with connect(root) as db:
        _adopt(db, now)
        return _doc(root, db, member, user, now)


@lru_cache(maxsize=512)
def zone(name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_+\-/]{1,64}", name):
        return None
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:                                   # noqa: BLE001 - an unknown zone is no zone
        return None


def clean(d):
    """The page's change, or None: any of on, kinds {kind: yes / no}, quiet, tz. Unknown names are refused."""
    if not isinstance(d, dict) or not d or set(d) - {"on", "kinds", "quiet", "tz"}:
        return None
    if any(k in d and not isinstance(d[k], bool) for k in ("on", "quiet")):
        return None
    kinds = d.get("kinds", {})
    if not isinstance(kinds, dict) or set(kinds) - set(KINDS) or any(not isinstance(v, bool) for v in kinds.values()):
        return None
    if d.get("tz") is not None and zone(d["tz"]) is None:
        d = {k: v for k, v in d.items() if k != "tz"}   # a zone this server does not know: the choice itself still counts
    return d


def change(root, member, user, sports, d, now=None, held=None):
    """Saves the member's own choice. -> the settings. What is switched on is told from this moment on, never what was there before.
    held: ticket_of() this request, written in the same step as the choice."""
    if not _SAVE.acquire(timeout=10):
        raise sqlite3.OperationalError("busy")
    try:
        return _change(root, member, user, sports, d, now, held)
    finally:
        _SAVE.release()


def _change(root, member, user, sports, d, now, held):
    import workspace_alerts as wa
    now = time.time() if now is None else now
    sports = sorted(sports)
    if d.get("on") is False:
        with connect(root) as db:
            _adopt(db, now)
            for t in ("subscriptions", "seen", "baselines"):
                db.execute(f"DELETE FROM {t} WHERE member=?", (member,))
            forget(db, member)
            return _doc(root, db, member, user, now)
    with connect(root) as db:
        _adopt(db, now)
        r = db.execute("SELECT * FROM notify_people WHERE member=?", (member,)).fetchone()
        p = _person(r) if r else {"on": False, "kinds": {k: k in FIRST for k in KINDS}, "quiet": True, "tz": None, "since": {}, "status": "enabled"}
        was = dict(p["kinds"]) if p["on"] else {}
        p["kinds"].update(d.get("kinds") or {})
        p["on"] = p["on"] or d.get("on") is True
        p["quiet"] = d.get("quiet", p["quiet"])
        p["tz"] = d.get("tz") or p["tz"]
        for k in KINDS:
            if p["kinds"].get(k) and not was.get(k):
                p["since"][k] = now
        db.execute("INSERT OR REPLACE INTO notify_people VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (member, str(user) if p["on"] else "", int(p["on"]), json.dumps(p["kinds"]), int(p["quiet"]), p["tz"], json.dumps(sports), json.dumps(p["since"]), now,
                    "enabled" if p["on"] else "off"))
        if p["on"] and p["kinds"].get("saved"):
            if not was.get("saved"):
                db.execute("INSERT INTO subscriptions VALUES (?,?,?,?,?,0,?) ON CONFLICT(member) DO UPDATE SET destination=excluded.destination, expires_at=excluded.expires_at",
                           (member, str(user) if wa.configured() and str(user).startswith("user_") else "", json.dumps(sports), now, now + OPEN_DAYS * 86400, "enabled"))
        else:
            for t in ("subscriptions", "seen", "baselines"):
                db.execute(f"DELETE FROM {t} WHERE member=?", (member,))
        if not p["kinds"].get("results"):
            db.execute("DELETE FROM notify_waiting WHERE member=?", (member,))
        if p["on"]:
            _keep_plan(db, member, held)
        out = _doc(root, db, member, user, now)
    _known(member, p["on"], p["tz"])
    return out


# ------------------------------------------------------------------------------------------------------------- the words

def num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and abs(x) != float("inf")


def fmt(x):
    return (f"{x:.2f}".rstrip("0").rstrip(".") if "." in f"{x:.2f}" else str(x)) if num(x) else str(x or "")


def low(label):
    """"Points" -> "points" inside a sentence; "Pts+Rebs", "3-PT Made" and "(Maps 1-2)" stay as they are."""
    s, sep, rest = str(label or "").strip().partition(" (")
    return (s.lower() if re.fullmatch(r"[A-Z][a-z]+(?: [A-Za-z][a-z]+)*", s) else s) + sep + rest


def stat(label, period=None, period_label=None):
    """The stat, and the maps or the part of the game it counts when that is not all of it."""
    pl = str(period_label or "").strip()
    if not pl or str(period or "") in WHOLE or pl.lower() in ("full game", "full match", "game", "match"):
        return str(label or "").strip()
    return f"{str(label or '').strip()} ({pl})"


def count(n, one, many=None):
    return f"{n} {one if n == 1 else many or one + 's'}"


def _names(names):
    names = list(dict.fromkeys(n for n in names if n))
    if len(names) <= 2:
        return " and ".join(names)
    return f"{names[0]} and {len(names) - 1} more players"


def pick_text(x):
    side = {"over": "Over", "under": "Under"}.get(x["side"], "")
    return " ".join(s for s in (x["player"], side, fmt(x["line"]), low(x["stat"])) if s)


RESULT = {"hit": "hit", "miss": "missed", "push": "pushed", "void": "was not scored"}


def _tally(results):
    """"2 of 3 picks hit." Pushed and unscored picks stand apart and never in the "of"."""
    hit, miss, push, void = (results.count(k) for k in FINAL)
    out = f"{hit} of {count(hit + miss, 'pick')} hit." if hit + miss else ""
    for n, w in ((push, "pushed"), (void, "not scored")):
        if n:
            out += f" {n} {w}."
    return out.strip()


def results_note(picks, slips):
    """picks: [{player, side, line, stat, result, final}] settled and not told; slips: [{won, results}] finished and not told. -> (title, body) or
    None when there is nothing to say (a pick that was not scored is no news of its own)."""
    said = [x for x in picks if x["result"] in ("hit", "miss", "push")]
    if not said and not slips:
        return None
    if len(said) == 1 and not slips:
        x = said[0]
        return f"Your pick {RESULT[x['result']]}", pick_text(x) + "." + (f" Final: {fmt(x['final'])}." if num(x["final"]) else "")
    lines = [f"{pick_text(x)} {RESULT[x['result']]}" + (f" ({fmt(x['final'])})" if num(x["final"]) else "") + "." for x in said[:NAMES]]
    if len(said) > NAMES:
        lines.append(f"And {len(said) - NAMES} more.")
    if not slips:
        got = [x["result"] for x in said]
        hit, miss = got.count("hit"), got.count("miss")
        return (f"{hit} of {hit + miss} picks hit" if hit + miss > 1 else f"{count(len(said), 'pick')} settled"), " ".join(lines)
    won = sum(1 for s in slips if s["won"])
    if len(slips) == 1:
        return ("Your slip won" if won else "Your slip is finished"), " ".join([_tally(slips[0]["results"])] + lines)
    title = f"{count(won, 'slip')} won" if won == len(slips) else f"{len(slips)} slips are finished"
    return title, " ".join(([f"{won} of them won."] if 0 < won < len(slips) else []) + lines)


def stars_note(items):
    """items: [{name, app, stat, was, line}], was None = a first line. -> (title, body)"""
    by = {}
    for x in items:
        by.setdefault(x["name"], []).append(x)

    def said(xs, room):
        out = []
        for app in dict.fromkeys(x["app"] for x in xs):
            mine = [x for x in xs if x["app"] == app]
            parts = [f"{x['stat']} {fmt(x['was'])} to {fmt(x['line'])}" if x["was"] is not None else f"{x['stat']} {fmt(x['line'])}" for x in mine[:room]]
            more = len(mine) - len(parts)
            out.append(", ".join(parts) + (f" and {more} more" if more else "") + f" on {app}.")
        return " ".join(out)
    if len(by) == 1:
        name, xs = next(iter(by.items()))
        fresh = all(x["was"] is None for x in xs)
        return (f"{name}: {'new line' if len(xs) == 1 else 'new lines'}" if fresh else f"{name} moved" if all(x["was"] is not None for x in xs) else name), said(xs, NAMES)
    body = " ".join(f"{name}: {said(xs, 1)}" for name, xs in list(by.items())[:NAMES])
    if len(by) > NAMES:
        body += f" And {count(len(by) - NAMES, 'more player')}."
    verb = " moved" if all(x["was"] is not None for x in items) else ": new lines" if all(x["was"] is None for x in items) else ""
    return _names(list(by)) + verb, body


def drops_note(docs):
    """The biggest drop names the message, the others stand under it. The counts are the bell's own (bell_feed.summarize)."""
    docs = sorted(docs, key=lambda d: -d["n"])
    d = docs[0]
    title = f"{d['book_label']}: {d['n']} new {d['sport_label']} {'line' if d['n'] == 1 else 'lines'}"
    b, g = int(d.get("bplus") or 0), int(d.get("graded") or 0)
    body = (f"{b} {'is' if b == 1 else 'are'} graded B+ or better." if b else f"{g} {'has' if g == 1 else 'have'} a letter grade." if g else "Open the board to see them.")
    also = [f"{x['n']} {x['sport_label']} on {x['book_label']}" for x in docs[1:3]]
    if also:
        body += " Also new: " + ", ".join(also) + (f" and {count(len(docs) - 3, 'more board')}" if len(docs) > 3 else "") + "."
    return title, body


def potd_note(cards):
    """cards: [(sport label, potd.card)] - the pick with the letter the Pick of the Day page shows."""
    def said(c):
        return pick_text({"player": c.get("player"), "side": c.get("side"), "line": c.get("line"), "stat": c.get("stat_words") or c.get("stat_label")})
    if len(cards) == 1:
        label, c = cards[0]
        letter = c.get("grade") if re.fullmatch(r"[A-C][+-]?", str(c.get("grade") or "")) else None
        return f"Pick of the Day: {label}", said(c) + (f", graded {letter}" if letter else "") + "."
    return "Picks of the Day", " ".join(f"{label}: {said(c)}." for label, c in cards[:NAMES]) + (f" And {len(cards) - NAMES} more." if len(cards) > NAMES else "")


# ------------------------------------------------------------------------------------------------------ the planner (pure)

def quiet(p, t):
    """True in the member's night. Without a zone from the member's own phone there is no night: it is never guessed."""
    z = zone(p["tz"]) if p["quiet"] and p["tz"] else None
    if z is None:
        return False
    h = datetime.fromtimestamp(t, z).hour
    return h >= NIGHT[0] or h < NIGHT[1]


def wants(p, kind, at, now):
    """This kind is on, and the event belongs to the time since the member switched it on and not to a night."""
    return bool(p["kinds"].get(kind)) and at >= p["since"].get(kind, now) and not quiet(p, at)


def free(p, now, last, used, cooldown, cap):
    """A message may go to this member now."""
    return now - last >= cooldown and used < cap and not quiet(p, now)


def _app_ok(prefs, app):
    return app not in prefs["hide"]


def plan(p, prefs, now, told, drops_used, results=None, stars=(), saved=None, potd=(), drops=()):
    """One member's next message or None. The caller has checked free(). Most personal first: results, starred, saved, potd, drops.
      prefs   {"watch": {player: starred at}, "sports": [...], "hide": set of apps}
      told    {(kind, ref): at} of this member
      results {"picks", "slips", "receipts", "slip_ids"} still to tell
      stars   {player: [{at, key, unit, name, app, stat, was, line, path}]} of the last STAR_LIFE_S
      saved   {"title", "content", "path"} from workspace_alerts.message
      potd    [{sport, label, day, at, start, card}], drops [bell doc + "at_s", "updated_s"]
    -> {"kind", "title", "body", "path", "tag", "marks": [(kind, ref)], "receipts": [...]}"""
    if results and p["kinds"].get("results"):
        note = results_note(results["picks"], results["slips"])
        if note:
            return {"kind": "results", "title": note[0], "body": note[1], "path": "/?#/picks", "tag": "results", "receipts": results["receipts"],
                    "marks": [("pick", r) for r in results["receipts"]] + [("slip", s) for s in results["slip_ids"]]}
    items, marks = [], []
    for who, evs in (stars.items() if p["kinds"].get("starred") and stars else ()):
        since = prefs["watch"].get(who)
        if since is None or who.split("|", 1)[0] not in p["sports"]:
            continue
        last = told.get(("star", who), 0)
        if now - last < STAR_GAP_S:
            continue                                                                     # kept: the whole move goes out when the gap is over
        by = {}
        for e in evs:
            if e["at"] > max(last, since) and _app_ok(prefs, e["app_id"]) and wants(p, "starred", e["at"], now):
                by.setdefault(e["key"], []).append(e)
        mine = [dict(xs[-1], was=xs[0]["was"]) for xs in by.values() if xs[0]["was"] is None or xs[0]["was"] != xs[-1]["line"]]
        if mine:
            items += mine
            marks += [("star", who)] + [("starunit", x["unit"]) for x in mine if x["was"] is None]
    if items:
        title, body = stars_note(items)
        return {"kind": "starred", "title": title, "body": body, "path": items[0]["path"], "tag": "starred", "marks": sorted(set(marks)), "receipts": [],
                "rows": {x["row"] for x in items}}
    if saved and p["kinds"].get("saved"):
        return dict(saved, kind="saved", tag="saved", marks=[], receipts=[])
    sports = [s for s in prefs["sports"] if s in p["sports"]] or p["sports"]
    if p["kinds"].get("potd"):
        cards = [x for x in potd if x["sport"] in sports and ("potd", x["sport"] + "|" + x["day"]) not in told and x["start"] > now
                 and now - x["at"] < POTD_LIFE_S and wants(p, "potd", x["at"], now)]
        if cards:
            title, body = potd_note([(x["label"], x["card"]) for x in cards])
            return {"kind": "potd", "title": title, "body": body, "path": "/?#/tools?v3=potd", "tag": "potd", "receipts": [],
                    "marks": [("potd", x["sport"] + "|" + x["day"]) for x in cards]}
    if p["kinds"].get("drops") and drops_used < DROPS_A_DAY:
        docs = []
        for d in drops:
            unit = d["sport"] + "|" + d["book"]
            if (d["sport"] in sports and _app_ok(prefs, d["book"]) and ("drop", d["id"]) not in told and wants(p, "drops", d["at_s"], now)
                    and now - told.get(("dropunit", unit), 0) >= DROP_GAP_S
                    and now - told.get(("starunit", unit), 0) >= STAR_LIFE_S):          # these new lines were already told, by a starred player
                docs.append(d)
        if docs:
            title, body = drops_note(docs)
            return {"kind": "drops", "title": title, "body": body, "path": "/?#/board?sport=" + max(docs, key=lambda d: d["n"])["sport"], "tag": "drops", "receipts": [],
                    "marks": [("drop", d["id"]) for d in docs] + [("dropunit", d["sport"] + "|" + d["book"]) for d in docs]}
    return None


# ----------------------------------------------------------------------------------------------------- what the page saved

_PREFS = {}                                             # member -> {"rev", "watch": {player: first seen}, "sports", "hide", "alerts"}


def prefs_of(store, member, now):
    """The stars, the sports and the hidden apps of one member. Read again only when the member's saved state changed (its number is in memory)."""
    rev = store.state_rev(member)
    had = _PREFS.get(member)
    if had is not None and had["rev"] == rev:
        return had
    hub = ((store.get_state(member) or {}).get("prefs") or {}).get("researchHub") or {}
    watch = [w for w in (hub.get("watch") if isinstance(hub.get("watch"), list) else []) if isinstance(w, str) and "|" in w][-WATCH_MAX:]
    old = had["watch"] if had else {}
    sports, apps = hub.get("sports"), hub.get("apps")
    out = {"rev": rev, "watch": {w: old.get(w, now) for w in watch},
           "sports": [s for s in (sports.get("v") if isinstance(sports, dict) and isinstance(sports.get("v"), list) else []) if isinstance(s, str)],
           "hide": {a for a in (apps.get("hide") if isinstance(apps, dict) and isinstance(apps.get("hide"), list) else []) if isinstance(a, str)},
           "alerts": bool(hub.get("alerts"))}
    _PREFS[member] = out
    return out


# ------------------------------------------------------------------------------------------------------- starred players

class Stars:
    """The standard lines of the players anybody starred, from look to look. The rules of bell_feed.Watcher: a feed that was not "ok" on both
    looks, or was not read for STAR_STALE_S, starts again from a baseline; a line that left and came back is not new; a player somebody starred
    just now starts from what is there."""

    def __init__(self):
        self.clear()

    def clear(self):
        self.units, self.lines, self.events, self.known, self.offers = {}, {}, {}, {}, {}

    def look(self, rows, held, feeds, wanted, now):
        """rows: slim board rows; held: rows the self-audit holds (known, never told); feeds: {(sport, app): ok}; wanted: {sport|player}"""
        cur = {}
        for r, quiet_row in [(r, False) for r in rows] + [(r, True) for r in held]:
            try:
                who = r["sport"] + "|" + r["player"]["key"]
                if who not in wanted:
                    continue
                m, o = r["market"], r["offer"]
                if m.get("line_type") != "standard" or m.get("promo") or any(r.get(k) for k in ("side_line", "extra", "comparison_only", "inventory_only", "view_only")):
                    continue
                if not num(o["line"]):
                    continue
                key = (r["sport"], o["platform"], r["player"]["key"], str(r["event"]["id"]), m["stat"], str(m.get("period") or m.get("scope") or ""))
            except (KeyError, TypeError):
                continue
            got = cur.setdefault(key, {"lines": set(), "row": r, "held": False})
            got["lines"].add(o["line"])
            got["held"] |= quiet_row or not self._open(r, now)
        ready = {}
        for unit, ok in feeds.items():
            was = self.units.get(unit)
            ready[unit] = bool(ok and was and was[0] and now - was[1] <= STAR_STALE_S)
            self.units[unit] = (bool(ok), now)
        for who in [w for w in self.known if w not in wanted]:
            for d in (self.known, self.events):
                d.pop(who, None)
        for key, got in cur.items():
            unit, who = key[:2], key[0] + "|" + key[2]
            if not feeds.get(unit):
                continue
            line = next(iter(got["lines"])) if len(got["lines"]) == 1 else None             # a ladder of lines moves nowhere
            offer = (*unit, str(got["row"]["offer"].get("offer_id") or ""))
            old = self.lines.get(key)
            if old is None and offer[2]:                                                    # the match got its own id since: the same offer, no first line
                before_ = self.offers.get(offer)
                old = self.lines.get(before_) if before_ and before_ not in cur and before_[2] == key[2] and before_[4:] == key[4:] else None
            told = (ready[unit] and unit in self.known.get(who, ()) and not got["held"] and line is not None
                    and (old is None or (old["line"] is not None and old["line"] != line)))
            if told:
                self.events.setdefault(who, []).append(self._event(key, got["row"], old["line"] if old else None, line, now))
            self.lines[key] = {"line": line, "t": now}
            if offer[2]:
                self.offers[offer] = key
        by_sport = {}
        for unit, ok in feeds.items():
            if ok:
                by_sport.setdefault(unit[0], set()).add(unit)
        for who in wanted:
            seen = by_sport.get(who.split("|", 1)[0])
            if seen:
                self.known.setdefault(who, set()).update(seen)
        for k in [k for k, v in self.lines.items() if now - v["t"] > GONE_KEEP_S or k[0] + "|" + k[2] not in wanted]:
            del self.lines[k]
        self.offers = {o: k for o, k in self.offers.items() if k in self.lines}
        self.prune(now)

    def prune(self, now):
        for who in list(self.events):
            self.events[who] = [e for e in self.events[who] if now - e["at"] < STAR_LIFE_S]
            if not self.events[who]:
                del self.events[who]

    @staticmethod
    def _open(r, now):
        if (r.get("state") or {}).get("kind") not in ("fresh", "ok", "ready", "live") or r["event"].get("started") or r["event"].get("locked"):
            return False
        try:
            return datetime.fromisoformat(str(r["event"]["start_utc"]).replace("Z", "+00:00")).timestamp() > now
        except (KeyError, ValueError):
            return False

    @staticmethod
    def _event(key, r, was, line, now):
        import workspace_alerts as wa
        m, o = r["market"], r["offer"]
        return {"at": now, "key": key, "unit": key[0] + "|" + key[1], "app_id": key[1], "app": APP.get(key[1]) or str(key[1]).replace("_", " ").title(),
                "name": r["player"].get("name") or "", "stat": stat(m.get("stat_label") or m.get("stat"), m.get("period"), m.get("period_label")), "was": was, "line": line,
                "path": wa.prop_path(r), "row": "|".join((r["sport"], str(o["platform"]), str(o.get("offer_id") or ""))),
                "start": datetime.fromisoformat(str(r["event"]["start_utc"]).replace("Z", "+00:00")).timestamp()}

    def current(self, now):
        """The events that are still true: the line is on the board as the event left it and its game has not started."""
        out = {}
        for who, evs in self.events.items():
            keep = []
            for e in evs:
                at = self.lines.get(e["key"])
                newest = [x for x in evs if x["key"] == e["key"]][-1]
                unit = self.units.get(e["key"][:2])
                if e["start"] > now and at and at["line"] == newest["line"] and unit and unit[0] and at["t"] >= unit[1] and now - unit[1] <= STAR_STALE_S:
                    keep.append(e)
            if keep:
                out[who] = keep
        return out


STARS = Stars()
_SAVED = {}                                             # member -> {"title", "content", "path", "at"}: found by look(), sent by the next flush()


# ------------------------------------------------------------------------------------------------------- results of picks

def _epoch(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def read_results(root, store, now=None):
    """New first settlements since the last look, for everybody at once -> notify_waiting. The row number follows the order of the commits (one
    writer); the newest OVERLAP rows are read again, because account deletion can free their numbers, and the ledger refuses what was told. The
    place and the rows are written together: a read that fails loses nothing. -> how many were added"""
    now = time.time() if now is None else now
    with connect(root) as db:
        r = db.execute("SELECT v FROM notify_meta WHERE k='settled'").fetchone()
        folk = {m: p for m, p in people(db, now).items() if p["kinds"].get("results")}
    at = int(r[0]) if r else None
    with store.reader(wait=5.0) as con:
        top = con.execute("SELECT MAX(rowid) FROM settlements").fetchone()[0] or 0
        rows = [] if at is None or not folk else [tuple(x) for x in con.execute(
            "SELECT s.rowid, s.receipt_id, r.slip_id, r.member, s.recorded_at FROM settlements s CROSS JOIN receipts r ON r.receipt_id = s.receipt_id "
            "WHERE s.rowid > ? AND s.revision = 1 AND r.scratch = 0 ORDER BY s.rowid LIMIT ?", (max(0, min(at, top) - OVERLAP), OVERLAP + READ_MOST))]
    new = rows[-1][0] if len(rows) == OVERLAP + READ_MOST else top
    add = []
    for _, receipt, slip, member, when in rows:
        t = _epoch(when)
        if member in folk and t is not None and t >= folk[member]["since"].get("results", now) and now - t < RESULT_DAYS * 86400:
            add.append((member, receipt, slip, t, member, receipt))
    with connect(root) as db:
        before = db.total_changes
        db.executemany("INSERT OR IGNORE INTO notify_waiting SELECT ?,?,?,? WHERE NOT EXISTS (SELECT 1 FROM notify_told WHERE member=? AND kind='pick' AND ref=?)", add)
        added = db.total_changes - before
        if new != at:
            db.execute("INSERT OR REPLACE INTO notify_meta VALUES('settled', ?)", (str(new),))
        db.execute("DELETE FROM notify_waiting WHERE at < ?", (now - WAIT_DAYS * 86400,))
    return added


def waiting_results(store, member, waiting, told):
    """What the waiting picks of one member say now: their newest results, and the slips they finished. waiting: [(receipt, slip)]"""
    import review_ask
    ids, rows = sorted({s for _, s in waiting})[:200], []
    with store.reader(wait=5.0) as con:
        rows = [dict(r) for r in con.execute(
            "SELECT r.receipt_id, r.slip_id, r.leg_no, r.side, r.line, r.nick, r.prop, r.scope, r.payload, s.legs, s.entry_type, x.result, x.actual FROM receipts r "
            "JOIN slips s ON s.slip_id = r.slip_id LEFT JOIN settlements x ON x.receipt_id = r.receipt_id AND "
            "x.revision = (SELECT MAX(y.revision) FROM settlements y WHERE y.receipt_id = r.receipt_id) "
            f"WHERE r.slip_id IN ({','.join('?' * len(ids))}) AND r.member = ? ORDER BY r.slip_id, r.leg_no", (*ids, member))]
    want, have, by = {r for r, s in waiting if s in ids}, set(), {}
    out = {"picks": [], "slips": [], "receipts": [], "slip_ids": [], "gone": []}
    for r in rows:
        have.add(r["receipt_id"])
        by.setdefault(r["slip_id"], []).append(r)
        if r["receipt_id"] in want and r["result"] in FINAL:
            x = json.loads(r["payload"])
            out["receipts"].append(r["receipt_id"])
            out["picks"].append({"player": x.get("player") or r["nick"], "side": r["side"], "line": r["line"], "result": r["result"], "final": r["actual"],
                                 "stat": stat(x.get("stat_label") or r["prop"], r["scope"], x.get("period_label"))})
    for slip, legs in by.items():
        got = [r["result"] for r in legs]
        kind = review_ask.classify(legs[0]["legs"], got)
        if (kind and legs[0]["entry_type"] != "single" and legs[0]["legs"] > 1 and ("slip", slip) not in told and any(r["receipt_id"] in out["receipts"] for r in legs)
                and ("hit" in got or "miss" in got)):
            out["slips"].append({"won": kind == "won" and got.count("hit") >= 2, "results": got})      # one pick left: the apps take no entry of one, the stake goes back
            out["slip_ids"].append(slip)
    out["gone"] = sorted(want - have)                                                    # the pick was deleted
    return out


# ------------------------------------------------------------------------------------------------------- the background job

def before(root, store, now=None):
    """The part of a round that needs no board: openings, the subscribers of before, new results."""
    now = time.time() if now is None else now
    with connect(root) as db:
        _adopt(db, now)
        _renew(db, now)
        _tidy_plans(db, now)
        folk = {r[0]: (bool(r[1]), r[2]) for r in db.execute("SELECT member, live, tz FROM notify_people")}
    with _LOCK:
        if _ME["root"] == str(root) and _ME["people"] is not None:
            for m, v in folk.items():                                                    # somebody who subscribed on an old page
                if v[0]:
                    _ME["people"].setdefault(m, v)
    return read_results(root, store, now)


def wanted(root, store, now=None):
    """(sports to read, {sport|player: starred by somebody}) of this round: a board nobody waits for is not read."""
    now = time.time() if now is None else now
    with connect(root) as db:
        folk = people(db, now)
        sports = set()
        for r in db.execute("SELECT member, sports FROM subscriptions WHERE expires_at>?", (now,)):
            if r["member"] in folk and prefs_of(store, r["member"], now)["alerts"]:
                sports.update(json.loads(r["sports"]))
    stars = set()
    for m, p in folk.items():
        if p["kinds"].get("starred"):
            stars.update(w for w in prefs_of(store, m, now)["watch"] if w.split("|", 1)[0] in p["sports"])
    for m in [m for m in _PREFS if m not in folk]:
        del _PREFS[m]
    return sports | {w.split("|", 1)[0] for w in stars}, stars


def look(root, store, rows, seen, stars, access, now=None, after="", sports=None):
    """The part of a round that has the boards: `rows` as workspace_alerts.live_rows gives them, `seen` what it noted beside them ({"feeds", "held"}).
    Nothing is sent here, so the boards can go before the first send. -> {"scanned", "cursor"}"""
    import workspace_alerts as wa
    now = time.time() if now is None else now
    STARS.look(rows, seen.get("held") or [], seen.get("feeds") or {}, stars, now)
    events = STARS.current(now)
    out = {"scanned": 0, "cursor": ""}
    with connect(root) as db:
        folk = people(db, now)
        first = {r[0] for r in db.execute("SELECT DISTINCT member FROM notify_waiting")}    # their results go first, the match stays for the next look
        subs = db.execute("SELECT * FROM subscriptions WHERE member>? AND expires_at>? ORDER BY member LIMIT 100", (after, now)).fetchall()
        differences, near, paid = None, {}, plans(db)
        for sub in subs:
            m = sub["member"]
            out["scanned"] += 1
            out["cursor"] = m
            p = folk.get(m)
            if p is None or (sports is not None and not set(json.loads(sub["sports"])) <= sports):
                continue
            mine = prefs_of(store, m, now)
            if not mine["alerts"] or not allowed(p["user"], access, db, paid.get(m)):
                continue
            night = quiet(p, now)
            if not night and (m in first or (p["kinds"].get("starred") and _star_due(db, m, mine["watch"], events, now))):
                # one message in a round: results and a starred player go first, the match stays for a later look
                if db.execute("SELECT count(*) FROM deliveries WHERE member=? AND at>?", (m, now - 86400)).fetchone()[0] < wa.daily_cap():
                    continue
            differences = wa._different_lines(rows) if differences is None else differences
            state = store.get_state(m)
            rules = ((state.get("prefs") or {}).get("researchHub") or {}).get("alerts") or []
            notices, capped = wa._scan(db, root, sub, lambda _: state, _near(rows, rules, near), now, differences, True)
            db.commit()
            if not notices or night:                                                     # the matches of the night are marked seen: nothing piles up
                continue
            if capped:
                db.execute("UPDATE subscriptions SET status='daily_cap' WHERE member=?", (m,))
                db.commit()
                continue
            label, r = notices[0]
            title, content, path = wa.message(m, label, r, len(notices) - 1)
            plain = wa.message(m, label, r, len(notices) - 1, tail="")[1]
            _SAVED[m] = {"title": title, "content": content, "body": plain, "path": path, "at": now}
    return out


def _near(rows, rules, cache):
    """The rows a member's filters can match at all, in the board's order: workspace_alerts.match refuses every other sport, app and stat first thing.
    One pass over the board for each different (sport, app, stat), shared by everybody who asks for it."""
    out = set()
    for rule in rules[:12]:
        f = rule.get("filters") if isinstance(rule, dict) else None
        k = tuple(f.get(x, "all") for x in ("sport", "book", "stat")) if isinstance(f, dict) else (None,)
        if not all(isinstance(v, str) for v in k):
            continue
        if k not in cache:
            sport, book, st = k
            cache[k] = [i for i, r in enumerate(rows) if sport in ("all", r["sport"]) and book in ("all", r["offer"]["platform"]) and st in ("all", f"{r['sport']}|{r['market']['stat']}")]
        out.update(cache[k])
    return [rows[i] for i in sorted(out)]


def _star_due(db, member, watch, events, now):
    """A starred player's message may go out this round: something newer than the last one, and its STAR_GAP_S is over."""
    for w in watch:
        if w in events:
            r = db.execute("SELECT at FROM notify_told WHERE member=? AND kind='star' AND ref=?", (member, w)).fetchone()
            last = r[0] if r else 0
            if now - last >= STAR_GAP_S and any(e["at"] > last for e in events[w]):
                return True
    return False


def allowed(user, access, db=None, plan=None):
    """The member still has a plan: Whop is asked (whop_auth.has_access keeps its answers), or Apple about the row of plans() (_runs)."""
    if str(user).startswith("user_"):
        return bool(access(user))
    return served(user) and plan is not None and _runs(db, plan)


def _potd_today(now):
    try:
        import potd
        if not potd.enabled():
            return []
        out = []
        for s in potd.SPORTS:
            c = (potd.sport_doc(s, False) or {}).get("today")
            if not c or c.get("result") or not c.get("player"):
                continue
            frozen = next((p.get("frozen_at") for p in potd.picks(s) if p.get("day") == c.get("day")), None)
            at, start = _epoch(frozen), _epoch(c.get("start_utc"))
            if at and start and now - at < POTD_LIFE_S:
                out.append({"sport": s, "label": potd.LABEL[s], "day": c["day"], "at": at, "start": start, "card": c})
        return out
    except Exception as e:                              # noqa: BLE001 - that store is not readable: no message about it
        STATUS["last_error"] = "potd: " + type(e).__name__
        return []


def ripe(d, now):
    """A drop that stopped growing (or is old enough), and is still news."""
    return (now - d["updated_s"] >= DROP_REST_S or now - d["at_s"] >= DROP_WAIT_S) and now - d["updated_s"] < DROP_LIFE_S


def _drops_now(root, now):
    try:
        import bell_feed
        return [d for d in bell_feed.fresh_drops(now - DROP_LIFE_S - bell_feed.MERGE_S, root) if ripe(d, now)] if bell_feed.alerts_on() else []
    except sqlite3.Error as e:
        STATUS["last_error"] = "drops: " + type(e).__name__
        return []


_AT = {"member": ""}                                    # where the last flush stopped


def flush(root, store, access, now=None, budget=FLUSH_S, gap=GAP_S, whop=None, clock=time.time):
    """Everybody's next message. -> {"sent", "left"}"""
    import workspace_alerts as wa
    now = clock() if now is None else now
    out = {"sent": 0, "left": 0}
    if now < STATUS["paused_until"]:
        return out
    began, cooldown, cap = time.monotonic(), wa.cooldown_s(), wa.daily_cap()
    drops, potd, stars = _drops_now(root, now), _potd_today(now), STARS.current(now)
    for m in [m for m, s in _SAVED.items() if now - s["at"] > cooldown]:
        del _SAVED[m]
    with connect(root) as db:
        folk, paid = people(db, now), plans(db)
        waiting = {}
        for r in db.execute("SELECT member, receipt, slip FROM notify_waiting ORDER BY member, at"):
            waiting.setdefault(r[0], []).append((r[1], r[2]))
        STATUS["waiting"] = sum(map(len, waiting.values()))
        starred = {}
        if stars:
            for m, p in folk.items():
                mine = {w: stars[w] for w in prefs_of(store, m, now)["watch"] if w in stars} if p["kinds"].get("starred") else None
                if mine:
                    starred[m] = mine
        shared = bool(drops or potd)
        todo = sorted(m for m, p in folk.items() if m in waiting or m in starred or m in _SAVED
                      or (shared and ((drops and p["kinds"].get("drops")) or (potd and p["kinds"].get("potd")))))
        if todo:
            sent = {r[0]: (r[1], r[2]) for r in db.execute("SELECT member, count(CASE WHEN at>? THEN 1 END), max(at) FROM deliveries GROUP BY member", (now - 86400,))}
            told = {}
            for r in db.execute("SELECT member, kind, ref, at FROM notify_told WHERE kind NOT IN ('pick','slip') AND at>?", (now - 3 * 86400,)):
                told.setdefault(r[0], {})[(r[1], r[2])] = r[3]
        cut = next((i for i, m in enumerate(todo) if m > _AT["member"]), 0)
        for n, m in enumerate(todo[cut:] + todo[:cut]):
            if time.monotonic() - began > budget:
                out["left"] = len(todo) - n
                break
            _AT["member"] = m
            p, mine = folk[m], told.get(m, {})
            used, last = sent.get(m, (0, 0))
            if not free(p, now, last or 0, used, cooldown, cap):
                continue
            results = None
            if m in waiting:
                for r in db.execute("SELECT ref FROM notify_told WHERE member=? AND kind='slip'", (m,)):
                    mine[("slip", r[0])] = 1
                results = waiting_results(store, m, waiting[m], mine)
                if results["gone"]:
                    db.executemany("DELETE FROM notify_waiting WHERE member=? AND receipt=?", [(m, r) for r in results["gone"]])
                if results["receipts"] and not results_note(results["picks"], results["slips"]):          # not scored: no message, and never one later
                    _mark(db, m, [("pick", r) for r in results["receipts"]], results["receipts"], now)
                db.commit()
            note = plan(p, prefs_of(store, m, now), now, mine, len({at for (k, _), at in mine.items() if k == "drop" and at > now - 86400}),
                        results, starred.get(m) or {}, _SAVED.get(m), potd, drops)
            if note is None or not allowed(p["user"], access, db, paid.get(m)):
                continue                                                                  # nothing is taken from the ledger yet: results wait
            state = _tell(db, root, p, note, now, whop)
            if state == "limited":
                out["left"] = len(todo) - n
                break
            if state is None:
                continue                                                                  # no way to this member right now: results wait
            _SAVED.pop(m, None)
            out["sent"] += state == "queued"
            STATUS["sent"] += state == "queued"
            if gap:
                time.sleep(gap)
        db.execute("DELETE FROM notify_told WHERE at < ? OR (kind NOT IN ('pick','slip') AND at < ?)", (now - TOLD_DAYS * 86400, now - 3 * 86400))
        db.execute("DELETE FROM seen WHERE at<?", (now - 7 * 86400,))
        db.execute("DELETE FROM deliveries WHERE at<?", (now - 2 * 86400,))
    STATUS["flushed_at"] = now
    return out


def _mark(db, member, marks, receipts, now):
    db.executemany("INSERT OR REPLACE INTO notify_told VALUES(?,?,?,?)", [(member, k, r, now) for k, r in marks])
    db.executemany("DELETE FROM notify_waiting WHERE member=? AND receipt=?", [(member, r) for r in receipts])


def _tell(db, root, p, note, now, whop=None):
    """The ledger, then the send. -> its state, "limited" (certainly not sent, all taken back) or None (no way out, nothing written)"""
    import workspace_alerts as wa
    m = p["member"]
    way = ways(root, m, p["user"])
    if not way["device"] and not way["whop"]:
        return None
    if not db.execute("SELECT 1 FROM notify_people WHERE member=? AND live=1", (m,)).fetchone():
        return None                                                                       # switched off while this round was running
    db.commit()
    db.execute("BEGIN IMMEDIATE")                                                         # another process (a deploy) may have told this member since the round began
    newest = db.execute("SELECT max(at) FROM deliveries WHERE member=?", (m,)).fetchone()[0]
    if newest is not None and now - newest < wa.cooldown_s():
        db.rollback()
        return None
    before_ = [(m, k, r, a[0] if a else None) for k, r in note["marks"] for a in [db.execute("SELECT at FROM notify_told WHERE member=? AND kind=? AND ref=?", (m, k, r)).fetchone()]]
    kept = [tuple(x) for r in note["receipts"] for x in db.execute("SELECT member, receipt, slip, at FROM notify_waiting WHERE member=? AND receipt=?", (m, r))]
    _mark(db, m, note["marks"], note["receipts"], now)
    db.execute("INSERT INTO deliveries VALUES(?,?)", (m, now))
    db.execute("UPDATE subscriptions SET last_sent=? WHERE member=?", (now, m))
    db.execute("UPDATE notify_people SET status='sending' WHERE member=?", (m,))
    db.commit()
    state = send(root, p, note, way, whop)
    if state.startswith("limited"):
        for mm, k, r, at in before_:
            if at is None:
                db.execute("DELETE FROM notify_told WHERE member=? AND kind=? AND ref=?", (mm, k, r))
            else:
                db.execute("UPDATE notify_told SET at=? WHERE member=? AND kind=? AND ref=?", (at, mm, k, r))
        db.executemany("INSERT OR IGNORE INTO notify_waiting VALUES(?,?,?,?)", kept)
        db.execute("DELETE FROM deliveries WHERE rowid=(SELECT max(rowid) FROM deliveries WHERE member=? AND at=?)", (m, now))
        STATUS["paused_until"] = now + float(state.split(":")[1])
        db.execute("UPDATE subscriptions SET last_sent=0 WHERE member=?", (m,))
        state = "limited"
    elif state == "delivery_busy":                                                         # every service said "not now": a result is told in a later message, after the usual gap
        db.executemany("DELETE FROM notify_told WHERE member=? AND kind=? AND ref=?", [(mm, k, r) for mm, k, r, at in before_ if at is None and k in ("pick", "slip")])
        db.executemany("INSERT OR IGNORE INTO notify_waiting VALUES(?,?,?,?)", kept)
        state = "delivery_failed"
    for t in ("notify_people", "subscriptions"):
        db.execute(f"UPDATE {t} SET status=? WHERE member=?", (state, m))
    db.commit()
    return state


def send(root, p, note, way, whop=None):
    """One message, one way: the member's own devices first. -> queued / delivery_refused / delivery_failed / delivery_busy / delivery_unknown / limited:<seconds>.
    Never repeated at once: only a 429 or a 5xx says for certain that nothing went out."""
    if way["device"]:
        try:
            got = _devices().send(root, p["member"], {k: note[k] for k in ("title", "body", "path", "tag", "kind")})
        except Exception:                               # noqa: BLE001 - its end is not known
            return "delivery_unknown"
        if got.get("sent"):
            return "queued"
        if got.get("failed"):
            return "delivery_busy" if got.get("busy") == got["failed"] else "delivery_failed"
        if not way["whop"]:                             # every device was gone
            return "delivery_refused"
    try:
        return (whop or to_whop)(p["user"], p["member"], note)
    except Exception:                                   # noqa: BLE001
        return "delivery_unknown"


def to_whop(user, member, note):
    """The message as a Whop notification, with the one-tap link that stops them (workspace_alerts.unsub_url)."""
    import workspace_alerts as wa
    text = note.get("content")
    if text is None:
        stop = wa.unsub_url(member)
        tail = f" Stop these notifications: {stop}" if stop else " Turn them off in Prop Grader under Account."
        text = note["body"][:max(0, 500 - len(tail))] + tail
    state, wait = wa.post(user, note["title"], text, rest_path=note["path"])
    return f"limited:{wait}" if wait else state


# --------------------------------------------------------------------------------------------------------------- the page

def test(root, member, user, whop=None, now=None):
    """The member's own "Send a test". -> (HTTP status, answer)"""
    now = time.time() if now is None else now
    with connect(root) as db:
        r = db.execute("SELECT * FROM notify_people WHERE member=? AND live=1", (member,)).fetchone()
    if r is None:
        return 409, {"error": "Switch notifications on first."}
    way = ways(root, member, user)
    if not way["device"] and not way["whop"]:
        return 409, {"error": "This device cannot get notifications yet."}
    if now - _TESTS.get(member, 0) < TEST_GAP_S:
        return 429, {"error": "One test a minute. Try again in a moment."}
    if not _TEST_SLOTS.acquire(timeout=1.0):
        return 503, {"error": "Busy. Try again in a moment."}
    try:
        if len(_TESTS) > 5000:
            _TESTS.clear()
        _TESTS[member] = now
        state = send(root, dict(_person(r), user=user), {"kind": "test", "title": "Notifications are on", "body": "This is your test from Prop Grader.", "path": "/?#/alerts", "tag": "test"},
                     way, whop)
    finally:
        _TEST_SLOTS.release()
    if state != "queued":
        return 502, {"error": "The test could not be sent. Try again in a minute."}
    return 200, {"ok": True, "way": "device" if way["device"] else "whop"}


def _who(h, member, scratch):
    """The signed-in member's own id, or None: the owner's token, a load test and the smoke-test namespace never get or cause a message."""
    import smoke_ns
    if scratch or not member or smoke_ns.active() or h.load_test():
        return None
    sess = h.member() or {}
    return sess.get("user") if sess.get("ok") else None


def _reach(h):
    """This server can send to devices of the kind this page is open on: the iPhone app gets Apple's push only, a browser its own. What the device
    itself can do is the page's to know (window.scoutPush.can)."""
    nd = _devices()
    return bool(nd and nd.configured().get("apns" if "PropGraderApp/" in (h.headers.get("User-Agent") or "") else "web"))


def features(h, member, scratch, root):
    """What /me says: absent = no notifications for this page (the switch is off, or nobody signed in, or somebody without Whop whom no message
    could reach here)."""
    if not on():
        return {}
    try:
        user = _who(h, member, scratch)
        if not user or not served(user):
            return {}
        doc = {"whop": whop_way(user), **me(root, member)}
        if not str(user).startswith("user_"):
            if not doc["on"] and not _reach(h):
                return {}
            remember(h, root, member, user, daily=True)
        return {"notify": doc}
    except Exception:                                   # noqa: BLE001 - the page opens without it
        return {}


def get(h, srv, q, member, scratch, name):
    import workspace_api as api
    user = _who(h, member, scratch)
    if not user:
        return h.send(200, {"on": False, "kinds": {k: k in FIRST for k in KINDS}, "quiet": True, "tz": None, "whop": False, "device": False, "status": "off"})
    remember(h, api.data_dir(), member, user)
    return h.send(200, settings(api.data_dir(), member, user))


def post(h, srv, q, member, scratch, name, n):
    import reviews
    import workspace_alerts as wa
    import workspace_api as api
    if n > BODY_MAX:
        h.rfile.read(n)
        return h.send(413, {"error": "request too large"})
    if not reviews.same_origin(h):
        h.rfile.read(n)
        return h.send(403, {"error": "cross-origin request refused"})
    d = api._read_json(h, srv, n)
    user = _who(h, member, scratch)
    if not user:
        return h.send(403, {"error": "Sign in to switch notifications on."})
    if api._limited(h, srv, "notify", member, PER_MIN):
        return None
    root = api.data_dir()
    if d == {"test": True}:
        return h.send(*test(root, member, user))
    d = clean(d)
    if d is None:
        return h.send(400, {"error": "bad request"})
    way = ways(root, member, user)
    if d.get("on") and not way["whop"] and not way["device"]:
        return h.send(409, {"error": "This device cannot get notifications yet."})
    try:
        out = change(root, member, user, [s for s, yes in api.access(h, srv, q).items() if yes], d, held=ticket_of(h, user))
    except sqlite3.OperationalError:
        return h.send(503, {"error": "Not saved. Try again in a moment."}, headers={"Retry-After": "3"})
    wa.start(srv)
    return h.send(200, out)


ROUTES = {("GET", "notify"): get, ("POST", "notify"): post}


def route(method, name):
    return ROUTES.get((method, name)) if on() else None
