"""Keep the observer bounded without omitting any displayed price or primary evidence."""
import sys

import pytest

import member_coverage as audit
from tests.test_member_coverage_losses_1226 import cache, isolated, level, observe, price, tail
from tests.test_member_watch_1226 import pack, sample


@pytest.mark.parametrize("case", ["identical", "invalid_second_side", "changed", "regraded", "truncated"])
def test_validate_each_price_and_decode_identical_attachment_once(monkeypatch, case):
    base = pack(sample())
    row = price()
    if case == "invalid_second_side":
        row["offer"]["under"] = {"offered": True, "ask": 1.0}
    expected = tail(row)
    if case == "changed":
        row["offer"]["over"]["ask"] = .54
    elif case == "regraded":
        row["scout"]["grade"] = "A"
    shown = tail(row)
    assert len(expected) == len(shown)
    if case == "truncated":
        shown = expected = expected[:-1]
    cache(base, expected, shown, card=b"not-a-board")
    attached = sys.modules["supplemental_quotes"].CACHE["nba"][5]
    original, reads = audit._items, []

    def count(data, offset):
        reads.append(id(data))
        return original(data, offset)

    monkeypatch.setattr(audit, "_items", count)
    index = {("prizepicks", "r1"): {}}
    result = observe(monkeypatch, base, index=index)
    assert reads.count(id(attached)) == reads.count(id(base)) == 1
    assert reads.count(id(expected)) == int(shown != expected)
    if case in ("invalid_second_side", "truncated"):
        assert result["counts"]["invalid_prices"] == 1 and level(result) == "wrong"
    elif case == "changed":
        assert result["counts"]["changed_prices"] == 1 and level(result) == "wrong"
    else:
        assert result["prices"] == {"novig_rows": {"novig": 1}} and level(result) == "good"
    reads.clear()
    assert observe(monkeypatch, base, index=index) == result
    assert not reads


def test_reconcile_each_primary_signature_once_including_an_updated_second_side(monkeypatch):
    raw, changed = sample(), sample()
    changed["offer"]["under"]["payout"] = 1.2
    original, seen = audit._signature, []

    def count(row):
        seen.append(row["offer"]["under"].get("payout"))
        return original(row)

    monkeypatch.setattr(audit, "_signature", count)
    report = audit.measure("nba", pack(raw), pack(changed))
    assert report["counts"]["mismatched"] == 1
    assert report["counts"]["history_ready"] == report["counts"]["tracked"] == 1
    assert seen == [None, 1.2]
