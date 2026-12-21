"""A daily map with no remaining training results must stop serving, without guessing on a failed read."""
from datetime import datetime, timedelta, timezone

import pytest

from gradecore import autotune as at

NOW = datetime(2026, 12, 21, 15, tzinfo=timezone.utc)
LATER = NOW + timedelta(days=at.WINDOW_DAYS + 2)


@pytest.fixture(autouse=True)
def _local(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTO_TUNE_DIR", str(tmp_path))
    monkeypatch.setenv("AUTO_TUNE", "1")
    for sport in ("cbb", "soccer", "tennis"):
        monkeypatch.setenv(f"AUTO_TUNE_{sport.upper()}", "1")
    at.reset_cache()
    yield
    at.reset_cache()


def sample(when=NOW):
    return dict(key="points|full_game", side="over", p=.60, y=0, ev="e1",
                t=(when - timedelta(days=3)).isoformat(), known=when.isoformat())


def test_daily_expires_the_last_settled_market_and_next_fit_has_no_stale_parent(tmp_path):
    first = at.daily("cbb", [sample()], now=NOW)["live"]
    assert at.side_chance("cbb", "points|full_game", "over", .60) < .60
    last = at.daily("cbb", [sample()], now=LATER)
    assert last["rows"] == 0 and last["event"] == "expire" and last["live"] is None
    assert at._pointer(tmp_path) == {"cbb": None}
    assert at.tag(at.live("cbb")) is None and at.side_chance("cbb", "points|full_game", "over", .60) is None
    assert at.read_version(tmp_path, first)  # keep the immutable original
    assert not at.daily("cbb", [sample()], now=LATER)["ran"]
    fresh = at.daily("cbb", [sample(LATER)], now=LATER + timedelta(days=1))
    assert fresh["event"] == "fit" and fresh["prev"] is None


def test_inclusive_known_boundary_and_complete_prefiltered_read():
    boundary = at._day_end(at.game_day(NOW)) - timedelta(days=1)
    first = at.daily("cbb", [sample(boundary)], now=NOW)["live"]
    exact = NOW + timedelta(days=at.WINDOW_DAYS - 1)
    assert at.daily("cbb", [sample(boundary)], now=exact)["rows"] == 1
    assert at.live("cbb")["name"] == first
    res = at.daily("cbb", [], now=LATER, read_complete=True, dropped={"archive_mismatch": 0})
    assert res["event"] == "expire" and at.live("cbb") is None


@pytest.mark.parametrize("rows,opts", [
    (None, {}), ([], {}), ([], {"read_complete": False}),
    ([sample()], {"dropped": {"archive_unreadable": 1}}),
    ([sample()], {"read_complete": False}),
    ([sample(LATER)], {"read_complete": False}),
    ([sample(), dict(sample(), ev=None)], {}),
    ([sample(), sample(LATER + timedelta(days=3))], {}),
    ([sample(NOW - timedelta(days=2))], {}),
])
def test_missing_partial_or_rejected_load_cannot_retire_a_mapping(rows, opts):
    first = at.daily("cbb", [sample()], now=NOW)["live"]
    assert at.daily("cbb", rows, now=LATER, **opts)["live"] == first
    assert at.live("cbb")["name"] == first


def test_local_null_beats_remote_only_for_that_sport_and_remote_blips_keep_last_good(tmp_path):
    first = at.daily("soccer", [sample()], now=NOW)["live"]
    other = tmp_path / "other"
    at.daily("tennis", [sample()], now=NOW, d=other)
    remote = {**at.served_blocks(["soccer"]), **at.served_blocks(["tennis"], other)}
    at.write_remote(remote)
    assert at.live("soccer")["name"] == first and at.live("tennis")
    at._set_pointer(tmp_path, "soccer", None, NOW)  # explicit rollback
    at.reset_cache()
    assert at.live("soccer") is None and at.live("tennis")
    answer = {"sports": {}, "on": ["soccer", "tennis"], "pointers": {}}
    assert at.merge_remote(answer) == remote
    answer["pointers"]["soccer"] = None
    answer["sports"]["soccer"] = remote["soccer"]  # stale block raced the null pointer
    assert set(at.merge_remote(answer)) == {"tennis"}


def test_second_pointer_read_failure_cannot_replace_another_sport(monkeypatch, tmp_path):
    at.daily("cbb", [sample()], now=NOW)
    at.daily("tennis", [sample()], now=NOW)
    before = at._pointer(tmp_path)
    reads = iter([before, {}])
    with monkeypatch.context() as m:
        m.setattr(at, "_pointer", lambda d: next(reads))
        assert at.daily("cbb", [sample()], now=LATER)["event"] == "error"
    assert at._pointer(tmp_path) == before


def test_missing_receipts_are_not_evidence_of_retirement_inside_the_window():
    first = at.daily("cbb", [sample()], now=NOW)["live"]
    res = at.daily("cbb", [], now=NOW + timedelta(days=2), read_complete=True)
    assert res["event"] == "skip" and at.live("cbb")["name"] == first
