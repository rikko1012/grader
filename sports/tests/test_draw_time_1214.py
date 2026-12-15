"""Private pregame clock must match the actual draw and never impersonate ESPN."""

import copy

import pytest

from forecast_feedback import event_clock as ec, opportunity as op
from sports import expansion_challenger as ch
from sports.tests import test_event_clock_1214 as examples

T = examples.T
ISO = examples.ISO


def fixture(level):
    comp, tour = "atp_challenger", "atp"
    if level == "wta125":
        comp, tour = level, "wta"
    country = 301 if comp == "atp_challenger" else 302

    def person(pid):
        return dict(sportId=3, type=4, id=pid, name=f"player {pid}", score=-1)

    body = dict(
        countries=[dict(id=country, name=ch.LEVELS[country][0])],
        competitions=[dict(id=7, sportId=3, countryId=country, name="test")],
        games=[
            dict(
                sportId=3,
                competitionId=7,
                id=3,
                startTime=ISO(T + 1200),
                statusGroup=2,
                statusText="Scheduled",
                gameTime=-1,
                homeCompetitor=person(1),
                awayCompetitor=person(2),
            )
        ],
    )
    return comp, comp + ":" + tour + ":365scores:" + comp + ":7:3", body


@pytest.fixture(autouse=True)
def clocked(monkeypatch, tmp_path):
    monkeypatch.setenv("RENDER_SERVICE_ID", "test")
    monkeypatch.setattr(op, "MIN_FREE", 0)
    monkeypatch.setenv("SCOUT_OPPORTUNITY_CLOCKS", "1")
    old = ec._persist
    monkeypatch.setattr(
        ec, "_persist", lambda folder, sport, proofs, **kw: old(folder, sport, proofs, clock=lambda: T + 450)
    )


@pytest.mark.parametrize("level", ["atp_challenger", "wta125"])
def test_genuine_tennis_draw_clock_reaches_report(tmp_path, monkeypatch, level):
    comp, key, body = fixture(level)
    monkeypatch.setitem(examples.IDS, "tennis", key)
    examples.seed(tmp_path, "tennis")
    before = examples.view(tmp_path, "tennis")["rows"][0]
    assert not ec.log_schedule(tmp_path, "tennis", [examples.event("tennis")])
    matches = ch.parse_games(body, ISO(T + 400))[comp].matches
    assert ec.record("challenger", tmp_path, "tennis", body, matches, ISO(T + 400))["added"] == 1
    examples.settle(tmp_path, "tennis")
    assert examples.unverified(tmp_path, "tennis") == 0
    f = examples.view(tmp_path, "tennis")["rows"][0]
    assert f["row"] == before["row"] and f["digest"] == before["digest"]
    assert f["result"]["timing"]["source"]["source"] == "365scores"
    timing = f["result"]["timing"]
    timing["source"]["source"] = "espn"
    timing["digest"] = op.digest(timing["source"])
    with pytest.raises(ValueError):
        ec.confirmed(f, f["result"])


@pytest.mark.parametrize(
    "change",
    [
        "changed_player",
        "wrong_draw",
        "duplicate_game",
        "partial_score",
        "changed_group",
        "changed_time",
        "bad_event",
        "not_scheduled",
        "withdrawn",
        "wrong_type",
        "late_clock",
        "live",
    ],
)
def test_malformed_or_running_draw_cannot_confirm_a_forecast(change, tmp_path, monkeypatch):
    comp, key, body = fixture("wta125")
    monkeypatch.setitem(examples.IDS, "tennis", key)
    examples.seed(tmp_path, "tennis")
    matches = ch.parse_games(body, ISO(T + 400))[comp].matches
    g = body["games"][0]
    if change == "changed_player":
        g["homeCompetitor"]["id"] = 1011
    if change == "wrong_draw":
        g["competitionId"] = 71
    if change == "duplicate_game":
        body["games"].append(copy.deepcopy(g))
    if change == "partial_score":
        g["awayCompetitor"]["score"] = 0
    if change == "changed_group":
        g["statusGroup"] = 3
    if change == "changed_time":
        g["startTime"] = ISO(T + 700)
    if change == "bad_event":
        matches[0]["event_id"] = "wta:365scores:atp_challenger:7:3"
    if change == "not_scheduled":
        g["statusText"] = "Delayed"
    if change == "withdrawn":
        matches[0]["status"] = "withdrawn"
    if change == "wrong_type":
        g["gameTime"] = 3.0
    if change == "live":
        g["stages"] = [{"name": "Set 1"}]
    assert (
        ec.challenger(tmp_path, "tennis", body, matches, ISO(T + 500 if change == "late_clock" else T + 400))
        == 0
    )
    examples.settle(tmp_path, "tennis")
    assert examples.unverified(tmp_path, "tennis") == 1


def test_raw_import_only_seals_after_successful_current_phase(tmp_path, monkeypatch):
    _, _, body = fixture("atp_challenger")
    seen = []
    monkeypatch.setattr(ec, "record", lambda *args: seen.append(args[0]))
    for kept in (True, False):
        seen.clear()
        ch.collect({}, lambda *a, **kw: body, lambda f, c: kept, tmp_path, persist_backfill=lambda f, c: True)
        assert seen == (["challenger"] if kept else [])
