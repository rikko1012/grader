"""A later optional NHL pass must leave the primary roster warm under either cap."""
from datetime import timedelta
import json
import time

import pytest

from sports.new_sports import nhl_sources, nhl_window, store
from sports.tests.test_nhl_window_1213 import AT, NOW, IDS, game


EXTRAS = [f"nhl:nhl:{n}" for n in range(1000, 1040)]


def _source(tmp_path, monkeypatch, *, split=False):
    monkeypatch.setenv("SPORTS_NHL_WINDOW_REUSE", "1")
    monkeypatch.setenv("SPORTS_NHL_LARGE_SLATE_1217", "1")
    root = tmp_path / "nhl"
    path = (root / "splits" if split else root) / "history.db"
    store.append(path, [game(p, 0, i, -4) for i, p in enumerate(IDS + EXTRAS)])
    return path


def _primary(path):
    pages = {}
    with store.history_batch(reuse_nhl=True) as read:
        read.prime_nhl(path, IDS, NOW, time.monotonic() + 5)
        for i, pid in enumerate(IDS):
            assert read(path, "nhl", pid, 40, as_of=NOW)[0]["stats"]["shots_on_goal"] == i
        read.bind_nhl(pages, NOW, False)
    return pages


def _file(path):
    blob = path.with_name(".nhl-card-sources-v1.bin").read_bytes()
    assert len(blob) <= nhl_sources.FILE_LIMIT
    data = json.loads(blob[32:])
    assert len(data["players"]) <= nhl_sources.NHL_SLATE
    return data


@pytest.mark.parametrize("mode", ["box", "detail", "pop", "prime", "interrupted", "bytes"])
def test_price_reads_keep_primary_players_resident(tmp_path, monkeypatch, mode):
    path = _source(tmp_path, monkeypatch, split=mode == "detail")
    if mode != "bytes":
        monkeypatch.setattr(nhl_sources, "NHL_SLATE", len(IDS) + 6)
    with monkeypatch.context() as m:
        if mode == "interrupted":
            m.setattr(nhl_window, "prime", lambda *a: {})
        pages = _primary(path)
    before = _file(path)
    assert set(before["players"]) == set(IDS)
    if mode == "bytes":
        # Force competition at flush only, with room for a few secondary slots.
        used = sum(len(v) + len(nhl_sources._encode(k)) + 8 for k, v in before["players"].items())
        monkeypatch.setattr(nhl_sources, "FILE_LIMIT", 4096 + used + 3000)
    with store.history_batch(reuse_nhl=True) as read:
        read.bind_nhl(pages, NOW, True, {})
        if mode == "pop":
            read.plan_nhl(path, IDS, NOW, time.monotonic() + 5)
            for pid in IDS:
                assert read(path, "nhl", pid, 40, as_of=NOW)
        if mode == "prime":
            read.prime_nhl(path, EXTRAS, NOW, time.monotonic() + 5)
        for i, pid in enumerate(EXTRAS, len(IDS)):
            assert read(path, "nhl", pid, 40, as_of=NOW)[0]["stats"]["shots_on_goal"] == i
    after = _file(path)
    assert before["created"] == after["created"] and before["id"] == after["id"]
    assert set(IDS) <= after["players"].keys()
    assert 0 < len(set(EXTRAS).intersection(after["players"])) < len(EXTRAS)

    def cold(*a, **kw):
        pytest.fail("primary window displaced by optional pricing")

    monkeypatch.setattr(nhl_window, "_read", cold)
    monkeypatch.setattr(nhl_sources.Window, "single", cold)
    _primary(path)


@pytest.mark.parametrize("change", ["bind", "clock", "stamp", "expired"])
def test_unrelated_pass_does_not_pin_old_roster(tmp_path, monkeypatch, change):
    path = _source(tmp_path, monkeypatch)
    monkeypatch.setattr(nhl_sources, "NHL_SLATE", len(IDS))
    pages = _primary(path)
    later = (AT + timedelta(hours=1)).isoformat()
    if change == "stamp":
        store.append(path, [game(IDS[0], 0, 99, -1)])
    if change == "expired":
        monkeypatch.setattr(nhl_sources, "MAX_SECONDS", 0)
        pages.clear()  # new build, no handoff
    with store.history_batch(reuse_nhl=True) as read:
        read.bind_nhl(pages, later if change == "bind" else NOW, True)
        for pid in EXTRAS:
            assert read(path, "nhl", pid, 40, as_of=later if change == "clock" else NOW)
    assert not set(IDS).intersection(_file(path)["players"])

def test_full_nhl_slate_preserves_primary_tail_beyond_relay(tmp_path, monkeypatch):
    path = _source(tmp_path, monkeypatch)
    primary = [f"nhl:nhl:{i}" for i in range(200)]
    optional = [f"nhl:nhl:{i}" for i in range(1000, 1340)]
    store.append(path, [game(pid, 0, 2, -3) for pid in primary + optional])
    pages = {}
    with store.history_batch(reuse_nhl=True) as read:
        read.prime_nhl(path, primary, NOW, time.monotonic() + 5)
        read.bind_nhl(pages, NOW, False)
    assert len(pages[path][2]) == nhl_window.MAX_PLAYERS
    assert set(primary) <= _file(path)["players"].keys()
    with store.history_batch(reuse_nhl=True) as read:
        read.bind_nhl(pages, NOW, True)
        for pid in optional:
            assert read(path, "nhl", pid, 40, as_of=NOW)[0]["stats"]["shots_on_goal"] == 2
    retained = set(_file(path)["players"])
    assert len(retained) == nhl_sources.NHL_SLATE
    assert set(primary) <= retained
    assert len(retained.intersection(optional)) == nhl_sources.NHL_SLATE - len(primary)
