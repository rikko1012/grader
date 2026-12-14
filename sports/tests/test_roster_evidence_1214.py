"""Real feed spellings, with provider, time, team, position and collision controls."""

import pytest

from sports.new_sports import identity as ix


AT = "2026-12-14T22:14:00Z"
START = "2026-12-15T03:00:00Z"
CENTRE_ID = "nhl:underdog:d27de586-24cd-4090-981f-9127338e3b5b"


def case(sport, home, other, provider_name, role, official_id, official_name, book_id):
    source = "nhl" if sport == "nhl" else "espn"
    own_id, own_abbr, own_book = home
    opp_id, opp_abbr, opp_book = other
    offer = dict(
        sport=sport,
        platform="underdog",
        player_id=book_id,
        player=provider_name,
        event_id="game",
        team=own_book,
        opponent=opp_book,
        teams=[own_book, opp_book],
        start=START,
        role=role,
    )
    event = dict(
        sport=sport,
        source=source,
        id=f"{sport}:{source}:123",
        start=START,
        status="scheduled",
        observed_at=AT,
        teams=[dict(id=own_id, aliases=[own_abbr]), dict(id=opp_id, aliases=[opp_abbr])],
    )
    player = dict(
        id=f"{sport}:{source}:{official_id}",
        team_id=own_id,
        sport=sport,
        name=official_name,
        observed_at=AT,
        role=role,
    )
    return offer, event, player


@pytest.mark.parametrize("indexed", [True, False])
@pytest.mark.parametrize(
    "item",
    [
        (
            "cbb",
            ("152", "NCSU", "NCST"),
            ("153", "UNC", "UNC"),
            "Paul McNeil",
            "G",
            4873151,
            "Paul McNeil Jr.",
            "mc",
        ),
        (
            "cbb",
            ("204", "ORST", "ORST"),
            ("9", "ASU", "ASU"),
            "Josiah Lake",
            "G",
            5175011,
            "Josiah Lake II",
            "lake",
        ),
        (
            "cfb",
            ("2132", "CIN", "CIN"),
            ("333", "ALA", "BAMA"),
            "JC French",
            "QB",
            4685345,
            "JC French IV",
            "french",
        ),
    ],
)
def test_specific_roster_spellings(indexed, item):
    offer, event, player = case(*item)
    if item[0] == "cfb":
        offer.update(opponent_name="Alabama Crimson Tide")
        event["teams"][1]["aliases"].append("Alabama Crimson Tide")

    def pick(members, events=None):
        return ix.resolve(offer, events or [event], members, now=AT, memo={} if indexed else None)

    assert pick([player])["player_id"] == player["id"]
    assert not pick([dict(player, id=player["id"] + "9")])["resolved"]
    assert not pick([dict(player, name=player["name"] + " Jr.")])["resolved"]
    assert not pick([dict(player, observed_at="2026-12-14T16:13:59Z")])["resolved"]
    assert not pick([player], [dict(event, start="2026-12-15T04:30:00Z")])["resolved"]
    collision = dict(player, id=player["id"] + "9", name=offer["player"])
    assert pick([player, collision])["reason"] == "ambiguous_identity"


def test_wolfpack_both_directions_espn_only():
    offer, event, player = case(
        "cbb", ("153", "UNC", "UNC"), ("152", "NCSU", "NCST"), "Matt Able", "G", 5196877, "Matt Able", "able"
    )
    assert ix.resolve(offer, [event], [player], now=AT)["opponent_id"] == "152"
    team = event["teams"][1]
    for e, t in [
        (dict(event, source="other"), team),
        (dict(event, sport="cfb"), team),
        (event, dict(team, id="other")),
        (event, dict(team, aliases=["NC"])),
    ]:
        assert "ncst" not in ix.team_keys(e, t)


@pytest.mark.parametrize("indexed", [True, False])
def test_vancouver_identical_names_are_distinct(indexed):
    offer, event, c = case(
        "nhl",
        (23, "VAN", "VAN"),
        (28, "SJS", "SJ"),
        "Elias Pettersson",
        "C",
        8480012,
        "Elias Pettersson",
        CENTRE_ID,
    )
    event["teams"][1]["aliases"].append("SJ")
    d = dict(c, role="D", id="nhl:nhl:8483678")
    players, events = [d, c], [event]
    memo = {} if indexed else None

    def pick(members, **kw):
        return ix.resolve(dict(offer, **kw), events, members, now=AT, memo=memo)

    result = pick(players)
    assert result["player_id"] == c["id"]
    assert result["role"] == "C"
    assert pick(players, stat="goals") == result
    for edit in (
        dict(role="D"),
        dict(role=""),
        dict(role=None),
        dict(role="F"),
        dict(player_id="other"),
        dict(platform="prizepicks"),
        dict(player="E. Pettersson"),
        dict(team="TOR"),
    ):
        assert not pick(players, **edit)["resolved"]
    assert not pick([d])["resolved"]
    assert not pick([c], role="D")["resolved"]
    assert not pick([dict(c, role="D"), d])["resolved"]
    assert not pick([c, d, dict(c, id="nhl:nhl:123")])["resolved"]
    assert not pick([d, dict(c, observed_at="2026-12-14T16:00:00Z")])["resolved"]
    assert pick([c])["player_id"] == c["id"]
