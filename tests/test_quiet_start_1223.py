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
    at = {"v": datetime.now(timezone.utc) - timedelta(minutes=5)}
    monkeypatch.setattr(ops_freshness, "learning_last_cycle_at", lambda p: at["v"] and at["v"].isoformat())
    assert learning.START_DELAY_S == 1800 and 1490 < server.learning_first_delay_s() <= 1500       # 30 minutes after that cycle, not the start
    at["v"] -= timedelta(minutes=20)
    assert 290 < server.learning_first_delay_s() <= 300
    at["v"] -= timedelta(hours=2)
    assert server.learning_first_delay_s() == 240              # several starts in a row never keep the live tables from being renewed
    at["v"] = None
    assert server.learning_first_delay_s() == 240
    at["v"] = datetime.now(timezone.utc) + timedelta(days=9)   # a clock that was wrong: never longer than one delay
    assert server.learning_first_delay_s() == 1800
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


def test_a_cycle_that_fails_never_ends_the_learning_thread(monkeypatch, capsys):
    import learning
    slept, answers = [], iter([KeyError("state"), KeyError("state"), True])

    class Stop(BaseException):
        pass

    def once():
        got = next(answers)
        if isinstance(got, Exception):
            raise got
        return got

    def sleep(s):
        slept.append(s)
        if len(slept) == 4:
            raise Stop
    monkeypatch.setattr(learning, "STATE", {})
    monkeypatch.setattr(server, "learning_first_delay_s", lambda: 1)
    monkeypatch.setattr(server, "learning_cycle_once", once)
    monkeypatch.setattr(server.time, "sleep", sleep)
    monkeypatch.delenv("LEARNING", raising=False)
    with pytest.raises(Stop):
        server.learning_forever()
    assert slept == [1, server.LEARNING_RETRY_S, server.LEARNING_RETRY_S, learning.CYCLE_S]
    assert learning.STATE["last_error"] == "KeyError: 'state'" and capsys.readouterr().err.count("KeyError: 'state'") == 1


def test_a_turn_that_cannot_be_given_back_does_not_block_the_next_cycle(monkeypatch):
    import membudget

    class Bad:
        outcome = None

        def release(self):
            raise ValueError("x")
    monkeypatch.setattr(membudget, "process_memory", lambda: {"container_limit_mb": 4295.0, "container_mb": 4200.0, "container_anon_mb": 4000.0})
    monkeypatch.setattr(membudget, "take_turn", lambda *a, **k: Bad())
    with pytest.raises(ValueError):
        server.learning_cycle_once()
    assert not server._LEARNING_SPAWN.locked()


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


def test_the_veto_table_waits_its_turn_and_its_own_file_stays_as_it_was(monkeypatch):
    """The CS2 comparison on the cards only shows results of one exact version, made from the text of veto_serve.py."""
    import cs2_member_positions
    import membudget
    from forecast_feedback import cs2_veto_marginals
    assert cs2_veto_marginals.version("positions-1") == cs2_member_positions.MODEL
    states = []
    build = server.veto_build_in_turn(lambda cutoff=None: states.append(membudget.jobs()["veto-table"]["state"]) or {"cutoff": cutoff})
    assert build("2026-12-23") == {"cutoff": "2026-12-23"} and states == ["running"]
    assert membudget.jobs()["veto-table"]["state"] == "idle" and server.veto_build_in_turn(build) is build
    monkeypatch.setattr(server, "VETO_WAIT_S", 0)
    monkeypatch.setattr(membudget, "process_memory", lambda: {"container_limit_mb": 4295.0, "container_mb": 4200.0, "container_anon_mb": 4000.0})
    other = membudget.take_turn("learning", 500) or membudget.Turn("learning", "free")
    with pytest.raises(RuntimeError, match="no room"):
        build()
    other.release()
    assert states == ["running"]
