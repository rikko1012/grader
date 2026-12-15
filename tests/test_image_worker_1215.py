"""Offline suites drive image downloads explicitly. The server owns a single worker."""

import threading
from types import SimpleNamespace

import img_cache as cache


def test_images_in_offline_fixtures_do_not_launch_network_workers(monkeypatch):
    workers = []
    monkeypatch.setattr(cache, "_WARMER", [None])
    monkeypatch.setattr(cache, "_loop", lambda: workers.append(1))
    cache.start_warmer()
    if worker := cache._WARMER[0]:
        worker.join(2)
    assert workers == [] and cache._WARMER == [None]


def test_concurrent_first_picture_requests_create_one_worker(monkeypatch):
    pending = threading.Event()
    ready = threading.Event()
    release = threading.Event()
    attempted = threading.Event()
    created = []

    class SlowStart:
        def __init__(self, target, name, daemon):
            assert name == "img-warmer" and daemon and target is cache._loop
            created.append(self)
            if len(created) > 1:
                attempted.set()

        def start(self):
            pending.set()
            release.wait(4)
            ready.set()

        def is_alive(self):
            return ready.is_set()

    class ObservedLock:
        def __init__(self):
            self.lock = threading.Lock()

        def __enter__(self):
            if pending.is_set() and self.lock.locked():
                attempted.set()
            self.lock.acquire()

        def __exit__(self, *_):
            self.lock.release()

    monkeypatch.setattr(cache, "_LOCK", ObservedLock())
    monkeypatch.setattr(cache, "_WARMER", [None])
    monkeypatch.setattr(cache, "threading", SimpleNamespace(Thread=SlowStart))
    monkeypatch.setenv("SCOUT_IMG_WARM", "1")
    first = threading.Thread(target=cache.start_warmer)
    second = threading.Thread(target=cache.start_warmer)
    first.start()
    try:
        assert pending.wait(2)
        second.start()
        assert attempted.wait(2)
    finally:
        release.set()
        first.join(3)
        if second.ident:
            second.join(3)
    assert not first.is_alive() and not second.is_alive()
    assert len(created) == 1 and cache._WARMER == created
