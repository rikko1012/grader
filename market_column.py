"""mcol-1 (A3 coverage 2026-12-20, owner PDF): two board columns as one payload, read from the board snapshot already built (no
request to any book here). Tag "mcol-1", not "mc-1": mc-1 is the sports service's consensus model (sports/model/market.py).

  (b) Prediction Markets column - "convert contract price to implied %, grade it against the model the same way": for a board line
      whose EXACT line (same player, stat, period, line) is quoted by Kalshi or Polymarket in the sports snapshot, the contract's
      own implied chance per side (the snapshot's per-book reading: the YES bid / ask midpoint), Grader's chance of its side
      beside it, the edge (Grader - market, pts) and cap-3 exactly as every price-following row (sports/board_view.price_cap):
      the market's chance of Grader's side above 65% = held (no edge shown as a lean). A rung is read only with both a bid and an
      ask and a spread of at most 5 pts. A raw midpoint is not an executable price. A different sit-out rule or a
      quote outside the frozen eligibility filter permits no model gap. Each price has its own expiry.
  (d) Sharp fair % - "show 'sharp fair %' next to Grader chance and flag when they disagree by 5+ pts": Pinnacle is NOT read
      (public API closed 2025-07-23; coverage_sources.md), so no number here is called Pinnacle or "sharp". The fair % is computed
      HERE from the books at this EXACT line only (never the board's market_chance, which shifts other lines to this one): each
      eligible book's own no-vig chance (in_consensus, P(Over | no push)), one reading per book family (owner rule Nov 12: the
      same feed counts once; Kambi books BetRivers / Unibet AU are one family; each exchange its own), mean log-odds across
      families, shown ONLY with >= 2 families. `books` names exactly the books that built it. Chances exclude pushes, and the
      Grader chance it is compared with is put on the same basis (p_side / (p_over + p_under)). disagree = gap >= 5.0 pts.

NBA / NFL only (the boards whose snapshot carries every book's reading per line). Every other sport answers with a note.
CS2 / LoL: Kalshi and Polymarket list series / map winners only (kalshi.py KXCS2GAME, polymarket.py) - no player market maps
exactly, so these sports answer with the reason, never a number. Display only: nothing here changes a side, chance, letter or stake.
For 700 members: one build per sport per TTL through srv.shared (single flight); members never trigger a book request.
Flag SCOUT_MARKET_COLUMN (on unless "0"; "0" = the route answers 404 like an unknown route)."""
import gzip
import hashlib
import json
import math
import os
import time
from datetime import datetime
from functools import lru_cache

import payout_modifiers

VERSION = "mcol-1"
PAGE_VERSION = "mcol-p1"
PAGE_LIMIT = 95_000  # leave headroom below the 96 kB compressed budget
PAGE_RAW_LIMIT = 768_000
PAGE_COUNT_LIMIT = 16
TTL = 30
EXCHANGES = ("kalshi", "polymarket")
FAMILY = {"betrivers": "kambi", "unibet_au": "kambi"}
CAP_MAX_SIDE_MARKET = 0.65                          # = sports/board_view.MAX_SIDE_MARKET (cap-3)
DISAGREE_PTS = 0.05
MIN_FAMILIES = 2
FRESH_S = 900                                       # = sports/board_view.FRESH_S
READINGS = ("devig", "mid")                         # a book's own two-sided reading (sports/market_view.reading)
NO_PLAYER_MARKETS = {"cs2": "Kalshi and Polymarket list CS2 series and map winners only - no player market maps to a prop line",
                     "lol": "Polymarket lists LoL series winners only - no player market maps to a prop line"}


def enabled():
    return os.environ.get("SCOUT_MARKET_COLUMN", "1").strip().lower() not in ("0", "false", "off", "no")


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def family(platform):
    p = str(platform or "")
    if p.startswith("oddsapi:"):
        p = p.split(":", 1)[1]
    return FAMILY.get(p, p)


def _side_p(rec):
    """(Grader side, its chance excluding pushes) - the basis every book / exchange reading here is on - or (None, None)."""
    p = payout_modifiers.released_chance(rec)
    return (rec["scout"]["side"], p) if p is not None else (None, None)


def _logit(p):
    return math.log(p / (1.0 - p))


@lru_cache(maxsize=4096)
def _stamp_text(s):
    try:
        t = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return t.timestamp() if t.tzinfo is not None else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _stamp(seen_at):
    if type(seen_at) is str and len(seen_at) <= 48:
        return _stamp_text(seen_at)
    try:
        t = datetime.fromisoformat(str(seen_at).replace("Z", "+00:00"))
        return t.timestamp() if t.tzinfo is not None else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


EXCHANGE_MAX_SPREAD = 0.05                          # = sports/board_view.EXCHANGE_MAX_SPREAD


def _bid_ask(v):
    """workspace_sports._price shows an exchange side as "bid / ask" (or a [bid, ask] pair): -> (bid, ask) or None."""
    if isinstance(v, (list, tuple)) and len(v) == 2:
        a, b = v
    elif isinstance(v, str) and "/" in v:
        try:
            a, b = (float(t) for t in v.split("/", 1))
        except ValueError:
            return None
    else:
        return None
    return (float(a), float(b)) if _num(a) and _num(b) else None


def prediction_markets(rec, same_rows, now=None):
    """[(platform, implied over / under, grader side edge, held)] for the exchange quotes at this exact line."""
    now = time.time() if now is None else now
    side, p = _side_p(rec)
    line = (rec.get("offer") or {}).get("line")
    out = []
    for b in same_rows or ():
        plat = str(b.get("platform") or "")
        if plat not in EXCHANGES or not _num(b.get("chance")) or not 0.0 < b["chance"] < 1.0:
            continue
        if not _num(line) or b.get("line") != line or b.get("kind") != "mid":
            continue
        ba = _bid_ask(b.get("over"))
        if (ba is None or not 0 < ba[0] <= ba[1] < 1 or ba[1] - ba[0] > EXCHANGE_MAX_SPREAD + 1e-9
                or abs((ba[0] + ba[1]) / 2 - b["chance"]) > .000051):
            continue                                 # no bid / ask pair, or an empty ladder rung (wide spread): not a price (cap-3 rule 1)
        stamp = _stamp(b.get("seen_at"))
        if stamp is None or not 0 <= now - stamp < FRESH_S:
            continue
        po = (ba[0] + ba[1]) / 2
        row = {"platform": plat, "label": b.get("platform_label") or plat.title(), "line": b.get("line"),
               "implied_over": round(po, 4), "implied_under": round(1.0 - po, 4), "seen_at": b.get("seen_at")}
        if "_until" in b:
            row["until"] = b["_until"]
        if b.get("_contract_only"):
            row.update(held=True, reason="Contract midpoint only. The settlement or eligibility rules differ.")
        elif side:
            m = po if side == "over" else 1.0 - po
            if m > CAP_MAX_SIDE_MARKET + 1e-12:
                row.update(held=True, reason="Grader grades lines priced near even.")
            else:
                row["edge"] = round(p - m, 4)
        out.append(row)
    return out


def fair(rec, same_rows):
    """The no-vig fair chance at this exact line from >= MIN_FAMILIES independent book families, else (None, why)."""
    line = (rec.get("offer") or {}).get("line")
    fam, deadlines = {}, []
    for b in same_rows or ():
        c = b.get("chance")
        if not (b.get("in_consensus") and b.get("platform") and _num(c) and 0.0 < c < 1.0):
            continue
        if b.get("kind") is not None and b.get("kind") not in READINGS:
            continue
        if not _num(line) or b.get("line") != line or b.get("_contract_only"):
            continue
        fam.setdefault(family(b["platform"]), []).append((b["platform"], float(c)))
        if "_until" in b:
            deadlines.append(b["_until"])
    if not fam:
        return None, "no book prices this exact line"
    if len(fam) < MIN_FAMILIES:
        return None, "fewer than two independent books price this line"
    per_family = [sum(_logit(c) for _, c in v) / len(v) for v in fam.values()]       # one reading per family
    po = 1.0 / (1.0 + math.exp(-sum(per_family) / len(per_family)))
    out = {"p_over": round(po, 4), "p_under": round(1.0 - po, 4), "books": sorted(p for v in fam.values() for p, _ in v),
           "families": len(fam), "sharp_book": False, "excl_push": True,
           "basis": "mean log-odds of the listed books' own no-vig chances at this exact line, one reading per book family; "
                    "pushes excluded (Pinnacle is not read)"}
    if deadlines:
        out["until"] = min(deadlines)
    side, p = _side_p(rec)
    if side:
        f = po if side == "over" else 1.0 - po
        out["gap"] = round(p - f, 4)
        out["disagree"] = abs(p - f) >= DISAGREE_PTS - 1e-12
    return out, None


SNAPSHOT_SPORTS = ("nba", "nfl")                    # workspace_sports boards: index {(platform, rid): x} with x["books"]


def _identity(rec, x, sport, plat, rid, now):
    """Prove the embedded record is the exact target of x.books, including raw player ID.

    The public row key alone identifies neither app nor offer version.
    """
    import workspace_sports as ws
    o, e, p, m, sc = (rec.get(k) or {} for k in ("offer", "event", "player", "market", "scout"))
    if not all(isinstance(d, dict) for d in (o, e, p, m, sc, rec.get("state"))):
        return None
    if not all(isinstance(d, dict) for d in (o.get("over"), o.get("under"), sc.get("offer_fact") or {}, sc.get("shown") or {})):
        return None
    ident = (rec.get("sport"), o.get("platform"), o.get("offer_id"), o.get("revision"), e.get("id"), p.get("id"),
             p.get("key"), m.get("stat"), m.get("period"), m.get("line_type"), sc.get("read_rev"), o.get("seen_at"),
             e.get("start_utc"))
    if (any(type(k) not in (str, int) or not str(k).strip() for k in ident) or ident[:3] != (sport, plat, rid)
            or not _num(o.get("line")) or not isinstance(rec.get("key"), str) or not rec["key"]
            or ident[1:11] != tuple(x.get(k) for k in ("p", "rid", "rev", "e", "pid", "pkey", "st", "scope",
                                                       "line_type", "read_rev"))
            or not _num(x.get("l")) or x["l"] != o["line"] or x.get("start") != e.get("start_utc")
            or x.get("o") not in ([1, 1], (1, 1)) or x.get("lean") != sc.get("side")
            or any(x.get(k) != sc.get(v) for k, v in (("po", "p_over"), ("pu", "p_under"), ("pp", "p_push")))
            or m.get("period") != "full_game" or m.get("line_type") != "standard"
            or e.get("status") != "scheduled" or x.get("started") or x.get("wh") or x.get("av")
            or rec.get("inventory_only") or (rec.get("state") or {}).get("kind") != "ok"
            or sc.get("chance_withheld") or sc.get("letter_held") or sc.get("hold") or sc.get("uncalibrated")
            or (sc.get("offer_fact") or {}).get("actionable") is False
            or any((o.get(side) or {}).get("offered") is not True for side in ("over", "under"))):
        return None
    seen, start = _stamp(o["seen_at"]), _stamp(e["start_utc"])
    lock = _stamp(e.get("lock_utc", e["start_utc"]))
    if seen is None or seen > now or not start or not lock or min(seen + ws.STALE_S, start, lock) <= now:
        return None
    return (*ident, o["line"])


def _handoff(groups):
    """Index published reads for invalidation only. Never price a new or changed handoff."""
    import workspace_live_prices as live
    result = {}
    for k, (at, rows) in groups.items():
        quotes = {}
        for raw in rows:
            parsed = live._revision(raw)
            if parsed is None:
                quotes.clear()
                break
            market, value = parsed
            quotes[market] = value if quotes.get(market, value) == value else None
        result[k] = at, quotes
    return result


def _scope(x):
    return x.get("e"), x.get("pid"), x.get("st"), x.get("scope"), x.get("l")


def _same_price(a, b):
    return bool(a and b) and all(a.get(k) == b.get(k) for k in
                                ("kind", "over", "under", "variant", "in_consensus", "chance", "seen_at"))


def _current(index):
    """The newest observation per book across duplicate attachments to this exact market.

    A new incomplete observation supersedes the previous complete one too.
    Never restore an older observation by filtering out the newer one first.
    """
    import workspace_books as wb
    from gradecore import book_rules
    markets = {}
    for x in index.values():
        if not isinstance(x, dict) or x.get("p") not in wb.PICKEM:
            continue
        key, rows = _scope(x), x.get("books")
        if (not _num(key[-1]) or not all(type(v) in (str, int) for v in key[:-1])
                or not isinstance(rows, (tuple, list)) or not rows or not isinstance(rows[0], (tuple, list))):
            continue
        latest = markets.setdefault(key, {})
        for b in rows[0]:
            if not isinstance(b, dict) or not _num(b.get("line")) or b["line"] != x["l"]:
                continue
            name = b.get("platform")
            if (not isinstance(name, str) or name.count(":") > 1 or
                    ":" in name and name.split(":", 1)[0] not in book_rules.RELAYS):
                continue
            book = book_rules.base_book(name)
            if not book or book_rules.family_of(book) == book_rules.UNLISTED:
                continue
            at = _stamp(b.get("seen_at"))
            if at is None:
                latest[book] = (math.inf, None)
                continue
            prev = latest.get(book)
            if not prev or at > prev[0]:
                latest[book] = (at, b)
            elif at == prev[0] and not _same_price(b, prev[1]):
                latest[book] = (at, None)
    return markets


def _verified(x, same, sport, now, handoff, latest):
    """Require the surviving price to be present on this offer, not just a sibling."""
    from gradecore import book_rules, fair as prices
    rows = []
    for book, (at, b) in latest.items():
        exchange = book in EXCHANGES
        limit = min(FRESH_S, prices.FRESHNESS_S["exchange" if exchange else "sportsbook"])
        if (not b or not 0 <= now - at < limit
                or b.get("variant") not in (None, "main", "alternate", "ladder_rung", "standard", "balanced")
                or b.get("kind") != ("mid" if exchange else "devig")):
            continue
        if not any(source is b or (isinstance(source, dict) and source.get("line") == x["l"] and
                   book_rules.base_book(source.get("platform")) == book and _same_price(source, b)) for source in same):
            continue
        moved = handoff.get((book, x["e"]))
        if moved and moved[0] >= at:
            val = moved[1].get((x["pid"], x["st"], x["scope"], x["l"]))
            if not val or val != (b.get("over"), b.get("under"), b.get("variant")):
                continue
        allowed, share, _ = book_rules.for_pickem(book, sport)
        # A contract resolving No on a sit-out may display its implied chance
        # only. Do not feed that raw midpoint into an active-player comparison.
        contract_only = not allowed or bool(share) or b.get("in_consensus") is not True
        if exchange:
            ba = _bid_ask(b.get("over"))
            if (not ba or not 0 < ba[0] <= ba[1] < 1 or ba[1] - ba[0] > EXCHANGE_MAX_SPREAD + 1e-9
                    or float(x["l"]).is_integer()):
                continue
            chance = (ba[0] + ba[1]) / 2
        else:
            over, under = b.get("over"), b.get("under")
            if (contract_only or not all(_num(v) and 1 < v < 1e6 for v in (over, under))
                    or float(x["l"]).is_integer() and book_rules.rule(book, sport).get("push") != "refund"):
                continue
            chance = under / (over + under)
        # A complete pair tagged devig can omit the redundant rounded chance.
        # Use its own decimal prices only, exactly as sports.market_view.reading.
        # A contradictory reading always disqualifies the pair.
        stored = b.get("chance")
        if stored is None and exchange:
            continue
        if stored is not None and (not _num(stored) or not 0 < stored < 1 or abs(chance - stored) > .0001):
            continue
        rows.append(dict(b, platform=book, chance=chance, _contract_only=contract_only,
                         _until=int(at + limit) * 1000))
    return rows


def build(srv, sport, *, snapshot=None, groups=None):
    """-> (status, doc). doc.rows: {record key: {"pm": [...], "fair": {...}}} for rows with anything to show + counts."""
    if sport not in SNAPSHOT_SPORTS:
        note = NO_PLAYER_MARKETS.get(sport) or "no exchange or multi-book player prices are read for this sport's board"
        return 200, {"version": VERSION, "sport": sport, "rows": {}, "note": note, "counts": {"records": None}}
    import workspace_books as wb
    s = wb.snap(srv, sport) if snapshot is None else snapshot
    if not s or s.get("body") is None:
        return 503, {"error": "board_unavailable"}
    import workspace_sports as ws
    now = time.time()
    board_at = s.get("as_of") or s.get("board_at") or s.get("built_at")
    latest = _stamp(s.get("built_at") or board_at)
    at = int(now) * 1000
    until = min(int(latest + ws.STALE_S) * 1000, at + 2 * TTL * 1000) if latest and latest <= now else 0
    handoff = _handoff(groups or {})
    index = s.get("index") or {}
    markets = _current(index)
    rows, cnt = {}, {"records": 0, "with_prediction_market": 0, "prediction_market_held": 0, "with_fair": 0, "disagree_5pts": 0,
                     "fair_missing": {}}
    for key, x in index.items():
        if not isinstance(key, tuple) or len(key) != 2 or not isinstance(x, dict):
            continue
        plat, _rid = key
        if plat not in wb.PICKEM or not x.get("rec"):
            continue
        try:
            rec = json.loads(x["rec"])
        except (TypeError, ValueError):
            continue
        if not isinstance(rec, dict):
            continue
        cnt["records"] += 1
        books = x.get("books")
        if not isinstance(books, (list, tuple)) or not books or not isinstance(books[0], (tuple, list)):
            continue
        same = books[0]
        ident = None
        # Older minimal, unversioned local readers can still call build for
        # aggregate diagnostics. The delivered endpoint always needs proof.
        if snapshot is not None or rec.get("sport") or x.get("rid"):
            if (until <= at or ((s.get("feeds") or {}).get(plat) or {}).get("state") != "ok"):
                continue
            ident = _identity(rec, x, sport, plat, _rid, now)
            if not ident:
                continue
            same = _verified(x, same, sport, now, handoff, markets.get(_scope(x), {}))
        pm = prediction_markets(rec, same, now)
        fr, why = fair(rec, same)
        if why:
            cnt["fair_missing"][why] = cnt["fair_missing"].get(why, 0) + 1
        if not pm and not fr:
            continue
        out = {"id": ident, "side": (rec.get("scout") or {}).get("side")} if ident else {}
        if pm:
            out["pm"] = pm
            cnt["with_prediction_market"] += 1
            cnt["prediction_market_held"] += sum(1 for r in pm if r.get("held"))
        if fr:
            out["fair"] = fr
            cnt["with_fair"] += 1
            cnt["disagree_5pts"] += bool(fr.get("disagree"))
        key = rec.get("key") or f"{plat}:{_rid}"
        if key in rows:
            rows[key].setdefault("also", []).append(out)
        else:
            rows[key] = out
    return 200, {"version": VERSION, "sport": sport, "board_at": board_at, "rows": rows, "counts": cnt,
                 "at": at, "until": until}


def _packed_rows(doc):
    """Omit repeated presentation copy. Preserve the complete identity and both rounded sides."""
    for key, first in doc["rows"].items():
        for row in (first, *first.get("also", ())):
            f = row.get("fair")
            prices = None
            if f and f.get("sharp_book") is False and f.get("excl_push") is True:
                prices = [f["p_over"], f["p_under"], f["books"], f["families"], f["until"],
                          f.get("gap"), f.get("disagree") is True]
            contracts = [[p["platform"], p["line"], p["implied_over"], p["implied_under"],
                          p["seen_at"], p["until"], bool(p.get("held")), p.get("edge")]
                         for p in row.get("pm", ())]
            if prices or contracts:
                yield (key, *row["id"]), (row["side"], prices, contracts)


def _encode(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode()


def _page_bytes(meta, batch):
    # Keep each identity field in its own column so IDs, timestamps and labels
    # can compress together. A constant column still has one explicit value.
    columns = [col if len(set(col)) > 1 else col[:1] for col in zip(*(row[0] for row in batch))]
    return _encode(dict(meta, columns=columns, rows=[row[1] for row in batch]))


def _pages(doc):
    """One immutable, complete edition per shared build. Never serve a prefix as a whole slate.

    Measure the actual gzip level used in server.encoded. Dense boards can
    fit extra rows on a page. High-entropy IDs cause smaller pages instead.
    """
    items = list(_packed_rows(doc))
    meta = {"version": PAGE_VERSION, "sport": doc["sport"], "at": doc["at"], "until": doc["until"],
            "board_at": doc["board_at"], "count": len(items)}
    stamp = hashlib.blake2b(digest_size=16)
    stamp.update(_encode(meta))
    for start in range(0, len(items), 256):
        stamp.update(_encode(items[start:start + 256]))
    meta["rev"] = stamp.hexdigest()
    pages, i = [], 0
    while not pages or i < len(items):
        if len(pages) >= PAGE_COUNT_LIMIT:
            return 503, {"error": "market_board_too_large"}
        meta["part"] = len(pages)
        remaining = len(items) - i
        count = min(1450, remaining)
        while True:
            body = _page_bytes(meta, items[i:i + count])
            room = min(PAGE_RAW_LIMIT / len(body), PAGE_LIMIT / len(gzip.compress(body, 6, mtime=0)))
            if room >= 1:
                break
            if count <= 1:
                return 503, {"error": "market_row_too_large"}
            count = max(1, int(count * room * .96))
        more = min(remaining, 4096, int(count * room * .96))
        if more > count:
            larger = _page_bytes(meta, items[i:i + more])
            if len(larger) <= PAGE_RAW_LIMIT and len(gzip.compress(larger, 6, mtime=0)) <= PAGE_LIMIT:
                body, count = larger, more
        pages.append(body)
        i += count
    return 200, tuple(pages)


def send_page(h, srv, sport, q):
    """Only called after the existing sport and member gate. A cursor cannot create a new build key."""
    part = q.get("part", "0")
    if sport not in SNAPSHOT_SPORTS or not isinstance(part, str) or part not in {str(i) for i in range(PAGE_COUNT_LIMIT)}:
        return h.send(400, {"error": "invalid_market_page"})
    n = int(part)
    status, pages = board(srv, sport, paged=True)
    if status != 200:
        return h.send(status, pages)
    if n >= len(pages):
        return h.send(409, {"error": "market_board_changed"})
    return h.send_shared(("ws_market_column", sport, PAGE_VERSION, n), 200, pages[n], keep=60)


def board(srv, sport, *, paged=False):
    """Pin already published data before taking the shared result lock. No remote read."""
    snapshot, groups = {}, {}
    if sport in SNAPSHOT_SPORTS:
        import workspace_sports as ws
        import workspace_live_prices as live
        snapshot = ws._SNAP.get(sport) or {}
        groups = live.cached(srv, sport, time.time())
    token = (snapshot.get("gen"), snapshot.get("as_of"), id(snapshot.get("body")),
             live.revision(groups) if groups else ())

    def compute():
        st, doc = build(srv, sport, snapshot=snapshot, groups=groups)
        if paged:
            return _pages(doc) if st == 200 else (st, doc)
        return st, json.dumps(doc, default=str, separators=(",", ":")).encode()
    return srv.shared(("ws_market_column", sport, PAGE_VERSION if paged else VERSION, token), compute, ttl=TTL)
