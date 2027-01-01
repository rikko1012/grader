"""SCOUT_MARKET_EDGE (owner site audit 2026-11-06): the board's "Market edge" column and the best line and price per side across
books, for CS2, LoL, NBA and NFL. Display only: no grade, chance, letter, stake, slip rule or calibration reads anything here.

Market edge (NBA / NFL pick'em lines, standard lines only):
  the books' fair chance for a side at the app's exact line - margin removed, the +EV board's own devig and rules
  (workspace_ev._priced -> gradecore.ev_board.price_leg -> gradecore.fair.fair_chance: equal weights, worst-case devig, the
  same freshness limits workspace_ev.price_limits(); owner 2026-11-12: exact line only, books that settle like the app only,
  gradecore.book_rules) with at least MIN_BOOKS fresh independent books (two sites on one feed count once) - minus what one pick needs to break even on that app's 2-pick
  entry (gradecore.payouts on gradecore/pickem_payouts.json: Underdog standard 2-pick 53.5%, PrizePicks Power 2-pick 57.7%;
  an Underdog payout modifier through ev_board.pickem_break_even). In percentage points. It is shown whether or not Grader has
  a side: for the side the books favour (the higher fair chance), and for Grader's side too when Grader's side is the other one.
  Never Grader's grade, never a sort or input of any grade. CS2 / LoL props have no sportsbook price (books there price only
  the match winner), so their rows carry the plain reason instead.

Best line per side (every sport): every book's current line for the same event / player / stat / period - PrizePicks and
Underdog board lines, the sportsbook and exchange rows the NBA / NFL snapshots hold (same freshness limits as above), and the
direct extra books (Sleeper, Dabble) from their shared book-board builds. Best Over = the lowest line, then the payout that
needs the lowest chance to break even; best Under = the highest line, then the same. Goblin / demon / promo lines pay
differently and are left out. `ls` lists each book's standard line so the page can show the discrepancy chip (books differ by
GAP_MIN or more; owner term "discrepancy = books differ", extended from the CS2 chip of ca84528).

For 700 members: one build per sport every TTL s through srv.shared, from the boards and book builds already held in memory;
no member request ever reaches a provider. Price only this board using workspace_ev's ordinary rules.
This module imports no lol or sports package."""
import json
import os
import time

import grade_every
import workspace_books as wb
import book_providers as bp
import workspace_ev as we

FLAG = "SCOUT_MARKET_EDGE"
TTL = 30
STALE_S = 60      # bugfix-1216: past TTL the last copy is served this much longer while one build replaces it (a slow build was a 503)
WAIT = 10       # edge700-1201: a read that finds the build running waits at most this long (the page gives up at 15 s), then 503
MIN_BOOKS = 2
GAP_MIN = 1.0
SPORTS = ("cs2", "lol", "nba", "nfl")
MARKET_SPORTS = we.MARKET_SPORTS
APPS = we.APPS
ENTRY = {"underdog": ("standard", 2, "Underdog standard 2-pick"), "prizepicks": ("power", 2, "PrizePicks Power 2-pick")}
SHORT = {"prizepicks": "PP", "underdog": "UD", "fanduel": "FD", "betrivers": "BR", "kalshi": "Kalshi", "polymarket": "Poly",
         "draftkings": "DK", "betmgm": "MGM", "caesars": "CZR", "pinnacle": "PIN", "fanatics": "FAN", "espnbet": "ESPN",
         "bovada": "BOV", "hardrockbet": "HR", "unibet_au": "UA", "pointsbet_au": "PA", "novig": "NV",
         "bet365": "365", "sleeper": "SL", "dabble": "DB",
         "splash": "SP", "epick": "EP", "hotstreak": "HS"}
ESPORTS_WHY = "Sportsbooks price only the match winner for this game, not player props, so there is no books' chance to compare."
ESPORTS = ("cs2", "lol", "dota", "valorant", "cod")
WHY_SPORT = "Market edge is measured on NBA and NFL lines."
WHY = {
    "type": "No fixed per-pick payout is published for this line type, so there is nothing to measure it against.",
    "one": "One side only: the books' chance needs both sides of the line.",
    "none": "No sportsbook prices this line right now.",
    "app": "Market edge is measured on PrizePicks and Underdog lines.",
    "be": "No published break-even for this pick's payout.",
    "books": f"Fewer than {MIN_BOOKS} independent books have a current price on this exact line.",
    "rules": "The books on this line settle a sit-out differently from the app.",
    "stale": "The books' prices on this line are older than the freshness limit.",
    "one-sided": "The books price only one side of this line.",
    "wide": "The books' margin on this line is too wide to read a fair chance.",
    "spread": "The exchange spread on this line is too wide.",
    "line": "No book prices this exact line.",
    "other": "The books' prices on this line could not be read.",
}


def enabled():
    return os.environ.get(FLAG, "").strip() == "1"


def features():
    """The /me features entry (flag on only)."""
    from gradecore import payouts
    cfg = payouts.pickem_config()
    ent = {}
    for app, (entry, n, label) in ENTRY.items():
        be = payouts.entry_break_even(app, entry, n, cfg)
        if be is not None:
            ent[app] = {"label": label, "be": round(be, 6)}
    return {"market_edge": {"min_books": MIN_BOOKS, "gap_min": GAP_MIN, "entries": ent, "esports_why": ESPORTS_WHY}}


def _params():
    from gradecore import fair
    return ("prizepicks", "power", 2, "equal", "worst", MIN_BOOKS, (), (), 0.0, fair.MAX_WIDTH)


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v


def prop_key(r):
    """web/upgrade-hub.js propKeyOf: event id | player | stat | period. The player is his verified group where the board names one
    (workspace_newsports._same_athlete: two apps' ids of one athlete), else his own key."""
    e, p, m = r.get("event") or {}, r.get("player") or {}, r.get("market") or {}
    return "|".join(str(x) for x in (e.get("id"), p.get("group") or p.get("key"), m.get("stat"), m.get("period")))


def _started(r, now):
    e = r.get("event") or {}
    if e.get("started") or e.get("locked") or e.get("status") not in (None, "scheduled", "upcoming", "pregame"):
        return True
    for raw in (e.get("start_utc"), e.get("lock_utc"), (r.get("offer") or {}).get("expires_at")):
        if raw in (None, ""):
            continue
        try:
            stamp = wb._ts(raw)
            if stamp is None or not now < stamp < 253402300799:
                return True
        except (OSError, OverflowError, ValueError):
            return True
    return False


def _short(book, label=None):
    """QA 2026-12-10 books-11: one short code per book - the board pill's own (book_providers.json "short": BV, UA, HR ...) first,
    so the Compare cell and the pill never name one book two ways ("BOV" / "BV", "Unib" / "UA"); then this module's map."""
    import book_providers as bp
    try:
        p = bp.providers().get(we.base_book(book) if book else book) or {}
    except Exception:                                     # noqa: BLE001 - the config unreadable: the local map
        p = {}
    return p.get("short") or SHORT.get(book) or (label or book or "")[:4]


# ------------------------------------------------------------------------------------------------------------- market edge

def _side_edge(app, side, leg, priced, cfg):
    from gradecore import ev_board
    f, why = priced.get((leg["key"], side), (None, None))
    if f is None:
        return None, "none"
    if f.get("p") is None:
        return None, why or "other"
    entry, n, label = ENTRY[app]
    be = ev_board.pickem_break_even(app, entry, n, leg.get("multiplier"), config=cfg)
    books = sorted({we._label(s["book"]) for s in f.get("sources") or ()})
    out = {"side": side, "p": round(f["p"], 6), "n": len(f.get("books") or ()), "books": books, "entry": label}
    if be is None:
        return dict(out, be=None, edge=None), "be"
    return dict(out, be=round(be, 6), edge=round(f["p"] - be, 6)), None


def _quote_end(r, sides, priced, priced_at, now):
    """First absolute deadline for a displayed price, including one-sided hints.

    An app's listing heartbeat can attest that a line is still present. That
    does not renew the original payout or the book quotes behind the price.
    """
    from gradecore import fair
    end = min(wb._app_deadline(r, now), priced_at + TTL + STALE_S)
    if not 0 < priced_at <= now < end:
        return 0
    for side, leg in sides.items():
        if leg.get("offer_until") is not None:
            end = min(end, wb._ts(leg["offer_until"]) or 0)
        result, _ = priced.get((leg["key"], side), (None, None))
        if not result or result.get("p") is None:
            continue
        for q in result.get("sources") or ():
            age, limit = q.get("age_s"), fair.FRESHNESS_S.get(q.get("kind"))
            if not _num(age) or not limit or not 0 <= age < limit:
                return 0
            end = min(end, priced_at - age + limit)
    return int(end) if end > now else 0


def _comparison_evidence(r, sides, priced, priced_at, now, until):
    """Bind both independent fair prices to the exact displayed offer.

    Cached market-edge documents can outlive the underlying quote during a
    refresh failure. The expiry follows the earliest source in the *original*
    price pass, the document's stale window and the market's lock. A later
    member request cannot reset any of these clocks. No provider calls here.
    """
    ident = we.research_identity(r)
    if not ident or _started(r, now) or not 0 < priced_at <= now:
        return None
    offer = r["offer"]
    if until <= now or (r.get("state") or {}).get("kind") not in ("ok", "fresh", "ready", "live"):
        return None
    # C.serverNow is synchronized to the HTTP Date header (whole seconds).
    # Align both boundaries to that resolution. A fresh response must be
    # usable immediately and fractional seconds must not extend its expiry.
    out = {"id": ident, "at": int(priced_at) * 1000}
    n = None
    for side in ("over", "under"):
        leg = sides.get(side)
        if (not leg or leg.get("_research_id") != ident or (offer.get(side) or {}).get("offered") is not True
                or leg.get("multiplier") != offer[side].get("payout")):
            return None
        f, _ = priced.get((leg["key"], side), (None, None))
        if not f or not _num(f.get("p")) or not 0 < f["p"] < 1:
            return None
        groups = set()
        for q in f["sources"]:
            if q.get("shifted") or q.get("line") != offer["line"] or not q.get("group") or not q.get("weight"):
                return None
            groups.add(q["group"])
        if len(groups) < MIN_BOOKS:
            return None
        n = len(groups) if n is None else min(n, len(groups))
        # Worst-case methods need not be complementary. Preserve each side.
        out[side] = round(f["p"], 6)
    return dict(out, until=int(until) * 1000, n=n)


def edges(srv, sport, recs, now, *, snapshot=None):
    """{platform|offer_id: {"fav": side edge, "scout": side edge (Grader's side when it is not the favoured one)} or {"why"}}."""
    if sport not in MARKET_SPORTS:
        return {}
    from gradecore import payouts
    cfg = payouts.pickem_config()
    if snapshot is None:
        legs, priced, priced_at = we._priced(srv, _params(), now, with_time=True)
    else:
        legs, priced, priced_at = we.prices_for_board(srv, sport, recs, snapshot, _params(), now)
    if now is None:
        now = time.time()
    research = os.environ.get("SCOUT_RESEARCH_1220") != "0"
    by = {}
    for leg in legs:
        if leg["sport"] == sport:
            by.setdefault((leg["app"], leg["offer_id"]), {})[leg["side"]] = leg
    out = {}
    for r in recs:
        o, m, s = r.get("offer") or {}, r.get("market") or {}, r.get("scout") or {}
        app = o.get("platform")
        k = f"{app}|{o.get('offer_id')}"
        if app not in APPS:
            continue                                     # a sportsbook's own row: the books' chance is not measured on itself
        lt = m.get("line_type") or "standard"
        if lt != "standard":
            out[k] = {"why": WHY["one" if lt.endswith(" only") else "type"]}
            continue
        # The board and price memo can refresh at different times.
        # Check both copies before using the standard PrizePicks table.
        if payouts.unpriced_pp(o):
            out[k] = {"why": WHY["be"]}
            continue
        sides = by.get((app, o.get("offer_id")))
        if not sides:
            continue                                     # started / not on the +EV legs: the board hides it anyway
        got, whys = {}, {}
        for side, leg in sides.items():
            if leg.get("unpriced_pp"):
                whys[side] = "be"
                continue
            v, why = _side_edge(app, side, leg, priced, cfg)
            if v is not None:
                got[side] = v
            else:
                whys[side] = why
        if not got:
            w = next(iter(whys.values()), "none")
            out[k] = {"why": WHY.get(w, WHY["other"])}
            continue
        until = _quote_end(r, sides, priced, priced_at, now)
        if until <= now:
            continue
        fav = max(got.values(), key=lambda v: (v["p"], v["side"] == "over"))
        row = {"fav": fav}
        evidence = _comparison_evidence(r, sides, priced, priced_at, now, until) if research and len(got) == 2 else None
        if evidence:
            row["evidence"] = evidence
        else:
            row["until"] = until * 1000
        sd = grade_every.shown_side(sport, app, o.get("offer_id")) or s.get("side")     # ap-1: the side the member's row shows
        if sd in ("over", "under") and sd != fav["side"]:
            if sd in got:
                row["scout"] = got[sd]
            else:
                row["scout_why"] = WHY.get(whys.get(sd), WHY["other"])
        out[k] = row
    return out


# ------------------------------------------------------------------------------------------------------------- best lines

def _app_needs(app, mult, cfg):
    from gradecore import ev_board
    entry, n, _label = ENTRY[app]
    # The verified standard 1.00x modifier is evidence. Missing and adjusted
    # modifiers cannot identify this pick's entry break-even.
    return ev_board.pickem_break_even(app, entry, n, mult, config=cfg)


def _offers_of_record(r, cfg, limits, now):
    """[(side, line, book, label, price text, needs, standard)] of one board record's offered sides."""
    o, m = r.get("offer") or {}, r.get("market") or {}
    book, line = o.get("platform"), o.get("line")
    if not _num(line) or book in we.PREDICTION:
        return []                                        # an exchange's ladder rungs: read from its book row (nearest rung, bid / ask)
    lt = m.get("line_type") or "standard"
    if lt not in ("standard", "over only", "under only"):
        return []                                        # goblin / demon / promo lines pay differently: not compared
    kind = None if book in APPS else "decimal"           # a sportsbook's own board row (FanDuel...) carries decimal prices
    if kind == "decimal":
        t = wb._ts(o.get("seen_at"))
        if t is None or now - t > limits["sportsbook"]:
            return []
    label = o.get("platform_label") or book
    out = []
    for side in ("over", "under"):
        v = o.get(side) or {}
        if not v.get("offered"):
            continue
        if book in APPS:
            mult = v.get("payout")
            # A regular-looking one-direction PrizePicks offer has no verified entry payout.
            one_pp = book == "prizepicks" and (lt != "standard" or not all(
                (o.get(sd) or {}).get("offered") is True for sd in ("over", "under")))
            needs = None if one_pp else _app_needs(book, mult, cfg)
            # the price is the one the card's Books and lines table prints for this side (upgrade.js priceText): the app's own
            # decimal price when it sends one (Underdog's price_higher / price_lower), else the pick's payout when it is not the
            # entry's standard 1.00x (site audit 2026-11-06 N8: Best line read "1.00x" beside Books and lines' 1.90 / 1.90).
            # PrizePicks standard lines pay the entry table, so they carry no per-pick price; `needs` is the entry's either way
            if _num(v.get("price")) and v["price"] > 1:
                px = f"{float(v['price']):.2f}"
            elif _num(mult) and abs(float(mult) - 1.0) > 1e-9:
                px = f"{float(mult):.2f}x"
            else:
                px = None
        elif kind == "decimal" and _num(v.get("price")) and v["price"] > 1:
            needs, px = 1.0 / v["price"], f"{v['price']:.2f}"
        else:
            needs, px = None, None
        out.append((side, float(line), book, label, px, needs, lt == "standard"))
    return out


def _offers_of_bookrow(b, limits, now):
    """A sportsbook / exchange row of an NBA / NFL snapshot (the same rows the +EV board reads), fresh quotes only."""
    plat, line = b.get("platform"), b.get("line")
    if not _num(line) or b.get("kind") in (None, "none"):
        return None, []
    book = we.base_book(plat)
    exch = b.get("kind") == "mid" or book in we.PREDICTION
    t = wb._ts(b.get("seen_at"))
    if t is None or t > now + 60 or now - t > limits["exchange" if exch else "sportsbook"]:
        return book, []
    label = we._label(book)
    out = []
    if exch:
        bid, ask = we._exchange(b.get("over"))
        if _num(ask) and 0 < ask < 1:
            out.append(("over", float(line), book, label, f"{ask:.2f}", ask, False))
        if _num(bid) and 0 < bid < 1:
            out.append(("under", float(line), book, label, f"{1 - bid:.2f}", 1 - bid, False))
        return book, out
    for side in ("over", "under"):
        d = we._num(b.get(side))
        if d is not None:
            out.append((side, float(line), book, label, f"{d:.2f}", 1.0 / d, True))
    return book, out


def _extra_records(srv, sport):
    """The direct extra books' (Sleeper, Dabble) current records on this sport, from their shared book-board builds."""
    import book_providers as bp
    out = []
    for pid in bp.enabled_ids():
        p = bp.providers().get(pid) or {}
        if p.get("source") != "direct" or sport not in (p.get("sports") or ()) or p.get("board_only"):
            continue                                      # dfs-2 boards (Splash, EPICK) stay on their own tab only
        try:
            st, body = wb.board(srv, sport, pid)
            doc = json.loads(body) if st == 200 else {}
        except Exception:                                 # noqa: BLE001 - one book failing never hides the others
            continue
        if (doc.get("feed") or {}).get("state") != "ok":
            continue
        comparable = p.get("price_comparable", True)
        for r in doc.get("records") or ():
            out.append((r, comparable, p.get("kind"), p.get("price_label")))
    return out


def _fact(r):
    """An extra-book record's read as its own tab prints it: {"t" seen, "sd" side, "p" printed side chance, "g" letter, "h" hold
    short}; absent keys = nothing to print. The printed chance follows pb-2 (scout.shown) and is never sent when withheld."""
    s = r.get("scout") or {}
    # A model-only read on a missing side is still saved on the source record.
    # Do not turn that into "Lean Under 66%" on a different book's card.
    o, side, fact = r.get("offer") or {}, s.get("side"), s.get("offer_fact") or {}
    if not s.get("hold") and (fact.get("actionable") is False or
                              (side in ("over", "under") and (o.get(side) or {}).get("offered") is False)):
        why = fact.get("text") if fact.get("actionable") is False else None
        return {"h": why or "Side not offered", **({"t": o["seen_at"]} if o.get("seen_at") else {})}
    shown = s.get("shown") if isinstance(s.get("shown"), dict) else None
    p = (shown or s).get("p_side")
    f = {"t": (r.get("offer") or {}).get("seen_at"), "sd": s.get("side"), "g": s.get("grade"),
         "h": ((s.get("hold") or {}).get("short") or (s.get("hold") or {}).get("label")) if s.get("hold") else None,
         "st": True if s.get("hold") and s.get("std") else None,        # std-1: "h" names the standard line's grade, not a missing one
         # a held or sideless row (cap-3, dfs-1's payout hold, price age, view only) prints no chance on its tab: none is sent
         "p": None if s.get("chance_withheld") or s.get("hold") or not s.get("side") or not _num_any(p) else round(float(p), 4)}
    return {k: v for k, v in f.items() if v is not None}


def _num_any(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _better(a, b, side):
    """True when offer a beats b for this side: the easier line first (Over lower, Under higher), then the lower break-even."""
    if a[1] != b[1]:
        return a[1] < b[1] if side == "over" else a[1] > b[1]
    na, nb = a[5], b[5]
    if na is None or nb is None:
        return na is not None and nb is None
    return na < nb - 1e-12


def _best_quote(x):
    return {"book": x[2], "label": x[3], "short": _short(x[2], x[3]), "line": x[1], "price": x[4],
            "needs": None if x[5] is None else round(x[5], 6)}


def _after_expiry(best, offers, deadlines):
    """Only send a replacement if a winning quote actually expires. Keep the
    server's original order, tie rules, side availability and payout precision."""
    replacements = {}
    for side, winner in best.items():
        while (winner[2], winner[1]) in deadlines:
            until = deadlines[winner[2], winner[1]]
            next_best = None
            for key, candidates in offers.items():
                if deadlines.get(key, float("inf")) <= until:
                    continue
                for candidate in candidates:
                    if candidate[0] == side and (next_best is None or _better(candidate, next_best, side)):
                        next_best = candidate
            if next_best is None:
                break
            replacements.setdefault(side, []).append(_best_quote(next_best))
            winner = next_best
    return replacements


def best_lines(srv, sport, recs, s, now):
    """{prop key: {"over": best, "under": best, "ls": [[label, line, book], ...] standard lines, "n": books,
    "bk": [[label, line, book, Over price, Under price], ...] every book and line counted in n (site audit N8: the card listed
    two of "4 books"; Sleeper and Dabble lines live in their own book-board builds, so the card lists them from here)}}."""
    from gradecore import payouts
    cfg = payouts.pickem_config()
    limits = we.price_limits()
    feeds = (s or {}).get("feeds") or {}
    per, facts = {}, {}

    def add(pk, offers):
        d = per.setdefault(pk, {})
        for x in offers:
            d.setdefault((x[2], x[1]), []).append(x)
    rows_of = {}
    for r in recs:
        if _started(r, now) or (r.get("state") or {}).get("kind") not in (None, "ok", "fresh", "ready", "live"):
            continue
        o = r.get("offer") or {}
        if (feeds.get(o.get("platform")) or {}).get("state", "ok") != "ok":
            continue                                     # the board hides a feed that is not current; so does this
        pk = prop_key(r)
        # Even if the app price expired, the exact player's independent
        # book quotes can still be current. Evaluate those on their own.
        rows_of.setdefault(pk, []).append(r)
        if sport in MARKET_SPORTS and o.get("platform") in APPS:
            end = wb._app_deadline(r, now)
            if end <= now:
                continue
            # Omit unnecessary metadata on a full board: the whole document
            # expires after 90s. Compact exceptions drive the next best line.
            if end <= now + TTL + STALE_S and _num(o.get("line")):
                key = pk, o["platform"], float(o["line"])
                old = facts.get(key)
                if not old or end < wb._ts(old["expires_at"]):
                    facts[key] = {"expires_at": wb._iso(end)}
        add(pk, _offers_of_record(r, cfg, limits, now))
    if sport in MARKET_SPORTS:
        index = (s or {}).get("index") or {}
        for pk, rs in rows_of.items():
            seen = {}
            for r in rs:
                o = r.get("offer") or {}
                x = index.get((o.get("platform"), o.get("offer_id"))) or {}
                same, other = x.get("books") or ([], [])
                for b in list(same) + list(other):
                    key = (we.base_book(b.get("platform")), b.get("line"))
                    t = wb._ts(b.get("seen_at")) or 0.0
                    if key not in seen or t > seen[key][0]:
                        seen[key] = (t, b)
            for _t, b in seen.values():
                book, offers = _offers_of_bookrow(b, limits, now)
                if (book, float(b["line"]) if _num(b.get("line")) else None) in per.get(pk, {}):
                    continue                             # the same book and line as a board row (a FanDuel row): counted once
                add(pk, offers)
    extra = _extra_records(srv, sport)
    import grade_every                                       # std-1: no letter on a side line, a lower one where the side pays less
    # Only supplementary rows need a display fact here. Keep the full
    # identity/price join when they exist, but release base display copies
    # before ranking the lines, and skip all sizing for a base-only slate.
    shown = []
    if extra:
        combined = [r for rs in rows_of.values() for r in rs]
        combined.extend(x[0] for x in extra)
        shown = grade_every.for_slips(sport, combined, comparison_tail=len(extra))
        del combined
    del rows_of
    for r, (_raw, comparable, kind, price_label) in zip(shown, extra):
        if _started(r, now):
            continue
        o = r.get("offer") or {}
        line = o.get("line")
        if not _num(line):
            continue
        # QA 2026-12-10 books-4: the card's Books and lines row for a Sleeper / Dabble line printed Grader "—" and Seen "—" although
        # that book's own tab grades the line; its read (as that tab prints it) and seen time ride along as the row's 6th element
        fact = _fact(r)
        if o.get("platform") == "dabble":
            if (wb._ts(o.get("expires_at")) or 0) <= now:
                continue
            fact["expires_at"] = o["expires_at"]
        facts[(prop_key(r), o.get("platform"), float(line))] = fact
        offers = []
        for side in ("over", "under"):
            v = o.get(side) or {}
            if not v.get("offered"):
                continue
            price = v.get("price") if _num(v.get("price")) else v.get("payout")
            if comparable and kind == "sportsbook" and _num(price) and price > 1:
                px, needs = f"{price:.2f}", 1.0 / price
            elif comparable and _num(v.get("payout")) and abs(float(v["payout"]) - 1.0) > 1e-9:
                px, needs = f"{float(v['payout']):.2f}x", None
            elif not comparable and _num(v.get("price")):
                # Dabble: its own per-side number, never odds - named as the card's Books and lines names it (book_providers
                # price_label), never a break-even
                px, needs = f"{price_label or 'App price'} {float(v['price']):.2f}", None
            else:
                px, needs = None, None
            offers.append((side, float(line), o.get("platform"), o.get("platform_label") or o.get("platform"), px, needs, True))
        add(prop_key(r), offers)
    # Ranking needs only the compact facts above, never the source documents.
    del extra, shown
    out = {}
    for pk, d in per.items():
        best = {}
        std = {}
        for (_book, _line), offers in d.items():
            for x in offers:
                cur = best.get(x[0])
                if cur is None or _better(x, cur, x[0]):
                    best[x[0]] = x
                if x[6] and x[2] not in we.PREDICTION:
                    std[(x[2], x[1])] = x[3]
        if not best:
            continue
        ent = {side: _best_quote(x) for side, x in best.items()}
        ent["ls"] = sorted(([lab, ln, bk] for (bk, ln), lab in std.items()), key=lambda v: (v[1], v[0]))
        ent["n"] = len({bk for bk, _ln in d})
        rows = {}
        for (bk, ln), offers in d.items():
            for x in offers:
                row = rows.setdefault((bk, ln), [x[3], ln, bk, None, None])
                row[3 if x[0] == "over" else 4] = x[4] or row[3 if x[0] == "over" else 4] or ""
        deadlines = {}
        for (bk, ln), row in rows.items():
            f = facts.get((pk, bk, ln))
            if f:
                row.append(f)
                if f.get("expires_at"):
                    deadlines[bk, ln] = wb._ts(f["expires_at"])
        if deadlines:
            ent["expires_at"] = facts[(pk, *min(deadlines, key=deadlines.get))]["expires_at"]
            changes = _after_expiry(best, d, deadlines)
            if changes:
                ent["after_expiry"] = changes
        ent["bk"] = sorted(rows.values(), key=lambda v: (v[1], v[0]))
        out[pk] = ent
    return out


# ------------------------------------------------------------------------------------------------------------- build

def build(srv, sport, now=None):
    price_clock = now
    recs, s = wb.records(srv, sport)
    now = time.time() if now is None else now
    if recs is None:
        return 503, {"error": "board_unavailable"}
    props = best_lines(srv, sport, recs, s, now)
    import card_books                                     # bl-1222: the board's count and best line are the card's own
    if card_books.on():
        props = card_books.on_board(srv, sport, props, now)
    doc = {"sport": sport, "as_of": wb._iso(now), "min_books": MIN_BOOKS, "gap_min": GAP_MIN,
           "why": None if sport in MARKET_SPORTS else ESPORTS_WHY if sport in ESPORTS else WHY_SPORT,
           "rows": edges(srv, sport, recs, price_clock, snapshot=s), "props": props}
    return 200, doc


def _shared_key(sport):
    key = ("ws_market_edge", sport)
    if wb.withdrawn("epick") and sport in (bp.providers().get("epick") or {}).get("sports", ()):
        return key + ("epick-withdrawn",)
    return key


def _edge_row_end(row):
    """When this favoured side stops (its own price end), or None = it has none (only a reason why there is no number)."""
    until = row.get("until") or (row.get("evidence") or {}).get("until")
    return None if until is None else until / 1000.0


def _edge_trim(body, now):
    """g10-0101: (the last good answer without the lines and edges past their own end, when the next one ends), or None."""
    doc = json.loads(body)
    ends = [float("inf")]

    def alive(items, end_of):
        out = {}
        for k, v in items.items():
            end = end_of(v)
            if end is None or end > now:
                out[k] = v
                ends.append(end or float("inf"))
        return out

    def prop_end(ent):
        exp = ent.get("expires_at")
        return None if exp is None else wb._ts(exp) or 0.0          # an end nobody can read has passed
    props, rows = doc["props"], doc.get("rows") or {}
    doc["props"], doc["rows"] = alive(props, prop_end), alive(rows, _edge_row_end)
    if (props or rows) and not (doc["props"] or doc["rows"]):
        return None
    return json.dumps(doc, default=str, separators=(",", ":")).encode(), min(ends)


def _edge_hard_until(sport):
    def calc(body, now):
        try:
            doc = json.loads(body)
            props = doc.get("props") if isinstance(doc, dict) else None
        except Exception:
            return None
        if not isinstance(props, dict):
            return None
        end = first = now + 240.0
        for ent in props.values():
            if not isinstance(ent, dict):
                continue
            exp = ent.get("expires_at")
            if exp is not None:
                ts = wb._ts(exp)
                if ts is None:
                    return None
                first = min(first, ts)
        import tab_trim
        trim = tab_trim.on()
        if trim:
            for row in (doc.get("rows") or {}).values():
                first = min(first, _edge_row_end(row) or first)
        else:
            end = first
        deadlines = (bp.state("dabble").get("deadlines") or {}).get(sport) or ()
        for t in deadlines:
            if t > now:
                end = min(end, t)
                break
        if end <= now:
            return None
        expected_key = _shared_key(sport)
        valid = (lambda _now: _shared_key(sport) == expected_key)
        return (end, valid, _edge_trim, first) if trim else (end, valid)
    return calc


def shared(srv, sport):
    """(status, body bytes): one build per sport every TTL s for every member."""
    def compute():
        st, doc = build(srv, sport)
        return st, json.dumps(doc, default=str, separators=(",", ":")).encode()
    key = _shared_key(sport)
    kw = {"hard_until": _edge_hard_until(sport)} if getattr(srv, "tab_last_good_on", lambda: False)() else {}
    hit = bp.shared_with_dabble(srv, key, compute, (sport,), ttl=TTL, wait=WAIT, stale=STALE_S, **kw)
    current = _shared_key(sport)
    if current != key:
        return bp.shared_with_dabble(srv, current, compute, (sport,), ttl=TTL, wait=WAIT, stale=STALE_S, **kw)
    return hit


def peek(srv, sport):
    """(body bytes, until when it may be shown) of the answer shared() would send without a build, or None. Never builds, waits or reads a
    source (board-instant 1222: the small first page carries its own rows of it)."""
    if not enabled():
        return None
    last, stamp, now = bp._DABBLE_LAST.get(_shared_key(sport)), bp._dabble_key((sport,)), time.time()
    if last is None or last[1] != 200 or bp._dabble_hard(last[0]) != bp._dabble_hard(stamp):
        return None
    ends = [last[3] + TTL + STALE_S]
    if stamp:
        ends += [t for t in (bp.state("dabble").get("deadlines") or {}).get(sport, ()) if t > now][:1]      # sorted: the next one
    return (last[2], min(ends)) if now < min(ends) else None
