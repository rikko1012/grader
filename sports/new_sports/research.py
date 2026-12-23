"""Player-card research from exact historical observations; never a grade fallback."""
from statistics import mean, median
from datetime import datetime
from .catalog import CATALOG
from .history import number,selected_series

MARKETS = {
 'mlb': {'hits':('hits',),'total_bases':('total_bases',),'home_runs':('home_runs',),'runs':('runs',),
         'rbi':('rbi',),'hits_runs_rbi':('hits','runs','rbi'),'stolen_bases':('stolen_bases',),
         'pitcher_strikeouts':('pitcher_strikeouts',),'pitcher_outs':('pitcher_outs',),
         'earned_runs':('earned_runs',),'hits_allowed':('hits_allowed',),'walks_allowed':('walks_allowed',)},
 'nhl': {k:(k,) for k in ('goals','assists','points','shots_on_goal','blocked_shots','hits','saves','goals_allowed','penalty_minutes','plus_minus')},
 'valorant': {k:(k,) for k in ('kills','deaths','assists','first_kills','first_deaths')},
 'cod': {k:(k,) for k in ('kills','deaths','assists','damage','hill_time','first_blood_count')},
}
for sport in ('wnba','cbb'):
    MARKETS[sport]={'points':('pts',),'rebounds':('reb',),'assists':('ast',),'threes':('fg3m',),
                   'pra':('pts','reb','ast'),'pr':('pts','reb'),'pa':('pts','ast'),'ra':('reb','ast'),
                   'steals':('stl',),'blocks':('blk',),'stocks':('stl','blk'),'turnovers':('tov',)}
MARKETS['cfb']={k:(k,) for k in ('pass_yds','pass_att','pass_cmp','pass_td','pass_int','rush_yds','rush_att','rec','rec_yds','targets')}
MARKETS['cfb'].update(rush_rec_yds=('rush_yds','rec_yds'),pass_rush_yds=('pass_yds','rush_yds'))
MARKETS['cfb'].update({k:(k,) for k in ('rush_td','rec_td','longest_rush','longest_reception','longest_completion','field_goals','extra_points','kicking_points','tackles','solo_tackles','sacks')})


# Separate from the frozen count model. Minutes are a duration and an exposure,
# never a Poisson count of events per minute.
LOG_ONLY={"nhl":{"minutes":("minutes",)}}

# every-line-1223: more app markets our box scores hold every part of, for the card's past games only: {stat: ((box field, weight), ...)}.
# Kept out of MARKETS on purpose: its content is hashed into the forecast artifact, so one more name there would retire every receipt.
# Basketball fantasy score: PrizePicks' own table (sports/nba_observed.fantasy). Hockey and college football fantasy are left out: no
# checked table for the first, no two-point conversions in the college box for the second.
EXTRA={s:{'fg_made':(('fgm',1),),'fg_attempted':(('fga',1),),'free_throws_made':(('ftm',1),),'free_throws_attempted':(('fta',1),),
          'threes_attempted':(('fg3a',1),),'twos_made':(('fgm',1),('fg3m',-1)),'twos_attempted':(('fga',1),('fg3a',-1)),
          'offensive_rebounds':(('oreb',1),),'defensive_rebounds':(('dreb',1),),'personal_fouls':(('fouls',1),),
          'fantasy':(('pts',1),('reb',1.2),('ast',1.5),('stl',3),('blk',3),('tov',-1))} for s in ('wnba','cbb')}
EXTRA['cfb']={'pass_rush_rec_td':(('pass_td',1),('rush_td',1),('rec_td',1))}


def formula(sport,market):
    """((box field, weight), ...) of a market, or None when our boxes do not hold it."""
    fields=MARKETS.get(sport,{}).get(market) or LOG_ONLY.get(sport,{}).get(market)
    return tuple((k,1) for k in fields) if fields else EXTRA.get(sport,{}).get(market)


def card(rows, sport, player_id, market, line, scope='full_game', positions=None, *, before,context_filter=None,
         known_by=None,game_limit=200,include_map_stats=False,include_box_stats=False):
    """A line-specific log, actual denominators and data provenance for the existing card.

    before is the prop's start time. Current research can use records collected later
    than their games; backtesting must additionally enforce known_at separately.
    """
    parts=formula(sport,market)
    if not parts or number(line) is None:
        raise ValueError('unsupported research market or line')
    if isinstance(game_limit,bool) or not isinstance(game_limit,int) or not 20<=game_limit<=200:
        raise ValueError('research game limit must be 20..200')
    line = number(line)
    cutoff=datetime.fromisoformat(before.replace('Z','+00:00'))
    if cutoff.tzinfo is None:raise ValueError('timezone required')
    knowledge = datetime.fromisoformat(known_by.replace('Z','+00:00')) if known_by else None
    if knowledge is not None and (knowledge.tzinfo is None or knowledge > cutoff):
        raise ValueError('knowledge cutoff must be timezone-aware and no later than event start')
    # Resolve revisions before filtering stat availability: a correction may remove
    # a previously supplied stat. Do not resurrect the superseded value.
    revisions={}
    for r in rows:
        if r['sport']!=sport or r['player_id']!=player_id:continue
        if knowledge is not None and datetime.fromisoformat(r['known_at'].replace('Z','+00:00'))>knowledge:continue
        if datetime.fromisoformat(r['start'].replace('Z','+00:00'))>=cutoff:continue
        key=(r['event_id'],r['scope'])
        old=revisions.get(key)
        if old is None or datetime.fromisoformat(r['known_at'].replace('Z','+00:00')) >= datetime.fromisoformat(old['known_at'].replace('Z','+00:00')):
            revisions[key]=r
    selected=[]
    for r in revisions.values():
        if any(r.get('context',{}).get(k)!=v for k,v in (context_filter or {}).items()):continue
        vals=[number(r['stats'].get(k)) for k,_ in parts]
        if any(v is None for v in vals):continue
        selected.append({**r,'stats':{**r['stats'],'_target':round(sum(v*w for v,(_,w) in zip(vals,parts)),6) if any(w!=1 for _,w in parts) else sum(vals)}})
    if positions is not None:
        if sport not in ('valorant','cod'):raise ValueError('maps only apply to esports')
        games=selected_series(selected,player_id,positions,'_target')
        if include_map_stats:
            # Reuse the selected revisions, never re-open history or reconstruct a map from its series total.
            parts_by_map = {(r['event_id'], r['scope']): (r['stats']['_target'], r['stats'].get('rounds'))
                            for r in selected if r['scope'] == f"map{r['context'].get('map_position')}"}
            for game in games[:20]:
                game['map_stats'] = [parts_by_map.get((game['event_id'], f'map{n}')) for n in positions]
    else:
        games=[{'event_id':r['event_id'],'start':r['start'],'opponent':r['opponent'],
                'value':r['stats']['_target'],'known_at':r['known_at'],'context':r['context']} for r in selected if r['scope']==scope]
        # Latest correction wins; this also protects callers that pass raw revision rows.
        latest={}
        for g in games:
            if g['event_id'] not in latest or latest[g['event_id']]['known_at']<g['known_at']:latest[g['event_id']]=g
        games=sorted(latest.values(),key=lambda g:datetime.fromisoformat(g['start'].replace('Z','+00:00')),reverse=True)
        if include_box_stats and scope == 'full_game':
            # The latest correction has already won. Expose only references for the bounded final pass.
            by_event = {r['event_id']: r['stats'] for r in selected if r['scope'] == scope}
            for game in games[:20]:
                game['box_stats'] = by_event[game['event_id']]
    def tally(n):
        w=games[:n]
        return {'n':len(w),'over':sum(g['value']>line for g in w),'under':sum(g['value']<line for g in w),
                'push':sum(g['value']==line for g in w)}
    values=[g['value'] for g in games[:10]]
    return {'sport':sport,'player_id':player_id,'market':market,'line':line,'scope':scope,'positions':positions,
            'games':games[:game_limit],'windows':{f'l{n}':tally(n) for n in (5,10,20)},
            'average':mean(values) if values else None,'median':median(values) if values else None,
            'context_panels':list(CATALOG[sport].card),'history_through':games[0]['start'] if games else None,
            'history_filter':context_filter or {},
            'probability':None,'grade':None,'basis':'past results at the selected line'}
