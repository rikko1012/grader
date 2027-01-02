"""n4s-1 + NBA push conditioning (Codex decision 2026-12-03 item 1; contract logs/props_1202/coordination.txt).

  - push: an NBA whole line (model push chance pp > 0) leans, grades and measures its edge on P(side | no push) =
    p / (1 - pp), model AND market together; x["pl"] stays the raw unconditional P(win), x["pp"] names the push used
  - pb-2 display basis (Codex decision 2026-12-03 A): x["pbasis"] on every NBA signal; an "excl_push" row carries the
    printed chance x["pd"] (excluding pushes, the basis its letter reads) and the raw P(loss) x["plo"]; pb-1 rows are
    shown as Lean (gr0 keeps the band letter), 0U, never a leg
  - N4 split (NBA): an offered model side with edge <= 0 keeps its lean (x["ln"]) with x["pe"] False, x["n4"] "n4s-1",
    grade "Lean" (never a letter), confidence max 2, a sort key below every positive-edge row, 0U on the hub, never an
    Auto-build / classic slip-pool leg; a positive-edge row is unchanged apart from the added pe / n4 fields
  - every other league and every NBA half line: the x of origin/main a11d011d, key for key (ref_signal_a11d011d)
"""
import json
import random
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from sports import board_view, containment, grade_rules, picks
from sports.slips import pool
from sports.tests import ref_signal_a11d011d as ref

L10 = [5, 5, 0, 10]                                    # 10 games, no l10_contra for either side
SHIPPED_RELEASE = dict(containment.OWNER_RELEASE)       # read at import, before sports/tests/conftest clears it
ADDED = ("n4", "pe", "pp", "pbasis", "pd", "plo")


def _strip(x):
    return {k: v for k, v in x.items() if k not in ADDED}


# ------------------------------------------------------------------------------------------------ push conditioning
def test_whole_number_nba_quote_leans_over_on_the_no_push_chance():
    po, pu, pp = 0.49, 0.46, 0.05
    main, _ = board_view.quote_x("nba", "points", po, pu, 20.4, 20.0, None, L10)          # main: no model_pp passed
    assert main["ln"] is None and "gr" not in main                                        # neither side above 50%
    x, code = board_view.quote_x("nba", "points", po, pu, 20.4, 20.0, None, L10, model_pp=pp)
    assert code is None and x["ln"] == "over"
    assert x["pl"] == 0.49 and x["plo"] == 0.46            # raw P(win) / P(loss), unconditional - never inflated
    assert x["pp"] == 0.05 and x["n4"] == "n4s-1"
    assert x["pbasis"] == "excl_push" and x["pd"] == round(0.49 / 0.95, 4)     # pb-2: the printed chance
    assert "pe" not in x                                   # no market chance at this line: no edge either way
    assert x["gr"] == board_view.research_grade(po / (1 - pp)) == "Lean"     # banded from 0.5158
    # a band the conditional chance reaches: 0.52 / 0.43 / 0.05 -> 0.5474 = C (unconditional 0.52 would be Lean): pb-1
    # shows it as a Lean, the band letter kept in gr0 (Codex decision A: the display alone authorizes no stake). pb-1
    # limit: a Lean on the same side on both bases keeps main's stake - no pb (0U) marker
    x2, _ = board_view.quote_x("nba", "points", 0.52, 0.43, 20.4, 20.0, None, L10, model_pp=0.05)
    assert x2["ln"] == "over" and x2["gr"] == "Lean" and x2["gr0"] == "C" and "pb" not in x2
    assert x2["mw"] == board_view.PB_WHY and board_view.research_grade(0.52) == "Lean"
    # the same C band with NO side on the unconditional basis (0.50 is not above 50%): pb-1 0U
    x3, _ = board_view.quote_x("nba", "points", 0.50, 0.42, 20.4, 20.0, None, L10, model_pp=0.08)
    assert x3["ln"] == "over" and x3["gr"] == "Lean" and x3["gr0"] == "C" and x3["pb"] is True and x3["pd"] == 0.5435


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
    fc = SimpleNamespace(p_over=0.56, p_under=0.40, p_push=0.04, model_version="sm-1", line=20.0, projection_mean=20.6,
                         stat="points", forecast_id="f1")
    assert picks.research_grade(fc, "over", "nba") == "B"          # = the board: 0.56 / 0.96 = 0.583 (C at 0.56 raw)
    shown = {"p_over": 0.56, "p_under": 0.40, "p_push": 0.04}
    assert picks.research_grade(fc, "over", "nba", shown) == "B"
    # pb-1: a band only the no-push basis reaches is the board's Lean (x.gr) - with or without the board's marks file
    fc2 = SimpleNamespace(p_over=0.52, p_under=0.43, p_push=0.05, model_version="sm-1", line=20.0, projection_mean=20.6,
                          stat="points", forecast_id="f2")
    assert picks.research_grade(fc2, "over", "nba") == "Lean"      # 0.547 = C only excluding pushes; 0.52 = Lean
    assert picks.research_grade(fc2, "over", "nba", {"p_over": 0.52, "p_under": 0.43, "p_push": 0.05}) == "Lean"


def test_classic_slip_pool_lean_rule_is_push_conditional_for_nba_only():
    assert pool.lean_mismatch(0.49, 0.46, 20.6, 20.0, "over", "nba", 0.05) is None
    assert pool.lean_mismatch(0.49, 0.46, 20.6, 20.0, "over", "nfl", 0.05) is not None
    assert pool.lean_mismatch(0.49, 0.46, 20.6, 20.0, "over") is not None      # main's call shape: unchanged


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
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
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
          grade: r.grade || null, mLean: r.mLean, pLean: r.pLean, pushP: r.pushP === undefined ? null : r.pushP};
};
console.log(JSON.stringify({
  nba_no_x: row("nba:espn:1", undefined),
  nfl_no_x: row("nfl:espn:1", undefined),
  nba_x_n4: row("nba:espn:1", {ln: "over", v: "cf-2", n: 3, pl: 0.49, pp: 0.05, e: -1.0, s: -401.0, c: 2, cw: [],
                               gr: "Lean", pe: false, n4: "n4s-1", pbasis: "excl_push", pd: 0.5158, plo: 0.46}),
  nba_x_pre_pb2: row("nba:espn:1", {ln: "over", v: "cf-2", n: 3, pl: 0.49, pp: 0.05, e: -1.0, s: -401.0, c: 2, cw: [],
                                    gr: "Lean", pe: false, n4: "n4s-1"}),
}));
"""
    res = subprocess.run(["node", "-e", js, str(root / "web" / "sports" / "table.js")], capture_output=True, text=True, encoding="utf-8",
                         timeout=60)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    sig = board_view.signal(0.49, 0.46, 20.4, 20.0, {"po": 0.48, "pu": 0.47, "pp": 0.05, "n": 3}, None, league="nba",
                            model_pp=0.05)
    a = out["nba_no_x"]
    assert a["lean"] == sig["ln"] == "over" and abs(a["edge"] - sig["e"]) < 1e-3
    # pb-2 (Codex decision A): the row prints excluding pushes - Grader 0.49 / 0.95, Market 0.48 / 0.95 - one basis
    assert abs(a["mLean"] - 0.48 / 0.95) < 1e-9 and abs(a["pLean"] - 0.49 / 0.95) < 1e-9 and a["pushP"] == 0.05
    assert out["nfl_no_x"]["lean"] is None                     # unconditional 0.49: no side (main's rule)
    b = out["nba_x_n4"]
    assert b["lean"] == "over" and b["posEdge"] is False and b["noLean"] is None and b["grade"] == "Lean"
    assert abs(b["mLean"] - 0.48 / 0.95) < 1e-9 and b["edge"] == -1.0 and abs(b["pLean"] - 0.5158) < 1e-9
    old = out["nba_x_pre_pb2"]                                 # a board built before pb-2 (x.pp, no x.pbasis): as given
    assert old["pushP"] is None and old["pLean"] == 0.49 and abs(old["mLean"] - 0.48) < 1e-9


# ------------------------------------------------------------------------------------------------ review 2026-12-03
# pb-1 (finding 2; Codex decision 2026-12-03 A): a side / letter that exists only on the no-push basis is shown as a Lean
# (gr0 keeps the band letter), carries no stake and is never a leg; pb-2 prints its chance excluding pushes.
BONES = dict(po=0.3673, pu=0.463, pp=0.1698, mu=3.7, line=4.0, mkc={"po": 0.3725, "pu": 0.4492, "pp": 0.1783, "n": 4})


def test_pb1_marks_a_side_or_letter_that_exists_only_if_no_push():
    c, _ = board_view.quote_x("nba", "points", 0.54, 0.36, 21.0, 20.0, None, L10, model_pp=0.10)
    assert board_view.research_grade(0.54) == "C" and board_view.research_grade(0.54 / 0.90) == "A"
    assert c["gr"] == "Lean" and c["gr0"] == "A" and c["pb"] is True and c["pl"] == 0.54 and c["pd"] == 0.6
    r, _ = board_view.quote_x("nba", "points", 0.49, 0.46, 20.4, 20.0, None, L10, model_pp=0.05)
    assert r["ln"] == "over" and r["pb"] is True                           # the side itself needs the no-push basis
    b, _ = board_view.quote_x("nba", "assists", BONES["po"], BONES["pu"], BONES["mu"], BONES["line"], BONES["mkc"], L10,
                              platform="prizepicks", model_pp=BONES["pp"])
    assert b["ln"] == "under" and b["pe"] is True and b["pb"] is True and b["pl"] == 0.463 and b["gr"] == "Lean"
    same, _ = board_view.quote_x("nba", "points", 0.66, 0.30, 22.0, 20.0, None, L10, model_pp=0.04)
    assert board_view.research_grade(0.66, "nba", "points") == board_view.research_grade(0.66 / 0.96, "nba", "points")
    assert same["ln"] == "over" and "pb" not in same                        # same side, same letter on both bases
    half, _ = board_view.quote_x("nba", "points", 0.56, 0.44, 22.0, 20.5, None, L10, model_pp=0.0)
    nfl, _ = board_view.quote_x("nfl", "rec_yds", 0.52, 0.43, 40.5, 40.0, None, L10, model_pp=0.05)
    n4, _ = _restored()
    assert "pb" not in half and "pb" not in nfl and "pb" not in n4
    assert board_view.push_basis("nba", "points", 0.52, 0.43, 20.4, 20.0, 0.05) is True
    assert board_view.push_basis("nfl", "points", 0.52, 0.43, 20.4, 20.0, 0.05) is False
    assert board_view.push_basis("nba", "points", 0.52, 0.43, 20.4, 20.0, 0.0) is False
    # pb-1 limit: the letter is demoted (push_basis) but the 0U rule needs the stake to depend on the no-push basis
    assert board_view.push_basis_stake("nba", "points", 0.52, 0.43, 20.4, 20.0, 0.05) is False   # Lean on both bases
    assert board_view.push_basis_stake("nba", "points", 0.54, 0.36, 21.0, 20.0, 0.10) is True    # C raw, A excl.
    assert board_view.push_basis_stake("nba", "points", 0.49, 0.46, 20.4, 20.0, 0.05) is True    # no side raw
    assert board_view.push_basis_stake("nba", "points", 0.66, 0.30, 22.0, 20.0, 0.04) is False   # not push_basis


# ------------------------------------------------------------------------------------------------ caller threading (finding 7)
def _gfc(fid, line, po, pu, pp, mu):
    return {"forecast_id": fid, "kind": "scout", "model_version": "sm-1", "line": line, "p_over": po, "p_under": pu,
            "p_push": pp, "projection_mean": mu, "forecast_at": "2026-12-03T20:00:00Z", "detail": {}}


def _grow(league, stat, line):
    q = {"record_id": "r1", "platform": "underdog", "line": line, "variant": "standard", "promotional": False,
         "availability": "open", "sides": [{"side": "over", "offered": True}, {"side": "under", "offered": True}],
         "last_seen_at": "2026-12-03T20:00:00Z", "source_updated_at": None, "gradable": True, "forecast_id": "f1"}
    return {"key": f"{league}:e1|p1|{stat}|full_game", "event_id": f"{league}:e1", "player_id": "p1", "player": "A Player",
            "stat": stat, "quotes": [q], "kalshi": [], "alternates": [], "market": None}


GVIEW = {"lines": {"20": L10 + L10}, "played": 40, "to10": "2026-12-02T00:00:00Z"}


def test_guard_row_threads_the_forecast_push_and_the_calibrated_push(monkeypatch):
    from sports import snapshots
    monkeypatch.setattr(board_view, "calibrated", lambda *a, **k: None)
    row = _grow("nba", "points", 20.0)
    snapshots.guard_row("nba", row, {"f1": _gfc("f1", 20.0, 0.50, 0.42, 0.08, 20.4)}, GVIEW, "2026-12-03T21:00:00Z")
    x = row["quotes"][0]["x"]
    assert x["ln"] == "over" and x["pp"] == 0.08 and x["gr0"] == "C" and x["gr"] == "Lean" and x["pb"] is True   # 0.5435
    # the ca path: the calibrated chance carries its own push chance - that one is used
    monkeypatch.setattr(board_view, "calibrated",
                        lambda *a, **k: {"po": 0.50, "pu": 0.44, "pp": 0.06, "v": "cal-mi-1:t", "raw": [0.52, 0.43, 0.05]})
    row = _grow("nba", "points", 20.0)
    snapshots.guard_row("nba", row, {"f1": _gfc("f1", 20.0, 0.52, 0.43, 0.05, 20.4)}, GVIEW, "2026-12-03T21:00:00Z")
    x = row["quotes"][0]["x"]
    assert x["ln"] == "over" and x["pp"] == 0.06 and x["pl"] == 0.5
    assert x["gr"] == board_view.research_grade(0.50 / 0.94, "nba", "points")


def test_guard_row_nfl_whole_line_is_mains_signal(monkeypatch):
    from sports import snapshots
    monkeypatch.delenv("SPORTS_CONTAIN_NFL", raising=False)            # production: NFL letters released (ct-1b) -
    monkeypatch.setattr(containment, "OWNER_RELEASE", dict(SHIPPED_RELEASE))   # sports/tests/conftest clears it
    containment.reset_cache()
    monkeypatch.setattr(board_view, "calibrated", lambda *a, **k: None)
    row = _grow("nfl", "rec_yds", 20.0)
    snapshots.guard_row("nfl", row, {"f1": _gfc("f1", 20.0, 0.49, 0.46, 0.05, 20.4)}, GVIEW, "2026-12-03T21:00:00Z")
    x = row["quotes"][0]["x"]
    want, _ = board_view.quote_x("nfl", "rec_yds", 0.49, 0.46, 20.4, 20.0, None, L10, raw=(0.49, 0.46), view=GVIEW,
                                 now="2026-12-03T21:00:00Z", platform="underdog")
    assert x["v"] == "cf-2" and x["ln"] is None and "pp" not in x and "pb" not in x, x
    assert json.dumps(x, sort_keys=True) == json.dumps(want, sort_keys=True)


def test_sheet_markets_threads_the_forecast_push(monkeypatch):
    from sports import sheets
    monkeypatch.setattr(board_view, "calibrated", lambda *a, **k: None)
    hist = [{"participation": "played", "values": {"points": v}, "season": 2026, "start_utc": f"2026-11-0{i}T00:00:00Z"}
            for i, v in enumerate((14, 18, 26, 22, 19, 25, 21, 23, 17, 27), 1)]
    row = _grow("nba", "points", 20.0)
    row["quotes"][0]["platform"] = "prizepicks"
    pf = {"forecasts": {"f1": dict(_gfc("f1", 20.0, 0.50, 0.42, 0.08, 20.4), research_only=True, for_revision=None)},
          "forecast_detail": {},
          "markets": [dict(row, position="C", team="NY", stat_label="Points", primary=True, capability="supported")]}
    m, _, _ = sheets.sheet_markets(pf, hist, "prizepicks", {"nba:e1": {"start_utc": "2099-01-01T00:00:00Z"}},
                                   "2026-12-03T21:00:00Z")
    x = m[0]["q"][0]["x"]
    assert x["ln"] == "over" and x["pp"] == 0.08 and x["pb"] is True and x["gr"] == "Lean" and x["gr0"] == "C", x
    assert x["pbasis"] == "excl_push" and x["pd"] == 0.5435


# ------------------------------------------------------------------------------------------------ board, hub (findings 3, 4, 6)
@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_table_js_grader_and_market_cells_share_a_basis_and_no_stake_shows():
    root = Path(__file__).resolve().parents[2]
    js = r"""
const R = require(process.argv[1]);
const T = "2026-12-03T20:59:00Z", NOW = Date.parse("2026-12-03T21:00:00Z");
const fc = {f1: {id: "f1", m: "sm-1", mu: 3.7, po: 0.3673, pu: 0.463, pp: 0.1698, at: T}};
const mk = {l: 4, c: {po: 0.3725, pu: 0.4492, pp: 0.1783, n: 4, used: ["a", "b", "c", "d"]}, at: {}};
const row = (x) => {
  const m = {k: "k1", pid: "p1", n: "Bones Hyland", tm: "LAC", st: "assists", e: "nba:espn:1", ev: {start_utc: "2026-12-03T23:00:00Z", status: "scheduled"},
             mk: mk, q: [{r: "r1", p: "prizepicks", l: 4, o: [1, 1], t: T, f: "f1", x: x}], kn: []};
  const r = R.propRow(m, m.q[0], {fc: fc, view: {}, now: NOW});
  return {lean: r.lean, pLean: r.pLean, mLean: r.mLean, edge: r.edge, ns: R.noStakeKind(r), pushCond: !!r.pushCond,
          shown: r.shown, cell: R.graderChances(r, r.scout)};
};
console.log(JSON.stringify({pb: row(XPB), n4: row(XN4), none: row(undefined), text: R.NO_STAKE_TEXT}));
"""
    xpb, _ = board_view.quote_x("nba", "assists", BONES["po"], BONES["pu"], BONES["mu"], BONES["line"], BONES["mkc"], L10,
                                platform="prizepicks", model_pp=BONES["pp"])
    xn4 = dict(xpb, pe=False, gr="Lean", e=-0.5)
    xn4.pop("pb")
    js = js.replace("XPB", json.dumps(xpb)).replace("XN4", json.dumps(xn4))
    res = subprocess.run(["node", "-e", js, str(root / "web" / "sports" / "table.js")], capture_output=True, text=True, encoding="utf-8",
                         timeout=60)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    pb = out["pb"]
    want = 0.4492 / (0.3725 + 0.4492)                          # pb-2: the market's side excluding pushes
    assert pb["lean"] == "under" and pb["pLean"] == xpb["pd"] == round(0.463 / (1 - 0.1698), 4) and pb["pushCond"]
    assert abs(pb["mLean"] - want) < 1e-9
    assert abs((pb["pLean"] - pb["mLean"]) * 100 - pb["edge"]) < 0.01          # Grader - Market = the edge, one basis
    assert abs(pb["shown"]["pu"] - 0.463 / (1 - 0.1698)) < 1e-9 and pb["shown"]["basis"] == "excl_push"
    assert "Chance excluding pushes · push 17.0%" in pb["cell"] and "U 55.8%" in pb["cell"]
    assert pb["ns"] == "push_basis" and out["n4"]["ns"] == "no_edge" and out["none"]["ns"] is None
    assert out["text"] == {"no_edge": board_view.N4_STAKE_TEXT, "push_basis": board_view.PB_STAKE_TEXT,
                           "grade_only": "No stake on this grade."}         # ga-1 (2026-12-21): = workspace_sports.GA_STAKE_TEXT
    nl = out["none"]                                                           # no server x: the page's own fallback
    assert nl["lean"] == "under" and abs(nl["mLean"] - want) < 1e-9 and abs((nl["pLean"] - nl["mLean"]) * 100 - nl["edge"]) < 1e-6


def test_board_legend_hub_copy_and_hub_sort_name_the_0u_sides():
    """Static wiring checks (no browser harness for upgrade-hub.js / app.js in this suite): the NBA legend and the hub's
    'About NBA grades' say when a side stakes 0U, the record key drives the hub's Edge / chance sort tier."""
    import re
    root = Path(__file__).resolve().parents[2]
    app = (root / "web" / "sports" / "app.js").read_text(encoding="utf-8")
    hub = (root / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    assert '(lg === "nba" ? " · 0U where the market prices the side at least as high, or where the grade holds only when pushes are excluded · whole-number lines show the chance excluding pushes"' in app
    assert "x.pe === false" in app and "x.pb === true" in app and "NO_STAKE_TEXT" in app
    assert "A side stakes 0U when the market prices it at least as high, or when its grade holds only when pushes are excluded. Whole-number lines show the chance excluding pushes." in hub
    assert "const noStakeTier=r=>r.scout&&(r.scout.no_stake||r.scout.uncalibrated||r.scout.ga)?1:0;" in hub     # qa-boards-1210: + cf-1 rows; ga-1 opened letters
    edge = re.search(r"if\(H\.sortBy==='edge'\)\{.*?\n.*?\n", hub).group(0)
    chance = re.search(r"if\(H\.sortBy==='chance'\)\{.*?\n.*?\n", hub).group(0)
    # Edge now separates priced comparisons from hard 0U holds. Both sorts
    # must apply the tier before EV or direction can promote a held side.
    assert edge.index("edgeTier(a,x,asc)-edgeTier(b,y,asc)") < edge.index("(eb-ea)") < edge.index("(asc?x-y:y-x)")
    assert chance.index("chanceTier(a)-chanceTier(b)") < chance.index("byValue(x,y)")
    assert "if((s.no_stake&&!soft)||s.uncalibrated||(s.ga&&!s.ap))return 4;" in hub
    assert "const chanceTier=r=>r.scout?.pays_less||noStakeTier(r)?1:0;" in hub
    assert "no_stake:'without a model stake'" in hub


# ------------------------------------------------------------------------------------------------ record (findings 5 / 8)
def test_record_fallback_rule_stays_unconditional_for_a_forecast_without_a_snapshot():
    """Codex decision 2026-12-03 B: a forecast served since sh-2 is scored from its as-shown snapshot
    (tests in sports/tests/test_as_shown_1203.py); one served before keeps today's UNCONDITIONAL rule exactly, so an
    old NBA whole-line forecast is never relabelled."""
    from sports import results_public
    r = {"p_over": 0.49, "p_under": 0.46, "mean": 20.4, "line": 20.0, "model": "sm-1"}
    assert results_public.lean_side(r) is None
    assert board_view.signal(0.49, 0.46, 20.4, 20.0, None, L10, league="nba", model_pp=0.05)["ln"] == "over"
    assert results_public.lean_side(dict(r, line=20.5)) is None                 # a half line: the same rule as the board
    assert board_view.signal(0.49, 0.46, 20.4, 20.5, None, L10, league="nba", model_pp=0.0)["ln"] is None


def test_push_steps_name_the_no_push_chance():
    x = board_view.signal(0.55, 0.38, 22.0, 20.0, None, L10, league="nba", model_pp=0.07)
    assert x["pl"] == 0.55 and "Chance excluding pushes >= 55%" in x["cw"]         # 0.55 / 0.93 = 0.591
    assert "Grader chance >= 55%" not in x["cw"]
    h = board_view.signal(0.56, 0.44, 22.0, 20.5, None, L10, league="nba", model_pp=0.0)
    assert "Grader chance >= 55%" in h["cw"]                                       # half line: main's wording


def test_hub_fixture_x_are_the_x_quote_x_gives():
    """tests/test_n4_split_push_hub_1203.py (hub / card / Auto-build; it may not import sports) builds its records from
    literal x dicts: they are exactly what quote_x gives for those quotes."""
    import re
    src = (Path(__file__).resolve().parents[2] / "tests" / "test_n4_split_push_hub_1203.py").read_text(encoding="utf-8")
    lit = {}
    for name in ("X_N4", "X_PB", "X_PBL", "X_LEAN"):
        body = re.search(name + r" = (\{.*?\})\s+#", src, re.S).group(1)
        lit[name] = eval(body, {"True": True, "False": False})           # noqa: S307 - a literal from our own test file
    assert lit["X_N4"] == _restored()[0]
    assert lit["X_PB"] == board_view.quote_x("nba", "points", 0.50, 0.42, 20.4, 20.0, None, L10, platform="underdog",
                                             model_pp=0.08)[0]
    assert lit["X_PBL"] == board_view.quote_x("nba", "points", 0.52, 0.43, 20.4, 20.0, None, L10, platform="underdog",
                                              model_pp=0.05)[0]
    assert lit["X_LEAN"] == board_view.quote_x("nba", "points", 0.52, 0.48, 22.0, 20.5, {"po": 0.50, "pu": 0.50, "n": 3},
                                               L10)[0]


def test_best_prop_never_features_a_pb1_letter(monkeypatch):
    monkeypatch.setenv("NBA_BEST_PROP", "1")
    sides = [{"side": "over", "offered": True}, {"side": "under", "offered": True}]
    pb = {"record_id": "pb", "platform": "underdog", "line": 20.0, "sides": sides,
          "x": board_view.quote_x("nba", "points", 0.54, 0.36, 21.0, 20.0, None, L10, model_pp=0.10)[0]}
    ok = {"record_id": "ok", "platform": "prizepicks", "line": 20.5, "sides": sides, "x": {"ln": "over", "gr": "C", "pl": 0.51}}
    assert pb["x"]["pb"] is True and pb["x"]["pl"] > ok["x"]["pl"]
    rows = [{"event_id": "e1", "player_id": "p1", "quotes": [pb, ok]}]
    assert grade_rules.feature_best("nba", rows) == 1
    assert "bp" not in pb["x"] and ok["x"]["bp"] == 1


def test_classic_slip_pool_leaves_out_a_pb1_leg():
    """pb-1 in sports/slips/pool._evaluate: a whole-line NBA forecast whose letter exists only if no push is no leg."""
    from sports import store
    from sports.tests import slip_world as w
    c = store.connect()
    try:
        got = w.world(c, [("pb", "TOR", 1, "over", 0.50, {"line": 20.0, "_f": {"push": 0.08}}),
                          ("ok", "BOS", 2, "over", 0.66, {"line": 20.0, "_f": {"push": 0.04}})])
        assert board_view.push_basis("nba", "points", 0.50, 0.42, None, 20.0, 0.08) is True
        assert board_view.push_basis_stake("nba", "points", 0.50, 0.42, None, 20.0, 0.08) is True
        assert board_view.push_basis("nba", "points", 0.66, 0.30, None, 20.0, 0.04) is False
        p = pool.build(c, "nba", "underdog", now=w.NOW)
        assert {leg["player_id"].split(":")[-1] for leg in p["legs"]} == {"ok"}, p["excluded"]
        assert p["excluded"]["grade holds only when pushes are excluded"] == 1
        assert got["pb"][0] not in {leg["record_id"] for leg in p["legs"]}
    finally:
        c.close()


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
