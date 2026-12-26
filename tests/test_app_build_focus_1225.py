"""Compare only complete replay builds and commit only an explicit selection."""
import json
import re

import pytest

import server
import tour_v2
from tests.test_app_tour_1223 import choose_path, env, kit, phone, site  # noqa: F401


def test_only_the_app_marks_a_valid_archived_starting_pick():
    builds = json.loads(server.web_file("v3/landing-multi3.json"))["builds"]
    saved = next(b for b in builds if b["id"] == "around")

    def marked(build, app=True):
        mode, = tour_v2._modes({"builds": [build]}, {}, {"nba"}, {"underdog"}, app=app)
        return [(i, leg) for i, leg in enumerate(mode["legs"]) if "anchor" in leg]

    (index, leg), = marked(saved)
    assert index == saved["anchor"] == 2 and leg["anchor"] is True
    assert (leg["name"], leg["side"], leg["line"], leg["stat"]) == ("LeBron James", "over", 5.5, "Assists")
    assert not marked(saved, app=False)
    assert not marked(dict(saved, id="top"))
    assert not marked(dict(saved, pick="LeBron James Over 6.5 Assists"))
    assert not marked({k: v for k, v in saved.items() if k != "anchor"})
    for invalid in (None, True, "2", 2.0, -1, 1, len(saved["legs"])):
        assert not marked(dict(saved, anchor=invalid)), invalid


def launch(phone, size=(393, 790), edit=None, site=None):
    make, show = phone
    ctx = make(size, shell="lab")
    if edit:
        def fixture(route):
            response = route.fetch()
            html = response.body().decode()
            part = re.search(r'id="pg-tour-data">(.*?)</script>', html, re.S)
            data = json.loads(part[1])
            edit(data)
            content = json.dumps(data).replace("</", r"<\/")
            route.fulfill(response=response, body=html[:part.start(1)] + content + html[part.end(1):])
        ctx.route(site.base + "/", fixture)
    p = show(ctx)
    choose_path(p, "auto")
    return p


def mode(p):
    return p.evaluate("history.state.pgTour.mode")


def mode_grid(p):
    """Check every tap target after scrolling the shared pane. The grid can move vertically."""
    grid = p.locator(".modes")
    grid.evaluate("e => e.scrollIntoView({block:'center',behavior:'instant'})")
    assert grid.evaluate("""e => {
        const pane = e.closest('.tour-scroll'), view = pane.getBoundingClientRect();
        const top = document.querySelector('#top'), dock = document.querySelector('#dock');
        const buttons = [...e.querySelectorAll('[data-act=generate]')];
        return pane.scrollWidth <= pane.clientWidth + 1 && view.top >= top.getBoundingClientRect().bottom - 1 &&
          view.bottom <= dock.getBoundingClientRect().top + 1 && buttons.length === 4 && buttons.every(b => {
            const r = b.getBoundingClientRect(), x = r.x + r.width/2;
            return r.height >= 44 && r.width >= 44 && r.top >= view.top && r.bottom <= view.bottom + 1 &&
              b.scrollWidth <= b.clientWidth + 1 && b.scrollHeight <= b.clientHeight + 1 &&
              [r.top + 2, r.bottom - 2].every(y => b.contains(document.elementFromPoint(x,y)));
          });
    }""")
    return grid.locator("button").evaluate_all("bs => bs.map(b => [b.offsetLeft,b.offsetWidth,b.offsetHeight])")


def assert_pin(root, rows, key):
    pins = root.locator(f"{rows} .pick-pin")
    assert pins.count() == (1 if key == "around" else 0)
    if key == "around":
        assert pins.is_visible()
        assert root.locator(f"{rows}:has(.pick-pin) b").all_text_contents() == ["LeBron James"]


def assert_selected_build(p, key):
    assert p.locator(".modes [aria-pressed=true]").get_attribute("data-id") == key
    assert_pin(p, "#slip .rmain", key)
    names = p.locator('#slip button.rmain[aria-label*="Starting pick"] .rn b').all_text_contents()
    assert names == (["LeBron James"] if key == "around" else [])
    description = p.locator("#built").inner_text()
    if key == "around":
        assert description == "Built around LeBron James over 5.5 assists."
    else:
        assert "LeBron James" not in description


@pytest.mark.parametrize("size,moving", [((320, 568), False), ((393, 790), True)])
def test_auto_build_deals_a_whole_slip_before_any_player_is_chosen(phone, size, moving):
    make, show = phone
    p = show(make(size, shell="lab", moving=moving))
    choose_path(p, "auto")
    assert mode(p) == "top" and p.evaluate("history.state.pgTour.calls") == {}
    assert p.locator(".modes button").evaluate_all("bs => bs.map(b=>b.dataset.id)") == ["top", "soon", "mixed", "around"]
    assert "Replay" in p.locator("#when").inner_text()
    assert "Grader chose all 3 picks for you" in p.locator("#built").inner_text()
    assert p.locator("#more .build h2").inner_text() == "Still building by hand?"
    assert "rebuild the slip" in p.locator("#built").inner_text()
    assert "Top picks replay on PrizePicks" in p.locator("#say").text_content()
    names = p.locator("#slip .rn b")
    assert names.all_text_contents() == ["Jayson Kent", "Dean Wade", "IceBerg"]
    assert p.locator("#slip [aria-expanded=true], #slip .pick-pin").count() == 0
    assert p.locator("#slip .rn").evaluate_all("els => els.map(e=>getComputedStyle(e).animationName)") == [
        "slip-pick" if moving else "none"] * 3
    assert p.locator("#slip [data-act=leg]").evaluate_all("""rows => rows.length === 3 && rows.every(b=>{
        const r = b.getBoundingClientRect();
        return getComputedStyle(b).animationName === 'none' && r.height >= 44 &&
          b.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2));
    })""")
    before = mode_grid(p)
    for key, sports, words in [("top", "NBA + CS2", "all 3 picks"), ("soon", "CS2", "next few hours"),
                               ("mixed", "CS2 + NBA + NFL", "3 sports"), ("around", "NBA", "Built around")]:
        button = p.locator(f".modes [data-id='{key}']")
        button.press("Enter")
        assert button.evaluate("b => document.activeElement === b") and mode(p) == key
        assert words in p.locator("#built").inner_text()
        assert p.locator("#slip .slip-count").inner_text() == "3 picks · " + sports
        assert p.locator("#slip .cols, #more, #built").evaluate_all("""els => els.every(
            e => e.scrollWidth <= e.clientWidth + 1 && e.scrollHeight <= e.clientHeight + 1)""")
        assert mode_grid(p) == before
    p.reload()
    assert mode(p) == "around" and p.locator("#slip .row.deal").count() == 0
    assert_selected_build(p, "around")
    assert not p.context.away


def test_manual_swap_scrolls_to_all_four_build_buttons_with_the_dock_fixed(phone):
    make, show = phone
    p = show(make((320, 568), shell="lab"))
    choose_path(p, "full")
    p.locator(".half[data-id=under]").tap()
    p.locator("#dock .cta").tap()
    p.locator("#rails [data-id=prizepicks]").tap()
    p.locator("#dock .cta").tap()
    for side in ("under", "over"):
        p.locator(f".half[data-id={side}]").tap()
        p.locator("#dock .cta").tap()
    p.locator("#dock [data-act=swap]").tap()
    p.locator("[data-builder] .modes").wait_for()
    assert " ".join(p.locator("#head h1").inner_text().split()) == "Swapped. No Leans left."
    assert "Explore the board" in p.locator("#dock .cta").inner_text()
    head, cta = p.locator("#top"), p.locator("#dock .cta")
    fixed = head.bounding_box(), cta.bounding_box()
    before = mode_grid(p)
    assert p.locator(".tour-scroll").evaluate("e => e.scrollTop > 0 && !window.scrollY")
    for key in ("mixed", "soon", "around", "top"):
        p.locator(f".modes [data-id={key}]").tap()
        assert mode(p) == key
        assert mode_grid(p) == before
        assert (head.bounding_box(), cta.bounding_box()) == fixed
        assert p.locator("#more").evaluate("e => !e.scrollTop && e.scrollHeight <= e.clientHeight + 1")


@pytest.mark.parametrize("size", [(320, 568), (393, 790)])
def test_all_preview_pairs_keep_the_original_until_used(phone, size):
    p = launch(phone, size)
    data = json.loads(p.locator("#pg-tour-data").text_content())
    builds = {m["id"]: m for m in data["modes"] if m["legs"]}
    assert set(builds) == {"top", "soon", "around", "mixed"}
    dialog = p.get_by_role("dialog", name="Compare builds")
    trigger = p.get_by_role("button", name="Compare builds", exact=True)
    for key, current in builds.items():
        p.locator(f".modes [data-id='{key}']").tap()
        assert_selected_build(p, key)
        original = p.locator("#slip").inner_text()
        trigger.tap()
        assert dialog.is_visible()
        assert dialog.locator(".diff-team b").all_text_contents() == [l["name"] for l in current["legs"]]
        assert dialog.locator(".diff-options button").count() == len(builds) - 1
        for alternative, candidate in builds.items():
            if key == alternative:
                continue
            dialog.locator(f"[data-id='{alternative}'][data-act=previewBuild]").tap()
            assert dialog.locator("[aria-pressed=true]").get_attribute("data-id") == alternative
            assert mode(p) == key and p.locator("#slip").inner_text() == original
            assert_pin(dialog, ".diff-team > div", key)
            assert_pin(dialog, ".diff-rows .rmain", alternative)
            fields = ("sport", "name", "match", "team", "stat", "line", "side", "per", "p", "g")
            common = [l["name"] for l in current["legs"] if current["app"] == candidate["app"]
                      and any(all(l.get(k) == r.get(k) for k in fields) for r in candidate["legs"])]
            assert dialog.locator(".retained b").all_text_contents() == common
            preview = dialog.locator(".diff-rows")
            for selector, field in ((".rn b", "name"), (".g", "g"), (".pc", "p")):
                expected = [f'{l["p"]:.1f}%' if field == "p" else l[field] for l in candidate["legs"]]
                assert preview.locator(selector).all_text_contents() == expected
            assert dialog.evaluate("""d => d.scrollHeight <= d.clientHeight+1 && d.scrollWidth <= d.clientWidth+1 &&
                [...d.querySelectorAll('button,.rn b,.rn small')].every(e => {
                  const r=e.getBoundingClientRect();
                  return r.top>=0 && r.bottom<=innerHeight && e.scrollWidth <= e.clientWidth+1 &&
                    (!e.matches('button') || r.height>=44 && r.width>=44 &&
                    e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)));
                })"""), (size, key, alternative)
        dialog.get_by_role("button", name="Close comparison").tap()
        assert not dialog.is_visible() and mode(p) == key
        assert_selected_build(p, key)
    assert not p.context.away


def test_apply_moves_the_entire_build_into_the_receipt_and_back(phone):
    p = launch(phone)
    p.locator("#slip [data-id='0']").tap()
    trigger = p.locator(".compare-builds")
    trigger.press("Enter")
    assert "IceBerg stays" in p.locator(".diff-preview").inner_text()
    p.keyboard.press("Escape")
    assert not p.locator(".build-diff[open]").count()
    assert p.locator("#slip [aria-expanded=true]").count() == 1 and mode(p) == "top"
    assert trigger.evaluate("b => b===document.activeElement")
    trigger.tap()
    p.locator("[data-act=previewBuild][data-id=around]").tap()
    p.locator(".diff-use").tap()
    assert mode(p) == "around"
    assert_selected_build(p, "around")
    assert not p.locator("#slip [aria-expanded=true]").count()
    assert "Underdog" in p.locator(".knob").inner_text()
    expected = p.locator("#slip .rn b").all_text_contents()
    assert expected == ["Ivica Zubac", "Dyson Daniels", "LeBron James"]
    p.locator("#dock .cta").tap()
    p.locator("#dock .cta").tap()
    assert p.locator(".replay-ticket .ticket-who b").all_text_contents() == expected
    p.go_back()
    p.go_back()
    assert p.locator("#slip .rn b").all_text_contents() == expected
    assert_selected_build(p, "around")
    assert mode(p) == "around" and not p.context.away


@pytest.mark.parametrize("markers", [{}, {2: "true"}, {1: True, 2: True}], ids=["missing", "malformed", "ambiguous"])
def test_around_never_guesses_the_starting_pick(phone, site, markers):
    def change(data):
        around = next(m for m in data["modes"] if m["id"] == "around")
        for leg in around["legs"]:
            leg.pop("anchor", None)
        for index, value in markers.items():
            around["legs"][index]["anchor"] = value

    p = launch(phone, edit=change, site=site)
    p.locator(".modes [data-id=around]").tap()
    assert mode(p) == "around" and "LeBron James" in p.locator("#slip").inner_text()
    assert not p.locator('#slip .pick-pin, #slip [aria-label*="Starting pick"]').count()
    assert "LeBron James" not in p.locator("#built").inner_text()
    p.locator(".compare-builds").tap()
    dialog = p.get_by_role("dialog", name="Compare builds")
    assert dialog.is_visible() and not dialog.locator(".pick-pin").count()


def test_projection_and_history_match_the_exact_offer(phone):
    p = launch(phone, (320, 568))
    proof = p.locator("#head p")
    for key, index, expected in [
        ("top", 0, "Projection 2.3 · Under in 8 of the last 10"),
        ("top", 1, "48 fit this build"),
        ("around", 2, "Projection 5.8 · Over in 6 of the last 10"),
        ("soon", 0, "Projection 12.7 · Under in 5 of the last 10"),
        ("mixed", 1, "Projection 2.3 · Under in 7 of the last 10"),
    ]:
        p.locator(f".modes [data-id='{key}']").tap()
        before = mode_grid(p)
        pick = p.locator(f"#slip [data-id='{index}']")
        pick.tap()
        assert expected in proof.inner_text()
        assert p.locator("#leg-note").evaluate("""e => {
            const r = e.getBoundingClientRect(), pane = e.closest('.tour-scroll').getBoundingClientRect();
            return r.top >= pane.top - 1 && r.bottom <= pane.bottom + 1 &&
              e.contains(document.elementFromPoint(r.x + r.width/2, r.y + r.height/2));
        }""")
        pick.tap()
        assert "lines checked" in proof.inner_text()
        assert mode_grid(p) == before


def test_lookalikes_cannot_inherit_a_projection_or_count_as_retained(phone, site):
    def change(d):
        builds = {m["id"]: m for m in d["modes"]}
        builds["top"]["legs"][0]["per"] = "First half"
        builds["soon"]["legs"][0]["line"] += 1
    p = launch(phone, edit=change, site=site)
    p.locator("#slip [data-id='0']").tap()
    assert "Projection" not in p.locator("#head p").inner_text()
    p.locator(".compare-builds").tap()
    p.locator("[data-act=previewBuild][data-id=soon]").tap()
    assert not p.locator(".build-diff .retained").count()
    assert "All 3 picks change" in p.locator(".diff-preview").inner_text()
