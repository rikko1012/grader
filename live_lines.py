"""live-1230 (SCOUT_LIVE_LINES=1; off unless set): an open page gets the rows that changed since the board it holds, in small steps, instead
of waiting one or two minutes for the next whole board.

Between two versions of a board a few of its rows really change; most of the rest only carry a newer read time. So:

  note(sport, body, etag)  a board the web has just finished and keeps ready (workspace_ready.keep, league_ready._keep). One worker thread
                           compares it with the version before and writes ONE step to a small journal, whoever asks later
  answer(...)              GET live?on=nba,cs2           -> the newest version of those boards
                           GET live?board=nba&since=<v>  -> the steps from version <v> to the newest one, or "full"

A version is the board answer's own ETag, so a page that took a step is on a version the ordinary route answers 304 for.

A step only ever leads to the answer the board route itself would send at this moment: the same kept board, found good by the same rule
(_why_not: holds, withdrawn offers, ended prices, age). Anything else is "full", and "full" means nothing happens: the page goes on with
its ordinary timed reads. This module changes no row, letter, chance, stake or time.

What is kept: no board. Per board two 8-byte marks and four short numbers a row (about 300 KB for NBA) and the last steps, compressed,
inside a byte limit; nothing at all of a board no open page has asked about for ASKED_S. A row that changed is sent as the exact bytes of
the new board; rows whose only change is a time travel as "old time -> new time" pairs.

While pages follow a board they read it whole less often, so one reader of our own (_follow) asks for it every FOLLOW_S by the board
route's own function. That is what keeps main's kept boards fresh. No provider is asked from here."""
import collections
import hashlib
import json
import os
import re
import threading
import time
import zlib
from array import array
from bisect import bisect_left

LISTS = ("records", "exchange_rows", "novig_rows", "comparison_rows")     # the row lists of a board answer; everything else is its head
EVERY_S = 15                     # an open page asks this often (the page adds up to a third of its own)
FOLLOW_S = 10.0                  # our own reader looks at a board pages follow this often
ASKED_S = 75.0                   # a board is followed for this long after the last ask
STEPS = 40                       # steps kept per board
YIELD_EVERY, YIELD_S = 250, 0.0005
FULL_SHARE = 0.45                # steps longer than this share of the board: the whole board is the better answer
MOST_ROWS, ROWS_SHARE = 150, 0.06      # a version that changes more rows than this and than this share of them (a regrade) is no step: every open
                                 # card would be read again within seconds. Pages take it at their own timed reads, spread over one or two minutes
BOARD_KB, TOTAL_KB, ANSWERS_KB = 1500, 6000, 3000    # compressed steps per board, of all boards, and finished answers
_L = threading.Lock()            # the state below; held for moments only
_B = {}                          # sport -> _Board
_QUEUE = collections.OrderedDict()                   # sport -> (body, version): the newest answer not compared yet
_WAKE = threading.Event()
_WORKER, _READER = [None], [None]
_ASKED = {}                      # sport -> the last ask of a page
_ANSWERS = collections.OrderedDict()                 # (sport, since, to, coding) -> bytes
_ANSWERS_B = [0]
_MAKE = threading.Lock()
_ZERO = {"versions": 0, "steps": 0, "odd": 0, "big": 0, "dropped": 0, "errors": 0, "same": 0, "delta": 0, "full": 0}
STATS = {**_ZERO, "ms": {}, "last": {}}


def on():
    return os.environ.get("SCOUT_LIVE_LINES") == "1"


def reset():
    with _L:
        for d in (_B, _QUEUE, _ASKED, _ANSWERS):
            d.clear()
        _ANSWERS_B[0] = 0
        STATS.update(_ZERO, ms={}, last={})


def version(etag):
    """A board's version from its ETag, as the server made it or as a proxy passed it on ('W/"...-br"'); None = not one of ours."""
    m = re.search(r"[0-9a-f]{24}", etag or "")
    return m.group(0) if m else None


# ----------------------------------------------------------------------------------------------------------- one board answer, row by row

class Odd(Exception):
    """This answer is not written the way the boards are: no step is made from it (pages read it whole)."""


_NEXT = b'},{"sport":"'
_OFFER = re.compile(rb'"offer":\{"platform":"([^"\\{}]*)"[^{}]*?"offer_id":("[^"]*"|[^,{}"]+),[^{}]*?"seen_at":"([^"\\]*)"')
_EXPIRES = re.compile(rb'"expires_at":"([^"\\]*)"')
_UNTIL, _NUMBER = b',"inventory_until":', re.compile(rb"(\d+(?:\.\d+)?)(?=[,}])")
_BRACE = re.compile(rb"[{}]")
_STAKE, _SCOUT = b',"stake_until":', b'"scout":{'         # grade_every: a board stake's end moves with every read of the board
TIMES = ("seen", "ends", "until", "stake")
_DEC = json.JSONDecoder().raw_decode


def _end(body, i):
    """Where the JSON value starting at byte i ends."""
    for size in (1 << 16, len(body) - i):
        text = body[i:i + size].decode("utf-8", "ignore")
        try:
            j = _DEC(text)[1]
        except ValueError:
            continue
        return i + (j if text.isascii() else len(text[:j].encode("utf-8")))
    raise Odd("row")


def _spans(body, i):
    """[(first byte, end)] of a list's rows and the byte of its "]". i = the byte after "[". A cut that is not plainly one row (two
    rows, the end of the list, a row that starts another way) is measured by the JSON reader itself."""
    out = []
    if body[i:i + 1] == b"]":
        return out, i
    while True:
        k = body.find(_NEXT, i)
        end = None
        if k >= 0:
            end = k + 1
            if (body.count(b'"offer":{', i, end) != 1 or body.count(b"{", i, end) != body.count(b"}", i, end)
                    or body.find(b'}],"', i, end) >= 0):
                end = None
        if end is None:
            if body[i:i + 1] != b"{":
                raise Odd("list")
            end = _end(body, i)
        out.append((i, end))
        c = body[end:end + 1]
        if c == b"]":
            return out, end
        if c != b",":
            raise Odd("list")
        i = end + 1


def plain(body):
    """Dota's board is written with a space after ':' and ',' (its bytes are pinned): the same answer in the form the others have. Only a
    small one: a board is 20 MB elsewhere, and reading that here would cost more than the pages save."""
    if len(body) > 4_000_000 or b'"records": [' not in body[:4096]:
        return body
    return json.dumps(json.loads(body), separators=(",", ":")).encode()


def split(body):
    """(head: the answer with its row lists empty, {list: [(start, end)]})."""
    if not isinstance(body, bytes) or body[:1] != b"{":
        raise Odd("answer")
    head, lists, at, left = [], {}, 0, list(LISTS)
    while left:
        found = [(p, n) for n in left for p in (body.find(b'"' + n.encode() + b'":[', at),) if p >= 0]
        if not found:
            break
        p, name = min(found)
        start = p + len(name) + 4
        spans, end = _spans(body, start)
        head.append(body[at:start])
        lists[name], at = spans, end
        left.remove(name)
    if "records" not in lists:
        raise Odd("records")
    head.append(body[at:])
    head = b"".join(head)
    if len(head) > 200_000:                                  # a list this module does not know: never sent with every step
        raise Odd("head")
    json.loads(head)
    return head, lists


class _Rows:
    """The marks of one list: who each row is, what it says, and the numbers of its four times in the board's own table."""
    __slots__ = ("ids", "marks", *TIMES)

    def __init__(self):
        self.ids, self.marks = array("Q"), array("Q")
        for k in TIMES:
            setattr(self, k, array("I"))

    def size(self):
        return sum(len(a) * a.itemsize for a in (getattr(self, k) for k in self.__slots__))


def _h8(*parts):
    h = hashlib.blake2b(digest_size=8)
    for p in parts:
        h.update(p)
    return int.from_bytes(h.digest(), "big")


def _inside(body, start, k):
    """Byte k belongs to the block that opens first after start itself: not to one inside it, nor to one that comes after it."""
    depth = 0
    for m in _BRACE.finditer(body, start, k):
        depth += 1 if m.group() == b"{" else -1
        if depth == 0:
            return False
    return depth == 1


def marks(body, spans, table):
    """One list's _Rows. table: {time as written: its number} of this board, 0 = the row has none."""
    out, had = _Rows(), {}
    num = lambda v: 0 if v is None else table.setdefault(v, len(table) + 1)              # noqa: E731
    for n, (a, b) in enumerate(spans):
        if n % YIELD_EVERY == YIELD_EVERY - 1:
            time.sleep(YIELD_S)                              # this runs beside members' requests
        m = _OFFER.search(body, a, b)
        if m:
            who, cuts, seen, ends = _h8(m.group(1), b"|", m.group(2)), [m.span(3)], m.group(3), None
            e = _EXPIRES.search(body, m.end(), body.find(b"{", m.end(), b))              # the offer's own, before its sides
            if e:
                cuts.append(e.span(1))
                ends = e.group(1)
        else:
            who, cuts, seen, ends = _h8(body[a:b]), [], None, None
        until = None
        k = body.find(_UNTIL, a, b)
        if k >= 0 and body.count(b"{", a, k) - body.count(b"}", a, k) == 1:              # the row's own, never one inside another block
            u = _NUMBER.match(body, k + len(_UNTIL), b)
            if u:
                until = u.group(1)
                cuts.append(u.span(1))
        stake = None
        k = body.find(_STAKE, a, b)
        s = body.rfind(_SCOUT, a, k) if k >= 0 else -1
        if s >= 0 and body.count(b"{", a, s) - body.count(b"}", a, s) == 1 and _inside(body, s, k):       # the row's own scout block's
            u = _NUMBER.match(body, k + len(_STAKE), b)
            if u:
                stake = u.group(1)
                cuts.append(u.span(1))
        cuts.sort()
        parts, at = [], a
        for x, y in cuts:
            parts.append(body[at:x])
            at = y
        parts.append(body[at:b])
        k = had.get(who, 0)
        had[who] = k + 1
        out.ids.append(who if not k else _h8(b"%d.%d" % (who, k)))           # the same line listed twice: first with first, second with second
        out.marks.append(_h8(*parts))
        out.seen.append(num(seen))
        out.ends.append(num(ends))
        out.until.append(num(until))
        out.stake.append(num(stake))
    return out


def _steady(old_of):
    """New positions whose old positions keep rising (longest such run): these rows stay where they are, the others are put anew."""
    tails, at, back = [], [], {}
    for j, i in enumerate(old_of):
        if i < 0:
            continue
        k = bisect_left(tails, i)
        if k == len(tails):
            tails.append(i)
            at.append(j)
        else:
            tails[k], at[k] = i, j
        back[j] = at[k - 1] if k else None
    keep, j = set(), at[-1] if at else None
    while j is not None:
        keep.add(j)
        j = back[j]
    return keep


def _runs(numbers):
    """[[first, how many]] of rising numbers."""
    out = []
    for n in numbers:
        if out and out[-1][0] + out[-1][1] == n:
            out[-1][1] += 1
        else:
            out.append([n, 1])
    return out


def _times(pairs, name):
    """pairs [(old row, old time, new time)] of one kind -> "old time: new time" for all rows of that time, the rows that differ, and how
    many rows get a new time (_n): a page that finds another number reads the whole board."""
    by = {}
    for _, a, b in pairs:
        by.setdefault(a, collections.Counter())[b] += 1
    to = {a: c.most_common(1)[0][0] for a, c in by.items()}
    out = {name: [[a, b] for a, b in to.items() if a != b], name + "_x": [[i, b] for i, a, b in pairs if to[a] != b]}
    out[name + "_n"] = sum(to[a] != a or a != b for _, a, b in pairs)
    return {k: v for k, v in out.items() if v}


def _list_step(old, was, new, now, body, spans, count):
    """The parts of one list's change, as JSON pieces, or None when nothing changed. old / new: _Rows; was / now: number -> time; count: [rows changed]."""
    at = {who: i for i, who in enumerate(old.ids)}
    old_of = [at.get(who, -1) for who in new.ids]
    del at
    rising, last = True, -1
    for i in old_of:
        if i >= 0:
            if i < last:
                rising = False
                break
            last = i
    keep = None if rising else _steady(old_of)
    stays = {i for i in old_of if i >= 0}
    gone = _runs(i for i in range(len(old.ids)) if i not in stays)
    put, fresh, times = [], [], {k: [] for k in TIMES}
    cols = [(k, getattr(old, k), getattr(new, k)) for k in times]
    for j, i in enumerate(old_of):
        if i < 0 or keep is not None and j not in keep:
            fresh.append(j)                                  # new here, or a row the board now lists in another place
        if i < 0:
            continue
        four = [(k, a[i], b[j]) for k, a, b in cols]
        if old.marks[i] != new.marks[j] or any((a == 0) != (b == 0) for _, a, b in four):
            put.append((i, j))
            continue
        for k, a, b in four:
            if a:
                times[k].append((i, was[a], now[b]))
    moved = {}
    for k, pairs in times.items():
        moved.update(_times(pairs, k))
    if not (gone or put or fresh or moved):
        return None
    row = lambda j: body[spans[j][0]:spans[j][1]]                                        # noqa: E731
    here = lambda j: row(j) if old_of[j] < 0 else b"%d" % old_of[j]                      # noqa: E731 - a moved row is named by its old place
    small = {"n": len(old.ids), "m": len(new.ids)}
    if gone:
        small["gone"] = gone
    small.update(moved)
    count[0] += len(put) + sum(n for _, n in gone) + sum(old_of[j] < 0 for j in fresh)
    out = [json.dumps(small, separators=(",", ":")).encode()[:-1]]
    if put:
        out.append(b',"put":[' + b",".join(b"[%d," % i + row(j) + b"]" for i, j in put) + b"]")
    if fresh:
        runs = []
        for first, n in _runs(fresh):
            runs.append(b"[%d,[" % first + b",".join(here(j) for j in range(first, first + n)) + b"]]")
        out.append(b',"add":[' + b",".join(runs) + b"]")
    out.append(b"}")
    return b"".join(out)


class _Board:
    __slots__ = ("v", "size", "head", "rows", "table", "steps", "bytes", "made", "changed")

    def __init__(self):
        self.v, self.size, self.head, self.rows, self.table, self.made = None, 0, b"", {}, (), 0.0
        self.changed = 0                                     # rows this version changed, put in or took out
        self.steps, self.bytes = collections.deque(), 0      # (from, to, compressed, length)

    def held(self):
        return (self.bytes + 200 * len(self.steps) + len(self.head) + sum(r.size() for r in self.rows.values())
                + sum(len(x or "") + 58 for x in self.table))


def compare(old, body, v):
    """(the next _Board without its journal, the step's JSON bytes or None). old: the _Board before, or None."""
    head, lists = split(body)
    table, rows = {}, {}
    for name, spans in lists.items():
        rows[name] = marks(body, spans, table)
    names = [None] * (len(table) + 1)
    for value, n in table.items():
        names[n] = value.decode("utf-8")
    new = _Board()
    new.v, new.size, new.head, new.rows, new.table = v, len(body), head, rows, tuple(names)
    if old is None or old.v is None:
        return new, None
    parts, empty, count = [], _Rows(), [0]
    for name in LISTS:
        a, b = old.rows.get(name), rows.get(name)
        if not a and not b:
            continue
        got = _list_step(a or empty, old.table, b or empty, new.table, body, lists.get(name) or (), count)
        if got:
            parts.append(b'"%s":' % name.encode() + got)
    new.changed = count[0]
    step = b'{"from":"%s","to":"%s"' % (old.v.encode(), v.encode())
    if head != old.head:
        step += b',"head":' + head
    return new, step + (b',"lists":{' + b",".join(parts) + b"}" if parts else b"") + b"}"


# ----------------------------------------------------------------------------------------------------------------------- the journal

def followed(sport, now=None):
    return (time.time() if now is None else now) - _ASKED.get(sport, 0) < ASKED_S


def note(sport, body, etag):
    """The web has just kept this answer as the board of `sport`. Costs its reader one comparison; nothing at all while no page follows it.
    body may be a call that gives the bytes (a board kept compressed)."""
    try:
        v = version(etag)
        if v is None or not on() or not followed(sport):
            return
        with _L:
            waiting, b = _QUEUE.get(sport), _B.get(sport)
            if v == (waiting[1] if waiting else b.v if b else None):
                return
            if waiting:
                STATS["dropped"] += 1
            _QUEUE[sport] = (body, v)
            if _WORKER[0] is None or not _WORKER[0].is_alive():
                _WORKER[0] = threading.Thread(target=_work, name="live-lines", daemon=True)
                _WORKER[0].start()
        _WAKE.set()
    except Exception:                                        # noqa: BLE001 - never the board's problem
        STATS["errors"] += 1


def _work():
    while True:
        _WAKE.wait()
        with _L:
            if not _QUEUE:
                _WAKE.clear()
                continue
            sport, job = next(iter(_QUEUE.items()))
        try:
            _one(sport, *job)
        except Exception as e:                               # noqa: BLE001 - no step can be made of this version: pages read it whole
            STATS["odd" if isinstance(e, Odd) else "errors"] += 1
            STATS["last"][sport] = type(e).__name__ + " " + str(e)[:60]
            with _L:
                _B.pop(sport, None)
        with _L:
            if _QUEUE.get(sport) is job:
                del _QUEUE[sport]
        job = None


def _one(sport, body, v):
    t0, old = time.perf_counter(), _B.get(sport)
    if old is not None and old.v == v:
        return
    body = plain(body() if callable(body) else body)
    new, step = compare(old, body, v)
    if step is not None:
        STATS["steps"] += 1
        if len(step) > max(262_144, FULL_SHARE * len(body)) or new.changed > max(MOST_ROWS, ROWS_SHARE * sum(len(r.ids) for r in new.rows.values())):
            STATS["big"] += 1
            step = None
    z = zlib.compress(step, 1) if step else None
    with _L:
        new.made = time.time()
        if z is not None:
            new.steps, new.bytes = old.steps, old.bytes + len(z)
            new.steps.append((old.v, v, z, len(step)))
            while new.steps and (len(new.steps) > STEPS or new.bytes > BOARD_KB * 1024):
                new.bytes -= len(new.steps.popleft()[2])
        _B[sport] = new
        over = sum(b.bytes for b in _B.values()) - TOTAL_KB * 1024
        for b in sorted(_B.values(), key=lambda b: b.made):              # the board that changed longest ago gives first
            while over > 0 and b.steps:
                n = len(b.steps.popleft()[2])
                b.bytes, over = b.bytes - n, over - n
        _forget(sport)
    STATS["versions"] += 1
    STATS["ms"][sport] = round((time.perf_counter() - t0) * 1000, 1)
    STATS["last"][sport] = len(step) if step else 0


def _forget(sport):
    """(_L is held) the finished answers that led to an older version of this board."""
    for k in [k for k in _ANSWERS if k[0] == sport]:
        _ANSWERS_B[0] -= len(_ANSWERS.pop(k))


def _kept(srv, sport):
    """The version the board route would send for this sport right now, by its own rule; None = it would not send what it keeps."""
    import league_ready as lr
    import workspace_ready as wr
    now = time.time()
    if sport in wr.SPORTS and wr.on():
        e = wr._READY.get(sport)
        why = wr._why_not(srv, sport, e, now)
        good = e is not None and (why is None or wr._late_ok(e, why, now))
    elif sport in lr.SPORTS and lr.on():
        e = lr._READY.get(sport)
        why = lr._why_not(sport, e, now if e is None else max(now, e["at"]))
        good = e is not None and (why is None or lr._late_ok(sport, e, why, now))
    else:
        return None
    return version(e["etag"]) if good else None


def _chain(b, since):
    """The steps that lead from version `since` to the newest one, or None."""
    at = next((i for i in range(len(b.steps) - 1, -1, -1) if b.steps[i][0] == since), None)
    if at is None:
        return None
    got = [b.steps[i] for i in range(at, len(b.steps))]
    ok = got[-1][1] == b.v and all(x[1] == y[0] for x, y in zip(got, got[1:]))
    return got if ok and sum(x[3] for x in got) <= max(262_144, FULL_SHARE * b.size) else None


def delta(srv, sport, since, coding="br"):
    """(answer bytes, its coding or None). One answer per version a page can hold, made once. "wait": the newest version is not in the
    journal yet, so the page may ask again at its next turn."""
    to = _kept(srv, sport)
    if to and since == to:
        STATS["same"] += 1
        return b'{"v":1,"same":true}', None
    key = (sport, since, to, coding)
    with _L:
        b = _B.get(sport)
        known = bool(to and b is not None and b.v == to)
        steps = _chain(b, since) if known else None
        hit = _ANSWERS.get(key) if steps else None
        if hit is not None:
            _ANSWERS.move_to_end(key)
    if not steps:
        STATS["full"] += 1
        return b'{"v":1,"full":true}' if known else b'{"v":1,"full":true,"wait":true}', None
    STATS["delta"] += 1
    if hit is not None:
        return hit, coding
    with _MAKE:                                              # one at a time: whoever waited finds it made
        with _L:
            hit = _ANSWERS.get(key)
        if hit is not None:
            return hit, coding
        raw = b'{"v":1,"to":"%s","steps":[' % to.encode() + b",".join(zlib.decompress(s[2]) for s in steps) + b"]}"
        out = _pack(raw, coding)
        with _L:
            _ANSWERS[key] = out
            _ANSWERS_B[0] += len(out)
            while _ANSWERS_B[0] > ANSWERS_KB * 1024 and len(_ANSWERS) > 1:
                _ANSWERS_B[0] -= len(_ANSWERS.popitem(last=False)[1])
    return out, coding


def _pack(raw, coding):
    if coding == "br":
        import brotli
        return brotli.compress(raw, quality=4)
    if coding == "gzip":
        import gzip
        return gzip.compress(raw, 4, mtime=0)
    return raw


def state():
    """For /admin/ops and the tests: what is held and what it costs."""
    with _L:
        return {"on": on(), **{k: dict(v) if isinstance(v, dict) else v for k, v in STATS.items()}, "answers": len(_ANSWERS),
                "answers_kb": round(_ANSWERS_B[0] / 1024, 1), "waiting": len(_QUEUE),
                "boards": {k: {"v": b.v, "rows": {n: len(r.ids) for n, r in b.rows.items()}, "steps": len(b.steps),
                               "kb": round(b.held() / 1024, 1), "made": b.made} for k, b in _B.items()}}


# ----------------------------------------------------------------------------------------------------- one reader for the followed boards

def ask(srv, sports, read, now=None):
    """A page follows these boards. read(srv, sport): the board route's own kept answer (workspace_api._live_read)."""
    now = time.time() if now is None else now
    with _L:
        for s in sports:
            _ASKED[s] = now
        if _READER[0] is None or not _READER[0].is_alive():
            _READER[0] = threading.Thread(target=_follow, args=(srv, read), name="live-reader", daemon=True)
            _READER[0].start()


def _follow(srv, read):
    while True:
        t0 = time.time()
        with _L:
            for s in [s for s, t in _ASKED.items() if t0 - t >= ASKED_S]:        # nobody looks at it any more
                del _ASKED[s]
                _B.pop(s, None)
                _QUEUE.pop(s, None)
                _forget(s)
            sports = sorted(_ASKED)
            if not sports or not on():
                _READER[0] = None
                return
        for s in sports:
            try:
                got = read(srv, s)
                if got is not None:                          # the board as it is kept: the first version of a board nobody followed until now
                    note(s, *got)
            except Exception:                                # noqa: BLE001 - busy or no board: the next round looks again
                STATS["errors"] += 1
        time.sleep(max(1.0, FOLLOW_S - (time.time() - t0)))


# ------------------------------------------------------------------------------------------------------------------------- the route

_SINCE = re.compile(r"[0-9a-f]{24}\Z")


def answer(h, srv, q, allowed, read):
    """From memory only: nothing is built or waited for on this request. allowed: the sports this member sees."""
    head = {"Cache-Control": "private, no-store"}
    sport, since = q.get("board"), q.get("since")
    if sport is not None:
        if sport not in allowed:
            return h.send(404, {"error": "not found"})
        ask(srv, (sport,), read)
        if not isinstance(since, str) or not _SINCE.match(since):
            return h.send(200, b'{"v":1,"full":true}', headers=head)
        accept = h.headers.get("Accept-Encoding")
        body, used = delta(srv, sport, since, "br" if srv.accepts_brotli(accept) else "gzip" if srv.accepts_gzip(accept) else "")
        if used:
            head.update({"Content-Encoding": used, "Vary": "Accept-Encoding"})
        return h.send(200, body, "application/json", headers=head)
    want = [s for s in dict.fromkeys(str(q.get("on") or "").split(",")[:24]) if s in allowed]
    if want:
        ask(srv, want, read)
    with _L:
        have = {s: _B[s].v for s in want if s in _B}
    return h.send(200, json.dumps({"v": 1, "every": EVERY_S, "b": have}, separators=(",", ":")).encode(), "application/json", headers=head)
