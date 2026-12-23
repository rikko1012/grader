"""Dec 23, 2026: after a start the helper jobs come one after another, each with a longest wait; nothing a member waits for is later."""
import types
from datetime import datetime, timedelta, timezone

import pytest

import server


@pytest.fixture
def up(monkeypatch):
    now = {"s": 0.0}
    monkeypatch.setattr(server, "_STARTED_AT", 1000.0)
    monkeypatch.setattr(server, "time", types.SimpleNamespace(time=lambda: 1000.0 + now["s"], sleep=lambda s: now.__setitem__("s", now["s"] + s)))
    monkeypatch.setattr(server, "WARM_START", {"finished": False})
    return now


def test_a_step_waits_for_the_warm_up_and_the_step_before_it_but_not_for_ever(up, monkeypatch):
    before = {"done": False}
    ready = server.after_start(lambda: before["done"], 600)
    assert not ready()
    server.WARM_START["finished"] = True
    assert not ready()
    before["done"] = True
    assert ready()
    before["done"] = False
    up["s"] = 600
    assert ready()
    up["s"] = 0
    assert not server.after_start(lambda: 1 / 0, 600)()
    monkeypatch.setenv("SCOUT_QUIET_START", "0")
    assert ready()


def test_the_research_index_comes_after_the_role_averages(up, monkeypatch):
    import research_index
    import role_context
    ran = []
    monkeypatch.setattr(research_index, "run", lambda srv: ran.append(up["s"]))
    cache = {}
    monkeypatch.setattr(role_context, "_CACHE", cache)

    def sleep(s):
        up["s"] += s
        if up["s"] <= 50 and up["s"] % 10 == 0:
            cache[up["s"]] = 1                            # one more sport every ten seconds, the last at 50 s
    server.research_index_start(None, sleep=sleep)
    assert 65 <= ran[0] <= 75
    cache.clear()
    up["s"] = 1000
    server.research_index_start(None, sleep=lambda s: up.__setitem__("s", up["s"] + s))
    assert ran[1] == 1180                                 # nothing came: three minutes at the latest
    monkeypatch.setenv("SCOUT_QUIET_START", "0")
    server.research_index_start(None, sleep=lambda s: pytest.fail("waited"))


def test_the_first_learning_cycle(monkeypatch):
    import learning
    import ops_freshness
    at = {"v": datetime.now(timezone.utc) - timedelta(minutes=20)}
    monkeypatch.setattr(ops_freshness, "learning_last_cycle_at", lambda p: at["v"] and at["v"].isoformat())
    assert server.learning_first_delay_s() == learning.START_DELAY_S == 1800
    at["v"] -= timedelta(hours=2)
    assert server.learning_first_delay_s() == 600              # several starts in a row never keep the live tables from being renewed
    at["v"] = None
    assert server.learning_first_delay_s() == 600
    monkeypatch.setenv("SCOUT_QUIET_START", "0")
    assert server.learning_first_delay_s() == 240


def test_a_cycle_that_waits_is_asked_again_soon_not_a_cycle_later(monkeypatch):
    import learning
    slept, answers = [], iter([False, False, True])

    class Stop(BaseException):
        pass

    def sleep(s):
        slept.append(s)
        if len(slept) == 4:
            raise Stop
    monkeypatch.setattr(server, "learning_first_delay_s", lambda: 1)
    monkeypatch.setattr(server, "learning_cycle_once", lambda: next(answers))
    monkeypatch.setattr(server.time, "sleep", sleep)
    monkeypatch.delenv("LEARNING", raising=False)
    with pytest.raises(Stop):
        server.learning_forever()
    assert slept == [1, server.LEARNING_RETRY_S, server.LEARNING_RETRY_S, learning.CYCLE_S]


def test_the_admin_page_shows_the_helper_jobs():
    import membudget
    turn = membudget.take_turn("learning", 500)
    assert membudget.take_turn("dota-pass", 350, urgent=True) is None
    doc = server.memprof("jobs")
    assert doc["one_at_a_time"] and doc["jobs"]["learning"]["state"] == "running" and doc["jobs"]["dota-pass"]["reason"] == "learning"
    assert server._memory_report()["jobs"].keys() == {"learning", "dota-pass"}
    turn.release()


def test_the_start_uses_them():
    from pathlib import Path
    src = Path(server.__file__).read_text(encoding="utf-8")
    assert "target=research_index_start" in src and '__import__("research_index")._STATUS) >= 6, 600)' in src
    assert '__import__("potd").STATUS["passes"], 900)' in src
