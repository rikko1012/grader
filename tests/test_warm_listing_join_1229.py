"""One background grade may pick up an already-running replacement for an ending list."""
import threading
from types import SimpleNamespace

import pytest

import background_turn
import smoke_ns
import workspace_listings as wl
import workspace_ready as ready


@pytest.mark.parametrize("league", ["nba", "nfl"])
@pytest.mark.parametrize("case", ["replace", "retire", "expired", "expired_at_finish", "proof", "timeout",
                                 "different_gen", "foreground", "discovery", "nested", "off", "headroom",
                                 "wrong_key", "cold", "clock_after", "already_published"])
def test_only_ready_warm_pass_joins_exact_active_listing(monkeypatch, league, case):
    now = [100.]
    monkeypatch.setattr(wl, "time", SimpleNamespace(time=lambda:now[0]))
    monkeypatch.setattr(ready, "time", SimpleNamespace(time=lambda:now[0]))
    monkeypatch.setenv("SCOUT_PERIOD_LISTINGS", "1")
    monkeypatch.setenv("SCOUT_WARM_LISTING_JOIN_1229", "0" if case == "off" else "1")
    monkeypatch.setattr(ready, "_BEHIND", SimpleNamespace(on=case != "foreground", check_listing=True))
    monkeypatch.setattr(ready, "STATS", dict(ready.STATS))
    monkeypatch.setattr(background_turn, "discovering", lambda:case=="discovery")
    monkeypatch.setattr(background_turn.LOCAL, "building", case=="nested", raising=False)
    calls, waited = [], []
    old = dict(gen=7, at=94., stop=110.)
    if case == "expired":
        old["stop"] = now[0]
    elif case in ("headroom", "proof"):
        old["stop"] = now[0] + 80.
        if case == "proof":
            old["proof_until"] = now[0] + 8.
    fresh = dict(gen=7, at=100., stop=170.)
    monkeypatch.setattr(wl, "LIVE", {} if case == "cold" else {league:old})
    key = ("ws_period_listings", league, 7) + ((100.,) if case == "expired" else ())
    lock = threading.Lock()
    def join(left):
        assert not lock.locked()
        assert 0 < left <= 2
        waited.append(left)
        if case == "timeout":
            return False
        if case == "different_gen":
            fresh["gen"] += 1
        if case == "clock_after":
            now[0] = 101.
            fresh["at"] = 102.
        if case == "expired_at_finish":
            now[0] = fresh["stop"]
        wl.LIVE[league] = None if case == "retire" else fresh
        return True

    def shared(k, make, ttl):
        calls.append(k)
        if case == "already_published":
            wl.LIVE[league] = fresh
        return (200, b"")
    # A distinct namespace must not accidentally wait for the production key.
    monkeypatch.setattr(smoke_ns, "shared_key", lambda k:("test_ns",)+k)
    flight = key if case == "wrong_key" else smoke_ns.shared_key(key)
    srv = SimpleNamespace(shared=shared, _INFLIGHT={flight: SimpleNamespace(wait=join)}, _RG=lock)
    result = wl.view(srv, league, {"gen":7})
    assert calls == [key]
    if case in ("replace", "expired", "proof", "already_published"):
        assert result is fresh
    elif case in ("retire", "expired_at_finish", "different_gen", "cold", "clock_after"):
        assert result is None
    else:
        assert result is old
    assert len(waited) == int(case in ("replace", "retire", "expired", "expired_at_finish",
                                       "proof", "timeout", "different_gen", "clock_after"))
    assert old["at"] == 94. and old["stop"] <= 180.
