"""College roster normalization is local to one source snapshot and never binds a book alias."""
from itertools import permutations

from sports.new_sports import identity

AT = "2026-12-28T00:00:00Z"
START = "2026-12-29T00:00:00Z"
EVENT = dict(sport="cfb", source="espn", id="cfb:espn:1234", start=START, observed_at=AT,
             status="scheduled", teams=[dict(id="221", aliases=["PITT"]), dict(id="202", aliases=["BBB"])])
PLAYER = dict(sport="cfb", id="cfb:espn:5102556", name="Cataurus Hicks", role="WR", team_id="221", observed_at=AT)
PP = dict(sport="cfb", platform="prizepicks", player="Blue Hicks", player_id="cfb:prizepicks:260541",
          event_id="cfb:prizepicks:11", team="PITT", opponent="BBB", role="WR", teams=["PITT", "BBB"],
          match="PITT @ BBB", start=START)


def test_private_alias_cannot_spread_to_another_offer_or_hide_a_collision():
    wrong = dict(PP, player_id="cfb:prizepicks:260542")
    official = dict(wrong, player=PLAYER["name"])
    other = dict(PLAYER, id="cfb:espn:777", name="Blue Hicks")
    for roster in ([PLAYER], [PLAYER, other], [other, PLAYER]):
        for order in permutations((PP, wrong, official)):
            events, memo = [EVENT], {}
            for o in order:
                got = identity.resolve(o, events, roster, now=AT, memo=memo)
                assert got == identity.resolve(o, events, roster, now=AT)
                if o is PP and len(roster) > 1:
                    assert got["reason"] == "ambiguous_identity"
                if o is wrong and len(roster) == 1:
                    assert not got["resolved"]


def test_only_roster_names_are_shared_and_clock_checks_stay_live(monkeypatch):
    calls = []
    original = identity.player_keys

    def names(player, *, espn):
        calls.append((id(player), espn))
        return original(player, espn=espn)

    monkeypatch.setattr(identity, "player_keys", names)
    alias = dict(PLAYER, aliases=["C. Hicks"])
    players, events, memo = [PLAYER, alias], [EVENT], {}
    for label in ("Blue Hicks", "Cataurus Hicks", "C. Hicks"):
        o = PP if label == "Blue Hicks" else dict(PP, player=label, player_id="cfb:prizepicks:555")
        assert identity.resolve(o, events, players, now=AT, memo=memo)["player_id"] == PLAYER["id"]
    assert calls == [(id(PLAYER), True), (id(alias), True)]
    for when in ("2026-12-28T06:00:01Z", START):
        assert not identity.resolve(PP, events, players, now=when, memo=memo)["resolved"]
    assert not identity.resolve(PP, events, [], now=AT, memo=memo)["resolved"]
    for event in (dict(EVENT, status="live"), dict(EVENT, start=AT), dict(EVENT, source="other")):
        assert not identity.resolve(PP, [event], players, now=AT, memo=memo)["resolved"]


def test_suffix_switch_and_registered_player_exclusions_bind_within_one_pass(monkeypatch):
    events, memo = [EVENT], {}
    offer = dict(PP, player="Example Player", platform="underdog", player_id="cfb:underdog:123",
                 event_id="cfb:underdog:11")
    players = [dict(PLAYER, name="Example Player Jr.")]
    for enabled in ("1", "0", "1"):
        monkeypatch.setenv("SPORTS_CFB_SUFFIX_1223", enabled)
        got = identity.resolve(offer, events, players, now=AT, memo=memo)
        assert got["resolved"] == (enabled == "1")
    for name in identity._CFB_PLAYERS.values():
        wrong = dict(PLAYER, id="cfb:espn:1111", name=name)
        assert not identity.resolve(dict(offer, player=name.rsplit(" ", 1)[0]), events, [wrong],
                                    now=AT, memo=memo)["resolved"]


def test_large_slate_bounds_aliases_and_still_checks_late_candidates():
    players = [dict(PLAYER, id=f"cfb:espn:{i}", name=f"Other {i}") for i in range(1, 550)] + [PLAYER]
    memo = {}
    assert identity.resolve(PP, [EVENT], players, now=AT, memo=memo)["player_id"] == PLAYER["id"]
    assert len(memo[identity._INDEX].person_aliases) <= 512
