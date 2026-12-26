"""Short app receipts and a retained Lines index must agree on the first hard end."""
import copy
import json
import time
from types import SimpleNamespace

import pytest

import card_books as cb
import card_ready as cr
import workspace_books as wb
import workspace_listings as wl
import workspace_market_edge as edge
import workspace_sports as ws
from tests.test_research_prices_1220 import NOW, offer, snapshot


@pytest.fixture
def clock(monkeypatch):
    at = [NOW]
    monkeypatch.setattr(time, "time", lambda: at[0])
    monkeypatch.setenv("SCOUT_CARD_LINES_READY", "1")
    monkeypatch.setenv(cb.FLAG, "1")
    monkeypatch.setattr(cb, "_BOARD", {})
    monkeypatch.setattr(cb, "_IDX", {})
    monkeypatch.setattr(wl, "LIVE", {})
    monkeypatch.setattr(cb, "_live", lambda *_: {})
    monkeypatch.setattr(cb, "_extra_lines", lambda *_: ())
    monkeypatch.setattr(cb, "_comparison_lines", lambda *_: ())
    monkeypatch.setattr(cb, "_trackable", lambda *_: set())
    monkeypatch.setattr(cb, "prepare", lambda *_: False)
    monkeypatch.setattr(edge, "_extra_records", lambda *_: [])
    return at


def kept(r):
    sport, pk = r["sport"], edge.prop_key(r)
    s = snapshot(r)
    for book in next(iter(s["index"].values()))["books"][0]:
        book["line"] = 6.5
    idx = cb.collect(None, sport, [r], s, NOW)
    cb._IDX[sport] = idx, NOW - 35
    return pk, s


def read(sport, pk):
    st, doc = cb.card(None, sport, pk)
    assert st == 200
    return {x["book"]: x for x in doc["lines"]}, doc


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("book", ["underdog", "prizepicks"])
@pytest.mark.parametrize("first", ["age", "inventory", "expires", "lock", "start"])
def test_warm_lines_drop_just_the_expiring_app(clock, sport, book, first):
    r = offer(sport, book)
    end = NOW + 7
    if first == "age":
        r["offer"]["seen_at"] = wb._iso(end - ws.STALE_S)
    elif first == "inventory":
        r["inventory_until"] = end
    elif first == "expires":
        r["offer"]["expires_at"] = wb._iso(end)
    else:
        # The book's own receipt is still current but the event itself closes.
        r["event"].update(start_utc=wb._iso(end + 200), lock_utc=wb._iso(end + 300))
        r["event"][first + "_utc"] = wb._iso(end)
    pk, snap = kept(r)
    lines, doc = read(sport, pk)
    assert wb._ts(lines[book]["expires_at"]) == end
    assert doc["over"]["say"]["book"] == book
    before = edge.best_lines(None, sport, [r], snap, NOW)
    top = cb.on_board(None, sport, before, NOW)[pk]
    assert wb._ts(top["expires_at"]) == end and top["over"]["book"] == book
    saved = copy.deepcopy(cb._IDX[sport])
    clock[0] = end
    lines, doc = read(sport, pk)
    assert book not in lines and book not in cb.counts(None, sport, NOW).get(pk, {})
    if first not in ("start", "lock"):
        assert set(lines) == {"fanduel", "betrivers"} and doc["books"] == 2
        after = cb.on_board(None, sport, edge.best_lines(None, sport, [r], snap, end), NOW)[pk]
        assert after["n"] == 2 and after["over"]["book"] in lines
    assert saved == cb._IDX[sport]


@pytest.mark.parametrize("case", ["old", "invalid", "future", "suspended", "bad_start", "bad_inventory"])
def test_bad_app_receipt_never_removes_independent_sources(clock, case):
    r = offer("nfl", "underdog")
    if case == "suspended":
        r["offer"]["suspended"] = True
    elif case == "bad_inventory":
        r["inventory_until"] = True
    elif case == "bad_start":
        r["event"].update(start_utc="bad", lock_utc=wb._iso(NOW + 900))
    else:
        r["offer"]["seen_at"] = {"old": wb._iso(NOW - ws.STALE_S), "invalid": "bad", "future": wb._iso(NOW + 2)}[case]
    pk, _ = kept(r)
    assert set(read("nfl", pk)[0]) == {"fanduel", "betrivers"}


def test_listing_confirmation_does_not_renew_the_payout_or_preloaded_block(clock, monkeypatch):
    r = offer("nba", "underdog")
    r["offer"]["seen_at"] = wb._iso(NOW + 7 - ws.STALE_S)
    monkeypatch.setattr(wl, "confirmed", lambda *_: NOW - 1)
    pk, _ = kept(r)
    lines, _ = read("nba", pk)
    assert wb._ts(lines["underdog"]["seen_at"]) == NOW - 1
    e = {"prop": pk}
    cr._books(None, "nba", e)
    old = cr._part(e, "books", NOW + 6)
    assert "underdog" in {x["book"] for x in json.loads(old.raw())["lines"]}
    clock[0] = NOW + 7
    assert cr._part(e, "books", clock[0]) is None
    cr._books(None, "nba", e)
    current = cr._part(e, "books", clock[0])
    assert {x["book"] for x in json.loads(current.raw())["lines"]} == {"fanduel", "betrivers"}


def test_a_freshly_received_line_survives_a_cold_index_read(clock, monkeypatch):
    import workspace_api
    r = offer("nba", "prizepicks")
    r["offer"]["seen_at"] = wb._iso(NOW + 2)
    def records(*_):
        clock[0] += 4
        return [r], snapshot(r)
    monkeypatch.setattr(wb, "records", records)
    monkeypatch.setattr(workspace_api, "std_ready", lambda *_: None)
    srv = SimpleNamespace(shared=lambda key, compute, **kwargs: compute())
    cb.index(srv, "nba")
    assert "prizepicks" in read("nba", edge.prop_key(r))[0]
    assert cb._IDX["nba"][1] == NOW


def test_kept_index_cannot_replace_the_new_board_app_line(clock):
    r = offer("nba", "underdog")
    pk, snap = kept(r)
    moved = copy.deepcopy(r)
    moved["offer"].update(line=4.5, revision="r2")
    current = edge.best_lines(None, "nba", [moved], snap, NOW)
    assert current[pk]["over"]["line"] == 4.5
    shown = cb.on_board(None, "nba", current, NOW)[pk]
    assert shown["over"] == current[pk]["over"]


def test_legacy_and_unrelated_offers_keep_their_original_lifetimes(clock):
    r = offer("nba", "prizepicks")
    del r["offer"]["seen_at"]
    assert cb.line_of(r, "multiplier")["_end"] == wb._ts(r["event"]["start_utc"])
    r["sport"] = "cs2"
    r["offer"]["seen_at"] = wb._iso(NOW - 2 * ws.STALE_S)
    assert cb.line_of(r, "multiplier")["_end"] == wb._ts(r["event"]["start_utc"])


@pytest.mark.parametrize("sibling", [False, True])
def test_a_borrowed_chance_needs_a_live_exact_read_even_when_the_price_survives(clock, sibling):
    r = offer("nba", "underdog")
    r["offer"]["seen_at"] = wb._iso(NOW + 7 - ws.STALE_S)
    records = [r] + ([offer("nba", "prizepicks")] if sibling else [])
    pk = edge.prop_key(r)
    idx = cb.collect(None, "nba", records, snapshot(r), NOW)
    cb._IDX["nba"] = idx, NOW
    before = read("nba", pk)[0]["fanduel"]
    assert before["p_over"] == .54
    assert wb._ts(before["chance_until"]) == NOW + 7 and "_read_until" not in before
    clock[0] += 7
    current = read("nba", pk)[0]["fanduel"]
    assert current["over"] == before["over"] and current["expires_at"] == before["expires_at"]
    assert {k: current[k] for k in ("p_over", "p_under") if k in current} == (
        {"p_over": .54, "p_under": .36} if sibling else {})
    assert next(x for x in idx[pk] if x["book"] == "fanduel")["p_over"] == .54


def test_open_lines_follow_borrowed_chance_and_price_deadlines(tmp_path):
    from tests.test_card_cold_ui_1226 import ENGINE, NODE, run
    if NODE is None:
        pytest.skip("node is needed")
    run(ENGINE + """
(async()=>{
  const iso=ms=>new Date(first+ms).toISOString();
  const d=doc('a',8.5,7000), src=d.lines[0];
  Object.assign(src,{id:'nba|underdog|a',p_over:.54,p_under:.36});
  const quote={book:'fanduel',book_label:'FanDuel',line:8.5,price_kind:'raw',over:{price:1.91},
    p_over:.54,p_under:.36,chance_until:iso(7000),expires_at:iso(21000)};
  const twin={...src,id:'nba|prizepicks|a',book:'prizepicks',book_label:'PrizePicks',expires_at:iso(11000)};
  d.lines.push(quote,twin); d.over.order=d.under.order=[0,1,2];
  const frozen=JSON.stringify(d);
  V.bookLinesHeld(one,d,now); paint();
  assert.equal((html.match(/54[.]0%/g)||[]).length,3);
  await step(6999);assert.equal(paints,1);
  await step(1);assert.doesNotMatch(html,/Underdog/);
  assert.equal((html.match(/54[.]0%/g)||[]).length,2);
  await step(4000);assert.doesNotMatch(html,/54[.]0%|PrizePicks/);
  assert.match(html,/FanDuel/);assert.match(html,/1[.]91/);
  await step(10000);assert.equal(html,'');
  assert.equal(JSON.stringify(d),frozen);assert.equal(calls.length,0);
})()
""", tmp_path)
