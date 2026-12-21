"""Report, moderate and remove synthetic reviews over loopback. All SQLite files and images live under tmp_path."""
import json
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

import reviews
import whop_auth
from tests.test_reviews import TOKEN, post_review, req, srv, unread, upload  # noqa: F401

AUTHOR = "fixture_PRIVATE_author"
READER = "free_PRIVATE_reader"
SECOND = "fixture_PRIVATE_other"
API = "/api/reviews"
REPORT = API + "/report"
DELETE = API + "/delete"
OWNER = {"X-Admin-Token": TOKEN}
MOD = "/admin/reviews/action"


def admin(s):
    r = req(s, "GET", "/admin/reviews.json", headers=OWNER)
    assert r["status"] == 200 and r["headers"]["cache-control"] == "no-store"
    assert b"PRIVATE" not in r["raw"] and b"reporter" not in r["raw"]
    return r["json"]


def act(s, rid, action, **extra):
    return req(s, "POST", MOD, {"id": rid, "action": action, **extra}, headers=OWNER)


def me(s, user):
    r = req(s, "GET", API + "/me", user=user)
    assert r["status"] == 200 and r["headers"]["cache-control"] == "no-store"
    assert b"PRIVATE" not in r["raw"]
    return r["json"]


def report(s, review, user=READER, reason="abuse", **kwargs):
    return req(s, "POST", REPORT, {"report_id": review["report_id"], "reason": reason}, user=user, **kwargs)


def test_anonymous_and_missing_review_do_not_create_a_database(srv):
    mine = me(srv, None)
    assert not any(mine[k] for k in ("signed_in", "member", "can_delete", "can_write", "publishing_blocked", "review"))
    assert me(srv, READER)["review"] is None
    assert report(srv, {"report_id": "a" * 32})["status"] == 404
    assert admin(srv)["blocked"] == []
    assert not reviews.db_path().exists()


def test_anonymous_requests_and_untrusted_headers_never_create_storage(srv):
    for path in (API, API + "/summary", API + "/me"):
        assert req(srv, "GET", path)["status"] == 200
    for path in (API, API + "/photo", DELETE, API + "/photo/delete", REPORT):
        status, head = unread(srv, path, 400, extra="Content-Type: application/json\r\n")
        assert status == 401 and "connection: close" in head
    target = {"report_id": "0" * 32}
    assert report(srv, target, None, headers={"Cookie": "cs2s=invalid", "X-Load-Test": TOKEN})["status"] == 401
    assert req(srv, "POST", MOD, {"action": "block", "id": 1, "reason": "spam"})["status"] == 403
    assert not reviews.db_path().exists() and not reviews.photo_dir().exists()


def test_disk_reserve_refuses_reports_before_reading_and_photo_quota_stays_separate(srv, monkeypatch):
    item = post_review(srv, AUTHOR)["json"]["review"]
    before = admin(srv)
    monkeypatch.setattr(reviews, "MIN_FREE_BYTES", 1 << 62)
    status, head = unread(srv, REPORT, 100, READER, extra="Content-Type: application/json\r\n")
    assert status == 507 and "connection: close" in head
    assert report(srv, item)["json"]["error"] == "storage_full"
    assert upload(srv, AUTHOR)["status"] == 507
    assert admin(srv) == before
    monkeypatch.setattr(reviews, "MIN_FREE_BYTES", 0)
    monkeypatch.setattr(reviews, "PHOTOS_CAP_BYTES", 0)
    assert upload(srv, AUTHOR)["status"] == 507
    assert report(srv, item)["status"] == 200


def test_report_storage_and_responses_do_not_disclose_the_reader(srv):
    first = post_review(srv, AUTHOR)["json"]["review"]
    second = post_review(srv, SECOND)["json"]["review"]
    paths = (API, API + "?sort=low", API + "/summary", API + "/me")
    baseline = {p: req(srv, "GET", p, user=READER)["raw"] for p in paths}
    for item in (first, second):
        reply = report(srv, item, reason="personal_info")
        assert reply["headers"]["cache-control"] == "no-store"
        assert reply["json"] == {"ok": True, "duplicate": False}
    for path in paths:
        assert req(srv, "GET", path, user=READER)["raw"] == baseline[path]
    assert req(srv, "GET", "/admin/reviews.json", user=READER)["status"] == 403
    assert req(srv, "GET", "/admin/reviews.json?token=" + TOKEN)["status"] == 403
    owner = json.dumps(admin(srv))
    assert "personal_info" in owner and READER not in owner
    con = reviews._connect()
    try:
        tags = [row[0] for row in con.execute("SELECT reporter FROM review_reports")]
        assert len(set(tags)) == 2
        assert all(isinstance(tag, bytes) and len(tag) == 32 and tag.hex() not in owner for tag in tags)
        assert READER not in "\n".join(con.iterdump())
    finally:
        con.close()


def test_migration_keeps_ratings_replies_and_opaque_ids_on_restart(srv):
    # Use the previous schema with a published and a hidden review. Public reads can race on first start.
    con = sqlite3.connect(reviews.db_path())
    try:
        con.executescript(reviews.SCHEMA.partition("-- Additive migration.")[0])
        with con:
            con.executemany("INSERT INTO reviews(user_id,display_name,stars,body,created_at,updated_at,hidden,owner_reply)"
                            " VALUES(?,?,?, 'Existing content.', 1700000000, 1700000000, ?, 'Existing reply.')",
                            [(AUTHOR, "Example A", 1, 0), (SECOND, "Example B", 5, 1)])
    finally:
        con.close()
    with ThreadPoolExecutor(max_workers=5) as pool:
        pages = list(pool.map(lambda _: reviews.public_page(), range(5)))
    assert all(page == pages[0] for page in pages)
    item, = pages[0]["reviews"]
    assert item["id"] == 1 and item["stars"] == 1 and item["reply"]["text"] == "Existing reply."
    assert re.fullmatch("[a-f0-9]{32}", item["report_id"])
    hidden = me(srv, SECOND)["review"]
    assert hidden["hidden"] and hidden["report_id"] != item["report_id"]
    assert report(srv, hidden)["status"] == 404
    reviews._INIT.discard(str(reviews.db_path()))
    assert reviews.public_page() == pages[0]
    assert report(srv, item)["json"] == {"ok": True, "duplicate": False}


def test_reports_are_private_deduplicated_grouped_and_do_not_hide_or_change_caches(srv):
    pic = upload(srv, AUTHOR)["json"]["photo"]
    item = post_review(srv, AUTHOR, stars=1, photos=[pic["id"]])["json"]["review"]
    before = req(srv, "GET", API)
    entry, = before["json"]["reviews"]
    assert entry["report_id"] == item["report_id"]
    assert b"PRIVATE" not in before["raw"] and "blocked" not in entry and "reports" not in entry
    generation = reviews.GEN[0]
    with ThreadPoolExecutor(max_workers=4) as pool:
        answers = list(pool.map(lambda _: report(srv, entry), range(4)))
    assert all(r["status"] == 200 and set(r["json"]) == {"ok", "duplicate"} for r in answers)
    assert sum(not r["json"]["duplicate"] for r in answers) == 1
    assert report(srv, entry, reason="spam")["json"]["duplicate"]
    assert not report(srv, entry, SECOND)["json"]["duplicate"]
    assert not report(srv, entry, "free_PRIVATE_third", "personal_info")["json"]["duplicate"]
    groups = admin(srv)["reviews"][0]["reports"]
    assert {g["reason"]: g["count"] for g in groups} == {"abuse": 2, "personal_info": 1}
    assert all(set(g) == {"reason", "count", "last_at"} and g["last_at"].endswith("Z") for g in groups)
    assert reviews.GEN[0] == generation
    for user in (None, AUTHOR, READER):
        after = req(srv, "GET", API, user=user)
        assert after["raw"] == before["raw"] and after["headers"]["etag"] == before["headers"]["etag"]
    assert req(srv, "GET", API + "/summary")["json"]["summary"]["average"] == 1
    assert req(srv, "GET", pic["full"])["status"] == 200
    assert act(srv, item["id"], "resolve_reports")["json"] == {"ok": True}
    assert not admin(srv)["reviews"][0]["reports"]
    assert report(srv, entry)["json"]["duplicate"]
    edited = post_review(srv, AUTHOR, body="This review was edited.")["json"]["review"]
    assert edited["report_id"] == item["report_id"]
    assert not report(srv, edited)["json"]["duplicate"]
    assert act(srv, item["id"], "hide", reason="abuse")["status"] == 200
    assert report(srv, edited)["status"] == 404
    assert req(srv, "GET", API)["json"]["reviews"] == []


def test_report_access_origin_json_and_reason_validation(srv):
    item = post_review(srv, AUTHOR)["json"]["review"]
    assert unread(srv, REPORT, 15000)[0] == 401
    assert unread(srv, REPORT, 15000, READER)[0] == 413
    assert report(srv, item, AUTHOR)["status"] == 400
    assert report(srv, item, None, headers={"X-Load-Test": TOKEN})["status"] == 401
    assert report(srv, item, headers={"X-Load-Test": TOKEN, "X-Test-Member": "fixture"})["status"] == 403
    for origin in (None, "https://other.invalid"):
        assert report(srv, item, headers={"Origin": origin})["status"] == 403
    assert report(srv, item, ctype="text/plain")["status"] == 415
    for body in ([], {}, {"id": item["id"], "reason": "abuse"}, {"report_id": item["report_id"], "reason": ["spam"]},
                 {"report_id": item["report_id"], "reason": "low_rating"},
                 {"report_id": item["report_id"], "reason": "spam", "note": "Do not store a free text report."}):
        assert req(srv, "POST", REPORT, body, user=READER)["status"] == 400
    assert not admin(srv)["reviews"][0]["reports"]
    assert report(srv, item, SECOND, headers={"Origin": None, "Referer": srv["base"] + "/reviews"})["status"] == 200


def test_reports_are_bounded_per_sender_and_pending_review(srv, monkeypatch):
    item = post_review(srv, AUTHOR)["json"]["review"]
    monkeypatch.setattr(reviews, "REPORTS_PER_HOUR", 1)
    monkeypatch.setattr(reviews, "MAX_PENDING_PER_REVIEW", 1)
    assert report(srv, item)["status"] == 200
    assert unread(srv, REPORT, 100, READER)[0] == 429
    assert report(srv, item, SECOND)["status"] == 429
    assert admin(srv)["reviews"][0]["reports"][0]["count"] == 1
    # The reporting budget never consumes the member's writing allowance.
    assert post_review(srv, SECOND)["status"] == 201


def test_owner_header_is_required_for_reports_and_every_moderation_action(srv):
    item = post_review(srv, AUTHOR)["json"]["review"]
    assert report(srv, item)["status"] == 200
    assert req(srv, "GET", "/admin/reviews.json", user=SECOND)["status"] == 403
    for action in ("block", "unblock", "resolve_reports"):
        body = {"id": item["id"], "action": action, "reason": "abuse"}
        assert req(srv, "POST", MOD + "?token=" + TOKEN, body, user=SECOND)["status"] == 403
    for reason in (None, [], "one_star"):
        assert act(srv, item["id"], "block", reason=reason)["status"] == 400
    assert act(srv, 2**80, "block", reason="spam")["status"] == 400
    panel = admin(srv)
    assert not panel["blocked"] and panel["reviews"][0]["reports"]


def test_suspended_member_cannot_publish_but_history_and_own_removal_survive(srv):
    item = post_review(srv, AUTHOR, stars=2)["json"]["review"]
    rid = item["id"]
    before = req(srv, "GET", API)["raw"]
    assert act(srv, rid, "block", reason="abuse")["json"] == {"ok": True}
    assert req(srv, "GET", API)["raw"] == before
    assert admin(srv)["reviews"][0]["blocked"]
    mine = me(srv, AUTHOR)
    assert mine["member"] and mine["publishing_blocked"] and not mine["can_write"] and mine["can_delete"]
    assert post_review(srv, AUTHOR)["status"] == 403
    assert unread(srv, API + "/photo", 1000, AUTHOR)[0] == 403
    assert act(srv, rid, "unblock")["status"] == 200
    assert post_review(srv, AUTHOR, stars=3)["status"] == 200
    assert act(srv, rid, "block", reason="spam")["status"] == 200
    assert req(srv, "POST", DELETE, {}, user=AUTHOR)["json"]["deleted"]
    assert post_review(srv, AUTHOR)["status"] == 403
    panel = admin(srv)
    assert not panel["reviews"] and panel["blocked"][0]["id"] == rid
    assert set(panel["blocked"][0]) == {"id", "reason", "at"}
    assert act(srv, rid, "unblock")["status"] == 200
    assert not admin(srv)["blocked"]
    replacement = post_review(srv, AUTHOR)["json"]["review"]
    assert replacement["report_id"] != item["report_id"] and replacement["id"] != rid
    assert report(srv, item)["status"] == 404
    assert [log["action"] for log in admin(srv)["log"]] == ["unblock", "block", "unblock", "block"]


def test_block_between_upload_and_save_prevents_publishing(srv, monkeypatch):
    item = post_review(srv, AUTHOR)["json"]["review"]
    process = reviews.process_image

    def block_during_decode(data):
        result = process(data)
        reviews.admin_action({"action": "block", "id": item["id"], "reason": "abuse"})
        return result

    monkeypatch.setattr(reviews, "process_image", block_during_decode)
    assert upload(srv, AUTHOR)["status"] == 403
    assert not list(reviews.photo_dir().glob("*.jpg"))
    with pytest.raises(reviews.Refused) as error:
        reviews.upsert(AUTHOR, "Writer", {"stars": 3, "body": "Would be an edit."})
    assert error.value.status == 403


def test_lapsed_author_can_only_delete_their_own_review_and_its_photos(srv, monkeypatch):
    pic = upload(srv, AUTHOR)["json"]["photo"]
    item = post_review(srv, AUTHOR, photos=[pic["id"]])["json"]["review"]
    other = post_review(srv, SECOND)["json"]["review"]
    assert report(srv, item)["status"] == 200
    assert act(srv, item["id"], "hide", reason="personal_info")["status"] == 200
    session = whop_auth.session

    def expired(value):
        current = session(value)
        if current and current["user"] == AUTHOR:
            current["ok"] = False
        return current

    monkeypatch.setattr(whop_auth, "session", expired)
    mine = me(srv, AUTHOR)
    assert mine["signed_in"] and not mine["member"] and not mine["can_write"]
    assert mine["can_delete"] and mine["review"]["hidden"] and mine["review"]["report_id"] == item["report_id"]
    assert not me(srv, READER)["can_delete"]
    assert me(srv, None)["review"] is None
    assert post_review(srv, AUTHOR)["status"] == upload(srv, AUTHOR)["status"] == 401
    assert req(srv, "POST", API + "/photo/delete", {"id": pic["id"]}, user=AUTHOR)["status"] == 401
    assert req(srv, "POST", DELETE, {}, user=AUTHOR, headers={"Origin": "https://other.invalid"})["status"] == 403
    assert req(srv, "POST", DELETE, {"id": other["id"]}, user=AUTHOR)["status"] == 400
    assert req(srv, "POST", DELETE, {}, user=AUTHOR)["json"] == {"ok": True, "deleted": True}
    assert me(srv, AUTHOR)["review"] is None and me(srv, SECOND)["review"] == other
    assert not list(reviews.photo_dir().glob("*.jpg"))
    assert [r["id"] for r in admin(srv)["reviews"]] == [other["id"]]
    assert report(srv, item)["status"] == 404


def test_member_write_stop_and_page_stop_cover_the_new_paths(srv, monkeypatch):
    item = post_review(srv, AUTHOR)["json"]["review"]
    previous = json.dumps(admin(srv), sort_keys=True)
    monkeypatch.setenv("REVIEWS_WRITE", "0")
    mine = me(srv, AUTHOR)
    assert not mine["can_write"] and not mine["can_delete"] and mine["review"]
    for path, user in ((REPORT, READER), (DELETE, AUTHOR), (API, AUTHOR), (API + "/photo", AUTHOR), (API + "/photo/delete", AUTHOR)):
        assert unread(srv, path, 7000, user)[0] == 403
    monkeypatch.setenv("REVIEWS_PAGE", "0")
    assert report(srv, item)["status"] == req(srv, "POST", DELETE, {}, user=AUTHOR)["status"] == 404
    assert json.dumps(admin(srv), sort_keys=True) == previous
