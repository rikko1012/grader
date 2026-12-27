"""Roster aliases may be reused in one NHL worker pass, never an offer's private spelling."""
from itertools import permutations

from sports.new_sports import identity

AT = "2026-12-15T08:07:14+00:00"
START = "2026-12-16T00:00:00+00:00"
EVENT = dict(sport="nhl", source="nhl", id="nhl:nhl:2026020540", start=START, observed_at=AT,
             status="scheduled", teams=[dict(id=14, aliases=["TBL", "Lightning"]),
                                        dict(id=5, aliases=["PIT", "Penguins"])])
VIEL = dict(sport="nhl", id="nhl:nhl:8479705", name="Jeffrey Viel", role="L", team_id=14, observed_at=AT)
PP = dict(sport="nhl", platform="prizepicks", player="Jeff Viel", player_id="nhl:prizepicks:348301",
          event_id="nhl:prizepicks:204520", team="TB", opponent="PIT", role="F", teams=["TB", "PIT"],
          match="TB @ PIT", team_name="Lightning", opponent_name="Pittsburgh Penguins", start=START)
UD = dict(PP, platform="underdog", player_id="nhl:underdog:d1023827-0aa8-4727-9b39-ab65a78c0169",
          event_id="nhl:underdog:201666", team_name="Tampa Bay Lightning", role="LW")


def test_offer_specific_names_never_enter_roster_aliases():
    events, players = [EVENT], [VIEL]
    for valid in (PP, UD):
        wrong = dict(valid, player_id=valid["player_id"] + "9")
        official = dict(wrong, player="Jeffrey Viel")
        for order in permutations((valid, wrong, official)):
            memo = {}
            for offer in order:
                proof = identity.resolve(offer, events, players, now=AT, memo=memo)
                assert proof == identity.resolve(offer, events, players, now=AT)
                assert proof["resolved"] is (offer is not wrong)


def test_duplicate_roster_rows_and_alias_collisions_keep_their_own_evidence():
    # A row-level alias must not be lost to another row with the same player ID.
    alternate = dict(VIEL, aliases=["J. Víel"])
    namesake = dict(VIEL, id="nhl:nhl:1111111", name="Another Player", aliases=["J. Viel"])
    offer = dict(PP, player="J VIEL", player_id="nhl:prizepicks:999")
    for roster in ((VIEL, alternate), (VIEL, alternate, namesake)):
        for players in permutations(roster):
            events, memo = [EVENT], {}
            identity.resolve(PP, events, players, now=AT, memo=memo)
            proof = identity.resolve(offer, events, players, now=AT, memo=memo)
            assert proof == identity.resolve(offer, events, players, now=AT)
            if len(roster) == 3:
                assert proof["reason"] == "ambiguous_identity"
            else:
                assert proof["player_id"] == VIEL["id"]


def test_alias_work_is_lazy_bounded_and_scoped_to_one_roster(monkeypatch):
    called = []
    original = identity.player_keys

    def counted(player, *, espn):
        called.append(player["id"])
        return original(player, espn=espn)

    monkeypatch.setattr(identity, "player_keys", counted)
    events, memo = [EVENT], {}
    players = [VIEL, dict(VIEL, id="nhl:nhl:2222222", team_id=5)]
    for offer in (PP, UD, dict(UD, player="Jeffrey Viel")):
        assert identity.resolve(offer, events, players, now=AT, memo=memo)["resolved"]
    assert called == [VIEL["id"]]
    assert not identity.resolve(PP, events, players, now="2026-12-15T14:07:15+00:00", memo=memo)["resolved"]
    new_roster = [dict(VIEL, name="Different Player")]
    assert not identity.resolve(PP, events, new_roster, now=AT, memo=memo)["resolved"]
    assert called == [VIEL["id"], VIEL["id"]]


def test_devils_match_proof_must_still_be_checked_for_each_market():
    event = dict(EVENT, teams=[dict(id=3, aliases=["NYR", "Rangers"]), dict(id=1, aliases=["NJD", "Devils"])])
    player = dict(VIEL, id="nhl:nhl:8479323", team_id=3, name="Adam Fox")
    offer = dict(UD, player="Adam Fox", player_id="nhl:underdog:702d1f8f-8236-4ae5-bcfb-c4aeb07992e9",
                 team="NYR", opponent="NJ", teams=["NYR", "NJ"], team_name="New York Rangers",
                 opponent_name="New Jersey Devils", match="NYR @ NJ")
    events, players, memo = [event], [player], {}
    assert identity.resolve(offer, events, players, now=AT, memo=memo)["resolved"]
    for wrong in (dict(offer, match="NJ @ NYR"), dict(offer, opponent_name="Other Devils")):
        assert not identity.resolve(wrong, events, players, now=AT, memo=memo)["resolved"]
