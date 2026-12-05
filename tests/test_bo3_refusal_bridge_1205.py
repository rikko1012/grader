"""br-1205: BO3.gg refuses this tool (Cloudflare 403 on every endpoint from ~04:15Z Dec 5). bo3_bridge wraps the BO3 client
from outside (bo3.py / cs2_scout.py stay frozen): a refused read is answered from the stored copy when it is at most
BO3_STALE_MAX_H old; a refused upcoming list with no copy is empty (HLTV schedule fills); otherwise Refused; one refusal backs
the network off; a copy inside its normal TTL is served exactly as before; the rollback restores the old raise."""
import asyncio
import hashlib
import json
import threading
import time

import pytest

import bo3
import bo3_bridge
import kvstore

EP, PARAMS = "/players/donk", {"x": 1}


def _name(ep=EP, params=PARAMS):
    return hashlib.sha1((ep + "?" + json.dumps(params or {}, sort_keys=True, default=str)).encode()).hexdigest()


@pytest.fixture(autouse=True)
def _iso(monkeypatch, tmp_path):
    monkeypatch.setattr(kvstore, "DB_PATH", tmp_path / "cache.db")
    monkeypatch.setattr(kvstore, "_local", threading.local())
    monkeypatch.setattr(bo3, "_TMEM", bo3.membudget.BudgetLRU("t", 5))
    monkeypatch.setattr(bo3, "MIN_GAP", 0)
    monkeypatch.setattr(bo3_bridge, "ACCESS", dict(bo3_bridge.ACCESS, refusals=0, stale_served=0, empty_schedule=0, no_copy=0,
                                                   backoff_until=0.0, oldest_stale_h=None, last_ok_at=None, last_refusal_at=None))
    monkeypatch.delenv("BO3_STALE_ON_REFUSAL", raising=False)
    monkeypatch.delenv("BO3_STALE_MAX_H", raising=False)
    bo3_bridge.install()


class Net:
    def __init__(self, fn):
        self.fn, self.calls = fn, 0


def client(monkeypatch, net, ttl=0.5):
    """A real BO3 instance with install()'s wrappers; only the HTTP call itself (CS2APIClient._make_request) is fake."""
    from cs2api.api import CS2APIClient

    async def fake(self_, ep, params=None):
        net.calls += 1
        return net.fn(ep, params)
    monkeypatch.setattr(CS2APIClient, "_make_request", fake)
    return bo3.BO3(ttl_hours=ttl, background=True)


def get(c, ep=EP, params=PARAMS):
    return c._run(c._request(ep, params))


def forbidden(ep, params):
    raise Exception(f"API request to https://api.bo3.gg/api/v1{ep} failed: 403, message='Forbidden'")


def _store(data, age_h, ep=EP, params=PARAMS):
    kvstore.put("bo3", _name(ep, params), data, at=time.time() - age_h * 3600)


def test_frozen_files_are_not_touched_install_is_idempotent():
    assert bo3.BO3._br1205 is True
    f = bo3.BO3._request
    bo3_bridge.install()
    assert bo3.BO3._request is f


def test_fresh_copy_served_as_before_without_a_request(monkeypatch):
    _store({"r": 1}, 0.1)
    n = Net(forbidden)
    c = client(monkeypatch, n)
    assert get(c) == {"r": 1} and n.calls == 0 and bo3_bridge.ACCESS["refusals"] == 0
    c.close()


def test_refusal_serves_the_stored_copy_within_the_cap_and_backs_off(monkeypatch):
    _store({"r": "old"}, 6)                                # past its 0.5 h TTL, inside 48 h
    n = Net(forbidden)
    c = client(monkeypatch, n)
    assert get(c) == {"r": "old"} and n.calls == 1
    assert bo3_bridge.ACCESS["refusals"] == 1 and bo3_bridge.ACCESS["stale_served"] == 1 and bo3_bridge.status()["refusing"]
    assert get(c) == {"r": "old"} and n.calls == 1          # backoff: no second request
    c.close()


def test_no_copy_or_too_old_raises_refused(monkeypatch):
    c = client(monkeypatch, Net(forbidden))
    with pytest.raises(bo3_bridge.Refused):
        get(c)
    _store({"r": "ancient"}, 49)
    with pytest.raises(bo3_bridge.Refused):
        get(c)
    assert bo3_bridge.ACCESS["no_copy"] == 2
    c.close()


def test_refused_upcoming_list_without_a_copy_is_empty(monkeypatch):
    c = client(monkeypatch, Net(forbidden))
    p = {"filter[matches.status][in]": "upcoming,current", "filter[matches.team_ids][overlap]": 10049}
    assert get(c, "/matches", p) == {"results": []} and bo3_bridge.ACCESS["empty_schedule"] == 1
    c.close()


def test_cap_is_configurable(monkeypatch):
    monkeypatch.setenv("BO3_STALE_MAX_H", "100")
    _store({"r": "ancient"}, 49)
    c = client(monkeypatch, Net(forbidden))
    assert get(c) == {"r": "ancient"}
    c.close()


def test_rollback_restores_the_old_raise(monkeypatch):
    monkeypatch.setenv("BO3_STALE_ON_REFUSAL", "0")
    _store({"r": "old"}, 6)
    c = client(monkeypatch, Net(forbidden))
    with pytest.raises(Exception) as e:
        get(c)
    assert not isinstance(e.value, bo3_bridge.Refused) and "403" in str(e.value) and bo3_bridge.ACCESS["refusals"] == 0
    c.close()


def test_other_errors_unchanged(monkeypatch):
    def boom(ep, p):
        raise Exception("API request failed: 400, message='Bad Request'")
    _store({"r": "old"}, 6)
    c = client(monkeypatch, Net(boom))
    with pytest.raises(Exception) as e:
        get(c)
    assert "400" in str(e.value) and bo3_bridge.ACCESS["refusals"] == 0
    c.close()


def test_success_after_backoff_is_stored_normally(monkeypatch):
    _store({"r": "old"}, 6)
    c = client(monkeypatch, Net(lambda ep, p: {"r": "new"}))
    assert get(c) == {"r": "new"}
    assert kvstore.get("bo3", _name())[1] == {"r": "new"}
    c.close()


def test_install_guard_wraps_the_real_client_network(monkeypatch):
    """The guard install() puts on a real client: in backoff no request reaches the network."""
    bo3_bridge.ACCESS["backoff_until"] = time.time() + 60
    c = bo3.BO3(ttl_hours=0.5, background=True)
    with pytest.raises(bo3_bridge.Refused):
        asyncio.new_event_loop().run_until_complete(c._raw("/players/x", None))
    c.close()
