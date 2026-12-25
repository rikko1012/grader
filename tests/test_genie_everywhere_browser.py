"""genieall, all three places together: the requests of the owner's brief on the board, in Auto-build and on the current slip, against the real
server, in Chromium dark and WebKit light at 402, 440 and 1280 wide. Google is switched on (a local stand-in) and the member has not answered its
question yet: none of these requests may ask it or reach Google. Fixture boards only. GENIE_SHOTS=<folder> keeps pictures."""
import json
import os
import re
import shutil
import subprocess
from datetime import timedelta
from pathlib import Path

import pytest

import distinct_api
import genie_ai
import whop_auth
import workspace_api
import workspace_genie as genie
from tests.genie_stub import Stub, wait_free
from tests.test_app_feel_1222_browser import APP
from tests.test_distinct_1220_browser import BANNED
from tests.test_every_track_1223_browser import env, find  # noqa: F401
from tests.test_launch_board_browser import CONTRAST, FLAGS, ROW
from tests.test_launch_feel_browser import engines  # noqa: F401
from tests.test_slip_expansion_1126_browser import expansion  # noqa: F401
from tests.test_upgrade_browser import OWNER, no_h_scroll
from tests.test_upgrade_browser import env as page_env  # noqa: F401
from tests.workspace_other_fixture import event, forecast, market, nba_board, quote, soon

ROOT = Path(__file__).resolve().parents[1]
SHOTS = os.environ.get("GENIE_SHOTS")
VIEWS = pytest.mark.parametrize("engine,theme,w", [(e, t, w) for e, t in (("chromium", "dark"), ("webkit", "light")) for w in (402, 440, 1280)])
GAMES = (("LAL", "NYK"), ("BOS", "MIA"), ("DEN", "PHX"), ("GSW", "DAL"), ("CHI", "MIL"), ("OKC", "HOU"))


def slate(lakers=True):
    """An NBA slate of real team codes: points and threes for two players a team, the Knicks game first (within the hour)"""
    doc, view = nba_board()
    doc.update(stats={"points": "Points", "threes": "3-PT Made"}, events={}, injuries={}, markets=[], fc={})
    view["rows"] = {}
    n = 0
    for g, (home, away) in enumerate(GAMES):
        if not lakers and g == 0:
            home = "CLE"
        eid = f"nba:espn:g{g}"
        doc["events"][eid] = event(home, away, soon(0.7) if g == 0 else soon(3) + timedelta(minutes=30 * g))
        for team in (home, away):
            for k in range(2):
                n += 1
                pid = f"nba:player:espn:{900 + n}"
                for stat, line in (("points", 20.5), ("threes", 2.5)):
                    po = round((0.27 if (n + (stat == "threes")) % 2 else 0.66) + 0.004 * n, 4)
                    ids = [f"fc-{n:08x}{(stat == 'threes') * 2 + j:08x}" for j in (0, 1)]
                    for f in ids:
                        doc["fc"][f] = forecast(po, round(1 - po, 4), line + (3 if po > .5 else -3) * (.2 if stat == "threes" else 1), line=line, iv=[line - 2, line + 2])
                    x = {"v": "cf-2", "ln": "over" if po > .5 else "under", "pl": max(po, round(1 - po, 4)), "gr": "A" if max(po, 1 - po) > .7 else "B", "e": 3.1, "g": 3.1, "c": 3, "cw": [], "s": 3.0}
                    m = market("nba", eid, pid, f"{team.title()} Player{'AB'[k]}", "G", team, f"nba:team:espn:{team}", stat,
                               [quote("prizepicks", f"pp:{n}{stat}", line, ids[0], x=x), quote("underdog", f"ud:{n}{stat}", line, ids[1], mult=[1.0, 1.0], x=x)])
                    doc["markets"].append(m)
                    view["rows"][m["k"]] = {"lines": {str(line): [7, 3, 0, 10, 4, 1, 0, 5] if po > .5 else [3, 7, 0, 10, 1, 4, 0, 5]}, "played": 12, "seasons10": [2027], "sd10": 3.0}
    return doc, view


@pytest.fixture
def site(engines, env, expansion, monkeypatch):  # noqa: F811
    """site(path, engine, theme, w) -> a member's page; p.sent = every POST to our API, p.built = every build"""
    google = Stub().install(monkeypatch)
    for flag in (*FLAGS, "SCOUT_GENIE"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setattr(workspace_api, "GEN_PER_MIN", 10000)
    env.sports.boards["nba"] = slate()
    genie.reset()
    distinct_api.reset()
    made = []

    def open_(path, engine="chromium", theme="dark", w=402):
        phone = w < 900
        c = engines(engine).new_context(viewport={"width": w, "height": 778 if w == 402 else 900}, color_scheme=theme, device_scale_factor=2 if phone else 1,
                                        **({"has_touch": True, "is_mobile": True, "user_agent": APP} if phone else {}))
        c.route("https://**/*", lambda r: r.abort())
        c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
        c.add_init_script(f"try {{ localStorage.setItem('scout-tour-v1', 'seen'); localStorage.setItem('scout-theme', '{theme}'); }} catch (e) {{}}")
        p = c.new_page()
        p.set_default_timeout(25000)
        p.errors, p.sent, p.built, p.google, p.name = [], [], [], google, f"{w}-{theme}"
        p.on("pageerror", lambda e: p.errors.append(str(e)) if "ResizeObserver" not in str(e) else None)

        def sent(r):
            if "/api/upgrade/" not in r.url:
                return
            what = r.url.split("/api/upgrade/")[1]
            if what.startswith("generate"):
                p.built.append(what)
            elif r.method == "POST" and what.startswith("genie"):
                p.sent.append((what, json.loads(r.post_data or "null")))
        p.on("request", sent)
        made.append((c, p))
        p.goto(env.url + path)
        p.wait_for_function("!!window.ScoutV3 && !!window.GraderGenie")
        return p
    yield open_
    errors, asked = [e for _, p in made for e in p.errors], list(google.requests)
    for c, _ in made:
        c.close()
    google.close()
    wait_free()
    genie_ai.reset()
    genie.reset()
    distinct_api.reset()
    assert not errors and not asked, (errors, asked)


def shot(p, name):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(350)
        p.screenshot(path=str(Path(SHOTS) / f"{name}-{p.name}.png"))


def fits(p, box):
    """Every word in the box can be read and, on a phone, tapped"""
    no_h_scroll(p)
    assert not p.locator(".h-gem:visible").count(), "Google's question came up"
    small = p.evaluate("""s => [...document.querySelectorAll(s + ' :is(input,button,p,small)')].filter(e => e.getClientRects().length).map(e => [e.innerText || e.tagName, e.matches('input,button') ? e.getBoundingClientRect().height : 99,
      parseFloat(getComputedStyle(e).fontSize)]).filter(x => x[1] < (innerWidth < 900 ? 59 : 40) || x[2] < 15)""", box)
    assert not small, small
    said = p.locator(box).inner_text()
    assert min(p.evaluate(CONTRAST, f"{box} :is(input,button,p,small)")) >= 4.5 and not BANNED.search(said) and "safest" not in said.lower(), said
    return said


def lines(p):
    """[sport, team, opponent, stat, side, app, letter, chance, hours to the start] of the lines on screen, from the board's own answers"""
    return p.evaluate("""async () => { const all = {};
      for (const s of ['nba', 'tennis', 'cs2', 'nfl', 'lol', 'soccer']) for (const r of (await (await fetch('/api/upgrade/board?sport=' + s)).json()).records || []) all[[r.sport, r.offer.platform, r.offer.offer_id].join('|')] = r;
      return [...document.querySelectorAll('#hub-rows>tr[data-record]')].map(t => all[t.dataset.record]).map(r => [r.sport, r.player.team, r.player.opponent, r.market.stat, r.scout.side, r.offer.platform, r.scout.grade, r.scout.p_side, (Date.parse(r.event.start_utc) - Date.now()) / 36e5]); }""")


BOARD = "#hub-genie"


def ask(p, text):
    n = len(p.sent)
    find(p, text)
    p.locator("#hub-q").press("Enter")
    p.wait_for_function("() => { const e = document.querySelector('#hub-genie'); return e && !e.hidden && !/Reading/.test(e.innerText) && !e.querySelector('.h-gq-ask'); }")
    assert len(p.sent) == n + 1, p.sent[n:]                                    # read once, by our own rules
    return fits(p, BOARD)


@VIEWS
def test_the_boards_requests(site, engine, theme, w):
    p = site("/#/board?sport=nba", engine, theme, w)
    p.wait_for_selector(ROW, timeout=30000)
    assert "Tennis · Under · highest chance first" in ask(p, "best tennis unders")
    got = lines(p)
    assert got and {(r[0], r[4]) for r in got} == {("tennis", "under")}, got
    shot(p, "board-tennis")
    said = ask(p, "nba points overs B or better")
    got = lines(p)
    assert "NBA · points · Over · B or better" in said and got and {(r[0], r[3], r[4]) for r in got} == {("nba", "points", "over")} and {r[6][0] for r in got} <= {"A", "B"}, (said, got)
    said = ask(p, "knicks threes on prizepicks")
    got = lines(p)
    assert "New York Knicks" in said and "PrizePicks" in said and got and {(r[1], r[3], r[5]) for r in got} == {("NYK", "threes", "prizepicks")}, (said, got)
    shot(p, "board-knicks")
    said = ask(p, "what starts in the next hour")
    got = lines(p)
    assert "within the hour" in said and got and all(0 < r[8] <= 1 for r in got), (said, got)
    assert "every day on the board" in ask(p, "best nba overs tonight")       # no control picks a day: said, not passed over
    said = ask(p, "warriors overs")
    assert "Golden State Warriors" in said, said
    said = ask(p, "raptors overs")                                            # a team we know, without a line: no question, no guess
    assert "No Toronto Raptors lines on the board right now." in said, said
    assert p.locator("#hub-q").is_visible() and p.locator("#hub-q").input_value() == "raptors overs"      # the words stay, to be corrected
    assert len({r[1] for r in lines(p)}) > 2                                  # and the Warriors' lines do not stand under it
    shot(p, "board-none")
    p.locator(".h-gq-b").first.click()
    p.wait_for_selector(".h-gq-undo")
    p.locator(".h-gq-undo").click()
    p.wait_for_function("document.querySelector('#hub-genie').hidden")
    find(p, "Nyk PlayerA")                                                    # a plain name is a search, as before
    p.wait_for_function("() => { const r = [...document.querySelectorAll('#hub-rows>tr[data-record]')]; return r.length && r.every(x => /Nyk PlayerA/i.test(x.innerText)); }")
    assert p.locator(BOARD).is_hidden()


def tell(p, words):
    n = len(p.sent)
    p.locator("#gb-q").fill(words)
    p.locator("#gb-go").click()
    p.wait_for_function("document.querySelector('#gb-out p')")
    p.wait_for_function("!document.querySelector('#gb-go').hasAttribute('aria-disabled') && document.querySelector('#gb-out p')", timeout=40000)
    assert len(p.sent) == n + 1, p.sent[n:]
    return fits(p, "#gb-ask")


def slips(p):
    """the drawn batch: [[sport, team, side, chance] of each leg] of each slip"""
    return p.evaluate("() => fetch('/api/upgrade/state').then(r => r.json()).then(d => d.studio.slips.map(s => s.legs.map(l => [l.sport, l.team, l.side, l.player])))")


@VIEWS
def test_auto_builds_requests(site, engine, theme, w):
    p = site("/#/slips?tab=build", engine, theme, w)
    p.wait_for_selector("#gb-ask")
    val = lambda k: p.locator(f"#hub-generation-{k}").input_value()  # noqa: E731
    fits(p, "#gb-ask")
    shot(p, "build")
    said = tell(p, "build me a 4-pick NBA slip on Underdog, no Lakers")
    got = slips(p)
    assert (val("count"), val("book")) == ("4", "underdog") and "Left out: Los Angeles Lakers." in said, said
    assert got and all(len(s) == 4 for s in got) and {x[0] for s in got for x in s} == {"nba"} and "LAL" not in {x[1] for s in got for x in s}, (said, got)
    if w < 900:
        shot(p, "build-batch")                                                # a phone goes to the new slips by itself
    p.evaluate("document.querySelector('#gb-ask').scrollIntoView({block: 'start'})")
    shot(p, "build-lakers")
    p.locator("[data-gb-see]").click()
    assert p.locator("#hub-generated .h-generated-card").first.evaluate("e => { const r = e.getBoundingClientRect(); return r.top >= 0 && r.top < innerHeight; }")
    said = tell(p, "3 leg flex, tennis and nba, unders only")
    got = slips(p)
    assert (val("count"), val("type"), val("mix"), val("side")) == ("3", "flex", "mixed", "under") and "PrizePicks" in said, said
    assert got and all(len(s) == 3 and {x[0] for x in s} == {"nba", "tennis"} for s in got) and {x[2] for s in got for x in s} == {"under"}, (said, got)
    said = tell(p, "safest 2 pick")
    assert val("count") == "2" and "Highest chance first" in said and all(len(s) == 2 for s in slips(p)), said
    n = len(p.built)
    for words, why in (("2 pick flex nba", "Flex needs at least 3 picks."), ("nba and tennis slip on underdog", "Underdog does not publish mixed-sport entries."), ("4-pick nba slip with the raptors", "No Toronto Raptors lines on the board right now")):
        said = tell(p, words)
        assert why in said and len(p.built) == n, said
    shot(p, "build-refused")
    assert p.evaluate("window.GraderDistinct.legs().length") == 0              # nothing on the member's own slip


SLIP = "#dx-slip-studio"


@VIEWS
def test_the_slips_questions(site, engine, theme, w):
    p = site("/#/slips?tab=build", engine, theme, w)
    p.wait_for_selector("#gb-ask")
    tell(p, "3-pick nba slip on prizepicks")
    p.locator("#hub-generated [data-hub=use-generated]").first.click()        # the member's own tap puts it on the slip
    p.wait_for_function("window.GraderDistinct.legs().length === 3")
    p.wait_for_selector(f"{SLIP}:not([hidden]) [data-dx=explain]")
    p.locator(f"{SLIP} [data-dx=explain]").click()
    p.wait_for_selector(f"{SLIP} .dx-ask input")
    for words, want in (("which pick is weakest", r"Lowest-chance leg here.*\d\d\.\d%"), ("are any in the same game", r"(?i)same (match|game)|different")):
        p.locator(f"{SLIP} .dx-ask input").fill(words)
        p.locator(f"{SLIP} .dx-ask [type=submit]").click()
        p.wait_for_function(f"!/Checking/.test(document.querySelector('{SLIP} .dx-ask').innerText) && document.querySelector('{SLIP} .dx-genie-a')")
        said = p.locator(f"{SLIP} .dx-genie-a").inner_text()
        assert re.search(want, said, re.S), said
        fits(p, f"{SLIP} .dx-ask")
        p.locator(f"{SLIP} .dx-ask").scroll_into_view_if_needed()
        shot(p, "slip-" + words.split()[-1])


def test_a_team_word_of_another_league_is_not_guessed_and_a_day_is_said(site, monkeypatch):
    monkeypatch.setattr(genie_ai, "active", lambda: False)                   # Google off: our own rules alone
    p = site("/#/slips?tab=build")
    p.wait_for_selector("#gb-ask")
    p.locator("#gb-q").fill("2-pick cs2 slip on underdog, no falcons")
    p.locator("#gb-go").click()
    p.wait_for_function("document.querySelector('#gb-out [data-gb-rest]')")
    said = p.locator("#gb-out").inner_text()
    assert "falcons" in said and "Atlanta" not in said and not p.built, said
    said = tell(p, "2-pick nba slip tonight, no knicks")                      # and the batch with those words is saved
    got = slips(p)
    assert "every day on the board" in said and got and "NYK" not in {x[1] for s in got for x in s}, (said, got)


def test_the_lakers_do_not_play_today(site, env):  # noqa: F811
    env.sports.boards["nba"] = slate(lakers=False)
    p = site("/#/slips?tab=build")
    p.wait_for_selector("#gb-ask")
    said = tell(p, "build me a 4-pick NBA slip on Underdog, no Lakers")
    assert "No Los Angeles Lakers lines on the board right now, so nothing had to be left out." in said and slips(p) and all(len(s) == 4 for s in slips(p)), said
    shot(p, "build-no-lakers-today")


def test_the_forms_own_generate_keeps_to_the_words_that_stand_above_it(site):
    p = site("/#/slips?tab=build")
    p.wait_for_selector("#gb-ask")
    tell(p, "build me a 4-pick NBA slip on Underdog, no Lakers")
    assert "LAL" not in {x[1] for s in slips(p) for x in s}

    def generate():
        n = len(p.built)
        p.locator("#hub-generate").click()
        p.wait_for_function("!document.querySelector('#hub-generate').disabled")
        p.wait_for_timeout(300)
        return p.built[n:], slips(p), p.locator("#hub-generation-status").inner_text()
    p.evaluate("() => { const e = document.querySelector('#hub-generation-book'); e.value = 'prizepicks'; e.dispatchEvent(new Event('change', {bubbles: true})); }")
    said = fits(p, "#gb-ask")                                                 # a setting changed by hand never stands under the old line
    assert "Without Los Angeles Lakers: Generate slips still keeps to that." in said and "4 picks" not in said, said
    p.evaluate("document.querySelector('#gb-ask').scrollIntoView({block: 'start'})")
    shot(p, "build-changed-by-hand")
    how, got, status = generate()
    assert how and all(x.startswith("generate-view") for x in how) and got and "LAL" not in {x[1] for s in got for x in s} and "Left out: Los Angeles Lakers." in status, (how, status)
    assert p.locator("#hub-generation-book").input_value() == "prizepicks"
    p.locator("#gb-q").fill("")                                               # the words are gone, and so is what they held
    how, got, status = generate()
    assert how and not any(x.startswith("generate-view") for x in how) and "Left out" not in status, (how, status)
    tell(p, "4-pick NBA slip on Underdog, no Lakers")
    n = len(p.built)
    p.evaluate("document.querySelector('[data-hub=build-mode][data-id=corr]').click()")      # One tap to build goes its own way, and says so
    p.wait_for_function("/not part of this build: without Los Angeles Lakers/.test(document.querySelector('#gb-out').innerText)")
    p.wait_for_function("!document.querySelector('#hub-generate').disabled")
    assert len(p.built) > n and not p.evaluate("window.GraderGenie.held()")


def test_undo_brings_the_members_own_refine_choice_back(site):
    p = site("/#/board?sport=nba", "chromium", "light", 1280)
    p.wait_for_selector(ROW, timeout=30000)
    p.wait_for_function("document.querySelector('.rx-actions button')")
    p.evaluate("[...document.querySelectorAll('.rx-actions button')].find(e => /refine|filter/i.test(e.innerText + e.getAttribute('aria-label'))).click()")
    p.wait_for_selector("[data-rx=apply]")
    p.evaluate("[...document.querySelectorAll('dialog input[type=checkbox]')].filter(x => /BOS/i.test(x.value + x.parentNode.textContent)).pop().click()")
    p.locator("[data-rx=apply]").click()
    p.wait_for_function("document.querySelector('.rx-clear')")
    before = p.locator("#hub-count").inner_text()
    ask(p, "nba overs")
    assert not p.locator(".rx-clear").count() and p.locator("#hub-count").inner_text() != before
    p.locator(".h-gq-undo").click()
    p.wait_for_function("t => document.querySelector('.rx-clear') && document.querySelector('#hub-count').innerText === t", arg=before)
    assert p.evaluate("document.activeElement.id") == "hub-q"


def test_the_keyboard_goes_on_where_the_question_stood(site, monkeypatch):
    p = site("/#/board?sport=nba", "chromium", "light", 1280)
    p.wait_for_selector(ROW, timeout=30000)
    find(p, "knickz overs")
    p.locator("#hub-q").press("Enter")
    p.wait_for_selector("#hub-genie .h-gem")
    p.keyboard.press("Escape")
    p.wait_for_function("/Not on the board/.test(document.querySelector('#hub-genie').innerText)")
    assert p.evaluate("document.activeElement.id") == "hub-genie"
    p.evaluate("location.hash = '#/slips?tab=build'")
    p.wait_for_selector("#gb-ask")
    p.locator("#gb-q").fill("3 pick nba no lakrs")
    p.locator("#gb-q").press("Enter")
    p.wait_for_function("document.querySelector('#gb-out [data-gb-rest]')")
    said = fits(p, "#gb-ask")
    assert "Check the spelling" in said and not p.built, said
    shot(p, "build-typo")


# ---------------------------------------------------------------------------------------------------------------- a stat word is that market only

MARKETS = [("points", "Points"), ("points", "Points (Combo)"), ("pra", "Pts+Rebs+Asts"), ("pr", "Pts+Rebs"), ("threes", "3-PT Made"), ("blocks", "Blocked Shots"), ("stocks", "Blks+Stls"), ("double_double", "Double Double"),
           ("triple_double", "Triple Double"), ("fantasy_score", "Fantasy Score"), ("power_play_points", "Power Play Points"), ("kicking_points", "Kicking Points"), ("breakpoints_won", "Break Points Won"), ("goals", "Goals"),
           ("shots_on_goal", "Shots On Goal"), ("shots", "Shots"), ("shots_on_target", "Shots On Target"), ("field_goals", "FG Made"), ("pass_yds", "Pass Yards"), ("rush_yds", "Rush Yards"), ("rec_yds", "Receiving Yards"),
           ("rush_rec_yds", "Rush+Rec Yards"), ("rec", "Receptions"), ("rush_rec_td", "Anytime TD"), ("first_td_scorer", "First TD Scorer"), ("pass_int", "INT"), ("sacks", "Sacks"), ("hits", "Hits"), ("hits_allowed", "Hits Allowed"),
           ("runs", "Runs"), ("home_runs", "Home Runs"), ("total_bases", "Total Bases"), ("stolen_bases", "Stolen Bases"), ("double_faults", "Double Faults"), ("aces", "Aces"), ("kills", "MAPS 1-2 Kills"), ("kills", "Kills on Maps 1+2+3"),
           ("kills_assists", "Kills+Assists"), ("hs", "Headshots")]
FITS = {"points": ["Points", "Points (Combo)"], "pts+rebs": ["Pts+Rebs"], "pts+rebs+asts": ["Pts+Rebs+Asts"], "threes": ["3-PT Made"], "blocks": ["Blocked Shots"], "double double": ["Double Double"], "fantasy": ["Fantasy Score"],
        "goals": ["Goals"], "shots": ["Shots On Goal", "Shots"], "field goals": ["FG Made"], "yards": ["Pass Yards", "Rush Yards", "Receiving Yards", "Rush+Rec Yards"], "rushing yards": ["Rush Yards"],
        "rush+receiving yards": ["Rush+Rec Yards"], "receptions": ["Receptions"], "touchdowns": ["Anytime TD"], "int": ["INT"], "sacks": ["Sacks"], "hits": ["Hits"], "runs": ["Runs"], "home runs": ["Home Runs"], "total bases": ["Total Bases"],
        "double faults": ["Double Faults"], "aces": ["Aces"], "kills": ["MAPS 1-2 Kills", "Kills on Maps 1+2+3"], "headshots": ["Headshots"], "break points won": ["Break Points Won"]}


@pytest.mark.skipif(not shutil.which("node"), reason="node")
def test_a_stat_word_is_that_market_and_no_other():
    hub = (ROOT / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    js = "const fold=s=>String(s).toLowerCase();\n" + hub[hub.index("  const STAT_WORD={"):hub.index("  const statTest=stats=>")]
    js += f"const M={json.dumps(MARKETS)},out={{}};for(const w of {json.dumps(list(FITS))})out[w]=M.filter(([k,l])=>statFits({{sport:'x',market:{{stat:k,stat_label:l}}}},w)).map(x=>x[1]);console.log(JSON.stringify(out));"
    got = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, encoding="utf-8", check=True).stdout)
    assert got == FITS
