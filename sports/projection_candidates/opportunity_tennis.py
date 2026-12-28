"""Pregame tennis simulation with explicit service-count and game-count cohorts.

The original model conditions on a verified surface. The separately registered
all-court comparison uses complete point counts within the same tour regardless
of court metadata. That comparison never uses the game-count approximation.
"""
from __future__ import annotations

from collections import Counter
import math

from forecast_feedback import opportunity as op
from ..expansion_formats import context, tour_rule

ALL_REGISTERED = "2026-12-14T20:04:18Z"
ALL_PROTOCOL = "2dff662f988ec62af6eaa675b936d6e5a7c7ee6a0d44dacdcded9f84f27072a8"
ALL_LABEL = "all_courts"
DRAWS = 2048
SERVICE = ("service_points", "service_points_won", "return_points", "return_points_won")
GAME = ("games_played", "games_won", "breakpoints_won", "tie_breakers_played")


def _point(hold):
    """Invert the standard advantage-game hold function, including repeated deuce."""
    lo, hi = 0., 1.
    for _ in range(40):
        p = (hi + lo) / 2
        q = 1 - p
        h = p**4 * (1 + 4*q + 10*q*q) + 20*p**3*q**3 * p*p/(p*p + q*q)
        if h < hold:
            lo = p
        else:
            hi = p
    return (lo + hi) / 2


def _rules(comp, match, cutoff):
    from .tennis import Rules
    if (comp not in {"atp", "wta", "wta125", "atp_challenger"}
            or "next gen" in str(match.get("name", "")).lower()
            or str(match.get("start", ""))[:4] != "2026"
            or match.get("set_scores") or match.get("status") != "scheduled"):
        return None
    rule = tour_rule(comp, match) or {}
    ct = context(comp, match)
    fmt = ct.get("best_of") or rule.get("best_of")
    recorded = match.get("format_known_at") or ct.get("format_known_at") or rule.get("known_at")
    if not recorded or op.ts(recorded) > cutoff:
        return None
    major = match.get("major")
    if major is True and comp in {"atp", "wta"}:
        # Require explicit confirmation for best of five. A qualifier or exhibition
        # cannot be assigned the main draw format solely from a tour identifier.
        if (comp == "atp" and fmt == 5 and match.get("best_of") == 5) or (comp == "wta" and fmt == 3):
            return Rules(fmt, 6, 7, 6, 10)
    if fmt == 3 and (major is False or comp in {"atp_challenger", "wta125"}):
        return Rules(3, 6, 7, 6, 7)
    return None


def _court(match, cutoff):
    surface = str(match.get("surface") or "").strip().title()
    if (surface in ("Hard", "Clay", "Grass", "Carpet") and match.get("surface_known_at")
            and op.ts(match["surface_known_at"]) <= cutoff and match.get("surface_source")):
        return surface
    return None


def _stats(player, load, columns, surface, catalog, cutoff, event):
    from ..model import tennis_bridge
    strict = tennis_bridge.enabled()
    ledger = {}
    for stat in columns:
        data = load(player, stat, "full_game")
        keys = Counter(r["event_id"] for r in data)
        for r in data:
            e = r["event_id"]
            if strict and not tennis_bridge.count_source(r):
                continue
            val = r.get("value")
            if (e == event or keys[e] != 1 or not r.get("source") or not op.number(val) or val < 0
                    or int(val) != val or not op.ts(r["date"]) < op.ts(r["known_at"]) <= cutoff
                    or cutoff - op.ts(r["date"]) > 365*86400
                    or (surface != ALL_LABEL and _court(catalog.get(e, {}), cutoff) != surface)):
                continue
            ledger.setdefault((e, r["date"], r["source"]), {})[stat] = int(val)
    return ledger


def _summary(player, load, surface, catalog, cutoff, event, level):
    cols = SERVICE if level == "points" else GAME
    ledger = _stats(player, load, cols + ("aces", "double_faults"), surface, catalog, cutoff, event)
    sample = []
    for key, row in ledger.items():
        if not all(k in row for k in cols):
            continue
        if level == "points":
            n, s, r, w = [row[k] for k in cols]
        else:
            games, wins, breaks, tbs = [row[k] for k in cols]
            # Odd total: the first server played an extra game. If unknown,
            # neither side has a verified denominator. Tiebreaks are not holds.
            if tbs or games % 2:
                continue
            r = n = games // 2
            s, w = wins - breaks, breaks
        if not 0 <= s <= n or not 0 <= w <= r or min(n, r) <= 0:
            continue
        if level == "points" and (row.get("aces", 0) > s or row.get("double_faults", 0) > n-s):
            continue
        sample.append((key, n, s, r, w, row))
    if len(sample) < 2:
        return None
    a, b, c, d = (sum(row[i] for row in sample) for i in range(1, 5))
    freq = {}
    for k in ("aces", "double_faults"):
        observed = [row for row in sample if k in row[-1]]
        if len(observed) >= 2:
            freq[k] = sum(row[-1][k] for row in observed)/sum(row[1] for row in observed)
    return dict(matches=len(sample), serve=(b+.5)/(a+1), returned=(d+.5)/(c+1),
                n=a, r=c, freq=freq, digest=op.digest(sorted(sample)))


def _rate(own, opp, level):
    from .tennis import Rates
    # Independent samples. The opponent contributes points lost on return,
    # never points won on serve. Both rates are bounded by a half-count prior.
    p = (own["serve"] * own["n"] + (1 - opp["returned"]) * opp["r"]) / (own["n"] + opp["r"])
    if level == "holds":
        p = _point(p)
    # Aces and faults are annotations on point outcomes in tennis.simulate;
    # unknown annotation rates can't change games, sets, or service points.
    ace, df = 0., 0.
    if level == "points":
        ace = own["freq"].get("aces", 0.) / own["serve"] * p
        df = own["freq"].get("double_faults", 0.) / (1 - own["serve"]) * (1 - p)
    return Rates(p, min(p, ace), min(1-p, df))


def simulate(f, match, catalog, load, cutoff, *, all_courts=False):
    from . import tennis
    ident = f["identity"]
    people = sorted(p["id"] for p in match.get("participants", []) if p.get("id"))
    if (len(people) != 2 or people[0] == people[1] or ident["player_id"] not in people
            or f.get("doubles_model") or match.get("doubles")):
        return op.skip("unverified_singles_pair")
    rules = _rules(ident["competition"], match, cutoff)
    if rules is None:
        return op.skip("unverified_singles_format")
    if all_courts and (cutoff < op.ts(ALL_REGISTERED) or match.get("event_id") != ident["event_id"]
                       or match.get("competition") != ident["competition"]
                       or len(match.get("participants", [])) != 2 or match.get("is_double")
                       or op.ts(match["start"]) <= cutoff):
        return op.skip("unverified_all_courts")
    surface = ALL_LABEL if all_courts else _court(match, cutoff)
    if not surface:
        return op.skip("unverified_surface")
    levels = ("points",) if all_courts else ("points", "holds")
    for level in levels:
        cohort = [_summary(p, load, surface, catalog, cutoff, ident["event_id"], level) for p in people]
        if all(cohort):
            break
    else:
        return op.skip("incomplete_serve_and_return_counts", surface=surface)
    rates = [_rate(cohort[i], cohort[1-i], level) for i in (0, 1)]
    seed = int(op.digest([ident["competition"], ident["event_id"], people, surface])[:8], 16)
    paths = tennis.simulate(*rates, rules, draws=DRAWS, seed=seed, capture_sets=True)
    return dict(people=people, level=level, samples=paths, history=cohort, rates=rates,
                surface=surface, fmt=rules.best_of, seed=seed)


def projection(f, sim, *, distribution=None):
    if "missing" in sim:
        return sim
    selected = sim["people"].index(f["identity"]["player_id"])
    key = {"tie_breakers_played": "tiebreaks_played"}.get(f["stat"], f["stat"])
    if f["scope"] == "set1" and key in {"games_won", "games_played"}:
        key = "set1:" + key
    elif f["scope"] != "full_game":
        return op.skip("outside_match_scope")
    own = sim["history"][selected]
    level = sim["level"]
    if key not in sim["samples"]:
        return op.skip("no_simulated_market")
    if key in ("aces", "double_faults") and key not in own["freq"]:
        return op.skip("missing_observed_" + key)
    if level == "holds" and key in ("aces", "double_faults"):
        # Historical numerator and denominator excluded tiebreaks. Do not
        # multiply those rates by workload that can include tiebreak aces.
        return op.skip("no_point_exposure_" + key)
    y = sim["samples"][key][:, selected]
    if distribution is not None:
        distribution["ys"] = y
    proof = dict(scope_protocol=ALL_PROTOCOL, conditions="all observed surfaces") if (
        sim["surface"] == ALL_LABEL) else {}
    from ..model import tennis_bridge
    if tennis_bridge.enabled():
        proof["astra"] = tennis_bridge.from_simulation(sim, key, f.get("line"), selected)
    return op.estimate(float(y.mean()), **proof, sampling_se=round(float(y.std())/math.sqrt(DRAWS), 5),
                       basis=level, surface=sim["surface"], best_of=sim["fmt"], draws=DRAWS,
                       own_serve=round(sim["rates"][selected].serve_point_win, 5),
                       other_serve=round(sim["rates"][1-selected].serve_point_win, 5),
                       service_games=round(float(sim["samples"]["service_games"][:, selected].mean()), 4),
                       expected_tiebreaks=round(float(sim["samples"]["tiebreaks_played"][:, selected].mean()), 4),
                       own_matches=own["matches"], other_matches=sim["history"][1-selected]["matches"],
                       opponent=sim["people"][1-selected], seed=sim["seed"], history_hash=op.digest(sim["history"]))
