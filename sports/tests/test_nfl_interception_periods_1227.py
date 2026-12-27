"""Exact hidden interceptions affect only the verified passer's requested PP periods."""
from copy import deepcopy
import json

import pytest

from sports import listed, listed_stats as scores
from sports.games import rush_receipts as rr
from sports.tests.test_nfl_terminal_1226 import passing, snap


PID, EID = "7", "701"
NOW = 1798280000
Q, H, GAME = "q1", "first_half", "full_game"


def replay(monkeypatch, mode="", scopes=(Q, H), cutoff=NOW):
    monkeypatch.setenv("SPORTS_NFL_RUSH_RECEIPTS_1226", "0" if mode == "off" else "1")
    plays, box = passing()
    actors = json.loads(plays[-1]["athletes"])
    actors.extend([dict(id=PID, role="forcedBy"), dict(id=PID, role="tackler")])
    plays[-1]["athletes"] = json.dumps(actors)
    box.update(rush_att=0, rush_yds=0, rush_td=0, rec=0, rec_td=0, rec_yds=0, rush_rec_td=0, fumbles_lost=0)
    if mode == "early":
        plays.insert(1, dict(plays.pop(), period=1))
    if mode == "absent":
        plays[0]["period"] = 2
        plays.insert(0, snap(6, 1, "Rush", 2, rusher="33"))
    if mode == "rush":
        plays.insert(1, dict(snap(6, 1, "Rush", -9, rusher=PID), penalty=1))
        box.update(rush_att=1, rush_yds=3, longest_rush=3)
    for seq, p in enumerate(plays, 1):
        p.update(seq=seq, offense_id="1", defense_id="2", scoring=0)
        p.setdefault("penalty", 0)
    boxes = {PID: box, "8": {"defensive_ints": 0 if mode == "conflict" else 1}}
    roster = {PID: dict(team_id="1", opp_id="2"), "8": dict(team_id="2"), "10": dict(team_id="2")}
    game = dict(event_id=EID, start=listed.iso(NOW-9000), ended_at=listed.iso(NOW-200),
                fetched_at=listed.iso(NOW-100), n_plays=len(plays))
    wanted = {PID: {(GAME, rr.UD_POINTS)} | {(s, rr.PP_NFL) for s in scopes}}
    extra = scores.football(plays, boxes, with_fantasy=True, parts=True)
    if mode == "old":
        extra[PID][Q]["pass_yds"] += 1
    if mode == "missing":
        extra[PID][Q].pop("rush_td")
    if mode == "prior":
        extra[PID][Q].update({rr.PP_NFL: 0.0, "_parts": [0] * 12})
    if mode == "bad_log":
        plays[1]["seq"] = 1
    if mode == "missing_defender":
        boxes.pop("8")
    receipts = {}
    if mode == "rush":
        item = dict(fetch=game["fetched_at"], values={PID: {"6": 3}}, seen={PID: NOW},
                    stamp=rr._stamp(game, plays))
        item["signature"] = rr._digest([EID, item["seen"], item["stamp"], item["values"]])
        monkeypatch.setattr(rr.store, "setting", lambda *a: json.dumps({"games": {EID: item}}))
        receipts = rr.available(None, cutoff)
        assert bool(receipts) == (cutoff >= NOW)
    reads = []
    monkeypatch.setattr(rr.store, "plays", lambda *a: reads.append(a) or plays)
    before = deepcopy((extra, boxes, plays, receipts))
    got, clocks = rr.overlay(None, game, extra, roster, boxes, wanted, receipts)
    assert before == (extra, boxes, plays, receipts)
    assert len(reads) == int(mode != "off")
    return got[PID], extra[PID], clocks


@pytest.mark.parametrize("mode,q,h", [("", 1.28, 2.44), ("early", .28, 1.44)])
def test_exact_interception_period_and_same_game_components(monkeypatch, mode, q, h):
    got, old, clocks = replay(monkeypatch, mode)
    assert not clocks and got[GAME][rr.PP_NFL] == got[GAME][rr.UD_POINTS] == 2.64
    for scope, yards, value in ((Q, 32, q), (H, 61, h)):
        assert rr.PP_NFL not in old[scope] and got[scope][rr.PP_NFL] == value
        assert got[scope]["_parts"] == [yards, 0, int(mode == "early")] + [0] * 9
        assert rr.UD_POINTS not in got[scope]
        assert {k: v for k, v in got[scope].items() if k not in (rr.PP_NFL, "_parts")} == old[scope]
    assert got["second_half"] == old["second_half"]


@pytest.mark.parametrize("mode", ["off", "conflict", "missing_defender", "bad_log"])
def test_no_verified_correction_no_change(monkeypatch, mode):
    got, old, clocks = replay(monkeypatch, mode)
    assert not clocks and got == old


@pytest.mark.parametrize("mode", ["absent", "prior", "old", "missing", "not_requested"])
def test_scope_requires_matching_components_participation_and_demand(monkeypatch, mode):
    got, old, clocks = replay(monkeypatch, mode, (H,) if mode == "not_requested" else (Q, H))
    assert not clocks and got[Q] == old[Q] and got[H][rr.PP_NFL] == 2.44


def test_underdog_full_game_does_not_request_periods(monkeypatch):
    got, old, clocks = replay(monkeypatch, scopes=())
    assert not clocks and got[GAME][rr.UD_POINTS] == 2.64
    assert got[Q] == old[Q] and got[H] == old[H]


def test_later_rush_proof_uses_its_own_clock(monkeypatch):
    got, old, clocks = replay(monkeypatch, "rush", cutoff=NOW - 1)
    assert not clocks and got[GAME][rr.PP_NFL] == 2.94
    assert got[Q] == old[Q] and got[H] == old[H]
    got, _, clocks = replay(monkeypatch, "rush")
    assert clocks == {(PID, Q): NOW, (PID, H): NOW}
    assert (got[Q][rr.PP_NFL], got[H][rr.PP_NFL]) == (1.58, 2.74)
