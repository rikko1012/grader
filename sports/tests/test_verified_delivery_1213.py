"""Exercise the exact retry paths from GitHub jobs, offline and isolated."""
import json
from datetime import datetime, timezone, timedelta

import pytest
import requests

from scripts import github_sport_backfill as worker, upload_sport_history as sender
from sports.new_sports import automatic, collect, store
from sports.tests.test_new_sport_import import row

NOW=datetime(2026,12,13,4,tzinfo=timezone.utc)
ID="2026020520"


@pytest.mark.parametrize("exc", [requests.ReadTimeout(), requests.exceptions.ChunkedEncodingError()])
def test_timeout_retries_exact_source_at_most_once_in_small_github_batch(monkeypatch,exc):
    monkeypatch.setenv("GITHUB_ACTIONS","true")
    client=collect.Client(6)
    sent=[]
    def slow(url):
        sent.append(url)
        if len(sent)!=2:
            raise exc
        return "ok"
    monkeypatch.setattr(client,"_read",slow)
    monkeypatch.setattr(collect.time,"sleep",lambda n:None)
    assert client.get("same")=="ok"
    with pytest.raises(type(exc)):
        client.get("other")
    assert sent==["same","same","other"]


@pytest.mark.parametrize("code",[403,404,429,503])
def test_block_or_retry_after_goes_straight_to_durable_cooldown(monkeypatch,code):
    monkeypatch.setenv("GITHUB_ACTIONS","true")
    client=collect.Client(6)
    calls=[]
    def blocked(url):
        calls.append(1)
        r=requests.Response()
        r.status_code=code
        if code==503:
            r.headers["Retry-After"]="90"
        raise requests.HTTPError(response=r)
    monkeypatch.setattr(client,"_read",blocked)
    with pytest.raises(requests.HTTPError):
        client.get("source")
    assert len(calls)==1


def test_same_missing_games_must_actually_have_boxes():
    pending=worker.Gaps()
    missing={"status":"collected","errors":[{"event":v,"reason":"completed_event_without_stats"} for v in (ID,"12")]}
    pending.update("nhl",missing,"degraded")
    pending.update("nhl",{"status":"idle"},"idle")
    pending.update("mlb",{"status":"collected","verified_events":[ID]},"collected")
    assert pending.recovered==0 and pending.pending()==["12",ID]
    pending.update("nhl",{"status":"collected","verified_events":["12","unrelated"]},"collected")
    assert pending.recovered==0 and pending.pending()==[ID]
    pending.update("nhl",{"status":"collected","verified_events":[ID]},"collected")
    assert pending.recovered==1 and pending.pending()==[]
    pending.update("nhl",{"status":"collected","verified_events":[ID]},"collected")
    assert pending.recovered==1


def test_nhl_late_box_survives_restart_and_keeps_original_clock(tmp_path):
    path=tmp_path/"nhl"/"history.db"
    stamp=(NOW-timedelta(minutes=10)).isoformat()
    for eid in (ID,"not-an-event"):
        store.coverage(path,eid,stamp,0)
    store.coverage(path,"2026020521",NOW.isoformat(),0)
    with automatic.connect(tmp_path) as db:
        automatic.seed(db,NOW.date(),NOW.timestamp())
        db.execute('UPDATE jobs SET due=?',(NOW.timestamp()+5000,))
    class Client:
        def get(self,url):
            if "goalie/summary" in url:
                return '{"data":[],"total":0}'
            assert url.endswith("/"+ID+"/boxscore")
            return json.dumps({"id":ID,"gameState":"OFF","startTimeUTC":"2026-12-13T00:00:00Z",
                "homeTeam":{"id":14},"awayTeam":{"id":18},
                "playerByGameStats":{"homeTeam":{"forwards":[{"playerId":1,"name":{"default":"Skater"},
                   "position":"C","toi":"20:00","goals":0,"assists":2,"points":2}]}}})
    def collect_again(*a,**kw):
        return collect.collect(*a,client=Client(),**kw)
    result=automatic.tick(tmp_path,now=NOW.timestamp(),sport="nhl",catch_up=True,collector=collect_again)
    assert result["kind"]=="late_boxes" and result["verified_events"]==[ID] and result["new_rows"]==1
    assert not collect.hockey_gaps(tmp_path,NOW.timestamp())
    assert store.history(path,"nhl","nhl:nhl:1")[0]["stats"]["goals"]==0


def test_restart_before_spool_only_resends_exact_packet(monkeypatch,tmp_path):
    source=tmp_path/"new_sports"/"mlb"/"history.db"
    store.append(source,[row()])
    sent=[]
    clock=[0]
    monkeypatch.setattr(sender.time,"monotonic",lambda:clock[0])
    def send(body=None,packet_id=None):
        if body is not None:
            sent.append(body)
            return {"state":"accepted_not_committed"}
        return {"state":"applied" if len(sent)>1 else "not_received","id":packet_id,"rows":1}
    def pause(seconds):
        clock[0]+=seconds
    result=sender.upload(tmp_path,"mlb",seconds=24,send=send,pause=pause)
    assert result["state"]=="caught_up" and result["uploaded"]==1 and len(sent)==2 and sent[0]==sent[1]


def test_recovery_continuation_cannot_skip_a_split_cursor(monkeypatch,tmp_path):
    path=tmp_path/"new_sports"/"cfb"/"splits"/"history.db"
    path.parent.mkdir(parents=True)
    path.touch()
    calls=[]
    def send(root,sport,seconds,**kw):
        calls.append((sport,kw.get("supplement")))
        return {"state":"awaiting_commit" if kw.get("supplement") else "caught_up","uploaded":22}
    monkeypatch.setattr(sender,"upload",send)
    result=sender.upload_all(tmp_path,"cfb",2700)
    assert result["state"]=="awaiting_commit" and result["splits"]["uploaded"]==22
    assert calls==[("cfb",None),("cfb",True)]
