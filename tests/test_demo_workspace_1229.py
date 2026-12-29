"""Offline demo boundaries. Real workspace routes and stores, synthetic authenticated sessions."""
import io
import sqlite3
from types import SimpleNamespace

import pytest

import community_slips
import notify
import server
import whop_auth
import workspace_alerts
import workspace_api as api
import workspace_genie
from tests.test_community_slips_1223 import PAIR, feed as public_feed, fx, ids, legs, say, share  # noqa: F401
from tests.test_workspace_api import API, call, env, get, pair, post, track  # noqa: F401
from tests.test_workspace_all_sports import env as sports_env  # noqa: F401


DEMO = "demo_" + "a" * 32
SECOND = "demo_" + "b" * 32
SESSION = dict(user=DEMO, name="Prop Grader Demo", reviewer=True, ok=True, billing_provider="demo")


def feed(site, user="u1", q=""):
    if user in (DEMO, SECOND):
        q += ("&" if q else "?") + "demo=private"
    return public_feed(site, user=user, q=q)


@pytest.fixture
def site(fx, monkeypatch):
    ordinary = whop_auth.session

    def session(cookie):
        if cookie in ("good-" + DEMO, "good-" + SECOND):
            return dict(SESSION, user=cookie[5:])
        return ordinary(cookie)

    monkeypatch.setattr(whop_auth, "session", session)
    for k in ("SCOUT_GENIE", "SCOUT_NOTIFY", "SCOUT_REVIEW_ASK", "SCOUT_PARITY_REPORT", "SCOUT_WB_ONETIME",
              "SCOUT_RESEARCH_1220", "SCOUT_UPGRADE", "SCOUT_WB_POLISH"):
        monkeypatch.setenv(k, "1")
    monkeypatch.setenv("SCOUT_GENIE_AI", "0")
    workspace_genie.reset()
    yield fx
    workspace_genie.reset()


def test_private_profile_has_no_outbound_contact_or_owner_tools(site, monkeypatch):
    assert not get(site, "me", user="u1")[1]["features"].get("community_demo")

    def forbidden(*_a, **_kw):
        pytest.fail("Demo attempted notification enrollment")

    monkeypatch.setattr(notify, "features", forbidden)
    monkeypatch.setattr(notify, "opened", forbidden)
    monkeypatch.setattr(workspace_alerts, "configured", forbidden)
    for prefix in (API, server.UPGRADE_API):
        status, me = call(site, "GET", prefix + "me", user=DEMO)
        assert status == 200 and me["name"] == SESSION["name"]
        assert me["member"] == api.member_key("whop:" + DEMO)
        assert not me["scratch"] and not me["owner"] and me["sports"]["cs2"]
        f = me["features"]
        assert f["genie"] and f["demo_member"] and f["community_read_only"] and f["community_slips"]
        assert f["community_demo"]
        assert not f["background_alerts"] and not f.get("reviews") and "notify" not in f
        assert not f.get("parity", {}).get("report")
        assert call(site, "GET", prefix + "review-ask", user=DEMO) == (200, {"ask": False})


def test_no_owner_views_even_if_misconfigured(site, monkeypatch):
    monkeypatch.setattr(server.Handler, "_sports_owner", lambda _h: True)
    assert get(site, "me", user=DEMO)[1]["owner"] is False
    assert get(site, "me", user="u1")[1]["owner"] is True
    assert get(site, "diagnostics", user=DEMO)[0] == 404
    assert get(site, "grade-review", user=DEMO)[0] == 404
    assert not feed(site, user=DEMO).get("owner")


def test_sportsbook_card_tracking_keeps_separate_private_receipts(sports_env, monkeypatch):
    from tests.test_card_books_1222 import towns
    from tests.test_workspace_all_sports import call as request, idem, mine

    ordinary = whop_auth.session
    monkeypatch.setattr(whop_auth, "session", lambda v: dict(SESSION) if v == "good-" + DEMO else ordinary(v))
    _, prop, _ = towns(sports_env)
    body = {"sport": "nba", "prop": prop, "book": "fanduel", "side": "under", "line": 20.5, "idem": idem()}
    st, answer = request(sports_env, "POST", "card-track", body, user=DEMO)
    assert st == 200 and answer["ok"]
    assert len(mine(sports_env, user=DEMO)["receipts"]) == 1 and not mine(sports_env, user="u1")["receipts"]
    with api.store().reader() as db:
        for table in ("receipts", "slips"):
            row = db.execute("SELECT member,scratch FROM " + table).fetchone()
            assert tuple(row) == (api.member_key("whop:" + DEMO), 1)


def test_saved_state_picks_and_slips_are_private_and_do_not_count_as_public(site, tmp_path):
    me = get(site, "me", user=DEMO)[1]["member"]
    expected = {"X-Upgrade-Member": me}
    patch = {"rev": 0, "prefs": {"side": "over"}, "slip": {"draft": "one"}, "watch": ["player"],
             "studio": {"version": 1, "slips": [{"legs": [{}, {}]}]}}
    assert post(site, "state", patch, user=DEMO, headers=expected) == (200, {"rev": 1})
    saved = get(site, "state", user=DEMO, headers=expected)[1]
    for k in ("prefs", "slip", "watch", "studio"):
        assert saved[k] == patch[k]
    legs = pair(site)
    status, got = track(site, legs, user=DEMO, i="demo-track-1")
    assert status == 200 and got["ok"] and len(got["receipts"]) == 2
    assert track(site, legs, user=DEMO, i="demo-track-1")[1]["slip_id"] == got["slip_id"]
    for user in ("u1", SECOND):
        assert get(site, "state", user=user)[1]["rev"] == 0
        assert get(site, "mine", user=user)[1]["receipts"] == []
        assert post(site, "state", patch, user=user, headers=expected)[0] == 409
        assert get(site, "mine", user=user, headers=expected)[0] == 409
        assert track(site, legs, user=user)[0] == 200
    mine = get(site, "mine", user=DEMO)[1]
    assert mine["member"] == me and len(mine["receipts"]) == 2
    assert [s["slip_id"] for s in mine["slips"]] == [got["slip_id"]]
    with sqlite3.connect(tmp_path / "workspace.db") as db:
        for table in ("receipts", "slips"):
            rows = db.execute("SELECT DISTINCT member,scratch FROM " + table).fetchall()
            assert dict(rows) == {me: 1, api.member_key("whop:" + SECOND): 1, api.member_key("whop:u1"): 0}


def private(site, action, user=DEMO, **body):
    return say(site, action, user=user, demo_private=True, **body)


def private_share(site, user=DEMO):
    picks = legs(site, *PAIR)
    st, pre = private(site, "preview", user, legs=picks)
    assert st == 200 and pre["demo_private"] and not pre["first"], pre
    st, out = private(site, "share", user, legs=picks, proof=pre["proof"])
    assert st == 200 and out["demo_private"] and out["id"].startswith("demo-")
    return out["id"]


def test_private_sharing_uses_real_preview_and_never_creates_public_links_or_database(site):
    import account_delete
    assert not community_slips.db_path().exists()
    picks = legs(site, *PAIR)
    assert private(site, "preview", legs=picks[:1])[0] == 400
    assert private(site, "share", legs=picks, proof="old")[0] == 409
    sid = private_share(site)
    assert private_share(site) == sid
    assert not community_slips._SLIP_ID.fullmatch(sid)
    legacy = public_feed(site, user=DEMO)
    assert not legacy["can_share"] and sid not in ids(legacy) and not legacy["mine"]
    assert get(site, "community-slips?demo=private", user="u1")[0] == 409
    for user in (DEMO, SECOND, "u1"):
        assert get(site, "community-slips?slip=" + sid, user=user)[0] == 400
        doc = feed(site, user=user)
        assert (sid in ids(doc)) == (user == DEMO)
        assert (sid in doc["mine"]) == (user == DEMO)
        assert (sid in ids(feed(site, user=user, q="?view=mine"))) == (user == DEMO)
    assert private(site, "delete", user=SECOND, slip=sid)[0] == 404
    assert say(site, "delete", user=DEMO, slip=sid)[0] == 409
    assert private(site, "delete", user="u1", slip=sid)[0] == 409
    assert private(site, "delete", slip=sid)[0] == 200
    assert sid not in ids(feed(site, user=DEMO))
    sid = private_share(site)
    other = private_share(site, SECOND)
    assert sid != other
    account_delete._community(DEMO)
    assert not feed(site, user=DEMO)["mine"]
    assert feed(site, user=SECOND)["mine"] == [other]
    community_slips.reset()
    assert not feed(site, user=SECOND)["mine"]
    assert not community_slips.db_path().exists()


def test_private_reactions_reports_hide_and_delete_do_not_alter_public_members(site, monkeypatch):
    slug = share(site, user="u1")
    assert say(site, "like", user="u2", slip=slug, on=True)[0] == 200
    doc = feed(site, user=DEMO)
    assert slug in ids(doc) and doc["demo_private"] and doc["can_share"] and not doc.get("owner")
    before = feed(site, user="u1")
    real_writer = community_slips._writer

    def only_private(st):
        assert st.path is None
        return real_writer(st)

    monkeypatch.setattr(community_slips, "_writer", only_private)
    monkeypatch.setattr(server.Handler, "_sports_owner", lambda _h: True)
    assert private(site, "delete", slip=slug)[0] == 404
    for action in ("stop", "allow", "remove", "restore"):
        st, answer = private(site, action, slip=slug)
        assert (st, answer["error"]) == (403, "read_only")
    for on in (True, True, False, True):
        code, reply = private(site, "like", slip=slug, on=on)
        assert code == 200 and reply["likes"] == 1 + on and reply["liked"] == on
        assert feed(site, user=DEMO)["likes"][slug] == 1 + on
        assert feed(site, user=SECOND)["likes"][slug] == 1
    for _ in range(2):
        assert private(site, "hide_member", slip=slug)[0] == 200
        assert not ids(feed(site, user=DEMO))
        assert feed(site, user=DEMO)["hidden"] == 1
    assert private(site, "show_hidden")[0] == 200
    assert ids(feed(site, user=DEMO)) == [slug]
    assert private(site, "report", slip=slug, reason="unknown")[0] == 400
    for _ in range(2):
        assert private(site, "report", slip=slug, reason="spam")[0] == 200
        assert not ids(feed(site, user=DEMO))
    assert not feed(site, user=DEMO, q="?slip=" + slug)["linked"]
    assert ids(feed(site, user=SECOND)) == [slug]
    assert feed(site, user="u1")["likes"] == before["likes"] == {slug: 1}
    assert not feed(site, user="u1", q="?view=review")["slips"]
    assert not feed(site, user=DEMO).get("owner")


def test_private_instances_bounded_and_no_resurrection_after_deletion(site, monkeypatch):
    import account_delete
    monkeypatch.setattr(community_slips, "_DEMO_CAP", 1)
    private_share(site)
    private_share(site, SECOND)
    assert len(community_slips._DEMOS) == 1
    assert not feed(site, user=DEMO)["mine"]
    monkeypatch.setattr(account_delete, "was_deleted", lambda _: True)
    assert private(site, "preview", legs=legs(site, *PAIR))[0] == 503


def test_both_prefixes_block_delivery_reporting_and_public_telemetry(site):
    for prefix in (API, server.UPGRADE_API):
        for route in ("notify", "notify-device", "alert-delivery", "onetime-drafts"):
            st, data = call(site, "GET", prefix + route, user=DEMO)
            assert (st, data["error"]) == (403, "read_only"), route
        for route in ("notify", "notify-device", "alert-delivery", "onetime-room", "report-problem", "review-ask"):
            st, data = call(site, "POST", prefix + route, {"enabled": True}, user=DEMO)
            assert (st, data["error"]) == (403, "read_only"), route
        assert call(site, "POST", prefix + "tour-step", {}, user=DEMO) == (200, {"recorded": False})


def test_new_post_routes_default_to_private_denial_and_drain_the_body(monkeypatch):
    monkeypatch.setitem(api.POST, "future-contact", lambda *_: pytest.fail("contacted"))
    h = SimpleNamespace(member=lambda: SESSION, studio_member=lambda: "whop:" + DEMO,
                        rfile=io.BytesIO(b"abcNEXT"), send=lambda status, body, headers: (status, body, headers))
    code, data, headers = api.handle(h, server, "POST", API + "future-contact", {}, 3)
    assert code == 403 and data["error"] == "read_only" and headers["Cache-Control"] == "private, no-store"
    assert h.rfile.read() == b"NEXT"


@pytest.mark.parametrize("change", [{"ok": False}, {"user": "ordinary"}, {"reviewer": False}, {"billing_provider": "whop"}])
def test_malformed_demo_never_falls_through_to_owner(change):
    h = SimpleNamespace(member=lambda: dict(SESSION, **change), studio_member=lambda: "whop:" + DEMO)
    assert api.identity(h, {}) == (None, False, None)


def test_real_genie_answer_and_quota_stay_private(site):
    before = get(site, "genie", user=DEMO)[1]["quota"]["remaining_questions"]
    line = site.by("vargo")
    st, answer = post(site, "genie", {"book": "underdog", "id": str(line["id"]), "side": "over",
                                     "question": "What is the projection?"}, user=DEMO)
    assert st == 200 and answer["quota"]["remaining_questions"] == before - 1
    assert get(site, "genie", user="u1")[1]["quota"]["remaining_questions"] == before


def test_private_auto_build_keeps_member_clocks_but_cannot_publish_or_shadow_real_log(site, monkeypatch):
    logged, public = [], []
    monkeypatch.setattr(api, "_log_generated", lambda *_a, **_kw: logged.append(1))
    monkeypatch.setattr(api, "_community_note", lambda *_a, **_kw: public.append(1))
    route = "generate?platform=underdog&type=standard&sports=cs2&slips=1&picks=2"
    assert get(site, route, user=DEMO)[0] == 200
    assert not logged and not public
    assert get(site, route, user="u1")[0] == 200
    assert logged == [1] and public == [1]
