"""cf-1 golden replay (review 2026-12-03, finding: "the NBA byte-identical proof holds by construction"): the served
pipeline of ONE source tree run on a subset of the saved Dec 2 boards, for a byte comparison between origin/main a11d011d
(the frozen golden, sports/tests/fixtures/cf1_golden_a11d011d.json) and this branch. Inputs are the boards' own forecasts
(fc), quotes, market blocks (mk) and events (player names replaced by "P"; ids as served); the cal-mi weights are the
live cal-mi-1:5e7d051ab310e797 parameters reconstructed from the served chances (max error < 1e-6; NFL pass_yds = the
identity, as served). No CS2 / LoL module is imported (test_sports_isolation); the workspace record and the card are
replayed in tests/test_cf1_golden_records_1203.py from the compact quotes this produces.

run(board, weights, root) -> {"quotes", "marks", "grade_marks", "cal_quotes", "shown", "gradecheck", "grades",
"recent"}: snapshots.guard_row (calibrated -> cal-mi -> quote_x -> side_hold / mark_quote) -> compact_quote;
grade_rules.marks_of + write_grade_marks; write_cal_index (cal.json quotes + shown.db rows); gradecheck.score_rows on the
own-forecast quotes (the board's cal-mi chance as the scored chance); results_public.grades / recent on one settled row
per shown.db forecast. Used by the golden generator against origin/main too, so it reads only APIs main has."""
import hashlib
import inspect
import json
import sqlite3


def _full_q(q):
    m = q.get("m") or [None, None]
    d = q.get("d") or [None, None]
    sides = []
    for i, s in enumerate(("over", "under")):
        sd = {"side": s, "offered": bool(q["o"][i]), "multiplier": m[i]}
        if q.get("k") and i == 0:
            sd.update(price_format="exchange_yes_no", bid=q["k"][0], ask=q["k"][1])
        elif q.get("d"):
            sd.update(price_format="decimal", price=d[i])
        sides.append(sd)
    f = {"platform": q["p"], "record_id": q["r"], "line": q["l"], "forecast_id": q["f"], "variant": q["v"],
         "last_seen_at": q["t"], "source_updated_at": q["su"], "gradable": bool(q["g"]), "sides": sides}
    for a, b in (("lr", "line_read"), ("nf", "no_fc"), ("sc", "sc")):
        if q.get(a):
            f[b] = q[a]
    return f


def _fcs(board):
    return {fid: {"forecast_id": fid, "model_version": f.get("m"), "kind": f.get("k"), "p_over": f.get("po"),
                  "p_under": f.get("pu"), "p_push": f.get("pp"), "projection_mean": f.get("mu"), "line": f.get("ln"),
                  "forecast_at": f.get("at"), "detail": {"interval": f.get("iv")}} for fid, f in board["fc"].items()}


def _bit(s):
    return int(hashlib.sha256(s.encode()).hexdigest(), 16) % 2


def run(board, weights, root):
    from sports import board_view, grade_rules, results_public, snapshots
    from sports.model import cal, gradecheck, shown
    p = cal.weights_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(weights), encoding="utf-8")
    cal.reset_cache()
    lg, now = board["league"], board["built_at"]
    fcs = _fcs(board)
    rows, markets = [], []
    for m in board["markets"]:
        row = {"key": m["k"], "event_id": m["e"], "player_id": m["pid"], "player": "P", "stat": m["st"],
               "quotes": [_full_q(q) for q in m["q"]], "kalshi": [_full_q(q) for q in m.get("kn") or []],
               "alternates": [], "market": m.get("mk")}
        snapshots.guard_row(lg, row, fcs, None, now)
        rows.append(row)
        markets.append(dict(m, q=[snapshots.compact_quote(q) for q in row["quotes"]],
                            kn=[snapshots.compact_quote(q) for q in row["kalshi"]]))
    out = {"quotes": [{"q": m["q"], "kn": m["kn"]} for m in markets], "marks": grade_rules.marks_of(rows)}
    out["grade_marks"] = snapshots.write_grade_marks(root / lg, {"league": lg}, rows)
    snapshots.write_cal_index(root / lg, {"league": lg, "built_at": now}, [dict(r, kalshi_near=[]) for r in rows])
    out["cal_quotes"] = json.loads((root / lg / "cal.json").read_text(encoding="utf-8"))["quotes_by_record"]
    srows = []
    if shown.path().exists():
        con = sqlite3.connect(shown.path())
        srows = [list(r)[:-1] for r in con.execute("SELECT * FROM shown WHERE league = ? ORDER BY forecast_id", (lg,))]
        con.close()
    out["shown"] = srows
    gro, calq = [], {}
    for row in rows:
        for q in row["quotes"]:
            f = fcs.get(q.get("forecast_id") or "")
            if not f or f.get("kind") != "scout" or f.get("p_over") is None:
                continue
            rid = q["record_id"]
            mk = board_view.market_at(row.get("market"), rid, q["line"])
            gro.append({"fid": rid, "league": lg, "stat": row["stat"], "po": f["p_over"], "pu": f["p_under"],
                        "pp": f["p_push"] or 0.0, "mean": f["projection_mean"], "line": q["line"],
                        "value": q["line"] + (1.0 if _bit(rid) else -1.0), "status": "win",
                        "pm": cal.market_chance(mk), "event": row["event_id"], "variant": q["variant"], "l10": None,
                        "iv": None})
            if q.get("cal"):
                calq[rid] = q["cal"]["po"] / (q["cal"]["po"] + q["cal"]["pu"])
    kw = {}
    if "cf1" in inspect.signature(gradecheck.score_rows).parameters:     # this branch: the board's cf-1 letter
        sl = cal.status_lists(weights["params"], prefix=lg + ":")
        kw["cf1"] = {"identity_fallback": sl["identity_fallback"], "on_flag": sl["on_flag"]}
    gradecheck.score_rows(gro, calq, **kw)
    out["gradecheck"] = [{k: r[k] for k in ("fid", "lean", "letter", "p_lean", "shown", "n4", "chance", "letter_raw",
                                            "cf1") if k in r} for r in gro]
    fbm = shown.fallback_many([r[0] for r in srows]) if hasattr(shown, "fallback_many") else {}
    rr = []
    for s in srows:
        f = fcs[s[0]]
        oc = "over" if _bit(s[0]) else "under"
        r = {"forecast_id": s[0], "model": "sm-1", "event_id": "e", "player_id": s[0], "stat": s[2], "line": s[3],
             "mean": f["projection_mean"], "p_over": s[4], "p_under": s[5], "p_push": s[6], "research_only": True,
             "forecast_at": f["forecast_at"], "actual": None, "platforms": ["underdog"],
             "settled_at": "2026-12-03T06:00:00Z", "status": "settled", "outcome": oc, "error": None}
        if s[0] in fbm:
            r["calfb"] = fbm[s[0]]
        r["lean"] = results_public.lean_side(r)
        r["lean_result"] = None if not r["lean"] else ("win" if oc == r["lean"] else "loss")
        if r["lean"]:
            rr.append(r)
    out["grades"] = results_public.grades(rr, lg)
    out["recent"] = results_public.recent(rr, league=lg, n=10 ** 6)
    return out


def production_containment(monkeypatch):
    """The shipped letter containment (committed seed + OWNER_RELEASE, ct-1b: NBA + NFL letters released) instead of the
    conftest's legacy test state, so the replay letters what members see. Same call in the generator and the test."""
    import importlib.util
    from sports import containment
    spec = importlib.util.find_spec("sports.containment")
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)
    monkeypatch.setattr(containment, "DEFAULT_PATH", fresh.DEFAULT_PATH)
    monkeypatch.setattr(containment, "OWNER_RELEASE", fresh.OWNER_RELEASE)
    for k in ("SPORTS_CHANCE_CAL", "NBA_ASSISTS_CAL2", "SPORTS_CAL_STABLE_FIT", "NBA_MVLEAN1_FROM", "SPORTS_PP_SIDE_HOLD",
              "SPORTS_PP_ONESIDED", "NBA_BEST_PROP", "SPORTS_CONTAIN_NBA", "SPORTS_CONTAIN_NFL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SPORTS_CAL_MI", "1")
    containment.reset_cache()
