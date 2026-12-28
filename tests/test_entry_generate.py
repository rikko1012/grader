"""Compare full entries after eligibility filters, without touching the selected app."""
import json
from datetime import datetime, timedelta, timezone

import workspace_api as api
from tests.test_slip_quality import rec
from tests.test_autobuild_stages import _opts, _Srv


def test_comparison_survives_generate_and_respects_member_filters(monkeypatch):
    now = datetime.now(timezone.utc)
    rows = {}
    for i in (1, 2):
        for app in ("prizepicks", "underdog"):
            r = rec(f"player{i}", f"hltv:{i}", .62, book=app, start=(now + timedelta(hours=i)).isoformat())
            r["player"].update(id=i, opponent=f"Opponent {i}")
            r["event"]["id_kind"] = "canonical"
            r["scout"].update(forecast_at=now.isoformat(), read_rev=f"r{i}", p_side=.62)
            r["offer"].update(revision=f"offer{i}", seen_at=now.isoformat())
            # A generated pick must be resolvable against its exact saved model and line.
            r.update(graded_line=r["offer"]["line"], line=r["offer"]["line"],
                     p=r["scout"]["p_side"], graded_model=r["scout"]["model_version"])
            rows[(app, r["offer"]["offer_id"])] = r
    snap = dict(index=rows, body=b"entry proof", at=now.timestamp(),
                feeds={app: dict(state="ok", at=now.isoformat()) for app in ("underdog", "prizepicks")})
    monkeypatch.setattr(api, "_SLIP_POOL", {})
    monkeypatch.setattr(api, "_sport_snap", lambda srv, sport: snap)
    monkeypatch.setattr(api, "_slip_table", lambda srv: None)
    monkeypatch.setattr(api, "record_of", lambda x: x)
    monkeypatch.setenv("AUTOBUILD_CS2_CANON", "0")
    monkeypatch.delenv("CS2_COMPARE_ENTRY", raising=False)
    monkeypatch.delenv("SCOUT_UNITS_ALL", raising=False)

    def generate(skip=()):
        status, body = api._generate(_Srv(), _opts(count=1, sports=("cs2",), exclude=skip), log=False)
        assert status == 200 and b"_compare" not in body
        return json.loads(body)["slips"][0]

    slip = generate()
    assert "Underdog" in slip["why"] and "3.5" in slip["why"]
    assert all(leg["book"] == "prizepicks" for leg in slip["legs"])
    assert slip["decision"]["units_final"] == 0 and "ev" not in slip
    excluded = next(leg["key"] for leg in api._SLIP_POOL["cs2"][2] if leg["book"] == "underdog")
    assert "Underdog" not in generate((excluded,))["why"]
    monkeypatch.setenv("CS2_COMPARE_ENTRY", "0")
    baseline = generate()
    assert "Underdog" not in baseline["why"]
    assert dict(slip, why=baseline["why"]) == baseline
    for r in rows.values():
        r.pop("graded_model")
    api._SLIP_POOL.clear()
    status, body = api._generate(_Srv(), _opts(count=1, sports=("cs2",)), log=False)
    assert status == 200 and not json.loads(body)["slips"]
    assert json.loads(body)["pool"]["excluded"]["no_forecast"] == 4
