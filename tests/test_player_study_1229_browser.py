"""Trends and Compare must use only the selected card's observed, eligible games."""
from pathlib import Path

import pytest

from tests.test_player_splits_browser import open_fixture, switches  # noqa: F401
from tests.test_upgrade_browser import browser, env  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
TABS = "#hub-detail > .v3p-tabs3 [data-v3p-tab="
PANEL = "#hub-detail > .v3p-extra"
TOOLS = ".pgs-quick"


def tab(key):
    return TABS + f'"{key}"]'


def test_member_navigation_tracks_selected_line_only(browser, env, monkeypatch):
    c, p = open_fixture(browser, env, monkeypatch, sport="nba", mode="details")
    try:
        p.wait_for_function("() => document.querySelector('.v3s-count')?.textContent.includes('of 24')")
        # The shared hub must see the same helpers as the open player card.
        assert p.evaluate("""() => {
          const ui = window.scoutCardUI, card = window.ScoutV3;
          return ui?.firstBoard === true && typeof ui.lines?.sameQuote === "function" &&
            ui.lines === card.player.lines && typeof ui.stakeLabel === "function" &&
            ui.stakeLabel === card.stakeLabel;
        }""")
        price = p.locator("[data-split-line]").input_value()
        original = p.locator("#hub-decision .h-dec-chance > b").inner_text()
        p.locator(TOOLS + ' [data-study-go="study"]').click()
        root = p.locator(PANEL)
        assert root.get_attribute("data-panel") == "study"
        assert root.locator(".pgs-value").count() == 2
        assert root.locator('[data-study-action=outcome][data-choice=at] b').inner_text() == "1"
        root.locator('[data-study-action=outcome][data-choice=at]').click()
        assert root.locator(".pgs-log li strong").all_text_contents() == [str(float(price)).removesuffix(".0")]
        root.locator(".pgs-expand summary").first.click()
        assert root.locator(".pgs-expand[open] .pgs-box").is_visible()
        root.locator('[data-study-action=group][data-choice="1"]').click()
        assert root.locator(".pgs-log li").count() == 5
        root.locator('[data-study-action=span][data-choice="10"]').click()
        assert root.locator(".pgs-key").all_inner_texts() == ["Last 10", "Previous 10"]
        root.locator('[data-study-action=measure]').first.focus()
        p.keyboard.press("Enter")
        assert root.get_attribute("data-panel") == "conditions"
        assert root.locator('.pgs-side .pgs-value').count() == 2
        before = root.locator(".pgs-key").all_text_contents()
        root.locator('[data-study-action=step]:enabled').first.click()
        assert root.locator(".pgs-key").all_text_contents() != before
        assert p.locator("#hub-decision .h-dec-chance > b").inner_text() == original
        root.locator('[data-study-go=results]').click()
        assert p.locator("[data-split-line]").input_value() == price
        p.locator("[data-split-action=raise]").click()
        p.locator(tab("study")).click()
        assert root.locator(".pgs-offer-mark").inner_text().startswith("Test line ")
        assert p.locator("#hub-decision .h-dec-chance > b").inner_text() == original
        assert not p.errors
    finally:
        c.close()


@pytest.fixture
def panel(browser):
    """Small offline companion fixtures for all supported sports. No network."""
    p = browser.new_page(viewport={"width": 320, "height": 740})
    p.set_default_timeout(3500)
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.set_content("""
        <style>:root{--pg-left:blue;--pg-right:brown;--c-body:sans-serif}body{margin:12px}</style>
        <main id="hub-detail" data-id="1"><header></header><div class="v3p-extra"></div></main>
        <script>
          window.ScoutV3 = {esc: v => String(v).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')};
          window.openPanel = ({sport, points = [], stat = 'points', period = 'full_game', scope = period, line = 2, side = 'over',
                  context, extra = {}, tab = 'study', slice = null, deadline, blocked, source = []}) => {
            const box = document.querySelector('main'), head = box.querySelector('header'), doc = {};
            const rows = points.map((value,i)=>({value,team:'ATL',date:'2026-11-'+String(28-i).padStart(2,'0'),...source[i]}));
            const filtered = slice === null ? rows : rows.slice(0,slice);
            const r = {sport,player:{team:'ATL',opponent:'Boston'},market:{stat,period},event:{},offer:{
               over:{offered:blocked!=='over'},under:{offered:blocked!=='under'}},history_until:deadline,...extra};
            head.__v3Card = {doc};
            box.dataset.v3tab = tab;
            const c = {r,doc,context,box,head,rows,filtered,historyUntil:deadline,stat,side,id:'1',scope,
              filters:slice===null?{}:{test:true},comparable:period===scope,offeredLine:line,line};
            window.rejoin = (more, changes={}) => {
              c.rows = c.filtered = [...c.rows.map(g=>({...g})), ...more];
              Object.assign(c,changes);
              const next = ScoutV3.playerStudy(c,tab);
              el.innerHTML = next?.panels[tab] || '';
            };
            const panel = ScoutV3.playerStudy(c,tab);
            const el = box.querySelector('.v3p-extra');
            el.dataset.panel = tab;
            el.innerHTML = panel?.panels[tab] || '';
            return Object.keys(panel?.panels || {});
          };
        </script>""")
    p.add_script_tag(path=str(ROOT/"web/v3/player-study.js"))
    p.add_style_tag(path=str(ROOT/"web/v3/player-study.css"))
    yield p
    p.close()
    assert not errors


@pytest.mark.parametrize("sport,stat,measure", [
    ("nba", "points", "minutes"), ("wnba", "rebounds", "minutes"),
    ("cbb", "pa", "shot_attempts"), ("nfl", "rec", "targets"),
    ("cfb", "pass_int", "pass_att"), ("nhl", "shots_on_goal", "minutes"),
    ("mlb", "hits", "plate_appearances"), ("mlb", "pitcher_strikeouts", "pitch_count"),
    ("soccer", "shots", "possession"), ("tennis", "aces", "sets_played"),
])
def test_balanced_cut_ignores_missing_includes_recorded_zero(panel, sport, stat, measure):
    source = [{"stats": {measure:v}} for v in (0, 3, None, 3, 7, 8)]
    args = dict(sport=sport, stat=stat, points=[1, 0, 100, 4, 3, 2], source=source, tab="conditions")
    assert "conditions" in panel.evaluate("openPanel", args)
    assert panel.locator("[data-study-change=metric]").input_value() == measure
    assert panel.locator(".pgs-value strong").all_inner_texts() == ["2.5", "1.7"]
    assert panel.locator(".pgs-value b").all_inner_texts() == ["1/1 Over · 1 at line", "1/3 Over"]
    assert panel.locator(".pgs-log li strong").all_inner_texts() == ["3", "2"]
    assert panel.locator("body").evaluate("b=>b.scrollWidth<=innerWidth")
    panel.locator("[data-study-action=step][data-choice='-1']").click()
    assert panel.locator(".pgs-log li strong").all_inner_texts() == ["0", "4", "3", "2"]
    if sport == "nhl":
        assert "3:00" in panel.locator(".pgs-key").first.inner_text()
    if measure != "minutes":
        args["stat"] = measure
        assert "conditions" not in panel.evaluate("openPanel", args)


def test_mismatch_sparse_zero_push_and_research_only_lines(panel):
    base = dict(sport="soccer", stat="shots", points=[2, 2, 2, 2])
    panel.evaluate("openPanel", {**base, "scope": "regulation"})
    assert panel.locator(".pgs-log li").count() == 4
    assert not panel.locator(".pgs-line,.pgs-diff,.pgs-outcomes").count()
    panel.evaluate("openPanel", base)
    assert "All at line" in panel.locator(".pgs-value").inner_text()
    assert "0/0" not in panel.locator("body").inner_text()
    panel.evaluate("openPanel", {**base,"slice": 1,"source":[{"stats":{"minutes":86}}]})
    assert "86 min" in panel.locator(".pgs-single").inner_text()
    assert not panel.locator(".pgs-plot").count()
    for invalid in ({"deadline": 1},{"extra":{"pair":True}},{"slice":0},{"sport":"cs2"}):
        assert not panel.evaluate("openPanel", {**base, **invalid})


def test_teammate_needs_explicit_with_and_without_and_same_team(panel):
    m = 'A <b>name</b>'
    with_player, without = {"with_teammates":[m]}, {"without_teammates":[m]}
    src = [with_player, {}, without, {**with_player, "team":"BOS"}, {**with_player, **without}]
    args = dict(sport="nba",points=[6,5,4,3,2], source=src, tab="conditions")
    panel.evaluate("openPanel", args)
    assert panel.locator(".pgs-value strong").all_text_contents() == ["6.0","4.0"]
    assert m in panel.locator(".pgs-key").first.inner_text()
    assert not panel.locator(".pgs-key b").count()
    assert "conditions" not in panel.evaluate("openPanel", {**args,"slice":2})


def test_soccer_clubs_and_first_set_score_guide(panel):
    form = [{"label": f"{club} · Shots for / against · last {n}", "value": f"{v} / 4.8"}
            for n in (5,10) for club,v in (("A", n+1),("B",n+2))]
    args = dict(sport="soccer",stat="saves",tab="conditions",context={"details":{"soccer":{"team_form":form}}})
    panel.evaluate("openPanel", args)
    assert panel.locator(".pgs-team b").all_text_contents() == ["6","7","4.8","4.8"]
    panel.locator("[data-study-action=team][data-choice='10']").click()
    assert panel.locator(".pgs-team b").all_text_contents() == ["11","12","4.8","4.8"]
    form.append(form[0])
    form.append(form[2])
    assert "conditions" not in panel.evaluate("openPanel", args)
    panel.evaluate("openPanel", dict(sport="tennis",stat="games_won",period="set1",line=5.5,blocked="over"))
    assert panel.locator(".pgs-goals .is-off").inner_text().startswith("Over")
    panel.locator("[data-study-action=set][data-choice=lost]").click()
    assert panel.locator(".pgs-score").last.text_content() == "6 : 7Over"
    assert panel.locator(".pgs-score").nth(5).text_content() == "5 : 7Under"
    assert not panel.locator(".pgs-log").count()


def test_delayed_supplement_preserves_choices_and_recomputes_samples(panel):
    panel.evaluate("openPanel", dict(sport="cfb", stat="pass_td", points=[1]*12))
    panel.locator('[data-study-action=span][data-choice="10"]').click()
    panel.evaluate("() => rejoin([{value:11,date:'2026-11-29'}])")
    chosen = panel.locator('[data-study-action=span][aria-pressed=true]')
    assert chosen.inner_text() == "Last 10"
    assert panel.locator('.pgs-total strong').inner_text() == "2.0"
    panel.locator('[data-study-action=span]').last.click()
    panel.evaluate("() => rejoin([{value:0,date:'2026-11-30'}])")
    assert chosen.inner_text() == "All 14"
    panel.evaluate("() => rejoin([], {line: 4.5})")
    assert chosen.inner_text() == "Last 5"

    panel.evaluate("openPanel", dict(sport="nfl", stat="rec", points=[1, 3, 4, 1], tab="conditions",
                                    source=[{"stats":{"targets":n}} for n in [2, 5, 8, 11]]))
    cut = panel.locator('[data-study-change="cut"]')
    cut.select_option(label="8")
    panel.evaluate("() => rejoin([{value:3, date:'2026-11-29',stats:{targets:4}}])")
    assert cut.locator("option:checked").inner_text() == "8"
    panel.locator('[data-study-action=step][data-choice="1"]').click()
    assert cut.locator("option:checked").inner_text() == "11"
