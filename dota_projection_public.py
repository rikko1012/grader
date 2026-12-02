"""Small read-only card bridge. No training, numpy, DB source scans or auto-promotion."""
import json
import os
from pathlib import Path
import sqlite3
from datetime import datetime,timezone


def context(record):
    configured=os.environ.get('DOTA_CANDIDATE_JOURNAL')
    if not configured: return []
    path=Path(configured)
    if not path.is_file(): return []
    try:
        with sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=.1) as con:
            # Journal index gives bounded latest records; candidates never replace
            # member probabilities, grades, stakes or immutable offer identities.
            rows=con.execute('SELECT body FROM dota_candidates ORDER BY made_at DESC LIMIT 500').fetchall()
        for (body,) in rows:
            saved=json.loads(body); identity=saved['identity'];offer=record['offer']
            if any(identity.get(k)!=v for k,v in {
                'offer_id':offer['offer_id'],'revision':offer['revision'],
                'event_id':record['event']['id'],'player_id':record['player']['id'],
                'stat':record['market']['stat'],'scope':record['market']['period'],'line':offer['line']}.items()): continue
            made=datetime.fromisoformat(saved['made_at'])
            if not 0<=(datetime.now(timezone.utc)-made).total_seconds()<1800: continue
            return card_rows(saved)
    except (sqlite3.Error,ValueError,KeyError,TypeError,OSError):
        return []
    return []


def _name(p):
    return p.get('nickname') or str(p['player_id'])


def _signed(v):
    return f'{v:+,.0f}'


def card_rows(forecast):
    """Plain research facts for the card (no grade, no probability shown as official)."""
    facts=forecast['facts'];lane=facts['lane_matchup'];values=facts.get('values',{})
    allies=' + '.join(_name(p) for p in lane['allies']) or 'Lineup not confirmed'
    opponents=' + '.join(_name(p) for p in lane['opponents']) or 'Lineup not confirmed'
    rows=[{'label':'Expected opposing lane','value':', '.join(_name(p) for p in lane['opponents']) or 'Lineup not confirmed','group':'Lane matchup'},
          {'label':'Lane pairing','value':f"{lane['lane']} vs {lane['opposing_lane']}",'group':'Lane matchup'},
          {'label':'Expected lane','value':f'{allies} vs {opponents}','group':'Lane matchup'}]
    lf=facts.get('lane_forecast') or {}
    for label,key in (('gold','gold'),('XP','xp')):
        pred=lf.get(f'pred_{key}_diff10')
        if pred is None: continue
        sd=lf.get(f'sd_{key}_diff10')
        spread=f' ± {sd:,.0f}' if sd is not None else ''
        rows.append({'label':f'Predicted lane {label} diff at 10:00','value':f'{_signed(pred)}{spread} per laner (expected lane, from past games only)','group':'Lane matchup'})
    if lf.get('past'):
        text='; '.join(f"{_signed(g['gold_diff10'])} gold vs {', '.join(g['opponents']) or 'n/a'} ({g['date']}, {g['lane']})" for g in lf['past'][:3])
        rows.append({'label':'Their past lane results','value':text,'group':'Lane matchup'})
    if lf.get('h2h_games'):
        rows.append({'label':'Lane head-to-head','value':f"{lf['h2h_games']} past lane(s) against these opponents (shrunk heavily)",'group':'Lane matchup'})
    rate=values.get('player_expected_lane_rate')
    if rate is not None:
        rows.append({'label':'Plays expected lane','value':f'{rate*100:.0f}% of observed games (shrunk to role)','group':'Lane matchup'})
    for key,label in [('player_kill_share','Kill share'),('player_kill_participation','Kill participation'),
                      ('player_kills_per_min','Kills per minute'),('player_assists_per_min','Assists per minute')]:
        value=values.get(key)
        if value is not None:
            rows.append({'label':label,'value':f'{value*100:.1f}%' if 'share' in key or 'participation' in key else f'{value:.2f}', 'group':'Dota history'})
    if forecast.get('p_void') is not None:
        rows.append({'label':'Chance a scoped map is not played','value':f"{forecast['p_void']*100:.0f}% (chances shown are for played maps)",'group':'Line'})
    return rows
