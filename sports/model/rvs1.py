"""rvs-1: NFL rush attempts = projected TEAM rush volume x PLAYER share, recorded prospectively in SHADOW
(sports/research/REGISTER.md A16; forward protocol rvs-1-rush-att-dec14-v1).

    E[carries] = V x s
    V  team carries expected in this game: frozen Poisson log-linear on the team's recent EW carries and plays, the
       carries the opponent has allowed, home, and game script (team spread, implied team total) when a game line is
       stored. No stored line -> the separately fitted no-line coefficients and the flag line_missing (never 0 / 22).
       Team carries are every rush in the box: QB scrambles and kneel-downs are included and NOT separated (ds-1 has no
       play type). They sit in the non-back share, which redistribution never touches.
    s  the back's share of team carries. Availability KNOWN (a league-report read within 24 h before the forecast time,
       or game-day lineup flags): the share among the rotation backs, and when a rotation back is definitely Out
       (availability.ruling on records observed at or before the forecast time) a fitted fraction rho of his share moves
       to the remaining rotation backs in proportion to q^gamma, blended with the team's own games without him when
       such games exist, capped; the rest stays unassigned (replacements). Availability UNKNOWN: the player's own share
       over the games he appeared in, flagged, no redistribution - never "everyone healthy".
    PMF  negative binomial on the sm-1 integer grid (dists.negbin), one frozen alpha.

Every component is kept per forecast (team volume and its parts, share before / after, who counted Out with the
observed time and archive row, flags). A missing required input -> no forecast, with the reason in the row.

The recorder runs inside the forward job after sm-1 wrote rush_att, for every PrizePicks / Underdog rush_att offer with a
stored sm-1 forecast, and writes append-only rows to <SPORTS_DATA_DIR>/model/shadow.db (rvs1_rows), pregame by WALL
CLOCK only (issued < scheduled start). Each run's rows are sealed as one batch (rvs1_seals: sha256 of the contract JSON).
Any error -> skipped and counted; sm-1 is never touched. Off switch: SPORTS_SHADOW_RVS1=0.

Probabilities here are RAW research values (raw_baseline_over / raw_candidate_over, push mass apart): the recorder has
no verified as-shown baseline, so it never writes baseline_over / candidate_over.

  python -m sports.model.rvs1 status
  python -m sports.model.rvs1 compare
  python -m sports.model.rvs1 export --since <iso>      sealed batches as JSON (read-only; digest recomputable)
  python -m sports.model.rvs1 fit <history.db>          workstation: refit the frozen artifact (box scores only)
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from .. import config, research_recorders
from . import dists

VERSION = "rvs-1"
SPORT = "nfl"
MARKET = "rush_att"
PERIOD = "full_game"
PROTOCOL_ID = "rvs-1-rush-att-dec14-v1"
PROTOCOL = "de3e0002424509c04b785eb114d613df4d3a142dd16985bef88d3ad79193f313"
REGISTRATION = "2026-12-14T07:56:27Z"
TARGETS = ("prizepicks", "underdog")
ART_DIR = Path(__file__).resolve().parent / "artifacts"
ARTIFACT = ART_DIR / "rvs1_nfl.json"
FIT_CUTOFF = "2026-10-23T00:00:00Z"
BACKS = ("RB", "FB")
HL = 4.0                    # EW half-life in games (the sm-1 NFL opportunity half-life)
VOL_GAMES, VOL_DAYS, MIN_VOL = 8, 400, 3
WIN_GAMES, WIN_DAYS, MIN_APP, LAST_N = 6, 63, 2, 3
WO_GAMES = 10
MIN_VACANT_FIT = 0.10
REPORT_MAX_AGE_H = 24
KNOWN_AFTER_H = 6           # ds-1 rule: an NFL box is public 6 h after the start (datasets.KNOWN_AFTER_H)
MAX_ROWS_PER_RUN = 2000
X_LINE = ("const", "log_ew_team_carries", "log_ew_team_plays", "log_ew_opp_allowed", "home", "team_spread_7",
          "implied_total_c5")
X_NOLINE = X_LINE[:5]
_ON = {"1", "true", "yes", "on"}
_STATUS = {"out": "out", "injured reserve": "injured_reserve", "suspension": "suspended", "suspended": "suspended"}


def enabled():
    return os.environ.get("SPORTS_SHADOW_RVS1", research_recorders.default()).strip().lower() in _ON


def _sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=float).encode("utf-8")).hexdigest()


def digest(obj):
    """The forward review contract's digest: sha256 of the JSON with sort_keys, separators (',', ':'), no NaN."""
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dt(s):
    if not s:
        return None
    try:
        t = datetime.fromisoformat(str(s).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _iso(t):
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts(s):
    t = _dt(s)
    return t.timestamp() if t else None


def _f(x):
    return None if x is None or x != x else float(x)


def raw_event(event_id):
    """The archive keys a game on the raw ESPN number, the forecast on nfl:espn:<number> (join repaired in PR #335)."""
    s = str(event_id or "").rsplit(":", 1)[-1]
    return s if s.isdigit() else None


# ------------------------------------------------------------------------------------------------------- box scores
class Boxes:
    """Final NFL team / player box rows of ds-1 (read-only). prior() is point-in-time: games that started before the
    forecast game AND whose box was public (start + 6 h) at the cut."""

    def __init__(self, hcon, since=None):
        w = " AND g.start_utc >= ?" if since else ""
        a = (since,) if since else ()
        self.team, self.row, self.players = {}, {}, {}
        for r in hcon.execute("SELECT t.game_id, t.team, t.opp, t.home, t.plays, t.carries, g.start_utc, g.season "
                              "FROM nfl_tg t JOIN games g ON g.league = 'nfl' AND g.game_id = t.game_id "
                              "WHERE g.status = 'final'" + w + " ORDER BY g.start_utc, t.game_id", a):
            ts = _ts(r[6])
            if ts is None or r[5] is None:
                continue
            d = {"game_id": r[0], "team": r[1], "opp": r[2], "home": int(r[3] or 0), "plays": _f(r[4]),
                 "carries": float(r[5]), "start": r[6], "ts": ts, "season": r[7]}
            self.team.setdefault(r[1], []).append(d)
            self.row[(r[0], r[1])] = d
        for r in hcon.execute("SELECT p.game_id, p.team, p.player_id, p.espn_id, p.name, p.position, p.carries, "
                              "p.offense_snaps FROM nfl_pg p JOIN games g ON g.league = 'nfl' AND g.game_id = p.game_id "
                              "WHERE g.status = 'final' AND (COALESCE(p.carries, 0) > 0 OR p.position IN ('RB', 'FB'))"
                              + w, a):
            self.players.setdefault((r[0], r[1]), []).append(
                {"player_id": r[2], "espn_id": str(r[3]) if r[3] not in (None, "") else None, "name": r[4],
                 "back": r[5] in BACKS, "carries": float(r[6] or 0.0),
                 "appeared": bool((r[6] or 0) > 0 or (r[7] or 0) > 0)})
        self.last_pos = {}
        for (gid, team), rows in self.players.items():
            ts = self.row.get((gid, team), {}).get("ts")
            if ts is None:
                continue
            for p in rows:
                if p["appeared"] and (p["player_id"] not in self.last_pos or ts > self.last_pos[p["player_id"]][0]):
                    self.last_pos[p["player_id"]] = (ts, p["back"], team)

    def prior(self, team, start_ts, cut_ts, n, days):
        out = [g for g in self.team.get(team, ()) if g["ts"] < start_ts and g["ts"] + KNOWN_AFTER_H * 3600 <= cut_ts
               and g["ts"] >= start_ts - days * 86400]
        return out[-n:]

    def reconciled(self, g):
        rows = self.players.get((g["game_id"], g["team"]), ())
        return bool(rows) and abs(sum(p["carries"] for p in rows) - g["carries"]) < 0.5


def _ew(vals):
    """EW mean, newest (last) weight 1, half-life HL games."""
    n = len(vals)
    w = np.array([0.5 ** ((n - 1 - i) / HL) for i in range(n)])
    return float(np.dot(w, vals) / w.sum()), w


# ------------------------------------------------------------------------------------------------------ team volume
def volume_inputs(bx, team, opp, home, start_ts, cut_ts, line=None):
    """-> ({"x_line" | "x_noline", parts ...}, None) or (None, reason). line = {"team_spread", "implied_total"} or None."""
    tg = bx.prior(team, start_ts, cut_ts, VOL_GAMES, VOL_DAYS)
    if len(tg) < MIN_VOL or any(g["plays"] is None for g in tg):
        return None, "team_history_short"
    og = bx.prior(opp, start_ts, cut_ts, VOL_GAMES, VOL_DAYS)
    allowed = [bx.row[(g["game_id"], g["opp"])]["carries"] for g in og if (g["game_id"], g["opp"]) in bx.row]
    if len(allowed) < MIN_VOL:
        return None, "opponent_history_short"
    car, _ = _ew([g["carries"] for g in tg])
    plays, _ = _ew([g["plays"] for g in tg])
    alw, _ = _ew(allowed)
    base = [1.0, math.log(max(car, 1.0)), math.log(max(plays, 1.0)), math.log(max(alw, 1.0)), float(home)]
    out = {"ew_team_carries": car, "ew_team_plays": plays, "ew_opp_allowed_carries": alw, "home": int(home),
           "team_games": len(tg), "opp_games": len(allowed), "newest_box_start": max(tg[-1]["start"], og[-1]["start"]),
           "x_noline": base, "line_missing": line is None}
    if line is not None:
        out["team_spread"], out["implied_total"] = float(line["team_spread"]), float(line["implied_total"])
        out["x_line"] = base + [out["team_spread"] / 7.0, (out["implied_total"] - 22.0) / 5.0]
    return out, None


def volume(vin, params):
    """-> (V, V without game script). With no line V is the no-line model itself."""
    v0 = float(math.exp(np.dot(vin["x_noline"], params["beta_noline"])))
    if vin["line_missing"]:
        return v0, v0
    return float(math.exp(np.dot(vin["x_line"], params["beta_line"]))), v0


# ----------------------------------------------------------------------------------------------------- player share
def share_inputs(bx, team, player_id, start_ts, cut_ts):
    """The target's and the rotation backs' own shares over the team's recent window. -> (dict, None) | (None, reason)."""
    lp = bx.last_pos.get(player_id)
    if lp is None:
        return None, "player_history_short"
    if not lp[1]:
        return None, "not_a_back"
    win = bx.prior(team, start_ts, cut_ts, WIN_GAMES, WIN_DAYS)
    if len(win) < MIN_APP:
        return None, "team_window_short"
    if not all(bx.reconciled(g) for g in win):
        return None, "team_total_unreconciled"
    _, w = _ew([g["carries"] for g in win])
    num, den, apps, last, who = {}, {}, {}, {}, {}
    rb_num = 0.0
    for i, g in enumerate(win):
        for p in bx.players.get((g["game_id"], team), ()):
            if not p["back"]:
                continue
            rb_num += w[i] * p["carries"]
            if not p["appeared"]:
                continue
            k = p["player_id"]
            num[k] = num.get(k, 0.0) + w[i] * p["carries"]
            den[k] = den.get(k, 0.0) + w[i] * g["carries"]
            apps[k] = apps.get(k, 0) + 1
            last[k] = i
            who[k] = (p["espn_id"], p["name"])
    if apps.get(player_id, 0) < MIN_APP:
        return None, "player_history_short"
    tot = float(np.dot(w, [g["carries"] for g in win]))
    rot = {k: num[k] / den[k] for k in num if den[k] > 0 and apps[k] >= MIN_APP and
           (last[k] >= len(win) - LAST_N or k == player_id)}
    return {"q": rot[player_id], "rotation": rot, "apps": {k: apps[k] for k in rot}, "who": {k: who[k] for k in rot},
            "rb_budget": rb_num / tot if tot > 0 else 0.0, "window_games": [g["game_id"] for g in win],
            "newest_box_start": win[-1]["start"], "target_in_last3": last[player_id] >= len(win) - LAST_N}, None


def without_games(bx, team, player_id, out_ids, start_ts, cut_ts):
    """The team's games (last WO_GAMES, same season as the newest) that every Out back missed and the target played.
    -> (n, target share of team carries in them) or (0, None)."""
    gs = bx.prior(team, start_ts, cut_ts, WO_GAMES, VOL_DAYS)
    if not gs or not out_ids:
        return 0, None
    gs = [g for g in gs if g["season"] == gs[-1]["season"] and bx.reconciled(g)]
    c = t = 0.0
    n = 0
    for g in gs:
        here = {p["player_id"]: p for p in bx.players.get((g["game_id"], team), ()) if p["appeared"]}
        if player_id in here and not any(o in here for o in out_ids):
            c += here[player_id]["carries"]
            t += g["carries"]
            n += 1
    return (n, c / t) if n and t > 0 else (0, None)


def allocate(rot, budget_rb, target, out_ids, params, wo=(0, None)):
    """Shares with every rotation back's state known. -> components dict; `after` = {remaining back: share}.
    Conservation: sum(after) + unassigned == rotation budget (the present-state shares of ALL rotation backs)."""
    tot_q = sum(rot.values())
    scale = min(1.0, budget_rb / tot_q) if tot_q > 0 else 1.0
    p = {k: v * scale for k, v in rot.items()}
    budget = sum(p.values())
    out = [k for k in rot if k in out_ids]
    rem = [k for k in rot if k not in out_ids]
    vac = sum(p[k] for k in out)
    g = float(params["gamma"])
    den = sum(rot[k] ** g for k in rem)
    gain = {k: (params["rho"] * vac * rot[k] ** g / den if den > 0 else 0.0) for k in rem}
    after = {k: p[k] + gain[k] for k in rem}
    prop_t = after.get(target)
    n_wo, s_wo = wo
    if n_wo and s_wo is not None and target in after and vac > 0:
        kap = float(params["kappa"])
        after[target] = (n_wo * s_wo + kap * after[target]) / (n_wo + kap)
    capped = [k for k in rem if after[k] > params["cap"]]
    for k in capped:
        after[k] = float(params["cap"])
    tot = sum(after.values())
    scaled = tot > budget + 1e-12
    if scaled:
        after = {k: v * budget / tot for k, v in after.items()}
    return {"present": p, "budget": budget, "vacated": vac, "gain_proportional": gain.get(target, 0.0),
            "share_proportional": prop_t, "without_games": n_wo, "share_without": s_wo, "after": after,
            "unassigned": max(budget - sum(after.values()), 0.0), "capped": target in capped, "scaled_to_budget": scaled,
            "scale_present": scale}


# ------------------------------------------------------------------------------------------- pregame availability
def report_read_at(ncon, at):
    """The newest league-report read known at `at`: the newest archived change or the newest unchanged sighting."""
    a = ncon.execute("SELECT MAX(observed_at) FROM news WHERE sport = 'sports' AND event = '' AND observed_at <= ? AND "
                     "kind = 'injury' AND scope = 'league:nfl'", (at,)).fetchone()[0]
    b = ncon.execute("SELECT MAX(last_seen_at) FROM current WHERE sport = 'sports' AND kind = 'injury' AND "
                     "scope = 'league:nfl' AND last_seen_at <= ?", (at,)).fetchone()[0]
    return max([x for x in (a, b) if x], default=None)


def read_availability(ncon, at, event_id, start_utc, espn_ids, read_at=False):
    """Point-in-time teammate availability from the pgn-1 archive: ONLY rows with observed_at <= at.
    -> {"state": "known" | "unknown", "why", "report_read_at", "players": {espn_id: {...}}, "newest_observed"}.
    players[..]["out"] is the availability.ruling code (the definite-Out bar of the live hold) or None."""
    from .. import availability
    res = {"state": "unknown", "why": "archive_unavailable", "report_read_at": None, "players": {},
           "newest_observed": None, "lineup_flags": False}
    if ncon is None:
        return res
    raw = raw_event(event_id)
    if read_at is False:                                # the caller may pass the run's one read (None = no read known)
        read_at = report_read_at(ncon, at)
    res["report_read_at"] = read_at
    t_at = _dt(at)
    fresh = bool(read_at and _dt(read_at) is not None and _dt(read_at) >= t_at - timedelta(hours=REPORT_MAX_AGE_H))
    subs = {f"nfl:player:espn:{e}": e for e in espn_ids if e}
    latest, since = {}, {}
    ids = sorted(subs)
    for k in range(0, len(ids), 200):
        part = ids[k:k + 200]
        for r in ncon.execute(
                "SELECT id, subject, kind, scope, event, observed_at, start_at, payload FROM news WHERE sport = 'sports' "
                f"AND subject IN ({','.join('?' * len(part))}) AND observed_at <= ? AND kind IN ('injury', 'lineup') "
                "ORDER BY observed_at, id", part + [at]):
            if r[2] == "injury" and (r[3] != "league:nfl" or r[4]):
                continue
            if r[2] == "lineup" and (raw is None or str(r[4]) != raw or r[3] != f"event:nfl:{raw}"):
                continue
            latest[(r[1], r[2])] = r
            if r[2] == "injury":                               # first row of the unbroken run of rulings (see out_since)
                try:
                    pj = json.loads(r[7])
                except ValueError:
                    pj = None
                ok = isinstance(pj, dict) and not pj.get("absent") and availability.ruling(
                    SimpleNamespace(present="yes", status=_STATUS.get(str(pj.get("status") or "").strip().lower(), "other"),
                                    as_of=pj.get("espn_date")), pj, start_utc) is not None
                since[r[1]] = (since.get(r[1]) or r[5]) if ok else None
    newest, mismatch = read_at, False
    for sub, eid in subs.items():
        inj, lu = latest.get((sub, "injury")), latest.get((sub, "lineup"))
        p_inj = p_lu = None
        if inj is not None:
            try:
                p_inj = json.loads(inj[7])
            except ValueError:
                p_inj = None
            if isinstance(p_inj, dict) and p_inj.get("absent"):
                p_inj = None                                   # tombstone: no longer listed
        if lu is not None:
            try:
                p_lu = json.loads(lu[7])
            except ValueError:
                p_lu = None
            if not isinstance(p_lu, dict) or p_lu.get("absent"):
                p_lu = None
            elif _dt(lu[6]) is None or _dt(lu[6]) != _dt(start_utc):
                p_lu, mismatch = None, True                    # archived for another scheduled start: not this game
        rec = None
        if isinstance(p_inj, dict):
            rec = SimpleNamespace(present="yes", status=_STATUS.get(str(p_inj.get("status") or "").strip().lower(), "other"),
                                  as_of=p_inj.get("espn_date"))
        code = availability.ruling(rec, p_inj, start_utc, p_lu)
        by = None
        if code:
            by = lu if code == "av_inactive" else inj
        info = {"out": code, "listed": isinstance(p_inj, dict),
                "status": (p_inj or {}).get("status"), "fantasy_status": (p_inj or {}).get("fantasy_status"),
                "return_date": (p_inj or {}).get("return_date"), "injury_observed_at": inj[5] if p_inj else None,
                "lineup_observed_at": lu[5] if p_lu else None,
                "lineup": {k: p_lu.get(k) for k in ("active", "starter", "did_not_play")} if p_lu else None,
                "out_observed_at": by[5] if by is not None else None,      # the deciding (newest) archive row
                # when the unbroken run of report rulings began (an entry re-stated later keeps its first sighting)
                "out_since": (since.get(sub) if code and code != "av_inactive" else (by[5] if by is not None else None)),
                "out_source": {"archive_row": by[0], "kind": by[2], "scope": by[3]} if by is not None else None}
        res["players"][eid] = info
        for x in (info["injury_observed_at"], info["lineup_observed_at"]):
            if x and (newest is None or x > newest):
                newest = x
        res["lineup_flags"] = res["lineup_flags"] or p_lu is not None
    res["newest_observed"] = newest
    if mismatch:
        res["lineup_schedule_mismatch"] = True
    if fresh or res["lineup_flags"]:
        res["state"], res["why"] = "known", ("fresh_league_report" if fresh else "game_day_lineup_flags")
    else:
        res["why"] = "no_report_read" if not read_at else "report_stale"
    return res


# --------------------------------------------------------------------------------------------------------- forecast
def pmf_of(mean, alpha):
    lo, ks = dists.grid(MARKET)
    return np.asarray(dists.negbin(np.array([max(float(mean), 1e-6)]), float(alpha), lo, ks)[0], float), lo, ks


def forecast(bx, params, row, at, line=None, avail_fn=None):
    """One player-game. row = {"team", "opp", "home", "player_id", "start_utc"}; avail_fn(espn ids) -> read_availability
    result (None = no availability source: unknown). -> {"ok", "reason" | "mean", "pmf", "components", "flags", ...}."""
    start_ts, cut_ts = _ts(row["start_utc"]), _ts(at)
    comp, flags = {}, []
    sin, why = share_inputs(bx, row["team"], row["player_id"], start_ts, cut_ts)
    if sin is None:
        return {"ok": False, "reason": why, "components": comp, "flags": flags}
    vin, why = volume_inputs(bx, row["team"], row["opp"], row["home"], start_ts, cut_ts, line)
    if vin is None:
        return {"ok": False, "reason": why, "components": comp, "flags": flags}
    v, v0 = volume(vin, params)
    if vin["line_missing"]:
        flags.append("line_missing")
    if not sin["target_in_last3"]:
        flags.append("target_not_in_last3")
    pid = row["player_id"]
    eid_of = {k: sin["who"][k][0] for k in sin["rotation"]}
    av = avail_fn([e for e in eid_of.values() if e]) if avail_fn is not None else None
    if av is None:
        av = {"state": "unknown", "why": "no_availability_source", "players": {}, "report_read_at": None,
              "newest_observed": None}
    outs, unknown_ids = {}, [k for k, e in eid_of.items() if not e]
    for k, e in eid_of.items():
        info = av["players"].get(e) if e else None
        if info and info.get("out"):
            outs[k] = info
    if pid in outs and av["state"] == "known":
        return {"ok": False, "reason": "target_ruled_out", "components": comp, "flags": flags, "availability": av}
    known = av["state"] == "known" and not unknown_ids
    if av["state"] == "known" and unknown_ids:
        flags.append("teammate_id_unmapped")
    comp["team_volume"] = {"value": v, "without_game_script": v0, "game_script_effect": v - v0,
                           **{k: vin[k] for k in ("ew_team_carries", "ew_team_plays", "ew_opp_allowed_carries", "home",
                                                  "team_games", "opp_games", "line_missing")},
                           "team_spread": vin.get("team_spread"), "implied_total": vin.get("implied_total"),
                           "scrambles_kneels": "included in team carries, not separated (non-back share)"}
    rot_view = [{"player_id": k, "espn_id": eid_of[k], "name": sin["who"][k][1], "own_share": sin["rotation"][k],
                 "appearances": sin["apps"][k]} for k in sorted(sin["rotation"], key=lambda z: -sin["rotation"][z])]
    if not known:
        flags.append("availability_unknown")
        s_before = s_after = sin["q"]
        comp["share"] = {"basis": "own_appearances_unconditional", "own_share": sin["q"], "before": s_before,
                         "after": s_after, "rb_budget": sin["rb_budget"], "rotation": rot_view,
                         "availability": {"state": "unknown", "why": av.get("why"),
                                          "report_read_at": av.get("report_read_at")},
                         "teammates_out": [], "redistribution": None}
    else:
        wo = without_games(bx, row["team"], pid, set(outs), start_ts, cut_ts) if outs else (0, None)
        al = allocate(sin["rotation"], sin["rb_budget"], pid, set(outs), params, wo)
        s_before, s_after = al["present"][pid], al["after"][pid]
        if al["capped"]:
            flags.append("share_capped")
        comp["share"] = {
            "basis": "rotation_backs_state_known", "own_share": sin["q"], "before": s_before, "after": s_after,
            "rb_budget": sin["rb_budget"], "rotation": rot_view,
            "availability": {"state": "known", "why": av.get("why"), "report_read_at": av.get("report_read_at")},
            "teammates_out": [{"player_id": k, "espn_id": eid_of[k], "name": sin["who"][k][1],
                               "share": al["present"][k], "ruling": o["out"], "observed_at": o["out_observed_at"],
                               "first_observed_at": o.get("out_since"), "source": o["out_source"], "status": o["status"], "fantasy_status": o["fantasy_status"],
                               "return_date": o["return_date"]} for k, o in outs.items()],
            "redistribution": {k: al[k] for k in ("vacated", "gain_proportional", "share_proportional", "without_games",
                                                  "share_without", "unassigned", "capped", "scaled_to_budget", "budget")}}
        comp["share"]["redistribution"].update(rho=params["rho"], gamma=params["gamma"], kappa=params["kappa"],
                                               cap=params["cap"], remaining_after=al["after"])
    mean = v * s_after
    comp["mean"] = {"value": mean, "before_redistribution": v * s_before,
                    "teammate_component": v * (s_after - s_before), "team_volume_component_vs_recent":
                    (v - vin["ew_team_carries"]) * s_before}
    pmf, lo, ks = pmf_of(mean, params["alpha"])
    comp["dispersion"] = {"family": "negbin", "alpha": params["alpha"]}
    newest_obs = max([x for x in (av.get("newest_observed"),) if x], default=None)
    box_known = _iso(_dt(max(vin["newest_box_start"], sin["newest_box_start"])) + timedelta(hours=KNOWN_AFTER_H))
    return {"ok": True, "mean": float(pmf @ ks), "model_mean": mean, "pmf": pmf, "lo": int(lo), "components": comp,
            "flags": flags, "team_volume": v, "share_before": s_before, "share_after": s_after,
            "box_known_at": box_known, "availability_observed_at": newest_obs, "availability": av}


# ------------------------------------------------------------------------------------------------------------ fit
def _glm(X, y, ridge=1e-6, iters=60):
    X, y = np.asarray(X, float), np.asarray(y, float)
    b = np.zeros(X.shape[1])
    b[0] = math.log(max(y.mean(), 1e-6))
    for _ in range(iters):
        mu = np.exp(np.clip(X @ b, -20, 20))
        H = X.T @ (X * mu[:, None]) + ridge * np.eye(X.shape[1])
        step = np.linalg.solve(H, X.T @ (y - mu) - ridge * b)
        b = b + step
        if float(np.abs(step).max()) < 1e-10:
            break
    return b


def fit(hcon, cutoff=FIT_CUTOFF, out_path=None):
    """Refit the frozen parameters on box scores only (final games started before `cutoff`). Walk-forward inputs: every
    row's features use earlier public boxes. The prop line is never read; the game line is the nflverse closing line."""
    bx = Boxes(hcon)
    cut = _ts(cutoff)
    lines = {}
    for gid, home, sp, tot in hcon.execute("SELECT game_id, home, spread_home, total_line FROM games WHERE league = 'nfl'"):
        lines[gid] = (home, sp, tot)
    Xl, Xn, yv, rows = [], [], [], []
    for team, gs in bx.team.items():
        for g in gs:
            if g["ts"] >= cut:
                continue
            h, sp, tot = lines.get(g["game_id"], (None, None, None))
            line = None
            if sp is not None and tot is not None:
                ts_ = sp if g["home"] else -sp
                line = {"team_spread": ts_, "implied_total": tot / 2 - ts_ / 2}
            vin, _ = volume_inputs(bx, team, g["opp"], g["home"], g["ts"], g["ts"], line)
            if vin is None or line is None:
                continue
            Xl.append(vin["x_line"])
            Xn.append(vin["x_noline"])
            yv.append(g["carries"])
            rows.append((team, g, vin))
    yv = np.array(yv)
    params = {"beta_line": [float(x) for x in _glm(Xl, yv)], "beta_noline": [float(x) for x in _glm(Xn, yv)],
              "x_line": list(X_LINE), "x_noline": list(X_NOLINE)}
    # single-game RB shares -> cap; vacancy cases -> rho, gamma, kappa; unknown-mode means -> alpha
    shares, cases, mu_y = [], [], []
    for team, g, vin in rows:
        here = {p["player_id"]: p for p in bx.players.get((g["game_id"], team), ()) if p["back"]}
        v, _ = volume(vin, params)
        done = None
        for pid, p in here.items():
            if not p["appeared"]:
                continue
            if g["carries"] > 0:
                shares.append(p["carries"] / g["carries"])
            sin, _ = share_inputs(bx, team, pid, g["ts"], g["ts"])
            if sin is None:
                continue
            mu_y.append((v * sin["q"], p["carries"]))
            if done is None:
                done = sin
                rot = sin["rotation"]
                tot_q = sum(rot.values())
                sc = min(1.0, sin["rb_budget"] / tot_q) if tot_q > 0 else 1.0
                out = {k for k in rot if not (k in here and here[k]["appeared"]) and rot[k] * sc >= MIN_VACANT_FIT}
                if out and g["carries"] > 0:
                    for k in rot:
                        if k not in out and k in here and here[k]["appeared"]:
                            s2, _ = share_inputs(bx, team, k, g["ts"], g["ts"])
                            if s2 is None:
                                continue
                            cases.append((s2["rotation"], s2["rb_budget"], k, out,
                                          without_games(bx, team, k, out, g["ts"], g["ts"]),
                                          here[k]["carries"] / g["carries"]))
    params["cap"] = float(np.quantile(shares, 0.99))
    best = None
    for rho in [round(0.05 * i, 2) for i in range(21)]:
        for gamma in (1.0, 1.5, 2.0, 3.0):
            for kappa in (0.5, 1.0, 2.0, 4.0, 8.0, 1e9):
                pr = dict(params, rho=rho, gamma=gamma, kappa=kappa)
                sse = sum((allocate(r, b, k, o, pr, wo)["after"][k] - y) ** 2 for r, b, k, o, wo, y in cases)
                if best is None or sse < best[0] - 1e-12:
                    best = (sse, rho, gamma, kappa)
    params["rho"], params["gamma"], params["kappa"] = best[1], best[2], best[3]
    mu = np.array([m for m, _ in mu_y])
    y = np.array([c for _, c in mu_y])
    grid = [round(0.01 * i, 2) for i in range(1, 151)]
    ll = [float(np.sum(dists.nb_loglik(y, np.maximum(mu, 1e-6), a))) for a in grid]
    params["alpha"] = float(grid[int(np.argmax(ll))])
    base_sse = sum((allocate(r, b, k, o, dict(params, rho=0.0), (0, None))["after"][k] - yy) ** 2
                   for r, b, k, o, wo, yy in cases)
    pred_v = np.array([volume(vin, params)[0] for _, _, vin in rows])
    art = {"model_version": VERSION, "sport": SPORT, "market": MARKET, "fitted_at": _now(), "cutoff": cutoff,
           "source": "ds-1 box scores (nfl_tg / nfl_pg), final games started before the cutoff; game line = nflverse "
                     "closing line; the prop line is never an input",
           "register": "sports/research/REGISTER.md A16", "protocol_id": PROTOCOL_ID,
           "constants": {"half_life_games": HL, "vol_games": VOL_GAMES, "vol_days": VOL_DAYS, "min_vol_games": MIN_VOL,
                         "window_games": WIN_GAMES, "window_days": WIN_DAYS, "min_appearances": MIN_APP,
                         "rotation_last_n": LAST_N, "without_games": WO_GAMES, "min_vacant_fit": MIN_VACANT_FIT,
                         "report_max_age_h": REPORT_MAX_AGE_H},
           "params": params,
           "diagnostics": {"team_games": int(len(yv)), "volume_mae": float(np.abs(pred_v - yv).mean()),
                           "volume_mae_ew_only": float(np.abs(np.array([r[2]["ew_team_carries"] for r in rows]) - yv).mean()),
                           "vacancy_cases": len(cases), "vacancy_rmse": math.sqrt(best[0] / max(len(cases), 1)),
                           "vacancy_rmse_no_transfer": math.sqrt(base_sse / max(len(cases), 1)),
                           "player_games": int(len(y)), "carries_mae_unknown_mode": float(np.abs(mu - y).mean()),
                           "carries_bias_unknown_mode": float((mu - y).mean()),
                           "note": "in-sample coefficients; diagnostics are fit descriptions, not a held-out score"}}
    art["sha"] = _sha(art["params"])[:16]
    p = Path(out_path or ARTIFACT)
    p.write_text(json.dumps(art, indent=1, sort_keys=True), encoding="utf-8")
    return art


def load(art_path=None):
    """The frozen artifact when its content sha agrees, else None (rvs-1 then records nothing)."""
    p = Path(art_path or ARTIFACT)
    if not p.exists():
        return None
    try:
        a = json.loads(p.read_text(encoding="utf-8"))
        if a.get("model_version") != VERSION or a.get("sha") != _sha(a.get("params"))[:16]:
            return None
        if a["params"]["x_line"] != list(X_LINE) or a["params"]["x_noline"] != list(X_NOLINE):
            return None
    except (ValueError, KeyError, TypeError):
        return None
    return a


# ---------------------------------------------------------------------------------------------------------- storage
SCHEMA = """
CREATE TABLE IF NOT EXISTS rvs1_rows (row_id TEXT PRIMARY KEY, batch_id TEXT NOT NULL, seq INTEGER NOT NULL,
  offer_record_id TEXT, sport TEXT, event TEXT, player TEXT, stat TEXT, period TEXT, platform TEXT, line REAL,
  offer TEXT, revision TEXT, issued TEXT, start TEXT, known TEXT, baseline REAL, baseline_at TEXT,
  baseline_forecast_id TEXT, version TEXT, candidate_version TEXT, candidate REAL, missing TEXT, row_json TEXT NOT NULL,
  detail_json TEXT, content_sha TEXT);
CREATE INDEX IF NOT EXISTS rvs1_rows_batch ON rvs1_rows (batch_id, seq);
CREATE TABLE IF NOT EXISTS rvs1_seals (batch_id TEXT PRIMARY KEY, protocol TEXT, registered TEXT, sealed TEXT NOT NULL,
  digest TEXT NOT NULL, n INTEGER NOT NULL, forecast_at TEXT, version TEXT, candidate_version TEXT);
CREATE INDEX IF NOT EXISTS rvs1_seals_sealed ON rvs1_seals (sealed);
CREATE TABLE IF NOT EXISTS rvs1_last (offer_record_id TEXT PRIMARY KEY, content_sha TEXT NOT NULL, row_id TEXT);
CREATE TRIGGER IF NOT EXISTS rvs1_rows_no_update BEFORE UPDATE ON rvs1_rows
  BEGIN SELECT RAISE(ABORT, 'rvs-1 rows are append-only'); END;
CREATE TRIGGER IF NOT EXISTS rvs1_rows_no_delete BEFORE DELETE ON rvs1_rows
  BEGIN SELECT RAISE(ABORT, 'rvs-1 rows are append-only'); END;
CREATE TRIGGER IF NOT EXISTS rvs1_seals_no_update BEFORE UPDATE ON rvs1_seals
  BEGIN SELECT RAISE(ABORT, 'rvs-1 seals are append-only'); END;
CREATE TRIGGER IF NOT EXISTS rvs1_seals_no_delete BEFORE DELETE ON rvs1_seals
  BEGIN SELECT RAISE(ABORT, 'rvs-1 seals are append-only'); END;
"""


BUSY_S = 2.0                # rvs-1's own lock wait on shadow.db (the shared helper waits 30 s; ro-1 uses 2 s too)
MAX_ROWS = 100000           # stored rows at most (SPORTS_RVS1_MAX_ROWS); over it nothing is written, counted cap_skipped


def max_rows():
    try:
        return int(os.environ.get("SPORTS_RVS1_MAX_ROWS") or MAX_ROWS)
    except ValueError:
        return MAX_ROWS


def db(path=None):
    import sqlite3
    p = _path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p, timeout=BUSY_S, check_same_thread=False)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con


def _news_con():
    from .. import availability
    try:
        return availability._news_con()
    except Exception:                                   # noqa: BLE001 - an unreadable archive = unknown
        return None


def _game_line(hcon, game_id, home, at):
    """The stored game line of the upcoming game, only when it was observed at or before the forecast time.
    -> (line | None, observed_at | None, flag | None)."""
    r = hcon.execute("SELECT spread_home, total_line, odds_source, observed_at FROM games WHERE league = 'nfl' AND "
                     "game_id = ?", (game_id,)).fetchone()
    if r is None or r[0] is None or r[1] is None:
        return None, None, None
    if not r[3] or _dt(r[3]) is None or _dt(r[3]) > _dt(at):
        return None, None, "line_observed_after_forecast"
    ts_ = float(r[0]) if home else -float(r[0])
    return {"team_spread": ts_, "implied_total": float(r[1]) / 2 - ts_ / 2, "source": r[2]}, r[3], None


def _dec(po, pu):
    d = po + pu
    return float(po / d) if d > 0 else None


def _stable(x):
    if isinstance(x, dict):
        return {k: _stable(v) for k, v in x.items() if k != "report_read_at"}
    if isinstance(x, (list, tuple)):
        return [_stable(v) for v in x]
    return x


class Recorder:
    """One per NFL forecast_league call; market() after sm-1 wrote (and committed) rush_att."""

    def __init__(self, scon, hcon, forecast_at, path=None, art=None, log=None):
        self.scon, self.hcon, self.forecast_at, self.log = scon, hcon, forecast_at, log
        self.art = art if art is not None else (load() if enabled() else None)
        self.c = {"written": 0, "abstained": {}, "unchanged": 0, "not_pregame": 0, "future_input": 0, "errors": 0,
                  "sealed_batches": 0, "cap_skipped": 0}
        self.error, self.seconds, self.steps, self.con = None, 0.0, {}, None
        if self.art:
            t0 = time.time()
            try:
                self.con = db(path)
            except Exception as e:                       # noqa: BLE001 - a locked / unreadable file: counted, no rows
                self.c["errors"] += 1
                self.error = f"{type(e).__name__}: {str(e)[:160]}"
            self.seconds += time.time() - t0

    def market(self, market, items, events):
        """items: [(offer record id, offer, {"game_id", "player_id", "team", "opp", "home", "start_utc"}, stored sm-1
        record id, the sm-1 Forecast built this run)]. Never raises; never writes outside rvs1_* tables."""
        if self.art is None or self.con is None or market != MARKET or not items:
            return 0
        t0 = time.time()
        try:
            return self._market(items, events)
        except Exception as e:                           # noqa: BLE001 - shadow never breaks sm-1
            self.c["errors"] += 1
            self.error = f"{type(e).__name__}: {str(e)[:160]}"
            try:
                self.con.rollback()
            except Exception:                            # noqa: BLE001
                pass
            return 0
        finally:
            self.seconds += time.time() - t0

    def _market(self, items, events):
        from .. import store
        params, at = self.art["params"], self.forecast_at
        t = time.time()
        since = _iso(_dt(at) - timedelta(days=VOL_DAYS + 30))
        bx = Boxes(self.hcon, since)
        self.steps["boxes_s"] = round(time.time() - t, 3)
        ncon = _news_con()
        t = time.time()
        cache, pending = {}, []
        try:
            read_at = report_read_at(ncon, at) if ncon is not None else None      # once per run, not per player
            for rid, o, urow, sm1_rid, fcx in items[:MAX_ROWS_PER_RUN]:
                if o.platform not in TARGETS:
                    continue
                ev = events.get(o.event_id)
                start = ev.start_utc if ev else None
                if not start or _dt(start) is None or _dt(at) >= _dt(start):
                    self.c["not_pregame"] += 1
                    continue
                gk = (urow["game_id"], urow["player_id"])
                if gk not in cache:
                    line, line_at, lflag = _game_line(self.hcon, urow["game_id"], urow["home"], at)
                    try:
                        res = forecast(bx, params, dict(urow, start_utc=start), at, line,
                                       lambda ids, e=o.event_id, s=start: read_availability(ncon, at, e, s, ids, read_at))
                    except Exception as e:               # noqa: BLE001 - one player never stops the rest
                        self.c["errors"] += 1
                        res = {"ok": False, "reason": f"error:{type(e).__name__}", "components": {}, "flags": []}
                    if lflag:
                        res["flags"].append(lflag)
                    res["line_at"] = line_at if res.get("ok") else None
                    cache[gk] = res
                res = cache[gk]
                base = store.get(self.scon, sm1_rid) if sm1_rid else None
                base = base if base is not None else fcx
                meta = store.row_meta(self.scon, rid) or {}
                pending.append((rid, o, urow, start, res, base, meta))
        finally:
            if ncon is not None:
                ncon.close()
        self.steps["forecast_s"] = round(time.time() - t, 3)
        t = time.time()
        n = self._write(pending)
        self.steps["write_s"] = round(time.time() - t, 3)
        return n

    def _row(self, rid, o, urow, start, res, base, meta, issued):
        lo, ks = dists.grid(MARKET)
        known = [meta.get("observed_at"), res.get("box_known_at"), res.get("availability_observed_at"),
                 res.get("line_at")]
        known = max([x for x in known if x], key=lambda s: _dt(s), default=None)
        row = {"sport": SPORT, "event": o.event_id, "player": o.player_id, "stat": MARKET, "period": PERIOD,
               "platform": o.platform, "offer": str(o.offer_id), "revision": str(meta.get("revision")),
               "line": float(o.line), "issued": issued, "start": start, "known": known,
               "forecast_at": self.forecast_at, "baseline": float(base.projection_mean),
               "baseline_at": base.forecast_at, "baseline_forecast_id": base.forecast_id,
               "version": str(base.artifact_version), "candidate_version": f"{VERSION}:{self.art['sha']}",
               "protocol": PROTOCOL, "registration": REGISTRATION,
               "raw_baseline_over": _dec(base.p_over, base.p_under), "raw_baseline_push": float(base.p_push),
               "display_at": None, "display_receipt": None, "actual_start": None, "timing_unresolved": True,
               "flags": sorted(set(res.get("flags") or []))}
        detail = {"components": res.get("components"), "ds1": [urow["game_id"], urow["player_id"]],
                  "offer_record_id": rid}
        if res.get("ok"):
            po, pu, pp = dists.line_probs(res["pmf"], res["lo"], o.line)
            row.update(candidate=float(res["mean"]), raw_candidate_over=_dec(po, pu), raw_candidate_push=float(pp))
            detail.update(pmf_lo=res["lo"], pmf=[round(float(x), 12) for x in res["pmf"]], p_over=po, p_under=pu,
                          p_push=pp, model_mean=res["model_mean"])
        else:
            row.update(candidate=None, missing=str(res.get("reason") or "unknown"))
        row["components_sha"] = _sha(detail)[:16]
        return row, detail

    def _write(self, pending):
        if not pending:
            return 0
        issued = _now()                                   # both frozen predictions are ready now: never backdated
        rows = []
        for rid, o, urow, start, res, base, meta in pending:
            if _dt(issued) >= _dt(start):
                self.c["not_pregame"] += 1
                continue
            row, detail = self._row(rid, o, urow, start, res, base, meta, issued)
            if (not row["known"] or _dt(row["known"]) > _dt(issued) or _dt(row["baseline_at"]) is None
                    or _dt(row["baseline_at"]) > _dt(issued) or not row["revision"] or row["revision"] == "None"):
                self.c["future_input"] += 1
                continue
            # unchanged = the same offer revision, sm-1 revision, candidate and components; the times of this run and
            # of the newest unchanged report read are not content (else every run would store every row again)
            content = _sha([{k: v for k, v in row.items() if k not in ("issued", "known", "forecast_at",
                                                                       "components_sha")}, _stable(detail)])[:32]
            last = self.con.execute("SELECT content_sha FROM rvs1_last WHERE offer_record_id = ?", (rid,)).fetchone()
            if last is not None and last[0] == content:
                self.c["unchanged"] += 1
                continue
            rows.append((rid, row, detail, content))
        if not rows:
            return 0
        if (self.con.execute("SELECT COUNT(*) FROM rvs1_last").fetchone()[0] and
                self.con.execute("SELECT MAX(rowid) FROM rvs1_rows").fetchone()[0] + len(rows) > max_rows()):
            self.c["cap_skipped"] += len(rows)
            return 0
        sealed = _now()
        keep = [r for r in rows if _dt(sealed) < _dt(r[1]["start"])]
        self.c["not_pregame"] += len(rows) - len(keep)
        if not keep:
            return 0
        batch = _sha([VERSION, self.art["sha"], self.forecast_at, sealed, len(keep), keep[0][0]])[:20]
        body = {"registered": REGISTRATION, "sealed": sealed, "forecasts": [r[1] for r in keep]}
        dg = digest(body)
        for seq, (rid, row, detail, content) in enumerate(keep):
            row_id = _sha([batch, seq, rid])[:24]
            self.con.execute(
                "INSERT INTO rvs1_rows VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (row_id, batch, seq, rid, row["sport"], row["event"], row["player"], row["stat"], row["period"],
                 row["platform"], row["line"], row["offer"], row["revision"], row["issued"], row["start"], row["known"],
                 row["baseline"], row["baseline_at"], row["baseline_forecast_id"], row["version"],
                 row["candidate_version"], row["candidate"], row.get("missing"),
                 json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False),
                 json.dumps(detail, sort_keys=True, separators=(",", ":"), default=float), content))
            self.con.execute("INSERT OR REPLACE INTO rvs1_last VALUES (?,?,?)", (rid, content, row_id))
            if row["candidate"] is None:
                self.c["abstained"][row["missing"]] = self.c["abstained"].get(row["missing"], 0) + 1
            else:
                self.c["written"] += 1
        self.con.execute("INSERT INTO rvs1_seals VALUES (?,?,?,?,?,?,?,?,?)",
                         (batch, PROTOCOL, REGISTRATION, sealed, dg, len(keep), self.forecast_at,
                          keep[0][1]["version"], keep[0][1]["candidate_version"]))
        self.con.commit()
        self.c["sealed_batches"] += 1
        if self.log is not None:
            try:                                          # one line, no player names or ids: checkable independently
                self.log({"rvs1_seal": batch, "digest": dg, "rows": len(keep), "sealed": sealed})
            except Exception:                             # noqa: BLE001
                pass
        return len(keep)

    def close(self):
        if self.con is not None:
            self.con.close()
        out = {"model_version": VERSION, "artifact": (self.art or {}).get("sha"), "enabled": enabled(), **self.c,
               "seconds": round(self.seconds, 3), "steps_s": self.steps}
        if self.error:
            out["error"] = self.error
        return out


# ------------------------------------------------------------------------------------------------------------- CLI
def _path(path=None):
    return Path(path) if path else config.DATA_DIR / "model" / "shadow.db"


def _ro(path=None):
    import sqlite3
    p = _path(path)
    if not p.exists():
        return None
    return sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)


def export(since, path=None):
    """Sealed batches with sealed >= since, each with its rows in sealed order and its digest (read-only). A reader
    recomputes digest({"registered", "sealed", "forecasts"}) and compares. Every stored row was written pregame."""
    con = _ro(path)
    out = {"protocol_id": PROTOCOL_ID, "protocol": PROTOCOL, "registration": REGISTRATION, "since": since, "batches": []}
    if con is None:
        return out
    try:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'rvs1_seals'").fetchone():
            return out
        for b, reg, sealed, dg, n in con.execute("SELECT batch_id, registered, sealed, digest, n FROM rvs1_seals WHERE "
                                                 "sealed >= ? ORDER BY sealed, batch_id", (since,)).fetchall():
            rows = [json.loads(r[0]) for r in con.execute("SELECT row_json FROM rvs1_rows WHERE batch_id = ? ORDER BY seq",
                                                          (b,))]
            out["batches"].append({"batch": b, "registered": reg, "sealed": sealed, "digest": dg, "count": n,
                                   "forecasts": rows})
    finally:
        con.close()
    return out


def status(path=None):
    a = load()
    out = {"model_version": VERSION, "enabled": enabled(), "artifact": (a or {}).get("sha"), "loaded": a is not None,
           "display": "never (shadow only)", "serving_switch": "not built", "protocol_id": PROTOCOL_ID, "rows": 0}
    con = _ro(path)
    if con is None:
        return out
    try:
        if con.execute("SELECT 1 FROM sqlite_master WHERE name = 'rvs1_rows'").fetchone():
            r = con.execute("SELECT COUNT(*), SUM(candidate IS NULL), COUNT(DISTINCT event), MIN(issued), MAX(issued) "
                            "FROM rvs1_rows").fetchone()
            out.update(rows=r[0], abstained=r[1] or 0, events=r[2], first_issued=r[3], last_issued=r[4],
                       batches=con.execute("SELECT COUNT(*) FROM rvs1_seals").fetchone()[0],
                       missing=dict(con.execute("SELECT missing, COUNT(*) FROM rvs1_rows WHERE candidate IS NULL "
                                                "GROUP BY 1").fetchall()))
    finally:
        con.close()
    return out


def compare(path=None, limit=200):
    """Newest row per offer revision: line, sm-1 mean, rvs-1 mean and its components (admin, read-only, no outcomes)."""
    con = _ro(path)
    if con is None:
        return {"rows": []}
    try:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'rvs1_rows'").fetchone():
            return {"rows": []}
        rows = []
        for rj, dj in con.execute("SELECT r.row_json, r.detail_json FROM rvs1_rows r JOIN rvs1_last l ON l.row_id = "
                                  "r.row_id ORDER BY r.issued DESC LIMIT ?", (limit,)):
            r, d = json.loads(rj), json.loads(dj)
            c = d.get("components") or {}
            rows.append({"event": r["event"], "player": r["player"], "platform": r["platform"], "line": r["line"],
                         "issued": r["issued"], "start": r["start"], "sm1": r["baseline"], "rvs1": r["candidate"],
                         "missing": r.get("missing"), "flags": r.get("flags"),
                         "team_volume": (c.get("team_volume") or {}).get("value"),
                         "share_before": (c.get("share") or {}).get("before"),
                         "share_after": (c.get("share") or {}).get("after"),
                         "teammates_out": [(x.get("name"), x.get("observed_at"))
                                           for x in (c.get("share") or {}).get("teammates_out") or []]})
        both = [x for x in rows if x["rvs1"] is not None]
        return {"rows": rows, "n": len(rows), "with_candidate": len(both),
                "mean_rvs1_minus_sm1": float(np.mean([x["rvs1"] - x["sm1"] for x in both])) if both else None}
    finally:
        con.close()


def main(argv=None):
    import argparse
    import sqlite3
    ap = argparse.ArgumentParser(prog="python -m sports.model.rvs1")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("compare")
    e = sub.add_parser("export")
    e.add_argument("--since", required=True)
    f = sub.add_parser("fit")
    f.add_argument("history")
    f.add_argument("--out")
    a = ap.parse_args(argv)
    if a.cmd == "status":
        print(json.dumps(status(), indent=1, default=str))
    elif a.cmd == "compare":
        print(json.dumps(compare(), indent=1, default=str))
    elif a.cmd == "export":
        print(json.dumps(export(a.since), sort_keys=True, allow_nan=False))
    else:
        hcon = sqlite3.connect(Path(Path(a.history).as_posix()).resolve().as_uri() + "?mode=ro", uri=True)
        art = fit(hcon, out_path=a.out)
        print(json.dumps({k: art[k] for k in ("sha", "cutoff", "params", "diagnostics")}, indent=1))


if __name__ == "__main__":
    main()
