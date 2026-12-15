"""Current offer and movement parity across the live store and both archive formats."""

import sqlite3
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from sports import archive, store, worker
from sports.tests import helpers as h

A = "nba:espn:A"
B = "nba:espn:B"
PP = "prizepicks"
UD = "underdog"
NOW = datetime(2026, 10, 24, 12, tzinfo=UTC)


def _scalar(c, ids):
    """Independent reference for the original global MAX(revision) per source and key."""
    result = {}
    for src, key in sorted(set(ids)):
        r = c.execute(
            f"""SELECT record_id,event_id,MAX(revision) FROM records_meta_all
                         WHERE kind='offer' AND source=? AND source_key=? AND {store.CURRENT_SQL}""",
            (src, key),
        ).fetchone()
        if r[0] is not None:
            result[src, key] = (r[0], r[1])
    return result


def _compare(c, rows, eid=A):
    ids = [o.identity() for _, o in rows]
    expected = _scalar(c, ids)
    assert worker._current_offer_revisions(c, ids) == expected
    moved = {
        rid
        for rid, o in rows
        if (cur := expected.get(o.identity())) and cur[0] != rid and cur[1] is not None and cur[1] != eid
    }
    out = {"moved": 0, "moved_examples": [], "moved_check_s": 0.0}
    got = worker._moved_offers(c, SimpleNamespace(event_id=eid), rows, out, raise_errors=True)
    assert got == moved
    assert out["moved"] == sum(rid in moved for rid, _ in rows)
    assert len(out["moved_examples"]) == min(worker.MOVED_EXAMPLES_MAX, out["moved"])
    return expected, got


def _put(c, key, event, hour, source=PP, day=10, **kw):
    offer = h.offer(
        platform=source, oid=key, event_id=event, observed_at=f"2026-10-{day:02d}T{hour:02d}:00:00Z", **kw
    )
    result = store.put(c, offer)
    assert result["status"] in {"inserted", "revision", "late"}
    return result["record_id"], offer


@pytest.mark.parametrize("cold", [False, True])
def test_global_revision_wins_after_moves_late_arrivals_return_and_unlink(monkeypatch, cold):
    with store.opened() as c:
        rows = [
            _put(c, k, A, 10)
            for k in ("shared", "return", "unlinked", "removed", "line", "late", "cold", "switch", "none")
        ]
        rows.append(_put(c, "shared", A, 10, UD))
        for key in ("shared", "return", "unlinked", "removed", "cold"):
            _put(c, key, B, 11)
        _put(c, "shared", A, 11, UD, line=21.0)
        _put(c, "line", A, 12, line=23.5)
        _put(c, "late", B, 8, line=30.5)
        c.execute("UPDATE records SET late=1 WHERE source_key='none'")
        c.commit()
        if cold:
            archive.run_pass(c, now=NOW)
            assert c.execute("SELECT count(*) FROM records WHERE kind='offer'").fetchone()[0] == 0
            assert c.execute("SELECT count(*) FROM arch_revs").fetchone()[0] > 0
        _put(c, "return", A, 12, day=24, line=23.5)
        _put(c, "unlinked", None, 12, day=24)
        _put(c, "removed", B, 12, day=24, availability="removed")
        _put(c, "switch", B, 12, day=24, line=14.5)
        # A later-arriving observation with an older clock must not become current.
        _put(c, "switch", A, 11, day=24, line=10.0)
        assert (
            c.execute("SELECT COUNT(*) FROM records_meta_all WHERE source_key='switch' AND late=1").fetchone()[0]
            == 1
        )
        rows.append(("unknown", h.offer(oid="unknown")))

        def forbidden(*args):
            pytest.fail("movement lookup must never decode an archive file")

        monkeypatch.setattr(archive.FILES, "rows", forbidden)
        expected, moved = _compare(c, rows)
        assert expected[PP, "shared"][1] == B and expected[UD, "shared"][1] == A
        assert expected[PP, "return"][1] == A and expected[PP, "unlinked"][1] is None
        assert expected[PP, "late"][1] == A
        assert (PP, "none") not in expected and (PP, "unknown") not in expected
        assert {o.identity() for rid, o in rows if rid in moved} == {
            (PP, k) for k in ("shared", "removed", "cold", "switch")
        }
        assert worker._current_offer_revisions(c, []) == {}


def test_movement_check_uses_bounded_indexed_batches_per_source():
    with store.opened() as c:
        offers = [
            h.offer(oid=f"same:'?:{k}", platform=p, event_id=A)
            for p, n in ((PP, 515), (UD, 257))
            for k in range(n)
        ]
        store.put_many(c, offers)
        store.put_many(
            c,
            [
                h.offer(oid=off.offer_id, platform=PP, event_id=B, line=24.5, observed_at="2026-10-24T08:00:00Z")
                for off in offers[:30]
            ],
        )
        rows = list(store._latest_rows(c, "offer", "event_id=?", [A], None, 2000))
        cand = [(r["record_id"], store._rec(r)) for r in rows]
        assert len(cand) == len(offers)
        expected = _scalar(c, [o.identity() for _, o in cand])
        before = c.total_changes
        trace = []
        c.set_trace_callback(trace.append)
        out = {"moved": 0, "moved_examples": [], "moved_check_s": 0.0}
        moved = worker._moved_offers(c, SimpleNamespace(event_id=A), cand, out, raise_errors=True)
        c.set_trace_callback(None)
        assert len(moved) == out["moved"] == 30 and len(out["moved_examples"]) == worker.MOVED_EXAMPLES_MAX
        assert expected == worker._current_offer_revisions(c, [o.identity() for _, o in cand] * 2)
        assert c.total_changes == before
        reads = [sql for sql in trace if "records_meta_all" in sql]
        assert 1 <= len(reads) <= 5
        plan = [r[3] for r in c.execute("EXPLAIN QUERY PLAN " + reads[0])]
        # Mixed storage must seek the archive metadata. A scan of the bounded
        # result of the view is fine, a full scan of individual arms is not.
        assert any("archive_rows_ident" in row and "source_key=?" in row for row in plan)
        assert any("arch_segs_ident" in row and "source_key=?" in row for row in plan)
        assert any("arch_revs_seg" in row for row in plan)
        assert any("records_" in row and "source_key=?" in row for row in plan)


def test_legacy_archive_rows_explicit_ids_and_unlinked_current():
    with store.opened() as c:
        c.executemany("INSERT INTO archive_dims(id,v) VALUES(?,?)", enumerate(["offer", PP, A, B], start=1))
        c.executemany(
            """INSERT INTO archive_rows(rid,kind,source,source_key,revision,h10,rid_text,event_id,
            known_at,seen_count,file,ln,late) VALUES(?,1,2,?,?,'0123456789',?,?,'2026-10-10T12:00:00Z',1,1,0,?)""",
            [
                (1, "v1", 1, "legacy-old", 3, 0),
                (2, "v1", 2, "legacy-current", 4, 0),
                (3, "v1", 3, "legacy-late", 3, 1),
                (4, "unlink", 1, "u1", 4, 0),
                (5, "unlink", 2, "u2", None, 0),
            ],
        )
        expected, moved = _compare(c, [("legacy-old", h.offer(oid="v1")), ("u0", h.offer(oid="unlink"))])
        assert expected == {(PP, "v1"): ("legacy-current", B), (PP, "unlink"): ("u2", None)}
        assert moved == {"legacy-old"}


def test_store_without_archive_tables():
    with sqlite3.connect(":memory:") as c:
        c.execute("CREATE TABLE records(kind,source,source_key,revision,late,record_id,event_id)")
        assert archive.install(c) is False
        c.executemany(
            "INSERT INTO records VALUES('offer',?,?,?,0,?,?)", [(PP, "key", 1, "a", A), (PP, "key", 2, "b", B)]
        )
        assert _compare(c, [("a", h.offer(oid="key"))])[1] == {"a"}


def test_cancelled_nfl_event_and_changed_offer_keep_exact_provider_identity():
    a, b = "nfl:espn:1", "nfl:espn:2"
    details = {"league": "nfl", "stat": "rec_yds", "player_id": "nfl:player:espn:15", "player_name": "Test Player"}
    with store.opened() as c:
        event = replace(
            h.event(eid=a, status="cancelled"),
            league="nfl",
            season=2026,
            home_team_id="nfl:team:espn:2",
            away_team_id="nfl:team:espn:18",
        )
        assert store.put(c, event)["status"] == "inserted"
        rows = [_put(c, "nfl:shared", a, 10, src, **details) for src in (PP, UD, "oddsapi:fanduel")]
        rows.append(_put(c, "revoked", a, 10, **details))
        _put(c, "nfl:shared", a, 11, availability="removed", **details)
        _put(c, "nfl:shared", b, 11, UD, availability="suspended", line=23.5, **details)
        _put(c, "nfl:shared", None, 11, "oddsapi:fanduel", **details)
        _put(c, "revoked", b, 11, **details)
        _put(c, "revoked", None, 12, availability="removed", **details)
        heads, moved = _compare(c, rows, a)
        assert heads[PP, "nfl:shared"][1] == a
        assert heads[UD, "nfl:shared"][1] == b
        assert heads["oddsapi:fanduel", "nfl:shared"][1] is None
        assert heads[PP, "revoked"][1] is None
        assert moved == {rows[1][0]}
