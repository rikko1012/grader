"""nowait-1231 (SCOUT_BOARD_NOWAIT_1231, default on; "0" = every read as before): a kept board stays readable while a change is worked in.

Until December 31, 2026 one withdrawn offer, one new hold, one re-read price panel or one ended price made the whole kept answer
unservable AND stopped the build that was to replace it. Readers waited 9 s and were told "board_starting", over and over on a busy board.
Here the running build is left alone, and what changed since an answer was made is taken out of its finished bytes, before every delivery:

  removed   the row itself: withdrawn, moved, missing or changed in a newer publication, held by the self-audit, started, or ended.
  closed    the other rows of that player, and every "A + B" row with him: a grade borrows only between rows of one player, so these may have
            been read from the row that left. The app still offers them, so they stay listed, without letter, side, chance or stake
            (grade_every._without_donor, the form a row has when a price behind its grade has ended). A row that merely ran out of time closes
            nobody else: the grader gave its end to every row that was read from it. Only a pointer to it ("Standard line") leaves.

What was taken out of an answer never comes back into it: `gone` only grows, whatever a later publication says. The line returns with the
next complete build, which reads the publications itself. An answer is refused whole, as before, when a switch or the forecast changed,
when its board is older than workspace_ready.BOARD_S, when a proof ended that belongs to no row here, or when most of it would be cut.

No number is worked out here, no clock is moved, nothing is asked. The rows are read from the answer's own bytes once, by the pass that made it; one
cut copy per answer and change is made by one reader and shared by all. The copy dies with its answer."""
import json
import math
import os
import re
import threading
import time

EARLY_S = 0.5            # a clock is over this long before its time (it is written in rounded seconds)
AHEAD_S = 5.0            # rows that end within this time leave together: one copy, not one a second
WAIT_S = 6.0             # a reader waits at most this long for the copy another one is making
MOST = 0.75              # more than this share of the rows cut: a member is better served by the next complete board
ROWS = ("records", "exchange_rows", "novig_rows", "comparison_rows")
TAIL = ROWS[2:]
STATS = {"whole": 0, "cut": 0, "made": 0, "tables": 0, "refused": {}, "removed": 0, "closed": 0, "last_ms": None, "table_ms": None, "errors": 0}
_COUNT = threading.Lock()
OFF_S, _OFF = 600.0, {}


def on(sport=None):
    """`sport`: not while its boards cannot be read row by row (failed). Then every step is the one of before, as with the switch off."""
    if sport is not None and time.monotonic() < _OFF.get(sport, -math.inf):
        return False
    return os.environ.get("SCOUT_BOARD_NOWAIT_1231", "1").strip().lower() not in ("0", "false", "off", "no")


def failed(sport):
    """A finished board of this sport could not be read: the rules of before for OFF_S, for the builds as well."""
    STATS["errors"] += 1
    _OFF[sport] = time.monotonic() + OFF_S


def _refuse(why):
    with _COUNT:
        STATS["refused"][why] = STATS["refused"].get(why, 0) + 1
    return None


# ------------------------------------------------------------------------------------------------------- the rows of a finished answer

def _end(rec, at):
    """The first clock of this printed row that was still ahead when the answer was made."""
    import grade_every as ge
    from market_column import _stamp
    end, s = ge._poll_horizon(rec, at, math.inf), rec.get("scout") or {}
    values = [rec.get("expires_at"), rec.get("inventory_until"), rec.get("history_until"), s.get("donor_until"), s.get("exchange_until"),
              s.get("alternate_until"), (rec.get("pair_form") or {}).get("valid_until")]
    if s.get("stake_basis") != "board":
        values.append(s.get("stake_until"))
    for v in values:
        if v is not None:
            v = v if type(v) in (int, float) else _stamp(v) or at        # a clock nobody can read: it is over
            if at <= v < end and (v > at or v == at):
                end = v
    return end


class Table:
    """Where every row of an answer lies, whose it is and when it first ends. Positions and shared strings, never a record."""

    def __init__(self, sport, body, at, reads=None):
        import grade_every as ge
        text = body.decode("ascii")                          # one byte per character. Anything else is not our own encoder's: no table
        value, space, self.sport, self.size = json.JSONDecoder().raw_decode, json.decoder.WHITESPACE.match, sport, len(body)

        def past(i, chars):
            i = space(text, i).end()
            if text[i] not in chars:
                raise ValueError("not a board")
            return i
        self.fields, self.key, self.span, self.end, self.who, self.prop, self.read = [], [], [], [], [], [], []
        self.priced, self.where, self.up = set(), {}, {}
        people, self.names = {}, []
        i = past(past(0, "{") + 1, '"}')
        while text[i] != "}":
            a = i
            name, i = value(text, i)
            i = space(text, past(i, ":") + 1).end()
            if name not in ROWS:
                _, i = value(text, i)
                self.fields.append((name, a, i, None))
            else:
                i, first = space(text, past(i, "[") + 1).end(), len(self.key)
                while text[i] != "]":
                    rec, j = value(text, i)
                    o, p, m, s = rec.get("offer") or {}, rec.get("player") or {}, rec.get("market") or {}, rec.get("scout") or {}
                    n, key = len(self.key), (str(o.get("platform")), str(o.get("offer_id")))
                    person = str(p.get("name") or ""), str(p.get("key") or ""), str(p.get("id") or "")
                    who = people.get(person)
                    if who is None:
                        who = people[person] = len(self.names)
                        self.names.append(self._person(ge, person, who))
                    self.key.append(key)
                    self.where.setdefault(key, []).append(n)
                    self.span.append((i, j))
                    self.end.append(_end(rec, at))
                    self.who.append(who)
                    self.prop.append((who, m.get("stat"), m.get("period")))
                    self.read.append(reads.get(ge.prop_key(rec), math.inf) if reads else math.inf)
                    if s.get("listing_price"):
                        self.priced.add(n)
                    i = past(j, ",]")
                    if text[i] == ",":
                        i = space(text, i + 1).end()
                i += 1
                self.fields.append((name, a, i, (first, len(self.key))))
            i = past(i, ",}")
            if text[i] == ",":
                i = past(i + 1, '"')
        if text[i + 1:].strip():
            raise ValueError("not a board")
        self.names = [frozenset(self._find(x) for x in tokens) for tokens in self.names]
        self.ends = sorted({x for x in (*self.end, *(reads or {}).values()) if x < math.inf})

    def _find(self, x):
        up = self.up
        up.setdefault(x, x)
        while up[x] != x:
            up[x] = up[up[x]]
            x = up[x]
        return x

    def _person(self, ge, person, n):
        """Every spelling, key and id of one player is one player. A pair is tied to both of its players and never makes them one."""
        name, key, pid = person
        parts = [("n", x) for part in name.split(" + ") if (x := ge._name(self.sport, part))]
        own = [("k", key)] * bool(key) + [("i", pid)] * bool(pid)
        if len(parts) > 1:
            return parts + own
        own = parts + own or [("u", n)]
        for x in own[1:]:
            self.up[self._find(own[0])] = self._find(x)
        return own

    def called(self, name):
        import grade_every as ge
        return {self._find(("n", x)) for part in str(name or "").split(" + ") if (x := ge._name(self.sport, part)) and ("n", x) in self.up}

    def explains(self, clock):
        """Does a row of this answer end at that moment? (A league's answer lives a second at least, a price age is counted in whole ones.)"""
        from bisect import bisect_left
        i = bisect_left(self.ends, clock - 1.5)
        return i < len(self.ends) and self.ends[i] <= clock + 1.5


# ------------------------------------------------------------------------------------------------- what changed since an answer was made

def _facts(x):
    """What one index row of a primary NBA / NFL board says about the offer itself: another value = this row is not that offer any more."""
    return (x.get("l"), tuple(map(bool, x.get("o") or ())), x.get("start"), x.get("lock_utc"), bool(x.get("started")), x.get("gen_hold"),
            x.get("wh"), x.get("av"), x.get("name"))


_LINE = re.compile(rb'"line":(-?[0-9.eE+]+)')


def _line_of(card):
    m = _LINE.search(card[0], max(0, card[0].find(b'"offer":{')))
    return m and m[1]


class Board:
    """One kept answer: what it was made from, and what has left it since."""

    def __init__(self, sport, at, held, audit, panel=None):
        self.sport, self.at, self.held, self.audit, self.panel = sport, at, held, audit, panel
        self.first, self.tail_until = math.inf, None         # the first clock of the answer; the price-only rows' own
        self.clocks, self.reads = (), {}                     # [(end, never a second later)] of the whole answer; {prop: end of what its grade was read from}
        self.look_at = self.table = self.copy = None
        self.gone, self.names, self.repriced, self.no_tail = frozenset(), frozenset(), False, False   # replaced, never changed in place
        self.serial = self.clean = 0                         # clean: the change at which the answer itself was found to hold until `first`
        self.dead = None                                     # why nothing of this answer can be sent any more
        self.lock, self.looking = threading.Lock(), threading.Lock()

    def left(self, keys=(), names=()):
        """These offers left. `names`: their players, whose other rows are closed also where the row itself was not printed."""
        new = {(str(a), str(b)) for a, b in keys} - self.gone
        calls = {n for n in names if n} - self.names
        if new or calls:
            self.gone |= new
            self.names |= calls
            self.changed()

    def changed(self):
        self.serial += 1


class Major(Board):
    """NBA / NFL: a primary board and the apps' newest list laid over it."""

    def __init__(self, sport, at, held, audit, panel, snap, listing, basis):
        super().__init__(sport, at, held, audit, panel)
        import workspace_listings as wl
        import workspace_sports as ws
        index, view = snap.get("index") or {}, listing or {}
        self.gen, self.index, self.omitted = snap["gen"], id(snap.get("index")), basis.omitted if basis else frozenset()
        self.list_at = view.get("at") or 0
        self.ids = {k: _facts(x) for k, x in index.items()}
        # Lines an app took down before this board was made: listed again since then, by the app or by the board itself?
        self.back, again = {}, view.get("again") or {}
        for k in list(_GONE.get(sport) or ()):
            seen = wl._seen(index[k]["rec"]) if "rec" in index.get(k, ()) else None
            self.back[k] = max(seen[2] if seen else 0, (again.get(k) or -1) + .5)
        # a line only the app's list has: the id it gets once the primary board has it too, and its number
        prefix = {"prizepicks": "pp:", "underdog": "ud:"}
        self.listed = {k: ((k[0], ws.row_id_of(k[0], prefix.get(k[0], "") + str(c[2]))), _line_of(c))
                       for k, c in (view.get("cards") or {}).items() if len(c) > 2}
        self.leads = frozenset(view.get("ladder_cards") or ())

    def look(self, now, same):
        """Compare with the publications of this moment. Dictionary reads only, once per publication."""
        import self_audit
        import workspace_listings as wl
        import workspace_sports as ws
        snap, view = ws._SNAP.get(self.sport) or {}, wl.LIVE.get(self.sport)
        mark = snap.get("gen"), id(snap.get("index")), view and (id(view), view.get("at")), same[-1], same[2][-1]
        if mark == self.look_at:
            return
        with self.looking:
            if mark == self.look_at:
                return
            index, keys = snap.get("index") or {}, set()
            if (snap.get("gen") or 0) > self.gen and id(index) != self.index:
                for k, was in self.ids.items():
                    x = index.get(k)
                    if x is None or _facts(x) != was:
                        keys.add(k)
            if view and wl.enabled() and 0 <= now - view.get("at", 0) < wl.NOW_S:
                _took_down(self.sport, view, snap, now)
                if view["at"] > self.list_at:
                    cards, ladders = view.get("cards") or {}, view.get("ladders") or {}
                    for k, (base, line) in self.listed.items():
                        card = cards.get(k)
                        if card is not None and _line_of(card) == line:
                            continue
                        x = index.get(base) if card is None else None
                        if x is None or x.get("started") or line is None or x.get("l") != float(line):
                            keys.add(k)
                    keys |= {k for k in self.leads if k[1] not in ladders}
            for k, (at, line) in list((_GONE.get(self.sport) or {}).items()):
                # In force whatever board came after it. Only being listed again later, or at another number, ends a withdrawal.
                was = self.ids.get(k)
                if (was is not None and k not in self.omitted and k not in self.gone and self.back.get(k, 0) <= at
                        and (line is None or was[0] is None or was[0] == line)):
                    keys.add(k)
            if same[-1] != self.audit:
                keys |= {k for k in self_audit.holds_of(self.sport) if k not in self.held}
            self.left(keys, {self.ids[k][-1] for k in keys if k in self.ids})
            if same[2][-1] != self.panel and not self.repriced:
                self.repriced = True
                self.changed()
            self.look_at = mark


_GONE = {}               # sport -> {(app, id): (when its app's list was read, the number it had)} of lines an app took down or moved
GONE_S, GONE_MOST = 7200, 4000


def _took_down(sport, view, snap, now):
    omit = view.get("omit")
    if not omit or view.get("noted") == sport:
        return
    with _COUNT:
        some = dict(_GONE.get(sport) or {})
        index, stats = (snap.get("index") or {}) if snap.get("gen") == view.get("gen") else {}, view.get("stats") or {}
        for k in omit:
            at, old = (stats.get(k[0]) or {}).get("read_at") or view["at"], some.get(k)
            if old is None or old[0] < at:
                some[k] = at, (index.get(k) or {}).get("l", old and old[1])
        if len(some) > GONE_MOST or any(now - x[0] > GONE_S for x in some.values()):
            some = dict(sorted(((k, x) for k, x in some.items() if now - x[0] <= GONE_S), key=lambda y: -y[1][0])[:GONE_MOST])
        _GONE[sport] = some
        view["noted"] = sport


class Carried(Board):
    """A board of the last process, before this one has made its own: compared with this process's first publications as they come in."""

    def __init__(self, sport, at, body):
        super().__init__(sport, at, frozenset(), None)
        self.table = Table(sport, body, at)
        self.first = self.table.ends[0] if self.table.ends else math.inf
        doc, self.ids = json.loads(body), {}
        for r in doc.get("records") or ():
            o = r.get("offer") or {}
            self.ids[str(o.get("platform")), str(o.get("offer_id"))] = o.get("line"), (r.get("event") or {}).get("start_utc")

    def look(self, now, same=None):
        import workspace_listings as wl
        import workspace_sports as ws
        snap, view = ws._SNAP.get(self.sport) or {}, wl.LIVE.get(self.sport)
        mark = snap.get("gen"), id(snap.get("index")), view and id(view)
        if mark == self.look_at:
            return
        with self.looking:
            index, keys = snap.get("index") or {}, set()
            if view and wl.enabled():
                _took_down(self.sport, view, snap, now)
            for k, was in self.ids.items():
                mine = k[1].startswith("i-")
                if mine and view:
                    card = (view.get("cards") or {}).get(k)
                    line = _line_of(card) if card else None
                    if not (k[1] in (view.get("ladders") or {}) or line and was[0] is not None and float(line) == was[0]):
                        keys.add(k)
                elif not mine and index and k[0] in ("prizepicks", "underdog"):
                    x = index.get(k)
                    if x is None or x.get("started") or (x.get("l"), x.get("start")) != was:
                        keys.add(k)
            keys |= {k for k, (_, line) in (_GONE.get(self.sport) or {}).items() if k in self.ids and line in (None, self.ids[k][0])}
            self.left(keys)
            self.look_at = mark


class Sources(tuple):
    """workspace_ready._sources with the lines the self-audit held at that moment, and that moment: the start of the build. What ends or is
    held while a board is put together has ended or is held in the finished board too."""
    held = at = None


def sources(sport, got, at):
    import self_audit
    out = Sources(got)
    out.at = at
    out.held = frozenset(self_audit.holds_of(sport))
    return out


def standing(same):
    """The part of workspace_ready._sources' switches that says something about the whole board: not the price panel, not the audit's
    counter over all sports. What those two change is looked up line by line."""
    return (*same[:2], same[2][:-1], *same[3:-1])


def major(sport, src, snap, listing, basis, clocks, tail_until, base, body):
    """keep() has a finished NBA / NFL answer. None = its holds at the start of the build are not known: the old rules alone."""
    import grade_every as ge
    import self_audit
    held = getattr(src, "held", None)
    if held is None:
        return None
    same, at = src[0], src.at
    if self_audit._STATE["gen"] != same[-1]:                 # changed once since: held before and still = held in the board. More often: not known
        held = held & frozenset(self_audit.holds_of(sport)) if self_audit._STATE["gen"] == same[-1] + 1 else frozenset()
    hit = ge._OUT.get((sport, None)) or {}
    graded = hit if hit.get("body") is base else {}
    b = Major(sport, at, held, same[-1], graded.get("listing_panel", same[2][-1]), snap, listing, basis)
    far = snap["at"] + 120
    for k, r in (graded.get("reads") or {}).items():
        end = min(r.donor_until, r.exchange_until)
        if at < end < far:
            b.reads[k] = end
    import workspace_listings as wl
    if listing:
        for app, x in (listing.get("stats") or {}).items():   # each app's own lines leave when its list is too old
            if x.get("read_at"):
                clocks.append((x["read_at"] + wl.keep_s(), False))
    b.clocks, b.tail_until = tuple((x, hard) for x, hard in clocks if x is not None and x < far), tail_until
    _scan(b, body)
    b.first = min([x for x, _ in b.clocks] + b.table.ends[:1] + ([tail_until] if tail_until is not None else [])
                  + [first_start(snap.get("index"), at)])
    return b


def _scan(b, body):
    """Behind the readers, with every new board: a price that ended while the board was being made is known to its row alone."""
    t0 = time.perf_counter()
    b.table = Table(b.sport, body, b.at, b.reads)
    with _COUNT:
        STATS["tables"] += 1
        STATS["table_ms"] = round((time.perf_counter() - t0) * 1000)


def first_start(index, at):
    """The first lock or start among these rows after `at`: a few dozen different texts over thousands of rows."""
    from market_column import _stamp
    texts = {v for x in (index or {}).values() for v in (x.get("start"), x.get("lock_utc")) if v}
    return min((t for v in texts if (t := v if type(v) in (int, float) else _stamp(v)) and t > at), default=math.inf)


# ---------------------------------------------------------------------------------------------------------------------- the cut copy

def _shut(rec):
    """The row without anything a grade gave it, or None when it carries nothing of the kind."""
    import grade_every as ge
    s = rec.get("scout") or {}
    if not (s.get("side") or s.get("grade") or s.get("units") or s.get("std") or s.get("p_side") is not None):
        return None
    return ge._without_donor(rec)


def _cut(b, body, now, grace):
    """-> (document or None = the answer holds as it is, when its next part ends, rows removed, rows closed), or None = refuse it."""
    t = b.table
    if t.size != len(body):
        return _refuse("other bytes")
    stops, no_tail, soon = math.inf, b.no_tail or b.tail_until is not None and b.tail_until <= now + AHEAD_S, now + AHEAD_S
    for end, hard in b.clocks:
        if t.explains(end):
            continue
        stop = end if hard else end + grace                  # nobody's own clock: the rule of before for the whole answer
        if now >= stop:
            return _refuse("a proof ended" if hard else "price or list ended")
        stops = min(stops, stop)
    out, seeds, pointed = bytearray(len(t.key)), set(), set()
    for name in b.names:
        seeds |= t.called(name)
    for key in b.gone:
        for n in t.where.get(key, ()):
            out[n] = 1
            seeds |= t.names[t.who[n]]
    if b.repriced:                                           # the panel changed: the offer stays, what was read from its price does not
        for n in t.priced:
            seeds |= t.names[t.who[n]]
    for n, end in enumerate(t.end):
        if end <= soon:
            out[n] = 1
            pointed.add(t.prop[n])
    hit = [not seeds.isdisjoint(x) for x in t.names]
    removed = closed = 0
    until, parts = math.inf, [b'{"partial":1']
    dump = json.JSONEncoder(separators=(",", ":"), ensure_ascii=True, check_circular=False).encode
    for name, a, z, rows in t.fields:
        if rows is None:
            if name != "partial":
                parts += b",", body[a:z]
            continue
        if no_tail and name in TAIL:
            removed += rows[1] - rows[0]
            continue
        some, run = [], None                                 # untouched neighbours are copied as one piece
        for n in range(*rows):
            new, shut = None, hit[t.who[n]] or t.read[n] <= soon
            if not out[n] and (shut or t.prop[n] in pointed):
                rec = json.loads(body[t.span[n][0]:t.span[n][1]])
                if shut or (rec.get("scout") or {}).get("std"):
                    new = _shut(rec)
            if out[n] or new is not None:
                if run is not None:
                    some.append(body[run[0]:run[1]])
                    run = None
                if out[n]:
                    removed += 1
                    continue
                some.append(dump(new).encode())
                closed += 1
            else:
                run = (t.span[n][0] if run is None else run[0], t.span[n][1])
            until = min(until, t.end[n], t.read[n] if t.read[n] > soon else math.inf)
        if run is not None:
            some.append(body[run[0]:run[1]])
        if name == "records" and (not some or removed + closed > MOST * (rows[1] - rows[0])):
            return _refuse("most rows changed")
        if some or name == "records":
            parts += b',"' + name.encode() + b'":[', b",".join(some), b"]"
    if b.tail_until is not None and not no_tail:
        until = min(until, b.tail_until)
    if not removed and not closed:
        return None, min(until, stops), 0, 0
    parts.append(b"}")
    return b"".join(parts), min(max(until - AHEAD_S, now + 1), stops), removed, closed


def _copy(srv, b, body, now, limit, grace):
    t0, serial = time.perf_counter(), b.serial
    got = _cut(b, body, now, grace)
    if got is None:
        return None
    doc, until, removed, closed = got
    if doc is None:
        b.first, b.clean = until, serial
        return False
    etag, br = srv.compress_br(doc, "application/json")
    with _COUNT:
        STATS["made"] += 1
        STATS["removed"], STATS["closed"] = removed, closed
        STATS["last_ms"] = round((time.perf_counter() - t0) * 1000)
    return {"body": doc, "etag": etag, "br": br, "serial": serial, "made": now, "until": min(until, limit), "cut": (removed, closed)}


def drop_tail(b):
    """A price source behind the price-only rows is gone: they leave, the board's own rows do not depend on it."""
    if not b.no_tail:
        b.no_tail = True
        b.changed()


def ready(e, now):
    """What may go out of this answer without any work, after check(): the answer, its copy, or None."""
    b, copy = e["nowait"], e["nowait"].copy
    if b.dead:
        return None
    if b.clean == b.serial and now < b.first - EARLY_S:
        return e
    return copy if copy and copy["serial"] == b.serial and copy["made"] <= now < copy["until"] else None


def deliver(srv, e, check, now):
    """The kept answer `e` as it may go out at this moment: itself, its cut copy, or None. check(now) = None while nothing stands against the
    whole answer (asked again after any work, at the moment of delivery)."""
    import workspace_ready as wr
    b, limit = e["nowait"], e["snap_at"] + wr.BOARD_S
    grace = wr.GRACE_S if os.environ.get("SCOUT_BOARD_GRACE", "1").strip().lower() not in ("0", "false", "off", "no") else 0.0
    try:
        for _ in range(4):
            why = check(now) or ("board too old" if now >= limit else None)
            if why:
                return _refuse(why)
            got = ready(e, now)
            if got is not None:
                STATS["whole" if got is e else "cut"] += 1
                return got
            if b.dead:
                return None
            if not b.lock.acquire(timeout=WAIT_S):
                return _refuse("copy not ready")
            try:
                now = time.time()
                if ready(e, now) is None and not b.dead:
                    copy = _copy(srv, b, e["body"], now, limit, grace)
                    if copy is None:
                        b.dead = b.dead or "changed during build"
                    elif copy:
                        b.copy = copy
            finally:
                b.lock.release()
            now = time.time()
        return _refuse("still changing")
    except Exception:                                        # noqa: BLE001 - not proved = not sent
        b.dead = "changed during build"
        STATS["errors"] += 1
        return None


def state():
    with _COUNT:
        return {"on": on(), **{k: dict(v) if isinstance(v, dict) else v for k, v in STATS.items()}}


def ledger():
    """For the next process (board_handoff): what the apps took down, so that a restart does not forget it."""
    return [[s, a, rid, at, line] for s, some in _GONE.items() for (a, rid), (at, line) in some.items()]


def recall(rows, now):
    for s, a, rid, at, line in rows or ():
        if 0 <= now - at < GONE_S:
            _GONE.setdefault(s, {})[a, rid] = at, line


def reset():
    _GONE.clear()
    _OFF.clear()
    with _COUNT:
        STATS.update(whole=0, cut=0, made=0, tables=0, refused={}, removed=0, closed=0, last_ms=None, table_ms=None, errors=0)
