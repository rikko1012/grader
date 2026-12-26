from datetime import datetime, timezone

import pytest
import publication_watch as pw

T = 1798276500
STAMP = datetime.fromtimestamp(T, timezone.utc).isoformat()
Z = STAMP.replace("+00:00", "Z")


def feed(state):
    return {"sources":{"prizepicks":{"ok":True, "combined":True, "checked_at":STAMP,
            "ladder":{"at":Z, "state":"read", "groups":5023, "prices":7205}}},
            "pp_ladder":{"at":Z, "state":state,
                         "linked":[["example","r", [1,2]]], "extra":[[{},[3]],[{},[4]]],
                         "counts":{"linked_groups":1,"extra_groups":2,"more_groups":3,
                                   "linked_prices":2,"extra_prices":2,"more_prices":5}}}


def emit(state, now, prev=None, *, show=True, replace=None, linked=True):
    doc = feed(state)
    if replace:
        replace(doc)
    data = pw.advance(prev, [], now)
    index = {1:{"ladder":[{}]}} if linked else {}
    pw.alternates(data, prev, doc, now, index, [{}] if show else [], {"all":["1"],"source_groups":3,"source_prices":5}, True)
    return {"publication_watch":data,"at":now}


def judge(snap, mem, now):
    return pw.judge("soccer", {"publication":pw.summary(snap)}, mem, now, "good", "", False, 540)


@pytest.mark.parametrize("state,note", [
    ("unmatched","do not match"), ("limited","response limit"), ("unread","could not be read")])
def test_selection_alarm_and_consecutive_success(state, note):
    broken = emit(state,T+1)
    assert judge(broken, {}, T+15)[0]=="look"
    level, detail, pending = judge(broken, {}, T+65)
    assert level=="wrong" and note in detail and pending
    closed = emit("read", T+87, broken)
    mem = {}
    assert judge(closed, mem, T+91)[0]=="look"
    assert "coverage_recovered" not in mem
    judge(closed, mem, T+650)
    assert "coverage_recovered" not in mem
    updated = emit("read", T+200, closed)
    judge(updated, mem, T+655)
    assert mem["coverage_recovered"]["coverage_soccer"]==[[T+1,T+655]]


def test_no_false_positives_from_valid_zero_or_old_workers():
    assert not pw.summary(emit("empty",T+15,show=False,linked=False))
    assert not pw.summary(emit("read",T+15,replace=lambda d:d["sources"]["prizepicks"].pop("ladder")))
    assert not pw.summary(emit("read",T+15))
    assert not pw.summary(emit("read",T+300,show=False))


def test_carry_and_quote_fallback_do_not_clear_previous_alarm():
    first = emit("read",T+5,show=False)
    for i, change in enumerate((lambda d:d["sources"]["prizepicks"].update(carried=True),lambda d:d.clear())):
        first = emit("read",T+65+i,first,replace=change)
        level, detail, pending = judge(first,{},T+90)
        assert level=="wrong" and "eligibility" in detail and pending
    assert judge(emit("empty",T+125,first),{},T+130)[0]=="look"


def test_missing_delivery_and_corrupt_receipt_have_no_impact_on_members():
    for edit in (lambda d:d.pop("pp_ladder"),lambda d:d["sources"]["prizepicks"].update(ladder={"state":"unread"}),
                 lambda d:d["pp_ladder"].update(at="bad"),lambda d:d.update(omitted_offers=4)):
        assert judge(emit("read",T+2,replace=edit),{},T+80)[0]=="wrong"
    assert judge(emit("read",T+5,linked=False),{},T+80)[0]=="wrong"


def test_partial_delivery_measured_before_lock_and_identity_filters():
    for edit in (lambda d:d["pp_ladder"]["extra"].pop(),
                 lambda d:d["pp_ladder"]["linked"][0][-1].pop(),
                 lambda d:d["pp_ladder"]["counts"].update(more_prices=6)):
        assert judge(emit("read",T+2,replace=edit),{},T+80)[0]=="wrong"


def test_rollback_stops_both_publication_and_ladder_checks(monkeypatch):
    monkeypatch.setenv("SCOUT_PUBLICATION_WATCH","0")
    assert not pw.summary(emit("unmatched",T+15))
