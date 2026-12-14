"""nmr-1: NBA points / rebounds / assists / threes = projected MINUTES x per-minute RATE, recorded prospectively in
SHADOW (sports/research/REGISTER.md A17; forward protocol opportunity-1214-v1). Not nrm-1 (the NFL rush / rec shadow in
nrm1.py): different module, tables (nmr1_*), switch (SPORTS_SHADOW_NMR1) and league.

    E[stat] = M x r_stat x (1 + theta_stat x x_stat) x c_stat
    M   minutes. Base m0 = frozen linear model on the player's own recent minutes (EW, half-life 5 played games), the
        trend (last 3 minus EW), the pregame ROLE (the starter flag of THIS game's lineup when the pregame archive has
        it observed at or before the forecast time, else his EW starter rate with the flag lineup_missing and the
        separately fitted no-lineup coefficients), rest (back-to-back, 3+ days). Then teammate redistribution: every
        rotation teammate DEFINITELY Out vacates pi x q minutes (q his EW minutes, pi the share of the team's recent
        games he played - the part his teammates' recent minutes do not already contain); a fitted fraction lambda of it
        moves to the remaining rotation players in proportion to their minutes, weighted kappa for the same position
        group; a player is capped at CAP minutes; everything else stays unassigned (deep bench).
        Conservation: sum(gains) + unassigned == vacated.
    r   the player's own per-minute rate (EW, half-life 20 played games).
    x   STAT-SPECIFIC effect of who is Out on the rate (each in [0, 1]):
          points, threes  x_use  vacated usage (FGA + 0.44 FTA + TOV per game) / the remaining rotation's usage
          assists         x_ast  vacated assists per game / the remaining rotation's assists (ball-handling share)
          rebounds        x_fc   vacated FRONTCOURT (F / C) minutes / the remaining rotation's frontcourt minutes
        theta_stat is one fitted number per stat; c_stat a fitted level.
    PMF negative binomial on the sm-1 integer grid (dists.negbin), one frozen alpha per stat.

Availability (only pgn-1 archive rows with observed_at <= the forecast time; sports/model/fwdrec.read_availability):
  KNOWN    a league injury-report read within 24 h before the forecast time, or this game's lineup flags. A teammate
           counts Out only on availability.ruling (the live hold's definite bar: Questionable / Doubtful / a bare Out
           never count). The target himself ruled Out -> no forecast (target_ruled_out).
  UNKNOWN  no read / a stale read / no archive: the candidate uses the NO-ABSENCE-INFORMATION path - base minutes and
           the plain rate, no redistribution - and carries the flag availability_unknown. That is "his recent average
           situation", never "everyone is healthy". A rotation teammate whose id cannot be mapped also makes it unknown.
A missing required input -> no forecast, with the reason in the row (player_history_short, team_history_short, ...).

No double count with cal-mi. nmr-1 is a pure box-score projection: its inputs are ds-1 box scores, the schedule and the
pgn-1 availability / lineup archive. It never reads the prop line, a market chance, a book quote or the NBA game line,
and forecast() / Recorder._candidate never receive the offer. The comparison baseline on every row is the stored sm-1
MODEL mean and PMF chance (pre pc-1, pre cal-mi): `baseline`, `raw_baseline_over`. The printed-chance layers are kept
apart as their own raw fields (`raw_pc1_over`, `cal_mi_on`; the as-shown chance is joined at settlement) and are never
an input or a baseline of this candidate.

How it differs from sm-1's absent_share. sm-1 (NBA) has ONE team-level number, absent_share = EW minutes of absent
rotation players / 240, the same for every teammate, entering the points model as a regression feature. nmr-1 names who
is Out, moves his minutes to specific teammates (position-weighted, conserved), and changes each stat's rate through its
own channel. The baseline is not relabelled: `version` is the stored sm-1 record's artifact_version.

Fit (python -m sports.model.nmr1 fit <history.db>): ds-1 box scores only, final games started before FIT_CUTOFF,
walk-forward features. In the fit a rotation player who did not play the game (did-not-play row or absent from the box)
is the "Out" teammate - the box-score stand-in for a pregame ruling (a late scratch is in the fit but may be unknown to
a forward forecast: stated limit), and the game's own starter flag stands in for the pregame lineup. The frozen
parameters live in artifacts/nmr1_nba.json; load() refuses a file whose content sha disagrees.

Recorder: fwdrec.Recorder (contract fields, per-run sealing, caps); tables nmr1_* of shadow.db; off switch
SPORTS_SHADOW_NMR1=0; any error -> skipped and counted, sm-1 untouched.

  python -m sports.model.nmr1 fit <history.db> [--out file]
  python -m sports.model.fwdrec status | export --cohort nmr1 --since ISO [--for-review]
"""
from __future__ import annotations

import json
import math
from datetime import timedelta
from pathlib import Path

import numpy as np

from . import dists, fwdrec
from .fwdrec import _dt, _iso, _now, _sha, _ts

VERSION = "nmr-1"
SPORT = "nba"
MARKETS = {"points": "pts", "rebounds": "reb", "assists": "ast", "threes": "fg3m"}
CHANNEL = {"points": "x_use", "threes": "x_use", "assists": "x_ast", "rebounds": "x_fc"}
PROTOCOL_ID = "opportunity-1214-v1"
PROTOCOL = "cec2c266cae174bf7f5f1890b27a013936c75f292201000190ed7a899691b65b"
REGISTRATION = "2026-12-14T15:09:52Z"
ART_DIR = Path(__file__).resolve().parent / "artifacts"
ARTIFACT = ART_DIR / "nmr1_nba.json"
FIT_CUTOFF = "2026-10-23T00:00:00Z"
KNOWN_AFTER_H = 4               # ds-1 rule: an NBA box is public 4 h after the start (datasets.KNOWN_AFTER_H)
HL_MIN, HL_RATE = 5.0, 20.0
OWN_GAMES, OWN_DAYS, MIN_GAMES = 20, 120, 5
ROT_GAMES, ROT_DAYS, ROT_MIN_APP, ROT_LAST_N, ROT_MIN = 5, 21, 2, 3, 8.0
CAP = 42.0
BOX_DAYS = 150                  # box history read per run: final games started within this many days
X_LINEUP = ("const", "ew_min", "l3_minus_ew", "starter_now", "starter_now_minus_rate", "b2b", "rest3")
X_NOLINEUP = ("const", "ew_min", "l3_minus_ew", "starter_rate", "b2b", "rest3")


def _pos(p):
    p = (p or "").upper()
    return "C" if p.startswith("C") else ("F" if p.startswith(("F", "SF", "PF")) else "G")


def _ew(vals, hl):
    n = len(vals)
    w = np.array([0.5 ** ((n - 1 - i) / hl) for i in range(n)])
    return float(np.dot(w, vals) / w.sum()), w


# ------------------------------------------------------------------------------------------------------- box scores
class Boxes:
    """Final NBA box rows of ds-1 (read-only). Every read is point-in-time: games that started before the forecast
    game AND whose box was public (start + 4 h) at the cut."""

    def __init__(self, hcon, since=None):
        w = " AND g.start_utc >= ?" if since else ""
        a = (since,) if since else ()
        self.team, self.players, self.log = {}, {}, {}
        ts_of = {}
        for r in hcon.execute("SELECT t.game_id, t.team, g.start_utc FROM games g JOIN nba_tg t ON t.game_id = "
                              "g.game_id WHERE g.league = 'nba' AND g.status = 'final'" + w +
                              " ORDER BY g.start_utc, t.game_id", a):
            ts = _ts(r[2])
            if ts is None:
                continue
            self.team.setdefault(r[1], []).append({"game_id": r[0], "team": r[1], "start": r[2], "ts": ts})
            ts_of[r[0]] = (ts, r[2])
        for r in hcon.execute("SELECT p.game_id, p.team, p.player_id, p.name, p.position, p.starter, p.played, p.min, "
                              "p.pts, p.reb, p.ast, p.fg3m, p.fga, p.fta, p.tov FROM games g JOIN nba_pg p ON "
                              "p.game_id = g.game_id WHERE g.league = 'nba' AND g.status = 'final'" + w +
                              " ORDER BY g.start_utc, p.game_id", a):
            if r[0] not in ts_of:
                continue
            mn = float(r[7] or 0.0)
            played = bool(r[6]) and mn > 0
            d = {"player_id": r[2], "name": r[3], "pos": _pos(r[4]), "starter": 1.0 if r[5] else 0.0, "played": played,
                 "min": mn, "pts": float(r[8] or 0), "reb": float(r[9] or 0), "ast": float(r[10] or 0),
                 "fg3m": float(r[11] or 0),
                 "use": float(r[12] or 0) + 0.44 * float(r[13] or 0) + float(r[14] or 0),
                 "ts": ts_of[r[0]][0], "start": ts_of[r[0]][1], "team": r[1], "game_id": r[0]}
            self.players.setdefault((r[0], r[1]), {})[r[2]] = d
            if played:
                self.log.setdefault(r[2], []).append(d)

    def prior(self, team, start_ts, cut_ts, n, days):
        out = [g for g in self.team.get(team, ()) if g["ts"] < start_ts and g["ts"] + KNOWN_AFTER_H * 3600 <= cut_ts
               and g["ts"] >= start_ts - days * 86400]
        return out[-n:]

    def own(self, pid, start_ts, cut_ts):
        out = [g for g in self.log.get(pid, ()) if g["ts"] < start_ts and g["ts"] + KNOWN_AFTER_H * 3600 <= cut_ts
               and g["ts"] >= start_ts - OWN_DAYS * 86400]
        return out[-OWN_GAMES:]


# --------------------------------------------------------------------------------------------------- player and team
def player_state(bx, pid, start_ts, cut_ts):
    """The player's own recent minutes, role and per-minute rates. -> (dict, None) | (None, reason)."""
    gs = bx.own(pid, start_ts, cut_ts)
    if len(gs) < MIN_GAMES:
        return None, "player_history_short"
    mins = [g["min"] for g in gs]
    ew_min, _ = _ew(mins, HL_MIN)
    st_rate, _ = _ew([g["starter"] for g in gs], HL_MIN)
    _, w = _ew(mins, HL_RATE)
    wm = float(np.dot(w, mins))
    if wm <= 0:
        return None, "player_history_short"
    rates = {c: float(np.dot(w, [g[c] for g in gs])) / wm for c in ("pts", "reb", "ast", "fg3m", "use")}
    return {"games": len(gs), "ew_min": ew_min, "l3_min": float(np.mean(mins[-3:])), "starter_rate": st_rate,
            "starter_last": gs[-1]["starter"], "rates": rates, "pos": gs[-1]["pos"], "name": gs[-1]["name"],
            "last_team": gs[-1]["team"], "newest_box_start": gs[-1]["start"]}, None


def team_state(bx, team, start_ts, cut_ts):
    """The team's recent rotation: players with >= ROT_MIN_APP appearances in its last ROT_GAMES games (one of them in
    the last ROT_LAST_N) and EW minutes >= ROT_MIN. q = EW minutes over his appearances, pi = EW share of those team
    games he played. -> (dict, None) | (None, reason)."""
    win = bx.prior(team, start_ts, cut_ts, ROT_GAMES, ROT_DAYS)
    if len(win) < ROT_MIN_APP:
        return None, "team_history_short"
    n = len(win)
    wt = np.array([0.5 ** ((n - 1 - i) / HL_MIN) for i in range(n)])
    acc = {}
    for i, g in enumerate(win):
        for pid, p in bx.players.get((g["game_id"], team), {}).items():
            if not p["played"]:
                continue
            a = acc.setdefault(pid, {"w": 0.0, "min": 0.0, "use": 0.0, "ast": 0.0, "apps": 0, "last": -1, "pos": p["pos"],
                                     "name": p["name"]})
            a["w"] += wt[i]
            for c in ("min", "use", "ast"):
                a[c] += wt[i] * p[c]
            a["apps"] += 1
            a["last"], a["pos"], a["name"] = i, p["pos"], p["name"]
    rot = {}
    for pid, a in acc.items():
        q = a["min"] / a["w"]
        if a["apps"] >= ROT_MIN_APP and a["last"] >= n - ROT_LAST_N and q >= ROT_MIN:
            rot[pid] = {"q": q, "pi": a["w"] / float(wt.sum()), "use": a["use"] / a["w"], "ast": a["ast"] / a["w"],
                        "pos": a["pos"], "name": a["name"], "apps": a["apps"]}
    if not rot:
        return None, "team_history_short"
    return {"rotation": rot, "games": [g["game_id"] for g in win], "prev_ts": win[-1]["ts"],
            "newest_box_start": win[-1]["start"]}, None


def redistribute(rot, out_ids, params, base=None):
    """Minutes and stat channels with every rotation player's state known.
    base = {player: minutes before any gain} (default: each player's q). -> {"vacated", "gain", "unassigned", "capped",
    "x_use", "x_ast", "x_fc"}. Conservation: sum(gain) + unassigned == vacated."""
    out = [k for k in rot if k in out_ids]
    rem = [k for k in rot if k not in out_ids]
    lam, kap = float(params["lambda"]), float(params["kappa"])
    gain = {k: 0.0 for k in rem}
    vac = 0.0
    for o in out:
        v = rot[o]["pi"] * rot[o]["q"]
        vac += v
        wts = {k: rot[k]["q"] * (kap if rot[k]["pos"] == rot[o]["pos"] else 1.0) for k in rem}
        den = sum(wts.values())
        if den > 0:
            for k in rem:
                gain[k] += lam * v * wts[k] / den
    capped = []
    for k in rem:
        b = (base or {}).get(k, rot[k]["q"])
        room = max(CAP - b, 0.0)
        if gain[k] > room:
            gain[k] = room
            capped.append(k)

    def ratio(key, only_fc=False):
        num = sum(rot[o]["pi"] * rot[o][key] for o in out if not only_fc or rot[o]["pos"] in ("F", "C"))
        den = sum(rot[k][key] for k in rem if not only_fc or rot[k]["pos"] in ("F", "C"))
        if num <= 0:
            return 0.0
        return 1.0 if den <= 0 else min(num / den, 1.0)
    return {"vacated": vac, "gain": gain, "unassigned": max(vac - sum(gain.values()), 0.0), "capped": capped,
            "x_use": ratio("use"), "x_ast": ratio("ast"), "x_fc": ratio("q", True), "out": out, "remaining": rem}


def minutes_x(ps, rest_days, starter_now=None):
    """Feature vectors of the base minutes model. starter_now None -> the no-lineup model only."""
    b2b = 1.0 if rest_days is not None and rest_days < 1.6 else 0.0
    rest3 = 1.0 if rest_days is None or rest_days >= 3.0 else 0.0
    base = [1.0, ps["ew_min"], ps["l3_min"] - ps["ew_min"]]
    x_no = base + [ps["starter_rate"], b2b, rest3]
    x_lu = None if starter_now is None else base + [float(starter_now), float(starter_now) - ps["starter_rate"], b2b,
                                                    rest3]
    return x_lu, x_no, {"b2b": bool(b2b), "rest3": bool(rest3), "rest_days": rest_days}


def pmf_of(market, mean, alpha):
    lo, ks = dists.grid(market)
    return np.asarray(dists.negbin(np.array([max(float(mean), 1e-6)]), float(alpha), lo, ks)[0], float), lo, ks


# --------------------------------------------------------------------------------------------------------- forecast
def core(bx, params, row, at, avail_fn=None):
    """The minutes side of one player-game, shared by the four stats. row = {"team", "player_id", "start_utc"[,
    "prev_started_utc"]}. avail_fn(espn ids) -> fwdrec.read_availability result (None = no source: unknown).
    Nothing here can see an offer, a line or a market chance."""
    start_ts, cut_ts = _ts(row["start_utc"]), _ts(at)
    pid, flags, comp = row["player_id"], [], {}
    ps, why = player_state(bx, pid, start_ts, cut_ts)
    if ps is None:
        return {"ok": False, "reason": why, "components": comp, "flags": flags}
    ts_, why = team_state(bx, row["team"], start_ts, cut_ts)
    if ts_ is None:
        return {"ok": False, "reason": why, "components": comp, "flags": flags}
    rot = ts_["rotation"]
    prev = ts_["prev_ts"]
    if row.get("prev_started_utc") and _ts(row["prev_started_utc"]) and prev < _ts(row["prev_started_utc"]) < start_ts:
        prev = _ts(row["prev_started_utc"])              # a started game not yet in the history (schedule fact)
    rest = (start_ts - prev) / 86400.0
    eid_of = {k: (k.rsplit(":", 1)[-1] if str(k).rsplit(":", 1)[-1].isdigit() else None) for k in set(rot) | {pid}}
    av = avail_fn([e for e in eid_of.values() if e]) if avail_fn is not None else None
    if av is None:
        av = {"state": "unknown", "why": "no_availability_source", "players": {}, "report_read_at": None,
              "newest_observed": None}
    info_t = av["players"].get(eid_of[pid]) if eid_of[pid] else None
    outs = {k: av["players"][e] for k, e in eid_of.items() if e and (av["players"].get(e) or {}).get("out")}
    if pid in outs and av["state"] == "known":
        return {"ok": False, "reason": "target_ruled_out", "components": comp, "flags": flags, "availability": av}
    unmapped = [k for k in rot if not eid_of[k]]
    known = av["state"] == "known" and not unmapped
    if av["state"] == "known" and unmapped:
        flags.append("teammate_id_unmapped")
    lu = (info_t or {}).get("lineup") or {}
    starter_now = lu.get("starter") if isinstance(lu.get("starter"), bool) else None
    x_lu, x_no, rest_c = minutes_x(ps, rest, starter_now)
    if x_lu is not None:
        m0 = float(np.dot(x_lu, params["beta_lineup"]))
        role = {"basis": "pregame_lineup", "starter": bool(starter_now),
                "observed_at": info_t.get("lineup_observed_at"), "archive_row": info_t.get("lineup_row")}
    else:
        flags.append("lineup_missing")
        m0 = float(np.dot(x_no, params["beta_nolineup"]))
        role = {"basis": "recent_starter_rate", "starter_rate": ps["starter_rate"], "starter_last": ps["starter_last"]}
    m0 = min(max(m0, 0.0), CAP)
    in_rot = pid in rot
    if not in_rot:
        flags.append("target_not_in_recent_rotation")
    if ps["last_team"] != row["team"]:
        flags.append("team_changed")
    rot_view = [{"player_id": k, "name": v["name"], "pos": v["pos"], "ew_min": v["q"], "presence": v["pi"],
                 "appearances": v["apps"]} for k, v in sorted(rot.items(), key=lambda z: -z[1]["q"])]
    comp["minutes"] = {"base": m0, "ew_min": ps["ew_min"], "l3_min": ps["l3_min"], "role": role, **rest_c,
                       "own_games": ps["games"]}
    x = {"x_use": 0.0, "x_ast": 0.0, "x_fc": 0.0}
    if not known:
        flags.append("availability_unknown")
        m = m0
        comp["teammates"] = {"basis": "no_absence_information", "availability": {
            "state": "unknown", "why": av.get("why") if av["state"] != "known" else "teammate_id_unmapped",
            "report_read_at": av.get("report_read_at")}, "rotation": rot_view, "teammates_out": [],
            "redistribution": None}
    else:
        rd = redistribute(rot, {k for k in outs if k in rot}, params, {pid: m0} if in_rot else None)
        gain = rd["gain"].get(pid, 0.0) if in_rot else 0.0
        m = min(m0 + gain, CAP)
        if pid in rd["capped"]:
            flags.append("minutes_capped")
        if rd["out"] and in_rot:
            x = {k: rd[k] for k in x}
        comp["teammates"] = {
            "basis": "rotation_state_known", "rotation": rot_view,
            "availability": {"state": "known", "why": av.get("why"), "report_read_at": av.get("report_read_at")},
            "teammates_out": [{"player_id": k, "name": rot[k]["name"], "pos": rot[k]["pos"], "ew_min": rot[k]["q"],
                               "presence": rot[k]["pi"], "ruling": outs[k]["out"],
                               "observed_at": outs[k]["out_observed_at"], "first_observed_at": outs[k].get("out_since"),
                               "source": outs[k]["out_source"], "status": outs[k]["status"],
                               "fantasy_status": outs[k]["fantasy_status"], "return_date": outs[k]["return_date"]}
                              for k in rd["out"]],
            "redistribution": {"vacated_minutes": rd["vacated"], "gain_minutes": gain,
                               "unassigned_minutes": rd["unassigned"], "lambda": params["lambda"],
                               "kappa": params["kappa"], "cap": CAP, "gains": rd["gain"], **x}}
    comp["minutes"]["value"] = m
    comp["minutes"]["teammate_component"] = m - m0
    box_known = _iso(_dt(max(ps["newest_box_start"], ts_["newest_box_start"])) + timedelta(hours=KNOWN_AFTER_H))
    return {"ok": True, "minutes": m, "minutes_base": m0, "x": x, "rates": ps["rates"], "components": comp,
            "flags": flags, "box_known_at": box_known, "availability_observed_at": av.get("newest_observed"),
            "availability": av}


def stat_forecast(c, params, market):
    """One stat from the shared core -> the forecast dict of the recorder contract."""
    if not c.get("ok"):
        return dict(c)
    col, ch = MARKETS[market], CHANNEL[market]
    sp = params["stats"][market]
    r = c["rates"][col]
    mult = 1.0 + float(sp["theta"]) * c["x"][ch]
    mean = max(c["minutes"] * r * mult * float(sp["level"]), 0.0)
    before = c["minutes_base"] * r * float(sp["level"])
    pmf, lo, ks = pmf_of(market, mean, sp["alpha"])
    comp = dict(c["components"])
    comp["rate"] = {"per_minute": r, "channel": ch, "x": c["x"][ch], "theta": sp["theta"], "multiplier": mult,
                    "level": sp["level"]}
    comp["mean"] = {"value": mean, "before_teammates": before, "teammate_component": mean - before,
                    "minutes_part": (c["minutes"] - c["minutes_base"]) * r * float(sp["level"]),
                    "rate_part": c["minutes"] * r * (mult - 1.0) * float(sp["level"])}
    comp["dispersion"] = {"family": "negbin", "alpha": sp["alpha"]}
    return {"ok": True, "mean": float(pmf @ ks), "model_mean": mean, "pmf": pmf, "lo": int(lo), "components": comp,
            "flags": list(c["flags"]), "box_known_at": c["box_known_at"],
            "availability_observed_at": c["availability_observed_at"], "line_at": None}


def forecast(bx, params, row, at, market, avail_fn=None):
    return stat_forecast(core(bx, params, row, at, avail_fn), params, market)


# ------------------------------------------------------------------------------------------------------------ fit
def _ols(X, y, ridge=1e-6):
    X, y = np.asarray(X, float), np.asarray(y, float)
    return np.linalg.solve(X.T @ X + ridge * np.eye(X.shape[1]), X.T @ y)


def fit(hcon, cutoff=FIT_CUTOFF, out_path=None):
    """Refit the frozen parameters on box scores only (final games started before `cutoff`); every row's features use
    earlier public boxes. No line, no market chance, no game line is read."""
    bx = Boxes(hcon)
    cut = _ts(cutoff)
    rows = []                                             # (ps, rest, played row, rot, out ids, team key)
    for team, gs in bx.team.items():
        for g in gs:
            if g["ts"] >= cut:
                continue
            ts_, _ = team_state(bx, team, g["ts"], g["ts"])
            if ts_ is None:
                continue
            here = bx.players.get((g["game_id"], team), {})
            rot = ts_["rotation"]
            out = {k for k in rot if not (k in here and here[k]["played"])}
            rest = (g["ts"] - ts_["prev_ts"]) / 86400.0
            for pid, p in here.items():
                if not p["played"]:
                    continue
                ps, _ = player_state(bx, pid, g["ts"], g["ts"])
                if ps is None:
                    continue
                rows.append((ps, rest, p, rot, out, pid))
    Xl, Xn, y = [], [], []
    for ps, rest, p, rot, out, pid in rows:
        x_lu, x_no, _ = minutes_x(ps, rest, p["starter"] > 0)
        Xl.append(x_lu)
        Xn.append(x_no)
        y.append(p["min"])
    y = np.array(y)
    params = {"beta_lineup": [float(v) for v in _ols(Xl, y)], "beta_nolineup": [float(v) for v in _ols(Xn, y)],
              "x_lineup": list(X_LINEUP), "x_nolineup": list(X_NOLINEUP)}
    m0 = np.clip(np.asarray(Xl) @ np.array(params["beta_lineup"]), 0.0, CAP)
    vac_rows = [i for i, r in enumerate(rows) if r[4] and r[5] in r[3]]
    best = None
    for lam in [round(0.05 * i, 2) for i in range(21)]:
        for kap in (1.0, 1.5, 2.0, 3.0):
            pr = {"lambda": lam, "kappa": kap}
            sse = 0.0
            for i in vac_rows:
                ps, rest, p, rot, out, pid = rows[i]
                gain = redistribute(rot, out, pr, {pid: m0[i]})["gain"][pid]
                sse += (min(m0[i] + gain, CAP) - p["min"]) ** 2
            if best is None or sse < best[0] - 1e-9:
                best = (sse, lam, kap)
    params["lambda"], params["kappa"] = best[1], best[2]
    mins, xs = np.array(m0), {k: np.zeros(len(rows)) for k in ("x_use", "x_ast", "x_fc")}
    for i, (ps, rest, p, rot, out, pid) in enumerate(rows):
        if out and pid in rot:
            rd = redistribute(rot, out, params, {pid: m0[i]})
            mins[i] = min(m0[i] + rd["gain"][pid], CAP)
            for k in xs:
                xs[k][i] = rd[k]
    params["stats"] = {}
    diag = {}
    for mk, col in MARKETS.items():
        yy = np.array([r[2][col] for r in rows])
        base = mins * np.array([r[0]["rates"][col] for r in rows])
        x = xs[CHANNEL[mk]]
        calm = x == 0
        level = float(yy[calm].sum() / max(base[calm].sum(), 1e-9))
        b = base * level
        v = x > 0
        den = float(np.sum((b[v] * x[v]) ** 2))
        theta = float(np.sum((yy[v] - b[v]) * b[v] * x[v]) / den) if den > 0 else 0.0
        theta = min(max(theta, -0.5), 1.5)
        mu = np.maximum(b * (1.0 + theta * x), 1e-6)
        grid = [round(0.005 * i, 3) for i in range(1, 201)]
        ll = [dists.nb_loglik(yy, mu, a_) for a_ in grid]
        params["stats"][mk] = {"theta": theta, "level": level, "alpha": float(grid[int(np.argmax(ll))])}
        diag[mk] = {"mae": float(np.abs(mu - yy).mean()), "bias": float((mu - yy).mean()),
                    "mae_vacancy_rows": float(np.abs(mu[v] - yy[v]).mean()) if v.any() else None,
                    "mae_vacancy_rows_no_effect": float(np.abs(b[v] - yy[v]).mean()) if v.any() else None,
                    "vacancy_rows": int(v.sum())}
    art = {"model_version": VERSION, "sport": SPORT, "markets": sorted(MARKETS), "fitted_at": _now(), "cutoff": cutoff,
           "source": "ds-1 box scores (nba_pg / nba_tg), final games started before the cutoff; no prop line, market "
                     "chance or game line is an input; a rotation player who did not play = the Out teammate of the fit",
           "register": "sports/research/REGISTER.md A17", "protocol_id": PROTOCOL_ID,
           "constants": {"hl_min": HL_MIN, "hl_rate": HL_RATE, "own_games": OWN_GAMES, "own_days": OWN_DAYS,
                         "min_games": MIN_GAMES, "rot_games": ROT_GAMES, "rot_days": ROT_DAYS,
                         "rot_min_app": ROT_MIN_APP, "rot_last_n": ROT_LAST_N, "rot_min": ROT_MIN, "cap": CAP,
                         "report_max_age_h": fwdrec.REPORT_MAX_AGE_H},
           "params": params,
           "diagnostics": {"player_games": len(rows), "vacancy_player_games": len(vac_rows),
                           "minutes_mae": float(np.abs(mins - y).mean()),
                           "minutes_mae_ew_only": float(np.abs(np.array([r[0]["ew_min"] for r in rows]) - y).mean()),
                           "minutes_rmse_vacancy": math.sqrt(best[0] / max(len(vac_rows), 1)),
                           "minutes_rmse_vacancy_no_transfer": math.sqrt(float(np.sum(
                               (m0[vac_rows] - y[vac_rows]) ** 2)) / max(len(vac_rows), 1)),
                           "stats": diag,
                           "note": "in-sample fit descriptions, not a held-out score"}}
    art["sha"] = _sha(art["params"])[:16]
    Path(out_path or ARTIFACT).write_text(json.dumps(art, indent=1, sort_keys=True), encoding="utf-8")
    return art


def load(art_path=None):
    """The frozen artifact when its content sha agrees, else None (nmr-1 then records nothing)."""
    p = Path(art_path or ARTIFACT)
    if not p.exists():
        return None
    try:
        a = json.loads(p.read_text(encoding="utf-8"))
        if a.get("model_version") != VERSION or a.get("sha") != _sha(a.get("params"))[:16]:
            return None
        if a["params"]["x_lineup"] != list(X_LINEUP) or a["params"]["x_nolineup"] != list(X_NOLINEUP):
            return None
        if sorted(a["params"]["stats"]) != sorted(MARKETS):
            return None
    except (ValueError, KeyError, TypeError):
        return None
    return a


# --------------------------------------------------------------------------------------------------------- recorder
class Recorder(fwdrec.Recorder):
    PREFIX, VERSION, SPORT, ENV = "nmr1", VERSION, SPORT, "SPORTS_SHADOW_NMR1"
    MARKETS = tuple(MARKETS)
    PROTOCOLS = {"*": {"id": PROTOCOL_ID, "hash": PROTOCOL, "registration": REGISTRATION}}

    def _prepare(self):
        at = self.forecast_at
        self.bx = Boxes(self.hcon, _iso(_dt(at) - timedelta(days=BOX_DAYS)))
        self.ncon = fwdrec.news_con()
        self.read_at = fwdrec.report_read_at(self.ncon, SPORT, at) if self.ncon is not None else None
        self._core = {}

    def _candidate(self, market, urow, start, event_id):
        k = (urow["game_id"], urow["player_id"])
        if k not in self._core:
            at, ncon, read_at = self.forecast_at, self.ncon, self.read_at
            self._core[k] = core(
                self.bx, self.art["params"],
                {"team": urow["team"], "player_id": urow["player_id"], "start_utc": start,
                 "prev_started_utc": urow.get("prev_started_utc")}, at,
                lambda ids: fwdrec.read_availability(ncon, SPORT, at, event_id, start, ids, read_at))
        return stat_forecast(self._core[k], self.art["params"], market)

    def _finish(self):
        if getattr(self, "ncon", None) is not None:
            self.ncon.close()


def enabled():
    return Recorder.enabled()


def main(argv=None):
    import argparse
    import sqlite3
    ap = argparse.ArgumentParser(prog="python -m sports.model.nmr1")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fit")
    f.add_argument("history")
    f.add_argument("--out")
    a = ap.parse_args(argv)
    hcon = sqlite3.connect(Path(Path(a.history).as_posix()).resolve().as_uri() + "?mode=ro", uri=True)
    art = fit(hcon, out_path=a.out)
    print(json.dumps({k: art[k] for k in ("sha", "cutoff", "params", "diagnostics")}, indent=1))


if __name__ == "__main__":
    main()
