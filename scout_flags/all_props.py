"""all-props-1222: the one switch, read by both services. SCOUT_ALL_PROPS=0 puts back the leagues, board tabs and card rows of 21 Dec."""
import os


def on():
    return os.environ.get("SCOUT_ALL_PROPS", "1").strip().lower() not in ("0", "false", "off", "no")
