"""same_bet_at_line: the whole-number push guard for both-sides pairs (2026-11-30). same_bet itself is unchanged."""
from gradecore import book_rules


def test_half_point_line_is_same_bet():
    assert book_rules.same_bet("fanduel", "betrivers", "nba")
    assert book_rules.same_bet_at_line("fanduel", "betrivers", "nba", 20.5)


def test_whole_number_line_needs_both_push_rules_read_as_refund():
    # FanDuel NBA: push not read (None); BetRivers NBA: refund -> same_bet True, but not a pair on 20.0
    assert book_rules.rule("fanduel", "nba")["push"] is None and book_rules.rule("betrivers", "nba")["push"] == "refund"
    assert book_rules.same_bet("fanduel", "betrivers", "nba") is True
    assert book_rules.same_bet_at_line("fanduel", "betrivers", "nba", 20.0) is False
    assert book_rules.same_bet_at_line("fanduel", "betrivers", "nba", 20) is False
    # NFL: both refund -> a pair on a whole number too
    assert book_rules.same_bet_at_line("fanduel", "betrivers", "nfl", 3.0) is True


def test_guard_never_widens_same_bet():
    for a, b, s in (("fanduel", "bovada", "nba"), ("fanduel", "kalshi", "nba"), ("fanduel", "prizepicks", "nba")):
        assert book_rules.same_bet(a, b, s) is False
        assert book_rules.same_bet_at_line(a, b, s, 20.5) is False and book_rules.same_bet_at_line(a, b, s, 20.0) is False
    assert book_rules.same_bet_at_line("fanduel", "betrivers", "nba", None) is False
    assert book_rules.same_bet_at_line("fanduel", "betrivers", "nba", "x") is False
