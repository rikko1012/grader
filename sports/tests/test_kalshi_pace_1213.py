"""Offline transport contract. No provider, token, or player reads."""
from types import SimpleNamespace
import sqlite3

import pytest

from sports import kalshi_pace as pace, expansion_exchanges as prices, net

URL = "https://" + pace.HOST + "/trade-api/v2/events"


@pytest.fixture
def clock(monkeypatch, tmp_path):
    state = SimpleNamespace(t=10000., waits=[], sent=[], directory=tmp_path)
    def sleep(d):
        state.waits.append(d)
        state.t += d
    def call(status=200, retry=None, *, url=URL, tries=3):
        def send():
            state.sent.append(state.t)
            return SimpleNamespace(status_code=status, headers={"Retry-After":retry}, text="")
        return net._request(url, {}, {}, 1, tries, (200,), send)
    state.call = call
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR',str(tmp_path))
    monkeypatch.setenv('SPORTS_KALSHI_SHARED_PACE','1')
    fake = SimpleNamespace(time=lambda:state.t, monotonic=lambda:state.t, sleep=sleep,
                           strftime=pace.time.strftime, gmtime=pace.time.gmtime)
    for m in (net, pace):
        monkeypatch.setattr(m,"time",fake)
    for k in ("_HOLD","_LAST","_N429"):
        monkeypatch.setattr(net,k,{})
    return state


def test_http_no_header_defers_later_series_and_workers_after_one_rejection(clock):
    for attempt, delay in enumerate((60,120,240,240)):
        now = clock.t
        with pytest.raises(net.HttpError) as exc:
            clock.call(429)
        assert exc.value.not_before == now + delay and not exc.value.held
        net._HOLD.clear()
        clock.t += delay - 1
        with pytest.raises(net.HttpError) as exc:
            clock.call()
        assert exc.value.held and exc.value.not_before == clock.t+1
        assert len(clock.sent) == attempt+1 and not clock.waits
        clock.t += 1
    assert net.count_429(pace.HOST) == 4
    assert pace.status()["answers_429"] == 4 and pace.status()["deferred"] == 4
    clock.t += 601
    with pytest.raises(net.HttpError) as exc:
        clock.call(429)
    assert exc.value.not_before == clock.t + 60


def test_shared_spacing_and_other_hosts(clock):
    clock.call()
    net._LAST.clear()
    clock.call()
    assert clock.sent == [10000.,10002.]
    assert pace.status()['admitted'] == 2
    clock.call(url="https://gamma-api.polymarket.com/markets")
    assert clock.sent[-1] == 10002.


@pytest.mark.parametrize("code", (429, 503))
def test_long_retry_after_is_not_shortened(clock, code):
    with pytest.raises(net.HttpError) as exc:
        clock.call(code, '315')
    assert not exc.value.held and exc.value.status == code
    net._HOLD.clear()
    clock.t += 314
    with pytest.raises(net.HttpError) as exc:
        clock.call()
    assert exc.value.held
    assert pace.status()['answers_429'] == int(code == 429)
    assert clock.sent == [10000.]
    clock.t += 1
    clock.call()
    assert clock.sent[-1] == 10315


def test_concurrent_rejection_during_pace_has_priority(clock,monkeypatch):
    clock.call()
    def wait(seconds):
        # Another worker can write while this caller is waiting for a turn.
        clock.t += seconds
        pace.limited(99)
        net._HOLD.clear()
    monkeypatch.setattr(pace.time, 'sleep', wait)
    with pytest.raises(net.HttpError) as exc:
        clock.call()
    assert exc.value.held and exc.value.not_before == 10101.
    assert clock.sent == [10000.]


def test_no_phantom_reservation(clock):
    clock.call()
    with sqlite3.connect(pace._path()) as c:
        c.execute("UPDATE kalshi_gate SET slot=10006")
    with pytest.raises(net.HttpError) as exc:
        clock.call()
    assert exc.value.held and pace.status()["slot"] == 10006
    assert not clock.waits
    assert pace.status()["answers_429"] == 0


def test_kalshi_does_not_use_tennis_budget_on_held_requests(clock):
    kalshi, free = [], []
    def get(url, params):
        if pace.HOST in url:
            kalshi.append(params["series_ticker"])
            raise net.HttpError(429,url)
        free.append(params["series_id"])
        return []
    out = prices.collect("tennis",get,clock.directory,{})
    assert len(kalshi)==1 and out["deferred_series"]==3
    assert len(out["errors"])==1 and out["requests"]==3 and len(free)==2
    prices.collect("tennis",get,clock.directory,{})
    assert len(kalshi)==2 and kalshi[1]!=kalshi[0]


def test_switch_and_unreadable_db(clock,monkeypatch):
    def bad():
        raise sqlite3.OperationalError("busy")
    monkeypatch.setattr(pace,'_path',bad)
    with pytest.raises(net.HttpError) as exc:
        clock.call()
    assert exc.value.held and not clock.sent and pace.status()["state"] == "unavailable"
    monkeypatch.setenv('SPORTS_KALSHI_SHARED_PACE','0')
    clock.call()
    assert len(clock.sent)==1 and pace.status()["state"] == "disabled"


def test_sleeping_process_missed_turn(clock,monkeypatch):
    clock.call()
    def late(seconds):
        clock.t += seconds+4
        with sqlite3.connect(pace._path()) as c:
            c.execute("UPDATE kalshi_gate SET sent_at=?,slot=?", (clock.t-.2,clock.t-.2))
    monkeypatch.setattr(pace.time, 'sleep', late)
    with pytest.raises(net.HttpError) as exc:
        clock.call()
    assert exc.value.held and clock.sent == [10000.]


def test_pending_status_cannot_create_files(clock):
    assert pace.status() == {"state":"pending"}
    assert not pace._path().exists()


@pytest.mark.parametrize("old_host", ["external-api.kalshi.com", "api.elections.kalshi.com"])
@pytest.mark.parametrize("new_first",[True,False])
def test_one_throttle_through_public_api_migration(clock,new_first,old_host):
    old = f"https://{old_host}/trade-api/v2/events"
    current = "https://external-api-read.kalshi.com/trade-api/v2/events"
    assert prices.KALSHI+"/events" == current
    first,second=(current,old) if new_first else (old,current)
    clock.call(url=first)
    with pytest.raises(net.HttpError):
        clock.call(429,"185",url=second)
    assert clock.sent == [10000.,10002.]
    net._HOLD.clear()
    with pytest.raises(net.HttpError) as e:
        clock.call(url=first)
    assert e.value.held and e.value.not_before == 10187.
    assert len(clock.sent)==2
    assert net.count_429("external-api.kalshi.com")==net.count_429("api.elections.kalshi.com")==1
    with sqlite3.connect(pace._path()) as db:
        rows=dict(db.execute("SELECT host,until FROM holds"))
    assert rows["external-api-read.kalshi.com"] == rows["external-api.kalshi.com"] == rows["api.elections.kalshi.com"] == 10187.
    assert net.count_429("external-api-read.kalshi.com") == 1


@pytest.mark.parametrize("legacy", ["external-api.kalshi.com", "api.elections.kalshi.com"])
def test_preexisting_shared_host_cooldown_applies_to_new_endpoint(clock, legacy):
    clock.call(url=URL)
    with sqlite3.connect(pace._path()) as db:
        db.execute("INSERT INTO holds(host,until) VALUES(?,10255)", (legacy,))
    with pytest.raises(net.HttpError) as e:
        clock.call(url="https://external-api-read.kalshi.com/trade-api/v2/events")
    assert e.value.held and e.value.not_before == 10255 and clock.sent==[10000.]


def test_external_hold_keeps_legacy_worker_parked_without_shared_sqlite(clock,monkeypatch):
    monkeypatch.setenv("SPORTS_KALSHI_SHARED_PACE","0")
    net.hold("external-api.kalshi.com",10400)
    with pytest.raises(net.HttpError) as e:
        clock.call(url="https://api.elections.kalshi.com/trade-api/v2/events")
    assert e.value.held and not clock.sent


def test_slow_recovery_after_limit(clock):
    with pytest.raises(net.HttpError):
        clock.call(429)
    clock.t+=61
    clock.call()
    net._LAST.clear()
    clock.call()
    assert clock.sent==[10000,10061,10066]
