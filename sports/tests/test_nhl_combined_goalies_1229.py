"""Use the same all-league stream, stored partition and parser as the live job."""
from datetime import datetime
import json

import pytest

from sports import ud_slate
from sports.new_sports import quotes, underdog
from sports.tests.test_nhl_goalie_markets_1229 import AT, SWITCH, ud


NOW = datetime.fromisoformat(AT).timestamp()


def stream(body):
    raw = json.dumps({key: body[key] for key in ("appearances", "games", "over_under_lines", "players")}).encode()
    return (raw[i:i + 53] for i in range(0, len(raw), 53))


def test_goalies_round_trip_via_combined_job(tmp_path, monkeypatch):
    monkeypatch.setenv(SWITCH, "1")
    monkeypatch.setenv("SCOUT_UD_COMBINED", "1")
    body = ud()
    appearance = body["appearances"][0]
    appearance.update(sport_id="NHL", unrelated="omit")
    expected = underdog.parse(body, "nhl", AT)
    report = quotes.combined(tmp_path, platform="underdog", clock=lambda: NOW + 2,
                             reader=lambda path: ud_slate.save_stream(path, stream(body), NOW))
    assert report["sports"]["nhl"]["offers"] == 2
    with ud_slate.Current(tmp_path / ud_slate.FILE, NOW + 2) as snap:
        partition = snap.league("NHL")
        assert partition["appearances"] == [{k: v for k, v in appearance.items() if k != "unrelated"}]
        parsed = underdog.parse(partition, "nhl", snap.observed)
    assert {x["stat"] for x in parsed["offers"]} == {"saves", "goals_allowed"}
    assert parsed["offers"] == expected["offers"]
    assert parsed["market_audit"] == expected["market_audit"]
    monkeypatch.setenv(SWITCH, "0")
    assert not underdog.parse(partition, "nhl", AT)["offers"]


@pytest.mark.parametrize("field,value", [
    ("position_id", None), ("type", None), ("position_id", "other"), ("type", "Team"),
    ("sport_id", "NBA"), ("team_id", "b"),
])
def test_combined_keeps_conflicts_and_never_invents_goalie_evidence(tmp_path, monkeypatch, field, value):
    monkeypatch.setenv(SWITCH, "1")
    monkeypatch.setenv("SCOUT_UD_COMBINED", "1")
    body = ud()
    app = body["appearances"][0]
    if value is None:
        del app[field]
    else:
        app[field] = value
    path = tmp_path / ud_slate.FILE
    ud_slate.save_stream(path, stream(body), NOW)
    with ud_slate.Current(path, NOW + 1) as snap:
        partition = snap.league("NHL")
    assert partition["appearances"][0] == app
    assert not underdog.parse(partition, "nhl", AT)["offers"]
