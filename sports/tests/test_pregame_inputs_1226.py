"""A pregame feature may not see a newer revision than the player's game log."""
import sqlite3
import time
from datetime import datetime, timedelta, timezone

import pytest

from sports.new_sports import cfb_role, facts, forecast, mlbwnba, store

NOW = datetime(2026, 9, 30, 12, tzinfo=timezone.utc)
LATER = NOW + timedelta(minutes=1)


def game(sport, n, value, *, corrected=False):
    provider = "mlb" if sport == "mlb" else "espn"
    start = NOW - timedelta(days=n + 2)
    seen = (start + timedelta(hours=8 if corrected else 6)).isoformat()
    stats = {"cfb": {"pass_att": value, "pass_cmp": 8}, "mlb": {"hits": value, "plate_appearances": 4},
             "wnba": {"ast": value, "min": 32}}[sport]
    return dict(sport=sport, event_id=f"{sport}:{provider}:{822000+n}", player_id=f"{sport}:{provider}:22",
                source=provider, name="Player", team="A", opponent="B", start=start.isoformat(), scope="full_game",
                observed_at=seen, known_at=seen, stats=stats, context={"completed": True, "position": "G",
                                                                     "batting_order": "300"})


@pytest.mark.parametrize("sport,field", [("cfb", "pass_att"), ("mlb", "hits"), ("wnba", "ast")])
def test_population_uses_same_import_cutoff_as_personal_history(tmp_path, sport, field):
    path = tmp_path / "history.db"
    original, changed = game(sport, 0, 1), game(sport, 0, 3, corrected=True)
    store.append(path, [original])
    store.append(path, [changed])
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT)")
        db.execute("INSERT INTO import_availability SELECT revision,? FROM observations WHERE observed=?",
                   (LATER.isoformat(), changed["observed_at"]))
    for moment, expected in ((NOW, 1), (LATER, 3)):
        at = moment.isoformat()
        own = store.history(path, sport, original["player_id"], as_of=at)
        assert len(own) == 1 and own[0]["stats"][field] == expected
        if sport == "cfb":
            trial = cfb_role._Passers(tmp_path, moment, time.monotonic() + 30, {})
            key = original["event_id"]
            assert trial.load({key: original["start"]})
            assert trial.events[key]["rows"] == [[original["player_id"], "A", expected]]
        else:
            older = (NOW - timedelta(days=30)).isoformat()
            rows = list(mlbwnba.store_rows(path, sport, older, at)())
            assert len(rows) == 1 and rows[0]["stats"][field] == expected


def cfb_doc(event_id, fid="f1"):
    return {"sport": "cfb", "rows": [{
        "identity": {"event_id": event_id, "player_id": "cfb:espn:22"},
        "offer": {"sport": "cfb", "scope": "full_game", "stat": "pass_att", "platform": "prizepicks",
                  "variant": "standard", "line": 27.5, "offer_id": "o1", "sides": {"over": {}, "under": {}}},
        "forecast": {"id": fid, "forecast_at": NOW.isoformat(), "version": forecast.VERSION,
                     "artifact_sha256": forecast.ARTIFACT_SHA256, "p_over": .3, "p_under": .7,
                     "p_push": 0., "projection": 19., "sample": 5},
        "policy": {"letters": False, "stake_units": 0, "slip_ok": False},
    }]}


@pytest.mark.parametrize("which", ["new_event", "new_receipt", "clock_rollback"])
def test_last_cfb_role_requires_same_game_and_forecast_at_a_valid_time(tmp_path, which):
    store.append(tmp_path / "cfb" / "history.db", [game("cfb", n, 32) for n in range(5)])
    env = {"SPORTS_CFB_ROLE": "1"}
    assert cfb_role.attach(tmp_path, cfb_doc("cfb:espn:9"), NOW, env) == 1
    assert cfb_role.attach(tmp_path, cfb_doc("cfb:espn:9"), LATER, env, seconds=0) == 1
    doc = cfb_doc("cfb:espn:8" if which == "new_event" else "cfb:espn:9", "f2" if which == "new_receipt" else "f1")
    moment = NOW - timedelta(seconds=1) if which == "clock_rollback" else LATER
    assert cfb_role.attach(tmp_path, doc, moment, env, seconds=0) == 0
    assert doc["rows"][0]["forecast"]["projection"] == 19


def test_cfb_rate_reports_only_games_with_the_offered_stat():
    rows = [game("cfb", n, 28) for n in range(11)]
    rows[0]["stats"].pop("pass_cmp")
    tab = cfb_role.table([(r["event_id"], r["player_id"], r["start"], "A", 28) for r in rows])
    pr = cfb_role.project("pass_cmp", rows, tab)
    assert pr["games"] == 10
    assert cfb_role.project("pass_att", rows, tab)["games"] == 11


@pytest.mark.parametrize("sport", ["mlb", "wnba"])
@pytest.mark.parametrize("bad", ["opponent", "start", "event", "finished", "started"])
def test_pregame_matchup_is_bound_to_the_same_scheduled_fixture(tmp_path, sport, bad):
    start = NOW + timedelta(hours=4)
    prefix = "mlb:mlb:" if sport == "mlb" else "wnba:espn:"
    ident = dict(event_id=prefix + "822003", team_id=1, opponent_id=2, source_start=start.isoformat())
    event = dict(id=ident["event_id"], start=start.isoformat(), sport=sport, status="scheduled",
                 teams=[{"id": 1, "history_tag": "A"}, {"id": 2, "history_tag": "B"}],
                 context={"probable_pitchers": {"home": {"id": 8, "fullName": "Home Pitcher"}}})
    if bad == "opponent":
        event["teams"][1]["id"] = 8
    elif bad == "start":
        event["start"] = (start + timedelta(hours=2)).isoformat()
    elif bad == "event":
        event["id"] = prefix + "822004"
    elif bad == "started":
        ident["source_start"] = event["start"] = NOW.isoformat()
    else:
        event["status"] = "final"
    facts.append(tmp_path, sport, "event", ident["event_id"], event, NOW.isoformat())
    assert mlbwnba.matchup(sport, tmp_path, ident, NOW, detail=True) == (None,) * 4


def test_wnba_position_prior_comes_from_an_actual_appearance():
    rows = [game("wnba", i + 1, 4) for i in range(6)]
    absent = game("wnba", 0, 1)
    absent["context"].update(position="C", did_not_play=True)
    absent["stats"] = {}
    tab = {"prior": {"assists|G": .3, "assists|C": .05}}
    ref = mlbwnba.project("wnba", "assists", rows, tab, at=NOW.isoformat())
    actual = mlbwnba.project("wnba", "assists", [absent, *rows], tab, at=NOW.isoformat())
    assert ref and actual == ref and ref["games"] == 6


@pytest.mark.parametrize("side", ["home", "away"])
def test_starts_only_pitching_estimate_does_not_survive_a_pitching_change(tmp_path, side):
    from sports.tests import test_mlbwnba_1220 as fx

    folder = tmp_path / "mlb"
    now = fx.NOW
    other = "home" if side == "away" else "away"
    starts = []
    for i in range(8):
        start = now - timedelta(days=2 + 5 * i)
        # The live population prior requires at least fifty usable starts.
        for j in range(7):
            event = 822000 + i * 10 + j
            starts.append(fx.mrow(str(22+j), event, start, team=147+j, opp=111+j, sp=True, bf=24, k=6,
                                  home=side == "home"))
            starts.append(fx.mrow(str(33+j), event, start, team=111+j, opp=147+j, home=other == "home"))
    store.append(folder / "history.db", starts)
    assert mlbwnba.refit(tmp_path, now, env={}, sports=("mlb",)) == {"mlb": "refit"}
    eid, fid = "mlb:mlb:900001", "nsf-" + "8" * 32
    ident = dict(event_id=eid, player_id="mlb:mlb:22", team_id=147, opponent_id=111,
                 source_start=fx.iso(now + timedelta(hours=4)))
    fx._receipts(tmp_path, fid, ident, sport="mlb", stat="pitcher_strikeouts", line=5.5)

    def post(at, own):
        lineup = {side: {"id": own}, other: {"id": 66}}
        clubs = [147, 111] if side == "away" else [111, 147]
        event = {"id": eid, "sport": "mlb", "start": ident["source_start"], "status": "scheduled",
                 "teams": [{"id": t} for t in clubs], "context": {"probable_pitchers": lineup}}
        facts.append(folder, "mlb", "event", eid, event, fx.iso(at))

    post(now - timedelta(minutes=30), 22)
    post(now + timedelta(seconds=30), 44)
    active = fx._doc(stat="pitcher_strikeouts", sport="mlb", line=5.5, fid=fid)
    assert mlbwnba.attach(tmp_path, "mlb", active, now, env={}) == 1
    assert active["rows"][0]["forecast"]["sample"] == 8
    replaced = fx._doc(stat="pitcher_strikeouts", sport="mlb", line=5.5, fid=fid)
    assert mlbwnba.attach(tmp_path, "mlb", replaced, now + timedelta(minutes=1), env={}) == 0
    assert replaced["counts"]["mw1_pitcher_changed"] == 1
    assert "shown_model" not in replaced["rows"][0]["forecast"]
