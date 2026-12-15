"""Historical-input and quote recovery. Test rows only. No provider connection."""

from datetime import UTC, datetime
from email.utils import format_datetime
from types import SimpleNamespace

import pytest

import cs2_scout as scout
import grader
import oddspapi as op
import perf
from tests.test_perf_market import _gi, _pf


@pytest.fixture
def player_factory(monkeypatch):
    closed = []
    monkeypatch.setattr(scout, "_CONTEXT", {})
    monkeypatch.setattr(scout, "CS2Data", lambda **kw: SimpleNamespace(close=lambda: closed.append(True)))
    monkeypatch.setattr(scout, "_context_key", lambda *a: "fixture")
    return closed


@pytest.mark.parametrize("error", [KeyError, IndexError])
def test_bad_shape_does_not_become_a_cached_player_miss(player_factory, monkeypatch, error):
    history = []

    def work(args, res, *_):
        history.append(args)
        if len(history) == 1:
            raise error("incomplete object")
        res["ok"] = True

    monkeypatch.setattr(scout, "run", work)
    with pytest.raises(error):
        scout.grade("fixture", 17.5, background=True)
    assert not scout._CONTEXT
    assert scout.grade("fixture", 18.5, background=True)["ok"] is True
    assert len(player_factory) == 2


def test_legitimate_missing_response_expires_after_one_minute(player_factory, monkeypatch):
    import time

    def missing(*a):
        raise LookupError("no such player")

    monkeypatch.setattr(scout, "run", missing)
    assert scout.grade("fixture", 13.5, background=True)["error"] == "no such player"
    assert 0 < scout._CONTEXT["fixture"][0] + scout.CONTEXT_STALE - time.time() <= 60.01
    assert len(player_factory) == 1


@pytest.fixture
def provider(monkeypatch):
    t = [1800000000.0]
    calls = []

    def reply(url, **kwargs):
        calls.append(t[0])
        return SimpleNamespace(status_code=200, json=lambda: {"ok": True})

    monkeypatch.setattr(
        op, "time", SimpleNamespace(time=lambda: t[0], sleep=lambda n: t.__setitem__(0, t[0] + n))
    )
    monkeypatch.setattr(op, "_SESSION", SimpleNamespace(get=reply))
    monkeypatch.setattr(op, "key", lambda: "TEST")
    monkeypatch.setattr(op, "_LAST", [0.0])
    monkeypatch.setattr(op, "_RETRY_AT", 0.0, raising=False)
    return t, calls, reply


@pytest.mark.parametrize(
    "status,header,delay",
    [
        (429, "120", 120),
        (503, "date", 83),
        (429, "invalid", 30),
        (429, None, 30),
        (503, "-1", 30),
        (429, "0", 30),
    ],
)
def test_upstream_backoff_applies_to_both_endpoints(provider, monkeypatch, status, header, delay):
    t, calls, ok = provider
    start = t[0]
    if header == "date":
        header = format_datetime(datetime.fromtimestamp(start + delay, UTC), usegmt=True)
    monkeypatch.setattr(
        op._SESSION,
        "get",
        lambda *a, **kw: SimpleNamespace(status_code=status, headers={"Retry-After": header}),
    )
    with pytest.raises(RuntimeError, match=f"HTTP {status}"):
        op._get("/fixtures")
    monkeypatch.setattr(op._SESSION, "get", ok)
    t[0] = start + delay - 0.1
    with pytest.raises(RuntimeError, match="backoff"):
        op._get("/odds", fixtureId=2)
    assert calls == []
    t[0] = start + delay
    assert op._get("/odds", fixtureId=2) == {"ok": True} and calls == [start + delay]


def test_waiting_call_observes_backoff_before_sending(provider, monkeypatch):
    t, calls, _ = provider
    op._LAST[0] = t[0]

    def activate(delay):
        t[0] += delay
        op._RETRY_AT = t[0] + op.FAIL_RETRY_S

    monkeypatch.setattr(op.time, "sleep", activate)
    with pytest.raises(RuntimeError, match="backoff"):
        op._get("/odds")
    assert not calls


@pytest.mark.parametrize("line", [29, 29.5, 30, 30.5, 31])
def test_cut_correction_changes_diagnostics_and_preserves_scored_chances(line):
    g = grader.grade_leg(_gi(line=line))
    assert g["projection_source"] == "perf-2"
    v = g["value"]
    assert v["fair_line"] == 30.0 and v["edge_kills"] == round(30.0 - line, 1)
    assert v["basis"] == "projected_total_v2"
    for key, threshold, direction in (
        ("more_playable_at_or_below", 0.63, 1),
        ("more_a_minus_at_or_below", 0.68, 1),
        ("less_playable_at_or_above", 0.63, -1),
        ("less_a_minus_at_or_above", 0.68, -1),
    ):
        p = 0 if direction > 0 else 1
        assert grader.p_three(v[key], 30, _pf()["sd"])[p] >= threshold - 1e-6
        assert grader.p_three(v[key] + direction, 30, _pf()["sd"])[p] < threshold + 1e-6


def test_discrete_value_lines_use_the_same_headshot_distribution():
    d = _gi(prop="hs", line=14.5, perf=_pf())
    g = grader.grade_leg(d)
    assert g["dist"]["kind"] == "hs_bb"
    v = g["value"]
    dist = g["dist"]
    pmf = perf.hs_pmf(dist["lam_kills"], dist["scope"], dist["hs_per_kill"], c=dist["c"])
    for key, cut in (("more_playable_at_or_below", 0.63), ("more_a_minus_at_or_below", 0.68)):
        assert sum(p for k, p in pmf.items() if k > v[key]) >= cut
        assert sum(p for k, p in pmf.items() if k > v[key] + 1) < cut
    for key, cut in (("less_playable_at_or_above", 0.63), ("less_a_minus_at_or_above", 0.68)):
        assert sum(p for k, p in pmf.items() if k < v[key]) >= cut
        assert sum(p for k, p in pmf.items() if k < v[key] - 1) < cut
