"""Kept copies nobody can use again leave memory (Dec 23, 2026: the site ran out of memory four times in a day).

Most caches of the web process keep one copy per sport and ask "was this made from the board of now?" before they use it. A copy that
fails that question was only replaced when somebody asked again, so a quiet page went on holding an old board: at 18:10Z the live
process held three parsed NBA boards (90 MB each) and old NFL, CFB and soccer boards (50 to 110 MB each) beside the current ones, and
climbed from 1.8 to 2.9 GB in ten minutes.

sweep() drops exactly the copies the cache's own question refuses, once they have been refused for HOLD_S (a request that is using one
keeps its own reference). The next reader makes a new copy, as it would have anyway: no answer changes, nothing is made more often.
Boards are read from what this process already built; a sweep never builds or reads one. SCOUT_SPENT=0 keeps the old copies.

share(): a parsed board repeats itself (one match, one player, one history on dozens of lines). Equal parts become one object: 61 MB of
parsed NBA lines are 25, for 0.1 s of work. The rows read exactly the same; they are read-only for everybody already."""
import marshal
import os
import sys
import time

EVERY_S = 5.0
HOLD_S = 20.0
PARTS = ("event", "player", "market", "state", "history", "point_estimate")
STATS = {"dropped": 0, "by": {}, "last": None, "errors": 0, "waiting": 0}
_SEEN = {}                                       # (store name, key) -> (identity only, when first refused). Never pin an obsolete board here.


def on():
    return os.environ.get("SCOUT_SPENT", "1").strip().lower() not in ("0", "false", "off", "no")


def share(recs):
    """The same rows with equal parts kept once. Only parts are replaced, by an equal one: json.dumps() of the rows is unchanged."""
    if not on() or not isinstance(recs, list):
        return recs
    memo = {}
    same, text = memo.setdefault, marshal.dumps
    try:
        for r in recs:
            if r.__class__ is not dict:
                continue
            for k in PARTS:
                v = r.get(k)
                if v.__class__ is dict or v.__class__ is list:
                    r[k] = same(text(v, 2), v)
            for part in ("offer", "scout"):
                o = r.get(part)
                if o.__class__ is not dict:
                    continue
                for k, v in list(o.items()):
                    c = v.__class__
                    if c is str:
                        o[k] = same(v, v)
                    elif c is dict or c is list:
                        o[k] = same(text(v, 2), v)
    except (TypeError, ValueError):              # a value marshal cannot write: the rows stay as they are from there on
        pass
    return recs


def equal(rows, deep=("scout", "offer"), keys=None):
    """The same for rows of any shape (the sport boards' index): every part that equals an earlier one becomes that one. For rows
    nobody writes to any more: call it after the last change. keys: only these parts."""
    if not on():
        return rows
    memo = {}
    same, text = memo.setdefault, marshal.dumps

    def walk(r, inner):
        for k, v in list(r.items()):
            c = v.__class__
            if keys is not None and inner and k not in keys:
                continue
            if c is str:
                r[k] = same(v, v)
            elif c is dict or c is list:
                if inner and c is dict and k in deep:
                    walk(v, False)
                try:
                    r[k] = same(text(v, 2), v)
                except (TypeError, ValueError):      # a value marshal cannot write stays its own
                    pass
    for r in rows:
        if r.__class__ is dict:
            walk(r, True)
    walk = None                                      # it calls itself: held by nobody else, its table of texts goes at once
    return rows


def _mod(name):
    return sys.modules.get(name)                 # a module nobody imported keeps nothing


def _snap(sport):
    """The newest board this process built of a sport, or None: then nothing of that sport is judged."""
    if sport == "cs2":
        s = getattr(_mod("workspace_api"), "_SNAP", None)
    elif sport in ("lol", "dota"):
        s = getattr(_mod("workspace_" + sport), "_SNAP", None)
    else:
        name = "workspace_sports" if sport in ("nba", "nfl") else "workspace_expansion" if sport in ("soccer", "tennis") else "workspace_newsports"
        s = (getattr(_mod(name), "_SNAP", None) or {}).get(sport)
    return s if isinstance(s, dict) and s.get("body") is not None else None


def _items(store):
    return list(store.items()) if isinstance(store, dict) else []


def _refused(srv, now):
    """(name, store, key, entry) of every copy its own cache would refuse at this moment."""
    wb, cb, api = _mod("workspace_books"), _mod("card_books"), _mod("workspace_api")
    if wb is not None:
        old = set()
        for sport, c in _items(wb._PARSED):
            s = _snap(sport)
            if s is not None and c[0] is not s["body"]:
                old.add(sport)
                yield "parsed", wb._PARSED, sport, c
        # made from one parsed board: good only for that very list
        for name, store in (("card lines", getattr(cb, "_BOARD", None)), ("tools board", getattr(_mod("distinct_api"), "_BOARDS", None)),
                            ("line types", getattr(api, "_LINE_TYPE_CACHE", None))):
            for sport, c in _items(store):
                p = wb._PARSED.get(sport)
                if p is None or p[1] is not c[0] or sport in old:
                    yield name, store, sport, c
        kept = {id(v[2]) for v in list(getattr(srv, "_RESULTS", {}).values()) if len(v) > 2}
        for name, store in (("tab lines", wb._LINES), ("tab rows", wb._BY_ID), ("tab props", wb._BY_PROP)):
            for key, c in _items(store):
                if c[0] is not None and id(c[0]) not in kept:      # that tab's answer has left the shared store: the next one is a new body
                    yield name, store, key, c
    if api is not None:
        for sport, c in _items(api._SLIP_POOL):
            s = _snap(sport)
            if s is not None and not api._pool_matches(c, s, sport):
                yield "slip pool", api._SLIP_POOL, sport, c
        for sport, c in _items(getattr(api, "_LAG", None)):      # the board an earlier pool came from: every reader asks for that very pool first
            if c["hit"] is not api._SLIP_POOL.get(sport):
                yield "last pool", api._LAG, sport, c
    ev = _mod("workspace_ev")
    if ev is not None:
        for name, store, at in (("ev legs", ev._LEGS, 1), ("ev prices", ev._FAIR, 0)):
            for key, c in _items(store):
                if not 0 <= now - c[at] < ev.TTL:
                    yield name, store, key, c
    games = _mod("workspace_game_books")
    if games is not None:
        for key, c in _items(games._PRICED):
            if not 0 <= now - c[1] < games.PRICED_TTL_S:
                yield "game prices", games._PRICED, key, c
    sq = _mod("supplemental_quotes")
    if sq is not None:
        for sport, c in _items(sq.CACHE):
            if now >= c[6] + 60:                 # its first row ended a minute ago: until then the rows still valid go onto the next board
                yield "price rows", sq.CACHE, sport, c
    if cb is not None:
        for sport, c in _items(cb._IDX):
            if not 0 <= now - c[1] <= cb.READY_S:
                yield "card index", cb._IDX, sport, c
        grade = _mod("grade_every")
        for key, c in _items(cb._EXTRA):
            if grade is not None and c[2] != grade.mark(key[0]):
                yield "card books", cb._EXTRA, key, c
        for sport, c in _items(cb._LISTED):      # made with one grade, as those
            if grade is not None and c[0][0][0] != grade.mark(sport):
                yield "period lines", cb._LISTED, sport, c
        for name, store in (("card prices", cb._TAIL), ("tab prices", getattr(_mod("book_tabs"), "_TAIL", None))):
            for sport, c in _items(store):
                q = getattr(sq, "CACHE", {}).get(sport)
                if now - c[2] >= cb.STALE_S and not (q and len(q) > 7 and now < q[6] and q[7] == c[0]):
                    yield name, store, sport, c


def sweep(srv, now=None):
    """Drop what has been refused for HOLD_S. -> how many copies left."""
    now = time.time() if now is None else now
    if not on():
        return 0
    gone, seen = 0, set()
    for name, store, key, c in list(_refused(srv, now)):
        k = (name, key)
        seen.add(k)
        first = _SEEN.get(k)
        # A cache overwrite can retire a whole 100 MB generation before the next sweep.
        # Remember only its id. Every sweep revalidates refusal and exact store identity
        # before a drop, even in the event of an id being reused.
        if first is None or first[0] != id(c):
            _SEEN[k] = (id(c), now)
            continue
        if now - first[1] < HOLD_S or store.get(key) is not c:
            continue
        if name == "tab lines":
            store[key] = (None,) + tuple(c[1:])      # its feed state and read time are still shown; only the page's text leaves
        else:
            store.pop(key, None)
            if name == "slip pool":
                _mod("workspace_api")._SLIP_RESERVE.pop(key, None)
        _SEEN.pop(k, None)
        gone += 1
        STATS["by"][name] = STATS["by"].get(name, 0) + 1
    for k in [k for k in list(_SEEN) if k not in seen]:
        _SEEN.pop(k, None)                       # replaced by its own reader meanwhile
    if gone:
        STATS["dropped"] += gone
        STATS["last"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
    STATS["waiting"] = len(_SEEN)
    return gone


def run_forever(srv):
    while True:
        time.sleep(EVERY_S)
        try:
            sweep(srv)
        except Exception as e:                   # noqa: BLE001 - the old copies stay one round longer
            STATS["errors"] += 1
            print("[spent]", type(e).__name__, str(e)[:160], flush=True)
