"""review_ask.py - ra-1210: the member app's one-time review request (owner 2026-12-10: "We need more reviews. Prompt everyone who
has won a slip with Prop Grader to leave a review with a direct link. Ship ASAP.").

Who is asked: a signed-in PAID member with no review yet (reviews.db, hidden reviews count as written) and at least one fully settled
tracked slip in workspace.db (slips + receipts + settlements). Scratch / test slips (scratch=1) never count.
  - a WON slip (every leg settled, no miss, at least one hit; push / void legs allowed) is the owner's trigger: kind "won";
  - SCOUT_REVIEW_ASK_ALL (default ON, "0" = winners only): a member whose settled slips did not win gets the same one-time ask with
    neutral words (kind "settled"). Asking only the members expected to be happy would be review gating (FTC Endorsement Guides,
    16 CFR 255, and the consumer-review rule, 16 CFR 465), so the default asks every member with a settled slip.
The ask offers no incentive of any kind and the reviews page keeps every rule of reviews.py (every review posted, good or bad).

How often: once per settled-slip event. Showing it records asked_at (prefs.reviewAsk in workspace member_state, server-side so it
holds on every device); only a slip whose last settlement was recorded after that can ask again, and never the same slip twice. "Not
now" starts a 30-day quiet period ("Leave a review" counts as shown). A member with a review is never asked. Only the newest
SLIPS_SCAN slips are read (pending ones included), so a win older than those is not seen (the newest settled one is).

Cost (700 members at once): every answer first checks the reviewer ids in memory (read once per review write and shared by every
member), so a member with a review answers {"ask": false} at once and one member's review never clears anyone else's cached answer.
Then one answer per member, cached in memory and keyed by the store's in-memory member revisions (receipts / settlements -> rev,
member_state -> state_rev), so a cache hit touches no database. A cold answer reads the member's prefs row and newest SLIPS_SCAN slips
with their legs' latest settlements (slips_member, receipts_slip and the settlements primary key: bounded, never a scan of all
receipts), at most COLD_SLOTS at once. Any error, a busy store or a missing session answers {"ask": false}, uncached. Nothing here
logs, grades, settles or changes a slip.

Switches (server.DEFAULT_ON turns both on in the running server): SCOUT_REVIEW_ASK != "1" -> no script on any member page and the
routes are the unknown-route answer (member pages and APIs are main's bytes); SCOUT_REVIEW_ASK_ALL = "0" -> winners only. The direct
link /reviews#write (web/reviews.js opens the form there) does not follow the switch: it is the owner's link to post anywhere, so a
card rollback never breaks a posted link; /reviews without #write behaves exactly as on main."""
import json
import os
import re
import threading
import time
from collections import OrderedDict
from datetime import datetime, timezone

PREF_KEY = "reviewAsk"                  # workspace_store.SERVER_PREFS: carried over when a page saves its own prefs
COOLDOWN_S = 30 * 86400
SLIPS_SCAN = 50                         # newest non-scratch slips read on a cold answer (pending ones take room in it too)
ASKED_KEEP = 20                         # slip ids remembered as already asked
CACHE_MAX = 8192
CACHE_TTL = 900
COLD_SLOTS = 3                          # cold answers reading the databases at once; the rest answer {ask:false} and ask again later
COLD_WAIT = 1.0
BODY_MAX = 1024
POST_PER_MIN = 20
HREF = "/reviews#write"
FINAL = ("hit", "miss", "push", "void")
ACTIONS = ("shown", "dismiss", "open")
_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
NO = {"ask": False}

_CACHE = OrderedDict()                  # member key -> (signature, answer, expires epoch)
_CACHE_LOCK = threading.Lock()
_COLD = threading.BoundedSemaphore(COLD_SLOTS)
_REVIEWERS = {"v": (None, frozenset())}    # (reviews' write generation + path, reviewer ids), swapped as one value
_REVIEWERS_LOCK = threading.Lock()
STATS = {"hits": 0, "cold": 0, "busy": 0, "errors": 0}


def on():
    return os.environ.get("SCOUT_REVIEW_ASK", "").strip() == "1"


def ask_all():
    return os.environ.get("SCOUT_REVIEW_ASK_ALL", "").strip().lower() not in ("0", "false", "off", "no")


def reset():
    """Tests: forget every cached answer and the reviewer ids."""
    with _CACHE_LOCK:
        _CACHE.clear()
    with _REVIEWERS_LOCK:
        _REVIEWERS["v"] = (None, frozenset())
    for k in STATS:
        STATS[k] = 0


def _ts(s):
    """An ISO time -> epoch seconds (None when missing or unreadable)."""
    if not s:
        return None
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.timestamp()


def _iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------- rules (pure)
def classify(legs, results):
    """A slip's kind from its leg count and each leg's latest settlement result: "won" (all final, no miss, at least one hit),
    "settled" (all final, not won), or None (a leg pending, reopened, or missing)."""
    if not legs or len(results) != legs or any(r not in FINAL for r in results):
        return None
    if "miss" in results:
        return "settled"
    return "won" if "hit" in results else "settled"


def slips_from_rows(rows):
    """Rows of (slip_id, legs, result, recorded_at), one per leg (result None = no settlement; a slip with no receipt has one row with
    result None) -> [{slip_id, kind, settled_at}] for the fully settled slips."""
    by = OrderedDict()
    for slip_id, legs, res, at in rows:
        s = by.setdefault(slip_id, {"legs": legs, "res": [], "at": []})
        s["res"].append(res)
        s["at"].append(_ts(at) or 0.0)
    out = []
    for slip_id, s in by.items():
        kind = classify(s["legs"], s["res"])
        if kind:
            out.append({"slip_id": slip_id, "kind": kind, "settled_at": max(s["at"])})
    return out


def decide(slips, ra, now, all_=True):
    """-> (answer, expires epoch). ra = prefs.reviewAsk: {asked_at, asked: [slip ids], dismissed_at}."""
    ra = ra if isinstance(ra, dict) else {}
    quiet = _ts(ra.get("dismissed_at"))
    if quiet is not None and now - quiet < COOLDOWN_S:
        return dict(NO), min(now + CACHE_TTL, quiet + COOLDOWN_S + 1)
    asked_at = _ts(ra.get("asked_at"))
    asked = {x for x in (ra.get("asked") or []) if isinstance(x, str)}
    fresh = [s for s in slips if s["slip_id"] not in asked and (asked_at is None or s["settled_at"] > asked_at)]
    pool = [s for s in fresh if s["kind"] == "won"] or ([s for s in fresh if s["kind"] == "settled"] if all_ else [])
    if not pool:
        return dict(NO), now + CACHE_TTL
    best = max(pool, key=lambda s: s["settled_at"])
    return {"ask": True, "kind": best["kind"], "slip_id": best["slip_id"], "href": HREF}, now + CACHE_TTL


def updated(ra, action, slip_id, now):
    """The new prefs.reviewAsk after a member action (pure: runs inside the store's writer)."""
    ra = dict(ra) if isinstance(ra, dict) else {}
    asked = [x for x in (ra.get("asked") or []) if isinstance(x, str)]
    if slip_id and slip_id not in asked:
        asked.append(slip_id)
    ra["asked"] = asked[-ASKED_KEEP:]
    ra["asked_at"] = _iso(now)
    if action == "dismiss":                 # "Not now"; pressing "Leave a review" counts as shown (the next settled slip may ask)
        ra["dismissed_at"] = _iso(now)
    return ra


# ---------------------------------------------------------------- reads
def reviewed(user):
    """True when this Whop user has a review (published or hidden). The ids are read once per review write, for every member."""
    import reviews
    key = (reviews.GEN[0], str(reviews.db_path()))
    have, ids = _REVIEWERS["v"]
    if have != key:
        with _REVIEWERS_LOCK:
            have, ids = _REVIEWERS["v"]
            if have != key:
                found = set()
                con = reviews._connect()
                if con is not None:
                    try:
                        found = {r[0] for r in con.execute("SELECT user_id FROM reviews")}
                    finally:
                        con.close()
                ids = frozenset(found)
                _REVIEWERS["v"] = (key, ids)    # one assignment: a reader never sees a new key with the old ids
    return user in ids


SLIPS_SQL = ("SELECT s.slip_id, s.legs, x.result, x.recorded_at FROM "
             "(SELECT slip_id, legs, tracked_at FROM slips WHERE member = ? AND scratch = 0 ORDER BY tracked_at DESC LIMIT ?) s "
             "LEFT JOIN receipts r ON r.slip_id = s.slip_id AND r.member = ? AND r.scratch = 0 "
             "LEFT JOIN settlements x ON x.receipt_id = r.receipt_id AND "
             "x.revision = (SELECT MAX(y.revision) FROM settlements y WHERE y.receipt_id = r.receipt_id) "
             "ORDER BY s.tracked_at DESC")


def read_member(st, member):
    """(settled slips, prefs.reviewAsk) for one member: one read slot, the prefs row and the newest SLIPS_SCAN slips."""
    with st.reader() as con:
        row = con.execute("SELECT prefs FROM member_state WHERE member = ?", (member,)).fetchone()
        rows = [(r[0], r[1], r[2], r[3]) for r in con.execute(SLIPS_SQL, (member, SLIPS_SCAN, member))]
    prefs = {}
    if row is not None and row[0]:
        try:
            prefs = json.loads(row[0])
        except ValueError:
            prefs = {}
    return slips_from_rows(rows), (prefs.get(PREF_KEY) if isinstance(prefs, dict) else None)


def _user(h):
    """The paid member's Whop id (reviews.db's key), or None: a load-test header, the owner token or a local run with sign-in off
    has no member to ask."""
    import reviews
    w = reviews._writer(h)
    return w[0] if w else None


def answer(h, store, member, scratch):
    """The member's ask: {"ask": false} or {"ask": true, "kind": "won" | "settled", "slip_id", "href"}. Never raises."""
    try:
        import reviews
        import smoke_ns
        if not on() or scratch or not member or smoke_ns.active() or not reviews.write_on():
            return dict(NO)
        user = _user(h)
        if not user:
            return dict(NO)
        if reviewed(user):                  # in memory (re-read once per review write, for every member): never asked again
            return dict(NO)
        st = store()
        sig = (st.rev(member), st.state_rev(member), ask_all(), str(st.path))      # another member's review never clears this
        now = time.time()
        with _CACHE_LOCK:
            hit = _CACHE.get(member)
        if hit is not None and hit[0] == sig and hit[2] > now:
            STATS["hits"] += 1
            return dict(hit[1])
        if not _COLD.acquire(timeout=COLD_WAIT):
            STATS["busy"] += 1
            return dict(NO)
        try:
            STATS["cold"] += 1
            slips, ra = read_member(st, member)
        finally:
            _COLD.release()
        ans, exp = decide(slips, ra, now, ask_all())
        with _CACHE_LOCK:
            _CACHE[member] = (sig, ans, exp)
            _CACHE.move_to_end(member)
            while len(_CACHE) > CACHE_MAX:
                _CACHE.popitem(last=False)
        return dict(ans)
    except Exception:                       # a busy store, a locked file, anything: no ask this time (never cached)
        STATS["errors"] += 1
        return dict(NO)


# ---------------------------------------------------------------- write
def record(h, store, member, scratch, body):
    """A member action on the card: {"action": "shown" | "dismiss" | "open", "slip_id"}. -> (status, JSON body)."""
    import reviews
    import smoke_ns
    if scratch or not member or smoke_ns.active():
        return 403, {"error": "forbidden"}
    user = _user(h)
    if not user:
        return 401, {"error": "members_only"}
    if not reviews.same_origin(h):
        return 403, {"error": "cross_origin"}
    try:
        d = json.loads(body.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return 400, {"error": "bad JSON"}
    if not isinstance(d, dict) or d.get("action") not in ACTIONS:
        return 400, {"error": "bad action"}
    slip_id = d.get("slip_id")
    if slip_id is not None and (not isinstance(slip_id, str) or not _ID.match(slip_id)):
        return 400, {"error": "bad slip_id"}
    now = time.time()
    store().merge_pref(member, PREF_KEY, lambda ra: updated(ra, d["action"], slip_id, now))
    with _CACHE_LOCK:
        _CACHE.pop(member, None)
    return 200, {"ok": True}
