"""Only the unpacked soccer map uses the compact reader. All file gates still apply."""
import base64
import json
import zlib

import pytest

from sports import board_strings, expansion_research as research


def test_shared_soccer_strings_preserve_every_player_and_only_one_generation(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    path = tmp_path / "soccer" / "research.json"
    path.parent.mkdir()
    stamp = "2026-12-28T14:37:00+00:00"
    players = {"first": {"games": [{"known_at": stamp}]}, "second": {"games": [{"known_at": stamp}]}}
    encoded = base64.b64encode(zlib.compress(json.dumps(players).encode())).decode()
    source = json.dumps({"sport": "soccer", "players": {}, "players_z1": encoded})
    path.write_text(source, encoding="utf-8")
    try:
        monkeypatch.setenv("SPORTS_COMPACT_BOARD_STRINGS_1229", "0")
        legacy = research.saved("soccer")
        research._read.cache_clear()
        monkeypatch.setenv("SPORTS_COMPACT_BOARD_STRINGS_1229", "1")
        new = research.saved("soccer")
        assert new is research.saved("soccer") and new == legacy
        assert "players_z1" not in new and new["players"] == players
        a, b = new["players"].values()
        assert a is not b and a["games"] is not b["games"]
        assert a["games"][0]["known_at"] is b["games"][0]["known_at"]
        assert path.read_text(encoding="utf-8") == source
        path.write_text(source.replace(encoded, "broken"), encoding="utf-8")
        assert research.saved("soccer") == {}
    finally:
        research._read.cache_clear()


@pytest.mark.parametrize("sport", ["tennis", "soccer"])
def test_plain_research_keeps_default_decoder(tmp_path, monkeypatch, sport):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(board_strings, "loads", lambda *_: pytest.fail("ordinary map must not change"))
    path = tmp_path / sport / "research.json"
    path.parent.mkdir()
    source = {"sport": sport, "players": {"test": {"games": []}}}
    path.write_text(json.dumps(source), encoding="utf-8")
    try:
        assert research.saved(sport) == source
    finally:
        research._read.cache_clear()
