"""Current-offer tennis trials and new-forecast calibration have separate clocks."""
import copy

import pytest

from scripts import grading_tennis as gt, grading_tennis_trial as trial
from sports import expansion_forecasts as fc, expansion_research as research, pregame_calibration as pg
from sports.tests import test_forward_calibration_1213 as c, test_tennis_trial_1213 as t


def examples():
    o, f, fact = c.fixture()
    f["identity"].update(event_id=t.T["event_id"], player_id=t.A, competition=t.C)
    fact["event"].update(event_id=t.T["event_id"])
    fact.update(checked_at=pg.utc(c.T-30))
    event = dict(t.T, start=o["start"])
    b = {"offers":[o], "forecasts":{fc.offer_key(o):f}, "research":{research.key(o):fact},
         "forecasts_at":pg.utc(c.T-5)}
    return o, f, fact, event, b


def pair(b, event, **opts):
    flags = dict(scheduled_at=pg.utc(c.T-22), rules_known_at=t.K, registered_at=t.K,
                 fit_completed_at=pg.utc(c.T-4), clock=lambda:c.T)
    model = gt.fit(t.grouped()[0], fitted_at=t.L)
    return trial.issue(b, event, model, [t.CAL], **{**flags, **opts})


def test_paired_board_does_not_leak_into_forward_control_or_product():
    o, f, fact, event, b = examples()
    f["made_at"] = pg.utc(pg.OPEN-30)
    assert c.predict(o, f, fact)["reason"] == "pre_registration"
    original = copy.deepcopy(b)
    receipt = pair(b,[event])
    r = receipt["rows"][0]
    assert b == original and receipt["eligible_for_release"] is False
    assert r["reason"] is None and r["control"] == .6 and not r["control_after_pg04f_open"]
    assert not r["eligible_for_release"] and r["entry_ev"] is None
    assert r["policy"]=="pg05c-1" and r["calibration"] is None
    assert r["simulation"]["draws"]==4096 and not r["simulation"]["release_allowed"]
    assert 0 < r["candidate"] < 1
    assert c.predict(o, f, fact)["reason"] == "pre_registration"


def test_refuses_unproved_or_changed_identity_and_training_cutoff():
    o, f, fact, event, b = examples()
    assert pair(b,[event,event])["rows"][0]["reason"]=="missing_or_ambiguous_schedule"
    assert pair(b,[dict(event,status="final")])["rows"][0]["reason"]=="missing rules or schedule or already started"
    assert pair(b,[dict(event,start=t.T["start"])])["rows"][0]["reason"]=="offer mismatch"
    before = copy.deepcopy(event)
    before["participants"][1]["id"] = t.B + "4"
    assert pair(b,[before])["rows"][0]["reason"]=="exact fitted players required"
    assert pair(b,[event], clock=iter([c.T,c.T+301]).__next__)["rows"][0]["reason"]=="late_before_save"
    with pytest.raises(ValueError):
        pair(b,[event],scheduled_at=pg.utc(c.T+1))
    with pytest.raises(ValueError):
        pair(b,[event],fit_completed_at=pg.utc(c.T+1))
    with pytest.raises(ValueError):
        pair(b,[event],registered_at=t.P)
    fact["checked_at"] = pg.utc(c.T+42)
    assert pair(b,[event])["rows"][0]["reason"]=="research_stale"


@pytest.mark.parametrize(("key","val","reason"),[
    ("line",7,"forecast_mismatch"), ("model_version","unknown","other_model"),
    ("made_at",t.P,"pre_registration"), ("p_over",.8,"bad_mass")])
def test_never_compare_repriced_or_unmatched_inputs(key, val, reason):
    o,f,fact,event,b = examples()
    f[key] = val
    row = pair(b,[event])["rows"][0]
    assert row["reason"] == reason and "candidate" not in row
