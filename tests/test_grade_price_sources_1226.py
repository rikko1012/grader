"""A display-only probability uses one vote per pricing family and no expired quote."""
from datetime import datetime, timezone
import itertools
import json
import math

import pytest

import grade_every as ge
from tests.test_grade_every_1223 import NOW, body, row


def timestamp(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def quoted(book, n=1, a=1.65, b=2.20, age=60, **kw):
    r = row(n, app=book, over=a, under=b, **kw)
    r["offer"].update(seen_at=timestamp(NOW - age), revision="a")
    return r


def price(*rows, now=NOW):
    read = ge.Read("nba", "points")
    for rec in rows:
        read.add(rec, now)
    return read.price(10.5)


def test_kambi_sites_and_relays_count_once_even_when_both_sides_have_prices():
    fd = quoted("fanduel")
    br = quoted("betrivers", 2, a=2.2, b=1.65)
    ub = quoted("unibet_au", 3, a=2.2, b=1.65)
    relay = quoted("oddsapi:betrivers", 4, a=2.2, b=1.65)
    stale = quoted("hardrockbet", 5, age=1890)
    for group in itertools.permutations((fd, br, ub, relay)):
        assert price(*group, stale) == pytest.approx((0., 2, 10.5))
    result, _, _ = ge.build("nba", body(fd, br, ub, relay, stale), now=NOW)
    assert "From 2 two-way prices" in json.loads(result)["records"][0]["scout"]["validation"]["detail"]


def test_mean_log_odds_within_each_family_and_then_over_families():
    fd = quoted("fanduel")
    br = quoted("betrivers", 2, a=2.2, b=1.65)
    ub = quoted("unibet_au", 3, a=1.9, b=1.9)
    relay = quoted("oddspapi:betrivers", 4, a=2.2, b=1.65)
    expected = math.log(2.2 / 1.65) / 4
    assert price(fd, br, ub, relay) == pytest.approx((expected, 2, 10.5))


@pytest.mark.parametrize("book", ["fanduel", "oddsapi:fanduel", "espn:fanduel"])
def test_latest_price_supersedes_a_relay_in_both_orders(book):
    old = quoted("fanduel", age=90)
    new = quoted(book, 2, a=2.20, b=1.65, age=15)
    assert price(old, new) == price(new, old) == price(new)
    assert price(old, new)[1] == 1


@pytest.mark.parametrize("bad", ["one_side", "held", "expired"])
def test_newer_unusable_quote_must_not_resurrect_the_old_price(bad):
    old, new = quoted("fanduel", age=100), quoted("oddsapi:fanduel", 2, age=30)
    if bad == "one_side":
        new["offer"]["under"]["offered"] = False
    elif bad == "held":
        new["scout"]["hold"] = {"code": "price_old"}
    else:
        new["offer"]["expires_at"] = timestamp(NOW)
    assert price(old, new) is None and price(new, old) is None


def test_tied_conflicting_relay_never_breaks_a_tie_in_its_own_favor():
    first = quoted("fanduel")
    other = quoted("oddsapi:fanduel", 2, a=2.2, b=1.65)
    assert price(first, other, first) is None
    assert price(other, first, other) is None
    fresh = quoted("fanduel", 3, age=10)
    assert price(first, other, fresh) == price(fresh)


@pytest.mark.parametrize("book,age", [("underdog", 1800), ("fanduel", 1800), ("fanduel", -1),
                                      ("polymarket", 300), ("novig", 300), ("kalshi", 300)])
def test_elapsed_time_excludes_a_quote_from_read_and_upstream_market(book,age):
    rec = quoted(book, age=age, market={"p_over": .61, "p_under": .39, "sources": 2})
    assert ge._own_price(rec, now=NOW) is None
    assert price(rec) is None


@pytest.mark.parametrize("clock", [None, "garbage", "2026-12-01T05:10:00", float("nan")])
def test_bad_clock_cannot_supply_a_vote(clock):
    rec = quoted("fanduel")
    rec["offer"]["seen_at"] = clock
    assert not price(rec)


def test_two_same_line_feeds_do_not_turn_a_market_chance_into_an_extra_vote():
    rec = quoted("prizepicks", market={"p_over": .65, "p_under": .35, "sources": 2})
    assert price(rec, quoted("fanduel")) == price(rec)
    rec["market_chance"]["expires_at"] = timestamp(NOW)
    assert price(rec) is None


def test_original_model_and_held_chance_survive_a_price_expiry():
    rec = quoted("fanduel", age=1801, scout={"p_over": .6, "p_under": .4, "hold": {"code":"price_old"}})
    read = ge.Read("nba","points")
    read.add(rec, NOW)
    assert read.price(10.5) is None
    assert read.model_at(10.5) == pytest.approx((math.log(1.5), False, 10.5))


def test_a_hold_does_not_import_a_stale_consensus():
    rec = quoted("fanduel", market={"p_over": .7,"p_under":.3,"sources":4},
                 scout={"hold":{"code":"price_old"}})
    assert price(rec) is None


def test_old_records_with_no_timestamp_or_revision_are_still_readable():
    legacy = row(1, app="underdog", over=.91, under=1.08)
    assert ge._own_price(legacy, NOW)
    assert price(legacy) is None
    legacy["offer"]["revision"] = "real-quote"
    assert ge._own_price(legacy, NOW) is None


def display(*records):
    out = ge.build("nba", body(*records), now=NOW)[0]
    return [r["scout"] for r in json.loads(out)["records"]]


def test_underdog_modifiers_are_a_last_resort_and_do_not_confirm_an_external_price():
    ud = quoted("underdog", a=1.4, b=.7)
    fd = quoted("fanduel", 2)
    assert price(ud) is None
    assert price(ud, fd) == price(fd, ud) == price(fd)
    for sc in display(ud, fd):
        assert sc["ap"] == "books" and sc["side"] == "over"
        assert "From 1 two-way price " in sc["validation"]["detail"]


def test_underdog_alone_is_identified_as_a_payout_on_both_apps_with_one_chance():
    ud = quoted("underdog", a=.65, b=1.5)
    pp = quoted("prizepicks", 2)
    chances = set()
    for records in ((pp,ud), (ud,pp), (ud,)):
        for sc in display(*records):
            assert (sc["ap"],sc["grade"],sc["side"]) == ("payout","Lean","over")
            assert "Underdog" in sc["validation"]["detail"]
            assert "independent book price" in sc["validation"]["detail"]
            chances.add(sc["p_over"])
    assert len(chances) == 1


def test_a_modifier_is_never_moved_to_a_different_number():
    ud = quoted("underdog", a=.65, b=1.5)
    pp = quoted("prizepicks", 2, line=8.5)
    assert display(ud,pp)[1]["ap"] == "usual"


@pytest.mark.parametrize("signal,kwargs", [
    ("form", dict(history={"avg":8., "l20":{"over":7, "under":13, "n":20}})),
    ("model", dict(scout={"p_over":.35,"p_under":.65,"hold":{"short":"No clear side"}})),
    ("books", dict(market={"p_over":.42,"p_under":.58,"sources":2})),
])
def test_player_or_external_evidence_works_independently_of_app_modifiers(signal,kwargs):
    ud = quoted("underdog", a=.65, b=1.5, **kwargs)
    flat = quoted("underdog", a=1., b=1., **kwargs)
    assert display(ud)[0]["ap"] == signal
    assert display(ud)[0]["p_over"] == display(flat)[0]["p_over"]
    assert display(ud)[0]["side"] == "under"


@pytest.mark.parametrize("switch", ["0","1"])
def test_sleeper_listing_is_neither_forecast_nor_evidence(monkeypatch, switch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", switch)
    seed = quoted("fanduel", sport="nfl", stat="longest_rush")
    q = quoted("sleeper", 2, a=1.06, b=8.2, sport="nfl", stat="longest_rush", sleeper_listing_only=True,
               scout=dict(grade="A", p_side=.84, p_over=.84, p_under=.16, projection=18, side="over",
                          hold=None, units_model=2, units=2), pick_ok=True, slip_ok=True,
               market={"p_over":.84, "p_under":.16, "sources":2})
    read = ge.Read("nfl", "longest_rush")
    read.add(q, NOW)
    assert not read.lead(q) and not read.price(10.5) and not read.model and not read.form
    assert not ge.graded(q)
    rows = [ge.view(q), ge.member_row("nfl", q), ge.member_rows("nfl", [seed,q])[1],
            ge.for_slips("nfl", iter([seed, q]))[1]]
    if switch == "1":
        for pair in [(q,seed), (seed,q)]:
            rebuilt = json.loads(ge.build("nfl", body(*pair), now=NOW)[0])["records"]
            rows.append(rebuilt[pair.index(q)])
            control = json.loads(ge.build("nfl", body(seed), now=NOW)[0])["records"][0]
            assert rebuilt[pair.index(seed)] == control
    for copy in rows:
        assert copy["offer"]==q["offer"] and copy["view_only"] and not copy["slip_ok"] and not copy["pick_ok"]
        s = copy["scout"]
        assert s["hold"] and s["units"] == s["units_model"] == 0
        assert not any(s.get(k) for k in ("grade","p_side","p_over","p_under","projection","side","ap"))
    assert q["scout"]["units"] == 2 and q["pick_ok"]
