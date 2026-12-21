"""Coalesce simultaneous read-only NBA/NFL pick verifications within one process.

Only public offer facts go on this wire. Each request retains its own result,
rule checks and receipt transaction. There is no background thread or result
cache here; workspace_sports keeps the existing per-leg TTL.
"""

import json
import threading
from urllib.parse import quote_plus

MAX_ITEMS = 8  # sports.picks.MAX_PER_REQUEST
MAX_QUERY = 6000
COLLECT_S = 0.010
BATCH_QUEUE_S = 2.0


def total_budget(timeout):
    """Original collection + slot wait + network budget shared by leader and followers."""
    return COLLECT_S + 1.0 + timeout


class _Group:
    def __init__(self):
        self.items = []
        self.keys = set()
        self.encoded = 0
        self.full = threading.Event()
        self.done = threading.Event()
        self.results = []


_lock = threading.Lock()
_open = {}


def _join(key, item):
    # %5B ... %5D, a percent-encoded comma per separator and "picks=".
    size = len(quote_plus(json.dumps(item, separators=(",", ":")))) + 3
    identity = item["record_id"], item["side"]
    with _lock:
        group = _open.get(key)
        leader = group is None or identity in group.keys or group.encoded + size + 12 > MAX_QUERY
        if leader:
            if group is not None:
                group.full.set()
            group = _open[key] = _Group()
        index = len(group.items)
        group.items.append(item)
        group.keys.add(identity)
        group.encoded += size
        if len(group.items) == MAX_ITEMS:
            del _open[key]
            group.full.set()
        return group, index, leader


def _detach(key, group):
    with _lock:
        if _open.get(key) is group:
            del _open[key]


def _result(doc, items):
    rows = doc.get("results") if isinstance(doc, dict) and doc.get("version") == "pk-1" else None
    if not isinstance(rows, list) or len(rows) != len(items):
        return []
    checked = []
    for reply, item in zip(rows, items):
        # A moved/closed leg can be refused individually. A mismatched reply
        # is unverifiable. Never approve by position, or reuse a different id.
        if (
            not isinstance(reply, dict)
            or type(reply.get("ok")) is not bool
            or reply.get("record_id") != item["record_id"]
            or reply.get("side") != item["side"]
            or (reply["ok"] and reply.get("forecast_id") != item["forecast_id"])
            or (not reply["ok"] and "forecast_id" in reply and reply["forecast_id"] != item["forecast_id"])
        ):
            checked.append(None)
        else:
            checked.append(reply)
    return checked


def verify(key, item, slots, send, timeout, enabled):
    if not enabled:
        if not slots.acquire(timeout=1.0):
            return None
        try:
            return (_result(send([item]), [item]) or [None])[0]
        finally:
            slots.release()
    group, index, leader = _join(key, item)
    if leader:
        try:
            group.full.wait(COLLECT_S)
            if not slots.acquire(timeout=min(BATCH_QUEUE_S, timeout)):
                return None
            try:
                _detach(key, group)
                group.results = _result(send(group.items), group.items)
            finally:
                slots.release()
        finally:
            _detach(key, group)
            group.done.set()
    elif not group.done.wait(total_budget(timeout) + 0.25):
        return None
    return group.results[index] if index < len(group.results) else None
