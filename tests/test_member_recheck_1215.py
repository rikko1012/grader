"""Local-only safeguards for the sign-in journey and moderated review media."""

from concurrent.futures import ThreadPoolExecutor

import pytest

import server
import whop_auth
from tests.test_reviews import jpeg, req, srv, upload  # noqa: F401


def test_nonce_is_claimed_once_for_concurrent_inflight_retries(monkeypatch):
    monkeypatch.setattr(whop_auth, "_USED_LOGIN", {})
    with ThreadPoolExecutor(max_workers=8) as pool:
        replies = list(pool.map(whop_auth._claim_state, ["same-fixture"] * 12))
    assert sum(replies) == 1
    assert whop_auth._claim_state("other-fixture")
    assert all(isinstance(k, bytes) and len(k) == 32 for k in whop_auth._USED_LOGIN)


def test_signin_state_expires_and_storage_is_bounded(monkeypatch):
    monkeypatch.setattr(whop_auth, "_USED_LOGIN", {})
    monkeypatch.setattr(whop_auth, "_STATE_LIMIT", 2)
    clock = [1]
    monkeypatch.setattr(whop_auth.time, "monotonic", lambda: clock[0])
    assert whop_auth._claim_state("a") and whop_auth._claim_state("b")
    assert not whop_auth._claim_state("a")
    assert not whop_auth._claim_state("c")
    clock[0] += 901
    assert whop_auth._claim_state("c")
    assert len(whop_auth._USED_LOGIN) == 1


@pytest.mark.parametrize("phase", ["login", "callback"])
def test_busy_signin_does_not_contact_provider_or_consume_other_route(srv, monkeypatch, phase):  # noqa: F811
    blocked = server._LOGIN_HITS if phase == "login" else server._CALLBACK_HITS
    assert server._LOGIN_HITS is not server._CALLBACK_HITS
    monkeypatch.setattr(server, "studio_rate_ok", lambda member, bucket, limit: bucket is not blocked)

    def unexpected(*args, **kwargs):
        pytest.fail("busy route reached the provider")

    monkeypatch.setattr(whop_auth, "start_login", unexpected)
    monkeypatch.setattr(whop_auth, "finish_login", unexpected)
    r = req(srv, "GET", "/auth/" + phase)
    assert r["status"] in (302, 303) and r["headers"]["location"] == "/?signin_error=failed"


def test_hidden_or_deleted_photo_cannot_answer_a_conditional_get(srv):  # noqa: F811
    user = "user_FIXTURE"
    pic = upload(srv, user, jpeg())["json"]["photo"]
    headers = {}
    for key in ("full", "thumb"):
        r = req(srv, "GET", pic[key])
        assert r["headers"]["cache-control"] == "private, no-cache, must-revalidate"
        headers[key] = {"If-None-Match": r["headers"]["etag"]}
        assert req(srv, "GET", pic[key], headers=headers[key])["status"] == 304
    assert req(srv, "POST", "/api/reviews/photo/delete", {"id": pic["id"]}, user=user)["status"] == 200
    for key in headers:
        assert req(srv, "GET", pic[key], headers=headers[key])["status"] == 404
