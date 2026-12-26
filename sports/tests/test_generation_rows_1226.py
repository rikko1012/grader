"""Permanently missing prices and repaired slates are different observations."""
from datetime import timedelta
import json

import pytest

from sports.new_sports import current_quotes as current, member
from sports.tests import test_new_sports_member_1211 as fx
from sports.tests.test_current_quotes_1213 import clean, put, read


def source(tmp_path, **opts):
    data = [fx.offer(oid="private-A"), fx.offer(oid="private-B", line=2.5)]
    fx.offers_file(tmp_path, "wnba", data, built=fx.NOW)
    return member.build(tmp_path, "wnba", now=fx.NOW, env={}, **opts)


@pytest.mark.parametrize("cause", ["identifier", "offer_id", "line", "side", "payout", "event_id", "observed_at"])
def test_equal_count_swaps_fail_at_service_boundary(tmp_path, monkeypatch, cause):
    original = member._bare_row

    def substitute(sport, rid, o, now, **kw):
        row = original(sport, rid, o, now, **kw)
        if o["offer_id"] == "private-B":
            if cause == "identifier":
                row["row_id"] = member.row_id(sport, o["platform"], "private-C")
            elif cause == "side":
                row["offer"]["sides"] = {"over": {"multiplier": 2.0}}
            elif cause == "payout":
                row["offer"]["sides"]["over"]["multiplier"] = 2.75
            elif cause == "line":
                row["offer"]["line"] += 0.5
            else:
                row["offer"][cause] = "private-changed"
        return row

    monkeypatch.setattr(member, "_bare_row", substitute)
    doc = source(tmp_path)
    counts = doc["counts"]
    assert len(doc["rows"]) == counts["prices_prizepicks_expected"] == 2
    if cause == "identifier":
        assert counts["prices_prizepicks_extra"] == counts["prices_prizepicks_missing"] == 1
    else:
        assert counts["prices_prizepicks_changed"] == 1
    assert "private-" not in json.dumps(counts)


def test_capacity_retains_the_pretrim_count(tmp_path):
    doc = source(tmp_path, max_rows=1)
    assert len(doc["rows"]) == doc["counts"]["over_row_cap"] == 1
    assert doc["counts"]["prices_prizepicks_expected"] == 2


def test_budget_partial_then_same_capture_repaired(tmp_path):
    doc = source(tmp_path, budget_s=-1)
    assert not doc["rows"] and doc["counts"]["prices_prizepicks_unexamined"] == 2
    member.write(tmp_path / "wnba" / member.SNAPSHOT_NAME, doc)
    put(tmp_path, [fx.offer(oid="private-A"), fx.offer(oid="private-B", line=2.5)], secs=0)
    current_doc = read(tmp_path)
    assert len(current_doc["rows"]) == current_doc["counts"]["prices_prizepicks_expected"] == 2
    assert "prices_prizepicks_unexamined" not in current_doc["counts"]
    assert current_doc["counts"]["not_examined_budget"] == 2


def test_fresh_capture_has_its_own_unexplained_omission(tmp_path, monkeypatch):
    put(tmp_path, [fx.offer(), fx.offer(oid="private-B")])
    original = current._reconcile

    def refuse(sport, rid, offer, *args):
        if offer["offer_id"] == "private-B":
            raise ValueError("invalid receipt")
        return original(sport, rid, offer, *args)

    monkeypatch.setattr(current, "_reconcile", refuse)
    doc = read(tmp_path)
    assert len(doc["rows"]) == doc["counts"]["prices_prizepicks_missing"] == 1
    assert doc["counts"]["prices_prizepicks_expected"] == 2


def test_verified_closed_fixture_does_not_manufacture_a_loss():
    fresh = fx.offer(seen=fx.NOW)
    rid = member.row_id("wnba", "prizepicks", fresh["offer_id"])
    prior = dict(rows=[dict(row_id=rid, offer=fresh, source_lock=fx.iso(fx.NOW - timedelta(seconds=10)))])
    captures = {"prizepicks": (fx.NOW, {rid: fresh})}
    doc = current._combine("wnba", None, prior, captures, fx.NOW)
    assert not doc["rows"] and "prices_prizepicks_expected" not in doc["counts"]
    assert "prices_prizepicks_missing" not in doc["counts"]


def test_confirmed_duplicates_and_conflicts_are_not_missing(tmp_path):
    a, b = fx.offer(), fx.offer(oid="secondary")
    fx.offers_file(tmp_path, "wnba", [a, a, b, dict(b, line=b["line"] + 1)], built=fx.NOW)
    doc = member.build(tmp_path, "wnba", now=fx.NOW, env={})
    counts = doc["counts"]
    assert counts["duplicate_conflict"] == 2 and counts["duplicate_offer"] == 1
    assert counts["prices_prizepicks_expected"] == len(doc["rows"]) == 1
    assert "prices_prizepicks_missing" not in counts
