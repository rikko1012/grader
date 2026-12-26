"""An earlier Whop sign-in can outlive a lapse, then return from a separate checkout."""
import json

import pytest

from tests.test_app_tour_1223 import cookie, env, get, sells, site, whop, whop_auth  # noqa: F401


@pytest.mark.parametrize("outage", [False, True])
def test_paid_cookie_after_a_lapse_requires_whop_now_before_an_apple_purchase(site, sells, whop, outage):
    mine = cookie(True, "user_back", age=10)
    assert not whop_auth.has_access("user_back", force=True)
    whop.paid, whop.down = True, outage
    _, headers, body = get(site, "/auth/apple/check", session=mine)
    assert json.loads(body) == {"member": not outage, "clear": not outage}
    assert whop.asked == 2
    if not outage:
        # The original paid cookie may already be current again.
        session = headers["Set-Cookie"].split(";", 1)[0].split("=", 1)[1] if "Set-Cookie" in headers else mine
        assert whop_auth.cookie_user(session) == "user_back" and whop_auth.session(session)["ok"]


def test_active_whop_cookie_uses_no_checkout_request(site, sells, whop):
    mine = cookie(True, "user_steady")
    _, _, body = get(site, "/auth/apple/check", session=mine)
    assert json.loads(body) == {"member": True, "clear": True}
    assert not whop.asked


def test_signed_out_whop_cookie_cannot_clear_checkout(site, sells, whop):
    stale = cookie(True, "user_gone")
    whop_auth.end_session(stale)
    _, headers, body = get(site, "/auth/apple/check", session=stale)
    assert json.loads(body) == {"member": False, "clear": False}
    assert not whop.asked and "Set-Cookie" not in headers


@pytest.mark.parametrize("paid", [False, True])
def test_logout_during_whop_checkout_does_not_clear_checkout(site, sells, whop, monkeypatch, paid):
    mine = cookie(False, "user_switch")
    def reply(user):
        whop_auth.end_session(mine)
        return paid
    monkeypatch.setattr(whop_auth, "plan_access", reply)
    _, headers, body = get(site, "/auth/apple/check", session=mine)
    assert json.loads(body) == {"member": False, "clear": False}
    assert "Set-Cookie" not in headers


def test_logout_during_regular_whop_renewal_ends_the_lookup(site, whop, monkeypatch):
    mine = cookie(True, "user_switch", age=whop_auth.PAID_RECHECK_S + 1)
    other = cookie(True, "user_other")
    def reply(user):
        whop_auth.end_session(mine)
        return True
    monkeypatch.setattr(whop_auth, "plan_access", reply)
    assert whop_auth.session(mine) is None
    assert whop_auth.session(other)["ok"]


@pytest.mark.parametrize("paid", [False, True])
def test_a_newer_whop_answer_wins_during_a_regular_recheck(site, whop, monkeypatch, paid):
    mine = cookie(not paid, "user_again", age=whop_auth.PAID_RECHECK_S + 1)
    real_check = whop_auth.has_access
    def crossing(user, last_known=None):
        whop.paid = not paid
        earlier = real_check(user, last_known=last_known)
        whop.paid = paid
        assert real_check(user, force=True) is paid
        return earlier
    monkeypatch.setattr(whop_auth, "has_access", crossing)
    returned = whop_auth.session(mine)
    assert returned["ok"] is paid
    assert whop_auth.cookie_refused(returned["renew"][0]) is not paid


@pytest.mark.parametrize("status", ["current", "due", "expired"])
def test_a_checkout_page_left_open_before_switching_to_apple(site, sells, whop, monkeypatch, status):
    import apple_purchase as ap
    import time
    config = ("Production",)
    monkeypatch.setattr(ap, "_config", lambda: config)
    monkeypatch.setattr(ap, "_works", lambda c: True)
    monkeypatch.setattr(ap, "_main", ap._live())
    now = time.time()
    hit = (now, {"current": "yes", "due": "due", "expired": "ended"}[status], now + 90 if status == "current" else 0)
    ap._main.known["111"] = hit
    mine = ap._cookie(config, "111", hit, "session")
    _, headers, body = get(site, "/auth/apple/check", session=mine)
    said = json.loads(body)
    assert said["member"] == (status == "current")
    assert said["member"] or not said["clear"] or said.get("past_due")
    assert not whop.asked
    assert "Set-Cookie" not in headers


def test_an_old_paid_whop_cookie_cannot_clear_checkout_in_an_outage(site, sells, whop):
    mine = cookie(True, "user_waiting", age=whop_auth.PAID_RECHECK_S + 1)
    whop.down = True
    _, _, body = get(site, "/auth/apple/check", session=mine)
    assert json.loads(body) == {"member": False, "clear": False}
    assert whop_auth.session(mine)["ok"]          # same member, same documented outage policy
    assert whop.asked == 1


def test_a_whop_payment_confirmed_while_checkout_reply_is_prepared(site, sells, whop, monkeypatch):
    real_check = whop_auth.ask_now
    def crossing(user, *args, **kw):
        said = real_check(user, *args, **kw)
        assert said is False
        whop.paid = True
        assert whop_auth.has_access(user, force=True)
        return said
    monkeypatch.setattr(whop_auth, "ask_now", crossing)
    mine = cookie(False, "user_paid_late")
    _, _, body = get(site, "/auth/apple/check", session=mine)
    assert json.loads(body) == {"member": True, "clear": True}
    assert whop.asked == 2
