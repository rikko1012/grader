"""Preserve exact first-half evidence already on the bounded research page."""
import json

from offer_contracts import expansion_context, soccer_first_half as log
from . import store
from .expansion_final_stats import FIRST


def collect(offer, entry, page, catalog):
    """No additional query. A partial player page cannot supply proof."""
    if not page or FIRST not in page or not log.enabled():
        return
    try:
        identity = entry["identity"]
        player = identity["player_id"]
        evidence = {}
        for row in page[FIRST]:
            obs = store._rec(row)
            if obs.event_id in evidence:
                return
            evidence[obs.event_id] = obs
        rows = []
        for game in entry["model_games"]:
            eid = game["event_id"]
            observed = evidence.get(eid)
            past = catalog.get(eid)
            if not observed or not past or game.get("competition"):
                continue
            if (past.get("status") != "final" or past.get("event_id") != eid or past.get("start") != game["date"]
                    or past.get("competition") != identity["competition"] or observed.source != "espn"
                    or observed.league != "soccer" or observed.source_ref != eid.split(":")[-2]
                    or observed.participant_type != "player" or observed.participant_id != player
                    or observed.scope != "first_half" or observed.includes_overtime != "no"
                    or observed.stat != FIRST or observed.unit != "count" or observed.final is not True
                    or observed.participation != "played" or observed.observed_at != observed.known_at
                    or observed.known_at != game["known_at"] or not game.get("opponent")):
                continue
            rows.append([eid, observed.known_at, observed.value])
        if rows:
            return dict(binding=expansion_context.binding(offer), identity=identity, at=entry["checked_at"],
                        stat=FIRST, scope="first_half", source="espn", rows=rows)
    except (KeyError, AttributeError, ValueError, TypeError, IndexError, OverflowError):
        return


def append(doc, players, offers, proofs, now, limit):
    """The normal publication, events and forecast inputs have priority."""
    if not proofs or not log.enabled():
        return
    available = min(128000, limit - 1024 - len(json.dumps(doc, separators=(",", ":"))))
    out = {}
    for k in sorted(proofs.keys() & offers.keys() & players.keys()):
        if not log.games(offers[k], players[k], proofs[k], now):
            continue
        size = len(json.dumps({k: proofs[k]}, separators=(",", ":")))
        if size > available:
            break
        available -= size
        out[k] = proofs[k]
    if out:
        doc["soccer_first_half"] = out
