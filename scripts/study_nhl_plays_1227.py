"""Walk-forward study for hockey lines that ns-base-3 leaves out (sports/new_sports/nhl_plays.py).
THE RULES BELOW WERE COMMITTED BEFORE THE FIRST RESULT (Dec 27 2026). The log gets sums, errors and fitted numbers only.

Truth    the official box (minutes, plus/minus, goals) and the verified splits (power-play points, faceoffs won, first goal, first-period shots)
         of the same skater and game. Preseason games are left out everywhere. A skater who did not play is in no row.
Before   a skater's games that started 6 h or more before the target; team ratings from games 12 h or more before that UTC day. A retrospective replay.
Today    history_point.estimate (history-p1), 5 to 20 games: the average members see. Its chance: grade_every's own-form chance. "Own share": how often
         he passed that line in the same games, drawn to the group's rate with K games (from the fit games).
Fit      targets Feb 1 - Nov 14 2026, coordinate search on the likelihood; opponent and strength start at "off", kept only with .0005 a row.
Test     Nov 15 - Dec 26 2026, once. Intervals: 2,000 resamples of whole games, 99%.
Players  "regular": history-p1 at least REGULAR. "all": everyone.
Lines    half numbers: 0.5 (power-play points, plus/minus, first goal), 0.5 and 1.5 (first-period shots), the half numbers around history-p1 and
         one on each side (faceoffs); ice time: history-p1 - 1.25, -0.25, +0.75 minutes.
Attach   projection = the expected number, chance as the distribution gives it (rare events: 50% is no neutral point; ice time too).
         (1) error minus history-p1's: upper bound below 0. Squared error; for ice time and faceoffs the absolute error;
         (2) log loss minus the form chance's AND minus the own share's: both upper bounds below 0;
         (3) said and came true differ by at most 2 points over all lines, slope of result on log-odds between .8 and 1.25;
         (4) for all players the error is no higher than history-p1's;
         (5) lines offered both ways (power-play points, plus/minus, ice time, faceoffs): more sides right than always Under, lower bound above 0.
             Earlier trials of these stats lost to "always Under". Where most lines are at 0.5 and nearly every chance is under 50%, no model can
             pass this by sides alone: then it is not attached, whatever its log loss.
Real     scripts/judge_nhl_plays_1227.py, on this PC only: settled lines of Dec 13 - 21 for ice time, plus/minus and first goal, payouts included.
         A one-sided first goal line is judged after its payout. A stat with real lines that lose to always Under there is not attached.
Not better = not attached.
"""
import collections
import datetime as D
import json
import math
import sqlite3
import sys
from pathlib import Path

import numpy as np
from scipy.special import gammaln

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import grade_every as ge  # noqa: E402
import history_point as hp  # noqa: E402
from scripts import study_cfb_yards_1227 as base  # noqa: E402
from scripts import study_cfb_plays_1227 as plays  # noqa: E402
from sports.new_sports import nhl_plays as np_  # noqa: E402

say, at, boot, search = base.say, base.at, base.boot, plays.search
FIT_FROM, TEST, END = "2026-02-01", "2026-11-15", "2026-12-27"
STATS = {"minutes": "minutes", "plus_minus": "plus_minus", "goals": "goals", "power_play_points": "full_game:power_play_points",
         "faceoffs_won": "full_game:faceoffs_won", "first_goal_scorer": "full_game:first_goal_scorer", "shots_1p": "first_period:shots_on_goal"}
REGULAR = {"minutes": 15, "plus_minus": -9, "power_play_points": .1, "faceoffs_won": 5, "first_goal_scorer": 0, "shots_1p": .4}
MEDIAN = ("minutes", "faceoffs_won")
BOTH = ("minutes", "plus_minus", "power_play_points", "faceoffs_won")


def load(path, split_path=None):
    sp = plays.splits(split_path) if split_path else {}
    con, last = sqlite3.connect(f"file:{path}?mode=ro", uri=True), {}
    for ev, pl, pay in con.execute("select event,player,payload from observations where scope='full_game' order by observed,rowid"):
        last[ev, pl] = pay
    out = []
    for (ev, pl), pay in last.items():
        r = json.loads(pay)
        c = r["context"]
        if c.get("role") != "skater" or not c.get("completed") or ev.rsplit(":", 1)[1][4:6] == "01" or not (r["stats"].get("minutes") or 0) > 0:
            continue
        s = {k: r["stats"].get(k) for k in ("minutes", "plus_minus", "goals", "shots_on_goal", "pp_goals")}
        for k, name in STATS.items():
            if ":" in name:
                s[k] = sp.get((ev, pl), {}).get(name)
        out.append({"event": ev, "player": pl, "start": at(r["start"]), "iso": r["start"], "team": r["team"], "opp": r["opponent"],
                    "pos": np_.POSITION.get(c.get("position"), "W"), "s": s})
    out.sort(key=lambda r: (r["start"], r["event"], r["player"]))
    return out


class Ratings:
    """For each stat what a team gets and allows, one number each, drawn 10 games to 1. Same iteration as the college ratings."""

    def __init__(self, rows, K=10.):
        tot = collections.Counter()
        for r in rows:
            for k in ("goals", "pp_goals", "shots_on_goal"):
                tot[r["start"], r["event"], r["team"], r["opp"], k] += r["s"][k] or 0
        self.games, self.K, self.at = sorted(tot.items()), K, {}

    def day(self, start):
        day = start.date()
        if day not in self.at:
            cut, out = D.datetime(day.year, day.month, day.day, tzinfo=D.timezone.utc) - D.timedelta(hours=12), {}
            old = cut - D.timedelta(days=365)
            for stat in ("goals", "pp_goals", "shots_on_goal"):
                g = [(a, b, y, .5 ** ((cut - s).days / 60)) for (s, _, a, b, k), y in self.games if k == stat and old < s <= cut]
                mean = sum(y * w for *_, y, w in g) / max(1e-9, sum(w for *_, w in g))
                off, dfn = collections.defaultdict(lambda: 1.), collections.defaultdict(lambda: 1.)
                for _ in range(8):
                    for mine, theirs, i, j in ((off, dfn, 0, 1), (dfn, off, 1, 0)):
                        num, den = collections.Counter(), collections.Counter()
                        for x in g:
                            num[x[i]] += x[2] * x[3]; den[x[i]] += mean * theirs[x[j]] * x[3]
                        mine.update({t: (num[t] + self.K * mean) / (den[t] + self.K * mean) for t in den})
                out[stat] = dict(off), dict(dfn), mean
            self.at[day] = out
        return self.at[day]


def targets(rows, rate, first, stats):
    by, T = collections.defaultdict(list), collections.defaultdict(list)
    for r in rows:
        prior = by[r["player"]]
        if r["start"] >= at(first + "T00:00:00Z"):
            seen = [p for p in reversed(prior) if p["start"] <= r["start"] - D.timedelta(hours=6)][:40]
            if len(seen) >= 5:
                rt = rate.day(r["start"])
                t = {"event": r["event"], "player": r["player"], "start": r["iso"][:10], "pos": r["pos"], "team": r["team"], "opp": r["opp"], "seen": seen, "rt": rt}
                for k in stats:
                    if r["s"].get(k) is None:
                        continue
                    old = [(p["event"], p["iso"], p["s"][k]) for p in seen if p["s"].get(k) is not None][:20]
                    p1 = hp.estimate(old, r["event"], before=r["iso"]) if len(old) >= 5 else None
                    if p1:
                        T[k].append(dict(t, y=r["s"][k], p1=p1["projection"], prior=[v for *_, v in old]))
        prior.append(r)
    return T


def shape(t, avg, f):
    return np_.minutes([p["s"]["minutes"] for p in t["seen"]], avg[t["pos"]], f)


def pairs(t, stat):
    return [(p["s"]["minutes"], p["s"][stat]) for p in t["seen"] if p["s"].get(stat) is not None]


def strength(t):
    off, dfn, mean = t["rt"]["goals"]
    get = lambda d, k: d.get(k, 1.)
    return mean * (get(off, t["team"]) * get(dfn, t["opp"]) - get(off, t["opp"]) * get(dfn, t["team"]))


def game_goals(t):
    off, dfn, mean = t["rt"]["goals"]
    get = lambda d, k: d.get(k, 1.)
    return mean * (get(off, t["team"]) * get(dfn, t["opp"]) + get(off, t["opp"]) * get(dfn, t["team"]))


def first_goals(ts, rates, fit):
    """[(target, chance)] of every game's listed skaters: 10+ expected minutes."""
    game = collections.defaultdict(list)
    for t in ts:
        toi = shape(t, rates["minutes"], fit["minutes"])
        m = np_.events(pairs(t, "goals"), toi, rates["goals"][t["pos"]], fit["goals"], t["rt"]["goals"][1].get(t["opp"], 1.))
        if m is not None:
            game[t["event"]].append((t, m))
    out = []
    for x in game.values():
        p = np_.first_goal({t["player"]: m for t, m in x}, game_goals(x[0][0]), fit["first"])
        assert sum(p.values()) <= 1.000001
        out += [(t, p[t["player"]]) for t, _ in x]
    return out


def lines_of(p1, stat):
    if stat == "minutes":
        return [round(4 * (p1 + d)) / 4 + .01 for d in (-1.25, -.25, .75)]
    if stat == "shots_1p":
        return [.5, 1.5]
    if stat == "faceoffs_won":
        return [max(.5, math.floor(p1) + d) for d in (-.5, .5, 1.5)]
    return [.5]


def nbs(mean, r, y):
    mean = np.maximum(mean, 1e-5)
    return gammaln(y + r) - gammaln(r) - gammaln(y + 1) + r * np.log(r / (r + mean)) + y * np.log(mean / (r + mean))


def judge(name, stat, use, mid, over, K, rates):
    ev, y, p1 = [t["event"] for t in use], np.array([t["y"] for t in use], float), np.array([t["p1"] for t in use])
    sq = lambda x: (x - y) ** 2
    ab = lambda x: np.abs(x - y)
    main_, other = (ab, sq) if stat in MEDIAN else (sq, ab)
    b = boot(ev, main_(p1))[0]; d, i = boot(ev, main_(mid) - main_(p1)); d2, i2 = boot(ev, other(mid) - other(p1))
    say(name, stat, "rows", len(use), "games", len(set(ev)), "|", "absolute" if stat in MEDIAN else "squared", "error today", round(b, 4), "new", round(b + d, 4),
        "diff", round(d, 4), i, "| other error diff", round(d2, 4), i2, "| means: result", round(float(y.mean()), 3), "today", round(float(p1.mean()), 3), "new", round(float(mid.mean()), 3))
    E, raw, old, own, won = [], [], [], [], []
    for j, t in enumerate(use):
        for q, line in enumerate(lines_of(t["p1"], stat)):
            p = min(.999, max(.001, over(j, line)))
            z0 = (round(ge.typical(t["p1"], line, "nhl", stat, ""), 2) - line) / ge.spread("nhl", stat, max(line, .3), "")
            n, h = len(t["prior"]), sum(v > line for v in t["prior"])
            share = min(.995, max(.003, (h + K * rates[q]) / (n + K)))
            E.append(t["event"]); raw.append(math.log(p / (1 - p))); old.append(ge.FORM * max(-1.5, min(1.5, z0)))
            own.append(math.log(share / (1 - share))); won.append(t["y"] > line)
    raw, old, own, won = map(np.array, (raw, old, own, won))
    sig = lambda z: 1 / (1 + np.exp(-z))
    ll = lambda z: -np.log(np.where(won, sig(z), 1 - sig(z)))
    a, ia = boot(E, ll(raw) - ll(old)); c, ic = boot(E, ll(raw) - ll(own)); br, ib = boot(E, (sig(raw) - won) ** 2 - (sig(own) - won) ** 2)
    say(name, stat, "chances", len(won), "won", round(float(won.mean()), 4), "said", round(float(sig(raw).mean()), 4), "slope", plays.slope_of(raw, won),
        "| log loss new", round(boot(E, ll(raw))[0], 4), "minus form", round(a, 4), ia, "minus own share", round(c, 4), ic, "| Brier minus own share", round(br, 5), ib)
    right, under = ((raw > 0) == won).astype(float), (~won).astype(float)
    u, iu = boot(E, right - under)
    say(name, stat, "sides right", round(float(right.mean()), 4), "always Under", round(float(under.mean()), 4), "form", round(float(((old > 0) == won).mean()), 4),
        "| minus always Under", round(u, 4), iu, "| Over picked", round(float((raw > 0).mean()), 3))
    say("  said, came true", [(round(float(lo), 2), int(k.sum()), round(float(sig(raw[k]).mean()), 3), round(float(won[k].mean()), 3))
                              for lo, hi in zip(plays.BINS, plays.BINS[1:]) for k in [(sig(raw) >= lo) & (sig(raw) < hi)] if k.sum()])


def group_rates(early, stat):
    use = [(t, q, l) for t in early for q, l in enumerate(lines_of(t["p1"], stat))]
    rates = [float(np.mean([t["y"] > l for t, q, l in use if q == j])) for j in range(max(q for _, q, _ in use) + 1)]
    h, n = np.array([sum(v > l for v in t["prior"]) for t, _, l in use]), np.array([len(t["prior"]) for t, *_ in use])
    r, won = np.array([rates[q] for _, q, _ in use]), np.array([t["y"] > l for t, _, l in use])

    def loss(K):
        p = np.clip((h + K * r) / (n + K), .003, .995)
        return float(-np.log(np.where(won, p, 1 - p)).mean())
    return min((loss(K), K) for K in (2, 4, 8, 16, 32, 64, 128))[1], rates


def main(path, split_path):
    rows = load(path, split_path)
    rate = Ratings(rows)
    T = targets(rows, rate, FIT_FROM, list(STATS))
    say("targets", {k: len(v) for k, v in T.items()})
    early = {k: [t for t in v if t["start"] < TEST] for k, v in T.items()}
    late = {k: [t for t in v if TEST <= t["start"] < END] for k, v in T.items()}
    pre = [r for r in rows if r["start"] < at(TEST + "T00:00:00Z")]
    rates = {"minutes": {p: round(float(np.mean([r["s"]["minutes"] for r in pre if r["pos"] == p])), 3) for p in "CWD"}}
    for k in ("goals", "power_play_points", "faceoffs_won", "shots_1p"):
        rates[k] = {p: round(sum(r["s"][k] for r in pre if r["pos"] == p and r["s"].get(k) is not None)
                             / max(1., sum(r["s"]["minutes"] for r in pre if r["pos"] == p and r["s"].get(k) is not None)), 6) for p in "CWD"}
    say("position averages", json.dumps(rates))
    fit = {}
    E = early["minutes"]; y = np.array([t["y"] for t in E])
    L = lambda f: float(-np.abs(np.array([shape(t, rates["minutes"], f) for t in E]) - y).mean())
    fit["minutes"], best = search({"h": 5, "k": 1}, {"h": (2, 3, 4, 7, 10, 16), "k": (0, .25, .5, 2, 4)}, L)
    m = np.array([shape(t, rates["minutes"], fit["minutes"]) for t in E])
    fit["minutes"]["sd"] = round(float(1.4826 * np.median(np.abs(y - m))), 3)
    say("FIT minutes", len(E), fit["minutes"], round(best, 4))
    toi = lambda t: shape(t, rates["minutes"], fit["minutes"])
    GRID = {"h": (5, 10, 20, 80), "m": (50, 100, 200, 400, 800, 1600), "r": (1, 2, 4, 8, 60)}
    side = {"goals": "goals", "power_play_points": "pp_goals", "shots_1p": "shots_on_goal", "faceoffs_won": None}

    def expect(t, k, f):
        allow = t["rt"][side[k]][1].get(t["opp"], 1.) if side[k] else 1.
        return np_.events(pairs(t, k), t.setdefault("toi", toi(t)), rates[k][t["pos"]], f, allow)
    for k in ("goals", "power_play_points", "faceoffs_won", "shots_1p"):
        E = early[k][::2] if len(early[k]) > 24000 else early[k]
        y = np.array([t["y"] for t in E], float)
        score = lambda f: float(nbs(np.array([expect(t, k, f) for t in E]), f["r"], y).mean())
        f, _ = search({"h": 40, "m": 300, "g": 0, "r": 20}, GRID, score)
        f, best = search(f, {"g": (.5, 1.)}, score, .0005) if side[k] else (f, score(f))
        fit[k] = f
        say("FIT", k, len(E), f, round(best, 5), "said", round(float(np.mean([expect(t, k, f) for t in E])), 4), "was", round(float(y.mean()), 4))
    E = early["plus_minus"][::2]; y = np.array([t["y"] for t in E]).astype(int)
    P = np.arange(16)

    def pm(f, E):
        return np.array([np_.plus_minus(pairs(t, "plus_minus"), t.setdefault("toi", toi(t)), strength(t), f) for t in E])

    def score(f):
        ab = pm(f, E)
        a, b = [np.exp(P[None] * np.log(ab[:, i:i + 1]) - ab[:, i:i + 1] - gammaln(P + 1)[None]) for i in (0, 1)]
        got = np.zeros(len(E))
        for i in P:
            j = i - y
            ok = (j >= 0) & (j < 16)
            got[ok] += a[ok, i] * b[ok, j[ok]]
        return float(np.log(np.maximum(got, 1e-8)).mean())
    f, _ = search({"h": 40, "m": 400, "b": 1., "c": 0., "t": .1}, {"h": (10, 20, 80), "m": (100, 200, 800, 1600, 3200), "b": (.25, .5, .75), "t": (.05, .06, .07, .08, .09, .12)}, score)
    f, best = search(f, {"c": (.2, .4, .6, .8, 1.)}, score, .0005)
    fit["plus_minus"] = f
    say("FIT plus_minus", len(E), f, round(best, 5))
    best = (-9, 0)
    for q in (.85, .9, .95, 1.):
        g = first_goals(early["first_goal_scorer"], rates, dict(fit, first=q))
        best = max(best, (float(np.mean([math.log(p if t["y"] else 1 - p) for t, p in g])), q))
    fit["first"] = best[1]
    say("FIT first goal", best)
    say("FITTED", json.dumps({"fit": fit, "rates": rates}))
    for k in ("minutes", "plus_minus", "power_play_points", "faceoffs_won", "shots_1p", "first_goal_scorer"):
        E = [t for t in early[k] if t["p1"] >= REGULAR[k]]
        K, gr = group_rates(E, k)
        for name in ("regular", "all"):
            use = [t for t in late[k] if name == "all" or t["p1"] >= REGULAR[k]]
            if k == "minutes":
                mid = np.array([toi(t) for t in use]); over = lambda j, line: np_.normal_over(mid[j], fit["minutes"]["sd"], line)
            elif k == "plus_minus":
                ab = pm(fit[k], use); mid = ab[:, 0] - ab[:, 1]; over = lambda j, line: np_.difference_over(ab[j, 0], ab[j, 1], line)
            elif k == "first_goal_scorer":
                g = first_goals(use, rates, fit); use = [t for t, _ in g]; mid = np.array([p for _, p in g]); over = lambda j, line: float(mid[j])
            else:
                mid = np.array([expect(t, k, fit[k]) for t in use])
                pmf = np.exp(nbs(mid[:, None], fit[k]["r"], np.arange(40)[None]))
                over = lambda j, line: float(1 - pmf[j, :math.floor(line) + 1].sum())
            judge("TEST " + name, k, use, mid, over, K, gr)
    last = rate.day(at(END + "T00:00:00Z"))
    say("TEAMS", json.dumps({t: [round(last[s][i].get(t, 1.), 3) for s in ("goals", "pp_goals", "shots_on_goal") for i in (0, 1)] for t in sorted(last["goals"][0])}, separators=(",", ":")))
    say("GOALS A TEAM", round(last["goals"][2], 3))


if __name__ == "__main__":
    main(*sys.argv[1:3])
