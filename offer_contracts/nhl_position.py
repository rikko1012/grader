"""Short lived first period shot history for a verified NHL forward.

The receipt is for display only. It is not a research_log, point estimate,
tracking proof or forecast. Refreshing a quote cannot refresh this evidence.
"""
import math
import re

from .new_sports_prices import digest, ts

OFFICIAL = re.compile(r"nhl:nhl:[1-9][0-9]{0,19}")
ROLES = {"C": "C", "LW": "L", "RW": "R"}
KEYS = ("sport", "platform", "player_id", "event_id", "player", "role", "stat", "team", "team_name",
        "opponent", "opponent_name", "teams", "match", "start", "variant")
TAG = "nhl.ud.sog.position.1"


def _terms(row):
    return [row["row_id"], {k: v for k, v in row["offer"].items() if k != "observed_at"}]


def _seal(row, main, contents):
    return digest([TAG, _terms(row), row["link"], _terms(main), main["identity"], main["forecast"]["id"], contents])


def packet(row, main, games, role, at):
    original = [main["row_id"], role, at, row["offer"]["observed_at"],
                min(ts(row["quote"]["expires_at"]), ts(main["join"]["expires_at"])), games]
    packed = [_seal(row, main, original), original]
    if checked(dict(row, nhl_position_form=packed), main, ts(at)):
        return packed


def checked(row, main, now):
    """The board separately checks both current offers and the source clock."""
    try:
        seal, original = row["nhl_position_form"]
        anchor, role, at, seen, expiry, games = original
        o, link, quote = row["offer"], row["link"], row["quote"]
        other, joined, ident = main["offer"], main["join"], main["identity"]
        then, first = ts(at), ts(seen)
        if (type(expiry) not in (int, float) or not math.isfinite(expiry) or not math.isfinite(now)
                or not first <= then < first + 300 or not then <= now
                or not isinstance(games, list) or not 1 <= len(games) <= 20
                or any(k in row for k in ("forecast", "join", "research_log", "price_ladder_only", "source_lock"))
                or row["no_forecast"] != "line_not_graded" or quote.get("missing_reason") or quote["fresh"] is not True
                or anchor != main["row_id"] or main.get("inferred_roster") or main.get("source_lock")
                or not joined["quote_fresh"] or joined["offer_revision"] != other["revision"]
                or joined["forecast_receipt_id"] != main["forecast"]["id"] or ident["source"] != "nhl"
                or link != {k: ident[k] for k in ("player_id", "event_id")}
                or not all(OFFICIAL.fullmatch(v) for v in link.values())
                or not all(o[k] == other[k] for k in KEYS)
                or o["sport"] != "nhl" or o["platform"] != "underdog" or o["stat"] != "shots_on_goal"
                or o["role"] not in ROLES or role not in ROLES.values() or role == ROLES[o["role"]]
                or other["scope"] != "full_game" or other["label"] != "Shots on Goal"
                or o["offer_id"] == other["offer_id"] or o["variant"] != "standard"
                or o["scope"] != "first_period" or o["label"] != "1st Period Shots on Goal"
                or o["line"] != .5 or set(o["sides"]) != {"over"}
                or o["observed_at"] != quote["observed_at"] or other["observed_at"] != joined["quote_observed_at"]
                or not first <= ts(o["observed_at"]) <= ts(quote["evaluated_at"]) <= now
                or not first <= ts(other["observed_at"]) <= ts(joined["evaluated_at"]) <= now
                or not then <= min(ts(quote["evaluated_at"]), ts(joined["evaluated_at"]))):
            return
        stop = min(expiry, then + 180, first + 300, ts(o["start"]), ts(quote["expires_at"]), ts(joined["expires_at"]))
        if now >= stop:
            return
        seen_ids = {link["event_id"]}
        previous = then
        for event, start, opponent, count in games:
            if (not OFFICIAL.fullmatch(event) or event in seen_ids or ts(start) >= previous
                    or type(opponent) is not int or opponent <= 0 or type(count) is not int or not 0 <= count <= 200):
                return
            previous = ts(start)
            seen_ids.add(event)
        if seal == _seal(row, main, original):
            return ({**link, "stat": o["stat"], "scope": o["scope"], "games": games}, stop)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError, OSError):
        return
