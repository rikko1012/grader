"""Recheck reviewed Challenger singles finals after a pregame ITF time change.

Only the history worker acquires evidence. The latest publication can keep
one pair's source rows privately. No fixture, price, forecast or score is
carried from a previous publication.
"""
import json

from offer_contracts import expansion_context, tennis_challenger_log as log
from offer_contracts.tennis_player_log import _stamp
from . import expansion_offers


FIELD = "challenger_recheck"
MAX_BYTES = 48_000
_BAD = (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError, OverflowError)
_QUOTE = ("start", "line", "sides", "observed_at", "source_updated_at", "revision")


def _size(obj):
    return len(json.dumps(obj, separators=(",", ":"), allow_nan=False))


def evidence(o, block, fixtures, sets, totals):
    """Keep only the worker's selected finals and the two independent stat observations."""
    ids = set(block["first_sets"])
    return {"quote": {field: o[field] for field in _QUOTE},
            "finals": {eid: fixtures[eid] for eid in ids},
            "sets": [g for g in sets if g["event_id"] in ids],
            "totals": [g for g in totals if g["event_id"] in ids]}


def _pair(board, key):
    """Exactly two reviewed reciprocal offers, with no competing provider identity or draw."""
    source = board["sources"]["underdog"]
    if (source.get("ok") is not True or source.get("carried") or source.get("error")
            or board.get("invalid_rows") or board.get("omitted_offers")):
        return {}
    offers = [o for o in board["offers"] if o.get("platform") == "underdog"]
    a, b = [o for o in offers if log.athlete(o)]
    if (a["event_id"] != b["event_id"] or a["start"] != b["start"] or a["offer_id"] == b["offer_id"]
            or a["opponent"] != b["player"] or b["opponent"] != a["player"]):
        return {}
    for o in (a, b):
        if (o["observed_at"] != source["checked_at"] or o.get("identity_status") != "provider_only"
                or o.get("forecast") or o.get("withdrawn") or set(o["sides"]) != {"over", "under"}
                or not o["revision"] or not o["offer_id"] or not o.get("match")):
            return {}
        for other in offers:
            if other is not o and (other.get("player_id") == o["player_id"] or other.get("player") == o["player"]
                                   or other.get("offer_id") == o["offer_id"]
                                   or other is not a and other is not b and other.get("event_id") == o["event_id"]):
                return {}
    return {key(a): a, key(b): b}


def retain(doc, board, proofs, key, limit):
    """Never displace a player, research field or event to make room for this optional check."""
    try:
        if (len(proofs) != 2 or set(proofs) != set(_pair(board, key))
                or not all(doc["players"][k].get("athlete_log") for k in proofs)):
            return
        size = _size({FIELD: proofs})
        if size <= MAX_BYTES and _size(doc) + size < limit - 1000:
            doc[FIELD] = proofs
    except _BAD:
        return


def _recheck(o, entry, proof, published, now):
    if (entry.get("scope") != "set1" or any(entry.get(k) for k in (
            "identity", "games", "error", "doubles", "schedule_history", "current_draw_link", "draw_withdrawn"))):
        return
    prior = entry["athlete_log"]
    before = {**o, **{field: proof["quote"][field] for field in _QUOTE}}
    checked, observed = _stamp(prior["as_of"]), _stamp(o["observed_at"])
    if (not checked <= published <= observed <= now or not now < _stamp(before["start"])
            or before["start"] == o["start"] or before["revision"] == o["revision"]
            or entry["_member_start"] != before["start"] or "prior_start" in prior
            or entry["fixture_binding"] != expansion_context.binding(before)
            or not log.games(before, prior, checked)):
        return
    # Rebuild the provider's exact revisions. Only the clock, current price
    # and observations may change. An edited offer ID or draw fails here.
    for quote in (before, o):
        raw = {k: v for k, v in quote.items() if k != "revision"}
        if expansion_offers.finish(raw)["revision"] != quote["revision"]:
            return
    if before.get("source_updated_at") and (
            not o.get("source_updated_at") or _stamp(o["source_updated_at"]) < _stamp(before["source_updated_at"])):
        return
    # The same complete set of historical facts must still pass every
    # first-set, final, provenance and identity check for the new listing.
    block = log.collect(o, proof["finals"], proof["sets"], proof["totals"], prior["as_of"], quote_at=now)
    if not block or block["games"] != prior["games"] or block["first_sets"] != prior["first_sets"]:
        return
    block["prior_start"] = before["start"]
    if log.games(o, block, now):
        return dict(identity=None, scope="set1", games=[], checked_at=entry["checked_at"],
                    fixture_binding=block["binding"], athlete_log=block)


def recheck(doc, board, conflicts, key, now):
    """Only card research, after the ordinary fixture and forecast joins have finished."""
    try:
        proofs = doc[FIELD]
        if len(proofs) != 2 or _size({FIELD: proofs}) > MAX_BYTES or not set(proofs) <= conflicts:
            return {}
        current = _pair(board, key)
        if set(proofs) != set(current) or len({v["quote"]["start"] for v in proofs.values()}) != 1:
            return {}
        published = _stamp(doc["at"])
        checked = {k: _recheck(current[k], doc["players"][k], proof, published, now)
                   for k, proof in proofs.items()}
        return checked if all(checked.values()) else {}
    except _BAD:
        return {}


def deadline(board):
    """A delayed fixture can expire before the ordinary quote cache does."""
    try:
        ends = []
        for entry in board.get("research", {}).values():
            block = entry.get("athlete_log") if isinstance(entry, dict) else None
            if isinstance(block, dict) and "prior_start" in block:
                ends.extend((_stamp(block["prior_start"]), _stamp(block["as_of"]) + 1200))
        return min(ends) if ends else None
    except _BAD:
        return 0
