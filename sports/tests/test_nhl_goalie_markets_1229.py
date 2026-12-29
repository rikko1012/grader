"""Offline NHL full game goalie contracts. Synthetic quote IDs, dated public market terms."""
from copy import deepcopy

import pytest

from sports.new_sports import identity, offers, settle, underdog
from sports.tests.test_new_sports_settle_1211 import nhl_rows, offer, proof

AT, START = "2026-12-29T19:19:41+00:00", "2026-12-30T00:00:00+00:00"
SWITCH = "SPORTS_NHL_GOALIES_1229"
G = "8f9a16bc-b136-4198-86e9-d3bed6706df6"
GOALIE = {"saves": ("Saves", "89b66432-4568-42c6-a228-52d61157ab1f"),
          "goals_against": ("Goals Against", "7df861d9-a848-4887-9a99-20378b3eb520")}


def ud():
    player = dict(id="10000000-0000-0000-0000-000000000001", first_name="Alex", last_name="Example",
                  sport_id="NHL", team_id="a", position_name="G", position_display_name="Goalie", position_id=G)
    app = dict(id="a1", type="Player", team_id="a", match_id=99, match_type="Game", player_id=player["id"], position_id=G)
    game = dict(id=99, type="Game", sport_id="NHL", away_team_id="a", home_team_id="b",
                abbreviated_title="AAA @ BBB", full_team_names_title="AAA @ BBB", scheduled_at=START, status="scheduled")
    lines = []
    for k, (label, stat_id) in GOALIE.items():
        stat = dict(stat=k, pickem_stat_id=stat_id, display_stat=label, graded_by="high_score",
                    match_type="Game", match_id=99, appearance_id="a1")
        options = [dict(id=k+side, choice=side, status="active", payout_multiplier=1, over_under_line_id=k)
                   for side in ("higher", "lower")]
        lines.append(dict(id=k, over_under_id="line-"+k, stat_value="22.5" if k=="saves" else "2.5",
                          status="active", line_type="balanced", live_event=False, options=options,
                          over_under=dict(id="line-"+k, appearance_stat=stat, category="player_prop")))
    return dict(players=[player], appearances=[app], games=[game], over_under_lines=lines)


def pp(status="created"):
    a = dict(stat_type="Goals Allowed", stat_display_name="Goals Allowed", game_id="NHL_game_909",
             start_time=START, league_ppid="NHL", event_type="team", projection_type="Single Stat",
             odds_type="standard", allowed_wager_types="under_or_over", line_score=2.5, status="pre_game",
             description="BBB", group_key="801-59-NHL_game_909-11-false", is_live=False, in_game=False, is_promo=False)
    ids = dict(league="8", duration="11", stat_type="59", projection_type="2", new_player="801", game="909")
    rel = {k: {"data": {"type": k, "id": v}} for k, v in ids.items()}
    team = {"away":{"abbreviation":"AAA"}, "home":{"abbreviation":"BBB"}}
    attrs = dict(league=dict(name="NHL"), duration=dict(name="Full"), stat_type=dict(name=a["stat_type"]),
                 projection_type=dict(name="Single Stat"),
                 new_player=dict(name="Alex Example", display_name="Alex Example", combo=False, ppid="NHL_player_801",
                                 position="G", league="NHL", league_id=8, team="AAA", team_name="AAA"),
                 game=dict(start_time=START, status=status, is_live=False, external_game_id=a["game_id"],
                           metadata=dict(league_name="NHL", status=status, game_id=a["game_id"], game_info=dict(teams=team))))
    inc = [dict(type=k, id=v, attributes=attrs[k]) for k,v in ids.items()]
    inc[4]["relationships"] = {"league": deepcopy(rel["league"])}
    return dict(data=[dict(id="811", type="projection", relationships=rel, attributes=a)], included=inc)


def test_exact_goalie_contracts_withdrawal_and_rollback(monkeypatch):
    monkeypatch.setenv(SWITCH, "1")
    body = ud()
    for parse, data, expected in ((underdog.parse, body, ["saves", "goals_allowed"]),
                                  (offers.prizepicks, pp(), ["goals_allowed"]),
                                  (offers.prizepicks, pp("scheduled"), ["goals_allowed"])):
        result = parse(data, "nhl", AT)
        assert [o["stat"] for o in result["offers"]] == expected
        assert all(o["role"] == "G" and o["scope"] == "full_game" and set(o["sides"]) == {"over","under"}
                   and o["variant"] == "standard" for o in result["offers"])
        diag = result["market_audit"]
        assert diag["price_ids_checked"] and not diag["price_ids_missing"] and not diag["price_ids_extra"]
        assert not parse(data, "nhl", START)["offers"]
        with monkeypatch.context() as off:
            off.setenv(SWITCH, "0")
            assert not parse(data, "nhl", AT)["offers"]
            assert offers.period("nhl", "Goalie Saves", "Full") == ("saves", "full_game")


@pytest.mark.parametrize("part,change", [
    ("player", {"position_name":"D"}), ("player", {"position_display_name":"Skater"}),
    ("player", {"team_id":"b"}), ("app", {"position_id":"other"}), ("app", {"type":"Team"}),
    ("game", {"status":"started"}), ("game", {"home_team_id":"a"}), ("game", {"type":"Period"}),
    ("stat", {"stat":"period_1_goals_against"}), ("stat", {"stat":"period_1_saves"}),
    ("stat", {"stat":"fantasy_points"}), ("stat", {"display_stat":"1st Period Saves"}),
    ("stat", {"pickem_stat_id": "79f0c7f6-138a-44c6-851f-51f9a9f76294"}),
    ("stat", {"match_id":900}), ("stat", {"match_type":"Half"}), ("stat", {"graded_by":"other"}),
    ("ou", {"category":"team_prop"}), ("ou", {"prediction_market":True}),
    ("line", {"expires_at":AT}), ("line", {"live_event":True}), ("line", {"line_type":"alternate"}),
    ("line", {"live_event_stat":0}), ("line", {"id":None}), ("option", {"id":None}),
    ("option", {"over_under_line_id":"other"}), ("option", {"status":"inactive"}),
])
def test_underdog_rejects_conflicts_and_non_goalie_terms(part, change):
    body = ud()
    for line in body["over_under_lines"]:
        ou = line["over_under"]
        dict(player=body["players"][0], app=body["appearances"][0], game=body["games"][0],
             stat=ou["appearance_stat"], ou=ou, line=line, option=line["options"][0])[part].update(change)
    result = underdog.parse(body, "nhl", AT)
    assert not result["offers"] and not result.get("research_prices")


@pytest.mark.parametrize("part,change", [
    ("new_player", {"position":"F"}), ("new_player", {"combo":True}), ("new_player", {"team":"CCC"}),
    ("game", {"status":"live"}), ("game", {"is_live":True}), ("game", {"external_game_id":"NHL_game_8"}),
    ("game", {"start_time":AT}), ("meta", {"status":"closed"}), ("duration", {"name":"1P"}),
    ("stat_type", {"name":"Goalie Fantasy Score"}), ("proj", {"stat_type":"Goalie Fantasy Score"}),
    ("proj", {"is_live":True}), ("proj", {"is_promo":True}), ("proj", {"discount":True}),
    ("proj", {"group_key":"801-59-NHL_game_909-11-true"}), ("proj", {"description":"AAA"}),
    ("proj", {"stat_display_name":"1st Period Goals Allowed"}), ("proj", {"event_type":"single"}),
    ("proj", {"start_time":None}), ("proj", {"allowed_wager_types":None}),
    ("proj", {"in_game":True}), ("stat_ref", {"id":"48"}), ("league", {"name":"NHL1P"}),
])
def test_prizepicks_goalie_needs_same_player_game_role_and_market(part, change):
    body = pp("scheduled")
    p = body["data"][0]
    refs = {x["type"]:x["attributes"] for x in body["included"]}
    dict(refs, proj=p["attributes"], meta=refs["game"]["metadata"],
         stat_ref=p["relationships"]["stat_type"]["data"])[part].update(change)
    result = offers.prizepicks(body, "nhl", AT)
    assert not result["offers"] and not result.get("research_prices")


@pytest.mark.parametrize("memo", [None, {}])
def test_goalie_identity_always_checks_current_official_role_even_on_shared_memo(memo):
    events = [dict(sport="nhl", source="nhl", id="nhl:nhl:99", status="scheduled", start=START, observed_at=AT,
                   teams=[dict(id=1, aliases=["AAA"]), dict(id=2, aliases=["BBB"])])]
    rows = underdog.parse(ud(), "nhl", AT)["offers"] + offers.prizepicks(pp(),"nhl",AT)["offers"]
    assert len(rows) == 3
    for role in ("D", "G"):
        roster = [dict(sport="nhl", team_id=1, role=role, id="nhl:nhl:1", name="Alex Example", observed_at=AT)]
        for row in rows:
            # A previous price on a different market must not bypass the role gate.
            identity.resolve(dict(row, stat="points"), events, roster, now=AT, memo=memo)
            result = identity.resolve(row, events, roster, now=AT, memo=memo)
            assert result["resolved"] == (role == "G")
            assert not identity.resolve(dict(row, role="D"), events, roster, now=AT, memo=memo)["resolved"]


@pytest.mark.parametrize("stat", ["saves", "goals_allowed"])
def test_goalie_starter_rules_stay_book_specific(stat):
    _, _, goalie = nhl_rows()
    def settled(book, started):
        context = dict(goalie["context"])
        if started is not None:
            context.update(goalie_started=started, goalie_started_source="NHL goalie/summary.gamesStarted")
        row = dict(goalie, context=context)
        o = offer("nhl", stat, 2.5, row["start"], platform=book)
        return settle.settle(o, proof(row), "over", [row], settled_at="2026-12-11T03:20:00+00:00")
    assert settled("underdog", None)["reason"] == "starter_unknown"
    assert settled("underdog", False)["rule"] == "nhl_goalie_not_started"
    assert settled("underdog", True)["status"] in ("win","loss")
    assert settled("prizepicks", True)["reason"] == "rule_unverified"
