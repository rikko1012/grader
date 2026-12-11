"""Dedicated history upload credential; it never grants access to other routes."""
import hashlib
import hmac
import os
from .new_sports import handoff


def authorized(headers):
    if os.environ.get('SCOUT_NEW_SPORTS_IMPORT')!='1':return False
    expected=os.environ.get('SPORT_HISTORY_COLLECTOR_TOKEN','')
    if not expected and os.environ.get('ADMIN_TOKEN'):
        expected=hmac.new(os.environ['ADMIN_TOKEN'].encode(),b'sport-history-collector-v1',hashlib.sha256).hexdigest()
    supplied=headers.get('X-Sport-History-Token','')
    return len(expected)>=32 and hmac.compare_digest(supplied.encode(),expected.encode())


def collect(req):
    if os.environ.get('SCOUT_NEW_SPORTS_IMPORT')!='1':return 404,{'error':'not_enabled'}
    if req.role!='admin':return 403,{'error':'admin_only'}
    try:
        if req.method=='GET':return 200,handoff.status(req.query.get('id'))
        body=req.json();handoff.decode(body)
        state=handoff.status(body['id'])
        if state['state']=='applied':return 200,state
        if not handoff.enqueue(body):return 503,{'error':'history_queue_busy'}
        return 202,{'id':body['id'],'state':'accepted_not_committed'}
    except (ValueError,KeyError,TypeError,OverflowError):
        return 400,{'error':'invalid_history_packet'}
