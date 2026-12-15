"""audit-1215 #5 (cluster cs2server), through the real HTTP handler: a Studio verify during a feed outage answers 'retry' and
records no 'verify_changed' (which marks a slip changed for good); once the feed recovers the same slip is copied. A real
line change still marks it. Separate module: the studio harness pins the clock for its whole module."""
import time

import slip_builder
import underdog
from tests.test_api_moneyline_slips import build, call, env, recorded_clock  # noqa: F401 (fixtures)


def test_5_outage_verify_is_retry_and_the_slip_copies_after_recovery(env, monkeypatch):
    st, a = build(env, "alice", "a1215-verify-1", {"sizes": [2], "count": 1})
    slip = a["slips"]["2"][0]
    good = underdog.board
    monkeypatch.setattr(underdog, "board", lambda wait=False: dict(good(), error="HTTP 503"))   # last rows kept, refresh failed
    st, v = call(env, "POST", "/api/slip_studio/verify", {"slip": slip["slip_id"], "idem": "a1215-v-001"}, member="alice")
    assert st == 200 and v["ok"] is False and v["action"] == "retry" and v["copy_text"] is None and v["changes"]
    assert "verify_changed" not in [x["kind"] for x in slip_builder.events(a["batch_id"])]
    monkeypatch.setattr(underdog, "board", good)                       # the feed recovers
    st, v = call(env, "POST", "/api/slip_studio/verify", {"slip": slip["slip_id"], "idem": "a1215-v-002"}, member="alice")
    assert st == 200 and v["ok"] is True and v["action"] == "copy" and v["copy_text"]
    # a real line change is still final
    leg = slip["legs"][0]
    for r in env["boards"].rows:
        if r["id"] == leg["row_id"]:
            r["line"] = r["graded_line"] = 31.5
    time.sleep(2.1)
    st, v = call(env, "POST", "/api/slip_studio/verify", {"slip": slip["slip_id"], "idem": "a1215-v-003"}, member="alice")
    assert st == 200 and v["action"] == "rebuild" and v["copy_text"] is None
    assert "verify_changed" in [x["kind"] for x in slip_builder.events(a["batch_id"])]
