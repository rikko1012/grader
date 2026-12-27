"""Owner-only evidence retains exchange quotes without inferring an opposing price."""
import json
from contextlib import closing
from dataclasses import replace

import pytest

from sports import archive, config, paired_cache, paired_evidence as proof, store
from sports.contracts import SideQuote
from sports.model import forward
from sports.tests import helpers as h
from sports.tests.test_paired_evidence import ledger, request


def test_exchanges_roundtrip_exact_revision_for_raw_records_and_new_archive_reads():
    ledger(2)
    original = request()[1]["rows"][0]["offer"]
    refs = {}
    with closing(store.connect()) as db:
        for book, bid, ask in (("polymarket", 0.47, 0.52), ("kalshi", 0.51, 0.57)):
            yes = SideQuote("over", True, "exchange_yes_no", bid=bid, ask=ask, bid_size=8, ask_size=23.5)
            no = SideQuote("under", True, "exchange_yes_no", bid=0.38, ask=0.49)
            o = h.offer(platform=book, oid=book + ":event1", line=20, sides=(yes, no))
            rid = store.put(db, o)["record_id"]
            refs[book] = [rid, 20, 0.5]
            # A new revision cannot replace the price known at forecasting time.
            later = replace(o, sides=(replace(yes, ask=0.77), no),
                            known_at="2026-10-23T22:00:00Z", observed_at="2026-10-23T22:00:00Z")
            assert store.put(db, later)["record_id"] != rid
        db.commit()
    with closing(forward.inputs_db()) as inputs:
        inputs.execute("UPDATE inputs SET market_json=? WHERE model_version='mc-1'", (json.dumps(refs),))
        inputs.commit()
    assert request(role="member")[0] == 403
    code, live = request()
    assert code == 200 and live["counts"] == {"paired": 2}
    for row in live["rows"]:
        assert row["offer"] == original
        assert row["market"]["state"] == "stored"
        sources = {s["source"]: s for s in row["market"]["sources"]}
        assert set(sources) == {"kalshi", "polymarket"}
        for book, bid, ask in (("polymarket", 0.47, 0.52), ("kalshi", 0.51, 0.57)):
            assert sources[book]["id"] == refs[book][0]
            assert sources[book]["quote"]["known_at"] == h.T0
            yes, no = sources[book]["quote"]["sides"]
            assert (yes["bid"], yes["ask"], yes["bid_size"], yes["ask_size"]) == (bid, ask, 8, 23.5)
            assert (no["bid"], no["ask"]) == (0.38, 0.49)
            assert yes["price"] is no["price"] is None
    with closing(store.connect()) as db:
        db.isolation_level = None
        ids = [r[0] for r in db.execute("SELECT rid FROM records WHERE kind='offer' ORDER BY rid")]
        archive._archive_part(db, "nba", "2026-10-23", ids, "2026-11-15T10:00:00Z")
    assert request()[1]["counts"] == {"no_online_offer": 2}
    assert paired_cache.run(config.DATA_DIR)["state"] == "complete"
    assert request(archive="1")[1]["rows"] == live["rows"]


def side(**fields):
    q = dict(side="over", offered=True, price_format="exchange_yes_no", **fields)
    return proof._book({"sides": [q]})["sides"][0]


def test_explicit_fields_only_and_no_inferred_price_for_unavailable_or_legacy_quotes():
    q = side(bid=0.0, ask=0.68, bid_size=0, ask_size=4.5, member_id=81, opaque={"something": "private"})
    assert q == {"side": "over", "offered": True, "price_format": "exchange_yes_no",
                 "price": None, "multiplier": None, "bid": 0.0, "ask": 0.68, "bid_size": 0, "ask_size": 4.5}
    assert side() == {"side": "over", "offered": True, "price": None,
                      "price_format": "exchange_yes_no", "multiplier": None}
    assert "bid" not in side(ask=0.45)
    assert "ask" not in side(bid=0.35)
    assert "ask" not in proof._book({"sides": [{"price": -112, "price_format": "american", "ask": 0.7}]})["sides"][0]
    assert "bid_size" not in side(bid_size=55)
    assert "ask_size" not in side(ask_size=1, ask=None)
    assert not {"bid", "ask", "ask_size"}.intersection(side(bid=0.8, ask=0.4, ask_size=3))
    assert not {"ask", "ask_size"}.intersection(side(bid=0.20, ask=1.1, ask_size=2))


@pytest.mark.parametrize("v", [True, "0.52", {}, [], float("nan"), float("inf"), -1])
def test_bad_exchange_fields_never_appear_or_cancel_the_whole_offer(v):
    result = side(ask=0.6, bid=v, ask_size=v, bid_size=10)
    assert result.get("ask") == 0.6
    assert not {"bid", "ask_size", "bid_size"}.intersection(result)
    assert "ask" not in side(ask=v)
    json.dumps(result, allow_nan=False)
