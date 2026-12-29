"""Auto-build's page must carry the exact native line through mixed CS2 holds."""
import json
from collections import OrderedDict

import pytest

import autobuild_log as log
import slip_audit


@pytest.fixture
def audit(tmp_path, monkeypatch):
    monkeypatch.setattr(log, "_SEEN", OrderedDict())
    monkeypatch.setattr(log, "_SEEDED", set())
    monkeypatch.setattr(log, "_FULL", [False])
    monkeypatch.delenv("AUTOBUILD_LOG", raising=False)
    path = tmp_path / "autobuild_log.jsonl"

    def run(*, app="underdog", target="underdog", period="maps12", slug="hltv-123",
            mutate=None, duplicate=False, held=True, reverse=False, status="settled", actual=17):
        hold = dict(player="Player", prop="hs", scope="12", match_slug="hltv-123", line=14.5, line_type="standard",
                    id=9, market_id="123" if target=="underdog" else "u1",
                    book="prizepicks" if target=="underdog" else "underdog", status="open", actual=None,
                    result=json.dumps({"rule_pending":{"rule":"forfeit_outside_scope","forfeited_maps":[3]}}))
        done = dict(hold, id=4, book=target, market_id="u1" if target=="underdog" else "123",
                    status=status, actual=actual, result=json.dumps({"source":"hltv"}))
        rows = ([hold] if held else []) + [done] + ([dict(done,id=5)] if duplicate else [])
        rows += [dict(done,id=18,match_slug="hltv-124",player="Other",line=10.5,actual=15,status="settled")]
        calls = []

        def read(slugs,cap):
            assert cap is None
            calls.append(slugs)
            return [row for row in (reversed(rows) if reverse else rows) if row["match_slug"] in slugs]

        monkeypatch.setattr(slip_audit.picklog, "rows_for_matches", read)
        leg = dict(sport="cs2", book=app, row_id="u1" if app=="underdog" else "pp:123",
                   player="Player", stat="hs", period=period, line_type="standard", side="under", line=14.5,
                   event="hltv:123", model_version="v1", revision="r1")
        other = dict(leg,player="Other",row_id="other",event="hltv:124",line=10.5,side="over",period="maps12")
        slip = dict(platform=app, entry_type="standard" if app=="underdog" else "power",legs=[leg,other])
        assert log.record(path,"2026-12-18T02:23:10Z",{},[slip],slug_of=lambda l: slug if l is leg else "hltv-124")==1
        if mutate:
            saved = json.loads(path.read_text(encoding="utf8"))
            saved["legs"][0].update(mutate)
            path.write_text(json.dumps(saved)+"\n",encoding="utf8")
        before = path.read_bytes()
        out = slip_audit.page("autobuild",n=2,paths={"autobuild":path})
        assert len(calls)==1 and path.read_bytes()==before
        assert "_cs2_offer" not in json.dumps(out)
        result, = out["slips"]
        assert result["legs"][1]["result"]=="hit"
        return result, result["legs"][0]
    return run


@pytest.mark.parametrize("target",["underdog","prizepicks"])
@pytest.mark.parametrize("slug",["hltv-123",None])
@pytest.mark.parametrize("reverse",[False,True])
def test_other_apps_hold_does_not_suppress_the_exact_offer(audit,target,slug,reverse):
    slip, leg = audit(app=target,target=target,slug=slug,reverse=reverse)
    assert (leg["result"],leg["actual"])==("miss",17)
    assert slip["result"]=="lost" and slip["legs_complete"]


@pytest.mark.parametrize("app",["underdog","prizepicks"])
def test_the_held_app_stays_pending(audit,app):
    s, l = audit(app=app,target="underdog" if app=="prizepicks" else "prizepicks")
    assert (l["result"],l["actual"],s["result"])==(None,None,"pending")


@pytest.mark.parametrize("opts",[
    {"duplicate":True}, {"period":"map1"}, {"period":"maps13"}, {"period":None},
    {"mutate":{"row_id":None}}, {"mutate":{"row_id":"u2"}}, {"mutate":{"line":15.5}},
    {"mutate":{"book":None}}, {"mutate":{"line_type":None}}, {"mutate":{"line_type":"alternate"}},
    {"mutate":{"stat":"kills"}}, {"mutate":{"player":"Another"}}, {"mutate":{"event":"hltv:444"}},
    {"mutate":{"offer_id":"conflict"}}, {"mutate":{"market_id":"different"}},
    {"mutate":{"market_type":"alternate"}}, {"mutate":{"pick_id":19}},
    {"mutate":{"platform":"prizepicks"}}, {"mutate":{"side":None}},
    {"app":"prizepicks","mutate":{"book":"underdog","row_id":"u1"}},
])
def test_incomplete_or_conflicting_identity_cannot_rescue_a_held_group(audit,opts):
    slip,l = audit(**opts)
    assert (l["result"],l["actual"],slip["result"])==(None,None,"pending")


@pytest.mark.parametrize("status,actual,label",[("push",14.5,"push"),("void",None,"void"),("settled",12,"hit")])
def test_exact_offer_result_and_total_stay_together(audit,status,actual,label):
    _,l = audit(status=status,actual=actual)
    assert (l["result"],l["actual"])==(label,actual)


def test_uncontested_older_receipt_keeps_the_same_own_line_rule(audit):
    _, l = audit(held=False,period=None,mutate={"row_id":None,"line_type":None,"line":17.5})
    assert (l["result"],l["actual"])==("hit",17)
