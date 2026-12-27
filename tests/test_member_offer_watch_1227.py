"""Independent release alarm for a price hold lost in a shared grade, plus player-only samples."""
import pytest

import member_coverage as audit
from tests.test_member_coverage_audit_1226 import NOW, iso, observe, offer, packet, snap


def row(sport, **scout):
    r=offer("alpha")
    r["sport"]=sport
    r["offer"]["under"]["offered"]=True
    r["scout"].update(scout)
    return r


def tally(before, current):
    return audit.measure(current["sport"], packet(before), packet(current))["counts"]


@pytest.mark.parametrize("sport", sorted(audit.SPORTS))
@pytest.mark.parametrize("veto", [dict(pe=False), dict(pb=True), dict(no_stake="push_basis"), dict(no_stake="no_edge")])
def test_original_veto_protects_sibling_even_under_board_allocation(sport, veto):
    raw=row(sport, units=0., **veto)
    final=row(sport, stake_basis="board", stake_until=NOW+55)
    assert tally(raw,final)["stake_conflict"]==1
    assert tally(final,dict(raw,scout=dict(raw["scout"], units=1.)))["stake_conflict"]==1
    assert not tally(raw,raw).get("stake_conflict")


@pytest.mark.parametrize("tag", [{}, {"stake_basis":"board"}, {"stake_basis":"board","stake_until":True},
    {"stake_basis":"board","stake_until":0}, {"stake_basis":"board","stake_until":NOW+9999}])
def test_grade_only_requires_its_own_proof(tag):
    raw=row("nba", units=0., no_stake="grade_only")
    assert tally(raw,row("nba",**tag))["stake_conflict"]==1
    plain=row("nba", units_model=0.)
    assert not tally(plain,plain).get("stake_conflict")
    funded=row("nba", stake_basis="board", stake_until=NOW+55)
    assert not tally(raw,funded).get("stake_conflict")
    assert tally(raw,row("nba", no_stake="grade_only", stake_basis="board", stake_until=NOW+55))["stake_conflict"]==1


@pytest.mark.parametrize("offset, conflict", [(-1, True), (0, True), (0.001, False)])
def test_check_uses_original_issue_clock_even_when_a_snapshot_is_reused(monkeypatch, offset, conflict):
    raw = packet(row("cs2", units=0.0, no_stake="grade_only"))
    funded = packet(row("cs2", stake_basis="board", stake_until=NOW - 1 + offset))
    info = observe(monkeypatch, raw, funded, snap(raw), made=NOW - 1, seen=NOW)
    assert bool(info["counts"].get("stake_conflict")) is conflict


@pytest.mark.parametrize("field", ["lock_utc", "expires_at"])
def test_proof_must_end_by_the_earliest_declared_boundary(field):
    raw = row("nba", units=0.0, no_stake="grade_only")
    funded = row("nba", stake_basis="board", stake_until=NOW + 55)
    for r in (raw, funded):
        r["event" if field == "lock_utc" else "offer"][field] = iso(NOW + 55)
    assert not tally(raw, funded).get("stake_conflict")
    funded["scout"]["stake_until"] += 0.001
    assert tally(raw, funded)["stake_conflict"] == 1


def test_player_form_is_reported_separately_from_fixture_evidence():
    r=row("tennis", units=0., grade=None, projection=None)
    r.update(view_only=True, slip_ok=False, history={})
    sample=dict(kind="player", line=r["offer"]["line"], l10=dict(n=6,over=3,under=2,push=1), until=(NOW+30)*1000)
    r["research_sample"]=sample
    counts=tally(r,r)
    assert counts["player_sample"]==counts["history_absent"]==counts["no_projection"]==1
    assert not counts.get("history_ready") and not counts.get("eligible")
    for bad in (dict(line=999),dict(l10=dict(n=6,over=5,under=5)),dict(kind="other"),dict(until=None)):
        r["research_sample"]=dict(sample,**bad)
        assert not tally(r,r).get("player_sample")
