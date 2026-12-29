"""The exact byte boundary and 150 ms cutoff apply even to a repriced skater."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from sports.new_sports import member, nhl_pending, price_options
from sports.tests.test_nhl_pending_warm_1226 import ASOF, _queue
from sports.tests.test_pp_nhl_period_research_1226 import NOW, QUOTED, item, offer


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


def _priced(monkeypatch, rows=1):
    for flag in ("SCOUT_RESEARCH_1220", "SCOUT_PP_LADDERS", "SCOUT_PP_PERIOD_PRICES"):
        monkeypatch.setenv(flag, "1")
    task, events, players, boxes = _queue()
    task.observe(players[0]["id"], boxes, events, players, ASOF, {}, float("inf"))
    base = [dict(row_id=str(i), offer=offer(offer_id=str(i), scope="full_game", player="Montréal 🏒"))
            for i in range(rows)]
    doc = dict(sport="nhl", rows=base, counts={"nhl_pp_logs": 0},
               feeds={"prizepicks": dict(state="ok", at=QUOTED)})
    block = dict(sport="nhl", platform="prizepicks", seen=QUOTED, main={}, other=[item(offer())],
                 period=dict(received=2, prices=2, groups=1, rejected=0, capacity=0, unavailable=0))
    return task, doc, {"prizepicks": block}


@pytest.mark.parametrize("rows", [0, 3])
@pytest.mark.parametrize("extra", [-1, 0, 1])
def test_priced_size_preserves_pending_wire_boundary(monkeypatch, rows, extra):
    task, doc, sources = _priced(monkeypatch, rows)
    measured = []

    def publish(consume):
        assert doc["pp_period_prices"]["sent"] == 2
        assert doc["research_prices"]["prizepicks"]["other"]
        original = deepcopy(doc)
        required = (member._size(doc) + 2 * len(doc) - (2 if rows else 3)
                    + 512 + member._size(task.done[0]) + 1)
        task.publish(original, 100, required + extra)
        task.publish(doc, 100, required + extra, priced_size=consume)
        assert doc == original
        assert len(doc["rows"]) == rows + int(extra >= 0)
        assert consume(doc) is None
        measured.append(True)

    price_options.attach(doc, sources, NOW, member.MAX_BYTES, nhl_publish=publish)
    assert measured


@pytest.mark.parametrize("fault", ["replaced", "extra", "reordered", "new_row", "edited", "new_prices", "expired"])
def test_price_measurement_is_one_build_only(monkeypatch, fault):
    task, doc, sources = _priced(monkeypatch, 3)
    saved = []

    def check(consume):
        saved.append(consume)
        if fault == "expired":
            return
        if fault == "extra":
            doc["other"] = "new data"
        if fault == "reordered":
            doc["rows"].reverse()
        if fault == "new_row":
            doc["rows"][1] = dict(doc["rows"][1], payload="extra")
        if fault == "edited":
            doc["rows"][1]["payload"] = "extra"
        if fault == "new_prices":
            doc["research_prices"] = {}
        assert consume(dict(doc) if fault == "replaced" else doc) is None

    price_options.attach(doc, sources, NOW, member.MAX_BYTES, nhl_publish=check)
    doc["rows"][0]["payload"] = "x" * 5000
    task.publish(doc, 50, 5000, priced_size=saved[0])
    assert len(doc["rows"]) == 3


@pytest.mark.parametrize("case", ["fast", "timeout", "duplicate", "locked", "full"])
def test_priced_publisher_skips_only_the_recount(monkeypatch, case):
    task, doc, sources = _priced(monkeypatch, 96)
    pending = task.done[0]
    if case == "duplicate":
        doc["rows"][0]["row_id"] = pending["row_id"]
    if case == "locked":
        doc["rows"][0].update(offer=pending["offer"], source_lock=QUOTED)
    initial = deepcopy(doc["rows"])
    def publish(consume):
        # A second scan of 96 rows crosses the 150ms deadline. A completed
        # price pass has already paid that cost and can use the same bytes.
        ticks = iter([10., 10.2 if case == "timeout" else 10.02, 10.2])
        monkeypatch.setattr(nhl_pending, "time", SimpleNamespace(monotonic=lambda: next(ticks, 10.2)))
        task.publish(doc, 96 if case == "full" else 100, member.MAX_BYTES, priced_size=consume)
    price_options.attach(doc, sources, NOW, member.MAX_BYTES, nhl_publish=publish)
    assert doc["rows"] == initial + ([pending] if case == "fast" else [])


def test_failed_price_pass_cannot_offer_a_measurement(monkeypatch):
    task, doc, sources = _priced(monkeypatch)
    def broken(*args, **kwargs):
        doc["counts"]["partial"] = True
        raise ValueError("incomplete ladder")
    monkeypatch.setattr(price_options, "_extras", broken)
    price_options.attach(doc, sources, NOW, member.MAX_BYTES,
                         nhl_publish=lambda _: pytest.fail("used a failed pass"))
    assert doc["counts"]["partial"] is True
    task.publish(doc, 100, member.MAX_BYTES)
    assert doc["counts"]["nhl_pending_logs"] == 1


def test_worker_publishes_verified_games_without_second_board_pass(tmp_path, monkeypatch):
    from sports.tests.test_nhl_fresh_history_1228 import pending_worker
    from sports.tests.test_nhl_refresh_1228 import ENV
    from sports.tests.test_nhl_pending_form_1226 import NOW as worker_now
    _, _, sources = _priced(monkeypatch)
    read, publish = member.read_offers, nhl_pending.Pending.publish
    calls = []

    def with_prices(root, sport, now, counts, feeds, price_sources):
        offers = read(root, sport, now, counts, feeds, price_sources)
        feeds["prizepicks"] = {"state": "ok", "at": QUOTED}
        price_sources.update(sources)
        return offers

    def observe(task, doc, max_rows, max_bytes, *, priced_size=None):
        calls.append(bool(priced_size))
        if priced_size:
            size = member._size(doc)
            take = priced_size
            def verified(board):
                value = take(board)
                assert value == size
                return value
            priced_size = verified
        publish(task, doc, max_rows, max_bytes, priced_size=priced_size)

    monkeypatch.setattr(member, "read_offers", with_prices)
    monkeypatch.setattr(nhl_pending.Pending, "publish", observe)
    monkeypatch.setitem(ENV, "SCOUT_RESEARCH_1220", "1")
    monkeypatch.setitem(ENV, "SPORTS_NHL_PENDING_BYTES_1229", "1")
    _, _, row = pending_worker(tmp_path, monkeypatch)
    assert calls == [True] and "forecast" not in row
    assert row["research_log"]["games"] and row["quote"]["missing_reason"] == "refresh_pending"
    monkeypatch.setitem(ENV, "SPORTS_NHL_PENDING_BYTES_1229", "0")
    repeated = member.build(tmp_path, "nhl", env=ENV, now=worker_now)
    assert calls == [True, False]
    assert next(r for r in repeated["rows"] if r["row_id"] == row["row_id"]) == row
