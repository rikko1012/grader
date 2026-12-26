"""Adversarial owner coverage probes. No provider, database, web or member reads."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from types import SimpleNamespace
import sys

import pytest

import member_coverage as audit


NOW = 1_798_289_000


def iso(at):
    return datetime.fromtimestamp(at, timezone.utc).isoformat()


def offer(rid="alpha", book="underdog", *, sport="cs2"):
    return {
        "sport": sport,
        "offer": {"platform": book, "offer_id": rid, "revision": "v1", "line": 22.5,
                  "seen_at": iso(NOW - 10), "over": {"offered": True}, "under": {"offered": False}},
        "event": {"id": "match-only-in-fixture", "start_utc": iso(NOW + 6000), "status": "scheduled"},
        "player": {"id": "private-athlete-A", "name": "Café ☀", "key": "private-key"},
        "market": {"stat": "kills", "period": "12"},
        "history": {"l10": {"n": 10, "over": 6, "under": 4, "push": 0}},
        "scout": {"side": "over", "projection": 23.5, "grade": "B", "p_side": 0.56, "units": 1.0},
        "slip_ok": True,
    }


def feeds(pp=NOW - 12, ud=NOW - 10):
    return {"prizepicks": {"at": iso(pp), "state": "empty"}, "underdog": {"at": iso(ud), "state": "ok"}}


def packet(*rows, times=None):
    return json.dumps({"sport": "cs2", "feeds": feeds() if times is None else times,
                       "records": rows}, ensure_ascii=False, separators=(",", ":")).encode()


def snap(body, *, current=None, index=None):
    return {"at": NOW - 1, "gen": 2, "body": body, "feeds": feeds() if current is None else current,
            "index": {("underdog", "alpha"): {}} if index is None else index}


def observe(monkeypatch, source, final, current, *, made=NOW - 1, seen=None):
    built = {"src": source, "body": final, "at": made, "id": 44}
    if seen is not None:
        built["seen"] = seen
    grader = SimpleNamespace(enabled=lambda: True, _OUT={("cs2", None): built}, empty=lambda _: False)
    monkeypatch.setattr(audit, "_snap", lambda sport: current)
    monkeypatch.setattr(audit, "_CACHED", {})
    return audit._observe("cs2", NOW, grader)


def decision(info, mem=None, now=NOW):
    return audit.assess("cs2", info, {} if mem is None else mem, now, 3600)[0]


def report(before, after, *, pp=NOW-12, ud=NOW-10):
    return {**audit.measure("cs2", packet(*before), packet(*after)), "state": "read",
            "source_times": {"prizepicks": pp, "underdog": ud}, "at": NOW - 2,
            "states": {"prizepicks": "empty", "underdog": "ok"}, "index_checked": True}


def test_complete_same_snapshot_is_healthy_and_the_report_contains_no_names_or_ids(monkeypatch):
    source = packet(offer())
    data = observe(monkeypatch, source, source, snap(source), made=NOW-7200, seen=NOW-3)
    assert decision(data) == "good"
    for value in ["alpha", "private-athlete", "private-key", "match-only-in-fixture", "Caf"]:
        assert value not in json.dumps(data)


@pytest.mark.parametrize("change", ["side", "event", "revision", "stat", "player"])
def test_equal_totals_cannot_hide_a_moved_offer(change):
    before = offer()
    after = deepcopy(before)
    if change == "side":
        after["offer"]["under"]["offered"] = True
    elif change == "event":
        after["event"]["id"] = "different-match"
    elif change == "revision":
        after["offer"]["revision"] = "v2"
    elif change == "stat":
        after["market"]["stat"] = "headshots"
    else:
        after["player"]["id"] = "other"
    data = report([before], [after])
    assert decision(data) == "wrong"


def test_a_slip_cannot_recommend_an_unavailable_side():
    row = offer()
    row["scout"]["side"] = "under"
    assert decision(report([row], [row])) == "wrong"


def test_offered_primary_line_without_a_grade_is_not_fully_covered():
    row = offer()
    row["scout"].update(grade=None, units=0)
    row["slip_ok"] = False
    assert decision(report([row], [row])) != "good"


def test_numeric_card_keys_and_warming_ids_are_the_same_identity_as_the_row():
    raw = packet(offer(123), offer(456))
    stats = audit.measure("cs2", raw, raw, index={("underdog", 123): {}}, warming={("underdog", 456): {}})
    assert not stats["counts"].get("not_indexed")


def test_numeric_key_cannot_excuse_the_wrong_book():
    raw = packet(offer(123))
    stats = audit.measure("cs2", raw, raw, index={("prizepicks", 123): {}})
    assert stats["counts"].get("not_indexed") == 1


def test_old_board_cannot_borrow_new_feed_receipts_and_clear_a_loss(monkeypatch):
    prior = packet(offer(), times=feeds(NOW-5400, NOW-5399))
    latest = packet(offer("replacement"))
    data = observe(monkeypatch, prior, prior, snap(latest), made=NOW-5400)
    state = {"loss": NOW-3600}
    assert decision(data, state) in ("unknown", "wrong")
    assert state.get("loss")


def test_clock_regression_in_one_book_cannot_be_hidden_by_the_minimum():
    row = offer()
    memory = {}
    assert decision(report([row], [row], pp=NOW-100, ud=NOW-5), memory) == "good"
    state = decision(report([row], [row], pp=NOW-90, ud=NOW-60), memory)
    assert state in ("unknown", "wrong")


@pytest.mark.parametrize("bad", [
    b'{"records":[]',
    b'{"records":[]}{"records":[]}',
    b'{"records":[],"records":[{}]}',
    b'{"nested":{"records":[]},"records":[{}]}',
    b'{"records":[{},]}',
])
def test_malformed_or_ambiguous_board_cannot_pass_as_a_verified_empty(bad):
    try:
        rows = list(audit._records(bad))
    except (ValueError, TypeError):
        return
    assert bad.startswith(b'{"nested":') and rows == [{}]


def test_two_current_consistent_reads_can_confirm_an_empty_after_a_real_loss():
    row, memory = offer(), {}
    loss = report([row], [], pp=NOW-100, ud=NOW-90)
    assert decision(loss, memory) == "wrong"
    first = report([], [], pp=NOW-60, ud=NOW-50)
    first["states"]["underdog"] = "empty"
    assert decision(first, memory) in ("unknown", "wrong")
    second = report([], [], pp=NOW-30, ud=NOW-20)
    second["states"]["underdog"] = "empty"
    assert decision(second, memory) == "off"


def test_real_empty_first_poll_and_a_chunk_boundary_in_a_name_are_readable(monkeypatch):
    monkeypatch.setattr(audit, "CHUNK", 19)
    row = offer()
    assert list(audit._records(packet(row))) == [row]
    assert list(audit._records(packet())) == []


def test_reference_prices_do_not_create_a_fake_missing_primary_leg():
    row = offer("x", book="draftkings")
    row["offer"]["over"]["offered"] = False
    row.update(extra={"reference_only": True}, slip_ok=False, research_only=True)
    row["scout"].update(units=0, grade=None)
    assert decision(report([row], [row])) != "wrong"
