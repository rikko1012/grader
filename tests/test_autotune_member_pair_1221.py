"""A member sees the pair used for their decision, regardless of the direction of a candidate table."""
import pytest
import workspace_newsports as web


def _row(side="over", chosen=.58, candidate=.58, one_side=False):
    other = "under" if side == "over" else "over"
    # Fixed web-service contract fixture, independent of sports implementation.
    o = {"sport": "cbb", "platform": "underdog", "stat": "points", "scope": "full_game",
         "variant": "standard", "line": 14.5, "player": "Player", "team": "ABC", "opponent": "XYZ",
         "start": "2026-12-21T18:00:00Z", "observed_at": "2026-12-21T15:00:00Z", "revision": "r1",
         "sides": {k: {} for k in ((side,) if one_side else (side, other))}}
    record = {"identity": {"event_id": "cbb:event", "player_id": "cbb:player"},
              "version": "ns-base-3", "forecast_at": o["observed_at"]}
    sides = lambda p: {k: v for k, v in ((side, p), (other, 1-p)) if k in o["sides"]}
    raw = sides(.60)
    return {"offer": o, "row_id": "n-"+"a"*24, "identity": record["identity"],
            "policy": {"letters": True, "letter": "B" if chosen < .6 else "B+", "stake_units": .5,
                       "chosen_side": side, "chosen_p": chosen, "slip_ok": True, "chances": raw,
                       "auto_tune": {"v": "fit-2026-12-21:abc", "chances": sides(candidate), "raw_chances": raw}},
            "forecast": {"id": "fixture", "version": record["version"], "forecast_at": record["forecast_at"],
                         "projection": 15., "sample": 16, "p_over": .54 if side == "over" else .36,
                         "p_under": .36 if side == "over" else .54, "p_push": .10}}


@pytest.mark.parametrize("side", ["over", "under"])
@pytest.mark.parametrize("chosen,candidate", [(.58, .58), (.6, .62)])
@pytest.mark.parametrize("one_side", [True, False])
def test_selected_probability_is_the_effective_pair(side, chosen, candidate, one_side):
    row = _row(side, chosen, candidate, one_side)
    other = "under" if side == "over" else "over"
    rec = web._record(row, "cbb")
    sc = rec["scout"]
    assert sc["p_"+side] == sc["p_side"] == chosen
    assert sc["p_"+other] == pytest.approx(1-chosen) and sc["p_push"] == .10
    assert sc["auto_tune_version"] == row["policy"]["auto_tune"]["v"]
    assert rec["offer"][other]["offered"] is (not one_side)
    assert row["forecast"]["p_"+side] == .54


@pytest.mark.parametrize("invalid", [True, {"chances": {"over": .58}}, {"v": "old", "raw_chances": {}, "chances": {}}])
def test_invalid_fit_metadata_never_publishes_a_staked_letter(invalid):
    row = _row()
    row["policy"]["auto_tune"] = invalid
    rec = web._record(row, "cbb")
    assert rec["slip_ok"] is False and rec["scout"]["grade"] is None and not rec["scout"]["units"]


def test_open_grade_with_active_fit_stays_research_only(monkeypatch):
    from gradecore import autotune as at, new_sports_policy as nsp
    row = _row()
    monkeypatch.setattr(at, "live", lambda sport: {"sport": sport})
    monkeypatch.setattr(at, "tag", lambda block: "daily:fit")
    monkeypatch.setattr(at, "adjust_three", lambda *a, **kw: (.522, .378, .1))
    pol = nsp.grade("cbb", .54, .36, .1, ["over", "under"], "underdog",
                    row["forecast"]["version"], env={"SCOUT_NEWSPORTS_OPEN": "1"},
                    stat="points", scope="full_game")
    assert pol["ga"] == web.GA_MARK and pol["chosen_p"] == pytest.approx(.58)
    assert pol["stake_units"] == 0 and not pol["slip_ok"]
    rec = web._record(dict(row, policy=pol), "cbb")
    assert rec["scout"]["grade"] == pol["letter"] == "B"
    assert rec["scout"]["auto_tune_version"] == "daily:fit"
    assert rec["scout"]["units"] == 0 and not rec["slip_ok"]
