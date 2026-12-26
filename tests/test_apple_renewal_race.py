"""Server receipt races. All handlers local, Apple provided by test_apple_purchase fixtures."""
import copy
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
import requests

pytest.importorskip('appstoreserverlibrary')
from appstoreserverlibrary.models.Status import Status

import apple_purchase as ap
import whop_auth as w
from tests.test_account_delete_1224_apple import bought, order, restart  # noqa: F401
from tests.test_apple_purchase import Record, apple, http  # noqa: F401


@pytest.mark.parametrize('event', ['logout', 'deletion', 'revoked', 'newer_notice'])
def test_renewal_cannot_return_an_obsolete_success(bought, apple, monkeypatch, event):
    client, url, buy = bought
    original, other = buy(), buy()
    restart()
    started, release = threading.Event(), threading.Event()
    real = apple.get_all_subscription_statuses
    active = copy.deepcopy(apple.result)

    def check(which):
        if started.is_set():
            return real(which)
        started.set()
        assert release.wait(10)
        return active if event == 'newer_notice' else real(which)

    def exchange():
        with requests.Session() as isolated:
            isolated.trust_env = False
            return isolated.post(url + '/auth/apple/purchase', json={'transaction': 'a.b.c'},
                                 headers={'Host': 'cs2-scout.onrender.com', 'X-PropGrader-Renew': '1',
                                          'Cookie': f'{w.COOKIE}={original}'}, timeout=20)

    monkeypatch.setattr(apple, 'get_all_subscription_statuses', check)
    with ThreadPoolExecutor(max_workers=1) as workers:
        pending = workers.submit(exchange)
        try:
            assert started.wait(5)
            if event == 'logout':
                out = client.get(url + '/auth/logout', headers={'Cookie': f'{w.COOKIE}={original}'}, allow_redirects=False)
                assert out.status_code in (302, 303)
            elif event == 'deletion':
                assert order(client, url, other).json()['done'] is True
            else:
                apple.row.status = Status.REVOKED
                if event == 'newer_notice':
                    apple.verify_and_decode_notification = lambda msg: Record(data=Record(signedTransactionInfo='a.b.c'))
                    notice = client.post(url + '/auth/apple/notify', json={'signedPayload': 'n.o.te'})
                    assert notice.status_code == 200
        finally:
            release.set()
        response = pending.result(timeout=20)

    if event in ('logout', 'deletion'):
        assert response.status_code == 409
        assert response.json() == {'error': 'session_changed'}
        assert w.session(original) is None
        if event == 'deletion':
            assert w.session(other) is None
        else:
            assert w.session(other)['ok']
    else:
        assert response.status_code == 403
        assert response.json() == {'error': 'not_entitled', 'reason': 'renewal_ended'}
        assert w.session(original)['ok'] is False
        assert w.session(other)['ok'] is False
    assert 'Set-Cookie' not in response.headers


@pytest.mark.parametrize('repeat', [False, True])
def test_active_renewal_survives_one_new_notice_but_never_retries_forever(bought, apple, monkeypatch, repeat):
    client, url, buy = bought
    original = buy()
    restart()
    replies = []
    tick = ap.time.time()
    monkeypatch.setattr(ap, "time", Record(time=lambda: tick))  # both notifications on the very same clock tick
    real = apple.get_all_subscription_statuses
    apple.verify_and_decode_notification = lambda msg: Record(data=Record(signedTransactionInfo='a.b.c'))

    def check(which):
        replies.append(which)
        assert len(replies) <= 2
        if len(replies) == 1 or repeat:
            assert ap.notified('n.o.te')
        return real(which)

    monkeypatch.setattr(apple, 'get_all_subscription_statuses', check)
    response = client.post(url + '/auth/apple/purchase', json={'transaction': 'a.b.c'},
                           headers={'X-PropGrader-Renew': '1', 'Cookie': f'{w.COOKIE}={original}'})
    assert replies == ['12345', '12345']
    if repeat:
        assert response.status_code == 429 and 'Set-Cookie' not in response.headers
        assert response.json() == {'error': 'busy'}
    else:
        assert response.status_code == 200 and response.json()['renewed']
        assert ap._read(response.cookies.get(w.COOKIE))[1]['i'] == ap._read(original)[1]['i']


def test_cached_approval_cannot_outlive_a_newer_refund_check(bought, apple, monkeypatch):
    client, url, buy = bought
    original = buy()
    opened = ap._read
    reads = []

    def read(cookie):
        answer = opened(cookie)
        reads.append(cookie == original)
        if len(reads) == 2:  # after the old positive hit was selected, before the cookie is issued
            apple.row.status = Status.REVOKED
            ap._ask(ap._config(), '12345', fresh=True)
        return answer

    monkeypatch.setattr(ap, '_read', read)
    response = client.post(url + '/auth/apple/purchase', json={'transaction': 'a.b.c'},
                           headers={'X-PropGrader-Renew': '1', 'Cookie': f'{w.COOKIE}={original}'})
    assert response.status_code == 403 and 'Set-Cookie' not in response.headers
    assert response.json() == {'error': 'not_entitled', 'reason': 'renewal_ended'}
