"""Independent sealed offers should not wait behind redundant confirmation reads."""
from contextlib import closing
from collections import Counter

from forecast_feedback import opportunity as op
from sports.new_sports import settle, store, workload_recovery as wr
from sports.tests.test_forecast_price_refresh_1214 import T, source, captured, save_result


def slate(root, n=28):
    base, rows = source()
    base["quote"]["sides"]["under"] = {"multiplier": 1}
    store.append(root / "cbb" / "history.db", rows)
    for i in range(n):
        captured(root, dict(base, offer_id="test" + str(i)), 0, 1.1)
    assert recover(root, 45)["capture"]["forecast"] == n
    revisions = []
    for i in range(n):
        newer = captured(root, dict(base, offer_id="test" + str(i)), 90, 0.91)
        save_result(root, newer, "over", 15, 3900)
        revisions.append(newer)
    return revisions[0]


def recover(root, offset=4400):
    return wr.recover(root, budget=15, clock=lambda: T + offset)


def rows(root):
    with closing(op.reader(root)) as db:
        return db.execute("SELECT ref,actual FROM results ORDER BY id").fetchall()


def test_simultaneous_finals_use_the_time_available(tmp_path, monkeypatch):
    newer = slate(tmp_path)
    events = []
    reader = settle.event_rows

    def watch(*args):
        events.append(args)
        return reader(*args)

    monkeypatch.setattr(settle, "event_rows", watch)
    report = recover(tmp_path)["results"]
    assert report.get("settled") == 28
    assert report.get("refreshed_verified") == 28
    assert len(events) == 1
    assert len(set(rows(tmp_path))) == 28
    assert not recover(tmp_path, 4450)["results"]["checked"]
    save_result(tmp_path, newer, "over", 0, 6500)
    report = recover(tmp_path, 6900)["results"]
    assert report.get("corrected") == 1
    assert report["same_outcome"] == 27
    assert Counter(x for _, x in rows(tmp_path)) == {15: 28, 0: 1}


def test_renewal_work_can_be_resumed_after_rollback(tmp_path, monkeypatch):
    slate(tmp_path, 30)
    monkeypatch.setenv("SCOUT_FAST_OBSERVATIONS_1217", "0")
    assert recover(tmp_path)["results"]["settled"] == 12
    monkeypatch.setenv("SCOUT_FAST_OBSERVATIONS_1217", "1")
    assert recover(tmp_path, 4500)["results"]["settled"] == 18
    assert len({ref for ref, value in rows(tmp_path) if value == 15}) == 30
    assert not recover(tmp_path, 9000)["results"].get("settled")


def test_unseen_first_and_reserve_late_rechecks(tmp_path):
    import time
    from sports.new_sports import review_window
    slate(tmp_path, 22)
    with closing(op.reader(tmp_path)) as db:
        ids = [ref for ref, in db.execute("SELECT ref FROM pending ORDER BY start,ref")]
    # First twelve sorted entries already have a final. The previous reader
    # spent its entire first pass rechecking these.
    import sqlite3
    with closing(sqlite3.connect(tmp_path / op.FILE)) as db, db:
        db.executemany(
            "INSERT INTO results(ref,actual,available,observed,status) VALUES(?,15,?,?,'played')",
            [(ref, T + 3900, T + 4000) for ref in ids[:12]],
        )
    order = [ref for _, ref, _ in review_window.ready(tmp_path, T + 4500, time.monotonic() + 5)]
    assert order[:4] == ids[12:15] + ids[:1]
    assert sorted(order) == ids
    check = recover(tmp_path)["results"]
    assert check["settled"] == 10 and check["same_outcome"] == 12
    assert len(rows(tmp_path)) == 22


def test_late_correction_follows_original_into_archive(tmp_path):
    from datetime import datetime, timezone
    from sports.new_sports import receipt_archive
    first = slate(tmp_path, 3)
    report = receipt_archive.rotate(tmp_path, "settlements",
        now=datetime.fromtimestamp(T + 75 * 86400, tz=timezone.utc), reserve_bytes=0)
    # The high water row remains live to keep row IDs monotone.
    assert report["status"] == "archived" and report["rows"] == 2
    assert recover(tmp_path)["results"]["settled"] == 3
    save_result(tmp_path, first, "over", 0, 6300)
    more = recover(tmp_path, 6700)["results"]
    assert more["corrected"] == 1 and more["same_outcome"] == 2
    assert [v for _, v in rows(tmp_path)] == [15, 15, 15, 0]


def test_interrupt_marks_only_completed_reads(tmp_path, monkeypatch):
    import sqlite3
    from sports.new_sports import review_window
    slate(tmp_path, 5)
    real = review_window.Sources.latest
    calls = []
    with monkeypatch.context() as m:
        def stop(self, key):
            calls.append(key)
            if len(calls) == 3:
                m.setattr(wr.time, "monotonic", lambda: self.deadline)
                err = sqlite3.OperationalError("interrupted")
                err.sqlite_errorcode = sqlite3.SQLITE_INTERRUPT
                raise err
            return real(self, key)
        m.setattr(review_window.Sources, "latest", stop)
        result = recover(tmp_path)["results"]
    assert result["checked"] == result["settled"] == 2
    assert recover(tmp_path, 4500)["results"]["settled"] == 3
    assert len(rows(tmp_path)) == 5


def test_every_active_sport_gets_a_turn_and_future_games_are_skipped(tmp_path):
    import sqlite3
    import time
    from sports.new_sports import review_window
    from sports.new_sports.catalog import NEW_SPORTS

    sports = sorted(NEW_SPORTS)
    assert len(sports) == 7
    with closing(sqlite3.connect(tmp_path / op.FILE)) as db, db:
        op._schema(db)
        db.executemany(
            "INSERT INTO pending VALUES(?,?,?,?,?)",
            [(s + str(n), s, T + 3600 + n, 0, "{}") for s in sports for n in range(150)]
            + [(s + "future", s, T + 8800, 0, "{}") for s in sports]
            + [(s + "recent", s, T, T + 4000, "{}") for s in sports],
        )
    q = list(review_window.ready(tmp_path, T + 4400, time.monotonic() + 3))
    assert len(q) == len({ref for _, ref, _ in q}) == review_window.TOTAL
    assert {s for s, _, _ in q[:7]} == set(sports)
    assert all(ref[len(s):].isdigit() for s, ref, _ in q)
    assert max(Counter(s for s, _, _ in q).values()) <= 28
    assert not list(review_window.ready(tmp_path, T + 4400, time.monotonic() - 1))
