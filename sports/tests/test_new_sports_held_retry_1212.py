"""nsx-held-1212: with SCOUT_NEW_SPORTS_HELD_RETRY=1 (default OFF: it adds PrizePicks sends) a held PrizePicks read
(shared hold / 429 pause in force, NOTHING sent) retries when the hold ends, not 300 s later (= the member quote TTL).
Real 429 / 403 / other failures keep their schedule exactly. nsx-empty-1212: PrizePicks-only 15 min empty backoff."""
import json
from datetime import datetime
from pathlib import Path
import pytest
from sports import net
from sports.new_sports import capture_health,quotes

FIX=Path(__file__).parent/'fixtures/new_sports_1210'
NOW=datetime.fromisoformat('2026-12-10T00:00:00+00:00').timestamp()
URL='https://partner-api.prizepicks.com/projections'


def _due(root,sport='cbb'):
    with quotes.sqlite3.connect(root/'quote-jobs.db') as con:
        return con.execute('SELECT due FROM jobs WHERE sport=?',(sport,)).fetchone()[0]


@pytest.fixture(autouse=True)
def _held_on(monkeypatch):
    monkeypatch.setenv('SCOUT_NEW_SPORTS_HELD_RETRY','1')
    # pp-sched-1212: these pin the earlier schedule (= the SCOUT_NEW_SPORTS_PP_SCHED=0 rollback); the budgeted
    # deadline schedule has its own tests (test_new_sports_pp_sched_1212.py)
    monkeypatch.setenv('SCOUT_NEW_SPORTS_PP_SCHED','0')


def _tick_failing(root,exc,monkeypatch):
    monkeypatch.setattr(quotes,'record_quote_history',lambda *a,**kw:{'state':'ok'})
    return quotes.tick(root,now=NOW,reader=lambda sport:(_ for _ in ()).throw(exc))


def test_held_read_retries_at_hold_end_not_member_ttl(tmp_path,monkeypatch):
    r=_tick_failing(tmp_path,net.HttpError(429,URL,'',not_before=NOW+17,held=True),monkeypatch)
    assert r['status']=='retry_scheduled' and r['sport']=='cbb'
    assert r['error']=='HttpError held'                       # never reported as a provider 429
    assert _due(tmp_path)==NOW+18 and r['retry_at']==NOW+18   # hold end (+1 s), far inside the 300 s TTL


def test_underdog_held_read_keeps_its_old_schedule(tmp_path,monkeypatch):
    """Scope: PrizePicks capture only (the shared PP pause). Underdog's own holds are unchanged."""
    monkeypatch.setattr(quotes,'record_quote_history',lambda *a,**kw:{'state':'ok'})
    exc=net.HttpError(429,'https://api.underdogfantasy.com/x','',not_before=NOW+17,held=True)
    r=quotes.tick(tmp_path,now=NOW,platform='underdog',reader=lambda sport:(_ for _ in ()).throw(exc))
    with quotes.sqlite3.connect(tmp_path/'underdog-quote-jobs.db') as con:
        due=con.execute('SELECT due FROM jobs WHERE sport=?',(r['sport'],)).fetchone()[0]
    assert due==NOW+300 and r['error']=='HttpError HTTP 429'


def test_held_read_honours_a_long_retry_after(tmp_path,monkeypatch):
    r=_tick_failing(tmp_path,net.HttpError(429,URL,'',not_before=NOW+1200,held=True),monkeypatch)
    assert _due(tmp_path)==NOW+1201 and r['error']=='HttpError held'


@pytest.mark.parametrize('exc,due,error',[
    (net.HttpError(429,URL,''),NOW+300,'HttpError HTTP 429'),                    # real 429, no Retry-After
    (net.HttpError(429,URL,'',not_before=NOW+900),NOW+900,'HttpError HTTP 429'), # real 429 with Retry-After
    (net.HttpError(403,URL,''),NOW+3600,'HttpError HTTP 403'),
    (ValueError('bad body'),NOW+300,'ValueError'),
])
def test_real_failures_keep_their_schedule(tmp_path,monkeypatch,exc,due,error):
    r=_tick_failing(tmp_path,exc,monkeypatch)
    assert _due(tmp_path)==due and r['error']==error


@pytest.mark.parametrize('value',[None,'0'])
def test_default_off_and_rollback_keep_old_held_delay(tmp_path,monkeypatch,value):
    if value is None:monkeypatch.delenv('SCOUT_NEW_SPORTS_HELD_RETRY',raising=False)
    else:monkeypatch.setenv('SCOUT_NEW_SPORTS_HELD_RETRY',value)
    r=_tick_failing(tmp_path,net.HttpError(429,URL,'',not_before=NOW+17,held=True),monkeypatch)
    assert _due(tmp_path)==NOW+300 and r['error']=='HttpError HTTP 429'


def test_held_sport_is_first_in_line_once_the_hold_ends(tmp_path,monkeypatch):
    """The held sport keeps its turn: after the hold (and the job's own 30 s pace) it is read before sports due later."""
    _tick_failing(tmp_path,net.HttpError(429,URL,'',not_before=NOW+17,held=True),monkeypatch)
    with quotes.sqlite3.connect(tmp_path/'quote-jobs.db') as con:     # the others were read recently (due in 120 s)
        con.execute("UPDATE jobs SET due=? WHERE sport!='cbb'",(NOW+120,))
    body=json.loads((FIX/'pp_cbb.json').read_text())
    seen=[]
    def ok(sport):
        seen.append(sport)
        if sport!='cbb':raise net.HttpError(503,URL,'')
        return body
    r=quotes.tick(tmp_path,now=NOW+30,reader=ok)
    assert seen==['cbb'] and r['status']=='captured' and r['offers']>0


def test_capture_health_reports_counts_and_member_ttl(tmp_path):
    env={'SCOUT_NEW_SPORTS_PRIZEPICKS':'1'}
    (tmp_path/'cbb').mkdir()
    (tmp_path/'cbb/quote-status.json').write_text(json.dumps({'status':'captured','sport':'cbb','offers':3,'received':4,
        'excluded':{'alternate_line':1},'history_error':None,'checked_at':NOW-337}))
    (tmp_path/'cfb').mkdir()
    (tmp_path/'cfb/quote-status.json').write_text(json.dumps({'status':'retry_scheduled','sport':'cfb',
        'error':'HttpError held','retry_at':NOW+10,'checked_at':NOW-5}))
    rows={r['sport']:r for r in capture_health.status(tmp_path,env=env,now=NOW)}
    cbb,cfb=rows['cbb'],rows['cfb']
    assert cbb['state']=='fresh' and cbb['over_member_ttl'] is True          # state/alerts unchanged, gap now visible
    assert (cbb['received'],cbb['offers'],cbb['excluded'])==(4,3,{'alternate_line':1})
    assert cfb['state']=='provider_retry' and cfb['error']=='HttpError held' and 'over_member_ttl' not in cfb
    assert capture_health.alerts([cbb])==[]


def _tick_empty(root,now):
    return quotes.tick(root,now=now,reader=lambda sport:{'data':[]})


def test_second_empty_answer_in_a_row_backs_off_15_min(tmp_path,monkeypatch):
    monkeypatch.setattr(quotes,'record_quote_history',lambda *a,**kw:{'state':'ok'})
    assert _tick_empty(tmp_path,NOW)['sport']=='cbb' and _due(tmp_path)==NOW+300      # first empty: 5 min, as before
    with quotes.sqlite3.connect(tmp_path/'quote-jobs.db') as con:
        con.execute("UPDATE jobs SET due=? WHERE sport!='cbb'",(NOW+99999,))
    assert _tick_empty(tmp_path,NOW+300)['sport']=='cbb' and _due(tmp_path)==NOW+300+900


def test_empty_after_lines_or_failure_keeps_five_minutes(tmp_path,monkeypatch):
    monkeypatch.setattr(quotes,'record_quote_history',lambda *a,**kw:{'state':'ok'})
    body=json.loads((FIX/'pp_cbb.json').read_text())
    assert quotes.tick(tmp_path,now=NOW,reader=lambda sport:body)['status']=='captured'
    with quotes.sqlite3.connect(tmp_path/'quote-jobs.db') as con:
        con.execute("UPDATE jobs SET due=? WHERE sport!='cbb'",(NOW+99999,))
        con.execute("UPDATE jobs SET due=? WHERE sport='cbb'",(NOW+40,))
    _tick_empty(tmp_path,NOW+40);assert _due(tmp_path)==NOW+40+300                    # lines -> empty: 5 min
    with quotes.sqlite3.connect(tmp_path/'quote-jobs.db') as con:
        con.execute("UPDATE jobs SET due=? WHERE sport='cbb'",(NOW+80,))
    quotes.tick(tmp_path,now=NOW+80,reader=lambda sport:(_ for _ in ()).throw(net.HttpError(503,URL,'')))
    with quotes.sqlite3.connect(tmp_path/'quote-jobs.db') as con:
        con.execute("UPDATE jobs SET due=? WHERE sport='cbb'",(NOW+120,))
    _tick_empty(tmp_path,NOW+120);assert _due(tmp_path)==NOW+120+300                  # failure is not 'empty'


def test_empty_backoff_rollback(tmp_path,monkeypatch):
    monkeypatch.setenv('SCOUT_NEW_SPORTS_EMPTY_BACKOFF','0')
    monkeypatch.setattr(quotes,'record_quote_history',lambda *a,**kw:{'state':'ok'})
    _tick_empty(tmp_path,NOW)
    with quotes.sqlite3.connect(tmp_path/'quote-jobs.db') as con:
        con.execute("UPDATE jobs SET due=? WHERE sport!='cbb'",(NOW+99999,))
    _tick_empty(tmp_path,NOW+300);assert _due(tmp_path)==NOW+600


def test_underdog_empty_answers_keep_five_minutes(tmp_path,monkeypatch):
    monkeypatch.setattr(quotes,'record_quote_history',lambda *a,**kw:{'state':'ok'})
    first=quotes.tick(tmp_path,now=NOW,platform='underdog',reader=lambda sport:{'over_under_lines':[],'appearances':[],'players':[],'games':[]})
    sport=first['sport']
    with quotes.sqlite3.connect(tmp_path/'underdog-quote-jobs.db') as con:
        con.execute("UPDATE jobs SET due=? WHERE sport!=?",(NOW+99999,sport))
    quotes.tick(tmp_path,now=NOW+300,platform='underdog',reader=lambda s:{'over_under_lines':[],'appearances':[],'players':[],'games':[]})
    with quotes.sqlite3.connect(tmp_path/'underdog-quote-jobs.db') as con:
        assert con.execute('SELECT due FROM jobs WHERE sport=?',(sport,)).fetchone()[0]==NOW+600


def _status(root,sport,age,name='quote-status.json',**kw):
    (root/sport).mkdir(exist_ok=True)
    (root/sport/name).write_text(json.dumps({'status':'captured','sport':sport,'received':0,'offers':0,'excluded':{},
                                              'history_error':None,'checked_at':NOW-age,**kw}))


def test_backed_off_empty_pp_league_stays_empty_not_stale(tmp_path):
    """The 900 s backoff must not flip off-season PrizePicks rows to 'stale' (+ a warn alert) after 600 s."""
    env={'SCOUT_NEW_SPORTS_PRIZEPICKS':'1','SCOUT_NEW_SPORTS_UNDERDOG':'1'}
    _status(tmp_path,'mlb',899);_status(tmp_path,'wnba',899,name='underdog-quote-status.json')
    rows={(r['platform'],r['sport']):r for r in capture_health.status(tmp_path,env=env,now=NOW)}
    assert rows[('prizepicks','mlb')]['state']=='empty' and capture_health.alerts([rows[('prizepicks','mlb')]])==[]
    assert rows[('underdog','wnba')]['state']=='stale'                  # Underdog keeps the 5 min recheck and 600 s limit
    _status(tmp_path,'mlb',capture_health.EMPTY_LIMIT_S+1)
    assert {r['sport']:r for r in capture_health.status(tmp_path,env=env,now=NOW)}['mlb']['state']=='stale'
    assert capture_health.EMPTY_LIMIT_S>quotes.EMPTY_BACKOFF_S+180     # margin for queue / pacing lateness
    env['SCOUT_NEW_SPORTS_EMPTY_BACKOFF']='0';_status(tmp_path,'mlb',610)
    assert {r['sport']:r for r in capture_health.status(tmp_path,env=env,now=NOW)}['mlb']['state']=='stale'


def test_member_ttl_constant_matches_member_and_excluded_drops_bools(tmp_path):
    import re
    src=(Path(quotes.__file__).parent/'member.py').read_text(encoding='utf-8')
    assert int(re.search(r'^QUOTE_MAX_AGE_S\s*=\s*(\d+)',src,re.M)[1])==capture_health.MEMBER_TTL_S
    _status(tmp_path,'cbb',10,received=4,offers=3,excluded={'alternate_line':1,'weird':True})
    row={r['sport']:r for r in capture_health.status(tmp_path,env={'SCOUT_NEW_SPORTS_PRIZEPICKS':'1'},now=NOW)}['cbb']
    assert row['excluded']=={'alternate_line':1} and row['over_member_ttl'] is False
