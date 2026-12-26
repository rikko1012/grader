"""The phone's opening cover has two child views in the tab's own history."""
from tests.test_app_tour_1223 import env, kit, phone, site  # noqa: F401


def test_opponent_survives_reload_and_back_forward(phone):
    make, show = phone
    p = show(make((375, 647), shell="lab"))
    initial = p.evaluate("history.length")
    p.locator("#cover [data-id=cs2]").tap()
    p.locator("#cover .sample").tap()
    selected = p.locator("#cover [data-act=rival][data-id='4']")
    selected.tap()
    p.reload()
    selected.wait_for()
    assert selected.get_attribute("aria-pressed") == "true"
    assert "salazar" in p.locator("#cover .contest").inner_text()
    p.go_back()
    p.wait_for_selector("#cover .sample:focus")
    assert p.locator("#cover").get_attribute("data-sport") == "cs2"
    assert p.evaluate("history.state.pgTour.rival") == 4
    p.go_forward()
    p.wait_for_selector("#cover .return:focus")
    assert selected.get_attribute("aria-pressed") == "true"
    p.locator("#cover .return").tap()
    p.wait_for_function("!history.state.inside")
    # The parent cover can change sports before Forward reopens the study.
    p.locator("#cover [data-id=nfl]").tap()
    p.go_forward()
    p.wait_for_selector("#cover .return:focus")
    assert selected.get_attribute("aria-pressed") == "true"
    p.locator("#cover .return").tap()
    p.wait_for_selector("#cover[data-sport=nfl] .sample:focus")
    p.locator("#cover [data-id=cs2]").tap()
    p.locator("#cover .sample").tap()
    assert selected.get_attribute("aria-pressed") == "true"
    assert p.evaluate("history.length") == initial + 1
    assert not p.context.away


def test_more_and_study_each_take_one_history_entry(phone):
    make, show = phone
    p = show(make(shell="lab", moving=True))
    initial = p.evaluate("history.length")
    p.locator("#cover [data-id=nfl]").tap()
    p.locator("#cover .card-grade").tap()
    p.locator("#cover [data-act=price][data-id=prizepicks]").tap()
    p.go_back()
    p.wait_for_selector("#cover .sample:focus")
    assert p.locator("#cover .stamp").inner_text() == "Lean"
    p.locator("#cover .more-players").tap()
    p.locator(".advance").tap()
    player = p.locator(".who-t b").inner_text()
    p.go_back()
    p.wait_for_selector("#cover .hook:focus")
    assert p.locator("#cover .stamp").inner_text() == "Lean"
    p.go_forward()
    p.wait_for_selector(".back-poster:focus")
    assert p.locator(".who-t b").inner_text() == player
    p.locator(".back-poster").tap()
    p.wait_for_function("!history.state.inside")
    assert p.locator("#cover .hook:focus").count() == 1
    assert p.evaluate("history.length") == initial + 1
    p.go_forward()
    p.wait_for_selector(".back-poster:focus")
    assert p.locator(".who-t b").inner_text() == player
    assert not p.context.away


def test_sign_in_and_shortcuts_leave_the_underlying_view_intact(phone):
    make, show = phone
    p = show(make(shell="lab"))
    p.locator("#cover .more-players").tap()
    p.locator("#dock [data-login]").tap()
    p.wait_for_selector("#in-title:focus")
    p.keyboard.press("Escape")
    p.wait_for_function("document.documentElement.dataset.open === ''")
    assert p.locator(".back-poster").is_visible()
    p.keyboard.press("Escape")
    p.wait_for_function("!history.state.inside")
    p.locator("#cover .sample").tap()
    p.locator("#dock [data-act=carry]").tap()
    p.wait_for_selector("#tour[data-scene='2']")
    p.go_back()
    p.wait_for_selector("#cover .return:focus")
    p.keyboard.press("Escape")
    p.wait_for_function("!history.state.inside")
    assert p.locator("#cover .sample:focus").count() == 1
    p.go_forward()
    p.wait_for_selector("#cover .return:focus")
    p.go_forward()
    p.wait_for_selector("#tour[data-scene='2']")
    assert not p.context.away


def test_old_session_with_no_cover_entry_stays_in_the_app(phone):
    make, show = phone
    p = show(make(state={"step": -1, "feature": "cs2", "expanded": True, "rival": 1}))
    initial = p.evaluate("history.length")
    assert "NickyB" in p.locator("#cover .contest").inner_text()
    p.locator("#cover .return").tap()
    p.wait_for_selector("#cover .sample:focus")
    assert not p.evaluate("history.state.pgTour.expanded")
    assert p.evaluate("history.length") == initial
