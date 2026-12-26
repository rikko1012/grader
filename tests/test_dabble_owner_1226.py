"""The private owner views distinguish a real Dabble hold from an empty slate."""
from datetime import datetime, timezone

import pytest

import admin_coverage
import site_watch as watch


def stamp(clock):
    return datetime.fromisoformat("2026-12-26T" + clock).replace(tzinfo=timezone.utc).timestamp()


NOW = stamp("20:04:16")
UNTIL = stamp("21:46:03")


def read(**overrides):
    source = dict(id="dabble", enabled=True, state="refused", last_status=403, failures=14,
                  last_ok=None, offers=0, requests=0, read_phase="competitions", backoff_until=UNTIL)
    source.update(overrides)
    return watch.read_apps([source], {}, NOW, 10000)["app_dabble"]


def page(phase, state="refused"):
    row = dict(group="Extra books", source="Dabble", state=state, read_phase=phase, count=0,
               detail="HTTP 403", backoff_until="2026-12-26T21:46:03+00:00")
    return admin_coverage.page(dict(rows=[row], summary={}, at="2026-12-26T20:04:16+00:00"))


def test_restored_403_explains_stage_and_exact_gate():
    seen = read()
    assert seen.level == "refused" and seen.age_s is None
    assert "competitions" in seen.note and "HTTP 403" in seen.note
    assert "2026-12-26 21:46:03 UTC" in seen.note
    assert "Stopped at competitions" in page("competitions")


@pytest.mark.parametrize("phase", ["https://bad.invalid/raw", "fixture list nfl/secret", None, {}, []])
def test_unknown_phases_and_source_text_never_reach_notice(phase):
    seen = read(read_phase=phase, refusal={"text":"private"}, last_error="private")
    assert seen.level == "refused" and "HTTP 403" in seen.note
    assert all(t not in seen.note for t in ("private", "invalid", "secret"))
    assert "Stopped at" not in page(phase)


def test_rate_limit_expiration_and_recovery():
    seen = read(state="backoff", last_status=429, read_phase="fixture list nfl")
    assert seen.level == "refused" and "rate limited" in seen.note and "fixture list nfl" in seen.note
    assert "Next check" not in read(backoff_until=NOW).note
    assert read(state="backoff", last_status=503).level == "look"
    assert read(enabled=False).level == "off"
    recovered = read(state="ok", last_ok=NOW)
    assert recovered.level == "good" and not recovered.note
    assert "Stopped at" not in page("competitions", "ok")
