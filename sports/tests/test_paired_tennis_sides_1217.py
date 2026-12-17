"""Only the saved fields needed for the paired owner verification."""
import json
import hashlib

import pytest

from sports import expansion_settle as es
from sports.tests.test_expansion_settle import _seed, _f, _rv, _auth, _get, svc, env  # noqa: F401


def _forecast(sport="tennis"):
    f = _f("a", 0.53, "over", "B", prop=("e1", "p1"))
    f.update(sport=sport, platform="underdog", scope="full_game", line=3.5,
             identity={"player_id": "p1", "event_id": "e1", "competition": "eng.1"},
             tennis_sides=dict(version="tennis-sides-1", artifact="850e2a6ebc65", mode="shadow",
                               c3=.46, c6=.5, live=.53, payout=dict(over=.95, under=1.03)))
    return f


def test_paired_owner_export_uses_sealed_prices_and_no_features(svc, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    f = _forecast()
    expected = json.loads(json.dumps(f["tennis_sides"]))
    f["tennis_sides"].update(x=[1.] * 3000, unrelated=True)
    f["tennis_sides"]["payout"]["unrequested"] = "secret"
    _seed("tennis", [("a", "ka", f, [_rv(1), _rv(4)])])
    url = "/api/sports/admin/expansion/results?sport=tennis&paired=1"
    assert _get(svc, url)[0] == 401
    assert _get(svc, url, _auth())[0] == 403
    code, result, _ = _get(svc, url, _auth("admin"))
    assert code == 200
    row = result["rows"][0]
    assert row["tennis_sides"] == expected
    assert row["actual"] == 4 and row["review_id"] == "a-r1"
    assert row["payload_sha256"] == hashlib.sha256(json.dumps(f).encode()).hexdigest()
    assert "tennis_sides" not in es.export("tennis")["rows"][0]
    assert len(json.dumps(result)) < 3200


@pytest.mark.parametrize("key,value", [
    ("c3", True), ("c6", -0.1), ("live", 1.01), ("mode", "other"),
    ("artifact", "a" * 4000), ("payout", {"over": 1.0, "under": -1.0}),
    ("payout", {"over": ["x"], "under": None}), ("payout", []), ("version", ""),
])
def test_corrupt_trial_never_hides_the_native_record(monkeypatch, tmp_path, key, value):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    f = _forecast()
    f["tennis_sides"][key] = value
    _seed("tennis", [("a", "ka", f, [_rv(1)])])
    row = es.export("tennis", paired=True)["rows"][0]
    assert "tennis_sides" not in row and row["actual"] == 1


def test_no_multiplier_stays_unknown_and_sport_boundary_holds(monkeypatch, tmp_path):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    for sport in ("tennis", "soccer"):
        f = _forecast(sport)
        f["platform"] = "prizepicks"
        f["tennis_sides"]["payout"] = {"over": None, "under": None}
        _seed(sport, [("a", "ka", f, [])])
        row = es.export(sport, paired=True)["rows"][0]
        if sport == "tennis":
            assert row["tennis_sides"] == f["tennis_sides"]
        else:
            assert "tennis_sides" not in row
