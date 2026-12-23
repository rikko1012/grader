"""Actual tennis feed → canonical tour IDs → member board → single-player comparison.
Synthetic names only. Keep these parsers in the test so synthetic tennis: IDs never mask a broken join.
"""
import json
from copy import deepcopy

import pytest

import novig_quotes
import supplemental_quotes
import workspace_expansion
from sports import expansion, expansion_history, expansion_offers
from tests.test_novig_coverage import NOW, START, case

T = novig_quotes.nv.timestamp(NOW).timestamp()
PLAYER, RIVAL = "Alex Example", "Jamie Sample"


def _source(platform, tour):
    if platform == "underdog":
        game = dict(id="99", scheduled_at=START, status="scheduled", sport_group_name=tour.upper() + " Open",
                    home_player_id="1", away_player_id="2", title=PLAYER + " vs " + RIVAL)
        players = [dict(id=str(i), first_name=name.split()[0], last_name=name.split()[1], sport_id="TENNIS")
                   for i, name in enumerate((PLAYER, RIVAL), 1)]
        ou = dict(category="player_prop", appearance_stat=dict(appearance_id="77", stat="aces", display_stat="Aces"))
        options = [dict(choice=choice, status="active") for choice in ("higher", "lower")]
        lines = [dict(id="88", status="active", stat_value="4.5", line_type="standard", over_under=ou, options=options)]
        body = dict(players=players, appearances=[dict(id="77", player_id="1", match_id="99")],
                    solo_games=[game], over_under_lines=lines)
        offer, = expansion_offers.underdog(body, NOW)
    else:
        # The tennis game carries full names in its two abbreviation fields.
        teams = {"home": {"abbreviation": PLAYER}, "away": {"abbreviation": RIVAL}}
        included = [
            dict(type="game", id="99", attributes=dict(metadata=dict(game_info=dict(teams=teams)))),
            dict(type="new_player", id="1", attributes=dict(league="TENNIS", display_name=PLAYER, team=PLAYER)),
            dict(type="duration", id="4", attributes=dict(name="Full")),
        ]
        rel = {item["type"]: {"data": dict(type=item["type"], id=item["id"])} for item in included}
        attrs = dict(description=RIVAL, stat_type="Aces", line_score=4.5, odds_type="standard",
                     status="pre_game", projection_type="Single Stat", start_time=START)
        body = dict(included=included, data=[dict(id="88", attributes=attrs, relationships=rel)])
        offer, = expansion_offers.prizepicks(body, "tennis", NOW)
    return offer


def _anchor(platform, tour):
    offer = _source(platform, tour)
    competitors = [dict(id=str(i), type="athlete", athlete=dict(displayName=name))
                   for i, name in enumerate((PLAYER, RIVAL), 21)]
    slug = "mens-singles" if tour == "atp" else "womens-singles"
    match = dict(id="12", competitors=competitors, startDate=START, type={"slug": slug},
                 status={"type": {"name": "STATUS_SCHEDULED", "state": "pre"}})
    body = dict(events=[dict(id="11", name="Fixture Open", competitions=[match])])
    feed = expansion.parse_scoreboard(body, tour, NOW)
    identity = expansion_history.resolve(offer, feed.matches)
    assert identity == dict(event_id=f"{tour}:espn:{tour}:11:12", player_id=f"{tour}:player:espn:21",
                            competition=tour)
    record = workspace_expansion._record(offer, dict(identity=identity, games=[], scope=offer["scope"]))
    assert record["event"]["id_kind"] == "canonical"
    assert record["event"]["teams"] == ([RIVAL] if platform == "underdog" else [PLAYER, RIVAL])
    assert record["player"]["team"] == ("" if platform == "underdog" else PLAYER)
    return record, offer


def _catalog(tour):
    doc = case()
    event, market = doc["events"]["items"][0], doc["markets"]["items"][0]
    event.update(sport="TENNIS", league=tour.upper(), description=f"{PLAYER} vs {RIVAL}")
    market.update(marketType="PLAYER_ACES", description=f"{PLAYER} 5.5 PLAYER_ACES")
    market["outcomes"][0]["bid"]["price"] = "0.415"
    market["outcomes"][1]["bid"]["price"] = "0.570"
    return novig_quotes.parse("tennis", [event], [market], T-1, T)


@pytest.mark.parametrize("tour", ["atp", "wta"])
@pytest.mark.parametrize("platform", ["prizepicks", "underdog"])
def test_tour_quote_reaches_the_actual_member_wire_without_changing_the_card(tour, platform, monkeypatch):
    monkeypatch.setenv("SCOUT_BOOK_NOVIG", "1")
    monkeypatch.setenv("SCOUT_PRICE_COMPARISON", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    record, offer = _anchor(platform, tour)
    data = _catalog(tour)
    monkeypatch.setattr(novig_quotes, "SLOTS", {"tennis": {"data": data}})
    monkeypatch.setattr(supplemental_quotes, "CACHE", {})
    monkeypatch.setattr(supplemental_quotes, "_STATUS", {})
    monkeypatch.setattr(supplemental_quotes, "_other", lambda *_: ())
    body = json.dumps({"sport": "tennis", "records": [record]}, separators=(",", ":")).encode()
    snap = {"body": body, "at": T, "index": {(platform, record["offer"]["offer_id"]): {"rec": record, "offer": offer}}}
    result = json.loads(supplemental_quotes.attach("tennis", snap, body, lambda: T))
    assert result["records"] == json.loads(body)["records"]
    assert len(result.get("novig_rows", [])) == 1
    q = result["novig_rows"][0]
    assert q["player"]["team"] == record["player"]["team"]
    assert q["player"]["opponent"] == RIVAL and q["player"]["id"] == record["player"]["id"]
    assert q["event"]["id"] == record["event"]["id"] and q["event"]["competition"] == tour
    assert q["market"]["stat"] == "aces" and q["market"]["period"] == "full_game"
    assert q["comparison_only"] and not q["slip_ok"] and q["scout"]["grade"] is None
    assert q["offer"]["line"] == 5.5 and q["offer"]["over"]["ask"] == pytest.approx(.585)
    assert supplemental_quotes.attach("tennis", snap, body, lambda: T-1+novig_quotes.TTL) is body


@pytest.mark.parametrize("tour", ["atp", "wta"])
def test_both_apps_are_one_singles_fixture_and_no_cross_tour_or_doubles_join(tour, monkeypatch):
    monkeypatch.setenv("SCOUT_BOOK_NOVIG", "1")
    monkeypatch.setenv("SCOUT_PRICE_COMPARISON", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    anchors = [_anchor(p, tour) for p in ("prizepicks", "underdog")]
    quote, = novig_quotes.offers("tennis", T, _catalog(tour))
    def build(rows, price):
        return supplemental_quotes.build("tennis", rows, [price], T)[0]
    assert len(build(anchors, quote)) == 1
    opposite = "atp" if tour == "wta" else "wta"
    wrong_tour, = novig_quotes.offers("tennis", T, _catalog(opposite))
    assert not build(anchors, wrong_tour)
    for bad in [dict(teams=[PLAYER, "Other Rival"]), dict(teams=[PLAYER, RIVAL + " / Other Person"]),
                dict(player="A. Example"), dict(period="set1"), dict(stat="games_won"), dict(start=quote["start"]+301)]:
        assert not build(anchors, dict(quote, **bad))
    for key, val in [("id", opposite + ":player:espn:21"), ("opponent", ""), ("opponent", RIVAL + " / Other Person")]:
        record, raw = deepcopy(anchors[1])
        record["player"][key] = val
        if key == "id":
            record["player"]["key"] = val
        assert not build([(record, raw)], quote)
