"""board-instant 2026-12-22 (SCOUT_BOARD_FIRST, default on; "0" = no route, no pass, the page as before): the first page of a board as a
small answer of its own, "the pack".

An NBA / NFL board is 13-18 MB of JSON and a phone draws 40 players of it. The pack is a board document cut out of the very bytes members
get (after the self-audit holds): the lines page 1 needs as exact byte slices, plus the few totals the page prints. It is made once per
new board in ONE background thread for the whole process, never on a request, and only read afterwards.

  note(srv, sport, body, snap, same_have, until)   a finished board body: queue one make (O(1) for a body already seen)
  get(srv, sport) / get_all(srv, sports)           the kept answer, or None; never builds, waits or parses
  ask(srv, sports, board)                          no pack in hand: bring missing boards in the background with the same holds and prices

Which lines: the order of upgrade-hub.js rows() (openLines, sortFast, mapsFirst, sortEdge) on the default view. Players are taken by
their first row until 48, then every player tied with the 48th on the numeric part of the order (names and game ids sort by the phone's
own language and equal edges by the books' prices, so those ties are never cut here; the phone sorts again and checks).

A pack is served only while its board would be: until its earliest deadline (price-age hold, listing stop, quote expiry, the next start of
any open line, board age 20 s + the stale window) and while the self-audit holds, the switches and the price sources are the ones it was
made under (workspace_ready._sources). Scanning keeps spans and sort fields, one record decoded at a time: 15-20 MB for a moment on NBA /
NFL, about 8 MB kept for all sports."""
from collections import deque
import contextvars
import functools
import gzip
import hashlib
import json
import math
import os
import threading
import time
from datetime import datetime

import background_turn

PLAYERS, PLAYERS_MAX, RAW_MAX = 48, 96, 1_500_000
YIELD_EVERY, YIELD_S = 50, 0.0005
TURN_S = 4.0                 # a pack lets a running board pass or card index finish first for at most this long
FAIL_S = 5.0                 # a sport whose board could not be brought is asked again after this long
MX_LEFT_S = 40.0             # Market edge rows travel only while their own answer has at least this long to live
ALL_FRESH_S = 5.0            # the all-sports copy is put together again at most this often
AGAIN_S = 50.0               # a pack of an unchanged board is given its new time this long before its end (league_ready looks every 45 s)
COPY = ("sport", "version", "board_at", "feeds", "platforms", "coverage", "omitted")
TAIL = ("exchange_rows", "novig_rows", "comparison_rows")        # always last in a board body, never in a pack
NOT_OFFERED = ("nba", "nfl", "cs2", "lol", "soccer", "tennis", "dota")     # upgrade-hub.js NOT_OFFERED_SPORTS
GRADES = ("B-", "B", "B+", "A-", "A", "A+")
CONTRACT_LIFE = {"novig": 300, "polymarket": 900, "polymarket_us": 900, "kalshi": 900}  # upgrade-hub.js contractLife (display only)
MAPS = {"maps13": 0, "maps12": 1, "map1": 2}
MAP_SPORTS = ("cs2", "lol", "dota")
_LOCK = threading.Lock()
_KEPT, _SEEN, _PENDING, _FETCHING, _FAILED, _ALL = {}, {}, {}, {}, {}, {}
_CUTTING = {}    # sport -> identity of an active preview, with its original and monotonic deadlines
_ALL_LOCK = threading.Lock()
_EXTRA_READ = threading.BoundedSemaphore(1)  # across all All-sports batches; the heavy work still uses normal admission
_WORKER = [None]
STATS = {"made": 0, "same": 0, "rechecks": 0, "none": 0, "errors": 0, "fetches": 0, "served": 0, "empty": 0, "last_ms": {}, "why": {}}


def _on(name):
    return os.environ.get(name, "1").strip().lower() not in ("0", "false", "off", "no")


def on():
    return _on("SCOUT_BOARD_FIRST")


def faces_on():
    return _on("SCOUT_FACES_FIRST")


def warm_on():
    """SCOUT_BOARD_WARM_BOOT=0: nothing is made after a start until a member asks, as before."""
    return _on("SCOUT_BOARD_WARM_BOOT")


def reset():
    with _LOCK:
        for d in (_KEPT, _SEEN, _PENDING, _FETCHING, _FAILED, _ALL, _CUTTING):
            d.clear()
    STATS.update(made=0, same=0, rechecks=0, none=0, errors=0, fetches=0, served=0, empty=0, last_ms={}, why={})


class NoPack(Exception):
    """This board gets no pack (its reason); the page takes the path of before."""


# ---------------------------------------------------------------------------------------------------------------- the hub's order

def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _d(v):
    return v if isinstance(v, dict) else {}


@functools.lru_cache(maxsize=4096)                      # a board repeats a few hundred start times over thousands of rows
def _ts(v):
    t = datetime.fromisoformat(v)                       # ValueError / TypeError = a time this module does not read: no pack
    if t.tzinfo is None:
        raise ValueError("time without a zone")
    return t.timestamp()


# The order Chromium and WebKit give to ids in localeCompare (ICU root): punctuation, digits, letters without regard to case. Only used
# to cut between games of one start time, and the phone checks that cut in its own language.
_PUNCT = {c: i for i, c in enumerate("_-,;:!?.'\"()[]{}@*/\\&#%`^+<=>|~$")}


def _collate(s):
    return [(0, _PUNCT[c]) if c in _PUNCT else (1, ord(c)) if c.isdigit() else (2, ord(c)) for c in s.lower()] + [(3, 0)], s.swapcase()


def rules():
    """The numbers the page's order reads from /me: (is there an Edge column, does a rated line sort by EV, Underdog's break-even)."""
    import board_parity
    import workspace_h2h
    cols, ev = workspace_h2h.board_enabled(), board_parity.on("edge")
    be = None
    if cols:
        from gradecore import payouts
        be = payouts.break_even("underdog", "standard", 2)
    return cols or ev, ev, be if _num(be) else None


def _off_fact(s):
    f = s.get("offer_fact")
    return isinstance(f, dict) and f.get("actionable") is False


def _not_offered(r, s, o):
    side, extra = s.get("side"), r.get("extra")
    if r["sport"] not in NOT_OFFERED or side not in ("over", "under") or (extra and not _d(extra).get("graded")):
        return False
    if _d(s.get("hold")).get("label") in ("Over only", "Under only"):           # C.oneSided
        return False
    return not _d(o.get(side)).get("offered") or _off_fact(s)


def _edge(r, s, o, off, use_ev, ud_be):
    """(edgeValue, 1 when it is a rated EV) or (None, 0)."""
    if off or s.get("ap") and s["ap"] not in ("form", "books", "model+books", "model"):
        return None, 0
    par, side, m = r.get("parity"), s.get("side"), r["market"]
    if (not isinstance(par, dict) or not _num(par.get("be"))
            or (o["platform"] == "prizepicks" and not (_d(o.get("over")).get("offered") is True and _d(o.get("under")).get("offered") is True))):
        par = None
    if use_ev and not s.get("ap") and par and _num(par.get("ev")):
        return par["ev"] * 100, 1
    if not side or not _num(s.get("p_side")) or m.get("line_type") != "standard":
        return None, 0
    pay = _d(o.get(side)).get("payout")
    even = _num(pay) and abs(pay - 1) <= 1e-9
    if par and (o["platform"] != "underdog" or even):
        return (s["p_side"] - par["be"]) * 100, 0
    if o["platform"] != "underdog" or ud_be is None or not even:
        return None, 0
    return (s["p_side"] - ud_be) * 100, 0


def _edge_tier(s, value):
    """The phone's edgeTier. Comparable estimates stay visible, separately from verified EV.

    A positive research gap follows the sport's own positive gaps. No-stake and
    uncalibrated rows stay at the back. This does not promote a pick into a slip.
    """
    soft = s.get("no_stake") in ("comparison", "entry_price") and _d(s.get("sizing")).get("reason") == s["no_stake"]
    if (s.get("no_stake") and not soft) or s.get("uncalibrated") or (s.get("ga") and not s.get("ap")):
        return 4
    return (2 if value is not None and value <= 0 else 0) + int(bool(s.get("ap")))


class _Line:
    __slots__ = ("a", "b", "ok", "platform", "event", "player", "stat", "period", "label", "start", "t", "lock", "going", "v", "ev", "tier",
                 "view_only", "a_grade", "graded", "moved", "held", "side", "league", "expires", "name", "rank_by", "team",
                 "alternate", "seen", "who")


def _player_alternate(r, s, o, m):
    """web/upgrade-lines.js playerAlternate. A one-sided price is not proof of an alternate."""
    kind = str(m.get("line_type") or "").lower()
    if (r.get("price_ladder_only") or m.get("promo") or o.get("promotional")
            or kind in ("goblin", "gob", "demon", "dem", "promo", "taco", "boost", "discount")):
        return True
    if r.get("exchange_only") or r.get("comparison_only"):
        return False
    pickem = o["platform"] in ("prizepicks", "underdog") or _d(r.get("extra")).get("kind") == "pickem"
    return kind in ("alt", "alternate", "ladder rung") or (pickem and bool(s.get("std")))


def _contract_window(r, o, life):
    """Mirror contractEnd on exchange quotes inside records. The grade can have an earlier, separate deadline."""
    age = o.get("age_s", 0)
    if not _num(age) or age < 0:
        return math.inf, -math.inf
    try:
        seen = _ts(o["seen_at"])
        end = seen + life - age
        over, under = _d(o.get("over")), _d(o.get("under"))
        for part in (o, r["market"], r["event"], r["state"], over if over.get("offered") else None,
                     under if under.get("offered") else None):
            if part and part.get("expires_at") is not None:
                end = min(end, _ts(part["expires_at"]))
        return seen, end
    except (KeyError, ValueError, TypeError, OverflowError, OSError):
        return math.inf, -math.inf  # an unknown clock hides only the affected quote


def _read(r, a, b, use_ev, ud_be, hits):
    """One record's sort and count fields (the record itself is dropped). ok: True / False, or None = its feed's state decides."""
    s, o, e, m, st = r["scout"], r["offer"], r["event"], r["market"], r["state"]
    x = _Line()
    x.a, x.b, x.platform = a, b, o["platform"]
    x.event, x.player, x.stat, x.period = e.get("id"), r["player"].get("key"), m.get("stat"), m.get("period")
    x.who = r["player"].get("group") or x.player        # the page's own player key (upgrade-lines.js playerKey)
    x.label, x.start, x.name = m.get("stat_label") or m.get("stat"), e.get("start_utc"), r["player"].get("name") or ""
    x.t = _ts(x.start)
    x.lock = min(x.t, _ts(e["lock_utc"])) if e.get("lock_utc") else x.t
    x.going = e.get("started") or e.get("locked") or e.get("status") not in (None, "scheduled", "pregame", "upcoming")
    x.alternate = _player_alternate(r, s, o, m)
    off = _not_offered(r, s, o)
    kind = st.get("kind")
    good = kind in ("fresh", "ok", "ready", "live") or (kind == "held" and off and "side not offered" in str(st.get("reason") or "").lower())
    # Match expiredOffer on timed rows. A quote seen in the future cannot
    # join a first page before the full board would accept it.
    timed = r.get("price_ladder_only") or r.get("inventory_only")
    x.seen = x.expires = None
    life = CONTRACT_LIFE.get(x.platform)
    if life:
        x.seen, x.expires = _contract_window(r, o, life)
    elif timed or o.get("expires_at") or x.platform == "dabble":
        x.seen = _ts(o["seen_at"]) if o.get("seen_at") else math.inf
        x.expires = _ts(o["expires_at"]) if o.get("expires_at") is not None else math.inf
    if x.seen is not None:
        if timed and _num(r.get("inventory_until")):
            x.expires = min(r["inventory_until"], x.expires)
        elif timed and (r.get("inventory_only") or r.get("inventory_until") is not None or not o.get("expires_at")):
            x.expires = -math.inf
        if x.platform == "dabble":
            x.expires = min(x.seen + 900, x.expires)
    x.ok = True if r.get("inventory_only") else (None if good else False)
    x.v, x.ev = _edge(r, s, o, off, use_ev, ud_be)
    x.tier = _edge_tier(s, x.v)
    x.view_only = 1 if r.get("view_only") else 0
    side = s.get("side")
    pick = not _off_fact(s) and not (side in ("over", "under") and _d(o.get(side)).get("offered") is False)
    x.graded = s.get("grade") in GRADES and not s.get("hold") and pick
    x.a_grade = x.graded and GRADES.index(s["grade"]) >= 3
    x.moved = o.get("moved_from") is not None
    x.held, x.side, x.league = bool(s.get("letter_held")), bool(side), e.get("competition") or None
    x.rank_by, x.team = _rank_by(r, s, o, hits), str(r["player"].get("team") or "").strip().lower()
    return x


def _rank_by(r, s, o, hits):
    """(value, basis) a player's place in his match goes by: web/v3/research.js trend() and matchRankIndex()."""
    h, cs2 = _d(r.get("history")), r["sport"] == "cs2" and not r.get("extra")
    if cs2:
        h = _d(hits.get(f'{o["platform"]}|{o["offer_id"]}'))
        h = h if h.get("line") == o.get("line") else {}
    t = h.get("trend")
    avg = t[0] if isinstance(t, (list, tuple)) and len(t) == 5 and all(map(_num, t)) else None
    if avg is None and not cs2 and _d(h.get("l10")).get("n") and r["sport"] != "lol":
        avg = h.get("avg")
    for basis, v in enumerate((avg, s.get("projection"), o.get("line"))):
        if _num(v) and v >= 0:
            return v, basis
    return None


def _places(lines, pick):
    """[rank, players, share of the team's listed total or null, basis] for every row of the pack, or 0: "In match #5 of 12" on the phone
    card counts the whole board, which the page does not have yet. The same rule over the same open lines in the same order."""
    want = {(x.event, x.stat, x.period) for x in pick}
    groups = {}
    for x in lines:
        k = (x.event, x.stat, x.period)
        if k in want and all(k) and x.player and x.rank_by:
            g, (v, basis) = groups.setdefault(k, {}), x.rank_by
            old = g.get(x.player)
            if old is None or (basis == 0 and old[1] != 0) or (basis == old[1] and v > old[0]):
                g[x.player] = (v, basis, x.team)
    out = {}
    for k, g in groups.items():
        if len(g) < 2:
            continue
        order = sorted(g.items(), key=lambda p: -p[1][0])
        sums, teams, rank, last = {}, {}, 1, None
        for _, (v, _b, team) in order:
            if team:
                sums[team], teams[team] = sums.get(team, 0) + v, teams.get(team, 0) + 1
        for i, (p, (v, basis, team)) in enumerate(order):
            if i and v < last:
                rank = i + 1
            last = v
            share = math.floor(100 * v / sums[team] + .5) if teams.get(team, 0) >= 2 and sums[team] > 0 else None
            out[k + (p,)] = [rank, len(order), share, basis]
    return [out.get((x.event, x.stat, x.period, x.player), 0) for x in pick]


def _open(x, feeds, now):
    """upgrade-hub.js openLines: not started, and unavailableReason() is null."""
    if x.going or x.lock <= now or (x.seen is not None and not x.seen <= now < x.expires):
        return False
    if x.ok is not None:
        return x.ok
    f = feeds.get(x.platform)
    return not f or _d(f).get("state") == "ok"


# ---------------------------------------------------------------------------------------------------------------- one board -> one pack

def _scan(sport, body, now):
    """(raw top-level values, lines in board order, end of the part that is not a price-only tail)."""
    if not body.isascii():
        raise NoPack("not ascii")
    text = body.decode("ascii")                         # one byte per character: positions in it are positions in the body
    dec, ws = json.JSONDecoder(), json.decoder.WHITESPACE.match
    value = dec.raw_decode
    _edge_on, use_ev, ud_be = rules()
    hits = _published_hits() if sport == "cs2" else {}
    top, lines = {}, {}

    def expect(i, chars):
        i = ws(text, i).end()
        if text[i] not in chars:
            raise NoPack("not a board")
        return i
    # A fixed sleep per 50 lines cost over 260 scheduling turns on a
    # 13k-line board. Charge only this thread's CPU, not time spent waiting
    # for foreground work. Check at the same 50-line boundaries and yield
    # after 4 ms of work or 200 lines even on a coarse clock.
    cpu = getattr(time, "thread_time", None) if _on("SCOUT_PREVIEW_SLICE_0102") else None
    resume = cpu() if cpu else 0.
    previous = 0
    i, end, seen = expect(0, "{") + 1, len(body), 0
    while True:
        i = ws(text, i).end()
        if text[i] == "}":
            break
        at = i
        key, i = value(text, i)
        if key in TAIL:
            end = at
            break
        i = ws(text, expect(i, ":") + 1).end()
        if key != "records":
            v, j = value(text, i)
            if key in COPY:
                top[key] = (body[i:j], v)
        else:
            j = ws(text, expect(i, "[") + 1).end()
            while text[j] != "]":
                r, k = value(text, j)
                if not isinstance(r, dict):
                    raise NoPack("a row that is not a record")
                if not r.get("exchange_only") and r.get("sport") == sport:      # loadBoard's own record check
                    o = _d(r.get("offer"))
                    if o.get("platform") and o.get("offer_id") is not None and all(isinstance(r.get(f), dict) for f in ("event", "player", "market", "state", "scout", "history")):
                        lines[o["platform"], str(o["offer_id"])] = _read(r, j, k, use_ev, ud_be, hits)
                r = None
                j = expect(k, ",]")
                if text[j] == ",":
                    j = ws(text, j + 1).end()
                seen += 1
                if seen % YIELD_EVERY == 0 and (not cpu or seen - previous >= 4 * YIELD_EVERY or cpu() - resume >= .004):
                    time.sleep(YIELD_S)
                    previous = seen
                    if cpu:
                        resume = cpu()
            j += 1
        i = expect(j, ",}")
        if text[i] == ",":
            i += 1
    if "sport" in top and top["sport"][1] != sport:
        raise NoPack("another sport's board")
    return top, lines, end


def _choose(lines, edge_on):
    """The hub's default order over the open lines -> (sort used, players taken in order, {player: its lines}, tied game keys)."""
    by_edge = edge_on and any(x.v is not None for x in lines)
    researched = {x.event for x in lines if not x.view_only} if any(x.view_only for x in lines) else set()
    collated = {}

    def start(x):
        c = collated.get(x.event)
        if c is None:
            c = collated[x.event] = _collate(str(x.event))
        return x.t, 0 if x.event in researched else 1, c, x.view_only, x.name.casefold()

    def numeric(x):                                     # the part of the order that is the same in every language
        if by_edge and x.v is not None:
            return 0, x.tier, -x.ev, -x.v
        return 1, x.t, 0 if x.event in researched else 1
    ordered = sorted(lines, key=lambda x: (numeric(x) if by_edge else (1,), start(x)))      # stable, as the browser's sort
    first, groups = {}, {}
    for x in ordered:                                   # mapsFirst moves lines inside a player's own prop: his place stays his first line's
        p = (x.event, x.who)
        first.setdefault(p, x)
        groups.setdefault(p, []).append(x)
    players, tied = list(first), None
    if len(players) > PLAYERS:
        cut = numeric(first[players[PLAYERS - 1]])
        n = PLAYERS
        while n < len(players) and numeric(first[players[n]]) == cut:
            n += 1
        if n > PLAYERS_MAX:
            if cut[0] != 1:
                raise NoPack("too many players on one edge")
            a = next(i for i, p in enumerate(players) if numeric(first[p]) == cut)
            tied = list(dict.fromkeys(p[0] for p in players[a:n]))              # games of one start time, in id order, each whole
            n = PLAYERS
            while n < len(players) and players[n][0] == players[n - 1][0]:
                n += 1
            if n > PLAYERS_MAX:
                raise NoPack("too many players in one game")
        players = players[:n]
    return ("edge" if by_edge else "start"), players, first, groups, tied, researched


def make(srv, sport, body, snap, until=math.inf, now=None):
    """-> (document bytes up to the "first" block, that block without `until` and the extras, records of the pack, rows' own deadline,
    end of the non-price part of the body)."""
    now = time.time() if now is None else now
    top, everything, end = _scan(sport, body, now)
    feeds = _d(top["feeds"][1]) if "feeds" in top else {}
    # The default rows and quick filters hide alternates. Book availability,
    # the card's exact price ladder and match rank still use the full pool.
    pool = [x for x in everything.values() if _open(x, feeds, now)]
    lines = [x for x in pool if not x.alternate]
    order, players, first, groups, tied, researched = _choose(lines, rules()[0])
    want = set()
    for p in players:
        x = first[p]
        want.add((x.event, x.who, x.stat, None if sport in MAP_SPORTS else x.period))
    pick = [x for x in everything.values() if (x.event, x.who, x.stat, None if sport in MAP_SPORTS else x.period) in want]
    pick.sort(key=lambda x: x.a)
    if sum(x.b - x.a for x in pick) > RAW_MAX:
        raise NoPack("over 1.5 MB")
    rows = [body[x.a:x.b] for x in pick]
    dues = [t for x in pool for t in (x.lock, x.expires) if t is not None and t > now]
    dues += [x.expires for x in pick if x.expires is not None and x.expires > now]
    dues += [x.seen for x in everything.values() if x.seen is not None and now < x.seen < min(x.expires, x.lock)]
    head = [b'"%s":%s' % (k.encode(), top[k][0]) for k in COPY if k in top]
    if "sport" not in top:
        head.insert(0, b'"sport":' + json.dumps(sport).encode())
    head.append(b'"records":[' + b",".join(rows) + b"]")
    doc = b"{" + b",".join(head) + b',"first":'
    key = lambda e: f"{sport}|{e}"
    books, starts = {}, {}
    for x in pool:
        books[x.platform] = books.get(x.platform, 0) + 1
    for x in lines:
        starts[x.start] = starts.get(x.start, 0) + 1
    counts = {"players": len(groups), "lines": len(lines), "books": books, "moved": sum(x.moved for x in lines),
              "starts": sorted(starts.items(), key=lambda kv: _ts(kv[0]))}
    if any(x.graded for x in pool):                     # the page shows the A chip only on a board with a letter
        counts["grade_a"] = sum(x.a_grade for x in lines)
    held = list(dict.fromkeys(x.label for x in lines if x.held))
    if held:
        counts["held"] = {"stats": held, "part": any(x.side and not x.held and x.label not in held for x in lines)}
    if sport in ("soccer", "tennis"):                   # the league select's own rule: every line not started
        counts["leagues"] = len({x.league for x in everything.values() if x.league and not x.going and x.lock > now})
    block = {"v": 1, "sort": order, "players": len(players), "all": len(players) == len(groups),
             "more": {f"{sport}|{e}|{p}": len(groups[e, p]) - 1 for e, p in players}, "counts": counts, "place": _places(pool, pick)}
    if researched:
        block["re"] = [e for e in dict.fromkeys(p[0] for p in players) if e in researched]
    if tied:
        block["tie_games"] = [key(e) for e in tied]
    return doc, block, [json.loads(b) for b in rows], min(dues, default=math.inf), end


def _published_hits():
    import workspace_api as wa
    got = wa._HITS_DOC.get("published")
    return got[2] if got else {}


def _hits(snap, records):
    """CS2: the hit strip's rows of the pack from the copy /hits serves, each only while it still belongs to this very board row (line,
    player, match, period). A row the finished copy of these same board rows has no history for comes with its line alone, so the page
    draws it as it will stay (no loading cells that go away again). No history is read and the filler is not woken."""
    import workspace_api as wa
    published = wa._HITS_DOC.get("published")
    if not published:
        return {}
    done = wa._HITS_DOC.get("ttl") == wa.HITS_TTL and published[0] == wa._hits_key(snap)[1]
    cols, out = wa.workspace_h2h.board_enabled(), {}
    index = {f"{book}|{rid}": x for (book, rid), x in list((snap.get("index") or {}).items())}
    for r in records:
        name = f'{r["offer"]["platform"]}|{r["offer"]["offer_id"]}'
        x = index.get(name)
        if x is not None and name in published[2] and published[3].get(name) == wa._hits_sig(x, cols):
            out[name] = published[2][name]
        elif x is not None and done and name not in published[2]:
            out[name] = {"line": x.get("line")}
    return out


def _market(srv, sport, records):
    """(this pack's rows of the kept Market edge answer, until when), or None."""
    import workspace_market_edge as wme
    got = wme.peek(srv, sport)
    if got is None or got[1] - time.time() < MX_LEFT_S:
        return None
    d = json.loads(got[0])
    rows = {f'{r["offer"]["platform"]}|{r["offer"]["offer_id"]}' for r in records}
    props = {wme.prop_key(r) for r in records}
    return {**d, "rows": {k: v for k, v in d["rows"].items() if k in rows}, "props": {k: v for k, v in d["props"].items() if k in props}}, got[1]


def _extras(srv, sport, records, snap):
    """The parts that come from other kept answers, each left out when there is none. Nothing is built, waited for or asked.
    -> ({part: value}, until when they may be shown)"""
    out, until = {}, math.inf
    try:
        if sport == "cs2" and (got := _hits(snap, records)):
            out["hits"] = got
        if got := _market(srv, sport, records):
            out["mx"], until = got
    except Exception:                                   # noqa: BLE001 - the page asks for both itself, as before
        STATS["errors"] += 1
    if faces_on():
        try:
            import img_index
            got = getattr(img_index, "first", lambda *a: {})(srv, sport, records, snap)
            if got:
                out["pics"] = got
        except Exception:                               # noqa: BLE001 - pictures are optional: the page's own list brings them
            STATS["errors"] += 1
    return out, until


# ---------------------------------------------------------------------------------------------------------------- keeping them

def _life(srv):
    """How old a board may be under a pack: what the snapshot layer itself would serve (20 s + its stale window)."""
    import workspace_sports as ws
    return ws.BOARD_TTL + (srv._board_stale(("ws_sports",)) or 0)


def _board_now(sport):
    """The snapshot members' reads are answered from at this moment, or None (nothing is built)."""
    import workspace_api as wa
    if sport == "cs2":
        s = wa._SNAP
    else:
        mod = wa._adapter(sport)
        if sport in wa.NEW_SPORTS and not mod.visible(sport):
            return None
        s = getattr(mod, "_SNAP", None)
        s = s if sport in ("lol", "dota") else (s or {}).get(sport)
    return s if s and s.get("body") is not None else None


def _usable(srv, sport, e, now):
    s = _board_now(sport)
    if (s is None or (s.get("at") or 0) < e["snap_at"] or not e["at"] <= now < e["until"]
            or s.get("hold_rev", 0) != e.get("hold_rev", 0)):
        return False
    import workspace_ready
    if e.get("nowait"):
        return workspace_ready.pack_ok(srv, sport, e, now)
    if workspace_ready.withdrawn(sport, e.get("listing_basis"), now):
        return False
    got = workspace_ready._sources(sport, now)
    return got[0] == e["same"] and e["have"] <= got[1]


def note(srv, sport, body, snap, same_have, until=None):
    """A finished v3 board body (the held copy members get). same_have = workspace_ready._sources read BEFORE that body was put together:
    a hold set in between makes the pack unusable instead of wrong. Queues one make; the same body again costs two dict reads."""
    if not on() or not isinstance(body, bytes) or not snap or not snap.get("at"):
        return False
    at, now = snap["at"], time.time()
    if now >= at + _life(srv):
        return False
    basis = snap.get("listing_basis")
    key = (id(body), len(body), body[-64:], snap.get("gen"), at, until, snap.get("hold_rev", 0), basis and basis.omitted, _hits_at(sport))
    if _SEEN.get(sport) == key:
        return False
    due = snap.get("price_due")
    ends = [x for x in (until, snap.get("history_until"), snap.get("exchange_due"),
                          due if due and due > now else None, at + _life(srv)) if x is not None]
    with _LOCK:
        if _SEEN.get(sport) == key:
            return False
        _SEEN[sport] = key
        _PENDING[sport] = (srv, body, dict(snap), same_have[0], same_have[1], min(ends))
        if _WORKER[0] is not None:
            return True
        _WORKER[0] = t = threading.Thread(target=_work, name="board-first", daemon=True)
    try:
        t.start()
    except BaseException:                               # no thread under load: the next board tries again
        with _LOCK:
            _WORKER[0] = None
            _PENDING.pop(sport, None)
            _SEEN.pop(sport, None)
        return False
    return True


def wants(sport, now=None):
    """Is a new pack needed although the board's lines stayed the same: none in hand, its time is nearly over, or the hit rates changed."""
    if not on():
        return False
    e, seen = _KEPT.get(sport), _SEEN.get(sport)
    return e is None or seen is None or e["until"] - (time.time() if now is None else now) < AGAIN_S or seen[-1] != _hits_at(sport)


def _hits_at(sport):
    if sport != "cs2":
        return None
    import workspace_api as wa
    return wa._HITS_DOC.get("at")


def _work():
    # One short queue of finished boards shares a single courtesy wait.
    # Otherwise 14 sports x 4s contention can consume most of a board's life
    # before a single byte is read. Never widen the worker pool or a deadline.
    import membudget
    batch = set()
    while True:
        with _LOCK:
            sport = next(iter(_PENDING), None)
            if sport is None:
                _WORKER[0] = None
                return
            job = _PENDING.pop(sport)
            seen = _SEEN.get(sport)
            # The worker is already making the requested page even after it
            # pops the queue. Do not start another optional refresh meanwhile.
            cutting = None
            if _on("SCOUT_PREVIEW_JOIN_1229"):
                _CUTTING[sport] = cutting = (job[-1], time.monotonic() + FAIL_S)
        t0 = time.perf_counter()
        try:
            if cutting and time.time() >= job[-1]:
                raise NoPack("its board has ended")
            # A second board for any sport always starts a new batch, so
            # a continuously refilled queue cannot run without yielding.
            if sport in batch:
                batch.clear()
            first = not batch
            if first:
                budget_end = time.monotonic() + TURN_S
            batch.add(sport)
            if not first and _on("SCOUT_PREVIEW_BURST_0102"):
                # The scan is bounded (one decoded record at a time). Reserve
                # headroom before shortening a wait. Under pressure keep the
                # original pacing, never spin up a parallel scan.
                with membudget.optional_turn(96) as room:
                    patience = max(0., budget_end - time.monotonic()) if room else TURN_S
                    with background_turn.turn(patience):
                        _one(sport, *job, cutting=cutting)
            else:
                with background_turn.turn(TURN_S):
                    _one(sport, *job, cutting=cutting)
        except NoPack as e:
            STATS["none"] += 1
            STATS["why"][sport] = str(e)
        except Exception as e:                          # noqa: BLE001 - the last pack stands until its own limits
            STATS["errors"] += 1
            STATS["why"][sport] = f"{type(e).__name__}: {str(e)[:120]}"
            # Unexpected failure, unlike a deterministic NoPack. A later
            # request for the same publication must be able to recover.
            with _LOCK:
                if sport not in _PENDING and _SEEN.get(sport) is seen:
                    _SEEN.pop(sport, None)
        finally:
            if cutting:
                with _LOCK:
                    if _CUTTING.get(sport) is cutting:
                        del _CUTTING[sport]
        STATS["last_ms"][sport] = round((time.perf_counter() - t0) * 1000)
        job = None


def _one(sport, srv, body, snap, same, have, until, *, cutting=None):
    now = time.time()
    if cutting and now >= until:
        raise NoPack("its board has ended")
    old = _KEPT.get(sport)
    digest = lambda n: hashlib.blake2b(memoryview(body)[:n], digest_size=16).digest()
    hits_at = _hits_at(sport)                           # CS2: a player's place goes by those averages
    if old and old["hits_at"] == hits_at and now < old["rows_until"] and len(body) >= old["end"] and digest(old["end"]) == old["digest"]:
        doc, block, rows_until, end, sign = old["raw"][:old["cut"]], old["block"], old["rows_until"], old["end"], old["digest"]
        records = json.loads(doc[:-len(b',"first":')] + b"}")["records"]
        STATS["same"] += 1                              # the same lines: only the price rows behind them, a deadline or a hit rate moved
    else:
        doc, block, records, rows_until, end = make(srv, sport, body, snap, until, now)
        sign = digest(end)
    more, ends = _extras(srv, sport, records, snap)
    until = min(until, rows_until, ends)
    if until <= time.time():
        raise NoPack("its board has ended")
    first = {**block, "until": math.floor(until * 1000) / 1000, **more}
    raw = doc + json.dumps(first, separators=(",", ":"), allow_nan=False).encode() + b"}"
    e = {"raw": raw, "cut": len(doc), "block": block, "br": srv.compress_br(raw, "application/json")[1], "gz": None, "until": until,
         "listing_basis": snap.get("listing_basis"), "nowait": snap.get("nowait"),
         "hold_rev": snap.get("hold_rev", 0), "rows_until": rows_until, "end": end, "digest": sign, "hits_at": hits_at, "at": now, "snap_at": snap["at"], "same": same, "have": have}
    with _LOCK:
        if cutting and _CUTTING.get(sport) is not cutting:
            return                                  # reset during the build
        if old is None or _KEPT.get(sport) is not old or old["snap_at"] <= e["snap_at"]:
            _KEPT[sport] = e
    STATS["made"] += 1
    STATS["why"].pop(sport, None)


def get(srv, sport):
    """The kept pack, or None. Reads only."""
    e, now = _KEPT.get(sport), time.time()
    if e is None:
        return None
    try:
        if _usable(srv, sport, e, now):
            return e
    except Exception:                                   # noqa: BLE001 - this sport's page only, the others are shown
        STATS["errors"] += 1
    with _LOCK:                                         # past its limits for good: free it, and let the same body be made again
        if _KEPT.get(sport) is e:
            del _KEPT[sport]
            _SEEN.pop(sport, None)
    return None


def _same(e):
    """A combined pack may span ordinary price polls, never a changed forecast or primary removal. NBA / NFL (board_nowait): nor another
    board, or another change of the same one. Every board counts its changes from 0, so the number alone does not say whose it is."""
    basis, nowait = e.get("listing_basis"), e.get("nowait")
    return (e["same"], e["have"], e.get("hold_rev", 0), basis and basis.omitted, basis and basis.analysis,
            nowait and (nowait[0].uid, nowait[1]))


def get_all(srv, sports):
    """({"raw", "br", "gz"} of every pack in hand for these sports, or None; the sports without one). Members with the same sports get the
    same bytes; put together at most every ALL_FRESH_S while nothing in it has ended."""
    have = {s: e for s in sports if (e := get(srv, s))}
    missing = [s for s in sports if s not in have]
    if not have:
        return None, missing
    key = tuple(have)

    def fresh():
        a, now = _ALL.get(key), time.time()
        if a and (a["parts"] == {s: id(e) for s, e in have.items()} or now - a["at"] < ALL_FRESH_S) and now < a["until"] and all(
                a["same"][s] == _same(e) for s, e in have.items()):
            return a
    a = fresh()
    if a is None:
        with _ALL_LOCK:
            a = fresh()
            if a is None:
                until = min(e["until"] for e in have.values())
                raw = (b'{"sport":"all","first":' + json.dumps({"v": 1, "until": math.floor(until * 1000) / 1000}, separators=(",", ":")).encode() + b',"packs":{'
                       + b",".join(json.dumps(s).encode() + b":" + e["raw"] for s, e in have.items()) + b"}}")
                a = {"raw": raw, "br": srv.compress_br(raw, "application/json")[1], "gz": None, "until": until, "at": time.time(),
                     "parts": {s: id(e) for s, e in have.items()}, "same": {s: _same(e) for s, e in have.items()}}
                with _LOCK:
                    while len(_ALL) >= 2:               # members differ by a sport at most: two copies are enough
                        _ALL.pop(next(iter(_ALL)))
                    _ALL[key] = a
    return a, missing


def gzipped(e):
    if e["gz"] is None:
        with _ALL_LOCK:
            if e["gz"] is None:
                e["gz"] = gzip.compress(e["raw"], 6)
    return e["gz"]


# ---------------------------------------------------------------------------------------------------------------- bringing a board

def discovery(board):
    """Yield the last build slot on each optional pack. A directly requested
    sport still has the normal board path and all of its original checks."""
    def read(srv, sport):
        with background_turn.discovery():
            return board(srv, sport)
    read.optional_preview = True
    return read


def ask(srv, sports, board):
    """At most one active preview read per sport. A slow sport on All
    must not hold the other sports behind its network wait."""
    now, mine, ticket = time.time(), [], object()
    with _LOCK:
        for s in sports:
            cutting = _CUTTING.get(s)
            if cutting and now < cutting[0] and time.monotonic() < cutting[1]:
                continue
            if s not in _FETCHING and s not in _PENDING and now >= _FAILED.get(s, 0):
                _FETCHING[s] = ticket
                mine.append(s)
    if not mine:
        return False
    try:
        ctx = contextvars.copy_context()
        threading.Thread(target=ctx.run, args=(_fetch, srv, mine, board, ticket), name="board-first-read", daemon=True).start()
    except BaseException:
        with _LOCK:
            for s in mine:
                if _FETCHING.get(s) is ticket:
                    _FETCHING.pop(s, None)
        return False
    return True


def _covered(srv, sport):
    """A board published after this batch started can already have supplied its first page."""
    if not _on("SCOUT_PREVIEW_RECHECK_0102"):
        return False
    with _LOCK:
        pending, cutting = _PENDING.get(sport), _CUTTING.get(sport)
        if (pending and pending[-1] > time.time()
                or cutting and time.time() < cutting[0] and time.monotonic() < cutting[1]):
            return True
    return get(srv, sport) is not None and not wants(sport)


def _fetch(srv, sports, board, ticket):
    # The old single reader marked an entire batch busy before starting
    # its first network read. Share the remaining queue so either worker
    # can keep it moving. No extra capacity for full reads or CPU builds.
    pending = deque(sports)
    def drain():
        while True:
            try:
                s = pending.popleft()
            except IndexError:
                return
            one(s)

    def more():
        try:
            drain()
        finally:
            _EXTRA_READ.release()

    def one(s):
        with _LOCK:
            if _FETCHING.get(s) is not ticket:
                return
        skipped = False
        try:
            if _covered(srv, s):
                skipped = True
                STATS["rechecks"] = STATS.get("rechecks", 0) + 1
                return
            STATS["fetches"] += 1
            board(srv, s)
        except Exception:                               # noqa: BLE001 - the page's own board read says what is wrong
            STATS["errors"] += 1
        finally:
            with _LOCK:
                if _FETCHING.get(s) is ticket:
                    if not skipped:
                        _FAILED[s] = time.time() + FAIL_S
                    _FETCHING.pop(s, None)

    if len(pending) > 1 and getattr(board, "optional_preview", False) and _on("SCOUT_PREVIEW_PARALLEL_0102"):
        try:
            import membudget
            room = membudget.optional_room()
        except Exception:
            room = False
        if room and _EXTRA_READ.acquire(False):
            try:
                ctx = contextvars.copy_context()
                threading.Thread(target=ctx.run, args=(more,), name="board-first-peer", daemon=True).start()
            except Exception:
                _EXTRA_READ.release()    # primary reader still owns the queue
    drain()


# ---------------------------------------------------------------------------------------------------------------- after a start

BOOT = {"done": [], "left": None, "s": None, "finished": False}
BOOT_WAIT_S, BOOT_POLL_S, BOOT_REST_S = 600, 5, 0.5


def _cs2_feeds_read():
    """The two CS2 feeds are in memory and neither is due: building the board now cannot be what starts their next outside read (their own
    pollers are). True = safe to build."""
    import prizepicks
    import underdog
    now = time.time()
    pp, ud = prizepicks._S, underdog._BOARD
    return bool(ud["at"] and pp["at"] and now - max(ud["at"], ud.get("tried", 0)) < underdog.next_wait(now)
                and now - max(pp["at"], pp["tried"]) < prizepicks.next_wait(now))


def boot_order(srv):
    """New-sport boards first (they are what /me waits for), then CS2, LoL, soccer / tennis; NBA and NFL only when workspace_ready does
    not make them itself after a start. Never Dota: its history reads an outside source, and it is brought when a member opens it.
    Only what every member sees (workspace_api.access): with the sports switches off or on "owner" nothing of sports is read here, and
    LoL only once it is released."""
    import workspace_api as wa
    if (os.environ.get("SPORTS_UI", "").strip().lower() == "owner"
            or os.environ.get("SPORTS_API", "").strip().lower() not in ("1", "true", "yes", "on")):
        return ("cs2",) + (("lol",) if srv.lol_public() else ())
    new = tuple(wa._new_on())
    import workspace_ready
    made = workspace_ready.SPORTS if workspace_ready.warm_on() else ()                 # its own thread makes these, first pages too
    rest = tuple(s for s in wa.read_sports() if s not in new and s != "dota" and s not in made and (s != "lol" or srv.lol_public())
                 and (s not in ("soccer", "tennis") or os.getenv(f"SCOUT_{s.upper()}_ENABLED") == "1"))      # access()'s own switches
    last = ("nba", "nfl")
    return new + tuple(s for s in rest if s not in last) + tuple(s for s in last if s in rest)


def warm_boot(srv, board, sleep=time.sleep, wait_s=BOOT_WAIT_S):
    """One pass after a start (SCOUT_BOARD_WARM_BOOT), one sport at a time: each board as a member's own read would build it, then its pack.
    A sport with no board yet (its feed or the sports service is still starting) is tried again every BOOT_POLL_S, at most wait_s in
    all. Picture addresses come from disk with the pack: no picture list is built and nothing is downloaded. A member
    who opens a board while it is read here shares that one read (srv.shared); the light finishing step runs per caller, as before."""
    t0, left = time.time(), list(boot_order(srv)) if on() and warm_on() else []
    board = discovery(board)
    BOOT.update(done=[], left=list(left), s=None, finished=False)
    while left and time.time() - t0 < wait_s:
        for s in list(left):
            try:
                ok = (s != "cs2" or _cs2_feeds_read()) and bool(board(srv, s))
            except Exception:                           # noqa: BLE001 - tried again below, else left to members
                ok = False
            if ok:
                left.remove(s)
                BOOT["done"].append(s)
                BOOT["left"] = list(left)
            sleep(BOOT_REST_S)
        if left:
            sleep(BOOT_POLL_S)
    BOOT.update(s=round(time.time() - t0, 1), finished=True)
    if BOOT["done"] or left:
        print(f"board-first: made after start in {BOOT['s']}s: {','.join(BOOT['done']) or 'none'}; not there: {','.join(left) or 'none'}", flush=True)
    return BOOT["done"]
