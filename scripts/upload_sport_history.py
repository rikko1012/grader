"""GitHub-only incremental handoff; advance only after a committed server receipt."""
import argparse
import json
import os
import sqlite3
import time
import urllib.request
from contextlib import closing
from pathlib import Path

from sports.new_sports import handoff
from sports.new_sports.catalog import NEW_SPORTS

URL='https://scout-sports-api.onrender.com/api/sports/admin/history/collect'


def request(body=None, packet_id=None):
    url=URL if body is not None else URL+'?id='+packet_id
    headers={'X-Sport-History-Token':os.environ['SPORT_HISTORY_COLLECTOR_TOKEN'],
             'Content-Type':'application/json'}
    data=json.dumps(body).encode() if body is not None else None
    with urllib.request.urlopen(urllib.request.Request(url,data=data,headers=headers),timeout=20) as response:
        raw=response.read(8193)
        if len(raw)>8192:raise ValueError('oversized handoff response')
        return json.loads(raw)


def upload(root,sport,seconds=240,send=request,pause=time.sleep):
    if sport not in NEW_SPORTS:raise ValueError('unsupported handoff sport')
    root=Path(root)
    source=root/'new_sports'/sport/'history.db'
    statefile=root/'new_sports'/sport/'handoff-cursor.json'
    state=json.loads(statefile.read_text()) if statefile.exists() else {'rowid':0,'revision':None}
    if not source.exists():return {'state':'no_history','uploaded':0}
    deadline=time.monotonic()+seconds;uploaded=0
    with closing(sqlite3.connect(source.resolve().as_uri()+'?mode=ro',uri=True,timeout=3)) as con:
        if state['rowid']:
            prior=con.execute('SELECT revision FROM observations WHERE rowid=?',(state['rowid'],)).fetchone()
            if prior is None or prior[0]!=state['revision']:
                raise ValueError('history cursor no longer matches source; refusing to skip data')
        while time.monotonic()<deadline:
            rows=con.execute('SELECT rowid,* FROM observations WHERE rowid>? ORDER BY rowid LIMIT ?',
                             (state['rowid'],handoff.MAX_ROWS)).fetchall()
            if not rows:return {'state':'caught_up','uploaded':uploaded,'rowid':state['rowid']}
            while True:
                try:body=handoff.pack(sport,[r[1:] for r in rows]);break
                except ValueError:
                    if len(rows)==1:raise
                    rows=rows[:max(1,len(rows)//2)]
            answer=send(body=body)
            while answer.get('state')!='applied':
                if time.monotonic()>=deadline:
                    return {'state':'awaiting_commit','uploaded':uploaded,'rowid':state['rowid']}
                pause(2);answer=send(packet_id=body['id'])
            if answer.get('id')!=body['id'] or answer.get('rows')!=len(rows):
                raise ValueError('history receipt identity/count mismatch')
            state={'rowid':rows[-1][0],'revision':rows[-1][1]}
            handoff._atomic(statefile,state)
            uploaded+=len(rows)
    return {'state':'partial','uploaded':uploaded,'rowid':state['rowid']}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sport',choices=NEW_SPORTS,required=True)
    args=parser.parse_args()
    if os.environ.get('GITHUB_ACTIONS')!='true':raise SystemExit('GitHub runner required')
    root=Path(os.environ['SPORTS_DATA_DIR']).resolve()
    if not root.is_relative_to(Path(os.environ['RUNNER_TEMP']).resolve()):
        raise SystemExit('isolated runner history required')
    try:
        result=upload(root,args.sport);print(json.dumps(result))
        if result['state']=='awaiting_commit':raise SystemExit('History preserved; import not confirmed yet')
    except Exception as exc:
        # Never print HTTP exceptions: they can include credentials or URLs.
        raise SystemExit('History handoff failed: '+type(exc).__name__) from None


if __name__=='__main__':main()
