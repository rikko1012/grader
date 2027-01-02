"""The periodic CS2 batch job must never scan all historical picks on startup."""
import json
from types import SimpleNamespace

import pytest

import picklog
import slip_batches as sb


@pytest.fixture
def files(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_PENDING_SETTLEMENT", "1")
    monkeypatch.setattr(sb, "LOG", tmp_path / "batches.jsonl")
    monkeypatch.setattr(sb, "RESULTS", tmp_path / "results.jsonl")
    monkeypatch.setattr(picklog, "DB", tmp_path / "picks.db")
    monkeypatch.setattr(picklog, "_SCHEMA_OK", [False])
    monkeypatch.setattr(picklog, "CORRECTIONS", tmp_path / "corrections.jsonl")


def write(path, *rows):
    with path.open("a", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")


def batch(i, *slugs):
    legs = [dict(nick="p", prop="kills", scope="12", match_slug=m,
                 side="More", line=1.5, p=0.58, mult=1) for m in slugs]
    return dict(batch_id=str(i), slips=[dict(kind="test", n=len(legs), legs=legs)])


def row(slug, actual=2, **kw):
    return dict(player="p", prop="kills", scope="12", match_slug=slug,
                status="settled", actual=actual, **kw)


def insert(rows):
    con = picklog._db()
    try:
        con.executemany("INSERT INTO picks (key,player,prop,scope,match_slug,status,actual,result) "
                        "VALUES (hex(randomblob(16)),:player,:prop,:scope,:match_slug,:status,:actual,:result)",
                        [dict({"result": None}, **r) for r in rows])
        con.commit()
    finally:
        con.close()


def test_no_sql_for_empty_done_or_unidentifiable(files):
    assert sb.settle_pending(None) == []
    write(sb.LOG, batch("old", "past"))
    write(sb.RESULTS, {"batch_id": "old"})
    assert sb.settle_pending(None) == []
    write(sb.LOG, batch("missing", None, ""))
    assert sb.settle_pending(None) == []


def test_pending_only_preserves_all_siblings_and_scope(files):
    write(sb.LOG, batch(1, "a", "b"), batch(2, "a", "c"), batch(3, "obsolete", "a"))
    write(sb.RESULTS, {"batch_id": "3"})
    def lookup(slugs, *, cap, snapshot):
        assert slugs == {"a", "b", "c"} and cap is None and snapshot
        assert not sb._LOCK.locked()
        return [row("a", 0), row("a", 2, result=json.dumps({"source": "hltv"})),
                row("b"), row("c", result=json.dumps({"review": "hold"})), dict(row("c"), scope="1")]
    got = sb.settle_pending(SimpleNamespace(rows_for_matches=lookup))
    assert [(b["batch_id"], b["slips"][0]["status"]) for b in got] == [("1", "won")]


def test_old_and_new_match_on_450_slugs_and_tied_outcomes(files, monkeypatch, tmp_path):
    slugs = [f"m{i}" for i in range(450)]
    insert([row("other")] + [row(m) for m in reversed(slugs)] + [row("m0", 0)])
    exact = picklog.rows_for_matches(slugs, cap=None, snapshot=True)
    assert exact == picklog.settlement_rows()[1:]
    write(sb.LOG, *(batch(i, m, "m0") for i, m in enumerate(slugs)))
    new = sb.settle_pending(picklog)
    assert len(new) == 450 and sb.settle_pending(None) == []
    monkeypatch.setattr(sb, "RESULTS", tmp_path / "legacy.jsonl")
    monkeypatch.setenv("SCOUT_PENDING_SETTLEMENT", "0")
    old = sb.settle_pending(picklog)
    for b in old + new:
        b.pop("settled_at")
    assert new == old


def test_two_readers_and_new_batch_without_duplicate_writes(files):
    write(sb.LOG, batch(1, "a", "b"), batch(2, "a", "b"))
    def lookup(*args, **kwargs):
        with sb._LOCK:
            write(sb.RESULTS, {"batch_id": "1"})
            write(sb.LOG, batch(3, "a", "b"))
        return [row("a"), row("b")]
    log = SimpleNamespace(rows_for_matches=lookup)
    assert [r["batch_id"] for r in sb.settle_pending(log)] == ["2"]
    assert [r["batch_id"] for r in sb.results()] == ["1", "2"]
    insert([row("a"), row("b")])
    assert [r["batch_id"] for r in sb.settle_pending(picklog)] == ["3"]


def test_no_partial_write_when_reader_fails(files):
    write(sb.LOG, batch(1, "a", "b"))
    def fail(*args, **kwargs):
        raise OSError("busy")
    with pytest.raises(OSError):
        sb.settle_pending(SimpleNamespace(rows_for_matches=fail))
    assert not sb.RESULTS.exists()
    insert([row("a"), row("b")])
    assert len(sb.settle_pending(picklog)) == 1


def test_single_committed_view_when_writer_advances_between_chunks(files, monkeypatch):
    slugs = [f"m{i:04d}" for i in range(210)]
    insert([row(m) for m in slugs])
    real = picklog._read_db
    class Read:
        def __init__(self):
            self.reader = real()
            self.n = 0
        def execute(self, sql, *args):
            if sql.startswith("SELECT"):
                self.n += 1
                if self.n == 2:
                    con = picklog._db()
                    try:
                        con.execute("UPDATE picks SET actual=0 WHERE match_slug=?", (slugs[-1],))
                        con.commit()
                    finally:
                        con.close()
            return self.reader.execute(sql, *args)
        def close(self):
            self.reader.close()
    monkeypatch.setattr(picklog, "_read_db", Read)
    assert {r["actual"] for r in picklog.rows_for_matches(slugs, cap=None, snapshot=True)} == {2}
    assert picklog.rows_for_matches([slugs[-1]])[0]["actual"] == 0
