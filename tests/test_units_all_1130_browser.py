"""ua-1 in the page members see (v3 hub, real Handler, fixture data only) and the flag toggle on the shared, gzip'd bodies.

Legacy mode on: NBA Reed Lean (B) shows Stake 0.5U, NBA Karl Anders (a side with no letter yet) reads Lean Under with Stake 0.5U on the
board row and in the card's big Stake cell, LoL Harky (A-) shows Stake 1.5U, and no hub row with a Grader side reads 0U.
SCOUT_UNITS_ALL=0 brings the old stakes back on the very next request (the flag joins the cache keys; the gzip copy follows the body).
Every player, team, line and number is a LABELLED TEST FIXTURE."""
import gzip
import json
import re
import urllib.request

import pytest

import server
import units_all
from tests.test_ui_v3_browser import v3_page, DESK
from tests.test_upgrade_browser import browser, context, env as _env  # noqa: F401

ZERO = re.compile(r"(?<![\d.])0U\b")


@pytest.fixture
def env(_env, monkeypatch):
    """The upgrade-browser stack; its CS2 fixture board (tests/workspace_fixture.Fixture.payload stands in for server.board_payload)
    gets board_payload's own last step, the ua-1 layer, as the real board does."""
    raw = server.board_payload

    def payload(book="underdog"):
        d = raw(book)
        return dict(d, rows=units_all.cs2_rows([dict(x) for x in d.get("rows") or []]))
    monkeypatch.setattr(server, "board_payload", payload)
    return _env


def _row(p, name):
    r = p.locator('#hub-rows tr[data-record]', has_text=name).first
    r.wait_for(timeout=30000)
    return r


def test_v3_hub_rows_and_card_show_the_ua1_stakes(browser, env, monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    c, p = v3_page(browser, env, monkeypatch, "board", DESK, "light")
    try:
        for name in ("Reed Lean", "Karl Anders"):          # the v3 stake chip is painted after the hub draws the row
            _row(p, name)
            p.wait_for_function("n => [...document.querySelectorAll('#hub-rows tr[data-record]')].some(r => r.innerText.includes(n) && /Stake/.test(r.innerText))",
                                arg=name, timeout=30000)
        reed = _row(p, "Reed Lean").inner_text()
        assert "Stake 0.5U" in reed, reed
        karl = _row(p, "Karl Anders")
        kt = karl.inner_text()
        assert "Lean Under" in kt and "Stake 0.5U" in kt, kt
        # every row that draws a stake draws one above 0
        texts = p.eval_on_selector_all('#hub-rows tr[data-record]', "rs => rs.map(r => r.innerText)")
        assert texts and not [t for t in texts if "Stake" in t and ZERO.search(t)]
        # the card of a side with no letter yet: the big Stake cell reads the record's stake
        karl.locator('.h-c-player, .h-c-market').first.click()
        p.wait_for_selector('#hub-detail .v3p-sk', timeout=20000)
        sk = p.locator('#hub-detail .v3p-sk').first.inner_text()
        assert "0.5U" in sk and not ZERO.search(sk), sk
        assert not p.errors, p.errors
    finally:
        c.close()


def test_default_board_and_card_respect_a_model_zero(browser, env, monkeypatch):
    monkeypatch.delenv("SCOUT_UNITS_ALL", raising=False)
    c, p = v3_page(browser, env, monkeypatch, "board", DESK, "light")
    try:
        for name in ("Reed Lean", "Karl Anders"):
            row = _row(p, name)
            row.get_by_text("Stake", exact=False).first.wait_for(timeout=20000)
            assert ZERO.search(row.inner_text()), row.inner_text()
        row.locator(".h-c-player, .h-c-market").first.click()
        cell = p.locator("#hub-detail .v3p-sk").first
        cell.wait_for(timeout=20000)
        assert ZERO.search(cell.inner_text()), cell.inner_text()
        assert not p.errors, p.errors
    finally:
        c.close()


def test_v3_lol_row_shows_the_grade_stake(browser, env, monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    c, p = v3_page(browser, env, monkeypatch, "lol", DESK, "dark")
    try:
        p.wait_for_function("[...document.querySelectorAll('#hub-rows tr[data-record]')].some(r => /Harky/.test(r.innerText) && /Stake/.test(r.innerText))", timeout=30000)
        texts = p.eval_on_selector_all('#hub-rows tr[data-record]', "rs => rs.map(r => r.innerText)")
        harky = [t for t in texts if "Harky" in t and "Stake" in t]
        assert harky and any("Stake 1.5U" in t for t in harky), harky
        assert not [t for t in texts if "Stake" in t and ZERO.search(t)]
        assert not p.errors, p.errors
    finally:
        c.close()


def _get(env, path):
    from tests.test_upgrade_browser import OWNER
    import whop_auth
    req = urllib.request.Request(env.url + path, headers={"Accept-Encoding": "gzip", "Cookie": f"{whop_auth.COOKIE}=good-{OWNER}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
        return json.loads(gzip.decompress(raw) if r.headers.get("Content-Encoding") == "gzip" else raw)


def _units(doc):
    return sorted(json.dumps([x["offer"]["offer_id"], x["scout"].get("units"), x["scout"].get("units_model", "-")]) for x in doc["records"])


@pytest.mark.parametrize("path", ["/api/upgrade/board?sport=cs2", "/api/upgrade/board?sport=nba", "/api/upgrade/board?sport=lol"])
def test_flag_toggle_reaches_the_shared_gzip_bodies(env, monkeypatch, path):
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    on = _get(env, path)
    assert any("units_model" in x["scout"] for x in on["records"])
    monkeypatch.setenv("SCOUT_UNITS_ALL", "0")
    off = _get(env, path)
    assert not any("units_model" in x["scout"] for x in off["records"]) and _units(on) != _units(off)
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    assert _units(_get(env, path)) == _units(on)


def test_flag_toggle_reaches_the_lol_member_board(env, monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    on = _get(env, "/api/lol/board")
    monkeypatch.setenv("SCOUT_UNITS_ALL", "0")
    off = _get(env, "/api/lol/board")
    assert on["stake_note"] != off["stake_note"] and all(r["units"] in (0.0, None) for r in off["rows"])
    assert any((r["units"] or 0) > 0 for r in on["rows"])


@pytest.mark.parametrize("flag", ["1", "0"])
def test_autobuild_stake_reason_names_the_model_stake(browser, env, monkeypatch, flag):
    """Fixer (review 2026-11-30): Auto-build's 'Left out' line for legs it skips on their stake. ua-1 on, those legs show 0.5U on the
    board, so the reason names the model's own stake; SCOUT_UNITS_ALL=0 keeps the old words exactly."""
    import workspace_api
    from tests.test_autobuild_saved_status_browser import generate
    monkeypatch.setenv("SCOUT_UNITS_ALL", flag)
    raw = workspace_api._stages

    def stages(*a, **k):                                     # the fixture pool skips no leg on its stake: report two that were
        out = raw(*a, **k)
        for st in out:
            if st.get("key") == "eligible":
                st["dropped"] = dict(st.get("dropped") or {}, stake=2)
        return out
    monkeypatch.setattr(workspace_api, "_stages", stages)
    c, p = v3_page(browser, env, monkeypatch, "slips", DESK, "dark")
    try:
        generate(p, env)
        p.locator('#hub-generated .h-batch-about > summary').click()                            # launch 2.11: what explains a batch is behind one line
        el = p.locator('#hub-generated .h-elig')
        el.locator('summary').click()
        t = el.locator('.h-elig-stages').inner_text()
        if flag == "1":
            assert "2 the CS2 model holds at 0 units" in t and "no CS2 stake" not in t, t
        else:
            assert "2 with no CS2 stake" in t and "holds at 0 units" not in t, t
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("flag", ["1", "0"])
def test_classic_sports_board_banner_states_the_hub_stakes(browser, env, monkeypatch, flag):
    """Fixer (review 2026-11-30): the classic NBA/NFL board (/sports?view=classic, still open to members) said 'stakes 0' beside
    letters the hub stakes. ua-1 on: the server marks the page and the banner states the stake table; SCOUT_UNITS_ALL=0: as before."""
    from tests.test_upgrade_browser import context as _ctx, open_page
    monkeypatch.setenv("SCOUT_UNITS_ALL", flag)
    c = _ctx(browser, env, DESK)
    try:
        p = open_page(c, env, "/sports?view=classic#/board", DESK)
        p.wait_for_selector("tr.sw-tb-row", timeout=30000)
        assert p.evaluate("document.documentElement.getAttribute('data-ua')") == ("1" if flag == "1" else None)
        b = p.locator("[data-grade-banner]")
        assert b.count() == 1, "the fixture board carries a letter"
        t, lg = b.inner_text(), b.get_attribute("data-league")
        assert lg in ("nba", "nfl"), lg
        if flag == "1":
            stakes = "stakes A 1U · B 0.5U · C 0.5U · Lean 0.5U"
            nba = (" · 0U where the market prices the side at least as high, or where the grade holds only when pushes are "
                   "excluded · whole-number lines show the chance excluding pushes")      # n4s-1 / pb-2 (NBA board only)
            assert t.endswith(stakes + nba if lg == "nba" else stakes) and "stakes 0" not in t, (lg, t)
        else:
            assert t.endswith("stakes 0"), t
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
