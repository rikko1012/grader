"""prices-fix-1221 (sports side): SPORTS_HARDROCK_NBA=0 removes NBA from the Hard Rock relay. Moved from
tests/test_prices_fix_1221.py (CS2/web tests must not import sports - test_sports_isolation)."""
from datetime import timedelta

import pytest


def test_sports_hardrock_nba_zero_removes_nba(monkeypatch):
    from sports.books import hardrock, hardrock_relay
    monkeypatch.setenv("SPORTS_HARDROCK_RELAY", "1")
    monkeypatch.delenv("SPORTS_HARDROCK_NBA", raising=False)
    assert hardrock.relay_leagues() == ("nfl", "nba") and hardrock.HardRock().leagues == ("nfl", "nba")
    assert hardrock_relay.status()["supported_leagues"] == ["nfl", "nba"]
    monkeypatch.setenv("SPORTS_HARDROCK_NBA", "0")
    assert hardrock.relay_leagues() == ("nfl",) and hardrock.HardRock().leagues == ("nfl",)
    assert hardrock_relay.status()["supported_leagues"] == ["nfl"]
    assert list(hardrock_relay.read_batches(None, "nba", None)) == []       # no ingestion (returns before any db read)
    from scripts import collect_hardrock
    state = dict(queue=0, queued=0, written=0, errors=0, supported_leagues=hardrock_relay.status()["supported_leagues"])
    assert collect_hardrock._supported(state) == {"nfl"}                    # the collector never pages NBA


def test_nba_capture_in_the_spool_is_skipped_after_rollback_and_nfl_still_ingests(tmp_path, monkeypatch):
    from scripts.collect_hardrock import compact
    from sports.books import hardrock_relay as relay, store
    from sports.tests.test_hardrock_1209 import F, NOW, game
    from sports.tests.test_hardrock_nba_1221 import capture as nba_capture, sample
    monkeypatch.delenv("SPORTS_HARDROCK_STATE", raising=False)
    monkeypatch.setattr(relay, "root", lambda: tmp_path / "spool")
    monkeypatch.setattr(relay, "now_utc", lambda: NOW)
    monkeypatch.delenv("SPORTS_HARDROCK_NBA", raising=False)
    nba = relay.decode(nba_capture(sample(), "nba"), now=NOW)           # accepted while NBA is on
    nfl = relay.decode(relay.pack(dict(observed_at=NOW.isoformat(), league="nfl", state="oh", ladder=F["ladder"],
                                       event=compact(game()))), now=NOW)
    relay.flush(nba)
    relay.flush(nfl)
    monkeypatch.setenv("SPORTS_HARDROCK_NBA", "0")
    with pytest.raises(ValueError):
        relay.decode(nba_capture(sample(), "nba"), now=NOW)              # uploads refused
    db = store.connect(path=tmp_path / "books.db", dsn="")
    try:
        later = NOW + timedelta(seconds=20)
        assert len(list(relay.read_batches(db, "nfl", later))) == 1       # the NBA frame ahead of it does not stall NFL
        assert list(relay.read_batches(db, "nba", later)) == []
        assert not db.all("SELECT key FROM sports_book_settings WHERE key LIKE 'hardrock_relay:nba:event:%'")
    finally:
        db.close()
