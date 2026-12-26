"""Only the current worker's count proof controls worker losses."""
import json

import pytest

from tests.test_primary_generation_1226 import audit, build, isolated, news


@pytest.mark.parametrize("proof,signal", [
    ({"prices_prizepicks_expected": 2, "over_row_cap": 1}, "worker_missing"),
    ({"prices_prizepicks_expected": 0}, "worker_extra"),
    ({"prices_prizepicks_expected": 1, "prices_prizepicks_changed": 1}, "worker_changed"),
    ({"prices_prizepicks_expected": 1, "prices_prizepicks_missing": 1, "prices_prizepicks_extra": 1}, "worker_missing"),
])
def test_same_size_identity_faults_and_postcap_losses_reach_the_owner(monkeypatch, proof, signal):
    doc, now = news(monkeypatch)
    doc["counts"] = proof
    body, item = build(monkeypatch, now)
    assert item["counts"][signal] == 1 and "prices_prizepicks_" not in json.dumps(body)
    if "prices_prizepicks_extra" in proof:
        assert item["counts"]["worker_extra"] == 1
    level, detail, _ = audit.assess("nhl", item, {}, now + 1, 900)
    assert level == "wrong" and signal.replace("_", " ") in detail


def test_base_worker_counters_do_not_override_a_repaired_generation(monkeypatch):
    doc, now = news(monkeypatch)
    doc["counts"] = dict(prices_prizepicks_expected=1, not_examined_budget=9, over_byte_cap=3, withheld_transient=2)
    _, item = build(monkeypatch, now)
    assert item["primary_parity"]["state"] == "read"
    assert audit.assess("nhl", item, {}, now + 1, 900)[0] in ("good", "look")


@pytest.mark.parametrize("fields", [
    dict(prices_prizepicks_expected=1, prices_prizepicks_unexamined=1),
    dict(prices_prizepicks_expected=0, prices_prizepicks_changed=1),
    dict(prices_prizepicks_expected=True), dict(prices_prizepicks_expected=1000000)
])
def test_worker_partial_invalid_or_overflow_cannot_clear_a_loss(monkeypatch, fields):
    doc, now = news(monkeypatch)
    doc["counts"] = fields
    _, item = build(monkeypatch, now)
    assert item["primary_parity"]["state"] in ("partial", "unread")
    mem = {"loss": {"prizepicks": now - 80}}
    assert audit.assess("nhl", item, mem, now + 1, 900)[0] == "unknown"
    assert "loss" in mem
