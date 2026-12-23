"""S3 gradecore/new_sports_policy.py + S3b gradecore/new_sports_protocol.py: fail closed until a registered NS-REL-3
evaluation of the EXACT cohort (sport, platform, variant, stat, scope, model version, model artifact sha) passes."""
import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from gradecore import new_sports_policy as nsp

# Reached through the policy (not imported at the top) so this file still COLLECTS on 1cce5859, where the blocker tests
# below then fail inside the test instead of erroring at import.
proto = getattr(nsp, "protocol", None)
MV = "ns-base-3"
# The frozen protocol's and model's hashes. Changing PROTOCOL_DOC in any way is a NEW protocol: update only with a new
# registration (and the model hash only with a new MODEL_REGISTRATION commit).
PINNED_PROTOCOL_SHA256 = "8d2f978e09d34958758b0b5ee18862e8e78d0d103a0c2ab38e8da2ad9442594d"
SHA = "e0ca1d26d4b51d2a3457fb06603e9016087d891eb5fe7c13cd9520e856c7de63"
SIDES = ("over", "under")
COHORT = dict(platform="prizepicks", variant="standard", stat="points", scope="full_game", model_artifact_sha256=SHA)
BINS = [[0.57, 0.62], [0.62, 0.67], [0.67, 0.72], [0.72, 1.0]]


@pytest.fixture(autouse=True)
def fresh_cache():
    nsp._cache.update(key=None, doc=None, t=0.0)
    yield
    nsp._cache.update(key=None, doc=None, t=0.0)


def withheld(out):
    return (out["letter"] is None and out["stake_units"] == 0.0 and out["slip_ok"] is False
            and out["chosen_side"] is None and out["label"] == "Model estimate" and out["letters"] is False)


def passing_doc(sport="wnba", **cohort_over):
    c = {"sport": sport, "platform": "prizepicks", "variant": "standard", "stat": "points", "scope": "full_game",
         "model_version": MV, "model_artifact_sha256": SHA, **cohort_over}
    return {"schema": "ns-release-eval-1", "protocol": "NS-REL-3", "protocol_sha256": PINNED_PROTOCOL_SHA256,
            "now_source": "wall_clock", "kind": "look", "verdict": "eligible_for_owner_review", "cohort": c,
            "counts": {"settled_offers": 320, "events": 64},
            "metrics": {"brier_delta": {"mean": -0.01, "ci95": [-0.02, -0.001]},
                        "calibration": {"pooled": {"n": 140, "gap": -0.02, "ci95": [-0.09, 0.05]},
                                        "bins": [{"low": lo, "high": hi, "n": n, "gap": 0.0, "ci95": [-0.1, 0.1]}
                                                 for (lo, hi), n in zip(BINS, (60, 40, 25, 15))]},
                        "sides": {"over": {"n": 160}, "under": {"n": 160}}},
            "thresholds": [{"id": i, "pass": True} for i in (1, 2, 3, 4, 5)]}


def digest(doc):
    return hashlib.sha256(json.dumps({k: v for k, v in doc.items() if k != "digest"}, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def write(tmp_path, doc, name="art.json", sign=True):
    if sign:
        doc = {**doc, "digest": digest(doc)}
    path = tmp_path / name
    path.write_text(json.dumps(doc), encoding="utf-8")
    return {nsp.ARTIFACT_ENV: str(path)}


def g(env, sport="wnba", version=MV, **kw):
    return nsp.grade(sport, 0.7, 0.3, 0.0, SIDES, kw.pop("platform", "prizepicks"), version, env=env,
                     **{**{k: v for k, v in COHORT.items() if k != "platform"}, **kw})


# ---------------------------------------------------------------- protocol

def test_protocol_sha_is_stable_and_pinned():
    assert proto.PROTOCOL_SHA256 == PINNED_PROTOCOL_SHA256 and proto.MODEL_ARTIFACT_SHA256 == SHA
    again = __import__("hashlib").sha256(proto.canonical(json.loads(json.dumps(proto.PROTOCOL_DOC))).encode()).hexdigest()
    assert again == proto.PROTOCOL_SHA256
    assert nsp.REGISTERED_PROTOCOLS == {proto.PROTOCOL: PINNED_PROTOCOL_SHA256}
    doc = (Path(proto.__file__).parent / "new_sports_protocol_1211.md").read_text(encoding="utf-8")
    assert PINNED_PROTOCOL_SHA256 in doc and SHA in doc and proto.MODEL_REGISTRATION["commit"] in doc


def test_protocol_rules_are_the_frozen_ones():
    d = proto.PROTOCOL_DOC
    assert d["model"]["version"] == "ns-base-3" and d["what_is_scored"]["min_lead_s"] == 600
    assert [r["id"] for r in d["pass_rules"]] == list(proto.THRESHOLD_IDS)
    assert d["pass_rules"][0]["min"] == 300 and d["pass_rules"][1]["min"] == 60
    assert "NO side-balance requirement" in d["metrics"]["sides"]
    assert set(d["settlement"]["exclusions_reported_with_counts"]) >= {"void", "pending", "rule_unverified"}
    assert "NOT 50/50" in d["baseline"]["name"]


def test_selection_one_capture_per_offer_last_before_lead_window():
    base = {"version": MV, "artifact_sha256": SHA, "availability_mode": "observed", "evidence": "prospective",
            "shadow": {"clock": "wall"}, "sport": "wnba", "platform": "prizepicks", "event_id": "wnba:espn:1",
            "player_id": "wnba:espn:p", "market": "points", "period": "full_game", "line": 14.5,
            "quote": {"sides": {"over": {}, "under": {}}, "fresh": True}, "start_at": "2026-12-20T00:00:00+00:00"}

    def q(r, age=60):
        made = datetime.fromisoformat(r["forecast_at"])
        return {**r, "quote_known_at": (made - timedelta(seconds=age)).isoformat()} if age is not None else r
    rows = [{**base, "id": "a", "forecast_at": "2026-12-19T10:00:00+00:00", "captured_at": "2026-12-19T10:00:01+00:00"},
            {**base, "id": "b", "forecast_at": "2026-12-19T23:40:00+00:00", "captured_at": "2026-12-19T23:40:00+00:00"},
            {**base, "id": "c", "forecast_at": "2026-12-19T23:55:00+00:00", "captured_at": "2026-12-19T23:55:00+00:00"},
            {**base, "id": "d", "line": 15.5, "forecast_at": "2026-12-19T10:00:00+00:00",
             "captured_at": "2026-12-19T10:00:00+00:00"},
            {**base, "id": "e", "shadow": {"clock": "supplied"}, "forecast_at": "2026-12-19T23:45:00+00:00",
             "captured_at": "2026-12-19T23:45:00+00:00"},
            {**base, "id": "f", "forecast_at": "2026-12-01T00:00:00+00:00", "captured_at": "2026-12-01T00:00:00+00:00"}]
    rows = [q(r) for r in rows]
    # Lead I: stale / unknown-age quotes are excluded BEFORE selection (else g/h/i/j, later than b, would replace it).
    late = {**base, "forecast_at": "2026-12-19T23:48:00+00:00", "captured_at": "2026-12-19T23:48:00+00:00"}
    rows += [q({**late, "id": "g"}, 1801), q({**late, "id": "h"}, None), q({**late, "id": "i"}, -1),
             q({**late, "id": "j", "quote": {**base["quote"], "fresh": False}})]
    # The exact boundary on separate offers: 1799 s and 1800 s are fresh; 1801 s and a missing time are not.
    for line, age in ((16.5, 1799), (17.5, 1800), (18.5, 1801), (19.5, None)):
        rows.append(q({**late, "id": f"k{line}", "line": line}, age))
    chosen, counts = proto.select_captures(rows)
    assert sorted(r["id"] for r in chosen.values()) == ["b", "d", "k16.5", "k17.5"]
    assert counts == {"inside_lead_window": 1, "supplied_clock": 1, "before_registration": 1, "stale_quote": 4,
                      "quote_age_unknown": 2, "selected": 4}
    assert proto.PROTOCOL_DOC["what_is_scored"]["quote_freshness"]["max_age_s"] == 1800


# ---------------------------------------------------------------- the gate

def test_off_by_default():
    out = nsp.grade("wnba", 0.7, 0.3, 0.0, SIDES, "prizepicks", MV, env={})
    assert withheld(out) and out["withheld"] == ["no registered evaluation named"]
    assert out["chances"] == {"over": pytest.approx(0.7), "under": pytest.approx(0.3)}


def test_a_fully_valid_artifact_opens_exactly_its_cohort(tmp_path):
    env = write(tmp_path, passing_doc())
    ok = g(env)
    assert ok["letters"] is True and ok["chosen_side"] == "over"
    # The same artifact never unlocks a neighbouring cohort.
    for change in ({"sport": "cbb"}, {"platform": "underdog"}, {"stat": "rebounds"}, {"scope": "1h"},
                   {"variant": "demon"}, {"version": "ns-base-2"}, {"model_artifact_sha256": "b" * 64}):
        out = g(env, **change)
        assert withheld(out), change
    # Missing cohort parts (old 7-argument call) fail closed.
    assert withheld(nsp.grade("wnba", 0.7, 0.3, 0.0, SIDES, "prizepicks", MV, env=env))


def test_policy_refuses_an_artifact_with_the_wrong_protocol_sha(tmp_path):
    out = g(write(tmp_path, {**passing_doc(), "protocol_sha256": "a" * 64}))
    assert withheld(out) and "evaluation protocol is not registered" in out["withheld"]
    out = g(write(tmp_path, {**passing_doc(), "protocol": "NS-REL-0"}, name="b.json"))
    assert withheld(out) and "evaluation protocol is not registered" in out["withheld"]


def test_a_small_sample_counts_by_its_size_and_never_waits_for_300(tmp_path):
    """Owner 2026-12-22: no 300 offers / 60 matches. The interval over few matches is widened instead, so a gain that is
    clear over 20 matches passes and the same interval over 3 matches does not."""
    def out(events, ci, n="x"):
        doc = {**passing_doc(), "counts": {"settled_offers": 5 * events, "events": events}}
        doc["metrics"]["brier_delta"].update(mean=sum(ci) / 2, ci95=list(ci))
        return g(write(tmp_path, doc, name=f"{n}-{events}.json"))
    assert out(20, (-0.05, -0.01))["letters"] is True
    few = out(3, (-0.05, -0.01))
    assert withheld(few) and "Brier difference interval does not exclude zero" in few["withheld"]
    none = g(write(tmp_path, {**passing_doc(), "counts": {}}, name="none.json"))
    assert withheld(none) and "no settled result" in none["withheld"]


def test_policy_rederives_brier_and_calibration(tmp_path):
    d = passing_doc()
    d["metrics"]["brier_delta"]["ci95"] = [-0.02, 0.001]
    assert "Brier difference interval does not exclude zero" in g(write(tmp_path, d))["withheld"]
    d = passing_doc()
    d["metrics"]["calibration"]["pooled"]["n"] = 0                   # an empty region never passes vacuously
    assert "calibration in the >= 57% region not shown within 5 points" in g(write(tmp_path, d, "c.json"))["withheld"]
    d = passing_doc()
    d["metrics"]["calibration"]["bins"][0]["ci95"] = [-0.2, -0.06]    # a 60-offer bin shown > 5 pts overconfident
    assert "calibration in the >= 57% region not shown within 5 points" in g(write(tmp_path, d, "d.json"))["withheld"]
    d = passing_doc()
    d["metrics"]["calibration"]["bins"][1].update(gap=-0.08, ci95=[-0.2, 0.04])   # CI touches the band, point is 8 pts off
    assert "calibration in the >= 57% region not shown within 5 points" in g(write(tmp_path, d, "d2.json"))["withheld"]
    d = passing_doc()
    d["metrics"]["calibration"]["bins"][3].update(gap=-0.3, ci95=[-0.5, -0.1])    # n 15 < 30: reported, not judged
    assert g(write(tmp_path, d, "d3.json"))["letters"] is True
    d = passing_doc()
    del d["metrics"]["sides"]["under"]
    assert "over and under are not reported separately" in g(write(tmp_path, d, "e.json"))["withheld"]
    d = passing_doc()
    d["thresholds"] = d["thresholds"][:4]
    assert "release evaluation has not passed" in g(write(tmp_path, d, "f.json"))["withheld"]


def test_edited_or_failed_artifacts_stay_withheld(tmp_path):
    env = write(tmp_path, passing_doc())
    path = env[nsp.ARTIFACT_ENV]
    doc = json.loads(open(path, encoding="utf-8").read())
    doc["counts"]["settled_offers"] = 5000                         # edited without re-digesting
    open(path, "w", encoding="utf-8").write(json.dumps(doc))
    out = g(env)
    assert withheld(out) and "artifact digest does not match its contents" in out["withheld"]
    assert withheld(g(write(tmp_path, {**passing_doc(), "verdict": "not_eligible"}, name="n.json")))
    assert withheld(g(write(tmp_path, {**passing_doc(), "now_source": "supplied"}, name="s.json")))
    missing = g({nsp.ARTIFACT_ENV: str(tmp_path / "nope.json")})
    assert withheld(missing) and missing["withheld"] == ["no release evaluation"]


@pytest.mark.parametrize("mutate", [
    lambda d: {**d, "cohort": ["bad"]},
    lambda d: {**d, "protocol": ["bad"]},
    lambda d: {**d, "protocol": {"x": 1}},
    lambda d: {**d, "thresholds": "all"},
    lambda d: {**d, "thresholds": [1, 2, 3, 4, 5]},
    lambda d: {**d, "counts": [320, 64]},
    lambda d: {**d, "metrics": {"brier_delta": [-1], "calibration": "ok", "sides": ["over", "under"]}},
    lambda d: {**d, "metrics": {**d["metrics"], "calibration": {"pooled": {"n": "140", "gap": None}, "bins": 3}}},
    lambda d: {**d, "cohort": {**d["cohort"], "sport": ["wnba"]}},
    lambda d: ["not", "a", "dict"],
])
def test_malformed_artifacts_fail_closed_without_raising(tmp_path, mutate):
    doc = mutate(passing_doc())
    assert nsp.artifact_problems(doc, "wnba", MV, **COHORT)                       # never raises
    if isinstance(doc, dict):
        doc = {**doc, "digest": digest(doc)}
    path = tmp_path / "m.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert withheld(g({nsp.ARTIFACT_ENV: str(path)}))


def test_blocker5_codex_reproducer_shapes_fail_closed_without_raising():
    # review_new_sports.py: the cohort list raised AttributeError and the protocol list TypeError on 1cce5859.
    for doc in ({"cohort": ["bad"]}, {"protocol": ["bad"]}, {"protocol": {"a": 1}, "cohort": "x", "thresholds": 7},
                {"thresholds": [None, 3]}, ["x"], None):
        assert nsp.artifact_problems(doc, "wnba", MV)


def test_blocker6_a_sport_and_version_artifact_alone_never_authorises(tmp_path, monkeypatch):
    # On 1cce5859 an artifact naming only sport + version (with its protocol registered) authorised EVERY market, period
    # and platform of that sport. Now the cohort must be named exactly, so the bare (sport, version) call is refused.
    monkeypatch.setattr(nsp, "REGISTERED_PROTOCOLS", {"NS-REL-3": PINNED_PROTOCOL_SHA256})
    doc = passing_doc()
    doc["digest"] = digest(doc)
    assert nsp.artifact_problems(doc, "wnba", MV) != []
    env = write(tmp_path, passing_doc())
    assert withheld(nsp.grade("wnba", 0.7, 0.3, 0.0, SIDES, "prizepicks", MV, env=env))
    assert withheld(nsp.grade("wnba", 0.7, 0.3, 0.0, SIDES, "underdog", MV, env=env, stat="points", scope="full_game",
                              model_artifact_sha256=SHA))


def test_invalid_chances_rejected():
    with pytest.raises(ValueError):
        nsp.grade("wnba", 0.7, 0.4, 0.0, SIDES, "prizepicks", MV, env={})


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
