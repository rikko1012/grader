"""Only proven, pre-lock roster context travels beside each new CS2 forecast."""
import copy
import json
import sqlite3
import zlib
from datetime import datetime, timezone, timedelta

import pytest

import cs2_roster_observation as obs
import picklog
import roles


def now(delta=0):
    return (datetime.now(timezone.utc) + timedelta(seconds=delta)).isoformat(timespec="seconds")


@pytest.fixture
def data(monkeypatch):
    team = "Team A"
    teammates = {"P2": 1.2, "P3": 1.08, "P4": .97, "P5": .91}
    cache = dict(team=team, team_match=True, wiki="Star", roles=["IGL"], igl=True, updated=now()[:10])
    monkeypatch.setitem(roles._HLTV, "rows", {"star": [cache]})
    monkeypatch.setattr(roles, "refresh_hltv", lambda: pytest.fail("No I/O allowed"))
    return dict(player_block=dict(player=dict(id=9, slug="hltvp-9", nick="Star"), data_source="hltv",
                                  playing_for=team, profile_team=team, current_team=team, roster_confirmed=True,
                                  lineup_check=dict(team_roster=5, on_team_roster=True, last_lineup_overlap=5),
                                  roster=["Star", *teammates], teammate_ratings=teammates),
                grader_inputs=dict(rating=1.05, teammate_ratings=list(teammates.values()), is_igl=False,
                                   roster_confirmed=True),
                next_match=dict(slug="hltv-12345", opponent="Team B", start=now(3600)),
                book=dict(book="underdog", market_id="k", start=now(3600), quote=dict(price_over=-113)),
                grade=dict(prop="kills", line=28.5, line_type="standard", p_more=.58, p_less=.42,
                           lambda_final=30., scope="12", detail={}))


def test_positive_observations_are_sourced_and_never_used_as_grader_inputs(data):
    snapshot = copy.deepcopy(data)
    x = obs.capture(data)
    assert x["listing"] == dict(source="player_roles", wiki="Star", checked_day=now()[:10], igl=True)
    assert x["player_id"] == 9 and x["team"] == "Team A" and x["roster_rank"] == 3
    assert x["observed_at"] < data["next_match"]["start"]
    assert "starting_lineup" not in x
    assert data == snapshot


@pytest.mark.parametrize("patch", [dict(team="Team A Academy"), dict(team_match=False), dict(updated=now(86400)[:10]),
                                    dict(updated=now(-350000)[:10]), dict(igl=None), dict(wiki="Other")])
def test_name_team_and_listing_date_are_required(data, patch):
    roles._HLTV["rows"]["star"][0].update(patch)
    assert "listing" not in obs.capture(data)


def test_conflicts_and_substitutions(data):
    rows = roles._HLTV["rows"]["star"]
    rows.append(dict(rows[0], igl=False))
    assert "listing" not in obs.capture(data)
    data["player_block"]["standin_for"] = "Team A"
    assert obs.capture(data) is None
    data["grader_inputs"]["standin_for"] = "Team A"
    data["player_block"]["profile_team"] = "Other"
    x = obs.capture(data)
    assert x["standin_for"] == "Team A" and "roster_rank" not in x and "listing" not in x


@pytest.mark.parametrize("mutation", [
    lambda d: d["player_block"].update(benched=["P3"]),
    lambda d: d["player_block"]["teammate_ratings"].update(P6=.78),
    lambda d: d["player_block"]["lineup_check"].update(last_lineup_overlap=4),
    lambda d: d["player_block"]["teammate_ratings"].pop("P2"),
    lambda d: d["grader_inputs"].update(teammate_ratings=[1.2, True, .97, .91]),
    lambda d: d["grader_inputs"].update(roster_confirmed=False),
    lambda d: d["player_block"].update(roster=["Star", "P2", "P3", "P4", "Sub"]),
])
def test_no_rank_without_complete_corresponding_roster(data, mutation):
    mutation(data)
    assert "roster_rank" not in obs.capture(data)


def test_both_locks_and_hltv_id_must_match(data):
    for obj in ("next_match", "book"):
        changed = copy.deepcopy(data)
        changed[obj]["start"] = now(-1)
        assert obs.capture(changed) is None
    data["player_block"]["player"]["id"] = 2
    assert obs.capture(data) is None


def test_first_and_changed_forecasts_remain_separate(data, tmp_path, monkeypatch):
    monkeypatch.setattr(picklog, "DB", tmp_path / "picks.db")
    monkeypatch.setattr(picklog, "_SCHEMA_OK", [False])
    monkeypatch.setattr(picklog, "data_revision", lambda: "mock")
    monkeypatch.setattr(picklog, "_vm2_prefetch", lambda _: None)
    verdict = dict(state="GRADE", side="More", p=.58, grade="B", units=0.)
    monkeypatch.setattr(picklog, "_shadow_forecast", lambda *_: False)
    row = picklog.pick_row(obs.for_log(data), verdict)
    assert json.loads(zlib.decompress(row["_gi"])) == data["grader_inputs"]
    first = json.loads(row["_quote"])["roster_observation"]
    assert first["listing"]["igl"] and not data["grader_inputs"]["is_igl"]
    assert first["observed_at"] <= row["logged_at"] and row["units"] == 0
    assert "roster_observation" not in row["factors"]
    assert data["book"]["quote"] == {"price_over": -113}
    pid = picklog.write_row(row)
    roles._HLTV["rows"]["star"][0]["igl"] = False
    assert picklog.write_row(picklog.pick_row(obs.for_log(data), verdict)) == pid
    data["grade"]["lambda_final"] += 1.
    assert picklog.write_row(picklog.pick_row(obs.for_log(data), verdict)) == pid
    with sqlite3.connect(tmp_path / "picks.db") as db:
        assert db.execute("SELECT factors FROM picks").fetchone()[0] == row["factors"]
        rows = db.execute("SELECT model_version,quote,units FROM forecasts ORDER BY id").fetchall()
        assert len(rows) == 2
        assert all(v == picklog.MODEL_VERSION and u == 0 for v, _, u in rows)
        assert [json.loads(x)["roster_observation"]["listing"]["igl"] for _, x, _ in rows] == [True, False]


def test_board_logging_failure_keeps_original_pick(data, monkeypatch):
    # Execute exactly the board call site with no worker, imports of server or network.
    from pathlib import Path
    import textwrap
    source = (Path(__file__).parents[1] / "server.py").read_text(encoding="utf8")
    start = source.index("                            # Board log only;")
    end = source.index("                            if not grade_display.bo3_shadow(g):", start)
    statement = compile(textwrap.dedent(source[start:end]), "board log", "exec")
    calls = []
    monkeypatch.setattr(picklog, "log_async", lambda res, v, test: calls.append((res, v, test)))
    args = dict(res=data, v="same", picklog=picklog)
    exec(statement, args)
    observed = calls.pop()
    assert observed[0] is not data and observed[1:] == ("same", 2)
    assert "roster_observation" in observed[0]["book"]["quote"]
    assert "roster_observation" not in data["book"]["quote"]
    monkeypatch.setattr(obs, "capture", lambda r: 1 / 0)
    exec(statement, args)
    assert calls.pop() == (data, "same", 2)
