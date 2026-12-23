"""feeds-1223: the player behind a line when an app spells or files him another way. Shapes of December 23; no request."""
from copy import deepcopy

import pytest

from sports import adapters, config, lines, listed, listed_defense, listed_research, names, pp_slate, pp_wager
from sports.new_sports import identity
from sports.tests import helpers as h
from sports.tests.conftest import fixture
from sports.tests.test_period_inventory_1213 import NOW, chunks, ppdoc, read

NBA = config.league("nba")


# ---------------------------------------------------------------- PrizePicks: a "combo" of one person (Nikola Vucevic, CHA @ ORL)
@pytest.mark.parametrize("name,team,away,home,stat,combo", [
    ("Nikola Vu\u010devi\u0107", "ORL", "CHA", "ORL", "Points", False),
    ("Yaxel Lendeborg + Cameron Boozer", "GSW/MEM", "MEM", "GSW", "Points (Combo)", True),
    ("Joe Burrow + Anthony Richardson Sr.", "CIN", "CIN", "IND", "Pass Yards", True),
    ("Nikola Vucevic", "ORL", "CHA", "ORL", "Points (Combo)", True),        # the stat itself is a combo
    ("Nikola Vucevic", "BOS", "CHA", "ORL", "Points", True),                # his club does not play in this game
    ("Nikola Vucevic", "ORL", "ORL", "ORL", "Points", True), ("Nikola Vucevic", None, "CHA", "ORL", "Points", True),
    ("Vucevic", "ORL", "CHA", "ORL", "Points", True), ("", "ORL", "CHA", "ORL", "Points", True)])
def test_one_name_one_club_one_game_is_one_person(monkeypatch, name, team, away, home, stat, combo):
    assert pp_wager.is_combo(True, name, team, away, home, stat) is combo
    assert pp_wager.is_combo(False, name, team, away, home, stat) is False
    monkeypatch.setenv("SPORTS_PP_ONE_PERSON", "0")
    assert pp_wager.is_combo(True, name, team, away, home, stat) is True


def test_the_flagged_person_is_stored_and_archived_like_everybody_else():
    body = fixture("pp_nba.json")
    want = {r.offer_id: r.player_id for r in adapters.pp_offers(body, NBA, h.T0, h.resolver()).records if r.player_name == "Karl-Anthony Towns"}
    kept = len(lines.pp_parse(body, NBA))
    pair = adapters.pp_offers(body, NBA, h.T0, h.resolver()).reason_counts()
    next(x for x in body["included"] if x["type"] == "new_player" and x["id"] == "216220")["attributes"]["combo"] = True
    batch = adapters.pp_offers(body, NBA, h.T0, h.resolver())
    assert want and {r.offer_id: r.player_id for r in batch.records if r.player_name == "Karl-Anthony Towns"} == want
    assert batch.reason_counts() == pair and len(lines.pp_parse(body, NBA)) == kept        # the real pair stays out, as before


def test_his_listed_row_names_club_and_opponent_not_a_combo(tmp_path, monkeypatch):
    for flag in ("SCOUT_PERIOD_LISTINGS", "SCOUT_PP_COMBINED"):
        monkeypatch.setenv(flag, "1")
    doc = ppdoc()
    person = next(x for x in doc["included"] if x["id"] == "new-1")["attributes"]
    person.update(combo=True, name="Nikola Vu\u010devi\u0107")
    pp_slate.save_stream(tmp_path / pp_slate.FILE, chunks(doc), NOW)
    row = read(tmp_path, "nba")["books"][0]["rows"][0]
    assert row[5:9] == ["GSW", "SAS", "G", "points"] and row[14] == 0
    person.update(name="A One + B Two")
    pp_slate.save_stream(tmp_path / "two.json", chunks(doc), NOW)
    assert names.key("Nikola Vu\u010devi\u0107") == names.key("Nikola Vucevic")


# --------------------------------------------------------------------------- NFL: Underdog leaves Jr. / Sr. / II / III off
def _row(name="Marvin Harrison", club="HOU", role="WR", stat="rec_yds"):
    return listed.make_row("k", NOW + 5000, "e", "p", name, club, "PHI", role, stat, "Rec Yards", "q1", 5.5, True, True)


def test_a_roster_suffix_does_not_hide_the_player(monkeypatch):
    roster = (("HOU", "marvin harrison jr.", "offense:WR", "77"),)
    assert listed_defense.confirms_move(_row(), "HOU", "77", roster)
    assert listed_research._verified_receiver(_row(), "HOU", "77", roster)
    for bad in (_row(role="TE"), _row(name="Marvin Harris"), _row(name="Marvin Harrison III")):
        assert not listed_defense.confirms_move(bad, "HOU", "77", roster)
        assert not listed_research._verified_receiver(bad, "HOU", "77", roster)
    assert not listed_defense.confirms_move(_row(), "HOU", "78", roster) and not listed_defense.confirms_move(_row(), "ARI", "77", roster)
    twin = roster + (("HOU", "marvin harrison", "offense:WR", "78"),)
    assert not listed_research._verified_receiver(_row(), "HOU", "77", twin)
    monkeypatch.setenv("SPORTS_NFL_SUFFIX_1223", "0")
    assert not listed_defense.confirms_move(_row(), "HOU", "77", roster)
    assert not listed_research._verified_receiver(_row(), "HOU", "77", roster)


# ------------------------------------------------------------------------------------------------------- college football
AT = "2026-12-23T16:00:00Z"


def _cfb(name="Dierre Hill Jr.", **player):
    start = "2026-12-24T20:00:00Z"
    offer = {"sport": "cfb", "platform": "underdog", "player": "Dierre Hill", "role": "RB", "team": "ORE", "opponent": "HOU",
             "teams": ["HOU", "ORE"], "start": start, "event_id": "cfb:underdog:1", "player_id": "cfb:underdog:x"}
    game = {"sport": "cfb", "id": "cfb:espn:1", "source": "espn", "start": start, "observed_at": AT, "status": "scheduled",
            "teams": [{"id": "2483", "aliases": ["ORE", "Oregon Ducks"]}, {"id": "248", "aliases": ["HOU", "Houston Cougars"]}]}
    person = dict({"id": "cfb:espn:5000001", "sport": "cfb", "name": name, "team_id": "2483", "role": "RB", "observed_at": AT}, **player)
    return offer, game, person


@pytest.mark.parametrize("name", ["Dierre Hill Jr.", "Dierre Hill Sr.", "Dierre Hill II", "Dierre Hill III", "Dierre Hill IV"])
def test_college_player_without_his_suffix_is_found(name):
    o, e, p = _cfb(name)
    for memo in (None, {}):
        got = identity.resolve(o, [e], [p], now=AT, memo=memo)
        assert got["resolved"] and got["player_id"] == p["id"]


def test_a_college_namesake_stays_unmatched(monkeypatch):
    o, e, p = _cfb()
    find = lambda *people, **kw: identity.resolve(dict(o, **kw), [e], list(people), now=AT)          # noqa: E731
    other = dict(p, id="cfb:espn:5000002")
    assert find(p, dict(other, name="Dierre Hill"))["reason"] == "ambiguous_identity"
    assert find(p, dict(other, name="Dierre Hill III"))["reason"] == "ambiguous_identity"
    for people, change in ((dict(p, role="WR"), {}), (dict(p, role=None), {}), (dict(p, team_id="248"), {}), (dict(p, name="Dierre Hill VI"), {}),
                           (dict(p, name="Marcus Hill Jr."), {}), (p, {"platform": "prizepicks"}), (p, {"start": "2026-12-25T20:00:00Z"})):
        assert not find(people, **change)["resolved"]
    monkeypatch.setenv("SPORTS_CFB_SUFFIX_1223", "0")
    assert not find(p)["resolved"]
    before = deepcopy(p)
    find(p)
    assert p == before
