"""An exact refreshed price can outlive the original receipt, never its evidence clock."""
from copy import deepcopy
from datetime import timedelta

import pytest

from offer_contracts import new_sports_prices as wire
from sports.tests.test_pp_nhl_period_research_1226 import NOW, attach, offer, rows, setup

NEW = NOW - timedelta(microseconds=213500)
SERVE = NEW + timedelta(seconds=90.899489)


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    for key in ("SCOUT_RESEARCH_1220", "SCOUT_PP_LADDERS", "SCOUT_PP_PERIOD_PRICES"):
        monkeypatch.setenv(key, "1")
    setup(tmp_path, monkeypatch)
    def build(gap=240):
        old = (NEW - timedelta(seconds=gap)).isoformat()
        period = offer(observed_at=old)
        full = offer(offer_id="11111", scope="full_game", player_id="nhl:prizepicks:1001",
                     observed_at=old)
        prior = attach(tmp_path, [full, period], now=NOW)
        assert prior["counts"]["nhl_pp_logs"] == 2
        return prior, [dict(o, observed_at=NEW.isoformat()) for o in (full, period)]
    return build


@pytest.mark.parametrize("gap", [209, 210, 240, 298, 299.786499])
def test_only_evidence_survives_continuous_exact_price_refresh(snapshot, gap):
    prior, offers = snapshot(gap)
    original = deepcopy(prior)
    emitted = attach(None, offers, now=SERVE, previous=prior)
    fresh = rows(emitted, SERVE)
    assert emitted["counts"]["nhl_pp_sent_logs"] == 2
    assert emitted["counts"]["nhl_pp_1p_sent_logs"] == 1
    assert len(fresh) == 2
    for row, old in zip(fresh, rows(prior, NOW)):
        assert row["research_log"] == old["research_log"]
        assert row["offer"]["observed_at"] == NEW.isoformat()
        assert row["quote"]["evaluated_at"] == NOW.isoformat()
        assert row["quote"]["expires_at"] == wire.iso(NEW.timestamp() + wire.LIFE)
        assert "forecast" not in row
    assert fresh[1]["period_until"] == NOW.timestamp() + wire.ANALYSIS_LIFE
    assert prior == original


@pytest.mark.parametrize("age,valid", [(179.999, True), (180, False), (180.001, False)])
def test_renewal_cannot_refresh_its_own_evidence_clock(snapshot, monkeypatch, age, valid):
    monkeypatch.setenv(wire.PROOF_SWITCH, "0")          # with it on a first period has 300 s: test_nhl_blink_1230.py
    prior, offers = snapshot()
    at = NOW + timedelta(seconds=age)
    later = attach(None, offers, now=at, previous=prior)
    assert later["counts"]["nhl_pp_sent_logs"] == (2 if valid else 0)
    assert later["counts"]["nhl_pp_1p_sent_logs"] == int(valid)
    assert len(rows(later, at)) == 2
    assert all(bool(r.get("research_log")) is valid for r in rows(later, at))


@pytest.mark.parametrize("change", [
    {"line":.75}, {"revision":"b" * 64}, {"role":"C"}, {"player_id":"nhl:prizepicks:777"},
    {"event_id":"nhl:prizepicks:777"}, {"offer_id":"99888"}
])
def test_changed_terms_do_not_recover_a_log(snapshot, change):
    prior, offers = snapshot()
    offers[0].update(change)
    fresh = rows(attach(None, offers, now=SERVE, previous=prior), SERVE)
    assert len(fresh) == 2
    assert "research_log" not in fresh[0]
    assert "research_log" in fresh[1]


@pytest.mark.parametrize("gap", [300, 301])
def test_gap_in_receipts_never_restores_a_log(snapshot, gap):
    prior, offers = snapshot()
    for o in offers:
        o.update(observed_at=(NEW + timedelta(seconds=gap - 240)).isoformat())
    new = attach(None, offers, now=SERVE, previous=prior)
    assert len(rows(new, SERVE)) == 2
    assert all("research_log" not in r for r in rows(new, SERVE))
    assert new["counts"]["nhl_pp_sent_logs"] == new["counts"]["nhl_pp_1p_sent_logs"] == 0


@pytest.mark.parametrize("fault", ["price", "proof", "ladder", "future", "late", "lock", "unparseable"])
def test_bad_evidence_never_renews_or_erases_its_neighbor(snapshot, fault):
    prior, offers = snapshot()
    block = prior["research_prices"][wire.PP]
    compact, prices, analysis = block["other"][0]
    if fault == "price":
        prices[0] = "broken"
    elif fault == "proof":
        analysis[0] = "broken"
    elif fault == "ladder":
        prices[1][-1][1] = 2.5
        prices[0] = wire.seal(wire.unpack("nhl", block["seen"], compact), prices[1])
    else:
        if fault == "lock":
            analysis[2] = SERVE.isoformat()
        else:
            analysis[1] = {"future": wire.iso(SERVE.timestamp() + .001),
                           "late": wire.iso(wire.ts(block["seen"]) + wire.LIFE),
                           "unparseable": "not-a-time"}[fault]
        analysis[0] = wire.digest(["nhl", block["seen"], compact, *analysis[1:]])
    result = attach(None, offers, now=SERVE, previous=prior)
    if fault == "lock":
        assert wire.PP not in result.get("research_prices", {})
    else:
        emitted = rows(result, SERVE)
        assert len(emitted) == 2
        assert "research_log" not in emitted[0]
        assert "research_log" in emitted[1]


def test_withdrawn_and_stale_current_prices_cannot_reappear(snapshot):
    prior, offers = snapshot()
    renewed = attach(None, offers[1:], now=SERVE, previous=prior)
    assert renewed["counts"]["nhl_pp_sent_logs"] == renewed["counts"]["nhl_pp_1p_sent_logs"] == 1
    assert [r["offer"]["offer_id"] for r in rows(renewed, SERVE)] == [offers[1]["offer_id"]]
    for when in (NEW - timedelta(microseconds=1), NEW + timedelta(seconds=wire.LIFE)):
        assert not attach(None, offers, now=when, previous=prior).get("research_prices")
