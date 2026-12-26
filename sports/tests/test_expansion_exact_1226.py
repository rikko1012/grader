"""Official provider formulas, isolated raw inputs, append-only worker and result endpoint."""
from contextlib import closing
from dataclasses import replace
import json

import pytest

from offer_contracts import expansion_results as contract
from sports import expansion, expansion_exact_results as exact, expansion_final_stats as final_stats
from sports import expansion_forecasts as forecasts, expansion_review_worker as worker, expansion_settle as api
from sports import expansion_soccer, expansion_stats, expansion_tennis, soccer_final, store
from sports.contracts import Event, StatObservation
from sports.tests.test_expansion_history import scoreboard
from sports.tests.test_expansion_tennis import source
from sports.tests.test_soccer_period_results_1214 import final

MADE = "2026-11-16T11:30:00Z"
START = "2026-11-16T12:00:00Z"
KNOWN = "2026-11-16T15:00:00Z"
NOW = "2026-11-16T16:00:00Z"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    for var in ("SOCCER_SUBVOID_1220", "SOCCER_DNP_VOID"):
        monkeypatch.delenv(var, raising=False)


def forecast(model, player=1, **kw):
    platform, sport, stat, scope, history_scope = contract.RULES[model]
    comp, league = ("atp", "atp") if sport == "tennis" else ("eng.1", "soccer")
    f = dict(platform=platform, sport=sport, component_model=model, stat=stat, scope=scope,
             history_scope=history_scope, model_version=expansion_stats.VERSION, start=START, made_at=MADE,
             context_used={"best_of": 3} if sport == "tennis" else {}, side="over", projection=10.0,
             offer_id=str(player), offer_revision="d" * 64, line=9.5,
             identity=dict(competition=comp, player_id=f"{league}:player:espn:{player}",
                           event_id=f"{league}:espn:{comp}:44:77"))
    f.update(kw)
    f["id"] = forecasts.digest(f)
    return f


def save(*items):
    with closing(forecasts.connect(items[0]["sport"])) as c:
        for f in items:
            i = f["identity"]
            c.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,?)",
                      (f["id"], f["offer_id"], i["competition"], i["event_id"], START, json.dumps(f)))
        c.commit()


def store_rows(tmp_path, comp, rows):
    with closing(store.connect(expansion.isolated_database(tmp_path, comp))) as c:
        assert store.put_many(c, rows)["invalid"] == 0


def tennis_rows(sets=((6, 6), (4, 3)), **changes):
    raw = scoreboard(sets)
    event = raw["events"][0]
    event["id"] = "44"
    event["competitions"][0]["id"] = "77"
    board = expansion.parse_scoreboard(raw, "atp", KNOWN)
    detail = dict(source(), team_1_scores=list(sets[0]), team_2_scores=list(sets[1]))
    detail.update(changes)
    detail = expansion_tennis.parse_match(detail, board.matches, KNOWN)
    return board.records + detail.records


def by_key(rows):
    cells = {}
    for n, r in enumerate(rows):
        if isinstance(r, StatObservation):
            cells.setdefault((r.participant_id, r.stat, r.scope), []).append(({"record_id": str(n)}, r))
    return cells


def test_shared_weights_are_the_forecast_weights():
    for key in ("PP_TENNIS", "PP_GOALIE", "PP_OUTFIELD"):
        assert getattr(contract, key) == getattr(expansion_stats, key)


def test_completed_tennis_to_worker_and_latest_result(tmp_path):
    win, loss = forecast("fantasy_tennis"), forecast("fantasy_tennis", 2)
    bad = [forecast("fantasy_tennis", **kw) for kw in [
        dict(platform="underdog"), dict(sport="soccer"), dict(scope="set1"),
        dict(made_at=START), dict(context_used={}), dict(context_used={"best_of": 5}),
        dict(format_rule={"best_of": 5}), dict(history_scope="set1")]]
    save(win, loss, *bad)
    store_rows(tmp_path, "atp", tennis_rows())
    assert worker.settle("tennis", now=NOW)["added"] == 2
    answers = api.results("tennis", [f["id"] for f in [win, loss] + bad])
    assert set(answers) == {win["id"], loss["id"]}
    assert answers[win["id"]]["actual"] == 23  # 10 + (12 - 7) + 6 + 2
    assert answers[loss["id"]]["actual"] == 2  # 10 + (7 - 12) - 6 + 3
    assert answers[win["id"]]["result_evidence"] == contract.evidence(win)
    assert worker.settle("tennis", now=NOW)["added"] == 0
    changed = [replace(r, value=5, known_at=NOW, observed_at=NOW) for r in tennis_rows()
               if isinstance(r, StatObservation) and r.stat == "aces" and r.participant_id.endswith(":1")]
    store_rows(tmp_path, "atp", changed)
    # A partial reply with an ace correction cannot borrow an unconfirmed
    # double-fault count from the prior box.
    assert worker.settle("tennis", now=NOW)["added"] == 0
    confirmed = [replace(r, known_at=NOW, observed_at=NOW) for r in tennis_rows()
                 if isinstance(r, StatObservation) and r.stat == "double_faults" and r.participant_id.endswith(":1")]
    store_rows(tmp_path, "atp", confirmed)
    assert worker.settle("tennis", now=NOW)["added"] == 1
    result = api.results("tennis", [win["id"]])[win["id"]]
    assert result["actual"] == 23.5 and result["known_at"] == NOW
    assert result["review_id"] != answers[win["id"]]["review_id"]


@pytest.mark.parametrize("fault", ["aces", "double_faults", "wrong_ref", "retired", "wrong_source", "duplicate",
                                   "fraction", "future", "prematch", "old_set", "incomplete", "wrong_player",
                                   "overtime", "wrong_league", "other_event", "wrong_unit", "future_update"])
def test_reject_unsafe_or_partial_tennis_results(fault):
    f = forecast("fantasy_tennis")
    rows = by_key(tennis_rows(loser_withdraw=fault == "retired"))
    p = f["identity"]["player_id"]
    key = (p, "aces", "full_game")
    if fault in ("aces", "double_faults"):
        del rows[p, fault, "full_game"]
    elif fault == "incomplete":
        del rows[p, "games_won", "set2"]
    elif fault == "duplicate":
        rows[key] *= 2
    elif fault == "old_set":
        rows[p, "games_won", "set3"] = rows[p, "games_won", "set1"]
    elif fault != "retired":
        r, obs = rows[key][0]
        change = {"wrong_ref": {"source_ref": "123"}, "wrong_source": {"source": "espn"},
                  "fraction": {"value": 0.5}, "future": {"known_at": "2026-11-18T12:00:00Z"},
                  "prematch": {"observed_at": MADE}, "wrong_player": {"participant_id": "atp:player:espn:2"},
                  "overtime": {"includes_overtime": "yes"}, "wrong_league": {"league": "wta"},
                  "other_event": {"event_id": "atp:espn:atp:44:78"}, "wrong_unit": {"unit": "percent"},
                  "future_update": {"source_updated_at": NOW}}
        rows[key] = [(r, replace(obs, **change[fault]))]
    assert exact.actual(contract.evidence(f), rows, NOW) == (None, [])


def test_best_of_five_with_complete_tiebreak_set_and_thin_format():
    f = forecast("fantasy_tennis", context_used={}, thin_model={"version": "thin-t2", "group": "atp|5"})
    rows = by_key(tennis_rows(((7, 4, 6, 6), (6, 6, 3, 2))))
    assert exact.actual(contract.evidence(f), rows, NOW)[0] == 24
    assert contract.evidence(dict(f, context_used={"best_of": 3})) is None


def soccer_rows():
    body, match = final()
    match.update(scores={"soccer:team:espn:1": 3, "soccer:team:espn:2": 0}, start=START)
    for roster in body["rosters"]:
        keeper = roster["roster"][-1]
        keeper.update(position={"displayName": "Goalkeeper"}, subbedIn=False, subbedOut=False)
        keeper["stats"].extend(dict(name=k, value=v) for k, v in (("redCards", 0), ("yellowCards", 0), ("saves", 4)))
    return body, match


def test_verified_soccer_finals_to_worker_with_real_start_and_scope_guards(tmp_path):
    body, match = soccer_rows()
    items = [forecast("fantasy_goalie", n) for n in (11, 22, 3, 90, 91)]
    items += [forecast("first_half_goals", n) for n in (1, 2, 3, 13, 90, 91)]
    items += [forecast("first_half_goals", 1, platform="prizepicks"), forecast("fantasy_goalie", 11, platform="underdog")]
    save(*items)
    for sub, player in enumerate((90, 91)):
        body["rosters"][0]["roster"].append(dict(athlete=dict(id=str(player), displayName=f"Player {player}"),
            starter=False, subbedIn=bool(sub), stats=[dict(name="appearances", value=sub)]))
    records = expansion_soccer.parse_summary(body, "eng.1", "44", KNOWN).records
    assert soccer_final.inspect(body, match, records)[0]
    extra = final_stats.additional(tmp_path / "soccer", body, match, KNOWN)
    assert len(extra) == 6 and all(not r.validate() for r in extra)
    event = Event(match["event_id"], "soccer", 2026, "unknown", None, None, START, "espn",
                  status="final", observed_at=KNOWN, known_at=KNOWN)
    store_rows(tmp_path, "eng.1", [event, *records, *extra])
    assert worker.settle("soccer", now=NOW)["added"] == 10
    answers = api.results("soccer", [f["id"] for f in items])
    assert len(answers) == 10
    results = [answers.get(f["id"]) for f in items]
    assert [r["actual"] for r in results[:2]] == [18, 7]  # four saves each, 0 vs 3 conceded
    assert results[2] is None  # wrong role
    assert [r["actual"] for r in results[5:9]] == [1, 0, 0, 0]  # penalty, assist, second half, own goal
    assert all(results[n]["void"] and results[n]["actual"] is None for n in (3, 4, 9, 10))
    assert results[11:] == [None, None]
    assert worker.settle("soccer", now=NOW)["added"] == 0


@pytest.mark.parametrize("fault", ["subbedOut", "subbedIn", "starter", "red", "ambiguous", "missing_saves",
                                   "wrong_score", "wrong_match", "short_lineup", "missing_change", "overtime"])
def test_keeper_has_to_play_the_entire_verified_match(tmp_path, fault):
    body, match = soccer_rows()
    save(forecast("fantasy_goalie", 11))
    roster = body["rosters"][0]["roster"]
    keeper = roster[-1]
    if fault in ("subbedOut", "subbedIn", "starter"):
        keeper[fault] = not keeper[fault]
    elif fault == "red":
        keeper["stats"][-3]["value"] = 1
    elif fault == "ambiguous":
        roster[0].update(position={"displayName": "Goalkeeper"})
    elif fault == "missing_saves":
        keeper["stats"].pop()
    elif fault == "wrong_score":
        match["scores"]["soccer:team:espn:2"] = 1
    elif fault == "wrong_match":
        body["header"]["id"] = "99"
    elif fault == "short_lineup":
        roster.pop(0)
    elif fault == "missing_change":
        del keeper["subbedOut"]
    elif fault == "overtime":
        body["header"]["competitions"][0]["status"]["period"] = 3
    assert final_stats.additional(tmp_path / "soccer", body, match, KNOWN) == []
