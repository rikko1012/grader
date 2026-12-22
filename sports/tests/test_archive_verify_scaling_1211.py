"""Verification must retain integrity checks without rescanning all rows per file."""
import lzma
from datetime import datetime, timezone, timedelta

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


def test_restart_reuses_recent_verification_without_scanning_archive_indices(world, monkeypatch):
    con=world[0]
    archive.run_pass(con, now=NOW)
    assert not archive.verify(con)['bad']
    queries=[]
    con.set_trace_callback(queries.append)
    monkeypatch.setattr(archive,'_read_file',lambda *a: (_ for _ in ()).throw(AssertionError('unnecessary reread')))
    try:
        result=archive.verify(con,fresh_for_s=86400)
    finally:
        con.set_trace_callback(None)
    assert result['files']==0 and result['skipped_fresh']>0
    assert not any('GROUP BY' in q.upper() for q in queries)


def test_expired_or_future_stamp_does_not_hide_corrupt_archive(world):
    con=world[0]
    archive.run_pass(con, now=NOW)
    name=con.execute('SELECT file FROM archive_files LIMIT 1').fetchone()[0]
    (archive.archive_dir()/name).write_bytes(lzma.compress(b'not-json\n'))
    for stamp in (None,'invalid',(datetime.now(timezone.utc)-timedelta(days=2)).isoformat(),
                  (datetime.now(timezone.utc)+timedelta(days=2)).isoformat()):
        con.execute('UPDATE archive_files SET verified_at=?',(stamp,));con.commit()
        result=archive.verify(con,fresh_for_s=86400)
        assert result['bad'] and result['files']>0


def test_manual_verify_checks_recent_files_and_new_files_are_not_falsely_stamped(world, monkeypatch):
    con=world[0]
    archive.run_pass(con,now=NOW)
    assert not archive.verify(con)['bad']
    read=archive._read_file
    inserted=[]
    def add_after_snapshot(path):
        if not inserted:
            con.execute("INSERT INTO archive_files(file,kind,league,day,seq,rows,sha256,bytes,min_rid,max_rid,archived_at,version,verified_at) "
                        "SELECT 'new-unchecked',kind,league,day,seq+1,0,'missing',0,0,0,archived_at,version,NULL "
                        "FROM archive_files LIMIT 1")
            inserted.append(True)
        return read(path)
    monkeypatch.setattr(archive,'_read_file',add_after_snapshot)
    result=archive.verify(con)  # default is FULL even when verified moments ago
    assert result['files']>0 and not result['bad']
    assert con.execute("SELECT verified_at FROM archive_files WHERE file='new-unchecked'").fetchone()[0] is None


def test_daily_recheck_still_validates_every_file_and_index(world, monkeypatch):
    con = world[0]
    monkeypatch.setenv("SPORTS_ARCHIVE_SPEED_1217", "1")
    archive.run_pass(con, now=NOW)
    assert not archive.verify(con)["bad"]
    old = "2000-01-01T00:00:00Z"
    con.execute("UPDATE archive_files SET verified_at=?", (old,))
    con.commit()
    files = con.execute("SELECT COUNT(*) FROM archive_files").fetchone()[0]
    original = archive._read_file
    reads = []
    monkeypatch.setattr(archive, "_read_file", lambda path: (reads.append(path), original(path))[1])
    result = archive.verify(con, fresh_for_s=86400)
    assert not reads and not result["bad"] and result["files"] == files
    con.execute("UPDATE archive_files SET verified_at=?", (old,))
    con.execute("DELETE FROM arch_revs WHERE rid=(SELECT MIN(rid) FROM arch_revs)")
    con.commit()
    assert archive.verify(con, fresh_for_s=86400)["bad"]
    assert con.execute("SELECT COUNT(*) FROM archive_files WHERE verified_at=?", (old,)).fetchone()[0] == files
    name = con.execute("SELECT file FROM archive_files LIMIT 1").fetchone()[0]
    path = archive.archive_dir() / name
    path.write_bytes(lzma.compress(b"not-json\n"))
    result = archive.verify(con, fresh_for_s=86400)
    assert path in reads and any("error" in row for row in result["bad"])
