"""Official NHL game comparisons for an unchanged UD quote with an expired forecast."""
import os
import re

from . import forecast, identity, member, nhl_position, research
from .nhl_pending import _FIELDS, _POSITION

_LABELS = {"goals": "Anytime Goalscorer", "shots_on_goal": "Shots on Goal",
           "assists": "Assists", "points": "Points", "blocked_shots": "Blocked Shots"}


def _bound(offer, proof):
    # The provider revision omits both the observation time and the opponent's full title.
    return tuple(proof[k] for k in _FIELDS) + (offer["revision"], offer["observed_at"],
                                               offer.get("opponent_name"), offer.get("source_updated_at"))


def binding(rid, offer, receipt, now):
    """Retain only the binding to veto a different skater or event on the current roster."""
    old, proof = receipt["shadow"]["offer"], receipt["identity"]
    made = identity.instant(receipt["forecast_at"])
    if (offer["scope"] != "full_game" or offer["variant"] != "standard" or offer.get("pair")
            or offer["label"] != _LABELS[offer["stat"]] or offer.get("identity_status") != "provider_only"
            or rid != member.row_id("nhl", "underdog", offer["offer_id"])
            or not member._offer_ok("nhl", "underdog", offer, now, {})
            or not member._num(offer["line"]) or not nhl_position._revision(offer)
            or any(old[k] != offer[k] for k in ("sport", "platform", "offer_id", "player_id", "event_id",
                       "player", "team", "opponent", "start", "stat", "scope", "variant", "revision", "line", "sides"))
            or (now - made).total_seconds() <= member.FORECAST_MAX_AGE_S
            or not made <= identity.instant(receipt["captured_at"]) < identity.instant(offer["observed_at"]) <= now
            or receipt["quote"].get("fresh") is not True or member.join_problem(offer, receipt, now)
            or forecast.quote_of(old, receipt["forecast_at"]) !=
               (receipt["quote"], receipt["quote_hash"], receipt["quote_known_at"])
            or forecast.identity_problem(old, proof, at=receipt["forecast_at"], max_age_s=forecast.IDENTITY_MAX_AGE_S)
            or proof["source"] != "nhl"
            or (proof["role"] != _POSITION[offer["role"]]
                and not (os.getenv("SPORTS_NHL_PENDING_CARRY_0101", "1").strip().lower() not in ("0", "false", "off", "no")
                         and offer["role"] in ("C", "LW", "RW") and proof["role"] in ("C", "L", "R")))
            or proof["team_id"] == proof["opponent_id"]
            or identity.instant(proof["source_start"]) != identity.instant(offer["start"])
            or proof["proof"].get("roster_basis") or proof["proof"].get("delayed_slot")):
        return
    return _bound(offer, proof)


def issue(offer, prior, rows, events, players, at, memo):
    """Never consult another player, requested market, page, or forecast for results."""
    from offer_contracts import nhl_reverified
    proof = identity.resolve(offer, events, players, now=at, memo=memo)
    if (not proof["resolved"] or _bound(offer, proof) != prior
            or not nhl_position.unique_roster(offer, proof, players, events)
            or not nhl_position._revision(offer)):
        return
    pid = proof["player_id"]
    tick = identity.instant(at)
    if any(not 0 <= (tick - identity.instant(proof["proof"][key])).total_seconds()
           < member.SOURCE_MAX_AGE_S - member.SNAPSHOT_MAX_AGE_S
           for key in ("player_observed_at", "event_observed_at")):
        return
    seen = {proof["event_id"]}
    for box in rows:
        if (box["sport"] != "nhl" or box["source"] != "nhl" or box["scope"] != "full_game"
                or box["player_id"] != pid or box["event_id"] in seen
                or not re.fullmatch(r"[0-9a-f]{64}", box["_revision"])
                or box["context"]["completed"] is not True or box["context"]["role"] != "skater"
                or box["context"].get("did_not_play") or box["context"].get("participation") == "did_not_play"
                or not identity.instant(box["start"]) < identity.instant(box["known_at"]) <= tick):
            return
        seen.add(box["event_id"])
    card = research.card(rows, "nhl", pid, offer["stat"], offer["line"], before=at, known_by=at,
                         context_filter={"completed": True, "role": "skater"}, game_limit=20, games_only=True)
    games = [[g["event_id"], g["start"], g["opponent"], g["value"]] for g in card["games"]]
    if games:
        return nhl_reverified.issue(offer, at, proof, games)
