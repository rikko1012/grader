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
READER = inspect.getsource(sw.read_sports_doc) + inspect.getsource(sw._books) + inspect.getsource(sw._stores) + inspect.getsource(sw._counts)


@pytest.fixture
def ops(monkeypatch):
    for k in ("SCOUT_NEW_SPORTS_HISTORY", "SCOUT_NEW_SPORTS_PRIZEPICKS", "SCOUT_NEW_SPORTS_UNDERDOG", "SCOUT_NEW_SPORTS_SHADOW",
              "SCOUT_NEWSPORT_MEMBER_SNAPSHOT", "SCOUT_SOCCER_ENABLED", "SCOUT_TENNIS_ENABLED"):
        monkeypatch.setenv(k, "1")                        # as on the live service
    monkeypatch.setattr(service, "_OPS", {"t": 0.0, "v": None})
    monkeypatch.setattr(service, "_EXP_STORE", {"t": 0.0, "v": None})
    monkeypatch.setattr(scheduler, "JOBS", {})
    scheduler.Scheduler()                                 # the real job table; nothing is started
    return service.ops_with_alerts()


def test_an_empty_service_reads_without_an_error_and_without_an_alarm(ops):
    seen = sw.read_sports_doc(ops, {}, time.time(), True)
    assert SPORTS_ROWS - {"sports_errors"} <= set(seen) and seen["sports_down"].level == "good"
    this_machine = {"sports_disk", "sports_store", "sports_runway"}       # measured on the disk that runs this test
    assert {k for k, s in seen.items() if s.level == "wrong"} <= this_machine


def test_every_job_it_reads_is_a_job_of_this_service(ops):
    jobs = ops["scheduler"]["jobs"]
    named = set(re.findall(r'"((?:new-sports|results|picks|slips|soccer|tennis|ingest)-[a-z]+|settle|books)"', READER)) | {"soccer-quotes", "tennis-quotes"}
    assert {"books", "settle", "picks-settle", "slips-settle", "results-public", "new-sports-member", "new-sports-shadow", "ingest-kalshi"} <= named
    assert named <= set(jobs), named - set(jobs)
    for name in named:
        assert {"enabled", "every_s", "last_ok_at"} <= set(jobs[name]), name


def test_every_part_it_reads_is_in_the_report(ops):
    parts = set(re.findall(r'_d\(doc\.get\("([a-z_]+)"\)\)', READER)) | set(re.findall(r'\bdoc\.get\("([a-z_]+)"\)', READER))
    assert {"feeds", "board_builds", "forward_leagues", "prebuilt", "settle_stages", "results_stages", "grades_daily", "kalshi_pacing"} <= parts
    assert parts - set(ops) <= {"storage_runway"}, "the runway part is left out while there is nothing to measure"
    assert {"uptime_s", "requests", "errors_5xx", "rejected_busy"} <= set(ops["service"]) and "disk" in ops["feeds"] and "used_pct" in ops["feeds"]["disk"]
    assert {r["platform"] for r in ops["new_sports_capture"]} == set(sw.PICKEM) and set(ops["expansion_storage"]) == {"soccer", "tennis"}
    providers = ops["feeds"]["books_worker"]["providers"]
    assert set(sw.SPORTSBOOKS) - set(providers) <= {"hardrockbet"}, "only Hard Rock has a switch of its own (SPORTS_HARDROCK)"
    for k in set(sw.SPORTSBOOKS) & set(providers):
        assert {"last_ok_by_league", "blocked", "cooldown_until"} <= set(providers[k]), k


@pytest.mark.parametrize("field, where", [
    ("last_series_ok", "kalshi_cycle.py"), ("last_run_at", "model/daily.py"), ("ok_at", "model/fwd.py"), ("side_stores", "expansion_history.py"),
    ("hard_mb", "expansion_learning.py"), ("forecasts_age_s", "service.py"), ("last_read_at", "service.py"), ("slips_pool", "prebuilt.py"),
    ("last_ok", "sheets.py"), ("hardrockbet", "books/providers.py"), ("expires_in_s", "books/worker.py"), ("cap_mb", "worker.py"), ("data_mb", "storage_inventory.py")])
def test_a_field_an_empty_service_does_not_show_is_still_written_there(field, where):
    p = Path(service.__file__).parent / where
    assert p.exists(), where
    assert field in p.read_text(encoding="utf-8"), f"{where} no longer writes {field}: site_watch.py reads it"
