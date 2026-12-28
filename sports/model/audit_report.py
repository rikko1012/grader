"""T1.2 + T7.5 + T8.1 + T8.5: Separated projection-error vs probability/payout daily reports
(split by Over/Under side, pushes excluded from hit-rate denominators) and NBA/sport stat coverage matrix.
"""
from __future__ import annotations

import math
from collections import defaultdict


def _finite(v):
    return type(v) in (int, float) and -math.inf < v < math.inf


def _prob(v):
    return _finite(v) and 0 < v < 1


def reliability_bands(rows, *, rounded=True) -> list[dict]:
    """10-point reliability buckets on decided rows. Gates use unrounded gaps."""
    buckets = defaultdict(list)
    for r in rows:
        if r.get("outcome") not in ("win", "loss"):
            continue
        p = r.get("stated_chance")
        if not _prob(p):
            continue
        pct = p * 100.0
        lo = int(min(90, (pct // 10) * 10))
        buckets[f"{lo}-{lo + 10}"].append((float(p), 1.0 if r["outcome"] == "win" else 0.0))
    out = []
    for lo in range(0, 100, 10):
        key = f"{lo}-{lo + 10}"
        pts = buckets.get(key, [])
        if not pts:
            continue
        stated = math.fsum(p for p, _ in pts) / len(pts)
        obs = sum(y for _, y in pts) / len(pts)
        out.append({
            "band": key,
            "n": len(pts),
            "stated": round(stated, 4),
            "observed": round(obs, 4),
            "gap": round(abs(stated - obs), 4) if rounded else abs(stated - obs),
        })
    return out


def _log_loss(p: float, y: float) -> float:
    p = max(1e-6, min(1.0 - 1e-6, float(p)))
    return -(y * math.log(p) + (1.0 - y) * math.log(1.0 - p))


def _payout_block(rows, *, model_version: str, calibration_version: str) -> dict:
    wins = sum(1 for r in rows if r.get("outcome") == "win")
    losses = sum(1 for r in rows if r.get("outcome") == "loss")
    pushes = sum(1 for r in rows if r.get("outcome") == "push")
    decided = wins + losses
    units = sum(r["units_pnl"] for r in rows if _finite(r.get("units_pnl")))
    dec_rows = [r for r in rows if r.get("outcome") in ("win", "loss") and _prob(r.get("stated_chance"))]
    stated_mean = round(sum(float(r["stated_chance"]) for r in dec_rows) / len(dec_rows), 4) if dec_rows else None
    obs_mean = round(wins / decided, 4) if decided else None
    bands = reliability_bands(rows)
    max_gap = max((b["gap"] for b in bands), default=None)
    return {
        "model_version": model_version,
        "calibration_version": calibration_version,
        "wins": wins,
        "losses": losses,
        "pushes": pushes,
        "decided": decided,
        "hit_rate": obs_mean,
        "stated_mean": stated_mean,
        "units": round(units, 4),
        "max_band_gap": max_gap,
        "reliability_bands": bands,
    }


def build_daily_report(rows) -> dict:
    """Build cleanly separated projection_error and probability_payout blocks per market, model and calibration version.

    - Forecasts with no settled outcome (`outcome` is None / "pending") are excluded from BOTH error blocks
      and counted strictly in `n_pending`.
    - `probability_payout` includes overall + explicit `by_side` (`over` / `under`) blocks (T7.5).
    - Every block carries non-null `model_version` and `calibration_version`.
    """
    grouped = defaultdict(list)
    for r in rows:
        grouped[(str(r.get("sport") or "unknown"), str(r.get("stat") or "unknown"),
                 str(r.get("model_version") or "unknown"), str(r.get("calibration_version") or "unknown"),
                 str(r.get("config_hash") or "unknown"))].append(r)

    proj_blocks = []
    pay_blocks = []
    for (sport, stat, mv, cv, cfg), items in sorted(grouped.items()):
        pending = [r for r in items if r.get("outcome") in (None, "", "pending")]
        settled = [r for r in items if r.get("outcome") in ("win", "loss", "push")]

        # (a) Projection error block: MAE, CRPS, log-loss on settled forecasts only
        maes = [abs(float(r["projection"]) - float(r["actual"]))
                for r in settled if _finite(r.get("projection")) and _finite(r.get("actual"))]
        crps_vals = [float(r["crps"]) for r in settled if _finite(r.get("crps")) and r["crps"] >= 0]
        ll_vals = [_log_loss(r["stated_chance"], 1.0 if r["outcome"] == "win" else 0.0)
                   for r in settled if r.get("outcome") in ("win", "loss") and _prob(r.get("stated_chance"))]
        proj_blocks.append({
            "sport": sport,
            "stat": stat,
            "config_hash": cfg,
            "model_version": mv,
            "calibration_version": cv,
            "n_settled": len(settled),
            "n_pending": len(pending),
            "mae": round(sum(maes) / len(maes), 4) if maes else None,
            "crps": round(sum(crps_vals) / len(crps_vals), 4) if crps_vals else None,
            "log_loss": round(sum(ll_vals) / len(ll_vals), 4) if ll_vals else None,
        })

        # (b) Probability / payout block: overall + split by Over and Under
        overall = _payout_block(settled, model_version=mv, calibration_version=cv)
        by_side = {}
        for sd in ("over", "under"):
            s_rows = [r for r in settled if str(r.get("side") or "").lower() == sd]
            if s_rows:
                by_side[sd] = _payout_block(s_rows, model_version=mv, calibration_version=cv)
        pay_blocks.append({
            "sport": sport,
            "stat": stat,
            "config_hash": cfg,
            "n_pending": len(pending),
            **overall,
            "by_side": by_side,
        })

    return {
        "projection_error": proj_blocks,
        "probability_payout": pay_blocks,
    }


def stat_coverage_matrix(records, *, series_map: dict | None = None, refresh_map: dict | None = None) -> list[dict]:
    """T8.1 + T8.5: Per-(sport, stat) coverage breakdown exposing sharp-backed vs baseline-only vs lettered rows."""
    series_map = series_map or {}
    refresh_map = refresh_map or {}
    buckets = defaultdict(lambda: {
        "listed": 0, "projected": 0, "no_projection": 0,
        "sharp_backed": 0, "baseline_only": 0, "lettered": 0, "sources": set(),
    })
    for r in records:
        sport = str(r.get("sport") or "").lower()
        mk = r.get("market") or {}
        stat = str(mk.get("stat") or r.get("stat") or "").lower()
        sc = r.get("scout") or {}
        offer = r.get("offer") or {}
        b = buckets[(sport, stat)]
        b["listed"] += 1
        src = str(offer.get("platform") or r.get("source") or "unknown")
        b["sources"].add(src)
        has_proj = _finite(sc.get("projection"))
        if has_proj:
            b["projected"] += 1
        else:
            b["no_projection"] += 1
        if r.get("market_chance") is not None or sc.get("sharp_backed") is True:
            b["sharp_backed"] += 1
        else:
            b["baseline_only"] += 1
        if sc.get("grade") and sc.get("grade") != "Lean":
            b["lettered"] += 1

    out = []
    for (sport, stat), b in sorted(buckets.items()):
        out.append({
            "sport": sport,
            "stat": stat,
            "sources": sorted(b["sources"]),
            "series_or_market": series_map.get((sport, stat)) or series_map.get(stat),
            "last_refresh": refresh_map.get((sport, stat)) or refresh_map.get(stat),
            "listed": b["listed"],
            "projected": b["projected"],
            "no_projection": b["no_projection"],
            "sharp_backed": b["sharp_backed"],
            "baseline_only": b["baseline_only"],
            "lettered": b["lettered"],
        })
    return out
