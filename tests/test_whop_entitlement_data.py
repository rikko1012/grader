"""Membership status must be a complete answer before it can clear a second checkout."""
import pytest

import whop_auth as w
from tests.test_whop import Resp, WEEKLY


@pytest.fixture
def replies(monkeypatch):
    for name in ("_CHECKING", "_UNCLEAR", "_ACCESS_CACHE"):
        monkeypatch.setattr(w, name, {})
    monkeypatch.setattr(w, "_DOWN", {"until": 0.0})
    monkeypatch.setattr(w, "_DUE", set())
    monkeypatch.setenv("WHOP_API_KEY", "synthetic")
    monkeypatch.setattr(w, "products", lambda: ["paid_resource"])
    results = [
        {"data": []},
        {"has_access": False, "access_level": "no_access"},
    ]
    def get(url, **kwargs):
        if url == w.MEMBERSHIPS:
            return Resp(200, results[0])
        assert url == w.ACCESS.format(user="one", resource="paid_resource")
        return Resp(200, results[1])
    monkeypatch.setattr(w.requests, "get", get)
    return results


@pytest.mark.parametrize("which,partial", [
    (0, {}), (0, {"data": None}), (0, {"data": {}}),
    (1, {}), (1, {"has_access": None}), (1, {"has_access": True}),
    (1, {"has_access": "false", "access_level": "customer"}),
    (1, {"has_access": False}), (1, {"has_access": True, "access_level": "no_access"}),
    (1, {"has_access": False, "access_level": "customer"}),
    (1, {"has_access": True, "access_level": "unrecognized"}),
])
def test_partial_whop_answer_is_neither_purchase_clearance_nor_new_member_access(replies, which, partial):
    prior = replies[which]
    replies[which] = partial
    assert w.ask_now("one") is None
    assert not w.has_access("one")
    replies[which] = prior
    assert w.ask_now("one") is False


def test_a_previously_paid_member_keeps_the_normal_outage_fallback(replies):
    replies[0] = {"data": [{"user_id": "one", "plan_id": WEEKLY, "status": "active"}]}
    assert w.ask_now("one") is True
    replies[0] = {"error": "temporarily unavailable"}
    assert w.ask_now("one") is None
    assert w.has_access("one")
    replies[0] = {"data": []}
    assert w.ask_now("one") is False


@pytest.mark.parametrize("access_level", ["admin", "customer"])
def test_a_verified_access_grant_survives_an_incomplete_plan_reply(replies, access_level):
    replies[:] = [{}, {"has_access": True, "access_level": access_level}]
    assert w.ask_now("one") is True
