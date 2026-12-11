import copy
import math
import pytest
from gradecore.distribution_study import compare
from gradecore.tests.test_projection_study import row, REG


def example(event='1'):
    r=row(event=event)
    r['baseline']['outcome_probs']={'over':.5,'under':.5,'push':0.}
    r['candidate']['outcome_probs']={'over':.8,'under':.2,'push':0.}
    return r


def run(rows):
    return compare(rows,registered_at=REG,test_start=REG,reps=100)


def test_brier_and_log_loss_use_actual_side_not_projection_direction():
    c=run([example(),example('2')])['cohorts'][0]
    assert c['candidate']['brier']==pytest.approx(.08)
    assert c['baseline']['brier']==pytest.approx(.5)
    assert c['candidate']['log_loss']==pytest.approx(-math.log(.8))
    assert c['brier_delta']['mean']==pytest.approx(-.42)
    assert not run([example()])['release_allowed']


def test_pushes_scored_and_voids_excluded():
    a=example();a['line']=4
    a['candidate']['outcome_probs']={'over':.3,'under':.2,'push':.5}
    b=example('2');b.update(status='void',actual=None)
    c=run([a,b])['cohorts'][0]
    assert c['voids']==1 and c['played']==1
    assert c['candidate']['brier']==pytest.approx(.38)
    assert sum(b['n'] for b in c['candidate']['nonpush_calibration']['over'])==0
    assert c['baseline']['log_loss_is_infinite']
    assert c['baseline']['log_loss'] is None


def test_conditional_nonpush_chance_and_overconfidence_are_measured():
    a=example();a['candidate']['outcome_probs']={'over':.4,'under':.1,'push':.5}
    bins=run([a])['cohorts'][0]['candidate']['nonpush_calibration']['over']
    assert next(b for b in bins if b['n'])['predicted']==pytest.approx(.8)
    a['actual']=1
    c=run([a])['cohorts'][0]
    assert c['brier_delta']['mean']>0


@pytest.mark.parametrize('p',[{'over':.8,'under':.8,'push':0}, {'over':float('nan'),'under':0,'push':0},
                             {'over':True,'under':0,'push':0},{'over':.5,'under':.5}])
def test_invalid_distributions_fail_without_repairing_them(p):
    r=example();r['candidate']['outcome_probs']=p
    with pytest.raises(ValueError):run([r])


def test_duplicate_forecasts_and_conflicting_results_are_refused():
    a=example();b=copy.deepcopy(a);b['offer_id']='another-capture'
    with pytest.raises(ValueError,match='repeated'):run([a,b])
    b['line']=2.5;b['actual']=7
    with pytest.raises(ValueError,match='conflicting'):run([a,b])


def test_future_inputs_still_fail_probability_evaluation():
    a=example();a['candidate']['inputs_known_through']='2026-12-04T00:00:00Z'
    with pytest.raises(ValueError,match='future'):run([a])
