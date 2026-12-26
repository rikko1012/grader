"""The NHL report queue must account for every confirmed skater, even when only one is missing."""
from datetime import timedelta
import json

import pytest

from sports.new_sports import nhl_first_period as period, split_collect, store
from sports.tests.test_collector_recovery_1226 import EID, HockeyClient, NOW, hockey, migrated


def run(tmp_path, monkeypatch, *, missing=None, change=None):
    game, boxes, evidence = hockey()
    cursor = migrated(tmp_path, "nhl", boxes, checked_faces=True)
    target = cursor.parent/"history.db"
    who = boxes[1]["player_id"]
    client = HockeyClient([game])
    # Keep the unrelated faceoff cadence on its successful path.
    monkeypatch.setattr(split_collect.splits, "faceoffs", lambda *a: {(1, "4"): 2})
    def collect(game, client, pair, unreported=None):
        out = dict(evidence)
        if missing and missing():
            team, pos, total, seconds, shifts, played, count = out.pop(who)
            if change == "void":
                out[who] = team, pos, total, seconds, shifts, 0, 0
            elif change == "conflict":
                out[who] = team, pos, total+1, seconds, shifts, played, count
            elif change == "revised":
                out[who] = team, pos, total, seconds, shifts, played, count-1
            elif unreported is not None:
                unreported[who] = team, pos, total, count if change != "new_period" else 0
        return out
    monkeypatch.setattr(period, "collect", collect)
    def tick(at):
        result = split_collect.batch("nhl", None, tmp_path, client=client, clock=lambda:at)
        state = json.loads(cursor.read_bytes())[EID]
        return result, state, store.history(target, "nhl", who)[0]
    return tick


def test_partial_report_cools_down_then_recovers_without_touching_other_players(tmp_path, monkeypatch):
    missing = True
    tick = run(tmp_path, monkeypatch, missing=lambda: missing)
    first, state, row = tick(NOW)
    assert period.FIELD not in row["stats"] and "first_period" not in row["context"]
    assert first["new_rows"] == 3 and first["deferred"] == {"period_partial": 1}
    assert first["period_expected"] == 3 and first["period_verified"] == 2
    assert state["period_missing"] == 1 and state["period_checked"]
    assert state["next"] == NOW.timestamp()+6*3600
    missing = False
    assert not tick(NOW+timedelta(hours=6,seconds=-1))[0]["pages"]
    next_read, state, row = tick(NOW+timedelta(hours=6))
    assert next_read["new_rows"] == 1 and not next_read["deferred"]
    assert not state["period_missing"] and row["stats"][period.FIELD] == 1


@pytest.mark.parametrize("change", ["missing", "conflict", "new_period", "revised", "void"])
def test_only_an_unchanged_player_missing_shift_detail_keeps_the_original_fact(tmp_path, monkeypatch, change):
    missing = False
    tick = run(tmp_path, monkeypatch, missing=lambda: missing, change=change)
    first, _, before = tick(NOW)
    assert before["stats"][period.FIELD] == 1 and not first["deferred"]
    missing = True
    result, state, after = tick(NOW+timedelta(hours=12))
    if change == "missing":
        assert before == after and result["new_rows"] == 0
    elif change == "void":
        assert period.FIELD not in after["stats"] and after["context"]["first_period"][0] == 0
    elif change == "revised":
        assert after["stats"][period.FIELD] == 0
    else:
        assert period.FIELD not in after["stats"] and "first_period" not in after["context"]
    complete = change in ("void", "revised")
    assert bool(result["deferred"]) is not complete
    assert state["period_missing"] == int(not complete)


def test_persistently_partial_archive_game_returns_to_normal_cadence(tmp_path, monkeypatch):
    tick = run(tmp_path, monkeypatch, missing=lambda: True)
    now = NOW + timedelta(days=4)
    for days in (1, 7, 30, 30):
        report, state, _ = tick(now)
        assert report["deferred"] == {"period_partial":1}
        now += timedelta(days=days)
        assert state["next"] == now.timestamp()
        assert not tick(now-timedelta(seconds=1))[0]["pages"]



@pytest.mark.parametrize("partial", [False, True])
def test_prior_game_level_success_is_measured_locally_before_contacting_provider(tmp_path,monkeypatch,partial):
    missing = partial
    tick = run(tmp_path, monkeypatch, missing=lambda: missing)
    tick(NOW)
    p = tmp_path/"nhl"/"splits"/"progress.json"
    cursor = json.loads(p.read_text())
    for key in ("period_audit", "period_missing"):
        cursor[EID].pop(key, None)
    cursor[EID]["next"] = NOW.timestamp()+30*86400
    p.write_text(json.dumps(cursor))
    result, state, _ = tick(NOW+timedelta(minutes=1))
    assert result["period_audit_pending"] == result["period_unverified_games"] == result["pages"] == 0
    assert result["period_missing_skaters"] == result["period_incomplete_games"] == int(partial)
    assert state["period_missing"] == int(partial) and state["period_audit"] == 1
    assert state["next"] == NOW.timestamp() + (6*3600 if partial else 30*86400)
    quiet, _, _ = tick(NOW+timedelta(hours=5))
    assert quiet["pages"] == 0 and quiet["period_missing_skaters"] == int(partial)
    missing = False
    restored, _, _ = tick(NOW+timedelta(hours=6))
    assert restored["pages"] == int(partial) and restored["period_missing_skaters"] == 0


def test_missing_day_remains_counted_between_rechecks(tmp_path):
    _, boxes, _ = hockey()
    migrated(tmp_path, "nhl", boxes, checked_faces=True)
    c = HockeyClient([])
    for sec in (0, 60, 120):
        r = split_collect.batch("nhl",None,tmp_path,client=c,clock=lambda: NOW+timedelta(seconds=sec))
        assert r["period_unverified_games"] == 1 and r["period_incomplete_games"] == 0
        assert r["pages"] == int(sec==0)


def test_only_a_missing_shift_row_can_supply_a_weaker_detail_hint(monkeypatch):
    game, _, _ = hockey()
    roster = {4:(1, 14, "C"), 3:(1, 13, "C"), 6:(2, 16, "D"), 7:(2, 17, "G")}
    shots, first = {4:1, 3:2, 6:1}, {4:1, 3:0, 6:1}
    monkeypatch.setattr(period, "_shots", lambda *args: ({1:"home",2:"away"},roster,shots,first))
    monkeypatch.setattr(period, "_ice", lambda report,*args:report)
    reports = {"home":{14:(60,720,12)}, "away":{16:(0,600,10)}}
    unreported = {}
    proof = period.reconcile(game, {}, {}, reports, unreported=unreported)
    assert set(proof) == {"nhl:nhl:4"}
    assert unreported == {"nhl:nhl:3":(1, "C", 2, 0)}
    # Neither the goalie nor a skater with a shot but no ice can create a hint.
    assert not period.reconcile(game, {}, {}, {"home":{}, "away":{}})
