"""Preserve the sports service's own findings without exposing its diagnostic payloads."""
import json

import pytest

import site_watch as sw
from tests.test_site_watch_1223 import T0, alone, facts, watch
from tests.test_site_watch_outside_1223 import hub


def report(code, detail=None, level="warn", when=T0):
    doc = facts(when)["ops"]
    doc["alerts"] = [{"level": level, "code": code, "detail": detail or {"error": "private-owner-detail"}}]
    return doc


def read(doc, rid, now=T0, mem=None):
    got = sw.read_sports_doc(doc, mem if mem is not None else {}, now)[rid]
    assert "private" not in got.note
    return got


@pytest.mark.parametrize("why", ["rate_limited", "read_failed", "partial_response", "unmapped", "not_reread", "state_lost"])
def test_recent_provider_drop_is_reviewed_even_after_successful_quotes_job(why):
    doc = report("pp_soccer_board_drop", {"cause": why, "at": sw._iso(T0 - 180), "before": 50,
                 "after": 0, "last_error": "private-provider-error"})
    assert read(doc, "soccer_lines").level == "look"
    assert read(doc, "tennis_lines").level == "good"


@pytest.mark.parametrize("why,age", [("withdrawn", 45), ("started", 120), ("read_failed", 1200), ("private", 15)])
def test_no_soccer_alert_for_kickoff_withdrawal_or_stale_record(why, age):
    doc = report("pp_soccer_board_drop", {"cause": why, "at": sw._iso(T0-age), "before": 50, "after": 0})
    assert read(doc, "soccer_lines").level == "good"


@pytest.mark.parametrize("code", ["pp_soccer_tab_unmapped", "pp_soccer_tab_stale", "pp_soccer_tab_renamed"])
def test_tab_warnings_use_fixed_review_only_words_and_do_not_erode_a_real_outage(code):
    doc = report(code)
    assert read(doc, "soccer_lines").level == "look"
    job = doc["scheduler"]["jobs"]["soccer-quotes"]
    job["last_ok_at"] = sw._iso(T0 - 7200)
    assert read(doc, "soccer_lines").level == "wrong"
    job["enabled"] = False
    assert read(doc, "soccer_lines").level == "off"


@pytest.mark.parametrize("code", ["expansion_history_partial", "expansion_learning_step_error"])
@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_history_and_learning_failure_survive_an_unchanged_forecast_timestamp(code, sport):
    doc = report(code, {"sport": sport, "errors": ["private storage path"]})
    assert read(doc, sport + "_grades").level == "look"
    doc["alerts"][0]["code"] = "expansion_exchange_prices_partial"
    assert read(doc, sport + "_grades").level == "good"


def test_required_forecasts_never_written_follow_the_oldest_missing_time_and_recover():
    mem = {}
    for elapsed, expected in [(0, "look"), (300, "look"), (3601, "wrong")]:
        doc = report("expansion_forecasts_stale", {"sport": "soccer", "age_s": None}, "page", T0 + elapsed)
        doc["expansion_learning"]["soccer"]["forecasts_age_s"] = None
        assert read(doc, "soccer_grades", T0 + elapsed, mem).level == expected
        mem = json.loads(json.dumps(mem))
    assert read(facts(T0 + 4300)["ops"], "soccer_grades", T0 + 4300, mem).level == "good"
    assert read(doc, "soccer_grades", T0 + 4400, mem).level == "look"
    doc["expansion_learning"]["soccer"]["enabled"] = False
    assert read(doc, "soccer_grades", T0 + 4500, mem).level == "off"


def test_missing_optional_forecasts_do_not_manufacture_an_outage():
    doc = facts(T0)["ops"]
    doc["expansion_learning"]["soccer"]["forecasts_age_s"] = None
    assert read(doc, "soccer_grades").level == "unknown"


@pytest.mark.parametrize("code", ["daily_grading_incomplete", "daily_grading_held"])
def test_explicit_daily_failure_cannot_be_cleared_by_recent_worker_attempt(code, watch, hub):
    def held(f, t):
        f["ops"]["alerts"] = report(code, level="page")["alerts"]
        f["ops"]["scheduler"]["jobs"]["grades-daily"] = {"enabled": True, "last_ok_at": t}
    watch.broken = held
    assert watch.look(2)["daily_check"].level == "wrong"
    hub.doc = sw.public(now=watch.now)
    hub.look()
    assert len(hub.titles()) == 1 and "incomplete" in hub.titles()[0]
    assert "private" not in json.dumps([hub.doc, hub.writes])


def test_unpublished_daily_report_is_review_only_and_healthy_label_clears():
    doc = report("daily_report_unpublished")
    doc["scheduler"]["jobs"]["grades-daily"] = {"enabled": True, "last_ok_at": T0}
    assert read(doc, "daily_check").level == "look"
    doc["alerts"].clear()
    assert read(doc, "daily_check").level == "good"
    doc["alerts"] = [None, "private", {"code": [], "detail": {"sport": []}}]
    assert read(doc, "daily_check").level == "good"


@pytest.mark.parametrize("code", ["job_failing", "job_over_cap", "job_starved", "grading_job_stale"])
@pytest.mark.parametrize("job", ["soccer-quotes", "soccer-history", "soccer-learning", "tennis-history"])
def test_explicit_upstream_job_failure_is_visible_despite_an_earlier_success(code, job):
    doc = report(code, {"job": job, "last_exit": {"summary": "private job details"}})
    doc["scheduler"]["jobs"][job] = {"enabled": True, "last_ok_at": T0 - 120, "every_s": 180}
    sport, kind = job.split("-")
    target = sport + ("_lines" if kind == "quotes" else "_grades")
    assert read(doc, target).level == "look"
    assert read(doc, "jobs_behind").level == "look"
    doc["scheduler"]["jobs"][job]["enabled"] = False
    assert read(doc, target).level == ("off" if kind == "quotes" else "good")
    assert read(doc, "jobs_behind").level == "good"


def test_an_unrelated_job_does_not_produce_a_player_data_alert():
    doc = report("job_failing", {"job": "books"})
    assert read(doc, "jobs_behind").level == "look"
    assert read(doc, "soccer_grades").level == read(doc, "soccer_lines").level == "good"
