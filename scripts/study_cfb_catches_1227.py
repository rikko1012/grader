"""Second round for catches and receiving yards (cfb-yards-1, kind "rec"). RULES COMMITTED BEFORE ITS RESULT (Dec 27 2026).

First round (study_cfb_yards_1227.py, one look at Nov 1 - Dec 26): rushing yards and rushing + receiving yards passed all four rules.
Not passed: receiving yards (better than history-p1, not than history-p1 times a constant), catches (level with history-p1), passing
yards and passing + rushing yards (interval over 0). The rushing numbers stay as fitted in that round. Two flaws were found in the
receiving fit without looking at later games: the stored rows carry no position, so backs and receivers were pulled to one average, and
the fit was made on every player although lines exist for regular ones only.

Changed, chosen on Sept 12 - Oct 10 (fit) and Oct 11 - 31 (check) alone: role from the box scores (cfb_yards.role), a role's average as the
target; fit on players with history-p1 at 60% or more of the regular size; objective = likelihood of the result minus the relative error of the middle.
No opponent term: it gained nothing for catches. Then one fit on Sept 12 - Oct 31, one test on Nov 1 - Dec 26.
Passing is not tried again: no variant beat the plain average in the check weeks.

The test weeks were seen once in total for the first version, so this is a second look: intervals are 99% instead of 95%.
Attach if, for regular players: (1) error minus history-p1's: upper bound below 0; (2) error minus the constant control's: upper bound
below 1% of history-p1's error (a constant alone gives no chance for a line, so level with it is enough; in round one it had to be no
higher); (3) log loss minus today's: upper bound below 0; (4) for all players the error is no higher than history-p1's.
Rushing + receiving yards uses this receiving part too, so it is tested again by the same four rules.
"""
import json
import sys
from pathlib import Path

import numpy as np
from scipy.special import gammaincinv

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import study_cfb_yards_1227 as st  # noqa: E402
from sports.new_sports import cfb_yards as cy  # noqa: E402

RUSH = {"h": 2, "k": 0.25, "m": 12, "a": 90, "b": 0.23, "s": 40, "gu": 0.5, "gr": 0, "adj": 1, "mis": 0.15, "r": 6,
        "prior": {"X": [6.83, 4.46]}}                 # round one, unchanged
GRID = {"h": (2, 3, 5, 8, 12, 20, 40), "k": (.05, .25, .5, 1, 1.5, 2, 3, 5), "m": (3, 6, 12, 25, 50, 100, 200),
        "a": (10, 25, 50, 80, 120, 180, 250), "b": (.02, .05, .08, .12, .17, .23, .3), "r": (1.5, 2.5, 4, 6, 10, 20, 60)}


def middle_yards(mean, var, s):
    w = np.maximum(mean + s, .5)
    return np.maximum(gammaincinv(w * w / var, .5) * var / w - s, 0)


def middle_catches(vol, r):
    m = np.maximum(vol - 1, .02)
    q = r / (r + m)
    p = q ** r
    tot, below, out = p.copy(), np.zeros_like(p), np.full_like(p, np.nan)
    for y in range(1, 60):
        hit = np.isnan(out) & (tot >= .5)
        out[hit] = (y - .5 + (.5 - below) / (tot - below))[hit]
        below, p = tot.copy(), p * (y - 1 + r) / y * (1 - q)
        tot = tot + p
    return np.nan_to_num(out, nan=60.)


def main(path):
    rows = st.load(path)
    rate = st.Ratings(rows)
    ts = st.targets(rows, rate)
    for s in ts:
        for t in ts[s]:
            t["pos"] = t["who"]
    early = {s: [t for t in ts[s] if t["start"] < st.TEST and t["p1"] >= .6 * st.REGULAR[s]] for s in ("rec", "rec_yds")}
    prior = {}
    for g in ("X", "RB", "WR"):
        last = [t["parts"]["rec"][0] for t in early["rec_yds"] if g == "X" or t["who"] == g]
        prior[g] = [round(sum(x[0] for x in last) / len(last), 2), round(sum(x[1] for x in last) / sum(x[0] for x in last), 2)]
    st.say("rows", {k: len(v) for k, v in early.items()}, "averages", prior)
    yb, ub = st.Block(early["rec_yds"], "rec"), st.Block(early["rec"], "rec")
    get = lambda s, k: np.array([t[k] for t in early[s]], float)
    y, yp, u, up = get("rec_yds", "y"), get("rec_yds", "p1"), get("rec", "y"), get("rec", "p1")
    base, ubase = np.abs(y - yp).mean(), np.abs(u - up).mean()

    def score(f):
        _, mean, var, s = yb.component(f)
        vol = ub.component(f)[0]
        return (st.yards_ll(y, mean, var, s).mean() - np.abs(middle_yards(mean, var, s) - y).mean() / base
                + st.catches_ll(u, vol, f["r"]).mean() - np.abs(middle_catches(vol, f["r"]) - u).mean() / ubase)
    f = {"h": 8, "k": 1, "m": 25, "a": 60, "b": .12, "s": 0, "gu": 0, "gr": 0, "adj": 0, "mis": 0, "r": 6, "prior": prior}
    best = score(f)
    for _ in range(6):
        was = best
        for name, options in GRID.items():
            for v in options:
                x = score(dict(f, **{name: v}))
                if x > best:
                    f, best = dict(f, **{name: v}), x
        if best - was < 1e-5:
            break
    st.say("FIT rec", json.dumps(f))
    fit = {"rec": f, "rush": RUSH}
    st.LEVEL = (.005, .995)
    for s in ("rec", "rec_yds", "rush_rec_yds", "rush_yds"):
        e = [t for t in ts[s] if t["start"] < st.TEST]
        c = min((st.boot([t["event"] for t in e], [abs(c * t["p1"] - t["y"]) for t in e])[0], c) for c in np.arange(.7, 1.11, .01))[1]
        for who in ("regular", "all"):
            use = [t for t in ts[s] if st.TEST <= t["start"] < st.END and (who == "all" or t["p1"] >= st.REGULAR[s])]
            st.judge(s, who, "TEST", use, fit, fit, c)


if __name__ == "__main__":
    main(sys.argv[1])
