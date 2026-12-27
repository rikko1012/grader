"""notify-1227: the routes, /me, the page's parts, the privacy text and account deletion of notify.py. The real Handler, a stand-in for Whop's
sign-in and a fake sender: nothing here can reach Whop."""
import subprocess
import time
from types import SimpleNamespace

import pytest

import account_delete
import legal
import notify
import server
import ui_v3
import workspace_alerts as wa
import workspace_api as api
from tests.test_changelog_bell_1220 import req, srv  # noqa: F401  (the running Handler)


@pytest.fixture
def web(srv, monkeypatch):  # noqa: F811
    for k, v in (("SCOUT_NOTIFY", "1"), ("SCOUT_BACKGROUND_ALERTS", "1"), ("WHOP_API_KEY", "test"), ("WHOP_NOTIFICATION_EXPERIENCE_ID", "exp_test"), ("SCOUT_UPGRADE", "1")):
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(notify, "_devices", lambda: None)
    monkeypatch.setattr(wa, "start", lambda s: srv.setdefault("started", True))
    sent = srv["sent"] = []
    monkeypatch.setattr(wa, "post", lambda user, title, text, **k: sent.append((user, title, text, k)) or ("queued", 0))
    api._HITS["notify"].clear()
    notify.reset()
    yield srv
    notify.reset()


def me(s, user="user_a"):
    st, doc, raw = req(s, "GET", "/api/upgrade/me", user=user)
    assert st == 200, raw[:300]
    return doc["features"]


def test_switch_on_choose_test_and_off_again(web):
    assert me(web)["notify"] == {"whop": True, "on": False, "tz": None}
    st, d, _ = req(web, "GET", "/api/upgrade/notify", user="user_a")
    assert st == 200 and d["on"] is False and d["quiet"] and [k for k, v in d["kinds"].items() if v] == ["drops", "starred", "results"]
    assert req(web, "POST", "/api/upgrade/notify", {"test": True}, "user_a")[0] == 409              # nothing before the member said yes
    st, d, _ = req(web, "POST", "/api/upgrade/notify", {"on": True, "tz": "Europe/Berlin"}, "user_a")
    assert st == 200 and d["on"] and d["tz"] == "Europe/Berlin" and d["whop"] and web["started"]
    assert me(web)["notify"] == {"whop": True, "on": True, "tz": "Europe/Berlin"} and me(web, "user_b")["notify"]["on"] is False
    st, d, _ = req(web, "POST", "/api/upgrade/notify", {"kinds": {"saved": True, "drops": False}}, "user_a")
    assert st == 200 and d["kinds"]["saved"] and not d["kinds"]["drops"]
    assert req(web, "GET", "/api/upgrade/alert-delivery", user="user_a")[1]["enabled"]               # an older page still reads its own row
    assert req(web, "POST", "/api/upgrade/notify", {"test": True}, "user_a")[:2] == (200, {"ok": True, "way": "whop"})
    assert len(web["sent"]) == 1 and web["sent"][0][:2] == ("user_a", "Notifications are on") and "unsubscribe" in web["sent"][0][2]
    assert req(web, "POST", "/api/upgrade/notify", {"test": True}, "user_a")[0] == 429
    st, d, _ = req(web, "POST", "/api/upgrade/notify", {"on": False}, "user_a")
    assert st == 200 and not d["on"] and not me(web)["notify"]["on"] and not req(web, "GET", "/api/upgrade/alert-delivery", user="user_a")[1]["enabled"]
    assert len(web["sent"]) == 1


@pytest.mark.parametrize("body, code", [({"on": "yes"}, 400), ({"kinds": {"x": True}}, 400), ({}, 400), ({"member": "m", "on": True}, 400), (b"x" * 2000, 413)])
def test_a_bad_request_changes_nothing(web, body, code):
    assert req(web, "POST", "/api/upgrade/notify", body, "user_a")[0] == code
    assert notify.settings(web["dir"], api.member_key("whop:user_a"), "user_a")["on"] is False


def test_who_cannot_get_messages(web, monkeypatch):
    assert "notify" not in me(web, "apple-1")                                                       # nobody here can say whether a plan bought through Apple still runs
    monkeypatch.setattr(notify, "_devices", lambda: SimpleNamespace(has=lambda root, m: True))
    assert "notify" not in me(web, "apple-1") and req(web, "POST", "/api/upgrade/notify", {"on": True}, "apple-1")[0] == 409
    assert req(web, "POST", "/api/upgrade/notify", {"test": True}, "apple-1")[0] == 409 and web["sent"] == []
    monkeypatch.setenv("SCOUT_NOTIFY_APPLE", "1")                                                   # tests/test_notify_apple_1227.py has the plan itself
    monkeypatch.setattr(notify, "_devices", lambda: None)
    assert "notify" not in me(web, "apple-1") and req(web, "POST", "/api/upgrade/notify", {"on": True}, "apple-1")[0] == 409      # nothing could reach them
    monkeypatch.setattr(notify, "_devices", lambda: SimpleNamespace(has=lambda root, m: False, configured=lambda: {"web": True, "apns": False}))
    assert me(web, "apple-1")["notify"]["whop"] is False and req(web, "POST", "/api/upgrade/notify", {"on": True}, "apple-1")[0] == 409
    monkeypatch.setattr(notify, "_devices", lambda: SimpleNamespace(has=lambda root, m: True, configured=lambda: {"web": True, "apns": False}))
    st, d, _ = req(web, "POST", "/api/upgrade/notify", {"on": True}, "apple-1")
    assert st == 200 and d["on"] and d["device"] and not d["whop"]
    monkeypatch.setattr(server.Handler, "load_test", lambda self: True)
    assert "notify" not in me(web, "user_a") and req(web, "POST", "/api/upgrade/notify", {"on": True}, "user_a")[0] == 403


def test_opening_the_app_renews(web):
    m = api.member_key("whop:user_a")
    req(web, "POST", "/api/upgrade/notify", {"on": True, "kinds": {"saved": True}}, "user_a")
    old = time.time() - 29 * 86400
    with notify.connect(web["dir"]) as db:
        db.execute("UPDATE notify_people SET opened_at=?", (old,))
        db.execute("UPDATE subscriptions SET expires_at=?", (old + 30 * 86400,))
    me(web)
    me(web)
    assert len(notify._OPENED) == 1
    notify.before(web["dir"], api.store())
    assert wa.subscription(web["dir"], m, now=time.time() + 29 * 86400)["enabled"]


def test_the_stop_link_ends_every_kind(web):
    m = api.member_key("whop:user_a")
    req(web, "POST", "/api/upgrade/notify", {"on": True}, "user_a")
    wa.subscription(web["dir"], m, False)                                                             # server.unsubscribe_page
    assert me(web)["notify"]["on"] is False and req(web, "GET", "/api/upgrade/notify", user="user_a")[1]["on"] is False


def test_switched_off_everything_is_as_before(web, monkeypatch):
    on = {n: ui_v3.bundle(n) for n in ("member.js", "member.css")}
    assert b"/* ---- web/v3/notify.js */" in on["member.js"] and b"/* ---- web/v3/notify.css */" in on["member.css"]
    monkeypatch.setenv("SCOUT_NOTIFY", "0")
    assert "notify" not in me(web) and all(b"web/v3/notify." not in ui_v3.bundle(n) for n in on)
    for method, body in (("GET", None), ("POST", {"on": True})):
        assert req(web, method, "/api/upgrade/notify", body, "user_a")[:2] == req(web, method, "/api/upgrade/no-such-route", body, "user_a")[:2]
    assert req(web, "POST", "/api/upgrade/alert-delivery", {"enabled": True}, "user_a")[1]["enabled"]
    text = legal.page("/privacy").decode()
    assert "which notifications you chose" not in text
    monkeypatch.setenv("SCOUT_NOTIFY", "1")
    assert "which notifications you chose" in legal.page("/privacy").decode()
    assert me(web)["notify"]["on"] is True                                                            # and somebody who subscribed meanwhile is taken over
    d = req(web, "GET", "/api/upgrade/notify", user="user_a")[1]
    assert [k for k, v in d["kinds"].items() if v] == ["saved"]


def test_deleting_the_account(web):
    for u in ("user_a", "user_b"):
        req(web, "POST", "/api/upgrade/notify", {"on": True, "kinds": {"saved": True}}, u)
        with notify.connect(web["dir"]) as db:
            db.execute("INSERT INTO notify_told VALUES(?,?,?,?)", (api.member_key("whop:" + u), "pick", "r1", time.time()))
            db.execute("INSERT INTO notify_waiting VALUES(?,?,?,?)", (api.member_key("whop:" + u), "r2", "s", time.time()))
    account_delete._alerts("user_a")
    with notify.connect(web["dir"]) as db:
        for t in ("notify_people", "notify_told", "notify_waiting", "subscriptions"):
            assert [r[0] for r in db.execute(f"SELECT member FROM {t}")] == [api.member_key("whop:user_b")], t


def test_the_server_has_it_on():
    env = {}
    server.apply_default_flags(env)
    assert env["SCOUT_NOTIFY"] == "1"


def test_the_page_files_parse_and_keep_our_words():
    from tests.test_notify import BANNED
    src = (ui_v3.V3 / "notify.js").read_text("utf-8")
    assert subprocess.run(["node", "--check", str(ui_v3.V3 / "notify.js")], capture_output=True).returncode == 0
    words = src.split("*/", 1)[1]
    assert not BANNED.search(words) and "coming soon" not in words.lower()
