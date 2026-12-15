"""Contemporaneous standard prices stay distinct from other provider products."""

import json
from dataclasses import replace
from types import SimpleNamespace as Obj

import pytest

from forecast_feedback import market_recheck, opportunity
from gradecore import market_rivals
from scripts.private_comparisons import rivals
from sports import config, store
from sports.books import bridge
from sports.books.base import make_offer
from sports.contracts import SideQuote
from sports.tests.test_market_recheck_1214 import CUT, FINAL
from sports.tests.test_market_recheck_1214 import run as run  # noqa: PLC0414 - shared pytest fixture
from sports.tests.test_market_rivals_1214 import AT, KICK, completed, pack, quote
from sports.tests.test_market_rivals_1214 import db as db  # noqa: PLC0414 - shared pytest fixture


def direct(
    book,
    sport,
    *,
    status="open",
    market_type="standard",
    market_id="regular",
    observed=AT,
    source=None,
    line=25.5,
):
    market = "points" if sport == "nba" else "rec"
    offers = [
        make_offer(
            provider=book,
            book=book,
            league=sport,
            jurisdiction="oh",
            provider_event_id="game-1",
            provider_market_id=market_id,
            start=KICK,
            player="Test Player",
            market=market,
            market_type=market_type,
            status=status,
            period="game",
            line=line,
            provider_updated_at=source,
            side=side,
            price_decimal=1.91,
        )
        for side in (("over", "under") if market_type == "standard" else ("over",))
    ]
    batch = bridge.to_offers(
        offers, config.league(sport), "espn:1", observed, Obj(player=lambda *_: ("p0", None))
    )
    assert len(batch.records) == 1
    return batch.records[0]


def compare(*quotes, sport="nba"):
    target = quote(league=sport, event_id=sport + ":espn:1", stat="points" if sport == "nba" else "rec")
    return market_rivals.quote_bundle(target, quotes, AT, KICK)


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("book", ["fanduel", "betrivers"])
def test_distinct_over_only_product_in_same_read_is_not_a_main_withdrawal(sport, book):
    other = "betrivers" if book == "fanduel" else "fanduel"
    a = direct(book, sport)
    b = direct(other, sport)
    alternate = direct(book, sport, market_type="alternate", market_id="threshold")
    assert a.offer_id != alternate.offer_id
    assert not alternate.side("under").offered
    plain, plain_digest, _ = compare(pack(a), pack(b), sport=sport)
    inputs = [pack(alternate), pack(a), pack(b)]
    got, proof, drops = compare(*inputs, sport=sport)
    assert got.p == plain.p == 0.5 and got.prices == plain.prices
    assert drops == {"separate_alternate": 1}
    assert proof != plain_digest
    assert compare(*reversed(inputs), sport=sport) == (got, proof, drops)
    assert compare(pack(alternate), pack(b), sport=sport)[0].p is None


def test_both_direct_feeds_can_list_a_distinct_alternate_and_confirm_the_main():
    earlier = "2026-12-15T09:56:00Z"
    inputs = []
    for book in ("fanduel", "betrivers"):
        a = direct(book, "nba", observed=earlier, source=earlier)
        alt = direct(book, "nba", market_type="alternate", market_id="threshold", source=AT)
        inputs.extend([pack(a, AT, earlier), pack(alt)])
    got, _, drops = compare(*inputs)
    assert got.p == 0.5 and drops == {"separate_alternate": 2}
    assert all(p[3] == market_rivals._at(earlier) for p in got.prices)


@pytest.mark.parametrize(
    "case",
    [
        "removed",
        "suspended",
        "stale",
        "promo",
        "inactive_alt",
        "unknown_variant",
        "same_offer",
        "same_rid",
        "same_market",
        "no_market",
        "different_provider",
        "different_read",
        "different_jurisdiction",
        "relay_closed",
        "wrong_clock",
        "missing_pair",
        "other_main",
        "different_lock",
    ],
)
def test_real_conflicts_incomplete_identity_and_closed_revisions_still_abstain(case):
    main = direct("fanduel", "nba")
    b = direct("betrivers", "nba")
    alt = direct("fanduel", "nba", market_type="alternate", market_id="threshold")
    old = "2026-12-15T09:25:00Z"
    extra = []
    if case == "removed":
        main = store.withdrawn(main, AT)
    if case == "suspended":
        main = replace(main, availability="suspended")
    if case == "stale":
        main = replace(main, source_updated_at=old, source_time_unknown=False)
    if case == "promo":
        main = replace(main, promotional=True)
    if case == "inactive_alt":
        alt = store.withdrawn(alt, AT)
    if case == "unknown_variant":
        alt = replace(alt, variant="unknown")
    if case == "same_offer":
        alt = replace(alt, offer_id=main.offer_id)
    if case == "same_market":
        alt = replace(alt, market_id=main.market_id)
    if case == "no_market":
        alt = replace(alt, market_id=None)
    if case == "different_provider":
        alt = replace(alt, platform="oddsapi:fanduel")
    if case == "different_read":
        earlier = "2026-12-15T09:59:59Z"
        main = replace(main, observed_at=earlier, known_at=earlier)
    if case == "different_jurisdiction":
        alt = replace(alt, extras=tuple(dict(dict(alt.extras), jurisdiction="nj").items()))
    if case == "different_lock":
        alt = replace(alt, listed_start_utc=CUT)
    if case == "relay_closed":
        extra.append(pack(replace(main, platform="oddsapi:fanduel", availability="removed")))
    if case == "wrong_clock":
        alt = replace(alt, source_updated_at=CUT, source_time_unknown=False)
    if case == "missing_pair":
        main = replace(main, sides=main.sides[:1])
    if case == "other_main":
        extra.append(
            pack(
                replace(
                    main,
                    offer_id="other",
                    sides=(
                        SideQuote("over", True, "decimal", 1.9),
                        SideQuote("under", True, "decimal", 1.9),
                    ),
                )
            )
        )
    alt_id = main.offer_id if case == "same_rid" else alt.offer_id
    ref, _, _ = compare(pack(main), (alt_id, alt, None, None), pack(b), *extra)
    assert ref.p is None


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_same_revision_model_refresh_does_not_erase_first_price_recheck(run, sport):
    a = run(sport)
    p = a.rec.PREFIX
    later = dict(a.r, first_observation=False, candidate=27.2)
    del later["rivals"]
    batch = {"registered": opportunity.REGISTERED, "sealed": AT, "forecasts": [later]}
    with a.con:
        a.con.execute(
            f"INSERT INTO {p}_rows(row_id,batch_id,seq,offer_record_id,row_json) VALUES(?,?,0,?,?)",
            ("new", "new", "r0", json.dumps(later)),
        )
        a.con.execute(
            f"INSERT INTO {p}_seals(batch_id,registered,sealed,digest,n) VALUES(?,?,?,?,1)",
            ("new", opportunity.REGISTERED, AT, opportunity.digest(batch)),
        )
        a.con.execute(f"UPDATE {p}_last SET row_id='new' WHERE offer_record_id='r0'")
    assert a.check().get("written") == 1
    assert not a.check().get("written")
    records = a.page()["rows"]
    assert len(records) == 2
    original = next(r for r in records if r["row"]["first_observation"])
    market_recheck.verify(original, FINAL)
    assert "later_market" not in next(r for r in records if not r["row"]["first_observation"])
    assert a.con.execute(f"SELECT row_id FROM {p}_last WHERE offer_record_id='r0'").fetchone()[0] == "new"


def test_a_conflicting_price_is_not_an_identical_relay_just_because_both_normalize_to_half():
    main, b = direct("fanduel", "nba"), direct("betrivers", "nba")
    relay = replace(main, platform="oddsapi:fanduel")
    assert compare(pack(main), pack(relay), pack(b))[0].p == 0.5
    relay = replace(relay, sides=tuple(replace(side, price=1.9) for side in relay.sides))
    ref, _, drops = compare(pack(main), pack(relay), pack(b))
    assert ref.p is None and drops == {"conflicting_latest": 2}


def test_earlier_book_lock_survives_capture_and_stale_prices_never_train(db):
    first = replace(direct("fanduel", "nba"), listed_start_utc=CUT)
    ref = compare(pack(first), pack(direct("betrivers", "nba")))[0]
    assert ref.p == 0.5
    assert min(price[5] for price in ref.prices) == market_rivals._at(CUT)
    sample, result = next(completed(db, 1))
    settled = "2026-12-15T17:00:00Z"
    day = market_rivals._at("2026-12-16T00:00:00Z")
    assert market_rivals._previous(sample, result, settled, day)
    expired = dict(result, sealed="2026-12-15T10:30:00Z")
    assert market_rivals._previous(sample, expired, settled, day) is None


def test_first_receipt_lookup_rejects_a_pointer_to_a_different_offer(run):
    a = run()
    run(index=2)
    with a.con:
        a.con.execute("UPDATE nmr1_last SET row_id='key2' WHERE offer_record_id='r0'")
    assert not a.check().get("written")


def test_first_price_rules_are_separate_in_both_training_and_evaluation(run):
    row = run().r
    now = row["rivals"]
    assert now["price_basis"] == market_rivals.PRICE_BASIS
    legacy = {k: v for k, v in now.items() if k not in ("price_basis", "signature")}
    legacy["signature"] = market_rivals._sha(legacy)
    assert market_rivals._cohort(row, legacy) != market_rivals._cohort(row, now)
    report = rivals([(row, None), (dict(row, rivals=legacy), None)])
    assert {x.get("price_basis", "legacy") for x in report["cohorts"]} == {"legacy", market_rivals.PRICE_BASIS}
    with pytest.raises(ValueError, match="unknown price basis"):
        market_rivals._cohort(row, dict(now, price_basis="unregistered"))


def test_report_separates_recorded_probabilities_from_first_price_evidence(run):
    a = run()
    result = {"status": "played", "verified": False, "as_shown": {"p_over": 0.51}}
    r = dict(a.r)
    data = dict(r.pop("rivals"), drops={"conflicting_latest": 4})
    del data["signature"]
    data["signature"] = market_rivals._sha(data)
    report = rivals([(dict(r, rivals=data), result), (r, result), (r, None)])
    assert report["price_coverage"]["offers"] == 3
    issued = report["played_with_candidate_price_coverage"]
    assert issued["first_check"] == {"no_verified_prices": 1, "no_comparison": 1}
    assert issued["as_shown_by_check"] == issued["first_check"]
    assert issued["timing_verified_played_by_check"] == {}
    assert issued["quote_drop_counts"] == {"conflicting_latest": 4}
    assert issued["offers_by_drop_reason"] == {"conflicting_latest": 1}
