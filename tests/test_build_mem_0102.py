"""The recorder of a page build's real memory (build_mem.py): measures, never decides."""
import pytest

import background_turn
import build_mem


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.delenv("SCOUT_BUILD_MEM_0102", raising=False)
    monkeypatch.setattr(build_mem, "_ROWS", {})
    monkeypatch.setattr(build_mem, "_RUNNING", {})
    monkeypatch.setattr(build_mem, "_GROUP", None)
    monkeypatch.setattr(build_mem, "_GROUPS", {})
    monkeypatch.setattr(build_mem, "_THREAD", object())          # no sampler: the tests look by hand


def test_a_build_alone_is_measured_at_its_peak(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(build_mem, "rss_mb", lambda: now[0])
    t = build_mem.start("boards", 440)
    now[0] = 1300.0
    build_mem._look()
    now[0] = 1100.0
    build_mem.end(t)
    assert build_mem.report() == {"boards 440": {"builds": 1, "shared": 0, "measured": 1, "median_mb": 300, "p95_mb": 300, "max_mb": 300}}


def test_builds_that_overlap_are_counted_but_not_measured(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(build_mem, "rss_mb", lambda: now[0])
    a, b = build_mem.start("edge", 650), build_mem.start("boards", 440)
    now[0] = 1480.0
    build_mem._look()
    now[0] = 1200.0
    build_mem.end(a)
    build_mem.end(b)
    got = build_mem.report()
    assert got.pop("together") == {"2": {"groups": 1, "median_mb": 480, "p95_mb": 480, "max_mb": 480, "set_aside_at_max_mb": 1090}}
    assert got == {"boards 440": {"builds": 1, "shared": 1, "measured": 0}, "edge 650": {"builds": 1, "shared": 1, "measured": 0}}
    assert build_mem._GROUP is None


def test_a_later_build_starts_a_new_group(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(build_mem, "rss_mb", lambda: now[0])
    for rise in (100, 300):
        a, b = build_mem.start("boards", 440), build_mem.start("boards", 440)
        now[0] += rise
        build_mem.end(b)
        build_mem.end(a)
    assert build_mem.report()["together"] == {"2": {"groups": 2, "median_mb": 300, "p95_mb": 300, "max_mb": 300, "set_aside_at_max_mb": 880}}


def test_off_or_unknown_measures_nothing(monkeypatch):
    monkeypatch.setattr(build_mem, "rss_mb", lambda: None)
    assert build_mem.start("boards", 440) is None
    monkeypatch.setattr(build_mem, "rss_mb", lambda: 1000.0)
    monkeypatch.setenv("SCOUT_BUILD_MEM_0102", "0")
    assert build_mem.start("boards", 440) is None
    build_mem.end(None)
    assert build_mem.report() == {}


def test_a_failed_build_ends_its_measurement_and_the_report_shows_it(monkeypatch):
    monkeypatch.setattr(build_mem, "rss_mb", lambda: 1000.0)
    monkeypatch.setattr(background_turn, "pressure_on", lambda: True)
    with pytest.raises(RuntimeError):
        with background_turn.allocation(210, kind="prices") as ok:
            assert ok and len(build_mem._RUNNING) == 1
            raise RuntimeError("build")
    assert not build_mem._RUNNING and background_turn.report()["measured"]["prices 210"]["builds"] == 1


def test_a_label_outside_the_fixed_list_is_never_kept(monkeypatch):
    monkeypatch.setattr(build_mem, "rss_mb", lambda: 1000.0)
    monkeypatch.setattr(background_turn, "pressure_on", lambda: True)
    with background_turn.allocation(210, kind="private"):
        pass
    assert list(background_turn.report()["measured"]) == ["other 210"]
