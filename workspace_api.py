"""Research workspace API, /preview/workspace/api/*: all four sports from saved grades through tracking and settlement.

Reads saved grades and offers; never grades, logs a forecast or touches picks.db (workspace_store.py owns workspace.db). The
server runs as `python server.py`, so this module never imports server (that would load a second copy): the handler passes its
own module in as `srv`. Imported on the first allowed request; with the preview off, no thread or database file exists.

CS2 lives here. LoL is workspace_lol.py and NBA and NFL are workspace_sports.py: neither imports its sport, and each sport keeps its
own board snapshot, so one sport going down never touches another. A member sees LoL and NBA/NFL exactly when the site's own gates
let them see those pages (access).

For 700 members at once: one board snapshot every 5 s over server.graded_board's single flight, shared by /board and every
check; identical bytes keep the old object, so nothing is compressed twice. Forecast lookups, history and /line are shared per
line with bounded read slots. /mine and /state live in their own byte-bounded cache, never in server._RESULTS and never through
server.encoded (its lock table is for a small fixed set of keys). That cache holds one entry per member and kind, checked against
the revision in memory, so a hit reads no database and no member can push another's entry out with invented keys; only the
newest /mine page is kept, and a read that reaches the database counts against a per-member limit.

A leg is rebuilt from the snapshot on every check: client fields are compared, never trusted."""
import functools
import gzip
import hashlib
import json
from offer_contracts import android_member
import research_trends
import os
import re
import sys
import threading
import time
import zlib
from collections import OrderedDict, deque
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import background_turn
import board_parity
import cs2_personal
import every_track
import gen_sports
import grade_every
import offer_sizing
import payout_modifiers
import smoke_ns
import letter_containment as lc
import offer_sides
import slip_quality as sq
import units_all
import workspace_build_modes as build_modes
import workspace_h2h
import workspace_rules as rules
import workspace_store as wstore

SPORTS = ("cs2", "lol", "nba", "nfl")
READ_SPORTS = SPORTS + ("soccer", "tennis", "dota")
# owner 2026-11-26 "add soccer & tennis to the auto builder": the sports a slip leg can be (recheck, track, settle, Auto-build, adder).
# SPORTS stays the list every other route reads (book lines, results, grade review).
SLIP_SPORTS = SPORTS + ("soccer", "tennis", "dota")     # dota: owner 2026-12-11 "Wire into it" (lettered / Lean legs only)
# ns-member-1: the hidden new sports (workspace_newsports). READ_SPORTS / SLIP_SPORTS stay the released list; a new sport joins the
# reads / slip legs below only while its own SCOUT_NEWSPORT_MEMBER_<SPORT> switch is on (env only, no I/O when every switch is off).
NEW_SPORTS = ("wnba", "cbb", "cfb", "mlb", "nhl", "valorant", "cod")


def _new_on():
    if not any(os.environ.get("SCOUT_NEWSPORT_MEMBER_" + s.upper()) for s in NEW_SPORTS):
        return ()
    import workspace_newsports
    return workspace_newsports.enabled()


def read_sports():
    return READ_SPORTS + _new_on()


def slip_sports():
    return SLIP_SPORTS + _new_on()


def gen_sports_list():
    """gen-1: the sports the slip generator reads now: the released ones and every newer one whose member switch is on."""
    return SLIP_SPORTS + (_new_on() if gen_sports.on() else ())
LEAGUES = ("nba", "nfl")
BOOKS = ("underdog", "prizepicks")
SCOPE = {"1": ("map1", "Map 1"), "12": ("maps12", "Maps 1-2"), "123": ("maps13", "Maps 1-3")}
STAT = {"kills": "Kills", "hs": "Headshots"}
STAT_COL = {"kills": "kills", "hs": "headshots"}
SIDE_WORD = {"over": "Over", "under": "Under"}
LABEL = {"underdog": "Underdog", "prizepicks": "PrizePicks"}
OWNER_ID = "wm-owner-admin-token"
TOKEN_PAGES = ("/preview/workspace", "/", "/index.html", "/lol", "/sports", "/sports/", "/sports/results")     # the pages that call this API
CHECK_TTL_S = 300
MAX_LEGS = 8
STATE_MAX = 16 * 1024
LEG_PAGE = 120                          # workspace_sports.SETTLE_PAGE: what one settler pass can read from the sports API
WATCH_MAX = 100
STATE_MAX_DEPTH = 12
LINE_MAX = 100000
RECHECK_PER_MIN, TRACK_PER_MIN, STATE_PER_MIN, MINE_PER_MIN = 40, 20, 30, 40
MINE_PAGE = 50
FORECAST_MAX_GAP = 0.01                 # picklog._unchanged skips a new row when the chance moved less than this
DISPLAY_MAX_GAP = 5e-4
FORECAST_TTL, PENDING_TTL = 20, 2
PENDING_WINDOW_S = 180                  # a line graded this recently and not in the pick log yet is still being written
SNAP_MAX_AGE_S = 30                     # a snapshot this old means the rebuild keeps failing: nothing is tracked on it
LINE_TTL, HISTORY_TTL = 15, 600
LINE_BUSY_TTL = 2                       # ct-1204: a card doc built with no history slot free
CONTEXT_KEYS = (("maps_played", "Maps in sample"), ("rating", "Rating"), ("kpr", "Kills per round"),
                ("kpr_last5", "Kills per round, last 10 matches, Maps 1-2"), ("adr", "Damage per round"), ("kast", "KAST"), ("hs_pct", "Headshot rate"),
                ("days_since_last_map", "Days since last map"), ("recent_avg", "Recent average, Maps 1-2"), ("recent_median", "Recent median, Maps 1-2"),
                ("recent_n", "Recent matches, Maps 1-2"))

_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_LEG_ID_RE = re.compile(r"^[^\x00-\x1f]{1,300}$")
_BEFORE_RE = re.compile(r"^[0-9T:.+\-Z]{10,40}$")
_HLTV_SLUG_RE = re.compile(r"hltv-(\d+)")
_FC_SLOTS = threading.BoundedSemaphore(8)
_HIST_SLOTS = threading.BoundedSemaphore(3)
# ct-1204 (card speed): how long each step of a CS2 card doc took when it was built (not served from the 15 s cache). Memory only,
# the last LINE_TIMES_MAX builds; /admin/line_timing.json reports them. Display/diagnostics only: nothing reads it back.
LINE_TIMES_MAX = 400
_LINE_TIMES = __import__("collections").deque(maxlen=LINE_TIMES_MAX)
_LINE_TL = threading.local()                   # this thread's last build record (the encode step is added to its own build)


class _Steps:
    """Step timer for one card build: s.mark("name") closes the step that ran since the last mark."""
    __slots__ = ("t0", "last", "steps")

    def __init__(self):
        self.t0 = self.last = time.perf_counter()
        self.steps = []
        _LINE_TL.hist_busy, _LINE_TL.hist_wait_ms, _LINE_TL.hist_read_ms = False, None, None
        _LINE_TL.fc_busy = False

    def mark(self, name):
        now = time.perf_counter()
        self.steps.append((name, round((now - self.last) * 1000, 1)))
        self.last = now

    def done(self, sport):
        try:
            rec = {"at": round(time.time(), 1), "sport": sport, "total_ms": round((time.perf_counter() - self.t0) * 1000, 1),
                   "steps": self.steps, "thread_n": threading.active_count(),
                   # history: "read" = this build read the HLTV year (slot wait + read ms), "busy" = no slot within 0.5 s,
                   # "cache" = served from the shared year (or another member's read in flight)
                   "history": ("busy" if getattr(_LINE_TL, "hist_busy", False) else
                               "read" if getattr(_LINE_TL, "hist_read_ms", None) is not None else "cache"),
                   "hist_wait_ms": getattr(_LINE_TL, "hist_wait_ms", None), "hist_read_ms": getattr(_LINE_TL, "hist_read_ms", None)}
            _LINE_TL.rec = rec
            _LINE_TIMES.append(rec)
        except Exception:                              # noqa: BLE001 - diagnostics never break a card
            pass


def line_timing():
    """/admin/line_timing.json: per-step p50 / p90 / max (ms) of the recent CS2 card builds, plus the slowest 15 builds."""
    rows = list(_LINE_TIMES)
    def pct(v, q):
        v = sorted(v)
        return v[min(len(v) - 1, int(q * len(v)))] if v else None
    steps = {}
    for r in rows:
        for name, ms in r["steps"]:
            steps.setdefault(name, []).append(ms)
    tot = [r["total_ms"] for r in rows]
    by_hist = {}
    for r in rows:
        by_hist.setdefault(r.get("history") or "cache", []).append(r["total_ms"])
    return {"n": len(rows), "total": {"p50": pct(tot, .5), "p90": pct(tot, .9), "max": max(tot) if tot else None},
            "by_history": {k: {"n": len(v), "p50": pct(v, .5), "p90": pct(v, .9)} for k, v in by_hist.items()},
            "steps": {k: {"n": len(v), "p50": pct(v, .5), "p90": pct(v, .9), "max": max(v)} for k, v in steps.items()},
            "slowest": sorted(rows, key=lambda r: -r["total_ms"])[:15], "card_warm": dict(CARD_WARM, on=card_warm_on(), cards_ready=__import__("card_ready").stats())}
_HITS = {"recheck": {}, "track": {}, "state": {}, "mine": {}, "genie": {}, "genie_ai": {}, "genie_ask": {}, "generate": {}, "build_games": {}, "advice": {}, "report": {}, "review_ask": {}, "notify": {}}
_ST = {"store": None, "test_store": None}
_ST_LOCK = threading.Lock()
_SNAP = {"at": 0.0, "body": None, "index": {}, "props": {}, "last": {}, "doc": None, "gen": 0, "feeds": {}}
HITS_TTL, HITS_FILL_TTL, HITS_BUDGET_S = 60, 20, 1.0
_HITS_DOC = {"body": None, "at": 0.0, "ttl": HITS_TTL, "lock": threading.Lock()}


class Lru:
    """Newest-kept cache bounded by entries and by bytes. An entry is (bytes, gzipped, etag, revision)."""

    def __init__(self, n=4096, cap=16 * 1024 * 1024):
        self.n, self.cap, self.size, self.d, self.lock = n, cap, 0, OrderedDict(), threading.Lock()

    def get(self, k):
        with self.lock:
            v = self.d.get(k)
            if v is not None:
                self.d.move_to_end(k)
            return v

    def put(self, k, v):
        with self.lock:
            old = self.d.pop(k, None)
            if old is not None:
                self.size -= len(old[0])
            self.d[k] = v
            self.size += len(v[0])
            while self.d and (len(self.d) > self.n or self.size > self.cap):
                _, o = self.d.popitem(last=False)
                self.size -= len(o[0])

    def clear(self):
        with self.lock:
            self.d.clear()
            self.size = 0

    def drop(self, pred):
        """Forget every entry whose key matches pred. -> how many."""
        with self.lock:
            gone = [k for k in self.d if pred(k)]
            for k in gone:
                self.size -= len(self.d.pop(k)[0])
            return len(gone)


_PRIVATE = Lru()


def data_dir():
    import picklog
    return Path(os.environ.get("CS2_DATA_DIR") or Path(picklog.DB).parent)


def _sources():
    """One reader per sport for the settler: each answers from that sport's own settled results. A pass with no request seen yet
    has no server module to read through, so it reads nothing."""
    def lol(rows):
        import workspace_lol
        return workspace_lol.settle(_ST["srv"], rows) if _ST.get("srv") else {}

    def league(lg):
        def read(rows):
            import workspace_sports
            return workspace_sports.settle(_ST["srv"], lg, rows) if _ST.get("srv") and _ST.get("sports") else {}
        read.page = LEG_PAGE
        return read
    def expansion(sport):
        def read(rows):
            import workspace_expansion
            return workspace_expansion.settle(_ST["srv"], sport, rows) if _ST.get("srv") and _ST.get("sports") else {}
        read.page = LEG_PAGE
        return read
    def dota(rows):
        import workspace_dota
        return workspace_dota.settle(rows)
    dota.page = LEG_PAGE

    def newsport(sport):
        # ns-member-1: tracked new-sport legs keep settling whatever the member switch says (append-only receipts, sports service)
        def read(rows):
            import workspace_newsports
            return workspace_newsports.settle(_ST["srv"], sport, rows) if _ST.get("srv") else {}
        read.page = LEG_PAGE
        return read
    read = {"lol": lol, "nba": league("nba"), "nfl": league("nfl"), "soccer": expansion("soccer"), "tennis": expansion("tennis"), "dota": dota,
            **{s: newsport(s) for s in NEW_SPORTS}}
    # et-1: picks whose result is a box score value are read there; every other reference goes to its own reader as before
    return {s: every_track.reader(s, r, lambda: _ST.get("srv")) if s in every_track.BOX_SPORTS else r for s, r in read.items()}


def test_store_path():
    """The smoke-test namespace's own workspace database (smoke_ns): never the members' file."""
    return data_dir() / smoke_ns.DIR / "workspace.db"


def _test_store():
    """The smoke-test namespace's store: its own file, its own writer, no settler (its receipts stay as tracked)."""
    path = test_store_path()
    with _ST_LOCK:
        s = _ST["test_store"]
        if s is None or s.path != path:
            if s is not None:
                s.close()
            s = _ST["test_store"] = wstore.Store(path)
    return s


TEST_MEMBER_PREFIX = "wt-"


def test_counts():
    """{"files": [...], "rows": {table: n}} of the smoke-test namespace's workspace database. Read-only; nothing is created."""
    from sqlite_ro import ro_connect
    path = test_store_path()
    files = [p.name for p in (path, Path(str(path) + "-wal"), Path(str(path) + "-shm")) if p.exists()]
    rows = {}
    if path.exists():
        con = ro_connect(path, timeout=5)
        try:
            for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name").fetchall():
                rows[t] = con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
        finally:
            con.close()
    return {"path": str(path), "files": files, "rows": rows}


def purge_test():
    """Delete the smoke-test namespace's workspace database (closed first) and every cached page of a test member.
    The members' workspace.db is never opened. -> the file names removed."""
    with _ST_LOCK:
        s, _ST["test_store"] = _ST["test_store"], None
        if s is not None:
            s.close()
    _PRIVATE.drop(lambda k: isinstance(k, tuple) and isinstance(k[0], str) and k[0].startswith(TEST_MEMBER_PREFIX))
    path, removed = test_store_path(), []
    for p in (path, Path(str(path) + "-wal"), Path(str(path) + "-shm")):
        try:
            p.unlink()
            removed.append("workspace/" + p.name)
        except FileNotFoundError:
            pass
    return removed


def store():
    """The one store, opened on the first allowed request; its writer and settle threads start here and nowhere else.
    A request in the smoke-test namespace gets that namespace's own store instead."""
    if smoke_ns.active():
        return _test_store()
    path = data_dir() / "workspace.db"
    s = _ST["store"]
    if s is None or s.path != path:
        with _ST_LOCK:
            s = _ST["store"]
            if s is None or s.path != path:
                if s is not None:
                    s.close()
                s = _ST["store"] = wstore.Store(path)
                s.sources = _sources()
                s.start_settler()
    return s


def reset():
    """Tests: forget the store and every cache."""
    with _ST_LOCK:
        for k in ("store", "test_store"):
            if _ST.get(k) is not None:
                _ST[k].close()
            _ST[k] = None
        _ST["srv"] = None
        _ST["sports"] = False
    if "board_first" in sys.modules:
        sys.modules["board_first"].reset()
    _PRIVATE.clear()
    _SNAP.pop("publication_watch", None)
    _SNAP.update(at=0.0, body=None, hold_rev=0, held_stats=0, index={}, props={}, research_cards={}, personal=frozenset(), last={}, doc=None, gen=0, feeds={})
    _HITS_DOC.update(body=None, at=0.0, ttl=HITS_TTL, key=None, cursor=0, rows={}, sigs={}, open=None, built_for=None, published=None)
    _hits_reset()
    t = _LAG_RUN[0]
    if t is not None and t is not threading.current_thread():
        t.join(20)                                    # tests: a pool in the making never lands in the next test
    with _LAG_LOCK:
        for ev in _LAG_FLIGHT.values():
            ev.set()
        _LAG_FLIGHT.clear()
        _LAG_DUE.clear()
        _LAG_HAND.clear()
    _LAG.clear()
    _LAG_WANT.clear()
    LAG_STATS.update(served=0, made=0, errors=0, waited=0, dropped=0, renewed=0, last={})
    _SLIP_POOL.clear()
    _SLIP_RESERVE.clear()
    _LAST_BANDS.clear()
    build_modes._KEPT.clear()
    POOL_TIMES.clear()
    GEN_STOPS.clear()
    _POOLS_DUE.clear()
    _TABLE_READS.update(failed=(), at=0.0, times={})
    AUTOBUILD_WARM.update(boot_done=False, boot_s=None, boot_stages=None, refreshes=0, last_refresh_s=None, last_at=None, fail_streak=0,
                          errors=0, tried_at=0.0)
    _BOOK_LINES_GOOD.clear()
    _LINE_TYPE_CACHE.clear()
    for d in _HITS.values():
        d.clear()
    for name in ("workspace_lol", "workspace_sports", "workspace_expansion", "workspace_dota", "workspace_genie", "genie_ai", "workspace_books", "review_ask", "workspace_newsports", "card_ready",
                 "workspace_ready", "league_ready", "grade_every", "community_slips"):       # these serve a kept board while the next one is made
        mod = sys.modules.get(name)
        if mod is not None:
            mod.reset()


# ---------------------------------------------------------------------------------------------------------------- identity

def member_key(sid):
    return "wm-" + hashlib.sha256(("workspace|" + str(sid)).encode("utf-8")).hexdigest()[:24]


def _demo_session(session):
    """Use the authenticated member, never a query, name, user agent or request header."""
    if not session:
        return False
    import reviewer_account
    return reviewer_account.is_user(session.get("user"))


def _demo(h):
    return _demo_session(getattr(h, "member", lambda: None)())


def access(h, srv, q):
    """Which sports this member sees: the same gates as the /lol page and the sports token. CS2 is every member of this page."""
    owner = not _demo(h) and bool(_token_in_use(h, q) or h._sports_owner())
    import workspace_sports
    league = workspace_sports.on(h, q, owner)
    if league:
        _ST["sports"] = True                    # the settler reads the sports API only once a member has been let in to it
    return {"cs2": True, "lol": bool(srv.lol_public() or owner), "nba": league, "nfl": league, **({"dota": True} if os.getenv("SCOUT_DOTA_ENABLED") == "1" else {}),
            **{s: league for s in ('soccer', 'tennis') if os.getenv(f'SCOUT_{s.upper()}_ENABLED') == '1'},
            **{s: league for s in _new_on()}}       # ns-member-1: as soccer / tennis, behind each sport's own switch


def _token_in_use(h, q):
    token = q.get("token")
    ref = urlparse(h.headers.get("Referer") or "")
    if not token and ref.path in TOKEN_PAGES:
        token = (parse_qs(ref.query).get("token") or [None])[0]
    return h.authed(token)


def identity(h, q):
    """(hashed member id, scratch, display name). The raw Whop id never reaches the database. An admin token with no session is
    one fixed owner whose rows carry scratch=1. The smoke-test namespace (smoke_ns) comes first: its own member key, whatever
    session cookie the request also carries, so a test never writes under a real member."""
    if smoke_ns.active():
        return TEST_MEMBER_PREFIX + hashlib.sha256(("workspace-test|" + smoke_ns.member()).encode("utf-8")).hexdigest()[:24], False, "Test member"
    sess = h.member()
    if sess and (_demo_session(sess) or sess.get("reviewer") or sess.get("billing_provider") == "demo"):
        # A malformed demo session must never fall through to an owner, load-test or anonymous identity.
        if not (_demo_session(sess) and sess.get("reviewer") is True and sess.get("ok") is True
                and sess.get("billing_provider") == "demo" and h.studio_member() == "whop:" + sess["user"]):
            return None, False, None
        return member_key("whop:" + sess["user"]), False, sess.get("name") or "Member"
    if sess and sess.get("user") and sess.get("ok"):
        return member_key(h.studio_member()), False, sess.get("name") or "Member"
    if h.load_test():
        return member_key(h.studio_member()), False, "Load test"
    if _token_in_use(h, q):
        return OWNER_ID, True, "Owner"
    sid = h.studio_member()
    return (member_key(sid), False, "Member") if sid else (None, False, None)


# ---------------------------------------------------------------------------------------------------------------- rows

def _iso(t):
    if t in (None, "", 0):
        return None
    if isinstance(t, (int, float)):
        return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")
    return str(t)


def _new_at(x):
    """When the app first showed this line, only while that is less than an hour ago ("New in the last hour" in CS2 match research)."""
    try:
        t = datetime.fromisoformat(str(_iso(x.get("first_seen"))).replace("Z", "+00:00"))
        t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None
    return t.isoformat(timespec="seconds") if 0 <= (datetime.now(timezone.utc) - t).total_seconds() < 3600 else None


def _book(x):
    return x.get("book") or "underdog"


def line_type_of(x):
    if _book(x) == "prizepicks" and x.get("odds_type") in ("goblin", "demon"):
        return x["odds_type"]
    return "standard"


def offer_rev(x):
    """The identity of what the platform offers on this row now: anything the member could see change changes it."""
    fields = [_book(x), x.get("id"), x.get("line"), line_type_of(x), x.get("higher"), x.get("lower"), x.get("mod_higher"), x.get("mod_lower"),
              _offered(x, "over"), _offered(x, "under"), x.get("start")]
    return "d-" + hashlib.sha256(json.dumps(fields, default=str).encode()).hexdigest()[:16]


def _offered(x, side):
    k = side + "_available"
    if k in x:
        return bool(x[k])
    return x.get("higher" if side == "over" else "lower") is not None


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def _slug_of(x):
    return x.get("settle_slug") or x.get("match_slug")


def event_id(x):
    """One match under any slug, by server.same_match's rule: the row's canonical id, or the id an HLTV fallback slug names."""
    if x.get("match_id"):
        return str(x["match_id"]), "canonical"
    slug = _slug_of(x)
    m = _HLTV_SLUG_RE.fullmatch(str(slug or ""))
    if m:
        return f"hltv:{m.group(1)}", "canonical"
    if slug:
        return str(slug), "derived"
    return "row-" + hashlib.sha256(f"{x.get('matchup')}|{x.get('start')}".encode()).hexdigest()[:12], "derived"


def read_rev(x):
    """The identity of Grader's read as the slip shows it: side, chance and letter. Stake is left out: the same-match cap moves it
    whenever another row in the group changes, and the slip does not show it."""
    fields = [_side(x), x.get("p"), _shown_grade(x)]
    return "r-" + hashlib.sha256(json.dumps(fields, default=str).encode()).hexdigest()[:16]


GA_MARK = "ga-1"                                  # = gradecore.open_grades.MARK
GA_STAKE_TEXT = "No stake on this grade."         # = workspace_sports.GA_STAKE_TEXT


def _shown_grade(x):
    """The letter the member sees on this row: none while CS2 letters are held (letter_containment lc-1, display only) - the
    read's identity then carries no letter either, so the hash never encodes a held letter."""
    if x.get("side") and x.get("state") != "SCOUT" and lc.contained("cs2", x.get("prop")):
        return "held"
    return x.get("model_grade") or x.get("grade")


def _sel_opened(x):
    """ga-1 (gradecore/open_grades CS2_SEL1_OPEN, owner 2026-12-21, LETTERS ONLY): True when this row's letter is held ONLY by
    sel-1 (letter_containment.SEL_STATS, CS2 kills) and the gate is open - the card shows the letter and chance at 0U, never a
    leg, rating, EV, POTD or staked pick (every other lc.contained reader still holds it). Containment of the whole sport or
    the stat by the calibration file / owner switch is never opened."""
    return bool(x.get("side") and x.get("state") != "SCOUT" and lc.sel_opened("cs2", x.get("prop")))


def _nick(x):
    return x.get("nick") or x.get("player") or ""


def _side(x):
    return {"More": "over", "Less": "under"}.get(x.get("side"))


def _teams(x):
    a, b = x.get("team_name") or x.get("team"), x.get("opp_name") or x.get("opponent")
    return sorted([str(a or ""), str(b or "")], key=str.lower)


# N11 (site audit 2026-11-06): the board search finds a team by its other exact spellings: the book's own name for the row's team and
# opponent (the board shows BO3.gg / HLTV's name when it has one), and the maintained aliases (team_aliases.json and
# comparison.VERIFIED_TEAM_ALIASES, each pair with its proof). Whole names only, compared after the matchid normalisation (case, accents,
# punctuation): never a substring or a guess, so an academy's name never joins its main team. Search text only: no identity, link,
# grade or settlement reads it. The alias file is re-read when it changes (checked at most once a minute).
_TEAM_AKA = {"sig": None, "map": {}, "checked": 0.0}


def _akey(s):
    import unicodedata
    s = unicodedata.normalize("NFKD", str(s or ""))
    return re.sub(r"[^a-z0-9]", "", "".join(c for c in s if not unicodedata.combining(c)).lower())


def _team_aka_map():
    now = time.time()
    if _TEAM_AKA["sig"] is not None and now - _TEAM_AKA["checked"] < 60:
        return _TEAM_AKA["map"]
    _TEAM_AKA["checked"] = now
    path = Path(__file__).resolve().parent / "team_aliases.json"
    try:
        sig = path.stat().st_mtime_ns
    except OSError:
        sig = 0
    if sig == _TEAM_AKA["sig"]:
        return _TEAM_AKA["map"]
    pairs = []
    try:
        pairs += [(e["name"], e["hltv_name"]) for e in json.loads(path.read_text(encoding="utf-8")).get("aliases", [])
                  if isinstance(e, dict) and e.get("name") and e.get("hltv_name")]
    except Exception:
        pass
    try:
        import comparison
        pairs += [(a, b) for a, b, _proof in comparison.VERIFIED_TEAM_ALIASES]
    except Exception:
        pass
    groups = {}
    for a, b in pairs:
        ka, kb = _akey(a), _akey(b)
        if not ka or not kb or ka == kb:
            continue
        g = groups.get(ka, set()) | groups.get(kb, set()) | {str(a), str(b)}
        for n in g:
            groups[_akey(n)] = g
    _TEAM_AKA.update(sig=sig, map={k: tuple(sorted(v)) for k, v in groups.items()})
    return _TEAM_AKA["map"]


def _team_aka(x, shown):
    """The other exact spellings of the row's two teams (the book's own names, then maintained aliases), for the board search."""
    m, seen, out = _team_aka_map(), {_akey(s) for s in shown if s}, []
    for name in (x.get("team"), x.get("opponent"), *shown):
        if not name:
            continue
        for n in (name, *m.get(_akey(name), ())):
            k = _akey(n)
            if k and k not in seen:
                seen.add(k)
                out.append(str(n))
    return out[:8]


def _role(x):
    # the board row's role tag (role_display.py): the one combined CS2 role text (team-matched Liquipedia listing first, the
    # stat role where there is none) - the same text as the board row, the card and the matchroom desk.
    # Never the AWP chip (a kill-share / HS% reading) - that stays a slip / stake input, not a role.
    return x.get("role_label") or ""


def _awper(x):
    # owner 2026-11-16 ("awper hs are costing alot of slips"): an AWPer is the board row's AWP chip (server.awp_role: HLTV AWP kill
    # share, Liquipedia, BO3.gg, the known list) OR a role tag that names the AWP - the tag members see on the board and card.
    return x.get("awp") is True or "awp" in str(x.get("role_label") or "").lower()


def _push(x):
    try:
        return (x.get("model_outcomes") or {}).get("push")
    except AttributeError:
        return None


# Board order (owner 2026-11-12: "make sure map 1-2 lines show before map 1 lines"): records go out longest maps scope first - Maps 1-3,
# then Maps 1-2, then Map 1 - by a STABLE sort, so every other order the board had is kept. The hub sorts by start, game and player
# and keeps the server's order inside a tie (Array.sort is stable), so one player's Maps 1-2 rows come before his Map 1 rows; the
# card's market strip and the player's "+N" props read the records in this order too. A member's chosen sort still decides.
SCOPE_RANK = {"maps13": 0, "maps12": 1, "map1": 2}


def scope_order(rec):
    return SCOPE_RANK.get(((rec or {}).get("market") or {}).get("period"), 3)


def record_of(x):
    """One dr-1 display record from one board row: saved values only, nothing recomputed."""
    book, side, scope = _book(x), _side(x), x.get("scope") or "12"
    eid, kind = event_id(x)
    period, period_label = SCOPE.get(scope, (scope, scope))
    prop, lt = x.get("prop"), line_type_of(x)
    teams, nick = _teams(x), _nick(x)
    grade = _shown_grade(x)
    held = grade == "held"                      # lc-1: no letter, 0U; the chance and the side stay
    ga = held and _sel_opened(x)                # ga-1: a sel-1-only hold shows the letter at 0U (never a leg)
    if ga:
        held, grade = False, x.get("model_grade") or x.get("grade")
    # The board can size an ordinary 0U model letter independently. A veto
    # or an actual cut to zero by _cap_same_result is binding on this app.
    cut = x.get("cap_n") and units_all.positive(x.get("units_full")) and not units_all.positive(units_all.model_units(x))
    unavailable = x.get("available") is False or x.get("side_unavailable") or x.get("unavailable")
    veto = x.get("exposure_hold") or cut or x.get("hltv_retry") or unavailable
    units = (units_all.FLOOR if units_all.enabled() and "units_model" in x else 0.0) if held else 0.0 if ga else units_all.current_units(x)
    reason = None if held else GA_STAKE_TEXT if ga else x.get("stake_reason") or x.get("cap_reason")
    if veto:
        units = None if unavailable else 0.0
        reason = x.get("exposure_hold") or reason
    p = x.get("p")
    n, over, push = x.get("l10_n"), x.get("l10_over"), x.get("l10_push") or 0
    l10 = {"over": over, "under": n - over, "push": push, "n": n + push} if n and over is not None else None
    key = ".".join(str(k) for k in ("cs2", eid, _norm(nick), prop, period, x.get("line"))) + ("" if lt == "standard" else "." + lt)
    moved = x.get("open_line") is not None and x.get("open_line") != x.get("line")
    rec = role_change_hold(offer_sides.apply({"sport": "cs2", "key": key,
            "event": {"id": eid, "id_kind": kind, "label": " vs ".join(t for t in teams if t), "teams": teams, "competition": x.get("event") or "",
                      "best_of": x.get("bo"), "start_utc": x.get("start"), "lock_utc": x.get("lock_at"), "status": "scheduled"},
            "player": {"id": x.get("player_id"), "key": _norm(nick), "name": nick, "team": x.get("team_name") or x.get("team") or "",
                       "opponent": x.get("opp_name") or x.get("opponent") or "", "role": _role(x), **({"awper": True} if _awper(x) else {}),
                       **({"role_change": True} if str(x.get("awp_src") or "").startswith("Role change") else {}),
                       **({"aka": aka} if (aka := _team_aka(x, (x.get("team_name") or x.get("team"), x.get("opp_name") or x.get("opponent")))) else {})},
            "market": {"stat": prop, "stat_label": STAT.get(prop, prop), "period": period, "period_label": period_label, "line_type": lt,
                       **({"promo": True} if book == "prizepicks" and x.get("odds_type") == "promo" else {})},      # std-1: a side line beside a standard one
            "offer": {"platform": book, "platform_label": LABEL.get(book, book), "offer_id": str(x.get("id")), "revision": offer_rev(x), "revision_kind": "derived",
                      "line": x.get("line"), "seen_at": _iso(x.get("seen_at") or x.get("updated_at")),
                      "over": {"offered": _offered(x, "over"), "payout": x.get("higher" if book == "underdog" else "mod_higher"), "price": x.get("price_higher")},
                      "under": {"offered": _offered(x, "under"), "payout": x.get("lower" if book == "underdog" else "mod_lower"), "price": x.get("price_lower")},
                      "moved_from": x.get("open_line") if moved else None, "moved_at": _iso(x.get("moved_at")) if moved else None,
                      **({"new_at": new} if (new := _new_at(x)) else {})},
            "scout": {"side": side, "read_rev": read_rev(x), "p_side": p, "p_over": p if side == "over" else None, "p_under": p if side == "under" else None, "p_push": _push(x),
                      **({"p_raw": x["p_raw"]} if x.get("cal_v") and x.get("p_raw") is not None else {}),
                      "projection": x.get("proj"), "range80": None, "grade": grade if grade in ("A+", "A", "A-", "B+", "B", "B-") else None,
                      "units": units, **({"no_stake": "model_zero"} if veto else {}),
                      # ua-1: the model's own stake beside the shown one (selection and My Picks checks read it)
                      **({"units_model": 0.0 if veto or held or ga else x["units_model"]} if "units_model" in x else {}),
                      "stake_reason": reason, "hold": None, "model_version": x.get("graded_model"), "forecast_at": x.get("graded_at"),
                      "validation": {"kind": "live"}, **({"letter_held": True} if held else {}), **({"ga": GA_MARK} if ga else {})},
            "history": {"l5": None, "l10": l10, "l20": None, "avg": x.get("l10_avg"), "recent": None}, "market_chance": None,
            "state": {"kind": "ok" if not x.get("unavailable") and not x.get("hltv_retry") else "held",
                      "reason": x.get("unavailable") if isinstance(x.get("unavailable"), str) else None}}), x)   # os-3: grader values untouched
    # Underdog may quote decimal odds beside its pick'em multipliers. Strict
    # sizing needs the same verified pair on every reconstruction from the
    # private index (including saved lines and POTD), never the decimal price.
    if book == "underdog" and offer_sizing.value_enabled():
        payout_modifiers.attach(rec)
    return rec


def shown_letters(rows, beside=()):
    """std-1: {id(row): the scout block members read} for the CS2 board rows (in their own shape; beside: the other app's rows, which
    help to name a prop's standard line and are not answered for; a function is only asked where a graded line is no ordinary one) whose letter is not the one on the row: none on another line than the prop's standard one, a lower one where its side pays less than a standard pick. Only props
    where that can happen are read again. The rows, their saved forecasts and the pick log keep the model's letter."""
    if not grade_every.enabled() or not grade_every.reread("cs2"):
        return {}
    by, out, mine = {}, {}, {(_book(x), x.get("id")) for x in rows or ()}
    key = lambda x: (x.get("player_id") or _nick(x), x.get("prop"), x.get("scope") or "12")     # for_slips splits it by match
    for x in rows or ():
        by.setdefault(key(x), []).append(x)
    more = {}
    ordinary = lambda x: line_type_of(x) == "standard" and _offered(x, "over") and _offered(x, "under") and not any(
        isinstance(x.get(s), (int, float)) and x[s] < grade_every.SHORT for s in ("higher", "lower"))
    if callable(beside):
        beside = beside() if any(x.get("grade") in lc.LETTERS and not ordinary(x) for x in rows or ()) else ()
    for x in beside or ():
        if (_book(x), x.get("id")) not in mine and key(x) in by:
            more.setdefault(key(x), []).append(x)
    for k, xs in by.items():
        plain = len(xs) == 1 and ordinary(xs[0]) and not any(_book(y) == _book(xs[0]) for y in more.get(k, ()))
        if plain or not any(x.get("grade") in lc.LETTERS for x in xs):
            continue
        recs = [record_of(x) for x in xs + more.get(k, [])]
        for x, was, now in zip(xs, recs, grade_every.for_slips("cs2", recs)):
            sc, side = now["scout"], now["scout"].get("side")
            if x.get("grade") not in lc.LETTERS or sc.get("grade") == was["scout"].get("grade"):
                continue
            u = grade_every.stake("cs2", sc["grade"], grade_every.ratio(now, side)) if sc.get("grade") else 0.0
            out[id(x)] = dict(sc, units=min(u, x["units"]) if isinstance(x.get("units"), (int, float)) else u)
    return out


ROLE_CHANGE_SHORT = "Role change"


def role_change_hold(rec, x):
    """rf-1205 (owner 2026-12-05): a CS2 headshot line of a player whose role just changed (roles.role_fix, e.g. next1me AWPer ->
    rifler) shows no side, chance, letter, stake or projection - his headshot projection still rests on games in his old role
    (next1me: Under 13.5 at 11.5 while 6 of his last 7 Maps 1-2 went over). Display only: the saved grade and the forecast log
    are untouched; SCOUT_ROLE_FIX=0 removes the role change and with it this hold."""
    if not ((rec.get("player") or {}).get("role_change") and (rec.get("market") or {}).get("stat") == "hs"):
        return rec
    sc = rec["scout"]
    for k in ("offer_fact", "p_raw", "units_model", "letter_held"):
        sc.pop(k, None)
    src = str(x.get("awp_src") or "").rstrip(".")
    sc.update(side=None, p_side=None, p_over=None, p_under=None, p_push=None, projection=None, grade=None, units=0.0,
              stake_reason=None, chance_withheld=True,
              hold={"label": ROLE_CHANGE_SHORT, "short": ROLE_CHANGE_SHORT,
                    "reason": f"{src}. Headshot history is mostly from the old role, so Grader gives no headshot grade "
                              f"until it covers the new one"})
    return rec


def _feed_state(srv, book, payload, failed):
    if payload is None or failed:
        return {"state": "failed", "at": _iso((payload or {}).get("updated")), "error": "Grader could not read this feed just now"}
    if book == "prizepicks" and payload.get("feed"):
        f = payload["feed"]
        return {"state": f.get("state") or "ok", "at": _iso(f.get("at") or payload.get("updated")), "error": f.get("error")}
    at = payload.get("updated")
    state = "failed" if payload.get("error") else "ok"
    if state == "ok" and isinstance(at, (int, float)) and time.time() - at > srv.comparison.STALE_MIN * 60:
        state = "stale"
    return {"state": state, "at": _iso(at), "error": payload.get("error")}


def _build(srv):
    docs, failed = {}, set()
    for bk in BOOKS:
        try:
            docs[bk] = _SNAP["last"][bk] = srv.graded_board(bk)
        except Exception:                       # a feed blip keeps the last rows; the feed state says so
            docs[bk] = _SNAP["last"].get(bk)
            failed.add(bk)
    if not any(docs.values()):
        raise RuntimeError("no board")
    records, index, props, sources = [], {}, {}, []
    held_stats = 0
    cells = _parity_cells(srv, {x.get("graded_model") for p in docs.values() for x in (p or {}).get("rows") or []}) if board_parity.rows_on() else {}
    for bk, p in docs.items():
        for x in (p or {}).get("rows") or []:
            rec = record_of(x)                           # 4.16 parity numbers, only while a SCOUT_PARITY_* row flag is on;
            # Containment can first apply in record_of, absent from the raw index.
            scout = rec["scout"]
            if scout.get("letter_held") or scout.get("ga") == GA_MARK:
                held_stats |= 1 if x.get("prop") == "kills" else 2 if x.get("prop") == "hs" else 4
            board_parity.attach(rec, rated=_parity_rated(x, rec, cells))   # EV / band / size only where the slip would rate it
            if "payout" not in rec:
                payout_modifiers.attach(rec)
            records.append(rec)
            sources.append((rec, x))
            index[(_book(x), str(x.get("id")))] = x
            props.setdefault((rec["event"]["id"], rec["player"]["key"], x.get("prop"), x.get("scope") or "12"), []).append((_book(x), str(x.get("id"))))
    personal = cs2_personal.mark(srv, sources)              # a clean 0U pick a member may put on an own slip; the check proves it again
    feeds = {bk: _feed_state(srv, bk, docs.get(bk), bk in failed) for bk in BOOKS}
    import cs2_research_listings
    research = (cs2_research_listings.cards(srv, docs.get("underdog"), index, record_of)
                if feeds.get("underdog", {}).get("state") == "ok" else {})
    records.extend(rec for rec, _, _ in research.values())
    records.sort(key=scope_order)                # owner 2026-11-12: Maps 1-2 lines before Map 1 lines (stable: nothing else moves)
    times = sorted(f["at"] for f in feeds.values() if f["at"])
    version = next((p.get("version") for p in docs.values() if p), None)
    body = json.dumps({"version": version, "board_at": times[0] if times else None, "feeds": feeds, "records": records,
                       "letter_hold": lc.hold_info("cs2")}, default=str, separators=(",", ":")).encode()
    if _SNAP["body"] == body:
        body = _SNAP["body"]                    # identical bytes: the same object, so nothing is compressed again
    import publication_watch
    now, ua = time.time(), units_all.key()
    audit = publication_watch.advance(_SNAP, records, now)
    rev = publication_watch.hold_revision(_SNAP, index, body, cs2=True, held_stats=held_stats)
    # A successful poll of the identical CS2 state updates its read time
    # and audit. Only a new publication invalidates concurrent selections.
    # Compare the private input order too, since ranking can use tie order.
    previous = _SNAP.get("index")
    same = (not failed and all(f["state"] == "ok" for f in feeds.values())
            and body is _SNAP["body"] and 0 < len(index) <= 2048
            and 0 <= now - _SNAP["at"] < SNAP_MAX_AGE_S and _SNAP.get("price_due") is None
            and ua == _SNAP.get("ua") and rev == _SNAP.get("hold_rev") and held_stats == _SNAP.get("held_stats")
            and feeds == _SNAP.get("feeds") and props == _SNAP.get("props") and research == _SNAP.get("research_cards")
            and index == previous and all(a == b for a, b in zip(index, previous)))
    _SNAP.update(at=now, body=body, index=previous if same else index, props=props, research_cards=research,
                 held_stats=held_stats, hold_rev=rev, publication_watch=audit, feeds=feeds, personal=personal,
                 gen=_SNAP["gen"] if same else _SNAP["gen"] + 1, ua=ua)
    if _HITS_FILL["srv"] is not None:              # site audit N3: once /hits is read here, each new board is filled in the background
        _hits_kick(srv, _SNAP)
    return 200, body


def snapshot(srv):
    """The shared snapshot, or None when no board has ever been read. A failed rebuild keeps the last good copy."""
    try:
        srv.shared(("ws_board", units_all.key()), lambda: _build(srv), ttl=srv.BOARD_TTL)
        if _SNAP["body"] is not None and _SNAP.get("ua") != units_all.key():     # ua-1: the one snapshot slot was last built under the other stake flag (a toggle inside the TTL): one shared rebuild
            srv.shared(("ws_board", units_all.key(), "again", _SNAP["gen"]), lambda: _build(srv), ttl=srv.BOARD_TTL)
    except Exception:
        pass
    return _SNAP if _SNAP["body"] is not None else None


# ---------------------------------------------------------------------------------------------------------------- forecasts

def _fc_read(srv, x):
    if not _FC_SLOTS.acquire(timeout=1.0):
        return 200, {"state": "busy"}, 1
    try:
        con = srv.picklog._read_db()
        try:
            pick = con.execute("SELECT id, status FROM picks WHERE match_slug = ? AND player_id = ? AND prop = ? AND COALESCE(scope, '12') = ? AND line = ? "
                               "AND COALESCE(line_type, 'standard') = ? AND COALESCE(book, 'underdog') = ? AND test IN (0, 2) ORDER BY id DESC LIMIT 1",
                               (_slug_of(x), x.get("player_id"), x.get("prop"), x.get("scope") or "12", x.get("line"), line_type_of(x), _book(x))).fetchone()
            f = con.execute("SELECT id, logged_at, line, pick, p_pick, p_more, grade, units, model_version FROM forecasts WHERE pick_id = ? "
                            "ORDER BY id DESC LIMIT 1", (pick["id"],)).fetchone() if pick else None
        finally:
            con.close()
    except Exception:                           # a locked or unreadable pick log is not an answer about this line
        return 200, {"state": "busy"}, 1
    finally:
        _FC_SLOTS.release()
    if f is None:
        return (200, {"state": "pending"}, PENDING_TTL) if _just_graded(x) else (200, {"state": "none"}, PENDING_TTL)
    return 200, {"state": "ok", "pick_id": pick["id"], "pick_status": pick["status"], **dict(f)}


def _just_graded(x):
    ga = _ts(x.get("graded_at"))
    return ga is not None and (datetime.now(timezone.utc) - ga).total_seconds() < PENDING_WINDOW_S


def forecast_for(srv, x):
    key = ("ws_fc", _book(x), str(x.get("id")), x.get("graded_at"))
    return srv.shared(key, lambda: _fc_read(srv, x), ttl=FORECAST_TTL)[1]


def _ts(s):
    from slip_builder import _ts as parse
    return parse(s)


def _same_stake_and_grade(x, fc):
    """The board copy carries this forecast's grade and stake. server._cap_same_result is the one step that moves them after the
    forecast is logged: it cuts a stake, keeping the logged one in units_full, and can turn the row into a 0U Lean. Display gd-1 sits
    apart in model_grade. Any other gap means the board and the forecast are different grades."""
    if x.get("cal_v"):                          # ec-1: the board prints the calibrated grade / stake; the log keeps the model's own
        return abs((x.get("units_raw") or 0) - (fc.get("units") or 0)) <= 1e-9 and fc.get("grade") == x.get("grade_raw")
    capped = x.get("units_full") is not None
    mu = units_all.model_units(x)               # ua-1: the model's stake, never the floor members see
    logged_units = x["units_full"] if capped else mu
    if abs((logged_units or 0) - (fc.get("units") or 0)) > 1e-9:
        return False
    return fc.get("grade") == x.get("grade") or (capped and x.get("grade") == "LEAN" and not mu)


def forecast_problem(srv, x, leg, fc, lock):
    """None when the saved forecast belongs to this exact match, line and period, its pick is still open, the board copy is the
    same forecast, and the leg shows what Grader says now: its side and chance change the pick the member is looking at."""
    def bad(code, text, **kw):
        return dict({"check": 2, "code": code, "text": text}, **kw)
    st = fc.get("state")
    if x.get("state") == "SCOUT" or st == "none":
        return bad("no_forecast", "No saved forecast for this line, so it cannot be tracked.")
    if st != "ok":
        return bad("forecast_pending", "The forecast for this line is still being saved.", retry=True)
    if fc.get("pick_status") != "open":
        return bad("pick_closed", "This line is closed in Grader's pick log, so it cannot be tracked.")
    logged, ok = _ts(fc.get("logged_at")), True
    try:
        same_line = float(fc["line"]) == float(x["line"]) == float(x["graded_line"])
    except (KeyError, TypeError, ValueError):
        same_line = False
    ok = (same_line and fc.get("pick") == x.get("side") and fc.get("model_version") == x.get("graded_model")
          and logged is not None and lock is not None and logged < lock
          and x.get("p") is not None and fc.get("p_pick") is not None and abs(fc["p_pick"] - x.get("p_raw", x["p"])) < FORECAST_MAX_GAP
          and _same_stake_and_grade(x, fc))
    if not ok:
        if _just_graded(x):                     # the regrade is on the board and its forecast is still in the writer's queue
            return bad("forecast_pending", "The forecast for this line is still being saved.", retry=True)
        return bad("forecast_mismatch", "The saved forecast does not match this line.")
    side, shown_p = leg["side"], leg.get("shown_p")
    now_side = _side(x)
    if leg.get("read_rev") != read_rev(x):
        now = SIDE_WORD.get(now_side)
        return bad("display_mismatch", f"Grader's read changed: now {now} {x['p'] * 100:.1f}%." if now else "Grader's read on this line changed.", swap=True)
    if side == now_side and (shown_p is None or abs(shown_p - x["p"]) > DISPLAY_MAX_GAP):
        return bad("display_mismatch", "The chance on your slip is out of date.", swap=True)
    if side != now_side and shown_p is not None:
        return bad("display_mismatch", "The chance on your slip is out of date.", swap=True)
    return None


# ---------------------------------------------------------------------------------------------------------------- checks

def _legs_of(d):
    legs = d.get("legs")
    if not isinstance(legs, list) or not 1 <= len(legs) <= MAX_LEGS:
        return None
    out = []
    for l in legs:
        if not isinstance(l, dict) or l.get("sport") not in slip_sports() or l.get("side") not in ("over", "under"):
            return None
        if not isinstance(l.get("id"), str) or not _LEG_ID_RE.match(l["id"]) or not isinstance(l.get("book"), str) or len(l["book"]) > 32:
            return None
        if not isinstance(l.get("row_id"), str) or not _ID_RE.match(l["row_id"]):
            return None
        line, p = l.get("line"), l.get("shown_p")
        if isinstance(line, bool) or not isinstance(line, (int, float)) or not -LINE_MAX <= line <= LINE_MAX:    # also refuses 1e999 and NaN
            return None
        if p is not None and (isinstance(p, bool) or not isinstance(p, (int, float)) or not 0 <= p <= 1):
            return None
        for k in ("rev", "read_rev"):
            if l.get(k) is not None and (not isinstance(l[k], str) or len(l[k]) > 200):
                return None
        for k in ("team", "player", "event"):
            if l.get(k) is not None and (not isinstance(l[k], str) or len(l[k]) > 120):
                return None
        u = l.get("shown_units")                  # et-1: the grade and stake on the slip, only ever compared with the server's own
        if l.get("shown_grade") is not None and (not isinstance(l["shown_grade"], str) or len(l["shown_grade"]) > 8):
            return None
        if u is not None and (isinstance(u, bool) or not isinstance(u, (int, float)) or not 0 <= u <= 10):
            return None
        out.append(l)
    return out if len({l["id"] for l in out}) == len(out) else None


def _feed_leg(x, side):
    return {"side": "More" if side == "over" else "Less", "line": x.get("line"), "book": _book(x), "row_id": x.get("id"), "nick": x.get("player") or x.get("nick"),
            "prop": x.get("prop"), "scope": x.get("scope") or "12", "team": x.get("team"), "opponent": x.get("opponent"), "start": x.get("start"),
            "match_start": x.get("match_start"), "lock_at": x.get("lock_at"), "line_type": line_type_of(x)}


def _pr(check, code, text, **kw):
    return dict({"check": check, "code": code, "text": text}, **kw)


def _role_held(x):
    """audit-1215 #6: the raw-row test of role_change_hold - a CS2 headshot line of a player whose role just changed shows no side
    or chance, so tracking refuses it and the check returns neither."""
    return x.get("prop") == "hs" and str(x.get("awp_src") or "").startswith(ROLE_CHANGE_SHORT)


def _current(x, fc):
    side = _side(x)
    held = _role_held(x)
    return {"row_id": str(x.get("id")), "line": x.get("line"), "rev": offer_rev(x), "read_rev": read_rev(x),
            "scout_side": None if held else side, "p_side": None if held else x.get("p"),
            "forecast_id": fc.get("id"), "forecast_at": fc.get("logged_at"), "model_version": x.get("graded_model"), "start_utc": x.get("start"),
            "lock_utc": x.get("lock_at")}


def check_leg(srv, leg, snap, feeds, now):
    """One real leg against the snapshot. -> {ok, problems, current} plus what the entry check needs (private _x, _hit, _fc)."""
    from slip_builder import lock_time
    book, side = leg["book"], leg["side"]
    x = snap["index"].get((book, leg["row_id"]))
    label = LABEL.get(book, book)
    if x is None:
        return {"ok": False, "problems": [_pr(1, "gone", "This line is no longer on the board.")], "current": None}
    # Personal tracking remains available, but a research letter cannot price an entry.
    grade_only = _shown_grade(x) == "held" and _sel_opened(x)
    problems = []
    feed = (snap.get("feeds") or {}).get(book) or {}
    if feed.get("state") in ("failed", "stale") or now.timestamp() - snap["at"] > SNAP_MAX_AGE_S:
        problems.append(_pr(1, "board_failed", f"Grader could not read the {label} board just now.", retry=True))
    lock = lock_time(x)
    if lock is None:
        problems.append(_pr(0, "start_unknown", "No start time on the feed for this line."))
    elif lock <= now:
        problems.append(_pr(0, "locked", "Match started."))
    rev = offer_rev(x)
    if rev != leg.get("rev") or float(leg["line"]) != float(x.get("line")):
        moved = float(leg["line"]) != float(x.get("line"))
        problems.append(_pr(1, "moved", f"Line moved from {_n(leg['line'])} to {_n(x.get('line'))}." if moved else f"This offer changed on {label}.", swap=True))
    hit = {}
    c = srv.slip_leg_check(_feed_leg(x, side), feeds, now=now, hit=hit)
    if c:
        code = c.get("code")
        if code == "locked" and not any(p["code"] == "locked" for p in problems):
            problems.append(_pr(0, "locked", "Match started."))
        elif code == "side":
            problems.append(_pr(1, "side", f"{SIDE_WORD[side]} is not offered on {label}."))
        elif code in ("retry", "regrade"):
            if not any(p["code"] == "board_failed" for p in problems):      # one outage, one sentence
                problems.append(_pr(1, "retry", "Grader could not check this line just now.", retry=True))
        elif code == "moved" and not any(p["code"] == "moved" for p in problems):
            problems.append(_pr(1, "moved", str(c.get("reason") or "Line moved") + ".", swap=True))
        elif code == "gone":
            problems.append(_pr(1, "gone", "This line is no longer on the board."))
    if x.get("unavailable") and side == _side(x) and not any(p["code"] == "side" for p in problems):
        problems.append(_pr(1, "side", f"{SIDE_WORD[side]} is no longer offered on {label}."))
    if x.get("hltv_retry"):
        problems.append(_pr(1, "grade_held", "The grade on this line is held until its data source answers.", retry=True))
    fc = forecast_for(srv, x)
    fp = (_pr(2, "chance_withheld", "Grader shows no chance on this line, so it cannot be tracked.") if _role_held(x)
          else forecast_problem(srv, x, leg, fc, lock))
    if fp:
        problems.append(fp)
    return {"ok": not problems, "problems": problems, "current": _current(x, fc), "_x": x, "_hit": hit, "_fc": fc,
            "_ident": {"nick": _nick(x), "prop": x.get("prop"), "scope": x.get("scope") or "12", "match_slug": _slug_of(x), "match_key": event_id(x)[0], "platform": _book(x), "line": x.get("line"), "side": side},
            "_rule": {"sport": "cs2", "book": book, "team": x.get("team_name") or x.get("team"), "nick": _nick(x), "side": side, "event": event_id(x)[0]},
            "_ev": {"name": _nick(x), "sport": "cs2", "match": event_id(x)[0], "line": x.get("line"), "multiplier": x.get("higher") if side == "over" else x.get("lower"), "on_side": side == _side(x),
                    "p": None if grade_only else x.get("p"), "tag": x.get("graded_model"), "prop": x.get("prop"), "scope": x.get("scope") or "12", "line_type": line_type_of(x)}}


def _n(x):
    return int(x) if isinstance(x, float) and x.is_integer() else x


def _same_prop(a, b):
    """Same player, stat, maps and platform on one match. A row can carry a slug only, so a match is either of its two names."""
    return ((a["nick"], a["prop"], a["scope"], a["platform"]) == (b["nick"], b["prop"], b["scope"], b["platform"])
            and (a["match_key"] == b["match_key"] or a["match_slug"] == b["match_slug"]))


def _dup_checks(legs, results, st, member):
    """Duplicates and conflicts inside the slip, then against the member's receipts (a bounded indexed read)."""
    real = [(l, results[l["id"]], results[l["id"]]["_ident"]) for l in legs if results[l["id"]].get("_ident")]
    for i, (l, r, a) in enumerate(real):
        for j, (l2, _, b) in enumerate(real):
            if i != j and _same_prop(a, b):
                same = a["line"] == b["line"] and a["side"] == b["side"]
                text = "Duplicate of another leg on this entry." if same else f"Conflicts with {SIDE_WORD[b['side']]} {_n(b['line'])} on the same prop."
                r["problems"].append(_pr(4, "duplicate" if same else "conflict", text))
    tracked = st.tracked_for(member, [a["match_key"] for _, _, a in real], [a["match_slug"] for _, _, a in real]) if real else []
    for l, r, a in real:
        for t in tracked:
            if _same_prop(a, t):
                same = t["line"] == a["line"] and t["side"] == a["side"]
                r["problems"].append(_pr(4, "duplicate_tracked" if same else "conflict_tracked",
                                         "You already tracked this pick." if same else f"You already tracked {SIDE_WORD[t['side']]} {_n(t['line'])} on this prop."))
                break
    for l, r, _ in real:
        r["ok"] = not r["problems"]


def _gate(srv, tags=None):
    """gate_from_export's answer, or None when the export cannot be read: ev_status names that, never a count of zero.
    tags: the model versions to read (default: the current board snapshot's). The board build passes the rows it is building,
    so the first build after a restart is rated too; the steady-state tag set is the same key, so both share one read."""
    if tags is None:
        tags = {x.get("graded_model") for x in (_SNAP["index"] or {}).values()}
    tags = frozenset(t for t in tags if t)

    def compute():
        ex = getattr(srv, "_p1_export_printed", srv._p1_export)() or {}      # ec-1: bands at the printed chance
        at = _ts(ex.get("at")) if ex.get("at") else None
        return 200, rules.gate_from_export(ex, tags, at.timestamp() if at else None)
    try:
        return srv.shared(("ws_ev_gate", tuple(sorted(tags))), compute, ttl=900)[1]
    except Exception:
        return None


def _slip_header(ev, entry_type, ev_legs):
    """SCOUT_SLIP_HEADER (default off): gradecore/slip.py's payout / P(all) / expected return / quarter-Kelly for an entry whose
    EV is already available. Any failure leaves the header out; the entry, its checks and its EV are unchanged either way."""
    try:
        from gradecore import slip as gslip         # imported only with the flag on: a flag-off process never loads it
        return rules.slip_header(ev, entry_type, ev_legs, gslip.evaluate)
    except Exception:
        return None


SLIP_HEADER_V2_FLAG = "SCOUT_SLIP_HEADER_V2"
UD_FLEX4_REASON = "Underdog's pages list two 4-pick flex payouts."
SPECIAL_LINE_REASON = "Special-line payouts are set on the PrizePicks lineup screen."
UD_MULTIPLIER_REASON = "Underdog does not publish how multipliers combine."


def slip_header_v2_on(env):
    """SCOUT_SLIP_HEADER_V2 (default off): the spec 4.3 header in the slip rail."""
    return str((env or {}).get(SLIP_HEADER_V2_FLAG) or "").strip().lower() in ("1", "true", "yes", "on")


def _v2_leg(platform, r):
    """One checked leg -> gradecore.slip_header's leg: the chance the board prints for this side (CS2 prints one for Grader's
    side only), its match, and why the book prices this pick elsewhere (goblin / demon, an Underdog payout multiplier)."""
    x = r.get("_ev") or {}
    sport = x.get("sport") or "cs2"
    p = x.get("p") if (x.get("on_side") or sport != "cs2") else None
    unpriced = None
    if str(x.get("line_type") or "standard").lower() not in ("standard", "normal"):
        unpriced = SPECIAL_LINE_REASON
    elif platform == "underdog" and x.get("multiplier") is not None and x.get("multiplier") != 1.0:
        unpriced = UD_MULTIPLIER_REASON
    return {"p": p, "match_key": None if x.get("match") is None else f"{sport}:{x['match']}", "unpriced": unpriced}


V2_KEEP_UNRATED = ("entry", "n", "payout", "tiers", "break_even", "break_even_american")
V2_DROP = ("kelly_units", "kelly_fraction")       # no Kelly on the member slip until the owner approves it (one stake per line)


def _v2_unrated(t, reason):
    """An entry type the live EV check refuses: its payout and break-even only, the check's own reason, no chance or EV."""
    return dict({k: t[k] for k in V2_KEEP_UNRATED if k in t}, rated=False, reason=reason)


def _v2_build(platform, legs):
    from gradecore import slip_header as gsh    # imported only with the flag on: a flag-off process never loads it
    head = gsh.header(legs, platform)
    if head:
        for t in head["types"].values():
            for k in V2_DROP:
                t.pop(k, None)
    return head


def _slip_header_v2(platform, ls, results, ev_for=None, srv=None):
    """SCOUT_SLIP_HEADER_V2: payout, chance all hit, average return and per-leg break-even for every entry type of this platform
    (so the Power / Flex toggle repaints without a request), from server-checked legs only: 2+ legs, every leg passing its
    checks. An entry type is RATED only where the live EV check (rules.ev_status via ev_for(entry type), the same held-letter,
    sport, whole-line, multiplier, same-match and settled-results steps) gives an EV; otherwise it shows that check's reason.
    One build per leg set for CHECK_TTL_S (srv.shared), not one per member. Any failure leaves the header out; the entry, its
    checks and its EV are unchanged either way."""
    try:
        rs = [results[l["id"]] for l in ls]
        if len(rs) < 2 or not all(r.get("ok") and r.get("_ev") for r in rs):
            return None
        legs = [_v2_leg(platform, r) for r in rs]
        if srv is not None and hasattr(srv, "shared"):
            key = ("ws_slip_h2", platform, json.dumps(legs, sort_keys=True, default=str))
            head = srv.shared(key, lambda: (200, _v2_build(platform, legs)), ttl=CHECK_TTL_S)[1]
        else:
            head = _v2_build(platform, legs)
        if not head:
            return None
        head = json.loads(json.dumps(head))           # the shared copy is never changed
        from gradecore import payouts as _pay
        for name in [k for k in head["types"] if not _pay.in_app(platform, k, len(rs))]:
            head["types"].pop(name)                   # PrizePicks Flex 2-pick: not an entry the app offers
        if platform == "underdog" and len(rs) == 4 and "flex" in head["types"]:
            head["types"]["flex"] = {"entry": "flex", "n": 4, "rated": False, "reason": UD_FLEX4_REASON}
        if ev_for is not None:
            for name, t in list(head["types"].items()):
                ev = ev_for(name) or {}
                if not ev.get("available"):
                    head["types"][name] = _v2_unrated(t, ev.get("reason") or "This entry can't be rated.")
        return head
    except Exception:
        return None


def _adapter(sport):
    if sport in NEW_SPORTS:
        import workspace_newsports
        return workspace_newsports
    if sport == "dota":
        import workspace_dota
        return workspace_dota
    if sport in ('soccer', 'tennis'):
        import workspace_expansion
        return workspace_expansion
    if sport == "lol":
        import workspace_lol
        return workspace_lol
    import workspace_sports
    return workspace_sports


def _open_link(srv, platform, entry_legs, results):
    if not srv.PP_OPEN_LINK:
        return None
    # A personal draft can be tracked without qualifying as an automated pick.
    # A live audit hold must still suppress its external link.
    import self_audit
    if any(self_audit.held_key(l["sport"], platform, l.get("row_id")) for l in entry_legs):
        return None
    if platform == "prizepicks":
        # All IDs come from freshly checked server rows. No projection ID from
        # the browser is trusted, and every sport uses Classic's exact builder.
        pl = [results[l["id"]]["_open"]["pp"] if "_open" in results[l["id"]] else srv._pp_leg(_feed_leg(results[l["id"]]["_x"], l["side"]), results[l["id"]].get("_hit"))
              if l['sport']=='cs2' else _adapter(l['sport']).entry_projection(results[l['id']]['_x'],l['side'])
              for l in entry_legs]
        if any(p is None for p in pl):
            return None
        url, _why = srv.pplink.pp_link(pl)
        return {"url": url, "label": "Open in PrizePicks"} if url else None
    links = [results[l["id"]]["_open"]["ud"] if "_open" in results[l["id"]] else srv.ud_row_link(l["row_id"]) if l["sport"] == "cs2" else _adapter(l["sport"]).entry_link(results[l["id"]]["_x"], l["side"]) for l in entry_legs]
    return {"url": srv.pplink.UD_HOME, "label": "Open Underdog", "legs": links if any(links) else None}


def _own_check(srv, l, snap, feeds, now, **kw):
    """The check of the leg's own sport, as for a pick the member chose. one-1: it compares the leg with the row's own forecast, so a leg
    that shows its line's one chance is handed over with the row's own, and the answer says the one chance again."""
    def run(l):
        if l["sport"] == "cs2":
            return check_leg(srv, l, snap, feeds, now)
        return _adapter("lol").check_leg(srv, l, now) if l["sport"] == "lol" else _adapter(l["sport"]).check_leg(srv, l, l["sport"], now, **kw)
    got = _one_and_own(srv, l, snap)
    if got is None:
        return run(l)
    one, own, side = got
    near = l.get("shown_p") is not None and abs(l["shown_p"] - one) <= DISPLAY_MAX_GAP
    res = run(dict(l, shown_p=own) if near else l)
    was, new = f"{own * 100:.1f}%", f"{one * 100:.1f}%"
    res = dict(res, problems=[dict(p, text=str(p.get("text")).replace(was, new)) if p.get("code") == "display_mismatch" else p for p in res["problems"]])
    if isinstance(res.get("current"), dict) and res["current"].get("p_side") is not None:
        res["current"] = dict(res["current"], p_side=one, scout_side=side)
    return res


def _one_and_own(srv, l, snap):
    if not (grade_every.enabled() and grade_every.one_on()):
        return None
    try:
        sport, k = l["sport"], (l["book"], l["row_id"])
        if sport == "cs2":
            x = snap["index"].get(k)
            rec = x and record_of(x)
        elif sport == "lol":
            x = (_adapter("lol").snapshot(srv) or {}).get("index", {}).get(k)
            rec = x and json.loads(x["rec"])
        else:
            rec = (every_track._find(srv, sport, *k) or {}).get("rec")
        return grade_every.one_and_own(sport, rec, l["side"]) if rec else None
    except (KeyError, TypeError, ValueError):                # a row it cannot read: the sport's own check names it
        return None


def _recommendation_scout(sport, raw, side, now):
    """Size the actual offer a recommendation uses, including any newer local listing."""
    import offer_sizing
    if not isinstance(raw, dict) or raw.get("sport") != sport or side not in ("over", "under"):
        return None
    o, event = raw.get("offer") or {}, raw.get("event") or {}
    if (grade_every.closed(raw, now.timestamp()) or event.get("started") or event.get("locked")
            or any(o.get(k) for k in ("closed", "suspended", "locked", "promotional"))
            or (raw.get("market") or {}).get("promo")):
        return None
    for stamp in (event.get("start_utc"), event.get("lock_utc"), o.get("expires_at")):
        if stamp is not None and (_ts(stamp) or now) <= now:
            return None
    if sport in ("nba", "nfl"):
        import workspace_listings
        import workspace_sports
        leg = {"book": o.get("platform"), "row_id": o.get("offer_id"), "revision": o.get("revision")}
        if not workspace_listings.drop_legs(sport, [leg]):
            return None
        # A fresh feed can still carry one old quote. Only an actual reread
        # of this same listing can extend its observation time.
        if o.get("seen_at") is not None:
            seen = _ts(o["seen_at"])
            again = workspace_listings.confirmed(sport, leg["book"], leg["row_id"])
            if not seen or seen > now:
                return None
            stamp = max(seen.timestamp(), again) if again and again <= now.timestamp() else seen.timestamp()
            if now.timestamp() - stamp >= workspace_sports.STALE_S:
                return None
    member = grade_every.member_row(sport, raw)
    sc = (offer_sizing.for_selection(member, raw) or {}).get("scout") or {}
    if sc.get("side") != side or sc.get("std") or not sc.get("grade") or sc.get("no_stake"):
        return None
    # A priced native research grade may still appear in a requested NBA/NFL
    # research batch. It cannot authorize a positive stake or a daily pick.
    research = sport in ("nba", "nfl") and (sc.get("sizing") or {}).get("reason") == "research"
    return sc if research or units_all.approved(sc) else None


def _expansion_model_hold(sport, raw, *, letters=False):
    """A native letter can have an explicit model hold only on its member copy.
    Rolling back the optional selection check must not reopen that offer. A
    zero alone is not a hold under the independent letter and reserve rules.
    """
    if sport not in sq.EXPANSION_SPORTS or not isinstance(raw, dict):
        return False
    s = raw.get("scout") or {}
    if s.get("no_stake") == "model_hold":
        return True
    if (not offer_sizing.value_enabled() or s.get("ga") or s.get("ap")
            or s.get("grade") not in sq.EXPANSION_GRADES):
        return False
    member = (grade_every.member_row(sport, raw).get("scout") or {})
    return member.get("no_stake") == "model_hold" and not (letters and sq.price_zero(member))


def _check_one(srv, l, snap, feeds, now, allowed, *, automated=False, generated=False):
    """Reapply the price decision to the checked record, even on a sport's own fallback route."""
    result = _check_sport(srv, l, snap, feeds, now, allowed, automated=automated, generated=generated)
    if not automated:
        return result
    import offer_sizing
    # Only a leg the slip generator made follows its letters rule (SCOUT_AB_LETTERS_0101). Prop of the Day (automated, never generated)
    # and every other automated check keep the offered-price decision and its _recommendation_units exactly as before.
    priced = sq.priced(letters=True) if generated else offer_sizing.selection_enabled()
    if (not priced and l["sport"] not in sq.EXPANSION_SPORTS) or not result.get("ok"):
        return result
    x = result.get("_x")
    try:
        rec = x if "_every" in result else _leg_record(l["sport"], x)
        if not priced:
            if not _expansion_model_hold(l["sport"], rec, letters=generated):
                return result
            sc = None
        else:
            sc = _recommendation_scout(l["sport"], rec, l["side"], now)
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        sc = None
    if not sc:
        return {"ok": False, "problems": [_pr(2, "not_gradable", every_track.NOT_NOW)], "current": None}
    return dict(result, _recommendation_units=sc["units"])


def _check_sport(srv, l, snap, feeds, now, allowed, *, automated=False, generated=False):
    """One leg by its sport. A sport this member cannot see answers like a line that is not on the board.
    automated (ga-guards-1221): the leg was chosen by Grader (POTD, generated slips), not by the member - an NBA / NFL ga letter
    is refused (workspace_sports.check_leg); a member's own tracking passes False (#499: 0U, no EV).
    generated (gen-1): this automated leg came from the slip generator, which in the newer sports picks from the board's own grades, and with
    gen-2 in the released sports too (every_track.board_pick). Prop of the Day never passes it."""
    if allowed is not None and not allowed.get(l["sport"]):
        return {"ok": False, "problems": [_pr(1, "gone", "This line is no longer on the board.")], "current": None}
    if automated:
        import self_audit
        if self_audit.held_key(l["sport"], l.get("book"), l.get("row_id")):
            return {"ok": False, "problems": [_pr(2, "not_gradable", "This line is on hold.")], "current": None}
    if l["sport"] == "cs2" and snap is None:
        return {"ok": False, "problems": [_pr(1, "retry", "Grader could not check this line just now.", retry=True)], "current": None}
    if automated and l["sport"] == "cs2" and cs2_personal.held(l, snap):
        return {"ok": False, "problems": [_pr(2, "not_gradable", every_track.NOT_NOW)], "current": None}
    if not automated and l["sport"] in every_track.ESPORTS:
        got = every_track.esport(srv, l, _own_check(srv, l, snap, feeds, now))
        return cs2_personal.gate(srv, l, got, snap, now, feeds) if l["sport"] == "cs2" else got
    if automated and generated and l["sport"] in sq.SPORTS and gen_sports.board_on():
        got = every_track.board_pick(srv, l, snap, feeds, now)            # gen-2: a letter only the board shows; None = the sport's own
        if got is not None:
            return got
    if l["sport"] in ("cs2", "lol"):
        return _own_check(srv, l, snap, feeds, now)
    if not automated:                             # et-1: a member's own leg on a line the every-line layer graded; None = not one
        got = every_track.check(srv, l, now)
        if got is not None:
            return got
    if automated and generated and gen_sports.is_newer(l["sport"]):
        got = every_track.picked(srv, l, now)
        if got is not None:
            return got
    if automated and l["sport"] in ("nba", "nfl"):
        return _own_check(srv, l, snap, feeds, now, automated=True)
    return _own_check(srv, l, snap, feeds, now)


def _entry_deadlines(legs, results):
    """Absolute deadlines from successful server checks, never from the draft."""
    for leg in legs:
        sport = leg["sport"]
        result = results[leg["id"]]
        if sport not in SLIP_SPORTS + NEW_SPORTS or leg["book"] not in BOOKS or not result["ok"]:
            continue
        current = result.get("current") or {}
        x = result.get("_x")
        if "_every" in result:
            row = x or {}
        elif sport == "cs2":
            # Native CS2 quotes also carry a separate match_start.  Reuse
            # the original check without rebuilding this player's entire card.
            from slip_builder import lock_iso
            row = {"event": {"lock_utc": lock_iso(x)}} if isinstance(x, dict) else {}
        else:
            row = _leg_record(sport, x) or {}
        event = row.get("event") or {}
        starts = (current.get("start_utc"), current.get("lock_utc"), event.get("start_utc"), event.get("lock_utc"))
        lock = min((dt.timestamp() for stamp in starts if stamp and (dt := _ts(stamp))), default=None)
        expiry = _ts((row.get("offer") or {}).get("expires_at"))
        if lock is not None or expiry is not None:
            yield leg["book"], result, lock, expiry.timestamp() if expiry else None


def _expire_checked(deadlines, entries, at):
    """A later leg, price read or link assembly may have crossed an earlier leg's cutoff."""
    for book, result, lock, expiry in deadlines:
        if not result["ok"]:
            continue
        if lock is not None and at >= lock:
            issue = _pr(0, "locked", "This line is locked.")
        elif expiry is not None and at >= expiry:
            issue = _pr(1, "stale", "This price expired. Recheck the line.", retry=True)
        else:
            continue
        result.update(ok=False, current=None)
        result["problems"].append(issue)
        if book in entries:
            entry = entries[book]
            entry.update(ok=False, trackable=False, ev={"available": False, "reason": "This entry has not passed its checks."})
            entry.pop("open", None)
            entry.pop("slip_header", None)


def _track_generated(srv, l, snap, feeds, now, allowed):
    """Letters rule (SCOUT_AB_LETTERS_0101): Track of a pick Auto-build made on a letter the price check alone put at 0U. A member's own
    check keeps no such line (it has no stake of its own) and answered "No graded forecast" after the slip was built and shown.
    -> Auto-build's own final check of this leg when it passes and the board prints exactly such a letter (the receipt keeps the
    board's 0U), else None: the member's own check stands, as before. Never asked with the switch at 0."""
    if not sq.letters_on() or not (l["sport"] in NEW_SPORTS or gen_sports.board_on()):
        return None
    try:
        got = _check_one(srv, l, snap, feeds, now, allowed, automated=True, generated=True)
    except (LookupError, KeyError, TypeError, ValueError, AttributeError):
        return None
    x = got.get("_x") if isinstance(got, dict) else None
    if not x or not got.get("ok") or "_every" not in got or not isinstance(x, dict) or not sq.price_zero(x.get("scout")):
        return None
    return got


def run_check(srv, member, legs, entry_types, now=None, allowed=None, *, automated=False, track=False):
    """The five checks for every leg and entry, each leg by its own sport. Raises LookupError when a CS2 leg has no board at all.
    track: the member pressed Track (post_track): see _track_generated."""
    # Replay an explicitly supplied clock while still counting time spent checking.
    offset = now.timestamp() - time.time() if now is not None else 0
    now = now or datetime.now(timezone.utc)
    snap = snapshot(srv) if any(l["sport"] == "cs2" for l in legs) else None
    if snap is None and all(l["sport"] == "cs2" for l in legs):
        raise LookupError("no board")
    st = store()
    feeds, results = {}, {}
    for l in legs:
        # A mixed draft can include unrelated manual legs from a second platform.
        if automated is True or (automated and l["id"] in automated):
            results[l["id"]] = _check_one(srv, l, snap, feeds, now, allowed, automated=True,
                                          **({"generated": True} if l["sport"] in NEW_SPORTS or gen_sports.board_on() else {}))
        else:
            results[l["id"]] = _check_one(srv, l, snap, feeds, now, allowed)
            if track and not results[l["id"]].get("ok"):
                results[l["id"]] = _track_generated(srv, l, snap, feeds, now, allowed) or results[l["id"]]
    _dup_checks(legs, results, st, member)
    entries = {}
    deadlines = list(_entry_deadlines(legs, results))
    _expire_checked(deadlines, entries, max(now.timestamp(), time.time() + offset))
    by_platform = {}
    for l in legs:
        by_platform.setdefault(l["book"], []).append(l)
    gate_memo = {}

    def gate():
        if "g" not in gate_memo:
            gate_memo["g"] = _gate(srv)
        return gate_memo["g"]
    for platform, ls in by_platform.items():
        rule_legs, ev_legs = [], []
        for l in ls:
            r = results[l["id"]]
            if r.get("_rule") is None:          # gone from the board: the rules still read what the slip says it held
                rule_legs.append({"sport": l["sport"], "book": platform, "team": l.get("team"), "player": l.get("player"), "side": l["side"], "event": l.get("event")})
                ev_legs.append({"name": l.get("player"), "sport": l["sport"], "line": l["line"]})
                continue
            rule_legs.append(r["_rule"])
            ev_legs.append(r["_ev"])
        et = (entry_types or {}).get(platform)
        e = rules.entry_status(platform, rule_legs, et if isinstance(et, str) and len(et) <= 16 else None)
        legs_ok = all(results[l["id"]]["ok"] for l in ls)
        e["rule_ok"] = e["ok"]                  # the platform takes this combination; ok also needs every leg passing
        e["ok"] = e["rule_ok"] and legs_ok
        e["trackable"] = e["trackable"] and legs_ok
        if e["rule_ok"] and legs_ok:
            ev_legs = [_held_leg(l) for l in ev_legs]
            e["ev"] = rules.ev_status(e["platform"], e["entry_type"], ev_legs, gate, now.timestamp())
            if e["ev"].get("available") and rules.slip_header_on(os.environ):
                head = _slip_header(e["ev"], e["entry_type"], ev_legs)
                if head:
                    e["ev"]["header"] = head
        else:
            e["ev"] = {"available": False, "reason": "This entry has not passed its checks."}
        personal = any(results[l["id"]].get("_personal") for l in ls)      # a 0U pick of the member's own: no value, no header, no app link
        if personal and legs_ok and e["rule_ok"]:
            e["ev"] = {"available": False, "reason": cs2_personal.NO_EV}
            e["personal"] = True                     # the page offers no copy of it
        if slip_header_v2_on(os.environ) and e["rule_ok"] and legs_ok and not personal:
            memo = {e["entry_type"]: e["ev"]}         # ev_legs here already carry the lc-1 hold (_held_leg above)

            def ev_for(name, _p=e["platform"], _l=ev_legs, _m=memo):
                if name not in _m:
                    _m[name] = rules.ev_status(_p, name, _l, gate, now.timestamp())
                return _m[name]
            head2 = _slip_header_v2(platform, ls, results, ev_for, srv)
            if head2:
                e["slip_header"] = head2
        if e["trackable"] and not personal:
            link = _open_link(srv, e["platform"], ls, results)
            if link:
                e["open"] = link
        entries[platform] = e
    _expire_checked(deadlines, entries, max(now.timestamp(), time.time() + offset))
    fails = [0, 0, 0, 0, 0]
    for r in results.values():
        for p in r["problems"]:
            fails[p["check"]] += 1
    for e in entries.values():
        for p in e["problems"]:
            fails[p["check"]] += 1
    # The client measures age from the same whole-second stamp. Nothing
    # about an expired entry should shorten the life of an unrelated one.
    checked_at = now.replace(microsecond=0)
    ttl = CHECK_TTL_S
    for book, result, cutoff, expiry in deadlines:
        if result["ok"] and entries[book]["ok"]:
            for end in (cutoff, expiry):
                if end is not None:
                    ttl = min(ttl, max(0, int(end - checked_at.timestamp())))
    return {"checked_at": checked_at.isoformat(), "snapshot_at": _iso(snap["at"]) if snap else None, "ttl_s": ttl,
            "legs": results, "entries": entries, "fails": fails}


def _held_leg(l):
    """lc-1: a CS2 / LoL leg whose letter is held carries the banner as "held" - workspace_rules gives it no rating (no EV, no
    slip header), the same step as a sport with no validated record."""
    sport = l.get("sport") or "cs2"
    if sport in lc.SPORTS and lc.contained(sport, l.get("prop") or l.get("stat")):
        return dict(l, held=lc.banner(sport))
    return l


def public_check(res):
    return dict(res, legs={k: {a: b for a, b in v.items() if not a.startswith("_")} for k, v in res["legs"].items()})


# ---------------------------------------------------------------------------------------------------------------- /line

def _map_stats(maps):
    """HLTV recent_series returns only the first two maps of series with both on file.
    The separate player-maps panel counts every map, including deciders and BO1s."""
    rows = sorted((r for r in maps if r.get("kills") is not None and r.get("rounds")), key=lambda r: str(r.get("date") or ""), reverse=True)
    if not rows:
        return None
    hs = [r for r in rows if r.get("headshots") is not None]
    won = [r for r in rows if r.get("won") is not None]
    last = rows[:20]
    g = "Maps 1 and 2 · last 12 months (HLTV)"
    out = [{"label": "Maps played", "value": len(rows), "group": g},
           {"label": "Kills per map", "value": round(sum(r["kills"] for r in rows) / len(rows), 1), "group": g},
           {"label": "Kills per map, last 20 maps", "value": round(sum(r["kills"] for r in last) / len(last), 1), "group": g}]
    if hs:
        out.append({"label": "Headshots per map", "value": round(sum(r["headshots"] for r in hs) / len(hs), 1), "group": g})
    if won:
        out.append({"label": "Maps won", "value": f"{sum(1 for r in won if r['won'])} of {len(won)}", "group": g})
    return out


def _peek_shared(srv, key):
    """A shared answer already computed and still fresh, or None - never computes (srv._RESULTS is srv.shared's own store)."""
    res, lock = getattr(srv, "_RESULTS", None), getattr(srv, "_RG", None)
    if res is None or lock is None:
        return None
    with lock:
        hit = res.get(key)
    if not hit or len(hit) < 4 or hit[3] <= time.time() or hit[1] != 200:
        return None
    return hit[2]


def _history(srv, x, full=False, peek=False, warm_age=None):
    """Game-by-game results from the HLTV tables, only when they reproduce the saved L10 tally. Three Postgres slots: a member
    who cannot get one within 0.5 s sees the saved tally alone. peek=True (with full): the cached year only, no read.
    warm_age (ct-1204 card warm, with full): re-read when the cached year is older than this many seconds; a good answer is then
    kept the usual HISTORY_TTL from now (same key, same compute)."""
    n, over, push = x.get("l10_n"), x.get("l10_over"), x.get("l10_push") or 0
    if not full and (not n or over is None):
        return None
    nick, team, prop, scope = _nick(x), x.get("team_name") or x.get("team"), x.get("prop"), x.get("scope") or "12"
    stat = STAT_COL.get(prop)
    if not stat:
        return None

    def compute():
        t_wait = time.perf_counter()
        if not _HIST_SLOTS.acquire(timeout=0.5):
            _LINE_TL.hist_busy = True                  # ct-1204: this card build got no history read (all slots busy)
            return 200, None, 1
        t_read = time.perf_counter()
        _LINE_TL.hist_wait_ms = round((t_read - t_wait) * 1000, 1)
        try:
            since = (date.today() - timedelta(days=365)).isoformat()
            if scope == "123":
                rows = srv.records._hltv_rows(nick, team, since)
                oid_of = {r.get("match_id"): r.get("opponent_id") for r in rows}
                ser = [({"date": s["date"], "opponent": s.get("opponent"), "value": s["total"], "maps": s.get("maps") or [], "values": s.get("values") or []},
                        s.get("match_id"), oid_of.get(s.get("match_id"))) for s in srv.records._series(rows, stat)]
            else:
                by, maps = {}, []
                for r in srv.hltv.recent_series(nick, team, since):
                    maps.append(r)
                    if r.get("number") in ((1,) if scope == "1" else (1, 2)):
                        by.setdefault(r["match_id"], []).append(r)
                need = 1 if scope == "1" else 2
                ser = [({"date": m[0]["date"], "opponent": m[0].get("opponent"), "value": sum(y[stat] for y in m), "maps": [y.get("map") for y in m],
                         "values": [y[stat] for y in m]}, m[0].get("match_id"), m[0].get("opponent_id"))
                       for m in by.values() if len(m) == need and all(y.get(stat) is not None for y in m)]
            ser.sort(key=lambda s: s[0]["date"], reverse=True)
            # each game's match id rides beside the series (never inside it: the /line bytes stay as they were); closing lines use it
            # and the HLTV team id he played against (oids): the roster-core H2H (h2h_core) reads both, beside the series too
            return 200, {"ser": [s for s, _, _ in ser], "mids": [m for _, m, _ in ser], "oids": [o for _, _, o in ser],
                         "stats": _map_stats(maps) if scope != "123" else None}
        except Exception:
            return 200, None, 1
        finally:
            _LINE_TL.hist_read_ms = round((time.perf_counter() - t_read) * 1000, 1)
            _HIST_SLOTS.release()
    line = x.get("line")
    key = ("ws_hist", _norm(nick), _norm(team), prop, scope)
    if peek:                                           # the cached year only (no read): an extra book's board build past its budget
        return _peek_shared(srv, key) if full else None
    if warm_age is not None and full:
        def kept():
            out = compute()
            return out if len(out) > 2 else (out[0], out[1], HISTORY_TTL)
        return srv.shared(key, kept, ttl=warm_age)[1]
    doc = srv.shared(key, compute, ttl=HISTORY_TTL)[1]
    if full:
        return doc
    ser = (doc or {}).get("ser", [])[:20]
    if not ser:
        return None
    last = ser[:n + push]
    if (len(last) != n + push or sum(s["value"] > line for s in last) != over or sum(s["value"] == line for s in last) != push):
        return None
    return ser


CORE_PENDING = object()      # board cell: the roster core is not read yet (or the read failed) - leave the cell for a later pass


def _core_h2h(srv, x, opponent, line, board=False, full=None, peek=False, team_core=False):
    """H2H of this CS2 line (the card's block, or with board=True the board cell): exact-opponent meetings plus roster-core meetings
    (h2h_core, hc-1: 3+ of tonight's opponent's current HLTV players on the side he faced, any team name). The same cached HLTV year
    as the history; the core is one cached read per opponent. Core unknown (no exact HLTV team / lineup, a failed read): the
    exact-opponent meetings alone, as before. team_core=True (card): his current core's meetings with tonight's core without him.
    board=True while the core is not read yet / its read failed: CORE_PENDING (the cell waits, never a name-only count that the card
    would later contradict)."""
    if full is None:
        full = _history(srv, x, full=True, peek=peek) or {}
    ser = full.get("ser")
    if not ser:
        return None
    core, known = None, False
    try:
        import h2h_core
        core, known = h2h_core.opponent_core_state(opponent, peek=peek)
    except Exception:                                  # noqa: BLE001 - no core now: the exact-opponent meetings, never an error
        core, known = None, False
    mids, oids = full.get("mids"), full.get("oids")
    if board and not known:
        return CORE_PENDING
    if board:
        return workspace_h2h.board_h2h(ser, opponent, line, mids=mids, oids=oids, core=core)
    out = workspace_h2h.h2h(ser, opponent, line, mids=mids, oids=oids, core=core)
    if out is not None and core and team_core:
        try:
            out["team_core"] = h2h_core.team_core(_nick(x), x.get("team_name") or x.get("team"), opponent)
        except Exception:                              # noqa: BLE001
            out["team_core"] = []
    return out


def _market(x):
    if _book(x) != "underdog":
        return {"available": False, "reason": "PrizePicks sends no prices."}
    po, pu = x.get("price_higher"), x.get("price_lower")
    if not po or not pu or po <= 1 or pu <= 1:
        return {"available": False, "reason": "Underdog sent no prices for both sides of this line."}
    a, b = 1 / po, 1 / pu
    return {"available": True, "p_over": round(a / (a + b), 4), "p_under": round(b / (a + b), 4), "source": "Underdog prices, margin removed"}


SAVED_TTL = 900                         # ct-1204b: a CS2 forecast row is written once (never updated): its parts are kept by id


def _saved(srv, fc, warm_age=None):
    """The saved forecast row's grader inputs, shadow record and projection (one bounded read, shared by id - the row never
    changes once written): {} when there is none. A busy read (no slot within 1 s) is kept 1 s only. warm_age (card warm): re-read
    when the kept copy is older than this."""
    if not fc.get("id"):
        return {}
    if not hasattr(srv, "shared"):                     # a caller with no shared cache (tools, tests): the one read, as before
        return _saved_read(srv, fc) or {}

    def compute():
        out = _saved_read(srv, fc)
        return (200, {}, 1) if out is None else (200, out, SAVED_TTL)
    got = srv.shared(("ws_saved", fc["id"]), compute, ttl=SAVED_TTL if warm_age is None else warm_age)[1]
    return got if isinstance(got, dict) else {}


def _saved_read(srv, fc):
    """One read of the saved forecast row; None when no read slot came free within 1 s."""
    if not _FC_SLOTS.acquire(timeout=1.0):
        return None
    try:
        con = srv.picklog._read_db()
        try:
            r = con.execute("SELECT inputs, shadow, lambda FROM forecasts WHERE id = ?", (fc["id"],)).fetchone()
        finally:
            con.close()
    finally:
        _FC_SLOTS.release()
    if not r:
        return {}
    out = {"lambda": r["lambda"]}
    if r["inputs"]:
        out["gi"] = json.loads(zlib.decompress(r["inputs"]))
    try:
        out["shadow"] = json.loads(r["shadow"]) if r["shadow"] else None
    except (TypeError, ValueError):
        out["shadow"] = None
    return out


def _context(srv, fc, saved=None):
    saved = _saved(srv, fc) if saved is None else saved
    gi = saved.get("gi")
    if not gi:
        return {}
    out = []
    for k, label in CONTEXT_KEYS:
        v = gi.get(k) if isinstance(gi, dict) else None
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out.append({"key": k, "label": label, "value": round(v, 3), "group": "Saved with this forecast"})
    return {"rows": out}


def _forecast_team_market(saved, forecast, card, grade_inputs):
    """Only the source of the displayed CS2 forecast price, never the fallback's skipped quote.

    The in-memory card is refreshed more often than the saved forecast. Grader stores
    its win chance rounded to three decimals. Only annotate that value when it agrees.
    """
    gi = saved.get("gi")
    if not isinstance(gi, dict) or not forecast:
        return None
    p = gi.get("p_team_market")
    if type(p) not in (int, float) or not 0 <= p <= 1:
        return None
    factor = next((f for f in grade_inputs.get("factors", ()) if f.get("id") == "p_team_market"), None)
    if not factor:
        return None
    if factor.get("live"):
        perf = gi.get("perf")
        context = perf.get("match_context") if isinstance(perf, dict) else None
        if not isinstance(context, dict) or context.get("price") != p:
            return None
    price = (card or {}).get("p_win")
    out = {"card_matches": type(price) in (int, float) and price == round(p, 3)}
    pv = gi.get("odds_provenance")
    if not isinstance(pv, dict):
        return out
    selected = pv.get("selected")
    sources = {"thunderpick": "Thunderpick", "polymarket": "Polymarket", "oddspapi": "OddsPapi"}
    raw = pv.get("p_team")
    if (not isinstance(selected, str) or selected not in sources or type(raw) not in (int, float)
            or (factor.get("live") and context.get("source") != selected)
            or not 0 <= raw <= 1 or round(raw, 6) != p):
        return out
    out["source"] = sources[selected]
    at = pv.get("retrieved_at")
    if isinstance(at, str) and "T" in at:
        read, logged = _ts(at), _ts(forecast.get("logged_at"))
        if read and logged and read <= logged:
            out["retrieved_at"] = read.isoformat()
    return out


def _line_body(srv, book, rid, snap=None):
    snap = _SNAP if snap is None else snap
    x = snap["index"].get((book, rid))
    if x is None:
        return 404, {"error": "not found"}
    tm = _Steps()
    try:
        return _line_body_timed(srv, x, tm, snap)
    finally:
        tm.done("cs2")


def _line_body_timed(srv, x, tm, snap=None):
    snap = _SNAP if snap is None else snap
    fc = forecast_for(srv, x)
    tm.mark("forecast")
    rec = cs2_personal.card(srv, record_of(x), x, snap)
    prop_key = (rec["event"]["id"], rec["player"]["key"], x.get("prop"), x.get("scope") or "12")
    books = []
    for bk, i in snap["props"].get(prop_key, []):
        o = snap["index"].get((bk, i))
        if o is not None:
            r = record_of(o)
            books.append({"platform": bk, "platform_label": LABEL.get(bk, bk), "row_id": i, "key": r["key"], "line": o.get("line"), "line_type": line_type_of(o),
                          "over": r["offer"]["over"], "under": r["offer"]["under"], "seen_at": r["offer"]["seen_at"],
                          # rf-1205: a held role-change headshot line carries no side or chance anywhere in the doc
                          "scout_side": None if r["scout"].get("hold") else _side(o), "p_side": None if r["scout"].get("hold") else o.get("p"),
                          "grade": r["scout"]["grade"]})
    ctx, saved = {}, {}
    try:
        saved = _saved(srv, fc)
        ctx = _context(srv, fc, saved)
    except Exception:
        ctx = {}
    # last-1231: the saved forecast or its inputs could not be read now (every place busy, a locked file). A row that exists is never {}.
    _LINE_TL.fc_busy = fc.get("state") == "busy" or fc.get("state") == "ok" and not saved
    tm.mark("saved")
    forecast = None
    if fc.get("state") == "ok":
        forecast = {"id": fc.get("id"), "logged_at": fc.get("logged_at"), "model_version": fc.get("model_version"),
                    "p_saved": None if rec["scout"].get("hold") else fc.get("p_pick")}     # rf-1205: held line, no chance
    ser = _history(srv, x)                             # the chart: only when it reproduces the saved L10
    full = _history(srv, x, full=True)                 # the cached year (one read serves both): H2H and stats
    if full is None and STAT_COL.get(x.get("prop")):   # ct-1204: no year (no free slot / a failed read, here or in the member read
        _LINE_TL.hist_busy = True                      # this one waited on): the doc is kept 2 s, never a chartless copy for 15
    full = full or {}
    tm.mark("history")
    if full.get("stats"):
        ctx = {"rows": full["stats"] + (ctx or {}).get("rows", [])}
    hist = {"tally": rec["history"]["l10"], "avg": rec["history"]["avg"], "series": ser}
    import card_sample
    mt = card_sample.matching(full.get("ser"))          # ar-1130: completed results of this stat and maps in the cached year
    if mt:
        hist["matching"] = mt
    if not ser and full.get("ser"):
        # v3 HLTV only (v3_hltv.py / web/v3/player.js): the saved L10 (BO3.gg + HLTV) is not reproduced by HLTV, so the v3 card counts
        # his HLTV results from these (the same cached year, no read). The classic card does not read this field.
        hist["hltv_series"] = full["ser"][:20]
    closing = _closing(srv, x, full) if os.environ.get("SCOUT_CLOSING_LINES") == "1" else None
    if closing:
        hist["closing"] = closing                      # SCOUT_CLOSING_LINES: only when a past game has a saved closing line
    tm.mark("closing")
    if os.environ.get("SCOUT_LINE_HISTORY") == "1":     # lh-1 (workspace_linehist.py): every app's moves + closing markers, display only
        _line_history(srv, x, prop_key, full, hist, snap)
    tm.mark("line_history")
    card = _cs2_card(x, saved)
    tm.mark("cs2_card")
    h2h = _core_h2h(srv, x, rec["player"]["opponent"], x.get("line"), full=full, team_core=True) if full.get("ser") else None
    tm.mark("h2h")
    mch = _map_chances(x, saved)
    tm.mark("map_chances")
    doc = {"record": rec, "forecast": forecast, "history": hist,
           "h2h": h2h,
           "books": books, "context": ctx, "market": _market(x), "map_chances": mch,
           "cs2_card": card, "veto": _veto(x)}
    if _book(x) == "underdog" and (snap.get("feeds") or {}).get("underdog", {}).get("state") == "ok":
        import underdog
        if ladder := underdog.price_ladder(x):
            doc["price_ladder"] = ladder
    if getattr(srv, "BOARD", None):
        import cs2_member_positions
        if alt := cs2_member_positions.comparison(srv.BOARD, x, rec):
            doc["map_projection"] = alt
    tm.mark("veto")
    gin = _grade_inputs(x, rec, saved, card)
    if gin:
        doc["grade_inputs"] = gin               # "Behind the grade" (card_grade_inputs.py): the record's numbers + the saved forecast's inputs
        if team_market := _forecast_team_market(saved, forecast, card, gin):
            forecast["team_market"] = team_market
    if os.environ.get("SCOUT_LINE_USUAL") == "1":
        luv = _line_usual(x, hist.get("line_history"))
        if luv:
            doc["line_vs_usual"] = luv          # lu-1 (cs2_line_usual.py): line vs usual + the pre-game change, weight 0
            try:
                import card_grade_inputs        # the card contract: the member-safe item only (or none)
                try:
                    card_grade_inputs.attach_line_vs_usual(doc, start=x.get("start") or x.get("match_start"))
                except TypeError:               # the contract before it took the event start
                    card_grade_inputs.attach_line_vs_usual(doc)
            except Exception:
                doc.pop("line_vs_usual", None)
    tm.mark("grade_inputs_usual")
    return 200, doc


def _line_usual(x, lh):
    """lu-1: the background pass's block for this row and line (a dict lookup), served only when it is the card's own "Avg
    closing line" tile number (the pass computes it with the tile's code). No read of its own; None = no block."""
    try:
        import cs2_line_usual
        return cs2_line_usual.card_block(x, lh)
    except Exception:
        return None


def line_usual_inputs(srv, x, warm=False):
    """lu-1 background pass (cs2_line_usual.refresh, never a member request): the "Avg closing line" tile's own inputs for this
    board row - the card's cached HLTV year (peek: no HLTV read) and the closing rows under the card's shared key. When the year
    is not cached: {"cold": True, "closing": rows} (lc-3: the pass re-validates its persisted tile against those rows; the
    closing rows are a local indexed read under the card's shared key, never an HLTV read). warm=True (lc-4, the pass's bounded
    recompute only): the year is read through the card's own shared path (_history, its slots and its cache), so the card and the
    pass share that one read."""
    import closing_lines as cl
    args = (cl.norm(_nick(x)), x.get("prop"), str(x.get("scope") or "12"), _book(x), line_type_of(x))

    def closing():
        return srv.shared(("ws_closing",) + args, lambda: (200, cl.rows_for(*args)), ttl=cl.CACHE_TTL)[1] or []
    full = _history(srv, x, full=True, peek=not warm)
    if not isinstance(full, dict):
        return {"cold": True, "closing": closing()}
    # lc-4: the closing rows ride along even with an empty series, so the baseline knows every prior closing it had live (an
    # empty series used to store none, and the next cold pass took them all for newer events)
    return {"ser": full.get("ser") or [], "mids": full.get("mids") or [], "closing": closing()}


def _grade_inputs(x, rec, saved, card):
    """The card's "Behind the grade" block (card_grade_inputs.cs2) from what this doc already read: no read of its own. Display
    only; None = no block (and never a failed /line)."""
    try:
        import card_grade_inputs
        return card_grade_inputs.cs2(x, rec, saved, card)
    except Exception:
        return None


def _cs2_card(x, saved):
    """The classic card's panels for this line (cs2_card_ctx: copied when the board graded it), else the few its saved forecast holds.
    Display only - never a grade input. None = no panels."""
    try:
        import cs2_card_ctx
        return cs2_card_ctx.get(x.get("id")) or cs2_card_ctx.from_inputs((saved or {}).get("gi"))
    except Exception:
        return None


def _veto(x):
    """The classic card's map-veto panel (veto_serve: the background's stored answer for this match, a dict lookup). Display only."""
    try:
        import veto_serve
        return veto_serve.for_match(x.get("match_id")) if x.get("match_id") else None
    except Exception:
        return None


def _closing(srv, x, full):
    """L10 vs closing (SCOUT_CLOSING_LINES): the player's last 10 results, each against the closing line this platform's board
    showed at that match's lock (closing_lines.py, saved once, append-only). One bounded indexed read per player / stat / maps /
    platform, shared by every member for closing_lines.CACHE_TTL seconds. None = no block (no game has a saved closing line)."""
    try:
        import closing_lines as cl
        if not full or not full.get("ser") or not full.get("mids"):
            return None
        args = (cl.norm(_nick(x)), x.get("prop"), str(x.get("scope") or "12"), _book(x), line_type_of(x))
        rows = srv.shared(("ws_closing",) + args, lambda: (200, cl.rows_for(*args)), ttl=cl.CACHE_TTL)[1]
        import workspace_linehist                      # r5: the tile's eligibility lookup (void / rescheduled out), a dict lookup
        return cl.l10_vs_closing(full["ser"], full["mids"], rows or [], platform_label=LABEL.get(_book(x), _book(x)), book=_book(x),
                                 ineligible=workspace_linehist.sided(x, rows or [], workspace_linehist._ineligible_for(x)))
    except Exception:
        return None


def _line_history(srv, x, prop_key, full, hist, snap=None):
    """SCOUT_LINE_HISTORY: the card's line history (one line per app) and closing markers. Never breaks /line."""
    try:
        import workspace_linehist
        import closing_lines as cl
        snap = _SNAP if snap is None else snap
        sib = [snap["index"].get(k) for k in snap["props"].get(prop_key, [])]
        args = (cl.norm(_nick(x)), x.get("prop"), str(x.get("scope") or "12"), _book(x), line_type_of(x))
        lh = workspace_linehist.block(srv, x, sib, full, args)
        if lh:
            hist["line_history"] = lh
        if "closing" not in hist:                      # L10 vs closing beside L10 vs current, from saved closing lines
            c = _closing(srv, x, full)
            if c:
                hist["closing"] = c
    except Exception:
        pass


def _map_chances(x, saved=None):
    """HLTV map chances for the row's match: hltv_mapchances.map_chances_display, the same cached answer as the classic card
    (waits at most 0.5 s). None = no block. grade_use (map_weighted.saved_status, from the saved forecast this card shows):
    "HLTV map chances used" + capture time when they fed that grade, otherwise "Shadow only - not in this grade" with the vm-2
    projection logged on that forecast beside the live one."""
    try:
        import mapchances
        block = mapchances.for_match(x.get("match_id"))
    except Exception:
        return None
    if not saved or saved.get("gi") is None:
        return block
    try:
        import map_weighted
        use = map_weighted.saved_status(saved.get("gi"), saved.get("shadow"), saved.get("lambda"))
        if use.get("used") and block is None:
            block = map_weighted.block_from_record(saved["gi"].get("map_weighted"))
        if block is not None:
            block = dict(block, grade_use=use)
            if use.get("used"):
                block.update(weight=1, note=None)
    except Exception:
        pass
    return block


# ---------------------------------------------------------------------------------------------------------------- responses

def _entry(body, rev):
    """(bytes, gzipped, etag, revision). A compressed body keeps only its compressed copy, which is what 700 members can afford."""
    etag = '"' + hashlib.blake2b(body, digest_size=12).hexdigest() + '"'
    return (gzip.compress(body, 6, mtime=0), True, etag, rev) if len(body) >= 1024 else (body, False, etag, rev)


def _send_private(h, srv, ent):
    data, gz, etag, _ = ent
    use = gz and srv.accepts_gzip(h.headers.get("Accept-Encoding"))
    hdr = {"Cache-Control": srv.MEMBER_CACHE, "Vary": "Accept-Encoding", "ETag": etag[:-1] + '-gz"' if use else etag}
    if srv.etag_matches(h.headers.get("If-None-Match"), etag):
        return h.send(304, b"", "application/json", hdr)
    if use:
        hdr["Content-Encoding"] = "gzip"
    return h.send(200, gzip.decompress(data) if gz and not use else data, "application/json", hdr)


def _read_json(h, srv, n):
    raw = h.rfile.read(n)
    try:
        d = json.loads(raw, parse_constant=srv._no_json_constant)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None
    return d if isinstance(d, dict) else None


def _shallow(v):
    """No deeper than STATE_MAX_DEPTH. Saved state is read and written back whole, so it must never be too deep to encode."""
    stack = [(v, 1)]
    while stack:
        x, depth = stack.pop()
        if isinstance(x, (dict, list)):
            if depth > STATE_MAX_DEPTH:
                return False
            stack.extend((y, depth + 1) for y in (x.values() if isinstance(x, dict) else x))
    return True


def _limited(h, srv, bucket, member, limit):
    """Every call counts. A repeated idem key is not free here: only a press that already has receipts answers without work, and
    that answer sits behind this limit too."""
    if srv.studio_rate_ok(member, None, bucket=_HITS[bucket], limit=limit):
        return False
    h.send(429, {"error": f"Too many requests. The limit is {limit} a minute."})
    return True


def _member_labels_on():
    """ml-1204 (sports/member_labels.py, default ON): member pages print no hedge / status placeholders. Off (either flag = 0) the
    /me features carry old_member_labels so the hub prints the old wording; ON the /me answer is unchanged. Same rule as
    sports.member_labels.on() (root modules never import sports/ - sports/tests/test_sports_isolation.py)."""
    return not any((os.environ.get(k) or "").strip().lower() in ("0", "false", "off", "no")
                   for k in ("SPORTS_MEMBER_LABELS_1204", "SCOUT_MEMBER_LABELS_1204"))


def _reviews_page_on():
    import reviews
    return reviews.page_on()


def draft_terms_on():
    return os.environ.get("SCOUT_DRAFT_TERMS", "").strip() == "1"


def ui_1209_features():
    """ui-1209 (owner 2026-12-09 "UI upgrades, auto build upgrades"), member display only, each part ON by default (=0 turns it off):
      SCOUT_BOARD_1209      board: one-tap quick filters on the toolbar (the hub's own Minimum grade / Starts within 1h / Line moved /
                              Watchlist controls) and a bump chip (the line's move from its opening line) on rows;
      SCOUT_AUTOBUILD_1209    Auto-build: each generated leg shows its board letter, stake and bump; the batch line counts Overs / Unders;
                              a short batch offers one-click ways out (fewer picks, the other platform) from the server's own counts;
                              the sport boxes show each sport's current lines.
    Nothing here changes a chance, side, letter, stake or which legs a batch holds. =0 = the pre-1209 pages (rollback)."""
    out = {k: True for k, env in (("board", "SCOUT_BOARD_1209"), ("autobuild", "SCOUT_AUTOBUILD_1209")) if os.environ.get(env, "1").strip() != "0"}
    return {"ui_1209": out} if out else {}


def get_me(h, srv, q, member, scratch, name):
    import iphone_welcome
    import market_column
    import community_slips
    import research_focus
    import research_pool
    import workspace_alerts
    import workspace_market_edge
    import card_books
    session = (getattr(h, 'member', lambda: None)() or {}) if member and not scratch and not smoke_ns.active() else {}
    apple_member = session.get("ok") and session.get("billing_provider") == "apple"
    demo = _demo_session(session)
    parity = board_parity.features()
    if demo and "parity" in parity:
        parity = {"parity": {k: v for k, v in parity["parity"].items() if k != "report"}}
    welcome = not scratch and member and iphone_welcome.eligible("/", "", getattr(h, "headers", {}).get("User-Agent"))
    expansion = [s for s in ('soccer', 'tennis') if os.getenv(f'SCOUT_{s.upper()}_ENABLED') == '1']
    sports, new = access(h, srv, q), {}
    __import__("league_ready").used()                   # boards-1223: the app was opened, a league is tapped next
    notify = {} if demo else __import__("notify").features(h, member, scratch, data_dir())
    if notify:
        __import__("notify").opened(data_dir(), member, session.get("user"), [s for s, yes in sports.items() if yes])
    discovery_pending, again = False, set()
    if _new_on():
        # ns-member-1: a switched-on new sport is listed (tab + label) only while its snapshot is current and not empty - never an
        # empty tab. One shared read per sport per 20 s (single flight); a missing / stale snapshot drops the tab, as a failed read.
        import workspace_newsports as wn
        listed, discovery_pending = wn.inventory(srv, [s for s in _new_on() if sports.get(s)], 1.5, again)
        for s in _new_on():
            if sports.get(s) and s in listed:
                new[s] = wn.LABEL[s]
            else:
                sports.pop(s, None)
    return h.send(200, {"member": member, "name": name, "scratch": scratch, "sports": sports, "rules_version": rules.RULES_VERSION,
                        "owner": not demo and (bool(scratch) or bool(h._sports_owner())),
                        "features": {"workspace_v2": os.environ.get("SCOUT_WORKSPACE_V2") == "1",
                                     **({"iphone_welcome": True} if welcome else {}),
                                     **({"exchange_filters": True, **({"novig_quotes": True} if __import__("novig_quotes").enabled() else {})} if any(sports.values())
                                        and os.getenv("SCOUT_RESEARCH_1220") != "0" and market_column.enabled()
                                        and _v3_request(h) else {}),
                                     **({'expansion_sports': expansion} if expansion else {}),
                                     **({'new_sports': new} if new else {}),
                                     **({'discovery_pending': True} if discovery_pending else {}),
                                     **({'sport_recheck': sorted(again)} if again else {}),      # a link that names one is worth one more /me
                                     **({'sport_discovery': True} if sports.get('nba') and _new_on() else {}),
                                     "public_record": os.environ.get('SCOUT_PUBLIC_RECORD') == '1' and srv.record_page_on(),
                                     **({"reviews": True} if not demo and _reviews_page_on() else {}),
                                     **({"demo_member": True, "community_read_only": True, "community_demo": True} if demo else {}),
                                     "background_alerts": not demo and not apple_member and bool(workspace_alerts.configured()),
                                     **notify,
                                     **({"apple_member": True} if apple_member else {}),
                                     **({"old_member_labels": True} if not _member_labels_on() else {}),   # ml-1204 rollback only
                                     "market_tools": os.getenv('SCOUT_MARKET_TOOLS')=='1', "book_links": bool(srv.PP_OPEN_LINK),
                                     **({"ui_tokens": True} if os.getenv('SCOUT_UI_TOKENS', '').strip() == '1' else {}),
                                     **({"genie": True} if os.environ.get("SCOUT_GENIE") == "1" else {}),
                                     **({"genie_ai": __import__("genie_ai").permission(data_dir(), member)} if _genie_asks_google(h) else {}),   # "ask" / "yes" / "no"
                                     **({} if __import__("card_ready").on() else {"cards_ready": False}),   # cards-1222: absent = on
                                     **({} if os.environ.get("SCOUT_POLISH_0101", "1").strip().lower() not in ("0", "false", "no", "off") else {"polish_0101": False}),   # polish-0101: absent = on
                                     **({"qol": True} if __import__("ui_v3").qol_on() else {}),   # qol-1223: rollback SCOUT_QOL_1223=0
                                     **({"my_sports": True} if __import__("ui_v3").my_sports_on() else {}), **({"my_sports_ask": True} if __import__("ui_v3").my_sports_ask_on() else {}),   # my-sports-1223: rollback SCOUT_MY_SPORTS=0
                                     **({"tools_new": True} if __import__("ui_v3").tools_new_on() else {}),   # tools-new-1224: rollback SCOUT_TOOLS_NEW=0
                                     **({"tour": True} if _tour_on() else {}),   # tour-1220: absent when SCOUT_TOUR=0, so /me is as before
                                     **({"slip_rules": sq.page_rules()} if sq.quality_v2_on() else {}),   # V2: "Build around this" follows the server's cut
                                     **({"ga_guards": True} if ga_client_guard_on() else {}),   # ga-guards-1221: rollback SCOUT_GA_CLIENT_GUARD=0
                                     **({"genie_persona": True} if os.environ.get("SCOUT_GENIE") == "1" and os.environ.get("SCOUT_GENIE_PERSONA") == "1" else {}),
                                     **__import__("archive_api").features(),   # [arch-1 line-timeline-1220] archive_1220
                                     **_extra_books(), **parity, **ui_1209_features(), **build_modes.features(sports),
                                     **({"focus_tools": True} if research_focus.enabled() and _v3_request(h) else {}),
                                     **({"onetime_room": True} if os.getenv("SCOUT_WB_ONETIME") == "1"
                                        and os.getenv("SCOUT_RESEARCH_1220") != "0" and _v3_request(h)
                                        and not scratch and not smoke_ns.active() and not h.load_test() else {}),
                                     **({"community_slips": True} if community_slips.enabled() and _v3_request(h) else {}),   # community-1223
                                     **({"view_build": [s for s in gen_sports_list() if sports.get(s)]}
                                        if research_pool.enabled() and _v3_request(h) else {}),
                                     **({"pickem_ev": True} if os.getenv("SCOUT_PICKEM_EV", "").strip() == "1" else {}),
                                     **(workspace_market_edge.features() if workspace_market_edge.enabled() else {}),
                                     **(card_books.features() if card_books.on() else {}),   # bl-1222: rollback SCOUT_BOOKS_ON_CARDS=0
                                     **({"grade_every": True} if grade_every.enabled() else {}),     # ap-1: rollback SCOUT_GRADE_EVERY=0
                                     **({"every_stake": True} if grade_every.enabled() and units_all.every_stake_on() else {}),   # everystake-0101 (owner Jan 1, 2027: every prop a unit and a grade): what the page prints; selection keeps the model stake
                                     **({"price_guard": True} if offer_sizing.enabled() else {}),
                                     **({"selection_price": True} if offer_sizing.selection_enabled() else {}),
                                     **({"ab_letters": True} if sq.letters_on() else {}),            # ab-page-0101: rollback SCOUT_AB_LETTERS_0101=0
                                     **({"draft_terms": True} if draft_terms_on() else {}),
                                     **({"entry_check": True} if os.getenv("SCOUT_ENTRY_CHECK") == "1" else {}),
                                     **({"gen_all": True} if gen_sports.on() else {}),               # gen-1: rollback SCOUT_GEN_ALL_SPORTS=0
                                     **({"gen_board": True} if gen_sports.board_on() else {}),       # gen-2: rollback SCOUT_GEN_BOARD_LETTERS=0
                                     **({"every_track": True} if every_track.on() else {}),          # et-1: rollback SCOUT_EVERY_TRACK=0
                                     **({"board_h2h": _board_columns(srv)} if workspace_h2h.board_enabled() else {})}})


def ga_client_guard_on():
    """ga-guards-1221 (default on; rollback SCOUT_GA_CLIENT_GUARD=0 = /me without features.ga_guards, the page as #499 left it):
    the page never puts a ga row (scout.ga, a grade-only 0U letter, or research-only and not slip_ok - flags present or not) on an
    automated path (Build from this view, Build around this) or in a Live highlight / bell alert. A member's own Add stays open
    where the server tracks the row (manual_track, or no flags at all), at 0U with no EV."""
    return os.environ.get("SCOUT_GA_CLIENT_GUARD", "1").strip().lower() not in ("0", "false", "off", "no")


def _tour_on():
    """tour-1220: the member walkthrough + guide (ui_v3.tour_on, SCOUT_TOUR, default on). The hub defines its read-only /me getter
    (window.GraderMe) only when /me carries features.tour, so with the flag off the page has none."""
    import ui_v3
    return ui_v3.tour_on()


def _board_columns(srv=None):
    """SCOUT_BOARD_H2H: the break-even the board's Edge column compares with. Underdog standard 2-pick at a 1.0x pick only, from the
    gradecore payout table; any other book, entry or multiplier has no published per-pick break-even here, so it shows no edge.
    edge_cells: the CS2 model-version x stat x period chance bands that pass the slip's settled-results check
    (rules.edge_cells, keyed tag|stat|period like the hub row); the board shows an edge only inside them, so it never shows
    an edge the slip refuses. LoL, NBA and NFL never get one (rules.EV_NOT_VALIDATED). Any failure: no cells, no edge."""
    from gradecore import payouts
    cells = {}
    if srv is not None and not lc.contained("cs2"):        # lc-1: a held leg has no rating, so no edge either
        try:
            for k, bands in rules.edge_cells(_gate(srv), time.time()).items():
                tag, prop, scope = k.rsplit("|", 2)
                cells[f"{tag}|{prop}|{SCOPE.get(scope, (scope,))[0]}"] = bands
        except Exception:
            cells = {}
    return {"ud_standard_break_even": payouts.break_even("underdog", "standard", 2), "entry": "Underdog standard 2-pick",
            "source": payouts.UD_SOURCE, "read_at": payouts.UD_READ_AT,
            "edge_cells": cells, "min_chance": rules.EV_MIN_CHANCE}


def _parity_cells(srv, tags=None):
    """SCOUT_PARITY_* rows: rules.edge_cells, raw tag|prop|scope keys (leg_edge_ok's). Held CS2 letters or any failure: none,
    so no row is rated. Read once per board build, from the same cached gate the slip check uses."""
    if lc.contained("cs2"):
        return {}
    try:
        return rules.edge_cells(_gate(srv, tags), time.time())
    except Exception:
        return {}


def _parity_rated(x, rec, cells):
    """True only where the live slip check would rate this single CS2 leg (rules.leg_edge_ok: half-point line, saved chance
    at 57%+ on Grader's side, a 1.0x pick, a chance band that passed the settled-results check) and its letter is not held."""
    if not cells or rec["scout"].get("letter_held") or not rec["scout"].get("side"):
        return False
    side = rec["scout"]["side"]
    leg = {"sport": "cs2", "line": x.get("line"), "p": x.get("p"), "on_side": True,
           "multiplier": x.get("higher") if side == "over" else x.get("lower"), "tag": x.get("graded_model"),
           "prop": x.get("prop"), "scope": x.get("scope") or "12"}
    return rules.leg_edge_ok(leg, cells)


def _extra_books():
    """SCOUT_BOOK_<PROVIDER> (each default off): the extra books the board's book toggle offers. All off = no key at all."""
    import book_providers
    if not book_providers.enabled_ids():
        return {}
    return {"extra_books": book_providers.features()}


def get_market_column(h, srv, q, member, scratch, name):
    """mcol-1 (A3 coverage 2026-12-20): Prediction Markets + fair % columns for one sport's board (market_column; display only, one
    shared build per sport). SCOUT_MARKET_COLUMN=0 = the unknown-route answer."""
    import market_column
    sport = _sport_q(h, srv, q)
    if not market_column.enabled() or sport is None:
        return h.send(404, {"error": "not found"})
    if q.get("view") == "pages":
        return market_column.send_page(h, srv, sport, q)
    st, body = market_column.board(srv, sport)
    # one gzip copy + ETag per shared build (a full NFL board's column is ~4 MB raw / ~130 KB gzip): 700 members never each compress it
    return h.send_shared(("ws_market_column", sport), st, body, keep=60)


def get_book_board(h, srv, q, member, scratch, name):
    """One extra book's display lines for one sport (workspace_books). Provider off = the unknown-route answer."""
    import book_providers
    import workspace_books
    pid, sport = q.get("book"), _sport_q(h, srv, q)
    if not isinstance(pid, str) or pid not in book_providers.providers() or not book_providers.enabled(pid):
        return h.send(404, {"error": "not found"})
    if sport is None or sport not in book_providers.providers()[pid]["sports"]:
        return h.send(404, {"error": "not found"})
    book_providers.start(data_dir())
    cur = q.get("cursor")
    if cur is not None:
        # audit-nbacap-1210: the next page of this book's rows the NBA / NFL board's row cap left out (workspace_books.cut_page)
        if not isinstance(cur, str) or not cur.isdigit() or len(cur) > 6 or int(cur) > workspace_books.CUT_PAGE * workspace_books.CUT_PAGES_MAX:
            return h.send(400, {"error": "bad cursor"})
        if sport not in ("nba", "nfl") or book_providers.providers()[pid].get("source") != "sports_service":
            return h.send(404, {"error": "not found"})
        st, body = workspace_books.cut_page(srv, sport, pid, int(cur))
        return h.send(st, _member_tab(sport, f"{pid}#{cur}", st, body), "application/json")
    st, body = workspace_books.board(srv, sport, pid)
    return h.send_shared(("ws_book_board", sport, pid), st, _member_tab(sport, pid, st, body))     # boards-1223: compressed once, for all


def _member_tab(sport, book, st, body):
    """ap-1: an extra app's tab with the grades and stakes the board shows for the same props."""
    return grade_every.board_body(sport, body, book) if st == 200 else body


BOOK_LINES_TTL = 30
# health-5 (qa-1210): past its 30 s the last count is served at once for up to this long while one background build replaces it
# (server.shared stale=). A cold build walks every enabled book x sport board (DraftKings NBA alone is a 16 MB build) and took
# 8-12 s live for a 0.5 KB answer, on the member who happened to ask. The hub reads it every 120 s; a count is at most 300 s old.
BOOK_LINES_STALE_S = 270


BOOK_LINES_KEEP_S = 600                               # a last good count stands in for a blipped feed this long, then it is left out
_BOOK_LINES_GOOD = {}                                 # (pid, sport) -> (count, epoch) - the last count read from a healthy feed
_BOOK_LINES_AT = {}                                   # (pid, sport) -> the last feed read time (ISO) a build reported


def settlement_confirmed(book, sport):
    """Shared web-side settlement registry for coverage and exact-line audits."""
    from gradecore import book_rules
    return book_rules.confirmed(book, sport)


def _book_about(pid, p, sports):
    """audit-books-1210: what kind of line a book gives and which price tools may use it, from the tools' own gates (never a guess):
    group "reference" (ESPN-reported DraftKings props: no side, never a price input), "pickem" (a DFS app's multipliers / prices: shown
    on its tab, never a standalone bet, slips stay PrizePicks / Underdog) or "sportsbook". "priced" = the sports where this sportsbook's
    own prices can be a Price check single bet or a both-sides leg: a sports-service book whose price is comparable, not board-only,
    one a US member can place (workspace_markets.NOT_FOR_US) and whose own settlement rule was read (book_rules.confirmed)."""
    import workspace_markets
    group = "reference" if p.get("source") == "espn_reference" else "pickem" if p.get("kind") == "pickem" else "sportsbook"
    priced = []
    if (group == "sportsbook" and p.get("source") == "sports_service" and p.get("price_comparable", True) is not False
            and not p.get("board_only") and pid not in workspace_markets.NOT_FOR_US):
        plats = p.get("platforms") or ([] if p.get("platform_prefix") else [pid])
        priced = [s for s in p["sports"] if s in sports and (not plats or any(settlement_confirmed(b, s) for b in plats))]
    return {"group": group, "priced": priced}


# A cold count may take longer than the page's request deadline. Modern
# readers share the ordinary producer. No second answer cache or extra TTL.
_BOOK_READ_WAIT = .25
_BOOK_READ_LIMIT = 2
_BOOK_READ_LOCK = threading.Lock()
_BOOK_READS = {}


class _BooksPending(Exception):
    pass


class _BookRead:
    """Only the shared count lookup is bounded. Dabble still chooses and
    rechecks the publication key, including every deadline and withdrawal.
    """
    def __init__(self, srv):
        self.srv = srv
        self.owner = threading.current_thread()
        self.end = time.monotonic() + _BOOK_READ_WAIT

    def _remaining(self):
        return max(0., self.end - time.monotonic())

    def _lookup(self, key, ttl):
        """Join an old client's producer too. A retained body beyond its
        normal TTL needs shared() to initiate its usual background refresh.
        """
        srv = self.srv
        lock = getattr(srv, "_RG", None)
        if lock is None:
            return None, None
        if not lock.acquire(timeout=self._remaining()):
            return (503, None), None
        try:
            hit = srv._RESULTS.get(key)
            active = srv._INFLIGHT.get(key)
            failed = srv._RESULTS.get(("!fail", key))
        finally:
            lock.release()
        now = time.time()
        failed = failed and now < failed[3]
        if hit and hit[1] == 200 and hit[0] <= now < hit[3]:
            # An existing refresh or its backoff already owns the stale window.
            if now - hit[0] < ttl or active or failed:
                return (200, hit[2]), None
        elif failed:
            return (503, None), None
        return None, active

    def shared(self, key, compute, **options):
        # A poll-only Dabble change already runs on its one background thread.
        if threading.current_thread() is not self.owner:
            return self.srv.shared(key, compute, **options)
        import contextvars
        cache_key = smoke_ns.shared_key(key)
        if not _BOOK_READ_LOCK.acquire(timeout=self._remaining()):
            return 503, None
        try:
            answer, existing = self._lookup(cache_key, options["ttl"])
            if answer is not None:
                return answer
            job = _BOOK_READS.get(cache_key)
            if existing is None and job is None:
                if len(_BOOK_READS) >= _BOOK_READ_LIMIT:
                    return 503, None
                job = _BOOK_READS[cache_key] = threading.Event()
                job.answer = (503, None)

                def build():
                    try:
                        job.answer = self.srv.shared(key, compute, **options)
                    except Exception:
                        pass  # shared keeps its usual failure backoff
                    finally:
                        with _BOOK_READ_LOCK:
                            _BOOK_READS.pop(cache_key, None)
                        job.set()
                try:
                    threading.Thread(target=contextvars.copy_context().run, args=(build,),
                                     daemon=True, name="book-count").start()
                except Exception:
                    _BOOK_READS.pop(cache_key, None)
                    return 503, None
        finally:
            _BOOK_READ_LOCK.release()
        event = job or existing
        if not event.wait(self._remaining()):
            raise _BooksPending
        if job is not None:
            return job.answer
        answer, _ = self._lookup(cache_key, options["ttl"])
        return answer or (503, None)


def _book_lines(srv, sports, *, ready=False):
    """{as_of, books: {pid: {sport: open lines}}} for every enabled extra book on each of these sports it lists, counted from the same
    shared book-board build members read (workspace_books.board, single flight, TTL 30 s; the count is noted beside the build, so
    nothing is parsed twice), so this adds no provider request. Only lines whose match has not started count (the board's own rule).
    A failed build or an unhealthy feed is unknown, never 0 (transient-failure rule): the last good count stands in for up to
    BOOK_LINES_KEEP_S, otherwise that book and sport are left out and the hub keeps what it had. One shared build per sport set."""
    import book_providers
    import workspace_books

    def compute():
        out, kept, feeds, about = {}, {}, {}, {}
        for pid in book_providers.enabled_ids():
            p = book_providers.providers()[pid]
            try:
                about[pid] = _book_about(pid, p, sports)
            except Exception:                              # noqa: BLE001 - a missing rule table never hides the counts
                pass
            for sport in p["sports"]:
                if sport not in sports:
                    continue
                # Earlier books can take seconds on a cold process. Check
                # this tab's lines against its own clock and lock times.
                now = time.time()
                try:
                    n = workspace_books.open_lines(srv, sport, pid, now)
                except Exception:                          # noqa: BLE001 - one book failing never hides the others
                    n = None
                # audit-books-1210: the feed state (why a book shows nothing) and its last read time, noted beside the build
                # open_lines just read (no second build). No count with a healthy note = this build failed and the note is an
                # older build's: no state is named then (never "0 lines"), only the last read time it knew.
                state, at = workspace_books.feed_note(sport, pid)
                if n is None and state in workspace_books.HEALTHY:
                    state = None
                if at:
                    _BOOK_LINES_AT[(pid, sport)] = at
                f = {k: v for k, v in (("state", state), ("at", at or _BOOK_LINES_AT.get((pid, sport)))) if v}
                refs = workspace_books.comparison_refs(sport, pid, n, now)
                if refs:
                    f["also_on_board"] = refs
                if pid == "dabble" and n:
                    ends = book_providers.state("dabble").get("deadlines") or {}
                    end = next((d for d in ends.get(sport, ()) if d > now), None)
                    if end:
                        f["expires_at"] = datetime.fromtimestamp(end, timezone.utc).isoformat()
                if f:
                    feeds.setdefault(pid, {})[sport] = f
                if n is not None:
                    _BOOK_LINES_GOOD[(pid, sport)] = (n, now)
                else:
                    g = _BOOK_LINES_GOOD.get((pid, sport))
                    n = g[0] if g and now - g[1] <= BOOK_LINES_KEEP_S else None
                    if n is not None:
                        # qa-boards-1210 (boards-3): this count is the last good one, not today's board (the feed is stale / failing
                        # now, so the book's tab lists no line). Named, so the hub keeps the book's pill (books-3, transient-failure
                        # rule) but never shows a count for a tab it cannot fill ("BV 609" beside an empty Bovada tab).
                        kept.setdefault(pid, []).append(sport)
                if n is not None:
                    out.setdefault(pid, {})[sport] = n
        doc = {"as_of": datetime.now(timezone.utc).isoformat(timespec="seconds"), "books": out, "feeds": feeds, "about": about}
        if kept:
            doc["kept"] = kept
        return 200, json.dumps(doc, separators=(",", ":")).encode()
    return book_providers.shared_with_dabble(_BookRead(srv) if ready else srv, ("ws_book_lines", tuple(sports)), compute, sports,
                                              ttl=BOOK_LINES_TTL, stale=BOOK_LINES_STALE_S)


def get_book_lines(h, srv, q, member, scratch, name):
    """Which extra books have lines on which of this member's sports right now: the hub's book toggle shows a book on a sport tab
    only when it has lines there (owner 2026-11-05: no FanDuel / BetRivers on the CS2 or LoL tab). Built only for the sports this
    member sees (one shared build per sport set). A count of 0 is a real answer from a healthy feed; a book or sport left out is
    unknown right now. Every provider off = the unknown-route answer."""
    import book_providers
    if not book_providers.enabled_ids():
        return h.send(404, {"error": "not found"})
    book_providers.start(data_dir())
    allowed = access(h, srv, q)
    listed = {s for pid in book_providers.enabled_ids() for s in book_providers.providers()[pid]["sports"]}   # bl-1222: NHL, soccer, college, ... too
    sports = tuple(s for s in SPORTS if allowed.get(s)) + tuple(sorted(s for s in listed if s not in SPORTS and allowed.get(s)))
    # A first visit to a single sport does not need to wait for every
    # other league. Only an existing authorized league may name a new key.
    if "sport" in q:
        scope = q["sport"]
        if not isinstance(scope, str) or scope not in sports:
            return h.send(404, {"error": "not found"})
        sports = (scope,)
    try:
        if q.get("ready") == "1":
            st, body = _book_lines(srv, sports, ready=True)
            if st != 200:
                return h.send(503, {"error": "Book lines unavailable"}, headers={"Retry-After": "5"})
        else:
            st, body = _book_lines(srv, sports)
        doc = json.loads(body)
    except _BooksPending:
        return h.send(202, {"warming": True, "retry_s": 5}, headers={"Retry-After": "5"})
    except Exception:
        return h.send(503, {"error": "Book lines unavailable"})
    books = {pid: {s: n for s, n in v.items() if s in sports and isinstance(n, int) and n >= 0} for pid, v in (doc.get("books") or {}).items()}
    out = {"as_of": doc.get("as_of"), "books": {pid: v for pid, v in books.items() if v}}
    # qa-boards-1210 (boards-3): which of those counts are a kept last good count (feed unreadable now); absent when none
    kept = {pid: [s for s in v if s in sports] for pid, v in (doc.get("kept") or {}).items()}
    if any(kept.values()):
        out["kept"] = {pid: v for pid, v in kept.items() if v}
    # audit-books-1210 (the Sportsbooks page's coverage table): each book's feed state and last read time per sport, and its kind and
    # the sports its prices may enter Price check on - this member's sports only
    feeds = {pid: {s: f for s, f in v.items() if s in sports and isinstance(f, dict)} for pid, v in (doc.get("feeds") or {}).items()}
    out["feeds"] = {pid: v for pid, v in feeds.items() if v}
    out["about"] = {pid: {"group": a.get("group"), "priced": [s for s in a.get("priced") or [] if s in sports]}
                    for pid, a in (doc.get("about") or {}).items() if isinstance(a, dict)}
    # An explicit withdrawal also removes the kept last-good hub count.
    if book_providers.state("epick").get("withdrawn") is True:
        for part in ("books", "about", "feeds", "kept"):
            out.get(part, {}).pop("epick", None)
    return h.send(200, out)


def get_game_books(h, srv, q, member, scratch, name):
    league = q.get("league", "nba")
    if league not in ("nba", "nfl"):
        return h.send(400, {"error": "Choose NBA or NFL"})
    if not access(h, srv, q).get(league):
        return h.send(404, {"error": "not found"})
    import workspace_game_books
    status, body = workspace_game_books.priced(srv, league)
    return h.send_shared(("ws_game_books", league), status, body, keep=60)


def get_market_tools(h, srv, q, member, scratch, name):
    """SCOUT_MARKET_TOOLS: the Tools route's +EV feed and arbitrage sheet (workspace_markets), one shared build for everyone."""
    if os.getenv('SCOUT_MARKET_TOOLS')!='1':return h.send(404,{'error':'not found'})
    import workspace_markets
    import book_providers
    book_providers.start(data_dir())
    def scope():
        return access(h, srv, q), not _demo(h) and (bool(scratch) or bool(h._sports_owner()))

    requested = time.time()
    with workspace_markets.preparing(scope):
        st, body = workspace_markets.shared(srv, True)
    if st == 503 and body == b'{"error":"temporarily_busy"}':
        return h.send(503, {"error": "busy"})
    revised = st == 503 and body == b'{"error":"sheet_revised"}'
    if st != 200 and not revised:
        if st == 503 and body == b'{"error":"sheet_expired"}':
            background_turn.sheet_delivery("sheet_expired")
        return h.send(503, {"error": "market_tools_unavailable"})
    # S1 (2026-11-30): the member cut is made once per shared build and sport set (workspace_markets.member_bytes), and sent
    # with its once-made ETag / gzip copy, so 700 members reading one build share one parse instead of one each
    allowed, owner = scope()  # always authorize the actual reply, even after preparing a different view
    try:
        if revised:
            out = workspace_markets.revised_cut(srv, requested, allowed, owner)
            background_turn.sheet_delivery("revision_reused" if out else "revision_unavailable")
            if not out:
                return h.send(503, {"error": "market_tools_unavailable"})
        else:
            out = workspace_markets.member_bytes(body, allowed, owner=owner)
    except workspace_markets.CutExpired:
        background_turn.sheet_delivery("cut_expired")
        return h.send(503, {"error": "market_tools_unavailable"})
    except workspace_markets.CutBusy:
        return h.send(503, {"error": "busy"})
    seen = tuple(sorted(k for k, v in allowed.items() if v))
    return h.send_shared(("ws_market_cut", seen, owner), 200, out, keep=60)


def get_pickem_ev(h, srv, q, member, scratch, name):
    """SCOUT_PICKEM_EV (default off): the pick'em +EV board (workspace_ev), one shared build per parameters and sports seen."""
    import workspace_ev
    if not workspace_ev.enabled():
        return h.send(404, {"error": "not found"})
    try:
        answer = workspace_ev.shared(srv, q, access(h, srv, q))
        st, body = answer
    except Exception:                                  # noqa: BLE001 - the board stays usable without it
        return h.send(503, {"error": "pickem_ev_unavailable"})
    # Only the visible prices page opts into a delayed read. No pending response
    # for a repricing failure, a slip check, or the final attempt. The shared
    # admission counters and backoff still include every refused build.
    if q.get("ev_wait") == "1" and answer is getattr(srv, "_ADMISSION_BUSY", None):
        return h.send(202, {"state": "pending", "retry_after_s": 5}, headers={"Retry-After": "5"})
    if st == 503 and body == b'{"error":"temporarily_busy"}':
        if q.get("ev_wait") in ("0", "1"):
            return h.send(503, {"error": "ev_busy"})  # the page owns the retry budget
        return h.send(503, {"error": "busy"})  # bounded GET retry, no replay of a generation action
    if st != 200:
        return h.send(503, {"error": "pickem_ev_unavailable"})
    return h.send_shared(("ws_pickem_ev", id(body)), 200, body)      # compressed once for everyone who gets this very answer


def get_market_edge(h, srv, q, member, scratch, name):
    """SCOUT_MARKET_EDGE: the board's Market edge column and best line per side for one sport (workspace_market_edge), one shared
    build per sport every 30 s for everyone. Flag off = the unknown-route answer."""
    import workspace_market_edge as wme
    if not wme.enabled():
        return h.send(404, {"error": "not found"})
    sport = _sport_q(h, srv, q)
    if sport is None:
        return h.send(404, {"error": "not found"})
    try:
        st, body = wme.shared(srv, sport)
    except Exception:                                  # noqa: BLE001 - the board stays usable without it
        st = 503
    if st != 200:
        return h.send(503, {"error": "market_edge_unavailable"}, headers={"Retry-After": "4"})
    # The shared body keeps its original as_of. Timestamp this delivery, including 304 revalidation.
    return h.send_shared(("ws_market_edge", sport), 200, body, keep=60,
                         headers={"X-Served-At": datetime.now(timezone.utc).isoformat(timespec="milliseconds")})


def get_card_lines(h, srv, q, member, scratch, name):
    """bl-1222: every book's line for one prop, for the player card (card_books; the price detail the board does not carry)."""
    import card_books
    return card_books.get(h, srv, _sport_q(h, srv, q), q.get("prop"))


def get_more_props(h, srv, q, member, scratch, name):
    import book_tabs
    return book_tabs.send_more(h, srv, _sport_q(h, srv, q))


def post_card_track(h, srv, q, member, scratch, name, n):
    """bl-1222: one sportsbook line tracked as a single pick (book_track); pick'em slips keep post_track and its rules."""
    import book_track
    d = _read_json(h, srv, n)
    sport = _sport_q(h, srv, {**q, "sport": (d or {}).get("sport")}) if isinstance((d or {}).get("sport"), str) else None
    # Only the stored row is marked for exclusion from public aggregates. The account key stays private.
    scratch = scratch or _demo(h) or smoke_ns.active() or (h.load_test() and name == "Load test")
    return book_track.post(h, srv, d, member, scratch, store(), sport, lambda: _limited(h, srv, "track", member, TRACK_PER_MIN))


def get_alert_delivery(h, srv, q, member, scratch, name):
    import workspace_alerts
    return h.send(200,workspace_alerts.subscription(data_dir(),member))


def post_alert_delivery(h, srv, q, member, scratch, name, n):
    if n>2048:
        h.rfile.read(n)
        return h.send(413,{'error':'request too large'})
    d=_read_json(h,srv,n)
    if not d or not isinstance(d.get('enabled'),bool):return h.send(400,{'error':'enabled must be true or false'})
    if _limited(h,srv,'state',member,STATE_PER_MIN):return None
    sess=h.member() or {}
    if d['enabled'] and sess.get('billing_provider') == 'apple':
        return h.send(403,{'error':'Whop notifications require a Whop membership.'})
    if d['enabled'] and (scratch or not sess.get('ok') or not sess.get('user')):
        return h.send(403,{'error':'Sign in with Whop to enable personal notifications.'})
    import workspace_alerts
    try:
        out=workspace_alerts.subscription(data_dir(),member,d['enabled'],sess.get('user'),
                                         [s for s,on in access(h,srv,q).items() if on])
    except ValueError:
        return h.send(503,{'error':'Whop push is not configured yet.'})
    workspace_alerts.start(srv)
    return h.send(200,out)


def _sport_q(h, srv, q):
    """The sport a read asks for, or None when this member does not see it. CS2 is the default."""
    sport = q.get("sport") or "cs2"
    if sport not in read_sports() or (sport != "cs2" and not access(h, srv, q).get(sport)):
        return None
    return sport


def _hint_starting(srv, sport):
    """A first board already has a leader. Do not park a seven-second tab hint behind it."""
    if not hasattr(srv, "_RG") or not hasattr(srv, "_INFLIGHT"):
        return False
    if sport not in ("nba", "nfl", "soccer", "tennis", *NEW_SPORTS):
        return False
    import board_handoff
    adapter = _adapter(sport)
    if sport in NEW_SPORTS and sport not in adapter.enabled():
        return False
    key = board_handoff.primary_key(sport)
    with srv._RG:
        event = srv._INFLIGHT.get(key)
        current = (getattr(adapter, "_SNAP", None) or {}).get(sport)
        if (current or {}).get("body") is not None:
            return False
        if event and not event.is_set():
            return True
        fail = getattr(srv, "_RESULTS", {}).get(("!fail", key))
        if fail and time.time() < fail[3] and fail[1] is not getattr(srv, "_REFRESH_SKIPPED", None):
            return False
    return background_turn.discovering() and board_handoff.queued_primary(srv, sport, key)


_HINT_WAIT_S = .75  # the UI gives this optional check seven seconds
_HINTS = {}
_HINT_LOCK = threading.Lock()


def _hint_reply(status, body, **options):
    # Never put the page, cookie, member or HTTP socket on a detached read.
    return status, body, options


def _read_hint(srv, sport, run=None):
    def first_hint(key, flights, joining):
        # One declined primary may recheck capacity. No second hint can
        # claim that wait as a running build or start another attempt.
        if run is not None and not joining:
            run.declined = True
        if (sport not in ("nba", "nfl", "soccer", "tennis", *NEW_SPORTS)
                or getattr(srv, "_INFLIGHT", None) is not flights):
            return False
        import board_handoff
        adapter = _adapter(sport)
        if sport in NEW_SPORTS and sport not in adapter.enabled():
            return False
        current = (getattr(adapter, "_SNAP", None) or {}).get(sport)
        return ((current or {}).get("body") is None and key == board_handoff.primary_key(sport)
                and (joining or not board_handoff.queued_primary(srv, sport, key)))

    with background_turn.discovery(first_hint=first_hint):
        return _sport_lines(srv, sport)


def _sport_lines(srv, sport):
    starting = _hint_starting(srv, sport)
    snap = None if starting else _league_snapshot(srv, sport)
    now = time.time()
    from itertools import chain
    import workspace_books
    import workspace_listings
    board = snap or {"index": {}}
    period_sport = sport in ("nba", "nfl")
    posted = workspace_listings._now(sport) if period_sport and workspace_listings.enabled() else None
    omitted = (posted.get("omit") or ()) if posted and posted.get("gen") == board.get("gen") else ()

    def deadline(row):
        event = row.get("event") or {}
        if not (event.get("start_utc") or event.get("lock_utc")):
            return None                          # a quote TTL cannot substitute for the game time
        return workspace_books._lock_epoch(row)

    def primary(clock, removed):
        books = set()
        first_end = float("inf")
        for key, item in chain(board["index"].items(), board.get("pending_cards", {}).items()):
            book = key[0]
            if book in books or key in removed:
                continue
            try:
                r = record_of(item) if sport == "cs2" else item if sport == "dota" else item["rec"]
                if not isinstance(r, dict):
                    r = json.loads(r)
                end = deadline(r)
                if end is None or end <= clock:
                    continue
                if r.get("inventory_only"):
                    until = r.get("inventory_until") or 0
                    if not until > clock:
                        continue
                    end = min(end, until)
                elif (board.get("feeds") or {}).get(book, {}).get("state", "ok") != "ok":
                    continue
                if r["state"]["kind"] in ("fresh", "ok", "ready", "live"):
                    books.add(book)
                    first_end = min(first_end, end)
            except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError):
                continue
            if {"prizepicks", "underdog"} <= books:
                break
        return books, first_end

    books, first_end = primary(now, omitted)
    # A complete board need not wait for period listings. A needed period
    # read can take seconds and can also publish an explicit withdrawal.
    listing = None
    if period_sport and not {"prizepicks", "underdog"} <= books:
        if starting or background_turn.discovery_deferred():
            # Reuse only a current listing bound to this board. Before the
            # first board there is no generation to bind to.
            v = workspace_listings.LIVE.get(sport)
            if (v and workspace_listings.enabled() and v["gen"] == board.get("gen") and v["at"] <= now < v["stop"]):
                listing = v
        else:
            listing = workspace_listings.view(srv, sport, snap)
    deferred = background_turn.discovery_deferred()
    if snap is None and not listing and not starting and not deferred:
        return _hint_reply(503, {"error": "board_unavailable"})
    now = time.time()
    removed = (listing.get("omit") or ()) if listing else omitted
    if now >= first_end or removed != omitted:
        books, _ = primary(now, removed)
    if listing:
        for (book, _), entry in listing["cards"].items():
            if book in books:
                continue
            try:
                row = entry[0] if isinstance(entry[0], dict) else json.loads(entry[0])
                end = deadline(row)
                if end is not None and end > now:
                    books.add(book)
            except (AttributeError, KeyError, IndexError, TypeError, ValueError, OverflowError, OSError):
                continue
            if {"prizepicks", "underdog"} <= books:
                break
    if not books and (starting or (snap is not None and background_turn.discovery_stale()) or
                      (deferred and snap is None and _hint_starting(srv, sport))):
        return _hint_reply(202, {"sport": sport, "warming": True}, headers={"Retry-After": "5"})
    if deferred and not books:
        return _hint_reply(503, {"error": "temporarily_busy"}, headers={"Retry-After": "5"})
    # A feed can be loading even when valid offers sit in a read-only
    # warm-up index (Dota). Never count those offers as an available book.
    # Request a bounded recheck instead of caching a temporary empty slate.
    # With both pick'em apps known to have lines a recheck can add nothing: the
    # page asked up to three more times per sport for the same answer.
    warming = not {"prizepicks", "underdog"} <= books and (
        starting or deferred or any(isinstance(f, dict) and f.get("state") == "loading" and book not in books
                                    for book, f in (board.get("feeds") or {}).items()))
    return _hint_reply(200, {"sport": sport, "books": sorted(books), **({"warming": True} if warming else {})})


def _finish_hint(srv, sport, key, run):
    try:
        run.reply = _read_hint(srv, sport, run)
    except Exception:
        run.reply = _hint_reply(503, {"error": "board_unavailable"})
    finally:
        with _HINT_LOCK:
            _HINTS.pop(key, None)
            run.set()


def _bounded_hint(srv, sport):
    """At most one active tab read per sport. Share only concurrent answers.
    Keep the existing optional admission, feed deadlines and failure replies.
    A reader gives up its HTTP thread while a real read finishes in the
    background. Never cache a book flag or infer no games from a timeout.
    """
    if (not hasattr(srv, "_INFLIGHT") or smoke_ns.active() or background_turn.discovering()
            or not background_turn.pressure_on() or os.getenv("SCOUT_TAB_WAIT_0102", "1") != "1"):
        return _read_hint(srv, sport)
    key = (id(srv), sport)
    busy = _hint_reply(503, {"error": "temporarily_busy"}, headers={"Retry-After": "5"})
    with _HINT_LOCK:
        run = _HINTS.get(key)
        if run is None:
            run = _HINTS[key] = threading.Event()
            run.reply, run.declined = busy, False
            try:
                threading.Thread(target=_finish_hint, args=(srv, sport, key, run),
                                 name="tab-read-" + sport, daemon=True).start()
            except RuntimeError:
                _HINTS.pop(key, None)
                return busy
        elif run.declined:
            return busy
    if run.wait(_HINT_WAIT_S):
        return run.reply
    if run.declined:
        return busy
    return _hint_reply(202, {"sport": sport, "warming": True}, headers={"Retry-After": "5"})


def get_sport_lines(h, srv, q, member, scratch, name):
    """Small availability hint for direct links. Never send other sports' board payloads."""
    sport = _sport_q(h, srv, q)
    if sport is None:
        return h.send(404, {"error": "not found"})

    code, doc, options = _bounded_hint(srv, sport)
    return h.send(code, doc, **options)


def _comparison_body(h, sport, snap, body):
    # Keep separate quotes off all ordinary record, grade, card and slip indexes.
    if not snap or not _v3_request(h):
        return body
    return _with_comparison(sport, snap, body)


def _with_comparison(sport, snap, body, ahead=0.0):
    if os.getenv("SCOUT_RESEARCH_1220") == "0":
        return body
    if sport in ("nba", "nfl") and not snap.get("exchange_on"):
        return body
    import market_column
    if not market_column.enabled():
        return body
    try:
        import supplemental_quotes
        return supplemental_quotes.attach(sport, snap, body, ahead=ahead)
    except Exception:
        return body


def get_board(h, srv, q, member, scratch, name):
    sport = _sport_q(h, srv, q)
    if sport is None:
        return h.send(404, {"error": "not found"})
    import league_ready
    if sport in league_ready.SPORTS and league_ready.on() and _v3_request(h):         # boards-1223: every other league's, kept ready
        import board_handoff
        try:
            got = league_ready.answer(srv, sport, _ready_board)
        except board_handoff.NotYet as pending:
            return _again(h, sport, pending)
        return h.send(503, {"error": "board_unavailable"}) if got is None else league_ready.send(h, srv, got)
    league_ready.used()
    if sport == "cs2":
        before = _first_before(h, sport)
        snap = snapshot(srv)
        if snap is None:
            return h.send(503, {"error": "board_unavailable"})
        snap = dict(snap)           # CS2 replaces the slot in place. Pin the revision and body together.
        body = _member_body(sport, snap["body"], snap)
        _first_note(srv, sport, body, snap, before)
        return h.send_shared(("ws_board",), 200, _priced_body(h, sport, snap, body), keep=60)
    import board_handoff
    import workspace_ready
    if sport in workspace_ready.SPORTS and workspace_ready.on() and _v3_request(h):   # speed-1222: the finished answer, kept ready
        try:
            got = workspace_ready.answer(srv, sport, _league_board)
        except board_handoff.NotYet as pending:
            return _again(h, sport, pending)
        if got is None:
            return h.send(503, {"error": "board_unavailable"})
        return h.send_shared(("ws_board", sport), 200, got["body"], keep=60, **({"made": (got["etag"], got["br"])} if got["br"] else {}))
    v3 = _v3_request(h)
    if sport not in ("nba", "nfl", "lol", "dota"):      # start-1223: the first board of a sport after a start
        try:
            got = board_handoff.early(srv, sport, lambda: _adapter(sport).snapshot(srv, sport), carried=v3)
        except board_handoff.NotYet as pending:
            return _again(h, sport, pending)
        if got is not None:
            return h.send_shared(("ws_board", sport), 200, got["body"], keep=60, made=(got["etag"], got["br"]))
    before = _first_before(h, sport)
    snap = _adapter("lol").snapshot(srv) if sport == "lol" else _adapter(sport).snapshot(srv, sport)
    if sport in ("nba","nfl"):
        import workspace_listings
        listing=workspace_listings.view(srv,sport,snap)
        if listing or snap:
            body = _member_body(sport, (listing or snap)["body"], snap)
            _first_note(srv, sport, body, snap, before, (listing or {}).get("stop"))
            body = _priced_body(h, sport, snap, body)
            return h.send_shared(("ws_board", sport), 200, body, keep=60)
    if snap is None:
        return h.send(503, {"error": "board_unavailable"})
    body = _member_body(sport, snap["body"], snap)
    _first_note(srv, sport, body, snap, before)
    body = _priced_body(h, sport, snap, body)
    if v3 and sport not in ("nba", "nfl", "lol", "dota"):
        board_handoff.note(sport, body, snap)
    return h.send_shared(("ws_board", sport), 200, body, keep=60)


def _first_before(h, sport):
    """board-instant 1222 (board_first): the holds, switches and price sources as they stand BEFORE this board body is put together.
    None = no pack is made from this read (switch off, or not a v3 page)."""
    import board_first
    if not board_first.on() or (h is not None and not _v3_request(h)):
        return None
    import workspace_ready
    return workspace_ready._sources(sport, time.time())


def _first_note(srv, sport, body, snap, before, until=None):
    if before is None or not snap:
        return
    import board_first
    try:
        board_first.note(srv, sport, body, dict(snap), before, until)       # dict(): CS2 and LoL publish into the same mapping
    except Exception:                                # noqa: BLE001 - the board itself never fails because of its first page
        board_first.STATS["errors"] += 1


def _first_board(srv, sport):
    """One board brought in the background for its pack, through the calls get_board makes for a member; the pack is made from it."""
    import workspace_ready
    if sport in workspace_ready.SPORTS and workspace_ready.on():
        if workspace_ready.preview(srv, sport):
            return True
        return workspace_ready.refresh(srv, sport, _league_board)            # ends in keep(), which notes the body
    import league_ready
    if sport in league_ready.SPORTS and league_ready.on():                   # the finished answer kept there notes its body too
        return league_ready.refresh(srv, sport, _ready_board, _league_snapshot)
    before = _first_before(None, sport)
    if sport in ("nba", "nfl"):
        import workspace_listings
        snap = _adapter(sport).snapshot(srv, sport)
        if background_turn.discovery_deferred():
            return None
        listing = workspace_listings.view(srv, sport, snap)
        if background_turn.discovery_deferred() or not (listing or snap):
            return None
        _first_note(srv, sport, _member_body(sport, (listing or snap)["body"], snap), snap, before, (listing or {}).get("stop"))
        return True
    snap = _league_snapshot(srv, sport)
    if snap is None or background_turn.discovery_deferred():
        return None
    if sport == "cs2":
        snap = dict(snap)
    _first_note(srv, sport, _member_body(sport, snap["body"], snap), snap, before)
    return True


def get_board_first(h, srv, q, member, scratch, name):
    """board-instant 1222 (board_first, SCOUT_BOARD_FIRST): the first page of a board as a small answer. Kept bytes only: no board is
    built, waited for or parsed on this request. No pack in hand = {"first": null} at once and one background make."""
    import board_first
    if q.get("sport") == "all":
        acc = access(h, srv, q)
        e, missing = board_first.get_all(srv, tuple(s for s in read_sports() if s == "cs2" or acc.get(s)))
        want, empty = tuple(s for s in missing if s != "dota"), {"sport": "all", "first": None}    # Dota is brought only when it is asked for
    else:
        sport = _sport_q(h, srv, q)
        if sport is None:
            return h.send(404, {"error": "not found"})
        e = board_first.get(srv, sport)
        want, empty = () if e else (sport,), {"sport": sport, "first": None}
    if want:
        board_first.ask(srv, want, board_first.discovery(_first_board) if q.get("sport") == "all" else _first_board)
    head = {"Cache-Control": "private, no-store"}
    if e is None:
        board_first.STATS["empty"] += 1
        return h.send(200, empty, headers=head)
    board_first.STATS["served"] += 1
    accept, head["Vary"] = h.headers.get("Accept-Encoding"), "Accept-Encoding"
    if e["br"] and srv.accepts_brotli(accept):
        return h.send(200, e["br"], headers={**head, "Content-Encoding": "br"})
    if srv.accepts_gzip(accept):
        return h.send(200, board_first.gzipped(e), headers={**head, "Content-Encoding": "gzip"})
    return h.send(200, e["raw"], headers=head)


def _again(h, sport, pending):
    """The page asks again after Retry-After. Keep the cause in the admin diagnostics only."""
    import board_handoff
    board_handoff.note_retry(sport, pending)
    return h.send(503, {"error": "board_starting"}, headers={"Retry-After": str(board_handoff.RETRY_S)})


def _league_snapshot(srv, sport):
    return snapshot(srv) if sport == "cs2" else _adapter("lol").snapshot(srv) if sport == "lol" else _adapter(sport).snapshot(srv, sport)


class Replaced(Exception):
    """A newer board of this sport was published while this one waited for its turn."""


ONE_TRIES = 3                           # so often a caller takes up the newer board; then it goes on with the one it has, as before


def _one_on():
    """one-0102 (SCOUT_ONE_PUBLICATION_0102, default on; "0" = as before). A caller that had waited for its turn graded the board it had read
    before over the grades of the newer one, and the next reader paid for the newer one again: 3 grades for 2 boards. Now it takes up the
    newer board: its rows, its lists and its grades, all of one publication."""
    return os.environ.get("SCOUT_ONE_PUBLICATION_0102", "1").strip().lower() not in ("0", "false", "off", "no")


def _replaced(sport, snap, *, rows=False, laid=False):
    """Something newer than what this caller holds is published: another board, or (rows) other index rows under the same bytes, or (laid:
    the lists laid over an NBA / NFL board, None = there were none) newer lists. No published board at all says nothing."""
    live = _gen_slot(sport)
    if not live or live.get("body") is None:
        return False
    if live["body"] is not snap.get("body") or rows and live.get("index") is not snap.get("index"):
        return True
    if laid is False or sport not in AGED_SPORTS:
        return False
    import workspace_listings as wl
    if sport not in wl.LIVE or not wl.enabled():
        return False
    v = wl.LIVE[sport]
    if laid is not None:
        return v is None or v.get("body") is not laid.get("body")
    return bool(v and v.get("body") is not None and v.get("gen") == live.get("gen") and (v.get("at") or 0) <= time.time() < (v.get("stop") or 0))


def _ready_board(srv, sport):
    """(board body, its snapshot) of any league beside NBA / NFL as a v3 member reads it; (None, None) with no board. get_board's own
    steps in the same order, each waited for: nobody reads it before it is whole (league_ready)."""
    import workspace_ready
    workspace_ready.phase("snapshot")
    snap = _league_snapshot(srv, sport)
    if snap is None or background_turn.discovery_deferred():
        return None, None
    if sport in ("cs2", "lol"):
        snap = dict(snap)                               # their one snapshot slot is overwritten in place by the next build
    for _ in range(ONE_TRIES - 1 if _one_on() and sport != "nhl" else 0):        # NHL: league_ready._follow_nhl takes up a newer one, by its own proof
        body = _assemble_ready_board(sport, snap, newest=True)
        if body is not None:
            return body, snap
        newer = _league_snapshot(srv, sport)            # the same read as above: normally the board just published, already in memory
        if newer is None or background_turn.discovery_deferred():
            break
        snap = dict(newer) if sport in ("cs2", "lol") else newer
    return _assemble_ready_board(sport, snap), snap


def _assemble_ready_board(sport, snap, newest=False):
    """Apply the complete member pipeline to a published snapshot without fetching another one. newest (one-0102): None instead when a newer
    board was published before this one's turn to be graded came."""
    import workspace_ready
    workspace_ready.phase("grades")
    body = grade_every.board_body(sport, _held_body(sport, snap["body"], snap), wait=True,
                                  **({"still_current": lambda: not _replaced(sport, snap)} if newest else {}))
    if body is None:
        return None
    import member_coverage
    workspace_ready.phase("comparison")
    with member_coverage.preparing(sport, snap, None, body, grade_every):
        attached = _with_comparison(sport, snap, body, workspace_ready.LEAD_S if workspace_ready.behind() else 0.0)
        workspace_ready.phase("tail")
        return grade_every.tail_body(sport, body, attached, wait=True)


_STD_READY, _STD_FAILED = {}, {}                     # one lock per sport; when its board could not be made (asked again STD_AGAIN_S later)
STD_AGAIN_S = 5
_CARD_RENEWED = object()


def _standard_grade(sport, snap, listing, pin=None):
    """Share the board's withdrawal checks without a second player or provider read."""
    if sport not in ("nba", "nfl") or not snap or not snap.get("gen"):
        body = _held_body(sport, (listing or snap)["body"], snap)
        return grade_every.board_body(sport, body, wait=True, **({"still_current": pin} if pin else {})) is not None

    import workspace_listings as wl
    import workspace_ready as wr
    import workspace_sports as ws
    def replacement():
        # The inventory and the primary must still be the same publications
        # after any wait on the grader. Never ask a provider from this lock.
        now = time.time()
        return (listing and listing.get("body") and wl.enabled() and wl.LIVE.get(sport) is listing
                and ws._SNAP.get(sport) is snap and listing.get("gen") == snap["gen"]
                and 0 <= now - snap["at"] < ws.BOARD_TTL and listing["at"] <= now < listing["stop"]
                and all(end is None or now < end for end in (
                    listing.get("hold"), listing.get("proof_until"), snap.get("price_due"), snap.get("exchange_due"))))

    for retry in (False, True):
        basis = wr._basis(snap, listing)

        def listed():
            return (not retry or replacement()) and not wr.withdrawn(sport, basis, time.time())

        if listed():
            body = _held_body(sport, (listing or snap)["body"], snap)
            check = grade_every.CardCheck(pin, listed)
            if grade_every.board_body(sport, body, wait=True, still_current=check) is not None and listed():
                return True
        if pin or retry or listed():
            return False  # _line_answer owns the pinned retry, outside both locks.

        # An unpinned caller has no player retry. Use only an already published
        # replacement on this very snapshot, after releasing the grading lock.
        live = wl.LIVE.get(sport)
        if not live or live is listing or live.get("body") is (listing or snap)["body"]:
            return False
        listing = live


def std_ready(srv, sport, newest=False, card=None, published=None):
    """std-1: which line of a prop is its standard one is known from the graded board. After a restart, before anybody read this sport's
    board, a card or a tracked pick makes that copy first: the same one, once for all, that the board's own readers get. newest: the
    copy of the board of this moment. No board = nothing happens, and grade_every goes by the app's own word.
    False means the pinned card changed while waiting. An unpinned foreground card can receive _CARD_RENEWED
    when these required reads complete a fresh pin. Its caller must read the player again outside the lock."""
    if not grade_every.enabled() or not grade_every.standard_line.on() or (grade_every.mark(sport) is not None and not newest):
        return
    try:
        def still_current():
            live = _adapter(sport).current_line(sport, *card)
            return bool(live and live[0] is published[0] and live[1] is published[1])

        # A refresh can finish while the player's history is loading. Retry
        # that publication immediately, and keep both in-queue checks below.
        pinned = published and card and not newest
        if pinned and not still_current():
            return False
        with _STD_READY.setdefault(sport, threading.Lock()):                                           # 700 cards after a restart: one of them makes it, the others find it made
            if grade_every.mark(sport) is not None and not newest or time.time() - _STD_FAILED.get(sport, 0) < STD_AGAIN_S:
                return
            if pinned:
                if not still_current():
                    return False
                snap, listing = published
                _STD_FAILED[sport] = time.time()
                graded = _standard_grade(sport, snap, listing, still_current)
                _STD_FAILED.pop(sport, None)
                return graded
            _STD_FAILED[sport] = time.time()                 # until it is made, below
            # Recheck after acquiring the lock. A previous reader may have
            # spent seconds grading. Tracking still asks for its own snapshot.
            current = _adapter(sport).current_line(sport, *card) if card and not newest else None
            snap, listing = current or (_league_snapshot(srv, sport), None)
            if sport in ("nba", "nfl") and not current:
                import workspace_listings
                listing = workspace_listings.view(srv, sport, snap)
            elif not current and snap:
                snap = dict(snap)
            if card and not newest and snap and listing and grade_every.regrading(sport):
                # The in-flight renewal can finish during the normal snapshot or merge.
                # Never start a player read while holding the league-wide grading lock.
                live = _adapter(sport).current_line(sport, *card)
                if live and live[0] is snap and live[1] is listing:
                    _STD_FAILED.pop(sport, None)
                    return _CARD_RENEWED
            if listing or snap:
                _standard_grade(sport, snap, listing)
                _STD_FAILED.pop(sport, None)
    except Exception as e:                                   # noqa: BLE001 - a board blip: the card opens without it
        print("[std-line]", sport, "board not graded for a card:", type(e).__name__, str(e)[:120], flush=True)


def _league_board(srv, sport):
    """(board body, its snapshot, its listing view) of NBA / NFL as a v3 member reads it; (None, None, None) with no board. The same
    steps, in the same order, as get_board's own path; it runs behind the readers, so each grading step is waited for here."""
    import workspace_listings
    import workspace_ready
    workspace_ready.phase("snapshot")
    snap = None if workspace_ready.missing_primary(srv, sport) else _adapter(sport).snapshot(srv, sport)
    if background_turn.discovery_deferred():
        return None, None, None
    workspace_ready.phase("listing")
    listing = workspace_listings.view(srv, sport, snap)
    if background_turn.discovery_deferred() or not (listing or snap):
        return None, None, None
    workspace_ready.phase("grades")
    if not snap:  # Cold inventory has its own receipt, checked at delivery.
        return grade_every.board_body(sport, _held_body(sport, listing["body"], snap), wait=True), snap, listing

    still_current = workspace_ready.listing_guard(sport, listing, snap)
    # Stop an obsolete grade before the full pass, including after waiting
    # for another grader. Only the caller owns the bounded replacement read.
    if not still_current():
        raise workspace_ready.Superseded()
    held = _held_body(sport, (listing or snap)["body"], snap)
    body = grade_every.board_body(sport, held, wait=True, still_current=still_current, watch=True)
    if body is None or not still_current():  # A cache hit can skip the callback.
        raise workspace_ready.Superseded()
    workspace_ready.panel_grade(still_current, held, body)
    del held
    import member_coverage
    workspace_ready.phase("comparison")
    with member_coverage.preparing(sport, snap, listing, body, grade_every):
        attached = _with_comparison(sport, snap, body, workspace_ready.LEAD_S if workspace_ready.behind() else 0.0)
        if attached is not body and not still_current():
            raise workspace_ready.Superseded()
        workspace_ready.phase("tail")
        if attached is not body:
            body = grade_every.tail_body(sport, body, attached, wait=True, still_current=still_current)
            if body is None or not still_current():  # a queued cache hit also needs the final check
                raise workspace_ready.Superseded()
    return body, snap, listing


def _priced_body(h, sport, snap, body):
    """The board with the price-only rows beside it, graded like the rest (ap-1)."""
    attached = _comparison_body(h, sport, snap, body)
    rev = (snap or {}).get("hold_rev")
    return grade_every.tail_body(sport, body, attached, hold_rev=rev) if rev else grade_every.tail_body(sport, body, attached)


def _held_body(sport, body, snap):
    """sa-1221 (self_audit, SCOUT_SELF_AUDIT): rows the self-audit holds print no letter, stake, side or chance. No hold on this
    sport (or the switch off) = the same body object."""
    import self_audit
    return self_audit.board_body(sport, body, snap)


def _member_body(sport, body, snap):
    """ap-1 (grade_every, SCOUT_GRADE_EVERY): the board as members read it, every line with a grade and a stake. Slips, alerts and
    every other picker keep reading the snapshot. Switch off = _held_body's own object."""
    rev = (snap or {}).get("hold_rev")
    body = _held_body(sport, body, snap)
    return grade_every.board_body(sport, body, hold_rev=rev) if rev else grade_every.board_body(sport, body)


def _held_card(sport, book, rid, got):
    """sa-1221: a held line's card prints no letter, stake or chance. ap-1: the card carries the grade and stake its board row
    shows. Neither applies = `got` itself."""
    import self_audit
    st, body = got
    b = grade_every.card_body(sport, book, rid, self_audit.card_body(sport, book, rid, body)) if st == 200 else body
    return got if b is body else (st, b)


def _line_shared(h, srv, q, last=False):
    """(status, body bytes) of one /line read from the shared single-flight copy, or None when this member cannot see it.
    last (last-1231): a card on screen may be the last finished one while its board is renewed (card_ready.line)."""
    book, rid, sport = q.get("book"), q.get("id"), _sport_q(h, srv, q)
    if sport is None or not isinstance(book, str) or not book or len(book) > 40 or not isinstance(rid, str) or not rid or not _ID_RE.match(rid):
        return None
    step = getattr(_LINE_TL, "member_step", None)

    def read():
        if step is not None and getattr(_LINE_TL, "member_step", None) is None:      # the same read on card_ready's thread
            _LINE_TL.member_step = time.perf_counter()
        if sport in ("nba", "nfl") and book in BOOKS:
            got = _line_answer(srv, sport, book, rid, foreground=True)
            if (got is None and sport == "nba" and book == "prizepicks" and rid.startswith("i-")
                    and not rid.startswith("i-v-") and getattr(_LINE_TL, "member_step", None) is not None):
                import workspace_ready
                workspace_ready.promoted(sport, book, rid, lambda gen: _join_card_refresh(srv, sport, generation=gen))
            return got
        return _line_answer(srv, sport, book, rid)
    return __import__("card_ready").line(srv, (sport, book, rid), read) if last else read()


def _timed_read(fn):
    """slow-1231: the stages of this read are kept when it took 3 s or more (card_ready.timed)."""
    @functools.wraps(fn)
    def run(h, srv, q, *a, **k):
        with __import__("card_ready").timed(q.get("sport") or "cs2"):
            return fn(h, srv, q, *a, **k)
    return run


def _line_stage(sport, stage, fallback=None):
    """Keep just the slow parts of a member's own card request in the existing timing ring."""
    __import__("card_ready").stage("standard_" + fallback if fallback else stage)     # slow-1231
    last = getattr(_LINE_TL, "member_step", None)
    if last is not None:
        now = _LINE_TL.member_step = time.perf_counter()
        if now - last >= .25:
            __import__("card_ready").note(sport, stage, (now - last) * 1000)
            if fallback:
                # Fixed gate names only. No offer, member or player identifiers.
                __import__("card_ready").note(sport, "standard_" + fallback, (now - last) * 1000)


def _join_card_refresh(srv, sport, *, generation=None):
    """Give work already in progress a single short turn before a full league grade.

    shared() serves the prior result while refreshing on another thread. Only
    the actual primary and the merged listing can publish a new pair. A wakeup
    never certifies a price. The caller must pin and read the card again.
    """
    import board_handoff
    import workspace_listings
    active, lock = getattr(srv, "_INFLIGHT", None), getattr(srv, "_RG", None)
    if (not active or lock is None
            or os.environ.get("SCOUT_FOREGROUND_JOIN_1229", "1").strip().lower() in ("0", "false", "no", "off")):
        return False
    end = time.monotonic() + 2.0

    def join(key):
        with lock:
            flight = active.get(key)
        left = end - time.monotonic()
        if flight is None or left <= 0:
            return None
        return flight.wait(left)

    # A retired inventory card already names a specific newer primary.
    # It can join only that generation's listing, never a subsequent board.
    done = join(board_handoff.primary_key(sport)) if generation is None else None
    if done is False:
        return True  # at the deadline, check once more without queuing
    # A primary can replace the generation or just confirm it in place.
    snap = _adapter(sport)._SNAP.get(sport)
    if not snap or snap.get("gen") is None:
        return done is not None
    if generation is not None and snap["gen"] != generation:
        return False
    key = ("ws_period_listings", sport, snap["gen"])
    prev = workspace_listings.LIVE.get(sport)
    if prev and prev["gen"] == snap["gen"] and prev["stop"] <= time.time():
        key += (prev["stop"],)
    return join(smoke_ns.shared_key(key)) is not None or done is not None


def _renewable_ud_points(got):
    """Only the full-game fantasy listing can opt into this second pin check."""
    from history_point import offer_stats
    try:
        r = json.loads(got[1])["record"]
        market = r["market"]
        return (r.get("inventory_only") is True and r.get("research_only") is True and r.get("slip_ok") is False
                and market["line_type"] == "standard" and market["stat"] == offer_stats.UD_POINTS
                and market["period"] == "full_game" and market["stat_label"] == "Fantasy Points")
    except (KeyError, ValueError, TypeError, AttributeError, IndexError):
        return False


def _line_answer(srv, sport, book, rid, *, foreground=False):
    """GET line's answer for one card, the same for every member (cards-1222: card_ready makes its early copies through this)."""
    focus = False
    if sport in ("nba", "nfl") and book in BOOKS:
        mod = _adapter(sport)
        current = getattr(mod, "current_line", None)
        published = current(sport, book, rid) if current else None
        # Decide whether the grade needs renewal *after* the player read. A
        # proof that is current at entry can expire during that read or retry.
        focus = foreground and current is not None and rid.startswith("s-")
        pinned_primary = focus and published is not None
        listed = foreground and current is not None and rid.startswith("i-") and not rid.startswith("i-v-")
        single = None

        def confirmed(result, pin):
            if foreground and result and result[0] == 200:
                import workspace_ready
                workspace_ready.opened(sport, pin)
            return result

        def read_single(pin):
            # A pair starts refreshing before it expires. This narrower pin
            # can authorize one verified player only, never a full grade.
            got = _line_for(srv, sport, book, rid, pin)
            result = _finish_line(srv, sport, book, rid, got, pin, focus=True, player_only=True)
            still = current(sport, book, rid, player_only=True)
            if result and still and still[0] is pin[0] and still[1] is pin[1]:
                return confirmed(result, pin)

        if not published and (focus or listed) and grade_every.regrading(sport):
            single = current(sport, book, rid, player_only=True)
            if single and (result := read_single(single)):
                return result
        if focus and not published:
            if not grade_every.regrading(sport):
                # An ordinary unpinned detail may itself refresh an aged
                # snapshot. If that invalidated its grade, discard the detail
                # and read it through the verified replacement below.
                got = _line_for(srv, sport, book, rid)
                if not got or got[0] != 200 or not grade_every.regrading(sport):
                    return _finish_line(srv, sport, book, rid, got)
                _line_stage(sport, "detail_slow")
            # A stale listing cannot authorize a shortcut. Run the same snapshot
            # and listing reads std_ready would need, then pin only a verified pair.
            import workspace_listings
            stage = __import__("card_ready").stage
            snap = mod.snapshot(srv, sport)
            stage("board_read")
            if snap and (book, rid) in snap["index"]:
                workspace_listings.view(srv, sport, snap)
                stage("listing_read")
                published = current(sport, book, rid)
                # A stale listing at entry could not authorize any shortcut. Its replacement may already
                # be renewing an unrelated pair. Verify the new single before joining a full league build.
                if not published and grade_every.regrading(sport):
                    fresh = current(sport, book, rid, player_only=True)
                    if not fresh and _join_card_refresh(srv, sport):
                        published = current(sport, book, rid)
                        if not published:
                            fresh = current(sport, book, rid, player_only=True)
                    if fresh and (not single or fresh[0] is not single[0] or fresh[1] is not single[1]):
                        single = fresh
                        if result := read_single(single):
                            return result
        if (listed and book == "underdog" and not published and single is None
                and os.environ.get("SCOUT_FOREGROUND_UD_POINTS_1229", "1").strip().lower() not in ("0", "false", "no", "off")):
            # The ordinary listing read itself may renew both expired publications.
            # Never let its unpinned bytes enter the fast path. A verified pin
            # below reads from memory and gets the usual replacement checks.
            got = _line_for(srv, sport, book, rid)
            if got and got[0] == 200 and grade_every.regrading(sport) and _renewable_ud_points(got):
                published = current(sport, book, rid)
                if not published and _join_card_refresh(srv, sport):
                    published = current(sport, book, rid)
                    if not published:
                        # A completion could instead have removed the offer.
                        # Never hand the old bytes to the fallback after a wait.
                        got = _line_for(srv, sport, book, rid)
            if not published:
                return _finish_line(srv, sport, book, rid, got)
        if (foreground and current and not published and book == "prizepicks" and rid.startswith("i-v-")
                and os.getenv("SCOUT_FOREGROUND_LADDER_REPIN_1229", "1") != "0"):
            # The ordinary merge can itself finish a renewal. Never grade these
            # unpinned bytes as a player. Re-resolve the exact visible lead on
            # the new publication, including its hold and normal post-read checks.
            got = _line_for(srv, sport, book, rid)
            if got and got[0] == 200 and grade_every.regrading(sport):
                published = current(sport, book, rid)
            if not published:
                return _finish_line(srv, sport, book, rid, got)
        if published:
            # A virtual PrizePicks lead must pass current_line's full ladder
            # resolver. Never try one on the early pair-renewal path above.
            focus = focus or listed or (foreground and book == "prizepicks" and rid.startswith("i-v-"))
            result = _line_once(srv, sport, book, rid, published, focus=focus)
            # A player read or a grading wait can span a move, hold, or expiry.
            # Discard that answer. Retry once on a verified replacement only.
            still = current(sport, book, rid)
            if still and still[0] is published[0] and still[1] is published[1]:
                return confirmed(result, published)
            if not still:
                import workspace_listings
                snap = mod.snapshot(srv, sport)
                if not snap or (rid.startswith("s-") and (book, rid) not in snap["index"]):
                    return None
                workspace_listings.view(srv, sport, snap)
                still = current(sport, book, rid)
                # A verified tap can outlast a publication during the audit
                # grade. Both shared reads may return while renewing. Join
                # only existing work, once, then require a fresh pair below.
                if (not still and pinned_primary and not workspace_listings.gone(sport, book, rid)
                        and _join_card_refresh(srv, sport)):
                    still = current(sport, book, rid)
                if not still:
                    return None
            result = _line_once(srv, sport, book, rid, still, focus=focus)
            after = current(sport, book, rid)
            return confirmed(result, still) if after and after[0] is still[0] and after[1] is still[1] else None
        if focus:
            # Shared reads can return immediately while either publication is
            # rebuilt. A player lookup can span that refresh. Reacquire both
            # proofs once before queuing for a full league grade. Never use the
            # unpinned response in the fast path, even if the IDs still match.
            def after_read():
                nonlocal single
                if grade_every.regrading(sport):
                    fresh = current(sport, book, rid, player_only=True)
                    if fresh and (not single or fresh[0] is not single[0] or fresh[1] is not single[1]):
                        single = fresh
                        return read_single(fresh)
            return _line_once(srv, sport, book, rid, focus=True, after_read=after_read)
    return _line_once(srv, sport, book, rid, focus=focus)


def _reviewed_nfl_groups(listing, reviewed, body):
    """Bind one unchanged player's ranges to the *audited* publication.

    A hold on a different player can change every subsequent byte offset.
    Re-locate all rows in the original group (including other books, aliases
    and periods) in order. Never grade from the pre-review bytes. The caller
    rechecks both the hold generation and the live publication after grading.
    """
    import self_audit

    try:
        groups = listing.get("card_groups")
        source = listing["body"]
        if not groups or groups[0] is not source or not isinstance(reviewed, bytes):
            return None
        rec = json.loads(body)["record"]
        if rec["market"]["period"] != "full_game" or rec["market"]["line_type"] != "standard":
            return None
        who = grade_every._name("nfl", rec["player"]["name"])
        spans = groups[1].get(who)
        held = self_audit.holds_of("nfl")
        if not who or not spans or not held or any(
                not h.get("player") or grade_every._name("nfl", h["player"]) == who for h in held.values()):
            return None
        cursor = reviewed.index(b'"records":[') + len(b'"records":[')
        verified = []
        for a, b in spans:
            row = source[a:b]
            record = json.loads(row)
            if self_audit.rkey(record) in held or grade_every._name("nfl", record["player"]["name"]) != who:
                return None
            start = reviewed.find(row, cursor)
            if start < 0 or reviewed[start - 1] not in b"[,":
                return None
            end = start + len(row)
            if reviewed[end] not in b",]":
                return None
            verified.append((start, end))
            cursor = end + 1
        return reviewed, {who: verified}
    except (ValueError, KeyError, TypeError, AttributeError, IndexError):
        return None


def _member_player_card(sport, book, rid, body, published):
    """A member needn't queue behind the warmers grading every other player.
    Leave the ordinary path in charge of startup, holds and incomplete joins.
    _line_answer validates both publications again after this read.
    """
    if not grade_every.regrading(sport):
        return None, None
    if not published:
        return None, "unverified"
    import self_audit
    snap, listing = published
    live = _adapter(sport).current_line(sport, book, rid, player_only=True)
    if not live or live[0] is not snap or live[1] is not listing:
        return None, "replaced"
    generation = self_audit.gen()
    board = _held_body(sport, listing["body"], snap)
    groups = listing.get("card_groups")
    if board is not listing["body"]:
        if sport != "nfl" or book not in ("prizepicks", "underdog") or not rid.startswith("s-"):
            return None, "audit"
        groups = _reviewed_nfl_groups(listing, board, body)
        if not groups or generation != self_audit.gen():
            return None, "audit"
    if self_audit.card_body(sport, book, rid, body) is not body:
        return None, "audit"
    reasons = []
    result = grade_every.current_player_card(sport, book, rid, body, board, groups, reasons.append)
    if generation != self_audit.gen():
        return None, "audit"
    return result, reasons[0] if reasons else None


def _line_once(srv, sport, book, rid, published=None, *, focus=False, after_read=None):
    got = _line_for(srv, sport, book, rid, published) if published else _line_for(srv, sport, book, rid)
    if after_read and got and got[0] == 200:
        result = after_read()
        if result:
            return result
    return _finish_line(srv, sport, book, rid, got, published, focus=focus, after_read=after_read)


def _finish_line(srv, sport, book, rid, got, published=None, *, focus=False, player_only=False, after_read=None):
    _line_stage(sport, "detail_slow")
    if got is not None and sport in ("nba", "nfl") and book == "prizepicks" and str(rid).startswith("s-"):
        # The base card cache can outlive a set of special offers. Only attach
        # choices from the currently bound, unexpired listing at response time.
        import workspace_listings
        import workspace_ladders
        got = workspace_ladders.attach(workspace_listings.LIVE.get(sport), rid, got)
    if got is not None:
        fallback = None
        if focus and got[0] == 200:
            start = time.perf_counter()
            card, fallback = _member_player_card(sport, book, rid, got[1], published)
            if card is not None:
                __import__("card_ready").note(sport, "player_grade", (time.perf_counter() - start) * 1000)
                return 200, card
        if player_only:
            return None  # failed subset checks: restart through the ordinary snapshot and hold gates
        asked = time.perf_counter()
        if published:
            ready = std_ready(srv, sport, card=(book, rid), published=published)
        elif after_read and fallback == "unverified" and sport == "nba" and book == "prizepicks" and rid.startswith("s-"):
            ready = std_ready(srv, sport, card=(book, rid))
            if ready is _CARD_RENEWED:
                # The signal is not proof. Re-pin, re-read and recheck. On a miss
                # use the ordinary full path once, discarding the unpinned bytes.
                return after_read() or _line_answer(srv, sport, book, rid)
        else:
            ready = std_ready(srv, sport)
        _line_stage(sport, "standard_slow", fallback)
        if (asked := time.perf_counter() - asked) >= .25:
            head = str(rid)[:2]                       # fixed names only, never the offer itself
            __import__("card_ready").waited(sport, " ".join((
                "early copy" if getattr(getattr(threading, "current_thread", object)(), "name", "") == "cards-ready" else "member", head if head in ("s-", "i-", "x-") else "other id",
                "pinned" if published else "not pinned", fallback or ("no longer needed" if focus else "one-player way not tried"))), asked)
        if ready is False:
            return None
        got = _held_card(sport, book, rid, got)
        _line_stage(sport, "grade_slow")
    # A pinned read is rechecked by _line_answer. A fallback may have waited
    # behind a league grade while its app withdrew a line.
    return got if published else _visible_primary(sport, book, rid, got)


def _visible_primary(sport, book, rid, got, snap=None):
    """Apply actual withdrawals to a shared card without rewriting the cached answer.

    The full board can still index a moved or pulled offer. A first absence
    isn't a withdrawal. Never match or substitute another offer by number.
    """
    if not got or sport not in ("nba", "nfl") or not str(rid).startswith("s-"):
        return got
    import workspace_listings
    omitted = workspace_listings.card_omissions(sport, book, rid, snap)
    if not omitted:
        return got
    if (book, rid) in omitted:
        return None
    if got[0] == 200 and b'"books"' in got[1]:
        doc = json.loads(got[1])
        rows = doc.get("books") or []
        kept = [r for r in rows if (r.get("platform"), r.get("row_id")) not in omitted]
        if len(kept) != len(rows):
            return 200, json.dumps(dict(doc, books=kept), separators=(",", ":")).encode()
    return got


def _research_cut(snap):
    """A compact reference to this publication, never the board itself in a shared-cache key."""
    if snap is None:
        return None
    gen, at = snap.get("gen"), snap.get("at")
    if gen is not None or at is not None:
        return gen, at
    body = snap.get("body")
    return hashlib.sha256(body).digest() if isinstance(body, bytes) else None


def _line_for(srv, sport, book, rid, published=None):
    """(status, body bytes) of one line's research doc (shared single flight), or None when it is not on a board now."""
    import book_providers
    snap = None
    state = ()                                     # lw-1209: the NFL / NBA card's record + withheld-line state (line_state)
    pin = os.environ.get("SCOUT_RESEARCH_1220") != "0"
    if book not in BOOKS and book in book_providers.providers() and str(rid).startswith("x-"):
        # audit 2026-11-05 A2/B4: an extra book's line (Sleeper, Dabble) opens the board player's research doc at its own line.
        # card-why 2026-11-06: NBA / NFL too; a FanDuel / BetRivers row of the sports board itself (no "x-" id) keeps its own doc
        p = book_providers.providers()[book]
        if not book_providers.enabled(book) or sport not in p["sports"]:
            return None
        import workspace_books
        if workspace_books.withdrawn(book):
            return None
        fn = lambda: workspace_books.line_doc(srv, sport, book, rid)
    elif sport == "cs2":
        # CS2 and LoL publish by replacing fields of the same mapping. Copy its
        # outer shell before reading the revision, row, history and sibling lines.
        snap = snapshot(srv) if book in BOOKS else None
        if pin and snap is not None:
            snap = dict(snap)
            state = (_research_cut(snap),)
        if entry := ((snap or {}).get("research_cards") or {}).get((book, rid)):
            import cs2_research_listings
            doc = cs2_research_listings.card(srv, entry)
            return (200, json.dumps(doc, separators=(",", ":")).encode()) if doc else None
        if snap is None or (book, rid) not in snap["index"]:
            return None
        fn = (lambda: _line_body(srv, book, rid, snap)) if pin else (lambda: _line_body(srv, book, rid))
    elif sport == "lol":
        mod = _adapter("lol")
        snap = mod.snapshot(srv)
        if pin and snap is not None:
            snap = dict(snap)
            state = (_research_cut(snap),)
        if snap is None or (book, rid) not in snap["index"]:
            return None
        fn = (lambda: mod.line_doc(srv, book, rid, snap=snap)) if pin else (lambda: mod.line_doc(srv, book, rid))
    else:
        mod = _adapter(sport)
        snap = published[0] if published else mod.snapshot(srv, sport)
        if sport in ("nba","nfl") and book in BOOKS and str(rid).startswith("i-"):
            import workspace_listings
            listing = published[1] if published else workspace_listings.view(srv, sport, snap)
            _line_stage(sport, "snapshot_slow")
            return workspace_listings.line(listing, book, rid)
        _line_stage(sport, "snapshot_slow")
        if snap is None:
            return None
        if sport in ("nba", "nfl") and book in BOOKS and str(rid).startswith("s-"):
            import workspace_listings
            if workspace_listings.gone(sport, book, rid):
                return None
        if (book, rid) not in snap["index"]:
            card = snap.get("pending_cards", {}).get((book, rid))
            if sport in ("soccer", "tennis"):
                import workspace_expansion_ladder
                if card is None:
                    card = workspace_expansion_ladder.item(snap, book, rid, time.time())
                if card and (card.get("rec") or {}).get("price_ladder_only") and not (
                        workspace_expansion_ladder.open_card(card, sport, time.time())):
                    return None
            if card is None:
                return None
        if sport in NEW_SPORTS or sport in ("soccer","tennis"):
            # A retained provider id may already be a different number or have
            # changed forecast status during the cache lifetime of its card.
            state = (snap.get("at"),)
        if hasattr(mod, "line_state"):
            # lw-1209 (NFL / NBA): the card key carries the record's revision, hold / withheld mark and the prop's withheld
            # lines, and the doc is built from that same snapshot - a held line never gets a ladder cached while it was unheld
            state = (getattr(mod, "shared_line_state", mod.line_state)(snap, book, rid, sport),)
            fn = lambda: mod.line_doc(srv, sport, book, rid, snap=snap)
        elif pin and (sport in NEW_SPORTS or sport in ("soccer", "tennis", "dota")):
            snap = dict(snap)
            state = (_research_cut(snap),)
            fn = lambda: mod.line_doc(srv, sport, book, rid, snap=snap)
        else:
            fn = lambda: mod.line_doc(srv, sport, book, rid)
        if sport in NEW_SPORTS and hasattr(mod, "price_state"):
            state += mod.price_state(snap, book, rid)

    def compute():
        st, doc = fn()
        if st == 200 and sport in ("nba", "nfl"):         # fresh-1223: "checked" is when the app last listed this line
            import workspace_listings
            doc = workspace_listings.confirm(sport, book, rid, doc)
        if st == 200 and isinstance(doc, dict):
            import role_context
            doc = role_context.enrich(workspace_h2h.enrich(doc))
        t = time.perf_counter()
        import grade_display                           # nw-1220: frozen model files' phrases (saved reasons, panels) in neutral words
        body = grade_display.neutral_words(json.dumps(doc, default=str, separators=(",", ":"))).encode()
        rec = getattr(_LINE_TL, "rec", None) if sport == "cs2" else None
        if rec is not None:                            # ct-1204: the encode step of this thread's own build
            _LINE_TL.rec = None
            rec["steps"].append(("encode", round((time.perf_counter() - t) * 1000, 1)))
            rec["bytes"] = len(body)
            if getattr(_LINE_TL, "fc_busy", False):    # built without its saved forecast: this copy is shared for LINE_TTL, and
                __import__("card_ready").line_cut((sport, book, rid), LINE_TTL)      # never the last finished card
            if rec.get("history") == "busy":           # built while every history slot was busy: never the last finished card, and
                __import__("card_ready").line_cut((sport, book, rid), LINE_BUSY_TTL)
                return st, body, LINE_BUSY_TTL         # kept 2 s, not 15 (the next open reads the year, not a chartless copy)
        return st, body
    import dfs_platforms                           # dfs-1 changes an extra book's line doc: its flag joins the key (() while off)
    key = ("ws_line", sport, book, rid) + dfs_platforms.key(book) + state
    if book == "dabble":
        return book_providers.shared_with_dabble(srv, key, compute, (sport,), ttl=LINE_TTL)
    result = srv.shared(key, compute, ttl=LINE_TTL)
    if book == "epick" and book_providers.state(book).get("withdrawn") is True:
        return None
    return _visible_primary(sport, book, rid, result, snap)


@_timed_read
def get_line(h, srv, q, member, scratch, name):
    t = time.perf_counter()
    _LINE_TL.member_step = t if q.get("sport") in ("nba", "nfl") else None
    try:
        got = _line_shared(h, srv, q, True)
    finally:
        _LINE_TL.member_step = None
    __import__("card_ready").stage("line_rest")
    if got is None:
        return h.send(404, {"error": "not found"})
    __import__("card_ready").note(q.get("sport") or "cs2", "whole_line", (time.perf_counter() - t) * 1000)   # diagnostics only
    st, body = got
    return h.send(st, body)


def get_market_more(h, srv, q, member, scratch, name):
    """More pregame, research-only groups from the already authorized board."""
    import self_audit
    import workspace_expansion_ladder as ladders
    sport = _sport_q(h, srv, q)
    if sport not in ("soccer", "tennis") or not ladders.enabled():
        return h.send(404, {"error": "not found"})
    stat, player = q.get("stat", ""), q.get("player", "")
    start, size = q.get("offset", "0"), q.get("limit", "32")
    if (any(not isinstance(s, str) or len(s) > 80 or (s and not s.isprintable()) for s in (stat, player))
            or any(not isinstance(s, str) or not s.isascii() or not s.isdecimal() or len(s) > 5 for s in (start, size))
            or int(start) > 18000 or not 1 <= int(size) <= 48):
        return h.send(400, {"error": "invalid market filter"})
    snap = _adapter(sport).snapshot(srv, sport)
    if not snap or snap.get("sport", sport) != sport:
        return h.send(503, {"error": "board unavailable"})
    page = ladders.page(snap, stat=stat.strip(), player=player.strip(), offset=int(start), limit=int(size))
    records = []
    for row in page["records"]:
        if (row.get("sport") != sport or not row.get("price_ladder_only") or row.get("slip_ok")
                or row["offer"].get("platform") != "prizepicks"):
            continue
        if self_audit.held_record(sport, row):
            row = self_audit.hide(row, self_audit.holds_of(sport).get(self_audit.rkey(row)))
        records.append(grade_every.member_row(sport, row))
    return h.send(200, dict(page, records=records, sport=sport))


def get_research_index(h, srv, q, member, scratch, name):
    import research_index
    sport = _sport_q(h, srv, q)
    if not sport:
        return h.send(404, {"error": "not found"})
    return h.send_shared(("ws_research_index", sport), 200, research_index.snapshot(sport, time.time()))


def get_community(h, srv, q, member, scratch, name):
    """The last parameter is the signed-in name. It never controls which route is served."""
    import research_index
    # The member aggregate is cached by sport permissions. Test stores must
    # neither read nor populate that cache, even on a matching permission set.
    if scratch or smoke_ns.active() or h.load_test():
        return h.send(200, {"minimum": 10, "rows": []})
    allowed = tuple(sorted(sp for sp, on in access(h, srv, q).items() if on))

    def compute():
        answer = research_index.community(store(), allowed, time.time())
        return 200, json.dumps(answer, separators=(",", ":"), allow_nan=False).encode()

    try:
        st, data = srv.shared(("ws_community", allowed), compute, ttl=90, wait=3)
    except Exception:
        return h.send(503, {"error": "community_unavailable"}, headers={"Retry-After": "10"})
    return h.send(st, data)


def get_research_games(h, srv, q, member, scratch, name):
    """The directory reads saved team prices only. Failure here cannot break /team-odds."""
    import team_odds
    sport = _sport_q(h, srv, q)
    if sport not in team_odds.SPORTS or not team_odds.on():
        return h.send(404, {"error": "not found"})
    try:
        import research_games
        st, body = research_games.shared(srv, sport)
    except Exception:
        return h.send(503, {"error": "games_unavailable"}, headers={"Retry-After": "10"})
    return h.send_shared(("ws_research_games", sport), st, body,
                         headers={"X-Served-At": datetime.now(timezone.utc).isoformat(timespec="milliseconds")})


_RESEARCH_READERS = threading.BoundedSemaphore(3)
_RESEARCH_SPLIT_HITS = {}


def _research_on():
    return os.environ.get("SCOUT_RESEARCH_1220") != "0"


def _research_key(raw):
    # Identical card revisions share a result. The document may also change with no line move.
    return ("ws_player_research", hashlib.sha256(raw).digest())


def _research_answer(srv, raw, background=False):
    """GET player-research's shared answer for one card's /line bytes. background (card_ready's one thread): takes none of the members'
    three reader places, so making an early copy never answers a member "busy"."""
    def compute():
        if not background and not _RESEARCH_READERS.acquire(blocking=False):
            return 503, b'{"error":"busy"}'
        try:
            import player_research
            source = json.loads(raw)
            cs2 = (source.get("record") or {}).get("sport") == "cs2"
            if cs2:
                import player_research_cs2
                player_research_cs2._EARLY.short = False
            doc = player_research.for_line(srv, source)
            if cs2:
                __import__("card_ready").research_cut(_research_key(raw), player_research_cs2._EARLY.short)
            if (source.get("record") or {}).get("sport") in ("cs2", "lol"):
                import player_research_split
                player_research_split.prepare(srv, source["record"], doc)
            return 200, json.dumps(doc, allow_nan=False, separators=(",", ":")).encode()
        finally:
            if not background:
                _RESEARCH_READERS.release()
    return srv.shared(_research_key(raw), compute, ttl=15, wait=3)


def get_player_split(h, srv, q, member, scratch, name):
    return get_player_research(h, srv, q, member, scratch, name, split=True)


@_timed_read
def get_player_research(h, srv, q, member, scratch, name, *, split=False):
    """Optional player research. Derive identity and cutoff from the same visible line as the card."""
    if split:
        import player_research_split
        args = player_research_split.params(q)
        if args is None:
            return h.send(400, {"error": "invalid split"})
        if not srv.studio_rate_ok(member, None, bucket=_RESEARCH_SPLIT_HITS, limit=120):
            return h.send(429, {"error": "split_limit"}, headers={"Retry-After": "5"})
    got = _line_shared(h, srv, q, not split)
    __import__("card_ready").stage("line_rest")
    if got is None:
        return h.send(404, {"error": "not found"})
    st, raw = got
    if st != 200:
        return h.send(st, raw)
    key = _research_key(raw)
    try:
        st, body = _research_answer(srv, raw)
        __import__("card_ready").stage("research")
        if st == 200 and (split or q.get("rev")):
            data = json.loads(body)
            ident = data.get("identity") or {}
            if q.get("rev") != ident.get("revision") or (split and any(q.get(k) != ident.get(k) for k in ("sport", "id", "book"))):
                return h.send(409, {"error": "offer_changed"})
            if split:
                rec = json.loads(raw)["record"]
                if not player_research_split.current(srv, rec, data, args[0]):
                    return h.send(409, {"error": "refresh_research"})
                digest = hashlib.sha256(json.dumps(args, separators=(",", ":")).encode()).digest()
                def calculate():
                    if not _RESEARCH_READERS.acquire(blocking=False):
                        return 503, b'{"error":"busy"}'
                    try:
                        out = player_research_split.estimate(srv, rec, data, *args)
                        if out is None:
                            return 409, b'{"error":"refresh_research"}'
                        return 200, json.dumps(out, allow_nan=False, separators=(",", ":")).encode()
                    finally:
                        _RESEARCH_READERS.release()

                # No member state or supplied stats in the shared copy. The chart token includes every row.
                st, body = srv.shared(("ws_split", key[1], digest), calculate, ttl=120, wait=3)
    except Exception:
        return h.send(503, {"error": "research_unavailable"}, headers={"Retry-After": "5"})
    return h.send(st, body)


def policy_letter(p, book, variant, multiplier=None):
    """The shared policy's letter at one chance (px-1's member display re-reads a stored letter at the corrected chance). This module is
    the member app's gradecore boundary (gradecore/tests/test_core.py); no capture, no stake."""
    from gradecore import policy
    return policy.grade(p, book, variant, multiplier=multiplier).letter


def get_team_odds(h, srv, q, member, scratch, name):
    """to-1: the match banner's team prices, one shared body per sport (team_odds.py). Display only."""
    import team_odds
    sport = _sport_q(h, srv, q)
    if sport not in team_odds.SPORTS:
        return h.send(404, {"error": "not found"})
    if sport == "cs2":
        snap, rec = (lambda: snapshot(srv)), record_of
    else:
        snap = (lambda: _adapter("lol").snapshot(srv)) if sport == "lol" else (lambda: _adapter(sport).snapshot(srv, sport))
        rec = (lambda x: x) if sport == "dota" else team_odds.index_record
    prefer = (getattr(h, "headers", None) or {}).get("Prefer")
    st, body = team_odds.for_card(srv, sport, snap, rec, prefer)
    if st == 202:
        return h.send(202, body, headers={"Retry-After": "2", "Preference-Applied": "respond-async"})
    # X-Served-At: the server's clock as this copy leaves, so an open card ages each price on the server's clock
    return h.send_shared(("ws_team_odds", sport), st, body, headers={"X-Served-At": datetime.now(timezone.utc).isoformat(timespec="milliseconds")})


PMAPS_TTL = 120


def _v3_request(h):
    """The v3 interface is on for this request (SCOUT_UI_V3=1 or the owner's preview cookie). Off: player-maps is the unknown route."""
    try:
        fn = getattr(h, "_v3_on", None)
        return bool(fn and fn())
    except Exception:
        return False


def _pmaps_job(x):
    """(shared key, compute) of the player-maps answer for a board row (the card's read and the card warm share both)."""
    nick, team, pid = _nick(x), x.get("team_name") or x.get("team"), x.get("player_id")
    mid, kind = event_id(x)
    if kind != "canonical":
        mid = None  # A derived book slug can resemble an HLTV ID without establishing the match.

    def compute():
        import hltv_maps
        doc = hltv_maps.card_doc(nick, team, mid, player_id=pid)
        import two_map_history
        if two_map_history.on():
            doc["tmh"] = 1                          # tm-1: the card may read /player-series (flag off: no field, no request)
        if doc.get("state") == "unavailable":
            return 503, json.dumps({"error": "hltv_unavailable"}).encode()
        return 200, json.dumps(doc, default=str, separators=(",", ":")).encode()
    return ("ws_pmaps", _norm(nick), _norm(team), str(mid or ""), str(pid or ""), datetime.now(timezone.utc).date().isoformat()), compute


def get_player_maps(h, srv, q, member, scratch, name):
    """v3 player card (web/v3/player.js): HLTV per-map raw totals (12 mo / 3 mo) of the board row's player + the current map pool
    (hltv_maps.card_doc). The player is the row's own (nick / team from the board, never from the request), so the cache holds
    at most one answer per board row; one shared single flight per row (srv.shared) over hltv_maps' per-player single flight.
    Display only: HLTV only (owner 2026-11-20), never a grade input. A failed HLTV read is a 503 (kept FAIL_KEEP s), never data."""
    book, rid = q.get("book"), q.get("id")
    if (q.get("sport") or "cs2") != "cs2" or book not in BOOKS or not isinstance(rid, str) or not _ID_RE.match(rid):
        return h.send(404, {"error": "not found"})
    if snapshot(srv) is None or (book, rid) not in _SNAP["index"]:
        return h.send(404, {"error": "not found"})
    x = _SNAP["index"][(book, rid)]
    key, compute = _pmaps_job(x)
    try:
        st, body = srv.shared(key, compute, ttl=PMAPS_TTL)
    except Exception:
        return h.send(503, {"error": "hltv_unavailable"}, headers={"Retry-After": "5"})
    if st != 200:
        return h.send(st, body, headers={"Retry-After": "5"}) if st == 503 else h.send(st, body)
    return h.send(st, body)


def get_player_compare(h, srv, q, member, scratch, name):
    """CS2 card. Members can select a current board offer, never arbitrary match or player IDs."""
    book, rid = q.get("book"), q.get("id")
    if (q.get("sport") != "cs2" or _sport_q(h, srv, q) != "cs2" or book not in BOOKS
            or not isinstance(rid, str) or not _ID_RE.fullmatch(rid)):
        return h.send(404, {"error": "not found"})
    snap = snapshot(srv)
    index = snap["index"] if snap else {}
    x = index.get((book, rid))
    if not x:
        return h.send(404, {"error": "not found"})
    import cs2_matchups
    event = event_id(x)[0]
    fx = cs2_matchups.fixture(event, (
        (r.get("player_id"), _nick(r), r.get("team_name") or r.get("team"),
         r.get("opp_name") or r.get("opponent"), _role(r))
        for r in index.values() if event_id(r)[0] == event))
    if not fx or not any(str(p["id"]) == str(x.get("player_id")) for p in fx["listed"]):
        return h.send(200, {"event": event, "players": [], "reason": "lineup_pending"})
    key, compute = cs2_matchups.job(fx, role_label=srv.card_role_label)
    try:
        st, body = srv.shared(key, compute, ttl=300, wait=8)
    except Exception:
        return h.send(503, {"error": "hltv_unavailable"}, headers={"Retry-After": "5"})
    return h.send(st, body)


def _series_on():
    return os.environ.get("SCOUT_TWO_MAP_HISTORY") == "1"


def _pseries_job(x):
    """(shared key, compute) of the player-series answer for a board row (the card's read and card_ready share both)."""
    nick, team = _nick(x), x.get("team_name") or x.get("team")

    def compute():
        import two_map_history
        doc = two_map_history.for_player(nick, team)
        if doc.get("state") == "unavailable":
            return 503, json.dumps({"error": "hltv_unavailable"}).encode()
        return 200, json.dumps(doc, default=str, separators=(",", ":")).encode()
    return ("ws_pseries", _norm(nick), _norm(team)), compute


def get_player_series(h, srv, q, member, scratch, name):
    """tm-1 (owner 2026-11-30): the board row's player's completed HLTV BO3s of the last 12 months with the maps in order and the
    verified kills / headshots per map (two_map_history.py), for the v3 card's two-map history. One answer per player, not per map
    pair: the card filters the picked pair and compares today's line itself. Same rules as player-maps: the player is the row's
    own, one shared single flight per player over the module's own HLTV single flight, a failed read is a 503, never data.
    Display only: never a grade input."""
    book, rid = q.get("book"), q.get("id")
    if (q.get("sport") or "cs2") != "cs2" or book not in BOOKS or not isinstance(rid, str) or not _ID_RE.match(rid):
        return h.send(404, {"error": "not found"})
    if snapshot(srv) is None or (book, rid) not in _SNAP["index"]:
        return h.send(404, {"error": "not found"})
    key, compute = _pseries_job(_SNAP["index"][(book, rid)])
    try:
        st, body = srv.shared(key, compute, ttl=PMAPS_TTL)
    except Exception:
        return h.send(503, {"error": "hltv_unavailable"}, headers={"Retry-After": "5"})
    if st == 503:
        return h.send(st, body, headers={"Retry-After": "5"})
    return h.send(st, body)


def get_mine(h, srv, q, member, scratch, name):
    before = q.get("before") or None
    if before and not _BEFORE_RE.match(before):
        return h.send(400, {"error": "bad before"})
    limit = srv.qint(q, "limit", MINE_PAGE, 1, wstore.PAGE_MAX)
    st = store()
    rev = st.rev(member)
    newest = before is None and limit == MINE_PAGE      # the one page kept: a member can never fill the cache with other pages
    ent = _PRIVATE.get((member, "mine")) if newest else None
    if ent is not None and ent[3] == rev:
        return _send_private(h, srv, ent)
    if _limited(h, srv, "mine", member, MINE_PER_MIN):  # only a read that reaches the database counts
        return None
    doc = st.mine(member, before, limit)
    _receipt_moves(srv, doc.get("receipts") or [])
    # Revision numbers are local to one account. Bind every page, including
    # older pages, to the same opaque handle as /me before caching it.
    doc.update(as_of=wstore.iso(), rev=rev, member=member)
    ent = _entry(json.dumps(doc, default=str, separators=(",", ":")).encode(), rev)
    if newest:
        _PRIVATE.put((member, "mine"), ent)
    return _send_private(h, srv, ent)


SETTLED = ("hit", "miss", "push")


def _receipt_ident(r, match_key):
    """closing_lines.ident of the offer a CS2 receipt was tracked on, from the receipt's own frozen fields (the same rule:
    match_key is event_id(x)[0], the platform is the book, the line type is line_type_of(x)). None for a row-<hash> key."""
    if not match_key or str(match_key).startswith("row-") or not r.get("nick") or not r.get("prop"):
        return None
    book = r.get("platform") or "underdog"
    lt = r.get("line_type") if book == "prizepicks" and r.get("line_type") in ("goblin", "demon") else "standard"
    return "|".join(("cs2", book, str(match_key), _norm(r["nick"]), str(r["prop"]), str(r.get("scope") or "12"), lt))


def _lol_unit(settle_key):
    """(platform, market_key) from a LoL receipt's settle_key "lol|<platform>|<market_key>|<line>|<side>"."""
    parts = str(settle_key or "").split("|")
    if len(parts) < 5 or parts[0] != "lol":
        return None
    return parts[1], "|".join(parts[2:-2])


def _receipt_moves(srv, receipts):
    """SCOUT_LINE_MOVE_NOTES (wording only): a settled receipt whose market was bumped between its opening and closing line
    gets `line_move` (closing_lines.move_note) - "Opened 15.5 (Over won) · closed 16 (push)". status, final and every count stay
    exactly as settled at the member's own line. Only when the opening line is known for that offer (CS2: the closing row saved
    at lock; LoL: the market's first event was its open; NBA / NFL: the offer's first stored revision, from the sports API) and
    the member's line sits between the two. Runs once per member rev (the page is cached by rev); reads are indexed, chunked
    and behind bounded caches (NBA / NFL: at most workspace_sports.MOVE_CALLS short sports-API reads). Never breaks My picks."""
    keys = [(r, r.pop("_match_key", None), r.pop("_settle_key", None)) for r in receipts]
    try:
        import closing_lines as cl
        if not cl.move_notes_on():
            return
        settled = [(r, mk, sk) for r, mk, sk in keys if r.get("status") in SETTLED and isinstance(r.get("final"), (int, float))
                   and isinstance(r.get("line"), (int, float))]
        cs2 = [(r, _receipt_ident(r, mk)) for r, mk, _ in settled if r.get("sport") == "cs2"]
        cs2 = [(r, i) for r, i in cs2 if i]
        rows = cl.lookup_idents([i for _, i in cs2], starts={i: r.get("start_utc") for r, i in cs2}) if cs2 else {}
        for r, i in cs2:
            mv = cl.row_note(rows.get(i), r["line"], r["final"], r.get("platform"))
            if mv:
                r["line_move"] = mv
        lol = [(r, _lol_unit(sk)) for r, _, sk in settled if r.get("sport") == "lol"]
        lol = [(r, u) for r, u in lol if u]
        if lol:
            moves = _adapter("lol").line_moves(srv, [u for _, u in lol])
            for r, u in lol:
                oc = moves.get(u)
                mv = cl.row_note({"open_line": oc[0], "line": oc[1]}, r["line"], r["final"], u[0]) if oc else None
                if mv:
                    r["line_move"] = mv
        sp = [(r, _sports_offer(r, sk)) for r, _, sk in settled if r.get("sport") in ("nba", "nfl")]
        sp = [(r, o) for r, o in sp if o]
        if sp:
            moves = _adapter("nba").line_moves(srv, [(o[0], o[1], r.get("start_utc")) for r, o in sp])
            for r, o in sp:
                oc = moves.get(o)
                mv = cl.row_note({"open_line": oc[0], "line": oc[1]}, r["line"], r["final"], o[0]) if oc else None
                if mv:
                    r["line_move"] = mv
    except Exception:
        pass


def _sports_offer(r, settle_key):
    """(platform, offer_id) of an NBA / NFL receipt, from its settle_key (workspace_sports.settle_key_offer), its league matching."""
    import workspace_sports
    u = workspace_sports.settle_key_offer(settle_key)
    return (u[1], u[2]) if u and u[0] == r.get("sport") else None


def get_results(h, srv, q, member, scratch, name):
    sport = _sport_q(h, srv, q)
    if sport is None or sport not in SPORTS:
        return h.send(404, {"error": "not found"})
    if sport == "cs2":
        st_, body_ = srv.shared(("results",), lambda: (200, json.dumps(srv.results_payload(), default=str).encode()), ttl=300)
        return h.send_shared(("results",), st_, body_, keep=300)
    mod = _adapter(sport)

    def compute():
        try:
            doc = mod.results(srv) if sport == "lol" else mod.results(srv, sport)
        except mod.Down:                        # not written yet, or the sports API down: the page says so, never a zero
            return 503, b'{"error":"results_unavailable"}'
        return 200, json.dumps(doc, default=str, separators=(",", ":")).encode()
    k_ = ("ws_results", sport) + ((units_all.key(),) if sport == "lol" else ())     # ua-1 changes the LoL record's words
    st_, body_ = srv.shared(k_, compute, ttl=300)
    return h.send_shared(k_, st_, body_, keep=300) if st_ == 200 else h.send(st_, body_)


def get_state(h, srv, q, member, scratch, name):
    st = store()
    rev = st.state_rev(member)
    ent = _PRIVATE.get((member, "state"))
    if ent is None or ent[3] != rev:
        ent = _entry(json.dumps(st.get_state(member), separators=(",", ":")).encode(), rev)
        _PRIVATE.put((member, "state"), ent)
    return _send_private(h, srv, ent)


def _tally_of(ser, line, n):
    """Over, under and push at this line over the newest n results, the same count the research panel makes from the same rows."""
    s = ser[:n]
    if not s:
        return None
    return {"over": sum(g["value"] > line for g in s), "under": sum(g["value"] < line for g in s), "push": sum(g["value"] == line for g in s), "n": len(s)}


_HITS_EMPTY = b'{"rows":{},"complete":false}'


def _hits_sig(x, cols):
    """Book IDs and even an identical saved L10 can recur on a different player, fixture or period."""
    return (x.get("line"), x.get("l10_n"), x.get("l10_over"), x.get("l10_push"),
            x.get("player_id"), _nick(x), x.get("team_name") or x.get("team"),
            x.get("opp_name") or x.get("opponent"), event_id(x)[0], x.get("start"),
            x.get("prop"), x.get("scope") or "12", cols, os.environ.get("SCOUT_RESEARCH_1220") != "0",
            offer_rev(x) if draft_terms_on() else None)


def _hits_key(snap):
    items = list(snap['index'].items())
    cols = workspace_h2h.board_enabled()              # SCOUT_BOARD_H2H: the H2H and Season columns ride on this same shared pass
    key = tuple((book, rid, _hits_sig(x, cols)) for (book, rid), x in items)
    return items, (("h2h",) + key if cols else key), cols


def _hits_doc(srv, snap):
    """L5 and L20 of the CS2 board. A board row only carries L10, so the rest comes from the same HLTV rows /line reads, only when
    they reproduce the saved L10. One pass at a time, HITS_BUDGET_S at most, one history slot at a time: a member never waits on
    it, later passes go on from what the earlier ones left in the shared history cache, and rows it has not reached show L10.
    Members' reads go through _hits_request (the background filler below runs these passes); this stays the one pass."""
    d = _HITS_DOC
    items, key, cols = _hits_key(snap)
    published = d.get("published")
    if published and published[0] == key and time.time() - d["at"] < d["ttl"]:
        return published[1]
    if not d["lock"].acquire(blocking=False):
        return _hits_open(snap)
    try:
        return _hits_pass(srv, items, key, cols, HITS_BUDGET_S, snap.get('index'))[0]
    finally:
        d["lock"].release()


def _hits_pass(srv, items, key, cols, budget, board=None):
    """One budgeted pass under _HITS_DOC["lock"] -> (body, complete, rows still without a history). `board` (the board index the
    pass read) is published in the same update as the copy (built_for), so a read can tell which board a copy belongs to."""
    d = _HITS_DOC
    # owner 2026-11-06 (phone screenshot, most CS2 rows L10 only): a moved line used to wipe every filled row and restart the
    # pass, so on a busy board it rarely finished. Rows still on the board at the same line are KEPT; only new or moved rows
    # are read, missing ones first, and the pass walks that short list.
    if d.get('key') != key:
        live = {f"{book}|{rid}": _hits_sig(x, cols) for (book, rid), x in items}
        sigs = d.get('sigs') or {}
        kept = {k: v for k, v in (d.get('rows') or {}).items() if k in live and sigs.get(k) == live[k]}
        d.update(key=key, cursor=0, rows=kept, sigs={k: sigs[k] for k in kept})
    t0, rows, complete, missing, failed = time.time(), dict(d.get('rows', {})), True, 0, None
    pend = d.setdefault('h2h_pending', set())          # rows whose H2H cell waits for the opponent's roster core (h2h_core)
    todo = [it for it in items if f"{it[0][0]}|{it[0][1]}" not in rows or f"{it[0][0]}|{it[0][1]}" in pend]
    start = 0
    for i in range(start, len(todo)):
        (book, rid), x = todo[i]
        if i > start and time.time() - t0 > budget:
            complete = False
            break
        # owner 2026-11-04: L5 is never empty when L10 is shown, and L20 counts the games he has (e.g. 14/17), so the newest
        # HLTV results count even when they do not reproduce the saved L10 exactly
        k = f"{book}|{rid}"
        if k in rows and k in pend:         # only its H2H cell waits for the roster core: no new history read (memory only)
            try:
                full = _history(srv, x, full=True, peek=True) or {}
                if full.get("ser"):
                    hh = _core_h2h(srv, x, x.get("opp_name") or x.get("opponent"), x.get("line"), board=True, full=full)
                    if hh is not CORE_PENDING:
                        rows[k] = dict(rows[k], h2h=hh)
                        pend.discard(k)
            except Exception as e:          # noqa: BLE001
                failed = failed or e
            continue
        try:                                # review of N3: one row that raises is left out (shows L10), never the whole fill
            full = _history(srv, x, full=True) or {}
            ser = full.get("ser")
            if ser:
                # l10: the HLTV count of the same series (the v3 CS2 row shows it, never the saved BO3.gg + HLTV L10, so row = card)
                row = {"line": x.get('line'), "l5": _tally_of(ser, x.get("line"), 5), "l10": _tally_of(ser, x.get("line"), 10),
                       "l20": _tally_of(ser, x.get("line"), 20), **research_trends.fields(ser, x.get("line"))}
                if draft_terms_on():
                    # A late /hits response must identify the same record the
                    # browser is painting, including the exact provider offer.
                    scope = x.get("scope") or "12"
                    row.update(revision=offer_rev(x), event=event_id(x)[0], player=_norm(_nick(x)),
                               stat=x.get("prop"), period=SCOPE.get(scope, (scope, scope))[0])
                if cols:                    # the history just read is passed on: one history read per row (700-load test)
                    hh = _core_h2h(srv, x, x.get("opp_name") or x.get("opponent"), x.get("line"), board=True, full=full)
                    if hh is CORE_PENDING:
                        pend.add(f"{book}|{rid}")  # the cell stays empty; a later pass fills it from memory (no history re-read,
                        hh = None                  # no extra fill: 700-load review 2026-11-21 saw every row filled twice)
                    else:
                        pend.discard(f"{book}|{rid}")
                    row.update(h2h=hh, season=workspace_h2h.board_season(ser, x.get("line")))
                d.setdefault('sigs', {})[f"{book}|{rid}"] = _hits_sig(x, cols)
                rows[f"{book}|{rid}"] = row
            else:
                missing += 1
        except Exception as e:              # noqa: BLE001
            missing += 1
            failed = failed or e
    if failed is not None:
        _hits_log(key, failed)
        failed = None                       # an error kept in a variable keeps this whole pass, and with it the board, in memory
    pend &= {f"{book}|{rid}" for (book, rid), _ in items}   # rows gone from the board stop waiting
    d['rows'] = rows
    body = json.dumps({"rows": rows, "complete": complete}, separators=(",", ":")).encode()
    if d["body"] == body:
        body = d["body"]                    # identical bytes: the same object, so nothing is compressed again
    # A reader during the next slice must check the signatures of these exact rows, not the in-progress pass.
    d.update(body=body, at=time.time(), ttl=HITS_TTL if complete else HITS_FILL_TTL, built_for=board,
             published=(key, body, rows, d.get("sigs", {})), open=None)
    return body, complete, missing


# Owner site audit 2026-11-06 N3: L5 / L20 / H2H / SZN cells stayed blank on many CS2 rows until the player was opened (and the
# "+N more props" rows started blank): the pass above only ran inside a member's /hits read, HITS_BUDGET_S of work at most once
# every HITS_FILL_TTL s, so a full board took tens of minutes to fill. Now ONE background thread runs the passes back to back
# (HITS_SLICE_S each, publishing after every slice) from the first /hits read on, and every new board build hands it the new
# board at once, so the hit rates arrive with the board. A member's read never does that work: it returns the copy as it stands
# (the very first read after a start waits at most HITS_BUDGET_S for the first slice). One history slot at a time (the other
# _HIST_SLOTS stay free for cards being opened), the same shared history cache, no new query: safe at 700 members.
HITS_SLICE_S = 2.0          # the filler publishes what it has read at least this often
HITS_IDLE_S = 300           # with the board filled and no new board, the filler thread ends after this long (a read restarts it)
HITS_RETRY_S, HITS_RETRIES = 5.0, 2     # rows left without a history (a busy slot) are tried again this soon, this many times
_HITS_FILL = {"thread": None, "gen": 0, "srv": None, "snap": None, "kicked": None, "done_key": None, "done_at": 0.0,
              "logged": None, "wake": threading.Event(), "first": threading.Event(), "lock": threading.Lock()}


def _hits_log(key, e):
    """A hit-rate row or slice that raised: logged once per board (its exception type and a short message), never per row."""
    f = _HITS_FILL
    if f["logged"] == key:
        return
    f["logged"] = key
    sys.stderr.write(f"  hit rates: a row could not be filled: {type(e).__name__}: {str(e)[:200]}\n")


def _hits_fill(gen):
    f = _HITS_FILL
    retries = 0
    while f["gen"] == gen:
        f["wake"].clear()
        srv, snap = f["srv"], f["snap"]
        idx = snap.get("index") if snap else None
        if idx is None:
            break
        try:
            with _HITS_DOC["lock"]:
                if f["gen"] != gen:
                    break
                items, key, cols = _hits_key({"index": idx})
                # the first slice after a start is HITS_BUDGET_S, so the first read (which waits that long) gets its rows
                budget = HITS_BUDGET_S if _HITS_DOC["body"] is None else HITS_SLICE_S
                _, complete, missing = _hits_pass(srv, items, key, cols, budget, idx)
        except Exception as e:                         # noqa: BLE001 - a failed slice keeps the copy as it stood; tried again
            complete, missing = False, 0
            _hits_log(("slice", id(idx)), e)
            time.sleep(HITS_RETRY_S)
        f["first"].set()
        if not complete:
            time.sleep(0.05)                           # hand the GIL back between slices
            continue
        if missing and retries < HITS_RETRIES:
            retries += 1
            if f["wake"].wait(HITS_RETRY_S):
                retries = 0
            continue
        retries = 0
        with f["lock"]:
            f["done_key"], f["done_at"] = key, time.time()
        if not f["wake"].wait(HITS_IDLE_S):
            with f["lock"]:
                if not f["wake"].is_set() and f["gen"] == gen:
                    f["thread"] = None
                    return
    with f["lock"]:
        if f["gen"] == gen:
            f["thread"] = None


def _hits_kick(srv, snap):
    """Hand the filler this board (no read here). Wakes it only for a board whose rows it has not filled, or filled HITS_TTL ago.
    Review of N3: each 5-s CS2 board build is a new index object, so the old identity check woke the filler on every build; a
    build with the same rows (board key) as the copy just finished is marked filled at once instead. A member's read of a board
    already handed over returns at the first check (no per-request work)."""
    f = _HITS_FILL
    idx = snap.get("index")
    with f["lock"]:
        f["srv"], f["snap"] = srv, snap
        t = f["thread"]
        if f["kicked"] is idx and (_HITS_DOC.get("built_for") is idx or (t is not None and t.is_alive())):
            return
        f["kicked"] = idx
        key = _hits_key(snap)[1]
        published = _HITS_DOC.get("published")
        if published and key == f["done_key"] and key == published[0] and time.time() - f["done_at"] < HITS_TTL:
            _HITS_DOC["built_for"] = idx                # the same rows as the copy just finished: nothing to read
            return
        f["wake"].set()
        t = f["thread"]
        if t is None or not t.is_alive():
            t = f["thread"] = threading.Thread(target=_hits_fill, args=(f["gen"],), name="ws-hits-fill", daemon=True)
            t.start()


def _hits_reset():
    f = _HITS_FILL
    with f["lock"]:
        f["gen"] += 1
        f.update(thread=None, srv=None, snap=None, kicked=None, done_key=None, done_at=0.0, logged=None)
        f["wake"].set()
        f["wake"] = threading.Event()
        f["first"] = threading.Event()


def _hits_open(snap):
    """Share an incomplete copy of just the still-matching rows while the next board fills."""
    d = _HITS_DOC
    published, index = d.get("published"), snap.get("index")
    if not published or not index:
        return _HITS_EMPTY
    c = d.get("open")
    if c and c[0] is published and c[1] is index:
        return c[2]
    _, _, rows, sigs = published
    cols = workspace_h2h.board_enabled()
    kept = {}
    for (book, rid), x in index.items():
        k = f"{book}|{rid}"
        if k in rows and sigs.get(k) == _hits_sig(x, cols):
            kept[k] = rows[k]
    out = json.dumps({"rows": kept, "complete": False}, separators=(",", ":")).encode() if kept else _HITS_EMPTY
    d["open"] = (published, index, out)
    return out


def _hits_answer(srv, snap):
    """(shared key, body) of a member's /hits read: the filler's copy as it stands. No history is read on the request thread.
    Review of N3: a copy filled from an earlier board (the filler has not finished the board just built) says complete:false,
    so new or moved rows are read again in HITS_RETRY, not BOARD_KEEP (45 s)."""
    _hits_kick(srv, snap)
    if _HITS_DOC["body"] is None:                      # only the first reads after a start wait: about the old in-request budget
        _HITS_FILL["first"].wait(max(0.0, HITS_BUDGET_S) + 0.5)
    board = _HITS_DOC.get("built_for")                 # read before the copy: a copy published in between is taken as not this board's
    body = _HITS_DOC["body"]
    if body is None:
        return ("ws_hits_open",), _HITS_EMPTY
    if board is not snap.get("index") or board is not _HITS_DOC.get("built_for"):
        return ("ws_hits_open",), _hits_open(snap)
    return ("ws_hits",), body


def _hits_request(srv, snap):
    return _hits_answer(srv, snap)[1]


def get_hits(h, srv, q, member, scratch, name):
    snap = snapshot(srv)
    if snap is None:
        return h.send(503, {"error": "board_unavailable"})
    key, body = _hits_answer(srv, snap)
    return h.send_shared(key, 200, body, keep=60)


def get_stated(h, srv, q, member, scratch, name):
    """CS2 stated against observed, by letter and by market, from the same stored export as Results."""
    st_, body = stated_body(srv)
    return h.send_shared(("ws_stated",), st_, body, keep=300)


def stated_body(srv):
    """(status, body) of the shared CS2 stated-against-observed build: one build every 300 s for every reader of the stated route."""
    def compute():
        import results_stated
        return 200, json.dumps(results_stated.stated_observed(getattr(srv, "_p1_export_printed", srv._p1_export)()), default=str, separators=(",", ":")).encode()
    return srv.shared(("ws_stated",), compute, ttl=300)


def get_rules(h, srv, q, member, scratch, name):
    return h.send(200, rules.rules_payload())


def get_diagnostics(h, srv, q, member, scratch, name):
    if _demo(h) or not (_token_in_use(h, q) or h._sports_owner()):
        return h.send(404, {"error": "not found"})
    return h.send(200, store().diagnostics())


def _lol_review_names(path, doc):
    """Owner audit 2026-11-06 (T8): LoL comparison rows carry the data center's ids (lol:player:N, lol:series:N). Put the player's
    name and the series' teams in their place, read from the same lol.db (one bounded read per page of at most 200 rows); an id
    with no saved name stays as it is."""
    import sqlite3
    rows = doc.get('rows') or []
    pids = sorted({r['player'] for r in rows if str(r.get('player') or '').startswith('lol:player:')})
    sids = sorted({r['event'] for r in rows if str(r.get('event') or '').startswith('lol:series:')})
    if not (pids or sids) or not Path(path).exists():
        return doc
    names, series = {}, {}
    try:
        with sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=2) as db:
            db.execute('PRAGMA query_only=ON')
            if pids:
                names = dict(db.execute('SELECT eid, label FROM entities WHERE eid IN (%s) AND label IS NOT NULL AND label != ""'
                                        % ','.join('?' * len(pids)), pids).fetchall())
            if sids:
                series = {sid: (a, b) for sid, a, b in db.execute('SELECT sid, team1_name, team2_name FROM c_series WHERE sid IN (%s)'
                                                                   % ','.join('?' * len(sids)), sids).fetchall()}
    except sqlite3.Error:
        return doc
    for r in rows:
        if names.get(r.get('player')):
            r['player'] = names[r['player']]
        a, b = series.get(r.get('event')) or (None, None)
        if a and b:
            r['event'] = f'{a} vs {b}'
    return doc


def get_grade_review(h, srv, q, member, scratch, name):
    if _demo(h) or not (_token_in_use(h, q) or h._sports_owner()):
        return h.send(404, {'error': 'not found'})
    sport = q.get('sport', 'cs2')
    if sport not in SPORTS:
        return h.send(400, {'error': 'unknown sport'})
    try:
        before = int(q['before']) if q.get('before') else None
        if sport in ('cs2', 'lol'):
            from gradecore.reporting import comparisons
            path = Path(srv.LOL_CENTER) / 'lol.db' if sport == 'lol' else Path(srv.picklog.DB)
            doc = comparisons(path, sport, before=before)
            if sport == 'lol':
                _lol_review_names(path, doc)
        else:
            import urllib.request
            from urllib.parse import urlencode
            base = os.getenv('SPORTS_API_BASE', '').rstrip('/')
            # owner audit 2026-11-06 (T8): the sports service admits /api/sports/admin/* only with an st1 token of role admin
            # (sports/service.py; X-Admin-Token opens /admin/ops alone), so every NBA / NFL request here was refused. The
            # esports server is the token issuer, through server.py's one sports hook (workspace_sports.admin_token): short-lived,
            # minted only on this owner-only route.
            import workspace_sports
            token = workspace_sports.admin_token(srv)
            if not base.startswith('https://') or not token:
                return h.send(503, {'error': 'Sports report connection unavailable'})
            query = {'league': sport}
            if before is not None: query['before'] = before
            request = urllib.request.Request(base + '/api/sports/admin/model/gradecore-comparison?' + urlencode(query),
                                             headers={'Authorization': 'Bearer ' + token})
            # Never forward credentials through redirects.
            class NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, *args, **kwargs): return None
            with urllib.request.build_opener(NoRedirect()).open(request, timeout=5) as response:
                raw = response.read(512001)
                if len(raw) > 512000: raise ValueError('response exceeds budget')
                doc = json.loads(raw)
        return h.send(200, doc)
    except ValueError:
        return h.send(400, {'error': 'invalid report request'})
    except Exception:
        return h.send(503, {'error': 'Comparison report unavailable'})


# ---------------------------------------------------------------------------------------------------------------- Slip Studio (sq-1)
# slip_quality.py chooses the legs; these routes feed it the shared snapshots. One pool per sport, rebuilt only when that sport's
# snapshot bytes or the band table change (a per-sport lock: a crowd waits for one build). One batch per option set, shared for
# GEN_TTL s over srv.shared's single flight, so 700 members pressing Generate run a handful of searches, each bounded by
# slip_quality.NODE_LIMIT. The band table is rebuilt at most every CAL_TTL s from the stored P1 export and the LoL settlements.

GEN_PER_MIN, ADVICE_PER_MIN, BUILD_GAMES_PER_MIN = 20, 60, 60      # the One game list never uses up a member's builds
GEN_TTL, CAL_TTL = 20, 900
EXCLUDE_MAX = 60
SLIP_SCOPE = {"map1": "1", "maps12": "12", "maps13": "123"}
_SLIP_POOL = {}
_SLIP_RESERVE = {}      # sport: (the pool's own leg list, the NBA / NFL legs left out only by a rule that may give way): slip_quality.pool's reserve
_SLIP_LOCKS = {s: threading.Lock() for s in SLIP_SPORTS + NEW_SPORTS}
LOL_SETTLED_SQL = (
    "SELECT f.stat, f.p_over, f.p_under, f.model_side, f.sid, f.series_start, s.over_hit, f.platform, f.sides FROM lol_forecasts f "
    "JOIN (SELECT platform, market_key, line, MAX(id) AS id FROM lol_forecasts WHERE forecast_at < series_start "
    "GROUP BY platform, market_key, line) z ON z.id = f.id "
    "JOIN (SELECT unit_key, MAX(version) AS v FROM lol_settlements GROUP BY unit_key) lv ON "
    "lv.unit_key = f.platform || '|' || f.market_key || '|' || f.line "
    "JOIN lol_settlements s ON s.unit_key = lv.unit_key AND s.version = lv.v "
    "WHERE s.status = 'graded' AND f.side_offered = 1")


def lol_record_playable():
    """rp-1 (LoL round 2, 2026-11-21): the slip band table counts only lines a member could play as graded - the shown side
    offered AND the line not one-sided (os-1, the member record's own rule in lol/center/learning.dashboard). Rollback
    LOL_RECORD_PLAYABLE=0 (read on every rebuild)."""
    return os.environ.get("LOL_RECORD_PLAYABLE", "1") != "0"


def _lol_one_sided_row(r):
    """os-1 without importing lol: an Underdog line whose saved sides list exactly one option (lol/center/forecast.one_sided)."""
    if r.get("platform") != "underdog":
        return False
    try:
        sides = json.loads(r.get("sides") or "{}") if isinstance(r.get("sides"), str) else (r.get("sides") or {})
    except ValueError:
        sides = {}
    sides = sides if isinstance(sides, dict) else {}
    return len([k for k in ("higher", "lower") if sides.get(k)]) == 1


def _lol_settled(srv):
    """LoL settled pre-match forecasts on offered sides (lol/center/learning.dashboard's join), read-only. rp-1: one-sided
    (os-1) lines are left out, as in the member record - they were graded before Nov 6 but could never be a graded pick."""
    import workspace_lol
    con = workspace_lol._open(srv, "lol.db")
    try:
        rows = [dict(r) for r in con.execute(LOL_SETTLED_SQL).fetchall()]
    finally:
        con.close()
    if lol_record_playable():
        rows = [r for r in rows if not _lol_one_sided_row(r)]
    return rows


BANDS_RETRY_S = 60
_LAST_BANDS = {}                        # {sport: the last good sport_bands read}: at most one small list per research sport


def bands_keep_on():
    """Rollback AUTOBUILD_BANDS_KEEP=0 (read per table build): a failed Results read ranks that league at the research weight for
    CAL_TTL, as before."""
    return os.environ.get("AUTOBUILD_BANDS_KEEP", "1") != "0"


SLIP_TABLE_KEY = ("ws_slip_cal",)
_TABLE_READS = {"failed": (), "at": 0.0, "times": {}}   # the last table build: league reads that raised (ab-warm-1210 retry rhythm)
                                                        # and each read's seconds (the warm's boot log line); never ranked on


def _slip_table_compute(srv):
    """(200, the sq-1 band table[, a shorter keep]) - the one build behind _slip_table, also run ahead of expiry by the Auto-build warm."""
    times, t = {}, time.perf_counter()
    units = sq.units_from_p1(srv._p1_export() or {})
    times["p1"], t = round(time.perf_counter() - t, 3), time.perf_counter()
    try:
        units += sq.units_from_lol(_lol_settled(srv))
    except Exception:                       # no LoL record on this host: LoL legs rank at their published chance
        pass
    times["lol"] = round(time.perf_counter() - t, 3)
    table = sq.calibration_table(units)
    table.setdefault("cs2_periods", {})   # unknown historical scope is never evidence for any live map count
    bands, missed, failed = {}, False, []
    for lg in sq.RESEARCH_SPORTS:          # sb-1: NBA / NFL (and soccer / tennis) legs rank by their sport's settled chance band
        t = time.perf_counter()
        try:
            mod = _adapter(lg)
            record = mod.record(srv, lg) if lg in sq.EXPANSION_SPORTS else mod.results(srv, lg)
            got = sq.sport_bands_from_results(record)
            if got and bands_keep_on():
                _LAST_BANDS[lg] = got
            elif not got and lg in sq.EXPANSION_SPORTS and (record or {}).get("_confirmed_empty_bands") == lg:
                _LAST_BANDS.pop(lg, None)
        except Exception:                   # the sports Results file is down: that league ranks at the research weight
            mod = None
            # audit 2026-11-28 (transient-failure rule): a failed read keeps the league's last good bands, and the table is
            # read again after BANDS_RETRY_S instead of caching the fallback for CAL_TTL (15 min of pre-sb-1 ordering)
            got = (_LAST_BANDS.get(lg) or []) if bands_keep_on() else []
            missed = missed or bool(got)        # retry soon only after a blip of a league that had bands; a league that
                                                # never answered (no record yet) keeps the CAL_TTL rhythm
            if not got:
                failed.append(lg)
        times[lg] = round(time.perf_counter() - t, 3)
        if got:
            bands[lg] = got
            if lg in ("nba", "nfl") and lg not in failed and mod is not None and os.environ.get("AUTOBUILD_MATCHED_1215", "1") != "0":
                # This optional lookup reuses the Results cache, never _LAST_BANDS.
                try:
                    import auto_build_evidence
                    history = mod.auto_build_history(srv, lg)
                    matched = auto_build_evidence.index(history, lg, sq.SPORT_BANDS, horizon=CAL_TTL + GEN_TTL)
                    if matched:
                        table.setdefault("matched", {})[lg] = matched
                except Exception:              # isolated missing/bad history must not drop any legs
                    pass
    table["sport_bands"] = bands
    _TABLE_READS.update(failed=tuple(failed), at=time.time(), times=times)
    return (200, table, BANDS_RETRY_S) if missed and bands_keep_on() else (200, table)


def _slip_table(srv):
    """The sq-1 band table, or None when nothing settled can be read (legs then rank at their published chance)."""
    try:
        return srv.shared(SLIP_TABLE_KEY, lambda: _slip_table_compute(srv), ttl=CAL_TTL)[1]
    except Exception:
        return None


def _sport_snap(srv, sport):
    if sport == "cs2":
        return snapshot(srv)
    return _adapter("lol").snapshot(srv) if sport == "lol" else _adapter(sport).snapshot(srv, sport)


UNTRACKABLE_SPORTS = ("nba", "nfl", "lol")


def untrackable_out():
    """Audit 2026-11-28: an NBA / NFL line read (a quote with no saved forecast of its own, graded from another line's forecast)
    or a line Sports cannot settle (index g false) was a pool leg, yet check_leg refuses it every time (no_forecast /
    not_gradable), so the page excluded it, re-asked and burned its rechecks while valid slips existed. Same for a LoL row with
    no saved forecast. Such a leg is now left out of the pool and counted (no_forecast / settle). Grades are untouched.
    Rollback AUTOBUILD_UNTRACKABLE_OUT=0 (read per pool build)."""
    return os.environ.get("AUTOBUILD_UNTRACKABLE_OUT", "1") != "0"


def _drop_untrackable(legs, why, index, by_book=None):
    why = dict(why)
    kept = []
    for l in legs:
        if l.get("board"):                          # gen-2: its result source was read when it joined (gen_sports.readable)
            kept.append(l)
            continue
        x = index.get((l["book"], l["row_id"])) or {}
        code = "no_forecast" if not x.get("fid") else "settle" if l["sport"] in ("nba", "nfl") and not x.get("g") else None
        if code:
            why[code] = why.get(code, 0) + 1
            if by_book is not None:
                b = by_book.setdefault(l["book"], {})
                b[code] = b.get(code, 0) + 1
        else:
            kept.append(l)
    return kept, why


class _MixedSources(dict):
    """Private cuts for one top build, before the first leg is selected."""


# ab-lag-0101 (AUTOBUILD_LAG, default on; "0" = every member waits for the new pool, as before). Live Jan 1: a new NFL board or a new
# grading of it (29 MB, about 7,800 PrizePicks + Underdog rows, every 1-2 minutes) cost the member who pressed Generate next the whole
# pool, 26-34 s, while the page gave up after 15 s; a build that did finish was then refused (503 lines_changed) because the board had
# moved on meanwhile. Now the last finished pool of a sport stays the one members read while ONE background thread makes the next
# (one sport at a time, so a crowd never starts more than one), and only inside these bounds: it is still the pool in memory, its
# snapshot is inside the sport's own age rule, its apps answer as they did, the new pool has been in the making for less than
# LAG_MAX_S, and every one of its legs stands unchanged on the newest board (a leg whose line or read moved is left out; none left =
# the member waits as before). A member first waits LAG_GRACE_S for the new pool, so a small board is read exactly as before. The
# answer is the one a member got a moment earlier from that same pool; the page rechecks every line before it shows a slip, as always.
# CS2, LoL and Dota keep the old path (small boards; the CS2 pool keeps no earlier board).
LAG_SPORTS = ("nba", "nfl", "soccer", "tennis") + NEW_SPORTS
LAG_GRACE_S = 1.0                       # a member's build waits at most this long, all its sports together, for pools being made
LAG_MAX_S = 90                          # the next pool in the making for longer than this: members wait for it, as before
LAG_AGE_S = 120                         # = POOL_MAX_AGE_S: a last pool whose snapshot was last seen current longer ago is never read
LAG_WANT_S = 900                        # a sport a member built from within this time is kept current by the warm thread
_LAG = {}                               # sport: {"snap": the snapshot its pool in memory was made from, "hit": that pool, "mark", "new_at"}
_LAG_FLIGHT, _LAG_DUE, _LAG_WANT = {}, deque(), {}
_LAG_HAND = {}                          # sport: the board the member who started the next pool has just read (no second board read for it)
_LAG_LOCK, _LAG_TL, _LAG_RUN = threading.Lock(), threading.local(), [None]
LAG_STATS = {"served": 0, "made": 0, "errors": 0, "waited": 0, "dropped": 0, "renewed": 0, "last": {}}      # /admin/timings


def lag_on():
    return os.environ.get("AUTOBUILD_LAG", "1").strip().lower() not in ("0", "false", "off", "no")


def _lag_grace():
    try:
        return max(0.0, float(os.environ.get("AUTOBUILD_LAG_GRACE_S", LAG_GRACE_S)))
    except ValueError:
        return LAG_GRACE_S


def _lag_note(sport, snap, hit):
    """A pool was made: it and the snapshot it came from are what members read until the next one is finished."""
    if sport in LAG_SPORTS and lag_on():
        _LAG[sport] = {"snap": {k: v for k, v in snap.items() if k not in ("_selection", "_pool_table", "_joined_receipt")}, "hit": hit,
                       "mark": grade_every.mark(sport), "new_at": None}
    else:
        _LAG.pop(sport, None)


def _lag_ok(sport, old, live, now):
    hit, snap = old["hit"], old["snap"]
    if hit is not _SLIP_POOL.get(sport) or hit[-1] != sq.source_holds_on():
        return False
    at = snap.get("at")
    if not isinstance(at, (int, float)) or now - at > LAG_AGE_S or _gen_aged(sport, snap, now):
        return False
    if old["new_at"] is not None and now - old["new_at"] > LAG_MAX_S:
        return False
    return _gen_feeds(snap) == _gen_feeds(live) and snap.get("ua") == live.get("ua", snap.get("ua"))


def _lag_sig(x):
    """What a leg was picked from, as far as its index row says: the offer's revision, its line and sides, and the read behind it."""
    if not isinstance(x, dict):
        return x
    rec = x.get("rec")
    if isinstance(rec, (bytes, str)):
        return (x.get("rev"), x.get("read_rev"), x.get("fid"), x.get("g")) if x.get("rev") else rec
    if isinstance(rec, dict):
        o, sc = rec.get("offer") or {}, rec.get("scout") or {}
        return (o.get("revision"), o.get("line"), tuple((o.get(k) or {}).get(f) for k in ("over", "under") for f in ("offered", "payout", "price")),
                sc.get("read_rev"), sc.get("side"), sc.get("grade"), sc.get("units"), sc.get("no_stake"), (rec.get("state") or {}).get("kind"),
                rec.get("slip_ok"), (rec.get("event") or {}).get("start"))
    return x


def _lag_same(legs, was, now_):
    """The legs of the last pool that stand unchanged on the newest board. A line only the apps' newest lists have is in neither index:
    workspace_listings.drop_legs reads it live (_held_legs)."""
    if was is now_ or not legs:
        return legs
    kept = []
    for l in legs:
        k = (l["book"], l["row_id"])
        a, b = was.get(k), now_.get(k)
        if a is b or (a is not None and b is not None and _lag_sig(a) == _lag_sig(b)):
            kept.append(l)
    return kept


def _lag_kick(srv, sport, snap=None):
    """One background build of this sport's pool from its newest board -> the event set when it is done. One sport at a time.
    snap: the board the asking member has just read (through its adapter, so with every freshness rule applied): the pool is made from
    it and the board is not read a second time (tests/test_generate_publication_1226.py). The warm thread passes none: the board is read."""
    with _LAG_LOCK:
        ev = _LAG_FLIGHT.get(sport)
        if ev is None:
            ev = _LAG_FLIGHT[sport] = threading.Event()
            _LAG_DUE.append(sport)
            if snap is not None:
                _LAG_HAND[sport] = {k: v for k, v in snap.items() if not k.startswith("_")}
            else:
                _LAG_HAND.pop(sport, None)
            if _LAG_RUN[0] is None:
                t = threading.Thread(target=_lag_run, args=(srv,), name="autobuild-pools", daemon=True)
                _LAG_RUN[0] = t
                try:
                    t.start()
                except (RuntimeError, OSError):            # no thread to be had: the member makes the pool, as before
                    _LAG_RUN[0] = None
                    _LAG_DUE.clear()
                    _LAG_HAND.clear()
                    del _LAG_FLIGHT[sport]
                    LAG_STATS["errors"] += 1
                    ev.set()
    return ev


def _lag_run(srv):
    while True:
        with _LAG_LOCK:
            if not _LAG_DUE:
                _LAG_RUN[0] = None
                return
            sport = _LAG_DUE.popleft()
            snap = _LAG_HAND.pop(sport, None)
        t = time.perf_counter()
        try:
            if snap is not None and _one_on() and _replaced(sport, snap, rows=True):
                snap = None                               # one-0102: handed over before the sports ahead of it were made; a newer board is there
                LAG_STATS["renewed"] += 1
            if snap is None:
                snap = _sport_snap(srv, sport)
            if snap is not None:
                table = _slip_table(srv)
                hit = _SLIP_POOL.get(sport)
                if not (_pool_matches(hit, snap, sport) and hit[1] is table):
                    _slip_pool_of(dict(snap), sport, table, None, srv)
                    LAG_STATS["made"] += 1
                    LAG_STATS["last"][sport] = round(time.perf_counter() - t, 3)
        except Exception as e:                            # noqa: BLE001 - members wait for their own build, as before
            LAG_STATS["errors"] += 1
            print("[ab-lag]", sport, "pool not made:", type(e).__name__, str(e)[:120], flush=True)
        finally:
            with _LAG_LOCK:
                ev = _LAG_FLIGHT.pop(sport, None)
            if ev is not None:
                ev.set()


def _lag_pool(srv, sport, snap, table, books):
    """(legs, why) read from the last finished pool without waiting for the one in the making (snap then names that pool's own
    snapshot), or None: the usual path, which finds the pool current or makes it."""
    if sport not in LAG_SPORTS or not lag_on():
        return None
    if not getattr(_LAG_TL, "scan", False):               # a ready-slip scan is no member who builds: it keeps no pool in the making
        _LAG_WANT[sport] = time.time()
    old, hit = _LAG.get(sport), _SLIP_POOL.get(sport)
    if not old or old["hit"] is not hit:
        return None                                       # nothing finished to read: this member makes the pool, as before
    current = _pool_matches(hit, snap, sport) and hit[1] is table
    if not current:
        if hit[1] is not table and table is not _slip_table(srv):
            return None                                   # a table that is not the shared one now: its pool is made for it, as before
        ev = _lag_kick(srv, sport, snap)
        until = getattr(_LAG_TL, "until", None)
        left = _lag_grace() if until is None else min(_lag_grace(), until - time.monotonic())
        if left > 0 and not ev.is_set():
            LAG_STATS["waited"] += 1
            ev.wait(left)
        old, hit = _LAG.get(sport), _SLIP_POOL.get(sport)
        if not old or old["hit"] is not hit:
            return None
        current = _pool_matches(hit, snap, sport) and hit[1] is table
    if current:
        at = snap.get("at")
        if isinstance(at, (int, float)) and at > (old["snap"].get("at") or 0):
            old["snap"]["at"] = at                        # the board of this pool was seen current again just now
        if not _SLIP_LOCKS[sport].locked():
            return None                                   # the usual path answers at once
        books.update(hit[4])                              # a newer pool is in the making: this one is read beside it
        return _pool_result(sport, snap, hit)
    now = time.time()
    if old["new_at"] is None:
        old["new_at"] = now
    if not _lag_ok(sport, old, snap, now):
        return None
    # the newest board goes into the batch's stamp: a batch read from the last pool is retired by every newer board, and one made
    # before this board came in (its legs never compared with it) is never handed on as if it had been
    was, live, mark, new = old["snap"], snap.get("index") or {}, old["mark"], _gen_revision(snap)
    newest = _gen_slot(sport)
    if newest and newest.get("body") is not None and _pool_matches(hit, newest, sport):
        live, mark, new = was.get("index") or {}, grade_every.mark(sport), None      # this pool is the newest board's own (only the table is newer, or this member's copy older)
    legs = _held_legs(sport, hit[2])
    same = _lag_same(legs, was.get("index") or {}, live)
    if legs and not same:
        return None                                       # every pick moved: nothing to read from the last pool
    keep = {k: snap[k] for k in ("_selection",) if k in snap}
    snap.clear()
    snap.update(was, _ab_lag=hit, _ab_mark=mark, _ab_live=live, _ab_new=new, **keep)
    books.update(hit[4])
    why = _pool_result(sport, snap, hit)[1]
    LAG_STATS["served"] += 1
    if len(same) != len(legs):
        LAG_STATS["dropped"] += len(legs) - len(same)
        why = dict(why, stale=why.get("stale", 0) + len(legs) - len(same))
    return same, why


def _lag_slot(sport):
    """The publication a cached batch of this sport is checked against: the newest board, or - while its pool is still in the making -
    the board of the last finished pool (the very one _lag_pool reads)."""
    live = _gen_slot(sport)
    if sport not in LAG_SPORTS or not lag_on():
        return live
    old, hit = _LAG.get(sport), _SLIP_POOL.get(sport)
    if not old or old["hit"] is not hit or not live or live.get("body") is None:
        return live
    try:
        if _pool_matches(hit, live, sport) or not _lag_ok(sport, old, live, time.time()):
            return live
    except (KeyError, TypeError, IndexError):
        return live
    return dict(old["snap"], _ab_lag=hit, _ab_mark=old["mark"], _ab_new=_gen_revision(live))


def keep_lag_pools(srv):
    """The warm thread's look: a sport members built from lately whose board or grades moved on gets its next pool started now, before
    a member asks. Reads no board and waits for nothing. -> the sports started."""
    if not lag_on():
        return []
    now, table, out = time.time(), None, []
    for sport in LAG_SPORTS:
        if now - _LAG_WANT.get(sport, 0) > LAG_WANT_S:
            old = _LAG.get(sport)
            if old and (_gen_slot(sport) or {}).get("body") is not old["snap"].get("body"):
                _LAG.pop(sport, None)                     # nobody builds from it any more: its earlier board is not kept
            continue
        try:
            snap, hit = _gen_slot(sport), _SLIP_POOL.get(sport)
            if not snap or snap.get("body") is None or not hit or _gen_aged(sport, snap, now):
                continue
            table = table or _slip_table(srv)
            if not (_pool_matches(hit, snap, sport) and hit[1] is table):
                _lag_kick(srv, sport)
                out.append(sport)
        except Exception:                                 # noqa: BLE001 - left to a member's build
            LAG_STATS["errors"] += 1
    return out


def _slip_pool(srv, sport, table, snap_at=None, stages=None, sources=None, *, view_cuts=None):
    """(every pool leg of one sport, research legs included and flagged; exclusion counts), or None with no snapshot.
    snap_at: a dict that receives {sport: the snapshot's build time (ISO)} - the identity a generated batch carries (R1 2026-11-30).
    stages: a dict that receives {sport: {"books": {book: {source, invalid, why, untrack}}, "aged": {book: {reason: n}}}}, the
    per-platform counts Auto-build's eligibility explanation is built from (2026-11-30; counts only, the legs are the same without it)."""
    snap = _sport_snap(srv, sport) if view_cuts is None else view_cuts[sport]
    if snap is None:
        return None
    # Adapters swap index dictionaries while keeping the outer cache. Use
    # the exact index that supplied the pool up to receipt creation, even
    # when the provider reuses an offer ID and the whole board refreshes.
    snap = dict(snap)
    if sources is not None:
        snap["_selection"] = None
        sources[sport] = snap
    books, aged = {}, {}
    staged = isinstance(sources, _MixedSources) and view_cuts is None and sport in AGED_SPORTS
    got = _lag_pool(srv, sport, snap, table, books) if view_cuts is None else None
    if got is None:
        got = _slip_pool_of(snap, sport, table, books, srv, staged=staged, **({} if view_cuts is None else {"pinned": True}))
    if snap_at is not None and isinstance(snap.get("at"), (int, float)):
        snap_at[sport] = _iso(snap["at"])
    if sport in AGED_SPORTS and aged_out_on():
        got = _aged_out(snap, sport, *got, by_book=aged)
    elif sport in AGED_MORE and pool_age_more_on():
        got = _aged_out(snap, sport, *got, max_age=AGED_MORE[sport], code="stale", by_book=aged)
    elif sport in NEW_SPORTS:
        got = _aged_out(snap, sport, *got, max_age=gen_sports.MAX_AGE_S, by_book=aged)
    if sport == "lol" and pool_age_lol_on():
        got = _stale_quotes(snap, *got, by_book=aged)
    if stages is not None:
        stages[sport] = {"books": books, "aged": aged}
    return got


AGED_SPORTS = ("nba", "nfl")
POOL_MAX_AGE_S = 120                    # workspace_sports.check_leg: a snapshot older than this is "board_failed" for every leg
# W11 2026-11-30: each other sport's own check_leg age rule, applied the same way and counted 'stale': soccer / tennis 120 s
# (workspace_expansion.check_leg), CS2 SNAP_MAX_AGE_S (check_leg here). A healthy snapshot is rebuilt every few seconds, so these
# remove nothing while sources answer (tests/test_autobuild_stages.py: the pool is identical); during an outage they stop the pool
# offering lines that every recheck refuses. Rollback AUTOBUILD_POOL_AGE_MORE=0 (read per request).
AGED_MORE = {"soccer": 120, "tennis": 120, "cs2": SNAP_MAX_AGE_S, "dota": 120}  # workspace_dota.SNAP_MAX_AGE_S


def aged_out_on():
    """Audit 2026-11-28: while the sports API is down, workspace_sports.snapshot keeps serving the last good NBA / NFL build, whose
    feed state was written 'ok' when it was built, so the pool kept offering pre-outage lines that check_leg then refuses
    (board_failed: snapshot older than 120 s). The pool now applies check_leg's own age rule at request time: such legs are left
    out and counted as 'feed' (hide the line, never a guess). Rollback AUTOBUILD_POOL_AGE=0 (read per request)."""
    return os.environ.get("AUTOBUILD_POOL_AGE", "1") != "0"


def pool_age_more_on():
    return os.environ.get("AUTOBUILD_POOL_AGE_MORE", "1") != "0"


def pool_age_lol_on():
    """W11 2026-11-30, DEFAULT ON since 2026-12-20: LoL's check_leg refuses a quote not re-read within QUOTE_MAX_AGE_S (15 min,
    'stale', retry), so Auto-build no longer offers such a leg (Track would refuse it). The LoL worker re-reads every open market
    each poll (about every 2 minutes), so a healthy board keeps its legs. Rollback AUTOBUILD_POOL_AGE_LOL=0 (read per request)."""
    return os.environ.get("AUTOBUILD_POOL_AGE_LOL", "1").strip().lower() not in ("0", "false", "off", "no")


def _aged_out(snap, sport, legs, why, max_age=POOL_MAX_AGE_S, code="feed", by_book=None):
    if not legs or time.time() - (snap.get("at") or 0) <= max_age:
        return legs, why
    why = dict(why)
    why[code] = why.get(code, 0) + len(legs)
    if by_book is not None:
        for l in legs:
            b = by_book.setdefault(l["book"], {})
            b[code] = b.get(code, 0) + 1
    return [], why


def _stale_quotes(snap, legs, why, by_book=None):
    """LoL legs whose quote was not re-read within workspace_lol.QUOTE_MAX_AGE_S (its check_leg rule), counted 'stale'."""
    import workspace_lol
    now, index, kept, n = datetime.now(timezone.utc), snap.get("index") or {}, [], 0
    for l in legs:
        t = sq._ts((index.get((l["book"], l["row_id"])) or {}).get("checked"))
        if t is None or not -60 <= (now - t).total_seconds() <= workspace_lol.QUOTE_MAX_AGE_S:
            n += 1
            if by_book is not None:
                b = by_book.setdefault(l["book"], {})
                b["stale"] = b.get("stale", 0) + 1
        else:
            kept.append(l)
    if not n:
        return legs, why
    why = dict(why)
    why["stale"] = why.get("stale", 0) + n
    return kept, why


def cs2_canon_on():
    """W12 2026-11-30: a CS2 match that some rows name by its canonical id and others only by a derived slug counted as two matches
    (and two props) in the pool, so one slip could hold two legs of one match and No repeat props could repeat a prop. The pool now
    names such a row by the canonical id its slug maps to (from the other rows of the same snapshot). Rollback AUTOBUILD_CS2_CANON=0."""
    return os.environ.get("AUTOBUILD_CS2_CANON", "1") != "0"


def _cs2_canon(index):
    """{derived slug: canonical id} from the rows that carry both; a slug that names two different ids is left alone."""
    out, bad = {}, set()
    for x in list(index.values()):
        eid, kind = event_id(x)
        slug = _slug_of(x)
        if kind != "canonical" or not slug or str(slug) == eid:
            continue
        if out.get(str(slug), eid) != eid:
            bad.add(str(slug))
        out[str(slug)] = eid
    for k in bad:
        out.pop(k, None)
    out.update(_slugless_canon(index, out))
    return out


_PLACEHOLDER_TEAM = re.compile(r"\s*(tb[da]|to be (decided|announced)|unknown|winner|loser)\b", re.I)


def _slugless_canon(index, canon):
    """Auto-build audit 2026-12-17: a row with no match slug gets the id row-<hash>, which no slug can map, so on 2026-12-16 ABT v Famalicao
    stood in the pool as two matches and one-per-match slips held both teams. -> {row- id: the id the match's other rows carry}, by
    server.same_match's rule for a row without a slug (the listed start within its join window) plus both teams being the same
    (matchid.same_team: HLTV identity or exact name variants, never fuzzy). Such a row often has no slug because one team's name is not
    known ("ABT vs FC Famalicão Esports"), so one team the same and the same listed start also joins: a team plays one match at a time.
    Two possible matches: left alone. Auto-build's match grouping only: no grade, line or settlement reads it."""
    import comparison
    import matchid
    seen = {}
    for x in list(index.values()):
        eid = event_id(x)[0]
        at, (a, b) = sq._ts(x.get("start")), _teams(x)
        if at is not None and a and b:
            seen.setdefault(canon.get(eid, eid), [set(), a, b])[0].add(at)          # every start the apps list for it
    if not any(k.startswith("row-") for k in seen) or not matchid.ready():      # a member's build never waits for HLTV's first read
        return {}
    out, named = {}, {k: v for k, v in seen.items() if not k.startswith("row-")}
    for eid in sorted(k for k in seen if k.startswith("row-")):
        ats, a, b = seen[eid]
        same = matchid.same_team
        hit = {k for k, (ts, c, d) in named.items() if any(abs((t - at).total_seconds()) <= comparison.JOIN_START_MIN * 60 for t in ts for at in ats)
               and ((same(a, c) and same(b, d)) or (same(a, d) and same(b, c)))}
        hit = hit or {k for k, (ts, c, d) in named.items() if ts & ats and any(same(x, y) and not _PLACEHOLDER_TEAM.match(x) for x in (a, b) for y in (c, d))}
        if len(hit) == 1:
            out[eid] = hit.pop()
        elif not hit:
            named[eid] = seen[eid]                  # a later row- spelling of the same match joins this one
    return out


def _gen_feeds(snap):
    """The same per-app state the pool uses to accept or reject each leg."""
    feeds = snap.get("feeds") or {}
    return tuple((feeds.get(book) or {}).get("state") for book in sq.PLATFORMS)


def _pool_matches(hit, snap, sport, grades=True):
    """The kept pool is the one of this board. grades (gen-2): and of the grades its members read now; the number of that board, never the
    board, so nothing old stays in memory. A build that already holds the pool's legs asks without them (_reserve_legs)."""
    if not hit or hit[0] is not snap["body"] or hit[-1] != sq.source_holds_on() or hit[-2] != _gen_feeds(snap):
        return False
    if snap.get("_ab_lag") is hit:                  # ab-lag-0101: the last finished pool, read with the grades it was made from
        grades = False
    if grades and sport not in NEW_SPORTS and len(hit) > 6 and hit[6] != (grade_every.mark(sport) if gen_sports.board_on() else "off"):
        return False
    if sport in NEW_SPORTS:                         # gen-1: made from the board as members read it, so also from these very grades
        return len(hit) > 5 and (snap.get("_ab_lag") is hit or hit[5] == grade_every.mark(sport))
    # Private version proofs may change while the displayed bytes are reused.
    if sport == "cs2":
        return len(hit) > 5 and hit[5] == (snap.get("gen"), id(snap.get("index")))
    return sport not in ("nba", "nfl") or (len(hit) > 5 and hit[5] is snap.get("index"))


def _leg_record(sport, x):
    """The board's own record of a checked leg, or None. A CS2 leg is the board's row itself: its record is made here."""
    if sport == "cs2" and isinstance(x, dict):
        return record_of(x)
    rec = x.get("rec") if isinstance(x, dict) else None
    try:
        return rec if isinstance(rec, dict) else json.loads(rec) if isinstance(rec, (str, bytes)) else None
    except ValueError:
        return None


def _board_mark(srv, sport, snap, laid=None, still_current=None):
    """gen-2: the number of the graded board a released sport's pool reads its letters from; None = its own live letters alone (the switch
    is off, or the board could not be graded: a blip never costs a member the sport's own picks)."""
    if not gen_sports.board_on():
        return None
    try:
        return gen_sports.board_mark(srv, sport, snap, laid, still_current)
    except Replaced:
        raise
    except Exception as e:                            # noqa: BLE001
        AUTOBUILD_WARM["errors"] += 1
        print("[gen-2]", sport, "board not graded for the pool:", type(e).__name__, str(e)[:120], flush=True)
        return grade_every.mark(sport)                # the grades members still read, if there are any


def _pool_result(sport, snap, hit):
    # _slip_pool marks a private shallow copy. Capture immutable inputs
    # while the pool lock is still held, never the live board or full pool.
    if "_selection" in snap:
        snap["_selection"] = hit[-3:]
        if sport in AGED_SPORTS or sport in NEW_SPORTS:
            # The current request already holds this calibration table. Do
            # not mix its primary choices with a later table's reserve.
            snap["_pool_table"] = hit[1]
    return _held_legs(sport, hit[2]), hit[3]


def _staged_receipt(sport, snap, listing):
    """Same physical sources, grade and clocks. No board or listing retained."""
    import workspace_listings as wl
    import workspace_sports as ws
    live = ws._SNAP.get(sport)
    if (not listing or not wl.enabled() or wl.LIVE.get(sport) is not listing or not live
            or _gen_revision(live) != _gen_revision(snap) or snap.get("at") != live.get("at")
            or snap.get("feeds") is not live.get("feeds") or not listing.get("gen")
            or listing["gen"] != live.get("gen")):
        return
    now = time.time()
    at, read, stop = live.get("at"), listing.get("at"), listing.get("stop")
    due = (live.get("price_due"), live.get("source_due"), live.get("exchange_due"),
           listing.get("hold"), listing.get("proof_until"))
    if (not all(sq._num(t) for t in (at, read, stop, listing.get("full_at"))) or not 0 < listing["full_at"] <= read
            or not 0 <= now - at < ws.BOARD_TTL
            or not 0 <= now - read < wl.READ_TTL or now >= stop
            or any(t is not None and (not sq._num(t) or now >= t) for t in due)):
        return
    return id(live), id(listing), at, read, stop, due, _gen_publication((sport,))


def _newest_board(make):
    """one-0102: a pool is made from the newest published board. Whoever waited (for the lists, for the pool lock, for the grader) while a
    newer one came in reads that one, as a member who asks now does (every age and expiry rule of the board applies), into the caller's
    own private snapshot, so the legs, the grades and the receipt name one board. pinned: this answer belongs to the very boards it was
    asked for (a saved view). staged: a build over several sports joins a newer pool by its own stricter rule below, or is refused."""
    @functools.wraps(make)
    def pool(snap, sport, table, books_out=None, srv=None, *, staged=False, pinned=False):
        for _ in range(ONE_TRIES - 1 if _one_on() and not pinned and not staged else 0):
            try:
                return make(snap, sport, table, books_out, srv, newest=True)
            except Replaced:
                LAG_STATS["renewed"] += 1
                live = _gen_slot(sport) if srv is None else _sport_snap(srv, sport)
                if not live or live.get("body") is None:
                    break
                live, keep = dict(live), {k: snap[k] for k in ("_selection",) if k in snap}
                snap.clear()
                snap.update(live, **keep)
        return make(snap, sport, table, books_out, srv, staged=staged)
    return pool


@_newest_board
def _slip_pool_of(snap, sport, table, books_out=None, srv=None, *, staged=False, newest=False):
    """The cached pool of one snapshot build. books_out receives the per-platform counts of that same build."""
    def receipt(source, listing, mark):
        grade = grade_every._OUT.get((sport, None))
        if (mark and grade and grade.get("id") == mark and not grade.get("failures") and listing
                and grade.get("src") is listing.get("body") and grade_every._made(grade, grade["src"], (sport, None))):
            return _staged_receipt(sport, source, listing)

    body, t_in = snap["body"], time.perf_counter()
    prior = id(_SLIP_POOL.get(sport)) if staged else None
    laid = gen_sports.laid_over(srv, sport, snap) if gen_sports.board_on() else None      # gen-2: NBA / NFL, the lists members read (shared copy)
    with _SLIP_LOCKS[sport]:
        hit = _SLIP_POOL.get(sport)
        matched = _pool_matches(hit, snap, sport) and hit[1] is table
        if staged and not matched and hit and id(hit) != prior and hit[1] is table:
            # A reader waiting on the inventory or the pool lock can wake
            # behind a fully graded newer pool. Never grade the old board
            # over that publication. This path only consumes a complete hit.
            import workspace_listings as wl
            active = _gen_slot(sport)
            kept = _SLIP_RESERVE.get(sport)
            if (kept and len(kept) == 3 and kept[0] is hit[2] and kept[2] is not None
                    and type(active.get("gen")) is int and type(snap.get("gen")) is int
                    and active["gen"] > snap["gen"] and _pool_matches(hit, active, sport)
                    and kept[2] == receipt(active, wl.LIVE.get(sport), hit[6])):
                snap.clear()
                # Keep the tiny receipt by identity. A later request can
                # publish a different ranking table for the same board.
                # Never borrow its reserves or retain the whole old pool.
                snap.update(active, _selection=None, _joined_receipt=kept[2])
                matched = True
        if matched:
            if books_out is not None:
                books_out.update(hit[4])
            return _pool_result(sport, snap, hit)
        lists = laid if gen_sports.board_on() else False
        if newest and _replaced(sport, snap, rows=True, laid=lists):
            raise Replaced()
        check = (lambda: not _replaced(sport, snap, laid=lists)) if newest else None
        recs, rows, books, laps = [], [], {}, [t_in, time.perf_counter()]
        index = snap.get("index") or {}
        canon = _cs2_canon(index) if sport == "cs2" and cs2_canon_on() else {}
        made = gen_sports.board_mark(srv, sport, snap, None, check) if sport in NEW_SPORTS else _board_mark(srv, sport, snap, laid, check)
        stamp = receipt(snap, laid, made) if staged else None
        laps.append(time.perf_counter())
        empty = lambda: {"source": 0, "invalid": 0, "why": {}, "untrack": {}}       # noqa: E731
        for (book, _rid), x in list(index.items()):
            if book not in sq.PLATFORMS:
                continue
            b = books.setdefault(book, empty())
            b["source"] += 1
            try:
                rec = (gen_sports.row_of(sport, x) if sport in NEW_SPORTS else record_of(x) if sport == "cs2" else x if sport == "dota"
                       else x["rec"] if isinstance(x["rec"], dict) else json.loads(x["rec"]))
                raw = rec
                # A legacy CS2 display grade may lack the exact line or model
                # required at recheck. Use the board-letter proof for native
                # candidates too, without touching the member's own record.
                if (sport == "cs2" and rec["state"]["kind"] == "ok" and rec["scout"].get("side")
                        and not gen_sports.readable(sport, x, raw, rec)):
                    rec = dict(rec, gen_why="no_forecast")
                if sport in ("nba", "nfl") and (why := sq.source_exclusion(rec, x, letters=True)):
                    rec = dict(rec, gen_why=why)
                if sport in ("nba", "nfl") and x.get("ab_profile"):
                    rec = dict(rec, _ab_profile=x["ab_profile"])
                if canon:
                    eid, kind = event_id(x)
                    if kind == "derived" and canon.get(eid):
                        rec = dict(rec, event=dict(rec["event"], id=canon[eid]))
                recs.append(rec)
                rows.append((x, raw))
            except (KeyError, TypeError, ValueError):
                b["invalid"] += 1                   # 2026-11-30: a row that cannot be read is counted, never dropped silently
                continue
        per, extra = {}, {}
        spare = []
        now = datetime.now(timezone.utc)
        laps.append(time.perf_counter())
        if sport not in NEW_SPORTS:                        # row_of read them from the board itself
            recs = grade_every.for_slips(sport, recs)      # std-1: the letters members read on the board
            if made is not None:                           # gen-2: and the board's own where the sport gives no live one
                recs = gen_sports.with_board(sport, recs, rows, snap, now)
                if laid:                                   # and the lines only the apps' newest lists have
                    more, extra = gen_sports.listed(sport, laid, now)
                    recs = recs + more
        if sq.priced(letters=True):
            # Do this after the shared and listing-only rows have been added.
            # The presentation layer also serves cards, saved views and manual
            # receipts. It must never inherit this more restrictive pool.
            for i, candidate in enumerate(recs):
                original = None
                if i < len(rows):
                    x, raw = rows[i]
                    original = x["rec"] if sport in NEW_SPORTS else raw
                recs[i] = offer_sizing.for_selection(candidate, original)
        elif sport in sq.EXPANSION_SPORTS:
            for i, (_, raw) in enumerate(rows):
                if _expansion_model_hold(sport, raw, letters=True):
                    recs[i] = dict(recs[i], gen_why="no_stake")
        del rows
        feed_states = _gen_feeds(snap)
        legs, why = sq.pool(recs, feeds={sport: snap.get("feeds") or {}}, research_ok=True, table=table, by_book=per, reserve=spare)
        if sport == "cs2":
            import entry_comparison
            entry_comparison.attach(legs, recs)
        bad = sum(b["invalid"] for b in books.values())
        if bad:
            why = dict(why, invalid=why.get("invalid", 0) + bad)
        for bk, c in per.items():
            books.setdefault(bk, empty())["why"] = c
        for bk, c in extra.items():
            b = books.setdefault(bk, empty())
            b["source"] += c["source"]
            b["why"] = dict(b["why"])
            for k, n in c["why"].items():
                b["why"][k], why[k] = b["why"].get(k, 0) + n, why.get(k, 0) + n
        if sport in UNTRACKABLE_SPORTS and untrackable_out():
            un = {}
            legs, why = _drop_untrackable(legs, why, index, un)
            for bk, c in un.items():
                books.setdefault(bk, empty())["untrack"] = c
            spare = _drop_untrackable(spare, {}, index)[0]
        if canon:
            for leg in legs:
                raw = index.get((leg["book"], leg["row_id"]))
                if raw:
                    source_event = event_id(raw)[0]
                    if source_event != leg["event"] and canon.get(source_event) == leg["event"]:
                        leg["source_event"] = source_event
        _SLIP_RESERVE[sport] = (legs, spare, stamp) if stamp else (legs, spare)
        # The CS2 pool reads private fields such as graded_line. Keep only
        # the publication identity, never a previous board or its rows.
        proof = (made if sport in NEW_SPORTS else (snap.get("gen"), id(snap.get("index"))) if sport == "cs2"
                 else snap.get("index") if sport in ("nba", "nfl") else None)
        _SLIP_POOL[sport] = (body, table, legs, why, books, proof,
                             *(() if sport in NEW_SPORTS else (made if gen_sports.board_on() else "off",)), feed_states, sq.source_holds_on())
        _lag_note(sport, snap, _SLIP_POOL[sport])
        _pool_time(sport, laps + [time.perf_counter()])
        if books_out is not None:
            books_out.update(books)
        return _pool_result(sport, snap, _SLIP_POOL[sport])


POOL_TIMES = {}                         # {sport: the steps of its last pool in seconds, how many were made, the slowest one}: /admin/timings


def _pool_time(sport, laps):
    steps = {k: round(b - a, 3) for k, a, b in zip(("wait", "grades", "rows", "pool"), laps, laps[1:])}
    was, total = POOL_TIMES.get(sport) or {}, round(laps[-1] - laps[0], 3)
    slow = was.get("slowest")
    POOL_TIMES[sport] = {**steps, "s": total, "at": round(time.time(), 1), "made": was.get("made", 0) + 1, "by": threading.current_thread().name[:24],
                         "slowest": slow if slow and slow["s"] >= total else {**steps, "s": total}}


_POOLS_DUE = threading.Event()


def pools_due():
    """A newer sport has a new board: the Auto-build warm thread makes its picks at once (keep_pools)."""
    _POOLS_DUE.set()


def keep_pools(srv, read=False):
    """gen-1: the picks of every newer sport that is switched on, made from the board already in memory, so that no member's Generate pays
    for grading a new board (live Dec 24: 15.9 s for CFB, 36.2 s for NHL right after a start). Nothing is asked of the sports service and
    nothing happens while the board, its grades and the table are the same; read: the pass after a start may read a board first.
    -> the sports whose picks were made."""
    if not gen_sports.on():
        return []
    import workspace_newsports as wn
    table, done = None, []
    for sport in NEW_SPORTS:
        if sport not in wn.enabled():
            continue
        try:
            snap = wn.snapshot(srv, sport) if read else wn._SNAP.get(sport)
            if snap is None or not snap.get("rows") or time.time() - snap["at"] > gen_sports.MAX_AGE_S:
                continue
            table = table or _slip_table(srv)
            hit = _SLIP_POOL.get(sport)
            if _pool_matches(hit, snap, sport) and hit[1] is table:
                continue
            _slip_pool_of(dict(snap), sport, table, None, srv)
            done.append(sport)
        except Exception:                             # noqa: BLE001 - that sport is left to its next board, or to a member's build
            AUTOBUILD_WARM["errors"] += 1
    return done


def _reserve_legs(sources):
    """The reserve legs (slip_quality.pool) of the snapshots a batch was built from, under the pool's own holds and age rule; [] when the pool has moved on."""
    out = []
    for sport in AGED_SPORTS:
        snap, hit, spare = sources.get(sport), _SLIP_POOL.get(sport), _SLIP_RESERVE.get(sport)
        if snap is None or not spare or not _pool_matches(hit, snap, sport, grades=False) or hit[2] is not spare[0]:
            continue
        if snap.get("_pool_table", hit[1]) is not hit[1]:
            continue
        if "_joined_receipt" in snap and (len(spare) != 3 or spare[2] is not snap["_joined_receipt"]):
            continue
        got = _held_legs(sport, spare[1])
        if "_ab_lag" in snap:
            got = _lag_same(got, snap.get("index") or {}, snap.get("_ab_live") or {})
        out += _aged_out(snap, sport, got, {})[0] if aged_out_on() else got
    return out


def _fill_legs(sources):
    """gen-1: the reserve of the newer sports behind a batch (slip_quality.pool), under the pool's own holds and age rule."""
    out = []
    for sport in NEW_SPORTS:
        snap, hit, spare = sources.get(sport), _SLIP_POOL.get(sport), _SLIP_RESERVE.get(sport)
        if (snap is not None and spare and _pool_matches(hit, snap, sport)
                and hit[2] is spare[0] and snap.get("_pool_table", hit[1]) is hit[1]):
            got = _held_legs(sport, spare[1])
            if "_ab_lag" in snap:
                got = _lag_same(got, snap.get("index") or {}, snap.get("_ab_live") or {})
            out += _aged_out(snap, sport, got, {}, max_age=gen_sports.MAX_AGE_S)[0]
    return out


def _held_legs(sport, legs):
    """sa-1221: a line the self-audit holds is never a slip leg (no hold on this sport = the same list). fresh-1223: nor is an NBA / NFL
    line its app has pulled, moved or repriced since the last full board."""
    import self_audit
    import workspace_listings
    rows = workspace_listings.drop_legs(sport, self_audit.drop_legs(sport, legs))
    # A cached pool can outlast one offer without any change to its source.
    # This applies to regular and reserve legs, positive EV and final delivery.
    now = datetime.now(timezone.utc).timestamp()
    if any("quote_until" in leg and sq.quote_end(leg) <= now for leg in rows):
        return [leg for leg in rows if sq.quote_end(leg) > now]
    return rows


# owner 2026-11-16: "awper hs are costing alot of slips add a filter to disable them when people have cs2 enabled in slip studio".
# out (default) = no CS2 headshot leg of an AWPer in a generated slip or a suggested swap; allow = the old pool. Grades are untouched.
AWP_HS_RULES = ("out", "allow")
STATS_MAX = 200            # the page's own cut (web/upgrade.js STATS_MAX): 60 dropped every market after the 60th without a word
_STAT_TOKEN_RE = re.compile(r"^[a-z0-9]{2,8}:[a-z0-9_+\-]{1,40}$|^dota:[A-Za-z0-9_+\- ]{1,40}$")   # Dota stats read as the feed lists them ('MAPS 1-2 Kills')
AWP_HS_DEFAULT = "out"


def _gen_opts(q, allowed):
    """The member's Generate settings -> (options, None), or (None, the reason in member words)."""
    platform = q.get("platform") or "prizepicks"
    if platform not in sq.PLATFORMS:
        return None, "Choose PrizePicks or Underdog."
    et = q.get("type") or sq.ENTRY_TYPES[platform][0]
    if et not in sq.ENTRY_TYPES[platform]:
        return None, "Choose a supported entry type."
    try:
        count, size = int(q.get("slips") or 8), int(q.get("picks") or 2)
    except ValueError:
        return None, "Choose 1-12 slips and 2-6 picks per slip."
    if not 1 <= count <= sq.MAX_SLIPS or not sq.MIN_PICKS <= size <= sq.MAX_PICKS:
        return None, "Choose 1-12 slips and 2-6 picks per slip."
    if platform == "underdog" and et == "flex" and size < 3:
        return None, "Underdog Flex needs at least 3 picks."
    if platform == "prizepicks" and et == "flex" and size < 3:
        return None, "PrizePicks Flex needs at least 3 picks."            # Flex 2-pick: help center only, not in the app
    asked = [s for s in (q.get("sports") or "cs2").split(",") if s]
    known = gen_sports_list()
    if not asked or len(asked) > len(known) or any(s not in known for s in asked):
        return None, "Choose at least one sport."
    sports = tuple(s for s in known if s in asked and allowed.get(s))
    if not sports:
        return None, "Choose at least one sport."
    mix, games, repeats = q.get("mix") or "any", q.get("games") or "spread", q.get("repeats") or "allow"
    side = q.get("side") or "any"
    if side not in ("any", "over", "under"):
        return None, "Choose Either side, Overs only or Unders only."
    lines = q.get("lines") or sq.LINE_RULE_DEFAULT        # owner 2026-11-05: goblins stay out unless the member allows them
    awp_hs = q.get("awp_hs") or AWP_HS_DEFAULT           # owner 2026-11-16: AWPer headshot legs stay out unless the member allows them
    if awp_hs not in AWP_HS_RULES:
        return None, "Choose supported generator settings."
    if mix not in ("any", "mixed", "single") or games not in ("spread", "stacks") or repeats not in ("allow", "none", "players") or lines not in sq.LINE_RULES:
        return None, "Choose supported generator settings."
    lines = gen_sports.lines_of(lines)                   # gen-1: standard lines only, whatever an older page still sends
    if mix == "mixed" and platform == "underdog":
        return None, "Underdog does not publish mixed-sport entries. Choose PrizePicks or one sport."
    if mix == "mixed" and len(sports) < 2:
        return None, "Mixed sports needs at least two sports."
    if games == "stacks" and not sq.same_match_allowed(platform):
        return None, "PrizePicks keeps its same-match limits in its app. Grader builds same-match legs on Underdog only."
    exclude = tuple(sorted({x for x in (q.get("exclude") or "").split(",") if x}))
    if len(exclude) > EXCLUDE_MAX or any(len(x) > 200 or not _LEG_ID_RE.match(x) for x in exclude):
        return None, "Too many lines to leave out. Generate again."
    # 2026-11-30 member market filter: "<sport>:<stat>" tokens (none = every market). A member filter, not a ranking change: the
    # chosen markets' legs rank and combine exactly as before; the rest are left out and counted ('market').
    stats = tuple(sorted({x for x in (q.get("stats") or "").split(",") if x}))
    if len(stats) > STATS_MAX or any(not _STAT_TOKEN_RE.match(x) or x.split(":", 1)[0] not in known for x in stats):
        return None, "Choose supported markets."
    if stats and not any(x.split(":", 1)[0] in sports for x in stats):
        return None, "Choose at least one market of a ticked sport."
    # owner 2026-11-12 ("sports should be able to go in slips now"): NBA / NFL letters are released (ct-1b, 2026-11-08), so a ticked
    # NBA or NFL box puts its A-C legs in the pool by default - no separate opt-in. The research param is still read for old pages.
    research = any(s in sq.RESEARCH_SPORTS + NEW_SPORTS for s in sports)
    return {"platform": platform, "entry_type": et, "count": count, "size": size, "sports": sports, "mix": mix, "same_match": games == "stacks",
            "no_repeat": repeats != "allow", **({"no_repeat_players": True} if repeats == "players" else {}), "lines": lines, "research": research, "exclude": exclude, "side": side, "awp_hs": awp_hs,
            "stats": stats}, None


def _ev_leg(l):
    return {"name": l["player"], "sport": l["sport"], "match": l["event"], "line": l["line"], "multiplier": l["multiplier"], "on_side": True, "p": l["p"],
            "tag": l["model_version"], "prop": l["stat"], "scope": SLIP_SCOPE.get(l["period"], l["period"]), "line_type": l["line_type"]}


def _wire_slip(s, srv, now):
    # R1 2026-11-30: each leg also carries its start / lock time, event, stat and period as the server built it, so a saved batch can say
    # which legs have started without a guess (display only: nothing here is a chance, side or stake)
    out = {"platform": s["platform"], "entry_type": s["entry_type"], "why": s["why"], "same_match": s["same_match"],
           **(build_modes.wire(s) if s.get("mode") else {}),
           "legs": [{"sport": l["sport"], "book": l["book"], "row_id": l["row_id"], "side": l["side"], "line": l["line"], "line_type": l["line_type"],
                     "revision": l.get("revision"), "read_rev": l.get("read_rev"), "player_key": l.get("pkey"),
                     **({"source_event": l["source_event"]} if l.get("source_event") else {}),
                     "player": l["player"], "p": l["p"], "rank": l["rank"], "rank_p": round(l["rank_p"], 4), "research": l["research"],
                     **({} if l.get("selection_evidence") or (l.get("band") or {}).get("n") else {"no_record": True}),
                     "start": l.get("start"), "event": l.get("event"), "stat": l.get("stat"), "period": l.get("period"),
                     **({"board": True} if l.get("board") else {})} for l in s["legs"]]}
    # A draft is useful for research even when no stake is approved. Never turn the
    # displayed letter, a table example or a previously saved entry into approval.
    if not units_all.enabled():
        out["decision"] = {"kind": "research", "units_final": 0, "eligible": False,
                           "reason": "entry_not_verified" if all(l.get("model_staked") is True for l in s["legs"]) else "no_model_allocation"}
    if s["all_hit"] is not None:
        out["all_hit"] = round(s["all_hit"], 4)
    if s["payout"]:
        out["payout"] = s["payout"]
        ev = rules.ev_status(s["platform"], s["entry_type"], [_ev_leg(l) for l in s["legs"]], lambda: _gate(srv), now.timestamp())
        if ev.get("available") and "decision" not in out:  # a verified payout AND chances that passed the settled-results gate (CS2 only today)
            out["ev"] = {"ev": ev["ev"], "hit_chance": ev["hit_chance"]}
    return out


STAGE_LABEL = {"source": "Offered on {p}", "readable": "Readable rows", "eligible": "Graded and eligible", "trackable": "Trackable",
               "fresh": "Fresh feed", "filters": "Your filters and start times", "ev": "Positive EV", "line_rule": "Your line rule"}


def _stages(o, stages, _filtered_by_book, before_ev, legs, ev):
    """2026-11-30 (QoL 2): the member's platform's legs, stage by stage, summed over the ticked sports. Each stage: {key, label, kept,
    dropped: {reason: n}}; kept = the previous kept minus dropped, and the last kept is the legs the batch is built from. Every number
    is a count the pool build already made (O(pool), nothing read per request)."""
    p = o["platform"]
    src = inv = 0
    why, untrack, aged = {}, {}, {}
    for st in stages.values():
        b = (st.get("books") or {}).get(p) or {}
        src += b.get("source", 0)
        inv += b.get("invalid", 0)
        for k, v in (b.get("why") or {}).items():
            why[k] = why.get(k, 0) + v
        for k, v in (b.get("untrack") or {}).items():
            untrack[k] = untrack.get(k, 0) + v
        for k, v in ((st.get("aged") or {}).get(p) or {}).items():
            aged[k] = aged.get(k, 0) + v
    mine = [l for l in legs if l["book"] == p]
    kept_after_pool = src - inv - sum(why.values()) - sum(untrack.values()) - sum(aged.values())
    filters = {k: v for k, v in (_filtered_by_book.get(p) or {}).items() if v}
    rule = sum(1 for l in mine if not sq.line_ok(l, o.get("lines", "all")))
    out, kept = [], src
    labels = dict(STAGE_LABEL, line_rule="Standard lines") if gen_sports.on() else STAGE_LABEL
    rows = [("source", {}), ("readable", {"invalid": inv} if inv else {}), ("eligible", why), ("trackable", untrack), ("fresh", aged),
            ("filters", filters)]
    if ev:
        rows.append(("ev", {"not_positive": before_ev - len(mine)} if before_ev - len(mine) else {}))
    rows.append(("line_rule", {"line_rule": rule} if rule else {}))
    for key, dropped in rows:
        kept -= sum(dropped.values())
        out.append({"key": key, "label": labels[key].format(p=rules.LABEL.get(p, p)), "kept": kept, "dropped": dropped})
    if kept_after_pool < 0:                  # never expected: a count that does not add up is not shown as if it did
        return []
    return out


LEAN_NOTE = "Too few of Grader's first-choice picks fit this build right now, so it also uses Leans."
RESERVE_NOTE = "Too few of Grader's first-choice picks fit this build right now, so it also uses C letters or picks with a closer sportsbook price."


def _without_board(b, legs, spare, build, count):
    """gen-2: the batch as it was made before the board's letters joined (the sports' own live letters, and the reserve when those give
    nothing), or None unless it holds more slips than b: a letter more on the board never costs a member a slip."""
    if not any(l.get("board") for l in legs):
        return None
    own = [l for l in legs if not l.get("board")]
    got = build(_ranked(own))
    if len(got["slips"]) < count and spare:
        more = build(_ranked(own + spare))
        got = more if len(more["slips"]) > len(got["slips"]) else got
    return got if len(got["slips"]) > len(b["slips"]) else None


def _with_reserve(stages, spare):
    """The stage counts of a batch that used the reserve: those legs were counted as left out. Copies: the pool's own counts are shared."""
    out = dict(stages)
    for l in spare:
        st = dict(out.get(l["sport"]) or {})
        books = dict(st.get("books") or {})
        bk = dict(books.get(l["book"]) or {})
        why = dict(bk.get("why") or {})
        why[l["reserve"]] = why.get(l["reserve"], 0) - 1
        if why[l["reserve"]] <= 0:
            why.pop(l["reserve"])
        out[l["sport"]] = dict(st, books=dict(books, **{l["book"]: dict(bk, why=why)}))
    return out


def _eligible_counts(o, legs, p):
    cands = [l for l in legs if l["book"] == p and sq.line_ok(l, o.get("lines", "all"))]
    by_sport = {}
    for l in cands:
        by_sport.setdefault(l["sport"], set()).add(l["event"])
    one = p == "underdog" or o.get("mix") == "single"
    matches = max((len(v) for v in by_sport.values()), default=0) if one else sum(len(v) for v in by_sport.values())
    return {"legs": len(cands), "props": len({l["prop"] for l in cands}), "matches": matches,
            **({"players": len({(l["sport"], l["pkey"]) for l in cands})} if o.get("no_repeat_players") else {})}


def _eligible(o, legs):
    """What the batch is built from, and what the asked batch needs: {legs, props, matches, need: {legs, matches}}. matches counts like
    the shortage text: one sport (Underdog, or Single sport) = the sport with the most matches; mixed PrizePicks = all matches.
    ui-1209 (dead-end actions): "other" = the same counts for the other pick'em platform from the same pool (the legs of both
    platforms are already in it, filters applied), so a short batch can offer "Try Underdog" only when that platform has the matches.
    Counts only: nothing here picks, ranks or changes a leg. O(pool)."""
    p, size, count = o["platform"], o["size"], o["count"]
    out = dict(_eligible_counts(o, legs, p), need={"legs": size * count if o.get("no_repeat") else size, "matches": 1 if o.get("same_match") else size})
    other = next((x for x in sq.PLATFORMS if x != p), None)
    if other:
        out["other"] = dict(_eligible_counts(o, legs, other), platform=other)
    return out


def _ranked(legs):
    """Copies, best first, each ranked on its own platform."""
    legs = sorted(legs, key=sq.order_key)
    out, seen = [], {}
    for l in legs:
        seen[l["book"]] = seen.get(l["book"], 0) + 1
        out.append(dict(l, rank=seen[l["book"]]))
    return out


def _settle_of(l, sources=None):
    """{"key", "ref", "start"} of a non-CS2 generated leg: the settle_key / settle_ref its sport's receipt_fields would give a tracked
    receipt of this leg (workspace_sports / workspace_expansion / workspace_lol), read from the generating snapshot when available, so
    slip_audit can settle it from the same reader the tracked-slip settler uses. None when the row is not in the snapshot."""
    sport, side, key = l.get("sport"), l.get("side"), (l.get("book"), str(l.get("row_id")))
    def index(fallback):
        source = sources.get(sport) if sources is not None else fallback
        return (source or {}).get("index") or {}
    if l.get("board") and sport in ("nba", "nfl"):               # gen-2: the result its receipt would name (a box score, or the app's offer)
        import workspace_sports as ws
        x = index(ws._SNAP.get(sport)).get(key)
        raw = gen_sports.raw_of(sport, x) if x else gen_sports.listed_row(sport, *key)
        if not raw or not x and raw["offer"]["revision"] != l.get("revision"):          # its app has moved it since the batch was made
            return None
        s = every_track.settle_of(raw, {"x": x, "listing": x is None}, side)
        return {"key": s["key"], "ref": s["ref"], "start": x["start"] if x else raw["event"].get("lock_utc") or raw["event"].get("start_utc")} if s["kind"] else None
    if sport in ("nba", "nfl"):
        import workspace_sports as ws
        x = index(ws._SNAP.get(sport)).get(key)
        if not x or not x.get("fid"):
            return None
        oid, mult = ws.offer_id(x["r"], x["p"]), (x["m"] or [None, None])[0 if side == "over" else 1]
        return {"key": f"{sport}|{x['p']}|{oid}|{side}|{x['l']}", "start": x["start"],
                "ref": {"league": sport, "platform": x["p"], "offer_id": oid, "side": side, "line": x["l"], "team": x["team"], "multiplier": mult}}
    if sport in ("soccer", "tennis"):
        import workspace_expansion as wexp
        x = index(wexp._SNAP.get(sport)).get(key)
        if not x or not x.get("forecast"):
            return None
        r, f = x["rec"], x["forecast"]
        o = r["offer"]
        return {"key": f"{sport}|{f['id']}|{side}|{o['line']}", "start": r["event"].get("lock_utc") or r["event"].get("start_utc"),
                "ref": {"sport": sport, "forecast_id": f["id"], "platform": o["platform"], "offer_id": x["offer"]["offer_id"], "side": side, "line": o["line"]}}
    if sport == "lol":
        import workspace_lol as wl
        x = index(wl._SNAP).get(key)
        if not x or not x.get("fid"):
            return None
        unit = f"{x['platform']}|{x['market_key']}|{x['line']}"
        return {"key": f"lol|{unit}|{side}", "start": x["start"], "ref": {"unit": unit, "side": side}}
    if sport == "dota":
        import workspace_dota as wd
        snap = (sources.get(sport) if sources is not None else wd._SNAP) or {}
        r, est = (snap.get("index") or {}).get(key), (snap.get("estimates") or {}).get(key)
        if not r or not est or not est.get("forecast_id"):
            return None
        o = r["offer"]
        return {"key": f"dota|{est['forecast_id']}|{o['platform']}|{side}|{o['line']}", "start": r["event"].get("lock_utc") or r["event"].get("start_utc"),
                "ref": wd.settle_ref(r, est, side)}
    if sport in NEW_SPORTS:
        import workspace_newsports as wn
        x = index(wn._SNAP.get(sport)).get(key)
        s = every_track.settle_of(x["rec"], {"x": x, "listing": False}, side) if x else None
        if not s or not s["kind"]:
            return None
        ev = x["rec"]["event"]
        return {"key": s["key"], "ref": s["ref"], "start": ev.get("lock_utc") or ev.get("start_utc")}
    return None


def _log_generated(srv, o, slips, now, source, table=None, sources=None, mode=None, shortage=None, deadlines=None):
    """Every distinct generated slip, appended once per shared build (autobuild_log.py: no member id, admin read only). The CS2
    legs carry the pick log's match slug so each can be settled later. Never raises: the log is for review, not for the member."""
    try:
        import autobuild_log
        if not autobuild_log.enabled() or smoke_ns.active():   # a smoke test's build is never on the record
            return
        if not slips:
            autobuild_log.record_empty(data_dir() / autobuild_log.EMPTY_NAME, now.isoformat(timespec="seconds"), o, mode["mode"] if mode else None, shortage, source)
            return
        index = ((_SNAP if sources is None else sources.get("cs2", {})).get("index") or {})

        def slug_of(l):
            x = index.get((l.get("book"), str(l.get("row_id"))))
            return _slug_of(x) if x else None
        opts = {k: (list(o[k]) if isinstance(o.get(k), tuple) else o.get(k)) for k in ("platform", "entry_type", "count", "size", "sports", "mix", "same_match",
                                                                                     "no_repeat", "lines", "side", "awp_hs")}
        if o.get("no_repeat_players"):
            opts["no_repeat_players"] = True
        opts["excluded"] = len(o.get("exclude") or ())
        if o.get("stats"):
            opts["stats"] = list(o["stats"])
        if mode:
            opts["mode"] = build_modes.log_fields(mode)
        if deadlines:
            # Copy selected legs only, never stamp the shared pool or public batch.
            slips = [dict(s, legs=[dict(l, quote_until=deadlines[id(l)]) for l in s["legs"]]) for s in slips]
        if os.environ.get("AUTOBUILD_RANK_C1_LOG") == "1":   # c1 shadow (default off): its rank beside the live rank_p, never used to rank
            import slip_rank_c1                                  # imported only when on, so the log never depends on it
            slips = [dict(s, legs=[dict(l, rank_p_c1=slip_rank_c1.rank_leg(l, table)) for l in s["legs"]]) for s in slips]
        autobuild_log.record(data_dir() / autobuild_log.NAME, now.isoformat(), opts, slips, slug_of, source, settle_of=lambda leg: _settle_of(leg, sources))
    except Exception:
        import traceback
        traceback.print_exc()


def _scan_pool(srv, sport, offers):
    """(the legs of an NBA / NFL pool a ready-slip scan can use, what they were made from) or None with no board.

    A scan used to make the whole pool of both boards, 18,000 rows and the longest part of its first answer, for the 100 to 200 lines whose
    prices beat an entry. While the kept pool is the board's own, or members build from this sport (it is then kept current anyway), that
    one is read. Else only the scan's own offers are made, by the steps of _slip_pool_of on the same board with the same grades. Left out is
    what workspace_price_slips.positive_pool drops: picks by the board's letter, and lines only the apps' newest lists have."""
    import self_audit
    import workspace_books as wb
    snap = _sport_snap(srv, sport)
    if snap is None:
        return None
    hit = _SLIP_POOL.get(sport)
    if hit and (_pool_matches(hit, snap, sport) or (_LAG.get(sport) or {}).get("hit") is hit and time.time() - _LAG_WANT.get(sport, 0) <= LAG_WANT_S):
        _LAG_TL.scan = True
        try:
            got = _slip_pool(srv, sport, hit[1] if _pool_matches(hit, snap, sport) else _slip_table(srv))
        finally:
            _LAG_TL.scan = False
        return got and (got[0], None)
    for left in reversed(range(ONE_TRIES)):
        snap, table = dict(snap), _slip_table(srv)
        if not gen_sports.board_on():
            break
        laid = gen_sports.laid_over(srv, sport, snap)
        try:                                              # the letters are those members read on this board
            _board_mark(srv, sport, snap, laid, (lambda: not _replaced(sport, snap, laid=laid)) if left and _one_on() else None)
            break
        except Replaced:                                  # one-0102: a newer board came while this one waited for its turn
            LAG_STATS["renewed"] += 1
            snap = _sport_snap(srv, sport) or snap
    index = snap.get("index") or {}
    stamp = _gen_publication((sport,), {sport: snap})
    parsed, now_ = wb.records(srv, sport) if not self_audit.holds_of(sport) else (None, None)
    # the board's parsed rows are the index's own (one encoding); a board with a held line, or a newer one, is read from the index
    have = {(r["offer"]["platform"], r["offer"]["offer_id"]): r for r in parsed} if parsed and now_["body"] is snap["body"] else {}
    raws, rows = [], []
    for k, x in list(index.items()):
        if k[0] not in sq.PLATFORMS:
            continue
        try:
            raws.append(have.get(k) or (x["rec"] if isinstance(x["rec"], dict) else json.loads(x["rec"])))
            rows.append((k, x))
        except (KeyError, TypeError, ValueError):
            continue
    want = offers.get(sport) or ()
    places = [i for i, (k, _) in enumerate(rows) if k in want]

    def prepare(i):
        rec, x = raws[i], rows[i][1]
        if why := sq.source_exclusion(rec, x, letters=True):
            rec = dict(rec, gen_why=why)
        return dict(rec, _ab_profile=x["ab_profile"]) if x.get("ab_profile") else rec
    recs = grade_every.for_few(sport, raws, places, prepare)
    if sq.priced(letters=True):
        recs = [offer_sizing.for_selection(r, raws[i]) for r, i in zip(recs, places)]
    legs = sq.pool(recs, feeds={sport: snap.get("feeds") or {}}, research_ok=True, table=table)[0]
    if untrackable_out():
        legs = _drop_untrackable(legs, {}, index)[0]
    legs = _held_legs(sport, legs)
    return (_aged_out(snap, sport, legs, {})[0] if aged_out_on() else legs), stamp


def _scan_kept(sport):
    """The pool this thread's ready-slip scan has read for this sport, or None: any other build reads its own."""
    import workspace_ev
    return workspace_ev._PINNED.by.get(("pool", sport)) if workspace_ev.own_pool() else None


def scan_pool_same(sport, stamp):
    """The board, grades, lists and holds a scan's pool was made from are still the published ones."""
    return stamp is not None and stamp == _gen_publication((sport,), {sport: _gen_slot(sport)})


def ev_supported(srv, app, sports, ev_doc, horizon=None):
    """audit-ev-1210: the slip-pool legs of `app` in `sports` that an EV slip may use right now - the same steps _generate takes for
    an EV batch with no member filter (open: not starting within LEAD_S; then workspace_price_slips.positive_pool on this EV board).
    The pool is read through the cache the generator and the background scan keep warm (the table it was built with when it is
    current, so the read never rebuilds it). Counts only: the legs are not ranked, priced or changed here."""
    from workspace_price_slips import positive_pool
    import workspace_ev
    now = datetime.now(timezone.utc)
    legs = []
    # 2027-01-02: one ready-slip scan asks this 17 times. Each time it read the boards and waited up to a second per sport for a pool in the
    # making: a scan of 16 s of work took 171 s. Inside one scan the pool is read once; its slips are looked up on a new one at the end.
    pin = getattr(workspace_ev._PINNED, "by", None)
    for sport in sports:
        pool = None if pin is None else pin.get(("pool", sport))
        if pool is None and sport in AGED_SPORTS and workspace_ev.own_pool():
            got = _scan_pool(srv, sport, workspace_ev.scan_offers())
            if got is None:
                continue
            pool, pin["stamp", sport] = got
            pin["pool", sport] = pool
        if pool is None:
            snap = _sport_snap(srv, sport)
            if snap is None:
                continue
            hit = _SLIP_POOL.get(sport)
            table = hit[1] if _pool_matches(hit, snap, sport) else _slip_table(srv)
            got = _slip_pool(srv, sport, table)
            if got is None:
                continue
            pool = got[0]
            if pin is not None:
                pin["pool", sport] = pool
        for l in pool:
            st = sq._ts(l["start"])
            if l["book"] == app and st is not None and (st - now).total_seconds() >= sq.LEAD_S:
                legs.append(l)
    return positive_pool(legs, ev_doc, horizon=GEN_TTL if horizon is None else horizon)


def ev_eligibility(app, rows, supported, size, sports):
    """The one EV eligibility breakdown (ev_eligibility.breakdown) with the app's verified entry sizes."""
    import ev_eligibility as ee
    import workspace_ev as we
    sizes = sorted({e["n"] for e in we.entries() if e["app"] == app})
    return ee.breakdown(rows, supported, size, sports, sizes)


def _why_not_leg(snap, sport, book, rid):
    """bm-1: slip_quality.exclusion's reason for one line that is not in its sport's pool, read from the snapshot that built the pool."""
    x = ((snap or {}).get("index") or {}).get((book, rid))
    raw = gen_sports.listed_row(sport, book, rid) if x is None else None          # gen-2: a line only the apps' newest lists have
    if x is None and raw is None:
        return "gone"
    try:
        rec = raw or (gen_sports.row_of(sport, x) if sport in NEW_SPORTS else record_of(x) if sport == "cs2" else x if sport == "dota"
                      else x["rec"] if isinstance(x["rec"], dict) else json.loads(x["rec"]))
        now = datetime.now(timezone.utc)
        code = sq.exclusion(rec, now, feeds=snap.get("feeds") or {}, research_ok=True, letters=True)
        if code is None and sport == "cs2" and x is not None and not gen_sports.readable(sport, x, rec, rec):
            return "no_forecast"
        if code in gen_sports.OWN and sport not in NEW_SPORTS and gen_sports.board_on():          # gen-2: what the board shows for it is the reason
            new, why = gen_sports.board_row(sport, x, rec, snap)
            if new:
                return sq.exclusion(new, now, feeds=snap.get("feeds") or {}, research_ok=True, letters=True) or "stale"
            code = why or code
    except (KeyError, TypeError, ValueError, AttributeError):
        return "invalid"
    if code is None and x is not None and sport in UNTRACKABLE_SPORTS and untrackable_out():
        code = "no_forecast" if not x.get("fid") else "settle" if sport in ("nba", "nfl") and not x.get("g") else None
    return code or "stale"                  # an eligible record outside the pool: its sport's age rule left it out


class _GeneratedBatch(bytes):
    """Internal cache receipt. No additional fields in the member JSON.
    Only a short fingerprint and an absolute deadline survive the build."""
    pass


def _gen_aged(sport, snap, now):
    limit = None
    if sport in AGED_SPORTS and aged_out_on():
        limit = POOL_MAX_AGE_S
    elif sport in AGED_MORE and pool_age_more_on():
        limit = AGED_MORE[sport]
    elif sport in NEW_SPORTS:
        limit = gen_sports.MAX_AGE_S
    return limit is not None and now - (snap.get("at") or 0) > limit


def _gen_slot(sport):
    if sport == "cs2":
        return _SNAP
    slots = getattr(_adapter(sport), "_SNAP", None) or {}
    return slots if sport in ("dota", "lol") else slots.get(sport) or {}


def _gen_revision(snap):
    return snap.get("gen"), id(snap.get("body")), id(snap.get("index"))


def _gen_publication(sports, sources=None, parts=None):
    """Fingerprint the participating publications without opening a board.
    Use the exact shallow copies the leader used, or just the published slots
    on a cache hit. An absent board does not trigger a cold read here."""
    import self_audit
    import workspace_listings as listing
    now = time.time()
    stamp = [self_audit.gen(), sq.source_holds_on()]
    for sport in sports:
        if sources is not None and sport in sources:
            snap = sources[sport]
        else:
            snap = _lag_slot(sport)
        snap = snap or {}
        aged = _gen_aged(sport, snap, now)
        due = snap.get("price_due")
        view = listing._now(sport) if sport in AGED_SPORTS else None
        app = (id(view.get("cards")), id(view.get("omit")), id(view.get("payouts")),
               view.get("full_at"), now < (view.get("stop") or 0)) if view else None
        feeds = _gen_feeds(snap)
        stamp.append((sport, *_gen_revision(snap),
                      snap["_ab_mark"] if "_ab_lag" in snap else grade_every.mark(sport), feeds, app, aged, due is not None and now >= due,
                      *((snap["_ab_new"],) if snap.get("_ab_new") is not None else ())))
    if parts is not None:
        parts.extend(stamp)
    return hashlib.sha256(repr(stamp).encode()).digest()


def _gen_stop(reason, sport=None):
    # Fixed labels only. The temporary comparison inputs stay on the stack.
    if sport not in SLIP_SPORTS and sport not in NEW_SPORTS:
        sport = None
    GEN_STOPS.append({"at": round(time.time(), 1), "sport": sport, "reason": reason})


def _gen_changed(before, after):
    """Report the first difference observed by the check, without a later reread."""
    if before[:2] != after[:2]:
        return _gen_stop("hold_policy")
    for a, b in zip(before[2:], after[2:]):
        if a != b:
            for i, name in enumerate(("board", "board", "index", "grades", "feed", "inventory",
                                      "age", "price_due"), 1):
                if a[i] != b[i]:
                    return _gen_stop(name, a[0])
            return _gen_stop("board", a[0])               # ab-lag-0101: only the newest board behind a batch read from the last pool moved
    return _gen_stop("publication")


def _gen_batch(doc, sports, sources, *, selected_slips=None, valid_until=None, parts=None, audit_deadlines=None):
    # A definitive withdrawal while the search ran already supersedes its
    # answer. Recheck just the selected legs before recording the batch.
    stamp = _gen_publication(sports, sources, parts)
    for sport, snap in sources.items():
        selected = snap and snap.get("_selection")
        if selected is not None:
            # The grade or feed can change without a body replacement.
            # Never stamp an old search with that newer publication.
            grade = grade_every.mark(sport) if sport in NEW_SPORTS or gen_sports.board_on() else "off"
            if "_ab_lag" in snap:                         # ab-lag-0101: the grades that pool was made from
                grade = snap["_ab_lag"][-3]
            if selected != (grade, _gen_feeds(snap), sq.source_holds_on()):
                if parts is not None:
                    _gen_stop("pool", sport)
                return None
    end, selected = valid_until if valid_until is not None else float("inf"), {}
    # Display fields can be omitted from the wire without weakening a lock.
    for slip in (doc["slips"] if selected_slips is None else selected_slips):
        for leg in slip["legs"]:
            selected.setdefault(leg["sport"], []).append(leg)
            start = sq._ts(leg.get("start"))
            stop = min(start.timestamp() - sq.LEAD_S if start else 0, sq.quote_end(leg))
            if leg["sport"] == "lol" and pool_age_lol_on():
                import esports_stale
                import workspace_lol
                from math import nextafter
                index = (sources.get("lol") or {}).get("index") or {}
                row = index.get((leg["book"], leg["row_id"])) or {}
                checked = sq._ts(row.get("checked"))
                stop = min(stop, checked.timestamp() + workspace_lol.QUOTE_MAX_AGE_S if checked else 0)
                # Preflight includes the forecast limit itself. Use the next
                # representable instant for the receipt's exclusive deadline.
                until = esports_stale.lol_row_until(row.get("checked"), row.get("fresh_board"))
                stop = min(stop, nextafter(until, float("inf")) if until is not None else 0)
            end = min(end, stop)
            if audit_deadlines is not None:
                # One cutoff per selected leg. An unrelated earlier leg must
                # not shorten this quote in the private audit.
                audit_deadlines[id(leg)] = min(stop, valid_until) if valid_until is not None else stop
    now = time.time()
    # A successful poll can confirm the same state, but cannot restart
    # the age limit of a batch already built from an earlier read.
    cs2 = sources.get("cs2")
    cs2_end = None
    if cs2 and pool_age_more_on() and not _gen_aged("cs2", cs2, now):
        cs2_end = (cs2.get("at") or 0) + AGED_MORE["cs2"]
        end = min(end, cs2_end)
    for sport, legs in selected.items():
        snap = sources.get(sport)
        if audit_deadlines is not None and sport == "cs2" and cs2_end is not None:
            for leg in legs:
                audit_deadlines[id(leg)] = min(audit_deadlines[id(leg)], cs2_end)
        if snap and _gen_aged(sport, snap, now):
            if parts is not None:
                _gen_stop("age", sport)
            return None
        if sport in NEW_SPORTS:
            # A pool can be reused when only private receipt times change.
            # Bind this answer to the selected rows of its actual publication.
            import workspace_newsports as newer
            try:
                built = sq._leg_epoch(snap["built_at"])
                snapshot_end = built + newer.SNAPSHOT_MAX_AGE_S if 0 < built <= now else 0
                end = min(end, snapshot_end)
                for leg in legs:
                    item = snap["index"][leg["book"], leg["row_id"]]
                    stop = newer._tab_deadline(item["row"])
                    end = min(end, stop)
                    if audit_deadlines is not None:
                        audit_deadlines[id(leg)] = min(audit_deadlines[id(leg)], snapshot_end, stop)
            except (KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError):
                end = 0
        if len(_held_legs(sport, legs)) != len(legs):
            if parts is not None:
                _gen_stop("selected_offer", sport)
            return None
    if end <= datetime.now(timezone.utc).timestamp():
        if parts is not None:
            _gen_stop("deadline")
        return None
    result = _GeneratedBatch(json.dumps(doc, default=str, separators=(",", ":")), "utf8")
    result.receipt = (stamp, end)
    return result


def _gen_current(body, sports, *, before=None):
    if not isinstance(body, _GeneratedBatch):
        return True
    stamp, end = body.receipt
    if not datetime.now(timezone.utc).timestamp() < end:
        if before is not None:
            _gen_stop("deadline")
        return False
    after = [] if before is not None else None
    same = stamp == _gen_publication(sports, None, after)
    if not same and before is not None:
        _gen_changed(before, after)
    return same


def _gen_same_cs2(sources, slips):
    """Pin a CS2 republication only if both the published bytes and the
    private rows agree. Keep the original clock and pool selection. This is
    a bounded check on the leader only, never on cached answers."""
    cut = sources.get("cs2")
    if not cut or not cut.get("_selection") or cut.get("gen") == _SNAP.get("gen"):
        return sources
    if not slips or any(leg.get("model_staked") is not True for slip in slips for leg in slip["legs"]):
        return sources
    live = dict(_SNAP)
    index = cut.get("index")
    if (not isinstance(cut.get("body"), bytes) or not cut["body"] or cut["body"] is not live.get("body")
            or not isinstance(index, dict) or not 0 < len(index) <= 2048
            or any(cut.get(k) != live.get(k) for k in ("ua", "held_stats", "hold_rev", "price_due", "feeds"))
            or index != live.get("index")):
        return sources
    return dict(sources, cs2=dict(cut, gen=live["gen"], index=live["index"]))


def _gen_read_order(sports, table):
    """Take cold sports boards before the faster esports publications.

    Only scheduling hints from already published slots. No reads, waits,
    retained snapshots or relaxation of the final publication check.
    """
    def cost(sport):
        snap = _adapter(sport)._SNAP.get(sport) or {}
        body = snap.get("body")
        if not body:
            return 0
        cached = _SLIP_POOL.get(sport)
        if cached and cached[1] is table and _pool_matches(cached, snap, sport):
            return -1
        return len(body)

    # The shared adapters for soccer, tennis and the seven newer leagues
    # use the same per-sport slots as NBA and NFL. The three single-board
    # adapters publish more often. CS2 is taken in the consumption loop.
    order = sorted((s for s in sports if s not in ("cs2", "lol", "dota")), key=cost, reverse=True)
    order.extend(s for s in sports if s in ("dota", "lol"))
    return order


def _generate(srv, o, ev_doc=None, log=True, mode=None, view=None, *, view_cuts=None, private=False):
    """mode (bm-1, /generate with a build mode only): workspace_build_modes.settings' own; None = the batch as it always was."""
    was = getattr(_LAG_TL, "until", None)
    _LAG_TL.until = time.monotonic() + _lag_grace()      # ab-lag-0101: one short wait for pools in the making, all sports together
    try:
        return _generate_now(srv, o, ev_doc, log, mode, view, view_cuts=view_cuts, private=private)
    finally:
        _LAG_TL.until = was


def _generate_now(srv, o, ev_doc=None, log=True, mode=None, view=None, *, view_cuts=None, private=False):
    now = datetime.now(timezone.utc)
    table = _slip_table(srv)
    legs, why, missing, filtered, snaps, stages, sources = [], {}, [], {}, {}, {}, {}
    stats = set(o.get("stats") or ())
    filtered_by_book, filtered_by_sport, anchor_out = {}, {}, None
    if view is not None:
        import research_pool
    anchor = mode.get("around") if mode else None

    def left_out(l):
        """Why this request leaves a pool leg out, or None."""
        if view is not None and not research_pool.accepts(view, o["platform"], l):
            return "outside_view"
        st = sq._ts(l["start"])
        if st is None or (st - now).total_seconds() < sq.LEAD_S:
            return "started"
        if l["research"] and not o["research"]:
            return "research"
        if o.get("side", "any") != "any" and l["side"] != o["side"]:
            return "side"
        if stats and f'{l["sport"]}:{l["stat"]}' not in stats:
            return "market"
        if l["key"] in o["exclude"]:
            return "excluded"
        if o.get("awp_hs", AWP_HS_DEFAULT) == "out" and l.get("awper_hs"):
            return "awp_hs"
        if mode and not build_modes.sm.keeps(l, mode, now):
            return "mode_" + mode["mode"]
        return None

    # Reading a large board (including CFB and NHL) can span a poll of an
    # empty LoL slate. Stage each pool once, then consume in the member's
    # order for ranking, reserves and provenance. Views own their snapshots.
    mixed = (log and mode is None and view is None and view_cuts is None and ev_doc is None
             and len(o["sports"]) > 1)
    staged, revisions = {}, {}
    if mixed:
        for sport in _gen_read_order(o["sports"], table):
            revisions[sport] = _gen_revision(_gen_slot(sport))
            at, counts, cuts = {}, {}, _MixedSources() if sport in AGED_SPORTS and not private and not smoke_ns.active() else {}
            staged[sport] = (_slip_pool(srv, sport, table, at, counts, cuts), at, counts, cuts)

    for sport in o["sports"]:
        if sport in staged:
            got, at, counts, cuts = staged.pop(sport)
            snaps.update(at)
            stages.update(counts)
            sources.update(cuts)
        else:
            if mixed:
                revisions[sport] = _gen_revision(_gen_slot(sport))
            # a ready-slip scan goes on with the pool it has read (each entry read the boards again and waited for a pool in the making);
            # what an app has taken down since is left out here, and every made slip is looked up again before it is shown
            kept = _scan_kept(sport) if ev_doc is not None else None
            got = ((_held_legs(sport, kept), {}) if kept is not None else _slip_pool(srv, sport, table, snaps, stages, sources, view_cuts=view_cuts)
                   if view_cuts is not None else _slip_pool(srv, sport, table, snaps, stages, sources))
        if got is None:
            missing.append(sport)
            continue
        for l in got[0]:
            r = left_out(l)
            if r is None:
                legs.append(l)
                continue
            if r == "outside_view":
                why[r] = why.get(r, 0) + 1
                continue
            if anchor and (l["sport"], l["book"], l["row_id"]) == anchor:
                anchor_out = (r, r not in ("started", "research"))
            why[r] = why.get(r, 0) + 1
            if r not in ("started", "research") and not r.startswith("mode_"):        # the member's own filters, named in the shortage text (as before)
                filtered[r] = filtered.get(r, 0) + (l["book"] == o["platform"])
            fb = filtered_by_book.setdefault(l["book"], {})
            fb[r] = fb.get(r, 0) + 1
            if l["book"] == o["platform"]:
                filtered_by_sport.setdefault(sport, set()).add(r)
        for k, v in got[1].items():
            why[k] = why.get(k, 0) + v
        if anchor and sport == anchor[0] and anchor_out is None and not any((l["sport"], l["book"], l["row_id"]) == anchor for l in got[0]):
            anchor_out = (_why_not_leg(sources.get(sport), *anchor), False)
    before_ev = sum(1 for l in legs if l["book"] == o["platform"])
    if ev_doc is not None:
        from workspace_price_slips import positive_pool
        legs = positive_pool(legs, ev_doc, horizon=GEN_TTL)
    legs = _ranked(legs)
    build = lambda pool_: build_modes.build(pool_, dict(o, filtered=filtered), mode, anchor_out) if mode else sq.build(pool_, dict(o, filtered=filtered))
    b, letters = build(legs), legs
    stepped = gen_sports.board_on() and sq.fill_empty_on() and any(s in AGED_SPORTS for s in o["sports"])       # gen-2: NBA / NFL take the steps below
    if not b["slips"] and ev_doc is None and not b.get("blocked") and sq.fill_empty_on() and not stepped:
        # never an empty batch while usable legs exist: C letters and NBA PrizePicks sides the books put just under what the pick needs are
        # left out by choice, so they fill a build that has nothing else
        spare = [l for l in _reserve_legs(sources) if l["book"] == o["platform"] and left_out(l) is None]
        if spare:
            more = _ranked(legs + spare)
            again = build(more)
            if again["slips"]:
                b, legs = again, more
                before_ev += len(spare)
                stages = _with_reserve(stages, spare)
                for s in b["slips"]:
                    s["why"] = f'{s["why"]} {LEAN_NOTE if any(l.get("fill") in ("over", "near") for l in s["legs"]) else RESERVE_NOTE}'
    if len(b["slips"]) < o["count"] and ev_doc is None and not b.get("blocked") and (stepped or any(s in NEW_SPORTS for s in o["sports"])):
        # gen-1: a newer sport with too few picks of B or better fills up step by step (gen_sports.steps); a step that makes no more
        # slips is not used. gen-2: NBA and NFL too (a few board letters are no reason for a batch shorter than the reserve made it before)
        fill = _fill_legs(sources) + (_reserve_legs(sources) if stepped else [])
        fill, spare, with_ = [l for l in fill if l["book"] == o["platform"] and left_out(l) is None], [], legs
        for _step, more in gen_sports.steps(fill):
            spare = spare + more
            again = build(_ranked(legs + spare))
            if len(again["slips"]) > len(b["slips"]):
                b, with_, used = again, _ranked(legs + spare), spare
            if len(b["slips"]) >= o["count"]:
                break
        if spare and len(b["slips"]) < o["count"]:
            # still short with every reserve pick in: the reason and the counts are those of all the picks, not of the letters alone
            # (saved CBB board, 4 picks: "Only 1 eligible leg" while 92 were usable, over 3 games)
            b = dict(b, shortage=again["shortage"])
            if not b["slips"]:
                with_, used = _ranked(legs + spare), spare
        if with_ is not legs:
            legs = with_
            before_ev += len(used)
            stages = _with_reserve(stages, used)
        if stepped:
            old = _without_board(b, letters, fill, build, o["count"]) if len(b["slips"]) < o["count"] else None
            if old:
                b = old
                known = {l["key"] for l in legs}
                missed = [l for l in fill if l["key"] not in known]
                legs, before_ev, stages = _ranked(legs + missed), before_ev + len(missed), _with_reserve(stages, missed)
            for s in b["slips"]:
                got = [l for l in s["legs"] if l.get("reserve") and l["sport"] in AGED_SPORTS]
                if got:
                    s["why"] = f'{s["why"]} {LEAN_NOTE if any(l["fill"] in ("over", "near") for l in got) else RESERVE_NOTE}'
    mine = [l for l in legs if l["book"] == o["platform"]]
    ev_scope = None
    if ev_doc is not None:
        # audit-ev-1210: an EV batch is explained by the same breakdown the EV rows and ready slips show (priced -> beats the entry
        # -> can go in a slip -> one per game -> no-repeat allocation), never by a count of a different pool
        import ev_eligibility as ee
        rows = [r for r in ev_doc.get("rows") or () if r.get("sport") in o["sports"]]
        ev_scope = ev_eligibility(o["platform"], rows, mine, o["size"], ())["all"]
        if b["shortage"] and not o.get("no_repeat_players"):
            b["shortage"] = ee.shortage(ev_scope, o["size"], o["count"], o["no_repeat"], rules.LABEL.get(o["platform"], o["platform"])) or b["shortage"]
    empty = []                                    # gen-1: the reserve in use, and a ticked newer sport that is on none of the slips
    if ev_doc is None and view is None and not b.get("blocked"):
        have = {l["sport"] for l in mine}
        gone = [s for s in o["sports"] if s in NEW_SPORTS and s not in have and not filtered_by_sport.get(s)]
        spare = {l["sport"] for l in _fill_legs(sources) if l["book"] == o["platform"] and left_out(l) is None} if gone else ()
        empty = [x for x in [gen_sports.note_of(b["slips"])] if x] + [
            gen_sports.nothing_of(s, o["platform"], rules.LABEL.get(o["platform"], o["platform"]), (stages.get(s) or {}).get("books"), s not in missing, s in spare)
            for s in gone]
    markets = {}
    for leg in mine:
        if not sq.line_ok(leg, o.get("lines", "all")):
            continue
        key = (leg["sport"], leg["stat"])
        row = markets.setdefault(key, {"sport": leg["sport"], "stat": leg["stat"],
                                       "label": leg["stat_label"], "legs": 0})
        row["legs"] += 1
    doc = {"version": sq.VERSION, "built_at": now.isoformat(timespec="seconds"), "options": dict(o, sports=list(o["sports"]), exclude=len(o["exclude"])),
           "pool": {"legs": len(mine), "matches": len({(l["sport"], l["event"]) for l in mine}), "excluded": why, "unavailable": missing, "snapshots": snaps,
                    "stages": _stages(o, stages, filtered_by_book, before_ev, legs, ev_doc is not None),
                    "eligible": _eligible(o, legs), "banded": bool(table and table.get("cells")),
                    **({"ev": ev_scope} if ev_scope is not None else {}),
                    "markets": sorted(markets.values(), key=lambda x: (x["sport"], -x["legs"], x["stat"]))},
           "slips": [_wire_slip(s, srv, now) for s in b["slips"]], "shortage": b["shortage"], "search": b["search"],
           **({"note": " ".join(empty)} if empty else {}),
           **({"mode": build_modes.public(mode, b.get("blocked"), b.get("other_app"))} if mode else {})}
    if view is not None:
        doc["view"] = {"requested": len(view), "eligible": len(mine)}
        for slip in doc["slips"]:
            slip["why"] = (slip["why"] or "").replace("on the board", "in this view")
        if not mine:
            doc["shortage"] = "No lines from this view still qualify. Check the latest lines or widen the view."
    # Check both complete entries against the same filtered pool. A table comparison
    # is research only. Never change the member's app, picks, receipts or grade.
    if (ev_doc is None and not mode and o.get("size") == 2 and "cs2" in o["sports"]
            and os.environ.get("CS2_COMPARE_ENTRY", "1") == "1"):
        import entry_comparison
        for draft, public in zip(b["slips"], doc["slips"]):
            comparison = entry_comparison.compare(draft, legs, now)
            if comparison:
                public["why"] = f"{public['why']} {comparison['note']}"
    deadline = None
    if ev_doc is not None:
        doc['version'] = 'ev-slips-1'
        for slip, original in zip(doc['slips'], b["slips"]):
            slip.pop('ev', None)
            slip.pop('all_hit', None)
            slip["entry_ev"] = None
            slip["price_basis"] = "base_reference"
            slip["why"] = "The selected books price each leg above the base break-even. Check the final payout in the app."
            # C10 (2026-11-30): when the oldest book price behind this slip passes the age rule it was picked under
            from workspace_price_slips import ev_expiry
            exp = ev_expiry(original["legs"], ev_doc)
            if exp is None:
                return 409, b'{"error":"Prices changed. Refresh to see current lines."}'
            # Use the exact second sent to the client, even when the server
            # has sub-second price metadata or provenance is switched off.
            exp = int(exp)
            deadline = min(deadline, exp) if deadline is not None else exp
            slip['expires_at'] = datetime.fromtimestamp(exp, timezone.utc).isoformat(timespec="seconds")
            for leg in slip['legs']:
                leg['record'] = 'Ranked by book consensus at this exact line'
    cuts = _gen_same_cs2(sources, b["slips"]) if mixed else sources
    before = [] if mixed else None
    # The search can span a fresh feed. Date decisions at final selection,
    # not at request start, and never attach private clocks to a cached reply.
    selected_at = datetime.now(timezone.utc) if log and b["slips"] else now
    deadlines = {} if log else None
    batch = _gen_batch(doc, o["sports"], cuts, selected_slips=b["slips"], valid_until=deadline, parts=before,
                       audit_deadlines=deadlines)
    if batch is not None and mixed and missing:
        # A missing pool supplies no snapshot. Its first publication can
        # otherwise be stamped as searched while another sport is grading.
        for part in before[2:]:
            if part[0] in missing and revisions[part[0]] != part[1:4]:
                _gen_stop("board", part[0])
                batch = None
                break
    if batch is None or (mixed and not _gen_current(batch, o["sports"], before=before)):
        return (409 if ev_doc is not None else 503), b'{"error":"These lines changed. Refresh and generate again."}'
    if log and not private:                  # Keep normal member selection clocks even when a demo cannot enter the record.
        _log_generated(srv, o, b["slips"], selected_at,
                       "ev-slips" if ev_doc is not None else "generate", table, sources, mode, b["shortage"], deadlines)
    return 200, batch


def get_ev_slips(h, srv, q, member, scratch, name):
    import workspace_ev as we
    if not we.enabled():
        return h.send(404, {'error': 'not found'})
    allowed = access(h, srv, q)
    g = dict(q, platform=q.get('app'), type=q.get('entry'), picks=q.get('n'), games='spread', lines='standard')
    o, why = _gen_opts(g, allowed)
    if o is None:
        return h.send(400, {'error': why})
    if _limited(h, srv, 'generate', member, GEN_PER_MIN):
        return None
    try:
        # A request for a generated slip requires the current price publication,
        # never the instant opening view that can be older than the selection rule.
        st, body = we.shared(srv, dict(q, open=""), allowed)
    except Exception:
        return h.send(503, {'error': 'Prices are unavailable. Refresh and try again.'})
    if st != 200:
        return h.send(503, {'error': 'Prices are unavailable.'})
    prices, sports = body, o["sports"]
    seen = tuple(sorted(s for s, ok in allowed.items() if ok))
    moved = b'{"error":"Prices changed. Refresh to see current lines."}'

    def revision():
        return _gen_publication(sports), we.publication(srv, sports, time.time())

    demo = _demo(h)

    def generate():
        # Only the shared leader decodes the full EV board. A waiter or a
        # warm hit never needs a second parsed copy or an allocation slot.
        import background_turn
        with background_turn.allocation(440, kind="ev") as admitted:
            if not admitted:
                return 503, b'{"error":"Prices are unavailable. Refresh and try again."}'
            if not we._valid_reply(srv, seen, prices) or mark != revision():
                return 409, moved
            d = json.loads(prices)
            if (d['app'], d['entry'], d['n']) != (o['platform'], o['entry_type'], o['size']):
                return 400, b'{"error":"Choose a verified payout and entry size."}'
            # Only priced sports participate in the pool and its receipt.
            priced = {r.get("sport") for r in d.get("rows") or () if r.get("basis") == "market"}
            used = tuple(s for s in sports if s in priced) or sports
            if not we._valid_reply(srv, seen, prices) or mark != revision():
                return 409, moved
            status, result = _generate(srv, dict(o, sports=used), d, **({"private": True} if demo else {}))
            if isinstance(result, _GeneratedBatch) and used != sports:
                result.priced_sports = used
            return status, result

    try:
        mark = revision()
        # Price bytes and their publication travel together. An intervening
        # withdrawal must never attach old prices to a new generation.
        if not we._valid_reply(srv, seen, prices):
            return h.send(409, moved)
        key = ('ws_ev_slips', hashlib.sha256(prices).hexdigest(), json.dumps(o, sort_keys=True),
               hashlib.sha256(repr(mark).encode()).digest())
        if demo:
            key += ("private",)
        st, body = srv.shared(key, generate, ttl=GEN_TTL)
        if st == 200 and (not we._valid_reply(srv, seen, prices) or mark != revision()
                          or not _gen_current(body, getattr(body, "priced_sports", sports))):
            return h.send(409, moved)
    except Exception:
        return h.send(503, {'error': 'Grader could not build slips just now. Try again.'})
    return h.send(st, body)


def get_auto_slips(h, srv, q, member, scratch, name):
    """SCOUT_PICKEM_EV / SCOUT_MARKET_TOOLS: ready-made EV slips and arbitrage pairs, kept current in the background
    (workspace_auto). A read of the shared answer: no per-member build, no generate limit."""
    import workspace_auto
    if not workspace_auto.enabled():
        return h.send(404, {'error': 'not found'})
    try:
        st, body = workspace_auto.serve(srv, access(h, srv, q))
    except Exception:
        return h.send(503, {'error': 'Prices are unavailable just now.'})
    if st == 503 and body == workspace_auto._BUSY:
        return h.send(503, {'error': 'busy'})
    return h.send(st if st == 200 else 503, body if st == 200 else {'error': 'Prices are unavailable just now.'})


def get_market_slips(h, srv, q, member, scratch, name):
    if os.getenv('SCOUT_MARKET_TOOLS') != '1':
        return h.send(404, {'error': 'not found'})
    if _limited(h, srv, 'generate', member, GEN_PER_MIN):
        return None
    import workspace_markets as wm
    from workspace_price_slips import draft, DraftRefused, log_draft
    try:
        st, body = wm.shared(srv)
    except Exception:
        return h.send(503, {'error': 'Prices are unavailable. Refresh and try again.'})
    if st != 200:
        return h.send(503, {'error': 'Prices are unavailable.'})
    try:
        expected = json.loads(q.get('quote','null'))
        if not isinstance(expected, list) or not expected:
            raise ValueError('Refresh prices before generating slips.')
        # the member cut for every caller (the rows a slip may use); the owner's dialog keeps the owner's book names in a fair
        # chance's "Other books (...)", as on the owner's page (2026-11-30)
        doc = wm.for_member(body, access(h,srv,q), owner=False, name_books=not _demo(h) and (bool(scratch) or bool(h._sports_owner())))
        out = draft(doc,q.get('mode'),q.get('leg'),q.get('books'),q.get('stake','100'), expected=expected)
    except DraftRefused as e:                    # 2026-11-30: why, and which price moved (was / now), for the dialog
        return h.send(409, e.doc())
    except ValueError as e:
        return h.send(409, {'error': str(e)})
    if not _demo(h):
        log_draft(out)                           # the existing record (workspace_ev_log), off the request path
    return h.send(200, out)

def get_build_games(h, srv, q, member, scratch, name):
    """bm-1 "One game": the games of one app a slip can come from under the pair rules, with the most picks one slip can hold there.
    One shared answer per app and line / side / AWPer setting; nothing of the member is in it."""
    if not build_modes.sm.enabled():
        return h.send(404, {"error": "not found"})
    allowed, table = access(h, srv, q), build_modes.table()
    platform = q.get("platform") or "underdog"
    sports = build_modes.sm.pair_sports(table, platform, tuple(s for s in SLIP_SPORTS if allowed.get(s)))
    if not sports:
        return h.send(200, {"platform": platform, "games": []})
    o, why = _gen_opts({k: q[k] for k in ("platform", "lines", "side", "awp_hs") if k in q} | {"sports": ",".join(sports),
                       "type": sq.ENTRY_TYPES[platform][0]}, allowed)
    if o is None:
        return h.send(400, {"error": why})
    # the member's market filter, so "up to N picks" is what Generate can build; a sport with no market named keeps all of them
    stats = tuple(sorted({x for x in (q.get("stats") or "").split(",") if _STAT_TOKEN_RE.match(x) and x.split(":", 1)[0] in sports}))[:STATS_MAX]
    named = {x.split(":", 1)[0] for x in stats}
    if _limited(h, srv, "build_games", member, BUILD_GAMES_PER_MIN):
        return None

    def compute():
        now, slip_table, legs = datetime.now(timezone.utc), _slip_table(srv), []
        for sport in sports:
            got = _slip_pool(srv, sport, slip_table)
            for l in got[0] if got else ():
                st = sq._ts(l["start"])
                if (l["book"] == platform and st is not None and (st - now).total_seconds() >= sq.LEAD_S and o["side"] in ("any", l["side"])
                        and not (o["awp_hs"] == "out" and l.get("awper_hs"))
                        and (l["sport"] not in named or f'{l["sport"]}:{l["stat"]}' in stats)):
                    legs.append(l)
        return 200, json.dumps({"platform": platform, "games": build_modes.sm.games(legs, o, table)}, separators=(",", ":")).encode()
    try:
        st_, body = srv.shared(("ws_build_games", platform, sports, o["lines"], o["side"], o["awp_hs"], stats, table.stamp), compute, ttl=GEN_TTL)
    except Exception:
        return h.send(503, {"error": "Grader could not list the games just now. Try again."})
    return h.send(st_, body)


def post_generate_view(h, srv, q, member, scratch, name, n):
    """Run the usual eligibility, ranking, build and recheck flow on a narrower set."""
    import research_pool
    if not 0 < n <= research_pool.MAX_BYTES:
        h.rfile.read(n)
        return h.send(400, {"error": "Narrow the board to fewer lines."})
    body = _read_json(h, srv, n)
    if not body or "mode" in q or build_modes.asked(q):
        return h.send(400, {"error": "Choose a filtered view."})
    o, why = _gen_opts(q, access(h, srv, q))
    if not o:
        return h.send(400, {"error": why})
    view = research_pool.parse(body, o)
    if not view:
        return h.send(400, {"error": "Refresh the board and try a smaller view."})
    return get_generate(h, srv, q, member, scratch, name, view=view)


def get_generate(h, srv, q, member, scratch, name, *, view=None):
    mode = None
    if build_modes.asked(q):
        try:
            o, mode, why = build_modes.settings(q, access(h, srv, q), _gen_opts, lambda: store().get_state(member))
        except Exception:                               # only the watchlist read can fail: no answer rather than somebody else's
            return h.send(503, {"error": "Grader could not read your watchlist just now. Try again."})
    else:
        o, why = _gen_opts(q, access(h, srv, q))
    if o is None:
        return h.send(400, {"error": why})
    if _limited(h, srv, "generate", member, GEN_PER_MIN):
        return None
    key = ("ws_gen", o["platform"], o["entry_type"], o["count"], o["size"], o["sports"], o["mix"], o["same_match"], o["no_repeat"], o.get("no_repeat_players", False), o["lines"],
           o["research"], o["side"], o["awp_hs"], hashlib.sha256("\n".join(o["exclude"]).encode()).hexdigest()[:16] if o["exclude"] else "",
           ",".join(o["stats"]), sq.source_holds_on())
    t0, built, st_ = time.perf_counter(), [False], None
    failure = None
    view_cuts = None
    demo = _demo(h)
    if demo:
        # A private build must neither fill a public log nor suppress a member's later log on a cache hit.
        key += ("private",)

    def compute():
        built[0] = True
        if demo:
            return _generate(srv, o, private=True, mode=mode, view=view, view_cuts=view_cuts)
        if view is not None:
            return _generate(srv, o, view=view, view_cuts=view_cuts)
        return _generate(srv, o, mode=mode) if mode else _generate(srv, o)
    with _GEN_LOCK:
        _GEN_NOW[0] += 1
    try:
        if mode:
            key += build_modes.key_of(mode)
        if view is not None:
            import research_pool
            # The same submitted view can outlive its source rows. Resolve only
            # participating shared boards, before taking any builder slot or
            # cache lock, then build from those very snapshots on a cache miss.
            view_cuts = {}
            for sport in o["sports"]:
                snap = _sport_snap(srv, sport)
                view_cuts[sport] = None if snap is None else dict(snap)
            versions = tuple((s, _research_cut(cut)) for s, cut in view_cuts.items())
            key += ("from_view", research_pool.fingerprint(view), versions)

        def fetch(ttl):
            if view is not None:
                return build_modes.kept(smoke_ns.shared_key(key), compute, ttl, wait_s=1.25)
            if mode and mode["mode"] in build_modes.OWN_STORE:
                return build_modes.kept(smoke_ns.shared_key(key), compute, ttl)
            if not ttl:
                # The stale response is bypassed, but its replacement keeps
                # the regular lifetime through the next shared-cache sweep.
                return srv.shared(key, lambda: (*compute(), GEN_TTL), ttl=0)
            return srv.shared(key, compute, ttl=ttl)

        st_, body = fetch(GEN_TTL)
        if st_ == 200 and not _gen_current(body, o["sports"]):
            # Bypass the stale answer once, still coalescing same-option
            # callers on their original key. Never replay this caller's build.
            if not built[0]:
                st_, body = fetch(0)
            if st_ == 200 and not _gen_current(body, o["sports"]):
                st_, failure = 503, "delivery_changed"
        if st_ == 503 and (failure or body == b'{"error":"These lines changed. Refresh and generate again."}'):
            # Finish accounting before sending the response, as for successful
            # builds. Otherwise a completed 503 can have no diagnostic yet.
            failure = failure or "selection_changed"
            body = {"code": "lines_changed", "error": "These lines changed. Refresh and generate again."}
        elif not demo and view is None and not mode:
            _community_note(o, (st_, body))
    except Exception:
        st_, failure = 503, "builder_error"
        body = {"error": "Grader could not build slips just now. Try again."}
    finally:
        with _GEN_LOCK:
            _GEN_NOW[0] -= 1
        # Only fixed gate names in diagnostics, never member, request or provider payloads.
        GEN_TIMES.append({**({"failure": failure or "unavailable"} if st_ != 200 else {}),
                          "at": round(time.time(), 1), "s": round(time.perf_counter() - t0, 3), "built": built[0], "ok": st_ == 200,
                          "mode": "from_view" if view is not None else mode["mode"] if mode else "top", "platform": o["platform"], "sports": ",".join(o["sports"]), "slips": o["count"], "picks": o["size"]})
    return h.send(st_, body)


def _community_note(o, out):
    """community-1223: the Community tab's own card is the top slip of an answer Auto-build already sent. Only remembered here."""
    try:
        import community_slips
        community_slips.note_build(o, out)
    except Exception:                                  # noqa: BLE001 - Auto-build's answer never depends on it
        pass


# audit 2026-12-17: how long /generate takes on live, for /admin/timings. Settings and seconds only, never who asked.
GEN_TIMES = deque(maxlen=400)
GEN_STOPS = deque(maxlen=32)
_GEN_NOW, _GEN_LOCK = [0], threading.Lock()     # members' /generate requests being answered now (the warm pass waits for them)


def gen_timings(n=60):
    """{"recent": the last n /generate answers, "built" / "shared": {n, p50_s, p95_s, max_s} of the kept ones, "warm": the boot pass}."""
    rows = list(GEN_TIMES)

    def stats(xs):
        xs = sorted(xs)
        return {"n": len(xs), **({"p50_s": xs[len(xs) // 2], "p95_s": xs[min(len(xs) - 1, int(len(xs) * .95))], "max_s": xs[-1]} if xs else {})}
    return {"recent": rows[-n:], "built": stats([r["s"] for r in rows if r["built"]]), "shared": stats([r["s"] for r in rows if not r["built"]]),
            "failed": sum(not r["ok"] for r in rows), "warm": {k: AUTOBUILD_WARM.get(k) for k in ("boot_done", "boot_s", "boot_stages")},
            "pools": dict(POOL_TIMES), "selection_stops": list(GEN_STOPS), "lag": dict(LAG_STATS, on=lag_on(), last=dict(LAG_STATS["last"]))}


def _advice_legs(d):
    legs = _legs_of(d)
    if legs is None:
        return None
    for l in legs:
        for k in ("stat", "period", "player_key"):
            if l.get(k) is not None and (not isinstance(l[k], str) or len(l[k]) > 120):
                return None
    return legs


_LINE_TYPES = ("standard", "goblin", "demon")
_LINE_TYPE_CACHE = {}


def _line_types(srv, sport):
    """{(platform, offer_id): line_type} from the sport's shared board, rebuilt once per board build (same parse workspace_books
    reads). The adder needs it for slip legs outside Grader's pool, so a goblin the member added still counts toward "at most 1 goblin"."""
    try:
        import workspace_books
        recs, s = workspace_books.records(srv, sport)
    except Exception:                                  # noqa: BLE001 - a board blip falls back to the leg's own line_type
        return {}
    if recs is None:
        return {}
    c = _LINE_TYPE_CACHE.get(sport)
    if c and c[0] is recs:
        return c[1]
    out = {}
    for r in recs:
        o, m = r.get("offer") or {}, r.get("market") or {}
        lt = m.get("line_type")
        if lt in _LINE_TYPES and o.get("platform") and o.get("offer_id"):
            out[(o["platform"], str(o["offer_id"]))] = lt
    _LINE_TYPE_CACHE[sport] = (recs, out)
    return out


def post_slip_advice(h, srv, q, member, scratch, name, n):
    """The adder: per leg of the member's slip (in its order), same-player / same-match / conflict facts, the band record, and the
    best replacement on the same platform that fits the other legs. Reads the shared pools only; never changes the slip."""
    d = _read_json(h, srv, n)
    legs = _advice_legs(d) if d else None
    if legs is None:
        return h.send(400, {"error": "bad slip"})
    if _limited(h, srv, "advice", member, ADVICE_PER_MIN):
        return None
    allowed, table, now = access(h, srv, q), _slip_table(srv), datetime.now(timezone.utc)
    pool_legs = []
    for sport in [s for s in gen_sports_list() if allowed.get(s) and any(l["sport"] == s for l in legs)]:
        got = _slip_pool(srv, sport, table)
        if got:
            # NBA / NFL legs (research=True) join too: their letters are released and Auto-build ranks them whenever the sport is on
            # the slip (_gen_opts, owner 2026-11-12), so the adder rates them the same way instead of "not in the pool"
            pool_legs += [x for x in got[0] if ((sq._ts(x["start"]) or now) - now).total_seconds() >= sq.LEAD_S]
    pool_legs = _ranked(pool_legs)
    by_key = {l["key"]: l for l in pool_legs}
    types = {s: _line_types(srv, s) for s in {l["sport"] for l in legs}}
    slip = [{"id": l["id"], "sport": l["sport"], "book": l["book"], "row_id": l["row_id"], "side": l["side"], "line": l["line"], "player": l.get("player"),
             "player_key": l.get("player_key"), "team": l.get("team"), "event": l.get("event"), "stat": l.get("stat"), "period": l.get("period"),
             "line_type": types[l["sport"]].get((l["book"], l["row_id"])) or (l.get("line_type") if l.get("line_type") in _LINE_TYPES else "standard"),
             **({"shown": every_track.chance(srv, l)} if allowed.get(l["sport"]) and sq.leg_key(l["book"], l["row_id"], l["side"]) not in by_key else {})}
            for l in legs]
    et = d.get("entry_types") if isinstance(d.get("entry_types"), dict) else {}
    lines = d.get("lines") if d.get("lines") is not None else sq.LINE_RULE_DEFAULT
    if lines not in sq.LINE_RULES:
        return h.send(400, {"error": "Choose supported generator settings."})
    lines = gen_sports.lines_of(lines)
    awp_hs = d.get("awp_hs") if d.get("awp_hs") is not None else AWP_HS_DEFAULT
    if awp_hs not in AWP_HS_RULES:
        return h.send(400, {"error": "Choose supported generator settings."})
    # the member's own AWPer headshot leg keeps its band and in_pool facts (by_key); it is only never SUGGESTED as a swap
    ranked = pool_legs if awp_hs == "allow" else [x for x in pool_legs if not x.get("awper_hs")]
    out = {}
    for platform in dict.fromkeys(l["book"] for l in slip):
        mine = [x for x in slip if x["book"] == platform]
        t = et.get(platform)
        for m, r in zip(mine, sq.advise(mine, by_key, ranked, t if isinstance(t, str) and len(t) <= 16 else None, lines)):
            if m["sport"] in lc.SPORTS and lc.contained(m["sport"], m.get("stat")):     # lc-1: a held letter has no rating
                r = dict(r, notes=[{"code": "contained", "text": lc.banner(m["sport"])}] + list(r.get("notes") or []))
            out[m["id"]] = r
    return h.send(200, {"version": sq.VERSION, "legs": [dict(out[l["id"]], id=l["id"]) for l in legs]})


def post_recheck(h, srv, q, member, scratch, name, n):
    d = _read_json(h, srv, n)
    legs = _legs_of(d) if d else None
    idem = (d or {}).get("idem")
    if legs is None or not isinstance(idem, str) or not srv._IDEM_RE.match(idem):
        return h.send(400, {"error": "bad check"})
    if _limited(h, srv, "recheck", member, RECHECK_PER_MIN):
        return None
    auto = d.get("automated", False)
    if not isinstance(auto, bool):
        ids = {leg["id"] for leg in legs}
        if (not isinstance(auto, list) or not auto or len(auto) > len(ids)
                or any(not isinstance(i, str) or i not in ids for i in auto) or len(set(auto)) != len(auto)):
            return h.send(400, {"error": "bad automated leg ids"})
    try:
        res = run_check(srv, member, legs, d.get("entry_types") if isinstance(d.get("entry_types"), dict) else {},
                        allowed=access(h, srv, q), **({"automated": auto} if auto else {}))
    except LookupError:
        return h.send(503, {"error": "check_unavailable"})
    return h.send(200, public_check(res))


def post_book_line(h, srv, q, member, scratch, name, n):
    d=_read_json(h,srv,n)
    legs=_legs_of(d) if d else None
    if not srv.PP_OPEN_LINK or android_member.native(getattr(h, "headers", None)):
        return h.send(404, {'error': 'not found'})
    if not legs or len(legs)!=1 or legs[0]['book']!='underdog':
        return h.send(400,{'error':'Use a checked 2–6 pick entry for PrizePicks.'})
    if _limited(h,srv,'recheck',member,RECHECK_PER_MIN):return None
    l=legs[0]
    allowed = access(h, srv, q)
    now = datetime.now(timezone.utc)
    result = every_track.check(srv, l, now) if allowed is None or allowed.get(l['sport']) else None
    if result is not None and result['ok']:
        pass
    elif l['sport'] == 'soccer' and allowed.get('soccer'):
        result = _adapter('soccer').check_leg(srv, l, 'soccer', now, open_market=True)
    else:
        result = _check_one(srv, l, snapshot(srv) if l['sport']=='cs2' else None, {}, now, allowed)
    if not result.get('ok'):return h.send(409,{'error':'This line changed, started or could not be verified. Refresh it first.'})
    if result.get('_personal'):return h.send(409,{'error':cs2_personal.NO_LINK})
    url=result['_open']['ud'] if '_open' in result else srv.ud_row_link(l['row_id']) if l['sport']=='cs2' else _adapter(l['sport']).entry_link(result['_x'],l['side'])
    if not srv.pplink.ud_link_ok(url):return h.send(409,{'error':'The provider did not supply a verified link for this market.'})
    return h.send(200,{'url':url,'label':'Open in Underdog'})


def _payload(x, leg, res, e):
    """What the member saw, frozen. grade, units and stake_reason are Grader's for scout_side, whatever side the member took. The
    forecast_* fields are the saved forecast itself, beside the board's copy: the same-match cap and display gd-1 can move the
    board's after logging, and a receipt keeps both."""
    rec = record_of(x)
    fc = res["_fc"]
    return {"player": rec["player"]["name"], "team": rec["player"]["team"], "opponent": rec["player"]["opponent"], "matchup": rec["event"]["label"],
            "competition": rec["event"]["competition"], "stat_label": rec["market"]["stat_label"], "period_label": rec["market"]["period_label"],
            "platform_label": rec["offer"]["platform_label"], "scout_side": rec["scout"]["side"], "on_side": leg["side"] == rec["scout"]["side"],
            "displayed_p": leg.get("shown_p") if leg["side"] == rec["scout"]["side"] else None, "grade": rec["scout"]["grade"], "units": rec["scout"]["units"],
            **({"units_model": rec["scout"]["units_model"]} if "units_model" in rec["scout"] else {}),     # ua-1: shown + model stake
            "stake_reason": GA_STAKE_TEXT if res.get("_personal") else rec["scout"]["stake_reason"], "projection": rec["scout"]["projection"], "forecast_p": fc.get("p_pick"), "forecast_at": fc.get("logged_at"),
            # lc-1: while the letter is held the member's receipt keeps no letter or stake (the pick log keeps both)
            "forecast_grade": "LEAN" if rec["scout"].get("letter_held") else fc.get("grade"),
            "forecast_units": 0.0 if rec["scout"].get("letter_held") or rec["scout"].get("ga") else fc.get("units"), "l10": rec["history"]["l10"], "feed_at": rec["offer"]["seen_at"],
            "rules_version": e.get("rules_version"), "entry_type": e.get("entry_type")}


def _own_fields(x, l, r, e):
    """The receipt fields of one checked leg, by its own sport."""
    if l["sport"] == "cs2":
        fc = r["_fc"]
        f = {"sport": "cs2", "row_id": l["row_id"], "offer_rev": offer_rev(x), "side": l["side"], "line": x.get("line"), "line_type": line_type_of(x), "pick_id": fc["pick_id"], "forecast_id": fc["id"],
             "match_slug": _slug_of(x), "match_id": x.get("match_id"), "match_key": event_id(x)[0], "nick": _nick(x), "prop": x.get("prop"), "scope": x.get("scope") or "12", "start_utc": x.get("start"),
             "model_version": x.get("graded_model"), "payload": _payload(x, l, r, e)}
    elif l["sport"] == "lol":
        f = _adapter("lol").receipt_fields(x, l, r, e)
    else:
        f = _adapter(l["sport"]).receipt_fields(x, l, l["sport"], r, e)
    return f


def _frozen(srv, sport, payload, rec):
    """The receipt's numbers as the board shows them (grade_every.receipt). A pick that reads as another line than the standard one is read
    from the board of now, not of a moment ago: its line may have moved since, and a receipt stays as it is written."""
    std_ready(srv, sport)
    out = grade_every.receipt(sport, payload, rec)
    if out is not payload and out.get("std") and not payload.get("std"):
        std_ready(srv, sport, newest=True)
        out = grade_every.receipt(sport, payload, rec)
    return out


def post_track(h, srv, q, member, scratch, name, n):
    d = _read_json(h, srv, n)
    legs = _legs_of(d) if d else None
    idem, key = (d or {}).get("idem"), (d or {}).get("entry_key")
    if legs is None or not isinstance(idem, str) or not srv._IDEM_RE.match(idem) or key not in BOOKS or any(l["book"] != key for l in legs):
        return h.send(400, {"error": "bad track"})
    if _limited(h, srv, "track", member, TRACK_PER_MIN):
        return None
    st = store()
    legs_id = json.dumps([[l["row_id"], l["side"], l["line"]] for l in legs])
    slip_id = "sl-" + hashlib.sha256(f"{member}|{idem}|{legs_id}".encode()).hexdigest()[:20]     # an idem key names one press of these legs
    prev = st.slip_receipts(member, slip_id)
    if prev:                                    # the same press again: the same receipts
        return h.send(200, {"ok": True, "slip_id": slip_id, "receipts": prev})
    et = d.get("entry_type")
    try:
        res = run_check(srv, member, legs, {key: et if isinstance(et, str) else None}, allowed=access(h, srv, q), track=True)
    except LookupError:
        return h.send(503, {"error": "check_unavailable"})
    e = res["entries"].get(key) or {}
    if not e.get("trackable"):
        return h.send(409, dict(public_check(res), ok=False, error="refused"))
    now = wstore.iso()
    receipts = []
    if smoke_ns.active() or _demo(h):            # exclude private demo receipts from public aggregates only
        scratch = True
    elif h.load_test() and name == "Load test":     # audit-1215 #61: a plain load test's rows never reach the public slip record
        scratch = True
    for i, l in enumerate(legs):
        r = res["legs"][l["id"]]
        x = r["_x"]
        if "_every" in r:                                                     # et-1: graded by the every-line layer
            f = every_track.receipt_fields(x, l, r, e)
        elif "_shown" in r:
            f = every_track.esport_fields(lambda: _own_fields(x, l, r, e), l, r, e)
        else:
            f = _own_fields(x, l, r, e)
        # ap-1: the stake the member saw. An et-1 receipt has the shown numbers already: read again they would be reckoned twice
        f["payload"] = _frozen(srv, l["sport"], f["payload"], None if "_every" in r else cs2_personal.own(record_of(x)) if r.get("_personal") else _leg_record(l["sport"], x))
        rid = "rc-" + hashlib.sha256(f"{member}|{key}|{l['row_id']}|{f['line']}|{l['side']}|{f['offer_rev']}".encode()).hexdigest()[:20]
        receipts.append(dict(f, receipt_id=rid, member=member, slip_id=slip_id, leg_no=i, tracked_at=now, platform=key, scratch=scratch))
    slip = {"slip_id": slip_id, "member": member, "tracked_at": now, "platform": key, "entry_type": e.get("entry_type"), "sports": e.get("sports"),
            "rules_version": e.get("rules_version"), "checks": {"checked_at": res["checked_at"], "fails": res["fails"]}, "scratch": scratch}
    out = st.track(slip, receipts)
    if not out["ok"]:
        for l, x in zip(legs, receipts):
            for dup in out["duplicate"]:
                if dup["receipt_id"] == x["receipt_id"]:
                    res["legs"][l["id"]]["problems"].append(_pr(4, "duplicate_tracked" if dup["same"] else "conflict_tracked", "You already tracked this pick."
                                                                if dup["same"] else "You already tracked this prop."))
                    res["legs"][l["id"]]["ok"] = False
        return h.send(409, dict(public_check(res), ok=False, error="refused"))
    return h.send(200, {"ok": True, "slip_id": slip_id, "receipts": out["receipts"]})


def _iso_ok(v):
    """None, or an ISO time string the browser and the server both read (at most 40 characters)."""
    if v is None:
        return True
    if not isinstance(v, str) or len(v) > 40:
        return False
    try:
        datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _studio_times_ok(studio):
    """R1 2026-11-30: a saved batch may carry the server's build time (built_at), each sport's snapshot time (snapshots) and each
    leg's start / lock time (start_utc). Each is optional, so a batch saved before keeps loading; when present it must be a real time."""
    if not _iso_ok(studio.get("built_at")) or not _iso_ok(studio.get("created_at")):
        return False
    snaps = studio.get("snapshots")
    if snaps is not None and (not isinstance(snaps, dict) or len(snaps) > len(SLIP_SPORTS + NEW_SPORTS)
                              or any(not isinstance(k, str) or len(k) > 16 or not _iso_ok(v) for k, v in snaps.items())):
        return False
    return all(isinstance(l, dict) and _iso_ok(l.get("start_utc")) for s in studio["slips"] for l in s["legs"])


def post_state(h, srv, q, member, scratch, name, n):
    if n > 128 * 1024:
        h.rfile.read(n)
        return h.send(413, {"error": "saved batch over 131072 bytes"})
    d = _read_json(h, srv, n)
    if d is None or isinstance(d.get("rev"), bool) or not isinstance(d.get("rev"), int):
        return h.send(400, {"error": "bad state"})
    patch = {}
    for k, kind in (("slip", dict), ("prefs", dict), ("views", list), ("watch", list), ("studio", dict)):
        if k in d:
            if d[k] is not None and (not isinstance(d[k], kind) or not _shallow(d[k])):
                return h.send(400, {"error": f"bad {k}"})
            patch[k] = d[k]
    ordinary = {k: v for k, v in patch.items() if k != "studio"}
    if len(json.dumps(ordinary).encode()) > STATE_MAX:
        return h.send(413, {"error": "saved preferences or draft too large"})
    studio = patch.get("studio")
    if studio is not None:
        slips = studio.get("slips")
        if (studio.get("version") != 1 or not isinstance(slips, list) or len(slips) > 12
                or any(not isinstance(s, dict) or not isinstance(s.get("legs"), list)
                       or not 2 <= len(s["legs"]) <= 8 for s in slips)
                or not _studio_times_ok(studio)):
            return h.send(400, {"error": "bad studio batch"})
    if len(patch.get("watch") or ()) > WATCH_MAX:
        return h.send(400, {"error": f"a watchlist holds {WATCH_MAX} players"})
    if not patch:
        return h.send(400, {"error": "nothing to save"})
    if _limited(h, srv, "state", member, STATE_PER_MIN):
        return None
    out = store().put_state(member, d["rev"], patch)
    if not out["ok"]:
        return h.send(409, dict(out["state"], error="stale"))
    return h.send(200, {"rev": out["rev"]})


def get_genie(h, srv, q, member, scratch, name):
    import workspace_genie
    return h.send(200, {"quota": workspace_genie.quota(data_dir(), member), "suggestions": list(workspace_genie.SUGGESTIONS),
                        **({"intro": workspace_genie.PERSONA_INTRO} if workspace_genie.persona_on() else {})})


def _genie_asks_google(h):
    """True while a typed question of this request could go to Google (genie_ai.py): never for a load test or in the test namespace."""
    import genie_ai
    return genie_ai.active() and not h.load_test() and not smoke_ns.active()


def post_genie(h, srv, q, member, scratch, name, n):
    """One payload-grounded question about one line (workspace_genie). Charged to the member's daily cap only when answered.
    genie_ai may say which topics the question is about and for which side; the words and numbers are workspace_genie's either way.

    A question goes to Google only with this member's saved permission (Apple 5.1.2(i)). While genie_ai is active the answer carries
    "ai_permission": "ask" (not answered yet), "yes" or "no". The page sends "ask_first" with a typed question: with no answer saved it gets
    {"ai_permission": "ask"} alone, free, and shows its panel. The member's choice comes back as "ai_permission": true / false, with the
    question or on its own. A page from before all this sends neither and gets the keyword rules' answer."""
    import genie_ai
    import workspace_genie as genie
    if n > 4096:
        h.rfile.read(n)
        return h.send(413, {"error": "request too large"})
    d = _read_json(h, srv, n)
    if not d:
        return h.send(400, {"error": "body must be a JSON object"})
    question, side, choice = d.get("question"), d.get("side"), d.get("ai_permission")
    if choice is not None and not isinstance(choice, bool):
        return h.send(400, {"error": "ai_permission must be true or false"})
    if choice is not None and question is None:         # the switch in the sheet: the choice alone
        if _limited(h, srv, "genie_ai", member, genie.PER_MIN):
            return None
        try:
            return h.send(200, {"ai_permission": genie_ai.set_permission(data_dir(), member, choice)})
        except genie.sqlite3.Error:
            return h.send(503, {"error": "busy"}, headers={"Retry-After": "2"})
    if not isinstance(question, str) or not question.strip():
        return h.send(400, {"error": "question must be text"})
    if len(question) > genie.QUESTION_MAX:
        return h.send(413, {"error": "question_too_long", "max": genie.QUESTION_MAX})
    if side not in ("over", "under"):
        return h.send(400, {"error": "side must be over or under"})
    if _limited(h, srv, "genie", member, genie.PER_MIN):
        return None
    if choice is not None:
        try:
            genie_ai.set_permission(data_dir(), member, choice)
        except genie.sqlite3.Error:                 # not saved: the keyword rules answer, and the page asks again next time
            pass
    qq = dict(q, sport=d.get("sport") or "cs2", book=d.get("book"), id=d.get("id"))

    def read_line():
        """The line as it is now, or None when the member has had the refusal."""
        got = _line_shared(h, srv, qq)
        if got is None or got[0] != 200:
            h.send(404 if got is None or got[0] == 404 else 503, {"error": "not found" if got is None or got[0] == 404 else "line_unavailable"})
            return None
        doc = json.loads(got[1])
        if _v3_request(h) and qq["sport"] == "cs2":
            import v3_hltv                     # v3 HLTV only (owner 2026-11-20): the answer never states a BO3.gg number
            doc = v3_hltv.scrub(doc)
        rev, read_rev = d.get("revision"), d.get("read_rev")
        current = doc.get("record") or {}
        if ((rev is not None and rev != (current.get("offer") or {}).get("revision")) or
                (read_rev is not None and read_rev != (current.get("scout") or {}).get("read_rev"))):
            h.send(409, {"error": "offer_changed"})
            return None
        return doc

    doc = read_line()
    if doc is None:
        return None
    question, topics = question.strip(), None
    labels = [r.get("label") for r in (doc.get("context") or {}).get("rows") or [] if r.get("label")]
    asks = _genie_asks_google(h)
    allowed = genie_ai.permission(data_dir(), member) if asks else None
    if choice is False and allowed == "yes":        # "Not now" that could not be saved over an older "Allow" still holds for this question
        allowed = "ask"
    ask_first = allowed == "ask" and choice is None and d.get("ask_first") is True
    # Older clients expect only sentences and evidence cards. New sheets explicitly
    # request a conversation, even before they have a previous turn.
    turn = route = None
    if d.get("dialog") is True or isinstance(d.get("context"), dict):
        import genie_dialog
        turn = genie_dialog.Turn(doc, question, side, d.get("context"))
        known = turn.known
    else:
        x = doc.get("record") or {}
        known = genie.sure(question, str((x.get("market") or {}).get("stat_label") or ""), (x.get("offer") or {}).get("line"),
                           str(x.get("sport") or ""), str((x.get("player") or {}).get("opponent") or ""))
        if known:
            topics, side = known[0], known[1] or side
    want_chat = allowed == "yes" and genie_ai.chat_on() and not known and genie_ai.needs_call(question, labels)
    if want_chat or (not known and (allowed == "yes" or ask_first) and genie_ai.needs_call(question, labels)):
        try:
            quota = genie.quota(data_dir(), member)
        except genie.sqlite3.Error:
            return h.send(503, {"error": "busy"}, headers={"Retry-After": "2"})
        if quota["remaining_questions"] <= 0:       # nothing left today: no paid call
            return h.send(429, {"error": "daily_limit_reached", "quota": quota})
        if ask_first:
            return h.send(200, {"ai_permission": "ask"})
    if want_chat or (allowed == "yes" and not known):
        t0 = time.monotonic()
        try:                                        # the permission is read again right before a call: it may just have been taken back
            allow_fn = lambda: genie_ai.permission(data_dir(), member) == "yes" and genie_ai.reserve(data_dir(), member)
            if want_chat:
                ch = genie_ai.chat(question, doc, side, allow=allow_fn)
                route = ch.get("route") if ch else None
            else:
                route = genie_ai.route(question, labels, allow=allow_fn)
        except Exception:                           # noqa: BLE001 - the keyword rules answer
            route = None
        if want_chat:
            # A response written for an earlier number or a newly held line must
            # never outrun the board. The shared lookup does not refresh a feed.
            latest = read_line()
            if latest is None:
                return None
            def basis(card):
                item = card.get("record") or {}
                offer = item.get("offer") or {}
                return (item.get("key"), item.get("scout"), item.get("state"),
                        *(offer.get(k) for k in ("offer_id", "revision", "line", "over", "under")),
                        item.get("history"), card.get("history"), card.get("h2h"))
            if basis(latest) != basis(doc):
                return h.send(409, {"error": "offer_changed"})
        elif time.monotonic() - t0 > 0.25:
            doc = read_line()
            if doc is None:
                return None
    if turn:
        if route == genie_ai.OFF:
            turn.topics, route = [], None
        topics, side = turn.resolve(route)
    elif route == genie_ai.OFF:
        topics = []
    elif route:
        topics, side = route["topics"], route["side"] or side
    rec = doc.get("record") or {}
    sport = qq["sport"]
    # Looking up all attached book rows can load an entire cold comparison.
    # Only a question about lines needs that data, including on older clients.
    resolved = set(topics if topics is not None else genie.topics_of(question))
    if "books" in resolved and (turn or "extra_books" not in doc):
        # This member already has access to this exact card. Keep comparisons
        # on its own current index and fall back if the index is unavailable.
        cards = None
        if turn:
            try:
                cards = genie_dialog.with_card_lines(srv, sport, doc, side)
            except Exception:                   # noqa: BLE001 - the line itself is still readable
                pass
        if cards is not None:
            doc = cards
        else:
            try:
                import workspace_books
                doc["extra_books"] = workspace_books.prop_lines(srv, sport, rec)
            except Exception:                   # noqa: BLE001 - the answer stands on the line's own payload
                doc["extra_books"] = []
    need_board = resolved & _GENIE_BOARD_TOPICS
    if need_board:
        try:
            acc = access(h, srv, q)
            doc["board_context"] = _genie_board_context(srv, sport, rec, turn.board_question if turn else question,
                                                             need_board, {s for s in read_sports() if s == "cs2" or acc.get(s)})
        except Exception:                       # noqa: BLE001 - never break a line answer on board context lookup
            doc["board_context"] = None         # the answer says the board could not be read, free
    out = turn.answer(doc) if turn else genie.answer(doc, question, side, topics)
    if out["matched"]:
        try:
            ok, quota = genie.reserve(data_dir(), member)
        except genie.sqlite3.Error:
            return h.send(503, {"error": "busy"}, headers={"Retry-After": "2"})
        if not ok:
            return h.send(429, {"error": "daily_limit_reached", "quota": quota})
    else:
        quota = genie.quota(data_dir(), member)
    return h.send(200, dict(out, quota=quota, key=rec.get("key"), side=side, **({"ai_permission": allowed} if asks else {})))


_GENIE_BOARD_TOPICS = frozenset(("team", "match", "player_props", "board_top"))


def _genie_board_context(srv, sport, rec, question, need, allowed=None):
    import genie_board
    return genie_board.context(srv, sport, rec, question, need, allowed)


GENIE_ASK_PER_MIN = 30          # setting the board's own filters is no question: apart from the card's ten a minute


def genie_all_on():
    """Launch part "genieall" (ui_v3.LAUNCH): the Genie on the board, in Auto-build, and Google's help on the slip. SCOUT_LAUNCH_OFF=genieall: as before."""
    import ui_v3
    return os.environ.get("SCOUT_GENIE") == "1" and "genieall" in ui_v3.launch_parts().split()


def _typed_names(names, text):
    """Every name the model marked, only when each is words this member typed: a word it wrote or corrected itself is never shown or looked for."""
    def plain(s):
        return " " + " ".join(re.findall(r"[^\W_]+", s.lower())) + " "
    typed = plain(text)
    return all(plain(x["text"]).strip() and plain(x["text"]) in typed for x in names)


def _google_reading(ours, said, text):
    """What Google read, held against what our own rules had already read: {"command", "names", "unknown", "by"}, or None when it is not to be
    used. A value of ours is never dropped or turned round, a name left out stays left out, and a word of ours that no control does stays said."""
    names, unread = said.get("names") or [], said.get("unknown") or []
    mine, new = ours["command"] or {}, dict(said["command"])
    if not _typed_names([*names, *({"text": w} for w in unread)], text):
        return None
    for k, v in mine.items():
        if k not in new:
            new[k] = v
        elif not set(v) <= set(new[k]) if isinstance(v, list) else new[k] != v:
            return None
    if ours["unknown"]:                             # "nba overs, nfl unders": what we could not settle is not settled by a guess
        new = mine

    def words(s):
        return set(re.findall(r"[^\W_]+", s.lower()))
    read = [(words(x["text"]), x) for x in names]
    seen = set().union(*(w for w, _ in read), *(words(w) for w in unread))
    lost = []
    for x in ours["names"]:
        w = words(x["text"])
        same = [n for got, n in read if got & w]
        if x.get("out") and not (same and all(n.get("out") for n in same)):       # "no lakrs" must not quietly become nothing
            return None
        for n in same if x.get("vs") else ():
            n["vs"] = True
        if not w & seen:
            lost.append(x["text"])
    if new == mine:                                 # nothing came of the words we did not know: they are said, not passed over
        unread = [*unread, *lost]
    return {"command": ours["command"] if new is mine else new, "names": names, "unknown": list(dict.fromkeys([*ours["unknown"], *unread])), "by": "google"}


def post_genie_ask(h, srv, q, member, scratch, name, n):
    """What a request typed on the board or in Auto-build asks for (workspace_genie_ask): {"command", "names", "unknown", "by"}. The page sets
    its own controls from it; no line, grade or chance is read or sent here.

    Our own rules read it, always first and free. Only when the page says a name of theirs is on none of its boards ("names_ok": false) can the
    typed words go to Google (genie_ai.choose), with this member's saved permission, asked and saved as in post_genie. A reading by Google takes
    one of the day's questions. With none left, or when Google has nothing for us, the answer is the rules' own."""
    import genie_ai
    import workspace_genie as genie
    import workspace_genie_ask as reader
    if n > 4096:
        h.rfile.read(n)
        return h.send(413, {"error": "request too large"})
    d = _read_json(h, srv, n)
    if not d:
        return h.send(400, {"error": "body must be a JSON object"})
    text, surface, choice = d.get("text"), d.get("surface"), d.get("ai_permission")
    if choice is not None and not isinstance(choice, bool):
        return h.send(400, {"error": "ai_permission must be true or false"})
    if surface not in ("board", "build"):
        return h.send(400, {"error": "surface must be board or build"})
    if not isinstance(text, str) or not text.strip():
        return h.send(400, {"error": "text must be text"})
    if len(text) > genie.QUESTION_MAX:
        return h.send(413, {"error": "question_too_long", "max": genie.QUESTION_MAX})
    if _limited(h, srv, "genie_ask", member, GENIE_ASK_PER_MIN):
        return None
    if choice is not None:
        try:
            genie_ai.set_permission(data_dir(), member, choice)
        except genie.sqlite3.Error:                 # not saved: our rules answer, and the page asks again next time
            pass
    text = text.strip()
    got = reader.read(text, surface)
    out = {"command": got.get("command"), "names": got.get("names") or [], "unknown": got.get("unknown") or [], "by": "rules"}
    if got.get("skipped"):                          # "tonight": understood, and no control does it; the page says so
        out["skipped"] = got["skipped"]
    asks = _genie_asks_google(h)
    allowed = genie_ai.permission(data_dir(), member) if asks else None
    if choice is False and allowed == "yes":        # as in post_genie: a "Not now" that could not be saved still holds for this request
        allowed = "ask"
    # a word we know and no control does ("map 1") stays what it is, whoever reads it: only a word we do not know is worth a question
    unsure = d.get("names_ok") is False and bool(out["names"] or not (out["command"] or out["unknown"]))
    ask_first = allowed == "ask" and choice is None and d.get("ask_first") is True
    if unsure and (allowed == "yes" or ask_first):
        try:
            left = genie.quota(data_dir(), member)["remaining_questions"]
        except genie.sqlite3.Error:
            left = 0
        if left > 0 and ask_first:
            return h.send(200, {"ai_permission": "ask"})
        if left > 0:
            try:                                    # the permission is read again right before a call: it may just have been taken back
                said = genie_ai.choose(text, reader.system_for(surface), lambda doc: reader.from_google(doc, surface),
                                       lambda: genie_ai.permission(data_dir(), member) == "yes" and genie_ai.reserve(data_dir(), member), surface)
                better = _google_reading(out, said, text) if isinstance(said, dict) and said.get("command") else None
                if better and genie.reserve(data_dir(), member)[0]:
                    out = dict(better, **({"skipped": out["skipped"]} if out.get("skipped") else {}))
            except Exception:                       # noqa: BLE001 - what our own rules read stands
                pass
    return h.send(200, dict(out, **({"ai_permission": allowed} if asks else {})))


def _record_for(h, srv, sport, book, rid):
    """The board's current display record for one line, or None (not on the board now, or not this member's sport)."""
    if _sport_q(h, srv, {"sport": sport}) is None:
        return None
    if sport == "cs2":
        snap = snapshot(srv) or {}
        x = (snap.get("index") or {}).get((book, rid))
        facts = (snap.get("research_cards") or {}).get((book, rid))          # a facts-only row: (record, its games, the feed's stamp)
        return record_of(x) if x is not None else facts[0] if facts else None
    if sport in LEAGUES and rid.startswith("i-"):
        return _listed_record(sport, book, rid)
    mod = _adapter(sport)
    snap = mod.snapshot(srv) if sport == "lol" else mod.snapshot(srv, sport)
    if not snap:
        return None
    ix = snap["index"].get((book, rid)) or (snap.get("pending_cards") or snap.get("warming") or {}).get((book, rid))
    if ix is None and sport in ("soccer", "tennis"):
        import workspace_expansion_ladder                                      # a demon's or goblin's own number
        ix = workspace_expansion_ladder.item(snap, book, rid, time.time())
    rec = ix if sport == "dota" else (ix or {}).get("rec")                    # Dota's index holds the record itself
    return rec if rec is None or isinstance(rec, dict) else json.loads(rec)


def _listed_record(sport, book, rid):
    """The record of an NBA / NFL line only the app's newest list has (ids i- and i-v-), by the rules /line opens it by: the list is
    still in date and the game has not locked. Memory only: a report never starts a read of the list."""
    import workspace_ladders
    import workspace_listings
    now, view = time.time(), workspace_listings.LIVE.get(sport)
    if not view or now >= view["stop"]:
        return None
    if workspace_ladders.special(rid):
        view = workspace_ladders.resolve(view, rid, now) if book == workspace_ladders.APP else None
    entry = ((view or {}).get("cards") or {}).get((book, rid))
    if not entry:
        return None
    rec = entry[0] if isinstance(entry[0], dict) else json.loads(entry[0])
    end = workspace_listings._ts(rec["event"].get("lock_utc") or rec["event"].get("start_utc"))
    return rec if now < end else None


def post_report_problem(h, srv, q, member, scratch, name, n):
    """SCOUT_PARITY_REPORT: a member's "Report a problem" on one board line -> data_issues in the workspace store. Rate limited;
    the line must be on the board now. Nothing on the board changes: the owner reviews the rows."""
    if not board_parity.on("report"):              # not reached: handle() registers the route only while the flag is on
        h.rfile.read(n)
        return h.send(403, {"error": "forbidden"})
    if n > 4096:
        h.rfile.read(n)
        return h.send(413, {"error": "request too large"})
    f, err = board_parity.clean_report(_read_json(h, srv, n), read_sports())
    if err:
        return h.send(400, {"error": err})
    if _limited(h, srv, "report", member, board_parity.REPORT_PER_MIN):
        return None
    rec = _record_for(h, srv, f["sport"], f["platform"], f["offer_id"])
    if rec is None:
        return h.send(404, {"error": "This line is no longer on the board."})
    out = board_parity.save_report(store(), member, scratch, f, rec, wstore.iso())
    return h.send(200, {"ok": True, "duplicate": out["duplicate"]})


GET = {"game-books": get_game_books, "me": get_me, "board": get_board, "line": get_line, "mine": get_mine, "results": get_results, "state": get_state, "rules": get_rules,
       "diagnostics": get_diagnostics, "hits": get_hits, "stated": get_stated, "alert-delivery":get_alert_delivery,
       "market-tools":get_market_tools, "grade-review":get_grade_review, "generate": get_generate, "build-games": get_build_games, "ev-slips": get_ev_slips, "auto-slips": get_auto_slips, "market-slips": get_market_slips, "book-board": get_book_board,
       "sport-lines": get_sport_lines, "book-lines": get_book_lines, "pickem-ev": get_pickem_ev, "market-edge": get_market_edge, "card-lines": get_card_lines, "more-props": get_more_props,
       "market-column": get_market_column}
POST = {"recheck": post_recheck, "track": post_track, "card-track": post_card_track, "state": post_state, "alert-delivery":post_alert_delivery,
        "book-line":post_book_line, "slip-advice": post_slip_advice}
FLAGGED_POST = {"report-problem": ("report", post_report_problem)}   # SCOUT_PARITY_REPORT only: off = the unknown-route answer


GENIE = {"GET": get_genie, "POST": post_genie}       # SCOUT_GENIE=1 only: off, "genie" is the unknown-route answer


def get_potd(h, srv, q, member, scratch, name):
    """potd-1 (owner 2026-12-09): the frozen Pick of the Day of every sport this member sees, with the last few and their results.
    Read only: potd.py's background pass chooses, freezes and settles; this answer is one shared body per (sports seen, owner) and
    store generation, rebuilt at most once a minute (700 members cost one build). The owner's copy adds the X text (Copy post)."""
    import potd
    acc = access(h, srv, q)
    sports = tuple(s for s in potd.SPORTS if acc.get(s))
    owner = not _demo(h) and (bool(scratch) or bool(h._sports_owner()))
    key = ("ws_potd", sports, owner, potd.gen())
    st, body = srv.shared(key, lambda: (200, potd.body(sports, owner)), ttl=potd.BODY_TTL)
    return h.send_shared(key, st, body, keep=60)


def get_review_ask(h, srv, q, member, scratch, name):
    """ra-1210 (review_ask.py): this member's one-time review request. Private and small: {"ask": false} or {"ask": true, "kind", ...}.
    A cache hit reads no database; any failure answers {"ask": false}."""
    import review_ask
    return h.send(200, review_ask.answer(h, store, member, scratch))


def post_review_ask(h, srv, q, member, scratch, name, n):
    """ra-1210: the member's card action (shown / dismiss / open), saved server-side in prefs.reviewAsk. Same-origin + paid member."""
    import review_ask
    body = h.rfile.read(n) if n > 0 else b""            # the body is always read: a kept-alive connection stays in step
    if n > review_ask.BODY_MAX:
        return h.send(413, {"error": "request too large"})
    if _limited(h, srv, "review_ask", member, review_ask.POST_PER_MIN):
        return None
    st, out = review_ask.record(h, store, member, scratch, body)
    return h.send(st, out)


REVIEW_ASK = {"GET": get_review_ask, "POST": post_review_ask}   # SCOUT_REVIEW_ASK=1 only: off, "review-ask" is the unknown-route answer


# Admit new write routes only after checking their effects. The regular account, consent, quota and rate
# checks still apply to the private tools below.
_DEMO_PRIVATE_POST = frozenset({"state", "track", "card-track", "recheck", "book-line", "slip-advice", "community-slips",
                                "slip-explain", "genie", "genie-ask", "genie-slip", "research-tickets", "generate-view"})
_DEMO_RESTRICTED_GET = frozenset({"notify", "notify-device", "alert-delivery", "onetime-drafts"})


def _discard_rejected_body(h, name, n):
    # A salary export can be much larger than ordinary API writes. Leave
    # rejected files completely unread and do not reuse that connection.
    if name == "desk":
        h.close_connection = True
    else:
        h.rfile.read(n)


def handle(h, srv, method, path, q, n=0, prefix=None):
    """Every workspace API route, under /preview/workspace/api/ or /api/upgrade/. The caller has already passed that prefix's gate."""
    name = path[len(prefix or srv.WORKSPACE_API):]
    fn = (GET if method == "GET" else POST).get(name)
    if fn is None and method == "GET" and name == "lines":      # cards-1222 (card_ready.py, SCOUT_CARDS_READY): early copies of cards
        import card_ready
        fn = card_ready.get_lines if card_ready.on() else None
    if fn is None and name == "review-ask" and os.environ.get("SCOUT_REVIEW_ASK", "").strip() == "1":
        fn = REVIEW_ASK["GET" if method == "GET" else "POST"]
    if fn is None and name == "notify":              # notify-1227 (notify.py, SCOUT_NOTIFY): off = the unknown-route answer
        import notify
        fn = notify.route(method, name)
    # --- changelog-bell-1220 (bell_feed.py, SCOUT_WB_POLISH): GET bell, POST tour-step; off = the unknown-route answer ---
    if fn is None and name in ("bell", "tour-step") and os.environ.get("SCOUT_WB_POLISH", "").strip() == "1":
        import bell_feed
        fn = bell_feed.route(method, name)
    # --- /changelog-bell-1220 ---
    if fn is None and name == "notify-device":                  # notify-1227 (notify_devices.py, SCOUT_NOTIFY): off = the unknown-route answer
        import notify_devices
        fn = notify_devices.route(method, name)
    if fn is None and name == "genie" and os.environ.get("SCOUT_GENIE") == "1":
        fn = GENIE["GET" if method == "GET" else "POST"]
    if fn is None and method == "POST" and name == "genie-ask" and genie_all_on():      # launch part "genieall": off = the unknown-route answer
        fn = post_genie_ask
    if (fn is None and method == "GET" and name in ("player-research", "player-split", "research-index", "community", "research-games", "market-more")
            and os.environ.get("SCOUT_RESEARCH_1220") != "0" and _v3_request(h)):
        fn = {"player-research": get_player_research, "player-split": get_player_split, "research-index": get_research_index,
              "community": get_community, "research-games": get_research_games, "market-more": get_market_more}[name]
    if fn is None and name == "research-focus" and method == "GET" and _v3_request(h):
        import research_focus
        if research_focus.enabled():
            fn = research_focus.get_focus
    if fn is None and name in ("onetime-room", "onetime-drafts") and _v3_request(h):
        import research_room
        if research_room.enabled():
            fn = {("GET", "onetime-room"): research_room.get_room, ("GET", "onetime-drafts"): research_room.get_drafts,
                  ("POST", "onetime-room"): research_room.post_room}.get((method, name))
    if fn is None and name == "community-slips" and _v3_request(h):
        import community_slips
        if community_slips.enabled():
            fn = community_slips.get_slips if method == "GET" else community_slips.post_slips
    if (fn is None and name == "research-tickets" and method in ("GET", "POST")
            and os.environ.get("SCOUT_RESEARCH_1220") != "0"
            and os.environ.get("SCOUT_RESEARCH_TICKETS") != "0" and _v3_request(h)):
        import team_odds
        if team_odds.on():
            import research_tickets
            fn = research_tickets.get_tickets if method == "GET" else research_tickets.post_tickets
    if fn is None and method == "GET" and name == "board-first" and q.get("sport") and _v3_request(h):
        import board_first
        fn = get_board_first if board_first.on() else None      # board-instant 1222: off, "board-first" is the unknown-route answer
    if fn is None and method == "GET" and name == "player-maps" and _v3_request(h):
        fn = get_player_maps                         # v3 only: off, "player-maps" is the unknown-route answer
    if (fn is None and method == "GET" and name == "player-compare" and _v3_request(h)
            and os.environ.get("SCOUT_CS2_COMPARE") != "0"):
        fn = get_player_compare
    if fn is None and method == "GET" and name == "player-series" and _v3_request(h) and os.environ.get("SCOUT_TWO_MAP_HISTORY") == "1":
        fn = get_player_series                       # tm-1, v3 + flag only: off, "player-series" is the unknown-route answer
    if fn is None and method == "GET" and name == "potd" and os.environ.get("SCOUT_POTD", "").strip() == "1":
        fn = get_potd                                # potd-1 (SCOUT_POTD): off, "potd" is the unknown-route answer
    # [arch-1 line-timeline-1220] SCOUT_ARCHIVE_1220 (on unless "0"): off, "archive" is the unknown-route answer
    if fn is None and method == "GET" and name == "archive":
        import archive_api
        fn = archive_api.get_archive if archive_api.on() else None
    # [/arch-1]
    if fn is None and method == "GET" and name == "desk-prices" and _v3_request(h):
        import ui_v3
        if ui_v3.tools_new_on():
            import workspace_desk_prices
            fn = workspace_desk_prices.get_prices
    if fn is None and method in ("GET", "POST") and name == "desk" and _v3_request(h):
        import ui_v3
        if ui_v3.tools_new_on():
            import workspace_desk
            fn = workspace_desk.get_desk if method == "GET" else workspace_desk.post_desk
    if fn is None and method == "GET" and name == "team-odds" and _v3_request(h):
        import team_odds
        fn = get_team_odds if team_odds.on() else None   # to-1 (SCOUT_TEAM_ODDS): off, "team-odds" is the unknown-route answer
    if fn is None and method == "POST" and name == "generate-view" and _v3_request(h):
        import research_pool
        if research_pool.enabled():
            fn = post_generate_view
    if fn is None and method == "POST" and name in FLAGGED_POST and board_parity.on(FLAGGED_POST[name][0]):
        fn = FLAGGED_POST[name][1]
    if fn is None and method == "GET" and name in ("research", "research-split", "defense-rankings"):
        import research_api                          # research-1220 (RESEARCH_TABS_1220, on unless "0"): off = the unknown route
        fn = research_api.ROUTES[name] if research_api.on() else None

    if fn is None:                                   # distinct-1220 (distinct_api.py, SCOUT_WB_* each on unless "0"): off = the unknown-route answer
        import distinct_api
        fn = distinct_api.route(method, name)
    if fn is None:
        if method == "GET":
            return h.send(404, {"error": "not found"})
        _discard_rejected_body(h, name, n)
        return h.send(403, {"error": "forbidden"})
    if smoke_ns.active() and method == "POST" and fn in (post_alert_delivery, post_report_problem, post_genie, post_genie_ask):
        h.rfile.read(n)                              # smoke-test namespace: never an alert subscription, a report or a genie charge
        return h.send(403, {"error": "not in the test namespace"})
    _ST["srv"] = srv
    member, scratch, who = identity(h, q)
    if not member:
        if method == "POST":
            _discard_rejected_body(h, name, n)
        return h.send(401, {"error": "members_only"})
    # An older browser tab may still have a draft after another tab signed
    # into a different account. The signed-in session alone grants access.
    # This optional consistency check can only refuse a mismatched request.
    if name in ("state", "mine", "track", "card-track", "pick-events", "my-review", "slip-explain", "genie-slip", "community-slips", "team-odds", "desk", "desk-prices"):
        expected = getattr(h, "headers", {}).get("X-Upgrade-Member")
        if expected is not None and expected != member:
            if method == "POST":
                _discard_rejected_body(h, name, n)
            return h.send(409, {"error": "account_changed"}, headers={"Cache-Control": "private, no-store"})
    if _demo(h):
        private = {"Cache-Control": "private, no-store"}
        if method == "GET" and name == "review-ask":
            return h.send(200, {"ask": False}, headers=private)
        if (method == "POST" and name not in _DEMO_PRIVATE_POST) or name in _DEMO_RESTRICTED_GET:
            if method == "POST" and n:
                _discard_rejected_body(h, name, n)
            if method == "POST" and name == "tour-step":
                return h.send(200, {"recorded": False}, headers=private)
            return h.send(403, {"error": "read_only", "message": "Demo access is limited to private research."}, headers=private)
    try:
        if method == "GET":
            if name in ("board", "board-first"):
                __import__("card_ready").board_opened(srv, q.get("sport") or "cs2")      # its most asked-for cards, made while the page draws
            return fn(h, srv, q, member, scratch, who)
        return fn(h, srv, q, member, scratch, who, n)
    except wstore.Busy:
        return h.send(503, {"error": "busy"}, headers={"Retry-After": "2"})


# ---------------------------------------------------------------------------------------------------------------- card warm
# ct-1204 (card speed, SCOUT_CARD_WARM, on unless "0"): the board fills each row's L5/L10 once and keeps it, so the card's shared HLTV
# year (ws_hist, HISTORY_TTL) expired 10 minutes later and the next member to open that card paid the read (1-2.5 s on live). One
# background thread re-reads the year of every CS2 board row before it expires, and the roster-core H2H the card adds (daily cache).
# Same keys, same compute, same TTL as the card's own read: a card shows what it would have shown, sooner. It gives way to members:
# one read at a time, only while 2+ of the 3 history slots are free, a pause between rows. Display caches only - never a grade input.
CARD_WARM_EVERY_S = 60          # how often the pass looks for rows whose year is near expiry
CARD_WARM_AGE_S = 420           # a cached year older than this is re-read (HISTORY_TTL is 600)
CARD_WARM_PAUSE_S = 0.15        # between two reads
CARD_WARM = {"passes": 0, "reads": 0, "skipped_busy": 0, "core": 0, "saved": 0, "closing": 0, "pmaps": 0, "errors": 0, "last_pass_s": None,
             "last_at": None, "rows": 0}
SAVED_WARM_AGE_S = 600          # ct-1204b: a kept saved-forecast copy older than this is read again (SAVED_TTL is 900)


def card_warm_on():
    return os.environ.get("SCOUT_CARD_WARM", "1") != "0"


def _shared_age(srv, key):
    """Seconds since this shared answer was stored, or None when it is not kept (memory only, no compute)."""
    try:
        k = srv.smoke_ns.shared_key(key) if hasattr(srv, "smoke_ns") else key
        with srv._RG:
            hit = srv._RESULTS.get(k)
        return None if not hit else time.time() - hit[0]
    except Exception:
        return None


def _warm_hist(srv, x, seen, cores, sleep):
    """The card's HLTV year for this row (and its roster-core H2H), when missing or older than CARD_WARM_AGE_S. 1 = one read."""
    nick, team, prop, scope = _nick(x), x.get("team_name") or x.get("team"), x.get("prop"), x.get("scope") or "12"
    if not STAT_COL.get(prop):
        return 0
    key = ("ws_hist", _norm(nick), _norm(team), prop, scope)
    if key in seen:
        return 0
    seen.add(key)
    age = _shared_age(srv, key)
    if age is not None and age < CARD_WARM_AGE_S:
        return 0
    if getattr(_HIST_SLOTS, "_value", 3) < 2:         # members are reading: give way
        CARD_WARM["skipped_busy"] += 1
        sleep(1.0)
        return 0
    full = _history(srv, x, full=True, warm_age=CARD_WARM_AGE_S) or {}   # older than the warm age: read again in place
    CARD_WARM["reads"] += 1
    opp = x.get("opp_name") or x.get("opponent")
    ck = (_norm(nick), _norm(team), _norm(opp))
    if full.get("ser") and opp and ck not in cores:
        cores.add(ck)
        try:                                          # the card's team-core block (h2h_core: cached per day) - read once here
            import h2h_core
            h2h_core.team_core(nick, team, opp)
            CARD_WARM["core"] += 1
        except Exception:                             # noqa: BLE001
            pass
    sleep(CARD_WARM_PAUSE_S)
    return 1


_WARM_FC = {}                                         # (book, row id) -> (graded_at, forecast id): the saved row to keep warm


def _warm_saved(srv, x, sleep):
    """ct-1204b: the card's saved forecast parts (ws_saved, by forecast id) for this row. The forecast id comes from the card's own
    forecast_for (its shared 20 s answer) only when the row was regraded since the last pass. 1 = one read."""
    k = (_book(x), str(x.get("id")))
    got = _WARM_FC.get(k)
    if got is None or got[0] != x.get("graded_at"):
        if getattr(_FC_SLOTS, "_value", 8) < 6:
            CARD_WARM["skipped_busy"] += 1
            return 0
        fc = forecast_for(srv, x) or {}
        got = _WARM_FC[k] = (x.get("graded_at"), fc.get("id") if fc.get("state") == "ok" else None)
        sleep(CARD_WARM_PAUSE_S / 3)
    if not got[1]:
        return 0
    age = _shared_age(srv, ("ws_saved", got[1]))
    if age is not None and age < SAVED_WARM_AGE_S:
        return 0
    if getattr(_FC_SLOTS, "_value", 8) < 6:
        CARD_WARM["skipped_busy"] += 1
        return 0
    _saved(srv, {"id": got[1]}, warm_age=SAVED_WARM_AGE_S)
    CARD_WARM["saved"] += 1
    sleep(CARD_WARM_PAUSE_S / 3)
    return 1


def _warm_closing(srv, x, seen, sleep):
    """ct-1204b: the card's closing-line rows (ws_closing, closing_lines.CACHE_TTL) for this row's player / stat / maps / book."""
    if os.environ.get("SCOUT_CLOSING_LINES") != "1" and os.environ.get("SCOUT_LINE_HISTORY") != "1":
        return 0
    try:
        import closing_lines as cl
        args = (cl.norm(_nick(x)), x.get("prop"), str(x.get("scope") or "12"), _book(x), line_type_of(x))
        if args in seen:
            return 0
        seen.add(args)
        warm = max(1, cl.CACHE_TTL - 2 * CARD_WARM_EVERY_S)
        age = _shared_age(srv, ("ws_closing",) + args)
        if age is not None and age < warm:
            return 0
        srv.shared(("ws_closing",) + args, lambda: (200, cl.rows_for(*args), cl.CACHE_TTL), ttl=warm)
        CARD_WARM["closing"] += 1
        sleep(CARD_WARM_PAUSE_S / 3)
        return 1
    except Exception:                                 # noqa: BLE001
        return 0


def _warm_pmaps(srv, x, seen, sleep):
    """ct-1204b: the card's HLTV per-map totals (ws_pmaps, PMAPS_TTL) for this row's player and match, kept fresh. A failed read is
    never kept as an answer (srv.shared keeps a 503 FAIL_KEEP s only, as for a member)."""
    try:
        key, compute = _pmaps_job(x)
        if key in seen:
            return 0
        seen.add(key)
        warm = max(1, PMAPS_TTL - CARD_WARM_EVERY_S)
        age = _shared_age(srv, key)
        if age is not None and age < warm:
            return 0
        import hltv_maps
        if getattr(hltv_maps.SLOTS, "_value", 3) < 2:  # members are reading: give way
            CARD_WARM["skipped_busy"] += 1
            return 0

        def kept():
            out = compute()
            return out if out[0] != 200 else (out[0], out[1], PMAPS_TTL)
        srv.shared(key, kept, ttl=warm)
        CARD_WARM["pmaps"] += 1
        sleep(CARD_WARM_PAUSE_S / 3)
        return 1
    except Exception:                                 # noqa: BLE001
        return 0


def card_warm_pass(srv, now=None, sleep=time.sleep):
    """One pass over the CS2 board's rows: each distinct HLTV year missing or older than CARD_WARM_AGE_S is read again, and (ct-1204b)
    each row's saved forecast parts and closing-line rows. Returns the number of reads. Never raises."""
    t0 = time.time()
    reads = 0
    try:
        snap = snapshot(srv)
        rows = list((snap or {}).get("index", {}).values())
        CARD_WARM["rows"] = len(rows)
        if rows and os.environ.get("SCOUT_LINE_HISTORY") == "1" and os.environ.get("SCOUT_LINE_HISTORY_BACKGROUND", "1") != "0":
            try:
                __import__("workspace_linehist").refresh(background=True)
            except Exception:
                CARD_WARM["errors"] += 1
        live = {(_book(x), str(x.get("id"))) for x in rows}
        for k in [k for k in _WARM_FC if k not in live]:
            _WARM_FC.pop(k, None)
        seen, cores, cseen, pseen = set(), set(), set(), set()
        for x in rows:
            if not card_warm_on():
                break
            for step in (lambda: _warm_hist(srv, x, seen, cores, sleep), lambda: _warm_saved(srv, x, sleep),
                         lambda: _warm_closing(srv, x, cseen, sleep), lambda: _warm_pmaps(srv, x, pseen, sleep)):
                try:
                    reads += step()
                except Exception:                     # noqa: BLE001 - one row never stops the pass
                    CARD_WARM["errors"] += 1
        __import__("card_ready").seed(srv, live)     # cards-1222: every CS2 row's finished copy (its second answer reads HLTV)
    except Exception:                                 # noqa: BLE001 - the next pass tries again
        CARD_WARM["errors"] += 1
    CARD_WARM["passes"] += 1
    CARD_WARM["last_pass_s"] = round(time.time() - t0, 1)
    CARD_WARM["last_at"] = round(time.time(), 1)
    return reads


def card_warm_forever(srv, ready=lambda: True):
    """The card-warm thread (server.board_forever starts it). Waits for the start-up grading, then a pass a minute."""
    while not ready():
        time.sleep(5)
    while True:
        if card_warm_on():
            card_warm_pass(srv)
        time.sleep(CARD_WARM_EVERY_S)


# ab-warm-1210 (SCOUT_AUTOBUILD_WARM, server.DEFAULT_ON; Render "0" = off): the first Auto-build after a deploy took 21-23 s on live
# (smoke_live 2026-12-10 05:30Z / 06:57Z), the next option sets ~0.1 s. Every option set shares the sq-1 band table (ws_slip_cal,
# CAL_TTL), and its build makes three sequential sports-service reads (Results file, soccer + tennis records, up to CALL_TIMEOUT each)
# plus the P1 export and LoL record; the CS2 snapshot, its pool, the EV gate and the builder's imports were cold too. One background
# thread does that same work right after boot (table first; then, once the board has rows, snapshot -> gate -> pool -> one unlogged
# build of the default option set) and then builds the table again AUTOBUILD_WARM_LEAD_S before it expires, so no member pays it.
# Same keys, same compute, same TTLs: a member's slips are the ones the cold path would have built. Memory: the one table (already
# cached for 15 min on every Auto-build) - nothing new is kept. Never a member request; /health and boot never wait for it.
AUTOBUILD_WARM_DELAY_S = 5          # after the server starts listening
AUTOBUILD_WARM_EVERY_S = 30         # how often the refresh pass looks at the table's age
AUTOBUILD_WARM_LEAD_S = 120         # the table is built again this long before it would expire
AUTOBUILD_WARM_BOARD_WAIT_S = 300   # the boot pass waits at most this long for the first CS2 board rows (none: table only)
AUTOBUILD_WARM_POLL_S = 5
AUTOBUILD_WARM = {"boot_done": False, "boot_s": None, "boot_stages": None, "refreshes": 0, "last_refresh_s": None, "last_at": None,
                  "fail_streak": 0, "errors": 0, "tried_at": 0.0}
_WARM_OPTS = {"platform": "prizepicks", "type": "power", "slips": "2", "picks": "2", "sports": "cs2"}   # Auto-build's own defaults


WARM_MORE = ("nba", "nfl", "lol")        # the other sports ticked by default on the page; CS2 is warmed first
WARM_LAST = ("soccer", "tennis")         # ab-lag-0101: asked once at the end of the boot pass
WARM_MORE_WAIT_S = 60                   # ... each asked again for at most this long while its board is not there yet
WARM_YIELD_S = 60                       # a later stage waits at most this long for members' own builds to finish


def autobuild_warm_on():
    return os.environ.get("SCOUT_AUTOBUILD_WARM") == "1"


def autobuild_warm_once(srv, board_wait_s=AUTOBUILD_WARM_BOARD_WAIT_S, sleep=time.sleep):
    """The boot pass -> {stage: seconds}. Each step is the member path's own shared read (nothing is stored under a new key, nothing
    is logged): the table, then - once the CS2 board has rows - its snapshot, the EV gate of that snapshot's model tags, the CS2 pool
    and one unlogged build of the default option set (the builder's imports and EV path)."""
    st, t_all = {}, time.perf_counter()

    def stage(name, fn):
        t = time.perf_counter()
        try:
            return fn()
        finally:
            st[name] = round(st.get(name, 0) + time.perf_counter() - t, 3)
    table = stage("table", lambda: _slip_table(srv))
    snap, waited = stage("snapshot", lambda: snapshot(srv)), 0
    while (snap is None or not snap.get("index")) and waited < board_wait_s:
        sleep(AUTOBUILD_WARM_POLL_S)                  # the feeds' first read after a restart: nothing to pool yet
        waited += AUTOBUILD_WARM_POLL_S
        snap = stage("snapshot", lambda: snapshot(srv))
    if snap is not None and snap.get("index"):
        stage("gate", lambda: _gate(srv))             # after the snapshot: its key is the snapshot's model tags
        stage("pool", lambda: _slip_pool(srv, "cs2", table))
        o, _why = _gen_opts(_WARM_OPTS, {"cs2": True})
        if o is not None:
            _community_note(o, stage("build", lambda: _generate(srv, o, log=False)))
    for sport in WARM_MORE:                           # audit 2026-12-17: the first NBA / NFL build after a deploy took about 8 s
        left = WARM_YIELD_S
        while _GEN_NOW[0] and left > 0:               # members first: one sport at a time, and only while no member's build runs
            sleep(1)
            left -= 1
        asked = 0
        while True:
            try:
                if stage("pool_" + sport, lambda s=sport: _slip_pool(srv, s, table)) is not None:
                    break
            except Exception:                         # noqa: BLE001 - that sport's service is down: asked again below, then left to members
                pass
            if asked >= min(board_wait_s, WARM_MORE_WAIT_S):
                break
            sleep(AUTOBUILD_WARM_POLL_S)              # live 2026-12-17: right after a restart the sport's board is not there yet (None
            asked += AUTOBUILD_WARM_POLL_S            # in 0.0 s), so asking once warmed nothing
    if gen_sports.on():
        stage("pool_newer", lambda: keep_pools(srv, read=True))
    if lag_on():                                      # ab-lag-0101: soccer and tennis were left to the first member after every restart
        for sport in WARM_LAST:
            try:
                stage("pool_" + sport, lambda s=sport: _slip_pool(srv, s, table))
            except Exception:                         # noqa: BLE001 - left to a member's build
                pass
    AUTOBUILD_WARM.update(boot_done=True, boot_s=round(time.perf_counter() - t_all, 3), boot_stages=dict(st, board_wait_s=waited),
                          last_at=round(time.time(), 1))
    reads = " ".join(f"{k} {v:.2f}s" for k, v in (_TABLE_READS.get("times") or {}).items())
    print("autobuild-warm: boot pass " + " ".join(f"{k} {v:.2f}s" for k, v in st.items()) + f" (board wait {waited}s; table reads: {reads};"
          f" failed: {','.join(_TABLE_READS['failed']) or 'none'})", flush=True)
    return st


def autobuild_warm_refresh(srv, now=None):
    """Build the table again AUTOBUILD_WARM_LEAD_S before it expires (srv.shared_refresh: same key / ttl / keep, one build at a time, a
    failure keeps the current table). While a league's read failed with no kept bands (the table then ranks it at the research weight
    for CAL_TTL), sooner: BANDS_RETRY_S, doubling per failed build, never past the lead. Never twice within BANDS_RETRY_S. -> stored?"""
    now = time.time() if now is None else now
    if now - (AUTOBUILD_WARM.get("tried_at") or 0) < BANDS_RETRY_S:
        return False
    after = CAL_TTL - AUTOBUILD_WARM_LEAD_S
    if _TABLE_READS["failed"]:
        after = min(after, BANDS_RETRY_S * 2 ** min(AUTOBUILD_WARM["fail_streak"], 8))
    t = time.perf_counter()

    def compute():
        AUTOBUILD_WARM["tried_at"] = now
        return _slip_table_compute(srv)
    stored = srv.shared_refresh(SLIP_TABLE_KEY, compute, CAL_TTL, after)
    if stored:
        AUTOBUILD_WARM["refreshes"] += 1
        AUTOBUILD_WARM["last_refresh_s"] = round(time.perf_counter() - t, 3)
        AUTOBUILD_WARM["last_at"] = round(time.time(), 1)
        AUTOBUILD_WARM["fail_streak"] = AUTOBUILD_WARM["fail_streak"] + 1 if _TABLE_READS["failed"] else 0
    return stored


def community_keep(srv):
    """community-1223: while somebody reads the Community tab and no remembered Auto-build answer still has an open slip, this thread builds
    Auto-build's default once (community_slips.wants_build: at most every 10 minutes). It gives way to members' own builds. -> built?"""
    import community_slips
    if _GEN_NOW[0] or not community_slips.wants_build():
        return False
    o, _why = _gen_opts(_WARM_OPTS, {"cs2": True})
    if o is None:
        return False
    _community_note(o, _generate(srv, o, log=False))
    return True


def autobuild_warm_forever(srv, sleep=time.sleep):
    """The Auto-build warm thread (server.py __main__): the boot pass once, then the table refresh every AUTOBUILD_WARM_EVERY_S.
    The flag is read on every pass (Render "0": the thread idles, nothing is read)."""
    sleep(AUTOBUILD_WARM_DELAY_S)
    while True:
        if autobuild_warm_on():
            try:
                if not AUTOBUILD_WARM["boot_done"]:
                    autobuild_warm_once(srv, sleep=sleep)
                else:
                    _POOLS_DUE.clear()                # before the look: a board that comes in meanwhile sets it again
                    autobuild_warm_refresh(srv)
                    keep_pools(srv)
                    keep_lag_pools(srv)
                    community_keep(srv)
            except Exception:                         # noqa: BLE001 - the next pass tries again
                AUTOBUILD_WARM["errors"] += 1
                AUTOBUILD_WARM["boot_done"] = True    # a boot pass that raised is not repeated: the refresh keeps the table
                import traceback
                traceback.print_exc()
        if sleep is time.sleep and autobuild_warm_on():
            _POOLS_DUE.wait(AUTOBUILD_WARM_EVERY_S)   # a newer sport's new board ends the rest
        else:
            sleep(AUTOBUILD_WARM_EVERY_S)
