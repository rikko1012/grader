"""A moving provider and a healthy member board may be sampled out of phase."""
import json

import pytest

from tests.test_cs2_line_watch_1226 import (
    NOW, UD, PP, grade_every, isolated, iso, publish, watch, workspace_api,  # noqa: F401
)


def missed(book, t, between=None):
    srv = publish(book, at=t - 10)
    if between:
        snap, hit = between
        workspace_api._SNAP.update(snap)
        grade_every._OUT["cs2", None] = hit
    else:
        workspace_api._SNAP["at"] = t - 100
    return watch.coverage(srv, t)[book][1]


def mid_cycle(book, t):
    publish(book, at=t)
    return dict(workspace_api._SNAP), dict(grade_every._OUT["cs2", None])


@pytest.mark.parametrize("book", [UD, PP])
def test_in_between_completion_resets_only_the_exact_board_wait(book):
    assert missed(book, NOW)["hs"]["waiting"] == 1
    mid = mid_cycle(book, NOW + 102)
    sample = missed(book, NOW + 300, mid)
    for part in sample.values():
        assert part["waiting"] == 1 and not part["overdue"]
        assert not part["member"]  # newer feed is still in flight
        assert part["intermediate_delivery"] == 1
    # Observing that same completion again cannot conceal a subsequent stall.
    sample = missed(book, NOW + 600, mid)
    assert sample["hs"]["overdue"] == 1 and sample["kills"]["overdue"] == 1
    assert "overdue" in watch.summary(sample)[1]
    assert watch.report(publish(book, at=NOW + 609), NOW + 620)[book][1] == 0


@pytest.mark.parametrize("book", [UD, PP])
@pytest.mark.parametrize("bad", ["line", "snapshot", "old", "side", "index", "missing", "failed",
                                  "metadata", "future", "alternate", "moved", "not_graded", "withdrawn"])
def test_a_partial_or_unrelated_snapshot_never_erases_the_delay(book, bad):
    missed(book, NOW)
    mid = mid_cycle(book, NOW + 118 if bad != "old" else NOW - 40)
    snap, hit = mid
    row = next(r for r in snap["last"][book]["rows"] if r["prop"] == "hs")
    key = book, row["id"]
    if bad == "line":
        row["line"] += 1
    elif bad == "snapshot":
        hit["src"] = b"different"
    elif bad == "side":
        row["under_available"] = False
    elif bad == "index":
        del snap["index"][key]
    elif bad == "missing":
        doc = json.loads(hit["body"])
        doc["records"] = [r for r in doc["records"] if r["offer"]["offer_id"] != key[1]]
        hit["body"] = json.dumps(doc).encode()
    elif bad == "failed":
        hit["failures"] = 1
    elif bad == "metadata":
        snap["feeds"][book]["at"] = iso(NOW + 55)
    elif bad == "future":
        snap["at"] = NOW + 360
    elif bad == "alternate":
        row["alt"] = True
    elif bad == "moved":
        row["graded_line"] += 1
    elif bad == "not_graded":
        row["side"] = None
    elif bad == "withdrawn":
        snap["feeds"][book]["state"] = "empty"
    sample = missed(book, NOW + 300, mid)
    assert sample["hs"]["overdue"] == 1 and not sample["hs"]["intermediate_delivery"]
    if bad in ("line", "side", "missing", "index", "alternate", "moved", "not_graded"):
        assert sample["kills"]["overdue"] == 0 and sample["kills"]["intermediate_delivery"] == 1


@pytest.mark.parametrize("book", [UD, PP])
def test_completed_member_before_next_refresh_breaks_a_false_gap(book, monkeypatch):
    missed(book, NOW)
    snap, hit = mid_cycle(book, NOW + 65)
    # Publish through the real single-flight completion path, then let the
    # provider and source snapshot both advance before the next site check.
    monkeypatch.setattr(grade_every, "build", lambda *a, **kw: (hit["body"], {}, {}))
    monkeypatch.setattr(grade_every.time, "time", lambda: NOW + 70)
    assert grade_every._make(("cs2", None), snap["body"]) == hit["body"]
    sample = missed(book, NOW+300)
    assert sample["hs"]["waiting"] == 1 and not sample["hs"]["overdue"]
    assert missed(book, NOW+600)["hs"]["overdue"] == 1


@pytest.mark.parametrize("invalid", ["no_record", "bad_body", "duplicate", "not_same", "missing_index",
                                    "different_line", "new_under", "no_side", "no_timestamp", "stale"])
def test_observe_completed_does_not_clear_an_unproved_offer(invalid):
    missed(UD, NOW)
    snap, hit = mid_cycle(UD, NOW+65)
    row = snap["index"][UD, "private-hs-id"]
    at = NOW+70
    if invalid == "bad_body":
        hit["body"] = hit["body"][:-1]
    if invalid == "not_same":
        hit["src"] = b"unrelated"
    if invalid == "missing_index":
        snap["index"].pop((UD, row["id"]))
    if invalid == "different_line":
        row["line"] += 1
    if invalid == "new_under":
        row["graded_sides"] = {"under": False}
    if invalid == "no_side":
        row.pop("side")
    if invalid == "no_timestamp":
        row.pop("graded_at")
    if invalid == "stale":
        at += 601
    if invalid == "duplicate":
        doc = json.loads(hit["body"])
        doc["records"] *= 2
        hit["body"] = json.dumps(doc).encode()
    if invalid == "no_record":
        doc = json.loads(hit["body"])
        doc["records"] = [r for r in doc["records"] if r["offer"]["offer_id"] != "private-hs-id"]
        hit["body"] = json.dumps(doc).encode()
    watch.completed(hit, at)
    assert missed(UD, NOW+300)["hs"]["overdue"] == 1


def test_absent_or_failed_observer_never_changes_a_user_answer(monkeypatch):
    _, hit = mid_cycle(UD, NOW)
    def failure(*a):
        raise RuntimeError
    monkeypatch.setattr(watch, "completed", failure)
    monkeypatch.setattr(grade_every, "build", lambda *a, **kw: (hit["body"], {}, {}))
    assert grade_every._make(("cs2", None), hit["src"]) == hit["body"]
