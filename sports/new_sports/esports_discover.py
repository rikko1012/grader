"""Bounded upcoming event roster capture, sharing the history worker's source holds."""
import json
import re
from datetime import datetime,timezone
from pathlib import Path
from bs4 import BeautifulSoup
from . import esports_entities,history,facts
from .archive import save
from .collect import Client


def targets(sport,html):
    if sport=='cod':
        page=history.cod_page(html);out={};found=False
        for q in page.get('trpcState',{}).get('json',{}).get('queries',[]):
            if (q.get('queryKey') or [[]])[0][-1:]!=['fetchUpcomingMatches']:continue
            found=True
            rows=q.get('state',{}).get('data')
            if not isinstance(rows,list):raise ValueError('CoD upcoming index schema changed')
            for m in rows:
                if m.get('status')=='upcoming' and str(m.get('id','')).isdigit():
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
        if mid:out[mid[1]]='https://www.vlr.gg'+a['href']
    return out


def batch(sport,day,root,max_details=4,client=None):
    client=client or Client(max_details+1);directory=Path(root)/sport/'upcoming'
    url='https://breakingpoint.gg/matches' if sport=='cod' else 'https://www.vlr.gg/matches'
    todo=targets(sport,client.get(url))
    if len(todo)>500:raise ValueError('upcoming index exceeds bounded catalog')
    at=datetime.now(timezone.utc).isoformat()
    # This replaces eligibility immediately: removed/live events cannot survive
    # through an older cached detail while a later batch refreshes other events.
    save(directory/'index.json',{'observed_at':at,'ids':list(todo)})
    ordered=sorted(todo,key=lambda mid:(directory/(mid+'.json')).stat().st_mtime if (directory/(mid+'.json')).exists() else 0)
    fetched=0;errors=[]
    for mid in ordered[:max_details]:
        raw=client.get(todo[mid]);seen=datetime.now(timezone.utc).isoformat()
        try:
            event,players=esports_entities.cod(raw,seen) if sport=='cod' else esports_entities.valorant(raw,mid,seen)
            if event['id'].rsplit(':',1)[-1]!=mid:raise ValueError('event detail identity mismatch')
        except (ValueError,KeyError,TypeError):
            # A TBD opponent or malformed detail must not pin the oldest-first
            # cursor forever. Invalidate its eligibility, save the attempted time,
            # and retry after the other events. Immutable facts remain untouched.
            error={'event':mid,'reason':'invalid_event_or_roster'}
            errors.append(error)
            save(directory/(mid+'.json'),{'error':error,'observed_at':seen})
            fetched+=1
            continue
        facts.append(directory.parent,sport,'event',event['id'],event,seen)
        facts.append(directory.parent,sport,'roster',event['id'],players,seen)
        save(directory/(mid+'.json'),{'event':event,'players':players});fetched+=1
    return {'sport':sport,'events':len(todo),'fetched':fetched,'errors':errors,
            'checked_at':datetime.now(timezone.utc).isoformat(),'cycle_complete':len(todo)<=max_details}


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
        if d.get('error'):continue
        e=d['event']
        if not 0<=(at-datetime.fromisoformat(e['observed_at'])).total_seconds()<=21600:continue
        events.append(e);players.extend(d['players'])
    return events,players
