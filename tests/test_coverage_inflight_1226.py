"""Verify only an exact completed primary grade while its price attachment is in progress."""
import sys
from types import SimpleNamespace

import pytest

import grade_every as grader
import league_ready
import member_coverage as audit
import workspace_api as api
import workspace_listings as listings
import workspace_ready
from tests.test_member_watch_1226 import NOW, pack, sample


@pytest.fixture
def clock(monkeypatch):
    t = [NOW]
    monkeypatch.setattr(audit.time, "time", lambda: t[0])
    monkeypatch.setenv("SCOUT_MEMBER_COVERAGE", "1")
    monkeypatch.setattr(grader, "_OUT", {})
    monkeypatch.setattr(grader, "enabled", lambda: True)
    monkeypatch.setattr(grader, "empty", lambda _: False)
    monkeypatch.setattr(audit, "_CACHED", {})
    monkeypatch.setattr(listings, "LIVE", {})
    monkeypatch.setattr(workspace_ready, "_READY", {})
    monkeypatch.setattr(league_ready, "_READY", {})
    monkeypatch.setitem(sys.modules, "self_audit", SimpleNamespace(_CACHE={}))
    monkeypatch.setitem(sys.modules, "supplemental_quotes", SimpleNamespace(CACHE={}))
    return t


def state(sport, at=NOW-1, missing=False, quote_only=False):
    raw = pack(sample(sport), sport=sport, at=NOW-10, coverage={"quote_only": quote_only})
    cards = {} if missing else {("prizepicks", "r1"): object()}
    snap = dict(gen=3, at=NOW-5, body=raw, index=cards, price_due=NOW+40)
    view = None
    if sport in ("nba", "nfl"):
        snap.update(body=pack(sport=sport), index={})
        view = dict(at=at, stop=NOW+40, gen=3, body=raw, cards=cards)
    else:
        snap.update(pending_cards=cards, index={}, primary_parity={"state": "read", "counts": {}})
    graded = bytes(bytearray(raw))
    built = dict(src=raw, body=graded, at=at, id=211)
    grader._OUT[sport, None] = built
    return snap, view, built


@pytest.mark.parametrize("sport", ["nba", "nfl", "soccer", "tennis"])
@pytest.mark.parametrize("missing", [False, True])
def test_a_complete_grade_keeps_exact_index_while_comparison_prices_are_attached(monkeypatch, clock, sport, missing):
    snap, view, built = state(sport, missing=missing)
    actual = []
    swap(monkeypatch, sport, snap, view, built)
    def compare(s, src, base, lead):
        assert s == sport and src is snap and base is built["body"]
        actual.append(audit._observe(sport, NOW, grader))
        return base+b" tail"
    monkeypatch.setattr(api, "_with_comparison", compare)
    response = assemble(sport)
    assert response[0] == built["body"] + b" tail" and response[1] is snap
    item, = actual
    assert item["state"] == "read" and item["index_checked"] is True
    assert item["evidence"] == "preparing" and item["at"] == NOW-1
    assert item["price_pending"] is True and not item.get("price_checked")
    assert sport not in audit._PREPARING
    assert item["counts"].get("not_indexed", 0) == int(missing)
    if sport in ("soccer", "tennis"):
        assert item["primary_parity"] is snap["primary_parity"]
    assert audit._observe(sport, NOW, grader)["state"] == "waiting"


def swap(monkeypatch, sport, snap, view, built):
    newer = dict(body=pack(sample(sport, rid="replacement"), sport=sport), index={}, gen=4, at=NOW)
    monkeypatch.setattr(audit, "_snap", lambda _: newer)
    monkeypatch.setattr(api, "_league_snapshot", lambda *_: snap)
    monkeypatch.setattr(api, "_adapter", lambda _: SimpleNamespace(snapshot=lambda *_: snap))
    monkeypatch.setattr(listings, "view", lambda *_: view)
    monkeypatch.setattr(api, "_held_body", lambda _, raw, __: raw)
    monkeypatch.setattr(grader, "board_body", lambda *a, **k: built["body"])
    monkeypatch.setattr(grader, "tail_body", lambda s, b, result, **kw: result)


def assemble(sport):
    return (api._league_board if sport in ("nba", "nfl") else api._ready_board)(None, sport)


@pytest.mark.parametrize("case", ["expired", "price", "exchange", "stalled", "failed", "swapped",
                                  "changed", "superseded", "unknown", "quote_only", "off", "late"])
def test_an_unproved_preparation_stays_unknown(monkeypatch, clock, case):
    sport = "soccer" if case in ("price", "quote_only", "unknown") else "nba"
    snap, view, built = state(sport, quote_only=case=="quote_only")
    swap(monkeypatch, sport, snap, view, built)
    if case == "expired":
        view["stop"] = NOW
    elif case == "price":
        snap["price_due"] = NOW
    elif case == "exchange":
        snap["exchange_due"] = NOW
    elif case == "stalled":
        snap["at"] = NOW - 500
    elif case == "failed":
        built["failures"] = 1
    elif case == "swapped":
        built["src"] += b" "
    elif case == "changed":
        view["gen"] += 1
    elif case == "unknown":
        snap["index"] = None
    elif case == "off":
        monkeypatch.setenv("SCOUT_MEMBER_COVERAGE", "0")
    def compare(*args):
        if case == "superseded":
            grader._OUT[sport, None] = dict(built, id=212)
        elif case == "late":
            clock[0] += 30
        assert audit._observe(sport, NOW, grader)["state"] == "waiting"
        return built["body"]
    monkeypatch.setattr(api, "_with_comparison", compare)
    assert assemble(sport)[0] is built["body"]


def test_comparison_failure_always_releases_the_snapshot(monkeypatch, clock):
    sport = "nfl"
    snap, view, built = state(sport)
    swap(monkeypatch, sport, snap, view, built)
    def compare(*args):
        assert audit._observe(sport, NOW, grader)["state"] == "read"
        raise ValueError("attachment unavailable")
    monkeypatch.setattr(api, "_with_comparison", compare)
    with pytest.raises(ValueError, match="attachment unavailable"):
        assemble(sport)
    assert audit._observe(sport, NOW, grader)["state"] == "waiting"


@pytest.mark.parametrize("sport", ["nba", "nfl", "soccer", "tennis"])
def test_fresh_receipt_finishing_during_a_multi_sport_read_uses_the_actual_read_time(monkeypatch, clock, sport):
    clock[0] = NOW + 6
    snap, view, built = state(sport, at=NOW+3)
    proof = audit.bind(sport, snap, view, built["body"], NOW+4, grader)
    owner = workspace_ready if view else league_ready
    owner._READY[sport] = {"at": NOW+4, "snap_at": NOW-5, "coverage": proof, "until": NOW+7}
    monkeypatch.setattr(audit, "_snap", lambda _: {})
    item = audit._observe(sport, NOW, grader)
    assert item.get("evidence") == "served" and item.get("index_checked")
    clock[0] = NOW + 7
    assert audit._observe(sport, NOW, grader)["state"] == "waiting"
    clock[0] = NOW + 2
    assert audit._observe(sport, NOW, grader)["state"] == "waiting"


def test_launch_time_does_not_extend_listing_deadline(monkeypatch, clock):
    snap, view, built = state("nfl", at=NOW+2)
    monkeypatch.setattr(audit, "_snap", lambda _: snap)
    listings.LIVE["nfl"] = view
    clock[0] = NOW+3
    assert audit._observe("nfl", NOW, grader)["state"] == "read"
    view.update(at=NOW-1, stop=NOW+3)
    assert audit._observe("nfl", NOW, grader)["state"] == "waiting"


@pytest.mark.parametrize("cause", ["no_ready_board", "no_ready_index", "grade_changed", "ready_expired",
                                   "ready_in_future", "grade_failed", "no_grade"])
def test_wait_reasons_use_only_fixed_codes(monkeypatch, clock, cause):
    snap, view, built = state("nfl")
    proof = audit.bind("nfl", snap, view, built["body"], NOW, grader)
    entry = dict(at=NOW-2, snap_at=NOW-5, until=NOW+2, coverage=proof)
    if cause != "no_ready_board":
        workspace_ready._READY["nfl"] = entry
    if cause == "no_ready_index":
        entry["coverage"] = None
    if cause == "grade_changed":
        built["id"] += 1
    if cause == "ready_expired":
        entry["hard"] = NOW
    if cause == "ready_in_future":
        entry["at"] = NOW+1
    if cause == "grade_failed":
        built["failures"] = 1
    if cause == "no_grade":
        grader._OUT.clear()
    monkeypatch.setattr(audit, "_snap", lambda _: {})
    report = audit._observe("nfl", NOW, grader)
    assert report["state"] == "waiting" and report["cause"] == cause


def test_live_attachment_never_reuses_a_mutable_index_or_clears_a_price_loss(monkeypatch, clock):
    sport = "nba"
    snap, view, built = state(sport)
    swap(monkeypatch, sport, snap, view, built)
    def compare(*args):
        item = audit._observe(sport, NOW, grader)
        assert item.get("price_pending")
        level = audit.assess(sport, item, {"price_loss": NOW-10}, NOW, 3600)[0]
        assert level == "unknown"
        view["cards"].clear()
        following = audit._observe(sport, NOW, grader)
        assert following["counts"]["not_indexed"] == 1
        return built["body"]
    monkeypatch.setattr(api, "_with_comparison", compare)
    assert assemble(sport)[0] is built["body"]


def test_no_card_walk_or_copy_on_the_builder_path(monkeypatch, clock):
    sport = "nfl"
    snap, view, built = state(sport)
    swap(monkeypatch, sport, snap, view, built)
    class NeverIterate(dict):
        def __iter__(self):
            pytest.fail("walked the card index")
        def __len__(self):
            pytest.fail("counted the card index")
    view["cards"] = NeverIterate()
    monkeypatch.setattr(audit, "bind", lambda *a: pytest.fail("bound on the builder path"))
    monkeypatch.setattr(audit, "measure", lambda *a: pytest.fail("measured on the builder path"))
    monkeypatch.setattr(api, "_with_comparison", lambda *a: built["body"])
    assert assemble(sport)[0] is built["body"]
    assert not audit._PREPARING
