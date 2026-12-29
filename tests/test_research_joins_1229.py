"""Already-published full-game opportunities must follow only identical verified appearances."""
from copy import deepcopy
import time

import pytest

from offer_contracts import new_sports_prices as prices
import player_research as research
from sports.tests.test_research_athlete_boxes import NOW, build
import workspace_newsports as web


def pair(tmp_path, monkeypatch, sport="cbb", primary="points", source="pts", other="assists", result="ast"):
    game, snap = build(tmp_path, sport, primary, source)
    first, = snap["rows"]
    first["link"] = {k: first["research_log"][k] for k in ("player_id", "event_id")}
    second = deepcopy(first)
    second["offer"].update(offer_id="other", stat=other, revision="c" * 64)
    second["row_id"] = prices.rid(second["offer"])
    second["research_log"]["stat"] = other
    second["research_log"]["games"][0][3] = game["stats"][result]
    second["research_log"]["games"][0][2] = ""
    snap["rows"].append(second)
    monkeypatch.setattr(web, "_SNAP", {})
    monkeypatch.setattr(web.remote, "call", lambda *a, **kw: (snap, None))
    monkeypatch.setattr(time, "time", NOW.timestamp)
    assert web._build(None, sport)[0] == 200
    status, card = web.line_doc(None, sport, "prizepicks", second["row_id"])
    assert status == 200
    return game, web._SNAP[sport]["index"]["prizepicks", first["row_id"]], card


@pytest.mark.parametrize("sport,stat,source,other,result,key,box", [
    ("wnba", "points", "pts", "assists", "ast", "shot_attempts", "fga"),
    ("cbb", "points", "pts", "assists", "ast", "three_attempts", "fg3a"),
    ("cfb", "pass_cmp", "pass_cmp", "pass_yds", "pass_yds", "pass_att", "pass_att"),
    ("nhl", "shots_on_goal", "shots_on_goal", "goals", "goals", "shifts", "shifts"),
    ("mlb", "hits", "hits", "total_bases", "total_bases", "plate_appearances", "plate_appearances"),
])
def test_verified_sibling_box(tmp_path, monkeypatch, sport, stat, source, other, result, key, box):
    game, sibling, card = pair(tmp_path, monkeypatch, sport, stat, source, other, result)
    before = deepcopy((sibling, card))
    row, = research.for_line(None, card)["series"]
    assert row["value"] == game["stats"][result]
    assert row["stats"][key] == game["stats"][box]
    assert row["opponent"] == web._past_games(sibling["row"], sport)[0]["opponent"]
    assert before == (sibling, card)


@pytest.mark.parametrize("case", [
    "prior_time", "prior_game", "prior_only", "upcoming_time", "team", "player", "held",
    "period", "revision", "duplicate", "value", "missing_link", "ladder", "opponent"])
def test_never_reuse_crossed_or_ambiguous_boxes(tmp_path, monkeypatch, case):
    game, sibling, card = pair(tmp_path, monkeypatch)
    row = sibling["row"]
    log = row["research_log"]
    if case == "prior_time":
        log["games"][0][1] = "2026-12-11T01:00:02+00:00"
    elif case == "prior_game":
        log["games"][0][0] = "cbb:espn:43708983"
    elif case == "prior_only":
        log["prior_only"] = True
    elif case == "upcoming_time":
        row["offer"]["start"] = "2026-12-11T12:00:00+00:00"
    elif case == "team":
        row["link"] = dict(row["link"], event_id="cbb:espn:2299")
    elif case == "player":
        row["link"] = dict(row["link"], player_id="cbb:espn:8899")
    elif case == "held":
        sibling["until"] = NOW.timestamp()
    elif case == "period":
        row["offer"]["scope"] = "first_half"
    elif case == "revision":
        row["offer"]["revision"] = "b" * 64
    elif case == "duplicate":
        log["games"] *= 2
    elif case == "value":
        log["games"][0][3] += 1
    elif case == "missing_link":
        row.pop("link", None)
    elif case == "ladder":
        row["price_ladder_only"] = True
    elif case == "opponent":
        card["history"]["series"][0]["opponent"] = "Other"
    got, = research.for_line(None, card)["series"]
    assert got["value"] == game["stats"]["ast"]
    assert got["stats"]["assists"] == game["stats"]["ast"] and "shot_attempts" not in got["stats"]


def test_disagreement_or_duplicate_final_preserves_original():
    from collections import defaultdict

    eid = "nhl:nhl:341"
    slot = "2026-12-10T02:00:00Z"
    by = {eid: {"series_id": eid, "value": 0}}
    game = {"event_id": eid, "start": slot, "volume": 18.75, "unit": "minutes", "value": 2}
    signals = defaultdict(lambda: defaultdict(set))

    def collect(rows):
        research._observed_context("nhl", {}, {"row": {}}, rows, {eid: slot}, by, signals)

    collect([game, game])
    assert not signals
    collect([game])
    proof = deepcopy(by)
    research._fill_context(proof, signals, "goals", {})
    assert proof[eid]["stats"]["minutes"] == 18.75
    collect([dict(game, volume=16)])
    research._fill_context(by, signals, "goals", {})
    assert "stats" not in by[eid]
