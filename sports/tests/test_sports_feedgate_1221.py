"""feeds-noblock-1221 (sports): PrizePicks / Underdog / gamma reads go through ONE gate shared by every sports process (the
expansion request-holds.db): a 403 / 429 holds every poller, the same endpoint + params is read once and shared, and a
hold the soccer / tennis code already wrote there is honoured. No network: the session is a fake."""
import json
import sqlite3
import time

import pytest

import feedgate
from sports import config, net

_REAL_GET = net.get              # captured at collection, before conftest swaps it for the offline stub
UD_URL = "https://api.underdogfantasy.com/v1/over_under_lines"
PP_URL = "https://partner-api.prizepicks.com/projections"


class _Resp:
    def __init__(self, status=200, body=b'{"over_under_lines": []}', ra=None):
        self.status_code, self.content = status, body
        self.headers = {"Retry-After": ra} if ra else {}
        self.text = body.decode()

    def json(self):
        return json.loads(self.content)


class _Sess:
    def __init__(self, *answers):
        self.answers, self.sent = list(answers), []

    def get(self, url, params=None, **k):
        self.sent.append((url, dict(params or {})))
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


@pytest.fixture
def gate_on(monkeypatch, tmp_path):
    monkeypatch.setenv("FEEDGATE", "1")
    monkeypatch.delenv("FEEDGATE_DB", raising=False)
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path / "expansion"))
    monkeypatch.setenv("FEEDGATE_GAP_PP", "0")
    monkeypatch.setenv("FEEDGATE_GAP_UD", "0")
    monkeypatch.setattr(net, "_wait", lambda host: None)
    feedgate._GATES.clear()
    yield tmp_path / "expansion" / "request-holds.db"
    feedgate._GATES.clear()


def test_identical_reads_from_two_pollers_share_one_request(gate_on, monkeypatch):
    s = _Sess(_Resp())
    monkeypatch.setattr(net, "session", lambda: s)
    a = _REAL_GET(UD_URL, params={"sport_id": "CBB"}).json()            # e.g. new-sports Underdog
    b = _REAL_GET(UD_URL, params={"sport_id": "CBB"}).json()            # e.g. another job, same endpoint
    assert a == b and len(s.sent) == 1
    _REAL_GET(UD_URL, params={"sport_id": "WNBA"})                       # another endpoint: its own read
    assert len(s.sent) == 2


def test_the_store_is_the_existing_sports_request_holds_db(gate_on, monkeypatch):
    s = _Sess(_Resp())
    monkeypatch.setattr(net, "session", lambda: s)
    _REAL_GET(UD_URL, params={"sport_id": "NHL"})
    assert gate_on.exists() and gate_on.parent.name == "expansion"
    with sqlite3.connect(gate_on) as con:
        assert con.execute("SELECT COUNT(*) FROM feedgate_sends WHERE host = 'api.underdogfantasy.com'").fetchone()[0] == 1


def test_a_403_holds_every_sports_poller_of_that_host(gate_on, monkeypatch):
    s = _Sess(_Resp(403, b"denied"))
    monkeypatch.setattr(net, "session", lambda: s)
    with pytest.raises(net.HttpError) as e:
        _REAL_GET(UD_URL, params={"sport_id": "CFB"})
    assert e.value.status == 403 and len(s.sent) == 1
    with pytest.raises(net.HttpError) as e:
        _REAL_GET(UD_URL, params={"sport_id": "NHL"}, share_s=0)
    assert e.value.held and e.value.not_before > time.time() + 200 and len(s.sent) == 1   # nothing sent


def test_a_hold_written_by_the_soccer_code_is_honoured(gate_on, monkeypatch):
    """expansion_sources writes PrizePicks Retry-After holds into holds(host, until): the gate reads the same rows."""
    gate_on.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(gate_on) as con:
        con.execute("CREATE TABLE IF NOT EXISTS holds (host TEXT PRIMARY KEY, until REAL NOT NULL)")
        con.execute("INSERT INTO holds VALUES ('partner-api.prizepicks.com', ?)", (time.time() + 900,))
    s = _Sess(_Resp(200, b'{"data": []}'))
    monkeypatch.setattr(net, "session", lambda: s)
    with pytest.raises(net.HttpError) as e:
        _REAL_GET(PP_URL, params={"league_id": 3}, timeout=5)
    assert e.value.held and s.sent == []


def test_a_short_shared_hold_is_waited_out_inside_the_call_budget(gate_on, monkeypatch):
    feedgate.gate("sports", fallback=gate_on).hold("api.underdogfantasy.com", time.time() + 0.3)
    s = _Sess(_Resp())
    monkeypatch.setattr(net, "session", lambda: s)
    assert _REAL_GET(UD_URL, params={"sport_id": "VAL"}).status_code == 200 and len(s.sent) == 1


def test_rollback_sends_exactly_as_before(gate_on, monkeypatch):
    monkeypatch.setenv("FEEDGATE", "0")
    s = _Sess(_Resp())
    monkeypatch.setattr(net, "session", lambda: s)
    for _ in range(3):
        _REAL_GET(UD_URL, params={"sport_id": "CBB"})
    assert len(s.sent) == 3 and not gate_on.exists()


def test_other_hosts_are_untouched(gate_on, monkeypatch):
    s = _Sess(_Resp())
    monkeypatch.setattr(net, "session", lambda: s)
    for _ in range(2):
        _REAL_GET("https://site.api.espn.com/apis/x", params={"a": 1})
    assert len(s.sent) == 2 and config.DATA_DIR


def test_a_429_without_retry_after_is_not_sent_into_again(gate_on, monkeypatch):
    s = _Sess(_Resp(429, b"slow down"), _Resp())
    monkeypatch.setattr(net, "session", lambda: s)
    monkeypatch.setattr(net.time, "sleep", lambda x: None)
    with pytest.raises(net.HttpError) as e:
        _REAL_GET(UD_URL, params={"sport_id": "ESPORTS"}, share_s=0)
    assert e.value.status == 429 and len(s.sent) == 1
    with pytest.raises(net.HttpError) as e:
        _REAL_GET(UD_URL, params={"sport_id": "ESPORTS"}, share_s=0)
    assert e.value.held and e.value.not_before > time.time() + 50 and len(s.sent) == 1


def test_tight_budget_reads_never_wait_on_the_gate(gate_on, monkeypatch):
    """Soccer / tennis PrizePicks reads run with budget=[0.0] (new-sports with [5.0]): a gate hold another process set
    fails them at once (nothing sent, no sleep), and the gate adds no PrizePicks gap of its own in this service (the
    existing 3 s shared pace already spaces every sports PrizePicks send)."""
    from sports import expansion_sources
    monkeypatch.delenv("FEEDGATE_GAP_PP", raising=False)
    naps = []
    monkeypatch.setattr(time, "sleep", lambda s: naps.append(s))
    g = feedgate.gate("sports", fallback=gate_on)
    assert feedgate.gap_s("partner-api.prizepicks.com", "sports") == 0.0
    for _ in range(5):
        g.before("partner-api.prizepicks.com")
    assert naps == []
    g.after("partner-api.prizepicks.com", 403)                         # e.g. the NBA / NFL read was refused
    s = _Sess(_Resp(200, b'{"data": []}'))
    monkeypatch.setattr(net, "session", lambda: s)
    for budget in ([0.0], [5.0]):
        with pytest.raises(net.HttpError) as e:
            expansion_sources.pp_consumer_read("soccer", PP_URL, lambda: _REAL_GET(PP_URL, params={"league_id": 82}),
                                               budget=budget)
        assert e.value.held
    assert s.sent == [] and not [x for x in naps if x > 0]
