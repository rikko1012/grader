"""Pregame event/roster records from the same authoritative IDs as result parsers."""
from .offers import utc

# Corroborated official schedule + Underdog game/roster fixtures, 2026-12-11.
# Exact aliases only; never use prefix matching for team abbreviations.
NHL_BOOK_ALIASES={'SJS':('SJ','San Jose Sharks'),'LAK':('LA','Los Angeles Kings')}


def team(sport,source,t):
    if source=='espn':
        return {'id':str(t['id']),'aliases':[t[k] for k in ('abbreviation','displayName','name','location') if t.get(k)]}
    if source=='nhl':
        return {'id':t['id'],'aliases':[v for v in (t.get('abbrev'),t.get('name',{}).get('default'),
                                                   t.get('placeName',{}).get('default'),t.get('commonName',{}).get('default')) if v]
                +list(NHL_BOOK_ALIASES.get(t.get('abbrev'),()))}
    return {'id':t['id'],'aliases':[t[k] for k in ('abbreviation','name','teamName','clubName') if t.get(k)]}


def schedule(body,sport,observed):
    events=[]
    if sport in ('wnba','cbb','cfb'):
        for e in body.get('events',[]):
            for c in e.get('competitions',[]):
                state=(c.get('status') or e.get('status') or {}).get('type',{}).get('state')
                ts=[team(sport,'espn',v['team']) for v in c.get('competitors',[]) if v.get('team',{}).get('id')]
                if len(ts)!=2 or state!='pre':continue
                events.append({'id':f'{sport}:espn:{c["id"]}','sport':sport,'source':'espn','teams':ts,
                    'start':utc(c.get('date') or e.get('date')),'status':'scheduled','observed_at':observed,
                    'context':{'neutral_venue':c.get('neutralSite'),'venue':c.get('venue'),
                               'weather':c.get('weather'),'season':e.get('season')}})
    elif sport=='nhl':
        for e in body.get('games',[]):
            if e.get('gameState') not in ('FUT','PRE'):continue
            events.append({'id':f'nhl:nhl:{e["id"]}','sport':sport,'source':'nhl',
                'teams':[team(sport,'nhl',e[x]) for x in ('awayTeam','homeTeam')],
                'start':utc(e['startTimeUTC']),'status':'scheduled','observed_at':observed,
                'context':{'season':e.get('season'),'game_type':e.get('gameType'),'venue':e.get('venue')}})
    elif sport=='mlb':
        for d in body.get('dates',[]):
            for e in d.get('games',[]):
                if e.get('status',{}).get('abstractGameState')!='Preview':continue
                events.append({'id':f'mlb:mlb:{e["gamePk"]}','sport':sport,'source':'mlb',
                    'teams':[team(sport,'mlb',e['teams'][x]['team']) for x in ('away','home')],
                    'start':utc(e['gameDate']),'status':'scheduled','observed_at':observed,
                    'context':{'game_number':e.get('gameNumber'),'doubleheader':e.get('doubleHeader'),
                    'venue':e.get('venue'),'probable_pitchers':{x:e['teams'][x].get('probablePitcher') for x in ('away','home')}}})
    else:raise ValueError('unsupported schedule source')
    return [e for e in events if e['start']]


def roster(body,sport,team_id,observed):
    players=[]
    if sport in ('wnba','cbb','cfb'):
        if str(body.get('team',{}).get('id'))!=str(team_id):raise ValueError('roster belongs to a different team')
        # ESPN football groups athletes by position; basketball is flat.
        raw=[]
        for group in body.get('athletes',[]):
            raw.extend(group['items']) if 'items' in group else raw.append(group)
        for p in raw:
            if not p.get('id') or not p.get('displayName'):continue
            players.append({'id':f'{sport}:espn:{p["id"]}','sport':sport,'team_id':str(team_id),
                'name':p['displayName'],'aliases':[p['fullName']] if p.get('fullName') else [],
                'role':(p.get('position') or {}).get('abbreviation'),'observed_at':observed,
                'context':{'experience':p.get('experience'),'status':p.get('status'),'injuries':p.get('injuries')}})
    elif sport=='nhl':
        for kind in ('forwards','defensemen','goalies'):
            for p in body.get(kind,[]):
                if not p.get('id'):continue
                name=' '.join(p.get(k,{}).get('default','') for k in ('firstName','lastName')).strip()
                if not name:continue
                players.append({'id':f'nhl:nhl:{p["id"]}','sport':sport,'team_id':team_id,'name':name,
                    'aliases':[],'role':p.get('positionCode'),'observed_at':observed,
                    'context':{'shoots_catches':p.get('shootsCatches'),'jersey':p.get('sweaterNumber')}})
    elif sport=='mlb':
        for p in body.get('roster',[]):
            person=p.get('person') or {}
            if not person.get('id') or not person.get('fullName'):continue
            players.append({'id':f'mlb:mlb:{person["id"]}','sport':sport,'team_id':team_id,
                'name':person['fullName'],'aliases':[],'role':(p.get('position') or {}).get('abbreviation'),
                'observed_at':observed,'context':{'status':p.get('status'),'jersey':p.get('jerseyNumber')}})
    else:raise ValueError('unsupported roster source')
    return players
