"""A named, versioned fixture proves both sides of the market-compare screen. No live prices."""
import datetime as dt

import pytest

from tests.test_upgrade_browser import browser, context, env, no_h_scroll  # noqa: F401
from tests.test_ui_v3_board_browser import PROD_FLAGS, ROW
from tests.test_research_views_browser import capture, select_view


def _price_route(rows, route):
    import time

    at = int(time.time() - 2) * 1000
    since = dt.datetime.fromtimestamp(at / 1000, dt.timezone.utc).isoformat()
    until = at + 60_000
    response = {}
    for i, r in enumerate(rows):
        o = r["offer"]
        ident = ["nba", o["platform"], o["offer_id"], o["revision"], r["event"]["id"],
                 r["player"]["id"], r["player"]["key"], r["market"]["stat"], r["market"]["period"],
                 "standard", r["scout"]["read_rev"], o["seen_at"], r["event"]["start_utc"], o["line"]]
        if i == 2:
            ident[3] = "earlier-revision"
        item = dict(id=ident, side="over", pm=[
            dict(platform="kalshi", implied_over=.49, implied_under=.51, line=o["line"],
                 until=at + 300_000, seen_at=since, held=False, edge=.13),
            dict(platform="polymarket", implied_over=.46, implied_under=.54, line=o["line"],
                 until=at + 300_000, seen_at=since, held=False, edge=.16)])
        if i != 1:
            item["fair"] = dict(excl_push=True, sharp_book=False, p_over=.51, p_under=.49,
                                books=["fanduel", "betrivers"], families=2,
                                until=until, gap=.11, disagree=True)
        response[r["key"]] = item
    route.fulfill(json=dict(version="mcol-1", sport="nba", at=at, until=until, rows=response))


def _board(rows, route):
    response = route.fetch()
    if not response.ok:
        route.fulfill(response=response)
        return
    data = response.json()
    now = (dt.datetime.now(dt.timezone.utc)-dt.timedelta(seconds=30)).isoformat()
    rows.clear()
    for i, r in enumerate(data["records"][:3]):
        o = r["offer"]
        r["state"] = {"kind": "ok"}
        r.update(sport="nba", key="fixture-compare-" + str(i))
        r["market"].update(line_type="standard", period="full_game")
        r["event"].update(status="scheduled")
        r["player"]["id"] = "example-"+str(i)
        if i == 1:
            r["player"]["name"] = "Alexander Montgomery-Richardson"
        o.update(seen_at=now, revision="v2", platform="prizepicks", platform_label="PrizePicks")
        for side in ["over", "under"]:
            o[side].update(offered=True, payout=1)
        r["scout"].update(side="over", p_side=.62, p_over=.62, p_under=.38, p_push=0, read_rev="scout-v2",
                          shown=None, letter_held=False, uncalibrated=False, hold=None, chance_withheld=False)
        r["parity"] = dict(be=3**-.5, entry="PrizePicks Power 2-pick")
        r["payout"] = dict(modifier="standard", basis="pp_power2",
                           break_even=dict(over=3**-.5, under=3**-.5))
        rows.append(r)
    data["records"] = rows
    route.fulfill(response=response, json=data)


@pytest.mark.parametrize("width,theme", [(390, "dark"), (320, "light"), (1280, "dark")])
def test_consensus_filters_and_locked_prices(browser, env, monkeypatch, width, theme):
    for flag in PROD_FLAGS + ("SCOUT_UI_V3",):
        monkeypatch.setenv(flag, "1")
    ctx = context(browser, env, dict(width=width, height=850))
    ctx.add_init_script(f"localStorage.setItem('scout-theme', '{theme}')")
    rows, errors = [], []
    ctx.route("**/api/upgrade/board?sport=nba*", lambda route: _board(rows, route))
    ctx.route("**/api/upgrade/market-column?sport=nba*", lambda route: _price_route(rows, route))
    p = ctx.new_page()
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.set_default_timeout(12000)
    try:
        p.goto(env.url + "/#/board?sport=nba")
        p.wait_for_selector(ROW)
        assert len(rows) == 3
        select_view(p, "signals")
        p.locator(".rx-sources").first.wait_for()
        cards = p.locator(".rx-signals>article")
        assert cards.count() == 2  # the third pointed at a previous revision
        assert "2 independent sources" in cards.first.inner_text()
        assert "Price only" in cards.first.inner_text()
        assert "Contract price only" in cards.nth(1).inner_text()
        assert "11.0 pts" in cards.first.inner_text()
        assert "16.0 pts" not in cards.first.inner_text()
        no_h_scroll(p)
        capture(p, f"compare-{width}-{theme}", p.locator(".rx-signals"))
        choice = p.locator("[data-rxf=signals]")
        choice.select_option("split")
        assert cards.count() == 1
        choice.select_option("contracts")
        assert cards.count() == 2
        choice.select_option("wide")
        assert cards.count() == 1
        choice.select_option("both")
        assert not cards.count()
        p.locator("[data-rx=resetSignal]").click()
        assert cards.count() == 2
        assert not errors, errors
    finally:
        ctx.close()


def _paired_board(route, *, sample=None):
    """A single prop with different standard quotes on two eligible apps."""
    import copy
    response = route.fetch()
    data = response.json()
    r = data['records'][0]
    now = dt.datetime.now(dt.timezone.utc)
    seen = (now-dt.timedelta(seconds=40)).isoformat()
    start = (now+dt.timedelta(hours=3)).isoformat()
    r.update(state={'kind': 'ok'}, sport='nba', inventory_only=False)
    r['event'].update(start_utc=start, lock_utc=start, status='scheduled', teams=['UTA', 'CLE'])
    r['market'].update(stat='points', stat_label='Points', line_type='standard', period='full_game')
    r['player'].update(key='test:case', id='test:1', name='Contrast Test', team='UTA', opponent='CLE')
    r['scout'].update(side='over', p_side=.625, p_over=.625, p_under=.375, p_push=0, grade='B',
                      hold=None, letter_held=False, offer_fact=None, shown=None, read_rev='v3',
                      chance_withheld=False, uncalibrated=False)
    for side in ['over', 'under']:
        r['offer'][side].update(offered=True, payout=1)
    r['payout'] = dict(modifier='standard', basis='pp_power2', break_even=dict(over=3**-.5, under=3**-.5))
    r['parity'] = dict(be=3**-.5, entry='PrizePicks Power 2-pick')
    r['offer'].update(seen_at=seen, revision='v2', platform='prizepicks', platform_label='PrizePicks',
                      offer_id='sp-120', line=15.5)
    alt = copy.deepcopy(r)
    alt['offer'].update(platform='underdog', platform_label='Underdog', offer_id='sp-121', line=16.5)
    alt['payout'] = dict(modifier='standard', basis='ud_power2', break_even=dict(over=3.5**-.5, under=3.5**-.5))
    alt['scout'].update(side='under', p_side=.51, p_over=.49, p_under=.51, grade='C')
    data['records'] = [r, alt]
    if sample is not None:
        data['records'] = []
        for i, name in enumerate(('Jo Edwards','Adrian Boyd','Tyree Jackson','Small sample','Changed offer')):
            q = copy.deepcopy(r)
            key = 'test-row-'+str(i)
            q['player'].update(name=name, key=key, id=key)
            q['offer']['offer_id'] = key
            q['payout']['edge_vs_own_break_even'] = .625-3**-.5
            q['scout']['units'] = 0
            data['records'].append(q)
        sample.update(event=r['event']['id'])
    route.fulfill(response=response, json=data)


@pytest.mark.parametrize("width,theme", [(320, "light"), (390, "dark"), (1440, "dark")])
def test_every_platform_and_current_price_sheet(browser, env, monkeypatch, width, theme):
    for flag in PROD_FLAGS + ("SCOUT_UI_V3", "SCOUT_PUBLIC_RECORD"):
        monkeypatch.setenv(flag, '1')
    c = context(browser, env, dict(width=width, height=844))
    c.add_init_script(f"localStorage.setItem('scout-theme','{theme}')")
    c.route("**/api/upgrade/board?sport=nba*", lambda route: _paired_board(route))
    c.route("**/api/record?sport=nba*", lambda r: r.fulfill(json=dict(status={}, bands=[
        dict(name="50-55%", wins=5, losses=4), dict(name="60-65%", wins=2, losses=2)])))
    p = c.new_page()
    p.set_default_timeout(8500)
    errors = []
    p.on('pageerror', lambda e: errors.append(str(e)))
    try:
        p.goto(env.url + "/#/board?sport=nba")
        p.wait_for_selector(ROW)
        apps = p.locator(".rx-book-list")
        apps.click()
        assert 'PrizePicks' in p.locator('.rx-book-menu').inner_text()
        assert 'Underdog' in p.locator('.rx-book-menu').inner_text()
        p.locator('.rx-book-menu [data-rid=underdog]').click()
        assert p.locator('#hub-platform button[aria-pressed=true]').get_attribute('data-id') == 'underdog'
        assert 'UD' in apps.inner_text()
        apps.click()
        p.locator('[data-rx=manage]').click()
        assert p.locator('dialog [data-rx=selectAll]').is_visible()
        p.keyboard.press('Escape')
        apps.click()
        p.locator('.rx-book-menu [data-rid=all]').click()
        assert p.locator('#hub-platform button[aria-pressed=true]').get_attribute('data-id') == 'all'
        if width == 1440:
            chips = p.locator(ROW).first.locator('.rx-inline button')
            assert chips.count() == 2 and '15.5' in chips.all_text_contents()[0] + chips.all_text_contents()[1]
            assert chips.first.is_visible()
            link = p.locator(ROW+' a.rx-grade-link').first
            href = link.get_attribute('href')
            assert href in ('/record#nba/props/60-65%25', '/record#nba/props/50-55%25')
            with c.expect_page() as opened:
                link.click()
            t = opened.value
            t.wait_for_selector('tr.record-target[aria-current=true]', timeout=9000)
            assert t.locator('tr.record-target').count() == 1
            assert href.endswith(t.locator('tr.record-target td').first.text_content().replace('%', '%25'))
            t.close()
            assert not p.locator('#hub-detail').is_visible()
        select_view(p,'gaps')
        p.locator('.rx-more-quotes').first.click()
        drawer = p.locator('dialog[open] .rx-drawer')
        assert drawer.locator('.rx-offer').count() == 2
        assert ['15.5','16.5'] == drawer.locator('.rx-offer b').all_text_contents()
        no_h_scroll(p)
        p.keyboard.press('Escape')
        assert not errors, errors
    finally:
        c.close()


def test_game_prices_require_current_exact_source_event_and_scope(browser, env, monkeypatch):
    from tests.test_ui_v3_board_browser import open_board
    c, p = open_board(browser,env,monkeypatch,'/#all-sports',dict(width=390,height=844),'dark')
    try:
        results = p.evaluate("""() => {
            const now = Date.now(), ts = n => new Date(now+n).toISOString();
            const show = (modify) => {
                const r = {sport:'nba', player:{team:'UTA', opponent:'CLE', key:'nba:player:1'},
                  event:{id:'nba:espn:123',status:'scheduled',teams:['UTA','CLE'],start_utc:ts(3000000)},
                  market:{period:'full_game', stat:'points'},scout:{},offer:{}};
                const quote = {event_id:r.event.id,teams:['UTA','CLE'],kind:'american',source:'Example book',
                  prices:[120,-140],seen_at:ts(-15000),expires_at:ts(600000),
                  spread:{lines:[1.5,-1.5],prices:[-110,-110]},total:{line:241,prices:[-109,-111]}};
                const tonight={odds_expires_at:quote.expires_at,odds_seen_at:quote.seen_at,
                  odds_kind:quote.kind,odds_source:quote.source,game_books:[quote]};
                modify(r,quote,tonight);
                const doc={},head={__v3Card:{doc,now:()=>now}};
                const out=window.ScoutV3.playerExtras({r,doc,head,research:{tonight},side:'over'});
                const el=document.createElement('div');el.innerHTML=out?.matchup||'';
                return el.querySelector('.rx-match-quote')?.textContent||'';
            };
            return [
              show(()=>{}),show(r=>r.sport='nfl'),
              show((r,q)=>q.teams.reverse()), show((r,q)=>q.event_id='other-game'),
              show((r,q)=>q.seen_at=ts(2000)),show((r,q)=>q.prices=[-110,0]),
              show((r,q,h)=>h.game_books.push({...q})), show(r=>r.event.lock_utc=ts(-1)),
              show(r=>r.player.opponent='TOR'), show(r=>r.event.status='started'),
              show((r,q)=>q.expires_at=ts(-10)), show((r,q)=>q.seen_at=ts(-1900000)),
              show((r,q,h)=>h.odds_source='Other book')
            ];
        }""")
        assert all(word in results[0] for word in ('+120','-140','Spread','Total','241','CLE','UTA'))
        assert results[1] == results[0]
        assert not any(results[2:]), results
    finally:
        c.close()


@pytest.mark.parametrize('size,theme', [(390, 'dark'), (1440, 'light'), (320, 'dark')])
def test_discovery_rank_never_recovers_small_or_moved_groups(browser, env, monkeypatch, size, theme):
    """Only the linked, active offer with ten independent trackers can be shown."""
    import time
    for flag in PROD_FLAGS + ('SCOUT_UI_V3', 'SCOUT_PUBLIC_RECORD'):
        monkeypatch.setenv(flag, '1')
    c = context(browser, env, dict(width=size, height=854))
    c.add_init_script(f"localStorage.setItem('scout-theme','{theme}')")
    sample = {}
    c.route('**/api/upgrade/board?sport=nba*', lambda route: _paired_board(route, sample=sample))

    def aggregate(route):
        rows = [['nba','prizepicks','test-row-'+str(i),16.5 if i==4 else 15.5,
                 sample['event'],'standard',a,b] for i,(a,b) in
                enumerate(((52,9),(10,31),(6,4),(9,0),(12,18)))]
        route.fulfill(json=dict(at=int(time.time()), minimum=10, kind='tracked', rows=rows+[rows[0],[],None]))

    c.route('**/api/upgrade/community', aggregate)
    p = c.new_page()
    errors = []
    p.on('pageerror',lambda message: errors.append(str(message)))
    p.set_default_timeout(9000)
    try:
        p.goto(env.url+'/#/board?sport=nba')
        p.wait_for_selector(ROW)
        select_view(p,'community')
        p.locator('[data-cs=view][data-v=tracked]').click()      # community-1223: members' slips lead the tab, tracked lines are one tap away
        p.locator('.rx-heat').first.wait_for()
        visible = p.locator('.rx-heat article')
        assert visible.count() == 3
        names = p.locator('.rx-heat').inner_text()
        assert 'Small sample' not in names and 'Changed offer' not in names
        assert '≈60' in names and '41 members' in names
        assert '0U' in names and 'Opposite sides' in names
        assert 'Jo Edwards' not in p.locator('.rx-discovery').inner_text()
        assert 'Tyree Jackson' in p.locator('.rx-discovery').inner_text()
        no_h_scroll(p)
        assert p.locator('.rx-discovery h3').evaluate("""el=>getComputedStyle(el).color===
            getComputedStyle(el.closest('.rx-body')).color""")
        p.locator('.rx-heat article').first.evaluate("el=>el.scrollIntoView({block:'center'})")
        capture(p,f'members-{size}-{theme}')
        p.locator('[data-rxf=crowd]').select_option('opposed')
        assert visible.count() == 1 and 'Adrian Boyd' in visible.first.inner_text()
        p.locator('[data-rxf=crowd]').select_option('both')
        assert visible.count() == 2
        assert not errors,errors
    finally:
        c.close()
