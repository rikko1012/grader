"""GitHub-only incremental handoff; advance only after a committed server receipt."""
import argparse
from email.utils import parsedate_to_datetime
import json
import os
import sqlite3
import time
import urllib.request
import urllib.error
from contextlib import closing
from pathlib import Path

from sports.new_sports import handoff
from sports.new_sports.catalog import NEW_SPORTS

URL='https://scout-sports-api.onrender.com/api/sports/admin/history/collect'
# Queue a bounded window so the once-a-minute worker can commit several packets
# together. Waiting for each individual packet would limit catch-up to 100 rows
# per worker cycle, even when there is ample unused capacity.
WINDOW=24
# CBB produced 4,275 rows in a single collection. A second synchronous
# window can miss the only available worker pass. Keep the payload size,
# sequential sends, receipt order and HTTP backpressure rules unchanged.
CBB_WINDOW=48
CBB_HANDOFF_SECONDS=600  # 40 + 10 minutes leaves 5 for runner overhead.
# A board import may be held while a large modeling job drains. The standard
# run has a 55-minute job timeout and spends up to 40 minutes collecting.
HANDOFF_SECONDS=420


def request(body=None, packet_id=None):
    url=URL if body is not None else URL+'?id='+packet_id
    headers={'X-Sport-History-Token':os.environ['SPORT_HISTORY_COLLECTOR_TOKEN'],
             'Content-Type':'application/json'}
    data=json.dumps(body).encode() if body is not None else None
    with urllib.request.urlopen(urllib.request.Request(url,data=data,headers=headers),timeout=20) as response:
        raw=response.read(8193)
        if len(raw)>8192:raise ValueError('oversized handoff response')
        return json.loads(raw)


def _retry_delay(headers, minimum):
    """Respect both Retry-After formats. The caller still enforces the total budget."""
    hint = str((headers or {}).get("Retry-After", "")).strip()
    if not hint:
        return minimum
    try:
        delay = int(hint) if hint.isdecimal() else parsedate_to_datetime(hint).timestamp() - time.time()
        return max(minimum, delay)
    except (OSError, OverflowError, TypeError, ValueError):
        return minimum


def upload(root,sport,seconds=HANDOFF_SECONDS,send=request,pause=time.sleep,*,supplement=False):
    if sport not in NEW_SPORTS:raise ValueError('unsupported handoff sport')
    root=Path(root)
    folder=root/'new_sports'/sport
    if supplement:
        if sport not in ('cfb','nhl'):raise ValueError('unsupported split sport')
        folder=folder/'splits'
    source=folder/'history.db'
    statefile=folder/'handoff-cursor.json'
    state=json.loads(statefile.read_text()) if statefile.exists() else {'rowid':0,'revision':None}
    if not source.exists():return {'state':'no_history','uploaded':0}
    deadline=time.monotonic()+seconds;uploaded=0
    def deliver(**kwargs):
        # Replaying the same content-addressed packet is safe even when the
        # server committed it but its response was lost during a restart.
        delay=2
        while time.monotonic()<deadline:
            wait = delay
            try:return send(**kwargs)
            except urllib.error.HTTPError as exc:
                if exc.code not in (408,429,500,502,503,504):raise
                wait = _retry_delay(exc.headers, delay)
            except (urllib.error.URLError,TimeoutError,ConnectionError):
                pass
            remaining=deadline-time.monotonic()
            if remaining<=0:break
            pause(min(wait,remaining));delay=min(delay*2,30)
        return None

    with closing(sqlite3.connect(source.resolve().as_uri()+'?mode=ro',uri=True,timeout=3)) as con:
        if state['rowid']:
            prior=con.execute('SELECT revision FROM observations WHERE rowid=?',(state['rowid'],)).fetchone()
            if prior is None or prior[0]!=state['revision']:
                raise ValueError('history cursor no longer matches source; refusing to skip data')
        while time.monotonic()<deadline:
            pending=[];read_cursor=state['rowid']
            for _ in range(CBB_WINDOW if sport == "cbb" else WINDOW):
                if time.monotonic()>=deadline:break
                rows=con.execute('SELECT rowid,* FROM observations WHERE rowid>? ORDER BY rowid LIMIT ?',
                                 (read_cursor,handoff.MAX_ROWS)).fetchall()
                if not rows:break
                if handoff._packet_version(sport,[r[1:] for r in rows])!=(2 if supplement else 1):
                    raise ValueError('unexpected store scope')
                while True:
                    try:body=handoff.pack(sport,[r[1:] for r in rows]);break
                    except ValueError:
                        if len(rows)==1:raise
                        rows=rows[:max(1,len(rows)//2)]
                answer=deliver(body=body)
                if answer is None:
                    return {'state':'awaiting_commit','uploaded':uploaded,'rowid':state['rowid']}
                pending.append((body,rows,answer,time.monotonic()));read_cursor=rows[-1][0]
            if not pending:
                state_name='caught_up' if time.monotonic()<deadline else 'partial'
                return {'state':state_name,'uploaded':uploaded,'rowid':state['rowid']}
            # Commit progress only in source order. A later packet completing
            # first can never make the cursor skip an uncommitted earlier one.
            for body,rows,answer,posted in pending:
                absent = retries = 0
                # The worker drains siblings together. Count time since this POST,
                # not since the preceding receipt. Back off on a still-pending receipt.
                check_after = posted + 2
                interval = 2
                while answer.get('state')!='applied':
                    if time.monotonic()>=deadline:
                        return {'state':'awaiting_commit','uploaded':uploaded,'rowid':state['rowid']}
                    now = time.monotonic()
                    if now < check_after:
                        pause(min(check_after, deadline) - now)
                    if absent >= 3 and retries < 2:
                        # Accepted by the in-memory writer, then lost in a
                        # restart before the atomic spool write. Only resend
                        # this exact packet and only after confirmed absence.
                        answer=deliver(body=body)
                        absent=0
                        retries+=1
                    else:
                        answer=deliver(packet_id=body['id'])
                        if answer and answer.get('id',body['id'])!=body['id']:
                            raise ValueError('history polling identity mismatch')
                        absent=absent+1 if answer and answer.get('state')=='not_received' else 0
                    interval = 2 if absent else min(10, interval * 2)
                    check_after = time.monotonic() + interval
                    if answer is None:
                        return {'state':'awaiting_commit','uploaded':uploaded,'rowid':state['rowid']}
                if answer.get('id')!=body['id'] or answer.get('rows')!=len(rows):
                    raise ValueError('history receipt identity/count mismatch')
                state={'rowid':rows[-1][0],'revision':rows[-1][1]}
                handoff._atomic(statefile,state)
                uploaded+=len(rows)
    return {'state':'partial','uploaded':uploaded,'rowid':state['rowid']}


def upload_all(root, sport, seconds=None):
    """The initial delivery and its continuation follow the same two cursors."""
    if seconds is None:
        seconds = CBB_HANDOFF_SECONDS if sport == "cbb" else HANDOFF_SECONDS
    started=time.monotonic()
    result=upload(root,sport,seconds)
    if (sport in ('nhl','cfb') and result['state']=='caught_up' and
            (Path(root)/'new_sports'/sport/'splits'/'history.db').is_file()):
        left=seconds-(time.monotonic()-started)
        if left<=0:
            split={'state':'partial','uploaded':0}
        else:
            split=upload(root,sport,seconds=left,supplement=True)
        result.update(splits=split,state=split['state'])
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sport',choices=NEW_SPORTS,required=True)
    args=parser.parse_args()
    if os.environ.get('GITHUB_ACTIONS')!='true':raise SystemExit('GitHub runner required')
    root=Path(os.environ['SPORTS_DATA_DIR']).resolve()
    if not root.is_relative_to(Path(os.environ['RUNNER_TEMP']).resolve()):
        raise SystemExit('isolated runner history required')
    try:
        result=upload_all(root,args.sport)
        print(json.dumps(result))
        # A bounded run can commit a prefix and exhaust its budget. Reporting
        # that as success hides unfinished work from failure-trigger recovery.
        if result['state'] != 'caught_up':
            raise SystemExit('History preserved; delivery not confirmed complete')
    except Exception as exc:
        # Never print HTTP exceptions: they can include credentials or URLs.
        raise SystemExit('History handoff failed: '+type(exc).__name__) from None


if __name__=='__main__':main()
