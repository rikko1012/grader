"""audit-cards-1210 (live audit 2026-12-10): player card research quick wins, display only (web/v3/player.js).

Tennis: "Surface and format" only when this match's surface or format is on the card, else the panel is named for what it holds (main 7f14314a: "Player context"); the
prop's own stat average leads. Every sport: a card whose newest result is over 30 days old says "History through <date>". Soccer: a
keeper's saves prop leads with saves, team shots on target faced and minutes (not assists / fouls / goals), and one line names the
research count and the model sample where they differ. Real Handler + expansion fixture; the line doc is rewritten in the browser
(page.route) to the live shapes seen on 2026-12-10. 390 and 1440 wide."""
import json
import os
from datetime import datetime, timedelta, timezone

import pytest

from tests.test_upgrade_browser import browser, env, context, no_h_scroll, DESK, PHONE  # noqa: F401
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_ui_v3_card_layout3_browser import INIT, HEDGE, ready3, tab3, text

SIZES = [PHONE, DESK]
IDS = ["390", "1440"]


def _old(doc, days):
    now = datetime.now(timezone.utc)
    for i, g in enumerate(doc["history"]["series"]):
        g["date"] = (now - timedelta(days=days + i * 3)).strftime("%Y-%m-%d")
    doc["history"]["series"] = doc["history"]["series"][:3]
    doc["history"].pop("matching", None)


def rewrite_record(r):
    """the offer itself, the same on the board and on its card (the card refuses a document that is not the board's offer)"""
    if r["sport"] == "tennis":
        r["event"]["best_of"] = None
    else:
        r["player"]["role"] = "Goalkeeper"
        r["market"].update(stat="saves", stat_label="Goalie Saves")
        r["scout"]["side"] = "under"


def board_handler(route):
    resp = route.fetch()
    body = resp.json()
    for r in body.get("records") or []:
        if r.get("sport") in ("soccer", "tennis"):
            rewrite_record(r)
    h = {k: v for k, v in resp.headers.items() if k.lower() not in ("etag", "content-length", "content-encoding")}
    route.fulfill(status=resp.status, body=json.dumps(body), headers={**h, "content-type": "application/json"})


def rewrite(doc):
    r = doc["record"]
    rewrite_record(r)
    rows = doc["context"]["rows"]
    if r["sport"] == "tennis":
        # Darwin Blanch (live): no surface / format for this match, 3 old results, averages listed alphabetically
        doc["context"]["rows"] = [x for x in rows if x.get("label") not in ("Surface", "Match format")] + [
            {"label": "Bp Chances · last 3", "value": 7.11, "group": "Full match averages"},
            {"label": "Aces · last 3", "value": 4.67, "group": "Full match averages"}]
        _old(doc, 100)
    else:
        # Robin Roefs (live): a keeper's saves prop; the averages list starts with assists, fouls, goals
        doc["forecast"] = {"id": "f1", "sample": 0, "side": "under", "line": r["offer"]["line"]}
        r["scout"]["validation"] = {"kind": "model_estimate", "label": "Model estimate",
                                    "detail": "Model estimate from 0 completed games at the same stat and period and the average of similar players."}
        avg = "Regulation time averages"
        doc["context"]["rows"] = [x for x in rows if x.get("group") != avg] + [
            {"label": "Example FC · Shots on target for / against · last 5", "value": "4.2 / 3.7", "group": "Team form (football-data)"},
            {"label": "Test Opponent · Shots on target for / against · last 5", "value": "9.9 / 1.1", "group": "Team form (football-data)"},
            {"label": "Assists · last 5", "value": 0.0, "group": avg}, {"label": "Fouls · last 5", "value": 0.0, "group": avg},
            {"label": "Goals · last 5", "value": 0.0, "group": avg}, {"label": "Minutes · last 4", "value": 90.0, "group": avg},
            {"label": "Saves · last 5", "value": 2.4, "group": avg}, {"label": "Shots · last 5", "value": 0.0, "group": avg}]
        _old(doc, 45)
    return doc


def handler(route):
    resp = route.fetch()
    body = resp.json()
    if isinstance(body, dict) and body.get("record") and body["record"].get("sport") in ("soccer", "tennis"):
        body = rewrite(body)
    route.fulfill(response=resp, body=json.dumps(body), headers={**resp.headers, "content-type": "application/json"})


def open_first(p, sport):
    if sport == "tennis":
        p.locator('#hub-sports [data-id="tennis"]').click()
        p.wait_for_function("document.querySelector('#hub-rows').textContent.includes('Aces')")
    p.wait_for_selector("#hub-rows .h-player", timeout=30000)
    p.locator("#hub-rows .h-player").first.click()
    ready3(p)


def research_handler(route):
    """The new optional history request must describe the same old three results.

    The default tennis fixture answers yesterday's results. Overriding /line
    alone would correctly replace the old chart with the newer results.
    """
    response = route.fetch()
    data = response.json()
    if (data.get('identity') or {}).get('sport') == 'tennis':
        assert data.get("series")
        old = {"history": {"series": data["series"]}}
        _old(old, 100)
        data["series"] = old["history"]["series"]
    headers = {k: v for k, v in response.headers.items()
               if k.lower() not in ("etag", "content-length", "content-encoding")}
    route.fulfill(status=response.status, headers=headers, json=data)


@pytest.mark.parametrize("size,newer", [(PHONE, False), (DESK, False), (PHONE, True)],
                         ids=IDS + ["390-newer-research"])
def test_tennis_and_soccer_card_quick_wins(browser, env, expansion, monkeypatch, size, newer):  # noqa: F811
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    c = context(browser, env, size)
    c.add_init_script(INIT % "dark")
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.route("**/api/upgrade/line?*", handler)
    if not newer:
        p.route("**/api/upgrade/player-research?*", research_handler)
    for sp in ("soccer", "tennis"):
        p.route(f"**/api/upgrade/board?sport={sp}*", board_handler)
    try:
        p.goto(env.url + "/#scout/board?sport=soccer")
        # soccer keeper: saves first, team shots on target faced (own team only), minutes; no assists / fouls / goals
        open_first(p, "soccer")
        g = text(p, "#hub-detail > .v3p-game3")
        assert "Goalkeeper" in g and "Saves" in g and "2.4" in g, g
        assert "Team shots on target faced" in g and "3.7" in g and "1.1" not in g, g
        assert "Minutes" in g and "90" in g, g
        for w in ("Assists", "Fouls", "Goals ·"):
            assert w not in g, (w, g)
        assert g.index("Saves") < g.index("Team shots on target faced") < g.index("Minutes"), g
        tab3(p, "stats")                                          # the sample block (Stats view): research count vs model sample
        note = p.locator("#hub-detail [data-v3p-sum-note]").first
        assert note.is_visible()
        if os.environ.get("V3_SHOTS"):
            p.locator("#hub-detail > .v3p-res3").first.screenshot(path=os.path.join(os.environ["V3_SHOTS"], f"audit-cards-soccer-{size['width']}-v3p-res3.png"))
        note = note.inner_text()
        tab3(p, "results")
        assert "Research: 3 verified matches" in note and "Model estimate: 0 matches" in note and "similar players" in note, note
        thru = text(p, "#hub-detail [data-v3p-thru]")
        assert thru.startswith("History through ") and "No newer result on file" in thru, thru
        low = text(p).casefold()
        assert not [w for w in HEDGE if w in low] and "hit rate" not in low
        no_h_scroll(p)
        if os.environ.get("V3_SHOTS"):
            for k in ("v3p-top2", "v3p-game3"):
                p.locator(f"#hub-detail > .{k}").first.screenshot(path=os.path.join(os.environ["V3_SHOTS"], f"audit-cards-soccer-{size['width']}-{k}.png"))
        p.locator("#hub-detail [data-hub=card-close]").first.click()
        p.wait_for_function("document.getElementById('hub-card').hidden")
        # tennis, no surface or format for this match: the panel is named for what it holds; the prop's own stat leads
        open_first(p, "tennis")
        g = text(p, "#hub-detail > .v3p-game3")
        assert "Player context" in g and "Surface and format" not in g, g   # main 7f14314a names the panel for what it holds
        assert g.index("Aces") < g.index("Bp Chances"), g
        if newer:
            # A current matching research feed replaces the old chart only.
            p.locator('#hub-detail .v3p-c2__bars[data-n="10"]').first.wait_for(timeout=10000)
            assert "Last 10 of 20" in text(p, "#hub-detail .v3p-c2")
            assert not p.locator("#hub-detail [data-v3p-thru]").count()
        else:
            thru = text(p, "#hub-detail [data-v3p-thru]")
            assert "History through " in thru, thru
        assert "through" in text(p, "#hub-detail .v3p-ev3")      # the evidence sample says how far back it reaches
        no_h_scroll(p)
        if os.environ.get("V3_SHOTS"):
            for k in ("v3p-top2", "v3p-game3"):
                p.locator(f"#hub-detail > .{k}").first.screenshot(path=os.path.join(os.environ["V3_SHOTS"], f"audit-cards-tennis-{size['width']}-{k}.png"))
        assert not p.errors, p.errors
    finally:
        c.close()


ENG = {"nba": [{"key": "role_change", "label": "Role change (minutes L3 - L10)", "group": "Minutes & usage", "value": 1.9, "status": "derived"},
               {"key": "starter_rate_l10", "label": "Started, share of L10", "group": "Role & rest", "value": 1.0, "status": "derived"}],
       "nfl": [{"key": "tgt_share_l3", "label": "Target share L3", "group": "Usage & role", "value": 0.064, "status": "derived"},
               {"key": "carry_share_l3", "label": "Carry share L3", "group": "Usage & role", "value": 0.35, "status": "derived"},
               {"key": "snap_share_l3", "label": "Snap share L3", "group": "Usage & role", "value": 0.4067, "status": "collected"}]}


def sports_handler(route):
    resp = route.fetch()
    body = resp.json()
    S = body.get("sports_card") if isinstance(body, dict) else None
    if S:
        S.setdefault("engine", {"rows": []}).setdefault("rows", []).extend(ENG.get(body["record"]["sport"], []))
    route.fulfill(response=resp, body=json.dumps(body), headers={**resp.headers, "content-type": "application/json"})


@pytest.mark.parametrize("size", SIZES, ids=IDS)
@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_nba_nfl_workload_leads(browser, env, monkeypatch, sport, size):
    """NBA: minutes and the minutes change lead the profile, and the minutes-and-role panel is the first context panel (before the
    splits). NFL: the prop's own workload, its target or carry share and snap share come before the position."""
    from tests.test_ui_v3_card_layout3_browser import l3_page, open3
    from tests.test_card_factors_browser import WANT, FLAGS
    from tests.test_ui_v3_player_browser import setup
    for k in FLAGS:
        monkeypatch.setenv(k, "1")
    setup(env, monkeypatch, "dark")
    c, p = l3_page(browser, env, size)
    p.route("**/api/upgrade/line?*", sports_handler)
    try:
        open3(p, sport, WANT[sport][0])
        tab3(p, "game")
        g = text(p, "#hub-detail > .v3p-game3")
        dts = p.evaluate("[...document.querySelectorAll('#hub-detail > .v3p-game3 .v3p-g3__facts dt')].map(e => e.textContent)")
        pos = dts.index("Position")
        if sport == "nba":
            assert "Minutes change" in dts and dts.index("Minutes change") < pos and "+1.9 min" in g, dts
            assert dts[0] in ("Minutes a game", "Minutes change"), dts
            fx = p.evaluate("[...document.querySelectorAll('#hub-card-body details.h-fx')].map(e => e.dataset.fx)")
            assert "sp-usage" in fx, fx
            if "sp-splits" in fx:
                assert fx.index("sp-usage") < fx.index("sp-splits"), fx
            assert "Minutes change" in p.locator('#hub-card-body details.h-fx[data-fx="sp-usage"]').first.inner_text()
        else:
            assert "Snap share" in dts and dts.index("Snap share") < pos and "40.7%" in g, dts
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()
