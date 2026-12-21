"""audit-1215 feeds cluster (LoL side): Retry-After handling and offered sides. No network: every fetch is a fake."""
import email.message
import email.utils
import io
import json
import time
import urllib.error

import pytest

from lol.center import markets, store, worker


@pytest.fixture
def con(tmp_path, monkeypatch):
    monkeypatch.setenv("LOL_CENTER_DB", str(tmp_path / "center.db"))
    c = store.connect()
    yield c
    c.close()


# ------------------------------------------------------------------ #66 LoL center market poll honours Retry-After

def _refused(ra):
    hdrs = email.message.Message()
    if ra is not None:
        hdrs["Retry-After"] = ra

    def fetcher(platform):
        raise urllib.error.HTTPError(markets.URLS[platform], 429, "Too Many Requests", hdrs, io.BytesIO(b""))
    return fetcher


@pytest.mark.parametrize("ra,expect", [("300", 300.0), (None, 0.0)])
def test_lol_market_poll_429_carries_retry_after_into_the_first_backoff(con, ra, expect):
    out = markets.poll(con, "prizepicks", fetcher=_refused(ra))
    assert out["ok"] is False and out["http"] == 429
    assert (out.get("retry_after") or 0.0) == pytest.approx(expect)
    worker.MKT_BACKOFF.clear()
    try:
        worker.market_result("prizepicks", out["ok"], 1000.0, retry_after=out.get("retry_after"))
        assert worker.MKT_BACKOFF["prizepicks"]["next"] == pytest.approx(1000.0 + expect)
        assert worker.market_due("prizepicks", 1000.0) is (expect == 0.0)
    finally:
        worker.MKT_BACKOFF.clear()


def test_lol_market_retry_after_http_date_and_cap():
    later = email.utils.formatdate(time.time() + 240, usegmt=True)
    assert markets._retry_after_s(later) == pytest.approx(240, abs=5)
    assert markets._retry_after_s("soon") is None and markets._retry_after_s(None) is None
    # naive pre-epoch date never raises: None on Windows (OSError), 0.0 on Linux (a past date) - both mean no wait
    assert markets._retry_after_s("Thu, 01 Jan 1960 00:00:00 -0000") in (None, 0.0)
    assert net._retry_after_s("Thu, 01 Jan 1960 00:00:00 -0000") in (None, 0.0)
    worker.MKT_BACKOFF.clear()
    try:
        worker.market_result("underdog", False, 0.0, retry_after=10 ** 6)
        assert worker.MKT_BACKOFF["underdog"]["next"] == worker.MKT_RETRY_AFTER_MAX == 21600   # only a garbage value is cut
    finally:
        worker.MKT_BACKOFF.clear()


def test_lol_market_retry_after_over_ten_minutes_is_waited_in_full():
    worker.MKT_BACKOFF.clear()
    try:
        worker.market_result("prizepicks", False, 1000.0, retry_after=1800)
        assert worker.MKT_BACKOFF["prizepicks"]["next"] == pytest.approx(1000.0 + 1800)   # not shortened to MKT_BACKOFF_MAX
        assert not worker.market_due("prizepicks", 1000.0 + 1799) and worker.market_due("prizepicks", 1000.0 + 1800)
        for _ in range(8):                                                     # failure backoff alone stays capped at 600
            worker.market_result("underdog", False, 0.0)
        assert worker.MKT_BACKOFF["underdog"]["next"] == worker.MKT_BACKOFF_MAX == 600
    finally:
        worker.MKT_BACKOFF.clear()


def test_lol_market_success_after_a_refusal_has_no_retry_after(con):
    markets.poll(con, "underdog", fetcher=_refused("300"))
    body = {"over_under_lines": [], "appearances": [], "players": [], "games": []}
    out = markets.poll(con, "underdog", fetcher=lambda p: (200, json.dumps(body).encode()))
    assert "retry_after" not in out


# ------------------------------------------------------------------ #36 lol/net never retries a 429 inside a long cooldown

from lol import net  # noqa: E402

_REAL_SEND = net._send            # captured at collection, before conftest swaps it for the offline stub


class _Resp:
    def __init__(self, status, ra=None):
        self.status_code, self.text = status, ""
        self.headers = {"Retry-After": ra} if ra is not None else {}


class _Sess:
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), 0

    def request(self, method, url, **k):
        self.calls += 1
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


@pytest.fixture
def naps(monkeypatch, tmp_path):
    """Every sleep is recorded (nothing really sleeps) and advances one fake clock that the shared feed gate (live
    default ON) also reads, so a Retry-After hold the gate records ends exactly when net's own wait does."""
    import feedgate
    out, clock = [], [time.time()]

    def nap(s):
        out.append(s)
        clock[0] += max(0.0, s)
    monkeypatch.setattr(net.time, "sleep", nap)
    g = feedgate.Gate(tmp_path / "gate-request-holds.db", "web", clock=lambda: clock[0], sleep=nap)
    monkeypatch.setattr(net, "_gate", lambda host: g if feedgate.gated(host) else None)
    return out


@pytest.mark.parametrize("ra,expect", [("300", 300.0), (None, None), ("soon", None)])
def test_lol_net_429_without_a_short_retry_after_is_raised_at_once(naps, ra, expect):
    s = _Sess(_Resp(429, ra))
    with pytest.raises(net.HttpError) as e:
        _REAL_SEND("get", "https://partner-api.prizepicks.com/projections", sess=s)
    assert s.calls == 1 and e.value.status == 429 and e.value.retry_after == expect
    assert not [x for x in naps if x >= 2]                                   # no retry pause was taken


def test_lol_net_429_with_a_short_retry_after_waits_it_then_retries(naps):
    s = _Sess(_Resp(429, "7"), _Resp(200))
    r = _REAL_SEND("get", "https://partner-api.prizepicks.com/projections", sess=s)
    assert r.status_code == 200 and s.calls == 2 and 7 in naps


def test_lol_net_5xx_retries_are_unchanged(naps):
    s = _Sess(_Resp(503), _Resp(502), _Resp(200))
    assert _REAL_SEND("get", "https://lolesports.example/x", sess=s).status_code == 200
    assert s.calls == 3 and [x for x in naps if x >= 2] == [2, 4]


# ------------------------------------------------------------------ #48 LoL CLI line reader: a suspended Underdog side is not offered

def test_lol_cli_ud_parse_skips_suspended_options():
    import copy
    from lol import lines
    from lol.tests.conftest import fixture
    body = fixture("underdog_lol_2026-10-17.json")
    before = {r["id"]: r for r in lines.ud_parse(body)}
    both = [k for k, r in before.items() if r["over_available"] and r["under_available"]]
    assert both
    b2 = copy.deepcopy(body)
    ln = next(x for x in b2["over_under_lines"] if f"ud:{x.get('id')}" == both[0])
    for o in ln["options"]:
        if o.get("choice") == "lower":
            o["status"] = "suspended"
    after = {r["id"]: r for r in lines.ud_parse(b2)}
    r = after[f"ud:{ln['id']}"]
    assert r["over_available"] is True and r["under_available"] is False and r["mult_under"] is None
    assert {k: v for k, v in after.items() if k != r["id"]} == {k: v for k, v in before.items() if k != r["id"]}
