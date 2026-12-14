"""Automatic one-year esports backfill using observed public archive links.

Valorant pages and CoD tournaments are separate cursor namespaces from recent
results. No ID guessing, no login, no source blocking workarounds.
"""
import json
from datetime import datetime,timedelta,timezone
from pathlib import Path

from . import collect,history


def save(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix('.tmp');temp.write_text(json.dumps(data));temp.replace(path)


def batch(sport,day,root,max_details=4,client=None):
    if sport not in ('valorant','cod'):raise ValueError('not an esports archive')
    client=client or collect.Client(max_details+2)
    path=Path(root)/sport/'archive.json'
    state=json.loads(path.read_text()) if path.exists() else {}
    cutoff=day-timedelta(days=365)
    if sport=='valorant':
        page=int(state.get('page',1))
        if not 1<=page<=2000:raise ValueError('archive page limit reached; inspect source pagination')
        todo=collect.targets(sport,day,client,page=page)
        from .vlr_priority import missing
        priority=missing(path.parent,min(2,max_details-1))
        extra=None
        if priority:
            extra=collect.collect(sport,day,root,len(priority),client,target_list=priority,cursor_name='vlr-related')
        report=collect.collect(sport,day,root,max_details-len(priority),client,target_list=todo,cursor_name=f'archive-{page}')
        if extra:
            report['related_details']=extra['fetched']
            report['new_rows']+=extra['new_rows']
            report['errors'].extend(extra['errors'])
        complete=report['cycle_complete']
        newest=report.get('newest_start')
        boundary=bool(complete and newest and datetime.fromisoformat(newest).date()<cutoff)
        if complete:state['page']=1 if boundary else page+1
        report.update(archive_page=page,year_cycle_complete=boundary)
    else:
        catalog=path.parent/'event-catalog.json'
        now=datetime.now(timezone.utc).timestamp()
        if not catalog.exists() or now-catalog.stat().st_mtime>86400:
            p=history.cod_page(client.get('https://breakingpoint.gg/matches'))
            if not isinstance(p.get('allEvents'),list):raise ValueError('CoD event catalog missing')
            save(catalog,p['allEvents'])
        events=[e for e in json.loads(catalog.read_text())
                if str(e.get('id','')).isdigit() and e.get('end_date') and str(e['end_date'])[:10]>=str(cutoff)]
        events.sort(key=lambda e:(str(e['end_date']),int(e['id'])),reverse=True)
        if not events:raise ValueError('CoD archive has no dated tournaments')
        # Resume by source ID, not list offset; a new event must not move the cursor.
        eid=state.get('event_id');idx=next((i for i,e in enumerate(events) if e['id']==eid),0)
        event=events[idx]
        from requests import HTTPError
        try:
            p=history.cod_page(client.get(f'https://breakingpoint.gg/events/{event["id"]}'))
        except HTTPError as exc:
            code = getattr(exc.response, "status_code", None)
            if code not in (404, 410) or any(k.lower() == "retry-after" for k in exc.response.headers):
                raise
            # A missing event page cannot make a complete season. Move only
            # the outer rotation. Keep its match cursor and durable scores.
            # Report an error even when the entire current catalog is missing.
            now_at = datetime.now(timezone.utc).isoformat()
            state.setdefault("missing_indexes", {})[str(event["id"])] = {"at": now_at, "http": code}
            state["event_id"] = events[(idx+1) % len(events)]["id"]
            state["last_batch_at"] = now_at
            save(path, state)
            return dict(sport="cod", date=str(day), found=0, fetched=0, new_rows=0,
                        archive_event=event["id"], archive_events=len(events), cycle_complete=False,
                        year_cycle_complete=False, unavailable=1, index_gaps=len(state["missing_indexes"]),
                        errors=[dict(event=str(event["id"]), reason="archive_index_unavailable", http=code)])
        if not isinstance(p.get('matches'),list):raise ValueError('CoD event match list missing')
        todo=[(f'https://breakingpoint.gg/match/{m["id"]}',m) for m in p['matches']
              if m.get('status')=='complete' and str(m.get('id','')).isdigit()]
        report=collect.collect(sport,day,root,max_details,client,target_list=todo,cursor_name=f'event-{event["id"]}',
                               tournament=p.get("event"))
        gaps = state.get("missing_indexes", {})
        if report["cycle_complete"] and not report.get("errors") and todo:
            gaps.pop(str(event["id"]), None)
        active_gaps = set(gaps).intersection(str(v["id"]) for v in events)
        if active_gaps:
            report["index_gaps"] = len(active_gaps)
        boundary=bool(report['cycle_complete'] and idx==len(events)-1 and not active_gaps)
        state['event_id']=events[(idx+1)%len(events)]['id'] if report['cycle_complete'] else event['id']
        report.update(archive_event=event['id'],archive_events=len(events),year_cycle_complete=boundary)
    state['last_batch_at']=datetime.now(timezone.utc).isoformat()
    save(path,state)
    return report
