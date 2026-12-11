"""GitHub-only handoff of NBA / NFL / soccer / tennis history to the sports service (sports/existing_history_handoff).

Reads the isolated runner store read-only. Progress advances ONLY on a durable server receipt ('applied', or 'held' =
the server kept the packet and its conflict report and wrote nothing), strictly in source order, so an interrupted run
resends from the last receipt and a second run adds nothing. A 'rejected' receipt stops the run.

  cursor <SPORTS_DATA_DIR>/existing-handoff/<sport>.json
    nba / nfl       {"games": {event_id: digest}}   digest of the content last receipted (a corrected game is resent)
    soccer / tennis {"stores": {competition: {"rid": n, "record_id": "..."}}}   last receipted source row
"""
import argparse
import json
import os
import sqlite3
import time
import urllib.request
from contextlib import closing
from pathlib import Path

from sports import existing_history_handoff as hh

URL = 'https://scout-sports-api.onrender.com' + hh.ROUTE
WINDOW = 16


def request(body=None, packet_id=None, family=None):
    url = URL if body is not None else URL + '?family=' + family + '&id=' + packet_id
    headers = {'X-Sport-History-Token': os.environ['SPORT_HISTORY_COLLECTOR_TOKEN'], 'Content-Type': 'application/json'}
    data = json.dumps(body).encode() if body is not None else None
    with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=20) as response:
        raw = response.read(8193)
        if len(raw) > 8192:
            raise ValueError('oversized handoff response')
        return json.loads(raw)


def _ro(path):
    con = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    if con.execute('PRAGMA quick_check').fetchall()[0][0] != 'ok':
        raise ValueError('source store integrity failed')
    return con


def _game_units(root, sport, state):
    """-> [(key, digest, bundle)] games whose content differs from the last receipt, oldest start first."""
    path = Path(root) / 'games.db'
    if not path.exists():
        return
    with closing(_ro(path)) as con:
        for (ev,) in con.execute('SELECT event_id FROM sports_game_games WHERE league = ? AND completed = 1 '
                                 "AND state = 'post' ORDER BY start, event_id", (sport,)).fetchall():
            bundle = hh.game_bundle(con, sport, ev)
            digest = hh.game_digest(bundle)
            if state['games'].get(ev) != digest:
                yield ev, digest, bundle


def _canonical_stores(root, sport):
    base = Path(root) / 'expansion' / sport
    for path in sorted(base.glob('*/canonical.db')):
        comp = path.parent.name
        hh.competition(sport, comp)              # unknown competition = stop, never guess a target
        yield comp, path


def _chains(con, rows):
    """Complete identity chains (1..k) for the identities of these source rows."""
    out, seen = [], set()
    for row in rows:
        ident = (row['kind'], row['source'], row['source_key'])
        if ident in seen:
            continue
        seen.add(ident)
        chain = con.execute('SELECT * FROM records WHERE kind = ? AND source = ? AND source_key = ? ORDER BY revision',
                            ident).fetchall()
        if [c['revision'] for c in chain] != list(range(1, len(chain) + 1)):
            raise ValueError('source identity chain incomplete; refusing to send')
        out.extend(hh.canonical_wire(c) for c in chain)
    return out


def _packets_games(units, sport):
    batch = []
    for unit in units:
        trial = batch + [unit]
        try:
            if len(trial) > hh.MAX_GAMES:
                raise ValueError('full')
            hh.pack('games', sport, sport, [u[2] for u in trial])
            batch = trial
        except ValueError:
            if not batch:
                raise ValueError('one game exceeds the packet bound')
            yield batch, hh.pack('games', sport, sport, [u[2] for u in batch])
            batch = [unit]
    if batch:
        yield batch, hh.pack('games', sport, sport, [u[2] for u in batch])


def _packets_canonical(con, sport, comp, cursor, limit=100):
    """Yield (last_rid, last_record_id, skipped, body or None, rows sent) in rid order from the cursor."""
    rid = cursor
    while True:
        rows = con.execute('SELECT rid, * FROM records WHERE rid > ? ORDER BY rid LIMIT ?', (rid, limit)).fetchall()
        if not rows:
            return
        send = [r for r in rows if r['kind'] not in hh.EXCLUDED_KINDS]
        for r in send:
            if r['kind'] not in hh.HISTORY_KINDS[sport]:
                raise ValueError('unknown record kind in source; refusing to skip it')
        while True:
            wire = _chains(con, send) if send else []
            try:
                body = hh.pack(hh.SPORT_FAMILY[sport], sport, comp, wire) if wire else None
                if body is not None and len(wire) > hh.MAX_ROWS:
                    raise ValueError('too many rows')
                break
            except ValueError:
                if len(rows) == 1:
                    raise ValueError('one identity chain exceeds the packet bound')
                rows = rows[:max(1, len(rows) // 2)]
                send = [r for r in rows if r['kind'] not in hh.EXCLUDED_KINDS]
        yield rows[-1]['rid'], rows[-1]['record_id'], len(rows) - len(send), body, len(wire)
        rid = rows[-1]['rid']


def _settle(pending, family, send, pause, deadline, commit):
    """Wait for receipts in source order; commit(unit) after each durable one. -> False when time ran out."""
    for body, unit in pending:
        answer = unit['answer']
        while answer.get('state') not in ('applied', 'held', 'rejected'):
            if time.monotonic() >= deadline:
                return False
            pause(2)
            answer = send(packet_id=body['id'], family=family)
        if answer.get('id') != body['id']:
            raise ValueError('history receipt identity mismatch')
        if answer['state'] == 'rejected':
            raise ValueError('server rejected a history packet')
        rows = answer.get('rows')
        if body['id'] is not None and (type(rows) is not int or rows != unit['rows']):
            # the receipt must account for exactly the rows this packet carried before the cursor moves
            raise ValueError('history receipt row count mismatch')
        commit(unit, answer)
    return True


def upload(root, sport, seconds=240, send=request, pause=time.sleep):
    if sport not in hh.SPORT_FAMILY:
        raise ValueError('unsupported handoff sport')
    family = hh.SPORT_FAMILY[sport]
    root = Path(root)
    statefile = root / 'existing-handoff' / (sport + '.json')
    state = json.loads(statefile.read_text()) if statefile.exists() else {}
    state.setdefault('games' if family == 'games' else 'stores', {})
    state.setdefault('held', [])
    deadline = time.monotonic() + seconds
    out = {'state': 'caught_up', 'packets': 0, 'held': 0, 'skipped_non_history': 0}

    def save():
        hh._atomic(statefile, state)

    if family == 'games':
        stream = _packets_games(_game_units(root, sport, state), sport)
        while True:
            pending = []
            for batch, body in stream:
                pending.append((body, {'batch': batch, 'rows': len(batch), 'answer': send(body=body)}))
                if len(pending) >= WINDOW or time.monotonic() >= deadline:
                    break
            if not pending:
                break

            def commit(unit, answer):
                for ev, digest, _ in unit['batch']:
                    state['games'][ev] = digest
                if answer['state'] == 'held':
                    state['held'].append(answer['id'])
                    out['held'] += 1
                out['packets'] += 1
                save()
            if not _settle(pending, family, send, pause, deadline, commit):
                out['state'] = 'awaiting_commit'
                return out
            if time.monotonic() >= deadline:
                out['state'] = 'partial'
                return out
        return out

    for comp, path in _canonical_stores(root, sport):
        cur = state['stores'].get(comp, {'rid': 0, 'record_id': None})
        with closing(_ro(path)) as con:
            if any(con.execute(f'SELECT 1 FROM {t} LIMIT 1').fetchone() for t in ('archive_rows', 'arch_revs')):
                raise ValueError('archived source rows are not supported; refusing to skip data')
            if cur['rid']:
                prior = con.execute('SELECT record_id FROM records WHERE rid = ?', (cur['rid'],)).fetchone()
                if prior is None or prior[0] != cur['record_id']:
                    raise ValueError('history cursor no longer matches source; refusing to skip data')
            stream = _packets_canonical(con, sport, comp, cur['rid'])
            while True:
                pending = []
                for last_rid, last_id, skipped, body, n_rows in stream:
                    unit = {'rid': last_rid, 'record_id': last_id, 'skipped': skipped, 'rows': n_rows,
                            'answer': {'state': 'applied', 'id': None}}
                    if body is not None:
                        unit['answer'] = send(body=body)
                    else:
                        body = {'id': None}
                    pending.append((body, unit))
                    if len(pending) >= WINDOW or time.monotonic() >= deadline:
                        break
                if not pending:
                    break

                def commit(unit, answer, comp=comp):
                    state['stores'][comp] = {'rid': unit['rid'], 'record_id': unit['record_id']}
                    out['skipped_non_history'] += unit['skipped']
                    if answer['state'] == 'held':
                        state['held'].append(answer['id'])
                        out['held'] += 1
                    if answer.get('id'):
                        out['packets'] += 1
                    save()
                if not _settle(pending, family, send, pause, deadline, commit):
                    out['state'] = 'awaiting_commit'
                    return out
                if time.monotonic() >= deadline:
                    out['state'] = 'partial'
                    return out
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sport', choices=sorted(hh.SPORT_FAMILY), required=True)
    args = parser.parse_args()
    if os.environ.get('GITHUB_ACTIONS') != 'true':
        raise SystemExit('GitHub runner required')
    root = Path(os.environ['SPORTS_DATA_DIR']).resolve()
    if not root.is_relative_to(Path(os.environ['RUNNER_TEMP']).resolve()):
        raise SystemExit('isolated runner history required')
    try:
        result = upload(root, args.sport)
        print(json.dumps(result))
        if result['state'] == 'awaiting_commit':
            raise SystemExit('History preserved; import not confirmed yet')
        if result['held']:
            print('::warning title=History handoff held::A packet conflicted with production; nothing from it was '
                  'written. The server keeps it and its conflict report.', flush=True)
    except SystemExit:
        raise
    except Exception as exc:
        # Never print HTTP exceptions: they can include credentials or URLs.
        raise SystemExit('History handoff failed: ' + type(exc).__name__) from None


if __name__ == '__main__':
    main()
