"""The market transfer should leave the original price unchanged at its own line."""
import grade_every as ge


def test_market_transfer_positive_source_inverse():
    # The same probability should survive a round trip at the offered line.
    for sport, stats in (("nba", ("pr", "pa", "pra", "ra", "points")),
                         ("nfl", ("pass_rush_yds", "rush_rec_yds", "pass_cmp", "longest_reception"))):
        for stat in stats:
            for line in (7., 8.5, 13.5, 14.5, 19.5, 28.5, 60.5, 160.5, 249.5, 321.5):
                for p in (.25, .48, .53, .6, .75, .93):
                    centre = ge._centre(p, line, sport, stat, "")
                    assert abs(ge._over(centre, line, sport, stat, "") - p) < 1e-6


def test_reprice_nearby_half_line_preserves_underlying_centre():
    # One ordinary player and one two-way quote, no push or alternate term.
    read = ge.Read("nba", "pr")
    source = ge._over(14.5, 13.5, "nba", "pr", "")
    lo, at = read._moved({13.5: ge._logit(source)}, 14.5)
    assert at == 13.5
    assert abs(ge._sig(lo) - .50) < 1e-6


def test_market_inverse_legacy_guards():
    for sport, stat, label, line, p in (("nba", "pr", "", 12.5, .46),
                                       ("nfl", "pass_yds", "", -.5, .68),
                                       ("nfl", "rush_yds", "", 0., .63),
                                       ("nhl", "plus_minus", "", .5, .67)):
        expected = line + ge._probit(p) * ge.spread(sport, stat, line, label)
        assert expected == ge._centre(p, line, sport, stat, label)


def test_projections_and_odds_share_one_scale_across_all_sports(monkeypatch):
    examples = {
        "nba": "points", "wnba": "rebounds", "cbb": "pra", "nfl": "rush_yds",
        "cfb": "rush_att", "nhl": "saves", "mlb": "pitch_count", "tennis": "games",
        "soccer": "passes", "cs2": "kills", "valorant": "kills",
        "lol": "assists", "dota": "kills", "cod": "kills",
    }
    for sport, stat in examples.items():
        for line in (7., 7.5, 9., 9.5, 10., 11., 13., 21.5, 25.5, 75., 101., 112.5, 160., 240., 321., 440.):
            for p in (.005, .2, .49, .5, .51, .55, .6, .8, .94, .995):
                centre = ge._centre(p, line, sport, stat, "")
                assert abs(ge._over(centre, line, sport, stat, "") - p) < 1e-6, (sport, line, p)
    # Changing scale for the longest play must happen once.
    for switch in ("1", "0"):
        monkeypatch.setenv("SCOUT_LONGEST", switch)
        for stat in ge.LONGEST:
            for line in (.5, 3.5, 8.5, 17.5, 35., 145.):
                m = ge._centre(.71, line, "nfl", stat, "")
                assert abs(ge._over(m, line, "nfl", stat, "") - .71) < 1e-6


def test_pass_curve_jump_can_have_two_valid_centres():
    for p, below in ((.54, True), (.55, False), (.59210611349, False)):
        # At 9.5, the left-hand limiting width is 4.6 and the right is 6.1.
        # The nearer solution is the one to keep when both exist.
        mid = ge._centre(p, 9.5, "soccer", "passes", "")
        assert (mid < 10) is below
        assert abs(ge._over(mid, 9.5, "soccer", "passes", "") - p) < 1e-6
