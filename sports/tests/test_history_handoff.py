import base64
import hashlib
import hmac
import json
import sqlite3
import threading
import zlib

import pytest

from sports.new_sports import handoff, store
from sports.tests.test_new_sport_import import row, records


def packet(tmp_path):
    source=tmp_path/'source.db'
    store.append(source,[row(),row(2,event='2')])
    return handoff.pack('mlb',records(source))


def test_durable_receipt_only_after_import_and_replay_safe(tmp_path):
    body=packet(tmp_path);directory=tmp_path/'spool';target=tmp_path/'destination'
    assert handoff.status(body['id'],directory)['state']=='not_received'
    handoff.flush(body,directory)
    assert handoff.status(body['id'],directory)['state']=='queued'
    result=handoff.drain(directory,target)
    assert result=={'applied':1,'added':2,'errors':0}
    assert handoff.status(body['id'],directory)['state']=='applied'
    original=records(target/'mlb'/'history.db')
    handoff.flush(body,directory)
    assert handoff.drain(directory,target)['added']==0
    assert records(target/'mlb'/'history.db')==original


def test_failed_worker_retains_pending_packet(tmp_path,monkeypatch):
    body=packet(tmp_path);directory=tmp_path/'spool';target=tmp_path/'destination'
    handoff.flush(body,directory)
    real=handoff.import_history.merge
    def full(*a,**kw):raise RuntimeError('capacity')
    monkeypatch.setattr(handoff.import_history,'merge',full)
    assert handoff.drain(directory,target)['errors']==1
    assert handoff.status(body['id'],directory)['state']=='queued'
    monkeypatch.setattr(handoff.import_history,'merge',real)
    assert handoff.drain(directory,target)['added']==2


@pytest.mark.parametrize('body',[{}, {'packet':'!!','id':'0'*64},
    {'packet':None}, {'packet':'a'*60001},
    {'packet':base64.b64encode(zlib.compress(b'a'*(handoff.MAX_RAW+1))).decode(),'id':'0'*64}])
def test_malformed_and_decompression_bomb_rejected(body):
    with pytest.raises((ValueError,KeyError,TypeError)):
        handoff.decode(body)


def test_wrong_sport_and_revision_rejected(tmp_path):
    body=packet(tmp_path);data=handoff.decode(body)
    for sport,rows in [('nhl',data['records']),('mlb',[data['records'][0]]*2)]:
        with pytest.raises(ValueError):handoff.decode(handoff.pack(sport,rows))


def test_handler_rejects_member_disabled_and_bad_id(monkeypatch):
    from sports.api_history_handoff import collect
    from sports.web import Request
    monkeypatch.setenv('SCOUT_NEW_SPORTS_IMPORT','1')
    assert collect(Request(path='/api/sports/admin/history/collect',role='member',method='POST'))[0]==403
    assert collect(Request(path='/api/sports/admin/history/collect',role='admin',query={'id':'../../test'}))[0]==400
    monkeypatch.setenv('SCOUT_NEW_SPORTS_IMPORT','0')
    assert collect(Request(path='/api/sports/admin/history/collect',role='admin',method='POST'))[0]==404


def test_history_credential_cannot_open_other_routes(monkeypatch,tmp_path):
    from sports import service
    from sports.tests.test_service import _get
    monkeypatch.setenv('SCOUT_NEW_SPORTS_IMPORT','1')
    monkeypatch.setenv('SPORTS_API','1')
    monkeypatch.setenv('SPORTS_TOKEN_SECRET','s'*40)
    monkeypatch.setenv('ADMIN_TOKEN','a'*40)
    monkeypatch.delenv('SPORT_HISTORY_COLLECTOR_TOKEN',raising=False)
    monkeypatch.setattr(handoff,'root',lambda:tmp_path/'spool')
    token=hmac.new(b'a'*40,b'sport-history-collector-v1',hashlib.sha256).hexdigest()
    headers={'X-Sport-History-Token':token}
    server=service.Server(('127.0.0.1',0),threads=2)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    try:
        port=server.server_address[1]
        route='/api/sports/admin/history/collect?id='+'0'*64
        assert _get(port,route,headers)[0]==200
        assert _get(port,route)[0]==401
        for other in ('/api/sports/admin/ops','/api/sports/offers','/api/sports/admin/hardrock/collect'):
            assert _get(port,other,headers)[0] in (401,403)
    finally:server.shutdown();server.server_close()


def test_new_credential_disabled_by_default(monkeypatch):
    monkeypatch.delenv('SCOUT_NEW_SPORTS_IMPORT',raising=False)
    from sports.api_history_handoff import authorized
    monkeypatch.setenv('SPORT_HISTORY_COLLECTOR_TOKEN','x'*40)
    assert not authorized({'X-Sport-History-Token':'x'*40})


def test_import_job_requires_flag_and_shares_history_lock(monkeypatch):
    from sports import scheduler
    monkeypatch.delenv('SCOUT_NEW_SPORTS_IMPORT',raising=False)
    assert 'new-sports-import' not in scheduler.default_jobs()
    monkeypatch.setenv('SCOUT_NEW_SPORTS_IMPORT','1')
    job=scheduler.default_jobs()['new-sports-import']
    assert job['locks']==('new-sports-history',)
    assert job['cap_mb']==100 and job['timeout_s']==90


def test_github_sender_waits_for_committed_receipt_and_resumes(tmp_path):
    from scripts.upload_sport_history import upload
    source=tmp_path/'runner'/'new_sports'/'mlb'/'history.db'
    store.append(source,[row(i,event=str(i)) for i in range(106)])
    directory=tmp_path/'spool';target=tmp_path/'serving'
    posted=[]
    def send(body=None,packet_id=None):
        if body is not None:
            posted.append(body['id']);handoff.flush(body,directory)
            return {'id':body['id'],'state':'accepted_not_committed'}
        handoff.drain(directory,target)
        return handoff.status(packet_id,directory)
    result=upload(tmp_path/'runner','mlb',send=send,pause=lambda _:None)
    assert result['state']=='caught_up' and result['uploaded']==106 and len(posted)==2
    assert records(source)==records(target/'mlb'/'history.db')
    again=upload(tmp_path/'runner','mlb',send=send,pause=lambda _:None)
    assert again['uploaded']==0 and len(posted)==2


def test_bad_receipt_never_advances_sender_cursor(tmp_path):
    from scripts.upload_sport_history import upload
    source=tmp_path/'new_sports'/'mlb'/'history.db';store.append(source,[row()])
    def send(**kw):return {'id':'0'*64,'state':'applied','rows':1}
    with pytest.raises(ValueError,match='receipt'):
        upload(tmp_path,'mlb',send=send,pause=lambda _:None)
    assert not (source.parent/'handoff-cursor.json').exists()


def test_sender_queues_window_before_waiting_for_worker(tmp_path):
    from scripts.upload_sport_history import upload
    source=tmp_path/'new_sports'/'mlb'/'history.db'
    store.append(source,[row(i,event=str(i)) for i in range(206)])
    posted=[];polls=[]
    def send(body=None,packet_id=None):
        if body is not None:
            posted.append(body)
            return {'state':'accepted_not_committed'}
        assert len(posted)==3
        polls.append(packet_id)
        saved=next(b for b in posted if b['id']==packet_id)
        return {'id':packet_id,'state':'applied','rows':len(handoff.decode(saved)['records'])}
    result=upload(tmp_path,'mlb',send=send,pause=lambda _:None)
    assert result['uploaded']==206 and len(polls)==3


def test_out_of_order_receipt_cannot_skip_uncommitted_packet(tmp_path,monkeypatch):
    from scripts import upload_sport_history as sender
    source=tmp_path/'new_sports'/'mlb'/'history.db'
    store.append(source,[row(i,event=str(i)) for i in range(106)])
    clock=[0];posted=[]
    monkeypatch.setattr(sender.time,'monotonic',lambda:clock[0])
    def send(body=None,packet_id=None):
        if body is not None:
            posted.append(body)
            if len(posted)==2:
                return {'id':body['id'],'state':'applied','rows':6}
            return {'state':'accepted_not_committed'}
        return {'id':packet_id,'state':'queued'}
    result=sender.upload(tmp_path,'mlb',seconds=10,send=send,
                         pause=lambda _:clock.__setitem__(0,clock[0]+2))
    assert len(posted)==2 and result['state']=='awaiting_commit'
    assert result['rowid']==0 and result['uploaded']==0
    assert not (source.parent/'handoff-cursor.json').exists()
    assert len(records(source))==106


@pytest.mark.parametrize('failure_on',['post','poll'])
def test_sender_recovers_transient_restart_without_skipping(tmp_path,failure_on):
    import urllib.error
    from scripts.upload_sport_history import upload
    source=tmp_path/'new_sports'/'mlb'/'history.db';store.append(source,[row()])
    directory=tmp_path/'spool';target=tmp_path/'serving';failed=[]
    def send(body=None,packet_id=None):
        if body is not None:handoff.flush(body,directory)
        stage='post' if body is not None else 'poll'
        if stage==failure_on and not failed:
            failed.append(stage)
            raise urllib.error.HTTPError('redacted',503,'restart',{},None)
        if body is not None:return {'state':'queued'}
        handoff.drain(directory,target)
        return handoff.status(packet_id,directory)
    result=upload(tmp_path,'mlb',send=send,pause=lambda _:None)
    assert result['state']=='caught_up' and result['uploaded']==1
    assert len(records(target/'mlb'/'history.db'))==1
    assert upload(tmp_path,'mlb',send=send)['uploaded']==0


def test_sender_outage_expires_without_advancing_cursor(tmp_path,monkeypatch):
    import urllib.error
    from scripts import upload_sport_history as sender
    source=tmp_path/'new_sports'/'mlb'/'history.db';store.append(source,[row()])
    clock=[0];calls=[]
    monkeypatch.setattr(sender.time,'monotonic',lambda:clock[0])
    def send(**kwargs):
        calls.append(1)
        raise urllib.error.HTTPError('redacted',503,'restart',{},None)
    result=sender.upload(tmp_path,'mlb',seconds=9,send=send,
        pause=lambda seconds:clock.__setitem__(0,clock[0]+seconds))
    assert result=={'state':'awaiting_commit','uploaded':0,'rowid':0}
    assert clock[0]==9 and len(calls)==3
    assert not (source.parent/'handoff-cursor.json').exists()
    assert len(records(source))==1


def test_sender_does_not_retry_bad_credentials(tmp_path):
    import urllib.error
    from scripts.upload_sport_history import upload
    source=tmp_path/'new_sports'/'mlb'/'history.db';store.append(source,[row()])
    def send(**kwargs):raise urllib.error.HTTPError('redacted',401,'auth',{},None)
    with pytest.raises(urllib.error.HTTPError):
        upload(tmp_path,'mlb',send=send,pause=lambda _:pytest.fail('must not retry'))
    assert not (source.parent/'handoff-cursor.json').exists()
