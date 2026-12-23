"""qa-boards-1210 (owner 2026-12-10 "make sure the site isn't bugged"): the player card (layout 3, the member default) in a real browser.

boards-1 / boards-2: an OS set to light with no saved theme turned the board light but kept the card dark, while every card text
coloured by the --sc-* ink followed the OS - 1.04:1 text (Back, role, countdown, start date, tile values, the results table, Open in
...) and a light-grey phone action bar on the dark card. Here the card is read in four states (OS light / dark with no saved theme,
saved light / dark) on every research tab at 390 and 1280 px and no visible text may fall under 3:1 against what it sits on.
boards-13: the phone matchup line wraps instead of running past the edge. boards-12: the big chance never overlaps Grade / Stake.
Real Handler, fixture data only. V3_SHOTS=<folder> keeps a screenshot per state."""
import os

import pytest

from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401
from tests.test_card_factors_browser import WANT, FLAGS
from tests.test_ui_v3_player_browser import PHONE, DESK, setup
from tests.test_ui_v3_card_layout3_browser import open3, tabs3, tab3
import whop_auth
from tests.test_upgrade_browser import OWNER

SHOTS = os.environ.get("V3_SHOTS") or ""
STATES = [("light", None), ("dark", None), ("light", "light"), ("dark", "dark"), ("dark", "light"), ("light", "dark")]
STATE_IDS = ["os-light", "os-dark", "saved-light", "saved-dark", "os-dark-saved-light", "os-light-saved-dark"]

PROBE = """() => {
  /* repair-1222: the new card look draws tints with color-mix (computed as "color(srgb 0-1 ...)") and buttons with a gradient. Both were
     misread (0-1 values taken as 0-255; the colour behind the button instead of the button). Now every colour is read in its own scale,
     see-through layers are blended, and a button's text is held to the worst stop of the button's own gradient. */
  function rgb(c){const m=c.match(/[\\d.]+(?:e-?\\d+)?/g);if(!m)return null;const v=m.map(Number);return /^color\\(srgb/.test(c)?[v[0]*255,v[1]*255,v[2]*255].concat(v.slice(3)):v}
  function lum(c){const a=c.slice(0,3).map(v=>{v/=255;return v<=0.03928?v/12.92:Math.pow((v+0.055)/1.055,2.4)});return 0.2126*a[0]+0.7152*a[1]+0.0722*a[2]}
  function over(c,u){const a=c.length>3?c[3]:1;return [0,1,2].map(i=>c[i]*a+u[i]*(1-a))}
  function bgs(el){if(!el)return [[255,255,255]];const cs=getComputedStyle(el),c=rgb(cs.backgroundColor)||[0,0,0,0];
    let out=(c.length<4||c[3]>=0.995?[c.slice(0,3)]:bgs(el.parentElement).map(u=>over(c,u)));
    if(el.tagName==='BUTTON'&&/gradient\\(/.test(cs.backgroundImage)){const st=(cs.backgroundImage.match(/(?:rgba?|color)\\([^)]*\\)/g)||[]).map(rgb);
      out=out.flatMap(u=>st.map(x=>over(x,u))).concat(st.some(x=>x.length<4)&&st.every(x=>x.length<4||x[3]>=0.995)?[]:out)}
    out.sort((x,y)=>lum(x)-lum(y));return out.length>2?[out[0],out[out.length-1]]:out}
  function op(el){let o=1;for(let e=el;e;e=e.parentElement)o*=parseFloat(getComputedStyle(e).opacity);return o}
  const out=[], card=document.getElementById('hub-detail');
  for (const el of card.querySelectorAll('*')) {
    if (!el.getClientRects().length || getComputedStyle(el).visibility==='hidden') continue;
    if (el.closest('.v3p-dock') && !document.documentElement.classList.contains('v3p-dock-on')) continue;
    const own=[...el.childNodes].filter(n=>n.nodeType===3).map(n=>n.textContent.trim()).join(' ').trim();
    if (!own || own.length>80) continue;
    const r=el.getBoundingClientRect(); if (r.width<2||r.height<2) continue;
    const cs=getComputedStyle(el), fg=rgb(cs.color); if (!fg) continue;
    const a=(fg.length>3?fg[3]:1)*op(el); if (a<0.05) continue;          /* a transparent letter under a photo */
    let ratio=99, b=null;
    for (const g of bgs(el)) { const mix=fg.slice(0,3).map((v,i)=>v*a+g[i]*(1-a)), L1=lum(mix), L2=lum(g), q=(Math.max(L1,L2)+0.05)/(Math.min(L1,L2)+0.05); if (q<ratio) { ratio=q; b=g; } }
    if (ratio<3) out.push({t:own.slice(0,40), ratio:Math.round(ratio*100)/100, fg:cs.color, bg:'rgb('+b.slice(0,3).join(',')+')', cls:String(el.className).slice(0,40), path:[el,el.parentElement,el.parentElement&&el.parentElement.parentElement].filter(Boolean).map(e=>e.tagName.toLowerCase()+(e.className&&typeof e.className==='string'?'.'+e.className.trim().split(' ').filter(Boolean).join('.'):'')).join(' < ')});
  }
  return {card:getComputedStyle(card).backgroundColor, low:out};
}"""


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    for k in FLAGS:
        monkeypatch.setenv(k, "1")


def scheme_page(browser, env, size, scheme, saved):  # noqa: F811
    c = browser.new_context(viewport=size, color_scheme=scheme)
    c.route("https://fonts.*/**", lambda r: r.abort())
    c.route("https://a.espncdn.com/**", lambda r: r.abort())
    c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
    c.add_init_script("try{localStorage.setItem('scout-card-layout','3');" + (f"localStorage.setItem('scout-theme','{saved}')" if saved else "localStorage.removeItem('scout-theme')") + "}catch(e){}")
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.goto(env.url + "/#all-sports")
    p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
    p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
    return c, p


def lum(rgb):
    a = [v / 255 for v in rgb[:3]]
    a = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in a]
    return 0.2126 * a[0] + 0.7152 * a[1] + 0.0722 * a[2]


def parse(c):
    import re
    return [float(x) for x in re.findall(r"[\d.]+", c)]


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
@pytest.mark.parametrize("state", STATES, ids=STATE_IDS)
def test_card_text_readable_in_every_theme_state(browser, env, monkeypatch, size, state):  # noqa: F811
    scheme, saved = state
    setup(env, monkeypatch, saved or scheme)
    c, p = scheme_page(browser, env, size, scheme, saved)
    try:
        want_light = (saved or scheme) == "light"
        low, docked, diag = [], 0, []
        for sport in ("cs2", "nba"):
            open3(p, sport, WANT[sport][0])
            card_bg = parse(p.evaluate("getComputedStyle(document.getElementById('hub-detail')).backgroundColor"))
            # the card follows the same theme as the board around it (it stayed dark on an OS-light device)
            assert (lum(card_bg) > 0.5) == want_light, (sport, state, card_bg)
            for t, _ in tabs3(p):
                tab3(p, t)
                low += [dict(x, sport=sport, tab=t) for x in p.evaluate(PROBE)["low"]]
            if SHOTS:
                os.makedirs(SHOTS, exist_ok=True)
                tab3(p, "results")
                p.screenshot(path=os.path.join(SHOTS, f"theme-{sport}-{size['width']}-{STATE_IDS[STATES.index(state)]}.png"))
            # boards-2: the phone action bar is opaque and readable once the card's own Add has scrolled away
            if size is PHONE:
                tab3(p, tabs3(p)[0][0])        # the Overview: long enough to scroll its own Add away (a short last tab is not)
                p.evaluate("(() => { const d = document.getElementById('hub-detail'); d.scrollTop = d.scrollHeight; })()")
                p.wait_for_timeout(400)
                diag.append(p.evaluate("""(() => { const d = document.getElementById('hub-detail'), a = d.querySelector('#hub-decision [data-hub="detail-add"]') || d.querySelector('#hub-decision');
                  return {sport: '""" + sport + """', top: d.scrollTop, sh: d.scrollHeight, ch: d.clientHeight, add: a ? a.getBoundingClientRect().bottom : null,
                    on: document.documentElement.classList.contains('v3p-dock-on'), dock: !!d.querySelector(':scope > .v3p-dock'), ov: getComputedStyle(d).overflowY}; })()"""))
                if p.evaluate("document.documentElement.classList.contains('v3p-dock-on') && !!document.querySelector('#hub-detail > .v3p-dock')"):
                    docked += 1
                    dock = p.evaluate("""(() => { const d = document.querySelector('#hub-detail > .v3p-dock'), cs = getComputedStyle(d), r = d.getBoundingClientRect();
                      return {bg: cs.backgroundColor, bottom: r.bottom, vh: innerHeight, filter: cs.backdropFilter,
                        nav: (() => { const n = [...document.querySelectorAll('.sc-tabbar.sc-v3-tabs')].find(e => e.getClientRects().length); return n ? n.getBoundingClientRect().top : null; })()}; })()""")
                    bgc = parse(dock["bg"])
                    assert len(bgc) == 3 or bgc[3] >= 0.99, dock          # opaque: nothing behind it shows through
                    assert (lum(bgc) > 0.5) == want_light, dock
                    # d6b050a41 (new look): the bar floats just above the bottom navigation, which stays on screen. Still no empty band
                    # under it, and it never covers the navigation.
                    assert dock["nav"] is not None and 0 <= dock["nav"] - dock["bottom"] <= 24, dock
                    low += [dict(x, sport=sport, tab="dock") for x in p.evaluate(PROBE)["low"]]
                    if SHOTS:
                        p.screenshot(path=os.path.join(SHOTS, f"dock-{sport}-{STATE_IDS[STATES.index(state)]}.png"))
                p.evaluate("(() => { const d = document.getElementById('hub-detail'); d.scrollTop = 0; })()")
            no_h_scroll(p)
            p.locator('#hub-detail [data-hub=card-close]').first.click()
            p.wait_for_function("document.getElementById('hub-card').hidden")
        if SHOTS:
            import json
            with open(os.path.join(SHOTS, f"contrast-{size['width']}-{STATE_IDS[STATES.index(state)]}.json"), "w", encoding="utf-8") as f:
                json.dump(low, f, indent=1)
        assert not low, low
        assert not p.errors, p.errors
        assert docked or size is not PHONE, diag     # the phone bar was really read (the card scrolled past its own Add)
    finally:
        c.close()


CHANCE_GEOM = """(() => { const ch = document.querySelector('#hub-decision > .h-dec-chance'); if (!ch) return null;
  const vis = e => e && e.getClientRects().length && getComputedStyle(e).display !== 'none';
  const big = ch.querySelector(':scope > b'), others = [...ch.querySelectorAll(':scope > :is(.v3p-gl,.v3p-sk,.h-dec-pick,.v3p-lean,.v3p-nog)')].filter(vis);
  if (!vis(big)) return null;
  const r = big.getBoundingClientRect();
  return {big: big.textContent.trim(), overflow: big.scrollWidth > big.clientWidth + 1,
          hits: others.filter(o => { const q = o.getBoundingClientRect(); return q.left < r.right - 1 && q.right > r.left + 1 && q.top < r.bottom - 1 && q.bottom > r.top + 1; }).map(o => o.className + ':' + o.textContent.trim()),
          text: ch.innerText}; })()"""
MATCH_FIT = """(() => { const m = document.querySelector('#hub-detail .v3p-match'); if (!m) return null; const box = document.getElementById('hub-detail').getBoundingClientRect();
  return [...m.querySelectorAll('*')].filter(e => e.getClientRects().length && e.textContent.trim()).map(e => [e.textContent.trim().slice(0, 30), Math.round(e.getBoundingClientRect().right), Math.round(box.right)])
    .filter(x => x[1] > x[2] + 1); })()"""


@pytest.mark.parametrize("size", [{"width": 320, "height": 720}, PHONE, DESK], ids=["320", "390", "1280"])
def test_card_head_and_chance_block_never_overlap(browser, env, monkeypatch, size):  # noqa: F811
    """boards-13: the matchup line ('Starts in ... · Best of 3') stays inside the card (the 9.5em cap of the earlier layouts pushed it off
    a phone); boards-12: the big chance never runs into Grade / Stake (it read '54.8%rade' beside a long Grade value)."""
    setup(env, monkeypatch, "dark")
    c, p = scheme_page(browser, env, size, "dark", "dark")
    try:
        for sport in ("cs2", "lol", "nba", "nfl"):
            open3(p, sport, WANT[sport][0])
            assert p.evaluate(MATCH_FIT) in ([], None), (sport, p.evaluate(MATCH_FIT))
            for side in ("over", "under"):
                p.locator(f'#hub-decision .h-side-toggle button[data-id="{side}"]').click()
                p.wait_for_timeout(250)
                g = p.evaluate(CHANCE_GEOM)
                if g:
                    assert not g["hits"] and not g["overflow"], (sport, side, g)
            no_h_scroll(p)
            p.locator('#hub-detail [data-hub=card-close]').first.click()
            p.wait_for_function("document.getElementById('hub-card').hidden")
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_dota_estimate_says_model_estimate_once(browser, env, monkeypatch, size):  # noqa: F811
    """boards-12: a Dota estimate card printed 'Model estimate' under the chance and again as the Grade value, which also squeezed the
    chance into the Grade label. Once, under the chance; the Grade cell reads -; nothing overlaps."""
    from tests import test_dota_cards_browser as dcb
    from tests.test_dota_cards import entry
    import json
    import workspace_dota as dota
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    records = dcb.board(monkeypatch, entry(series=8, early_days=3))
    # the live shape of an estimate row (workspace_dota._apply_estimates): the dota_estimate block + the policy's hold label
    for r in records:
        if r["player"]["name"] == "Player":
            r["dota_estimate"] = {"label": "Model estimate", "explanation": "A model estimate from this player's recent series.",
                                  "chances": {"over": 0.548, "under": 0.452}, "projection": 16.2, "median": 16.0, "range80": [9.0, 24.0],
                                  "p_push": 0.0, "p_void": 0.0, "made_at": "2026-12-10T00:00:00Z"}
            r["scout"]["hold"] = {"short": "Model estimate", "reason": "A model estimate from this player's recent series."}
    dota._SNAP["body"] = json.dumps({"sport": "dota", "records": records, "feeds": {}, "platforms": dcb.PLATFORMS}).encode()
    c = browser.new_context(viewport=size, color_scheme="dark")
    c.route("https://fonts.*/**", lambda r: r.abort())
    c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
    c.add_init_script("try{localStorage.setItem('scout-card-layout','3');localStorage.setItem('scout-theme','dark')}catch(e){}")
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    try:
        p.goto(env.url + "/#/board?sport=dota")
        p.locator('[data-hub="sport"][data-id="dota"]').click()
        row = p.locator("#hub-table tr[data-record]").filter(has_text="Player")
        row.first.wait_for(timeout=15000)
        row.locator(".h-player").first.click()
        p.wait_for_selector("#hub-detail.v3p-l3 #hub-decision > .h-dec-chance", timeout=20000)
        p.wait_for_timeout(600)
        g = p.evaluate(CHANCE_GEOM)
        assert g and "%" in g["big"], (g, p.locator("#hub-decision").inner_text()[:400])
        assert g["text"].casefold().count("model estimate") == 1, g["text"]
        assert not g["hits"] and not g["overflow"], g
        if SHOTS:
            os.makedirs(SHOTS, exist_ok=True)
            p.screenshot(path=os.path.join(SHOTS, f"dota-chance-{size['width']}.png"))
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()
