"""br-1205: BO3.gg refuses this tool (Cloudflare 403 on every endpoint from ~04:15Z Dec 5). A refused read is answered from
the stored copy when it is at most BO3_STALE_MAX_H old; no copy -> bo3.Refused; one refusal backs the network off; a copy
inside its normal TTL is served exactly as before; the rollback restores the old raise."""
import hashlib
import json
import threading
import time

import pytest

import bo3
import kvstore

EP, PARAMS = "/teams/10049/upcoming", {"x": 1}


def _key(ep=EP, params=PARAMS):
    k = ep + "?" + json.dumps(params or {}, sort_keys=True, default=str)
    return k, hashlib.sha1(k.encode()).hexdigest()


@pytest.fixture(autouse=True)
def _iso(monkeypatch, tmp_path):
    monkeypatch.setattr(kvstore, "DB_PATH", tmp_path / "cache.db")
    monkeypatch.setattr(kvstore, "_local", threading.local())
    monkeypatch.setattr(bo3, "_TMEM", bo3.membudget.BudgetLRU("t", 5))
    monkeypatch.setattr(bo3, "MIN_GAP", 0)
    monkeypatch.setattr(bo3, "ACCESS", dict(bo3.ACCESS, refusals=0, stale_served=0, no_copy=0, backoff_until=0.0,
                                            oldest_stale_h=None, last_ok_at=None, last_refusal_at=None))
    monkeypatch.delenv("BO3_STALE_ON_REFUSAL", raising=False)
    monkeypatch.delenv("BO3_STALE_MAX_H", raising=False)


class Client:
    """BO3._request with a fake network (no aiohttp session, no event-loop plumbing)."""

    def __init__(self, raw, ttl=0.5):
        self.c = bo3.BO3.__new__(bo3.BO3)
        self.c.background, self.c._ttl_now, self.c.requests, self.c._sem = True, ttl, 0, None
        self.calls = 0

        async def _raw(ep, params):
            self.calls += 1
            return raw(ep, params)
        self.c._raw = _raw

    def get(self, ep=EP, params=PARAMS):
        import asyncio
        return asyncio.new_event_loop().run_until_complete(self.c._request(ep, params))


def forbidden(ep, params):
    raise Exception(f"API request to https://api.bo3.gg/api/v1{ep} failed: 403, message='Forbidden'")


def _store(data, age_h):
    kvstore.put("bo3", _key()[1], data, at=time.time() - age_h * 3600)


def test_fresh_copy_served_as_before_without_a_request():
    _store({"results": [1]}, 0.1)
    c = Client(forbidden)
    assert c.get() == {"results": [1]} and c.calls == 0 and bo3.ACCESS["refusals"] == 0


def test_refusal_serves_the_stored_copy_within_the_cap_and_backs_off():
    _store({"results": ["old"]}, 6)                        # past its 0.5 h TTL, inside 48 h
    c = Client(forbidden)
    assert c.get() == {"results": ["old"]} and c.calls == 1
    assert bo3.ACCESS["refusals"] == 1 and bo3.ACCESS["stale_served"] == 1 and bo3.access_status()["refusing"]
    assert c.get() == {"results": ["old"]} and c.calls == 1     # backoff: no second request


def test_no_copy_or_too_old_raises_refused():
    c = Client(forbidden)
    with pytest.raises(bo3.Refused):
        c.get()
    _store({"results": ["ancient"]}, 49)
    with pytest.raises(bo3.Refused):                       # in backoff, copy older than the 48 h cap
        Client(forbidden).get()
    assert bo3.ACCESS["no_copy"] == 2


def test_cap_is_configurable(monkeypatch):
    monkeypatch.setenv("BO3_STALE_MAX_H", "100")
    _store({"results": ["ancient"]}, 49)
    assert Client(forbidden).get() == {"results": ["ancient"]}


def test_rollback_restores_the_old_raise(monkeypatch):
    monkeypatch.setenv("BO3_STALE_ON_REFUSAL", "0")
    _store({"results": ["old"]}, 6)
    with pytest.raises(Exception) as e:
        Client(forbidden).get()
    assert not isinstance(e.value, bo3.Refused) and "403" in str(e.value) and bo3.ACCESS["refusals"] == 0


def test_backoff_ends_and_a_success_is_stored_normally(monkeypatch):
    _store({"results": ["old"]}, 6)
    Client(forbidden).get()
    monkeypatch.setitem(bo3.ACCESS, "backoff_until", time.time() - 1)
    ok = Client(lambda ep, p: {"results": ["new"]})
    assert ok.get() == {"results": ["new"]} and ok.calls == 1 and bo3.ACCESS["last_ok_at"]
    assert kvstore.get("bo3", _key()[1])[1] == {"results": ["new"]}


def test_other_errors_unchanged():
    def boom(ep, p):
        raise Exception("API request failed: 500, message='Server Error'")
    _store({"results": ["old"]}, 6)
    with pytest.raises(Exception) as e:
        Client(boom).get()
    assert "500" in str(e.value) and bo3.ACCESS["refusals"] == 0


def test_upcoming_matches_survives_a_refused_schedule(monkeypatch):
    import cs2_scout

    class B:
        def team_upcoming(self, tid):
            raise bo3.Refused("refused")
    monkeypatch.setattr(cs2_scout, "_slate_raw", lambda b, h: [])
    assert cs2_scout.upcoming_matches(B(), 10049) == []
