"""The member research UI and the importer use the same units, samples and stat keys."""
from pathlib import Path
from datetime import datetime, timedelta, timezone
import json
import shutil
import subprocess

import pytest

from offer_contracts import research

NOW = 1800000000


def test_legacy_workspace_rollback_keeps_original_history_without_hiding_new_hub_data(monkeypatch):
    import research_trends
    import units_all

    games, line = [9, 7, 8], 7.5
    tally = dict(n=3, over=2, under=1)
    for switch in ("SCOUT_UNITS_ALL", "SCOUT_SIDE_FACTS", "SCOUT_RESEARCH_1220"):
        monkeypatch.delenv(switch, raising=False)
    original = units_all.key()
    expected = {"trend": [8.0, 2, 1, 3, 1]}
    assert research_trends.workspace_fields(games, line, tally) == expected
    monkeypatch.setenv("SCOUT_UNITS_ALL", "0")
    assert research_trends.workspace_fields(games, line) == expected
    monkeypatch.setenv("SCOUT_SIDE_FACTS", "0")
    rollback = units_all.key()
    assert rollback != original
    assert research_trends.workspace_fields(games, line) == {}
    assert research_trends.workspace_fields(games, line, tally) == {}
    assert research_trends.fields(games, line, tally) == expected
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    assert units_all.key() != rollback
    assert research_trends.workspace_fields(games, line, tally) == expected
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    assert research_trends.workspace_fields(games, line, tally) == {}


def test_map_finishes_do_not_need_a_stable_lineup_or_use_a_missing_score_as_zero():
    from player_research import roster_stats
    row = {"stats": {}, "map_details": [dict(n=i, kills=9) for i in [1, 2]]}
    maps = [dict(kills=9, roster={k: dict(name=str(k), kills=9) for k in roster})
            for roster in ([1, 2, 3, 4, 5], [1, 2, 3, 4, 6])]
    assert roster_stats(row, maps, 1) is None
    assert "finish" not in row and row["share_pct"] == 20
    assert all(m["finish"] == 1 and m["share_pct"] == 20 for m in row["map_details"])
    row = {"stats": {}, "map_details": [dict(n=i, kills=9) for i in [1, 2]]}
    maps[0]["team_kills"] = 40
    maps[1]["roster"][2]["kills"] = None
    assert roster_stats(row, maps, 1) is None
    assert "finish" not in row and "share_pct" not in row
    assert all("finish" not in m and "share_pct" not in m for m in row["map_details"])


@pytest.mark.parametrize("sport", ["cs2", "lol", "dota", "cod", "valorant"])
def test_only_rank_after_ten_distinct_maps(sport):
    c = research.Catalog(sport, NOW, "Fixture")
    # The fifth opponent has 18 appearances, but only nine maps.
    for athlete in range(2):
        for i, rate in enumerate((10, 15, 20, 25, 100)):
            for day in range(9 if i == 4 else 10):
                c.add(str(athlete), f"Player {athlete}", "A", f"T{i}", "", f"{day}-{i}", NOW-day-1, {"kills": rate})
    doc = c.finish()
    assert doc["min_games"] == 10 and doc["unit"] == "map"
    assert [r[0] for r in doc["defense"]] == ["T3", "T2", "T1", "T0"]
    assert all(r[3:6] == [20, 10, 17.5] for r in doc["defense"])
    assert all(r[7] == 49 for r in doc["players"])
    assert json.loads(research.pack(doc)) == doc
    with pytest.raises(ValueError):
        research.pack(dict(doc, min_games=5))
    with pytest.raises(ValueError):
        research.pack(dict(doc, unit="game", min_games=5))
    doc["defense"][0][4] = 9
    with pytest.raises(ValueError):
        research.pack(doc)


@pytest.mark.skipif(not shutil.which("node"), reason="Node unavailable")
def test_defense_join_and_threshold_javascript():
    script = Path(__file__).with_name("research_defense.test.js")
    subprocess.run([shutil.which("node"), str(script)], check=True, timeout=10)


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_game_books_attach_only_two_sided_quotes_from_exact_current_cached_event(monkeypatch, sport):
    import player_research as pr
    monkeypatch.setenv("SCOUT_TEAM_ODDS", "1")
    now = datetime.now(timezone.utc)
    stamp = lambda sec: (now + timedelta(seconds=sec)).isoformat()
    eid = sport + ":espn:123"
    teams = ["A", "B"]
    rec = {"sport": sport, "event": dict(id=eid, teams=teams, start_utc=stamp(1800), lock_utc=stamp(600)),
           "player": dict(team="B",opponent="A")}
    primary = dict(teams=teams, kind="american", source="Sportsbook", prices=[120, -140],
                   seen_at=stamp(-50), expires_at=stamp(1200))
    book = {"label": "Sportsbook", "markets": {
        "money-line": {"awayOdds": 120, "homeOdds": -140},
        "spread": {"awayOdds": -105, "homeOdds": -115, "awaySpread": 2.5, "homeSpread": -2.5},
        "totals": {"overOdds": -109, "underOdds": -111, "total": 215.5}}, "private": "never"}
    event = dict(id="espn:123", league=sport, away="A", home="B", start_utc=stamp(1800),
                 seen_at=stamp(-50), books={"b":book}, private="never")
    cut = dict(league=sport, source="ESPN", events=[event], observed_at=stamp(-20))
    cache = {("ws_team_odds",sport): dict(sport=sport,events={eid:primary}), ("ws_game_books",sport): cut}
    monkeypatch.setattr(pr,"peek",lambda srv,key: json.dumps(cache[key]).encode() if key in cache else None)
    def prices():
        return pr._odds(None,rec,now).get("game_books", [])
    row, = prices()
    assert row["event_id"] == eid and row["teams"] == teams and row["prices"] == [120,-140]
    assert row["spread"] == dict(lines=[2.5,-2.5],prices=[-105,-115])
    assert row["total"] == dict(line=215.5,prices=[-109,-111]) and row["source"] == "Sportsbook"
    assert pr.ts(row["expires_at"]) == pr.ts(stamp(600)) and pr.ts(row["seen_at"]) == pr.ts(stamp(-50))
    assert "never" not in json.dumps(row)
    for obj,key,bad in [(event,"id","espn:456"), (event,"start_utc",stamp(7200)), (event,"home","A"),
                        (primary,"prices",[120,-135]), (primary,"teams",teams[::-1]), (cut,"source","unverified"),
                        (cut,"events",[event,event]), (cut,"observed_at",stamp(-1801)), (book,"suspended",True),
                        (event,"seen_at",stamp(-49)), (rec["event"],"lock_utc",stamp(-1))]:
        old = obj.get(key)
        obj[key] = bad
        assert not prices()
        obj[key] = old
    book["markets"]["spread"]["suspended"] = True
    book["markets"]["totals"]["underOdds"] = None
    row, = prices()
    assert "spread" not in row and "total" not in row
    cache.pop(("ws_game_books", sport))
    assert not prices() and pr._odds(None,rec,now)["win_pct"] > 50


@pytest.mark.parametrize("sport", ["cs2", "lol"])
def test_peers_need_a_complete_roster_for_ranks_and_never_infer_a_result_from_kills(sport,monkeypatch):
    import research_focus as f
    rows = [dict(id=2, player_id=i, player=str(i), team="Team", team_id="T", date="2026-12-14",
                 maps=[[1,"Map", i,1,2,1]], games=[dict(n=1,kills=i)], bo=3, won=1, lost=2)
            for i in range(1,6)]
    if sport == "cs2":
        import research_cs2 as src
        import sys
        from types import SimpleNamespace
        monkeypatch.setitem(sys.modules,"cs2_roles",SimpleNamespace(card_role=lambda *a, **k: {}))
        def peers():
            return src.similar(dict(scope="1", prop="kills"), {"series":rows})
    else:
        import research_lol as src
        def peers():
            return src.similar(dict(scope="Map 1", stat="kills"), rows, {}, {})
    complete = f._public(peers(),sport,"similar",{})["data"]["rows"]
    assert all(r["result"] == "L" and "id" not in r and "team_id" not in r for r in complete)
    assert sorted(r["spot"] for r in complete) == [1,2,3,4,5]
    rows.pop()
    rows[0]["won"] = 2
    raw = peers()["rows"]
    assert not any(r.get("spot") for r in raw)
    assert next(r for r in raw if r["player"] == "1")["result"] is None
