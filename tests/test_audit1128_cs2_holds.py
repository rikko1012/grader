"""Audit 2026-11-28 (CS2): cm-2 table freshness limit, the no-legacy hold and the projection-side namesake refusal, kept in
cs2_holds.py / server.py, outside the model-tag files. CM2_MAX_AGE_H stays unset by default (no limit); CS2_NO_LEGACY and
CS2_NAMESAKE_REFUSE are ON by default since 2026-12-20 (owner: "No more shadow tests"), =0 rolls each back. On, the line
is HELD like an HLTV blip (the board keeps its last grade or hides the line), never an old-pipeline grade or another
player's history.
Every team, player and number is a TEST FIXTURE."""
from datetime import datetime, timedelta, timezone

import pytest

import cm2
import cs2_holds


@pytest.fixture
def tables_80h(monkeypatch):
    built = (datetime.now(timezone.utc) - timedelta(hours=80)).isoformat(timespec="seconds")
    monkeypatch.setitem(cm2._T, "meta", {"built_at": built, "tables_sha": "t-old"})
    monkeypatch.delenv("CM2_MAX_AGE_H", raising=False)
    monkeypatch.delenv("CS2_NO_LEGACY", raising=False)


def test_old_cm2_tables_hold_the_line_only_past_the_limit(tables_80h, monkeypatch):
    """cm-2 tables had no freshness limit: a failed rebuild left live cm-2 projecting from old tables with no flag."""
    import server
    g = {"projection_source": "perf-cm2"}
    assert not server.grade_transient(g) and server._transient_causes(g) == []        # switch off: unchanged
    monkeypatch.setenv("CM2_MAX_AGE_H", "48")
    assert server.model_hold(g) and server.perf_transient(g) and server.grade_transient(g)
    assert server._transient_causes(g) == ["model"] and server._outage_cause(g) == "Live projection unavailable right now"
    assert not server.grade_transient({"projection_source": "perf-2"})                 # only cm-2 grades depend on them
    monkeypatch.setenv("CM2_MAX_AGE_H", "100")
    assert not server.grade_transient(g)                                               # inside the limit


def test_cm2_table_age_is_reported(tables_80h):
    assert abs(cs2_holds.tables_age_h({"built_at": "2026-11-28T00:00:00+00:00"},
                                      datetime(2026, 11, 28, 6, tzinfo=timezone.utc)) - 6) < 1e-9
    assert cs2_holds.tables_age_h({}) is None
    fr = cs2_holds.freshness()
    assert fr["tables_sha"] == "t-old" and 79 < fr["age_h"] < 81 and fr["max_age_h"] is None


def test_health_reports_the_cm2_table_age(tables_80h):
    import server
    out = server.ops_checks(datetime.now(timezone.utc))["checks"]
    assert out["cm2_tables"]["state"] == "warn" and out["cm2_tables"]["age_h"] > cs2_holds.HEALTH_WARN_H


def test_legacy_grade_is_held_by_default_and_rolls_back_with_0(monkeypatch):
    """A non-transient performance-model failure (a code error, 'not found in HLTV' with no BO3.gg rows) published a legacy
    grade with letters and stakes. Since 2026-12-20 it is held by default; CS2_NO_LEGACY=0 publishes it as before."""
    import server
    g = {"projection_source": "legacy (performance model unavailable: performance model failed: KeyError 'x')"}
    monkeypatch.delenv("CM2_MAX_AGE_H", raising=False)
    monkeypatch.setenv("CS2_NO_LEGACY", "0")                                          # rollback: unchanged
    assert not server.grade_transient(g) and server._transient_causes(g) == []
    monkeypatch.delenv("CS2_NO_LEGACY", raising=False)                                # code default: held
    assert cs2_holds.no_legacy() and server.grade_transient(g) and server._transient_causes(g) == ["model"]
    monkeypatch.setenv("CS2_NO_LEGACY", "")                                           # a blank value keeps the hold
    assert server.grade_transient(g)
    monkeypatch.setenv("CS2_NO_LEGACY", "1")
    assert server.grade_transient(g) and server._transient_causes(g) == ["model"]
    ph = server.outage_placeholder({}, {"line": 30.5}, g=g)
    assert ph["state"] == "RETRY" and ph["reason"].startswith("Live projection unavailable")
    # an HLTV blip stays an HLTV blip (its own wording), a perf grade is never held
    blip = {"projection_source": "legacy (performance model unavailable: HLTV database unreachable right now (retried once))"}
    assert server._transient_causes(blip) == ["hltv"]
    assert not server.grade_transient({"projection_source": "perf-cm2"})


def test_projection_side_namesake_is_refused(monkeypatch):
    """Two HLTV players called 'bob', neither ever on 'Somebody': the projection used the one with the most recent maps
    (settlement refuses the same case). The installed refusal returns no HLTV identity in exactly that case."""
    import hltv
    from tests.test_audit_b_hltv_perf import _PidCur
    monkeypatch.setattr(hltv, "resolve_team_id", lambda cur, name: 55 if name == "DENDELE CS" else None)
    monkeypatch.setattr(hltv, "_player_ids", hltv._player_ids)        # restored after the test
    assert hltv._player_ids(_PidCur(), "bob", "Somebody") == [202]
    cs2_holds.install_namesake_refusal(hltv)
    assert hltv._player_ids(_PidCur(), "bob", "Somebody") == []
    assert hltv._player_ids(_PidCur(), "bob", "DENDELE CS") == [202]       # confirmed on the team: unchanged
    assert hltv._player_ids(_PidCur(), "bob", None) == [202]               # no team to check against: unchanged
    assert cs2_holds.install_namesake_refusal(hltv) is hltv._player_ids    # idempotent


def test_holds_leave_the_model_tag_files_untouched():
    """The holds live outside the files the model tag hashes: with every switch off the tag is the file hash as before."""
    import inspect
    import picklog
    src = inspect.getsource(picklog._model_version)
    for f in ("cs2_holds.py", "server.py", "picklog.py"):
        assert f'"{f}"' not in src


def test_namesake_refusal_is_installed_by_default_and_rolls_back_with_0(monkeypatch):
    """2026-12-20: the server start installs the refusal unless CS2_NAMESAKE_REFUSE=0 (blank keeps it on)."""
    import hltv
    from tests.test_audit_b_hltv_perf import _PidCur
    monkeypatch.setattr(hltv, "resolve_team_id", lambda cur, name: 55 if name == "DENDELE CS" else None)
    monkeypatch.setattr(hltv, "_player_ids", hltv._player_ids)        # restored after the test
    orig = hltv._player_ids
    assert cs2_holds.apply_namesake_switch(hltv, env={"CS2_NAMESAKE_REFUSE": "0"}) is False
    assert hltv._player_ids is orig and hltv._player_ids(_PidCur(), "bob", "Somebody") == [202]   # rollback: untouched
    assert cs2_holds.namesake_refuse(env={}) and cs2_holds.namesake_refuse(env={"CS2_NAMESAKE_REFUSE": ""})
    assert cs2_holds.apply_namesake_switch(hltv, env={}) is True                                   # code default: on
    assert getattr(hltv._player_ids, "_audit1128", False) and hltv._player_ids(_PidCur(), "bob", "Somebody") == []


def test_server_start_uses_the_default_on_namesake_switch():
    import inspect
    import server
    src = inspect.getsource(server)
    assert "cs2_holds.apply_namesake_switch()" in src and "if cs2_holds.namesake_refuse():" not in src


def test_switch_defaults_and_the_model_tag(monkeypatch):
    """GRADE_ENV_SWITCHES carries the new code defaults: unset = "1" = the code-default tag; the =0 rollback gets its own."""
    import picklog
    assert ("CS2_NO_LEGACY", "1") in picklog.GRADE_ENV_SWITCHES
    assert ("CS2_NAMESAKE_REFUSE", "1") in picklog.GRADE_ENV_SWITCHES
    for k, _ in picklog.GRADE_ENV_SWITCHES:
        monkeypatch.delenv(k, raising=False)
    base = picklog._model_version({"_": ""})
    for name in ("CS2_NO_LEGACY", "CS2_NAMESAKE_REFUSE"):
        assert picklog._model_version({name: "1"}) == base
        assert picklog._model_version({name: "0"}) != base
