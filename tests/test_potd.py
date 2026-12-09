"""potd-1 (owner 2026-12-09: "Add a POTD tab to each sport like how we post POTD's on x and TikTok").

- SCOUT_POTD off: the member pages are the same bytes and key, /upgrade/potd.js and /api/upgrade/potd are the unknown-route answer.
- On: the pages carry one script tag; the API answers the frozen picks of the sports the member sees.
- The rule: PrizePicks standard lines, a letter with a stake, the board's side offered, not started, that Central day; highest model
  estimate first; the first that passes the tracked-pick saved-forecast check (and posts.drafts for CS2) is frozen for the day and never
  moves with the board; the result comes from the pick log's settlement.
Fixture data only (tests/workspace_fixture.py, tests/workspace_other_fixture.py); no network, no production data."""
import http.client
import json
import shutil
import sqlite3
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import picklog
import posts
import potd
import server
import whop_auth
import workspace_api
from tests.test_workspace_all_sports import env  # noqa: F401
from tests.workspace_fixture import default_rows, iso

ROOT = Path(server.__file__).parent


@pytest.fixture
def on(env, monkeypatch):     # noqa: F811
    monkeypatch.setenv("SCOUT_UPGRADE", "1")
    monkeypatch.setattr(whop_auth, "cookie_valid", lambda v: bool(v and v.startswith("good-")))
    potd.reset()
    yield env
    potd.reset()


def http_get(fx, path, user="u1", headers=None):
    c = http.client.HTTPConnection("127.0.0.1", fx.port, timeout=60)
    h = {"Cookie": f"{whop_auth.COOKIE}=good-{user}"} if user else {}
    h.update(headers or {})
    c.request("GET", path, headers=h)
    r = c.getresponse()
    raw = r.read()
    c.close()
    return r.status, raw


def api(fx, user="u1"):
    st, raw = http_get(fx, "/api/upgrade/potd", user=user)
    return st, (json.loads(raw) if raw[:1] == b"{" else raw)


def soon_board(fx, hours=1):
    """The fixture board starting within the 2 h window (its first match in `hours`), rebuilt on the next read."""
    fx.rows[:] = default_rows(iso(datetime.now(timezone.utc) + timedelta(hours=hours)))
    server._RESULTS.clear()


# ---------------------------------------------------------------------------------------------------- flag off / on

def test_flag_off_pages_routes_and_api_are_as_before(on, monkeypatch):
    monkeypatch.delenv("SCOUT_POTD", raising=False)
    st, page = http_get(on, "/")
    assert st == 200 and b'data-upgrade="cs2"' in page
    assert b"potd" not in page.lower()
    assert http_get(on, "/upgrade/potd.js") == http_get(on, "/upgrade/nothing-here.js")
    st, doc = api(on)
    assert st == 404 and doc == {"error": "not found"}
    body = b"<html><head></head><body>x</body></html>"
    assert server.potd_page(("page",), body) == (("page",), body)
    assert server.potd_page(("page",), body)[1] is body
    st, me = http_get(on, "/api/upgrade/me")
    assert st == 200 and b"potd" not in me


def test_flag_on_page_script_route_and_api(on, monkeypatch):
    monkeypatch.setenv("SCOUT_POTD", "1")
    st, page = http_get(on, "/")
    assert st == 200 and page.count(b'<script src="/upgrade/potd.js" defer></script>') == 1
    assert page.index(b"/upgrade/potd.js") < page.rindex(b"</body>")
    st, js = http_get(on, "/upgrade/potd.js")
    assert st == 200 and b"scoutPotd" in js
    st, doc = api(on)
    assert st == 200 and doc["v"] == potd.VERSION and doc["rule"] == potd.RULE
    assert [s["sport"] for s in doc["sports"]][:1] == ["cs2"]
    assert all(s["today"] is None and s["recent"] == [] for s in doc["sports"])
    st, _ = http_get(on, "/api/upgrade/potd", user=None)
    assert st in (401, 403, 404)                             # signed out: never the picks


def test_flag_on_page_is_built_once_per_page_object(monkeypatch):
    monkeypatch.setenv("SCOUT_POTD", "1")
    server._POTD_MEMO.clear()
    body = b"<html><head></head><body>x</body></html>"
    k1, a = server.potd_page(("page", "index"), body)
    k2, b = server.potd_page(("page", "index"), body)
    assert a is b and k1 == k2 == ("page", "index", "potd")
    assert a == b'<html><head></head><body>x<script src="/upgrade/potd.js" defer></script></body></html>'


# ---------------------------------------------------------------------------------------------------- the rule on real board records

def rec(sport="nba", p=0.61, grade="B", units=0.5, units_model=0, book="prizepicks", lt="standard", side="over", start=None, **sc):
    start = start or iso(datetime.now(timezone.utc) + timedelta(hours=1))
    s = {"side": side, "p_side": p, "p_over": p if side == "over" else 1 - p, "p_under": p if side == "under" else 1 - p, "grade": grade, "units": units,
         "units_model": units_model, "hold": None, "projection": 3.4, "read_rev": "r-1", "validation": {"kind": "live" if sport == "cs2" else "research"}}
    s.update(sc)
    return {"sport": sport, "event": {"id": "e1", "label": "A at B", "start_utc": start, "lock_utc": start, "status": "scheduled"},
            "player": {"id": "pid", "key": "pk", "name": "Player One", "team": "A", "opponent": "B"},
            "market": {"stat": "assists", "stat_label": "Assists", "period": "full_game", "period_label": "Full game", "line_type": lt},
            "offer": {"platform": book, "offer_id": "o1", "revision": "v1", "line": 2.5, "over": {"offered": True}, "under": {"offered": True}},
            "scout": s, "state": {"kind": "ok"}}


def day_of(r):
    return potd.ct_day(potd._ts(r["event"]["start_utc"]))


@pytest.mark.parametrize("change,why", [
    ({"book": "underdog"}, "platform"), ({"lt": "goblin"}, "line_type"), ({"grade": "Lean"}, "grade"), ({"grade": None}, "grade"),
    ({"hold": {"short": "x"}}, "held"), ({"chance_withheld": True}, "held"), ({"letter_held": True}, "held"), ({"units": 0}, "stake"),
    ({"p": 0.96}, "chance")])
def test_exclusion_reasons(change, why):
    r = rec(**change)
    assert potd.exclusion("nba", r, datetime.now(timezone.utc), day_of(r)) == why


def test_sports_stake_is_the_shown_letter_stake_cs2_is_the_model_stake():
    now = datetime.now(timezone.utc)
    r = rec(units=0.5, units_model=0)                       # NBA / NFL / soccer: the model stake is 0 by construction
    assert potd.exclusion("nba", r, now, day_of(r)) is None
    c = rec(sport="cs2", grade="B", units=0.5, units_model=0.0)
    assert potd.exclusion("cs2", c, now, day_of(c)) == "stake"     # the ua-1 floor never makes a CS2 POTD (posts.py rule)
    c = rec(sport="cs2", grade="B", units=0.5, units_model=0.5)
    assert potd.exclusion("cs2", c, now, day_of(c)) is None


def test_started_and_other_day_are_out():
    now = datetime.now(timezone.utc)
    r = rec(start=iso(now - timedelta(minutes=5)))
    assert potd.exclusion("nba", r, now, day_of(r)) == "started"
    r = rec(start=iso(now + timedelta(hours=1)))
    other = (datetime.fromisoformat(day_of(r)) + timedelta(days=1)).date().isoformat()
    assert potd.exclusion("nba", r, now, other) == "day"


def test_rank_highest_estimate_then_earliest_start():
    now = datetime.now(timezone.utc)
    a = rec(p=0.62, start=iso(now + timedelta(hours=2)))
    b = rec(p=0.62, start=iso(now + timedelta(hours=1)))
    c = rec(p=0.66, start=iso(now + timedelta(hours=3)))
    d = rec(p=0.70, grade="Lean")
    day = day_of(a)
    same = [r for r in (a, b, c) if day_of(r) == day]
    got = [r for _, r in potd.ranked("nba", [(("prizepicks", str(i)), r) for i, r in enumerate((a, b, c, d))], now, day)]
    assert got == sorted(same, key=lambda r: (-r["scout"]["p_side"], r["event"]["start_utc"]))
    assert d not in got


def test_post_text_rules():
    p = {"player": "MarKE", "side": "under", "line": 29.5, "stat_label": "Kills", "period": "maps12", "period_label": "Maps 1-2", "grade": "B-",
         "p": 0.5704, "projection": 28.13, "read": "Projection 28.1 against the 29.5 line; biggest input: " + "x" * 300 + ".",
         "maps": ["Ancient", "Nuke"], "matchup": "Marsborne vs Voca", "start_utc": "2026-12-10T02:00:00+00:00"}
    t = potd.post_text(p)
    assert t.startswith("POTD: MarKE Under 29.5 Kills (Maps 1-2)\nMaps: Ancient / Nuke\nGrader: B- · 57.0% model estimate · proj 28.1")
    assert t.endswith(posts.FOOTER) and posts.x_len(t) <= posts.X_LIMIT
    assert "\nRead: Projection 28.1 against the 29.5 line.\n" in t      # too long for X: the projection half, never cut mid-thought
    assert "x" * 20 not in t
    p["read"] = "Projection 28.1 against the 29.5 line."
    t = potd.post_text(p)
    assert "Read: Projection 28.1 against the 29.5 line." in t and "hit rate" not in t.lower()
    assert "Wed 8 PM CT" in t


def test_read_line_uses_saved_inputs_only():
    r = rec()
    doc = {"grade_inputs": {"projection": 3.42, "factors": [
        {"label": "Expected minutes", "value": "24.5", "live": True, "effect": 3.0},
        {"label": "L10 hit rate", "value": "8/10", "live": True, "effect": 9.0},          # a hit rate is never a read
        {"label": "Opponent pace", "value": "101", "live": False, "effect": 12.0}]}}
    assert potd.read_line(r, doc) == "Projection 3.4 against the 2.5 line; biggest input: Expected minutes (24.5)."
    assert potd.read_line(r, None) == "Projection 3.4 against the 2.5 line."


# ---------------------------------------------------------------------------------------------------- freeze, never moves, settles

def test_cs2_pick_is_chosen_from_the_saved_forecast_frozen_and_settled(on, monkeypatch):
    monkeypatch.setenv("SCOUT_POTD", "1")
    soon_board(on, hours=1)
    now = datetime.now(timezone.utc)
    potd.tick(server, now)
    got = potd.picks("cs2")
    assert len(got) == 1, potd.STATUS
    p = got[0]
    # vargo PrizePicks 38.5 Over at 60.8% is the highest PrizePicks letter with a stake (the UD 61.2% copy is not PrizePicks)
    assert (p["player"], p["side"], p["line"], p["grade"], p["platform"]) == ("vargo", "over", 38.5, "B", "prizepicks")
    assert p["p"] == pytest.approx(0.608) and p["settle"]["kind"] == "picklog" and p["settle"]["pick_id"]
    assert p["day"] == potd.ct_day(potd._ts(p["start_utc"]))
    assert "model estimate" in p["post"] and p["post"].endswith(posts.FOOTER) and posts.x_len(p["post"]) <= 280
    # the board moves: the day's pick does not
    for r in on.rows:
        if r["id"] == "pp:7004":
            r.update(p=0.72, grade="A-", model_grade="A-")
        if r["id"] == "pp:7001":
            r.update(line=40.5, graded_line=40.5)
    server._RESULTS.clear()
    potd.tick(server, now + timedelta(minutes=5))
    assert potd.picks("cs2") == [p]
    # a member sees it (no X text); the doc is the frozen values
    st, doc = api(on)
    cs2 = next(s for s in doc["sports"] if s["sport"] == "cs2")
    assert st == 200 and cs2["today"]["player"] == "vargo" and cs2["today"]["line"] == 38.5 and "post" not in cs2["today"]
    assert cs2["today"]["result"] is None
    # settled in the pick log -> W, from the pick log's own rows
    con = sqlite3.connect(picklog.DB)
    con.execute("UPDATE picks SET status = 'settled', actual = 41, settled_at = ? WHERE id = ?", (iso(now), p["settle"]["pick_id"]))
    con.commit()
    con.close()
    potd.settle(server, "cs2", potd._ts(p["start_utc"]) + timedelta(hours=3))
    assert potd.picks("cs2")[0]["result"] == "hit"
    potd.reset()
    assert potd.sport_doc("cs2", False, now)["today"]["result"] == "W"
    assert json.loads(Path(potd.path()).read_text(encoding="utf-8"))["picks"]["cs2"][0]["result"] == "hit"


def test_no_window_no_pick(on, monkeypatch):
    monkeypatch.setenv("SCOUT_POTD", "1")
    soon_board(on, hours=6)                                     # first match in 6 h: the 2 h window is not open yet
    potd.tick(server, datetime.now(timezone.utc))
    assert potd.picks("cs2") == []


def test_a_line_without_a_saved_forecast_is_never_the_pick(on, monkeypatch):
    monkeypatch.setenv("SCOUT_POTD", "1")
    soon_board(on, hours=1)
    con = sqlite3.connect(picklog.DB)
    con.execute("DELETE FROM forecasts WHERE pick_id IN (SELECT id FROM picks WHERE book = 'prizepicks' AND player = 'vargo')")
    con.commit()
    con.close()
    potd.tick(server, datetime.now(timezone.utc))
    got = potd.picks("cs2")
    assert got and got[0]["player"] != "vargo"


def test_dota_never_has_a_pick():
    assert potd.exclusion("dota", dict(rec(sport="dota"), research_only=True), datetime.now(timezone.utc), "2026-12-09") == "grade"
    potd.tick_sport(None, "dota", datetime.now(timezone.utc))      # no read at all


# ---------------------------------------------------------------------------------------------------- the page script

def test_script_parses_and_says_no_banned_words():
    src = (ROOT / "web" / "upgrade-potd.js").read_text(encoding="utf-8")
    low = src.lower()
    for w in ("hit rate", "unconfirmed", "not betting advice", "pending", "line moved"):
        assert w not in low, w
    node = shutil.which("node")
    if node:
        r = subprocess.run([node, "--check", str(ROOT / "web" / "upgrade-potd.js")], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr


def test_post_keeps_a_read_with_a_real_long_factor_label_and_the_cards_team_order():
    r = rec(sport="cs2")
    r["offer"]["line"] = 12.0
    r["scout"]["projection"] = 10.94
    doc = {"grade_inputs": {"factors": [{"label": "Kills per round, adjusted for the opponents he faced", "value": "0.730", "live": True, "effect": 28.56}]}}
    p = {"player": "junior", "team": "Voca", "opponent": "Marsborne", "matchup": "Marsborne vs Voca", "side": "under", "line": 12.0,
         "stat_label": "Headshots", "period": "maps12", "period_label": "Maps 1-2", "grade": "B+", "p": 0.632, "projection": 10.94,
         "read": potd.read_line(r, doc), "maps": None, "start_utc": "2026-12-10T02:00:00+00:00"}
    t = potd.post_text(p)
    assert posts.x_len(t) <= posts.X_LIMIT and t.endswith(posts.FOOTER)
    assert "\nRead: Projection 10.9 against the 12 line" in t
    assert "Voca vs Marsborne" in t and "Marsborne vs Voca" not in t
