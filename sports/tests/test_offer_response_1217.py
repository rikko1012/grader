"""Only real raw, two-sided first offers can receive these two private forecasts."""
from copy import deepcopy
import json
from types import SimpleNamespace as NS

import pytest
from forecast_feedback import offer_response as model
from sports.model import fwdrec as f

ISSUE = '2026-12-18T01:32:00Z'
START = '2026-12-18T02:00:00Z'
STATS = [(sport, key.partition('@')[0]) for sport in model.FIT['models']
         for key in model.FIT['models'][sport]]


def setup(sport='nba', stat='points', app='underdog'):
    ref = next(k.partition('@')[2] for k in model.FIT['models'][sport] if k.startswith(stat+'@'))
    base = dict(league=sport, event_id='e', player_id='a', stat=stat, scope='full_game', line=14.)
    o = NS(**base, platform=app, offer_id=7, promotional=False, source_updated_at=ISSUE,
           listed_time_kind='start', listed_start_utc=START, availability='open',
           variant='standard' if app=='prizepicks' else 'balanced',
           sides=[NS(side=k, offered=True, multiplier=m if app=='underdog' else None)
                  for k,m in [('over',1.07),('under',0.94)]])
    b = NS(**base, projection_mean=15., forecast_at=ISSUE, model_version='sm-1', artifact_version=ref,
           offer_snapshot_ids=('exact',), forecast_id='f', reason_codes=('statistical_only',),
           p_over=.54, p_under=.36, p_push=.10)
    row = dict(sport=sport, stat=stat, event='e', player='a', period='full_game', environment='production',
               protocol=model.op.PROTOCOL, first_observation=True, platform=app, offer='7', line=14.,
               baseline=15., version=ref, baseline_forecast_id='f', forecast_at=ISSUE,
               raw_baseline_over=.6, raw_baseline_push=.1, start=START, known=ISSUE, issued=ISSUE,
               offer_record_id='exact', baseline_at=ISSUE, **f._quote(o))
    return row,o,b


@pytest.mark.parametrize('sport,stat',STATS)
@pytest.mark.parametrize('app',['underdog','prizepicks'])
def test_sealed_estimate_has_both_models_but_no_vote_or_new_refresh(sport,stat,app):
    row,o,b = setup(sport,stat,app)
    before = deepcopy(row)
    c = {}
    extra = f._offer_diagnostic(row,o,b,c)
    assert c == {'offer_response':1}
    assert extra['offer_response']==model.predict(row,o,b)
    assert row==before and f._forecast_content(extra)==f._forecast_content(row)
    assert set(extra) - set(row) == {'offer_response'}
    assert extra['offer_response']['version']==model.VERSION
    assert extra['offer_response']['conditional'] is True
    r = extra['offer_response']
    for k in ['terms','native']:
        assert set(r[k])=={'point','over'} and 0<r[k]['over']<1 and r[k]['point']>=0
    assert r['native']!=r['terms']
    json.dumps(r, allow_nan=False)


@pytest.mark.parametrize('what,name,value',[
    (0,'sport','nfl'),(0,'protocol','prior'),(0,'first_observation',False),(0,'environment','local'),
    (0,'player','b'),(0,'event','other'),(0,'stat','threes'),(0,'line',14.5),(0,'period','quarter'),
    (0,'platform','other'),(0,'variant','goblin'),(0,'offer','8'),(0,'version','old'),
    (0,'issued',START),(0,'known',START),(0,'baseline_at',START),(0,'baseline',18.),
    (0,'baseline_forecast_id','prior'),(0,'raw_baseline_over',.54),(0,'raw_baseline_push',0.),
    (1,'listed_start_utc',ISSUE),(1,'promotional',True),(1,'availability','stale'),
    (1,'source_updated_at',START),(1,'variant','demon'),(2,'scope','first_half'),
    (2,'reason_codes',('statistical_only','mi-1')),(2,'reason_codes',('statistical_only','cal-mi')),
    (2,'p_push',1.),(2,'p_under',float('nan')),(2,'offer_snapshot_ids',('other',)),
    (2,'model_version','other'),(2,'forecast_at',START)])
def test_exact_guards(what,name,value):
    a = setup()
    if not what:
        a[0][name] = value
    else:
        setattr(a[what],name,value)
    assert model.predict(*a) is None


def test_offer_clocks_unavailable_side_price_controls_and_switch(monkeypatch):
    row,o,b = setup()
    o.sides[0].offered=False
    assert model.predict(row,o,b) is None
    o.sides[0].offered=True
    o.sides[1].multiplier=.84
    assert model.predict(row,o,b) is None
    row.update(f._quote(o))
    assert model.predict(row,o,b)['terms']!=model.predict(*setup())['terms']
    for k in ('issued','known','forecast_at','baseline_at'):
        row[k] = '2026-12-16T05:15:02Z'
    b.forecast_at=o.source_updated_at=row['issued']
    row.update(f._quote(o))
    assert model.predict(row,o,b) is None
    monkeypatch.setenv('SCOUT_OFFER_RESPONSE_NBA','0')
    assert model.predict(*setup()) is None
    assert model.predict(*setup('nfl','pass_yds')) is not None


def test_bad_trial_never_stops_primary_pair(monkeypatch):
    row,o,b = setup()
    monkeypatch.setattr(model,'predict',lambda *_:1/0)
    c = {}
    extra=f._offer_diagnostic(row,o,b,c)
    assert c=={'offer_response_errors':1} and extra['offer_response_error']=='ZeroDivisionError'
    assert f._forecast_content(row)==f._forecast_content(extra)
