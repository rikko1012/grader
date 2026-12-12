"""ns-refusals-1212: the shadow job writes the per-sport coverage reason table (coverage_audit.summary) at the end of each run;
GET /api/sports/admin/newsports/coverage (ADMIN) serves that file read-only, bounded, through the 60 s single-flight cache."""
import json
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from sports import api_ns_coverage as route, web
from sports.new_sports import coverage_audit as ca, shadow
from sports.tests import test_new_sports_member_1211 as M
from sports.tests.test_new_sports_shadow_1211 import NOW, ON, build, offer

PATH = "/api/sports/admin/newsports/coverage"
ROOT = Path(__file__).resolve().parents[2]


def files(root):
    return {str(p): p.read_bytes() for p in Path(root).rglob("*") if p.is_file() and not p.name.endswith(("-shm", "-wal"))}


def call(role, query=None):
    code, body, _ = web.dispatch(web.Request(path=PATH, query=query or {}, role=role, member="m_1" if role else None))
    return code, json.loads(body)


@pytest.fixture
def served(tmp_path, monkeypatch):
    monkeypatch.setattr(route, "_root", lambda: tmp_path)
    return tmp_path


def summary_file(root, doc=None):
    doc = doc or {"schema": ca.SUMMARY_SCHEMA, "built_at": "2026-12-12T12:00:00+00:00", "sports": {
        "cbb": {"sport": "cbb", "status": "ok", "offers": 3, "buckets": {"never_attempted": 2, "joined": 1},
                "examples": {"never_attempted": [{"platform": "underdog", "offer_id": "x1"}]}},
        "nhl": {"sport": "nhl", "status": "ok", "offers": 1, "buckets": {"joined": 1}}}}
    (Path(root) / ca.SUMMARY).write_text(json.dumps(doc), encoding="utf-8")
    return doc


# ---------------------------------------------------------------- the writer (shadow job)

def test_shadow_run_writes_the_coverage_summary(tmp_path):
    """FAILS on old code (no summary). The table covers every sport and names this run's capture."""
    build(tmp_path, [offer("o1"), offer("o2", line=16.5)])
    rep = shadow.run(tmp_path, now=NOW.isoformat(), env=ON, sports=["wnba"], rss=lambda: 50.0)   # the guard has its own tests
    assert rep["coverage_summary"]["status"] == "written", rep["coverage_summary"]
    doc = json.loads((tmp_path / ca.SUMMARY).read_text(encoding="utf-8"))
    assert doc["schema"] == ca.SUMMARY_SCHEMA and set(doc["sports"]) == {"wnba"}
    w = doc["sports"]["wnba"]
    assert w["status"] == "ok" and w["offers"] == 2 and sum(w["buckets"].values()) == 2
    assert doc["last_shadow_run"]["forecasts_attempted"] == rep["forecasts_attempted"]
    line = json.loads((tmp_path / shadow.REPORT).read_text(encoding="utf-8").splitlines()[-1])
    assert line["forecasts_attempted"] == rep["forecasts_attempted"] and "coverage_summary" not in line   # appended first


def test_a_failing_summary_never_loses_the_run_report(tmp_path, monkeypatch):
    build(tmp_path, [offer("o1")])

    def boom(*a, **kw):
        raise MemoryError("summary")
    monkeypatch.setattr(ca, "summary", boom)
    rep = shadow.run(tmp_path, now=NOW.isoformat(), env=ON, sports=["wnba"], rss=lambda: 50.0)   # the guard has its own tests
    assert rep["coverage_summary"]["status"] == "error" and not (tmp_path / ca.SUMMARY).exists()
    assert (tmp_path / shadow.REPORT).read_text(encoding="utf-8").strip()


def test_summary_is_skipped_when_the_run_is_out_of_time_or_memory(tmp_path):
    for status, left, want in (("ok", 0.5, "skipped_budget"), ("memory", 60, "skipped_memory"),
                               ("storage_corrupt", 60, "skipped_storage_corrupt")):
        rep = {"status": status}
        shadow.coverage_summary(tmp_path, rep, left_s=left)
        assert rep["coverage_summary"]["status"] == want
    assert not (tmp_path / ca.SUMMARY).exists()


def test_summary_is_time_boxed_per_offer_and_per_sport(tmp_path):
    M.clock()
    M.offers_file(tmp_path, "wnba", [M.offer("wnba", oid=f"o{i}") for i in range(6)])
    M.offers_file(tmp_path, "cbb", [M.offer("cbb", oid="c1")])
    t = [0.0]

    def clock():                                       # every reading costs one second; the budget is 4
        t[0] += 1.0
        return t[0]
    doc = ca.summary(tmp_path, budget_s=4, clock=clock, sports=["wnba", "cbb", "nhl"])
    w = doc["sports"]["wnba"]
    assert w["status"] == "partial" and w["not_audited"] + sum(w["buckets"].values()) == 6 and w["not_audited"] > 0
    assert doc["sports"]["cbb"]["status"] == "not_audited_budget"
    assert doc["sports"]["nhl"]["status"] == "no_data"


def test_summary_is_bounded():
    doc = {"buckets": {f"refused:r{i}": 100 - i for i in range(60)},
           "examples": {f"refused:r{i}": [{"offer_id": str(j)} for j in range(9)] for i in range(60)}}
    out = ca._bounded(doc, ca.MAX_EXAMPLES)
    assert len(out["buckets"]) == ca.MAX_BUCKETS and out["buckets"]["other"] == sum(100 - i for i in range(39, 60))
    assert all(len(v) <= ca.MAX_EXAMPLES for v in out["examples"].values()) and set(out["examples"]) <= set(out["buckets"])


def test_writer_drops_examples_before_the_byte_bound(tmp_path, monkeypatch):
    big = {"schema": ca.SUMMARY_SCHEMA, "sports": {"cbb": {"buckets": {"joined": 1}, "examples": {"joined": ["x" * 4000]}}}}
    monkeypatch.setattr(ca, "SUMMARY_MAX_BYTES", 2000)
    assert ca.write_summary(tmp_path, big) <= 2000
    doc = json.loads((tmp_path / ca.SUMMARY).read_text(encoding="utf-8"))
    assert doc["examples_dropped"] == "size" and "examples" not in doc["sports"]["cbb"]
    huge = {"sports": {"cbb": {"buckets": {"joined": 1}, "note": "y" * 5000}}}
    with pytest.raises(ValueError):
        ca.write_summary(tmp_path, huge)
    assert not list(tmp_path.glob("*.tmp"))


def test_examples_carry_ids_only_no_player_names(tmp_path):
    M.clock()
    M.offers_file(tmp_path, "wnba", [M.offer("wnba", oid="u1")])
    doc = ca.summary(tmp_path, sports=["wnba"])
    ex = [e for v in doc["sports"]["wnba"]["examples"].values() for e in v]
    assert ex and all(set(e) <= {"platform", "offer_id", "stat", "scope", "start"} for e in ex)
    assert "Player u1" not in json.dumps(doc)


# ---------------------------------------------------------------- the route

def test_route_is_registered_admin_only(served):
    """FAILS on old code (404: no such route)."""
    summary_file(served)
    assert web.ROUTES[PATH][1] == web.ADMIN and web.ROUTES[PATH][2] == ("GET",)
    assert call(None)[0] == 401
    assert call("member") == (403, {"error": "admin_only"})
    code, body = call("admin")
    assert code == 200 and set(body["sports"]) == {"cbb", "nhl"} and body["built_at"] and "age_s" in body
    code, _, _ = web.dispatch(web.Request(path=PATH, method="POST", role="admin"))
    assert code == 405


def test_route_filters_one_sport_and_refuses_unknown_ones(served):
    summary_file(served)
    code, body = call("admin", {"sport": "cbb"})
    assert code == 200 and list(body["sports"]) == ["cbb"] and body["sports"]["cbb"]["buckets"]["never_attempted"] == 2
    assert call("admin", {"sport": "wnba"})[1]["sports"]["wnba"]["status"] == "no_data"
    assert call("admin", {"sport": "nba"})[0] == 404


def test_route_answers_503_for_a_missing_oversized_or_broken_file(tmp_path, monkeypatch):
    for name, content in (("missing", None), ("oversize", "x" * (route.MAX_BYTES + 1)), ("unreadable", "{not json"),
                          ("schema", json.dumps({"sports": []}))):
        root = tmp_path / name
        root.mkdir()
        if content is not None:
            (root / route.SUMMARY).write_text(content, encoding="utf-8")
        monkeypatch.setattr(route, "_root", lambda r=root: r)
        code, body = call("admin")
        assert code == 503 and body == {**body, "error": "coverage_summary_unavailable", "why": name}, body


def test_route_writes_nothing_and_reads_through_the_60s_single_flight_cache(served, monkeypatch):
    summary_file(served)
    before = files(served)
    reads = []
    real = route._load
    monkeypatch.setattr(route, "_load", lambda p: reads.append(p) or real(p))
    for _ in range(5):
        assert call("admin")[0] == 200
    assert len(reads) == 1 and route.TTL_S == 60
    assert files(served) == before and sorted(p.name for p in served.iterdir()) == [ca.SUMMARY]


def test_route_constants_match_the_writer():
    assert route.SUMMARY == ca.SUMMARY and route.MAX_BYTES == ca.SUMMARY_MAX_BYTES


def test_route_never_imports_the_forecaster_or_opens_a_store(tmp_path):
    summary_file(tmp_path)
    code = f"""
import json, sys
from sports import web, api_ns_coverage as r
r._root = lambda: __import__('pathlib').Path({str(tmp_path)!r})
c, b, _ = web.dispatch(web.Request(path={PATH!r}, role="admin"))
bad = [m for m in sys.modules if m in ("sports.new_sports.forecast", "sports.new_sports.coverage_audit",
                                        "sports.new_sports.shadow", "sqlite3")]
print(json.dumps([c, bad]))
"""
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, cwd=str(ROOT))
    assert r.returncode == 0, r.stderr[-2000:]
    c, bad = json.loads(r.stdout.strip().splitlines()[-1])
    assert c == 200 and [m for m in bad if m != "sqlite3"] == [], bad
