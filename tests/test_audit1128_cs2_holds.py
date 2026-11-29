"""Audit 2026-11-28 (CS2): cm-2 table freshness limit, the no-legacy hold and the projection-side namesake refusal - all
behind switches that DEFAULT OFF (CM2_MAX_AGE_H unset, CS2_NO_LEGACY=0, CS2_NAMESAKE_REFUSE=0) and kept in cs2_holds.py /
server.py, outside the model-tag files. Off, every path is unchanged; on, the line is HELD like an HLTV blip (the board
keeps its last grade or hides the line), never a quiet projection from old tables or an old-pipeline grade.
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


def test_legacy_grade_is_held_only_with_the_switch(monkeypatch):
    """A non-transient performance-model failure (a code error, 'not found in HLTV' with no BO3.gg rows) published a legacy
    grade with letters and stakes. With CS2_NO_LEGACY=1 it is held instead; off it is unchanged."""
    import server
    g = {"projection_source": "legacy (performance model unavailable: performance model failed: KeyError 'x')"}
    monkeypatch.delenv("CS2_NO_LEGACY", raising=False)
    monkeypatch.delenv("CM2_MAX_AGE_H", raising=False)
    assert not server.grade_transient(g) and server._transient_causes(g) == []
    monkeypatch.setenv("CS2_NO_LEGACY", "1")
    assert server.grade_transient(g) and server._transient_causes(g) == ["model"]
    ph = server.outage_placeholder({}, {"line": 30.5}, g=g)
    assert ph["state"] == "RETRY" and ph["reason"].startswith("Live projection unavailable")
    # an HLTV blip stays an HLTV blip (its own wording), a perf grade is never held
    blip = {"projection_source": "legacy (performance model unavailable: HLTV database unreachable right now (retried once))"}
    assert server._transient_causes(blip) == ["hltv"]
    assert not server.grade_transient({"projection_source": "perf-cm2"})


def test_projection_side_namesake_is_refused_only_with_the_switch(monkeypatch):
    """Two HLTV players called 'bob', neither ever on 'Somebody': the projection used the one with the most recent maps
    (settlement refuses the same case). CS2_NAMESAKE_REFUSE=1 installs a refusal; off hltv._player_ids is untouched."""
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
