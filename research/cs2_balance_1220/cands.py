"""cs2-balance-1220 candidates (PREREG section 1): MB-1 match kill balance (+ L0 control), F-L10 last-10 blend, H-core roster-core
head-to-head blend. Pure functions over the HLTV history (hist_maps.pkl) - every input is read strictly before the match day."""
from __future__ import annotations

import bisect
import math
import os
import sys
from collections import defaultdict
from datetime import date

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, REPO)

import cm1  # noqa: E402
import h2h_core  # noqa: E402

RP, RPM = cm1.K["rounds_prior"], cm1.K["rounds_prior_maps"]       # 21.74, 10 (PREREG section 1)
assert RP == 21.74 and RPM == 10
ALPHAS = [round(0.1 * i, 1) for i in range(11)]
TAUS = [1, 2, 3, 5, 8, 13, 21, 34, 55, 89, 144, 233, math.inf]
C_KILLS = 1.4756515691194962
WIN = 365
LINEUP_DAYS = h2h_core.LINEUP_DAYS          # 60
assert LINEUP_DAYS == 60 and h2h_core.MIN_CORE == 3 and h2h_core.LINEUP == 5


def trpm(r, w):
    return (r + RP * RPM) / (w + RPM)


# ------------------------------------------------------------------------------------------------ history index
class Hist:
    """Indexes of the HLTV history (any scoreboard; a player's kills must be present on the maps used)."""

    def __init__(self, h: pd.DataFrame):
        x = h[["matchid", "number", "playerid", "teamid", "oppid", "k", "day", "lan"]]
        # (match, team) -> {player: maps}; team -> sorted [(day, match)]; player -> sorted [(day, match, team)]
        self.mt = defaultdict(lambda: defaultdict(int))
        for m, t, p in zip(x.matchid.values, x.teamid.values, x.playerid.values):
            self.mt[(int(m), int(t))][int(p)] += 1
        tm = x.groupby(["teamid", "matchid"]).day.first().reset_index()
        self.team = defaultdict(list)
        for t, m, d in zip(tm.teamid.values, tm.matchid.values, tm.day.values):
            self.team[int(t)].append((int(d), int(m)))
        for t in self.team:
            self.team[t].sort()
        self.team_days = {t: [v[0] for v in vs] for t, vs in self.team.items()}
        ps = x.groupby(["playerid", "matchid"]).agg(day=("day", "first"), teamid=("teamid", "first")).reset_index()
        self.pser = defaultdict(list)
        for p, m, d, t in zip(ps.playerid.values, ps.matchid.values, ps.day.values, ps.teamid.values):
            self.pser[int(p)].append((int(d), int(m), int(t)))
        for p in self.pser:
            self.pser[p].sort()
        self.pser_days = {p: [v[0] for v in vs] for p, vs in self.pser.items()}
        # usable series: Map 1 and Map 2 both played with kills recorded -> (day, match, k12, lan, opp team)
        y = x[x.number.isin([1, 2]) & x.k.notna()]
        g = y.groupby(["playerid", "matchid"]).agg(n=("number", "nunique"), k12=("k", "sum"), day=("day", "first"),
                                                     lan=("lan", "first"), opp=("oppid", "first")).reset_index()
        g = g[g.n == 2]
        self.use = defaultdict(list)
        for p, m, k, d, lan, o in zip(g.playerid.values, g.matchid.values, g.k12.values, g.day.values, g.lan.values, g.opp.values):
            lan_ = None if lan is None or (isinstance(lan, float) and math.isnan(lan)) else bool(lan)
            self.use[int(p)].append((int(d), int(m), float(k), lan_, int(o)))
        for p in self.use:
            self.use[p].sort()
        self.use_days = {p: [v[0] for v in vs] for p, vs in self.use.items()}
        self._core = {}

    # -------------------------------------------------------------------------------------- usable series of one or more ids
    def usable(self, pids, day):
        seen, out = set(), []
        for p in pids:
            v = self.use.get(int(p))
            if not v:
                continue
            ds = self.use_days[int(p)]
            for s in v[bisect.bisect_left(ds, day - WIN):bisect.bisect_left(ds, day)]:
                if s[1] not in seen:
                    seen.add(s[1])
                    out.append(s)
        return out

    def l10(self, pids, day, lan):
        """F-L10 (PREREG): last 10 usable series in the 365 days before the match day, newest first (date, then match id); only
        tonight's environment when it is known and he has >= 5 usable series there. -> (L10, n)"""
        s = self.usable(pids, day)
        if lan is not None:
            e = [v for v in s if v[3] is not None and v[3] == bool(lan)]
            if len(e) >= 5:
                s = e
        s = sorted(s, key=lambda v: (v[0], v[1]), reverse=True)[:10]
        if not s:
            return None, 0
        return sum(v[2] for v in s) / len(s), len(s)

    # -------------------------------------------------------------------------------------- opponent's current five
    def core(self, opp, day):
        key = (int(opp), int(day))
        if key in self._core:
            return self._core[key]
        out = None
        v = self.team.get(int(opp))
        if v:
            i = bisect.bisect_left(self.team_days[int(opp)], day) - 1
            if i >= 0:
                d0 = v[i][0]
                # newest series before the match day: the largest (date, match id) dated before it
                cand = [w for w in v[:i + 1] if w[0] == d0]
                d0, m0 = max(cand)
                if d0 >= day - LINEUP_DAYS:
                    ids = h2h_core.current_lineup(list(self.mt[(m0, int(opp))].items()))
                    if ids:
                        newest = []
                        for p in ids:
                            ps = self.pser.get(int(p)) or []
                            j = bisect.bisect_left(self.pser_days.get(int(p), []), day) - 1
                            if j >= 0:
                                dd = ps[j][0]
                                cs = [w for w in ps[:j + 1] if w[0] == dd]
                                dn, mn, tn = max(cs)
                                newest.append((p, tn, date.fromordinal(dn).isoformat(), mn))
                        moved = h2h_core.moved_players(newest, int(opp), date.fromordinal(d0).isoformat(), m0)
                        out = h2h_core.live_lineup(ids, moved)
        self._core[key] = out
        return out

    def hcore(self, pids, opp, day):
        """H-core (PREREG): his usable series in the 365 days before the match day in which >= 3 of the opponent's current five
        played on the side against him. -> (H, n_h)"""
        five = self.core(opp, day)
        if not five:
            return None, 0
        s = self.usable(pids, day)
        rows = [(m, o, "", date.fromordinal(d).isoformat(), list(self.mt.get((m, o), {}).keys())) for d, m, k, lan, o in s]
        cm = h2h_core.core_matches(rows, five)
        ks = [k for d, m, k, lan, o in s if m in cm and cm[m]["side"] == o]
        if not ks:
            return None, 0
        return sum(ks) / len(ks), len(ks)


def blend(lam, x, n, tau):
    """lam + n/(n+tau) (x - lam); tau = inf or n = 0 -> lam."""
    if not n or x is None or math.isinf(tau):
        return lam
    return lam + n / (n + tau) * (x - lam)


def mb1(lam, m, alpha):
    return lam * m ** alpha


# ------------------------------------------------------------------------------------------------ scoring helpers
def kills_logp(y, lam, c=C_KILLS):
    """log P(y) under perf.kills_pmf(lam, '12', c) (discretised normal conditioned on >= 0, support 0..int(lam + 8 sd) + 1),
    vectorised; telescoped normaliser. Outside the support: log(1e-12)."""
    from scipy.special import ndtr
    lam = np.asarray(lam, float)
    y = np.asarray(y, float)
    sd = c * np.sqrt(np.maximum(lam, 1.0))
    K = np.floor(lam + 8 * sd) + 1
    tot = ndtr((K + 0.5 - lam) / sd) - ndtr((-0.5 - lam) / sd)
    p = (ndtr((y + 0.5 - lam) / sd) - ndtr((y - 0.5 - lam) / sd)) / tot
    p = np.where((y < 0) | (y > K), 0.0, p)
    return np.log(np.maximum(p, 1e-12))
