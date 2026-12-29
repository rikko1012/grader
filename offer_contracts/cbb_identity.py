"""CBB offer identity fields shared by the worker and the portrait reader."""
import hashlib
import json


def binding(offer, row, *, jersey=None):
    """Preserve the existing roster receipt format. Only the worker has jersey evidence."""
    identity = row["identity"]
    fields = [offer.get(k) for k in (
        "sport", "platform", "offer_id", "event_id", "player_id", "player", "role", "start",
        "team", "team_name", "opponent", "opponent_name", "teams", "match")]
    fields.append(row["forecast"].get("id"))
    fields.extend(identity.get(k) for k in ("source", "event_id", "player_id", "proof_sha256"))
    if jersey is not None:
        fields.append(jersey)
    return ("jersey:" if jersey is not None else "direct:") + hashlib.sha256(json.dumps(fields).encode()).hexdigest()
