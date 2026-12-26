"""Ask about one offer, then change only the part the member asks to change."""
import copy
import json
import time

import pytest

import card_books
import genie_ai
import genie_dialog as dialog
import workspace_genie as g
from tests.genie_stub import http_bytes, said
from tests.test_genie_ai import stub, web  # noqa: F401
from tests.test_workspace_api import env  # noqa: F401
from tests.test_workspace_genie import DOC


@pytest.fixture
def line():
    d = copy.deepcopy(DOC)
    d["record"]["offer"]["revision"] = "first"
    d["record"]["player"]["opponent"] = "B"
    d["history"]["series"] = [{"value": x} for x in [41, 43, 39, 26, 38.5, 40, 20, 14, 47, 48]]
    return d


def ask(d, words, previous=None, selected="over", route=None):
    turn = dialog.Turn(d, words, selected, (previous or {}).get("context"))
    turn.resolve(route)
    out = turn.answer(d)
    assert out.get("removed_numbers") == 0, (words, out)
    out["said"] = " ".join(out["reply"])
    return out


def test_common_followups_need_no_external_router_and_keep_their_subject(line):
    prev = None
    for q, topic in (("What do you think?", "pick"), ("Would you still take it?", "pick"),
                     ("What should I look out for?", "pick"), ("Anything else I should know?", "pick"),
                     ("What is this based on?", "pick"), ("What would change your mind?", "pick"),
                     ("Is his line good?", "pick"), ("Show me the numbers", "pick"),
                     ("How about his last five?", "history"), ("At this line?", "history"),
                     ("What about his opponent?", "h2h"), ("What changed?", "move")):
        turn = dialog.Turn(line, q, "over", (prev or {}).get("context"))
        assert turn.known and turn.known[0] == [topic], (q, turn.known)
        prev = ask(line, q, prev)
        if q == "What would change your mind?":
            assert "line or payout changes" in prev["said"]
        if q == "At this line?":
            assert "of the last 5" in prev["said"]
    line["record"]["scout"].update(units=0, no_stake="price_pending", stake_reason="The entry price is missing.")
    reply = ask(line, "Would you still take it?")
    assert "pass at 38.5" in reply["reply"][0] and "entry price" in reply["said"]
    assert "entry payout is confirmed" in ask(line, "What would change your mind?", reply)["reply"][0]


@pytest.mark.parametrize("sport,period", [("dota", "Maps 1-2"), ("cs2", "maps12"), ("valorant", "maps1_2"), ("lol", "maps12")])
def test_map_inclusion_uses_the_period_not_another_forecast(line, sport, period):
    rec = line["record"]
    rec["sport"] = sport
    rec["market"].update(period=period, period_label="Maps 1-2", stat="kills", stat_label="Kills")
    for q, text in (("Does this include map three?", "No."), ("Is map 2 included?", "Yes."),
                    ("Does map one count?", "Yes."), ("Which maps count?", "This line"),
                    ("What about map one?", "single-map line")):
        turn = dialog.Turn(line, q, "over")
        assert turn.known and turn.stop
        reply = ask(line, q)
        assert text in reply["said"] and "Maps 1-2" in reply["said"] and not reply["matched"]
        assert "%" not in reply["said"] and not reply["cards"]
    rec["market"]["period"] = "maps13"
    assert "Yes." not in ask(line, "Does map one count?")["said"]


def test_history_side_window_average_latest_and_opponent(line):
    first = ask(line, "How often did he clear in the last five?")
    assert "3 of the last 5" in first["said"]
    assert "1 pushed." in first["reply"] and "The average was 37.5." in first["reply"]
    second = ask(line, "And under?", first)
    assert "1 of the last 5" in second["said"] and "Under 38.5" in second["said"]
    why = ask(line, "How did you get that?", second)
    assert "below 38.5" in why["said"] and "5 results" in why["said"]
    avg = ask(line, "What did he average?", second)
    assert "37.5" in avg["said"] and "below" in avg["said"]
    latest = ask(line, "What about his last game?", avg)
    assert "41" in latest["said"] and "Over 38.5" in latest["said"]
    against = ask(line, "Against this opponent?", second)
    assert "Against B" in against["said"] and "1 of 3" in against["said"]
    assert "2 of 3" in ask(line, "The other side?", against)["said"]


def test_tell_me_why_and_risk_are_different(line):
    pick = ask(line, "What’s your take?")
    why = ask(line, "Why?", pick)
    risk = ask(line, "What could go wrong?", why)
    assert "B+ Over 38.5" in pick["said"]
    assert "40.3" in why["said"] and "61.2%" in why["said"]
    assert "3 went Under" in risk["said"] and "1 pushed" in risk["said"]
    assert len({x["said"].split(". ")[0] for x in [pick, why, risk]}) == 3
    assert "Recent results" in risk["sources"]


@pytest.mark.parametrize("change", ["line", "revision", "read_rev", "offer", "id", "name", "period", "side"])
def test_new_subject_cannot_inherit_context(line, change):
    prev = ask(line, "under in his last five?")
    rec = line["record"]
    if change == "name":
        rec["player"]["name"] = "Different"
    elif change == "id":
        rec["player"]["id"] = "another-account-with-the-same-name"
    elif change == "read_rev":
        rec["scout"]["read_rev"] = "updated-forecast"
    elif change == "period":
        rec["market"]["period_label"] = "Map 1"
    elif change == "offer":
        rec["offer"]["offer_id"] = "8"
    else:
        rec["offer"][change] = 33.5
    fresh = ask(line, "What does that mean?", prev, selected="under" if change == "side" else "over")
    assert not fresh["matched"] and not fresh["context"]


@pytest.mark.parametrize("q", [
    "Will he hit 42.5?", "Any update on his injury?", "How often does he clear when he starts?",
    "What's his headshots projection?", "What's the projection on map 3?", "Will he hit at home?",
    "Projection for LeBron James?", "Will he score this week?", "What did he get yesterday?",
    "Does PrizePicks pay out on weekends?", "What about LeBron’s projection?", "How often does the other player hit?", "Against the Knicks?",
    "ADRs?", "What is his ADR?", "Is it a lock?", "Can you guarantee a profit?", "How often did he hit without his teammate?",
    "How does he do on the road?", "How often did he hit when the coach sits him?", "What is his chance if Smith sits?",
    "What's his chance on PrizePicks?", "Who will win this match?", "What’s his average last season?",
])
def test_no_unrelated_answer_or_charge(line, q):
    out = ask(line, q)
    assert not out["matched"] and not out.get("cards"), out
    assert "61.2%" not in out["said"] and "40.3" not in out["said"]


def test_known_stat_and_missing_sample(line):
    assert "0.81" in ask(line, "KPR?")["said"]
    line["history"].pop("series")
    assert not ask(line, "His last five?")["matched"]
    line["record"]["history"]["l5"] = {"n": 5, "over": 4, "under": 1, "push": 0}
    assert "4 of the last 5" in ask(line, "His last five?")["said"]
    assert not ask(line, "What did he average in the last five?")["matched"]


def test_no_private_numbers_and_no_probability_inversion(line):
    chance = ask(line, "What are the chances?")
    other = ask(line, "The other side?", chance)
    assert "Under" in other["said"] and "38.8%" not in other["said"]
    line["record"]["scout"].update(chance_withheld=True, hold={"reason": "Too few games."})
    for words in ("What’s the chance?", "Do you like the over?", "Compare both sides", "What could go wrong?"):
        out = ask(line, words)
        assert "%" not in out["said"] and "Too few games" in out["said"]


@pytest.mark.parametrize("hint", [True, [], {"scope": "bad", "n": 123, "answer": "Guaranteed"}, {"side": "under", "topic": "grade", "n": 2}])
def test_browser_claims_never_supply_evidence(line, hint):
    out = ask(line, "What do you mean?", {"context": hint})
    assert not out["matched"] and "Guaranteed" not in json.dumps(out)


def test_route_reuses_only_choices_and_does_not_bill_clarifications(web, line):  # noqa: F811
    web.doc = line
    first = web.raw("How often did he clear the last 5?", extra={"dialog": True, "ask_first": True})[1]
    assert first["quota"]["questions_used"] == 1 and set(first["context"]) == {"scope", "n", "topic", "side"}
    more = web.raw("And under?", extra={"context": first["context"], "ask_first": True})[1]
    assert more["quota"]["questions_used"] == 2 and "1 of the last 5" in more["reply"][0] and not web.stub.requests
    no = web.raw("What if he’s hurt?", extra={"dialog": True, "context": more["context"], "ask_first": True})[1]
    assert not no["matched"] and no["quota"]["questions_used"] == 2 and not web.stub.requests
    assert web.raw("And the last game?", extra={"revision": "changed", "dialog": True})[0] == 409
    assert web.raw("Why?", extra={"read_rev": "older-forecast", "dialog": True})[0] == 409
    assert not web.stub.requests


def test_only_current_question_goes_to_the_opted_in_reader(web, line):  # noqa: F811
    web.doc = line
    first = web.raw("What’s the projection?", extra={"dialog": True})[1]
    web.stub.reply = lambda c, r: c.sendall(http_bytes(said(json.dumps({"topics": ["pick"], "focus": "risk", "answer": "99% guarantee"}))))
    new = web.ask("Talk me outta this", extra={"dialog": True, "context": first["context"]})[1]
    sent = web.stub.requests[0]["body"]["contents"]
    assert sent == [{"role": "user", "parts": [{"text": 'Question: "Talk me outta this"'}]}]
    assert "99%" not in json.dumps(new) and "3 went Under" in " ".join(new["reply"])
    assert genie_ai._topics({"topics": ["pick"], "focus": "99% guarantee"}) == {"topics": ["pick"], "side": None}
    assert not g.verify(new["reply"], g.allowed_numbers(line))[1]

@pytest.mark.parametrize("stat,alias", [
    ("Fantasy Score", "fantasy points"), ("Pts+Rebs+Asts", "PRA"), ("Pts+Asts", "points and assists"),
    ("Outfield Fantasy Score", "fantasy"), ("Consecutive Completions", "consecutive completions"),
])
def test_real_market_names_do_not_change_the_question(line, stat, alias):
    rec = line["record"]
    rec["market"].update(stat_label=stat, period_label="Full game")
    rec.update(sport="nba", player={"name": "Jamie Lee"})
    answer = ask(line, f"What does Grader project for Jamie Lee’s {alias}?")
    assert answer["topics"] == ["projection"] and "40.3" in answer["said"], answer


def test_actual_reason_and_both_probabilities_when_listed(line):
    line["record"]["scout"].update(p_under=0.342, validation={"detail": "Projection from the last 10 games."})
    first = ask(line, "Do you like the under?")
    assert "34.2%" in first["said"] and "61.2%" in first["said"]
    reason = ask(line, "Why?", first)
    assert "doesn’t favor Under" in reason["said"] and "Projection from the last 10 games" in reason["said"]
    check = ask(line, "What about PrizePicks?", reason)
    assert "PrizePicks lists 37.5" in check["said"]
    assert not ask(line, "Dabble?", check)["matched"]


def test_follow_up_context_stays_on_the_current_subject(line):
    assert "against B" in ask(line, "Who is he playing?")["said"]
    turn = dialog.Turn(line, "What are his chances?", "over")
    turn.resolve()
    line["record"]["offer"]["revision"] = "changed"
    refused = turn.answer(line)
    assert not refused["matched"] and "changed" in refused["reply"][0] and not refused["context"]

@pytest.fixture
def indexed(line, monkeypatch):
    rec, now = line["record"], time.time()
    rec["event"]["id"], rec["player"]["key"] = "g", "p"
    rec["market"].update(stat="kills", period="maps12")

    def row(pid, name, kind, number, over, under, **patch):
        def quote(value):
            return None if value is None else {"offered": True, "price": value}
        x = {"book": pid, "book_label": name, "kind": card_books.kind_of(pid), "line": number,
             "stat": "kills", "period": "maps12", "main": True, "_end": now + 60,
             "price_kind": kind, "line_type": "standard", "over": quote(over), "under": quote(under)}
        return dict(x, **patch)

    rows = [
        row("novig", "Novig", "ask", 37.5, 0.47, 0.56),
        row("novig", "Novig", "ask", 34.5, 0.74, 0.29, main=False),
        row("dabble", "Dabble", "raw", 39.5, 1.78, 1.98),
        row("splash", "Splash", "chance", 39.5, 0.59, 0.41),
        row("hotstreak", "HotStreak", "multiplier", 40, 1.8, 1.9),
        row("sleeper", "Sleeper", "multiplier", 35.5, None, 1.75),
        row("unibet_au", "Unibet AU", "decimal", 38.5, 1.85, 2.12),
        row("fanduel", "FanDuel", "decimal", 38.5, 2.01, 1.88),
        row("fanduel", "FanDuel", "decimal", 38.5, 2.01, 1.88),
        row("betrivers", "BetRivers", "decimal", 38.5, 3.45, 1.2, _end=now - 1),
        row("hardrockbet", "Hard Rock Bet", "decimal", 38.5, 3.35, 1.3, period="map1"),
        row("bovada", "Bovada", "decimal", 38.5, 3.25, 1.4, stat="hs"),
    ]
    book_index = {card_books._key(rec): rows, "g|other|kills|maps12": [row("epick", "EPICK", "decimal", 38.5, 3.5, 1.1)]}
    monkeypatch.setattr(card_books, "ready", lambda srv, sport: (book_index, now))
    return line


def test_member_listing_source_and_price_units_are_kept(indexed):
    doc = dialog.with_card_lines(None, "cs2", indexed, "over")
    first = ask(doc, "What is Novig’s line?")
    assert "ask of 0.47 per dollar before fees" in first["said"] and first["context"]["book"] == "novig"
    under = ask(doc, "And under?", first)
    assert "Novig lists 37.5" in under["said"] and "0.56" in under["said"]
    alternate = ask(doc, "What price does Novig show for Over 34.5?")
    assert "alternate" in alternate["said"] and "0.74" in alternate["said"]
    assert "37.5" in ask(doc, "Is there a better line?", first)["said"]
    assert "displayed price of 1.78" in ask(doc, "What about Dabble?", first)["said"]
    assert "59.0%" in ask(doc, "What are the odds on Splash?")["said"]
    assert "multiplier" in ask(doc, "Hot Streak?")["said"]
    assert "doesn’t offer Over" in ask(doc, "What about Sleeper?")["said"]
    for question in ("What about BetRivers?", "What about Hard Rock?", "EPICK?", "Bovada?", "Novig over 38.5?"):
        answer = ask(doc, question)
        assert not answer["matched"] and not answer["cards"], answer


def test_only_same_line_sportsbooks_are_price_comparable(indexed):
    doc = dialog.with_card_lines(None, "cs2", indexed, "over")
    best = ask(doc, "Where’s the best price?")
    assert "FanDuel has the highest decimal odds" in best["said"] and "Unibet AU at 1.85" in best["said"]
    assert best["said"].count("FanDuel at") == 1 and all(x not in best["said"] for x in ("HotStreak", "Dabble", "Novig", "BetRivers"))
    other = ask(doc, "Best price for under 38.5?")
    assert "Unibet AU has the highest decimal odds" in other["said"]
    assert not ask(doc, "Best price for over 39.5?")["matched"]
    assert dialog.with_card_lines(None, "nba", indexed, "under") is None


def test_only_book_questions_request_the_card_index(web, indexed, monkeypatch):  # noqa: F811
    web.doc = indexed
    received = []
    ready = card_books.ready

    def read(srv, sport):
        received.append(sport)
        return ready(srv, sport)

    monkeypatch.setattr(card_books, "ready", read)
    first = web.raw("What is Novig’s line?", extra={"dialog": True, "ask_first": True})[1]
    second = web.raw("And under?", extra={"context": first["context"], "ask_first": True})[1]
    assert "0.56" in second["reply"][0] and "0.47" not in second["reply"][0]
    web.raw("What’s Grader’s chance?", extra={"context": first["context"], "ask_first": True})
    assert received == ["cs2", "cs2"] and not web.stub.requests

def test_explicit_results_and_rephrasing_keep_the_requested_window(line):
    first = ask(line, "How often did he clear in his last three?")
    assert "3 of the last 3" in first["said"]
    results = ask(line, "Show me those games", first)
    assert "41, 43, 39" in results["said"] and "26" not in results["said"]
    simple = ask(line, "Could you say that in plain English?", results)
    assert "I counted" in simple["said"] and "3 results" in simple["said"]
    assert not ask(line, "Tell me about the history of America", simple)["matched"]
    assert "fantasy props" in ask(line, "Where can I find fantasy score?", simple)["said"]


def fantasy_doc(line, sport="nba", book="prizepicks", stat="pp_3667b89283deb190",
                label="Fantasy Score", period="first_half", role="G"):
    rec = line["record"]
    rec.update(sport=sport, player={"name": "Jamie Lee", "role": role, "opponent": "B"})
    rec["market"].update(stat=stat, stat_label=label, period=period, period_label=period.replace("_", " ").capitalize())
    rec["offer"].update(platform=book, platform_label={"prizepicks": "PrizePicks", "underdog": "Underdog"}.get(book))
    rec["history"] = {"scope": period, "scope_label": rec["market"]["period_label"]}
    for idx, game in enumerate(line["history"]["series"]):
        game.update(opponent=f"Team {idx}", date=f"2026-03-{20-idx}")
    line["context"] = {"rows": [{"label": "Source", "value": "ESPN plays matched to final box scores", "group": "Game log"}]}
    return line


@pytest.mark.parametrize("mode,label", [("payout", "payout terms"), ("usual", "usual rate")])
def test_old_baseline_estimates_do_not_become_player_forecasts_or_picks(line, mode, label):
    d = fantasy_doc(line, "dota", "underdog", "MAPS 1-2 Fantasy Points", "Fantasy Points", "Maps 1-2", "")
    games = d.pop("history")
    scout = d["record"]["scout"]
    scout.update(ga="ga-1", model_version="ap-3", ap=mode, forecast_at=None, projection=72.47,
                 p_over=0.42, p_side=0.42, p_under=0.58, hold=None, units=0)
    first = ask(d, "What’s his projection?")
    assert "a player projection" in first["said"]
    for reply in (first, ask(d, "Why?", first), ask(d, "What makes that risky?", first),
                  ask(d, "What are his chances?"), ask(d, "What’s missing?"), ask(d, "Should I take it?")):
        assert not reply["matched"] and not reply["cards"] and label in reply["said"], reply
        assert "72.5" not in reply["said"] and "%" not in reply["said"]
        assert "Jamie Lee" in reply["said"] and "fantasy points" in reply["said"].lower()
    d["history"] = games
    assert "matching player results" not in ask(d, "What are his chances?")["said"]
    assert ask(d, "How often did he clear in the last five?")["matched"]
    scout.update(ap="form")
    assert "72.5" in ask(d, "What’s his projection?")["said"]


def test_fantasy_scoring_prompt_is_local_and_keeps_the_actual_period_and_log(line):
    d = fantasy_doc(line)
    first = ask(d, "Show me his fantasy projection")
    assert "40.3" in first["said"] and "First half" in first["said"]
    question = "How is this fantasy score calculated?"
    assert dialog.Turn(d, question, "over").known
    rules = ask(d, question, first)
    assert "PrizePicks Fantasy Score (First half)" in rules["said"]
    assert "1.2 per rebound" in rules["said"] and "minus 1 per turnover" in rules["said"]
    last = ask(d, "Last five fantasy scores?", rules)
    assert "41, 43, 39, 26, 38.5" in last["said"] and "40.3" not in last["said"]
    assert last["sources"] == ["Recent results", "PrizePicks Fantasy Score", "First half", "ESPN plays matched to final box scores"]
    games = ask(d, "Which games are those?", last)
    assert "2026-03-20 vs Team 0 (41)" in games["said"] and "2026-03-16" in games["said"] and "2026-03-15" not in games["said"]
    source = ask(d, "Where did you get those numbers?", games)
    assert "ESPN plays matched to final box scores" in source["said"] and "5 results" in source["said"]
    assert "1 of the last 5" in ask(d, "And under?", source)["said"]


@pytest.mark.parametrize("sport,book,stat,label,period,role,expected", [
    ("nfl", "underdog", "ud_7540d786231be34e", "Fantasy Points", "full_game", "RB", "0.5 per catch, minus 2 per lost fumble"),
    ("nfl", "prizepicks", "pp_fantasy", "Fantasy Score", "q1", "WR", "1 per catch, minus 1 per lost fumble"),
    ("nfl", "prizepicks", "pp_fantasy", "Fantasy Score", "first_half", "K", "5 per field goal from 50 yards or more"),
    ("nba", "underdog", "ud_7540d786231be34e", "Fantasy Points", "full_game", "PG", "1.5 per assist"),
    ("dota", "underdog", "MAPS 1-2 Fantasy Points", "Fantasy Points", "Maps 1-2", "", "0.02 per last hit"),
    ("lol", "underdog", "fantasy_points", "Fantasy points", "maps13", "MID", "0.02 per creep score unit"),
    ("lol", "underdog", "fantasy_points", "Fantasy points", "maps12", "MID", "0.02 per creep score unit"),
    ("lol", "underdog", "fantasy_points", "Fantasy points", "map1", "MID", "0.02 per creep score unit"),
    ("lol", "underdog", "fantasy_points", "Fantasy points", "map2", "MID", None),
    ("lol", "prizepicks", "fantasy_points", "Fantasy points", "map1", "MID", None),
    ("soccer", "prizepicks", "fantasy_outfield", "Outfield Fantasy Score", "full_game", "Attacker", "10 per goal, 5 per assist"),
    ("soccer", "prizepicks", "fantasy_goalie", "Goalie Fantasy Score", "full_game", "Goalkeeper", "2 per save, minus 2 per goal conceded"),
    ("soccer", "prizepicks", "fantasy_goalie", "Goalie Fantasy Score", "full_game", "Midfielder", None),
    ("soccer", "prizepicks", "fantasy_outfield", "Outfield Fantasy Score", "full_game", "Goalkeeper", None),
    ("tennis", "prizepicks", "fantasy_tennis", "Fantasy Score", "full_game", "Player", "0.5 per ace, minus 0.5 per double fault"),
    ("tennis", "prizepicks", "fantasy_tennis", "Fantasy Score", "set1", "Player", None),
    ("tennis", "underdog", "fantasy_tennis", "Fantasy Score", "full_game", "Player", None),
    ("nfl", "prizepicks", "pp_fantasy", "Fantasy Score", "full_game", "DEF", None),
    ("nba", "prizepicks", "ud_7540d786231be34e", "Fantasy Points", "full_game", "PG", None),
    ("nfl", "underdog", "ud_7540d786231be34e", "Fantasy Points", "first_half", "QB", None),
    ("dota", "prizepicks", "MAPS 1-2 Fantasy Points", "Fantasy Points", "Maps 1-2", "", None),
])
def test_exact_fantasy_rules_only(line, sport, book, stat, label, period, role, expected):
    d = fantasy_doc(line, sport, book, stat, label, period, role)
    if sport == "soccer":
        d["record"]["history"].update(scope="regulation", scope_label="Regulation time")
    for prompt in ("What counts toward fantasy points?", "How is this scored?", "How does fantasy scoring work?"):
        out = ask(d, prompt)
        if expected:
            assert expected in out["said"] and out["topics"] == ["scoring"], out["said"]
        else:
            assert not out["matched"] and "confirmed scoring table" in out["said"]


def test_missing_game_logs_do_not_create_fake_results_or_explanations(line):
    d = fantasy_doc(line)
    d["history"] = {"unavailable": "No verified history for this scoring format."}
    missing = ask(d, "Why can't I see any fantasy results?")
    assert not missing["matched"] and missing["said"] == d["history"]["unavailable"]
    assert not ask(d, "Tell me the last five fantasy scores")["matched"]
    assert not ask(d, "How is the Underdog fantasy score calculated?")["matched"]
    assert not ask(d, "How is Bob Smith's fantasy score calculated?")["matched"]
    assert "fantasy props" in ask(d, "Where can I find fantasy score?")["said"]


def test_scoring_conversation_keeps_components_and_rejects_a_different_formula(line):
    d = fantasy_doc(line)
    first = ask(d, "How much is a rebound worth?")
    assert "adds 1.2 points per rebound" in first["said"] and "assist" not in first["said"]
    losses = ask(d, "And turnovers?", first)
    assert "subtracts 1 point per turnover" in losses["said"]
    blocks = ask(d, "What about blocks?", losses)
    assert "adds 3 points per block" in blocks["said"]
    assert not ask(d, "And catches?", blocks)["matched"]
    assert "5" in ask(d, "How many times has he cleared in his last 5?", losses)["said"]
    assert not ask(d, "How much is a rebound worth on Underdog?", first)["matched"]


def test_goalie_formula_requires_regulation_and_holds_do_not_turn_into_results(line):
    d = fantasy_doc(line, "soccer", "prizepicks", "fantasy_goalie", "Goalie Fantasy Score", "full_game", "Goalkeeper")
    d["record"]["history"].update(scope="regulation", scope_label="Regulation time")
    d["record"]["scout"] = {}
    d["history"] = {}
    first = ask(d, "How is this scored?")
    assert "5 per clean sheet" in first["said"] and "Regulation time" in first["said"]
    assert "adds 2 points per save" in ask(d, "And saves?", first)["said"]
    assert not ask(d, "How often did it hit?", first)["matched"]
    d["record"]["history"]["scope"] = "extra_time"
    assert not ask(d, "How is this scored?")["matched"]


def test_farm_scoring_does_not_treat_last_hit_as_a_history_question(line):
    d = fantasy_doc(line, "dota", "underdog", "MAPS 1-2 Fantasy Points", "Fantasy Points", "Maps 1-2", "")
    farm = ask(d, "How many fantasy points per last hit?")
    assert "0.02 points per last hit" in farm["said"] and farm["topics"] == ["scoring"]
    assert "adds 3 points per kill" in ask(d, "What about kills?", farm)["said"]


@pytest.mark.parametrize("role", ["F", "D"])
def test_skater_scoring_context_and_eligibility(line, role):
    d = fantasy_doc(line, "nhl", "prizepicks", "pp_skater_fantasy", "Skater Fantasy Score", "full_game", role)
    d["record"]["market"]["line_type"] = "standard"
    first = ask(d, "How is this scored?")
    assert "6 per goal" in first["said"] and "0.5 per power-play point" in first["said"]
    assert "primary and secondary assists" in first["said"] and "one official second" in first["said"]
    assert "1 point per blocked shot" in ask(d, "What about blocks?", first)["said"]
    assert "0.5 points per power-play point" in ask(d, "And power play points?", first)["said"]
    assert "4 points per assist" in ask(d, "And secondary assists?", first)["said"]
    assert "1 point per shot on goal" in ask(d, "And shots on goal?", first)["said"]
    assert "Shootouts don’t" in ask(d, "Does OT count?", first)["said"]
    for section, field, value in (("offer", "platform", "underdog"), ("player", "role", "G"),
                                  ("market", "line_type", "goblin"), ("market", "period", "first_period"),
                                  ("history", "scope", "first_period"), ("market", "stat", "fantasy")):
        altered = copy.deepcopy(d)
        altered["record"][section][field] = value
        assert not ask(altered, "How is this scored?")["matched"]


def test_explain_what_changed_without_inventing_why(line):
    line["record"]["offer"]["moved_at"] = "2026-12-26T00:02:46Z"
    move = ask(line, "Why did it move?")
    assert "doesn’t say what caused" in move["said"] and "36.5 to 38.5" in move["said"]
    assert "Over harder" in move["said"] and not move["cards"]
    why = ask(line, "What caused that?", move)
    assert why["topics"] == ["move"] and "doesn’t say" in why["said"]
    when = ask(line, "When did it move?", why)
    assert "2026-12-26 at 00:02 UTC" in when["said"]
    under = ask(line, "And Under?", when)
    assert "Under easier" in under["said"] and "Under easier" in ask(line, "Did it get better or worse?", under)["said"]
    assert not ask(line, "Was there an injury?", move)["matched"]
    line["record"]["offer"]["moved_from"] = None
    unknown = ask(line, "Did this line move?")
    assert not unknown["matched"] and "previous number" in unknown["said"] and "opened" not in unknown["said"]


def test_risk_uses_the_negative_evidence_and_the_actual_sample(line):
    line["history"]["tally"] = {"n": 10, "under": 7, "over": 2, "push": 1}
    why = ask(line, "Why do you like the over?")
    assert "lean against Over 38.5" in why["reply"][0] and "7 went Under" in why["reply"][0]
    risk = ask(line, "What makes that risky?", why)
    assert "lean against Over" in risk["reply"][0] and "1 pushed" in risk["said"]
    sample = ask(line, "What about the last five?")
    assert "last 5 results" in ask(line, "What's the catch?", sample)["said"]
    line["record"]["offer"]["over"] = {"offered": False}
    assert "doesn’t offer Over" in ask(line, "Any counterevidence?")["reply"][0]


def test_missing_evidence_and_ambiguous_fantasy_are_free(line):
    d = fantasy_doc(line)
    d["record"]["scout"].update(projection=None, chance_withheld=True, hold={"reason": "Too few games."})
    d.update(history={"tally": {"n": 3}}, h2h=None)
    for q in ("What’s missing?", "What evidence is missing?", "What data are we missing?"):
        gaps = ask(d, q)
        assert not gaps["matched"] and "individual results" in gaps["said"] and "a projection" in gaps["said"], gaps
        assert "meetings with this opponent" in gaps["said"] and "Too few games" in gaps["said"] and "%" not in gaps["said"]
        assert "How is this fantasy score calculated?" in gaps["followups"]
    plain = ask(d, "What's his fantasy score?")
    assert not plain["matched"] and "past scores" in plain["said"] and "First half" in plain["said"]
    assert not ask(d, "What is his season average?")["matched"]
    assert ask(d, "Is this a good fantasy line?")["topics"] == ["pick"]


def test_alternative_line_price_and_risk_are_different_questions(indexed):
    doc = dialog.with_card_lines(None, "cs2", indexed, "over")
    best = ask(doc, "What’s the most competitive alternative book?")
    assert "37.5 on Novig" in best["said"] and "34.5" not in best["said"] and "35.5" not in best["said"]
    assert "ask of 0.47" in ask(doc, "What’s the price there?", best)["said"]
    assert "lower payout" in ask(doc, "What's the catch?", best)["reply"][0]
    assert "40 on HotStreak" in ask(doc, "What about the other side?", best)["said"]
    exact = ask(doc, "Where else can I get that number?")
    assert "FanDuel" in exact["said"] and "Unibet AU" in exact["said"] and "Novig" not in exact["said"]
    prices = ask(doc, "Who has the most competitive odds?")
    assert "FanDuel has the highest" in prices["said"]
    assert "Unibet AU has the highest" in ask(doc, "Under?", prices)["said"]
    assert not ask(doc, "What's the best line for LeBron James?")["matched"]
    doc["extra_books"] = []
    missing = ask(doc, "Best alternative?")
    assert not missing["matched"] and "another confirmed main line" in missing["said"]
    assert not ask(doc, "What about under?", missing)["matched"]


def test_sizing_limits_and_explicit_thresholds_come_first(indexed):
    d = dialog.with_card_lines(None, "cs2", indexed, "over")
    d["record"]["scout"].update(units=0, no_stake="price_pending", stake_reason="Check the entry payout. Stake 0U.")
    assert "entry payout" in ask(d, "What makes this risky?")["reply"][0]
    assert "exact entry payout" in ask(d, "What’s missing?")["said"]
    exact = ask(d, "Where else can I get over 38.5?")
    assert "FanDuel" in exact["said"] and "37.5" not in exact["said"]
    assert not ask(d, "Where else can I get over 39.5?")["matched"]
    assert ask(d, "Which apps list this line?")["topics"] == ["books"]
