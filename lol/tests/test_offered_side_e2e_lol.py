"""End-to-end regression for the Dec 1 offered-side fix f3777b6d (LoL lol/center/markets.pp_sides + lol/lines.pp_parse), owner
2026-12-01 "Not offered - yes it is offered": a PrizePicks STANDARD line whose feed says allowed_wager_types 'over' (string,
as the real feed sends it, and the ['over'] list shape) offers both sides. Followed through the product path: the JSON:API
body polled into the quote archive (markets.poll) -> linked (match.link_open_markets) -> saved forecast (forecast.run ->
forecast_one -> shown) -> slip eligibility and the slip pool (forecast.slip_eligibility, slips.candidates) -> settled
(forecast.settle_all) -> the member record (learning.dashboard: in_record = side_offered == 1 and not one_sided).
A model Under on that line is offered, lettered, slip-eligible apart from the LoL 0U stake hold, and counted in the record.
Goblin / demon lines keep the feed's sides (negative control). Every team, player and number is a TEST FIXTURE."""
import json

import pytest

from lol import lines
from lol.center import build, forecast, learning, markets, match, slips
from lol.tests.test_center import put
from lol.tests.test_consolidation import con, _future_world  # noqa: F401

LINE = 10.5                     # the fixture projection for AlphMid MAPS 1-2 kills is ~8: the model leans Under
NOT_OFFERED = ("the model's side is not offered on this line", "offered sides not confirmed by the feed")


def _pp(start, wager, odds_type="standard", line=LINE, pid="77001"):
    """One PrizePicks LoL projection in the partner API's JSON:API shape (lol/tests/fixtures/prizepicks_lol_2026-10-17.json)."""
    s = start.strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"data": [{"type": "projection", "id": pid, "attributes": {
        "adjusted_odds": odds_type != "standard", "allowed_wager_types": wager, "description": "BET MAPS 1-2",
        "event_type": "team", "flash_sale_line_score": None, "game_id": "G77", "in_game": False, "is_live": False,
        "is_promo": False, "league_ppid": "LoL", "line_score": line, "odds_type": odds_type, "projection_type": "Single Stat",
        "start_time": s, "stat_display_name": "MAPS 1-2 Kills", "stat_type": "MAPS 1-2 Kills", "status": "pre_game",
        "updated_at": s},
        "relationships": {"game": {"data": {"type": "game", "id": "9077"}},
                          "new_player": {"data": {"type": "new_player", "id": "5001"}}}}],
        "included": [{"type": "new_player", "id": "5001", "attributes": {
            "combo": False, "display_name": "AlphMid", "league": "LoL", "name": "AlphMid", "position": "MID", "team": "ALP",
            "team_name": "Alpha Esports"}},
            {"type": "game", "id": "9077", "attributes": {"start_time": s, "status": "pre-game", "external_game_id": "G77"}}]}


def _settle(con, start):
    """The TEST series completes 2-0; AlphMid scores 3 + 3 kills (test_consolidation settle fixture)."""
    from lol.tests.test_center import game_rows
    day = start.strftime("%Y-%m-%d")
    for n in (1, 2):
        sg, sp = game_rows("M9", n, "Alpha Esports", "Beta Gaming", f"{day} 2{n}:00:00")
        put(con, "ScoreboardGames", [sg])
        put(con, "ScoreboardPlayers", sp)
    put(con, "MatchScheduleGame", [{"GameId": f"M9_{n}", "MatchId": "M9", "N_GameInMatch": str(n),
                                    "Match_DateTime_UTC": f"{day} 20:00:00"} for n in (1, 2)])
    put(con, "MatchSchedule", [{"MatchId": "M9", "OverviewPage": "Test League 2026", "Team1": "Alpha Esports",
                                "Team2": "Beta Gaming", "BestOf": "3", "Team1Score": "2", "Team2Score": "0", "Winner": "1",
                                "DateTime_UTC": start.strftime("%Y-%m-%d %H:%M:%S")}], at="2026-10-16T00:00:00Z")
    build.build(con)
    return forecast.settle_all(con)


def _pp_forecast(con, tmp_path, monkeypatch, wager, odds_type="standard"):
    db, start, _ = _future_world(con, tmp_path, monkeypatch)
    body = _pp(start, wager, odds_type)
    markets.poll(con, "prizepicks", fetcher=lambda p: (200, json.dumps(body).encode()))
    match.link_open_markets(con)
    forecast.run(con, db)
    rows = [dict(r) for r in con.execute("SELECT * FROM lol_forecasts WHERE platform = 'prizepicks'")]
    assert len(rows) == 1, rows                                     # the PrizePicks line was linked and forecast
    return rows[0], start, body


@pytest.mark.parametrize("wager", ["over", ["over"]], ids=["string", "list"])
def test_parsers_read_both_sides_on_a_standard_over_only_line(wager):
    from datetime import datetime, timezone
    body = _pp(datetime(2026, 12, 5, tzinfo=timezone.utc), wager)
    o, = markets.parse_prizepicks(body)
    assert o["odds_type"] == "standard" and o["line"] == LINE
    assert o["sides"]["higher"]["offered"] is True and o["sides"]["lower"]["offered"] is True
    assert forecast.side_offered("prizepicks", o["sides"], "under") is True
    r, = [x for x in lines.pp_parse(body) if x["id"] == "pp:77001"]
    assert r["over_available"] is True and r["under_available"] is True


@pytest.mark.parametrize("wager", ["over", ["over"]], ids=["string", "list"])
def test_model_under_is_offered_lettered_slip_eligible_and_in_the_record(con, tmp_path, monkeypatch, wager):
    f, start, _ = _pp_forecast(con, tmp_path, monkeypatch, wager)
    assert f["odds_type"] == "standard" and f["line"] == LINE and f["p_under"] > f["p_over"]
    # the saved forecast: the model's Under, offered, with its letter
    assert f["model_side"] == "under" and f["side_offered"] == 1
    sh = forecast.shown(f)
    assert sh["side"] == "under" and sh["side_offered"] == 1 and sh["one_sided"] is None
    assert sh["p_side"] == pytest.approx(f["p_under"])
    assert sh["grade"] not in (None, "Lean") and f["grade"] == sh["grade"] and f["grade_label"] == sh["grade"]
    g, units_policy = forecast.grade_and_units(f["p_under"])
    assert g == f["grade"] and f["units_policy"] == units_policy > 0
    # slips: the only reason left is the LoL 0U stake hold (projections not validated at real lines) - not the side
    reasons = json.loads(f["slip_reasons"])
    assert not any(x in r for r in reasons for x in NOT_OFFERED), reasons
    assert reasons and all(r.startswith("stake 0U") for r in reasons), reasons
    ok, why = forecast.slip_eligibility(dict(f, flags=json.loads(f["flags"])))
    assert why == reasons
    legs, left = slips.candidates(con, "prizepicks", preview=True)        # preview: the 0U hold does not block a leg
    assert [l["id"] for l in legs] == [f["id"]] and f["id"] not in left
    assert legs[0]["model_side"] == "under" and legs[0]["p_side"] == pytest.approx(sh["p_side"])
    # settled (3 + 3 kills under 10.5) and counted in the member record's offered-side cohort
    out = _settle(con, start)
    assert out.get("graded", 0) >= 1
    st = con.execute("SELECT s.status, s.over_hit FROM lol_settlements s WHERE s.unit_key = ?",
                     (f"prizepicks|{f['market_key']}|{f['line']}",)).fetchone()
    assert st is not None and st["status"] == "graded" and st["over_hit"] == 0
    d = learning.dashboard(con)
    pp = d["offered_side"]["metrics"].get("platform prizepicks")
    assert pp is not None and pp["n"] == 1, d["offered_side"]["metrics"].keys()
    assert d["metrics"]["platform prizepicks"]["n"] == 1
    assert any(r["platform"] == "prizepicks" and r["side"] == "under" and r["status"] == "win" for r in d["containment_rows"])


def test_goblin_over_only_keeps_the_feeds_sides(con, tmp_path, monkeypatch):
    """Negative control (passes before and after the fix): an adjusted-odds goblin line follows the feed - the model's Under
    is not offered, never a slip leg and never in the record."""
    f, start, body = _pp_forecast(con, tmp_path, monkeypatch, "over", odds_type="goblin")
    o, = markets.parse_prizepicks(body)
    assert o["sides"]["lower"]["offered"] is False
    assert f["model_side"] == "under" and f["side_offered"] == 0
    assert "the model's side is not offered on this line" in json.loads(f["slip_reasons"])
    legs, left = slips.candidates(con, "prizepicks", preview=True)
    assert not legs and "the model's side is not offered on this line" in left[f["id"]]
    _settle(con, start)
    d = learning.dashboard(con)
    assert "platform prizepicks" not in d["offered_side"]["metrics"]
    assert d["metrics"]["platform prizepicks"]["n"] == 1                # settled and kept, outside the record
