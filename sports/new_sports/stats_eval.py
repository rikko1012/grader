"""NS-STATS-1 evaluation (frozen protocol: sports/new_sports/NS_STATS_1.md). Retrospective, timing unverified.

    python -m sports.new_sports.stats_eval --root DIR --sport cfb|nhl --window train|test [--out FILE] [--limit N]

DIR/<sport>/history.db is a new_sports history store. For every player-game in the window whose stat is recorded (the exact
value settlement would use), the forecast is made at the game's UTC date 00:00 (before every start that date) in
'replay_event_start' availability (a row is known REPLAY_LAG_H after its start; never prospective evidence). The line is the
player's own history median at x.5: floor(median of the last RATE_WINDOW usable values known then) + 0.5. The naive baseline
is the player's own over rate at that line over the same values, (overs + 0.5) / (n + 1). Scored: rows the model forecasts
(status ok); refusals are counted. No real offered lines are stored for these stats in the data used, so none are used.
"""
import argparse
import json
import math
import random
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import forecast, forecast_stats as fs, source_archive

PROTOCOL = "NS-STATS-1"
SPLITS = {"cfb": ("2026-08-01T00:00:00+00:00", "2026-10-15T00:00:00+00:00", "2026-12-12T00:00:00+00:00"),
          "nhl": ("2026-03-01T00:00:00+00:00", "2026-11-01T00:00:00+00:00", "2026-12-12T00:00:00+00:00")}
MIN_N, MIN_EVENTS = 300, 60
BOOT, SEED = 1000, 1212
BINS = (0.0, 0.3, 0.4, 0.45, 0.5, 0.55, 0.6, 0.7, 1.0000001)
BIN_MIN, CAL_TOL = 50, 0.05
EPS = 1e-12


def _t(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def load(path, sport):
    """Latest revision per (player, event, scope), as the store ranks them, over live + archived segments
    (source_archive.view, as store.history reads them)."""
    with source_archive.view(path, "history", "sport=?", (sport,)) as con:
        rows = con.execute("SELECT payload, revision FROM (SELECT payload, revision, ROW_NUMBER() OVER (PARTITION BY"
                           " player, event, scope ORDER BY observed DESC, rowid DESC) AS rn FROM observations WHERE sport=?)"
                           " WHERE rn=1", (sport,)).fetchall()
    out = []
    for payload, rev in rows:
        r = json.loads(payload)
        r["_revision"] = rev
        out.append(r)
    return out


def cases(rows, sport, stat, window):
    lo, split, hi = SPLITS[sport]
    a, b = (lo, split) if window == "train" else (split, hi)
    by_player = defaultdict(list)
    for r in rows:
        if forecast.scope_ok(sport, r):
            by_player[r["player_id"]].append(r)
    for v in by_player.values():
        v.sort(key=lambda r: _t(r["start"]))
    out = []
    for pid, games in by_player.items():
        for g in games:
            if not (_t(a) <= _t(g["start"]) < _t(b)):
                continue
            u = fs.usable(sport, stat, g)
            if u is None:
                continue
            start = _t(g["start"])
            at = datetime(start.year, start.month, start.day, tzinfo=timezone.utc)
            if at >= start:
                at -= timedelta(hours=1)
            known = [h for h in games if _t(h["start"]) + timedelta(hours=forecast.REPLAY_LAG_H) <= at]
            vals = [x[0] for h in reversed(known) for x in [fs.usable(sport, stat, h)] if x is not None]
            vals = vals[:forecast.RATE_WINDOW]
            if len(vals) < forecast.MIN_GAMES:
                continue
            line = math.floor(statistics.median(vals)) + 0.5
            overs = sum(v > line for v in vals)
            out.append({"pid": pid, "event": g["event_id"], "start": g["start"], "at": at.isoformat(), "line": line,
                        "y": u[0], "naive": (overs + 0.5) / (len(vals) + 1), "history": games})
    out.sort(key=lambda c: (c["at"], c["pid"]))
    return out


def run_stat(path, rows, sport, stat, window, limit=None):
    cs = cases(rows, sport, stat, window)
    if limit:
        cs = cs[:limit]
    scored, refusals, pops = [], Counter(), {}
    for c in cs:
        at = c["at"]
        if at not in pops:
            pops.clear()
            pops[at] = (forecast.population_rows(path, sport, at, mode="replay_event_start"), {})
        pop, memo = pops[at]
        offer = {"sport": sport, "platform": "prizepicks", "offer_id": f"eval-{c['event']}-{c['pid']}",
                 "event_id": f"{sport}:prizepicks:g", "player_id": f"{sport}:prizepicks:p", "stat": stat,
                 "scope": "full_game", "line": c["line"], "start": c["start"], "sides": {"over": {}, "under": {}},
                 "observed_at": at, "variant": "standard", "revision": "eval"}
        ident = {"resolved": True, "sport": sport, "event_id": c["event"], "player_id": c["pid"],
                 "source_start": c["start"], "checked_at": at, "source": c["pid"].split(":")[1],
                 "proof": {"provider_event_id": offer["event_id"], "provider_player_id": offer["player_id"],
                           "event_observed_at": at, "player_observed_at": at}}
        r = fs.forecast_one(offer, ident, c["history"], pop, forecast_at=at, mode="replay_event_start", cache=memo)
        if r["status"] != "ok":
            refusals[r["status"] + (f":{r['detail']}" if r.get("detail") else "")] += 1
            continue
        p = r["outcome_probs"]
        po = p["over"] / (p["over"] + p["under"])
        scored.append({"event": c["event"], "p": po, "naive": c["naive"], "over": int(c["y"] > c["line"]),
                       "line": c["line"], "y": c["y"], "projection": r["projection"]})
    return summarize(scored, refusals, len(cs))


def ll(p, o):
    p = min(max(p, EPS), 1 - EPS)
    return -(o * math.log(p) + (1 - o) * math.log(1 - p))


def summarize(scored, refusals, n_cases):
    n = len(scored)
    events = sorted({s["event"] for s in scored})
    out = {"cases": n_cases, "scored": n, "events": len(events), "refusals": dict(refusals)}
    if not n:
        out["verdict"] = "fail"
        out["checks"] = {"P1_sample": False}
        return out
    for s in scored:
        s["d"] = ll(s["p"], s["over"]) - ll(s["naive"], s["over"])
    out["over_rate"] = sum(s["over"] for s in scored) / n
    out["logloss"] = {"model": sum(ll(s["p"], s["over"]) for s in scored) / n,
                      "naive_player_history": sum(ll(s["naive"], s["over"]) for s in scored) / n,
                      "constant_half": math.log(2)}
    out["brier"] = {"model": sum((s["p"] - s["over"]) ** 2 for s in scored) / n,
                    "naive_player_history": sum((s["naive"] - s["over"]) ** 2 for s in scored) / n}
    by_ev = defaultdict(list)
    for s in scored:
        by_ev[s["event"]].append(s["d"])
    sums = [(sum(v), len(v)) for v in by_ev.values()]
    rnd = random.Random(SEED)
    boots = []
    for _ in range(BOOT):
        pick = [sums[rnd.randrange(len(sums))] for _ in sums]
        boots.append(sum(a for a, _ in pick) / sum(b for _, b in pick))
    boots.sort()
    mean_d = sum(s["d"] for s in scored) / n
    out["logloss_diff"] = {"mean": mean_d, "ci95": [boots[int(0.025 * BOOT)], boots[int(0.975 * BOOT) - 1]],
                           "clustered_by": "event", "resamples": BOOT, "seed": SEED}
    cal = []
    for lo, hi in zip(BINS, BINS[1:]):
        b = [s for s in scored if lo <= s["p"] < hi]
        if b:
            mp, hit = sum(s["p"] for s in b) / len(b), sum(s["over"] for s in b) / len(b)
            cal.append({"bin": [lo, min(hi, 1.0)], "n": len(b), "mean_p_over": mp, "over_rate": hit,
                        "gap": mp - hit, "checked": len(b) >= BIN_MIN})
    out["calibration"] = cal
    sides = {}
    for side, sel in (("over", lambda s: s["p"] > 0.5), ("under", lambda s: s["p"] < 0.5)):
        b = [s for s in scored if sel(s)]
        if b:
            cp = sum((s["p"] if side == "over" else 1 - s["p"]) for s in b) / len(b)
            hit = sum((s["over"] if side == "over" else 1 - s["over"]) for s in b) / len(b)
            sides[side] = {"n": len(b), "mean_chosen_p": cp, "hit_rate": hit, "gap": cp - hit,
                           "checked": len(b) >= BIN_MIN}
    out["favoured_side"] = sides
    checks = {"P1_sample": n >= MIN_N and len(events) >= MIN_EVENTS,
              "P2_logloss_beats_naive": out["logloss_diff"]["ci95"][1] < 0,
              "P3_calibration_bins": all(abs(c["gap"]) <= CAL_TOL for c in cal if c["checked"]),
              "P4_over_under_separately": all(abs(v["gap"]) <= CAL_TOL for v in sides.values() if v["checked"])}
    out["checks"] = checks
    out["verdict"] = "pass" if all(checks.values()) else "fail"
    return out


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m sports.new_sports.stats_eval")
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--sport", choices=sorted(fs.FORMS), required=True)
    p.add_argument("--window", choices=("train", "test"), required=True)
    p.add_argument("--stats", default=None, help="comma list (default: every stat in FORMS for the sport)")
    p.add_argument("--limit", type=int, default=None, help="development only: first N cases per stat")
    p.add_argument("--out", type=Path, default=None)
    a = p.parse_args(argv)
    path = a.root / a.sport / "history.db"
    rows = load(path, a.sport)
    stats = a.stats.split(",") if a.stats else sorted(fs.FORMS[a.sport])
    res = {"protocol": PROTOCOL, "model": {"version": fs.VERSION, "artifact_sha256": fs.ARTIFACT_SHA256},
           "sport": a.sport, "window": a.window, "split": SPLITS[a.sport], "evidence": "retrospective_timing_unverified",
           "rows_loaded": len(rows), "limit": a.limit, "stats": {}}
    for stat in stats:
        res["stats"][stat] = run_stat(path, rows, a.sport, stat, a.window, a.limit)
        s = res["stats"][stat]
        print(json.dumps({"stat": stat, "scored": s["scored"], "events": s["events"], "verdict": s["verdict"],
                          "logloss": s.get("logloss"), "diff": s.get("logloss_diff"), "checks": s.get("checks"),
                          "sides": s.get("favoured_side"), "refusals": s["refusals"]}, sort_keys=True), flush=True)
    res["verdict"] = "pass" if all(v["verdict"] == "pass" for v in res["stats"].values()) else "fail"
    if a.out:
        a.out.write_text(json.dumps(res, indent=1, sort_keys=True), encoding="utf-8")
    print(json.dumps({"sport": a.sport, "window": a.window, "verdict": res["verdict"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
