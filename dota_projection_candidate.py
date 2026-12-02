"""Immutable candidate forecasts using the existing shared grading policy.

Research-only: no public letter, stake, or tracking authorization is produced.
"""
from dataclasses import asdict
import json
import sqlite3
from dota_projection import History, digest, timestamp, number
from dota_projection_fit import distribution
from gradecore.adapters import SavedProjection
from gradecore.contracts import Offer, Prediction
from gradecore.engine import assess
from dota_history import scope_numbers


def stat_key(label):
    label=label.casefold()
    if 'fantasy' in label: return None
    if 'kills' in label and 'assists' in label: return 'kills_assists'
    if 'kills' in label: return 'kills'
    if 'assists' in label: return 'assists'
    if 'deaths' in label: return 'deaths'
    return None


def project(record, fixture, history, bundle, as_of):
    """Caller supplies an identity-checked fixture; refuse weak or late matches."""
    at=timestamp(as_of); start=timestamp(record['event']['start_utc'])
    if at>=start or abs((timestamp(fixture['started_at'])-start).total_seconds())>900:
        raise ValueError('started or unmatched fixture')
    pid=record['player'].get('source_id')
    players=fixture['players']
    found=[p for p in players if str(p['player_id'])==str(pid)]
    if len(found)!=1 or len(players)!=10 or len({p['player_id'] for p in players})!=10:
        raise ValueError('complete unique roster required')
    p=found[0]
    own=[q for q in players if q['team_id']==p['team_id']]
    opp=[q for q in players if q['team_id']!=p['team_id']]
    if len(own)!=5 or len(opp)!=5 or len({q['team_id'] for q in opp})!=1:
        raise ValueError('invalid opposing team')
    if any(q.get('role') not in range(1,6) for q in players):
        raise ValueError('roster roles unavailable')
    if timestamp(fixture['observed_at'])>at:
        raise ValueError('future roster')
    # V1 trained pre-draft; do not serve confirmed hero features it never trained on.
    pre=lambda q:{k:v for k,v in q.items() if k not in ('hero_id','hero','lane','lane_confirmed')}
    facts=history.features(pre(p),list(map(pre,own)),list(map(pre,opp)),as_of,fixture['series_id'])
    if facts['sample_maps']<5: raise ValueError('insufficient player history')
    key=stat_key(record['market']['stat'])
    forecast=distribution(bundle['artifact'],facts,bundle['residuals'],scope_numbers(record['market']['period']),key,record['offer']['line'])
    identity={k:record[k] for k in ('sport','key')}
    identity.update(offer_id=record['offer']['offer_id'],revision=record['offer']['revision'],
                    event_id=record['event']['id'],player_id=record['player']['id'],
                    stat=record['market']['stat'],scope=record['market']['period'],line=record['offer']['line'])
    result={**forecast,'identity':identity,'made_at':at.isoformat(),'source_series_id':fixture['series_id'],
            'source_player_id':p['player_id'],
            'facts':facts,'timing_verified':bundle['artifact'].get('timing_verified',False),
            'offer_observed_at':record['offer'].get('seen_at')}
    result['id']=digest(result)
    offer=Offer('dota','dota',record['event']['id'],record['player']['name'],key,record['market']['period'],
                record['offer']['line'],'prizepicks',start_utc=start.isoformat())
    prediction=Prediction(forecast['p_over'],forecast['p_under'],forecast['p_push'],forecast['projection'],
                          versions={'model_version':forecast['model_version'],'artifact_version':forecast['artifact_id']})
    adapter=SavedProjection('dota',offer,prediction,result['id'],result['made_at'],str(p['team_id']),None,None)
    result['assessment']=assess(adapter,offer)
    result['release_allowed']=False
    return result


def observed_result(forecast,maps):
    """Research stat outcome only. Not a claim about platform void/forfeit rules."""
    scope=scope_numbers(forecast['identity']['scope']);stat=stat_key(forecast['identity']['stat'])
    if not scope or stat is None: return None
    columns=('kills','assists') if stat=='kills_assists' else (stat,)
    series=[g for g in maps if g['series_id']==forecast['source_series_id'] and g['number'] in scope]
    if len(series)!=len(scope) or {g['number'] for g in series}!=set(scope): return None
    actual=0
    for game in series:
        player=[p for p in game['players'] if p['player_id']==forecast['source_player_id']]
        if len(player)!=1 or any(not number(player[0].get(s)) or player[0][s]<0 for s in columns): return None
        actual+=sum(player[0][s] for s in columns)
    line=forecast['identity']['line']
    return {'forecast_id':forecast['id'],'actual':actual,
            'result':'over' if actual>line else 'under' if actual<line else 'push',
            'status':'observed_stat_only','source_revision':digest(series)}


def save(path, forecast):
    """Append-only local journal; prior forecast bytes never change."""
    body=json.dumps(forecast,sort_keys=True,allow_nan=False)
    with sqlite3.connect(path,timeout=2) as con:
        con.execute('CREATE TABLE IF NOT EXISTS dota_candidates(id TEXT PRIMARY KEY, made_at TEXT NOT NULL, body TEXT NOT NULL)')
        con.execute('CREATE INDEX IF NOT EXISTS dota_candidates_time ON dota_candidates(made_at DESC)')
        old=con.execute('SELECT body FROM dota_candidates WHERE id=?',(forecast['id'],)).fetchone()
        if old and old[0]!=body: raise ValueError('immutable forecast collision')
        con.execute('INSERT OR IGNORE INTO dota_candidates VALUES(?,?,?)',(forecast['id'],forecast['made_at'],body))


def card_context(forecast):
    """Plain facts for existing cards; never expose a shadow grade as official."""
    lane=forecast['facts']['lane_matchup']
    names=', '.join(p.get('nickname') or str(p['player_id']) for p in lane['opponents'])
    rows=[{'label':'Expected opposing lane','value':names or 'Lineup not confirmed','group':'Lane matchup'},
          {'label':'Lane pairing','value':f"{lane['lane']} vs {lane['opposing_lane']}",'group':'Lane matchup'}]
    for key,label in [('player_kill_share','Kill share'),('player_kill_participation','Kill participation'),
                      ('player_kills_per_min','Kills per minute'),('player_assists_per_min','Assists per minute')]:
        value=forecast['facts']['values'].get(key)
        if value is not None:
            rows.append({'label':label,'value':f'{value*100:.1f}%' if 'share' in key or 'participation' in key else f'{value:.2f}', 'group':'Dota history'})
    return rows
