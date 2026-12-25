"""delacct-1224, what the second reader found: the record that cannot be written half way, a member others had hidden, a missing address of the
sports service, late writes, limits. The same real Handler and stores as tests/test_account_delete_1224.py."""
import json
import sqlite3
import time

import pytest

import account_delete as ad
import community_slips as cs
import legal
import reviews
import server
import whop_auth as w
import workspace_api as wa
from tests.test_account_delete_1224 import (A, B, BEGIN, NOW, ask, check_deleted, cookie, everything, fill, forget, full, order, seed, site,  # noqa: F401
                                            sports)
from tests.test_stay_signed_in_1223 import whop  # noqa: F401


def note_of(r):
    return next(c for c in r.cookies if c.startswith("pg_deleted=")).split(";")[0]


def rows(folder, sql, *args, db="account_deleted.db"):
    con = sqlite3.connect(folder / db)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


# ---------------------------------------------------------------------------------------------- the record fails after it has begun
@pytest.mark.parametrize("nth", range(1, 9))
def test_once_it_has_begun_the_answer_is_never_that_nothing_was_deleted(full, monkeypatch, nth):  # noqa: F811
    """Six stores, "the web part is done", "the sports part is done": eight times the record is written after the first."""
    before, real, count = everything(full.dir), ad._save, []

    def save(*a, **k):
        count.append(1)
        if len(count) == nth:
            raise sqlite3.OperationalError("database or disk is full")
        return real(*a, **k)
    monkeypatch.setattr(ad, "_save", save)
    held = cookie()
    r = ask(full, "POST", ad.ROUTE, order(), held)
    assert len(count) >= nth and (r.code, r.json["done"]) == (200, False)
    assert any(c.startswith(w.COOKIE + "=;") for c in r.cookies) and not w.session(held)
    assert "We are still deleting your account data." in ask(full, "GET", ad.LAST, Cookie=note_of(r)).text
    assert ad._ST["jobs"][A].next > time.time() - 1                     # tried again soon, not in a circle
    if nth % 2:
        forget()                                                        # and also when the process ends right there
        assert ad._load()
    job = ad._ST["jobs"][A]
    ad._work(job, server)
    assert job.told() and "Your account data is deleted." in ask(full, "GET", ad.LAST, Cookie=note_of(r)).text
    check_deleted(before, everything(full.dir))


def test_a_record_that_is_really_locked_half_way(full, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ad, "RECORD_WAIT_S", 0.2, raising=False)
    before, held_by = everything(full.dir), []
    real = ad.STEPS["workspace"]

    def step(user):
        real(user)
        if not held_by:
            con = sqlite3.connect(full.dir / "account_deleted.db", isolation_level=None, check_same_thread=False)
            con.execute("BEGIN IMMEDIATE")
            held_by.append(con)
    monkeypatch.setitem(ad.STEPS, "workspace", step)
    t = time.time()
    r = ask(full, "POST", ad.ROUTE, order(), cookie())
    assert (r.code, r.json["done"]) == (200, False) and time.time() - t < 8
    job = ad._ST["jobs"][A]
    assert not job.told() and ad.refused(A, int(time.time()) + 5)
    held_by[0].execute("ROLLBACK")
    held_by[0].close()
    ad._work(job, server)
    assert job.told()
    check_deleted(before, everything(full.dir))


def test_the_thread_that_finishes_cannot_be_started(full, monkeypatch):  # noqa: F811
    def no(srv):
        raise RuntimeError("can't start new thread")
    monkeypatch.setattr(ad, "begin", no)
    r = ask(full, "POST", ad.ROUTE, order(), cookie())
    assert (r.code, r.json["done"]) == (200, True)


def test_the_account_id_leaves_the_record_even_when_the_last_note_fails(full, monkeypatch):  # noqa: F811
    ask(full, "POST", ad.ROUTE, order(), cookie())
    job, real, fails = ad._ST["jobs"][A], ad._save, []
    job.web_at -= 100
    ad._work(job, server)
    job.web_at -= 2000

    def save(*a, **k):
        if len(fails) < 2:
            fails.append(1)
            raise sqlite3.OperationalError("database is locked")
        return real(*a, **k)
    monkeypatch.setattr(ad, "_save", save)
    for _ in range(2):
        try:
            ad._work(job, server)
        except sqlite3.Error:                                           # the worker of before caught it one floor higher
            pass
        assert rows(full.dir, "SELECT user FROM jobs") == [(A,)]
        assert ad._ST["jobs"][A] is job and job.due() > time.time() + 1  # waits for its next try
    ad._work(job, server)
    assert not ad._ST["jobs"] and rows(full.dir, "SELECT COUNT(*) FROM jobs") == [(0,)]
    assert A.encode() not in (full.dir / "account_deleted.db").read_bytes()


# ---------------------------------------------------------------------------------------------- the record cannot be read after a restart
def test_a_locked_record_costs_a_moment_and_open_deletions_go_on(full, monkeypatch):  # noqa: F811
    with ad._db() as con:
        con.execute("INSERT INTO gone VALUES(?,?)", (ad.code(A), NOW))
        con.execute("INSERT INTO jobs(user, at) VALUES(?,?)", (A, NOW))
    ad.reset()
    lock = sqlite3.connect(full.dir / "account_deleted.db", isolation_level=None, check_same_thread=False)
    lock.execute("BEGIN EXCLUSIVE")
    t = time.time()
    assert w.session(cookie(B)) and time.time() - t < 3                 # it was ten seconds for each request
    BEGIN(server)                                                       # the server's start, while the record is locked
    lock.execute("ROLLBACK")
    lock.close()
    end = time.time() + 30
    while not (ad._ST["jobs"].get(A) and ad._ST["jobs"][A].told()) and time.time() < end:
        time.sleep(0.05)
    assert ad._ST["jobs"][A].told() and not w.session(cookie(A, ago=900))
    assert rows(full.dir, "SELECT COUNT(*) FROM receipts WHERE member=?", ad._member(A), db="workspace.db") == [(0,)]


def test_a_full_disk_does_not_forget_who_was_signed_out(full, monkeypatch):  # noqa: F811
    """Notes that ran out are removed when the record is read. That is a write, and it may fail: the other notes count all the same."""
    ask(full, "POST", ad.ROUTE, order(), cookie())
    with ad._db() as con:
        con.execute("INSERT INTO gone VALUES('long ago', 5)")
    ad.reset()
    real = sqlite3.connect

    class Full(sqlite3.Connection):
        def execute(self, sql, *a):
            if sql.startswith(("DELETE", "BEGIN IMMEDIATE")):
                raise sqlite3.OperationalError("database or disk is full")
            return super().execute(sql, *a)
    with monkeypatch.context() as m:
        m.setattr(ad.sqlite3, "connect", lambda *a, **k: real(*a, **{**k, "factory": Full}))
        assert not w.session(cookie(ago=900)) and "long ago" not in ad._ST["gone"]
    ad.reset()
    assert not w.session(cookie(ago=900)) and rows(full.dir, "SELECT who FROM gone") == [(ad.code(A),)]


# ---------------------------------------------------------------------------------------------- other members' choices, limits
def test_who_was_hidden_stays_hidden_for_the_others(full):  # noqa: F811
    a, b = ad._member(A), ad._member(B)
    ask(full, "POST", ad.ROUTE, order(), cookie())
    assert rows(full.dir, "SELECT member, author FROM hidden ORDER BY author", db="community.db") == sorted([(b, a), (b, "wm-somebody")], key=lambda r: r[1])
    page = ask(full, "GET", ad.PAGE, held=cookie(B)).text
    assert "Other members’ choice to hide you in Community" in page


def test_the_number_of_shares_a_day_does_not_start_again(full):  # noqa: F811
    a, now = ad._member(A), time.time()
    with cs._writer(cs._state()) as con:
        con.execute("DELETE FROM shares")
        for at in (now - 90000, now - 5000, now - 50):
            con.execute("INSERT INTO shares(member, at) VALUES(?,?)", (a, at))
    ask(full, "POST", ad.ROUTE, order(), cookie())
    with cs._writer(cs._state()) as con:
        assert cs._left(con, a, now) == {"hour": cs.SHARES_HOUR - 1, "day": cs.SHARES_DAY - 2}
        assert con.execute("SELECT COUNT(*) FROM shares").fetchone()[0] == 2                    # the one older than a day goes


def test_a_picture_that_cannot_be_removed_keeps_its_owner_until_it_is(full, monkeypatch):  # noqa: F811
    before = everything(full.dir)
    with monkeypatch.context() as m:
        m.setattr(type(full.dir), "unlink", lambda self, *a, **k: (_ for _ in ()).throw(PermissionError("in use")))
        r = ask(full, "POST", ad.ROUTE, order(), cookie())
    assert r.json["done"] is False
    assert rows(full.dir, "SELECT COUNT(*) FROM photos WHERE user_id=?", A, db="reviews.db") == [(2,)]
    ad._work(ad._ST["jobs"][A], server)
    assert ad._ST["jobs"][A].told() and not [f for f in reviews.photo_dir().iterdir() if f.read_bytes() == b"picture 1"]
    check_deleted(before, everything(full.dir))


# ---------------------------------------------------------------------------------------------- what was still under way, and a quick return
def test_what_was_written_late_is_gone_when_the_member_comes_back_at_once(full):  # noqa: F811
    ask(full, "POST", ad.ROUTE, order(), cookie())
    wm = ad._member(A)
    wa.store().submit(lambda con: (fill(con, "receipts", receipt_id="late", member=wm, sport="cs2", pick_id=77, tracked_at="2026-12-24T10:00:00Z"),
                                   fill(con, "member_state", member=wm)))                        # a request from before, finished after it
    assert w.session(cookie(ago=-2))                                    # signed in again, seconds later
    look = lambda t: rows(full.dir, f"SELECT COUNT(*) FROM {t} WHERE member=?", wm, db="workspace.db")[0][0]     # noqa: E731
    assert (look("receipts"), look("member_state")) == (0, 0)
    seed(A)                                                             # and this is new
    new, job = everything(full.dir), ad._ST["jobs"][A]
    assert w.session(cookie(ago=-2)) and everything(full.dir) == new
    job.web_at -= 3000
    ad._work(job, server)
    assert everything(full.dir) == new and not ad._ST["jobs"]


def test_a_return_that_cannot_be_noted_waits_and_takes_nothing_new(full, monkeypatch):  # noqa: F811
    """Without the note a restart would forget the return, and the later look would take the new data."""
    ask(full, "POST", ad.ROUTE, order(), cookie())
    real, tries = ad._save, []

    def save(*a, **k):
        tries.append(1)
        raise sqlite3.OperationalError("database or disk is full")
    monkeypatch.setattr(ad, "_save", save)
    assert not w.session(cookie(ago=-2)) and not w.session(cookie(ago=-2)) and len(tries) == 1      # not once more for every request
    monkeypatch.setattr(ad, "_save", real)
    ad._ST["jobs"][A].hold = 0
    assert w.session(cookie(ago=-2)) and rows(full.dir, "SELECT back > 0 FROM jobs") == [(1,)]


# ---------------------------------------------------------------------------------------------- the sports service
@pytest.mark.parametrize("env, done", [
    ({"SPORTS_API": "1"}, False), ({"SPORTS_API": "1", "SPORTS_API_MODE": "service"}, False), ({"SPORTS_API": "1", "SPORTS_API_MODE": "nonsense"}, False),
    ({"SPORTS_API": "1", "SPORTS_API_MODE": "inprocess"}, True), ({}, True)])
def test_without_an_address_nobody_says_the_sports_part_is_done(full, monkeypatch, env, done):  # noqa: F811
    for k in ("SPORTS_API_MODE", "SPORTS_API_BASE", "SPORTS_API_INTERNAL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SPORTS_TOKEN_SECRET", "s" * 40)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert ask(full, "POST", ad.ROUTE, order(), cookie()).json["done"] is done


def test_sports_switched_off_for_a_while_is_not_sports_deleted(full, sports, monkeypatch):  # noqa: F811
    monkeypatch.delenv("SPORTS_API")
    monkeypatch.delenv("SPORTS_UI")
    sports.answer = OSError("no route")
    assert ask(full, "POST", ad.ROUTE, order(), cookie()).json["done"] is False
    sports.answer = {"done": True}
    ad._work(ad._ST["jobs"][A], server)
    assert ad._ST["jobs"][A].told()


def test_a_missing_sports_secret_is_not_sports_deleted(full, sports, monkeypatch):  # noqa: F811
    monkeypatch.delenv("SPORTS_TOKEN_SECRET")
    assert ask(full, "POST", ad.ROUTE, order(), cookie()).json["done"] is False and not sports.calls


# ---------------------------------------------------------------------------------------------- words
def test_the_words_that_were_not_quite_true(site):  # noqa: F811
    form = ask(site, "GET", ad.PAGE, held=cookie()).text
    assert "you start empty" not in form and "your account starts empty" in form and "An unfinished slip on another phone or computer" in form
    r = ask(site, "POST", ad.ROUTE, order(), cookie())
    assert "you start empty" not in ask(site, "GET", ad.LAST, Cookie=note_of(r)).text
    assert "a note without your name for 15 minutes" in ask(site, "GET", "/privacy").text and "15 minutes" in legal.DELETE_WORDS


def test_only_a_deletion_that_never_began_says_so(site, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ad, "_db", lambda *a: (_ for _ in ()).throw(sqlite3.OperationalError("disk is full")))
    r = ask(site, "POST", ad.ROUTE, order(), cookie())
    assert (r.code, json.loads(r.raw)) == (503, {"error": "nothing_deleted"})


# ---------------------------------------------------------------------------------------------- what the two checkers found
def test_the_whop_account_stays_and_where_it_is_closed(site):  # noqa: F811
    keeps = "Your Whop account, your plan and your payments. Whop keeps those. You can close your Whop account in Whop’s settings."
    link = '<a href="https://whop.com/@me/settings/" target="_blank" rel="noopener">'
    for held in (cookie(), cookie(ago=3000)):
        page = ask(site, "GET", ad.PAGE, held=held).text
        assert page.count(keeps) == 1 and page.count(link) == 1 and "Whop or Apple keeps those" not in page
    r = ask(site, "POST", ad.ROUTE, order(), cookie())
    last = ask(site, "GET", ad.LAST, Cookie=note_of(r)).text
    assert last.count("Your Whop account stays") == 1 and last.count(link) == 1


def test_the_way_back_with_and_without_a_plan(site):  # noqa: F811
    with_plan = "If you land on the board, open Tools (on a phone: More, All tools) and tap Delete account again."
    without = "If you land on another page, tap Delete account there again."
    page = ask(site, "GET", ad.PAGE, held=cookie(ago=3000)).text
    assert with_plan in page and without not in page
    site.whop.paid = {B}
    page = ask(site, "GET", ad.PAGE, held=cookie(ago=3000, ok=False)).text
    assert without in page and with_plan not in page and "Tools" not in page and "tools" not in page and "Sign in again first" in page


def test_the_reviews_page_hears_whether_members_can_delete(site, monkeypatch):  # noqa: F811
    site.whop.paid = {B}
    on = ask(site, "GET", "/api/reviews/me", held=cookie(ok=False)).json
    monkeypatch.setenv("SCOUT_DELETE_ACCOUNT", "0")
    off = ask(site, "GET", "/api/reviews/me", held=cookie(ok=False)).json
    assert on["delete_account"] is True and on["member"] is False and off == {k: v for k, v in on.items() if k != "delete_account"}


def test_the_policy_says_what_a_deletion_leaves(monkeypatch):
    text = lambda path="/privacy": legal.page(path).decode("utf-8")                                    # noqa: E731
    part = lambda t, name: t.split(name + "</h2>", 1)[1].split("<h2", 1)[0]                             # noqa: E731
    monkeypatch.delenv("SCOUT_DELETE_ACCOUNT", raising=False)
    on, terms = text(), text("/terms")
    choices, keep = part(on, "Your choices"), part(on, "How long we keep it")
    assert choices.startswith("<p>You can delete your account data yourself: open Tools (on a phone: More, All tools), then Account, then Delete account. Without a plan, the link is on the page you see after signing in.")
    assert "a copy of your data, or for help with deleting it, contact us" in choices and "to have your account data deleted" not in choices
    assert f"for about {ad.KEEP_S // 86400} days" in keep
    for word in ("sharing or reviews", "daily limits", "backups", "server logs", "choice to hide you", "does not close your Whop account"):
        assert word in keep, word
    assert legal.UPDATED in on and legal.UPDATED in terms                # both pages changed in the release that brings Delete account
    monkeypatch.setenv("SCOUT_DELETE_ACCOUNT", "0")
    off = text()
    assert "To ask for a copy of your data, or to have your account data deleted, contact us" in off and "yourself" not in part(off, "Your choices")
    assert "When you delete" not in off and text("/terms") == terms


def test_a_deletion_whose_answer_was_lost_is_told_all_the_same(full):  # noqa: F811
    """The browser still holds the sign-in, or only the note of the answer it never showed: the screen is the last page, not "sign in"."""
    held = cookie()
    r = ask(full, "POST", ad.ROUTE, order(), held)
    assert ask(full, "POST", ad.ROUTE, order(), held).code == 401        # the page reloads after that
    signed_out = ask(full, "GET", ad.PAGE).text
    for page in (ask(full, "GET", ad.PAGE, held=held), ask(full, "GET", ad.LAST, held=held), ask(full, "GET", ad.PAGE, Cookie=note_of(r))):
        assert page.code == 200 and "Your account data is deleted." in page.text and "Your plan was not cancelled." in page.text
    assert ask(full, "GET", ad.PAGE, held=cookie(B)).text.count('id="w"') == 1
    assert w.session(cookie(ago=-2))                                     # back again: from here on nothing says "deleted"
    assert ask(full, "GET", ad.PAGE, held=held).text == ask(full, "GET", ad.PAGE, Cookie=note_of(r)).text == signed_out


# ---------------------------------------------------------------------------------------------- the last page is for the one who deleted (Dec 25)
DROPS = ad.DONE_COOKIE + "=; Max-Age=0"


def test_the_next_member_on_this_browser_is_not_told_that_their_data_is_deleted(full):  # noqa: F811
    note = note_of(ask(full, "POST", ad.ROUTE, order(), cookie()))
    held = cookie(B)
    both = lambda c: {"Cookie": f"{w.COOKIE}={c}; {note}"}                                            # noqa: E731
    assert 'id="w"' in ask(full, "GET", ad.PAGE, **both(held)).text                                  # signed in: their own form
    last = ask(full, "GET", ad.LAST, **both(held))
    assert (last.code, last.headers["Location"]) == (302, "/") and any(c.startswith(DROPS) for c in last.cookies) and w.session(held)
    signed_out = ask(full, "GET", ad.PAGE).text
    w.end_session(held)                                                                              # signed out in another tab, or run out
    assert ask(full, "POST", ad.ROUTE, order(B), **both(held)).code == 401
    for c in (held, cookie(B, exp=NOW - 5)):
        assert ask(full, "GET", ad.PAGE, **both(c)).text == signed_out and ask(full, "GET", ad.LAST, **both(c)).code == 302
    assert rows(full.dir, "SELECT COUNT(*) FROM receipts WHERE member=?", ad._member(B), db="workspace.db") == [(1,)]
    assert "Your account data is deleted." in ask(full, "GET", ad.LAST, Cookie=note).text             # and the one who did it still reads it


def test_the_note_goes_with_the_next_sign_in_and_with_a_sign_out(full, monkeypatch):  # noqa: F811
    note = note_of(ask(full, "POST", ad.ROUTE, order(), cookie()))
    out = ask(full, "GET", "/auth/logout", Cookie=f"{w.COOKIE}={cookie(B)}; {note}")
    assert out.code == 302 and any(c.startswith(DROPS) for c in out.cookies)
    monkeypatch.setattr(w, "finish_login", lambda *a: (cookie(B), "ok"))
    back = ask(full, "GET", "/auth/callback?code=c&state=s", Cookie=note)
    assert back.code == 302 and any(c.startswith(w.COOKIE + "=") for c in back.cookies) and any(c.startswith(DROPS) for c in back.cookies)
    for path in ("/auth/logout", "/auth/callback?code=c&state=s"):                                   # nobody else hears of it
        assert not any(ad.DONE_COOKIE in c for c in ask(full, "GET", path, held=cookie(B)).cookies)


def test_the_last_page_is_not_for_somebody_who_is_signed_in_again(full):  # noqa: F811
    note = note_of(ask(full, "POST", ad.ROUTE, order(), cookie()))
    new = cookie(ago=-2)
    r = ask(full, "GET", ad.LAST, Cookie=f"{w.COOKIE}={new}; {note}")
    assert (r.code, r.headers["Location"]) == (302, "/") and "localStorage" not in r.text and w.session(new)


@pytest.mark.parametrize("why", ["locked", "damaged"])
def test_a_record_that_cannot_be_read_never_says_that_all_is_deleted(full, monkeypatch, why):  # noqa: F811
    monkeypatch.setitem(ad.STEPS, "reviews", lambda user: (_ for _ in ()).throw(sqlite3.OperationalError("database is locked")))
    r = ask(full, "POST", ad.ROUTE, order(), cookie())
    assert r.json["done"] is False
    forget()
    path = full.dir / "account_deleted.db"
    if why == "locked":
        lock = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        lock.execute("BEGIN EXCLUSIVE")
    else:
        path.write_bytes(b"garbage" * 2000)
    for page in (ad.LAST, ad.PAGE):
        said = ask(full, "GET", page, Cookie=note_of(r)).text
        assert "We are still deleting your account data." in said and "Check again" in said and "Your account data is deleted." not in said
    assert rows(full.dir, "SELECT COUNT(*) FROM reviews WHERE user_id=?", A, db="reviews.db") == [(1,)]
    if why == "locked":
        lock.execute("ROLLBACK")
        lock.close()
