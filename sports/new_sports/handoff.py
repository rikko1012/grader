"""Bounded transport for verified GitHub history; no database work in requests."""
import base64
import hashlib
import json
import os
import queue
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import zlib
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from . import history_capacity, import_history, store
from .catalog import NEW_SPORTS

MAX_PACKED = 60000
MAX_RAW = 1024*1024
MAX_PENDING = 1000
MAX_ROWS = 100
_QUEUE = queue.Queue(maxsize=32)
_LOCK = threading.Lock()
_WRITER = None
_STATS = {'written':0,'errors':0}


def root():
    from ..config import DATA_DIR
    return DATA_DIR/'new_sports_handoff'


def _packet_version(sport, records):
    from .splits import SCOPE, KEYS
    markers=[r[4]==SCOPE for r in records if isinstance(r,(tuple,list)) and len(r)==8]
    if any(markers):
        if sport not in KEYS or not all(markers) or len(markers)!=len(records):
            raise ValueError('mixed box and research data')
        return 2
    return 1


def pack(sport, records):
    raw=json.dumps({'version':_packet_version(sport,records),'sport':sport,'records':records},separators=(',', ':'),allow_nan=False).encode()
    if len(raw)>MAX_RAW:raise ValueError('history packet too large')
    encoded=base64.b64encode(zlib.compress(raw)).decode()
    if len(encoded)>MAX_PACKED:raise ValueError('compressed history packet too large')
    return {'packet':encoded,'id':hashlib.sha256(raw).hexdigest()}


def decode(body, now=None):
    now=now or datetime.now(timezone.utc)
    encoded=body['packet']
    if not isinstance(encoded,str) or len(encoded)>MAX_PACKED:
        raise ValueError('invalid packet length')
    try:
        dec=zlib.decompressobj()
        raw=dec.decompress(base64.b64decode(encoded,validate=True),MAX_RAW+1)
        if len(raw)>MAX_RAW or not dec.eof or dec.unused_data:
            raise ValueError('invalid compressed bounds')
        packet=json.loads(raw)
        if type(packet['version']) is not int or packet['version'] not in (1,2) or packet['sport'] not in NEW_SPORTS:
            raise ValueError('invalid packet version or sport')
        rows=packet['records']
        if not isinstance(rows,list) or not 1<=len(rows)<=MAX_ROWS:
            raise ValueError('invalid row count')
        if packet['version']!=_packet_version(packet['sport'],rows):
            raise ValueError('wrong research packet version')
        seen=set()
        for record in rows:
            if not isinstance(record,list) or len(record)!=8 or record[0] in seen:
                raise ValueError('invalid or duplicate revision')
            seen.add(record[0]);import_history.checked_row(record,packet['sport'],now)
            if packet['version']==2:
                from .splits import KEYS
                obs=json.loads(record[7])
                allowed = KEYS[packet["sport"]]
                if packet["sport"] == "cfb":
                    from . import splits
                    if splits.ANYTIME in obs["stats"]:
                        if not splits.anytime_packet(obs):
                            raise ValueError("invalid CFB scoring ledger")
                        allowed = allowed | {tuple(splits.ANYTIME.split(":"))}
                if packet["sport"] == "nhl" and any(k in (obs.get("context") or {})
                                                      for k in ("first_period", "first_period_score")):
                    from . import nhl_first_period
                    if not nhl_first_period.packet(obs):
                        raise ValueError("invalid NHL first-period proof")
                    allowed = allowed | {("first_period", "shots_on_goal")}
                    if "first_period_score" in obs["context"]:
                        if not nhl_first_period.score_packet(obs):
                            raise ValueError("invalid NHL first-period scoring")
                        allowed = allowed | {("first_period", k) for k in nhl_first_period.SCORING}
                if (not re.fullmatch('[0-9a-f]{64}',str((obs.get('context') or {}).get('base','')))
                        or any(tuple(k.split(':')) not in allowed for k in obs['stats'])):
                    raise ValueError('invalid research facts')
        if hashlib.sha256(raw).hexdigest()!=body['id']:
            raise ValueError('packet checksum mismatch')
    except (zlib.error,UnicodeError,IndexError,AttributeError) as exc:
        raise ValueError('invalid history packet') from exc
    return packet


def status(packet_id, directory=None):
    if not isinstance(packet_id,str) or not re.fullmatch('[0-9a-f]{64}',packet_id):
        raise ValueError('invalid packet id')
    directory=Path(directory) if directory is not None else root()
    receipt=directory/'receipts'/(packet_id+'.json')
    if receipt.is_file():
        return json.loads(receipt.read_text())
    return {'id':packet_id,'state':'queued' if (directory/'pending'/(packet_id+'.json')).is_file() else 'not_received'}


def _atomic(path, value):
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,temp=tempfile.mkstemp(prefix='packet-',suffix='.tmp',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as stream:
            json.dump(value,stream,separators=(',',':'));stream.flush();os.fsync(stream.fileno())
        os.replace(temp,path)
    finally:
        if os.path.exists(temp):os.unlink(temp)


def flush(body, directory=None):
    """Writer-thread only. A receipt is issued only after the worker commits."""
    decode(body)
    directory=Path(directory) if directory is not None else root()
    directory.mkdir(parents=True,exist_ok=True)
    current=status(body['id'],directory)
    if current['state'] in ('applied','queued'):return
    pending=directory/'pending'
    if sum(1 for _ in pending.glob('*.json'))>=MAX_PENDING:
        raise RuntimeError('history queue capacity reached')
    if shutil.disk_usage(directory).free<import_history.RESERVE_BYTES:
        raise RuntimeError('history queue disk reserve reached')
    _atomic(pending/(body['id']+'.json'),body)


def enqueue(body):
    global _WRITER
    try:_QUEUE.put_nowait(body)
    except queue.Full:return False
    with _LOCK:
        if _WRITER is None or not _WRITER.is_alive():
            _WRITER=threading.Thread(target=_write,name='history-spool',daemon=True);_WRITER.start()
    return True


def _write():
    while True:
        body=_QUEUE.get()
        try:
            flush(body)
            with _LOCK:_STATS['written']+=1
        except Exception:
            # Sender retains originals and requires a durable applied receipt.
            # No arbitrary exception text (which could carry credentials) is logged.
            with _LOCK:_STATS['errors']+=1
        finally:_QUEUE.task_done()


def _progress(directory, result, sports, target):
    """O(sports + bounded spool) summary. No packet contents or filenames in ops."""
    path = directory / 'last-drain.json'
    try:
        previous = {}
        if path.is_file() and path.stat().st_size <= 16384:
            try:
                old = json.loads(path.read_text(encoding="utf-8"))
                for sport, values in old.get("sports",{}).items():
                    if sport in NEW_SPORTS:
                        previous[sport] = {k: values[k] for k in ("at","packets","received","added","rejected")
                                           if type(values.get(k)) in (int,float) and 0 <= values[k] <= 10**12}
            except (OSError,TypeError,ValueError,AttributeError):
                previous = {}
        now = int(time.time())
        for sport, counts in sports.items():
            previous[sport] = dict(counts,at=now)
        pending = []
        for entry in (directory / 'pending').glob('*.json'):
            try:
                pending.append(entry.stat().st_mtime)
            except FileNotFoundError:
                continue
            if len(pending) > MAX_PENDING:
                break
        _atomic(path, dict(at=now, pending=len(pending), oldest_s=max(0, int(now-min(pending))) if pending else 0,
                           last_pass=result,sports=previous,
                           storage=history_capacity.sizes(target,NEW_SPORTS)))
    except (OSError,ValueError,OverflowError,RecursionError):
        # Advisory only. Never roll back a durable receipt for an ops counter.
        pass


def drain(directory, target, seconds=30):
    """Background worker; retries keep queued source records and existing history."""
    directory,target=Path(directory),Path(target)
    if not 0<seconds<=60:raise ValueError('invalid worker time budget')
    deadline=time.monotonic()+seconds
    result={'applied':0,'added':0,'errors':0}
    by_sport = {}
    pending=sorted((directory/'pending').glob('*.json'),key=lambda p:p.stat().st_mtime)
    for path in pending:
        if time.monotonic()>=deadline:break
        counter = None
        try:
            if path.stat().st_size>MAX_PACKED+256:raise ValueError('queued packet too large')
            body=json.loads(path.read_text())
            packet=decode(body)
            if path.stem!=body['id']:raise ValueError('packet path mismatch')
            counter = by_sport.setdefault(packet['sport'],dict(packets=0,received=0,added=0,rejected=0))
            with tempfile.TemporaryDirectory(prefix='history-worker-',dir=directory) as temp:
                source=Path(temp)/'snapshot.db'
                with closing(sqlite3.connect(source)) as con,con:
                    con.execute('CREATE TABLE observations (revision TEXT PRIMARY KEY,sport TEXT,player TEXT,event TEXT,scope TEXT,start TEXT,observed TEXT,payload TEXT)')
                    con.executemany('INSERT INTO observations VALUES (?,?,?,?,?,?,?,?)',packet['records'])
                # The v2 destination is fixed by the envelope, never by the sender's path.
                # Old receivers reject v2, so a deployment race cannot alter full-game history.
                split=packet['version']==2
                folder=target/packet['sport']
                destination=(folder/'splits' if split else folder)/'history.db'
                budget = (history_capacity.split_limit if split else history_capacity.limit)(destination, packet['sport'])
                merged=import_history.merge(source,destination,sport=packet['sport'],
                    sha256=hashlib.sha256(source.read_bytes()).hexdigest(),max_rows=MAX_ROWS,max_mb=budget)
                if not merged['complete']:raise RuntimeError('incomplete packet import')
            _atomic(directory/'receipts'/(body['id']+'.json'),
                    {'id':body['id'],'state':'applied','rows':len(packet['records']),'added':merged['added']})
            path.unlink(missing_ok=True)  # transport only; observations committed and source remains on GitHub
            result['applied']+=1;result['added']+=merged['added']
            counter["packets"] += 1
            counter["received"] += len(packet["records"])
            counter["added"] += merged["added"]
        except (OSError,sqlite3.Error,ValueError,KeyError,TypeError,RuntimeError) as exc:
            result['errors']+=1
            result['last_error_type']=type(exc).__name__
            if counter is not None:
                counter["rejected"] += 1
    _progress(directory, result, by_sport, target)
    return result


def _roles(result, seconds):
    try:
        from .. import role_publish
        result['role_averages'] = role_publish.run(seconds=seconds)
    except Exception as exc:
        result['role_averages'] = {'error': type(exc).__name__}


def _research(result, start, first=False):
    """Keep optional rollups below the importer's 100 MiB cap. Report skips on the existing ops surface.
    first: this pass belongs to research, which may then use the whole 27 seconds both share."""
    from .. import research_publish
    remaining = max(0, 27 - (time.monotonic() - start))
    skipped = ("skipped_import" if result["applied"] or result["errors"] else
               "skipped_time" if remaining < 4 else None)
    attempts = {} if skipped else research_publish.run(
        seconds=remaining, rss_limit_mb=80, visible_only=os.getenv("SCOUT_NEWSPORT_MEMBER_SNAPSHOT") != "1",
        **({"most": 27} if first else {}))
    status = research_publish.diagnostics(attempts, skipped)
    result["research"] = status
    # The drain persisted its own status before auxiliary work. Keep that
    # report intact on interruption and augment it atomically on completion.
    path = root() / "last-drain.json"
    try:
        if path.stat().st_size <= 16384:
            doc = json.loads(path.read_bytes())
            drained = {k: v for k, v in result.items() if k not in ("role_averages", "research")}
            if (isinstance(doc, dict) and doc.get("last_pass") == drained
                    and type(doc.get("at")) is int and 0 <= time.time() - doc["at"] <= 45):
                _atomic(path, dict(doc, research=status))
    except (OSError, ValueError, RecursionError):
        pass


def main():
    from ..config import DATA_DIR
    from .. import flags
    if os.environ.get('SCOUT_NEW_SPORTS_IMPORT')!='1':
        print(json.dumps({'state':'disabled'}));return
    result=drain(root(),DATA_DIR/'new_sports')
    start = time.monotonic()
    # Reuse the idle import slot. Budgets are shared, switches and errors
    # are independent. Never run either job when a handoff needs processing.
    roles = (not result['errors'] and not result['applied']
             and os.getenv("SCOUT_NEWSPORT_MEMBER_SNAPSHOT") == "1"
             and os.getenv("SCOUT_ROLE_AVERAGES", "1") == "1")
    research = os.getenv("SCOUT_RESEARCH_1220") != "0" and (
        os.getenv("SCOUT_NEWSPORT_MEMBER_SNAPSHOT") == "1" or flags.on("SPORTS_API"))
    first = False
    if roles and research:
        try:
            from .. import research_publish
            first = research_publish.turns_on() and research_publish.own_turn()
        except Exception:
            pass                        # No turn on disk: the former order.
    if roles and not first:
        _roles(result, 27)
    if research:
        try:
            _research(result, start, first)
        except Exception as exc:
            result['research'] = {'error': type(exc).__name__}
    if roles and first:
        # Role averages have no memory guard of their own and this job is stopped at 100 MiB, so they never follow a
        # catalog in the same process. They have the next pass, or this one when no catalog was due.
        remaining = 27 - (time.monotonic() - start)
        if result['research'].get('attempts') == {} and remaining >= 9:
            _roles(result, remaining)
    print(json.dumps(result))
    if result['errors']:raise SystemExit(1)


if __name__=='__main__':main()
