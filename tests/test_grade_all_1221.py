"""ga-1 (owner 2026-12-21), web / esports side: each opened gate gives the letter / stake at the default and today's hold with the
rollback (its own flag =0 or GRADE_ALL_OPEN=0). No sports or lol import here (test isolation)."""
import pytest

from gradecore import open_grades


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("GRADE_ALL_OPEN", raising=False)
    for k in open_grades.SWITCHES:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.delenv("CS2_SEL1", raising=False)


def _rollbacks(monkeypatch, flag):
    for name in (flag, "GRADE_ALL_OPEN"):
        monkeypatch.setenv(name, "0")
        yield name
        monkeypatch.delenv(name)


def test_cs2_sel1_open_and_rollback(monkeypatch):
    import letter_containment as lc
    assert lc.sel_stats("cs2") == ()
    assert not lc.held(lc.state("cs2"), "kills")
    for _ in _rollbacks(monkeypatch, "CS2_SEL1_OPEN"):
        assert lc.sel_stats("cs2") == ("kills",)
        assert lc.held(lc.state("cs2"), "kills")


def test_expansion_reliability_arms_open_and_rollback(monkeypatch):
    from offer_contracts import expansion_reliability as rel
    f = {"sport": "tennis", "model_version": rel.COUNT, "p_side": 0.9, "platform": "underdog", "stat": "games_played",
         "scope": "full_game", "grade": "A+", "id": "x"}
    assert rel.member_copy(f) is f                       # both arms open: the forecast is shown as made
    for _ in _rollbacks(monkeypatch, "EXPANSION_OPEN"):
        assert rel.member_copy(f)["reliability"] == rel.RULE


def test_member_expansion_holds_open_and_rollback(monkeypatch):
    import units_all
    assert not units_all.elig_zero_stake_on() and not units_all.elig_failed_thin_on()
    assert not units_all.elig_display_on() and not units_all.elig_passed_stake_on() and not units_all.elig_component_stake_on()
    assert units_all.ratio_guard_on()                    # the keep-guard is on with the holds open
    monkeypatch.setenv("EXPANSION_RATIO_GUARD", "0")
    assert not units_all.ratio_guard_on()                # its own switch still turns it off
    monkeypatch.delenv("EXPANSION_RATIO_GUARD")
    for _ in _rollbacks(monkeypatch, "EXPANSION_OPEN"):
        assert units_all.elig_zero_stake_on() and units_all.elig_failed_thin_on() and units_all.elig_display_on()
        assert units_all.elig_passed_stake_on() and units_all.elig_component_stake_on() and not units_all.ratio_guard_on()


def test_units_key_unchanged_at_default_and_follows_a_rollback(monkeypatch):
    import units_all
    base = units_all.key()
    assert not any(isinstance(x, tuple) and x and x[0] == "ga" for x in base)
    monkeypatch.setenv("SPORTS_STAKE_OPEN", "0")
    assert units_all.key() != base


def test_nba_nfl_member_stake_open_and_rollback(monkeypatch):
    import workspace_sports as ws
    assert ws.ga_stake_open() and ws.GA_STAKES == {"A": 1.0, "B": 0.5, "C": 0.0}
    for _ in _rollbacks(monkeypatch, "SPORTS_STAKE_OPEN"):
        assert not ws.ga_stake_open()


def _dota(env):
    from gradecore import dota_policy
    return dota_policy.grade(0.66, 0.34, 0.0, ("over", "under"), "prizepicks", "dota-proj-x", artifact=None, env=env)


def test_dota_letters_open_and_rollback():
    g = _dota({})
    assert g["letters"] and g["letter"] and g["override"] == "ga-1" and g["chances"]["over"] == pytest.approx(0.66)
    for env in ({"SCOUT_DOTA_GRADES_OPEN": "0"}, {"GRADE_ALL_OPEN": "0"}):
        w = _dota(env)
        assert not w["letters"] and w["letter"] is None and w["stake_units"] == 0.0


def test_dota_keep_guard():
    import dota_estimates as de
    assert de.ga_implausible(1.0, 20.5, (0.95, 0.05)) == "ratio_low"
    assert de.ga_implausible(90.0, 20.5, (0.9, 0.1)) == "ratio_high"
    assert de.ga_implausible(21.0, 20.5, (0.9995, 0.0005)) == "certain"
    assert de.ga_implausible(21.0, 20.5, (0.55, 0.45)) is None
    assert de.ga_implausible(1.6, 3.5, {"over": 0.12, "under": 0.88}) == "extreme"      # xrg-1 rule: >= 85% and under 0.5x
    assert de.ga_implausible(3.2, 3.5, {"over": 0.12, "under": 0.88}) is None
