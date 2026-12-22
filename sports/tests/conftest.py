import os
os.environ.setdefault("SCOUT_UI_V3", "0")   # pin the classic esports pages in tests (live default is v3 ON since Nov 20)
import json
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture(autouse=True)
def private_sports_data(monkeypatch, tmp_path):
    """Every test gets its own empty sports data folder (cache, forecast log, lines archive) and no network at all."""
    # feeds-noblock-1221: the shared feed gate runs at its live default (ON); its store is private to each test
    import feedgate
    monkeypatch.setenv("FEEDGATE_DB", str(tmp_path / "feedgate-request-holds.db"))
    monkeypatch.setattr(feedgate, "_GATES", {})
    for k in ("FEEDGATE", "FEEDGATE_SHARE"):          # a workstation's saved rollback never leaks in: tests run the live default
        monkeypatch.delenv(k, raising=False)
    from sports import cache, config, net
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "CACHE_DB", tmp_path / "cache.db")
    monkeypatch.setattr(config, "FORECAST_DB", tmp_path / "sports.db")
    monkeypatch.setattr(config, "LINES_ARCHIVE", tmp_path / "lines.jsonl")
    monkeypatch.setattr(config, "OUT_DIR", tmp_path / "output")
    monkeypatch.setattr(cache, "_local", threading.local())
    monkeypatch.delenv("ODDS_API_KEY", raising=False)
    monkeypatch.delenv("SPORTS_ODDSAPI", raising=False)
    monkeypatch.setenv("SPORTS_SEL1", "0")                # sel-1 (live default ON) is turned on by its own tests
    monkeypatch.setenv("SPORTS_CONTEXT_INLINE", "1")      # snapshot builds compute player context in-process
    monkeypatch.setenv("SPORTS_MEMORY_MB", "512")         # the Starter plan unless a test sets another (never the CI box)
    for k in ("SPORTS_CHILD_BUDGET_MB", "SPORTS_MAX_HEAVY", "SPORTS_HEAVY_SLOTS"):
        monkeypatch.delenv(k, raising=False)              # a workstation's / Render's saved values never leak in
    for k in ("ODDSPAPI_API_KEY", "odds_papi_api", "SPORTS_ODDSPAPI", "SPORTS_ODDSPAPI_MONTHLY_REQUESTS",
              "SPORTS_ODDSPAPI_CS2_FLOOR"):
        monkeypatch.delenv(k, raising=False)
    # containment (REGISTER A9a): tests run on the legacy rule (VG_CONTAIN_LEAN + failed gate = NBA letters shown,
    # NFL contained) unless they write a state; the committed seed (both contained) is checked in test_containment
    from sports import containment
    monkeypatch.setattr(containment, "DEFAULT_PATH", tmp_path / "no_containment_seed.json")
    # ct-1b (owner release of NBA + NFL, 2026-11-08): the verdict machinery below it is still live for any league not
    # released, so tests exercise it with no release unless they opt in (sports/tests/test_containment_ct1b.py checks
    # the shipped OWNER_RELEASE and every member surface with the release on)
    monkeypatch.setattr(containment, "OWNER_RELEASE", {})
    containment.reset_cache()
    # pc-1 printed-chance calibration (REGISTER A10): tests see the raw / cal-mi chance unless they write parameters
    # (sports/tests/test_chance_cal.py checks the committed artifact and the default-on wiring)
    from sports.model import chance_cal
    monkeypatch.setattr(chance_cal, "DEFAULT_PATH", tmp_path / "no_chance_cal.json")
    monkeypatch.delenv("SPORTS_CHANCE_CAL", raising=False)
    chance_cal.reset_cache()
    monkeypatch.delenv("SPORTS_SETTLE_ENTERED_PP", raising=False)   # settlement platform-rule switch default off (= main)
    # unpark-2 (owner 2026-12-20 "no more shadow tests"): these switches are LIVE (default ON) in production. Tests keep
    # the pre-flip behaviour unless they opt in, so fixtures and goldens written before the flip still describe what
    # they test; each switch's own default-ON + rollback test is in sports/tests/test_unpark2_defaults.py.
    for k in ("SPORTS_SETTLE_CURRENT_REVISION", "SPORTS_FIX_PRIOR_GAMES", "SPORTS_FIX_PROJ_MEAN", "SPORTS_FIX_POS_ORDER",
              "SPORTS_FIX_CRAWL_RETRY", "SPORTS_NFL_SNAPS_KEEP", "SPORTS_ATTACH_IDENTITY", "SPORTS_POOL_BOARD_MODEL",
              "SPORTS_AUDIT1215_INPUTS_HEAL"):
        monkeypatch.setenv(k, "0")
    monkeypatch.setenv("SPORTS_RESEARCH_RECORDERS", "1")  # storage-diet-1221: live default OFF, checked in its own test
    for k in ("NBA_MVLEAN1_FROM", "SPORTS_MARKS_RETAIN"):
        monkeypatch.delenv(k, raising=False)              # mr-1 retention (default ON) is exercised as live
    for k in ("SPORTS_CONTAIN_NBA", "SPORTS_CONTAIN_NFL", "SPORTS_CAL_AUTOFIT", "SPORTS_GRADECHECK_DAILY",
              "SPORTS_DAILY_AFTER_UTC_H"):
        monkeypatch.delenv(k, raising=False)

    def offline(*a, **k):
        raise ConnectionError("network disabled in tests")
    monkeypatch.setattr(net, "get", offline)
    monkeypatch.setattr(net, "_HOLD", {})                 # Retry-After holds never leak between tests
    monkeypatch.setattr(net, "_LAST", {})                 # nor host pacing slots (a fake clock may have set them)
    yield
    con = getattr(cache._local, "con", None)
    if con is not None:
        con.close()


@pytest.fixture(autouse=True)
def uncapped_test_process():
    """A test that runs a worker command in-process (worker.main applies the job's RLIMIT_AS to its own process) never
    leaves pytest's process capped: on Linux every later test would die of MemoryError (CI 2026-11-30). POSIX only."""
    try:
        import resource
        before = resource.getrlimit(resource.RLIMIT_AS)
    except (ImportError, AttributeError, OSError, ValueError):
        yield
        return
    yield
    if resource.getrlimit(resource.RLIMIT_AS) != before:
        resource.setrlimit(resource.RLIMIT_AS, before)          # raising the soft limit back up to the hard one


@pytest.fixture
def con():
    from sports import record
    c = record.connect()
    yield c
    c.close()


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))
