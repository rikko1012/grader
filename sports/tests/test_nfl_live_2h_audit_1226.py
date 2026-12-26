"""Second-half NFL quotes can say pre_game after the linked fixture has started."""
from copy import deepcopy

import pytest

from sports import listed, listed_coverage as audit
from sports.tests.test_pp_period_evidence_1226 import NOW, observed, publish, switches  # noqa: F401


def live_half():
    doc, refs, game, quote = observed()
    key = "NFL_game_2h123"
    quote.update(league_ppid="NFL", event_type="team_with_duration", game_id=key, projection_type="Single Stat",
                 stat_type="Rush Yards", stat_display_name="Rush Yards", start_time=listed.iso(NOW + 2400))
    refs["league"]["name"] = refs["new_player"]["league"] = "NFL2H"
    refs["duration"]["name"] = "2nd Half"
    game.update(status="in-progress", is_live=True, external_game_id=key, start_time=listed.iso(NOW - 4600))
    game["metadata"].update(league_name="NFL", game_id=key, status="in-progress",
                            timing=dict(started_at=listed.iso(NOW - 4590)))
    return doc, dict(refs, quote=quote, meta=game["metadata"], clock=game["metadata"]["timing"])


@pytest.mark.parametrize("kind", ["standard", "goblin", "fantasy"])
def test_only_proven_second_half_leaves_pregame_count(tmp_path, kind):
    doc, part = live_half()
    if kind == "goblin":
        part["quote"].update(odds_type="goblin", allowed_wager_types="over")
    elif kind == "fantasy":
        part["quote"].update(stat_type="Fantasy Score", stat_display_name="Fantasy Score", projection_type="Fantasy Score")
    report, table = publish(tmp_path, doc, "nfl")
    assert report["received"] == report["started_fixture"] == report["inactive"] == 1
    assert report["expected"] == report["missing"] == report["published"] == 0
    assert report["state"] == "ok" and not audit.alerts([report])
    assert not table.get("rows") and not table.get("ladders")


@pytest.mark.parametrize("item,field,bad", [
    ("quote", "game_id", "NFL_game_other"), ("quote", "event_type", "team"),
    ("game", "is_live", False), ("game", "status", "pre-game"), ("meta", "status", "scheduled"),
    ("meta", "game_id", "NFL_game_other"), ("meta", "league_name", "NBA"),
    ("game", "start_time", listed.iso(NOW + 1)), ("clock", "started_at", listed.iso(NOW + 1)),
    ("game", "end_time", listed.iso(NOW - 1)),
    ("clock", "started_at", None), ("duration", "name", "Full"), ("duration", "name", "1Q"),
    ("league", "name", "NBA2H"), ("new_player", "league", "NFL"), ("league", "name", "NFL"),
])
def test_conflicting_or_unverified_game_stays_missing(tmp_path, item, field, bad):
    doc, part = live_half()
    part[item][field] = bad
    report, _ = publish(tmp_path, doc, "nfl")
    assert report["missing"] == report["expected"] == 1
    assert not report["started_fixture"] and audit.alerts([report])


@pytest.mark.parametrize("repeat", ["game", "duration", "league", "new_player"])
def test_duplicate_links_never_count_as_started(tmp_path, repeat):
    doc, _ = live_half()
    item = next(r for r in doc["included"][-4:] if r["type"] == repeat)
    doc["included"].append(deepcopy(item))
    report, _ = publish(tmp_path, doc, "nfl")
    assert report["missing"] == 1 and not report["started_fixture"] and audit.alerts([report])


def test_no_side_is_not_counted_twice(tmp_path):
    doc, parts = live_half()
    parts["quote"].update(odds_type="goblin", allowed_wager_types=None)
    report, _ = publish(tmp_path, doc, "nfl")
    assert report["received"] == report["no_side"] == 1
    assert report["started_fixture"] == report["expected"] == report["missing"] == 0


def test_a_live_quote_leaking_into_inventory_remains_an_alert(tmp_path, monkeypatch):
    doc, _ = live_half()
    original = listed.write

    def leaked(root, sport, app, body):
        if sport == "nfl":
            body = dict(body, rows=[[doc["data"][-1]["id"], NOW + 2400, "game-a", "new-1", "Player",
                                    "GSW", "SAS", "RB", "rush_yds", "Rush Yards", "second_half",
                                    6.5, True, True, 0]])
        return original(root, sport, app, body)

    monkeypatch.setattr(listed, "write", leaked)
    report, _ = publish(tmp_path, doc, "nfl")
    assert report["started_fixture"] == report["unexpected"] == 1
    assert report["state"] == "partial" and audit.alerts([report])


def test_another_id_or_duplicate_projection_cannot_hide_behind_this_game(tmp_path):
    doc, _ = live_half()
    duplicate = deepcopy(doc["data"][-1])
    unrelated = deepcopy(duplicate)
    unrelated["id"] = "other"
    unrelated["relationships"]["game"]["data"]["id"] = "unmatched"
    doc["data"].extend([duplicate, unrelated])
    doc["meta"]["total_count"] += 2
    report, _ = publish(tmp_path, doc, "nfl")
    assert report["started_fixture"] == report["duplicate"] == report["missing"] == 1
    assert report["state"] == "partial" and audit.alerts([report])


@pytest.mark.parametrize("order", ["before", "after"])
def test_inactive_copy_of_id_cannot_supply_a_missing_game_link(tmp_path, order):
    doc, part = live_half()
    inactive = deepcopy(doc["data"][-1])
    inactive["attributes"]["status"] = "suspended"
    part["quote"]["event_type"] = "team"
    doc["data"].insert(len(doc["data"]) - (order == "before"), inactive)
    doc["meta"]["total_count"] += 1
    report, _ = publish(tmp_path, doc, "nfl")
    assert report["inactive"] == report["missing"] == 1
    assert not report["started_fixture"] and audit.alerts([report])
