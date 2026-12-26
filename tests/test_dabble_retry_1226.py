"""A missed Dabble recovery check must be visible even without a previous success."""
from pathlib import Path

import pytest

import book_providers as bp
import site_watch as sw


NOW = 1798321564.
RID = "app_dabble"


@pytest.fixture(autouse=True)
def worker(monkeypatch):
    bp.reset()
    monkeypatch.setattr(bp, "enabled", lambda pid: pid == "dabble")
    yield
    bp.reset()


def refuse(path, when, code=403, delay=None):
    calls = []

    def denied(url, **kw):
        calls.append(kw["tries"])
        raise bp.FetchError("private", code, delay)

    def tick(root):
        bp.poll_dabble(root, now=when, fetch=denied, clock=lambda: when)

    bp.poll_one("dabble", tick, path, now=when)
    assert calls == [1]
    return bp.state("dabble")["next_at"]


def check(now, up=99999):
    row = next(h for h in bp.health(now) if h["id"] == "dabble")
    return sw.read_apps([row], {}, now, up)[RID]


@pytest.mark.parametrize("code,delay", [(403, None), (429, 31001), (401, 24000)])
def test_persisted_refusal_does_not_mask_a_stalled_worker(tmp_path, code, delay):
    due = refuse(tmp_path, NOW, code, delay)
    assert due == NOW + (delay or 21600)
    bp.reset()
    bp._resume_dabble(tmp_path, due - 1)
    assert check(due - 1).level == "refused"
    assert check(due + 46 * 60).level == "look"
    state = sw.fresh_state()
    for offset in (0, sw.LOOK_S):
        now = due + 3 * sw.H + 1 + offset
        seen = check(now)
        assert seen.level == "wrong" and "overdue" in seen.note
        assert "private" not in seen.note and seen.age_s == now - due
        events = sw.update(state, {RID: seen}, now)
        assert events == ([("wrong", RID)] if offset else [])
    # No price, new attempt or earlier gate follows from observing a missed check.
    assert bp.state("dabble")["requests"] == 0 and not bp.offers("dabble", now=now)
    assert bp.state("dabble")["next_at"] == due
    later = refuse(tmp_path, now)
    assert later == now + 21600 and check(now + 1).level == "refused"


def test_valid_discovery_moves_the_deadline_to_the_first_scheduled_read(tmp_path):
    assert check(NOW).level == "look"
    due = refuse(tmp_path, NOW)
    good = (Path(__file__).parent / "fixtures/dabble/competitions_active.json").read_bytes()
    calls = []

    def allowed(url, **kw):
        calls.append(kw["tries"])
        return 200, good, "valid"

    bp.poll_dabble(tmp_path, now=due, fetch=allowed, clock=lambda: due)
    assert calls == [1] and not bp.state("dabble")["probe"]
    assert not bp.offers("dabble", now=due)
    assert "overdue" not in check(due + 1).note
    assert check(due + 3 * sw.H + 1).level == "look"
    assert check(due + 3 * sw.H + 181).level == "wrong"
