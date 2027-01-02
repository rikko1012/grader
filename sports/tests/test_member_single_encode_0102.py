"""Concurrent member reads must share only still-valid bytes, independently per sport."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from sports import web
from sports.new_sports import member as m, player_images, current_quotes


@pytest.fixture()
def boards(monkeypatch, tmp_path):
    docs = {s: {"sport": s, "built_at": "2027-01-02T14:05:07+00:00", "rows": []}
            for s in ("nhl", "cbb")}
    env = {m.switch_name(s): "1" for s in docs}
    monkeypatch.setattr(m, "_BOARD", {})
    monkeypatch.setattr(player_images, "for_board", lambda *a, **kw: {})
    looks = []
    def current(root, sport, env, now):
        looks.append((sport, now))
        return docs[sport]
    monkeypatch.setattr(current_quotes, "current", current)
    def read(sport="nhl", now=None):
        return m.board(tmp_path, sport, env, now)
    return docs, env, looks, read


@pytest.mark.parametrize("change", ["same", "replaced", "withdrawn", "disabled"])
def test_one_encoder_per_sport_and_waiters_recheck(boards, change, monkeypatch):
    docs, env, looks, read = boards
    real = m.regate
    entered, waiting, release = Event(), Event(), Event()
    encodes = []
    def encode(doc, env):
        encodes.append(doc["sport"])
        if len(encodes) == 1:
            entered.set()
            assert release.wait(8)
        return real(doc, env)
    monkeypatch.setattr(m, "regate", encode)
    monkeypatch.setattr(web, "REQUEST_BUDGET_S", 6)
    lock = m._BOARD_LOCKS["nhl"]
    class WatchingLock:
        def acquire(self, **kw):
            if "timeout" in kw:
                waiting.set()
            return lock.acquire(**kw)
        def release(self):
            lock.release()
    monkeypatch.setitem(m._BOARD_LOCKS, "nhl", WatchingLock())
    with ThreadPoolExecutor(max_workers=3) as pool:
        first = pool.submit(read)
        try:
            assert entered.wait(3)
            second = pool.submit(read)
            assert waiting.wait(3)
            assert not second.done()
            assert pool.submit(read, "cbb").result(timeout=3)[0] == 200
            assert looks == [("nhl", None), ("cbb", None)]
            if change == "replaced":
                docs["nhl"] = dict(docs["nhl"], generation=2)
            if change == "withdrawn":
                docs["nhl"] = None
            if change == "disabled":
                env[m.switch_name("nhl")] = "0"
        finally:
            release.set()
        first_status, original = first.result(timeout=3)
        status, answer = second.result(timeout=3)
    assert first_status == 200
    assert encodes.count("nhl") == (2 if change == "replaced" else 1)
    assert looks.count(("nhl", None)) == (1 if change == "disabled" else 2)
    if change == "same":
        assert status == 200 and answer is original
    elif change == "replaced":
        assert status == 200 and json.loads(answer)["generation"] == 2
        assert read()[1] is answer
    elif change == "withdrawn":
        assert status == 503 and answer == {"error": "board_unavailable"}
    else:
        assert status == 404


def test_wait_bounded_and_unexpected_failure_releases_lock(boards, monkeypatch):
    docs, env, looks, read = boards
    monkeypatch.setattr(web, "REQUEST_BUDGET_S", 0)
    with m._BOARD_LOCKS["nhl"], pytest.raises(web.Busy):
        read()
    assert not looks
    def fail(*args):
        raise ValueError("test")
    with monkeypatch.context() as patch:
        patch.setattr(m, "regate", fail)
        with pytest.raises(ValueError):
            read()
    assert read()[0] == 200
    assert read("invalid")[0] == 404
