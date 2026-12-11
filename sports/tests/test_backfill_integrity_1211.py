import sqlite3
import pytest
from scripts.backfill_integrity import inspect


def test_inventory_checks_history_without_changing_rows(tmp_path):
    path=tmp_path/'history.db'
    with sqlite3.connect(path) as con:
        con.execute('CREATE TABLE results(id INTEGER PRIMARY KEY,value INTEGER)')
        con.execute('INSERT INTO results VALUES(1,12)')
    result=inspect(tmp_path)
    assert result['database_count']==1
    assert result['files'][0]['tables']=={'results':1}
    assert len(result['files'][0]['sha256'])==64
    with sqlite3.connect(path) as con:assert con.execute('SELECT * FROM results').fetchall()==[(1,12)]


def test_bad_database_cannot_be_saved_as_resume_state(tmp_path):
    (tmp_path/'history.db').write_text('broken')
    with pytest.raises(ValueError,match='header'):inspect(tmp_path)

@pytest.mark.parametrize('sport,report,expected',[
    ('nba',{'nba:2027:2':{'errors':1,'stored':0,'have':0}},'failed'),
    ('nfl',{'nfl:2026:2':{'errors':0,'stored':0,'have':0}},'collected'),
    ('nba',{'budget':'left'},'idle'),
    ('soccer',{'records':0,'errors':['TimeoutError'],'storage':'ok'},'failed'),
    ('tennis',{'records':12,'errors':['TimeoutError'],'storage':'ok'},'collected'),
    ('cod',{'status':'collected','errors':[{'reason':'missing'}],'new_rows':0},'failed'),
    ('mlb',{'status':'collected','errors':[],'new_rows':0},'collected'),
    ('nhl',{'status':'retry_scheduled'},'failed')])
def test_runner_does_not_call_source_failures_success(sport,report,expected):
    from scripts.github_sport_backfill import outcome
    assert outcome(sport,report)==expected
