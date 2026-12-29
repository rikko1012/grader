"""community-1223: the Community tab. Members share the slips they built and add each other's (owner 2026-12-23: "add a community tab
where people can share their slips they made"). Gemini wrote the first version; this one keeps its idea and its look.

Truth. The page sends the sport, the app, the offer id and the side of each leg, and nothing else is read from it. Every fact on a
shared slip (player, team, line, letter or Lean, chance, stake) is copied from the board this server already holds (distinct_api.board:
one parse of the same shared answer /api/upgrade/board sends) at the moment of sharing. A line the board does not have, a started game
or a combination the slip builder refuses is refused by name, so a slip that says "A 99%" can only exist if the board says so.
"preview" returns the slip as others will see it with a proof; "share" must send the same proof back, so what was read is what is posted.

Privacy. No text field. The name on a slip is "Member 4821" (a random number kept for that member, derived from nothing) or, when the
member switches it on for that slip, the first word of the name in their Whop profile if it is letters only. Never their Whop username: the
session keeps the two apart (whop_auth.finish_login), and one signed before that has no first word, so no switch until the next sign-in.
Member keys never leave this module.

Safety. A report hides the slip for that member at once; three different members hide it for everyone until the owner looks. "Hide this
member" hides all of their slips for me. A member deletes their own slip for real. The owner removes and restores. A slip that was hidden
or removed cannot come back by deleting it and sharing the same picks again: until its last game starts a marker (kept_away: the member,
the hash of the picks, why, until when) stands in its place. It holds nothing of the slip itself. For NAME_OFF after it, its member is
"Member 4821" on every slip, old or new (taken: the member and when), because the first name is the only word a member brings here. The
owner can stop a member from sharing at all, and allow it again (stopped).

Load (~700 members). One shared copy of the open slips, rebuilt at most every FEED_TTL seconds by one request while the others read the
copy before it; each card is one kept piece of JSON. A member's own part (liked, hidden, reported) is one indexed read kept a minute and
dropped by their own writes. Boards are looked at every LINES_TTL seconds on a side thread, so a slow sport never holds the tab.

Storage. community.db (own SQLite file, WAL) in workspace_api.data_dir(), the persistent disk receipts live on (CS2_DATA_DIR). Never the
program folder, which every release replaces. Tables are made once per process on the first write; reads are read-only and never create it.
Practice sessions (load test, smoke member, owner token) read the same feed and can write nothing.
An authenticated demo reads the same feed, but its Community actions use a separate, bounded, RAM-only database per workspace.

Off: SCOUT_COMMUNITY_SLIPS=0 (or SCOUT_RESEARCH_1220=0). Rows stay on the disk."""
import codecs
import hashlib
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime, timezone

import distinct_core as core
import grade_every
import post_filter
import smoke_ns
import workspace_store as wstore
from sqlite_ro import ro_connect

LEGS_MIN, LEGS_MAX = 2, 6
BODY_MAX = 4096
SHARES_HOUR, SHARES_DAY = 3, 10
REPORTS_HOUR, HIDES_HOUR, LIKES_HOUR = 10, 30, 240
READS_MIN, POSTS_MIN = 60, 30
REPORTS_HIDE = 3                # this many different members since the owner last looked hide a slip for everyone
NAME_OFF = 30 * 86400.0         # no first name for this long after a slip of theirs was hidden by reports or removed by the owner
FEED_TTL = 3.0                  # the shared copy is rebuilt at most this often
FEED_STALE = 15.0               # younger than this: served while one request rebuilds; older: wait for the rebuild
FEED_KEEP = 120.0               # a rebuild that fails keeps the last copy this long
FEED_WAIT = 6.0
LINES_TTL = 15.0                # how often a sport's board is looked at again for "now 6.5"
LINES_KEEP = 180.0              # past this a board copy says nothing about a line
LINES_FIRST_WAIT = 1.5
MINE_TTL = 60.0
FEED_MAX = 400
PAGE, PAGE_MAX = 30, 120
OWN_MAX, REVIEW_MAX = 40, 50
OURS_BELOW = 3                  # fewer member slips than this in view: Prop Grader's own slip leads
OURS_RETRY = 600.0
BUILD_TOP = 20                  # slips remembered of one Auto-build answer
ANSWERS_BYTES = 4 * 1024 * 1024 # compressed answers kept ready, all members together
WRITE_WAIT = 5.0
BOARD_AGE = 120.0               # an older board is not shared from: each sport's own slip check refuses it (CS2: workspace_api.SNAP_MAX_AGE_S)
LISTED = ("nba", "nfl")         # sports whose board members read with the apps' newest lists over it (workspace_listings)
REASONS = (("name", "Offensive name"), ("fake", "Pretends to be someone else"), ("spam", "Spam"), ("other", "Something else"))
PRIVATE = {"Cache-Control": "private, no-store"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS people(member TEXT PRIMARY KEY, number INTEGER NOT NULL UNIQUE, at REAL NOT NULL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS slips(id TEXT PRIMARY KEY, member TEXT NOT NULL, created REAL NOT NULL, first_name TEXT, app TEXT NOT NULL,
  sports TEXT NOT NULL, last_lock REAL NOT NULL, same TEXT NOT NULL, state TEXT NOT NULL DEFAULT '', cleared REAL NOT NULL DEFAULT 0,
  legs TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS slips_open ON slips(state, last_lock);
CREATE INDEX IF NOT EXISTS slips_member ON slips(member, created);
CREATE TABLE IF NOT EXISTS likes(slip TEXT NOT NULL, member TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY(slip, member)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS likes_member ON likes(member, at);
CREATE TABLE IF NOT EXISTS reports(slip TEXT NOT NULL, member TEXT NOT NULL, reason TEXT NOT NULL, at REAL NOT NULL,
  PRIMARY KEY(slip, member)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS reports_member ON reports(member, at);
CREATE TABLE IF NOT EXISTS hidden(member TEXT NOT NULL, author TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY(member, author)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS shares(member TEXT NOT NULL, at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS shares_member ON shares(member, at);
CREATE TABLE IF NOT EXISTS kept_away(member TEXT NOT NULL, same TEXT NOT NULL, state TEXT NOT NULL, last_lock REAL NOT NULL,
  PRIMARY KEY(member, same)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS taken(member TEXT NOT NULL, slip TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY(member, slip)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS stopped(member TEXT PRIMARY KEY, at REAL NOT NULL) WITHOUT ROWID;
"""
FEED_SQL = """SELECT s.id, s.member, s.created, s.first_name, s.app, s.sports, s.last_lock, s.state, s.legs, p.number,
  (SELECT COUNT(*) FROM likes l WHERE l.slip = s.id) AS likes, (SELECT COUNT(*) FROM likes l WHERE l.slip = s.id AND l.at > ?) AS today
  FROM slips s JOIN people p ON p.member = s.member """


class Refused(Exception):
    """An answer in member words. extra: more fields of the answer (which leg, when the next share is open, a fresh preview)."""

    def __init__(self, status, text, code="refused", **extra):
        super().__init__(text)
        self.status, self.body = status, dict(extra, error=code, message=text)


def enabled():
    return os.environ.get("SCOUT_RESEARCH_1220") != "0" and os.environ.get("SCOUT_COMMUNITY_SLIPS", "1").strip() != "0"


# ---------------------------------------------------------------------------------------------------------------- what is kept in memory

class _State:
    """Everything kept for one database file: another data folder (a test, a moved disk) never meets this one's copies."""

    def __init__(self, path):
        self.path, self.ready = path, False
        self.init, self.write, self.build, self.guard = threading.Lock(), threading.Lock(), threading.Lock(), threading.Lock()
        self.feed, self.builds, self.build_ms = None, 0, 0.0
        self.gone = {}                  # slip id -> when it was deleted, removed or hidden: out of every answer at once
        self.fresh = {}                 # slip id -> _Card its own member sees before the next rebuild
        self.mine, self.ver = OrderedDict(), {}
        import workspace_api as wa
        self.answers = wa.Lru(n=256, cap=ANSWERS_BYTES)     # digest of an answer -> its wire entry: the same view is compressed once
        self.legs, self.frags = {}, {}
        self.lines, self.lining = {}, {}    # sport -> (looked at, its feeds): never a board, distinct_api holds the one copy


class _Feed:
    __slots__ = ("at", "born", "cards", "by_id", "ours")

    def __init__(self, at, cards, ours):
        self.at = self.born = at
        self.cards, self.by_id, self.ours = cards, {c.id: c for c in cards}, ours


class _Card:
    __slots__ = ("id", "member", "app", "sports", "created", "last_lock", "state", "likes", "today", "json")


_STATES, _STATES_LOCK = {}, threading.Lock()
_DEMOS, _DEMO_LOCK = OrderedDict(), threading.Lock()
_DEMO_CAP, _DEMO_LIFETIME = 8, 86400
_HITS = {"read": {}, "post": {}}
_BUILDS, _BUILDS_LOCK = OrderedDict(), threading.Lock()   # (app, sports) -> [at, digest, top slips as (sport, id, side, line)]: never the answer itself
_LOOKING, _LOOKING_LOCK = {}, threading.Lock()            # sport -> lock: one request reads a new board body, the others wait for it
_OURS = {"read": 0.0, "missing": 0.0, "tried": 0.0}


def db_path():
    import workspace_api as wa
    return wa.data_dir() / "community.db"


def _state():
    path = db_path()
    st = _STATES.get(str(path))
    if st is None:
        with _STATES_LOCK:
            st = _STATES.setdefault(str(path), _State(path))
    return st


def reset():
    """Tests: forget every copy in memory (never a row)."""
    with _DEMO_LOCK:
        while _DEMOS:
            _DEMOS.popitem()[1][1].close()
    with _STATES_LOCK:
        _STATES.clear()
    with _BUILDS_LOCK:
        _BUILDS.clear()
    _OURS.update(read=0.0, missing=0.0, tried=0.0)
    for d in _HITS.values():
        d.clear()


# ---------------------------------------------------------------------------------------------------------------- database

def forget_demo(member):
    """Deletion and a concurrent write are serialized. A deleted grant cannot recreate the workspace."""
    with _DEMO_LOCK:
        for key in [k for k in _DEMOS if k[1] == member]:
            _DEMOS.pop(key)[1].close()


@contextmanager
def _demo_state(member, user):
    """The connection is the only retained object. No rows, cards or reactions enter the public state.
    A separate lock protects the in-memory connections across HTTP threads. Real members never take it."""
    import account_delete
    if not _DEMO_LOCK.acquire(timeout=WRITE_WAIT):
        raise wstore.Busy()
    try:
        if account_delete.was_deleted(user) is not False:
            raise wstore.Busy()
        key, now = (str(db_path()), member), time.monotonic()
        for old in [k for k, (born, _) in _DEMOS.items() if now - born >= _DEMO_LIFETIME]:
            _DEMOS.pop(old)[1].close()
        if key not in _DEMOS:
            while len(_DEMOS) >= _DEMO_CAP:
                _DEMOS.popitem(last=False)[1][1].close()
            con = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)
            try:
                con.row_factory = sqlite3.Row
                con.executescript("PRAGMA temp_store=MEMORY; PRAGMA secure_delete=ON; "
                                  "PRAGMA page_size=4096; PRAGMA max_page_count=256;" + SCHEMA)
            except BaseException:
                con.close()
                raise
            _DEMOS[key] = (now, con)
        _DEMOS.move_to_end(key)
        st = _State(None)
        st.demo = _DEMOS[key][1]
        yield st
    finally:
        _DEMO_LOCK.release()


def _reader(st):
    """A read-only connection, or None before the first share. It cannot create the file or change a row."""
    if not st.path.exists():
        return None
    con = ro_connect(st.path, timeout=5)
    con.row_factory = sqlite3.Row
    return con


def _read(st, fn, empty):
    if st.path is None:
        return fn(st.demo)
    con = _reader(st)
    if con is None:
        return empty
    try:
        return fn(con)
    except sqlite3.OperationalError as e:
        if "no such table" in str(e):           # the file exists but its first write has not finished
            return empty
        raise
    finally:
        con.close()


@contextmanager
def _writer(st):
    """One short transaction at a time. A busy database is wstore.Busy: the API answers 503 with Retry-After and nothing is half saved."""
    if st.path is None:
        with st.demo:
            st.demo.execute("BEGIN IMMEDIATE")
            yield st.demo
        return
    if not st.write.acquire(timeout=WRITE_WAIT):
        raise wstore.Busy()
    con = None
    try:
        if not st.path.exists():
            st.ready = False
        st.path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(st.path), timeout=WRITE_WAIT, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute(f"PRAGMA busy_timeout={int(WRITE_WAIT * 1000)}")
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute("PRAGMA secure_delete=ON")  # a deleted slip's bytes are overwritten, not only unlinked
        if not st.ready:
            with st.init:
                con.execute("PRAGMA journal_mode=WAL")
                con.executescript(SCHEMA)
                st.ready = True
        con.execute("BEGIN IMMEDIATE")
        try:
            yield con
        except BaseException:
            con.execute("ROLLBACK")
            raise
        con.execute("COMMIT")
    except sqlite3.OperationalError as e:
        if "locked" in str(e) or "busy" in str(e):
            raise wstore.Busy() from e
        raise
    finally:
        if con is not None:
            con.close()
        st.write.release()


def _changed(st, member):
    """This member's own part was written: the kept copy goes, and a read that started before this cannot put it back."""
    with st.guard:
        st.ver[member] = st.ver.get(member, 0) + 1
        st.mine.pop(member, None)
        if len(st.ver) > 20000:
            st.ver.clear()


def _leave(st, sid):
    """Out of every answer now, before the shared copy is rebuilt."""
    now = time.time()
    with st.guard:
        st.fresh.pop(sid, None)
        st.gone[sid] = now
        for k in [k for k, at in st.gone.items() if now - at > 60]:
            del st.gone[k]


# ---------------------------------------------------------------------------------------------------------------- names

# Whole words: Shital, Nazir, Sheila, Analia and Modou are first names. So are Dick, Isis, Adolf and Semen, left out here on purpose:
# three reports or the owner take such a name off its member (_shown_first).
# Every letter may stand there more than once: a held letter is read as the word it stretches, while a double letter in the list stays double.
_stretched = lambda words: re.sub("[a-z]", r"\g<0>+", words)
_IS_A_NAME = frozenset("jaap tiit whoopi".split())      # first names that only the stretching would catch
_NOT_A_NAME = re.compile(_stretched("|".join((
    # who runs the place, and claims a name must not make
    "anonymous bot prop props mod mods headmod themod modteam team member members user guest null none system http https www "
    "ceo founder founders cofounder boss theboss manager management employee helper helpers helpdesk helpline security billing refund refunds verified "
    "capper cappers winner winners winning lock locks guarantee guarantees guaranteed profit profits jackpot pick picks parlay parlays free freebie vip " + codecs.decode(
    # slurs. From here on in rot13, like post_filter: the repository is public, and nobody should have to read a page of them
    "xvxr xvxrf puvax puvaxf puvaxl fcvp fcvpf fcvpx fcvpxf jbc pbba pbbaf tbbx tbbxf jrgonpx jrgonpxf ornare ornaref arteb artebf artebvq avtn avtnf cnxv cnxvf wnc wncf "
    "enturnq gbjryurnq xnssve xnsve qnexvr qnexvrf qnexl wvtnobb erqfxva tlccb xxx xyna xynafzna urvy fvrturvy anmv anmvf arbanmv trfgncb juvgrcbjre juvgrcevqr gnyvona ovaynqra "
    "snt sntf ubzb ubzbf yrfob qlxr qlxrf genaal genaavrf genaavr furznyr ynqlobl cbbs cbbsgre "
    # foul words
    "fuvg fuvgf fuvggl fuvgurnq fuvgsnpr ohyyfuvg qvcfuvg fuvgr fulg penc nff nffrf nefr nefrf nefrubyr qhzonff wnpxnff gjng gjngf jnax jnaxre jnaxref jnaxvat "
    "pbpx pbpxf pbpxfhpxre qvpxf qvpxurnq qvpxurnqf qvpxsnpr cevpx cevpxf phz phzf phzzvat wvmm fcrez gvg gvgf gvggvrf gvggl obbo obbof obbovrf nany nahf erpghz fpebghz onyyfnpx ahgfnpx "
    "pyvg pyvgbevf ihyin ynovn qvyqb qvyqbf oybjwbo unaqwbo evzwbo tnatonat betl betnfz obare ubeal uragnv rebgvp srgvfu vaprfg ahqr ahqrf anxrq frk frkl frkhny zvys tvys qvys ubr ubrf gubg gubgf "
    "fxnax fynt fyntf cebfgvghgr ubbxre onfgneq onfgneqf obyybpxf oryyraq wrexbss wnpxbss ovngpu ovbgpu orrngpu shx shxf shxre shxva shxxre shd shp shpp spx sphx cuhpx cuhx rssbss xhag piag "
    "encr encrq encre encrf encvat encrl abapr abaprf cnrqb tebbzre ybyv ybyvpba xlf fhvpvqr greebevfg greebevfgf xvyynyy xvyyre zheqrere "
    # the same in the languages members bring along
    "chgn chgb chgnf chgnva chgnan craqrwb znevpba iretn zvreqn pnoeba phyb zreqr fnybcr pbaaneq raphyr pnenyub ohprgn ivnqb plxn fhxn oylng oylnq cvqbe cvqbenf xhejn puhw cvmqn "
    "uher sbgmr nefpuybpu jvpufre fpujhpugry fpurvffr puhgvln znqnepubq ourapubq bebfch fvxgve tntb gnatvan chgnatvan", "rot13")).split())))
_NEVER = re.compile(_stretched(r"admin|grader|scout|support|official|moderator|owner|onetime|whop|propg|staff(?!(?:ord|an)$)"      # Stafford and Staffan are names
                    r"|discord|telegram|whatsapp|instagram|prizepicks|underdog|freepick|guarant"
                    + codecs.decode("|shpx|phag|avtt|sntt|encvfg|uvgyre|juber|fyhg|cravf|intva|chffl|ovgpu|nffubyr|cbea|crqb|zbyrfg|ergneq|wrjf", "rot13")))
_PLAIN = str.maketrans({"\u00df": "ss", "\u00e6": "ae", "\u0153": "oe", "\u00f8": "o", "\u0111": "d", "\u00f0": "d", "\u00fe": "th", "\u0142": "l",
                        "\u0131": "i", "\u014b": "n", "\u0127": "h", "\u0167": "t", "\u0259": "e"})       # Latin letters that are no letter + accent


def _plain(w):
    """The word as an eye reads it: lower case, without accents. "" when a letter of it is not a Latin one (a Cyrillic A looks the same)."""
    out = "".join(c for c in unicodedata.normalize("NFKD", w.lower()) if not unicodedata.combining(c)).translate(_PLAIN)
    return out if re.fullmatch("[a-z]+", out) else ""


def first_name(name):
    """The first word of the name in the member's profile, or None. Checked, never repaired: a word with a digit, an @, a dot or anything
    else that is not a Latin letter is not shown at all, nor is a reserved or foul word, whatever accents, wide or doubled letters it wears."""
    words = unicodedata.normalize("NFKC", str(name or "")).split()
    w = words[0] if words else ""
    if w.isupper() or w.islower():
        w = w.capitalize().replace("i\u0307", "i")          # a Turkish capital I with a dot leaves its dot behind
    plain = _plain(w) if w.isalpha() and 2 <= len(w) <= 16 else ""      # measured as it will be shown: some letters become two as a capital
    if not plain or plain not in _IS_A_NAME and (_NOT_A_NAME.fullmatch(plain) or _NEVER.search(plain)):
        return None
    return None if post_filter.on() and post_filter.find(w) else w      # the one check every text a member publishes passes (reviews too)


def _number(con, member):
    r = con.execute("SELECT number FROM people WHERE member = ?", (member,)).fetchone()
    if r:
        return r["number"]
    for low, span in ((1000, 9000),) * 8 + ((10000, 90000),) * 8 + ((100000, 900000),) * 8:
        n = low + secrets.randbelow(span)
        if con.execute("SELECT 1 FROM people WHERE number = ?", (n,)).fetchone() is None:
            con.execute("INSERT INTO people(member, number, at) VALUES(?,?,?)", (member, n, time.time()))
            return n
    raise wstore.Busy()


def _by(row, nameless=()):
    return row["first_name"] if row["first_name"] and row["member"] not in nameless else f"Member {row['number']}"


def _taken(con, row, now, away):
    """Notes that this slip was taken from the page (three reports, or the owner), or forgets it when the owner puts the slip back."""
    con.execute("DELETE FROM taken WHERE at <= ? OR (member = ? AND slip = ?)", (now - NAME_OFF, row["member"], row["id"]))
    if away:
        con.execute("INSERT INTO taken(member, slip, at) VALUES(?,?,?)", (row["member"], row["id"], now))


def _nameless(st, now):
    """The members whose first name is off now: one small read for a whole feed."""
    return _read(st, lambda con: frozenset(r[0] for r in con.execute("SELECT member FROM taken WHERE at > ?", (now - NAME_OFF,))), frozenset())


def _shown_first(con, a, now):
    """The first name this member may show, or None. One look by member."""
    first = first_name(a.name)
    return None if first and con.execute("SELECT 1 FROM taken WHERE member = ? AND at > ? LIMIT 1", (a.member, now - NAME_OFF)).fetchone() else first


def _may_share(con, a):
    if con.execute("SELECT 1 FROM stopped WHERE member = ?", (a.member,)).fetchone():
        raise Refused(403, "The owner has turned off sharing for you.", "stopped")


def _stopped(st):
    """{member: their number} of everybody the owner stopped from sharing, the newest first."""
    return _read(st, lambda con: {r["member"]: r["number"] for r in con.execute(
        "SELECT s.member, p.number FROM stopped s JOIN people p ON p.member = s.member ORDER BY s.at DESC LIMIT 200")}, {})


# ---------------------------------------------------------------------------------------------------------------- legs, from the board only

def _iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _started_text(sport):
    return "the match has started." if sport in ("cs2", "lol", "dota", "tennis", "soccer") else "the game has started."


def _layer(rec):
    """et-1 / gen-1: the row as members see it when the slip takes it for the grade and stake the every-line layer gave it (web/upgrade.js
    layerLeg, read on the server), else None. A goblin, demon or alternate line is none."""
    import every_track
    import gen_sports
    import workspace_api as wa
    sport = rec.get("sport")                        # a newer sport's row may carry no mark of its own: the board gives it one
    board = gen_sports.board_on()                   # gen-2: nor may a released sport's row, where its own letter is held
    known = (rec.get("scout") or {}).get("ga") or gen_sports.is_newer(sport)
    if not every_track.on() or not (known or board) or rec.get("extra") or (rec.get("offer") or {}).get("platform") not in wa.BOOKS:
        return None
    seen = grade_every.member_row(sport, rec)
    s = seen.get("scout") or {}
    if board and not s.get("ga") and not gen_sports.is_newer(sport):
        return None                                 # the sport's own letter: its own rules below
    # Personal research can be saved with a zero stake. Never let the manual
    # path bypass the automatic hold, an unavailable side or a closed market.
    if (board and sport in ("nba", "nfl") and s.get("source_hold")
            and s.get("grade") in gen_sports.sq.NEWER_GRADES and every_track._personal_only(seen)
            and (s.get("offer_fact") or {}).get("actionable") is not False
            and all((seen["offer"].get(k) or {}).get("offered") for k in ("over", "under"))):
        return seen
    if not known and not (gen_sports.letter_ok(gen_sports.checked_layer(seen, personal=True), generated=False)
                          and all((seen["offer"].get(k) or {}).get("offered") for k in ("over", "under"))):
        return None                                 # only what the generator itself would use: B or better, both sides offered
    open_ = (core.num(s.get("units")) and s["units"] > 0 and not s.get("hold") and not s.get("std")
             and (s.get("ap") or sport not in ("nba", "nfl", "cs2", "lol", "dota") or board and sport == "dota"))
    return seen if open_ else None


def _why_not(rec, side, now, *, generated=False):
    """(code, text) when the slip builder would refuse this line (web/upgrade.js addRefusal, read on the server), else None."""
    import gen_sports
    import workspace_api as wa
    import slip_quality as sq
    x = None
    if generated and rec.get("sport") in LISTED and sq.source_holds_on():
        # Match the private hold marker to this exact held or shared revision.
        import workspace_sports
        offer, sc = rec.get("offer") or {}, rec.get("scout") or {}
        key = (offer.get("platform"), offer.get("offer_id"))
        item = workspace_sports._SNAP.get(rec["sport"], {}).get("index", {}).get(key)
        if item and item.get("rev") == offer.get("revision") and item.get("read_rev") == sc.get("read_rev"):
            x = item
    native = generated and sq.source_exclusion(rec, x)
    layer = _layer(rec)
    if generated and layer and (layer.get("scout") or {}).get("no_stake") == "model_zero":
        return "view_only", "This line is available for personal research only."
    rec = layer or rec
    s, of, sport = rec.get("scout") or {}, rec.get("offer") or {}, rec.get("sport")
    hold = s.get("hold") if isinstance(s.get("hold"), dict) else {}
    app = of.get("platform")
    lock = core.lock_of(rec)
    if (rec.get("event") or {}).get("status") == "started" or (lock is not None and lock <= now):
        return "started", _started_text(sport)
    if lock is None:
        return "no_start", "there is no start time for this game yet."
    own_track = rec.get("manual_track") is True
    if (layer is None and (gen_sports.is_newer(sport) or gen_sports.board_on() and not grade_every.graded(rec)) and grade_every.enabled() and grade_every.mark(sport) is None
            and not s.get("std") and not grade_every.closed(rec, now)):
        return "held", "the grade on this line is held right now."       # just after a restart: this board's grades are not made yet
    if app in wa.BOOKS and side in ("over", "under") and not (of.get(side) or {}).get("offered"):
        return "side", f"{core.SIDE[side]} is not offered on {wa.LABEL.get(app, app)}."
    if app not in wa.BOOKS or rec.get("comparison_only") or layer is None and (
            rec.get("inventory_only") or (s.get("ga") and rec.get("slip_ok") is False and not own_track)
            or (rec.get("research_only") and not rec.get("slip_ok") and not own_track)
            or (s.get("chance_withheld") and sport in ("soccer", "tennis")) or (s.get("reliability") and hold.get("reason"))
            or (grade_every.enabled() and not grade_every.graded(rec) and not grade_every.closed(rec, now))):   # a row without a stake: no slip leg
        return "view_only", "this line is for viewing only and cannot go on a slip."
    sides = [bool((of.get(k) or {}).get("offered")) for k in ("over", "under")]
    if hold.get("label") in ("Over only", "Under only") or (sport == "soccer" and app == "underdog" and not all(sides)):
        return "one_side", "this line is offered on one side only and cannot go on a slip."
    if not sides[side == "under"]:
        return "side", f"{core.SIDE[side]} is not offered on {wa.LABEL.get(app, app)}."
    if native or (generated and layer and sq.source_exclusion(gen_sports.checked_layer(layer, x))):
        return "view_only", "this line cannot go on a generated slip right now."
    if (rec.get("state") or {}).get("kind") != "ok":
        return "held", "the grade on this line is held right now."
    return None


def _leg(rec, side):
    """One leg as the board shows it now (ap-1's stake included). The letter, Lean and stake belong to Grader's side; the other side
    shows its chance only where the board prints one. A value the board does not show is left out, never 0."""
    if grade_every.enabled() and (grade_every.graded(rec) or _layer(rec)):
        shown = grade_every.member_row(rec.get("sport"), rec)               # std-1: with the prop's standard line known, as on the board
        rec = shown if shown is not rec else grade_every.view(rec)
    ev, pl, m, of, s = (rec.get(k) or {} for k in ("event", "player", "market", "offer", "scout"))
    ours, chance = core.scout_side(rec), core.printed_chance(rec, side)
    letter = core.letter(rec) if ours == side else None
    lean = ours == side and not letter and not s.get("chance_withheld") and not s.get("std")       # std-1: a goblin, demon or alternate has no grade
    units = s.get("units") if letter or (lean and core.num(s.get("units")) and s["units"] > 0) else None
    start = core.ts(ev.get("start_utc"))
    lock = core.lock_of(rec)
    out = {"sport": rec.get("sport"), "id": str(of.get("offer_id")), "side": side, "line": of.get("line"),
           "kind": m.get("line_type") if m.get("line_type") in ("goblin", "demon") else None,
           "player": str(pl.get("name") or "").strip(), "pid": pl.get("id"), "pkey": pl.get("key"), "team": pl.get("team"), "abbr": pl.get("team_abbr"),
           "opp": pl.get("opponent"), "stat": m.get("stat"), "stat_label": m.get("stat_label") or m.get("stat"), "period": m.get("period"),
           "period_label": m.get("period_label"), "event": str(ev.get("id")), "match": ev.get("label"),
           "start": _iso(start if start is not None else lock), "lock": lock, "grade": letter or ("Lean" if lean else None),
           "chance": round(chance, 6) if chance is not None else None, "units": units if core.num(units) else None,
           "grader": ours if ours and ours != side else None}
    return {k: v for k, v in out.items() if v not in (None, "")}


def _answered(sport, app, snap, now):
    """This board was read just now and that app's list with it, by the rules the slip builder's own recheck has (check_leg of each sport):
    its numbers are what the app shows, not what it showed an hour ago. An app with nothing listed ("empty") did answer, and LoL's
    board names no feed for an app whose read time it does not know."""
    import workspace_api as wa
    state, at = ((snap.get("feeds") or {}).get(app) or {}).get("state"), snap.get("at")
    if state not in ("ok", "empty") and not (state is None and sport == "lol"):
        return False
    return core.num(at) and now - at <= (wa.SNAP_MAX_AGE_S if sport == "cs2" else BOARD_AGE)


def _whole(leg):
    """A pick on a slip has a player's name and a number. A board row without one of them is on no slip (_leg leaves out what is missing)."""
    return bool(leg.get("player")) and core.num(leg.get("line"))


def _row(board, sport, app, oid):
    """The row members see under this offer id now, or None. NBA and NFL members read the last full board with the apps' newest lists laid
    over it (workspace_listings): a line its app has pulled or moved since then is not there, although the board held here still has it,
    and a line only those lists have is there to look at. Lookups only, no second board."""
    rec = board.by_offer.get((app, oid))
    if sport in LISTED:
        import workspace_listings as lists
        if rec is None:
            return lists.now_row(sport, app, oid) if oid.startswith("i-") else None
        if lists.gone(sport, app, oid):
            return None
    return rec


def _draft(srv, acc, raw):
    """The slip as the board has it at this moment -> {"app", "sports", "legs"}, or Refused naming the leg. raw: what the page sent."""
    import slip_quality as sq
    import workspace_api as wa
    import workspace_rules as rules
    if not isinstance(raw, list) or not LEGS_MIN <= len(raw) <= LEGS_MAX:
        raise Refused(400, f"A shared slip has {LEGS_MIN} to {LEGS_MAX} picks.", "size")
    asked, known = [], wa.slip_sports()
    for x in raw:
        if not isinstance(x, dict):
            raise Refused(400, "This slip could not be read.", "bad_request")
        sport, app, oid, side = (x.get(k) for k in ("sport", "app", "id", "side"))
        if (not all(isinstance(v, str) for v in (sport, app, oid, side)) or sport not in known or not acc.get(sport) or app not in wa.BOOKS
                or side not in core.SIDE or not wa._ID_RE.match(oid)):
            raise Refused(400, "This slip could not be read.", "bad_request")
        asked.append((sport, app, oid, side))
    if len({a[1] for a in asked}) > 1:
        raise Refused(422, "A slip is placed in one app. Share your PrizePicks and Underdog picks separately.", "two_apps")
    app = asked[0][1]
    read = {s: _board(srv, s) for s in dict.fromkeys(a[0] for a in asked)}
    now = time.time()                               # after the reads: one of them may have waited for a new board
    if any(b is None or not _answered(s, app, snap, now) for s, (b, snap) in read.items()):
        raise Refused(503, "The board did not answer just now. Try again in a moment.", "board")
    boards = {s: b for s, (b, _) in read.items()}
    import every_track
    for s, (b, snap) in read.items():               # after a restart: this board's grades are made first, once, shared with its readers
        every_track.member_board(srv, s, b, snap)
    legs, checks, problems = [], [], []
    for i, (sport, _, oid, side) in enumerate(asked):
        rec = _row(boards[sport], sport, app, oid)
        leg = _leg(rec, side) if rec else None
        why = _why_not(rec, side, now) if rec else ("unknown", "this line is not on the board now.")
        if why is None and not _whole(leg):
            why = ("unknown", "this line is not on the board now.")
        if why:
            problems.append({"pick": i, "player": leg.get("player") if leg else None, "code": why[0], "text": why[1]})
            continue
        team = sq.slip_team(rec)
        legs.append(leg)
        checks.append({"sport": sport, "book": app, "nick": leg["player"], "side": side, "event": f"{sport}|{leg['event']}",
                       "team": "" if not team else team if sport == "cs2" else f"{sport}:{team}"})
    if problems:
        p = problems[0]
        raise Refused(422, f"{p['player'] or 'Pick %d' % (p['pick'] + 1)}: {p['text']}", "leg", problems=problems)
    seen = set()
    for l in legs:
        who = (l["sport"], core.norm(l.get("pkey") or l["player"]))
        if who in seen:
            raise Refused(422, f"{l['player']} is on this slip twice. One pick per player.", "player_twice")
        seen.add(who)
    entry = rules.entry_status(app, checks)
    if not entry["ok"]:
        raise Refused(422, entry["problems"][0]["text"] if entry["problems"] else "This combination cannot go on one slip.", "entry")
    return {"app": app, "sports": list(boards), "legs": legs}


def _proof(draft, name, first):
    raw = json.dumps([draft["app"], draft["legs"], name, first], sort_keys=True, default=str)
    return hashlib.blake2b(raw.encode(), digest_size=16).hexdigest()


def _same(member, draft):
    raw = json.dumps([member, draft["app"], sorted((l["sport"], l["id"], l["side"]) for l in draft["legs"])])
    return hashlib.blake2b(raw.encode(), digest_size=16).hexdigest()


# ---------------------------------------------------------------------------------------------------------------- lines now

def _board(srv, sport):
    """distinct_api.board, one caller per sport at a time: twenty shares on a new board body index it once, not twenty times."""
    import distinct_api
    with _LOOKING_LOCK:
        lock = _LOOKING.setdefault(sport, threading.Lock())
    if not lock.acquire(timeout=FEED_WAIT):
        return None, None
    try:
        return distinct_api.board(srv, sport)
    finally:
        lock.release()


def _look(srv, st, sport, done):
    try:
        board, snap = _board(srv, sport)
        if board is not None:
            st.lines[sport] = (time.time(), {"at": snap.get("at"), "feeds": snap.get("feeds")})
    except Exception:                               # noqa: BLE001 - a board blip: the copy before it stands until LINES_KEEP
        pass
    finally:
        with st.guard:
            st.lining.pop(sport, None)
        done.set()


def _lines(srv, st, sports, now):
    """{sport: (Board, its feeds)} from boards looked at in the last LINES_TTL seconds; older ones are looked at again on a side thread,
    one per sport. Only a sport with no board in memory is waited for, and briefly. The Board is the one distinct_api holds: this module
    keeps no reference, so an old board can leave memory while nobody reads the tab."""
    import distinct_api
    wait = []
    for sport in sports:
        have = st.lines.get(sport)
        if have and distinct_api.held(sport) is None:
            have = None
        if have and now - have[0] <= LINES_TTL:
            continue
        with st.guard:
            done = st.lining.get(sport)
            start = done is None
            if start:
                done = st.lining[sport] = threading.Event()
        if start:
            try:
                threading.Thread(target=_look, args=(srv, st, sport, done), name="community-lines", daemon=True).start()
            except RuntimeError:                    # no thread under load: asked again at the next rebuild
                with st.guard:
                    st.lining.pop(sport, None)
                done.set()
        if not have:
            wait.append(done)
    end = time.monotonic() + LINES_FIRST_WAIT
    for done in wait:
        done.wait(max(0.0, end - time.monotonic()))
    for s in [s for s, v in list(st.lines.items()) if now - v[0] > LINES_KEEP]:
        st.lines.pop(s, None)
    out = {}
    for s in sports:
        kept, board = st.lines.get(s), distinct_api.held(s)
        if kept and board is not None:
            out[s] = (board, kept[1])
    return out


def _leg_now(leg, lines, feeds_ok, now):
    """What changed about a shared leg: {} (nothing to say), started, closed, or moved with the line now. A board that cannot be read
    says nothing; the start time saved at sharing always counts. wait: the app changed this line since the last full board, so its new row
    is there to look at (nid) and is a pick only when the next full board has it."""
    if leg["lock"] <= now:
        return {"st": "started"}
    have = lines.get(leg["sport"])
    if not have:
        return {}
    rec, state = core.resolve_leg({"sport": leg["sport"], "book": leg["app"], "row_id": leg["id"], "line": leg["line"], "event_id": leg["event"],
                                   "player_key": leg.get("pkey"), "stat": leg.get("stat"), "period": leg.get("period"),
                                   "line_type": leg.get("kind") or "standard"}, have[0], now, feeds_ok)
    if leg["sport"] in LISTED and str(leg["id"]).startswith("i-"):          # gen-2: a line only the app's newest list has is on no full board
        import workspace_listings as lists
        new = lists.now_row(leg["sport"], leg["app"], leg["id"])
        if new is not None:
            lock, line = core.lock_of(new), (new.get("offer") or {}).get("line")
            rec, state = new, "started" if lock is not None and lock <= now else "same" if core.num(line) and float(line) == float(leg["line"]) else "moved"
        elif rec is None and lists._now(leg["sport"]) is None:              # that list was not read just now: nothing is said
            return {}
    if rec is not None and core.norm((rec.get("player") or {}).get("name")) != core.norm(leg.get("player")):
        return {}
    if state == "started":
        return {"st": "started"}
    if state == "gone":
        return {"st": "closed"}
    if rec is None or state not in ("same", "moved"):
        return {}
    oid, wait = str((rec.get("offer") or {}).get("offer_id")), False
    if leg["sport"] in LISTED and _row(have[0], leg["sport"], leg["app"], oid) is None:
        import workspace_listings as lists
        rec = lists.now_row(leg["sport"], leg["app"], oid)          # what the app lists in its place: the same prop, there to look at
        lock = core.lock_of(rec) if rec else None
        if rec is None or not (rec["offer"].get(leg["side"]) or {}).get("offered") or not core.num(rec["offer"].get("line")):
            return {"st": "closed"}
        if lock is not None and lock <= now:
            return {"st": "started"}
        oid, state = str(rec["offer"]["offer_id"]), "same" if float(rec["offer"]["line"]) == float(leg["line"]) else "moved"
        wait = (_why_not(rec, leg["side"], now) or ("held",))[0] != "held"
    else:
        why = _why_not(rec, leg["side"], now)
        if why and why[0] != "held":            # a grade held for a moment takes no line off the board; adding it says so
            return {"st": "started" if why[0] == "started" else "closed"}
    out = {"st": "open"}
    if oid != leg["id"]:
        out["nid"] = oid
    if state == "moved":
        out.update(st="moved", now=rec["offer"]["line"])
    if wait:
        out["wait"] = True
    return out


def _wire(st, sid, by, created, app, sports, legs, lines, feeds_ok, now, extra=None):
    """One card as JSON text, kept until something on it changes. Never a member key."""
    import workspace_api as wa
    states = [_leg_now(l, lines, feeds_ok, now) for l in legs]
    sig = (by, tuple((s.get("st"), s.get("now"), s.get("nid"), s.get("wait")) for s in states), tuple(sorted((extra or {}).items())))
    kept = st.frags.get(sid)
    if kept and kept[0] == sig:
        return kept[1]
    doc = {"id": sid, "by": by, "at": _iso(created), "app": app, "app_label": wa.LABEL.get(app, app), "sports": sports,
           "legs": [{k: v for k, v in {**l, **s}.items() if k not in ("lock", "app")} for l, s in zip(legs, states)],
           "open": sum(s.get("st") not in ("started", "closed") and not s.get("wait") for s in states), **(extra or {})}
    text = json.dumps(doc, separators=(",", ":"), ensure_ascii=False, default=str)
    st.frags[sid] = (sig, text)
    return text


def _card(st, row, lines, feeds_ok, now, nameless=()):
    legs = st.legs.get(row["id"])
    if legs is None:
        legs = st.legs[row["id"]] = [dict(l, app=row["app"]) for l in json.loads(row["legs"])]
    c = _Card()
    c.id, c.member, c.app, c.sports, c.created = row["id"], row["member"], row["app"], row["sports"].split(","), row["created"]
    c.last_lock, c.state, c.likes, c.today = row["last_lock"], row["state"], row["likes"], row["today"]
    c.json = _wire(st, c.id, _by(row, nameless), c.created, c.app, c.sports, legs, lines, feeds_ok, now)
    return c


# ---------------------------------------------------------------------------------------------------------------- built by Prop Grader

def note_build(o, out):
    """workspace_api hands over each plain Auto-build answer it sends (options, (status, body)). Nothing is built here: the newest answer
    per app and set of sports is remembered, and its top slip can lead the tab while members have shared little. Answers shaped by one
    member's own filters are left alone. Never raises into Auto-build."""
    try:
        import gen_sports
        import slip_quality as sq
        import workspace_api as wa
        if (not enabled() or smoke_ns.active() or out[0] != 200 or o.get("exclude") or o.get("stats") or o.get("side", "any") != "any"
                or o.get("same_match") or o.get("lines") != gen_sports.lines_of(sq.LINE_RULE_DEFAULT) or o.get("awp_hs") != wa.AWP_HS_DEFAULT):
            return
        key, body = (o["platform"], tuple(o["sports"])), out[1]
        digest = hashlib.blake2b(body.encode() if isinstance(body, str) else body, digest_size=16).digest()
        with _BUILDS_LOCK:
            old = _BUILDS.get(key)
        top = None
        if not (old and old[1] == digest):
            top = [[(l.get("sport"), str(l.get("row_id")), l.get("side"), l.get("line")) for l in s.get("legs") or ()]
                   for s in (json.loads(body).get("slips") or [])[:BUILD_TOP]
                   if not any(gen_sports.is_newer(l.get("sport")) or l.get("board") for l in s.get("legs") or ())]     # Grader's own card keeps its sports (gen-1) and their live letters (gen-2)
        with _BUILDS_LOCK:
            if top is not None:
                _BUILDS[key] = [time.time(), digest, top]
            elif key not in _BUILDS:
                _BUILDS[key] = old
            _BUILDS.move_to_end(key)
            while len(_BUILDS) > 8:
                _BUILDS.popitem(last=False)
    except Exception:                               # noqa: BLE001 - Auto-build's answer never depends on this
        pass


def _builds():
    with _BUILDS_LOCK:
        return [(k, v) for k, v in reversed(_BUILDS.items()) if time.time() - v[0] < 86400]


def _ours(st, lines, feeds_ok, now):
    """The top slip of each remembered Auto-build answer whose every leg is still on the board at the same line, on Grader's side."""
    out = []
    for (app, _), kept in _builds():
        for picks in kept[2]:
            legs = []
            for sport, oid, side, line in picks:
                have = lines.get(sport)
                rec = _row(have[0], sport, app, oid) if have else None
                if rec is None or core.scout_side(rec) != side or (rec.get("offer") or {}).get("line") != line or _why_not(rec, side, now, generated=True):
                    break
                leg = _leg(rec, side)
                if not _whole(leg):
                    break
                legs.append(dict(leg, app=app))
            if len(legs) >= LEGS_MIN and len(legs) == len(picks):
                c = _Card()
                sports = list(dict.fromkeys(l["sport"] for l in legs))
                sid = "grader-" + hashlib.blake2b(json.dumps([app, [[l["id"], l["side"], l["line"], l.get("grade"), l.get("chance")] for l in legs]],
                                                             default=str).encode(), digest_size=6).hexdigest()
                c.id, c.member, c.app, c.sports, c.created, c.state, c.likes, c.today = sid, None, app, sports, kept[0], "", 0, 0
                c.last_lock = max(l["lock"] for l in legs)
                c.json = _wire(st, sid, "Prop Grader", kept[0], app, sports, legs, lines, feeds_ok, now, {"ours": True})
                out.append(c)
                break
    return out


def wants_build(now=None):
    """True when somebody read the tab lately and no remembered answer still has an open slip: the Auto-build warm thread may then build
    its default once (at most every OURS_RETRY seconds). A visit never builds."""
    now = now or time.time()
    if not enabled() or now - _OURS["read"] > 600 or not _OURS["missing"] or now - _OURS["tried"] < OURS_RETRY:
        return False
    _OURS["tried"] = now
    return True


# ---------------------------------------------------------------------------------------------------------------- the shared feed

def _build(srv, st):
    import distinct_api
    t0, now = time.perf_counter(), time.time()
    rows = _read(st, lambda con: con.execute(FEED_SQL + "WHERE s.state = '' AND s.last_lock > ? ORDER BY s.created DESC LIMIT ?",
                                             (now - 86400, now, FEED_MAX)).fetchall(), [])
    sports = {s for r in rows for s in r["sports"].split(",")} | {s for (_, ss), _ in _builds() for s in ss}
    lines = _lines(srv, st, sorted(sports), now)
    feeds_ok = distinct_api._feeds_ok({s: v[1] for s, v in lines.items()}, now)
    nameless = _nameless(st, now)
    cards = [_card(st, r, lines, feeds_ok, now, nameless) for r in rows]
    ours = _ours(st, lines, feeds_ok, now)
    feed = _Feed(now, cards, ours)
    keep = set(feed.by_id) | {c.id for c in ours}
    for d in (st.legs, st.frags):
        for k in [k for k in list(d) if k not in keep]:
            d.pop(k, None)
    with st.guard:
        for k in [k for k, c in st.fresh.items() if k in feed.by_id or now - c.created > 60]:
            del st.fresh[k]
    _OURS["missing"] = 0.0 if ours else (_OURS["missing"] or now)
    st.builds += 1
    st.build_ms = round((time.perf_counter() - t0) * 1000, 1)
    return feed


def _feed(srv, st):
    """The one copy every member reads: rebuilt at most every FEED_TTL seconds, by one request, while the others get the copy before it."""
    f, now = st.feed, time.time()
    if f and now - f.at < FEED_TTL:
        return f
    if not (st.build.acquire(blocking=False) if f and now - f.at < FEED_STALE else st.build.acquire(timeout=FEED_WAIT)):
        if f and now - f.born < FEED_KEEP:
            return f
        raise wstore.Busy()
    try:
        f = st.feed
        if f and time.time() - f.at < FEED_TTL:
            return f
        try:
            st.feed = _build(srv, st)
        except (sqlite3.Error, OSError):
            if not f or time.time() - f.born > FEED_KEEP:
                raise wstore.Busy()
            f.at = time.time()                      # the last copy stands and the next try is one FEED_TTL away
        return st.feed
    finally:
        st.build.release()


class _Mine:
    __slots__ = ("liked", "reported", "hidden", "own")


def _mine(st, member):
    """What only this member sees: one indexed read, kept MINE_TTL seconds and dropped by their own writes."""
    now = time.time()
    with st.guard:
        kept, ver = st.mine.get(member), st.ver.get(member, 0)
        if kept and now - kept[0] < MINE_TTL:
            st.mine.move_to_end(member)
            return kept[1]
    since = now - 14 * 86400

    def read(con):
        ids = lambda sql, *a: frozenset(r[0] for r in con.execute(sql, a))
        return (ids("SELECT slip FROM likes WHERE member = ? AND at > ? ORDER BY at DESC LIMIT 1000", member, since),
                ids("SELECT slip FROM reports WHERE member = ? AND at > ? ORDER BY at DESC LIMIT 1000", member, since),
                ids("SELECT author FROM hidden WHERE member = ?", member),
                con.execute("SELECT COUNT(*) FROM slips WHERE member = ? AND created > ?", (member, since)).fetchone()[0])
    m = _Mine()
    m.liked, m.reported, m.hidden, m.own = _read(st, read, (frozenset(), frozenset(), frozenset(), 0))
    with st.guard:
        if st.ver.get(member, 0) == ver:
            st.mine[member] = (now, m)
            while len(st.mine) > 4096:
                st.mine.popitem(last=False)
    return m


def _rows_now(srv, st, rows, as_shared=False):
    """Cards for rows outside the shared feed (a member's own, the owner's list, one opened link), with the same line checks.
    as_shared: with the name they were shared under, for the owner, who has to see what was reported."""
    import distinct_api
    now = time.time()
    lines = _lines(srv, st if st.path is not None else _state(),
                   sorted({s for r in rows for s in r["sports"].split(",") if r["last_lock"] > now}), now)
    feeds_ok = distinct_api._feeds_ok({s: v[1] for s, v in lines.items()}, now)
    nameless = () if as_shared else _nameless(st, now)
    return [_card(st, r, lines, feeds_ok, now, nameless) for r in rows]


# ---------------------------------------------------------------------------------------------------------------- GET

def _may_write(h, scratch):
    """Only normal members can publish or alter the public feed."""
    import reviewer_account
    s = h.member() or {}
    return (bool(s.get("user") and s.get("ok")) and not reviewer_account.is_user(s["user"])
            and not scratch and not smoke_ns.active() and not h.load_test())


def _demo_user(h, member, scratch):
    import workspace_api as wa
    s = h.member() or {}
    if (wa._demo_session(s) and s.get("ok") is True and s.get("reviewer") is True and s.get("billing_provider") == "demo"
            and not scratch and not h.load_test() and not smoke_ns.active() and member == wa.member_key("whop:" + s["user"])):
        return s["user"]


def _too_many(h, srv, bucket, member, limit):
    if srv.studio_rate_ok(member, None, bucket=_HITS[bucket], limit=limit):
        return False
    h.send(429, {"error": "limit", "message": "Too many requests. Try again in a minute."}, headers=dict(PRIVATE, **{"Retry-After": "20"}))
    return True


def _is_owner(h, scratch):
    return _may_write(h, scratch) and bool(h._sports_owner())


def _send(h, srv, st, body):
    import workspace_api as wa
    key = hashlib.blake2b(body, digest_size=16).digest()
    ent = st.answers.get(key)
    if ent is None:
        ent = wa._entry(body, None)
        st.answers.put(key, ent)
    return wa._send_private(h, srv, ent)


def get_slips(h, srv, q, member, scratch, name):
    """GET community-slips?sport=&app=&sort=new|liked&view=all|mine|review&n=&slip=<id of an opened link>"""
    import workspace_api as wa
    if not h.load_test() and _too_many(h, srv, "read", member, READS_MIN):
        return None
    sport, app, sort, view, link = (q.get(k) or "" for k in ("sport", "app", "sort", "view", "slip"))
    try:
        n = int(q.get("n") or PAGE)
    except ValueError:
        n = 0
    owner = _is_owner(h, scratch)
    # A sport no slip can hold is an empty view, not an error: the board's sport row names every league it knows
    if not re.fullmatch(r"[a-z0-9_]{0,24}", sport) or app not in ("",) + wa.BOOKS or sort not in ("", "new", "liked") or not 1 <= n <= PAGE_MAX \
            or view not in ("", "all", "mine", "review") or (view == "review" and not owner) or (link and not re.fullmatch(r"[a-z0-9]{4,24}", link)):
        return h.send(400, {"error": "bad_request"}, headers=PRIVATE)
    st, acc = _state(), wa.access(h, srv, q)
    demo = _demo_user(h, member, scratch)
    # Old clients still render a public Copy link control. Keep those clients on
    # the read-only public feed, with no private cards even when the user matches.
    requested = q.get("demo") == "private"
    if requested and not demo:
        return h.send(409, {"error": "account_changed"}, headers=PRIVATE)
    try:
        if requested:
            with _demo_state(member, demo) as private:
                body = _answer(srv, private, member, acc, False, True, sport, app, sort, view, n, link)
            st = private
        else:
            if not demo:
                _OURS["read"] = time.time()
            body = _answer(srv, st, member, acc, owner, _may_write(h, scratch), sport, app, sort, view, n, link)
    except (sqlite3.Error, OSError):
        raise wstore.Busy() from None
    return _send(h, srv, st, body)


def _answer(srv, st, member, acc, owner, can_write, sport, app, sort, view, n, link):
    demo = st.path is None
    public = _state() if demo else st
    feed, me = _feed(srv, public), _mine(st, member)
    now = time.time()

    def seen(c):
        return (c.id not in public.gone and c.last_lock > now and all(acc.get(s) for s in c.sports)
                and (c.member == member or (c.member not in me.hidden and c.id not in me.reported)))
    cards = [c for c in feed.cards if seen(c)]
    if demo:
        rows = st.demo.execute(FEED_SQL + "WHERE s.member = ? AND s.last_lock > ? AND s.state = '' ORDER BY s.created DESC LIMIT ?",
                               (now - 86400, member, now, OWN_MAX)).fetchall() if view != "mine" else []
        new = _rows_now(srv, st, rows)
    else:
        with st.guard:
            new = [c for c in st.fresh.values() if c.member == member and c.id not in feed.by_id]
    cards = sorted((c for c in new if seen(c)), key=lambda c: -c.created) + cards
    head = {"v": 1, "can_share": can_write, "own": me.own, "hidden": len(me.hidden), "reasons": REASONS,
            "have": {"sports": sorted({s for c in cards for s in c.sports}), "apps": sorted({c.app for c in cards})}}
    if demo:
        head["demo_private"] = True
    fits = lambda c: (not sport or sport in c.sports) and (not app or c.app == app)
    ours = None
    if view == "mine":                              # their own, started and hidden ones too: a member can always delete a slip
        rows = _read(st, lambda con: con.execute(FEED_SQL + "WHERE s.member = ? ORDER BY s.created DESC LIMIT ?",
                                                 (now - 86400, member, OWN_MAX)).fetchall(), [])
        cards = _rows_now(srv, st, rows)
        head["held"] = {r["id"]: r["state"] for r in rows if r["state"]}
    elif view == "review":
        rows = _read(st, lambda con: con.execute(
            FEED_SQL + "WHERE s.state <> '' OR EXISTS(SELECT 1 FROM reports r WHERE r.slip = s.id AND r.at > s.cleared) "
            "ORDER BY s.created DESC LIMIT ?", (now - 86400, REVIEW_MAX)).fetchall(), [])
        cards = _rows_now(srv, st, rows, as_shared=True)
        head["held"] = {r["id"]: r["state"] for r in rows if r["state"]}
        head["why"] = _read(st, lambda con: _why(con, [r["id"] for r in rows]), {})
    else:
        cards = [c for c in cards if fits(c)]
        if sort == "liked":
            cards.sort(key=lambda c: (-c.today - int(demo and c.id in me.liked), -c.created))
        if len(cards) < OURS_BELOW:
            ours = next((c for c in feed.ours if c.last_lock > now and fits(c) and all(acc.get(s) for s in c.sports)), None)
    stopped = _stopped(st) if owner else {}
    if owner:
        head["owner"] = True
        if view == "review":                        # by number: a member who deleted every slip can still be allowed again
            head["off"] = list(stopped.values())
        head["review"] = _read(st, lambda con: con.execute(
            "SELECT COUNT(*) FROM slips s WHERE s.state = 'reports' OR (s.state = '' AND EXISTS(SELECT 1 FROM reports r WHERE r.slip = s.id "
            "AND r.at > s.cleared))").fetchone()[0], 0)
    linked = None
    if link:
        linked = next((c for c in cards if c.id == link), None) or next((c for c in new if c.id == link), None)
        if linked is None and link not in me.reported:
            rows = _read(public, lambda con: con.execute(FEED_SQL + "WHERE s.id = ? AND s.state = ''", (now - 86400, link)).fetchall(), [])
            rows = [r for r in rows if r["member"] not in me.hidden and all(acc.get(s) for s in r["sports"].split(","))]
            linked = _rows_now(srv, public, rows)[0] if rows else None
    page = cards[:n]
    shown = page + ([linked] if linked is not None and linked not in page else [])
    head.update(total=len(cards), more=len(cards) > n,
                likes={c.id: c.likes + int(demo and c.id in me.liked) for c in shown if c.likes or (demo and c.id in me.liked)},
                liked=[c.id for c in shown if c.id in me.liked], mine=[c.id for c in shown if c.member == member],
                **({"stopped": [c.id for c in shown if c.member in stopped]} if owner else {}))
    text = json.dumps(head, separators=(",", ":"))
    return (text[:-1] + ',"ours":' + (ours.json if ours else "null") + (',"linked":' + (linked.json if linked else "null") if link else "")
            + ',"slips":[' + ",".join(c.json for c in page) + "]}").encode()


def _why(con, ids):
    out = {}
    for sid in ids:
        for r in con.execute("SELECT r.reason, COUNT(*) FROM reports r JOIN slips s ON s.id = r.slip WHERE r.slip = ? AND r.at > s.cleared "
                             "GROUP BY r.reason", (sid,)):
            out.setdefault(sid, {})[r[0]] = r[1]
    return out


# ---------------------------------------------------------------------------------------------------------------- POST

class _Ask:
    """One POST by one signed-in member."""
    __slots__ = ("h", "srv", "st", "member", "name", "acc", "owner")


def _left(con, member, now):
    """How many shares are left this hour and today, and when the next one opens if none is."""
    at = [r[0] for r in con.execute("SELECT at FROM shares WHERE member = ? AND at > ? ORDER BY at DESC", (member, now - 86400))]
    hour = [t for t in at if t > now - 3600]
    left = {"hour": max(0, SHARES_HOUR - len(hour)), "day": max(0, SHARES_DAY - len(at))}
    if not left["day"]:
        left["next"] = _iso(at[SHARES_DAY - 1] + 86400)
    elif not left["hour"]:
        left["next"] = _iso(hour[SHARES_HOUR - 1] + 3600)
    return left


def _preview_of(a, con, draft, now):
    _may_share(con, a)
    name, first = f"Member {_number(con, a.member)}", _shown_first(con, a, now)
    row = con.execute("SELECT id FROM slips WHERE member = ? AND same = ? AND state = '' AND last_lock > ? ORDER BY created DESC LIMIT 1",
                      (a.member, _same(a.member, draft), now)).fetchone()
    import workspace_api as wa
    legs = [{k: v for k, v in l.items() if k != "lock"} for l in draft["legs"]]
    return {"name": name, "first": first, "proof": _proof(draft, name, first), "left": _left(con, a.member, now),
            "shared": row["id"] if row else None,
            "slip": {"app": draft["app"], "app_label": wa.LABEL.get(draft["app"], draft["app"]), "sports": draft["sports"], "legs": legs}}


def _preview(a, d):
    draft = _draft(a.srv, a.acc, d.get("legs"))
    with _writer(a.st) as con:
        return dict(_preview_of(a, con, draft, time.time()), ok=True)


def _share(a, d):
    draft, now = _draft(a.srv, a.acc, d.get("legs")), time.time()
    with _writer(a.st) as con:                      # the number a preview shows is kept, whatever happens to the share after it
        fresh = _preview_of(a, con, draft, now)
    if d.get("proof") != fresh["proof"]:
        raise Refused(409, "Something on this slip changed. Check it again before you share.", "changed", preview=fresh)
    with _writer(a.st) as con:
        _may_share(con, a)
        same, first = _same(a.member, draft), _shown_first(con, a, now)
        row = con.execute("SELECT id, state FROM slips WHERE member = ? AND same = ? AND last_lock > ? ORDER BY created DESC LIMIT 1",
                          (a.member, same, now)).fetchone()
        away = row["state"] if row else (con.execute("SELECT state FROM kept_away WHERE member = ? AND same = ? AND last_lock > ?",
                                                     (a.member, same, now)).fetchone() or ("",))[0]
        if away:
            raise Refused(403, AWAY[away], "held")
        again = bool(row)
        if not again:
            left = _left(con, a.member, now)
            if not left["day"] or not left["hour"]:
                raise Refused(429, f"You have shared {SHARES_DAY} slips today." if not left["day"] else f"You have shared {SHARES_HOUR} slips in the past hour.",
                              "limit", next=left["next"])
            sid = "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(12))
            if a.st.path is None:
                sid = "demo-" + sid     # intentionally invalid for public links and public slip IDs
            con.execute("INSERT INTO slips(id, member, created, first_name, app, sports, last_lock, same, legs) VALUES(?,?,?,?,?,?,?,?,?)",
                        (sid, a.member, now, first if d.get("first") is True else None, draft["app"], ",".join(draft["sports"]),
                         max(l["lock"] for l in draft["legs"]), same, json.dumps(draft["legs"], separators=(",", ":"), ensure_ascii=False, default=str)))
            con.execute("INSERT INTO shares(member, at) VALUES(?,?)", (a.member, now))
            con.execute("DELETE FROM shares WHERE at < ?", (now - 2 * 86400,))
        else:
            sid = row["id"]
        saved = con.execute(FEED_SQL + "WHERE s.id = ?", (now - 86400, sid)).fetchone()
    card = _rows_now(a.srv, a.st, [saved])[0]
    with a.st.guard:
        a.st.fresh[sid] = card
    _changed(a.st, a.member)
    return {"ok": True, "again": again, "id": sid, "slip": json.loads(card.json)}


AWAY = {"reports": "This slip is hidden after reports and cannot be shared again.", "owner": "This slip was removed by the owner and cannot be shared again."}


_SLIP_ID = re.compile("[a-z0-9]{1,24}")            # as _share makes them; broken Unicode never reaches the database


def _slip(con, d, private=False):
    sid = d.get("slip")
    valid = isinstance(sid, str) and (re.fullmatch("demo-[a-z0-9]{12}", sid) if private else _SLIP_ID.fullmatch(sid))
    row = con.execute("SELECT id, member, state, cleared, same, last_lock FROM slips WHERE id = ?", (sid,)).fetchone() if valid else None
    if row is None:
        raise Refused(404, "This slip is no longer shared.", "gone")
    return row


def _reaction(a, con, d):
    """Read the public target without replicating it or writing through its connection."""
    if a.st.path is not None:
        return _slip(con, d)
    sid = d.get("slip")
    if isinstance(sid, str) and sid.startswith("demo-"):
        return _slip(con, d, private=True)
    public = _state()
    if isinstance(sid, str) and _SLIP_ID.fullmatch(sid) and sid not in public.gone:
        row = _read(public, lambda db: db.execute(
            "SELECT id, member, sports, state, cleared, (SELECT COUNT(*) FROM likes WHERE slip=s.id) AS likes "
            "FROM slips s WHERE id=? AND state='' AND last_lock>?", (sid, time.time())).fetchone(), None)
        if row and all(a.acc.get(s) for s in row["sports"].split(",")):
            return row
    raise Refused(404, "This slip is no longer shared.", "gone")


def _like(a, d):
    on, now = d.get("on") is not False, time.time()
    with _writer(a.st) as con:
        row = _reaction(a, con, d)
        if row["member"] == a.member:
            raise Refused(400, "This is your own slip.", "own")
        if row["state"]:
            raise Refused(404, "This slip is no longer shared.", "gone")
        if on:
            if con.execute("SELECT COUNT(*) FROM likes WHERE member = ? AND at > ?", (a.member, now - 3600)).fetchone()[0] >= LIKES_HOUR:
                raise Refused(429, "That is a lot of likes for one hour. Try again later.", "limit")
            con.execute("INSERT OR IGNORE INTO likes(slip, member, at) VALUES(?,?,?)", (row["id"], a.member, now))
        else:
            con.execute("DELETE FROM likes WHERE slip = ? AND member = ?", (row["id"], a.member))
        n, today = con.execute("SELECT COUNT(*), SUM(at > ?) FROM likes WHERE slip = ?", (now - 86400, row["id"])).fetchone()
    _changed(a.st, a.member)
    if a.st.path is None:
        return {"ok": True, "liked": on, "likes": n + row["likes"]}
    c = a.st.feed.by_id.get(row["id"]) if a.st.feed else None
    if c is not None:                               # the count moves in the kept copy: no rebuild for a like
        c.likes, c.today = n, today or 0
    return {"ok": True, "liked": on, "likes": n}


def _report(a, d):
    reason, now = d.get("reason"), time.time()
    if not isinstance(reason, str) or reason not in dict(REASONS):
        raise Refused(400, "Choose a reason.", "reason")
    with _writer(a.st) as con:
        row = _reaction(a, con, d)
        if row["member"] == a.member:
            raise Refused(400, "This is your own slip. You can delete it.", "own")
        if con.execute("SELECT COUNT(*) FROM reports WHERE member = ? AND at > ?", (a.member, now - 3600)).fetchone()[0] >= REPORTS_HOUR:
            raise Refused(429, "Too many reports in one hour. Try again later.", "limit")
        con.execute("INSERT OR IGNORE INTO reports(slip, member, reason, at) VALUES(?,?,?,?)", (row["id"], a.member, reason, now))
        n = con.execute("SELECT COUNT(*) FROM reports WHERE slip = ? AND at > ?", (row["id"], row["cleared"])).fetchone()[0]
        out = a.st.path is not None and not row["state"] and n >= REPORTS_HIDE
        if out:
            con.execute("UPDATE slips SET state = 'reports' WHERE id = ?", (row["id"],))
            _taken(con, row, now, True)
    if out:
        _leave(a.st, row["id"])
    _changed(a.st, a.member)
    return {"ok": True}


def _hide_member(a, d):
    now = time.time()
    with _writer(a.st) as con:
        row = _reaction(a, con, d)
        if row["member"] == a.member:
            raise Refused(400, "This is your own slip.", "own")
        if con.execute("SELECT COUNT(*) FROM hidden WHERE member = ? AND at > ?", (a.member, now - 3600)).fetchone()[0] >= HIDES_HOUR:
            raise Refused(429, "Too many members hidden in one hour. Try again later.", "limit")
        con.execute("INSERT OR IGNORE INTO hidden(member, author, at) VALUES(?,?,?)", (a.member, row["member"], now))
    _changed(a.st, a.member)
    return {"ok": True}


def _show_hidden(a, d):
    with _writer(a.st) as con:
        con.execute("DELETE FROM hidden WHERE member = ?", (a.member,))
    _changed(a.st, a.member)
    return {"ok": True}


def _delete(a, d):
    """The member's own slip, really deleted with its likes and reports (secure_delete overwrites the bytes). One that was hidden after
    reports or removed by the owner leaves its marker, so the same picks are not public again a tap later."""
    now = time.time()
    with _writer(a.st) as con:
        row = _slip(con, d, private=a.st.path is None)
        if row["member"] != a.member:
            raise Refused(403, "Only the member who shared a slip can delete it.", "not_yours")
        con.execute("DELETE FROM kept_away WHERE last_lock <= ?", (now,))
        if row["state"] and row["last_lock"] > now:
            con.execute("INSERT OR REPLACE INTO kept_away(member, same, state, last_lock) VALUES(?,?,?,?)",
                        (row["member"], row["same"], row["state"], row["last_lock"]))
        # when it was taken away stays with the member, without the id of the slip
        con.execute("INSERT OR REPLACE INTO taken(member, slip, at) SELECT member, '', MAX(at) FROM taken WHERE member = ? AND slip IN (?, '') GROUP BY member",
                    (row["member"], row["id"]))
        for sql in ("DELETE FROM likes WHERE slip = ?", "DELETE FROM reports WHERE slip = ?", "DELETE FROM slips WHERE id = ?", "DELETE FROM taken WHERE slip = ?"):
            con.execute(sql, (row["id"],))
    a.st.legs.pop(row["id"], None)
    a.st.frags.pop(row["id"], None)
    _leave(a.st, row["id"])
    _changed(a.st, a.member)
    return {"ok": True}


def _owner_state(state):
    def act(a, d):
        if not a.owner:
            raise Refused(403, "Only the owner can do this.", "forbidden")
        now = time.time()
        with _writer(a.st) as con:
            row = _slip(con, d)
            con.execute("UPDATE slips SET state = ?, cleared = ? WHERE id = ?", (state, now, row["id"]))
            _taken(con, row, now, bool(state) and row["member"] != a.member)      # the owner's own slip says nothing about the owner's name
        if state:
            _leave(a.st, row["id"])
        else:                                       # looked at: the reports so far no longer count, three new ones would
            with a.st.guard:
                a.st.gone.pop(row["id"], None)
        return {"ok": True}
    return act


def _sharing(on):
    """The owner stops the author of a slip from sharing, or allows it again. Slips already here stay; each can be removed. Allowing also
    takes the member's number, because a member who deleted every slip leaves none to open."""
    def act(a, d):
        if not a.owner:
            raise Refused(403, "Only the owner can do this.", "forbidden")
        n = d.get("number") if on else None
        with _writer(a.st) as con:
            if "slip" in d or not on:
                row = _slip(con, d)
            else:
                row = con.execute("SELECT member FROM people WHERE number = ?", (n,)).fetchone() if type(n) is int and 0 < n < 10 ** 9 else None
            if row is None:
                raise Refused(404, "This member was not found.", "gone")
            if on:
                con.execute("DELETE FROM stopped WHERE member = ?", (row["member"],))
            elif row["member"] == a.member:
                raise Refused(400, "This is your own slip.", "own")
            else:
                con.execute("INSERT OR IGNORE INTO stopped(member, at) VALUES(?,?)", (row["member"], time.time()))
        return {"ok": True}
    return act


ACTIONS = {"preview": _preview, "share": _share, "like": _like, "report": _report, "hide_member": _hide_member, "show_hidden": _show_hidden,
           "delete": _delete, "remove": _owner_state("owner"), "restore": _owner_state(""), "stop": _sharing(False), "allow": _sharing(True)}


def post_slips(h, srv, q, member, scratch, name, n):
    """POST community-slips {"action": ..., ...}. The body is read before any answer, so a kept-alive connection stays in step."""
    import reviews
    import workspace_api as wa
    if n > BODY_MAX:
        return reviews._refuse(h, 413, {"error": "too_large", "message": "This request is too large."})
    d = wa._read_json(h, srv, n)
    if not reviews.same_origin(h):
        return h.send(403, {"error": "cross_origin"}, headers=PRIVATE)
    if h.headers.get_content_type() != "application/json":
        return h.send(415, {"error": "json_only"}, headers=PRIVATE)
    fn = ACTIONS.get(d["action"]) if d and isinstance(d.get("action"), str) else None
    if fn is None:
        return h.send(400, {"error": "bad_request", "message": "This request could not be read."}, headers=PRIVATE)
    demo = _demo_user(h, member, scratch)
    if demo:
        if d["action"] not in ("preview", "share", "like", "report", "hide_member", "show_hidden", "delete"):
            return h.send(403, {"error": "read_only"}, headers=PRIVATE)
    elif not _may_write(h, scratch):
        return h.send(403, {"error": "read_only", "message": "This session can look at Community but cannot share or react."}, headers=PRIVATE)
    if bool(demo) != (d.get("demo_private") is True):
        return h.send(409, {"error": "account_changed", "message": "Refresh Community before trying again."}, headers=PRIVATE)
    if _too_many(h, srv, "post", member, POSTS_MIN):
        return None
    a = _Ask()
    a.h, a.srv, a.member, a.acc, a.owner = h, srv, member, wa.access(h, srv, q), _is_owner(h, scratch)
    a.name = (h.member() or {}).get("first")         # not `name`: that one is the Whop username
    try:
        if demo:
            a.name, a.owner = None, False
            with _demo_state(member, demo) as private:
                a.st = private
                out = dict(fn(a, d), demo_private=True)
        else:
            a.st = _state()
            out = fn(a, d)
    except Refused as e:
        return h.send(e.status, e.body, headers=dict(PRIVATE, **({"Retry-After": "3"} if e.status == 503 else {})))
    except (sqlite3.Error, OSError):
        return h.send(503, {"error": "storage", "message": "Community could not save that just now. Try again."}, headers=dict(PRIVATE, **{"Retry-After": "3"}))
    return h.send(200, out, headers=PRIVATE)


# ---------------------------------------------------------------------------------------------------------------- admin

def admin():
    """/admin/community.json: counts and the slips members reported or that are hidden. No member key, no totals per member."""
    st, now = _state(), time.time()

    def read(con):
        one = lambda sql, *a: con.execute(sql, a).fetchone()[0]
        rows = con.execute(FEED_SQL + "WHERE s.state <> '' OR EXISTS(SELECT 1 FROM reports r WHERE r.slip = s.id AND r.at > s.cleared) "
                           "ORDER BY s.created DESC LIMIT ?", (now - 86400, REVIEW_MAX)).fetchall()
        why = _why(con, [r["id"] for r in rows])
        return {"slips": one("SELECT COUNT(*) FROM slips"), "open": one("SELECT COUNT(*) FROM slips WHERE state = '' AND last_lock > ?", now),
                "hidden_by_reports": one("SELECT COUNT(*) FROM slips WHERE state = 'reports'"), "removed": one("SELECT COUNT(*) FROM slips WHERE state = 'owner'"),
                "past_day": {"slips": one("SELECT COUNT(*) FROM slips WHERE created > ?", now - 86400), "likes": one("SELECT COUNT(*) FROM likes WHERE at > ?", now - 86400),
                             "reports": one("SELECT COUNT(*) FROM reports WHERE at > ?", now - 86400)},
                "reported": [{"id": r["id"], "by": _by(r), "at": _iso(r["created"]), "app": r["app"], "state": r["state"] or "shown", "reasons": why.get(r["id"], {}),
                              "legs": [f"{l['player']} {core.SIDE[l['side']]} {core.line_txt(l['line'])} {l.get('stat_label', '')}".strip()
                                       for l in json.loads(r["legs"])]} for r in rows]}
    out = _read(st, read, {"slips": 0, "open": 0, "hidden_by_reports": 0, "removed": 0, "past_day": {"slips": 0, "likes": 0, "reports": 0}, "reported": []})
    f = st.feed
    return dict(out, on=enabled(), reasons=dict(REASONS), feed={"rebuilds": st.builds, "last_ms": st.build_ms, "age_s": round(now - f.at, 1) if f else None,
                                                                "cards": len(f.cards) if f else 0, "built_by_grader": len(f.ours) if f else 0})
