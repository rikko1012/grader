"""nop-1: NFL opportunity forecasts for the markets sm-1 does NOT publish, recorded as a RESEARCH CONTROL only
(protocol series nfl-opportunity-nop1-1214-v1, sports/model/nop1_protocol.json; doc sports/model/NOP_1214.md).

The forward worker uses SPORTS_SHADOW_NOP1 (on in production only, explicitly reversible with 0). No member display, grade, units, promotion or payment path reads a nop-1 row.

Every market is built on the frozen rvs-2 outputs (rvs2.forecast, imported, not refitted): its team volume, its
shares, its redistribution when a rotation receiver is ruled Out, its availability rule and its starter rule.
    targets        rvs-2 expected targets (team targets x target share after redistribution) x level
    pass_att       rvs-2 team pass attempts of the confirmed starting quarterback x level
    pass_cmp       that attempt mean x completion rate (own, shrunk to the league by pseudo-attempts) x level
    pass_td        that attempt mean split into expected red-zone targets (the team's stored red-zone targets per pass
                   attempt, shrunk to the league) and the other attempts, each x a frozen touchdown rate
    pass_int       that attempt mean x interception rate (own, shrunk to the league) x level
    rush_rec_yds   rvs-2 receiving-yards mean + nry-1 rushing-yards point (rush_efficiency.with_yards)
    pass_rush_yds  rvs-2 passing-yards mean + nry-1 quarterback rushing-yards point
Counts are negative binomial. The two combos are normal with sd = sd0 + sd1 x mean FITTED ON THE RESIDUAL OF THE SUM, so
the covariance of the two parts is inside the fitted sd and is never assumed to be zero (nry-1 has no distribution of
its own; the carries distribution is never reused as a yardage distribution).
Not built: rushing / receiving / anytime touchdowns (no stored offer or settlement part: not in sports/markets.py).

Research control. sm-1 publishes no forecast for any nop-1 market, so a row has NO baseline: no baseline value, time,
id or version, no as-shown chance, no display receipt (the keys are absent, not null). Rows carry kind =
"research_control", live in their own tables (nop1_* of shadow.db, append-only) and are never queued in fwd_pending /
fwd_results, never exported by the review contract, never a member result. The comparison is candidate versus the
offered line only. A market that gains a published sm-1 forecast is refused (baseline_published).

Inputs: ds-1 box scores and stored play-by-play red-zone counts known at the forecast time, the schedule, pgn-1
availability rows with observed_at <= the forecast time, the stored GAME line when observed_at <= the forecast time (as
rvs-2). The prop line, every price and every book quote are never an input: forecast() and Recorder._candidate never
receive the offer. Unknown or stale availability is rvs-2's unknown path (flag availability_unknown, no redistribution),
never "healthy". A missing input is an abstention row with its reason.

Protocol: PROTOCOL is the sha256 of the canonical JSON of nop1_protocol.json (sort_keys, separators (',', ':')) and
REGISTRATION its registered time. Both are stamped on every row; a row issued before the registration is refused; if the
file no longer matches the constant nothing is recorded. issued = wall clock at write (never backdated).

    python -m sports.model.nop1 fit <history.db> [--out file]
    python -m sports.model.nop1 status | export --since ISO | results --since ISO [--include-unresolved]
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import time
from datetime import timedelta
from pathlib import Path

import numpy as np

from .. import research_recorders
from . import dists, fwdrec, rush_efficiency, rvs2, trial_queue
from .fwdrec import _dt, _iso, _ts

VERSION = "nop-1"
SPORT = "nfl"
KIND = "research_control"
QB_MARKETS = ("pass_att", "pass_cmp", "pass_td", "pass_int")
COMBOS = {"rush_rec_yds": "rec_yds", "pass_rush_yds": "pass_yds"}      # combo -> its rvs-2 yards part
MARKETS = ("targets",) + QB_MARKETS + tuple(COMBOS)
NOT_VIABLE = {"rush_td": "market not ingested (no stored offer, no settlement part)",
              "rec_td": "market not ingested (no stored offer, no settlement part)",
              "anytime_td": "market not ingested (no stored offer, no settlement part)"}
PROTOCOL_ID = "nfl-opportunity-nop1-1214-v1"
PROTOCOL = "b4a7023ce7e4a25bcd931f022b255f5835e47410fd793f4ac932495d05c664e7"
REGISTRATION = "2026-12-14T16:39:49Z"
PROTOCOL_FILE = Path(__file__).resolve().parent / "nop1_protocol.json"
ART_DIR = Path(__file__).resolve().parent / "artifacts"
ARTIFACT = ART_DIR / "nop1_nfl.json"
SM1_ARTIFACT = ART_DIR / "sm1_nfl.json"
FIT_CUTOFF = "2026-10-23T00:00:00Z"
ENV = "SPORTS_SHADOW_NOP1"
SUPPORT = {"targets": (0, 30), "pass_att": (0, 85), "pass_cmp": (0, 65), "pass_td": (0, 10), "pass_int": (0, 8),
           "rush_rec_yds": (-30, 420), "pass_rush_yds": (-30, 760)}
FAMILY = {m: ("normal" if m in COMBOS else "negbin") for m in MARKETS}
K_CMP, K_INT, K_RZ, K_CHANGE = 150.0, 400.0, 150.0, 3.0
MAX_ROWS, MAX_MB = 200000, 200
_ON = {"1", "true", "yes", "on"}
NO_BASELINE_KEYS = ("baseline", "baseline_at", "baseline_forecast_id", "version", "raw_baseline_over",
                    "raw_baseline_push", "raw_pc1_over", "pc1_version", "cal_mi_on", "display_at", "display_receipt",
                    "baseline_over", "candidate_over", "as_shown")

EXTRA_SCHEMA = """
CREATE TABLE IF NOT EXISTS nop1_pending (row_id TEXT PRIMARY KEY, event TEXT NOT NULL, start TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS nop1_pending_start ON nop1_pending (start, event);
CREATE TABLE IF NOT EXISTS nop1_results (row_id TEXT PRIMARY KEY, event TEXT, stat TEXT, settled_at TEXT NOT NULL,
  status TEXT NOT NULL, timing_unresolved INTEGER NOT NULL, result_json TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS nop1_results_settled ON nop1_results (settled_at);
CREATE TRIGGER IF NOT EXISTS nop1_results_no_update BEFORE UPDATE ON nop1_results
  BEGIN SELECT RAISE(ABORT, 'nop1 results are append-only'); END;
CREATE TRIGGER IF NOT EXISTS nop1_results_no_delete BEFORE DELETE ON nop1_results
  BEGIN SELECT RAISE(ABORT, 'nop1 results are append-only'); END;
"""


def _sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=float).encode("utf-8")).hexdigest()


def enabled():
    """Private forward capture on Render only. Local tests or replays must opt in."""
    default = research_recorders.default() if fwdrec.environment() == "production" else "0"
    return os.environ.get(ENV, default).strip().lower() in _ON


def settle_on():
    """Results of rows already sealed: still filled in while the recorder is off by default (storage-diet-1221, as fwdrec does
    for its cohorts). An explicit SPORTS_SHADOW_NOP1=0 stops both, as before."""
    return os.environ.get(ENV, "1" if fwdrec.environment() == "production" else "0").strip().lower() in _ON


def protocol_hash(path=None):
    """sha256 of the canonical JSON of the protocol file (parsed first, so line endings cannot change it)."""
    return fwdrec.digest(json.loads(Path(path or PROTOCOL_FILE).read_text(encoding="utf-8")))


def protocol_ok(path=None):
    try:
        p = json.loads(Path(path or PROTOCOL_FILE).read_text(encoding="utf-8"))
        return (fwdrec.digest(p) == PROTOCOL and p.get("registered") == REGISTRATION and p.get("series") == PROTOCOL_ID
                and p.get("release") is False and sorted(p.get("markets") or ()) == sorted(MARKETS))
    except (OSError, ValueError, TypeError):
        return False


def sm1_markets(path=None):
    """The stats sm-1 publishes for NFL (its frozen artifact). None when it cannot be read: then nothing is recorded."""
    try:
        m = json.loads(Path(path or SM1_ARTIFACT).read_text(encoding="utf-8"))["markets"]
        return frozenset(m) if isinstance(m, dict) and m else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


# ----------------------------------------------------------------------------------------------------------- inputs
class Inputs:
    """rvs-2's Boxes (its own instance: nry-1's attach adds a field to the player rows) + the box columns rvs-2 does
    not load: completions, passing touchdowns, interceptions, and the team's red-zone targets per game."""

    def __init__(self, hcon, since=None):
        self.bx = rvs2.Boxes(hcon, since)
        rush_efficiency.attach(self.bx, hcon, since or "1900-01-01T00:00:00Z")
        w = " AND g.start_utc >= ?" if since else ""
        self.qb, self.rz, self.memo = {}, {}, {}
        for gid, team, pid, cmp_, td, it, rz in hcon.execute(
                "SELECT p.game_id, p.team, p.player_id, p.pass_cmp, p.pass_td, p.pass_int, p.rz_targets FROM games g "
                "JOIN nfl_pg p ON p.game_id = g.game_id WHERE g.league = 'nfl' AND g.status = 'final'" + w,
                (since,) if since else ()):
            self.qb[(gid, pid)] = (cmp_, td, it)
            k = (gid, team)
            if rz is None:
                self.rz[k] = None                       # red-zone counts not loaded for this game: unknown, not 0
            elif self.rz.get(k, 0.0) is not None:
                self.rz[k] = self.rz.get(k, 0.0) + float(rz)

    def rvs2(self, rp, row, at, market, line, avail_fn):
        """One rvs-2 forecast per (player, start, market) of a run (the parts of several nop-1 markets)."""
        key = (row["player_id"], row["start_utc"], row["team"], at, market,
               None if line is None else (line["team_spread"], line["implied_total"]))
        if key not in self.memo:
            self.memo[key] = rvs2.forecast(self.bx, rp, row, at, market, line, avail_fn)
        return self.memo[key]


def _later(*xs):
    xs = [x for x in xs if x]
    return max(xs, key=_ts) if xs else None


def _no(reason, parts=(), flags=()):
    comp = {}
    for name, r in parts:
        comp[name] = r.get("components")
    return {"ok": False, "reason": str(reason), "components": comp, "flags": sorted(set(flags))}


def pmf_of(market, mean, params):
    lo, hi = SUPPORT[market]
    ks = np.arange(lo, hi + 1, dtype=float)
    d = params["dispersion"][market]
    if d["family"] == "negbin":
        p = dists.negbin(np.array([max(float(mean), 1e-6)]), float(d["alpha"]), lo, ks)[0]
    else:
        sd = float(d["sd0"]) + float(d["sd1"]) * max(float(mean), 0.0)
        p = dists.normal(np.array([float(mean)]), np.array([sd * sd]), lo, ks)[0]
    return np.asarray(p, float), lo, ks


def _done(market, raw, before, params, comp, flags, known, avail, parts=None):
    if not (math.isfinite(raw) and raw >= 0 or market in COMBOS and math.isfinite(raw)):
        return {"ok": False, "reason": "candidate_not_finite", "components": comp, "flags": sorted(set(flags))}
    lv = float(params["level"][market])
    mean = raw * lv
    pmf, lo, ks = pmf_of(market, mean, params)
    comp["mean"] = {"value": mean, "raw": raw, "before_teammates": before * lv,
                    "teammate_component": (raw - before) * lv, "level": lv}
    comp["dispersion"] = params["dispersion"][market]
    return {"ok": True, "mean": float(pmf @ ks), "model_mean": mean, "raw": raw, "pmf": pmf, "lo": int(lo),
            "components": comp, "flags": sorted(set(flags)), "box_known_at": known,
            "availability_observed_at": avail, "parts": parts}


def _targets(inp, rp, params, row, at, line, avail_fn):
    r = inp.rvs2(rp, row, at, "rec", line, avail_fn)
    if not r["ok"]:
        return _no(r["reason"], [("rvs2_rec", r)], r.get("flags") or ())
    c = r["components"]
    exp_t = float(c["efficiency"]["expected_targets"])
    before = float(c["team_volume"]["targets"]) * float(c["share"]["before"])
    comp = {"team_volume": c["team_volume"], "share": c["share"], "expected_targets": exp_t,
            "source": "rvs-2 rec forecast: team targets x target share after redistribution"}
    return _done("targets", exp_t, before, params, comp, r["flags"], r["box_known_at"],
                 r.get("availability_observed_at"))


def _qb(inp, rp, params, row, at, market, line, avail_fn):
    r = inp.rvs2(rp, row, at, "pass_yds", line, avail_fn)
    if not r["ok"]:
        return _no(r["reason"], [("rvs2_pass_yds", r)], r.get("flags") or ())
    c, bx = r["components"], inp.bx
    a = float(c["efficiency"]["team_pass_att"])
    a0 = float(c["team_volume"]["pass_att"])
    change = c["qb_role"]["basis"] == "qb_change"
    comp = {"team_volume": c["team_volume"], "qb_role": c["qb_role"], "team_pass_att": a,
            "source": "rvs-2 pass_yds forecast: team pass attempts of the confirmed starter"}
    start_ts, cut_ts = _ts(row["start_utc"]), _ts(at)
    own = bx.own(row["player_id"], start_ts, cut_ts)
    att = sum(g["pass_att"] for g in own)
    parts = None
    if market == "pass_att":
        raw = before = a
        before = a0
    elif market in ("pass_cmp", "pass_int"):
        i, key, k = (0, "cmp", K_CMP) if market == "pass_cmp" else (2, "int", K_INT)
        vals = [inp.qb.get((g["game_id"], row["player_id"]), (None,) * 3)[i] for g in own if g["pass_att"] > 0]
        if any(v is None for v in vals):
            return _no("passing_history_missing", flags=r["flags"])
        k = k * (K_CHANGE if change else 1.0)
        rate = (sum(vals) + k * params["priors"][key]) / (att + k)
        comp["efficiency"] = {"per_attempt": rate, "own_attempts": att, "own_total": sum(vals),
                              "prior": params["priors"][key], "pseudo_attempts": k}
        raw, before = a * rate, a0 * rate
    else:                                                 # pass_td: red-zone opportunity
        tg = bx.prior(row["team"], start_ts, cut_ts, rvs2.VOL_GAMES, rvs2.VOL_DAYS)
        rz = [inp.rz.get((g["game_id"], row["team"])) for g in tg]
        if not tg or any(v is None for v in rz):
            return _no("red_zone_history_missing", flags=r["flags"])
        t_att = sum(g["pass_att"] for g in tg)
        rate = min((sum(rz) + K_RZ * params["priors"]["rz"]) / (t_att + K_RZ), 1.0)
        e_rz, e_other = a * rate, a * (1.0 - rate)
        td = params["td"]
        raw = td["rz"] * e_rz + td["other"] * e_other
        before = (td["rz"] * rate + td["other"] * (1.0 - rate)) * a0
        parts = (e_rz, e_other)
        comp["red_zone"] = {"team_rz_targets": sum(rz), "team_pass_att": t_att, "team_games": len(tg),
                            "rz_targets_per_att": rate, "prior": params["priors"]["rz"], "pseudo_attempts": K_RZ,
                            "expected_rz_targets": e_rz, "expected_other_attempts": e_other,
                            "td_per_rz_target": td["rz"], "td_per_other_attempt": td["other"]}
    return _done(market, raw, before, params, comp, r["flags"], r["box_known_at"],
                 r.get("availability_observed_at"), parts)


def _combo(inp, rp, params, row, at, market, line, avail_fn):
    part = COMBOS[market]
    y = inp.rvs2(rp, row, at, part, line, avail_fn)
    if not y["ok"]:
        return _no(f"{part}_component:{y['reason']}", [(f"rvs2_{part}", y)], y.get("flags") or ())
    carry = inp.rvs2(rp, row, at, "rush_att", line, avail_fn)
    if not carry["ok"]:
        return _no(f"rush_component:{carry['reason']}", [(f"rvs2_{part}", y), ("rvs2_rush_att", carry)],
                   list(y["flags"]) + list(carry.get("flags") or ()))
    rush = rush_efficiency.with_yards(inp.bx, row, at, dict(carry, flags=list(carry["flags"])))
    if not rush.get("ok"):
        return _no(f"rush_component:{rush.get('reason')}", [(f"rvs2_{part}", y)], list(y["flags"]) + list(carry["flags"]))
    a, b = float(y["model_mean"]), float(rush["mean"])
    ym = y["components"]["mean"]
    comp = {part: {"mean": a, "components": y["components"]},
            "rush_yds": {"mean": b, "components": rush["components"], "version": rush_efficiency.VERSION},
            "sum": {"parts": [a, b], "covariance": "inside the fitted sd of the sum (never assumed zero)"}}
    avail = _later(y.get("availability_observed_at"), rush.get("availability_observed_at"))
    return _done(market, a + b, float(ym["before_teammates"]) + b, params, comp,
                 list(y["flags"]) + list(rush["flags"]), _later(y["box_known_at"], rush["box_known_at"]), avail, (a, b))


def forecast(inp, rp, params, row, at, market, line=None, avail_fn=None):
    """One player-game-market. inp = Inputs; rp = the frozen rvs-2 params; params = the frozen nop-1 params;
    row = {"team", "opp", "home", "player_id", "start_utc"}; line = the GAME line or None (never the prop line);
    avail_fn(espn ids) -> fwdrec.read_availability result. -> the recorder's forecast dict."""
    if market == "targets":
        return _targets(inp, rp, params, row, at, line, avail_fn)
    if market in QB_MARKETS:
        return _qb(inp, rp, params, row, at, market, line, avail_fn)
    if market in COMBOS:
        return _combo(inp, rp, params, row, at, market, line, avail_fn)
    return _no("market_not_covered")


# -------------------------------------------------------------------------------------------------------------- fit
def fit(hcon, cutoff=FIT_CUTOFF, out_path=None):
    """Fit nop-1's own levels, dispersions, league rates and the two touchdown rates on final games started before
    `cutoff` (box scores + stored play-by-play counts only; walk-forward features; availability unknown path, as the
    rvs-2 fit). rvs-2's parameters are read frozen and never changed. Refuses to run without a verified protocol."""
    if not protocol_ok():
        raise RuntimeError("nop-1 protocol file does not match the registered constant: no fit")
    rart = rvs2.load()
    if rart is None:
        raise RuntimeError("rvs-2 artifact does not verify")
    rp, inp, cut = rart["params"], Inputs(hcon), _ts(cutoff)
    bx = inp.bx
    lines = {r[0]: (r[1], r[2]) for r in hcon.execute("SELECT game_id, spread_home, total_line FROM games WHERE "
                                                      "league = 'nfl'")}
    acc = {"att": 0.0, "cmp": 0.0, "int": 0.0, "rz": 0.0, "t_att": 0.0}
    for (gid, team), rows in bx.players.items():
        g = bx.row[(gid, team)]
        if g["ts"] >= cut:
            continue
        for p in rows:
            q = inp.qb.get((gid, p["player_id"]))
            if p["pos"] == "QB" and p["pass_att"] > 0 and q and q[0] is not None and q[2] is not None:
                acc["att"] += p["pass_att"]
                acc["cmp"] += q[0]
                acc["int"] += q[2]
        if inp.rz.get((gid, team)) is not None and g["pass_att"] > 0:
            acc["rz"] += inp.rz[(gid, team)]
            acc["t_att"] += g["pass_att"]
    params = {"priors": {"cmp": acc["cmp"] / acc["att"], "int": acc["int"] / acc["att"], "rz": acc["rz"] / acc["t_att"]},
              "level": {m: 1.0 for m in MARKETS}, "td": {"rz": 1.0, "other": 1.0},
              "dispersion": {m: ({"family": "negbin", "alpha": 0.1} if FAMILY[m] == "negbin" else
                                 {"family": "normal", "sd0": 30.0, "sd1": 0.2}) for m in MARKETS}}
    obs = {m: [] for m in MARKETS}
    side = {m: [] for m in COMBOS}
    for team, gs in bx.team.items():
        for g in gs:
            sp, tot = lines.get(g["game_id"], (None, None))
            if g["ts"] >= cut or sp is None or tot is None:
                continue
            t_sp = sp if g["home"] else -sp
            line = {"team_spread": t_sp, "implied_total": tot / 2 - t_sp / 2}
            here = bx.players.get((g["game_id"], team), ())
            qn = [p for p in here if p["pass_att"] >= 1]
            prim = max(qn, key=lambda p: p["pass_att"])["player_id"] if qn else None
            inp.memo.clear()
            for p in here:
                if not p["appeared"]:
                    continue
                row = {"team": team, "opp": g["opp"], "home": g["home"], "player_id": p["player_id"],
                       "start_utc": g["start"]}
                ry = p.get("rush_yards_observed") if p["carries"] > 0 else 0.0
                q = inp.qb.get((g["game_id"], p["player_id"]), (None,) * 3)
                if p["pos"] == "QB":
                    if p["player_id"] != prim:
                        continue
                    todo = {"pass_att": p["pass_att"], "pass_cmp": q[0], "pass_td": q[1], "pass_int": q[2],
                            "pass_rush_yds": None if ry is None else p["pass_yds"] + ry}
                elif p["pos"] in rvs2.RECEIVERS:
                    todo = {"targets": p["targets"], "rush_rec_yds": None if ry is None else p["rec_yds"] + ry}
                else:
                    continue
                for m, actual in todo.items():
                    if actual is None:
                        continue
                    r = forecast(inp, rp, params, row, g["start"], m, line, None)
                    if r["ok"]:
                        obs[m].append((r["raw"], float(actual), r.get("parts")))
                        if m in COMBOS:
                            first = p["pass_yds"] if m == "pass_rush_yds" else p["rec_yds"]
                            side[m].append((first - r["parts"][0], ry - r["parts"][1]))
    inp.memo.clear()
    X = np.array([o[2] for o in obs["pass_td"]], float)
    y = np.array([o[1] for o in obs["pass_td"]], float)
    b = np.linalg.lstsq(X, y, rcond=None)[0]
    if b.min() < 0:                                       # non-negative rates: refit the one that stays
        j = int(np.argmax(b))
        b = np.array([0.0, 0.0])
        b[j] = float(X[:, j] @ y / (X[:, j] @ X[:, j]))
    params["td"] = {"rz": float(b[0]), "other": float(b[1])}
    obs["pass_td"] = [(float(np.dot(p, b)), a, p) for _, a, p in obs["pass_td"]]
    diag = {}
    for m in MARKETS:
        mu = np.array([o[0] for o in obs[m]], float)
        y = np.array([o[1] for o in obs[m]], float)
        lv = float(y.sum() / max(mu.sum(), 1e-9))
        params["level"][m] = lv
        mu = mu * lv
        if FAMILY[m] == "negbin":
            mu = np.maximum(mu, 1e-6)
            grid = [round(0.005 * i, 3) for i in range(1, 301)]
            ll = [dists.nb_loglik(y, mu, a_) for a_ in grid]
            params["dispersion"][m] = {"family": "negbin", "alpha": float(grid[int(np.argmax(ll))])}
        else:
            A = np.column_stack([np.ones(len(mu)), np.maximum(mu, 0.0)])
            c = np.linalg.lstsq(A, np.abs(y - mu) * math.sqrt(math.pi / 2), rcond=None)[0]
            params["dispersion"][m] = {"family": "normal", "sd0": float(max(c[0], 1.0)), "sd1": float(max(c[1], 0.0))}
        diag[m] = {"player_games": int(len(y)), "mae_unknown_mode": float(np.abs(mu - y).mean()),
                   "bias_unknown_mode": float((mu - y).mean())}
        if m in COMBOS:
            s = np.array(side[m], float)
            diag[m].update(sd_first_part_residual=float(s[:, 0].std()), sd_rush_residual=float(s[:, 1].std()),
                           residual_correlation=float(np.corrcoef(s[:, 0], s[:, 1])[0, 1]),
                           sd_sum_residual=float((y - mu).std()),
                           sd_sum_if_independent=float(math.sqrt(s[:, 0].var() + s[:, 1].var())))
    art = {"model_version": VERSION, "sport": SPORT, "kind": KIND, "markets": list(MARKETS),
           "not_viable": NOT_VIABLE, "fitted_at": fwdrec._now(), "cutoff": cutoff,
           "source": "ds-1 box scores (nfl_tg / nfl_pg) and stored play-by-play red-zone counts, final games started "
                     "before the cutoff; game line = nflverse closing line (as rvs-2); the prop line and every market "
                     "chance are never an input",
           "protocol_id": PROTOCOL_ID, "protocol": PROTOCOL, "registration": REGISTRATION,
           "requires": {"rvs2": rart["sha"], "nry1": rush_efficiency.VERSION},
           "constants": {"k_cmp": K_CMP, "k_int": K_INT, "k_rz": K_RZ, "k_change": K_CHANGE,
                         "support": {m: list(SUPPORT[m]) for m in MARKETS}},
           "params": params,
           "diagnostics": {**diag, "note": "in-sample fit descriptions on the availability-unknown path, not a held-out "
                                           "score and not a comparison with any offered line"}}
    art["sha"] = _sha(art["params"])[:16]
    Path(out_path or ARTIFACT).write_text(json.dumps(art, indent=1, sort_keys=True) + "\n", encoding="utf-8",
                                          newline="\n")
    return art


def load(art_path=None, rvs2_path=None):
    """The frozen artifact when its content sha agrees, it was fitted after the registration under this protocol and
    the rvs-2 artifact it was fitted on is the verified one; else None (nop-1 then records nothing)."""
    p = Path(art_path or ARTIFACT)
    if not p.exists():
        return None
    try:
        a = json.loads(p.read_text(encoding="utf-8"))
        if a.get("model_version") != VERSION or a.get("sha") != _sha(a.get("params"))[:16]:
            return None
        if a.get("protocol") != PROTOCOL or a.get("registration") != REGISTRATION or a.get("cutoff") != FIT_CUTOFF:
            return None
        if _dt(a.get("fitted_at")) is None or _dt(a["fitted_at"]) < _dt(REGISTRATION):
            return None
        pr = a["params"]
        if any(sorted(pr[k]) != sorted(MARKETS) for k in ("level", "dispersion")):
            return None
        if sorted(pr["td"]) != ["other", "rz"] or sorted(pr["priors"]) != ["cmp", "int", "rz"]:
            return None
        r = rvs2.load(rvs2_path)
        if r is None or r["sha"] != a["requires"]["rvs2"]:
            return None
        a["_rvs2"] = r
    except (ValueError, KeyError, TypeError):
        return None
    return a


# --------------------------------------------------------------------------------------------------------- recorder
class Recorder(fwdrec.Recorder):
    """fwdrec.Recorder's storage, caps, sealing and counters with a research-control row: no baseline is read or
    written, and rows are queued in nop1_pending (never fwd_pending)."""

    PREFIX, VERSION, SPORT, ENV = "nop1", VERSION, SPORT, ENV
    MARKETS = MARKETS
    ROW_DEFAULT, MB_DEFAULT = MAX_ROWS, MAX_MB
    PROTOCOLS = {"*": {"id": PROTOCOL_ID, "hash": PROTOCOL, "registration": REGISTRATION}}

    @classmethod
    def enabled(cls):
        return enabled()

    def __init__(self, scon, hcon, forecast_at, path=None, art=None, log=None):
        super().__init__(scon, hcon, forecast_at, path=path, art=art, log=log)
        self.c.update(baseline_published=0, unmapped_player=0, offer_not_open=0)
        if self.con is not None:
            try:
                self.con.executescript(EXTRA_SCHEMA)
            except Exception as e:                       # noqa: BLE001 - counted, no rows
                self.c["errors"] += 1
                self.error = f"{type(e).__name__}: {str(e)[:160]}"
                self.con.close()
                self.con = None

    def _prepare(self):
        at = self.forecast_at
        self.rart = self.art.get("_rvs2") or rvs2.load()
        if self.rart is None or self.rart["sha"] != self.art["requires"]["rvs2"]:
            raise RuntimeError("rvs-2 artifact is not the one nop-1 was fitted on")
        self.inp = Inputs(self.hcon, _iso(_dt(at) - timedelta(days=rvs2.VOL_DAYS + 30)))
        self.ncon = fwdrec.news_con()
        self.read_at = fwdrec.report_read_at(self.ncon, SPORT, at) if self.ncon is not None else None
        self._lines = {}

    def _candidate(self, market, urow, start, event_id):
        at, ncon, read_at = self.forecast_at, self.ncon, self.read_at
        if market in COMBOS:
            if not rush_efficiency.enabled():
                return {"ok": False, "reason": "rush_efficiency_disabled", "components": {}, "flags": []}
            if rush_efficiency.VERSION != self.art["requires"]["nry1"]:
                return {"ok": False, "reason": "rush_efficiency_version_changed", "components": {}, "flags": []}
        lk = (urow["game_id"], urow["home"])
        if lk not in self._lines:
            self._lines[lk] = rvs2._game_line(self.hcon, urow["game_id"], urow["home"], at)
        line, line_at, lflag = self._lines[lk]
        res = forecast(self.inp, self.rart["params"], self.art["params"],
                       {"team": urow["team"], "opp": urow["opp"], "home": urow["home"],
                        "player_id": urow["player_id"], "start_utc": start}, at, market, line,
                       lambda ids: fwdrec.read_availability(ncon, SPORT, at, event_id, start, ids, read_at))
        if lflag:
            res["flags"] = sorted(set(res["flags"]) | {lflag})
        res["line_at"] = line_at if res.get("ok") else None
        return res

    def _row(self, market, rid, o, urow, start, res, base, meta, issued):
        known = [meta.get("observed_at"), res.get("box_known_at"), res.get("availability_observed_at"),
                 res.get("line_at")]
        known = max([x for x in known if x], key=lambda s: _dt(s), default=None)
        proto, reg = self.protocol(market)
        cv = f"{VERSION}:{self.art['sha']}+rvs-2:{self.art['requires']['rvs2']}"
        if market in COMBOS:
            cv += "+" + rush_efficiency.VERSION
        q = fwdrec._quote(o)
        row = {"kind": KIND, "sm1_forecast_published": False, "comparison": "candidate_vs_offered_line",
               "sport": SPORT, "event": o.event_id, "player": o.player_id, "stat": market, "period": fwdrec.PERIOD,
               "platform": o.platform, "offer": str(o.offer_id), "revision": str(meta.get("revision")),
               "line": float(o.line), "issued": issued, "start": start, "known": known,
               "forecast_at": self.forecast_at, "candidate_version": cv, "protocol": proto, "registration": reg,
               "protocol_id": self.protocol_id(market), "offer_record_id": rid, "input_cutoff": known, "lock": start,
               "timing_unresolved": True, **q}
        row["environment"] = fwdrec.environment()
        row["flags"] = sorted(set(res.get("flags") or []) | set(row.pop("_offer_flags"))
                              | ({"non_production"} if row["environment"] != "production" else set()))
        detail = {"components": res.get("components"), "ds1": [urow["game_id"], urow["player_id"]], "stat": market}
        if res.get("ok"):
            po, pu, pp = dists.line_probs(res["pmf"], res["lo"], o.line)
            row.update(candidate=float(res["mean"]), raw_candidate_over=float(po / (po + pu)) if po + pu > 0 else None,
                       raw_candidate_push=float(pp))
            detail.update(pmf_lo=res["lo"], pmf=[round(float(x), 10) for x in res["pmf"]],
                          model_mean=res["model_mean"])
        else:
            row.update(candidate=None, missing=str(res.get("reason") or "unknown"))
        row["components_sha"] = _sha(fwdrec._stable(detail))[:24]
        return row, detail

    def _over_cap(self, n_new, new_bytes):
        n = self.con.execute("SELECT MAX(rowid) FROM nop1_rows").fetchone()[0] or 0
        b = (self.con.execute("SELECT v FROM nop1_meta WHERE k = 'bytes'").fetchone() or (0,))[0]
        return (n + n_new > fwdrec._env_int("SPORTS_NOP1_MAX_ROWS", MAX_ROWS)
                or b + new_bytes > fwdrec._env_int("SPORTS_NOP1_MAX_MB", MAX_MB) * 1_000_000)

    def _write(self, market, pending):
        if not pending:
            return 0
        proto, reg = self.protocol(market)
        issued = fwdrec._now()                           # the frozen candidates are ready now: never backdated
        rows = []
        for rid, o, urow, start, res, base, meta in pending:
            if _dt(issued) >= _dt(start):
                self.c["not_pregame"] += 1
                continue
            if not reg or proto != PROTOCOL or _dt(issued) < _dt(reg):     # never unregistered, never before it
                self.c["pre_registration"] += 1
                continue
            row, detail = self._row(market, rid, o, urow, start, res, None, meta, issued)
            if (not row["known"] or _dt(row["known"]) > _dt(issued) or not row["revision"]
                    or row["revision"] == "None"):
                self.c["future_input"] += 1
                continue
            if any(k in row for k in NO_BASELINE_KEYS):
                raise ValueError("a research-control row may not carry a baseline or receipt field")
            content = _sha({k: v for k, v in row.items() if k not in ("issued", "known", "input_cutoff",
                                                                      "forecast_at")})[:32]
            last = self.con.execute("SELECT content_sha FROM nop1_last WHERE offer_record_id = ?", (rid,)).fetchone()
            if last is not None and last[0] == content:
                self.c["unchanged"] += 1
                continue
            row["first_observation"] = last is None
            if last is None and getattr(self, "rivals", None) is not None:
                self.rivals.attach(row, o, res.get("line_at"))
            rows.append((rid, row, detail, content))
        if not rows:
            return 0
        packed = [(rid, row, json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False),
                   json.dumps(detail, sort_keys=True, separators=(",", ":"), default=float), content)
                  for rid, row, detail, content in rows]
        have, shas = set(), sorted({r[1]["components_sha"] for r in packed})
        for k in range(0, len(shas), 400):
            part = shas[k:k + 400]
            have.update(x[0] for x in self.con.execute(
                f"SELECT detail_sha FROM nop1_detail WHERE detail_sha IN ({','.join('?' * len(part))})", part))
        new_detail = {r[1]["components_sha"]: r[3] for r in packed if r[1]["components_sha"] not in have}
        nbytes = sum(len(r[2]) for r in packed) + sum(len(v) for v in new_detail.values())
        if self._over_cap(len(packed), nbytes):
            self.c["cap_skipped"] += len(packed)
            return 0
        sealed = fwdrec._now()
        keep = [r for r in packed if _dt(sealed) < _dt(r[1]["start"])]
        self.c["not_pregame"] += len(packed) - len(keep)
        if not keep:
            return 0
        # The wall clock has second precision. A real late change or a
        # same-second A-B-A revision must never reuse a sealed row id.
        previous = self.con.execute("SELECT max(rowid) FROM nop1_rows").fetchone()[0] or 0
        batch = _sha([VERSION, self.art["sha"], market, self.forecast_at, sealed,
                      previous, [entry[4] for entry in keep]])[:20]
        dg = fwdrec.digest({"kind": KIND, "registered": reg, "sealed": sealed, "forecasts": [r[1] for r in keep]})
        for sha, dj in new_detail.items():
            self.con.execute("INSERT OR IGNORE INTO nop1_detail VALUES (?,?)", (sha, dj))
        for seq, (rid, row, rj, dj, content) in enumerate(keep):
            row_id = _sha([batch, seq, rid])[:24]
            self.con.execute("INSERT INTO nop1_rows VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                             (row_id, batch, seq, rid, row["event"], row["player"], row["stat"], row["platform"],
                              row["line"], row["issued"], row["start"], row["candidate"], row.get("missing"), rj,
                              row["components_sha"], content))
            self.con.execute("INSERT OR REPLACE INTO nop1_last VALUES (?,?,?)", (rid, content, row_id))
            self.con.execute("INSERT OR IGNORE INTO nop1_pending VALUES (?,?,?)", (row_id, row["event"], row["start"]))
            if row["candidate"] is None:
                self.c["abstained"][row["missing"]] = self.c["abstained"].get(row["missing"], 0) + 1
            else:
                self.c["written"] += 1
        self.con.execute("INSERT INTO nop1_seals VALUES (?,?,?,?,?,?,?,?,?,?)",
                         (batch, proto, reg, sealed, dg, len(keep), self.forecast_at, market, KIND,
                          keep[0][1]["candidate_version"]))
        self.con.execute("INSERT INTO nop1_meta VALUES ('bytes', ?) ON CONFLICT (k) DO UPDATE SET v = v + excluded.v",
                         (nbytes,))
        self.con.commit()
        self.c["sealed_batches"] += 1
        if self.log is not None:
            try:                                          # one line, no player names or ids
                self.log({"nop1_seal": batch, "digest": dg, "rows": len(keep), "sealed": sealed, "stat": market,
                          "protocol": proto, "kind": KIND})
            except Exception:                             # noqa: BLE001
                pass
        return len(keep)

    def _finish(self):
        if getattr(self, "ncon", None) is not None:
            self.ncon.close()

    def close(self):
        out = super().close()
        out["kind"] = KIND
        return out


def record(scon, hcon, forecast_at, offers, up, idmap, events, log=None, path=None):
    """THE HOOK ENTRY POINT (NOP_1214.md). offers = [(offer record id, offer)] of the NFL target slate; up / idmap /
    events = forecast_league's own upcoming rows, (event, player) -> ds-1 id map and events. -> the recorder summary,
    or None when the switch is off. Never raises; writes only nop1_* tables of shadow.db."""
    if not enabled():
        return None
    t0, rec = time.time(), None
    try:
        if not protocol_ok():
            return {"model_version": VERSION, "kind": KIND, "error": "protocol_file_mismatch", "written": 0}
        art = load()
        if art is None:
            return {"model_version": VERSION, "kind": KIND, "error": "artifact_unverified", "written": 0}
        published = sm1_markets()
        if published is None:
            return {"model_version": VERSION, "kind": KIND, "error": "baseline_check_unavailable", "written": 0}
        rec = Recorder(scon, hcon, forecast_at, path=path, art=art, log=log)
        urows = {(r["player_id"], r["start_utc"]): r for r in up}
        by = {}
        for rid, o in offers:
            if o.stat not in MARKETS or o.platform not in fwdrec.TARGETS or getattr(o, "scope", fwdrec.PERIOD) != fwdrec.PERIOD:
                continue
            if getattr(o, "availability", "open") != "open":      # a suspended / closed offer is not a comparison
                rec.c["offer_not_open"] += 1
                continue
            if o.stat in published:                      # a published sm-1 forecast exists: not a research control
                rec.c["baseline_published"] += 1
                continue
            ev, pid = events.get(o.event_id), idmap.get((o.event_id, o.player_id))
            urow = urows.get((pid, ev.start_utc)) if ev is not None and pid else None
            if urow is None:
                rec.c["unmapped_player"] += 1
                continue
            by.setdefault(o.stat, []).append((rid, o, urow, None, None))
        for mk in MARKETS:
            if by.get(mk):
                rec.market(mk, by[mk], events)
        out = rec.close()
        out["seconds"] = round(time.time() - t0, 3)
        return out
    except Exception as e:                               # noqa: BLE001 - research never breaks the forward job
        if rec is not None:
            try:
                rec.close()
            except Exception:
                pass
        return {"model_version": VERSION, "kind": KIND, "error": f"{type(e).__name__}: {str(e)[:160]}", "written": 0}


# ------------------------------------------------------------------------------------------------------- settlement
def settle(scon, now=None, path=None, budget_s=fwdrec.SETTLE_S, max_events=fwdrec.SETTLE_EVENTS,
           max_rows=fwdrec.SETTLE_ROWS):
    """The bounded result step of the research control (fr-1's event facts, timing bracket and box result, read by
    import). Results go to nop1_results only. Never raises; never rewrites a row."""
    out = {"model_version": VERSION, "kind": KIND, "enabled": settle_on(), "events": 0, "played": 0, "void": 0,
           "timing_unresolved": 0, "waiting": {}, "gave_up": 0, "errors": 0, "seconds": 0.0}
    if not settle_on():
        return out
    t0, con = time.time(), None
    now = now or fwdrec._now()
    try:
        if not fwdrec._path(path).exists():
            return out
        con = fwdrec.db("nop1", path)
        con.executescript(EXTRA_SCHEMA)
        old = _iso(_dt(now) - timedelta(days=fwdrec.GIVE_UP_DAYS))
        out["requeued"] = trial_queue.restore(con, now, max_rows, line=True) if budget_s > 0 and max_events > 0 else 0
        con.commit()
        out["late_backlog"] = trial_queue.counts(con, line=True)
        events = trial_queue.events(con, now, max_events, line=True)
        done = 0
        for event in events:
            if time.time() - t0 > budget_s or done >= max_rows:
                out["budget_stopped"] = True
                break
            out["events"] += 1
            try:
                done += _settle_event(scon, con, event, now, old, max_rows - done, out)
                con.commit()
            except Exception as e:                       # noqa: BLE001 - one game never stops the rest
                con.rollback()
                out["errors"] += 1
                out["error"] = f"{type(e).__name__}: {str(e)[:160]}"
    except Exception as e:                               # noqa: BLE001
        out["errors"] += 1
        out["error"] = f"{type(e).__name__}: {str(e)[:160]}"
    finally:
        if con is not None:
            con.close()
        out["seconds"] = round(time.time() - t0, 3)
    return out


def _settle_event(scon, con, event, now, old, room, out):
    facts = fwdrec._event_facts(scon, event)
    pend = trial_queue.pending(con, event, now, room, line=True)
    void_game = facts["status"] in ("postponed", "cancelled")
    cache = {}

    def wait(row_id, start, why):
        trial_queue.defer(con, "nop1", row_id, event, start, why, now, aged=start < old)
        if start < old:
            con.execute("DELETE FROM nop1_pending WHERE row_id = ?", (row_id,))
            out["gave_up"] += 1
        else:
            out["waiting"][why] = out["waiting"].get(why, 0) + 1
    for row_id, start in pend:
        if facts["status"] != "final" and not void_game:
            wait(row_id, start, "event_not_final")
            continue
        r = con.execute("SELECT r.row_json, s.sealed FROM nop1_rows r JOIN nop1_seals s ON s.batch_id = r.batch_id "
                        "WHERE r.row_id = ?", (row_id,)).fetchone()
        if r is None:
            con.execute("DELETE FROM nop1_pending WHERE row_id = ?", (row_id,))
            continue
        row, sealed = json.loads(r[0]), r[1]
        if void_game:
            status, actual, avail, src, why = "void", None, now, [], facts["status"]
        else:
            k = (row["player"], row["stat"])
            if k not in cache:
                cache[k] = fwdrec._stat_result(scon, SPORT, event, row["player"], row["stat"])
            status, actual, avail, src, why = cache[k]
        if status is None:
            wait(row_id, start, why)
            continue
        a_start, unresolved, t_why = fwdrec._timing(facts, row["issued"], sealed)
        side = None
        if status == "played":
            side = "over" if actual > row["line"] else "under" if actual < row["line"] else "push"
        res = {"kind": KIND, **{k: row[k] for k in fwdrec.IDENTITY}, "line": row["line"], "status": status,
               "actual": actual, "line_side_result": side, "available": avail, "result_sources": src,
               "void_reason": why, "actual_start": a_start, "timing_unresolved": bool(unresolved),
               "timing_reason": t_why, "scheduled_start": row["start"], "event_start_at_result": facts["start_utc"],
               "sealed": sealed, "issued": row["issued"], "candidate_version": row["candidate_version"],
               "protocol": row["protocol"], "candidate": row["candidate"],
               "raw_candidate_over": row.get("raw_candidate_over"), "missing": row.get("missing"),
               "flags": row["flags"], "first_observation": row.get("first_observation")}
        con.execute("INSERT OR IGNORE INTO nop1_results VALUES (?,?,?,?,?,?,?)",
                    (row_id, event, row["stat"], now, status, int(bool(unresolved)),
                     json.dumps(res, sort_keys=True, separators=(",", ":"), allow_nan=False)))
        con.execute("DELETE FROM nop1_pending WHERE row_id = ?", (row_id,))
        out[status] += 1
        out["timing_unresolved"] += int(bool(unresolved))
        trial_queue.completed(con, "nop1", row_id)
    return len(pend)


# ----------------------------------------------------------------------------------------------------------- export
def export(since, path=None, stat=None):
    """Sealed research-control batches with sealed >= since (read-only), only those sealed under exactly the registered
    protocol at or after its registration. A reader recomputes digest({"kind", "registered", "sealed", "forecasts"}).
    This is NOT the review-contract export: the rows have no baseline and are not contract receipts."""
    out = {"kind": KIND, "model_version": VERSION, "protocol_id": PROTOCOL_ID, "protocol": PROTOCOL,
           "registration": REGISTRATION, "since": since, "contract_receipt": False, "member_result": False,
           "batches": []}
    con = fwdrec._ro(path)
    if con is None:
        return out
    try:
        if not fwdrec._has(con, "nop1_seals"):
            return out
        for b, proto, registered, sealed, dg, n, st in con.execute(
                "SELECT batch_id, protocol, registered, sealed, digest, n, stat FROM nop1_seals WHERE sealed >= ? "
                "ORDER BY sealed, batch_id", (since,)).fetchall():
            if (stat and st != stat) or proto != PROTOCOL or registered != REGISTRATION or _dt(sealed) < _dt(REGISTRATION):
                continue
            rows = [json.loads(r[0]) for r in con.execute("SELECT row_json FROM nop1_rows WHERE batch_id = ? ORDER BY "
                                                          "seq", (b,))]
            out["batches"].append({"batch": b, "stat": st, "kind": KIND, "registered": registered, "sealed": sealed,
                                   "digest": dg, "count": n, "forecasts": rows})
    finally:
        con.close()
    return out


def export_results(since, path=None, include_unresolved=False):
    out = {"kind": KIND, "model_version": VERSION, "since": since, "member_result": False, "results": [],
           "timing_unresolved": 0}
    con = fwdrec._ro(path)
    if con is None:
        return out
    try:
        if not fwdrec._has(con, "nop1_results"):
            return out
        for (rj,) in con.execute("SELECT result_json FROM nop1_results WHERE settled_at >= ? ORDER BY settled_at, "
                                 "row_id", (since,)):
            r = json.loads(rj)
            if r["timing_unresolved"]:
                out["timing_unresolved"] += 1
                if not include_unresolved:
                    continue
            out["results"].append(r)
    finally:
        con.close()
    return out


def status(path=None):
    out = {"model_version": VERSION, "kind": KIND, "enabled": enabled(), "protocol_id": PROTOCOL_ID,
           "protocol_ok": protocol_ok(), "artifact": (load() or {}).get("sha"), "display": "never", "rows": 0}
    con = fwdrec._ro(path)
    if con is not None:
        try:
            if fwdrec._has(con, "nop1_rows"):
                out["rows"] = con.execute("SELECT MAX(rowid) FROM nop1_rows").fetchone()[0] or 0
                out["batches"] = con.execute("SELECT COUNT(*) FROM nop1_seals").fetchone()[0]
            if fwdrec._has(con, "nop1_results"):
                out["pending"] = con.execute("SELECT COUNT(*) FROM nop1_pending").fetchone()[0]
                out["results"] = {f"{s}:{'unresolved' if u else 'timed'}": n for s, u, n in con.execute(
                    "SELECT status, timing_unresolved, COUNT(*) FROM nop1_results GROUP BY 1, 2")}
        finally:
            con.close()
    return out


def main(argv=None):
    import argparse
    import sqlite3
    ap = argparse.ArgumentParser(prog="python -m sports.model.nop1")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fit")
    f.add_argument("history")
    f.add_argument("--out")
    sub.add_parser("status")
    for name in ("export", "results"):
        e = sub.add_parser(name)
        e.add_argument("--since", required=True)
        if name == "results":
            e.add_argument("--include-unresolved", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "fit":
        hcon = sqlite3.connect(Path(Path(a.history).as_posix()).resolve().as_uri() + "?mode=ro", uri=True)
        art = fit(hcon, out_path=a.out)
        print(json.dumps({k: art[k] for k in ("sha", "cutoff", "fitted_at", "requires", "params", "diagnostics")},
                         indent=1))
    elif a.cmd == "status":
        print(json.dumps(status(), indent=1, default=str))
    elif a.cmd == "export":
        print(json.dumps(export(a.since), sort_keys=True, allow_nan=False))
    else:
        print(json.dumps(export_results(a.since, include_unresolved=a.include_unresolved), sort_keys=True,
                         allow_nan=False))


if __name__ == "__main__":
    main()
