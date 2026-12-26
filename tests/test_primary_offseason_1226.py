"""A paused offseason PP feed has a stricter proof than an empty member board."""
from datetime import datetime, timezone
import json
from types import SimpleNamespace

import pytest

import member_coverage as audit
import workspace_api
import workspace_newsports as web
from sports.new_sports import current_quotes, member
from tests.test_member_watch_1226 import NOW


@pytest.mark.parametrize("age,received,enabled,expected", [
    (899, 0, True, "off"), (1201, 0, True, "unknown"), (899, 1, True, "unknown"),
    (899, 0, False, "unknown"), (299, 0, True, "off")
])
def test_only_verified_empty_pp_pause_counts_as_off(tmp_path, monkeypatch, age, received, enabled, expected):
    at = NOW - age
    now = datetime.fromtimestamp(NOW, timezone.utc)
    built = datetime.fromtimestamp(at, timezone.utc).isoformat()
    directory = tmp_path / "mlb"
    directory.mkdir()
    panel = dict(sport="mlb", platform="prizepicks", received=received, built_at=built)
    (directory / "offers.json").write_text(json.dumps(dict(panel, offers=[])))
    status = dict(panel, status="captured", offers=0, checked_at=at)
    (directory / "quote-status.json").write_text(json.dumps(status))
    monkeypatch.setenv("SCOUT_NEW_SPORTS_EMPTY_BACKOFF", "1" if enabled else "0")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    monkeypatch.setattr(workspace_api, "pools_due", lambda: None)
    monkeypatch.setattr(web, "_SNAP", {})
    monkeypatch.setattr(web, "time", SimpleNamespace(time=lambda: NOW))
    monkeypatch.setattr(audit, "_CACHED", {})
    doc = member.build(tmp_path, "mlb", now=now, env={})
    monkeypatch.setattr(web.remote, "call", lambda *a, **kw: (doc, None))
    _, body = web._build(None, "mlb")
    assert b"confirmed_empty_pp_at" not in body and b"verified_empty_at" not in body
    monkeypatch.setattr(audit, "_snap", lambda _: web._SNAP["mlb"])
    data = audit._observe("mlb", NOW, None)
    assert audit.assess("mlb", data, {}, NOW, 900)[0] == expected
    if age == 899 and expected == "off":
        assert doc["counts"]["confirmed_empty_pp_at"] == at
        other = dict(data, source_times={"prizepicks": at + 1})
        assert audit.assess("mlb", other, {}, NOW, 900)[0] == "unknown"
        assert audit.assess("tennis", dict(data, source_times=dict(data["source_times"], underdog=NOW)), {}, NOW, 900)[0] == "unknown"
        changed = current_quotes._combine("mlb", doc, doc, {"prizepicks": (now, {})}, now)
        assert "confirmed_empty_pp_at" not in changed["counts"]
        assert doc["counts"]["confirmed_empty_pp_at"] == at
    else:
        assert "confirmed_empty_pp_at" not in doc["counts"]
