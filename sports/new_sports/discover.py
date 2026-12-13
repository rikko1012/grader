"""Bounded automatic pregame roster/event capture for real expansion sports."""
import json
from datetime import datetime,timedelta,timezone
from pathlib import Path
from . import entities,facts
from .collect import Client,ESPN
from .archive import save
from .identity import key,instant,team_keys


def batch(sport,day,root,max_details=4,client=None):
    if sport in ('cod','valorant'):
        from .esports_discover import batch as esports_batch
        return esports_batch(sport,day,root,max_details,client)
    if sport not in ('wnba','cbb','cfb','mlb','nhl'):raise ValueError('unsupported entity source')
    directory=Path(root)/sport
    offer_files=[p for p in (directory/'offers.json',directory/'underdog-offers.json') if p.exists()]
    if not offer_files:return {'sport':sport,'cycle_complete':True,'reason':'awaiting_offers'}
    offers=[o for p in offer_files for o in json.loads(p.read_text()).get('offers',[])]
    if not offers:return {'sport':sport,'cycle_complete':True,'reason':'no_offered_games'}
    client=client or Client(max_details+2)
    at=datetime.now(timezone.utc).isoformat();today=datetime.fromisoformat(at).date()
    # North American night games straddle UTC midnight. Query both dates and
    # resolve by the returned UTC start, never by calendar date alone.
    dates=sorted({d for o in offers for d in (datetime.fromisoformat(o['start']).date(),datetime.fromisoformat(o['start']).date()-timedelta(days=1)) if d>=today-timedelta(days=1)})
    if not dates:return {'sport':sport,'cycle_complete':True,'reason':'no_upcoming_offers'}
    state_path=directory/'entities-progress.json'
    state=json.loads(state_path.read_text()) if state_path.exists() else {}
    offset=int(state.get('date_index',0))%len(dates);date=dates[offset]
    if sport in ESPN:
        base='https://site.api.espn.com/apis/site/v2/sports/'+ESPN[sport]
        group='&groups=80' if sport=='cfb' else '&groups=50' if sport=='cbb' else ''
        url=f'{base}/scoreboard?dates={date:%Y%m%d}&limit=500{group}'
    elif sport=='nhl':url=f'https://api-web.nhle.com/v1/score/{date}'
    else:url=f'https://statsapi.mlb.com/api/v1/schedule?sportId=1&date={date}&hydrate=team,probablePitcher'
    raw=json.loads(client.get(url))
    # Availability starts after the response is received, not when the request
    # began. Slow fetches must not leak new event facts into earlier forecasts.
    at=datetime.now(timezone.utc).isoformat()
    expected='events' if sport in ESPN else 'games' if sport=='nhl' else 'dates'
    if not isinstance(raw.get(expected),list):raise ValueError('source schedule schema missing')
    events=entities.schedule(raw,sport,at)
    # Capture only events represented in the actual prop feed. An entire college
    # slate can contain hundreds of teams with no offered player at all.
    def relevant(e):
        aliases={v for t in e['teams'] for v in team_keys(e, t)}
        return any(abs((instant(e['start'])-instant(o['start'])).total_seconds())<=900 and
                   ({key(o.get('team')),key(o.get('team_name'))}-{''})&aliases for o in offers)
    events=[e for e in events if relevant(e)]
    for event in events:facts.append(directory,sport,'event',event['id'],event,at)
    # Keep recent snapshots for other dates, remove cancelled/changed events on
    # this fetched date by replacing that date's bucket, not appending forever.
    calendar=directory/'calendar';calendar.mkdir(parents=True,exist_ok=True)
    save(calendar/(str(date)+'.json'),{'observed_at':at,'events':events})
    teams={str(t['id']):t for e in events for t in e['teams']}
    roster_dir=directory/'rosters';roster_dir.mkdir(parents=True,exist_ok=True)
    completed=0
    done=set(state.get('done_teams',[])) if state.get('date')==str(date) else set()
    # The default ESPN roster stops at 100. On this slate every college
    # football team had additional players. Re-read truncated legacy files
    # on their next turn, retaining earlier data if the source fails.
    def limited(path):
        if sport!='cfb' or not path.exists():return False
        try:
            doc=json.loads(path.read_text())
            return doc.get("requested_limit")!=500 and len(doc.get("players") or ())==100
        except (OSError,ValueError,TypeError,AttributeError):return True
    ordered=sorted(teams.values(),key=lambda t:(roster_dir/(str(t['id'])+'.json')).stat().st_mtime if (roster_dir/(str(t['id'])+'.json')).exists() else 0)
    for t in ordered:
        p=roster_dir/(str(t['id'])+'.json')
        retry=limited(p)
        if retry:done.discard(str(t['id']))
        if str(t['id']) in done:continue
        if not retry and p.exists() and datetime.now(timezone.utc).timestamp()-p.stat().st_mtime<3600:
            done.add(str(t['id']));continue
        if completed>=max_details:break
        if sport in ESPN:
            url=f'{base}/teams/{t["id"]}/roster'
            if sport=='cfb':url+='?limit=500'
        elif sport=='nhl':
            # The official score feed's first alias is its exact team abbreviation.
            abbr=t['aliases'][0]
            if not abbr.isalpha() or not 2<=len(abbr)<=3:raise ValueError('invalid NHL team abbreviation')
            url=f'https://api-web.nhle.com/v1/roster/{abbr}/current'
        else:url=f'https://statsapi.mlb.com/api/v1/teams/{t["id"]}/roster?rosterType=active'
        body=json.loads(client.get(url));seen=datetime.now(timezone.utc).isoformat()
        players=entities.roster(body,sport,t['id'],seen)
        if not players:raise ValueError('official roster has no players')
        facts.append(directory,sport,'roster',t['id'],{'team':t,'players':players},seen)
        save(p,{'observed_at':seen,'team':t,'players':players,
                **({'requested_limit':500} if sport=='cfb' else {})});completed+=1
        done.add(str(t['id']))
        save(state_path,{'date_index':offset,'date':str(date),'done_teams':sorted(done),'checked_at':at})
    # Stay on a date until all its teams have fresh rosters; later batches pick
    # the oldest team first, so a 100-game college slate cannot starve team #5.
    fresh=all(str(t['id']) in done and not limited(roster_dir/(str(t['id'])+'.json')) for t in teams.values())
    save(state_path,{'date_index':(offset+1)%len(dates) if fresh else offset,'date':str(date),
                     'done_teams':[] if fresh else sorted(done),'checked_at':at})
    return {'sport':sport,'cycle_complete':fresh,'events':len(events),'rosters_fetched':completed,'date':str(date)}


def load(directory,now):
    """Only bounded recent catalog snapshots; no member request fetches sources."""
    directory=Path(directory);at=datetime.fromisoformat(now.replace('Z','+00:00'))
    if directory.name in ('cod','valorant'):
        from .esports_discover import load as esports_load
        return esports_load(directory,now)
    events={};players={}
    for p in sorted((directory/'calendar').glob('*.json'))[-16:]:
        data=json.loads(p.read_text())
        if not 0<=(at-datetime.fromisoformat(data['observed_at'])).total_seconds()<=21600:continue
        for e in data['events']:events[e['id']]=e
    team_ids={str(t['id']) for e in events.values() for t in e['teams']}
    for tid in sorted(team_ids):
        p=directory/'rosters'/(tid+'.json')
        if not p.exists():continue
        data=json.loads(p.read_text())
        if not 0<=(at-datetime.fromisoformat(data['observed_at'])).total_seconds()<=21600:continue
        for player in data['players']:players[(player['id'],str(player['team_id']))]=player
    return list(events.values()),list(players.values())
