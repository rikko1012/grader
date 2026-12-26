"""Bounded automatic pregame roster/event capture for real expansion sports."""
import json
import hashlib
import os
from datetime import datetime,timedelta,timezone
from pathlib import Path
from . import entities,facts,player_images
from .collect import Client,ESPN
from .archive import save
from .identity import key,instant,team_keys,offer_team_keys


def _calendar_queue(offers, now, state):
    """Prioritize an unseen game without abandoning an unfinished roster or the rotation.

    The date is just a request hint. Both candidate days remain eligible and only
    the provider's event, teams and UTC start prove identity. A new line or a
    price move on the same game must never reset the cursor.
    """
    starts = {}
    dates = set()
    for o in offers:
        start = instant(o["start"])
        if start <= now:
            continue
        # US evening fixtures can still be active after UTC midnight. Never
        # discard the preceding local scoreboard then. DST boundary games
        # still get both days, so this order cannot assign their event.
        early = start.hour < 5
        primary = start.date() - timedelta(days=int(early))
        dates.update((primary,start.date()))
        yesterday = start.date() - timedelta(days=1)
        dates.add(yesterday)
        teams = tuple(sorted({key(o.get("team")), key(o.get("opponent"))} - {""}))
        starts.setdefault(primary, set()).add((start.isoformat(),teams))
    dates = sorted(dates)
    if not dates:
        return [],0,{},False
    fingerprints = {str(k):hashlib.sha256(json.dumps(sorted(v)).encode()).hexdigest() for k,v in starts.items()}
    proof = {k:v for k,v in state.get("calendars",{}).items() if fingerprints.get(k)==v}
    cursor = int(state.get("date_index",0)) % len(dates)
    resume = state.get("date") if state.get("done_teams") or state.get("in_progress") else None
    pending = [k for k in sorted(starts) if str(k) not in proof]
    fast = False
    if resume in {str(d) for d in dates}:
        idx = next(i for i,d in enumerate(dates) if str(d)==resume)
        fast = bool(state.get("promoted"))
    elif pending and not state.get("promoted"):
        idx = dates.index(pending[0])
        fast = idx!=cursor
    else:
        idx = cursor
    chosen = str(dates[idx])
    # Save the proof only after the full date was checked. A mid-batch failure
    # retains the next normal cursor and retries that date without extra calls.
    extra = {"calendars":proof,"promoted":fast,"normal_cursor":state.get("normal_cursor",cursor) if resume else cursor}
    if chosen in fingerprints:
        extra["new_signature"] = fingerprints[chosen]
    return dates,idx,extra,any(str(day)!=chosen for day in pending)


def _calendar_state(dates,offset,extra,done,at,fresh):
    day = str(dates[offset])
    result = dict(extra, date=day, checked_at=at, done_teams=[] if fresh else sorted(done),
                  in_progress=not fresh, date_index=offset)
    signature = result.pop("new_signature",None)
    if fresh:
        if signature:
            result["calendars"] = {**result["calendars"], day:signature}
        result["date_index"] = (result["normal_cursor"] if result["promoted"] else offset+1)%len(dates)
    return result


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
    now=datetime.now(timezone.utc)
    state_path=directory/'entities-progress.json'
    state=json.loads(state_path.read_text()) if state_path.exists() else {}
    priority = os.environ.get("SPORTS_ACTIVE_CALENDAR","1")!="0" and sport in ("cbb","cfb","nhl")
    if priority:
        dates,offset,extra,followup = _calendar_queue(offers, now, state)
    else:
        dates=sorted({d for o in offers for d in (datetime.fromisoformat(o['start']).date(),datetime.fromisoformat(o['start']).date()-timedelta(days=1)) if d>=now.date()-timedelta(days=1)})
        offset=int(state.get('date_index',0))%max(len(dates),1)
        extra,followup={},False
    if not dates:return {'sport':sport,'cycle_complete':True,'reason':'no_upcoming_offers'}
    date=dates[offset]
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
                   offer_team_keys(o)&aliases for o in offers)
    events=[e for e in events if relevant(e)]
    for event in events:facts.append(directory,sport,'event',event['id'],event,at)
    from forecast_feedback import event_clock
    event_clock.record("schedule",root,sport,events)
    if sport in ("cfb","nhl"):
        event_clock.record("schedule",directory,sport,events)
        from forecast_feedback import period_receipts
        if period_receipts.enabled(sport):
            event_clock.record("schedule", directory / period_receipts.STORE, sport, events)
        if sport == "cfb":
            from forecast_feedback import cfb_receipts
            if cfb_receipts.enabled():
                event_clock.record("schedule", directory / cfb_receipts.STORE, sport, events)
        if sport == "nhl":
            from forecast_feedback import nhl_receipts
            if nhl_receipts.enabled():
                event_clock.record("schedule", directory / nhl_receipts.STORE, sport, events)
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
        # mw-1220 (mlb-wnba-1220): hydrate=person carries batSide / pitchHand on the same request (checked 2026-12-20)
        else:url=f'https://statsapi.mlb.com/api/v1/teams/{t["id"]}/roster?rosterType=active&hydrate=person'
        body=json.loads(client.get(url));seen=datetime.now(timezone.utc).isoformat()
        players=entities.roster(body,sport,t['id'],seen)
        if not players:raise ValueError('official roster has no players')
        facts.append(directory,sport,'roster',t['id'],{'team':t,'players':players},seen)
        save(p,{'observed_at':seen,'team':t,'players':players,
                **({'requested_limit':500} if sport=='cfb' else {})});completed+=1
        if sport != 'mlb':
            player_images.remember(directory,sport,'roster',body)
        done.add(str(t['id']))
        save(state_path,_calendar_state(dates,offset,extra,done,at,False) if priority else
             {'date_index':offset,'date':str(date),'done_teams':sorted(done),'checked_at':at})
    # Stay on a date until all its teams have fresh rosters; later batches pick
    # the oldest team first, so a 100-game college slate cannot starve team #5.
    fresh=all(str(t['id']) in done and not limited(roster_dir/(str(t['id'])+'.json')) for t in teams.values())
    save(state_path,_calendar_state(dates,offset,extra,done,at,fresh) if priority else
         {'date_index':(offset+1)%len(dates) if fresh else offset,'date':str(date),
          'done_teams':[] if fresh else sorted(done),'checked_at':at})
    return {'sport':sport,'cycle_complete':fresh,'events':len(events),'rosters_fetched':completed,'date':str(date),
            **({'needs_calendar_followup':True} if followup else {})}


def _recent(path, field, at):
    """A partial local file cannot make a different team's catalog unavailable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        stamp = instant(data["observed_at"])
        if isinstance(data[field], list) and 0 <= (at - stamp).total_seconds() <= 21600:
            return data, stamp
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        pass
    return {}, None


def _latest(index, key, row, stamp):
    """One source identity per clock. Do not choose between conflicting copies."""
    old = index.get(key)
    if old is None or stamp > old[0]:
        index[key] = (stamp, row)
    elif stamp == old[0] and row != old[1]:
        index[key] = (stamp, None)


def load(directory,now):
    """Only bounded recent catalog snapshots; no member request fetches sources."""
    directory=Path(directory);at=datetime.fromisoformat(now.replace('Z','+00:00'))
    if directory.name in ('cod','valorant'):
        from .esports_discover import load as esports_load
        return esports_load(directory,now)
    sport = directory.name
    source = "espn" if sport in ESPN else sport
    prefix = f"{sport}:{source}:"
    events={};players={}
    for p in sorted((directory/'calendar').glob('*.json'))[-16:]:
        data, stamp = _recent(p, "events", at)
        for e in data.get("events", ()):
            if not isinstance(e, dict) or not str(e.get("id") or "").startswith(prefix):
                continue
            try:
                teams = e["teams"]
                valid = (e["sport"] == sport and e["source"] == source and e["status"] == "scheduled"
                         and instant(e["observed_at"]) == stamp and instant(e["start"]) > stamp
                         and isinstance(teams, list) and len(teams) == 2
                         and all(t["id"] and str(t["id"]).isalnum() and isinstance(t["aliases"], list)
                                 for t in teams) and str(teams[0]["id"]) != str(teams[1]["id"]))
            except (ValueError, TypeError, KeyError, OverflowError):
                valid = False
            # An official reschedule can cross midnight or the year boundary.
            # The capture clock wins over the date on the filename.
            _latest(events, e["id"], e if valid else None, stamp)
    live = [e for _, e in events.values() if e is not None]
    team_ids={str(t['id']) for e in live for t in e['teams']}
    for tid in sorted(team_ids):
        p=directory/'rosters'/(tid+'.json')
        data, stamp = _recent(p, "players", at)
        if "team" in data and (not isinstance(data["team"], dict) or str(data["team"].get("id")) != tid):
            continue
        for player in data.get("players", ()):
            if not isinstance(player, dict) or not str(player.get("id") or "").startswith(prefix):
                continue
            try:
                valid = (player["sport"] == sport and str(player["team_id"]) == tid
                         and instant(player["observed_at"]) == stamp
                         and isinstance(player["name"], str) and player["name"].strip()
                         and isinstance(player.get("aliases", []), list))
            except (ValueError, TypeError, KeyError, OverflowError):
                valid = False
            _latest(players, (player["id"],tid), player if valid else None, stamp)
    return live, [p for _, p in players.values() if p is not None]
