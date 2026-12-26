"""et-1 in a real browser on the page members see (v3): a line the every-line layer graded goes board (or card) -> slip -> Track ->
My picks -> result, with the board's own grade, chance and stake at each step. NBA, college football and soccer.
V3_SHOTS=<folder> keeps the screenshots. No network."""
import re

import pytest

import grade_every
from tests import test_every_track_1223 as T
from tests import test_workspace_all_sports as sports_tests
from tests.test_every_track_sports_1223 import against, pair
from tests.test_slip_expansion_1126 import exp  # noqa: F401
from tests.test_ui_v3_browser import v3_page, shot
from tests.test_upgrade_browser import OWNER, browser, no_h_scroll  # noqa: F401
from tests.test_upgrade_browser import env as page_env  # noqa: F401
from tests.test_workspace_newsports_1211 import SW, ns, publish  # noqa: F401

PHONE, DESK = {"width": 402, "height": 778}, {"width": 1440, "height": 900}


@pytest.fixture
def env(page_env, monkeypatch):
    page_env.port = int(page_env.url.rsplit(":", 1)[1])          # the server tests' helpers ask the same service
    monkeypatch.setattr(sports_tests, "API", "/api/upgrade/")
    return page_env


def find(p, name):
    """The board's search box; on a phone it opens from the header's button."""
    if p.locator("#hub-q").is_hidden():
        p.locator(".sc-v3-bar [data-v3=search]").click()
    p.locator("#hub-q").fill(name)


def pct(p):
    return f"{p * 100:.1f}%"


def key_of(r):
    return "|".join([r["sport"], r["offer"]["platform"], str(r["offer"]["offer_id"])])


def rows_of(fx, sport):
    st, doc = T.get(fx, f"board?sport={sport}")
    assert st == 200, doc
    return [r for r in doc["records"] if r["scout"].get("ga")]


def way(browser, env, monkeypatch, sport, r, size, settle, from_card=False):
    """The whole way of one line with a second pick beside it (an entry needs two); settle() makes the source's final answer for the line
    and returns the number."""
    mate = T.mate_of(env, T.wire(r))[0]
    s, o, m = r["scout"], r["offer"], r["market"]
    k = key_of(r)
    word = "Over" if s["side"] == "over" else "Under"
    c, p = v3_page(browser, env, monkeypatch, "slips", size, "dark")
    try:
        p.goto(env.url + f"/#/board?sport={sport}")
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=20000)
        find(p, r["player"]["name"])
        row = p.locator(f'#hub-rows tr[data-record="{k}"]')
        if row.count() == 0:                                  # its line sits under the player's main one
            for b in p.locator("#hub-rows [aria-expanded=false][data-hub]").all():
                if b.get_attribute("data-hub") in ("ladder", "player-props"):
                    b.click()
        row.first.wait_for(timeout=10000)
        text = row.first.inner_text()
        assert pct(s["p_side"]) in text, text
        personal = bool(s.get("personal_side"))
        if personal:
            assert s["personal_side"] == s["side"] == "over" and s["units"] == 0
            assert "Track only" in text and "Lean " not in text and "0U" in text
        add = row.first.locator('[data-hub="add"]')
        assert "Info" not in add.inner_text() and add.is_enabled()
        shot(p, f"et-board-{sport}-{size['width']}")
        if from_card:
            row.first.locator(".h-player").click()
            btn = p.locator('#hub-card [data-hub="detail-add"]:visible, #hub-card [data-v3p="add"]:visible').first
            btn.wait_for(timeout=15000)
            p.wait_for_function("[...document.querySelectorAll('#hub-card [data-hub=\"detail-add\"],#hub-card [data-v3p=\"add\"]')].some(b=>!b.disabled&&b.offsetParent)", timeout=15000)
            card = p.locator("#hub-card").inner_text()
            assert "cannot be tracked" not in card and "excluded from slips" not in card and f"{s['units']:g}U" in card
            shot(p, f"et-card-{sport}-{size['width']}")
            btn.click()
            p.keyboard.press("Escape")
        else:
            add.click()
        p.wait_for_function("window.GraderDistinct.legs().length===1", timeout=10000)
        find(p, mate["player"]["name"])
        p.locator(f'#hub-rows tr[data-record="{key_of(mate)}"] [data-hub="add"]').first.click()
        p.wait_for_function("window.GraderDistinct.legs().length===2", timeout=10000)

        p.goto(env.url + "/#/slips?tab=slip")
        leg = p.locator("#hub-studio-body .u-leg").filter(has=p.locator(".u-leg-name", has_text=r["player"]["name"]))
        leg.first.wait_for(timeout=15000)
        p.wait_for_selector("#hub-studio-body [data-u=track]:not([disabled])", timeout=20000)
        leg.filter(has_text=re.compile(rf"Stake\s*{s['units']:g}U")).first.wait_for(timeout=10000)     # the v3 slip draws the stake a moment later
        text = leg.first.inner_text()
        assert pct(s["p_side"]) in text and re.search(rf"Stake\s+{s['units']:g}U", text), text
        grade = s["grade"]
        if personal:
            assert f"Model estimate {word}" in text and "Lean " not in text, text
        else:
            assert (grade in text.split() if grade and grade != "Lean" else f"Lean {word}" in text), text
        assert leg.count() == 1 and "bad" not in leg.first.get_attribute("class")
        body = p.locator("#hub-studio-body").inner_text()
        assert not re.search(r"no grade|not graded|undefined|NaN", body, re.I), body
        # A manually tracked research row must show its exact 0U. Check
        # each amount against its own board row, including the second leg.
        for record in (r, mate):
            original = record["scout"]
            expected = original["units"]
            if expected == 0:
                assert original.get("no_stake") in grade_every.RESEARCH_ONLY_REASONS
                assert record.get("research_only") and record.get("slip_ok") is False
            picked = p.locator("#hub-studio-body .u-leg").filter(
                has=p.locator(".u-leg-name", has_text=record["player"]["name"]))
            assert picked.count() == 1
            assert re.findall(r"Stake\s+([0-9.]+)U", picked.first.inner_text()) == [f"{expected:g}"]
        no_h_scroll(p)
        shot(p, f"et-slip-{sport}-{size['width']}")
        p.locator("#hub-studio-body [data-u=track]").click()
        p.wait_for_selector("#hub-studio-body .u-note.good", timeout=20000)

        p.goto(env.url + "/#/picks")
        pick = p.locator("#hub-picks-body .u-pick").filter(has_text=r["player"]["name"])
        pick.first.wait_for(timeout=20000)
        pick.filter(has_text=pct(s["p_side"])).first.wait_for(timeout=10000)      # the v3 page adds the chance to the row a moment later
        assert "Pending" in pick.first.inner_text()
        pick.first.locator("button[data-u=pick]").click()
        open_ = p.locator("#hub-picks-body .u-pick-body").inner_text()
        expected_read = f"Model estimate {word}" if personal else (grade or "Lean")
        assert f"{s['units']:g}U on {word}" in open_ and expected_read in open_, open_
        p.wait_for_timeout(800)
        page = p.locator("#hub-picks-section").inner_text()
        assert "no longer lists" not in page and "side is now" not in page, page
        no_h_scroll(p)
        shot(p, f"et-pick-{sport}-{size['width']}")
        final = settle()
        T.played()
        p.reload()
        pick.locator(".u-st.hit").first.wait_for(timeout=20000)
        text = pick.first.inner_text()
        assert str(final) in text and "Pending" not in text, text
        shot(p, f"et-result-{sport}-{size['width']}")
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.fixture
def every(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY_WAIT", "1")
    grade_every.reset()
    yield
    grade_every.reset()


@pytest.mark.parametrize("size, from_card", [(PHONE, False), (DESK, True)], ids=["402-board", "1440-card"])
def test_nba_listed_period_line_the_whole_way(browser, env, monkeypatch, size, from_card):
    T.setup(env, monkeypatch)
    r = T.pick(env, "points", "prizepicks", period="q1")

    def settle():
        v = 9 if r["scout"]["side"] == "over" else 5
        env.values[("nba:espn:1", "nba:player:espn:301", "points", "q1")] = {"status": "final", "value": v, "at": "2026-12-24T05:00:00Z"}
        return v
    way(browser, env, monkeypatch, "nba", r, size, settle, from_card)
    grade_every.reset()


def test_college_football_line_the_whole_way(browser, ns, every, monkeypatch):
    import workspace_newsports
    publish(ns, monkeypatch, "cfb", pair("cfb", "rec", player="Dana Fields"), p_over=.61)
    monkeypatch.setenv(SW["cfb"], "1")
    r = next(x for x in rows_of(ns, "cfb") if x["player"]["name"] == "Dana Fields")
    fid = r["scout"]["read_rev"]

    def settle():
        v = 4 if r["scout"]["side"] == "over" else 1
        real = workspace_newsports.remote.call

        def answer(srv, path, query=None, **kw):
            if path.endswith("/settle"):
                return {"sport": "cfb", "results": {i: {"line": 2.5, "sides": {r["scout"]["side"]: {"status": "win", "value": v, "receipt_id": "x"}}}
                                                    for i in query["ids"].split(",") if i == fid}}, None
            return real(srv, path, query, **kw)
        monkeypatch.setattr(workspace_newsports.remote, "call", answer)
        return v
    way(browser, ns, monkeypatch, "cfb", r, PHONE, settle)


def test_soccer_over_only_line_the_whole_way(browser, exp, every, monkeypatch):
    against(exp, "soccer", 0)
    r = next(x for x in rows_of(exp, "soccer") if x["scout"].get("ap"))
    assert r["scout"]["personal_side"] == "over" and r["scout"]["offer_fact"]["actionable"] is False
    assert r["scout"]["p_side"] == .4 and r["scout"]["grade"] is None and r["slip_ok"] is False

    def settle():
        exp.exp["settle"]["fc-soccer-0"] = {"line": 2.5, "actual": 4, "known_at": "2026-12-24T01:00:00Z", "review_id": "r1"}
        return 4
    way(browser, exp, monkeypatch, "soccer", r, PHONE, settle, from_card=True)


def test_a_two_player_line_says_it_has_no_result_and_the_switch_brings_the_old_button_back(browser, env, monkeypatch):
    T.setup(env, monkeypatch)
    r = next(x for x in T.board(env) if " + " in x["player"]["name"])
    T.tracked(env, T.wire(r), user=OWNER)
    c, p = v3_page(browser, env, monkeypatch, "slips", PHONE, "light")
    try:
        p.goto(env.url + "/#/picks")
        p.locator("#hub-picks-body .u-pick").filter(has_text=" + ").locator("button[data-u=pick]").first.click()
        assert T.et.PAIR in p.locator("#hub-picks-body .u-pick-body").inner_text()
        monkeypatch.setenv("SCOUT_EVERY_TRACK", "0")
        p.goto(env.url + "/#/board?sport=nba")
        p.reload()
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=20000)
        p.wait_for_selector('#hub-rows .h-add-info', timeout=10000)
        assert p.locator("#hub-sort option[value=grade]").count() == 0
    finally:
        c.close()
        grade_every.reset()


def test_grade_and_stake_order_the_board(browser, env, monkeypatch):
    T.setup(env, monkeypatch)
    c, p = v3_page(browser, env, monkeypatch, "slips", DESK, "dark")
    try:
        p.goto(env.url + "/#/board?sport=nba")
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=20000)
        st, doc = T.get(env, "board?sport=nba")
        by = {"|".join([r["sport"], r["offer"]["platform"], str(r["offer"]["offer_id"])]): r["scout"] for r in doc["records"]}
        for key, value in (("stake", lambda s: s["units"] or 0),
                           ("grade", lambda s: ["D-", "D", "D+", "Lean", "C-", "C", "C+", "B-", "B", "B+", "A-", "A", "A+"].index(s["grade"] or "Lean"))):
            p.select_option("#hub-sort", key)
            p.wait_for_timeout(300)
            keys = p.eval_on_selector_all("#hub-rows tr[data-record]:not(.is-sub)", "els=>els.map(e=>e.dataset.record)")
            vals = [value(by[k]) for k in keys if by[k]["side"]]
            assert len(vals) >= 3 and vals == sorted(vals, reverse=True), (key, vals)
    finally:
        c.close()
        grade_every.reset()
