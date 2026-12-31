"""The member's own picks open in the app in every sport (Dec 31 2026). A row marked research_only is not a pick Grader may choose, but the
member may add it, and the server checks and links it. The page refused such a slip by that mark alone. What the page and the server hold
back for another reason stays closed, and it says which. Made-up players only; the boards are the server's own answers."""
import re
from datetime import datetime, timedelta, timezone

import pytest

import grade_every
import league_ready
import pplink
import server
import workspace_api
import workspace_listings as wl
from tests import test_every_track_1223 as T
from tests.test_every_track_1223_browser import env, find, key_of  # noqa: F401
from tests.test_every_track_sports_1223 import every  # noqa: F401
from tests.test_gen_board_letters_1224 import OWN
from tests.test_gen_sports_1223 import CLUBS, NAMES
from tests.test_slip_expansion_1126 import _fkey, adapter, exp  # noqa: F401
from tests.test_ui_v3_browser import v3_page
from tests.test_upgrade_browser import browser  # noqa: F401
from tests.test_upgrade_browser import env as page_env  # noqa: F401
from tests.test_workspace_all_sports import fresh
from tests.test_workspace_newsports_1211 import SW, ns, offer, publish  # noqa: F401
from tests.workspace_other_fixture import event, forecast, market, quote

DESK = {"width": 1440, "height": 900}
NEWER = {"nhl": ("points", .5, .7), "cfb": ("rec", 2.5, .7), "cbb": ("points", 12.5, .95)}
LEAGUE = {"nba": "assists", "nfl": "receptions"}
SPORTS = [*NEWER, *LEAGUE, "soccer", "tennis"]
APPS = ["prizepicks", "underdog"]
PLAYERS = {"soccer": ["Soccer Player 0", "Soccer Player 1"], "tennis": ["Tennis Player 0", "Tennis Player 1"]}


@pytest.fixture
def slate(ns, exp, every, monkeypatch):  # noqa: F811
    """slate(sport, app): that sport's board as the server builds it, every line on this app"""
    league_ready.reset()
    monkeypatch.setattr(server, "PP_OPEN_LINK", True)
    monkeypatch.setattr("league_ready._feeds_due", lambda srv: False)
    for k in ("SCOUT_DRAFT_TERMS", "SCOUT_GEN_ALL_SPORTS", "SCOUT_WORKSPACE_V2", "SCOUT_SELECTION_PRICE"):
        monkeypatch.setenv(k, "1")

    def build(sport, app):
        if sport in NEWER:
            stat, line, p = NEWER[sport]
            rows = [offer(sport, str(91001 + i), stat=stat, line=line, team=a, team_name=a.title(), opponent=b, teams=[a, b], match=f"{a} @ {b}",
                          player=NAMES[i], platform=app) for i, (a, b) in enumerate(CLUBS[:4])]
            publish(ns, monkeypatch, sport, rows, p_over=p, platform=app)
            monkeypatch.setenv(SW[sport], "1")
        elif sport in LEAGUE:
            league(ns, sport)
        elif app == "underdog":
            on_underdog(exp, sport)
        return ns
    yield build
    grade_every.reset()


def league(fx, sport):
    """NBA / NFL lines with the model's own letter shown and no pick of Grader behind it (ga-1)"""
    doc, view = fx.sports.boards[sport]
    markets, events, fcs, start = [], {}, {}, datetime.now(timezone.utc) + timedelta(hours=3)
    for i, (home, away) in enumerate(CLUBS[:4]):
        eid, a, b = f"{sport}:espn:40{i}", f"fc-dddddddd{2 * i:08x}", f"fc-dddddddd{2 * i + 1:08x}"
        events[eid] = event(home, away, start + timedelta(minutes=5 * i), sport)
        fcs[a] = forecast(.72, .28, 9.6, line=7.5, iv=[5.0, 14.0])
        fcs[b] = dict(fcs[a])
        x = dict(OWN, pl=.72, ga="ga-1")
        markets.append(market(sport, eid, f"{sport}:player:espn:{i + 10}", NAMES[i], "G" if sport == "nba" else "WR", home, f"{sport}:team:espn:{home}", LEAGUE[sport],
                              [quote("underdog", f"ud:g{i}", 7.5, a, mult=[1.0, 1.0], x=x), quote("prizepicks", f"pp:{71001 + i}", 7.5, b, x=x)]))
    doc.update(markets=markets, events=events, fc=fcs, built_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    view["rows"] = {}
    fx.src = {"books": []}
    fresh()
    workspace_api.reset()
    grade_every.reset()


def on_underdog(fx, sport):
    """the same soccer / tennis lines, sold by Underdog on both sides"""
    doc = fx.exp["docs"][sport]
    for o in doc["offers"]:
        f, research = doc["forecasts"].pop(_fkey(o)), doc["research"].pop(adapter._key(o))
        o.update(platform="underdog", variant="balanced", sides={s: {"multiplier": 1.0} for s in o["sides"]})
        f.update(platform="underdog")
        doc["forecasts"][_fkey(o)], doc["research"][adapter._key(o)] = f, research
    doc["sources"]["underdog"] = dict(doc["sources"]["prizepicks"])


OPEN = "#hub-studio-body [data-u=open-entry]"
DIALOG = "#u-book-open[open]"
SAID = "() => [...document.querySelectorAll('.u-toast')].map(t => t.textContent).join('|')"
MARK = "const handPicked = new WeakMap();"


@pytest.fixture
def page(browser, monkeypatch):  # noqa: F811
    """a member's page. page.checks = what each press of Open asked the server, and what it answered"""
    made = []

    def go(fx, sport):
        c, p = v3_page(browser, fx, monkeypatch, "slips", DESK, "dark")
        made.append((c, p))

        def expose(route):                                       # the draft itself, for a row that changes after it was added
            r = route.fetch()
            assert r.text().count(MARK) == 1
            route.fulfill(response=r, body=r.text().replace(MARK, MARK + "window.__draft={T,R,chosenLeg,draftOpenPlan,openChecked,draftInfo,slipTab};"))
        c.route("**/upgrade/upgrade.js*", expose)
        p.checks = []

        def keep(r):
            if r.url.endswith("/api/upgrade/recheck") and "automated" in r.request.post_data_json:
                p.checks.append((r.request.post_data_json, r.json()))
        p.on("response", keep)
        p.goto(fx.url + f"/#/board?sport={sport}")
        p.reload()
        p.wait_for_function("!!window.__draft && !!window.GraderDistinct", timeout=30000)
        return p
    yield go
    for c, p in made:
        seen = [e for e in p.errors if "due to access control checks" not in e]
        c.close()
        assert not seen, seen


def add(p, sport, app, who):
    """each player's line of this app, by the plus on the board"""
    p.wait_for_selector(f'#hub-rows tr[data-record^="{sport}|"]', timeout=30000)
    p.locator(f"#hub-platform [data-id={app}]").first.evaluate("e => e.click()")
    for i, name in enumerate(who):
        find(p, name)
        row = p.locator(f'#hub-rows tr[data-record^="{sport}|{app}|"]', has_text=name)
        row.first.wait_for(timeout=10000)
        p.wait_for_timeout(500)
        row.locator('[data-hub="add"]').first.click()
        p.wait_for_function("n => window.GraderDistinct.legs().length === n", arg=i + 1, timeout=10000)
    return p.evaluate("""() => __draft.T.legs.map(l => { const r = __draft.R.boards[l.sport].recs.get(l.book + '|' + l.row_id);
      return {id: l.id, row: l.row_id, side: l.side, line: l.line, own: !!l.hand && !l.gen, research: r.research_only, slip: r.slip_ok}; })""")


def slip(p):
    p.evaluate("location.hash = '/slips?tab=slip'")
    p.wait_for_selector(OPEN, timeout=25000)
    p.wait_for_timeout(600)


def again(p):
    """the page is closed and opened again: the slip comes from the account"""
    want = p.evaluate("__draft.T.legs.map(l => l.id)")
    for _ in range(100):
        got = p.evaluate("fetch('/api/upgrade/state').then(r => r.json()).then(s => ((s.slip || {}).legs || []).map(l => l.id))")
        if got == want:
            break
        p.wait_for_timeout(100)
    assert got == want
    p.reload()
    p.wait_for_function("n => window.__draft && __draft.T.legs.length === n", arg=len(want), timeout=30000)


def press(p):
    """Open -> (what it asked, what the server answered)"""
    n = len(p.checks)
    p.wait_for_selector(OPEN, timeout=25000)
    p.locator(OPEN).first.click()
    for _ in range(120):
        if len(p.checks) > n:
            return p.checks[n]
        p.wait_for_timeout(100)
    pytest.fail("Open asked the server nothing. It said: " + p.evaluate(SAID))


def opened(p, answer, app):
    """the dialog holds the links of the server's own answer and no other"""
    p.wait_for_selector(DIALOG, timeout=10000)
    links = p.locator(DIALOG + " a").evaluate_all("x => x.map(a => a.href)")
    here = answer["entries"][app]["open"]
    assert links == [here["url"], *[u for u in here.get("legs") or [] if u]]
    p.evaluate("document.querySelector('#u-book-open').close()")
    return links


@pytest.mark.parametrize("app", APPS)
@pytest.mark.parametrize("sport", SPORTS)
def test_own_picks_open_in_the_app_in_the_same_visit_and_after_a_reload(slate, page, sport, app):
    p = page(slate(sport, app), sport)
    legs = add(p, sport, app, PLAYERS.get(sport, NAMES[:2]))
    assert all(x["research"] is True and x["own"] for x in legs), legs
    assert [x["slip"] for x in legs] == [sport in PLAYERS] * 2, legs                  # soccer and tennis: Grader's own picks carry the mark too
    slip(p)
    for turn in ("same visit", "after a reload"):
        asked, answer = press(p)
        assert asked["automated"] is False and [x["id"] for x in asked["legs"]] == [x["id"] for x in legs], (turn, asked)
        assert all(x["ok"] for x in answer["legs"].values()), (turn, answer["legs"])
        links = opened(p, answer, app)
        if app == "prizepicks":
            first = 71001 if sport in LEAGUE else 9100 if sport in PLAYERS else 91001            # the app's own numbers of the two lines
            assert links == ["https://app.prizepicks.com/board?projections=" + ",".join(f"{first + i}-{x['side'][0]}-{x['line']:g}" for i, x in enumerate(legs))]
        else:
            assert links[0].rstrip("/") == pplink.UD_HOME.rstrip("/")
        if turn == "same visit":
            again(p)
            slip(p)


@pytest.mark.parametrize("sport", ["nhl", "cfb"])
def test_a_pick_grader_chose_never_takes_the_members_way(slate, page, sport):
    p = page(slate(sport, "prizepicks"), sport)
    legs = add(p, sport, "prizepicks", NAMES[:2])
    p.evaluate("__draft.T.legs[1].gen = {source: 'batch'}")
    slip(p)
    for turn in range(2):
        asked, answer = press(p)
        assert asked["automated"] == [legs[1]["id"]], turn
        assert answer["legs"][legs[0]["id"]]["ok"] and not answer["legs"][legs[1]["id"]]["ok"] and "open" not in answer["entries"]["prizepicks"]
        p.wait_for_function(f"/^Not opened: /.test(({SAID})().replace(/^[|]+/, ''))", timeout=5000)
        assert not p.locator(DIALOG).count()
        if not turn:
            p.evaluate("__draft.T.types = {prizepicks: 'flex'}")                      # any later edit saves the slip as it is
            p.evaluate("""async () => { const s = await (await fetch('/api/upgrade/state')).json();
              await fetch('/api/upgrade/state', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({rev: s.rev, slip: {legs: __draft.T.legs, types: {}}})}); }""")
            again(p)
            assert p.evaluate("!!__draft.T.legs[1].gen")
            slip(p)


def stopped(p, why):
    """Open ends on the page itself with these words: no question to the server, no link"""
    n = len(p.checks)
    p.evaluate("""async () => { document.querySelectorAll('.u-toast').forEach(t => t.textContent = '');
      const {T, openChecked, draftOpenPlan} = __draft, legs = T.legs; await openChecked({platform: legs[0].book, entry_type: 'power', legs}, undefined, draftOpenPlan({legs})).catch(() => {}); }""")
    assert why in p.evaluate(SAID), p.evaluate(SAID)
    p.wait_for_timeout(80)
    assert len(p.checks) == n and not p.locator(DIALOG).count()


def cs2_hold(r):
    import cs2_research_listings
    return cs2_research_listings.display(r)


def ladder(r):
    import workspace_ladders
    workspace_ladders._terms(r, 4)
    return r


def unlinked(r):
    import workspace_expansion
    return workspace_expansion.no_forecast(r, "unlinked")


TURNS = [("cs2", ["vargo", "orlo"], cs2_hold, "The available match history does not qualify for a grade."),
         ("nfl", NAMES[:2], ladder, "This line has no standalone price."),
         ("tennis", ["Tennis Player 0", "Tennis Player 1"], unlinked, None)]


@pytest.mark.parametrize("sport, who, turn, why", TURNS, ids=["cs2-hold", "price-ladder", "unlinked-event"])
def test_a_row_that_became_view_only_is_refused_with_its_own_reason(slate, page, sport, who, turn, why):
    """the board's next answer shows the member's line as view only, by the server's own function for it"""
    p = page(slate(sport, "prizepicks"), sport)
    ids = [x["row"] for x in add(p, sport, "prizepicks", who)]
    said = []

    def answer(route):
        r = route.fetch(headers={k: v for k, v in route.request.headers.items() if k.lower() != "if-none-match"})
        doc = r.json()
        for i, x in enumerate(doc.get("records") or []):
            if x["offer"]["offer_id"] in ids:
                doc["records"][i] = turn(x)
                said.append((doc["records"][i]["scout"].get("hold") or {}).get("reason"))
        route.fulfill(response=r, json=doc)
    p.route(re.compile(r"/api/upgrade/board(\?|$)"), answer)
    for n in range(2):
        p.evaluate("async s => { const b = __draft.R.boards[s]; b.at = 0; b.etag = null; await GraderBoard.load(s); }", sport)
        p.wait_for_function("([s, i]) => __draft.R.boards[s].recs.get('prizepicks|' + i)?.view_only === true", arg=[sport, ids[0]], timeout=10000)
        stopped(p, why or said[0])
        if not n:
            again(p)


def test_a_view_only_dota_line_is_refused_in_its_own_words(page_env, page, monkeypatch):  # noqa: F811
    from tests.test_dota_cards import entry
    from tests.test_dota_cards_browser import board
    monkeypatch.setattr("league_ready._feeds_due", lambda srv: False)
    monkeypatch.setenv("SCOUT_DRAFT_TERMS", "1")
    board(monkeypatch, entry())
    p = page(page_env, "dota")
    p.wait_for_selector('#hub-rows tr[data-record^="dota|"]', timeout=30000)
    rows = p.evaluate("""() => { const {R, T, chosenLeg} = __draft, r = [...R.boards.dota.recs.values()].filter(x => x.offer.over?.offered).slice(0, 1);
      T.legs = r.map(x => chosenLeg(x, 'over', true)); return r.map(x => [x.research_only, x.slip_ok, x.view_only, !!T.legs[0].hand]); }""")
    assert rows and rows[0][0] is True and not rows[0][1] and rows[0][3], rows
    stopped(p, "View only.")


def test_a_side_kept_for_personal_tracking_stays_closed_and_says_so(slate, page, exp):  # noqa: F811
    from tests.test_every_track_sports_1223 import against
    fx = slate("soccer", "prizepicks")
    against(exp, "soccer", 0, 2)
    p = page(fx, "soccer")
    add(p, "soccer", "prizepicks", ["Soccer Player 0", "Soccer Player 2"])
    assert p.evaluate("[...__draft.R.boards.soccer.recs.values()].filter(r => r.scout.personal_side).length") == 2
    for n in range(2):
        stopped(p, "Only this side is offered. Personal tracking only. Stake 0U.")
        if not n:
            again(p)
            p.evaluate("GraderBoard.load('soccer')")


def test_the_other_stops_of_a_research_row_stay(slate, page):
    p = page(slate("nhl", "prizepicks"), "nhl")
    add(p, "nhl", "prizepicks", NAMES[:2])
    for turn in range(2):
        for change in ("s.letter_held = true", "s.chance_withheld = true", "s.no_stake = 'model_hold'", "s.personal_side = 'over'", "s.hold = {reason: 'Held for a check.'}",
                       "s.units = 0, s.no_stake = 'price_old'", "r.view_only = true", "r.price_ladder_only = true, r.view_only = true", "r.inventory_only = true", "r.extra = true", "r.offer.locked = true",
                       "r.event.started = true", "r.event.lock_utc = '2000-01-01T00:00:00Z'", "r.offer.revision = 'another'", "r.offer.line = 9.5", "__draft.R.me.member = 'another'"):
            p.evaluate("""change => { const {T, R} = __draft, l = T.legs[0], k = l.book + '|' + l.row_id, m = R.boards.nhl.recs; window.__was = [k, m.get(k), R.me.member];
              const r = JSON.parse(JSON.stringify(m.get(k))), s = r.scout; m.set(k, r); Function('r', 's', change)(r, s); }""", change)
            n = len(p.checks)
            p.evaluate("""async () => { const {T, openChecked, draftOpenPlan} = __draft, legs = T.legs, plan = draftOpenPlan({legs});
              plan.ready = () => null; await openChecked({platform: 'prizepicks', entry_type: 'power', legs}, undefined, plan).catch(() => {}); }""")
            p.wait_for_timeout(80)                               # the answer of a question it did ask
            by_hand = [q["automated"] for q, _ in p.checks[n:] if q["automated"] is False]
            assert not by_hand and not p.locator(DIALOG).count(), (turn, change)
            p.evaluate("() => { const [k, r, m] = window.__was; __draft.R.boards.nhl.recs.set(k, r); __draft.R.me.member = m; }")
        if not turn:
            again(p)
            p.evaluate("GraderBoard.load('nhl')")
    p.evaluate("""async () => { const {T, openChecked, draftOpenPlan} = __draft, legs = T.legs;
      await openChecked({platform: 'prizepicks', entry_type: 'power', legs}, undefined, draftOpenPlan({legs})); }""")
    p.wait_for_timeout(300)
    assert p.checks[-1][0]["automated"] is False and p.locator(DIALOG).count()        # the same picks as they were


def test_a_stake_whose_minutes_are_over_is_read_again_before_open(slate, page):
    """the board funds a newer sport's line for a few minutes at a time: a slip left open longer asks for the next board, it is not refused"""
    p = page(slate("nhl", "prizepicks"), "nhl")
    add(p, "nhl", "prizepicks", NAMES[:2])
    slip(p)
    p.evaluate("""() => { const b = __draft.R.boards.nhl; b.at = Date.now() - 60000; b.etag = null;
      for (const l of __draft.T.legs) { const s = b.recs.get(l.book + '|' + l.row_id).scout; if (!(s.units > 0 && s.stake_until)) throw Error('no clock'); s.stake_until = Date.now() / 1000 - 5; } }""")
    asked, answer = press(p)
    assert asked["automated"] is False
    opened(p, answer, "prizepicks")


# ------------------------------------------------------------------------------------------ lines only the app's newest list has (inventory_only)
def nfl_list(fx):
    """a first quarter line of each club that only PrizePicks' newest list has"""
    start = int(datetime.fromisoformat(fx.sports.boards["nfl"][0]["events"]["nfl:espn:1"]["start_utc"].replace("Z", "+00:00")).timestamp())
    rows = [T.item("9101", start, stat="pass_yds", line=60.5, who="Sam Field", club="KC", opp="BUF"),
            T.item("9102", start, stat="receptions", line=1.5, who="Dee Route", club="BUF", opp="KC")]
    for r, pos in zip(rows, ("QB", "WR")):
        r[7] = pos
    day = datetime.now(timezone.utc)
    games = [[[(day - timedelta(days=7 * i + 3)).strftime("%Y-%m-%d"), "DEN" if i % 2 else "LV", v] for i, v in enumerate(vs)] for vs in ((71, 80, 55, 90, 66, 75), (2, 3, 1, 2, 4, 2))]
    src = {"books": [dict(v=1, league="nfl", at=day.timestamp() - 5, rows=rows, book="prizepicks")],
           "research": dict(v=1, at=int(day.timestamp() - 5), league="nfl", series={wl._binding("nfl", r): [i, g, None] for r, i, g in zip(rows, ("401", "402"), games)})}
    route = fx.sports.route
    fx.sports.route = lambda path, q: src if path == "/api/sports/board" and q.get("part") == "inventory" and q.get("league") == "nfl" else route(path, q)


@pytest.fixture
def listed(env, monkeypatch):  # noqa: F811
    T.setup(env, monkeypatch)
    nfl_list(env)
    monkeypatch.setattr(server, "PP_OPEN_LINK", True)
    monkeypatch.setattr("league_ready._feeds_due", lambda srv: False)
    for k in ("SCOUT_DRAFT_TERMS", "SCOUT_GEN_ALL_SPORTS", "SCOUT_WORKSPACE_V2", "SCOUT_SELECTION_PRICE"):
        monkeypatch.setenv(k, "1")
    grade_every.reset()
    workspace_api.reset()
    yield env
    grade_every.reset()


def listed_pair(fx, which):
    """the line only the list has, and the pick beside it"""
    if which == "nfl":
        rows = [r for r in T.board(fx, "nfl") if r.get("inventory_only")]
        assert sorted(r["player"]["name"] for r in rows) == ["Dee Route", "Sam Field"], rows
        return "nfl", sorted(rows, key=lambda r: r["offer"]["offer_id"])
    r = T.pick(fx, "points", "prizepicks", period="q1") if which == "q1" else T.pick(fx, "steals", "prizepicks") if which == "steals" else \
        next(x for x in T.board(fx) if " + " in x["player"]["name"])
    assert r["inventory_only"] is True and bool(r.get("view_only")) is (which == "two players"), r
    return "nba", [r, T.mate_of(fx, T.wire(r))[0]]


def add_rows(p, rows):
    p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
    for i, r in enumerate(rows):
        find(p, r["player"]["name"])
        row = p.locator(f'#hub-rows tr[data-record="{key_of(r)}"]')
        p.wait_for_timeout(800)
        if not row.count():                                      # it sits under the player's main line
            for b in p.locator("#hub-rows [aria-expanded=false][data-hub]").all():
                if b.get_attribute("data-hub") in ("ladder", "player-props"):
                    b.click()
        row.first.locator('[data-hub="add"]').first.click()
        p.wait_for_function("n => window.GraderDistinct.legs().length === n", arg=i + 1, timeout=10000)


@pytest.mark.parametrize("which", ["q1", "steals", "two players", "nfl"])
def test_a_line_only_the_apps_newest_list_has_opens(listed, page, which):
    """added with the plus, but the slip had no Open button at all: 0 of 1 entry ready, Recheck this pick, for good"""
    sport, rows = listed_pair(listed, which)
    p = page(listed, sport)
    add_rows(p, rows)
    for turn in ("same visit", "after a reload"):
        slip(p)
        asked, answer = press(p)
        assert asked["automated"] is False and all(x["ok"] for x in answer["legs"].values()), (turn, asked, answer["legs"])
        links = opened(p, answer, "prizepicks")
        assert len(links) == 1 and re.fullmatch(r"https://app\.prizepicks\.com/board\?projections=\d+-[ou]-[\d.]+,\d+-[ou]-[\d.]+", links[0])
        for r in rows:
            assert f"-{r['scout']['side'][0]}-{r['offer']['line']:g}" in links[0], (links, r["scout"]["side"])
        if turn == "same visit":
            again(p)


def test_a_listed_line_stays_shut_for_every_other_pick(listed, page):
    """without the member's own seal, chosen by Grader, held, or past the end of the app's list: as before"""
    p = page(listed, "nba")
    add_rows(p, listed_pair(listed, "q1")[1])
    slip(p)
    got = p.evaluate("""() => { const {T, R, draftInfo} = __draft, l = T.legs[0], m = R.boards.nba.recs, k = l.book + '|' + l.row_id, was = m.get(k), out = {own: draftInfo(l).state};
      out.gen = draftInfo({...l, gen: {source: 'batch'}}).state;
      const bare = {...l}; delete bare.hand; out.bare = draftInfo(bare).state;
      const change = f => { const r = JSON.parse(JSON.stringify(was)); f(r); m.set(k, r); const s = draftInfo(l).state; m.set(k, was); return s; };
      out.over = change(r => r.inventory_until = Date.now() / 1000 - 1);
      out.held = change(r => r.scout.hold = {reason: 'Held for a check.'});
      out.letter = change(r => r.scout.letter_held = true);
      return out; }""")
    assert got == {"own": "unchanged", "gen": "retry", "bare": "retry", "over": "retry", "held": "retry", "letter": "retry"}


# ------------------------------------------------------------------------------------------------------- the forecast behind a pick is saved again
def nhl_rows():
    return [offer("nhl", str(91001 + i), stat="points", line=.5, team=a, team_name=a.title(), opponent=b, teams=[a, b], match=f"{a} @ {b}", player=NAMES[i])
            for i, (a, b) in enumerate(CLUBS[:4])]


def test_a_forecast_saved_again_with_the_same_line_offers_the_current_one(slate, page, ns, monkeypatch):  # noqa: F811
    """the slip said Forecast changed. Recheck this pick, the server saw nothing wrong, and nothing on the page could end it"""
    p = page(slate("nhl", "prizepicks"), "nhl")
    legs = add(p, "nhl", "prizepicks", NAMES[:2])
    slip(p)
    old = p.evaluate("__draft.T.legs.map(l => l.read_rev)")
    publish(ns, monkeypatch, "nhl", nhl_rows(), p_over=.7)
    p.evaluate("async () => { const b = __draft.R.boards.nhl; b.at = 0; b.etag = null; await GraderBoard.load('nhl'); }")
    p.wait_for_function("() => __draft.T.legs.every(l => __draft.draftInfo(l).state === 'refused')", timeout=10000)
    offers = p.locator("#hub-studio-body [data-u=swap]")
    p.wait_for_timeout(600)
    for left in (2, 1):
        assert offers.count() == left, p.locator("#hub-studio-body").inner_text()[:900]
        offers.first.click()
        p.wait_for_function("n => __draft.T.legs.filter(l => __draft.draftInfo(l).state === 'refused').length === n", arg=left - 1, timeout=10000)
        p.wait_for_timeout(300)
    now = p.evaluate("__draft.T.legs.map(l => [l.id, l.line, !!l.hand && !l.gen, l.read_rev])")
    assert [x[:3] for x in now] == [[x["id"], x["line"], True] for x in legs] and all(a != b[3] for a, b in zip(old, now))
    for turn in range(2):
        asked, answer = press(p)
        assert asked["automated"] is False
        opened(p, answer, "prizepicks")
        if not turn:
            again(p)
            slip(p)


def test_a_line_that_cannot_be_held_gets_no_current_offer(slate, page):
    p = page(slate("nhl", "prizepicks"), "nhl")
    add(p, "nhl", "prizepicks", NAMES[:2])
    slip(p)
    p.evaluate("""() => { const {T, R} = __draft, [a, b] = T.legs.map(l => R.boards.nhl.recs.get(l.book + '|' + l.row_id));
      a.scout.read_rev = 'another'; a.scout.hold = {reason: 'Held for a check.'}; b.scout.read_rev = 'another'; T.legs[1].gen = {source: 'batch'}; GraderDistinct.legs(); }""")
    p.evaluate("location.hash = '/board?sport=nhl'")
    p.wait_for_timeout(300)
    p.evaluate("location.hash = '/slips?tab=slip'")
    p.wait_for_function("() => document.querySelector('#hub-studio-body').innerText.includes('Forecast changed')", timeout=10000)
    assert not p.locator("#hub-studio-body [data-u=swap]").count()


def reread(p, ns, monkeypatch):
    """two hockey picks whose forecast was saved again: the server's check is fresh and sees nothing wrong, the slip offers the current one"""
    row = add(p, "nhl", "prizepicks", NAMES[:2])[0]["row"]
    slip(p)
    publish(ns, monkeypatch, "nhl", nhl_rows(), p_over=.7)
    p.evaluate("async () => { const b = __draft.R.boards.nhl; b.at = 0; b.etag = null; await GraderBoard.load('nhl'); }")
    p.wait_for_function("() => __draft.T.legs.every(l => __draft.draftInfo(l).state === 'refused')", timeout=10000)
    p.wait_for_function("() => { const d = __draft, c = d.T.check; return !!c && d.T.legs.every(l => c.legs[l.id]?.ok === true); }", timeout=15000)
    p.locator("#hub-studio-body [data-u=swap]").first.wait_for(timeout=10000)
    return row


@pytest.mark.parametrize("move", ["line", "player", "side"])
def test_the_current_offer_button_never_moves_the_pick_to_something_else(slate, page, ns, monkeypatch, move):  # noqa: F811
    """the app changed the row between the last board and the click: the button promised the same line, so the pick stays as it was"""
    p = page(slate("nhl", "prizepicks"), "nhl")
    row = reread(p, ns, monkeypatch)
    look = "(() => { const l = __draft.T.legs[0]; return [l.id, l.line, l.side, l.player, l.rev, l.read_rev, !!l.hand]; })()"
    before, turned = p.evaluate(look), []

    def answer(route):
        r = route.fetch(headers={k: v for k, v in route.request.headers.items() if k.lower() != "if-none-match"})
        doc = r.json()
        for x in doc.get("records") or []:
            if x["offer"]["offer_id"] == row:
                turned.append(1)
                x["offer"]["revision"] = "d-moved"
                if move == "line":
                    x["offer"]["line"] = 1.5
                elif move == "player":
                    x["player"].update(name="Other Person", key="other", id="nhl:player:9")
                else:
                    x["offer"][before[2]].update(offered=False)
        route.fulfill(response=r, json=doc)
    p.route(re.compile(r"/api/upgrade/board(\?|$)"), answer)
    p.locator("#hub-studio-body [data-u=swap]").first.click()
    p.wait_for_function("() => [...document.querySelectorAll('.u-toast')].some(t => t.textContent.includes('This offer just changed'))", timeout=10000)
    assert turned and p.evaluate(look) == before


HELD_BACK = {"hold": "s.hold = {reason: 'Held for a check.'}", "letter": "s.letter_held = true", "chance": "s.chance_withheld = true", "model hold": "s.units = 0; s.no_stake = 'model_hold'",
             "other side": "s.personal_side = l.side", "view only": "r.view_only = true", "price ladder": "r.price_ladder_only = true", "extra": "r.extra = true",
             "no seal": "delete l.hand; __draft.T.legs = __draft.T.legs.map(x => x === l ? {...x} : x)"}


@pytest.mark.parametrize("sport", ["nhl", "nba", "nfl", "soccer"])
def test_a_held_line_or_an_unsealed_pick_gets_no_current_offer_button(slate, page, sport):
    """what keeps the line shut when it is opened also keeps the button away; without such a stop the button is there"""
    p = page(slate(sport, "prizepicks"), sport)
    add(p, sport, "prizepicks", PLAYERS.get(sport, NAMES[:2]))
    slip(p)
    got = p.evaluate("""stops => { const {T, R} = __draft, legs = T.legs, l0 = legs[0], m = R.boards[l0.sport].recs, k = l0.book + '|' + l0.row_id, was = m.get(k), out = {};
      for (const [name, js] of Object.entries({plain: '', ...stops})) {
        const r = JSON.parse(JSON.stringify(was)), l = l0; r.scout.read_rev = 'another'; const hand = l.hand;
        Function('r', 's', 'l', js)(r, r.scout, l); m.set(k, r);
        out[name] = [...document.createRange().createContextualFragment(__draft.slipTab()).querySelectorAll('[data-u=swap]')].filter(b => b.dataset.id === l0.id).length;
        l0.hand = hand; T.legs = legs; }
      m.set(k, was); return out; }""", HELD_BACK)
    assert got == {"plain": 1, **dict.fromkeys(HELD_BACK, 0)}


def test_one_players_line_without_a_game_log_opens_too(listed, page):
    """the app lists it, Grader has no game log for it: the member added it by hand at 0U, so it opens with exactly that player, side and line"""
    listed.src["research"]["series"] = {}
    listed.src["books"][0]["at"] += 1
    fresh()
    rows = [r for r in T.board(listed) if r.get("inventory_only")]
    r = next(r for r in rows if r.get("view_only") and " + " not in r["player"]["name"] and r["scout"].get("side"))
    assert r["scout"]["units"] == 0 and r["slip_ok"] is False
    p = page(listed, "nba")
    add_rows(p, [r, T.mate_of(listed, T.wire(r))[0]])
    slip(p)
    asked, answer = press(p)
    assert asked["automated"] is False
    links = opened(p, answer, "prizepicks")
    assert len(links) == 1 and f"-{r['scout']['side'][0]}-{r['offer']['line']:g}" in links[0], links


# --------------------------------------------------------------------------------------------------------------- the words, and the stake's own clock
WORDS = {"e.lock_utc = e.start_utc = new Date(Date.now() - 60000).toISOString()": "Match started at ", "r.offer.locked = true": "This line is locked.",
         "s.letter_held = true": "The grade on this line is held.", "s.chance_withheld = true": "Grader shows no chance on this line.",
         "m.delete(k)": "This line is no longer on the board."}


@pytest.mark.parametrize("sport", ["nhl", "soccer"])
def test_each_stop_names_the_player_and_the_reason(slate, page, sport):
    p = page(slate(sport, "prizepicks"), sport)
    who = PLAYERS.get(sport, NAMES[:2])
    add(p, sport, "prizepicks", who)
    slip(p)
    for turn in range(2):
        for change, why in WORDS.items():
            if sport == "soccer" and "chance_withheld" in change:
                why = "This line is available for research only."             # soccer's own words for it, as on its card
            p.evaluate("""([s, js]) => { const {T, R} = __draft, l = T.legs[0], b = R.boards[s], m = b.recs, k = l.book + '|' + l.row_id, was = m.get(k); window.__put = () => m.set(k, was);
              b.at = Date.now(); const r = JSON.parse(JSON.stringify(was)); m.set(k, r); Function('r', 's', 'e', 'm', 'k', js)(r, r.scout, r.event, m, k); }""", [sport, change])
            stopped(p, f"Not opened: {who[0]}. {why}")
            p.evaluate("window.__put()")
        if not turn:
            again(p)
            slip(p)


CLOCK = """([s, left]) => { const b = __draft.R.boards[s]; b.at = Date.now() - 10000;
  for (const l of __draft.T.legs) { const c = b.recs.get(l.book + '|' + l.row_id).scout; if (!(c.units > 0 && c.stake_until)) throw Error('no clock'); c.stake_until = Date.now() / 1000 + left; } }"""


@pytest.mark.parametrize("sport", ["nhl", "cbb"])
def test_a_stake_whose_minutes_are_over_on_a_young_board_does_not_stop_the_members_pick(slate, page, sport):
    p = page(slate(sport, "prizepicks"), sport)
    add(p, sport, "prizepicks", NAMES[:2])
    for turn in range(2):
        slip(p)
        p.evaluate(CLOCK, [sport, -2])
        asked, answer = press(p)
        assert asked["automated"] is False, turn
        opened(p, answer, "prizepicks")
        if not turn:
            again(p)


def test_the_open_links_outlive_the_stake_but_not_the_start(slate, page):
    """Underdog opens each market on its own: the member comes back for the next link"""
    p = page(slate("nhl", "underdog"), "nhl")
    add(p, "nhl", "underdog", NAMES[:2])
    slip(p)
    press(p)
    p.wait_for_selector(DIALOG, timeout=10000)
    p.evaluate(CLOCK, ["nhl", -1])
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    p.wait_for_timeout(300)
    assert p.locator(DIALOG).count(), p.evaluate(SAID)
    p.evaluate("() => { const {T, R} = __draft, l = T.legs[0]; R.boards.nhl.recs.get(l.book + '|' + l.row_id).event.started = true; document.dispatchEvent(new Event('visibilitychange')); }")
    p.wait_for_timeout(300)
    assert not p.locator(DIALOG).count()
