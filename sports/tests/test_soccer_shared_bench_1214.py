"""Reject a shared substitute without attributing his box or DNP to either club."""
from copy import deepcopy
from datetime import timedelta

import pytest

from sports import expansion_history as h
from sports import soccer_final as sf
from sports.expansion_soccer import parse_context
from sports.tests.test_soccer_final_1213 import NOW, pair, records


def both_benches():
    match, data = pair()
    for i, team in enumerate(data["rosters"]):
        start = dict(team["roster"][0], starter=True)
        team["roster"] = [
            dict(start, athlete=dict(id=str(200 + j + i * 11), displayName="Starter " + str(j)))
            for j in range(11)
        ]
        team["roster"].append(
            dict(athlete={"id": "42", "displayName": "Same Player"}, starter=False,
                 subbedIn=False, subbedOut=False, position={"name":"Substitute"}, jersey=str(14+i),
                 stats=[{"name":"appearances","value":0}, {"name":"totalShots","value":0.0}])
        )
    return match, data


def test_exact_unused_duplicate_keeps_22_starters_and_no_void(monkeypatch):
    match, data = both_benches()
    before = deepcopy(data)
    with pytest.raises(ValueError):
        sf.inspect(data, match, records(data))
    monkeypatch.setattr("sports.expansion_soccer.dnp_void_on", lambda: True)
    usable, rejected = sf.exclude_unused(data)
    assert data == before and rejected == ["42"]
    assert sf.inspect(usable, match, records(usable)) == (True, 22)
    match["players"] = h.roster_identity(usable, match)
    assert len(match["players"]) == 22
    subjects = records(usable) + parse_context(usable, match, "2026-12-13T10:32:58Z").records
    assert "soccer:player:espn:42" not in str(match["players"] + subjects)
    assert sf.exclude_unused(usable) == (usable, [])


@pytest.mark.parametrize("fault", [
    "starter", "subbedIn", "subbedOut", "appearance", "absent", "duplicate",
    "played_stat", "duplicate_appearance", "role", "boolean", "mixed_name", "ten", "unreported",
])
def test_any_uncertain_participation_still_fails(fault):
    match, data = both_benches()
    squad = data["rosters"][1]["roster"]
    bench = squad[-1]
    if fault in ("starter","subbedIn","subbedOut"):
        bench[fault] = True
    if fault == "absent":
        del bench["stats"][0]
    if fault == "appearance":
        bench["stats"][0]["value"] = 1
    if fault == "boolean":
        bench["stats"][0]["value"] = False
    if fault == "played_stat":
        bench["stats"][1]["value"] = 2
    if fault == "duplicate_appearance":
        bench["stats"].append(dict(bench["stats"][0]))
    if fault == "role":
        bench["position"]["name"] = "Forward"
    if fault == "mixed_name":
        bench["athlete"]["displayName"] = "Other Player"
    if fault == "duplicate":
        squad.append(bench)
    if fault == "ten":
        squad.pop(0)
    if fault == "unreported":
        del bench["subbedIn"]
    usable, rejected = sf.exclude_unused(data)
    assert not rejected
    with pytest.raises(ValueError):
        sf.inspect(usable, match, records(usable))


def test_no_rewrite_of_a_resolved_substitute(monkeypatch):
    match, data = both_benches()
    data["rosters"][1]["roster"].pop()
    assert sf.exclude_unused(data) == (data, [])
    monkeypatch.setenv("SOCCER_SHARED_BENCH_1214", "0")
    assert sf.exclude_unused(both_benches()[1])[1] == []


def test_conflict_persists_until_a_complete_write_and_slow_recheck():
    match, _ = both_benches()
    match.update(competition="eng.2", start="2026-09-20T14:00:00Z")
    sf.stamp(match, "2026-12-13T10:32:58Z", True, ["42"])
    assert match["summary_quarantine"] == ["42"]
    assert not h.summary_due(match, {"eng.2"}, NOW + timedelta(hours=23))
    assert h.summary_due(match, {"eng.2"}, NOW + timedelta(hours=25))
    assert not h.summary_due(match, set(), NOW + timedelta(hours=25))
    sf.stamp(match, "2026-12-14T12:32:58Z", False)
    assert match["summary_quarantine"] == ["42"]
    sf.stamp(match, "2026-12-14T15:32:58Z", True)
    assert "summary_quarantine" not in match
    assert not h.summary_due(match, {"eng.2"}, NOW + timedelta(hours=70))
