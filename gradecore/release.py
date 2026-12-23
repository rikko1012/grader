"""Has a grading candidate done better than what is live? Decided by results alone (owner 2026-12-22): no number of days and no
number of forecasts has to pass first. A small sample counts by its size (autoswitch)."""
import math
from datetime import timedelta
from . import autoswitch
from .evaluation import timestamp

MAX_GAP = .03           # stated against won, per bin or side, after shrinking by the number of forecasts


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _result(doc):
    """(log-loss difference against the live version, forecasts) of one evidence block, or None. Negative = better."""
    n, d, ci = doc.get('unique_forecasts'), doc.get('log_loss_delta'), doc.get('delta_ci') or []
    if d is None and len(ci) == 2 and all(_number(v) for v in ci):
        d = sum(ci) / 2
    return (d, n) if _number(d) and _number(n) and n > 0 else None


def readiness(historical, prospective, now):
    """eligible = better than the live version on every saved result so far, and neither a chance bin nor a side is off.
    prospective['live'] = the candidate is on now: it stays on until its gain is gone. Days and counts are reported only."""
    reasons = []
    found = [r for r in (_result(historical), _result(prospective)) if r]
    n = sum(k for _, k in found)
    gain = -sum(d * k for d, k in found) / n if n else None
    if not n:
        reasons.append('No settled comparison against the live version')
    elif not autoswitch.choose(bool(prospective.get('live')), gain, n):
        reasons.append('Not better than the live version on past results')
    for b in historical.get('candidate', {}).get('reliability', []):
        gap, k = b.get('gap'), b.get('n')
        if not _number(gap) or abs(autoswitch.shrink(gap, k) if _number(k) else gap) > MAX_GAP:
            reasons.append('A chance bin is more than three points off')
            break
    if prospective.get('side_balance_pass') is False:
        reasons.append('Over and Under balance has not passed')
    try:
        days = round((timestamp(now) - timestamp(prospective['started_at'])) / timedelta(days=1), 2)
    except (KeyError, TypeError, ValueError):
        days = None
    return {'eligible': not reasons, 'reasons': reasons, 'gain': gain, 'forecasts': n, 'days': days, 'checked_at': now}


def forward_readiness(entries, summary, interval):
    """Alternative evidence, independent of historical backtest wins: a gain whose interval, widened for few events, excludes 0.

    Called on one frozen forward cohort only. No flag, version, or stake writes.
    """
    reasons = []
    played = [(r,v['actual']) for r,v in entries if v and v['status']=='played']
    delta = summary['candidate_minus_baseline']
    ci = autoswitch.widen(delta.get('mean'), delta['ci95'], summary['events'])
    if not ci or ci[1]>=0:
        reasons.append('Forward projection gain is uncertain')
    projection_reasons = reasons.copy()
    decided = [(r,int(y>r['line'])) for r,y in played if y!=r['line']]
    p_rows = [(r,y) for r,y in decided if r.get('basis')=='decisive_published'
              and 'candidate_over' in r and 'baseline_over' in r]
    if not p_rows or len(p_rows)!=len(decided):
        reasons.append('Incomplete published probability comparison')
    metrics = {}
    if p_rows:
        events = [r['event'] for r,y in p_rows]
        for name, loss in [('brier',lambda p,y:(p-y)**2),
                           ('log_loss',lambda p,y:-math.log(p if y else 1-p))]:
            errors = [loss(r['candidate_over'],y)-loss(r['baseline_over'],y) for r,y in p_rows]
            metrics[name] = interval(errors,events,reps=2000,seed=1214)
            bounds = autoswitch.widen(metrics[name].get('mean'), metrics[name]['ci95'], len(set(events)))
            if not bounds or bounds[1]>=0:
                reasons.append('Forward '+name+' gain is uncertain')
        bins = {}
        for r,y in p_rows:
            p = r['candidate_over']
            bins.setdefault(int(p*10),[]).append(p-y)
        metrics['calibration'] = {i:dict(n=len(v),gap=sum(v)/len(v)) for i,v in bins.items()}
        if any(abs(autoswitch.shrink(sum(v)/len(v), len(v)))>MAX_GAP for v in bins.values()):
            reasons.append('Miscalibrated probability band')
        for side in ('over','under'):
            errors = [r['candidate_over']-y for r,y in p_rows
                      if (r['candidate_over']>.5 if side=='over' else r['candidate_over']<.5)]
            if errors and abs(autoswitch.shrink(sum(errors)/len(errors), len(errors)))>MAX_GAP:
                reasons.append('Miscalibrated on '+side)
    return dict(projection_review=not projection_reasons,projection_holds=projection_reasons,
                probability_review=not reasons,probability_holds=reasons,
                probability_diagnostics=metrics,automatic_release=False)
