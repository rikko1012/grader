"""Cases from the Dec 17 board. The schedule and roster timestamps are fixtures."""
import pytest

from sports.new_sports import identity, settle

AT = "2026-12-17T13:15:00+00:00"
START = "2026-12-18T00:30:00+00:00"


def _fixture(sp, source, provider_event, source_event, order, home, pid, official, name, short):
    # (provider code, source abbreviation, ID, official nickname, full title)
    own, rival = order if not home else order[::-1]
    pair = [t[0] for t in order]
    offer = dict(sport=sp, platform="underdog", player_id=f"{sp}:underdog:{pid}",
                 event_id=f"{sp}:underdog:{provider_event}", player=short, team=own[0], opponent=rival[0],
                 team_name=own[4], opponent_name=rival[4], match=" @ ".join(pair),
                 teams=pair, start=START, stat="goals" if sp == "nhl" else "rush_att", scope="full_game")
    teams = [dict(id=t[2], aliases=[t[1], t[3]] + ([] if sp == "nhl" else [t[4]])) for t in order]
    event = dict(sport=sp, source=source, id=f"{sp}:{source}:{source_event}", status="scheduled",
                 start=START, observed_at=AT, teams=teams if sp == "nhl" else teams[::-1])
    player = dict(sport=sp, team_id=own[2], name=name, id=f"{sp}:{source}:{official}", observed_at=AT)
    return offer, event, player


def _hockey(home):
    teams = [("TOR", "TOR", 10, "Maple Leafs", "Toronto Maple Leafs"),
             ("NJ", "NJD", 1, "Devils", "New Jersey Devils")]
    pid, official, name = (("b8be8ab3-0b3e-4f37-9d8d-683a4cbbd1cc", 8479407, "Jesper Bratt") if home else
                           ("c452c682-6ed8-4bd3-b51a-b0cefe8bcb59", 8479318, "Auston Matthews"))
    return _fixture("nhl", "nhl", 201691, 2026020553, teams, home, pid, official, name, name)


@pytest.mark.parametrize("home", [False, True])
def test_underdog_devils_nickname_only_schedule(home):
    o, e, p = _hockey(home)
    for memo in (None, {}):
        proof = identity.resolve(o, [e], [p], now=AT, memo=memo)
        assert proof["resolved"] and proof["player_id"] == p["id"]
        assert settle.identity_problem(o, proof, at=AT) is None


@pytest.mark.parametrize("case", ["wrong_id", "nickname", "wrong_name", "reversed", "no_label", "collision"])
def test_wrong_toronto_assignment_stays_unresolved(case):
    o, e, p = _hockey(True)
    events = [e]
    if case == "wrong_id":
        e["teams"][0]["id"] = 91
    elif case == "nickname":
        e["teams"][0]["aliases"][1] = "Other"
    elif case == "wrong_name":
        o["opponent_name"] = "Toronto Marlies"
    elif case == "reversed":
        e["teams"].reverse()
    elif case == "no_label":
        o.pop("opponent_name")
    else:
        events.append(dict(e, id="nhl:nhl:99999", teams=[dict(id=97, aliases=["Toronto Maple Leafs"]),
                                                          dict(id=95, aliases=["OTHER"])]))
    assert not identity.resolve(o, events, [p], now=AT)["resolved"]


@pytest.mark.parametrize("code,short,tid,nickname,full", [
    ("LAK", "LA", 26, "Kings", "Los Angeles Kings"),
    ("SJS", "SJ", 28, "Sharks", "San Jose Sharks"),
    ("TBL", "TB", 14, "Lightning", "Tampa Bay Lightning"),
])
def test_verified_nhl_short_forms_require_correct_pair(code, short, tid, nickname, full):
    from sports.new_sports.entities import team
    o, e, p = _hockey(True)
    o.update(teams=[short, "NJ"], opponent=short, opponent_name=full, match=f"{short} @ NJ")
    e["teams"][0] = team("nhl", "nhl", {"abbrev": code, "id": tid, "commonName": {"default": nickname}})
    assert identity.resolve(o, [e], [p], now=AT)["resolved"]
    assert not identity.resolve(dict(o, opponent_name="Other Club"), [e], [p], now=AT)["resolved"]
    e["teams"][0]["id"] = 90
    assert not identity.resolve(o, [e], [p], now=AT)["resolved"]


@pytest.mark.parametrize("platform,home", [("underdog", True), ("underdog", False), ("prizepicks", False)])
def test_verified_spelling_survives_opponent_change(platform, home):
    if home:
        teams = [("STL", "STL", 19, "Blues", "St. Louis Blues"),
                 ("BOS", "BOS", 6, "Bruins", "Boston Bruins")]
        values = (201690, 2026020551, "121de35d-d4f0-4ca1-a801-8bed7807c99d", 8478840,
                  "Will Borgen", "William Borgen")
    else:
        teams = [("SEA", "SEA", 55, "Kraken", "Seattle Kraken"),
                 ("CBJ", "CBJ", 29, "Blue Jackets", "Columbus Blue Jackets")]
        values = (201688, 2026020556, "5ed314a1-da46-48ba-af0c-f2e7b3b65cb6", 8477919,
                  "Frederick Gaudreau", "Freddy Gaudreau")
    game, event, pid, official, name, short = values
    o, e, p = _fixture("nhl", "nhl", game, event, teams, home, pid, official, name, short)
    o["role"] = p["role"] = "D" if home else "C"
    if platform == "prizepicks":
        o.update(platform=platform, event_id="nhl:prizepicks:205015",
                 player_id="nhl:prizepicks:268019", team_name="Kraken", role="F")
    proof = identity.resolve(o, [e], [p], now=AT)
    assert proof["resolved"] and proof["player_id"] == p["id"]
    assert settle.identity_problem(o, proof, at=AT) is None
    assert not identity.resolve(dict(o, player_id=o["player_id"]+"1"), [e], [p], now=AT)["resolved"]
    assert not identity.resolve(dict(o, opponent_name="Other"), [e], [p], now=AT)["resolved"]
    e["teams"][0 if home else 1]["id"] = 999
    assert not identity.resolve(o, [e], [p], now=AT)["resolved"]


@pytest.mark.parametrize("washington", [False, True])
def test_cfb_verified_junior_only_in_own_roster(washington):
    if washington:
        order = [("ASU", "ASU", "9", "Sun Devils", "Arizona State Sun Devils"),
                 ("WASH", "WASH", "264", "Huskies", "Washington Huskies")]
        values = (292674, 401874411, "62716358-f99c-4b71-ae3c-3a2e3fc01f6f", 5079653, "Demond Williams")
    else:
        order = [("WMU", "WMU", "2711", "Broncos", "Western Michigan Broncos"),
                 ("TXST", "TXST", "326", "Bobcats", "Texas State Bobcats")]
        values = (292659, 401874408, "8cf1c420-10d2-4e42-82a6-ac2e704a65f0", 5088888, "Torrance Burgess")
    game, event, pid, official, name = values
    o, e, p = _fixture("cfb", "espn", game, event, order, True, pid, official, name + " Jr.", name)
    proof = identity.resolve(o, [e], [p], now=AT)
    assert proof["resolved"] and proof["player_id"] == p["id"]
    assert settle.identity_problem(o, proof, at=AT) is None
    assert not identity.resolve(o, [e], [dict(p, id="cfb:espn:111")], now=AT)["resolved"]
    assert not identity.resolve(o, [e], [dict(p, name=name + " III")], now=AT)["resolved"]
    assert not identity.resolve(o, [e], [dict(p, team_id=order[0][2])], now=AT)["resolved"]
    assert not identity.resolve(o, [e], [p, dict(p, id="cfb:espn:111", name=name)], now=AT)["resolved"]
