"""The Classic board and Compare share loadBoard. Exercise it with the actual browser cache."""
from pathlib import Path

import pytest

pw = pytest.importorskip("playwright.sync_api")
WEB = Path(__file__).resolve().parents[2] / "web" / "sports"


def test_classic_starter_change_on_cached_primary_and_more():
    with pw.sync_playwright() as p:
        if not Path(p.chromium.executable_path).exists():
            pytest.skip("local Chromium not installed")
        browser = p.chromium.launch()
        try:
            page = browser.new_page()
            page.route("**/*", lambda route: route.abort())
            page.set_content("".join(f'<div id="sw-{k}"></div>' for k in ("main", "league", "top", "toast", "banner")))
            page.evaluate("""() => {
                location.hash = '#/compare?lg=nba';
                window.ScoutShell = {mount(){}, member: () => new Promise(() => {}), esc: String};
                window.SportsLabels = {teamTag: String};
                window.SportsFilters = {};
                window.SportsCompare = {render(ctx){ window.load = ctx.loadBoard; }};
            }""")
            for name in ("stats", "table", "app"):
                page.add_script_tag(path=str(WEB / f"{name}.js"))
            rows = page.evaluate("""async () => {
                const app = ScoutSportsApp, api = app.api, R = SportsRows;
                app.render();
                const note = {event:'nba:espn:401910116', player:'nba:player:espn:5081727',
                    start:'2026-12-16T04:00:00Z', home:'nba:team:espn:22', away:'nba:team:espn:7',
                    team:'nba:team:espn:22', prior:'2026-12-16T03:37:40Z', seen:'2026-12-16T03:52:40Z'};
                let now = Date.parse('2026-12-16T03:54:00Z');
                Date.now = () => now;
                const src = {f:'f1',r:'r1',p:'prizepicks',l:8,v:'standard',o:[1,1],x:{v:'cf-2',ln:null}};
                const linked = {r:'r2',p:'underdog',l:7.5,v:'balanced',o:[1,1],
                    lr:{f:'f1',ln:8,po:.6,pu:.4},x:{v:'cf-2',ln:'over',gr:'Lean'}};
                const f = {m:'sm-1',mu:8.235494,ln:8,po:.33,pu:.61,pp:.06,
                    ab:['sm-1:5ec8adf73a6dad18','cal','r1'],
                    rotation:{role:'starter',model:'nmr-1:92b96882d1b7c7a5+nba_starters_v1',starter_at:note.prior,
                        at:'2026-12-16T03:43:10Z',mean:8.235494,control:7.060453}};
                const ev = {status:'scheduled',start_utc:note.start,home:{team_id:note.home},away:{team_id:note.away}};
                const m = {e:note.event,pid:note.player,tid:note.team,st:'points',k:'points',q:[src,linked]};
                const head = {league:'nba',part:'primary',events:{[m.e]:ev},markets:[m],fc:{f1:f}};
                const more = {league:'nba',part:'secondary',events:head.events,fc:{f2:{...f,ab:[...f.ab.slice(0,2),'r3']}},
                    markets:[{...m,k:'rebounds',st:'rebounds',q:[{...src,f:'f2',r:'r3',x:{b:'cap',wh:'cw-1204b'}}]}]};
                const calls = [];
                api.token = async () => true;
                let fail = false;
                window.fetch = async key => {
                    const part = new URLSearchParams(key.split('?')[1]).get('part');
                    calls.push(part);
                    if (fail) throw Error('offline');
                    return new Response(JSON.stringify(part === 'more' ? more : part === 'view' ? {rows:{}} : head));
                };
                async function read() {
                    const b = await load(true);
                    return b.markets.flatMap(m => m.q.map(q => {
                        const r = R.propRow(m, q, {fc:b.fc, view:{}, now});
                        return [r.scout.mu,r.lean,r.heldCode,r.grade || null,!!r.chanceWithheld];
                    }));
                }
                const old = await read();
                const dropPrimary = () => Object.keys(api.mem).filter(k => !k.includes('part=more') && !k.includes('part=view'))
                    .forEach(k => delete api.mem[k]);
                const notice = head.nba_starter_changes = {v:1,rows:[null, {}, {...note,team:note.away},
                    {...note,seen:'2026-12-16T03:55:00Z'}, {...note,player:'nba:player:espn:99'}]};
                dropPrimary(); const wrong = await read();
                notice.rows = [note]; dropPrimary(); const changed = await read(), cached = await read();
                now += 61000; fail = true; const offline = await read(); fail = false;
                delete head.nba_starter_changes;
                const missing = await read();
                // same_line_forecasts shares q.f at an identical line, without lr or its own ab receipt.
                const book = {...src,p:'fanduel',v:'main',r:'r4',ca:{f:'f1',po:.33,pu:.61,pp:.06}};
                m.q.push(book); dropPrimary(); const exact = (await read())[2];
                book.l = 8.0001; dropPrimary(); const near = (await read())[2];
                book.l = 8; book.ca.f = 'other'; dropPrimary(); const wrongCal = (await read())[2];
                book.ca.f = 'f1'; src.r = 'different revision'; dropPrimary(); const noSource = (await read())[2];
                src.r = 'r1'; src.ca = {f:'other'}; dropPrimary(); const badSourceCal = (await read())[2];
                delete src.ca; m.q.pop();
                linked.ca = {f:'other',po:.6,pu:.4,pp:0}; dropPrimary(); const badLink = (await read())[1];
                delete linked.ca;
                f.ab[2] = 'another source'; dropPrimary(); const untrusted = await read();
                f.ab[2] = 'r1';
                f.rotation.starter_at = f.rotation.at = '2026-12-16T03:54:30Z';
                dropPrimary(); const reconfirmed = await read();
                now = Date.parse(note.start); const atTip = await read();
                app.state.lg = 'nfl'; const other = await read();
                return {calls, old, wrong, changed, cached, offline, missing, untrusted,
                    reconfirmed, atTip, other, exact, near, wrongCal, noSource, badLink, badSourceCal};
            }""")
        finally:
            browser.close()
    assert rows["calls"][:3] == ["primary", "view", "more"]
    assert rows["calls"][-3:] == [None, "view", "more"]
    assert rows["old"] == rows["wrong"] == rows["atTip"] == rows["other"]
    assert rows["old"][1] == [8.235494, "over", None, "Lean", False]
    assert rows["cached"] == rows["offline"] == rows["missing"] == rows["changed"] == [
        [7.060453, None, None, None, False],
        [7.060453, None, "starter_change", None, True],
        [7.060453, None, "cap", None, True],
    ]
    assert rows["exact"] == rows["changed"][0]
    assert rows["badSourceCal"] == rows["noSource"]
    assert rows["near"] == rows["wrongCal"] == rows["noSource"] == rows["badLink"] == [
        None, None, "starter_change", None, True
    ]
    assert rows["untrusted"][:2] == [[None, None, "starter_change", None, True]] * 2
    assert rows["reconfirmed"] == rows["old"][:2] + rows["changed"][2:]
