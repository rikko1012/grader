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
    worker.MKT_BACKOFF.clear()
    try:
        worker.market_result("underdog", False, 0.0, retry_after=10 ** 6)
        assert worker.MKT_BACKOFF["underdog"]["next"] == worker.MKT_BACKOFF_MAX      # bounded like the failure backoff
    finally:
        worker.MKT_BACKOFF.clear()


def test_lol_market_success_after_a_refusal_has_no_retry_after(con):
    markets.poll(con, "underdog", fetcher=_refused("300"))
    body = {"over_under_lines": [], "appearances": [], "players": [], "games": []}
    out = markets.poll(con, "underdog", fetcher=lambda p: (200, json.dumps(body).encode()))
    assert "retry_after" not in out
