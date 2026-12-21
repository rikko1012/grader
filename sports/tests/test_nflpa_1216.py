"""pa-1b (sports/model/nflpa.py): corrected NFL projection + chance, on by default, SPORTS_NFL_PA1=0 turns it off."""
import copy

import pytest

from sports import snapshots
from sports.model import nflpa


def _fc(po, mu, line, model="sm-1"):
    return {"forecast_id": "f1", "model_version": model, "kind": "scout", "p_over": po, "p_under": 1 - po, "p_push": 0.0,
            "projection_mean": mu, "line": line, "forecast_at": "2026-12-16T12:00:00Z", "detail": {"interval": [1, 9]}}


def _q(line, platform="prizepicks", rid="r1", variant="standard", lr=None):
    return {"platform": platform, "record_id": rid, "line": line, **({"line_read": lr} if lr else {"forecast_id": "f1"}),
            "variant": variant, "last_seen_at": "2026-12-16T12:00:00Z", "source_updated_at": None, "gradable": True,
            "sides": [{"side": "over", "offered": True}, {"side": "under", "offered": True}]}


def _run(stat, fc, quotes, alternates=()):
    row = {"key": f"nfl:e|p1|{stat}|full_game", "event_id": "nfl:e", "player_id": "p1", "player": "P", "stat": stat,
           "quotes": list(quotes), "kalshi": [], "alternates": list(alternates), "market": None}
    snapshots.guard_row("nfl", row, {"f1": fc}, None, "2026-12-16T12:05:00Z")
    return row


@pytest.fixture
def on(monkeypatch):
    from sports.tests import cf1_golden_pipeline as pipe
    pipe.production_containment(monkeypatch)             # letters released, as live
    monkeypatch.setenv("SPORTS_NFL_PA1", "1")


def test_the_switch_and_only_nfl_sm1(monkeypatch):
    monkeypatch.delenv("SPORTS_NFL_PA1", raising=False)
    assert nflpa.on("nfl", "rec")
    monkeypatch.setenv("SPORTS_NFL_PA1", "0")
    assert not nflpa.on("nfl", "rec")
    q = _run("rec", _fc(0.30, 3.6, 4.5), [_q(4.5)])["quotes"][0]
    assert "mu" not in (q.get("cal") or {})
    monkeypatch.setenv("SPORTS_NFL_PA1", "1")
    assert nflpa.on("nfl", "rec") and not nflpa.on("nba", "rec") and not nflpa.on("nfl", "rec", "mi-1") and not nflpa.on("nfl", "pass_td")


@pytest.mark.parametrize("stat", sorted(nflpa.W))
@pytest.mark.parametrize("po,mu", [(0.0, 5.0), (0.2, 5.0), (0.49, 9.4), (0.51, 9.6), (0.9, 20.0), (1.0, 20.0)])
def test_a_main_line_never_changes_side_and_only_shrinks(stat, po, mu):
    c = nflpa.adjust(stat, po, 1 - po, 0.0, mu, 9.5, True, [])
    assert (c["po"] > 0.5) == (po > 0.5) and abs(c["po"] - 0.5) <= abs(po - 0.5) and c["po"] + c["pu"] == pytest.approx(1)
    assert (c["mu"] > 9.5) == (mu > 9.5) and abs(c["mu"] - 9.5) <= abs(mu - 9.5) and c["mu0"] == mu
    assert not nflpa.contradicts(c, "over" if po > 0.5 else "under", 9.5)
    assert bool(c.get("calfb")) == (stat in ("pass_yds", "rush_att", "rush_yds"))


def test_a_degenerate_chance_is_clipped_as_tested():
    assert nflpa.adjust("rec", 1.0, 0.0, 0.0, 9.0, 4.5, True, [])["po"] == pytest.approx(0.8659, abs=1e-3)


def test_bad_inputs_give_no_correction():
    for a in ((None, 0.5), (float("nan"), 0.5), (1.2, 0.1), (0.0, 0.0)):
        assert nflpa.adjust("rec", *a, 0.0, 4.0, 4.5, True, []) is None


def test_each_app_is_corrected_on_its_own_line_and_both_keep_their_side(on):
    fc = _fc(0.25, 3.0, 4.5)
    row = _run("rec", fc, [_q(4.5), _q(3.5, "underdog", "r2", lr={"f": "f1", "ln": 4.5, "po": 0.42, "pu": 0.58, "pp": 0.0})])
    a, b = row["quotes"]
    assert a["x"]["ln"] == b["x"]["ln"] == "under"
    assert a["cal"]["mu"] == pytest.approx(4.5 + .43 * -1.5) and b["cal"]["mu"] == pytest.approx(3.5 + .43 * -0.5)
    assert a["x"]["gr"] in ("A", "B", "C") and fc["projection_mean"] == 3.0 and fc["p_over"] == 0.25


def test_a_stat_without_signal_keeps_its_side_but_no_letter(on):
    q = _run("rush_att", _fc(0.16, 15.9, 19.5), [_q(19.5)])["quotes"][0]
    assert q["x"]["ln"] == "under" and q["x"]["gr"] == "Lean" and q["x"]["cr"] and q["cal"]["pu"] < 0.52 and q["cal"]["mu"] > 19


def test_an_alternate_moves_with_the_main_line_and_has_no_letter(on):
    alt = _q(1.5, rid="r3", variant="goblin", lr={"f": "f1", "ln": 4.5, "po": 0.85, "pu": 0.15, "pp": 0.0})
    row = _run("rec", _fc(0.25, 3.0, 4.5), [_q(4.5)], [alt])
    c, x = row["alternates"][0]["cal"], row["alternates"][0]["x"]
    assert c["po"] > 0.85 and c["mu"] == row["quotes"][0]["cal"]["mu"]      # the main Under was overstated, so a low line is safer
    assert x.get("gr") not in ("A", "B", "C") and x["cr"]


def test_a_book_at_the_main_number_reads_like_the_app_and_elsewhere_gets_no_letter(on):
    lr = {"f": "f1", "ln": 4.5, "po": 0.25, "pu": 0.75, "pp": 0.0}
    row = _run("rec", _fc(0.25, 3.0, 4.5), [_q(4.5), _q(4.5, "fanduel", "r4", lr=lr), _q(5.5, "fanduel", "r5", lr=dict(lr, po=.15, pu=.85))])
    app, same, other = row["quotes"]
    assert same["cal"]["pu"] == app["cal"]["pu"] and "calfb" not in same["cal"]
    assert other["cal"]["calfb"] and (other["x"].get("gr") or "Lean") == "Lean"


def test_an_alternate_past_the_corrected_projection_has_no_stale_side(on):
    alt = _q(3.5, rid="r3", variant="goblin", lr={"f": "f1", "ln": 4.5, "po": 0.40, "pu": 0.60, "pp": 0.0})
    x = _run("rec", _fc(0.25, 3.0, 4.5), [_q(4.5)], [alt])["alternates"][0]["x"]
    assert x.get("ln") != "under" and x.get("gr") not in ("A", "B", "C")     # corrected projection 3.86 is above 3.5


def test_the_raw_numbers_still_drive_the_holds(on):
    q = _run("rush_yds", _fc(0.999, 150.0, 20.5), [_q(20.5)])["quotes"][0]
    assert q["x"].get("b") and not q["x"].get("ln")


@pytest.mark.parametrize("flag", ["0", "1"])
def test_the_sheet_prints_the_boards_corrected_numbers(on, monkeypatch, flag):
    from sports import sheets
    monkeypatch.setenv("SPORTS_NFL_PA1", flag)
    monkeypatch.setattr(sheets.board_view, "row_summary", lambda *a, **k: {"lines": {}})     # no history on either side
    q, g = _q(4.5), _q(3.5, rid="r3", variant="goblin", lr={"f": "f1", "ln": 4.5, "po": 0.40, "pu": 0.60, "pp": 0.0})
    board = _run("rec", _fc(0.25, 3.0, 4.5), [q], [g])
    saved = copy.deepcopy(board)
    for z in saved["quotes"] + saved["alternates"]:
        z.pop("x", None), z.pop("cal", None)                  # a quote the board left for the sheet to sign
    saved.update(player="P", position="WR", team="A", stat_label="Receptions", primary=True, capability=None, event_id="nfl:e")
    fc = dict(_fc(0.25, 3.0, 4.5), research_only=True, for_revision=None)
    ms, _, _ = sheets.sheet_markets({"markets": [saved], "forecasts": {"f1": fc}}, None, "prizepicks",
                                    {"nfl:e": {"start_utc": "2026-12-18T01:00:00Z"}}, "2026-12-16T12:05:00Z")
    got = {c["r"]: c for c in ms[0]["q"]}
    for z in (q, g):
        assert got[z["record_id"]].get("ca") == z.get("cal")
        assert {k: got[z["record_id"]]["x"].get(k) for k in ("ln", "gr", "b")} == {k: z["x"].get(k) for k in ("ln", "gr", "b")}
    assert ("mu" in (got["r1"].get("ca") or {})) == (flag == "1")


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
