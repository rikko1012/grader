"""Honor exactly the observed 410, including the truncated last second."""
from datetime import datetime, timezone

import pytest

import book_providers as bp
import epick_hold as hold


SEEN = datetime(2026, 12, 26, 9, 50, 50, 270314, tzinfo=timezone.utc).timestamp()
RELEASE = datetime(2026, 12, 27, 9, 49, 59, tzinfo=timezone.utc).timestamp()


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setenv("SCOUT_BOOK_EPICK", "1")
    monkeypatch.setenv("SCOUT_DFS_EPICK", "1")
    bp.reset()
    yield
    bp.reset()


def board(*args, **kwargs):
    return 200, b'{"markets":[],"sportEvents":[]}', "ok"


def denied(*args, **kwargs):
    pytest.fail("request during verified withdrawal")


@pytest.mark.parametrize("now", [SEEN, SEEN + 1, RELEASE - 1, RELEASE - .001])
def test_handoff_preserves_the_fixed_deadline_without_a_fake_attempt(tmp_path, now):
    st = bp.poll_epick(tmp_path, now=now, fetch=denied)
    assert st["withdrawn"] and st["next_at"] == st["backoff_until"] == RELEASE
    assert not st["requests"] and st["attempt_at"] is st["at"] is st["last_status"] is None
    assert not hold.path(tmp_path).exists()
    assert not any(p["id"] == "epick" for p in bp.features() or ())
    bp.poll_epick(tmp_path, now=RELEASE, fetch=board)
    assert st["requests"] == 1 and not st.get("withdrawn") and st["at"] == RELEASE


@pytest.mark.parametrize("now", [SEEN - .001, RELEASE, RELEASE + 5])
def test_window_is_not_replayed_outside_the_verified_hold(tmp_path, now):
    st = bp.poll_epick(tmp_path, now=now, fetch=board)
    assert st["requests"] == 1 and not st.get("withdrawn")


def test_migration_only_matches_the_configured_board(tmp_path, monkeypatch):
    monkeypatch.setitem(bp.providers()["epick"]["feed"], "board_url", "https://different.invalid/board")
    st = bp.poll_epick(tmp_path, now=SEEN + 1, fetch=board)
    assert st["requests"] == 1 and not st.get("withdrawn")


def test_newer_durable_timing_is_never_shortened(tmp_path):
    feed = bp.providers()["epick"]["feed"]
    prior = bp.state("epick")
    attempt = SEEN + 1
    hold.failed(tmp_path, prior, feed, attempt, bp.FetchError("HTTP 410", 410, 2 * hold.DAY))
    before = hold.path(tmp_path).read_bytes()
    bp.reset()
    st = bp.poll_epick(tmp_path, now=SEEN + 2, fetch=denied)
    assert st["attempt_at"] == attempt and st["next_at"] == attempt + 2 * hold.DAY
    bp.poll_epick(tmp_path, now=RELEASE, fetch=denied)
    assert hold.path(tmp_path).read_bytes() == before
