"""The physical forecast rowids are also storage_ops' exported identities."""

import hashlib
import json
import sqlite3
from contextlib import closing

import pytest

import ml_store
import moneyline
import storage_ops as ops


@pytest.fixture
def source(tmp_path, monkeypatch):
    path = tmp_path / "source.db"
    monkeypatch.setattr(moneyline, "db_path", lambda: path)
    with closing(moneyline._connect()) as c, c:
        c.executemany(
            """INSERT INTO ml_forecasts
          (rowid,match_id,model_version,logged_ts,prob_a,team_a,team_b,start,available,reason,baseline_source,odds_policy)
          VALUES (?,?,?,?,?,?,?,'2026-12-15T10:00:00Z',?,?,?,?)""",
            [
                (
                    7,
                    "hltv:1",
                    "ml-baseline-1",
                    "2026-12-15T08:01:00Z",
                    0.536231459825,
                    "Team Ã…",
                    "B",
                    1,
                    None,
                    "kalshi",
                    "exchange",
                ),
                (
                    203,
                    "hltv:2",
                    "ml-sides-2",
                    "2026-12-15T08:02:00Z",
                    None,
                    "C",
                    "D",
                    0,
                    "missing\nprice",
                    None,
                    "sides",
                ),
                (
                    204,
                    "hltv:1",
                    "ml-candidate-1",
                    "2026-12-15T08:03:00Z",
                    0.502,
                    "Team Ã…",
                    "B",
                    1,
                    None,
                    "kalshi",
                    "exchange",
                ),
                (
                    65539,
                    "hltv:1",
                    "ml-baseline-1",
                    "2026-12-15T08:10:00Z",
                    None,
                    "Team Ã…",
                    "B",
                    0,
                    "unavailable",
                    None,
                    None,
                ),
            ],
        )
        c.executemany(
            "INSERT INTO ml_quotes(rowid,platform,market_id,outcome_id,received_ts,match_id) VALUES (?,'kalshi',?,'y','2026-12-15T08:01:00Z',?)",
            [(8, "one", "hltv:1"), (419, "two", "hltv:2")],
        )
    return path


def records(path, table="ml_forecasts"):
    with closing(ml_store._ro(path)) as c:
        return list(c.execute(f"SELECT rowid,* FROM {table} ORDER BY rowid"))


def raw_export(path, monkeypatch, lo=0, hi=100000):
    monkeypatch.setattr(ops, "ml_paths", lambda: (path, path.parent / "ml_archive"))
    monkeypatch.setattr(ops, "_TABLES", {"body": None, "at": 0})
    status, d = ops.ml_tables({"refresh": "1"})
    assert status == 200
    extents = d["tables"]["ml_forecasts"]
    chunks = []
    after = lo
    while True:
        query = {"table": "ml_forecasts", "after": str(after), "upto": str(hi)}
        status, data, h = ops.ml_rows(dict(query, limit="1"))
        assert status == 200 and h["X-Sha256"] == hashlib.sha256(data).hexdigest()
        assert json.loads(h["X-Cols"])[0] == "rowid" and h["X-Mutable"] == "0"
        if data:
            assert int(h["X-Next-After"]) > after
            after = int(h["X-Next-After"])
            chunks.append(data)
        if h["X-Done"] == "1":
            break
    status, digest = ops.ml_digest({"table": "ml_forecasts", "after": str(lo), "upto": str(hi)})
    assert status == 200 and digest["complete"]
    assert (
        digest["count"] == len(chunks) and digest["sha256"] == hashlib.sha256(b"".join(chunks)).hexdigest()
    )
    return extents, chunks, digest["sha256"]


def test_full_restore_preserves_original_export_and_triggers(source, tmp_path, monkeypatch):
    out = tmp_path / "restored.db"
    assert ml_store.restore_db(out, db=source) == 2
    assert raw_export(source, monkeypatch) == raw_export(out, monkeypatch)
    for left, right in [(7, 203), (203, 204), (204, 65538), (65538, 65539)]:
        assert raw_export(out, monkeypatch, left, right) == raw_export(source, monkeypatch, left, right)
    assert records(source, "ml_quotes") == records(out, "ml_quotes")
    with closing(sqlite3.connect(out)) as c:
        for action in ["UPDATE ml_forecasts SET available=1", "DELETE FROM ml_forecasts"]:
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                c.execute(action)


def test_filtered_generator_preserves_both_tables_and_merges_exact_rows(source, tmp_path):
    out = tmp_path / "subset.db"
    old = records(source)
    assert ml_store.write_copy(out, iter(["hltv:2"]), db=source) == 1
    assert records(out) == [old[1]]
    assert records(out, "ml_quotes") == [records(source, "ml_quotes")[1]]
    assert ml_store.write_copy(out, ["hltv:1", "hltv:1"], db=source) == 1
    assert records(out) == old
    assert records(out, "ml_quotes") == records(source, "ml_quotes")
    ml_store.restore_db(out, db=source)
    assert records(out) == old


@pytest.mark.parametrize("collision", ["rowid", "primary", "payload"])
def test_conflicts_abort_all_new_rows_without_mutating_either_side(source, tmp_path, collision):
    out = tmp_path / "existing.db"
    original = records(source)
    # The first source row can be inserted before the conflicting one is encountered.
    row = list(original[1])
    if collision == "rowid":
        row[1] = "hltv:unrelated"
    if collision == "primary":
        row[0] = 999
    if collision == "payload":
        row[4] = "different platform"
    with closing(sqlite3.connect(out)) as c, c:
        cols = ml_store._copy_schema(c, source)
        c.execute(
            f"INSERT INTO ml_forecasts(rowid,{','.join(cols)}) VALUES ({','.join('?' * len(row))})", row
        )
    with pytest.raises(sqlite3.IntegrityError):
        ml_store.restore_db(out, db=source)
    assert records(out) == [tuple(row)]
    assert not records(out, "ml_quotes")
    assert records(source) == original


def test_nonempty_target_keeps_disjoint_prior_rows_and_exact_repeat(source, tmp_path):
    out = tmp_path / "existing.db"
    with closing(sqlite3.connect(out)) as c, c:
        ml_store._copy_schema(c, source)
        c.execute(
            "INSERT INTO ml_forecasts(rowid,match_id,model_version,logged_ts) VALUES(51,'prior','x','earlier')"
        )
    before = records(out)
    for _ in range(2):
        ml_store.restore_db(out, db=source)
        assert records(out) == sorted(records(source) + before)


def test_source_cannot_be_restore_target(source):
    with pytest.raises(ValueError):
        ml_store.restore_db(source, db=source)


def test_interrupted_digest_resumes_across_sparse_ids(source, tmp_path, monkeypatch):
    target = tmp_path / "copy.db"
    ml_store.restore_db(target, db=source)
    monkeypatch.setattr(ops, "DIGEST_BATCH", 2)
    monkeypatch.setattr(ops, "DIGEST_TIME_S", -1)
    rows = records(source)
    for db in (source, target):
        monkeypatch.setattr(ops, "ml_paths", lambda db=db: (db, db.parent / "ml_archive"))
        after = 0
        for end in (203, 65539, 100000):
            status, part = ops.ml_digest({"table": "ml_forecasts", "after": str(after), "upto": "100000"})
            assert status == 200 and part["next_after"] == end
            assert part["complete"] is (end == 100000)
            expected = [r for r in rows if after < r[0] <= end]
            assert part["count"] == len(expected)
            assert part["sha256"] == hashlib.sha256(b"".join(map(ops.canonical, expected))).hexdigest()
            after = end


def test_empty_and_unknown_filters_do_not_copy_other_matches(source, tmp_path):
    target = tmp_path / "empty.db"
    for match_ids in ([], ["hltv:no-such-match"]):
        assert ml_store.write_copy(target, match_ids, db=source) == 0
        assert records(target) == records(target, "ml_quotes") == []
