"""Offline checks for web-only background reservations."""
from concurrent.futures import ThreadPoolExecutor

import pytest

import membudget as budget


@pytest.fixture
def memory(monkeypatch):
    m = {"container_limit_mb": 4295, "container_mb": 4250, "container_anon_mb": 3100,
         "container_detail_mb": {"inactive_file": 999}}
    monkeypatch.setenv("SCOUT_ANON_ADMISSION", "1")
    monkeypatch.setattr(budget, "process_memory", lambda: m)
    return m


def test_optional_room_uses_process_memory_and_shared_pages(memory):
    assert budget.optional_room()
    memory["container_detail_mb"]["shmem"] = 330
    assert not budget.optional_room()
    assert budget.optional_room(349)
    memory.clear()
    assert budget.optional_room()
    with budget.optional_turn() as admitted:
        assert admitted


def test_reserve_once_per_thread_recheck_after_wait_and_return_on_raise(memory):
    with ThreadPoolExecutor(max_workers=1) as pool:
        with pytest.raises(RuntimeError, match="failed task"):
            with budget.optional_turn() as admitted:
                assert admitted and budget.optional_room()
                assert pool.submit(budget.optional_room).result(timeout=3) is False
                with budget.optional_turn() as nested:
                    assert nested
                memory["container_anon_mb"] = 3600
                assert not budget.optional_room()
                with budget.optional_turn() as nested:
                    assert not nested
                memory["container_anon_mb"] = 3100
                assert not pool.submit(budget.optional_room).result(timeout=3)
                raise RuntimeError("failed task")
        assert pool.submit(budget.optional_room).result(timeout=3)


def test_other_thread_never_admits_the_same_spare_memory_twice(memory):
    def enter(size):
        with budget.optional_turn(size) as ok:
            return ok
    with ThreadPoolExecutor(max_workers=1) as pool, budget.optional_turn(200) as ok:
        assert ok
        with budget.optional_turn(400) as more:
            assert more and not pool.submit(enter, 300).result(timeout=3)
        assert pool.submit(enter, 300).result(timeout=3)
        assert not pool.submit(enter, 500).result(timeout=3)
        assert pool.submit(enter, 300).result(timeout=3)
