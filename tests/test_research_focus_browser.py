"""Exercise the attached evidence tools on real v3 tabs with local-only provider fixtures."""
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import pytest
import research_focus as focus

from tests import test_player_splits_browser as split
from tests.test_player_splits_browser import open_fixture, switches, tab3, fit  # noqa: F401
from tests.test_research_views_browser import capture
from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401


def test_cs2_archive_pending():
    """Exercise filtered archive refreshes on a controlled clock in the research CI job."""
    import os
    from pathlib import Path
    import subprocess
    import sys

    import playwright

    # Use the same Node and browser installation as the Python fixtures.
    node = Path(playwright.__file__).parent / "driver" / ("node.exe" if os.name == "nt" else "node")
    script = Path(__file__).with_name("cs2_archive_pending.test.js")
    subprocess.run([str(node), "--test", str(script)], env=dict(os.environ, PYTHON=sys.executable),
                   check=True, timeout=120)


def fake_source(tag, tab):
    if tab == "matchup":
        now = datetime.now(timezone.utc)
        return dict(bo=3, price=dict(source="Series fixture", p_team=.5, seen_at=(now-timedelta(seconds=1)).isoformat(),
                                     expires_at=(now+timedelta(seconds=40)).isoformat()),
                    score=dict(bo=3, basis="derived", scores={"2-0": .25, "2-1": .25, "0-2": .25, "1-2": .25},
                               expected_maps=2.5), recent=[dict(win_p=.51, opp="Test", result="W", date="2026-01-05")],
                    n=1, won=1, band=.1)
    if tab == "role":
        return dict(maps=32, role="Entry", kill_share=.23, spot=2, of=5,
                    wins_losses=dict(line=tag["line"], win=dict(n=15, avg=32, over=9, under=6, push=0),
                                     loss=dict(n=17, avg=22, over=6, under=11, push=0)))
    return dict(rows=[dict(date="2026-01-05", player="P"+str(i), team="Home", role="Rifler" if i%2 else "Entry",
                           value=23+i, projection=21+i, line=22.5+i, spot=i%5+1, win_p=.35+i*.02)
                      for i in range(18)], days=120)


@pytest.mark.parametrize("width,delayed_clock", [(390,False), (1280,False), (320,False), (390,True)],
                         ids=["390", "1280", "320", "390-clock-lag"])
def test_tools_on_demand(browser, env, monkeypatch, width, delayed_clock):
    monkeypatch.setattr(focus,"enabled",lambda: True)
    ctx, p = open_fixture(browser, env, monkeypatch, {"width":width, "height":850}, "light" if width==320 else "dark")
    try:
        r = p.evaluate("document.querySelector('#hub-detail .h-card-head').__v3Card.doc.record")
        q = dict(sport=r["sport"], book=r["offer"]["platform"], id=str(r["offer"]["offer_id"]), revision=r["offer"]["revision"])
        anchor = focus._tag(r, q)
        assert anchor
        requests = []

        def route(req):
            data = parse_qs(urlsplit(req.request.url).query)
            tab = data["tab"][0]
            requests.append(tab)
            assert all(data.get(k) == [v] for k,v in q.items())
            req.fulfill(json=dict(anchor=anchor, tab=tab, data=fake_source(anchor, tab)))
        p.route("**/research-focus?*", route)
        assert not requests
        tab3(p,"matchup")
        el = p.locator(".rf-panel")
        el.locator("[data-rf-opt=role]").wait_for()
        assert requests == ["similar"]
        assert "above" in el.inner_text()
        # Even on the smallest supported phone the CS2 evidence must fit in
        # one row. Keep the explanation below the results for paired samples.
        summary = el.locator(".rfo-summary")
        assert summary.evaluate("""s => s.children.length === 3 &&
            new Set([...s.children].map(c => c.offsetTop)).size === 1 &&
            [...s.querySelectorAll("div, b, small")].every(c => c.scrollWidth <= c.clientWidth+1)""")
        assert "Avg. of 18" in summary.inner_text() and "18 saved lines" in summary.inner_text()
        assert el.locator(".rf-opponent-log").evaluate("""t => [...t.closest('.rf-panel').querySelectorAll('p')]
          .some(p => p.textContent.includes('results averaged') && (t.compareDocumentPosition(p) & 4))""")
        el.locator("[data-rf-opt=role]").select_option("Entry")
        assert el.locator("tbody tr").count()==9
        assert "Avg. of 9" in summary.inner_text() and "9 saved lines" in summary.inner_text()
        el.locator("[data-rf-opt=spot]").select_option("1")
        assert el.locator("tbody tr").count()==2
        assert summary.locator("div").count()==2 and "2 saved lines" in summary.inner_text()
        assert "five matched results" in el.inner_text()
        el.locator("[data-rf-opt=spot]").select_option("")
        fit(p)
        if delayed_clock:
            # The last HTTP Date was rounded down to the second, plus transit.
            # A one-second-old quote can still be ahead of the board clock.
            p.evaluate("""() => {
                const h=document.querySelector('#hub-detail .h-card-head').__v3Card;
                h.now=()=>Date.now()-2200;
            }""")
        el.locator("button[value=matchup]").click()
        if delayed_clock:
            el.get_by_text("Checking the series price…", exact=True).wait_for()
            assert not el.locator('.rf-paths').count()
        el.locator(".rf-paths").wait_for()
        assert "50.0%" in el.inner_text()
        el.evaluate("e=>e.scrollIntoView({block:'center'})")
        capture(p, f"length-{width}", el)
        el.locator("button[value=role]").click()
        slider = el.locator("input[type=range]")
        slider.wait_for()
        assert el.locator(".rf-test b").inner_text() == "27"
        assert el.locator(".rf-range-keys .is-weighted b").inner_text() == "27"
        assert el.locator(".rf-range .rf-point.is-weighted").count() == 1
        assert el.locator(".rf-range-keys .is-line b").inner_text() == str(r["offer"]["line"])
        if width == 1280:                                              # a computer shows the projection in the pick, so it stands here too (a phone keeps it folded)
            assert el.locator(".rf-range-keys .is-official b").inner_text() == f"{r['scout']['projection']:.1f}"
        assert el.locator(".rf-range").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
        assert el.locator(".rf-range + .rx-scroll").evaluate("""e=>e.scrollWidth<=e.clientWidth+1 &&
            [...e.querySelectorAll('th,td:first-child b')].every(t=>{
                const range=document.createRange();range.selectNodeContents(t);
                return range.getClientRects().length===1;
            })""")
        assert slider.evaluate("e=>e.getBoundingClientRect().height>=44")
        slider.press("End")
        assert el.locator(".rf-test b").inner_text() == "32"
        assert el.locator(".rf-range-keys .is-weighted b").inner_text() == "27"
        assert p.evaluate("document.querySelector('#hub-detail .h-card-head').__v3Card.doc.record") == r
        capture(p, f"scenario-{width}", el)
        el.locator("button[value=similar]").click()
        assert el.locator("[data-rf-opt=role]").input_value()=="Entry"
        assert requests == ["similar","matchup","role"]
        no_h_scroll(p)
        assert not p.errors
    finally:
        ctx.close()


@pytest.mark.parametrize("mode", ["current", "unpriced", "expired", "draw", "wrong-team", "bad-scope", "bad-count",
                                  "late-pair", "late-stale", "late-wrong", "late-draw"])
def test_role_uses_only_verified_two_way_history(browser,env,monkeypatch,mode):
    monkeypatch.setattr(focus,"enabled",lambda: True)
    marker="if (window.qaCase==='slow')"
    assert marker in split.FIXTURE
    patch="""
      if(window.qaCase!=='unpriced'){
        Object.assign(out.tonight,{odds_source:'Local fixture',win_pct:67.5,opponent_pct:32.5,
          team:r.player.team,opponent:r.player.opponent});
      }
      if(window.qaCase==='wrong-team')out.tonight.team='Another team';
      if(window.qaCase==='draw')out.tonight.draw_pct=12;
    """
    fixture=split.FIXTURE.replace(marker,patch+marker)
    if mode.startswith("late-"):
        # Release this independently loaded event quote after the role panel is visible.
        delayed="""
        if(url.pathname.endsWith('/api/upgrade/team-odds') && url.searchParams.get('sport')==='cs2'){
          return new Promise(resolve=>{
            window.returnRoleQuote=()=>{
              const r=document.querySelector('#hub-detail .h-card-head').__v3Card.doc.record;
              const q={source:'Delayed fixture',kind:'chance',prices:[.35,.65],
                seen_at:new Date(Date.now()-(window.qaCase==='late-stale'?60000:1000)).toISOString(),
                expires_at:new Date(Date.now()+120000).toISOString(),
                teams:[r.player.opponent,r.player.team]};
              if(window.qaCase==='late-wrong')q.teams[0]='Wrong opponent';
              if(window.qaCase==='late-draw'){q.draw=.05;q.prices=[.30,.65]}
              resolve(new Response(JSON.stringify({sport:'cs2',events:{[r.event.id]:q}}),
                {headers:{'Content-Type':'application/json'}}));
            };
          });
        }
        """
        quote_marker="if (url.pathname.endsWith('/api/upgrade/team-odds')"
        assert quote_marker in fixture
        fixture=fixture.replace(quote_marker,delayed+quote_marker,1).replace(marker,"""
            if(window.qaCase!=='late-stale')out.tonight={};
            else out.tonight.odds_seen_at=new Date(Date.now()-5000).toISOString();
        """+marker)
    monkeypatch.setattr(split,'FIXTURE',fixture)
    ctx,p=open_fixture(browser,env,monkeypatch,{"width":390,"height":844},"light",mode=mode)
    try:
        r=p.evaluate("document.querySelector('#hub-detail .h-card-head').__v3Card.doc.record")
        anchor=focus._tag(r,dict(sport=r["sport"],book=r["offer"]["platform"],id=str(r["offer"]["offer_id"]),
                                 revision=r["offer"]["revision"]))
        requests=[]
        def route(req):
            tab=parse_qs(urlsplit(req.request.url).query)["tab"][0]
            requests.append(tab)
            data=fake_source(anchor,tab)
            if tab=="role":
                if mode=="bad-scope":
                    data["wins_losses"]["line"]+=1
                if mode=="bad-count":
                    data["wins_losses"]["win"]["n"]+=1
            req.fulfill(json=dict(anchor=anchor,tab=tab,data=data))
        p.route("**/research-focus?*",route)
        tab3(p,"matchup")
        el=p.locator(".rf-panel")
        el.locator("[data-rf-opt=role]").wait_for()
        el.locator("button[value=role]").click()
        el.locator('.rf-metrics').wait_for()
        assert requests==["similar","role"]
        if mode in ("bad-count","bad-scope"):
            assert not el.locator(".rf-range,.rf-test").count()
            return
        assert el.locator(".rf-test b").inner_text()=="27"
        if mode.startswith("late-"):
            if mode!="late-stale":
                assert not el.locator(".rf-range .rf-point.is-weighted").count()
            p.wait_for_function("typeof window.returnRoleQuote === 'function'")
            p.evaluate("window.returnRoleQuote()")
            if mode == "late-wrong":
                # Wait for the delayed quote to reach this event before
                # checking rejection by both the header and the role panel.
                p.wait_for_function("""id => {
                    const prices = window.ScoutV3.teamPrices.get('cs2');
                    const quote = prices?.doc?.events?.[id];
                    return !prices?.busy && quote?.source === 'Delayed fixture' &&
                           quote.teams[0] === 'Wrong opponent';
                }""", arg=r["event"]["id"])
                assert p.locator("#hub-detail .sc-matchup__team--a").is_visible()
                assert not p.locator("#hub-detail .sc-matchup__team .v3p-odds").count()
            else:
                p.wait_for_function("document.querySelector('#hub-detail .sc-matchup__team--a .v3p-odds')?.textContent==='65%'")
            if mode=='late-pair':
                p.wait_for_function("document.querySelector('.rf-range-keys .is-weighted b')?.textContent==='28.5'")
                assert "65.0%" in el.locator(".rf-range").inner_text()
            elif mode=='late-stale':
                assert el.locator(".rf-range-keys .is-weighted b").inner_text()=="28.75"
            else:
                assert not el.locator(".rf-range .rf-point.is-weighted").count()
            assert el.locator(".rf-test b").inner_text()=="27"
        elif mode=="current":
            assert el.locator(".rf-range-keys .is-weighted b").inner_text()=="28.75"
            assert "67.5%" in el.locator(".rf-range").inner_text()
            assert el.locator(".rf-range .rf-point.is-weighted").count()==1
            el.locator(".rf-range").evaluate("e=>e.scrollIntoView({block:'center'})")
            split.shot(p,'role-weighted-390')
            el.locator("[data-rf-win]").press("Home")
            assert el.locator(".rf-test b").inner_text()=="22"
            assert el.locator(".rf-range-keys .is-weighted b").inner_text()=="28.75"
        else:
            assert not el.locator(".rf-range .rf-point.is-weighted").count()
            assert el.locator(".rf-range-keys .is-weighted b").inner_text()=="—"
        assert p.evaluate("document.querySelector('#hub-detail .h-card-head').__v3Card.doc.record")==r
        fit(p)
    finally:
        ctx.close()


@pytest.mark.parametrize("busy", [2, 3], ids=["then-answers", "stays-busy"])
def test_a_busy_server_is_asked_again_before_a_button_shows(browser, env, monkeypatch, busy):
    monkeypatch.setattr(focus, "enabled", lambda: True)
    ctx, p = open_fixture(browser, env, monkeypatch, {"width": 390, "height": 850}, "dark")
    try:
        r = p.evaluate("document.querySelector('#hub-detail .h-card-head').__v3Card.doc.record")
        anchor = focus._tag(r, dict(sport=r["sport"], book=r["offer"]["platform"], id=str(r["offer"]["offer_id"]), revision=r["offer"]["revision"]))
        asked = []

        def route(req):
            asked.append(1)
            if len(asked) <= busy:
                return req.fulfill(status=503, json={"error": "research_unavailable"})
            req.fulfill(json=dict(anchor=anchor, tab="similar", data=fake_source(anchor, "similar")))
        p.route("**/research-focus?*", route)
        tab3(p, "matchup")
        el = p.locator(".rf-panel")
        el.locator("[data-rf-opt=role], [data-rf=retry]").first.wait_for(timeout=9000)
        assert el.locator("[data-rf=retry]").count() == (busy == 3) and len(asked) == 3
        if busy == 3:
            el.locator("[data-rf=retry]").click()
            el.locator("[data-rf-opt=role]").wait_for()
        assert not p.errors
    finally:
        ctx.close()


@pytest.mark.parametrize("scenario", ["gateway", "busy", "leave", "background", "denied", "limited"])
def test_first_focus_read_is_bounded_and_stays_on_its_card(browser, env, monkeypatch, scenario):
    """A restart before the first answer must neither strand a member nor multiply GETs."""
    import time

    monkeypatch.setattr(focus, "enabled", lambda: True)
    ctx, p = open_fixture(browser, env, monkeypatch, {"width": 390, "height": 850}, "dark")
    try:
        r = p.evaluate("document.querySelector('#hub-detail .h-card-head').__v3Card.doc.record")
        offer = r["offer"]
        q = dict(sport=r["sport"], book=offer["platform"], id=str(offer["offer_id"]),
                 revision=offer["revision"])
        anchor = focus._tag(r, q)
        calls = []

        def respond(route):
            calls.append((route.request.method, route.request.url, time.monotonic()))
            i = len(calls)
            if scenario == "busy" and i <= 3:
                return route.fulfill(status=503, json={"error": "busy"})
            if scenario == "denied":
                return route.fulfill(status=403, json={"error": "denied"})
            if scenario == "limited":
                return route.fulfill(status=429, json={"error": "busy"})
            if scenario in ("gateway", "leave", "background") and i == 1:
                return route.fulfill(status=502, body="Bad gateway", headers={"Retry-After": "2"})
            if scenario == "gateway" and i == 2:
                return route.fulfill(status=504, body="Gateway timeout")
            route.fulfill(json=dict(anchor=anchor, tab="similar", data=fake_source(anchor, "similar")))

        p.route("**/research-focus?*", respond)
        with p.expect_response(lambda z: "/research-focus?" in z.url):
            tab3(p, "matchup")
        el = p.locator(".rf-panel")
        if scenario == "leave":
            tab3(p, "results")
            p.wait_for_timeout(2600)
            assert len(calls) == 1
            assert not el.is_visible()
            tab3(p, "matchup")
        elif scenario == "background":
            p.evaluate("Object.defineProperty(document, 'hidden', {value:true, configurable:true})")
            p.wait_for_timeout(2500)
            assert len(calls) == 1
            p.evaluate("delete document.hidden; document.dispatchEvent(new Event('visibilitychange'))")
        elif scenario in ("denied", "limited"):
            p.wait_for_timeout(2200)
            assert len(calls) == 1
            return
        else:
            el.locator("[data-rf-opt=role], [data-rf=retry]").first.wait_for(timeout=15000)
            assert len(calls) == 3
            if scenario == "busy":
                retry = el.locator("[data-rf=retry]")
                assert retry.is_visible()
                retry.click()
            else:
                assert calls[1][2] - calls[0][2] >= 1.95
                assert not el.locator("[data-rf=retry]").count()
        el.locator("[data-rf-opt=role]").first.wait_for(timeout=7000)
        assert len(calls) == {"gateway": 3, "busy": 4, "leave": 2, "background": 2}[scenario]
        assert {method for method, _, _ in calls} == {"GET"}
        assert len({url for _, url, _ in calls}) == 1
        assert parse_qs(urlsplit(calls[0][1]).query) == {k: [v] for k, v in dict(q, tab="similar").items()}
        assert not p.errors, p.errors
    finally:
        ctx.close()


def test_only_automatic_cs2_archive_checks_use_one_attempt(browser, env, monkeypatch):
    """Exercise the real member API retry loop after a partial first answer."""
    from collections import Counter

    monkeypatch.setattr(focus, "enabled", lambda: True)
    ctx, p = open_fixture(browser, env, monkeypatch)
    try:
        r = p.evaluate("document.querySelector('#hub-detail .h-card-head').__v3Card.doc.record")
        q = dict(sport="cs2", book=r["offer"]["platform"], id=str(r["offer"]["offer_id"]),
                 revision=r["offer"]["revision"])
        anchor = focus._tag(r, q)
        assert anchor
        rows = [dict(row, line=None, projection=None) for row in fake_source(anchor, "similar")["rows"][:5]]
        requests = []

        def serve(route):
            requests.append((route.request.method, route.request.url))
            if len(requests) == 1:
                return route.fulfill(json=dict(anchor=anchor, tab="similar",
                                               data=dict(rows=rows, days=120, archive_pending=True)))
            route.fulfill(status=503, json={"error": "busy"})

        p.route("**/research-focus?*", serve)
        tab3(p, "matchup")
        check = p.locator(".rf-panel [data-rf=archive]:enabled")
        check.wait_for(timeout=30000)
        # The manual control opens after two scheduled checks, one GET each.
        url = requests[0][1]
        assert requests == [("GET", url)] * 3
        assert parse_qs(urlsplit(url).query) == {k: [v] for k, v in dict(q, tab="similar").items()}
        table = p.locator(".rf-panel .rf-opponent-log tbody tr")
        assert table.count() == len(rows)

        check.click()
        # Even with the mode argument, other sports and tabs still retry.
        statuses = p.evaluate("""async path => {
            const api = document.querySelector('#hub-detail .h-card-head').__v3Card.api;
            return Promise.all([path.replace("sport=cs2", "sport=lol"),
                                path.replace("tab=similar", "tab=matchup")].map(async other => {
                try { await api(other, "cs2-archive-recheck"); }
                catch (e) { return e.status; }
            }));
        }""", "research-focus?" + urlsplit(url).query)
        assert statuses == [503, 503]
        check.wait_for(timeout=15000)
        assert Counter(requests) == {("GET", url): 6,  # 1 initial + 2 scheduled + 3 manual
                                     ("GET", url.replace("sport=cs2", "sport=lol")): 3,
                                     ("GET", url.replace("tab=similar", "tab=matchup")): 3}
        assert table.count() == len(rows)
        assert not p.errors, p.errors
    finally:
        ctx.close()
