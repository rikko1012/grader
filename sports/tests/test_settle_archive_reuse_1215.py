"""A correction pass still resolves current heads on every game, with a bounded file cache."""

import json
import lzma
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from io import BytesIO

import pytest

from sports import archive, store, worker
from sports import settle_archive_reuse as reuse
from sports.tests import helpers as h
from sports.tests.test_audit1128_sportsettle import _fake_espn

EVENTS = [f"nba:espn:{i}" for i in range(1, 6)]
FINAL = "2026-10-24T08:00:00Z"
OLD = "2026-10-20T09:10:00Z"


def shared_files(db, monkeypatch):
    # Four files in each of five games. Three files fit as raw JSON.
    monkeypatch.setattr(archive, "FILES", archive._Files())
    raw_size = 0
    for day in range(4):
        rows = [
            h.offer(
                oid=f"test:{day}:{event}:{i}",
                event_id=event,
                line=20.5 + i,
                observed_at=OLD,
                platform="prizepicks" if i % 7 else "bovada",
            )
            for event in EVENTS
            for i in range(44)
        ]
        assert store.put_many(db, rows)["inserted"] == len(rows)
        ids = [r[0] for r in db.execute("SELECT rid FROM records WHERE kind='offer'")]
        before = db.isolation_level
        try:
            db.isolation_level = None
            result = archive._archive_part(db, "nba", "2026-10-20", ids, FINAL, preset=1)
        finally:
            db.isolation_level = before
        with lzma.open(archive.archive_dir() / result["file"], "rb") as f:
            raw_size += len(f.read())
    monkeypatch.setattr(archive, "LRU_BYTES", raw_size - 1)


def test_full_pass_reuses_files_without_dropping_a_game_or_revision(monkeypatch):
    monkeypatch.delenv("SPORTS_SETTLE_REUSE_1215", raising=False)
    monkeypatch.setenv("SPORTS_SETTLE_COMPACT_1213", "1")
    _fake_espn(monkeypatch, {eid: 29.0 for eid in EVENTS})
    with store.opened() as db:
        for eid in EVENTS:
            store.put(db, h.event(eid=eid))
        shared_files(db, monkeypatch)
        oracle = {
            eid: [(k, r) for k, r in store.offers(db, event_id=eid) if worker.settles_here(r)]
            for eid in EVENTS
        }
        peak = archive.LRU_BYTES
        monkeypatch.setattr(archive, "FILES", archive._Files())
        expected = worker._settle_candidates
        actual = {}

        def collect(con, eid, *args, **kwargs):
            rows = expected(con, eid, *args, **kwargs)
            actual[eid] = rows
            return rows

        monkeypatch.setattr(worker, "_settle_candidates", collect)
        out = worker.settle_league(db, "nba", now=FINAL)
        assert actual == oracle
        assert out["settle_io"]["offers"] == sum(len(rs) for rs in oracle.values())
        assert out["settlements"]["inserted"] == out["settle_io"]["offers"] * 2
        assert archive.FILES.size <= peak
        assert archive.FILES.stats["loads"] < 4 * len(EVENTS)
        assert out["settle_io"]["archive"]["packed"] > 0
        assert 0 < out["settle_io"]["archive"]["load_s"] <= out["settle_io"]["read_s"] + 0.001
        for eid in EVENTS:
            assert worker._settle_candidates(db, eid) == oracle[eid]
        # Hot corrections, late responses, and event moves never reuse an old candidate set.
        _, old = oracle[EVENTS[0]][0]
        new = replace(
            old, line=old.line + 1, observed_at="2026-10-21T10:00:00Z", known_at="2026-10-21T10:00:00Z"
        )
        assert store.put(db, new)["status"] == "revision"
        assert store.put(db, replace(old, line=old.line + 4))["status"] == "late"
        moved = replace(
            new, event_id=EVENTS[1], observed_at="2026-10-21T12:00:00Z", known_at="2026-10-21T12:00:00Z"
        )
        assert store.put(db, moved)["status"] == "revision"
        for event in EVENTS[:2]:
            for limit in [0, 1, 20, 500]:
                ref = [
                    (rid, o)
                    for rid, o in store.offers(db, event_id=event, limit=limit)
                    if worker.settles_here(o)
                ]
                assert worker._settle_candidates(db, event, limit) == ref
        _fake_espn(monkeypatch, {eid: 30.0 for eid in EVENTS})
        corrected = worker.settle_league(db, "nba", now=FINAL)
        assert corrected["settlements"]["revision"] > 0
        assert corrected["moved"] == 1


@pytest.mark.parametrize("ending", [b"", b"\n"])
def test_immutable_line_views_match_through_eviction_and_other_readers(ending):
    objects = [{"rid": i, "payload": {"text": "A\nB\t" + "é" * i}} for i in range(19 * reuse.BLOCK + 3)]
    lines = [json.dumps(row, ensure_ascii=False).encode() for row in objects]
    blocks = reuse.Blocks(BytesIO(b"\n".join(lines) + ending))
    assert len(blocks) == len(lines)
    assert blocks[-1] == objects[-1]
    assert blocks.size >= sum(map(len, blocks.packed))
    with pytest.raises(IndexError):
        blocks[len(lines)]
    indices = list(range(len(lines)))[::2] + list(reversed(range(len(lines)))) * 3
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(blocks.__getitem__, indices)) == [objects[i] for i in indices]
    assert len(blocks.buffers) <= reuse.HOT_BLOCKS


def test_repacks_only_second_miss_in_the_same_enabled_pass(monkeypatch):
    monkeypatch.setenv("SPORTS_SETTLE_REUSE_1215", "1")
    use = reuse.Pass(True)
    key = ("store A", 1)
    assert not reuse.pack_on_miss(key)
    with pytest.raises(RuntimeError), use.reading():
        assert not reuse.pack_on_miss(key)
        with reuse.Pass(False).reading():
            assert not reuse.pack_on_miss(key)
        assert not reuse.pack_on_miss(("store B", 1))
        assert reuse.pack_on_miss(key)
        assert not reuse.pack_on_miss(key)
        raise RuntimeError("interrupted")
    assert not reuse.pack_on_miss(("store B", 1))
    assert use.stats() == {"enabled": True, "loads": 4, "packed": 1, "load_s": 0.0}
    with use.reading():
        for i in range(reuse.MAX_FILES * 2):
            reuse.pack_on_miss(("store C", i))
    assert len(use.seen) <= reuse.MAX_FILES
    monkeypatch.setenv("SPORTS_SETTLE_REUSE_1215", "0")
    with reuse.Pass(True).reading():
        assert not any(reuse.pack_on_miss(key) for _ in range(3))


def test_unreadable_file_fails_and_does_not_poison_the_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_SETTLE_REUSE_1215", "1")
    path = tmp_path / "archive" / "records"
    path.mkdir(parents=True, exist_ok=True)
    file = path / "one.xz"
    db = str(tmp_path / "canonical.db")
    cache = archive._Files()
    file.write_bytes(lzma.compress(b'{"a":3}\n')[:-6])
    with reuse.Pass(True).reading():
        for _ in range(2):
            with pytest.raises((lzma.LZMAError, EOFError)):
                cache.rows(db, 1, lambda _: file.name)
            assert not cache.lru
        file.write_bytes(lzma.compress(b'{"a":3}\n'))
        assert cache.rows(db, 1, lambda _: file.name)[0] == {"a": 3}
