"""Owner collector upload: bounded spool only; never writes a database from a request."""
import os
import hmac
import hashlib
from .books import hardrock_relay


def collector_authorized(headers):
    """Dedicated secret grants this upload/status route only, never general admin access."""
    expected = os.environ.get("HARDROCK_COLLECTOR_TOKEN", "")
    if not expected and os.environ.get("ADMIN_TOKEN"):
        # Domain-separated one-way credential: GitHub never receives the admin token.
        expected = hmac.new(os.environ["ADMIN_TOKEN"].encode(), b"hardrock-collector-v1", hashlib.sha256).hexdigest()
    supplied = headers.get("X-Hardrock-Token", "")
    return (os.environ.get("SPORTS_HARDROCK_RELAY") == "1" and len(expected) >= 32
            and hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")))


def collect(req):
    if os.environ.get("SPORTS_HARDROCK_RELAY") != "1":
        return 404, {"error": "not_enabled"}
    if req.role != "admin":
        return 403, {"error": "admin_only"}
    if req.method == "GET":
        return 200, hardrock_relay.status()
    try:
        entry = hardrock_relay.decode(req.json())
    except (ValueError, TypeError, KeyError, OverflowError):
        return 400, {"error": "invalid_hardrock_capture"}
    if not hardrock_relay.spool(entry):
        return 503, {"error": "collector_queue_full"}
    return 202, {"queued": True, "id": entry["id"], "observed_at": entry["observed_at"]}
