"""more-books-1209: Hard Rock Bet in the family / settlement tables (gradecore/book_rules.py) - its own pricing family, the
Odds API relay of it is the same book, rules read from its Ohio house rules. Imports no sports code (sports isolation)."""
from gradecore import book_rules


def test_hard_rock_is_its_own_family_and_its_relay_is_the_same_book():
    fam = book_rules.family_of("hardrockbet")
    assert fam == "hardrockbet" == book_rules.family_of("oddsapi:hardrockbet")
    assert fam not in {book_rules.family_of(b) for b in ("fanduel", "betrivers", "unibet_au", "bovada", "draftkings")}
    assert fam != book_rules.UNLISTED
    # FanDuel + BetRivers + Hard Rock = 3 opinions; Hard Rock and its relay = 1
    assert len(book_rules.families(["fanduel", "betrivers", "hardrockbet"])) == 3
    assert len(book_rules.families(["hardrockbet", "oddsapi:hardrockbet"])) == 1


def test_hard_rock_settlement_was_read_and_matches_the_pickem_rule():
    for sport in ("nfl", "nba"):
        r = book_rules.rule("hardrockbet", sport)
        assert r["dnp"] == "void" and r["overtime"] == "included" and r["push"] == "refund"
        assert r["read_at"] == "2026-12-09" and "hardrock.bet/oh/house-rules" in r["source"]
        assert book_rules.confirmed("hardrockbet", sport)
        assert book_rules.for_pickem("hardrockbet", sport) == (True, 0.0, None)
    # same bet as FanDuel NFL (void / overtime included); a whole-number pair needs both push rules read = refund
    assert book_rules.same_bet("hardrockbet", "fanduel", "nfl")
    assert book_rules.same_bet_at_line("hardrockbet", "betrivers", "nfl", 5.0)
    assert not book_rules.same_bet("hardrockbet", "bovada", "nfl")                 # Bovada: active roster = action
