"""nhl-g-1220 walk-forward runner (gradecore/nhl_grades_protocol_1220.md). Offline, read-only: saved receipt pages + an NHL
history.db copy in, one result JSON out. No network.

usage: python -m scripts.nhl_grades_wf_1220 <receipt_pages_dir> <history.db> <out.json>
  receipt_pages_dir holds ns_nhl_production/ and ns_nhl_published/ (page_*.json.gz, the workload-evidence pages)."""
import glob
import gzip
import hashlib
import json
import random
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sports.new_sports import nhl_proj

PROTOCOL = Path(__file__).resolve().parents[1] / "gradecore" / "nhl_grades_protocol_1220.md"
PULL_CUTOFF = datetime(2026, 12, 20, 7, 20, tzinfo=timezone.utc)
SELECTION_DAYS = ("2026-12-14", "2026-12-15", "2026-12-16")
TEST_DAYS = ("2026-12-17", "2026-12-18", "2026-12-19")
BANDS = (0.57, 0.60)
BREAK_EVEN, STRONG = 0.542, 0.577
SEL_MIN_ROWS, SEL_MIN_WIN, TEST_MIN_ROWS = 25, 0.56, 40
BOOT = 4000
LETTER_PLATFORMS = ("prizepicks",)


def ts(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def game_day(start):
    return (start - timedelta(hours=10)).date().isoformat()


def load_box(db):
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    rows = {}
    for (p,) in con.execute("SELECT payload FROM observations WHERE scope = 'full_game' ORDER BY observed, revision"):
        d = json.loads(p)
        rows[(d["player_id"], d["event_id"])] = d                      # latest correction wins
    out = []
    for d in rows.values():
        c = d.get("context") or {}
        if not c.get("completed"):
            continue
        out.append({"player": d["player_id"], "event": d["event_id"], "t": ts(d["start"]).timestamp(), "team": str(d["team"]),
                    "opp": str(d["opponent"]), "role": c.get("role"), "pos": c.get("position"), "stats": d["stats"]})
    return out


def load_rows(pages_dir, box_rows):
    revs = defaultdict(list)
    skip = Counter()
    for basis in ("production", "published"):
        for f in sorted(glob.glob(str(Path(pages_dir) / f"ns_nhl_{basis}" / "page_*.json.gz"))):
            for x in json.loads(gzip.decompress(Path(f).read_bytes()))["rows"]:
                r = x["row"]
                if r.get("raw_baseline_over") is None:
                    skip["no_saved_chance"] += 1
                    continue
                if r.get("variant") != "standard" or sorted(r.get("sides_offered") or ()) != ["over", "under"]:
                    skip["not_standard_two_sided"] += 1
                    continue
                t, s = ts(r.get("published_at") or r["issued"]), ts(r["start"])
                if t >= s:
                    skip["issued_after_start"] += 1
                    continue
                revs[(r["platform"], r["event"], r["player"], r["stat"], r["period"])].append((t, r))
    box = {(b["player"], b["event"]): b for b in box_rows}
    out = []
    for k, v in revs.items():
        t, r = max(v, key=lambda z: z[0])
        s = ts(r["start"])
        if s >= PULL_CUTOFF:
            skip["start_after_pull"] += 1
            continue
        b = box.get((r["player"], r["event"]))
        if b is None or not nhl_proj._f(b["stats"].get("minutes")):
            skip["void_no_box_or_minutes"] += 1
            continue
        actual = nhl_proj._f(b["stats"].get(r["stat"]))
        if actual is None:
            skip["stat_not_recorded"] += 1
            continue
        line = float(r["line"])
        if actual == line:
            skip["push"] += 1
            continue
        po, pp = float(r["raw_baseline_over"]), float(r.get("raw_baseline_push") or 0.0)
        pu = 1.0 - po - pp
        if po + pu <= 0:
            skip["no_decided_chance"] += 1
            continue
        out.append({"platform": k[0], "event": k[1], "player": k[2], "stat": k[3], "period": k[4], "line": line,
                    "start": s, "t": t, "day": game_day(s), "actual": actual, "over_won": actual > line,
                    "L_over": po / (po + pu), "team": b["team"], "opp": b["opp"], "version": r["version"]})
    return out, skip


def add_g1(rows, box_rows):
    box = nhl_proj.Box(box_rows)
    pops = {}
    for r in rows:
        if r["day"] not in pops:
            cut = datetime.fromisoformat(r["day"] + "T10:00:00+00:00").timestamp()
            pops[r["day"]] = nhl_proj.population(box, cut)
        f = nhl_proj.forecast(box, pops[r["day"]], r["player"], r["stat"], r["line"], r["t"].timestamp(), r["opp"], r["team"])
        if "p_over" in f and f["p_over"] + f["p_under"] > 0:
            r["G1_over"] = f["p_over"] / (f["p_over"] + f["p_under"])
            r["G1_mean"] = f["mean"]
        else:
            r["G1_over"] = None
            r["G1_status"] = f.get("status")
    return {d: {"disp": p["disp"], "shots_pg": p["shots_pg"], "sv_rate": p["sv_rate"]} for d, p in pops.items()}


def pick(r, model):
    """(side, stated chance, won) for model L / G1 / A, or None."""
    if model == "A":
        if r.get("G1_over") is None or (r["L_over"] > 0.5) != (r["G1_over"] > 0.5) or r["L_over"] == 0.5:
            return None
        model = "L"
    p = r.get(model + "_over")
    if p is None or p == 0.5:
        return None
    side = "over" if p > 0.5 else "under"
    return side, max(p, 1 - p), (side == "over") == r["over_won"]


def boot_ci(items, key=lambda x: x, seed=1220):
    """95% interval of the win rate resampling whole games; items = [(event, won)]."""
    by = defaultdict(list)
    for ev, w in items:
        by[ev].append(w)
    evs = list(by)
    if not evs:
        return None
    rng = random.Random(seed)
    sims = []
    for _ in range(BOOT):
        w = n = 0
        for ev in (evs[rng.randrange(len(evs))] for _ in evs):
            w += sum(by[ev])
            n += len(by[ev])
        sims.append(w / n)
    sims.sort()
    return [round(sims[int(0.025 * BOOT)], 4), round(sims[int(0.975 * BOOT) - 1], 4)]


def summarize(cands):
    n = len(cands)
    if not n:
        return {"rows": 0}
    wins = sum(c["won"] for c in cands)
    over = [c for c in cands if c["side"] == "over"]
    under = [c for c in cands if c["side"] == "under"]
    by_day = Counter(c["day"] for c in cands)
    day_win = {d: round(sum(c["won"] for c in cands if c["day"] == d) / k, 4) for d, k in by_day.items()}
    return {"rows": n, "games": len({c["event"] for c in cands}), "win": round(wins / n, 4),
            "ci95_games": boot_ci([(c["event"], c["won"]) for c in cands]),
            "stated_mean": round(sum(c["p"] for c in cands) / n, 4),
            "over_rows": len(over), "over_win": round(sum(c["won"] for c in over) / len(over), 4) if over else None,
            "under_rows": len(under), "under_win": round(sum(c["won"] for c in under) / len(under), 4) if under else None,
            "over_share": round(len(over) / n, 4), "one_side_flag": max(len(over), len(under)) / n >= 0.9,
            "by_day": dict(sorted(day_win.items())), "worst_day": min(day_win.values())}


def market_test(rows, platform, stat, model, band):
    def cands(days):
        out = []
        for r in rows:
            if r["platform"] != platform or r["stat"] != stat or r["day"] not in days:
                continue
            p = pick(r, model)
            if p and p[1] >= band:
                out.append({"event": r["event"], "day": r["day"], "side": p[0], "p": p[1], "won": p[2], "over_won": r["over_won"]})
        return out
    sel, test = cands(SELECTION_DAYS), cands(TEST_DAYS)
    s_sum, t_sum = summarize(sel), summarize(test)
    maj = None
    if sel:
        sel_over = sum(r["over_won"] for r in rows if r["platform"] == platform and r["stat"] == stat and r["day"] in SELECTION_DAYS)
        sel_all = sum(1 for r in rows if r["platform"] == platform and r["stat"] == stat and r["day"] in SELECTION_DAYS)
        maj_side_over = sel_over * 2 > sel_all
        maj = round(sum(c["over_won"] == maj_side_over for c in test) / len(test), 4) if test else None
    checks = {
        "selection_rows": s_sum["rows"] >= SEL_MIN_ROWS,
        "selection_win": bool(sel) and s_sum["win"] >= SEL_MIN_WIN,
        "test_rows": t_sum["rows"] >= TEST_MIN_ROWS,
        "test_lower_bound": bool(test) and t_sum["ci95_games"][0] > BREAK_EVEN,
        "beats_majority_side": bool(test) and maj is not None and t_sum["win"] >= maj,
    }
    passed = all(checks.values()) and platform in LETTER_PLATFORMS
    return {"platform": platform, "stat": stat, "model": model, "band": band, "selection": s_sum, "test": t_sum,
            "test_majority_side_win": maj, "checks": checks, "letter_platform": platform in LETTER_PLATFORMS,
            "pass": passed, "strong": passed and t_sum["ci95_games"][0] > STRONG}


def gain_ci(rows, seed=1220):
    """G1 minus L win rate on rows where both pick, 95% interval over whole games."""
    both = [(r["event"], pick(r, "G1")[2] - pick(r, "L")[2]) for r in rows if pick(r, "G1") and pick(r, "L")]
    if not both:
        return None
    by = defaultdict(list)
    for ev, d in both:
        by[ev].append(d)
    evs = list(by)
    rng = random.Random(seed)
    sims = []
    for _ in range(BOOT):
        s = n = 0
        for ev in (evs[rng.randrange(len(evs))] for _ in evs):
            s += sum(by[ev])
            n += len(by[ev])
        sims.append(s / n)
    sims.sort()
    return {"rows": len(both), "gain": round(sum(d for _, d in both) / len(both), 4),
            "ci95_games": [round(sims[int(0.025 * BOOT)], 4), round(sims[int(0.975 * BOOT) - 1], 4)]}


def brier(rows, model):
    v = [(r[model + "_over"] - r["over_won"]) ** 2 for r in rows if r.get(model + "_over") is not None]
    return round(sum(v) / len(v), 5) if v else None


def main(pages_dir, db, out):
    proto = PROTOCOL.read_bytes()
    box_rows = load_box(db)
    rows, skip = load_rows(pages_dir, box_rows)
    pop_info = add_g1(rows, box_rows)
    markets = sorted({(r["platform"], r["stat"]) for r in rows})
    tests = [market_test(rows, p, s, m, b) for p, s in markets for m in ("L", "G1", "A") for b in BANDS]
    report = {}
    for p, s in markets:
        rr = [r for r in rows if r["platform"] == p and r["stat"] == s]
        both = [r for r in rr if r.get("G1_over") is not None]
        report[f"{p}|{s}"] = {
            "rows": len(rr), "games": len({r["event"] for r in rr}), "over_won_share": round(sum(r["over_won"] for r in rr) / len(rr), 4),
            "L_all": summarize([{"event": r["event"], "day": r["day"], "side": pick(r, "L")[0], "p": pick(r, "L")[1],
                                 "won": pick(r, "L")[2]} for r in rr if pick(r, "L")]),
            "G1_all": summarize([{"event": r["event"], "day": r["day"], "side": pick(r, "G1")[0], "p": pick(r, "G1")[1],
                                  "won": pick(r, "G1")[2]} for r in rr if pick(r, "G1")]),
            "G1_minus_L": gain_ci(rr), "brier_L": brier(both, "L"), "brier_G1": brier(both, "G1"),
            "G1_missing": Counter(r.get("G1_status") for r in rr if r.get("G1_over") is None)}
    passing = [{"platform": t["platform"], "stat": t["stat"], "band": t["band"], "strong": t["strong"]}
               for t in tests if t["pass"] and t["model"] == "L"]
    # one entry per market: the lowest passing band (both bands tested; a market passing at 0.57 also letters 0.60+ rows)
    best = {}
    for x in passing:
        k = (x["platform"], x["stat"])
        if k not in best or x["band"] < best[k]["band"]:
            best[k] = x
    doc = {"schema": "nhl-grades-wf-1", "protocol": "nhl-g-1220", "protocol_sha256": hashlib.sha256(proto).hexdigest(),
           "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "inputs": {"receipt_pages": str(pages_dir), "history_db_sha256": hashlib.sha256(Path(db).read_bytes()).hexdigest(),
                      "box_rows": len(box_rows), "pull_cutoff": PULL_CUTOFF.isoformat()},
           "rows": len(rows), "games": len({r["event"] for r in rows}), "skipped": dict(skip),
           "rows_by_day_platform": {f"{d}|{p}": n for (d, p), n in sorted(Counter((r["day"], r["platform"]) for r in rows).items())},
           "live_model": sorted({r["version"] for r in rows}), "g1_population": pop_info, "markets": report, "tests": tests,
           "passing_L": sorted(best.values(), key=lambda x: (x["platform"], x["stat"]))}
    Path(out).write_text(json.dumps(doc, indent=1, default=str), encoding="utf-8")
    print(json.dumps({"rows": doc["rows"], "games": doc["games"], "skipped": doc["skipped"], "passing_L": doc["passing_L"]}, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:4])
