"""Walk-forward study for cfb-yards-1. THE RULES BELOW WERE COMMITTED BEFORE THE FIRST RESULT (Dec 27 2026).

Data     the preserved ESPN college box scores (artifact history-cfb of the "Sport history backfill" run), read in a GitHub job. The log gets
         sums, errors and fitted numbers only: no player, no line, no projection of one player.
Row      latest stored revision per player and game, full game. A row counts for a stat where the box lists that stat (so catches >= 1).
Before   a player's games that started 24 h or more before the target; team ratings from games started 12 h or more before that UTC day.
         The history was backfilled in December, so this is a retrospective replay, not a stored pregame record.
Baseline history_point.estimate (history-p1) on the same 3 to 20 games: what members see today. It must first give the Dec 17 table
         (Nov 1 - Dec 11, all players, error averaged within a game, then over games): pass_rush_yds 75.93, pass_yds 69.07,
         rush_yds 23.17, rec 1.27, rec_yds 20.73, rush_rec_yds 36.43.
Fit      targets before Nov 1 2026 only. Coordinate search on the likelihood of the results. Opponent, adj and mismatch start at "off" and
         are kept only where the fit weeks' likelihood improves by .001 a row or more. Position averages: games before Nov 1.
Test     Nov 1 - Dec 26 2026, once. No setting is changed after this look.
Error    absolute error of the middle, averaged within a game and then over games; interval: 2,000 resamples of whole games, 95%.
Players  "regular": history-p1 at least rec 1.8, rec_yds 20, rush_yds 20, pass_yds 130, rush_rec_yds 30, pass_rush_yds 150 (the size of the
         lines apps offer; 5% of the Dec 27 lines lie below). "all": everyone.
Control  history-p1 times one constant per stat, the constant with the least error in the fit weeks. An average of right-skewed results
         is too high for absolute error; the candidate has to beat that cheap correction as well.
Chances  lines: half numbers next to .7, .85, 1 and 1.15 times history-p1, and four fixed lines per stat where .4 to 1.7 times history-p1.
         Shown chance: the distribution's log-odds times .46 (cfb_role.PULL). Against grade_every's own-form chance that members see
         now. Log loss and Brier, averaged within a game. Raw calibration (slope of result on log-odds) is reported too.
Attach   a stat is attached only if, for regular players in the test weeks, (1) error minus history-p1's has an upper bound below 0,
         (2) error is no higher than the control's, (3) log loss minus today's has an upper bound below 0, and (4) for all players
         the error is no higher than history-p1's. Otherwise members keep what they have.
After    AN INDEPENDENT CHECK (Dec 27 2026) reproduced the numbers and added two limits. Under an average of 20 yards the new number was the
the look worse one for both stats, so the average stays there. rush_rec_yds is NOT attached: a game without a carry or without a catch was left out
         (39% of the regular players' games), so its number stands too high; with them only 42% of games end above it.
         Next look at rush_rec_yds, written down before any later game: where the box is complete and lists him in one of rushing, receiving and
         passing, a category that lists other players of his team but not him is a real 0 (played, no carry); where his team's category is
         missing altogether the game stays out. Games from Dec 28 2026 on, once, when 150 have results, settings of Dec 27, rules (1) - (4)
         and as (5) 47 to 53% of the results above the middle. Until then the average stays.
Lines    real settled lines are not in this job. scripts/judge_cfb_yards_1227.py does that locally if the history file is allowed there.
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
from sports.new_sports import cfb_yards as cy  # noqa: E402

STATS = tuple(cy.PARTS)
REGULAR = {"rec": 1.8, "rec_yds": 20, "rush_yds": 20, "pass_yds": 130, "rush_rec_yds": 30, "pass_rush_yds": 150}
FIXED = {"rec": (1.5, 2.5, 3.5, 5.5), "rec_yds": (19.5, 33.5, 51.5, 76.5), "rush_yds": (21.5, 43.5, 69.5, 94.5),
         "pass_yds": (164.5, 211.5, 249.5, 293.5), "rush_rec_yds": (21.5, 50.5, 70.5, 108.5), "pass_rush_yds": (166.5, 219.5, 261.5, 318.5)}
FIT_FROM, TEST, CHECK_TO, END = "2026-09-12", "2026-11-01", "2026-12-12", "2026-12-27"
PULL = .46
LEVEL = (.025, .975)
UTC = D.timezone.utc
rng = np.random.default_rng(1227)


def say(*a):
    print(">>", *a, flush=True)


def at(s):
    return D.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(UTC)


def value(stats, stat):
    if stat == "rush_rec_yds":
        return stats["rush_yds"] + stats["rec_yds"] if "rush_yds" in stats and "rec_yds" in stats else None
    if stat == "pass_rush_yds":
        return stats["pass_yds"] + stats["rush_yds"] if "pass_yds" in stats and "rush_yds" in stats else None
    return stats.get(stat)


def load(path):
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    last = {}
    for ev, pl, pay in con.execute("select event,player,payload from observations where scope='full_game' order by observed,rowid"):
        last[ev, pl] = pay
    out = []
    for (ev, pl), pay in last.items():
        r = json.loads(pay)
        c = r["context"]
        if not c.get("completed") or c.get("did_not_play"):
            continue
        out.append({"event": ev, "player": pl, "start": at(r["start"]), "iso": r["start"], "team": r["team"],
                    "opp": str(c.get("opponent_id") or ""), "pos": "X", "stats": r["stats"]})
    out.sort(key=lambda r: (r["start"], r["event"], r["player"]))
    return out


class Ratings:
    """off and def of every team, per side of the ball, as known on a day. One number each, shrunk with K games toward 1."""
    K = 3.

    def __init__(self, rows):
        ids = {}
        for r in rows:                                  # a player's opponent_id is the other side's own id
            ids.setdefault(r["event"], {})[r["team"]] = r["opp"]
        tot = collections.Counter()
        for r in rows:
            mine = [o for t, o in ids[r["event"]].items() if t != r["team"]]
            if len(mine) != 1:
                continue
            for side, stat in (("pass", "pass_yds"), ("rush", "rush_yds")):
                if stat in r["stats"]:
                    tot[r["start"], r["event"], mine[0], r["opp"], side] += r["stats"][stat]
        self.games = sorted(tot.items())
        self.teams = sorted({k[2] for k in tot} | {k[3] for k in tot})
        self.at = {}

    def day(self, start):
        day = start.date()
        if day in self.at:
            return self.at[day]
        cut = D.datetime(day.year, day.month, day.day, tzinfo=UTC) - D.timedelta(hours=12)
        out = {}
        for side in ("pass", "rush"):
            g = [(a, b, max(y, 0.)) for (s, _, a, b, sd), y in self.games if sd == side and s <= cut]
            off, dfn = collections.defaultdict(lambda: 1.), collections.defaultdict(lambda: 1.)
            mean = sum(y for *_, y in g) / max(1, len(g))
            for _ in range(12):
                num, den = collections.Counter(), collections.Counter()
                for a, b, y in g:
                    num[a] += y; den[a] += mean * dfn[b]
                off.update({t: (num[t] + self.K * mean) / (den[t] + self.K * mean) for t in den})
                num, den = collections.Counter(), collections.Counter()
                for a, b, y in g:
                    num[b] += y; den[b] += mean * off[a]
                dfn.update({t: (num[t] + self.K * mean) / (den[t] + self.K * mean) for t in den})
            out[side] = dict(off), dict(dfn)
        self.at[day] = out
        return out


def targets(rows, rate, all_rows=None):
    """Per stat: the arrays the vectorised formula needs. Same definitions as cfb_yards.component (checked against it below)."""
    by = collections.defaultdict(list)
    ids = collections.defaultdict(dict)
    for r in all_rows or rows:
        ids[r["event"]][r["team"]] = r["opp"]
    out = {s: [] for s in STATS}
    for r in rows:
        prior = by[r["player"]]
        if r["start"] >= at(FIT_FROM + "T00:00:00Z"):
            seen = [p for p in reversed(prior) if p["start"] <= r["start"] - D.timedelta(hours=24)]
            for s in STATS:
                y = value(r["stats"], s)
                if y is None:
                    continue
                sample = [(p["event"], p["iso"], value(p["stats"], s)) for p in seen if value(p["stats"], s) is not None][:20]
                p1 = hp.estimate(sample, r["event"], before=r["iso"])
                if not p1:
                    continue
                parts = {}
                for k in cy.PARTS[s]:
                    u, v = cy.KINDS[k]
                    parts[k] = [(p["stats"][u], p["stats"][v], p["opp"]) for p in seen if u in p["stats"] and v in p["stats"]][:20]
                if any(len(g) < 3 for g in parts.values()):
                    continue
                mine = [o for t, o in ids[r["event"]].items() if t != r["team"]]
                rt = rate.day(r["start"])
                strong = lambda t, o: sum(math.log(rt[x][0].get(t, 1.) * rt[x][1].get(o, 1.)) for x in ("pass", "rush")) / 2
                mis = strong(mine[0], r["opp"]) - strong(r["opp"], mine[0]) if len(mine) == 1 else 0.
                out[s].append({"y": y, "p1": p1["projection"], "event": r["event"], "player": r["player"], "start": r["iso"][:10], "pos": r["pos"],
                               "opp": r["opp"], "parts": parts, "mis": mis, "rt": rt, "who": cy.role([p["stats"] for p in seen])})
        prior.append(r)
    return out


class Block:
    """One kind's games of many targets as arrays."""

    def __init__(self, ts, kind):
        n = len(ts)
        side = "rush" if kind == "rush" else "pass"
        self.u, self.y, self.o, self.ok = np.zeros((n, 20)), np.zeros((n, 20)), np.ones((n, 20)), np.zeros((n, 20))
        self.now = np.ones(n)
        for i, t in enumerate(ts):
            dfn = t["rt"][side][1]
            for j, (u, y, opp) in enumerate(t["parts"][kind]):
                self.u[i, j], self.y[i, j], self.o[i, j], self.ok[i, j] = u, y, dfn.get(opp, 1.), 1.
            self.now[i] = dfn.get(t["opp"], 1.)
        self.pos = [t["pos"] for t in ts]
        self.mis = np.array([t["mis"] for t in ts])

    def component(self, f):
        w = self.ok * 2. ** (-np.arange(20) / f["h"])
        o = self.o if f["adj"] else np.ones_like(self.o)
        vol0, per0 = np.array([f["prior"].get(p) or f["prior"]["X"] for p in self.pos]).T
        su, sy = (w * self.u / o ** f["gu"]).sum(1), (w * self.y / o ** (f["gu"] + f["gr"])).sum(1)
        vol = (su + f["k"] * vol0) / (w.sum(1) + f["k"]) * self.now ** f["gu"] * np.exp(f["mis"] * self.mis)
        per = (sy + f["m"] * per0) / (su + f["m"]) * self.now ** f["gr"]
        mean = vol * per
        return vol, mean, f["a"] * vol + f["b"] * mean ** 2, f["s"]


def yards_ll(y, mean, var, s):
    wide = np.maximum(mean + s, .5)
    k, th = wide ** 2 / var, var / wide
    lo, hi = np.maximum((y - .5 + s) / th, 0), np.maximum((y + .5 + s) / th, 0)
    return np.log(np.maximum(gammainc(k, hi) - gammainc(k, lo), 1e-6))


def catches_ll(y, vol, r):
    m, x = np.maximum(vol - 1, .02), y - 1
    return gammaln(x + r) - gammaln(r) - gammaln(x + 1) + r * np.log(r / (r + m)) + x * np.log(m / (r + m))


GRID = {"h": (2, 3, 5, 8, 12, 20, 40), "k": (.25, .5, 1, 2, 3, 5, 8), "m": (3, 6, 12, 25, 50, 100, 200, 400),
        "a": (10, 20, 40, 60, 90, 130, 180, 250), "b": (.02, .05, .08, .12, .17, .23, .3, .4), "s": (0, 3, 6, 10, 15, 25, 40),
        "r": (1.5, 2.5, 4, 6, 10, 20, 60)}
OPP = {"gu": (0, .25, .5, .75, 1.), "gr": (0, .25, .5, .75, 1.), "adj": (0, 1), "mis": (-.3, -.15, 0, .15, .3, .45)}


def fit_kind(kind, ts_y, ts_u, prior):
    """The kind's own yards stat drives everything but r (catches)."""
    yb, y = Block(ts_y, kind), np.array([t["y"] for t in ts_y])
    f = {"h": 8, "k": 1, "m": 25, "a": 60, "b": .12, "s": 6, "gu": 0, "gr": 0, "adj": 0, "mis": 0, "r": 6, "prior": prior}

    def score(f):
        got = yards_ll(y, *yb.component(f)[1:]).mean()
        if ts_u:
            got += catches_ll(uy, ub.component(f)[0], f["r"]).mean()
        return got
    for i in range(0, len(ts_y), max(1, len(ts_y) // 40)):       # the arrays and the shipped formula are the same numbers
        t, g = ts_y[i], dict(f, gu=.5, gr=.25, adj=1, mis=.15)
        one = cy.component(kind, t["parts"][kind], t["pos"], t["opp"], {kind: g}, lambda o, sd: t["rt"][sd][1].get(o, 1.), t["mis"])
        assert all(abs(float(a[i]) - b) < 1e-6 for a, b in zip(yb.component(g)[:3], one))
    if ts_u:
        ub, uy = Block(ts_u, kind), np.array([t["y"] for t in ts_u])

    def search(f, grid, gain):
        best = score(f)
        for _ in range(6):
            start = best
            for name, options in grid.items():
                if name == "r" and not ts_u:
                    continue
                for v in options:
                    g = dict(f, **{name: v})
                    if (g["s"] and kind == "rec") or v == f[name]:
                        continue
                    x = score(g)
                    if x > best + gain:
                        f, best = g, x
            if best - start < 1e-5:
                break
        return f, best
    if kind == "rec":
        f["s"] = 0
    f, plain = search(f, GRID, 0)
    say(kind, "without opponent: likelihood", round(plain, 4), {k: v for k, v in f.items() if k != "prior"})
    f, with_opp = search(f, OPP, .001)
    f, final = search(f, GRID, 0)
    say(kind, "with opponent: likelihood", round(with_opp, 4), "->", round(final, 4), {k: v for k, v in f.items() if k != "prior"})
    return f


def boot(event, diff):
    """Mean within a game, then over games, with a whole-game interval."""
    by = collections.defaultdict(list)
    for e, d in zip(event, diff):
        by[e].append(d)
    m = np.array([np.mean(v) for v in by.values()])
    b = m[rng.integers(0, len(m), (2000, len(m)))].mean(1)
    return float(m.mean()), [round(float(q), 4) for q in np.quantile(b, LEVEL)]


def main(path):
    rows = load(path)
    rate = Ratings(rows)
    ts = targets(rows, rate)
    pre = [r for r in rows if r["start"] < at(TEST + "T00:00:00Z")]
    prior = {}
    for kind, (u, v) in cy.KINDS.items():
        games = collections.Counter((r["player"]) for r in pre if u in r["stats"])
        prior[kind] = {}
        for g in ("X",):                            # the stored college rows carry no position
            use = [r["stats"] for r in pre if u in r["stats"] and games[r["player"]] >= 3 and (g == "X" or r["pos"] == g)]
            if len(use) >= 60:
                prior[kind][g] = round(sum(x[u] for x in use) / len(use), 2), round(sum(x[v] for x in use) / max(1, sum(x[u] for x in use)), 2)
    say("position averages (plays a game, yards a play)", json.dumps(prior))
    for s in STATS:
        chk = [t for t in ts[s] if TEST <= t["start"] < CHECK_TO]
        say("baseline check", s, len(chk), len({t["event"] for t in chk}), round(boot([t["event"] for t in chk], [abs(t["p1"] - t["y"]) for t in chk])[0], 2))
    early = {s: [t for t in ts[s] if t["start"] < TEST] for s in STATS}
    say("fit rows", {s: len(v) for s, v in early.items()})
    fit = {"rec": fit_kind("rec", early["rec_yds"], early["rec"], prior["rec"]), "rush": fit_kind("rush", early["rush_yds"], None, prior["rush"]),
           "pass": fit_kind("pass", early["pass_yds"], None, prior["pass"])}
    plain = {k: dict(f, gu=0, gr=0, adj=0, mis=0) for k, f in fit.items()}
    const = {}
    for s in STATS:
        e = early[s]
        const[s] = min((boot([t["event"] for t in e], [abs(c * t["p1"] - t["y"]) for t in e])[0], c) for c in np.arange(.7, 1.11, .01))[1]
    say("control constants", {k: round(float(v), 2) for k, v in const.items()})
    for s in STATS:
        for who in ("regular", "all"):
            for span, a, b in (("fit", FIT_FROM, TEST), ("TEST", TEST, END)):
                use = [t for t in ts[s] if a <= t["start"] < b and (who == "all" or t["p1"] >= REGULAR[s])]
                judge(s, who, span, use, fit, plain, const[s])
    last = rate.day(at(END + "T00:00:00Z"))
    say("teams rated", len(rate.teams), "spread of pass and rush defence", [round(float(np.std(list(last[x][1].values()))), 3) for x in ("pass", "rush")])
    say("FIT", json.dumps(fit))
    table = {t: [round(last[x][i].get(t, 1.), 3) for x in ("pass", "rush") for i in (1, 0)] for t in rate.teams if t.isdigit()}
    line = json.dumps(table, separators=(",", ":"))
    for i in range(0, len(line), 3000):
        say("TEAMS", i // 3000, line[i:i + 3000])


def judge(s, who, span, use, fit, plain, c):
    ev, y, p1 = [t["event"] for t in use], np.array([t["y"] for t in use], float), np.array([t["p1"] for t in use])

    def dists(f):
        out = []
        for t in use:
            rating = lambda opp, side: t["rt"][side][1].get(opp, 1.)
            parts = {k: cy.component(k, t["parts"][k], t["pos"], t["opp"], f, rating, t["mis"]) for k in cy.PARTS[s]}
            out.append(cy.distribution(s, parts, f))
        return out
    ds = dists(fit)
    mid, mid0 = np.array([d.middle() for d in ds]), np.array([d.middle() for d in dists(plain)])
    err = lambda x: np.abs(x - y)
    base = boot(ev, err(p1))[0]
    d1, i1 = boot(ev, err(mid) - err(p1)); d2, i2 = boot(ev, err(mid) - err(c * p1)); d3, i3 = boot(ev, err(mid) - err(mid0))
    say(span, s, who, "rows", len(use), "games", len(set(ev)), "| error today", round(base, 3), "new", round(base + d1, 3), "diff", round(d1, 3), i1,
        "| vs control", round(d2, 3), i2, "| vs no-opponent", round(d3, 3), i3,
        "| bias today/new", round(float((p1 - y).mean()), 2), round(float((mid - y).mean()), 2),
        "| share above new", round(float((y > mid).mean()), 3), "| mean bias", round(float(np.mean([(d.mean if hasattr(d, 'mean') else d.m + 1) for d in ds] - y)), 2),
        "| rmse today / new mean", round(float(np.sqrt(((p1 - y) ** 2).mean())), 2), round(float(np.sqrt(((np.array([(d.mean if hasattr(d, 'mean') else d.m + 1) for d in ds]) - y) ** 2).mean())), 2))
    E, raw, new, old, won = [], [], [], [], []
    for t, d in zip(use, ds):
        lines = {max(.5, math.floor(q * t["p1"]) + .5) for q in (.7, .85, 1., 1.15)} | {x for x in FIXED[s] if .4 <= x / max(t["p1"], .1) <= 1.7}
        for line in lines:
            p = min(.999, max(.001, cy.chances(d, line)[0]))
            z = math.log(p / (1 - p))
            z0 = (round(ge.typical(t["p1"], line, "cfb", s, ""), 2) - line) / ge.spread("cfb", s, max(line, .3), "")
            E.append(t["event"]); raw.append(z); new.append(PULL * z); old.append(ge.FORM * max(-1.5, min(1.5, z0))); won.append(t["y"] > line)
    raw, new, old, won = map(np.array, (raw, new, old, won))
    sig = lambda z: 1 / (1 + np.exp(-z))
    ll = lambda z: -np.log(np.where(won, sig(z), 1 - sig(z)))
    br = lambda z: (sig(z) - won) ** 2
    dl, il = boot(E, ll(new) - ll(old)); db, ib = boot(E, br(new) - br(old))
    slope = min((float(ll(k * raw).mean()), k) for k in np.arange(0, 1.61, .05))[1]
    say(span, s, who, "chances", len(won), "over won", round(float(won.mean()), 3), "| log loss today", round(boot(E, ll(old))[0], 4), "new", round(boot(E, ll(new))[0], 4),
        "diff", round(dl, 4), il, "| Brier diff", round(db, 4), ib, "| raw log loss", round(boot(E, ll(raw))[0], 4), "best pull", round(float(slope), 2),
        "| side right today/new", round(float(((old > 0) == won).mean()), 3), round(float(((new > 0) == won).mean()), 3))
    if span == "TEST":
        bins = [(round(float(lo), 1), int(k.sum()), round(float(sig(raw[k]).mean()), 3), round(float(won[k].mean()), 3))
                for lo in np.arange(0, 1, .1) for k in [(sig(raw) >= lo) & (sig(raw) < lo + .1)] if k.sum()]
        say("  raw chance by tenth (from, lines, said, came true)", bins)


if __name__ == "__main__":
    main(sys.argv[1])
