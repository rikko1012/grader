"""A single exchange ask can set cost but never the chance for a player."""
import itertools
import json

import pytest

import grade_every as g
from tests.test_grade_every_1223 import NOW, body, hist, on, read, row


def single(n, app, amount, side="over", age=1, wins=11):
    r = row(n, app=app, stat="steals", line=.5, over=None, under=None,
            history=hist(wins, 20-wins, .75))
    r["offer"].update(seen_at=NOW-age, revision="q")
    field = "ask" if g._price_source(r) in g.EXCHANGES else "payout" if app == "underdog" else "price"
    r["offer"][side].update(offered=True, **{field: amount})
    return r


def inspect(*records):
    g.reset()
    return {k: r["scout"] for k, r in read(g.board_body("nba", body(*records))).items()}


@pytest.mark.parametrize("book", ["polymarket", "oddsapi:polymarket", "kalshi", "novig"])
@pytest.mark.parametrize("wins,price", [(11, .90), (13, .74)])
@pytest.mark.parametrize("age", [1, 300, 840])
def test_share_from_current_sibling_is_independent_of_order(book, wins, price, age):
    ex = single(1, book, .97, age=age, wins=wins)
    ud = single(2, "underdog", price, wins=wins)
    expected = inspect(ud)["o2"]
    assert expected["p_over"] == round((wins + 80 * .42 / price) / 100, 6)
    for pair in [(ex, ud), (ud, ex)]:
        out = inspect(*pair)
        assert {s["p_over"] for s in out.values()} == {expected["p_over"]}
        assert out["o2"]["grade"] == expected["grade"]
        assert f"Went over in {wins} of 20 games. The estimate also uses Underdog’s payout." in out["o1"]["validation"]["detail"]
        if age >= 300:
            assert out["o1"]["units"] == 0


def test_two_competing_one_way_apps_prefer_underdog_in_all_orders():
    ud = single(2, "underdog", .9)
    expected = inspect(ud)["o2"]["p_over"]
    for order in itertools.permutations([single(1, "novig", .97), ud, single(3, "fanduel", 1.12)]):
        assert {s["p_over"] for s in inspect(*order).values()} == {expected}


@pytest.mark.parametrize("case", ["old", "expires", "future", "age", "held", "missing"])
def test_expired_or_missing_ask_is_neither_a_price_nor_a_stake(case):
    ex = single(1, "polymarket", .97)
    o = ex["offer"]
    if case == "old":
        o["seen_at"] = NOW-300
    elif case == "expires":
        o["expires_at"] = NOW
    elif case == "future":
        o["seen_at"] = NOW+1
    elif case == "age":
        o["age_s"] = 300
    elif case == "held":
        ex["scout"]["hold"]["code"] = "price_old"
    else:
        o["over"].pop("ask")
    s = inspect(ex)["o1"]
    assert s["ap"] == "form" and s["units"] == 0


def test_ask_keeps_its_own_exact_expiry_without_becoming_evidence(monkeypatch):
    ex = single(1, "polymarket", .97, age=299)
    src = body(ex)
    live = read(g.board_body("nba", src))["o1"]
    current = live["scout"]
    assert live["offer"]["over"]["ask"] == .97
    assert current["p_over"] == .518741 and current["ap"] == "form"
    assert current["units"] == 0 and current["no_stake"] == "exchange_only"
    monkeypatch.setattr(g.time, "time", lambda: NOW+1)
    stale = read(g.board_body("nba", src))["o1"]["scout"]
    assert stale["ap"] == "form" and stale["units"] == 0
    assert stale["no_stake"] == "price_old" and stale["p_over"] == current["p_over"]


def test_opposite_exchange_halves_never_make_a_pair():
    ex = single(1, "novig", .97)
    other = single(2, "kalshi", .08, side="under")
    for order in [(ex, other), (other, ex)]:
        out = inspect(*order)
        assert {s["ap"] for s in out.values()} == {"form"}
        assert out["o1"]["p_over"] == out["o2"]["p_over"]


def test_current_two_way_price_keeps_priority():
    ex = single(1, "polymarket", .60)
    ex["offer"]["under"].update(ask=.44, offered=True)
    ud = single(2, "underdog", .9)
    expected = inspect(ex)["o1"]["p_over"]
    for order in [(ex, ud), (ud, ex)]:
        out = inspect(*order)
        assert {s["ap"] for s in out.values()} == {"books"}
        assert {s["p_over"] for s in out.values()} == {expected}


def test_later_tab_cannot_copy_an_exchange_ask():
    ex = single(1, "polymarket", .97)
    ud = single(2, "underdog", .9)
    expected = inspect(ud)["o2"]["p_over"]
    inspect(ex)
    assert g.member_row("nba", ud)["scout"]["p_over"] == expected
    assert read(g.board_body("nba", body(ud), book="underdog"))["o2"]["scout"]["p_over"] == expected


def test_held_model_crowding_uses_the_same_payout_on_both_rows():
    ex = single(1, "polymarket", .97)
    ud = single(2, "underdog", 1.)
    ud["scout"].update(p_over=.94, p_under=.06)
    expected = inspect(ud)["o2"]["p_over"]
    for pair in [(ex, ud), (ud, ex)]:
        assert {s["p_over"] for s in inspect(*pair).values()} == {expected}


@pytest.mark.parametrize("age", [1, 300])
def test_unpaired_exchange_cannot_trigger_crowding_on_a_supported_two_way_book(age):
    ex = single(1, "polymarket", .41, age=age)
    book = single(2, "unibet_au", 1.49)
    book["offer"]["under"].update(price=2.40, offered=True)
    expected = inspect(book)["o2"]["p_over"]
    assert expected > .58
    for pair in [(ex, book), (book, ex)]:
        assert {s["p_over"] for s in inspect(*pair).values()} == {expected}


@pytest.mark.parametrize("state", ["closed", "expired", "old", "early", "locked"])
def test_native_one_way_expired_price_keeps_no_stake_in_slips_or_cards(state):
    ex = single(1, "novig", .68)
    ex.update(slip_ok=True)
    ex["scout"].update(p_over=.66, p_under=.34, p_side=.66, side="over", hold=None, grade="A", units=1.)
    if state == "expired":
        ex["offer"]["expires_at"] = NOW
    elif state == "old":
        ex["offer"]["seen_at"] = NOW-300
    elif state == "closed":
        ex["event"]["status"] = "canceled"
    elif state == "early":
        ex["event"]["start_utc"] = "2026-01-01T00:00:00Z"
    else:
        ex["event"]["locked"] = True
    for r in (g.view(ex), g.for_slips("nba", [ex])[0]):
        assert not r["slip_ok"] and r["scout"]["units"] == 0
        assert r["scout"]["p_side"] == .66


def test_standalone_card_and_member_read_expire_with_quote(monkeypatch):
    ex = single(1, "polymarket", .97, age=299)
    src = json.dumps({"record": ex}, separators=(",", ":")).encode()
    def get():
        return json.loads(g.card_body("nba", "polymarket", "o1", src))["record"]["scout"]
    current = get()
    assert current["p_over"] == .518741 and current["ap"] == "form"
    assert current["units"] == 0 and current["no_stake"] == "exchange_only"
    monkeypatch.setattr(g.time, "time", lambda: NOW+1)
    assert get()["units"] == 0 and get()["ap"] == "form"
    monkeypatch.setattr(g.time, "time", lambda: NOW)
    inspect(ex)
    monkeypatch.setattr(g.time, "time", lambda: NOW+1)
    assert g.member_row("nba", ex)["scout"]["ap"] == "form"
