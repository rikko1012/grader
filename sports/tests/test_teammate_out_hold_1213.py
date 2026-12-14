"""to-1213 teammate-out hold (owner 2026-12-13; frozen rule sports/research/to1_teammate_out_PREREG.md). An NFL row whose
player has a definitely-out teammate who was a meaningful member of the stat's group is held (no side, letter, stake or
leg; cw-1204b mark). DEFAULT OFF: SPORTS_NFL_TEAMMATE_OUT_HOLD unset -> every x byte-identical to the build without it."""
import copy
import json

import pytest

from sports import board_view, containment, snapshots
from sports.model import chance_cal

SHIPPED = dict(containment.OWNER_RELEASE)
NOW = "2026-12-13T16:00:00Z"
START = "2026-12-13T18:00:00Z"
L10 = [5, 5, 0, 10]
PICK = [{"side": "over", "offered": True}, {"side": "under", "offered": True}]
SWIFT = [("D'Andre Swift", "RUSH", 11.5)]


@pytest.fixture(autouse=True)
def released(monkeypatch):
    monkeypatch.setattr(containment, "OWNER_RELEASE", dict(SHIPPED))
    monkeypatch.delenv("SPORTS_CHANCE_CAL", raising=False)
    monkeypatch.delenv("SPORTS_NFL_TEAMMATE_OUT_HOLD", raising=False)
    containment.reset_cache()
    chance_cal.reset_cache()
    yield
    containment.reset_cache()
    chance_cal.reset_cache()


def _q(rid, platform, fid, line=17.5):
    return {"record_id": rid, "platform": platform, "line": line, "variant": "standard", "promotional": False,
            "availability": "open", "sides": PICK, "last_seen_at": NOW, "source_updated_at": None, "gradable": True,
            "forecast_id": fid}


def _world(stat="rush_att", po=0.36, pu=0.64, mu=16.2):
    forecasts = {k: {"forecast_id": k, "kind": "scout", "model_version": "sm-1", "line": 17.5, "p_over": po,
                     "p_under": pu, "p_push": 0.0, "projection_mean": mu, "forecast_at": "2026-12-13T15:00:00Z",
                     "detail": {}} for k in ("fpp", "fud")}
    row = {"key": f"nfl:e1|p1|{stat}|full_game", "event_id": "nfl:e1", "player_id": "p1", "player": "Kyle Monangai",
           "stat": stat, "quotes": [_q("pp", "prizepicks", "fpp"), _q("ud", "underdog", "fud")], "kalshi": [],
           "alternates": [], "market": {"at": {}}}
    view = {"lines": {"17.5": L10 + L10}, "played": 40, "to10": "2026-12-07T00:00:00Z"}
    return row, forecasts, view


def _run(mates=None, **kw):
    row, forecasts, view = _world(**kw)
    log = snapshots.guard_row("nfl", row, forecasts, view, NOW, mates=mates)
    return {q["record_id"]: q["x"] for q in row["quotes"]}, log


def test_off_by_default_byte_identical(monkeypatch):
    base, blog = _run(mates=None)
    off, olog = _run(mates=SWIFT)                      # switch unset: the mates list changes nothing
    assert json.dumps(base, sort_keys=True) == json.dumps(off, sort_keys=True)
    assert json.dumps(blog, sort_keys=True) == json.dumps(olog, sort_keys=True)
    assert not board_view.teammate_out_hold_on()
    monkeypatch.setenv("SPORTS_NFL_TEAMMATE_OUT_HOLD", "0")
    assert board_view.teammate_out_x("nfl", "rush_att", SWIFT) is None


def test_on_holds_group_row_with_text_and_mark(monkeypatch):
    monkeypatch.setenv("SPORTS_NFL_TEAMMATE_OUT_HOLD", "1")
    xs, log = _run(mates=SWIFT)
    for x in xs.values():
        assert x["b"] == "teammate_out" and x["v"] == "to-1213"
        assert x["t"] == "Held: D'Andre Swift is out; his workload is not in this projection"
        assert "ln" not in x and "gr" not in x and "s" not in x      # no side, letter, stake
        assert x.get("wh") == board_view.CWB_VERSION                 # cw-1204b: no chance printed
    assert {e["reason"] for e in log} == {"teammate_out"} and {e["rule"] for e in log} == {"to-1213"}
    assert board_view.SANITY_TEXT["teammate_out"].startswith("Held: ")   # slip pool / tracked picks text


def test_other_group_or_league_not_held(monkeypatch):
    monkeypatch.setenv("SPORTS_NFL_TEAMMATE_OUT_HOLD", "1")
    base, _ = _run(mates=None, stat="rec")
    xs, log = _run(mates=SWIFT, stat="rec")           # an RB out does not hold a receptions row
    assert xs == base and not log
    assert board_view.teammate_out_x("nba", "rush_att", SWIFT) is None


def test_existing_hold_keeps_its_code(monkeypatch):
    monkeypatch.setenv("SPORTS_NFL_TEAMMATE_OUT_HOLD", "1")
    row, forecasts, view = _world()
    snapshots.guard_row("nfl", row, forecasts, view, NOW, avail="av_out", mates=SWIFT)
    assert {q["x"]["b"] for q in row["quotes"]} == {"av_out"}


def test_group_load_rule():
    g = lambda d, ra=0, pa=0, tg=0, tm="CHI", part="played": {"start_utc": d, "participation": part, "team": {"team_id": tm},
                                                               "parts": {"rush_att": ra, "pass_att": pa, "targets": tg}}
    games = [g("2026-12-07T18:00:00Z", ra=12), g("2026-11-30T18:00:00Z", ra=11), g("2026-11-23T18:00:00Z", ra=2),
             g("2026-11-16T18:00:00Z", ra=20), g("2026-11-09T18:00:00Z", ra=0)]   # last 4 in window: 12, 11, 2, 20
    assert board_view.teammate_group_load("RUSH", games, START, "CHI") == pytest.approx(11.25)
    assert board_view.teammate_group_load("REC", games, START, "CHI") is None
    assert board_view.teammate_group_load("RUSH", games, START, "MIA") is None      # another team's games never count
    old = [g("2026-10-01T18:00:00Z", ra=20)]                                         # out longer than 35 days: absorbed
    assert board_view.teammate_group_load("RUSH", old, START, "CHI") is None
    qb = [g("2026-12-07T18:00:00Z", ra=9, pa=30)]
    assert board_view.teammate_group_load("RUSH", qb, START, "CHI") is None          # QBs never in the rush group
    assert board_view.teammate_group_load("QB", qb, START, "CHI") == 30
    assert board_view.teammate_group_load("REC", [g("2026-12-07T18:00:00Z", tg=5)], START, "CHI") == 5
    dnp = [g("2026-12-07T18:00:00Z", ra=15, part="did_not_play")]
    assert board_view.teammate_group_load("RUSH", dnp, START, "CHI") is None
    assert board_view.teammate_group_load("RUSH", [g("2026-12-14T18:00:00Z", ra=20)], START, "CHI") is None  # future


def test_strongest_mate_named(monkeypatch):
    monkeypatch.setenv("SPORTS_NFL_TEAMMATE_OUT_HOLD", "1")
    x = board_view.teammate_out_x("nfl", "rec_yds", [("A", "REC", 5.5), ("B", "REC", 8.0), ("C", "RUSH", 20)])
    assert x["t"].startswith("Held: B is out")


def test_slip_pool_refuses_held_leg(monkeypatch, tmp_path):
    """The hold reaches sanity.json keys (write_sanity) and the slip pool refuses that leg (pool.guard_reason)."""
    from types import SimpleNamespace
    from sports.slips import pool
    monkeypatch.setenv("SPORTS_NFL_TEAMMATE_OUT_HOLD", "1")
    row, forecasts, view = _world()
    log = snapshots.guard_row("nfl", row, forecasts, view, NOW, mates=SWIFT)
    snapshots.write_sanity(tmp_path, log, {"league": "nfl", "built_at": NOW}, [row])
    doc = json.loads((tmp_path / "sanity.json").read_text())
    keys = {tuple(k) for k in doc["keys"]}
    assert ("pp", "fpp", "teammate_out") in keys and ("ud", "fud", "teammate_out") in keys
    f = SimpleNamespace(forecast_id="fpp", model_version="sm-1", stat="rush_att", chosen_side="under",
                        projection_mean=16.2, line=17.5, p_over=0.36, p_under=0.64, reason_codes=())
    why = pool.guard_reason(f, "nfl", "pp", held={("pp", "fpp"): "teammate_out"})
    assert why and "teammate is out" in why
