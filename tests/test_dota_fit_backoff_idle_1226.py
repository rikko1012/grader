"""Idle slates are normal. An explicitly backed-off fit is separate evidence."""
import pytest

import site_watch as watch
from tests.test_dota_fit_watch_1226 import NOW, H, failed, observe, seen


def idle(*, state=None, backoff=None, age=72*H):
    fit = failed(failures=15, failed_at=NOW-2*H) if state is None else state
    retry = dict(failures=15, reason="interrupted", wait_s=6*H) if backoff is None else backoff
    return observe(state=fit, age=age, line_count=0, last=dict(idle=True, fit_backoff=retry))


def test_confirmed_backoff_during_an_empty_slate_is_private_and_actionable():
    row = seen(idle())
    assert row.level == "look"
    assert "15 consecutive" in row.note and "interrupted" in row.note and "4 h" in row.note
    assert "saved" not in row.note
    state = watch.fresh_state()
    for n in range(4):
        assert not watch.update(state, {"dota_model": row}, NOW + n*300, repairs=True)
    assert not state["open"] and not state["told"] and not state["repairs"]


@pytest.mark.parametrize("changes", [
    dict(state={"state": "ok", "ok_at": NOW - 10}),
    dict(state={"state": "running", "started_at": NOW - 200}),
    dict(state=failed(failures=0, reason="memory_admission")),
    dict(state=failed(failures=15, failed_at=NOW - 7*H)),
    dict(state=failed(failures=15, reason="pass_exit_71")),
    dict(state=failed(failures=14)),
    dict(age=H),
    dict(backoff={}),
    dict(backoff=dict(failures=15, reason="interrupted", wait_s=True)),
])
def test_idle_stale_marker_and_unconfirmed_backoffs_stay_quiet(changes):
    assert seen(idle(**changes)).level == "good"


def test_eligible_to_retry_does_not_claim_a_model_recovered_on_a_listed_board():
    facts = idle(state=failed(failures=15, failed_at=NOW-7*H))
    facts["coverage"]={"dota": dict(state="read", at=NOW-1, counts=dict(listed=5))}
    assert seen(facts).level == "look"
    assert "Retry eligible in" not in seen(facts).note
