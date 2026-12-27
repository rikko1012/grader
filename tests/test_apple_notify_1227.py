"""apple_purchase.standing() with Apple's own library: its statuses, and notices that arrive at the real address. The stores are the stand-ins of
test_apple_purchase.py, the numbers are invented. What notify.py makes of the answers is in test_notify_apple_1227.py."""
import time

import pytest

pytest.importorskip("appstoreserverlibrary")
from appstoreserverlibrary.models.Status import Status

import apple_purchase as ap
import notify
import whop_auth as whop
from tests.test_apple_purchase import apple, both, buy, clock, cookie_of, http, restart  # noqa: F401
from tests.test_notify_apple_1227 import settled

HOUR = 3600


def ticket_of(r):
    cookie = cookie_of(r)
    return cookie, ap.ticket(cookie, whop.cookie_user(cookie))


def notice(http, store, number):  # noqa: F811
    client, url = http
    r = client.post(url + "/auth/apple/notify", json={"signedPayload": store.notice(number)})
    assert r.status_code == 200 and number not in r.text


def after(held):
    """The answer once the question behind it is through."""
    ap.standing(held)
    settled()
    settled(ap._tests)
    return ap.standing(held)[0]


@pytest.mark.parametrize("no", [Status.EXPIRED, Status.REVOKED, Status.BILLING_RETRY])
def test_a_signed_notice_stops_it_at_once_and_a_renewal_starts_it_again(both, http, monkeypatch, no):  # noqa: F811
    at, store = clock(monkeypatch), both.live
    store.until["555"] = time.time() + 40 * 86400
    cookie, held = ticket_of(buy(http, store.record("555")))
    assert (held.number, held.store) == ("555", "Production") and ap.standing(held)[0] == "runs" and len(store.asked) == 1
    at(60)
    store.state["555"], store.down = no, True
    notice(http, store, "555")
    assert ap.standing(held)[0] == "unknown" and after(held) == "unknown"               # no message before Apple has said what it was
    at(120)
    n = len(store.asked)
    assert after(held) == "unknown" and len(store.asked) == n                           # and it is not asked again for that
    store.down = False
    at(120 + HOUR)
    assert after(held) == "ended"
    at(200 + HOUR)
    store.state["555"] = Status.ACTIVE
    assert after(held) == "ended"
    notice(http, store, "555")
    assert after(held) == "runs" and whop.session(cookie)["ok"] is True
    assert both.test.asked == []


def test_grace_counts_and_a_refund_marked_in_the_record_does_not(both, http, monkeypatch):  # noqa: F811
    at, store = clock(monkeypatch), both.live
    store.until["555"] = time.time() + 40 * 86400
    _, held = ticket_of(buy(http, store.record("555")))
    at(HOUR + 60)
    fields = store.fields
    monkeypatch.setattr(store, "fields", lambda original, **more: fields(original, **{"revocationDate": 100, **more}))
    assert after(held) == "ended"


def test_the_job_and_the_member_share_every_answer(both, http, monkeypatch):  # noqa: F811
    at, store = clock(monkeypatch), both.live
    store.until["555"] = time.time() + 40 * 86400
    cookie, held = ticket_of(buy(http, store.record("555")))
    at(HOUR + 60)
    assert after(held) == "runs" and len(store.asked) == 2
    assert whop.session(cookie)["ok"] is True
    settled()
    assert len(store.asked) == 2                                                        # the member's own visit found the job's answer
    at(2 * HOUR + 200)
    whop.session(cookie)
    settled()
    assert ap.standing(held)[0] == "runs" and len(store.asked) == 3                     # and the other way round
    whop.end_session(cookie)
    at(3 * HOUR + 400)
    assert after(held) == "runs" and whop.session(cookie) is None                       # a plan that runs signs nobody in


def test_the_test_store_is_worth_nothing_without_the_switch_and_no_seat_is_taken(both, http, monkeypatch):  # noqa: F811
    at, store = clock(monkeypatch), both.test
    store.until["777"] = time.time() + 40 * 86400
    _, held = ticket_of(buy(http, store.record("777")))
    assert held.store == "Sandbox" and ap.standing(held)[0] == "runs"
    restart(monkeypatch)
    for i in range(ap.SEATS):
        store.until[str(1000 + i)] = time.time() + 40 * 86400
        assert buy(http, store.record(str(1000 + i))).status_code == 200
    at(HOUR + 60)
    assert after(held) == "runs" and "777" not in ap._tests.known and both.live.asked == []
    store.state["777"] = Status.REVOKED
    notice(http, store, "777")
    assert after(held) == "ended"
    monkeypatch.setenv("SCOUT_APPLE_TESTERS", "0")
    n = len(store.asked)
    at(5 * HOUR)
    assert ap.standing(held) == ("ended", held.said) and len(store.asked) == n
    monkeypatch.setenv("SCOUT_APPLE_TESTERS", "1")
    monkeypatch.setenv("SCOUT_APPLE_IAP", "0")
    assert ap.standing(held)[0] == "unknown" and len(store.asked) == n


def test_a_test_plan_that_renews_every_few_minutes(both, http, monkeypatch):  # noqa: F811
    at, start, store = clock(monkeypatch), time.time(), both.test
    store.until["777"] = start + 300
    _, held = ticket_of(buy(http, store.record("777")))
    n, got = len(store.asked), []
    for minute in range(1, 120):
        at(60 * minute)
        store.until["777"] = start + 300 * (minute // 5 + 1)
        got.append(after(held))
    assert len(store.asked) - n <= 2 and "ended" not in got and got.count("runs") > 60


def test_nothing_is_written_anywhere_but_in_the_one_table(both, http, monkeypatch, capfd, tmp_path):  # noqa: F811
    monkeypatch.setenv("SCOUT_NOTIFY_APPLE", "1")
    at, store = clock(monkeypatch), both.live
    store.until["5550001"] = time.time() + 40 * 86400
    _, held = ticket_of(buy(http, store.record("5550001")))
    with notify.connect(tmp_path) as db:
        notify._keep_plan(db, "m", held)
        at(HOUR + 60)
        store.down = True
        notice(http, store, "5550001")
        assert notify._runs(db, notify.plans(db)["m"]) is False
        settled()
        assert notify._runs(db, notify.plans(db)["m"]) is False
    out = capfd.readouterr()
    assert "5550001" not in out.out + out.err + str(notify.STATUS)
