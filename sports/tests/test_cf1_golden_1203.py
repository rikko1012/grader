"""cf-1 golden replay against origin/main a11d011d (review 2026-12-03, finding 6: "the NBA byte-identical proof holds
by construction"). The served pipeline (sports/tests/cf1_golden_pipeline.py: guard_row -> calibrated / cal_unfitted ->
quote_x -> compact_quote, grade marks, cal index + shown.db, gradecheck as-shown letters, the record's Grades / recent)
runs on a subset of the saved Dec 2 boards with the reconstructed live cal-mi weights; the golden is main's output on the
same inputs under the same test environment (sports/tests/fixtures/cf1_golden_a11d011d.json). NFL may differ only on the
pass_yds identity-fallback quotes, and only by the cf-1 marker / Lean. The workspace record + card half is
tests/test_cf1_golden_records_1203.py.

NBA after #110 (n4s-1 / pb-2, review 2026-12-03 step 1): main's golden is kept unchanged; the branch's NBA output must equal
a regenerated, reviewed branch golden byte for byte (sports/tests/fixtures/n4push_golden_nba_branch.json), and the main ->
branch diff must be exactly the reviewed key classes recorded beside it (repairs_1203b/n4push GOLDEN_DIFF.md)."""
import pytest
import json
from pathlib import Path

from sports import board_view, config
from sports.model import cal
from sports.tests import cf1_golden_pipeline as pipe
from sports.tests import golden_diff

FIX = json.loads((Path(__file__).resolve().parent / "fixtures" / "cf1_golden_a11d011d.json").read_text(encoding="utf-8"))
BR = json.loads((Path(__file__).resolve().parent / "fixtures" / "n4push_golden_nba_branch.json").read_text(encoding="utf-8"))
FB = "identity-fallback:unrecorded"


def _canon(o):
    return json.loads(json.dumps(o, sort_keys=True, default=str))


def _run(lg, tmp_path, monkeypatch, role_guard=False, ue=False, cwb=False, price_age=False):
    # rg-1203 (2026-12-03) is pinned by test_role_guard_changes_only_one_held_quote_in_the_golden below; the cf-1 / n4s-1
    # goldens were reviewed before it and replay with it off. ue-1204 / cw-1204 (2026-12-04) likewise: pinned by
    # test_ue1204_cw1204_on_the_saved_boards below (and sports/tests/test_unsupported_hold_1204.py on the live QB rows)
    monkeypatch.setenv("SPORTS_ROLE_GUARD", "1" if role_guard else "0")
    monkeypatch.setenv("SPORTS_UNSUPPORTED_HOLD", "1" if ue else "0")
    monkeypatch.setenv("SPORTS_CHANCE_WITHHOLD", "1" if ue else "0")
    # cw-1204b (Amendment 2, 2026-12-04: every held NFL / NBA quote) replays OFF here; pinned by
    # sports/tests/test_cw_all_held_1204b.py::test_cw1204b_on_the_saved_boards
    monkeypatch.setenv("SPORTS_CW_ALL_HELD", "1" if cwb else "0")
    # po-1204 (R3, 2026-12-04) likewise: pinned by test_price_age_hold_changes_only_old_non_pickem_quotes below
    monkeypatch.setenv("SPORTS_PRICE_AGE_HOLD_1204", "1" if price_age else "0")
    monkeypatch.setenv("SPORTS_NFL_PA1", "0")            # pa-1b (2026-12-16) came after these goldens: sports/tests/test_nflpa_1216.py
    pipe.production_containment(monkeypatch)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / lg)
    cal.reset_cache()
    try:
        return _canon(pipe.run(json.loads(json.dumps(FIX["boards"][lg])), FIX["weights"], tmp_path / lg / "snaps"))
    finally:
        cal.reset_cache()


def test_fixture_covers_letters_modes_and_line_reads():
    qs = [q for m in FIX["golden"]["nba"]["quotes"] for q in m["q"]]
    assert {(q.get("ca") or {}).get("mode") for q in qs} >= {"M", "S"}
    assert {(q.get("x") or {}).get("gr") for q in qs} >= {"A", "B", "C", "Lean"}
    assert sum(1 for q in qs if q.get("lr")) >= 2 and sum(len(m["kn"]) for m in FIX["golden"]["nba"]["quotes"]) >= 2
    assert len(FIX["golden"]["nba"]["shown"]) >= 10 and len(FIX["golden"]["nba"]["recent"]) >= 5
    assert FIX["main_sha"] == "a11d011d3be3ddbc15faeae4403e5c66800020dc"


def test_nba_served_outputs_are_byte_identical_to_the_reviewed_branch_golden(tmp_path, monkeypatch):
    out, gold = _run("nba", tmp_path, monkeypatch), BR["golden_nba"]
    assert BR["main_sha"] == FIX["main_sha"] and BR["base_fixture"] == "cf1_golden_a11d011d.json"
    assert sorted(out) == sorted(gold)
    for k in sorted(gold):
        assert out[k] == gold[k], k


def test_nba_main_to_branch_diff_is_exactly_the_reviewed_key_classes(tmp_path, monkeypatch):
    """Every way the branch's NBA output differs from main's golden is one of the reviewed classes, with the reviewed count:
    n4s-1 (x.n4 / x.pe on every graded side), x.pbasis on every NBA signal, the three cap-3 Leans restored by n4s-1 (main held
    them as 'No lean'), the side those cap-3 holds keep (hs-1 x.hs, review 2026-12-03), and their grade marks. Nothing else moves; main's grades / recent / gradecheck / shown are equal."""
    out = _run("nba", tmp_path, monkeypatch)
    got = golden_diff.classes(FIX["golden"]["nba"], out)
    assert got == BR["diff_classes_nba"]
    allowed = {".grade_marks.quotes", ".quotes[].q[].x.b", ".quotes[].q[].x.c", ".quotes[].q[].x.cw", ".quotes[].q[].x.e",
               ".quotes[].q[].x.g", ".quotes[].q[].x.gp", ".quotes[].q[].x.gr", ".quotes[].q[].x.hs", ".quotes[].q[].x.ln",
               ".quotes[].q[].x.n",
               ".quotes[].q[].x.n4", ".quotes[].q[].x.pbasis", ".quotes[].q[].x.pe", ".quotes[].q[].x.pl",
               ".quotes[].q[].x.s", ".quotes[].q[].x.t", ".quotes[].q[].x.v"}
    assert {p for p, *_ in got if not p.startswith(".marks.")} <= allowed
    for k in ("grades", "recent", "gradecheck", "shown", "cal_quotes"):
        assert out[k] == FIX["golden"]["nba"][k], k
    assert {v for p, k, v, n in got if p == ".quotes[].q[].x.pbasis"} == {'"incl_push"'}     # this subset: half lines only


def test_nfl_outputs_differ_from_main_only_by_the_cf1_marker(tmp_path, monkeypatch):
    out, gold = _run("nfl", tmp_path, monkeypatch), FIX["golden"]["nfl"]
    stat_of = {q["r"]: m["st"] for m in FIX["boards"]["nfl"]["markets"] for q in m["q"]}
    marked, demoted, want_marks = [], [], {}
    for mo, mg in zip(out["quotes"], gold["quotes"]):
        assert mo["kn"] == mg["kn"]
        for a, b in zip(mo["q"], mg["q"]):
            if not (b.get("ca") and stat_of[b["r"]] == "pass_yds"):
                assert a == b                                          # rec_yds (cal-mi OFF) etc: unchanged
                continue
            assert a["ca"] == dict(b["ca"], calfb=FB)                  # same numbers, marker added
            xa, xb = a.get("x") or {}, b.get("x") or {}
            if xb.get("b") or not xb.get("ln"):
                assert xa == xb                                        # a hold / no side: nothing to mark
                continue
            extra = {"cr": board_view.CALFB_VERSION, "cfb": FB}
            if xb["gr"] in ("A", "B", "C"):
                extra.update(gr="Lean", gr0=xb["gr"], mw=board_view.CALFB_WHY)
                demoted.append(b["r"])
            assert xa == dict(xb, **extra)                             # side, chance, edge, projection kept
            marked.append(b["r"])
            want_marks[b["r"]] = {k: xa[k] for k in ("gr", "ln", "cr")}
    assert len(marked) >= 6 and len(demoted) >= 5
    assert gold["marks"] == {} and out["marks"] == want_marks
    assert out["grade_marks"] == dict(gold["grade_marks"], quotes=len(want_marks), cal_fallback=len(want_marks))
    assert out["cal_quotes"] == {r: (dict(c, calfb=FB) if stat_of.get(r) == "pass_yds" else c)
                                 for r, c in gold["cal_quotes"].items()}
    assert out["shown"] == gold["shown"]                               # the shown chance store is unchanged
    for a, b in zip(out["gradecheck"], gold["gradecheck"]):            # gradecheck: the board's letter, raw kept
        if stat_of[a["fid"]] != "pass_yds":
            assert a == b
            continue
        assert a["cf1"] == FB and {k: v for k, v in a.items() if k not in ("letter", "letter_raw", "cf1")} ==             {k: v for k, v in b.items() if k != "letter"}
        assert (a["letter"], a.get("letter_raw")) == (("Lean", b["letter"]) if b["letter"] in ("A", "B", "C")
                                                     else (b["letter"], None))
    for a, b in zip(out["recent"], gold["recent"]):                    # the record: Lean where the board shows Lean
        assert a["forecast_id"] == b["forecast_id"] and a["p_side"] == b["p_side"] and a["side"] == b["side"]
        if b["grade"] in ("A", "B", "C"):
            assert a["grade"] == "Lean" and a["grade_why"] == board_view.CALFB_WHY
        else:
            assert a == b
    ga = {r["grade"]: r["n"] for r in out["grades"]["rows"]}
    gb = {r["grade"]: r["n"] for r in gold["grades"]["rows"]}
    assert ga["A"] == ga["B"] == ga["C"] == 0 and ga["Lean"] == sum(gb.values())


def test_role_guard_changes_only_one_held_quote_in_the_golden(tmp_path, monkeypatch):
    """rg-1203 on the saved Dec 2 NBA board: exactly one quote changes, and it was already held (cap-3, no side, letter or
    stake) - only its hold reason moves to role_low (sanity runs before cap-3). Every other key is byte-identical."""
    gold = BR["golden_nba"]
    out = _run("nba", tmp_path / "rg", monkeypatch, role_guard=True)
    assert sorted(out) == sorted(gold)
    for k in sorted(gold):
        if k != "quotes":
            assert out[k] == gold[k], k
    diffs = [(qo, qg) for mo, mg in zip(out["quotes"], gold["quotes"]) for qo, qg in zip(mo["q"], mg["q"]) if qo != qg]
    assert len(diffs) == 1
    qo, qg = diffs[0]
    assert (qg.get("x") or {}).get("b") == "cap" and not (qg.get("x") or {}).get("ln") and not (qg.get("x") or {}).get("gr")
    assert qo["x"]["b"] == "role_low" and not qo["x"].get("ln") and not qo["x"].get("gr")
    assert {k: v for k, v in qo.items() if k != "x"} == {k: v for k, v in qg.items() if k != "x"}


def test_ue1204_cw1204_on_the_saved_boards(tmp_path, monkeypatch):
    """ue-1204 / cw-1204 on (with rg-1203) on the saved Dec 2 boards: NBA is byte-identical to its rg-1203 run (both rules
    are NFL only). These boards carry no forecast reason codes, so ue-1204 cannot fire; on NFL the only change is cw-1204's
    mark x.wh on quotes that are already held and meet rg-1203's role condition at >= 0.85."""
    nba_rg = _run("nba", tmp_path / "a", monkeypatch, role_guard=True)
    assert _run("nba", tmp_path / "b", monkeypatch, role_guard=True, ue=True) == nba_rg
    nfl_rg = _run("nfl", tmp_path / "c", monkeypatch, role_guard=True)
    nfl_on = _run("nfl", tmp_path / "d", monkeypatch, role_guard=True, ue=True)
    for k in sorted(nfl_rg):
        if k != "quotes":
            assert nfl_on[k] == nfl_rg[k], k
    marked = 0
    for mo, mg in zip(nfl_on["quotes"], nfl_rg["quotes"]):
        for qo, qg in zip(mo["q"] + mo["kn"], mg["q"] + mg["kn"]):
            if qo == qg:
                assert "wh" not in (qo.get("x") or {})
                continue
            assert {k: v for k, v in qo.items() if k != "x"} == {k: v for k, v in qg.items() if k != "x"}
            assert qg["x"].get("b") and qo["x"] == dict(qg["x"], wh="cw-1204")
            marked += 1
    held = sum(1 for m in nfl_rg["quotes"] for q in m["q"] + m["kn"] if (q.get("x") or {}).get("b"))
    assert held == 1 and marked == 1                    # the board's one held quote is an rg-1203 role_low: it is marked


def _age(seen, now):
    return board_view.price_age_s(seen, now)


def test_price_age_hold_changes_only_old_non_pickem_quotes(tmp_path, monkeypatch):
    """po-1204 (R3) on the saved Dec 2 boards: a quote changes only when it is a non-pick'em price last seen more than
    EV_STALE_S before the board was built and nothing held it yet - and it changes only to the price-age hold (no side,
    letter, stake or leg; NBA keeps hs-1's inspectable side). Every other quote and key is byte-identical."""
    lim = board_view.price_max_age_s()
    for lg in ("nba", "nfl"):
        off = _run(lg, tmp_path / ("off_" + lg), monkeypatch)
        on = _run(lg, tmp_path / ("on_" + lg), monkeypatch, price_age=True)
        now = FIX["boards"][lg]["built_at"]
        changed = 0
        for mo, mf in zip(on["quotes"], off["quotes"]):
            for qo, qf in zip(mo["q"] + mo["kn"], mf["q"] + mf["kn"]):
                assert {k: v for k, v in qo.items() if k != "x"} == {k: v for k, v in qf.items() if k != "x"}
                xf = qf.get("x") or {}
                old = not board_view.is_pickem(qf["p"]) and (_age(qf["t"], now) is None or _age(qf["t"], now) > lim)
                if not old or not qf.get("x") or xf.get("b"):
                    assert qo == qf
                    continue
                want = {"b": "price_old", "t": board_view.PRICE_AGE_TEXT, "v": "po-1204"}
                if lg == "nba" and xf.get("ln"):
                    want["hs"] = xf["ln"]
                assert qo["x"] == want
                changed += 1
        for k in ("shown", "cal_quotes"):
            assert on[k] == off[k], k
        if changed == 0:
            assert on == off


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
