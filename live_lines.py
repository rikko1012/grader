"""live-1223 (SCOUT_LIVE_LINES, default on; "0" = no route, no page script, every page reads whole boards on a timer as before): a line that
moved is on every open page seconds after this server knows it, without another board download.

A board answer is 20-26 MB of JSON and between two versions 20-90 of its 13,000 rows really change (live, Dec 23); most of the rest only
carry a newer read time. So:

  note(key, body, etag)   a finished board answer, at the moment it is ready (workspace_ready.keep, Handler.send_shared). O(1): one worker
                          thread compares it with the version before and writes ONE step to a small journal, whoever asks later
  stamps(keys)            the version of each board and when each app on it was last read: the few bytes an open page asks for
  delta(key, since)       the steps from the version a page holds to the newest one, or "full" (the page then reads the board as before)

A version is the board answer's own ETag, so a page knows its version from any download it ever made and a patched page is again on a
version the ordinary route answers 304 for.

What is kept: NO board. Per board two 8-byte marks and three short numbers a row (about 300 KB for NBA), and the last steps, compressed,
inside a byte limit. A row that changed is sent as the exact bytes of the new board. Rows whose only change is a time (the app's read
time, a price's, a listing's or a board stake's end) travel as "old time -> new time" pairs, not as rows.

Boards are made when somebody asks. While a page has a board open its stamp read keeps that board made here in the background, through the
same functions a member's read uses (get_board), never more often than those functions' own limits, and only while main's own rules for
optional work leave room (membudget). No provider is asked from here."""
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
EVERY_S = 5                      # an open page asks this often (the page adds its own spread)
PUMP_S = 4.0                     # a board somebody has open is brought at most this often (its own TTL decides if it is built)
ASKED_S = 25.0                   # ... for this long after the last ask
CHECKED_S = 95.0                 # a board not confirmed for this long is not answered from here: the page reads it the ordinary way
LATE_S = 20.0                    # a version the board has left, or a board with older read times, is a slow reader's for this long
FORGET_S = 1200.0                # ... and not kept past this long
STEPS = 60                       # steps kept per board
YIELD_EVERY, YIELD_S = 250, 0.0005
FULL_SHARE = 0.45                # changes larger than this share of the board: the whole board is the better answer
ANSWERS_KB = 3000
_L = threading.Lock()            # the state below; held for moments only
_B = {}                          # key -> _Board
_QUEUE = collections.OrderedDict()                   # key -> (body, version): the newest answer not compared yet
_WAKE = threading.Event()
_WORKER, _PUMP = [None], [None]
_ASKED, _DUE, _TOOK, _MAKING = {}, {}, {}, set()
_ANSWERS = collections.OrderedDict()                 # (key, since, to, coding) -> bytes
_ANSWERS_B = [0]
_MAKE = threading.Lock()
STATS = {"versions": 0, "steps": 0, "odd": 0, "big": 0, "dropped": 0, "late": 0, "errors": 0, "same": 0, "delta": 0, "full": 0, "ms": {}, "pump_ms": {},
         "last": {}}


def on():
    return os.environ.get("SCOUT_LIVE_LINES", "1").strip().lower() not in ("0", "false", "off", "no")


def _limit(name, kb):
    try:
        return max(0, int(os.environ.get(name, kb))) * 1024
    except ValueError:
        return kb * 1024


def board_limit():
    """SCOUT_LIVE_LINES_KB: compressed steps kept per board."""
    return _limit("SCOUT_LIVE_LINES_KB", 1500)


def total_limit():
    """SCOUT_LIVE_LINES_TOTAL_KB: compressed steps kept for all boards together."""
    return _limit("SCOUT_LIVE_LINES_TOTAL_KB", 6000)


def reset():
    with _L:
        for d in (_B, _QUEUE, _ASKED, _DUE, _TOOK, _MAKING, _ANSWERS):
            d.clear()
        _ANSWERS_B[0] = 0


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


def marks(body, spans, table, reads=None):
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
            if reads is not None:
                app = m.group(1)
                if seen > reads.get(app, b""):
                    reads[app] = seen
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


def _list_step(old, was, new, now, body, spans):
    """The parts of one list's change, as JSON pieces, or None when nothing changed. old / new: _Rows; was / now: number -> time."""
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
    __slots__ = ("v", "size", "head", "rows", "table", "reads", "made", "at", "steps", "bytes", "odd", "order", "rules", "past")

    def __init__(self):
        self.v, self.size, self.head, self.rows, self.table, self.reads = None, 0, b"", {}, (), {}
        self.made = self.at = 0.0
        self.steps, self.bytes = collections.deque(), 0      # (from, to, compressed, length)
        self.odd = None                                      # a version no step can be made of: not looked at again
        self.order, self.rules, self.past = 0.0, None, {}    # the newest order told, the holds and switches of v, versions left -> when

    def held(self):
        return (self.bytes + 200 * len(self.steps) + len(self.head) + sum(r.size() for r in self.rows.values())
                + sum(len(x or "") + 58 for x in self.table))


def compare(old, body, v):
    """(the next _Board without its journal, the step's JSON bytes or None). old: the _Board before, or None."""
    head, lists = split(body)
    table, reads, rows = {}, {}, {}
    for name, spans in lists.items():
        rows[name] = marks(body, spans, table, reads)
    names = [None] * (len(table) + 1)
    for value, n in table.items():
        names[n] = value.decode("utf-8")
    new = _Board()
    new.v, new.size, new.head, new.rows, new.table = v, len(body), head, rows, tuple(names)
    new.reads = {a.decode("utf-8"): t.decode("utf-8") for a, t in reads.items()}
    if old is None or old.v is None:
        return new, None
    parts, empty = [], _Rows()
    for name in LISTS:
        a, b = old.rows.get(name), rows.get(name)
        if not a and not b:
            continue
        got = _list_step(a or empty, old.table, b or empty, new.table, body, lists.get(name) or ())
        if got:
            parts.append(b'"%s":' % name.encode() + got)
    step = b'{"from":"%s","to":"%s"' % (old.v.encode(), v.encode())
    if head != old.head:
        step += b',"head":' + head
    return new, step + (b',"lists":{' + b",".join(parts) + b"}" if parts else b"") + b"}"


# ----------------------------------------------------------------------------------------------------------------------- the journal

def _hold(key):
    """publication_watch's own count of the rows it holds on this sport's board now."""
    import league_ready
    try:
        return (league_ready._slot(key.partition(":")[0]) or {}).get("hold_rev", 0)
    except Exception:                                        # noqa: BLE001 - a sport without such a board
        return 0


def _rules(key):
    """The holds and switches of this moment. A version made under others is not vouched for: its grades may be gone."""
    import workspace_ready
    return (*workspace_ready.rules(), _hold(key))


def _known(key, v, now, rules=None):
    """(_L is held) v is the newest version told of this board: it still stands, under these rules."""
    b, waiting = _B.get(key), _QUEUE.get(key)
    if b is None or v not in ((waiting[1],) if waiting else (b.v, b.odd)):
        return False
    b.at = now
    if rules is not None and waiting:
        _QUEUE[key] = (*waiting[:3], rules, waiting[4])
    elif rules is not None:
        b.rules = rules
    return True


def note(key, body, etag, order=None, rules=None):
    """This answer is the board of `key` now. Never costs its reader anything: a known version is one comparison, a new one is left for
    the worker. body may be a call that gives the bytes (a board kept compressed): the worker makes it, once a version.
    Many readers make and send boards side by side and a slow one comes with an older board after a newer one was told; pages would be led
    back to an old line. order (a number that only rises, from whoever keeps one answer per board): anything below the newest one told is
    dropped. Without one, a version the board left less than LATE_S ago is.
    rules: _rules(key) from before this answer was put together."""
    if not on() or not (isinstance(body, bytes) or callable(body)):
        return
    v, now = version(etag), time.time()
    if v is None:
        return
    rules = _rules(key) if rules is None else rules
    with _L:
        b = _B.get(key)
        if b is None:
            b = _B[key] = _Board()
        if order is not None and order < b.order or order is None and now - b.past.get(v, -LATE_S) < LATE_S:
            STATS["late"] += 1
            return
        b.order = max(b.order, order or 0.0)
        if _known(key, v, now, rules):
            return
        waiting = _QUEUE.get(key)
        if waiting:
            STATS["dropped"] += 1
            b.past[waiting[1]] = now
        _QUEUE[key] = (body, v, now, rules, order is None)
        if _WORKER[0] is None or not _WORKER[0].is_alive():
            _WORKER[0] = threading.Thread(target=_work, name="live-lines", daemon=True)
            _WORKER[0].start()
    _WAKE.set()


def _work():
    while True:
        _WAKE.wait()
        with _L:
            if not _QUEUE:
                _WAKE.clear()
                continue
            key, (body, v, at, rules, loose) = next(iter(_QUEUE.items()))
        try:
            _one(key, body() if callable(body) else body, v, at, rules, loose)
        except Exception as e:                               # noqa: BLE001 - pages read the whole board
            STATS["odd" if isinstance(e, Odd) else "errors"] += 1
            STATS["last"][key] = type(e).__name__ + " " + str(e)[:60]
            with _L:                                         # nothing is said about this version: older ones cannot be led to it
                was, _B[key] = _B.get(key), _Board()
                _B[key].odd = v
                if was is not None:
                    _B[key].order, _B[key].past = was.order, was.past
        with _L:
            if _QUEUE.get(key, (None,))[0] is body:
                del _QUEUE[key]
        body = None


def _older(old, new, at):
    """Every app on both boards was read no later on this one, and one of them earlier: a slow reader's board. For LATE_S only: an app whose
    newest line has left looks the same, and then this really is the board."""
    if old is None or old.v is None or at - old.made >= LATE_S:
        return False
    both = [(new.reads[a], old.reads[a]) for a in new.reads if a in old.reads]
    return bool(both) and all(n <= o for n, o in both) and any(n < o for n, o in both)


def _one(key, body, v, at, rules=None, loose=False):
    t0 = time.perf_counter()
    old = _B.get(key)
    body = plain(body)
    new, step = compare(old, body, v)
    if loose and _older(old, new, at):
        STATS["late"] += 1
        with _L:
            old.past[v] = at                                 # not compared again for the next slow reader
        return
    if step is not None:
        STATS["steps"] += 1
        if len(step) > max(262_144, FULL_SHARE * len(body)):
            STATS["big"] += 1
            step = None
    z = zlib.compress(step, 1) if step else None
    with _L:
        old = _B.get(key)
        new.made, new.at, new.rules = at, max(at, old.at if old else 0), rules
        if old is not None:
            new.order, new.past = old.order, {k: t for k, t in old.past.items() if at - t < LATE_S}
            if old.v:
                new.past[old.v] = at
            new.past.pop(v, None)
        if z is not None:
            new.steps, new.bytes = old.steps, old.bytes + len(z)
            new.steps.append((old.v, v, z, len(step)))
            while new.steps and (len(new.steps) > STEPS or new.bytes > board_limit()):
                new.bytes -= len(new.steps.popleft()[2])
        _B[key] = new
        over = sum(b.bytes for b in _B.values()) - total_limit()
        for b in sorted(_B.values(), key=lambda b: b.made):              # the board that changed longest ago gives first
            while over > 0 and b.steps:
                n = len(b.steps.popleft()[2])
                b.bytes, over = b.bytes - n, over - n
        for k in [k for k, b in _B.items() if at - b.at > FORGET_S]:     # nobody has read it for a while
            del _B[k]
        for k in [k for k in _ANSWERS if k[0] == key]:                   # answers to the version before
            _ANSWERS_B[0] -= len(_ANSWERS.pop(k))
    STATS["versions"] += 1
    STATS["ms"][key] = round((time.perf_counter() - t0) * 1000, 1)
    STATS["last"][key] = len(step) if step else 0


def stamps(keys, now=None):
    """{key: {"v": version, "at": when it was made here, "read": {app: the newest read time on it}}} of the boards known here."""
    now, out, rules = time.time() if now is None else now, {}, {k: _rules(k) for k in keys}
    with _L:
        for k in keys:
            b = _B.get(k)
            if b is not None and b.v and now - b.at <= CHECKED_S and b.rules in (None, rules[k]):
                out[k] = {"v": b.v, "at": round(b.made, 1), "read": b.reads}
    return out


def _chain(b, since):
    """The steps that lead from version `since` to the newest one, or None."""
    at = next((i for i in range(len(b.steps) - 1, -1, -1) if b.steps[i][0] == since), None)
    if at is None:
        return None
    got = [b.steps[i] for i in range(at, len(b.steps))]
    ok = got[-1][1] == b.v and all(x[1] == y[0] for x, y in zip(got, got[1:]))
    return got if ok and sum(x[3] for x in got) <= max(262_144, FULL_SHARE * b.size) else None


def age(key):
    """Seconds since this board was last found to stand (the page dates a "nothing changed" by it, not by when it asked)."""
    with _L:
        b = _B.get(key)
        return 0.0 if b is None else max(0.0, time.time() - b.at)


def delta(key, since, coding="br"):
    """(answer bytes, its coding or None). One answer per version a page can hold, made once. "wait": the next version is not known here
    yet (a hold or a switch has just changed, nobody has read the board for a while), so the page may ask again soon."""
    rules = _rules(key)
    with _L:
        b = _B.get(key)
        fresh = b is not None and b.v and time.time() - b.at <= CHECKED_S and b.rules in (None, rules)
        to = b.v if fresh else None
        steps = _chain(b, since) if fresh and since != to else None
        hit = _ANSWERS.get((key, since, to, coding)) if steps else None
        if hit is not None:
            _ANSWERS.move_to_end((key, since, to, coding))
    if to and since == to:
        STATS["same"] += 1
        return b'{"v":1,"same":true,"to":"%s"}' % to.encode(), None
    if not steps:
        STATS["full"] += 1
        return b'{"v":1,"full":true}' if to else b'{"v":1,"full":true,"wait":true}', None
    STATS["delta"] += 1
    if hit is not None:
        return hit, coding
    with _MAKE:                                              # one at a time: whoever waited finds it made
        with _L:
            hit = _ANSWERS.get((key, since, to, coding))
        if hit is not None:
            return hit, coding
        raw = b'{"v":1,"to":"%s","steps":[' % to.encode() + b",".join(zlib.decompress(s[2]) for s in steps) + b"]}"
        out = _pack(raw, coding)
        with _L:
            _ANSWERS[key, since, to, coding] = out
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
                               "kb": round(b.held() / 1024, 1), "made": b.made, "at": b.at} for k, b in _B.items()}}


# ------------------------------------------------------------------------------------------------- boards stay made while pages are open

class _Reader:
    """get_board's reader when nobody waits: it takes the finished answer and notes it, nothing is sent."""
    headers, path = {}, "/api/upgrade/board"

    def __init__(self, srv):
        self.srv = srv

    def _v3_on(self):
        return True

    def _sports_owner(self):
        return True

    def _sports_on(self, path, q=None):
        return True

    def authed(self, token):
        return False

    def send(self, *a, **k):
        return None

    def send_shared(self, key, status, body, ctype="application/json", headers=None, keep=60, made=None):
        if status == 200 and isinstance(body, bytes) and not self.__dict__.pop("no_journal", False):
            srv = self.srv
            etag = made[0] if made else (srv.encoded(key, body, keep) if srv.brotli is None else srv.encoded_br(key, body, ctype, keep))[0]
            tell(board_key(key), body, etag)


def board_key(key):
    """The journal's name of a board answer's shared key: ("ws_board",) is CS2, ("ws_board", sport) any other, ("ws_book_board", sport, book)
    one app's own tab."""
    return "cs2" if len(key) == 1 else key[1] if len(key) == 2 else key[1] + ":" + key[2]


def kept_elsewhere(key):
    """NBA and NFL: workspace_ready.keep tells of each board it keeps, in the order it keeps them. Whoever sends or carries one afterwards
    only says that it still stands (and tells of the first one after a start: the answer of the process before)."""
    import workspace_ready
    if key not in workspace_ready.SPORTS or not workspace_ready.on():
        return False
    with _L:
        b = _B.get(key)
        return key in _QUEUE or b is not None and bool(b.v or b.odd)


def tell(key, body, etag):
    if not kept_elsewhere(key):
        return note(key, body, etag)
    v = version(etag)
    with _L:
        if not _known(key, v, time.time()):
            STATS["late"] += 1


def sent(h, key, body, etag):
    """Handler.send_shared's one line: a board answer that goes out as the v3 pages read it. h.no_journal: this one is no version of the
    board (the listing alone while the first board is made, an answer whose end is not known); pages read the next one whole."""
    try:
        if not h.__dict__.pop("no_journal", False) and on() and h._v3_on():
            tell(board_key(key), body, etag)
    except Exception:                                        # noqa: BLE001 - never the reader's problem
        STATS["errors"] += 1


def ready(h, key, e, text):
    """A finished board that is kept compressed (league_ready's entry e) goes out. text() -> its bytes. True = nobody waits for it."""
    try:
        if on() and h._v3_on():
            note(key, text, e["etag"], order=e.get("at", 0.0), rules=(*e["same"][2:], e.get("hold_rev", 0)) if "same" in e else None)
    except Exception:                                        # noqa: BLE001 - never the reader's problem
        STATS["errors"] += 1
    return isinstance(h, _Reader)


def ask(srv, keys, make):
    """A page has these boards open: they stay made in the background until ASKED_S after the last ask."""
    now = time.time()
    with _L:
        for k in keys:
            _ASKED[k] = now
        if _PUMP[0] is None or not _PUMP[0].is_alive():
            _PUMP[0] = threading.Thread(target=_pump, args=(srv, make), name="live-pump", daemon=True)
            _PUMP[0].start()


def _pump(srv, make):
    while True:
        now, due = time.time(), []
        with _L:
            for k in [k for k, t in _ASKED.items() if now - t > ASKED_S]:
                del _ASKED[k]
            if not _ASKED and not _MAKING:
                _PUMP[0] = None
                return
            for k in sorted(_ASKED, key=lambda k: _DUE.get(k, 0)):
                if k not in _MAKING and now >= _DUE.get(k, 0) and len(_MAKING) < 3:
                    _MAKING.add(k)
                    due.append(k)
        for k in due:
            try:
                threading.Thread(target=_make, args=(srv, make, k), name="live-make", daemon=True).start()
            except BaseException:                            # no thread under load: the next round tries again
                with _L:
                    _MAKING.discard(k)
        time.sleep(0.25)


def _make(srv, make, key):
    t0 = time.perf_counter()
    try:
        make(_Reader(srv), srv, key)
    except Exception:                                        # noqa: BLE001 - the last version stands until CHECKED_S, then pages read whole
        STATS["errors"] += 1
    finally:
        took = time.perf_counter() - t0
        STATS["pump_ms"][key] = round(took * 1000, 1)
        with _L:
            _MAKING.discard(key)
            _TOOK[key] = took
            # it rests three times as long as all boards asked for take together, so they fill about a quarter of one processor - but at most a
            # minute, or a version would outlive CHECKED_S. When a round of them takes more than 20 s (many slow book tabs open at once: 12 of
            # 4 s) the rest no longer grows with it and they take more than that, up to one processor: watch pump_ms
            _DUE[key] = time.time() + max(PUMP_S, min(60.0, 3 * sum(_TOOK.get(k, 0) for k in {key, *_ASKED})))


# ------------------------------------------------------------------------------------------------------------------------- the route

_SINCE = re.compile(r"[0-9a-f]{24}\Z")


def answer(h, srv, q, allowed, make):
    """GET live?on=nba,nfl:novig -> the stamps of those boards; GET live?board=nba&since=<version> -> the changes since then. From
    memory only: nothing is built, parsed or waited for on this request. allowed(board): this member sees it."""
    head = {"Cache-Control": "private, no-store"}
    sport, since = q.get("board"), q.get("since")
    if sport is not None:
        if not allowed(sport):
            return h.send(404, {"error": "not found"})
        ask(srv, (sport,), make)
        if not isinstance(since, str) or not _SINCE.match(since):
            return h.send(200, b'{"v":1,"full":true}', headers=head)
        accept = h.headers.get("Accept-Encoding")
        coding = "br" if srv.accepts_brotli(accept) else "gzip" if srv.accepts_gzip(accept) else ""
        old = age(sport)
        body, used = delta(sport, since, coding)
        head["X-Live-Age"] = f"{old:.1f}"
        if used:
            head.update({"Content-Encoding": used, "Vary": "Accept-Encoding"})
        return h.send(200, body, "application/json", headers=head)
    want = [s for s in dict.fromkeys(str(q.get("on") or "").split(",")[:24]) if allowed(s)]
    if want:
        ask(srv, want, make)
    return h.send(200, json.dumps({"v": 1, "every": EVERY_S, "now": round(time.time(), 1), "b": stamps(want)}, separators=(",", ":")).encode(),
                  "application/json", headers=head)
