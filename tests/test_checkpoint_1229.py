"""A pull during a league build cannot publish partial or superseded grades."""
import json

import pytest

import grade_every as g
import workspace_api as api
import workspace_listings as lists
import workspace_ready as ready
from tests.test_board_withdrawal_1229 import _case, _keys
from tests.test_early_supersede_1229 import _pull


@pytest.mark.parametrize('sport', ['nba','nfl'])
@pytest.mark.parametrize('stage', ['read','grade'])
def test_stop_mid_pass_and_use_existing_replacement(monkeypatch, sport, stage):
    p = _case(monkeypatch, sport)
    data = json.loads(p.prev['body'])
    data['records'] *= 512
    p.prev['body'] = lists._dump(data)
    monkeypatch.setattr(g, '_OUT', {})
    orig, count = g.as_offered if stage == 'read' else g.view, []
    before = g.STATS.copy()

    def observe(*args, **kwargs):
        count.append(1)
        if len(count) == 32:
            _pull(p)
        return orig(*args, **kwargs)

    monkeypatch.setattr(g, 'as_offered' if stage == 'read' else 'view', observe)
    with pytest.raises(ready.Superseded):
        ready._make_checked(p.srv, sport, p.make)
    assert 32 <= len(count) < len(data['records'])
    assert g.STATS['built'] == before['built'] and g.STATS['errors'] == before['errors']
    assert not g._OUT and ready._READY[sport] is p.old
    got = ready._inline(p.srv, sport, p.make, 'offer withdrawn')
    assert _keys(got) == _keys(p.old) - {p.key}
    assert p.made == [sport,sport]
    assert g._OUT[sport,None]['body'] == got['body']


def test_ordinary_read_keeps_grades_and_card_callback_is_not_polled(monkeypatch):
    p = _case(monkeypatch, 'nba')
    original = p.prev['body']
    expected = api._league_board(p.srv,p.lg)[0]
    monkeypatch.setattr(g, '_OUT', {})
    checks=[]
    assert g.board_body(p.lg, original, wait=True, still_current=lambda:checks.append(1) or True)==expected
    assert checks == [1]
    g._OUT.clear()
    assert ready._make_checked(p.srv,p.lg,p.make)[0] == expected


@pytest.mark.parametrize('enabled', [True,False])
def test_cancelled_proof_does_not_store_a_failed_grade(monkeypatch, enabled):
    p = _case(monkeypatch,'nfl')
    monkeypatch.setattr(g, '_OUT', {})
    monkeypatch.setenv('SCOUT_GRADE_INTERRUPT_1229','1' if enabled else '0')
    checks = []

    def check():
        if checks:
            raise RuntimeError('lost proof')
        checks.append(1)
        return True

    got = g.board_body('nfl',p.prev['body'],wait=True,still_current=check,watch=True)
    if enabled:
        assert got is None and not g._OUT
    else:
        assert got == p.old['body'] and g._OUT['nfl',None]['body'] == got
