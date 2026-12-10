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


# ---------------------------------------------------------------------------------------------------- review fixes (potd-1 r2)

def board_of(*recs):
    """Index items for choose(): distinct offer ids, the given records in the given order."""
    out = []
    for i, r in enumerate(recs):
        r["offer"]["offer_id"] = f"o{i}"
        out.append((("prizepicks", f"o{i}"), r))
    return out


def fake_checks(monkeypatch, answers):
    """verify() answers by offer id ('ok' / 'no' / 'retry'); build_pick returns the chosen offer id. -> list of checked ids."""
    seen = []

    def verify(srv, sport, r, now, snap=None):
        oid = r["offer"]["offer_id"]
        seen.append(oid)
        return answers.get(oid, "no"), {"_x": {}}, None
    monkeypatch.setattr(potd, "verify", verify)
    monkeypatch.setattr(potd, "build_pick", lambda srv, sport, day, r, res, draft, now: {"offer_id": r["offer"]["offer_id"], "day": day})
    return seen


def test_a_check_that_could_not_answer_ends_the_pass_and_never_hands_the_day_to_a_lower_line(monkeypatch):
    potd.reset()
    now = datetime.now(timezone.utc)
    items = board_of(rec(p=0.70), rec(p=0.60))
    day = day_of(items[0][1])
    seen = fake_checks(monkeypatch, {"o0": "retry", "o1": "ok"})
    assert potd.choose(None, "nba", day, now, None, items) is None
    assert seen == ["o0"]                                   # the 60% line is never checked while the 70% one could not answer
    fake_checks(monkeypatch, {"o0": "ok", "o1": "ok"})
    assert potd.choose(None, "nba", day, now, None, items)["offer_id"] == "o0"


@pytest.mark.parametrize("probs,want", [
    ([{"code": "forecast_pending", "retry": True}], "retry"), ([{"code": "retry", "retry": True}], "retry"),
    ([{"code": "board_failed", "retry": True}], "retry"), ([{"code": "moved", "swap": True}], "retry"), ([{"code": "gone"}], "retry"),
    ([{"code": "display_mismatch", "swap": True}], "retry"), ([], "retry"),
    ([{"code": "no_forecast"}], "no"), ([{"code": "forecast_mismatch"}], "no"), ([{"code": "pick_closed"}], "no"), ([{"code": "side"}], "no")])
def test_failure_kinds(probs, want):
    assert potd.failure({"ok": False, "problems": probs, "current": None}) == want
    assert potd.failure(None) == "retry"


def test_gone_on_a_row_still_on_the_board_is_a_lasting_no():
    """NBA / NFL: a sports-service refusal without its own code (or "not_pickem") reads as "gone" while the row is still in the
    snapshot (current is set): that lasts, so the walk moves on rather than stalling the day."""
    assert potd.failure({"ok": False, "problems": [{"code": "gone"}], "current": {"row_id": "o1"}}) == "no"
    assert potd.failure({"ok": False, "problems": [{"code": "gone"}], "current": None}) == "retry"


def test_the_walk_reaches_past_the_first_eight_and_resumes_across_passes_without_skipping(monkeypatch):
    potd.reset()
    now = datetime.now(timezone.utc)
    items = board_of(*[rec(p=0.80 - i / 100) for i in range(12)])
    day = day_of(items[0][1])
    seen = fake_checks(monkeypatch, {"o10": "ok", "o11": "ok"})
    assert potd.choose(None, "nba", day, now, None, items)["offer_id"] == "o10"
    assert seen == [f"o{i}" for i in range(11)]
    potd.reset()
    monkeypatch.setattr(potd, "CHECK_BUDGET", 4)
    seen = fake_checks(monkeypatch, {"o10": "ok", "o11": "ok"})
    got = [potd.choose(None, "nba", day, now + timedelta(minutes=5 * k), None, items) for k in range(3)]
    assert got == [None, None, {"offer_id": "o10", "day": day}]
    assert seen == [f"o{i}" for i in range(11)]             # each row checked once, in order, none skipped


def test_forecast_id_tie_break_is_numeric_and_applies_to_the_whole_list():
    assert sorted(["1000", "999", "", "abc", "12"], key=potd.fid_key) == ["12", "999", "1000", "abc", ""]
    now = datetime.now(timezone.utc)
    start = iso(now + timedelta(hours=1))
    items = board_of(*[rec(p=0.70, start=start) for _ in range(20)])
    snap = {"index": {k: {"fid": str(1000 - i)} for i, (k, _) in enumerate(items)}}   # o19 has the lowest id (981)
    cands = potd.ranked("nba", items, now, day_of(items[0][1]))
    order = [r["offer"]["offer_id"] for _, r in potd.in_order(None, "nba", snap, cands)]
    assert order == [f"o{i}" for i in range(19, -1, -1)]


def test_a_tie_whose_forecast_ids_cannot_be_read_ends_the_pass(monkeypatch):
    potd.reset()
    now = datetime.now(timezone.utc)
    start = iso(now + timedelta(hours=1))
    items = board_of(rec(p=0.70, start=start), rec(p=0.70, start=start), rec(p=0.60))
    seen = fake_checks(monkeypatch, {"o0": "ok", "o1": "ok", "o2": "ok"})
    monkeypatch.setattr(potd, "_fid", lambda sport, srv, x: None)       # e.g. CS2 forecast read busy
    assert potd.choose(None, "nba", day_of(items[0][1]), now, None, items) is None and seen == []


def test_rule_text_states_the_95_percent_cut():
    assert "95%" in potd.RULE and not potd.BANNED.search(potd.RULE)


def test_a_failed_store_write_changes_nothing_in_memory(on, monkeypatch):
    now = datetime.now(timezone.utc)
    p = {"day": potd.ct_day(now), "sport": "nba", "player": "x", "start_utc": iso(now + timedelta(hours=1))}
    real = potd._write

    def full(path, raw):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(potd, "_write", full)
    g = potd.gen()
    with pytest.raises(OSError):
        potd.freeze("nba", p)
    assert potd.picks("nba") == [] and potd.gen() == g
    monkeypatch.setattr(potd, "_write", real)
    assert potd.freeze("nba", p) and potd.picks("nba")[0]["player"] == "x"
    potd.reset()
    assert potd.picks("nba")[0]["player"] == "x"


def test_a_corrupt_store_falls_back_to_the_last_good_copy_and_never_chooses_a_lost_day_again(on):
    now = datetime.now(timezone.utc)
    today = potd.ct_day(now)
    assert potd.freeze("nba", {"day": today, "sport": "nba", "player": "kept", "start_utc": iso(now + timedelta(hours=1))})
    Path(potd.path()).write_text("{not json", encoding="utf-8")
    potd.reset()
    assert potd.picks("nba")[0]["player"] == "kept"                     # the .bak copy
    assert json.loads(Path(potd.path()).read_text(encoding="utf-8"))["picks"]["nba"][0]["player"] == "kept"
    Path(potd.path()).write_text("{not json", encoding="utf-8")
    potd._bak().write_text("also bad", encoding="utf-8")
    potd.reset()
    assert potd.picks("nba") == [] and not potd.can_choose(today)
    assert not potd.freeze("nba", {"day": today, "sport": "nba", "player": "second", "start_utc": iso(now + timedelta(hours=1))})
    tomorrow = (datetime.fromisoformat(today) + timedelta(days=1)).date().isoformat()
    assert potd.can_choose(tomorrow)
    assert any(Path(potd.path()).parent.glob("potd.json.bad-*"))


def test_an_unreadable_store_is_not_replaced_and_nothing_is_chosen(on, monkeypatch):
    now = datetime.now(timezone.utc)
    assert potd.freeze("nba", {"day": potd.ct_day(now), "sport": "nba", "player": "kept", "start_utc": iso(now + timedelta(hours=1))})
    potd.reset()
    real = potd._parse

    def busy(*a, **k):
        raise PermissionError(13, "busy")
    monkeypatch.setattr(potd, "_parse", busy)
    assert potd.picks("nba") == [] and not potd.can_choose(potd.ct_day(now))
    assert Path(potd.path()).exists() and not any(Path(potd.path()).parent.glob("potd.json*.bad-*"))
    monkeypatch.setattr(potd, "_parse", real)
    assert potd.picks("nba")[0]["player"] == "kept"


def test_a_late_first_match_shows_the_next_days_pick_once_todays_has_started():
    potd.reset()
    now = datetime.now(timezone.utc)
    today = potd.ct_day(now)
    tomorrow = (datetime.fromisoformat(today) + timedelta(days=1)).date().isoformat()
    a = {"day": today, "sport": "nba", "player": "today", "start_utc": iso(now - timedelta(hours=1))}
    b = {"day": tomorrow, "sport": "nba", "player": "next", "start_utc": iso(now + timedelta(minutes=90))}
    with potd._LOCK:
        potd._STORE.update(loaded=True, doc={"v": 1, "picks": {"nba": [a, b]}, "first": {}, "lost": None})
    d = potd.sport_doc("nba", False, now)
    assert d["today"]["player"] == "next" and [c["player"] for c in d["recent"]] == ["today"]
    a["start_utc"] = iso(now + timedelta(minutes=30))                     # today's has not started: today's first
    d = potd.sport_doc("nba", False, now)
    assert d["today"]["player"] == "today" and d["recent"] == []
    potd.reset()


def test_dota_is_left_out_while_it_has_no_pick():
    potd.reset()
    with potd._LOCK:
        potd._STORE.update(loaded=True, doc={"v": 1, "picks": {}, "first": {}, "lost": None})
    doc = json.loads(potd.body(("cs2", "dota", "nba"), False))
    assert [s["sport"] for s in doc["sports"]] == ["cs2", "nba"]
    potd.reset()


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_a_real_expansion_check_of_an_unchanged_row_never_reads_as_a_board_change(monkeypatch, sport):
    import copy
    import time
    import workspace_expansion as wx
    from tests.test_expansion_main_board import forecast_fixture, source
    doc = source(sport)
    offer = doc["offers"][0]
    research = doc["research"][wx._key(offer)]
    f = dict(forecast_fixture(offer, research), units=0.0, grade="A", sample=20)
    rec = wx._record(offer, copy.deepcopy(research), copy.deepcopy(f))
    key = (offer["platform"], rec["offer"]["offer_id"])
    snap = {"index": {key: {"rec": rec, "forecast": f, "offer": offer, "research": research}}, "pending": set(),
            "feeds": {offer["platform"]: {"state": "ok"}}, "at": time.time()}
    monkeypatch.setattr(wx, "snapshot", lambda srv, sp: snap)
    state, res, _ = potd.verify(None, sport, rec, datetime.now(timezone.utc))
    codes = [p["code"] for p in (res or {}).get("problems") or []]
    assert state == "ok", codes                              # the fixture row passes every check
    assert not set(codes) & set(potd.TRANSIENT) and not any(p.get("retry") for p in (res or {}).get("problems") or []), codes


@pytest.mark.parametrize("sport", ["lol", "nba"])          # NFL shares NBA's check (workspace_sports.check_leg)
def test_a_real_check_of_an_unchanged_board_row_never_reads_as_a_board_change(on, monkeypatch, sport):
    """leg_of() carries exactly what each adapter's check compares (revision, read, shown chance): on a board that did not move, a
    real check answers ok or a lasting reason - never moved / gone / read changed, which would end every pass."""
    monkeypatch.setenv("SCOUT_POTD", "1")
    assert http_get(on, "/api/upgrade/potd")[0] == 200          # one request, so the adapters have the server to read through
    now = datetime.now(timezone.utc)
    snap, items = potd.board(server, sport)
    rows = [r for _, r in items if (r.get("scout") or {}).get("side") in ("over", "under")]
    assert rows, f"no {sport} PrizePicks rows with a side in the fixture"
    for r in rows:
        state, res, _ = potd.verify(server, sport, r, now)
        codes = [p["code"] for p in (res or {}).get("problems") or []]
        assert state != "retry", (sport, codes)
        assert not set(codes) & set(potd.TRANSIENT), (sport, r["offer"]["offer_id"], codes)


def test_cs2_a_busy_forecast_read_on_the_top_line_freezes_nothing_then_the_top_line(on, monkeypatch):
    monkeypatch.setenv("SCOUT_POTD", "1")
    soon_board(on, hours=1)
    now = datetime.now(timezone.utc)
    real = workspace_api.forecast_for

    def busy_top(srv, x):
        if (x.get("player") or x.get("nick")) == "vargo" and workspace_api._book(x) == "prizepicks":
            return {"state": "busy"}
        return real(srv, x)
    monkeypatch.setattr(workspace_api, "forecast_for", busy_top)
    potd.tick(server, now)
    assert potd.picks("cs2") == []                          # never the next line down
    monkeypatch.setattr(workspace_api, "forecast_for", real)
    potd.tick(server, datetime.now(timezone.utc))          # the next pass (the board's own clock: a later 'now' reads it as stale)
    assert potd.picks("cs2")[0]["player"] == "vargo"


def test_a_cs2_result_the_pick_log_takes_back_is_cleared(on, monkeypatch):
    monkeypatch.setenv("SCOUT_POTD", "1")
    soon_board(on, hours=1)
    now = datetime.now(timezone.utc)
    potd.tick(server, now)
    p = potd.picks("cs2")[0]
    later = potd._ts(p["start_utc"]) + timedelta(hours=3)
    con = sqlite3.connect(picklog.DB)
    con.execute("UPDATE picks SET status = 'settled', actual = 41, settled_at = ? WHERE id = ?", (iso(now), p["settle"]["pick_id"]))
    con.commit()
    potd.settle(server, "cs2", later)
    assert potd.picks("cs2")[0]["result"] == "hit"
    con.execute("UPDATE picks SET status = 'open', actual = NULL, settled_at = NULL WHERE id = ?", (p["settle"]["pick_id"],))
    con.commit()
    con.close()
    potd.settle(server, "cs2", later + timedelta(minutes=5))
    got = potd.picks("cs2")[0]
    assert got["result"] is None and got["actual"] is None
    # read the doc on the pick's own Central day: start + 3 h can cross midnight CT (run after ~21:00 CT), when "today" is the next day
    assert potd.sport_doc("cs2", False, potd._ts(p["start_utc"]))["today"]["result"] is None
