"""T4.2: Market-bias measurement by source.

Exchange midpoints (Kalshi, Polymarket, etc.) and sharp books may lean slightly
Over. Rather than folding bias silently into projections, this module logs
(source, side, midpoint), computes per-source bias on settled forecasts, flags
any source with unmeasured bias (sample < min_n), and emits a bias table for the
daily report.

Flag-gated behind SPORTS_MARKET_BIAS_LOG=1 (default OFF).
"""
from __future__ import annotations

import os
from collections import defaultdict
from typing import Dict, Iterable, List, Optional

BIAS_VERSION = "mbias-1"
_ON = ("1", "true", "yes", "on")


def enabled() -> bool:
    return os.environ.get("SPORTS_MARKET_BIAS_LOG", "").strip().lower() in _ON


def compute_source_bias(
    rows: Iterable[dict],
    known_sources: Optional[Iterable[str]] = None,
    min_n: int = 20,
) -> Dict[str, dict]:
    """Compute per-source market bias from settled forecast rows.

    Each row may provide:
      - source: str (e.g. 'kalshi', 'polymarket', 'pinnacle', 'fanduel')
      - side: 'over' | 'under'
      - midpoint: float in (0, 1) — market implied probability of `side`
      - outcome: 'over' | 'under' | 'push' | None (pending)

    Returns dict keyed by source with:
      - n_settled: int (non-push settled rows)
      - mean_midpoint_over: float | None
      - observed_over_rate: float | None
      - over_bias: float | None  (mean_midpoint_over - observed_over_rate; positive = market leans Over)
      - by_side: {'over': {...}, 'under': {...}}
      - measured: bool  (True iff n_settled >= min_n)
      - flag: 'ok' | 'unmeasured_bias' | 'over_lean' | 'under_lean'
      - bias_version: BIAS_VERSION
    """
    buckets: Dict[str, List[dict]] = defaultdict(list)
    all_sources = set(known_sources or ())

    for r in rows:
        src = str(r.get("source") or r.get("sharp_source") or "unknown").strip().lower()
        all_sources.add(src)
        outcome = r.get("outcome")
        if outcome not in ("over", "under"):
            continue
        side = str(r.get("side") or "over").strip().lower()
        mid = r.get("midpoint")
        if not src or side not in ("over", "under") or type(mid) not in (int, float):
            continue
        mid_f = float(mid)
        if not (0.0 < mid_f < 1.0):
            continue
        p_over_mid = mid_f if side == "over" else (1.0 - mid_f)
        buckets[src].append({
            "side": side,
            "midpoint": mid_f,
            "p_over_mid": p_over_mid,
            "actual_over": 1.0 if outcome == "over" else 0.0,
            "hit": 1.0 if outcome == side else 0.0,
        })

    table: Dict[str, dict] = {}
    for src in sorted(all_sources):
        items = buckets.get(src, [])
        n = len(items)
        if n < min_n:
            table[src] = {
                "source": src,
                "n_settled": n,
                "mean_midpoint_over": round(sum(x["p_over_mid"] for x in items) / n, 4) if n else None,
                "observed_over_rate": round(sum(x["actual_over"] for x in items) / n, 4) if n else None,
                "over_bias": None,
                "by_side": _side_summary(items),
                "measured": False,
                "flag": "unmeasured_bias",
                "bias_version": BIAS_VERSION,
            }
            continue

        mean_mid_over = sum(x["p_over_mid"] for x in items) / n
        obs_over = sum(x["actual_over"] for x in items) / n
        over_bias = mean_mid_over - obs_over
        if over_bias > 0.02:
            flag = "over_lean"
        elif over_bias < -0.02:
            flag = "under_lean"
        else:
            flag = "ok"

        table[src] = {
            "source": src,
            "n_settled": n,
            "mean_midpoint_over": round(mean_mid_over, 4),
            "observed_over_rate": round(obs_over, 4),
            "over_bias": round(over_bias, 4),
            "by_side": _side_summary(items),
            "measured": True,
            "flag": flag,
            "bias_version": BIAS_VERSION,
        }
    return table


def _side_summary(items: List[dict]) -> Dict[str, dict]:
    out = {}
    for side in ("over", "under"):
        sub = [x for x in items if x["side"] == side]
        if not sub:
            out[side] = {"n": 0, "mean_midpoint": None, "hit_rate": None, "bias": None}
            continue
        m = sum(x["midpoint"] for x in sub) / len(sub)
        h = sum(x["hit"] for x in sub) / len(sub)
        out[side] = {
            "n": len(sub),
            "mean_midpoint": round(m, 4),
            "hit_rate": round(h, 4),
            "bias": round(m - h, 4),
        }
    return out
