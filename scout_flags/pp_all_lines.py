"""every-line-1223: the one switch, read by both services. SCOUT_PP_ALL_LINES=0 puts back the PrizePicks lines of Dec 22: standard
lines of the markets named in sports/new_sports/offers.PP_MARKETS only."""
import os


def on():
    return os.environ.get("SCOUT_PP_ALL_LINES", "1").strip().lower() not in ("0", "false", "off", "no")
