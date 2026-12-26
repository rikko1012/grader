"""The member offer, both tracking paths and a worker answer must describe one identical line."""
from datetime import datetime, timezone

import pytest

import every_track
from offer_contracts import expansion_results as contract
import workspace_expansion as web


START = "2026-11-16T12:00:00Z"
MADE = "2026-11-16T11:30:00Z"
KNOWN = "2026-11-16T15:00:00Z"
NOW = datetime(2026, 11, 16, 16, tzinfo=timezone.utc)


def case(model="fantasy_goalie"):
    platform, sport, stat, scope, history = contract.RULES[model]
    tennis = sport == "tennis"
    league, comp = ("wta", "wta") if tennis else ("soccer", "eng.1")
    identity = dict(event_id=f"{league}:espn:{comp}:44:77", competition=comp, player_id=f"{league}:player:espn:11")
    role = "Player" if tennis else "Goalkeeper" if model == "fantasy_goalie" else "Forward"
    raw = dict(sport=sport, platform=platform, offer_id="100", start=START, stat=stat, scope=scope, line=9.5)
    offer = dict(raw, label="Player points", match="A v B", player="Player One", role=role, opponent="Player Two",
                 observed_at=MADE, revision="e" * 64, sides=dict(over={}, under={}))
    f = dict(raw, id="f" * 64, model_version="expansion-components-v1", component_model=model, sample=9,
             context_used={"best_of": 3} if tennis else {}, identity=identity, history_scope=history,
             offer_revision=offer["revision"], made_at=MADE, projection=10.5, range80=[1, 15],
             side="over", grade="B", p_over=0.6, p_under=0.4, p_push=0, p_side=0.6, units=0.0)
    research = dict(identity=identity, scope=history, games=[], context=f["context_used"])
    return dict(rec=web._record(offer, research, f), offer=offer, forecast=f)


def watch_for(x):
    rec, f = x["rec"], x["forecast"]
    saved = web.receipt_fields(x, {"side": "under"}, rec["sport"], {}, {})
    manual = every_track.settle_of(rec, {"x": x, "listing": False}, "under")
    assert manual["kind"] == "forecast"
    assert manual["ref"] == saved["settle_ref"] and manual["key"] == saved["settle_key"]
    assert manual["ref"]["result_evidence"] == contract.evidence(f)
    return dict(settle_key=manual["key"], ref=manual["ref"], start_utc=START)


def resolve(monkeypatch, x, watch, answer):
    fid, sport = x["forecast"]["id"], x["rec"]["sport"]

    def call(_srv, path, args):
        assert path == "/api/sports/expansion/settle" and args == dict(sport=sport, ids=fid)
        return {"results": {fid: answer}}, None

    monkeypatch.setattr(web.remote, "call", call)
    return web.settle(None, sport, [watch], now=NOW)


@pytest.mark.parametrize("model", contract.RULES)
def test_same_quote_proof_on_both_paths_and_member_side(monkeypatch, model):
    x = case(model)
    assert x["rec"]["slip_ok"]
    watch = watch_for(x)
    answer = dict(result_evidence=watch["ref"]["result_evidence"], line=9.5, actual=7, void=False,
                  review_id="rev1", known_at=KNOWN, side="over")
    result = resolve(monkeypatch, x, watch, answer)[watch["settle_key"]]
    assert result["result"] == "hit" and result["actual"] == 7 and result["settled_at"] == KNOWN
    correction = resolve(monkeypatch, x, watch, dict(answer, actual=12, review_id="rev2"))[watch["settle_key"]]
    assert correction["result"] == "miss" and correction["mark"] != result["mark"]
    void = resolve(monkeypatch, x, watch, dict(answer, actual=None, void=True))
    if model == "fantasy_tennis":
        assert not void
    else:
        assert void[watch["settle_key"]]["result"] == "void"


@pytest.mark.parametrize("fault", ["scope", "platform", "offer_id", "event_id", "player_id", "revision", "stat",
                                   "sport", "forecast_id", "missing", "no_answer", "future", "early", "wrong_line",
                                   "bad_id", "no_review", "swapped_ref", "late_start", "nan", "line_not_numeric"])
def test_wrong_source_and_timing_cannot_settle(monkeypatch, fault):
    x = case()
    watch = watch_for(x)
    proof = dict(watch["ref"]["result_evidence"])
    answer = dict(result_evidence=proof, line=9.5, actual=7, void=False, review_id="rev1", known_at=KNOWN)
    if fault in proof:
        proof[fault] = "different"
    elif fault == "missing":
        del watch["ref"]["result_evidence"]
    elif fault == "no_answer":
        del answer["result_evidence"]
    elif fault == "future":
        answer["known_at"] = "2026-11-16T17:00:00Z"
    elif fault == "early":
        answer["known_at"] = MADE
    elif fault == "wrong_line":
        answer["line"] = 7.5
    elif fault == "bad_id":
        watch["settle_key"] += "0"
    elif fault == "no_review":
        del answer["review_id"]
    elif fault == "swapped_ref":
        watch["ref"]["platform"] = "underdog"
    elif fault == "late_start":
        watch["start_utc"] = "2026-11-16T13:00:00Z"
    elif fault == "nan":
        answer["actual"] = float("nan")
    elif fault == "line_not_numeric":
        answer["line"] = "9.5"
    assert resolve(monkeypatch, x, watch, answer) == {}


@pytest.mark.parametrize("part,field,value", [
    ("forecast", "platform", "underdog"), ("forecast", "scope", "first_half"),
    ("forecast", "component_model", None), ("forecast", "component_model", "cards"),
    ("forecast", "made_at", START), ("forecast", "history_scope", "full_game"),
    ("forecast", "settlement_scope", "regulation_plus_extra_time"), ("forecast", "offer_revision", "a" * 64),
    ("offer", "sport", "tennis"), ("offer", "offer_id", "101"), ("offer", "stat", "saves"),
    ("event", "id", "soccer:espn:eng.1:44:78"), ("player", "id", "soccer:player:espn:12"),
    ("player", "role", "Forward"), ("market", "period", "second_half"),
    ("scout", "read_rev", "history-only"),
])
def test_mismatched_or_research_only_row_stays_untrackable(part, field, value):
    x = case()
    target = x[part] if part in x else x["rec"][part]
    target[field] = value
    assert every_track.settle_of(x["rec"], {"x": x, "listing": False}, "over")["kind"] is None


def test_tennis_exhibition_without_format_not_eligible():
    x = case("fantasy_tennis")
    x["forecast"]["context_used"] = {}
    assert every_track.settle_of(x["rec"], {"x": x, "listing": False}, "over")["kind"] is None


@pytest.mark.parametrize("short,title", [("West Brom", "West Bromwich"), ("Bristol C", "Bristol City")])
def test_short_team_code_only_gives_opponent_on_verified_championship_fixture(short, title):
    o = dict(sport="soccer", team=short, teams=[title, "Other"], platform="prizepicks")
    i = dict(competition="eng.2", event_id="soccer:espn:eng.2:90:90")
    assert web._display_opponent(o, i) == "Other"
    assert not web._display_opponent(dict(o, platform="underdog"), i)
    assert not web._display_opponent(o, dict(i, competition="eng.1"))
    assert not web._display_opponent(o)
