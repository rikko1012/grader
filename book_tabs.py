"""all-props-1222: a sportsbook's own tab for the leagues beside NBA / NFL (owner 2026-12-22: "sportsbooks count as dfs books").

The rows are the ones supplemental_quotes already matched to this sport's board (every row of the last attach, also those the board
body leaves out): no request, no second match. A line on a prop an app lists goes through workspace_books.derive like every other extra
book: the same number as a PrizePicks / Underdog row carries that row's saved read, any other number shows the line, the price and the
player's past games at that number. A stat no app lists shows the same without any projection, chance, side or letter - none is made up.

These tabs are for reading: no slip, no stake, no price tool (book_rules has no settlement rule for these leagues).
Off: SCOUT_ALL_PROPS=0, or the book's own SCOUT_BOOK_<BOOK>=0."""
import hashlib
import json
import math
import os
import threading

import prop_lines_all
from scout_flags import all_props

LEAGUES = ("nhl", "soccer", "cfb", "cbb", "wnba", "mlb")
# Bovada answers 404 for one soccer or college basketball match (read 2026-12-22), so it has no player lines there.
BOOKS = {"fanduel": LEAGUES, "betrivers": LEAGUES, "unibet_au": LEAGUES, "bovada": ("nhl", "cfb", "wnba", "mlb")}
NO_BOARD_LINE = {"kind": "research", "label": "Line only", "detail": "No app on this board lists this stat, so there is no projection for it."}
_TAIL = {}                                       # sport -> (tail bytes, {book: rows}): one parse for the four books' tabs, and when it was last current
_READERS = {sport: threading.Lock() for sport in LEAGUES}
_GAMES = {}                                      # (sport, book) -> {offer id: past games} of the last build's line-only rows
_WIDE = {}                                       # "last" -> (table, widened table)


def widen(table):
    """book_providers' table with these leagues added to the four sportsbooks. The same object for the same table."""
    if not all_props.on():
        return table
    held = _WIDE.get("last")
    if held is None or held[0] is not table:
        held = _WIDE["last"] = (table, {pid: dict(p, sports=list(p["sports"]) + [s for s in BOOKS.get(pid, ()) if s not in p["sports"]])
                                        if pid in BOOKS else p for pid, p in table.items()})
    return held[1]


def serves(sport, pid):
    return all_props.on() and sport in BOOKS.get(pid, ())


def _sha(*parts):
    return hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()


def _rows(srv, sport, snap, pid, now, retry=None, batch=None):
    """This book's matched rows from the board's last attach, brought up to date first (the board's own shared build). None = that
    build failed or its inputs changed: unknown now, never "no lines"."""
    import card_books
    if batch is not None and pid in batch:
        return batch[pid]
    tail = card_books.attached(srv, sport, snap, retry)
    # A tab and the other books' counts can reach a cold publication together.
    # Serialize only the shared parse, never the underlying board read.
    with _READERS.setdefault(sport, threading.Lock()):
        rows = _book_rows(sport, pid, tail, now, card_books.STALE_S)
        if batch is not None and rows is not None:
            # One publication for this invocation only. All books see the same
            # immutable price lists, even if a tab publishes a new tail mid-read.
            by = _TAIL[sport][1] if sport in _TAIL else {}
            batch.update((key, by.get(key) or []) for key in BOOKS)
        return rows


def _book_rows(sport, pid, tail, now, stale_s):
    import background_turn
    import membudget
    held, at = _TAIL.get(sport), now
    if tail is False:                            # between two builds: the last rows (the caller cuts each at its own expiry)
        tail = held[0] if held and 0 <= now - held[2] < stale_s else None
        if tail is None:
            return None
        at = held[2]
    if not tail:
        _TAIL.pop(sport, None)                   # a published withdrawal ends the fallback too
        return []
    if held is None or held[0] is not tail:
        _TAIL.pop(sport, None)                   # drop the old book even if we cannot allocate its replacement
        reserve = max(8, math.ceil(len(tail) * (membudget.PY_OVER_JSON + 4) / 1e6))
        with background_turn.allocation(reserve) as admitted:
            if not admitted:
                return None                      # unknown, preserve the last good count
            by = {}
            for r in json.loads(b"{" + tail[1:] + b"}").get("comparison_rows") or []:
                if r["offer"]["platform"] in BOOKS:
                    by.setdefault(r["offer"]["platform"], []).append(r)
            import spent
            for rows in by.values():
                spent.equal(rows, ())            # one match and one player lie on dozens of lines
            held = (tail, by)
    held = _TAIL[sport] = (held[0], held[1], at)
    return held[1].get(pid) or []


def _once(sport, rows, props, key):
    """College boards hold one entry per app for the same match: this tab shows a player's line once, on the entry whose app lists the
    prop (the cards of both entries still get it)."""
    if sport not in prop_lines_all.COLLEGE:
        return rows
    best = {}
    for r in rows:
        k = r["player"]["name"].casefold(), r["market"]["stat"], r["market"]["period"], r["offer"]["line"], r["event"]["start_utc"][:13]
        if k not in best or (key(r) in props) > (key(best[k]) in props):
            best[k] = r
    return list(best.values())


class History:
    """The player's newest-first past games for a prop, from what this board already holds. One lookup per prop."""

    def __init__(self, sport, recs, snap):
        self.sport, self.snap, self.held = sport, snap, {}
        self.people = {}
        for r in recs:
            self.people.setdefault((r["event"]["id"], r["player"]["key"]), []).append(r)

    def games(self, r):
        e, p, m = r["event"]["id"], r["player"]["key"], r["market"]
        k = e, p, m["stat"], m["period"]
        if k not in self.held:
            try:
                self.held[k] = self._read(self.people.get((e, p)) or [], m)
            except Exception:                    # noqa: BLE001 - no past games now: the counts are left out, never zero
                self.held[k] = []
        return self.held[k]

    def _read(self, own, m):
        index = (self.snap or {}).get("index") or {}
        for r in own:                            # an app's row of this very stat and period has the card's own game log
            if (r["market"]["stat"], r["market"]["period"]) != (m["stat"], m["period"]):
                continue
            x = index.get((r["offer"]["platform"], r["offer"]["offer_id"])) or {}
            if self.sport in ("nba", "nfl"):
                return []                        # workspace_books.reader reads those logs
            if self.sport == "soccer":
                import workspace_expansion as we
                games = we.member_games(x.get("research") or {})
            else:
                import workspace_newsports as wn
                games = wn._past_games(x["row"], self.sport) if x.get("row") else []
            games = [{"date": str(g.get("date") or "")[:10], "opponent": g.get("opponent") or "", "value": g["value"]}
                     for g in games if prop_lines_all.numeric(g.get("value"))]
            if games:
                return games
        if m["period"] == "full_game" and self.sport not in ("soccer", "nba", "nfl"):
            return prop_lines_all.box_games(self.sport, self.snap, own, m["stat"])
        return []


def _history(games, line):
    if not games:
        return None
    return prop_lines_all.tally(games, line, None, "")


def more(srv, sport, pid, now, recs, snap, read, out, cov, ages):
    """Append NBA / NFL extra markets and return the newest observation actually added to the tab."""
    if not all_props.on() or pid not in BOOKS:
        return
    import workspace_books as wb
    try:
        rows, extra, _, newest, old = build(srv, sport, pid, now, recs, snap, read=read, have={(wb._prop_key(r), r["offer"]["line"]) for r in out})
    except Exception:                            # noqa: BLE001 - the tab's own lines never depend on these
        return
    out.extend(rows)
    ages.extend(old)
    for k in ("offers", "matched", "same_line", "stale"):
        cov[k] += extra[k]
    return newest if rows else None


def _open(q, now, wb):
    """A supplier expiry cannot extend the event lock or validate future observations."""
    offer = q.get("offer") or {}
    if offer.get("expires_at") is None:
        return False
    try:
        seen = wb._ts(offer.get("seen_at"))
        end = wb._lock_epoch(q)
        return seen is not None and end is not None and 0 < seen <= now < end
    except (TypeError, ValueError, OverflowError, OSError):
        return False


def build(srv, sport, pid, now, recs, snap, read=None, have=()):
    """-> (records, coverage, feed state, newest read, row ages) of this book on this sport."""
    import book_providers as bp
    import workspace_books as wb
    p, props, people = bp.providers()[pid], {}, {}
    for r in recs:
        props.setdefault(wb._prop_key(r), []).append(r)
        people.setdefault((r["event"]["id"], r["player"]["key"]), r)
    past = History(sport, recs, snap)
    import card_books
    count = card_books.counts(srv, sport, now)
    cov = {"offers": 0, "matched": 0, "same_line": 0, "stale": 0, "reasons": {}, "line_only": 0, "with_history": 0}
    out, ages, newest, logs = [], [], None, {}
    held = _rows(srv, sport, snap, pid, now)
    if held is None:
        return out, cov, "failing", None, ages
    # Drop closed rows before de-duplication. A withdrawn college app line
    # must not take the only slot away from its still-open sibling.
    live = [q for q in held if _open(q, now, wb)]
    cov["offers"] = cov["stale"] = len(held) - len(live)
    for q in _once(sport, live, props, wb._prop_key):
        if have and (wb._prop_key(q), q["offer"]["line"]) in have:
            continue
        cov["offers"] += 1
        o = q["offer"]
        seen = wb._ts(o["seen_at"])
        cov["matched"] += 1
        games = past.games(q)
        got = props.get(wb._prop_key(q))
        if got and q["market"]["stat"] == "rush_rec_td":     # the book's scorer market is the board's "Anytime TD", not "Rush + Rec TDs"
            got = [r for r in got if str(r["market"].get("stat_label") or "").casefold().startswith("anytime td")]
        sides = [{"offered": o[s].get("offered") is True, "payout": o[s].get("price"), "price": o[s].get("price")} for s in ("over", "under")]
        if got:
            r = wb.derive(pid, p["label"], p["kind"], sport, got, o["line"], *sides, None, seen, o["offer_id"],
                          read=read or (lambda base, line: (None, _history(games, line))), variant="alternate")
            # The NBA/NFL board may already carry this exact comparison.
            # Keep its public hash, never the raw vendor identifier. The
            # derived x- id stays unchanged for card and saved-line lookups.
            if sport in ("nba", "nfl") and wb.comparison_ref(o["offer_id"]):
                r["extra"]["comparison_ref"] = o["offer_id"]
                r["extra"]["comparison_seen"] = o["seen_at"]
        else:
            base = people.get((q["event"]["id"], q["player"]["key"]))
            if base is None:
                cov["reasons"]["market not on the board"] = cov["reasons"].get("market not on the board", 0) + 1
                continue
            r = _line_only(q, base, p, pid, sport, sides, games, (count.get(wb._prop_key(q)) or {}).get(pid) == o["line"])
            logs[r["offer"]["offer_id"]] = games[:20]
            cov["line_only"] += 1
        r["offer"]["expires_at"] = o["expires_at"]
        n = count.get(wb._prop_key(q))
        if sport in LEAGUES:
            # Use the same comparison line as the player card. The source does
            # not label a standard line, so keep all other rungs as alternates.
            if n and n.get(pid) == o["line"]:
                r["market"]["line_type"] = "book line"
            # A matched pick'em row cannot grant entry rights at another book.
            r["research_only"], r["slip_ok"] = True, False
        if n:
            r["extra"]["books"] = len(n)
        cov["same_line"] += r["extra"]["same_line_as"] is not None
        cov["with_history"] += bool((r.get("history") or {}).get("l5"))
        newest = max(newest or seen, seen)
        ages.append(now - seen)
        out.append(r)
    _GAMES[(sport, pid)] = logs
    return out, cov, "ok" if out else "empty", newest, ages


def open_count(srv, sport, pid, now):
    """How many lines this book's tab shows, without building its rows (the page asks for every sport's count at once). None = unknown."""
    import workspace_books as wb
    recs, snap = wb.records(srv, sport)
    held = _rows(srv, sport, snap, pid, now) if recs is not None else None
    if held is None:
        wb._LINES[(sport, pid)] = (None, "failing", (), None)
        return None
    live = [q for q in held if _open(q, now, wb)]
    n = len(_once(sport, live, {wb._prop_key(r): r for r in recs} if sport in prop_lines_all.COLLEGE else {}, wb._prop_key))
    wb._LINES[(sport, pid)] = (None, "ok" if n else "empty", (), max((q["offer"]["seen_at"] for q in live), default=None))
    return n


def _warming(sport):
    return {"sport": sport, "warming": True, "retry_s": 4}


def more_props(srv, sport, now=None):
    """The props only sportsbooks list, for the All board: one row per player and stat, at the first book's line of its card. The page
    reads them after the board is on screen, so no board load carries them. -> (status, doc)."""
    import card_books
    import workspace_books as wb
    # Each extra row must match a real main line in the card's current index.
    # Don't pin a parsed board and a scarce build slot waiting for that index.
    idx, _ = card_books.peek_ready(srv, sport)
    if idx is None:
        if card_books._can_defer(srv):
            return 202, _warming(sport)
        return 503, {"error": "prices_unavailable"}
    now = now or wb.time.time()
    recs, snap = wb.records(srv, sport)
    if recs is None:
        return 503, {"error": "board_unavailable"}
    props = {wb._prop_key(r) for r in recs}
    batch = {} if os.getenv("SCOUT_MORE_SINGLE_READ_0102", "1") == "1" else None
    by = {}
    for pid in BOOKS:
        if bp_enabled(pid):
            retry = {}
            held = _rows(srv, sport, snap, pid, now, retry, batch)
            if held is None:                   # changed input without a still-valid copy
                return 503, {"error": "prices_unavailable", **retry}
            rows = [q for q in held if _open(q, now, wb) and wb._prop_key(q) not in props]
            for q in _once(sport, rows, props, wb._prop_key):
                by.setdefault(wb._prop_key(q), {})[pid, q["offer"]["line"]] = q
    past, out = (History(sport, recs, snap) if by else None), []
    for pk, quotes in by.items():
        mains = card_books.rank(idx.get(pk) or [], "over", now)[0]
        q = next((quotes[x["book"], x["line"]] for x in mains if (x["book"], x["line"]) in quotes), None)
        own = past.people.get((q["event"]["id"], q["player"]["key"])) if q else None
        if not own:
            continue
        base = own[0]
        o, p = q["offer"], providers()[q["offer"]["platform"]]
        sides = [{"offered": o[s].get("offered") is True, "payout": o[s].get("price"), "price": o[s].get("price")} for s in ("over", "under")]
        r = _line_only(q, base, p, o["platform"], sport, sides, past.games(q), True)
        r["offer"]["expires_at"] = o["expires_at"]
        r["extra"].update(more=True, books=len(mains))
        out.append(r)
    return 200, {"sport": sport, "records": out}


def _more_pending(srv, sport, timeout=None):
    """A refused slot alone means unavailable. Only report work already under way."""
    import card_books
    import smoke_ns
    import time
    if not hasattr(srv, "_RG") or not hasattr(srv, "_INFLIGHT"):
        return False
    more = smoke_ns.shared_key(("ws_more_props", sport))
    card = smoke_ns.shared_key(("ws_card_books", sport))
    if timeout is not None and timeout.args != (more,):
        return False  # a failure inside another source
    with srv._RG:
        flight = srv._INFLIGHT.get(more)
        if flight is not None and not flight.is_set():
            return True
        index = srv._INFLIGHT.get(card)
    if timeout is not None or not card_books._can_defer(srv):
        return False
    with card_books._LOCK:
        got = card_books._IDX.get(sport)
        if got and 0 <= time.time() - got[1] <= card_books.READY_S:
            return False  # a refresh of usable data cannot explain this refusal
        queued = card == ("ws_card_books", sport) and sport in card_books._MAKING
    return queued or (index is not None and not index.is_set())


def _more_ends(r):
    o, ev = r.get("offer") or {}, r.get("event") or {}
    return o.get("expires_at"), ev.get("start_utc"), ev.get("lock_utc")


def _more_trim(body, now):
    """g10-0101: (the last good answer without the props past their price end, start or lock, when the next one ends), or None."""
    import workspace_books as wb
    doc = json.loads(body)
    rows, ends = [], [float("inf")]
    for r in doc["records"]:
        end = min([wb._ts(f) or 0.0 for f in _more_ends(r) if f is not None] or [float("inf")])
        if end > now:
            rows.append(r)
            ends.append(end)
    if doc["records"] and not rows:
        return None
    return json.dumps(dict(doc, records=rows), separators=(",", ":")).encode(), min(ends)


def _more_hard_until(body, now):
    """Strict validity ceiling of a more-props JSON body: never past any offer expires_at,
    game start/lock, book withdrawal, or +300 s."""
    import workspace_books as wb
    try:
        doc = json.loads(body)
        recs = doc.get("records") if isinstance(doc, dict) else None
    except Exception:
        return None
    if not isinstance(recs, list):
        return None
    import tab_trim
    end = first = now + 300.0
    used = set()
    for r in recs:
        if not isinstance(r, dict):
            return None
        pid = (r.get("offer") or {}).get("platform")
        if pid:
            used.add(pid)
        for field in _more_ends(r):
            if field is None:
                continue
            ts = wb._ts(field)
            if ts is None:
                return None
            first = min(first, ts)
    trim = tab_trim.on()
    if not trim:
        end = first
    if end <= now:
        return None
    used = tuple(sorted(used))
    snap_w = tuple(wb.withdrawn(p) for p in used)
    valid = (lambda _now: tuple(wb.withdrawn(p) for p in used) == snap_w)
    return (end, valid, _more_trim, first) if trim else (end, valid)


def send_more(h, srv, sport):
    """GET /api/upgrade/more-props: the All board reads it after it is on screen. One shared build a minute for every member."""
    if sport is None or sport not in more_sports():
        return h.send(404, {"error": "not found"})

    def compute():
        st, doc = more_props(srv, sport)
        body = json.dumps(doc, separators=(",", ":")).encode()
        if st == 503 and doc.get("error") == "prices_unavailable" and "retry_until" in doc:
            # A second visitor near the end of the source hold must not make
            # the first visitor miss the advertised retry by another 2 s.
            return st, body, doc["retry_until"]
        return st, body
    retry_s = 0
    try:
        kw = {"hard_until": _more_hard_until} if getattr(srv, "tab_last_good_on", lambda: False)() else {}
        reply = srv.shared(("ws_more_props", sport), compute, ttl=60, wait=10, stale=120, **kw)
        st, body = reply
        if reply is getattr(srv, "_ADMISSION_BUSY", None):
            if _more_pending(srv, sport):
                st = 202
        elif st == 503:
            # The shared two-second failure cache can hand this answer to
            # several readers. Never restart the original hold on delivery.
            import supplemental_quotes
            import time
            failed = json.loads(body)
            if failed.get("error") == "prices_unavailable" and "retry_until" in failed:
                left = failed["retry_until"] - time.time()
                if 0 < left <= supplemental_quotes.NEGATIVE_S:
                    retry_s = math.ceil(left)
    except getattr(srv, "SharedWaitTimeout", ()) as exc:
        st = 202 if _more_pending(srv, sport, exc) else 503
    except Exception:                            # noqa: BLE001 - the board stays usable without them
        st = 503
    if retry_s:
        import background_turn
        background_turn.more_retry()
        return h.send(503, {"error": "more_props_unavailable"}, headers={"Retry-After": str(retry_s)})
    if st == 202:
        # shared keeps only its two-second retry throttle. No successful empty
        # result, fake prices or grades while the card is being prepared.
        info = _warming(sport)
        return h.send(202, info, headers={"Retry-After": str(info["retry_s"])})
    if st == 200:
        import grade_every
        body = grade_every.board_body(sport, body, "more")      # ap-1: a grade and a stake on these too
    return h.send_shared(("ws_more_props", sport), 200, body, keep=60) if st == 200 else h.send(503, {"error": "more_props_unavailable"})


def more_sports():
    """/me: the sports whose All board also shows the props only sportsbooks list."""
    import card_books
    return [*LEAGUES, "nba", "nfl"] if all_props.on() and card_books.on() and any(bp_enabled(p) for p in BOOKS) else []


def bp_enabled(pid):
    import book_providers
    return book_providers.enabled(pid)


def providers():
    import book_providers
    return book_providers.providers()


def _line_only(q, base, p, pid, sport, sides, games, main=False):
    """A stat no app lists: this player's match, the book's line and price, his past games. Every model field is empty."""
    o = q["offer"]
    over, under = sides
    empty = {"l5": None, "l10": None, "l20": None, "avg": None, "recent": None}
    return {"sport": sport, "key": ".".join(str(x) for x in (sport, base["event"]["id"], base["player"]["key"], q["market"]["stat"],
                                                             q["market"]["period"], o["line"], pid)),
            "event": base["event"], "player": {k: v for k, v in base["player"].items() if k != "role_change"},
            "market": dict(q["market"], line_type="book line" if main else "alternate"),
            "offer": {"platform": pid, "platform_label": p["label"], "offer_id": "x-" + _sha(pid, o["offer_id"])[:24],
                      "revision": "x-" + _sha(o["line"], over["price"], under["price"])[:16], "revision_kind": "exact", "line": o["line"],
                      "seen_at": o["seen_at"], "source_at": None, "over": over, "under": under, "moved_from": None, "moved_at": None, "slip": False},
            "scout": {"side": None, "read_rev": "x-none", "p_side": None, "p_over": None, "p_under": None, "p_push": None, "projection": None,
                      "range80": None, "grade": None, "units": None, "stake_reason": None, "hold": None, "model_version": None,
                      "forecast_at": None, "validation": dict(NO_BOARD_LINE)},
            "history": _history(games, o["line"]) or empty, "market_chance": None, "state": {"kind": "ok", "reason": None},
            "extra": {"provider": pid, "kind": p["kind"], "same_line_as": None, "line_chance": False, "line_only": True,
                      "base": {"platform": base["offer"]["platform"], "offer_id": base["offer"]["offer_id"], "line": base["offer"]["line"]},
                      "price_comparable": True, "price_label": None, "price_chance": False}}


def card(rec):
    """The card of a line-only row, or None for every other row (workspace_books.line_doc builds those from the app's own card)."""
    x = rec.get("extra") or {}
    if not x.get("line_only"):
        return None
    import workspace_h2h
    o, h = rec["offer"], rec["history"]
    games = (_GAMES.get((rec["sport"], o["platform"])) or {}).get(o["offer_id"]) or []
    opp = rec["player"].get("opponent")
    meetings = [g for g in games if opp and g.get("opponent") == opp]
    context = [{"label": "History period", "value": rec["market"]["period_label"], "group": "Game log"}]
    if games:
        context.append({"label": "Verified results", "value": len(games), "group": "Game log"})
    return {"record": rec, "forecast": None, "history": {"series": games, "tally": h["l10"], "avg": h["avg"], "scope": rec["market"]["period"]},
            "context": {"rows": context}, "market_books": {"same": [], "other": []},
            "h2h": workspace_h2h.h2h(meetings, opp, o["line"]) if meetings else None, "map_mix": [],
            "market": {"available": False, "reason": f"{o['platform_label']} prices are not used for a market chance."},
            "books": [{"platform": o["platform"], "platform_label": o["platform_label"], "row_id": o["offer_id"], "key": rec["key"],
                       "line": o["line"], "line_type": "alternate", "over": o["over"], "under": o["under"], "seen_at": o["seen_at"],
                       "expires_at": o["expires_at"], "scout_side": None, "p_side": None, "grade": None}]}
