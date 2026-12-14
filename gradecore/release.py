"""Evidence required before a shared grading candidate can replace live grades."""
import math
from datetime import timedelta
from .evaluation import timestamp


def readiness(historical, prospective, now):
    reasons = []
    if not historical.get('historical_gate_pass'):
        reasons.append('Held-out log-loss improvement has not passed')
    if historical.get('baseline_stage') != 'published':
        reasons.append('Comparison against saved published chances is incomplete')
    bins = historical.get('candidate', {}).get('reliability', [])
    if not bins or any(not isinstance(b.get('gap'), (int, float)) or
                       not math.isfinite(b['gap']) or abs(b['gap']) > .03 for b in bins):
        reasons.append('Held-out reliability bins are not all within three points')
    try:
        elapsed = timestamp(now) - timestamp(prospective['started_at'])
        if elapsed < timedelta(days=7):
            reasons.append('Seven prospective days have not elapsed')
    except (KeyError, TypeError, ValueError):
        reasons.append('Prospective start is not recorded')
    if prospective.get('unique_forecasts', 0) < 500:
        reasons.append('Fewer than 500 settled prospective forecasts')
    ci = prospective.get('delta_ci') or []
    if len(ci) != 2 or any(not isinstance(v, (int, float)) or not math.isfinite(v) for v in ci) or ci[1] >= 0:
        reasons.append('Prospective improvement is not established')
    if prospective.get('side_balance_pass') is not True:
        reasons.append('Over and Under balance has not passed')
    return {'eligible': not reasons, 'reasons': reasons, 'minimum_days': 7,
            'minimum_forecasts': 500, 'checked_at': now}


def forward_readiness(entries, summary, interval):
    """Alternative evidence for review, independent of historical backtest wins.

    Called on one frozen forward cohort only. No flag, version, or stake writes.
    """
    reasons = []
    played = [(r,v['actual']) for r,v in entries if v and v['status']=='played']
    if summary['pending']:
        reasons.append('Pending settlements')
    if len(played)<500 or summary['events']<60:
        reasons.append('Need 500 played offers across 60 events')
    clocks = [timestamp(r['issued']) for r,y in played]
    if not clocks or max(clocks)-min(clocks)<timedelta(days=7):
        reasons.append('Need seven days of actual prediction coverage')
    ci = summary['candidate_minus_baseline']['ci95']
    if not ci or ci[1]>=0:
        reasons.append('Forward projection gain is uncertain')
    projection_reasons = reasons.copy()
    decided = [(r,int(y>r['line'])) for r,y in played if y!=r['line']]
    p_rows = [(r,y) for r,y in decided if r.get('basis')=='decisive_published'
              and 'candidate_over' in r and 'baseline_over' in r]
    if len(p_rows)!=len(decided) or len(p_rows)<500 or len({r['event'] for r,y in p_rows})<60:
        reasons.append('Incomplete published probability comparison')
    metrics = {}
    if p_rows:
        events = [r['event'] for r,y in p_rows]
        for name, loss in [('brier',lambda p,y:(p-y)**2),
                           ('log_loss',lambda p,y:-math.log(p if y else 1-p))]:
            errors = [loss(r['candidate_over'],y)-loss(r['baseline_over'],y) for r,y in p_rows]
            metrics[name] = interval(errors,events,reps=2000,seed=1214)
            bounds = metrics[name]['ci95']
            if not bounds or bounds[1]>=0:
                reasons.append('Forward '+name+' gain is uncertain')
        bins = {}
        for r,y in p_rows:
            p = r['candidate_over']
            bins.setdefault(int(p*10),[]).append(p-y)
        metrics['calibration'] = {i:dict(n=len(v),gap=sum(v)/len(v)) for i,v in bins.items()}
        if any(len(v)<30 or abs(sum(v)/len(v))>.03 for v in bins.values()):
            reasons.append('Thin or miscalibrated probability band')
        for side in ('over','under'):
            errors = [r['candidate_over']-y for r,y in p_rows
                      if (r['candidate_over']>.5 if side=='over' else r['candidate_over']<.5)]
            if len(errors)<30 or abs(sum(errors)/len(errors))>.03:
                reasons.append('Insufficient reliability on '+side)
    return dict(projection_review=not projection_reasons,projection_holds=projection_reasons,
                probability_review=not reasons,probability_holds=reasons,
                probability_diagnostics=metrics,automatic_release=False)
