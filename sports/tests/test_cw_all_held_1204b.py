"""cw-1204b (owner 2026-12-04, logs/nfl_contain_1204/AMENDMENT.md Amendment 2): EVERY held quote (any x.b) of an NFL or NBA
board carries the withholding mark, so no member surface prints a chance on it; unheld quotes keep theirs. A quote cw-1204's
round-1 condition covers keeps x.wh = "cw-1204"; every other held NFL / NBA quote gets "cw-1204b". A market row with a quote
held by ue-1204 / an rg-1203 role code prints no ladder rung at a line no unheld quote offers. SPORTS_CW_ALL_HELD=0 rolls
back to the round-1 scope exactly (sports/tests/test_unsupported_hold_1204.py and test_cf1_golden_1203.py replay with it
OFF); this file pins the diff with it ON."""
import copy
import json
from pathlib import Path

import pytest

from sports import board_view as bv
from sports import grade_rules, snapshots
from sports.tests import cf1_golden_pipeline as pipe
from sports.tests import ue1204_replay

HERE = Path(__file__).resolve().parent
FIX = json.loads((HERE / "fixtures" / "ue1204_nfl_rows.json").read_text(encoding="utf-8"))
OVP = ["statistical_only", "deterministic_quadrature", "outside_validated_population", "gp:unvalidated", "gp_band:A"]
IN = ["statistical_only", "deterministic_quadrature", "gp:unvalidated", "gp_band:A"]
FLAGS = ("SPORTS_UNSUPPORTED_HOLD", "SPORTS_CHANCE_WITHHOLD", "SPORTS_ROLE_GUARD", "SPORTS_CW_ALL_HELD")
HOLD_CODES = ("cap", "gate", "ratio_low", "ratio_high", "l10_contra", "floor", "certain", "thin", "stale", "small_low",
              "role_low", "role_high", "av_out", "av_injured_reserve", "av_suspended", "av_inactive", "side", "unsupported")


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    for k in FLAGS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.delenv("SPORTS_CONTAIN_NFL", raising=False)
    monkeypatch.setattr(grade_rules, "_WH", {})


def _held(code):
    return {"b": code, "t": "Held: t", "v": "v"}


# ------------------------------------------------------------------------------------------------ the mark itself
def test_every_hold_code_is_marked_on_nfl_and_nba():
    for lg in ("nfl", "nba"):
        for code in HOLD_CODES:
            x = bv.withhold_mark(lg, _held(code), "sm-1", IN, (0.3, 0.7), 150.0, 202.5)   # supported estimate, any hold
            assert x["wh"] == "cw-1204b", (lg, code)


def test_round1_condition_keeps_its_own_tag():
    assert bv.withhold_mark("nfl", _held("cap"), "sm-1", OVP, (0.1, 0.9), 150.0, 202.5)["wh"] == "cw-1204"
    assert bv.withhold_mark("nfl", _held("cap"), "sm-1", IN, (0.01, 0.99), 60.0, 164.5)["wh"] == "cw-1204"
    # NBA never had the round-1 condition: its role holds are cw-1204b
    assert bv.withhold_mark("nba", _held("role_low"), "sm-1", IN, (0.01, 0.99), 6.0, 24.5)["wh"] == "cw-1204b"


def test_unheld_quotes_and_other_leagues_are_never_marked():
    for lg in ("nfl", "nba"):
        x = bv.withhold_mark(lg, {"v": "cf-2", "ln": "under", "gr": "A", "pl": 0.9}, "sm-1", OVP, (0.1, 0.9), 60.0, 202.5)
        assert "wh" not in x
    for lg in ("cs2", "lol", "soccer", "tennis", "dota", "wnba", "ncaab"):
        assert "wh" not in bv.withhold_mark(lg, _held("cap"), "sm-1", OVP, (0.1, 0.9), 60.0, 202.5), lg
    assert bv.withhold_mark("nfl", {}, "sm-1", OVP, (0.1, 0.9), 60.0, 202.5) == {}


def test_rollbacks(monkeypatch):
    monkeypatch.setenv("SPORTS_CW_ALL_HELD", "0")                     # round-1 scope exactly
    assert "wh" not in bv.withhold_mark("nfl", _held("cap"), "sm-1", IN, (0.3, 0.7), 150.0, 202.5)
    assert "wh" not in bv.withhold_mark("nba", _held("role_low"), "sm-1", IN, (0.01, 0.99), 6.0, 24.5)
    assert bv.withhold_mark("nfl", _held("cap"), "sm-1", OVP, (0.1, 0.9), 150.0, 202.5)["wh"] == "cw-1204"
    monkeypatch.setenv("SPORTS_CW_ALL_HELD", "1")
    monkeypatch.setenv("SPORTS_CHANCE_WITHHOLD", "0")                 # no mark at all
    assert "wh" not in bv.withhold_mark("nfl", _held("cap"), "sm-1", OVP, (0.1, 0.9), 150.0, 202.5)
    assert "wh" not in bv.withhold_mark("nba", _held("cap"), "sm-1", IN, (0.3, 0.7), 15.0, 24.5)


def test_quote_x_marks_every_base_hold(monkeypatch):
    pipe.production_containment(monkeypatch)
    x, code = bv.quote_x("nba", "points", 0.0005, 0.9995, 20.0, 24.5, None, platform="prizepicks")   # sg-2 certain
    assert code == "certain" and x["wh"] == "cw-1204b"
    x, _ = bv.quote_x("nba", "points", 0.13, 0.87, 18.0, 24.5, None, platform="betrivers")          # cap-3 (no own price)
    assert x["b"] == "cap" and x["wh"] == "cw-1204b"
    x, _ = bv.quote_x("nba", "points", 0.45, 0.55, 23.0, 24.5, None, platform="prizepicks")         # unheld
    assert not x.get("b") and "wh" not in x


# ---------------------------------------------------------- the served path: guard_row stamps the FINAL x (os-2, av-1)
def _in_population(fix):
    """The fixture with every forecast's reason codes made in-population (no OVP tag): ue-1204 and cw-1204's round-1
    condition cannot fire, so every hold left (cap-3 on the books' lines, sg-2 ...) is one only cw-1204b marks."""
    f = copy.deepcopy(fix)
    for v in f["forecasts"].values():
        v["reason_codes"] = list(IN)
    return f


def _guard(monkeypatch, fix=FIX, **kw):
    pipe.production_containment(monkeypatch)
    rows = copy.deepcopy(fix["rows"])
    fcs = copy.deepcopy(fix["forecasts"])
    for r in rows:
        snapshots.guard_row(fix["league"], r, fcs, None, fix["now"], **kw)
    return rows


def _qs(rows):
    return [q for r in rows for q in (r.get("quotes") or []) + (r.get("kalshi") or []) + (r.get("alternates") or [])]


def test_served_marks_equal_the_held_set_and_unheld_quotes_are_byte_identical(monkeypatch):
    """On the live backup-QB rows: with cw-1204b ON the set of marked quotes is EXACTLY the set with x.b, and every unheld
    quote's x is byte-identical to the switch-off output (the only diff is the mark on held quotes)."""
    n_held = n_b = 0
    pairs = []
    for fix, kw in ((FIX, {}), (_in_population(FIX), {}), (_in_population(FIX), {"avail": "av_out"})):
        monkeypatch.delenv("SPORTS_CW_ALL_HELD", raising=False)
        on = _guard(monkeypatch, fix, **kw)
        monkeypatch.setenv("SPORTS_CW_ALL_HELD", "0")
        off = _guard(monkeypatch, fix, **kw)
        pairs += [(a, b) for a, b in zip(_qs(on), _qs(off)) if snapshots.scout_view(a, fix["forecasts"]) is not None]
    for a, b in pairs:
        xa, xb = a.get("x") or {}, b.get("x") or {}
        assert bool(xa.get("b")) == bool(xa.get("wh")), (a["platform"], a["line"], xa)
        if not xa.get("b"):
            assert xa == xb
            continue
        n_held += 1
        if xb.get("wh"):
            assert xa == xb and xa["wh"] == "cw-1204"                     # round-1 mark kept as it was
        else:
            assert xa == dict(xb, wh="cw-1204b")
            n_b += 1
    assert n_held >= 40 and n_b >= 10


def test_side_hold_replacing_x_is_marked(monkeypatch):
    """os-2 replaces x after quote_x; the mark is stamped on the final x."""
    monkeypatch.setattr(grade_rules, "side_hold",
                        lambda q, x: {"b": "side", "t": "Side not offered", "v": "os-2"} if q.get("platform") == "prizepicks"
                        and x and x.get("ln") else None)
    monkeypatch.setenv("SPORTS_UNSUPPORTED_HOLD", "0")                 # let PP quotes keep a side for os-2 to replace
    monkeypatch.setenv("SPORTS_ROLE_GUARD", "0")
    rows = _guard(monkeypatch, _in_population(FIX))
    side = [q for q in _qs(rows) if (q.get("x") or {}).get("b") == "side"]
    assert side and all(q["x"]["wh"] == "cw-1204b" for q in side)


def test_av1_hold_is_marked(monkeypatch):
    fix = _in_population(FIX)
    rows = _guard(monkeypatch, fix, avail="av_out")
    held = [q for q in _qs(rows) if q.get("x")]
    assert held and all(q["x"]["b"] == "av_out" for q in held)
    with_fc = [q for q in held if snapshots.scout_view(q, fix["forecasts"]) is not None]
    assert with_fc and all(q["x"]["wh"] in ("cw-1204", "cw-1204b") for q in with_fc)   # role-condition rows keep cw-1204
    assert sum(q["x"]["wh"] == "cw-1204b" for q in with_fc) >= 10
    # review 2026-12-04: a quote with no Grader view is marked too (the classic sheet may add a line read to it)
    assert all(q["x"].get("wh") == "cw-1204b" for q in held if q not in with_fc)


def test_replay_diff_is_only_the_mark(monkeypatch):
    """The served replay (guard_row -> compact_quote) with cw-1204b ON vs OFF on the in-population variant of the live
    rows: the logs are identical and each changed quote differs ONLY by x.wh = "cw-1204b" on a held quote."""
    pipe.production_containment(monkeypatch)
    monkeypatch.setattr(grade_rules, "side_hold",                    # os-2 on every PrizePicks / Underdog side: held
                        lambda q, x: {"b": "side", "t": "Side not offered", "v": "os-2"}
                        if q.get("platform") in ("prizepicks", "underdog") and x and x.get("ln") else None)
    monkeypatch.setenv("SPORTS_CW_ALL_HELD", "0")
    # (the round-1 goldens themselves replay in test_unsupported_hold_1204.py, whose fixture pins SPORTS_CW_ALL_HELD=0)
    a = ue1204_replay.run(_in_population(FIX))
    monkeypatch.setenv("SPORTS_CW_ALL_HELD", "1")
    b = ue1204_replay.run(_in_population(FIX))
    assert a["logs"] == b["logs"]                                       # sanity log / holds: no code moves
    diff = 0
    for ra, rb in zip(a["quotes"], b["quotes"]):
        for qa, qb in zip(ra, rb):
            if qa != qb:
                assert {k: v for k, v in qa.items() if k != "x"} == {k: v for k, v in qb.items() if k != "x"}
                assert qb["x"] == dict(qa["x"], wh="cw-1204b")
                diff += 1
    assert diff >= 1


# ------------------------------------------------------------------- saved Dec 2 boards (cf-1 golden harness), diff pinned
def test_cw1204b_on_the_saved_boards(tmp_path, monkeypatch):
    from sports.tests import test_cf1_golden_1203 as g
    for lg in ("nba", "nfl"):
        base = g._run(lg, tmp_path / (lg + "a"), monkeypatch, role_guard=True, ue=True)
        on = g._run(lg, tmp_path / (lg + "b"), monkeypatch, role_guard=True, ue=True, cwb=True)
        marked, held = 0, 0
        for mo, mb in zip(on["quotes"], base["quotes"]):
            for qo, qb in zip(mo["q"] + mo["kn"], mb["q"] + mb["kn"]):
                xo, xb = qo.get("x") or {}, qb.get("x") or {}
                assert {k: v for k, v in qo.items() if k != "x"} == {k: v for k, v in qb.items() if k != "x"}
                if xb.get("b"):
                    held += 1
                    assert xo == (xb if xb.get("wh") else dict(xb, wh="cw-1204b")), lg
                    marked += not xb.get("wh")
                else:
                    assert xo == xb, lg
        assert held >= 1 and (marked >= 1 if lg == "nba" else held == 1 and marked == 0), lg   # NFL: its 1 hold is round-1
        for k in sorted(base):
            if k == "quotes":
                continue
            if k == "grade_marks":
                assert on[k] == dict(base[k], withheld=held), lg          # the file / summary lists every marked quote
                continue
            assert on[k] == base[k], (lg, k)                               # marks, cal, shown, gradecheck, record unchanged


# ------------------------------------------------------------------------- ladder: ue-1204 / role rows keep unheld rungs only
def test_unsupported_row_keeps_only_unheld_quoted_rungs():
    row = {"quotes": [{"line": 202.5, "x": {"b": "unsupported", "wh": "cw-1204"}}, {"line": 174.5, "x": {"v": "cf-2"}},
                      {"line": 199.5, "x": {"b": "cap", "wh": "cw-1204b"}}],
           "alternates": [{"line": 149.5, "x": {"v": "cf-2", "ln": "under"}}]}
    keep = bv.unheld_lines_if_unsupported(row, "nfl")
    assert keep == {174.5, 149.5}
    lad = [{"line": ln, "p_over": 0.1} for ln in (140.5, 149.5, 174.5, 190.5, 199.5, 202.5, 220.5)]
    kept, n = bv.drop_withheld_rungs(lad, bv.withheld_lines(row), keep)
    assert [r["line"] for r in kept] == [149.5, 174.5] and n == 5


def test_rows_without_ue_or_role_holds_keep_unquoted_rungs(monkeypatch):
    row = {"quotes": [{"line": 199.5, "x": {"b": "cap", "wh": "cw-1204b"}}, {"line": 174.5, "x": {"v": "cf-2"}}]}
    assert bv.unheld_lines_if_unsupported(row, "nfl") is None
    lad = [{"line": ln, "p_over": 0.1} for ln in (150.5, 174.5, 199.5)]
    assert [r["line"] for r in bv.drop_withheld_rungs(lad, bv.withheld_lines(row), None)[0]] == [150.5, 174.5]
    role = {"quotes": [{"line": 24.5, "x": {"b": "role_low", "wh": "cw-1204b"}}, {"line": 9.5, "x": {"v": "cf-2"}}]}
    assert bv.unheld_lines_if_unsupported(role, "nfl") == {9.5}
    monkeypatch.setenv("SPORTS_CW_ALL_HELD", "0")                     # rollback: round-1 drop (withheld lines only)
    assert bv.unheld_lines_if_unsupported(role, "nfl") is None
    assert bv.drop_withheld_rungs(lad, set(), None) == (lad, 0)


def test_row_wide_sub_rule_is_nfl_only():
    """combined-1204 review (owner correction 3): NBA role holds are high probability alone (NBA_EXTREMES.md: 0 defects), so
    an NBA row with a role-held / ue-marked quote keeps every rung except its withheld lines and its chart (keep None)."""
    for b in ("role_low", "role_high", "unsupported"):
        row = {"quotes": [{"line": 24.5, "x": {"b": b, "wh": "cw-1204b"}}, {"line": 9.5, "x": {"v": "cf-2"}}]}
        assert bv.unheld_lines_if_unsupported(row, "nba") is None
        assert bv.unheld_lines_if_unsupported(row, "nfl") == {9.5}
        lad = [{"line": ln, "p_over": 0.1} for ln in (7.5, 9.5, 12.5, 24.5)]
        kept, n = bv.drop_withheld_rungs(lad, bv.withheld_lines(row), bv.unheld_lines_if_unsupported(row, "nba"))
        assert [r["line"] for r in kept] == [7.5, 9.5, 12.5] and n == 1


def test_build_passes_the_row_keep_set_to_the_ladder_drop():
    """Source pin (the build's loop needs a full NFL world): the per-row keep set comes from unheld_lines_if_unsupported(r)
    and reaches drop_withheld_rungs - a build that dropped it (keep = None) would print unquoted rungs on ue / role rows."""
    import inspect
    from sports import snapshots
    src = inspect.getsource(snapshots.build)
    i = src.index("wl = board_view.withheld_lines(r)")
    j = src.index("board_view.drop_withheld_rungs(lad, wl, keep)")
    seg = src[i:j]
    assert "keep = board_view.unheld_lines_if_unsupported(r, league)" in seg
    assert seg.count("keep =") == 1                                   # nothing reassigns it before the drop


# ------------------------------------------------------------------- persisted marks: tracked picks + slip pool
def test_grade_marks_file_carries_the_marks_and_withheld_reads_them(tmp_path, monkeypatch):
    rows = [{"quotes": [{"record_id": "r1", "platform": "betrivers", "x": {"b": "cap", "wh": "cw-1204b"}},
                        {"record_id": "r2", "platform": "prizepicks", "x": {"v": "cf-2", "ln": "under"}}],
             "alternates": [{"record_id": "r3", "x": {"b": "l10_contra", "wh": "cw-1204b"}}],
             "kalshi": [{"record_id": "r4", "x": {"b": "unsupported", "wh": "cw-1204"}}]}]
    root = tmp_path / "snaps"
    (root / "nba").mkdir(parents=True)
    out = snapshots.write_grade_marks(root / "nba", {"league": "nba"}, rows)
    assert out["withheld"] == 3
    d = json.loads((root / "nba" / "grade_marks.json").read_text(encoding="utf-8"))
    assert d["withheld"] == {"r1": "cw-1204b", "r3": "cw-1204b", "r4": "cw-1204"} and d["marks"] == {}
    monkeypatch.setattr(snapshots, "snap_root", lambda: root)
    assert grade_rules.withheld("nba", "r1") == "cw-1204b" and grade_rules.withheld("nba", "r2") is None
    assert grade_rules.withheld("nfl", "r1") is None                   # no file for this league
    # nothing marked: main's file / summary exactly
    out = snapshots.write_grade_marks(root / "nba", {"league": "nba"}, [{"quotes": [rows[0]["quotes"][1]]}])
    assert "withheld" not in out
    assert "withheld" not in json.loads((root / "nba" / "grade_marks.json").read_text(encoding="utf-8"))


def test_withheld_at_track_refuses_every_held_nfl_nba_quote(monkeypatch):
    ch = (0.4, 0.6, 0.4, 0.6)                                            # a supported, ordinary chance
    for lg in ("nfl", "nba"):
        assert bv.withheld_at_track(lg, "sm-1", IN, ch, 20.0, 24.5) is False
        assert bv.withheld_at_track(lg, "sm-1", IN, ch, 20.0, 24.5, held_code="l10_contra") is True
        assert bv.withheld_at_track(lg, "sm-1", IN, ch, 20.0, 24.5, marked="cw-1204b") is True   # cap / gate / os-2
    assert bv.withheld_at_track("cs2", "sm-1", IN, ch, 20.0, 24.5, marked="cw-1204b") is False
    monkeypatch.setenv("SPORTS_CW_ALL_HELD", "0")
    assert bv.withheld_at_track("nba", "sm-1", IN, ch, 20.0, 24.5, marked="cw-1204b") is False
    assert bv.withheld_at_track("nfl", "sm-1", IN, ch, 20.0, 24.5, marked="cw-1204") is True
    monkeypatch.setenv("SPORTS_CHANCE_WITHHOLD", "0")
    assert bv.withheld_at_track("nfl", "sm-1", IN, ch, 20.0, 24.5, marked="cw-1204") is False


def test_picks_check_and_pool_read_the_persisted_mark():
    """Source pins: picks.check passes grade_rules.withheld to withheld_at_track; the pool refuses a marked record id
    (behaviour of both pieces is tested above / in test_unsupported_hold_1204 test_track_refuses_a_withheld_line)."""
    import inspect
    from sports import picks
    from sports.slips import pool
    assert "grade_rules.withheld(o.league, rid)" in inspect.getsource(picks.check)
    src = inspect.getsource(pool._evaluate)
    assert 'wh = grade_rules.withheld(o.league, rid) if board_view.chance_withhold_on() else None' in src
    assert 'if wh and (wh == board_view.CW_VERSION or board_view.cw_all_held_on()):' in src
    assert src.index("grade_rules.withheld(o.league, rid)") > src.index("g = guard_reason(")


def test_pool_refuses_the_record_id_the_build_marked(tmp_path, monkeypatch):
    """Behaviour, end to end on the key: the record id the build writes into grade_marks.json "withheld" (a board quote's
    record_id = store.put's record_id) is the id the slip pool reads - that leg is refused, the unmarked one stays."""
    from sports import store
    from sports.slips import pool
    from sports.tests import slip_world as w
    con = store.connect()
    try:
        legs = w.world(con, [("g1", "H1", 1, "over", 0.62), ("g2", "H2", 2, "over", 0.62)])
        root = tmp_path / "snaps"
        (root / "nba").mkdir(parents=True)
        rows = [{"quotes": [{"record_id": legs["g1"][0], "x": {"b": "cap", "wh": "cw-1204b"}},
                            {"record_id": legs["g2"][0], "x": {"v": "cf-2", "ln": "over"}}]}]
        snapshots.write_grade_marks(root / "nba", {"league": "nba"}, rows)
        monkeypatch.setattr(snapshots, "snap_root", lambda: root)
        monkeypatch.setattr(grade_rules, "_WH", {})
        p = pool.build(con, "nba", "underdog", now=w.NOW)
        assert {l["player_id"].split(":")[-1] for l in p["legs"]} == {"g2"}
        assert p["excluded"].get("chance withheld on this held line") == 1
        monkeypatch.setenv("SPORTS_CHANCE_WITHHOLD", "0")                  # rollback: the leg is back
        assert {l["player_id"].split(":")[-1] for l in pool.build(con, "nba", "underdog", now=w.NOW)["legs"]} == {"g1", "g2"}
    finally:
        con.close()


@pytest.mark.skipif(__import__("shutil").which("node") is None, reason="node not installed")
def test_classic_pages_print_no_chance_on_held_nba_rows():
    """cw-1204b on the classic SPORTS_UI board table, sheets and Compare for NBA: cap-3 on a whole line with an hs-1 held
    side, an rg-1203 role hold and an sg-2 l10 hold (all marked) print no chance; an unheld NBA quote keeps its chances."""
    import subprocess
    here = Path(__file__).resolve().parent
    web = here.parents[1] / "web" / "sports"
    r = subprocess.run(["node", str(here / "cw1204b_classic_nba_test.js"), str(web)], capture_output=True, text=True,
                       timeout=60)
    assert r.returncode == 0 and "ok cw1204b classic nba" in r.stdout, r.stdout + r.stderr


# ------------------------------------------------------------------------- review fixes (2026-12-04, round 2 reviews)
def test_free_lines_count_only_quotes_that_print_a_chance():
    """A line is free only when a quote there has a Grader view and no hold; a no-x quote (no forecast / line read) and a
    one-sided cap-2 alternate (no x) print nothing, so their rungs are not kept on a ue-1204 / role-held row."""
    row = {"quotes": [{"line": 3.5, "x": {"b": "unsupported", "wh": "cw-1204"}},          # held-only line
                      {"line": 2.5, "x": {"v": "cf-2", "ln": "under"}},                     # unheld with a chance
                      {"line": 5.5}],                                                       # no x: no chance printed
           "alternates": [{"line": 1.5, "one_sided": True}]}                                # one-sided: no x
    assert bv.free_lines(row) == {2.5}
    assert bv.unheld_lines_if_unsupported(row, "nfl") == {2.5}
    lad = [{"line": ln, "p_over": 0.2} for ln in (0.5, 1.5, 2.5, 3.5, 4.5, 5.5)]
    kept, n = bv.drop_withheld_rungs(lad, bv.withheld_lines(row), bv.unheld_lines_if_unsupported(row, "nfl"))
    assert [r["line"] for r in kept] == [2.5] and n == 5


def test_a_withheld_line_an_unheld_quote_also_prints_keeps_its_rung(monkeypatch):
    """cap-3 on one book beside an unheld book at the SAME line: the rung is the unheld quote's own valid chance - kept on every
    sibling card (the held quote's own card shows no ladder at all). A line only held quotes offer is still dropped."""
    row = {"quotes": [{"line": 24.5, "x": {"b": "cap", "wh": "cw-1204b"}}, {"line": 24.5, "x": {"v": "cf-2", "ln": "over"}},
                      {"line": 26.5, "x": {"b": "l10_contra", "wh": "cw-1204b"}}, {"line": 22.5, "x": {"v": "cf-2"}}]}
    assert bv.withheld_lines(row) == {26.5}
    lad = [{"line": ln, "p_over": 0.4} for ln in (22.5, 24.5, 26.5)]
    assert [r["line"] for r in bv.drop_withheld_rungs(lad, bv.withheld_lines(row))[0]] == [22.5, 24.5]
    monkeypatch.setenv("SPORTS_CW_ALL_HELD", "0")                       # rollback: round 1's drop (every marked line)
    assert bv.withheld_lines(row) == {24.5, 26.5}


def test_build_withholds_the_distribution_chart_on_unsupported_rows():
    """Source pin (the build loop needs a full NFL world): with a keep set (ue-1204 / role-held row) the forecast detail
    carries no PMF chart - its bins add up to the withheld chances; other rows keep it."""
    import inspect
    src = inspect.getsource(snapshots.build)
    assert '"pmf": chart if keep is None else None}' in src


def _guard_world(monkeypatch, quote_x, side):
    monkeypatch.setattr(snapshots, "scout_view", lambda q, fcs: (0.12, 0.88, 1.2, "sm-1", "f1", None))
    monkeypatch.setattr(bv, "quote_x", lambda *a, **k: (dict(quote_x), None))
    monkeypatch.setattr(bv, "calibrated", lambda *a, **k: None)
    monkeypatch.setattr(bv, "cal_unfitted", lambda *a, **k: None)
    monkeypatch.setattr(bv, "market_at", lambda *a, **k: None)
    monkeypatch.setattr(grade_rules, "side_hold", lambda q, x: dict(side) if side else None)
    monkeypatch.setattr(grade_rules, "mark_quote", lambda *a, **k: None)
    row = {"event_id": "nfl:e1", "key": "k", "player": "P", "player_id": "nfl:p", "stat": "rush_att", "market": None,
           "quotes": [{"platform": "prizepicks", "record_id": "r1", "line": 3.5, "forecast_id": "f1"}]}
    snapshots.guard_row("nfl", row, {"f1": {"forecast_id": "f1", "reason_codes": IN}}, None, "T")
    return row["quotes"][0]["x"]


def test_os2_side_hold_mark_follows_the_all_held_switch(monkeypatch):
    """The final re-stamp (after os-2 replaces x) runs only with SPORTS_CW_ALL_HELD on (or av-1): with it off, an os-2 side
    hold carries no mark - round 1 exactly - even where round 1's own condition (rg-1203 role: mu 1.2 vs line 3.5) holds."""
    side = {"b": "side", "t": "Side not offered", "v": "os-2"}
    assert _guard_world(monkeypatch, {"v": "cf-2", "ln": "under"}, side)["wh"] == "cw-1204"
    monkeypatch.setenv("SPORTS_CW_ALL_HELD", "0")
    assert "wh" not in _guard_world(monkeypatch, {"v": "cf-2", "ln": "under"}, side)


def test_av1_quote_with_no_grader_view_is_marked_and_rollback_restores_round1(monkeypatch):
    fcs = {}
    row = {"event_id": "nba:e1", "key": "k", "player": "P", "player_id": "nba:p", "stat": "points", "market": None,
           "quotes": [{"platform": "prizepicks", "record_id": "r9", "line": 20.5}]}
    snapshots.guard_row("nba", row, fcs, None, "T", avail="av_out")
    assert row["quotes"][0]["x"]["wh"] == "cw-1204b" and row["quotes"][0]["x"]["b"] == "av_out"
    assert grade_rules.withheld_of([row]) == {"r9": "cw-1204b"}         # persisted: pool / tracked picks refuse it
    monkeypatch.setenv("SPORTS_CW_ALL_HELD", "0")
    row["quotes"][0].pop("x")
    snapshots.guard_row("nba", row, fcs, None, "T", avail="av_out")
    assert "wh" not in row["quotes"][0]["x"]
    row["event_id"], row["quotes"][0]["x"] = "nfl:e1", None
    snapshots.guard_row("nfl", row, fcs, None, "T", avail="av_out")     # NFL, no view: round 1's condition cannot fire
    assert "wh" not in row["quotes"][0]["x"]


def test_pool_rollback_refuses_only_round1_marks_at_once(tmp_path, monkeypatch):
    """SPORTS_CW_ALL_HELD=0 takes effect at once in the pool (before the next snapshot rewrites grade_marks.json): a cw-1204b
    mark no longer refuses the leg, a round-1 cw-1204 mark still does (= picks.check's withheld_at_track)."""
    from sports import store
    from sports.slips import pool
    from sports.tests import slip_world as w
    con = store.connect()
    try:
        legs = w.world(con, [("g1", "H1", 1, "over", 0.62), ("g2", "H2", 2, "over", 0.62)])
        root = tmp_path / "snaps"
        (root / "nba").mkdir(parents=True)
        rows = [{"quotes": [{"record_id": legs["g1"][0], "x": {"b": "cap", "wh": "cw-1204b"}},
                            {"record_id": legs["g2"][0], "x": {"b": "cap", "wh": "cw-1204"}}]}]
        snapshots.write_grade_marks(root / "nba", {"league": "nba"}, rows)
        monkeypatch.setattr(snapshots, "snap_root", lambda: root)
        monkeypatch.setattr(grade_rules, "_WH", {})
        assert pool.build(con, "nba", "underdog", now=w.NOW)["legs"] == []
        monkeypatch.setenv("SPORTS_CW_ALL_HELD", "0")
        assert {l["player_id"].split(":")[-1] for l in pool.build(con, "nba", "underdog", now=w.NOW)["legs"]} == {"g1"}
    finally:
        con.close()


def test_picks_check_passes_the_persisted_mark(monkeypatch):
    """Behaviour of picks.check's `marked` argument on a real store: an ordinary supported NBA quote with no sanity hold is
    tracked; once grade_marks.json lists its record id (grade_rules.withheld) as cw-1204b - a cap-3 / gate / os-2 hold
    sanity.json never logs - tracking is refused with chance_withheld."""
    import json as _json
    from sports import picks, store, web
    from sports.contracts.schema import Forecast
    from sports.tests import slip_world as w
    pipe.production_containment(monkeypatch)
    monkeypatch.setattr(web, "_CACHE", {})
    monkeypatch.setattr(picks, "clock", lambda: w.NOW)
    con = store.connect()
    try:
        store.put(con, w.ev(1))
        o = w.offer("in1", "T1", 1)
        rid = store.put(con, o)["record_id"]
        f0 = w.forecast(rid, o, side="under", p=0.62, model="sm-1")
        f = Forecast.build(**{k: v for k, v in f0.__dict__.items() if k != "forecast_id"} | {"reason_codes": tuple(IN),
                                                                                              "projection_mean": 14.0})
        store.put(con, f)

        def track():
            item = {"platform": "underdog", "record_id": rid, "side": "under", "forecast_id": f.forecast_id,
                    "shown": {"p_over": f.p_over, "p_under": f.p_under, "p_push": f.p_push}, "surface": "card"}
            code, body, _ = web.dispatch(web.Request(path="/api/sports/picks/track", method="POST", query={},
                                                     body=_json.dumps({"picks": [item]}).encode(), member="m1",
                                                     role="member"))
            assert code == 200
            return _json.loads(body)["results"][0]
        monkeypatch.setattr(grade_rules, "withheld", lambda lg, r: None)
        assert track().get("ok") is True
        monkeypatch.setattr(grade_rules, "withheld", lambda lg, r: "cw-1204b" if r == rid else None)
        got = track()
        assert got.get("code") == "chance_withheld" and not got.get("ok"), got
    finally:
        con.close()


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
