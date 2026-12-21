"""Exercise the real new-sports serializer, including events with only a partial provider link."""
import pytest

import quote_identity
import workspace_newsports
from tests.test_novig_coverage import NOW, START

T = quote_identity._timestamp(NOW)
K = quote_identity._timestamp(START)
CASES = [
    ("cbb", "espn", "points", "full_game"),
    ("cfb", "espn", "pass_yds", "full_game"),
    ("wnba", "espn", "points", "full_game"),
    ("nhl", "nhl", "shots_on_goal", "full_game"),
    ("mlb", "mlb", "hits", "full_game"),
    ("cod", "breakingpoint", "kills", "map1"),
    ("valorant", "vlr", "kills", "maps1_2"),
]


def _anchor(sport, platform, stat, scope, link):
    provider = f"{sport}:{platform}:"
    offer = dict(sport=sport, platform=platform, player_id=provider+"2", event_id=provider+"1",
                 player="Example Player", team="AAA", opponent="BBB", teams=["AAA", "BBB"], stat=stat,
                 sides={"over": {}, "under": {}}, scope=scope, line=4.5, observed_at=NOW, revision="r1", start=START)
    bare = dict(offer=offer, no_forecast="no_forecast", row_id="x1", link=link)
    return workspace_newsports._bare_record(bare, sport), offer


@pytest.mark.parametrize(("sport", "source", "stat", "scope"), CASES)
@pytest.mark.parametrize("platform", ["prizepicks", "underdog"])
def test_canonical_game_does_not_prove_a_provider_player_id(sport, source, stat, scope, platform):
    eid, pid = f"{sport}:{source}:11", f"{sport}:{source}:22"
    exact = _anchor(sport, platform, stat, scope, dict(event_id=eid, player_id=pid))
    partial = _anchor(sport, platform, stat, scope, dict(event_id=eid))
    assert partial[0]["event"]["id_kind"] == "canonical"
    assert partial[0]["player"]["id"].startswith(f"{sport}:{platform}:")
    q = dict(teams=["AAA", "BBB"], start=K, player="Example Player", stat=stat, period=scope)
    def find(*anchors):
        return quote_identity.Fixtures(sport, anchors, T).find(q)
    assert find(exact)[0]["player"]["id"] == pid
    assert find(partial) is None
    assert find(exact, partial)[0]["player"]["id"] == pid
    assert find(partial, exact)[0]["player"]["id"] == pid
    assert find(_anchor(sport, platform, stat, scope, dict(player_id=pid))) is None
