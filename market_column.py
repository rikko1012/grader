"""mcol-1 (A3 coverage 2026-12-20, owner PDF): two board columns as one payload, read from the board snapshot already built (no
request to any book here). Tag "mcol-1", not "mc-1": mc-1 is the sports service's consensus model (sports/model/market.py).

  (b) Prediction Markets column - "convert contract price to implied %, grade it against the model the same way": for a board line
      whose EXACT line (same player, stat, period, line) is quoted by Kalshi or Polymarket in the sports snapshot, the contract's
      own implied chance per side (the snapshot's per-book reading: the YES bid / ask midpoint), Grader's chance of its side
      beside it, the edge (Grader - market, pts) and cap-3 exactly as every price-following row (sports/board_view.price_cap):
      the market's chance of Grader's side above 65% = held (no edge shown as a lean). A rung is read only with both a bid and an
      ask, a spread of at most 5 pts, and either a pass of the sports service's frozen eligibility filter (in_consensus) or a
      sighting at most FRESH_S old.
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
import json
import math
import os
import time
from datetime import datetime

VERSION = "mcol-1"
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
    s = rec.get("scout") or {}
    side, p = s.get("side"), s.get("p_side")
    if side not in ("over", "under") or not _num(p) or s.get("chance_withheld"):
        return None, None
    po, pu = s.get("p_over"), s.get("p_under")
    d = po + pu if _num(po) and _num(pu) else None
    return side, (p / d if d and 0.0 < d < 1.0 else p)


def _logit(p):
    return math.log(p / (1.0 - p))


def _age_s(seen_at, now):
    try:
        t = datetime.fromisoformat(str(seen_at).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None
    return now - t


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
        if line is not None and b.get("line") != line:
            continue
        ba = _bid_ask(b.get("over"))
        if ba is None or round(ba[1] - ba[0], 4) > EXCHANGE_MAX_SPREAD + 1e-9:
            continue                                 # no bid / ask pair, or an empty ladder rung (wide spread): not a price (cap-3 rule 1)
        age = _age_s(b.get("seen_at"), now)
        if not b.get("in_consensus") and (age is None or age > FRESH_S):
            continue                                 # a rung the frozen filter refused and not seen in the last 15 min: stale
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
    """The no-vig fair chance at this exact line from >= MIN_FAMILIES independent book families, else (None, why)."""
    line = (rec.get("offer") or {}).get("line")
    fam = {}
    for b in same_rows or ():
        c = b.get("chance")
        if not (b.get("in_consensus") and b.get("platform") and _num(c) and 0.0 < c < 1.0):
            continue
        if b.get("kind") is not None and b.get("kind") not in READINGS:
            continue
        if line is not None and b.get("line") != line:
            continue
        fam.setdefault(family(b["platform"]), []).append((b["platform"], float(c)))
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
    side, p = _side_p(rec)
    if side:
        f = po if side == "over" else 1.0 - po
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
    now = time.time()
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
        pm = prediction_markets(rec, same, now)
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
