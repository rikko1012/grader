"""Pacing, partial progress and source failure attribution. No HTTP."""
import json
import time

import pytest

from sports import expansion_collect as phases, expansion_exchanges as prices, net
from sports import kalshi_pace as pace
from sports.tests.test_kalshi_pace_1213 import clock


def limited(clock):
    for offset in (60,120):
        with pytest.raises(net.HttpError) as err:
            clock.call(429)
        assert not err.value.held
        clock.t += offset
        net._HOLD.clear()


def test_two_rejections_limit_recovery_traffic_without_hiding_a_real_answer(clock):
    limited(clock)
    start = clock.t
    for _ in range(4):
        clock.call()
    assert clock.sent[-4:] == [start,start+5,start+10,start+15]
    for host in (pace.HOST, net.KALSHI_PREVIOUS):
        net._LAST.clear()
        with pytest.raises(net.HttpError) as err:
            clock.call(url="https://"+host+"/trade-api/v2/events")
        assert err.value.held and err.value.not_before == start+60
    assert len(clock.sent) == 6
    assert pace.status()["answers_429"] == 2 and pace.status()["deferred"] == 2
    clock.t = start+60
    clock.call()
    assert len(clock.sent) == 7
    clock.t += 600
    for _ in range(5):
        clock.call()
    assert clock.sent[-1] - clock.sent[-5] == 8


def test_off_switch_leaves_hold_and_slow_spacing_in_force(clock,monkeypatch):
    limited(clock)
    monkeypatch.setenv("SCOUT_KALSHI_RECOVERY_1214","0")
    for _ in range(5):
        clock.call()
    assert clock.sent[-1] - clock.sent[-5] == 20
    with pytest.raises(net.HttpError):
        clock.call(429,"360")
    with pytest.raises(net.HttpError) as exc:
        clock.call()
    assert exc.value.held and exc.value.not_before == clock.t+360


def run(directory, monkeypatch, error, cap=6):
    from sports import expansion_sources
    calls=[]
    monkeypatch.setitem(phases.PHASES, "tennis", (("exchanges",cap,15),))
    def read(sport, url, params, **kw):
        calls.append(url)
        if pace.HOST in url:
            raise error
        return []
    monkeypatch.setattr(expansion_sources,"get_json",read)
    return phases.run("tennis", {}, None, directory, time.monotonic()+15)["exchanges"], calls


def test_deferral_is_neither_a_provider_failure_nor_a_quote_refresh(tmp_path, monkeypatch):
    error = net.HttpError(429,"url",held=True,not_before=320)
    info, calls = run(tmp_path,monkeypatch,error)
    assert len(calls) == 3 and info["ok"]==2 and not info["errors"]
    assert info["state"]=="deferred" and info["detail"]["deferred_series"]==4
    assert info["detail"]["local_wait"]["not_before"] == 320 and "failures" not in info["detail"]
    state = json.loads((tmp_path/"exchanges-state.json").read_text())
    assert len(state)==2 and not any(s.startswith("kalshi:") for s in state)
    assert not prices.load(tmp_path)


@pytest.mark.parametrize("cap,state", [(1,"budget"), (6,"partial")])
def test_a_real_429_is_visible_even_when_next_attempt_hits_budget(tmp_path,monkeypatch,cap,state):
    # Ensure Kalshi comes first in the least-recently-visited rotation.
    (tmp_path/"exchanges-state.json").write_text(json.dumps(
        {"poly-series:"+str(k):"2026-01-01T00:00:00Z" for k in prices.POLY_SERIES["tennis"]}))
    info, calls=run(tmp_path,monkeypatch,net.HttpError(429,"url",not_before=320),cap)
    assert len(calls)==min(cap,3) and pace.HOST in calls[0]
    assert info["state"]==state and info["errors"]==["HttpError"]
    assert info["detail"]["failures"][0]["status"]==429
    assert info["detail"]["failures"][0]["held"] is False
    assert "local_wait" not in info["detail"]
    assert info["detail"]["deferred_series"]==3
    assert any(s.startswith("kalshi:") for s in json.loads((tmp_path/"exchanges-state.json").read_text()))


def test_timing_database_failure_is_still_an_error(tmp_path,monkeypatch):
    info, _=run(tmp_path,monkeypatch,net.HttpError(None,"url",held=True,not_before=320))
    assert info["errors"]==["HttpError"] and info["detail"]["failures"][0]["held"]
    assert info["state"]=="partial" and "local_wait" not in info["detail"]
