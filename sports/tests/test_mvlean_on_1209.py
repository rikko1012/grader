"""mvlean-on-1209: NBA rule mvlean-1 defaults ON from MVLEAN_FROM_DEFAULT (2026-12-10T00:00:00Z). NBA_MVLEAN1=0 is the
rollback (byte-identical to the board and record before the release); the record never rewrites what members were shown
(a forecast saved before FROM keeps its letter). Every name, line and probability is a TEST FIXTURE."""
import json

import pytest

from sports import grade_rules, results_public, snapshots
from sports.tests.test_grade_rules_1121 import _build_world, _rec

FLAGS = ("NBA_MVLEAN1", "NBA_MVLEAN1_FROM", "NBA_BEST_PROP", "SPORTS_PP_ONESIDED", "SPORTS_LATEST_LINE")
NOW = "2026-12-20T00:00:00Z"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in FLAGS:
        monkeypatch.delenv(k, raising=False)


def test_defaults():
    assert grade_rules.mvlean_on("nba") and not grade_rules.mvlean_on("nfl")
    assert grade_rules.mvlean_from() == "2026-12-10T00:00:00Z"
    assert not grade_rules.mvlean_active("nba", "2026-12-09T23:59:59Z")
    assert grade_rules.mvlean_active("nba", "2026-12-10T00:00:00Z")


# --------------------------------------------------------------------------------------------- the record
def _prop(i, at0, at1, lean="over", outcome="over", p=0.70, as_shown=None):
    """One prop whose pick'em line moved 1.0 toward Grader's side between its first and newest forecast."""
    rows = []
    for j, (ln, at) in enumerate(((20.5, at0), (21.5 if lean == "over" else 19.5, at1))):
        r = _rec(f"f{i}{j}", ln, at, lean=lean, outcome=outcome, p=p, mean=24.0 if lean == "over" else 17.0)
        r.update(player_id=f"p{i}", event_id=f"nba:espn:{i}", settled_at=at1[:10] + "T23:00:00Z")
        if as_shown and j == 1:
            r["as_shown"] = dict(as_shown, side=lean)
        rows.append(r)
    return rows


def _pre_from():
    """Settled props whose shown forecasts were saved BEFORE the default FROM: moved > 0.75 toward Grader's side (the
    rule would demote them), with and without an sh-2 as-shown letter, Over and Under."""
    return (_prop(1, "2026-12-01T12:00:00Z", "2026-12-08T12:00:00Z")
            + _prop(2, "2026-12-02T12:00:00Z", "2026-12-09T23:59:59Z", lean="under", outcome="over", p=0.57)
            + _prop(3, "2026-12-03T12:00:00Z", "2026-12-09T20:00:00Z",
                    as_shown={"grade": "A", "chance": 0.7, "basis": "incl_push"}))


def _block(rows):
    return results_public.league_block(None, "nba", NOW, iter([dict(r) for r in rows]))


def _grades(block):
    return {g["grade"]: (g["n"], g["wins"], g["losses"]) for g in block["grades"]["rows"]}


def test_record_rows_before_from_never_change(monkeypatch):
    """The whole NBA record block (Grades table, recent list, every count) is identical with the rule on by default and
    with the rollback NBA_MVLEAN1=0 when every forecast was saved before FROM - including rows the rule would demote."""
    rows = _pre_from()
    on = _block(rows)
    monkeypatch.setenv("NBA_MVLEAN1", "0")
    off = _block(rows)
    assert on == off
    assert _grades(on)["Lean"][0] == 0 and _grades(on)["A"][0] == 2 and _grades(on)["B"][0] == 1
    acc = grade_rules.RecordPreview("2026-12-01T00:00:00Z")          # ... and the rule WOULD demote all three
    for r in results_public.representative([dict(x) for x in rows]):
        acc.add(r, results_public.preview_letter("nba", r))
    assert acc.result()["would_demote"] == 3


def test_record_rows_from_from_on_are_shown_as_lean_and_rollback_restores_them(monkeypatch):
    rows = _pre_from() + _prop(4, "2026-12-10T00:00:00Z", "2026-12-11T18:00:00Z")      # saved at / after FROM
    on = _block(rows)
    assert _grades(on)["Lean"] == (1, 1, 0) and _grades(on)["A"][0] == 2
    rec = {r["forecast_id"]: r for r in on["recent"]}
    assert rec["f41"]["grade"] == "Lean" and rec["f41"]["grade_why"] == grade_rules.MV_WHY and rec["f41"]["side"] == "over"
    assert rec["f11"]["grade"] == "A" and rec["f31"]["grade"] == "A"                     # before FROM: unchanged
    monkeypatch.setenv("NBA_MVLEAN1", "0")
    off = _block(rows)
    assert _grades(off)["Lean"][0] == 0 and _grades(off)["A"][0] == 3
    monkeypatch.setenv("NBA_MVLEAN1", "1")
    monkeypatch.setenv("NBA_MVLEAN1_FROM", "never")                                     # env still overrides
    assert _block(rows) == off


# --------------------------------------------------------------------------------------------- the board
def _snapshot(base, monkeypatch, moved_line=20.5):
    from sports import store
    monkeypatch.setattr(snapshots, "now_utc", lambda: "2026-10-23T21:00:01Z")
    con = store.connect()
    r2, _ = _build_world(con, moved_line)
    snapshots.build(con, "nba", now="2026-10-23T21:00:00Z", base=base, history=False, results=False)
    con.close()
    root = snapshots.snap_root(base) / "nba"
    return r2, {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*.json"))}


def _x(files, rid):
    pf = json.loads(files[f"players/{snapshots.safe_name('nba:player:espn:3134907')}.json"])
    return {q["record_id"]: q for r in pf["markets"] for q in r["quotes"]}[rid]["x"]


def test_board_default_on_leaves_forecasts_before_from_alone_and_rollback_is_identical(tmp_path, monkeypatch):
    """Forecasts saved before FROM (the fixture's Oct 23 forecasts): the default-on board equals the NBA_MVLEAN1=0 board
    file for file; only the manifest's grade_rules.mvlean on / from and the admin preview's flag fields differ."""
    r2, on = _snapshot(tmp_path / "on", monkeypatch)
    monkeypatch.setenv("NBA_MVLEAN1", "0")
    _, off = _snapshot(tmp_path / "off", monkeypatch)
    assert _x(on, r2)["gr"] == "A" and "mr" not in _x(on, r2)
    assert set(on) == set(off)
    differ = sorted(k for k in on if on[k] != off[k])
    assert differ == ["manifest.json", snapshots.MVLEAN_PREVIEW_FILE], differ
    m_on, m_off = json.loads(on["manifest.json"]), json.loads(off["manifest.json"])
    assert m_off["grade_rules"]["mvlean"] == {"version": "mvlean-1", "on": False, "from": None,
                                              "open_keys": m_on["grade_rules"]["mvlean"]["open_keys"]}
    assert m_on["grade_rules"]["mvlean"]["on"] is True and m_on["grade_rules"]["mvlean"]["from"] == "2026-12-10T00:00:00Z"
    # per-process / per-build bookkeeping: shown.db first-write counts (as_shown), the player-context run summary and timings
    skip = ("grade_rules", "as_shown", "player_context", "build_s", "build_rss_mb", "build_stage_s")
    assert {k: v for k, v in m_on.items() if k not in skip} == {k: v for k, v in m_off.items() if k not in skip}
    p_on, p_off = json.loads(on[snapshots.MVLEAN_PREVIEW_FILE]), json.loads(off[snapshots.MVLEAN_PREVIEW_FILE])
    assert {k: v for k, v in p_on.items() if k not in ("flag_on", "from")} == \
        {k: v for k, v in p_off.items() if k not in ("flag_on", "from")}


def test_board_default_on_shows_lean_for_forecasts_from_from(tmp_path, monkeypatch):
    """The default path end to end (no variable set): once FROM has passed for the forecast, the moved A is a Lean with
    its side kept, the letter before it in gr0, the open line and the tooltip; the grade marks carry it."""
    monkeypatch.setattr(grade_rules, "MVLEAN_FROM_DEFAULT", "2026-10-01T00:00:00Z")
    r2, files = _snapshot(tmp_path, monkeypatch)
    x = _x(files, r2)
    assert (x["gr"], x["ln"], x["gr0"], x["mr"], x["mo"], x["mw"]) == ("Lean", "over", "A", "mvlean-1", 19.5,
                                                                         grade_rules.MV_WHY)
    marks = json.loads(files["grade_marks.json"])["marks"]
    assert marks[r2]["gr"] == "Lean" and marks[r2]["mr"] == "mvlean-1"
    assert json.loads(files[snapshots.MVLEAN_PREVIEW_FILE])["would_lean"] == 1     # preview = the rule
