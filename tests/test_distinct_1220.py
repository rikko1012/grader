"""distinct-1220 (distinct_core.py, distinct_api.py, web/v3/distinct.js|css): slip balance check + Explain this slip, Genie slip
context, tracked-pick watch events, line seen vs close, My tendencies, slip review data, share card bundle part.
Pure functions first, then the routes over real HTTP with server.Handler, a temporary data dir and fixture board records (no
network, no production data). Each flag at "0" = the unknown-route answer byte for byte and the earlier member bundle bytes."""
import http.client
import json
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

import distinct_api
import distinct_core as core
import server
import ui_v3
import whop_auth
import workspace_api
import workspace_books

ROOT = Path(__file__).resolve().parents[1]
NOW = time.time()


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")


def rec(oid, player, side, line, *, sport="cs2", platform="prizepicks", event="hltv:1", label="Alpha vs Bravo", team="Alpha", stat="kills",
        stat_label="Kills", period="maps12", period_label="Maps 1-2", grade="B+", p_over=0.4, p_under=0.6, start=NOW + 7200, role="Rifler",
        **scout):
    return {"sport": sport, "key": f"{sport}|{oid}", "event": {"id": event, "label": label, "start_utc": iso(start)},
            "player": {"name": player, "key": player.lower(), "team": team, "role": role},
            "market": {"stat": stat, "stat_label": stat_label, "period": period, "period_label": period_label, "line_type": "standard"},
            "offer": {"platform": platform, "platform_label": core.PLATFORM_LABEL.get(platform, platform), "offer_id": oid, "line": line, "revision": "r1"},
            "scout": dict({"side": side, "grade": grade, "p_over": p_over, "p_under": p_under}, **scout)}


def leg(r, side, line=None):
    return {"sport": r["sport"], "book": r["offer"]["platform"], "row_id": str(r["offer"]["offer_id"]), "side": side,
            "line": r["offer"]["line"] if line is None else line, "event_id": r["event"]["id"], "player_key": r["player"]["key"],
            "stat": r["market"]["stat"], "period": r["market"]["period"], "player": r["player"]["name"], "team": r["player"]["team"]}


class Table:
    """The slip_modes pair table's relation(): one FOR pair and one AGAINST pair."""

    def relation(self, a, b):
        names = {a["player"], b["player"]}
        if names == {"Ann", "Bo"}:
            return "for", {"rho": 0.2}
        if names == {"Ann", "Cy"}:
            return "against", {}
        return None, None


# ---------------------------------------------------------------------------------------------------------------- pure: slip

def test_slip_facts_balance_pairs_rechecks_and_strongest():
    a, b, c = rec("1", "Ann", "under", 25.5, p_under=0.661), rec("2", "Bo", "under", 20.5, grade="B", p_under=0.58), rec("3", "Cy", "over", 30.5, team="Bravo")
    d = rec("4", "Di", "under", 18.5, event="hltv:2", label="Gamma vs Delta", team="Gamma", grade=None, p_under=0.54)
    moved = dict(a, offer=dict(a["offer"], line=24.5))
    board = core.Board([moved, b, c, d])
    legs = [leg(a, "under", 25.5), leg(b, "under"), leg(c, "under"), leg(d, "under")]
    f = core.slip_facts(legs, {"cs2": board}, Table(), now=NOW)
    texts = [x["text"] for x in f["balance"]]
    assert "3 Unders in one match (Alpha vs Bravo)." in texts
    assert "All 4 legs are Unders across 2 matches." in texts
    assert "2 legs from one team (Alpha)." in texts
    assert "1 of 4 legs is against Grader's side." in texts            # Cy: Grader's side is Over
    kinds = {tuple(p["legs"]): p["kind"] for p in f["pairs"]}
    assert kinds[(0, 1)] == "for" and kinds[(0, 2)] == "against" and kinds[(1, 2)] == "none"
    assert [r["state"] for r in f["rechecks"]] == ["moved"]
    assert f["rechecks"][0]["text"] == "Ann Under 25.5: line now 24.5 · Grader B+ Under · 66.1%."
    assert f["strongest"]["leg"] == 0 and "66.1%" in f["strongest"]["text"]
    assert f["legs"][3]["read"] == "Lean Under · 54.0%"                 # below a letter: Lean, never "No bet"
    assert f["summary"][0] == "4 legs across 2 matches · Grader's side on 3 of 4."
    assert core.copy_problems(f) == []


def test_slip_facts_gone_started_unknown_and_withheld():
    a = rec("1", "Ann", "under", 25.5)
    s = rec("2", "Bo", "over", 10.5, start=NOW - 60)
    w = rec("3", "Cy", "under", 5.5, chance_withheld=True)
    board = core.Board([s, w])
    f = core.slip_facts([leg(a, "under"), leg(s, "over"), leg(w, "under"), dict(leg(a, "over"), sport="lol")],
                        {"cs2": board, "lol": None}, None, now=NOW, feeds_ok=lambda sport, book: True)
    assert [x["state"] for x in f["legs"]] == ["gone", "started", "same", "unknown"]
    assert f["legs"][2]["chance"] is None and f["legs"][2]["read"] == "Under"     # a held line prints no %
    assert [r["state"] for r in f["rechecks"]] == ["gone", "started"]            # no board read: nothing said
    assert f["pairs"] == [] or all(p["kind"] != "for" for p in f["pairs"])
    assert core.copy_problems(f) == []
    # review-1220 (MINOR 5): a missing row is "gone" only while that app's feed is fresh and ok; otherwise nothing is said
    for ok in (None, lambda sport, book: False):
        f = core.slip_facts([leg(a, "under"), leg(w, "under")], {"cs2": board}, None, now=NOW, feeds_ok=ok)
        assert f["legs"][0]["state"] == "unknown" and f["rechecks"] == []


def test_unknown_leg_is_never_called_unchanged_or_unpaired_and_genie_is_free():
    """review-1220 MAJOR 2: with a leg whose board could not be read, no "as you added it" / "no shared match" sentence, and the
    Genie's "what changed" answer is unmatched (nothing charged)."""
    a, b = rec("1", "Ann", "under", 25.5), rec("2", "Bo", "under", 20.5)
    lol = dict(leg(a, "over"), sport="lol", row_id="77", player="Lee", player_key="lee", event_id="lol:1")
    f = core.slip_facts([leg(a, "under"), lol], {"cs2": core.Board([a, b]), "lol": None}, None, now=NOW)
    assert f["unresolved"] == 1 and f["rechecks"] == [] and f["notes"]["rechecks"] is None
    assert f["notes"]["pairs"] == "No measured pair among these legs."
    assert all("as you added" not in x for x in json.dumps(f).split('"'))
    for q in ("What changed since I added them?", "Which leg does Grader like most?"):
        out = core.genie_slip(f, q)
        assert not out["matched"], (q, out)
    # every leg read and unchanged: the true sentences come back
    f = core.slip_facts([leg(a, "under"), leg(b, "under")], {"cs2": core.Board([a, b])}, None, now=NOW)
    assert f["unresolved"] == 0 and f["notes"]["rechecks"] == "All 2 lines are as you added them."
    out = core.genie_slip(f, "What changed since I added them?")
    assert out["matched"] and out["sentences"] == ["All 2 lines are as you added them."]


def test_goblin_leg_without_line_type_never_resolves_to_the_standard_row():
    """review-1220 MINOR 5: the hub may not know a leg's line type; a goblin leg whose offer id changed is looked up across every
    line type, an ambiguous market says nothing, and the standard row is never taken for it."""
    gob = rec("1", "Ann", "over", 20.5)
    gob["market"] = dict(gob["market"], line_type="goblin")
    std = rec("2", "Ann", "under", 25.5)
    new_gob = dict(gob, offer=dict(gob["offer"], offer_id="9"))                        # same goblin line, new offer id
    l = leg(gob, "over")
    f = core.slip_facts([l, leg(std, "under")], {"cs2": core.Board([new_gob, std])}, None, now=NOW, feeds_ok=lambda s, b: True)
    assert f["legs"][0]["state"] == "same" and f["legs"][0]["line_now"] == 20.5
    moved_gob = dict(gob, offer=dict(gob["offer"], offer_id="9", line=19.5))          # goblin moved: two line types, none at 20.5
    f = core.slip_facts([l, leg(std, "under")], {"cs2": core.Board([moved_gob, std])}, None, now=NOW, feeds_ok=lambda s, b: True)
    assert f["legs"][0]["state"] == "unknown" and f["rechecks"] == []                # never "no longer lists", never the standard row
    f = core.slip_facts([dict(l, line_type="goblin"), leg(std, "under")], {"cs2": core.Board([moved_gob, std])}, None, now=NOW,
                        feeds_ok=lambda s, b: True)
    assert f["legs"][0]["state"] == "moved" and f["legs"][0]["line_now"] == 19.5     # with its line type: the goblin row


def test_identity_finds_a_new_offer_id_after_a_line_move():
    a = rec("1", "Ann", "under", 25.5)
    new = dict(a, offer=dict(a["offer"], offer_id="9", line=24.5))
    f = core.slip_facts([leg(a, "under"), leg(rec("2", "Bo", "under", 20.5), "under")], {"cs2": core.Board([new])}, None, now=NOW)
    assert f["legs"][0]["state"] == "moved" and f["legs"][0]["line_now"] == 24.5


def test_genie_slip_answers_from_facts_and_checks_numbers(monkeypatch):
    a, b = rec("1", "Ann", "under", 25.5, p_under=0.661), rec("2", "Bo", "under", 20.5)
    f = core.slip_facts([leg(a, "under"), leg(b, "under")], {"cs2": core.Board([a, b])}, Table(), now=NOW)
    out = core.genie_slip(f, "Why do these legs go together?")
    assert out["matched"] and out["topics"] == ["pairs"] and out["removed_numbers"] == 0
    out = core.genie_slip(f, "Which leg does Grader like most?", persona=True)
    assert out["matched"] and "66.1%" in out["sentences"][0] and out["intro"].startswith("🧞")
    miss = core.genie_slip(f, "What is the weather?")
    assert not miss["matched"] and miss["suggestions"]
    # review-1220: an "against" pair and no "for" pair: the answer never also says there is no measured pair
    c = rec("3", "Cy", "over", 30.5)
    f2 = core.slip_facts([leg(a, "under"), leg(c, "over")], {"cs2": core.Board([a, c])}, Table(), now=NOW)
    out = core.genie_slip(f2, "Why do these legs go together?")
    assert out["matched"] and not any("No measured pair" in x for x in out["sentences"]) and "pulling against" in " ".join(out["sentences"])
    import workspace_genie
    kept, removed = workspace_genie.verify(["Ann Under 25.5 at 99.9%."], workspace_genie.allowed_numbers(f))
    assert kept == [] and removed == 1                                         # the same check drops a number the facts do not hold


def _two(chances=(0.642, 0.541), events=("m1", "m2"), sides=("over", "under"), **kw):
    legs = [{"i": i, "player": p, "sport": "cs2", "side": s, "line": ln, "line_now": ln, "stat_label": "Kills", "state": "same", "chance": c, "on_side": True,
             "grader_side": s, "event": ev, "event_label": "Alpha vs Bravo", "read": f"{g} {s.title()} · {c * 100:.1f}%"}
            for i, (p, s, ln, c, ev, g) in enumerate(zip(("ZywOo", "ropz"), sides, (36.5, 32.5), chances, events, ("A", "Lean")))]
    return {"version": core.VERSION, "legs": legs, "balance": [], "pairs": [], "rechecks": [], "unresolved": 0, "notes": {"pairs": None, "rechecks": None},
            "summary": ["2 legs across 2 matches · Grader's side on 2 of 2.", "All 2 lines are as you added them."],
            "strongest": {"leg": 0, "text": "Grader's strongest leg here: ZywOo Over 36.5 Kills · A Over · 64.2%."}, **kw}


def test_slip_genie_weakest_and_overview():
    """Gemini's rules from 9ed77430: the lowest chance among the legs, and the slip as a whole."""
    f = _two()
    for q in ("Which leg is weakest?", "which pick is weakest", "what should I drop", "which one would you swap"):
        out = core.genie_slip(f, q)
        assert out["matched"] and out["topics"] == ["weakest"] and out["removed_numbers"] == 0, q
        assert out["sentences"] == ["Lowest-chance leg here: ropz Under 32.5 Kills · Lean Under · 54.1%."]
    out = core.genie_slip(f, "Give me a breakdown of this slip")
    assert out["matched"] and out["removed_numbers"] == 0 and "ZywOo" in " ".join(out["sentences"]) and "ropz" in " ".join(out["sentences"])
    assert not core.genie_slip(dict(f, unresolved=1), "which pick is weakest")["matched"]          # an unread leg could be the weakest


def test_the_weakest_leg_is_the_one_grader_is_most_against():
    def leg(i, side, g_side, chance):                                          # the chance printed is Grader's side's
        return {"i": i, "player": f"P{i}", "side": side, "grader_side": g_side, "on_side": side == g_side, "chance": chance, "state": "same", "line": 20.5, "stat_label": "Points", "read": "x"}
    a52, b75, c60 = leg(0, "over", "under", .52), leg(1, "over", "under", .75), leg(2, "under", "under", .60)
    for legs, want in (([a52, b75, c60], 1), ([b75, a52], 1), ([a52, c60], 0), ([c60, leg(3, "over", "over", .55)], 3), ([leg(4, "over", "under", None), leg(5, "over", "over", .505)], 5)):
        assert core.weakest_leg({"legs": legs})["leg"] == want
    assert core.weakest_leg({"legs": [leg(4, "over", "under", None), leg(6, "over", "over", None)]}) is None


def test_slip_genie_names_who_shares_a_match():
    q = "are any in the same game"
    assert core.genie_slip(_two(), q)["sentences"] == ["No two picks on this slip are in the same match."]
    out = core.genie_slip(_two(events=("m1", "m1")), q, persona=True)
    assert out["topics"] == ["same_match"] and out["sentences"] == ["ZywOo and ropz are in the same match (Alpha vs Bravo)."] and out["intro"]
    assert not core.genie_slip(_two(unresolved=1), q)["matched"] and not core.genie_slip(_two(events=("m1", None)), q)["matched"]     # not known: not said
    a, b = rec("1", "Ann", "under", 25.5), rec("2", "Bo", "under", 20.5)
    f = core.slip_facts([leg(a, "under"), leg(b, "under")], {"cs2": core.Board([a, b])}, None, now=NOW)
    assert core.genie_slip(f, q)["sentences"] == ["Ann and Bo are in the same match (Alpha vs Bravo)."]


def test_slip_genie_words_count_from_their_start():
    assert core.genie_topics("which one should I remove") == ["weakest"]                 # not "move"
    assert core.genie_topics("is it close") == [] and core.genie_topics("any changes?") == ["changed"]
    assert core.genie_topics("two from the same team?") == ["risk"]
    assert set(core.GENIE_ABOUT) == {n for n, _ in core.GENIE_TOPICS} == set(core.GENIE_OPEN)
    assert core.genie_slip(_two(), "hm", topics=["weakest", "nope"])["topics"] == ["weakest"] and not core.genie_slip(_two(), "weakest", topics=[])["matched"]
    assert core.copy_problems([core.genie_slip(_two(), n, topics=[n]) for n in core.GENIE_ABOUT]) == []


# ---------------------------------------------------------------------------------------------------------------- pure: watch

def receipt(rid, r, side, line, scout_side, start=None):
    return {"receipt_id": rid, "sport": r["sport"], "platform": r["offer"]["platform"], "row_id": str(r["offer"]["offer_id"]), "side": side,
            "line": line, "line_type": "standard", "start_utc": iso(start or NOW + 3600), "tracked_at": iso(NOW - 600), "scout_side": scout_side,
            "player": r["player"]["name"], "stat_label": r["market"]["stat_label"], "period_label": r["market"]["period_label"],
            "matchup": r["event"]["label"]}


def test_watch_events_line_moved_side_flipped_pulled_and_quiet_cases():
    a = rec("1", "Ann", "under", 24.5, p_under=0.661)
    b = rec("2", "Bo", "over", 20.5, p_over=0.573)                 # tracked when Grader's side was Under
    gone = rec("3", "Cy", "under", 30.5)
    held = rec("4", "Di", "over", 12.5, chance_withheld=True)
    board = core.Board([a, b, held])
    rs = [receipt("r1", a, "under", 25.5, "under"), receipt("r2", b, "under", 20.5, "under"), receipt("r3", gone, "under", 30.5, "under"),
          receipt("r4", held, "under", 12.5, "under"), receipt("r5", a, "under", 25.5, "under", start=NOW - 5)]
    ok = lambda s, p: True
    evs = core.watch_events(rs, {"cs2": board}, now=NOW, feeds_ok=ok)
    by = {(e["receipt_id"], e["kind"]) for e in evs}
    assert by == {("r1", "line_moved"), ("r2", "side_flipped"), ("r3", "pulled")}
    e1 = next(e for e in evs if e["kind"] == "line_moved")
    assert e1["text"] == "Your Under 25.5 Ann Kills: line now 24.5 · Grader B+ Under · 66.1%." and e1["chance"] == 0.661
    assert e1["id"] == core.event_id("r1", "line_moved", "24.5")                 # stable for that change
    e2 = next(e for e in evs if e["kind"] == "side_flipped")
    assert "Grader's side is now Over at 20.5" in e2["text"] and "57.3%" in e2["text"]
    # a feed that is not fresh: a missing line is never called pulled
    evs = core.watch_events(rs, {"cs2": board}, now=NOW, feeds_ok=lambda s, p: False)
    assert ("r3", "pulled") not in {(e["receipt_id"], e["kind"]) for e in evs}
    # no board for the sport: nothing at all
    assert core.watch_events(rs, {"cs2": None}, now=NOW, feeds_ok=ok) == []
    # the app lists no other line of that match: not called pulled either
    only = core.Board([rec("9", "Zed", "under", 1.5, label="Other vs Match")])
    assert core.watch_events([receipt("r3", gone, "under", 30.5, "under")], {"cs2": only}, now=NOW, feeds_ok=ok) == []
    assert core.copy_problems(evs) == []


# ---------------------------------------------------------------------------------------------------------------- pure: my picks

def test_close_rel_summary_and_tendencies():
    assert core.close_rel("over", 24.5, 25.5) == "better" and core.close_rel("under", 24.5, 25.5) == "worse"
    assert core.close_rel("under", 25.5, 25.5) == "same" and core.close_rel("over", None, 25.5) is None
    s = core.close_summary([{"rel": "better"}, {"rel": "better"}, {"rel": "worse"}, {"rel": "same"}, {"rel": None}])
    assert s["text"] == "Of 4 tracked legs with a saved closing line: 2 at a better line than the close, 1 the same, 1 worse."
    assert core.close_summary([]) is None
    rows = ([{"sport": "cs2", "side": "over", "scout_side": "under", "stat_label": "Kills", "period_label": "Maps 1-2"}] * 3
            + [{"sport": "cs2", "side": "over", "scout_side": "over", "stat_label": "Kills", "period_label": "Maps 1-2"}]
            + [{"sport": "nba", "side": "under", "scout_side": "under", "stat_label": "Points", "period_label": "Game"}])
    t = core.tendencies(rows)
    texts = [x["text"] for x in t["lines"]]
    assert "You track Overs 80% of the time (4 of 5)." in texts
    assert "Grader's side was Under on 3 of the 4 Overs you tracked." in texts
    assert "You tracked Grader's side on 2 of 5 picks." in texts
    assert "Most tracked: CS2 Kills Maps 1-2 (4 picks)." in texts
    assert core.tendencies([]) is None
    assert core.copy_problems(t) == [] and core.copy_problems(s) == []
    assert "hit" not in json.dumps(t).lower()                                  # no outcome is read or printed


# ---------------------------------------------------------------------------------------------------------------- routes over HTTP

FLAGS = ("SCOUT_WB_SLIP_CHECK", "SCOUT_WB_GENIE_SLIP", "SCOUT_WB_TRACK_WATCH", "SCOUT_WB_MYPICKS", "SCOUT_WB_SHARE_CARD")


@pytest.fixture
def srv(monkeypatch, tmp_path):
    for k in ("REQUIRE_WHOP", "RENDER", "RAILWAY_ENVIRONMENT", "RAILWAY_ENVIRONMENT_NAME", "SCOUT_UPGRADE", "SPORTS_UI", "SCOUT_WB_POLISH") + FLAGS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SCOUT_GENIE", "1")
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(whop_auth, "enabled", lambda: True)
    monkeypatch.setattr(whop_auth, "session", lambda v: {"user": v[5:], "name": "Sam Kim", "ok": True} if v and v.startswith("good-") else None)
    monkeypatch.setattr(whop_auth, "cookie_valid", lambda v: bool(v and v.startswith("good-")))
    for name, val in (("_RESULTS", {}), ("_INFLIGHT", {}), ("_ENC_LOCKS", {}), ("_RES_BYTES", [0, 0.0])):
        monkeypatch.setattr(server, name, val)
    workspace_api.reset()
    distinct_api.reset()
    board = {"recs": [], "snap": {"at": time.time(), "feeds": {"prizepicks": {"state": "ok"}, "underdog": {"state": "ok"}}}}
    monkeypatch.setattr(workspace_books, "records", lambda srv_, sport: (board["recs"], board["snap"]) if sport == "cs2" else (None, None))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield {"port": httpd.server_address[1], "base": f"http://127.0.0.1:{httpd.server_address[1]}", "board": board}
    httpd.shutdown()
    httpd.server_close()
    workspace_api.reset()
    distinct_api.reset()


def req(s, method, path, body=None, user="u1", expected=None):
    c = http.client.HTTPConnection("127.0.0.1", s["port"], timeout=30)
    h = {"Origin": s["base"]}
    if expected is not None:
        h["X-Upgrade-Member"] = expected
    if user:
        h["Cookie"] = f"{whop_auth.COOKIE}=good-{user}"
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    c.request(method, "/api/upgrade/" + path, body=data, headers=h)
    r = c.getresponse()
    raw = r.read()
    c.close()
    try:
        return r.status, json.loads(raw), raw
    except ValueError:
        return r.status, None, raw


def wire(l, i):
    return dict(l, id=f"leg-{i}")


def seed(member_user, rows):
    """Receipts as Track writes them (one writer op), for member good-<member_user>."""
    st = workspace_api.store()
    m = workspace_api.member_key(f"whop:{member_user}")

    def op(con):
        for i, (rid, r, side, line, scout_side, start, tracked) in enumerate(rows):
            sid = "sl-" + rid
            con.execute("INSERT INTO slips(slip_id, member, tracked_at, platform, entry_type, sports, legs, rules_version, checks, scratch) "
                        "VALUES(?,?,?,?,?,?,?,?,?,0)", (sid, m, tracked, r["offer"]["platform"], "power", '["cs2"]', 1, "r1",
                                                       json.dumps({"checked_at": tracked, "fails": []})))
            payload = {"player": r["player"]["name"], "stat_label": r["market"]["stat_label"], "period_label": r["market"]["period_label"],
                       "matchup": r["event"]["label"], "scout_side": scout_side, "displayed_p": 0.6, "platform_label": "PrizePicks"}
            con.execute("INSERT INTO receipts(receipt_id, member, slip_id, leg_no, tracked_at, sport, platform, row_id, offer_rev, side, line, "
                        "line_type, pick_id, forecast_id, match_slug, match_id, match_key, nick, prop, scope, start_utc, model_version, scratch, payload, settle_key) "
                        "VALUES(?,?,?,0,?,'cs2',?,?,'r1',?,?,'standard',?,'f','ms',NULL,'mk1',?,'kills','12',?,'perf',0,?,NULL)",
                        (rid, m, sid, tracked, r["offer"]["platform"], str(r["offer"]["offer_id"]), side, line, 5000 + i, r["player"]["key"],
                         iso(start), json.dumps(payload)))
        st._bump(con, m)
    st.submit(op, wait=30)
    return m


def test_routes_flag_off_are_the_unknown_route_answer(srv, monkeypatch):
    unknown_get = req(srv, "GET", "no-such-route")
    unknown_post = req(srv, "POST", "no-such-route", {"legs": []})
    for flag, method, path in (("SCOUT_WB_SLIP_CHECK", "POST", "slip-explain"), ("SCOUT_WB_GENIE_SLIP", "POST", "genie-slip"),
                               ("SCOUT_WB_TRACK_WATCH", "GET", "pick-events"), ("SCOUT_WB_MYPICKS", "GET", "my-review")):
        monkeypatch.setenv(flag, "0")
        got = req(srv, method, path, {"legs": []} if method == "POST" else None)
        want = unknown_post if method == "POST" else unknown_get
        assert got[0] == want[0] and got[2] == want[2], (flag, got[:2])
        monkeypatch.delenv(flag)
    monkeypatch.setenv("SCOUT_WB_SHARE_CARD", "0")                              # each answer says which parts the page may show
    a, b = rec("1", "Ann", "under", 25.5), rec("2", "Bo", "under", 20.5)
    srv["board"]["recs"] = [a, b]
    _, doc, _ = req(srv, "POST", "slip-explain", {"legs": [wire(leg(a, "under"), 0), wire(leg(b, "under"), 1)]})
    assert doc["features"]["share_card"] is False and doc["features"]["genie_slip"] is True
    monkeypatch.delenv("SCOUT_WB_SHARE_CARD")
    monkeypatch.setenv("SCOUT_GENIE", "0")                                     # the slip Genie needs the Genie itself
    assert req(srv, "POST", "genie-slip", {"legs": []})[2] == unknown_post[2]
    assert req(srv, "GET", "pick-events", user=None)[0] in (401, 404)          # signed out: never an answer


def test_private_reads_and_slip_checks_follow_the_cookie_not_a_stale_tab(srv):
    old, current = (workspace_api.member_key("whop:" + user) for user in ("u1", "u2"))
    a, b = rec("1", "Ann", "under", 25.5), rec("2", "Bo", "under", 20.5)
    srv["board"]["recs"] = [a, b]
    legs = [wire(leg(a, "under"), 0), wire(leg(b, "under"), 1)]
    for path, body in (("pick-events", None), ("my-review", None), ("slip-explain", {"legs": legs}),
                       ("genie-slip", {"legs": legs, "question": "Which leg does Grader like most?"})):
        method = "POST" if body else "GET"
        assert req(srv, method, path, body, user=None, expected=current)[0] in (401, 403, 404)
        assert req(srv, method, path, body, user="u2", expected=old)[:2] == (409, {"error": "account_changed"})
        status, doc, _ = req(srv, method, path, body, user="u2", expected=current)
        assert status == 200, doc
        if path == "genie-slip":
            assert doc["quota"]["questions_used"] == 1   # the refusal spent no question
        # Old clients have only the login cookie. A newly cached answer remains guarded.
        assert req(srv, method, path, body, user="u1")[0] == 200
        assert req(srv, method, path, body, user="u2", expected=old)[0] == 409


def test_slip_explain_and_genie_slip_over_http(srv):
    a, b = rec("1", "Ann", "under", 25.5, p_under=0.661), rec("2", "Bo", "under", 20.5)
    srv["board"]["recs"] = [a, b]
    legs = [wire(leg(a, "under"), 0), wire(leg(b, "under"), 1)]
    st, doc, _ = req(srv, "POST", "slip-explain", {"legs": legs})
    assert st == 200, doc
    assert doc["summary"][0] == "2 legs across 1 match · Grader's side on 2 of 2."
    assert "2 Unders in one match (Alpha vs Bravo)." in [x["text"] for x in doc["balance"]]
    assert core.copy_problems(doc) == []
    assert doc["features"]["genie_slip"] is True and doc["features"]["share_card"] is True
    st2, doc2, _ = req(srv, "POST", "slip-explain", {"legs": legs}, user="u2")      # another member, same slip: the kept answer
    assert st2 == 200 and doc2 == doc
    # a leg the board no longer lists is described from the member's own words: another member's words never come back
    srv["board"]["recs"] = [b]
    mine = [dict(legs[0], player="Ann"), legs[1]]
    theirs = [dict(legs[0], player="Someone Else"), legs[1]]
    _, d1, _ = req(srv, "POST", "slip-explain", {"legs": mine}, user="u3")
    _, d2, _ = req(srv, "POST", "slip-explain", {"legs": theirs}, user="u4")
    assert "Ann" in json.dumps(d1) and "Someone Else" not in json.dumps(d1)
    assert "Someone Else" in json.dumps(d2) and "Ann Under" not in json.dumps(d2)
    srv["board"]["recs"] = [a, b]
    assert req(srv, "POST", "slip-explain", {"legs": [{"bad": 1}]})[0] == 400
    st, g, _ = req(srv, "POST", "genie-slip", {"legs": legs, "question": "Which leg does Grader like most?"})
    assert st == 200 and g["matched"] and g["quota"]["questions_used"] == 1
    st, g, _ = req(srv, "POST", "genie-slip", {"legs": legs, "question": "What is the weather?"})
    assert st == 200 and not g["matched"] and g["quota"]["questions_used"] == 1      # unmatched: free


def test_a_slip_question_goes_to_google_only_when_our_words_have_nothing_and_after_allow(srv, monkeypatch):
    import genie_ai
    from tests.genie_stub import Stub, http_bytes, topics, wait_free
    google = Stub().install(monkeypatch)
    google.reply = lambda c, r: c.sendall(http_bytes(topics("weakest", "He is hurt")))
    a, b = rec("1", "Ann", "under", 25.5, p_under=0.661), rec("2", "Bo", "under", 20.5, p_under=0.58)
    srv["board"]["recs"] = [a, b]
    legs = [wire(leg(a, "under"), 0), wire(leg(b, "under"), 1)]

    def ask(q, user="u1", **kw):
        return req(srv, "POST", "genie-slip", dict({"legs": legs, "question": q}, **kw), user=user)[:2]
    try:
        st, own = ask("which pick is weakest", ask_first=True)                              # our own words: no panel, no call
        assert st == 200 and own["matched"] and own["ai_permission"] == "ask" and "Bo" in own["sentences"][0] and not google.requests
        odd = "whos gonna let me down"
        assert ask(odd, ask_first=True) == (200, {"ai_permission": "ask"})
        st, out = ask(odd)                                                                  # a page from before this: the help text
        assert st == 200 and not out["matched"] and not google.requests
        assert ask(odd, ai_permission="yes")[0] == 400
        st, out = ask(odd, ai_permission=False)
        assert not out["matched"] and out["ai_permission"] == "no" and not google.requests
        st, out = ask(odd, ai_permission=True)
        assert st == 200 and out["topics"] == ["weakest"] and out["sentences"] == own["sentences"] and out["quota"]["questions_used"] == 2
        sent = json.dumps(google.requests)
        assert len(google.requests) == 1 and odd in sent and not any(w in sent for w in ("Ann", "Bo ", "25.5", "20.5", "58.0", "Alpha", "Kills", "u1", "wm-"))
        google.reply = lambda c, r: c.sendall(http_bytes(topics("off_topic")))
        st, out = ask("when was messi born")
        assert not out["matched"] and out["quota"]["questions_used"] == 2                   # free
        google.reply = lambda c, r: c.sendall(http_bytes(b"{}", 500))
        assert ask("hmmm")[1]["matched"] is False
        n = len(google.requests)
        monkeypatch.setenv("SCOUT_LAUNCH_OFF", "genieall")                                  # as before all this
        st, out = ask("another odd one", ask_first=True)
        assert st == 200 and "ai_permission" not in out and not out["matched"] and len(google.requests) == n
        monkeypatch.delenv("SCOUT_LAUNCH_OFF")
        monkeypatch.setenv("SCOUT_GENIE_DAILY", "2")
        assert ask("one more odd one")[0] == 429 and len(google.requests) == n              # none left: no paid call
    finally:
        google.close()
        wait_free()
        genie_ai.reset()


def test_slip_explain_follows_the_board_and_never_keeps_a_blip(srv, monkeypatch):
    """review-1220 MAJOR 1: the shared answer is keyed on the board read in this request (a generation, not id()), so a new board
    body shows without any other route rebuilding it; a board read that failed is answered and never kept."""
    a, b = rec("1", "Ann", "under", 25.5), rec("2", "Bo", "under", 20.5)
    srv["board"]["recs"] = [a, b]
    legs = [wire(leg(a, "under"), 0), wire(leg(b, "under"), 1)]
    for _ in range(2):
        st, doc, _ = req(srv, "POST", "slip-explain", {"legs": legs})
        assert st == 200 and doc["legs"][0]["state"] == "same"
    srv["board"]["recs"] = [dict(a, offer=dict(a["offer"], line=24.5)), b]             # the app moved Ann's line; nothing else ran
    st, doc, _ = req(srv, "POST", "slip-explain", {"legs": legs}, user="u2")
    assert st == 200 and doc["legs"][0]["state"] == "moved" and doc["legs"][0]["line_now"] == 24.5
    # a board blip: answered with nothing said about those legs, and the next request reads the board again
    real = workspace_books.records
    calls = {"n": 0}

    def flaky(srv_, sport):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("blip")
        return real(srv_, sport)
    monkeypatch.setattr(workspace_books, "records", flaky)
    srv["board"]["recs"] = [a, b]
    st, doc, _ = req(srv, "POST", "slip-explain", {"legs": legs}, user="u3")
    assert st == 200 and [x["state"] for x in doc["legs"]] == ["unknown", "unknown"]
    assert "as you added" not in json.dumps(doc) and doc["notes"]["rechecks"] is None
    st, doc, _ = req(srv, "POST", "slip-explain", {"legs": legs}, user="u4")
    assert st == 200 and [x["state"] for x in doc["legs"]] == ["same", "same"]          # the blip answer was not kept
    # the Genie is not charged for a slip it cannot read
    calls["n"] = 0
    st, g, _ = req(srv, "POST", "genie-slip", {"legs": legs, "question": "What changed since I added them?"}, user="u5")
    assert st == 200 and not g["matched"] and g["quota"]["questions_used"] == 0


def test_feeds_ok_reads_the_live_snapshot_shape():
    """review-1220: _feeds_ok against the shape every board snapshot carries (workspace_api._SNAP / the sports and LoL adapters:
    a numeric build time `at`, feeds {book: {state, at ISO, error}}): fresh + ok only."""
    now = time.time()
    snap = {"at": now - 30, "body": "{}", "feeds": {"prizepicks": {"state": "ok", "at": iso(now - 30), "error": None},
                                                    "underdog": {"state": "failed", "at": iso(now - 900), "error": "x"}}}
    ok = distinct_api._feeds_ok({"cs2": snap, "lol": dict(snap, at=now - 900)}, now)
    assert ok("cs2", "prizepicks") is True and not ok("cs2", "underdog") and not ok("lol", "prizepicks") and not ok("nba", "prizepicks")


def test_board_generation_never_repeats(srv):
    """review-1220 MAJOR 1: a new board body always gets a new generation (id() of a freed list can come back)."""
    gens = set()
    for i in range(50):
        srv["board"]["recs"] = [rec(str(i), "Ann", "under", 25.5)]
        gens.add(distinct_api.board(None, "cs2", gen=True)[2])
    assert len(gens) == 50
    distinct_api.reset()
    assert distinct_api.board(None, "cs2", gen=True)[2] not in gens                    # reset() never restarts the count


def test_pick_events_and_my_review_never_keep_a_failed_read(srv, monkeypatch):
    """review-1220 (advisor): pick-events with a board that could not be read, and my-review with a closing-line read that
    failed, are answered and not kept."""
    a = rec("1", "Ann", "under", 24.5, p_under=0.661)
    seed("u1", [("rc-1", a, "under", 25.5, "under", NOW + 3600, iso(NOW - 600)),
                ("rc-2", rec("7", "Old", "over", 10.5), "over", 10.5, "under", NOW - 7200, iso(NOW - 9000))])
    real = workspace_books.records
    monkeypatch.setattr(workspace_books, "records", lambda srv_, sport: (_ for _ in ()).throw(RuntimeError("blip")))
    st, doc, _ = req(srv, "GET", "pick-events")
    assert st == 200 and doc["events"] == []
    monkeypatch.setattr(workspace_books, "records", real)
    srv["board"]["recs"] = [a]
    st, doc, _ = req(srv, "GET", "pick-events")
    assert st == 200 and [e["kind"] for e in doc["events"]] == ["line_moved"]          # read again, not the kept blip
    import closing_lines as cl
    monkeypatch.setattr(cl, "enabled", lambda: True)
    monkeypatch.setattr(cl, "lookup_idents", lambda idents, **k: (_ for _ in ()).throw(RuntimeError("db down")))
    st, rv, _ = req(srv, "GET", "my-review")
    assert st == 200 and rv["close"] == {}
    monkeypatch.setattr(cl, "lookup_idents", lambda idents, **k: {i: {"open_line": 10.5, "line": 11.5, "lock_utc": None, "last_seen_at": None} for i in idents})
    st, rv, _ = req(srv, "GET", "my-review")
    assert st == 200 and rv["close"] == {"rc-2": {"close": 11.5, "rel": "better", "line_seen": 10.5}}


def test_share_card_follows_the_polish_flag_too(monkeypatch):
    """review-1220 MINOR 7: WAVE_B_SPEC names SCOUT_WB_POLISH for D-N9; either it or SCOUT_WB_SHARE_CARD at "0" turns Share off."""
    for f in FLAGS + ("SCOUT_WB_POLISH",):
        monkeypatch.delenv(f, raising=False)
    assert distinct_api.features()["share_card"] is True
    monkeypatch.setenv("SCOUT_WB_POLISH", "0")
    assert distinct_api.features()["share_card"] is False
    for f in FLAGS[:4]:
        monkeypatch.setenv(f, "0")
    assert distinct_api.any_on() is False                                       # nothing left on: the bundle is main's bytes


def test_pick_events_and_my_review_over_http(srv, monkeypatch):
    a = rec("1", "Ann", "under", 24.5, p_under=0.661)
    srv["board"]["recs"] = [a, rec("2", "Bo", "over", 20.5)]
    seed("u1", [("rc-1", a, "under", 25.5, "under", NOW + 3600, iso(NOW - 600)),
                ("rc-2", rec("7", "Old", "over", 10.5), "over", 10.5, "under", NOW - 7200, iso(NOW - 9000))])
    st, doc, _ = req(srv, "GET", "pick-events")
    assert st == 200, doc
    assert [(e["receipt_id"], e["kind"]) for e in doc["events"]] == [("rc-1", "line_moved")]
    assert doc["events"][0]["link"] == "/#/picks?receipt=rc-1" and doc["features"]["track_watch"] is True
    # line seen vs close: the started CS2 receipt against its saved close (closing_lines), and the tendencies
    import closing_lines as cl
    monkeypatch.setattr(cl, "enabled", lambda: True)
    monkeypatch.setattr(cl, "lookup_idents", lambda idents, **k: {i: {"open_line": 10.5, "line": 11.5, "lock_utc": None, "last_seen_at": None} for i in idents})
    st, rv, _ = req(srv, "GET", "my-review")
    assert st == 200, rv
    assert rv["close"] == {"rc-2": {"close": 11.5, "rel": "better", "line_seen": 10.5}}
    assert rv["close_summary"]["better"] == 1 and rv["tendencies"]["picks"] == 2
    assert rv["slips"]["sl-rc-1"]["checked_at"]
    assert core.copy_problems(rv) == [] and core.copy_problems(doc) == []
    # the second read is the kept answer (no receipt read)
    monkeypatch.setattr(distinct_api, "review_for", lambda *a, **k: (_ for _ in ()).throw(AssertionError("read again")))
    assert req(srv, "GET", "my-review")[0] == 200
    # another member sees none of it
    st, other, _ = req(srv, "GET", "pick-events", user="u9")
    assert st == 200 and other["events"] == []


# ---------------------------------------------------------------------------------------------------------------- bundle + copy

def test_bundle_parts_follow_the_flags(monkeypatch):
    for f in FLAGS:
        monkeypatch.delenv(f, raising=False)
    js, css = ui_v3.bundle("member.js"), ui_v3.bundle("member.css")
    assert b"/* ---- web/v3/distinct.js */" in js and b"/* ---- web/v3/distinct.css */" in css
    for f in FLAGS:
        monkeypatch.setenv(f, "0")
    monkeypatch.setenv("SCOUT_BOOKS_ON_CARDS", "0")                            # bl-1222: its part comes last, behind its own switch
    monkeypatch.setenv("SCOUT_LIVE_LINES", "0")                        # live-1223: and so does the live-lines part
    monkeypatch.setenv("SCOUT_CARDS_1223", "0")                        # cards-1223: the phone card's sheet follows it as well
    monkeypatch.setenv("SCOUT_QOL_1223", "0")                          # qol-1223: so do the small helps
    monkeypatch.setenv("SCOUT_MY_SPORTS", "0")                         # my-sports-1223: and the sports sheet
    monkeypatch.setenv("SCOUT_TOOLS_NEW", "0")                         # tools-new-1224: and the door to Sheets and Compare
    monkeypatch.setenv("SCOUT_DELETE_ACCOUNT", "0")                    # delacct-1224: and the row "Delete account"
    monkeypatch.setenv("SCOUT_NOTIFY", "0")                            # notify-1227: and the notifications
    monkeypatch.setenv("SCOUT_APP_FEEL", "0")                                  # app-feel-1222: the installed app's parts too
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "genieall")                 # genieall-1225: and the typed requests
    off_js, off_css = ui_v3.bundle("member.js"), ui_v3.bundle("member.css")
    assert b"web/v3/distinct." not in off_js and b"web/v3/distinct." not in off_css
    parts = [p for p in ui_v3.BUNDLES["member.js"] if not (p in ui_v3.TOUR_PARTS and not ui_v3.tour_on())] if hasattr(ui_v3, "TOUR_PARTS") else ui_v3.BUNDLES["member.js"]
    want = b"\n;\n".join(b"/* ---- web/v3/" + p.encode() + b" */\n" + (ui_v3.V3 / p).read_bytes() for p in parts
                         if not (p in ("duos.css", "duos.js", "duo-card.js") and __import__("os").environ.get("SCOUT_CS2_COMPARE") == "0"))
    assert off_js == want                                                       # main's bytes with every flag at "0"
    node = shutil.which("node")
    if node:
        r = subprocess.run([node, "--check", "-"], input=js, capture_output=True, timeout=60)
        assert r.returncode == 0, r.stderr.decode()[:400]


def test_member_copy_in_the_page_files_is_clean():
    for name in ("distinct.js", "distinct.css"):
        text = (ROOT / "web" / "v3" / name).read_text(encoding="utf-8")
        strings = [s for s in __import__("re").findall(r"'((?:[^'\\]|\\.)*)'", text) if " " in s]
        bad = [s for s in strings if core.BANNED.search(s)]
        assert bad == [], bad[:5]
    for name in ("distinct_core.py", "distinct_api.py"):
        text = (ROOT / name).read_text(encoding="utf-8")
        member = [s for s in __import__("re").findall(r'f?"([^"\n]{12,})"', text) if not s.startswith(("SELECT", "json_extract")) and "|" not in s]
        assert [s for s in member if __import__("re").search(r"hit rate|win rate|\bprofit|no bet|unconfirmed|provisional|updating|may vary", s, __import__("re").I)] == []


def test_distinct_modules_import_no_lol_and_no_sports_package():
    code = ("import sys, distinct_core, distinct_api; "
            "bad = [m for m in sys.modules if m == 'lol' or m.startswith('lol.') or m == 'sports' or m.startswith('sports.')]; "
            "print(bad); sys.exit(1 if bad else 0)")
    r = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), capture_output=True, timeout=120)
    assert r.returncode == 0, r.stdout.decode() + r.stderr.decode()[-400:]
