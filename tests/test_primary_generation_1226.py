"""Service generation to member visibility. No network, database or member data."""
from copy import deepcopy
from datetime import datetime, timezone
import json
import sys
from types import SimpleNamespace

import pytest

import member_coverage as audit
import primary_offer_parity as parity
import workspace_expansion as expansion
import workspace_newsports as web
from tests.test_pp_period_prices_1226_web import sample as prices
from tests.test_member_watch_1226 import NOW, sample, pack, summary


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(audit, "_CACHED", {})
    monkeypatch.setattr(expansion, "_SNAP", {})
    monkeypatch.setattr(expansion, "_LINKED", {})
    monkeypatch.setattr(expansion, "_watch", lambda *a: None)
    monkeypatch.setenv("SCOUT_MEMBER_COVERAGE", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    monkeypatch.setitem(sys.modules, "supplemental_quotes", SimpleNamespace(CACHE={}))
    monkeypatch.setitem(sys.modules, "self_audit", SimpleNamespace(_CACHE={}))


def news(monkeypatch):
    doc, now = prices(monkeypatch)
    doc["feeds"]["underdog"] = dict(state="ok", at=doc["built_at"])
    return doc, now


def build(monkeypatch, now):
    code, body = web._build(None, "nhl")
    assert code == 200 and b"primary_parity" not in body
    snap = web._SNAP["nhl"]
    monkeypatch.setattr(audit, "_snap", lambda _: snap)
    return json.loads(body), audit._observe("nhl", now + 1, None)


def test_period_prices_not_regular_and_no_provider_ids(monkeypatch):
    doc, now = news(monkeypatch)
    body, evidence = build(monkeypatch, now)
    report = evidence["primary_parity"]
    counts = report["counts"]
    assert report["state"] == "read"
    assert counts["eligible"] == counts["kept"] == len(doc["rows"]) == 1
    assert counts["ladder_prices"] == 6 and counts["ladder_groups"] == 3
    assert len(body["records"]) == 4 and body["coverage"]["period_prices"]["shown"] == 4
    assert not any(counts.get(key) for key in parity.LOSSES)
    assert all(key not in json.dumps(report) for key in ("First Player", "primary", doc["rows"][0]["row_id"]))
    assert not evidence["counts"].get("not_indexed")
    assert audit.assess("nhl", evidence, {}, now + 1, 900)[0] not in ("wrong", "unknown")


@pytest.mark.parametrize("fault,expected", [
    ("identifier", {"source_extra": 1, "source_missing": 1}),
    ("line", {"source_changed": 1}), ("payout", {"source_changed": 1}),
    ("side", {"source_changed": 1}), ("player", {"source_changed": 1}),
    ("period", {"source_changed": 1}), ("revision", {"source_changed": 1}),
    ("dropped", {"source_missing": 1}), ("duplicate", {"source_duplicate": 1})
])
def test_same_size_swaps_price_changes_duplicate_or_failed_render_reach_incidents(monkeypatch, fault, expected):
    doc, now = news(monkeypatch)
    original = web._record
    if fault == "duplicate":
        doc["rows"].append(deepcopy(doc["rows"][0]))

    def damaged(row, *args):
        if fault == "dropped":
            raise ValueError("builder refused an eligible row")
        record = original(row, *args)
        q = record["offer"]
        if fault == "identifier":
            q["offer_id"] = "private-different"
        if fault == "line":
            q["line"] += 1
        if fault == "payout":
            q["under"]["payout"] = 0.5
        if fault == "side":
            q["under"]["offered"] = False
        if fault == "player":
            record["player"]["key"] = "private-other"
        if fault == "period":
            record["market"]["period"] = "first_period"
        if fault == "revision":
            q["revision"] = "private-other"
        return record

    monkeypatch.setattr(web, "_record", damaged)
    body, evidence = build(monkeypatch, now)
    assert len(body["records"]) == (3 if fault == "dropped" else 4)
    for k, n in expected.items():
        assert evidence["counts"][k] == n
        assert audit._observe("nhl", now + 1, None)["counts"][k] == n
    state, detail, _ = audit.assess("nhl", evidence, {}, now + 1, 900)
    assert state == "wrong" and "source " in detail and "private-" not in detail


def test_expired_fixture_and_price_held_separately(monkeypatch):
    doc, now = news(monkeypatch)
    row = doc["rows"][0]
    row["offer"]["start"] = doc["built_at"]
    body, evidence = build(monkeypatch, now)
    assert evidence["primary_parity"]["reasons"] == {"expired": 1}
    assert evidence["primary_parity"]["state"] == "read"
    assert not evidence["counts"].get("source_missing")


def test_declared_but_unread_tail_does_not_prove_complete(monkeypatch):
    doc, now = news(monkeypatch)
    monkeypatch.setattr(web, "MAX_ROWS", 0)
    _, evidence = build(monkeypatch, now)
    assert evidence["primary_parity"]["state"] == "partial"
    assert audit.assess("nhl", evidence, {}, now + 1, 900)[0] == "unknown"


@pytest.mark.parametrize("all_broken", [True, False])
def test_invalid_rows_are_counted_even_when_prices_remain(monkeypatch, all_broken):
    doc, now = news(monkeypatch)
    wrong = dict(doc["rows"][0], row_id="private-invalid-id")
    doc["rows"] = [wrong] if all_broken else [*doc["rows"], wrong]
    _, evidence = build(monkeypatch, now)
    assert evidence["counts"]["source_invalid"] == 1
    assert evidence["primary_parity"]["reasons"] == {"row_id": 1}
    level, text, _ = audit.assess("nhl", evidence, {}, now + 1, 900)
    assert level == ("unknown" if all_broken else "look")
    assert "private-invalid-id" not in text


def test_bounds_never_read_the_unseen_tail(monkeypatch):
    class Unread:
        def __len__(self):
            return parity.LIMIT + 1

        def __iter__(self):
            pytest.fail("inspected an over-limit source")

    report = parity.check({"offers": Unread()}, [], {}, NOW, admitted=[])
    assert report["state"] == "partial" and report["received"] == parity.LIMIT + 1


@pytest.mark.parametrize("sport", ["tennis", "soccer", "nhl", "cfb", "cbb", "wnba", "mlb", "cod", "valorant"])
def test_empty_requires_a_current_price_clock_and_recovers(sport):
    mem = {}
    item = summary(sport=sport)
    item["source_times"]["prizepicks"] = NOW - 300
    assert audit.assess(sport, item, mem, NOW, 900)[0] == "unknown"
    assert audit.assess(sport, item, mem, NOW + audit.SHIFT_S, 900)[0] == "wrong"
    assert audit.assess(sport, summary(sport=sport, at=NOW + audit.SHIFT_S), mem, NOW + audit.SHIFT_S, 900)[0] == "off"
    assert "blind" not in mem


def test_saved_served_generation_uses_its_own_audit(monkeypatch):
    body = pack(sample("tennis"), sport="tennis")
    stub = dict(src=body, body=body, id=17, at=NOW - 4)
    grader = SimpleNamespace(enabled=lambda: True, empty=lambda _: False, _OUT={("tennis", None): stub})
    snap = dict(body=body, at=NOW - 10, index={}, pending_cards={("prizepicks", "r1"): object()},
                primary_parity={"state": "read", "counts": {"source_changed": 1}})
    proof = audit.bind("tennis", snap, None, body, NOW - 2, grader)
    ready = dict(at=NOW - 2, until=NOW + 30, snap_at=NOW - 10, coverage=proof)
    monkeypatch.setitem(sys.modules, "league_ready", SimpleNamespace(_READY={"tennis": ready}, _limits=lambda s: (90,)))
    monkeypatch.setattr(audit, "_snap", lambda _: dict(snap, body=pack(sport="tennis"), primary_parity={"state": "unread"}))
    data = audit._observe("tennis", NOW, grader)
    assert data["evidence"] == "served" and not data["counts"].get("not_indexed")
    assert data["counts"]["source_changed"] == 1 and data["primary_parity"]["state"] == "read"


def tennis(monkeypatch, age=15, *, view=True):
    def iso(t):
        return datetime.fromtimestamp(t, timezone.utc).isoformat()

    raw = dict(platform="prizepicks", sport="tennis", offer_id="private-offer", event_id="tennis:pp:game",
               player_id="tennis:pp:one", player="Test Athlete", role="", team="", opponent="Other",
               match="Test Athlete vs Other", teams=["Test Athlete", "Other"], stat="aces", label="Aces",
               scope="match", variant="standard", start=iso(NOW + 2000), line=4.5,
               sides={"over": {"multiplier": None}}, observed_at=iso(NOW-age), revision="fake")
    sources = {k: dict(ok=True, checked_at=iso(NOW - 5)) for k in audit.PRIMARY}
    doc = dict(offers=[raw], sources=sources, sport="tennis")
    monkeypatch.setattr(expansion, "_current_document", lambda *a, **k: (doc, True))
    monkeypatch.setattr(expansion, "view_only_on", lambda: view)
    monkeypatch.setattr(expansion, "time", SimpleNamespace(time=lambda: NOW))
    _, body = expansion._build(None, "tennis")
    snap = expansion._SNAP["tennis"]
    monkeypatch.setattr(audit, "_snap", lambda _: snap)
    return json.loads(body), snap, audit._observe("tennis", NOW, None)


def test_refreshing_price_only_card_is_indexed_and_missing_card_still_fails(monkeypatch):
    body, snap, data = tennis(monkeypatch)
    assert len(body["records"]) == 1 and len(snap["pending_cards"]) == 1 and not snap["index"]
    assert data["primary_parity"]["counts"]["kept"] == 1 and not data["counts"].get("not_indexed")
    snap["pending_cards"] = {}
    assert audit._observe("tennis", NOW, None)["counts"]["not_indexed"] == 1


def test_explicit_view_only_rollback_is_held_not_lost(monkeypatch):
    body, _, data = tennis(monkeypatch, view=False)
    assert body["records"] == [] and data["primary_parity"]["counts"]["held"] == 1
    assert not data["counts"].get("before_missing") and not data["counts"].get("source_missing")


def test_stale_only_prices_cannot_hide_behind_a_newer_heartbeat(monkeypatch):
    body, _, data = tennis(monkeypatch, age=300)
    assert body["records"] == [] and data["primary_parity"]["state"] == "stale"
    assert audit.assess("tennis", data, {}, NOW, 900)[0] == "unknown"
