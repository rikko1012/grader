"""A late member pass may size the immutable row section once, never omit it."""
import json
from copy import deepcopy

import pytest

from offer_contracts import research_boxes, research_maps
from sports import player_research_cfb
from sports.new_sports import member, member_research, price_options
from sports.tests import test_new_sports_member_1211 as sample
from sports.tests.test_nhl_pending_size_1227 import _priced, NOW


@pytest.mark.parametrize("count", [0, 3])
@pytest.mark.parametrize("extra", [-1, 0, 1])
def test_unchanged_rows_and_each_new_top_level_field_have_exact_bytes(monkeypatch, count, extra):
    task, doc, sources = _priced(monkeypatch, count)
    if count:
        doc["rows"][0]["note"] = "\u00e9\U0001f3d2\n\\\""
    measure = member._tail_measure(doc)
    assert measure(doc) == len(member._canon(doc).encode())
    doc["counts"]["research_logs"] = 100
    doc["research_boxes"] = {"A": [False, 1e-6, -2.1, None]}
    weather = {"test": "\u00e9"}
    edge = len(member._canon(doc)) + len(member._canon(weather)) + 128
    member.add_weather(doc, weather, edge + extra, measure=measure)
    assert ("research_weather" in doc) == (extra >= 0)
    assert measure(doc) == len(member._canon(doc))
    assert measure(dict(doc, rows=[])) == len(member._canon(dict(doc, rows=[])))

    expected = deepcopy(doc)
    def publish(sized):
        assert sized(doc) == len(member._canon(doc))
        assert sized(doc) is None

    price_options.attach(expected, sources, NOW, member.MAX_BYTES)
    price_options.attach(doc, sources, NOW, member.MAX_BYTES, base_size=measure, nhl_publish=publish)
    assert member._canon(doc) == member._canon(expected)


@pytest.mark.parametrize("mode", ["unchanged", "gap", "failed", "replacement"])
def test_worker_recounts_after_quote_changes_or_partial_supplement(tmp_path, monkeypatch, mode):
    sample.clock()
    offer = sample.offer("cfb", stat="pass_td")
    sample.offers_file(tmp_path, "cfb", [offer])
    path = tmp_path / "cfb" / "offers.json"
    path.write_text(json.dumps(dict(json.loads(path.read_text()), research_prices={})))
    (tmp_path / "cfb" / "history.db").touch()
    if mode == "gap":
        sample.put(tmp_path, sample.receipt(offer, status="insufficient_history"))
        monkeypatch.setattr(member, "_history_requirement", lambda *args: {"usable_games": 1})
    measured, used = [], []
    count = member._size

    def record(value):
        if isinstance(value, list) and value and isinstance(value[0], dict) and "row_id" in value[0]:
            measured.append(True)
        return count(value)

    def read(*args, **kwargs):
        kwargs["box_logs"]["offer"] = {}
        kwargs["cfb_calendar"].append({})
        return 0

    def labels(doc, data, cap, encode, *, field, measure):
        assert measure(doc) == len(encode(doc))
        doc[field] = {"new": [1, 2]}
        if mode == "failed":
            doc["rows"][0]["quote"]["partial"] = "x" * 20
            raise ValueError
        if mode == "replacement":
            doc["rows"][0] = dict(doc["rows"][0], changed="yes")

    def price(doc, sources, now, cap, **kwargs):
        measure = kwargs.get("base_size", price_options._size)
        assert measure(doc) == len(member._canon(doc))
        used.append("base_size" in kwargs)

    monkeypatch.setattr(member, "_size", record)
    monkeypatch.setattr(member_research, "attach", read)
    monkeypatch.setattr(player_research_cfb, "collect", lambda *args: {"data": "x"})
    monkeypatch.setattr(research_boxes, "collect", lambda *args: {"offer": []})
    monkeypatch.setattr(research_maps, "attach", labels)
    monkeypatch.setattr(price_options, "attach", price)
    doc = member.build(tmp_path, "cfb", now=sample.NOW, env={"SPORTS_CFB_CALENDAR_PIN_1228": "0"})
    assert doc["research_boxes"] and doc["research_weather"]
    assert ("history_requirement" in doc["rows"][0]["quote"]) == (mode == "gap")
    assert used == [mode in {"unchanged", "replacement"}]
    assert len(measured) == (2 if mode == "replacement" else 1)
