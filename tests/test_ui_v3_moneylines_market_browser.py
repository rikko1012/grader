"""v3 Moneylines, brief section 6 (2026-11-30): per game the competition, start, outcome names, each book with its read time, the
odds as listed, the best comparable CURRENT price, the Grader pick with its explanation where the Grader makes one (none - with the
missing requirement stated - when no factor points to either side), and whether the pick agrees with the market favourite. Scope
wording per sport (soccer 90 min + stoppage, tennis book retirement rules). Older odds are history: no best price, no favourite.

Display only: the Grader's winner pick is a direction with factor weights (gradecore.winner), never a chance; nothing here changes a
side, chance, grade, stake or logged decision. Fixture data (captured answers + production soccer / tennis rows moved to now);
V3_SHOTS=<folder> keeps 'fixture-...' screenshots."""
import copy
import re
from datetime import timedelta

import pytest

from tests.test_upgrade_browser import browser, env, context, no_h_scroll  # noqa: F401 (fixtures)
from tests.test_ui_v3_browser import PHONE, DESK
from tests.test_ui_v3_views_browser import payloads, shot
from tests.test_ui_v3_moneylines_states_browser import NOW, expansion_doc, open_page, section


def _american(v):
    return ("+" if v > 0 else "") + str(int(v) if float(v).is_integer() else v)


def _docs():
    docs = payloads()
    docs["soccer"], _ = expansion_doc("soccer")
    docs["tennis"], _ = expansion_doc("tennis")
    nba = docs["nba"]
    g0 = nba["games"][0]
    # a second current book on the first NBA game (one price better on each side), a game with no factor at all (gradecore.winner's
    # alphabetical tie-break), and a game whose Grader pick is the market underdog
    g0["quotes"].append({"source": "FanDuel", "kind": "american", "prices": [g0["quotes"][0]["prices"][0] + 40, g0["quotes"][0]["prices"][1] + 15],
                         "description": "American odds"})
    level = copy.deepcopy(g0)
    level.update(id="espn:level", teams=["Alpha Hosts", "Bravo Visitors"], quotes=[{"source": "DraftKings", "kind": "american", "prices": [None, -120]}],
                 pick={"team": "Alpha Hosts", "basis": "No directional evidence · alphabetical tie-break", "factors": [], "version": "winner-research-1"})
    under = copy.deepcopy(g0)
    under.update(id="espn:under", teams=["Charlie Road", "Delta Home"], quotes=[{"source": "DraftKings", "kind": "american", "prices": [150, -170]}],
                 pick={"team": "Charlie Road", "basis": "Market and matchup", "version": "winner-research-1",
                       "factors": [{"label": "DraftKings", "team": "Delta Home", "weight": 0.4}, {"label": "Season record", "team": "Charlie Road", "weight": 0.6}]})
    older = copy.deepcopy(g0)
    older.update(id="espn:older", teams=["Echo Road", "Foxtrot Home"], seen_at=(NOW() - timedelta(hours=2)).isoformat().replace("+00:00", "Z"),
                 quotes=[{"source": "DraftKings", "kind": "american", "prices": [130, -150]}, {"source": "FanDuel", "kind": "american", "prices": [140, -160]}],
                 pick={"team": "Foxtrot Home", "basis": "Market and matchup", "version": "winner-research-1",
                       "factors": [{"label": "DraftKings", "team": "Foxtrot Home", "weight": 0.67}, {"label": "Season record", "team": "Foxtrot Home", "weight": 0.33}]})
    market_only = copy.deepcopy(g0)
    market_only.update(id="espn:mkt", teams=["Golf Road", "Hotel Home"], quotes=[{"source": "DraftKings", "kind": "american", "prices": [120, -140]}],
                       pick={"team": "Hotel Home", "basis": "Market only", "version": "winner-research-1", "factors": [{"label": "DraftKings", "team": "Hotel Home", "weight": 1.0}]})
    # review 2026-11-30 (ML-1): two books share the best price on one side -> both are bold
    tie = copy.deepcopy(g0)
    tie.update(id="espn:tie", teams=["India Road", "Juliet Home"],
               quotes=[{"source": "DraftKings", "kind": "american", "prices": [150, -170]}, {"source": "FanDuel", "kind": "american", "prices": [150, -180]},
                       {"source": "Caesars", "kind": "american", "prices": [120, -140]}],
               pick={"team": "Juliet Home", "basis": "Market only", "version": "winner-research-1", "factors": [{"label": "DraftKings", "team": "Juliet Home", "weight": 1.0}]})
    for g in (level, under, older, market_only, tie):
        g["start"] = (NOW() + timedelta(hours=1)).isoformat()
    nba["games"][1:1] = [level, under, older, market_only, tie]
    return docs


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_best_current_price_favourite_pick_and_scope_per_sport(browser, env, monkeypatch, size, theme):
    docs = _docs()
    c, p, f = open_page(browser, env, monkeypatch, size, theme, docs=docs)
    try:
        p.wait_for_selector(".v3x-division[aria-label=CS2] .v3x-ml")
        p.wait_for_selector(".v3x-division[aria-label=Tennis] .v3x-ml")
        heads = {n: section(p, n).locator("h2 small").inner_text() for n in ("NBA", "NFL", "LoL", "Soccer", "Tennis", "CS2")}
        assert heads["NBA"].startswith("Full game") and heads["NFL"].startswith("Full game")
        assert heads["Soccer"].startswith("Match result (90 min + stoppage)") and heads["Tennis"].startswith("Match winner (book retirement rules)")
        assert heads["CS2"].startswith("Series winner")
        # NBA: the two-book game marks the better price on each side; the legend says what bold means
        p.locator("[data-v3x-sport=nba]").click()
        nba = section(p, "NBA")
        g0 = docs["nba"]["games"][0]
        card = nba.locator(f".v3x-ml[data-ml-game*='{g0['id']}']")
        best = card.locator("td.is-best").evaluate_all("tds => tds.map(td => [td.cellIndex - 1, td.closest('tr').querySelector('th').firstChild.textContent, td.textContent])")
        fd = g0["quotes"][1]["prices"]
        assert sorted(best) == [[0, "FanDuel", _american(fd[0])], [1, "FanDuel", _american(fd[1])]], best
        assert "best current price for that side across 2 books" in card.locator(".v3x-best-note").inner_text()
        # the Grader pick (a direction) against the market favourite, from the current quotes only
        fav = g0["teams"][1] if g0["quotes"][0]["prices"][1] < 0 else g0["teams"][0]
        vs = card.locator(".v3x-ml-vs").inner_text()
        assert vs == f"Grader pick agrees with the market favourite, {fav}." if g0["pick"]["team"] == fav else "differs" in vs, vs
        under = nba.locator(".v3x-ml[data-ml-game*='espn:under']")
        assert under.locator(".v3x-ml-vs").inner_text() == "Grader pick differs from the market favourite, Delta Home."
        assert under.locator(".v3x-ml-pick b").inner_text() == "Charlie Road" and under.locator("td.is-best").count() == 0
        # no factor at all: no side is named, the missing requirement is stated, no 'Why' details
        level = nba.locator(".v3x-ml[data-ml-game*='espn:level']")
        txt = level.locator(".v3x-ml-pick").inner_text()
        assert "No Grader pick" in txt and "No current price or matchup factor points to either side." in txt, txt
        assert "Alpha Hosts" not in txt and "tie-break" not in level.inner_text() and level.locator("details[data-k=pick]").count() == 0
        assert level.locator(".v3x-ml-vs").count() == 0                       # one-sided quote: no favourite claimed
        # every quote row states its book and when it was read (age + clock time)
        for row in nba.locator("tbody th small").all_inner_texts():
            assert re.search(r"Read \d+ (s|min|h) ago \(\d{1,2}:\d{2}", row), row
        no_h_scroll(p)
        shot(p, f"fixture-ml-nba-{size['width']}-{theme}-best-favourite-nopick")
        # a shared best price is bold on every book that offers it
        tie = nba.locator(".v3x-ml[data-ml-game*='espn:tie']")
        got = tie.locator("td.is-best").evaluate_all("tds => tds.map(td => [td.cellIndex - 1, td.closest('tr').querySelector('th').firstChild.textContent, td.textContent])")
        assert sorted(got) == [[0, "DraftKings", "+150"], [0, "FanDuel", "+150"], [1, "Caesars", "-140"]], got
        # a pick from the market alone is the favourite by construction: only the favourite is stated
        assert nba.locator(".v3x-ml[data-ml-game*='espn:mkt'] .v3x-ml-vs").inner_text() == "Market favourite: Hotel Home."
        # older odds are history: listed only on request, labelled, no best price, no favourite, the pick read 'At last quote'
        assert nba.locator(".v3x-ml[data-ml-game*='espn:older']").count() == 0
        p.locator(".v3x-older input").check()
        older = nba.locator(".v3x-ml[data-ml-game*='espn:older']")
        assert older.count() == 1 and "is-older" in older.get_attribute("class")
        assert all(t.startswith("American odds") and "Older quote · read 2 h ago" in t for t in older.locator("tbody th small").all_inner_texts())
        assert older.locator("td.is-best").count() == 0 and older.locator(".v3x-ml-vs").count() == 0 and older.locator(".v3x-best-note").count() == 0
        assert "At last quote" in older.locator(".v3x-ml-pick small").inner_text()
        assert re.search(r"· 1 older$", nba.locator("h2 small").inner_text())
        p.locator(".v3x-older input").uncheck()
        # soccer: prices only (stated once per section), the market favourite where every book agrees, best across two books
        p.locator("[data-v3x-sport=soccer]").click()
        s = section(p, "Soccer")
        assert "Prices only: Grader winner picks cover CS2, LoL, NBA and NFL." in s.locator(".v3x-sub").inner_text()
        assert s.locator(".v3x-ml-pick").count() == 0
        assert s.locator(".v3x-ml").count() == len(docs["soccer"]["games"])
        for i, g in enumerate(docs["soccer"]["games"]):
            card = s.locator(".v3x-ml").nth(i)
            assert card.locator("h3").inner_text() == g["label"]
            cols = list(zip(*[q["prices"] for q in g["quotes"]]))
            want = [[j, _american(v)] for j, col in enumerate(cols) if len(g["quotes"]) > 1 and len(set(col)) > 1 for v in col if v == max(col)]
            got = card.locator("td.is-best").evaluate_all("tds => tds.map(td => [td.cellIndex - 1, td.textContent]).sort((a, b) => a[0] - b[0])")
            assert got == want, (g["label"], got, want)
            imp = [[(100 / (v + 100)) if v > 0 else (-v / (-v + 100)) for v in q["prices"]] for q in g["quotes"]]
            favs = {max(range(3), key=lambda i: row[i]) for row in imp}
            vs = card.locator(".v3x-ml-vs")
            if len(favs) == 1:
                assert vs.inner_text() == f"Market favourite: {g['teams'][favs.pop()]}.", g["label"]
            else:
                assert vs.inner_text() == "The sources disagree on the favourite."
        no_h_scroll(p)
        shot(p, f"fixture-ml-soccer-{size['width']}-{theme}-best-favourite", full=True)
        p.locator("[data-v3x-sport=tennis]").click()
        t = section(p, "Tennis")
        assert "Each book settles a retirement or walkover by its own rules." in t.locator(".v3x-sub").inner_text()
        shot(p, f"fixture-ml-tennis-{size['width']}-{theme}-scope")
        # CS2: the pick against the market favourite from the shown prices
        p.locator("[data-v3x-sport=cs2]").click()
        cs = section(p, "CS2").locator(".v3x-ml").first
        assert re.match(r"(Grader pick (agrees with|differs from) the market favourite, .+\.|Market favourite: .+\.|The sources disagree on the favourite\.)$",
                        cs.locator(".v3x-ml-vs").inner_text())
        shot(p, f"fixture-ml-cs2-{size['width']}-{theme}-favourite")
        assert not p.errors, p.errors
    finally:
        c.close()

