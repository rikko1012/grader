"""No new decision path. Fixed calibrator plus a bounded pre-match receipt."""
import copy
import json
import time
from types import SimpleNamespace

import pytest

from scripts import fit_pregame_calibration as fit
from sports import expansion_board as boards, expansion_forecasts as fc, expansion_research as research
from sports import pregame_calibration as pg
from sports.expansion_offers import finish
from sports.tests.test_expansion_settle import svc, env, _get, _auth  # noqa: F401

T = pg.OPEN + 400
URL = "/api/sports/admin/expansion/forward?sport=tennis"


def fixture(sport="tennis", line=1.5, both=True):
    tennis = sport == "tennis"
    sides = {"over": {"multiplier": .8}}
    if both:
        sides["under"] = {"multiplier": 1.2}
    o = finish(dict(
        sport=sport, stat="sets_won" if tennis else "passes_attempted", scope="full_game",
        platform="underdog" if tennis else "prizepicks", offer_id="id", variant="balanced" if tennis else "standard",
        start=pg.utc(T+3900), event_id="provider-id", player_id="provider-pid", observed_at=pg.utc(T-1),
        sides=sides, line=line,
    ))
    ident = dict(event_id="event", player_id="player", competition="event-tour")
    f = dict(model_version=pg.CONTROL, identity=ident, id="f1", calibrated=False, grade="B",
             settlement_scope=None if tennis else "regulation", history_scope="full_game" if tennis else "regulation",
             made_at=pg.utc(T-80), side="over", p_over=.6, p_under=.4, p_push=0., p_side=.6, projection=2.,
             offer_revision=o["revision"], **{k:o[k] for k in ("sport","stat","scope","line","platform","offer_id","start")})
    fact = dict(identity=ident, event=dict(event_id="event", status="scheduled", start=o["start"]))
    return o, f, fact


def predict(o, f, fact):
    return pg.prediction(o, f, T, T-4, fact)


@pytest.mark.parametrize("sport", ["tennis","soccer"])
def test_receipt_has_two_outcomes_and_no_stake_authority(sport):
    args = fixture(sport)
    before = copy.deepcopy(args)
    r = predict(*args)
    assert r["reason"] is None and r["candidate"] + r["candidate_under"] == pytest.approx(1.)
    assert r["control"] == .6 and r["side"] == "over"
    assert r["offered"] == {"over": True, "under": True}
    assert r["multipliers"]["under"] == 1.2
    assert r['policy_hash'] and r['rule_hash'] and r['feature_cutoff'] is None
    assert r["p_void"] is r["entry_terms"] is r["entry_id"] is r["entry_ev"] is None
    assert not r["eligible_for_release"] and r["calibration"] == pg.CALIBRATION
    assert args == before
    assert pg.frozen()[sport]["counts"]["train"] == (15533 if sport == "tennis" else 11492)


@pytest.mark.parametrize("target,change,reason", [
    ("f", dict(made_at=pg.utc(T+1)), "stale_publication"),
    ("f", dict(made_at=pg.utc(pg.OPEN-1)), "pre_registration"),
    ("f", dict(offer_revision="changed"), "forecast_mismatch"),
    ("f", dict(model_version="unknown"), "other_model"),
    ("f", dict(calibrated=True), "other_model"),
    ("f", dict(line=4), "forecast_mismatch"),
    ("f", dict(side="under"), "control_unavailable"),
    ("f", dict(p_over=False), "bad_mass"),
    ("f", dict(p_push=.1), "bad_mass"),
    ("f", dict(p_side=.4), "wrong_probability_basis"),
    ("f", dict(p_over=0,p_push=1,p_under=0), "bad_mass"),
    ("o", dict(line=4), "offer_revision_mismatch"),
    ("o", dict(observed_at=pg.utc(T-301)), "stale_quote"),
    ("o", dict(observed_at=pg.utc(T+1)), "stale_quote"),
    ("o", dict(source_updated_at=pg.utc(T+1)), "future_price"),
    ("fact",dict(identity={"event_id":"other"}), "changed_identity"),
    ("fact",dict(event={"status":"finished"}), "schedule_unconfirmed"),
    ("fact",dict(schedule_history={}), "schedule_conflict"),
])
def test_cannot_backdate_or_guess(target, change, reason):
    o, f, fact = fixture(both=False)
    dict(f=f, o=o, fact=fact)[target].update(change)
    r = predict(o, f, fact)
    assert r["reason"] == reason and "candidate" not in r


def test_offered_vs_unknown_decided_mass_and_exact_boundary():
    o, f, fact = fixture(line=2, both=False)
    f.update(p_over=.54, p_under=.36, p_push=.1)
    assert predict(o, f, fact)["control"] == pytest.approx(.6)
    flags = predict(o, f, fact)["offered"]
    assert pg.classify("over", "under", flags) == "flip_unavailable"
    assert pg.classify("under", "over", flags) == "flip_offered"
    assert pg.classify("over", "under", {}) == "availability_unknown"
    assert pg.classify("over", "over", flags) == "unchanged_offered"
    assert predict(o,None,fact)["reason"] == "no_exact_forecast"
    o.pop("revision")
    o.update(start=pg.utc(T+1799))
    assert predict(finish(o),f,fact)["reason"] == "late"
    assert pg.prediction(o,f,pg.END,T-4,fact)["reason"] == "outside_window"


def test_pre_registered_solver_reconstructs_and_never_uses_future_results():
    assert fit.PROTOCOL == pg.REGISTERED
    assert pg.utc(pg.OPEN) == "2026-12-14T00:00:00Z"
    assert pg.utc(pg.END) == "2027-01-14T00:00:00Z"
    x = dict(s="tennis", v=pg.CONTROL, event="e", player="p", line=1.5, stat="sets_won", period="full_game",
             variant="unknown", route=pg.CONTROL, evidence="offer_id_historical_review", app="underdog",
             outcome="over", actual=2, at=T-100000, t=T-98000, p=.6, settled=T-96000)
    seen = [dict(x, id=i, event=str(i//4),p=.65 if i%2 else .55,
                 outcome="over" if i%3 else "under", actual=2 if i%3 else 1) for i in range(60)]
    freeze = fit.train(seen,"tennis")
    coeff = next(iter(freeze["fits"].values()))
    assert coeff["events"] == 15 and 0 < pg.adjust(.5, coeff) < 1
    for later in (fit.CUTOFF, fit.CUTOFF + 60, None):
        warm = fit.train(seen + [dict(x, id="late", settled=later)],"tennis")
        assert warm["fits"] == freeze["fits"] and warm["counts"]["timing"] == 1
    assert fit.coefficient(seen[:-1])["reason"] == "warmup"
    with pytest.raises(ValueError):
        fit.train(seen+seen,"tennis")


def test_bounded_append_only_paging_does_not_change_old_decisions(svc, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    directory = boards.root("tennis")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / pg.STORE
    row = predict(*fixture())
    assert _get(svc,URL)[0] == 401
    assert _get(svc,URL,_auth())[0] == 403
    assert _get(svc,URL,_auth("admin"))[1]["through"] == 0
    assert not path.exists()
    write = lambda rows: pg.write_rows(path, rows, time.monotonic()+3,clock=lambda:T)
    assert write([row,dict(row, issued=pg.utc(T+10))])["added"] == 1
    second = dict(row,revision="changed")
    assert write([second])["last"] == 2
    code, doc, _ = _get(svc, URL+"&limit=1", _auth("admin"))
    assert code == 200 and doc["next"] == 1 and doc["rows"] == [dict(row,seq=1)]
    assert write([dict(row, reason="later_hold")])["last"] == 3
    page = pg.export("tennis", 1, 2, 2)
    assert page["rows"] == [dict(second,seq=2)] and page["next"] is None
    assert pg.write_rows(path,[row],0)["state"] == "deadline"
    monkeypatch.setattr(pg,"FREE",2**60)
    assert write([row])["state"] == "storage_hold"
    for bad in ("&limit=121","&after=-1","&through=4","&after=2&through=1","&season=1"):
        assert _get(svc,URL+bad,_auth("admin"))[0] == 400


def test_capture_from_committed_publication_and_rollback(monkeypatch,tmp_path):
    o, f, fact = fixture()
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SPORTS_FORWARD_CAL_1213","1")
    monkeypatch.setattr(pg, "time", SimpleNamespace(time=lambda:T,monotonic=time.monotonic))
    monkeypatch.setattr(boards, "board", lambda _: (200,dict(sport="tennis",offers=[o])))
    monkeypatch.setattr(research, "saved",lambda _:{"players":{research.key(o):fact}})
    when = pg.utc(T-4)
    directory = boards.root("tennis")
    directory.mkdir(parents=True,exist_ok=True)
    source = directory/"forecasts.json"
    source.write_text(json.dumps({"sport":"tennis","at":when,"forecasts":{fc.offer_key(o):f}}))
    original = source.read_bytes()
    capture = lambda cycle: pg.capture("tennis",cycle,time.monotonic()+2)
    assert capture(pg.utc(T))["state"] == "publication_changed"
    assert capture(when)["counts"] == {"pair":1}
    assert capture(when)["added"] == 0
    monkeypatch.setenv("SPORTS_FORWARD_CAL_1213","0")
    assert capture(when)["state"] == "off"
    assert source.read_bytes() == original
    assert not (directory/"forecasts.db").exists()
