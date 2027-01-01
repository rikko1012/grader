"""Only linked ordinary Underdog scorers qualify a middle board for page reuse."""
import pytest

from sports.new_sports import member_research as mr


def board(size=400, skaters=24, games=2):
    offer = dict(sport="nhl", platform="underdog", stat="first_goal_scorer", scope="full_game", variant="standard")
    rows = [dict(offer=dict(offer, offer_id=str(i)),
                 link=dict(player_id=f"nhl:nhl:{100+i}", event_id=f"nhl:nhl:{900+i%games}"))
            for i in range(skaters)]
    return rows + [dict(offer=dict(offer, stat="goals"), forecast={}) for _ in range(size - skaters)]


def test_only_middle_boards_with_distinct_skaters_and_games_qualify():
    assert mr._scorer_batch(board(400)) and mr._scorer_batch(board(999))
    assert not mr._scorer_batch(board(399)) and not mr._scorer_batch(board(1000))
    assert not mr._scorer_batch(board(skaters=23))
    one_game = board(skaters=104, games=1)
    one_game[-1]["link"] = dict(player_id="nhl:nhl:998", event_id="nhl:nhl:999")
    assert not mr._scorer_batch(one_game)  # A different market cannot supply game two.
    rows = board()
    rows[0]["link"]["player_id"] = rows[1]["link"]["player_id"]
    assert not mr._scorer_batch(rows)  # Distinct offers and games, only 23 players.
    rows = board(820, 104, 5)
    for row in rows[104:312]:
        del row["forecast"]  # 508 joined offers, 312 ordinary history rows.
    for i, row in enumerate(rows[:104]):
        row["link"] = dict(player_id=f"nhl:nhl:{8470000+i}", event_id=f"nhl:nhl:{2026020650+i%5}")
    assert mr._scorer_batch(rows)


@pytest.mark.parametrize("field", ["event_id", "player_id"])
def test_both_official_links_are_required(field):
    rows = board()
    for bad in (None, 123, "", "nhl:underdog:123", "nhl:nhl:", "nhl:nhl:0", "nhl:nhl:12x"):
        rows[0]["link"][field] = bad
        assert not mr._scorer_batch(rows), (field, bad)
    rows[0]["identity"] = rows[0].pop("link")
    rows[0]["identity"][field] = "nhl:nhl:1234567"
    assert not mr._scorer_batch(rows)


def test_a_forecast_ladder_or_unrelated_market_cannot_complete_the_batch():
    rows = board()
    first = rows[0]
    for changes in (dict(forecast={}), dict(price_ladder_only=True),
                    dict(offer=dict(first["offer"], variant="alternate")),
                    dict(offer=dict(first["offer"], platform="prizepicks")),
                    dict(offer=dict(first["offer"], scope="first_period")),
                    dict(offer=dict(first["offer"], stat="goals"))):
        rows[0] = dict(first, **changes)
        assert not mr._scorer_batch(rows)
