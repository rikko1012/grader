"""Whole-history role means must not depend on a slate, price or grade."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import sqlite3

import pytest

from sports.new_sports import history, role_league as roles, source_archive, splits, store

AT = datetime(2026, 12, 20, tzinfo=timezone.utc)


def game(sport, player, days, stats, *, seen=None, **ctx):
    source = roles._SOURCES[sport]
    start = AT - timedelta(days=days)
    return history._row(sport, source, days, player, "Test", "A", "B", start.isoformat(),
                        (seen or start + timedelta(hours=4)).isoformat(), stats, completed=True, **ctx)


def market(doc, player, stat, scope="full_game"):
    key = doc.get("players_by_market", {}).get(player, {}).get(stat) or doc["players"][player]
    return doc["cohorts"][key]["markets"][stat + "|" + scope]


@pytest.mark.parametrize("sport", ["wnba", "cbb"])
def test_athlete_weighted_as_of_with_import_guard_and_archive(tmp_path, sport):
    path = tmp_path / sport / "history.db"
    def guard(player, days, points, **ctx):
        return game(sport, player, days, {"pts": points, "min": 15, "reb": 2, "ast": 3}, position="G", **ctx)
    rows = [guard(1, d, d) for d in range(1, 12)]
    rows += [guard(2, 200, 0), guard(3, 366, 99), guard(4, 3, 99, did_not_play=True),
             game(sport, 5, 3, {"pts": 5, "min": 0}, position="G"),
             game(sport, 6, 2, {"pts": 99, "min": 17}, position="F"),
             guard(7, 2, 99, seen=AT + timedelta(days=1)), guard(8, 2, 99)]
    store.append(path, rows)
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT)")
        con.execute("INSERT INTO import_availability SELECT revision,? FROM observations WHERE player LIKE '%:8'",
                    ((AT + timedelta(days=1)).isoformat(),))
    result = roles.build(path, sport, AT.isoformat())
    assert len(result["players"]) == 3
    pid = sport + ":espn:1"
    assert market(result, pid, "points") == dict(avg=2.75, players=2, games=11)
    assert market(result, pid, "pra")["avg"] == 7.75
    assert source_archive.rotate(path.parent, "history", now=AT + timedelta(days=500),
                                 reserve_bytes=0, max_rows=2)["status"] == "archived"
    assert roles.build(path, sport, AT.isoformat()) == result
    with pytest.raises(TimeoutError):
        roles.build(path, sport, AT.isoformat(), deadline=0)


def test_cfb_missing_components_and_split_revoked_by_correction(tmp_path):
    path = tmp_path / "cfb/history.db"
    base = game("cfb", 4, 2, {"pass_yds": 103, "pass_att": 10}, position="QB")
    split = splits._detail(base, {"q1:pass_yds": 13}, base["known_at"])
    store.append(path, [base])
    store.append(path.parent / "splits/history.db", [split])
    result = roles.build(path, "cfb", AT.isoformat())
    assert market(result, "cfb:espn:4", "pass_yds", "q1")["avg"] == 13
    assert "pass_rush_yds|full_game" not in result["cohorts"]["Quarterbacks"]["markets"]
    store.append(path, [game("cfb", 4, 2, {"pass_att": 10}, position="QB", seen=AT)])
    assert list(roles.build(path, "cfb", AT.isoformat())["cohorts"]["Quarterbacks"]["markets"]) == ["pass_att|full_game"]


def test_nhl_confirmed_starts_only(tmp_path):
    path = tmp_path / "nhl/history.db"
    store.append(path, [game("nhl", 1, day, {"saves": day, "minutes": 55}, position="G",
                             role="goalie", goalie_started=flag) for day, flag in enumerate((True, None, False), 1)])
    result = roles.build(path, "nhl", AT.isoformat())
    assert market(result, "nhl:nhl:1", "saves") == dict(avg=1, games=1, players=1)


def test_cfb_match_saved_roster_by_id_team_and_capture_time(tmp_path):
    folder = tmp_path / "rosters"
    folder.mkdir()
    recent = game("cfb", 4, 2, {"pass_att": 22, "rush_att": 4})
    player = dict(id=recent["player_id"], team_id="1", sport="cfb", role="QB", observed_at=AT.isoformat())
    frame = dict(observed_at=AT.isoformat(), team=dict(id="1", history_tag="A"), players=[player])
    def group():
        (folder / "1.json").write_text(json.dumps(frame))
        return roles._college_group([recent], roles._college_rosters(tmp_path, AT, None))
    assert group() == ("Quarterbacks", "position")
    player["team_id"] = "2"
    assert group() == ("Pass attempts lead", "usage")
    player["team_id"] = "1"
    player["observed_at"] = (AT + timedelta(seconds=1)).isoformat()
    assert group() == ("Pass attempts lead", "usage")
    frame["observed_at"] = player["observed_at"]
    assert group() == ("Pass attempts lead", "usage")


def test_mlb_two_way_separates_starts_and_plate_appearances(tmp_path):
    path = tmp_path / "mlb/history.db"
    both = {"batters_faced": 12, "plate_appearances": 3, "pitcher_strikeouts": 5, "hits": 1}
    store.append(path, [game("mlb", 1, 2, both, position="DH", pitcher_started=True),
                        game("mlb", 1, 3, dict(both, plate_appearances=0), position="DH", pitcher_started=False)])
    result = roles.build(path, "mlb", AT.isoformat())
    assert market(result, "mlb:mlb:1", "hits")["games"] == 1
    assert market(result, "mlb:mlb:1", "pitcher_strikeouts")["games"] == 1
    assert len(set(result["players_by_market"]["mlb:mlb:1"].values())) == 2


def test_val_agent_exact_maps_do_not_mix_missing_map_or_missing_field(tmp_path):
    path = tmp_path / "valorant/history.db"
    store.append(path, [game("valorant", 1, day, {"kills": pos, **({"deaths": 2} if pos == 1 else {})},
                             map_id=pos, map_position=pos, scope=f"map{pos}", agents=["Jett"])
                        for day, pos in ((1, 1), (1, 2), (2, 2))])
    result = roles.build(path, "valorant", AT.isoformat())
    assert market(result, "valorant:vlr:1", "kills", "maps1_2") == dict(avg=3, games=1, players=1)
    assert "deaths|maps1_2" not in result["cohorts"]["Jett most played"]["markets"]


def test_cod_observed_usage_and_title_isolation(tmp_path):
    path = tmp_path / "cod/history.db"
    store.append(path, [game("cod", player, day, dict(kills=day, first_blood_count=2,
                       first_death_count=1, rounds=10), title_id=title, mode="Search & Destroy",
                       scope="map2", map_id=2, map_position=2) for player, title, first in
                       ((1, 2, 1), (1, 1, 8), (2, 1, 8)) for day in range(first, first + 3)])
    result = roles.build(path, "cod", AT.isoformat())
    assert len(result["players"]) == 1
    assert market(result, "cod:breakingpoint:1", "kills", "map2") == dict(avg=2, players=1, games=3)
    assert "Gamer" not in json.dumps(result)


def test_cod_verified_format_and_series_score(tmp_path):
    path = tmp_path / "cod/history.db"
    rows = [game("cod", 1, 1, dict(kills=10, deaths=pos), title_id=2, best_of=3, mode=mode,
                 scope=f"map{pos}", map_id=pos, map_position=pos)
            for pos, mode in enumerate(("Hardpoint", "Search & Destroy"), 1)]
    store.append(path, rows)
    result = roles.build(path, "cod", AT.isoformat())
    fmt = result["cohorts"][result["players"]["cod:breakingpoint:1"]]
    assert fmt["kind"] == "format" and "kd_ratio|series" not in fmt["markets"]
    (path.parent / "series-scores.json").write_text(json.dumps({
        rows[0]["event_id"]: dict(start=rows[0]["start"], n=2, teams=["A", "B"],
                                  best_of=3, checked=AT.isoformat())}))
    result = roles.build(path, "cod", AT.isoformat())
    assert market(result, "cod:breakingpoint:1", "kd_ratio", "series")["avg"] == pytest.approx(20/3)


def test_role_pages_equal_uninterrupted_scan(tmp_path):
    path = tmp_path / "cbb/history.db"
    store.append(path, [game("cbb", p, i, {"pts": p+i, "min": 22}, position="G")
                        for i in range(1, 6) for p in (10, 2, 32)])
    expected = roles.build(path, "cbb", AT.isoformat())
    page = {}
    for i in range(3):
        batch = roles.build(path, "cbb", AT.isoformat(), deadline=roles.time.monotonic()+1, page=page)
        if i < 2:
            assert batch is None and len(page["partial"]["players"]) == i+1
            page["after"] = page.pop("next")
            page = json.loads(json.dumps(page))
    assert batch == expected


def test_cfb_pages_freeze_roster_at_start(tmp_path, monkeypatch):
    path = tmp_path / "cfb/history.db"
    store.append(path, [game("cfb", pid, 2, {"pass_yds": 200, "pass_att": 10}) for pid in (1, 2)])
    roster = {(f"cfb:espn:{pid}", "A"): "Quarterbacks" for pid in (1, 2)}
    monkeypatch.setattr(roles, "_college_rosters", lambda *_: roster)
    expected = roles.build(path, "cfb", AT.isoformat())
    page = {}
    assert roles.build(path, "cfb", AT.isoformat(), deadline=roles.time.monotonic()+1, page=page) is None
    page["after"] = page.pop("next")
    roster.clear()
    got = roles.build(path, "cfb", AT.isoformat(), deadline=roles.time.monotonic()+10,
                      page=json.loads(json.dumps(page)))
    assert got == expected and got["cohorts"]["Quarterbacks"]["markets"]["pass_yds|full_game"]["players"] == 2
