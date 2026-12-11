"""S3 gradecore/new_sports_policy.py + S3b gradecore/new_sports_protocol.py: fail closed until a registered NS-REL-1
evaluation of the EXACT cohort (sport, platform, variant, stat, scope, model version, model artifact sha) passes."""
import json
from pathlib import Path

import pytest

from gradecore import new_sports_policy as nsp
from gradecore import new_sports_protocol as proto

MV, SHA = proto.MODEL_VERSION, proto.MODEL_ARTIFACT_SHA256
SIDES = ("over", "under")
COHORT = dict(platform="prizepicks", variant="standard", stat="points", scope="full_game", model_artifact_sha256=SHA)
# The frozen protocol's hash. Changing PROTOCOL_DOC in any way is a NEW protocol: update this only with a new registration.
PINNED_PROTOCOL_SHA256 = "c938c4017dac5c34e2003209e4c81e6328e10fa0eeac7fcecbdc2cea5df75ee9"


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
    return {"schema": proto.ARTIFACT_SCHEMA, "protocol": proto.PROTOCOL, "protocol_sha256": proto.PROTOCOL_SHA256,
            "now_source": "wall_clock", "kind": "look", "verdict": proto.ELIGIBLE, "cohort": c,
            "counts": {"settled_offers": 320, "events": 64},
            "metrics": {"brier_delta": {"mean": -0.01, "ci95": [-0.02, -0.001]},
                        "calibration": {"pooled": {"n": 140, "gap": -0.02, "ci95": [-0.09, 0.05]},
                                        "bins": [{"low": lo, "high": hi, "n": n, "gap": 0.0, "ci95": [-0.1, 0.1]}
                                                 for (lo, hi), n in zip(proto.CAL_BINS, (60, 40, 25, 15))]},
                        "sides": {"over": {"n": 160}, "under": {"n": 160}}},
            "thresholds": [{"id": i, "pass": True} for i in proto.THRESHOLD_IDS]}


def write(tmp_path, doc, name="art.json", digest=True):
    if digest:
        doc = {**doc, "digest": proto.body_digest(doc)}
    path = tmp_path / name
    path.write_text(json.dumps(doc), encoding="utf-8")
    return {nsp.ARTIFACT_ENV: str(path)}


def g(env, sport="wnba", version=MV, **kw):
    return nsp.grade(sport, 0.7, 0.3, 0.0, SIDES, kw.pop("platform", "prizepicks"), version, env=env,
                     **{**{k: v for k, v in COHORT.items() if k != "platform"}, **kw})


# ---------------------------------------------------------------- protocol

def test_protocol_sha_is_stable_and_pinned():
    assert proto.PROTOCOL_SHA256 == PINNED_PROTOCOL_SHA256
    again = __import__("hashlib").sha256(proto.canonical(json.loads(json.dumps(proto.PROTOCOL_DOC))).encode()).hexdigest()
    assert again == proto.PROTOCOL_SHA256
    assert nsp.REGISTERED_PROTOCOLS == {proto.PROTOCOL: PINNED_PROTOCOL_SHA256}
    doc = (Path(proto.__file__).parent / "new_sports_protocol_1211.md").read_text(encoding="utf-8")
    assert PINNED_PROTOCOL_SHA256 in doc and SHA in doc and proto.MODEL_REGISTRATION["commit"] in doc


def test_protocol_rules_are_the_frozen_ones():
    d = proto.PROTOCOL_DOC
    assert d["model"]["version"] == "ns-base-1" and d["what_is_scored"]["min_lead_s"] == 600
    assert [r["id"] for r in d["pass_rules"]] == list(proto.THRESHOLD_IDS)
    assert d["pass_rules"][0]["min"] == 300 and d["pass_rules"][1]["min"] == 60
    assert "NO side-balance requirement" in d["metrics"]["sides"]
    assert set(d["settlement"]["exclusions_reported_with_counts"]) >= {"void", "pending", "rule_unverified"}
    assert "NOT 50/50" in d["baseline"]["name"]


def test_selection_one_capture_per_offer_last_before_lead_window():
    base = {"version": MV, "artifact_sha256": SHA, "availability_mode": "observed", "evidence": "prospective",
            "shadow": {"clock": "wall"}, "sport": "wnba", "platform": "prizepicks", "event_id": "wnba:espn:1",
            "player_id": "wnba:espn:p", "market": "points", "period": "full_game", "line": 14.5,
            "quote": {"sides": {"over": {}, "under": {}}}, "start_at": "2026-12-20T00:00:00+00:00"}
    rows = [{**base, "id": "a", "forecast_at": "2026-12-19T10:00:00+00:00", "captured_at": "2026-12-19T10:00:01+00:00"},
            {**base, "id": "b", "forecast_at": "2026-12-19T23:40:00+00:00", "captured_at": "2026-12-19T23:40:00+00:00"},
            {**base, "id": "c", "forecast_at": "2026-12-19T23:55:00+00:00", "captured_at": "2026-12-19T23:55:00+00:00"},
            {**base, "id": "d", "line": 15.5, "forecast_at": "2026-12-19T10:00:00+00:00",
             "captured_at": "2026-12-19T10:00:00+00:00"},
            {**base, "id": "e", "shadow": {"clock": "supplied"}, "forecast_at": "2026-12-19T23:45:00+00:00",
             "captured_at": "2026-12-19T23:45:00+00:00"},
            {**base, "id": "f", "forecast_at": "2026-12-01T00:00:00+00:00", "captured_at": "2026-12-01T00:00:00+00:00"}]
    chosen, counts = proto.select_captures(rows)
    assert sorted(r["id"] for r in chosen.values()) == ["b", "d"]
    assert counts == {"inside_lead_window": 1, "supplied_clock": 1, "before_registration": 1, "selected": 2}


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


def test_policy_refuses_an_artifact_that_is_under_sample(tmp_path):
    for counts in ({"settled_offers": 299, "events": 64}, {"settled_offers": 320, "events": 59}, {}):
        doc = {**passing_doc(), "counts": counts}                 # every threshold row still says pass
        out = g(write(tmp_path, doc, name=f"{len(counts)}-{counts.get('events')}.json"))
        assert withheld(out) and "under the minimum sample" in out["withheld"], counts


def test_policy_rederives_brier_and_calibration(tmp_path):
    d = passing_doc()
    d["metrics"]["brier_delta"]["ci95"] = [-0.02, 0.001]
    assert "Brier difference interval does not exclude zero" in g(write(tmp_path, d))["withheld"]
    d = passing_doc()
    d["metrics"]["calibration"]["pooled"]["n"] = 99                  # thin region never passes vacuously
    assert "calibration in the >= 57% region not shown within 5 points" in g(write(tmp_path, d, "c.json"))["withheld"]
    d = passing_doc()
    d["metrics"]["calibration"]["bins"][0]["ci95"] = [-0.2, -0.06]    # a 60-offer bin shown > 5 pts overconfident
    assert "calibration in the >= 57% region not shown within 5 points" in g(write(tmp_path, d, "d.json"))["withheld"]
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
        doc = {**doc, "digest": proto.body_digest(doc)}
    path = tmp_path / "m.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert withheld(g({nsp.ARTIFACT_ENV: str(path)}))


def test_codex_reproducer_shapes_do_not_raise():
    # review_new_sports.py: the cohort list raised AttributeError and the protocol list TypeError on 1cce5859.
    assert nsp.artifact_problems({"cohort": ["bad"]}, "wnba", MV)
    assert nsp.artifact_problems({"protocol": ["bad"]}, "wnba", MV)


def test_invalid_chances_rejected():
    with pytest.raises(ValueError):
        nsp.grade("wnba", 0.7, 0.4, 0.0, SIDES, "prizepicks", MV, env={})
