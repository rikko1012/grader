"""Frozen, exact-line probability evaluation; no grade policy or automatic release.

Scores conditional-on-participation Over/Under/Push probabilities. Void/retirement
pricing and realized entry payouts require their separate platform evaluation.
"""
from collections import defaultdict
import math
from .projection_study import validate, interval

OUTCOMES = ('over', 'under', 'push')


def probabilities(model):
    p = model.get('outcome_probs')
    if not isinstance(p, dict) or set(p) != set(OUTCOMES):
        raise ValueError('exact-line over/under/push probabilities required')
    values = [p[k] for k in OUTCOMES]
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or
           not math.isfinite(v) or not 0 <= v <= 1 for v in values):
        raise ValueError('finite probabilities in [0,1] required')
    if not math.isclose(sum(values), 1., rel_tol=0., abs_tol=1e-9):
        raise ValueError('probabilities must sum to one; no silent normalization')
    return values


def compare(rows, *, registered_at, test_start, reps=2000, seed=7):
    if isinstance(reps, bool) or not isinstance(reps, int) or not 100 <= reps <= 10000:
        raise ValueError('bootstrap repetitions must be 100..10000')
    groups = defaultdict(list)
    for r in validate(rows, registered_at=registered_at, test_start=test_start):
        probabilities(r['baseline']); probabilities(r['candidate'])
        groups[(r['sport'], r['market'], r['period'], r['platform'])].append(r)
    cohorts = []
    for key, records in sorted(groups.items()):
        played = [r for r in records if r['status'] == 'played']
        # Capture IDs may differ for the same offer. Such repeated evidence must
        # not make the sample appear larger. Keep distinct lines/forecast times.
        identities = set(); actuals = {}
        for r in played:
            identity = (r['event_id'], r['player_id'], r['line'], r['forecast_at'])
            if identity in identities:
                raise ValueError('repeated exact-line forecast evidence')
            identities.add(identity)
            result = (r['event_id'], r['player_id'])
            if result in actuals and actuals[result] != r['actual']:
                raise ValueError('conflicting actual results')
            actuals[result] = r['actual']
        events = [r['event_id'] for r in played]
        scores = {}; report = dict(zip(('sport','market','period','platform'), key))
        report.update(offers=len(records), played=len(played), voids=len(records)-len(played),
                      events=len(set(events)), unique_results=len(actuals))
        for name in ('baseline', 'candidate'):
            brier=[]; losses=[]; impossible=0
            bins={side:[{'n':0,'sum_probability':0.,'hits':0} for _ in range(10)]
                  for side in ('over','under')}
            for r in played:
                p=probabilities(r[name])
                outcome=0 if r['actual']>r['line'] else 1 if r['actual']<r['line'] else 2
                brier.append(sum((v-int(i==outcome))**2 for i,v in enumerate(p)))
                if p[outcome]==0: impossible+=1
                else: losses.append(-math.log(p[outcome]))
                # Calibration conditional on no push, evaluated on non-push
                # outcomes only. Never compare this to raw over probabilities.
                if outcome!=2 and p[2]<1:
                    for i,side in enumerate(('over','under')):
                        q=p[i]/(1-p[2]); bucket=bins[side][min(9,int(q*10))]
                        bucket['n']+=1;bucket['sum_probability']+=q;bucket['hits']+=int(outcome==i)
            scores[name]=brier
            calibration={side:[{'low':i/10,'high':(i+1)/10,'n':v['n'],
                                'predicted':v['sum_probability']/v['n'] if v['n'] else None,
                                'observed':v['hits']/v['n'] if v['n'] else None}
                               for i,v in enumerate(values)] for side,values in bins.items()}
            report[name]={'brier':sum(brier)/len(brier) if brier else None,
                          'log_loss':sum(losses)/len(losses) if losses and not impossible else None,
                          'zero_probability_observed_outcomes':impossible,
                          'log_loss_is_infinite':bool(impossible),
                          'nonpush_calibration':calibration}
        report['brier_delta']=interval([c-b for b,c in zip(scores['baseline'],scores['candidate'])],
                                       events,reps=reps,seed=seed)
        cohorts.append(report)
    return {'cohorts':cohorts,'release_allowed':False,
            'basis':'offer-weighted exact-line probabilities, event-clustered intervals; no payout validation'}
