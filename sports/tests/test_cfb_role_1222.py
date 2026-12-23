"""cfb-role-1 (2026-12-22): a college quarterback is forecast from the games he started, not from his bench games."""
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from sports.new_sports import cfb_role, forecast, member, store

NOW = datetime(2026, 12, 23, 3, tzinfo=timezone.utc)
MOGA = [(17, 25), (9, 18), (8, 19), (4, 23), (2, 22), (40, 40), (26, 27), (44, 45)]          # his attempts, his team's


def game(i, pid, stats, team="UNM"):
    t = datetime(2026, 9, 6, tzinfo=timezone.utc) + timedelta(days=7 * i)
    at, seen = t.isoformat(), (t + timedelta(hours=6)).isoformat()
    return {"sport": "cfb", "source": "espn", "event_id": f"cfb:espn:{i}", "player_id": pid, "name": pid, "team": team, "opponent": "LIB",
            "start": at, "observed_at": seen, "known_at": seen, "scope": "full_game", "stats": stats, "context": {"completed": True}}


def passer(i, pid, att, **kw):
    return game(i, pid, {"pass_att": float(att), "pass_cmp": att * .6, "pass_td": 1.0, "pass_int": 0.0}, **kw)


@pytest.fixture()
def world():
    him = [passer(i, "cfb:espn:1", a) for i, (a, _) in enumerate(MOGA)]
    rest = [passer(i, "cfb:espn:2", t - a) for i, (a, t) in enumerate(MOGA) if t > a]
    rows = [(g["event_id"], g["player_id"], g["start"], g["team"], g["stats"]["pass_att"]) for g in him + rest]
    return him, cfb_role.table(rows)


def test_bench_games_do_not_set_a_starters_attempts(world):
    him, tab = world
    pr = cfb_role.project("pass_att", him, tab)
    assert cfb_role.MIN_GAMES == forecast.MIN_GAMES
    assert pr["starts"] == 3 and pr["games"] == 8 and 27 < pr["mean"] < 37           # his 40, 26, 44 and his team's starters
    old = sum(a for a, _ in MOGA) / 8
    assert old < 19
    p = cfb_role.shown(pr["pmf"], 34.5)
    assert 0.5 < p["under"] < 0.65 and p["over"] + p["under"] + p["push"] == pytest.approx(1)
    assert cfb_role.project("pass_cmp", him, tab)["mean"] == pytest.approx(pr["mean"] * .6, rel=.02)
    assert cfb_role.project("pass_att", him[:4], tab) is None                         # under five games: ns-base-3's row stands


def test_the_further_the_line_the_more_the_chance_gives_back():
    pmf = forecast.per_unit_pmf("count", 20.0, [1.0], 2.2)
    given = []
    for line in (21.5, 25.5, 30.5, 36.5):
        raw, new = forecast.at_line(pmf, line)["under"], cfb_role.shown(pmf, line)["under"]
        assert 0.5 < new < raw
        given.append(raw - new)
    assert given[0] < given[1]
    whole = cfb_role.shown(pmf, 20)
    assert whole["push"] == forecast.at_line(pmf, 20)["push"] and sum(whole.values()) == pytest.approx(1)


def test_a_quarterbacks_rushing_uses_his_starts_and_a_backs_uses_every_game(world):
    him, tab = world
    runs = [0, 1, 2, 1, 1, 9, 9, 9]
    qb = [dict(g, stats=dict(g["stats"], rush_att=float(r))) for g, r in zip(him, runs)]
    assert cfb_role.project("rush_att", qb, tab)["mean"] == pytest.approx(9)
    back = [game(i, "cfb:espn:9", {"rush_att": float(r)}) for i, r in enumerate([5, 5, 5, 5, 20, 20])]
    assert 13 < cfb_role.project("rush_att", back, tab)["mean"] < 20                  # recent games count more


def _board(root, him, env, stat="pass_att", line=34.5, seconds=20):
    path = root / "cfb" / "history.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    others = [passer(i, "cfb:espn:2", t - a) for i, (a, t) in enumerate(MOGA) if t > a]
    store.append(path, him + others)
    offer = {"sport": "cfb", "platform": "prizepicks", "offer_id": "n1", "stat": stat, "scope": "full_game", "variant": "standard",
             "line": line, "revision": "r1", "sides": {"over": {}, "under": {}}}
    f = {"id": "nsf-1", "version": forecast.VERSION, "artifact_sha256": forecast.ARTIFACT_SHA256, "forecast_at": NOW.isoformat(),
         "p_over": .04, "p_under": .96, "p_push": 0.0, "projection": 18.7, "sample": 8}
    row = {"row_id": "nsf-1", "offer": offer, "forecast": f, "identity": {"event_id": "cfb:espn:99", "player_id": "cfb:espn:1"},
           "policy": {"letters": True, "letter": "A+", "ga": "ga-1", "stake_units": 0.0, "slip_ok": False}}
    doc = {"sport": "cfb", "rows": [row], "counts": {}}
    return doc, cfb_role.attach(root, doc, NOW, env, seconds=seconds)


def test_the_board_row_shows_the_new_chance_at_no_stake_and_keeps_the_old_numbers(tmp_path, world):
    env = {"SPORTS_CFB_ROLE": "1"}
    doc, n = _board(tmp_path, world[0], env)
    f, pol = doc["rows"][0]["forecast"], doc["rows"][0]["policy"]
    assert n == 1 and f["shown_model"] == "cfb-role-1" and f["version"] == forecast.VERSION
    assert f["base"]["p_under"] == .96 and f["base"]["projection"] == 18.7 and f["projection"] > 27 and f["p_under"] < .65
    assert pol["letters"] and pol["ga"] and pol["stake_units"] == 0 and not pol["slip_ok"] and pol["letter"] != "A+"
    kept = member.regate(doc, env)["rows"][0]["policy"]
    assert kept["letter"] == pol["letter"]                                            # the read check keeps it
    with sqlite3.connect(tmp_path / "cfb" / cfb_role.SHOWN_DB) as con:
        got = con.execute("SELECT forecast_id, model, base_p_under FROM shown").fetchall()
    assert got == [("nsf-1", "cfb-role-1", .96)]
    kept = json.loads((tmp_path / "cfb" / cfb_role.TABLE_FILE).read_text())
    assert kept["version"] == "cfb-role-1" and len(kept["events"]) == 8


def test_a_build_without_time_shows_the_last_numbers_and_one_with_nothing_on_file_the_old_ones(tmp_path, world):
    """Production, Dec 22: one read of all 255 MB of history never ended inside its limit, so the board kept Under 96.1%."""
    env = {"SPORTS_CFB_ROLE": "1"}
    doc, n = _board(tmp_path / "a", world[0], env)
    first = doc["rows"][0]["forecast"]
    again = {"sport": "cfb", "counts": {}, "rows": [dict(doc["rows"][0], forecast=dict(first["base"], id="nsf-1", version=forecast.VERSION,
             artifact_sha256=forecast.ARTIFACT_SHA256, forecast_at=NOW.isoformat()))]}
    assert cfb_role.attach(tmp_path / "a", again, NOW + timedelta(minutes=1), env, seconds=0) == 1
    assert again["rows"][0]["forecast"]["p_under"] == first["p_under"] and again["counts"]["cfb_role_last"] == 1
    late, n = _board(tmp_path / "b", world[0], env, seconds=0)
    assert n == 0 and late["rows"][0]["forecast"]["p_under"] == .96 and late["counts"]["cfb_role_pending"] == 1


def test_only_the_games_of_teams_on_the_board_are_read(tmp_path, world):
    far = [passer(i, f"cfb:espn:{50 + i}", 30, team="OTHER") for i in range(20, 24)]
    doc, n = _board(tmp_path, world[0] + far, {"SPORTS_CFB_ROLE": "1"})
    kept = json.loads((tmp_path / "cfb" / cfb_role.TABLE_FILE).read_text())
    assert n == 1 and sorted(kept["events"]) == [f"cfb:espn:{i}" for i in range(8)] and list(kept["teams"]) == ["UNM"]


def test_off_and_other_stats_leave_the_row_alone(tmp_path, world):
    for env, stat in (({}, "pass_att"), ({"SPORTS_CFB_ROLE": "0"}, "pass_att"), ({"SPORTS_CFB_ROLE": "1"}, "rush_td")):
        doc, n = _board(tmp_path / (stat + str(len(env))), world[0], env, stat)
        assert n == 0 and doc["rows"][0]["forecast"]["p_under"] == .96 and "shown_model" not in doc["rows"][0]["forecast"]
    assert not cfb_role.serves("cbb", "pass_att", {"shown_model": "cfb-role-1"})


def test_a_release_judged_on_the_old_chances_gives_these_rows_no_stake(monkeypatch):
    from gradecore import new_sports_policy as nsp
    real = nsp.grade
    monkeypatch.setattr(nsp, "grade", lambda *a, **k: {k2: v for k2, v in dict(real(*a, **k), letters=True, letter="A", stake_units=1.0,
                                                                                slip_ok=True).items() if k2 != "ga"})
    offer = {"platform": "prizepicks", "stat": "pass_att", "scope": "full_game", "variant": "standard", "line": 34.5, "sides": {"over": {}, "under": {}}}
    r = {"outcome_probs": {"over": .3, "under": .7, "push": 0.0}, "version": forecast.VERSION, "artifact_sha256": forecast.ARTIFACT_SHA256,
         "shown_model": "cfb-role-1", "projection": 30.0, "inputs": []}
    pol = member._policy("cfb", offer, r, {})
    assert not pol["letters"] and pol["stake_units"] == 0 and not pol["slip_ok"]
