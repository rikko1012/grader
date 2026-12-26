"""Whop plan lookup cannot decide that someone left on an unfinished page."""
import pytest

import whop_auth as w
from tests.test_whop import Resp, WEEKLY


def row(status="canceled", owner="me", plan=WEEKLY):
    return {"user": {"id": owner}, "plan": {"id": plan}, "status": status}


def page(rows, after=None):
    return {"data": rows, "page_info": {"has_next_page": after is not None, "end_cursor": after}}


@pytest.fixture
def ledger(monkeypatch):
    for name in ("_CHECKING", "_UNCLEAR", "_ACCESS_CACHE"):
        monkeypatch.setattr(w, name, {})
    monkeypatch.setattr(w, "_DOWN", {"until": 0.0})
    monkeypatch.setattr(w, "_DUE", set())
    monkeypatch.setenv("WHOP_API_KEY", "synthetic")
    monkeypatch.setattr(w, "products", lambda: ["resource"])
    responses, queries = {}, []

    def get(url, params=None, **kw):
        if url != w.MEMBERSHIPS:
            assert url == w.ACCESS.format(user="me", resource="resource")
            return Resp(200, {"has_access": False, "access_level": "no_access"})
        queries.append(dict(params))
        assert 0 < kw["timeout"] <= 15 and len(queries) < 30
        item = responses[params.get("after")]
        if callable(item):
            item = item()
        if isinstance(item, int):
            return Resp(item, {})
        return Resp(200, item)

    monkeypatch.setattr(w.requests, "get", get)
    return responses, queries


@pytest.mark.parametrize("paid", [row("active"), row("trialing"), row("completed", plan=w.LIFETIME_PLAN),
                                  row("canceling")])
def test_later_paid_plan_clears_a_past_due_notice_and_stops_early(ledger, paid):
    pages, calls = ledger
    pages[None] = page([row("past_due")] + [row()] * 49, "next")
    pages["next"] = page([paid], "do-not-read")
    assert w.ask_now("me") is True
    assert not w.past_due("me")
    assert calls == [{"user_id": "me", "first": 50}, {"user_id": "me", "first": 50, "after": "next"}]


@pytest.mark.parametrize("status, due", [("expired", False), ("past_due", True), ("canceled", False)])
def test_requires_final_page_and_filters_every_page_by_identity(ledger, status, due):
    pages, calls = ledger
    pages[None] = page([row()], "a")
    pages["a"] = page([row("active", "somebody_else")], "b")
    pages["b"] = page([row(status)])
    assert w.ask_now("me") is False
    assert w.past_due("me") is due
    assert [q.get("after") for q in calls] == [None, "a", "b"]


@pytest.mark.parametrize("bad", [
    {"data": [row()] * 50}, {"data": [], "page_info": None}, {"data": [], "page_info": {}},
    {"data": [], "page_info": {"has_next_page": "false"}},
    {"data": [], "page_info": {"has_next_page": True}},
    page([], " "), page([], ["broken"]), page([None]), page([{}]),
    page([{"user_id": "me", "plan_id": WEEKLY}]),
])
def test_a_malformed_page_cannot_authorize_a_second_checkout(ledger, bad):
    pages, calls = ledger
    pages[None] = bad
    assert w.ask_now("me") is None
    assert len(calls) == 1
    assert not w.has_access("me")


def test_repeated_cursor_cannot_loop_or_revoke_on_an_incomplete_list(ledger):
    pages, calls = ledger
    pages[None] = page([row("active")])
    assert w.ask_now("me") is True
    calls.clear()
    pages.update({None: page([], "a"), "a": page([row()], "b"), "b": page([], "a")})
    assert w.ask_now("me") is None
    assert w.has_access("me")
    assert len(calls) == 3
    pages["b"] = page([row()])
    assert w.ask_now("me") is False
    assert not w.has_access("me")


@pytest.mark.parametrize("failure, expected_calls", [(429, 2), (503, 3)])
def test_later_page_failure_is_uncertain_with_only_one_server_retry(ledger, failure, expected_calls):
    pages, calls = ledger
    pages.update({None: page([row()], "n"), "n": failure})
    assert w.ask_now("me") is None
    assert len(calls) == expected_calls


def test_later_page_transient_error_preserves_the_cursor(ledger):
    pages, calls = ledger
    replies = iter([502, page([row("active")])])
    pages.update({None: page([row()], "n"), "n": lambda: next(replies)})
    assert w.ask_now("me") is True
    assert [q.get("after") for q in calls] == [None, "n", "n"]


def test_non_repeating_unbounded_feed_stops_short_of_denial(ledger):
    pages, calls = ledger
    pages[None] = page([row()], "1")
    for i in range(1, 30):
        pages[str(i)] = page([row()], str(i + 1))
    assert w.ask_now("me") is None
    assert 1 < len(calls) <= 10


def test_continuations_share_a_time_budget(ledger, monkeypatch):
    pages, calls = ledger
    now = [0.]
    monkeypatch.setattr(w.time, "monotonic", lambda: now[0])

    def slow_page():
        now[0] += 16
        return page([row()], "next")

    pages[None] = slow_page
    pages["next"] = page([row()])
    assert w.ask_now("me") is None
    assert len(calls) == 1
