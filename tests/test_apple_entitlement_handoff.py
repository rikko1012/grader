"""Store messages supersede a fresh cookie, even before one full second and across a restart."""
import time

import pytest

from tests.test_apple_purchase import Status, Record, ap, apple, whop  # noqa: F401


def _notice(store):
    store.verify_and_decode_notification = lambda _jws: Record(data=Record(signedTransactionInfo="a.b.c"))
    assert ap.notified("n.o.te")


@pytest.mark.parametrize("status", [Status.REVOKED, Status.EXPIRED, Status.BILLING_RETRY])
def test_same_tick_apple_stop_survives_restart(apple, monkeypatch, status):
    now = int(time.time())
    monkeypatch.setattr(ap.time, "time", lambda: now)
    cookie, _ = ap.exchange("a.b.c")
    apple.row.status = status
    _notice(apple)
    gone = whop.session(cookie)
    assert not gone["ok"]
    browser = gone.get("renew", (cookie,))[0]
    ap._main.known.clear()
    apple.down = True
    got = whop.session(browser)
    assert not got["ok"]
    assert bool(got.get("due")) is (status == Status.BILLING_RETRY)


def test_apple_retry_keeps_billing_recovery_when_service_restarts(apple, monkeypatch):
    now = int(time.time())
    monkeypatch.setattr(ap.time, "time", lambda: now)
    paid, _ = ap.exchange("a.b.c")
    now += 4
    apple.row.status = Status.BILLING_RETRY
    _notice(apple)
    denied = whop.session(paid)
    assert not denied["ok"] and denied["due"]
    cookie = denied["renew"][0]
    ap._main.known.clear()
    apple.down = True
    returned = whop.session(cookie)
    assert not returned["ok"] and returned.get("due")
    now += ap.NO_RECHECK_S + 1
    apple.down, apple.row.status = False, Status.ACTIVE
    _notice(apple)
    recovered = whop.session(cookie)
    assert recovered["ok"] and "due" not in recovered
    assert whop.cookie_user(recovered["renew"][0]) == denied["user"]


def test_same_tick_apple_rejoin_supersedes_negative_cookie(apple, monkeypatch):
    now = int(time.time())
    monkeypatch.setattr(ap.time, "time", lambda: now)
    paid, _ = ap.exchange("a.b.c")
    now += 5
    apple.row.status = Status.EXPIRED
    _notice(apple)
    gone = whop.session(paid)
    denied = gone["renew"][0]
    apple.row.status = Status.ACTIVE
    _notice(apple)
    restored = whop.session(denied)
    assert restored["ok"]
    browser = restored.get("renew", (denied,))[0]
    ap._main.known.clear()
    apple.down = True
    assert whop.session(browser)["ok"]


def test_apple_does_not_reuse_recent_positive_past_its_expiration(apple, monkeypatch):
    now = int(time.time())
    monkeypatch.setattr(ap.time, "time", lambda: now)
    apple.latest.expiresDate = (now + 3) * 1000
    paid, _ = ap.exchange("a.b.c")
    now += 4
    apple.row.status = Status.EXPIRED
    assert not whop.session(paid)["ok"]
    assert apple.calls == 2


def test_returning_apple_member_after_restart_rechecks_the_signed_denial(apple, monkeypatch):
    # Apple could renew while the worker was offline. A stored denial cannot
    # grant access, and a new worker should still ask for the latest answer.
    now = int(time.time())
    monkeypatch.setattr(ap.time, "time", lambda: now)
    mine, _ = ap.exchange("a.b.c")
    now += 5
    apple.row.status = Status.BILLING_RETRY
    _notice(apple)
    declined = whop.session(mine)["renew"][0]
    ap._main.known.clear()
    apple.row.status = Status.ACTIVE
    now += 1
    answer = whop.session(declined)
    assert answer["ok"] and answer["user"] == whop.cookie_user(mine)
    assert "due" not in answer
    assert "renew" not in whop.session(answer["renew"][0])


def test_apple_extended_period_same_tick_is_persisted_once(apple, monkeypatch):
    now = int(time.time())
    monkeypatch.setattr(ap.time, "time", lambda: now)
    mine, _ = ap.exchange("a.b.c")
    apple.latest.expiresDate += 86400001
    _notice(apple)
    returned = whop.session(mine)
    assert returned["ok"] and "renew" in returned
    longer = returned["renew"][0]
    assert whop._content(longer)["paid"] == int(apple.latest.expiresDate / 1000)
    assert "renew" not in whop.session(longer)
    assert apple.calls == 2
