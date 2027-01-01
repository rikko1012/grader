"""A shared provider turn precedes, but does not consume, the network budget."""
from types import SimpleNamespace

import pytest
import requests

import workspace_desk_kalshi as desk
from tests.test_desk_kalshi_0101 import NOW, Response


@pytest.mark.parametrize("network,ending,stamp,outcome", [
    (0.02, 0., NOW+4, "ok"),
    (3.10, 0., NOW+4, "timeout"),
    (.2, 2.9, NOW+4, "timeout"),
    (.1, 0., NOW-28, "stale"),
])
def test_queue_wait_does_not_expire_fast_read_or_renew_stale_receipt(monkeypatch, network, ending, stamp, outcome):
    elapsed, sent = [0.], []
    now = lambda: NOW + elapsed[0]
    def reserve(t):
        assert t == NOW
        elapsed[0] += 4.
    monkeypatch.setattr(desk, "_BUDGET", SimpleNamespace(reserve=reserve))
    monkeypatch.setattr(desk, "time", SimpleNamespace(monotonic=lambda: elapsed[0]))
    class Source(Response):
        def iter_content(self, n):
            yield from super().iter_content(n)
            elapsed[0] += ending
    reply = Source({"markets": [{"id": "a"}]}, stamp)
    def read(url, **kw):
        assert kw["timeout"] == 3 and kw["stream"] is True
        sent.append(elapsed[0])
        elapsed[0] += network
        return reply
    def receive():
        return desk._read(read, now, "/markets", {}, "markets", 2048, 30)
    if outcome == "ok":
        assert receive() == ([{"id": "a"}], stamp)
    elif outcome == "timeout":
        with pytest.raises(requests.Timeout):
            receive()
    else:
        with pytest.raises(requests.RequestException, match="expired"):
            receive()
    assert sent == [4.] and reply.closed
