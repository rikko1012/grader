"""Phone-only replay. Use the local app page, including its shipped photographs."""
import json
import math
import re

import pytest

from tests.test_app_tour_1223 import clean, env, kit, phone, site  # noqa: F401


def start(phone, size=(393, 852)):
    make, show = phone
    return show(make(size, shell="lab"))


def chapter(p, sport):
    tab = p.locator(f"#cover [data-act=edition][data-id={sport}]")
    if sport != "nba":
        tab.tap()
    assert tab.get_attribute("aria-pressed") == "true"
    assert p.locator("#cover .editions [aria-pressed=true]").count() == 1
    assert p.locator("#cover").get_attribute("data-sport") == sport
    label = {"nba": "Check the numbers", "nfl": "Compare the grades", "cs2": "View matchup"}[sport]
    assert p.locator("#cover").get_by_role("button", name=label, exact=True).count() == 1


def numbers(text):
    return [float(v) for v in re.findall(r"\d+(?:\.\d+)?", text)]


def history(p, values, line, below, ties, projection, chance, grade):
    chart = p.locator("#cover .histogram")
    assert [int(v) for v in chart.locator("span i b").all_text_contents()] == values
    assert chart.locator("i.tie").count() == ties
    assert chart.locator("i.above").count() == len(values) - below - ties
    assert float(chart.locator(".rule b").inner_text()) == line
    assert int(chart.get_attribute("aria-valuemax")) == len(values)
    assert chart.get_attribute("aria-valuenow") == "0"
    counts = p.locator("#cover .counts").inner_text()
    assert numbers(counts) == [below, len(values), line] + ([ties] if ties else [])
    assert chart.get_attribute("aria-valuetext") == counts
    assert numbers(p.locator("#cover .model").inner_text()) == [projection, line, chance]
    assert p.locator("#cover .model .g").inner_text() == grade
    return chart


def test_nba_windows_touch_and_keyboard_follow_the_same_games(phone):
    p = start(phone)
    chapter(p, "nba")
    assert p.locator("#cover .athlete-name").text_content() == "Kyrie Irving"
    assert " ".join(p.locator("#cover .athlete-name").inner_text().split()) == "Kyrie IRVING"
    assert p.locator("#cover .subject b").inner_text() == "3-pointers"
    assert p.locator("#cover .estimate").inner_text() == "Proj. 2.3"
    assert "Six straight unders." in p.locator("#cover .hook").inner_text()
    assert p.locator("#cover .film").inner_text() == "Replay"
    p.locator("#cover .sample").tap()
    assert p.locator("#cover .return:focus").count() == 1
    assert p.locator("#cover .source").inner_text() == "NBA · Replay"
    assert "The 56.0% forecast earns a B." in p.locator("#cover .whygrade").inner_text()
    assert "70% of these games" in p.locator("#cover .whygrade").inner_text()
    games = [7, 1, 3, 4, 1, 1, 0, 2, 0, 1]
    history(p, games, 2.5, 7, 0, 2.3, 56, "B")
    streak = p.locator("#cover [data-act=games][data-id='6']")
    assert streak.inner_text() == "Streak · 6"
    streak.tap()
    history(p, games[-6:], 2.5, 6, 0, 2.3, 56, "B")
    assert "100% of these games. The 56.0% forecast" in p.locator("#cover .whygrade").inner_text()
    assert p.locator("#cover .histogram").evaluate("""el =>
      Math.max(...[...el.querySelectorAll('i')].map(i => i.offsetHeight)) > el.offsetHeight * .5""")
    assert games[-7] >= 2.5
    p.locator("#cover [data-act=games][data-id='5']").tap()
    assert p.locator("#cover .lines [aria-pressed=true]:focus").get_attribute("data-id") == "5"
    chart = history(p, games[-5:], 2.5, 5, 0, 2.3, 56, "B")

    def selected(n):
        assert int(chart.get_attribute("aria-valuenow")) == n
        assert chart.locator("span[data-focus] b").all_text_contents() == [str(games[-5:][n - 1])]
        label = chart.get_attribute("aria-valuetext")
        assert label == p.locator("#cover .counts").inner_text()
        assert label == f"Game {n} of 5 · {games[-5:][n - 1]} · Under 2.5"

    bar = chart.locator("span").nth(2).bounding_box()
    point = (bar["x"] + bar["width"] / 2, bar["y"] + bar["height"] / 2)
    p.touchscreen.tap(*point)
    selected(3)
    p.touchscreen.tap(*point)
    assert chart.get_attribute("aria-valuenow") == "0" and not chart.locator("[data-focus]").count()
    for key, n in [("ArrowRight", 1), ("ArrowUp", 2), ("End", 5), ("ArrowRight", 5), ("ArrowLeft", 4)]:
        chart.press(key)
        selected(n)
    chart.press("Home")
    history(p, games[-5:], 2.5, 5, 0, 2.3, 56, "B")
    p.locator("#cover [data-act=games][data-id='10']").tap()
    history(p, games, 2.5, 7, 0, 2.3, 56, "B")
    chart = p.locator("#cover .histogram")
    chart.press("End")
    chart.press("ArrowLeft")
    assert chart.get_attribute("aria-valuetext") == "Game 9 of 10 · 0 · Under 2.5"
    p.keyboard.press("Escape")
    assert p.locator("#cover .sample:focus").count() == 1 and not p.locator("#cover .inspect").count()


@pytest.mark.parametrize("n,label", [(4, None), (5, "Five"), (8, "Eight"), (10, "Ten")])
def test_streak_counts_only_the_trailing_run_and_never_invents_another_game(phone, site, n, label):
    make, show = phone
    ctx = make((320, 568))
    games = ([0] * (9 - n) + [3] if n < 10 else []) + [1] * n

    def fixture(route):
        response = route.fetch()
        html = response.body().decode()
        capture = re.search(r'<script[^>]*id="pg-tour-data"[^>]*>(.*?)</script>', html, re.S)
        data = json.loads(capture[1])
        data["props"]["nba"]["vals"] = games
        payload = json.dumps(data).replace("</", r"<\/")
        route.fulfill(response=response, body=html[:capture.start(1)] + payload + html[capture.end(1):])

    ctx.route(site.base + "/", fixture)
    p = show(ctx)
    if not label:
        assert p.locator("#cover").count() == 0 and p.locator("#dock [data-act=start]").is_visible()
        return
    assert f"{label} straight unders." in p.locator("#cover .hook").inner_text()
    p.locator("#cover .storylink").tap()
    buttons = p.locator("#cover [data-act=games]")
    assert buttons.count() == len({5, n, 10})
    p.locator(f"#cover [data-act=games][data-id='{n}']").tap()
    assert p.locator("#cover .histogram span").count() == n
    assert p.locator("#cover .counts").inner_text() == f"{n} of {n} below 2.5"


def test_nfl_switching_books_changes_two_games_to_ties_and_keeps_the_grade(phone):
    p = start(phone)
    chapter(p, "nfl")
    p.locator("#cover .storylink").tap()
    assert p.locator("#cover .source").inner_text() == "NFL · Replay"
    games = [5, 3, 4, 0, 1, 4, 5, 2, 6, 6]
    history(p, games, 5.5, 8, 0, 4.7, 60.4, "A")
    assert "5 catches are under 5.5" in p.locator("#cover .whygrade").inner_text()
    assert p.locator("#cover .lines [aria-pressed=true]").get_attribute("data-id") == "underdog"
    p.locator("#cover [data-id=prizepicks]").tap()
    assert p.locator("#cover .lines [aria-pressed=true]:focus").get_attribute("data-id") == "prizepicks"
    chart = history(p, games, 5.0, 6, 2, 4.7, 50.9, "Lean")
    assert p.locator("#cover .whygrade").inner_text() == "2 unders become ties at 5.0. The grade changes from A to Lean."
    assert chart.locator(".tie b").all_text_contents() == ["5", "5"]
    p.locator("#cover .return").tap()
    assert p.locator("#cover .stamp").inner_text() == "Lean"
    assert "5.0" in p.locator("#cover .market").inner_text()
    assert numbers(p.locator("#cover .rightnote").inner_text()) == [50.9]
    p.locator("#cover .sample").tap()
    history(p, games, 5.0, 6, 2, 4.7, 50.9, "Lean")
    p.locator("#cover [data-id=underdog]").tap()
    history(p, games, 5.5, 8, 0, 4.7, 60.4, "A")


def test_cs2_has_five_opponents_and_more_returns_to_the_same_player(phone):
    p = start(phone)
    chapter(p, "cs2")
    p.locator("#cover .sample").tap()
    assert p.locator("#cover .source").inner_text() == "CS2 · Replay"
    rows = p.locator("#cover .versus > div")
    assert rows.locator("span:not(.face)").evaluate_all("cells => cells.map(e => e.firstChild.textContent)") == [
        "nilo", "leakz", "NickyB", "MistR", "IceBerg", "salazar"]
    assert [float(v) for v in rows.locator("b").all_inner_texts()] == [9.2, 8.7, 7.6, 7.2, 6.9, 5.3]
    for i, (opponent, gap) in enumerate(zip(["leakz", "NickyB", "MistR", "IceBerg", "salazar"], ["+0.5", "+1.6", "+2.0", "+2.3", "+3.9"])):
        rival = p.locator(f"#cover [data-act=rival][data-id='{i}']")
        rival.tap()
        assert rival.get_attribute("aria-pressed") == "true"
        assert p.locator("#cover .versus button[aria-pressed=true]").count() == 1
        assert p.locator("#cover .contest .gap b").inner_text() == gap
        assert opponent in p.locator("#cover .contest").inner_text()
    # The matchup portraits use a shared local image, with a different offset for each player.
    faces = rows.locator(".face i")
    assert len(set(faces.evaluate_all("els => els.map(e => getComputedStyle(e).backgroundPosition)"))) == 6
    assert faces.first.evaluate("""async e => {
        const img = new Image();
        img.src = getComputedStyle(e).backgroundImage.slice(5, -2);
        await img.decode();
        return new URL(img.src).origin === location.origin && img.naturalWidth > 0;
    }""")
    p.locator("#cover .return").tap()
    p.locator("#cover .more-players").tap()
    assert p.locator("#cover").is_hidden() and p.locator(".back-poster:focus").count() == 1
    first = p.locator(".who-t b").inner_text()
    p.locator(".advance").tap()
    assert p.locator(".who-t b").inner_text() != first
    for key in ("Enter", "Space"):
        before = p.locator(".who-t b").inner_text()
        p.locator(".advance").press(key)
        assert p.locator(".advance:focus").count() == 1
        name = p.locator(".who-t b").inner_text()
        assert name != before and name in p.locator("#say").text_content()
    p.locator(".back-poster").tap()
    assert p.locator("#cover .hook:focus").count() == 1
    assert p.locator("#cover .athlete-name").text_content() == "nilo"
    assert p.locator("#cover .athlete-name").inner_text() == "NILO"
    assert p.locator("#cover .subject b").inner_text() == "Headshots"


@pytest.mark.parametrize("action,scene", [("compare", 1), ("auto", 2), ("start", 0)])
def test_expanded_replay_survives_a_shortcut_and_back(phone, action, scene):
    p = start(phone)
    chapter(p, "nfl")
    p.locator("#cover .sample").tap()
    p.locator("#cover [data-id=prizepicks]").tap()
    p.locator(f"#dock [data-act={action}]").tap()
    p.wait_for_selector(f"#tour[data-scene='{scene}']")
    assert p.locator("#cover").is_hidden()
    if action == "compare":
        assert p.locator("#rails [aria-pressed=true]").get_attribute("data-id") == "prizepicks"
    p.locator("#top [data-act=back]").tap()
    p.wait_for_selector("#tour[data-scene=door] #cover .inspect")
    assert p.locator("#cover .lines [aria-pressed=true]").get_attribute("data-id") == "prizepicks"
    assert p.locator("#cover .model .g").inner_text() == "Lean"
    assert p.context.away == []


# Test the painted words, not just their flex containers. Text that overruns a
# narrow player name column can cover the probability in the adjacent column.
LAYOUT = """cover => {
  const rect = e => e.getBoundingClientRect(), bad = [];
  const viewport = rect(cover), dock = rect(document.querySelector('#dock'));
  const inside = (r, s) => r.left >= s.left - 1 && r.right <= s.right + 1 &&
      r.top >= s.top - 1 && r.bottom <= s.bottom + 1;
  const touches = (a,b) => Math.min(a.right,b.right) - Math.max(a.left,b.left) > 1 &&
      Math.min(a.bottom,b.bottom) - Math.max(a.top,b.top) > 1;
  const group = selector => {
    const cells = [];
    for (const el of cover.querySelectorAll(selector)) {
      const range = document.createRange();
      range.selectNodeContents(el);
      for (const r of range.getClientRects()) {
        if (!r.width || !r.height) continue;
        if (!inside(r,viewport)) bad.push(['clipped', el.innerText, r.toJSON()]);
        for (const [other, q] of cells) {
          if (other !== el && touches(r,q)) bad.push(['overlap', other.innerText, el.innerText]);
        }
        cells.push([el, r]);
      }
    }
  };
  if (viewport.bottom > dock.top + 1) bad.push('dock covers replay');
  group('.sample > *');
  group('.surname small, .athlete-name, .surname span, .film, .sample');
  // Range includes blank ascent and descent outside the line box. Compare
  // visible letter extents between adjacent lines of the display headline.
  const ctx = document.createElement('canvas').getContext('2d');
  const words = [...cover.querySelectorAll('.athlete-name b')];
  let lastY;
  for (const word of words) {
    const b=rect(word), cs=getComputedStyle(word);
    if (!b.height || !b.width) continue;
    ctx.font = cs.fontWeight + ' ' + cs.fontSize + ' ' + cs.fontFamily;
    const m=ctx.measureText(word.textContent);
    const baseline=b.top + b.height/2;
    const top=baseline - m.actualBoundingBoxAscent;
    if (lastY != null && top < lastY) bad.push(['colliding letters',word.textContent]);
    lastY=baseline + m.actualBoundingBoxDescent;
  }
  group('.return, .source, .contest > div, .research h3, .versus > div');
  group('.model > span, .counts, .histogram i b, .histogram .rule b, .versus > div');
  for (const b of cover.querySelectorAll('button')) {
    const r = rect(b);
    if (!r.width || !r.height) continue;
    if (!inside(r,viewport) || !b.contains(document.elementFromPoint(r.x+r.width/2, r.y+r.height/2)))
        bad.push(['unreachable', b.innerText]);
  }
  return bad;
}"""


@pytest.mark.parametrize("size", [(320, 568), (375, 647), (390, 700), (393, 790), (393, 852), (430, 839)])
def test_photos_load_and_results_fit_without_covering_each_other(phone, size):
    p = start(phone, size)
    photos = json.loads(p.locator("#pg-tour-data").text_content())["covers"]
    assert len(set(photos.values())) == 3
    cover = p.locator("#cover")
    for sport in ("nba", "nfl", "cs2"):
        chapter(p, sport)
        img = cover.locator(".athlete")
        assert img.get_attribute("src") == photos[sport]
        assert img.evaluate("""async e => {
            await e.decode();
            return new URL(e.currentSrc).origin === location.origin &&
                e.naturalWidth >= 200 && e.naturalHeight >= 200 && e.getBoundingClientRect().height > 80;
        }""")
        clean(p)
        assert cover.evaluate(LAYOUT) == [], (size, sport)
        cover.locator(".sample").tap()
        assert cover.evaluate(LAYOUT) == [], (size, sport)
        if sport == "nfl":
            cover.locator("[data-id=prizepicks]").tap()
            assert cover.evaluate(LAYOUT) == [], (size, sport)
        cover.locator(".return").tap()
    assert p.context.away == []


@pytest.mark.parametrize("size,top,bottom", [
    ((320, 568), 0, 0), ((393, 790), 0, 0),
    ((375, 812), 44, 34), ((393, 852), 59, 34), ((390, 844), 47, 34),
])
def test_auto_build_shows_the_threshold_for_the_exact_leg_and_clears_the_previous_build(phone, site, size, top, bottom):
    make, show = phone
    ctx = make(size, shell="lab")
    if top or bottom:
        # WebKit on a computer reports zero device insets. Keep the true
        # viewport for media queries while exercising the phone's safe area.
        def screen(route):
            response = route.fetch()
            body = response.body().replace(b"env(safe-area-inset-top)", f"{top}px".encode())
            body = body.replace(b"env(safe-area-inset-bottom)", f"{bottom}px".encode())
            route.fulfill(status=200, content_type="text/html; charset=utf-8", body=body)
        ctx.route(site.base + "/", screen)
    p = show(ctx)
    data = json.loads(p.locator("#pg-tour-data").text_content())
    modes = [m for m in data["modes"] if m["legs"]]
    assert {m["id"] for m in modes} == {"top", "around", "soon", "mixed"}
    p.locator("#dock [data-act=auto]").tap()
    for m in modes:
        p.locator(f"[data-act=generate][data-id='{m['id']}']").tap()
        assert p.locator("#slip [aria-expanded=true]").count() == 0
        for i, leg in enumerate(m["legs"]):
            row = p.locator(f"#slip [data-act=leg][data-id='{i}']")
            row.tap()
            assert row.get_attribute("aria-expanded") == "true"
            note = p.locator("#leg-note")
            text = note.inner_text()
            assert leg["name"] in text and leg["match"] in text and leg["per"] in text
            threshold = (f"{math.floor(leg['line']) + 1} or more" if leg["side"] == "over"
                         else f"{math.ceil(leg['line']) - 1} or fewer")
            assert threshold in text and leg["stat"].lower() in text
            rect = note.bounding_box()
            area = p.locator("#more").bounding_box()
            assert rect["y"] >= area["y"] - 1
            assert rect["y"] + rect["height"] <= min(area["y"] + area["height"], p.locator("#dock").bounding_box()["y"]) + 1
            assert p.locator("#more").evaluate("el => el.scrollTop") == 0
        row.tap()
        assert p.locator("#slip [aria-expanded=true]").count() == 0
    assert p.context.away == []
