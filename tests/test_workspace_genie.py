"""SCOUT_GENIE: payload-grounded questions in the research drawer. Flag off = the unknown-route answer and no feature key; flag on =
answers from the line payload only, every number checked against it, a per-member daily cap, nothing written outside genie.db."""
import ast
import json
from pathlib import Path

import pytest

import server
import workspace_api
import workspace_genie as genie
from tests.test_workspace_api import env, get, post, call, API  # noqa: F401  (env is the shared HTTP fixture)

ROOT = Path(workspace_api.__file__).parent


@pytest.fixture
def genv(env, monkeypatch):
    monkeypatch.setattr(server.hltv, "recent_series", lambda *a, **k: [])
    genie.reset()
    yield env
    genie.reset()


def body(env, who="vargo", book="underdog", **kw):
    x = env.by(who, book)
    d = {"book": book, "id": str(x["id"]), "side": "over", "question": "What is the projection?"}
    d.update(kw)
    return x, d


# ---- unit: the composer and the number check

DOC = {"record": {"sport": "cs2", "key": "k", "player": {"name": "s1mple"}, "market": {"stat_label": "Kills", "period_label": "Maps 1-2"},
                  "offer": {"platform": "underdog", "platform_label": "Underdog", "offer_id": "7", "line": 38.5, "moved_from": 36.5},
                  "scout": {"side": "over", "p_over": 0.6123, "p_under": None, "projection": 40.26, "grade": "B+", "units": 1.0,
                            "stake_reason": "Cap 2 units on Maps 1-2", "hold": None},
                  "event": {"label": "A vs B", "start_utc": "2026-11-04T18:00:00Z"}, "history": {"l10": {"over": 6, "under": 3, "push": 1, "n": 10}}},
       "history": {"tally": {"over": 6, "under": 3, "push": 1, "n": 10}, "avg": 39.44},
       "h2h": {"opponent": "B", "n": 3, "over": 2, "under": 1, "avg": 41.0},
       "books": [{"platform": "prizepicks", "platform_label": "PrizePicks", "row_id": "9", "line": 37.5, "line_type": "standard",
                  "over": {"offered": True}, "under": {"offered": True}}],
       "market": {"available": True, "p_over": 0.48, "p_under": 0.52, "source": "Underdog prices, margin removed"},
       "context": {"rows": [{"label": "Kills per round", "value": 0.81}, {"label": "Rating", "value": 1.12}]}}


def test_every_topic_answers_from_the_payload_with_checked_numbers():
    asks = {"Should I take it?": "B+ Over", "What is the projection?": "40.3", "What is the chance?": "61.2%",
            "Why this grade and stake?": "1U", "How often did this line hit?": "6 of the last 10", "What is the head-to-head?": "2 of 3",
            "Is there a better line elsewhere?": "PrizePicks lists 37.5", "What does the market say?": "Over 48.0%",
            "Did the line move?": "from 36.5 to 38.5", "What is his kills per round?": "Kills per round: 0.81", "When does it start?": "2026-11-04T18:00:00Z"}
    for q, want in asks.items():
        out = genie.answer(DOC, q, "over")
        assert out["matched"] and out["removed_numbers"] == 0, q
        assert want in " ".join(out["sentences"]), (q, out)


def test_a_number_not_in_the_payload_is_removed():
    allowed = genie.allowed_numbers(DOC)
    kept, removed = genie.verify(["Projection 40.3.", "He will get 55 kills.", "s1mple at 38.5 Over 61.2%."], allowed)
    assert kept == ["Projection 40.3.", "s1mple at 38.5 Over 61.2%."] and removed == 1


def test_wording_rules_lean_held_push_and_no_hedge_lines():
    doc = json.loads(json.dumps(DOC))
    doc["record"]["scout"].update(grade=None, units=0)
    assert "Lean Over" in " ".join(genie.answer(doc, "should I play it", "over")["sentences"])
    doc["record"]["scout"]["hold"] = True
    doc["record"]["sport"] = "nba"
    assert "Model estimate Over" in " ".join(genie.answer(doc, "which side", "over")["sentences"])
    doc["record"]["scout"]["p_push"] = 0.05
    assert "a push is not a win" in " ".join(genie.answer(doc, "chance", "over")["sentences"])
    text = " ".join(" ".join(genie.answer(DOC, q, "over")["sentences"]) for q, _ in genie.TOPICS) + genie.HELP
    for banned in ("financial advice", "not betting", "bet placement", "place a bet", "ROI", "return", "might", "unsure", "No bet"):
        assert banned.lower() not in text.lower()


def test_asking_the_other_side_names_scouts_side_in_one_plain_sentence():
    """Review 2026-11-04: 'Grader's read on Underdog 30.5 is Grader side is Under.' Now one sentence, both topics."""
    doc = json.loads(json.dumps(DOC))
    doc["record"]["scout"].update(side="under", p_under=0.58, p_over=None, grade="B")
    pick = genie.answer(doc, "should I take the over?", "over")["sentences"]
    assert pick[0] == "Grader's side on Underdog 38.5 is Under, not Over."
    grade = genie.answer(doc, "why this grade?", "over")["sentences"]
    assert grade[0] == "Grader's side is Under, not Over."
    text = " ".join(pick + grade)
    assert "is Grader side" not in text and "read is Grader" not in text
    assert genie.answer(doc, "should I take the under?", "under")["sentences"][0] == "Grader's read on Underdog 38.5 is B Under."


def test_nothing_checked_returns_the_help_text_free_never_a_status_line(monkeypatch):
    """Review 2026-11-04: an all-removed answer said 'could not be checked' (a status line) and still used a question."""
    monkeypatch.setattr(genie, "verify", lambda said, allowed: ([], len(said)))
    out = genie.answer(DOC, "What is the projection?", "over")
    assert out["sentences"] == [genie.HELP] and out["matched"] is False and out["removed_numbers"] == 1
    assert "could not be checked" not in " ".join(out["sentences"])


def test_unmatched_question_gets_help_and_no_charge():
    out = genie.answer(DOC, "tell me a joke", "over")
    assert not out["matched"] and out["sentences"] == [genie.HELP]


def test_the_module_imports_no_sport_code():
    tree = ast.parse((ROOT / "workspace_genie.py").read_text(encoding="utf-8"))
    names = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | \
            {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not [m for m in names if m.split(".")[0] in ("sports", "lol", "picklog", "grader", "gradecore")]


def test_daily_cap_is_atomic_per_member_and_day(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_GENIE_DAILY", "2")
    try:
        assert genie.reserve(tmp_path, "m1", "2026-11-04")[0] and genie.reserve(tmp_path, "m1", "2026-11-04")[0]
        ok, q = genie.reserve(tmp_path, "m1", "2026-11-04")
        assert not ok and q["remaining_questions"] == 0 and q["questions_used"] == 2
        assert genie.reserve(tmp_path, "m2", "2026-11-04")[0] and genie.reserve(tmp_path, "m1", "2026-11-05")[0]
        genie.reserve(tmp_path, "m3", "2026-11-20")                      # a new day prunes days older than a week
        assert genie.quota(tmp_path, "m1", "2026-11-04")["questions_used"] == 0
    finally:
        genie.reset()


# ---- HTTP: flag off

def test_flag_off_is_the_unknown_route_answer(genv, monkeypatch):
    monkeypatch.delenv("SCOUT_GENIE", raising=False)
    _, d = body(genv)
    assert post(genv, "genie", d) == post(genv, "no-such-route", d) == (403, {"error": "forbidden"})
    assert get(genv, "genie") == get(genv, "no-such-route") == (404, {"error": "not found"})
    st, me = get(genv, "me")
    assert st == 200 and "genie" not in me["features"]
    assert not (genv.tmp / "genie.db").exists()


def test_flag_off_drawer_code_is_gated_on_the_feature():
    js = (ROOT / "web" / "upgrade.js").read_text(encoding="utf-8")
    assert "${R.me?.features?.genie ? askHtml(rec) : \"\"}<div class=\"u-genie\">" in js


# ---- HTTP: flag on

def test_flag_on_answers_from_the_line_and_charges_the_cap(genv, monkeypatch):
    monkeypatch.setenv("SCOUT_GENIE", "1")
    monkeypatch.setenv("SCOUT_GENIE_DAILY", "2")
    st, me = get(genv, "me")
    assert st == 200 and me["features"]["genie"] is True
    x, d = body(genv)
    st, line = get(genv, f"line?book=underdog&id={x['id']}")
    assert st == 200
    st, out = post(genv, "genie", d)
    assert st == 200 and out["matched"] and out["removed_numbers"] == 0 and out["quota"]["questions_used"] == 1
    allowed = genie.allowed_numbers(line)
    assert all(genie.verify([s], allowed)[1] == 0 for s in out["sentences"])
    st, out = post(genv, "genie", dict(d, question="what's the weather"))     # unmatched: free
    assert st == 200 and not out["matched"] and out["quota"]["questions_used"] == 1
    assert post(genv, "genie", dict(d, question="How often did this line hit?"))[0] == 200
    st, out = post(genv, "genie", d)
    assert st == 429 and out["error"] == "daily_limit_reached" and out["quota"]["remaining_questions"] == 0
    assert post(genv, "genie", d, user="u2")[0] == 200                         # the cap is per member
    st, q = get(genv, "genie")
    assert st == 200 and q["quota"]["questions_used"] == 2


def test_flag_on_refusals(genv, monkeypatch):
    monkeypatch.setenv("SCOUT_GENIE", "1")
    x, d = body(genv)
    assert post(genv, "genie", dict(d, id="not-on-board"))[0] == 404
    assert post(genv, "genie", dict(d, side="push"))[0] == 400
    assert post(genv, "genie", dict(d, question=""))[0] == 400
    assert post(genv, "genie", dict(d, question="x" * 301))[0] == 413
    assert post(genv, "genie", dict(d, revision="stale-rev"))[0] == 409
    assert post(genv, "genie", d, user=None) == (403, {"error": "forbidden"})      # signed out: the gate's unknown-route answer
    assert call(genv, "POST", API + "genie", b"x" * 5000)[0] == 413


def test_flag_on_per_minute_limit(genv, monkeypatch):
    monkeypatch.setenv("SCOUT_GENIE", "1")
    _, d = body(genv)
    codes = [post(genv, "genie", dict(d, question="tell me something"))[0] for _ in range(genie.PER_MIN + 1)]
    assert codes[:genie.PER_MIN] == [200] * genie.PER_MIN and codes[-1] == 429


def test_flag_on_writes_no_forecast_or_grade(genv, monkeypatch):
    monkeypatch.setenv("SCOUT_GENIE", "1")
    x, d = body(genv)
    before = get(genv, f"line?book=underdog&id={x['id']}")[1]
    for q in ("projection", "grade", "chance", "hit", "market"):
        assert post(genv, "genie", dict(d, question=q))[0] == 200
    workspace_api._PRIVATE.clear()
    after = get(genv, f"line?book=underdog&id={x['id']}")[1]
    assert before["record"]["scout"] == after["record"]["scout"] and before["forecast"] == after["forecast"]


def test_v3_answers_state_no_bo3_number_and_v3_off_is_unchanged(genv, monkeypatch):
    """v3 HLTV only (owner 2026-11-20; v3_hltv.scrub): on a v3 request the stats answer reads the HLTV rows only, never the saved grader
    inputs (BO3.gg / merged: rating, KAST, ADR...). v3 off: the answer is as before."""
    monkeypatch.setenv("SCOUT_GENIE", "1")
    monkeypatch.setenv("SCOUT_GENIE_DAILY", "50")
    x, d = body(genv, question="What are his stats? rating kast adr kpr")
    st, line = get(genv, f"line?book=underdog&id={x['id']}")
    saved = [r for r in line["context"]["rows"] if r.get("group") == "Saved with this forecast"]
    assert st == 200 and saved, line["context"]
    st, off = post(genv, "genie", d)
    assert st == 200 and any(r["label"] in " ".join(off["sentences"]) for r in saved), off
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    st, on = post(genv, "genie", d)
    assert st == 200 and not any(r["label"] + ":" in " ".join(on["sentences"]) for r in saved), on


# ---- a plain question: known here, answered with a card

@pytest.mark.parametrize("q, want", [
    ("How many times has he cleared", (["history"], "over")), ("Will this hit?", (["chance"], None)), ("should I take the under", (["pick"], "under")),
    ("how do they do vs the Raiders", (["h2h"], None)), ("how many kills will he get tonight", (["projection"], None)), ("how many catches will he get tonight", None), ("what time do they play", (["start"], None)),
    ("What did they average over the last few games?", (["history"], None)), ("how often did it go over", (["history"], "over")), ("How much should I put on it?", (["grade"], None)),
    ("how many kills will he get", (["projection"], None)), ("chance of the under", (["chance"], "under")), ("last 10", (["history"], None)),
    # one word these rules do not know, and nothing is assumed
    ("are they hurt", None), ("wats up with this one", None), ("minutes lately?", None), ("will he hit if Smith is out", None), ("how many times has he not cleared", None),
    ("did he ever fail to clear it", None), ("how often does he clear 25", None), ("how many games did he clear 20 in", None), ("how many has he had against zone", None),
    ("what are the chances they win", None), ("is he likely to play tonight", None), ("how many shots will the opponent take tonight", None),
    ("how has he done lately and against this team", None), ("whats his rating and last 10", None), ("can i cash out", None), ("how do units work", (["unit"], None)),
    ("how many assists did he average", None), ("", None), ("?!", None)])
def test_a_plain_question_is_known_without_help(q, want):
    assert genie.sure(q, "Kills", 38.5, "nfl", "LV") == want


def test_a_plain_question_is_never_read_wrongly():
    """the 92 ways members ask: where these rules answer alone, a careful person chose the same topic. "clears it" is the Over by itself."""
    rows = json.loads((Path(__file__).parent / "fixtures" / "genie_questions.json").read_text(encoding="utf-8"))["questions"]
    known = [(r, genie.sure(r["q"], "Kills", 38.5)) for r in rows]
    for r, got in known:
        if got:
            assert set(r["topics"]) <= set(got[0]) <= set(r["topics"]) | set(r["also"]) and r["topics"], (r["q"], got)
            assert got[1] == r["side"] or got[1] == "over" and "clear" in r["q"].lower() and r["side"] is None, (r["q"], got)
    assert sum(1 for _, got in known if got) >= 10


CARD_DOCS = {
    "graded": {}, "lean": {"grade": "Lean", "units": 0}, "held": {"hold": {"reason": "Too few games.", "short": "Held"}}, "withheld": {"chance_withheld": "x"},
    "no side": {"side": None, "grade": None, "units": None}, "no letter": {"grade": None, "units": None},
    "not offered": {"offer_fact": {"actionable": False, "label": "Model: Under 88.2% \u00b7 only Over offered"}},
    "other line": {"hold": {"short": "Graded at 38.5", "reason": "Graded at 38.5."}, "std": True}}


@pytest.mark.parametrize("name", CARD_DOCS)
@pytest.mark.parametrize("side", ["over", "under"])
def test_every_card_keeps_the_answers_rules(name, side):
    """each number on a card is one of this line's; a line held, not offered or without a letter shows no letter, stake or chance"""
    ser = [{"value": v} for v in (40, 41, 42, 43, 44, 45, 30, 31, 32, 38.5)]
    doc = dict(DOC, record=dict(DOC["record"], scout=dict(DOC["record"]["scout"], **CARD_DOCS[name])),
               history={"tally": {"over": 6, "under": 3, "push": 1, "n": 10}, "avg": 38.7, "series": ser})
    allowed = genie.allowed_numbers(doc)
    for topic, _ in genie.TOPICS:
        for c in genie.answer(doc, "rating", side, [topic])["cards"]:
            if "say" in c:
                assert genie.verify(c["say"], allowed)[1] == 0
                continue
            shown = [str(c.get("big") or ""), str(c.get("small") or "")] + [str(x) for r in c.get("rows") or [] for x in r] + [str(v) for v, _ in c.get("bars") or []]
            assert genie.verify([" ".join(shown)], allowed)[1] == 0, (topic, c)
            if name not in ("graded", "lean"):
                assert topic not in ("pick", "grade", "chance"), (topic, c)
                assert not {"Chance", "Stake"} & {r[0] for r in c.get("rows") or []}, (topic, c)
            if topic in ("pick", "grade") and name == "lean":
                assert c["big"] == "Lean Over 38.5"


def test_the_cards_hold_only_checked_numbers():
    def card(topic, side="over", **kw):
        return genie.answer(dict(DOC, **kw), "x", side, [topic])["cards"]
    ser = [{"value": v} for v in (40, 41, 42, 43, 44, 45, 30, 31, 32, 38.5)]
    c = card("history", history={"tally": {"over": 6, "under": 3, "push": 1, "n": 10}, "avg": 38.7, "series": ser})[0]
    assert c["big"] == "6 of 10" and c["small"] == "latest results went Over 38.5" and c["rows"] == [["Average", "38.7"], ["Pushed", "1"]]
    assert c["bars"][0] == [38.5, None] and c["bars"][-1] == [40, "hit"] and card("history", "under", history={"tally": {"over": 6, "under": 3, "push": 1, "n": 10}, "series": ser})[0]["bars"][-1] == [40, "miss"] and len(c["bars"]) == 10
    assert "bars" not in card("history", history={"tally": {"over": 6, "under": 3, "push": 1, "n": 10}, "series": ser[:9]})[0]      # not the results it counts
    assert card("pick")[0]["big"] == "B+ Over 38.5" and card("pick", "under")[0]["small"] == "Grader’s side is the Over, not the Under"
    assert card("h2h", "under")[0]["big"] == "1 of 3" and card("chance")[0]["big"] == "61.2%" and card("chance", "under") == []
    b = card("books")[0]
    assert b["big"] == "Over 37.5" and b["small"] == "best Over line listed, on PrizePicks"
    held = dict(DOC["record"], scout=dict(DOC["record"]["scout"], hold={"reason": "Too few games.", "short": "Held"}))
    assert card("pick", record=held) == [] and card("grade", record=held) == []


def test_a_ladder_has_one_main_line():
    rungs = [{"platform": "poly", "platform_label": "Poly", "row_id": str(i), "line": x, "line_type": None, "over": -900, "under": 500} for i, x in enumerate((1.5, 20.5, 37.5, 60.5))]
    out = genie.answer(dict(DOC, books=rungs), "x", "over", ["books"])
    assert "easiest Over line listed is 37.5 on Poly" in " ".join(out["sentences"]) and out["cards"][0]["rows"] == [["Poly", "37.5"]]


def test_the_stat_list_comes_only_when_asked():
    out = genie.answer(DOC, "how many times cleared", "over", ["history", "stats"])
    assert "Rating" not in " ".join(out["sentences"]) and [c["topic"] for c in out["cards"]] == ["history"]
    assert "Rating" in " ".join(genie.answer(DOC, "rating and history", "over", ["history", "stats"])["sentences"])
    assert "Rating" in " ".join(genie.answer(DOC, "what are his stats and last 10", "over", ["history", "stats"])["sentences"])


@pytest.mark.parametrize("q", ["How good is he", "How good is he?", "Is he good?", "Is he any good", "How good is this player?", "How has he been playing?"])
def test_how_good_is_he_answers_with_stats_and_recent_results(q):
    assert genie.sure(q, "Headshots", 15.5, "cs2", "Opp") == (["stats", "history"], None)
    assert genie.topics_of(q) == ["stats", "history"]
    out = genie.answer(DOC, q, "over")
    text = " ".join(out["sentences"])
    assert out["matched"] and out["topics"] == ["stats", "history"]
    assert [c["topic"] for c in out["cards"]] == ["stats", "history"]
    assert "Rating: 1.12" in text and "6 of the last 10" in text and "Grader's read" not in text


def test_player_quality_does_not_steal_pick_or_qualified_questions():
    assert genie.sure("is this a good pick?", "Headshots", 15.5, "cs2", "Opp") == (["pick"], None)
    assert genie.sure("is the over any good", "Headshots", 15.5, "cs2", "Opp") is None
    assert genie.sure("how good is he at home", "Points", 25.5, "nba", "NYK") is None
    assert genie.sure("how good is he against Boston", "Points", 25.5, "nba", "NYK") is None


def test_stat_rows_prefer_player_averages_over_matchup_metadata():
    doc = dict(DOC, context={"rows": [
        {"label": "Position", "value": "PG", "group": "Matchup"},
        {"label": "Opponent", "value": "NYK", "group": "Matchup"},
        {"label": "Teammates out", "value": 3, "group": "Matchup"},
        {"label": "Player A", "value": "Out", "group": "Matchup"},
        {"label": "Player B", "value": "Out", "group": "Matchup"},
        {"label": "Player C", "value": "Out", "group": "Matchup"},
        {"label": "Points, L5", "value": 24.2, "group": "Averages"},
        {"label": "Points, L10", "value": 22.8, "group": "Averages"},
    ]})
    out = genie.answer(doc, "How good is he", "over")
    assert out["cards"][0]["rows"] == [["Points, L5", "24.2"], ["Points, L10", "22.8"]]
    pos = genie.answer(doc, "what is his position", "over", ["stats"])
    assert pos["cards"][0]["rows"] == [["Position", "PG"]]


@pytest.mark.parametrize("q", ["chance of the other side", "how often does the other side hit", "how many points will the other team get", "what is the projection for the other team",
                               "will the other player hit", "will the team cover", "will they cover", "will the game go over", "is he expected to play tonight", "is he projected to start",
                               "what are the chances he gets ten", "chance he hits five", "what was the projection last game", "against the spread", "vs the zone", "against the bench",
                               "vs last year", "vs his average", "against lebron", "will he hit against boston injured", "how often does he hit when he starts", "how often does he hit with him",
                               "did he hit last game", "what time do the lines open", "how often does this grade hit", "how many assists will he get", "chance he gets 30"])
def test_a_question_about_something_else_is_not_answered_here(q):
    """found by the independent check of 2026-12-25: each of these got this player's own number"""
    assert genie.sure(q, "Points", 25.5, "nba", "NYK") is None


@pytest.mark.parametrize("q, want", [("chance of less", (["chance"], "under")), ("how often does he get less", (["history"], "under")), ("should i take more", (["pick"], "over")),
                                     ("over last 5 games average", (["history"], None)), ("average over recent games", (["history"], None)), ("how does he do against the knicks", (["h2h"], None)),
                                     ("will he go over 25.5", (["chance"], "over")), ("how many points will he get", (["projection"], None))])
def test_more_is_over_and_less_is_under(q, want):
    assert genie.sure(q, "Points", 25.5, "nba", "NYK") == want


@pytest.mark.parametrize("q, stat, known", [("how many goals will he get", "Goalie Saves", False), ("how many assists will he get", "Kills + Assists", False),
                                            ("how many assists will he get", "Shots Assisted", False), ("how many yards will he get", "Rushing Yards", True),
                                            ("how many threes will he hit", "3-Pointers Made", True)])
def test_only_this_cards_whole_stat(q, stat, known):
    assert (genie.sure(q, stat) == (["projection"], None)) is known


def test_the_chance_is_the_one_every_surface_prints():
    """a record that prints the chance without pushes (NBA whole line): the card and the sentence say that number, as the header does"""
    sc = dict(DOC["record"]["scout"], side="over", p_over=.55, p_under=.35, p_push=.10, shown={"basis": "excl_push", "p_over": .6111, "p_under": .3889, "p_side": .6111, "p_push": .10})
    doc = dict(DOC, record=dict(DOC["record"], scout=sc))
    out = genie.answer(doc, "chance", "over", ["chance"])
    assert out["cards"][0]["big"] == "61.1%" and "61.1%" in out["sentences"][0] and "55.0%" not in " ".join(out["sentences"])
    assert ["Chance", "61.1%"] in genie.answer(doc, "x", "over", ["pick"])["cards"][0]["rows"]


def test_the_best_line_does_not_depend_on_the_order():
    def books(rows, side="over"):
        lab = [{"platform": "p", "platform_label": "Poly", "row_id": str(i), "line": x, "line_type": None, **o} for i, (x, o) in enumerate(rows)]
        return genie.answer(dict(DOC, books=lab), "x", side, ["books"])
    both, under = {"over": -110, "under": -110}, {"over": None, "under": -110}
    for rows in ([(37.5, both), (39.5, both)], [(39.5, both), (37.5, both)], [(38.5, under), (37.5, both)]):
        assert books(rows)["cards"][0]["big"] == "Over 37.5" and "easiest Over line listed is 37.5" in " ".join(books(rows)["sentences"])
    assert books([(37.5, both), (39.5, both)], "under")["cards"][0]["big"] == "Under 39.5"
    said = " ".join(books([(1.5, both), (38.5, both), (60.5, both)])["sentences"])
    assert "No other book's main line is easier for the Over than 38.5" in said                       # 1.5 is on the list just before


def test_last_five_is_the_last_five():
    ser = [{"value": v} for v in (40, 30, 42, 31, 44, 45, 30, 31, 32, 38.5)]
    doc = dict(DOC, history={"tally": {"over": 4, "under": 5, "push": 1, "n": 10}, "avg": 36.4, "series": ser})
    c = genie.answer(doc, "last 5", "over", ["history"])["cards"][0]
    assert (c["big"], c["small"], c["rows"], len(c["bars"])) == ("3 of 5", "latest results went Over 38.5", [["Average", "37.4"]], 5)
    assert genie.answer(doc, "last 20", "over", ["history"])["cards"][0]["big"] == "4 of 10"          # only ten are saved, and it says ten


def test_three_topics_are_three_cards():
    assert [c["topic"] for c in genie.answer(DOC, "x", "over", ["chance", "history", "books"])["cards"]] == ["chance", "history", "books"]


@pytest.mark.parametrize("q, topic, side", [("is the under more likely", "chance", "under"), ("is the under more likely to hit", "chance", "under"), ("is it more likely to hit", "chance", None),
                                            ("is it less likely to hit tonight", "chance", None), ("does he hit less often", "history", None), ("does he hit more often", "history", None),
                                            ("average over time", "history", None)])
def test_a_comparing_word_names_no_side(q, topic, side):
    """second look of the independent check, 2026-12-25: "more likely" answered the Over on an Under card"""
    assert genie.sure(q, "Points", 25.5, "nba", "NYK") == ([topic], side)


@pytest.mark.parametrize("q", ["should i bet more on the under", "should i put more units on it"])
def test_more_money_is_not_the_over(q):
    got = genie.sure(q, "Points", 25.5, "nba", "NYK")
    assert got is None or got[1] == ("under" if "under" in q else None)


@pytest.mark.parametrize("q", ["h2h vs alcaraz", "h2h against lebron", "matchup against lebron", "what is the matchup vs the bench", "head to head vs the spread", "matchup vs his average"])
def test_h2h_with_another_name_is_not_answered_here(q):
    assert genie.sure(q, "Points", 25.5, "nba", "NYK") is None


@pytest.mark.parametrize("q", ["h2h", "h2h vs the knicks", "head to head", "matchup against new york", "h2h vs them"])
def test_h2h_with_this_opponent_is(q):
    assert genie.sure(q, "Points", 25.5, "nba", "NYK") == (["h2h"], None)


def test_the_cards_own_book_is_not_a_better_line():
    """live 2026-12-25: a Polymarket 1.5 card was told "best Over line listed: 0.5 on Polymarket", its own next rung"""
    both = {"over": -110, "under": -110}
    own = DOC["record"]["offer"]["platform"]
    row = lambda plat, x, i: {"platform": plat, "platform_label": plat.title(), "row_id": f"z{i}", "line": x, "line_type": "standard", **both}
    doc = dict(DOC, books=[row(own, 36.5, 1), row(own, 40.5, 2), row("betrivers", 38.5, 3)], market_books={}, extra_books=[])
    out = genie.answer(doc, "x", "over", ["books"])
    assert out["cards"][0]["small"] == "already the best Over line listed" and [r[0] for r in out["cards"][0]["rows"]] == ["Betrivers"]
    assert "easiest Over line listed" not in " ".join(out["sentences"])


def test_board_wide_questions_answer_from_verified_board_context():
    bc = {
        "team": "NAVI",
        "team_stat": "Maps 1-2 Kills",
        "team_players": [
            {"player": "b1t", "team": "NAVI", "sport": "CS2", "stat": "Maps 1-2 Kills", "side": "Under", "line": 31.5, "projection": 42.1, "avg": 41.0, "grade": "B", "chance": 0.594},
            {"player": "s1mple", "team": "NAVI", "sport": "CS2", "stat": "Maps 1-2 Kills", "side": "Over", "line": 38.5, "projection": 40.2, "avg": 39.5, "grade": "B+", "chance": 0.612},
        ],
        "team_top": [
            {"player": "s1mple", "team": "NAVI", "sport": "CS2", "stat": "Maps 1-2 Kills", "side": "Over", "line": 38.5, "grade": "B+", "chance": 0.612},
            {"player": "b1t", "team": "NAVI", "sport": "CS2", "stat": "Maps 1-2 Kills", "side": "Under", "line": 31.5, "grade": "B", "chance": 0.594},
        ],
        "match": "NAVI vs FaZe",
        "match_top": [
            {"player": "ropz", "team": "FaZe", "sport": "CS2", "stat": "Maps 1-2 Kills", "side": "Over", "line": 34.5, "grade": "A", "chance": 0.648},
            {"player": "s1mple", "team": "NAVI", "sport": "CS2", "stat": "Maps 1-2 Kills", "side": "Over", "line": 38.5, "grade": "B+", "chance": 0.612},
        ],
        "player_other": [
            {"player": "s1mple", "team": "NAVI", "sport": "CS2", "stat": "Maps 1-2 Headshots", "side": "Under", "line": 14.5, "grade": "B", "chance": 0.588},
        ],
        "board_scope": "the CS2 board",
        "multi_sport": False,
        "board_top": [
            {"player": "ZywOo", "team": "Vitality", "sport": "CS2", "stat": "Maps 1-2 Kills", "side": "Over", "line": 39.5, "grade": "A+", "chance": 0.675},
        ],
    }
    doc = dict(DOC, board_context=bc)
    team = genie.answer(doc, "Who's the best player on the team?", "over", topics=["team", "board_top"])
    assert team["matched"] and team["removed_numbers"] == 0 and team["topics"] == ["team"]
    assert len(team["cards"]) == 1 and team["cards"][0]["big"] == "b1t"
    assert "b1t leads NAVI" in team["sentences"][0] and "42.1" in team["sentences"][0]
    assert "Highest graded prop on NAVI: s1mple" in team["sentences"][-1]

    team_prop = genie.answer(doc, "Who has the best prop on this team?", "over", topics=["team"])
    assert team_prop["matched"] and team_prop["cards"][0]["big"] == "s1mple"

    match = genie.answer(doc, "Who else plays well in this match?", "over")
    assert match["matched"] and match["removed_numbers"] == 0 and "ropz" in match["sentences"][0] and "64.8%" in match["sentences"][0]

    other = genie.answer(doc, "What other props does he have?", "over")
    assert other["matched"] and other["removed_numbers"] == 0 and "Headshots" in other["sentences"][0] and "14.5" in other["sentences"][0]

    top = genie.answer(doc, "What are the best props on the board tonight?", "over")
    assert top["matched"] and top["removed_numbers"] == 0 and "ZywOo" in top["sentences"][0] and "67.5%" in top["sentences"][0]


def test_http_genie_reads_live_board_for_team_and_board_questions(genv, monkeypatch):
    monkeypatch.setenv("SCOUT_GENIE", "1")
    _, d = body(genv)
    st, out = post(genv, "genie", dict(d, question="Who's the best player on the team?"))
    assert st == 200 and out["matched"] and out["removed_numbers"] == 0 and out["topics"] == ["team"]
    assert "is the only player listed for Maps 1-2 Kills on Halcyon" in out["sentences"][0]          # nobody to lead (2026-12-25)
    st, out2 = post(genv, "genie", dict(d, question="What are the best props on the board tonight?"))
    assert st == 200 and out2["matched"] and out2["removed_numbers"] == 0 and out2["topics"] == ["board_top"]
    assert "Top graded props on" in out2["sentences"][0] or "No open graded props" in out2["sentences"][0]


def test_board_answers_name_the_letters_members_read(monkeypatch):
    """live 2026-12-25 (05e7619e): the raw rows were read, so an NBA answer named letters the board does not show (1,933 of 2,544)"""
    import distinct_api
    import grade_every
    import workspace_api as wa
    import workspace_books as wb

    def row(i, who, grade, start="2099-01-01T00:00:00Z"):
        return {"sport": "nba", "player": {"name": who, "team": "ATL"}, "event": {"id": "e1", "label": "ATL vs BOS", "start_utc": start, "status": "scheduled"},
                "market": {"stat": "points", "stat_label": "Points", "period_label": "Full game"},
                "offer": {"platform": "prizepicks", "offer_id": str(i), "line": 20.5, "over": {"offered": True}, "under": {"offered": True}},
                "scout": {"side": "over", "p_over": .61, "p_under": .39, "p_side": .61, "grade": grade}}
    raw = [row(1, "Raw Letter", "A"), row(2, "Same Letter", "B"), row(3, "Started Game", "A+", "2020-01-01T00:00:00Z"), row(4, "No Letter", None)]
    seen = [dict(r, scout=dict(r["scout"], grade=None)) if r["player"]["name"] == "Raw Letter" else r for r in raw]
    monkeypatch.setattr(wb, "records", lambda srv, sport: (raw, {}) if sport == "nba" else (None, None))
    monkeypatch.setattr(grade_every, "member_rows", lambda sport, recs: seen)          # for_slips until 2026-12-25: Auto-build's copy, not the board's
    monkeypatch.setattr(grade_every, "enabled", lambda: False)
    distinct_api._BOARDS.pop("nba", None)
    try:
        for q in ("best props on the board", "best props across the board"):
            got = wa._genie_board_context(None, "nba", raw[1], q, {"team", "match", "board_top"})
            assert [[x["player"] for x in got[k]] for k in ("team_top", "match_top", "board_top")] == [["Same Letter"]] * 3
            assert got["board_scope"] == "the NBA board"          # and only the boards that were read are named
    finally:
        distinct_api._BOARDS.pop("nba", None)


def test_the_best_player_answer_never_compares_two_stats(monkeypatch):
    """live 2026-12-25 (5787c89e): one player's pass yards led the team's 'Pass+Rush yards' when nobody else had that stat"""
    import distinct_api
    import workspace_api as wa
    import workspace_books as wb

    def row(i, who, stat, label, proj):
        return {"sport": "nfl", "player": {"name": who, "team": "DET"}, "event": {"id": "e1", "start_utc": "2099-01-01T00:00:00Z", "status": "scheduled"},
                "market": {"stat": stat, "stat_label": label, "period": "full", "period_label": "Full game"},
                "offer": {"platform": "prizepicks", "offer_id": str(i), "line": 20.5, "over": {"offered": True}, "under": {"offered": True}},
                "scout": {"side": "over", "p_over": .61, "p_under": .39, "p_side": .61, "projection": proj, "grade": "B"}}
    rows = [row(1, "Passer", "pass_rush_yds", "Pass+Rush yards", 270.0), row(2, "Passer", "pass_yds", "Pass yards", 257.0),
            row(3, "Runner", "rush_yds", "Rush yards", 105.0), row(4, "Second", "rush_yds", "Rush yards", 31.0)]
    monkeypatch.setattr(wb, "records", lambda srv, sport: (rows, {}))
    monkeypatch.setattr("grade_every.enabled", lambda: False)
    distinct_api._BOARDS.pop("nfl", None)
    try:
        got = wa._genie_board_context(None, "nfl", rows[0], "best player on this team", {"team"})
        assert got["team_stat"] == "Rush yards" and [x["player"] for x in got["team_players"]] == ["Runner", "Second"]
    finally:
        distinct_api._BOARDS.pop("nfl", None)
