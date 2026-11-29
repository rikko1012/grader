"""Audit 2026-11-28 (CS2): cm-2 table freshness limit and the no-legacy hold - both behind switches that DEFAULT OFF
(CM2_MAX_AGE_H unset, CS2_NO_LEGACY=0): off, every path is byte-identical; on, the line is HELD like an HLTV blip (the
board keeps its last grade or hides the line), never a quiet projection from old tables or an old-pipeline grade.
Every team, player and number is a TEST FIXTURE."""
import copy
from datetime import datetime, timedelta, timezone

import pytest

import cm2
import cs2_scout
import perf_shadow
from tests.test_cm1 import DAY, OPP, PLAYER, TEAM
from tests.test_cm2 import T  # noqa: F401 - pytest fixture
from tests.test_cm2_live import PB, _out


@pytest.fixture
def old_tables(monkeypatch, T):  # noqa: F811
    t = copy.copy(T)
    t["meta"] = dict(T["meta"], built_at=(datetime.now(timezone.utc) - timedelta(hours=80)).isoformat(timespec="seconds"))
    monkeypatch.delenv("CM2_LIVE", raising=False)
    monkeypatch.delenv("CM2_MAX_AGE_H", raising=False)
    monkeypatch.setattr(cm2, "current", lambda *a, **k: t)
    monkeypatch.setattr(perf_shadow, "_team_id", lambda name: {"Team": TEAM, "Opp": OPP}.get(name))
    return t


def test_old_cm2_tables_project_as_before_when_the_switch_is_off(old_tables):
    pf = cs2_scout._cm2_live(_out(), PB, DAY, "online")
    assert pf["version"] == "perf-cm2"                       # no limit by default: unchanged behaviour


def test_old_cm2_tables_hold_the_line_past_the_limit(old_tables, monkeypatch):
    """cm-2 tables had no freshness limit: a failed rebuild left live cm-2 projecting from old tables with no flag."""
    import server
    monkeypatch.setenv("CM2_MAX_AGE_H", "48")
    pf = cs2_scout._cm2_live(_out(), PB, DAY, "online")
    assert cm2.STALE_MARK in pf["error"] and "80." in pf["error"] and "version" not in pf
    g = {"projection_source": "legacy (performance model unavailable: " + pf["error"] + ")"}
    assert server.model_hold(g) and server.perf_transient(g) and server.grade_transient(g)
    assert server._transient_causes(g) == ["model"] and server._outage_cause(g) == "Live projection unavailable right now"
    monkeypatch.setenv("CM2_MAX_AGE_H", "100")
    assert cs2_scout._cm2_live(_out(), PB, DAY, "online")["version"] == "perf-cm2"     # inside the limit


def test_cm2_table_age_is_reported():
    assert abs(cm2.tables_age_h({"built_at": "2026-11-28T00:00:00+00:00"}, datetime(2026, 11, 28, 6, tzinfo=timezone.utc)) - 6) < 1e-9
    assert cm2.tables_age_h({}) is None
    fr = cm2.freshness()
    assert set(fr) >= {"built_at", "age_h", "warn_h", "max_age_h"}


def test_legacy_grade_is_held_only_with_the_switch(monkeypatch):
    """A non-transient performance-model failure (a code error, 'not found in HLTV' with no BO3.gg rows) published a legacy
    grade with letters and stakes. With CS2_NO_LEGACY=1 it is held instead; off it is unchanged."""
    import server
    g = {"projection_source": "legacy (performance model unavailable: performance model failed: KeyError 'x')"}
    monkeypatch.delenv("CS2_NO_LEGACY", raising=False)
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
    (settlement refuses the same case). CS2_NAMESAKE_REFUSE=1 gives no HLTV identity instead; off it is unchanged."""
    import hltv
    from tests.test_audit_b_hltv_perf import _PidCur
    monkeypatch.setattr(hltv, "resolve_team_id", lambda cur, name: 55 if name == "DENDELE CS" else None)
    monkeypatch.delenv("CS2_NAMESAKE_REFUSE", raising=False)
    assert hltv._player_ids(_PidCur(), "bob", "Somebody") == [202]
    monkeypatch.setenv("CS2_NAMESAKE_REFUSE", "1")
    assert hltv._player_ids(_PidCur(), "bob", "Somebody") == []
    assert hltv._player_ids(_PidCur(), "bob", "DENDELE CS") == [202]       # confirmed on the team: unchanged
    assert hltv._player_ids(_PidCur(), "bob", None) == [202]               # no team to check against: unchanged
