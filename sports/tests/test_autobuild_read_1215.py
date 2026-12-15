"""Saved archive bytes can be reused, decisions and outcomes cannot."""

from datetime import UTC, datetime

from sports import archive, store
from sports import auto_build_results as ab
from sports.tests.test_auto_build_results_1215 import _build, _seed


def _archived():
    with store.opened() as con:
        for i in range(3):
            _seed(con, event=i + 1, player=i + 1, oid=f"arc-{i}")
        result = archive.run_pass(con, now=datetime(2026, 12, 12, 12, tzinfo=UTC))
        assert result["rows"] >= 3 and not result["error"], result


def test_archive_resume_unfinished_proof_is_never_submitted(monkeypatch):
    _archived()
    original = archive.stream_payloads
    visits = []

    def stalled(con, rids, **kw):
        for rid, data in original(con, rids, **kw):
            visits.append(rid)
            yield rid, data
            if len(visits) == 2:
                raise TimeoutError("do not return this text")

    with store.opened(read_only=True) as con:
        monkeypatch.setattr(archive, "stream_payloads", stalled)
        partial = _build(con)
        assert partial["cells"] == [] and partial["audit"]["rejected"] == {"incomplete_read": 3}
        assert len(visits) == 2
        recovered = _build(con)
        assert recovered["audit"]["accepted"] == 3 and len(visits) == len(set(visits)) == 3
        assert _build(con) == recovered and len(visits) == 3
        assert partial["audit"]["failure"] == {"stage": "archive", "type": "timeout"}
        assert "do not return" not in str(partial)


def test_file_and_metadata_changes_are_not_hidden(monkeypatch):
    _archived()
    with store.opened(read_only=True) as con:
        baseline = _build(con)
        assert baseline["audit"]["accepted"] == 3
    with store.opened() as con:
        files = [archive.archive_dir() / name for (name,) in con.execute("SELECT file FROM archive_files")]
        con.execute("UPDATE arch_revs SET late=1 WHERE rid=(SELECT min(rid) FROM arch_revs)")
        con.commit()
    with store.opened(read_only=True) as con:
        assert _build(con)["audit"]["accepted"] == 2
        for p in files:
            p.write_bytes(b"invalid")
        failed = _build(con)
        assert not failed["cells"] and failed["audit"]["rejected"] == {"incomplete_read": 3}
        assert failed["audit"]["failure"] == {"stage": "archive", "type": "unreadable"}


def test_reuse_cannot_mask_corrections_to_settlement_display_or_artifact(monkeypatch):
    from sports import results_public as rp
    from sports.tests.test_auto_build_results_1215 import NOW

    _archived()
    representatives = []
    original_add = ab.Reliability.add

    def observe(self, row):
        representatives.append(row)
        return original_add(self, row)

    def replay(conn):
        sample = ab.Reliability("nfl", NOW, rp.BANDS)
        for row in representatives:
            sample.add(row)
        return sample.result(conn)["auto_build"]["audit"]

    with store.opened(read_only=True) as con:
        with monkeypatch.context() as m:
            m.setattr(ab.Reliability, "add", observe)
            assert _build(con)["audit"]["accepted"] == 3
        with monkeypatch.context() as m:
            m.setattr(ab.shown, "as_shown_many", lambda fids: {})
            assert replay(con)["rejected"] == {"missing_display": 3}
        with monkeypatch.context() as m:
            versions = {key: ("other", *version[1:]) for key, version in ab._models("nfl").items()}
            m.setattr(ab, "_models", lambda _: versions)
            assert replay(con)["rejected"] == {"forecast_version": 3}
    with store.opened() as con:
        con.execute("UPDATE records SET late=1 WHERE kind='settlement'")
        con.commit()
    with store.opened(read_only=True) as con:
        assert replay(con)["rejected"] == {"settlement_missing": 3}


def test_corrupt_checkpoint_disabled_and_read_only_path_replay_from_original(monkeypatch):
    from sports import config

    _archived()
    with store.opened(read_only=True) as con:
        baseline = _build(con)
        path = config.DATA_DIR / "ab-offer-v1-nfl.cache"
        assert 0 < path.stat().st_size < 8 * 1024 * 1024
        original = archive.stream_payloads
        calls = []

        def watch(con, rids, **kw):
            calls.extend(rids)
            yield from original(con, rids, **kw)

        monkeypatch.setattr(archive, "stream_payloads", watch)
        path.write_bytes(path.read_bytes().replace(b"BUF", b"WAS"))
        assert _build(con) == baseline and len(calls) == 3
        assert _build(con) == baseline and len(calls) == 3
        path.unlink()
        path.with_suffix(".partial").mkdir()
        assert _build(con) == baseline and len(calls) == 6
        path.with_suffix(".partial").rmdir()
        monkeypatch.setenv("SPORTS_AB_RESUME_1215", "0")
        assert _build(con) == baseline and len(calls) == 9
        assert not path.exists()


def test_worker_lends_time_only_when_available(monkeypatch):
    import time

    from sports import results_public as rp
    from sports.tests.test_auto_build_results_1215 import NOW

    seen = []

    def observe(self, con, deadline):
        seen.append(deadline - time.monotonic())
        return iter(())

    monkeypatch.setattr(ab.Reliability, "_units", observe)
    with store.opened() as con:
        _seed(con)
        rp.league_block(con, "nfl", NOW, [])
        for until in (None, time.monotonic() - 20, time.monotonic() + 600):
            sample = ab.Reliability("nfl", NOW, rp.BANDS)
            sample.scanned = 1
            sample.result(con, until=until)
        monkeypatch.setenv("SPORTS_AB_RESUME_1215", "0")
        sample.result(con, until=time.monotonic() + 600)
        assert [round(s) for s in seen] == [6, 6, 60, 6]
