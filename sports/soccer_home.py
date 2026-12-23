"""soccer-home-1: home and away in the soccer shots projection.

    projection' = projection x exp(c / 2) for a home player, x exp(-c / 2) for an away player

The count model (expansion_forecasts.fit) reads the player's past games and nothing about today's match, so it printed one number for
home and away. The projection moves; the model's own spread stays; chance, 80% range and side are read from that one distribution, so
they cannot disagree with each other. c is a Poisson fit of the result on the projection over 95,624 player matches in 10 competitions
before 2026-11-21. Scores: MODEL_VERSIONS.md, 2026-12-22 soccer-home-1 (working files cs2_scout_ops/logs/soccer_cal_1222).

Only what was scored is touched: full-match shots lines at PrizePicks / Underdog that settle on 90 minutes, 5+ past games, the plain
count model, in the ten competitions of the fit (national teams often play on neutral ground, where "home" is only a name). These keep
the model's numbers: a player whose club is not exactly one of the offer's two; a line at 85% or more before or after the change (so
this step never makes or lifts an expansion-reliability-1 hold); and a line whose better side would newly sit across the line from its
new projection (move(rule=False) lifts that rule; what it costs is in MODEL_VERSIONS.md). That rule reads the line, not the sides an
app offers, so the same line prints the same numbers at both apps.

Which stats, by one rule: on all its settled lines together (standard, Underdog Over-only, alternates) both the sides won and the share
of letters won must go up. Shots 320/543 -> 373/615 letters: in. Shots on target 99/169 -> 120/205 (58.6% -> 58.5%) and clearances
77/140 -> 78/143: out. px-1 already corrects passes, saves, tackles and dribbles.

SOCCER_HOME_SIDE=1 turns it on (scout_flags sets it on the sports service); anything else returns the forecast untouched.
"""
import math
import os

from offer_contracts.expansion_reliability import EXTREME

VERSION = "soccer-home-1"
MARK = "home_side"                                  # payload key: the side, the factor and the model's numbers before the change
C = {"shots": 0.204}
COMPETITIONS = frozenset(("aus.1", "bra.1", "eng.1", "esp.1", "fra.1", "ger.1", "ita.1", "mex.1", "uefa.champions", "usa.1"))   # of the fit
HOME_AT = {"underdog": 0, "prizepicks": 1}          # the home club in offer["teams"] (expansion_offers reads each app's own home field)
MODEL = "overdispersed-count-predictive"
MIN_GAMES = 5
SAME = 1e-9


def enabled():
    return os.environ.get("SOCCER_HOME_SIDE", "").strip().lower() in ("1", "true", "yes", "on")


def side_of(offer):
    """'home' / 'away' for the player's club, or None when the offer does not name it as exactly one of its two teams."""
    from .expansion_history import _team_sets
    try:
        found = _team_sets(offer) if offer.get("platform") in HOME_AT else None
    except (TypeError, ValueError, AttributeError, LookupError):
        return None                                  # a club field of the wrong type names no side; it never stops the run
    if not found:
        return None
    sets, own = found
    at = [i for i, names in enumerate(sets) if own & names]
    if len(at) != 1:
        return None
    return "home" if at[0] == HOME_AT[offer["platform"]] else "away"


def factor(stat, side):
    return math.exp(C[stat] / 2 if side == "home" else -C[stat] / 2)


def spread(values):
    """(mean, alpha) of the count model on these past games: expansion_forecasts.fit's own two lines."""
    n = len(values)
    avg = sum(values) / n
    mu = (sum(values) + .5) / n
    variance = sum((v - avg) ** 2 for v in values) / (n - 1)
    return mu, max(1 / (sum(values) + .5), (variance - mu) / (mu * mu))


def read(mu, alpha, line):
    """The count model's chances, projection and 80% range at this mean, or None when its tail does not close."""
    shape = 1 / alpha
    prob = shape / (shape + mu)
    mass, cumulative = [], 0.0
    for k in range(4096):
        pk = math.exp(math.lgamma(k + shape) - math.lgamma(shape) - math.lgamma(k + 1)
                      + shape * math.log(prob) + k * math.log1p(-prob))
        mass.append(pk)
        cumulative += pk
        if k > mu and cumulative > 1 - 1e-10:
            break
    total = sum(mass)
    if total < 1 - 1e-6:
        return None
    mass = [p / total for p in mass]
    cumulative, quantiles = 0, []
    for k, p in enumerate(mass):
        cumulative += p
        if not quantiles and cumulative >= .1:
            quantiles.append(k)
        if len(quantiles) == 1 and cumulative >= .9:
            quantiles.append(k)
            break
    return {"projection": sum(k * p for k, p in enumerate(mass)), "range80": quantiles,
            "p_over": sum(p for k, p in enumerate(mass) if k > line), "p_under": sum(p for k, p in enumerate(mass) if k < line),
            "p_push": sum(p for k, p in enumerate(mass) if k == line)}


def _favoured(r):
    live = 1 - r["p_push"]
    over = r["p_over"] / live
    return ("over", over) if over >= r["p_under"] / live else ("under", 1 - over)


def across(r, line):
    """0: the projection is not across the line from the favoured side. 2: it is, also as printed (one decimal). 1: only behind the rounding."""
    under = _favoured(r)[0] == "under"
    return sum(p > line if under else p < line for p in (r["projection"], round(r["projection"], 1)))


def move(before, mu, alpha, line, stat, side, rule=True):
    """The model's numbers `before` with the side in the projection, or None when this line keeps them."""
    if before["p_push"] >= 1 - SAME or _favoured(before)[1] >= EXTREME:
        return None
    after = read(mu * factor(stat, side), alpha, line)
    if after is None or after["p_push"] >= 1 - SAME or _favoured(after)[1] >= EXTREME:
        return None
    if rule and across(after, line) > across(before, line):
        return None
    return after


def tested(offer, fitted, facts):
    """The scored lines only. A knockout line that settles with extra time has the same distribution name while expansion_scope's
    ET_SHARE is 0, so it is left out by its settlement scope."""
    return (offer["sport"] == "soccer" and offer["stat"] in C and offer["scope"] == "full_game" and offer.get("platform") in HOME_AT
            and fitted.get("distribution") == MODEL and fitted["sample"] >= MIN_GAMES
            and fitted.get("settlement_scope") != "regulation_plus_extra_time"
            and not fitted.get("component_model") and not fitted.get("thin_model")
            and facts["identity"]["competition"] in COMPETITIONS)


def apply(fitted, offer, facts):
    """`fitted` (expansion_forecasts.fit's result) with home / away in its projection, or `fitted` itself."""
    if not enabled() or not tested(offer, fitted, facts):
        return fitted
    side = side_of(offer)
    if side is None:
        return fitted
    mu, alpha = spread([g["value"] for g in fitted["inputs"]])
    before = read(mu, alpha, offer["line"])
    if before is None or any(abs(before[k] - fitted[k]) > SAME for k in ("projection", "p_over", "p_under", "p_push")):
        return fitted                                # not the model these factors were fitted on: leave its numbers alone
    after = move(before, mu, alpha, offer["line"], offer["stat"], side)
    if after is None:
        return fitted
    return {**fitted, **after, MARK: {"version": VERSION, "side": side, "factor": round(factor(offer["stat"], side), 4),
                                      **{k: round(fitted[k], 6) for k in ("projection", "p_over", "p_under")}}}
