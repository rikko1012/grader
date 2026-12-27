"""The exact byte boundary and 150 ms cutoff apply even to a repriced skater."""
from types import SimpleNamespace

import pytest

from sports.new_sports import member, nhl_pending
from sports.tests.test_nhl_pending_warm_1226 import ASOF, _queue


@pytest.mark.parametrize("extra", [-1, 0, 1])
@pytest.mark.parametrize("text", ["AAA", "Montréal", "🏒", 'quote"\\\n'])
def test_pending_order_independent_length_matches_canonical_wire(extra, text, monkeypatch):
    task, events, players, boxes = _queue()
    task.observe(players[0]["id"], boxes, events, players, ASOF, {}, float("inf"))
    doc = {"rows": [{"row_id": "already", "z": text, "a": 1.23}],
           "counts": {}, "research_prices": {"x": ["ä", {text: [1, 2, None]}]}}
    # Same per-field reserve and separators as the publisher before the optimization.
    size = lambda x: len(member._canon(x).encode("utf-8"))  # noqa: E731
    required = 512 + sum(size(k) + 4 for k in doc)
    required += size(doc["rows"][0]) + 1 + size(doc["counts"]) + size(doc["research_prices"])
    required += size(task.done[0]) + 1
    monkeypatch.setattr(member, "_canon", lambda *a: pytest.fail("publisher is sorting a board again"))
    task.publish(doc, 20, required + extra)
    assert len(doc["rows"]) == 1 + int(extra >= 0)
    if extra >= 0:
        assert doc["rows"][-1] is task.done[0]
        assert doc["counts"]["nhl_pending_logs"] == 1


def test_optional_publish_stops_at_deadline(monkeypatch):
    task, events, players, boxes = _queue()
    task.observe(players[0]["id"], boxes, events, players, ASOF, {}, float("inf"))
    doc = {"rows": [{"row_id": str(i)} for i in range(34)], "counts": {}}
    ticks = iter([100., 100.01, 100.15])
    monkeypatch.setattr(nhl_pending, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    task.publish(doc, 100, member.MAX_BYTES)
    assert len(doc["rows"]) == 34 and not doc["counts"]


def test_invalid_values_refuse_the_optional_publisher():
    task, events, players, boxes = _queue()
    task.observe(players[0]["id"], boxes, events, players, ASOF, {}, float("inf"))
    doc = {"rows": [], "counts": {"num": float("nan")}}
    with pytest.raises(ValueError):
        task.publish(doc, 100, member.MAX_BYTES)
    assert not doc["rows"]
