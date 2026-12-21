"""audit-1215 (lolcenter cluster, Dota part): per-platform success clock of the Dota forecast worker. The LoL part of this cluster
is lol/tests/test_audit1215_lolcenter.py (this folder never imports lol)."""
import json
import time
from datetime import datetime, timedelta, timezone

import pytest

import dota_estimates as est
import dota_forecast_worker as w

FLAG = 'SCOUT_AUDIT1215_DOTAPLAT'


def iso(dt):
    return dt.strftime('%Y-%m-%dT%H:%M:%SZ')


def _set_pass(doc):
    with est._LOCK:
        est._S['pass'] = dict(doc, read_at=time.time())


def _index_and_row(platform):
    start = datetime.now(timezone.utc) + timedelta(hours=3)
    view = {'identity': {'event_id': 'e1', 'player_id': 'p1', 'stat': 'kills', 'scope': 'maps_1_2', 'line': 9.5},
            'made_at': iso(datetime.now(timezone.utc) - timedelta(hours=2)), 'chances': {'over': 0.61, 'under': 0.39},
            'offered_sides': ['over', 'under'], 'label': 'x'}
    rec = {'offer': {'platform': platform, 'offer_id': 'o1', 'revision': 'r1', 'line': 9.5,
                     'over': {'offered': True}, 'under': {'offered': True}},
           'event': {'id': 'e1', 'start_utc': iso(start)}, 'player': {'id': 'p1'}, 'market': {'stat': 'kills', 'period': 'maps_1_2'}}
    return {(platform, 'o1', 'r1'): view}, rec


@pytest.fixture(autouse=True)
def _reset():
    est.reset()
    yield
    est.reset()


def test_19_a_pass_that_saw_no_underdog_listing_does_not_stamp_underdog():
    """The pass succeeded (global ok_at stamped) but Underdog's latest read was too old: only PrizePicks gets the new time."""
    prev = {'ok_at': '2026-12-14T09:00:00Z', 'ok_at_by_platform': {'prizepicks': '2026-12-14T09:00:00Z',
                                                                    'underdog': '2026-12-14T09:00:00Z'}}
    st = {'finished_at': '2026-12-14T11:00:00Z', 'listed': {'prizepicks': {'read_at': '2026-12-14T10:58:00Z', 'offers': 3},
                                                             'underdog': {'read_at': None, 'offers': 0}}}
    assert w.pass_ok_at(st, prev) == '2026-12-14T11:00:00Z'                 # the global clock: unchanged rule
    assert w.pass_ok_at_by_platform(st, prev) == {'prizepicks': '2026-12-14T11:00:00Z', 'underdog': '2026-12-14T09:00:00Z'}
    # a failed or refused pass stamps no platform; a pass with no listing step carries every platform
    assert w.pass_ok_at_by_platform(dict(st, failed='X'), prev) == prev['ok_at_by_platform']
    assert w.pass_ok_at_by_platform(dict(st, refused='pass_running'), prev) == prev['ok_at_by_platform']
    assert w.pass_ok_at_by_platform({'finished_at': '2026-12-14T11:00:00Z'}, prev) == prev['ok_at_by_platform']
    assert w.pass_ok_at_by_platform(st, None) == {'prizepicks': '2026-12-14T11:00:00Z'}
    # the first pass after the worker update: the old status's success time seeds both platforms (never an empty clock)
    old = {'finished_at': '2026-12-14T10:55:00Z', 'ok_at': '2026-12-14T10:55:00Z'}
    assert w.pass_ok_at_by_platform(dict(st, failed='X'), old) == {'prizepicks': '2026-12-14T10:55:00Z',
                                                                   'underdog': '2026-12-14T10:55:00Z'}
    assert w.pass_ok_at_by_platform(st, old) == {'prizepicks': '2026-12-14T11:00:00Z', 'underdog': '2026-12-14T10:55:00Z'}


def test_19_underdog_estimate_unseen_by_the_worker_is_withheld_with_the_flag_on(monkeypatch):
    now = datetime.now(timezone.utc)
    index, rec = _index_and_row('underdog')
    _set_pass({'ok_at': iso(now - timedelta(minutes=2)),
               'ok_at_by_platform': {'prizepicks': iso(now - timedelta(minutes=2)), 'underdog': iso(now - timedelta(hours=3))}})
    monkeypatch.delenv(FLAG, raising=False)
    off = est.estimate_for(rec, index)
    assert off is not None                                 # the defect as live (flag off: unchanged behaviour)
    monkeypatch.setenv(FLAG, '1')
    assert est.estimate_for(rec, index) is None            # the worker has not re-checked Underdog for 3 h
    pp_index, pp_rec = _index_and_row('prizepicks')
    assert est.estimate_for(pp_rec, pp_index) is not None  # PrizePicks was re-checked 2 min ago: shown as today


def test_19_status_without_the_platform_clock_is_judged_on_the_global_clock_alone(monkeypatch):
    now = datetime.now(timezone.utc)
    index, rec = _index_and_row('underdog')
    _set_pass({'ok_at': iso(now - timedelta(minutes=2))})            # a pass_status.json from before this change
    monkeypatch.setenv(FLAG, '1')
    assert est.estimate_for(rec, index) is not None


def test_19_flag_off_output_is_identical(monkeypatch):
    now = datetime.now(timezone.utc)
    for by in ({'prizepicks': iso(now), 'underdog': iso(now - timedelta(hours=5))}, {}, None):
        for platform in ('underdog', 'prizepicks'):
            index, rec = _index_and_row(platform)
            doc = {'ok_at': iso(now - timedelta(minutes=2))}
            if by is not None:
                doc['ok_at_by_platform'] = by
            _set_pass(doc)
            monkeypatch.delenv(FLAG, raising=False)
            a = est.estimate_for(rec, index)
            _set_pass({'ok_at': doc['ok_at']})
            b = est.estimate_for(rec, index)
            assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True) and a is not None


def test_19_pass_status_file_carries_the_platform_clock(tmp_path, monkeypatch):
    monkeypatch.setenv('DOTA_FORECAST_DIR', str(tmp_path))
    (tmp_path / 'pass_status.json').write_text(json.dumps({'ok_at': '2026-12-14T10:00:00Z',
                                                           'ok_at_by_platform': {'underdog': '2026-12-14T09:00:00Z'}}))
    assert est.read_pass()['ok_at_by_platform'] == {'underdog': '2026-12-14T09:00:00Z'}
    (tmp_path / 'pass_status.json').write_text(json.dumps({'ok_at': '2026-12-14T10:00:00Z'}))
    assert est.read_pass().get('ok_at_by_platform') is None


@pytest.mark.parametrize('book,other', [('underdog', 'prizepicks'), ('prizepicks', 'underdog')])
def test_slip_rechecks_both_clocks_after_snapshot(monkeypatch, book, other):
    """A successful pass for the other app cannot renew a cached letter during a slip check."""
    import esports_stale
    import workspace_dota as board

    now = datetime.now(timezone.utc).replace(microsecond=0)
    monkeypatch.setattr(esports_stale, 'clock', lambda: now.timestamp())
    monkeypatch.setenv(FLAG, '1')
    index, rec = _index_and_row(book)
    rec.update(slip_ok=True, scout={'p_over': 0.61, 'read_rev': 'f1', 'side': 'over'})
    rec['player'].update(key='p1', name='Player')
    snapshot = {'at': now.timestamp() - 30, 'index': {(book, 'o1'): rec},
                'feeds': {book: {'state': 'ok'}},
                'estimates': {(book, 'o1'): {'letter': 'B', 'forecast_id': 'f1'}}}
    monkeypatch.setattr(board, 'snapshot', lambda *_: snapshot)
    leg = dict(book=book, side='over', row_id='o1', line=9.5, rev='r1', read_rev='f1', shown_p=0.61)

    def check():
        return board.check_leg(None, leg, 'dota', now)

    limit = esports_stale.DOTA_PASS_MAX_AGE_S
    before = iso(now - timedelta(seconds=limit - 1))
    after = iso(now - timedelta(seconds=limit + 1))
    _set_pass({'ok_at': iso(now), 'ok_at_by_platform': {other: iso(now), book: before}})
    assert check()['ok']
    _set_pass({'ok_at': iso(now), 'ok_at_by_platform': {other: iso(now), book: after}})
    assert est.estimate_for(rec, index) is None
    result = check()
    assert not result['ok']
    assert [(p['code'], p.get('retry')) for p in result['problems']] == [('forecast_old', True)]
    monkeypatch.delenv(FLAG)
    assert check()['ok']  # rollback uses the global clock only
    monkeypatch.setenv(FLAG, '1')
    _set_pass({'ok_at': before})  # legacy worker
    assert check()['ok']
    _set_pass({'ok_at': after, 'ok_at_by_platform': {book: iso(now)}})
    result = check()
    assert not result['ok'] and result['problems'][0]['code'] == 'forecast_old'
