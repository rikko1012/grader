"""Walk-forward study for college touchdowns, quarter and half lines, longest plays and kicking (sports/new_sports/cfb_plays.py).
THE RULES BELOW WERE COMMITTED BEFORE THE FIRST RESULT (Dec 27 2026). Same data, harness and privacy as study_cfb_yards_1227.py: the log gets
sums, errors and fitted numbers only.

Truth    full game: the box score. Quarter, half, longest completion and first scorer: the verified splits of the same player and game.
         A player without a carry, catch or throw in the box is in no row, so the chances are "given that he takes part".
Before   games that started 24 h or more before the target; team ratings from games 12 h or more before that UTC day. A retrospective replay.
Today    history_point.estimate (history-p1) on the same stat and period, 3 to 20 games: the average members see. Its chance: grade_every's own-form
         chance. Second chance for comparison ("own share"): how often he passed that line in the same games, drawn to the group's rate with K
         games (K and the group's rate from the fit weeks), which is how members' one-sided lines are read, without the payout.
Fit      targets Sept 12 - Oct 31 2026, coordinate search on the likelihood. Opponent and mismatch start at "off" and stay only with .001 a row.
         The volume and yards a play of cfb-yards-1 are taken as shipped (plain settings for completions).
Test     Nov 1 - Dec 26 2026, once. Intervals: 2,000 resamples of whole games, 99% (many stats are looked at).
Players  "regular": history-p1 at least REGULAR (about the smallest that Dec 27 lines had). "all": everyone.
Attach, yards, catches, longest, kicking (projection = the middle):
         (1) absolute error minus history-p1's: upper bound below 0;
         (2) no more than 1% of history-p1's error behind history-p1 times one constant (fit weeks);
         (3) log loss at the lines minus the form chance's AND minus the own share's: both upper bounds below 0. The shown chance is the
             distribution's log-odds x .46, as cfb-yards-1; (4) for all players the error is no higher than history-p1's.
Attach, touchdowns (projection = the expected number, chance not drawn to even: 50% is no neutral point of a rare event):
         (1) squared error minus history-p1's: upper bound below 0;
         (2) log loss at 0.5 minus the form chance's AND minus the own share's: both upper bounds below 0;
         (3) said and came true differ by at most 2 points over all lines, and the slope of result on log-odds is between .8 and 1.25;
         (4) for all players the squared error is no higher than history-p1's.
First scorer: the 14 highest expectations of a game stand for the listed players. (2), (3) as for touchdowns, against the player's own share
         and against history-p1 as a chance; the sum over a game may never pass 1.
A line whose middle is 0 gets no projection from this (a printed 0 says nothing): the average stays.
Not better = not attached. Real lines are not in this job: "not proven against lines".

NEXT LOOK, WRITTEN DOWN DEC 27 2026 BEFORE ANY LATER GAME. In the look above six line types had the smaller error, but their chance, drawn to
even by .46, was no better than the player's own record: first-half catches, first-quarter and first-half receiving yards, first-half passing
yards, kicking points and extra points. With the distribution's own chance (x 1) it was better. That was seen after the result, so it counts for
nothing. The test of it: games that start on Dec 28 2026 or later, once, when 150 of them have results (this will be next season), not before.
Settings as fitted and printed on Dec 27 (games before Nov 1 2026), the own share's K and rates from the same fit weeks, nothing fitted again. Same
rules (1), (2), (4); (3) with x 1 in place of x .46; and said and came true within 2 points, slope between .8 and 1.25. Each line type by itself.
Until then they keep the average.
"""
import collections
import datetime as D
import json
import math
import sqlite3
import sys
from pathlib import Path

import numpy as np
from scipy.special import gammainc, gammaln

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import grade_every as ge  # noqa: E402
import history_point as hp  # noqa: E402
from scripts import study_cfb_yards_1227 as base  # noqa: E402
from sports.new_sports import cfb_plays as cp, cfb_yards as cy  # noqa: E402

base.LEVEL = (.005, .995)
say, at, boot = base.say, base.at, base.boot
FIT_FROM, TEST, END = base.FIT_FROM, base.TEST, base.END
PERIOD = {"rec": "rec", "rec_yds": "rec", "rush_yds": "rush", "pass_yds": "cmp"}
PTD = {"rush_td": "rush", "rec_td": "rec", "pass_td": "pass"}
LONG = {"longest_reception": "rec", "longest_rush": "rush", "longest_completion": "cmp"}
UNITS = {"rec": ("rec", "rec_yds"), "rush": ("rush_att", "rush_yds"), "cmp": ("pass_cmp", "pass_yds")}
KICK = ("kicking_points", "field_goals", "extra_points")
REGULAR = {("q1", "rec"): .3, ("q1", "rec_yds"): 8, ("q1", "rush_yds"): 5, ("q1", "pass_yds"): 30, ("first_half", "rec"): 1,
           ("first_half", "rec_yds"): 14, ("first_half", "rush_yds"): 8, ("first_half", "pass_yds"): 70, ("full_game", "longest_reception"): 11,
           ("full_game", "longest_rush"): 7, ("full_game", "longest_completion"): 25, ("full_game", "kicking_points"): 4.5,
           ("full_game", "field_goals"): .8, ("full_game", "extra_points"): 1.5}
TDMIN = .07


def splits(path):
    con, last = sqlite3.connect(f"file:{path}?mode=ro", uri=True), {}
    for ev, pl, pay in con.execute("select event,player,payload from observations order by observed,rowid"):
        last[ev, pl] = pay
    return {k: json.loads(v)["stats"] for k, v in last.items()}


def fact(r, scope, stat):
    """One player's result, or None where nobody recorded it."""
    s = r["stats"]
    if scope != "full_game" or stat in ("longest_completion", "first_td_scorer"):
        return r["split"].get(f"{scope}:{stat}")
    if stat == "rush_rec_td":
        return s.get("rush_td", 0) + s.get("rec_td", 0) if any(k in s for k in ("rush_att", "rec", "pass_att")) else None
    return s.get(stat)


class Allowed(base.Ratings):
    """Runs the same ratings on touchdowns: ("pass") receiving and ("rush") rushing ones."""

    def __init__(self, rows):
        ids, tot = {}, collections.Counter()
        for r in rows:
            ids.setdefault(r["event"], {})[r["team"]] = r["opp"]
        for r in rows:
            mine = [o for t, o in ids[r["event"]].items() if t != r["team"]]
            if len(mine) == 1:
                for side, stat, has in (("pass", "rec_td", "rec"), ("rush", "rush_td", "rush_att")):
                    if has in r["stats"]:
                        tot[r["start"], r["event"], mine[0], r["opp"], side] += r["stats"].get(stat, 0)
        self.games = sorted(tot.items())
        self.teams = sorted({k[2] for k in tot} | {k[3] for k in tot})
        self.at = {}


def nb_p(mean, r, top):
    k, mean = np.arange(top)[None], np.maximum(mean, 1e-6)[:, None]
    return np.exp(gammaln(k + r) - gammaln(r) - gammaln(k + 1) + r * np.log(r / (r + mean)) + k * np.log(mean / (r + mean)))


def span_below(y, plays, per, r, c, d):
    p, n = nb_p(plays, r, 45), np.arange(1, 45)[None]
    per = np.maximum(per, .3)
    z = np.maximum((y[:, None] + n * d) / ((per + d) / c)[:, None], 0)
    return np.where(y >= 0, p[:, 0], 0) + (p[:, 1:] * gammainc(n * c, z)).sum(1)


def long_below(y, vol, per, r, c, d):
    p, per = nb_p(np.maximum(vol - 1, .02), r, 45), np.maximum(per, .3)
    f = gammainc(c, np.maximum((y + d) / ((per + d) / c), 0))
    return (p * f[:, None] ** (np.arange(45)[None] + 1)).sum(1)


def middle(below, n, lo, hi):
    lo, hi = np.full(n, float(lo)), np.full(n, float(hi))
    for _ in range(34):
        m = (lo + hi) / 2
        low = below(m) < .5
        lo, hi = np.where(low, m, lo), np.where(low, hi, m)
    return np.maximum(0, (lo + hi) / 2)


def search(f, grid, score, gain=0.):
    best = score(f)
    for _ in range(6):
        start = best
        for name, options in grid.items():
            for v in options:
                if v != f[name]:
                    g = dict(f, **{name: v})
                    x = score(g)
                    if x > best + gain:
                        f, best = g, x
        if best - start < 1e-5:
            break
    return f, best


def lines_of(p1, scope, stat):
    if stat.endswith("_td"):
        return (.5,)
    lo = 0.5
    out = {max(lo, math.floor(q * p1) + .5) for q in (.55, .75, .95)}
    return sorted(out)


def judge(name, scope, stat, use, mid, over, td, const, K, rates):
    """use: targets with y, p1, prior; mid: projection; over(i, line): the raw chance."""
    if len({t["event"] for t in use}) < 30:
        return say(name, scope, stat, "too few games", len(use))
    ev, y, p1 = [t["event"] for t in use], np.array([t["y"] for t in use], float), np.array([t["p1"] for t in use])
    err = (lambda x: (x - y) ** 2) if td else (lambda x: np.abs(x - y))
    b = boot(ev, err(p1))[0]
    d1, i1 = boot(ev, err(mid) - err(p1)); d2, i2 = boot(ev, err(mid) - err(const * p1))
    say(name, scope, stat, "rows", len(use), "games", len(set(ev)), "| error today", round(b, 4), "new", round(b + d1, 4), "diff", round(d1, 4), i1,
        "| vs constant", round(const, 2), round(d2, 4), i2, "limit", round(.01 * b, 4), "| share above new", round(float((y > mid).mean()), 3),
        "| zero middles", int((mid < .05).sum()), "| mean result", round(float(y.mean()), 3), "today", round(float(p1.mean()), 3), "new", round(float(mid.mean()), 3))
    E, raw, old, own, won = [], [], [], [], []
    for i, t in enumerate(use):
        for q, line in enumerate(lines_of(t["p1"], scope, stat)):
            p = min(.999, max(.001, over(i, line)))
            z0 = (round(ge.typical(t["p1"], line, "cfb", stat, ""), 2) - line) / ge.spread("cfb", stat, max(line, .3), "")
            n = len(t["prior"]); h = sum(v > line for v in t["prior"]); r = rates[min(q, len(rates) - 1)]
            share = min(.995, max(.005, (h + K * r) / (n + K)))
            E.append(t["event"]); raw.append(math.log(p / (1 - p))); old.append(ge.FORM * max(-1.5, min(1.5, z0)))
            own.append(math.log(share / (1 - share))); won.append(t["y"] > line)
    raw, old, own, won = map(np.array, (raw, old, own, won))
    new = raw * (1 if td else base.PULL)
    sig = lambda z: 1 / (1 + np.exp(-z))
    ll = lambda z: -np.log(np.where(won, sig(z), 1 - sig(z)))
    a, ia = boot(E, ll(new) - ll(old)); c, ic = boot(E, ll(new) - ll(own)); c2, ic2 = boot(E, ll(raw) - ll(own))
    br, ib = boot(E, (sig(new) - won) ** 2 - (sig(own) - won) ** 2)
    slope = slope_of(raw, won)
    say(name, scope, stat, "chances", len(won), "won", round(float(won.mean()), 4), "said", round(float(sig(raw).mean()), 4), "slope", slope,
        "| log loss new", round(boot(E, ll(new))[0], 4), "minus form", round(a, 4), ia, "minus own share", round(c, 4), ic, "| Brier minus own share", round(br, 4), ib,
        "| undrawn minus own share", round(c2, 4), ic2)
    bins = [(round(float(lo), 2), int(k.sum()), round(float(sig(raw[k]).mean()), 3), round(float(won[k].mean()), 3))
            for lo, hi in zip(BINS, BINS[1:]) for k in [(sig(raw) >= lo) & (sig(raw) < hi)] if k.sum()]
    say("  said, came true", bins)


BINS = (0, .05, .1, .15, .2, .3, .4, .5, .6, .7, .8, .9, 1.01)


def slope_of(z, won):
    """Logistic regression of the result on the log-odds: (slope, offset)."""
    a, b = 1., 0.
    for _ in range(30):
        p = 1 / (1 + np.exp(-(a * z + b))); w = p * (1 - p) + 1e-9
        g = np.array([((won - p) * z).sum(), (won - p).sum()])
        h = np.array([[(w * z * z).sum(), (w * z).sum()], [(w * z).sum(), w.sum()]])
        s = np.linalg.solve(h + np.eye(2) * 1e-9, g); a, b = a + s[0], b + s[1]
    return round(float(a), 2), round(float(b), 2)


def group_rates(early, scope, stat):
    """From the fit weeks: the group's rate at each synthetic line and the K that predicts best."""
    use = [(t, q, line) for t in early for q, line in enumerate(lines_of(t["p1"], scope, stat))]
    top = max(q for _, q, _ in use)
    rates = [float(np.mean([t["y"] > l for t, q, l in use if q == j])) for j in range(top + 1)]
    h = np.array([sum(v > l for v in t["prior"]) for t, _, l in use]); n = np.array([len(t["prior"]) for t, *_ in use])
    r, won = np.array([rates[q] for _, q, _ in use]), np.array([t["y"] > l for t, _, l in use])

    def loss(K):
        p = np.clip((h + K * r) / (n + K), .005, .995)
        return float(-np.log(np.where(won, p, 1 - p)).mean())
    return min((loss(K), K) for K in (1, 2, 4, 8, 16, 32))[1], rates


def constant(early, td):
    y, p = np.array([t["y"] for t in early], float), np.array([t["p1"] for t in early])
    return min((float(((c * p - y) ** 2).mean() if td else np.abs(c * p - y).mean()), float(c)) for c in np.arange(.3, 1.21, .01))[1]


def main(path, split_path, fit_file="sports/new_sports/cfb_yards_1227.json"):
    rows, sp = base.load(path), splits(split_path)
    for r in rows:
        r["split"] = sp.get((r["event"], r["player"]), {})
    fit0 = json.loads(Path(fit_file).read_text(encoding="utf-8"))["fit"]
    strength, tdr = base.Ratings(rows), Allowed(rows)
    pre = [r for r in rows if r["start"] < at(TEST + "T00:00:00Z")]
    games = collections.Counter()
    for r in pre:
        for k in ("rush_att", "rec", "pass_att", "pass_cmp"):
            games[r["player"], k] += k in r["stats"]
    by = collections.defaultdict(list)
    ids = collections.defaultdict(dict)
    for r in rows:
        ids[r["event"]][r["team"]] = r["opp"]
    T = collections.defaultdict(list)
    wanted = ([(s, k) for s in ("q1", "first_half") for k in ("rec", "rec_yds", "rush_yds", "pass_yds", "rush_td", "rec_td", "pass_td")]
              + [("full_game", k) for k in ("rush_rec_td", "rush_td", "rec_td", "first_td_scorer", *LONG, *KICK)])
    for r in rows:
        prior = by[r["player"]]
        if r["start"] >= at(FIT_FROM + "T00:00:00Z"):
            seen = [p for p in reversed(prior) if p["start"] <= r["start"] - D.timedelta(hours=24)]
            if len(seen) >= 3:
                role = cy.role([p["stats"] for p in seen])
                mine = [o for t, o in ids[r["event"]].items() if t != r["team"]]
                rt, td = strength.day(r["start"]), tdr.day(r["start"])
                strong = lambda t, o: sum(math.log(rt[x][0].get(t, 1.) * rt[x][1].get(o, 1.)) for x in ("pass", "rush")) / 2
                me = mine[0] if len(mine) == 1 else ""
                mis = strong(me, r["opp"]) - strong(r["opp"], me) if me else 0.
                touch = lambda s: any(k in s for k in ("rush_att", "rec", "pass_att"))
                shared = {"seen": seen, "role": role, "mis": mis, "rt": rt, "td": td, "opp": r["opp"], "me": me, "event": r["event"], "start": r["iso"][:10],
                          "player": r["player"], "now": r["stats"], "acts": [p["stats"] for p in seen if touch(p["stats"])][:20]}
                for scope, stat in wanted:
                    y = fact(r, scope, stat)
                    if y is None:
                        continue
                    old = [(p["event"], p["iso"], fact(p, scope, stat)) for p in seen if fact(p, scope, stat) is not None][:20]
                    p1 = hp.estimate(old, r["event"], before=r["iso"])
                    if p1:
                        T[scope, stat].append(dict(shared, y=y, p1=p1["projection"], prior=[v for *_, v in old]))
        prior.append(r)
    say("targets", {f"{a}:{b}": len(v) for (a, b), v in T.items()})
    early = lambda k: [t for t in T[k] if t["start"] < TEST]
    late = lambda k: [t for t in T[k] if TEST <= t["start"] < END]
    out = {"td": {}, "period": {}, "long": {}}

    # ---- volumes and yards a play of cfb-yards-1
    plain = {"h": 5, "k": 1, "m": 50, "gu": 0, "gr": 0, "adj": 0, "mis": 0, "a": 1, "b": 0, "s": 0}
    cmps = [r["stats"] for r in pre if "pass_cmp" in r["stats"] and games[r["player"], "pass_cmp"] >= 3 and r["stats"].get("pass_att", 0) >= 5]
    fits = {"rec": fit0["rec"], "rush": fit0["rush"],
            "cmp": dict(plain, prior={"X": [round(sum(s["pass_cmp"] for s in cmps) / len(cmps), 2), round(sum(s["pass_yds"] for s in cmps) / sum(s["pass_cmp"] for s in cmps), 2)]})}
    say("completions prior", fits["cmp"]["prior"])

    def volume(t, kind):
        u, v = UNITS[kind]
        g = [(p["stats"][u], p["stats"][v], p["opp"]) for p in t["seen"] if u in p["stats"] and v in p["stats"]][:20]
        side = "rush" if kind == "rush" else "pass"
        c = cy.component(kind, g, t["role"], t["opp"], fits, lambda o, sd: t["rt"][side][1].get(o, 1.), t["mis"])
        return c and (c[0], c[1] / c[0])

    # ---- quarters and halves
    share0 = {"q1": .25, "first_half": .52}
    for kind in ("rec", "rush", "cmp"):
        stat = {"rec": "rec_yds", "rush": "rush_yds", "cmp": "pass_yds"}[kind]
        d = 0.
        for scope in ("q1", "first_half"):
            E = [(t, volume(t, kind)) for t in early((scope, stat))]
            E = [(t, v) for t, v in E if v]
            y, vol, per = np.array([t["y"] for t, _ in E], float), np.array([v[0] for _, v in E]), np.array([v[1] for _, v in E])
            uy = None
            if kind == "rec":
                C = [(t, volume(t, kind)) for t in early((scope, "rec"))]
                C = [(t, v) for t, v in C if v]
                uy, uv = np.array([t["y"] for t, _ in C]).astype(int), np.array([v[0] for _, v in C])

            def score(f):
                a = lambda v: span_below(v, vol * f["s"], per * f["y"], f["r"], f["c"], f["d"])
                top, low = a(y + .5), a(y - .5)
                got = np.log(np.maximum(np.where(y == 0, a(np.full(len(y), .5)) - a(np.full(len(y), -.5)), top - low), 1e-6)).mean()
                if uy is not None:
                    got += np.log(np.maximum(nb_p(uv * f["s"], f["r"], 45)[np.arange(len(uy)), np.minimum(uy, 44)], 1e-6)).mean()
                return got
            f, best = search({"s": share0[scope], "y": 1., "r": 4, "c": 1., "d": 3 if kind == "rush" else 0},
                             {"s": [round(share0[scope] * q, 3) for q in (.7, .76, .82, .88, .94, 1.06, 1.12, 1.18)], "y": (.85, .9, .95, 1.05, 1.1), "r": (1, 1.5, 2.5, 6, 10, 20, 60),
                              "c": (.4, .6, .8, 1.3, 1.7, 2.3, 3.2), "d": (0, 1, 2, 4, 6) if kind == "rush" else (0,)}, score)
            out["period"][f"{kind}:{scope}"] = f
            say("FIT", scope, kind, len(E), f, round(best, 4))
            for st in ([stat, "rec"] if kind == "rec" else [stat]):
                k = scope, st
                con = constant([t for t in early(k) if t["p1"] >= REGULAR[k]], False)
                K, rates = group_rates([t for t in early(k) if t["p1"] >= REGULAR[k]], *k)
                for name in ("regular", "all"):
                    use = [t for t in late(k) if name == "all" or t["p1"] >= REGULAR[k]]
                    V = [(t, volume(t, kind)) for t in use]
                    use, V = [t for t, v in V if v], [v for _, v in V if v]
                    vol, per = np.array([v[0] for v in V]), np.array([v[1] for v in V])
                    if st == "rec":
                        D_ = [cp.Counts(cp.nb(v[0] * f["s"], f["r"])) for v in V]
                        mid = np.array([x.middle() for x in D_]); over = lambda i, line: 1 - D_[i].at_most(math.floor(line))
                    else:
                        mid = middle(lambda a: span_below(a, vol * f["s"], per * f["y"], f["r"], f["c"], f["d"]), len(V), -.5, 700)
                        for i in range(0, len(V), max(1, len(V) // 15)):
                            assert abs(cp.Span(vol[i] * f["s"], per[i] * f["y"], f["r"], f["c"], f["d"]).middle() - mid[i]) < .02
                        over = lambda i, line: 1 - cp.Span(vol[i] * f["s"], per[i] * f["y"], f["r"], f["c"], f["d"]).at_most(math.floor(line))
                    judge("TEST " + name, scope, st, use, mid, over, False, con, K, rates)

    # ---- longest plays
    for stat, kind in LONG.items():
        k = "full_game", stat
        E = [(t, volume(t, kind)) for t in early(k)]
        E = [(t, v) for t, v in E if v]
        y, vol, per = np.array([t["y"] for t, _ in E], float), np.array([v[0] for _, v in E]), np.array([v[1] for _, v in E])

        def score(f):
            a = lambda v: long_below(v, vol, per * f["y"], f["r"], f["c"], f["d"])
            return np.log(np.maximum(a(y + .5) - a(y - .5), 1e-6)).mean()
        f, best = search({"y": 1., "r": 4, "c": 1., "d": 3 if kind == "rush" else 0}, {"y": (.8, .85, .9, .95, 1.05, 1.1, 1.15), "r": (1.5, 2.5, 6, 10, 20, 60),
                         "c": (.4, .6, .8, 1.3, 1.7, 2.3, 3.2), "d": (0, 1, 2, 4, 6)}, score)
        out["long"][stat] = f
        say("FIT", stat, len(E), f, round(best, 4))
        con = constant([t for t in early(k) if t["p1"] >= REGULAR[k]], False); K, rates = group_rates([t for t in early(k) if t["p1"] >= REGULAR[k]], *k)
        for name in ("regular", "all"):
            use = [t for t in late(k) if name == "all" or t["p1"] >= REGULAR[k]]
            V = [(t, volume(t, kind)) for t in use]
            use, V = [t for t, v in V if v], [v for _, v in V if v]
            ds = [cp.Longest(v[0], v[1] * f["y"], f["r"], f["c"], f["d"]) for v in V]
            judge("TEST " + name, *k, use, np.array([x.middle() for x in ds]), lambda i, line: 1 - ds[i].at_most(math.floor(line)), False, con, K, rates)

    # ---- kicking
    k0 = [r["stats"] for r in pre if "field_goals" in r["stats"]]
    kp = [round(sum(s[x] for s in k0) / len(k0), 3) for x in ("field_goals", "extra_points")]
    k = "full_game", "kicking_points"
    hist = lambda t: [(p["stats"]["field_goals"], p["stats"]["extra_points"]) for p in t["seen"] if "field_goals" in p["stats"]]
    E = early(k); fy = np.array([t["y"] for t in E]).astype(int)

    def both(t, f):
        return cp.kicks(hist(t), kp, f, t["mis"])

    def score(f):
        return float(np.mean([math.log(max(1e-6, cp.points(*both(t, f), (f["rf"], f["rx"]))[min(y, 50)])) for t, y in zip(E, fy)]))
    f, best = search({"h": 8, "k": 4, "mf": 0, "mx": 0, "rf": 20, "rx": 20}, {"h": (4, 20, 60), "k": (1, 2, 8, 16), "rf": (5, 60), "rx": (5, 10, 60)}, score)
    f, best = search(f, {"mf": (-.3, -.15, .15), "mx": (.15, .3, .45, .6)}, score, .001)
    out["kick"] = dict(f, prior=kp)
    say("FIT kicking", len(E), f, kp, round(best, 4))
    for stat in KICK:
        k = "full_game", stat
        con = constant([t for t in early(k) if t["p1"] >= REGULAR[k]], False); K, rates = group_rates([t for t in early(k) if t["p1"] >= REGULAR[k]], *k)
        for name in ("regular", "all"):
            use = [t for t in late(k) if name == "all" or t["p1"] >= REGULAR[k]]
            ds = []
            for t in use:
                fg, xp = both(t, f)
                ds.append(cp.Counts(cp.points(fg, xp, (f["rf"], f["rx"])) if stat == KICK[0] else cp.nb(fg, f["rf"]) if stat == KICK[1] else cp.nb(xp, f["rx"])))
            judge("TEST " + name, *k, use, np.array([x.middle() for x in ds]), lambda i, line: 1 - ds[i].at_most(math.floor(line)), False, con, K, rates)

    # ---- touchdowns
    CACHE = {}

    def td_games(t, kind, whole):
        u, v = cp.TD[kind]
        got = CACHE.setdefault((t["event"], t["player"]), {})
        if (kind, whole) not in got:                        # every game he took part in; no carry or no catch in it is 0 of them
            got[kind, whole] = ([(s.get(u, 0), s.get(v, 0)) for s in t["acts"]][:20] if whole else
                                [(p["stats"][u], p["stats"].get(v, 0)) for p in t["seen"] if u in p["stats"]][:20])
        return got[kind, whole]
    prior = {}
    for whole in (True, False):
        for kind, (u, v) in cp.TD.items():
            cell = collections.defaultdict(list)
            for t in early(("full_game", "rush_rec_td")):
                g = td_games(t, kind, whole)
                if g:
                    cell[t["role"]].append(g[0])
            prior[kind, whole] = {w: (round(sum(a for a, _ in x) / len(x), 3), round((sum(b for _, b in x) + .5) / (sum(a for a, _ in x) + 10), 4)) for w, x in cell.items() if len(x) >= 40}
            prior[kind, whole]["X"] = (lambda x: (round(sum(a for a, _ in x) / len(x), 3), round((sum(b for _, b in x) + .5) / (sum(a for a, _ in x) + 10), 4)))([z for x in cell.values() for z in x])
    say("touchdown averages (plays, a play)", {f"{k}:{w}": v for (k, w), v in prior.items()})

    def expect(t, kind, whole, f):
        g = td_games(t, kind, whole)
        p = prior[kind, whole]
        side = "rush" if kind == "rush" else "pass"
        x = cp.rate(g, p.get(t["role"]) or p["X"], f, t["td"][side][1].get(t["opp"], 1.), t["mis"])
        return x and x[1]
    TDG = {"h": (4, 8, 16, 40), "k": (.5, 1, 2, 4), "m": (10, 20, 40, 80, 160, 320)}
    TDO = {"g": (.25, .5, .75, 1.), "mis": (-.15, .15, .3, .45, .6)}

    def fit_td(E, kind, whole):
        y = np.array([t["y"] for t in E]).astype(int)

        def score(f):
            m = np.array([expect(t, kind, whole, f) or 1e-4 for t in E])
            return float(np.log(np.maximum(nb_p(m, f["r"], 12)[np.arange(len(y)), np.minimum(y, 11)], 1e-6)).mean())
        f, _ = search({"h": 16, "k": 1, "m": 80, "g": 0, "mis": 0, "r": 20}, dict(TDG, r=(1, 2, 4, 8, 60)), score)
        f, best = search(f, TDO, score, .001)
        return f, best
    F = {}
    anyone = early(("full_game", "rush_rec_td"))
    for kind, v in (("rush", "rush_td"), ("rec", "rec_td")):
        E = [dict(t, y=0) for t in anyone]
        for t, r in zip(E, anyone):
            t["y"] = r["now"].get(v, 0)
        F[kind, True], best = fit_td(E, kind, True)
        say("FIT touchdowns, any game", kind, len(E), F[kind, True], round(best, 4))
    out["td"]["any"] = {k: F[k, True] for k in ("rush", "rec")}

    def any_td(t):
        a, b = expect(t, "rush", True, F["rush", True]), expect(t, "rec", True, F["rec", True])
        return None if a is None or b is None else a + b
    k = "full_game", "rush_rec_td"
    E = [(t, any_td(t)) for t in early(k)]; E = [(t, m) for t, m in E if m]
    y, m = np.array([t["y"] for t, _ in E]).astype(int), np.array([m for _, m in E])
    R = max((float(np.log(np.maximum(nb_p(m, r, 12)[np.arange(len(y)), np.minimum(y, 11)], 1e-6)).mean()), r) for r in (1, 2, 4, 8, 20, 60))[1]
    out["td"]["r"] = R
    say("FIT any touchdown r", R, "mean said", round(float(m.mean()), 4), "was", round(float(y.mean()), 4))

    def td_test(k, value, r):
        E = [t for t in early(k) if t["p1"] >= TDMIN]
        con = constant(E, True); K, rates = group_rates(E, *k)
        for name in ("regular", "all"):
            use = [(t, value(t)) for t in late(k) if name == "all" or t["p1"] >= TDMIN]
            use = [(t, m) for t, m in use if m]
            ms = np.array([m for _, m in use])
            judge("TEST " + name, *k, [t for t, _ in use], ms, lambda i, line: 1 - sum(cp.nb(ms[i], r)[:math.floor(line) + 1]), True, con, K, rates)
    td_test(k, any_td, R)
    for stat, kind in PTD.items():
        full = "full_game", stat
        if full not in T:
            src = early(("first_half", stat))                # throws: the box of the same game
            E = [dict(t, y=t["now"].get(stat, 0)) for t in src]
        else:
            E = early(full)
        E = [t for t in E if len(td_games(t, kind, False)) >= 3]
        F[kind, False], best = fit_td(E, kind, False)
        f = F[kind, False]
        out["td"][stat] = f
        say("FIT", stat, len(E), f, round(best, 4))
        if full in T:
            td_test(full, lambda t: expect(t, kind, False, f), f["r"])
        for scope in ("q1", "first_half"):
            k = scope, stat
            E = [(t, expect(t, kind, False, f)) for t in early(k)]; E = [(t, m) for t, m in E if m]
            y, m = np.array([t["y"] for t, _ in E]).astype(int), np.array([m for _, m in E])
            s = float(y.sum() / m.sum())
            r = max((float(np.log(np.maximum(nb_p(m * s, r, 12)[np.arange(len(y)), np.minimum(y, 11)], 1e-6)).mean()), r) for r in (1, 2, 4, 8, 20, 60))[1]
            out["td"][f"{scope}:{stat}"] = {"s": round(s, 3), "r": r}
            say("FIT share", scope, stat, len(E), round(s, 3), "r", r)
            td_test(k, lambda t: (lambda q: q and q * s)(expect(t, kind, False, f)), r)

    # ---- first scorer
    k = "full_game", "first_td_scorer"
    means = {}

    def game_total(t):
        g = 0.
        for side in ("pass", "rush"):
            if (t["start"], side) not in means:
                cut = at(t["start"] + "T00:00:00Z") - D.timedelta(hours=12)
                v = [y for (s, _, _, _, sd), y in tdr.games if sd == side and s <= cut]
                means[t["start"], side] = sum(v) / max(1, len(v))
            off, dfn = t["td"][side]
            for a, b in ((t["me"], t["opp"]), (t["opp"], t["me"])):
                g += means[t["start"], side] * off.get(a, 1.) * dfn.get(b, 1.)
        return g

    def chances_of(ts, q):
        game = collections.defaultdict(list)
        for t in ts:
            m = any_td(t)
            if m:
                game[t["event"]].append((m, t))
        got = []
        for ev, x in game.items():
            x.sort(key=lambda z: -z[0]); x = x[:14]
            p = cp.first_scorers({t["player"]: m for m, t in x}, game_total(x[0][1]), q)
            assert sum(p.values()) <= 1.000001
            got += [(t, p[t["player"]]) for _, t in x]
        return got
    best = None
    for q in (.8, .85, .9, .95, 1.):
        g = chances_of(early(k), q)
        s = float(np.mean([math.log(p if t["y"] else 1 - p) for t, p in g]))
        best = max(best or (-9, 0), (s, q))
    q = best[1]
    out["td"]["first"] = q
    g = chances_of(early(k), q)
    say("FIT first scorer", len(g), q, "said", round(sum(p for _, p in g) / len(g), 4), "was", round(float(np.mean([t["y"] for t, _ in g])), 4))
    E = [t for t, _ in g]
    con = constant(E, True); K, rates = group_rates(E, *k)
    g = chances_of(late(k), q)
    for name, use in (("regular", [x for x in g if x[0]["p1"] >= .04]), ("all", g)):
        ms = np.array([p for _, p in use])
        judge("TEST " + name, *k, [t for t, _ in use], ms, lambda i, line: float(ms[i]), True, con, K, rates)
        y, old = np.array([t["y"] for t, _ in use]), np.clip([t["p1"] for t, _ in use], .005, .995)
        ll = lambda p: -np.log(np.where(y > 0, p, 1 - p))
        d, i = boot([t["event"] for t, _ in use], ll(ms) - ll(old))
        say("TEST", name, "first scorer log loss minus history-p1 as a chance", round(d, 4), i)
    say("FITTED", json.dumps(out))
    last = tdr.day(at(END + "T00:00:00Z"))
    means_end = {s: round(float(np.mean([y for (_, _, _, _, sd), y in tdr.games if sd == s])), 3) for s in ("pass", "rush")}
    say("TD AVERAGE", json.dumps(means_end))
    line = json.dumps({t: [round(last[x][i].get(t, 1.), 3) for x in ("pass", "rush") for i in (0, 1)] for t in tdr.teams if t.isdigit()}, separators=(",", ":"))
    for i in range(0, len(line), 3000):
        say("TDTEAMS", i // 3000, line[i:i + 3000])
    say("CMP", json.dumps(fits["cmp"]))


if __name__ == "__main__":
    main(*sys.argv[1:3])
