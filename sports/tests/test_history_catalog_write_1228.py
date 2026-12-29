"""Soccer and tennis publish the same catalogs as before, including interrupted writes."""
import io
import json
import pytest

from sports import expansion_history as h


PLAYER = {"name": "Łucía \"One\"\n東京 🏀", "id": "0009", "club": "A/B", "note": None}
MATCH = {"participants": [PLAYER, PLAYER], "overtime": False, "set": 1, "average": 1.0, "diff": -0.0}


@pytest.mark.parametrize("value", [
    [], {}, [MATCH, MATCH], {"line\n2": MATCH, '"é"': MATCH},
    {"scores": [-2, True, -2.4e-06, 3.2e16, 100**55, "a\\b"]}, {1: MATCH}, None, "one"
])
@pytest.mark.parametrize("name", ["matches.json", "current-matches.json"])
def test_same_bytes_even_with_shared_players_and_unicode(tmp_path, monkeypatch, value, name):
    path = tmp_path / name
    monkeypatch.setenv("SPORTS_CATALOG_WRITE_1228", "0")
    h.atomic_json(path, value)
    before = path.read_bytes()
    monkeypatch.setenv("SPORTS_CATALOG_WRITE_1228", "1")
    h.atomic_json(path, value)
    assert path.read_bytes() == before == json.dumps(value, allow_nan=False, separators=(",", ":")).encode("utf8")
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.parametrize("bad", [float("nan"), -float("inf"), float("inf"), object()])
@pytest.mark.parametrize("name", ["matches.json", "current-matches.json"])
def test_bad_update_keeps_last_committed_answer(tmp_path, bad, name):
    path = tmp_path / name
    h.atomic_json(path, [MATCH])
    before = path.read_bytes()
    with pytest.raises((ValueError, TypeError)):
        h.atomic_json(path, {"valid": MATCH, "next": [bad]} if name == "matches.json" else [MATCH, [bad]])
    assert path.read_bytes() == before
    assert not list(tmp_path.glob("*.tmp"))


def test_write_largest_chunk_is_one_game():
    class Count(io.StringIO):
        peak = 0
        def write(self, chunk):
            self.peak = max(len(chunk), self.peak)
            return super().write(chunk)
    sink = Count()
    h._write_catalog(sink, {str(k): MATCH for k in range(3000)})
    assert sink.peak == len(json.dumps(MATCH, separators=(",", ":")))
    assert len(json.loads(sink.getvalue())) == 3000


def test_failure_before_promotion_keeps_old_file(tmp_path, monkeypatch):
    p = tmp_path / "matches.json"
    h.atomic_json(p, {"older": MATCH})
    def fail(fd):
        raise OSError("disk refused flush")
    monkeypatch.setattr(h.os, "fsync", fail)
    with pytest.raises(OSError):
        h.atomic_json(p, {"new": MATCH})
    assert json.loads(p.read_bytes()) == {"older": MATCH}
    assert not list(tmp_path.glob("*.tmp"))


def test_admin_timing_does_not_advance_stored_results(tmp_path):
    stats = dict(catalog_write_ms=1405, before_research_ms=17650, research_ms=9501, stored_at="2026-12-27T12:00:00Z")
    h.atomic_json(tmp_path / "history-state.json", dict(stats, internal="private"))
    assert h.history_run_status(tmp_path) == stats
