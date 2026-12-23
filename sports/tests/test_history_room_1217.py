"""speed-storage-1217: Valorant and college football history get the room college basketball has."""


def test_history_room_for_valorant_and_college_football(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from sports.new_sports import history_capacity as hc
    monkeypatch.setenv("SPORTS_DISK_ROOM_1222", "0")          # the fixed 1 GiB; following the disk: test_disk_room_1222.py
    monkeypatch.setattr(hc.shutil, "disk_usage", lambda p: SimpleNamespace(total=100 * 1024**3, free=40 * 1024**3))
    for s in ("valorant", "cfb"):
        f = tmp_path / s / "history.db"
        assert hc.limit(f, s) == hc.limit(f, "") == 1024
        assert hc.limit(tmp_path / s / "splits" / "history.db", s) == hc.limit(tmp_path / "nhl" / "history.db", s) == 512
        monkeypatch.setenv("SPORTS_VLR_CFB_HISTORY_ROOM", "0")
        assert hc.limit(f, s) == hc.limit(f, "") == 512
        monkeypatch.delenv("SPORTS_VLR_CFB_HISTORY_ROOM")
    assert hc.limit(tmp_path / "nhl" / "history.db", "") == hc.limit(tmp_path / "cbb" / "history.db", "") == 512
    monkeypatch.setattr(hc.shutil, "disk_usage", lambda p: SimpleNamespace(total=100 * 1024**3, free=20 * 1024**3))
    assert hc.limit(tmp_path / "cfb" / "history.db", "cfb") == 512
