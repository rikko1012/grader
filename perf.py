"""Performance model (2026-10-08 rebuild) - ONE implementation shared by training, replay and live grading.

projection = player kills per round (time-weighted, half-life HL days, shrunk toward the pro average by K0 rounds,
             tonight's LAN/online maps blended in by their own sample KE)
             x opponent effect (kills per round his opponents conceded per enemy player, shrunk by KO, vs the average)
             x expected rounds (21.74 per map, measured on the training period)
headshots  = projected kills x the player's shrunk headshots-per-kill (KHS).
Map 1 = one map; Maps 1-2 = two maps. Spread = C * sqrt(projection), C measured on training-period residuals.

Tuned on Sep 2025 - Jun 2026 (HLTV player-map history); team strength (Elo) did not improve projections and is not used.
Inputs are plain lists so the same code runs on the HLTV export (training/replay) and the live HLTV database:
  player_maps: [(day_ordinal, kills, rounds, headshots_or_None, is_lan, hs_ok)]  - maps BEFORE the match day only
  opp_maps:    [(day_ordinal, kills_conceded_by_the_5_opponents, rounds)]
Missing data stays missing: no history -> the shrinkage target alone, and the result says so (data_quality)."""
import math

VERSION = "perf-3"
LIVE_VERSIONS = ("perf-3", "perf-2")              # same projection; the recorders in forecast_feedback/ accept either name
LIVE_VERSIONS_BO3 = ("perf-3-bo3", "perf-2-bo3")
# perf-3 (2026-12-22): settled P1 spread calibration (fit on train_p1.csv n=6,974, verified on holdout_p1.csv n=2,665):
# - hs|12 c 1.264 -> 2.425: holdout log-loss -0.00390 (0.69657 -> 0.69267), ECE 0.0474 -> 0.0120, >=57.7% hit 52.8% -> 66.7%
# - kills|12 c 1.457 -> 3.500: holdout log-loss -0.00847 (0.70381 -> 0.69534), ECE 0.0529 -> 0.0228
# - hs|1 c 1.241 -> 3.500: holdout log-loss -0.00306, ECE 0.1239 -> 0.0491; kills|1 kept at 1.442 (widening hurt holdout)
PARAMS = {"hl": 120.0, "k0": 300.0, "ko": 300.0, "ke": 800.0, "base_r": 21.74132969862184, "k_hs": 25.0,
          "pop": 0.66442, "pop_hs": 0.5106, "prior_m": 0.93}
SPREAD = {("kills", "12"): 3.500, ("kills", "1"): 1.442, ("hs", "12"): 2.425, ("hs", "1"): 3.500,
          ("kills", "123"): 3.500, ("hs", "123"): 2.425}
# The kills spread INSIDE a headshot forecast (hs_pmf averages the headshots over the kills total) is the real one: results
# land 1.45 x sqrt(projection) away. 3.5 there cut the kills distribution at 0, which raised every Maps 1-3 headshot
# projection by about 1 and changed 18 of 158 settled sides (91 -> 83 right, 2026-12-22).
HS_KILLS_SPREAD = {"12": 1.457, "1": 1.442, "123": 1.457}
# perf-2 (2026-10-09 - 2026-12-22): kept for replay and rollback
SPREAD_PERF2 = {("kills", "12"): 1.457, ("kills", "1"): 1.442, ("hs", "12"): 1.264, ("hs", "1"): 1.241,
                ("kills", "123"): 1.457, ("hs", "123"): 1.264}
# perf-1 (G6/G7, live 2026-10-08 22:10Z - 2026-10-09): kept for the logged comparison "perf1_g7" and for rollback
PARAMS_PERF1 = {"hl": 120.0, "k0": 300.0, "ko": 300.0, "ke": 800.0, "base_r": 21.74132969862184, "k_hs": 150.0,
                "pop": 0.66442, "pop_hs": 0.5106}
SPREAD_PERF1 = {("kills", "12"): 1.446, ("kills", "1"): 1.43, ("hs", "12"): 1.262, ("hs", "1"): 1.235,
                ("kills", "123"): 1.446, ("hs", "123"): 1.262}
# the prop's map scope, never the match format: Maps 1-3 = maps 1, 2 and 3 (all three counted in full - guaranteed in a
# BO5, and a BO3 Maps 1-3 pick only grades if map 3 is played: Underdog voids it otherwise). Maps 4-5 never count.
MAPS = {"1": 1, "12": 2, "123": 3}


def _wsum(rows, day, hl, f):
    tot_a = tot_b = 0.0
    for r in rows:
        if r[0] >= day:
            continue                                   # strictly earlier days only
        w = math.exp(-(day - r[0]) / hl)
        a, b = f(r)
        tot_a += w * a; tot_b += w * b
    return tot_a, tot_b


def _c_kills(spread, prop, scope):
    """The kills spread saved with a projection: a headshot line's is the one its distribution is made with."""
    return HS_KILLS_SPREAD[scope] if prop == "hs" and spread is SPREAD else spread[("kills", scope)]


def project(player_maps, opp_maps, lan, day, scope="12", prop="kills", params=PARAMS, spread=None, version=None):
    """Projection for one player in one match (scope "1" or "12"). lan: True / False / None (unknown -> no blend)."""
    p = params
    spread = spread or SPREAD
    if scope not in MAPS:
        raise ValueError(f"perf.project: scope {scope!r} not modelled")
    k, r = _wsum(player_maps, day, p["hl"], lambda x: (x[1], x[2]))
    rate_all = (k + p["k0"] * p["pop"] * p.get("prior_m", 1.0)) / (r + p["k0"])     # prior_m: newcomer prior (perf-2)
    rate = rate_all
    env_rounds = 0.0
    if lan is not None:
        # Unknown environment contributes to the overall rate, never to the online-only sample.
        ke_, re_ = _wsum([x for x in player_maps if x[4] is not None and bool(x[4]) == bool(lan)], day, p["hl"], lambda x: (x[1], x[2]))
        rate = (ke_ + p["ke"] * rate_all) / (re_ + p["ke"])
        env_rounds = re_
    ck, cr = _wsum(opp_maps, day, p["hl"], lambda x: (x[1], x[2]))
    opp = ((ck + p["ko"] * p["pop"] * 5) / (cr * 5 + p["ko"] * 5)) / p["pop"]
    hk, hkk = _wsum([x for x in player_maps if x[3] is not None and x[5]], day, p["hl"], lambda x: (x[3], x[1]))
    hsr = (hk + p["k_hs"] * p["pop_hs"]) / (hkk + p["k_hs"])
    lam_k = rate * opp * p["base_r"] * MAPS[scope]
    lam = lam_k * hsr if prop == "hs" else lam_k
    return {"version": version or VERSION, "lambda": lam, "lambda_kills": lam_k, "rate": rate, "rate_all_envs": rate_all, "opp_factor": opp,
            "hs_per_kill": hsr, "rounds_per_map": p["base_r"], "maps": MAPS[scope], "sd": spread[(prop, scope)] * math.sqrt(max(lam, 1.0)),
            "spread_c": spread[(prop, scope)], "spread_c_kills": _c_kills(spread, prop, scope), "history_rounds_weighted": r, "env_rounds_weighted": env_rounds, "opp_rounds_weighted": cr,
            "data_quality": "no history - pro average only" if r <= 0 else ("thin history" if r < 150 else "ok")}


def _phi(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def probs(lam, sd, line):
    """Unconditional (over, under, push) with the line's real cut (x.5: at the line; whole: line +-0.5, push between)."""
    up, dn = (math.floor(line) + 0.5,) * 2 if line != int(line) else (line + 0.5, line - 0.5)   # see grader._cuts
    po, pu = 1 - _phi((up - lam) / sd), _phi((dn - lam) / sd)
    return po, pu, max(0.0, 1 - po - pu)


# ---- perf-2 CANDIDATE (frozen 2026-10-08, comparison only until confirmed on matches from Oct 9 on):
# headshots | kills ~ BetaBinomial(kills, mean = his shrunk HS/kill, concentration HS_KAPPA), kills ~ the perf-1 kills
# distribution (discretised normal) - HS probabilities average over every possible kill total; HS <= kills by construction.
# HS_KAPPA chosen on TRAIN only (mean log-likelihood of the actual HS total, 1,500 series): 100.
HS_KAPPA = 100.0


def kills_c(pf, scope):
    """The kills spread of the model that produced projection pf (perf-1 inputs logged before 2026-10-09 carry none)."""
    if pf.get("spread_c_kills"):
        return float(pf["spread_c_kills"])
    if str(pf.get("version") or "").startswith("perf-1"):
        return SPREAD_PERF1[("kills", scope)]
    return HS_KILLS_SPREAD[scope]                     # read by the headshot distributions only


def kills_pmf(lam_kills, scope, c=None):
    """Kills as a whole number: the perf-1 normal (mean lam, sd C*sqrt(lam)) discretised to integers and CONDITIONED on
    kills >= 0 (the mass below zero is removed by renormalising, not piled onto 0). Upper tail kept to lam + 8 sd
    (beyond it < 1e-9 remains). Sums to exactly 1."""
    c = c or SPREAD[("kills", scope)]                 # c: the kills spread of the model that made lam_kills
    sd = c * math.sqrt(max(lam_kills, 1.0))
    raw = {}
    for k in range(0, int(lam_kills + 8 * sd) + 2):
        pk = _phi((k + 0.5 - lam_kills) / sd) - _phi((k - 0.5 - lam_kills) / sd)
        if pk > 0:
            raw[k] = pk
    tot = sum(raw.values())
    return {k: v / tot for k, v in raw.items()}


def hs_pmf(lam_kills, scope, hs_per_kill, kappa=HS_KAPPA, c=None):
    """Headshots: for each kill total k (kills_pmf), HS | k ~ BetaBinomial(k, a, b) with mean hs_per_kill and
    concentration kappa - so HS <= kills always and every kill total is averaged over. Sums to exactly 1."""
    from math import lgamma, exp
    c = c or HS_KILLS_SPREAD[scope]
    hs_per_kill = min(max(hs_per_kill, 1e-6), 1 - 1e-6)   # 2026-10-13 audit: exactly 0 or 1 = lgamma(0), a math domain error
    a, b = hs_per_kill * kappa, (1 - hs_per_kill) * kappa
    out = {}
    for k, pk in kills_pmf(lam_kills, scope, c).items():
        base = lgamma(a + b) - lgamma(a) - lgamma(b) - lgamma(k + a + b)
        terms = [exp(lgamma(k + 1) - lgamma(y + 1) - lgamma(k - y + 1) + lgamma(y + a) + lgamma(k - y + b) + base) for y in range(k + 1)]
        tk = sum(terms)                                  # 1 up to rounding - renormalised so each k contributes exactly pk
        for y, t in enumerate(terms):
            out[y] = out.get(y, 0.0) + pk * t / tk
    return out


def hs_probs(lam_kills, scope, hs_per_kill, line, kappa=HS_KAPPA, c=None):
    """(over, under, push) for a headshot line (HS | kills beta-binomial, averaged over kills)."""
    pmf = hs_pmf(lam_kills, scope, hs_per_kill, kappa, c)
    o = sum(v for y, v in pmf.items() if y > line); u = sum(v for y, v in pmf.items() if y < line)
    return o, u, sum(v for y, v in pmf.items() if y == line)            # exactly 0 on x.5 lines (no integer equals it)
