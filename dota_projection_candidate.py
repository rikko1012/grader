"""Immutable candidate forecasts using the existing shared grading policy.

Research-only: no public letter, stake, or tracking authorization is produced.
"""
from dataclasses import asdict
import json
import sqlite3
from dota_projection import History, digest, timestamp, number
from dota_projection_fit import distribution
import dota_projection_team as team_layer
from gradecore.adapters import SavedProjection
from gradecore.contracts import Offer, Prediction
from gradecore.engine import assess
from dota_history import scope_numbers
from dota_projection_public import card_rows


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
    sides=offered_sides(record)
    if not sides: raise ValueError('no side offered')
    maps=scope_numbers(record['market']['period'])
    forecast=distribution(bundle['artifact'],facts,bundle['residuals'],maps,key,record['offer']['line'])
    # Void (map not played) is reported separately; P(over/under/push) stay conditional on played.
    played=history.map_played_probability({q['team_id'] for q in players},fixture.get('best_of'),maps,as_of,fixture['series_id'])
    void={'p_void':None if played['p_played'] is None else 1-played['p_played'],'void_basis':played,
          'probabilities':'conditional_on_all_scoped_maps_played'}
    try:
        team=team_layer.layer(history,pre(p),list(map(pre,own)),list(map(pre,opp)),as_of,fixture['series_id'])
        team['forecast']=team_layer.probabilities(team['means'][key],team['size'],record['offer']['line'],len(maps))
    except (ValueError,ZeroDivisionError,TypeError) as exc:
        team={'unavailable':str(exc),'release_allowed':False}
    # Owner addendum e: the platform, the platform's own offer id and the model version are part of the identity.
    platform=record['offer'].get('platform') or 'prizepicks'
    identity={k:record[k] for k in ('sport','key')}
    identity.update(platform=platform,offer_id=record['offer']['offer_id'],
                    platform_offer_id=record['offer'].get('platform_offer_id'),revision=record['offer']['revision'],
                    event_id=record['event']['id'],player_id=record['player']['id'],
                    stat=record['market']['stat'],scope=record['market']['period'],line=record['offer']['line'],
                    sides=list(sides),model_version=bundle.get('model_version') or forecast['model_version'],
                    artifact_id=forecast['artifact_id'])
    result={**forecast,**void,'identity':identity,'made_at':at.isoformat(),'source_series_id':fixture['series_id'],
            'source_player_id':p['player_id'],
            'facts':{**facts,'team_layer':team},'timing_verified':bundle['artifact'].get('timing_verified',False),
            'offer_observed_at':record['offer'].get('seen_at')}
    if fixture_heroes(p):
        # Confirmed draft is a displayed fact only; the pre-draft model never consumes it.
        result['facts']['hero_comfort_confirmed']=history.hero_comfort(
            history.before(history.players[p['player_id']],as_of,exclude_series=fixture['series_id']),p['hero_id'])
    result['id']=digest(result)
    offer=Offer('dota','dota',record['event']['id'],record['player']['name'],key,record['market']['period'],
                record['offer']['line'],platform,start_utc=start.isoformat(),offered_sides=sides)
    prediction=Prediction(forecast['p_over'],forecast['p_under'],forecast['p_push'],forecast['projection'],
                          versions={'model_version':forecast['model_version'],'artifact_version':forecast['artifact_id']})
    adapter=SavedProjection('dota',offer,prediction,result['id'],result['made_at'],str(p['team_id']),None,None)
    result['assessment']=assess(adapter,offer)
    result['release_allowed']=False
    return result


def fixture_heroes(p):
    return p.get('hero_id') is not None and p.get('draft_confirmed')


def offered_sides(record):
    """Sides the platform actually offers; an unoffered side is never assessed or shown."""
    offer=record['offer']
    out=[]
    for side in ('over','under'):
        value=offer.get(side)
        if value is None and 'sides' in offer:
            value={'offered':side in offer['sides']}
        if isinstance(value,dict) and value.get('offered'):
            out.append(side)
    return tuple(out)


def series_length(games):
    """Number of maps the finished series actually had, or None when not provable."""
    present={g['number'] for g in games}
    if not present or present!=set(range(1,max(present)+1)): return None
    played=[g.get('maps_played') for g in games if number(g.get('maps_played'))]
    if played:
        return played[0] if played[0]==len(present) else None
    best_of=next((g['best_of'] for g in games if number(g.get('best_of'))),None)
    winners=[g.get('winner_team_id') for g in games]
    if best_of is None or None in winners: return None
    if best_of==2: return len(present) if len(present)==2 else None
    top=max(winners.count(t) for t in set(winners))
    return len(present) if top>=best_of//2+1 else None


def observed_result(forecast,maps):
    """Research stat outcome only. Not a claim about platform void/forfeit rules.

    A finished series that provably ended before a scoped map records a void."""
    scope=scope_numbers(forecast['identity']['scope']);stat=stat_key(forecast['identity']['stat'])
    if not scope or stat is None: return None
    columns=('kills','assists') if stat=='kills_assists' else (stat,)
    games=[g for g in maps if g['series_id']==forecast['source_series_id']]
    series=[g for g in games if g['number'] in scope]
    if len(series)!=len(scope) or {g['number'] for g in series}!=set(scope):
        length=series_length(games)
        if length is not None and max(scope)>length:
            return {'forecast_id':forecast['id'],'actual':None,'result':'void','maps_played':length,
                    'status':'void_scoped_map_not_played','source_revision':digest(games)}
        return None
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
    return card_rows(forecast)
