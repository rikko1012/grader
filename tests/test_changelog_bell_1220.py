"""changelog-bell-1220 (WAVE_B_SPEC S22): What's new (whatsnew.py + content/whatsnew.json), the bell doc and board-drop records
(bell_feed.py), the page-tour step counter, the flags (SCOUT_WB_POLISH / SCOUT_WB_ALERTS default ON in the running server; "0" = the
unknown-route answer and the earlier member bundles), the owner-step deliveries (Whop push / Discord) behind flags that stay OFF, and
the member copy rules on every new string. Real HTTP with server.Handler and a temporary data dir; no network, no production data."""
import hashlib
import http.client
import json
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

import bell_feed
import posts
import server
import ui_v3
import whatsnew
import whop_auth
import workspace_alerts
import workspace_api

ROOT = Path(server.__file__).parent
V3 = ROOT / "web" / "v3"
MEMBER_BANNED = re.compile(r"hit rate|win rate|no bet|\bfade\b|\bsharp\b|profit|\broi\b|pickfinder|unconfirmed|provisional|research only|"
                           r"not in the grade|may vary|updating|\b(?:he|him|his|she|her|hers)\b", re.I)


# ------------------------------------------------------------------------------------------------------------ What's new
def test_committed_changelog_passes_its_own_gate():
    doc = json.loads(whatsnew.PATH.read_text(encoding="utf-8"))
    assert whatsnew.validate(doc) == []
    assert len(doc["entries"]) >= 12
    assert doc["entries"][0]["date"] >= "2026-12-17" and doc["entries"][-1]["date"] >= "2026-12-01"   # releases since Dec 1
    assert set(doc["videos"]) == set(bell_feed.TOURS)                                                  # one Video guide slot per page tour
    assert doc["discord_url"] == "https://discord.gg/EDS8SapbtH"                                       # the invite the landing already links


@pytest.mark.parametrize("bad", ["Our hit rate is up", "Win rate 60%", "No bet on these", "Fade the crowd", "Sharp books agree",
                                 "More profit", "Better ROI", "Like PickFinder", "Grades may vary", "Lines unconfirmed", "He scores more",
                                 "Built on cm-2 after a walk-forward test", "Wins more slips", "Save $20"])
def test_gate_refuses_member_rule_breaks(bad):
    doc = {"entries": [{"id": "x1", "date": "2026-12-20", "title": "Fine", "text": bad, "link": "/#/board"}]}
    assert any("banned wording" in p for p in whatsnew.validate(doc)), bad


def test_gate_refuses_order_links_and_lengths():
    e = {"id": "a1", "date": "2026-12-10", "title": "A", "text": "B", "link": "/#/board"}
    assert whatsnew.validate({"entries": [e, dict(e, id="a2", date="2026-12-11")]})          # not newest first
    assert whatsnew.validate({"entries": [dict(e, link="https://evil.example/")]})           # off-site link
    assert whatsnew.validate({"entries": [e, dict(e)]})                                       # repeated id
    assert whatsnew.validate({"entries": [dict(e, title="x" * 61)]})
    assert whatsnew.validate({"entries": [e], "videos": {"board": "https://cdn.example/v.mp4"}})
    assert whatsnew.validate({"entries": [e], "discord_url": "https://discord.com/invite/x"})
    assert whatsnew.validate({"entries": [e]}) == []


def test_member_doc_serves_nothing_from_a_file_that_fails(tmp_path):
    p = tmp_path / "w.json"
    p.write_text(json.dumps({"discord_url": "https://discord.gg/EDS8SapbtH", "videos": {"board": "/media/board-60s.mp4"},
                             "entries": [{"id": "x1", "date": "2026-12-20", "title": "T", "text": "Our hit rate", "link": "/#/board"}]}), encoding="utf-8")
    d = whatsnew.member_doc(p)
    assert d == {"entries": [], "discord": "https://discord.gg/EDS8SapbtH", "videos": {}}
    good = whatsnew.member_doc()
    assert 1 <= len(good["entries"]) <= whatsnew.MEMBER_MAX and set(good["entries"][0]) == {"id", "date", "title", "text", "link"}
    assert whatsnew.member_doc(tmp_path / "missing.json")["entries"] == []


def test_exports_fit_x_and_keep_the_rules():
    doc = json.loads(whatsnew.PATH.read_text(encoding="utf-8"))
    xs = whatsnew.x_posts(doc)
    assert len(xs) == len(doc["entries"])
    for t in xs:
        assert posts.x_len(t) <= posts.X_LIMIT and t.startswith("New in Prop Grader: ") and "https://propsgrader.com/" in t
        assert not MEMBER_BANNED.search(t)
    m = whatsnew.email(doc, since="2026-12-16")
    assert m["subject"].endswith("in Prop Grader") and "since Dec 16" in m["text"] and "Dec 9" not in m["text"]
    assert not MEMBER_BANNED.search(m["text"])
    assert whatsnew.main(["check"]) == 0


# ---------------------------------------------------------------------------------------------------------- board drops
NOW = 1_800_000_000.0


def rec(i, book="prizepicks", sport="cs2", grade="B+", p=0.612, side="under", start=NOW + 7200, state="ok", hold=False, stat="Headshots"):
    return {"sport": sport, "state": {"kind": state}, "event": {"id": "e1", "start_utc": datetime.fromtimestamp(start, timezone.utc).isoformat().replace("+00:00", "Z")},
            "player": {"name": f"P{i}", "key": f"p{i}"}, "market": {"stat": "hs", "stat_label": stat},
            "offer": {"platform": book, "offer_id": str(i), "line": 13.5, "revision": "r1"},
            "scout": {"side": side, "grade": grade, "p_under": p, "p_over": 1 - p, "p_side": p, "hold": hold}}


def test_watcher_first_pass_is_a_baseline_and_a_batch_is_a_drop():
    w = bell_feed.Watcher(drop_min=6)
    base = [rec(i) for i in range(10)]
    assert w.observe("cs2", "prizepicks", True, base, NOW) == []                   # after a start: baseline only
    assert w.observe("cs2", "prizepicks", True, base + [rec(100)], NOW + 120) == []  # one new line is not a drop (kept pending)
    new = [rec(i) for i in range(200, 206)]
    got = w.observe("cs2", "prizepicks", True, base + [rec(100)] + new, NOW + 240)
    assert sorted(r["offer"]["offer_id"] for r in got) == ["100"] + [str(i) for i in range(200, 206)]   # pieces within MERGE_S join


def test_watcher_never_fires_on_a_feed_blip_or_returning_rows():
    w = bell_feed.Watcher(drop_min=3)
    rows = [rec(i) for i in range(20)]
    w.observe("cs2", "underdog", True, rows, NOW)
    assert w.observe("cs2", "underdog", False, [], NOW + 120) == []               # feed not ok: nothing
    assert w.observe("cs2", "underdog", True, rows, NOW + 240) == []              # back: a fresh baseline, not 20 "new" lines
    assert w.observe("cs2", "underdog", True, rows[:5], NOW + 360) == []          # a partial read: rows leave ...
    assert w.observe("cs2", "underdog", True, rows, NOW + 480) == []              # ... and come back: never new
    started = [rec(i, start=NOW - 60) for i in range(300, 310)]
    held = [rec(i, state="held") for i in range(400, 410)]
    assert w.observe("cs2", "underdog", True, rows + started + held, NOW + 600) == []   # started / held rows never count as new
    assert w.observe("cs2", "underdog", True, rows + started + [dict(h, state={"kind": "ok"}) for h in held], NOW + 720) == []


def test_summary_counts_letters_best_and_caps_keys():
    recs = [rec(i, grade=g, p=p) for i, (g, p) in enumerate([("A", .71), ("B+", .66), ("B", .6), ("Lean", .55), (None, .52), ("B+", .64)])]
    recs.append(rec(9, grade="A+", p=.8, hold=True))
    d = bell_feed.summarize("cs2", "prizepicks", recs, NOW)
    assert (d["n"], d["graded"], d["bplus"]) == (7, 4, 3)                         # the held A+ is not a letter here
    assert [b["p"] for b in d["best"]] == [.71, .66, .64] and d["best"][0]["grade"] == "A"
    assert d["book_label"] == "PrizePicks" and d["sport_label"] == "CS2" and d["stats"] == [{"stat": "Headshots", "n": 7}]
    assert bell_feed.compact(recs[-1])["p"] is None                              # withheld: no chance, never 0
    many = bell_feed.summarize("nba", "underdog", [rec(i, sport="nba", book="underdog") for i in range(450)], NOW)
    assert bell_feed.KEYS_MAX == 400                                              # review m5: a 300-line NBA drop is matched whole
    assert len(many["keys"]) == bell_feed.KEYS_MAX and many["more_keys"] == 450 - bell_feed.KEYS_MAX
    assert many["keys"][0] == "nba|underdog|0"
    assert bell_feed.drop_text(d).startswith("New CS2 lines on PrizePicks: 7, 3 graded B+ or better. Top: P0 Under 13.5 Headshots · A · 71.0% model estimate")


def test_drops_store_merge_filter_and_expire(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_WB_POLISH", "1")
    monkeypatch.setenv("SCOUT_WB_ALERTS", "1")
    g0 = bell_feed.gen()
    a = bell_feed.record_drop("cs2", "prizepicks", [rec(i) for i in range(6)], NOW, tmp_path)
    b = bell_feed.record_drop("cs2", "prizepicks", [rec(i) for i in range(10, 13)], NOW + 300, tmp_path)   # within MERGE_S: the same drop
    assert a["id"] == b["id"] and b["n"] == 9 and bell_feed.gen() == g0 + 2
    bell_feed.record_drop("nba", "underdog", [rec(i, sport="nba", book="underdog") for i in range(6)], NOW + 2000, tmp_path)
    got = bell_feed.recent_drops(["cs2"], NOW + 2100, tmp_path)
    assert [d["sport"] for d in got] == ["cs2"] and "stats_all" not in got[0]
    assert [d["sport"] for d in bell_feed.recent_drops(["cs2", "nba"], NOW + 2100, tmp_path)] == ["nba", "cs2"]
    assert bell_feed.recent_drops(["cs2", "nba"], NOW + 2 * 86400, tmp_path) == []      # the bell shows one day
    bell_feed.record_drop("lol", "prizepicks", [rec(i, sport="lol") for i in range(6)], NOW + 4 * 86400, tmp_path)
    with bell_feed.connect(tmp_path) as db:
        assert db.execute("SELECT count(*) FROM drops").fetchone()[0] == 1           # older than KEEP_S: gone
    raw = bell_feed.body(["cs2", "nba", "lol"], NOW + 4 * 86400 + 60, tmp_path)
    assert len(raw) <= bell_feed.BODY_MAX and json.loads(raw)["drops"][0]["sport"] == "lol"


def test_pass_once_stores_drops_and_calls_owner_steps_only_when_switched(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_WB_POLISH", "1")
    monkeypatch.setenv("SCOUT_WB_ALERTS", "1")
    monkeypatch.setattr(bell_feed, "_WATCH", {"w": bell_feed.Watcher(drop_min=4)})
    monkeypatch.setattr(bell_feed, "_root", lambda root=None: tmp_path)
    calls = []
    monkeypatch.setattr(bell_feed, "push_drop", lambda *a, **k: calls.append("push"))
    monkeypatch.setattr(bell_feed, "discord_post", lambda *a, **k: calls.append("discord"))
    base = {("cs2", "prizepicks"): (True, [rec(i) for i in range(5)])}
    assert bell_feed.pass_once(None, NOW, boards=base) == []
    more = {("cs2", "prizepicks"): (True, [rec(i) for i in range(12)])}
    got = bell_feed.pass_once(None, NOW + 120, boards=more)
    assert len(got) == 1 and got[0]["n"] == 7 and calls == []                    # push / Discord: owner steps, OFF
    monkeypatch.setenv("SCOUT_BOARD_DROP_DISCORD", "1")
    monkeypatch.setenv("DISCORD_BOARD_DROP_WEBHOOK", "https://discord.com/api/webhooks/1/x")
    bell_feed.pass_once(None, NOW + 240, boards={("cs2", "prizepicks"): (True, [rec(i) for i in range(20)])})
    assert calls == ["discord"]


class _Resp:
    def __init__(self, code):
        self.status_code = code


def test_discord_post_names_the_drop_only(monkeypatch):
    monkeypatch.setenv("DISCORD_BOARD_DROP_WEBHOOK", "https://discord.com/api/webhooks/1/abc")
    sent = []

    class S:
        def post(self, url, **kw):
            sent.append((url, kw))
            return _Resp(204)
    d = bell_feed.summarize("cs2", "underdog", [rec(i, book="underdog") for i in range(6)], NOW)
    assert bell_feed.discord_post(d, session=S()) == "posted"
    url, kw = sent[0]
    assert kw["json"]["allowed_mentions"] == {"parse": []} and kw["timeout"] == 10 and kw["allow_redirects"] is False
    text = kw["json"]["content"]
    assert text.startswith("New CS2 lines on Underdog: 6") and "https://propsgrader.com/#/board?sport=cs2" in text
    assert not MEMBER_BANNED.search(text)
    monkeypatch.setenv("DISCORD_BOARD_DROP_WEBHOOK", "https://evil.example/hook")
    assert bell_feed.discord_post(d, session=S()) == "not_configured" and len(sent) == 1


def test_push_uses_the_alert_jobs_cooldown_cap_and_seen_rows(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_BACKGROUND_ALERTS", "1")
    monkeypatch.setenv("WHOP_API_KEY", "test-key")
    monkeypatch.setenv("WHOP_NOTIFICATION_EXPERIENCE_ID", "exp_test")
    monkeypatch.setattr(workspace_alerts, "unsub_url", lambda m, base=None: None)
    now = NOW
    with workspace_alerts.connect(tmp_path) as db:
        for m, last in (("m1", 0), ("m2", now - 60), ("m3", 0)):
            db.execute("INSERT INTO subscriptions VALUES(?,?,?,?,?,?,?)", (m, "user_" + m, json.dumps(["cs2"]), now, now + 86400, last, "enabled"))
        for _ in range(12):
            db.execute("INSERT INTO deliveries VALUES(?,?)", ("m3", now - 600))
    rule = {"name": "HS B+", "filters": {"sport": "cs2", "minGrade": "B+"}}
    state = {"prefs": {"researchHub": {"alerts": [rule]}}}
    rid = hashlib.sha256(json.dumps(rule, sort_keys=True).encode()).hexdigest()
    with workspace_alerts.connect(tmp_path) as db:                              # the saved-filter job has set each rule's baseline
        for m in ("m1", "m2", "m3"):
            db.execute("INSERT INTO baselines VALUES(?,?)", (m, rid))
    recs = [rec(i, grade="A" if i < 3 else "B") for i in range(8)]
    d = bell_feed.summarize("cs2", "prizepicks", recs, now)
    out = []
    n = bell_feed.push_drop(d, recs, now, root=tmp_path, state_for=lambda m: state, access=lambda dest: True,
                            send=lambda dest, title, text, rest_path=None: out.append((dest, title, text)) or "queued")
    assert n == 1 and [o[0] for o in out] == ["user_m1"]                          # m2 inside the 900 s cooldown, m3 at the 12/day cap
    assert out[0][2].startswith("New CS2 lines on PrizePicks: 8, 3 graded B+ or better. 3 match 'HS B+'")
    with workspace_alerts.connect(tmp_path) as db:
        assert db.execute("SELECT count(*) FROM seen WHERE member='m1'").fetchone()[0] == 3     # the saved-filter job will not resend them
        assert db.execute("SELECT count(*) FROM deliveries WHERE member='m1'").fetchone()[0] == 1
    n2 = bell_feed.push_drop(d, recs, now + 60, root=tmp_path, state_for=lambda m: state, access=lambda dest: True,
                             send=lambda *a, **k: out.append(a) or "queued")
    assert n2 == 0                                                                # m1 now inside its cooldown


def test_push_skips_a_rule_without_baseline_and_rows_already_seen(tmp_path, monkeypatch):
    """review m6: a just-created or changed rule is never pushed on its first drop (workspace_alerts._scan sets its baseline first),
    and rows the saved-filter job already sent for that rule are not counted again."""
    monkeypatch.setenv("SCOUT_BACKGROUND_ALERTS", "1")
    monkeypatch.setenv("WHOP_API_KEY", "test-key")
    monkeypatch.setenv("WHOP_NOTIFICATION_EXPERIENCE_ID", "exp_test")
    monkeypatch.setattr(workspace_alerts, "unsub_url", lambda m, base=None: None)
    now = NOW
    rule = {"name": "HS B+", "filters": {"sport": "cs2", "minGrade": "B+"}}
    rid = hashlib.sha256(json.dumps(rule, sort_keys=True).encode()).hexdigest()
    state = {"prefs": {"researchHub": {"alerts": [rule]}}}
    recs = [rec(i, grade="A") for i in range(4)]
    d = bell_feed.summarize("cs2", "prizepicks", recs, now)
    with workspace_alerts.connect(tmp_path) as db:
        db.execute("INSERT INTO subscriptions VALUES(?,?,?,?,?,?,?)", ("m1", "user_m1", json.dumps(["cs2"]), now, now + 86400, 0, "enabled"))
    out = []
    send = lambda dest, title, text, rest_path=None: out.append(text) or "queued"   # noqa: E731
    assert bell_feed.push_drop(d, recs, now, root=tmp_path, state_for=lambda m: state, access=lambda dest: True, send=send) == 0
    with workspace_alerts.connect(tmp_path) as db:
        db.execute("INSERT INTO baselines VALUES(?,?)", ("m1", rid))
        for r in recs[:3]:
            db.execute("INSERT INTO seen VALUES(?,?,?,?)", ("m1", rid, bell_feed._rev(r), now - 30))
    assert bell_feed.push_drop(d, recs, now, root=tmp_path, state_for=lambda m: state, access=lambda dest: True, send=send) == 1
    assert out and ". 1 match 'HS B+'" in out[0], out


def test_watcher_rebaselines_a_unit_missing_for_a_while():
    """review m6: a (sport, app) absent from the pass (snapshot gone, sport switched off) for longer than STALE_S starts again from
    a baseline - what was posted meanwhile is not one giant drop."""
    w = bell_feed.Watcher(drop_min=3)
    w.observe("nba", "prizepicks", True, [rec(i, sport="nba") for i in range(5)], NOW)
    back = [rec(i, sport="nba") for i in range(40)]
    assert w.observe("nba", "prizepicks", True, back, NOW + bell_feed.STALE_S + 60) == []
    assert len(w.observe("nba", "prizepicks", True, back + [rec(i, sport="nba") for i in range(100, 104)], NOW + bell_feed.STALE_S + 180)) == 4


def test_boards_reads_index_keys_and_feed_state_only(monkeypatch):
    """review M3: the drop pass never parses a snapshot body or keeps records between passes - it reads the resident index keys and
    feed states, and builds a record only for a key the pass finds new."""
    import workspace_api as api
    assert not hasattr(bell_feed, "_PARSED")
    built = []
    index = {("prizepicks", str(i)): {"rec": json.dumps(rec(i, sport="nba")).encode()} for i in range(30)}
    index.update({("underdog", str(i)): {"rec": rec(i, sport="nba", book="underdog")} for i in range(30, 40)})
    snap = {"body": object(), "index": index, "feeds": {"prizepicks": {"state": "ok"}, "underdog": {"state": "failed"}}}   # body: not JSON

    class Adapter:
        @staticmethod
        def snapshot(srv, sport):
            return snap if sport == "nba" else None

    class Srv:
        @staticmethod
        def lol_public():
            return False
    monkeypatch.setenv("SPORTS_UI", "1")
    monkeypatch.setattr(api, "snapshot", lambda srv: None)
    monkeypatch.setattr(api, "_adapter", lambda sport: Adapter)
    real = bell_feed._maker
    monkeypatch.setattr(bell_feed, "_maker", lambda sport: (lambda x: built.append(1) or real(sport)(x)))
    monkeypatch.setattr(bell_feed.json, "loads", _no_body_loads(bell_feed.json.loads))
    boards = bell_feed._boards(Srv())
    assert set(boards) == {("nba", "prizepicks"), ("nba", "underdog")}
    (ok_pp, pp), (ok_ud, ud) = boards[("nba", "prizepicks")], boards[("nba", "underdog")]
    assert (ok_pp, ok_ud, len(pp), len(ud)) == (True, False, 30, 10) and built == []        # keys only: nothing built yet
    w = bell_feed.Watcher(drop_min=3)
    assert w.observe("nba", "prizepicks", ok_pp, pp, NOW) == [] and built == []            # a baseline builds nothing
    for i in range(30, 34):
        index[("prizepicks", str(i))] = {"rec": json.dumps(rec(i, sport="nba")).encode()}
    boards = bell_feed._boards(Srv())
    got = w.observe("nba", "prizepicks", True, boards[("nba", "prizepicks")][1], NOW + 120)
    assert sorted(r["offer"]["offer_id"] for r in got) == ["30", "31", "32", "33"] and len(built) == 4   # only the new keys
    assert all(isinstance(k, tuple) for k in w.prev[("nba", "prizepicks")]["keys"])          # key sets, never records


def test_first_batch_onto_an_empty_board_is_a_drop(monkeypatch):
    """An empty board (morning slate, first lines after an off day) is observed as an ok app with no rows, so its first batch is a
    drop - never swallowed as a baseline or a stale re-baseline."""
    import workspace_api as api
    index = {}
    snap = {"body": b'{"records":[]}', "index": index, "feeds": {"prizepicks": {"state": "ok"}, "underdog": {"state": "ok"}}}

    class Adapter:
        @staticmethod
        def snapshot(srv, sport):
            return snap if sport == "nba" else None

    class Srv:
        @staticmethod
        def lol_public():
            return False
    monkeypatch.setenv("SPORTS_UI", "1")
    monkeypatch.setattr(api, "snapshot", lambda srv: None)
    monkeypatch.setattr(api, "_adapter", lambda sport: Adapter)
    w = bell_feed.Watcher(drop_min=6)
    boards = bell_feed._boards(Srv())
    assert (boards[("nba", "prizepicks")][0], len(boards[("nba", "prizepicks")][1]), len(boards[("nba", "underdog")][1])) == (True, 0, 0)
    t = NOW
    for _ in range(5):                                                         # empty for 10 minutes (> STALE_S): observed each pass
        assert w.observe("nba", "prizepicks", True, bell_feed._boards(Srv())[("nba", "prizepicks")][1], t) == []
        t += bell_feed.PASS_S
    assert t - NOW > bell_feed.STALE_S
    for i in range(6):
        index[("prizepicks", str(i))] = {"rec": rec(i, sport="nba", start=t + 7200)}
    got = w.observe("nba", "prizepicks", True, bell_feed._boards(Srv())[("nba", "prizepicks")][1], t)
    assert len(got) == 6


def _no_body_loads(real):
    def loads(s, *a, **k):
        if not isinstance(s, (str, bytes, bytearray)):
            raise AssertionError("a snapshot body was parsed")
        return real(s, *a, **k)
    return loads


def test_body_trims_the_oldest_drops_keys_before_dropping_a_drop(tmp_path, monkeypatch):
    """review m5: with 400 keys a drop, the 96 KB bell body keeps every drop and empties the oldest drops' key lists first."""
    monkeypatch.setenv("SCOUT_WB_POLISH", "1")
    monkeypatch.setenv("SCOUT_WB_ALERTS", "1")
    for j in range(8):
        bell_feed.record_drop("nba", "prizepicks" if j % 2 else "underdog",
                              [rec(f"{j}-{i}-{'x' * 20}", sport="nba", book="prizepicks" if j % 2 else "underdog") for i in range(400)],
                              NOW + j * 1000, tmp_path)
    raw = bell_feed.body(["nba"], NOW + 9000, tmp_path)
    doc = json.loads(raw)
    assert len(raw) <= bell_feed.BODY_MAX and len(doc["drops"]) == 8
    assert doc["drops"][0]["keys"] and not doc["drops"][-1]["keys"] and doc["drops"][-1]["more_keys"] == 400


# ---------------------------------------------------------------------------------------------------- page-tour counter
def test_tour_counter_whitelist_and_admin_view(tmp_path):
    assert bell_feed.clean_tour(b'{"tour":"nope","seen":["x"]}') is None
    assert bell_feed.clean_tour(b"not json") is None
    t = bell_feed.clean_tour(json.dumps({"tour": "board", "seen": ["add", "row", "evil", "filters"], "done": True, "member": "x"}).encode())
    assert t == ("board", ["filters", "row", "add"], True, False)
    bell_feed.count_tour("board", ["filters", "row", "grade", "add"], True, NOW, tmp_path)
    bell_feed.count_tour("board", ["filters"], False, NOW, tmp_path)
    doc = bell_feed.admin_doc(tmp_path, now=NOW + 60)
    b = next(x for x in doc["tours"] if x["tour"] == "board")
    assert (b["starts"], b["finished"], b["finish_share"]) == (2, 1, 0.5)
    assert [s["views"] for s in b["steps"]] == [2, 1, 1, 1] and b["steps"][1]["share"] == 0.5
    with bell_feed.connect(tmp_path) as db:
        cols = [r[1] for r in db.execute("PRAGMA table_info(tour_counts)")]
    assert cols == ["day", "tour", "kind", "n"]                                    # aggregate counts only: no member column


def test_tour_ids_match_the_page_tours_script():
    js = (V3 / "page-tours.js").read_text(encoding="utf-8")
    assert {"board": 4, "card": 3, "games": 5, "heat": 2, "discrepancies": 3, "split": 3, "ev": 3} == {k: len(v) for k, v in bell_feed.TOURS.items()}
    for tour, steps in bell_feed.TOURS.items():
        block = js[js.index("    " + tour + ": ["):]
        block = block[:block.index("\n    ]")]
        assert re.findall(r"\{id: '([a-z]+)'", block) == list(steps), tour
        for s in steps:
            assert f"'{tour}', '{s}'" in block, (tour, s)                           # every step looks for its data-tour-anchor first


# ------------------------------------------------------------------------------------------------------ HTTP + switches
@pytest.fixture
def srv(monkeypatch, tmp_path):
    for k in ("REQUIRE_WHOP", "RENDER", "RAILWAY_ENVIRONMENT", "RAILWAY_ENVIRONMENT_NAME", "SCOUT_UPGRADE", "SCOUT_POTD", "SPORTS_UI",
              "SCOUT_BOARD_DROP_PUSH", "SCOUT_BOARD_DROP_DISCORD"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SCOUT_WB_POLISH", "1")
    monkeypatch.setenv("SCOUT_WB_ALERTS", "1")
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)     # as server.py main: hundreds of connections at once
    monkeypatch.setattr(whop_auth, "enabled", lambda: True)
    monkeypatch.setattr(whop_auth, "session", lambda v: {"user": v[5:], "name": "Sam Kim", "ok": True} if v and v.startswith("good-") else None)
    monkeypatch.setattr(whop_auth, "cookie_valid", lambda v: bool(v and v.startswith("good-")))
    for name, val in (("_RESULTS", {}), ("_INFLIGHT", {}), ("_ENC_LOCKS", {}), ("_RES_BYTES", [0, 0.0])):
        monkeypatch.setattr(server, name, val)
    workspace_api.reset()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    yield {"port": port, "base": f"http://127.0.0.1:{port}", "dir": tmp_path}
    httpd.shutdown()
    httpd.server_close()
    workspace_api.reset()


def req(s, method, path, body=None, user="u1"):
    c = http.client.HTTPConnection("127.0.0.1", s["port"], timeout=20)
    h = {"Origin": s["base"]}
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


def test_bell_route_is_one_shared_bounded_body(srv):
    bell_feed.record_drop("cs2", "prizepicks", [rec(i) for i in range(7)], time.time(), srv["dir"])
    st, doc, raw = req(srv, "GET", "/api/upgrade/bell")
    assert st == 200 and len(raw) <= bell_feed.BODY_MAX
    assert doc["alerts"] is True and doc["push"] is False and len(doc["whatsnew"]["entries"]) == whatsnew.MEMBER_MAX
    assert doc["drops"][0]["n"] == 7 and doc["drops"][0]["best"][0]["p"] == 0.612
    assert req(srv, "GET", "/api/upgrade/bell", user=None)[:2] == req(srv, "GET", "/api/upgrade/no-such-route", user=None)[:2]   # signed out: no bell
    st2, doc2, raw2 = req(srv, "GET", "/api/upgrade/bell", user="u2")
    assert raw2 == raw                                                            # the same shared body for every member who sees CS2


def test_tour_step_post_counts_and_is_bounded(srv):
    assert req(srv, "POST", "/api/upgrade/tour-step", {"tour": "games", "seen": ["card", "build"], "done": True})[:2] == (200, {"ok": True})
    assert req(srv, "POST", "/api/upgrade/tour-step", {"tour": "x"})[0] == 400
    assert req(srv, "POST", "/api/upgrade/tour-step", b"x" * 3000)[0] == 413
    for _ in range(bell_feed.TOUR_PER_MIN):
        req(srv, "POST", "/api/upgrade/tour-step", {"tour": "heat", "seen": ["crowd"]})
    assert req(srv, "POST", "/api/upgrade/tour-step", {"tour": "heat", "seen": ["crowd"]})[0] == 429
    g = next(t for t in bell_feed.admin_doc(srv["dir"])["tours"] if t["tour"] == "games")
    assert g["starts"] == 1 and g["finished"] == 1 and [s["views"] for s in g["steps"]] == [1, 0, 0, 0, 1]


def test_switch_off_is_the_unknown_route_and_the_earlier_bundles(srv, monkeypatch):
    monkeypatch.setenv("SCOUT_TOUR", "1")                                         # the conftest pins the walkthrough off for older suites
    monkeypatch.setenv("SCOUT_NOTIFY", "0")                                       # notify-1227: the notification settings stand after the bell's parts
    on = {n: ui_v3.bundle(n) for n in ("member.js", "member.css")}
    js = on["member.js"].decode("utf-8")
    assert js.index("/* ---- web/v3/tour.js */") < js.index("/* ---- web/v3/bell.js */") < js.index("/* ---- web/v3/page-tours.js */")
    assert b"/* ---- web/v3/bell.css */" in on["member.css"]
    monkeypatch.setenv("SCOUT_WB_POLISH", "0")
    monkeypatch.setenv("SCOUT_APP_FEEL", "0")                                     # app-feel-1222: the installed app's parts stand after the bell's
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "genieall")                            # genie-everywhere-1225: and so do the Genie's
    off = {n: ui_v3.bundle(n) for n in ("member.js", "member.css")}
    assert b"/* ---- web/v3/bell.js */" not in off["member.js"] and b"/* ---- web/v3/page-tours.js */" not in off["member.js"]
    assert b"/* ---- web/v3/bell.css */" not in off["member.css"]
    assert off["member.js"] == on["member.js"][:on["member.js"].index(b"\n;\n/* ---- web/v3/bell.js */")]
    server._RESULTS.clear()
    unknown_get = req(srv, "GET", "/api/upgrade/no-such-route")
    unknown_post = req(srv, "POST", "/api/upgrade/no-such-route", {"tour": "board"})
    assert req(srv, "GET", "/api/upgrade/bell")[:2] == unknown_get[:2]
    assert req(srv, "POST", "/api/upgrade/tour-step", {"tour": "board"})[:2] == unknown_post[:2]


def test_default_on_in_the_running_server_and_owner_steps_stay_off():
    env = {}
    server.apply_default_flags(env)
    assert env["SCOUT_WB_POLISH"] == "1" and env["SCOUT_WB_ALERTS"] == "1"
    assert "SCOUT_BOARD_DROP_PUSH" not in env and "SCOUT_BOARD_DROP_DISCORD" not in env
    env = {"SCOUT_WB_POLISH": "0"}
    server.apply_default_flags(env)
    assert env["SCOUT_WB_POLISH"] == "0"


def test_new_member_copy_follows_the_rules():
    """Every string the bell, the page tours and the tour hunks show: no banned words, no gendered pronouns, no win or money claim,
    no rival name, no third-party logo images (apps are text)."""
    for f in ("bell.js", "page-tours.js", "bell.css"):
        src = (V3 / f).read_text(encoding="utf-8")
        strings = " ".join(re.findall(r"'((?:[^'\\]|\\.)*)'", src))
        assert not MEMBER_BANNED.search(strings), (f, MEMBER_BANNED.search(strings).group(0))
        assert "<img" not in src and "logo" not in src.lower()
    assert not MEMBER_BANNED.search(bell_feed.drop_text(bell_feed.summarize("nba", "underdog", [rec(i, sport="nba") for i in range(6)], NOW)))


def test_700_members_one_build(srv, monkeypatch):
    """~700 members opening pages at once: one shared bell body per sports set, built once (single flight), every answer 200."""
    from concurrent.futures import ThreadPoolExecutor
    built = []
    real = bell_feed.body

    def counted(*a, **k):
        built.append(1)
        time.sleep(0.3)                                                           # a slow build: the others must wait, not rebuild
        return real(*a, **k)
    monkeypatch.setattr(bell_feed, "body", counted)
    t0 = time.time()
    with ThreadPoolExecutor(64) as ex:
        res = list(ex.map(lambda i: req(srv, "GET", "/api/upgrade/bell", user=f"m{i}")[:1], range(700)))
    took = time.time() - t0
    assert res == [(200,)] * 700
    assert len(built) == 1, len(built)
    assert took < 60, took


def test_admin_tour_steps_over_http(srv, monkeypatch):
    monkeypatch.setattr(server, "ADMIN_TOKEN", "test-admin-token")
    bell_feed.count_tour("heat", ["crowd", "grader"], True, time.time(), srv["dir"])
    st, doc, _ = req(srv, "GET", "/admin/tour_steps.json?token=test-admin-token", user=None)
    assert st == 200 and next(t for t in doc["tours"] if t["tour"] == "heat")["finished"] == 1
    assert doc["flags"] == {"polish": True, "alerts": True, "push": False, "discord": False} and "status" in doc["board_drops"]
    unknown = req(srv, "GET", "/admin/no-such.json?token=test-admin-token", user=None)[:1]
    assert req(srv, "GET", "/admin/tour_steps.json?token=wrong", user=None)[0] != 200
    monkeypatch.setenv("SCOUT_WB_POLISH", "0")
    assert req(srv, "GET", "/admin/tour_steps.json?token=test-admin-token", user=None)[:1] == unknown
