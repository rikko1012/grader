"""cards-1222 (SCOUT_CARDS_READY, on unless "0"): a member card's answers, made before anyone taps, and the one read that returns several.

Owner, Dec 22 2026: "Player cards load to slow everything should be ready soon as it loads into the site and app on mobile". A card is
two or more answers (the line, its research, a CS2 card's maps and two-map history), each read only once the card was opened.

What is kept: one copy per CARD, never per member. `prepare` takes no request and no member: it calls the very functions the single
reads call (workspace_api._line_answer / _research_answer / _pmaps_job / _pseries_job), so a copy is what GET line would have returned at
that moment. Copies are held compressed (about 14 KB a card) in one store of at most SCOUT_CARDS_READY_MB (16 MB).

Which card: the ones phones asked for in the last WANT_S, the ones most asked for on a sport whose board is being opened, and every CS2
board row (79 rows on Dec 22; it is the sport with database reads behind its card). One background thread makes them, one at a time,
only while the member readers have room, resting after each in proportion to what it cost. Cost follows the number of cards.

When a copy is served: never by age alone. The board row on the published board NOW must hash the same as the row the copy was made from
(line, revision, sides, chances, grade, stake, projection, hold, the other apps' lines of the same prop, each as grade_every shows it
(ap-1), the self-audit generation, the withheld lines of an NFL / NBA prop; only read clocks are left out) and the copy must be under LIFE_S old. An extra book's line has no
row in memory: its copy lives LINE_TTL, as the single read's does. The batch answers from finished copies only: it never reads a source,
builds a card or board, or waits. A card it does not have goes to the thread and is named in "not_ready".

The books' lines of a card (GET card-lines: card_books, one index per sport kept for every member) travel with it: the thread puts the
block together from that index while phones ask for the card, so the answer itself still works nothing out.

Nothing is recorded: no view, no open, no pick. Contract: cs2_scout_ops/logs/cards_ready_1222/CONTRACT.md."""
import contextvars
import gzip
import hashlib
import json
import math
import os
import re
import threading
import time
import zlib
from collections import OrderedDict, deque
from contextlib import contextmanager
from datetime import datetime, timezone
from urllib.parse import quote, unquote

import membudget

ITEMS_MAX = 8               # one request, as many as the phone sends; the rest is cut
ASKS_PER_MIN = 60           # one member
WANT_S = 150                # a card stays prepared this long after the last ask (a phone that shows it asks again within a minute). Ten minutes
#                             (Dec 22) kept remaking 240 cards nobody looked at any more: 13 processor seconds in 45 after 700 members had left
PLAN_S = 1.0                # what is due is worked out this often, not again before every card (14 ms a look with 240 cards)
WANT_MAX = 240              # cards kept prepared at once, all sports
QUEUE_MAX = 160             # more unmade asks than this: "busy", the phone stops asking for a minute
LIFE_S = 90.0               # an older copy is not served even when its row did not change
FRESH_S = 45.0              # an older copy is made again behind its readers
MOVED_S = 15.0              # ... sooner when a read clock on its row moved (seen / graded again with the same numbers)
SHORT_S = 30.0              # a card whose player file could not be read on three tries
SEED_FRESH_S = 75.0         # a CS2 row nobody asked for
RESEARCH_S = 240.0          # CS2 research reads the HLTV database: made again this often (or when the row changes)
TOP = 16                    # cards made ready when a sport's board is opened: the most asked for there
PUBLISHED_S = 100.0         # a board older than this is no proof of what the row says now
BOOKS_S = 45.0              # a card's Lines block (every book's line) put together longer ago than this is not sent
BOOKS_ASKED_S = 150.0       # ... it is renewed while phones ask for the card (one that shows it asks again within 40 s)
BOOKS_EVERY = 5.0           # ... by a look this often; one is made again only when card_books has a newer index
SPORT_STEPS = deque(maxlen=400)
MEMBER_STEPS = deque(maxlen=400)   # a run of optional warmers cannot evict every member timing
KEEP_CHARS = "!~*'()"       # encodeURIComponent leaves these
_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
# read clocks: they move while the offer and the grade stay the same
CLOCKS = frozenset(("seen_at", "forecast_at", "confirmed_at", "projection_at", "checked_at", "made_at"))
PARTS = ("cards", "research", "maps", "series", "books")

_LOCK = threading.Lock()
_WANT = OrderedDict()       # (sport, book, id) -> {"asked", "due", "tries", "seed"}; least recently asked first
_POP = {}                   # sport -> {(sport, book, id): asks}
_OPENED = {}                # sport -> last time its board open put the most asked cards in the queue
_SIGS = {}                  # sport -> (publication, {(book, id, listing): (period source, row signature)})
_WAKE = threading.Event()
_PLAN = [0.0, []]           # when it was worked out, the cards due then (first one last)
_THREAD = [None]
_HITS = {}
_CUT = {}                   # shared research answer -> when it was made with a stage left out (research_cut)
STATS = {"asks": 0, "items": 0, "served": 0, "not_ready": 0, "none": 0, "builds": 0, "research": 0, "changed": 0, "incomplete": 0,
         "books": 0, "gave_way": 0, "errors": 0, "last_kept": 0, "last_served": 0, "last_ended": 0,
         "last_failed": 0}


def on():
    return os.environ.get("SCOUT_CARDS_READY", "1").strip().lower() not in ("0", "false", "off", "no")


def seed_on():
    """SCOUT_CARDS_READY_CS2=0: no copy of a CS2 row nobody asked for."""
    return on() and os.environ.get("SCOUT_CARDS_READY_CS2", "1").strip().lower() not in ("0", "false", "off", "no")


_STORE = membudget.BudgetLRU("cards_ready", membudget.env_mb("SCOUT_CARDS_READY_MB", 16), max_items=1000, cost=lambda e: e["bytes"])


def reset():
    with _LOCK:
        for d in (_WANT, _POP, _OPENED, _SIGS, _HITS, _CUT):
            d.clear()
        _PLAN[:] = [0.0, []]
        SPORT_STEPS.clear()
        MEMBER_STEPS.clear()
        for k in STATS:
            STATS[k] = 0
        for d in (_ROWS, _FLIGHTS, _KEEPING, _NOT_KEPT, _LINE_CUT, _FAULTS):
            d.clear()
    _STORE.clear()
    _LAST.clear()


# ---------------------------------------------------------------------------------------------------------------- compressed pieces
# A document is compressed once, when it is made. One gzip answer is then put together from finished pieces (each ends on a full flush,
# so it stands alone) and their checksums: 700 phones asking for different sets of cards compress nothing.
_POLY = 0xEDB88320


def _mul(a, b):
    m, p = 1 << 31, 0
    while a:
        if a & m:
            p ^= b
            a ^= m
        m >>= 1
        b = (b >> 1) ^ _POLY if b & 1 else b >> 1
    return p


def _shift_table():
    out = [1 << 30]
    for _ in range(63):
        out.append(_mul(out[-1], out[-1]))
    return out


_X2N = _shift_table()


def _shift(n):
    """x^(8n) mod the CRC polynomial: what n more bytes do to a checksum (zlib's crc32_combine)."""
    p, k = 1 << 31, 3
    while n:
        if n & 1:
            p = _mul(_X2N[k], p)
        n >>= 1
        k += 1
    return p


class Piece:
    __slots__ = ("data", "crc", "n", "shift")

    def __init__(self, raw):
        c = zlib.compressobj(6, zlib.DEFLATED, -15)
        self.data = c.compress(raw) + c.flush(zlib.Z_FULL_FLUSH)
        self.crc, self.n, self.shift = zlib.crc32(raw), len(raw), _shift(len(raw))

    def raw(self):
        return zlib.decompressobj(-15).decompress(self.data)


_GZ_HEAD = b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\xff"


def join(pieces):
    """One gzip file holding the pieces' bytes in order."""
    crc = n = 0
    out = [_GZ_HEAD]
    for p in pieces:
        out.append(p.data)
        crc = _mul(p.shift, crc) ^ p.crc
        n += p.n
    out.append(b"\x03\x00" + crc.to_bytes(4, "little") + (n & 0xFFFFFFFF).to_bytes(4, "little"))
    return b"".join(out)


_COMMA = Piece(b",")
_OPEN = {name: Piece((("{" if name == "cards" else "},") + f'"{name}":' + "{").encode()) for name in PARTS}


# ---------------------------------------------------------------------------------------------------------------- the row now
def _bare(o):
    if isinstance(o, dict):
        return {k: _bare(v) for k, v in o.items() if k not in CLOCKS}
    return [_bare(v) for v in o] if isinstance(o, list) else o


def _hash(*parts):
    return hashlib.blake2b(json.dumps(parts, sort_keys=True, default=str, separators=(",", ":")).encode(), digest_size=16).digest()


def _epoch(s):
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp()
    except ValueError:
        return None


def _board(sport):
    """The sport's published board in memory (never a read, never a build), or None."""
    if sport == "cs2":
        import workspace_api
        s = workspace_api._SNAP
    elif sport == "lol":
        import workspace_lol
        s = workspace_lol._SNAP
    else:
        import workspace_api
        s = workspace_api._adapter(sport)._SNAP
        s = s if sport == "dota" else (s or {}).get(sport)
    return s if s and s.get("body") is not None else None


def extra_line(rid):
    return rid.startswith("x-")


def _rec(x):
    r = x["rec"] if isinstance(x, dict) and "rec" in x else x
    return r if isinstance(r, dict) else json.loads(r)


def _graded(sport):
    """ap-1 (grade_every): the answer the board's grades come from now ({"at", "rows"}), or {} (off, or nobody read this board yet)."""
    import grade_every
    return (grade_every._OUT.get((sport, None)) or {}) if grade_every.enabled() else {}


def _entry(board, key):
    """This row on the board, or the one it holds back for now and still opens a card for."""
    return board["index"].get(key) or (board.get("pending_cards") or board.get("warming") or {}).get(key)


def _read_row(sport, book, rid, board):
    """(record, the other lines its card prints, whatever else decides what the card may show) or None. Records as a member reads them."""
    import grade_every
    import workspace_api as api
    seen = lambda r: grade_every.member_row(sport, r)
    if sport in ("nba", "nfl") and rid.startswith("i-"):
        got = board["cards"].get((book, rid))
        return None if got is None else (seen(json.loads(got[0])), [], hashlib.blake2b(repr(got[1:]).encode(), digest_size=8).hexdigest())
    x, more = _entry(board, (book, rid)), None if (book, rid) in board["index"] else "pending"
    if x is None:
        return None
    if sport == "dota":                               # its board has no list of one prop's rows: the card's own rule finds them
        import workspace_dota
        return seen(x), [seen(o) for _, o in workspace_dota.companions(board, book, x)], more
    props = board.get("props") or {}
    if sport == "cs2":
        import cs2_personal
        rec = cs2_personal.kept(api.record_of(x), board, (book, rid))
        key = (rec["event"]["id"], rec["player"]["key"], x.get("prop"), x.get("scope") or "12")
    else:
        rec = _rec(x)
        if sport == "lol":
            key = (x["eid"], x["pkey"], x["stat"], x["period"])
        elif sport in ("nba", "nfl"):
            import workspace_sports
            key, more = (x["e"], x["pkey"], x["st"], x["scope"]), workspace_sports.line_state(board, book, rid, sport)
        else:
            key = (rec["event"]["id"], rec["player"]["key"], rec["market"]["stat"], rec["market"]["period"])
    others = [board["index"].get(k) for k in props.get(key, []) if tuple(k) != (book, rid)]
    return seen(rec), [seen(api.record_of(o) if sport == "cs2" else _rec(o)) for o in others if o is not None], more


def _current(sport, rid, now):
    """(the board in memory that proves what this row says now, its slot) or None: there is none, or it is too old to prove anything."""
    import units_all
    if sport in ("nba", "nfl") and rid.startswith("i-"):
        import workspace_listings
        s = workspace_listings.LIVE.get(sport)
        return (s, sport + "|i") if s and s["at"] <= now < s["stop"] else None
    s = _board(sport)
    if s is None or not -5 <= now - (s.get("at") or 0) <= PUBLISHED_S or s.get("ua", units_all.key()) != units_all.key():
        return None
    return dict(s), sport                             # CS2 and LoL publish by replacing fields of one mapping: one whole board, not a mix


def _listed(sport, book, rid, board):
    """What the app's newest list says about an NBA / NFL board row since the full board (fresh-1223): taken down, the payout it shows now,
    and when it was listed last. GET line prints the last two."""
    if sport not in ("nba", "nfl") or rid.startswith("i-"):
        return (False, None, None)
    import workspace_listings as wl
    at = wl.confirmed(sport, book, rid)
    gone = wl.card_omissions(sport, book, rid, board)
    return gone, at and wl.payout(sport, book, rid), at and int(at)


def signature(sport, book, rid, now=None):
    """(hash of the row as a member sees it now, the same with its read clocks, its start) or None: not on a current board in memory.
    Worked out once per row and published board, however many phones ask."""
    import self_audit
    import units_all
    now = time.time() if now is None else now
    here = _current(sport, rid, now)
    if here is None:
        return None
    s, slot = here
    grade = _graded(sport)
    cut = (s.get("gen"), s.get("at"), self_audit.gen(), units_all.key(), grade.get("at"), s.get("history_until"))
    kept = _SIGS.get(slot)
    if kept is None or kept[0] != cut:
        kept = _SIGS[slot] = (cut, {})
    k = (book, rid) + _listed(sport, book, rid, s)
    # A separate CFB market can change or disappear while the parent line
    # keeps its revision. Only a copy that actually carries it shares its end.
    comparison = None
    if sport == "cfb" and book == "prizepicks":
        x = (s.get("index") or {}).get((book, rid))
        if x and "cfb_fantasy_prices" in x:
            import workspace_newsports
            from offer_contracts import cfb_fantasy_prices
            comparison = cfb_fantasy_prices.display(s, x, now, workspace_newsports._tab_deadline(x["row"]))
            if comparison:
                k += (_hash(comparison),)
    # A quarter or half can borrow the other app's period input. The
    # primary publication may not move when that input is withdrawn.
    period = None
    if grade and sport in ("nba", "nfl"):
        import grade_every
        x = (s.get("index") or {}).get((book, rid)) or {}
        if (rid.startswith("i-") or x.get("scope") in grade_every.period_forecast.PERIODS
                or grade_every.derived_forecast.covers(sport, x.get("st"), x.get("scope"))):
            period = grade_every._period_source(sport, grade) if grade_every.derived_forecast.on(sport) else False
    cached = kept[1].get(k)
    if cached is not None and cached[0] == period:
        return cached[1]
    got = _read_row(sport, book, rid, s)
    if got is None:
        return None
    rec, others, more = got
    event = rec.get("event") or {}
    end = _epoch(event.get("lock_utc") or event.get("start_utc"))
    if comparison:
        more = (more, k[-1])
        end = min(end, _epoch(comparison["expires_at"]))
    out = (_hash(_bare(rec), _bare(others), more, cut[2], cut[3], k[2:4]), _hash(rec, others, k[4:]), end)
    kept[1][k] = period, out
    return out


def ready(key, now=None):
    """The copy of this card, only while it says what the board row says now."""
    e = _STORE.get(key)
    if e is None:
        return None
    now = time.time() if now is None else now
    if not 0 <= now - e["at"] < e["life"] or (e["until"] is not None and now >= e["until"]):
        return None
    if e["sig"] is None:
        return e
    s = signature(*key, now=now)
    if s is None or s[0] != e["sig"]:
        return None
    return e


# ---------------------------------------------------------------------------------------------------------------- the last finished card
# last-1231 (SCOUT_CARD_LAST_1231, on unless "0"): a card opened while its board is read or graded again waited for all of it (8 to 12 s).
# Now it gets the last finished card of this very offer when the read is not over in LAST_WAIT_S. Kept: one answer per card, only one that
# was finished on a proven board. Sent: only while the row in memory still says the same (signature: offer, revision, line, prices, holds,
# letter, the other lines the card prints), the special and alternate lines and the sportsbook prices printed on it are the ones their source
# gives now, and no clock of the card is over. A clock is set once, when the card is kept, and never moved.
# The read itself goes on, one per card and at most LAST_READS a sport, and its result takes the place of the old card.
# Only GET line and player-research ask for it. Slips, Auto-build, tracking, stakes and Genie keep their own fresh reads.
LAST_WAIT_S = .25           # the read has this long to answer by itself
LAST_READS = 4              # renewing reads of one sport at once; every other reader has the kept card at once
LAST_AGAIN_S = 15.0         # an unchanged answer is kept anew at most this often
_LAST = membudget.BudgetLRU("cards_last", membudget.env_mb("SCOUT_CARD_LAST_MB", 8), max_items=600, cost=lambda e: len(e["piece"].data) + 4000)
_FLIGHTS = {}               # card -> its read behind the readers
_KEEPING = set()            # cards being kept now: 700 readers of one card compress it once
_NOT_KEPT = {}              # why a finished card was not kept -> how often (admin page)
_WAITED = {}                # "sport: kind of card" -> [waits for the whole board, seconds] (admin page)
_NOT_READY = {}             # "sport: why an early copy was not sent" -> how often (admin page)
_ROWS = {}                  # sport -> (listing, {player: the offers he has on it})
_LINE_CUT = {}              # card -> until when its shared answer may be one made without its history or its saved forecast
_FAULTS = {}                # (sport, fault) -> when it was last printed
_PRIMARY = ("primary_offer_id", "primary_line", "primary_over", "primary_under")
_PRICE = ("platform", "platform_label", "line", "kind", "variant", "over", "under", "in_consensus")


def last_on():
    return os.environ.get("SCOUT_CARD_LAST_1231", "1").strip().lower() not in ("0", "false", "off", "no")


class _Flight:
    __slots__ = ("done", "got", "failed", "at", "stages")

    def __init__(self):
        self.done, self.got, self.failed, self.at, self.stages = threading.Event(), None, None, time.time(), {}


def _renewing(sport, now):
    """This sport's board, its app list or its grades are not current: the ordinary read may have to wait."""
    import grade_every
    if grade_every.regrading(sport):
        return True
    s = _board(sport)
    if s is None or not 0 <= now - (s.get("at") or 0) < 20:
        return True
    if sport not in ("nba", "nfl"):
        return False
    import workspace_listings as wl
    v = wl.LIVE.get(sport)
    return wl.enabled() and (not v or v["gen"] != s.get("gen") or not 0 <= now - v["at"] < wl.READ_TTL or now >= min(v["stop"], v["hold"]))


def _offers_of(sport, who):
    """Every offer of this player on the newest list, or None: no list, or he cannot be told apart. A grade reads all lines of one player."""
    import workspace_listings as wl
    v = wl.LIVE.get(sport)
    groups = (v or {}).get("card_groups")
    if not groups or groups[0] is not v["body"] or not groups[1].get(who):
        return None
    cut = v.get("gen"), v.get("at"), v.get("full_at"), id(v["body"])
    kept = _ROWS.get(sport)
    if kept is None or kept[0] != cut:
        kept = _ROWS[sport] = (cut, {})
    if who not in kept[1]:
        offers = (json.loads(v["body"][a:b])["offer"] for a, b in groups[1][who])
        kept[1][who] = frozenset((o["platform"], o["offer_id"]) for o in offers)
    return kept[1][who]


def _feed(sport, book, rid, now):
    s = _current(sport, rid, now)
    return ((s[0].get("feeds") or {}).get(book) or {}).get("state") if s else None


def _printed(doc):
    """The special and alternate lines a card prints beside its own, without their clocks (_ends has those), the sportsbooks' and exchanges'
    prices, and whether a Dota card prints its estimate. (A held card prints the prices without their chance, which follows from them.)"""
    books = doc.get("market_books") or {}
    return ([{k: v for k, v in c.items() if k not in ("seen_at", "expires_at")} for c in doc.get("price_ladder") or ()],
            [doc.get(k) for k in _PRIMARY],
            [[[b.get(k) for k in _PRICE] for b in books.get(part) or ()] for part in ("same", "other")], "dota" in doc)


def _choices(sport, book, rid, head, now):
    """What _printed gives for this card if it is made now: the same sources its ordinary read asks, all in memory. head: its record's start."""
    if sport in ("nba", "nfl"):
        import workspace_ladders
        import workspace_listings
        got = workspace_ladders.attach(workspace_listings.LIVE.get(sport), rid, (200, head), now)
        same, other = (((_board(sport) or {}).get("index") or {}).get((book, rid)) or {}).get("books") or ([], [])
        return _printed(dict(json.loads(got[1]), market_books={"same": same, "other": other}))
    from history_point import ud_prices
    s, doc = _board(sport), {}
    x = _entry(s, (book, rid))
    if sport == "dota":
        import workspace_dota
        if workspace_dota.estimate_shown(s, book, rid, x):
            doc["dota"] = True
        if book == "underdog" and s.get("ud_ladders") and not x.get("stale"):
            doc["price_ladder"] = ud_prices.fresh(s["ud_ladders"].get(workspace_dota._ud_price_key(x)), x["event"].get("lock_utc"), now)
    elif sport in ("cs2", "lol"):
        if book == "underdog" and _feed(sport, book, rid, now) == "ok":
            if sport == "cs2":
                import underdog
                doc["price_ladder"] = underdog.price_ladder(x, now)
            elif x.get("prices") and not (rec := _rec(x)).get("stale"):
                doc["price_ladder"] = ud_prices.fresh(x["prices"], rec["event"].get("lock_utc") or x.get("start"), now)
    elif sport in ("soccer", "tennis"):
        import workspace_expansion_ladder
        if x.get("ladder") and (rows := workspace_expansion_ladder.current(x, now)):
            doc["price_ladder"] = rows
            doc.update(zip(_PRIMARY, x.get("primary") or ()))
    elif x.get("price_data"):
        import workspace_newsports as ns
        doc["price_ladder"] = ns.prices.public(x["price_data"], x["row"]["offer"], now, ns._tab_deadline(x["row"]))
    return _printed(doc)


def line_cut(key, ttl=2):
    """workspace_api's card build says that it found no free place to read the history or the saved forecast. Its answer is shared for ttl
    seconds, so the thread that keeps it can be another one, which knows nothing of that."""
    if not last_on():
        return
    now = time.time()
    with _LOCK:
        for k in [k for k, t in _LINE_CUT.items() if t < now]:
            _LINE_CUT.pop(k)
        _LINE_CUT[key] = max(_LINE_CUT.get(key, 0), now + ttl + 1)


def _ends(sport, key, doc, others, now):
    """The first clock of this card: its price and every price it prints or was graded from, its list, its game, its history."""
    import grade_every as ge
    rec = doc["record"]
    ends = [ge._donor_until(rec, now), (doc.get("grade_reference") or {}).get("until"), (rec.get("pair_form") or {}).get("valid_until")]
    # A clock of another line that was over when the card was finished is in that card already.
    ahead = [ge._poll_horizon(r, now, math.inf) for r in (rec, *others)] + [ge._donor_until(r, now) for r in others]
    read = ge._read_of(sport, ge.prop_key(rec))
    if read is not None:
        ahead += read.donor_until, read.exchange_until
    ahead += [_epoch(b["expires_at"]) for b in [*(doc.get("books") or ()), *(doc.get("price_ladder") or ())]
              if isinstance(b, dict) and b.get("expires_at")]
    s = _board(sport)
    x = s and _entry(s, key[1:])
    if sport in ("soccer", "tennis"):                 # workspace_expansion._open_card: this row's and the other printed rows' last seconds
        prop = rec["event"]["id"], rec["player"]["key"], rec["market"]["stat"], rec["market"]["period"]
        for y in [x, *(s["index"][k] for k in s["props"].get(prop, ()))]:
            ahead += (y.get("retry_log") or (None,))[0], y.get("form_until")
    if isinstance(x, dict) and "row" in x and sport not in ("nba", "nfl"):
        import workspace_newsports
        ends.append(workspace_newsports._tab_deadline(x["row"]))
    if isinstance(x, dict) and sport not in ("nba", "nfl"):               # the row's own end, and the end of a history it borrows
        more = x.get("until"), x.get("inventory_until"), (x.get("row") or {}).get("period_until")
        ahead += [e for e in more if type(e) in (int, float)]
    if sport in ("nba", "nfl"):
        import workspace_listings as wl
        v = wl.LIVE[sport]
        seen = (v["stats"].get(key[1]) or {}).get("read_at")          # None: a book the lists do not carry
        ends += seen and seen + wl.FRESH, v.get("proof_until"), v["stop"] if v["stop"] < v["limit"] else None
    ends = [e if type(e) in (int, float) else _epoch(e) or 0 for e in ends if e is not None]
    return min(ends + [e for e in ahead if e and e > now])


def _books_stand(sport, book, rid, doc, row, s):
    """The app lines this card lists are the rows its check (signature) covers, at their present numbers. NBA / NFL board rows: _is_now."""
    if sport in ("nba", "nfl"):
        return True
    face = lambda o: [o.get(k) for k in ("line", "over", "under")]
    now = {(r["offer"]["platform"], str(r["offer"]["offer_id"])): face(r["offer"]) for r in (row[0], *row[1])}
    then = {(b.get("platform"), str(b.get("row_id"))): face(b) for b in doc.get("books") or ()}
    # CS2 and Dota list every one of these rows; the other sports leave out one that has just ended.
    return all(now.get(k) == v for k, v in then.items()) and (sport not in ("cs2", "dota") or len(then) == len(now))


def _not_kept(why):
    _NOT_KEPT[why] = _NOT_KEPT.get(why, 0) + 1


def _keep(srv, key, raw, sig, at, doc=None, piece=None):
    """Keep this finished card. sig: its row before the read. doc, piece: given by prepare, which has checked the answer itself."""
    import grade_every
    import workspace_api as api
    sport, book, rid = key
    now = time.time()
    here = _current(sport, rid, now)
    if here is None or grade_every.regrading(sport):         # not finished on a proven board
        return _not_kept("board")
    doc = doc or json.loads(raw)
    rec, row = doc["record"], _read_row(sport, book, rid, here[0])
    if row is None or rec.get("price_ladder_only") or (rec["offer"].get("platform"), rec["offer"].get("offer_id")) != (book, rid):
        return _not_kept("row")
    if at < _LINE_CUT.get(key, -math.inf):            # it may be the shared answer without its history or its saved forecast
        return _not_kept("history")
    if not _books_stand(sport, book, rid, doc, row, here[0]):
        return _not_kept("books")
    if piece is None:
        same = lambda r: [r["offer"].get(k) for k in ("line", "revision", "over", "under")]
        if not _whole_line(srv, api, sport, book, rid):
            return _not_kept("player file")
        if not _is_now(srv, api, sport, book, rid, doc):
            return _not_kept("moved")
        if not (sport in ("nba", "nfl") and rid.startswith("s-")) and same(rec) != same(row[0]):      # those rows: _is_now
            return _not_kept("moved")
    offers = who = panel = None
    if sport in ("nba", "nfl"):
        who = grade_every._name(sport, rec["player"]["name"])
        offers = _offers_of(sport, who)
        if not offers or (book, rid) not in offers:
            return _not_kept("list")
    if (rec.get("scout") or {}).get("listing_price"):
        import nfl_listing_prices
        panel = nfl_listing_prices.token(now, sport)
    head = json.dumps({"record": {k: rec.get(k) for k in ("sport", "event", "player", "market", "offer")}}, separators=(",", ":")).encode()
    choices = _printed(doc)
    if choices != _choices(*key, head, now):
        return _not_kept("choices")
    bridged = ()
    if sport == "dota":
        import workspace_dota
        bridged = workspace_dota.bridged(here[0], book, _entry(here[0], (book, rid)))
    until = min(_ends(sport, key, doc, row[1], now), sig[2] or math.inf)
    after = signature(*key)
    if after is None or after[0] != sig[0]:
        return _not_kept("moved")
    if until <= now:
        return _not_kept("clock")
    e = _LAST.get(key)
    if e is not None and e["sig"] == sig[0] and e["at"] > at:             # a read that began earlier never replaces a newer card
        return _not_kept("older")
    _LAST.put(key, {"piece": piece or Piece(raw), "sig": sig[0], "at": at, "until": until, "who": who, "offers": offers, "panel": panel,
                    "feed": _feed(sport, book, rid, now), "head": head, "choices": choices, "bridged": bridged})
    STATS["last_kept"] += 1


def _last(key, now=None):
    """The last finished card, only while it is the card of this offer, price and line, and nothing on it is over."""
    e = _LAST.get(key)
    if e is None:
        return None
    sport, book, rid = key
    now = time.time() if now is None else now
    if not 0 <= now - e["at"] < LIFE_S or now >= e["until"]:
        return None
    s = signature(*key, now=now)
    if s is None or s[0] != e["sig"] or _feed(sport, book, rid, now) != e["feed"]:
        return None
    if e["offers"] is not None:                              # NBA / NFL: none of his lines was taken down or moved on the newest list
        import workspace_listings as wl
        v = wl.LIVE.get(sport)
        if (not v or not wl.enabled() or any((book, rid) in v[k] for k in ("omit", "moved", "missing"))
                or not e["offers"] <= (_offers_of(sport, e["who"]) or frozenset())):
            return None
    if e["panel"] is not None:
        import nfl_listing_prices
        if nfl_listing_prices.token(now, sport) != e["panel"]:
            return None
    if e["bridged"]:                                         # Dota: another app's line that only a proof with clocks ties to this one
        import workspace_dota
        board = _board(sport)
        if not workspace_dota.still_bridged(board, _entry(board, (book, rid)), e["bridged"]):
            return None
    return e if _choices(*key, e["head"], now) == e["choices"] else None


def _quiet(fn, *a, **k):
    """None instead of an error: a card this code cannot check is read the ordinary way."""
    try:
        return fn(*a, **k)
    except Exception:                                 # noqa: BLE001
        STATS["errors"] += 1
        return None


def _read_and_keep(srv, key, read, renewal=False):
    """The ordinary read; its finished answer is kept for the next renewal."""
    import workspace_api as api
    now = time.time()
    sig = _quiet(signature, *key, now=now)
    api._LINE_TL.hist_busy = False
    got = read()
    if got is None or got[0] in (404, 410):
        _LAST.pop(key)
    elif sig and got[0] == 200:
        with _LOCK:
            mine = key not in _KEEPING
            _KEEPING.add(key)
        if mine:
            try:
                e = _LAST.get(key)
                if (renewal or not e or e["sig"] != sig[0] or now - e["at"] >= LAST_AGAIN_S
                        or now >= e["at"] and (e["piece"].n, e["piece"].crc) != (len(got[1]), zlib.crc32(got[1]))):    # a newer, other answer
                    _quiet(_keep, srv, key, got[1], sig, now)
            finally:
                with _LOCK:
                    _KEEPING.discard(key)
    return got


def _failed_read(sport, fault):
    """A renewing read failed while its members have the last finished card: counted, and named once a minute (no ids)."""
    STATS["last_failed"] += 1
    now = time.time()
    if not 0 <= now - _FAULTS.get((sport, fault), -math.inf) < 60:
        _FAULTS[sport, fault] = now
        print("[card-last]", sport, "a read behind the last finished card failed:", fault, flush=True)


def _fly(srv, key, read):
    """The one ordinary read of this card behind its readers, or None: this sport has enough of them, or no thread is to be had."""
    with _LOCK:
        f = _FLIGHTS.get(key)
        if f is not None:
            return f
        if sum(k[0] == key[0] for k in _FLIGHTS) >= LAST_READS:
            return None
        f = _FLIGHTS[key] = _Flight()

    def run():
        try:
            with timed(key[0], behind=True) as r:
                f.stages = r["stages"]
                f.got = _read_and_keep(srv, key, read, renewal=True)
                stage("line_rest")
            if f.got is not None and f.got[0] >= 500:
                _failed_read(key[0], f"status {f.got[0]}")
        except Exception as x:                        # noqa: BLE001 - its readers read again themselves
            f.failed = True                           # not the error: it would hold this whole read through its own frame
            _failed_read(key[0], type(x).__name__)
        finally:
            old = _LAST.get(key)
            if f.got is not None and f.got[0] < 500 and old is not None and old["at"] < f.at:
                _LAST.pop(key)                        # a newer answer exists: no later reader gets the one before it
            with _LOCK:
                _FLIGHTS.pop(key, None)
            f.done.set()
    try:
        threading.Thread(target=contextvars.copy_context().run, args=(run,), name="card-renewal", daemon=True).start()
    except RuntimeError:
        with _LOCK:
            _FLIGHTS.pop(key, None)
        f.failed = True
        f.done.set()
        return None
    return f


def line(srv, key, read):
    """A member's own card read. read: the ordinary one. While a renewal runs, the last finished card answers if it still holds."""
    import smoke_ns
    if not last_on() or extra_line(key[2]) or key[2].startswith("i-v-") or smoke_ns.active():
        return read()
    if _LAST.get(key) is None or not _quiet(_renewing, key[0], time.time()) or _quiet(_last, key) is None:
        return _read_and_keep(srv, key, read)
    f = _fly(srv, key, read)
    over = f is not None and f.done.wait(LAST_WAIT_S)
    if over and not f.failed and (f.got is None or f.got[0] < 500):
        return f.got
    e = _quiet(_last, key)                            # looked at again: the wait may have outlasted a clock
    if e is not None:
        STATS["last_served"] += 1
        return 200, e["piece"].raw()
    STATS["last_ended"] += 1
    if f is not None and not over:
        f.done.wait()
        stage("renewal_wait", f.stages)
        if not f.failed:
            return f.got
    return _read_and_keep(srv, key, read)


# ---------------------------------------------------------------------------------------------------------------- slow reads
# slow-1231 (SCOUT_CARD_SLOW_1231, on unless "0"): the stage times of a member's card read of SLOW_S or more: stage names, sport, seconds and
# time, nothing else. The last SLOW_KEEP in one small file, written by a timer and never by the request, so a restart keeps them.
SLOW_S = 3.0
SLOW_KEEP = 60
SLOW_FLUSH_S = 5.0
_SLOW = deque(maxlen=SLOW_KEEP)
_SLOW_ST = {"path": None, "timer": False, "loaded": False}
_SLOW_IO = threading.Lock()
_READ = threading.local()


def slow_on():
    return os.environ.get("SCOUT_CARD_SLOW_1231", "1").strip().lower() not in ("0", "false", "off", "no")


@contextmanager
def timed(sport, behind=False):
    """One card read. Its length is the time up to its last stage: sending the answer to a slow phone is not counted."""
    before = getattr(_READ, "r", None)
    t = time.perf_counter()
    r = _READ.r = {"last": t, "stages": {}}
    try:
        yield r
    finally:
        _READ.r = before
        if r["last"] - t >= SLOW_S and slow_on():
            _quiet(_note_slow, sport, r["last"] - t, r["stages"], behind)


def stage(name, parts=None):
    """This stage of the read ends here. parts: the stages of a read that was waited for."""
    r = getattr(_READ, "r", None)
    if r is None:
        return
    now = time.perf_counter()
    for k, s in list((parts or {name: now - r["last"]}).items()):
        r["stages"][k] = r["stages"].get(k, 0) + s
    r["last"] = now


def _slow_path():
    import workspace_api
    return workspace_api.data_dir() / "slow_cards.json"


def _slow_at(path):
    if _SLOW_ST["path"] != path:
        _SLOW_ST.update(path=path, loaded=False)
        _SLOW.clear()


def _note_slow(sport, seconds, stages, behind):
    import smoke_ns
    import workspace_api
    if smoke_ns.active() or sport not in workspace_api.read_sports():      # the word comes from the address: only a real sport is kept
        return
    row = {"at": round(time.time()), "sport": sport, "s": round(seconds, 1), "stages": {k: round(v, 1) for k, v in stages.items() if v >= .05}}
    if behind:
        row["behind"] = True                          # a renewing read: its member had the last finished card
    path = _slow_path()
    with _LOCK:
        _slow_at(path)
        _SLOW.append(row)
        if _SLOW_ST["timer"]:
            return
        _SLOW_ST["timer"] = True
    t = threading.Timer(SLOW_FLUSH_S, _slow_flush)
    t.daemon = True
    try:
        t.start()
    except RuntimeError:
        _SLOW_ST["timer"] = False                     # the next slow read tries again


def _slow_load():
    """The rows of the last process, once. False: the file is there and cannot be read now, so it is not written over."""
    if _SLOW_ST["loaded"]:
        return True
    try:
        rows = json.loads(_SLOW_ST["path"].read_bytes())["reads"]
        rows = [r for r in rows if isinstance(r, dict) and isinstance(r.get("stages"), dict)]
    except FileNotFoundError:
        rows = []
    except OSError:
        return False
    except (ValueError, KeyError, TypeError):
        rows = []                                     # a broken file is replaced
    with _LOCK:
        now = list(_SLOW)
        _SLOW.clear()
        _SLOW.extend([*rows, *now])
        _SLOW_ST["loaded"] = True
    return True


def _slow_flush():
    with _SLOW_IO:
        _SLOW_ST["timer"] = False
        try:
            path = _SLOW_ST["path"]
            if path is None or not _slow_load():
                return
            with _LOCK:
                data = json.dumps({"reads": list(_SLOW)}, separators=(",", ":")).encode()
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, path)
        except OSError:
            STATS["errors"] += 1                      # they stay in memory; the next slow read writes them


def slow_reads():
    """For /admin/line_timing.json, newest first."""
    if not slow_on():
        return []
    path = _slow_path()
    with _SLOW_IO:
        with _LOCK:
            _slow_at(path)
        _slow_load()
        with _LOCK:
            return list(_SLOW)[::-1]


# ---------------------------------------------------------------------------------------------------------------- the queue
def want(key, now=None, seed=False):
    """Keep this card prepared. seed: nobody asked for it (a CS2 board row)."""
    now = time.time() if now is None else now
    with _LOCK:
        w = _WANT.pop(key, None)
        if w is None:
            w = {"asked": None, "due": 0.0, "tries": 0, "seen": now}
        w["seen"] = now
        if not seed:
            w["asked"] = now
        _WANT[key] = w
        if seed and w["asked"] is None:
            _WANT.move_to_end(key, last=False)          # the first to leave when the list is full
        while len(_WANT) > WANT_MAX:
            _WANT.popitem(last=False)


def _count(key):
    with _LOCK:
        d = _POP.setdefault(key[0], {})
        d[key] = d.get(key, 0) + 1
        if len(d) > 200:
            keep = sorted(d, key=d.get, reverse=True)[:100]
            _POP[key[0]] = {k: (d[k] + 1) // 2 for k in keep}


def board_opened(srv, sport):
    """A member is reading this sport's board: the cards most asked for on it are made ready while the page draws. At most one look every
    LIFE_S / 2 per sport, a dict read otherwise."""
    if sport not in _POP or not on():                 # only sports a batch named; the word itself is checked by the board read
        return
    now = time.time()
    if now - _OPENED.get(sport, 0) < LIFE_S / 2:
        return
    _OPENED[sport] = now
    with _LOCK:
        d = dict(_POP.get(sport) or {})
    for key in sorted(d, key=d.get, reverse=True)[:TOP]:
        want(key, now)
    if d:
        _WAKE.set()
        start(srv)


def seed(srv, rows):
    """Every CS2 board row (workspace_api.card_warm_pass, once a minute)."""
    if not seed_on():
        return
    now = time.time()
    for book, rid in rows:
        if _ID.match(str(rid)):
            want(("cs2", book, str(rid)), now, seed=True)
    start(srv)


# ---------------------------------------------------------------------------------------------------------------- making a copy
class _Clock:
    def __init__(self, sport):
        self.rec = {"at": round(time.time(), 1), "sport": sport}
        self.t = self.t0 = time.perf_counter()

    def mark(self, name):
        now = time.perf_counter()
        self.rec[name] = round((now - self.t) * 1000, 1)
        self.t = now

    def done(self):
        self.rec["total"] = round((time.perf_counter() - self.t0) * 1000, 1)
        SPORT_STEPS.append(self.rec)


def note(sport, name, ms):
    """One step of a member's own read (diagnostics: which sport's card waits for its board)."""
    MEMBER_STEPS.append({"at": round(time.time(), 1), "sport": sport, "who": "member", name: round(ms, 1)})


def waited(sport, kind, seconds):
    """A card that waited for its whole board's grade: how often and how long, by kind (fixed words). Counted only."""
    with _LOCK:
        row = _WAITED.setdefault(f"{sport}: {kind}", [0, 0.0])
        row[0] += 1
        row[1] += seconds


def _room(sport):
    """The readers a member's own card would need are free: the thread takes one only while another is left for a member."""
    import workspace_api as api
    free = lambda sem, n: getattr(sem, "_value", n) >= n
    if not free(api._RESEARCH_READERS, 2):
        return False
    if sport == "cs2":
        import hltv_maps
        import player_research_cs2
        return (free(api._HIST_SLOTS, 2) and free(api._FC_SLOTS, 6) and free(hltv_maps.SLOTS, 2) and free(player_research_cs2.SLOTS, 2))
    if sport in ("nba", "nfl"):
        import workspace_sports
        return free(workspace_sports._PLAYER, 2)
    return True


_SCOUT = ("side", "p_side", "p_over", "p_under", "grade", "units", "projection", "read_rev")


def _is_now(srv, api, sport, book, rid, doc):
    """False when the shared answer was built from an earlier board. Recheck the
    NBA / NFL grade and companion prices before extending a 15 s answer to 90 s."""
    if sport not in ("nba", "nfl") or rid.startswith("i-") or extra_line(rid):
        return True
    import workspace_sports as ws
    s = ws._SNAP[sport]
    x = s["index"].get((book, rid))
    if x is None:
        return False
    import grade_every
    face = lambda r: ([(r.get("offer") or {}).get(k) for k in ("line", "revision", "over", "under")], [(r.get("scout") or {}).get(k) for k in _SCOUT])
    # Match the single-card path. Once this prop's source ends,
    # the cached board's companion rows must not veto a fresh native read.
    base, original = _graded(sport), _rec(x)
    read, period = grade_every._member_read(sport, original, base) if base else (None, False)
    marks = base.get("rows") or {}
    if read is not None and (time.time() >= read.donor_until or read.expired_pair(original, time.time())):
        marks = {}

    import workspace_listings
    here = workspace_listings.confirm(sport, book, rid, {"record": grade_every.member_row(sport, original), "books": [{"row_id": rid}]})
    # Mirror the single card's exact period binding. A moved or withdrawn
    # alias leaves an untouched raw price on a nonmatching companion.
    refs = {(q.get("platform"), q.get("row_id")): (q.get("revision"), q.get("line"))
            for q in doc.get("books") or []} if period else {}

    def side(bk, i):                                  # another app's line as the card lists it: its own letter, else the one ap-1 gave its row
        r = _rec(s["index"][(bk, i)])
        sc, mark = r["scout"], marks.get((str(bk), str(i)))          # mark: (grade, chance, side), grade_every's own form
        if period:
            if (bk, i) == (book, rid):
                mark = None
                if refs.get((bk, i)) == (original["offer"].get("revision"), original["offer"].get("line")):
                    sc = here["record"]["scout"]
            elif read is None or (read.period_inputs.get((bk, i)) or ())[:2] != refs.get((bk, i)):
                mark = None
        p, g = (mark[1], mark[0]) if mark and (not sc["grade"] or grade_every.reread(sport)) else (sc.get("p_side"), sc.get("grade"))
        return [r["offer"]["line"], r["offer"]["over"], r["offer"]["under"], p, g]
    omitted = workspace_listings.card_omissions(sport, book, rid, s)
    if (book, rid) in omitted:
        return False
    now = {i: side(bk, i) for bk, i in s["props"].get((x["e"], x["pkey"], x["st"], x["scope"]), [])
           if (bk, i) in s["index"] and (bk, i) not in omitted}
    then = {b["row_id"]: [b["line"], b["over"], b["under"], b["p_side"], b["grade"]] for b in doc.get("books") or []}
    own = here["books"][0]
    if rid in now and "over" in own:                  # the payout the app shows now, as the card prints it
        now[rid][1:3] = own["over"], own["under"]
    if face(doc.get("record") or {}) == face(here["record"]) and now == then:
        return True
    import self_audit                                 # a held line's card is scrubbed, so it differs from its row: its age decides
    import dfs_platforms
    age = api._shared_age(srv, ("ws_line", sport, book, rid) + dfs_platforms.key(book) + (ws.shared_line_state(s, book, rid, sport),))
    return bool(self_audit.holds_of(sport)) and age is not None and time.time() - age >= s["at"]


def _whole_line(srv, api, sport, book, rid):
    """False when an input was missing for now (a busy reader, a service that did not answer): the card is made again."""
    if sport == "cs2":
        return not getattr(api._LINE_TL, "hist_busy", False)
    if sport in ("nba", "nfl") and not rid.startswith("i-"):
        import workspace_sports as ws
        x = ws._SNAP[sport]["index"].get((book, rid)) or {}
        pid = x.get("pid")
        if pid and ws._PID_RE.match(str(pid)):
            return all(api._peek_shared(srv, ("ws_sp_file", p, sport, pid)) is not None for p in ("/api/sports/history", "/api/sports/player"))
    return True


def research_cut(key, short):
    """workspace_api's research build says whether a stage was left out. The answer is shared for 15 s, so the one a copy is made from may
    be a member's: what this thread saw itself is not enough."""
    now = time.time()
    with _LOCK:
        _CUT.pop(key, None)
        if short:
            for k in [k for k, t in _CUT.items() if now - t > 60]:
                _CUT.pop(k)
            _CUT[key] = now


def _whole_research(rec, doc):
    """False when a CS2 answer has no team form at all: usually a read that failed, now and then a pair of teams with no saved games."""
    if rec.get("sport") != "cs2" or (rec.get("market") or {}).get("stat") not in ("kills", "hs"):
        return True
    return not str((rec.get("event") or {}).get("id") or "").startswith("hltv:") or bool(doc.get("matchup"))


def prepare(srv, key, settle=False):
    """Make this card's copy through the single reads' own functions. settle: an input was missing on earlier tries too (a player with no
    saved file), so keep what a tap would show now, for SHORT_S. -> "ok", "settled" (kept that way), "partly" (kept without its
    research, which the phone then reads on its own), "gone", "later" (an input is missing or the row moved while it was made)."""
    import workspace_api as api
    sport, book, rid = key
    if not _may_build(srv, sport):
        return "later"
    clock = _Clock(sport)
    old = _STORE.get(key)
    sig = None
    if not extra_line(rid):
        sig = signature(*key)
        if sig is None:
            b = _board(sport)
            if b is None or time.time() - (b.get("at") or 0) > FRESH_S or rid.startswith("i-"):
                _refresh_board(srv, api, sport)
                sig = signature(*key)
                clock.mark("board")
        if sig is None:
            _STORE.pop(key)
            return "gone"
    at = time.time()
    api._LINE_TL.hist_busy = False
    got = api._line_answer(srv, sport, book, rid)
    clock.mark("line")
    if got is None or got[0] in (404, 410):
        _STORE.pop(key)
        return "gone"
    st, raw = got
    if st != 200:
        return "later"
    doc = json.loads(raw)
    if not _is_now(srv, api, sport, book, rid, doc):
        STATS["changed"] += 1
        return "later"
    short = not _whole_line(srv, api, sport, book, rid)
    if short:
        STATS["incomplete"] += 1
        if not settle:
            return "later"
    rec = doc.get("record") or {}
    parts = {"cards": Piece(raw)}
    research_at, whole, empty = at, True, False
    if api._research_on():
        had = old if old and sport == "cs2" and sig and old["sig"] == sig[0] and "research" in old["parts"] else None
        if had and at - had["research_at"] < RESEARCH_S:
            parts["research"], research_at = old["parts"]["research"], old["research_at"]
        else:
            if sport == "cs2":
                import player_research_cs2
                player_research_cs2._EARLY.on = True
            try:
                st, body = api._research_answer(srv, raw, background=True)
            except Exception:                         # noqa: BLE001 - research is optional: the phone reads it on its own
                st, body = 503, b""
            finally:
                if sport == "cs2":
                    player_research_cs2._EARLY.on = False
            whole = st == 200 and api._research_key(raw) not in _CUT
            if whole and not _whole_research(rec, json.loads(body)):
                whole = empty = settle
                research_at = 0.0                     # never carried over: read again with the next renewal
            if whole:
                parts["research"] = Piece(body)
                STATS["research"] += 1
            elif had and at - had["research_at"] < 2 * RESEARCH_S:       # a short read never takes away what the same row already had
                parts["research"], research_at = had["parts"]["research"], had["research_at"]
            clock.mark("research")
    if sport == "cs2" and book in api.BOOKS:
        x = api._SNAP["index"].get((book, rid))
        if x is not None:
            jobs = [("maps", api._pmaps_job(x))] + ([("series", api._pseries_job(x))] if api._series_on() else [])
            for name, (k, compute) in jobs:
                try:
                    st, body = srv.shared(k, compute, ttl=api.PMAPS_TTL)
                    if st == 200:
                        parts[name] = Piece(body)
                except Exception:                     # noqa: BLE001 - that part is read when the card is opened
                    pass
            clock.mark("maps")
    if sig is not None:
        after = signature(*key)
        if after is None or after[0] != sig[0]:
            STATS["changed"] += 1
            return "later"
    odds = _odds_here(srv, api, sport)
    until = sig[2] if sig and sig[2] and sig[2] > at else None
    # The batch bypasses grade_every.card_body. A stable publication and
    # unchanged row hash cannot extend any of the finished card's evidence.
    sc = rec.get("scout") or {}
    for cutoff in (sc.get("donor_until"), sc.get("exchange_until"), sc.get("alternate_until"),
                   sc.get("stake_until"), (doc.get("grade_reference") or {}).get("until")):
        if cutoff is not None:
            if type(cutoff) not in (int, float) or not math.isfinite(cutoff) or cutoff <= time.time():
                return "later"
            until = min(until if until is not None else math.inf, cutoff)
    end = _price_end(sport, key, doc, at)             # small-1231: the board row can stay as it was past the end of its price
    if end is not None:
        if end <= time.time():
            return "later"
        until = min(until if until is not None else math.inf, end)
    if sport == "nhl" and rec.get("price_ladder_only") and rec.get("offer", {}).get("expires_at"):
        until = min(until or float("inf"), rec["inventory_until"], rec.get("history_until", float("inf")))
    import workspace_market_edge
    e = {"sig": sig[0] if sig else None, "full": sig[1] if sig else None, "at": at, "until": until, "research_at": research_at, "odds": odds,
         "life": api.LINE_TTL if not sig else SHORT_S if short else LIFE_S, "parts": parts, "key": Piece((json.dumps(name_of(key)) + ":").encode()),
         "prop": workspace_market_edge.prop_key(rec), "books": (old or {}).get("books"),
         "bytes": sum(len(p.data) + 200 for p in parts.values()) + 2000}
    _books(srv, sport, e)
    clock.mark("books")
    _STORE.put(key, e)
    STATS["builds"] += 1
    if last_on() and sig and not short and not rid.startswith("i-v-"):
        _quiet(_keep, srv, key, raw, sig, at, doc, parts["cards"])
    clock.done()
    return "partly" if not whole else "settled" if short or empty else "ok"


def _price_end(sport, key, doc, at):
    """When the first price a newer sport's card prints is over (its own line, the other app's, a special line), or None: the kept copy ends
    with it. The app line itself ends with its row on the board, which knows the forecast and the source it stands on too."""
    import workspace_api as api
    if sport not in api.NEW_SPORTS:
        return None
    own = (doc.get("record") or {}).get("offer") or {}
    more = [_epoch(b["expires_at"]) for b in [*(doc.get("books") or ()), *(doc.get("price_ladder") or ())]
            if isinstance(b, dict) and b.get("expires_at")]
    ends = [t for t in more if t is None or t > at]   # another line that was over when the card was made is in that card already
    if own.get("expires_at"):
        ends.append(_epoch(own["expires_at"]))
    s = _board(sport)
    x = s and _entry(s, key[1:])
    if isinstance(x, dict) and "row" in x:
        import workspace_newsports
        ends.append(workspace_newsports._tab_deadline(x["row"]))
    return min((0 if t is None else t for t in ends), default=None)          # a time that cannot be read proves no price


def _books(srv, sport, e):
    """The card's Lines block, the answer GET card-lines gives for it, when card_books has a newer index than the one in hand. A copy whose
    block cannot be made has none: the phone reads it when the card is open."""
    import card_books
    if not card_books.on() or not _may_build(srv, sport):
        return
    try:
        idx, built = card_books.ready(srv, sport)      # card_books' one kept index per sport: at once, its next one made behind it
        if idx is None:
            return
        had = e.get("books")
        if had and had["built"] == built and had["prop"] == e["prop"] and time.time() < had.get("until", float("inf")):
            return
        import self_audit
        gen = self_audit.gen()
        st, doc = card_books.card(srv, sport, e["prop"])
        if st == 200:
            # A warm batch sends bytes only. After a quote ends, leave this
            # block to the direct card read until the worker ranks it again.
            import workspace_api as api
            newer = sport in api.NEW_SPORTS                 # small-1231: every line of a newer sport's block, whichever book lists it
            until = min((_epoch(x["expires_at"]) or 0 for x in doc.get("lines") or ()
                         if (newer or sport in ("nba", "nfl") and x.get("book") in ("prizepicks", "underdog"))
                         and x.get("expires_at") is not None), default=float("inf"))
            e["books"] = {"piece": Piece(json.dumps(doc, separators=(",", ":")).encode()), "at": time.time(),
                          "built": built, "gen": gen, "prop": e["prop"], "until": until}
            STATS["books"] += 1
    except Exception:                                 # noqa: BLE001 - the card is whole without it
        STATS["errors"] += 1


def _keep_books(srv, now):
    """The Lines blocks of the cards phones ask for, renewed with card_books' own index (one build per sport every 30 s, all members')."""
    with _LOCK:
        keys = [k for k, w in _WANT.items() if w["asked"] is not None and now - w["asked"] < BOOKS_ASKED_S]
    for key in keys:
        e = _STORE.get(key)
        if e is not None:
            _books(srv, key[0], e)


def _part(e, name, now):
    if name != "books":
        return e["parts"].get(name)
    import self_audit
    b = e.get("books")
    if b and 0 <= now - b["at"] <= BOOKS_S and now < b.get("until", float("inf")) and b["gen"] == self_audit.gen():
        return b["piece"]
    return None


def _odds_here(srv, api, sport):
    """Whether the sport's team prices were in memory (the research prints them when they are)."""
    return api._peek_shared(srv, ("ws_team_odds", sport)) is not None


def _may_build(srv, sport):
    """False when reading this sport's board here could start a read of a pick'em app. Dota's Underdog lines have no reader of their own:
    a board build starts it. Its cards are therefore made only from a board a member's read has just built, never from one built here."""
    if sport != "dota":
        return True
    with srv._RG:
        hit = srv._RESULTS.get(("ws_dota",))
    return bool(hit) and len(hit) > 3 and hit[1] == 200 and hit[3] - time.time() > 5


def _refresh_board(srv, api, sport):
    """The board's own shared read (its ttl, its single flight): nothing when it is current."""
    if not _may_build(srv, sport):
        return
    if sport == "cs2":
        api.snapshot(srv)
    elif sport == "lol":
        api._adapter("lol").snapshot(srv)
    else:
        s = api._adapter(sport).snapshot(srv, sport)
        if sport in ("nba", "nfl"):
            import workspace_listings
            workspace_listings.view(srv, sport, s)


# ---------------------------------------------------------------------------------------------------------------- the thread
def _due(srv, key, w, now):
    """0 = asked for and not there, 1 = there and getting old, None = nothing to do."""
    if now < w["due"] or not _may_build(srv, key[0]):
        return None
    asked = w["asked"] is not None and now - w["asked"] < WANT_S
    e = _STORE.get(key)
    s = None if extra_line(key[2]) else signature(*key, now=now)
    if e is None or (s is not None and s[0] != e["sig"]) or (e["until"] is not None and now >= e["until"]):
        return 0 if asked else 1
    age = now - e["at"]
    if e["sig"] is None:
        return 1 if age > e["life"] * .6 and now - (w["asked"] or 0) < 60 else None
    if age > min(e["life"] * .6, FRESH_S) if asked else age > SEED_FRESH_S:
        return 1
    if asked and age > MOVED_S:
        import workspace_api as api
        if s is not None and s[1] != e["full"] or not e["odds"] and _odds_here(srv, api, key[0]):
            return 1
    return None


def _rank(srv, key, w, now):
    try:
        return _due(srv, key, w, now)
    except Exception:                                 # noqa: BLE001 - a row this code cannot read is left to the single read
        w["due"] = now + 60
        STATS["errors"] += 1
        return None


def _next(srv, now):
    """(card, its entry, 0 asked for and missing / 1 a renewal) or None. Each card of the plan is looked at again as its turn comes."""
    fresh = False
    while True:
        if not _PLAN[1] or not 0 <= now - _PLAN[0] < PLAN_S:
            if fresh:
                return None
            fresh = True
            with _LOCK:
                for k in [k for k, w in _WANT.items() if now - max(w["asked"] or 0, w["seen"]) > WANT_S]:
                    _WANT.pop(k)
                items = list(_WANT.items())
            due = [((r, w["asked"] is None, w["tries"], w["asked"] or 0), key) for key, w in items if (r := _rank(srv, key, w, now)) is not None]
            due.sort(key=lambda x: x[0], reverse=True)
            _PLAN[:] = [now, [key for _, key in due]]
        while _PLAN[1]:
            key = _PLAN[1].pop()
            w = _WANT.get(key)
            r = None if w is None else _rank(srv, key, w, now)
            if r is not None:
                return key, w, r


def _pause(seconds):
    """The rest after a renewal: an ask for a card that is not there ends it."""
    _WAKE.wait(seconds)


def step(srv, sleep=time.sleep, pause=None):
    """One card. -> True when there was something to do."""
    _WAKE.clear()
    now = time.time()
    got = _next(srv, now)
    if got is None:
        return False
    key, w, rank = got
    if not _room(key[0]) or (rank and threading.active_count() > 250):       # members first
        STATS["gave_way"] += 1
        w["due"] = now + (.3 if rank == 0 else 2.0)
        sleep(.1)
        return True
    t, cpu = time.perf_counter(), time.thread_time()
    try:
        out = prepare(srv, key, settle=w["tries"] >= 2)
    except Exception:                                 # noqa: BLE001 - one card never stops the thread
        STATS["errors"] += 1
        out = "later"
    took, cpu = time.perf_counter() - t, time.thread_time() - cpu
    if out == "gone":
        with _LOCK:
            _WANT.pop(key, None)
            (_POP.get(key[0]) or {}).pop(key, None)
    elif out in ("later", "partly"):
        w["tries"] += 1
        w["due"] = time.time() + min(120, (1 if out == "later" else 15) * 2 ** min(w["tries"], 7))
    elif out == "ok":
        w["tries"] = 0
    if rank == 0:
        sleep(min(.25, max(.005, cpu * .5)))           # at most 2/3 of one core for cards a phone waits for
    else:
        (pause or sleep)(min(2.0, max(.05, cpu * 3, took * .5)))      # at most 1/4 of one core for renewals
    return True


def _keep_boards(srv, now):
    """The published board a copy is compared with, for sports phones ask about: renewed here when no member read it lately."""
    import workspace_api as api
    with _LOCK:
        sports = {k[0] for k, w in _WANT.items() if w["asked"] is not None and now - w["asked"] < WANT_S or k[0] == "cs2"}
    for sport in sports:
        s = _board(sport)
        if s is None or now - (s.get("at") or 0) > 25:
            try:
                _refresh_board(srv, api, sport)
            except Exception:                         # noqa: BLE001
                STATS["errors"] += 1


def _run(srv):
    kept = booked = 0.0
    while True:
        try:
            if not on():
                time.sleep(5)
                continue
            now = time.time()
            if now - kept > 10:
                kept = now
                _keep_boards(srv, now)
            if now - booked > BOOKS_EVERY:
                booked = now
                _keep_books(srv, now)
            if not step(srv, pause=_pause):
                _WAKE.wait(1.0)
                _WAKE.clear()
        except Exception:                             # noqa: BLE001 - the next turn tries again
            STATS["errors"] += 1
            time.sleep(1)


def start(srv):
    """The one thread, started by the first need. A server that cannot start a thread simply has no early copies."""
    if _THREAD[0] is not None and _THREAD[0].is_alive():
        return
    with _LOCK:
        if _THREAD[0] is not None and _THREAD[0].is_alive():
            return
        t = threading.Thread(target=_run, args=(srv,), name="cards-ready", daemon=True)
        try:
            t.start()
        except RuntimeError:
            return
        _THREAD[0] = t


# ---------------------------------------------------------------------------------------------------------------- the batch read
def name_of(key):
    return ":".join(quote(p, safe=KEEP_CHARS) for p in key)


def parse(q):
    """[(item as sent, (sport, book, id) or None)], each once, in order."""
    out, seen = [], set()
    text = q.get("items")
    if not isinstance(text, str) or len(text) > 4000:
        return out
    for item in text.split(","):
        if not item or item in seen or len(out) >= ITEMS_MAX:
            continue
        seen.add(item)
        parts = [unquote(p) for p in item.split(":")]
        good = len(parts) == 3 and parts[0].isalnum() and 0 < len(parts[1]) <= 40 and _ID.match(parts[1]) and _ID.match(parts[2])
        out.append((item, tuple(parts) if good else None))
    return out


def _why_not_ready(key, now):
    """The first thing that keeps this card's early copy from being sent, in the order of ready(). Counted only."""
    e = _STORE.get(key)
    if e is None:
        return "never made" if key not in _WANT or not _WANT[key]["tries"] else "tried, not made"
    if not 0 <= now - e["at"] < e["life"]:
        return "too old"
    if e["until"] is not None and now >= e["until"]:
        return "its clock ended"
    s = signature(*key, now=now)
    return "no board to compare" if s is None else "row changed" if s[0] != e["sig"] else "just made"


def answer(srv, items, sports, parts=PARTS, now=None):
    """The batch: (pieces, not ready, none, busy). sports: the ones this member sees. Copies only; nothing is read or built here."""
    import workspace_listings
    now = time.time() if now is None else now
    got, waiting, none = [], [], []
    for item, key in items:
        if key is None or key[0] not in sports or (
                key[0] in ("nba", "nfl") and key[2].startswith("s-") and workspace_listings.gone(*key)):
            none.append(item)
            continue
        e = ready(key, now)
        if e is not None:
            got.append((item, key, e))
        elif extra_line(key[2]) or _current(key[0], key[2], now) is None or signature(*key, now=now) is not None:
            waiting.append(item)
            try:
                why = key[0] + ": " + _why_not_ready(key, now)
                _NOT_READY[why] = _NOT_READY.get(why, 0) + 1
            except Exception:                          # noqa: BLE001 - a counter never costs an answer
                pass
        else:
            none.append(item)                          # not on the current board
            continue
        want(key, now)
        _count(key)
    out = []
    for name in PARTS:
        out.append(_OPEN[name])
        first = True
        for item, key, e in got:
            piece = _part(e, name, now) if name in parts else None
            if piece is None:
                continue
            if not first:
                out.append(_COMMA)
            first = False
            out.append(e["key"] if item == name_of(key) else Piece((json.dumps(item) + ":").encode()))
            out.append(piece)
    with _LOCK:
        busy = sum(1 for k, w in _WANT.items() if w["asked"] is not None and k not in _STORE) > QUEUE_MAX
    tail = {"age": {item: round(now - e["at"], 1) for item, _, e in got}, "not_ready": waiting, "none": none, "busy": busy}
    out.append(Piece(b"}," + json.dumps(tail, separators=(",", ":")).encode()[1:]))
    STATS["asks"] += 1
    STATS["items"] += len(items)
    STATS["served"] += len(got)
    STATS["not_ready"] += len(waiting)
    STATS["none"] += len(none)
    if waiting:
        _WAKE.set()
    return out


def get_lines(h, srv, q, member, scratch, name):
    """GET lines?items=: the early copies of the cards on a phone's screen. Same sign-in and the same sport access as GET line; research,
    maps and series only where their own reads answer. Records nothing."""
    import workspace_api as api
    if not on():
        return h.send(404, {"error": "not found"})
    items = parse(q)
    if not items:
        return h.send(400, {"error": "bad items"})
    if not srv.studio_rate_ok(member, None, bucket=_HITS, limit=ASKS_PER_MIN):
        return h.send(429, {"error": "slow down"}, headers={"Retry-After": "60"})
    allowed = api.access(h, srv, q)
    sports = {s for s in api.read_sports() if s == "cs2" or allowed.get(s)}
    import card_books
    v3 = api._v3_request(h)
    parts = (("cards",) + (("research",) if v3 and api._research_on() else ()) + (("maps",) if v3 else ()) + (("series",) if v3 and api._series_on() else ())
             + (("books",) if v3 and card_books.on() else ()))
    body = join(answer(srv, items, sports, parts))
    start(srv)
    headers = {"X-Served-At": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "Vary": "Accept-Encoding"}
    if srv.accepts_gzip(h.headers.get("Accept-Encoding")):
        headers["Content-Encoding"] = "gzip"
    else:
        body = gzip.decompress(body)
    return h.send(200, body, headers=headers)


def stats():
    """For /admin/line_timing.json."""
    steps, rows = {}, list(SPORT_STEPS) + list(MEMBER_STEPS)
    for r in rows:
        for k, v in r.items():
            if k not in ("at", "sport", "who"):
                steps.setdefault((r["sport"] + (" member" if r.get("who") else "")), {}).setdefault(k, []).append(v)
    pct = lambda v, q: sorted(v)[min(len(v) - 1, int(q * len(v)))]
    with _LOCK:
        wanted = len(_WANT)
        asked = sum(w["asked"] is not None for w in _WANT.values())
    return {"on": on(), **STATS, "not_ready_why": dict(_NOT_READY), "waited_for_board": {k: [n, round(v, 1)] for k, (n, v) in list(_WAITED.items())}, "wanted": wanted, "asked_for": asked, "store": _STORE.stats(),
            "last": {"on": last_on(), "reading": len(_FLIGHTS), "not_kept": dict(_NOT_KEPT), **_LAST.stats()}, "slow_reads": slow_reads(),
            "ms": {s: {k: {"n": len(v), "p50": pct(v, .5), "p90": pct(v, .9), "max": max(v)} for k, v in d.items()} for s, d in steps.items()}}
