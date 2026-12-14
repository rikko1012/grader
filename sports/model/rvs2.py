"""rvs-2: NFL team play volume x run / pass rates x player shares, for rush attempts, receptions, receiving yards and
passing yards, recorded prospectively in SHADOW (sports/research/REGISTER.md A18; forward protocol
opportunity-1214-v1). rvs-1 (rvs1.py, A16) is untouched: other module, version string, artifact, tables (rvs2_*),
switch (SPORTS_SHADOW_RVS2) and cohort - rows of the two are never merged.

Team volume (frozen log-linear / logit-linear models on the team's and the opponent's recent EW box values, home, and
game script - team spread and implied team total - ONLY when a game line is stored with observed_at <= the forecast
time; otherwise the separately fitted no-line coefficients and the flag line_missing):
    plays P            offensive plays (pass + run plays of the play-by-play; kneel-downs and spikes are not in it)
    non-QB carries C   = P x rate_c      rate_c = carries by non-quarterbacks / plays      (opponent rate allowed enters)
    pass attempts  A   = P x rate_a      rate_a = pass attempts / plays                   (opponent rate allowed enters)
    targets        T   = A x the team's EW targets per pass attempt
  QB scrambles, kneel-downs and designed QB runs are ALL quarterback carries, so they are outside C by construction: a
  back's share is a share of non-QB carries. The team's kneel-downs per game (box carries minus run plays) are kept as a
  component. Limit: ds-1 has no per-player play type, so a scramble is not separated from a designed QB run (the ds-2
  extras table nfl_pgx has scrambles but is not guaranteed to be installed and is not read).

Player (shares and their redistribution use rvs1.allocate - imported, not edited - with rvs-2's own fitted rho / gamma /
kappa / cap per quantity; conservation: sum(after) + unassigned == the rotation budget):
    rush_att  back (RB / FB):  C x share of non-QB carries among the rotation backs; a rotation back definitely Out
                               vacates his share (redistributed to the remaining backs).
              quarterback:     (C / (1 - q)) x his own share of team carries (q = the team's EW QB carry share), only
                               when he is the confirmed starter (below).
    rec       WR / TE / RB:    T x target share x catch rate. A rotation receiver (WR / TE / RB) definitely Out vacates
                               his target share (redistributed to the remaining rotation receivers).
    rec_yds                    T x target share x yards per target.
    pass_yds  quarterback:     A x yards per attempt. Confirmed starter = the team's primary passer of its last game
                               and not ruled Out; or (QB CHANGE) that passer is definitely Out on a KNOWN report and the
                               target is a quarterback of this team: then A is multiplied by the fitted qb_change factor
                               and his yards per attempt is shrunk harder to the league value (flag qb_change).
                               Anything else -> no forecast (qb_starter_unconfirmed). An Out receiver does not change A
                               or yards per attempt (not modelled: stated).
  Catch rate, yards per target and yards per attempt are the player's own EW values shrunk to the position / league mean
  by pseudo-counts. PMF on the sm-1 grid: negative binomial for rush_att / rec, normal with a fitted sd for the yards.

Availability is exactly rvs-1's rule (fwdrec.read_availability, pgn-1 rows with observed_at <= the forecast time):
KNOWN = a league-report read within 24 h or this game's lineup flags; a teammate counts Out only on
availability.ruling. UNKNOWN (or a rotation teammate with no mapped id) -> the player's own unconditional share, flag
availability_unknown, no redistribution - never "everyone healthy". The target ruled Out -> target_ruled_out.

Inputs: ds-1 box scores, the schedule, the pgn-1 archive, and the stored GAME line (spread / total) when timestamped
before the forecast. The PROP line, every market chance and every book quote are never an input: forecast() and
Recorder._candidate never receive the offer. The baseline on every row is the stored sm-1 model mean / chance.

Coverage (league nfl; exact):
  rush_att   covered: backs and confirmed-starter quarterbacks. WR / TE -> not_a_rusher.
  rec        covered: WR / TE / RB / FB with >= 2 recent appearances. QB -> not_a_receiver.
  rec_yds    covered: same players as rec.
  pass_yds   covered: quarterbacks who are the confirmed starter. Others -> qb_starter_unconfirmed / not_a_quarterback.
  rush_yds   separate nry-1 point extension via the recorder; not part of the fitted rvs-2 distribution.
  every market abstains on: player_history_short, team_history_short, opponent_history_short, team_window_short,
  team_total_unreconciled, target_ruled_out.

Recorder: fwdrec.Recorder; tables rvs2_* of shadow.db; off switch SPORTS_SHADOW_RVS2=0; any error -> skipped and
counted, sm-1 and rvs-1 untouched.

  python -m sports.model.rvs2 fit <history.db> [--out file]
  python -m sports.model.fwdrec status | export --cohort rvs2 --since ISO [--for-review]
"""
from __future__ import annotations

import json
import math
from datetime import timedelta
from pathlib import Path

import numpy as np

from . import dists, fwdrec
from .fwdrec import _dt, _iso, _now, _sha, _ts
from .rvs1 import _game_line, _glm, allocate

VERSION = "rvs-2"
SPORT = "nfl"
MARKETS = ("rush_att", "rec", "rec_yds", "pass_yds")
NOT_COVERED = {"rush_yds": "yards per carry is not fitted in rvs-2 (carries, targets and pass volume only)"}
PROTOCOL_ID = "opportunity-1214-v1"
PROTOCOL = "cec2c266cae174bf7f5f1890b27a013936c75f292201000190ed7a899691b65b"
REGISTRATION = "2026-12-14T15:09:52Z"
ART_DIR = Path(__file__).resolve().parent / "artifacts"
ARTIFACT = ART_DIR / "rvs2_nfl.json"
FIT_CUTOFF = "2026-10-23T00:00:00Z"
KNOWN_AFTER_H = 6
HL = 4.0
VOL_GAMES, VOL_DAYS, MIN_VOL = 8, 400, 3
WIN_GAMES, WIN_DAYS, MIN_APP, LAST_N = 6, 63, 2, 3
WO_GAMES = 10
MIN_VACANT_FIT = 0.08
OWN_GAMES = 12
K_CATCH, K_YPT, K_YPA, K_YPA_CHANGE = 20.0, 30.0, 100.0, 300.0
STARTER_ATT = 10
BACKS, RECEIVERS = ("RB", "FB"), ("WR", "TE", "RB", "FB")
X_LINE = ("const", "own", "opp", "home", "team_spread_7", "implied_total_c5")
X_NOLINE = X_LINE[:4]
VOLS = ("plays", "rate_c", "rate_a")
KINDS = {"carry": {"col": "carries", "group": BACKS}, "target": {"col": "targets", "group": RECEIVERS}}


def _logit(p):
    p = min(max(float(p), 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def _sig(x):
    return 1.0 / (1.0 + math.exp(-x))


def _ew(vals):
    n = len(vals)
    w = np.array([0.5 ** ((n - 1 - i) / HL) for i in range(n)])
    return float(np.dot(w, vals) / w.sum()), w


# ------------------------------------------------------------------------------------------------------- box scores
class Boxes:
    """Final NFL team / player box rows of ds-1 (read-only), point-in-time like rvs1.Boxes (start + 6 h public)."""

    def __init__(self, hcon, since=None):
        w = " AND g.start_utc >= ?" if since else ""
        a = (since,) if since else ()
        self.team, self.row, self.players, self.log = {}, {}, {}, {}
        for r in hcon.execute("SELECT t.game_id, t.team, t.opp, t.home, t.plays, t.carries, t.pass_att, t.targets, "
                              "t.rush_plays, g.start_utc, g.season FROM games g JOIN nfl_tg t ON t.game_id = g.game_id "
                              "WHERE g.league = 'nfl' AND g.status = 'final'" + w + " ORDER BY g.start_utc, t.game_id",
                              a):
            ts = _ts(r[9])
            if ts is None or any(r[k] is None for k in (4, 5, 6, 7)) or not r[4]:
                continue
            d = {"game_id": r[0], "team": r[1], "opp": r[2], "home": int(r[3] or 0), "plays": float(r[4]),
                 "carries": float(r[5]), "pass_att": float(r[6]), "targets": float(r[7]),
                 "rush_plays": None if r[8] is None else float(r[8]), "start": r[9], "ts": ts, "season": r[10],
                 "qb_carries": 0.0}
            self.team.setdefault(r[1], []).append(d)
            self.row[(r[0], r[1])] = d
        for r in hcon.execute("SELECT p.game_id, p.team, p.player_id, p.espn_id, p.name, p.position, p.carries, "
                              "p.targets, p.rec, p.rec_yds, p.pass_att, p.pass_yds, p.offense_snaps FROM games g JOIN "
                              "nfl_pg p ON p.game_id = g.game_id WHERE g.league = 'nfl' AND g.status = 'final'" + w +
                              " ORDER BY g.start_utc, p.game_id", a):
            g = self.row.get((r[0], r[1]))
            if g is None:
                continue
            v = [float(x or 0.0) for x in r[6:12]]
            if not (any(v) or r[5] in ("QB",) + RECEIVERS):
                continue
            d = {"player_id": r[2], "espn_id": str(r[3]) if r[3] not in (None, "") else None, "name": r[4],
                 "pos": r[5], "carries": v[0], "targets": v[1], "rec": v[2], "rec_yds": v[3], "pass_att": v[4],
                 "pass_yds": v[5], "appeared": bool(any(v) or (r[12] or 0) > 0), "ts": g["ts"], "team": r[1],
                 "game_id": r[0], "start": g["start"]}
            self.players.setdefault((r[0], r[1]), []).append(d)
            if d["pos"] == "QB":
                g["qb_carries"] += v[0]
            if d["appeared"]:
                self.log.setdefault(r[2], []).append(d)

    def prior(self, team, start_ts, cut_ts, n, days):
        out = [g for g in self.team.get(team, ()) if g["ts"] < start_ts and g["ts"] + KNOWN_AFTER_H * 3600 <= cut_ts
               and g["ts"] >= start_ts - days * 86400]
        return out[-n:]

    def own(self, pid, start_ts, cut_ts):
        out = [g for g in self.log.get(pid, ()) if g["ts"] < start_ts and g["ts"] + KNOWN_AFTER_H * 3600 <= cut_ts
               and g["ts"] >= start_ts - VOL_DAYS * 86400]
        return out[-OWN_GAMES:]

    def total(self, g, kind):
        """The team quantity a share is a share of: non-QB carries, or targets."""
        return g["carries"] - g["qb_carries"] if kind == "carry" else g["targets"]

    def reconciled(self, g):
        rows = self.players.get((g["game_id"], g["team"]), ())
        return (bool(rows) and abs(sum(p["carries"] for p in rows) - g["carries"]) < 0.5
                and abs(sum(p["targets"] for p in rows) - g["targets"]) < 0.5)


# ------------------------------------------------------------------------------------------------------ team volume
def volume_inputs(bx, team, opp, home, start_ts, cut_ts, line=None):
    """-> (dict with the x vectors of the three volume models and their parts, None) or (None, reason)."""
    tg = bx.prior(team, start_ts, cut_ts, VOL_GAMES, VOL_DAYS)
    if len(tg) < MIN_VOL:
        return None, "team_history_short"
    og = bx.prior(opp, start_ts, cut_ts, VOL_GAMES, VOL_DAYS)
    faced = [bx.row[(g["game_id"], g["opp"])] for g in og if (g["game_id"], g["opp"]) in bx.row]
    if len(faced) < MIN_VOL:
        return None, "opponent_history_short"

    def ews(gs):
        _, w = _ew([g["plays"] for g in gs])
        s = {k: float(np.dot(w, [g[k] for g in gs])) for k in ("plays", "carries", "qb_carries", "pass_att", "targets")}
        return s, float(w.sum()), w
    s, sw, w = ews(tg)
    o, ow, _ = ews(faced)
    kn = [g["carries"] - g["rush_plays"] for g in tg if g["rush_plays"] is not None]
    own = {"plays": math.log(max(s["plays"] / sw, 1.0)), "rate_c": _logit((s["carries"] - s["qb_carries"]) / s["plays"]),
           "rate_a": _logit(s["pass_att"] / s["plays"])}
    opp_ = {"plays": math.log(max(o["plays"] / ow, 1.0)), "rate_c": _logit((o["carries"] - o["qb_carries"]) / o["plays"]),
            "rate_a": _logit(o["pass_att"] / o["plays"])}
    out = {"ew_plays": s["plays"] / sw, "ew_rate_nonqb_carries": (s["carries"] - s["qb_carries"]) / s["plays"],
           "ew_rate_pass_att": s["pass_att"] / s["plays"], "ew_opp_plays_allowed": o["plays"] / ow,
           "ew_opp_rate_nonqb_carries_allowed": (o["carries"] - o["qb_carries"]) / o["plays"],
           "ew_opp_rate_pass_att_allowed": o["pass_att"] / o["plays"],
           "qb_carry_share": s["qb_carries"] / s["carries"] if s["carries"] > 0 else 0.0,
           "targets_per_att": min(s["targets"] / s["pass_att"], 1.0) if s["pass_att"] > 0 else 0.0,
           "kneels_per_game": float(np.mean(kn)) if kn else None, "home": int(home), "team_games": len(tg),
           "opp_games": len(faced), "newest_box_start": max(tg[-1]["start"], og[-1]["start"]),
           "line_missing": line is None, "x": {}}
    for v in VOLS:
        x = [1.0, own[v], opp_[v], float(home)]
        if line is not None:
            x = x + [float(line["team_spread"]) / 7.0, (float(line["implied_total"]) - 22.0) / 5.0]
        out["x"][v] = x
    if line is not None:
        out["team_spread"], out["implied_total"] = float(line["team_spread"]), float(line["implied_total"])
    return out, None


def volume(vin, params):
    """-> {"plays", "rate_c", "rate_a", "carries_nonqb", "pass_att", "targets"} (+ the no-game-script twins)."""
    key = "noline" if vin["line_missing"] else "line"

    def calc(k, x_of):
        b = params["volume"][k]
        p = math.exp(float(np.dot(x_of("plays"), b["plays"])))
        rc, ra = _sig(float(np.dot(x_of("rate_c"), b["rate_c"]))), _sig(float(np.dot(x_of("rate_a"), b["rate_a"])))
        return {"plays": p, "rate_c": rc, "rate_a": ra, "carries_nonqb": p * rc, "pass_att": p * ra,
                "targets": p * ra * vin["targets_per_att"]}
    out = calc(key, lambda v: vin["x"][v])
    out["no_script"] = out if vin["line_missing"] else calc("noline", lambda v: vin["x"][v][:4])
    return out


# ----------------------------------------------------------------------------------------------------- player share
def share_inputs(bx, kind, team, player_id, start_ts, cut_ts):
    """The target's and the rotation group's own shares of the team quantity over the team's recent window (rvs-1's
    share rule on non-QB carries or on targets). -> (dict, None) | (None, reason)."""
    col, group = KINDS[kind]["col"], KINDS[kind]["group"]
    win = bx.prior(team, start_ts, cut_ts, WIN_GAMES, WIN_DAYS)
    if len(win) < MIN_APP:
        return None, "team_window_short"
    if not all(bx.reconciled(g) for g in win):
        return None, "team_total_unreconciled"
    tot = [bx.total(g, kind) for g in win]
    _, w = _ew(tot)
    num, den, apps, last, who = {}, {}, {}, {}, {}
    grp = 0.0
    for i, g in enumerate(win):
        for p in bx.players.get((g["game_id"], team), ()):
            if p["pos"] not in group:
                continue
            grp += w[i] * p[col]
            if not p["appeared"]:
                continue
            k = p["player_id"]
            num[k] = num.get(k, 0.0) + w[i] * p[col]
            den[k] = den.get(k, 0.0) + w[i] * tot[i]
            apps[k] = apps.get(k, 0) + 1
            last[k] = i
            who[k] = (p["espn_id"], p["name"], p["pos"])
    if apps.get(player_id, 0) < MIN_APP or den.get(player_id, 0) <= 0:
        return None, "player_history_short"
    total = float(np.dot(w, tot))
    rot = {k: num[k] / den[k] for k in num if den[k] > 0 and apps[k] >= MIN_APP and num[k] > 0 and
           (last[k] >= len(win) - LAST_N or k == player_id)}
    rot.setdefault(player_id, num[player_id] / den[player_id])
    return {"q": rot[player_id], "rotation": rot, "apps": {k: apps[k] for k in rot}, "who": {k: who[k] for k in rot},
            "budget": grp / total if total > 0 else 0.0, "newest_box_start": win[-1]["start"],
            "target_in_last3": last[player_id] >= len(win) - LAST_N}, None


def without_games(bx, kind, team, player_id, out_ids, start_ts, cut_ts):
    gs = bx.prior(team, start_ts, cut_ts, WO_GAMES, VOL_DAYS)
    if not gs or not out_ids:
        return 0, None
    gs = [g for g in gs if g["season"] == gs[-1]["season"] and bx.reconciled(g)]
    col = KINDS[kind]["col"]
    c = t = 0.0
    n = 0
    for g in gs:
        here = {p["player_id"]: p for p in bx.players.get((g["game_id"], team), ()) if p["appeared"]}
        if player_id in here and not any(o in here for o in out_ids):
            c += here[player_id][col]
            t += bx.total(g, kind)
            n += 1
    return (n, c / t) if n and t > 0 else (0, None)


def _shrunk(num, den, prior, k):
    return (num + k * prior) / (den + k)


def _avail(avail_fn, ids):
    av = avail_fn([e for e in ids if e]) if avail_fn is not None else None
    if av is None:
        av = {"state": "unknown", "why": "no_availability_source", "players": {}, "report_read_at": None,
              "newest_observed": None}
    return av


def _share_part(bx, kind, params, row, start_ts, cut_ts, avail_fn, flags):
    """Share of one kind for the target with rvs-1's known / unknown rule. -> (component, share before, after, av) or
    ({"reason"}, None, None, av)."""
    pid = row["player_id"]
    sin, why = share_inputs(bx, kind, row["team"], pid, start_ts, cut_ts)
    if sin is None:
        return {"reason": why}, None, None, None
    sp = params["share"][kind]
    eid_of = {k: sin["who"][k][0] for k in sin["rotation"]}
    av = _avail(avail_fn, eid_of.values())
    outs = {k: av["players"][e] for k, e in eid_of.items() if e and (av["players"].get(e) or {}).get("out")}
    if pid in outs and av["state"] == "known":
        return {"reason": "target_ruled_out"}, None, None, av
    unmapped = [k for k, e in eid_of.items() if not e]
    known = av["state"] == "known" and not unmapped
    if av["state"] == "known" and unmapped:
        flags.append("teammate_id_unmapped")
    if not sin["target_in_last3"]:
        flags.append("target_not_in_last3")
    rot_view = [{"player_id": k, "espn_id": eid_of[k], "name": sin["who"][k][1], "pos": sin["who"][k][2],
                 "own_share": sin["rotation"][k], "appearances": sin["apps"][k]}
                for k in sorted(sin["rotation"], key=lambda z: -sin["rotation"][z])]
    comp = {"of": "non_qb_carries" if kind == "carry" else "team_targets", "own_share": sin["q"],
            "group_budget": sin["budget"], "rotation": rot_view, "newest_box_start": sin["newest_box_start"]}
    if not known:
        flags.append("availability_unknown")
        comp.update(basis="own_appearances_unconditional", before=sin["q"], after=sin["q"], teammates_out=[],
                    redistribution=None, availability={"state": "unknown", "why": av.get("why") if av["state"] !=
                                                       "known" else "teammate_id_unmapped",
                                                       "report_read_at": av.get("report_read_at")})
        return comp, sin["q"], sin["q"], av
    wo = without_games(bx, kind, row["team"], pid, set(outs), start_ts, cut_ts) if outs else (0, None)
    al = allocate(sin["rotation"], sin["budget"], pid, set(outs), sp, wo)
    if al["capped"]:
        flags.append("share_capped")
    comp.update(
        basis="rotation_state_known", before=al["present"][pid], after=al["after"][pid],
        availability={"state": "known", "why": av.get("why"), "report_read_at": av.get("report_read_at")},
        teammates_out=[{"player_id": k, "espn_id": eid_of[k], "name": sin["who"][k][1], "pos": sin["who"][k][2],
                        "share": al["present"][k], "ruling": o["out"], "observed_at": o["out_observed_at"],
                        "first_observed_at": o.get("out_since"), "source": o["out_source"], "status": o["status"],
                        "fantasy_status": o["fantasy_status"], "return_date": o["return_date"]}
                       for k, o in outs.items()],
        redistribution={**{k: al[k] for k in ("vacated", "gain_proportional", "share_proportional", "without_games",
                                              "share_without", "unassigned", "capped", "scaled_to_budget", "budget")},
                        "rho": sp["rho"], "gamma": sp["gamma"], "kappa": sp["kappa"], "cap": sp["cap"],
                        "remaining_after": al["after"]})
    return comp, al["present"][pid], al["after"][pid], av


def qb_role(bx, row, start_ts, cut_ts, avail_fn, flags):
    """Is the target the confirmed starting quarterback? -> ({"basis", ...} | {"reason"}, av)."""
    pid = row["player_id"]
    last = bx.prior(row["team"], start_ts, cut_ts, 1, WIN_DAYS)
    if not last:
        return {"reason": "team_window_short"}, None
    qbs = [p for p in bx.players.get((last[0]["game_id"], row["team"]), ()) if p["pass_att"] >= 1]
    if not qbs:
        return {"reason": "qb_starter_unconfirmed"}, None
    prim = max(qbs, key=lambda p: p["pass_att"])
    own = bx.own(pid, start_ts, cut_ts)
    me_eid = next((g["espn_id"] for g in reversed(own) if g["espn_id"]), None)
    av = _avail(avail_fn, [prim["espn_id"], me_eid])
    me = av["players"].get(me_eid) if me_eid else None
    if me and me.get("out") and av["state"] == "known":
        return {"reason": "target_ruled_out"}, av
    if av["state"] != "known":
        flags.append("availability_unknown")
    if prim["player_id"] == pid:
        return {"basis": "incumbent_primary_passer", "last_game": last[0]["game_id"],
                "last_game_pass_att": prim["pass_att"]}, av
    pinfo = av["players"].get(prim["espn_id"]) if prim["espn_id"] else None
    if av["state"] == "known" and pinfo and pinfo.get("out"):
        flags.append("qb_change")
        return {"basis": "qb_change", "previous_starter": {
            "player_id": prim["player_id"], "name": prim["name"], "ruling": pinfo["out"],
            "observed_at": pinfo["out_observed_at"], "first_observed_at": pinfo.get("out_since"),
            "source": pinfo["out_source"]}}, av
    return {"reason": "qb_starter_unconfirmed"}, av


def pmf_of(market, mean, params):
    lo, ks = dists.grid(market)
    d = params["dispersion"][market]
    if d["family"] == "negbin":
        p = dists.negbin(np.array([max(float(mean), 1e-6)]), float(d["alpha"]), lo, ks)[0]
    else:
        sd = float(d["sd0"]) + float(d["sd1"]) * max(float(mean), 0.0)
        p = dists.normal(np.array([float(mean)]), np.array([sd * sd]), lo, ks)[0]
    return np.asarray(p, float), lo, ks


# --------------------------------------------------------------------------------------------------------- forecast
def forecast(bx, params, row, at, market, line=None, avail_fn=None):
    """One player-game-market. row = {"team", "opp", "home", "player_id", "start_utc"}; line = the GAME line
    {"team_spread", "implied_total"} or None (never the prop line); avail_fn(espn ids) -> read_availability result."""
    start_ts, cut_ts = _ts(row["start_utc"]), _ts(at)
    pid, flags, comp = row["player_id"], [], {}

    def no(reason, av=None):
        return {"ok": False, "reason": reason, "components": comp, "flags": flags, "availability": av}
    own = bx.own(pid, start_ts, cut_ts)
    if not own:
        return no("player_history_short")
    pos = own[-1]["pos"]
    vin, why = volume_inputs(bx, row["team"], row["opp"], row["home"], start_ts, cut_ts, line)
    if vin is None:
        return no(why)
    v = volume(vin, params)
    if vin["line_missing"]:
        flags.append("line_missing")
    comp["team_volume"] = {**{k: v[k] for k in ("plays", "rate_c", "rate_a", "carries_nonqb", "pass_att", "targets")},
                           "without_game_script": {k: v["no_script"][k] for k in ("plays", "carries_nonqb", "pass_att",
                                                                                 "targets")},
                           **{k: vin.get(k) for k in (
                               "ew_plays", "ew_rate_nonqb_carries", "ew_rate_pass_att", "ew_opp_plays_allowed",
                               "ew_opp_rate_nonqb_carries_allowed", "ew_opp_rate_pass_att_allowed", "qb_carry_share",
                               "targets_per_att", "kneels_per_game", "home", "team_games", "opp_games", "line_missing",
                               "team_spread", "implied_total")},
                           "qb_carries": "scrambles, kneel-downs and designed QB runs are QB carries: outside "
                                         "carries_nonqb; scramble vs designed run not separated (no play type)"}
    newest = [vin["newest_box_start"], own[-1]["start"]]
    av = None
    lv = params["level"][market]
    if market == "rush_att" and pos in BACKS:
        sc, s0, s1, av = _share_part(bx, "carry", params, row, start_ts, cut_ts, avail_fn, flags)
        if s0 is None:
            return no(sc["reason"], av)
        comp["share"] = sc
        mean, before = v["carries_nonqb"] * s1 * lv, v["carries_nonqb"] * s0 * lv
        newest.append(sc["newest_box_start"])
    elif market in ("rush_att", "pass_yds"):
        if pos != "QB":
            return no("not_a_rusher" if market == "rush_att" else "not_a_quarterback")
        role, av = qb_role(bx, row, start_ts, cut_ts, avail_fn, flags)
        if "reason" in role:
            return no(role["reason"], av)
        comp["qb_role"] = role
        change = role["basis"] == "qb_change"
        starts = [g for g in own if g["pass_att"] >= STARTER_ATT]
        if market == "rush_att":
            if len(starts) < MIN_APP:
                return no("player_history_short", av)
            tc = [bx.row[(g["game_id"], g["team"])]["carries"] for g in starts]
            _, w = _ew(tc)
            q = float(np.dot(w, [g["carries"] for g in starts])) / max(float(np.dot(w, tc)), 1e-9)
            team_carries = v["carries_nonqb"] / max(1.0 - vin["qb_carry_share"], 0.3)
            comp["share"] = {"of": "team_carries", "basis": "qb_own_share_in_starts", "own_share": q, "before": q,
                             "after": q, "starts": len(starts), "team_carries": team_carries, "teammates_out": [],
                             "redistribution": None}
            mean = before = team_carries * q * lv
        else:
            att = sum(g["pass_att"] for g in own)
            yds = sum(g["pass_yds"] for g in own)
            k = K_YPA_CHANGE if change else K_YPA
            ypa = _shrunk(yds, att, params["priors"]["ypa"], k)
            a = v["pass_att"] * (float(params["qb_change_att"]) if change else 1.0)
            comp["efficiency"] = {"yards_per_attempt": ypa, "own_attempts": att, "prior": params["priors"]["ypa"],
                                  "pseudo_attempts": k, "team_pass_att": a,
                                  "qb_change_factor": params["qb_change_att"] if change else None}
            mean = a * ypa * lv
            before = v["pass_att"] * ypa * lv
    else:                                                 # rec / rec_yds
        if pos not in RECEIVERS:
            return no("not_a_receiver")
        sc, s0, s1, av = _share_part(bx, "target", params, row, start_ts, cut_ts, avail_fn, flags)
        if s0 is None:
            return no(sc["reason"], av)
        comp["share"] = sc
        tg = sum(g["targets"] for g in own)
        pr = params["priors"]["catch" if market == "rec" else "ypt"]
        prior = pr.get(pos, pr["all"])
        if market == "rec":
            eff = _shrunk(sum(g["rec"] for g in own), tg, prior, K_CATCH)
        else:
            eff = _shrunk(sum(g["rec_yds"] for g in own), tg, prior, K_YPT)
        comp["efficiency"] = {"per_target": eff, "own_targets": tg, "prior": prior,
                              "pseudo_targets": K_CATCH if market == "rec" else K_YPT,
                              "expected_targets": v["targets"] * s1}
        mean, before = v["targets"] * s1 * eff * lv, v["targets"] * s0 * eff * lv
        newest.append(sc["newest_box_start"])
    pmf, lo, ks = pmf_of(market, mean, params)
    comp["mean"] = {"value": mean, "before_teammates": before, "teammate_component": mean - before, "level": lv}
    comp["dispersion"] = params["dispersion"][market]
    return {"ok": True, "mean": float(pmf @ ks), "model_mean": mean, "pmf": pmf, "lo": int(lo), "components": comp,
            "flags": flags, "box_known_at": _iso(_dt(max(newest)) + timedelta(hours=KNOWN_AFTER_H)),
            "availability_observed_at": (av or {}).get("newest_observed"), "availability": av}


# ------------------------------------------------------------------------------------------------------------ fit
def _ols(X, y, ridge=1e-6):
    X, y = np.asarray(X, float), np.asarray(y, float)
    return np.linalg.solve(X.T @ X + ridge * np.eye(X.shape[1]), X.T @ y)


def _fit_share(bx, kind, games, params):
    """rho / gamma / kappa / cap of one share kind on the games where a rotation member did not appear."""
    col, group = KINDS[kind]["col"], KINDS[kind]["group"]
    shares, cases = [], []
    for team, g in games:
        tot = bx.total(g, kind)
        here = {p["player_id"]: p for p in bx.players.get((g["game_id"], team), ()) if p["pos"] in group}
        if tot <= 0:
            continue
        done = False
        for pid, p in here.items():
            if not p["appeared"]:
                continue
            shares.append(p[col] / tot)
            if done:
                continue
            sin, _ = share_inputs(bx, kind, team, pid, g["ts"], g["ts"])
            if sin is None:
                continue
            done = True
            rot = sin["rotation"]
            tq = sum(rot.values())
            sc = min(1.0, sin["budget"] / tq) if tq > 0 else 1.0
            out = {k for k in rot if not (k in here and here[k]["appeared"]) and rot[k] * sc >= MIN_VACANT_FIT}
            if not out:
                continue
            for k in rot:
                if k in out or k not in here or not here[k]["appeared"]:
                    continue
                s2, _ = share_inputs(bx, kind, team, k, g["ts"], g["ts"])
                if s2 is not None:
                    cases.append((s2["rotation"], s2["budget"], k, out,
                                  without_games(bx, kind, team, k, out, g["ts"], g["ts"]), here[k][col] / tot))
    cap = float(np.quantile(shares, 0.99))
    best = None
    for rho in [round(0.05 * i, 2) for i in range(21)]:
        for gamma in (1.0, 1.5, 2.0):
            for kappa in (1.0, 2.0, 4.0, 8.0, 1e9):
                pr = {"rho": rho, "gamma": gamma, "kappa": kappa, "cap": cap}
                sse = sum((allocate(r, b, k, o, pr, wo)["after"][k] - y) ** 2 for r, b, k, o, wo, y in cases)
                if best is None or sse < best[0] - 1e-12:
                    best = (sse, rho, gamma, kappa)
    base = sum((allocate(r, b, k, o, {"rho": 0.0, "gamma": 1.0, "kappa": 1e9, "cap": cap}, (0, None))["after"][k] - y)
               ** 2 for r, b, k, o, wo, y in cases)
    n = max(len(cases), 1)
    return ({"rho": best[1], "gamma": best[2], "kappa": best[3], "cap": cap},
            {"vacancy_cases": len(cases), "vacancy_rmse": math.sqrt(best[0] / n),
             "vacancy_rmse_no_transfer": math.sqrt(base / n)})


def fit(hcon, cutoff=FIT_CUTOFF, out_path=None):
    """Refit the frozen parameters on box scores only (final games started before `cutoff`), walk-forward features.
    The prop line is never read; the game line of the fit is the nflverse closing line in ds-1 (as rvs-1)."""
    bx = Boxes(hcon)
    cut = _ts(cutoff)
    lines = {r[0]: (r[1], r[2]) for r in hcon.execute("SELECT game_id, spread_home, total_line FROM games WHERE "
                                                      "league = 'nfl'")}
    games, X, Y = [], {"line": {v: [] for v in VOLS}, "noline": {v: [] for v in VOLS}}, {v: [] for v in VOLS}
    vins = []
    for team, gs in bx.team.items():
        for g in gs:
            if g["ts"] >= cut:
                continue
            sp, tot = lines.get(g["game_id"], (None, None))
            if sp is None or tot is None:
                continue
            t_sp = sp if g["home"] else -sp
            vin, _ = volume_inputs(bx, team, g["opp"], g["home"], g["ts"], g["ts"],
                                   {"team_spread": t_sp, "implied_total": tot / 2 - t_sp / 2})
            if vin is None:
                continue
            games.append((team, g))
            vins.append(vin)
            for v in VOLS:
                X["line"][v].append(vin["x"][v])
                X["noline"][v].append(vin["x"][v][:4])
            Y["plays"].append(g["plays"])
            Y["rate_c"].append(_logit((g["carries"] - g["qb_carries"]) / g["plays"]))
            Y["rate_a"].append(_logit(g["pass_att"] / g["plays"]))
    params = {"volume": {k: {"plays": [float(x) for x in _glm(X[k]["plays"], Y["plays"])],
                             "rate_c": [float(x) for x in _ols(X[k]["rate_c"], Y["rate_c"])],
                             "rate_a": [float(x) for x in _ols(X[k]["rate_a"], Y["rate_a"])]} for k in ("line", "noline")},
              "x_line": list(X_LINE), "x_noline": list(X_NOLINE), "share": {}}
    diag = {"team_games": len(games)}
    for kind in KINDS:
        params["share"][kind], diag[f"share_{kind}"] = _fit_share(bx, kind, games, params)
    # priors: catch rate / yards per target by position, league yards per attempt (all rows before the cutoff)
    acc = {}
    for rows in bx.players.values():
        for p in rows:
            if p["ts"] >= cut:
                continue
            for key in (p["pos"], "all") if p["pos"] in RECEIVERS else ():
                a = acc.setdefault(key, [0.0, 0.0, 0.0])
                a[0] += p["targets"]
                a[1] += p["rec"]
                a[2] += p["rec_yds"]
            if p["pos"] == "QB":
                a = acc.setdefault("qb", [0.0, 0.0])
                a[0] += p["pass_att"]
                a[1] += p["pass_yds"]
    params["priors"] = {"catch": {k: v[1] / v[0] for k, v in acc.items() if k != "qb" and v[0] > 0},
                        "ypt": {k: v[2] / v[0] for k, v in acc.items() if k != "qb" and v[0] > 0},
                        "ypa": acc["qb"][1] / acc["qb"][0]}
    # levels / dispersion on the availability-unknown path (own share, no redistribution) + the QB-change factor
    params["level"] = {m: 1.0 for m in MARKETS}
    params["qb_change_att"] = 1.0
    params["dispersion"] = {"rush_att": {"family": "negbin", "alpha": 0.3}, "rec": {"family": "negbin", "alpha": 0.3},
                            "rec_yds": {"family": "normal", "sd0": 10.0, "sd1": 0.5},
                            "pass_yds": {"family": "normal", "sd0": 40.0, "sd1": 0.1}}
    col = {"rush_att": "carries", "rec": "rec", "rec_yds": "rec_yds", "pass_yds": "pass_yds"}
    pred = {m: [] for m in MARKETS}
    chg_num = chg_den = 0.0
    for (team, g), vin in zip(games, vins):
        vv = volume(vin, params)
        prev = bx.prior(team, g["ts"], g["ts"], 1, WIN_DAYS)
        prim_prev = None
        if prev:
            q = [p for p in bx.players.get((prev[0]["game_id"], team), ()) if p["pass_att"] >= 1]
            prim_prev = max(q, key=lambda p: p["pass_att"])["player_id"] if q else None
        here = bx.players.get((g["game_id"], team), ())
        qn = [p for p in here if p["pass_att"] >= 1]
        prim_now = max(qn, key=lambda p: p["pass_att"])["player_id"] if qn else None
        if prim_prev and prim_now and prim_prev != prim_now:
            chg_num += g["pass_att"]
            chg_den += vv["pass_att"]
        for p in here:
            if not p["appeared"]:
                continue
            row = {"team": team, "opp": g["opp"], "home": g["home"], "player_id": p["player_id"], "start_utc": g["start"]}
            for m in MARKETS:
                if m == "pass_yds" and (p["player_id"] != prim_now or prim_prev != prim_now):
                    continue
                if m == "rush_att" and p["pos"] == "QB" and (p["player_id"] != prim_now or prim_prev != prim_now):
                    continue
                if (m == "rush_att" and p["pos"] not in BACKS + ("QB",)) or (m in ("rec", "rec_yds") and
                                                                           p["pos"] not in RECEIVERS):
                    continue
                r = forecast(bx, params, row, g["start"], m, {"team_spread": vin["team_spread"],
                                                              "implied_total": vin["implied_total"]}, None)
                if r["ok"]:
                    pred[m].append((r["model_mean"], p[col[m]]))
    params["qb_change_att"] = float(chg_num / chg_den) if chg_den > 0 else 1.0
    for m in MARKETS:
        mu = np.array([a for a, _ in pred[m]])
        y = np.array([b for _, b in pred[m]])
        lv = float(y.sum() / max(mu.sum(), 1e-9))
        params["level"][m] = lv
        mu = np.maximum(mu * lv, 1e-6)
        if params["dispersion"][m]["family"] == "negbin":
            grid = [round(0.01 * i, 2) for i in range(1, 151)]
            ll = [dists.nb_loglik(y, mu, a_) for a_ in grid]
            params["dispersion"][m] = {"family": "negbin", "alpha": float(grid[int(np.argmax(ll))])}
        else:
            b = _ols(np.column_stack([np.ones(len(mu)), mu]), np.abs(y - mu) * math.sqrt(math.pi / 2))
            params["dispersion"][m] = {"family": "normal", "sd0": float(max(b[0], 1.0)), "sd1": float(max(b[1], 0.0))}
        diag[m] = {"player_games": int(len(y)), "mae_unknown_mode": float(np.abs(mu - y).mean()),
                   "bias_unknown_mode": float((mu - y).mean())}
    art = {"model_version": VERSION, "sport": SPORT, "markets": list(MARKETS), "not_covered": NOT_COVERED,
           "fitted_at": _now(), "cutoff": cutoff,
           "source": "ds-1 box scores (nfl_tg / nfl_pg), final games started before the cutoff; game line = nflverse "
                     "closing line; the prop line and every market chance are never an input",
           "register": "sports/research/REGISTER.md A18", "protocol_id": PROTOCOL_ID,
           "constants": {"half_life_games": HL, "vol_games": VOL_GAMES, "vol_days": VOL_DAYS, "min_vol_games": MIN_VOL,
                         "window_games": WIN_GAMES, "window_days": WIN_DAYS, "min_appearances": MIN_APP,
                         "rotation_last_n": LAST_N, "without_games": WO_GAMES, "min_vacant_fit": MIN_VACANT_FIT,
                         "own_games": OWN_GAMES, "k_catch": K_CATCH, "k_ypt": K_YPT, "k_ypa": K_YPA,
                         "k_ypa_change": K_YPA_CHANGE, "starter_att": STARTER_ATT,
                         "report_max_age_h": fwdrec.REPORT_MAX_AGE_H},
           "params": params,
           "diagnostics": {**diag, "note": "in-sample fit descriptions on the availability-unknown path, not a held-out "
                                           "score"}}
    art["sha"] = _sha(art["params"])[:16]
    Path(out_path or ARTIFACT).write_text(json.dumps(art, indent=1, sort_keys=True), encoding="utf-8")
    return art


def load(art_path=None):
    """The frozen artifact when its content sha agrees, else None (rvs-2 then records nothing)."""
    p = Path(art_path or ARTIFACT)
    if not p.exists():
        return None
    try:
        a = json.loads(p.read_text(encoding="utf-8"))
        if a.get("model_version") != VERSION or a.get("sha") != _sha(a.get("params"))[:16]:
            return None
        if a["params"]["x_line"] != list(X_LINE) or a["params"]["x_noline"] != list(X_NOLINE):
            return None
        if sorted(a["params"]["level"]) != sorted(MARKETS):
            return None
    except (ValueError, KeyError, TypeError):
        return None
    return a


# --------------------------------------------------------------------------------------------------------- recorder
class Recorder(fwdrec.Recorder):
    PREFIX, VERSION, SPORT, ENV = "rvs2", VERSION, SPORT, "SPORTS_SHADOW_RVS2"
    # Preserve the four-market fitted artifact; nry-1 is a point-only extension.
    MARKETS = MARKETS + ("rush_yds",)
    PROTOCOLS = {"*": {"id": PROTOCOL_ID, "hash": PROTOCOL, "registration": REGISTRATION}}

    def _prepare(self):
        at = self.forecast_at
        self.bx = Boxes(self.hcon, _iso(_dt(at) - timedelta(days=VOL_DAYS + 30)))
        self.ncon = fwdrec.news_con()
        self.read_at = fwdrec.report_read_at(self.ncon, SPORT, at) if self.ncon is not None else None
        self._lines = {}

    def _candidate(self, market, urow, start, event_id):
        at, ncon, read_at = self.forecast_at, self.ncon, self.read_at
        if market == "rush_yds":
            from . import rush_efficiency
            if not rush_efficiency.enabled():
                return {"ok": False, "reason": "rush_efficiency_disabled", "flags": []}
            if not getattr(self, "_yards_read", False):
                rush_efficiency.attach(self.bx, self.hcon, _iso(_dt(at) - timedelta(days=VOL_DAYS + 30)))
                self._yards_read = True
        lk = (urow["game_id"], urow["home"])
        if lk not in self._lines:
            self._lines[lk] = _game_line(self.hcon, urow["game_id"], urow["home"], at)
        line, line_at, lflag = self._lines[lk]
        res = forecast(self.bx, self.art["params"],
                       {"team": urow["team"], "opp": urow["opp"], "home": urow["home"],
                        "player_id": urow["player_id"], "start_utc": start}, at,
                       "rush_att" if market == "rush_yds" else market, line,
                       lambda ids: fwdrec.read_availability(ncon, SPORT, at, event_id, start, ids, read_at))
        if market == "rush_yds":
            res = rush_efficiency.with_yards(self.bx, {**urow, "start_utc": start}, at, res)
        if lflag:
            res["flags"].append(lflag)
        res["line_at"] = line_at if res.get("ok") else None
        return res

    def _row(self, market, *args, **kwargs):
        row, detail = super()._row(market, *args, **kwargs)
        if market == "rush_yds":
            from .rush_efficiency import VERSION as yards_version
            row["candidate_version"] += ":" + yards_version
        return row, detail

    def _finish(self):
        if getattr(self, "ncon", None) is not None:
            self.ncon.close()


def enabled():
    return Recorder.enabled()


def main(argv=None):
    import argparse
    import sqlite3
    ap = argparse.ArgumentParser(prog="python -m sports.model.rvs2")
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
