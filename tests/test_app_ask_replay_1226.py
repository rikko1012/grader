"""Ask about the iPhone replay without leaving the tour or saving a question."""
import pytest

from tests.test_app_tour_1223 import bought, env, kit, phone, sells, site  # noqa: F401


TRIGGER = "#top button[data-act=question]"


def open_ask(p):
    p.locator(TRIGGER).tap()
    dialog = p.locator("dialog.ask-replay[open]")
    assert dialog.is_visible()
    return dialog


def ask(dialog, question, *, enter=True):
    field = dialog.locator("input#ask-query")
    field.fill(question)
    if enter:
        field.press("Enter")
    else:
        dialog.locator("form button[type=submit]").tap()
    return dialog.locator(".ask-answer").inner_text()


def check_layout(dialog):
    # Check before Playwright can scroll a clipped control into view.
    assert dialog.evaluate("""d => {
        const box = d.getBoundingClientRect();
        if (box.left < 0 || box.right > innerWidth || box.top < 0 || box.bottom > innerHeight ||
            d.scrollWidth > d.clientWidth + 1 || document.documentElement.scrollWidth > innerWidth) return false;
        return ['[data-ask-close]', '#ask-query', 'button[type=submit]'].every(selector => {
            const el = d.querySelector(selector), r = el.getBoundingClientRect();
            return r.width >= 40 && r.height >= 43.5 && r.top >= box.top && r.bottom <= box.bottom &&
                el.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2));
        });
    }""")


def check_timeline(dialog, values, line, hits, ties=0):
    proof = dialog.locator(".ask-answer .ask-proof")
    caption = proof.locator("figcaption")
    assert f"Last {len(values)} · Under {line:.1f}" in caption.inner_text()
    total = f"{hits} of {len(values)}" + (f" · {ties} ties" if ties else "")
    assert caption.locator("b").inner_text() == total
    bars = proof.locator(".ask-bars")
    assert bars.get_attribute("aria-label") == "Oldest to newest, " + ", ".join(map(str, values))
    assert bars.locator("span b").all_text_contents() == list(map(str, values))
    assert bars.evaluate("""g => {
        const mark = parseFloat(g.querySelector(':scope > i').style.bottom);
        return [...g.querySelectorAll('span i')].map(i => Math.sign(parseFloat(i.style.height) - mark));
    }""") == [int(v > line) - int(v < line) for v in values]


@pytest.mark.parametrize("size", [(320, 568), (393, 790)])
def test_board_to_player_followups_stay_on_the_phone(phone, site, sells, size):
    make, show = phone
    p = show(make(size, shell="apple", direct=True))
    p.wait_for_load_state("networkidle")  # Let the tour finish loading its photos.
    requests = []
    p.on("request", lambda req: requests.append(req.url))
    state = "() => [location.href, history.length, history.state, {...localStorage}, {...sessionStorage}]"
    before = p.evaluate(state)
    dialog = open_ask(p)
    check_layout(dialog)
    check_timeline(dialog, [7, 1, 3, 4, 1, 1, 0, 2, 0, 1], 2.5, 7)
    ask(dialog, "Last 5?")
    check_timeline(dialog, [1, 0, 2, 0, 1], 2.5, 5)
    assert "Kyrie Irving" in ask(dialog, "What's his projection?")
    proof = dialog.locator(".ask-proof")
    assert proof.locator("figcaption").inner_text() == "0.2 below the line"
    assert proof.locator(".ask-track b").all_inner_texts() == ["2.3", "2.5"]
    assert "PrizePicks line" in proof.inner_text()
    dialog.locator("[data-ask-scope=board]").tap()
    ask(dialog, "Show NBA A grades", enter=False)
    check_layout(dialog)
    answer = dialog.locator(".ask-answer")
    rows = answer.locator("[data-ask-row]")
    # The archived board includes two different players tied at 61.5.
    assert rows.count() == 3
    for row, name, chance in zip(rows.all_inner_texts(), ["VJ Edgecombe", "Jayson Kent", "Joel Embiid"], ["61.5%", "61.5%", "61.4%"]):
        assert name in row and chance in row
    rows.last.tap()
    assert "Joel Embiid" in answer.inner_text() and "VJ Edgecombe" not in answer.inner_text()
    # Embiid's replay contains totals only. Never fabricate ordered game bars.
    assert not proof.locator(".ask-bars").count()
    assert proof.locator(".ask-track b").all_inner_texts() == ["61.4%", "5 of 10"]
    assert proof.locator("figcaption").inner_text() == "Under 4.5 · Assists"
    followup = ask(dialog, "What's his projection?")
    assert "Joel Embiid" in followup and "4.2" in followup
    dialog.locator("[data-ask-prompt]").first.tap()
    assert answer.inner_text() not in ("", followup)
    dialog.locator("[data-ask-scope=player]").tap()
    kyrie = ask(dialog, "Tell me about Kyrie Irving")
    assert "Kyrie Irving" in kyrie and "56.0%" in kyrie
    assert p.evaluate(state) == before
    p.keyboard.press("Escape")
    p.wait_for_selector(TRIGGER + ":focus")
    assert not dialog.is_visible() and p.evaluate(state) == before
    assert not requests and not p.context.away and not site.asked and not bought(p)
    assert p.evaluate("__sent.every(([,m]) => ['prices', 'haptic'].includes(m.action))")
    assert not p.context.cookies() and not p.locator("#opened").count()


def test_study_and_compare_keep_the_selected_offer_and_why_sheet(phone):
    make, show = phone
    p = show(make((320, 568), shell="lab"))
    p.locator("#cover [data-act=edition][data-id=nfl]").tap()
    p.locator("#cover .sample").tap()
    dialog = open_ask(p)
    study = ask(dialog, "Why this grade?")
    assert "Ladd McConkey" in study and "60.4%" in study
    catches = [5, 3, 4, 0, 1, 4, 5, 2, 6, 6]
    check_timeline(dialog, catches, 5.5, 8)
    dialog.locator("[data-ask-close]").tap()
    p.locator("#dock .continue-study").tap()
    p.locator("#rails [data-id=prizepicks]").tap()
    dialog = open_ask(p)
    selected = ask(dialog, "Why this grade?")
    assert "PrizePicks" in selected and "50.9%" in selected and "60.4%" not in selected
    check_timeline(dialog, catches, 5, 6, ties=2)
    dialog.locator("[data-ask-close]").tap()
    p.locator("#dock [data-act=why]").tap()
    assert "50.9%" in p.locator("#sheet .it").inner_text()
    p.keyboard.press("Escape")
    p.locator("#dock [data-act=next]").tap()
    assert p.locator("#tour").get_attribute("data-scene") == "2"


def test_board_uses_the_active_sport_and_keeps_the_plan_step_separate(phone, site):
    make, show = phone
    p = show(make((393, 790), shell="lab"))
    p.locator("#dock [data-act=start]").tap()
    p.locator("dialog.tour-path [data-go=auto]").tap()
    p.locator("#dock .cta").tap()
    p.locator(".sports [data-id=nfl]").tap()
    dialog = open_ask(p)
    ask(dialog, "Top 2 lines on the board")
    rows = dialog.locator(".ask-answer [data-ask-row]").all_inner_texts()
    assert len(rows) == 2 and "Ladd McConkey" in rows[0] and "Kyle Juszczyk" in rows[1]
    dialog.locator("[data-ask-close]").tap()
    assert p.locator(".sports [aria-pressed=true]").get_attribute("data-id") == "nfl"
    p.locator("#dock [data-act=next]").tap()
    assert p.locator("#tour").get_attribute("data-scene") == "4"
    assert not p.locator(TRIGGER).is_visible() and not p.context.away
    assert p.goto(site.base + "/tour").status == 200
    assert not p.locator(TRIGGER + ", dialog.ask-replay").count()
