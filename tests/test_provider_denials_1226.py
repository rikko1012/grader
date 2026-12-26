"""Defensive provider cooldowns. Only in-memory errors and repository fixtures."""
import urllib.error

import pytest

import book_providers as bp
import epick_hold
import site_watch as sw
from tests.test_pickem_extra_1221 import Recorded, clean, tick  # noqa: F401
from tests.test_pickem_readers import Fake, NOW


@pytest.mark.parametrize("code", [401, 403, 451])
@pytest.mark.parametrize("stage", ["competition", "list", "details", "extra"])
def test_dabble_denial_stops_entire_provider_including_after_restart(tmp_path, stage, code):
    sample = Recorded() if stage == "extra" else Fake()
    stopped = []

    def fetch(url, **kw):
        if stopped:
            pytest.fail("provider asked again after denial")
        phase = ("competition" if url.endswith("/competitions/active/") else
                 "list" if url.endswith("/sport-fixtures") else
                 "extra" if stage == "extra" and sample.event[0] in url else "details")
        if phase == stage:
            stopped.append(phase)
            raise bp.FetchError("HTTP " + str(code), code)
        return sample(url, **kw)

    st = tick(tmp_path, NOW, fetch)
    assert stopped == [stage] and st["last_status"] == code
    assert st["next_at"] == st["backoff_until"] == NOW + 6 * sw.H
    assert st["failures"] == 1 and st["probe"]
    if stage != "extra":
        assert st["at"] is None
    bp.reset()
    now = NOW + 6 * sw.H - 1
    resumed = tick(tmp_path, now, fetch)
    assert not resumed["requests"] and resumed["last_status"] == code
    row = next(h for h in bp.health(now) if h["id"] == "dabble")
    assert row["state"] == "refused"
    notice = sw.read_apps([row], {}, now, 99999)["app_dabble"]
    assert notice.level == "refused" and f"HTTP {code}" in notice.note


@pytest.mark.parametrize("pause", [None, 2 * epick_hold.DAY])
def test_epick_withdrawal_waits_from_time_response_arrives(tmp_path, pause):
    clock = [NOW]

    def gone(*args, **kw):
        clock[0] += 19
        raise bp.FetchError("HTTP 410", 410, pause)

    st = bp.poll_epick(tmp_path, fetch=gone, clock=lambda: clock[0])
    deadline = NOW + 19 + (pause or epick_hold.DAY)
    assert st["withdrawn"] and st["attempt_at"] == NOW
    assert st["next_at"] == st["backoff_until"] == deadline
    bp.reset()
    st = bp.poll_epick(tmp_path, now=deadline - 1, fetch=lambda *a, **k: pytest.fail("early retry"))
    assert st["withdrawn"] and not st["requests"] and st["attempt_at"] == NOW


def test_epick_retry_after_cannot_be_crossed_by_http_retry_or_short_cap(tmp_path):
    calls = []
    pause = 2 * epick_hold.DAY

    def unavailable(request, **kw):
        calls.append(1)
        raise urllib.error.HTTPError(request.full_url, 503, "unavailable", {"Retry-After": str(pause)}, None)

    def fetch(url, **kw):
        return bp.http_get(url, opener=unavailable, sleep=lambda s: None, **kw)

    st = bp.poll_epick(tmp_path, now=NOW, fetch=fetch)
    assert calls == [1] and st["last_status"] == 503
    assert st["next_at"] == st["backoff_until"] == NOW + pause
    assert not st.get("withdrawn") and not st["offers"]
