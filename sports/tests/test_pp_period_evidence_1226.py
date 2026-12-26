"""One late period on a live fixture and one scheduled Q1 two-kicker Goblin."""
from copy import deepcopy
import json

import pytest

from history_point import ladders, paired
from sports import listed, listed_coverage as audit, pp_slate as pp
from sports.tests.test_created_slate_1213 import NOW, chunks, observed
from sports.tests.test_nfl_2h_combo_1226 import slate


@pytest.fixture(autouse=True)
def switches(monkeypatch):
    for k in ("SCOUT_PP_COMBINED", "SCOUT_PERIOD_LISTINGS", "SCOUT_MAJOR_INVENTORY_AUDIT",
              "SCOUT_PP_LADDERS", "SPORTS_PP_NFL_Q1_PAIR_1226"):
        monkeypatch.setenv(k, "1")


def publish(path, doc, sport):
    pp.save_stream(path/pp.FILE, chunks(doc), NOW)
    source = pp.listed_now(path/pp.FILE)
    status = audit.status(path, {"prizepicks":source}, NOW+1)
    report = next(x for x in status if x.get("sport") == sport)
    table = json.loads(listed._path(path, sport, "prizepicks").read_bytes())
    return report, table


def quarter():
    doc, data = slate()
    data["quote"].update(event_type="team_with_duration", description="MIA/LAC 1Q", line_score=.5,
                         start_time=data["game"]["start_time"], odds_type="goblin", allowed_wager_types="over")
    data["league"]["name"] = "NFL1Q"
    data["duration"]["name"] = "1Q"
    data["pair"].update(combo=False, league="NFL1Q", ppid="CMBO_group_exact123")
    data["actor1"].update(ppid="CMBO_group_exact123")
    data["actor2"].update(ppid="NFL_player_player1")
    data["actor3"].update(ppid="NFL_player_player2")
    return doc, data


def test_confirmed_quarter_only_remains_an_over_only_alternate(tmp_path):
    doc, data = quarter()
    report, table = publish(tmp_path, doc, "nfl")
    assert report["expected"] == report["same"] == 4 and report["state"] == "ok"
    assert len(table["rows"]) == 3 and all(r[0] != "1000" for r in table["rows"])
    (_, choices), = ladders.unpack(table, NOW+1)
    (kind, row), = choices
    assert kind == "goblin" and row[0] == "1000" and row[3] == "100"
    assert row[9:] == ["FG Made (Combo)", "q1", .5, True, None, 1]
    assert row[1] == NOW+3600 and paired.parse("nfl", row, NOW) is None
    assert not list(ladders.unpack(table, NOW+3600))


@pytest.mark.parametrize("item,key,value", [
    ("quote", "game_id", "NFL_game_other"), ("quote", "description", "LAC/MIA 1Q"),
    ("quote", "event_type", "combo"), ("quote", "start_time", listed.iso(NOW+3600.1)),
    ("quote", "allowed_wager_types", "under"), ("league", "name", "NFL2H"), ("duration", "name", "1H"),
    ("game", "status", "created"), ("game", "is_live", True), ("meta", "league_name", "MLB"),
    ("actor1", "ppid", "CMBO_group_other123"), ("actor1", "name", "One Player + Another Player"),
    ("actor1", "combo", False), ("actor2", "team", "MIA"), ("actor2", "ppid", "NFL_player_player2"),
    ("actor3", "league", "NFL2H"), ("source1", "game_id", None), ("source2", "in_game", True),
    ("source3", "stat_type", "Attempts"), ("pair", "name", "Another Player + Two Player"),
    ("pair", "ppid", "NFL_player_player1"), ("pair", "position", "QB"), ("pair", "league", "NFL"),
])
def test_does_not_resolve_without_independent_pair_and_native_singles(tmp_path, item, key, value):
    doc, data = quarter()
    data[item][key] = value
    report, table = publish(tmp_path, doc, "nfl")
    assert not table.get("ladders")
    assert report["state"] == "partial" and report["missing"] > 0


@pytest.mark.parametrize("kind", ["rollback", "suspended", "duplicate", "duplicate_player", "no_side", "promo"])
def test_no_second_chance_for_duplicate_or_held_quote(tmp_path, monkeypatch, kind):
    doc, data = quarter()
    if kind == "rollback":
        monkeypatch.setenv("SPORTS_PP_NFL_Q1_PAIR_1226", "0")
    elif kind in ("duplicate", "duplicate_player"):
        idx = -4 if kind == "duplicate" else -1
        row = deepcopy(doc["data"][idx])
        if kind == "duplicate_player":
            row["id"] = "1004"
        doc["data"].append(row)
        doc["meta"]["total_count"] += 1
    else:
        data["quote"].update({"suspended":dict(status="suspended"), "promo":dict(is_promo=True),
                              "no_side":dict(allowed_wager_types=None)}[kind])
    _, table = publish(tmp_path, doc, "nfl")
    assert not table.get("ladders")


@pytest.mark.parametrize("bad", [None, "live", "game_id", "started_at", "clock", "status", "full", "duplicate"])
def test_only_a_confirmed_started_fixture_is_excluded_from_pregame(tmp_path, bad):
    doc, rel, game, quote = observed()
    quote.update(league_ppid="NBA", event_type="team_with_duration", game_id=game["external_game_id"],
                 stat_type="Points", stat_display_name="Points")
    rel["league"]["name"] = rel["new_player"]["league"] = "NBA4Q"
    rel["duration"]["name"] = "4Q"
    game.update(status="in-progress", is_live=True, start_time=listed.iso(NOW-2400))
    game["metadata"].update(status="in-progress", timing=dict(started_at=listed.iso(NOW-2390)))
    if bad == "live":
        game["is_live"] = False
    elif bad == "game_id":
        quote["game_id"] = "NBA_game_other"
    elif bad == "started_at":
        game["metadata"]["timing"]["started_at"] = listed.iso(NOW+1)
    elif bad == "clock":
        game["start_time"] = listed.iso(NOW+1)
    elif bad == "status":
        game["metadata"]["status"] = "scheduled"
    elif bad == "full":
        rel["duration"]["name"] = "Full"
    elif bad == "duplicate":
        doc["included"].append(deepcopy(doc["included"][-1]))
    report, table = publish(tmp_path, doc, "nba")
    assert not table["rows"] and report["received"] == 1
    if bad:
        assert report["missing"] == 1 and report["started_fixture"] == 0 and audit.alerts([report])
    else:
        assert report["inactive"] == report["started_fixture"] == 1
        assert report["missing"] == report["expected"] == 0 and not audit.alerts([report])
