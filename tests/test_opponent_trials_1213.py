from contextlib import closing
import json
import sqlite3
import pytest
from forecast_feedback import opponents as h
import dota_opponent_review as dota

OLDER = "2026-01-01T00:00:00Z"
VERIFIED = "2026-01-01T06:00:00Z"
AT = "2026-02-01T03:04:05Z"
START = "2026-02-01T15:30:00Z"
END = "2026-02-01T20:30:00Z"
LATER = "2026-02-02T00:00:00Z"


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    monkeypatch.delenv(h.CONTROL, raising=False)
    monkeypatch.delenv("SCOUT_SETTLED_FEEDBACK", raising=False)


def test_dota_lane_opponent_exact_series_and_completion(tmp_path):
    lineup = [[i, "home" if i <= 5 else "away"] for i in range(1, 11)]
    d = dict(
        id="d",
        lineup=lineup,
        dltv=dict(player_id=1, team_id="home", series_id="x", series_start=START),
        identity=dict(
            stat="Kills", scope="Maps 1-2", model_version="m", artifact_id="a", line=14.5, platform="underdog"
        ),
        offered_sides=["over", "under"],
        provenance={"all_inputs_before_made_at": True},
        start_utc=START,
        made_at=AT,
        projection=14.0,
    )

    def games(sid="prev", start=OLDER, end=VERIFIED):
        return [
            dict(
                series_id=sid,
                number=i,
                map_id=str(i),
                timing_verified=True,
                started_at=start,
                ended_at=end,
                observed_at=end,
                players=[dict(player_id=p, team_id=t, kills=i * 5, assists=2, deaths=2) for p, t in lineup],
            )
            for i in (1, 2)
        ]

    old = games()
    sample = {1: [(g, g["players"][0]) for g in old]}
    assert dota.prediction(d, sample)[9:11] == (1, 15)
    assert dota.prediction(d, {1: sample[1] * 2})[9] == 0
    assert dota.prediction(dict(d, offered_sides=["over"]), sample) is None
    with closing(sqlite3.connect(tmp_path / "forecast.db")) as c:
        c.execute("CREATE TABLE forecasts(id TEXT PRIMARY KEY,body TEXT)")
        c.execute("INSERT INTO forecasts VALUES(?,?)", ("d", json.dumps(d)))
        assert dota.observe(tmp_path, c, old, [d], clock=lambda: h.ts(AT))["saved"] == 1
        out = dota.observe(tmp_path, c, old + games("x", START, END), [], clock=lambda: h.ts(LATER))
        assert out["examined"] == out["revisions"] == 1
        assert list(h.rows(tmp_path / h.FILE))[0]["actual"] == 15
    assert dota.prediction(d, sample, {}) is None
    results = games("x", START, END)
    assert dota._result(d, results[:1], None) is None
    assert dota._result(d, results + results, None) is None
    assert dota._result(d, [dict(results[0], timing_verified=False), results[1]], None) is None
    results[0]["players"][0].update(team_id="away")
    assert dota._result(d, results, None) is None
    other = games("x", START, END)
    for g in other:
        for p in g["players"][5:]:
            p["team_id"] = "different"
    assert dota._result(d, other, None) is None
    with pytest.raises(ValueError):
        dota.prediction(dict(d, lineup=lineup[:-1]), sample)
