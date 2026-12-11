"""Existing-sport history upload route (sports/existing_history_handoff). Off: the route is not even registered.

The collector credential is the seven-sport relay's (X-Sport-History-Token: SPORT_HISTORY_COLLECTOR_TOKEN, else the
HMAC of ADMIN_TOKEN) and is accepted on this one path only, and only while SCOUT_EXISTING_HISTORY_IMPORT=1."""
import hashlib
import hmac
import os

from . import existing_history_handoff as hh


def authorized(headers):
    if not hh.on():
        return False
    expected = os.environ.get('SPORT_HISTORY_COLLECTOR_TOKEN', '')
    if not expected and os.environ.get('ADMIN_TOKEN'):
        expected = hmac.new(os.environ['ADMIN_TOKEN'].encode(), b'sport-history-collector-v1', hashlib.sha256).hexdigest()
    supplied = headers.get('X-Sport-History-Token', '')
    return len(expected) >= 32 and hmac.compare_digest(supplied.encode(), expected.encode())


def collect(req):
    if not hh.on():
        return 404, {'error': 'not found'}            # the unknown-route answer
    if req.role != 'admin':
        return 403, {'error': 'admin_only'}
    try:
        if req.method == 'GET':
            return 200, hh.status(req.query.get('id'), req.query.get('family'))
        body = req.json()
        packet = hh.decode(body)
        state = hh.status(body['id'], packet['family'])
        if state['state'] != 'not_received':
            return 200, state
        if not hh.enqueue(body):
            return 503, {'error': 'history_queue_busy'}
        return 202, {'id': body['id'], 'state': 'accepted_not_committed'}
    except (ValueError, KeyError, TypeError, OverflowError):
        return 400, {'error': 'invalid_history_packet'}
