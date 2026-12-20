"""bm-1 (SPORTS_POOL_BOARD_MODEL, default ON since unpark-2 2026-12-20, =0 rolls back; audit 2026-11-28): the member slip pool takes the forecast the board shows
(newest per model, then the board's model preference), not the newest forecast of any model. An unchanged sm-1 keeps
its first forecast_at while a market-only forecast is rewritten on every quote move, so the leg carried the market's
side and chance. Off = the previous rule. Every name, line and probability is a TEST FIXTURE."""
from sports.slips import pool
from sports.tests import slip_world as sw


def _two():
    o = sw.offer("1", "A1", 1)
    rid = "offer:underdog:x:r1"
    sm1 = sw.forecast(rid, o, side="under", p=0.58, model="sm-1", research_only=True,
                      forecast_at="2026-10-23T18:00:00Z")
    mkt = sw.forecast(rid, o, side="over", p=0.53, model="mkt-fanduel", research_only=True,
                      forecast_at="2026-10-23T19:30:00Z")
    old_mi = sw.forecast(rid, o, side="over", p=0.51, model="mi-1", research_only=True,
                         forecast_at="2026-10-23T17:00:00Z")
    return sm1, mkt, old_mi


def test_off_takes_the_newest_model(monkeypatch):
    monkeypatch.setenv("SPORTS_POOL_BOARD_MODEL", "0")
    sm1, mkt, old_mi = _two()
    assert pool._pick_forecast([sm1, mkt, old_mi], "member")[0] is mkt          # the defect, pinned while off


def test_on_takes_the_board_model(monkeypatch):
    monkeypatch.setenv("SPORTS_POOL_BOARD_MODEL", "1")
    sm1, mkt, old_mi = _two()
    assert pool._pick_forecast([mkt, old_mi, sm1], "member")[0] is sm1
    newer_sm1 = sw.forecast("offer:underdog:x:r1", sw.offer("1", "A1", 1), side="over", p=0.61, model="sm-1",
                            research_only=True, forecast_at="2026-10-23T19:00:00Z")
    assert pool._pick_forecast([sm1, mkt, newer_sm1], "member")[0] is newer_sm1    # newest within the model
    assert pool._pick_forecast([mkt, old_mi], "member")[0] is old_mi              # mi-1 before a market-only model
    assert pool._pick_forecast([mkt], "member") == (None, "no Grader forecast for this exact line")   # no board letter
    assert pool._pick_forecast([sm1, mkt], "research")[0] is mkt                  # admin research policy unchanged


def test_replay_script_reports_the_moved_leg():
    import importlib.util
    from pathlib import Path
    from sports import store
    spec = importlib.util.spec_from_file_location(
        "replay_bm1", Path(__file__).resolve().parents[2] / "scripts" / "replay_pool_bm1.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    con = store.connect()
    store.put(con, sw.ev(1))
    o = sw.offer("1", "A1", 1)
    rid = store.put(con, o)["record_id"]
    store.put(con, sw.forecast(rid, o, side="under", p=0.58, model="sm-1", research_only=True,
                               forecast_at="2026-10-23T18:00:00Z"))
    store.put(con, sw.forecast(rid, o, side="over", p=0.56, model="mkt-fanduel", research_only=True,
                               forecast_at="2026-10-23T19:30:00Z"))
    out = mod.replay(con, "nba", "underdog", now=sw.NOW)
    con.close()
    assert out["offers"] == 1 and out["moved"] == 1, out
    ex = out["examples"][0]
    assert ex["off"][1] == "mkt-fanduel" and ex["on"][1] == "sm-1"
