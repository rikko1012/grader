"""unpark-3-1220 (owner 2026-12-20 "No more shadow tests. I want actual results."): the soccer switches that tested
better are LIVE by the sports service's start-up defaults (sports/flags.py SOCCER_LIVE_1220), each with the Render value
"0" as its rollback. Applied to a dict here, never to os.environ (a leaked "1" would break other files' off checks)."""
from pathlib import Path

import pytest

from sports import expansion_forecasts as model, expansion_history as history, expansion_soccer_detail as detail
from sports import flags, service

KING_FM = '1422593'
KING = 'soccer:player:espn:409541'


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in flags.SOCCER_LIVE_1220 + ('SOCCER_FM_ZERO_SETTLE',):
        monkeypatch.delenv(k, raising=False)


def _service_env(monkeypatch, **render):
    """The environment the sports service (and its scheduled jobs) run with, given these Render values."""
    env = dict(render)
    service.apply_default_flags(env)
    for k in flags.SOCCER_LIVE_1220:
        monkeypatch.setenv(k, env[k])
    return env


def test_service_turns_the_four_soccer_switches_on_and_render_zero_wins():
    env = {}
    service.apply_default_flags(env)
    assert {k: env[k] for k in flags.SOCCER_LIVE_1220} == dict.fromkeys(
        ('SOCCER_FM_ZERO_FILL', 'SOCCER_GA_PRIOR', 'SOCCER_FM_LINK_1203', 'SOCCER_HALF_THIN_GUARD'), '1')
    env = dict.fromkeys(flags.SOCCER_LIVE_1220, '0')
    service.apply_default_flags(env)
    assert all(env[k] == '0' for k in flags.SOCCER_LIVE_1220)


def test_fm_zero_fill_live_history_and_settlement_coupled(monkeypatch):
    _service_env(monkeypatch)
    assert history.fm_zero_fill_on() and history.fm_zero_settle_on()
    minutes = [{'event_id': 'm', 'date': '2026-11-20T15:00:00Z', 'value': 90, 'source': 'fotmob', 'known_at': 'x'}]
    games = history.zero_fill([], minutes)
    assert [g['value'] for g in games] == [0.0] and games[0]['zero_filled']
    _service_env(monkeypatch, SOCCER_FM_ZERO_FILL='0')                     # rollback: both off again (as on main)
    assert not history.fm_zero_fill_on() and not history.fm_zero_settle_on()


def test_ga_prior_live_and_rollback(monkeypatch):
    _service_env(monkeypatch)
    p = model.ga_prior('soccer', 'goals', 'Forward')
    assert p and p['version'] == model.GA_PRIOR_VERSION
    assert model.ga_prior('soccer', 'shots', 'Forward') is None and model.ga_prior('tennis', 'goals', 'Forward') is None
    _service_env(monkeypatch, SOCCER_GA_PRIOR='0')
    assert model.ga_prior('soccer', 'goals', 'Forward') is None


def test_king_link_live_and_rollback(monkeypatch):
    _service_env(monkeypatch)
    assert detail.gated_links_on() and detail.active_links()[KING_FM][0] == KING
    fm = [{'event_id': 'f', 'source': 'fotmob', 'value': 30}]
    assert detail.drop_gated_fotmob(fm, KING) == fm
    _service_env(monkeypatch, SOCCER_FM_LINK_1203='0')
    assert KING_FM not in detail.active_links() and detail.drop_gated_fotmob(fm, KING) == []


def test_half_thin_guard_live_and_rollback(monkeypatch):
    _service_env(monkeypatch)
    assert model.half_thin_guard_on()
    _service_env(monkeypatch, SOCCER_HALF_THIN_GUARD='0')
    assert not model.half_thin_guard_on()


def test_each_rollback_leaves_the_other_switches_on(monkeypatch):
    for k in flags.SOCCER_LIVE_1220:
        env = _service_env(monkeypatch, **{k: '0'})
        assert [x for x in flags.SOCCER_LIVE_1220 if env[x] != '1'] == [k]


def test_github_backfill_runs_with_the_same_soccer_switches():
    """The GitHub history backfill writes the gated link's read cursor; it must not record the link off."""
    src = (Path(__file__).resolve().parents[2] / 'scripts' / 'github_sport_backfill.py').read_text(encoding='utf-8')
    assert 'from sports.flags import apply_soccer_live' in src and 'apply_soccer_live(os.environ)' in src
