"""The existing book and research switches gate NBA. No direct web collector."""
import book_providers as bp


def test_relay_sports_are_additive_only_when_enabled(monkeypatch):
    bp.reset()
    monkeypatch.setenv("SCOUT_PICKEM_EXTRA", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setenv("SCOUT_BOOK_HARDROCK", "0")
    assert not bp.enabled("hardrockbet")
    monkeypatch.setenv("SCOUT_BOOK_HARDROCK", "1")
    assert bp.public("hardrockbet")["sports"] == ["nfl", "nba"]
    assert bp.providers()["hardrockbet"]["source"] == "sports_service"
    assert "hardrockbet" not in bp.POLLERS and "relay_sports" not in bp.public("hardrockbet")
    for k in ("SCOUT_PICKEM_EXTRA", "SCOUT_RESEARCH_1220"):
        with monkeypatch.context() as m:
            m.setenv(k, "0")
            assert bp.public("hardrockbet")["sports"] == ["nfl"]
    assert bp.config()["providers"]["hardrockbet"]["sports"] == ["nfl"]
    bp.reset()
