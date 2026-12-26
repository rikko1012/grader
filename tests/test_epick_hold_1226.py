"""EPICK uses its existing web worker. No real network, service or credential."""
import json
from pathlib import Path

import pytest

import book_providers as bp
import epick_hold as hold


NOW = 1796839200.
GOOD = (Path(__file__).parent / "fixtures/dfs_more_1209/epick_board.json").read_bytes()


@pytest.fixture(autouse=True)
def active(monkeypatch):
    monkeypatch.setenv("SCOUT_BOOK_EPICK", "1")
    monkeypatch.setenv("SCOUT_DFS_EPICK", "1")
    bp.reset()
    yield
    bp.reset()


def read(*args, **kwargs):
    return 200, GOOD, "old-tag"


def gone(*args, **kwargs):
    raise bp.FetchError("HTTP 410", 410)


def blocked(*args, **kwargs):
    pytest.fail("no request permitted during a hold")


def health(now):
    return next(r for r in bp.health(now) if r["id"] == "epick")


def test_restart_during_hold_keeps_the_original_deadline_without_showing_prices(tmp_path):
    st = bp.poll_epick(tmp_path, now=NOW - 301, fetch=read)
    assert st["offers"]
    bp.poll_epick(tmp_path, now=NOW, fetch=gone)
    path = hold.path(tmp_path)
    assert path.parent.name == ".cache"
    before = path.read_bytes()
    assert len(before) <= 512 and set(json.loads(before)) == {"version", "source", "attempt", "retry"}
    assert b"old-tag" not in before and b"https" not in before
    due = NOW + hold.DAY
    for t in (NOW + 1, due - .001):
        bp.reset()
        st = bp.poll_epick(tmp_path, now=t, fetch=blocked)
        assert st["next_at"] == st["backoff_until"] == due
        assert st["requests"] == 0 and not st["offers"] and not st["extra_rows"]
        assert not st["etag"] and not st["parsed_at"]
        assert health(t)["withdrawn_retry_at"] == due
        assert not any(r["id"] == "epick" for r in bp.features() or ())
        assert path.read_bytes() == before
    calls = []

    def fresh(*args, **kwargs):
        calls.append(kwargs["etag"])
        return read()

    bp.poll_epick(tmp_path, now=due, fetch=fresh)
    assert calls == [None] and st["offers"] and not path.exists()
    assert not health(due).get("withdrawn")
    assert "epick" in {r["id"] for r in bp.features()}


@pytest.mark.parametrize("answer", [(304, b"", "bad"), (200, b"{}", "bad"),
                                     (200, b'{"markets":[]}', "bad"), (503, GOOD, "bad"), None])
def test_failed_recovery_keeps_board_withdrawn_and_does_not_poll_again(tmp_path, answer):
    bp.poll_epick(tmp_path, now=NOW, fetch=gone)
    bp.reset()

    def fetch(*args, **kwargs):
        if answer is None:
            raise ValueError("bad")
        return answer

    st = bp.poll_epick(tmp_path, now=NOW + hold.DAY, fetch=fetch)
    assert st["withdrawn"] and not st.get("etag") and not st["offers"]
    bp.reset()
    st = bp.poll_epick(tmp_path, now=NOW + hold.DAY + 301, fetch=blocked)
    assert st["withdrawn"] and st["next_at"] == NOW + 2 * hold.DAY


def test_expired_hold_uses_real_recheck_and_respects_longer_retry_after(tmp_path):
    def longer(*args, **kwargs):
        raise bp.FetchError("gone", 410, 3 * hold.DAY)

    bp.poll_epick(tmp_path, now=NOW, fetch=longer)
    bp.reset()
    bp.poll_epick(tmp_path, now=NOW + 2 * hold.DAY, fetch=blocked)
    bp.reset()
    st = bp.poll_epick(tmp_path, now=NOW + 3 * hold.DAY, fetch=lambda *a, **k:
                       (200, b'{"markets":[],"sportEvents":[]}', "empty"))
    assert st["requests"] == 1 and not st["offers"] and not st.get("withdrawn")
    assert not hold.path(tmp_path).exists()


@pytest.mark.parametrize("bad", [b"x" * 513, b"[]", b"{", b'{"version":null}', None])
def test_bad_or_changed_source_checkpoint_does_not_replay_or_redirect(tmp_path, bad):
    bp.poll_epick(tmp_path, now=NOW, fetch=gone)
    path = hold.path(tmp_path)
    if bad is None:
        doc = json.loads(path.read_bytes())
        doc["source"] = "different board"
        bad = json.dumps(doc).encode()
    path.write_bytes(bad)
    bp.reset()
    st = bp.poll_epick(tmp_path, now=NOW + 1, fetch=read)
    assert not st.get("withdrawn") and st["requests"] == 1 and st["offers"]


def test_failed_write_preserves_in_memory_hold(tmp_path, monkeypatch):
    def fail(*args):
        raise OSError("space")

    monkeypatch.setattr(hold.os, "replace", fail)
    st = bp.poll_epick(tmp_path, now=NOW, fetch=gone)
    assert st.get("resume_error") == "OSError" and not hold.path(tmp_path).exists()
    bp.poll_epick(tmp_path, now=NOW + 301, fetch=blocked)
    assert st["withdrawn"] and st["next_at"] >= NOW + hold.DAY
