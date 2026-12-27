"""Real member sheets, 390 px app + desktop browser. Local fixture, no Google calls."""
import json
import os
from pathlib import Path

import pytest

from tests.test_every_track_1223_browser import env, find  # noqa: F401
from tests.test_genie_everywhere_browser import engines, expansion, page_env, site  # noqa: F401
from tests.test_launch_board_browser import CONTRAST, ROW
from tests.test_upgrade_browser import no_h_scroll

SCREENS = os.getenv("GENIE_SHOTS")
SIZES = pytest.mark.parametrize("engine,theme,width", [("chromium", "dark", 390), ("webkit", "light", 390), ("chromium", "dark", 1440)])
INPUT = "#hub-ask-q"
OUTPUT = "#hub-ask-out"


def shot(p, title):
    no_h_scroll(p)
    if SCREENS:
        Path(SCREENS).mkdir(exist_ok=True, parents=True)
        p.wait_for_timeout(350)
        p.screenshot(path=str(Path(SCREENS) / f"dialog-{title}-{p.name}.png"))


def speak(p, q):
    p.locator(INPUT).fill(q)
    with p.expect_response("**/api/upgrade/genie") as incoming:
        p.locator(INPUT).press("Enter")
    response = incoming.value.json()
    assert "sentences" in response, (q, response)
    p.wait_for_selector(".h-talk-a")
    return p.locator(OUTPUT).inner_text(), response


def board(p, q):
    find(p, q)
    p.locator("#hub-q").press("Enter")


def card(p):
    p.wait_for_selector(ROW)
    p.locator(ROW).first.locator(".h-player").click()
    p.wait_for_selector("#hub-detail [data-hub=card-tab][data-id=ask]", state="attached")
    p.evaluate("document.querySelector('#hub-detail [data-hub=card-tab][data-id=ask]').click()")
    p.wait_for_selector(INPUT)


@SIZES
def test_replies_are_scoped_and_can_be_cleared(site, engine, theme, width):  # noqa: F811
    p = site("/#/board?sport=nba", engine, theme, width)
    card(p)
    first, result = speak(p, "Should I take it?")
    assert "Grader" in first and "projection" in first
    why, result = speak(p, "Why?")
    assert "forecast" in why and why != first and result["quota"]["questions_used"] == 2, (why, result)
    shot(p, "why")
    recent, result = speak(p, "How often did it go under in the last five?")
    assert "Under" in recent and "of 5" in recent, (recent, result)
    assert "points in" in recent.lower() and "recent results." in recent.lower(), recent
    assert all(detail in recent for detail in result["reply"][1:]), (recent, result)
    more, result = speak(p, "And over?")
    assert "Over" in more and "of 5" in more and result["context"]["n"] == 5, more
    assert set(p.sent[-1][1]["context"]) == {"scope", "topic", "side", "n"} and "Why?" not in json.dumps(p.sent[-1])
    p.locator(".h-talk-log summary").click()
    assert "Why?" in p.locator(".h-talk-log").inner_text()
    p.locator(".h-talk-log summary").click()
    assert min(p.evaluate(CONTRAST, "#hub-ask-out .h-talk-a p")) >= 4.5
    shot(p, "follow")
    reason, result = speak(p, "Why?")
    assert "I counted" in reason and "above" in reason
    no, result = speak(p, "Can you guarantee a win?")
    assert not result["matched"] and result["quota"]["questions_used"] == 5 and "promise" in no
    shot(p, "risk")
    p.locator("[data-hub=genie-clear]").click()
    assert not p.locator(".h-talk-q").count() and p.locator(INPUT).input_value() == ""
    fresh, result = speak(p, "What do you mean?")
    assert not result["matched"] and "context" not in p.sent[-1][1]
    speak(p, "<img src=x onerror=alert(1)>")
    assert not p.locator(".h-talk-q img").count()
    p.evaluate("[...document.querySelectorAll('#hub-decision button[data-hub]')].find(b=>/Over|Under/.test(b.innerText)&&b.getAttribute('aria-pressed')!=='true').click()")
    assert not p.locator(".h-talk-log").count() and not p.locator(".h-talk-q").count()
    assert not p.google.requests


@SIZES
def test_ask_a_named_question_from_the_board(site, engine, theme, width):  # noqa: F811
    p = site("/#/board?sport=nba", engine, theme, width)
    p.wait_for_selector(ROW)
    board(p, "What is Nyk PlayerA’s projection?")
    p.wait_for_function("document.querySelector('#hub-genie [role=status]') && !/Reading/.test(document.querySelector('#hub-genie').innerText)",timeout=6000)
    assert p.locator("[data-hub=genie-option]").count(), (p.locator("#hub-genie").inner_text(), p.sent, p.errors)
    assert "Which line" in p.locator("#hub-genie").inner_text()
    shot(p, "which-line")
    p.locator("[data-hub=genie-option]", has_text="Points").first.click()
    p.wait_for_selector(".h-talk-a", timeout=9000)
    assert "Nyk PlayerA" in p.locator(OUTPUT).inner_text() and "projected" in p.locator(OUTPUT).inner_text(), p.locator(OUTPUT).inner_text()
    answer, result = speak(p, "What about the other side?")
    assert "Nyk PlayerA" in answer and result["matched"]
    shot(p, "from-board")
    assert not p.google.requests


def test_exact_match_market_guide_and_filter_follow_up(site):  # noqa: F811
    p = site("/#/board?sport=nba", "chromium", "dark", 1440)
    p.wait_for_selector(ROW)
    board(p, "What do you have besides assists?")
    p.wait_for_function("document.querySelector('#hub-genie [role=status]') && !/Reading/.test(document.querySelector('#hub-genie').innerText)",timeout=6000)
    assert p.locator("[data-hub=genie-option]").count(), (p.locator("#hub-genie").inner_text(), p.sent, p.errors)
    p.locator("[data-hub=genie-option]", has_text="Points").first.click()
    p.wait_for_selector(".h-gq-undo")
    board(p, "And unders?")
    p.wait_for_function("document.querySelector('#hub-genie').innerText.includes('Under')")
    assert "points" in p.locator("#hub-genie").inner_text().lower()
    board(p, "What's Nyk PlayerA's points projection on PrizePicks?")
    p.wait_for_selector(".h-talk-a", timeout=9000)
    assert "Nyk PlayerA" in p.locator(OUTPUT).inner_text()
    assert p.sent[-1][1]["book"] == "prizepicks" and not p.google.requests


def test_revised_forecast_clears_stale_genie_context_without_resending(site):
    p = site("/#/board?sport=nba", "chromium", "dark", 390)
    card(p)
    speak(p, "What is his projection?")
    assert p.sent[-1][1].get("read_rev")
    requests = []
    p.on("request", lambda r: requests.append(r.url) if any(x in r.url for x in ("/api/upgrade/board?sport=nba", "/api/upgrade/live?board=nba")) else None)      # the board, or what changed on it
    p.route("**/api/upgrade/genie", lambda r: r.fulfill(status=409, json={"error": "offer_changed"}), times=1)
    p.locator(INPUT).fill("Why?")
    with p.expect_response("**/api/upgrade/genie") as reply:
        p.locator(INPUT).press("Enter")
    assert reply.value.status == 409
    p.wait_for_function("document.querySelector('#hub-ask-out')?.innerText.includes('forecast changed')")
    p.wait_for_timeout(350)
    assert requests and len([key for key, _ in p.sent if key == "genie"]) == 2
    assert not p.locator(".h-talk-log").count()
    _, fresh = speak(p, "What is his projection?")
    assert fresh["topics"] == ["projection"] and "context" not in p.sent[-1][1] and not p.google.requests


def test_clarify_the_named_player_by_typing_the_answer(site):
    p = site("/#/board?sport=nba", "chromium", "dark", 390)
    p.wait_for_selector(ROW)
    board(p, "What is Nyk PlayerA’s projection?")
    p.wait_for_selector("[data-hub=genie-option]", timeout=8000)
    board(p, "First half")
    p.wait_for_function("document.querySelector('#hub-genie').innerText.includes('don’t see that option')",timeout=7000)
    assert "Nyk PlayerA" in p.locator("#hub-genie").inner_text()
    board(p, "The points one")
    p.wait_for_function("document.querySelector('#hub-genie').innerText.includes('Which of these')",timeout=7000)
    assert all("Points" in item for item in p.locator("[data-hub=genie-option]").all_text_contents())
    shot(p, "clarified-lines")
    board(p, "On PrizePicks")
    p.wait_for_selector(".h-talk-a", timeout=9000)
    assert "Nyk PlayerA" in p.locator(OUTPUT).inner_text() and "projected" in p.locator(OUTPUT).inner_text()
    assert p.sent[-1][1]["book"] == "prizepicks" and not p.google.requests
    answer, result = speak(p, "And his last five?")
    assert result["topics"] == ["history"] and "Nyk PlayerA" in answer
    shot(p, "clarified-history")


def fantasy_board(env):
    doc, view = env.sports.boards["nba"]
    for market, stat, label in zip(doc["markets"], ["pp_3667b89283deb190", "pra"], ["Fantasy Score", "Pts+Rebs+Asts"]):
        if label == "Fantasy Score":
            market["q"] = [q for q in market["q"] if q["p"] == "prizepicks"]
        old = market["k"]
        doc["stats"][stat] = label
        market["k"], market["st"] = old.replace("|" + market["st"] + "|", "|" + stat + "|"), stat
        view["rows"][market["k"]] = view["rows"].pop(old)


def test_fantasy_and_combo_guide_uses_listed_labels(site, env):  # noqa: F811
    fantasy_board(env)
    p = site("/#/board?sport=nba", "chromium", "dark", 390)
    p.wait_for_selector(ROW)
    board(p, "Why am I only getting assists?")
    choices = p.locator("[data-hub=genie-option]")
    choices.first.wait_for(timeout=7000)
    assert choices.filter(has_text="Fantasy").count() and choices.filter(has_text="PTS + REB + AST").count()
    shot(p, "markets")
    board(p, "Where can I find fantasy points?")
    p.wait_for_function("document.querySelectorAll('[data-hub=genie-option]').length===1")
    choices.first.click()
    p.wait_for_selector(".h-gq-undo", timeout=7000)
    assert "fantasy" in p.locator("#hub-genie").inner_text().lower()
    assert "fantasy" in p.locator(ROW).first.inner_text().lower()
    board(p, "How can I find combos?")
    choices.filter(has_text="PTS + REB + AST").first.click()
    p.wait_for_selector(".h-gq-undo", timeout=7000)
    assert "pts+rebs+asts" in p.locator(ROW).first.inner_text().replace(" ", "").lower()
    assert not p.google.requests


@pytest.mark.parametrize("engine,theme,width", [("webkit", "light", 390), ("chromium", "dark", 1440), ("chromium", "dark", 320)])
def test_fantasy_card_explanation_and_followup(site, env, engine, theme, width):  # noqa: F811
    fantasy_board(env)
    p = site("/#/board?sport=nba", engine, theme, width)
    p.wait_for_selector(ROW)
    board(p, "Where can I find fantasy points?")
    p.locator("[data-hub=genie-option]", has_text="Fantasy").first.click()
    p.wait_for_selector(".h-gq-undo")
    card(p)
    p.locator("#hub-ask .h-ask-sugg button", has_text="Fantasy scoring").click()
    p.wait_for_selector(".h-talk-a")
    rules = p.locator(OUTPUT).inner_text()
    assert "PrizePicks Fantasy Score" in rules and "1.5 per assist" in rules, (rules, p.sent, p.errors)
    shot(p, "fantasy-rules")
    component, result = speak(p, "And turnovers?")
    assert "subtracts 1 point per turnover" in component and "rebound" not in component
    shot(p, "fantasy-component")
    answer, result = speak(p, "Show me his fantasy projection")
    assert result["topics"] == ["projection"] and "projected" in answer, answer
    logs, result = speak(p, "How often did he clear in the last five?")
    assert "PrizePicks Fantasy Score" in logs and "of 5" in logs, logs
    shot(p, "fantasy-evidence")
    risk, result = speak(p, "What makes that risky?")
    assert result["topics"] == ["pick"] and "5 results" in risk, risk
    shot(p, "fantasy-risk")
    used = result["quota"]["questions_used"]
    gaps, result = speak(p, "What’s missing?")
    assert "fantasy score" in gaps.lower() and result["quota"]["questions_used"] == used
    shot(p, "fantasy-gaps")
    move, result = speak(p, "Why did this line move?")
    assert "previous number" in move and not result["matched"] and "opened" not in move
    books, result = speak(p, "Who has the best alternative line?")
    assert "main line" in books and "fantasy" in books.lower()
    assert not result["matched"] and result["quota"]["questions_used"] == used
    assert not p.google.requests and not p.errors
