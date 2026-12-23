"""Community Slips API + EPICK 410 backoff + frontend wiring tests."""
import io
import json
from types import SimpleNamespace

import book_providers as bp
import community_slips as cs


class _Headers(dict):
    def get_content_type(self):
        ct = self.get("Content-Type") or self.get("content-type") or ""
        return ct.split(";", 1)[0].strip().lower()


class _FakeHandler:
    def __init__(self, body=b"", origin="https://propsgrader.com", host="propsgrader.com", owner=False):
        self.rfile = io.BytesIO(body)
        self.headers = _Headers({
            "Content-Type": "application/json",
            "Origin": origin,
            "Host": host,
        })
        self._owner = owner
        self.sent = None

    def load_test(self):
        return False

    def _sports_owner(self):
        return self._owner

    def send(self, status, body, ctype="application/json", headers=None):
        self.sent = (status, body, headers or {})
        return self.sent


def _srv(tmp_path):
    return SimpleNamespace(
        data_dir=str(tmp_path),
        studio_rate_ok=lambda member, ip, bucket=None, limit=10: True,
    )


def _sample_legs():
    return [
        {
            "sport": "nba", "player": "Dominick Barlow", "team": "PHI", "opponent": "HOU",
            "stat_label": "3-pointers made", "period_label": "Full game",
            "side": "under", "line": 0.5, "platform": "underdog", "offer_id": "ud-1",
            "grade": "A", "chance": 0.732,
        },
        {
            "sport": "soccer", "player": "Kiernan Dewsbury-Hall", "team": "Everton FC", "opponent": "Sunderland AFC",
            "stat_label": "Shots Attempted", "period_label": "Full match",
            "side": "over", "line": 1.5, "platform": "underdog", "offer_id": "ud-2",
            "grade": "A", "chance": 0.71,
        },
    ]


def test_community_slips_share_list_like_and_delete(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_COMMUNITY_SLIPS", "1")
    srv = _srv(tmp_path)

    # 1. Share a 2-leg slip as Alice Smith
    payload = json.dumps({"action": "share", "platform": "underdog", "note": "Two A-grade locks", "legs": _sample_legs()}).encode()
    h = _FakeHandler(payload)
    st, body, hdrs = cs.post_slips(h, srv, {}, "mem-alice", False, "Alice Smith", len(payload))
    assert st == 200 and body["ok"] is True
    slip = body["slip"]
    assert slip["author"] == "Alice S."
    assert slip["leg_count"] == 2 and slip["mine"] is True and slip["likes"] == 0
    assert "no-store" in hdrs["Cache-Control"]
    sid = slip["id"]

    # 2. List as Bob -> sees Alice S.'s slip, mine=False, no private member_id leaked
    h2 = _FakeHandler()
    st, body, _ = cs.get_slips(h2, srv, {}, "mem-bob", False, "bob@example.com")
    assert st == 200 and len(body["slips"]) == 1
    row = body["slips"][0]
    assert row["id"] == sid and row["author"] == "Alice S." and row["mine"] is False
    assert "member_id" not in row

    # 3. Bob likes and unlikes
    like_raw = json.dumps({"action": "like", "id": sid}).encode()
    st, body, _ = cs.post_slips(_FakeHandler(like_raw), srv, {}, "mem-bob", False, "Bob", len(like_raw))
    assert st == 200 and body["likes"] == 1 and body["liked"] is True
    st, body, _ = cs.post_slips(_FakeHandler(like_raw), srv, {}, "mem-bob", False, "Bob", len(like_raw))
    assert st == 200 and body["likes"] == 0 and body["liked"] is False

    # 4. Bob cannot delete Alice's slip (403)
    del_raw = json.dumps({"action": "delete", "id": sid}).encode()
    st, body, _ = cs.post_slips(_FakeHandler(del_raw), srv, {}, "mem-bob", False, "Bob", len(del_raw))
    assert st == 403

    # 5. Alice deletes her own slip (200)
    st, body, _ = cs.post_slips(_FakeHandler(del_raw), srv, {}, "mem-alice", False, "Alice Smith", len(del_raw))
    assert st == 200 and body["ok"] is True
    st, body, _ = cs.get_slips(_FakeHandler(), srv, {}, "mem-bob", False, "Bob")
    assert st == 200 and body["slips"] == []


def test_community_slips_rejects_bad_leg_count_and_email_author(tmp_path):
    srv = _srv(tmp_path)
    assert cs._display_author("secret@example.com") == "Member"
    bad = json.dumps({"action": "share", "legs": [_sample_legs()[0]]}).encode()
    st, body, _ = cs.post_slips(_FakeHandler(bad), srv, {}, "mem-1", False, "secret@example.com", len(bad))
    assert st == 400 and body["error"] == "need_2_to_6_legs"


def test_http_410_gone_uses_long_refused_backoff():
    st = bp._blank("epick")
    feed = {"poll_s": 300, "backoff_base_s": 120, "backoff_max_s": 3600, "refused_backoff_s": 21600}
    now = 1000000.0
    bp.on_failure(st, feed, now, bp.FetchError("HTTP 410", 410))
    assert st["backoff_until"] >= now + 21600
