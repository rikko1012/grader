"""sw-1 (Dec 23 2026): the watch on cs2-scout (site_watch.read_sports_doc) judges this service by its admin ops document. This runs the
real ops code against an empty data folder, so a job or a field that is renamed here fails here, instead of leaving a row of the
owner's status page "not read" for good. No network, no worker."""
import inspect
import re
import time
from pathlib import Path

import pytest

import site_watch as sw
from sports import scheduler, service

SPORTS_ROWS = {r.id for r in sw.RULES if r.side == "sports"}
READER = inspect.getsource(sw.read_sports_doc) + inspect.getsource(sw._books) + inspect.getsource(sw._stores) + inspect.getsource(sw._counts) \
    + inspect.getsource(sw._sources)


@pytest.fixture
def ops(monkeypatch):
    for k in ("SCOUT_NEW_SPORTS_IMPORT", "SCOUT_NEW_SPORTS_HISTORY", "SCOUT_NEW_SPORTS_PRIZEPICKS",
              "SCOUT_NEW_SPORTS_UNDERDOG", "SCOUT_NEW_SPORTS_SHADOW",
              "SCOUT_NEWSPORT_MEMBER_SNAPSHOT", "SCOUT_SOCCER_ENABLED", "SCOUT_TENNIS_ENABLED"):
        monkeypatch.setenv(k, "1")                        # as on the live service
    monkeypatch.setattr(service, "_OPS", {"t": 0.0, "v": None})
    monkeypatch.setattr(service, "_EXP_STORE", {"t": 0.0, "v": None})
    monkeypatch.setattr(scheduler, "JOBS", {})
    monkeypatch.setitem(service._SCHED, "thread", None)   # another test of the same run may have left a finished one
    scheduler.Scheduler()                                 # the real job table; nothing is started
    return service.ops_with_alerts()


def test_an_empty_service_reads_without_an_error_and_without_an_alarm(ops):
    seen = sw.read_sports_doc(ops, {}, time.time(), True)
    assert SPORTS_ROWS - {"sports_errors"} <= set(seen) and seen["sports_down"].level == "good"
    this_machine = {"sports_disk", "sports_store", "sports_runway"}       # measured on the disk that runs this test
    assert {k for k, s in seen.items() if s.level == "wrong"} <= this_machine


def test_the_starts_it_reads_are_the_ones_this_service_writes_down(tmp_path, monkeypatch):
    """Two real starts with one release number, as service_life writes them: that is a restart without a release."""
    from sports import service_life
    monkeypatch.setattr(service_life, "_dir", lambda: tmp_path)
    monkeypatch.setenv("RENDER_GIT_COMMIT", "abc1234567890")
    service_life.boot("v")
    assert sw._own_restarts(service_life.recent(10), time.time() + 1).level == "good", "the first start is no news"
    service_life.boot("v")
    assert len(sw._own_restarts(service_life.recent(10), time.time() + 1).times) == 1, "oldest first, with a time and a release number"
    monkeypatch.setenv("RENDER_GIT_COMMIT", "def1234567890")
    service_life.boot("v")
    assert len(sw._own_restarts(service_life.recent(10), time.time() + 1).times) == 1, "a release"
    assert '"restarts": service_life.recent(10)' in inspect.getsource(service)


def test_what_a_board_says_about_itself_has_the_numbers_it_reads():
    """An empty service has no board, so the code that writes them is read: a board with games and without lines is seen by these."""
    src = {p.name: p.read_text(encoding="utf-8") for p in Path(service.__file__).parent.glob("*.py")}
    assert any(all(f'"{k}":' in s for k in ("events", "markets", "unmatched_offers", "players")) for s in src.values()), "counts"
    assert '"markets": len(board_rows)' in src["snapshots.py"] and "started games leave the board" in src["snapshots.py"], "the lines members see on it"
    from sports import snapshots
    assert snapshots.STARTED_KEEP_H * 3600 == sw.STAYS_S, "how long a game that began stays in the report"
    assert '"offers": s.get("offers")' in src["service.py"] and '"age_s"' in src["service.py"], "the lines of each source, with their age"


def test_every_job_it_reads_is_a_job_of_this_service(ops):
    jobs = ops["scheduler"]["jobs"]
    named = set(re.findall(r'"((?:new-sports|results|picks|slips|soccer|tennis|ingest)-[a-z]+|settle|books)"', READER)) | {"soccer-quotes", "tennis-quotes"}
    assert {"books", "settle", "picks-settle", "slips-settle", "results-public", "new-sports-member", "new-sports-shadow", "ingest-kalshi"} <= named
    named |= {f"ingest-{lg}" for lg in sw.LEAGUES}
    assert named <= set(jobs), named - set(jobs)
    for name in named:
        assert {"enabled", "every_s", "last_ok_at"} <= set(jobs[name]), name


def test_every_part_it_reads_is_in_the_report(ops):
    parts = set(re.findall(r'_d\(doc\.get\("([a-z_]+)"\)\)', READER)) | set(re.findall(r'\bdoc\.get\("([a-z_]+)"\)', READER))
    assert {"feeds", "board_builds", "forward_leagues", "prebuilt", "settle_stages", "results_stages", "grades_daily", "kalshi_pacing", "ingest_sources"} <= parts
    assert parts - set(ops) <= {"storage_runway"}, "the runway part is left out while there is nothing to measure"
    assert {"uptime_s", "requests", "errors_5xx", "rejected_busy"} <= set(ops["service"]) and "disk" in ops["feeds"] and "used_pct" in ops["feeds"]["disk"]
    assert {r["platform"] for r in ops["new_sports_capture"]} == set(sw.PICKEM) and set(ops["expansion_storage"]) == {"soccer", "tennis"}
    providers = ops["feeds"]["books_worker"]["providers"]
    assert set(sw.SPORTSBOOKS) - set(providers) <= {"hardrockbet"}, "only Hard Rock has a switch of its own (SPORTS_HARDROCK)"
    for k in set(sw.SPORTSBOOKS) & set(providers):
        assert {"last_ok_by_league", "blocked", "cooldown_until"} <= set(providers[k]), k


@pytest.mark.parametrize("field, where", [
    ("last_series_ok", "kalshi_cycle.py"), ("last_player_price", "kalshi_cycle.py"), ('_source(out, "injuries"', "worker.py"),
    ('_source(out, "polymarket"', "worker.py"), ("at=now_utc())", "worker.py"), ('settle_stages("ingest_sources.json")', "service.py"),
    ("last_run_at", "model/daily.py"), ("ok_at", "model/fwd.py"), ("side_stores", "expansion_history.py"),
    ("hard_mb", "expansion_learning.py"), ("forecasts_age_s", "service.py"), ("last_read_at", "service.py"), ("slips_pool", "prebuilt.py"),
    ("last_ok", "sheets.py"), ("hardrockbet", "books/providers.py"), ("expires_in_s", "books/worker.py"), ("cap_mb", "worker.py"), ("data_mb", "storage_inventory.py")])
def test_a_field_an_empty_service_does_not_show_is_still_written_there(field, where):
    p = Path(service.__file__).parent / where
    assert p.exists(), where
    assert field in p.read_text(encoding="utf-8"), f"{where} no longer writes {field}: site_watch.py reads it"
