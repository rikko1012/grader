"""sh-2 as-shown snapshots + pb-2 board surfaces (Codex decisions 2026-12-03 A and B).

  - shown_as (sports/model/shown.py): append-only, first write wins per forecast + record + source, corrections are new
    rows with a reason; the shown / shown_cf tables are untouched
  - written at snapshot-build time (snapshots.write_as_shown) from the served quotes, never at member request time
  - the record (results_public Grades / recent) and gradecheck read the snapshot when present and fall back to today's
    rule otherwise: a forecast served before sh-2 shows exactly what it shows today
  - gradecheck scores on the shown basis, excludes pushes from the hit rate and counts them apart
  - tracked picks write their own as-shown block at tracking time (no other store opened)
  - the board JS (table.js) never prints a letter beside a displayed chance under 50% (grid: pb2_grid.py)"""
import json
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

from sports import board_view, snapshots
from sports.model import gradecheck as gc
from sports.model import shown
from sports.tests import pb2_grid

ROOT = Path(__file__).resolve().parents[2]
GRID_FIX = Path(__file__).resolve().parent / "fixtures" / "pb2_surface_grid.json"
LETTERS = ("A", "B", "C", "Lean")


def _entry(fid, rid, **kw):
    e = {"forecast_id": fid, "record_id": rid, "platform": "underdog", "league": "nba", "stat": "points", "line": 20.0,
         "side": "over", "grade": "Lean", "chance": 0.5474, "basis": "excl_push", "p_win": 0.52, "p_loss": 0.43,
         "p_push": 0.05, "p_over": 0.52, "p_under": 0.43, "offered": [True, True], "reason": "pb",
         "versions": {"as": "sh-2", "pb": "pb-1"}, "detail": {"gr0": "C", "pb": True, "mw": board_view.PB_WHY},
         "shown_at": "2026-12-03T12:00:00Z"}
    e.update(kw)
    return e


# ------------------------------------------------------------------------------------------------ the store
def test_first_write_wins_rows_are_append_only_and_mains_tables_are_untouched():
    now = "2026-12-03T12:00:00Z"
    assert shown.record("nba", [("f_main", "points", 24.5, {"po": 0.3, "pu": 0.7, "pp": 0.0, "v": "cal-mi-1:abc",
                                                             "mode": "S"})], now) == 1
    before = shown.get_many(["f_main"])
    assert shown.record_as_shown([_entry("f1", "r1")], now) == 1
    # a later build with another letter / chance for the same forecast + record: ignored, the first row stays
    assert shown.record_as_shown([_entry("f1", "r1", grade="C", chance=0.60)], "2026-12-03T13:00:00Z") == 0
    got = shown.as_shown_many(["f1"])["f1"]
    assert (got["grade"], got["chance"], got["basis"], got["p_win"], got["p_push"]) == ("Lean", 0.5474, "excl_push", 0.52,
                                                                                         0.05)
    assert got["offered"] == [True, True] and got["detail"]["gr0"] == "C" and got["versions"] == {"as": "sh-2", "pb": "pb-1"}
    con = sqlite3.connect(shown.path())
    try:
        with pytest.raises(sqlite3.DatabaseError):
            con.execute("UPDATE shown_as SET grade = 'A'")
        with pytest.raises(sqlite3.DatabaseError):
            con.execute("DELETE FROM shown_as")
        # migration metadata: the activation time of the first write, never moved by a later build
        assert dict(con.execute("SELECT k, v FROM shown_as_meta")) == {"activated_at": now, "version": "sh-2"}
        # main's shown table: same columns, same row
        assert [r[1] for r in con.execute("PRAGMA table_info(shown)")] == [
            "forecast_id", "league", "stat", "line", "p_over", "p_under", "p_push", "raw_over", "raw_under", "raw_push",
            "cal_version", "mode", "shown_at"]
    finally:
        con.close()
    assert shown.get_many(["f_main"]) == before


def test_a_correction_is_a_new_row_with_its_reason_read_on_top_of_the_first():
    shown.record_as_shown([_entry("f1", "r1")], "T1")
    with pytest.raises(ValueError):
        shown.append_correction("f1", "r1", {"grade": "C"}, "", "T2")
    with pytest.raises(KeyError):
        shown.append_correction("nope", "r1", {"grade": "C"}, "dedupe", "T2")
    seq = shown.append_correction("f1", "r1", dict(_entry("f1", "r1"), grade="C", reason=None), "dedupe: board row twice",
                                  "T2")
    got = shown.as_shown_many(["f1"])["f1"]
    assert got["grade"] == "C" and got["corrected"] == "dedupe: board row twice" and got["correction_seq"] == seq
    con = sqlite3.connect(shown.path())
    try:
        rows = con.execute("SELECT kind, grade, why, corrects FROM shown_as ORDER BY seq").fetchall()
    finally:
        con.close()
    assert rows == [("first", "Lean", None, None), ("correction", "C", "dedupe: board row twice", 1)]


def test_one_forecast_on_several_records_reads_deterministically():
    shown.record_as_shown([_entry("f1", "r_pp", platform="prizepicks", shown_at="2026-12-03T12:00:00Z"),
                           _entry("f1", "r_fd", platform="fanduel", shown_at="2026-12-03T12:00:00Z", grade="C"),
                           _entry("f1", "r_ud", platform="underdog", shown_at="2026-12-03T12:00:00Z")], "T")
    assert shown.as_shown_many(["f1"])["f1"]["record_id"] == "r_pp"           # pick'em first, then the record id
    assert shown.as_shown_many(["f1"], {"f1": "underdog"})["f1"]["record_id"] == "r_ud"
    # two non-pick'em records: the earliest shown wins
    shown.record_as_shown([_entry("f2", "r_late", platform="betrivers", shown_at="2026-12-03T13:00:00Z"),
                           _entry("f2", "r_early", platform="fanduel", shown_at="2026-12-03T11:00:00Z")], "T")
    assert shown.as_shown_many(["f2"])["f2"]["record_id"] == "r_early"


def test_a_book_hold_shown_first_never_decides_a_forecast_lettered_on_pickem():
    """Review 2026-12-03 (both reviewers): build 1 serves the forecast only on FanDuel, held by cap-3; build 2 adds the
    PrizePicks line with Under B. Before the fix the earliest row (the hold) won, even when gradecheck asked for
    PrizePicks, so the forecast left the public record and gradecheck. Platform now comes before time."""
    shown.record_as_shown([_entry("F", "r_fd", platform="fanduel", side=None, grade=None, chance=None, reason="hold:cap",
                                  shown_at="2026-12-03T01:00:00Z")], "2026-12-03T01:00:00Z")
    shown.record_as_shown([_entry("F", "r_pp", platform="prizepicks", side="under", grade="B", chance=0.57, reason=None,
                                  shown_at="2026-12-03T01:02:00Z")], "2026-12-03T01:02:00Z")
    for asked in (None, {"F": "prizepicks"}, {"F": "underdog"}):
        got = shown.as_shown_many(["F"], asked)["F"]
        assert (got["record_id"], got["side"], got["grade"]) == ("r_pp", "under", "B"), asked
    assert shown.as_shown_many(["F"], {"F": "fanduel"})["F"]["record_id"] == "r_fd"     # the asked platform's own row
    rows = [dict(_gc_row("F", 0.40, 0.57, 0.03, 18.0), platform="prizepicks")]
    gc.score_rows(rows, {})
    assert gc.apply_as_shown(rows, gc._as_shown_snaps(rows)) == 1
    assert rows[0]["shown"] and rows[0]["lean"] == "under" and rows[0]["letter"] == "B"


def test_no_file_or_no_table_reads_empty():
    assert shown.as_shown_many(["f1"]) == {}
    shown.record("nba", [("f_main", "points", 24.5, {"po": 0.3, "pu": 0.7, "pp": 0.0, "v": "v", "mode": "S"})], "T")
    assert shown.as_shown_many(["f_main"]) == {}                               # main's file layout: no sh-2 table


def test_a_read_error_fails_the_reader_instead_of_reading_as_no_snapshot():
    """Review 2026-12-03 (transient failures never change grades): a shown.db that exists but cannot be read raises, so the
    results build / daily gradecheck fail and keep their last output, instead of re-scoring every forecast on today's
    rule. A missing file / a pre-sh-2 file (no table) still reads {} (test_no_file_or_no_table_reads_empty)."""
    from sports import results_public, store
    shown.record_as_shown([_entry("f1", "r1")], "T")
    shown.path().write_bytes(b"this is not a sqlite database" * 64)
    with pytest.raises(shown.AsShownReadError):
        shown.as_shown_many(["f1"])
    with pytest.raises(shown.AsShownReadError):
        gc._as_shown_snaps([_gc_row("f1", 0.52, 0.43, 0.05, 22.0)])
    con = store.connect()
    try:
        _settled_world(con, [("h1", 0.70, "over")])
        with pytest.raises(shown.AsShownReadError):
            _record(con)
    finally:
        con.close()
    src = Path(results_public.__file__).read_text(encoding="utf-8")
    lines = [ln.rstrip() for ln in src.splitlines()]
    assert "    asm = _shown.as_shown_many(by_fc)" in lines                       # no try / except around it


# ------------------------------------------------------------------------------------------------ snapshot build
def _fc(fid, po, pu, pp, kind="scout"):
    return {"forecast_id": fid, "kind": kind, "p_over": po, "p_under": pu, "p_push": pp, "model_version": "sm-1"}


def test_as_shown_entries_carry_the_served_basis_and_reason():
    xg = {c["name"]: c["x"] for c in json.loads(GRID_FIX.read_text(encoding="utf-8"))}
    sides = [{"side": "over", "offered": True}, {"side": "under", "offered": True}]
    qs = [{"forecast_id": "f_pb", "record_id": "r_pb", "platform": "underdog", "line": 20.0, "x": xg["pb1_C_pp10"],
           "sides": sides},
          {"forecast_id": "f_pbl", "record_id": "r_pbl", "platform": "underdog", "line": 20.0, "x": xg["pb1_C"],
           "sides": sides},                              # pb-1 limit: Lean on both bases - staked as main, no pb reason
          {"forecast_id": "f_n4", "record_id": "r_n4", "platform": "underdog", "line": 20.0, "x": xg["A_mkover_n4"],
           "sides": sides},
          {"forecast_id": "f_half", "record_id": "r_half", "platform": "underdog", "line": 20.5, "x": xg["half_over"],
           "sides": [{"side": "over", "offered": True}, {"side": "under", "offered": False}]},
          {"forecast_id": "f_held", "record_id": "r_held", "platform": "underdog", "line": 20.5,
           "x": {"b": "cap", "t": board_view.CAP_TEXT, "v": "cap-3"}, "sides": sides},
          {"forecast_id": "f_cf", "record_id": "r_cf", "platform": "underdog", "line": 20.5,
           "x": dict(xg["half_over"], gr="Lean", gr0="B", cr="cf-1", cfb="identity-fallback:unrecorded"), "sides": sides},
          {"forecast_id": None, "record_id": "r_lr", "platform": "underdog", "line": 21.0, "x": xg["half_over"],
           "line_read": {"f": "f_half"}, "sides": sides},                                    # a line read: never recorded
          {"forecast_id": "f_mkt", "record_id": "r_mkt", "platform": "underdog", "line": 20.5, "x": xg["half_over"],
           "sides": sides}]                                                                  # a market-only forecast
    fcs = {"f_pb": _fc("f_pb", 0.50, 0.40, 0.10), "f_pbl": _fc("f_pbl", 0.52, 0.43, 0.05),
           "f_n4": _fc("f_n4", 0.55, 0.40, 0.05), "f_half": _fc("f_half", 0.56, 0.44, 0.0),
           "f_held": _fc("f_held", 0.9, 0.1, 0.0), "f_cf": _fc("f_cf", 0.56, 0.44, 0.0),
           "f_mkt": _fc("f_mkt", 0.5, 0.5, 0.0, kind="market")}
    es = {e["record_id"]: e for e in snapshots.as_shown_entries("nba", [{"stat": "points", "quotes": qs}], fcs, "T")}
    assert set(es) == {"r_pb", "r_pbl", "r_n4", "r_half", "r_held", "r_cf"}
    pb = es["r_pb"]
    assert (pb["side"], pb["grade"], pb["chance"], pb["basis"]) == ("over", "Lean", 0.5556, "excl_push")
    assert (pb["p_win"], pb["p_loss"], pb["p_push"], pb["reason"]) == (0.50, 0.40, 0.10, "pb")
    assert pb["detail"]["gr0"] == "C" and pb["versions"]["pb"] == "pb-1" and pb["versions"]["pbasis"] == "pb-2"
    pbl = es["r_pbl"]
    assert (pbl["side"], pbl["grade"], pbl["chance"], pbl["basis"]) == ("over", "Lean", 0.5474, "excl_push")
    assert (pbl["p_win"], pbl["p_loss"], pbl["p_push"], pbl["reason"]) == (0.52, 0.43, 0.05, None)
    assert pbl["detail"]["gr0"] == "C" and "pb" not in pbl["detail"] and "pb" not in pbl["versions"]
    assert es["r_n4"]["reason"] == "pe" and es["r_n4"]["chance"] == 0.5789 and es["r_n4"]["grade"] == "Lean"
    h = es["r_half"]
    assert (h["basis"], h["chance"], h["p_win"], h["p_push"], h["offered"], h["reason"]) == \
        ("incl_push", 0.56, 0.56, 0.0, [True, False], None) and h["grade"] == "B"
    assert es["r_held"]["side"] is None and es["r_held"]["grade"] is None and es["r_held"]["reason"] == "hold:cap"
    assert "hs" not in es["r_held"]["detail"]                                 # a hold written without hs-1 stays as written
    assert es["r_cf"]["reason"] == "cf"                                       # precedence cf > pe > pb


def test_write_as_shown_never_breaks_the_build(monkeypatch):
    monkeypatch.setattr(shown, "record_as_shown", lambda es, now: (_ for _ in ()).throw(OSError("disk")))
    out = snapshots.write_as_shown({"league": "nba", "built_at": "T"}, [], {})
    assert out == {"error": "OSError: disk"}
    assert "write_as_shown(base_meta, board_rows, forecasts)" in Path(snapshots.__file__).read_text(encoding="utf-8")


# ------------------------------------------------------------------------------------------------ the record
def _settled_world(con, specs):
    from sports import settlement as settlement_mod
    from sports.tests import slip_world as w
    legs = w.world(con, [(pid, "T1", 1, side, p, {"_f": {"model": "sm-1"}}) for pid, p, side in specs])
    setts = [w.settlement(w.offer(pid, "T1", 1), s, "win" if s == "over" else "loss", 25.0)
             for pid, _p, _side in specs for s in ("over", "under")]
    settlement_mod.record(con, setts)
    return legs


def _record(con):
    from sports import results_public
    rows = [r for s in results_public.settlement_chunks(con, "nba") for r in results_public._rows_from(con, "nba", s)]
    return rows, results_public.grades(rows, "nba"), {r["forecast_id"]: r for r in results_public.recent(rows,
                                                                                                         league="nba")}


def test_record_reads_the_snapshot_when_present_and_old_forecasts_keep_todays_rule():
    from sports import store
    con = store.connect()
    try:
        legs = _settled_world(con, [("h1", 0.70, "over"), ("h2", 0.70, "over"), ("h3", 0.66, "over")])
        f1, f2, f3 = (legs[k][1].forecast_id for k in ("h1", "h2", "h3"))
        rows0, g0, rec0 = _record(con)                          # no snapshot at all: today's rule (main's output)
        shown.record_as_shown([_entry(f1, legs["h1"][0], chance=0.7368, p_win=0.70, p_push=0.05, grade="Lean",
                                      reason="pb"),
                               _entry(f3, legs["h3"][0], side=None, grade=None, chance=None, reason="hold:cap",
                                      basis="incl_push")], "2026-12-03T12:00:00Z")
        rows1, g1, rec1 = _record(con)
    finally:
        con.close()
    # f2 (served before sh-2, no snapshot): exactly what it showed before
    assert rec1[f2] == rec0[f2] and "chance_basis" not in rec0[f2]
    assert [r for r in rows1 if r["forecast_id"] == f2] == [r for r in rows0 if r["forecast_id"] == f2]
    # f1: the side, letter, printed chance and basis the board showed
    a = rec1[f1]
    assert (a["grade"], a["p_side"], a["chance_basis"], a["p_push"]) == ("Lean", 0.7368, "excl_push", 0.05)
    assert a["grade_why"] == board_view.PB_WHY and rec0[f1]["grade"] == "A"
    # f3: shown with no side -> not a lean in the record (it was one under today's rule)
    assert f3 in rec0 and f3 not in rec1
    n0 = {x["grade"]: x["n"] for x in g0["rows"]}
    n1 = {x["grade"]: x["n"] for x in g1["rows"]}
    assert n0 == {"A": 3, "B": 0, "C": 0, "Lean": 0} and n1 == {"A": 1, "B": 0, "C": 0, "Lean": 1}


# ------------------------------------------------------------------------------------------------ gradecheck
def _gc_row(fid, po, pu, pp, value, line=20.0):
    st = "push" if value == line else ("win" if (value > line) == (po > pu) else "loss")
    return {"fid": fid, "league": "nba", "stat": "points", "po": po, "pu": pu, "pp": pp, "mean": None, "line": line,
            "value": value, "status": st, "pm": None, "event": "e1", "variant": None, "l10": None, "iv": None,
            "platform": "underdog", "forecast_at": "2026-12-01T18:00:00Z", "start_utc": "2026-12-02T01:00:00Z",
            "home": None}


def test_gradecheck_scores_the_shown_basis_and_counts_pushes_apart():
    rows = [_gc_row("a", 0.49, 0.46, 0.05, 22.0), _gc_row("b", 0.52, 0.43, 0.05, 20.0),
            _gc_row("c", 0.66, 0.30, 0.04, 18.0), _gc_row("d", 0.66, 0.30, 0.04, 22.0), _gc_row("e", 0.56, 0.44, 0.0, 22.0,
                                                                                                21.5)]
    plain = gc.score_rows([dict(r) for r in rows], {})
    got = gc.score_rows([dict(r) for r in rows], {})
    snaps = {"a": {"side": "over", "grade": "Lean", "chance": 0.5158, "basis": "excl_push", "reason": "pb"},
             "b": {"side": "over", "grade": "Lean", "chance": 0.5474, "basis": "excl_push", "reason": "pb"},
             "c": {"side": None, "grade": None, "chance": None, "basis": "excl_push", "reason": "hold:cap"}}
    assert gc.apply_as_shown(got, snaps) == 3
    L, P = {r["fid"]: r for r in got}, {r["fid"]: r for r in plain}
    # a: today's unconditional rule has no lean (0.49); the board showed Over 51.6% excluding pushes -> scored as shown
    assert P["a"].get("lean") is None and L["a"]["lean"] == "over" and L["a"]["letter"] == "Lean" and L["a"]["hit"] == 1.0
    assert abs(L["a"]["p"] - 0.49 / 0.95) < 1e-9 and L["a"]["p_shown"] == 0.5158 and L["a"]["basis"] == "excl_push"
    # b: a push - never a hit or a miss, counted apart
    assert L["b"]["outcome"] == "push" and L["b"]["hit"] is None and L["b"]["shown"]
    assert L["c"]["lean"] is None and not L["c"]["shown"] and "letter" not in L["c"]
    for fid in ("d", "e"):                                   # no snapshot: exactly as score_rows made it
        assert L[fid] == P[fid]
    rep = gc.league_report(got, "nba", {})
    assert rep["counts"]["as_shown_snapshot_rows"] == 3 and rep["counts"]["as_shown_push"] == 1


# ------------------------------------------------------------------------------------------------ tracked picks
def test_tracked_pick_writes_its_as_shown_block_on_the_shown_basis(monkeypatch):
    from sports import picks, store
    from sports.tests import slip_world as w
    con = store.connect()
    try:
        monkeypatch.setattr(picks, "clock", lambda: w.NOW)
        legs = w.world(con, [("h1", "T1", 1, "over", 0.61)])
        rid, f = legs["h1"]
        ca = {"po": 0.52, "pu": 0.43, "pp": 0.05, "raw": [0.52, 0.43, 0.05], "v": "cal-mi-1:abc", "mode": "S",
              "src": "file", "f": f.forecast_id}
        monkeypatch.setattr(picks, "cal_quote", lambda lg, r, fid: dict(ca))
        item = {"platform": "underdog", "record_id": rid, "side": "over", "forecast_id": f.forecast_id,
                "shown": {"p_over": 0.52, "p_under": 0.43, "p_push": 0.05}, "surface": "board"}
        a = picks.check(con, dict(item))
        b = a["as_shown"]
        assert (b["side"], b["basis"], b["chance"], b["p_win"], b["p_loss"], b["p_push"]) == \
            ("over", "excl_push", round(0.52 / 0.95, 6), 0.52, 0.43, 0.05)
        assert b["offered"] == [True, True] and b["shown_at"] == a["tracked_at"] and b["versions"]["as"] == "sh-2"
        assert b["versions"]["conf"] == board_view.CONF_VERSION and b["versions"]["cal"] == "cal-mi-1:abc"
        assert a["displayed"] == {"p_over": 0.52, "p_under": 0.43, "p_push": 0.05}      # the raw record is unchanged
        # half line / no push: incl_push, the raw chance
        ca0 = dict(ca, po=0.61, pu=0.39, pp=0.0, raw=[0.61, 0.39, 0.0])
        monkeypatch.setattr(picks, "cal_quote", lambda lg, r, fid: dict(ca0))
        c = picks.check(con, dict(item, shown={"p_over": 0.61, "p_under": 0.39, "p_push": 0.0}))["as_shown"]
        assert (c["basis"], c["chance"]) == ("incl_push", 0.61)
    finally:
        con.close()
    # the member's list: the chance printed when tracked, on its basis; an old pick (no block) exactly as before
    row = {"payload": json.dumps(dict(a, pick_id="p1", player="P", side="over"))}
    v = picks._view(row, None)
    assert v["p_side"] == round(0.52 / 0.95, 6) and v["chance_basis"] == "excl_push" and v["p_push"] == 0.05
    old = dict(a, pick_id="p1", player="P", side="over")
    old.pop("as_shown")
    vo = picks._view({"payload": json.dumps(old)}, None)
    assert vo["p_side"] == 0.52 and "chance_basis" not in vo and "p_push" not in vo


# ------------------------------------------------------------------------------------------------ board JS (pb-2 A)
def test_grid_fixture_is_what_quote_x_serves(monkeypatch):
    # the grid is the pb-2 era's quote_x: cw-1204b (Amendment 2, SPORTS_CW_ALL_HELD) OFF reproduces it exactly; ON, the only
    # difference is the withholding mark on its held entries (the hub tests read the grid unmarked = an unheld row's view)
    monkeypatch.setenv("SPORTS_CW_ALL_HELD", "0")
    fix = json.loads(GRID_FIX.read_text(encoding="utf-8"))
    assert fix == json.loads(json.dumps(pb2_grid.build()))
    monkeypatch.setenv("SPORTS_CW_ALL_HELD", "1")
    on = json.loads(json.dumps(pb2_grid.build()))
    assert len(on) == len(fix) and any(c["x"].get("b") for c in fix)
    for a, b in zip(on, fix):
        assert a == (dict(b, x=dict(b["x"], wh="cw-1204b")) if b["x"].get("b") and b["league"] in ("nfl", "nba") else b)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_board_js_never_prints_a_letter_beside_a_chance_under_50():
    """Codex decision A: every grid quote through table.js propRow + the Grader cell (graderChances) and the printed
    basis sheets / Compare read (r.shown): when a letter is shown, the displayed lean chance is >= 50% - in the value
    AND in every rendered percentage of the lean side (text, title, aria)."""
    grid = json.loads(GRID_FIX.read_text(encoding="utf-8"))
    js = r"""
const R = require(process.argv[1]);
const G = JSON.parse(require('fs').readFileSync(process.argv[2], 'utf8'));
const T = "2026-12-03T20:59:00Z", NOW = Date.parse("2026-12-03T21:00:00Z");
console.log(JSON.stringify(G.map(c => {
  const fc = {f1: {id: "f1", m: "sm-1", mu: c.mu, po: c.po, pu: c.pu, pp: c.pp, at: T}};
  const m = {k: "k1", pid: "p1", n: "P", tm: "LAC", st: c.stat, e: c.league + ":espn:1",
             ev: {start_utc: "2026-12-03T23:00:00Z", status: "scheduled"},
             mk: c.mk ? {l: c.line, c: c.mk, at: {}} : null, q: [{r: "r1", p: c.platform, l: c.line, o: [1, 1], t: T, f: "f1", x: c.x}], kn: []};
  const r = R.propRow(m, m.q[0], {fc: fc, view: {}, now: NOW});
  return {name: c.name, lean: r.lean, pLean: r.pLean, shown: r.shown || null, cell: R.graderChances(r, r.scout)};
})));
"""
    res = subprocess.run(["node", "-e", js, str(ROOT / "web" / "sports" / "table.js"), str(GRID_FIX)], capture_output=True,
                         text=True, encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    out = {o["name"]: o for o in json.loads(res.stdout)}
    lettered = 0
    for c in grid:
        o, x = out[c["name"]], c["x"]
        if x.get("gr") not in LETTERS or not x.get("ln"):
            continue
        lettered += 1
        assert o["lean"] == x["ln"], c["name"]
        assert o["pLean"] >= 0.5, (c["name"], o["pLean"])
        if o["shown"]:
            assert o["shown"]["po" if x["ln"] == "over" else "pu"] >= 0.5, c["name"]
        tag = "O " if x["ln"] == "over" else "U "
        pcts = [float(v) for v in re.findall(re.escape(tag) + r"(\d+(?:\.\d+)?)%", o["cell"])]
        assert pcts and min(pcts) >= 50.0, (c["name"], o["cell"])
        if x.get("pbasis") == "excl_push":
            assert "Chance excluding pushes" in o["cell"] and "push " in o["cell"], c["name"]
            raw = "%s%.1f%%" % (tag, x["pl"] * 100)
            assert x["pl"] >= 0.5 or raw not in o["cell"], (c["name"], o["cell"])      # the raw P(win) is never printed
    assert lettered >= 12
    # every whole-line NBA grid row with a raw P(win) under 50% is lettered (so the scan above really covers them)
    assert {c["name"] for c in grid if c["league"] == "nba" and c["x"].get("ln") and c["x"]["pl"] < 0.5} <= \
        {c["name"] for c in grid if c["x"].get("gr") in LETTERS}


def test_card_three_chances_prints_the_excluding_pushes_basis():
    """app.js threeChances (the card's Over / Under / Push) is not a module: its pb-2 branch is pinned as text."""
    app = (ROOT / "web" / "sports" / "app.js").read_text(encoding="utf-8")
    body = re.search(r"function threeChances\(po, pu, pp, line, fcId, x\) \{.*?\n  \}\n", app, re.S).group(0)
    assert 'x.pbasis === "excl_push"' in body and 'sp("over", "Over", po / (1 - pp))' in body
    assert 'sp("under", "Under", pu / (1 - pp))' in body and "Chance excluding pushes · push " in body
    calls = re.findall(r"threeChances\(([^()]*)\)", app.replace(body, ""))
    # the Grader block (own forecast / calibrated / line read) and the live market block pass the quote's x: one basis per
    # card; the market-only model record (no live quote basis) prints its record as stored
    assert sum(1 for c in calls if c.endswith(", q.x")) == 5
    assert [c for c in calls if not c.endswith(", q.x")] == ["f.po, f.pu, f.pp, q.l, f.id"]


# ------------------------------------------------------------------------------------------------ cap-3 / l10 (Codex C)
CLAIM_WORDS = ("accura", "improv", "bad", "worse", "wrong", "lose", "losing", "loser", "proof", "proven", "trap", "avoid",
               "unsure", "stale")


def test_restored_side_holds_stay_inspectable_and_their_wording_claims_nothing():
    """Codex decision C: an n4s-1 side that the l10 / cap-3 rules then hold keeps its reason inspectable (x hold code +
    text, the as-shown reason) and no member text of these rules says the pick is bad or that accuracy improved."""
    mk = {"po": 0.64, "pu": 0.36, "pp": 0.0, "n": 3}
    x, code = board_view.quote_x("nba", "points", 0.60, 0.40, 22.0, 20.5, mk, [0, 10, 0, 10], platform="underdog")
    # hs-1 (review 2026-12-03): the hold keeps the side it holds as x["hs"] - inspectable, never a lean (no x["ln"])
    # cw-1204b (Amendment 2, 2026-12-04): a held NBA / NFL quote carries the withholding mark
    assert code == "l10_contra" and x == {"b": "l10_contra", "t": board_view.SANITY_TEXT["l10_contra"], "v": "sg-2",
                                          "hs": "over", "wh": "cw-1204b"}
    xc, cc = board_view.quote_x("nba", "points", 0.30, 0.70, 18.0, 20.5, {"po": 0.20, "pu": 0.80, "pp": 0.0, "n": 3},
                                [5, 10, 5, 10], platform="fanduel", own_po=0.20)
    assert cc is None and xc == {"b": "cap", "t": board_view.CAP_TEXT, "v": board_view.CAP_VERSION, "hs": "under",
                                 "wh": "cw-1204b"}
    # NFL: #109's x exactly (no hs; its served x is pinned byte for byte by test_cf1_golden_1203's NFL test)
    assert board_view._held_side({"b": "cap"}, "nfl", {"ln": "over"}) == {"b": "cap"}
    assert board_view._held_side({"b": "cap"}, "nba", {"ln": None}) == {"b": "cap"}
    sides = [{"side": "over", "offered": True}, {"side": "under", "offered": True}]
    qs = [{"forecast_id": "f1", "record_id": "r1", "platform": "underdog", "line": 20.5, "x": x, "sides": sides},
          {"forecast_id": "f2", "record_id": "r2", "platform": "fanduel", "line": 20.5, "sides": sides, "x": xc}]
    es = snapshots.as_shown_entries("nba", [{"stat": "points", "quotes": qs}],
                                    {"f1": _fc("f1", 0.60, 0.40, 0.0), "f2": _fc("f2", 0.30, 0.70, 0.0)}, "T")
    # scored as shown with no side (side / grade None), the held side and the reason both inspectable in the row
    assert [(e["reason"], e["side"], e["grade"], e["detail"]) for e in es] == [
        ("hold:l10_contra", None, None, {"b": "l10_contra", "hs": "over", "wh": "cw-1204b"}),     # + cw-1204b mark (Amendment 2)
        ("hold:cap", None, None, {"b": "cap", "hs": "under", "wh": "cw-1204b"})]
    texts = [board_view.N4_STAKE_TEXT, board_view.PB_STAKE_TEXT, board_view.PB_WHY, board_view.CAP_TEXT,
             board_view.SANITY_TEXT["l10_contra"], board_view.CHANCE_EXCL_LABEL,
             "market prices the lean side at least as high (max 2)"]
    for t in texts:
        assert not any(w in t.lower() for w in CLAIM_WORDS), t


# ------------------------------------------------------------------------------------------------ end to end / boundaries
def test_guard_row_to_shown_as_end_to_end_on_a_real_build_row():
    """The quote dicts the snapshot build really produces (guard_row on a market row): the as-shown row carries the offered
    sides, the push chance and the basis the served x states."""
    fcs = {"f1": {"forecast_id": "f1", "model_version": "sm-1", "kind": "scout", "p_over": 0.50, "p_under": 0.42,
                  "p_push": 0.08, "projection_mean": 20.4, "line": 20.0, "forecast_at": "2026-12-02T12:00:00Z"},
           "f2": {"forecast_id": "f2", "model_version": "sm-1", "kind": "scout", "p_over": 0.58, "p_under": 0.42,
                  "p_push": 0.0, "projection_mean": 21.5, "line": 20.5, "forecast_at": "2026-12-02T12:00:00Z"}}
    q1 = {"platform": "prizepicks", "record_id": "r1", "line": 20.0, "forecast_id": "f1", "variant": "standard",
          "last_seen_at": "T", "source_updated_at": None, "gradable": True,
          "sides": [{"side": "over", "offered": True}, {"side": "under", "offered": False}]}
    q2 = dict(q1, record_id="r2", line=20.5, forecast_id="f2",
              sides=[{"side": "over", "offered": True}, {"side": "under", "offered": True}])
    rows = [{"key": "nba:espn:9|p1|points|full_game", "event_id": "nba:espn:9", "player_id": "p1", "player": "P",
             "stat": "points", "quotes": [q1], "kalshi": [], "alternates": [], "market": None},
            {"key": "nba:espn:9|p1|points|full_game", "event_id": "nba:espn:9", "player_id": "p1", "player": "P",
             "stat": "points", "quotes": [q2], "kalshi": [], "alternates": [], "market": None}]
    for r in rows:
        snapshots.guard_row("nba", r, fcs, {"lines": {"20": [5, 5, 0, 10], "20.5": [5, 5, 0, 10]}}, "2026-12-03T12:00:00Z")
    assert q1["x"]["pbasis"] == "excl_push" and q1["x"]["pb"] is True
    shown.activation("2026-12-01T00:00:00Z")                 # sh-2 active since before these forecasts were made
    out = snapshots.write_as_shown({"league": "nba", "built_at": "2026-12-03T12:00:00Z"}, rows, fcs)
    assert out == {"version": "sh-2", "entries": 2, "pre_activation": 0, "new": 2}
    a = shown.as_shown_many(["f1", "f2"])
    assert a["f1"]["offered"] == [True, False] and a["f1"]["p_push"] == 0.08 and a["f1"]["basis"] == "excl_push"
    assert a["f1"]["chance"] == q1["x"]["pd"] and a["f1"]["p_win"] == 0.50 and a["f1"]["reason"] == "pb"
    assert a["f2"]["offered"] == [True, True] and a["f2"]["p_push"] == 0.0 and a["f2"]["basis"] == "incl_push"
    assert a["f2"]["chance"] == 0.58 and a["f2"]["grade"] == q2["x"]["gr"]
    # the next build serves the same forecasts again: nothing new, the first rows stay
    assert snapshots.write_as_shown({"league": "nba", "built_at": "2026-12-03T12:05:00Z"}, rows, fcs)["new"] == 0


def test_activation_boundary_a_forecast_made_before_sh2_is_never_relabelled():
    """Codex decision B ("do not relabel old forecasts ... when new rules deploy"; review 2026-12-03 reversed the earlier
    pin): the first sh-2 build writes its activation time and NO row for a forecast made before it - a forecast still on
    the board at deploy keeps today's rule in the record and gradecheck. A forecast made after activation is recorded as
    served. Activation is written even by a build that records nothing, so sh-2 does start."""
    sides = [{"side": "over", "offered": True}, {"side": "under", "offered": True}]
    xg = {c["name"]: c["x"] for c in json.loads(GRID_FIX.read_text(encoding="utf-8"))}
    q_old = {"forecast_id": "f_old", "record_id": "r_old", "platform": "underdog", "line": 20.0, "x": xg["pb1_C"],
             "sides": sides}
    q_new = dict(q_old, forecast_id="f_new", record_id="r_new")
    fcs = {"f_old": dict(_fc("f_old", 0.52, 0.43, 0.05), forecast_at="2026-12-03T11:50:00Z"),
           "f_new": dict(_fc("f_new", 0.52, 0.43, 0.05), forecast_at="2026-12-03T12:03:00Z"),
           "f_none": _fc("f_none", 0.52, 0.43, 0.05)}
    rows = [{"stat": "points", "quotes": [q_old]}]
    first = snapshots.write_as_shown({"league": "nba", "built_at": "2026-12-03T12:00:00Z"}, rows, fcs)
    assert first == {"version": "sh-2", "entries": 1, "pre_activation": 1, "new": 0}
    con = sqlite3.connect(shown.path())
    try:
        assert dict(con.execute("SELECT k, v FROM shown_as_meta")) == {"activated_at": "2026-12-03T12:00:00Z",
                                                                       "version": "sh-2"}
    finally:
        con.close()
    q_none = dict(q_old, forecast_id="f_none", record_id="r_none")
    rows2 = [{"stat": "points", "quotes": [q_old, q_new, q_none]}]
    second = snapshots.write_as_shown({"league": "nba", "built_at": "2026-12-03T12:05:00Z"}, rows2, fcs)
    assert second == {"version": "sh-2", "entries": 3, "pre_activation": 2, "new": 1}
    got = shown.as_shown_many(["f_old", "f_new", "f_none"])
    assert set(got) == {"f_new"} and got["f_new"]["grade"] == "Lean"
    # a later deploy never moves the activation time
    shown.activation("2026-12-09T00:00:00Z")
    assert snapshots.write_as_shown({"league": "nba", "built_at": "2026-12-09T00:00:00Z"}, rows2, fcs)["pre_activation"] == 2


def test_tracked_pick_with_a_raw_chance_under_50_records_the_printed_chance(monkeypatch):
    from sports import picks, store
    from sports.tests import slip_world as w
    con = store.connect()
    try:
        monkeypatch.setattr(picks, "clock", lambda: w.NOW)
        legs = w.world(con, [("h1", "T1", 1, "over", 0.61)])
        rid, f = legs["h1"]
        ca = {"po": 0.49, "pu": 0.46, "pp": 0.05, "raw": [0.49, 0.46, 0.05], "v": "cal-mi-1:abc", "mode": "S",
              "src": "file", "f": f.forecast_id}
        monkeypatch.setattr(picks, "cal_quote", lambda lg, r, fid: dict(ca))
        # the board marked this quote Lean (the slip_world model is not a Grader model, so the letter is stated here)
        monkeypatch.setattr(picks, "research_grade", lambda *a, **k: "Lean")
        item = {"platform": "underdog", "record_id": rid, "side": "over", "forecast_id": f.forecast_id, "grade": "Lean",
                "shown": {"p_over": 0.49, "p_under": 0.46, "p_push": 0.05}, "surface": "board"}
        a = picks.check(con, dict(item))
    finally:
        con.close()
    assert a["as_shown"]["chance"] == round(0.49 / 0.95, 6) and a["as_shown"]["basis"] == "excl_push"
    v = picks._view({"payload": json.dumps(dict(a, pick_id="p1", player="P", side="over"))}, None)
    assert v["grade_shown"] == "Lean" and a["as_shown"]["grade"] == "Lean"     # a letter IS shown beside this chance
    assert v["p_side"] >= 0.5 and v["chance_basis"] == "excl_push"            # ... and it is never under 50%


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_card_three_chances_render_over_the_grid():
    """app.js threeChances rendered (extracted block, as tests/test_bugs_ui_1106 does for the hub): every lettered grid
    quote prints its lean side at >= 50%, an excl_push quote prints the label and the push chance."""
    js = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[1], "utf8").replace(/\r\n/g, "\n");
const i = src.indexOf("  function threeChances(po, pu, pp, line, fcId, x) {"), j = src.indexOf("\n  }\n", i);
const make = new Function("S", "esc", src.slice(i, j + 4) + "\nreturn threeChances;");
const S = {pct0: p => (p * 100).toFixed(1) + "%", wholeLine: l => Math.abs(l - Math.round(l)) < 1e-9};
const tc = make(S, s => String(s));
const G = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
console.log(JSON.stringify(G.map(c => ({name: c.name, html: tc(c.po, c.pu, c.pp, c.line, "f1", c.x)}))));
"""
    res = subprocess.run(["node", "-e", js, str(ROOT / "web" / "sports" / "app.js"), str(GRID_FIX)], capture_output=True,
                         text=True, encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    out = {o["name"]: o["html"] for o in json.loads(res.stdout)}
    n = 0
    for c in json.loads(GRID_FIX.read_text(encoding="utf-8")):
        x, h = c["x"], out[c["name"]]
        if x.get("gr") not in LETTERS or not x.get("ln"):
            continue
        n += 1
        side = x["ln"]
        p = float(re.search(r'class="sw-p ' + side + r'"[^>]*>(\d+(?:\.\d+)?)%', h).group(1))
        assert p >= 50.0, (c["name"], h)
        if x.get("pbasis") == "excl_push":
            assert "Chance excluding pushes · push " in h and 'data-basis="excl_push"' in h, c["name"]
    assert n >= 12


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
