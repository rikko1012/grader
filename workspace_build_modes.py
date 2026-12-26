"""The request side of the Auto-build modes (bm-1, SCOUT_BUILD_MODES; the rules live in slip_modes.py): reads a request's mode and its
bounded parameters, the pair table file, a member's own watchlist, and keeps the answers of the modes whose parameters are many.

workspace_api calls in here only from /generate, /build-games and /me, and only while the flag is on. The EV batches, the background
warm pass and the ready-made slips never carry a mode.

Where an answer is kept: corr, soon and mixed have a handful of settings, so they use srv.shared like every other batch. game, around and
watch are as many as games, props and watchlists, so they go to _KEPT instead: at most KEEP answers for GEN_TTL seconds, one computation
per key however many members ask, at most RUNNING at a time. The shared store (boards, cards) therefore never fills with them. A watchlist
is in the key only as a hash of its own players, so two members share an answer only when they watch the same players; the answer, the key
and the log never carry who asked or the list itself."""
import hashlib
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path

import slip_modes as sm
import slip_quality as sq

TABLE_PATH = Path(__file__).resolve().parent / sm.TABLE_NAME
KEEP, RUNNING, WAIT_S = 64, 4, 25
OWN_STORE = ("game", "around", "watch")
_GAME_RE = re.compile(r"^[a-z0-9]{2,8}\|[^|\x00-\x1f]{1,160}$")
_AROUND_RE = re.compile(r"^[a-z0-9]{2,8}\|(prizepicks|underdog)\|[^|\x00-\x1f]{1,200}$")
NO_TABLE = "Correlated slips are not available right now. Use Top picks."


class Busy(Exception):
    """This answer is still being worked out; the member asks again in a moment."""


_LOCK = threading.Lock()
_KEPT = OrderedDict()               # {key: (kept at, status, body)}, oldest first, at most KEEP
_RUN = {}                           # {key: [Event, answer or None]}
_SLOTS = threading.BoundedSemaphore(RUNNING)


def kept(key, compute, ttl, *, wait_s=None):
    """compute() once per key: callers arriving while it runs wait for that answer. A failure is handed to those waiting and not kept."""
    now = time.monotonic()
    with _LOCK:
        hit = _KEPT.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1], hit[2]
        run = _RUN.get(key)
        lead = run is None
        if lead:
            run = _RUN[key] = [threading.Event(), None]
    if not lead:
        if not run[0].wait(WAIT_S if wait_s is None else wait_s) or run[1] is None:
            raise Busy()
        return run[1]
    try:
        if not _SLOTS.acquire(timeout=WAIT_S if wait_s is None else wait_s):
            raise Busy()
        try:
            run[1] = compute()[:2]
        finally:
            _SLOTS.release()
        with _LOCK:
            if run[1][0] == 200:
                _KEPT[key] = (time.monotonic(), *run[1])
                _KEPT.move_to_end(key)
                while len(_KEPT) > KEEP:
                    _KEPT.popitem(last=False)
            else:
                # Share a temporary denial with this flight only. A new
                # request may already have a current board or enough memory.
                _KEPT.pop(key, None)
        return run[1]
    finally:
        with _LOCK:
            _RUN.pop(key, None)
        run[0].set()


def table():
    return sm.load_table(TABLE_PATH)


def features(allowed):
    """/me: the modes the page may show. Correlated and One game need the pair table and an app that takes same-game picks in a sport this
    member sees. pair_sports names them per app, so the page says which app and sports those buttons build from."""
    if not sm.enabled():
        return {}
    mine = tuple(s for s in sq.SPORTS if allowed.get(s))
    by_app = {p: list(got) for p in sq.PLATFORMS if (got := sm.pair_sports(table(), p, mine))}
    return {"build_modes": {"modes": [m for m in sm.MODES if by_app or m not in sm.PAIR_MODES], "pair_sports": by_app, "windows": list(sm.WINDOWS)}}


def watched(state, sports):
    """The member's watched players of these sports ("sport|player key"), from the board's own star (prefs.researchHub.watch)."""
    hub = ((state or {}).get("prefs") or {}).get("researchHub")
    got = hub.get("watch") if isinstance(hub, dict) else None
    return frozenset(x for x in (got if isinstance(got, list) else [])[:sm.WATCH_MAX]
                     if isinstance(x, str) and len(x) <= 160 and x.split("|", 1)[0] in sports and "|" in x)


def asked(q):
    return sm.enabled() and bool(q.get("mode")) and q.get("mode") != "top"


def settings(q, allowed, gen_opts, get_state):
    """A request with a mode -> (options, mode, None) or (None, None, the reason in member words). options: workspace_api._gen_opts' own.
    mode: {"mode", + window | game | around | watch, + table}."""
    m = q.get("mode")
    if m not in sm.MODES:
        return None, None, "Choose one of the build buttons on this page."
    q, mode = dict(q), {"mode": m}
    asked_sports = [s for s in (q.get("sports") or "").split(",") if s]
    if m in sm.PAIR_MODES:
        t = table()
        if t is None:
            return None, None, NO_TABLE
        if q.get("platform") == "prizepicks" and not sm.pair_sports(t, "prizepicks"):
            return None, None, sm.PP_CLOSED
        q["games"], mode["table"] = "spread", t                # the Same match setting keeps its own rule; the options carry the mode's below
        if q.get("mix") == "mixed" and m == "game":
            return None, None, "One game is one sport. Set Sport mix to Any mix."
    if m == "game":
        g = q.get("game") or ""
        if not _GAME_RE.match(g):
            return None, None, "Choose a game first."
        mode["game"] = tuple(g.split("|", 1))
        q["sports"] = mode["game"][0]
    elif m == "around":
        a = q.get("around") or ""
        if not _AROUND_RE.match(a):
            return None, None, "Choose a pick to build around first."
        sport, book, rid = a.split("|", 2)
        mode["around"] = (sport, book, rid)
        if not allowed.get(sport) or sport not in sq.gen_sports():
            return None, None, sm.around_why("sport")
        if book != (q.get("platform") or "prizepicks"):
            return None, None, sm.around_why("platform")
        if sport not in asked_sports:                          # the pick's own sport is always in its batch
            q["sports"] = ",".join(asked_sports + [sport])
    elif m == "soon":
        if q.get("window") not in {str(w) for w in sm.WINDOWS}:
            return None, None, "Choose games starting within 1, 3 or 6 hours."
        mode["window"] = int(q["window"])
    elif m == "mixed":
        if q.get("platform") == "underdog":
            return None, None, "Underdog does not publish mixed-sport entries. Choose PrizePicks under Platform."
        q["mix"] = "mixed"
    o, why = gen_opts(q, allowed)
    if o is None:
        return None, None, why
    if m in sm.PAIR_MODES:
        o["same_match"] = True
    if m == "watch":
        mode["watch"] = watched(get_state(), o["sports"])
    return o, mode, None


def key_of(mode):
    """The mode's part of an answer's key."""
    m = mode["mode"]
    extra = {"window": mode.get("window"), "game": mode.get("game"), "around": mode.get("around"), "table": getattr(mode.get("table"), "stamp", None)}
    if m == "watch":
        extra["watch"] = hashlib.sha256("\n".join(sorted(mode["watch"])).encode()).hexdigest()[:24]
    return ("mode", m) + tuple(extra.get(k) for k in ("window", "game", "around", "table", "watch"))


def public(mode, code=None, other=None):
    """The mode as the answer and the log state it: never the watchlist or the member."""
    out = {"id": mode["mode"]}
    if mode.get("window"):
        out["window"] = mode["window"]
    if mode.get("game"):
        out["game"] = "|".join(mode["game"])
    if mode.get("around"):
        out["around"] = "|".join(mode["around"])
    if "watch" in mode:
        out["watched"] = len(mode["watch"])
    if mode.get("table"):
        out["table"] = mode["table"].version
    if code:
        out["blocked"] = code
    if other:
        out["other_app"] = other                # this app had no linked picks for these sports and the other one does
    return out


def log_fields(mode):
    d = public(mode)
    d.pop("watched", None)
    return d


def wire(s):
    """What a mode adds to one slip of the answer."""
    out = {"mode": s["mode"]}
    if s.get("pairs"):
        out["pairs"] = [{"a": p["a"], "b": p["b"], "text": p["text"]} for p in s["pairs"]]
        out["payout_note"] = s["payout_note"]
    return out


def build(legs, opts, mode, blocked):
    """slip_modes.build for the route. blocked: (code, whether the member's own setting did it) of a build-around pick that is not in
    legs, or None."""
    o = dict(opts, **{k: v for k, v in mode.items() if k != "table"})
    anchor = None
    if mode["mode"] == "around":
        _s, book, rid = mode["around"]
        anchor = next((l for l in legs if l["sport"] == _s and l["book"] == book and l["row_id"] == rid), None)
        if anchor is not None and not sq.line_ok(anchor, opts.get("lines", "all")):
            anchor, blocked = None, ("line_rule", True)
        if anchor is None:
            code, own = blocked or ("gone", False)
            return {"slips": [], "shortage": sm.around_why(code, own), "blocked": code,
                    "search": {"nodes": 0, "exact": True, "node_limit": sq.NODE_LIMIT, "pool_cap": sq.POOL_CAP}}
    return sm.build(legs, o, mode.get("table"), anchor)
