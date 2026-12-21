"""Boundary tests for isolated NHL split acquisition and durable v2 delivery."""
from datetime import datetime
import json
from types import SimpleNamespace

import pytest

from scripts.github_sport_backfill import storage_check
from scripts.upload_sport_history import upload
from sports.new_sports import handoff, history_capacity as hc, source_archive, split_collect, store
from sports.tests.test_verified_splits_1213 import _nhl, ASOF, NEXT


@pytest.mark.parametrize("total", [12 * 1024**3, 100 * 1024**3])
def test_only_nhl_splits_with_full_spare_volume(tmp_path, monkeypatch, total):
    path = tmp_path / "nhl" / "splits" / "history.db"
    monkeypatch.delenv("SPORTS_NHL_SPLITS_ROOM", raising=False)
    space = SimpleNamespace(total=total, free=max(hc.RESERVE, total // 5) + 320 * hc.MIB)
    monkeypatch.setattr(hc.shutil, "disk_usage", lambda _: space)
    assert hc.split_limit(path, "nhl") == 512
    assert hc.split_limit(path, "cfb") == 192
    assert hc.split_limit(tmp_path / "cfb" / "splits" / "history.db", "cfb") == 192
    assert hc.split_limit(tmp_path / "cfb" / "splits" / "history.db", "nhl") == 192
    assert hc.split_limit(tmp_path / "nhl" / "history.db", "nhl") == 192
    assert hc.split_limit(path.with_name("other.db"), "nhl") == 192
    assert hc.limit(tmp_path / "nhl" / "history.db", "nhl") == 512
    monkeypatch.setenv("SPORTS_NHL_SPLITS_ROOM", "0")
    assert hc.split_limit(path, "nhl") == 192
    monkeypatch.setenv("SPORTS_NHL_SPLITS_ROOM", "1")
    space.free -= 1
    assert hc.split_limit(path, "nhl") == 192

    def unavailable(_):
        raise OSError

    monkeypatch.setattr(hc.shutil, "disk_usage", unavailable)
    assert hc.split_limit(path, "nhl") == 192


def test_collector_and_import_reports_agree_with_wal(tmp_path, monkeypatch):
    root = tmp_path / "new_sports"
    path = root / "nhl" / "splits" / "history.db"
    path.parent.mkdir(parents=True)
    path.touch()
    wal = path.with_name("history.db-wal")
    wal.touch()
    monkeypatch.setenv("SPORTS_NHL_SPLITS_ROOM", "1")
    monkeypatch.setattr(hc.shutil, "disk_usage", lambda _: SimpleNamespace(total=100 * 1024**3, free=45 * 1024**3))
    # Simulate the old limit without allocating hundreds of MiB in CI.
    real = type(path).stat

    def stat(p, *args, **kw):
        normal = real(p, *args, **kw)
        if p in (path, wal):
            return SimpleNamespace(st_size=(191 if p == path else 2) * hc.MIB)
        return normal

    monkeypatch.setattr(type(path), "stat", stat)
    assert hc.sizes(root, ["nhl"])["nhl_splits"] == {"file_mib": 193, "limit_mib": 512}
    assert storage_check(tmp_path)["capacity_warnings"] == []
    monkeypatch.setenv("SPORTS_NHL_SPLITS_ROOM", "0")
    assert hc.sizes(root, ["nhl"])["nhl_splits"]["limit_mib"] == 192
    warning, = storage_check(tmp_path)["capacity_warnings"]
    assert warning["cap_bytes"] == 192 * hc.MIB and warning["bytes"] == 193 * hc.MIB


def test_old_limit_retry_preserves_history_and_import_clock(tmp_path, monkeypatch):
    game, boxes = _nhl()
    root = tmp_path / "new_sports"
    target, inbox = tmp_path / "target", tmp_path / "inbox"
    main = root / "nhl" / "history.db"
    store.append(main, boxes)
    original = main.read_bytes()
    live = target / "nhl" / "splits" / "history.db"
    monkeypatch.setenv("SPORTS_NHL_SPLITS_ROOM", "1")
    monkeypatch.setattr(hc.shutil, "disk_usage", lambda _: SimpleNamespace(total=100 * 1024**3, free=45 * 1024**3))
    size = [193]
    monkeypatch.setattr(source_archive, "live_bytes", lambda *_: size[0] * hc.MIB)

    class Fixture:
        def get(self, url):
            if "/skater/faceoffwins?" in url:
                return json.dumps({"total": 0, "data": []})
            assert url.endswith("/score/2025-12-10")
            return json.dumps({"currentDate": "2025-12-10", "games": [game]})

    def collect():
        return split_collect.batch("nhl", None, root, client=Fixture(), clock=lambda: datetime.fromisoformat(ASOF))

    size[0] = 512
    with pytest.raises(RuntimeError, match="capacity"):
        collect()
    size[0] = 193
    assert collect()["new_rows"] == 3
    assert collect()["new_rows"] == 0

    def send(body=None, packet_id=None):
        assert handoff.decode(body)["version"] == 2
        handoff.flush(body, inbox)
        # A restrictive rollback must not acknowledge an uncommitted receipt.
        monkeypatch.setenv("SPORTS_NHL_SPLITS_ROOM", "0")
        assert handoff.drain(inbox, target)["errors"] == 1
        assert (inbox / "pending" / (body["id"] + ".json")).exists()
        assert not (inbox / "receipts" / (body["id"] + ".json")).exists()
        monkeypatch.setenv("SPORTS_NHL_SPLITS_ROOM", "1")
        assert handoff.drain(inbox, target)["added"] == 3
        return handoff.status(body["id"], inbox)

    assert upload(tmp_path, "nhl", send=send, supplement=True)["uploaded"] == 3
    assert upload(tmp_path, "nhl", send=send, supplement=True)["uploaded"] == 0
    assert store.history(live, "nhl", boxes[0]["player_id"])[0]["stats"]["full_game:first_goal_scorer"] == 1
    assert not store.history(live, "nhl", boxes[0]["player_id"], as_of=NEXT)
    assert not (target / "nhl" / "history.db").exists()
    assert main.read_bytes() == original
