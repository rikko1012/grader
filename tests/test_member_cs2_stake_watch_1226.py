"""The owner watchdog must see a bad member stake even when the grader drops a hold."""
import sys
from types import SimpleNamespace

import pytest

import member_coverage as audit
from tests.test_member_coverage_audit_1226 import NOW, iso, offer, packet


def decision(rid="alpha", *, stat="kills", **fields):
    row = offer(rid)
    row["market"]["stat"] = stat
    row["scout"].update(units_model=0., model_version="fixture", forecast_at=iso(NOW - 200))
    row["scout"].update(fields)
    return row


def test_detects_only_native_zero_leans_and_explicit_holds(monkeypatch):
    # Reproduce the mix of 34 offers, including five held letters, two valid
    # positive letters and nine zero-allocation headshots with positive units.
    monkeypatch.setitem(sys.modules, "grade_every", SimpleNamespace(_binding_offer=lambda _: None))
    rows = [decision(str(i), ga="ga-1", grade=None if i < 9 else "B", units=.5) for i in range(14)]
    rows += [decision(str(i), stat="hs", grade=None, units=.5) for i in range(14, 23)]
    rows += [decision(str(i), stat="hs", grade="B-", units=.5) for i in range(23, 25)]
    rows += [decision(str(i), ga="ga-1", grade=None, units=0.) for i in range(25, 28)]
    rows += [decision(str(i), stat="hs", grade=None, units=0.) for i in range(28, 33)]
    rows += [decision("33", stat="hs", grade="B-", units=0.)]
    body = packet(*rows)
    item = audit.measure("cs2", body, body)
    assert item["counts"]["listed"] == 34
    assert item["counts"]["stake_conflict"] == 23
    assert item["markets"]["underdog|kills|12"]["stake_conflict"] == 14
    assert item["markets"]["underdog|hs|12"]["stake_conflict"] == 9
    item.update(state="read", at=NOW, source_times={k: NOW for k in audit.PRIMARY}, index_checked=True)
    level, message, _ = audit.assess("cs2", item, {}, NOW, NOW - 4000)
    assert level == "wrong" and "stake conflict 23" in message


@pytest.mark.parametrize("fields", [{"letter_held": True}, {"ga": "ga-1"}, {"grade": "LEAN"}, {"stat": "hs", "grade": None}])
def test_original_offer_still_blocks_rewritten_member_view(fields):
    source = packet(decision(units=0., **fields))
    final = packet(decision(units=1., ap="ap-1"))
    assert audit.measure("cs2", source, final)["counts"]["stake_conflict"] == 1
    assert "stake_conflict" not in audit.measure("cs2", source, source)["counts"]


@pytest.mark.parametrize("fields", [{}, {"grade": "B-"}, {"grade": None, "ap": True}, {"grade": "Lean", "units_model": .5},
                                    {"grade": None, "forecast_at": None}, {"grade": None, "model_version": None},
                                    {"grade": None, "units_model": False}, {"grade": None, "stat": "points"}])
def test_no_alert_for_ordinary_letters_or_insufficient_evidence(fields):
    row = decision(**fields)
    assert "stake_conflict" not in audit._offer_errors("cs2", row, 0)
