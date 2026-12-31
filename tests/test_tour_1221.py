"""tour-update-1221: the walkthrough + "What everything does" guide (web/v3/tour.js) describe the features added since 8d2a06431.

String checks on the shipped file (the browser behaviour is tests/test_tour_1221_browser.py):
- the new guide sections and steps exist, each gated on what the page loaded (never fetched);
- every card tab the tour names has its own text (no generic fallback);
- a shared research view (/?research=...#/board?...) is a deep link the tour never opens over;
- the member copy rules hold for everything in the file."""
import json
import re
import shutil
import subprocess

import pytest

from tests.test_tour_1220 import ROOT, TOUR_JS

CODE = re.sub(r"/\*.*?\*/", "", TOUR_JS, flags=re.S)


def strings():
    """Every quoted member string in the file (comments left out)."""
    return re.findall(r"'((?:[^'\\]|\\.)*)'", CODE)


def test_new_guide_sections_exist_and_are_gated():
    for sid, head, gate in (("research", "Research views", "show: rx"),
                            ("notify", "Notifications, What\\u2019s new and Community", "show: bell")):
        m = re.search(r"S\.push\(\{id: '" + sid + r"', h: '" + re.escape(head) + r"', " + re.escape(gate) + ",", CODE)
        assert m, sid
    for label in ("'Props'", "'Form'", "'Model vs. market'", "'Line gaps'", "'Games'", "'Players'", "'Defense'", "'Community'", "'Refine'",
                  "'Build from view'", "'Copy link'", "'Since you last looked'"):
        assert "[" + label + "," in CODE, label
    for label in ("Slip check", "Explain this slip", "Ask the Genie about this slip", "Sportsbook slip", "Updates on your tracked picks",
                  "Line seen vs close", "My tendencies", "Review this slip", "Sportsbook picks", "Price research", "Splits and Test line",
                  "Line history", "Matchup", "KA \\u00b7 PM", "Other apps and books", "Bell", "What\\u2019s new"):
        assert "['" + label + "'," in CODE, label
    # each gate reads what the page loaded, never a request
    assert "function researchOn() { return !!(window.ScoutResearch && root.hasAttribute('data-ui-v3')); }" in CODE
    assert "function bellOn() { return !!window.scoutBell; }" in CODE
    assert "function distinctOn() { return cssHas('.dx-card'); }" in CODE
    assert "f.exchange_filters === true ?" in CODE and "f.market_tools === true && window.ScoutPricing" in CODE
    assert "tickets = !!window.ScoutTickets" in CODE and "pageTours = !!window.scoutPageTours" in CODE


def test_at_most_three_new_tour_steps_and_their_anchors():
    def steps(name):
        block = re.search(r"var " + name + r" = \[(.*?)\n  \];", CODE, re.S).group(1)
        return re.findall(r"\{id: '([a-z]+)', title: '", block)

    ids = steps("STEPS")
    assert ids == ["sports", "row", "chips", "research", "card", "tabs", "slip", "edge", "potd", "picks", "record", "notify", "more"], ids
    short = steps("STEPS5")
    assert short == ["sports", "read", "open", "slip", "picks"]
    assert re.findall(r"\{id: '([a-z]+)', title: '", CODE) == ids + short
    assert "FIVE ? STEPS5 : STEPS" in CODE
    assert "first(['#hub-board-section .rx-bar .rx-explore', '#hub-board-section .rx-bar .rx-tabs'])" in CODE
    assert "D.querySelector('.sc-v3-bar [data-v3-bell]')" in CODE and ".sc-v3-bar [data-v3-help]" in CODE
    assert "{id: 'research', title: 'Research views', has: researchOn," in CODE
    assert "{id: 'notify', title: 'Notifications and help', has: bellOn," in CODE


def test_every_named_card_tab_has_its_own_text():
    block = re.search(r"var TAB_TEXT = \{(.*?)\n  \};", TOUR_JS, re.S).group(1)
    keys = set(re.findall(r"^\s*(\w+):", block, re.M))
    player = (ROOT / "web" / "v3" / "player.js").read_text(encoding="utf-8")
    extra = set(re.findall(r"\['(\w+)', '[^']+'\]", re.search(r"var EXTRA_TABS = \[(.*?)\];", player, re.S).group(1)))
    assert extra == {"study", "conditions", "matchup", "shooting", "weather", "court", "lineups", "odds", "role", "history"}, extra
    assert extra <= keys and {"results", "maps", "duo", "evidence", "lines", "stats", "ask", "game", "overview"} <= keys
    assert "TAB_TEXT[k] || TAB_TEXT.game" not in CODE                       # no generic text for a tab it does not know
    assert "if (name && t && !items.some(" in CODE


@pytest.mark.skipif(not shutil.which("node"), reason="node")
def test_player_research_tour_names_the_visible_tabs_and_gates_the_guide():
    words = re.search(r"var TAB_TEXT = \{.*?\n  \};", CODE, re.S).group()
    tabs = CODE[CODE.index("{id: 'tabs', title:"):CODE.index("{id: 'slip', title:")]
    more = CODE[CODE.index("    var more = !l3"):CODE.index("    S.push({id: 'card'")]
    study = (ROOT / "web" / "v3" / "player-study.js").read_text(encoding="utf-8")
    sports = re.search(r"const sports = new Set\((\[.*?\])\);", study).group(1)
    js = words + "\nconst tabs = [" + tabs + "][0], sports = " + sports + ";\n" + """
const me = () => ({features:{}}), txt = b => b.name, esc = x => x;
function render(a,b) {
  const tab = (id,name) => ({name, getAttribute: () => id});
  return tabs.body({querySelectorAll: () => [tab('study',a),tab('conditions',b),tab('unknown','Mystery')]});
}
function guide(l3,rx,tools,sport) {
  const calls = false, has = s => s === sport, V = {playerStudy: tools, splits: tools};
""" + more + """
  return more.map(x => x[1]).filter(x => x === TAB_TEXT.study || x === TAB_TEXT.conditions);
}
console.log(JSON.stringify([render('Trends','Compare'),render('Line guide','Team form'),
  sports.map(s => guide(true,true,true,s)),guide(false,true,true,'nhl'),guide(true,false,true,'nhl'),
  guide(true,true,false,'nhl'),guide(true,true,true,'cs2')]));
"""
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, encoding="utf-8", check=True)
    normal, alternate, guides, *hidden = json.loads(out.stdout)
    texts = guides[0]
    assert len(texts) == 2 and all(texts) and texts[0] != texts[1]
    assert all(rows == texts for rows in guides) and hidden == [[], [], [], []]
    for html, labels in ((normal, ["Trends", "Compare"]), (alternate, ["Line guide", "Team form"])):
        assert "Mystery" not in html
        assert all(f"<b>{label}</b> {text}" in html for label, text in zip(labels, texts))


def test_shared_research_view_is_a_deep_link():
    assert "(?:token|view|player|open|slip|p|bv|research)=/.test(START_SEARCH)" in CODE
    assert "if (/[?&](?:open|tab|v3|research)=/.test(h)) return false;" in CODE
    research = (ROOT / "web" / "v3" / "research.js").read_text(encoding="utf-8")
    assert "location.origin+'/?research='+x+'#/board?sport='" in research    # the link the shared view uses


def test_copy_rules_on_every_member_string():
    text = "\n".join(strings())
    assert text and "Research views" in text
    assert not re.search(r"hit\s*rate", TOUR_JS, re.I)
    for bad in (r"\bwins? more\b", r"\bprofit", r"\bguaranteed?\b", r"\bwin either way\b", r"\bNo bet\b", r"\bunsure\b", r"\bupdating\b",
                r"\bpick ?finder\b", r"\bwin rate\b", r"\bROI\b", r"\b(?:he|she|him|her|his|hers)\b"):
        assert not re.search(bad, text, re.I), bad
    assert "Lean Over" in text and "Lean Under" in text
    assert "Tracking records a price and never places a bet." in text       # research-tickets.js's own sentence


def test_key_and_flag_off_unchanged():
    assert "var KEY = 'scout-tour-v1';" in TOUR_JS                       # members who saw the walkthrough are not shown it again
    assert "fetch(" not in CODE and "/api/" not in CODE


def test_css_probe_matches_the_distinct_stylesheet():
    css = (ROOT / "web" / "v3" / "distinct.css").read_text(encoding="utf-8")
    assert "html[data-ui-v3] .dx-card{" in css                              # distinctOn() reads this rule from /v3/member.css


def test_price_research_names_each_worksheet_under_its_own_view():
    """pricing.js: the EV view gets Advanced EV only; Arbitrage gets the Stake calculator and Middles (never all three under EV)."""
    pricing = (ROOT / "web" / "v3" / "pricing.js").read_text(encoding="utf-8")
    assert "const tabs = (ctx?.mode === 'ev' ? ['ev'] : ['arb','middles'])" in pricing
    assert "const panes = {ev: 'Advanced EV', arb: 'Stake calculator', middles: 'Middles'};" in pricing
    assert "In EV: Advanced EV" not in CODE
    assert "if (hubBtn('ev')) pr.push('In EV, Advanced EV " in CODE
    assert "if (hubBtn('arb')) pr.push('In Arbitrage, a Stake calculator " in CODE
