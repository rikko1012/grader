"""Full-distribution market forecast contract, statistical control untouched."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace as Obj

import pytest
import numpy as np

from forecast_feedback import price_fit as worker, opportunity as op
from gradecore import market_rivals as mr, price_law as law
from sports.model import forward, fwdrec
from sports.tests.test_market_rivals_1214 import quote, pack, row, base
from sports.tests.test_qb_workload_1215 import db, run  # native recorder / storage fixtures

AT = "2026-12-18T11:10:00Z"
KICK = "2026-12-18T14:10:00Z"
OLD = "2026-12-18T10:01:00Z"
PRE = "2026-12-18T11:09:30Z"
NEXT = "2026-12-18T11:10:20Z"


def fixture(book="fanduel", **kw):
    return quote(book, **dict(dict(observed_at=AT, known_at=AT, listed_start_utc=KICK,
                                    stat="points", line=1.5), **kw))


def prices(*quotes):
    values = worker._price_rows([pack(q) for q in quotes], op.ts(AT))
    return law.observations(mr._terms(fixture("underdog")), values, AT, KICK)


def context():
    o = fixture("underdog")
    distribution = [.11, .25, .35, .20, .09]
    r = dict(row(), baseline_at=AT, stat="points", issued=AT, known=AT, start=KICK, line=1.5,
             forecast_at=AT, components_sha="proof", candidate=1.5)
    checksum = forward._sha([round(float(v), 15) for v in distribution])[:16]
    b = base(forecast_id="f0", event_id="e0", player_id="p0", stat="points",
             artifact_version=r["version"], forecast_at=AT, line=1.5,
             distribution=(("pmf_lo",0),("pmf_sha",checksum)))
    role = dict(ok=True, pmf=[.25]*4, lo=0, mean=1.5, box_known_at=OLD,
                components=dict(minutes=dict(role={"basis":"recent_starter_rate"})))
    inputs = {("raw-game","raw-player"): (distribution, 1.91, True)}
    return r, o, b, role, [pack(fixture())], inputs, 0


def test_contract_and_input_identity():
    assert op.digest(json.loads(Path(law.__file__).with_name("price_law_1217.json").read_bytes())) == law.PROTOCOL
    good = fixture()
    line = prices(good)
    assert len(line) == 1 and len(prices(good, good)) == 1
    assert len(prices(good,fixture("betrivers"))) == 2
    for params in (dict(event_id="e2"),dict(scope="1q"),dict(player_id="p1"),dict(stat="assists"),
                   dict(observed_at=OLD,known_at=OLD),dict(source_updated_at=OLD),dict(known_at=NEXT),
                   dict(availability="closed"),dict(promotional=True),dict(sides=[]),
                   dict(variant="alternate"),dict(listed_start_utc=OLD)):
        assert prices(fixture(**params)) == []
    assert prices(fixture(observed_at=PRE, known_at=PRE), fixture(availability="closed",line=2.5)) == []
    assert prices(fixture(),fixture(line=2.5)) == []
    assert prices(fixture(),fixture(line=2.5,observed_at=NEXT,known_at=NEXT)) == line
    assert prices(fixture("unverified")) == []
    older = fixture(observed_at=PRE, known_at=PRE)
    assert prices(older, fixture(variant="alternate",availability="removed")) == []
    assert prices(older, fixture(line=3.5,variant="alternate",availability="removed")) == prices(older)


def test_actual_threshold_conditional_and_push():
    pmf = [.12, .45, .3, .13]
    assert prices(fixture(line=1)) == []  # NBA FanDuel push terms are unverified
    quotes = prices(fixture("betrivers", line=1))
    exact = law.project(pmf, 0, 1, quotes)
    nearby = law.project(pmf, 0, 1.5, quotes)
    assert exact["exact"] == 1 and nearby["exact"] == 0
    assert exact["book"]["over"] == pytest.approx(.5, abs=2e-6)
    assert exact["book"]["push"] > 0 and nearby["book"]["push"] == 0
    assert nearby["book"]["point"] == exact["book"]["point"]
    assert nearby["book"]["over"] == pytest.approx(.5 * (1-exact["book"]["push"]), abs=2e-6)
    assert exact["reason"] == "single_source"
    assert exact["prior"]["over"] > exact["prediction"]["over"] > exact["book"]["over"]
    assert nearby["prediction"]["point"] == exact["prediction"]["point"]
    with pytest.raises(ValueError):
        law.project(pmf, 0, 1., quotes + quotes)
    with pytest.raises(ValueError):
        law.project([.1,.5,.1],0,1.,quotes)
    assert law.project(pmf, 0, 1., prices(fixture(line=8.5)))["reason"] == "unattainable"


def test_disagreement_and_blended_support():
    p = [.05, .25, .40, .20, .10]
    q = prices(fixture(), fixture("betrivers",line=2.5))
    res = law.project(p, 0, 1, q)
    assert res["reason"] == "disagreement" and res["prediction"] is None
    mixed = law.project(p,0,1,[],(np.array([.25]*4),-1))
    assert mixed["opportunity"] and mixed["prediction"]["point"] == pytest.approx((2.05+.5)*.5)
    assert mixed["prediction"]["push"] == pytest.approx(.25)
    assert law.project(p,0,1,[])["prediction"] is None


def test_capture_is_once_and_uses_exact_pmf(monkeypatch):
    r, o, b, role, quotes, inputs, lo = context()
    original = copy.deepcopy(r)
    rec = Obj(_law_inputs=({("e0","p0","points"):quotes},inputs,lo))
    def attach(*args):
        return worker.attach(*args, ("raw-game", "raw-player"))
    changed = attach(rec,r,o,b,role)
    assert changed["price_law"]["opportunity"] and changed["price_law"]["exact"] == 1
    assert changed["price_law"]["prior"]["point"] == pytest.approx((1.91+1.5)/2)
    assert original == r and fwdrec._forecast_content(changed) == fwdrec._forecast_content(r)
    assert attach(rec,dict(r,first_observation=False),o,b,role).get("price_law") is None
    assert not attach(rec,r,o,b,dict(role,availability_observed_at=NEXT))["price_law"]["opportunity"]
    assert not attach(rec,r,o,b,dict(role,point_only=True))["price_law"]["opportunity"]
    assert not attach(rec,r,o,b,dict(role,flags=["team_changed"]))["price_law"]["opportunity"]
    b.reason_codes = ("statistical_only", "thin_history")
    assert not attach(rec,r,o,b,role)["price_law"]["opportunity"]
    b.reason_codes = ("statistical_only",)
    assert not attach(rec,r,o,b,dict(role,flags=["target_not_in_last3"]))["price_law"]["opportunity"]
    b.reason_codes = ("statistical_only","cal-mi")
    assert attach(rec,r,o,b,role) == r
    b.reason_codes = ("statistical_only",)
    b.distribution=(("pmf_lo",0),("pmf_sha","different"))
    assert attach(rec,r,o,b,role) == r
    b.distribution=context()[2].distribution
    monkeypatch.setenv("SPORTS_PRICE_LAW_NBA","0")
    assert attach(rec,r,o,b,role) == r
    monkeypatch.setenv("SPORTS_PRICE_LAW_NBA","1")
    rec._law_time = worker.BUDGET+1
    assert attach(rec,r,o,b,role) == r



def test_report_counts_fallback_nearby_pushes_and_versions():
    from scripts import distribution_report
    r, o, b, role, quotes, inputs, lo = context()
    r.update(protocol=op.PROTOCOL, offer="under1", revision="revision-1", sides_offered=["over","under"],
             raw_baseline_over=.64, raw_baseline_push=0, candidate_version="rotation", player="p0",
             known=AT, baseline=1.91, first_observation=True)
    price = worker.calculate(r,o,b,role,[pack(fixture(line=2.5))],inputs,lo,history_key=("raw-game","raw-player"))
    example = dict(r,price_law=price)
    out = dict(verified=True,status="played",actual=2)
    rows = [(example,out), (example,out), (dict(r, event="second"),out),
            (dict(r,event="third"),dict(out,verified=False)),
            (dict(r,line=2),out), (dict(r,event="fourth"),dict(out,status="void"))]
    result = distribution_report.summarize(rows, "price_law")
    assert result["counts"]["later_offer"] == 1
    assert result["counts"]["pending_void_or_unverified"] == 2
    assert result["comparisons"]["all"]["point"]["adjusted"] == 1
    assert result["comparisons"]["first_player_event"]["point"]["n"] == 2
    assert result["comparisons"]["compared_to_opportunity"]["point"]["adjusted"] == 1
    assert result["comparisons"]["all"]["point_direction"]["n"] == 2
    assert result["comparisons"]["nearby_single_market"]["point"]["adjusted"] == 1
    assert result["automatic_release"] is False
    price["as_of"] += 10
    with pytest.raises(ValueError):
        distribution_report.summarize(rows, "price_law")



@pytest.mark.parametrize("p", ([.99999999, .00000001], [.00000001, .99999999]))
def test_extreme_tail_remains_representable_in_report(p):
    from scripts import distribution_report
    result = law.project(p,0,.5,[],(p,0))
    assert 0 < result["prediction"]["over"] < 1
    distribution_report._valid(result["prediction"],dict(line=.5))



def test_optional_distributions_yield_to_control_and_qb_research(run, monkeypatch):
    calls = []
    def cap(n, size):
        calls.append(size)
        return size > calls[0] - 40
    run.rec._law_inputs = (None, None, 0)
    monkeypatch.setattr(run.rec, "_over_cap", cap)
    monkeypatch.setattr(worker, "attach",
                        lambda recorder, r, *args: dict(r, price_law={"example":"x"*90},
                                                        count_distribution={"day":123}))
    assert run.write() == 1
    stored = run.read()["rows"][0]["row"]
    assert "qb_workload" in stored and stored["baseline"] == 81
    assert "price_law" not in stored and "count_distribution" not in stored
    assert len(calls) == 2 and calls[0] > calls[1] and run.rec.c["distribution_no_space"] == 1



def test_expiry_between_statistical_forecast_and_capture():
    r, o, b, role, _, inputs, lo = context()
    newer = dict(r, issued=NEXT)
    age = "2026-12-18T10:40:10Z"
    q = fixture(observed_at=age, known_at=age)
    assert prices(q)
    result = worker.calculate(newer, o, b, role, [pack(q)], inputs, lo,
                              history_key=("raw-game","raw-player"))
    assert result["reason"] == "no_price" and result["prices"] == []
    assert result["opportunity"]


def test_elapsed_quote_does_not_destroy_original_seal(run, monkeypatch):
    run.rec._law_inputs = (None, None, 0)
    past = [("family","book",27.5,.5,100.,100.,120.)]
    monkeypatch.setattr(worker,"attach",lambda rec,r,*a: dict(r, price_law={
        "prices":past, "target_lock":op.ts(r["start"])}))
    assert run.write() == 1
    stored = run.read()["rows"][0]["row"]
    assert "price_law" not in stored and stored["price_law_error"] == "expired_by_seal"
    assert stored["baseline"] == 81 and "qb_workload" in stored


def test_target_lock_is_the_earliest_start_and_binds_without_prices():
    r, o, b, role, _, inputs, lo = context()
    for reported, expected in ((NEXT, NEXT), ("2026-12-18T14:30:00Z", KICK)):
        o.listed_start_utc = reported
        result = worker.calculate(r, o, b, role, [], inputs, lo, history_key=("raw-game", "raw-player"))
        assert result["target_lock"] == op.ts(expected)
        assert result["prediction"] and not result["prices"]
        assert worker.alive_through(result, op.ts(expected)-1, op.ts(KICK))
        assert not worker.alive_through(result, op.ts(expected), op.ts(KICK))
        assert not worker.alive_through(dict(result, target_lock=None), op.ts(AT), op.ts(KICK))


def test_target_closes_at_seal_keeps_original_data_and_byte_count(run, monkeypatch):
    run.rec._law_inputs = (None, None, 0)
    monkeypatch.setattr(worker, "attach", lambda rec, r, *a: dict(
        r, price_law={"prices":[], "target_lock":op.ts(r["issued"]), "version":worker.VERSION}))
    assert run.write() == 1
    page = run.read()["rows"][0]
    row = page["row"]
    assert "price_law" not in row and row["price_law_error"] == "expired_by_seal"
    assert row["baseline"] == 81 and "qb_workload" in row
    assert page["digest"] == op.digest(dict(registered=page["registered"], sealed=page["sealed"],
                                             forecasts=[row]))
    con = run.rec.con
    expected = con.execute("SELECT length(row_json) FROM rvs2_rows").fetchone()[0]
    expected += con.execute("SELECT length(detail_json) FROM rvs2_detail").fetchone()[0]
    assert con.execute("SELECT v FROM rvs2_meta WHERE k='bytes'").fetchone()[0] == expected


def test_budget_counts_only_skips_without_modifying_forecast(run, monkeypatch):
    run.rec._law_inputs = (None, None, 0)
    run.rec._law_time = worker.BUDGET
    monkeypatch.setattr(worker, "calculate", lambda *a, **kw: pytest.fail("over budget"))
    assert run.write() == 1
    row = run.read()["rows"][0]["row"]
    assert "price_law" not in row and "price_law_error" not in row
    assert "qb_workload" in row and run.rec.c["price_law_budget"] == 1
    assert run.write() == 0 and run.rec.c["price_law_budget"] == 1
    monkeypatch.setenv("SPORTS_PRICE_LAW_NFL", "0")
    assert worker.attach(run.rec, row, None, None, None, None) is row
    assert run.rec.c["price_law_budget"] == 1
