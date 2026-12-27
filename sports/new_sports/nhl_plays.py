"""Hockey lines that ns-base-3 leaves out: power-play points, plus/minus, ice time, faceoffs won, first goal of the game, first-period shots.
Pure formulas, no network request, no file. Not connected to any board until a stat has passed scripts/study_nhl_plays_1227.py.

  ice time       a weighted mean of his last games drawn `k` games toward his position's average. Result: normal, spread `sd`.
  events         expected ice time x events a minute (own total plus `m` minutes of his position's rate) x what the opponent allows ^ g.
                 Result: negative binomial. Power-play points, faceoffs won, first-period shots, goals.
  plus/minus     expected = b x his own shrunk plus/minus a minute x ice time + c x (his team's strength less the opponent's) x ice time.
                 Result: the difference of two Poisson counts that together have `t` events a minute of ice time.
  first goal     one chance of a first goal per game, shared out by expected goals. All skaters of a game together never pass 100%.
"""
import math

GAMES, LEAST = 40, 5
POSITION = {"C": "C", "L": "W", "R": "W", "D": "D"}


def _decay(values, h):
    w = [2. ** (-i / h) for i in range(len(values))]
    return sum(a * b for a, b in zip(w, values)), sum(w)


def minutes(played, average, f):
    """Expected ice time. played: newest first."""
    if len(played) < LEAST:
        return None
    s, n = _decay(played[:20], f["h"])
    return (s + f["k"] * average) / (n + f["k"])


def events(games, toi, rate, f, allowed=1.):
    """games: newest first (minutes, events); rate: his position's events a minute."""
    games = games[:GAMES]
    if len(games) < LEAST or toi is None:
        return None
    y, _ = _decay([g[1] for g in games], f["h"])
    m, _ = _decay([g[0] for g in games], f["h"])
    return toi * (y + f["m"] * rate) / (m + f["m"]) * allowed ** f["g"]


def plus_minus(games, toi, strength, f):
    """(expected goals for, expected goals against) while he is on the ice."""
    own = events(games, toi, 0., {"h": f["h"], "m": f["m"], "g": 0})
    if own is None:
        return None
    mean = f["b"] * own + f["c"] * strength * toi / 60
    total = max(f["t"] * toi, abs(mean) + .05)
    return (total + mean) / 2, (total - mean) / 2


def _poisson(m, top):
    p, out = math.exp(-m), []
    for k in range(top):
        out.append(p)
        p *= m / (k + 1)
    return out


def difference_over(plus, minus, line, top=16):
    """Chance that the difference is above a half-number line."""
    a, b = _poisson(plus, top), _poisson(minus, top)
    return sum(x * y for i, x in enumerate(a) for j, y in enumerate(b) if i - j > line)


def normal_over(mean, sd, line):
    return .5 * math.erfc((line - mean) / sd / math.sqrt(2))


def first_goal(expected, game, skaters):
    """{player: chance of the game's first goal}. skaters: the share of first goals that a listed skater scores."""
    whole = max(game, sum(expected.values()), 1e-9)
    some = (1 - math.exp(-whole)) * skaters
    return {p: x / whole * some for p, x in expected.items()}
