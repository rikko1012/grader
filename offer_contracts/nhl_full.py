"""Worker-issued NHL results on the same PP quote or its immediate, unchanged successor."""
import os
import re

from . import new_sports_prices as wire, nhl_period


SWITCH = "SCOUT_NHL_FULL_GAMES_1230"
FIELD = "nhl_full_games"
BOTH_SWITCH = "SCOUT_NHL_FULL_BOTH_1231"
BOTH_FIELD = "nhl_full_games_v2"
LIFE = 300
BAD = (KeyError, TypeError, AttributeError, ValueError, OverflowError, OSError, IndexError)
LABELS = {**nhl_period.LABELS, "power_play_points": "Power Play Points", "plus_minus": "Plus/Minus",
          "hits": "Hits", "blocked_shots": "Blocked Shots"}
FIELDS = {"scope", "stat", "player_id", "event_id", "games"}


def enabled():
    return os.getenv(SWITCH, "1") == "1"


def both_enabled():
    return enabled() and os.getenv(BOTH_SWITCH, "1") == "1"


def seal(receipt, compact, choices, evidence, games, *, both=False):
    # The observation clock lives on the current price. Bind every other price term, including other ladder rungs.
    return wire.digest(["nhl.pp.full.2" if both else "nhl.pp.full.1", receipt, compact, choices, evidence, games])


def end(receipt, evidence):
    """The worker's own clock and the original result, event and player observations."""
    return min(wire.ts(receipt[2]) + LIFE, min(wire.ts(v) for v in (receipt[3], *evidence[4:])) + 21600)


def _game_time(game, start, opponent):
    """Only immutable game fields. Each offer still checks its own clock, order and counts."""
    when = wire.ts(start)
    if nhl_period.OFFICIAL.fullmatch(game) and nhl_period.NUMBER.fullmatch(opponent):
        return when


def eligible(o, log, cutoff, *, game_time=_game_time, both=False):
    if (o["sport"] != "nhl" or o["platform"] != wire.PP or o["scope"] != "full_game"
            or o["stat"] not in LABELS or o["label"] != LABELS[o["stat"]] or o["role"] not in nhl_period.ROLES
            or o["variant"] not in ("goblin", "demon") or wire.mask(o) != (3 if both else 1)
            or (both and set(o["sides"]) != {"over", "under"})
            or not nhl_period.NUMBER.fullmatch(o["offer_id"])
            or (log["stat"], log["scope"]) != (o["stat"], o["scope"])
            or set(log) != (FIELDS | {"verified_splits"} if o["stat"] == "power_play_points" else FIELDS)
            or log.get("verified_splits", True) is not True or not isinstance(log["games"], list)
            or not 0 < len(log["games"]) <= 20):
        return False
    for k in ("event_id", "player_id"):
        if not nhl_period.PROVIDER.fullmatch(o[k]) or not nhl_period.OFFICIAL.fullmatch(log[k]):
            return False
    seen = {log["event_id"]}
    for game, start, opponent, count in log["games"]:
        when = game_time(game, start, str(opponent))
        if (when is None or game in seen or when >= cutoff or type(count) not in (int, float)
                or count != int(count) or not (-200 if o["stat"] == "plus_minus" else 0) <= count <= 200):
            return False
        cutoff = when
        seen.add(game)
    return True


def read(row, options, packet, now, *, both=False):
    """The quote has already passed wire.extra. Only add a bounded, display-only game log."""
    try:
        receipt, renewed, entries = packet
        origin, original, checked, source = receipt
        o, q = row["offer"], row["quote"]
        evidence, stamp, games = entries[o["offer_id"]]
        at, first, seen = wire.ts(checked), wire.ts(original), wire.ts(o["observed_at"])
        until = min(end(receipt, evidence), wire.ts(o["start"]))
        if (not enabled() or (both and not both_enabled())
                or set(row) != {"offer", "row_id", "no_forecast", "quote", "price_ladder_only"}
                or row["price_ladder_only"] is not True or row["no_forecast"] != "stat_not_graded"
                or not re.fullmatch("[0-9a-f]{64}", origin) or renewed != o["observed_at"]
                or q["fresh"] is not True or q["observed_at"] != renewed or q["evaluated_at"] != renewed
                or not first <= at < first + wire.LIFE or not first <= seen < first + wire.LIFE
                or not wire.ts(source) <= at or not at + wire.ANALYSIS_LIFE < now < until
                or not seen <= now < wire.ts(q["expires_at"]) <= min(seen + wire.LIFE, wire.ts(o["start"]))
                or not eligible(o, games, min(at, first), both=both)
                or not nhl_period._valid(o, games["event_id"], games["player_id"], evidence, at)
                or stamp != seal(receipt, wire.pack(o), options[1], evidence, games, both=both)):
            return
        return dict(row, research_log=dict(games, nhl_full=stamp), period_until=until,
                    link={k: games[k] for k in ("event_id", "player_id")})
    except BAD:
        return
