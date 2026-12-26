"""Offline regression cases for the evidence behind the owner's watch. No workers, data stores or external requests."""
import json

import pytest

import site_watch as sw

NOW = 1_800_000_000
H, M = sw.H, sw.M


def site(mem=None, now=NOW, **checks):
    return sw.read_checks({"at": now, "checks": checks}, {} if mem is None else mem, now, 8 * H)


def sports(jobs=None, mem=None, now=NOW, **extra):
    doc = {"scheduler": {"jobs": {} if jobs is None else jobs}, "scheduler_alive": True, **extra}
    return sw.read_sports_doc(doc, {} if mem is None else mem, now, up=True)


def recent(now=NOW):
    return {"enabled": True, "last_ok_at": now - 10, "every_s": 900}


def test_one_stalled_tracked_sport_is_not_hidden_by_the_latest_pass():
    row = dict(enabled=True, state="fail", age_s=8, sports={"nba": {"state": "ok", "age_s": 8},
               "dota": {"state": "fail", "age_s": 3 * H, "error": "sensitive exception"}})
    seen = site(workspace_settle=row)["slip_results"]
    assert seen.level == "wrong" and seen.age_s == 3 * H and "dota" in seen.note.lower()
    assert "sensitive" not in seen.note
    row["sports"]["dota"] = {"state": "warn", "age_s": H}
    row["state"] = "warn"
    assert site(workspace_settle=row)["slip_results"].level == "look"
    row.update(state="ok", enabled=False)
    assert site(workspace_settle=row)["slip_results"] == sw.SWITCHED_OFF


def test_tracked_sport_with_no_completed_read_is_not_green():
    row = dict(enabled=True, age_s=6, sports={"tennis": {"missing": True, "state": "fail", "error": "TimeoutError"}})
    assert site(workspace_settle=row)["slip_results"].level == "wrong"
    row["sports"]["tennis"].update(starting=True, state="ok")
    assert site(workspace_settle=row)["slip_results"].level in {"unknown", "look"}


def test_open_unheld_rows_do_not_need_an_increase_to_be_seen():
    lag = dict(state="warn", open_after_8h=20, unresolved=20, rule_pending=0, needs_attention=20, unresolved_unheld=20)
    result = site(settlement_lag=lag)["old_picks"]
    assert result.level == "wrong" and "20" in result.note
    lag.update(open_after_8h=1, unresolved=0, needs_attention=1, unresolved_unheld=0, awaiting_source_or_identity=1)
    result = site(settlement_lag=lag)["old_picks"]
    assert result.level == "look" and result.still


def test_only_rule_holds_are_excluded_even_when_the_count_grew():
    mem = {}
    site(mem, settlement_lag=dict(state="ok", open_after_8h=0, unresolved=0))
    lag = dict(state="ok", open_after_8h=27, unresolved=27, rule_pending=27, needs_attention=0, unresolved_unheld=0)
    result = site(mem, NOW + sw.DAY, settlement_lag=lag)["old_picks"]
    assert result.level == "good" and "27" in result.note
    # Partial classifications do not establish a healthy result.
    lag.update(rule_pending=3, state="warn")
    assert site(settlement_lag=lag)["old_picks"].level != "good"


def test_no_stage_split_never_implies_held_or_resolved():
    lag = dict(state="warn", open_after_8h=12, unresolved=12)
    assert site(settlement_lag=lag)["old_picks"].level == "look"
    assert site(settlement_lag={"state": "warn", "error": "TimeoutError"})["old_picks"].level == "unknown"


@pytest.mark.parametrize("rid,name,doc", [
    ("sports_results", "settle", {"settle_stages": {"at": NOW - 3 * H, "finished": True}}),
    ("results_page", "results-public", {"results_stages": {"last_ok": {"started_at": NOW - 7 * H}}}),
])
def test_a_successful_job_cannot_renew_a_stale_report(rid, name, doc):
    assert sports({name: recent()}, **doc)[rid].level == "wrong"
    assert sports({name: {"enabled": False}}, **doc)[rid] == sw.SWITCHED_OFF


@pytest.mark.parametrize("doc", [{}, {"settle_stages": {"at": NOW, "finished": False}},
                                 {"settle_stages": {"at": NOW + 24 * H}}, {"settle_stages": {"at": "bad"}}])
def test_missing_or_incomplete_output_does_not_clear_an_alarm_and_ages_independently(doc):
    mem = {}
    seen = sports({"settle": recent()}, mem, **doc)["sports_results"]
    assert seen.level in ("look", "unknown")
    later = NOW + 3 * H
    assert sports({"settle": recent(later)}, mem, later, **doc)["sports_results"].level == "wrong"
    fresh = {"at": sw._iso(later - 10), "finished": True}
    assert sports({"settle": recent(later)}, mem, later, settle_stages=fresh)["sports_results"].level == "good"


@pytest.mark.parametrize("missing", ["picks-settle", "slips-settle"])
def test_each_enabled_settlement_job_needs_its_own_success(missing):
    mem, jobs = {}, {k: recent() for k in ("picks-settle", "slips-settle") if k != missing}
    assert sports(jobs, mem)["sports_slips"].level != "good"
    later = NOW + 3 * H
    jobs = {k: recent(later) for k in jobs}
    assert sports(jobs, mem, later)["sports_slips"].level == "wrong"
    jobs[missing] = {"enabled": False}
    assert sports(jobs, mem, later)["sports_slips"].level == "good"
    jobs[missing] = {"enabled": True, "last_ok_at": None}
    assert sports(jobs, mem, later)["sports_slips"].level != "good"
    jobs[missing] = recent(later)
    assert sports(jobs, mem, later)["sports_slips"].level == "good"


def test_an_empty_report_is_not_a_heartbeat():
    for rid, read in (("site_checks", lambda m, n: site(m, n)), ("sports_checks", lambda m, n: sports({}, m, n))):
        mem = {}
        assert read(mem, NOW)[rid].level != "good"
        assert read(mem, NOW + 2 * H)[rid].level == "wrong"


def test_unobservable_or_failed_collector_is_not_hidden_by_the_other_watermarks():
    checks = {k: {"state": "ok", "age_s": 1, "warn_s": H} for k in sw.STAGES["hltv_pages"]}
    assert site(**checks)["hltv_pages"].level == "good"
    for bad in (dict(observable=False, state="ok"), dict(state="warn", error="timeout", age_s=2, warn_s=H)):
        checks["hltv_collector_mapstats"] = bad
        assert site(**checks)["hltv_pages"].level == "look"


def capture(book):
    # Use the two real source rosters. Underdog has no MLB capture job.
    from sports.new_sports.offers import PP_LEAGUES
    from sports.new_sports.underdog import SPORT_IDS
    return {s: dict(platform=book, sport=s, state="fresh", age_s=15, limit_s=300)
            for s in (PP_LEAGUES if book == "prizepicks" else SPORT_IDS)}


def feeds(book, rows, mem=None, now=NOW):
    return sports({"new-sports-member": recent(now)}, mem, now, new_sports_capture=list(rows.values()))["newer_" + book]


@pytest.mark.parametrize("book", list(sw.PICKEM))
def test_one_stale_sport_is_not_hidden_by_the_other_sports(book):
    rows = capture(book)
    assert feeds(book, rows).level == "good"
    for sport, row in rows.items():
        row.update(state="stale", age_s=3600)
        got = feeds(book, rows)
        assert got.level == "wrong" and sport in got.note.lower() and got.age_s == 3600
        row.update(state="fresh", age_s=15)


@pytest.mark.parametrize("failure", ["missing", "omitted", "unreadable", "invalid_status", "provider_retry", "history_write_failed"])
def test_unsuccessful_recurring_checks_do_not_reset_the_sports_clock(failure):
    mem, rows = {}, capture("prizepicks")
    if failure == "omitted":
        del rows["cfb"]
    else:
        rows["cfb"].update(state=failure, age_s=1, error="sensitive failure")
        if failure == "missing":
            del rows["cfb"]["age_s"]
    early = feeds("prizepicks", rows, mem)
    assert early.level in ("unknown", "look")
    late = feeds("prizepicks", rows, mem, NOW + H)
    assert late.level == "wrong" and "cfb" in late.note.lower() and "sensitive" not in late.note
    assert feeds("prizepicks", capture("prizepicks"), mem, NOW + H + M).level == "good"
    assert feeds("prizepicks", rows, mem, NOW + H + 2 * M).level != "wrong"


def test_source_limits_and_a_valid_empty_backoff_are_respected():
    rows = capture("prizepicks")
    rows["wnba"].update(state="empty", received=0, age_s=1100, limit_s=1200, over_member_ttl=True)
    assert feeds("prizepicks", rows).level == "good"
    rows["nhl"].update(state="stale", age_s=301, over_member_ttl=True)
    assert feeds("prizepicks", rows).level == "look"
    assert feeds("prizepicks", {}).level == "unknown"


def test_only_rule_text_can_leave_the_owner_page(monkeypatch):
    mem, rows = {}, capture("underdog")
    rows["valorant"].update(state="provider_retry", error="SENSITIVE", age_s=1)
    state = sw.fresh_state()
    for dt in (0, H, H + 5 * M):
        sw.update(state, {"newer_underdog": feeds("underdog", rows, mem, NOW + dt)}, NOW + dt)
    state["looked_at"] = NOW + dt
    monkeypatch.setattr(sw, "_MEM", {"state": state})
    monkeypatch.setattr(sw, "enabled", lambda env=None: True)
    sw._publish()
    doc = sw.public(now=NOW + dt)
    assert len(doc["wrong"]) == 1 and doc["wrong"][0]["text"] == sw.BY_ID["newer_underdog"].wrong
    assert "SENSITIVE" not in json.dumps(doc) and "provider_retry" not in json.dumps(doc)


@pytest.mark.parametrize("level", ["unknown", "look", "refused"])
def test_owner_summary_does_not_promise_full_coverage(level):
    from site_watch_page import _verdict
    doc = {"open": {}, "looked_at": sw._iso(NOW), "every_s": 300, "rows": [{"level": "good"}, {"level": level}]}
    assert _verdict(doc, NOW)[0] == "look"
    doc["rows"][1]["level"] = "off"
    assert _verdict(doc, NOW)[0] == "good"
    doc["last_error"] = "TimeoutError"
    assert _verdict(doc, NOW)[0] == "look"


def test_lost_classification_cannot_clear_a_confirmed_problem():
    mem = {}
    lag = dict(state="warn", open_after_8h=20, unresolved=20, rule_pending=0, needs_attention=20, unresolved_unheld=20)
    site(mem, settlement_lag=lag)
    now_unknown = dict(state="warn", open_after_8h=20, unresolved=20)
    assert site(mem, NOW + H, settlement_lag=now_unknown)["old_picks"].still
    clear = dict(state="ok", open_after_8h=0, unresolved=0)
    assert site(mem, NOW + 2 * H, settlement_lag=clear)["old_picks"].level == "good"


def test_an_unknown_observation_breaks_the_recovery_streak():
    state, key = sw.fresh_state(), "sports_results"
    for offset, level in ((0, "wrong"), (5, "wrong"), (10, "good"), (15, "unknown")):
        sw.update(state, {key: sw.Seen(level)}, NOW + offset * M)
    assert state["open"][key]["told"]
    assert not sw.update(state, {key: sw.Seen("good")}, NOW + 20 * M)
    assert not sw.update(state, {key: sw.Seen("good")}, NOW + 25 * M)
    assert sw.update(state, {key: sw.Seen("good")}, NOW + 30 * M) == [("over", key)]


def test_stale_age_outweighs_a_recent_read_error():
    row = {"age_s": 3, "sports": {"soccer": {"age_s": 3 * H, "error": "timeout"}}}
    assert site(workspace_settle=row)["slip_results"].level == "wrong"


def test_real_service_rosters_match_the_expected_coverage():
    for book in sw.PICKEM:
        rows = capture(book)
        for sport in rows:
            partial = {k: v for k, v in rows.items() if k != sport}
            assert feeds(book, partial).level != "good"
