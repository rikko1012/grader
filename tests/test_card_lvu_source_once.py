"""lc-4 item 6 (owner 2026-11-29): a reason whose text already names its source prints that source once. Live example (CS2,
Round 3 review): the Why line read "... behind the usual line (market price) (market price, 2026-11-29)". The member item
(card_grade_inputs.line_vs_usual) and the card reader (web/upgrade-cards.js lvuOf, which feeds both "Behind the grade" and the
hub's Why line) drop the duplicate source and keep the date.
Item 1 (card side): a block that carries which side is offered (one-sided standard lines) never renders a side on the card - the
item copies only its named keys and the panel prints no Over / Under / More / Less."""
import json
import re

import pytest

import card_grade_inputs as gi
import line_usual as lu
from tests.test_card_line_vs_usual import NODE, render, lvu_part, prior

LIVE = "Lunacy win chance for this match 29% vs a median of 54% in 6 of the matches behind the usual line (market price)"


def live_block(src="market price", text=LIVE, extra=None):
    facts = [{"code": "underdog_more", "text": text, "source": src, "as_of": "2026-11-29T12:00:00Z"},
             {"code": "format_shorter", "text": "Best of 1 vs best of 3 in those matches", "source": "HLTV", "as_of": "2026-11-28"}]
    b = lu.block(15.5, lu.usual(prior(18.5), current_event="now", now="2026-11-29T00:00:00Z"), facts, basis="closing")
    b["headline"] = lu.headline(b, "kills")
    b.update(extra or {})
    return b


def test_source_in_text_is_detected_case_and_space_insensitively():
    assert gi.lvu_source_in_text("market price", LIVE)
    assert gi.lvu_source_in_text("  Market  Price ", LIVE)
    assert not gi.lvu_source_in_text("HLTV", LIVE)
    assert not gi.lvu_source_in_text("", LIVE) and not gi.lvu_source_in_text(None, LIVE)
    assert not gi.lvu_source_in_text("PP", "Opponent stand-in for this match")              # whole words only
    assert gi.lvu_source_in_text("PP", "Line moved on PP before start")
    assert gi.lvu_source_in_text("market price", "Win chance 29% (Market Price)")


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_js_whole_word_match_keeps_a_short_source(tmp_path):
    rec = {"sport": "cs2", "scout": {"side": "under"}, "offer": {"line": 15.5, "platform": "prizepicks"}}
    b = live_block(src="PP", text="Opponent stand-in for this match; 6 of those matches had none")
    b2 = live_block(src="Market Price", text=LIVE)
    (_, lv), (_, lv2) = render(tmp_path, [[rec, {"line_vs_usual": b}], [rec, {"line_vs_usual": b2}]])
    src = lambda v, t: [x["source"] for x in v["reasons"] if x["text"].startswith(t)]
    assert src(lv, "Opponent") == ["PP"] and src(lv2, "Lunacy") == [""] and src(lv, "Best of 1") == ["HLTV"]


def test_live_example_item_keeps_the_date_and_drops_the_repeated_source():
    it = gi.line_vs_usual(live_block(), start="2026-11-29T20:00:00Z")
    r = {x["code"]: x for x in it["reasons"]}
    assert r["underdog_more"] == {"code": "underdog_more", "text": LIVE, "points": "down", "as_of": "2026-11-29"}   # no "source" key
    assert r["format_shorter"]["source"] == "HLTV" and r["format_shorter"]["as_of"] == "2026-11-28"              # a distinct source stays
    assert gi.line_vs_usual(it, start="2026-11-29T20:00:00Z") == it                                              # idempotent
    assert json.dumps(it).count("market price") == 1


def test_one_sided_fields_never_reach_the_item():
    extra = {"sides": ["over"], "available_side": "over", "side": "under", "one_sided": True, "offered_sides": "more"}
    it = gi.line_vs_usual(live_block(extra=extra))
    assert it == gi.line_vs_usual(live_block())
    assert not re.search(r"\b(over|under|more|less)\b", json.dumps(it), re.I)


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_panel_prints_the_market_price_source_once_with_its_date(tmp_path):
    rec = {"sport": "cs2", "scout": {"side": "under"}, "offer": {"line": 15.5, "platform": "prizepicks"}}
    item = gi.line_vs_usual(live_block())
    raw = live_block()                                                     # the raw block (a doc without grade_inputs) too
    (h1, lv1), (h2, lv2) = render(tmp_path, [[rec, {"grade_inputs": {"line_vs_usual": item}}], [rec, {"line_vs_usual": raw}]])
    for h, lv in ((h1, lv1), (h2, lv2)):
        head, _ = lvu_part(h)
        assert head.count("market price") == 1 and "2026-11-29" in head, head
        assert "(market price)</span><small>2026-11-29</small>" in head
        assert "<small>HLTV · 2026-11-28</small>" in head
        u = [x for x in lv["reasons"] if x["text"] == LIVE][0]
        assert u["source"] == "" and u["as_of"] == "2026-11-29"
        # the hub's Why line builds "(source, date)" from these fields: "(market price) (2026-11-29)", never the source twice
        why = f"{u['text']} ({', '.join(v for v in (u['source'], u['as_of']) if v)})"
        assert why.count("market price") == 1 and why.endswith("(market price) (2026-11-29)")


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_panel_never_renders_an_available_side(tmp_path):
    rec = {"sport": "nba", "scout": {"side": "over"}, "offer": {"line": 15.5, "platform": "prizepicks"}}
    extra = {"sides": ["over"], "available_side": "over", "side": "under", "one_sided": True, "offered_sides": "more"}
    (h1, lv1), (h2, _) = render(tmp_path, [[rec, {"line_vs_usual": live_block(extra=extra)}], [rec, {"line_vs_usual": live_block()}]])
    head1, d1 = lvu_part(h1)
    assert (head1, d1) == lvu_part(h2) and set(lv1) == {"comparison", "label", "headline", "dir", "n", "asOf", "basis", "reasons"}
    assert not re.search(r"\b(over|under|more|less)\b", re.sub(r"<[^>]+>", " ", head1 + d1), re.I)
