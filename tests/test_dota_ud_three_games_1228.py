"""Verify the Underdog three-game market through parsing, history, display and the result reader."""
import json
import time
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import dota_history
import dota_player_data
import dota_underdog
import workspace_dota as dota
from history_point import ud_esports
from tests.test_dota_cards import entry, hand_entry, snapshot, ud_records
from tests.test_dota_forecast_show import build_with, captured_pass, loaded_index, ud_body
from tests.test_dota_grades_on import OWNER, mv
from tests.test_dota_verified_books_1226 import books, pair  # noqa: F401
from tests.test_esports_fantasy_1226 import clean, receipt  # noqa: F401
from tests.test_workspace_dota_ud import isolated, one_line  # noqa: F401


def slate(ent=None, line=115.5):
    now = time.time()
    body = one_line(stat=("kills_on_maps_1_2_3", "Kills on Maps 1+2+3"))
    kill = body["over_under_lines"][0]
    kill["over_under"]["appearance_stat"]["graded_by"] = "high_score"
    fp = deepcopy(kill)
    fp.update(id="L2", stat_value=str(line))
    fp["over_under"]["appearance_stat"].update(stat="fantasy_points_on_games_1_2_3",
                                                display_stat="Fantasy Points in Games 1+2+3")
    body["over_under_lines"].append(fp)
    parsed = dota_underdog.parse(body, now)
    kills, fantasy = rows = dota.ud_normalize(parsed, dota_underdog.stamp(now))
    snap = snapshot(rows, ent or entry())
    snap["feeds"]["underdog"] = {"state": "ok"}
    dota._history_points(rows, snap["feeds"], snap["histories"])
    snap["body"] = json.dumps(dict(sport="dota", records=rows, feeds=snap["feeds"])).encode()
    settle = dict(series_id=900, dltv_player_id=7, stat="kills", scope="maps_1_2_3", graded_by="high_score",
                  start_utc=kills["event"]["start_utc"])
    est = {("underdog", kills["offer"]["offer_id"]): dict(forecast_id="f3", settle=settle)}
    grading = {fantasy["offer"]["offer_id"]: "high_score"}
    snap["fantasy_sources"] = dota._fantasy_sources(rows, est, grading)
    return rows, snap, est, grading


def test_three_games_only_one_complete_in_this_history():
    ent = hand_entry(datetime.now(timezone.utc))
    (_, fp), snap, _, _ = slate(ent, 145)
    assert dota_history.is_ud_fantasy(fp)
    assert [g["value"] for g in snap["histories"][fp["offer"]["offer_id"]]] == [145]
    assert fp["history"]["l10"] == {"n": 1, "over": 0, "under": 0, "push": 1}
    assert "point_estimate" not in fp
    pd = dota_player_data.card(fp, ent, [1, 2, 3])
    assert pd["scope"]["maps"] == [1, 2, 3] and pd["scope"]["counted"] == 1
    assert pd["tallies"]["l10"] == fp["history"]["l10"]
    _, two = ud_records()
    assert [g["value"] for g in dota_history.attach(two, {"midone": ent})] == [75, 76.96, 14]


@pytest.mark.parametrize("bad", ["period", "stat", "book", "sport", "duplicate", "incomplete", "disabled"])
def test_no_implicit_three_game_history(bad, monkeypatch):
    (_, fp), _, _, _ = slate()
    ent = hand_entry(datetime.now(timezone.utc))
    if bad == "period":
        fp["market"]["period"] = "Maps 1-2"
    elif bad == "stat":
        fp["market"]["stat"] = "MAPS 1-2 Fantasy Points"
    elif bad == "book":
        fp["offer"]["platform"] = "prizepicks"
    elif bad == "sport":
        fp["sport"] = "lol"
    elif bad == "duplicate":
        ent["rows"].append(ent["rows"][2])
    elif bad == "incomplete":
        ent["rows"].pop(2)
    else:
        monkeypatch.setenv("SCOUT_DOTA_CARD_DATA", "0")
    assert not dota_history.scoped_series(fp, {"midone": ent})


def test_three_game_settlement_includes_third_game_only_once(monkeypatch):
    (_, fp), snap, _, _ = slate()
    assert fp["point_estimate"]["n"] == 12
    watch = receipt(fp, snap, monkeypatch)
    ref = watch["ref"]
    assert ref["stat"] == "MAPS 1-3 Fantasy Points" and ref["scope"] == "maps_1_2_3"
    assert not ud_esports.valid(dict(ref, stat=ud_esports.DOTA), "dota")
    assert not ud_esports.valid(dict(ref, scope="maps_1_2"), "dota")
    assert not ud_esports.valid(dict(ref, scope="maps_1_2_3_4"), "dota")
    assert not ud_esports.binds(ud_records()[1], ref)
    start = datetime.fromisoformat(watch["start_utc"])
    tables = dict(series=[dict(series_id=900, status="finished", started_at=start, score1=3, score2=1, best_of=5)],
                  games=[dict(series_id=900, map_id=i, number=i, winner_team_id=2 if i == 1 else 1)
                         for i in (1, 2, 3, 4)],
                  game_players=[dict(map_id=i, player_id=7, kills=i if i < 4 else 100, deaths=2,
                                     assists=3, last_hits=201) for i in (1, 2, 3, 4)])

    def settle():
        return dota.settle([watch], now=start + timedelta(hours=5), source=SimpleNamespace(table=tables.get))

    assert settle()[watch["settle_key"]]["actual"] == 42.06
    tables["game_players"][2]["last_hits"] = None
    assert not settle()
    tables["game_players"][2]["last_hits"] = 0
    assert settle()[watch["settle_key"]]["actual"] == 38.04
    tables["game_players"].append(tables["game_players"][2])
    assert not settle()
    tables["game_players"].pop()
    tables["games"].pop(2)
    assert not settle()


@pytest.mark.parametrize("change", ["two", "stale", "scope", "start", "pid", "grade", "series", "event"])
def test_three_game_receipt_requires_the_exact_offer_and_scope(change):
    (kills, fp), snap, est, grading = slate()
    assert len(snap["fantasy_sources"]) == 1
    st = next(iter(est.values()))["settle"]
    if change == "two":
        kills["market"].update(period="Maps 1-2", stat="MAPS 1-2 Kills")
        st["scope"] = "maps_1_2"
    elif change == "stale":
        kills["stale"] = True
    elif change == "scope":
        st["scope"] = "maps_1_2"
    elif change == "start":
        st["start_utc"] = "2025-01-01T00:00:00Z"
    elif change == "pid":
        st["dltv_player_id"] = "8"
    elif change == "grade":
        grading[fp["offer"]["offer_id"]] = "low_score"
    elif change == "series":
        st["series_id"] = None
    else:
        fp["event"]["id"] = "ud-other"
    assert not dota._fantasy_sources([kills, fp], est, grading)


def test_both_verified_games_and_settlement_must_cover_three_maps(pair):
    import dota_estimates
    for key in (("underdog", "ud"), ("prizepicks", "pp")):
        rec = pair["index"][key]
        est = pair["estimates"][key]
        period = "Maps 1-3" if key[0] == "underdog" else "MAPS 1-3"
        rec["market"].update(stat="MAPS 1-3 Kills", period=period)
        est["identity"].update(stat="MAPS 1-3 Kills", scope=period)
        est["settle"].update(scope="maps_1_2_3")
        dota_estimates._S["index"][key + (rec["offer"]["revision"],)] = deepcopy(est)
        if key[0] == "underdog":
            assert books(pair) == [("prizepicks", 16.5, "A")]
    assert books(pair) == [("prizepicks", 16.5, "A"), ("underdog", 15.5, "B")]
    pair["estimates"]["underdog", "ud"]["settle"]["scope"] = "maps_1_2"
    assert books(pair) == [("prizepicks", 16.5, "A")]


def test_three_games_without_own_kills_requires_an_independent_three_game_receipt(monkeypatch):
    (ud, fp), _, _, grading = slate()
    pp = deepcopy(ud)
    pp["offer"].update(platform="prizepicks", offer_id="pp-kills")
    pp["event"].update(id="pp-213353", id_kind="prizepicks")
    pp["player"].update(id="pp-150790")
    pp["market"].update(period="MAPS 1-3")
    st = dict(series_id=900, dltv_player_id=7, stat="kills", scope="maps_1_2_3", start_utc=pp["event"]["start_utc"])
    estimates = {("prizepicks", "pp-kills"): dict(forecast_id="native", settle=st)}
    links = {("underdog", "7", "P1"): ("900", "7"), ("prizepicks", "213353", "150790"): ("900", "7")}
    monkeypatch.setattr(dota_history, "verified_fixture_ids", lambda keys: {k:links[k] for k in keys if k in links})
    def linked():
        return dota._fantasy_sources([fp, pp], estimates, grading)
    assert next(iter(linked().values()))["scope"] == "maps_1_2_3"
    links["underdog", "7", "P1"] = ("901", "7")
    assert not linked()
    links["underdog", "7", "P1"] = ("900", "7")
    st["scope"] = "maps_1_2"
    assert not linked()
    pp["market"].update(stat="MAPS 1-2 Kills", period="MAPS 1-2")
    assert not linked()


def test_raw_three_map_board_recovers_history_but_never_invents_native_forecast(monkeypatch, tmp_path):
    import dota_estimates
    from tests import test_dota_forecast_worker as worker
    monkeypatch.setenv(OWNER, mv())
    monkeypatch.setenv("DOTA_FORECAST_DIR", str(tmp_path / "journal"))
    monkeypatch.setenv("DOTA_RELEASE_DIR", str(tmp_path / "release"))
    monkeypatch.setenv("DOTA_HEAVY_LOCK", str(tmp_path / "train.lock"))
    body = ud_body(stat=("kills_on_maps_1_2_3", "Kills on Maps 1+2+3"))
    kills = body["over_under_lines"][0]
    kills["over_under"]["appearance_stat"]["graded_by"] = "high_score"
    fp = deepcopy(kills)
    fp.update(id="L8", stat_value="115.5")
    fp["over_under"]["id"] = "OU8"
    fp["over_under"]["appearance_stat"].update(stat="fantasy_points_on_games_1_2_3",
                                                display_stat="Fantasy Points in Games 1+2+3")
    body["over_under_lines"].append(fp)
    hist = entry()
    hist.update(id=11, rows=[(*r[:19], 11, r[20]) for r in hist["rows"]])
    monkeypatch.setattr(dota, "_ud_saved", lambda *a: ({"11": hist}, False))
    # The ordinary two-game worker fixture has zero complete three-game
    # samples. Build full 3-0 series and a BO5 target for the real fit.
    games = worker.maps()
    games += [dict(deepcopy(g), number=3, map_id=g["series_id"] * 10 + 3)
              for g in games if g["number"] == 2]
    games.sort(key=lambda g: (g["series_id"], g["number"]))
    for game in games:
        game["best_of"] = 5
    fixture = dict(worker.fixture(), best_of=5)
    monkeypatch.setattr(worker, "maps", lambda: games)
    monkeypatch.setattr(worker, "fixture", lambda: fixture)
    dota_estimates.reset()
    try:
        captured_pass(body)
        index = loaded_index({"dir": tmp_path / "journal"})
        board = build_with(monkeypatch, body, index)
        row, = [r for r in board["records"] if r["market"]["stat"] == ud_esports.DOTA3]
        assert "dota_estimate" not in row and "fantasy_sources" not in board
        assert row["point_estimate"]["n"] == 12 and row["history"]["l10"]["n"] == 10
        assert row["player"]["source_id"] == "11"
        watch = receipt(row, dota._SNAP, monkeypatch)
        assert ud_esports.ids(watch["ref"]) == ("900", "11")
        assert watch["ref"]["scope"] == "maps_1_2_3" and watch["ref"]["line"] == 115.5
    finally:
        dota_estimates.reset()
