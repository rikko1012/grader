"""delacct-1224, the release: the web service and the sports service restart at different moments. Both real, over HTTP, each with its own data
folder; the sports service is first a version that does not know the route (live before this), then this one."""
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
