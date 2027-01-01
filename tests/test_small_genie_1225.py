"""Small faults of the Genie (2026-12-25), without a browser: wording, lines as offered, how many results are saved, what a unit is, and every stat
name the boards print. The pages themselves: tests/test_small_genie_1225_browser.py."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import prop_lines_all
import workspace_genie as genie
import workspace_genie_ask as ask
from sports import expansion_offers, listed, markets, nba_observed
from sports.new_sports import offers
from tests.test_workspace_genie import DOC

ROOT = Path(__file__).resolve().parents[1]


def doc(sport="cs2", history=None, books=None, **offer):
    rec = dict(DOC["record"], sport=sport, offer=dict(DOC["record"]["offer"], **offer))
    return dict(DOC, record=rec, history=history or DOC["history"], books=DOC["books"] if books is None else books)


def said(d, q, side="over", topics=None):
    out = genie.answer(d, q, side, topics)
    assert out["matched"] and not out["removed_numbers"], (q, out)
    return " ".join(out["sentences"]), out["cards"]


@pytest.mark.parametrize("sport", ["nba", "nfl", "cs2"])
def test_a_grade_is_called_a_grade(sport):
    for q in ("Should I take it?", "Why this grade and stake?", "what is the chance"):
        text, cards = said(doc(sport), q)
        assert "research" not in (text + json.dumps(cards)).lower(), text
    assert "B+ Over" in said(doc(sport), "Should I take it?")[0]


# ---------------------------------------------------------------- a line as offered

BOOK = {"platform": "betrivers", "platform_label": "BetRivers", "row_id": "9", "line": 2.25, "line_type": "standard", "over": {"offered": True}, "under": {"offered": True}}


def test_a_quarter_line_keeps_both_decimals():
    text, cards = said(doc(line=2.75, books=[BOOK]), "Is there a better line elsewhere?")
    assert "BetRivers lists 2.25" in text and "easiest Over line listed is 2.25 on BetRivers, against 2.75" in text and not re.search(r"2\.[28]\b", text), text
    assert cards[0]["big"] == "Over 2.25" and ["BetRivers", "2.25"] in cards[0]["rows"]
    assert said(doc(line=2.75, moved_from=2.25), "Did the line move?")[0] == "The Underdog line moved from 2.25 to 2.75."
    assert said(doc(line=3.0, moved_from=2.75), "Did the line move?")[1][0]["big"] == "2.75 → 3"
    assert genie.sure("how often did it go over 2.75", "Shots", 2.75, "soccer", "") == (["history"], "over")
    assert genie.sure("how often did it go over 2.8", "Shots", 2.75, "soccer", "") is None        # another line is no question about this one


# ---------------------------------------------------------------- a list that can miss games (truth-1231)

def test_a_list_that_can_miss_games_is_not_called_the_last_results():
    d = doc(sport="nfl", history={"tally": {"n": 9, "over": 1, "under": 8, "push": 0}, "avg": 0.1, "series": []})
    assert "1 of the last 9 results went Over 38.5" in said(d, "how often did it hit?", topics=["history"])[0]
    d["record"] = dict(d["record"], history_part=True)
    text, cards = said(d, "how often did it hit?", topics=["history"])
    assert "1 of 9 results went Over 38.5" in text and cards[0]["small"].startswith("results went Over 38.5")


# ---------------------------------------------------------------- fewer games saved than asked for

LATEST = "Only the latest {} results are counted in this answer."


@pytest.mark.parametrize("q", ["how often did it hit in the last 30 games", "last 50", "past 60 games", "how often in the last 100 games?", "last 100 matches", "past hundred games", "last 30?", "L30"])
@pytest.mark.parametrize("matching", [{"n": 68, "since": "2026-01-02"}, None])
def test_the_latest_twenty_are_not_all_there_are(q, matching):
    """the card is sent the latest 20; its own "Matching games 68" stands beside the answer"""
    d = doc(history={"tally": {"n": 10, "over": 6, "under": 4, "push": 0}, "avg": 40, "series": [{"value": v} for v in [40, 41, 30, 42, 31] * 4], **({"matching": matching} if matching else {})})
    text, cards = said(d, q, topics=["history"])
    assert "12 of the last 20 results went Over 38.5" in text and LATEST.format(20) in text and "saved on this card" not in text, text
    assert cards[0]["big"] == "12 of 20" and LATEST.format(20) in cards[0]["small"] and "saved on this card" not in cards[0]["small"] and len(cards[0]["bars"]) == 20
    assert genie.sure(q, "Kills", 38.5, "cs2", "B") == (["history"], None)      # known without help, so no panel of permission


def test_only_what_is_saved_is_called_saved():
    one = {"tally": {"n": 1, "over": 1, "under": 0, "push": 0}, "avg": 40, "matching": {"n": 3}}
    assert "Only the latest result is counted in this answer." in said(doc(history=one), "last 5", topics=["history"])[0]
    ten = {"tally": {"n": 10, "over": 6, "under": 4, "push": 0}, "avg": 40}
    twenty, twelve = [{"value": v} for v in [40, 30] * 10], [{"value": v} for v in [40, 30] * 6]
    for history, n, latest in ((dict(ten, series=twenty, matching={"n": 20}), 20, False),        # twenty saved, twenty listed
                               (dict(ten, series=twelve, matching={"n": 12}), 12, False), (dict(ten, series=twelve, matching={"n": 13}), 12, True),
                               (dict(ten, series=None, matching={"n": 68}), 10, True),            # CS2: the tally, without a list that repeats it
                               ({"tally": {"n": 7, "over": 4, "under": 3, "push": 0}, "avg": 40}, 7, False),
                               ({"tally": {"n": 7, "over": 4, "under": 3, "push": 0}, "avg": 40, "matching": {"n": 9}}, 7, True)):
        text = said(doc(history=history), "last 30 games", topics=["history"])[0]
        assert (LATEST.format(n) in text) is latest and (f"Only {n} results are saved on this card." in text) is not latest, (history, text)


@pytest.mark.parametrize("q", ["last 5?", "how often in the last 5?", "last 5 games!", "L5?"])
def test_a_question_mark_does_not_hide_the_number(q):
    assert genie.asked_last(q) == 5


@pytest.mark.parametrize("q", ["how often does he go past 60", "how often did he go past 100 yards", "how often past 60 yards", "how often does he get past 25"])
def test_past_an_amount_is_not_so_many_games(q):
    assert genie.asked_last(q) is None and genie.sure(q, "Rush Yards", 60.5, "nfl", "") is None


def test_fewer_results_than_asked_are_counted_and_said():
    ser = [{"value": v} for v in (40, 30, 42, 31, 44, 45, 30, 31, 32, 38.5, 50, 51)]
    d = doc(history={"tally": {"over": 4, "under": 5, "push": 1, "n": 10}, "avg": 36.4, "series": ser})
    for q in ("how often in the past 15", "last 20 games"):
        text, cards = said(d, q, topics=["history"])
        assert "6 of the last 12 results went Over 38.5" in text and "Only 12 results are saved on this card." in text and not re.search(r"\b(?:15|20)\b", text), text
        assert cards[0]["big"] == "6 of 12" and "Only 12 results are saved on this card" in cards[0]["small"] and len(cards[0]["bars"]) == 12
    for q in ("last 12 games", "last 5", "how often did it hit"):
        text, cards = said(d, q, topics=["history"])
        assert "saved on this card" not in text + cards[0]["small"], text
    for ser in (None, ser[:7]):                                              # a tally without its results still says how many it counted
        text, cards = said(doc(history={"tally": {"over": 4, "under": 5, "push": 1, "n": 10}, "avg": 36.4, **({"series": ser} if ser else {})}), "last 15", topics=["history"])
        assert "4 of the last 10 results" in text and LATEST.format(10) in text and LATEST.format(10) in cards[0]["small"], text         # the tally never counts more than ten
    ser = [{"value": 40}]
    one = doc(history={"tally": {"over": 1, "under": 0, "push": 0, "n": 1}, "avg": 40, "series": ser[:1]})
    assert "Only 1 result is saved on this card." in said(one, "last 5", topics=["history"])[0]


# ---------------------------------------------------------------- what a unit is

@pytest.mark.parametrize("q", ["what is a unit", "What's a unit?", "whats a unit", "what is 1 unit", "what is 1u", "how much is a unit", "explain a unit", "what does unit mean", "what are units",
                               "what does 1U mean?", "define unit", "how do units work", "can you explain what a unit is", "how big is a unit", "what is a betting unit", "what do you mean by unit",
                               "what do u mean by a unit", "what does a unit mean here", "what does the U mean", "what is a unit bet", "what is a u"])
def test_what_a_unit_is(q):
    assert genie.sure(q, "Kills", 38.5, "cs2", "B") == (["unit"], None)
    for topics in (None, ["grade"]):                                             # also when the question came sorted by someone else
        text, cards = said(DOC, q, topics=topics)
        assert "A unit is a fixed share of the money someone has set aside for picks." in text and cards == []             # said, no card of numbers
        assert not re.search(r"\d|%|should|recommend|bet\b", text), text            # no size, no advice, no number of this line


@pytest.mark.parametrize("q", ["what do u mean", "how do u work", "what are u", "what is u", "can u explain", "how much is u"])
def test_u_alone_is_you(q):
    assert genie.sure(q, "Kills", 38.5, "cs2", "B") is None
    out = genie.answer(DOC, q, "over", None)
    assert not out["matched"] and "A unit is" not in " ".join(out["sentences"])            # the help text: no question of the day is used
    assert "A unit is" not in " ".join(genie.answer(DOC, q, "over", ["pick"])["sentences"])    # and what Google picked stands


@pytest.mark.parametrize("q", ["how many units", "why 1 unit", "how many units on this", "explain the units", "how much is the unit bet"])
def test_a_question_about_this_stake_stays_one(q):
    known = genie.sure(q, "Kills", 38.5, "cs2", "B")
    assert (known is None or known[0] == ["grade"]) and "A unit is" not in " ".join(genie.answer(DOC, q, "over", ["grade"])["sentences"])


# ---------------------------------------------------------------- every stat name the boards print

def printed():
    """{(sport, label, stat key)} of our own tables: what the feeds call a market and what the boards print"""
    out = set()
    for table in (markets.PP, offers.PP_MARKETS, expansion_offers.PP_MARKETS):
        out |= {({"basketball": "nba", "football": "nfl"}.get(s, s), label, key) for s, d in table.items() for label, key in d.items()}
    out |= {("nfl", label, key) for label, key in listed.PP_EXTRA.items()}
    out |= {("nba", label, key) for key, label in nba_observed.LABELS.items()}
    out |= {(s, label, key) for s, d in prop_lines_all.LABELS.items() for key, label in d.items()}
    # as the live boards of 2026-12-25 print them, from the feeds' own words
    out |= {("nfl", label, "pp_x") for label in ("INT (Combo)", "FG Made (Combo)", "Longest FG Made Yds (Combo)", "Qtrs w/ 30+ Pass Yds", "Qtrs w/20+ Pass Yds", "Qtrs w/50+ Pass Yds", "Yards on 1st Rush",
                                                 "Punt Touchbacks (Combo)", "First FG Distance (Combo)", "Last FG Distance (Combo)", "Field Goal Yards (Combo)", "Shortest FG Made Yds (Combo)")}
    return sorted(out)


def test_the_card_knows_the_name_of_its_own_stat():
    names = printed()
    assert {"3-PT Made", "Shots On Target", "Pts+Rebs+Asts", "INT", "Goalie Saves"} <= {x[1] for x in names} and len(names) > 150
    asks = (("how often does {} go over", (["history"], "over")), ("what is the projection for {}", (["projection"], None)))
    bad = [(s, label, q) for s, label, _ in names for q, want in asks if genie.sure(q.format(label), label, 24.5, s, "") != want]
    assert not bad, bad


PLAIN = ("Should I take it?", "How often did this line hit?", "What is the head-to-head?", "Is there a better line elsewhere?", "What is the projection?", "will this hit", "Will this hit?", "did he hit it", "last 10",
         "how often in the past 15", "should I take the under", "what time do they play", "How much should I put on it?", "chance of the under", "is it more likely to hit", "can i cash out", "is he likely to play tonight")


def test_the_name_of_a_stat_changes_no_other_question():
    """a Hits card: "will this hit" is about the chance"""
    bad = [(label, q) for s, label, _ in printed() for q in PLAIN for line in (15.0, 24.5) if genie.sure(q, label, line, s, "") != genie.sure(q, "Kills", 24.5, "cs2", "")]
    assert not bad, bad


@pytest.mark.parametrize("name", ["lewis dunk", "target", "punt"])
def test_a_name_is_not_taken_for_a_stat(name):
    assert ask.read(f"{name} shots", "board")["names"] == [{"text": name, "out": False}]


@pytest.mark.parametrize("q, stat", [("how many points does he average", "Rebounds"), ("how often does he go over in shots on target", "Shots"), ("projection for receiving yards", "Rush+Rec Yards"),
                                     ("projection for rebounds", "3-PT Made"), ("how often over 3 threes", "3-PT Made")])
def test_another_stat_or_number_is_still_not_this_card(q, stat):
    assert genie.sure(q, stat, 2.5, "nba", "") is None


def test_board_and_auto_build_read_every_printed_name():
    bad = []
    for sport, label, _ in printed():
        for surface in ask.SURFACES:
            r = ask.read(f"{label} overs", surface)
            if not r["sure"] or r["names"] or not (r["command"] or {}).get("stats") or r["command"].get("side") != "over":
                bad.append((sport, label, surface, r))
    assert not bad, bad


@pytest.mark.parametrize("surface", ask.SURFACES)
def test_goals_allowed_keeps_the_goalie_name_and_stat_separate(surface):
    r = ask.read("NHL Avery North Goals Allowed unders", surface)
    assert r["sure"] and not r["unknown"] and r["names"] == [{"text": "avery north", "out": False}]
    assert r["command"] == {"sports": ["nhl"], "stats": ["goals allowed"], "side": "under"}
    assert ask.from_google(r, surface)["command"] == r["command"]
    assert ask.read("NHL goals overs", surface)["command"]["stats"] == ["goals"]
    assert ask.read("NHL goals+assists overs", surface)["command"]["stats"] == ["goals+assists"]


def _stat_matcher():
    hub = (ROOT / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    return "const fold=s=>String(s).toLowerCase();\n" + hub[hub.index("  const STAT_WORD={"):hub.index("  const statTest=stats=>")]


@pytest.mark.skipif(not shutil.which("node"), reason="node")
def test_the_page_finds_the_market_of_every_printed_name():
    rows = [(key, label, ask.read(f"{label} overs")["command"]["stats"]) for _, label, key in printed()]
    js = _stat_matcher()
    js += f"console.log(JSON.stringify({json.dumps(rows)}.filter(([k,l,c])=>!c.some(w=>statFits({{sport:'x',market:{{stat:k,stat_label:l}}}},w)))))"
    assert json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, encoding="utf-8", check=True).stdout) == []


@pytest.mark.skipif(not shutil.which("node"), reason="node")
def test_goals_allowed_and_goals_never_select_each_other():
    rows = [("goals", "Goals"), ("goals_allowed", "Goals Allowed"), ("shots_on_goal", "Shots on Goal")]
    stats = [ask.read(f"NHL {label} overs")["command"]["stats"] for _, label in rows]
    js = _stat_matcher() + f"const rows={json.dumps(rows)}, stats={json.dumps(stats)};\n" + """
console.log(JSON.stringify(stats.map(words => rows.filter(([stat, stat_label]) =>
    words.some(w => statFits({sport:'nhl', market:{stat, stat_label}}, w))).map(([stat]) => stat))));
"""
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, encoding="utf-8", check=True)
    assert json.loads(out.stdout) == [[key] for key, _ in rows]


# ---------------------------------------------------------------- a start in the member's own time

@pytest.mark.skipif(not shutil.which("node"), reason="node")
@pytest.mark.parametrize("zone, want", [("America/Chicago", "Wed 12:00 PM"), ("Asia/Tokyo", "Thu 3:00 AM")])
def test_a_start_in_a_sentence_becomes_local_words(zone, want):
    import os
    up = (ROOT / "web" / "upgrade.js").read_text(encoding="utf-8")
    fn = next(x for x in up.splitlines() if x.lstrip().startswith("const localSay = "))
    text = [said(DOC, "When does it start?")[0], "s1mple at 38.5 Over 61.2%."]
    js = fn + f"\nconsole.log(JSON.stringify({json.dumps(text)}.map(localSay)))"
    run = subprocess.run(["node", "-e", js], capture_output=True, text=True, encoding="utf-8", check=True, env={**os.environ, "TZ": zone, "LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8"})
    got = [x.replace("\u202f", " ") for x in json.loads(run.stdout)]
    assert got == [f"A vs B starts {want}.", text[1]]
