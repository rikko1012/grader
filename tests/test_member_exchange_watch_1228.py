"""The existing coverage pass must catch a funded, expired single exchange side."""
import pytest

import member_coverage as audit
from tests.test_member_coverage_audit_1226 import NOW, iso, offer, packet


@pytest.mark.parametrize("book", ["polymarket", "kalshi", "novig", "oddsapi:polymarket"])
@pytest.mark.parametrize("side", ["over", "under"])
def test_publication_age_and_exact_deadline(book, side):
    r = offer(book=book, sport="nba")
    o = r["offer"]
    o["seen_at"] = iso(NOW - 300)
    o[side] = {"offered": True, "ask": .97}
    o["under" if side == "over" else "over"] = {"offered": False}
    r["scout"]["side"] = side
    body = packet(r)
    assert not audit.measure("nba", body, body, issued_at=NOW - .001)["counts"].get("stake_conflict")
    assert audit.measure("nba", body, body, issued_at=NOW)["counts"]["stake_conflict"] == 1
    r["scout"]["units"] = 0.
    assert not list(audit._offer_errors("nba", r, 0, NOW))
    r["scout"]["featured"] = True
    assert list(audit._offer_errors("nba", r, 0, NOW)) == ["stake_conflict"]


@pytest.mark.parametrize("case", ["payout", "unpriced", "elapsed", "early", "overdue", "other", "paired"])
def test_stale_price_alert_is_specific_to_unusable_exchange_side(case):
    r = offer(book="polymarket", sport="nba")
    o = r["offer"]
    o["over"]["price"] = 1.1
    if case == "unpriced":
        del o["over"]["price"]
    elif case == "elapsed":
        o["expires_at"] = iso(NOW)
    elif case == "early":
        r["event"]["lock_utc"] = iso(NOW)
    elif case in ("overdue", "other", "paired"):
        o["seen_at"] = iso(NOW - 301)
        if case == "other":
            o["platform"] = "underdog"
        if case == "paired":
            o["under"] = {"offered": True, "price": 2.3}
    assert bool(list(audit._offer_errors("nba", r, 0, NOW))) == (case in {"unpriced","elapsed","early","overdue"})
