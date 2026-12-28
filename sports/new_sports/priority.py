"""Prioritize historical boxes for teams with real offers; general backfill continues."""
import json
from datetime import datetime,timedelta,timezone
from pathlib import Path
from . import collect,discover,identity
from .archive import save


def targets(body,sport,team_id,cutoff):
    out=[]
    if sport in collect.ESPN:
        if str((body.get('team') or {}).get('id'))!=str(team_id) or not isinstance(body.get('events'),list):
            raise ValueError('team schedule identity missing')
        for e in body['events']:
            for c in e.get('competitions',[]):
                if not c.get('status',{}).get('type',{}).get('completed'):continue
                if str(team_id) not in {str(t.get('id')) for t in c.get('competitors',[])}:continue
                if identity.instant(c['date']).date()<cutoff:continue
                out.append((f'https://site.api.espn.com/apis/site/v2/sports/{collect.ESPN[sport]}/summary?event={c["id"]}',{'id':c['id'],'start':c['date']}))
    elif sport=='nhl':
        if not isinstance(body.get('games'),list):raise ValueError('NHL schedule missing')
        for e in body['games']:
            if e.get('gameState') not in ('OFF','FINAL'):continue
            if str(team_id) not in {str(e.get(k,{}).get('id')) for k in ('homeTeam','awayTeam')}:continue
            if identity.instant(e['startTimeUTC']).date()<cutoff:continue
            out.append((f'https://api-web.nhle.com/v1/gamecenter/{e["id"]}/boxscore',e))
    elif sport=='mlb':
        if not isinstance(body.get('dates'),list):raise ValueError('MLB schedule missing')
        for d in body['dates']:
            for e in d.get('games',[]):
                if not collect.mlb_completed(e):continue
                if str(team_id) not in {str((e.get('teams',{}).get(k) or {}).get('team',{}).get('id')) for k in ('home','away')}:continue
                if identity.instant(e['gameDate']).date()<cutoff:continue
                out.append((f'https://statsapi.mlb.com/api/v1/game/{e["gamePk"]}/boxscore',e))
    else:raise ValueError('unsupported priority history sport')
    return sorted(out,key=lambda x:x[1].get('start') or x[1].get('startTimeUTC') or x[1].get('gameDate'),reverse=True)


def batch(sport,day,root,max_details=4,client=None):
    directory=Path(root)/sport;at=datetime.now(timezone.utc).isoformat()
    events,_=discover.load(directory,at)
    teams={str(t['id']):(t,e.get('context',{})) for e in events for t in e['teams']}
    if not teams:
        if sport == "cfb":
            from . import cfb_priority
            spare = cfb_priority.idle(root, max_details, client, lambda: datetime.now(timezone.utc))
            if spare is not None:
                return spare
        return {'sport':sport,'cycle_complete':True,'reason':'awaiting_verified_teams'}
    state_path=directory/'priority-history.json'
    state=json.loads(state_path.read_text()) if state_path.exists() else {}
    tid=min(teams,key=lambda t:state.get(t,{}).get('checked_at',''))
    team,context=teams[tid];cutoff=day-timedelta(days=365)
    season=context.get('season') or {}
    year=season.get('year') if isinstance(season,dict) else season
    if not str(tid).isdigit():raise ValueError('invalid priority team ID')
    if sport in collect.ESPN:
        if not year:raise ValueError('official season missing')
        url=f'https://site.api.espn.com/apis/site/v2/sports/{collect.ESPN[sport]}/teams/{tid}/schedule?season={int(year)}'
    elif sport=='nhl':
        abbr=team['aliases'][0]
        if not abbr.isalpha() or not 2<=len(abbr)<=3 or not str(year).isdigit():raise ValueError('official NHL season/team missing')
        url=f'https://api-web.nhle.com/v1/club-schedule-season/{abbr}/{year}'
    elif sport=='mlb':url=f'https://statsapi.mlb.com/api/v1/schedule?sportId=1&teamId={tid}&startDate={cutoff}&endDate={day}'
    else:raise ValueError('unsupported priority sport')
    client=client or collect.Client(max_details+1+(sport=="nhl"))
    todo=targets(json.loads(client.get(url)),sport,tid,cutoff)
    report=collect.collect(sport,day,root,max_details,client,target_list=todo,cursor_name=f'priority-{tid}-{year or day.year}')
    # Round-robin even while a team has more pages, so one team cannot starve others.
    state[tid]={'checked_at':at,'complete':report['cycle_complete'],'found':len(todo)}
    save(state_path,state);report['team_id']=tid
    return report
