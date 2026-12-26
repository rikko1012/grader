"""A verified notice arrives while Apple is answering. All orders use the local fixture."""
import copy
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

pytest.importorskip("appstoreserverlibrary")
from appstoreserverlibrary.models.Status import Status

import account_delete as ad
import apple_purchase as ap
import whop_auth as w
from tests.test_account_delete_1224_apple import aged, bought, order  # noqa: F401
from tests.test_apple_purchase import Record, apple, both, http  # noqa: F401


def interrupt(apple, monkeypatch, after, *, repeat=False, down=False):
    """The first snapshot is already on its way when a verified change supersedes it."""
    calls = []
    get = apple.get_all_subscription_statuses
    apple.verify_and_decode_notification = lambda msg: Record(data=Record(signedTransactionInfo="a.b.c"))

    def check(original):
        calls.append(original)
        assert len(calls) <= 2
        if len(calls) == 2 and down:
            raise TimeoutError
        answer = copy.deepcopy(get(original))
        if len(calls) == 1 or repeat:
            apple.row.status = after
            assert ap.notified("n.o.te")
        return answer

    monkeypatch.setattr(apple, "get_all_subscription_statuses", check)
    return calls


@pytest.mark.parametrize("before", [Status.EXPIRED, Status.BILLING_RETRY])
@pytest.mark.parametrize("second", ["active", "unavailable", "another_notice"])
def test_old_login_cannot_delete_a_plan_that_just_renewed(bought, apple, monkeypatch, before, second):
    client, url, buy = bought
    old = aged(buy(), 40 * 86400)
    apple.row.status = before
    assert ap.state_now(old) in ("ended", "due")
    calls = interrupt(apple, monkeypatch, Status.ACTIVE, repeat=second == "another_notice", down=second == "unavailable")
    result = order(client, url, old)
    expected = (409, "sign_in_again") if second == "active" else (503, "in_a_minute")
    assert (result.status_code, result.json().get("error")) == expected
    assert not ad._ST["jobs"] and not ad._path().exists()
    assert calls == ["12345", "12345"]


@pytest.mark.parametrize("before, after, expected, due", [
    (Status.ACTIVE, Status.REVOKED, False, False),
    (Status.ACTIVE, Status.BILLING_RETRY, False, True),
    (Status.BILLING_RETRY, Status.ACTIVE, True, False),
    (Status.EXPIRED, Status.ACTIVE, True, False),
])
def test_session_does_not_use_the_superseded_answer(apple, monkeypatch, before, after, expected, due):
    cookie = ap._cookie(ap._config(), "12345", (time.time() - 300, "yes", time.time() - 60), "existing")
    apple.row.status = before
    calls = interrupt(apple, monkeypatch, after)
    session = ap.session(cookie)
    assert session["ok"] is expected and bool(session.get("due")) is due
    renewed = session["renew"][0]
    assert ap._read(renewed)[1]["i"] == "existing"
    assert ap.session(renewed)["ok"] is expected
    assert calls == ["12345", "12345"]


@pytest.mark.parametrize("paid, expected", [(70, True), (-60, True), (-ap.KEEP_S - 5, False)])
def test_outage_keeps_only_the_previous_verified_window(apple, monkeypatch, paid, expected):
    now = time.time()
    cookie = ap._cookie(ap._config(), "12345", (now - 300, "yes", now + paid), "existing")
    ap._main.stale["12345"] = now
    apple.row.status = Status.EXPIRED if expected else Status.ACTIVE
    calls = interrupt(apple, monkeypatch, Status.ACTIVE if expected else Status.EXPIRED, down=True)
    for _ in range(2):
        session = ap.session(cookie)
        assert session["ok"] is expected
        assert "renew" not in session
    assert calls == ["12345", "12345"] and "12345" not in ap._main.known


@pytest.mark.parametrize("query", ["session", "state_now"])
def test_logout_while_awaiting_a_status_ends_the_read(apple, monkeypatch, query):
    cookie = ap._cookie(ap._config(), "12345", (time.time() - 300, "yes", time.time() - 60), "existing")
    get = apple.get_all_subscription_statuses

    def check(original):
        w.end_session(cookie)
        return get(original)

    monkeypatch.setattr(apple, "get_all_subscription_statuses", check)
    assert getattr(ap, query)(cookie) is None


def test_anonymous_and_signed_out_sessions_never_ask_apple(apple):
    held, _ = ap.exchange("a.b.c")
    w.end_session(held)
    for bad in (None, "", "apple.invalid", held):
        assert ap.session(bad) is None
        assert ap.state_now(bad) is None
    assert apple.calls == 1


def test_other_members_and_the_other_store_do_not_invalidate_this_check(both, monkeypatch):
    shared = "555"
    held, _ = ap.exchange(both.live.record(shared))
    ask = both.live.get_all_subscription_statuses

    def check(original):
        assert ap.notified(both.live.notice("777"))
        assert ap.notified(both.test.notice(shared))
        return ask(original)

    monkeypatch.setattr(both.live, "get_all_subscription_statuses", check)
    assert ap.state_now(held) == "yes" and ap.session(held)["ok"]
    assert both.live.asked == [shared, shared] and not both.test.asked


def test_parallel_session_reads_share_one_recheck(apple, monkeypatch):
    cookie = ap._cookie(ap._config(), "12345", (time.time() - 300, "yes", time.time() - 60), "existing")
    calls = interrupt(apple, monkeypatch, Status.REVOKED)
    issued, ask = threading.Barrier(6), ap._ask

    def together(*args, **kwargs):
        issued.wait(5)
        return ask(*args, **kwargs)

    monkeypatch.setattr(ap, "_ask", together)
    with ThreadPoolExecutor(max_workers=6) as workers:
        responses = list(workers.map(ap.session, [cookie] * 6))
    assert all(not response["ok"] for response in responses)
    assert calls == ["12345", "12345"] and not ap._main.flights


def test_state_now_does_not_authorize_deletion_on_a_late_notice(apple, monkeypatch):
    cookie, _ = ap.exchange("a.b.c")
    apple.row.status = Status.EXPIRED
    read, visits = ap._read, []
    apple.verify_and_decode_notification = lambda msg: Record(data=Record(signedTransactionInfo="a.b.c"))

    def last_look(value):
        result = read(value)
        visits.append(True)
        if len(visits) == 2:
            apple.row.status = Status.ACTIVE
            assert ap.notified("n.o.te")
        return result

    monkeypatch.setattr(ap, "_read", last_look)
    assert ap.state_now(cookie) is None
    assert ap.state_now(cookie) == "yes"
