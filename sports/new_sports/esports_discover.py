"""Bounded upcoming event roster capture, sharing the history worker's source holds."""
import json
import re
from requests import HTTPError
from datetime import datetime,timezone
from pathlib import Path
from bs4 import BeautifulSoup
from . import esports_entities,history,facts
from .archive import save
from .collect import Client


def targets(sport,html,*,unresolved=None,active=None,pairs=None):
    if sport=='cod':
        page=history.cod_page(html);out={};found=False
        if active is not None:
            from .cod_active import current
            active.update(current(page))
        for q in page.get('trpcState',{}).get('json',{}).get('queries',[]):
            if (q.get('queryKey') or [[]])[0][-1:]!=['fetchUpcomingMatches']:continue
            found=True
            rows=q.get('state',{}).get('data')
            if not isinstance(rows,list):raise ValueError('CoD upcoming index schema changed')
            for m in rows:
                if m.get('status')=='upcoming' and str(m.get('id','')).isdigit():
                    if unresolved is not None and any(
                            k in m and m[k] is None and m.get(f'team{i}') is None
                            for i,k in ((1,'team_1_id'),(2,'team_2_id'))):
                        unresolved.add(str(m['id']))
                    out[str(m['id'])]=f'https://breakingpoint.gg/match/{m["id"]}'
        if not found:raise ValueError('CoD upcoming index missing')
        return out
    if sport!='valorant':raise ValueError('unsupported esports source')
    s=BeautifulSoup(html,'html.parser');anchors=s.select('a.match-item[href]')
    if not anchors:raise ValueError('Valorant upcoming index missing')
    out={}
    for a in anchors:
        if a.select_one('.mod-live'):continue
        mid=re.match(r'^/(\d+)/[a-zA-Z0-9-]+$',a['href'])
        if mid and unresolved is not None:
            teams=a.select('.match-item-vs-team-name')
            if len(teams)==2 and any(t.get_text(strip=True).upper()=='TBD' for t in teams):
                unresolved.add(mid[1])
            elif len(teams)==2 and pairs is not None:
                pairs[mid[1]] = tuple(sorted(esports_entities.key(t.get_text(' ',strip=True)) for t in teams))
        if mid:out[mid[1]]='https://www.vlr.gg'+a['href']
    return out


def waiting_for_teams(sport, raw, mid):
    """Only explicit upcoming placeholders qualify. Schema errors remain errors."""
    if sport == 'cod':
        m = history.cod_page(raw).get('initialMatchState') or {}
        if (str(m.get('id')) != str(mid) or m.get('status') != 'upcoming'
                or not m.get('event_id') or not esports_entities.utc(m.get('datetime'))):
            return False
        pending = False
        for i in (1, 2):
            field = f'team_{i}_id'
            team = m.get(f'team{i}')
            if field not in m or not isinstance(team, dict):
                return False
            if m[field] is None and not team.get('id') and not team.get('name'):
                pending = True
            elif not m[field] or team.get('id') != m[field] or team.get('event_id') != m['event_id']:
                return False
        return pending
    page = BeautifulSoup(raw, 'html.parser')
    sides = page.select('.match-header-link')
    if len(sides) != 2 or not page.select_one('.match-header-vs-note.mod-upcoming'):
        return False
    pending = False
    for side in sides:
        if not side.get('href') and side.get_text(strip=True).upper() == 'TBD':
            pending = True
        elif not re.match(r'^/team/\d+/', side.get('href', '')) or not side.select_one('.wf-title-med'):
            return False
    return pending


def batch(sport,day,root,max_details=4,client=None):
    client=client or Client(max_details+1);directory=Path(root)/sport/'upcoming'
    url='https://breakingpoint.gg/matches' if sport=='cod' else 'https://www.vlr.gg/matches/?all=1'
    unresolved=set()
    active={}
    pairs={}
    todo=targets(sport,client.get(url),unresolved=unresolved,active=active,pairs=pairs)
    if len(todo)>500:raise ValueError('upcoming index exceeds bounded catalog')
    at=datetime.now(timezone.utc).isoformat()
    # This replaces eligibility immediately: removed/live events cannot survive
    # through an older cached detail while a later batch refreshes other events.
    eligible=[mid for mid in todo if mid not in unresolved]
    save(directory/'index.json',{'observed_at':at,'ids':eligible,'pending_teams':sorted(unresolved),
                                  **({'current':active} if active else {})})
    for mid in unresolved:
        # Never resurrect a prior roster when the index becomes concrete again.
        if (directory/(mid+'.json')).exists():
            save(directory/(mid+'.json'),{'pending_teams':True,'observed_at':at})
    ordered=sorted(eligible,key=lambda mid:(directory/(mid+'.json')).stat().st_mtime if (directory/(mid+'.json')).exists() else 0)
    details=max_details
    offered=[]
    if sport=="valorant" and max_details>=2 and len(ordered)>max_details:
        # A changed book time gets a chance to find a fresh official clock.
        # This only orders requests. A book pairing never proves a fixture.
        from .vlr_priority import offered_matches
        offered=offered_matches(root,ordered,pairs,at,max_details)
        ordered=offered+[mid for mid in ordered if mid not in offered]
    if sport=="cod" and max_details>=2:
        # Verify both near-term slots together. Keep at least one rotating detail,
        # and reserve one existing request for the official series results.
        if max_details>=4:
            details-=1
        top=eligible[:min(2,details-1)]
        ordered=top+[k for k in ordered if k not in top]
    tournament=None
    late_detail=False
    fetched=0;errors=[];pending=sorted(unresolved)
    for mid in ordered[:details]:
        try:
            raw=client.get(todo[mid])
        except HTTPError as exc:
            code=getattr(exc.response,'status_code',None)
            if code not in (404,410):
                raise
            error={'event':mid,'reason':'detail_unavailable','http':code}
            errors.append(error)
            save(directory/(mid+'.json'),{'error':error,'observed_at':datetime.now(timezone.utc).isoformat()})
            continue
        seen=datetime.now(timezone.utc).isoformat()
        try:
            event,players=esports_entities.cod(raw,seen) if sport=='cod' else esports_entities.valorant(raw,mid,seen)
            if event['id'].rsplit(':',1)[-1]!=mid:raise ValueError('event detail identity mismatch')
        except (ValueError,KeyError,TypeError) as exc:
            if str(exc) in ('CoD tournament team mismatch', 'Valorant teams missing') and waiting_for_teams(sport,raw,mid):
                pending.append(mid)
                save(directory/(mid+'.json'),{'pending_teams':True,'observed_at':seen})
                fetched+=1
                continue
            # A TBD opponent or malformed detail must not pin the oldest-first
            # cursor forever. Invalidate its eligibility, save the attempted time,
            # and retry after the other events. Immutable facts remain untouched.
            error={'event':mid,'reason':'invalid_event_or_roster'}
            errors.append(error)
            save(directory/(mid+'.json'),{'error':error,'observed_at':seen})
            fetched+=1
            continue
        if sport=='cod':
            facts.cod_fixture(directory.parent, event, players, seen)
        else:
            facts.append(directory.parent,sport,'event',event['id'],event,seen)
            facts.append(directory.parent,sport,'roster',event['id'],players,seen)
        if sport=='cod' and not tournament:
            tournament=(event.get('context') or {}).get('tournament_id')
        from forecast_feedback import event_clock
        event_clock.record("schedule",root,sport,[event])
        detail={'event':event,'players':players}
        if (sport=='cod' and event.get('status')=='scheduled'
                and datetime.fromisoformat(event['start'])<=datetime.fromisoformat(seen)):
            from .cod_delayed import evidence
            check = evidence(raw, mid, seen)
            if check:
                detail['unplayed'] = check
                late_detail = True
        if sport=='valorant':
            from .vlr_priority import related
            detail['related']=related(raw,mid)
        save(directory/(mid+'.json'),detail);fetched+=1
    if tournament and details<max_details:
        from .cod_extra import refresh
        try:
            refresh(directory.parent,tournament,client)
        except HTTPError as exc:
            if getattr(exc.response,'status_code',None) not in (404,410):raise
            errors.append({'event':str(tournament),'reason':'series_index_unavailable'})
        except (ValueError,KeyError,TypeError):
            errors.append({'event':str(tournament),'reason':'series_index_invalid'})
    return {'sport':sport,'events':len(todo),'fetched':fetched,'errors':errors,'pending_teams':pending,
            **({'active_fixture_checks':len(offered)} if offered else {}),
            'checked_at':datetime.now(timezone.utc).isoformat(),'cycle_complete':len(eligible)<=details,
            **({'needs_calendar_followup': True} if late_detail or active else {})}


def load(directory,now):
    directory=Path(directory)/'upcoming';index=directory/'index.json'
    if not index.exists():return [],[]
    data=json.loads(index.read_text());at=datetime.fromisoformat(now.replace('Z','+00:00'))
    if not 0<=(at-datetime.fromisoformat(data['observed_at'])).total_seconds()<=21600:return [],[]
    events=[];players=[]
    for mid in data['ids'][:500]:
        if not str(mid).isdigit():raise ValueError('invalid event file identity')
        p=directory/(str(mid)+'.json')
        if not p.exists():continue
        d=json.loads(p.read_text())
        if d.get('error') or d.get('pending_teams'):continue
        e=d['event']
        if not 0<=(at-datetime.fromisoformat(e['observed_at'])).total_seconds()<=21600:continue
        events.append(e);players.extend(d['players'])
    return events,players
