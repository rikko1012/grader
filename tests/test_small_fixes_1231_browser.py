"""Small card and slip fixes in the installed app (page drawn at 75%): one size for the add buttons on Slips and Edge, "On slip" after adding,
readable words on the Results, Maps and Lines tabs, a league name that stays whole. WebKit, made-up players only."""
import json
import os
from pathlib import Path

import pytest

import research_focus
from tests.test_app_frame_1222_browser import APP, app, env, webkit  # noqa: F401
from tests.test_cs2_personal_0u_1231 import MIXED, SECOND
from tests.test_cs2_personal_labels_1231_browser import NAME, cs2, ev_add, ev_list, legs  # noqa: F401
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_installed_member_1227_browser import tap
from tests.test_player_splits_browser import FIXTURE, switches  # noqa: F401
from tests.test_ui_v3_board_browser import ROW
from tests.test_ui_v3_player_qa_browser import reshape
from tests.test_upgrade_browser import sync_api

SLOW = lambda page: page.set_default_timeout(60000)                         # noqa: E731  a busy machine
SIZES = [(320, 568), (390, 763), (402, 778)]
IDS = ["app320", "app390", "app402"]
BOX = "b => { const r=b.getBoundingClientRect(), s=getComputedStyle(b), g=document.createRange(); g.selectNodeContents(b); const t=g.getBoundingClientRect(); return {text:b.innerText.trim(), w:Math.round(r.width), h:Math.round(r.height), font:parseFloat(s.fontSize), inside:t.left>=r.left-.5&&t.right<=r.right+.5&&t.height<=r.height}; }"
# every word drawn in the parts of a tab below 15 px of the page, and every press under 59 px: [what, size, words]
SMALL = """roots => { const out={small:[],tap:[]}, seen=new Set();
  for (const root of document.querySelectorAll(roots)) { if (!root.getClientRects().length) continue;
    for (const n of [root, ...root.querySelectorAll('*')]) { const r=n.getBoundingClientRect(), s=getComputedStyle(n);
      if (r.width<2||r.height<2||s.visibility==='hidden'||s.clipPath!=='none'&&/50%/.test(s.clipPath)||n.closest('[aria-hidden=true] .mp-club')) continue;
      const own=[...n.childNodes].filter(t=>t.nodeType===3).map(t=>t.nodeValue.trim()).join(' ').trim(), svg=n.ownerSVGElement, z=svg&&svg.viewBox.baseVal.width?r.width&&svg.getBoundingClientRect().width/svg.viewBox.baseVal.width:1;
      const name=(n.parentElement.classList[0]||n.parentElement.tagName)+'>'+n.tagName.toLowerCase()+'.'+String(n.getAttribute('class')||'').split(' ')[0];
      const f=parseFloat(s.fontSize)*z; if (own && f<14.95 && !seen.has('t'+name)) { seen.add('t'+name); out.small.push([name,+f.toFixed(1),own.slice(0,30)]); }
      if (n.matches('button,summary,select,a[href]') && !n.disabled && r.height<59 && !seen.has('p'+name)) { seen.add('p'+name); out.tap.push([name,Math.round(r.width)+'x'+Math.round(r.height),n.innerText.trim().slice(0,30)]); } } }
  return out; }"""
TABS = {"results": "#hub-detail > .v3p-top2", "maps": "#hub-detail > :is(.v3p-maps,.v3p-tmh)", "lines": "#hub-card-body", "matchup": "#hub-detail .rx-oprice"}


def picture(p, name):
    if folder := os.environ.get("ZERO_PREVIEW"):
        Path(folder).mkdir(parents=True, exist_ok=True)
        p.screenshot(path=str(Path(folder) / f"{name}.png"))


def in_app(p):
    p.wait_for_selector("html[data-app-feel][data-pg-iphone][data-fe-fit]")
    assert abs(p.evaluate("visualViewport.scale") - .75) < .01


def finder(p):
    p.evaluate("location.hash = '#/slips?tab=slip'")
    p.wait_for_function("!document.getElementById('hub-studio-section').hidden")
    p.evaluate("document.querySelector('[data-hub=studio-tab][data-id=slip]').click()")
    p.locator(".sb-check > summary").evaluate("e=>e.click()")
    p.locator(".sb-check__in").fill(f"{NAME}, Made{SECOND + 1}")
    p.locator(".sb-check__go").evaluate("e=>e.click()")
    p.locator(".sb-check__add").first.wait_for()


def card(cs2, monkeypatch, w, h, theme="light", extra=""):  # noqa: F811
    monkeypatch.setenv("SCOUT_CARDS_READY", "0")
    monkeypatch.setattr(research_focus, "enabled", lambda: True)
    p = cs2("/#/board?sport=cs2", w, h, APP, theme, setup=lambda page: (page.set_default_timeout(60000), page.add_init_script("window.qaCase='ok';" + FIXTURE + extra)))
    in_app(p)
    p.locator(ROW + " .h-player").first.evaluate("e=>e.click()")
    p.locator("#hub-detail .v3s-tools .v3s-step").first.wait_for()
    return p


def tab(p, name):
    p.locator("#hub-detail .v3p-picker3 select").select_option(name)
    p.wait_for_function("t=>document.querySelector('#hub-detail').dataset.v3tab===t", arg=name)
    p.wait_for_timeout(700)


def one_size(boxes, plus=False):
    """every add button of the page, whatever it says: 84 x 60 of the page (63 x 45 pt on the glass), its words whole and 15 px"""
    assert boxes and {(b["w"], b["h"]) for b in boxes} == {(84, 60)}, boxes
    assert all(b["font"] >= 15 and b["inside"] or plus and b["font"] == 0 for b in boxes), boxes


@pytest.mark.parametrize("w,h", [SIZES[0], SIZES[2]], ids=[IDS[0], IDS[2]])
def test_check_a_slip_has_one_button_size_and_says_on_slip(cs2, w, h):  # noqa: F811
    p = cs2("/#/board?sport=cs2", w, h, APP, "light", setup=SLOW)
    in_app(p)
    finder(p)
    every = p.locator(".sb-check__add")
    words = every.all_inner_texts()
    assert set(words) == {"Add 0U", "+ Add"}, words
    one_size(every.evaluate_all(f"a=>a.map({BOX})"))
    names = every.evaluate_all("a=>a.map(b=>b.getAttribute('aria-label'))")
    first = every.first
    first.evaluate("b=>b.scrollIntoView({block:'center'})")
    tap(p, first)
    sync_api.expect(first).to_have_text("On slip")
    assert first.get_attribute("aria-label") == "On slip: " + names[0].replace("Add 0U: ", "").replace("Add ", "").replace(", own slip only", "")
    assert every.all_inner_texts() == ["On slip", *words[1:]] and len(legs(p)) == 1
    one_size(every.evaluate_all(f"a=>a.map({BOX})"))
    picture(p, f"{w}-slips-on-slip")
    p.locator(".sb-check__go").evaluate("e=>e.click()")                          # searched again: the new list knows it too
    p.wait_for_function("document.querySelector('.sb-check__add')?.textContent === 'On slip'")
    p.evaluate("document.querySelector('#hub-slip-content [data-u=leg-x]').click()")   # taken off: its own words are back
    p.wait_for_function("document.querySelector('.sb-check__add').textContent !== 'On slip'")
    assert every.all_inner_texts() == words and every.evaluate_all("a=>a.map(b=>b.getAttribute('aria-label'))") == names
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth + 1") and not p.errors, p.errors


@pytest.mark.parametrize("w,h", [SIZES[0], SIZES[2]], ids=[IDS[0], IDS[2]])
def test_edge_has_one_button_size_and_says_on_slip(cs2, env, monkeypatch, w, h):  # noqa: F811
    monkeypatch.setenv("SCOUT_PICKEM_EV", "1")
    p = cs2("/#/ev", w, h, APP, "light", wait=False, setup=SLOW)
    p.locator("#hub-ev-section [data-ev=app]").first.wait_for(timeout=60000)
    in_app(p)
    ev_list(p)
    every = p.locator("#hub-ev-section .ev-add")
    assert set(every.all_text_contents()) == {"Add 0U", "+ Slip"}
    one_size(every.evaluate_all(f"a=>a.map({BOX})"), plus=True)
    for x in (env.of(MIXED), env.of(MIXED, 1, "hs")):                           # one at 0U, one with the plus
        b = ev_add(p, x, x["side"].replace("More", "over").replace("Less", "under"))
        b.evaluate("b=>b.scrollIntoView({block:'center'})")
        tap(p, b)
        sync_api.expect(b).to_have_text("On slip")
        assert b.get_attribute("aria-label").startswith(f"On slip: {x['nick']} ") and b.evaluate("b=>getComputedStyle(b,'::before').content") == "none"
    one_size(every.evaluate_all(f"a=>a.map({BOX})"), plus=True)
    picture(p, f"{w}-edge-on-slip")
    p.locator("#hub-ev-section [data-ev=model]").evaluate("b=>b.click()")            # the list drawn again
    p.locator("#hub-ev-section [data-ev=model]").evaluate("b=>b.click()")
    assert every.all_text_contents().count("On slip") == 2 and len(legs(p)) == 2
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth + 1") and not p.errors, p.errors


LONG = """l => { const m=document.querySelector('#hub-detail .v3p-meta'), [c,s,d]=m.children; s.textContent=l;
  const R=x=>{const g=document.createRange();g.selectNodeContents(x);const r=[...g.getClientRects()];return {top:Math.min(...r.map(x=>x.top)),bottom:Math.max(...r.map(x=>x.bottom)),left:r[0].left,right:Math.max(...r.map(x=>x.right)),lines:r.length}};
  return {chip:R(c),league:R(s),date:R(d),right:m.getBoundingClientRect().right,font:Math.min(...[c,s,d].map(x=>parseFloat(getComputedStyle(x).fontSize)))}; }"""


@pytest.mark.parametrize("w,h", [SIZES[0], SIZES[2]], ids=[IDS[0], IDS[2]])
def test_card_words_and_league(cs2, monkeypatch, w, h):  # noqa: F811
    p = card(cs2, monkeypatch, w, h)
    for name, parts in TABS.items():
        tab(p, name)
        assert p.locator(parts).count(), name
        got = p.evaluate(SMALL, parts)
        assert not got["small"] and not got["tap"], (name, got)
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), name
    tab(p, "lines")                                                                # larger words, still one line for each heading and price
    rows = p.locator(".h-best-lines :is(th,td)").evaluate_all("a=>a.map(n=>{const g=document.createRange();g.selectNodeContents(n);return [n.textContent.trim(),Math.round(g.getBoundingClientRect().height)]})")
    assert rows and all(tall < 30 for _, tall in rows), rows
    short = p.evaluate(LONG, "Meridian Cup")
    assert short["league"]["lines"] == 1 and short["date"]["top"] < short["chip"]["bottom"]      # room for all three: one row, as before
    for league in ("Exort The Proving Grounds Season 5 Europe Contenders, online", "UEFA Europa Conference League Qualification Play-offs"):
        x = p.evaluate(LONG, league)
        assert x["league"]["top"] < x["chip"]["bottom"] and x["league"]["left"] > x["chip"]["right"] and x["league"]["right"] <= x["right"] + 1, (league, x)
        assert x["league"]["lines"] <= 2 and x["font"] >= 15, (league, x)
    assert not p.errors, p.errors


LEAGUES = [("Leo Bahr", "Midfielder", "Bayer Leverkusen vs Eintracht Frankfurt", "Bundesliga"), ("Ben Os", "Forward", "Ajax vs PSV", "UEFA Champions League"),
           ("Tom Abel", "Goalkeeper", "Fulham vs Everton", "Premier League"), ("Ivo Rask", "", "Lyon vs Nice", "Ligue 1"), ("Kai Lund", "", "Como vs Roma", "MLS"),
           ("Max Hale", "Forward", "Rapid vs Sturm", "Austrian Bundesliga"), ("Jon Dahl", "Midfielder", "Genk vs Gent", "Belgian Pro League"),
           ("Al Ruiz", "", "Leon vs Atlas", "KNVB"), ("Sam Orr", "Defender", "Celtic vs Hibernian", "Scottish Premiership")]
META = """() => [...document.querySelectorAll('#hub-rows tr.pg-card:not(.is-sub) .pc-l2 small')].map(s => { const a=[...s.children];
  const lines=x=>{const g=document.createRange();g.selectNodeContents(x);return new Set([...g.getClientRects()].map(r=>Math.round(r.top))).size};
  return {font:parseFloat(getComputedStyle(s).fontSize), room:Math.round(s.getBoundingClientRect().width), parts:a.map(x=>x.textContent), tops:new Set(a.map(x=>Math.round(x.getBoundingClientRect().top))).size, lines:a.map(lines)}; })"""


@pytest.mark.parametrize("w,h", SIZES, ids=IDS)
def test_a_league_on_the_board_never_takes_a_second_line(cs2, env, expansion, w, h):  # noqa: F811
    def many(doc):
        if not doc.get("records"):                                                      # the board is still being made: as it came
            return
        out = []
        for i, (who, role, match, league) in enumerate(LEAGUES):
            r = json.loads(json.dumps(doc["records"][0]))
            r["key"], r["offer"]["offer_id"] = f"league-{i}", f"league-{i}"
            r["player"].update(key=f"league-{i}", name=who, role=role, team=match.split(" vs ")[0], opponent=match.split(" vs ")[1])
            r["event"].update(id=f"league-{i}", label=match, competition=league, competition_label=league)
            out.append(r)
        doc["records"] = out
    p = cs2("/#/board?sport=soccer", w, h, APP, "light", wait=False, setup=lambda page: (SLOW(page), reshape(page, "**/api/upgrade/board?sport=soccer*", many)))
    p.wait_for_function("document.querySelectorAll('#hub-rows tr.pg-card').length >= 8", timeout=60000)
    in_app(p)
    p.locator("#hub-rows tr.pg-card").first.evaluate("e=>e.scrollIntoView({block:'start'})")
    picture(p, f"{w}-board-league")
    rows = p.evaluate(META)
    named = [r for r in rows if any(x in {l[3] for l in LEAGUES} for x in r["parts"])]
    assert len(named) >= 2, [r["parts"] for r in rows]                                                        # shown wherever there is room
    assert all(r["tops"] == 1 and set(r["lines"]) == {1} for r in named), rows
    assert not p.errors, p.errors
