"""Proof for the first-reception market when two teams have different players of the same name."""
import time

import pytest

from sports import listed_research as research
from sports.tests.test_receiving_namesakes_1215 import (
    LINEBACKER, NOW, RECEIVER, ROSTER, games, identity, offer,
)


def first():
    return offer("first_reception_yds", "Yards on 1st Rec")


def test_first_reception_needs_both_proofs(games):
    r = first()
    assert identity(games, r) == RECEIVER
    # The old surname collision can now be resolved. Ordinary final boxes
    # alone still cannot supply a first catch.
    assert not research.compute(games, "nfl", [r], NOW, time.monotonic() + 2, rosters=ROSTER)


@pytest.mark.parametrize("column,value", [
    (4, "Jefferson"), (5, "CLE"), (7, "LB"), (8, "first_pass_yds"),
    (9, "First Rush"), (10, "q1"), (10, "first_half"), (14, 1),
])
def test_inexact_reception_or_club_rejected(games, column, value):
    r = first()
    r[column] = value
    assert not identity(games, r)


@pytest.mark.parametrize("roster", [
    (), (("MIN", "justin jefferson", "offense:WR", LINEBACKER),),
    (("MIN", "justin jefferson", "offense:TE", RECEIVER),),
    ROSTER + (("MIN", "justin jefferson", "offense:WR", LINEBACKER),),
    ROSTER + (("CLE", "justin jefferson", "offense:WR", RECEIVER),),
])
def test_current_roster_must_confirm_exact_identity(games, roster):
    assert not identity(games, first(), roster)


def test_rollback_and_same_club_collision(games, monkeypatch):
    monkeypatch.setenv("SPORTS_NFL_RECEIVER_HISTORY", "0")
    assert not identity(games, first())
    monkeypatch.setenv("SPORTS_NFL_RECEIVER_HISTORY", "1")
    games.execute("UPDATE sports_game_games SET away_abbr='MIN' WHERE event_id='2'")
    assert not identity(games, first())
