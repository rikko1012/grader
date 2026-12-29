"""The actual shared caches must publish fresh inventory before the next background grade."""
import gzip
import threading
from types import SimpleNamespace

import pytest

import server
import workspace_listings as wl
import workspace_ready as ready
from tests.test_listing_source_turn_1229 import scene  # noqa: F401


@pytest.mark.parametrize("lg", ["nba", "nfl"])
@pytest.mark.parametrize("case", ["fresh", "empty", "cross_stop", "no_change"])
def test_ending_price_list_and_raw_source_refresh_together(scene, monkeypatch, lg, case):
    p = scene
    parent, source = ("ws_period_listings", lg, 3), ("ws_period_listings", lg, "source")
    old = gzip.compress(wl._dump({"books": [], "version": "old"}))
    wl._SOURCES[lg] = "old", old
    start = p.now
    previous = wl.LIVE[lg] = dict(gen=3, tag="old", at=start-30, body=b"old", full_at=start-30,
                                  limit=start+6, stop=start+6, hold=start+6)
    server._RESULTS[parent] = p.stale(b"")
    server._RESULTS[source] = p.stale(old)
    monkeypatch.setattr(ready, "time", wl.time)
    monkeypatch.setattr(ready, "STATS", dict(ready.STATS))
    monkeypatch.setattr(ready, "_BEHIND", SimpleNamespace(on=True, check_listing=True))
    monkeypatch.setenv("SCOUT_WARM_LISTING_JOIN_1229", "1")
    monkeypatch.setenv("SCOUT_LISTING_SOURCE_JOIN_1229", "1")
    waits = []

    class Finished(threading.Event):
        def wait(self, timeout):
            waits.append(timeout)
            assert 0 < timeout <= 2. and len(p.queue) == 1
            p.pump()
            return self.is_set()

    def get(srv, path, query, etag, timeout):
        assert (query, etag, timeout) == (dict(league=lg, part="inventory"), "old", 2)
        p.runs.append("read")
        return (wl.core._NOT_MODIFIED, "old") if case == "no_change" else ({"books": [], "version": "new"}, "new")

    def merge(sport, snap, doc, at):
        p.runs.append(doc["version"])
        if case == "empty":
            return None
        if case == "cross_stop":
            p.now += 1
        return dict(gen=snap["gen"], body=doc["version"].encode(), at=at, stop=at+(1 if case == "cross_stop" else 180))

    monkeypatch.setattr(server.threading, "Event", Finished)
    monkeypatch.setattr(wl.core, "call", get)
    monkeypatch.setattr(wl, "build", merge)
    result = wl.view(server, lg, {"gen":3})
    assert len(waits) == 1 and not p.queue and not server._INFLIGHT
    assert p.runs == (["read"] if case == "no_change" else ["read", "new"])
    assert previous["stop"] == start+6
    if case == "fresh":
        assert result["body"] == b"new"
    elif case == "no_change":
        assert result["body"] == b"old" and result["stop"] == previous["stop"]
    else:
        assert result is None
