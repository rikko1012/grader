"""delacct-1224 (account_delete.py): a member deletes the account data. The real Handler and really signed cookies; Whop is a stand-in and every
store is a temporary file. The question behind most of it: is every row of another member the same afterwards, byte for byte?"""
import email.message
import http.client
import io
import json
import sqlite3
import threading
import time
from http.server import ThreadingHTTPServer

import pytest

import account_delete as ad
import board_parity
import community_slips as cs
import legal
import research_tickets
import reviews
import scout_flags
import server
import slip_builder as sb
import smoke_ns
import tour_v2
import ud_tails
import ui_v3
import whop_auth as w
import workspace_alerts
import workspace_api as wa
import workspace_genie as wg
from tests.test_stay_signed_in_1223 import APP, whop  # noqa: F401  (whop = the stand-in for Whop)

A, B = "user_1", "user_2"
BEGIN = ad.begin
TOKEN = "admin-token-only-for-this-test"
OLD, NOW = "2026-12-01T10:00:00Z", int(time.time())
WEB = {"workspace", "community", "reviews", "alerts", "genie", "studio"}


def forget():
    """What a restart does to memory."""
    ad.reset()
    wa.reset()
    cs.reset()
    wg.reset()


@pytest.fixture
def site(whop, monkeypatch, tmp_path):  # noqa: F811
    for k in ("REQUIRE_WHOP", "RENDER", "RAILWAY_ENVIRONMENT", "RAILWAY_ENVIRONMENT_NAME", "SPORTS_API", "SPORTS_UI", "SPORTS_UPSTREAM", "SPORTS_TOKEN_SECRET",
              "SPORTS_API_MODE", "SPORTS_API_BASE", "SPORTS_API_INTERNAL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("SCOUT_DELETE_ACCOUNT", raising=False)          # as both services run it: nothing set = on
    monkeypatch.setattr(sb, "DB_PATH", tmp_path / ".cache" / "slip_studio.db")
    monkeypatch.setattr(server, "ADMIN_TOKEN", TOKEN)
    monkeypatch.setattr(reviews, "MIN_FREE_BYTES", 0)
    monkeypatch.setattr(ad, "begin", lambda srv: None)                 # the worker has its own test; here each pass is made by hand
    whop.paid = {A, B}
    forget()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield type("Site", (), {"port": httpd.server_address[1], "dir": tmp_path, "whop": whop})
    httpd.shutdown()
    httpd.server_close()
    forget()


def cookie(user=A, ago=5, **more):
    now = int(time.time())
    return w._sign({"u": user, "n": "Mia", "ok": True, "i": f"id-{user}-{ago}", "at": now - ago, "chk": now - 10, "exp": now + 86400, **more})


def ask(s, method, path, body=None, held=None, **headers):
    c = http.client.HTTPConnection("127.0.0.1", s.port, timeout=30)
    h = {"Origin": f"http://127.0.0.1:{s.port}", **({"Content-Type": "application/json"} if body is not None else {}),
         **({"Cookie": f"{w.COOKIE}={held}"} if held else {}), **{k.replace("_", "-"): v for k, v in headers.items()}}
    c.request(method, path, body=json.dumps(body) if isinstance(body, dict) else body, headers={k: v for k, v in h.items() if v is not None})
    r = c.getresponse()
    raw = r.read()
    c.close()
    return type("R", (), {"code": r.status, "raw": raw, "text": raw.decode("utf-8", "replace"), "headers": r.headers, "cookies": r.headers.get_all("Set-Cookie") or [],
                          "json": json.loads(raw) if (r.headers.get("Content-Type") or "").startswith("application/json") else None})


def order(user=A, word="DELETE"):
    return {"word": word, "member": ad._member(user)}


# ---------------------------------------------------------------------------------------------- rows in every store of the map
def fill(con, table, **given):
    """One row with a value in every column, the given ones as they are."""
    cols = [(r[1], (r[2] or "").upper(), r[5]) for r in con.execute(f"PRAGMA table_info({table})")]
    row = {}
    for name, kind, pk in cols:
        if name in given:
            row[name] = given[name]
        elif pk and kind == "INTEGER":
            continue
        else:
            row[name] = 1 if kind in ("INTEGER", "REAL") else "x"
    assert not set(given) - {c[0] for c in cols}, (table, given)
    con.execute(f"INSERT INTO {table}({','.join(row)}) VALUES({','.join('?' * len(row))})", list(row.values()))


def seed(user):
    n, sid = user[-1], "whop:" + user
    wm, owner = wa.member_key(sid), sb._owner(sid)
    now = time.time()

    def work(con):
        con.execute(research_tickets._SCHEMA)
        for stmt in board_parity.DDL.split(";\n"):
            con.execute(stmt.rstrip(";"))
        fill(con, "receipts", receipt_id="r" + n, member=wm, sport="cs2", pick_id=int(n), tracked_at=OLD)
        fill(con, "settlements", receipt_id="r" + n, revision=1, result="hit", supersedes=None)
        fill(con, "slips", slip_id="s" + n, member=wm)
        fill(con, "member_state", member=wm)
        fill(con, "member_rev", member=wm)
        fill(con, "research_tickets", member=wm)
        fill(con, "data_issues", member=wm, note="my note " + n)
    wa.store().submit(work)
    with cs._writer(cs._state()) as con:
        fill(con, "people", member=wm, number=1000 + int(n))
        fill(con, "slips", id="c" + n, member=wm, first_name="Mia", state="", last_lock=now + 9e4)
        fill(con, "shares", member=wm)
    con = reviews._connect(create=True)
    with con:
        fill(con, "reviews", user_id=user, display_name="Mia " + n, stars=5, photos=json.dumps(["%032x" % int(n)]))
        fill(con, "photos", id="%032x" % int(n), user_id=user)
        fill(con, "photos", id="%032x" % (int(n) + 100), user_id=user)          # uploaded, never attached
    con.close()
    for pid in ("%032x" % int(n), "%032x" % (int(n) + 100)):
        for f in reviews._photo_files(pid):
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"picture " + n.encode())
    with workspace_alerts.connect(wa.data_dir()) as con:
        for t in ("subscriptions", "seen", "baselines", "deliveries"):
            fill(con, t, member=wm)
    with wg._DB_LOCK:
        for day in ("2026-12-01", wg.utc_day()):
            wg._con(wa.data_dir()).execute("INSERT OR IGNORE INTO quota VALUES(?,?,3)", (wm, day))
        wg._con(wa.data_dir()).commit()
    with sb._db(write=True) as con:
        fill(con, "batches", batch_id="b" + n, owner=owner)
        fill(con, "builds", batch_id="b" + n, build_id="u" + n)
        fill(con, "slips", slip_id="p" + n, batch_id="b" + n)
        fill(con, "events", batch_id="b" + n, slip_id="p" + n)
    with ud_tails._LOCK:
        ud_tails._write({**ud_tails._read(), "p" + n: {"url": "https://example.test/" + n}})


def between():
    """What the two did to each other: likes, reports, hidden members, reports of reviews."""
    a, b = ad._member(A), ad._member(B)
    with cs._writer(cs._state()) as con:
        for me, theirs in ((a, "c2"), (b, "c1")):
            fill(con, "likes", slip=theirs, member=me)
            fill(con, "reports", slip=theirs, member=me)
            fill(con, "taken", slip=theirs, member=me, at=float(NOW))
        fill(con, "hidden", member=a, author=b)
        fill(con, "hidden", member=b, author=a)
        fill(con, "hidden", member=b, author="wm-somebody")
    con = reviews._connect()
    keys = dict(con.execute("SELECT r.user_id, k.report_id FROM reviews r JOIN review_keys k ON k.review_id=r.id"))
    ids = dict(con.execute("SELECT user_id, id FROM reviews"))
    with con:
        for me, them in ((A, B), (B, A)):
            fill(con, "review_reports", review_id=ids[them], reporter=reviews._member_tag(keys[them], me))
    con.close()


def everything(folder):
    """Every row of every store and every file, except the record of the deletion itself."""
    out = {}
    for f in sorted(folder.rglob("*")):
        if not f.is_file() or f.name.startswith("account_deleted") or f.name.endswith(("-wal", "-shm")):
            continue
        rel = f.relative_to(folder).as_posix()
        if f.suffix == ".db":
            con = sqlite3.connect(f)
            for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
                out[rel, t] = {repr(tuple(r)) for r in con.execute(f"SELECT * FROM {t}")}
            out[rel, "schema"] = {repr(r) for r in con.execute("SELECT type, name, sql FROM sqlite_master")}
            con.close()
        else:
            out[rel, "file"] = {repr(f.read_bytes())}
    return out


def changes(before, after):
    gone, new = {}, {}
    for k in set(before) | set(after):
        g, n = before.get(k, set()) - after.get(k, set()), after.get(k, set()) - before.get(k, set())
        if g:
            gone[k] = g
        if n:
            new[k] = n
    return gone, new


@pytest.fixture
def full(site):
    seed(A)
    seed(B)
    between()
    return site


def check_deleted(before, after):
    gone, new = changes(before, after)
    names = {a for a in gone}
    pics = {k for k in names if k[0].startswith("review_photos/")}
    assert pics and all(b"picture 1" in eval(next(iter(gone[k]))) for k in pics)       # A's pictures, both of them; none of B's
    want = {("workspace.db", t): 1 for t in ("receipts", "settlements", "slips", "member_state", "member_rev", "research_tickets", "data_issues")}
    want.update({("community.db", t): n for t, n in (("people", 1), ("slips", 1), ("shares", 1), ("likes", 2), ("reports", 2), ("hidden", 1), ("taken", 2))})
    want.update({("reviews.db", t): n for t, n in (("reviews", 1), ("photos", 2), ("review_keys", 1), ("review_reports", 2))})
    want.update({("workspace_alerts.db", t): 1 for t in ("subscriptions", "seen", "baselines", "deliveries")})
    want.update({("genie.db", "quota"): 1, (".cache/ud_tails.json", "file"): 1})
    want.update({(".cache/slip_studio.db", t): 1 for t in ("batches", "builds", "slips", "events")})
    log = ("reviews.db", "mod_log")
    assert {k: len(v) for k, v in gone.items() if k not in pics and k != log} == want
    # what is written instead: the reported line without its member and note, the daily limit's own two rows, the tails file without A's link
    assert {k for k in new if k != log} <= {("workspace.db", "data_issues"), ("community.db", "taken"), (".cache/ud_tails.json", "file")}
    issue = next(iter(new["workspace.db", "data_issues"]))
    assert ad._member(A) not in issue and "my note" not in issue
    assert "example.test/2" in next(iter(new[".cache/ud_tails.json", "file"])) and "example.test/1" not in next(iter(new[".cache/ud_tails.json", "file"]))


def leftovers(folder, *ids):
    """Where one of these ids still stands in a store. The two allowed places are named by the test that asks."""
    return sorted({k for k, rows in everything(folder).items() if k[1] != "schema" for r in rows if any(i in r for i in ids)})


# ---------------------------------------------------------------------------------------------- the deletion
def test_one_member_goes_and_every_row_of_the_other_stays(full):
    before = everything(full.dir)
    r = ask(full, "POST", ad.ROUTE, order(), cookie())
    assert (r.code, r.json) == (200, {"ok": True, "done": True, "next": "/?account=deleted"})
    check_deleted(before, everything(full.dir))
    sid = "whop:" + A
    assert leftovers(full.dir, wa.member_key(sid), sb._owner(sid), repr(A)) == [("community.db", "hidden"), ("community.db", "taken"), ("genie.db", "quota")]
    con = sqlite3.connect(full.dir / "community.db")
    assert con.execute("SELECT slip FROM taken WHERE member=?", (wa.member_key(sid),)).fetchall() == [("",)]        # the daily limit only
    con.close()
    # the triggers that keep these tables append-only stand again
    for path, table in ((full.dir / "workspace.db", "receipts"), (full.dir / ".cache" / "slip_studio.db", "slips")):
        con = sqlite3.connect(path)
        with pytest.raises(sqlite3.Error, match="append|immutable|delete"):
            con.execute(f"DELETE FROM {table}")
        con.close()


def test_twice_changes_nothing_more(full):
    assert ask(full, "POST", ad.ROUTE, order(), cookie()).code == 200
    once = everything(full.dir)
    job = ad._ST["jobs"][A]
    job.web_at -= 100
    ad._work(job, server)                                              # the second look, 90 seconds later
    assert job.again and job.sports == 1 and changes(once, everything(full.dir)) == ({}, {})
    job.web_at -= 2000
    ad._work(job, server)
    assert not ad._ST["jobs"]
    con = sqlite3.connect(full.dir / "account_deleted.db")
    assert con.execute("SELECT COUNT(*) FROM jobs").fetchone() == (0,)
    assert con.execute("SELECT who FROM gone").fetchall() == [(ad.code(A),)]          # a code, never the id
    con.close()
    assert A.encode() not in (full.dir / "account_deleted.db").read_bytes()
    assert ad.delete(A, server).told() and changes(once, everything(full.dir)) == ({}, {})


@pytest.mark.parametrize("stop", sorted(WEB))
def test_a_crash_in_the_middle_ends_in_the_next_process(full, monkeypatch, stop):
    class Killed(BaseException):
        pass
    before = everything(full.dir)
    real = dict(ad.STEPS)

    def dies(user):
        raise Killed
    monkeypatch.setitem(ad.STEPS, stop, dies)
    with pytest.raises(Killed):
        ad.delete(A, server)
    assert ad.refused(A, NOW - 5) and ad.refused(A, int(time.time()) + 5)              # signed out, and nobody starts anew in the middle
    forget()                                                            # the process is gone
    monkeypatch.setitem(ad.STEPS, stop, real[stop])
    assert ad._load() and set(ad._ST["jobs"]) == {A} and ad.refused(A, int(time.time()) + 5)
    ad._work(ad._ST["jobs"][A], server)
    assert ad._ST["jobs"][A].told() and not ad.refused(A, int(time.time()) + 5)
    check_deleted(before, everything(full.dir))


def test_a_store_that_fails_is_tried_again_and_the_page_says_so(full, monkeypatch):
    before, real = everything(full.dir), ad.STEPS["reviews"]

    def locked(user):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setitem(ad.STEPS, "reviews", locked)
    r = ask(full, "POST", ad.ROUTE, order(), cookie())
    assert r.json["done"] is False
    note = next(c for c in r.cookies if c.startswith("pg_deleted=")).split(";")[0]
    page = ask(full, "GET", ad.LAST, Cookie=note).text
    assert "We are still deleting your account data." in page and "Your account data is deleted." not in page
    job = ad._ST["jobs"][A]
    assert job.steps == WEB - {"reviews"} and job.next > time.time()
    monkeypatch.setitem(ad.STEPS, "reviews", real)
    ad._work(job, server)
    check_deleted(before, everything(full.dir))
    assert "Your account data is deleted." in ask(full, "GET", ad.LAST, Cookie=note).text


def test_a_member_who_comes_back_keeps_what_is_new(full):
    ask(full, "POST", ad.ROUTE, order(), cookie())
    job = ad._ST["jobs"][A]
    assert ad.refused(A, int(time.time()) + 1) is False and job.back   # signed in again; the first request opens the cookie
    seed(A)                                                             # new picks, a new review
    new = everything(full.dir)
    forget()
    ad._load()
    job = ad._ST["jobs"][A]
    assert job.back
    job.web_at -= 3000
    ad._work(job, server)
    assert not ad._ST["jobs"] and changes(new, everything(full.dir)) == ({}, {})


def test_a_member_who_comes_back_starts_empty_in_the_same_process(full, monkeypatch):
    monkeypatch.setenv("SCOUT_WORKSPACE_PREVIEW", "1")
    wm, store = ad._member(A), wa.store()
    store.submit(lambda con: con.execute("UPDATE member_state SET slip=NULL, prefs='{\"mine\":1}', views=NULL, watch=NULL, studio=NULL WHERE member=?", (wm,)))
    assert store.rev(wm) and store.state_rev(wm)                     # remembered now, and gone from memory with the rows
    was = ask(full, "GET", "/preview/workspace/api/state", held=cookie())
    ask(full, "POST", ad.ROUTE, order(), cookie())
    now = ask(full, "GET", "/preview/workspace/api/state", held=cookie(ago=-2))
    new = ask(full, "GET", "/preview/workspace/api/state", held=w._sign({"u": "user_9", "n": "m", "ok": True, "at": NOW, "chk": NOW - 10, "exp": NOW + 9000}))
    assert (was.code, now.code) == (200, 200) and not store.rev(wm) and not store.state_rev(wm)
    assert now.json != was.json and (new.code != 200 or now.json == new.json)          # as somebody who was never here


def test_a_result_written_late_goes_with_the_second_look(full):
    ask(full, "POST", ad.ROUTE, order(), cookie())
    wa.store().submit(lambda con: fill(con, "settlements", receipt_id="r1", revision=2, result="miss", supersedes=None))
    job = ad._ST["jobs"][A]
    job.web_at -= 100
    ad._work(job, server)
    con = sqlite3.connect(full.dir / "workspace.db")
    assert con.execute("SELECT receipt_id FROM settlements").fetchall() == [("r2",)]
    con.close()


def test_the_worker_finishes_open_jobs_by_itself(full, monkeypatch):
    ad.reset()
    monkeypatch.setattr(ad, "SECOND_WEB_S", 0)
    monkeypatch.setattr(ad, "SECOND_SPORTS_S", 0)
    with ad._db() as con:
        con.execute("INSERT INTO gone VALUES(?,?)", (ad.code(A), NOW))
        con.execute("INSERT INTO jobs(user, at) VALUES(?,?)", (A, NOW))
    BEGIN(server)
    end = time.time() + 30
    while ad._ST["jobs"] and time.time() < end:
        time.sleep(0.05)
    assert not ad._ST["jobs"] and leftovers(full.dir, "'r1'") == []


def test_no_store_at_all_is_nothing_to_delete(site):
    r = ask(site, "POST", ad.ROUTE, order(), cookie())
    assert r.json["done"] is True
    assert not list(site.dir.glob("reviews.db")) and not list(site.dir.glob("community.db")) and not list(site.dir.glob("workspace.db"))


# ---------------------------------------------------------------------------------------------- who is signed out
def test_signed_out_everywhere_and_nobody_else(full):
    phone, laptop, other = cookie(ago=5), cookie(ago=9000), cookie(B)
    old = w._sign({"u": A, "n": "m", "ok": True, "chk": NOW - 9, "exp": NOW + 9000})           # from before cookies said when
    assert all(w.session(c) for c in (phone, laptop, other, old))
    r = ask(full, "POST", ad.ROUTE, order(), phone)
    jar = {c.split("=")[0]: c for c in r.cookies}
    assert "Max-Age=0" in jar[w.COOKIE] and {"pg_from", "scout_design", "scout_v3", "_wuid", w.PKCE_COOKIE, reviews.NEXT_COOKIE, "pg_deleted"} <= set(jar)
    assert A not in jar["pg_deleted"] and "HttpOnly" in jar["pg_deleted"]
    forget()                                                            # and after a restart too
    assert [bool(w.session(c)) for c in (phone, laptop, old, other)] == [False, False, False, True]
    assert not ask(full, "GET", "/auth/me", held=laptop).json["signed_in"] and ask(full, "GET", "/auth/me", held=other).json["member"] is True
    for held in (phone, laptop, old):                                   # every reader of the cookie says the same
        assert not w.cookie_valid(held) and w.cookie_user(held) is None and not w.cookie_refused(held)
        assert ask(full, "GET", ad.PAGE, held=held).text == ask(full, "GET", ad.PAGE).text
    assert w.cookie_valid(other) and w.cookie_user(other) == B
    later = cookie(ago=-2)                                              # signed in again: access follows the plan at Whop, as ever
    assert w.session(later)["ok"] is True
    full.whop.paid = {B}
    w._ACCESS_CACHE.clear()
    assert not w.session(cookie(ago=-2, chk=NOW - 9000))["ok"]


def test_the_time_of_the_sign_in_survives_the_renewal(site):
    s = w.session(cookie(ago=4000, chk=NOW - 90000))
    assert w._unsign(s["renew"][0])["at"] == pytest.approx(time.time() - 4000, abs=3)


# ---------------------------------------------------------------------------------------------- what is refused
def test_refusals_change_nothing(full):
    before, good = everything(full.dir), cookie()
    for want, kw in (
            (401, {"held": None}), (401, {"held": "nonsense.x"}),
            (403, {"Origin": "https://evil.example"}), (403, {"Origin": None}), (403, {"Sec_Fetch_Site": "cross-site"}),
            (403, {"X_Load_Test": TOKEN}), (403, {"X_Load_Test": TOKEN, "X_Test_Member": "t1"})):
        r = ask(full, "POST", ad.ROUTE, order(), **{"held": good, **kw})
        assert r.code == want, (kw, r.code, r.text)
    for word in ("delete", "DELETE ", "", None, 1, ["DELETE"]):
        ad._HITS.clear()
        assert ask(full, "POST", ad.ROUTE, order(word=word), good).code == 400
    ad._HITS.clear()
    assert ask(full, "POST", ad.ROUTE, {"word": "DELETE", "member": ad._member(A), "user": B}, good).code == 400       # no id is ever read from it
    assert ask(full, "POST", ad.ROUTE, order(B), good).json == {"error": "account_changed"}
    r = ask(full, "POST", ad.ROUTE, order(), cookie(ago=3000))
    assert (r.code, r.json) == (409, {"error": "sign_in_again"})
    assert ask(full, "POST", ad.ROUTE, b"x" * 5000, good).code == 413
    assert ask(full, "POST", ad.ROUTE, order(), good, Content_Type="text/plain").code >= 400
    assert ask(full, "GET", ad.ROUTE, held=good).code == 404
    assert changes(before, everything(full.dir)) == ({}, {}) and not ad._ST["jobs"] and w.session(good)
    assert not (full.dir / "account_deleted.db").exists()


def test_six_tries_a_minute(site):
    held = cookie()
    codes = [ask(site, "POST", ad.ROUTE, order(word="no"), held).code for _ in range(8)]
    assert codes == [400] * 6 + [429] * 2


def test_a_smoke_member_deletes_nothing(full, monkeypatch):
    monkeypatch.setattr(smoke_ns, "active", lambda: True)
    assert ask(full, "POST", ad.ROUTE, order(), cookie()).code == 403


def test_the_disk_is_full_before_it_starts(full, monkeypatch):
    before = everything(full.dir)
    monkeypatch.setattr(ad, "_db", lambda: (_ for _ in ()).throw(sqlite3.OperationalError("disk is full")))
    held = cookie()
    assert ask(full, "POST", ad.ROUTE, order(), held).code == 503
    assert w.session(held) and changes(before, everything(full.dir)) == ({}, {})


# ---------------------------------------------------------------------------------------------- the pages
def test_the_pages(site):
    out = ask(site, "GET", ad.PAGE)
    assert out.code == 200 and "You are signed out." in out.text and "fresh=1&amp;next=%2F%3Faccount%3Ddelete" in out.text
    form = ask(site, "GET", ad.PAGE, held=cookie())
    assert 'id="w"' in form.text and "disabled>Delete my account data" in form.text and "Signed in with Whop · Mia" in form.text
    assert "https://whop.com/@me/settings/memberships" in form.text and "Subscriptions" in form.text and "This cannot be undone" in form.text
    assert "{{" not in form.text and "<!--[" not in form.text and A not in form.text
    assert form.headers["Cache-Control"] == "private, no-store" and "noindex" in form.headers["X-Robots-Tag"]
    again = ask(site, "GET", ad.PAGE, held=cookie(ago=3000)).text
    assert "Sign in again first" in again and 'id="w"' not in again
    assert ask(site, "GET", ad.LAST).code == 302                        # nobody reads "deleted" who deleted nothing
    assert "Mia" not in ask(site, "GET", ad.PAGE, held=cookie(n="<img src=x>")).text and "<img src=x>" not in ask(site, "GET", ad.PAGE, held=cookie(n="<img src=x>")).text


def test_a_fresh_sign_in_is_really_a_new_one(site):
    held = cookie(ago=3000)
    assert "whop.com" not in ask(site, "GET", "/auth/login?next=%2F%3Faccount%3Ddelete", held=held).headers["Location"]
    r = ask(site, "GET", "/auth/login?fresh=1&next=%2F%3Faccount%3Ddelete", held=held)
    assert r.code == 302 and "whop.com" in r.headers["Location"]
    back = next(c for c in r.cookies if c.startswith(reviews.NEXT_COOKIE + "=")).split("=", 1)[1].split(";")[0]
    assert reviews.next_from_cookie(back) == ad.PAGE


def test_the_policy_page_says_it_only_while_it_is_true(site, monkeypatch):
    on = ask(site, "GET", "/privacy").text
    assert on.count(legal.DELETE_WORDS) == 1 and not any(legal.DELETE_WORDS in ask(site, "GET", p).text for p in ("/terms", "/contact"))
    monkeypatch.setenv("SCOUT_DELETE_ACCOUNT", "0")
    off = ask(site, "GET", "/privacy").text
    assert legal.DELETE_WORDS not in off and on.replace(" " + legal.DELETE_WORDS, "") == off


def test_the_app_page_without_a_plan_has_the_link(site, monkeypatch):
    if not tour_v2.app_on():
        pytest.skip("the app page is switched off")
    site.whop.paid = {B}
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    held = cookie(ok=False)
    link = b'<a href="/?account=delete">Delete account</a>'
    on = ask(site, "GET", "/", held=held, User_Agent=APP).raw
    assert on.count(link) == 1 and link not in ask(site, "GET", "/", User_Agent=APP).raw
    monkeypatch.setenv("SCOUT_DELETE_ACCOUNT", "0")
    assert ask(site, "GET", "/", held=held, User_Agent=APP).raw == on.replace(link, b"")


# ---------------------------------------------------------------------------------------------- the switch
def test_switched_off_nothing_is_there(full, monkeypatch):
    held, plain = cookie(), w._sign({"u": A, "n": "m", "ok": True, "chk": NOW - 9, "exp": NOW + 9000})
    monkeypatch.setenv("SCOUT_DELETE_ACCOUNT", "0")
    before = everything(full.dir)
    for path in ("/web/account/delete.html", "/account/delete.html", "/account/delete", "/v3/account-delete.js", "/v3/account-delete.css"):
        assert b"account-delete" not in ask(full, "GET", path, held=held).raw and b"Delete my account data" not in ask(full, "GET", path, held=held).raw, path
    unknown, off = (ask(full, "POST", p, order(), held) for p in ("/api/account/unknown", ad.ROUTE))
    drop = ("Date",)
    assert (off.code, off.raw) == (unknown.code, unknown.raw)
    assert [h for h in off.headers.items() if h[0] not in drop] == [h for h in unknown.headers.items() if h[0] not in drop]
    for q in ("?account=delete", "?account=deleted"):
        assert ask(full, "GET", "/" + q, held=held).raw == ask(full, "GET", "/?other=delete", held=held).raw
    assert w.signed_in_now() == {} and w.session(plain)
    assert "whop.com" not in ask(full, "GET", "/auth/login?fresh=1", held=held).headers["Location"]
    off = {name: ui_v3.bundle(name) for name in ("member.js", "member.css")}
    monkeypatch.delenv("SCOUT_DELETE_ACCOUNT")
    for name, body in off.items():                                      # the earlier bytes, and one more part while it is on
        part = (ui_v3.V3 / ("account-delete" + name[6:])).read_bytes()
        assert part not in body and b"account-delete" not in body and part in ui_v3.bundle(name) and len(ui_v3.bundle(name)) > len(body) + len(part)
    assert changes(before, everything(full.dir)) == ({}, {}) and not (full.dir / "account_deleted.db").exists()


def test_one_switch_with_one_meaning_everywhere(monkeypatch):
    """Four places read it: the sign-in, the page's bundle, the sports service's route and its refusals (its route table: sports/tests)."""
    from sports import member_delete
    for value, want in ((None, True), ("", True), ("1", True), ("on", True), ("0", False), (" 0 ", False), ("off", False), ("no", False), ("False", False)):
        monkeypatch.delenv("SCOUT_DELETE_ACCOUNT", raising=False)
        if value is not None:
            monkeypatch.setenv("SCOUT_DELETE_ACCOUNT", value)
        assert [w.delete_on(), ui_v3.delete_on(), ad.on(), member_delete.on()] == [want] * 4, value
    for process in scout_flags.PROCESSES:                               # and the owner's list of switches shows it on both services
        env = {}
        scout_flags.apply(process, env)
        assert env["SCOUT_DELETE_ACCOUNT"] == "1" and "SCOUT_DELETE_ACCOUNT" in scout_flags.names(process)


def test_switched_off_half_way_it_goes_on_when_it_is_back(full, monkeypatch):
    before, real = everything(full.dir), ad.STEPS["reviews"]
    monkeypatch.setitem(ad.STEPS, "reviews", lambda user: (_ for _ in ()).throw(sqlite3.OperationalError("database is locked")))
    assert ask(full, "POST", ad.ROUTE, order(), cookie()).json["done"] is False
    monkeypatch.setitem(ad.STEPS, "reviews", real)
    monkeypatch.setenv("SCOUT_DELETE_ACCOUNT", "0")
    forget()                                                            # the restart that brings the new value
    half = everything(full.dir)
    BEGIN(server)
    assert ad._ST["worker"] is None and changes(half, everything(full.dir)) == ({}, {})
    monkeypatch.delenv("SCOUT_DELETE_ACCOUNT")
    forget()
    assert ad._load() and not w.session(cookie(ago=900))
    ad._work(ad._ST["jobs"][A], server)
    assert ad._ST["jobs"][A].told()
    check_deleted(before, everything(full.dir))


# ---------------------------------------------------------------------------------------------- the sports service, seen from here
@pytest.fixture
def sports(full, monkeypatch):
    calls = []
    monkeypatch.setenv("SPORTS_API", "1")
    monkeypatch.setenv("SPORTS_UI", "1")
    monkeypatch.setenv("SPORTS_UPSTREAM", "https://sports.example.test")
    monkeypatch.setenv("SPORTS_TOKEN_SECRET", "s" * 40)
    it = type("Sports", (), {"calls": calls, "answer": {"done": True}, "ready": {"ready": True}, "asked": []})

    def post(url, token, body):
        if body == {"ask": True}:
            it.asked.append(url)
            if isinstance(it.ready, Exception):
                raise it.ready
            return it.ready
        calls.append((url, token, body))
        if isinstance(it.answer, Exception):
            raise it.answer
        return it.answer
    monkeypatch.setattr(ad, "_post", post)
    return it


def test_the_sports_service_is_told_who_by_a_token_alone(full, sports):
    r = ask(full, "POST", ad.ROUTE, order(), cookie())
    assert r.json["done"] is True
    (url, token, body), = sports.calls
    assert token.startswith("st1.") and set(body) == {"at", "until", "late"} and body["late"] is False and A not in repr(sports.calls)
    job = ad._ST["jobs"][A]
    job.web_at -= 2000
    ad._work(job, server)
    assert [c[2]["late"] for c in sports.calls] == [False, True] and not ad._ST["jobs"]


def test_the_proxy_upstream_has_no_scheme(full, sports, monkeypatch):
    monkeypatch.setenv("SPORTS_UPSTREAM", "sports-private:10000")
    ask(full, "POST", ad.ROUTE, order(), cookie())
    assert sports.calls[0][0] == "http://sports-private:10000"


@pytest.mark.parametrize("answer", [{"done": False}, OSError("no route"), ad.urllib.error.HTTPError("u", 404, "not found", email.message.Message(), io.BytesIO())])
def test_while_the_sports_service_is_not_done_nobody_says_deleted(full, sports, answer):
    sports.answer = answer
    r = ask(full, "POST", ad.ROUTE, order(), cookie())
    assert r.json["done"] is False
    note = next(c for c in r.cookies if c.startswith("pg_deleted=")).split(";")[0]
    assert "We are still deleting" in ask(full, "GET", ad.LAST, Cookie=note).text
    job = ad._ST["jobs"][A]
    assert job.web_done() and not ad.refused(A, int(time.time()) + 1)   # the web part is done: signing in again is possible
    sports.answer = {"done": True}
    ad._work(job, server)
    assert job.told() and sports.calls[-1][2]["until"] == job.back      # and nothing newer than the return is named
    assert "Your account data is deleted." in ask(full, "GET", ad.LAST, Cookie=note).text


NOT_FOUND = lambda code=404: ad.urllib.error.HTTPError("u", code, "x", email.message.Message(), io.BytesIO())      # noqa: E731


@pytest.mark.parametrize("ready", [NOT_FOUND(), NOT_FOUND(503), OSError("refused"), TimeoutError("slow"), ValueError("no json"), {}, {"done": True}, {"ready": 1}, []],
                         ids=["older version", "busy", "restarting", "slow", "a gateway's page", "empty", "another answer", "not a yes", "a list"])
def test_while_the_sports_service_is_not_ready_nothing_is_deleted(full, sports, ready):
    sports.ready = ready
    before, held = everything(full.dir), cookie()
    r = ask(full, "POST", ad.ROUTE, order(), held)
    assert (r.code, r.json) == (503, {"error": "in_a_minute"}) and not r.cookies and len(sports.asked) == 1 and not sports.calls
    assert changes(before, everything(full.dir)) == ({}, {}) and not (full.dir / "account_deleted.db").exists() and not ad._ST["jobs"]
    assert w.session(held) and 'id="w"' in ask(full, "GET", ad.PAGE, held=held).text               # still signed in, on the same screen
    sports.ready = {"ready": True}                                      # a minute later
    assert ask(full, "POST", ad.ROUTE, order(), held).json == {"ok": True, "done": True, "next": ad.LAST}
    check_deleted(before, everything(full.dir))
