"""Daily picks use the same stake, scope and push evidence as an actual board."""

from datetime import UTC, datetime, timedelta

import pytest

import potd
import slip_quality
from tests.test_potd import board_of, fake_checks, rec
from tests.workspace_fixture import iso

NOW = datetime(2026, 12, 15, 6, 30, tzinfo=UTC)
DAY = "2026-12-15"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(potd, "path", lambda: tmp_path / "potd.json")
    potd.reset()
    yield
    potd.reset()


def maker(p, *, delay=4, push=0, **kw):
    r = rec("cs2", p=p, start=iso(NOW + timedelta(hours=delay)), **kw)
    r["scout"].update(p_under=None, p_push=push)
    r["market"].update(stat="kills", period="map1")
    r["offer"]["line"] = 19 if push else 19.5
    return r


def test_clock_uses_standard_slate_on_open_days_and_ignores_older_demon_clock(monkeypatch):
    items = board_of(maker(0.87, delay=2.5, lt="demon"), maker(0.61, delay=4))
    monkeypatch.setattr(potd, "board", lambda *_: ({}, items))
    monkeypatch.setattr(potd, "choose", lambda *_: pytest.fail("too soon"))
    potd._first_start("cs2", DAY, items[0][1]["event"]["start_utc"])
    potd.tick_sport(None, "cs2", NOW)
    doc = potd.sport_doc("cs2", False, NOW)
    assert potd._ts(doc["next_pick_at"]) == NOW + timedelta(hours=2)


def test_daily_order_respects_caps_and_counts_push_mass_once():
    items = board_of(
        maker(0.664, stake_reason="recent record disagrees"),
        maker(0.654, push=0.1065),
        maker(0.642),
        maker(0.90, units_model=0),
        maker(0.85, chance_withheld=True),
        maker(0.81, push=-0.1),
    )
    order = [r["scout"]["p_side"] for k, r in potd.ranked("cs2", items, NOW, DAY)]
    assert order == [0.642, 0.654, 0.664]


def test_daily_score_uses_only_its_own_period_and_saved_decided_results():
    rows = [
        {"scope": "1", "prop": "kills", "p": 0.621, "over": int(i < 20), "match": str(i)} for i in range(100)
    ]
    table = slip_quality.calibration_table(slip_quality.units_from_p1({"rows": rows}))
    items = board_of(maker(0.621), maker(0.61))
    items[1][1]["market"]["period"] = "maps12"
    ranked = potd.ranked("cs2", items, NOW, DAY, table)
    assert ranked[0][1]["scout"]["p_side"] == 0.61
    assert [r["scout"]["p_side"] for _, r in items] == [0.621, 0.61]


def test_exact_side_stats_travel_with_receipt_without_advancing_a_prior_pick():
    r = maker(0.65, push=0.10)
    r["history"] = {"l10": {"over": 6, "under": 3, "n": 10, "push": 1}}
    snap = potd.selection_evidence(r, None, 11, 2)
    p = {"day": DAY, "sport": "cs2", "player": "x", "start_utc": r["event"]["start_utc"]}
    assert "selection" not in potd.card(p, False)
    p["selection"] = snap
    potd.freeze("cs2", p)
    r["history"]["l10"]["over"] = 0
    potd.reset()
    view = potd.sport_doc("cs2", False, NOW)["today"]["selection"]
    assert (view["support"], view["decisions"], view["pushes"]) == (6, 9, 1)
    assert (view["eligible"], view["rank"]) == (11, 2)
    assert view["p_push"] == 0.1 and "units" not in view


def test_a_bounded_walk_reaches_121_despite_expiration(monkeypatch):
    items = board_of(*[maker(0.9 - i / 1000) for i in range(121)])
    seen = fake_checks(monkeypatch, {"o120": "ok"})
    for i in range(4):
        answer = potd.choose(None, "cs2", DAY, NOW + timedelta(minutes=i * 5), None, items)
    assert answer["offer_id"] == "o120"
    assert len(seen) == 121
    # Passing over an earlier row is allowed only for its identical state.
    items[0][1]["scout"]["read_rev"] = "updated"
    potd.choose(None, "cs2", DAY, NOW + timedelta(minutes=21), None, items)
    assert seen.count("o0") == 2


def test_zero_stake_does_not_promise_a_pick_then_recovers(monkeypatch):
    r = maker(0.71, units_model=0)
    monkeypatch.setattr(potd, "board", lambda *_: ({}, board_of(r)))
    potd.tick_sport(None, "cs2", NOW)
    doc = potd.sport_doc("cs2", False, NOW)
    assert doc["waiting"] == "stake" and "next_pick_at" not in doc
    r["scout"]["units_model"] = 0.5
    potd.tick_sport(None, "cs2", NOW + timedelta(minutes=5))
    next_doc = potd.sport_doc("cs2", False, NOW + timedelta(minutes=5))
    assert "waiting" not in next_doc and next_doc["next_pick_at"]
    monkeypatch.setattr(potd, "board", lambda *_: ({}, []))
    potd.tick_sport(None, "cs2", NOW + timedelta(minutes=10))
    assert not potd.listed("cs2", NOW + timedelta(minutes=10))
    assert potd.listed("cs2", NOW + timedelta(hours=2))
