"""delacct-1224, the release: the web service and the sports service restart at different moments. Both real, over HTTP, each with its own data
folder; the sports service is first a version that does not know the route (live before this), then this one."""
import http.client
import json
import sqlite3
import threading
import time

import pytest

import account_delete as ad
import scout_flags
import server
import ui_v3
import whop_auth as w
from sports import authtoken, config, member_delete as md, picks, service, web
from sports.assistant import runs
from sports.slips import log
from sports.tests.test_member_delete_1224 import dump, slip, track
from tests.test_account_delete_1224 import A, B, ask, changes, check_deleted, cookie, everything, full, order, site  # noqa: F401
from tests.test_stay_signed_in_1223 import whop  # noqa: F401


class Sports:
    """The real service on one address, which can be taken away and come back there, as a restart does."""
    def __init__(self):
        self.srv, self.port = None, 0

    def start(self):
        self.srv = service.Server(("127.0.0.1", self.port), service.Handler)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def stop(self):
        if self.srv:
            self.srv.shutdown()
            self.srv.server_close()
        self.srv = None


@pytest.fixture
def two(full, monkeypatch, tmp_path_factory):  # noqa: F811
    folder = tmp_path_factory.mktemp("sports")
    monkeypatch.setattr(config, "DATA_DIR", folder)
    monkeypatch.setattr(md, "_GONE", {"path": None, "at": {}})
    monkeypatch.setattr(md, "_RUNS", {})
    monkeypatch.setenv("SPORTS_TOKEN_SECRET", "s" * 40)
    monkeypatch.setenv("SPORTS_API", "1")
    monkeypatch.setenv("SPORTS_UI", "1")
    for user in (A, B):
        track(user, user + "-pick")
        slip(user, "sl-" + user)
    picks.ingest()
    log.ingest()
    with runs.opened():
        pass
    it = Sports()
    it.start()
    monkeypatch.setenv("SPORTS_UPSTREAM", f"127.0.0.1:{it.port}")
    yield it
    it.stop()


def nothing_happened(site, before, there, held):  # noqa: F811
    r = ask(site, "POST", ad.ROUTE, order(), held)
    assert (r.code, r.json) == (503, {"error": "in_a_minute"}) and not r.cookies
    assert changes(before, everything(site.dir)) == ({}, {}) and dump() == there
    assert not (site.dir / "account_deleted.db").exists() and not md._path().exists() and not ad._ST["jobs"] and w.session(held)


def finished(job):
    end = time.time() + 30
    while not job.told() and time.time() < end:                         # the sports service may still be at it when the first answer goes out
        time.sleep(0.05)
        ad._work(job, server)
    return job.told()


def test_the_web_service_is_first(two, full, monkeypatch):  # noqa: F811
    before, there, held = everything(full.dir), dump(), cookie()
    with monkeypatch.context() as m:
        m.delitem(web.ROUTES, md.ROUTE)                                 # sports still runs the version before
        nothing_happened(full, before, there, held)
    two.stop()                                                          # now it restarts
    nothing_happened(full, before, there, held)
    two.start()                                                         # and is this version
    r = ask(full, "POST", ad.ROUTE, order(), held)
    assert r.code == 200 and finished(ad._ST["jobs"][A])
    check_deleted(before, everything(full.dir))
    left, of = repr(dump()), lambda user: (picks.member_hash(authtoken.subject(user)), log.member_hash(authtoken.subject(user)))
    assert A + "-pick" not in left and B + "-pick" in left and not any(h in left for h in of(A)) and all(h in left for h in of(B))


def test_the_sports_service_is_first(two, full, monkeypatch):  # noqa: F811
    """The web service of before has no row, no page and no route (the same as switched off), so nobody can begin."""
    before, there, held = everything(full.dir), dump(), cookie()
    monkeypatch.setattr(w, "delete_on", lambda: False)
    monkeypatch.setattr(ui_v3, "delete_on", lambda: False)
    asked, unknown = (ask(full, "POST", p, order(), held) for p in (ad.ROUTE, "/api/account/unknown"))
    assert 400 <= asked.code < 500 and (asked.code, asked.raw) == (unknown.code, unknown.raw)      # an open page of this screen says "nothing was deleted" to that
    assert b"account-delete" not in ui_v3.bundle("member.js") and b"Delete my account data" not in ask(full, "GET", ad.PAGE, held=held).raw
    assert changes(before, everything(full.dir)) == ({}, {}) and dump() == there and w.session(held)


def test_the_sports_service_goes_away_right_after_its_yes(two, full, monkeypatch):  # noqa: F811
    """The one moment no question can cover: what has begun is kept on the disk and ends when the service is back, also after a restart here."""
    before, real = everything(full.dir), ad._post

    def post(url, token, body):
        if body == {"ask": True}:
            answer = real(url, token, body)
            two.stop()
            return answer
        return real(url, token, body)
    monkeypatch.setattr(ad, "_post", post)
    r = ask(full, "POST", ad.ROUTE, order(), cookie())
    assert (r.code, r.json["done"]) == (200, False) and A + "-pick" in repr(dump())
    check_deleted(before, everything(full.dir))
    ad.reset()                                                          # the web service restarts too
    assert ad._load() and not w.session(cookie(ago=900))
    two.start()
    assert finished(ad._ST["jobs"][A]) and A + "-pick" not in repr(dump()) and B + "-pick" in repr(dump())
    con = sqlite3.connect(full.dir / "account_deleted.db")
    assert con.execute("SELECT sports FROM jobs").fetchall() == [(1,)]
    con.close()


def there(two, method, path, token, body=None):
    """A request straight to the sports service, as any browser can send it."""
    c = http.client.HTTPConnection("127.0.0.1", two.port, timeout=20)
    c.request(method, path, body=None if body is None else json.dumps(body), headers={"Authorization": "Bearer " + token})
    r = c.getresponse()
    doc = json.loads(r.read())
    c.close()
    return r.status, doc


def test_a_members_own_sports_token_deletes_nothing(two, full):  # noqa: F811
    """No typed word, no sign-in of the last quarter of an hour, no sign-out: the web service refuses this sign-in, so sports must not take it."""
    old, rows, now = cookie(ago=100 * 86400), dump(), int(time.time())
    assert ask(full, "POST", ad.ROUTE, order(), old).json == {"error": "sign_in_again"}
    for path in ("/api/sports/token", "/api/sports/token?act=delete&delete=1&at=1&until=9999999999&late=false"):
        token = ask(full, "GET", path, held=old, X_Act="delete").json["token"]
        assert "delete" not in authtoken.verify(token)
        for body in ({"at": now, "until": now, "late": False}, {"at": now, "until": now, "late": True}, {"ask": True}):
            assert there(two, "POST", md.ROUTE, token, body) == (403, {"error": "not_allowed"})
        assert there(two, "GET", "/api/sports/picks/mine", token)[0] == 200
    assert dump() == rows and not md._path().exists() and not md._RUNS and w.session(old)


def test_a_token_from_before_the_deletion_takes_nothing_new(two, full):  # noqa: F811
    stolen = authtoken.mint(A, now=time.time() - 60)["token"]
    assert ask(full, "POST", ad.ROUTE, order(), cookie()).code == 200 and finished(ad._ST["jobs"][A])
    track(A, A + "-new", at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))                     # signed in again, tracked again
    picks.ingest()
    rows, now = dump(), int(time.time())
    fresh = ask(full, "GET", "/api/sports/token", held=cookie(ago=-2)).json["token"]
    for token in (stolen, fresh):
        assert there(two, "POST", md.ROUTE, token, {"at": now, "until": now + 5, "late": False})[0] in (401, 403)
    assert there(two, "GET", "/api/sports/picks/mine", stolen)[0] == 401
    assert dump() == rows and A + "-new" in repr(rows)


def test_the_token_of_a_deletion_is_good_for_that_deletion_only(two, full, monkeypatch):  # noqa: F811
    sent, real = [], ad._post
    monkeypatch.setattr(ad, "_post", lambda url, token, body: sent.append((token, body)) or real(url, token, body))
    assert ask(full, "POST", ad.ROUTE, order(), cookie()).code == 200 and finished(ad._ST["jobs"][A])
    (asked, _), (token, body) = sent[:2]
    now = int(time.time())
    assert there(two, "POST", md.ROUTE, asked, {"ask": True}) == (200, {"ready": True})
    for t, b in ((asked, body), (token, {**body, "until": now + 20}), (token, {**body, "late": True}), (token, {"ask": True}), (token, {})):
        assert there(two, "POST", md.ROUTE, t, b) == (403, {"error": "not_allowed"}), b
    for t in (asked, token):
        assert there(two, "GET", "/api/sports/picks/mine", t)[0] == 401


# ---------------------------------------------------------------------------------------------- the switch
def test_one_switch_with_one_meaning_everywhere(monkeypatch):
    """Four places read it: the sign-in, the page's bundle, the sports service's route and its refusals (its route table: sports/tests)."""
    for value, want in ((None, True), ("", True), ("1", True), ("on", True), ("0", False), (" 0 ", False), ("off", False), ("no", False), ("False", False)):
        monkeypatch.delenv("SCOUT_DELETE_ACCOUNT", raising=False)
        if value is not None:
            monkeypatch.setenv("SCOUT_DELETE_ACCOUNT", value)
        assert [w.delete_on(), ui_v3.delete_on(), ad.on(), md.on()] == [want] * 4, value
    for process in scout_flags.PROCESSES:                               # and the owner's list of switches shows it on both services
        env = {}
        scout_flags.apply(process, env)
        assert env["SCOUT_DELETE_ACCOUNT"] == "1" and "SCOUT_DELETE_ACCOUNT" in scout_flags.names(process)
