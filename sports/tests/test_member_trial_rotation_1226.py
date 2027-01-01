"""Busy member passes rotate private work without changing shared publishers."""
from collections import Counter
from types import SimpleNamespace
import pytest

from sports import listed_research
from sports.model import pair_store, period_book, td_split
from sports.new_sports import member, period_trials, usage_trials, published_trials, cfb_receiving_trial, nhl_power_play_trial


def test_rotation_bounded_and_switchable(tmp_path, monkeypatch):
    monkeypatch.setenv('SPORTS_MEMBER_TRIAL_ROTATION_1226', '1')
    all_trials = member._trial_turn(tmp_path, 10)
    assert len(all_trials) == 11 and not list(tmp_path.iterdir())
    for _ in range(2):
        assert Counter(k for i in range(4) for k in member._trial_turn(tmp_path, 47)) == Counter(all_trials)
    turns = [member._trial_turn(tmp_path, 58) for i in range(24)]
    for i in range(13):
        assert all(len(t) == 1 for t in turns)
        assert set.union(*turns[i:i+12]) == all_trials
    monkeypatch.setenv('SPORTS_MEMBER_TRIAL_ROTATION_1226', '0')
    assert member._trial_turn(tmp_path, 58) == all_trials


def test_elapsed_guard_and_bad_marker(tmp_path, monkeypatch):
    monkeypatch.setenv('SPORTS_MEMBER_TRIAL_ROTATION_1226', '1')
    marker = tmp_path / 'member-trial-turn.json'
    marker.write_text('bad')
    assert member._trial_turn(tmp_path, 48) == set(member._TRIAL_GROUPS[0])
    assert len(member._trial_turn(tmp_path, 68)) == 11
    def broken(*a):
        raise OSError
    monkeypatch.setattr(member, 'write', broken)
    assert len(member._trial_turn(tmp_path, 48)) == 11


def test_real_entrypoint_protects_members_and_pair_sidecars(tmp_path, monkeypatch):
    monkeypatch.setenv('SPORTS_MEMBER_TRIAL_ROTATION_1226', '1')
    monkeypatch.setenv(member.SNAPSHOT_ENV, '1')
    tick, calls = [0.], []
    def take(name, value):
        calls.append(name)
        tick[0] += value
    def publish(*a, **kw):
        take('publish', 39.)
        return dict(status='ok', sports={})
    monkeypatch.setattr(member, 'time', SimpleNamespace(monotonic=lambda: tick[0]))
    monkeypatch.setattr(member, 'run', publish)
    monkeypatch.setattr(listed_research, 'run', lambda *a, **k: take('listed', 11.))
    monkeypatch.setattr(period_trials, 'run', lambda *a: take('pg09', 2.))
    monkeypatch.setattr(usage_trials, 'run_one', lambda p, s, supplemental=False: take(('period_' if supplemental else 'usage_') + s, .55))
    monkeypatch.setattr(td_split, 'run', lambda *a, seconds: take('td_split', seconds))
    monkeypatch.setattr(published_trials, 'run', lambda *a: take('published', 1.6))
    monkeypatch.setattr(period_book, 'run_one', lambda p, lg, seconds: take('roles_' + lg, seconds))
    monkeypatch.setattr(pair_store, 'run', lambda p, lg, seconds: take('pairs_' + lg, seconds))
    monkeypatch.setattr(cfb_receiving_trial, 'run', lambda *a: take('receiving', .8))
    monkeypatch.setattr(nhl_power_play_trial, 'run', lambda *a: take('power_play', .8))
    private = []
    for i in range(4):
        tick[0] = 0.
        calls.clear()
        assert member.main(['--root', str(tmp_path)]) == 0
        assert calls[:2] == ['publish', 'listed']
        assert [k for k in calls if k.startswith('pairs_')] == ['pairs_nba', 'pairs_nfl']
        assert tick[0] < 60
        private.extend(k for k in calls[2:] if not k.startswith('pairs_'))
    assert Counter(private) == Counter(member._trial_turn(tmp_path, 0))
