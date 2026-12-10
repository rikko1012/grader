"""Landing hero (SCOUT_LANDING_HERO, owner 2026-11-26: "the true interactive visualization of the product ... no bugs ...
I've seen a lot of overlap"). One member window - board, player card, slip tray - on the saved examples; in normal flow, so
no text sits on other text at any width; any real click takes over from the tour."""
import re

import pytest
import landing_v3
from tests.test_landing_v3 import srv, seed, board, JOIN, wait_builder  # noqa: F401
from tests.test_landing_story import Structure, render
from tests.test_landing_features import page, live  # noqa: F401
from tests.test_upgrade_browser import browser  # noqa: F401


@pytest.fixture(autouse=True)
def _prior_page(monkeypatch):
    """This file is the prior story page's contract (five sections, the split hero). The 2026-12-01 upgrade pass
    (landing_v3.pro_enabled) is switched off here; tests/test_landing_pro.py covers the page with it on."""
    monkeypatch.setenv("SCOUT_LANDING_PRO", "0")


def test_on_by_default_and_needs_the_feature_sections(monkeypatch):
    monkeypatch.setenv("SCOUT_LANDING_STORY", "1")
    monkeypatch.delenv("SCOUT_LANDING_FEATURES", raising=False)
    monkeypatch.delenv("SCOUT_LANDING_HERO", raising=False)
    assert landing_v3.hero_enabled()
    monkeypatch.setenv("SCOUT_LANDING_FEATURES", "0")
    assert not landing_v3.hero_enabled()                  # the old tabbed block's script lives with the old hero


def test_off_restores_the_old_hero(page, monkeypatch):
    monkeypatch.setenv("SCOUT_LANDING_FEATURES", "1")
    monkeypatch.setenv("SCOUT_LANDING_HERO", "0")
    landing_v3.reset()
    s = render(page); doc = Structure(); doc.feed(s)
    assert "hero-grade-body" in doc.ids and "demo-phone" in doc.ids and "hx" not in doc.ids and "hx-hero" not in s
    assert "{{" not in s and "<!--if:" not in s


def test_on_replaces_the_collage(page, monkeypatch):
    monkeypatch.setenv("SCOUT_LANDING_FEATURES", "1")
    monkeypatch.delenv("SCOUT_LANDING_HERO", raising=False)
    landing_v3.reset()
    s = render(page); doc = Structure(); doc.feed(s)
    assert "hx" in doc.ids and "hx-hero" in s and "signin-error" in doc.ids
    assert not ({"hero-grade-body", "demo-phone", "demo-board"} & set(doc.ids))
    assert len(doc.ids) == len(set(doc.ids)) and not doc.images and not doc.scripts
    assert "{{" not in s and "<!--if:" not in s and "<!--/if:" not in s


def test_hero_is_saved_examples_only():
    js = landing_v3.HERO_ASSETS["HERO_JS"].read_text(encoding="utf-8")
    css = landing_v3.HERO_ASSETS["HERO_CSS"].read_text(encoding="utf-8")
    assert not re.search(r"\bfetch\(|XMLHttpRequest|/api/|localStorage|document\.cookie", js)
    assert "prefers-reduced-motion" in js and "prefers-reduced-motion" in css and "isTrusted" in js
    assert not re.search(r"hit rate|guarantee|lock of|sure thing", js, re.I)
    import payout_reference as pr
    assert "POWER = {2: 3, 3: 6, 4: 10}" in js and (pr.PP_POWER[2], pr.PP_POWER[3], pr.PP_POWER[4]) == (3.0, 6.0, 10.0)
    # the hero's rows are the feature sections' saved rows, number for number
    feat = landing_v3.FEAT_ASSETS["FEAT_JS"].read_text(encoding="utf-8")
    for name, line, p in (("Twistzz", "30.5", "58.8"), ("FL1T", "30", "63.1"), ("EmiliaQAQ", "24.5", "57.6"), ("C4LLM3SU3", "23.5", "61.7")):
        assert name in js and f"line: {line}" in js and f"p: {p}" in js and f"p: {p}" in feat


OVERLAP = r"""() => {
  const vis = e => { const s = getComputedStyle(e); if (s.visibility==='hidden'||s.display==='none'||+s.opacity===0) return false;
    const r = e.getBoundingClientRect(); return r.width>1 && r.height>1; };
  const boxes = [];
  for (const e of document.querySelectorAll('#hx *')) {
    if (!vis(e)) continue;
    for (const n of e.childNodes) if (n.nodeType===3 && n.textContent.trim()) {
      const r = document.createRange(); r.selectNodeContents(n);
      for (const x of r.getClientRects()) if (x.width>1 && x.height>1) boxes.push({e, x});
    }
  }
  const bad = [];
  for (let i=0;i<boxes.length;i++) for (let j=i+1;j<boxes.length;j++) {
    const a=boxes[i], b=boxes[j]; if (a.e===b.e || a.e.contains(b.e) || b.e.contains(a.e)) continue;
    const w=Math.min(a.x.right,b.x.right)-Math.max(a.x.left,b.x.left), h=Math.min(a.x.bottom,b.x.bottom)-Math.max(a.x.top,b.x.top);
    if (w>2 && h>3) bad.push(a.e.textContent.trim().slice(0,30)+' | '+b.e.textContent.trim().slice(0,30));
  }
  return bad;
}"""


@pytest.mark.parametrize("size", [(360, 740), (390, 844), (768, 1024), (1024, 768), (1440, 900)])
def test_hero_controls_work_and_no_text_overlaps(browser, live, size):
    # Not in the CI browser job. With the web font blocked on Linux (a much wider fallback face) the prior page's rows run
    # "est." into "Lean" at 768 and 1024 px; that page is the rollback and its files are frozen. The upgraded page wraps the
    # row and runs this same function in the job (tests/test_landing_pro.py); here it runs locally, on the prior page.
    c = browser.new_context(viewport={"width": size[0], "height": size[1]}, reduced_motion="reduce")
    c.route("https://fonts.*/**", lambda r: r.abort())      # measure in the fallback face, not while the web font is still arriving
    p = c.new_page(); errs = []
    p.on("pageerror", lambda e: errs.append(str(e)))
    p.goto(live); p.wait_for_selector("#hx .hx-leg")
    assert p.evaluate("document.documentElement.scrollWidth") <= size[0]
    # reduced motion: the finished frame (three PrizePicks legs, Power 6x), no cursor showing
    assert p.locator("#hx .hx-leg").count() == 3 and "6×" in p.inner_text("#hx .hx-pay")
    assert p.locator("#hx .hx-cur.on").count() == 0
    assert p.evaluate(OVERLAP) == []
    # the board and the card follow the app
    p.click("#hx [data-app=ud]")
    assert "29.5" in p.inner_text("#hx .hx-row[data-id=twi] .hx-ln") and "53.8%" in p.inner_text("#hx .hx-row[data-id=twi] .hx-sd")
    p.click("#hx .hx-row[data-id=jco] .hx-pick")
    assert "jcobbb" in p.inner_text("#hx .hx-card") and "Under 28.5" in p.inner_text("#hx .hx-card strong")
    assert p.evaluate(OVERLAP) == []
    # a slip mixing apps is never priced as one entry; removing legs reprices
    p.click("#hx .hx-cta"); assert "1 slip per app" in p.inner_text("#hx .hx-pay")
    p.click("#hx .hx-leg button >> nth=-1"); assert "6×" in p.inner_text("#hx .hx-pay")
    for _ in range(2): p.click("#hx .hx-leg button >> nth=0")
    assert "2+ picks" in p.inner_text("#hx .hx-pay") and p.inner_text("#hx .hx-cnt") == "1"
    p.click("#hx .hx-leg button"); assert "empty" in p.inner_text("#hx .hx-tray")
    assert p.evaluate(OVERLAP) == []
    assert not errs, errs
    c.close()


# The saved rows (landing-hero.js ROWS): side + line per app. jcobbb is the same Under 28.5 on both apps, so only the app tells
# its two offers apart.
HERO_ROWS = {"twi": {"pp": "Under 30.5", "ud": "Under 29.5"}, "jbo": {"pp": "Under 30", "ud": "Under 29.5"},
             "jco": {"pp": "Under 28.5", "ud": "Under 28.5"}, "c4l": {"pp": "Over 25", "ud": "Over 23.5"},
             "emi": {"pp": "Over 24.5", "ud": "Over 23.5"}, "fl1": {"pp": "Under 30", "ud": "Under 29.5"}}
HERO_STATE = r"""() => {
  const q = s => document.querySelector('#hx ' + s), qa = s => [...document.querySelectorAll('#hx ' + s)];
  return {app: q('.hx-apps [aria-pressed=true]').dataset.app, sel: q('.hx-row.on').dataset.id,
    on: qa('.hx-row').filter(r => r.querySelector('.hx-add').classList.contains('on')).map(r => r.dataset.id),
    pressed: qa('.hx-row').filter(r => r.querySelector('.hx-add').getAttribute('aria-pressed') === 'true').map(r => r.dataset.id),
    legs: qa('.hx-leg').map(l => ({id: l.dataset.id, app: l.dataset.legApp, txt: l.querySelector('span').textContent})),
    cnt: q('.hx-cnt').textContent, pay: (q('.hx-pay') || {innerText: ''}).innerText, tray: q('.hx-tray').innerText,
    cta: q('.hx-cta').textContent, ctaOn: q('.hx-cta').getAttribute('aria-pressed') === 'true' && q('.hx-cta').classList.contains('on')};
}"""
POWER = {2: 3, 3: 6, 4: 10}


def hero_agrees(p):
    """Row + / card CTA / tray / count / payout basis all describe the same exact offers."""
    st = p.evaluate(HERO_STATE)
    mine = [l["id"] for l in st["legs"] if l["app"] == st["app"]]
    assert sorted(st["on"]) == sorted(mine) == sorted(st["pressed"]), st      # a row is "in" only for this app's exact offer
    for l in st["legs"]:
        assert l["txt"] == HERO_ROWS[l["id"]][l["app"]], st                    # each leg shows its own app's side and line
    assert st["cnt"] == str(len(st["legs"])) and len({l["id"] for l in st["legs"]}) == len(st["legs"]), st
    assert st["ctaOn"] == (st["sel"] in mine), st
    assert st["cta"] == ("In your slip ✓" if st["sel"] in mine else f"Add {HERO_ROWS[st['sel']][st['app']]} to slip"), st
    apps, n = {l["app"] for l in st["legs"]}, len(st["legs"])
    if not n:
        assert "empty" in st["tray"], st
    elif len(apps) > 1:
        assert "1 slip per app" in st["pay"], st
    elif n == 1:
        assert "2+ picks" in st["pay"], st
    elif apps == {"pp"}:
        assert f"PrizePicks Power · {n} picks" in st["pay"] and f"{POWER[n]}×" in st["pay"], st
    else:
        assert "Underdog" in st["pay"] and "Priced in Slip Studio" in st["pay"], st
    return st


@pytest.mark.parametrize("size", [(390, 844), (1440, 900)])
def test_slip_identity_is_the_exact_offer_across_apps(browser, live, size):
    """Audit 2026-12-10: with a PrizePicks slip built, switching to Underdog showed other lines yet still said "In your slip",
    while the tray kept the PrizePicks legs. A leg is app + player + match + market + period + line + side; the same player's
    offer from the other app replaces that leg in place; the tray, the row +, the card and the payout basis always agree."""
    c = browser.new_context(viewport={"width": size[0], "height": size[1]}, reduced_motion="reduce")
    c.route("https://fonts.*/**", lambda r: r.abort())
    p = c.new_page(); errs = []
    p.on("pageerror", lambda e: errs.append(str(e)))
    p.goto(live); p.wait_for_selector("#hx .hx-leg")
    row = lambda i, part: f"#hx .hx-row[data-id={i}] {part}"
    st = hero_agrees(p)                                                        # finished frame: Twistzz, FL1T, EmiliaQAQ on PrizePicks
    assert [(l["id"], l["app"]) for l in st["legs"]] == [("twi", "pp"), ("fl1", "pp"), ("emi", "pp")] and "6×" in st["pay"]
    assert st["cta"] == "In your slip ✓"
    # switch apps with the slip built: Underdog's lines are not in it, the tray keeps the PrizePicks legs and their payout
    p.click("#hx [data-app=ud]")
    st = hero_agrees(p)
    assert st["on"] == [] and st["cta"] == "Add Under 29.5 to slip" and not st["ctaOn"] and "6×" in st["pay"]
    assert [l["txt"] for l in st["legs"]] == ["Under 30.5", "Under 30", "Over 24.5"]
    # FL1T's Underdog offer replaces its PrizePicks leg in place: still three legs, now two apps
    p.click("#hx .hx-cta"); st = hero_agrees(p)
    assert [(l["id"], l["app"], l["txt"]) for l in st["legs"]][1] == ("fl1", "ud", "Under 29.5") and len(st["legs"]) == 3
    assert st["cta"] == "In your slip ✓" and "1 slip per app" in st["pay"] and st["on"] == ["fl1"]
    p.click("#hx [data-app=pp]"); st = hero_agrees(p)                     # back on PrizePicks: its FL1T 30 is not in the slip
    assert st["cta"] == "Add Under 30 to slip" and sorted(st["on"]) == ["emi", "twi"]
    p.click("#hx .hx-cta"); st = hero_agrees(p)                           # and adding it swaps back: one app, Power 6x again
    assert "6×" in st["pay"] and all(l["app"] == "pp" for l in st["legs"])
    # remove on a leg from the other app removes it (never swaps it)
    p.click("#hx [data-app=ud]")
    p.click("#hx .hx-leg[data-id=twi] button"); st = hero_agrees(p)
    assert [l["id"] for l in st["legs"]] == ["fl1", "emi"] and "PrizePicks Power · 2 picks" in st["pay"]
    # jcobbb: the same Under 28.5 on both apps - only the app tells them apart
    p.click("#hx [data-app=pp]"); p.click(row("jco", ".hx-add")); hero_agrees(p)
    p.click("#hx [data-app=ud]"); st = hero_agrees(p)
    assert "jco" not in st["on"] and any(l["id"] == "jco" and l["app"] == "pp" for l in st["legs"])
    p.click(row("jco", ".hx-pick")); st = hero_agrees(p)
    assert st["cta"] == "Add Under 28.5 to slip"
    # a full slip of four: a swap still goes through, a fifth player is refused
    p.click("#hx [data-app=pp]"); p.click(row("twi", ".hx-add")); st = hero_agrees(p)
    assert len(st["legs"]) == 4
    p.click("#hx [data-app=ud]"); p.click(row("emi", ".hx-add")); st = hero_agrees(p)
    assert len(st["legs"]) == 4 and ("emi", "ud") in [(l["id"], l["app"]) for l in st["legs"]]
    p.click(row("c4l", ".hx-add")); st = hero_agrees(p)
    assert len(st["legs"]) == 4 and "c4l" not in [l["id"] for l in st["legs"]]
    # every exact offer, add then remove, in both apps, from the row and from the card, with the invariant after each click
    for _ in range(4):
        p.click("#hx .hx-leg button >> nth=0")
    assert hero_agrees(p)["legs"] == []
    for app in ("pp", "ud"):
        p.click(f"#hx [data-app={app}]")
        for i in HERO_ROWS:
            p.click(row(i, ".hx-add")); st = hero_agrees(p)
            assert st["legs"] == [{"id": i, "app": app, "txt": HERO_ROWS[i][app]}] and i in st["on"]
            p.click(row(i, ".hx-add")); assert hero_agrees(p)["legs"] == []
            p.click(row(i, ".hx-pick")); p.click("#hx .hx-cta"); st = hero_agrees(p)
            assert st["legs"] == [{"id": i, "app": app, "txt": HERO_ROWS[i][app]}] and st["cta"] == "In your slip ✓"
            other = "ud" if app == "pp" else "pp"
            p.click(f"#hx [data-app={other}]"); st = hero_agrees(p)         # the other app's offer is not in the slip
            assert st["on"] == [] and st["cta"] == f"Add {HERO_ROWS[i][other]} to slip"
            p.click(f"#hx [data-app={app}]")
            p.click("#hx .hx-cta"); assert hero_agrees(p)["legs"] == []
    assert p.evaluate("document.documentElement.scrollWidth") <= size[0]
    assert p.evaluate(OVERLAP) == []
    assert not errs, errs
    c.close()


def test_a_visitor_click_takes_over_from_the_tour(browser, live):
    c = browser.new_context(viewport={"width": 1440, "height": 900})
    c.route("https://fonts.*/**", lambda r: r.abort())      # measure in the fallback face, not while the web font is still arriving
    p = c.new_page(); errs = []
    p.on("pageerror", lambda e: errs.append(str(e)))
    p.goto(live); p.wait_for_function("document.getElementById('hx').classList.contains('hx-auto')")
    p.wait_for_timeout(1500)
    p.click("#hx .hx-row[data-id=jbo] .hx-pick")
    p.wait_for_timeout(3000)
    assert p.evaluate("document.querySelector('#hx .hx-row.on').dataset.id") == "jbo"
    assert not p.evaluate("document.getElementById('hx').classList.contains('hx-auto')")
    p.click("#hx .hx-replay"); p.wait_for_timeout(300)
    assert p.evaluate("document.getElementById('hx').classList.contains('hx-auto')")
    assert not errs, errs
    c.close()


def test_cro_pass_structure(page, monkeypatch):
    """The research pass (2026-11-26): the review chip with the page's own numbers, the owner's micro-copy under every primary
    button, weekly + renewal terms inside the pricing card, the objection FAQs, the final CTA. The record chip, the record
    section and its count went 2026-11-30 (owner: no public record on the landing)."""
    monkeypatch.setenv("SCOUT_LANDING_FEATURES", "1")
    monkeypatch.delenv("SCOUT_LANDING_HERO", raising=False)
    landing_v3.reset()
    s = render(page)
    assert 'class="hx-page"' in s
    micro = "Monthly $24.99/mo · Cancel anytime"                 # owner 2026-11-30 "3 tops": no free trial, Join = Monthly
    assert s.count(micro) >= 3 and "day free" not in s and "free for" not in s     # hero, Slip Studio, final
    assert 'data-to="' not in s and 'href="#record"' not in s and "graded picks" not in s and "<caption>" not in s
    assert re.search(r'<a href="#members"><span><span class="star" aria-hidden="true">★</span> <b>\d\.\d</b> · \d+ member reviews', s)
    assert 'id="record"' not in s and s.index('id="members"') < s.index('id="pricing"') < s.index('id="faq"') < s.index('id="final"')
    assert s.count('id="members"') == 1 and "hero-trust" in s       # markup kept; hidden in this layout
    card = s[s.index('id="plan"'):s.index('id="faq"')]
    assert "Every plan includes" in card and "<b>$" not in card             # what every plan includes: no price of its own
    # owner 2026-11-30 ("3 tops"): Weekly, Monthly, Yearly as checkout link cards (plans.py), Weekly first, Monthly marked
    plans = s[s.index('<div class="plans" id="plans">'):s.index('id="plan"')]
    assert s.index('id="plans"') < s.index('id="plan"') and plans.count('<a class="pk-c') == 3 and plans.count('class="pk-c ft"') == 1
    assert "Renews monthly until you cancel" in plans and plans.index("$9.99") < plans.index("$24.99") < plans.index("$249.99")
    assert "<b>$9.99</b><span>/week</span>" in plans and "Prefer weekly?" not in s and 'href="#plans">See every plan</a>' in s
    for q in ("Where do the grades come from?", "What does Lean mean?", "Which sports and apps?", "Does it work on my phone?"):
        assert q in s
    # the final headline since 71e62511 (2026-12-01 bettor-voice copy); this file is skipped in the offline CI job (it imports the
    # Playwright fixtures) and was not in the browser job, so the old line stayed here until the 2026-12-01 upgrade pass
    assert "Grade it<br>before you play it." in s and "Grades are chances, not certainties." in s
    visible = re.sub(r"(?s)<script.*?</script>|<style.*?</style>", "", s)       # the old demo's scripts carry disclaimers
    assert not re.search(r"hit rate|guarantee|lock of|sure thing|most accurate", visible, re.I)
    assert "{{" not in s and "<!--if:" not in s


def test_no_rating_chip_without_a_rating(page, monkeypatch):
    monkeypatch.setenv("SCOUT_LANDING_FEATURES", "1")
    landing_v3.reset()
    monkeypatch.setattr(landing_v3, "wall", lambda reviews: ("", "", 0, None))
    s = render(page)
    assert 'href="#members"><span><span class="star"' not in s and "member reviews</span>" not in s


def test_footer_compliance_line(page, monkeypatch):
    """Owner 2026-11-26: the footer says who we are not, the age rule and the helpline, on every landing version."""
    for hero in ("1", "0"):
        monkeypatch.setenv("SCOUT_LANDING_FEATURES", "1")
        monkeypatch.setenv("SCOUT_LANDING_HERO", hero)
        landing_v3.reset()
        s = render(page)
        foot = s[s.index('<footer class="foot">'):s.index("</footer>")]
        assert "Not affiliated with PrizePicks or Underdog." in foot
        assert "18+ only (21+ where local law requires)." in foot
        assert '<a href="tel:18004262537">1-800-GAMBLER</a>' in foot
