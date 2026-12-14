"""Sealed prospective comparison of point forecasts. No stake or grade authority."""
import hashlib
import json
import math
from datetime import datetime, timezone
from collections import Counter
from pathlib import Path
from .projection_study import instant, interval

IDENTITY = ('sport','event','player','stat','period','platform','offer','revision')
GROUP = ('sport','stat','period','platform','version','candidate_version')


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).hexdigest()


def number(x):
    return type(x) in (float, int) and math.isfinite(x)


def seal(rows, path, *, registration):
    """Write once before kickoff, returning the receipt to retain independently."""
    now = datetime.now(timezone.utc)
    if not rows or instant(registration) > now:
        raise ValueError('no registered predictions')
    seen = set()
    for r in rows:
        if any(not isinstance(r.get(k),str) or not r[k].strip() for k in IDENTITY+GROUP+('protocol',)):
            raise ValueError('incomplete offer')
        key = tuple(r[k] for k in IDENTITY[:-1])
        if key in seen:
            raise ValueError('duplicate offer')
        seen.add(key)
        for name in ('baseline_over','candidate_over'):
            if name in r and (not number(r[name]) or not 0 < r[name] < 1):
                raise ValueError('invalid decisive probability')
        if ('candidate_over' in r) != ('baseline_over' in r) or (
                'candidate_over' in r and (r.get('candidate') is None or
                                           r.get('basis')!='decisive_published')):
            raise ValueError('paired decisive probabilities required')
        if not instant(registration) <= instant(r['issued']) <= now < instant(r['start']):
            raise ValueError('outside pregame window')
        if any(instant(r[k]) > instant(r['issued']) for k in ('known','baseline_at')):
            raise ValueError('future input')
        if not number(r['line']) or not number(r['baseline']) or 'actual' in r:
            raise ValueError('invalid pregame row')
        if r.get('candidate') is None:
            if not r.get('missing'):
                raise ValueError('explain missing forecast')
        elif not number(r['candidate']) or r.get('missing'):
            raise ValueError('invalid candidate')
    body = dict(registered=registration, sealed=now.isoformat(), forecasts=rows)
    receipt = digest(body)
    with Path(path).open('x', encoding='utf8') as f:
        json.dump(body, f, allow_nan=False)
    return receipt


def evaluate(path, receipt, results, *, as_of=None):
    """Compare even when the challenger abstains. No winner is auto-deployed."""
    files = list(zip(path, receipt, strict=True)) if isinstance(path,list) else [(path,receipt)]
    if not files:
        raise ValueError('empty trial')
    batches = []
    protocols = set()
    for file, expected in files:
        batch = json.loads(Path(file).read_text(encoding='utf8'))
        if digest(batch) != expected:
            raise ValueError('receipt mismatch')
        batches.append(batch)
        for r in batch['forecasts']:
            protocols.add((batch['registered'],r['protocol']))
    if len(protocols)!=1:
        raise ValueError('mixed protocols')
    now = datetime.now(timezone.utc)
    cutoff = instant(as_of) if as_of else now
    if not max(instant(b['sealed']) for b in batches) <= cutoff <= now:
        raise ValueError('invalid result cutoff')
    records = {}
    seen = set()
    for batch in sorted(batches,key=lambda b:instant(b['sealed'])):
        for r in batch['forecasts']:
            key = tuple(r[k] for k in IDENTITY)
            if key[:-1] in seen:
                continue  # freeze the first revision across all captures
            seen.add(key[:-1])
            records[key] = r
    joined = {}
    facts = {}
    for result in results:
        key = tuple(result[k] for k in IDENTITY)
        if key not in records or key in joined or result['line'] != records[key]['line'] or not number(result['line']):
            raise ValueError('wrong or repeated result')
        if not instant(records[key]['start']) <= instant(result['available']) <= cutoff:
            raise ValueError('result timing')
        if result['status'] == 'played':
            y = result['actual']
            if not number(y) or facts.setdefault(key[:5],y) != y:
                raise ValueError('invalid or conflicting results')
        elif result['status'] != 'void':
            raise ValueError('unresolved result')
        joined[key] = result
    groups = {}
    for key,r in records.items():
        groups.setdefault(tuple(r[k] for k in GROUP), []).append((r, joined.get(key)))
    output = []
    for group, entries in sorted(groups.items()):
        played = [(r,v['actual']) for r,v in entries if v and v['status']=='played']
        events = [r['event'] for r,y in played]
        losses = {k:[] for k in ['baseline','candidate','line']}
        for r,y in played:
            for k in losses:
                value = r[k] if r.get(k) is not None else r['baseline']
                losses[k].append(abs(value-y))
        diffs = [a-b for a,b in zip(losses['candidate'],losses['baseline'])]
        offered = len(entries)
        pending = sum(v is None for r,v in entries)
        missing = Counter(r['missing'] for r,v in entries if r.get('candidate') is None)
        summary = dict(zip(GROUP,group))
        summary.update(offers=offered, pending=pending, voids=offered-pending-len(played),
                       played=len(played), events=len(set(events)), unavailable=dict(missing),
                       mae={k:sum(v)/len(v) if v else None for k,v in losses.items()},
                       candidate_minus_baseline=interval(diffs,events,reps=2000,seed=1214),
                       changed=sum(r.get('candidate') is not None and r['candidate']!=r['baseline']
                                   for r,y in played))
        from .release import forward_readiness
        summary.update(forward_readiness(entries, summary, interval))
        output.append(summary)
    return output
