"""Only a matching and still signed-in member can delete after the readiness check."""
import pytest

pytest.importorskip("appstoreserverlibrary")
from appstoreserverlibrary.models.Status import Status

import account_delete as ad
import apple_purchase as ap
import whop_auth as w
from tests.test_account_delete_1224 import ask, cookie, order as whop_order, site, whop  # noqa: F401
from tests.test_account_delete_1224_apple import aged, bought, order  # noqa: F401
from tests.test_apple_purchase import Record, apple, http  # noqa: F401


@pytest.mark.parametrize("event", ["renewal", "logout", "logout_fresh"])
def test_changes_during_sports_preflight_cancel_deletion(bought, apple, monkeypatch, event):
    client, url, buy = bought
    held = buy()
    if event != "logout_fresh":
        held = aged(held, 40 * 86400)
        apple.row.status = Status.EXPIRED
        assert ap.state_now(held) == "ended"
    apple.verify_and_decode_notification = lambda msg: Record(data=Record(signedTransactionInfo="a.b.c"))
    calls = []

    def check(srv, user):
        assert user == ap.user_of(held)
        calls.append(True)
        if event == "renewal":
            apple.row.status = Status.ACTIVE
            assert ap.notified("n.o.te")
        else:
            w.end_session(held)
        return True

    monkeypatch.setattr(ad, "ready", check)
    response = order(client, url, held)
    assert calls == [True]
    assert response.status_code == 409
    assert response.json().get("error") == ("sign_in_again" if event == "renewal" else "account_changed")
    assert not ad._ST["jobs"] and not ad._path().exists()


def test_other_or_anonymous_account_never_reaches_preflight(bought, apple, monkeypatch):
    client, url, buy = bought
    held = buy()
    before = apple.calls
    monkeypatch.setattr(ad, "ready", lambda *args: pytest.fail("unexpected lookup"))
    for token, code in ((held, 409), ("", 401)):
        response = client.post(url + ad.ROUTE, json={"word": "DELETE", "member": ad._member("different_user")},
                               headers={"Cookie": f"{w.COOKIE}={token}", "Origin": "https://cs2-scout.onrender.com"})
        assert response.status_code == code
    assert apple.calls == before
    assert not ad._ST["jobs"] and not ad._path().exists()


def test_whop_logout_during_preflight_also_cancels_deletion(site, monkeypatch):
    held = cookie()

    def check(srv, user):
        assert w.cookie_user(held) == user
        w.end_session(held)
        return True

    monkeypatch.setattr(ad, "ready", check)
    response = ask(site, "POST", ad.ROUTE, whop_order(), held)
    assert (response.code, response.json) == (409, {"error": "account_changed"})
    assert not ad._ST["jobs"] and not ad._path().exists()
