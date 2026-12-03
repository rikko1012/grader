"""n4s-1 + NBA push conditioning (Codex decision 2026-12-03 item 1; contract logs/props_1202/coordination.txt).

  - push: an NBA whole line (model push chance pp > 0) leans, grades and measures its edge on P(side | no push) =
    p / (1 - pp), model AND market together; x["pl"] stays the unconditional shown chance, x["pp"] names the push used
  - N4 split (NBA): an offered model side with edge <= 0 keeps its lean (x["ln"]) with x["pe"] False, x["n4"] "n4s-1",
    grade "Lean" (never a letter), confidence max 2, a sort key below every positive-edge row, 0U on the hub, never an
    Auto-build / classic slip-pool leg; a positive-edge row is unchanged apart from the added pe / n4 fields
  - every other league and every NBA half line: the x of origin/main a11d011d, key for key (ref_signal_a11d011d)
"""
import json
import random
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from sports import board_view, grade_rules, picks
from sports.slips import pool
from sports.tests import ref_signal_a11d011d as ref

L10 = [5, 5, 0, 10]                                    # 10 games, no l10_contra for either side
ADDED = ("n4", "pe", "pp")


def _strip(x):
    return {k: v for k, v in x.items() if k not in ADDED}


# ------------------------------------------------------------------------------------------------ push conditioning
def test_whole_number_nba_quote_leans_over_on_the_no_push_chance():
    po, pu, pp = 0.49, 0.46, 0.05
    main, _ = board_view.quote_x("nba", "points", po, pu, 20.4, 20.0, None, L10)          # main: no model_pp passed
    assert main["ln"] is None and "gr" not in main                                        # neither side above 50%
    x, code = board_view.quote_x("nba", "points", po, pu, 20.4, 20.0, None, L10, model_pp=pp)
    assert code is None and x["ln"] == "over"
    assert x["pl"] == 0.49                                 # the shown (unconditional) chance - never inflated
    assert x["pp"] == 0.05 and x["n4"] == "n4s-1"
    assert "pe" not in x                                   # no market chance at this line: no edge either way
    assert x["gr"] == board_view.research_grade(po / (1 - pp)) == "Lean"     # banded from 0.5158
    # a band the conditional chance reaches: 0.52 / 0.43 / 0.05 -> 0.5474 = C (unconditional 0.52 would be Lean)
    x2, _ = board_view.quote_x("nba", "points", 0.52, 0.43, 20.4, 20.0, None, L10, model_pp=0.05)
    assert x2["ln"] == "over" and x2["gr"] == "C" and board_view.research_grade(0.52) == "Lean"


def test_push_conditioning_reads_the_market_on_the_same_basis():
    # model 0.49 / 0.46 / 0.05 -> 0.5158 Over; market 0.48 / 0.47 / 0.05 -> 0.5053 Over: edge +1.05 pts (conditional)
    mkc = {"po": 0.48, "pu": 0.47, "pp": 0.05, "n": 3}
    x, _ = board_view.quote_x("nba", "points", 0.49, 0.46, 20.4, 20.0, mkc, L10, model_pp=0.05)
    assert x["ln"] == "over" and x["pe"] is True
    assert x["e"] == round(100 * (0.49 / 0.95 - 0.48 / 0.95), 3)
    assert x["g"] == round(100 * (0.49 / 0.95 - 0.48 / 0.95), 2)
    # a two-way market view without pp is already conditional: read as po / (po + pu) = itself
    x3, _ = board_view.quote_x("nba", "points", 0.49, 0.46, 20.4, 20.0, {"po": 0.505, "pu": 0.495, "n": 3}, L10,
                               model_pp=0.05)
    assert x3["e"] == round(100 * (0.49 / 0.95 - 0.505), 3)


def test_nba_half_line_is_identical_to_main():
    rnd = random.Random(1203)
    for _ in range(3000):
        po = rnd.uniform(0.05, 0.95)
        pu = 1 - po
        line = rnd.randint(0, 40) + 0.5
        mu = None if rnd.random() < 0.1 else line + rnd.uniform(-6, 6)
        mkc = None if rnd.random() < 0.2 else {"po": (m := rnd.uniform(0.2, 0.8)), "pu": 1 - m, "pp": 0.0,
                                                 "n": rnd.choice([1, 2, 3])}
        l10 = [rnd.randint(0, 10), 0, 0, 10]
        l10[1] = 10 - l10[0]
        old = ref.signal(po, pu, mu, line, mkc, l10)
        new = board_view.signal(po, pu, mu, line, mkc, l10, league="nba", model_pp=0.0)
        assert "pp" not in new
        if old["ln"] is None and new["ln"] is not None:        # only the N4 split may differ: a kept side, pe False
            assert new["pe"] is False
            continue
        assert _strip(new) == old


@pytest.mark.parametrize("league", ["nfl", None, "soccer"])
def test_other_leagues_give_mains_signal_byte_for_byte(league):
    rnd = random.Random(7)
    for _ in range(3000):
        pp = rnd.choice([0.0, rnd.uniform(0.01, 0.2)])
        po = rnd.uniform(0.0, 1 - pp)
        pu = 1 - pp - po
        line = rnd.randint(0, 40) + rnd.choice([0.0, 0.5])
        mu = None if rnd.random() < 0.1 else line + rnd.uniform(-6, 6)
        mkc = None if rnd.random() < 0.2 else {"po": (m := rnd.uniform(0.2, 0.8)) * (1 - pp), "pu": (1 - m) * (1 - pp),
                                                 "pp": pp, "n": rnd.choice([1, 2, 3])}
        iv = None if rnd.random() < 0.5 else [line - rnd.uniform(0, 30), line + rnd.uniform(0, 30)]
        old = ref.signal(po, pu, mu, line, mkc, L10, iv)
        new = board_view.signal(po, pu, mu, line, mkc, L10, iv, league=league, model_pp=pp)
        assert json.dumps(new, sort_keys=True) == json.dumps(old, sort_keys=True)


def test_nfl_quote_x_unchanged_with_a_push_chance():
    mkc = {"po": 0.45, "pu": 0.5, "pp": 0.05, "n": 3}
    a, _ = board_view.quote_x("nfl", "rec_yds", 0.49, 0.46, 40.5, 40.0, mkc, L10)
    b, _ = board_view.quote_x("nfl", "rec_yds", 0.49, 0.46, 40.5, 40.0, mkc, L10, model_pp=0.05)
    assert a == b


# ------------------------------------------------------------------------------------------------ N4 split
def _restored():
    # Over 0.60 vs market 0.62 (half line): main drops the lean (N4); n4s-1 keeps it with no positive edge
    return board_view.quote_x("nba", "points", 0.60, 0.40, 22.0, 20.5, {"po": 0.62, "pu": 0.38, "pp": 0.0, "n": 3}, L10,
                              platform="prizepicks", model_pp=0.0)


def test_nba_edge_le_zero_keeps_its_lean_as_a_lean_with_no_letter():
    x, code = _restored()
    assert code is None
    assert x["ln"] == "over" and x["pe"] is False and x["n4"] == "n4s-1"
    assert x["gr"] == "Lean"                               # band of 0.60 would be A: no letter without a positive edge
    assert x["e"] == -2.0 and x["c"] <= 2
    assert "market prices the lean side at least as high (max 2)" in x["cw"]
    old = ref.signal(0.60, 0.40, 22.0, 20.5, {"po": 0.62, "pu": 0.38, "pp": 0.0, "n": 3}, L10)
    assert old["ln"] is None                               # main: no lean at all
    # exactly zero edge is not positive either
    z, _ = board_view.quote_x("nba", "points", 0.60, 0.40, 22.0, 20.5, {"po": 0.60, "pu": 0.40, "n": 3}, L10)
    assert z["ln"] == "over" and z["pe"] is False and z["gr"] == "Lean"


def test_symmetric_for_under():
    x, _ = board_view.quote_x("nba", "points", 0.35, 0.65, 18.0, 20.5, {"po": 0.30, "pu": 0.70, "n": 3}, L10)
    assert x["ln"] == "under" and x["pe"] is False and x["gr"] == "Lean"
    y, _ = board_view.quote_x("nba", "points", 0.35, 0.65, 18.0, 20.5, {"po": 0.40, "pu": 0.60, "n": 3}, L10)
    assert y["ln"] == "under" and y["pe"] is True and y["gr"] == "A"


def test_restored_rows_rank_below_every_positive_edge_row():
    restored = board_view.signal(0.60, 0.40, 22.0, 20.5, {"po": 0.601, "pu": 0.399, "n": 3}, L10, league="nba")
    single = board_view.signal(0.60, 0.40, 22.0, 20.5, {"po": 0.59, "pu": 0.41, "n": 1}, L10, league="nba")
    big = board_view.signal(0.90, 0.10, 30.0, 20.5, {"po": 0.50, "pu": 0.50, "n": 3}, L10, league="nba")
    assert restored["pe"] is False and single["pe"] is True and big["pe"] is True
    assert restored["s"] < single["s"] and restored["s"] < big["s"]
    worst_positive = 0.0001 - board_view.SORT_PENALTY      # a tiny positive edge with the single-source penalty
    best_restored = 0.0 - board_view.N4_SORT_PENALTY
    assert best_restored < worst_positive - 100            # edges stay within +-100 points


def test_nfl_edge_le_zero_still_has_no_lean():
    x, _ = board_view.quote_x("nfl", "rec_yds", 0.60, 0.40, 45.0, 40.5, {"po": 0.62, "pu": 0.38, "n": 3}, L10)
    assert x.get("ln") is None and "pe" not in x and "n4" not in x


def test_positive_edge_nba_row_unchanged_apart_from_added_fields():
    mkc = {"po": 0.52, "pu": 0.48, "pp": 0.0, "n": 3}
    old = ref.signal(0.60, 0.40, 22.0, 20.5, mkc, L10)
    new = board_view.signal(0.60, 0.40, 22.0, 20.5, mkc, L10, league="nba", model_pp=0.0)
    assert new["pe"] is True and new["n4"] == "n4s-1" and _strip(new) == old


def test_l10_contra_now_reads_a_restored_lean():
    # main: N4 dropped the lean, so the L10 rule had nothing to contradict; n4s-1 keeps the side -> the rule applies
    x, code = board_view.quote_x("nba", "points", 0.60, 0.40, 22.0, 20.5, {"po": 0.62, "pu": 0.38, "n": 3}, [3, 7, 0, 10])
    assert code == "l10_contra" and x["b"] == "l10_contra"


def test_cap3_reads_the_market_side_conditionally_on_a_whole_line():
    # book line 20 (not pick'em): market 0.63 / 0.32 / 0.05 -> Over 0.663 conditional (> 0.65: held); main read 0.63
    mkc = {"po": 0.63, "pu": 0.32, "pp": 0.05, "n": 3}
    x, _ = board_view.quote_x("nba", "points", 0.66, 0.29, 22.0, 20.0, mkc, L10, platform="fanduel", model_pp=0.05)
    assert x["b"] == "cap"
    old, _ = board_view.quote_x("nba", "points", 0.66, 0.29, 22.0, 20.0, mkc, L10, platform="fanduel")
    assert old.get("b") is None and old["ln"] == "over"


# ------------------------------------------------------------------------------------------------ stake / slips / picks
def test_grade_marks_carry_the_restored_side_and_letter_for_reads_lean(monkeypatch):
    x, _ = _restored()
    rows = [{"quotes": [{"record_id": "r1", "platform": "prizepicks", "x": x},
                        {"record_id": "r2", "platform": "prizepicks", "x": {"ln": "over", "gr": "A", "pe": True}}]}]
    marks = grade_rules.marks_of(rows)
    assert marks == {"r1": {"gr": "Lean", "ln": "over", "pe": False, "n4": "n4s-1"}}
    monkeypatch.setattr(grade_rules, "marks", lambda lg: marks)
    assert grade_rules.letter_for("nba", "r1", "over", "A") == "Lean"
    assert grade_rules.letter_for("nba", "r1", "under", "A") == "A"       # another side is not this mark
    assert grade_rules.letter_for("nba", "r2", "over", "A") == "A"


def test_tracked_pick_letter_matches_the_board_on_a_whole_line(monkeypatch):
    monkeypatch.setattr(grade_rules, "marks", lambda lg: {})
    fc = SimpleNamespace(p_over=0.52, p_under=0.43, p_push=0.05, model_version="sm-1", line=20.0, projection_mean=20.6,
                         stat="points", forecast_id="f1")
    assert picks.research_grade(fc, "over", "nba") == "C"          # = the board: 0.52 / 0.95 = 0.547
    shown = {"p_over": 0.52, "p_under": 0.43, "p_push": 0.05}
    assert picks.research_grade(fc, "over", "nba", shown) == "C"


def test_classic_slip_pool_lean_rule_is_push_conditional_for_nba_only():
    assert pool.lean_mismatch(0.49, 0.46, 20.6, 20.0, "over", "nba", 0.05) is None
    assert pool.lean_mismatch(0.49, 0.46, 20.6, 20.0, "over", "nfl", 0.05) is not None
    assert pool.lean_mismatch(0.49, 0.46, 20.6, 20.0, "over") is not None      # main's call shape: unchanged


def _ws_doc(x):
    fc = {"f1": {"po": 0.60, "pu": 0.40, "pp": 0.0, "mu": 22.0, "m": "sm-1", "at": "2026-12-03T00:00:00Z"}}
    ev = {"ev1": {"start_utc": "2026-12-03T23:00:00Z", "home": {"abbr": "NYK", "team_id": "t1"},
                  "away": {"abbr": "BOS", "team_id": "t2"}}}
    m = {"e": "ev1", "k": "nba:ev1|p1|points|full_game", "st": "points", "pid": "nba:player:espn:1", "n": "A Player",
         "tm": "NYK", "tid": "t1", "mk": {"l": 20.5, "c": {"po": 0.62, "pu": 0.38, "pp": 0.0, "n": 3}, "at": {}}}
    q = {"r": "r1", "p": "prizepicks", "l": 20.5, "o": [1, 1], "t": "2026-12-03T20:00:00Z", "f": "f1", "x": x}
    return {"fc": fc, "events": ev, "stats": {"points": "Points"}}, m, q


def test_hub_record_gives_a_restored_lean_0u_and_auto_build_leaves_it_out(monkeypatch):
    import slip_quality
    import units_all
    import workspace_sports as ws
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    x, _ = _restored()
    doc, m, q = _ws_doc(x)
    rec, _ = ws.record_of("nba", doc, m, q, {})
    s = rec["scout"]
    assert s["side"] == "over" and s["grade"] == "Lean"
    assert s["units"] == 0 and units_all.model_units(s) == 0 and not units_all.staked(s)
    assert s["stake_reason"] == board_view.N4_STAKE_TEXT == ws.N4_STAKE_TEXT
    assert slip_quality.exclusion(rec, datetime(2026, 12, 3, 21, tzinfo=timezone.utc), None, True) == "grade"
    # the same row with a positive edge keeps the ua-1 stake of its letter
    xp = dict(x, pe=True, gr="A")
    rec2, _ = ws.record_of("nba", doc, m, dict(q, x=xp), {})
    assert rec2["scout"]["units"] == 1.0


# ------------------------------------------------------------------------------------------------ JS mirror
def test_table_js_lean_mirror_matches_the_server():
    root = Path(__file__).resolve().parents[2]
    js = r"""
const R = require(process.argv[1]);
const out = [];
for (const c of JSON.parse(require("fs").readFileSync(0, "utf8")))
  out.push(R.leanOf({po: c[0], pu: c[1], pp: c[2], mu: c[3]}, c[4], c[5]));
console.log(JSON.stringify(out));
"""
    rnd = random.Random(3)
    cases = []
    for _ in range(2000):
        pp = rnd.choice([0.0, rnd.uniform(0.01, 0.15)])
        po = rnd.uniform(0.3, 0.7) * (1 - pp)
        line = float(rnd.randint(0, 30)) + (0.5 if pp == 0 else 0.0)
        cases.append([po, 1 - pp - po, pp, line + rnd.uniform(-3, 3), line, rnd.choice(["nba", "nfl", None])])
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    res = subprocess.run(["node", "-e", js, str(root / "web" / "sports" / "table.js")], input=json.dumps(cases),
                         capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    got = json.loads(res.stdout)
    for c, g in zip(cases, got):
        po, pu = board_view.side_chances(c[5], c[0], c[1], c[2])
        assert g == board_view.lean_of(po, pu, c[3], c[4]), c


def test_table_js_prop_row_nba_paths_match_the_server():
    """propRow with an NBA event id: a server n4s-1 x keeps the side (posEdge false, no noLean); a whole line without a
    server x leans and measures its edge on the conditional basis, as board_view.signal; NFL keeps main's no-lean."""
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    root = Path(__file__).resolve().parents[2]
    js = r"""
const R = require(process.argv[1]);
const T = "2026-12-03T20:59:00Z", NOW = Date.parse("2026-12-03T21:00:00Z");
const fc = {f1: {id: "f1", m: "sm-1", mu: 20.4, po: 0.49, pu: 0.46, pp: 0.05, at: T}};
const mk = {l: 20, c: {po: 0.48, pu: 0.47, pp: 0.05, n: 3, used: ["a", "b", "c"]}, at: {}};
const row = (e, x) => {
  const m = {k: "k1", pid: "p1", n: "A Player", tm: "NYK", st: "points", e: e, ev: {start_utc: "2026-12-03T23:00:00Z", status: "scheduled"},
             mk: mk, q: [{r: "r1", p: "prizepicks", l: 20, o: [1, 1], t: T, f: "f1", x: x}], kn: []};
  const r = R.propRow(m, m.q[0], {fc: fc, view: {}, now: NOW});
  return {lean: r.lean, edge: r.edge, noLean: r.noLean || null, posEdge: r.posEdge === undefined ? null : r.posEdge,
          grade: r.grade || null, mLean: r.mLean};
};
console.log(JSON.stringify({
  nba_no_x: row("nba:espn:1", undefined),
  nfl_no_x: row("nfl:espn:1", undefined),
  nba_x_n4: row("nba:espn:1", {ln: "over", v: "cf-2", n: 3, pl: 0.49, pp: 0.05, e: -1.0, s: -401.0, c: 2, cw: [],
                               gr: "Lean", pe: false, n4: "n4s-1"}),
}));
"""
    res = subprocess.run(["node", "-e", js, str(root / "web" / "sports" / "table.js")], capture_output=True, text=True,
                         timeout=60)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    sig = board_view.signal(0.49, 0.46, 20.4, 20.0, {"po": 0.48, "pu": 0.47, "pp": 0.05, "n": 3}, None, league="nba",
                            model_pp=0.05)
    a = out["nba_no_x"]
    assert a["lean"] == sig["ln"] == "over" and abs(a["edge"] - sig["e"]) < 1e-3
    assert abs(a["mLean"] - 0.48 / 0.95) < 1e-9
    assert out["nfl_no_x"]["lean"] is None                     # unconditional 0.49: no side (main's rule)
    b = out["nba_x_n4"]
    assert b["lean"] == "over" and b["posEdge"] is False and b["noLean"] is None and b["grade"] == "Lean"
    assert abs(b["mLean"] - 0.48 / 0.95) < 1e-9 and b["edge"] == -1.0


def test_push_steps_name_the_no_push_chance_and_the_cap_rank_puts_n4s1_with_unlettered_sides():
    import workspace_sports as ws
    x = board_view.signal(0.55, 0.38, 22.0, 20.0, None, L10, league="nba", model_pp=0.07)
    assert x["pl"] == 0.55 and "Grader chance if no push >= 55%" in x["cw"]        # 0.55 / 0.93 = 0.591
    assert "Grader chance >= 55%" not in x["cw"]
    h = board_view.signal(0.56, 0.44, 22.0, 20.5, None, L10, league="nba", model_pp=0.0)
    assert "Grader chance >= 55%" in h["cw"]                                       # half line: main's wording
    xr, _ = _restored()
    doc, m, q = _ws_doc(xr)
    assert ws._sided_rank(doc, m, q) == 2                       # n4s-1 side (0U) leaves the cap before stake-carrying Leans
    xl = dict(xr, pe=True)
    assert ws._sided_rank(doc, m, dict(q, x=xl)) == 1
