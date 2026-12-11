import copy
import json
from datetime import datetime,timezone
from pathlib import Path
import pytest
from sports.new_sports import offers,quotes
from sports import net

FIX=Path(__file__).parent/'fixtures/new_sports_1210'
AT='2026-12-10T00:00:00+00:00'


@pytest.mark.parametrize('sport',['nhl','cbb','cfb','valorant','cod'])
def test_real_offer_fixtures_keep_exact_market_and_standard_lines(sport):
    body=json.loads((FIX/f'pp_{sport}.json').read_text())
    result=offers.prizepicks(body,sport,AT)
    assert result['offers']
    assert all(o['sport']==sport and o['variant']=='standard' and o['sides'] for o in result['offers'])
    assert all(o['player_id'].startswith(sport+':prizepicks:') for o in result['offers'])
    assert result['received']==len(body['data'])


def test_esports_conflicting_duration_combo_and_wrong_league_refused():
    assert offers.period('valorant','MAPS 1-2 Kills','MAP 3')==(None,None)
    assert offers.period('cod','MAPS 1-2 Kills (Combo)','MAPS 1-2')==(None,None)
    assert offers.period('valorant','MAP 3 Kills','MAP 3')==('kills','map3')
    body=json.loads((FIX/'pp_valorant.json').read_text())
    for p in body['data']:p['relationships']['league']['data']['id']='145'
    assert not offers.prizepicks(body,'valorant',AT)['offers']


def test_cod_opponent_has_exact_period_suffix_removed():
    body=json.loads((FIX/'pp_cod.json').read_text())
    result=offers.prizepicks(body,'cod',AT)
    assert any(o['opponent']=='TOR' and o['source_description']=='TOR MAPS 1-2' for o in result['offers'])


def test_unknown_side_quarantined_and_revision_changes_with_line():
    body=json.loads((FIX/'pp_nhl.json').read_text())
    first=offers.prizepicks(body,'nhl',AT)['offers'][0]
    p=next(p for p in body['data'] if p['id']==first['offer_id'])
    p['attributes']['line_score']+=1
    changed=next(o for o in offers.prizepicks(body,'nhl',AT)['offers'] if o['offer_id']==first['offer_id'])
    assert first['revision']!=changed['revision']
    p['attributes']['allowed_wager_types']='not_a_wager'
    assert not any(o['offer_id']==first['offer_id'] for o in offers.prizepicks(body,'nhl',AT)['offers'])


def test_quote_worker_keeps_last_good_timestamp_on_failure(tmp_path,monkeypatch):
    now=datetime.fromisoformat(AT).timestamp()
    body=json.loads((FIX/'pp_cbb.json').read_text())
    monkeypatch.setattr(quotes,'record_quote_history',lambda *a,**kw:{'state':'ok'})
    first=quotes.tick(tmp_path,now=now,reader=lambda sport:body)
    assert first['status']=='captured' and first['sport']=='cbb'
    path=tmp_path/'cbb/offers.json';original=path.read_bytes()
    with quotes.sqlite3.connect(tmp_path/'quote-jobs.db') as con:
        con.execute('UPDATE jobs SET due=?',(now+99999,))
        con.execute("UPDATE jobs SET due=? WHERE sport='cbb'",(now,))
    def fail(sport):raise net.HttpError(429,'https://example.invalid','',not_before=now+600)
    second=quotes.tick(tmp_path,now=now+100,reader=fail)
    assert second['status']=='retry_scheduled' and second['retry_at']==now+600
    assert path.read_bytes()==original and not json.loads(original)['member_ready']


def test_quote_history_failure_is_not_reported_as_healthy(tmp_path,monkeypatch):
    body=json.loads((FIX/'pp_cbb.json').read_text())
    monkeypatch.setattr(quotes,'record_quote_history',lambda *a,**kw:{'state':'paused_at_cap'})
    result=quotes.tick(tmp_path,now=datetime.fromisoformat(AT).timestamp(),reader=lambda sport:body)
    assert result['history_error']=='quote_history_paused_at_cap'
    with quotes.sqlite3.connect(tmp_path/'quote-jobs.db') as con:
        assert con.execute("SELECT error FROM jobs WHERE sport='cbb'").fetchone()[0]==result['history_error']


def test_real_quote_history_writer_saves_exact_offered_scope(tmp_path):
    body=json.loads((FIX/'pp_cbb.json').read_text())
    result=quotes.tick(tmp_path,now=datetime.fromisoformat(AT).timestamp(),reader=lambda sport:body)
    assert result['history_error'] is None
    with quotes.sqlite3.connect(tmp_path/'cbb/quotes.db') as con:
        rows=[json.loads(r[0]) for r in con.execute('SELECT payload FROM revisions')]
    assert rows and all(r['scope']=='full_game' and r['sport']=='cbb' for r in rows)


def test_manual_repeated_ticks_obey_durable_pacing_across_sports(tmp_path,monkeypatch):
    now=datetime.fromisoformat(AT).timestamp();calls=[]
    monkeypatch.setattr(quotes,'record_quote_history',lambda *a,**kw:{'state':'ok'})
    def reader(sport):calls.append(sport);return {'data':[]}
    assert quotes.tick(tmp_path,now=now,reader=reader)['status']=='captured'
    assert quotes.tick(tmp_path,now=now+1,reader=reader)['status']=='paced'
    assert calls==['cbb']
    assert quotes.tick(tmp_path,now=now+30,reader=reader)['sport']=='cfb'


def test_recovered_quote_archive_retries_after_five_minutes(tmp_path,monkeypatch):
    from sports import expansion_board as board
    board.ensure_quote_history(tmp_path,'cbb')
    board._write_status(tmp_path,{'archive':{'error':'previous initialization failure','ran_at_epoch':100}})
    monkeypatch.setattr(board.time,'time',lambda:401)
    result=board.record_quote_history(tmp_path,[],AT,budget_s=3)
    assert result['state']=='ok' and 'error' not in result['archive']


def test_empty_market_is_rechecked_in_five_minutes(tmp_path,monkeypatch):
    now=datetime.fromisoformat(AT).timestamp()
    monkeypatch.setattr(quotes,'record_quote_history',lambda *a,**kw:{'state':'ok'})
    assert quotes.tick(tmp_path,now=now,reader=lambda sport:{'data':[]})['sport']=='cbb'
    with quotes.sqlite3.connect(tmp_path/'quote-jobs.db') as con:
        due=con.execute("SELECT due FROM jobs WHERE sport='cbb'").fetchone()[0]
        assert due==now+300
        con.execute("UPDATE jobs SET due=? WHERE sport!='cbb'",(now+9999,))
    body=json.loads((FIX/'pp_cbb.json').read_text())
    result=quotes.tick(tmp_path,now=due,reader=lambda sport:body)
    assert result['status']=='captured' and result['offers']>0
