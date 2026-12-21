"""A successful evaluation can lose settled rows to corrections. Pauses cover cached displays too."""
import json

import pytest

from sports.new_sports import member, valcod_release as vr
from sports.tests import test_new_sports_member_1211 as M


@pytest.mark.parametrize("sport,stat,scope,switch", [
    ("wnba", "points", "full_game", "SCOUT_NEW_SPORTS_PRIZEPICKS"),
    ("cbb", "points", "full_game", "SCOUT_NEW_SPORTS_SHADOW"),
    ("valorant", "kills", "maps1_2", "SCOUT_VALCOD_PP_RULES"),
    ("cod", "kills", "map1", "SCOUT_NEW_SPORTS_PRIZEPICKS"),
])
def test_pause_suppresses_band_on_a_warm_board(tmp_path, sport, stat, scope, switch):
    M.clock()
    env = M.on(sport)
    o = M.offer(sport, "band", stat=stat, scope=scope)
    M.offers_file(tmp_path, sport, [o])
    M.put(tmp_path, M.receipt(o, p_over=.60))
    member.run(tmp_path, env=env, sports=[sport])

    def row(config):
        status, body = member.board(tmp_path, sport, env=config)
        assert status == 200
        return M.joined(json.loads(body))[0]

    active = row(env)
    assert active["model_grade"] == "B+"
    assert row({**env, switch: "0"}) == {k: v for k, v in active.items() if k != "model_grade"}
    assert row(env) == active


def test_a_correction_or_clock_reversal_restarts_the_streak():
    day = vr.STREAK_GAP_S
    history = [[day, 320], [day * 2, 370], [day * 3, 420]]
    assert vr._streak(history, True, day * 4, 419) == [[day * 4, 419]]
    assert vr._streak(history, True, day * 3 - 1, 430) == [[day * 3 - 1, 430]]
    assert vr._streak(history, True, day * 4, 420) == history


def test_board_does_not_cache_a_grade_when_esports_authority_changes_midread(tmp_path, monkeypatch):
    M.clock()
    sport = "valorant"
    o = M.offer(sport, "band", stat="kills", scope="maps1_2")
    env = M.on(sport, art=M.artifact(tmp_path, sport=sport, stat="kills", scope="maps1_2"))
    M.offers_file(tmp_path, sport, [o])
    M.put(tmp_path, M.receipt(o, p_over=.72))
    member.run(tmp_path, env=env, sports=[sport])
    member._BOARD.pop(sport, None)
    first, second = ("before",), ("after",)
    keys = iter([first, second])
    monkeypatch.setattr(vr, "board_key", lambda *args: next(keys))
    st, body = member.board(tmp_path, sport, env=env)
    assert st == 200
    assert not M.joined(json.loads(body))[0]["policy"]["letters"]
    assert sport not in member._BOARD
    monkeypatch.setattr(vr, "board_key", lambda *args: second)
    st, body = member.board(tmp_path, sport, env=env)
    assert st == 200 and M.joined(json.loads(body))[0]["policy"]["letters"]


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
