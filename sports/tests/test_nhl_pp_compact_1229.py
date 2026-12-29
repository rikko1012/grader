"""Spend only the actual compact PP suffix, never a larger read allowance."""
from datetime import timedelta

import pytest

from offer_contracts import new_sports_prices as wire, nhl_period
from sports.new_sports import member_research as mr, nhl_pp_keep, nhl_sources, price_options as prices
from sports.tests.test_nhl_pp_facts_1227 import blocked, db, publish
from sports.tests.test_nhl_pp_keep_1227 import clock
from sports.tests.test_nhl_pp_ready_1228 import _packed
from sports.tests.test_pp_nhl_period_research_1226 import NOW, attach


@pytest.fixture(autouse=True)
def timed(monkeypatch, clock):
    monkeypatch.setenv("SPORTS_NHL_PP_KEEP_1227", "1")
    monkeypatch.setattr(nhl_pp_keep, "time", mr.time)
    monkeypatch.setattr(prices, "time", mr.time)


def limit(doc):
    # Mirror the reservations in attach and _extras, using the real encoder.
    block = doc["research_prices"][wire.PP]
    base = dict(sport="nhl", rows=[], counts={}, feeds=doc["feeds"])
    return (len(prices._encode(base)) + 1024 + len(prices._encode(dict(block, other=[]))) + 100
            + sum(len(prices._encode(group)) + 2 for group in block["other"]))


@pytest.mark.parametrize("short", [0, 1])
def test_exact_last_byte_and_unchanged_expiry(db, monkeypatch, short):
    first, _ = publish(db)
    maximum = limit(first) - short
    monkeypatch.setattr(nhl_sources.Window, "single", blocked)
    doc, shown = publish(db, 60, limit=maximum)
    assert doc["counts"]["nhl_pp_1p_fact_hits"] == 4
    assert doc["counts"]["nhl_pp_1p_sent_logs"] == 4 - short
    assert len(shown) == 5 and all(r.get("research_log") for r in shown[:4])
    assert len(prices._encode(doc)) <= maximum and limit(doc) <= maximum
    assert bool(shown[-1].get("research_log")) == (not short)
    if not short:
        assert limit(doc) == maximum
        at = (NOW + timedelta(seconds=60)).isoformat()
        assert nhl_period.checked(shown[-1]["offer"], shown[-1]["research_log"], at)
        block = doc["research_prices"][wire.PP]
        expiry = wire.ts(at) + wire.ANALYSIS_LIFE
        assert "research_log" not in wire.extra("nhl", block["seen"], block["other"][-1], expiry)[0]


@pytest.mark.parametrize("fault", ["late", "mid_seal", "lock", "prior_only"])
def test_a_spare_period_never_displaces_a_lock_or_outlives_the_pass(db, monkeypatch, clock, fault):
    first, _ = publish(db)
    original, digest = mr.attach, wire.digest
    lock = wire.iso(NOW.timestamp() + 120)

    def read(directory, sport, rows, *args, **kwargs):
        spare = kwargs["metrics"]["_nhl_pp_compact"]
        result = original(directory, sport, rows, *args, **kwargs)
        assert list(spare) == [id(rows[-1])]
        if fault == "late":
            clock[0] = 3
        if fault == "lock":
            rows[-1]["source_lock"] = lock
        if fault == "prior_only":
            spare[id(rows[-1])]["prior_only"] = True
        return result

    def seal(value):
        result = digest(value)
        if (fault == "mid_seal" and isinstance(value, list) and len(value) == 6
                and isinstance(value[-1], dict) and value[-1].get("stat") == "points"):
            clock[0] = 3
        return result

    monkeypatch.setattr(mr, "attach", read)
    monkeypatch.setattr(wire, "digest", seal)
    doc, shown = publish(db, 60, limit=limit(first))
    assert len(shown) == 5 and doc["counts"]["nhl_pp_sent_logs"] == 4
    assert "research_log" not in shown[-1]
    if fault == "lock":
        assert doc["research_prices"][wire.PP]["other"][-1][2][2] == lock


def test_large_mixed_pass_keeps_all_ordinary_bytes_and_queries(db, monkeypatch):
    offers = _packed(db)
    first = attach(db, offers)
    maximum = limit(first)
    old, calls = mr.attach, []
    monkeypatch.setattr(nhl_sources.Window, "single", blocked)

    def original(*args, **kwargs):
        kwargs["metrics"].pop("_nhl_pp_compact", None)
        return old(*args, **kwargs)

    read = nhl_pp_keep.Kept.lookup

    def observe(self, row, *args):
        calls.append(row["offer"]["offer_id"])
        return read(self, row, *args)

    monkeypatch.setattr(nhl_pp_keep.Kept, "lookup", observe)
    with monkeypatch.context() as patch:
        patch.setattr(mr, "attach", original)
        before = attach(db, offers, limit=maximum)
    previous = calls[:]
    calls.clear()
    after = attach(db, offers, limit=maximum)
    assert calls == previous
    assert after["counts"]["nhl_pp_box_reads"] == after["counts"]["nhl_pp_detail_reads"] == 0
    assert before["counts"]["nhl_pp_1p_sent_logs"] < after["counts"]["nhl_pp_1p_sent_logs"] == 324
    assert len(prices._encode(after)) <= maximum and limit(after) == maximum
    assert after["research_prices"] == first["research_prices"]
    for old, new in zip(before["research_prices"][wire.PP]["other"], after["research_prices"][wire.PP]["other"], strict=True):
        assert old[:2] == new[:2] and (not old[2] or old == new)
