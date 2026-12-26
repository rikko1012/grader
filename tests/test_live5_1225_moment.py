"""One moment (Dec 25, 2026): the page's lists of what belongs to a forecast, a grade and a line (web/upgrade-hub.js OURS, OF_GRADE, AT_LINE)
against every field the server sends with a card, in every sport; and the board's row against the document's own record on the numbers the
page compares (web/upgrade.js FORECAST, GRADE, ASIDE): two that differ for good would leave the card without its document's parts."""
import json
import os
import re
import urllib.parse
import urllib.request

import pytest

import whop_auth
from tests.live5_harness import Sport, WHO, env, world  # noqa: F401
from tests.test_expansion_main_board import expansion  # noqa: F401

WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
SPORTS = ["cs2", "nba", "nfl", "lol", "soccer", "tennis", "dota"]
# What stays under a row with other numbers: nothing in it is worked out by our forecast, counted at the line or priced.
FREE = """record cs2_card veto player_data map_mix map_estimate related_boxes research research_weather research_maps research_boxes hltv_only extra_books
context.rows history.series history.avg history.matching history.hltv_series history.closing history.line_history history.line_timeline history.full_game
history.scope history.unavailable history.h2h map_chances.maps map_chances.veto map_chances.note map_chances.at sports_card.part sports_card.part_label
sports_card.games sports_card.next_opp sports_card.next_home sports_card.stats lol_card.team_win.market lol_card.team_win.team lol_card.team_win.opponent
lol_card.not_modelled lol_card.line_type_note lol_card.recent_games lol_card.recent_per_game lol_card.scope_games""".split()
# headings of context.rows whose figures are facts (the page keeps them); the forecast's own headings are OUR_ROWS there
FACTS = {"Form", "Form total", "Matchup", "Matchup research", "Averages", "Full match averages", "Regulation time averages", "Goalkeeper saves", "Line", "Lane matchup", "Game log",
         "Match", "Player", "Dota history", "Earlier maps by mode", "Matchup numbers (not part of Grader's forecast)"}


def hub():
    return open(os.path.join(WEB, "upgrade-hub.js"), encoding="utf-8").read()


def lists():
    s = hub()
    return {n: re.findall(r"'([^']+)'", re.search(rf"const {n}=\[(.*?)\];", s, re.S).group(1)) for n in ("OURS", "OF_GRADE", "AT_LINE")}


def numbers():
    s = open(os.path.join(WEB, "upgrade.js"), encoding="utf-8").read()
    names = lambda n: re.findall(r'"(\w+)"', re.search(rf"const {n} = \[(.*?)\];", s).group(1))              # noqa: E731
    aside = re.search(r"const ASIDE = \{(.*?)\};", s).group(1)
    return names("FORECAST") + names("GRADE"), {k: re.findall(r'"(\w+)"', v) for k, v in re.findall(r"(\w+): \[(.*?)\]", aside)}


def get(w, path):
    q = urllib.request.Request(f"{w.url}/api/upgrade/{path}", headers={"Cookie": f"{whop_auth.COOKIE}=good-truth"})
    with urllib.request.urlopen(q, timeout=20) as r:
        return json.loads(r.read())


def cards(world, sport, exp, monkeypatch, held=None):  # noqa: F811
    if sport == "dota":
        from tests.test_dota_grades_on_browser import _board
        exp = _board(monkeypatch)
        world.again = lambda: __import__("server")._RESULTS.clear()
    sp = Sport(world, sport, exp)
    sp.put("A")
    sp.settle("A", None)
    out = []
    if held:
        held(sp)
    for r in sp.all():                                              # every row of the board
        o = r["offer"]
        doc = get(world, "line?" + urllib.parse.urlencode({"sport": sport, "book": o["platform"], "id": o["offer_id"]}))
        out.append((r, doc))
    return out


def alike(x, y):
    if isinstance(x, (int, float)) and isinstance(y, (int, float)) and not isinstance(x, bool) and not isinstance(y, bool):
        return abs(x - y) < 5e-5
    if isinstance(x, dict) and isinstance(y, dict):
        return all(alike(x.get(k), y.get(k)) for k in {*x, *y})
    if isinstance(x, list) and isinstance(y, list):
        return len(x) == len(y) and all(map(alike, x, y))
    return x == y


@pytest.mark.parametrize("sport", SPORTS)
def test_every_field_of_a_card_is_in_one_list_and_the_board_agrees_with_it(world, expansion, sport, monkeypatch):  # noqa: F811
    known = lists()
    every = {*known["OURS"], *known["OF_GRADE"], *known["AT_LINE"], *FREE}
    inside = {p.rsplit(".", n)[0] for p in every for n in range(1, p.count(".") + 1)}          # history, lol_card.team_win: looked into
    unknown, headings, odd = {}, {}, []

    def walk(d, at=""):
        for k, v in d.items():
            p = at + k
            if p in every:
                continue
            if p in inside:
                if isinstance(v, dict):
                    walk(v, p + ".")
            else:
                unknown[p] = str(v)[:90]
    got = cards(world, sport, expansion, monkeypatch)
    assert got
    ours = re.compile(re.search(r"const OUR_ROWS=/(.*?)/,", hub()).group(1))
    for r, doc in got:
        walk(doc)
        for f in (doc.get("context") or {}).get("rows") or []:
            if not ours.search(f.get("group") or ""):
                headings.setdefault(f.get("group"), f.get("label"))
        rec = doc["record"]
        odd += differ(r, rec)
    assert not unknown, f"{sport}: put these in one list of web/upgrade-hub.js, or in FREE here: {unknown}"
    assert not odd, odd[:6]
    assert set(headings) <= FACTS, f"{sport}: headings of context.rows, facts or our own figures? {headings}"


def differ(r, rec):
    flat, aside = numbers()
    out = [[r["key"], k, r["scout"].get(k), rec["scout"].get(k)] for k in flat if not alike(r["scout"].get(k), rec["scout"].get(k))]
    return out + [[r["key"], a, r.get(a), rec.get(a)] for a, ks in aside.items()
                  if bool(r.get(a)) != bool(rec.get(a)) or any(not alike((r.get(a) or {}).get(k), (rec.get(a) or {}).get(k)) for k in ks)]


@pytest.mark.parametrize("sport", ["cs2", "nba", "lol", "soccer"])
def test_a_withheld_line_says_the_same_on_the_board_and_on_its_card(world, expansion, sport, monkeypatch):  # noqa: F811
    """the self-audit takes chance, letter and stake off a held line, on the board and on the card by two different ways through the code"""
    import self_audit
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "0")                     # with it on the held line is graded again, on both alike
    before = dict(self_audit._STATE)

    def held(sp):
        own = {(str(r["offer"]["platform"]), str(r["offer"]["offer_id"])): {"why": ["side"], "player": r["player"]["name"], "line": r["offer"]["line"]} for r in sp.all()}
        self_audit._STATE.update(loaded=True, holds={sport: own}, gen=before["gen"] + 1)
    try:
        got = cards(world, sport, expansion, monkeypatch, held)
    finally:
        self_audit._STATE.update(loaded=before["loaded"], holds=before["holds"], gen=before["gen"] + 2)
    assert got and all(r["scout"].get("chance_withheld") for r, _ in got)
    odd = [x for r, doc in got for x in differ(r, doc["record"])]
    assert not odd, odd[:6]


def test_no_path_is_in_two_lists():
    known = lists()
    flat = [*known["OURS"], *known["OF_GRADE"], *known["AT_LINE"], *FREE]
    twice = {p for p in flat if flat.count(p) > 1}
    assert not twice
