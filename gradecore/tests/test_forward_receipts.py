import json
from datetime import datetime, timedelta, timezone
import pytest
from gradecore.forward_receipts import IDENTITY, seal, evaluate
from scripts.cs2_peer_volume import predict

NOW=datetime.now(timezone.utc)
AT=(NOW-timedelta(minutes=1)).isoformat()
START=(NOW+timedelta(hours=1)).isoformat()
REGISTER=(NOW-timedelta(days=15)).isoformat()


def offers(n=5):
    return [dict(sport='cs2', market=dict(stat='kills',period='maps12',line_type='standard'),
                 player=dict(id=i+1,team='A'),event=dict(id='e',status='scheduled',id_kind='canonical',
                 best_of=3,start_utc=START,lock_utc=START),
                 offer=dict(platform='p',offer_id=str(i),revision='v',seen_at=AT,
                            over=dict(offered=True),under=dict(offered=True),line=33),
                 scout=dict(forecast_at=AT,projection=30,model_version='live')) for i in range(n)]


def test_independent_of_target_line():
    a=offers()
    a[0]['offer']['line']=19
    rows,_=predict(a,AT)
    assert rows[0]['candidate']==31.5 and '0' not in rows[0]['peers']
    for x in a[1:]:
        x['offer']['line']=100
    assert predict(a,AT)[0][0]['candidate']==32.4


@pytest.mark.parametrize('field,value',[('team','B'),('platform','X'),('period','map1'),
                                        ('line_type','demon'),('model_version','old'),
                                        ('seen_at',REGISTER),('seen_at',START),('offered',False)])
def test_scope(field,value):
    a=offers(4)
    for d in [*a[-1].values(),a[-1]['offer']['under']]:
        if isinstance(d,dict) and field in d:
            d[field]=value
    assert predict(a,AT)[0][0]['missing']=='under three teammates'


def test_duplicate():
    a=offers()
    a[0]['player']['id']=2
    assert all(r['candidate'] is None for r in predict(a,AT)[0])


def sample():
    return [dict(q,protocol='test') for q in predict(offers(),AT)[0]]


def test_immutable(tmp_path):
    p=tmp_path/'first'
    a=sample()
    sha=seal(a,p,registration=REGISTER)
    with pytest.raises(FileExistsError):
        seal(a,p,registration=REGISTER)
    assert evaluate(p,sha,[])[0]['pending']==5
    with pytest.raises(ValueError):
        evaluate(p,sha,[dict(a[0],status='played',actual=0,available=AT)])
    p.write_text('{}')
    with pytest.raises(ValueError):
        evaluate(p,sha,[])


@pytest.mark.parametrize('field,value',[('known',START),('start',AT),('actual',0),('baseline',False),
                                        ('candidate_over',.8),('revision',''),('candidate',float('nan'))])
def test_invalid(tmp_path,field,value):
    a=sample()
    a[1][field]=value
    with pytest.raises(ValueError):
        seal(a,tmp_path/'first',registration=REGISTER)


def trial(tmp_path,monkeypatch,probs=True):
    import gradecore.forward_receipts as fw
    class Clock(datetime):
        @classmethod
        def now(cls,tz):
            return NOW+timedelta(days=14)
    paths=[]; receipts=[]; results=[]
    for day in range(10):
        class Capture(datetime):
            @classmethod
            def now(cls,tz):
                return NOW+timedelta(days=day)
        monkeypatch.setattr(fw,'datetime',Capture)
        rows=[]
        for i in range(60):
            r=dict(sample()[0],event=str(day*60+i),issued=(NOW+timedelta(days=day)).isoformat(),
                   start=(NOW+timedelta(days=day,hours=1)).isoformat(),line=30.5,baseline=27,candidate=30)
            if probs:
                r.update(basis='decisive_published',candidate_over=.6 if i<30 else .4,
                         baseline_over=.2)
            rows.append(r)
            results.append(dict({k:r[k] for k in IDENTITY},line=r['line'],available=(NOW+timedelta(days=day+1)).isoformat(),
                                status='played',actual=31 if i%10 < (6 if i<30 else 4) else 30))
        paths.append(tmp_path/str(day))
        receipts.append(seal(rows,paths[-1],registration=REGISTER))
    monkeypatch.setattr(fw,'datetime',Clock)
    return paths,receipts,results


@pytest.mark.parametrize('probs',[False,True])
def test_forward_without_historical_win(tmp_path,monkeypatch,probs):
    paths,receipts,results=trial(tmp_path,monkeypatch,probs)
    out=evaluate(paths+paths,receipts+receipts,results)[0]
    assert out['played']==600 and out['projection_review']
    assert out['probability_review']==probs and not out['automatic_release']
    one_open=evaluate(paths,receipts,results[:-1])[0]                 # an unsettled forecast is counted, it blocks nothing
    assert one_open['pending']==1 and one_open['projection_review']
    with pytest.raises(ValueError):
        evaluate(paths,receipts,results+[results[0]])
    results[0]['revision']='other'
    with pytest.raises(ValueError):
        evaluate(paths,receipts,results)


@pytest.mark.parametrize('platform,id_in_board',[('prizepicks','pp:42'),('underdog','42')])
def test_read_only_results(tmp_path,platform,id_in_board):
    from scripts.cs2_peer_results import from_database, settled
    import sqlite3
    from contextlib import closing
    t=(NOW-timedelta(hours=3)).isoformat()
    forecast=dict(sample()[0],event='hltv:1234',platform=platform,offer=id_in_board,start=t)
    batch={'forecasts':[forecast]}
    detail=dict(source='hltv',hltv_match=1234,identity='canonical match',maps_used=[1,2],
                per_map=[[14,8],[12,5],[15,2]])
    p=dict(book=platform,market_id='42',player_id=1,line=33,prop='kills',scope='12',test=2,
           line_type='standard',status='settled',actual=26,result=json.dumps(detail),
           match_start=t,settled_at=AT)
    db=tmp_path/'picks #1.db'
    with closing(sqlite3.connect(db)) as con:
        con.execute('CREATE TABLE picks ('+','.join(p)+')')
        con.execute('INSERT INTO picks VALUES ('+','.join('?' for _ in p)+')',tuple(p.values()))
        con.commit()
    original=db.read_bytes()
    results,_=from_database(db,batch)
    assert results[0]['actual']==26 and results[0]['offer']==id_in_board
    assert db.read_bytes()==original
    for changed in [dict(scope='1'),dict(book='other'),dict(line=32),dict(actual=0),dict(test=1),
                    dict(result=json.dumps(dict(detail,maps_used=[1,3]))),dict(result='bad'),
                    dict(player_id=9),dict(match_start=None),dict(market_id=41)]:
        assert not settled(batch,[dict(p,**changed)])[0]
    assert not settled(batch,[p,dict(p,status='void',actual=None)])[0]
