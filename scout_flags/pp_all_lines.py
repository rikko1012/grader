"""every-line-1223: the one switch, read by both services. SCOUT_PP_ALL_LINES=0 puts back the PrizePicks lines of Dec 22: standard
lines of the markets named in sports/new_sports/offers.PP_MARKETS only. SCOUT_PP_ALL_LINES_SOCCER=0 does that for soccer alone (it is
the largest part: about 10,000 rows and 60 MB on the web service)."""
import os


def _on(name):
    return os.environ.get(name, "1").strip().lower() not in ("0", "false", "off", "no")


def on(sport=None):
    return _on("SCOUT_PP_ALL_LINES") and (sport != "soccer" or _on("SCOUT_PP_ALL_LINES_SOCCER"))
