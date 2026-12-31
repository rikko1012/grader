"""Small faults of the Genie (2026-12-25), on the member's own pages in the app: what a unit is, the stat names the boards print, a start in the
member's own time zone, how many games are saved, lines as offered, and one slip when one slip is asked for. GENIE_SHOTS=<folder> keeps pictures."""
import os
import re
from pathlib import Path

import pytest

import whop_auth
import workspace_genie as genie
from tests.test_every_track_1223_browser import env  # noqa: F401
from tests.test_genie_everywhere_browser import engines, expansion, page_env, site, slips  # noqa: F401
from tests.test_genie_everywhere_browser import tell as told
from tests.test_launch_board_browser import ROW
from tests.test_app_feel_1222_browser import APP
from tests.test_upgrade_browser import OWNER
from tests.workspace_other_fixture import games, quote

SHOTS = os.environ.get("GENIE_SHOTS")
OUT = "#hub-ask-out"


def shot(p, name):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(500)
        p.screenshot(path=str(Path(SHOTS) / f"{name}.png"))


def tell(p, words):
    """the line of what was understood"""
    told(p, words)
    return p.locator("#gb-out .gb-line").inner_text()


def card(p, stat="3-pointers made"):
    p.wait_for_selector(ROW)
    p.locator(ROW, has_text=stat).first.locator(".h-player").click()
    p.wait_for_selector("#hub-detail [data-hub=card-tab][data-id=ask]", state="attached")
    p.evaluate("document.querySelector('#hub-detail [data-hub=card-tab][data-id=ask]').click()")
    p.wait_for_selector("#hub-ask")
    p.wait_for_function("document.querySelector('#hub-card').getBoundingClientRect().left <= 0 && !document.getAnimations().some(a => a.playState === 'running' && a.effect?.target?.contains?.(document.querySelector('#hub-ask')))")


def ask(p, words, name):
    """the answer under the question; a panel of permission is no answer"""
    p.locator("#hub-ask-q").fill(words)
    p.locator("#hub-ask-q").press("Enter")
    p.wait_for_function(f"document.querySelector('#hub-ask-perm') || (e => e && e.innerText.trim() && !/Checking/.test(e.innerText))(document.querySelector('{OUT}'))")
    p.evaluate("document.querySelector('#hub-ask').scrollIntoView({block: 'start'})")
    shot(p, name)
    assert not p.locator("#hub-ask-perm").count(), f"{words}: the question of permission came up"
    return p.locator(OUT).inner_text()


@pytest.fixture
def with_games(site, env):  # noqa: F811
    """Seed the card itself. The dialog selects results and other lines outside genie.answer."""

    def on(n, line=None):
        values = ([4, 1, 5, 3, 2, 6, 3, 1, 4, 2, 3, 5] * 2)[:n]
        board, view = env.sports.boards["nba"]
        for m in board["markets"]:
            if m["st"] != "threes":
                continue
            env.sports.history[m["pid"]] = dict(games("threes", values), player_id=m["pid"])
            own = m["q"][0]["l"] if line is None else line
            view["rows"][m["k"]].update(played=n, lines={str(own): [6, 4, 0, 10, 3, 2, 0, 5]})
            if line is not None:
                for q in m["q"]:
                    q["l"] = line
                    board["fc"][q["f"]]["ln"] = line
                m["q"].append(quote("betrivers", f"br:{m['pid']}", 2.25, decimal=[1.91, 1.91]))
    return on


def test_what_a_unit_is(site):  # noqa: F811
    p = site("/#/board?sport=nba")
    card(p)
    said = ask(p, "what is a unit", "unit")
    assert "A unit is a fixed share of the money someone has set aside" in said, said
    assert "%" not in said and "Grader\u2019s pick" not in said and "Chance" not in said, said
    assert "Stake" in ask(p, "how many units", "how-many-units")               # this pick's own stake, as before


def test_the_name_the_board_prints_is_known(site):  # noqa: F811
    p = site("/#/board?sport=nba")
    card(p)
    for name in ("3-pointers made", "3-PT Made"):                             # as the board prints it, and as the apps do
        said = ask(p, "what is the projection for " + name, "stat-name")
        assert re.search(r"\d", said) and "projected" in said, said


@pytest.fixture
def member(engines, env, monkeypatch):  # noqa: F811
    """member(zone, off) -> an NBA card with the launch parts named in `off` switched off, on a phone in that time zone"""
    from tests.test_genie_everywhere_browser import slate
    from tests.test_launch_board_browser import FLAGS
    made = []

    def open_(zone="America/Chicago", off=""):
        for flag in (*FLAGS, "SCOUT_GENIE"):
            monkeypatch.setenv(flag, "1")
        monkeypatch.setenv("SCOUT_LAUNCH_OFF", off)
        env.sports.boards["nba"] = slate()
        genie.reset()
        c = engines("chromium").new_context(viewport={"width": 402, "height": 778}, device_scale_factor=2, has_touch=True, is_mobile=True, user_agent=APP, timezone_id=zone, locale="en-US", color_scheme="dark")
        made.append(c)
        c.route("https://**/*", lambda r: r.abort())
        c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
        c.add_init_script("try { localStorage.setItem('scout-tour-v1', 'seen'); localStorage.setItem('scout-theme', 'dark'); } catch (e) {}")
        p = c.new_page()
        p.set_default_timeout(25000)
        p.goto(env.url + "/#/board?sport=nba")
        card(p)
        return p
    yield open_
    for c in made:
        c.close()
    genie.reset()


@pytest.mark.parametrize("zone,off", [("America/Chicago", "ask"), ("Asia/Tokyo", "ask"), ("America/Chicago", "")])
def test_a_start_is_in_the_members_own_time(member, zone, off):
    p = member(zone, off)
    said = ask(p, "when does it start", f"start-{zone.split('/')[1].lower()}{'' if off else '-card'}")
    start = p.evaluate("""async () => { const at = document.querySelector('#hub-ask-out').innerText, all = (await (await fetch('/api/upgrade/board?sport=nba')).json()).records;
      return all.filter(r => at.includes(r.event.label)).map(r => new Date(r.event.start_utc).toLocaleString([], {weekday: 'short', hour: 'numeric', minute: '2-digit'})); }""")
    assert start and start[0] in said and "UTC" not in said and not re.search(r"\d{4}-\d\d", said), (said, start)


def test_the_sentence_says_a_grade_and_nothing_more(member):
    said = ask(member(off="ask"), "what is the grade", "grade")
    assert "A Over" in said and "research" not in said.lower(), said


def test_past_fifteen_with_twelve_saved_says_twelve(site, with_games):  # noqa: F811
    with_games(12)
    p = site("/#/board?sport=nba")
    card(p)
    said = ask(p, "how often did it clear in the past 15 games", "past-15")
    assert "Over 2.5 3-PT Made in 8 of 12 recent results." in said and "Only 12 results are saved on this card." in said, said


def test_past_thirty_with_the_latest_twenty_says_latest(site, with_games):  # noqa: F811
    with_games(24)  # the card sends only the latest 20 of the 24 matching games
    p = site("/#/board?sport=nba")
    card(p)
    said = ask(p, "how often did it clear in the last 30 games", "last-30")
    assert "Over 2.5 3-PT Made in 13 of 20 recent results." in said, said
    assert "Only the latest 20 results are counted in this answer." in said and "saved" not in said, said


def test_a_quarter_line_is_printed_as_offered(site, with_games):  # noqa: F811
    with_games(12, 2.75)
    p = site("/#/board?sport=nba")
    card(p)
    said = ask(p, "is there a better line elsewhere", "quarter-line")
    assert "For Over, 2.25 on BetRivers is easier to clear than 2.75 on " in said, said
    assert not re.search(r"\b2\.[2378](?!\d)", said), said


def test_a_slip_is_one_slip_and_undo_brings_the_number_back(site):  # noqa: F811
    p = site("/#/slips?tab=build")
    p.wait_for_selector("#gb-ask")
    number = lambda: p.locator("#hub-generation-slips").input_value()  # noqa: E731
    up = "document.querySelector('#gb-ask').scrollIntoView({block: 'start'})"
    assert number() == "8"
    said = tell(p, "build me a 4-pick NBA slip")
    p.evaluate(up)
    shot(p, "one-slip")
    assert number() == "1" and len(slips(p)) == 1 and said.startswith("1 slip \u00b7 4 picks \u00b7 NBA"), said
    p.locator("#gb-out [data-gb-undo]").focus()
    p.keyboard.press("Enter")
    p.wait_for_function("document.querySelector('#gb-out [role=status]').innerText.trim() === 'Back to 8 slips.'")            # heard, not only seen in the bar below
    assert p.evaluate("document.activeElement.id") == "gb-out"
    assert number() == "8" and p.locator("#gb-out .gb-chip").count() >= 3 and not p.locator("#gb-out [data-gb-undo]").count()
    assert len(slips(p)) == 1                                                 # what was built stays
    p.evaluate(up)
    shot(p, "one-slip-undone")
    said = tell(p, "2-pick nba slips")                                        # no number: the form's
    assert number() == "8" and said.startswith("8 slips \u00b7 2 picks"), said
    assert not p.locator("#gb-out [data-gb-undo]").count()
    said = tell(p, "3 nba slips of 2 picks")
    assert number() == "3" and said.startswith("3 slips \u00b7 2 picks") and p.locator("#gb-out [data-gb-undo]").count() == 1, said
    said = tell(p, "nba slips of 2 picks")                                    # and not the number of the request before it
    assert number() == "8" and said.startswith("8 slips"), said
    tell(p, "one 2-pick nba slip")
    p.evaluate("() => { const e = document.querySelector('#hub-generation-slips'); e.value = '4'; e.dispatchEvent(new Event('change', {bubbles: true})); }")
    assert not p.locator("#gb-out [data-gb-undo]").count()                    # the member's own choice now
    tell(p, "one 2-pick nba slip")
    p.locator("#gb-out [data-gb-undo]").click()
    p.wait_for_function("document.querySelector('#gb-out [role=status]').innerText.includes('Back to 4 slips.')")
    p.evaluate("() => { const e = document.querySelector('#hub-generation-slips'); e.value = '5'; e.dispatchEvent(new Event('change', {bubbles: true})); }")
    assert "Back to" not in p.locator("#gb-out").inner_text() and p.locator("#gb-out .gb-chip").count() >= 3                   # that line was about the change before
    p.evaluate("() => { const e = document.querySelector('#hub-generation-slips'); e.value = '4'; e.dispatchEvent(new Event('change', {bubbles: true})); }")
    said = tell(p, "2-pick nba slips")
    assert number() == "4" and said.startswith("4 slips"), said


FAILS = {"html": dict(status=503, content_type="text/html", body="<!doctype html><h1>Service Unavailable</h1>"),
         "json": dict(status=503, content_type="application/json", body='{"error":"starting"}')}


@pytest.mark.parametrize("how", FAILS)
def test_a_refresh_that_failed_is_said_whatever_the_answer_is_made_of(site, how):  # noqa: F811
    """during a release the proxy answers 503 with a page of its own: the app took it for "nothing changed" and said nothing"""
    p = site("/#/board?sport=nba")
    p.wait_for_selector(ROW)
    p.wait_for_timeout(1500)
    n, asked, down = p.locator(ROW).count(), [], {"on": True}

    def answer(route):
        if not down["on"]:
            return route.fallback()
        asked.append(route.request.url)
        return route.fulfill(**FAILS[how])
    p.route("**/api/upgrade/board?*", answer)
    p.evaluate("document.querySelector('#u-hub .h-refresh').click()")
    p.wait_for_function("document.querySelector('#u-hub .h-refresh').getAttribute('aria-busy') !== 'true'")
    p.wait_for_timeout(1200)
    shot(p, f"failed-{how}")
    said = " ".join(p.locator("#hub-sources").inner_text().split())
    assert "NBA did not refresh. You see the last lines we have." in said and "Try again" in said, said
    assert n and p.locator(ROW).count() == n and not p.locator(".af-off:not([hidden])").count()      # one message; nobody is told "Offline"
    assert not (p.locator(".af-say").count() and p.locator(".af-say").inner_text())
    assert 1 <= len(asked) <= 2                                               # the page's own tries, none of the app's
    down["on"] = False
    p.locator("#hub-sources button").click()
    p.wait_for_function("!/did not refresh/.test(document.querySelector('#hub-sources').innerText)")
    assert p.locator(ROW).count() == n
