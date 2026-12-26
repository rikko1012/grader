"""A confirmed withdrawal must beat previously shared successful member responses."""
import json
import time

import pytest

import book_providers as bp
import card_books
import workspace_books as wb
import workspace_market_edge as edge
from tests.test_dfs_more_1209 import all_on, _cs2_offer, _cs2_on, clean  # noqa: F401
from tests.test_workspace_api import env, get  # noqa: F401


@pytest.fixture
def warmed(clean, env, monkeypatch):
    import server
    all_on(monkeypatch)
    monkeypatch.setenv("SCOUT_CARD_LINES", "1")
    monkeypatch.setenv("SCOUT_MARKET_EDGE", "1")
    now = time.time()
    for book, over, under in (("epick", 1.9, 1.9), ("splash", .48, .52)):
        _cs2_on(monkeypatch, book)
        bp.state(book).update(at=now - 301, parsed_at=now - 301, attempt_at=now - 301,
                              offers=_cs2_offer(book, 38.5, over, under, now - 301))
    wb.reset()
    server._RESULTS.clear()
    tab = "book-board?sport=cs2&book=epick"
    st, body = get(env, tab)
    assert st == 200 and body["records"]
    oid = body["records"][0]["offer"]["offer_id"]
    card = f"line?sport=cs2&book=epick&id={oid}"
    assert get(env, card)[0] == 200
    assert get(env, "book-lines")[1]["books"]["epick"]["cs2"] == 1
    return tab, card, oid


def withdraw(directory):
    def gone(*args, **kwargs):
        raise bp.FetchError("HTTP 410", 410)
    st = bp.poll_epick(directory, now=time.time(), fetch=gone)
    assert st.get("withdrawn") and not st["offers"]


def test_in_memory_withdrawal_beats_shared_board_line_and_hub_counts(warmed, env, tmp_path):
    import server
    tab, card, oid = warmed
    withdraw(tmp_path)
    status = {"tab": get(env, tab)[0], "card": get(env, card)[0],
              "record": wb.record_by_id(server, "cs2", "epick", oid)[0]}
    counts = get(env, "book-lines")[1]
    assert (status, counts.get("books", {}).get("epick")) == ({"tab": 404, "card": 404, "record": 404}, None)
    assert not any("epick" in counts.get(part, {}) for part in ("feeds", "about", "kept"))
    assert get(env, "book-board?sport=cs2&book=splash")[0] == 200
    assert bp.enabled("epick") and bp.state("epick")["requests"] == 1


def test_in_memory_withdrawal_beats_the_ready_card_index_and_market_summary(warmed, env, tmp_path):
    import server
    idx = card_books.index(server, "cs2")
    key = next(k for k, xs in idx.items() if any(x["book"] == "epick" for x in xs))
    before = json.loads(edge.shared(server, "cs2")[1])["props"][key]["n"]
    assert edge.peek(server, "cs2")
    assert any(x["book"] == "epick" for x in card_books.card(server, "cs2", key)[1]["lines"])
    withdraw(tmp_path)
    assert edge.peek(server, "cs2") is None
    after = json.loads(edge.shared(server, "cs2")[1])["props"][key]["n"]
    books = {x["book"] for x in card_books.card(server, "cs2", key)[1]["lines"]}
    assert ("epick" in books, "splash" in books, after) == (False, True, before - 1)


def test_temporarily_unavailable_feed_keeps_fresh_prices(warmed, env, tmp_path):
    tab, card, _ = warmed

    def unavailable(*args, **kwargs):
        raise bp.FetchError("HTTP 503", 503)

    st = bp.poll_epick(tmp_path, now=time.time(), fetch=unavailable)
    assert not st.get("withdrawn") and st["offers"] and st["requests"] == 1
    assert get(env, tab)[0] == get(env, card)[0] == 200
    assert get(env, "book-lines")[1]["books"]["epick"]["cs2"] == 1
