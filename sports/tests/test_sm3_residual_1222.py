"""sports.model.sm3_residual: Gemini's formulas, and the layer as members get it (in front of cal-mi, saved forecasts untouched)."""
import copy
import json
import math
import re
import sqlite3

import pytest

from sports import board_view, config, sheets, snapshots
from sports.model import cal, daily, sm3_residual
from sports.tests.test_grades_daily_mem_1211 import build

RAW = {"M": [0.0, 0.2, 0.9], "S": [0.0, 0.4]}
NOW = "2026-12-22T12:05:00Z"
START = "2026-12-23T00:30:00Z"


def test_sm3_flag_default_off_in_tests_and_toggles(monkeypatch):
    monkeypatch.delenv("SPORTS_SM3_RESIDUAL", raising=False)
    assert sm3_residual.enabled() is False
    monkeypatch.setenv("SPORTS_SM3_RESIDUAL", "1")
    assert sm3_residual.enabled() is True
    monkeypatch.setenv("SPORTS_SM3_RESIDUAL", "0")
    assert sm3_residual.enabled() is False


def test_sm3_nba_assists_and_points_shift_and_preserve_push():
    # NBA assists: higher line and more rest lower P(Over)
    po_lo, pu_lo, pp_lo, ok1 = sm3_residual.adjust_probs("nba", "assists", 4.5, {"rest_days": 1.0}, 0.50, 0.45, 0.05)
    po_hi, pu_hi, pp_hi, ok2 = sm3_residual.adjust_probs("nba", "assists", 9.5, {"rest_days": 4.0}, 0.50, 0.45, 0.05)
    assert ok1 and ok2
    assert math.isclose(pp_lo, 0.05) and math.isclose(pp_hi, 0.05)
    assert math.isclose(po_lo + pu_lo + pp_lo, 1.0)
    assert po_lo > po_hi

    # NBA points: season avg well above line -> mean-reversion lowers P(Over)
    po_a, _, _, ok_a = sm3_residual.adjust_probs("nba", "points", 20.5, {"rest_days": 2.0, "szn_pts": 18.0, "l5_pts": 18.0}, 0.52, 0.48, 0.0)
    po_b, _, _, ok_b = sm3_residual.adjust_probs("nba", "points", 20.5, {"rest_days": 2.0, "szn_pts": 26.0, "l5_pts": 28.0}, 0.52, 0.48, 0.0)
    assert ok_a and ok_b
    assert po_a > po_b


def test_sm3_nba_rebounds_and_threes_preserve_side():
    for st in ("rebounds", "threes"):
        po, pu, pp, ok = sm3_residual.adjust_probs("nba", st, 6.5, {}, 0.70, 0.30, 0.0)
        assert ok
        assert po > 0.5 and po < 0.70
        assert math.isclose(po + pu + pp, 1.0)


@pytest.mark.parametrize("stat", sm3_residual.NFL_STATS)
def test_sm3_nfl_veteran_prior_n_reduces_over_bias(stat):
    po_rookie, pu_r, pp_r, ok_r = sm3_residual.adjust_probs("nfl", stat, 50.5, {"prior_n": 3}, 0.50, 0.50, 0.0)
    po_vet, pu_v, pp_v, ok_v = sm3_residual.adjust_probs("nfl", stat, 50.5, {"prior_n": 50}, 0.50, 0.50, 0.0)
    assert ok_r and ok_v
    assert po_rookie > po_vet
    assert math.isclose(po_rookie + pu_r + pp_r, 1.0)
    assert math.isclose(po_vet + pu_v + pp_v, 1.0)


def test_sm3_unmapped_league_or_stat_is_noop():
    po, pu, pp, ok = sm3_residual.adjust_probs("soccer", "shots", 1.5, {}, 0.60, 0.40, 0.0)
    assert not ok and (po, pu, pp) == (0.60, 0.40, 0.0)


# ------------------------------------------------------------------------------------------------ as members get it
@pytest.fixture
def served(monkeypatch):
    """cal-mi on for the four NBA stats, the layer on with its committed start (no daily fit yet)."""
    from sports.tests import cf1_golden_pipeline as pipe
    pipe.production_containment(monkeypatch)
    params = {f"nba:{st}": dict(RAW, on=True) for st in sm3_residual.NBA_STATS}
    monkeypatch.setattr(cal, "load", lambda force=False: ({"params": params, "sha": "ab" * 8}, "file"))
    monkeypatch.setenv("SPORTS_SM3_RESIDUAL", "1")
    return params


def _fc(po, mu, line, rest=1.0):
    return {"forecast_id": "f1", "model_version": "sm-1", "kind": "scout", "p_over": po, "p_under": 1 - po, "p_push": 0.0,
            "projection_mean": mu, "line": line, "forecast_at": NOW, "research_only": True, "for_revision": None,
            "detail": {"interval": [1, 20], "factors": [{"id": "rest_days", "label": "Rest days", "value": rest}]}}


def _q(line, rid="r1", platform="prizepicks", variant="standard", lr=None):
    return {"platform": platform, "record_id": rid, "line": line, **({"line_read": lr} if lr else {"forecast_id": "f1"}),
            "variant": variant, "last_seen_at": NOW, "source_updated_at": None, "gradable": True,
            "sides": [{"side": "over", "offered": True}, {"side": "under", "offered": True}]}


def _g(start, pts, season_type="regular", participation="played"):
    return {"start_utc": start, "season_type": season_type, "participation": participation, "values": {"points": pts}}


GAMES = [_g("2026-12-20T00:00:00Z", 30.0), _g("2026-12-18T00:00:00Z", 10.0), _g("2026-04-10T00:00:00Z", 50.0),
         _g("2026-10-10T00:00:00Z", 99.0, "preseason"), _g("2026-12-01T00:00:00Z", None, participation="did_not_play")]


def _row(stat, quotes, alternates=()):
    return {"key": f"nba:e|p1|{stat}|full_game", "event_id": "nba:e", "player_id": "p1", "player": "P", "stat": stat,
            "quotes": list(quotes), "kalshi": [], "alternates": list(alternates), "market": None}


def _board(stat, fc, quotes, alternates=(), games=GAMES):
    row = _row(stat, quotes, alternates)
    inputs = sm3_residual.row_inputs("nba", row, games, {"f1": fc}, START)
    if inputs:
        row["sm3"] = inputs
    snapshots.guard_row("nba", row, {"f1": fc}, None, NOW)
    return row


def test_only_the_markets_that_won_are_live(monkeypatch):
    assert {k for k, v in sm3_residual.LIVE.items() if v} == {("nba", "assists"), ("nba", "points")}
    assert set(sm3_residual.LIVE) == {("nba", s) for s in sm3_residual.NBA_STATS} | {("nfl", s) for s in sm3_residual.NFL_STATS}
    monkeypatch.setenv("SPORTS_SM3_RESIDUAL", "1")
    assert sm3_residual.on("nba", "assists") and not sm3_residual.on("nba", "threes") and not sm3_residual.on("nfl", "rec")
    monkeypatch.setenv("SPORTS_SM3_RESIDUAL", "0")
    assert not sm3_residual.on("nba", "assists")


@pytest.mark.parametrize("stat", sm3_residual.NBA_STATS)
def test_switch_off_or_not_live_shows_exactly_the_previous_chance(served, monkeypatch, stat):
    fc = _fc(0.40, 5.0, 5.5)
    on = _board(stat, fc, [_q(5.5)])
    monkeypatch.setenv("SPORTS_SM3_RESIDUAL", "0")
    off = _board(stat, fc, [_q(5.5)])
    before = _row(stat, [_q(5.5)])                       # the board as it was built before the layer existed
    snapshots.guard_row("nba", before, {"f1": fc}, None, NOW)
    assert off == before and "sm3" not in off and "sm3" not in off["quotes"][0]["cal"]
    if stat in ("rebounds", "threes"):
        assert on == before
    else:
        a, b = on["quotes"][0]["cal"], off["quotes"][0]["cal"]
        assert a["sm3"] == sm3_residual.VERSION and a["po"] != b["po"] and a["raw"] == b["raw"] == [0.4, 0.6, 0.0]


def test_a_switch_turned_off_after_the_player_file_was_written(served, monkeypatch):
    row = _board("assists", _fc(0.40, 5.0, 5.5), [_q(5.5)])
    monkeypatch.setenv("SPORTS_SM3_RESIDUAL", "0")
    ca = board_view.calibrated("nba", "assists", 0.4, 0.6, 0.0, "sm-1", None, 5.5, row["sm3"])
    assert ca == board_view.calibrated("nba", "assists", 0.4, 0.6, 0.0, "sm-1", None)


def test_the_shown_chance_is_cal_mi_on_the_sm3_chance(served):
    row = _board("assists", _fc(0.40, 5.0, 5.5, rest=1.0), [_q(5.5)])
    z = 0.35 * math.log(0.4 / 0.6) + 0.40497 - 0.06126 * 5.5 - 0.09066 * 1.0
    add = sm3_residual.defaults()["nba:assists"]["S"]
    want = 1 / (1 + math.exp(-((0.0 + add[0]) + (0.4 + add[1]) * z)))
    assert row["quotes"][0]["cal"]["po"] == pytest.approx(want, abs=1e-6)


def test_version_marks_other_code_reads_exactly_do_not_change(served):
    fc = _fc(0.40, 5.0, 5.5)
    fc.update(artifact_version="sm-1:5ec8adf73a6dad18", calibration_version="cal-1:1,1")
    kept = copy.deepcopy(fc)
    ca = _board("assists", fc, [_q(5.5)])["quotes"][0]["cal"]
    assert fc == kept                                    # rotation projections, Auto-build results and replays key on these
    assert re.fullmatch(r"(?:cal-mi-1|pc-1|ac-2):[a-f0-9]{16}", ca["v"])         # sports/auto_build_results.py _proof


def test_holds_read_the_raw_chance(served, monkeypatch):
    seen = []
    real = board_view.quote_x
    monkeypatch.setattr(board_view, "quote_x", lambda *a, **k: seen.append(k["raw"]) or real(*a, **k))
    _board("points", _fc(0.97, 40.0, 20.5), [_q(20.5)])
    assert seen and all(r == (0.97, pytest.approx(0.03)) for r in seen)


def test_an_alternate_moves_with_its_main_line_and_stays_in_order(served):
    lr = lambda ln, po: {"f": "f1", "ln": 25.5, "po": po, "pu": 1 - po, "pp": 0.0}        # noqa: E731
    row = _board("points", _fc(0.50, 25.0, 25.5), [_q(25.5)],
                 [_q(x, f"a{x}", variant="alternate", lr=lr(x, p)) for x, p in ((20.5, 0.64), (23.5, 0.55), (27.5, 0.46), (30.5, 0.38))])
    by = {q["line"]: q["cal"]["po"] for q in row["quotes"] + row["alternates"]}
    assert [by[x] for x in sorted(by)] == sorted(by.values(), reverse=True) and len(set(by.values())) == 5
    assert row["sm3"]["lines"] == [25.5]


def test_the_sheet_prints_the_boards_chance(served, monkeypatch):
    monkeypatch.setattr(sheets.board_view, "row_summary", lambda *a, **k: {"lines": {}})
    fc = _fc(0.42, 24.0, 25.5)
    board = _board("points", fc, [_q(25.5)], [_q(23.5, "r3", variant="alternate", lr={"f": "f1", "ln": 25.5, "po": 0.5, "pu": 0.5, "pp": 0.0})])
    saved = copy.deepcopy(board)
    for z in saved["quotes"] + saved["alternates"]:
        z.pop("x", None), z.pop("cal", None)
    saved.update(position="G", team="A", stat_label="Points", primary=True, capability=None)
    ms, _, _ = sheets.sheet_markets({"markets": [saved], "forecasts": {"f1": fc}}, None, "prizepicks",
                                    {"nba:e": {"start_utc": START}}, NOW)
    got = {c["r"]: c for c in ms[0]["q"]}
    for z in board["quotes"] + board["alternates"]:
        assert got[z["record_id"]]["ca"] == z["cal"] and z["cal"]["sm3"]


def test_points_inputs_are_this_season_and_the_last_five_played(served):
    inp = sm3_residual.row_inputs("nba", _row("points", [_q(20.5)]), GAMES, {"f1": _fc(0.5, 20.0, 20.5, rest=3.0)}, START)
    assert inp == {"lines": [20.5], "rest_days": 3.0, "szn_pts": 20.0, "l5_pts": 30.0}
    none = [g for g in GAMES if g["start_utc"] < "2026-09"]      # nobody has a season average before his first game
    for games in ([], None, none):
        assert sm3_residual.row_inputs("nba", _row("points", [_q(20.5)]), games, {"f1": _fc(0.5, 20.0, 20.5)}, START) is None
    assert sm3_residual.row_inputs("nba", _row("points", [_q(20.5, platform="fanduel")]), GAMES, {"f1": _fc(0.5, 20.0, 20.5)}, START) is None
    assert sm3_residual.row_inputs("nba", _row("points", [_q(20.5)]), [{"bad": 1}], {"f1": _fc(0.5, 20.0, 20.5)}, START) is None


def _history(games, player="p1"):
    h = sqlite3.connect(":memory:")
    h.execute("CREATE TABLE games (league, game_id, season_type, start_utc)")
    h.execute("CREATE TABLE nba_pg (game_id, player_id, played, pts)")
    for i, g in enumerate(games):
        h.execute("INSERT INTO games VALUES ('nba', ?, ?, ?)", (f"g{i}", g["season_type"], g["start_utc"]))
        h.execute("INSERT INTO nba_pg VALUES (?, ?, ?, ?)", (f"g{i}", player, int(g["participation"] == "played"), g["values"]["points"]))
    return h


@pytest.mark.parametrize("start", [START, "2026-12-23T00:30Z"])      # some sources leave the seconds out
def test_the_daily_fit_reads_the_same_inputs_as_the_board(served, start):
    own = _g("2026-12-23T00:30:00Z", 60.0)               # the settled game itself is in the history by then: never counted
    icon = sqlite3.connect(":memory:")
    icon.execute("CREATE TABLE inputs (forecast_id, row_json)")
    icon.execute("INSERT INTO inputs VALUES ('x', ?)", (json.dumps({"rest_days": 1.0, "player_id": "p1", "start_utc": start}),))
    rows = [{"fid": "x", "league": "nba", "stat": st, "event": "e", "line": 20.5, "ps": 0.45, "forecast_at": "2026-12-22T20:00:00Z"}
            for st in ("points", "assists", "threes")]
    assert sm3_residual.attach(rows, icon, _history(GAMES + [own])) == 2 and "ps3" not in rows[2]
    for r in rows[:2]:
        inp = sm3_residual.row_inputs("nba", _row(r["stat"], [_q(20.5)]), [own] + GAMES, {"f1": _fc(0.45, 20.0, 20.5)}, start)
        assert r["ps3"] == pytest.approx(sm3_residual.chance("nba", r["stat"], 20.5, inp, 0.45, 0.55), abs=1e-6)


def test_a_damaged_start_file_leaves_the_previous_chance(served, monkeypatch, tmp_path):
    obj = json.loads(sm3_residual.DEFAULT_PATH.read_text(encoding="utf-8"))
    assert set(obj["add"]) == set(sm3_residual.defaults()) == {"nba:assists", "nba:points"}
    obj["add"]["nba:assists"]["M"][0] += 0.1             # sha no longer matches
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(obj), encoding="utf-8")
    monkeypatch.setattr(sm3_residual, "DEFAULT_PATH", bad)
    sm3_residual.defaults.cache_clear()
    try:
        assert "sm3" not in _board("assists", _fc(0.4, 5.0, 5.5), [_q(5.5)])["quotes"][0]["cal"]
    finally:
        sm3_residual.defaults.cache_clear()


# ------------------------------------------------------------------------------------------------------ the daily fit
def _fit(monkeypatch, tmp_path, flag):
    m = build(tmp_path / "model", keys=600, edge_cases=False)
    (m / "fwd").mkdir(exist_ok=True)
    h = sqlite3.connect(m / "fwd" / "history.db")
    h.execute("CREATE TABLE games (league, game_id, season_type, start_utc)")
    h.execute("CREATE TABLE nba_pg (game_id, player_id, played, pts)")
    h.execute("INSERT INTO games VALUES ('nba', 'g', 'regular', '2026-10-21T00:00:00Z')")
    h.executemany("INSERT INTO nba_pg VALUES ('g', ?, 1, 15.0)", [(f"nba:p{i}",) for i in range(300)])
    h.commit(), h.close()
    monkeypatch.setenv("SPORTS_SM3_RESIDUAL", flag)
    cal.reset_cache()
    out = daily.autofit(daily.paths(), "2026-11-11", {})
    return out, json.loads(cal.weights_path().read_text(encoding="utf-8"))


def test_the_daily_fit_keeps_todays_numbers_and_adds_the_layers(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "a")
    out0, off = _fit(monkeypatch, tmp_path / "a", "0")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "b")
    out1, on = _fit(monkeypatch, tmp_path / "b", "1")
    assert "sm3" not in out0 and not any("sm3" in p for p in off["params"].values())
    blocks = {k: p.pop("sm3") for k, p in on["params"].items() if "sm3" in p}
    assert set(blocks) == {"nba:assists", "nba:points"} and all(sm3_residual.block_ok(b) for b in blocks.values())
    assert on["params"] == off["params"]                 # switching the layer off needs no refit
    assert out1["sm3"]["rows"] > 100 and set(out1["sm3"]["markets"]) == {f"{k} {sm3_residual.VERSION}" for k in blocks}
    log = [json.loads(x) for x in daily.paths()["cal_log"].read_text().splitlines()]
    assert {x["market"] for x in log if "sm3" in x["market"]} == set(out1["sm3"]["markets"])
    assert all(x["verdict"].endswith("than today") for x in log if "sm3" in x["market"])


@pytest.mark.parametrize("broken", ["attach", "fit_blocks"])
def test_a_fault_in_the_layer_never_costs_the_other_markets_their_fit(monkeypatch, tmp_path, broken):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "a")
    _, off = _fit(monkeypatch, tmp_path / "a", "0")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "b")
    monkeypatch.setattr(sm3_residual, broken, lambda *a, **k: 1 / 0)
    out, on = _fit(monkeypatch, tmp_path / "b", "1")
    assert on["params"] == off["params"] and out["sm3"]["error"].startswith("ZeroDivisionError") and "error" not in out


def test_a_layer_that_is_worse_twice_in_a_row_goes_back_to_the_previous_chance(monkeypatch):
    rows = [{"fid": i, "league": "nba", "stat": "assists", "ps3": 0.5} for i in range(3)]
    fresh = {"v": sm3_residual.VERSION, "on": False, "M": [0.0, 0.5, 0.9], "S": [0.0, 0.5], "verdict": "worse than today"}
    monkeypatch.setattr(sm3_residual, "fit_blocks", lambda r, t: ({"nba:assists": dict(fresh)}, {"nba:assists": {"on": False}}))
    day1 = {"nba:assists": dict(RAW, on=True)}
    daily._fit_layer(rows, day1, {}, {})
    assert day1["nba:assists"]["sm3"]["on"] is True and sm3_residual.block("nba:assists", day1["nba:assists"])
    day2 = {"nba:assists": dict(RAW, on=True)}
    daily._fit_layer(rows, day2, day1, {})
    assert day2["nba:assists"]["sm3"]["on"] is False and sm3_residual.block("nba:assists", day2["nba:assists"]) is None
    unchecked = {"nba:assists": dict(RAW, on=True)}      # a day without a check is not a failed check
    monkeypatch.setattr(sm3_residual, "fit_blocks", lambda r, t: ({"nba:assists": dict(fresh, on=True)}, {}))
    daily._fit_layer(rows, unchecked, day1, {})
    assert unchecked["nba:assists"]["sm3"]["on"] is True and unchecked["nba:assists"]["sm3"]["fails"] == 0
    kept = {"nba:assists": dict(RAW, on=True)}
    daily._fit_layer([], kept, day2, {})                 # a day without the layer's rows keeps its last state
    assert kept["nba:assists"]["sm3"] == day2["nba:assists"]["sm3"]


def test_the_check_compares_with_the_chance_it_replaces():
    rows = [({"league": "nba", "stat": "assists", "fid": i, "event": f"e{i % 20}", "hit": float(i % 2),
              "forecast_at": "2026-12-01T20:00:00Z"}, 0.7 if i % 2 else 0.3) for i in range(200)]
    flat, sharp = {i: 0.5 for i in range(200)}, {i: 0.9 if i % 2 else 0.1 for i in range(200)}
    assert sm3_residual._against_today(rows, flat)["nba:assists"]["verdict"] == "better than today"
    worse = sm3_residual._against_today(rows, sharp)["nba:assists"]
    assert worse["on"] is False and worse["verdict"] == "worse than today"
    assert sm3_residual._against_today(rows[:10], sharp)["nba:assists"]["on"] is True          # too few rows for a verdict


def test_fitting_the_layer_leaves_every_row_as_it_was(monkeypatch):
    rows = [{"fid": i, "league": "nba", "stat": st, "event": f"e{i % 30}", "ps": 0.4 + (i % 5) / 20, "pm": None, "hit": float(i % 2),
             "forecast_at": f"2026-12-{1 + i % 9:02d}T20:00:00Z", "settled_at": f"2026-12-{2 + i % 9:02d}T06:00:00Z",
             **({"ps3": 0.45} if st == "assists" and i % 4 else {})} for i in range(400) for st in ("assists", "threes")]
    kept = copy.deepcopy(rows)
    blocks, _ = sm3_residual.fit_blocks(rows, {r["fid"]: 0.5 for r in rows})
    assert rows == kept and set(blocks) == {"nba:assists"}
    monkeypatch.setattr(cal, "fit_params", lambda r: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        sm3_residual.fit_blocks(rows)
    assert rows == kept                                  # also when the fit fails


def test_the_board_manifest_and_the_record_name_the_layer(served, tmp_path):
    row = _board("assists", _fc(0.40, 5.0, 5.5), [_q(5.5)])
    row.update(kalshi_near=[])
    got = snapshots.write_cal_index(tmp_path, {"league": "nba", "built_at": NOW}, [row])
    assert got["sm3"] == {"version": sm3_residual.VERSION, "quotes": 1, "markets": ["nba:assists", "nba:points"]}
    e = snapshots.as_shown_entries("nba", [row], {"f1": _fc(0.40, 5.0, 5.5)}, NOW)
    assert e[0]["versions"]["sm3"] == sm3_residual.VERSION
