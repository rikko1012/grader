"""Regression: cached CBB board retained a three-hour-old projection after the card rejected it."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
import json
from types import SimpleNamespace

import pytest

import league_ready
import server
import workspace_newsports as wn
from tests.test_new_sports_prices_1226_web import fixture as ladder
from tests.test_workspace_all_sports import env  # noqa: F401
from tests.test_workspace_newsports_1211 import SW, ns, offer, publish  # noqa: F401

PP = "prizepicks"


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def example(ns, monkeypatch, clock="forecast", *, on=True):
    sport = "cbb"
    monkeypatch.setenv(SW[sport], "1")
    monkeypatch.setenv("SCOUT_NS_CLOCK_1228", "1" if on else "0")
    publish(ns, monkeypatch, sport, [offer(sport, "one"), offer(sport, "two")])
    doc, _ = wn.remote.call(server, "/api/sports/newsports/board", {"sport": sport})
    assert len(doc["rows"]) == 2
    now = wn._ts(doc["built_at"]) + .5
    end = int(now) + 4
    row = doc["rows"][0]
    if clock == "forecast":
        row["join"]["forecast_confirmed_at"] = iso(end - wn.FORECAST_MAX_AGE_S)
    elif clock == "evidence":
        row["join"]["source_checked_at"] = iso(end - wn.SOURCE_MAX_AGE_S)
    elif clock == "lock":
        row["source_lock"] = iso(end)
    else:
        row["join"]["expires_at"] = iso(end)
    monkeypatch.setattr(wn.remote, "call", lambda *a, **kw: (deepcopy(doc), "worker-id"))
    sim = SimpleNamespace(now=now)
    monkeypatch.setattr(wn, "time", SimpleNamespace(time=lambda: sim.now))
    snap = wn.snapshot(server, sport)
    assert snap and len(snap["index"]) == 2
    return doc, sim, end, snap


@pytest.mark.parametrize("clock", ["forecast", "evidence", "lock", "price"])
def test_one_clock_for_uncompressed_board_ready_answers_and_open_card(ns, monkeypatch, clock):
    doc, sim, end, first = example(ns, monkeypatch, clock)
    key, keep = list(first["index"])
    initial = json.loads(first["body"])
    assert first["price_due"] == league_ready._hard("cbb", first) == end
    assert wn._ts(initial["records"][0]["offer"]["expires_at"]) == end
    assert wn._ts(initial["records"][1]["offer"]["expires_at"]) > end
    sim.now = end - .1
    assert wn.snapshot(server, "cbb") is first
    assert wn.line_doc(server, "cbb", *key)[0] == 200
    sim.now = end
    # A card may be opened while a different request still holds the old body.
    assert wn.line_doc(server, "cbb", *key, snap=first)[0] == 404
    with ThreadPoolExecutor(max_workers=4) as pool:
        got = list(pool.map(lambda _: wn.snapshot(server, "cbb"), range(12)))
    current = got[0]
    assert all(s is current for s in got)
    assert current is not first and current["etag"] is None
    assert server._RESULTS[("ws_newsports", "cbb")][2] is current["body"]
    assert list(current["index"]) == [keep]
    assert [i for ids in current["props"].values() for i in ids] == [keep]
    data = json.loads(current["body"])
    assert data["records"] == initial["records"][1:]
    assert data["coverage"]["current_offers"] == data["coverage"]["with_history"] == 1
    assert data["feeds"][PP]["state"] == "ok"
    assert current["at"] == first["at"] and current["built_at"] == first["built_at"]
    assert wn.line_doc(server, "cbb", *keep)[0] == 200
    assert wn.line_doc(server, "cbb", *key)[0] == 404
    sim.now = first["built_at"] + wn.SNAPSHOT_MAX_AGE_S
    assert wn.snapshot(server, "cbb") is None


def test_boundaries_do_not_overwrite_a_newer_answer(ns, monkeypatch):
    doc, sim, end, first = example(ns, monkeypatch)
    key = ("ws_newsports", "cbb")
    old = server._RESULTS[key]
    server._RESULTS[key] = (*old[:2], b"replacement", *old[3:])
    sim.now = end
    assert len(wn._retire_quotes(server, "cbb")["index"]) == 1
    assert server._RESULTS[key][2] == b"replacement"


def test_quote_only_and_alternate_end_independently(ns, monkeypatch):
    _, rid, other, now = ladder(monkeypatch)
    snap = wn.snapshot(server, "nhl")
    assert snap["price_due"] == now + 40
    assert snap["index"][(PP, other)]["until"] == now + 40
    assert snap["index"][(PP, rid)]["until"] == snap["built_at"] + wn.SNAPSHOT_MAX_AGE_S
    monkeypatch.setattr(wn, "time", SimpleNamespace(time=lambda: now + 40))
    new = wn.snapshot(server, "nhl")
    assert list(new["index"]) == [(PP, rid)] and not new["coverage"]["with_history"]
    assert wn.line_doc(server, "nhl", PP, other)[0] == 404
    assert wn.line_doc(server, "nhl", PP, rid)[0] == 200


def test_rollback_preserves_original_wire_shape(ns, monkeypatch):
    _, _, _, snap = example(ns, monkeypatch, on=False)
    assert "price_due" not in snap
    assert all("until" not in row for row in snap["index"].values())
    assert all("expires_at" not in r["offer"] for r in json.loads(snap["body"])["records"])
