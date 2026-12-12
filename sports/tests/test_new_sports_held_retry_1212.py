"""nsx-held-1212: a held PrizePicks read (shared hold / 429 pause in force, NOTHING sent) retries when the hold ends,
not 300 s later (= the member quote TTL). Real 429 / 403 / other failures keep their schedule exactly."""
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


def test_rollback_restores_old_held_delay(tmp_path,monkeypatch):
    monkeypatch.setenv('SCOUT_NEW_SPORTS_HELD_RETRY','0')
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
