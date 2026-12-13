"""Pregame esports identity from event-specific public rosters, never old results."""
import re
from bs4 import BeautifulSoup
from .history import cod_page, vlr_start
from .identity import key
from .offers import utc


def cod(html, observed):
    page=cod_page(html);m=page.get('initialMatchState') or {}
    if not m.get('id') or not utc(m.get('datetime')):raise ValueError('CoD match identity missing')
    teams=[];players=[]
    for field, identity_field in (('team1','team_1_id'),('team2','team_2_id')):
        t=m.get(field) or {}
        if not t.get('id') or t.get('id')!=m.get(identity_field) or t.get('event_id')!=m.get('event_id'):
            raise ValueError('CoD tournament team mismatch')
        teams.append({'id':t['id'],'aliases':[t[k] for k in ('name','name_short','name_medium','name_mascot') if t.get(k)],'logo':t.get('logo_main')})
    valid={t['id'] for t in teams}
    for q in page.get('trpcState',{}).get('json',{}).get('queries',[]):
        query=q.get('queryKey') or []
        if not query or query[0]!=['cached','teams','fetchTeamWithPlayers']:continue
        inp=(query[1] if len(query)>1 else {}).get('input',{})
        if inp.get('eventId')!=m['event_id'] or inp.get('id') not in valid or inp.get('slug')!='cod':continue
        t=(q.get('state',{}).get('data') or {}).get('data') or {}
        if t.get('id')!=inp['id'] or t.get('event_id')!=m['event_id']:continue
        for p in t.get('players') or []:
            if not p.get('id') or not p.get('tag') or p.get('retired'):continue
            players.append({'id':f'cod:breakingpoint:{p["id"]}','sport':'cod','team_id':t['id'],
                'event_id':f'cod:breakingpoint:{m["id"]}','name':p['tag'],'aliases':[],
                'observed_at':observed,'role':None,'context':{'position_id':p.get('position_id'),
                'headshot':p.get('headshot'),'tournament_id':m['event_id']}})
    season=(m.get('events') or {}).get('seasons') or {}
    event={'id':f'cod:breakingpoint:{m["id"]}','sport':'cod','source':'breakingpoint','teams':teams,
           'start':utc(m['datetime']),'status':'scheduled' if m.get('status')=='upcoming' else m.get('status'),
           'observed_at':observed,'context':{'best_of':m.get('best_of'),'tournament_id':m['event_id'],
           'title_id':season.get('title_id'),'season':season.get('year'),'modes':season.get('season_modes')}}
    from .cod_maps import draft
    try:
        picks = draft(page,m,season.get("title_id"),observed)
        if picks:
            event["context"]["draft"] = picks
    except (ValueError,TypeError,KeyError,IndexError,AttributeError):
        pass  # An incomplete veto never replaces the map history.
    return event,players


def valorant(html,match_id,observed):
    s=BeautifulSoup(html,'html.parser');teams=[];players={}
    date=s.select_one('.match-header-date [data-utc-ts]')
    if not date:raise ValueError('Valorant start missing')
    start=vlr_start(date['data-utc-ts'])
    for a in s.select('.match-header-link[href]'):
        mid=re.match(r'^/team/(\d+)/',a['href']);name=a.select_one('.wf-title-med')
        if mid and name:teams.append({'id':mid[1],'aliases':[name.get_text(' ',strip=True)]})
    if len(teams)!=2:raise ValueError('Valorant teams missing')
    event_id=f'valorant:vlr:{match_id}'
    for game in s.select('.vm-stats-game'):
        names=[key(n.get_text(' ',strip=True)) for n in game.select('.vm-stats-game-header .team-name')]
        tags=[n.get_text(' ',strip=True) for n in game.select('.vlr-rounds-row-col.mod-teams .vlr-rounds-tag')]
        if names!=[key(t['aliases'][0]) for t in teams] or len(tags)!=2 or len(set(tags))!=2:continue
        for t,tag in zip(teams,tags):
            t['history_tag'] = tag if t.get('history_tag', tag) == tag else None
            if tag not in t['aliases']:t['aliases'].append(tag)
        for row in game.select('.ovw-row'):
            a=row.select_one('.ovw-player a[href]');name=row.select_one('.ovw-player-name');tag=row.select_one('.ovw-player-tag')
            if not a or not name or not tag:continue
            pid=re.match(r'^/player/(\d+)/',a['href']);label=tag.get_text(' ',strip=True)
            if not pid or label not in tags:continue
            tid=teams[tags.index(label)]['id'];ident=f'valorant:vlr:{pid[1]}'
            players[(ident,tid)]={'id':ident,'sport':'valorant','team_id':tid,'event_id':event_id,
                'name':name.get_text(' ',strip=True),'aliases':[],'observed_at':observed,'role':None,
                'context':{'agents_known':False}}
    notes=' '.join(x.get_text(' ',strip=True) for x in s.select('.match-header-vs-note'))
    fmt=re.search(r'Bo([1357])',notes,re.I)
    status='scheduled' if s.select_one('.match-header-vs-note.mod-upcoming') else 'not_scheduled'
    return {'id':event_id,'sport':'valorant','source':'vlr','teams':teams,'start':start,
            'observed_at':observed,'status':status,'context':{'best_of':int(fmt[1]) if fmt else None}},list(players.values())
