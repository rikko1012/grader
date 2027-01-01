"""Live 2027-01-01 20:03Z: the PrizePicks hockey pass stopped after 3 s (.47 s of them processor time) with 217 of 1,401 quotes undone."""
import pytest

from sports.tests.test_nhl_pp_spare_1231 import run
from sports.tests.test_nhl_pp_turns_1230 import board, clock, db  # noqa: F401

SWITCH = "SPORTS_NHL_PP_LONG_0101"


def logs(records):
    return {k: r["research_log"] for k, r in records.items() if "research_log" in r}


@pytest.mark.parametrize("flag,least,most", [("0", 2.9, 3.08), ("1", 5.9, 6.08)])
def test_the_turn_is_twice_as_long_and_never_gives_a_different_game(board, monkeypatch, flag, least, most):
    monkeypatch.setenv(SWITCH, flag)
    slow, counts, wall = run(board, monkeypatch, on=False)
    assert least <= wall <= most
    share = len(logs(slow)) / len(board.offers)
    assert 0 < share < .6 if flag == "0" else .6 < share < 1
    fast, _, _ = run(board, monkeypatch, delay=0.)
    assert all(logs(fast)[k] == v for k, v in logs(slow).items())


@pytest.mark.parametrize("options", [{"until": None}, {"until": 7.}, {"seconds": 12.}])
def test_no_longer_turn_without_room(board, monkeypatch, options):
    """Nine seconds stay for the publication and four of the shared window for the other sports."""
    monkeypatch.setenv(SWITCH, "1")
    records, _, wall = run(board, monkeypatch, on=False, **options)
    assert wall <= 3.08 and 0 < len(logs(records)) < len(board.offers)


def test_a_quick_pass_takes_no_longer(board, monkeypatch):
    monkeypatch.setenv(SWITCH, "1")
    records, _, wall = run(board, monkeypatch, delay=.005)
    assert wall < 3 and len(logs(records)) == len(board.offers)
