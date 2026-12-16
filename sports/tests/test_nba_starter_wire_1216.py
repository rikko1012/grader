"""Offline NBA starter-change transport, including the service's real conditional GET path."""
import gzip
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from sports import api_board, config, nba_starter_wire as wire, service


ROW = dict(event="nba:espn:401910116", player="nba:player:espn:5081727", start="2026-12-16T04:00:00Z",
           home="nba:team:espn:22", away="nba:team:espn:7", team="nba:team:espn:22",
           prior="2026-12-16T03:37:40Z", seen="2026-12-16T03:52:40Z")
DOC = {"v": 1, "rows": [ROW]}
RAW = json.dumps({"league": "nba", "part": "primary", "markets": [], "pad": "x" * 4096}).encode()


@pytest.fixture
def files(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(wire, "_JOINED", None)
    monkeypatch.setattr(wire, "_SOURCE", None)
    monkeypatch.setattr(wire, "time", lambda: datetime.fromisoformat(ROW["start"]).timestamp() - 1)
    monkeypatch.setattr(api_board, "_FILES", {})
    monkeypatch.setattr(service, "_ENC", {})
    monkeypatch.setattr(service, "ENC_STATS", service.ENC_STATS.copy())
    changes = tmp_path / "model" / "nba-starter-changes.json"
    changes.parent.mkdir()
    for league in ("nba", "nfl"):
        root = tmp_path / "snapshots" / league
        root.mkdir(parents=True)
        for name in ("board.json", "board_more.json", "board_view.json"):
            (root / name).write_bytes(RAW if league == "nba" else RAW.replace(b"nba", b"nfl"))
    return changes, tmp_path / "snapshots" / "nba" / "board.json"


def read(**query):
    return api_board.board(SimpleNamespace(query=query))


def primary():
    return read(league="nba", part="primary")[1]


def conditional(tag=None, compressed=False):
    # Exercise Handler's ETag, gzip and 304 code without binding a socket.
    req = SimpleNamespace(command="GET", _member_ok=True,
                          headers={"If-None-Match": tag, "Accept-Encoding": "gzip" if compressed else ""},
                          _send_raw=lambda code, body, kind, hdrs, cache: (code, body, hdrs["ETag"]))
    return service.Handler._send(req, *read(league="nba", part="primary"))


def test_conditional_primary_add_unchanged_reread_replace_and_remove(files):
    changes, board = files
    status, body, old = conditional()
    assert status == 200 and body == RAW
    changes.write_text(json.dumps(DOC))
    status, body, added = conditional(old, compressed=True)
    assert status == 200 and added != old
    assert json.loads(gzip.decompress(body)) == dict(json.loads(RAW), nba_starter_changes=DOC)
    assert conditional(added)[:2] == (304, b"")
    # A view change also triggers a second, unconditional primary read.
    assert conditional()[1] == gzip.decompress(body)
    assert board.read_bytes() == RAW and api_board._read(board) == RAW
    new = RAW.replace(b'"markets": []', b'"markets": [{}]')
    board.write_bytes(new)
    status, body, tag = conditional(added)
    assert status == 200 and json.loads(body) == dict(json.loads(new), nba_starter_changes=DOC)
    changes.unlink()
    assert conditional(tag) == (200, new, service.etag_of(new))


def test_only_explicit_nba_primary_and_never_invent_a_board(files):
    changes, board = files
    changes.write_text(json.dumps(DOC))
    assert read(league="nba")[1] == RAW
    for part in ("more", "view"):
        assert read(league="nba", part=part)[1] == RAW
    assert read(league="nfl", part="primary")[1] == RAW.replace(b"nba", b"nfl")
    assert read(league="cs2", part="primary")[0] == 400
    board.unlink()
    assert read(league="nba", part="primary")[0] == 503


def test_one_read_and_combination_per_change_under_concurrent_load(files, monkeypatch):
    changes, board = files
    changes.write_text(json.dumps(DOC))
    opened = []
    real = Path.open

    def counted(path, *args, **kwargs):
        if path in (changes, board):
            opened.append(path)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", counted)
    with ThreadPoolExecutor(max_workers=16) as pool:
        responses = list(pool.map(lambda _: primary(), range(700)))
    assert all(x is responses[0] for x in responses)
    assert opened.count(board) == opened.count(changes) == 1
    # Same length and timestamps, different file identity via atomic publish.
    swapped = changes.with_suffix(".tmp")
    revised = {"v": 1, "rows": [dict(ROW, seen="2026-12-16T03:53:40Z")]}
    swapped.write_text(json.dumps(revised))
    st = changes.stat()
    os.utime(swapped, ns=(st.st_atime_ns, st.st_mtime_ns))
    os.replace(swapped, changes)
    assert json.loads(primary())["nba_starter_changes"] == revised
    assert primary() is not responses[0]
    assert opened.count(changes) == 2


@pytest.mark.parametrize("bad", [
    b"{", b"\xff", json.dumps(DOC).replace('"v": 1', '"v": 1, "v": 1').encode(),
    json.dumps(DOC).encode() + b" " * 32768,
    {"v": 1, "rows": []}, dict(DOC, v=True), dict(DOC, debug="private"),
    *[dict(DOC, rows=[ROW, dict(ROW, **bad)]) for bad in (
        {"player": "nfl:player:espn:11"}, {"event": "nba:espn:01"}, {"team": "nba:team:espn:9"},
        {"away": ROW["home"]}, {"prior": ROW["seen"]}, {"seen": ROW["start"]},
        {"prior": "2026-02-30T03:00:00Z"}, {"seen": "2026-12-16T03:52:40"}, {"note": "private"})],
], ids=lambda _: "invalid")
def test_invalid_optional_file_never_changes_original_bytes(files, bad):
    changes, _ = files
    before = primary()
    changes.write_bytes(bad if isinstance(bad, bytes) else json.dumps(bad).encode())
    assert primary() is before


def test_future_observation_changes_cached_result_exactly_when_due(files, monkeypatch):
    changes, _ = files
    later = dict(ROW, player="nba:player:espn:77", seen="2026-12-16T03:52:41Z")
    changes.write_text(json.dumps({"v": 1, "rows": [ROW, later]}))
    seen = datetime.fromisoformat(ROW["seen"]).timestamp()
    monkeypatch.setattr(wire, "time", lambda: seen - .1)
    assert primary() == RAW
    monkeypatch.setattr(wire, "time", lambda: seen)
    code, body, tag = conditional(service.etag_of(RAW))
    assert code == 200 and json.loads(body)["nba_starter_changes"] == DOC
    monkeypatch.setattr(wire, "time", lambda: seen + 1)
    code, body, _ = conditional(tag)
    assert code == 200 and json.loads(body)["nba_starter_changes"]["rows"] == [ROW, later]


def test_exact_byte_bound_and_row_limit(files):
    changes, _ = files
    rows = [dict(ROW, player=f"nba:player:espn:{i}") for i in range(1, 130)]
    raw = json.dumps({"v": 1, "rows": rows[:-1]}, separators=(",", ":")).encode()
    assert len(raw) < 32768
    changes.write_bytes(raw.ljust(32768))
    assert len(json.loads(primary())["nba_starter_changes"]["rows"]) == 128
    changes.write_bytes(json.dumps({"v": 1, "rows": rows}, separators=(",", ":")).encode())
    assert changes.stat().st_size < 32768 and primary() == RAW
