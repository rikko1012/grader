"""CS2 on phones: Add 0U ends with the pick, the Test line box is whole, the game log and folds fit. Made-up players only."""
import base64
import json

import pytest

import research_focus
from tests.test_app_frame_1222_browser import APP, SAFARI, app, env, webkit  # noqa: F401
from tests.test_cs2_personal_0u_1231 import MIXED
from tests.test_cs2_personal_buttons_1231_browser import cs2_source
from tests.test_player_splits_browser import FIXTURE, switches  # noqa: F401
from tests.test_ui_v3_board_browser import ROW

SIZES = [(APP, 320, 568), (APP, 402, 778), (SAFARI, 390, 844), (SAFARI, 375, 720)]
BOARD = """() => { const right=(n,t)=>{ if(!n)return null; const r=document.createRange(); r.selectNodeContents(n); const a=[...r.getClientRects()].filter(x=>x.width); return a.length?Math.max(...a.map(x=>x.right)):null; };
  return [...document.querySelectorAll('#hub-rows>tr.pg-card')].map(t=>{ const a=t.querySelector('.h-add'), c=t.getBoundingClientRect(), b=a.getBoundingClientRect(), own=a.hasAttribute('data-own-0u'),
    s=getComputedStyle(a), be=getComputedStyle(a,'::before');
    return {sub:t.classList.contains('is-sub'), own, card:c.right, add:own?right(a):b.left+parseFloat(be.left)+parseFloat(be.width), bet:right(t.querySelector('.pc-bet')), stat:right(t.querySelector('.pc-stat')), left:own?right(a)-a.scrollWidth:0,
      w:b.width, h:b.height, inside:own?(()=>{const r=document.createRange();r.selectNodeContents(a);const x=r.getBoundingClientRect();return [+(x.left-b.left).toFixed(1),+(b.right-x.right).toFixed(1),+x.width.toFixed(1)]})():null, fits:a.scrollWidth<=a.clientWidth+1, words:a.innerText, font:s.fontSize, color:s.color}; }); }"""


def start(app, webkit, monkeypatch, ua, w, h, theme, setup=None):  # noqa: F811
    new = webkit.new_context
    monkeypatch.setattr(webkit, "new_context", lambda **kw: new(is_mobile=True, device_scale_factor=2, **kw))
    monkeypatch.setenv("SCOUT_APP_SCALE", "0.75")
    p = app(ua=ua, w=w, h=h, theme=theme, setup=setup, path="/#/board?sport=cs2")
    p.evaluate("document.fonts.ready.then(()=>true)")
    if ua == APP:
        assert abs(p.evaluate("visualViewport.scale") - .75) < .01
    return p


@pytest.mark.parametrize("main", [True, False], ids=["main", "sub"])
@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("ua,w,h", SIZES, ids=["app320", "app402", "web390", "web375"])
def test_add_0u_edge(app, webkit, env, monkeypatch, ua, w, h, theme, main):  # noqa: F811
    cs2_source(env, monkeypatch)
    if main:                                                             # the kills pick is the player's only prop: the main card carries Add 0U
        env.rows[:] = [r for r in env.rows if r["prop"] == "kills"]
    p = start(app, webkit, monkeypatch, ua, w, h, theme)
    for b in p.locator("#hub-rows .h-prop-toggle").all()[:3]:
        b.evaluate("b=>b.click()")
    p.wait_for_timeout(500)
    rows = p.evaluate(BOARD)
    own = [r for r in rows if r["own"]]
    top = [r for r in rows if not r["sub"]]
    pick = sorted({round(r["card"] - r["bet"], 1) for r in top if r["bet"]})
    add = sorted({round(r["card"] - r["add"], 1) for r in own})
    circle = sorted({round(r["card"] - r["add"], 1) for r in rows if not r["own"]})
    a = own[0] if own else {}
    msg = json.dumps([w, "main" if main else "sub", theme, len(own), pick, add, circle, a.get("inside"), a.get("words")])
    assert own and a["words"] == "Add 0U" and len(pick) == 1 and all(abs(x - pick[0]) <= 1 for x in add), msg


EDGE = """async ([src, box]) => { const im=new Image(); im.src='data:image/png;base64,'+src; await im.decode(); const c=document.createElement('canvas'); c.width=im.width; c.height=im.height; const g=c.getContext('2d'); g.drawImage(im,0,0);
  const px=(x,y)=>[...g.getImageData(Math.max(0,Math.min(im.width-1,Math.round(x))),Math.max(0,Math.min(im.height-1,Math.round(y))),1,1).data].slice(0,3), W=im.width, H=im.height, out={};
  // the strongest pixel of the first five rows at five places along the top and the bottom edge
  const far=(a,b)=>Math.abs(a[0]-b[0])+Math.abs(a[1]-b[1])+Math.abs(a[2]-b[2]);
  for(const [name,y0,dir] of [['top',0,1],['bottom',H-1,-1]]) out[name]=[.15,.35,.5,.65,.85].map(f=>{ const base=px(W*f,y0+dir*9); return Math.max(...[0,1,2,3].map(i=>far(px(W*f,y0+dir*i),base))); });
  return [W,H,out]; }"""


def card(app, webkit, monkeypatch, ua, w, h, theme):  # noqa: F811
    monkeypatch.setenv("SCOUT_CARDS_READY", "0")
    monkeypatch.setattr(research_focus, "enabled", lambda: True)
    p = start(app, webkit, monkeypatch, ua, w, h, theme, setup=lambda page: page.add_init_script("window.qaCase='ok';" + FIXTURE))
    p.locator(ROW + " .h-player").first.evaluate("e=>e.click()")
    p.locator("#hub-detail .v3s-tools .v3s-step").first.wait_for()
    return p


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("ua,w,h", SIZES[:3], ids=["app320", "app402", "web390"])
def test_test_line_outline(app, webkit, env, monkeypatch, ua, w, h, theme):  # noqa: F811
    p = card(app, webkit, monkeypatch, ua, w, h, theme)
    p.locator("#hub-detail .v3p-picker3 select").select_option("results")
    step = p.locator("#hub-detail .v3s-tools .v3s-step").first
    step.evaluate("n=>n.scrollIntoView({block:'center'})")
    p.wait_for_timeout(500)
    shot = base64.b64encode(step.screenshot()).decode()
    got = p.evaluate(EDGE, [shot, None])
    info = step.evaluate("""n=>{ const i=n.querySelector('input'), l=n.querySelector('label'), s=n.querySelector('label span'), r=x=>{const b=x.getBoundingClientRect();return [b.left,b.top,b.right,b.bottom].map(Math.round)};
      const t=document.createRange(); t.selectNodeContents(s); return {step:r(n),input:r(i),word:r(t),w:i.scrollWidth-i.clientWidth, v:i.value, bg:getComputedStyle(i).backgroundColor, fs:getComputedStyle(i).fontSize, pad:getComputedStyle(i).paddingTop}; }""")
    msg = json.dumps([w, theme, got, info])
    print(msg)
    for side in ("top", "bottom"):
        a = got[2][side]
        assert min(a) > 12 and max(a) - min(a) < 60, msg
    x0, y0, x1, y1 = info["step"]
    assert info["input"][1] >= y0 - 1 and info["input"][3] <= y1 + 1 and info["w"] <= 1, msg


LOG = """() => { const d=document.querySelector('#hub-detail .v3s-log'); d.open=true; const s=d.querySelector('.v3p-c2__scroll'), c=s.getBoundingClientRect(), th=[...d.querySelectorAll('thead th')];
  return {n:th.length, names:th.slice(0,6).map(x=>x.innerText.trim()), right:Math.round(c.right), cols:th.slice(0,6).map(x=>Math.round(x.getBoundingClientRect().right)), text:[...d.querySelectorAll('tbody tr:nth-child(1) td')].slice(0,5).map(x=>{const r=document.createRange();r.selectNodeContents(x);return Math.round(r.getBoundingClientRect().right)}), pad:getComputedStyle(th[1]).padding, font:getComputedStyle(d.querySelector('td')).fontSize}; }"""


@pytest.mark.parametrize("name", ["Fixture", "Example Esports"])
@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("ua,w,h", SIZES[:3], ids=["app320", "app402", "web390"])
def test_game_log_columns(app, webkit, env, monkeypatch, ua, w, h, theme, name):  # noqa: F811
    monkeypatch.setitem(globals(), "FIXTURE", FIXTURE.replace("'Fixture '+String(i+1).padStart(2,'0')", "'%s '+String(i+1).padStart(2,'0')" % name))
    p = card(app, webkit, monkeypatch, ua, w, h, theme)
    p.locator("#hub-detail .v3p-picker3 select").select_option("results")
    p.wait_for_timeout(400)
    got = p.evaluate(LOG)
    p.wait_for_timeout(300)
    got = p.evaluate(LOG)
    wide = p.evaluate("getComputedStyle(document.querySelector('#hub-detail')).containerType+' '+document.querySelector('#hub-detail').clientWidth")
    msg = json.dumps([w, name[:3], got["right"], got["cols"], got["text"], got["pad"], got["font"], wide])
    print(msg)
    over = p.evaluate("document.querySelector('#hub-detail').scrollWidth-document.querySelector('#hub-detail').clientWidth")
    assert over <= 1 and (w != 402 or name != "Fixture" or got["text"][4] <= got["right"]), msg      # a long opponent scrolls inside the table
    assert w != 402 or name != "Fixture" or got["cols"][4] <= got["right"] + 1, msg


FOLD = """() => { const box=document.querySelector('#hub-detail'), body=document.querySelector('#hub-card-body'), was=box.dataset.v3tab, scale=visualViewport.scale, out=[]; box.dataset.v3tab='game';
  const w=document.createElement('div'); w.className='h-fx-wrap'; w.innerHTML=['cs2-hltv','cs2-env'].map((k,i)=>'<details class="h-fx" data-fx="'+k+'"'+(i?' open':'')+'><summary>Made up fold<small>12 maps</small></summary><div class="h-fx-body"><p>Words of the fold</p></div></details>').join(''); body.append(w);
  for(const d of w.children){ const n=d.firstChild, b=n.getBoundingClientRect(), f=d.getBoundingClientRect(), c=n.nextSibling.getBoundingClientRect(), s=getComputedStyle(d); out.push([Math.round(b.height*scale),Math.round(b.top-f.top),Math.round(f.bottom-b.bottom),d.open,n.scrollWidth-n.clientWidth,Math.round(f.height),s.backgroundColor,s.marginTop]); }
  w.remove(); box.dataset.v3tab=was; return out; }"""


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("ua,w,h", SIZES[:3], ids=["app320", "app402", "web390"])
def test_fold_headers(app, webkit, env, monkeypatch, ua, w, h, theme):  # noqa: F811
    p = card(app, webkit, monkeypatch, ua, w, h, theme)
    got = p.evaluate(FOLD)
    assert len(got) == 2 and all(f[0] >= (44 if ua == APP else 30) and f[4] <= 1 for f in got), json.dumps([w, theme, got])


@pytest.mark.parametrize("ua,w,h", SIZES[:3], ids=["app320", "app402", "web390"])
def test_no_tab_is_wider_than_the_card(app, webkit, env, monkeypatch, ua, w, h):  # noqa: F811
    p = card(app, webkit, monkeypatch, ua, w, h, "dark")
    tabs = p.locator("#hub-detail .v3p-picker3 option").evaluate_all("o=>o.map(x=>x.value).filter(Boolean)")
    assert "duo" in tabs, tabs
    wide = []
    for tab in tabs:
        p.locator("#hub-detail .v3p-picker3 select").select_option(tab)
        p.wait_for_timeout(500)
        got = p.evaluate("""() => { const d=document.querySelector('#hub-detail'), R=d.getBoundingClientRect().left+d.clientWidth;
      const free=n=>{ for(let x=n.parentElement;x&&x!==d;x=x.parentElement) if(getComputedStyle(x).overflowX!=='visible') return false; return true; };
      const out=[...d.querySelectorAll('*')].filter(n=>n.getClientRects().length&&n.getBoundingClientRect().right>R+1&&free(n));
      return [d.scrollWidth,d.clientWidth,out.slice(0,12).map(n=>[n.tagName,String(n.className.baseVal??n.className).slice(0,40),(n.textContent||'').trim().slice(0,24),Math.round(n.getBoundingClientRect().left-R),Math.round(n.getBoundingClientRect().right-R)])]; }""")
        if got[0] > got[1] + 1:
            wide.append([tab, *got])
    assert not wide, json.dumps([w, wide])
