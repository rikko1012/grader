"""365Scores Challenger/WTA125 facts in separate level-specific stores.

No main-tour/Challenger pooling and no browser or credential workarounds.
Fraction numerators are explicit counts; comparison percentages are never
mistaken for player probabilities or service opportunities.
"""
from datetime import datetime,timedelta,timezone
import json
import os
import re
from .contracts import Event,Player,SourceId,StatObservation,now_utc,utc,parse_utc
from .expansion import Feed,_number

BASE='https://webws.365scores.com/web/'
PARAMS={'appTypeId':5,'langId':1,'timezoneName':'UTC'}
LEVELS={301:('Challenger','atp_challenger','atp'),302:('WTA 125K','wta125','wta')}
COUNTS={'Aces':'aces','Double Faults':'double_faults'}
FRACTIONS={'Break Points Won':'breakpoints_won','Service Games':'service_games_won',
           'Total Points Won':'points_won','Service Points':'service_points_won',
           '1st Serve Points Won':'first_serve_points_won','2nd Serve Points Won':'second_serve_points_won'}


def service_opportunities(statistics, ids):
    """Verified paired match counts, never comparison-share denominators.

    In particular, `Service Games` is each player's share of both players' won
    service games, NOT games served. Keep it out of this contract. Service-point
    totals must sum to the same match total reported for both players, and each
    player's total points won must reconcile with the other player's service.
    Ambiguous/duplicate rows leave these additional facts absent.
    """
    if len(ids) != 2:
        return {}
    rows = {}
    for row in statistics:
        pid = ids.get(str(row.get('competitorId')))
        name = row.get('name')
        if not pid or name not in ('Service Points', 'Total Points Won') or row.get('filterId') not in (None, -1):
            continue
        key = (pid, name)
        if key in rows:
            return {}
        part = re.fullmatch(r'(\d+)/(\d+) \((\d+(?:\.\d+)?)%\)', str(row.get('value', '')))
        if not part:
            return {}
        won, total = int(part[1]), int(part[2])
        if not 0 <= won <= total or total == 0:
            return {}
        rows[key] = (won, total)
    players = list(ids.values())
    if any((p, name) not in rows for p in players for name in ('Service Points', 'Total Points Won')):
        return {}
    a, b = players
    sa, sb = rows[a, 'Service Points'], rows[b, 'Service Points']
    ta, tb = rows[a, 'Total Points Won'], rows[b, 'Total Points Won']
    if not ta[1] == tb[1] == sa[1] + sb[1] == ta[0] + tb[0]:
        return {}
    if ta[0] != sa[0] + sb[1] - sb[0] or tb[0] != sb[0] + sa[1] - sa[0]:
        return {}
    return {a: {'service_points': sa[1], 'return_points': sb[1], 'return_points_won': sb[1]-sb[0]},
            b: {'service_points': sb[1], 'return_points': sa[1], 'return_points_won': sa[1]-sa[0]}}


def parse_games(body,observed):
    observed=utc(observed);out={}
    countries={c.get('id'):c.get('name') for c in body.get('countries') or []}
    competitions={c.get('id'):c for c in body.get('competitions') or []}
    for g in body.get('games') or []:
        comp=competitions.get(g.get('competitionId'),{});level=LEVELS.get(comp.get('countryId'))
        if not level or not g.get('id') or countries.get(comp['countryId'])!=level[0] or g.get('sportId')!=3 or comp.get('sportId')!=3:continue
        _,key,tour=level;players=[g.get('homeCompetitor') or {},g.get('awayCompetitor') or {}]
        if any(p.get('type')!=4 or not p.get('id') or not p.get('name') or p.get('sportId')!=3 for p in players):continue
        if players[0]['id']==players[1]['id']:continue
        try:start=utc(g.get('startTime'))
        except ValueError:continue
        if not start:continue
        status=str(g.get('statusText') or '')
        detail=' '.join(str(g.get(k) or '') for k in ('statusText','shortStatusText','winDescription'))
        if re.search(r'retir|walk|cancel|abandon|default|w/o',detail,re.I):continue
        final=g.get('statusGroup')==4 and status=='Ended'
        scheduled=g.get('statusGroup')==2
        if not final and not scheduled:continue
        eid=f'{tour}:365scores:{key}:{g["competitionId"]}:{g["id"]}'
        participants=[{'id':f'{tour}:player:365scores:{p["id"]}','name':p['name']} for p in players]
        for part,raw in zip(participants,players):
            # soccer-grades-1120: 365Scores' own long name when it differs ('Felipe Meligeni' / 'Felipe Meligeni Alves'):
            # an exact second name from the source, matched only by equality (expansion_history.player_names)
            if isinstance(raw.get('longName'),str) and raw['longName'].strip() and raw['longName']!=raw['name']:
                part['long_name']=raw['longName']
        f=out.setdefault(key,Feed())
        f.records.extend(Player(p['id'],tour,p['name'],source_ids=(SourceId('365scores',str(raw['id'])),),
            observed_at=observed,known_at=observed) for p,raw in zip(participants,players))
        f.records.append(Event(eid,tour,parse_utc(start).year,'unknown',None,None,start,'365scores',
            status='final' if final else 'scheduled',source_ids=(SourceId('365scores',str(g['id'])),),
            settlement_source='365scores',observed_at=observed,known_at=observed))
        match={'event_id':eid,'competition':key,'name':comp.get('name'),'start':start,
            'status':'final' if final else 'scheduled','participants':participants,'source_event_id':g['id'],
            'has_stats':g.get('hasStats') is True}
        f.matches.append(match)
        if not final:continue
        stages=sorted((x for x in g.get('stages') or [] if re.fullmatch(r'Set [1-3]',x.get('name','')) and x.get('isEnded') is True),key=lambda x:x['name'])
        values=[[_number(x.get(k)) for x in stages] for k in ('homeCompetitorScore','awayCompetitorScore')]
        valid=len(stages) in (2,3) and all(v is not None and v.is_integer() for row in values for v in row)
        valid=valid and all((max(a,b)==6 and min(a,b)<=4) or (max(a,b)==7 and min(a,b) in (5,6)) for a,b in zip(*values))
        if not valid:continue
        wins=[sum(a>b for a,b in zip(values[i],values[1-i])) for i in range(2)]
        if max(wins)!=2 or any(sum(a>b for a,b in zip(values[i][:-1],values[1-i][:-1]))>=2 for i in range(2)):continue
        if any(_number(p.get('score'))!=wins[i] for i,p in enumerate(players)):continue
        match['set_scores']={p['id']:values[i] for i,p in enumerate(participants)}
        for i,p in enumerate(participants):
            stats={'games_won':sum(values[i]),'games_played':sum(values[0])+sum(values[1]),'sets_won':wins[i],
                   'sets_played':len(stages),'tie_breakers_played':sum(max(a,b)==7 and min(a,b)==6 for a,b in zip(*values))}
            for stat,value in stats.items():
                f.records.append(StatObservation(eid,tour,p['id'],'player','full_game','no',stat,'count',value,'played',
                    '365scores',str(g['id']),True,observed,observed))
            for j,value in enumerate(values[i]):
                for stat,v in [('games_won',value),('games_played',values[0][j]+values[1][j])]:
                    f.records.append(StatObservation(eid,tour,p['id'],'player',f'set{j+1}','no',stat,'count',v,'played',
                        '365scores',str(g['id']),True,observed,observed))
    return out


def _serve_splits(statistics, ids, totals):
    """Second-serve exposure counts every failed first serve, including DFs.

    Some data sets count a double fault as a lost second-serve point. Others
    exclude it from both server and returner denominators. Require a unique,
    internally consistent pair of scorecards before saving either player.
    """
    if len(totals) != 2 or set(ids.values()) != set(totals):
        return {}
    rows = {}
    for row in statistics:
        name = row.get('name')
        if name not in ('Service Points', '1st Serve Points Won', '2nd Serve Points Won',
                        '2nd Return Points Won', 'Double Faults', 'Aces'):
            continue
        if row.get('filterId') not in (None, -1):
            continue
        pid = ids.get(str(row.get('competitorId')))
        if not pid or (pid, name) in rows:
            return {}
        raw = str(row.get('value', ''))
        if name in ('Double Faults', 'Aces'):
            if not re.fullmatch(r'[0-9]{1,5}', raw):
                return {}
            rows[pid, name] = int(raw)
        else:
            m = re.fullmatch(r'([0-9]{1,5})/([0-9]{1,5}) \((\d+(?:\.\d+)?)%\)', raw)
            if not m or int(m[1]) > int(m[2]):
                return {}
            rows[pid, name] = (int(m[1]), int(m[2]))
    if len(rows) != 12:
        return {}
    splits = {}
    a, b = totals
    for p, opponent in ((a, b), (b, a)):
        service_won, played = rows[p, 'Service Points']
        first_won, first_in = rows[p, '1st Serve Points Won']
        second_won, second_n = rows[p, '2nd Serve Points Won']
        returned, faced = rows[opponent, '2nd Return Points Won']
        df = rows[p, 'Double Faults']
        opportunities = played - first_in
        if (played != totals[p]['service_points'] or first_won + second_won != service_won
                or rows[p, 'Aces'] > service_won or df + second_won > opportunities
                or second_n not in (opportunities, opportunities - df)
                or faced != second_n or returned + second_won != second_n):
            return {}
        splits[p] = {'first_serve_in': first_in, 'second_serve_opportunities': opportunities}
    return splits


def parse_stats(body,match,observed,*,serve_splits=False):
    out=Feed();games=[g for g in body.get('games') or [] if str(g.get('id'))==str(match.get('source_event_id'))]
    if len(games)!=1 or match.get('status')!='final' or not match.get('set_scores'):return out
    verified=parse_games(body,observed).get(match['competition'],Feed())
    actual=next((m for m in verified.matches if m['event_id']==match['event_id']),None)
    if not actual or actual.get('set_scores')!=match['set_scores']:return out
    tour=match['event_id'].split(':')[0];ids={p['id'].split(':')[-1]:p['id'] for p in match['participants']}
    seen=set()
    for s in body.get('statistics') or []:
        # This endpoint was requested without a period filter: only match rows.
        if s.get('filterId') not in (None,-1):continue
        pid=ids.get(str(s.get('competitorId')));name=s.get('name');value=str(s.get('value',''))
        stat=COUNTS.get(name) or FRACTIONS.get(name)
        if not pid or not stat or (pid,stat) in seen:continue
        if name in COUNTS:
            if not re.fullmatch(r'\d+',value):continue
            n=int(value)
        else:
            parts=re.fullmatch(r'(\d+)/(\d+) \((\d+(?:\.\d+)?)%\)',value)
            if not parts or int(parts[1])>int(parts[2]):continue
            n=int(parts[1])
        seen.add((pid,stat))
        out.records.append(StatObservation(match['event_id'],tour,pid,'player','full_game','no',stat,'count',n,
            'played','365scores',str(match['source_event_id']),True,utc(observed),utc(observed)))
    totals = service_opportunities(body.get('statistics') or [], ids)
    if serve_splits and [p['id'] for p in match['participants']] == [p['id'] for p in actual['participants']]:
        for pid, fields in _serve_splits(body.get('statistics') or [], ids, totals).items():
            totals[pid].update(fields)
    for pid, counts in totals.items():
        for stat, value in counts.items():
            out.records.append(StatObservation(match['event_id'],tour,pid,'player','full_game','no',stat,'count',value,
                'played','365scores',str(match['source_event_id']),True,utc(observed),utc(observed)))
    return out


def collect(catalogs,get,persist,directory,persist_backfill=None):
    """Live window (yesterday..+2) then one 7-day backfill window on this source's OWN cursor.

    The cursor lives in challenger-state.json and advances only when the 365Scores backfill window was fetched and
    stored (2026-11-18: it shared the ESPN cursor and moved on after a 365Scores timeout, leaving permanent holes).
    persist_backfill (may decline at the storage budget) stores the older window; None = persist.
    """
    from .expansion_history import atomic_json
    from . import net
    persist_backfill=persist_backfill or persist
    errors=[];today=datetime.now(timezone.utc).date();path=directory/'challenger-state.json'
    try:state=json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError):state={}
    if not isinstance(state,dict):state={}
    try:offset=max(1,min(90,int(state.pop('_offset',1))))
    except (TypeError,ValueError):offset=1
    try:
        for phase,(a,b) in [('live',(today-timedelta(days=1),today+timedelta(days=2))),
                            ('backfill',(today-timedelta(days=min(90,offset+6)),today-timedelta(days=offset)))]:
            try:
                data=get(BASE+'games/allscores/',{**PARAMS,'sports':3,'startDate':a.strftime('%d/%m/%Y'),
                                                  'endDate':b.strftime('%d/%m/%Y')},timeout=20)
            except (net.HttpError,ValueError,OSError) as exc:
                errors.append(type(exc).__name__);continue
            stored=True
            checked=now_utc()
            for comp,feed in parse_games(data,checked).items():
                kept=(persist_backfill if phase=='backfill' else persist)(feed,comp) is not False
                if phase=='live' and kept:
                    from forecast_feedback import event_clock
                    event_clock.record("challenger",directory,"tennis",data,feed.matches,checked)
                stored=kept and stored
            if phase=='backfill' and stored:
                offset=1 if offset+7>90 else offset+7
        pending=[m for comp in ('atp_challenger','wta125') for m in catalogs.get(comp,{}).values()
                 if m.get('set_scores') and m.get('has_stats') and (not state.get(m['event_id']) or
                 (datetime.now(timezone.utc)-parse_utc(state[m['event_id']])).total_seconds()>=86400)]
        pending.sort(key=lambda m:(state.get(m['event_id']) or '',-parse_utc(m['start']).timestamp()))
        # Leave budget for the independent ATP/WTA serve collector.
        for m in pending[:4]:
            try:
                body=get(BASE+'game/stats/',{**PARAMS,'games':m['source_event_id']})
                capture = os.environ.get('SCOUT_TENNIS_SERVES_1213', '1') == '1'
                persist(parse_stats(body,m,now_utc(),serve_splits=capture),m['competition'])
                state[m['event_id']]=now_utc()
            except (net.HttpError,ValueError,OSError) as exc:
                state[m['event_id']]=now_utc();errors.append(type(exc).__name__)
    except (net.HttpError,ValueError,OSError) as exc:errors.append(type(exc).__name__)
    finally:
        cutoff=utc(datetime.now(timezone.utc)-timedelta(days=100))
        atomic_json(path,{**{k:v for k,v in state.items() if isinstance(v,str) and v>=cutoff},'_offset':offset})
    return errors
