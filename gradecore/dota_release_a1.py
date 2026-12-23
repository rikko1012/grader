"""DOTA-REL-1 amendment A1 (EVAL_AMENDMENT_C2.md, sha256 A1_SHA256): per-cell evaluation of cohort c2 with per-platform
settlement (gradecore.dota_settlement). Pure: rows in, documents out (the rows are dota_release's). Cohort-1 forecasts never
reach this module: dota_release.run sends only cohorts whose model version is a c2 version (is_a1).

A cell = (platform, stat, scope, scored side). No Under quota, no side balance, never pooled. Coverage minimums decide
whether a cell is evaluable; below them it is not_evaluable_yet (neither passed nor failed). Before a cell's first look only
counts are reported for it (no win/loss split, no metric)."""
import hashlib
import json
import math
from datetime import timedelta
from pathlib import Path

from . import autoswitch, dota_settlement, scorecard
from . import dota_release as R

from .dota_policy import A1_SCHEMA as SCHEMA, A1_SHA256, PROTOCOL_A1, SETTLEMENT_SHA256, a1_digest, cell_key  # noqa: E402
A1_FILE = Path(__file__).with_name("dota_protocol") / "EVAL_AMENDMENT_C2.md"
SETTLEMENT_FILE = Path(__file__).with_name("dota_settlement.py")
C2_MARK = "+c2-"
# Owner 2026-12-22: days, legs and series are counted and never block (see dota_release). M4 and M5 stay: they are about missing
# or unreadable data, not about waiting.
MIN_COVERAGE = 0.60
MAX_UNKNOWN_SHARE = 0.20
LOOK_STEP = 50
BIN_MIN = 30
MAX_BIN_GAP = 0.03
CONTAIN_WINDOW = 300
MAX_GAP = 0.025
ELIGIBLE, NOT_EVALUABLE, NOT_PASSED, FAILED = R.ELIGIBLE if hasattr(R, "ELIGIBLE") else "eligible_for_owner_review", \
    R.NOT_EVALUABLE, R.NOT_PASSED, R.FAILED


def is_a1(model_version):
    return isinstance(model_version, str) and C2_MARK in model_version


def level(k):
    return 1 - 0.05 / (4 * max(1, int(k)))


def _results(rows):
    return {(str(r["series_id"]), str(r["dltv_player_id"]), r["stat"], r["scope"]): r for r in rows if r.get("kind") == "result"}


def settle(legs, rows):
    """dota_release.settle (side, chance, C1, team) with the status replaced by the platform's own settlement."""
    base = R.settle(legs, rows)
    res = _results(rows)
    out = []
    for leg in base:
        r = res.get((str(leg["series_id"]), str(leg["dltv_player_id"]), leg["stat"], leg["scope"])) or {}
        if leg["listing"] != "listed":
            st, event, rule = leg["listing"], None, None
        else:
            sched = R.ts(leg["start_at"]) if leg.get("start_at") else None
            actual_start = R.ts(leg["series_start_at"]) if leg.get("series_start_at") else None
            st, event, rule = dota_settlement.status(leg["platform"], state=leg["state"], actual=leg["actual"], line=leg["line"],
                                                     side=leg["side"], scheduled_start=sched, actual_start=actual_start,
                                                     absent_maps=r.get("absent_maps"), scoped_maps=r.get("scoped_maps"),
                                                     graded_by=leg.get("graded_by"))
        assumed = []
        if st in ("win", "loss"):
            assumed = dota_settlement.assumptions(leg["platform"], state=leg["state"], scheduled_start=sched,
                                                  actual_start=actual_start, maps_beyond_scope=_beyond(leg["scope"], r),
                                                  graded_by=leg.get("graded_by"))
        out.append({**leg, "status": st if st in ("win", "loss", "void", "pending") else None,
                    "status_a1": st, "settlement_event": event, "rule_basis": (rule or {}).get("basis"),
                    "assumptions": assumed, "cell": cell_key(leg["platform"], leg["stat"], leg["scope"], leg["side"])})
    return out


def _beyond(scope, result):
    """True when the series played a map after the scope's last map (export maps_in_series); None when not known."""
    try:
        last = max(int(x) for x in str(scope).split("_")[1:])
    except ValueError:
        return None
    n = result.get("maps_in_series")
    return None if not isinstance(n, int) else n > last


def _counts(legs):
    c = {}
    for x in legs:
        c[x["status_a1"]] = c.get(x["status_a1"], 0) + 1
        if x.get("settlement_event"):
            k = f"{x['status_a1']}:{x['settlement_event']}:{x.get('rule_basis')}"
            c[k] = c.get(k, 0) + 1
    c["decided"] = c.get("win", 0) + c.get("loss", 0)
    for x in legs:
        for a in x.get("assumptions") or []:                 # decided legs graded under a registered assumption
            c[f"assumption:{a}"] = c.get(f"assumption:{a}", 0) + 1
    c["decided_on_assumption"] = sum(1 for x in legs if x.get("assumptions"))
    return c


def _progress(c):
    return {k: v for k, v in c.items() if k not in ("win", "loss")}


def coverage_by_prop_group(rows, legs):
    """(platform, stat, scope) -> share of props seen >= 30 min before start that have a selected forecast."""
    obs = R._observations(rows)
    selected = {R.prop_key(x) for x in legs}
    out = {}
    for key, o in obs.items():
        start = R.ts(o[0]["start_at"])
        if not any(R.ts(x["observed_at"]) <= start - R.SELECT_BEFORE for x in o):
            continue
        g = out.setdefault((key[0], key[3], key[4]), [0, 0])
        g[0] += 1
        g[1] += key in selected
    return {k: {"seen": v[0], "selected": v[1], "share": v[1] / v[0] if v[0] else None} for k, v in out.items()}


def coverage_rows(cell_legs, first, until, cov):
    d = [x for x in cell_legs if x["status_a1"] in ("win", "loss")]
    non_pending = [x for x in cell_legs if x["status_a1"] not in ("pending", "withdrawn", "no_capture_in_final_hour")]
    unknown = sum(1 for x in non_pending if x["status_a1"] in ("unknown_rule", "unknown"))
    days = max(0.0, (until - first).total_seconds() / 86400) if first and until else 0.0
    series = len({x["match_key"] for x in d})
    share = (cov or {}).get("share")
    ushare = unknown / len(non_pending) if non_pending else 0.0
    return [
        {"id": "M1", "rule": "days since the cell's first selected forecast (counted, no minimum)", "value": round(days, 2), "pass": True},
        {"id": "M2", "rule": "decided legs (counted, no minimum)", "value": len(d), "pass": bool(d)},
        {"id": "M3", "rule": "distinct DLTV series (counted, no minimum)", "value": series, "pass": bool(series)},
        {"id": "M4", "rule": f">= {int(MIN_COVERAGE * 100)}% of the props seen 30+ min before start have a selected forecast",
         "value": share, "pass": share is not None and share >= MIN_COVERAGE},
        {"id": "M5", "rule": f"<= {int(MAX_UNKNOWN_SHARE * 100)}% of non-pending legs unknown_rule / unknown", "value": round(ushare, 4),
         "pass": ushare <= MAX_UNKNOWN_SHARE}], d


def _ll(p, y):
    p = min(max(p, scorecard.EPS), 1 - scorecard.EPS)
    return -(y * math.log(p) + (1 - y) * math.log(1 - p))


def thresholds(d, k):
    """A3-A6 on one cell's decided legs (oldest first)."""
    y = [1.0 if x["status_a1"] == "win" else 0.0 for x in d]
    keys = [x["match_key"] for x in d]
    rows = []
    c1 = [(x, yy) for x, yy in zip(d, y) if x.get("p_c1") is not None]
    lv = level(k)
    if len(c1) == len(d) and d:
        m, lo, hi = scorecard.cluster_ci([_ll(x["p"], yy) - _ll(x["p_c1"], yy) for x, yy in c1], [x["match_key"] for x, _ in c1],
                                         level=lv)
        ci = None if lo is None else [lo, hi]
    else:
        m, ci = None, None
    wide = autoswitch.widen(m, ci, len(set(keys)))
    rows.append({"id": "A3", "rule": "log-loss engine minus C1: interval, widened for few series, upper bound below 0", "level": lv, "K": k,
                 "value": {"mean": m, "ci": ci, "legs_with_c1": len(c1), "decided": len(d)}, "pass": bool(wide) and wide[1] < 0})
    bins = {}
    for x, yy in zip(d, y):
        b = min(int(x["p"] * 20), 19)
        bins.setdefault(b, []).append((x["p"], yy))
    tested = []
    for b, v in sorted(bins.items()):
        gap = sum(yy for _, yy in v) / len(v) - sum(p for p, _ in v) / len(v)
        tested.append({"bin": [b / 20, (b + 1) / 20], "n": len(v), "gap": gap, "tested": len(v) >= BIN_MIN})
    rows.append({"id": "A4", "rule": "every 5-point bin within 3 points, each gap counted by its size",
                 "value": tested, "pass": bool(tested) and all(abs(autoswitch.shrink(b["gap"], b["n"])) <= MAX_BIN_GAP for b in tested)})
    w = d[-CONTAIN_WINDOW:]
    gap = (sum(1.0 for x in w if x["status_a1"] == "win") - sum(x["p"] for x in w)) / len(w) if w else None
    ev_rows = [{"p": x["p"], "status": x["status_a1"], "match_key": x["match_key"], "break_even": x.get("break_even")}
               for x in w if x.get("break_even")]
    ev, elo, ehi = scorecard.ev_ci(ev_rows) if ev_rows else (None, None, None)
    rows.append({"id": "A5", "rule": "last 300 decided: |stated - hit| <= 2.5 pts and EV 95% interval wholly above 0 "
                                     "(platform standard break-even); no side-balance check",
                 "value": {"n": len(w), "gap": gap, "ev": ev, "ev_ci95": None if elo is None else [elo, ehi]},
                 "pass": gap is not None and abs(autoswitch.shrink(gap, len(w))) <= MAX_GAP and elo is not None and elo > 0})
    hm, hlo, hhi = scorecard.cluster_ci(y, keys) if y else (None, None, None)
    rows.append({"id": "A6", "rule": "hit-rate 95% interval not wholly below 50%",
                 "value": {"hit": hm, "ci95": None if hlo is None else [hlo, hhi]}, "pass": hhi is not None and hhi >= 0.5})
    return rows


body_digest = a1_digest


def evaluate_cohort(rows, cohort, now, ledger, now_source="wall_clock"):
    """-> (progress doc, [new look docs]). ledger: {cell: [look entries]} for this cohort."""
    legs_all, excl = R.select([r for r in rows if r.get("kind") != "forecast" or r.get("cohort") == cohort])
    settled = settle(legs_all, rows)
    fs = [r for r in rows if r.get("kind") == "forecast" and r.get("cohort") == cohort]
    model_version = fs[0].get("model_version") if fs else None
    until = min(now, R._evidence_until(rows) or now)
    cov = coverage_by_prop_group(rows, legs_all)
    cells = {}
    for x in settled:
        if x["side"] is None:
            continue
        cells.setdefault(x["cell"], []).append(x)
    evaluable = {}
    cell_docs = {}
    for cell, legs in sorted(cells.items()):
        legs.sort(key=lambda x: (R.ts(x["made_at"]), x["forecast_id"]))
        first = R.ts(legs[0]["made_at"])
        platform, stat, scope, side = cell.split("|")
        mins, d = coverage_rows(legs, first, until, cov.get((platform, stat, scope)))
        cell_docs[cell] = {"platform": platform, "stat": stat, "scope": scope, "side": side, "coverage_minimums": mins,
                           "counts": _progress(_counts(legs)), "first_forecast_at": first.isoformat()}
        if all(m["pass"] for m in mins):
            evaluable[cell] = d
    k = len(evaluable)
    looks_out = []
    for cell, doc in cell_docs.items():
        prior = ledger.get(cell) or []
        last = prior[-1] if prior else None
        if cell not in evaluable:
            doc.update(verdict=last["verdict"] if last else NOT_EVALUABLE, look=last["look"] if last else None)
            continue
        d = evaluable[cell]
        due = (not last) or len(d) >= last["decided"] + LOOK_STEP
        if not due:
            doc.update(verdict=last["verdict"], look=last["look"])
            continue
        look = len(prior) + 1
        trows = thresholds(d, k)
        passed = all(t["pass"] for t in trows)
        verdict = ELIGIBLE if passed else NOT_PASSED
        ldoc = {"schema": SCHEMA, "kind": "look", "protocol": PROTOCOL_A1, "protocol_sha256": A1_SHA256,
                "settlement_sha256": SETTLEMENT_SHA256, "cohort": {"id": cohort, "model_version": model_version},
                "cell": cell, "generated_at": now.isoformat(), "now_source": now_source, "look": look, "K": k,
                "verdict": verdict, "coverage_minimums": doc["coverage_minimums"], "thresholds": trows,
                "counts": _counts([x for x in cells[cell]]), "settlement_rules": dota_settlement.table(),
                "release_allowed": False}
        ldoc["digest"] = body_digest(ldoc)
        looks_out.append(ldoc)
        doc.update(verdict=verdict, look=look)
    progress = {"schema": SCHEMA, "kind": "progress", "protocol": PROTOCOL_A1, "protocol_sha256": A1_SHA256,
                "settlement_sha256": SETTLEMENT_SHA256, "cohort": {"id": cohort, "model_version": model_version},
                "generated_at": now.isoformat(), "now_source": now_source, "K_evaluable_cells": k,
                "forecast_snapshots": len(fs), "selection_exclusions": excl, "cells": cell_docs,
                "coverage": {"|".join(key): v for key, v in sorted(cov.items())}, "development_note": R.DEVELOPMENT_NOTE,
                "release_allowed": False,
                "note": "Owner tools only. Per-cell evaluation (no Under quota). A passing cell is eligible for owner review."}
    progress["digest"] = body_digest(progress)
    return progress, looks_out


def _safe(s):
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in s)[:80]


def run_cohort(rows, cohort, out, now, now_source):
    """Write the cohort's progress file and any new per-cell look (write-once; ledger looks_a1.json, rebuilt from the look
    files when lost). A supplied clock never spends a look. -> summary entry."""
    out = Path(out)
    ledger_path = out / "looks_a1.json"
    ledger = R._ledger(ledger_path)
    mine = ledger.get(cohort) if isinstance(ledger.get(cohort), dict) else {}
    safe = _safe(cohort)
    for path in out.glob(f"dota_release_a1_{safe}_*.json"):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict) and doc.get("kind") == "look" and doc.get("digest") == body_digest(doc):
            entries = mine.setdefault(doc["cell"], [])
            if not any(e.get("look") == doc["look"] for e in entries):
                entries.append({"look": doc["look"], "decided": doc["thresholds"][0]["value"]["decided"],
                                "verdict": doc["verdict"], "at": doc["generated_at"], "file": path.name, "rebuilt": True})
                entries.sort(key=lambda e: e["look"])
    progress, looks = evaluate_cohort(rows, cohort, now, mine, now_source)
    for ldoc in looks:
        if now_source != "wall_clock":
            continue                                         # preview only: the progress file shows it, no look spent
        name = f"dota_release_a1_{safe}_{_safe(ldoc['cell'])}_{ldoc['look']}.json"
        with open(out / name, "x", encoding="utf-8") as f:
            f.write(json.dumps(ldoc, indent=1, allow_nan=False, default=str))
        mine.setdefault(ldoc["cell"], []).append({"look": ldoc["look"], "decided": ldoc["thresholds"][0]["value"]["decided"],
                                                  "verdict": ldoc["verdict"], "at": ldoc["generated_at"], "file": name})
    if now_source != "wall_clock" and looks:
        progress["note_preview"] = "Supplied clock: no look spent."
        progress["digest"] = body_digest({k: v for k, v in progress.items() if k != "digest"})
    ledger[cohort] = mine
    R._atomic(ledger_path, ledger)
    R._atomic(out / f"dota_release_a1_{safe}_progress.json", progress)
    return {"protocol": PROTOCOL_A1, "model_version": progress["cohort"]["model_version"],
            "K_evaluable_cells": progress["K_evaluable_cells"],
            "cells": {c: {"verdict": v["verdict"], "look": v.get("look"), "counts": v["counts"]} for c, v in progress["cells"].items()},
            "file": f"dota_release_a1_{safe}_progress.json"}
