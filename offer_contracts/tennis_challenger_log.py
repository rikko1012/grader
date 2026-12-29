"""Separate Challenger singles history for a reviewed player on an ITF listing.

Never resolve the ITF draw, build a model input or merge competition levels.
The background reader and the member card check the same player and scorecards.
"""
import re

from . import expansion_context, tennis_player_log as tour
from .tennis_score_log import _scores


LEVEL = "atp_challenger"
NOTE = "ATP Challenger first sets only. ITF results excluded."
# Reviewed 2026-12-29 against archived Underdog pregame joins on Dec 14
# and Dec 16. Reconciled both names, draw, day and 365Scores IDs to the
# Nonthaburi Challenger finals (two for Sornlaksup, one for Prihodko).
_PLAYERS = {
    "tennis:underdog:9afb52bd-805b-4265-9b04-5e2682d3132d": ("Pawit Sornlaksup", "atp:player:365scores:75015"),
    "tennis:underdog:ecf74cab-9e8c-49da-8dfc-62ad114ba006": ("Oleg Prihodko", "atp:player:365scores:66436"),
    # Reviewed Dec 29 against archived pregame revisions, both names, scheduled
    # starts and finals in Nonthaburi (7862), Dec 14-15. Underdog -> 365Scores
    # Bax 353207 -> 4921423, Delage 353435 -> 4921471 and 353800 -> 4922022.
    "tennis:underdog:25dee281-95fe-4900-84c0-4c39f47302f6": ("Florent Bax", "atp:player:365scores:74554"),
    "tennis:underdog:1406482c-e677-4889-b111-336314c7a78f": ("Pierre Delage", "atp:player:365scores:56531"),
}
_EVENT = re.compile(r"atp:365scores:atp_challenger:[1-9][0-9]{0,19}:([1-9][0-9]{0,19})")
_PLAYER = re.compile(r"atp:player:365scores:[1-9][0-9]{0,19}")
_BAD = (ValueError, KeyError, IndexError, TypeError, AttributeError, OverflowError, OSError)


def listed(o):
    """Only the provider's explicitly labelled men's singles first-set market."""
    if not isinstance(o, dict):
        return False
    name, other = o.get("player"), o.get("opponent")
    return (o.get("sport") == "tennis" and o.get("platform") == "underdog"
            and o.get("competition") == "ITF (M)" and o.get("tour") is None
            and o.get("competition_code") is None and o.get("variant") == "balanced"
            and o.get("scope") == "set1" and o.get("stat") == "games_won"
            and o.get("label") == "1st Set Games Won" and not o.get("team") and not o.get("role")
            and not o.get("teams") and not o.get("doubles") and not o.get("is_double")
            and tour.full_name(name) and tour.full_name(other) and name.casefold() != other.casefold()
            and tour.provider_id(o.get("event_id"), "underdog")
            and tour.provider_id(o.get("player_id"), "underdog", player=True))


def athlete(o):
    if listed(o):
        link = _PLAYERS.get(o["player_id"])
        if link and link[0] == o["player"]:
            return link[1]


def _checked(row, card, player, when):
    """Independent observations of the first set and final must reconcile."""
    rival, left, right, total, total_known = card
    start = tour._stamp(row["date"])
    return (_EVENT.fullmatch(row["event_id"]) and _PLAYER.fullmatch(rival) and rival != player
            and row["source"] == "365scores" and row.get("scope", "set1") == "set1"
            and row.get("competition", LEVEL) == LEVEL
            and row.get("stat", "games_won") == "games_won" and row.get("player_id", player) == player
            and not row.get("zero_filled") and tour.full_name(row["opponent"])
            and start < tour._stamp(row["known_at"]) <= when and start < tour._stamp(total_known) <= when
            and type(row["value"]) in (float, int) and type(total) in (float, int)
            and isinstance(left, list) and isinstance(right, list) and 2 <= len(left) == len(right) <= 3
            and _scores(left, right, sum(left) + sum(right))
            and (len(left) == 2 or (left[0] > right[0]) != (left[1] > right[1]))
            and sum(left) == total and left[0] == row["value"])


def games(o, block, now):
    """Recheck quote freshness, binding, level and every retained first set."""
    try:
        player = athlete(o)
        when = tour._stamp(block["as_of"])
        if (not player or block["athlete"] != player or block["competition"] != LEVEL
                or block["binding"] != expansion_context.binding(o) or block.get("proof")
                or not 0 <= now - when < 1200 or not 0 <= now - tour._stamp(o["observed_at"]) < 300
                or not now < tour._stamp(o["start"])
                or "prior_start" in block and not now < tour._stamp(block["prior_start"])):
            return []
        rows, cards = block["games"], block["first_sets"]
        if (not isinstance(rows, list) or not 0 < len(rows) <= 20 or not isinstance(cards, dict)
                or len(cards) != len(rows) or set(cards) != {g["event_id"] for g in rows}):
            return []
        last = when
        for g in rows:
            if (not _checked(g, cards[g["event_id"]], player, when)
                    or not tour._stamp(g["date"]) < last or g["opponent"].casefold() == o["player"].casefold()):
                return []
            last = tour._stamp(g["date"])
        return [{k: g[k] for k in ("event_id", "date", "known_at", "value", "source", "opponent")} for g in rows]
    except _BAD:
        return []


def collect(o, fixtures, sets, totals, now, *, quote_at=None):
    """Read only complete ordinary singles finals in the isolated Challenger store."""
    player = athlete(o)
    if not player:
        return
    when = tour._stamp(now)
    # A conflicting spelling or a second ID for the same name invalidates
    # this join. A missing scorecard simply omits that event.
    for match in fixtures.values():
        if not isinstance(match, dict) or not isinstance(match.get("participants"), list):
            continue
        for person in match["participants"]:
            if not isinstance(person, dict) or not person.get("id") or not person.get("name"):
                continue
            if (person.get("id") == player) != (person.get("name") == o["player"]):
                return
    full = {g["event_id"]: g for g in totals}
    if len(full) != len(totals):
        return
    rows, cards = [], {}
    for g in sets:
        try:
            key = g["event_id"]
            m, total = fixtures[key], full[key]
            event = _EVENT.fullmatch(key)
            if (not event or m["event_id"] != key or str(m["source_event_id"]) != event[1]
                    or m["competition"] != LEVEL or not isinstance(m.get("name"), str) or not m["name"].strip()
                    or m["status"] != "final" or total.get("competition", LEVEL) != LEVEL
                    or m.get("source_status") not in (None, "Ended")
                    or any(m.get(k) for k in ("doubles", "is_double", "canceled", "retired", "walkover",
                                             "abandoned", "defaulted", "withdrawn"))
                    or m.get("known_at") and tour._stamp(m["known_at"]) > when
                    or not m["start"] == g["date"] == total["date"] or total["source"] != "365scores"
                    or total.get("scope", "full_game") != "full_game" or total.get("stat", "games_won") != "games_won"
                    or total.get("player_id", player) != player or total.get("zero_filled")):
                continue
            people, scores = m["participants"], m["set_scores"]
            other, = [p for p in people if p["id"] != player]
            rival = other["id"]
            if (not isinstance(people, list) or len(people) != 2 or set(scores) != {player, rival}
                    or (player, o["player"]) not in {(p["id"], p["name"]) for p in people}
                    or g.get("opponent", other["name"]) != other["name"]
                    or total.get("opponent", other["name"]) != other["name"]):
                continue
            card = [rival, scores[player], scores[rival], total["value"], total["known_at"]]
            row = dict(g, opponent=other["name"])
            if _checked(row, card, player, when):
                rows.append(row)
                cards[key] = card
        except _BAD:
            continue
    block = dict(athlete=player, competition=LEVEL, as_of=now, binding=expansion_context.binding(o),
                 games=rows, first_sets=cards)
    # A newer listing can be rechecked against the original evidence
    # horizon. Neither a new quote nor a revised start refreshes a score.
    if games(o, block, when if quote_at is None else quote_at):
        return block
