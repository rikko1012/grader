"""cr-1 candidate (frozen spec, CS2 model track 2026-12-03) - shared by s3_dev.py (development) and score_holdout.py.

Projection first, chance second:
  d = +1 if the player's team is ranked and (the opponent is unranked or own rank < opp rank)
      -1 if the opponent is ranked and (own team unranked or opp rank < own rank)
       0 otherwise (both unranked, equal, a team id or the snapshot missing)
  ranks = the latest stored HLTV team_rankings snapshot dated strictly before the match day (UTC); absent = unranked
  lam' = lam x (1 + B x d)  ONLY on rows whose live projection source is perf-2 (Map 1, Maps 1-3, cm-2-ineligible
         Maps 1-2); every other row unchanged. For HS the same multiplier applies (HS = kills x HS-per-kill).
  B fitted on the fit window: OLS e = a + b d with e = clip(actual / lam - 1, -1, 2); only b x d is applied.
  chance: kills = live perf-2 discretised normal, sd = SPREAD[(kills, scope)] x sqrt(lam'); HS = perf.hs_probs with
          lam_kills' = lam_kills x (1 + B d) and the live HS-per-kill. No recalibration.
  side: the live side, flipped only when lam and lam' sit on opposite sides of the line (lam' on the line keeps it).
PLACEBO (registered with it): same magnitude, direction s = +/-1 from sha256 of "cr1-placebo|<event>|<team>" (byte 0
even -> +1): lam_p = lam x (1 + B x s x |d|)."""
import hashlib
import math
import sys

sys.path.insert(0, "C:/Users/tikic/cs2_scout_ops/logs/model_1203/cs2")
import perf_frozen_86ed0d9b as perf  # noqa: E402  (byte copy of the live perf.py at 86ed0d9b: SPREAD, probs, hs_probs)

VERSION = "cr-1/2026-12-03"
ROUTE = "perf-2"


def direction(own_rank, opp_rank, have_ids=True, have_snapshot=True):
    if not have_ids or not have_snapshot:
        return 0
    if own_rank is not None and (opp_rank is None or own_rank < opp_rank):
        return 1
    if opp_rank is not None and (own_rank is None or opp_rank < own_rank):
        return -1
    return 0


def fit_b(rows):
    """rows: dicts with lam, actual, d. OLS e = a + b d (level a never applied)."""
    xs, es = [], []
    for r in rows:
        if r["lam"] and r["lam"] > 0:
            xs.append(r["d"]); es.append(min(max(r["actual"] / r["lam"] - 1, -1.0), 2.0))
    n = len(xs); mx = sum(xs) / n; me = sum(es) / n
    sxx = sum((x - mx) ** 2 for x in xs); sxe = sum((x - mx) * (e - me) for x, e in zip(xs, es))
    return sxe / sxx, me - (sxe / sxx) * mx, n


def placebo_sign(event, team):
    return 1 if hashlib.sha256(f"cr1-placebo|{event}|{team}".encode()).digest()[0] % 2 == 0 else -1


def side_after(live_side, lam, lam2, line):
    """The live side, flipped only when lam and lam2 sit on opposite sides of the line (lam2 exactly on it keeps live)."""
    lam, lam2, line = float(lam), float(lam2), float(line)
    s1 = (lam > line) - (lam < line)
    s2 = (lam2 > line) - (lam2 < line)
    if s2 != 0 and s1 != s2:
        return "over" if s2 > 0 else "under"
    return live_side


def p_over(stat, scope, lam, line, lam_kills=None, hs_per_kill=None):
    """Push-free Over chance from the live perf-2 distribution (None when an HS row lacks its kills projection)."""
    if stat == "kills":
        sd = perf.SPREAD[("kills", scope)] * math.sqrt(max(lam, 1.0))
        po, pu, _ = perf.probs(lam, sd, line)
    else:
        if not lam_kills or not hs_per_kill:
            return None
        po, pu, _ = perf.hs_probs(lam_kills, scope, hs_per_kill, line, c=perf.SPREAD[("kills", scope)])
    return po / (po + pu) if po + pu > 0 else None
