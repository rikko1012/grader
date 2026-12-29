"""One chosen side, corrections and a durable, bounded operations read."""

from __future__ import annotations

from contextlib import closing
from copy import deepcopy
from datetime import timedelta
from functools import partial
import hashlib
import json
import sqlite3
import pytest

from sports.new_sports import side_record as sr, forecast, settle, shadow, receipt_archive, store
from sports.tests.test_early_finals_1214 import prepare, ENABLED, asof, START, iso


@pytest.fixture()
def case(tmp_path):
    t = tmp_path / "input"
    t.mkdir()
    # Simulate a standalone forecast worker only while generating receipts.
    # Earlier tests can leave the shared runner above the worker's RSS limit.
    with pytest.MonkeyPatch.context() as local:
        local.setattr(shadow, "run", partial(shadow.run, rss=lambda: 25.0))
        box = prepare(t)
        store.append(t / "wnba" / "history.db", [box])
        shadow.run(t, env=ENABLED, now=asof(115))
    f = next(receipt_archive.forecast_receipts(t / forecast.DB_NAME))
    receipts = [
        json.loads(r[-1]) for r in receipt_archive._iter_table(t / settle.DB_NAME, "receipts", ["payload"])
    ]
    assert sr._lite(f) is None
    assert not (t / sr.INDEX).exists()
    # Move the generated fixtures forward, keeping time differences intact.
    off = timedelta(days=135)

    def shift(a):
        if isinstance(a, dict):
            return {k: shift(v) for k, v in a.items()}
        if isinstance(a, list):
            return [shift(v) for v in a]
        if isinstance(a, str) and len(a) > 18 and a.startswith("2026-") and a[10] == "T":
            return iso(sr._t(a) + off)
        return a

    f = shift(f)
    receipts = shift(receipts)
    for row in (f, *receipts):
        row["shadow"]["clock"] = "wall"
    assert f["outcome_probs"]["over"] > f["outcome_probs"]["under"]
    return f, receipts, (START + off + timedelta(hours=6)).timestamp()


def stats(fs, rs, now, g="standard"):
    return sr.aggregate(
        [x for f in fs if (x := sr._lite(f))],
        [(n, r["offer_key"], r["seq"], json.dumps(r)) for n, r in enumerate(rs)],
        now,
        lambda: None,
    )["wnba"][g]


def corrected(rs):
    out = deepcopy(rs)
    for r in out:
        r.update(seq=r["seq"] + 1, outcome="under", value=8, status="win" if r["side"] == "under" else "loss")
    return out


def test_one_decision_each_and_latest_correction(case):
    f, r, now = case
    b = stats([f, f], r, now)
    assert b["win"] == b["events"] == b["selected"] == 1 and b["loss"] == 0
    assert stats([f], r[:1], now)["pending"] == 1
    assert stats([f], corrected(r) + r, now)["loss"] == 1
    assert stats([f], r + corrected(r)[:1], now)["conflict"] == 1
    later = dict(f, id="z", status="refused")
    assert stats([later, f], r, now)["refused"] == 1
    assert not stats([f], r, now - 86400)
    assert not stats([f], r, now + sr.WINDOW)
    old = dict(f, id="a", status="refused")
    assert stats([old, f], r, now)["win"] == 1


def test_side_choice_never_scores_an_unavailable_direction(case):
    f, r, now = case
    f["quote"]["sides"].pop("over")
    assert stats([f], r, now, "single")["unoffered"] == 1
    f["outcome_probs"] = {"over": 0.5, "under": 0.5, "push": 0.0}
    assert stats([f], r, now, "single")["no_choice"] == 1
    f["outcome_probs"] = {"over": 0.37, "under": 0.63, "push": 0.0}
    assert stats([f], r, now, "single")["loss"] == 1
    assert not stats([f], r, now)
    f["outcome_probs"]["over"] = float("nan")
    assert stats([f], r, now, "single")["incomplete"] == 1


def test_clock_model_and_join(case):
    f, r, now = case
    for patch in (
        dict(shadow={"clock": "supplied"}),
        dict(artifact_sha256="wrong"),
        dict(version="v2"),
        dict(captured_at=f["start_at"]),
        dict(quote_known_at=f["start_at"]),
        dict(quote=dict(f["quote"], fresh=False)),
        dict(quote=dict(f["quote"], stat="assists")),
        dict(quote=dict(f["quote"], line=5.5)),
    ):
        assert not stats([{**f, **patch}], r, now)
    for key in ("inputs_known_through", "fitted_through"):
        assert stats([{**f, key: f["start_at"]}], r, now)["incomplete"] == 1
    for key in (
        "event_id",
        "player_id",
        "provider_event_id",
        "provider_player_id",
        "scope",
        "line",
        "stat",
        "side",
        "value",
        "outcome",
    ):
        broken = deepcopy(r)
        broken[1][key] = "different"
        assert stats([f], broken, now)["conflict"] == 1, key
    for patch in (
        {"shadow": {"clock": "supplied"}},
        {"settle_version": "old"},
        {"settled_at": f["forecast_at"]},
    ):
        assert stats([f], [dict(t, **patch) for t in r], now)["unverified"] == 1


def test_push_and_void_separate(case):
    f, r, now = case
    f["line"] = f["quote"]["line"] = 14.0
    for a in r:
        a.update(line=14.0, status="push", outcome="push", value=14)
        a["offer_key"] = settle.offer_key(a)
    assert stats([f], r, now)["push"] == 1
    assert stats([f], [dict(t, status="void", outcome=None, value=None) for t in r], now)["void"] == 1
    assert stats([f], [dict(t, status="pending", reason="rule_unverified") for t in r], now)["unverified"] == 1


def _fill(root, f, r):
    forecast.capture(root / forecast.DB_NAME, f, captured_at=f["captured_at"])
    for v in r:
        settle.record(root / settle.DB_NAME, v)


def test_index_is_disposable_latest_private_atomic(case, tmp_path, monkeypatch):
    f, r, now = case
    _fill(tmp_path, f, r)
    roots = [tmp_path / v for v in (forecast.DB_NAME, settle.DB_NAME)]

    def digests():
        return [hashlib.sha256(p.read_bytes()).hexdigest() for p in roots]

    old = digests()
    monkeypatch.setattr(sr.time, "time", lambda: now)

    def pull():
        return sr.refresh(tmp_path, seconds=4, rss_ok=lambda: True)

    assert sr.read(tmp_path) == {}
    assert pull() == "published"
    assert digests() == old
    assert sr.read(tmp_path)["sports"]["wnba"]["standard"]["win"] == 1
    last = (tmp_path / sr.FILE).read_bytes()
    assert b"prizepicks" not in last and b"espn:" not in last
    assert pull() == "recent"
    now += 1200
    with pytest.raises(TimeoutError):
        sr.refresh(tmp_path, seconds=8, rss_ok=lambda: False)
    assert (tmp_path / sr.FILE).read_bytes() == last
    for row in corrected(r):
        row.update(settled_at=(sr._t(f["start_at"]) + timedelta(hours=5)).isoformat())
        settle.record(tmp_path / settle.DB_NAME, row)
    assert pull() == "published"
    assert sr.read(tmp_path)["sports"]["wnba"]["standard"]["loss"] == 1
    now += 1200
    (tmp_path / sr.INDEX).unlink()
    assert pull() == "published"
    assert sr.read(tmp_path)["sports"]["wnba"]["standard"]["loss"] == 1
    for garbage in (b"[]", b"x" * (sr.LIMIT + 1), b'{"model":"n/a"}'):
        (tmp_path / sr.FILE).write_bytes(garbage)
        assert sr.read(tmp_path) == {}


def test_verified_archive_corrections_and_lookup_conflict(case, tmp_path, monkeypatch):
    from datetime import datetime, timezone

    f, rs, now = case
    seq_bad = [(n, r["offer_key"], r["seq"] + 1, json.dumps(r)) for n, r in enumerate(rs)]
    stat = sr.aggregate([sr._lite(f)], seq_bad, now, lambda: None)
    assert stat["wnba"]["standard"]["conflict"] == 1
    _fill(tmp_path, f, rs)
    later = {**rs[-1], "offer_id": "extra-offer"}
    settle.record(tmp_path / settle.DB_NAME, later)
    status = receipt_archive.rotate(
        tmp_path, "settlements", now=datetime.fromtimestamp(now, timezone.utc) + timedelta(days=70), max_rows=50
    )
    assert status["status"] == "archived"
    monkeypatch.setattr(sr.time, "time", lambda: now)

    def pull():
        sr.refresh(tmp_path, seconds=5, rss_ok=lambda: True)
        return sr.read(tmp_path)["sports"]["wnba"]["standard"]

    assert pull()["win"] == 1
    for v in corrected(rs):
        v["settled_at"] = (sr._t(f["start_at"]) + timedelta(hours=4)).isoformat()
        settle.record(tmp_path / settle.DB_NAME, v)
    now += 1200
    assert pull()["loss"] == 1
    assert pull().get("win", 0) == 0


def test_interrupted_scan_resumes_without_replacing_complete_read(case, tmp_path, monkeypatch):
    import sqlite3
    from contextlib import closing

    f, r, now = case
    _fill(tmp_path, f, r)
    monkeypatch.setattr(sr.time, "time", lambda: now)
    sr.refresh(tmp_path, seconds=5, rss_ok=lambda: True)
    first = sr.read(tmp_path)
    for i in range(140):
        a = dict(f, inputs_hash="new-" + str(i))
        forecast.capture(tmp_path / forecast.DB_NAME, a, captured_at=a["captured_at"])
    now += 1200

    def stop():
        with closing(sqlite3.connect(tmp_path / sr.INDEX)) as db:
            return db.execute("select n from cursor_v1").fetchone()[0] < 128

    with pytest.raises(TimeoutError):
        sr.refresh(tmp_path, seconds=6, rss_ok=stop)
    assert sr.read(tmp_path) == first
    assert sr.refresh(tmp_path, seconds=6, rss_ok=lambda: True) == "published"
    assert sr.read(tmp_path)["sports"] == first["sports"]
    with closing(sqlite3.connect(tmp_path / sr.INDEX)) as db:
        assert db.execute("select n from cursor_v1").fetchone()[0] == 141


# Archive rotations use the same real worker fixture as the cases above. Keep
# them in this fresh-process suite, which exercises the real memory guard.
def _live(root, f, ids):
    path = root / forecast.DB_NAME
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS forecasts(id TEXT PRIMARY KEY,payload TEXT)")
        db.execute(receipt_archive.MANIFEST_DDL)
        db.executemany(
            "INSERT INTO forecasts(rowid,id,payload) VALUES(?,?,?)",
            [(n, f"id-{n}", json.dumps(f)) for n in ids],
        )
    return path


def _segment(path, f, name, ids, *, view=False):
    """Small sealed fixture. A packed archive exposes _rowid through a view."""
    file = f"forecasts/{name}.sqlite"
    p = receipt_archive.archive_dir(path.parent) / file
    p.parent.mkdir(parents=True, exist_ok=True)
    table = "backing" if view else "seg_rows"
    with closing(sqlite3.connect(p)) as db, db:
        db.execute(f"CREATE TABLE {table}(_rowid INTEGER PRIMARY KEY,id TEXT,payload TEXT)")
        db.executemany(
            f"INSERT INTO {table} VALUES(?,?,?)",
            [(n, f"id-{n}", json.dumps(f)) for n in ids],
        )
        if view:
            db.execute("CREATE VIEW seg_rows AS SELECT _rowid,id,payload FROM backing")
    entry = dict(
        segment_id=name, file=file, bytes=p.stat().st_size,
        key_range=dict(rowid_lo=min(ids), rowid_hi=max(ids)),
    )
    with closing(sqlite3.connect(path)) as live, live:
        live.execute(
            "INSERT INTO archive_manifest VALUES(?,?,?,?,?,?)",
            (name, "forecasts", min(ids), max(ids), len(ids), json.dumps(entry)),
        )
    return p


def _cursor(db):
    return db.execute("SELECT n,rid FROM cursor_v1").fetchone()


def _assert_index(db, ids):
    assert _cursor(db) == (max(ids), f"id-{max(ids)}")
    assert {r[0] for r in db.execute("SELECT rid FROM selected_v1")} == {f"id-{n}" for n in ids}


def test_restart_and_rotation_across_overlapping_segments(tmp_path, case, monkeypatch):
    f, _, now = case
    path = _live(tmp_path, f, [128, 169, 170])
    for i in reversed(range(1, 43)):
        _segment(path, f, str(i), [n for n in range(i, 169, 42) if n != 128], view=i % 2)

    original = receipt_archive._open_segment
    opened = []

    def one_at_a_time(*args):
        if opened:
            with pytest.raises(sqlite3.ProgrammingError, match="closed"):
                opened[-1].execute("SELECT 1")
        opened.append(original(*args))
        return opened[-1]

    monkeypatch.setattr(receipt_archive, "_open_segment", one_at_a_time)
    # Time runs out after the first checkpoint. The cursor and the selected
    # receipts must be durable together, including the final hot row.
    with closing(sqlite3.connect(tmp_path / sr.INDEX)) as db:
        def check():
            if _cursor(db):
                raise TimeoutError

        with pytest.raises(TimeoutError):
            sr._update_index(db, path, check, now)
        _assert_index(db, range(1, 129))
    with closing(sqlite3.connect(path)) as live, live:
        live.execute("DELETE FROM forecasts WHERE rowid IN (128,169)")
    _segment(path, f, "rotated", [128, 169], view=True)
    with closing(sqlite3.connect(tmp_path / sr.INDEX)) as db:
        sr._update_index(db, path, lambda: None, now)
        _assert_index(db, range(1, 171))
        # Once the cursor is hot and the history is behind it, no segment
        # should be opened to process a new live receipt.
        monkeypatch.setattr(receipt_archive, "_open_segment", lambda *_: pytest.fail("reopened history"))
        _live(tmp_path, f, [171])
        sr._update_index(db, path, lambda: None, now)
        _assert_index(db, range(1, 172))


def test_archived_cursor_sparse_holes_and_restored_source(tmp_path, case):
    f, _, now = case
    n = 10**10
    path = _live(tmp_path, f, [1, 2])
    with closing(sqlite3.connect(":memory:")) as db:
        sr._update_index(db, path, lambda: None, now)
        with closing(sqlite3.connect(path)) as live, live:
            live.execute("DELETE FROM forecasts")
        _segment(path, f, "sparse", [1, 2, n], view=True)
        _live(tmp_path, f, [n + 1])
        checks = iter(range(24))
        sr._update_index(db, path, lambda: next(checks), now)
        _assert_index(db, [1, 2, n, n + 1])
        # Restoring a different database invalidates the cursor, so old ID
        # 1 must disappear and the new archive must be replayed from zero.
        restored = tmp_path / "restored"
        restored.mkdir()
        path = _live(restored, f, [n + 1])
        _segment(path, f, "restored", [2, n])
        with closing(sqlite3.connect(path)) as live, live:
            live.execute("UPDATE forecasts SET id='restored'")
        sr._update_index(db, path, lambda: None, now)
        assert _cursor(db) == (n + 1, "restored")
        assert {r[0] for r in db.execute("SELECT rid FROM selected_v1")} == {"id-2", f"id-{n}", "restored"}


def test_excluded_receipts_advance_cursor_without_creating_records(tmp_path, case, monkeypatch):
    f, _, now = case
    old = dict(f, sport="unsupported")
    path = _live(tmp_path, old, [130])
    _segment(path, old, "empty", range(1, 130))
    with closing(sqlite3.connect(":memory:")) as db:
        sr._update_index(db, path, lambda: None, now)
        assert _cursor(db) == (130, "id-130")
        assert db.execute("SELECT COUNT(*) FROM selected_v1").fetchone() == (0,)
        monkeypatch.setattr(receipt_archive, "_open_segment", lambda *_: pytest.fail("reopened history"))
        _live(tmp_path, f, [131])
        sr._update_index(db, path, lambda: None, now)
        _assert_index(db, [131])


def test_duplicate_at_window_boundary_never_commits(tmp_path, case):
    f, _, now = case
    path = _live(tmp_path, f, range(1, 129))
    _segment(path, f, "duplicate", [128])
    with closing(sqlite3.connect(":memory:")) as db:
        with pytest.raises(ValueError, match="receipt order"):
            sr._update_index(db, path, lambda: None, now)
        assert not _cursor(db)


def test_missing_active_segment_cannot_advance_past_gap(tmp_path, case):
    f, _, now = case
    path = _live(tmp_path, f, [1, 3])
    segment = _segment(path, f, "missing", [2])
    segment.rename(segment.with_suffix(".unavailable"))
    with closing(sqlite3.connect(":memory:")) as db:
        with pytest.raises(receipt_archive.ArchiveCorrupt):
            sr._update_index(db, path, lambda: None, now)
        assert not _cursor(db)
