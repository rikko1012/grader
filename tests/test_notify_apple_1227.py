"""SCOUT_NOTIFY_APPLE (notify.py, apple_purchase.standing): notifications for members who pay through Apple. Apple is a stand-in that counts its
questions, the phone is a stand-in that keeps its messages, the clock is a number. Numbers are invented. No network. What needs Apple's own
library (real notices, real statuses) is in test_apple_notify_1227.py."""
import http.client
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import account_delete
import apple_purchase as ap
import legal
import notify
import notify_devices as nd
import whop_auth
import workspace_alerts as wa
import workspace_api as api
from tests.test_changelog_bell_1220 import srv  # noqa: F401
from tests.test_notify import LEBRON, NOW, box, drop, prefs, row, settle, slip  # noqa: F401
from tests.test_stay_signed_in_1223 import APP

HOUR, DAY = 3600, 86400
NUMBER = "700000000000001"
SESSION, VALID, USER = whop_auth.session, whop_auth.cookie_valid, whop_auth.cookie_user      # the real ones: the srv fixture has a stand-in


class Apple:
    """Apple's answers. word: number -> "ended" / "due" (else it runs); paid: number -> until when; asked: every question with its time."""

    def __init__(self, clock):
        self.clock, self.asked, self.word, self.paid, self.down, self.gate = clock, [], {}, {}, False, None

    def until(self, config, original):
        self.asked.append((original, self.clock[0], config[0]))
        if self.gate:
            self.gate.wait(20)
        if self.down:
            raise TimeoutError("no answer about " + original)
        if self.word.get(original):
            raise ap.Denied(self.word[original])
        return self.paid.get(original, self.clock[0] + 30 * DAY)

    def notice(self, number=NUMBER, lane=None):
        """What apple_purchase.notified() leaves behind."""
        lane = lane or ap._main
        with lane.guard:
            lane.stale[number] = self.clock[0]
            lane.quiet.pop(number, None)


class Phone:
    """notify_devices with one phone for everybody."""

    def __init__(self):
        self.got, self.gone = [], set()

    def configured(self):
        return {"web": True, "apns": True}

    def has(self, root, m):
        return m not in self.gone

    def send(self, root, m, note):
        self.got.append((m, note))
        return {"sent": 1, "gone": 0, "failed": 0}


def fresh_lanes(monkeypatch):
    """A restart, or another process: nothing is remembered."""
    monkeypatch.setattr(ap, "_main", ap._live())
    monkeypatch.setattr(ap, "_tests", ap._small())


def settled(lane=None):
    """Every background question has its end."""
    lane = lane or ap._main
    for _ in range(3000):
        with lane.guard:
            if not lane.queue and not lane.flights and not lane.workers:
                return
        threading.Event().wait(.005)
    raise AssertionError("still asking")


def setup_apple(monkeypatch, root):
    for k, v in (("SCOUT_NOTIFY_APPLE", "1"), ("SCOUT_APPLE_IAP", "1"), ("SCOUT_APPLE_IAP_KEY", "not-a-key"), ("SCOUT_APPLE_IAP_KEY_ID", "test"),
                 ("SCOUT_APPLE_IAP_ISSUER_ID", "test"), ("SESSION_SECRET", "temporary-session-test"), ("WHOP_CLIENT_ID", "test"), ("CS2_DATA_DIR", str(root))):
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("SCOUT_APPLE_TESTERS", raising=False)
    monkeypatch.setattr(whop_auth, "enabled", lambda: True)
    monkeypatch.setattr(whop_auth, "_ENDED", {})
    monkeypatch.setattr(ap, "_services", lambda *config: (object(), object()))
    fresh_lanes(monkeypatch)
    account_delete.reset()


@pytest.fixture
def a(box, monkeypatch):  # noqa: F811
    """box of test_notify with Apple, a phone for everybody and one clock for all of it."""
    setup_apple(monkeypatch, box.root)
    clock = [NOW]
    monkeypatch.setattr(ap.time, "time", lambda: clock[0])
    apple, phone = Apple(clock), Phone()
    monkeypatch.setattr(ap, "_active_until", apple.until)
    monkeypatch.setattr(notify, "_devices", lambda: phone)

    def whop(user):
        raise AssertionError("Whop was asked about a plan of Apple's")

    def join(number=NUMBER, store="Production", paid=30 * DAY, kinds=None):
        config = ap._config() if store == "Production" else ap._testers(ap._config())
        cookie = ap._cookie(config, number, (clock[0], "yes", clock[0] + paid), "phone")
        user = ap.user_of(cookie)
        m = api.member_key("whop:" + user)
        assert notify.change(box.root, m, user, ["nba"], {"on": True, "kinds": kinds or {}}, clock[0], held=ap.ticket(cookie, user))["on"]
        return SimpleNamespace(m=m, user=user, cookie=cookie, number=number)

    def turn(after=60, wait=True):
        """One round of the background job, `after` seconds later. -> what the phone got in it"""
        clock[0] += after
        had = len(phone.got)
        notify.before(box.root, box.store, clock[0])
        notify.flush(box.root, box.store, whop, now=clock[0], gap=0, whop=box.whop)
        if wait:
            settled()
            settled(ap._tests)
        return [n["title"] for _, n in phone.got[had:]]

    def result(m, final=22):
        """A pick of this member that has just settled."""
        _, ids = slip(box, m, [LEBRON], "single", at=clock[0])
        settle(box, ids[0], "hit", final, clock[0])

    def rows():
        with wa.connect(box.root) as db:
            return [dict(r) for r in db.execute("SELECT * FROM notify_apple")] if notify._have_plans(db) else []
    turn(0)                                                 # the first look is a baseline
    yield SimpleNamespace(box=box, apple=apple, phone=phone, clock=clock, join=join, turn=turn, result=result, rows=rows)
    assert box.sent == []                                   # never through Whop
    settled()


HIT = ["Your pick hit"]


# ------------------------------------------------------------------------------------------------------------- plans that run, end and come back
def test_a_running_plan_gets_its_message_and_apple_is_asked_once_an_hour(a):
    me = a.join()
    [r] = a.rows()
    assert (r["member"], r["number"], r["store"], r["word"], r["until"]) == (me.m, NUMBER, "Production", "yes", NOW + 30 * DAY)
    a.result(me.m)
    assert a.turn() == HIT and a.apple.asked == []          # Apple's answer is a minute old: nobody is asked
    a.clock[0] += 2 * HOUR
    a.result(me.m)
    assert a.turn() == HIT and len(a.apple.asked) == 1      # an old answer is good while a new one is fetched behind it, as in session()
    a.turn()
    assert a.rows()[0]["heard"] == a.apple.asked[0][1]      # and it is written down, for the time after a restart
    for _ in range(50):
        a.result(me.m)
        a.turn()
    assert len(a.apple.asked) == 1


@pytest.mark.parametrize("word", ["ended", "due"])
def test_nothing_from_the_moment_of_apples_notice_and_again_when_the_plan_is_renewed(a, word):
    me = a.join()
    a.apple.word[NUMBER] = word                             # ended, refunded, revoked / could not charge
    a.result(me.m)
    a.apple.notice()
    assert a.turn() == [] and a.turn() == [] and a.turn(20 * 60) == [] and len(a.apple.asked) == 1
    drop(a.box, a.clock[0])
    assert a.turn(300) == [] and a.turn(3 * HOUR) == []
    del a.apple.word[NUMBER]                                # paid again. The member does nothing
    a.apple.notice()
    assert a.turn() + a.turn() == HIT                       # asked in the first round, told as soon as the answer is there: the result had waited
    assert a.turn(DAY) == []


def test_a_refund_is_not_forgotten_by_a_restart_before_the_next_message(a, monkeypatch):
    me = a.join()
    a.apple.word[NUMBER] = "ended"
    a.apple.notice()
    assert a.turn() == [] and len(a.apple.asked) == 1       # nothing to tell, and asked all the same
    assert a.turn() == [] and a.rows()[0]["word"] == "ended" and len(a.apple.asked) == 1
    fresh_lanes(monkeypatch)                                # a deploy: the notice was only in memory
    a.result(me.m)
    drop(a.box, a.clock[0])
    assert a.turn(300) == [] and a.turn() == [] and len(a.apple.asked) == 1


def test_without_a_notice_and_without_a_message_nobody_is_asked(a):
    a.join()
    assert [a.turn(HOUR) for _ in range(5)] == [[]] * 5 and a.apple.asked == []


def test_a_plan_that_ends_without_a_notice_gets_nothing_after_its_last_day(a):
    me = a.join(paid=HOUR * 5)
    a.apple.word[NUMBER] = "ended"
    a.clock[0] += 5 * HOUR + 30
    a.result(me.m)
    assert a.turn() == [] and a.turn() == [] and len(a.apple.asked) == 1      # the paid time is over: asked first, never told first


def test_a_renewal_without_a_notice_is_found_on_the_paid_day(a):
    me = a.join(paid=HOUR * 5)
    a.clock[0] += 5 * HOUR + 30
    a.result(me.m)
    assert a.turn() + a.turn() == HIT and len(a.apple.asked) == 1
    assert a.turn() == [] and a.rows()[0]["until"] > a.clock[0] + 29 * DAY


def test_a_renewal_is_noticed_within_the_hour_also_without_a_notice(a):
    me = a.join()
    a.apple.word[NUMBER] = "ended"
    a.apple.notice()
    a.result(me.m)
    assert a.turn() == [] and a.turn() == []
    del a.apple.word[NUMBER]
    got = [a.turn(300) for _ in range(14)]
    assert sum(got, []) == HIT and len(a.apple.asked) == 2


# ------------------------------------------------------------------------------------------------------------- Apple says nothing
def test_when_apple_is_silent_the_last_answer_counts_up_to_the_limit_then_results_wait(a):
    me = a.join(paid=2 * HOUR)
    a.apple.down = True
    a.clock[0] += 2 * HOUR
    a.result(me.m)
    assert a.turn() + a.turn() == HIT                       # asked first; then, without an answer, what was known counts, as in session()
    a.clock[0] = NOW + 2 * HOUR + ap.KEEP_S - 600
    a.result(me.m)
    assert a.turn() + a.turn() == HIT
    a.clock[0] = NOW + 2 * HOUR + ap.KEEP_S + 1
    a.result(me.m)
    drop(a.box, a.clock[0])
    assert [a.turn(600) for _ in range(12)] == [[]] * 12
    with notify.connect(a.box.root) as db:                  # not lost: it still waits, and nothing says that it was told
        assert db.execute("SELECT count(*) FROM notify_waiting WHERE member=?", (me.m,)).fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM notify_told WHERE member=? AND kind='pick'", (me.m,)).fetchone()[0] == 2
    a.apple.down = False
    assert sum((a.turn(600) for _ in range(8)), []) == HIT


def test_a_notice_that_apple_does_not_explain_keeps_everything_waiting(a):
    me = a.join()
    a.apple.down = True
    a.apple.notice()
    a.result(me.m)
    assert [a.turn() for _ in range(30)] == [[]] * 30 and len(a.apple.asked) == 1
    a.apple.down = False
    assert sum((a.turn(600) for _ in range(8)), []) == HIT and len(a.apple.asked) == 2


def test_a_slow_apple_holds_up_nobody(a):
    me = a.join()
    other = a.join("700000000000002")
    a.apple.gate = threading.Event()
    a.apple.notice()
    a.result(me.m)
    a.result(other.m)
    began = time.perf_counter()
    for _ in range(5):
        a.turn(wait=False)
    assert time.perf_counter() - began < 15 and [m for m, _ in a.phone.got] == [other.m]
    a.apple.gate.set()
    settled()
    assert a.turn() == HIT and len(a.apple.asked) == 1


def test_a_broken_check_is_no_message_and_loses_nothing(a, monkeypatch):
    me = a.join()
    a.result(me.m)
    monkeypatch.setattr(ap, "standing", lambda *x: (_ for _ in ()).throw(RuntimeError("about " + NUMBER)))
    assert a.turn() == [] and "RuntimeError" in notify.STATUS["last_error"] and NUMBER not in str(notify.STATUS)
    with notify.connect(a.box.root) as db:
        assert db.execute("SELECT count(*) FROM notify_waiting").fetchone()[0] == 1


@pytest.mark.parametrize("env", ["SCOUT_APPLE_IAP", "SCOUT_APPLE_IAP_KEY"])
def test_apple_switched_off_here_is_no_message_and_no_question(a, monkeypatch, env):
    me = a.join()
    a.result(me.m)
    monkeypatch.delenv(env)
    assert a.turn() == [] and a.turn(2 * HOUR) == [] and a.apple.asked == [] and len(a.rows()) == 1


# ------------------------------------------------------------------------------------------------------------- how often Apple is asked
def closest(asked):
    """The shortest time between two questions about one subscription."""
    by = {}
    for number, at, _ in asked:
        by.setdefault(number, []).append(at)
    return min((y - x for v in by.values() for x, y in zip(v, v[1:])), default=float("inf")), by


@pytest.mark.parametrize("how", ["runs", "silent", "ended", "paid day"])
def test_apple_is_asked_at_most_once_an_hour_for_700_members_with_a_round_every_minute(a, how):
    config, people = ap._config(), []
    paid = {"paid day": 95 * 60}.get(how, 30 * DAY)
    with notify.connect(a.box.root) as db:
        db.execute("PRAGMA synchronous=OFF")                # a commit for every question: 55 ms each on a slow disk, and not what is measured here
        for i in range(700):
            number = str(700000000000100 + i)
            cookie = ap._cookie(config, number, (NOW, "yes", NOW + paid), "phone")
            notify._keep_plan(db, f"m{i:03d}", ap.ticket(cookie, ap.user_of(cookie)))
            people.append((f"m{i:03d}", ap.user_of(cookie)))
            if how == "ended":
                a.apple.word[number] = "ended"
    a.apple.down = how == "silent"
    said = []
    for _ in range(150):
        a.clock[0] += 60
        with notify.connect(a.box.root) as db:
            db.execute("PRAGMA synchronous=OFF")
            rows = notify.plans(db)
            said.append(sum(notify.allowed(user, None, db, rows[m]) for m, user in people))
        settled()
    gap, by = closest(a.apple.asked)
    assert gap >= ap.RECHECK_S and len(by) == 700 and max(map(len, by.values())) <= 2, (gap, len(a.apple.asked))
    if how in ("runs", "silent"):
        assert set(said) == {700}
    elif how == "ended":
        assert set(said[:59]) == {700} and set(said[60:]) == {0}
    else:                                                   # one round without an answer on the paid day itself
        assert said.count(0) <= 1 and said.count(700) >= 149


def test_what_a_member_s_own_visit_heard_is_not_asked_again(a, monkeypatch):
    me = a.join()
    a.clock[0] += 2 * HOUR
    assert SESSION(me.cookie)["ok"]                         # the member opens the app: the hourly question goes out
    settled()
    a.result(me.m)
    assert a.turn() == HIT and len(a.apple.asked) == 1
    a.clock[0] += 2 * HOUR
    a.result(me.m)
    a.turn()
    assert len(a.apple.asked) == 2 and SESSION(me.cookie)["ok"] and len(a.apple.asked) == 2      # and the other way round
    assert "renew" in SESSION(me.cookie) and not whop_auth._ENDED


@pytest.mark.parametrize("when", ["runs", "paid day"])
def test_two_processes_ask_once_and_tell_once(a, monkeypatch, when):
    me = a.join(paid=30 * DAY if when == "runs" else 2 * HOUR)
    a.clock[0] += 2 * HOUR
    a.result(me.m)
    first = [a.turn(1)]
    fresh_lanes(monkeypatch)                                # the other process: the same tables, a memory of its own
    first.append(a.turn(1))
    assert len(a.apple.asked) == 1
    got = sum((a.turn(300) for _ in range(14)), [])
    assert sum(first, []) + got == HIT and closest(a.apple.asked)[0] >= ap.RECHECK_S


def test_two_real_processes_claim_one_question(a):
    """Both have the row in hand and want to ask at the same moment: the table lets one of them."""
    a.join()
    code = ("import sqlite3, sys, time\n"
            "db = sqlite3.connect(sys.argv[1], timeout=10)\n"
            "while time.time() < float(sys.argv[2]): pass\n"
            "n = db.execute('UPDATE notify_apple SET asked=? WHERE asked<=?', (float(sys.argv[3]), float(sys.argv[3]) - 3600)).rowcount\n"
            "db.commit(); print(n)")
    claim = re.search(r'UPDATE notify_apple SET asked=\? WHERE member=\? AND asked<=\?', Path(notify.__file__).read_text(encoding="utf-8"))
    assert claim                                            # the statement above is notify._runs' own, for the one row there is
    go = subprocess.run([sys.executable, "-c", "import time; print(time.time())"], capture_output=True, text=True).stdout
    both = [subprocess.Popen([sys.executable, "-c", code, str(a.box.root / "workspace_alerts.db"), str(float(go) + 4), str(NOW + 9999)], stdout=subprocess.PIPE, text=True) for _ in range(2)]
    assert sorted(p.communicate(timeout=60)[0].strip() for p in both) == ["0", "1"]


# ------------------------------------------------------------------------------------------------------------- Apple's test store
def test_a_test_purchase_counts_only_while_testers_are_on(a, monkeypatch):
    monkeypatch.setenv("SCOUT_APPLE_TESTERS", "1")
    me = a.join(store="Sandbox")
    a.result(me.m)
    assert a.rows()[0]["store"] == "Sandbox" and a.turn() == HIT
    monkeypatch.setenv("SCOUT_APPLE_TESTERS", "0")
    a.clock[0] += 2 * HOUR
    a.result(me.m)
    assert a.turn() == [] and a.turn(HOUR) == [] and a.apple.asked == []       # worth nothing, and nobody is asked about it
    monkeypatch.setenv("SCOUT_APPLE_TESTERS", "1")
    assert sum((a.turn(300) for _ in range(3)), []) == HIT and {s for _, _, s in a.apple.asked} == {"Sandbox"}


def test_the_job_never_takes_a_seat_of_the_test_store(a, monkeypatch):
    monkeypatch.setenv("SCOUT_APPLE_TESTERS", "1")
    me = a.join(store="Sandbox")
    fresh_lanes(monkeypatch)                                # after a restart nobody has opened the app yet
    with ap._tests.guard:
        for i in range(ap.SEATS):                           # and every seat is taken by others
            ap._tests.remember(str(800 + i), (NOW, "yes", NOW + 9 * DAY))
    a.clock[0] += 2 * HOUR
    a.result(me.m)
    a.apple.notice(lane=ap._tests)
    assert a.turn() + a.turn() == HIT and len(a.apple.asked) == 1
    assert NUMBER not in ap._tests.known and len(ap._tests.known) == ap.SEATS
    assert NUMBER in ap._tests.stale                        # and the member's own next request still hears that something changed
    a.apple.word[NUMBER] = "ended"
    a.apple.notice(lane=ap._tests)
    a.result(me.m)
    a.clock[0] += 2 * HOUR
    assert a.turn() == [] and a.turn() == []


# ------------------------------------------------------------------------------------------------------------- how long the number is kept
def test_the_number_goes_with_the_switch(a):
    me, other = a.join(), a.join("700000000000002")
    d = notify.change(a.box.root, me.m, me.user, ["nba"], {"on": False}, a.clock[0])
    assert not d["on"] and [r["member"] for r in a.rows()] == [other.m]
    notify._PLANS.append((me.m, ap.ticket(me.cookie, me.user)))        # an opening that was under way at the same moment
    a.turn()
    assert [r["member"] for r in a.rows()] == [other.m]
    wa.subscription(a.box.root, other.m, False)                         # the stop link
    assert a.rows() == []
    raw = b"".join(p.read_bytes() for p in a.box.root.glob("workspace_alerts.db*"))
    assert NUMBER.encode() not in raw                                   # overwritten in the file, not only unlinked


def test_deleting_the_account_takes_the_number_away(a):
    me, other = a.join(), a.join("700000000000002")
    account_delete._alerts(me.user)
    assert [r["member"] for r in a.rows()] == [other.m]
    notify._PLANS.append((me.m, ap.ticket(me.cookie, me.user)))
    a.turn()
    assert [r["member"] for r in a.rows()] == [other.m]


@pytest.mark.parametrize("asked", [True, False])
def test_a_plan_that_is_over_is_forgotten_after_thirty_days(a, asked):
    me = a.join(paid=DAY)
    a.apple.word[NUMBER] = "ended"
    a.clock[0] += 2 * DAY
    if asked:
        a.result(me.m)                                      # something to tell: Apple is asked and says no
        assert a.turn() == [] and a.turn() == [] and a.rows()[0]["word"] == "ended"
    assert a.rows()[0]["until"] == NOW + DAY
    a.clock[0] = NOW + 31 * DAY - 120
    a.turn()
    assert len(a.rows()) == 1
    a.turn(180)
    assert a.rows() == []
    a.result(me.m)
    assert a.turn() == [] and a.turn() == []                 # without a number nobody can say that the plan runs


def test_switched_off_again_the_table_is_gone(a, monkeypatch):
    me = a.join()
    a.result(me.m)
    monkeypatch.setenv("SCOUT_NOTIFY_APPLE", "0")
    assert a.turn() == [] and a.rows() == []
    with wa.connect(a.box.root) as db:
        assert not notify._have_plans(db)


def test_saved_filters_look_at_the_plan_too(a):
    me = a.join(kinds={"saved": True, "drops": False})
    prefs(a.box, me.m, alerts=[{"name": "Mine", "filters": {"sport": "nba"}}])
    from tests.test_notify import FEEDS

    def look(line, rev):
        a.clock[0] += 1000
        sports, stars = notify.wanted(a.box.root, a.box.store, a.clock[0])
        r = row("LeBron James", line, rev=rev)
        r["event"]["start_utc"] = "2027-06-01T00:00:00+00:00"
        notify.look(a.box.root, a.box.store, [r], {"feeds": FEEDS}, stars, None, now=a.clock[0], sports=sports)
        settled()
    look(25.5, "1")
    look(26.5, "2")
    assert len(a.turn(1)) == 1
    a.apple.word[NUMBER] = "ended"
    a.apple.notice()
    look(27.5, "3")
    look(28.5, "4")
    assert a.turn(1) == [] and me.m not in notify._SAVED


# ------------------------------------------------------------------------------------------------------------- the page, over real requests
@pytest.fixture
def web(srv, monkeypatch):  # noqa: F811
    for k, v in (("SCOUT_NOTIFY", "1"), ("SCOUT_BACKGROUND_ALERTS", "1"), ("WHOP_API_KEY", "test"), ("WHOP_NOTIFICATION_EXPERIENCE_ID", "exp_test"), ("SCOUT_UPGRADE", "1")):
        monkeypatch.setenv(k, v)
    setup_apple(monkeypatch, srv["dir"])
    monkeypatch.setattr(whop_auth, "session", SESSION)      # the real sign-in: a signed cookie of Apple's, no stand-in
    monkeypatch.setattr(whop_auth, "cookie_valid", VALID)
    monkeypatch.setattr(ap, "_active_until", lambda config, original: time.time() + 30 * DAY)
    monkeypatch.setattr(wa, "start", lambda s: None)
    can = srv["can"] = {"web": True, "apns": True}
    monkeypatch.setattr(nd, "configured", lambda: dict(can))
    monkeypatch.setattr(nd, "public_key", lambda root=None: "key")
    monkeypatch.setattr(nd, "register", lambda root, member, kind, address, env=None, now=None, device=None: srv["devices"].add(member) or nd._new_id(member))
    monkeypatch.setattr(nd, "has", lambda root, member: member in srv["devices"])
    monkeypatch.setattr(nd, "send", lambda root, member, note: srv["got"].append(note) or {"sent": 1, "gone": 0, "failed": 0})
    srv.update(devices=set(), got=[], seen=[])
    for bucket in ("notify", "notify_device"):
        api._HITS.setdefault(bucket, {}).clear()
    notify.reset()
    yield srv
    notify.reset()
    account_delete.reset()


def phone_of(number=NUMBER):
    return ap._cookie(ap._config(), number, (time.time(), "yes", time.time() + 30 * DAY), "phone", {"at": time.time()})


def ask(s, method, path, body=None, cookie="", ua=APP):
    c = http.client.HTTPConnection("127.0.0.1", s["port"], timeout=20)
    c.request(method, path, body=None if body is None else json.dumps(body).encode(),
              headers={"Origin": s["base"], "User-Agent": ua, "Cookie": f"{whop_auth.COOKIE}={cookie}", **({"Content-Type": "application/json"} if body is not None else {})})
    r = c.getresponse()
    raw = r.read()
    s["seen"].append(raw + repr([h for h in r.getheaders() if h[0] != "Set-Cookie"]).encode())
    c.close()
    try:
        return r.status, json.loads(raw)
    except ValueError:
        return r.status, None


def kept(s):
    p = Path(s["dir"]) / "workspace_alerts.db"
    if not p.exists():
        return None
    con = sqlite3.connect(p)
    try:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE name='notify_apple'").fetchone():
            return None
        return [r[0] for r in con.execute("SELECT number FROM notify_apple")]
    finally:
        con.close()


def test_a_member_of_apple_s_over_real_requests(web, capfd):
    cookie, me = phone_of(), "/api/upgrade/me"
    assert ask(web, "GET", me, cookie=cookie)[1]["features"]["notify"] == {"whop": False, "on": False, "tz": None}
    assert ask(web, "POST", "/api/upgrade/notify", {"on": True}, cookie)[0] == 409 and kept(web) is None       # no way to them yet: nothing is kept
    assert ask(web, "POST", "/api/upgrade/notify-device", {"kind": "apns", "address": "a1" * 32}, cookie)[0] == 200 and kept(web) is None
    notify.before(web["dir"], api.store())
    assert kept(web) is None                                                    # a phone alone is no reason to keep it: notifications are off
    st, d = ask(web, "POST", "/api/upgrade/notify", {"on": True}, cookie)
    assert st == 200 and d["on"] and d["device"] and not d["whop"] and kept(web) == [NUMBER]
    assert ask(web, "POST", "/api/upgrade/notify", {"test": True}, cookie)[0] == 200 and len(web["got"]) == 1
    with notify.connect(web["dir"]) as db:                                      # lost, or kept off for a while: every one of these brings it back
        for path, body in (("notify", None), ("me", None), ("notify-device", {"kind": "apns", "address": "a1" * 32})):
            db.execute("DELETE FROM notify_apple")
            db.commit()
            notify._PLAN_SEEN.clear()
            assert ask(web, "POST" if body else "GET", "/api/upgrade/" + path, body, cookie)[0] == 200
            notify.before(web["dir"], api.store())
            assert kept(web) == [NUMBER], path
    ask(web, "GET", me, cookie=cookie)
    ask(web, "GET", me, cookie=cookie)
    assert len(notify._PLANS) == 0                                              # once a day is enough
    ask(web, "GET", "/api/upgrade/notify", cookie=phone_of("700000000000002"))
    assert kept(web) == [NUMBER]                                                # somebody who has notifications off
    assert ask(web, "POST", "/api/upgrade/notify", {"on": False}, cookie)[1]["on"] is False and kept(web) == []
    out = capfd.readouterr()
    everything = b"".join(web["seen"]) + (out.out + out.err + str(notify.STATUS) + str(wa._STATUS)).encode()
    assert len(web["seen"]) == 12 and b"70000000000000" not in everything


def test_the_number_is_in_no_text_anybody_writes(a, caplog, capfd):
    me = a.join()
    held = ap.ticket(me.cookie, me.user)
    assert NUMBER not in f"{held} {held!r} {[held]} {(held,)}" + "%s %r" % (held, held) and held.number == NUMBER
    a.apple.down = True                                     # an exception that quotes it
    a.apple.notice()
    a.result(me.m)
    a.turn()
    a.turn(2 * HOUR)
    out = capfd.readouterr()
    doc = notify.settings(a.box.root, me.m, me.user, a.clock[0])
    preview = wa.preview(a.box.root, a.box.store.get_state, [], lambda d: True, now=a.clock[0])
    assert NUMBER not in out.out + out.err + caplog.text + json.dumps(doc) + json.dumps(preview) + str(notify.STATUS) + str(wa._STATUS)
    assert not any(NUMBER in json.dumps(n) for _, n in a.phone.got)


def test_a_cookie_of_somebody_else_gives_no_ticket(a):
    me, other = a.join(), a.join("700000000000002")
    assert ap.ticket(me.cookie, other.user) is None and ap.ticket("good-user_a", me.user) is None and ap.ticket(None, me.user) is None
    whop_auth.end_session(me.cookie)
    assert ap.ticket(me.cookie, me.user) is None


@pytest.mark.parametrize("ua, can, shown", [(APP, {"web": True, "apns": False}, False), (APP, {"web": False, "apns": True}, True), (APP, {}, False),
                                            ("Mozilla/5.0", {"web": True, "apns": False}, True), ("Mozilla/5.0", {"web": False, "apns": True}, False)])
def test_no_switch_where_this_server_can_send_nothing(web, ua, can, shown):
    """In the app only Apple's push arrives: until its keys are set nobody without Whop is offered a switch there."""
    web["can"].clear()
    web["can"].update(can)
    assert ("notify" in ask(web, "GET", "/api/upgrade/me", cookie=phone_of(), ua=ua)[1]["features"]) is shown


def test_deleting_the_account_over_a_real_sign_in(web):
    cookie = phone_of()
    web["devices"].add(api.member_key("whop:" + USER(cookie)))
    assert ask(web, "POST", "/api/upgrade/notify", {"on": True}, cookie)[0] == 200 and kept(web) == [NUMBER]
    account_delete._alerts(USER(cookie))
    assert kept(web) == []


# ------------------------------------------------------------------------------------------------------------- the privacy text, and everything off
def test_the_privacy_text_says_it_only_with_the_switch(monkeypatch):
    monkeypatch.setenv("SCOUT_NOTIFY", "1")
    monkeypatch.delenv("SCOUT_NOTIFY_APPLE", raising=False)
    before, words = legal.page("/privacy"), legal.NOTIFY_APPLE_WORDS.encode()
    monkeypatch.setenv("SCOUT_NOTIFY_APPLE", "1")
    after = legal.page("/privacy")
    assert words not in before and after.replace(words, b"") == before and after.count(words) == 1
    assert f"{notify.APPLE_FORGET_S // DAY} days".encode() in words and words.count(b".") == 1
    monkeypatch.setenv("SCOUT_NOTIFY", "0")
    assert words not in legal.page("/privacy")


@pytest.mark.parametrize("value", [None, "", "0", "yes"])
def test_without_the_switch_everything_is_as_before(web, monkeypatch, value):
    monkeypatch.setenv("SCOUT_NOTIFY_APPLE", value) if value is not None else monkeypatch.delenv("SCOUT_NOTIFY_APPLE")
    for name in ("ticket", "standing"):
        monkeypatch.setattr(ap, name, lambda *x: pytest.fail("asked about a plan of Apple's"))
    cookie = phone_of()
    web["devices"].add(api.member_key("whop:" + USER(cookie)))
    assert "notify" not in ask(web, "GET", "/api/upgrade/me", cookie=cookie)[1]["features"]
    st, d = ask(web, "GET", "/api/upgrade/notify", cookie=cookie)
    assert st == 200 and d["on"] is False and d["device"] is False
    assert ask(web, "POST", "/api/upgrade/notify", {"on": True}, cookie) == (409, {"error": "This device cannot get notifications yet."})
    assert ask(web, "POST", "/api/upgrade/notify-device", {"kind": "apns", "address": "a1" * 32}, cookie)[0] == 200
    notify.change(web["dir"], "w", "user_w", ["nba"], {"on": True}, time.time() - 900)                 # a Whop member beside them
    with notify.connect(web["dir"]) as db:                                                            # and one of Apple's from a time when it was on
        db.execute("INSERT INTO notify_people SELECT 'x', 'apple_x', live, kinds, quiet, tz, sports, since, opened_at, status FROM notify_people WHERE member='w'")
    drop(SimpleNamespace(root=web["dir"]), time.time() - 300)
    asked = []
    notify.before(web["dir"], api.store())
    notify.flush(web["dir"], api.store(), lambda u: asked.append(u) or True, gap=0, whop=lambda *x: "queued")
    assert asked == ["user_w"] and [n["kind"] for n in web["got"]] == [] and notify._PLANS.__len__() == 0
    with sqlite3.connect(Path(web["dir"]) / "workspace_alerts.db") as db:
        assert {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")} == {
            "subscriptions", "seen", "baselines", "deliveries", "notify_people", "notify_told", "notify_waiting", "notify_meta"}
    db.close()


@pytest.mark.skipif(not os.environ.get("CI"), reason="load test: on GitHub only")
def test_a_whole_round_for_700_members_of_apple_s(a):
    import warnings
    a.phone.has = lambda root, m: True
    for i in range(700):
        a.join(str(700000000001000 + i))
    a.clock[0] += 2 * HOUR                                  # every answer is old
    drop(a.box, a.clock[0])
    began = time.perf_counter()
    got = a.turn(300)
    took = time.perf_counter() - began
    warnings.warn(f"apple round: 700 members {took:.2f} s, {len(a.apple.asked)} questions")
    assert len(got) == 700 == len(a.apple.asked) and took < 60
    for _ in range(50):
        a.turn()
    assert len(a.apple.asked) == 700
