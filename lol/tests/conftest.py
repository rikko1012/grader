import json
import os
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture(autouse=True)
def private_lol_data(monkeypatch, tmp_path):
    """Every test gets its own empty LoL data folder (cache, history, output) and no network at all."""
    # feeds-noblock-1221: the shared feed gate runs at its live default (ON); its store is private to each test
    import feedgate
    monkeypatch.setenv("FEEDGATE_DB", str(tmp_path / "feedgate-request-holds.db"))
    import membudget                                  # helper jobs one at a time: every test has its own turn
    monkeypatch.setenv("SCOUT_JOBS_DIR", str(tmp_path / "jobs-turn"))
    monkeypatch.setattr(membudget, "_WAITS", {})
    monkeypatch.setattr(feedgate, "_GATES", {})
    for k in ("FEEDGATE", "FEEDGATE_SHARE"):          # a workstation's saved rollback never leaks in: tests run the live default
        monkeypatch.delenv(k, raising=False)
    from lol import cache, config, net
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "CACHE_DB", tmp_path / "cache.db")
    monkeypatch.setattr(config, "HISTORY_DB", tmp_path / "history.db")
    monkeypatch.setattr(config, "OUT_DIR", tmp_path / "output")
    monkeypatch.setattr(cache, "_local", threading.local())
    monkeypatch.delenv("LOL_DB_DSN", raising=False)
    # lpf-1 is live by default (LOL_LPF1 unset = on); the lol-1f tests pin the rollback path, the lpf-1 tests set it explicitly
    monkeypatch.setenv("LOL_LPF1", "0")

    def offline(*a, **k):
        raise ConnectionError("network disabled in tests")
    monkeypatch.setattr(net, "_send", offline)


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture
def db():
    from lol import history
    d = history.DB(dsn="")
    yield d
    d.close()


@pytest.fixture
def pg_db():
    """A PostgreSQL history database - only when LOL_TEST_PG_DSN points at a scratch database."""
    dsn = os.environ.get("LOL_TEST_PG_DSN")
    if not dsn:
        pytest.skip("LOL_TEST_PG_DSN not set")
    from lol import history
    d = history.DB(dsn=dsn)
    for t in ("lol_player_games", "lol_games", "lol_sync_state"):
        d.execute(f"DELETE FROM {t}")
    d.execute("DROP TABLE IF EXISTS lol_source_inbox")     # the handoff inbox: handoff.publish creates it again
    d.commit()
    yield d
    d.close()
