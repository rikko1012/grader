"""Bounded new-sport collection CLI. Separate per-sport research stores, no grades.

python -m sports.new_sports.collect --sport nhl --date 2026-12-10 --root PATH
At most 1 index + 8 detail requests (+ 1 NHL starter report), rate limited.
"""
import argparse
import os
import sqlite3
from contextlib import closing
import json
import time
from datetime import date,datetime,timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlencode

from requests import HTTPError
from requests.exceptions import SSLError

from . import history,store
from .catalog import NEW_SPORTS

ESPN={'wnba':'basketball/wnba','cbb':'basketball/mens-college-basketball','cfb':'football/college-football'}


def response_limit(url):
    """Large college slates need more room than individual player box scores."""
    parsed=urlsplit(url)
    indexes={'/apis/site/v2/sports/'+path+'/scoreboard' for path in ESPN.values()}
    if parsed.scheme=='https' and parsed.hostname=='site.api.espn.com' and parsed.path in indexes:
        return 8_000_000
    return 2_000_000


class Client:
    def __init__(self, budget=9):
        self.remaining=budget
        self.last=0
        # Keep the CLI ceiling (9 requests, or 10 with the NHL starter
        # report). Only the smaller GitHub batches can use a spare slot.
        self.retry_slot=(budget<9 and os.environ.get("GITHUB_ACTIONS")=="true"
                         and os.environ.get("SCOUT_HISTORY_RECOVERY","1")!="0")

    def get(self,url):
        import requests
        if self.remaining<=0:
            raise RuntimeError('request budget exhausted')
        self.remaining-=1
        try:
            return self._read(url)
        except (requests.Timeout,requests.exceptions.ChunkedEncodingError,requests.HTTPError,
                requests.ConnectionError) as exc:
            response=getattr(exc,'response',None)
            code=getattr(response,'status_code',None)
            # A catalogued tournament index has occasionally returned 404
            # on a single read and succeeded at the identical URL later.
            # Only this public index can use the runner's existing spare slot.
            prefix = "https://breakingpoint.gg/events/"
            index_miss = code == 404 and url.startswith(prefix) and url[len(prefix):].isascii() and url[len(prefix):].isdigit()
            if (not self.retry_slot or isinstance(exc,requests.exceptions.SSLError)
                    or (isinstance(exc,requests.HTTPError) and code not in (408,500,502,503,504) and not index_miss)
                    or (response is not None and any(k.lower() == "retry-after" for k in response.headers))):
                raise
            self.retry_slot=False
            time.sleep(3)
            # No change of source, request or identity. Any second failure
            # goes to the durable queue with its normal cooldown.
            return self._read(url)

    def _read(self,url):
        import requests
        time.sleep(max(0,1.0-(time.monotonic()-self.last)))
        self.last=time.monotonic()
        requested=time.time()
        self.index_date=None
        with requests.get(url,timeout=(5,20),stream=True,headers={'User-Agent':'PropGrader research collector/1.0'}) as r:
            r.raise_for_status()  # 403/429 stop; never rotate IPs or retry blocked requests
            parts=[];size=0;limit=response_limit(url)
            for part in r.iter_content(65536):
                size+=len(part)
                if size>limit:
                    raise ValueError('source response exceeds bounded size limit')
                parts.append(part)
            if getattr(self,"observe_index",False):
                headers=getattr(r,"headers",None) or {}
                self.index_date=(headers.get("Date"),headers.get("Age"),requested)
        return b''.join(parts).decode('utf-8')


def mlb_completed(event):
    """MLB includes canceled games in the 'Final' bucket. Shortened finals still count."""
    status = event.get("status") or {}
    detail = str(status.get("detailedState") or "").strip().lower()
    return (status.get("abstractGameState") == "Final" and status.get("codedGameState") != "C"
            and not detail.startswith(("cancelled", "canceled", "postponed", "suspended")))


def _index_proof(client, sport, day, raw):
    root=getattr(client,"observe_index",None)
    if not root:
        return
    try:
        from . import index_clocks
        client.index_proof=index_clocks.capture(root,sport,day,raw,getattr(client,"index_date",None))
    except Exception as exc:
        # A diagnostic can never consume a target, reset a cursor or stop the live collector.
        client.index_proof={"error":type(exc).__name__}


def targets(sport, day, client, page=1):
    """Yield completed detail targets. IDs come from returned indexes, never names."""
    if sport in ESPN:
        base='https://site.api.espn.com/apis/site/v2/sports/'+ESPN[sport]
        groups='&groups=80' if sport=='cfb' else '&groups=50' if sport=='cbb' else ''
        d=json.loads(client.get(f'{base}/scoreboard?dates={day:%Y%m%d}&limit=500{groups}'))
        if not isinstance(d.get('events'),list):raise ValueError('ESPN event index missing')
        _index_proof(client,sport,day,d)
        return [(f'{base}/summary?event={e["id"]}',e) for e in d.get('events',[]) if e.get('status',{}).get('type',{}).get('completed')]
    if sport=='mlb':
        d=json.loads(client.get(f'https://statsapi.mlb.com/api/v1/schedule?sportId=1&date={day}'))
        if not isinstance(d.get('dates'),list):raise ValueError('MLB date index missing')
        _index_proof(client,sport,day,d)
        return [(f'https://statsapi.mlb.com/api/v1/game/{e["gamePk"]}/boxscore',e) for x in d.get('dates',[]) for e in x.get('games',[])
                if mlb_completed(e)]
    if sport=='nhl':
        d=json.loads(client.get(f'https://api-web.nhle.com/v1/score/{day}'))
        if not isinstance(d.get('games'),list):raise ValueError('NHL game index missing')
        _index_proof(client,sport,day,d)
        return [(f'https://api-web.nhle.com/v1/gamecenter/{e["id"]}/boxscore',e) for e in d.get('games',[]) if e.get('gameState') in ('FINAL','OFF')]
    if sport=='valorant':
        from bs4 import BeautifulSoup
        s=BeautifulSoup(client.get('https://www.vlr.gg/matches/results'+(f'/?page={int(page)}' if page!=1 else '')),'html.parser')
        out={}
        for a in s.select('a.match-item[href]'):
            href=a['href'];mid=href.split('/')[1]
            if mid.isdigit():
                out[mid]=(urljoin('https://www.vlr.gg',href),{'id':mid})
        if not out:raise ValueError('Valorant result index missing')
        return list(out.values())
    if sport=='cod':
        p=history.cod_page(client.get('https://breakingpoint.gg/matches'))
        out={};found=False
        for q in p.get('trpcState',{}).get('json',{}).get('queries',[]):
            if q.get('queryKey',[[]])[0][-1:]!=['fetchCompletedMatches']:
                continue
            found=True
            for m in q.get('state',{}).get('data') or []:
                if str(m.get('id','')).isdigit() and m.get('status')=='complete':
                    out[str(m['id'])]=(f'https://breakingpoint.gg/match/{m["id"]}',m)
        if not found:raise ValueError('CoD result index missing')
        return list(out.values())
    raise ValueError('unsupported sport')


def _box_starts(rows, data):
    """Official final box only. Neither order nor minutes proves a goalie start."""
    result = {}
    seen = set()
    for side in ('homeTeam', 'awayTeam'):
        players = data['playerByGameStats'].get(side, {}).get('goalies', [])
        ids = [str(p.get('playerId')) for p in players]
        if seen.intersection(ids) or len(set(ids)) != len(ids):
            return rows
        seen.update(ids)
        if (not all(i.isdigit() for i in ids)
                or not all(type(p.get('starter')) is bool for p in players)
                or sum(p['starter'] for p in players) != 1):
            continue
        for player in players:
            result[str(player['playerId'])] = player['starter']
    for row in rows:
        pid = row['player_id'].rsplit(':', 1)[-1]
        if row['context']['role'] == 'goalie' and pid in result:
            row['context'].update(goalie_started=result[pid], goalie_started_source='NHL boxscore.starter')
    return rows


def collect(sport, day, root, max_details=8, client=None, *, target_list=None, cursor_name=None, tournament=None):
    if sport not in NEW_SPORTS or not 1<=max_details<=8:
        raise ValueError('unsupported sport or request budget')
    if client is None:
        client=Client(max_details+1+(sport=='nhl'))
        if target_list is None and sport in (*ESPN, 'nhl','mlb') and not os.environ.get("GITHUB_ACTIONS"):
            client.observe_index=Path(root)
    path=Path(root)/sport/'history.db'
    try:
        todo=targets(sport,day,client) if target_list is None else target_list
    except SSLError as exc:
        if sport == "cbb":
            exc.failed_target = "index"
        raise
    report={'sport':sport,'date':str(day),'found':len(todo),'fetched':0,'new_rows':0,'errors':[]}
    if getattr(client,"index_proof",None):
        report['index_proof']=client.index_proof
    if sport == "cbb" and target_list is None:
        report["index_read"] = True
    # Rotate within a day's slate so bounded runs do not starve later games.
    # One cursor per day: alternating current slates and backfill must not reset
    # each other's progress. Recent esports indexes are not historical day APIs.
    name=cursor_name or ('recent' if sport in ('cod','valorant') else str(day))
    if not all(c.isalnum() or c in '-_' for c in name):raise ValueError('invalid cursor name')
    cursor=path.parent/'cursors'/(name+'.json');offset=0;newest=None
    c = {}
    if cursor.exists():
        c=json.loads(cursor.read_text());offset=int(c.get('offset',0));newest=c.get('newest_start')
    offset=offset%max(1,len(todo))
    # Advancing to the next tournament closes this rotation. Do not wrap
    # the final batch back to the head, which fetched duplicate boxes and
    # then skipped those games on the next corrections pass. Resume old
    # wrapped offsets from the beginning once. Replays are idempotent.
    tournament_pass = sport=="cod" and name.startswith("event-")
    if tournament_pass and not c.get("no_wrap") and offset % max_details:
        offset=0
    if offset==0:newest=None
    picked=todo[offset:offset+max_details] if tournament_pass else (todo[offset:]+todo[:offset])[:max_details]
    cbb_pending = set(_missing_cbb(path,events=[str(e["id"]) for _,e in picked])) if sport == "cbb" else set()
    goalie_summary = None
    if sport == 'nhl' and picked:
        ids = [str(event['id']) for _, event in picked]
        if not all(mid.isdigit() for mid in ids):
            raise ValueError('invalid NHL game identifier')
        query = urlencode({'isAggregate': 'false', 'isGame': 'true', 'limit': 100,
                           'cayenneExp': ' or '.join('gameId='+mid for mid in ids)})
        try:
            goalie_summary = json.loads(client.get('https://api.nhle.com/stats/rest/en/goalie/summary?'+query))
        except HTTPError as exc:
            if getattr(exc.response, 'status_code', None) != 400:
                raise
            report['goalie_fallback'] = 'boxscore_400'
        else:
            goalie_observed = datetime.now(timezone.utc).isoformat()
            history.nhl_goalie_starts([], goalie_summary, goalie_observed)
    cursor.parent.mkdir(parents=True,exist_ok=True)
    recheck = (sport=="cod" and cursor_name is None
               and os.environ.get("SCOUT_COD_RECHECK_1213","1")=="1")
    # One bounded set of unresolved score-only results per tournament.
    # They never count as player coverage or suppress the next rotation.
    score_archive = (sport == "cod" and tournament is not None
                     and os.environ.get("SCOUT_COD_SERIES_ONLY_1213","1")=="1")
    scores = dict(c.get("series_only",{})) if sport=="cod" else {}
    receipts = {}
    if recheck:
        from . import cod_recovery
        latest = {str(ev.get("id")) for _,ev in todo[:64]}
        if isinstance(c.get("verified"),dict):
            receipts = {k:v for k,v in c["verified"].items() if k in latest}

    def checkpoint():
        attempted = report["fetched"] + report.get("unavailable",0) + report.get("reused_results",0)
        state = {"date":str(day), "offset":(offset+attempted)%max(1,len(todo)), "newest_start":newest}
        if tournament_pass:
            state["no_wrap"] = True
        if scores:
            state["series_only"] = scores
        if receipts:
            state["verified"] = dict(list(receipts.items())[-64:])
        tmp=cursor.with_suffix(".tmp")
        tmp.write_text(json.dumps(state))
        tmp.replace(cursor)

    for url,event in picked:
        age = None
        if recheck:
            mid = str(event.get("id"))
            age = cod_recovery.correction_age(path,event,receipts.get(mid),datetime.now(timezone.utc))
            if age is not None and age < 3600:
                report["reused_results"]=report.get("reused_results",0)+1
                checkpoint()
                continue
        try:
            raw=client.get(url)
        except SSLError as exc:
            if sport == "cbb" and str(event.get("id")).isascii() and str(event.get("id")).isdigit():
                exc.failed_target = str(event["id"])
            raise
        except HTTPError as exc:
            code=getattr(exc.response,'status_code',None)
            headers = getattr(exc.response,"headers",None) or {}
            if (age is not None and code in (500,502,503,504)
                    and not any(k.lower()=="retry-after" for k in headers)):
                # A failed correction is not a successful check. Retain the
                # true timestamp, resume at the next game, and stop this batch.
                report.setdefault("deferred_corrections",[]).append(
                    dict(event=mid, reason="detail_recheck_unavailable", http=code,
                         last_verified=receipts[mid]["checked"]))
                report["unavailable"]=report.get("unavailable",0)+1
                checkpoint()
                break
            if sport!='cod' or code not in (404,410):
                raise
            from .cod_recovery import already_complete
            # A dead URL must not pin an entire sport's cursor. Never discard prior
            # results or stamp a missing detail as freshly verified. Gaps remain
            # visible and retry on the next pass, along with deferred corrections.
            item={'event':str(event['id']),'reason':'detail_unavailable','http':code}
            if already_complete(path,event):
                report.setdefault('deferred_corrections',[]).append(item)
            else:
                report['errors'].append(item)
            report['unavailable']=report.get('unavailable',0)+1
        else:
            at=datetime.now(timezone.utc).isoformat()
            if sport in ESPN:
                body=json.loads(raw)
                rows=history.espn_box(body,sport,at)
                if sport == "cbb" and any(r["event_id"] != "cbb:espn:"+str(event["id"]) for r in rows):
                    raise ValueError("CBB box does not match the scheduled game")
                if sport == "cbb" and str(event["id"]) in cbb_pending:
                    if not _confirmed_cbb_box(body,str(event["id"]),rows):
                        rows=[]
            elif sport=='mlb':rows=history.mlb_box(json.loads(raw),event['gamePk'],event['gameDate'],at,completed=True)
            elif sport=='nhl':
                data=json.loads(raw)
                if 'id' in data and str(data['id'])!=str(event['id']):
                    raise ValueError('NHL box does not match the scheduled game')
                rows=history.nhl_box(data,at)
                if report.get('goalie_fallback') and rows:
                    rows=_box_starts(rows,data)
            elif sport=='valorant':rows=history.vlr_match(raw,str(event['id']),at)
            else:
                rows=history.cod_match(raw,at)
                if any(r['event_id']!='cod:breakingpoint:'+str(event['id']) for r in rows):
                    raise ValueError('CoD detail does not match scheduled source ID')
            if goalie_summary is not None:
                rows=history.nhl_goalie_starts(rows,goalie_summary,goalie_observed)
            # Writer only. An older observation keeps its original evidence;
            # a later correction follows the ordinary append-only store rules.
            if sport == 'nhl' and rows and os.getenv("SPORTS_NHL_GOALIE_HISTORY_0101", "1") == "1":
                from . import nhl_goalie_history
                rows = nhl_goalie_history.attach(rows, data, goalie_summary)
            added = store.append(path,rows)
            report['new_rows']+=added
            for row in rows:
                start=datetime.fromisoformat(row['start'].replace('Z','+00:00')).astimezone(timezone.utc).isoformat()
                newest=max(newest or start,start)
            source_event=event.get('id',event.get('gamePk'))
            verified_nhl = sport == 'nhl' and rows and all(
                r.get('event_id') == 'nhl:nhl:'+str(source_event) for r in rows)
            score = None
            if score_archive and not rows:
                from .cod_recovery import score_only
                score = score_only(path,day,tournament,cursor_name,event,raw,at)
            if score:
                scores[str(source_event)] = score
                report.setdefault('series_only',[]).append(score)
                store.coverage(path,source_event,at,0,missing=score["reason"])
            else:
                if rows:
                    scores.pop(str(source_event),None)
                same = {}
                if not added and rows and sport in ('cbb', 'nhl') and path.is_file():
                    if (sport == 'cbb' and os.getenv("SPORTS_CBB_STABLE_COVERAGE_1229", "1") == "1"
                            and os.getenv("SPORTS_CBB_WINDOW_REUSE", "1") == "1"):
                        same["same_cbb_box"] = True
                    elif (verified_nhl and os.getenv("SPORTS_NHL_STABLE_COVERAGE_1231", "1") == "1"
                          and os.getenv("SPORTS_NHL_WINDOW_REUSE", "1") == "1"
                          and len({r['player_id'] for r in rows}) == len(rows)):
                        same["same_nhl_box"] = True
                if store.coverage(path,source_event,at,len(rows),**same):
                    # The scheduled job persists the time of this exact box
                    # check even when the complete coverage record is unchanged.
                    report.setdefault("unchanged_boxes", []).append(
                        dict(event=str(source_event), checked_at=at, player_rows=len(rows)))
            if recheck and rows:
                receipts[mid]=cod_recovery.remember(event,at)
            if sport == "cbb" and any(r["stats"] for r in rows):
                report.setdefault("verified_events", []).append(str(source_event))
            if verified_nhl:
                report.setdefault('verified_events',[]).append(str(source_event))
            if not rows and not score:
                # Forfeits and low-tier matches sometimes have no player box score.
                # Record the gap and continue; one missing match must not starve an
                # entire sport. The next slate/correction sweep retries the page.
                report['errors'].append({'event':str(source_event),'reason':'completed_event_without_stats'})
            report['fetched']+=1
        # Checkpoint only after a durable event. Replays are idempotent.
        checkpoint()
    attempted=report['fetched']+report.get('unavailable',0)+report.get('reused_results',0)
    report['cycle_complete']=not todo or offset+attempted>=len(todo)
    report['newest_start']=newest
    return report


def _missing_cbb(path, *, now=None, events=()):
    """Only exact ESPN IDs already recorded as completed without a player box."""
    if not path.is_file() or (not events and now is None):
        return []
    sql = """SELECT source_event FROM coverage
             WHERE problem='completed_event_without_stats' AND player_rows=0
               AND length(source_event)=9 AND source_event NOT GLOB '*[^0-9]*'"""
    if events:
        sql += " AND source_event IN (" + ",".join("?" for _ in events) + ")"
        args = events
    else:
        sql += " AND checked_at<=? ORDER BY checked_at,source_event LIMIT 4"
        args = (datetime.fromtimestamp(now-300,timezone.utc).isoformat(),)
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=1)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='coverage'").fetchone():
            return []
        return [r[0] for r in db.execute(sql,args)]


def cbb_gaps(root, now):
    base='https://site.api.espn.com/apis/site/v2/sports/'+ESPN['cbb']+'/summary?event='
    return [(base+eid, {'id':eid}) for eid in _missing_cbb(Path(root)/'cbb'/'history.db',now=now)]


def _confirmed_cbb_box(body, eid, rows):
    """A partial table cannot close a known gap, including on an ordinary slate reread."""
    header = body.get("header") or {}
    comps = header.get("competitions") or []
    if not rows or str(header.get("id")) != eid or len(comps) != 1:
        return False
    game = comps[0]
    if str(game.get("id")) != eid or game.get("status",{}).get("type",{}).get("completed") is not True:
        return False
    teams = game.get("competitors") or []
    boxes = (body.get("boxscore") or {}).get("players") or []
    if len(teams) != 2 or len(boxes) != 2:
        return False
    expected = {}
    for item in teams:
        team = item.get("team") or {}
        tag, tid, score = team.get("abbreviation"), team.get("id"), str(item.get("score"))
        if not tag or not tid or not score.isascii() or not score.isdigit():
            return False
        expected[tag] = (str(tid),int(score))
    actual = {(b["team"].get("abbreviation"),str(b["team"].get("id"))) for b in boxes}
    if len(expected) != 2 or len({tid for tid,_ in expected.values()}) != 2 or (
            actual != {(tag,tid) for tag,(tid,_) in expected.items()}):
        return False
    totals, seen = {},set()
    for r in rows:
        if r["player_id"] in seen:
            return False
        seen.add(r["player_id"])
        if not r["stats"]:
            continue
        pts = r["stats"].get("pts")
        if pts is None or pts < 0 or int(pts) != pts:
            return False
        totals[r["team"]] = totals.get(r["team"],0) + pts
    return totals == {tag:score for tag,(_,score) in expected.items()}


def hockey_gaps(root, now, limit=4):
    """Retry only game IDs that the NHL itself listed as final. Empty player
    tables often trail a final score. Never fabricate a result or erase a box."""
    path=Path(root)/'nhl'/'history.db'
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=1)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='coverage'").fetchone():
            return []
        rows=db.execute("""SELECT source_event FROM coverage
            WHERE problem='completed_event_without_stats' AND player_rows=0
            AND checked_at<=? AND length(source_event)=10 AND source_event NOT GLOB '*[^0-9]*'
            ORDER BY checked_at,source_event LIMIT ?""",
            (datetime.fromtimestamp(now-180,timezone.utc).isoformat(),max(1,min(4,limit)))).fetchall()
    return [('https://api-web.nhle.com/v1/gamecenter/'+eid+'/boxscore',{'id':eid}) for (eid,) in rows]


def main():
    p=argparse.ArgumentParser();p.add_argument('--sport',choices=NEW_SPORTS,required=True)
    p.add_argument('--date',type=date.fromisoformat,required=True);p.add_argument('--root',type=Path,required=True)
    p.add_argument('--max-details',type=int,default=8);a=p.parse_args()
    print(json.dumps(collect(a.sport,a.date,a.root,a.max_details),sort_keys=True))


if __name__=='__main__':
    main()
