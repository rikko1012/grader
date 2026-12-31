"""nowait-1231 (SCOUT_BOARD_NOWAIT_1231, default on; "0" = every read as before): a kept board stays readable while a change is worked in.

Until December 31, 2026 one withdrawn offer, one new hold, one re-read price panel or one ended price made the whole kept answer
unservable AND stopped the build that was to replace it. Readers waited 9 s and were told "board_starting", over and over on a busy board.
Here the running build is left alone, and what changed since an answer was made is taken out of its finished bytes, before every delivery:

  removed   the row itself: withdrawn, moved, missing or changed in a newer publication, held by the self-audit, started, or ended.
  closed    the rows whose grade may have been read from the row that left. The app still offers them, so they stay listed, without
            letter, side, chance or stake (grade_every._without_donor, the form a row has when a price behind its grade has ended):
              - the same player and stat, every period and app: the grader borrows only inside grade_every.person / prop_key, and a period
                from the same stat's full game (_parts, period_forecast);
              - every "A + B" row with him (_both_players);
              - the stats read from his OTHER stats (derived_forecast: longest rush, touchdowns) and the rows priced by the panel, which
                need another line of his as proof of who he is (nfl_listing_prices.Matches). Combined stats (Pts+Rebs+Asts, Rush+Rec Yds)
                are props of their own: nothing reads them from their parts, nor the parts from them;
              - ALL his rows when what left says something about him, not about one line: a hold, an out status, another start or name, or
                when the stat of the line that left is not known.
            A row that merely ran out of time closes nobody else: the grader gave its end to every row that was read from it. Only the
            goblins, demons and alternates that point to it ("Standard line 24.5") lose their pick, and only when it is that standard line.

What was taken out of an answer never comes back into it: `gone` only grows, whatever a later publication says. The line returns with the
next complete build, which reads the publications itself. An answer is refused whole, as before, when a switch or the forecast changed,
when its board is older than workspace_ready.BOARD_S, when a proof ended that belongs to no row here, or when most of it would be cut.

One card, group or row that cannot be read counts as gone. When the comparison itself fails, or more than a few cannot be read, the board
is given up once for everybody (_give_up) and the sport goes by the rules of before for OFF_S.

No number is worked out here, no clock is moved, nothing is asked. The rows are read from the answer's own bytes once, by the pass that made it; one
cut copy per answer and change is made by one reader and shared by all. The copy dies with its answer."""
import contextlib
import itertools
import json
import math
import os
import threading
import time

EARLY_S = 0.5            # a clock is over this long before its time (it is written in rounded seconds)
AHEAD_S = 5.0            # rows that end within this time leave together: one copy, not one a second
WAIT_S = 6.0             # a reader waits at most this long for the copy another one is making
MOST = 0.75              # more than this share of the rows cut: a member is better served by the next complete board
ROWS = ("records", "exchange_rows", "novig_rows", "comparison_rows")
TAIL = ROWS[2:]
STANDARD = ("prizepicks", "underdog")                        # standard_line.Lines.at: whose number names the prop, before the books by name
STATS = {"whole": 0, "cut": 0, "made": 0, "tables": 0, "refused": {}, "removed": 0, "closed": 0, "last_ms": None, "table_ms": None, "errors": 0, "unreadable": 0}
_COUNT = threading.Lock()
_UID = itertools.count(1)                                    # a number of its own for every Board: "change 1" of two boards is not the same change
OFF_S, _OFF = 600.0, {}
FEW, FEW_SHARE = 20, .05     # so many cards or rows that cannot be read are skipped. More: the format is another one, and the old rules hold
_BAD = False                 # in place of what a card or a group says: it cannot be read
_TIME = threading.local()


@contextlib.contextmanager
def within(seconds):
    """Everything this reader waits for in here ends after `seconds`, or sooner when an outer one says so. -> that moment."""
    old = getattr(_TIME, "end", math.inf)
    _TIME.end = end = min(old, time.monotonic() + seconds)
    try:
        yield end
    finally:
        _TIME.end = old


@contextlib.contextmanager
def afresh():
    """For work that others wait for: the time of the reader who happens to do it does not count."""
    old, _TIME.end = getattr(_TIME, "end", math.inf), math.inf
    try:
        yield
    finally:
        _TIME.end = old


def time_left(seconds):
    return max(0.0, min(seconds, getattr(_TIME, "end", math.inf) - time.monotonic()))


class _Flight:
    """The end of one piece of work, for many who wait. threading.Event would do, but every waiter it wakes takes the Event's one lock
    again before he goes on: the same queue as below. Here each has a lock of his own."""

    def __init__(self):
        self.over, self.waiting = False, []

    def wait(self, seconds):
        mine = threading.Lock()
        mine.acquire()
        self.waiting.append(mine)
        if not self.over and seconds > 0:                    # over since: nobody may look at the list again
            mine.acquire(timeout=seconds)

    def end(self):
        self.over = True
        for one in self.waiting:
            one.release()


def alone(flights, name, work, end):
    """work() by ONE of the readers who come for it together, the others wait for its end. A queue on a lock is handed over reader by
    reader, and beside a busy processor each of 700 hand-overs costs a turn: most of them waited longer than the page does. The caller asks
    again afterwards whether what it came for is there."""
    mine = _Flight()
    other = flights.setdefault(name, mine)                   # one step, no lock
    if other is not mine:
        other.wait(end - time.monotonic())
        return
    try:
        work()
    finally:
        del flights[name]
        mine.end()


def on(sport=None):
    """`sport`: not while its boards cannot be read row by row (failed). Then every step is the one of before, as with the switch off."""
    if sport is not None and time.monotonic() < _OFF.get(sport, -math.inf):
        return False
    return os.environ.get("SCOUT_BOARD_NOWAIT_1231", "1").strip().lower() not in ("0", "false", "off", "no")


def failed(sport):
    """A finished board of this sport could not be read or corrected: the rules of before for OFF_S, for the builds as well."""
    STATS["errors"] += 1
    _OFF[sport] = time.monotonic() + OFF_S


def _skipped(bad, of):
    """`bad` of `of` cards or rows could not be read. Raises when that is no longer a single odd one."""
    if bad:
        with _COUNT:
            STATS["unreadable"] += bad
        if bad > max(FEW, FEW_SHARE * of):
            raise ValueError(f"{bad} of {of} cannot be read")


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
            if at <= v < end:
                end = v
    own = (rec.get("offer") or {}).get("expires_at")         # the offer's own end: over before the build began = over, not "no clock"
    own = own if own is None or type(own) in (int, float) else _stamp(own)
    return at if own is not None and own <= at else end


class Table:
    """Where every row of an answer lies, whose it is and when it first ends. Positions and shared strings, never a record."""

    def __init__(self, sport, body, at, reads=None, each=None):
        import grade_every as ge
        text = body.decode("ascii")                          # one byte per character. Anything else is not our own encoder's: no table
        value, space, self.sport, self.size = json.JSONDecoder().raw_decode, json.decoder.WHITESPACE.match, sport, len(body)

        def past(i, chars):
            i = space(text, i).end()
            if text[i] not in chars:
                raise ValueError("not a board")
            return i
        self.fields, self.key, self.span, self.end, self.who, self.prop, self.read = [], [], [], [], [], [], []
        self.priced, self.where, self.up = {}, {}, {}        # priced: {row: (name, line)} of the rows graded from the price panel
        people, self.names, lines, bad = {}, [], [], 0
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
                    n = len(self.key)
                    try:
                        o, p, m, s = rec.get("offer") or {}, rec.get("player") or {}, rec.get("market") or {}, rec.get("scout") or {}
                        key = str(o.get("platform")), str(o.get("offer_id"))
                        if name == "records" and (o.get("platform") is None or o.get("offer_id") is None):
                            raise ValueError("no offer")     # nobody could tell when it is withdrawn
                        person = str(p.get("name") or ""), str(p.get("key") or ""), str(p.get("id") or "")
                        end, line = _end(rec, at), (ge._stat_key(rec, m), o.get("line"), s.get("std"))
                        read = reads.get(ge.prop_key(rec), math.inf) if reads else math.inf
                        hash((*line[:2], line[2] and line[2].get("line"), m.get("stat"), m.get("period")))
                        if each is not None and name == "records":
                            each(key, rec)
                    except Exception:                        # noqa: BLE001 - it was over before the board was made: never sent
                        bad += 1
                        key, person, m, s, end, line, read = ("", ""), ("", "", ""), {}, {}, 0.0, (None, None, None), math.inf
                    who = people.get(person)
                    if who is None:
                        who = people[person] = len(self.names)
                        self.names.append(self._person(ge, person, who))
                    self.key.append(key)
                    self.where.setdefault(key, []).append(n)
                    self.span.append((i, j))
                    self.end.append(end)
                    self.who.append(who)
                    self.prop.append((who, m.get("stat"), m.get("period")))
                    self.read.append(read)
                    if s.get("listing_price"):
                        self.priced[n] = person[0], o.get("line")
                    lines.append(line)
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
        _skipped(bad, len(self.key))
        self.names = [frozenset(self._find(x) for x in tokens) for tokens in self.names]
        self.points = self._standards(lines)
        self.ends = sorted({x for x in (*self.end, *(reads or {}).values()) if x < math.inf})

    def _standards(self, lines):
        """{row: the row that IS the standard line it points to}. As in standard_line.Lines.at: PrizePicks' before Underdog's before a book's,
        and one of the board itself before a price-only one."""
        def prop(n, line):
            return self.names[self.who[n]], lines[n][0], self.prop[n][2], line
        to = {n: prop(n, std.get("line")) for n, (_, _, std) in enumerate(lines) if std and std.get("line") is not None}
        wanted, best = set(to.values()), {}
        for name, _, _, rows in self.fields:
            for n in range(*rows) if rows and wanted else ():
                if not lines[n][2] and (k := prop(n, lines[n][1])) in wanted:
                    app = self.key[n][0]
                    rank = name != "records", STANDARD.index(app) if app in STANDARD else 2, app, n
                    if k not in best or rank < best[k]:
                        best[k] = rank
        return {n: best[k][3] for n, k in to.items() if k in best}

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


def _held(x):
    return x.get("started") or x.get("gen_hold") or x.get("wh") or x.get("av")


def _clock(v, cache):
    if v not in cache:
        from market_column import _stamp
        cache[v] = v if type(v) in (int, float) else _stamp(v)
    return cache[v]


def _ruled_out(rec_hold):
    """workspace_listings._apply_ruled_out: is this row's player out of the game?"""
    import workspace_sports as ws
    short = (rec_hold or {}).get("short")
    return short is not None and any(short == v for c, v in ws.HOLD_SHORT.items() if c.startswith("av_"))


def _listed(view):
    """{(app, id): ((line, (over, under offered)), start, lock, ruled out, the id the same offer has in a primary board)} of the rows only
    the apps' own lists have. Read once per merged list. _BAD = its card cannot be read."""
    got = view.get("nowait_rows")
    if got is None:
        import workspace_sports as ws
        read, clocks, got, prefix = json.JSONDecoder().raw_decode, {}, {}, {"prizepicks": "pp:", "underdog": "ud:"}
        for k, card in (view.get("cards") or {}).items():
            try:
                text = card[0].decode()
                o = read(text, text.index('"offer":{') + 8)[0]
                e = read(text, text.index('"event":{') + 8)[0]
                base = (k[0], ws.row_id_of(k[0], prefix.get(k[0], "") + str(card[2]))) if len(card) > 2 else None
                i = text.find('"hold":{')
                got[k] = (_terms(o), _clock(e.get("start_utc"), clocks), _clock(e.get("lock_utc"), clocks),
                          i >= 0 and _ruled_out(read(text, i + 7)[0]), base)
            except Exception:                                # noqa: BLE001 - this one is gone, the others are compared as always
                got[k] = _BAD
        _skipped(sum(x is _BAD for x in got.values()), len(got))
        view["nowait_rows"] = got
    return got


def _lead(view, k):
    """The same of a row that leads a group of alternate numbers (workspace_ladders.collect), or None = no such number any more. _BAD =
    the group cannot be read."""
    group = (view.get("ladders") or {}).get(k[1])
    if group is None or not isinstance(group, bytes):
        return group
    try:
        data = json.loads(group)
        return data[4].get("start_utc"), data[4].get("lock_utc"), bool(data[7]), next((x[3:5] for x in data[-1] if x[0] == k[1]), None)
    except Exception:                                        # noqa: BLE001
        _skipped(1, 1)
        return _BAD


def _overtaken(entry, app, index, view, clocks):
    """Did a primary board read this offer after the app's list was, and on other terms or for another start or lock? The next merge will
    leave the row out."""
    import workspace_listings as wl
    x = index.get(entry[4])
    if x is None:
        return False
    if not x.get("started") and _facts(x)[:2] == entry[0]:
        first = _clock(x.get("start"), clocks)               # the index names a lock only where it is not the start
        if (first, _clock(x["lock_utc"], clocks) if x.get("lock_utc") else first) == (entry[1], entry[1] if entry[2] is None else entry[2]):
            return False
    seen = wl._seen(x["rec"]) if "rec" in x else None
    return bool(seen and seen[2] and seen[2] >= ((view.get("stats") or {}).get(app) or {}).get("read_at", view.get("at") or 0))


def _terms(offer):
    return offer.get("line"), tuple(bool((offer.get(side) or {}).get("offered")) for side in ("over", "under"))


def _quotes(sport, panel):
    """{(player, line): [(what the quote says, when it ends)]} of a price panel's token (nfl_listing_prices._select). Another shape: nothing."""
    from quote_identity import person
    out = {}
    try:
        for _, player, team, teams, start, line, over, under, seen, expires in panel or ():
            out.setdefault((person(sport, player), line), []).append(((player, team, teams, start, over, under), min(expires, seen + 1200)))
    except (TypeError, ValueError, AttributeError):
        return {}
    return out


def _lost_prices(sport, priced, was, now):
    """Which rows of `priced` lost the panel quote they were graded from: gone, another price, no longer the only one, or over sooner. The
    same price read again (and so good for longer) changes nothing: the row keeps the earlier end it was printed with."""
    if not priced:
        return set()
    from quote_identity import person
    old, new, lost = _quotes(sport, was), _quotes(sport, now), set()
    for n, (name, line) in priced.items():
        try:
            (a, end), = old[person(sport, name), line]
            (b, until), = new[person(sport, name), line]
            if a != b or until < end:
                lost.add(n)
        except (KeyError, ValueError, TypeError, AttributeError):
            lost.add(n)
    return lost


class Board:
    """One kept answer: what it was made from, and what has left it since."""

    def __init__(self, sport, at, held, audit, panel=None):
        self.sport, self.at, self.held, self.audit, self.panel = sport, at, held, audit, panel
        self.first, self.tail_until = math.inf, None         # the first clock of the answer; the price-only rows' own
        self.clocks, self.reads = (), {}                     # [(end, never a second later)] of the whole answer; {prop: end of what its grade was read from}
        self.look_at = self.table = self.copy = None
        self.gone, self.names, self.no_tail = frozenset(), frozenset(), False      # replaced, never changed in place
        self.whole = self.stats = self.unpriced = frozenset()                      # offers whose player closes whole; (player, stat); rows
        self.uid, self.flights = next(_UID), {}
        self.serial = self.clean = 0                         # clean: the change at which the answer itself was found to hold until `first`
        self.dead = None                                     # why nothing of this answer can be sent any more

    def left(self, keys=(), names=(), stats=(), whole=()):
        """These offers left: his rows of that stat are closed. `whole`: the ones among them that close all his rows. For rows that were not
        printed: `stats` = (player, stat), without a stat = the whole player; `names` = players who close whole."""
        def text(some):
            return {(str(a), str(b)) for a, b in some}
        new, his = text(keys) - self.gone, text(whole) - self.whole
        calls = {n for n in (*names, *(n for n, stat in stats if not stat)) if n} - self.names
        some = {(n, stat) for n, stat in stats if n and stat} - self.stats
        if new or his or calls or some:
            self.gone |= new
            self.whole |= his
            self.names |= calls
            self.stats |= some
            self.changed()

    def changed(self):
        self.serial += 1

    def looked(self, publications, compare):
        """compare(...) once per publication, by one reader. False = it was not over in WAIT_S, or it failed: then this answer is dead for
        every reader. Nothing of it may go out. (Whoever finds nobody at work compares, also with no time left to wait.)"""
        end, tried = time.monotonic() + time_left(WAIT_S), False
        while not self.dead:
            try:
                mark, *found = publications()
            except Exception:                                # noqa: BLE001
                _give_up(self)
                return False
            if mark == self.look_at:
                return True
            if tried and time.monotonic() >= end:
                return False

            def work():
                if mark != self.look_at and not self.dead:
                    try:
                        compare(*found)
                    except Exception:                        # noqa: BLE001 - before the others are told that the work is over
                        _give_up(self)
                    self.look_at = mark
            alone(self.flights, "look", work, end)
            tried = True
        return False


class Major(Board):
    """NBA / NFL: a primary board and the apps' newest list laid over it."""

    def __init__(self, sport, at, held, audit, panel, snap, listing, basis):
        super().__init__(sport, at, held, audit, panel)
        index, view = snap.get("index") or {}, listing or {}
        self.gen, self.index, self.omitted = snap["gen"], id(snap.get("index")), basis.omitted if basis else frozenset()
        self.list_at = view.get("at") or 0
        self.read_at = {app: x.get("read_at") or 0 for app, x in (view.get("stats") or {}).items()}
        self.ids, self.stat_of, bad = {}, {}, set()          # bad: nobody could tell when they leave, so they never go out
        for k, x in index.items():
            try:
                self.ids[k], self.stat_of[k] = _facts(x), x.get("st")
            except Exception:                                # noqa: BLE001
                self.ids.pop(k, None)
                bad.add(k)
        _skipped(len(bad), len(index))
        # Lines an app took down before this board was made: listed again since then, by the app or by the board itself?
        self.back = {k: _since(index[k], view, k) for k in list(_GONE.get(sport) or ()) if k in self.ids}
        self.listed = _listed(view)                          # the lines only the app's list has
        self.leads = {k: _lead(view, k) for k in view.get("ladder_cards") or ()}
        for some in (self.listed, self.leads):
            bad.update(k for k, x in some.items() if x is _BAD)
        if bad:
            self.listed = {k: x for k, x in self.listed.items() if x is not _BAD}
            self.leads = {k: x for k, x in self.leads.items() if x is not _BAD}
            self.left(bad)

    def look(self, now, same):
        """Compare with the publications of this moment. Dictionary reads only, once per publication."""
        import workspace_listings as wl
        import workspace_sports as ws

        def publications():
            snap, view = ws._SNAP.get(self.sport) or {}, wl.LIVE.get(self.sport)
            return (snap.get("gen"), id(snap.get("index")), view and (id(view), view.get("at")), same[-1], same[2][-1]), snap, view
        return self.looked(publications, lambda snap, view: self._compare(snap, view, same))

    def _compare(self, snap, view, same):
        import self_audit
        import workspace_listings as wl
        now, index = time.time(), snap.get("index") or {}    # after the lists were taken: never older than they are
        keys, whole, clocks, bad = set(), set(), {}, 0       # whole: what left says something about the player, not about one line
        if (snap.get("gen") or 0) > self.gen and id(index) != self.index:
            for k, was in self.ids.items():
                try:
                    x = index.get(k)
                    new = x and _facts(x)
                    if new != was:
                        keys.add(k)
                        if new and new[2:] != was[2:]:
                            whole.add(k)
                except Exception:                            # noqa: BLE001 - what cannot be read is gone, here and below
                    keys.add(k)
                    bad += 1
        if view and wl.enabled() and now - view.get("at", 0) < wl.NOW_S:
            _took_down(self.sport, view, snap, now)
            omit = view.get("omit") or ()
            if view.get("gen") == self.gen and view["at"] >= self.list_at:
                keys |= {k for k in omit if k in self.ids and k not in self.omitted}      # said of these very rows
            if view["at"] > self.list_at or id(index) != self.index:
                rows, down = _listed(view), _GONE.get(self.sport) or {}
                for k, was in self.listed.items():
                    try:
                        base = was[4]
                        if k in rows:
                            if rows[k] != was or _overtaken(was, k[0], index, view, clocks):
                                keys.add(k)
                                if rows[k] is not _BAD and rows[k][1:4] != was[1:4]:      # start, lock, ruled out
                                    whole.add(k)
                            continue
                        # Not in the list's own rows any more: only as the primary board's row of the same offer, on the same terms.
                        x = index.get(base)
                        if (x is None or base in omit or _held(x) or _facts(x)[:2] != was[0]
                                or _down(down.get(base), was[0], self.read_at.get(k[0], 0))):
                            keys.add(k)
                            if x is not None and _held(x):
                                whole.add(k)
                    except Exception:                        # noqa: BLE001
                        keys.add(k)
                        bad += 1
                for k, was in self.leads.items():
                    lead = _lead(view, k)
                    if lead != was:
                        keys.add(k)
                        if isinstance(lead, tuple) and isinstance(was, tuple) and lead[:3] != was[:3]:
                            whole.add(k)
        elif view is None:                                   # the last merge found no such row at all
            keys |= {*self.listed, *self.leads}
        for k, entry in list((_GONE.get(self.sport) or {}).items()):
            # In force whatever board came after it. Only being listed again later, or on the terms the app then showed, ends it.
            was = self.ids.get(k)
            if was is not None and k not in self.omitted and k not in self.gone and _down(entry, was[:2], self.back.get(k, 0)):
                keys.add(k)
        _skipped(bad, len(self.ids) + len(self.listed))
        if same[-1] != self.audit:
            held = {k for k in self_audit.holds_of(self.sport) if k not in self.held}
            keys |= held
            whole |= held
        printed, mine = self.table.where if self.table else {}, [k for k in keys if k in self.ids]
        self.left(keys, {self.ids[k][-1] for k in mine if k in whole},
                  {(self.ids[k][-1], self.stat_of[k]) for k in mine if k not in printed}, whole)
        if same[2][-1] != self.panel and self.table:
            lost = _lost_prices(self.sport, self.table.priced, self.panel, same[2][-1]) - self.unpriced
            if lost:
                self.unpriced |= lost
                self.changed()


# sport -> {(app, id): (when its app's list was read, the terms the app showed then)} of primary rows an app took down or moved.
# None = it showed no such line, or only something other than its number and sides had changed: no row read before that time stands.
_GONE = {}
GONE_S, GONE_MOST = 7200, 4000


def _down(entry, terms, since):
    """Did the app take this row down? `since`: when the row itself was last read or listed."""
    return entry is not None and since <= entry[0] and (entry[1] is None or entry[1] != terms)


def _since(x, view, k):
    import workspace_listings as wl
    seen = wl._seen(x["rec"]) if "rec" in x else None
    return max(seen and seen[2] or 0, ((view.get("again") or {}).get(k) or -1) + .5)


def _took_down(sport, view, snap, now):
    """Note what this list took down. It may have been laid over an older primary board than the one that is current now, so the number
    of the current one says nothing: what counts is what the app itself showed."""
    omit = view.get("omit")
    if not omit or view.get("noted") == sport:
        return
    index = (snap.get("index") or {}) if snap.get("gen") == view.get("gen") else {}
    stats, moved, new = view.get("stats") or {}, view.get("moved") or {}, {}
    try:
        rows = _listed(view)
    except Exception:                                        # noqa: BLE001 - noted all the same: no row read before this list stands
        rows = {}
        STATS["errors"] += 1
    for k in omit:
        try:
            terms = (rows.get((k[0], moved.get(k))) or (None,))[0]
            if k in index and terms == _facts(index[k])[:2]:
                terms = None
        except Exception:                                    # noqa: BLE001
            terms = None
        new[k] = (stats.get(k[0]) or {}).get("read_at") or view["at"], terms
    with _COUNT:
        some = dict(_GONE.get(sport) or {})
        for k, (at, terms) in new.items():
            old = some.get(k)
            if old is None or old[0] < at:
                some[k] = at, terms
            elif old[0] == at and old[1] != terms:
                some[k] = at, None                           # one list, two readings of it: neither number is proved
        if len(some) > GONE_MOST or any(now - x[0] > GONE_S for x in some.values()):
            some = dict(sorted(((k, x) for k, x in some.items() if now - x[0] <= GONE_S), key=lambda y: -y[1][0])[:GONE_MOST])
        _GONE[sport] = some
        view["noted"] = sport


def returning(sport, snap, listing):
    """Rows of this primary board that their app took down after they were read. For an answer that is not corrected line by line (its
    rows could not be read): it must not bring them back. Never raises: a row that cannot be judged counts as one of them."""
    if not on():
        return ()
    try:
        import workspace_listings as wl
        index, view, some = (snap or {}).get("index") or {}, wl.LIVE.get(sport), {}
        if view and wl.enabled():
            try:
                _took_down(sport, view, snap or {}, time.time())
            except Exception:                                # noqa: BLE001 - not noted: what this list took down counts here at least
                STATS["errors"] += 1
                some = {k: (math.inf, None) for k in view.get("omit") or ()}
        listing = listing or {}
        omit = listing.get("omit") or ()

        def down(k, entry):
            try:
                return _down(entry, _facts(index[k])[:2], _since(index[k], listing, k))
            except Exception:                                # noqa: BLE001
                return True
        return [k for k, entry in {**(_GONE.get(sport) or {}), **some}.items() if k in index and k not in omit and down(k, entry)]
    except Exception:                                        # noqa: BLE001 - nothing is known about any row: this answer is not kept
        STATS["errors"] += 1
        return [None]


_PLAIN = [[True, True], None, None, None]


def _state(x):
    return [list(map(bool, x[1])), *x[5:8]]


def odd(b):
    """For the next process: the printed primary rows with a side that is not offered or a hold of the sports service, by that state.
    Every other one had both sides and no hold."""
    out = {}
    for k, x in getattr(b, "ids", {}).items():
        if k in b.table.where and (state := _state(x)) != _PLAIN:
            out.setdefault(json.dumps(state, default=str), []).append(k)
    return [[json.loads(state), ids] for state, ids in out.items()]


class Carried(Board):
    """A board of the last process, before this one has made its own: compared with this process's first publications as they come in.
    `odd`: the holds and sides its rows were printed under (odd()). None = not known, then a held row may not be a pick here."""

    def __init__(self, sport, at, body, odd=None):
        super().__init__(sport, at, frozenset(), None)
        self.ids, clocks = {}, {}

        def each(k, r):
            o, e, s = r.get("offer") or {}, r.get("event") or {}, r.get("scout") or {}
            self.ids[k] = (_terms(o), _clock(e.get("start_utc"), clocks), _clock(e.get("lock_utc"), clocks), _ruled_out(s.get("hold")),
                           _clock(o.get("seen_at"), clocks) or 0, s.get("side") or (s.get("grade") or s.get("units")) and "?")
        self.table = Table(sport, body, at, each=each)
        self.first = self.table.ends[0] if self.table.ends else math.inf
        self.odd = None if odd is None else {tuple(k): state for state, ids in odd for k in ids}

    def look(self, now, same=None):
        import workspace_listings as wl
        import workspace_sports as ws

        def publications():
            snap, view = ws._SNAP.get(self.sport) or {}, wl.LIVE.get(self.sport)
            return (snap.get("gen"), id(snap.get("index")), view and (id(view), view.get("at"))), snap, view
        return self.looked(publications, self._compare)

    def _other(self, k, was, x, clocks):
        """Is this row of the new primary board another offer than the printed one (1), or held for another reason or on another start (2)?"""
        (line, _), start, lock, _, _, side = was
        first = _clock(x.get("start"), clocks)
        if x.get("started") or first != start or (_clock(x.get("lock_utc"), clocks) if x.get("lock_utc") else first) != lock:
            return 2
        state = _state(_facts(x))
        if self.odd is not None:
            printed = self.odd.get(k, _PLAIN)
            return 2 if state[1:] != printed[1:] else int(x.get("l") != line or state != printed)
        if side and _held(x):
            return 2
        return int(x.get("l") != line or bool(side) and side != "?" and not dict(zip(("over", "under"), state[0])).get(side))

    def _compare(self, snap, view):
        import workspace_listings as wl
        index, keys, whole, clocks, rows, bad = snap.get("index") or {}, set(), set(), {}, {}, 0
        if view and wl.enabled():
            _took_down(self.sport, view, snap, time.time())
            rows = _listed(view)
        for k, was in self.ids.items():
            try:
                if k[1].startswith("i-"):
                    if view and k in rows:
                        if rows[k] is _BAD:
                            keys.add(k)
                        elif rows[k][:4] != was[:4] or _overtaken(rows[k], k[0], index, view, clocks):
                            keys.add(k)
                            if rows[k][1:4] != was[1:4]:
                                whole.add(k)
                    elif view:
                        lead = _lead(view, k)
                        if lead is None or lead is _BAD or isinstance(lead, tuple) and not _same_lead(lead, was, clocks):
                            keys.add(k)
                            if lead and (_clock(lead[0], clocks), _clock(lead[1], clocks), lead[2]) != was[1:4]:
                                whole.add(k)
                elif index:
                    x = index.get(k)
                    other = k[0] in ("prizepicks", "underdog") if x is None else self._other(k, was, x, clocks)
                    if other:
                        keys.add(k)
                        if x is not None and other == 2:
                            whole.add(k)
            except Exception:                                # noqa: BLE001 - what cannot be read is gone
                keys.add(k)
                bad += 1
        _skipped(bad, len(self.ids))
        keys |= {k for k, entry in list((_GONE.get(self.sport) or {}).items())
                 if k in self.ids and _down(entry, self.ids[k][0], self.ids[k][4])}
        self.left(keys, whole=whole)


def _same_lead(lead, was, clocks):
    """A group's own number against the printed row: its line, which sides (1 over, 2 under), its start, whether the player is out."""
    (line, (over, under)), start, lock, out, *_ = was
    return (lead[3] is not None and lead[3][0] == line and lead[3][1] == int(over) + 2 * int(under) and lead[2] == out
            and _clock(lead[0], clocks) == start and _clock(lead[1], clocks) == lock)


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
    texts = set()
    for x in (index or {}).values():
        try:
            texts.update(v for v in (x.get("start"), x.get("lock_utc")) if v)
        except Exception:                                    # noqa: BLE001 - this row is not on the board (Major)
            continue
    return min((t for v in texts if (t := v if type(v) in (int, float) else _stamp(v)) and t > at), default=math.inf)


# ---------------------------------------------------------------------------------------------------------------------- the cut copy

def _shut(rec):
    """The row without anything a grade gave it, or None when it carries nothing of the kind."""
    import grade_every as ge
    s = rec.get("scout") or {}
    if not (s.get("side") or s.get("grade") or s.get("units") or s.get("std") or s.get("p_side") is not None):
        return None
    return ge._without_donor(rec)


def _derived():
    """The stats a row can be read into from the same player's OTHER stats."""
    from history_point import longest_forecast, td_forecast
    return {*longest_forecast.NEEDS, td_forecast.STAT}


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
    out, seeds, props = bytearray(len(t.key)), set(), set()  # seeds: players who close whole. props: (player, stat)
    for name in b.names:
        seeds |= t.called(name)
    for name, stat in b.stats:
        props |= {(x, stat) for x in t.called(name)}
    for key in b.gone:
        for n in t.where.get(key, ()):
            out[n] = 1
            if key in b.whole:
                seeds |= t.names[t.who[n]]
            else:
                props |= {(x, t.prop[n][1]) for x in t.names[t.who[n]]}
    some_left = {x for x, _ in props}                        # taken before the panel's: another price is no line that left
    for n in b.unpriced:                                     # the offer stays, what was read from the panel's price does not
        props |= {(x, t.prop[n][1]) for x in t.names[t.who[n]]}
    for n, end in enumerate(t.end):
        if end <= soon:
            out[n] = 1
    hit, near = [not seeds.isdisjoint(x) for x in t.names], [not some_left.isdisjoint(x) for x in t.names]
    derived = _derived()

    def shut_by(n):
        who, stat = t.who[n], t.prop[n][1]
        return (hit[who] or near[who] and (len(t.names[who]) > 1 or stat in derived or n in t.priced)
                or any((x, stat) in props for x in t.names[who]))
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
            new, std = None, t.points.get(n)
            if not out[n] and (shut_by(n) or t.read[n] <= soon or std is not None and t.end[std] <= soon):
                new = _shut(json.loads(body[t.span[n][0]:t.span[n][1]]))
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
    made = [0]

    def work():
        made[0] += 1
        at = time.time()
        try:
            if ready(e, at) is None and not b.dead:
                copy = _copy(srv, b, e["body"], at, limit, grace)
                if copy is None:
                    b.dead = b.dead or "changed during build"
                elif copy:
                    b.copy = copy
        except Exception:                                    # noqa: BLE001 - before the others are told that the work is over
            _give_up(b)
    try:
        with within(WAIT_S) as end:
            while True:
                why = check(now) or ("board too old" if now >= limit else None)
                if why:
                    return _refuse(why)
                got = ready(e, now)
                if got is not None:
                    STATS["whole" if got is e else "cut"] += 1
                    return got
                if b.dead:
                    return None
                if made[0] >= 4 or time.monotonic() >= end:
                    return _refuse("still changing" if made[0] else "copy not ready")
                alone(b.flights, "copy", work, end)
                now = time.time()
    except Exception:                                        # noqa: BLE001 - not proved = not sent
        _give_up(b)
        return None


def _give_up(b):
    """This board cannot be corrected, and the next one of the sport would fail in the same way: the rules of before for a while."""
    if not b.dead:
        b.dead = "changed during build"
        failed(b.sport)


def state():
    with _COUNT:
        return {"on": on(), **{k: dict(v) if isinstance(v, dict) else v for k, v in STATS.items()}}


def ledger():
    """For the next process (board_handoff): what the apps took down, so that a restart does not forget it."""
    def plain(terms):                                        # terms no file can hold: no row read before that time stands
        try:
            json.dumps(terms)
            return terms
        except (TypeError, ValueError):
            return None
    return [[s, a, rid, at, plain(terms)] for s, some in list(_GONE.items()) for (a, rid), (at, terms) in list(some.items())]


def recall(rows, now):
    for s, a, rid, at, terms in rows or ():
        if 0 <= now - at < GONE_S:
            _GONE.setdefault(s, {})[a, rid] = at, terms and (terms[0], tuple(terms[1]))


def reset():
    _GONE.clear()
    _OFF.clear()
    with _COUNT:
        STATS.update(whole=0, cut=0, made=0, tables=0, refused={}, removed=0, closed=0, last_ms=None, table_ms=None, errors=0, unreadable=0)
