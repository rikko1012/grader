"""auto-tune-1221 review 2 (G): a tuned new-sport record keeps its raw and tuned chances and the auto-tune version, and the
member model band (sports/new_sports/member._model_band, unchanged) still accepts it."""
from datetime import datetime, timedelta, timezone

import pytest

from gradecore import autotune as at
from gradecore import new_sports_policy as nsp
from gradecore import new_sports_protocol as protocol
from gradecore import policy
from sports.new_sports import member

NOW = datetime(2026, 12, 21, 15, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    for k in ("AUTO_TUNE", "AUTO_TUNE_CBB", nsp.ARTIFACT_ENV):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("AUTO_TUNE_DIR", str(tmp_path))
    at.reset_cache()
    yield
    at.reset_cache()


def _row(g, po, pu, pp):
    pol = {k: g[k] for k in ("policy", "letters", "letter", "stake_units", "slip_ok", "chosen_side", "chosen_p", "label",
                             "chances")}                                # what member._policy keeps
    return {"policy": pol,
            "offer": {"sport": "cbb", "platform": "prizepicks", "sides": {"over": {}, "under": {}}, "variant": "standard",
                      "stat": "rebounds", "scope": "full_game"},
            "forecast": {"version": protocol.MODEL_VERSION, "artifact_sha256": protocol.MODEL_ARTIFACT_SHA256, "sample": 10,
                         "projection": 7.1, "p_over": po, "p_under": pu, "p_push": pp}}


def test_tuned_record_keeps_raw_and_tuned_chances_and_passes_the_model_band(monkeypatch, tmp_path):
    key = at.ns_key("rebounds", "full_game", protocol.MODEL_VERSION, protocol.MODEL_ARTIFACT_SHA256)   # review 3
    rows = [{"key": key, "side": "over", "p": 0.60, "y": 1, "ev": f"g{i}",
             "t": (NOW - timedelta(hours=1 + i)).isoformat()} for i in range(300)]
    at.daily("cbb", rows, d=tmp_path, now=NOW)
    po, pu, pp = 0.54, 0.36, 0.10                                           # decided Over chance 0.60
    args = ("cbb", po, pu, pp, ("over", "under"), "prizepicks", protocol.MODEL_VERSION)
    kw = dict(env={"SCOUT_NEWSPORTS_OPEN": "0"}, stat="rebounds", scope="full_game", model_artifact_sha256=protocol.MODEL_ARTIFACT_SHA256)
    off = nsp.grade(*args, **kw)
    assert member._model_band("cbb", _row(off, po, pu, pp)) == policy.letter_for(0.60) == "B+"
    monkeypatch.setenv("AUTO_TUNE", "1")
    at.reset_cache()
    on = nsp.grade(*args, **kw)
    assert on["letters"] is False and on["stake_units"] == 0.0 and on["slip_ok"] is False
    assert on["auto_tune"]["v"].startswith("auto-cbb-") and on["auto_tune"]["chances"]["over"] > 0.60
    assert on["auto_tune"]["raw_chances"]["over"] == pytest.approx(0.60) == on["chances"]["over"]
    assert member._model_band("cbb", _row(on, po, pu, pp)) == "B+"          # the tuned record passes the band check


def test_released_then_regated_tuned_row_still_passes_the_model_band(monkeypatch, tmp_path):
    # review 3 (G): a released row the map LOWERED, later withheld by member.regate (_withheld keeps its "chances"): the
    # chances stay the raw checked pair, so the unchanged model band still accepts it
    key = at.ns_key("rebounds", "full_game", protocol.MODEL_VERSION, protocol.MODEL_ARTIFACT_SHA256)
    rows = [{"key": key, "side": "over", "p": 0.60, "y": 0, "ev": f"g{i}", "t": (NOW - timedelta(hours=1 + i)).isoformat()}
            for i in range(300)]
    at.daily("cbb", rows, d=tmp_path, now=NOW)
    po, pu, pp = 0.54, 0.36, 0.10
    monkeypatch.setattr(nsp, "status", lambda *a, **k: {"policy": nsp.POLICY, "letters": True, "reasons": []})
    args = ("cbb", po, pu, pp, ("over", "under"), "prizepicks", protocol.MODEL_VERSION)
    kw = dict(env={}, stat="rebounds", scope="full_game", model_artifact_sha256=protocol.MODEL_ARTIFACT_SHA256)
    monkeypatch.setenv("AUTO_TUNE", "1")
    at.reset_cache()
    on = nsp.grade(*args, **kw)
    assert on["letters"] and on["chosen_p"] < 0.60 and on["chances"]["over"] == pytest.approx(0.60)
    held = _row(on, po, pu, pp)
    held["policy"] = member._withheld(held["policy"])
    assert member._model_band("cbb", held) == "B+"
