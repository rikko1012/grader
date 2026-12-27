"""Failure timing classifies the gate without storing request or provider details."""
import json
import pytest
import workspace_api as api
from tests.test_gen_board_letters_1224 import env, make, nba  # noqa: F401
from tests.test_generate_publication_1226 import app  # noqa: F401


@pytest.mark.parametrize("why", ["selection_changed", "delivery_changed", "builder_error", "unavailable"])
def test_failed_first_press_has_private_stage_and_never_rebuilds(why, app, monkeypatch):
    calls = []
    def build(*args, **kwargs):
        calls.append(True)
        if why == "builder_error":
            raise ValueError("private-internal-test")
        if why == "unavailable":
            return 503, b'{"error":"busy"}'
        if why == "selection_changed":
            return 503, b'{"error":"These lines changed. Refresh and generate again."}'
        return 200, b'{"slips":[]}'
    monkeypatch.setattr(api, "_generate", build)
    monkeypatch.setattr(api, "_gen_current", lambda *a: False)
    api.GEN_TIMES.clear()
    status, doc = make(app)
    assert status == 503 and not doc.get("slips") and len(calls) == 1
    event = api.gen_timings()["recent"][-1]
    assert event["failure"] == why and not event["ok"]
    assert "private-internal-test" not in json.dumps(event)
    if why.endswith("changed"):
        assert doc["code"] == "lines_changed"
    else:
        assert "code" not in doc
    assert api._GEN_NOW[0] == 0
