"""Pregame event/roster records from the same authoritative IDs as result parsers."""
from .offers import utc

# Corroborated official schedule + Underdog game/roster fixtures, 2026-12-11.
# Exact aliases only; never use prefix matching for team abbreviations.
NHL_BOOK_ALIASES={'SJS':('SJ','San Jose Sharks'),'LAK':('LA','Los Angeles Kings')}


def team(sport,source,t):
    if source=='espn':
        return {'id':str(t['id']), **({'history_tag':t['abbreviation']} if t.get('abbreviation') else {}), 'aliases':[t[k] for k in ('abbreviation','displayName','name','location') if t.get(k)]}
    if source=='nhl':
        return {'id':t['id'],'aliases':[v for v in (t.get('abbrev'),t.get('name',{}).get('default'),
                                                   t.get('placeName',{}).get('default'),t.get('commonName',{}).get('default')) if v]
                +list(NHL_BOOK_ALIASES.get(t.get('abbrev'),()))}
    return {'id':t['id'],'aliases':[t[k] for k in ('abbreviation','name','teamName','clubName') if t.get(k)]}


def pregame_market(competition):
    """The pregame scoreboard's two prices from one book, keyed by source team ID.
    Keep the snapshot for later model tests. Never infer a missing side from a spread.
    """
    try:
        participants = competition['competitors']
        teams = {x['homeAway']: str(x['team']['id']) for x in participants}
        if len(participants) != 2 or len(set(teams.values())) != 2:
            return {}
        pairs = [v for v in competition.get('odds') or []
                 if str(v['provider']['id']) == '100' and v['provider']['name'] == 'DraftKings']
        if len(pairs) != 1:
            return {}
        pair = pairs[0]
        prices, implied = {}, {}
        for side in ('home', 'away'):
            team_id = teams[side]
            if str(pair[side+'TeamOdds']['team']['id']) != team_id:
                return {}
            raw = str(pair['moneyline'][side]['close']['odds'])
            if not raw.lstrip('+-').isdigit():
                return {}
            price = int(raw)
            if not 100 <= abs(price) <= 100000:
                return {}
            prices[team_id] = price
            implied[team_id] = 100/(100+price) if price > 0 else -price/(100-price)
        total = sum(implied.values())
        if not 1 <= total <= 1.2:
            return {}
        return {'match_market': {'book': 'DraftKings', 'american': prices,
                                 'fair': {k: v/total for k, v in implied.items()}}}
    except (TypeError, KeyError, ValueError, AttributeError):
        return {}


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
                    'context':{**pregame_market(c),'neutral_venue':c.get('neutralSite'),'venue':c.get('venue'),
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
        if sport=='cbb':
            from .cbb_roster import official_numbers
            numbers=official_numbers(raw)
        for p in raw:
            if not p.get('id') or not p.get('displayName'):continue
            position = p.get('position')
            bad_position = sport == 'cfb' and position is not None and (
                not isinstance(position, dict) or
                (position.get('abbreviation') is not None and not isinstance(position['abbreviation'], str)))
            players.append({'id':f'{sport}:espn:{p["id"]}','sport':sport,'team_id':str(team_id),
                'name':p['displayName'],'aliases':[p['fullName']] if p.get('fullName') else [],
                'role':None if bad_position else (position or {}).get('abbreviation'),'observed_at':observed,
                'context':{'experience':p.get('experience'),'status':p.get('status'),'injuries':p.get('injuries')}})
            if bad_position:
                # Keep the athlete in the collision check without accepting a role.
                players[-1]['context']['unverified_position'] = True
            if sport=='cbb':
                jersey=numbers.get((str(p['id']),p['displayName']))
                if jersey is not None:
                    players[-1]['context']['cbb_number']=jersey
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
                'observed_at':observed,'context':{'status':p.get('status'),'jersey':p.get('jerseyNumber'),
                    # mw-1220 (mlb-wnba-1220): handedness when the roster read hydrates person (L / R / S), else absent
                    **{k:(person.get(src) or {}).get('code') for k,src in (('bats','batSide'),('throws','pitchHand'))
                       if (person.get(src) or {}).get('code') in ('L','R','S')}}})
    else:raise ValueError('unsupported roster source')
    return players
