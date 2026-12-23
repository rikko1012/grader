"""dota-grades-on-1211 in a real browser (v3, card layout 3, the member default): a lettered Dota row reads like a CS2 row - one
side with its chance, the letter (or Lean) chip, "Stake xU", Edge in points, the Grader's-side history strip and the same legend;
no "Model estimate" chip, no Side picker. A Dota row without a letter keeps today's "Model estimate" look. The card shows the letter
and stake in its decision strip. DOTA_GRADES_SHOTS=<folder> keeps 390 px screenshots (a lettered Dota row next to a CS2 row)."""
import json
import os

import pytest

import board_parity
import whop_auth
import workspace_dota as dota
from tests import test_dota_cards_browser as dcb
from tests.test_dota_cards import entry
from tests.test_upgrade_browser import OWNER, browser, env, no_h_scroll  # noqa: F401
from tests.test_ui_v3_player_browser import DESK, PHONE

SHOTS = os.environ.get("DOTA_GRADES_SHOTS") or ""
MV = "dota-lane-2+9338c51d5391"


def _est(r, letter, p, stake):
    """The member view a lettered forecast gives (dota_estimates._view), for one board row."""
    return {"identity": {"dltv_player_id": None}, "model_version": MV, "made_at": "2026-12-11T00:00:00+00:00", "start_utc": r["event"]["start_utc"],
            "label": f"{letter} Over", "explanation": "", "chances": {s: (p if s == "over" else 1 - p) for s in ("over", "under") if r["offer"][s]["offered"]},
            "offered_sides": [s for s in ("over", "under") if r["offer"][s]["offered"]], "letter": letter, "stake_units": stake, "slip_ok": True,
            "policy": "dota-gp-1", "projection": 16.9, "median": 17, "range80": [10, 24], "p_push": 0.0, "p_void": 0.0, "maps": [1, 2],
            "reasons": [{"key": "recent_kills", "label": "Last 10 maps: kills a map", "value": "8.6", "effect": 0.8}], "not_used": [], "lane": None,
            "chosen_side": "over", "chosen_p": p, "decided": {"over": p, "under": 1 - p}, "forecast_id": f"fc-{r['offer']['offer_id']}",
            "override": "owner", "settle": {"series_id": 900, "dltv_player_id": 11, "graded_by": "high_score", "stat": "kills",
                                            "scope": "maps_1_2", "scoped_maps": 2, "start_utc": r["event"]["start_utc"]}}


def _board(monkeypatch, forced=False, mode="on", long_name=False):
    """mode "on": the owner override (letters through dota._graded). mode "off": today's board, the same rows with the withheld
    "Model estimate" (the shape workspace_dota._apply_estimates writes with the override unset)."""
    for f in board_parity.FLAGS.values():
        monkeypatch.setenv(f, "1")                       # production: every 4.16 parity flag on (Edge column numbers)
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    records = dcb.board(monkeypatch, entry(series=8, early_days=3))
    ests = {}
    if long_name:
        for r in records:
            if r["player"]["name"] == "Player":
                r["player"]["name"] = "PlayerWithAVeryLongNickname"
                r["player"]["team"] = "Nigma Galaxy Esports Club"
    for r in records:
        if "Fantasy" in r["market"]["stat"]:
            continue                                      # fantasy rows: no estimate, today's row
        if mode == "off":
            from gradecore import dota_policy
            p = 0.612 if r["offer"]["platform"] == "prizepicks" else 0.548
            r["dota_estimate"] = {"label": dota_policy.MEMBER_LABEL, "explanation": dota_policy.CARD_EXPLANATION,
                                  "chances": {s_: (p if s_ == "over" else 1 - p) for s_ in ("over", "under") if r["offer"][s_]["offered"]},
                                  "projection": 16.9, "median": 17, "range80": [10, 24], "p_push": 0.0, "p_void": 0.0, "made_at": "2026-12-11T00:00:00+00:00"}
            r["scout"]["hold"] = {"short": dota_policy.MEMBER_LABEL, "reason": dota_policy.CARD_EXPLANATION}
            continue
        e = _est(r, "B+", 0.612, 1.0) if r["offer"]["platform"] == "prizepicks" else _est(r, "Lean", 0.334 if forced else 0.548, 0.0)
        r["dota_estimate"] = {k: e[k] for k in ("label", "explanation", "chances", "projection", "median", "range80", "p_push", "p_void", "made_at")}
        dota._graded(r, e)                                # the server's own scout fill (os-3, parity, ua-1)
        ests[(r["offer"]["platform"], r["offer"]["offer_id"])] = e
    snap = dota._SNAP
    snap["estimates"] = ests
    feeds = {p: {"state": "ok", "at": None, "error": None} for p in ("prizepicks", "underdog")}
    snap["feeds"] = feeds
    snap["body"] = json.dumps({"sport": "dota", "records": records, "feeds": feeds, "platforms": dcb.PLATFORMS}).encode()
    return records


def _page(browser, env, size):  # noqa: F811
    c = browser.new_context(viewport=size, color_scheme="dark")
    c.route("https://fonts.*/**", lambda r: r.abort())
    c.route("https://a.espncdn.com/**", lambda r: r.abort())
    c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
    c.add_init_script("try{localStorage.setItem('scout-card-layout','3');localStorage.setItem('scout-theme','dark')}catch(e){}")
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    return c, p


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1440"])
def test_a_lettered_dota_row_reads_like_a_cs2_row(browser, env, monkeypatch, size):  # noqa: F811
    records = _board(monkeypatch)
    pp = next(r for r in records if r["offer"]["platform"] == "prizepicks" and "Kills" in r["market"]["stat"])
    assert pp["scout"]["grade"] == "B+" and pp["slip_ok"] is True and pp.get("parity")
    c, p = _page(browser, env, size)
    try:
        p.goto(env.url + "/#/board?sport=dota")
        p.locator('[data-hub="sport"][data-id="dota"]').click()
        rows = p.locator("#hub-table tr[data-record]")
        rows.filter(has_text="Player").first.wait_for(timeout=15000)
        row = rows.filter(has_text="Player").filter(has_text="Kills").first
        row.locator(".sc-stake, .pc-stake").wait_for(timeout=3500)                       # .pc-stake: the phone card (cards-1223)
        t = row.inner_text()
        assert "B+" in t and "Stake" in t and "Over" in t and "61.2%" in t, t
        assert "Under 38.8%" not in t and "Model estimate" not in t and "O-U" not in t, t
        assert row.locator(".h-dota-cell").count() == 0 and row.locator(".h-grade").count() >= 1
        assert row.locator('[data-hub="add"]').inner_text().strip() != "Side"          # one side chosen: the add button, never the picker
        edge = row.locator(".h-c-edge .h-edge")
        if edge.count():
            assert ("edge" if row.locator(".pc-stake").count() else "pts") in edge.first.inner_text() and "—" not in edge.first.inner_text()
        assert "Lean Over" in rows.filter(has_text="MidOne").filter(has_text="Kills").first.inner_text()
        # fantasy rows keep today's look (no estimate, no letter)
        fp = rows.filter(has_text="Fantasy").first
        if fp.count():
            ft = fp.inner_text()
            assert "Stake" not in ft and "B+" not in ft
        for w in ("hit rate", "undefined", "NaN", "Not validated"):
            assert w.lower() not in p.locator("#hub-table").inner_text().lower()
        legend = p.locator("#sc-bd-legend")
        if legend.count() and legend.is_visible():
            assert "Grader" in legend.inner_text()
        if SHOTS:
            os.makedirs(SHOTS, exist_ok=True)
            row.screenshot(path=os.path.join(SHOTS, f"dota_row_{size['width']}.png"))
            rows.filter(has_text="MidOne").filter(has_text="Kills").first.screenshot(path=os.path.join(SHOTS, f"dota_lean_row_{size['width']}.png"))
            p.screenshot(path=os.path.join(SHOTS, f"dota_board_{size['width']}.png"))
        no_h_scroll(p)
        # the card: the letter and the stake in the decision strip, the estimate's numbers under "Model estimate", no withheld words
        row.locator(".h-player").first.click()
        p.wait_for_selector("#hub-detail #hub-decision", timeout=20000)
        p.wait_for_timeout(600)
        dec = p.locator("#hub-decision").inner_text()
        assert "B+" in dec and "Stake" in dec and "61.2%" in dec, dec
        card = p.locator("#hub-detail").inner_text()
        assert "Letter grades and stakes are not available yet" not in card and "information, not a pick" not in card
        assert "View only." not in card
        if SHOTS:
            p.screenshot(path=os.path.join(SHOTS, f"dota_card_{size['width']}.png"))
        no_h_scroll(p)
        # the CS2 row beside it, same size, for the comparison shot
        if SHOTS:
            p.goto(env.url + "/#/board?sport=cs2")
            p.locator('[data-hub="sport"][data-id="cs2"]').click()
            cs = p.locator("#hub-table tr[data-record]").filter(has=p.locator(".h-grade")).first
            cs.wait_for(timeout=15000)
            p.wait_for_timeout(500)
            cs.screenshot(path=os.path.join(SHOTS, f"cs2_row_{size['width']}.png"))
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1440"])
def test_forced_side_on_an_over_only_line_is_not_a_pick(browser, env, monkeypatch, size):  # noqa: F811
    """MieRo`-style: an Underdog Over-only line the model reads Under on (33.4% Over). os-3 model_side_not_offered, the rule soccer /
    tennis already follow: "Model: Under 66.6%", no letter, no "Lean Over", no stake, no add (an Info button)."""
    records = _board(monkeypatch, forced=True)
    ud = next(r for r in records if r["offer"]["platform"] == "underdog" and "Kills" in r["market"]["stat"])
    assert ud["scout"]["offer_fact"]["kind"] == "model_side_not_offered" and ud["slip_ok"] is False and ud["scout"]["units"] is None
    c, p = _page(browser, env, size)
    try:
        p.goto(env.url + "/#/board?sport=dota")
        p.locator('[data-hub="sport"][data-id="dota"]').click()
        row = p.locator("#hub-table tr[data-record]").filter(has_text="MidOne").filter(has_text="Kills").first
        row.wait_for(timeout=15000)
        p.wait_for_timeout(500)
        t = row.inner_text()
        assert "Under" in t and "66.6%" in t, t
        assert "Lean Over" not in t and "33.4%" not in t and "Stake" not in t, t
        assert row.locator('[data-hub="add"]').inner_text().strip() == "Info"
        if SHOTS:
            os.makedirs(SHOTS, exist_ok=True)
            row.screenshot(path=os.path.join(SHOTS, f"dota_forced_row_{size['width']}.png"))
        row.locator(".h-player").first.click()
        p.wait_for_selector("#hub-detail #hub-decision", timeout=20000)
        p.wait_for_timeout(600)
        dec = p.locator("#hub-decision").inner_text()
        assert "Lean Over" not in dec, dec
        assert "33.4%" not in dec, dec
        assert "66.6%" in dec and "no pick on this line" in dec, dec
        assert not __import__("re").search(r"\d(\.\d)?U\b", dec), dec          # Grade / Stake read "—" (the soccer / tennis card)
        assert p.locator('#hub-detail [data-hub="detail-add"]').count() == 0 or "Add" not in p.locator('#hub-detail [data-hub="detail-add"]').first.inner_text()
        if SHOTS:
            p.screenshot(path=os.path.join(SHOTS, f"dota_forced_card_{size['width']}.png"))
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


def test_plus_adds_lettered_and_lean_dota_legs_and_by_game_reads_the_letter(browser, env, monkeypatch):  # noqa: F811
    """'+' on the B+ row and the Lean row puts both in the slip (the server's recheck reads them, no refusal); By game lists the game
    and the list it opens shows the letter, not "Model estimate"."""
    _board(monkeypatch)
    c, p = _page(browser, env, {"width": 1440, "height": 900})
    try:
        p.goto(env.url + "/#/board?sport=dota")
        p.locator('[data-hub="sport"][data-id="dota"]').click()
        rows = p.locator("#hub-table tr[data-record]")
        rows.filter(has_text="Player").first.wait_for(timeout=15000)
        for name in ("Player", "MidOne"):
            rows.filter(has_text=name).filter(has_text="Kills").first.locator(".h-add:not(.h-add-info)").click()
            p.wait_for_timeout(300)
        p.wait_for_selector("#hub-slip-content .u-leg", timeout=20000)
        p.wait_for_function("document.querySelectorAll('#hub-slip-content .u-leg').length === 2", timeout=20000)
        p.wait_for_selector("#hub-slip-content .u-leg .sb-read", timeout=20000)
        p.wait_for_timeout(800)
        slip = p.locator("#hub-slip-content").inner_text()
        for w in ("cannot be tracked", "cannot settle", "not offered", "no longer on the board", "undefined", "NaN"):
            assert w.lower() not in slip.lower(), (w, slip)
        assert "Player" in slip and "MidOne" in slip, slip
        if SHOTS:
            os.makedirs(SHOTS, exist_ok=True)
            p.locator("#u-hub .h-slip").screenshot(path=os.path.join(SHOTS, "dota_slip_1440.png"))
        p.locator('[data-hub="view"][data-id="games"]').first.click()
        p.wait_for_selector("#hub-games-body .h-game-card", timeout=15000)
        assert "Model estimate" not in p.locator("#hub-games-body").inner_text()
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("mode", ["off", "on"], ids=["before", "after"])
@pytest.mark.parametrize("size", [PHONE, {"width": 1440, "height": 900}], ids=["390", "1440"])
def test_before_after_shots_layout3(browser, env, monkeypatch, size, mode):  # noqa: F811
    """Owner review shots (DOTA_GRADES_SHOTS): the same Dota rows before (override unset: "Model estimate") and after (letters),
    card layout 3, phone and desktop, with a long player / team name row and a no-estimate (fantasy) row. Both states: no horizontal
    scroll, no hedge words, no undefined / NaN; after: the letter; before: no letter and no stake."""
    _board(monkeypatch, mode=mode, long_name=True)
    c, p = _page(browser, env, size)
    try:
        p.goto(env.url + "/#/board?sport=dota")
        p.locator('[data-hub="sport"][data-id="dota"]').click()
        rows = p.locator("#hub-table tr[data-record]")
        long_row = rows.filter(has_text="PlayerWithAVeryLongNickname").filter(has_text="Kills").first
        long_row.wait_for(timeout=15000)
        p.wait_for_timeout(600)
        t = long_row.inner_text()
        if mode == "on":
            assert "B+" in t and "Stake" in t and "Model estimate" not in t, t
        else:
            assert "Model estimate" in t and "B+" not in t and "Stake" not in t, t
        long_row.locator(".h-prop-toggle").first.click()          # the player's other prop (Fantasy Score: no estimate) opens below
        fp = rows.filter(has_text="Fantasy").first
        fp.wait_for(timeout=10000)
        p.wait_for_timeout(300)
        ft = fp.inner_text()
        assert "Stake" not in ft and "B+" not in ft, ft
        board = p.locator("#hub-table").inner_text().lower()
        for w in ("undefined", "nan%", "hit rate", "not validated", "unconfirmed"):
            assert w not in board, w
        no_h_scroll(p)
        if SHOTS:
            d = os.path.join(SHOTS, "before_after")
            os.makedirs(d, exist_ok=True)
            w_ = size["width"]
            p.screenshot(path=os.path.join(d, f"{mode}_board_{w_}.png"), full_page=True)
            long_row.screenshot(path=os.path.join(d, f"{mode}_long_name_row_{w_}.png"))
            rows.filter(has_text="MidOne").filter(has_text="Kills").first.screenshot(path=os.path.join(d, f"{mode}_ud_row_{w_}.png"))
            fp.screenshot(path=os.path.join(d, f"{mode}_no_estimate_row_{w_}.png"))
        long_row.locator(".h-player").first.click()
        p.wait_for_selector("#hub-detail #hub-decision", timeout=20000)
        p.wait_for_timeout(600)
        no_h_scroll(p)
        if SHOTS:
            p.screenshot(path=os.path.join(d, f"{mode}_card_{w_}.png"))
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.usefixtures("old_card")
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1440"])
def test_stake_does_not_wait_for_a_second_large_board_decode(browser, env, monkeypatch, size):  # noqa: F811
    _board(monkeypatch)
    c, p = _page(browser, env, size)
    try:
        p.add_init_script("""
          const originalClone = Response.prototype.clone;
          window.extraBoardReads = 0;
          Response.prototype.clone = function() {
            const next = originalClone.apply(this, arguments);
            if (new URL(this.url || location.href).pathname === '/api/upgrade/board') {
              window.extraBoardReads++;
              // Force a slow duplicate response to finish after the main board render.
              next.json = next.text = () => new Promise(() => {});
            }
            return next;
          };
        """)
        p.goto(env.url + "/#/board?sport=dota")
        p.locator('[data-hub="sport"][data-id="dota"]').click()
        row = p.locator('#hub-rows tr[data-record]').filter(has_text='Player').filter(has_text='Kills').first
        row.wait_for(timeout=15000)
        row.locator('.sc-stake').wait_for(timeout=3500)
        assert 'Stake 1U' in row.inner_text() and '61.2%' in row.inner_text()
        assert p.evaluate("window.extraBoardReads") == 0
        # Same number of keys and same offer identity, but a different decision.
        row.evaluate("""tr => {
          const V=window.ScoutV3, original=V.rowRecord(tr);
          const next={...original, scout:{...original.scout, units:0, units_model:0}};
          V.acceptBoard('dota',new Map([['leg',next]]));
        }""")
        p.wait_for_function("document.querySelector('#hub-rows .sc-stake')?.textContent.includes('0U')", timeout=3500)
        assert 'Stake 0U' in row.inner_text()
        assert row.evaluate("""tr => {
          const V=window.ScoutV3, r=V.rowRecord(tr);
          V.acceptBoard('dota',new Map([['leg',{...r,offer:{...r.offer,revision:'replacement-only'}}]]));
          return !V.rowRecord(tr);
        }""")
        row.locator('.sc-stake').wait_for(state='detached',timeout=3500)
        p.evaluate("window.ScoutV3.acceptBoard('dota',new Map())")
        assert not p.evaluate("Object.keys(window.ScoutV3.boardRecs()).some(k=>k.startsWith('dota|'))")
        assert not p.errors, p.errors
    finally:
        c.close()
