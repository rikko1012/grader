"""audit-1215 #43: /api/sports/expansion/record on a cold cache - concurrent callers share one computation; only the
computing caller clears the busy flag; a failed computation is never cached. No network; test fixtures only."""
import threading
from concurrent.futures import ThreadPoolExecutor

from sports import expansion_settle as es
from sports.web import Request


def _req():
    return Request(path='/api/sports/expansion/record', query={'sport': 'tennis'}, role='member', member='m')


def _cold(monkeypatch):
    monkeypatch.setenv('SCOUT_TENNIS_ENABLED', '1')
    monkeypatch.setattr(es, '_RECORD', {})
    monkeypatch.setattr(es, '_RECORD_BUSY', set())


def test_43_cold_cache_callers_share_one_computation(monkeypatch):
    _cold(monkeypatch)
    calls, gate = [], threading.Event()

    def slow(sport):
        calls.append(sport)
        gate.wait(5)
        return {'bands': [], 'forecasts': 3}
    monkeypatch.setattr(es, 'record', slow)
    with ThreadPoolExecutor(max_workers=20) as ex:
        futs = [ex.submit(es.http_record, _req()) for _ in range(20)]
        while not calls:
            pass
        threading.Timer(0.3, gate.set).start()
        out = [f.result() for f in futs]
    assert calls == ['tennis']                                       # main: one full scan per cold caller
    assert all(code == 200 and body['forecasts'] == 3 for code, body in out)
    assert 'tennis' not in es._RECORD_BUSY


def test_43_a_failed_computation_releases_the_waiters_and_is_not_cached(monkeypatch):
    _cold(monkeypatch)
    calls, gate = [], threading.Event()

    def broken(sport):
        calls.append(sport)
        gate.wait(5)
        raise RuntimeError('store busy')
    monkeypatch.setattr(es, 'record', broken)

    def call():
        try:
            return es.http_record(_req())
        except RuntimeError:
            return 'raised', None
    with ThreadPoolExecutor(max_workers=5) as ex:
        futs = [ex.submit(call) for _ in range(5)]
        while not calls:
            pass
        threading.Timer(0.2, gate.set).start()
        out = [f.result()[0] for f in futs]
    assert calls == ['tennis'] and sorted(map(str, out)) == ['503'] * 4 + ['raised']
    assert es._RECORD == {} and 'tennis' not in es._RECORD_BUSY
    monkeypatch.setattr(es, 'record', lambda sport: {'bands': [], 'forecasts': 1})
    assert es.http_record(_req()) == (200, {'sport': 'tennis', 'bands': [], 'forecasts': 1})   # computed again
