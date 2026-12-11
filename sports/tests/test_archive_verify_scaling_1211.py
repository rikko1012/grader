"""Verification must retain integrity checks without rescanning all rows per file."""
import lzma

from sports import archive
from sports.tests.test_archive import world, NOW


def test_verification_aggregates_indices_once(world, monkeypatch):
    con = world[0]
    monkeypatch.setattr(archive, "PART_ROWS", 5)
    made = archive.run_pass(con, now=NOW)
    assert made["error"] is None
    assert con.execute("SELECT COUNT(*) FROM archive_files").fetchone()[0] > 4
    queries = []
    con.set_trace_callback(queries.append)
    try:
        result = archive.verify(con)
    finally:
        con.set_trace_callback(None)
    counts = [q for q in queries if "COUNT(*)" in q.upper()]
    assert result["bad"] == []
    assert len(counts) <= 2, counts
    assert all("GROUP BY" in q.upper() for q in counts)


def test_missing_index_row_still_fails_verification(world):
    con = world[0]
    archive.run_pass(con, now=NOW)
    con.execute("DELETE FROM arch_revs WHERE rid = (SELECT MIN(rid) FROM arch_revs)")
    con.execute("UPDATE archive_files SET verified_at=NULL")
    con.commit()
    result = archive.verify(con)
    assert result["bad"] and result["bad"][0]["rows"][0] != result["bad"][0]["rows"][2]
    assert con.execute("SELECT COUNT(*) FROM archive_files WHERE verified_at IS NOT NULL").fetchone()[0] == 0


def test_invalid_json_is_reported_without_stamping_archive_healthy(world):
    con = world[0]
    archive.run_pass(con, now=NOW)
    name = con.execute("SELECT file FROM archive_files LIMIT 1").fetchone()[0]
    (archive.archive_dir() / name).write_bytes(lzma.compress(b"not-json\n"))
    con.execute("UPDATE archive_files SET verified_at=NULL")
    con.commit()
    result = archive.verify(con)
    assert result["bad"][0]["file"] == name and "error" in result["bad"][0]
    assert con.execute("SELECT COUNT(*) FROM archive_files WHERE verified_at IS NOT NULL").fetchone()[0] == 0
