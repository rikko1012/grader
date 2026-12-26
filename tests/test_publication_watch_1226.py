"""A quote-only refresh and recovery can both fit inside a single owner poll."""
import json
from copy import deepcopy
from types import SimpleNamespace
import sys

import pytest
import publication_watch as pw
import member_coverage as mc
import site_watch as sw
from tests.test_site_watch_1223 import alone, watch
from tests.test_site_watch_outside_1223 import hub
from tests.test_recovered_coverage_1226 import read

T = 1798276500
RID = "coverage_nhl"


def sample(n=10, *, line=2.5, offer="private-id", project=True, ladder=False, who="internal-1"):
    return dict(rec=dict(scout={"forecast_at":"current", "model_version":"x"} if project else {}, player={"key":who, "name":"member-private-player"}, event={"start_utc":"2026-12-26T23:00:00Z"},
                         market={"stat":"sog", "period":"full_game"}, price_ladder_only=ladder,
                         offer={"offer_id":offer, "platform":"underdog", "line":line},
                         history={"l10": {"n":n} if n else None}),
                row={"forecast":{"probability":.5}} if project else {})


def cycle(previous, t, first, second=None, bare=False):
    index = {("u","1"):first} if first else {}
    if second:
        index[("u","2")] = second
    return {"index": index, "built_at": t-1, "publication_watch":pw.advance(previous, (x["rec"] for x in index.values()), t)}


def lost():
    return cycle(cycle(None, T-30, sample()), T, sample(0, project=False, who="unlinked"), bare=True)


def test_no_partial_recovery_or_duplicate_events():
    gap = lost()
    assert pw.summary(gap)["active"] == 1
    before = deepcopy(gap)
    still = cycle(gap, T+18, sample(10, project=False))
    assert before == gap and pw.summary(still)["active"] == 1
    still = cycle(still, T+22, sample(0, project=False), bare=True)
    assert pw.summary(still)["since"] == T
    recovered = cycle(still, T+55, sample())
    assert pw.summary(recovered)["closed"] == [(T,T+55,1,0)]
    repeated = cycle(recovered, T+60, sample())
    assert len(pw.summary(repeated)["closed"]) == 1
    assert pw.summary(cycle(repeated, T+pw.DAY+2, sample())) == {}


@pytest.mark.parametrize("changed", [sample(0, offer="another"), sample(0,line=2), None])
def test_retired_lines_are_not_false_recoveries(changed):
    gap = lost()
    done = pw.summary(cycle(gap, T+44, changed))
    assert done["closed"] == [(T,T+44,1,1)]
    state = {}
    for dt in (48,650,1320):
        done["at"] = T+dt-2
        pw.judge("nhl", {"publication":done}, state, T+dt, "good", "", False, 540)
    assert not state.get("coverage_recovered")


@pytest.mark.parametrize("first", [sample(0,project=False), sample(ladder=True), sample(line=2), sample(offer="new")])
def test_initial_empty_unrelated_repriced_and_ladder_ignored(first):
    before = cycle(None,T-30,first)
    assert not pw.summary(cycle(before,T,sample(0,project=False),bare=True))
    assert not pw.summary(cycle(None,T,sample(0,project=False),bare=True))


def test_cache_only_even_during_unknown_check(monkeypatch):
    snap = lost()
    monkeypatch.setitem(sys.modules, "workspace_newsports", SimpleNamespace(_SNAP={"nhl":snap}))
    monkeypatch.setattr(mc, "_observe", lambda *a: {"state":"waiting"})
    monkeypatch.setattr(mc, "_LAST", {})
    report = mc.collect(T+85)
    assert report["nhl"]["state"]=="waiting"
    assert "private" not in json.dumps(report)
    result = sw._coverage({"coverage":report}, {}, 800, T+85)
    assert result[RID].level=="wrong" and "1 unchanged" in result[RID].note


def test_malformed_aggregate_annotated_not_silently_cleared():
    gap = lost()
    malformed = cycle(gap,T+22,{"rec":None})
    assert pw.summary(malformed)["unread"] is True
    assert pw.summary(malformed)["active"] == 1


def test_fresh_repeated_confirmation_before_historical_digest(watch,hub,monkeypatch):
    monkeypatch.setattr(sw.time, "time", lambda:watch.now)
    base = watch.now
    marker = [base]
    def recovered(facts, now):
        facts["coverage"]["nhl"]["publication"] = {"closed":[(base-95,base-35,231,0)],"at":marker[0]}
    watch.broken = recovered
    watch.look(4)
    assert not read(watch,hub).get("recovered")
    marker[0]=watch.now
    watch.look()
    pub=read(watch,hub)
    assert [r["id"] for r in pub["recovered"]]==[RID]
    assert "231" not in json.dumps(pub["recovered"]) and len(hub.mails)==1
    sw.reset()
    watch.look()
    read(watch,hub)
    assert len(hub.mails)==1


def test_unknown_look_does_not_complete_a_run_of_good_looks():
    mem = {}
    for dt in (105,405,705,1005):
        doc={"publication":{"closed":[(T,T+46,40,0)],"at":T+dt-20}}
        pw.judge("nhl", doc, mem, T+dt,"unknown" if dt==405 else "good", "", dt==405, 540)
    assert not mem.get("coverage_recovered")


def test_history_keeps_player_sample_separate_from_full_matchup():
    log = sample(0, project=False)
    log["rec"]["research_sample"] = {"l10":{"n":5}}
    full = cycle(cycle(None, T, log), T+1, sample())
    assert not pw.summary(full)
    assert pw.summary(cycle(full, T+2, log))["active"] == 1
    blank = cycle(cycle(None, T, log), T+3, sample(0,project=False))
    assert pw.summary(blank)["active"] == 1


def test_interrupted_recovery_needs_two_fresh_observations():
    mem = {}
    for dt in (105,405,705):
        doc = {"publication":{"closed":[(T,T+46,40,0)],"at":T+dt-20}}
        if dt == 405:
            doc = {}
        pw.judge("nhl", doc, mem, T+dt,"good", "", False, 540)
    assert not mem.get("coverage_recovered")


def test_simultaneous_recovery_coalesces_owner_receipt(watch, monkeypatch):
    monkeypatch.setattr(sw.time, "time", lambda:watch.now)
    start = watch.now
    def failure(facts, now):
        facts["coverage"]["nhl"]["counts"].update(missing=1)
    watch.broken = failure
    watch.look(3)
    def fixed(facts, now):
        facts["coverage"]["nhl"]["publication"] = {"closed":[(start-5,start+200,31,0)],"at":now-1}
    watch.broken = fixed
    watch.look(4)
    public = sw.public(now=watch.now)
    assert [r["id"] for r in public["recovered"]] == [RID]
