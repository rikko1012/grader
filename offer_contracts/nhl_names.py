"""Exact provider spellings for separate display logs. Never add these aliases to the model."""
from . import new_sports_prices as wire

# The NHL's profile slugs and headings give both names on each ID.
# https://www.nhl.com/lightning/player/jeff-viel-8479705/stats
# https://www.nhl.com/flames/player/jacob-middleton-8478136/home
# https://www.nhl.com/lightning/player/nicholas-abruzzese-8481720/stats
# https://www.nhl.com/scores/htmlreports/20262027/RO020445.HTM (80 C)
PAIRS = {
    "nhl:prizepicks:348301": ("TB", "F", "Jeff Viel", "nhl:nhl:8479705", "L", "Jeffrey Viel"),
    "nhl:prizepicks:348817": ("CGY", "D", "Jacob Middleton", "nhl:nhl:8478136", "D", "Jake Middleton"),
    "nhl:prizepicks:371216": ("TB", "F", "Nicholas Abruzzese", "nhl:nhl:8481720", "C", "Nick Abruzzese"),
    "nhl:underdog:1589db27-ada9-4611-951e-c74ee51dd4b1":
        ("TB", "C", "Nicholas Abruzzese", "nhl:nhl:8481720", "C", "Nick Abruzzese"),
}
FIELD = "nhl_named_games"


def target(row):
    o, q = row["offer"], row["quote"]
    pair = PAIRS[o["player_id"]]
    if (o["sport"] != "nhl" or o["scope"] != "full_game" or o["line"] != .5
            or (o["team"], o["role"], o["player"]) != pair[:3] or set(o["sides"]) != {"over"}
            or set(row) - {"row_id", "no_forecast", "offer", "quote", "link", "price_ladder_only", "_ladder_key"}
            or row["row_id"] != wire.rid(o) or not wire.valid(o) or q["fresh"] is not True
            or q.get("missing_reason") or q["observed_at"] != o["observed_at"]):
        return False
    if o["platform"] == wire.PP:
        return ("link" not in row and (o["stat"], o["label"], o["variant"]) == ("goals", "Goals", "demon")
                and o["sides"] == {"over": {"multiplier": None}})
    return ("price_ladder_only" not in row and set(row["link"]) == {"event_id"} and o["variant"] == "standard"
            and (o["stat"], o["label"]) in {("goals", "Anytime Goalscorer"), ("first_goal_scorer", "First Goalscorer")})


def seal(o, proof):
    # A same-revision quote can be read again. Retain its original observation and every
    # independent clock in proof. Include full names and exact payout even on a renewal.
    return wire.digest([PAIRS[o["player_id"]], wire.pack(o), o["sides"], proof])
