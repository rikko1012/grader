"""SCOUT_BOOKS_ON_CARDS (owner 2026-12-22: "sportsbooks count as dfs books ... line is better at"): every book's line for one prop,
in one place, for every sport. ON unless SCOUT_BOOKS_ON_CARDS=0. Display only: no grade, chance, stake or slip rule reads this.

One line per book (the book's MAIN line) plus its other rungs, gathered from what the web process already holds - no request ever
leaves this module:
  the sport's board records (PrizePicks, Underdog, and the sportsbook rows the NBA / NFL snapshots publish as records)
  the NBA / NFL snapshot's book rows (Hard Rock Bet and any other book the sports service keeps)
  every enabled extra book's board (Sleeper, Splash, HotStreak, DraftKings' reported lines, ...)
  the price-only comparison rows (Novig, Kalshi, Polymarket and every book supplemental_books stores, on every sport)
A line is {book, book_label, kind app|sportsbook|exchange, player, stat, period, line, line_type, price_kind, over, under,
seen_at, expires_at, link?} plus: id (the card this line opens, when it has one), main, p_over / p_under (Grader's printed chance at
exactly that line, only when a record on the board already carries it - never worked out here), side, grade.

True data only: same event, player, stat and period (workspace_market_edge.prop_key); a feed that is not current is left out, a
quote is dropped at its own expiry and at the event's lock, and a price that is not known is None, never 0.

"Better" (rank): the easier line first (Over lower, Under higher); on one line the better price, compared only between
sportsbooks' odds. A pick'em multiplier, a published chance, a Dabble price or an exchange ask (before fees) is never compared. Alternate rungs
(goblins, demons, ladders, one-sided boosts) are listed, never called better.

The board gets the count and the best line per side through workspace_market_edge (summarise), from this same index."""
import contextvars
import json
import os
import threading
import time

import background_turn
import book_providers as bp
import grade_every
import workspace_books as wb
import workspace_ev as we
from time import thread_time                             # its own name: tests replace this module's clock

FLAG = "SCOUT_BOOKS_ON_CARDS"
TTL, STALE_S, WAIT = 30, 60, 10
READY_S, WARM_S, AGAIN_S = 300, 200, 4           # ready-1223: ready() below
LASTS_S = 600
ROWS_S = 45                                      # price rows the board matched this recently are the card's too: no second build for them
MAX_OTHER = 24                                   # other rungs sent with a card, nearest to the main lines first
OK_STATES = (None, "ok", "fresh", "ready", "live")
EXCHANGES = ("novig", "kalshi", "polymarket")
SAME_BOOK = {"kalshi_props": "kalshi"}           # a second feed of one exchange: one book on the card and in every count
LEVEL = 0.3                                      # two sides further apart than this are a ladder rung, not a book's own line
WIDE_ASK = 1.15                                  # an exchange whose two asks cost more than this together has no usable price

_LOCK = threading.Lock()
_IDX = {}                                        # sport -> (index, built at)
_EXTRA = {}                                      # (sport, book) -> (body bytes, [line])
_BOARD = {}                                      # sport -> (records list, snapshot, [(prop key, line)])
_LISTED = {}                                     # sport -> (grade_every.reads_token, feed states, {(book, line id): (number of its text, prop key, line, until, td)})
_TAIL = {}                                       # sport -> (tail bytes, [line], read time, extra listing publication)
TURN_S = 30.0                                     # a background index lets a board pass finish first for at most this long
_MAKING = set()                                  # sports whose next index is being made behind a kept one
_BACKGROUND = threading.local()
_PRESSURE_UNTIL = 0.0                             # a denied index attempt applies to all optional index builds
_ONE = threading.Lock()                          # ... one after the other: never two at once beside members' requests


def on():
    return os.environ.get(FLAG, "1").strip().lower() not in ("0", "false", "off", "no")


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf")


def kind_of(book):
    if book in EXCHANGES:
        return "exchange"
    if book in we.APPS:
        return "app"
    return "app" if (bp.providers().get(book) or {}).get("kind") == "pickem" else "sportsbook"


def _ts(v):
    return wb._ts(v) if isinstance(v, str) else None


def _limit(book):
    """Seconds a sportsbook or exchange quote is shown after it was read (the limits the board and comparison rows use)."""
    import supplemental_quotes as sq
    from gradecore import fair
    return sq._AGE.get(book, 900) if book in EXCHANGES else fair.FRESHNESS_S["sportsbook"]


def _expiry(book, seen_at, lock, given=None):
    ends = [t for t in (lock, _ts(given)) if t is not None]
    if kind_of(book) != "app" or book in EXCHANGES:
        t = _ts(seen_at)
        if t is None:
            return 0.0                           # a quote with no read time is never shown
        ends.append(t + _limit(book))
    return min(ends) if ends else float("inf")


def _side(v, kind):
    """One side as the card prints it: {"offered": True, "price": number or None}; None = that side is not offered."""
    if not isinstance(v, dict) or v.get("offered") is not True:
        return None
    x = v.get({"ask": "ask", "multiplier": "payout"}.get(kind, "price"))
    ok = _num(x) and x > 0 and (kind != "decimal" or x > 1) and (kind not in ("ask", "chance") or x < 1)
    return {"offered": True, "price": round(float(x), 6) if ok else None}


def _chances(r, extra=False):
    """(p_over, p_under) exactly as that record's own card prints them (pb-2: scout.shown on a whole line), or (None, None)."""
    s = r.get("scout") or {}
    if s.get("chance_withheld") or (extra and (s.get("hold") and not (s.get("std") or {}).get("chance") or not s.get("side"))):
        return None, None
    d = s.get("shown") if isinstance(s.get("shown"), dict) else None
    d = d if d and d.get("basis") == "excl_push" and _num(d.get("p_push")) else s
    a, b = d.get("p_over"), d.get("p_under")
    return (round(float(a), 6) if _num(a) else None), (round(float(b), 6) if _num(b) else None)   # 6 places: a chance rounded twice printed 63.4% under a 63.5% head


def line_of(r, price_kind, *, open_id=None, extra=False, expires=None, main=None, sport=None):
    """A board-shaped record -> one contract line, or None when it has no number to show."""
    e, p, m, o, s = (r.get(k) or {} for k in ("event", "player", "market", "offer", "scout"))
    book, line = o.get("platform"), o.get("line")
    if not isinstance(book, str) or not _num(line):
        return None
    if book in we.APPS and (sport or r.get("sport")) in we.MARKET_SPORTS:
        # Bind the original payout before _newer can update the listing time.
        # _BOARD reuses these lines across reads, so store an absolute end.
        end = wb._app_deadline(r)
        if expires is not None:
            end = min(end, _ts(expires) or 0)
    else:
        lock = _ts(e.get("lock_utc") or e.get("start_utc"))
        end = _expiry(book, o.get("seen_at"), lock, expires if expires is not None else o.get("expires_at"))
    a, b = _side(o.get("over"), price_kind), _side(o.get("under"), price_kind)
    lt = m.get("line_type") or "standard"
    out = {"book": book, "book_label": o.get("platform_label") or book, "kind": kind_of(book), "player": p.get("name"),
           "stat": m.get("stat"), "period": m.get("period"), "line": float(line), "line_type": lt, "price_kind": price_kind,
           "over": a, "under": b, "seen_at": o.get("seen_at"), "expires_at": wb._iso(end) if end != float("inf") else None,
           "id": open_id, "main": bool(lt in ("standard", "main", "balanced", "book line") if main is None else main), "_end": end}
    po, pu = _chances(r, extra)
    if po is not None or pu is not None:
        out["p_over"], out["p_under"] = po, pu
    if s.get("grade") and not s.get("hold"):
        out["side"], out["grade"] = s.get("side"), s["grade"]
    link = o.get("link")
    if isinstance(link, str) and link.startswith("https://"):
        out["link"] = link
    return out


def _price_kind(book, o):
    """What the numbers on a board record are."""
    sides = [o.get(k) or {} for k in ("over", "under")]
    if any(_num(v.get("ask")) for v in sides):
        return "ask"
    if book in we.APPS or kind_of(book) == "app":
        if any(_num(v.get("price")) for v in sides):
            p = bp.providers().get(book) or {}
            return "chance" if p.get("implied_chance") == "price" else "raw" if p.get("price_comparable") is False else "decimal"
        return "multiplier"
    return "decimal"


def graded_on():
    """SCOUT_CARD_GRADED_0102=0: every line of the board is read again for its card after each grade, as before."""
    return os.environ.get("SCOUT_CARD_GRADED_0102", "1").strip().lower() not in ("0", "false", "off", "no")


def listed_on():
    """SCOUT_CARD_LISTED_0102=0 (or SCOUT_CARD_GRADED_0102=0): the period rows only the listing view has are unpacked and read again for
    every index, as before."""
    return os.environ.get("SCOUT_CARD_LISTED_0102", "1").strip().lower() not in ("0", "false", "off", "no")


class Graded:
    """cards-0102: what the board's grade wrote on each row, as far as a card's line prints it: its chances, side, letter and line type. The
    grade had just worked all of it out, and the index read every row a second time. Kept with that grade (grade_every._OUT) and gone
    with it. at: the clock the rows were read with. rows: {(book, line id): (where the row stands in the graded body, held_here, line
    type if the grade named another one, chances, side, letter)}; None = not to be used."""
    __slots__ = ("at", "rows")

    def __init__(self):
        self.at, self.rows = 0.0, {}

    def add(self, rec, new, a, b):
        try:
            o = rec["offer"]
            k = o["platform"], o["offer_id"]
            had = self.rows.get(k, k)
            self.rows[k] = None                  # two rows under one name, or one that cannot be noted: read again, as before
            if had is k or had and had[0] == a:
                self.rows[k] = self._note(rec, new, a, b)
        except Exception:                        # noqa: BLE001 - the same
            pass

    def again(self, rec, new):
        """The grade wrote this row a second time: that one counts."""
        try:
            o = rec["offer"]
            had = self.rows.get((o["platform"], o["offer_id"]))
        except Exception:                        # noqa: BLE001 - a row without a name was never noted, and a note never stops a grade
            return
        if had:
            self.add(rec, new, had[0], had[1])

    @staticmethod
    def _note(rec, new, a, b):
        if new["offer"] is not rec["offer"] or new["event"] is not rec["event"] or new["player"] is not rec["player"]:
            return None
        s, m, had = new.get("scout") or {}, new["market"], rec["market"]
        if m is not had and (m.get("stat"), m.get("period")) != (had.get("stat"), had.get("period")):
            return None
        side, grade = (s.get("side"), s["grade"]) if s.get("grade") and not s.get("hold") else (None, None)
        return (a, b, grade_every.held_here(rec), None if m is had else m.get("line_type") or "standard", *_chances(new), side, grade)


def _seen_cut(raw):
    """(the record's bytes before its offer's read time, that time, the bytes after it), or None."""
    i = raw.find(b'"seen_at":"', max(0, raw.find(b'"offer":{')))
    j = raw.find(b'"', i + 11) if i >= 0 else -1
    return None if j < 0 else (raw[:i], raw[i + 11:j].decode("ascii", "replace"), raw[j:])


def _noted(sport, r, raw, base):
    """(this row with what its grade printed on it, until when that stands), or None: then it is read as before. raw: the row's own bytes,
    which have to be the graded ones, all but the time the app last listed it; None: the graded body is this very board's."""
    try:
        return _noted_row(sport, r, raw, base)
    except Exception:                            # noqa: BLE001 - an odd row is read as before
        return None


def _noted_row(sport, r, raw, base):
    o = r.get("offer") or {}
    got = base["cards"].rows.get((o.get("platform"), o.get("offer_id")))
    if not got or raw == b"" or time.time() < base["cards"].at:      # the clock went back: another reading than the graded one
        return None
    a, b, held, kind, po, pu, side, grade = got
    seen = o.get("seen_at")
    if raw is not None:
        src = base["src"]
        if b - a != len(raw) or not src.startswith(raw, a):
            mine, theirs = _seen_cut(raw), _seen_cut(bytes(memoryview(src)[a:b]))
            if not mine or not theirs or mine[::2] != theirs[::2]:
                return None                      # another number, price, chance or forecast than the one graded
            seen = theirs[1]
    until = grade_every.stands_until(sport, r, base, seen, held)
    if not until:
        return None
    return dict(r, scout={"p_over": po, "p_under": pu, "side": side, "grade": grade},
                **({"market": dict(r["market"], line_type=kind)} if kind is not None else {})), until


def _bytes_of(sport, recs, s, base):
    """How a row of this board is compared with the graded one: a function row -> its bytes (None: no need to), or None where the two
    cannot be compared (a board read for another hold of the self-audit, or graded from another publication)."""
    import self_audit
    c, index, held = wb._PARSED.get(sport), (s or {}).get("index"), self_audit.holds_of(sport)
    if not c or c[1] is not recs or c[0] is not s.get("body") or c[2] != self_audit.gen():
        return None

    def at(r):
        o = r.get("offer") or {}
        k = o.get("platform"), o.get("offer_id")
        if held and (str(k[0]), str(k[1])) in held:
            return b""                           # its parsed copy hides what these bytes say
        raw = (index.get(k) or {}).get("rec")
        return raw if isinstance(raw, bytes) else b""
    if sport in ("nba", "nfl"):
        return at if isinstance(index, dict) else None
    return (lambda r: None) if base["src"] is s["body"] and not held else None


def _board(sport, recs, s, note_of=None):
    """note_of: a function row -> _noted() of it, where the grade's own words may stand for a second reading."""
    feeds = (s or {}).get("feeds") or {}
    for r in recs:                               # `recs` is the whole board, so every prop of it has its read (std-1)
        o = r.get("offer") or {}
        book = o.get("platform")
        if (r.get("event") or {}).get("status") == "started" or (r.get("state") or {}).get("kind") not in OK_STATES:
            continue
        if (feeds.get(book) or {}).get("state", "ok") != "ok":
            continue                             # the board hides a feed that is not current; so does the card
        note = note_of(r) if note_of else None
        x = line_of(note[0] if note and time.time() < note[1] else grade_every.member_row(sport, r), _price_kind(book, o), sport=sport,
                    open_id=f"{sport}|{book}|{o.get('offer_id')}")
        if x:
            yield _key(r), x


def _board_lines(sport, recs, s):
    """The board's own lines, worked out once per board build (the records list is replaced only by a new build)."""
    hit, made = _BOARD.get(sport), grade_every.mark(sport)
    if not hit or hit[0] is not recs or hit[1] is not s or hit[3] != made:
        base = grade_every.graded_board(sport, made) if graded_on() else None
        raw_of = _bytes_of(sport, recs, s, base) if base else None
        note_of = (lambda r: _noted(sport, r, raw_of(r), base)) if raw_of else None
        hit = _BOARD[sport] = (recs, s, _thin(list(_board(sport, recs, s, note_of) if note_of else _board(sport, recs, s))), made)
    return hit[2]


def _key(r):
    import workspace_market_edge as wme
    return wme.prop_key(r)


def _contracts(sport, s, stream=False):
    """{(prop key, line): Kalshi ticker} the NBA / NFL board lists itself."""
    if sport not in ("nba", "nfl"):
        return {}
    import workspace_sports
    return workspace_sports.exchange_tickers(sport, s, stream)


def _exchange_lines(sport, s, now, stream=False):
    """Those contracts at their newest reading: the price the board's own Kalshi row shows, and no line for one that is gone. Without Kalshi's
    live stream: whether such a line stands here decides if the tab's line, with its letter, does (_streamed lays the stream over it)."""
    if _contracts(sport, s, stream):
        import workspace_sports
        for ticker, r in workspace_sports.exchange_now(sport, s, now, stream):
            x = line_of(dict(r, market=dict(r["market"], line_type="alternate")), "ask", extra=True)
            if x:
                yield _key(r), dict(x, _contract=ticker)


def _snapshot_rows(sport, recs, s):
    """The book rows the NBA / NFL snapshot keeps beside its records (Hard Rock Bet, ladder rungs, exchanges)."""
    index = (s or {}).get("index") or {}
    seen, listed = {}, _contracts(sport, s)
    for r in recs if index else ():
        o = r.get("offer") or {}
        x = index.get((o.get("platform"), o.get("offer_id")))
        books = x.get("books") if isinstance(x, dict) else None
        if not books:
            continue
        pk = _key(r)
        for b in list(books[0]) + list(books[1]):
            if not _num(b.get("line")) or b.get("kind") in (None, "none"):
                continue
            k = pk, we.base_book(b.get("platform")), float(b["line"])
            t = _ts(b.get("seen_at")) or 0.0
            if k not in seen or t > seen[k][0]:
                seen[k] = (t, b, r)
    for (pk, book, line), (_t, b, r) in seen.items():
        if book == "kalshi" and (pk, line) in listed:
            continue                             # _exchange_lines has it
        exch = b.get("kind") == "mid" or book in EXCHANGES
        if exch:
            bid, ask = we._exchange(b.get("over"))
            sides = {"over": {"offered": _num(ask) and 0 < ask < 1, "ask": ask},
                     "under": {"offered": _num(bid) and 0 < bid < 1, "ask": 1 - bid if _num(bid) else None}}
        else:
            sides = {k: {"offered": we._num(b.get(k)) is not None, "price": we._num(b.get(k))} for k in ("over", "under")}
        if not (sides["over"]["offered"] or sides["under"]["offered"]):
            continue
        rec = {"event": r.get("event"), "player": r.get("player"),
               "market": dict(r.get("market") or {}, line_type="alternate" if b.get("variant") in ("ladder_rung", "alternate") else "standard"),
               "offer": dict(sides, platform=book, platform_label=we._label(book), line=line, seen_at=b.get("seen_at"))}
        x = line_of(rec, "ask" if exch else "decimal")
        if x:
            yield pk, x


def live_on():
    """SCOUT_CARD_LIVE_PRICES=0: a sportsbook's prices on a card are the last full board's, as before."""
    return os.environ.get("SCOUT_CARD_LIVE_PRICES", "1").strip().lower() not in ("0", "false", "off", "no")


def _live(srv, sport, recs, s, now):
    """{(prop key, book): (read at, {line: (over, under, variant)}, a record of that prop)} from the last complete read of each NBA /
    NFL game at FanDuel, BetRivers, Bovada and Hard Rock Bet (fresh-1223). The books job saves it within a minute of the read; the full
    board carries the same prices 10 to 20 minutes later. A read that came back incomplete has no rows and changes nothing. No request
    to a book."""
    if sport not in ("nba", "nfl") or not live_on():
        return {}
    import workspace_live_prices as live
    groups = live.active(srv, sport, now)
    index = (s or {}).get("index") or {}
    if not groups or not index:
        return {}
    props = {}                                   # (event, player, stat, scope) as the books job names them -> (prop key, a record)
    for r in recs:
        o = r.get("offer") or {}
        x = index.get((o.get("platform"), o.get("offer_id"))) or {}
        k = x.get("e"), x.get("pid"), x.get("st"), x.get("scope")
        if x.get("started") or not all(k) or k[3] not in live._SCOPES:
            continue
        pk = _key(r)
        if k not in props:
            props[k] = pk, r
        elif props[k] and props[k][0] != pk:
            props[k] = None                      # two props under one name: neither is touched
    games, out = {}, {}
    for k, v in props.items():
        if v:
            games.setdefault(k[0], []).append((k[1:], v))
    for (book, event), (at, rows) in groups.items():
        read = {} if rows else None
        for raw in rows:
            got = live._revision(raw)
            if got is None:
                read = None                      # a row that cannot be read: nothing of this read is used
                break
            (player, stat, scope, line), value = got
            lines = read.setdefault((player, stat, scope), {})
            lines[line] = None if line in lines and lines[line] != value else value
        for name, (pk, r) in games.get(event, ()) if read is not None else ():
            out[pk, we.base_book(book)] = at, {n: v for n, v in read.get(name, {}).items() if v is not None}, r
    return out


def _newer(pairs, fresh, done):
    """The board's lines with a sportsbook's prices from its last read of the game where that read is newer; a number its main line has
    left is left out. An app's line carries the time the app last listed it and the payout it shows now, and leaves when the app took it
    down. `done` collects what was brought up to date."""
    import workspace_listings as wl
    for pk, x in pairs:
        if x["id"] and x["book"] in wl.APPS:
            lg, book, rid = x["id"].split("|", 2)
            again, pays = wl.confirmed(lg, book, rid), wl.payout(lg, book, rid)
            if again and int(again) > (_ts(x["seen_at"]) or 0):
                x = dict(x, seen_at=wb._iso(int(again)))
                if pays:
                    x.update({k: _side({"offered": True, "payout": p}, "multiplier") for k, p in zip(("over", "under"), pays) if x[k]})
            if not wl.gone(lg, book, rid):
                yield pk, x
            continue
        got = fresh.get((pk, we.base_book(x["book"]))) if x["kind"] == "sportsbook" else None
        if not got or (_ts(x["seen_at"]) or 0) >= got[0]:
            yield pk, x
            continue
        value = got[1].get(x["line"])
        if value is None:
            if any(v[2] == "main" for v in got[1].values()):
                continue                         # its main number is another one now
            # The books job leaves a number out when a book lists it in two markets, and says nothing of it: this price stays until it
            # is half an hour old, as it did before.
            yield pk, x
            continue
        lock = _ts((got[2].get("event") or {}).get("lock_utc") or (got[2].get("event") or {}).get("start_utc"))
        seen = wb._iso(got[0])
        end = _expiry(x["book"], seen, lock)
        done.add((pk, we.base_book(x["book"]), x["line"]))
        yield pk, dict(x, over=_price(value[0]), under=_price(value[1]), seen_at=seen, expires_at=wb._iso(end), _end=end)


def _price(p):
    return _side({"offered": p is not None, "price": p}, "decimal")


def _live_rows(fresh, done):
    """The lines of those reads the last full board did not have yet (a moved number, a prop put up since)."""
    for (pk, book), (at, lines, r) in fresh.items():
        for line, (over, under, variant) in lines.items():
            if (pk, book, line) in done:
                continue
            sides = {k: {"offered": p is not None, "price": p} for k, p in (("over", over), ("under", under))}
            x = line_of({"event": r.get("event"), "player": r.get("player"),
                         "market": dict(r.get("market") or {}, line_type="standard" if variant == "main" else "alternate"),
                         "offer": dict(sides, platform=book, platform_label=we._label(book), line=line, seen_at=wb._iso(at))}, "decimal")
            if x:
                yield pk, x


def _as_exchange(o, book):
    """That feed's offer as the exchange's own: its contract prices are asks, under the exchange's rules (time limit, far rungs)."""
    sides = {k: {"offered": (o.get(k) or {}).get("offered") is True, "ask": (o.get(k) or {}).get("price")} for k in ("over", "under")}
    return dict(o, platform=book, tab=o.get("platform"), **sides)      # tab: whose list it is from (grade_every._kalshi_form)


def _extra_lines(srv, sport):
    """Every enabled extra book on this sport, from the shared copy its own tab reads (parsed once per build)."""
    for pid in bp.enabled_ids():
        p = bp.providers().get(pid) or {}
        if sport not in (p.get("sports") or ()) or p.get("source") == "sports_service":
            continue                             # a sports-service book is already on the snapshot
        try:
            st, body = wb.board(srv, sport, pid)
        except Exception:                        # noqa: BLE001 - one book failing never hides the others
            continue
        if st != 200:
            continue
        hit, made = _EXTRA.get((sport, pid)), grade_every.mark(sport)
        if not hit or hit[0] is not body or hit[2] != made:
            doc, rows = json.loads(body), []
            if (doc.get("feed") or {}).get("state") == "ok":
                recs = [r for r in doc.get("records") or () if (r.get("event") or {}).get("status") != "started"]
                if pid in SAME_BOOK:
                    recs = [dict(r, offer=_as_exchange(r.get("offer") or {}, SAME_BOOK[pid])) for r in recs]
                for r, seen in zip(recs, grade_every.member_rows(sport, recs)):
                    o = r.get("offer") or {}
                    oid = o.get("offer_id")
                    x = line_of(seen, _price_kind(pid, o), open_id=f"{sport}|{pid}|{oid}", extra=True,
                                main=(r.get("market") or {}).get("line_type") != "alternate")
                    if not x:
                        continue
                    if (r.get("extra") or {}).get("contract"):
                        x["_contract"] = r["extra"]["contract"]
                    if (r.get("extra") or {}).get("reference_only"):
                        x["reported"] = True     # DraftKings through ESPN: the number is known, whose price is whose is not
                    rows.append((_key(r), x))
            hit = _EXTRA[(sport, pid)] = (body, _thin(rows), made)
        yield from hit[1]


def _thin(pairs):
    """mem-1223: the kept lines with equal texts and prices once (nobody writes into a side; a line itself stays its own)."""
    import spent
    spent.equal([x for _, x in pairs], ())
    return pairs


def attached(srv, sport, s, retry=None):
    """The bytes of every price-only row matched to this board, brought up to date first through the board's own shared attach (one
    build per sport at a time, the very body the board route passes): a card opened minutes after the last board read has them too.
    None = no row now; False = the inputs changed during that build and the next one comes in seconds."""
    import supplemental_quotes as sq
    import workspace_api as api
    if not s or s.get("body") is None:
        return None
    c = sq.CACHE.get(sport)
    if c and len(c) > 7 and c[7] and 0 <= time.time() - c[3] < ROWS_S and time.time() < c[6]:
        return c[7]                              # Dec 23, 2026: matched seconds ago for the board itself. Not once more for the card: that
    shown = s                                    # build named the board of before and held up the next board's own prices
    if sport in ("nba", "nfl"):
        if not s.get("exchange_on"):
            return None
        import workspace_listings
        shown = workspace_listings.view(srv, sport, s) or s
    body = api._member_body(sport, shown["body"], s)
    sq.attach(sport, s, body)
    c = sq.CACHE.get(sport)
    now = time.time()
    if not c or len(c) < 8 or now >= c[6]:
        return None
    # Only the exact failed attachment has a known retry window. A published
    # empty tail (b"") is a real answer. A replacement board may already differ.
    if (retry is not None and c[7] is None and c[0] is body and c[5] is body
            and c[3] <= now < c[4] <= c[3] + sq.NEGATIVE_S):
        retry["retry_until"] = c[4]
    return c[7] if c[7] is not None else False


def _comparison_lines(srv, sport, s, now):
    """The price-only rows matched to this board (supplemental_quotes): every source the books store holds."""
    tail, hit, at = attached(srv, sport, s), _TAIL.get(sport), now
    if tail is False:                            # between two builds: the last rows, each still cut at its own expiry
        tail, at = (hit[0], hit[2]) if hit and 0 <= now - hit[2] < STALE_S else (None, now)
    elif not tail:                               # an empty publication cancels the busy-reader fallback
        _TAIL.pop(sport, None)
    if not tail:
        return
    source = None
    if sport == "nfl":
        import supplemental_quotes as sq
        c = sq.CACHE.get(sport)
        if (c and len(c) > 7 and c[7] is tail and c[2] and len(c[2]) == 5
                and sq._has_listing(c[2][4]) and c[2][4][-1][1] == s.get("gen")):
            source = c[2][4]
    if not hit or hit[0] != tail or len(hit) < 4 or hit[3] != source:
        doc, rows = json.loads(b"{" + tail[1:] + b"}"), []
        for r in (doc.get("novig_rows") or []) + (doc.get("comparison_rows") or []):
            x = line_of(r, r["offer"].get("price_kind") or "decimal", main=not r.get("price_only"))
            if x:
                if r.get("sleeper_listing_only"):
                    # A listing does not outlive either input. Keep the original
                    # generation on the line, including during stale-index reads.
                    if not source:
                        continue
                    x["_sleeper_listing"] = source
                rows.append((_key(r), x))
        hit = (tail, _thin(rows))
    hit = _TAIL[sport] = (hit[0], hit[1], at, source)
    yield from hit[1]


def _touchdowns(sport, records):
    """Props of the touchdown stat that hold a "Rush + Rec TDs" offer. A book's scorer line also counts a return touchdown, and the
    board keeps both under one stat, so no book's scorer line is put beside it."""
    return {_key(r) for r in records if (r.get("market") or {}).get("stat") == "rush_rec_td"
            and not str(r["market"].get("stat_label") or "").casefold().startswith("anytime td")} if sport in ("nfl", "cfb") else set()


def _listing_records(sport, now):
    """The period lines the app-listing view adds to the NBA / NFL board (ids i-...): their cards show the same block."""
    import workspace_listings as wl
    v = wl.LIVE.get(sport)
    if not v or not now < v.get("stop", 0):
        return []
    out = []
    for (_book, rid), entry in (v.get("cards") or {}).items():
        if str(rid).startswith("i-"):
            try:
                out.append(json.loads(entry[0]))
            except (ValueError, TypeError, IndexError):
                continue
    return out


def _listed(sport, s):
    """cards-0102: (the lines of those period rows, the props of theirs no scorer line belongs to), or None: then they are read as before. A
    row is unpacked, graded and worded once, and again when its text, the grade, a feed's state or the board changed, or one of its own
    clocks ran out. They were all made anew for every index: 4,400 NFL rows every 30 seconds."""
    import workspace_listings as wl
    v = wl.LIVE.get(sport)
    base = grade_every.graded_board(sport, grade_every.mark(sport)) if v and listed_on() and graded_on() else None
    if not base or not time.time() < v.get("stop", 0):
        _LISTED.pop(sport, None)
        return None
    try:
        return _listed_lines(sport, s, v, base)
    except Exception as e:                       # noqa: BLE001 - read as before
        print("[card-books]", sport, "period rows", type(e).__name__, str(e)[:120], flush=True)
        return None


def _listed_lines(sport, s, v, base):
    by = grade_every.reads_token(sport, base), {k: (f or {}).get("state", "ok") for k, f in ((s or {}).get("feeds") or {}).items()}
    hit = _LISTED.get(sport)
    had, kept, new = hit[1] if hit and hit[0] == by else {}, {}, []
    for k, entry in (v.get("cards") or {}).items():
        if not str(k[1]).startswith("i-"):
            continue
        try:
            number = hash(entry[0])
        except (TypeError, IndexError):
            continue
        got = had.get(k)
        if not got or got[0] != number or not base["cards"].at <= time.time() < got[3]:
            try:
                r = json.loads(entry[0])
            except (ValueError, TypeError):
                continue
            note = _noted(sport, r, entry[0], base)
            line = next(iter(_board(sport, [r], s, lambda _r, note=note: note)), None)
            got = number, _key(r), line and line[1], note[1] if note else 0.0, bool(_touchdowns(sport, [r]))
            new.append(got)
        kept[k] = got
    _thin([(g[1], g[2]) for g in new if g[2]])
    _LISTED[sport] = by, kept
    return [(g[1], g[2]) for g in kept.values() if g[2]], {g[1] for g in kept.values() if g[4]}


def _skew(x):
    """How far a rung is from even: the book's main line is its most balanced one."""
    a, b = (x[k] and x[k]["price"] for k in ("over", "under"))
    if not x["over"] or not x["under"]:
        return 9.0
    if a is None or b is None:
        return 0.0 if x["price_kind"] == "multiplier" else 5.0
    if x["price_kind"] == "decimal":
        return abs(1 / a - 1 / b)
    return abs(a - b)


def _even(x):
    """How far a one-sided price is from an even chance, from 0 to 0.5."""
    p = next((x[k]["price"] for k in ("over", "under") if x[k] and x[k]["price"] is not None), None)
    return 0.5 if p is None or x["price_kind"] not in ("decimal", "ask") else abs((1 / p if x["price_kind"] == "decimal" else p) - 0.5)


def _ordinary(x):
    """This is that book's own two-sided line, or an app's standard line."""
    return x["main"] and (_skew(x) <= LEVEL or x["kind"] == "app" and x["line_type"] == "standard")


def _mains_before(lines):
    """Mark one main line per book in place: its own standard line, else its most balanced two-sided rung, else (a one-sided ladder:
    goals, longest gains, "N or more") the rung at the line the other books use. _at = the line is that common one."""
    by, own = {}, []
    for x in lines:
        by.setdefault(x["book"], []).append(x)
    for xs in by.values():
        c = [x for x in xs if _ordinary(x)]
        if c:
            own.append(min(c, key=lambda x: (round(_skew(x), 4), x["line"]))["line"])
    if not own:
        own = [min(xs, key=lambda x: (not x["main"], _even(x), x["line"]))["line"] for xs in by.values()]
    own.sort()
    mid = own[(len(own) - 1) // 2]
    for xs in by.values():
        best = min(xs, key=lambda x: (not x["main"], not _ordinary(x), round(_skew(x), 4) if _ordinary(x) else 0.0,
                                      abs(x["line"] - mid), _even(x), x["line"]))
        for x in xs:
            x["main"], x["_at"] = x is best, x["line"] == mid
    return lines


def _marks():
    """SCOUT_CARD_MAINS_0102=0: a line's skew is worked out for every question about it, as before (_mains_before). The same marks."""
    return _mains if os.environ.get("SCOUT_CARD_MAINS_0102", "1").strip().lower() not in ("0", "false", "off", "no") else _mains_before


def _mains(lines):
    """_mains_before with each line's skew worked out once, and nothing compared for a prop with one line (two of three)."""
    if len(lines) == 1:
        lines[0]["main"] = lines[0]["_at"] = True
        return lines
    by, own = {}, []
    for x in lines:
        skew = _skew(x)
        own_line = x["main"] and (skew <= LEVEL or x["kind"] == "app" and x["line_type"] == "standard")      # = _ordinary(x)
        by.setdefault(x["book"], []).append((x, own_line, round(skew, 4)))
    for xs in by.values():
        c = [(skew, x["line"]) for x, ordinary, skew in xs if ordinary]
        if c:
            own.append(min(c)[1])
    if not own:
        own = [min((not x["main"], _even(x), x["line"]) for x, _, _ in xs)[2] for xs in by.values()]
    own.sort()
    mid = own[(len(own) - 1) // 2]
    for xs in by.values():
        best = xs[0][0] if len(xs) == 1 else min(xs, key=lambda v: (not v[0]["main"], not v[1], v[2] if v[1] else 0.0,
                                                                    abs(v[0]["line"] - mid), _even(v[0]), v[0]["line"]))[0]
        for x, _, _ in xs:
            x["main"], x["_at"] = x is best, x["line"] == mid
    return lines


def collect(srv, sport, recs, s, now):
    """{prop key: [line]} over every source. A later source never repeats a book and line an earlier one already has."""
    out, seen, listed = {}, {}, _listed(sport, s)
    listing = _listing_records(sport, now) if listed is None else ()
    other_td = _touchdowns(sport, list(recs) + listing) if listed is None else _touchdowns(sport, recs) | listed[1]
    try:
        fresh, done = _live(srv, sport, recs, s, now), set()
    except Exception as e:                       # noqa: BLE001 - the last full board's prices stay
        print("[card-books]", sport, "live prices", type(e).__name__, str(e)[:120], flush=True)
        fresh, done = {}, set()

    def add(pairs):
        for pk, x in pairs:
            if now >= x["_end"] or x["kind"] != "app" and pk in other_td:
                continue
            if (sport in we.MARKET_SPORTS and x["book"] in we.APPS and x["seen_at"] is not None
                    and not 0 < (wb._ts(x["seen_at"]) or 0) <= now):
                continue
            k = (pk, x["book"], x["line"])
            old = seen.get(k)
            if old is not None:
                # one book and line twice on the board (a standard and a boosted offer): both stay when their type differs
                if x["id"] is None or old["id"] is None or old["line_type"] == x["line_type"]:
                    continue
                if x["kind"] != "app":           # a book's total and its "N or more" at one number are one line: the total stays
                    if x["main"] and not old["main"]:
                        old.clear()
                        old.update(x)
                    continue
            seen[k] = y = dict(x)
            out.setdefault(pk, []).append(y)
    names = iter(("app rows", "listing rows", "snapshot rows", "live prices", "exchanges", "app tabs", "price rows"))   # for the admin page
    for source in (lambda: _newer(_board_lines(sport, recs, s), fresh, done), lambda: _board(sport, listing, s) if listed is None else listed[0],
                   lambda: _newer(_snapshot_rows(sport, recs, s), fresh, done), lambda: _live_rows(fresh, done), lambda: _exchange_lines(sport, s, now),
                   lambda: _extra_lines(srv, sport), lambda: _comparison_lines(srv, sport, s, now)):
        part = thread_time()
        try:
            add(source())
        except Exception as e:                   # noqa: BLE001 - one source failing never hides the others
            print("[card-books]", sport, type(e).__name__, str(e)[:120], flush=True)
        grade_every.count_work(sport, "card lines: " + next(names, "more"), thread_time() - part)
    mark = _marks()
    for lines in out.values():
        reads = {}
        for x in sorted(lines, key=lambda x: x["book"] not in we.APPS):   # a line without its own read: the read at that number
            if x["id"] and (x.get("p_over") is not None or x.get("p_under") is not None):
                reads.setdefault(x["line"], x)
        for x in lines:
            got = reads.get(x["line"])
            if got and not x["id"] and not x.get("_sleeper_listing"):
                x["p_over"], x["p_under"] = got.get("p_over"), got.get("p_under")
                if sport in we.MARKET_SPORTS and got["book"] in we.APPS and got["_end"] < x["_end"]:
                    x["_read_until"] = got["_end"]
        mark(lines)
    try:
        _streamed(sport, s, now, out)
    except Exception as e:                       # noqa: BLE001 - the live stream is optional, the card is not
        print("[card-books]", sport, "stream", type(e).__name__, str(e)[:120], flush=True)
    return out


def _streamed(sport, s, now, out):
    """kalshi-live-1230: Kalshi's live stream over a card that is otherwise finished. The board's own Kalshi lines, which have no letter, take
    a newer price or leave with a contract that closed; one the card has no line for is added beside the others, never as Kalshi's
    main line while it has one. A line with an id (the Kalshi tab's, with its letter and chance) is not touched."""
    if sport not in ("nba", "nfl") or not bp.kalshi_streaming():
        return
    fresh, new, names = {(pk, x["_contract"]): x for pk, x in _exchange_lines(sport, s, now, True)}, {}, _contracts(sport, s, True)
    for pk, lines in out.items():
        for x in [x for x in lines if x["book"] == "kalshi" and not x["id"]]:
            contract = x.get("_contract") or names.get((pk, x["line"]))
            y, seen = fresh.get((pk, contract)), _ts(x["seen_at"]) or 0
            if y is not None and (x.get("_contract") or (_ts(y["seen_at"]) or 0) > seen):
                x.update({k: y[k] for k in ("over", "under", "seen_at", "expires_at", "_end")}, _contract=contract)
                continue
            if not x.get("_contract") and not bp.kalshi_gone(contract, seen, now):
                x["_contract"] = contract        # the board's own copy, of which the stream said nothing newer
                continue
            lines.remove(x)
            rest = [z for z in lines if z["book"] == "kalshi"]
            if x["main"] and rest:
                min(rest, key=lambda z: (_skew(z), abs(z["line"] - x["line"]), z["line"]))["main"] = True
    for (pk, _), y in fresh.items():
        if now < y["_end"] and not any(x["book"] == "kalshi" and x["line"] == y["line"] for x in out.get(pk) or ()):
            new.setdefault(pk, []).append(dict(y))
    for pk, rows in new.items():
        lines = out.setdefault(pk, [])
        had = any(x["book"] == "kalshi" for x in lines)
        for x in _marks()(rows):
            x["main"], x["_at"] = x["main"] and not had, False
            got = next((y for y in lines if y["id"] and y["book"] in we.APPS and y["line"] == x["line"] and y.get("p_over") is not None), None)
            if got:                              # as every line without its own read: the app's chance at this number, for as long as it stands
                x["p_over"], x["p_under"], x["_read_until"] = got["p_over"], got.get("p_under"), got["_end"]
        lines.extend(rows)


def index(srv, sport):
    """The sport's index, one build every TTL s for every member (single flight, last copy served while the next is built)."""
    def compute():
        now, cpu = time.time(), thread_time()
        recs, s = wb.records(srv, sport)
        if recs is None:
            return 503, b""
        import workspace_api
        part = thread_time()
        grade_every.count_work(sport, "card lines: the board's rows", part - cpu)
        workspace_api.std_ready(srv, sport)
        grade_every.count_work(sport, "card lines: the board's grade", thread_time() - part)
        # A quote may have arrived while we waited for the board. Do not
        # restamp the publication, only check the inputs at collection time.
        built = collect(srv, sport, recs, s, time.time() if sport in we.MARKET_SPORTS else now)
        with _LOCK:
            _IDX[sport] = (built, now)
        grade_every.count_work(sport, "card lines index", thread_time() - cpu)
        return 200, str(now).encode()
    key = ("ws_card_books", sport)
    if getattr(_BACKGROUND, "preparing", False) and hasattr(srv, "shared_refresh"):
        # This is already the refresh thread. Do not schedule a detached copy,
        # release its reservation and immediately wait on it from the next pass.
        # A concurrent real reader owns its key until it finishes.
        srv.shared_refresh(key, compute, TTL, TTL)
        return None
    st, _ = srv.shared(key, compute, ttl=TTL, wait=WAIT, stale=STALE_S)
    got = _IDX.get(sport)
    return got[0] if st == 200 and got else None


def ready_on():
    """SCOUT_CARD_LINES_READY=0: the first card after a quiet minute waits until every book's board is made, as before."""
    return os.environ.get("SCOUT_CARD_LINES_READY", "1").strip().lower() not in ("0", "false", "off", "no")


def ready(srv, sport):
    """(index, made at) for a card and the board's summary: the kept copy at once while it is under READY_S old, and its replacement is
    made behind it (15.4 s for the first NBA card after a quiet minute, Dec 23; every line is still cut at its own expiry). Without one:
    the read of before."""
    got = _IDX.get(sport)
    if got and ready_on() and 0 <= time.time() - got[1] <= READY_S:
        prepare(srv, sport)
        return got
    try:
        idx = index(srv, sport)
    except getattr(srv, "SharedWaitTimeout", ()):
        # The producer keeps running. It may have published as this reader timed out.
        idx = None
    current = _IDX.get(sport)
    # A shared success token is not a dated copy. Take the rows and time from one
    # publication, including a replacement that arrived while we waited.
    if current and 0 <= time.time() - current[1] <= READY_S:
        if current[0] is idx or (current is not got and ready_on()):
            return current
    return None, 0.0


def prepare(srv, sport, older=TTL):
    """Make the sport's next index in the background when the kept one is `older` s old or there is none; one at a time per sport."""
    got = _IDX.get(sport)
    if not on() or not ready_on() or got and time.time() - got[1] < older:
        return False
    with _LOCK:
        if sport in _MAKING or time.monotonic() < _PRESSURE_UNTIL:
            return False
        _MAKING.add(sport)

    def run():
        global _PRESSURE_UNTIL
        try:
            with background_turn.turn(TURN_S), _ONE:
                with background_turn.allocation(440, optional=True, kind="cards") as admitted:
                    if not admitted:
                        # Avoid starting another refused thread for each reader of the kept copy.
                        with _LOCK:
                            _PRESSURE_UNTIL = time.monotonic() + 1.0
                    else:
                        _BACKGROUND.preparing = True
                        try:
                            index(srv, sport)
                        finally:
                            _BACKGROUND.preparing = False
        except Exception as e:                   # noqa: BLE001 - the kept copy stands; the next ask tries again
            print("[card-books]", sport, "not made", type(e).__name__, str(e)[:120], flush=True)
        finally:
            with _LOCK:
                _MAKING.discard(sport)
    try:
        threading.Thread(target=contextvars.copy_context().run, args=(run,), name="card-lines", daemon=True).start()
    except BaseException:                        # no thread under load: the kept copy stands
        with _LOCK:
            _MAKING.discard(sport)
        return False
    return True


def counts(srv, sport, now):
    """{prop key: {book: its main line}} of every book that lists it, for a book's own tab: the count and the main line its card
    prints. {} when the index cannot be read."""
    try:
        idx = (ready(srv, sport)[0] if on() else None) or {}
        if sport in we.MARKET_SPORTS:
            now = max(now, time.time())
        return {pk: {x["book"]: x["line"] for x in lines if x["main"] and now < x["_end"]} for pk, lines in idx.items()}
    except Exception:                            # noqa: BLE001 - the tab's rows never depend on it
        return {}


# ------------------------------------------------------------------------------------------------------------------- ranking

def _cost(x, side):
    """What $1 of return costs at a sportsbook's decimal odds. None for every other unit (an exchange ask is before its fees)."""
    v = (x[side] or {}).get("price")
    return 1.0 / v if v is not None and x["kind"] == "sportsbook" and x["price_kind"] == "decimal" else None


def _wide(x):
    a, b = (((x[k] or {}).get("price")) for k in ("over", "under"))
    return x["price_kind"] == "ask" and (a is None or b is None or a + b > WIDE_ASK)


def usable(x, side):
    """This line can be called a better line on this side: the book's main line, offered on this side, on ordinary terms."""
    if not x["main"] or not x[side] or x.get("_sleeper_listing") or _wide(x):
        return False
    if x["line_type"] not in ("standard", "main", "balanced", "book line", "alternate"):
        return False                             # goblins, demons, promos and one-sided boosts pay differently
    if x["line_type"] == "alternate" or x["price_kind"] == "ask":
        return _skew(x) <= LEVEL or bool(x.get("_at"))   # a far ladder rung is not that book's line, whatever its number
    a, b = ((x[k] or {}).get("price") for k in ("over", "under"))
    if x["price_kind"] == "multiplier" and a and b:
        return abs(a - b) / max(a, b) <= 0.4     # a lopsided multiplier prices a different pick
    return True


def rank(lines, side, now):
    """(main lines best first, other rungs, verdict) for one side. verdict: {"kind": "only"|"same"|"offered"|"better"|"price", "line", "books":
    [labels at the best line], "book" the one to name, "price": {"book", "price", "price_kind"} the best comparable price there}."""
    live = [x for x in lines if now < x["_end"]]
    up = side == "under"

    def order(x):
        c = _cost(x, side)
        return (not usable(x, side), not x[side], -x["line"] if up else x["line"], c is None, c or 0.0, x["book_label"].lower())
    mains = sorted((x for x in live if x["main"]), key=order)
    lo = min((x["line"] for x in mains), default=0.0)
    hi = max((x["line"] for x in mains), default=0.0)
    other = sorted((x for x in live if not x["main"]),
                   key=lambda x: (max(lo - x["line"], x["line"] - hi, 0.0), x["book_label"].lower(), x["line"]))[:MAX_OTHER]
    good = [x for x in mains if usable(x, side)]
    if len({x["line"] for x in mains}) == 1:
        good = good or mains                     # one number everywhere: nothing is compared, whatever the terms
    if not good:
        return mains, other, None
    top = [x for x in good if x["line"] == good[0]["line"]]
    kind = ("only" if len(mains) == 1 else "same" if all(x["line"] == top[0]["line"] for x in mains)
            else "better" if any(x["line"] != top[0]["line"] for x in good) else "price")
    v = {"kind": kind, "line": top[0]["line"], "book": top[0]["book"], "label": top[0]["book_label"], "books": [x["book"] for x in top]}
    priced = [x for x in top if _cost(x, side) is not None]
    if len(priced) > 1 and _cost(priced[-1], side) - _cost(priced[0], side) > 1e-6:
        v["price"] = {"book": priced[0]["book"], "label": priced[0]["book_label"], "price": priced[0][side]["price"],
                      "price_kind": priced[0]["price_kind"]}
    elif kind == "price":
        v = None                                 # the only other numbers are far rungs, never compared: nothing is claimed
    # One number everywhere, but a book that does not take this side is no "same": name the ones that do.
    if v and kind == "same" and any(not x[side] and not x.get("reported") for x in mains):
        have = [x for x in mains if x[side]]
        if not have:
            return mains, other, None
        v.update(kind="offered", book=have[0]["book"], label=have[0]["book_label"], books=[x["book"] for x in have])
        if any(x.get("reported") for x in mains):
            v["unsure"] = True                   # a book whose sides are not known is there too: nobody is "only"
    return mains, other, v


def _trackable(srv, sport, lines, now):
    import book_track
    try:
        return book_track.mark(srv, sport, lines, now)
    except Exception:                            # noqa: BLE001 - the lines are shown without the button
        return set()


def _public(x):
    row = {k: v for k, v in x.items() if v is not None and not k.startswith("_")}
    if "_read_until" in x and ("p_over" in row or "p_under" in row):
        row["chance_until"] = wb._iso(x["_read_until"])
    return row


def _still_listed(x, now):
    """An app move or provider withdrawal beats every card cache."""
    if wb.withdrawn(x.get("book")) or x.get("_contract") and bp.kalshi_gone(x["_contract"], _ts(x["seen_at"]), now, stream=not x["id"]):
        return False
    if not x.get("_sleeper_listing"):
        return True
    try:
        import supplemental_quotes as sq
        board = _BOARD.get("nfl")
        source = x["_sleeper_listing"]
        return bool(board and board[1].get("gen") == source[-1][1] and source == sq._sleeper_input("nfl", now))
    except Exception:
        return False


def card(srv, sport, prop, now=None):
    """The card's Lines block for one prop: {"lines": [...], "over": {"order": [i], "say"}, "under": {...}, "books": n}."""
    idx, made = ready(srv, sport)
    if idx is None:
        return 503, {"error": "lines_unavailable"}
    old = ready_on() and time.time() - made >= TTL
    now = time.time() if now is None else now
    lines = [x for x in idx.get(prop) or () if now < x["_end"] and _still_listed(x, now)]
    # A longer-lived sportsbook price can outlast the app whose displayed
    # chance it borrowed. Keep that chance only with an exact live read.
    for i, x in enumerate(lines):
        if "_read_until" in x and now >= x["_read_until"] and not any(
                y.get("id") and y["line"] == x["line"] and y.get("p_over") == x.get("p_over")
                and y.get("p_under") == x.get("p_under") for y in lines):
            lines[i] = dict(x, p_over=None, p_under=None)
    keep, doc = [], {"sport": sport, "prop": prop, "as_of": wb._iso(now), "ttl": TTL}
    if old:
        doc["again"] = AGAIN_S                   # the next copy is being made: the card asks once more in this many seconds
    at = {}
    for side in ("over", "under"):
        mains, other, say = rank(lines, side, now)
        for x in mains + other:
            if id(x) not in at:
                at[id(x)] = len(keep)
                keep.append(x)
        doc[side] = {"order": [at[id(x)] for x in mains], "say": say}
        doc.setdefault("other", [at[id(x)] for x in other])
    can = _trackable(srv, sport, keep, now)
    doc["books"] = len({x["book"] for x in keep if x["main"]})
    doc["lines"] = [dict(_public(x), **({"track": True} if id(x) in can else {})) for x in keep]
    return 200, doc


# ------------------------------------------------------------------------------------------------------ the board's own summary

def _text(x, side):
    v = (x[side] or {}).get("price")
    if v is None or x["price_kind"] not in ("decimal", "ask", "multiplier") or (x["price_kind"] == "multiplier" and abs(v - 1) < 1e-9):
        return None
    return f"{v:.2f}x" if x["price_kind"] == "multiplier" else f"{v:.2f}"


def _can_defer(srv):
    return ready_on() and background_turn.pressure_on() and callable(getattr(srv, "shared_refresh", None))


def peek_ready(srv, sport):
    """Snapshot for a secondary read. Warm one copy without waiting behind a card build."""
    if not _can_defer(srv):
        return ready(srv, sport)
    # Include a refresh published while we queue. Never splice its timestamp onto older rows.
    prepare(srv, sport)
    got = _IDX.get(sport)
    if got and 0 <= time.time() - got[1] <= READY_S:
        return got
    return None, 0.0


def on_board(srv, sport, props, now):
    """The board already compared its current prices. Never block those on a second full price build."""
    import copy
    try:
        idx, _ = peek_ready(srv, sport)
        if not idx:
            return props
        cut = max(now, time.time()) if sport in we.MARKET_SPORTS or _can_defer(srv) else now
        return summarise(copy.copy(props), idx, cut, check_apps=sport in we.MARKET_SPORTS)
    except Exception as e:                       # noqa: BLE001 - the board never waits on this
        print("[card-books] board", sport, type(e).__name__, str(e)[:120], flush=True)
        return props


def summarise(props, idx, now, *, check_apps=False):
    """The count and the best line per side the board prints, from the card's own index (in place; no per-book detail is added
    beyond a best quote's own row). A best quote that can expire carries its deadline and what replaces it. A prop only sportsbooks
    list has no row on the All board: its count travels with the book's own tab (book_tabs), not with every board load."""
    import workspace_market_edge as wme

    def quote(x, side):
        c = _cost(x, side)
        return {"book": x["book"], "label": x["book_label"], "short": wme._short(x["book"], x["book_label"]), "line": x["line"],
                "price": _text(x, side), "needs": None if c is None else round(c, 6)}
    epick_hidden = wb.withdrawn("epick")
    for pk, lines in idx.items():
        if any(x.get("_sleeper_listing") or (epick_hidden and x["book"] == "epick") for x in lines):
            # Reference-only terms belong on the card, never the board's best-line summary.
            lines = [x for x in lines if not x.get("_sleeper_listing") and not (epick_hidden and x["book"] == "epick")]
        n = len({x["book"] for x in lines if x["main"] and now < x["_end"]})
        if not n or pk not in props and (n == 1 or not any(x["id"] for x in lines)):
            continue                             # one book: the board row already names it
        ent = props.get(pk) or {"ls": [], "bk": []}
        if check_apps and pk in props:
            # The kept index can predate a new app line. A different set of app
            # offers must not replace the current board's prices or count.
            current = {(row[2], row[1]) for row in ent.get("bk") or () if row[2] in we.APPS}
            cached = {(x["book"], x["line"]) for x in lines if x["book"] in we.APPS and now < x["_end"]
                      and x["line_type"] in ("standard", "over only", "under only")
                      and not (x.get("id") or "").split("|", 2)[-1].startswith("i-")}
            if current != cached:
                continue
        bk = [list(row) for row in ent.get("bk") or ()]
        have = {(row[2], row[1]): row for row in bk}
        later, best = {}, {}
        for side in ("over", "under"):
            mains0 = rank(lines, side, now)[0]
            mains = list(mains0)
            if not any(usable(x, side) for x in mains):
                continue
            # on one line the board already names the cheapest payout across apps and books (best_lines, by break-even): kept
            was = ent.get(side) or {}
            mains.sort(key=lambda x: not (x["line"] == was.get("line") and x["book"] == was.get("book")
                                          and x["line"] == next(y["line"] for y in mains0 if usable(y, side))))
            chain, t = [], now
            while True:
                x = next((x for x in mains if usable(x, side) and x["_end"] > t), None)
                if x is None:
                    break
                chain.append(x)
                if _lasts(x, now) or len(chain) > 6:
                    break
                t = x["_end"]
            best[side] = was if (was.get("book"), was.get("line")) == (chain[0]["book"], chain[0]["line"]) else quote(chain[0], side)
            if len(chain) > 1:
                later[side] = [quote(x, side) for x in chain[1:]]
            for x in chain:
                row = have.get((x["book"], x["line"]))
                if row is None:
                    row = [x["book_label"], x["line"], x["book"], None, None]
                    have[x["book"], x["line"]] = row
                    bk.append(row)
                # Both sides, also the one this line is not the best on: an empty cell reads "Not offered" on the card. Offered
                # without a price is "", and only a side the book does not take stays None.
                for i, sd in ((3, "over"), (4, "under")):
                    if row[i] is None and x[sd]:
                        row[i] = _text(x, sd) or ""
                if not _lasts(x, now):
                    while len(row) < 6:
                        row.append({})
                    row[5] = dict(row[5] or {}, expires_at=(row[5] or {}).get("expires_at") or x["expires_at"])
        if not best:
            if pk in props:
                props[pk] = dict(ent, n=n)
            continue
        ends = [row[5]["expires_at"] for row in bk if len(row) > 5 and (row[5] or {}).get("expires_at")]
        ent = {k: v for k, v in ent.items() if k not in ("over", "under", "expires_at", "after_expiry")}
        ent.update(best, n=n, bk=sorted(bk, key=lambda v: (v[1], v[0])))
        if ends:
            ent["expires_at"] = min(ends, key=lambda t: wb._ts(t) or 0.0)
            if later:
                ent["after_expiry"] = later
        props[pk] = ent
    return props


def _lasts(x, now):
    """True when this quote outlives every copy of the board summary a page can hold (its cache windows and the page's own reads);
    a shorter one is sent with its deadline."""
    return x["_end"] - now >= LASTS_S


# --------------------------------------------------------------------------------------------------------------------- route

def features():
    import book_tabs
    more = book_tabs.more_sports()
    return {"card_lines": True, **({"more_props": more} if more else {})}


def get(h, srv, sport, prop):
    """GET /api/upgrade/card-lines (the caller has checked the member's access to this sport)."""
    if not on() or sport is None:
        return h.send(404, {"error": "not found"})
    if not isinstance(prop, str) or not 0 < len(prop) <= 400 or prop.count("|") < 3:
        return h.send(400, {"error": "prop is required"})
    try:
        st, doc = card(srv, sport, prop)
    except Exception:                            # noqa: BLE001 - the card stays usable without it
        st, doc = 503, {"error": "lines_unavailable"}
    if st == 503:
        return h.send(st, doc, headers={"Retry-After": str(AGAIN_S)})
    return h.send(st, doc)
