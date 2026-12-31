"""Phase 5: Multi-Book & Exchange Devigging Consensus + DFS Pick'em +EV Engine
(sports/model/devig_consensus.py).

Reverse-engineered and upgraded beyond BestBook (/dfs):
  1. Four exact vig-removal (devigging) methods:
       - multiplicative (proportional)
       - additive (equal-margin)
       - power (solves q_o^k + q_u^k = 1; corrects favorite-longshot bias)
       - shin (Shin's insider-trading model for skewed two-way markets)
  2. Sharp-weighted consensus across traditional sportsbooks (Pinnacle, Circa,
     FanDuel, DraftKings, BetMGM, Caesars, Fanatics, BetRivers, Hard Rock) AND
     prediction/exchange markets (Kalshi, Polymarket, Novig, ProphetX) with
     outlier trimming and a clean UI-ready `book_strip`.
  3. Exact binomial DFS Pick'em +EV% and break-even math for PrizePicks,
     Underdog, Sleeper, and DK Pick6 across Power/Standard and Flex/Insured
     payout tables.
  4. Double-Confirmed Edge fusion: combines Top-Down Sharp Devig +EV with
     Prop Grader's Phase 4 Bottom-Up Model / Edge Signals.

Flag-gated behind SPORTS_DEVIG_CONSENSUS=1 (default OFF).
"""
from __future__ import annotations

import math
import os
from typing import Any, Dict, Iterable, List, Optional, Tuple

DEVIG_VERSION = "devig-dfs-1"
_ON = ("1", "true", "yes", "on")

# Relative market-efficiency weights by source
SHARP_WEIGHTS: Dict[str, float] = {
    "pinnacle": 3.0,
    "circa": 2.5,
    "bookmaker": 2.3,
    "kalshi": 2.2,
    "polymarket": 2.2,
    "novig": 2.2,
    "prophetx": 2.1,
    "fanduel": 1.4,
    "draftkings": 1.4,
    "betmgm": 1.1,
    "caesars": 1.0,
    "fanatics": 1.0,
    "betrivers": 1.0,
    "espnbet": 1.0,
    "hardrock": 0.9,
    "thescore": 0.9,
}

# Exact DFS Pick'em payout tables: (n_legs, {hits: payout_multiple})
# Used to compute exact binomial E[payout] and exact break-even leg probability.
DFS_PAYOUT_TABLES: Dict[Tuple[str, str], Tuple[int, Dict[int, float]]] = {
    # PrizePicks
    ("prizepicks", "2_power"): (2, {2: 3.0}),
    ("prizepicks", "3_power"): (3, {3: 5.0}),
    ("prizepicks", "4_power"): (4, {4: 10.0}),
    ("prizepicks", "5_flex"): (5, {5: 10.0, 4: 2.0, 3: 0.4}),
    ("prizepicks", "6_flex"): (6, {6: 25.0, 5: 2.0, 4: 0.4}),
    # Underdog
    ("underdog", "2_standard"): (2, {2: 3.0}),
    ("underdog", "3_standard"): (3, {3: 6.0}),
    ("underdog", "4_standard"): (4, {4: 10.0}),
    ("underdog", "5_standard"): (5, {5: 20.0}),
    ("underdog", "3_insured"): (3, {3: 3.0, 2: 1.0}),
    ("underdog", "4_insured"): (4, {4: 6.0, 3: 1.5}),
    ("underdog", "5_insured"): (5, {5: 10.0, 4: 2.5}),
    # Sleeper
    ("sleeper", "2_max"): (2, {2: 3.0}),
    ("sleeper", "3_max"): (3, {3: 5.0}),
    ("sleeper", "4_max"): (4, {4: 10.0}),
    ("sleeper", "5_flex"): (5, {5: 10.0, 4: 2.0, 3: 0.4}),
    # DK Pick6
    ("dk_pick6", "2_pick"): (2, {2: 3.0}),
    ("dk_pick6", "3_pick"): (3, {3: 6.0}),
    ("dk_pick6", "4_pick"): (4, {4: 10.0}),
    ("dk_pick6", "5_pick"): (5, {5: 20.0}),
    ("dk_pick6", "6_pick"): (6, {6: 25.0, 5: 2.0, 4: 0.4}),
}


def enabled() -> bool:
    return os.environ.get("SPORTS_DEVIG_CONSENSUS", "").strip().lower() in _ON


# ---------------------------------------------------------------------------
# Odds Conversions & Devigging Methods
# ---------------------------------------------------------------------------

def american_to_implied(odds: float) -> float:
    o = float(odds)
    if o == 0:
        raise ValueError("American odds cannot be 0")
    if o < 0:
        return (-o) / (-o + 100.0)
    return 100.0 / (o + 100.0)


def decimal_to_implied(dec_odds: float) -> float:
    d = float(dec_odds)
    if d <= 1.0:
        raise ValueError("Decimal odds must be > 1.0")
    return 1.0 / d


def prob_to_american(p: float) -> int:
    """Convert fair probability in (0, 1) to nearest integer American odds."""
    p = max(1e-4, min(1.0 - 1e-4, float(p)))
    if p >= 0.5:
        return int(round(-100.0 * p / (1.0 - p)))
    return int(round(100.0 * (1.0 - p) / p))


def devig_two_way(
    q_over: float,
    q_under: float,
    method: str = "power",
) -> Dict[str, float]:
    """Strip vig from two raw implied probabilities (q_over, q_under).

    Supported methods: 'power', 'multiplicative', 'additive', 'shin'.
    """
    qo = max(1e-6, min(0.999999, float(q_over)))
    qu = max(1e-6, min(0.999999, float(q_under)))
    overround = qo + qu
    vig_pct = (overround - 1.0) * 100.0
    m = (method or "power").strip().lower()

    if abs(overround - 1.0) < 1e-7:
        po, pu = qo, qu
    elif m == "multiplicative":
        po, pu = qo / overround, qu / overround
    elif m == "additive":
        margin = (overround - 1.0) / 2.0
        po = max(1e-4, min(1.0 - 1e-4, qo - margin))
        pu = 1.0 - po
    elif m == "power":
        # Solve qo^k + qu^k = 1 for k (k > 1 when overround > 1, k < 1 when < 1)
        lo, hi = (1.0, 20.0) if overround > 1.0 else (0.05, 1.0)
        for _ in range(60):
            mid = 0.5 * (lo + hi)
            val = (qo ** mid) + (qu ** mid)
            if (val > 1.0) == (overround > 1.0):
                lo = mid
            else:
                hi = mid
        k = 0.5 * (lo + hi)
        po = qo ** k
        pu = qu ** k
        tot = po + pu
        po, pu = po / tot, pu / tot
    elif m == "shin":
        # Solve Shin's model for insider fraction z in [0, 0.99)
        if overround <= 1.0:
            po, pu = qo / overround, qu / overround
        else:
            def _shin_p(q: float, z: float) -> float:
                inner = max(0.0, z * z + 4.0 * (1.0 - z) * (q * q) / overround)
                return (math.sqrt(inner) - z) / max(1e-9, 2.0 * (1.0 - z))

            lo, hi = 0.0, 0.99
            for _ in range(60):
                mid = 0.5 * (lo + hi)
                s = _shin_p(qo, mid) + _shin_p(qu, mid)
                if s > 1.0:
                    lo = mid
                else:
                    hi = mid
            z = 0.5 * (lo + hi)
            po = _shin_p(qo, z)
            pu = _shin_p(qu, z)
            tot = po + pu
            po, pu = po / tot, pu / tot
    else:
        raise ValueError(f"Unknown devig method: {method}")

    return {
        "p_over": round(po, 6),
        "p_under": round(pu, 6),
        "vig_pct": round(vig_pct, 3),
        "method": m,
    }


def devig_quote(quote: dict, method: str = "power") -> Optional[Dict[str, Any]]:
    """Devig a single book or exchange quote dict.

    Accepts either:
      - American odds: {'book': 'fanduel', 'over_odds': -135, 'under_odds': +105}
      - Decimal odds:  {'book': 'pinnacle', 'over_decimal': 1.74, 'under_decimal': 2.15}
      - Exchange prob: {'book': 'kalshi', 'p_over': 0.58} (or 'over_prob' & 'under_prob')
    """
    book = str(quote.get("book") or quote.get("source") or "unknown").strip().lower()
    if quote.get("over_odds") is not None and quote.get("under_odds") is not None:
        qo = american_to_implied(quote["over_odds"])
        qu = american_to_implied(quote["under_odds"])
        dv = devig_two_way(qo, qu, method=method)
        disp_o, disp_u = int(round(float(quote["over_odds"]))), int(round(float(quote["under_odds"])))
    elif quote.get("over_decimal") is not None and quote.get("under_decimal") is not None:
        qo = decimal_to_implied(quote["over_decimal"])
        qu = decimal_to_implied(quote["under_decimal"])
        dv = devig_two_way(qo, qu, method=method)
        disp_o, disp_u = prob_to_american(qo), prob_to_american(qu)
    elif quote.get("over_prob") is not None and quote.get("under_prob") is not None:
        dv = devig_two_way(float(quote["over_prob"]), float(quote["under_prob"]), method=method)
        disp_o, disp_u = prob_to_american(dv["p_over"]), prob_to_american(dv["p_under"])
    elif quote.get("p_over") is not None:
        po = max(1e-4, min(1.0 - 1e-4, float(quote["p_over"])))
        dv = {"p_over": round(po, 6), "p_under": round(1.0 - po, 6), "vig_pct": 0.0, "method": "exchange_mid"}
        disp_o, disp_u = prob_to_american(po), prob_to_american(1.0 - po)
    else:
        return None

    return {
        "book": book,
        "line": quote.get("line"),
        "weight": SHARP_WEIGHTS.get(book, 1.0),
        "p_over": dv["p_over"],
        "p_under": dv["p_under"],
        "vig_pct": dv["vig_pct"],
        "over_odds": disp_o,
        "under_odds": disp_u,
        "method": dv["method"],
    }


# ---------------------------------------------------------------------------
# Multi-Book Sharp Consensus
# ---------------------------------------------------------------------------

def sharp_consensus(
    quotes: Iterable[dict],
    target_line: Optional[float] = None,
    method: str = "power",
    max_line_diff: float = 0.01,
    outlier_tol: float = 0.12,
) -> Dict[str, Any]:
    """Build a sharp-weighted no-vig consensus across all matching-line books & exchanges.

    Trims any single outlier quote > `outlier_tol` away from the unweighted median
    when >= 3 books are present so stale/broken quotes cannot poison fair odds.
    """
    parsed: List[Dict[str, Any]] = []
    for q in quotes:
        if target_line is not None and q.get("line") is not None:
            if abs(float(q["line"]) - float(target_line)) > max_line_diff:
                continue
        dq = devig_quote(q, method=method)
        if dq is not None:
            parsed.append(dq)

    if not parsed:
        return {
            "available": False,
            "books_used": 0,
            "fair_p_over": None,
            "fair_p_under": None,
            "fair_american_over": None,
            "fair_american_under": None,
            "avg_vig_pct": None,
            "book_strip": [],
            "devig_version": DEVIG_VERSION,
        }

    # Trim extreme outliers when we have >= 3 books
    kept = parsed
    trimmed_books: List[str] = []
    if len(parsed) >= 3:
        ps = sorted(x["p_over"] for x in parsed)
        med = ps[len(ps) // 2]
        filtered = [x for x in parsed if abs(x["p_over"] - med) <= outlier_tol]
        if filtered:
            trimmed_books = [x["book"] for x in parsed if abs(x["p_over"] - med) > outlier_tol]
            kept = filtered

    w_sum = sum(x["weight"] for x in kept)
    fair_o = sum(x["p_over"] * x["weight"] for x in kept) / w_sum
    fair_u = 1.0 - fair_o
    avg_vig = sum(x["vig_pct"] for x in kept) / len(kept)

    strip = [
        {
            "book": x["book"],
            "over_odds": x["over_odds"],
            "under_odds": x["under_odds"],
            "p_over": x["p_over"],
            "p_under": x["p_under"],
            "vig_pct": x["vig_pct"],
            "weight": x["weight"],
        }
        for x in sorted(kept, key=lambda r: (-r["weight"], r["book"]))
    ]

    return {
        "available": True,
        "books_used": len(kept),
        "trimmed_books": trimmed_books,
        "fair_p_over": round(fair_o, 6),
        "fair_p_under": round(fair_u, 6),
        "fair_american_over": prob_to_american(fair_o),
        "fair_american_under": prob_to_american(fair_u),
        "avg_vig_pct": round(avg_vig, 3),
        "method": method,
        "book_strip": strip,
        "devig_version": DEVIG_VERSION,
    }


# ---------------------------------------------------------------------------
# Exact DFS Pick'em +EV & Break-Even Calculator
# ---------------------------------------------------------------------------

def expected_slip_return(p_leg: float, platform: str, slip_type: str) -> float:
    """Exact binomial expected payout multiple E[payout] for an n-leg slip at leg prob `p_leg`."""
    key = (platform.strip().lower(), slip_type.strip().lower())
    if key not in DFS_PAYOUT_TABLES:
        raise ValueError(f"Unknown DFS slip format: {key}")
    n, table = DFS_PAYOUT_TABLES[key]
    p = max(0.0, min(1.0, float(p_leg)))
    ev_mult = 0.0
    for k, mult in table.items():
        prob_k = math.comb(n, k) * (p ** k) * ((1.0 - p) ** (n - k))
        ev_mult += prob_k * mult
    return ev_mult


def breakeven_prob(platform: str, slip_type: str) -> float:
    """Exact per-leg win probability where E[payout] == 1.0."""
    lo, hi = 0.01, 0.99
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if expected_slip_return(mid, platform, slip_type) < 1.0:
            lo = mid
        else:
            hi = mid
    return round(0.5 * (lo + hi), 6)


def dfs_pickem_ev(
    fair_p: float,
    platform: str = "prizepicks",
    slip_type: str = "5_flex",
) -> Dict[str, Any]:
    """Compute exact DFS Pick'em EV%, break-even threshold, edge vs break-even, and quarter-Kelly units."""
    p = max(1e-4, min(1.0 - 1e-4, float(fair_p)))
    be = breakeven_prob(platform, slip_type)
    e_mult = expected_slip_return(p, platform, slip_type)
    ev_pct = (e_mult - 1.0) * 100.0
    edge_vs_be = (p - be) * 100.0

    # Quarter-Kelly sizing bounded to [0.0, 2.0] units for display/risk discipline
    # Using effective net odds b = (1 - be) / be on a single-leg equivalent
    b = (1.0 - be) / max(1e-6, be)
    full_kelly = max(0.0, (p * b - (1.0 - p)) / max(1e-6, b))
    q_kelly_units = min(2.0, round(full_kelly * 0.25 * 20.0, 2))  # 1 unit = 5% bankroll scale

    return {
        "platform": platform.strip().lower(),
        "slip_type": slip_type.strip().lower(),
        "fair_p": round(p, 6),
        "fair_american": prob_to_american(p),
        "breakeven_p": be,
        "expected_return_mult": round(e_mult, 4),
        "ev_pct": round(ev_pct, 2),
        "edge_vs_breakeven_pct": round(edge_vs_be, 2),
        "is_plus_ev": ev_pct > 0.0,
        "quarter_kelly_units": q_kelly_units,
    }


def evaluate_dfs_ev_prop(
    dfs_line: float,
    quotes: Iterable[dict],
    platform: str = "prizepicks",
    slip_type: str = "5_flex",
    method: str = "power",
    model_p_over: Optional[float] = None,
) -> Dict[str, Any]:
    """Full BestBook-style + PropGrader-upgraded DFS EV evaluation for one prop.

    Computes multi-book sharp consensus, picks the higher-EV side, and checks
    whether Prop Grader's bottom-up model confirms the same side (`double_confirmed`).
    """
    cons = sharp_consensus(quotes, target_line=dfs_line, method=method)
    if not cons["available"]:
        return {"available": False, "consensus": cons, "ev": None, "double_confirmed": False}

    if cons["fair_p_over"] >= cons["fair_p_under"]:
        best_side = "over"
        fair_best = cons["fair_p_over"]
    else:
        best_side = "under"
        fair_best = cons["fair_p_under"]

    ev = dfs_pickem_ev(fair_best, platform=platform, slip_type=slip_type)
    double_confirmed = False
    model_best = None
    if model_p_over is not None:
        m_o = float(model_p_over)
        model_best = m_o if best_side == "over" else (1.0 - m_o)
        double_confirmed = bool(ev["is_plus_ev"] and model_best >= ev["breakeven_p"])

    return {
        "available": True,
        "dfs_line": float(dfs_line),
        "best_side": best_side,
        "consensus": cons,
        "ev": ev,
        "model_p_best": round(model_best, 6) if model_best is not None else None,
        "double_confirmed": double_confirmed,
        "devig_version": DEVIG_VERSION,
    }
