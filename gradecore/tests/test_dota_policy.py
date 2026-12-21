"""dota-gp-1: no Dota letter, stake or slip before a passing release artifact for the exact model version AND the owner's
promotion flag naming that cohort. The four live sports' shared numbers are byte-identical."""
import hashlib
import json
from dataclasses import asdict

import numpy as np
import pytest

from gradecore import GRADE_POLICY_VERSION, containment, dota_policy as dp, gates, policy, scorecard

MV = "dota-lane-2+engine-abc+fit-1"
COHORT = "cohort-" + MV


def passing_artifact(model_version=MV, **over):
    doc = {"schema": dp.ARTIFACT_SCHEMA, "kind": "look", "protocol": dp.PROTOCOL, "protocol_sha256": dp.PROTOCOL_SHA256,
           "cohort": {"id": COHORT, "model_version": model_version}, "verdict": dp.ELIGIBLE, "look": 1, "now_source": "wall_clock",
           "thresholds": [{"id": i, "rule": "r", "value": 1, "pass": True} for i in range(1, 7)]}
    doc.update(over)
    doc["digest"] = dp.body_digest(doc)
    return doc


ENV_ON = {dp.PROMOTE_ENV: COHORT}


def g(artifact=None, env=None, sides=("over", "under"), p=(0.66, 0.30, 0.04), mv=MV, book="prizepicks"):
    return dp.grade(*p, sides, book, mv, artifact=artifact, env=env or {})


def test_no_letter_before_validation():
    out = g()
    assert out["letter"] is None and out["stake_units"] == 0.0 and out["slip_ok"] is False
    assert out["label"] == "Model estimate" and out["chosen_side"] is None and out["letters"] is False
    assert out["explanation"] == ("Dota predictions are being evaluated against upcoming match results. "
                                  "Letter grades and stakes are not available yet.")
    assert gates.WITHHOLD[gates.UNVALIDATED] not in json.dumps(out)       # never the old 'Projection only' wording


def test_shown_chance_is_conditional_on_a_decided_result_and_offered_sides_only():
    out = g(sides=("over",), p=(0.60, 0.30, 0.10))
    assert out["chances"] == {"over": pytest.approx(0.6 / 0.9)}            # Under not offered: no chance at all
    assert "under" not in out["chances"] and out["chosen_side"] is None     # information, never a pick


def test_promotion_needs_artifact_and_owner_flag():
    art = passing_artifact()
    assert g(artifact=art, env={})["letter"] is None                        # artifact alone
    assert g(artifact=None, env=ENV_ON)["letter"] is None                   # flag alone
    for flag in ("1", "true", "on", "cohort-other"):
        assert g(artifact=art, env={dp.PROMOTE_ENV: flag})["letter"] is None
    out = g(artifact=art, env=ENV_ON)
    ref = policy.grade_offer(0.66 / 0.96, 0.30 / 0.96, ("over", "under"), "prizepicks")
    assert out["letters"] is True and out["letter"] == ref["grade"].letter and out["chosen_side"] == "over"
    assert out["stake_units"] == ref["grade"].stake_units and out["slip_ok"] is True


@pytest.mark.parametrize("change", [
    {"cohort": {"id": COHORT, "model_version": "dota-lane-2+other"}},          # another model version
    {"verdict": "not_passed_at_look"}, {"verdict": "failed"}, {"verdict": "not_evaluable_yet"},
    {"kind": "progress"},                                                      # a progress file is never an authorisation
    {"thresholds": [{"id": i, "pass": True} for i in range(1, 3)]},            # only thresholds 1-2
    {"thresholds": [{"id": i, "pass": i != 4} for i in range(1, 7)]},
    {"protocol_sha256": "0" * 64}, {"schema": "grade-evaluation-1"},
])
def test_any_artifact_defect_withholds(change):
    assert g(artifact=passing_artifact(**change), env=ENV_ON)["letter"] is None


def test_tampered_artifact_withholds():
    art = passing_artifact()
    art["thresholds"][2]["value"] = -5                                       # edited after the digest
    assert g(artifact=art, env=ENV_ON)["letter"] is None
    assert "artifact digest does not match its contents" in dp.status(art, MV, ENV_ON)["reasons"]


def test_load_missing_or_corrupt_file_is_none(tmp_path):
    assert dp.load(None) is None and dp.load(tmp_path / "nope.json") is None
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert dp.load(bad) is None
    good = tmp_path / "good.json"
    good.write_text(json.dumps(passing_artifact()), encoding="utf-8")
    assert dp.load(good)["verdict"] == dp.ELIGIBLE


def test_contained_or_unvalidated_flags_still_withhold_after_promotion():
    out = dp.grade(0.66, 0.30, 0.04, ("over", "under"), "prizepicks", MV, artifact=passing_artifact(), env=ENV_ON,
                   flags=(gates.CONTAINED,))
    assert out["letter"] is None and out["label"] == "Model estimate" and out["slip_ok"] is False


# ---------------------------------------------------------------- the four live sports are unchanged (byte-identical)
def test_shared_policy_outputs_are_byte_identical():
    out = []
    for book in ("prizepicks", "underdog", "draftkings"):
        for i in range(0, 101):
            p = i / 100
            for flags in ((), ("sample_thin",), ("unvalidated",), ("contained",)):
                out.append([book, p, flags, asdict(policy.grade(p, book, flags=flags))])
        for po in (0.3, 0.5, 0.62, 0.8):
            out.append(policy.grade_offer(po, 1 - po, ("over", "under"), book)["label"])
            out.append(policy.grade_offer(po, 1 - po, ("over",), book)["label"])
    digest = hashlib.sha256(json.dumps(out, sort_keys=True, default=str).encode()).hexdigest()
    assert digest == "10b386c1796c916ded5149bd87b597ed946dbdc9e28467e52a9f51e380ff5f1c"   # origin/main 15d955e7
    assert GRADE_POLICY_VERSION == "gp-3"
    assert policy.LETTER_CUTS == (("A+", 0.72), ("A", 0.66), ("A-", 0.62), ("B+", 0.585), ("B", 0.55))
    assert containment.SPORTS == ("cs2", "lol", "nba", "nfl") and "dota" not in containment.ENV


def _old_cluster_ci(values, groups, reps=scorecard.REPS, seed=scorecard.SEED):
    x = np.asarray(values, float)
    if len(x) == 0:
        return None, None, None
    _, inv = np.unique(np.asarray(groups, str), return_inverse=True)
    g_ = int(inv.max()) + 1
    if g_ < 2:
        return float(x.mean()), None, None
    s = np.bincount(inv, weights=x, minlength=g_)
    n = np.bincount(inv, minlength=g_).astype(float)
    idx = np.random.default_rng(seed).integers(0, g_, size=(reps, g_))
    lo, hi = np.quantile(s[idx].sum(axis=1) / n[idx].sum(axis=1), [0.025, 0.975])
    return float(x.mean()), float(lo), float(hi)


def test_cluster_ci_default_is_bit_identical_and_level_widens():
    rng = np.random.default_rng(3)
    for _ in range(5):
        v = rng.normal(size=200).tolist()
        grp = rng.integers(0, 40, size=200).astype(str).tolist()
        assert scorecard.cluster_ci(v, grp) == _old_cluster_ci(v, grp)
        m, lo, hi = scorecard.cluster_ci(v, grp, level=0.9875)
        assert lo <= _old_cluster_ci(v, grp)[1] and hi >= _old_cluster_ci(v, grp)[2]
    with pytest.raises(ValueError):
        scorecard.cluster_ci([1, 2], ["a", "b"], level=1.0)


def test_a_look_evaluated_with_a_supplied_clock_never_authorises():
    """Gate lens major 2: `gradecore dota-release --now` could satisfy threshold 1 and write an eligible look."""
    assert g(passing_artifact(), ENV_ON)["letters"] is True
    for src in ("supplied", None):
        art = passing_artifact(now_source=src)
        assert g(art, ENV_ON)["letters"] is False and "evaluated with a supplied clock" in g(art, ENV_ON)["withheld"]


def test_the_registered_protocols_are_in_the_repo_and_match_their_pinned_hashes():
    """Gate lens minor 4: the pre-registered DOTA-REL-1 protocol (and the DEV-1 development protocol) live beside the code
    that cites them; the bytes are pinned (.gitattributes -text keeps line endings as registered)."""
    from pathlib import Path
    d = Path(dp.__file__).with_name("dota_protocol")
    assert hashlib.sha256((d / "EVAL_PROTOCOL.md").read_bytes()).hexdigest() == dp.PROTOCOL_SHA256
    assert hashlib.sha256((d / "DEV_PROTOCOL.md").read_bytes()).hexdigest() == \
        "d488282b774742791df8192cc8f91e26d85f136294639528cb5820c8c0f3d5d7"


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
