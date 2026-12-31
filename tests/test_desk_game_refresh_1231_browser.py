"""Manual game references are user initiated. No live traffic, no app asset mutation."""
from urllib.parse import urlsplit,parse_qs
import time
import pytest
from tests.test_desk_sports_1231_browser import member,browser,env,ROW,ready
from tests.test_board_first_1222 import stamp,line,board_of


CHECK="[data-desk=check-games]"
PRICES=".pgd-game a[href*='event=']"
FALLBACK=".pgd-match-link[href*='event=']"
NHL="/#/tools?v3=markets&lg=nhl&scope=games"

@pytest.fixture
def staged(member):
    p,url,calls,mode=member
    rows,passive,primary=[],[],[]
    now=int(time.time())
    def board_and_line(r):
        u=urlsplit(r.request.url)
        args=parse_qs(u.query)
        sport=args.get('sport',[''])[0]
        if sport!='nhl': return r.fallback()
        rec=line(17,now,sport=sport,player='NHL',offer__revision="v1",period='full_game',
                 game="nhl:espn:71",event__teams=["ATL","BOS"],event__label="ATL @ BOS",
                 event__id_kind='canonical',player__team="ATL",player__opponent="BOS",scout__projection=11.5)
        if u.path.endswith('/board'):
            return r.fulfill(body=board_of([rec],sport=sport,board_at=stamp(now)),content_type="application/json")
        assert args['id']==['u17'] and args['book']==['underdog']
        return r.fulfill(json={"record":rec,"games":[],"books":[]})
    p.route(url+"/api/upgrade/board?*",board_and_line)
    p.route(url+"/api/upgrade/line?*",board_and_line)
    def handler(r):
        u=urlsplit(r.request.url)
        sport=parse_qs(u.query).get("sport",[""])[0]
        assert u.hostname=="127.0.0.1"
        if u.path.endswith("research-games"):
            passive.append(sport)
            return r.fulfill(json={"sport":sport,"pending":True,"events":{}})
        rows.append((sport,r.request.headers.get("x-upgrade-member")))
        doc={"sport":sport,"events":{sport+":espn:71":{"teams":["ATL","BOS"],"prices":[.6,.4],"kind":"chance",
                "source":"Polymarket","seen_at":stamp(now-1),"expires_at":stamp(now+120)}}}
        if mode.get("empty"): doc["events"]={}
        if mode.get("wrong"): doc["sport"]="cbb"
        if mode.get("denyTeam"):return r.fulfill(status=409,json={"error":"account_changed"})
        if mode.get("expired"):doc["events"][sport+":espn:71"]["expires_at"]=stamp(now-10)
        if mode.get("late"):
            primary.append((r,doc));return
        return r.fulfill(json=doc,headers={"X-Served-At":stamp(int(time.time()))})
    p.route(url+"/api/upgrade/research-games?*",handler)
    p.route(url+"/api/upgrade/team-odds?*",handler)
    return p,url,rows,passive,mode,primary


def load(staged):
    p,url,rows,passive,mode,primary=staged
    p.goto(url+NHL)
    p.locator(CHECK).wait_for()
    p.locator(FALLBACK).wait_for()
    assert "nhl" in passive and not rows
    return p


def test_manual_to_real_member_card(staged):
    p,url,rows,passive,mode,primary=staged
    load(staged)
    with p.expect_response("**/api/upgrade/research-games?sport=nhl"):
        p.locator('[data-desk=refresh]').first.click()
    p.locator(CHECK).wait_for()
    assert not rows
    p.locator(CHECK).click()
    p.locator(PRICES).wait_for()
    assert len(rows)==1 and rows[0][0]=="nhl" and rows[0][1]
    text=p.locator(".pgd-game").inner_text()
    assert "Polymarket" in text and "Midpoint" in text and "60.0%" in text and "40.0%" in text
    assert not p.locator(FALLBACK).count()
    p.locator(PRICES).click()
    ready(p,"nhl")
    p.locator(ROW).click()
    research=p.locator(".pgd-overlay [data-desk=card]")
    research.wait_for()
    research.click()
    p.locator("#hub-detail[data-id='nhl|underdog|u17']").wait_for()
    # The card can use an inline sentence or separate Projection and Line cells.
    p.wait_for_function(r"""()=>{
      const t=document.querySelector('#hub-detail')?.innerText || '';
      return /(?:Projected|Projection)\s+11\.5\b/.test(t) && /(?:line |Over )10\.5\b/i.test(t)
        && performance.getEntriesByType('resource').some(e=>e.name.includes('/api/upgrade/line?'));
    }""")
    paths=p.evaluate("performance.getEntriesByType('resource').map(e=>e.name).filter(n=>n.includes('/api/upgrade/line?'))")
    assert any(parse_qs(urlsplit(path).query)=={'sport':['nhl'],'book':['underdog'],'id':['u17']} for path in paths)
    assert "Player NHL" in p.locator("#hub-detail").inner_text()
    assert 'not be verified' not in p.locator("#hub-detail").inner_text()
    assert [s for s,_ in rows].count('nhl')==1


def test_manual_double_tap_and_cooldown(staged):
    p,url,rows,passive,mode,primary=staged
    mode["empty"]=True
    load(staged)
    p.locator(CHECK).evaluate("b=>{b.click();b.click()}")
    p.get_by_text("Allow two minutes",exact=False).wait_for()
    assert len(rows)==1
    assert not p.locator(CHECK).count()
    p.locator(FALLBACK).click()
    ready(p,"nhl")
    p.go_back()
    p.get_by_text("Allow two minutes",exact=False).wait_for()
    assert len(rows)==1


@pytest.mark.parametrize('modeKey',['wrong','expired'])
def test_no_unsupported_prices(staged,modeKey):
    p,url,rows,passive,mode,primary=staged
    mode[modeKey]=True
    load(staged)
    p.locator(CHECK).click()
    p.locator("[data-desk=retry-games]" if modeKey=="wrong" else ".pgd-game-status:has-text('two minutes')").wait_for()
    assert not p.locator(PRICES).count()
    assert len(rows)==1


@pytest.mark.parametrize('clear',['sport','account'])
def test_late_never_lands_elsewhere(staged,clear):
    p,url,rows,passive,mode,primary=staged
    mode['late']=True
    load(staged)
    with p.expect_request("**/api/upgrade/team-odds?sport=nhl"):
        p.locator(CHECK).click()
    p.locator(".pgd-game-status, .pgd-note:has-text('Checking game prices')").first.wait_for()
    if clear=="sport":
        p.evaluate("location.hash='#/tools?v3=markets&lg=cbb&scope=games'")
        p.get_by_text("Checking another league",exact=False).wait_for()
    else:
        p.evaluate("document.dispatchEvent(new Event('scout:account-changed'))")
        p.locator(".pgd").wait_for(state="detached")
    assert primary
    route,doc=primary.pop()
    route.fulfill(json=doc,headers={"X-Served-At":stamp(int(time.time()))})
    if clear=='sport':
        p.locator(CHECK).wait_for()
        assert "cbb" in p.locator(FALLBACK).get_attribute("href")
    assert not p.locator(PRICES).count()
    assert len(rows)==1


def test_non_reference_games_unaffected(staged):
    p,url,rows,passive,mode,primary=staged
    p.goto(url+NHL.replace('nhl','nba'))
    p.locator(PRICES).wait_for()
    assert not p.locator(CHECK).count()
    assert not rows and not passive


def test_all_8_reference_sports_one_user_click_each(staged):
    p,url,rows,passive,mode,primary=staged
    chosen=['nhl','cbb','cfb','wnba','mlb','dota','valorant','cod']
    load(staged)
    for i,sport in enumerate(chosen):
        if i:
            p.evaluate("s=>{location.hash='#/tools?v3=markets&lg='+s+'&scope=games'}",sport)
            p.locator(FALLBACK+"[href*='lg="+sport+"']").wait_for()
        p.locator(CHECK).wait_for()
        assert len(rows)==i
        p.locator(CHECK).click()
        p.locator(PRICES+"[href*='lg="+sport+"']").wait_for()
    assert [s for s,_ in rows]==chosen
    assert len(set(owner for _,owner in rows))==1 and rows[0][1]


def test_join_member_card_request(staged):
    p,url,rows,passive,mode,primary=staged
    load(staged)
    mode['late']=True
    with p.expect_request("**/api/upgrade/team-odds?sport=nhl"):
        p.evaluate("()=>{ window.sharedRead=window.ScoutV3.teamPrices.read('nhl') }")
    p.locator(CHECK).click()
    route,doc=primary.pop()
    route.fulfill(json=doc,headers={"X-Served-At":stamp(int(time.time()))})
    p.locator(PRICES).wait_for()
    assert len(rows)==1
