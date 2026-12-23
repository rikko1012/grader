"""all-props-1222: a sportsbook's own tab for the leagues beside NBA / NFL (owner 2026-12-22: "sportsbooks count as dfs books").

The rows are the ones supplemental_quotes already matched to this sport's board (every row of the last attach, also those the board
body leaves out): no request, no second match. A line on a prop an app lists goes through workspace_books.derive like every other extra
book: the same number as a PrizePicks / Underdog row carries that row's saved read, any other number shows the line, the price and the
player's past games at that number. A stat no app lists shows the same without any projection, chance, side or letter - none is made up.

These tabs are for reading: no slip, no stake, no price tool (book_rules has no settlement rule for these leagues).
Off: SCOUT_ALL_PROPS=0, or the book's own SCOUT_BOOK_<BOOK>=0."""
import hashlib
import json

import prop_lines_all
from price_contracts import all_props

LEAGUES = ("nhl", "soccer", "cfb", "cbb", "wnba", "mlb")
# Bovada answers 404 for one soccer or college basketball match (read 2026-12-22), so it has no player lines there.
BOOKS = {"fanduel": LEAGUES, "betrivers": LEAGUES, "unibet_au": LEAGUES, "bovada": ("nhl", "cfb", "wnba", "mlb")}
NO_BOARD_LINE = {"kind": "research", "label": "Line only", "detail": "No app on this board lists this stat, so there is no projection for it."}
_TAIL = {}                                       # sport -> (tail bytes, {book: rows}): one parse for the four books' tabs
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


def _rows(srv, sport, snap, pid, now):
    """This book's matched rows from the board's last attach, brought up to date first (the board's own shared build)."""
    import supplemental_quotes as sq
    import workspace_api as api
    shown = snap
    if sport in ("nba", "nfl"):
        if not snap.get("exchange_on"):
            return []
        import workspace_listings
        shown = workspace_listings.view(srv, sport, snap) or snap
    sq.attach(sport, snap, api._held_body(sport, shown["body"], snap))     # the very body the board route passes: one cache entry
    c = sq.CACHE.get(sport)
    if not c or len(c) < 8 or not c[7] or now >= c[6]:
        return []
    held = _TAIL.get(sport)
    if held is None or held[0] is not c[7]:
        by = {}
        for r in json.loads(b"{" + c[7][1:] + b"}").get("comparison_rows") or []:
            by.setdefault(r["offer"]["platform"], []).append(r)
        held = _TAIL[sport] = (c[7], by)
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
    """NBA / NFL: the book's extra markets (sports/books/extra_markets) under the lines its tab already shows, in place."""
    if not all_props.on() or pid not in BOOKS:
        return
    import workspace_books as wb
    try:
        rows, extra, _, _, old = build(srv, sport, pid, now, recs, snap, read=read, have={(wb._prop_key(r), r["offer"]["line"]) for r in out})
    except Exception:                            # noqa: BLE001 - the tab's own lines never depend on these
        return
    out.extend(rows)
    ages.extend(old)
    for k in ("offers", "matched", "same_line"):
        cov[k] += extra[k]


def build(srv, sport, pid, now, recs, snap, read=None, have=()):
    """-> (records, coverage, feed state, newest read, row ages) of this book on this sport."""
    import book_providers as bp
    import workspace_books as wb
    p, props, people = bp.providers()[pid], {}, {}
    for r in recs:
        props.setdefault(wb._prop_key(r), []).append(r)
        people.setdefault((r["event"]["id"], r["player"]["key"]), r)
    past = History(sport, recs, snap)
    cov = {"offers": 0, "matched": 0, "same_line": 0, "stale": 0, "reasons": {}, "line_only": 0, "with_history": 0}
    out, ages, newest, logs = [], [], None, {}
    for q in _once(sport, _rows(srv, sport, snap, pid, now), props, wb._prop_key):
        if have and (wb._prop_key(q), q["offer"]["line"]) in have:
            continue
        cov["offers"] += 1
        o = q["offer"]
        seen, end = wb._ts(o["seen_at"]), wb._ts(o["expires_at"])
        if seen is None or end is None or not now < end:
            cov["stale"] += 1
            continue
        cov["matched"] += 1
        games = past.games(q)
        got = props.get(wb._prop_key(q))
        if got and q["market"]["stat"] == "rush_rec_td":     # the book's scorer market is the board's "Anytime TD", not "Rush + Rec TDs"
            got = [r for r in got if str(r["market"].get("stat_label") or "").casefold().startswith("anytime td")]
        sides = [{"offered": o[s].get("offered") is True, "payout": o[s].get("price"), "price": o[s].get("price")} for s in ("over", "under")]
        if got:
            r = wb.derive(pid, p["label"], p["kind"], sport, got, o["line"], *sides, None, seen, o["offer_id"],
                          read=read or (lambda base, line: (None, _history(games, line))), variant="alternate")
        else:
            base = people.get((q["event"]["id"], q["player"]["key"]))
            if base is None:
                cov["reasons"]["market not on the board"] = cov["reasons"].get("market not on the board", 0) + 1
                continue
            r = _line_only(q, base, p, pid, sport, sides, games)
            logs[r["offer"]["offer_id"]] = games[:20]
            cov["line_only"] += 1
        r["offer"]["expires_at"] = o["expires_at"]
        cov["same_line"] += r["extra"]["same_line_as"] is not None
        cov["with_history"] += bool((r.get("history") or {}).get("l5"))
        newest = max(newest or seen, seen)
        ages.append(now - seen)
        out.append(r)
    _GAMES[(sport, pid)] = logs
    return out, cov, "ok" if out else "empty", newest, ages


def _line_only(q, base, p, pid, sport, sides, games):
    """A stat no app lists: this player's match, the book's line and price, his past games. Every model field is empty."""
    o = q["offer"]
    over, under = sides
    empty = {"l5": None, "l10": None, "l20": None, "avg": None, "recent": None}
    return {"sport": sport, "key": ".".join(str(x) for x in (sport, base["event"]["id"], base["player"]["key"], q["market"]["stat"],
                                                             q["market"]["period"], o["line"], pid)),
            "event": base["event"], "player": {k: v for k, v in base["player"].items() if k != "role_change"},
            "market": dict(q["market"], line_type="alternate"),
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
