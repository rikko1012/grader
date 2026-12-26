"""Only fixed Dabble poll stages survive a restart, never request values."""
import gzip
import json

import pytest

import book_providers as bp
import dabble_resume as resume
from tests.test_dabble_restart_1221 import direct, tick  # noqa: F401
from tests.test_pickem_readers import Fake, NOW


def test_discovery_proof_survives_a_hold_with_price_retention_off(tmp_path, direct, monkeypatch):
    monkeypatch.delenv("SCOUT_DABBLE_RESUME")
    src = Fake()
    src.err = bp.FetchError("HTTP 403", 403)
    initial = tick(tmp_path, NOW, src)
    assert initial["read_phase"] == "competitions"
    bp.reset()
    resumed = tick(tmp_path, NOW + 300, src)
    assert resumed["read_phase"] == "competitions"
    assert len(src.calls) == 1 and not resumed["offers"] and not resumed["at"]
    assert resumed["next_at"] == initial["next_at"] and resumed["backoff_until"] == initial["backoff_until"]
    health = next(r for r in bp.health(NOW + 300) if r["id"] == "dabble")
    assert health["state"] == "refused" and health["read_phase"] == "competitions"


@pytest.mark.parametrize("value,expected", [("fixture details nba", "fixture details nba"),
    ("fixture list nfl", "fixture list nfl"), ("fixture details nba/123", None),
    ("arbitrary text", None), ({"id": 123}, None), ([], None), (None, None)])
def test_only_recognized_phases_are_written_or_loaded(tmp_path, direct, value, expected):
    src = Fake()
    src.err = bp.FetchError("HTTP 403", 403)
    st = tick(tmp_path, NOW, src)
    st["read_phase"] = value
    p = bp.providers()["dabble"]
    resume.save(tmp_path, st, p)
    path = resume.path(tmp_path)
    body = json.loads(gzip.decompress(path.read_bytes()))
    assert body.get("read_phase") == expected
    body["read_phase"] = value
    path.write_bytes(gzip.compress(json.dumps(body).encode()))
    proof = resume.load(tmp_path, p, NOW + 10, bp.norm)
    assert proof["read_phase"] == expected and proof["next_at"] == st["next_at"]
