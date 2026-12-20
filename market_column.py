"""mc-1 (A3 coverage 2026-12-20, owner PDF): two board columns as one payload, read from the board snapshot already built (no
request to any book here).

  (b) Prediction Markets column - "convert contract price to implied %, grade it against the model the same way": for a board line
      whose EXACT line (same player, stat, period, line) is quoted by Kalshi or Polymarket in the sports snapshot, the contract's
      own implied chance per side (the snapshot's per-book reading: Kalshi / Polymarket YES midpoint, sports market_view "mid"),
      Grader's chance of its side beside it, the edge (Grader - market, pts) and cap-3 exactly as every price-following row
      (sports/board_view.price_cap): the market's chance of Grader's side above 65% = held (no edge shown as a lean).
  (d) Sharp fair % - "show 'sharp fair %' next to Grader chance and flag when they disagree by 5+ pts": Pinnacle is NOT read
      (public API closed 2025-07-23; coverage_sources.md), so no number here is called Pinnacle or "sharp". The fair % is the
      board's own no-vig consensus at that exact line (record market_chance, the sports service's mv-1 blend of de-vigged books)
      shown ONLY when it rests on >= 2 independent book families (owner rule Nov 12: two book families, the same feed counts
      once; Kambi books BetRivers / Unibet AU are one family; each exchange its own). `books` names them. disagree = |Grader
      chance of its side - fair chance of that side| >= 5.0 pts.

NBA / NFL only (the boards whose snapshot carries every book's reading per line). Every other sport answers with a note.
CS2 / LoL: Kalshi and Polymarket list series / map winners only (kalshi.py KXCS2GAME, polymarket.py) - no player market maps
exactly, so these sports answer with the reason, never a number. Display only: nothing here changes a side, chance, letter or stake.
For 700 members: one build per sport per TTL through srv.shared (single flight); members never trigger a book request.
Flag SCOUT_MARKET_COLUMN (on unless "0"; "0" = the route answers 404 like an unknown route)."""
import json
import math
import os

VERSION = "mc-1"
TTL = 30
EXCHANGES = ("kalshi", "polymarket")
FAMILY = {"betrivers": "kambi", "unibet_au": "kambi"}
CAP_MAX_SIDE_MARKET = 0.65                          # = sports/board_view.MAX_SIDE_MARKET (cap-3)
DISAGREE_PTS = 0.05
MIN_FAMILIES = 2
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
    s = rec.get("scout") or {}
    side, p = s.get("side"), s.get("p_side")
    return (side, p) if side in ("over", "under") and _num(p) else (None, None)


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


def prediction_markets(rec, same_rows):
    """[(platform, implied over / under, grader side edge, held)] for the exchange quotes at this exact line."""
    side, p = _side_p(rec)
    out = []
    for b in same_rows or ():
        plat = str(b.get("platform") or "")
        if plat not in EXCHANGES or not _num(b.get("chance")) or not 0.0 < b["chance"] < 1.0:
            continue
        ba = _bid_ask(b.get("over"))
        if ba and round(ba[1] - ba[0], 4) > EXCHANGE_MAX_SPREAD + 1e-9:
            continue                                 # an empty ladder rung (wide spread) says nothing about the price (cap-3 rule 1)
        po = float(b["chance"])
        row = {"platform": plat, "label": b.get("platform_label") or plat.title(), "line": b.get("line"),
               "implied_over": round(po, 4), "implied_under": round(1.0 - po, 4), "seen_at": b.get("seen_at")}
        if side:
            m = po if side == "over" else 1.0 - po
            if m > CAP_MAX_SIDE_MARKET + 1e-12:
                row.update(held=True, reason="Grader grades lines priced near even.")
            else:
                row["edge"] = round(p - m, 4)
        out.append(row)
    return out


def fair(rec, same_rows):
    """The no-vig consensus at this exact line with >= MIN_FAMILIES independent book families, else None (+ why)."""
    mc = rec.get("market_chance") or {}
    po, pu = mc.get("p_over"), mc.get("p_under")
    if not (_num(po) and _num(pu)):
        return None, "no market consensus at this line"
    books = sorted({b.get("platform") for b in same_rows or () if b.get("in_consensus") and b.get("platform")})
    fams = sorted({family(b) for b in books})
    if len(fams) < MIN_FAMILIES:
        return None, "fewer than two independent books price this line"
    out = {"p_over": round(po, 4), "p_under": round(pu, 4), "books": books, "families": len(fams), "sharp_book": False,
           "basis": "no-vig consensus of the listed books at this exact line (Pinnacle is not read)"}
    side, p = _side_p(rec)
    if side:
        f = po if side == "over" else pu
        out["gap"] = round(p - f, 4)
        out["disagree"] = abs(p - f) >= DISAGREE_PTS - 1e-12
    return out, None


SNAPSHOT_SPORTS = ("nba", "nfl")                    # workspace_sports boards: index {(platform, rid): x} with x["books"]


def build(srv, sport):
    """-> (status, doc). doc.rows: {record key: {"pm": [...], "fair": {...}}} for rows with anything to show + counts."""
    if sport not in SNAPSHOT_SPORTS:
        note = NO_PLAYER_MARKETS.get(sport) or "no exchange or multi-book player prices are read for this sport's board"
        return 200, {"version": VERSION, "sport": sport, "rows": {}, "note": note, "counts": {"records": None}}
    import workspace_books as wb
    s = wb.snap(srv, sport)
    if not s or s.get("body") is None:
        return 503, {"error": "board_unavailable"}
    rows, cnt = {}, {"records": 0, "with_prediction_market": 0, "prediction_market_held": 0, "with_fair": 0, "disagree_5pts": 0,
                     "fair_missing": {}}
    for (plat, _rid), x in (s.get("index") or {}).items():
        if plat not in wb.PICKEM or not x.get("rec"):
            continue
        try:
            rec = json.loads(x["rec"])
        except (TypeError, ValueError):
            continue
        cnt["records"] += 1
        same = (x.get("books") or ([], []))[0]
        pm = prediction_markets(rec, same)
        fr, why = fair(rec, same)
        if why:
            cnt["fair_missing"][why] = cnt["fair_missing"].get(why, 0) + 1
        if not pm and not fr:
            continue
        out = {}
        if pm:
            out["pm"] = pm
            cnt["with_prediction_market"] += 1
            cnt["prediction_market_held"] += sum(1 for r in pm if r.get("held"))
        if fr:
            out["fair"] = fr
            cnt["with_fair"] += 1
            cnt["disagree_5pts"] += bool(fr.get("disagree"))
        rows[rec.get("key") or f"{plat}:{_rid}"] = out
    return 200, {"version": VERSION, "sport": sport, "board_at": s.get("board_at") or None, "rows": rows, "counts": cnt}


def board(srv, sport):
    """Shared single-flight body (status, bytes)."""
    def compute():
        st, doc = build(srv, sport)
        return st, json.dumps(doc, default=str, separators=(",", ":")).encode()
    return srv.shared(("ws_market_column", sport, VERSION), compute, ttl=TTL)
