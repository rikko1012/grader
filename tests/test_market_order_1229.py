"""Market consensus on one prop should never depend on which feed finished last."""
from itertools import permutations
import json
import math

import pytest

import grade_every as grade
from tests.test_grade_every_1223 import NOW, body
from tests.test_grade_price_sources_1226 import price, quoted, timestamp


def market(p, n=1, **kw):
    return {"p_over": p, "p_under": 1 - p, "sources": n, **kw}


def pair(r, n=1):
    return pytest.approx((math.log(r / (1 - r)), n, 10.5))


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_two_leave_one_out_reports_cannot_choose_the_last_arrival(monkeypatch, sport):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_ONE_CHANCE", "1")
    # Each book supplies a different consensus at one line. A relay of the
    # same book is not a third price. Equal coverage uses one-1 source order.
    a = quoted("bovada", 1, sport=sport, market=market(.5142))
    b = quoted("fanduel", 2, sport=sport, market=market(.5541))
    relay = quoted("oddsapi:bovada", 3, sport=sport, market=market(.5142))
    samples = set()
    for group in permutations((a, b, relay)):
        assert price(*group) == pair(.5142)
        raw = grade.build(sport, body(*group, sport=sport), now=NOW)[0]
        rows = json.loads(raw)["records"]
        assert len(rows) == 3
        for r in rows:
            s = r["scout"]
            samples.add((s["p_over"], s["projection"], s["side"], s["grade"]))
    assert len(samples) == 1


def test_more_sources_then_standard_then_published_source_order():
    first = quoted("prizepicks", 1, market=market(.41, 2))
    second = quoted("underdog", 2, market=market(.6, 2))
    other = quoted("betrivers", 3, market=market(.38, 2))
    for group in permutations((first, second, other)):
        assert price(*group) == pair(.41, 2)
    first["market"]["line_type"] = "goblin"
    for group in permutations((first, second, other)):
        assert price(*group) == pair(.6, 2)
    other["market_chance"] = market(.54, 3)
    for group in permutations((first, second, other)):
        assert price(*group) == pair(.54, 3)


@pytest.mark.parametrize("why", ["newer", "withdrawn", "same_time", "invalid_time", "expired_consensus"])
def test_older_or_tied_report_cannot_resurface(why):
    prior = quoted("prizepicks", 1, age=140, market=market(.67, 4))
    new = quoted("prizepicks", 2, age=20, market=market(.48, 2))
    other = quoted("underdog", 3, age=30, market=market(.55))
    if why == "withdrawn":
        new["offer"]["expires_at"] = timestamp(NOW)
    if why == "same_time":
        new["offer"]["seen_at"] = prior["offer"]["seen_at"]
    if why == "invalid_time":
        new["offer"]["seen_at"] = timestamp(NOW + 1)
    if why == "expired_consensus":
        new["market_chance"]["expires_at"] = timestamp(NOW)
    expected = pair(.48, 2) if why=="newer" else pair(.67, 4) if why=="invalid_time" else pair(.55)
    for rows in permutations((prior, new, other)):
        assert price(*rows) == expected
        read = grade.Read("nba", "points")
        for q in rows:
            read.add(q, NOW, shared=True)
        assert read.price(10.5) == expected


@pytest.mark.parametrize("bad", [
    {"sources": 0}, {"sources": -1}, {"sources": True}, {"sources": "99"},
    {"p_over": -1}, {"p_under": 2}, {"p_over": float("nan")},
    {"p_over": .65, "p_under": .65}, {"p_over": None}, {"p_under": False},
])
def test_malformed_reports_are_not_votes(bad):
    x = quoted("prizepicks", market={**market(.55), **bad})
    assert price(x) is None


def test_whole_line_uses_conditional_probability_and_labels_only_its_real_sources():
    q = quoted("prizepicks", market={"p_over": .48, "p_under": .32, "sources": 3})
    assert price(q) == pair(.6, 3)
    # A legacy record without "sources" still defaults to one.
    del q["market_chance"]["sources"]
    assert price(q) == pair(.6)


def test_nearest_two_alternates_tie_at_lower_number_without_changing_exact_line():
    a = quoted("bovada", line=9.5, market=market(.55))
    b = quoted("fanduel", line=11.5, market=market(.45))
    assert price(a,b) == price(b,a)
    assert price(a,b)[2] == 9.5
    assert price(a,b,quoted("underdog", 3, market=market(.47))) == pair(.47)


def test_form_waits_for_primary_evidence_instead_of_accepting_first_recovery():
    def q(book, n, value, games=20, **kw):
        return quoted(book, n, sport="nfl", stat="rush_rec_yds", line=36.5,
                      point_estimate={"n":games, "projection":value},
                      market=market(.4948), **kw)
    recovered = q("prizepicks", 1, 47.81, inventory_only=True)
    native = q("bovada", 2, 44.94)
    native2 = q("fanduel", 3, 44.94)
    for group in permutations((recovered,native,native2)):
        read = grade.Read("nfl", "rush_rec_yds")
        for item in group:
            read.add(item, NOW)
        assert read.form == (44.94,20,1)
        assert grade.chance(native,read,NOW)[0] < .5
    short = q("underdog", 4, 50, games=7)
    for group in permutations((short,recovered)):
        read = grade.Read("nfl", "rush_rec_yds")
        for item in group:
            read.add(item,NOW)
        assert read.form == (47.81,20,1)


@pytest.mark.parametrize("direction", ["over", "under"])
def test_payout_adjustment_uses_one_current_standard_reference_then_own_letter(monkeypatch,direction):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_ONE_CHANCE", "1")
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "1")
    monkeypatch.setenv("SCOUT_GRADE_VALUE", "1")
    high = direction == "over"
    mc = market(.63 if high else .37)
    pp = quoted("prizepicks", 1, market=mc)
    ud = quoted("underdog", 2, a=.94 if high else 1.06, b=1.06 if high else .94, market=mc)
    variants=[]
    for group in ((pp, ud), (ud, pp)):
        raw = grade.build("nba", body(*group), now=NOW)[0]
        rows = json.loads(raw)["records"]
        values = {r["offer"]["platform"]:(r["scout"]["p_side"],r["scout"]["grade"],r["scout"]["units"]) for r in rows}
        assert values["prizepicks"][0] == values["underdog"][0]
        variants.append(values)
    assert variants[0] == variants[1]
    assert .58 < variants[0]["prizepicks"][0] < .59
    assert variants[0]["prizepicks"][1] != variants[0]["underdog"][1]
    assert not variants[0]["underdog"][2]


def test_held_or_withdrawn_standard_does_not_override_a_current_payout(monkeypatch):
    monkeypatch.setenv("SCOUT_ONE_CHANCE", "1")
    a = quoted("prizepicks", 1, age=140)
    old = quoted("prizepicks", 2, age=20)
    old["offer"]["expires_at"]=timestamp(NOW)
    ud = quoted("underdog", 3, a=1.06, b=.94, market=market(.37))
    for group in permutations((a,old,ud)):
        read = grade.Read("nba", "points")
        for item in group:
            read.add(item,NOW,shared=True)
        assert grade._crowded("nba", ud,.406,read) == .406


def test_one_chance_off_preserves_per_offer_payout_adjustment(monkeypatch):
    monkeypatch.setenv("SCOUT_ONE_CHANCE", "0")
    pp = quoted("prizepicks")
    ud = quoted("underdog", 2, a=1.06, b=.94)
    read = grade.Read("nba", "points")
    for item in (pp,ud):
        read.add(item,NOW)
    assert grade._crowded("nba", ud,.406,read) == .406
    assert grade._crowded("nba", pp,.406,read) > .41


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_finished_read_drops_temporary_inputs_and_preserves_card_proof(monkeypatch, sport):
    monkeypatch.setenv("SCOUT_ONE_CHANCE", "1")
    pp = quoted("prizepicks", 1, sport=sport, market=market(.37,2), history={"avg":8})
    ud = quoted("underdog", 2, sport=sport, a=1.06, b=.94, market=market(.41))
    rows = [ud, pp]
    raw = grade.Read(sport,"points")
    for r in rows:
        raw.add(r,NOW,shared=True)
    want = grade.chance(ud,raw,NOW)
    _,reads,_=grade.build(sport,body(*rows,sport=sport),now=NOW)
    cached = reads[grade.prop_key(ud)]
    assert cached._quotes is None and cached._form_key is None
    assert grade.chance(ud,cached,NOW) == want
    assert grade.chance(pp,cached,NOW) == want
    assert cached.donor_until == raw.donor_until
    assert cached.price(10.5)==raw.price(10.5)
