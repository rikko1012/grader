"""nhl-g-1220 walk-forward runner (gradecore/nhl_grades_protocol_1220.md). Offline, read-only: saved receipt pages + an NHL
history.db copy in, one result JSON out. No network.

usage: python -m scripts.nhl_grades_wf_1220 <receipt_pages_dir> <history.db> <out.json> [<pass_table.json>]
  receipt_pages_dir holds ns_nhl_production/ and ns_nhl_published/ (page_*.json.gz, the workload-evidence pages).
  pass_table.json (optional): writes gradecore/nhl_grades_1220.json from passing_L (CI checks the two agree).

Review 2026-12-20 (gradecore/nhl_grades_protocol_1220_addendum.md, written AFTER scoring, remove-only): the frozen protocol's
`checks` / `pass` are unchanged; a market is ADMITTED to the pass table only when it passes AND every `admission` guard holds
(test half not >= 90% one side; stated chance within 5 points of the won rate; every pre-start revision scored, game-grouped,
also clears 54.2%). The evidence also carries an all-revisions block and a settlement cross-check (receipt result.actual vs box)."""
import glob
import gzip
import hashlib
import json
import random
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import sqlite_ro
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
CAL_MAX_GAP = 0.05                                                     # addendum: stated mean vs won rate, test half


def ts(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def game_day(start):
    return (start - timedelta(hours=10)).date().isoformat()


def load_box(db):
    con = sqlite_ro.ro_connect(db)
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


def load_rows(pages_dir, box_rows, all_revisions=False):
    """One row per prop (the last revision before the start), or with all_revisions=True every distinct pre-start revision
    (addendum: what members could have seen; duplicates across the production / published bases counted once)."""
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
    if all_revisions:
        pairs = []
        for k, v in revs.items():
            seen = set()
            for t, r in sorted(v, key=lambda z: z[0]):
                d = (t, r.get("line"), r.get("raw_baseline_over"))
                if d not in seen:
                    seen.add(d)
                    pairs.append((k, t, r))
    else:
        pairs = [(k, *max(v, key=lambda z: z[0])) for k, v in revs.items()]
    for k, t, r in pairs:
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


def market_test(rows, platform, stat, model, band, all_rows=None):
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
    out = {"platform": platform, "stat": stat, "model": model, "band": band, "selection": s_sum, "test": t_sum,
           "test_majority_side_win": maj, "checks": checks, "letter_platform": platform in LETTER_PLATFORMS,
           "pass": passed, "strong": passed and t_sum["ci95_games"][0] > STRONG}
    # addendum (after scoring, remove-only): the frozen pass above is unchanged; admission to the table needs these too
    if all_rows is not None:
        a_sum = summarize([c for c in _cands(all_rows, platform, stat, model, band, TEST_DAYS)])
        out["test_all_revisions"] = a_sum
        out["admission"] = {
            "side_balance": bool(test) and not t_sum["one_side_flag"],
            "calibrated": bool(test) and abs(t_sum["stated_mean"] - t_sum["win"]) <= CAL_MAX_GAP,
            "all_revisions": a_sum["rows"] >= TEST_MIN_ROWS and a_sum["ci95_games"][0] > BREAK_EVEN,
        }
        out["admitted"] = passed and all(out["admission"].values())
    return out


def _cands(rows, platform, stat, model, band, days):
    for r in rows:
        if r["platform"] != platform or r["stat"] != stat or r["day"] not in days:
            continue
        p = pick(r, model)
        if p and p[1] >= band:
            yield {"event": r["event"], "day": r["day"], "side": p[0], "p": p[1], "won": p[2], "over_won": r["over_won"]}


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


def settlement_check(pages_dir, box_rows):
    """Receipt result.actual (status played) vs the box value, one unit per (event, player, stat) across platforms,
    revisions and bases. A mismatch is listed with both values (box = latest stat correction)."""
    box = {(b["player"], b["event"]): b for b in box_rows}
    seen = {}
    for basis in ("production", "published"):
        for f in sorted(glob.glob(str(Path(pages_dir) / f"ns_nhl_{basis}" / "page_*.json.gz"))):
            for x in json.loads(gzip.decompress(Path(f).read_bytes()))["rows"]:
                r, res = x["row"], x.get("result") or {}
                a = nhl_proj._f(res.get("actual")) if res.get("status") == "played" else None
                b = box.get((r["player"], r["event"]))
                if a is None or b is None or not nhl_proj._f(b["stats"].get("minutes")):
                    continue
                v = nhl_proj._f(b["stats"].get(r["stat"]))
                if v is not None:
                    seen.setdefault((r["event"], r["player"], r["stat"]), (set(), v))[0].add(a)
    bad = [{"event": k[0], "player": k[1], "stat": k[2], "receipt": sorted(a), "box": v}
           for k, (a, v) in sorted(seen.items()) if a != {v}]
    return {"unit": "(event, player, stat), all platforms / revisions / bases", "props": len(seen),
            "match": len(seen) - len(bad), "mismatch": len(bad), "mismatches": bad}


def _rel(pages_dir):
    """Input folder named relative to the ops folder (no user path in committed evidence)."""
    parts = Path(pages_dir).resolve().parts
    return "/".join(parts[parts.index("cs2_scout_ops"):]) if "cs2_scout_ops" in parts else Path(pages_dir).name


def main(pages_dir, db, out, table_out=None):
    proto = PROTOCOL.read_bytes()
    box_rows = load_box(db)
    rows, skip = load_rows(pages_dir, box_rows)
    all_rows, all_skip = load_rows(pages_dir, box_rows, all_revisions=True)
    pop_info = add_g1(rows, box_rows)
    markets = sorted({(r["platform"], r["stat"]) for r in rows})
    tests = [market_test(rows, p, s, m, b, all_rows if m == "L" else None)
             for p, s in markets for m in ("L", "G1", "A") for b in BANDS]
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
    passing = [{"platform": t["platform"], "stat": t["stat"], "band": t["band"]}
               for t in tests if t["model"] == "L" and t.get("admitted")]
    # one entry per market: the lowest passing band (both bands tested; a market passing at 0.57 also letters 0.60+ rows)
    best = {}
    for x in passing:
        k = (x["platform"], x["stat"])
        if k not in best or x["band"] < best[k]["band"]:
            best[k] = x
    doc = {"schema": "nhl-grades-wf-1", "protocol": "nhl-g-1220", "protocol_sha256": hashlib.sha256(proto).hexdigest(),
           "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "inputs": {"receipt_pages": _rel(pages_dir), "history_db_sha256": hashlib.sha256(Path(db).read_bytes()).hexdigest(),
                      "box_rows": len(box_rows), "pull_cutoff": PULL_CUTOFF.isoformat()},
           "rows": len(rows), "games": len({r["event"] for r in rows}), "skipped": dict(skip),
           "rows_by_day_platform": {f"{d}|{p}": n for (d, p), n in sorted(Counter((r["day"], r["platform"]) for r in rows).items())},
           "live_model": sorted({r["version"] for r in rows}), "g1_population": pop_info, "markets": report, "tests": tests,
           "passing_L": sorted(best.values(), key=lambda x: (x["platform"], x["stat"])),
           "addendum": {"admission": "pass AND side_balance AND calibrated AND all_revisions (protocol addendum, after scoring)",
                        "all_revisions_rows": len(all_rows), "all_revisions_skipped": dict(all_skip),
                        "protocol_passes_L": sum(1 for t in tests if t["model"] == "L" and t["pass"])},
           "settlement_check": settlement_check(pages_dir, box_rows)}
    body = json.dumps(doc, indent=1, default=str)
    Path(out).write_text(body, encoding="utf-8")
    if table_out:
        write_table(doc, body, out, table_out)
    print(json.dumps({"rows": doc["rows"], "games": doc["games"], "skipped": doc["skipped"], "passing_L": doc["passing_L"],
                      "settlement": {k: v for k, v in doc["settlement_check"].items() if k != "mismatches"}}, indent=1))


def write_table(doc, body, evidence_path, table_out):
    """gradecore/nhl_grades_1220.json from the evidence's passing_L (min_chance = the admitted band)."""
    version, sha = doc["live_model"][0].split("@") if len(doc["live_model"]) == 1 else (None, None)
    n = len(doc["passing_L"])
    tab = {"schema": "nhl-grades-pass-1", "protocol": doc["protocol"], "protocol_sha256": doc["protocol_sha256"],
           "evidence": "gradecore/reports/" + Path(evidence_path).name,
           "evidence_sha256": hashlib.sha256(body.encode("utf-8").replace(b"\r\n", b"\n")).hexdigest(),
           "run_at": doc["run_at"], "rows": doc["rows"], "games": doc["games"], "model_version": version,
           "model_artifact_sha256": sha, "scope": "full_game", "variant": "standard",
           "passing": [{"platform": x["platform"], "stat": x["stat"], "min_chance": x["band"]} for x in doc["passing_L"]],
           "note": (f"{n} market(s) admitted" if n else "Zero markets admitted") + f" ({doc['games']} games). Written by "
                   "scripts/nhl_grades_wf_1220.py from passing_L; Underdog cannot pass (per-side payouts not saved).",
           "evidence_sha256_basis": "LF line endings"}
    Path(table_out).write_text(json.dumps(tab, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:5])
