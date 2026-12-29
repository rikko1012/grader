"""A modern count poll is bounded even when it is the first caller of shared()."""
from concurrent.futures import ThreadPoolExecutor
import threading
import time
from types import SimpleNamespace

import pytest

import book_providers as bp
import server
import workspace_api as api
import workspace_books as wb


def request(sport=None, ready='1'):
    q = {} if ready is None else {'ready': ready}
    if sport is not None:
        q['sport'] = sport
    h = SimpleNamespace(send=lambda status, obj, headers=None: (status, obj, headers))
    return api.get_book_lines(h, server, q, None, None, None)


def pending(answer):
    assert answer == (202, {'warming': True, 'retry_s': 5}, {'Retry-After': '5'})


def key(*sports):
    return ('ws_book_lines', sports) + bp._dabble_key(sports)


def drain():
    until = time.monotonic() + 4
    while api._BOOK_READS or server._INFLIGHT or any(t > 0 for t in bp._DABBLE_BG.values()):
        assert time.monotonic() < until
        time.sleep(.002)


@pytest.fixture
def local(monkeypatch):
    for name, val in (('_RESULTS', {}), ('_INFLIGHT', {}), ('_RES_BYTES', [0, 0.]), ('_SWEPT', [0.])):
        monkeypatch.setattr(server, name, val)
    for name in ('_BOOK_READS', '_BOOK_LINES_GOOD', '_BOOK_LINES_AT'):
        monkeypatch.setattr(api, name, {})
    monkeypatch.setattr(api, '_BOOK_READ_WAIT', .05)
    monkeypatch.setattr(api, 'access', lambda *a: {'nba': True, 'nfl': True, 'nhl': False})
    monkeypatch.setattr(api, '_book_about', lambda pid, p, sports: {'group': 'pickem', 'priced': list(sports)})
    monkeypatch.setattr(bp, 'start', lambda *a: None)
    monkeypatch.setattr(bp, 'enabled_ids', lambda: ['epick'])
    monkeypatch.setattr(bp, 'providers', lambda: {k: {'sports': ['nba', 'nfl', 'nhl']} for k in ('epick', 'dabble')})
    monkeypatch.setattr(bp, '_DABBLE_LAST', {})
    monkeypatch.setattr(bp, '_DABBLE_BG', {})
    monkeypatch.setattr(bp, 'enabled', lambda pid: False)
    item = SimpleNamespace(opened=threading.Event(), release=threading.Event(), calls=[], count=7,
                           states={'epick': {}, 'dabble': {'at': 123, 'deadlines': {}}})
    monkeypatch.setattr(bp, 'state', lambda pid: item.states[pid])
    monkeypatch.setattr(wb, 'feed_note', lambda *a: ('ok', 'time'))
    monkeypatch.setattr(wb, 'comparison_refs', lambda *a: [])

    def read(srv, sport, pid, now):
        assert srv is server
        item.calls.append(sport)
        item.opened.set()
        assert item.release.wait(5)
        return item.count

    monkeypatch.setattr(wb, 'open_lines', read)
    try:
        yield item
    finally:
        item.release.set()
        drain()


def test_cold_burst_is_bounded_one_producer_then_immediate_hits(local, monkeypatch):
    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=8) as workers:
        answers = list(workers.map(lambda _: request('nba'), range(8)))
    assert time.monotonic() - start < .8
    for answer in answers:
        pending(answer)
    assert local.calls == ['nba']
    assert len(api._BOOK_READS) == len(server._INFLIGHT) == 1
    assert key('nba') not in server._RESULTS
    local.release.set()
    drain()
    # Warm requests must not require a thread or claim another key.
    monkeypatch.setattr(threading, 'Thread', lambda *a, **kw: pytest.fail('worker per hit'))
    for _ in range(10):
        st, doc, _ = request('nba')
        assert st == 200 and doc['books'] == {'epick': {'nba': 7}}
        assert doc['about']['epick']['priced'] == ['nba']
    assert request('nba', None)[1] == doc
    assert len(local.calls) == 1
    local.states['epick']['withdrawn'] = True
    assert all('epick' not in request('nba')[1].get(k, {}) for k in ('books', 'feeds', 'about', 'kept'))


@pytest.mark.parametrize('legacy', [None, '0', 'yes'])
def test_join_original_client_or_prewarm_without_another_worker(local, legacy):
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(request, 'nba', legacy)
        try:
            assert local.opened.wait(2)
            start = time.monotonic()
            pending(request('nba'))
            assert time.monotonic() - start < .65
            assert not api._BOOK_READS and not first.done()
        finally:
            local.release.set()
        assert first.result(timeout=2) == request('nba')
    assert local.calls == ['nba']


def test_join_finished_legacy_build_inside_budget_returns_real_data(local, monkeypatch):
    monkeypatch.setattr(api, '_BOOK_READ_WAIT', .5)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(request, 'nba', None)
        assert local.opened.wait(2)
        threading.Timer(.025, local.release.set).start()
        st, doc, _ = request('nba')
        assert st == 200 and doc == first.result(timeout=2)[1]
    assert len(local.calls) == 1


def test_capacity_and_scope_isolation_no_queue_no_unauthorized_work(local):
    for sport in ('nhl', 'invalid', ['nba']):
        assert request(sport)[0] == 404
    pending(request('nba'))
    pending(request('nfl'))
    assert request() == (503, {'error': 'Book lines unavailable'}, {'Retry-After': '5'})
    assert sorted(local.calls) == ['nba', 'nfl']
    assert len(server._INFLIGHT) == len(api._BOOK_READS) == 2
    local.release.set()
    drain()
    assert request()[1]['books'] == {'epick': {'nba': 7, 'nfl': 7}}
    assert set(server._RESULTS) == {key('nba'), key('nfl'), key('nba', 'nfl')}


def test_same_ttl_refreshes_once_and_never_serves_expired_copy(local):
    local.release.set()
    old = request('nba', None)
    k = key('nba')
    item = server._RESULTS[k]
    local.opened.clear()
    local.release.clear()
    local.count = 9
    server._RESULTS[k] = (item[0] - 31, *item[1:3], item[3] - 31, *item[4:])
    assert request('nba') == old
    assert local.opened.wait(2)
    assert request('nba') == old
    server._RESULTS[k] = (item[0] - 301, *item[1:3], item[3] - 301, *item[4:])
    pending(request('nba'))
    local.release.set()
    drain()
    assert request('nba')[1]['books']['epick']['nba'] == 9
    assert len(local.calls) == 2


def test_dabble_hard_stamp_bypasses_hot_answer_and_rechecks_after_wait(local, monkeypatch):
    monkeypatch.setattr(bp, 'enabled', lambda pid: pid == 'dabble')
    state = local.states['dabble']
    state['deadlines'] = {'nba': (time.time() + 100,)}
    local.release.set()
    request('nba', None)
    local.count = 2
    local.release.clear()
    state['withdrawn_at'] = time.time()
    pending(request('nba'))
    local.release.set()
    drain()
    assert request('nba')[1]['books']['epick']['nba'] == 2
    state['deadlines'] = {'nba': (time.time() - 1,)}
    local.count = 0
    assert request('nba')[1]['books']['epick']['nba'] == 0
    assert len(local.calls) == 3


def test_real_failure_and_thread_start_failure_are_not_fake_progress(local, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(threading.Thread, 'start', lambda *a: (_ for _ in ()).throw(RuntimeError('full')))
        assert request('nba')[0] == 503
        assert not api._BOOK_READS and not server._INFLIGHT
    monkeypatch.setattr(bp, 'providers', lambda: {'epick': {'sports': ['nba']}})
    monkeypatch.setattr(wb, 'feed_note', lambda *a: (_ for _ in ()).throw(RuntimeError('down')))
    local.release.set()
    assert request('nba')[0] == request('nba')[0] == 503
    assert local.calls == ['nba']
    assert not api._BOOK_READS


@pytest.mark.parametrize('busy', ['shared', 'worker'])
def test_contended_bookkeeping_lock_cannot_exceed_wait_budget(local, busy):
    lock = server._RG if busy == 'shared' else api._BOOK_READ_LOCK
    with ThreadPoolExecutor(max_workers=1) as pool, lock:
        assert pool.submit(request, 'nba').result(timeout=.55)[0] == 503
    assert not local.calls and not server._INFLIGHT and not api._BOOK_READS


def test_changing_stamp_during_join_cannot_publish_withdrawn_count(local, monkeypatch):
    monkeypatch.setattr(api, '_BOOK_READ_WAIT', .6)
    monkeypatch.setattr(bp, 'enabled', lambda pid: pid == 'dabble')
    state = local.states['dabble']
    state['deadlines'] = {'nba': (time.time() + 60,)}

    def read(srv, sport, pid, now):
        local.calls.append(sport)
        if len(local.calls) == 1:
            state['withdrawn_at'] = time.time()
            return 23
        return 0

    monkeypatch.setattr(wb, 'open_lines', read)
    assert request('nba')[1]['books'] == {'epick': {'nba': 0}}
    assert len(local.calls) == 2


def test_dabble_poll_only_uses_ordinary_single_background_refresh(local, monkeypatch):
    monkeypatch.setattr(bp, 'enabled', lambda pid: pid == 'dabble')
    state = local.states['dabble']
    state['deadlines'] = {'nba': (time.time() + 60,)}
    local.release.set()
    first = request('nba', None)
    local.release.clear()
    local.opened.clear()
    local.count = 3
    state['at'] += 1
    assert request('nba') == first
    assert local.opened.wait(2)
    assert request('nba') == first
    assert not api._BOOK_READS and len(local.calls) == 2
    local.release.set()
    drain()
    assert request('nba')[1]['books']['epick']['nba'] == 3
