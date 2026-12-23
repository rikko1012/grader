"""ra-1210: the member review request (review_ask.py, /api/upgrade/review-ask, /upgrade/review-ask.js) over real HTTP with
server.Handler and a temporary data dir. Won / lost / pending / reopened / scratch slips, a member who already wrote a review, the
30-day quiet period after "Not now", once per settled slip, the switches (off = main's member pages and the unknown-route answers; /reviews#write stays), the
same-origin + paid-member write, a cache hit that touches no database, server-owned prefs surviving a page's own save, and the
/reviews#write sign-in round trip. No network, no production data."""
import http.client
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer

import pytest

import review_ask
import reviews
import server
import whop_auth
import workspace_api
import workspace_store

API = "/api/upgrade/review-ask"
NAMES = {"free_x": "Free Person"}


@pytest.fixture
def srv(monkeypatch, tmp_path):
    for k in ("REQUIRE_WHOP", "RENDER", "RAILWAY_ENVIRONMENT", "RAILWAY_ENVIRONMENT_NAME", "REVIEWS_PAGE", "REVIEWS_WRITE", "REVIEWS_PHOTOS",
              "SCOUT_UPGRADE", "SCOUT_POTD", "SCOUT_UI_V3", "SPORTS_UI"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SCOUT_REVIEW_ASK", "1")
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(whop_auth, "enabled", lambda: True)
    monkeypatch.setattr(whop_auth, "session", lambda v: {"user": v[5:], "name": NAMES.get(v[5:], "Sam Kim"), "ok": not v[5:].startswith("free")}
                        if v and v.startswith("good-") else None)
    monkeypatch.setattr(whop_auth, "cookie_valid", lambda v: bool(v and v.startswith("good-")))
    for name, val in (("_RESULTS", {}), ("_INFLIGHT", {}), ("_ENC_LOCKS", {}), ("_RES_BYTES", [0, 0.0])):
        monkeypatch.setattr(server, name, val)
    monkeypatch.setattr(reviews, "_RATE", {})
    workspace_api.reset()
    review_ask.reset()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    yield {"port": port, "base": f"http://127.0.0.1:{port}", "dir": tmp_path}
    httpd.shutdown()
    httpd.server_close()
    workspace_api.reset()
    review_ask.reset()


def req(s, method, path, body=None, user="u1", origin=True):
    c = http.client.HTTPConnection("127.0.0.1", s["port"], timeout=20)
    h = {}
    if origin:
        h["Origin"] = s["base"]
    if user:
        h["Cookie"] = f"{whop_auth.COOKIE}=good-{user}"
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    raw = r.read()
    c.close()
    try:
        doc = json.loads(raw)
    except ValueError:
        doc = None
    return r.status, doc, raw


def ask(s, user="u1"):
    st, doc, _ = req(s, "GET", API, user=user)
    assert st == 200, (st, doc)
    return doc


def act(s, action, slip_id=None, user="u1"):
    return req(s, "POST", API, {"action": action, "slip_id": slip_id}, user=user)


def member(user):
    return workspace_api.member_key("whop:" + user)


def iso(dt):
    return dt.isoformat(timespec="seconds")


def seed(user, slip_id, results, scratch=0, settled=None, tracked=None):
    """One tracked slip of len(results) CS2 legs straight into the store, as Track and the settler write them: result None = that leg
    has no settlement yet; a list of results = that leg's revisions in order (the last one counts)."""
    st = workspace_api.store()
    m = member(user)
    now = datetime.now(timezone.utc)
    tracked = tracked or now - timedelta(hours=6)
    settled = settled or now - timedelta(hours=1)

    def op(con):
        con.execute("INSERT INTO slips(slip_id, member, tracked_at, platform, entry_type, sports, legs, rules_version, checks, scratch) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)", (slip_id, m, iso(tracked), "prizepicks", "power", '["cs2"]', len(results), "r1", "null", scratch))
        for i, res in enumerate(results):
            rid = f"{slip_id}-r{i}"
            con.execute("INSERT INTO receipts(receipt_id, member, slip_id, leg_no, tracked_at, sport, platform, row_id, offer_rev, side, line, "
                        "line_type, pick_id, forecast_id, match_slug, match_id, match_key, nick, prop, scope, start_utc, model_version, scratch, payload, settle_key) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (rid, m, slip_id, i, iso(tracked), "cs2", "prizepicks", f"pp:{slip_id}{i}", "rev1", "over", 38.5, "standard", 1000 + i, f"f{i}",
                         f"match-{slip_id}", None, f"hltv-{slip_id}", f"nick{i}", "kills", "12", None, "perf", scratch, "{}", None))
            for rev, r in enumerate(res if isinstance(res, list) else [res] if res else [], start=1):
                con.execute("INSERT INTO settlements(receipt_id, revision, result, actual, recorded_at) VALUES(?,?,?,?,?)",
                            (rid, rev, r, 40.0, iso(settled)))
        st._bump(con, m)
    st.submit(op)


# ---------------------------------------------------------------- the rule itself (pure)
def test_classify():
    assert review_ask.classify(2, ["hit", "hit"]) == "won"
    assert review_ask.classify(3, ["hit", "push", "void"]) == "won"            # push / void legs allowed
    assert review_ask.classify(2, ["hit", "miss"]) == "settled"
    assert review_ask.classify(2, ["push", "void"]) == "settled"               # nothing won, nothing lost: settled, not won
    assert review_ask.classify(2, ["hit", None]) is None                        # a leg still pending
    assert review_ask.classify(2, ["hit", "reopened"]) is None                  # reopened = pending again
    assert review_ask.classify(3, ["hit", "hit"]) is None                       # a leg missing from the receipts
    assert review_ask.classify(0, []) is None


def test_decide_once_per_slip_and_quiet_days():
    now = time.time()
    slips = [{"slip_id": "a", "kind": "won", "settled_at": now - 100}, {"slip_id": "b", "kind": "settled", "settled_at": now - 50}]
    assert review_ask.decide(slips, None, now)[0] == {"ask": True, "kind": "won", "slip_id": "a", "href": "/reviews#write"}   # the win leads
    assert review_ask.decide(slips[1:], None, now)[0] == {"ask": False}                              # winners only: a lost slip never asks
    ra = review_ask.updated(None, "shown", "a", now)
    assert review_ask.decide(slips, ra, now)[0] == {"ask": False}               # both settled before the ask: no second ask
    assert review_ask.decide(slips + [{"slip_id": "x", "kind": "settled", "settled_at": now + 10}], ra, now + 20)[0] == {"ask": False}
    later = slips + [{"slip_id": "c", "kind": "won", "settled_at": now + 10}]
    assert review_ask.decide(later, ra, now + 20)[0]["slip_id"] == "c"          # a new won slip asks again
    ra = review_ask.updated(ra, "dismiss", "c", now)
    late = later + [{"slip_id": "d", "kind": "won", "settled_at": now + 99}]
    ans, exp = review_ask.decide(late, ra, now + 100)
    assert ans == {"ask": False} and exp <= now + 100 + review_ask.CACHE_TTL
    assert review_ask.decide(late, ra, now + 31 * 86400)[0]["slip_id"] == "d"   # 30 quiet days, then a new win asks
    assert len(review_ask.updated({"asked": [str(i) for i in range(40)]}, "shown", "z", now)["asked"]) == review_ask.ASKED_KEEP


# ---------------------------------------------------------------- over HTTP
def test_won_slip_asks_then_shown_never_again(srv):
    assert ask(srv) == {"ask": False}                                           # no slip yet
    seed("u1", "slipwon", ["hit", "push", "hit"])
    doc = ask(srv)
    assert doc == {"ask": True, "kind": "won", "slip_id": "slipwon", "href": "/reviews#write"}
    st, out, _ = act(srv, "shown", "slipwon")
    assert st == 200 and out == {"ok": True}
    assert ask(srv) == {"ask": False}                                           # at most once per settled slip
    assert ask(srv, user="u2") == {"ask": False}                                # another member's slips are never read as yours


def test_winners_only_a_lost_or_all_push_slip_never_asks(srv):
    seed("u1", "sliplost", ["hit", "miss"])
    seed("u1", "slippush", ["push", "void"])
    assert ask(srv) == {"ask": False}                                           # owner 2026-12-10: winners only
    seed("u1", "slipwon", ["hit", "hit"], settled=datetime.now(timezone.utc) + timedelta(seconds=30))
    assert ask(srv) == {"ask": True, "kind": "won", "slip_id": "slipwon", "href": "/reviews#write"}


def test_pending_reopened_and_scratch_never_ask(srv):
    seed("u1", "pend", ["hit", None])
    seed("u1", "reop", [["hit"], ["hit", "reopened"]])
    seed("u1", "scr", ["hit", "hit"], scratch=1)
    assert ask(srv) == {"ask": False}


def test_member_with_a_review_is_never_asked(srv):
    seed("u1", "slipwon", ["hit", "hit"])
    assert ask(srv)["ask"] is True
    reviews.upsert("u1", "Sam Kim", {"stars": 2, "body": "Two stars from me, honestly.", "title": ""})
    assert ask(srv) == {"ask": False}                                           # the review write moves reviews.GEN: no stale ask
    con = reviews._connect()
    with con:
        con.execute("UPDATE reviews SET hidden = 1, hidden_reason = 'spam' WHERE user_id = 'u1'")
    con.close()
    reviews._bump()
    assert ask(srv) == {"ask": False}                                           # a hidden review still counts as written


def test_not_now_holds_30_days_on_every_device(srv):
    seed("u1", "s1", ["hit", "hit"])
    assert ask(srv)["slip_id"] == "s1"
    act(srv, "shown", "s1")
    st, out, _ = act(srv, "dismiss", "s1")
    assert st == 200
    seed("u1", "s2", ["hit", "hit"], settled=datetime.now(timezone.utc) + timedelta(seconds=30))
    assert ask(srv) == {"ask": False}                                           # inside the quiet period: even a new win waits
    ra = workspace_api.store().get_state(member("u1"))["prefs"]["reviewAsk"]
    assert ra["dismissed_at"] and "s1" in ra["asked"]                           # kept server-side (every device reads it)
    old = iso(datetime.now(timezone.utc) - timedelta(days=31))
    workspace_api.store().merge_pref(member("u1"), "reviewAsk", lambda r: dict(r, dismissed_at=old))
    assert ask(srv)["slip_id"] == "s2"                                          # 30 days later the newer win asks once


def test_leave_a_review_press_counts_as_shown_not_as_not_now(srv):
    seed("u1", "s1", ["hit", "hit"])
    act(srv, "shown", "s1")
    assert act(srv, "open", "s1")[0] == 200
    assert ask(srv) == {"ask": False}                                           # that slip never asks again
    assert "dismissed_at" not in workspace_api.store().get_state(member("u1"))["prefs"]["reviewAsk"]
    seed("u1", "s3", ["hit", "miss"], settled=datetime.now(timezone.utc) + timedelta(seconds=20))
    assert ask(srv) == {"ask": False}                                           # a lost slip never asks
    seed("u1", "s2", ["hit", "hit"], settled=datetime.now(timezone.utc) + timedelta(seconds=30))
    assert ask(srv)["slip_id"] == "s2"                                          # no quiet period: the next won slip asks once


def test_writes_need_same_origin_paid_member_and_a_known_action(srv):
    seed("u1", "s1", ["hit", "hit"])
    assert req(srv, "POST", API, {"action": "dismiss"}, origin=False)[0] == 403             # no Origin / Referer: refused
    assert req(srv, "POST", API, {"action": "dismiss"}, user=None)[0] in (401, 403, 404)   # signed out: never written
    assert req(srv, "POST", API, {"action": "dismiss"}, user="free_x")[0] in (401, 403, 404)   # signed in, not paid
    assert req(srv, "POST", API, {"action": "delete"})[0] == 400
    assert req(srv, "POST", API, {"action": "shown", "slip_id": "../../x"})[0] == 400
    assert req(srv, "POST", API, b"x" * 2000)[0] == 413
    assert ask(srv)["ask"] is True                                              # nothing refused was saved
    for user in ("free_x", None):                                               # not paid / signed out: never asked
        st, doc, _ = req(srv, "GET", API, user=user)
        assert not (doc or {}).get("ask"), (user, st, doc)
    assert review_ask.answer(type("H", (), {"allowed": lambda self: True, "member": lambda self: None})(),
                             workspace_api.store, member("u1"), False) == {"ask": False}    # a load test / local run: no member to ask


def test_cache_hit_reads_no_database(srv, monkeypatch):
    seed("u1", "s1", ["hit", "hit"])
    first = ask(srv)
    assert first["ask"] is True and review_ask.STATS["cold"] == 1

    def boom(*a, **k):
        raise AssertionError("database read on a cache hit")
    monkeypatch.setattr(review_ask, "read_member", boom)
    monkeypatch.setattr(reviews, "_connect", boom)
    st = workspace_api.store()
    monkeypatch.setattr(st, "reader", boom)
    for _ in range(5):
        assert ask(srv) == first
    assert review_ask.STATS["hits"] == 5 and review_ask.STATS["errors"] == 0


def test_another_members_review_keeps_this_members_cached_answer(srv, monkeypatch):
    """A review by member B re-reads the reviewer ids once (in memory for every member) but never clears member A's cached answer:
    A's next GET is a cache hit with no slips read. Only B, the author, stops being asked."""
    seed("u1", "s1", ["hit", "hit"])
    seed("u9", "s9", ["hit", "push"])
    first = ask(srv)
    assert first["ask"] is True and ask(srv, "u9")["ask"] is True
    cold, hits = review_ask.STATS["cold"], review_ask.STATS["hits"]
    reviews.upsert("u9", "Sam Kim", {"stars": 4, "body": "Four stars from me, good tool.", "title": ""})

    def boom(*a, **k):
        raise AssertionError("slips read for a member whose answer was cached")
    monkeypatch.setattr(review_ask, "read_member", boom)
    assert ask(srv) == first
    assert review_ask.STATS["cold"] == cold and review_ask.STATS["hits"] == hits + 1 and review_ask.STATS["errors"] == 0
    assert ask(srv, "u9") == {"ask": False}                                    # the author: in memory, no slips read either
    assert review_ask.STATS["cold"] == cold and review_ask.STATS["errors"] == 0


def test_an_older_win_behind_many_pending_slips_still_asks(srv):
    """Pending slips share the newest-slips window: an older won slip behind 20 newer pending ones is still read (SLIPS_SCAN)."""
    now = datetime.now(timezone.utc)
    seed("u1", "oldwin", ["hit", "hit"], tracked=now - timedelta(days=3), settled=now - timedelta(days=2))
    for i in range(20):
        seed("u1", f"p{i:02d}", ["hit", None], tracked=now - timedelta(hours=20 - i))
    got = ask(srv)
    assert got["ask"] is True and got["kind"] == "won" and got["slip_id"] == "oldwin", got


def test_a_win_from_months_ago_behind_hundreds_of_newer_lost_slips_still_asks(srv):
    """Owner 2026-12-10 "make sure it's previous won slips also": a member's whole slip history is read, so an old win behind
    300 newer lost / pending slips asks, and a cold read of that history stays fast."""
    now = datetime.now(timezone.utc)
    seed("u1", "oldwin", ["hit", "push"], tracked=now - timedelta(days=90), settled=now - timedelta(days=89))
    for i in range(300):
        seed("u1", f"l{i:03d}", ["hit", "miss"] if i % 2 else ["hit", None], tracked=now - timedelta(days=80) + timedelta(minutes=i))
    t = time.time()
    got = ask(srv)
    assert time.time() - t < 2.0
    assert got["ask"] is True and got["kind"] == "won" and got["slip_id"] == "oldwin", got


def test_any_failure_answers_no_ask_and_is_not_cached(srv, monkeypatch):
    seed("u1", "s1", ["hit", "hit"])

    def busy(*a, **k):
        raise workspace_store.Busy("no read slot")
    real = review_ask.read_member
    monkeypatch.setattr(review_ask, "read_member", busy)
    assert ask(srv) == {"ask": False}
    monkeypatch.setattr(review_ask, "read_member", real)
    assert ask(srv)["ask"] is True                                              # the failure was never cached


def test_page_prefs_save_keeps_the_server_owned_key(srv):
    m = member("u1")
    st = workspace_api.store()
    st.put_state(m, 0, {"prefs": {"researchHub": {"sort": 1}}})
    st.merge_pref(m, "reviewAsk", lambda r: {"asked": ["s1"], "asked_at": "2026-12-10T00:00:00+00:00"})
    doc = st.get_state(m)
    assert doc["prefs"] == {"researchHub": {"sort": 1}, "reviewAsk": {"asked": ["s1"], "asked_at": "2026-12-10T00:00:00+00:00"}}
    # web/workspace.js sends prefs rebuilt from scratch; the hub spreads the stored prefs: both keep the server's value
    assert st.put_state(m, doc["rev"], {"prefs": {"chip": "all"}})["ok"]
    doc = st.get_state(m)
    assert doc["prefs"] == {"chip": "all", "reviewAsk": {"asked": ["s1"], "asked_at": "2026-12-10T00:00:00+00:00"}}
    assert st.put_state(m, doc["rev"], {"prefs": {"chip": "x", "reviewAsk": {"asked": []}}})["ok"]
    assert st.get_state(m)["prefs"]["reviewAsk"]["asked"] == ["s1"]             # a page cannot rewrite it
    m2 = member("u2")
    assert st.put_state(m2, 0, {"prefs": {"a": 1, "reviewAsk": {"x": 1}}})["ok"]
    assert st.get_state(m2)["prefs"] == {"a": 1}                                # never invented by a page


def test_a_member_save_after_the_card_gets_a_merge_not_a_loss(srv):
    """The card's write moves the state revision: a page holding the old revision gets 409 with the current copy (slip intact)."""
    m = member("u1")
    st = workspace_api.store()
    r = st.put_state(m, 0, {"slip": {"legs": [{"id": "x"}], "types": {}}})
    st.merge_pref(m, "reviewAsk", lambda ra: review_ask.updated(ra, "shown", "s1", time.time()))
    stale = st.put_state(m, r["rev"], {"slip": {"legs": [], "types": {}}})
    assert stale["ok"] is False and stale["state"]["slip"] == {"legs": [{"id": "x"}], "types": {}}


def test_cold_read_is_bounded_and_indexed(srv):
    """The one slips query: the member's newest slips by slips_member (LIMIT SLIPS_SCAN), their legs by receipts_slip, each leg's
    latest settlement by the primary key. Nothing scans a table (the only SCAN is the <= SLIPS_SCAN-row subquery itself)."""
    for i in range(review_ask.SLIPS_SCAN + 5):
        seed("u1", f"s{i:02d}", ["hit", "hit"])
    st = workspace_api.store()
    with st.reader() as con:
        plan = [r[3] for r in con.execute("EXPLAIN QUERY PLAN " + review_ask.SLIPS_SQL, (member("u1"), review_ask.SLIPS_SCAN, member("u1")))]
    text = " | ".join(plan)
    assert "SEARCH slips USING INDEX slips_member" in text, text
    assert "SEARCH r USING INDEX receipts_slip" in text, text
    assert "SEARCH x USING INDEX sqlite_autoindex_settlements_1" in text, text
    assert [p for p in plan if p.startswith("SCAN")] == ["SCAN s"], text
    slips, _ = review_ask.read_member(st, member("u1"))
    assert len(slips) == review_ask.SLIPS_SCAN                                  # bounded: the newest SLIPS_SCAN only


# ---------------------------------------------------------------- switches
def test_switch_off_member_pages_are_mains_bytes_and_unknown_routes(srv, monkeypatch):
    seed("u1", "s1", ["hit", "hit"])
    monkeypatch.setenv("SCOUT_ASSET_VERSIONS", "0")       # speed-1222 names the scripts by hash (tests/test_asset_versions_1222.py)
    on_page = req(srv, "GET", "/")[2]
    assert on_page.count(b'<script src="/upgrade/review-ask.js" defer></script>') == 1
    assert req(srv, "GET", "/upgrade/review-ask.js")[0] == 200
    monkeypatch.setenv("SCOUT_REVIEW_ASK", "0")
    server._RESULTS.clear()
    off_page = req(srv, "GET", "/")[2]
    assert b"review-ask" not in off_page
    assert off_page == on_page.replace(b'<script src="/upgrade/review-ask.js" defer></script>', b"")
    body = b"<html><body>x</body></html>"
    assert server.review_ask_page(("k",), body) == (("k",), body) and server.review_ask_page(("k",), body)[1] is body
    unknown_get = req(srv, "GET", "/api/upgrade/no-such-route")
    unknown_post = req(srv, "POST", "/api/upgrade/no-such-route", {"action": "dismiss"})
    assert req(srv, "GET", API)[:2] == unknown_get[:2]                          # 404, the unknown-route answer
    assert req(srv, "POST", API, {"action": "dismiss"})[:2] == unknown_post[:2]
    assert req(srv, "GET", "/upgrade/review-ask.js")[0] == req(srv, "GET", "/upgrade/no-such.js")[0]
    assert "reviewAsk" not in (workspace_api.store().get_state(member("u1"))["prefs"] or {})


def test_reviews_write_link_does_not_follow_the_switch(srv, monkeypatch):
    """/reviews and /reviews.js are the same bytes with the card on or off: a /reviews#write link the owner posted keeps opening the
    form after a card rollback (the browser test checks /reviews without #write keeps main's sign-in link)."""
    on = {p: req(srv, "GET", p, user=None) for p in ("/reviews", "/reviews.js")}
    monkeypatch.setenv("SCOUT_REVIEW_ASK", "0")
    server._RESULTS.clear()
    for p, (st, _, raw) in on.items():
        assert st == 200, p
        off = req(srv, "GET", p, user=None)
        assert off[0] == 200 and off[2] == raw, p
    assert b'location.hash === "#write"' in on["/reviews.js"][2]


def test_default_on_in_the_running_server():
    env = {}
    server.apply_default_flags(env)
    assert env["SCOUT_REVIEW_ASK"] == "1" and "SCOUT_REVIEW_ASK_ALL" not in env
    env = {"SCOUT_REVIEW_ASK": "0"}
    server.apply_default_flags(env)
    assert env["SCOUT_REVIEW_ASK"] == "0"


# ---------------------------------------------------------------- the direct link and the card's words
def test_reviews_write_link_survives_sign_in():
    target = reviews.safe_next("/reviews#write")
    assert target == "/reviews#write"
    assert reviews.next_from_cookie(reviews.next_cookie_value(target)) == "/reviews#write"


def test_card_words_follow_the_member_page_rules():
    import re
    from pathlib import Path
    js = (Path(server.__file__).parent / "web" / "upgrade-review-ask.js").read_text(encoding="utf-8")
    assert "How is Prop Grader" not in js                                       # winners only: no other card
    for want in ("Your slip won", "Leave a review", "Not now",
                 "Tell other members what you think of Prop Grader. Every review is posted, good or bad.", "/reviews#write"):
        assert want in js, want
    member_text = " ".join(re.findall(r"'([^']*)'", js))
    for banned in ("hit rate", "unconfirmed", "beta", "coming soon", "free", "reward", "discount", "gift", "credit", "entry"):
        assert banned not in member_text.lower(), banned
