"""Keep alternate book prices bound to the offered fixture, including rematches."""
from datetime import datetime, timezone

import pytest

import book_providers as bp
import workspace_books as wb
from tests.test_dfs_more_1209 import board_rec, epick_parse
from tests.test_pickem_readers import _aleksib_offer, _subj


@pytest.fixture
def quote():
    return next(o for o in epick_parse()[0] if o["player"] == "Tyrese Haliburton" and o["stat"] == "points")


def game(o, hours=0, teams=("IND", "WAS")):
    start = datetime.fromtimestamp(o["event_start"] + hours * 3600, timezone.utc).isoformat()
    return board_rec(o["player"], "IND", start, o["line"], teams=teams)


def test_epick_never_crosses_to_the_other_meeting(quote):
    rule = bp.providers()["epick"]["match"]
    today, later = game(quote), game(quote, 48)
    assert wb.match(wb.subjects([later]), quote, rule) == (None, "another match")
    assert wb.match(wb.subjects([later, today]), quote, rule) == ([today], None)
    assert wb.match(wb.subjects([game(quote, teams=("IND", "BOS"))]), quote, rule) == (None, "another match")
    assert wb.match(wb.subjects([game(quote, teams=("WSH", "IND"))]), quote, rule)[0]


@pytest.mark.parametrize("pid", ["dabble", "hotstreak", "splash"])
@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_team_and_player_alone_cannot_move_another_fixture_price(quote, pid, sport):
    rule = bp.providers()[pid]["match"]
    o = dict(quote, sport=sport, provider=pid, book=pid, team_norm="ind")
    for hours, teams, expected in (
        (0, ("WAS", "IND"), True),
        (1.5, ("IND", "WAS"), True),
        (2, ("IND", "WAS"), False),
        (0, ("IND", "BOS"), False),
        (0, ("IND",), True),
        (1, ("IND", "WSH"), True),
    ):
        row = dict(game(o, hours, teams), sport=sport)
        got, _ = wb.match(wb.subjects([row]), o, rule)
        assert bool(got) is expected, (hours, teams)
    data = dict(game(o), sport=sport)
    data["event"]["start_utc"] = "bad"
    assert wb.match(wb.subjects([data]), o, rule) == (None, "another match")
    current = dict(game(o), sport=sport)
    assert wb.match(wb.subjects([current, data]), o, rule) == (None, "another match")


def test_esports_alias_delay_and_rematch():
    o = _aleksib_offer()
    rule = bp.providers()["dabble"]["match"]
    for when, teams, expected in (
        ("06T09:00", ("Natus Vincere", "PARIVISION"), True),
        ("06T07:00", ("NAVI", "PRV"), True),
        ("06T07:00", ("NAVI", "FaZe"), False),
        ("07T06:30", ("Natus Vincere", "PARIVISION"), False),
    ):
        _, sub = _subj("Natus Vincere", teams=teams, start="2026-11-" + when + ":00+00:00")
        assert bool(wb.match(sub, o, rule)[0]) is expected


def test_only_right_fixture_reaches_book_and_no_board_only_quote_in_ev(quote, monkeypatch):
    import workspace_markets as markets

    today, later = game(quote), game(quote, 48)
    monkeypatch.setattr(wb, "records", lambda *_: ([later, today], {"body": "x", "index": {}}))
    monkeypatch.setattr(wb, "reader", lambda *_: None)
    monkeypatch.setattr(wb, "_dfs_board_row", lambda *_: lambda _: None)
    monkeypatch.setattr(bp, "offers", lambda pid, *a: [quote] if pid == "epick" else [])
    monkeypatch.setattr(bp, "enabled", lambda pid: pid == "epick")
    monkeypatch.setattr(bp, "state", lambda pid: dict(at=quote["observed_at"], offers=[quote]))
    now = quote["observed_at"] + 1
    status, doc = wb.build(None, "nba", "epick", now=now)
    assert status == 200 and len(doc["records"]) == 1
    assert doc["records"][0]["event"]["id"] == today["event"]["id"]
    monkeypatch.setattr(wb, "book_quotes", lambda _: ([], {}))
    monkeypatch.setattr(markets, "direct_pickem", lambda: ["epick"])
    assert not markets.groups(None, "nba", now)


def test_lol_short_club_names_are_the_captured_pair_only():
    from tests.test_pickem_readers import load, NOW, stats
    o = next(o for o in bp.parse_dabble(load("lol_details.json"), NOW, "lol", stats())[0]
             if o["player"] == "ShowMaker")
    rule = bp.providers()["dabble"]["match"]
    for hours, teams, expected in ((0, ("BLG", "DK"), True), (0, ("T1", "DK"), False),
                                   (3, ("BLG", "DK"), True), (4, ("BLG", "DK"), False)):
        row = dict(game(o, hours, teams), sport="lol")
        row["player"]["team"] = o["team"]
        row["market"].update(stat=o["stat"], period=o["period"])
        assert bool(wb.match(wb.subjects([row]), o, rule)[0]) is expected


def test_a_partial_team_list_cannot_override_a_conflicting_game(quote):
    rule = bp.providers()["epick"]["match"]
    row = game(quote)
    for teams, expected in ((["ind"], True), (["bos"], False), ([], False)):
        assert bool(wb.match(wb.subjects([row]), dict(quote, event_teams=teams), rule)[0]) is expected
    for at in (None, float('nan'), float('inf')):
        assert not wb.match(wb.subjects([row]), dict(quote, event_start=at), rule)[0]

@pytest.mark.parametrize("sport,club,abbr,rival", [
    ("cs2", "Natus Vincere", "NAVI", "PRV"), ("cs2", "PARIVISION", "PRV", "NAVI"),
    ("lol", "Dplus KIA", "DK", "BLG"), ("lol", "Bilibili Gaming", "BLG", "DK"),
])
def test_dabble_club_abbreviation_requires_both_teams_and_the_right_event(sport, club, abbr, rival):
    from tests.test_pickem_readers import load, NOW, stats
    detail = load(sport + "_details.json")
    assert any(t["name"] == club and t["abbreviation"] == abbr for t in detail["data"]["teams"])
    fixture = bp.parse_dabble(detail, NOW, sport, stats())[0][0]
    o = dict(fixture, team=club, team_norm=bp.norm(club), player="Fixture player", player_norm=bp.norm("Fixture player"))
    rule = bp.providers()["dabble"]["match"]

    def record(team=abbr, teams=(abbr, rival), hours=0):
        r = dict(game(o, hours, teams), sport=sport)
        r["player"]["team"] = team
        r["market"].update(stat=o["stat"], period=o["period"])
        return r

    for row in (record(), record(teams=(rival, abbr)), record(hours=3)):
        assert wb.match(wb.subjects([row]), o, rule) == ([row], None)
    for row in (record(team=rival), record(team=abbr + " Junior"), record(teams=(abbr,)), record(teams=(abbr, "Other")),
                record(hours=4), dict(record(), sport="nba")):
        assert wb.match(wb.subjects([row]), o, rule)[0] is None
    for changed in (dict(o, event_teams=[]), dict(o, provider="splash"), dict(o, sport="nba"), dict(o, player_norm="other")):
        assert wb.match(wb.subjects([record()]), changed, rule)[0] is None
    one, two = record(), record()
    two["event"]["id"] = "another meeting"
    assert wb.match(wb.subjects([one, two]), o, rule) == (None, "two board players share this name")
