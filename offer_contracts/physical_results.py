"""Provider and period limits on results imported independently of a forecast."""
from . import cfb_pairs, nhl_market, pp_final


SPORTS = ("cfb","cbb","wnba","mlb","nhl")
CFB_PERIOD = frozenset(("pass_yds","pass_td","rush_yds","rush_td","rec","rec_yds","rec_td"))


def allowed(sport, platform, stat, scope):
    """A period or scorer offered on just one feed has no other book's result."""
    if (sport not in SPORTS or platform not in ("prizepicks","underdog")
            or not isinstance(stat,str) or not stat):
        return False
    if scope != "full_game":
        return platform == "underdog" and (
            sport=="cfb" and scope in ("q1","first_half") and stat in CFB_PERIOD
            or sport=="nhl" and scope=="first_period" and stat=="shots_on_goal")
    if stat in pp_final.ALL:
        return platform=="prizepicks" and (sport,stat) in pp_final.TITLES
    if stat in cfb_pairs.LABELS:
        return sport=="cfb" and platform=="prizepicks"
    if stat in ("first_td_scorer","rush_rec_td"):
        return sport=="cfb" and platform=="underdog"
    if stat == "first_goal_scorer":
        return sport=="nhl" and platform=="underdog"
    if stat in (nhl_market.STAT,"faceoffs_won","minutes"):
        return sport=="nhl" and platform=="prizepicks"
    if stat == "power_play_points":
        return sport=="nhl"
    return True
