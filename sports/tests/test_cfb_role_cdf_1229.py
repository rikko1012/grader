"""Consistent probability of a CFB total across adjacent lines."""
import sqlite3
from contextlib import closing

import pytest

from sports.new_sports import cfb_role as role, member
from sports.tests.test_cfb_role_1222 import _board, world

OLD = {"SPORTS_CFB_ROLE": "1"}
NEW = dict(OLD, SPORTS_CFB_ROLE_CDF="1")


def test_frozen_rush_attempts_same_tail_both_quarters():
    # Two contemporaneous offers at 13 and 13.5. Coarsen the exact PMF to <13, =13, >13.
    pmf = [0.] * 12 + [.4810489751921507, .06549445035821762, .45345657444963167]
    low, old, high = [role.shown(pmf, n) for n in (12.5, 13, 13.5)]
    assert old["over"] == pytest.approx(.46090506801829445)
    assert high["over"] == pytest.approx(.4785410504174208)
    new = role.cdf_shown(pmf, 13)
    assert new["over"] == high["over"]
    assert new["under"] == low["under"]
    assert new["push"] == pytest.approx(low["over"] - high["over"], abs=1e-14)
    assert new["push"] == pytest.approx(.030179714534547597)
    assert new["over"] + new["under"] + new["push"] == pytest.approx(1)
    assert role.cdf_shown(pmf, 12.5) == low and role.cdf_shown(pmf, 13.5) == high


def test_same_stack_is_additive_and_never_changes_direction(world):
    for stat in ("pass_att", "pass_cmp", "pass_int", "pass_td"):
        pmf = role.project(stat, *world)["pmf"]
        for k in range(1, len(pmf)-1):
            row = role.cdf_shown(pmf, k)
            if row is None:
                continue
            lo, hi = role.shown(pmf, k-.5), role.shown(pmf, k+.5)
            assert row["over"] == hi["over"] and row["under"] == lo["under"]
            assert 0 < row["push"] < 1
            assert row["over"] + row["push"] == pytest.approx(lo["over"], abs=1.e-14)
            old = role.shown(pmf, k)
            if abs(old["over"] - old["under"]) > 1.e-12:
                assert (old["over"] > old["under"]) == (row["over"] > row["under"])
    assert role.cdf_shown([.1, 0., .9], 1) is None
    assert role.cdf_shown([0., 1., 0.], 1) is None


def test_switch_cold_rebuild_rollback_and_separate_receipts(tmp_path, world):
    def build(env, seconds=20, line=34):
        doc, n = _board(tmp_path, world[0], env, line=line, seconds=seconds)
        assert n == 1
        f, pol = doc["rows"][0]["forecast"], doc["rows"][0]["policy"]
        assert pol["ga"] and pol["stake_units"] == 0 and not pol["slip_ok"]
        assert member.regate(doc, env)["rows"][0]["policy"] == pol
        return f

    old = build(OLD)
    assert old["shown_model"] == "cfb-role-1" and build(NEW, 0) == old
    new = build(NEW)
    assert new["shown_model"] == "cfb-role-cdf-1"
    assert new["p_push"] != old["p_push"]
    for key in ("base", "projection", "version", "id", "artifact_sha256"):
        assert new[key] == old[key]
    assert build(NEW, 0) == new and build(OLD, 0) == old
    assert build(dict(OLD, SPORTS_CFB_ROLE_CDF="0")) == old
    for db, f in ((role.SHOWN_DB, old), (role.CDF_SHOWN_DB, new)):
        with closing(sqlite3.connect(tmp_path / "cfb" / db)) as c:
            assert c.execute("SELECT model,forecast_id FROM shown").fetchall() == [(f["shown_model"], f["id"])]
    assert build(NEW, line=34.5) == build(OLD, line=34.5)
    assert not role.serves("cbb", "pass_att", new)
    assert not role.serves("cfb", "pass_yds", new)
    assert _board(tmp_path, world[0], {"SPORTS_CFB_ROLE_CDF": "1"}, line=34)[1] == 0


def test_new_shown_chance_cannot_inherit_base_release(monkeypatch):
    from gradecore import new_sports_policy as nsp
    real = nsp.grade
    def certified(*args, **kwargs):
        result = dict(real(*args, **kwargs), letters=True, letter="A", stake_units=1., slip_ok=True)
        result.pop("ga", None)
        return result
    monkeypatch.setattr(nsp, "grade", certified)
    from sports.new_sports import forecast
    offer = {"platform": "prizepicks", "stat": "pass_att", "scope": "full_game", "variant": "standard",
             "line": 34, "sides": {"over": {}, "under": {}}}
    read = {"outcome_probs": {"over": .3, "under": .6, "push": .1}, "version": forecast.VERSION,
            "artifact_sha256": forecast.ARTIFACT_SHA256, "shown_model": "cfb-role-cdf-1", "projection": 30., "inputs": []}
    pol = member._policy("cfb", offer, read, NEW)
    assert not pol["letters"] and pol["stake_units"] == 0 and not pol["slip_ok"]


def test_service_enables_coherent_mass_and_obeys_a_rollback():
    from sports.service import apply_default_flags
    for override, expected in (({}, "1"), ({"SPORTS_CFB_ROLE_CDF": "0"}, "0")):
        env = dict(override)
        apply_default_flags(env)
        assert env["SPORTS_CFB_ROLE"] == "1"
        assert env["SPORTS_CFB_ROLE_CDF"] == expected
