"""Protect complete daily grading and optional quality export across batch boundaries."""
from datetime import datetime, timezone
import json
import weakref

import pytest

from forecast_feedback import quality, quality_sources
from sports.model import gradecheck, shown
from sports.tests.test_as_shown_1203 import _entry


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 4, 12, tzinfo=timezone.utc)


@pytest.fixture
def slate(monkeypatch):
    monkeypatch.setattr(gradecheck, "datetime", Clock)
    monkeypatch.setattr(gradecheck, "_RECEIPT_BATCH", 2)
    monkeypatch.setenv("SCOUT_QUALITY_1213", "1")
    data = [
        _entry("A", "pp", platform="prizepicks"),
        _entry("A", "ud"),
        _entry("B", "h", side=None, grade=None, chance=None, reason="hold:role"),
        _entry("C", "c", basis="incl_push"),
        _entry("D", "d"),
    ]
    shown.record_as_shown(data, "2026-12-03T12:02:00Z")
    shown.append_correction("A", "ud", _entry("A", "ud", grade="C", side="under", chance=.58),
                            "corrected side", "2026-12-03T12:03:00Z")

    def sample(fid, rid, **kwargs):
        return dict(dict(fid=fid, rid=rid, league="nba", event="E" + fid, player_id=fid,
                         platform="underdog", stat="points", line=20., variant="balanced", po=.52, pu=.43,
                         pp=.05, chosen="over", outcome="over", value=22., sha="test", offer_scope="full_game",
                         mean=20.9, forecast_at="2026-12-03T11:00:00Z", start_utc="2026-12-03T13:00:00Z"),
                    **kwargs)

    return [
        sample("A", "pp", platform="prizepicks"), sample("B", "h"),
        sample("pre-snapshot", "old"), sample("C", "c"),
        sample("D", "d", outcome="push", value=20.), sample("A", "ud"),
        sample("early", "earlier", start_utc="2026-11-03T13:00:00Z"),
    ]


def _prior(rows):
    original = [dict(row) for row in rows]
    snapshots = gradecheck._as_shown_snaps(original)
    count = gradecheck.apply_as_shown(original, snapshots)
    return original, snapshots, count


def test_same_scored_rows_and_quality_file_on_disk_rollover(tmp_path, monkeypatch, slate):
    expected, snapshots, count = _prior(slate)
    at = Clock.now().timestamp()
    expected_dir = tmp_path / "expected"
    expected_dir.mkdir()
    result = quality.write(expected_dir, "nba", lambda: quality_sources.football_basketball(expected, snapshots, at),
                           now=at)
    assert result["state"] == "ready" and result["rows"] == 6
    # Force a real disk rollover with this small fixture.
    real_spool = gradecheck.tempfile.SpooledTemporaryFile
    monkeypatch.setattr(gradecheck.tempfile, "SpooledTemporaryFile",
                        lambda **kw: real_spool(**dict(kw, max_size=1)))
    reader = gradecheck._as_shown_snaps
    sizes = []

    def read(part):
        sizes.append(len(part))
        return reader(part)

    monkeypatch.setattr(gradecheck, "_as_shown_snaps", read)
    assert gradecheck._daily_receipts(slate, "nba", tmp_path) == count == 5
    assert sizes == [2, 2, 2, 1] and slate == expected
    assert slate[0]["lean"] == slate[-2]["lean"] == "under"  # last platform and its correction win
    assert slate[1]["shown"] is False and "as_shown" not in slate[2]
    assert slate[4]["hit"] is None
    assert quality._file(tmp_path, "nba").read_bytes() == quality._file(expected_dir, "nba").read_bytes()


@pytest.mark.parametrize("mode", ["off", "no_root", "current", "timeout", "spool_error", "sample_error", "cap"])
def test_optional_export_cannot_stop_scoring(tmp_path, monkeypatch, slate, mode):
    expected, _, count = _prior(slate)
    written = []

    def fail(*args, **kwargs):
        raise OSError("optional quality unavailable")

    def writer(root, sport, stream, **kwargs):
        written.append(sport)
        if mode == "current":
            return {"state": "current"}
        next(stream())
        raise quality.Bound

    monkeypatch.setattr(quality, "write", writer)
    if mode == "off":
        monkeypatch.setenv("SCOUT_QUALITY_1213", "0")
    if mode == "spool_error":
        monkeypatch.setattr(gradecheck.tempfile, "SpooledTemporaryFile", fail)
    if mode == "sample_error":
        monkeypatch.setattr(quality_sources, "football_basketball", fail)
    if mode == "cap":
        monkeypatch.setattr(quality, "MAX_ROWS", 3)
    root = None if mode == "no_root" else tmp_path
    assert gradecheck._daily_receipts(slate, "nba", root) == count
    assert slate == expected
    assert written == (["nba"] if mode in ("current", "timeout") else [])


def test_late_mandatory_read_failure_aborts_without_a_partial_report(tmp_path, monkeypatch, slate):
    read = gradecheck._as_shown_snaps
    prior = quality._file(tmp_path, "nba")
    prior.write_text(json.dumps({"as_of": 0}))

    def fail_on_second(part):
        if part[0]["fid"] == "pre-snapshot":
            raise shown.AsShownReadError("read failed")
        return read(part)

    monkeypatch.setattr(gradecheck, "_as_shown_snaps", fail_on_second)
    with pytest.raises(shown.AsShownReadError):
        gradecheck._daily_receipts(slate, "nba", tmp_path)
    assert json.loads(prior.read_text()) == {"as_of": 0}


def test_replay_no_longer_overlaps_enriched_league_rows(tmp_path, monkeypatch):
    class Rows(list):
        pass

    refs = []

    def load(*args):
        rows = Rows([{"fid": "f-test", "platform": "underdog"}])
        refs.append(weakref.ref(rows))
        return rows, {}

    def compact(lcon, icon, league):
        assert all(ref() is None for ref in refs)
        return {league: "measured"}

    path = tmp_path / "learning.db"
    path.touch()
    monkeypatch.setattr(gradecheck, "load_rows", load)
    monkeypatch.setattr(gradecheck, "pc_walk_q", lambda *args: ({}, {"letters": True}))
    monkeypatch.setattr(gradecheck, "score_rows", lambda *args, **kwargs: None)
    monkeypatch.setattr(gradecheck, "league_report", lambda rows, lg, info: {"cal_mi": info})
    monkeypatch.setattr(gradecheck, "cal_mi_compact", compact)
    report = gradecheck.run(path)
    assert len(refs) == 2
    for league, result in report["leagues"].items():
        assert result["cal_mi"]["walk_forward_a8a"] == {league: "measured"}


@pytest.mark.parametrize("change", ["removed", "replaced", "schema", "correction", "new_first"])
def test_inconsistent_receipt_pages_keep_the_previous_report(tmp_path, monkeypatch, slate, change):
    """A restore or newly visible receipt cannot silently change the scored basis mid-read."""
    import shutil
    import sqlite3

    prior = quality._file(tmp_path, "nba")
    prior.write_text(json.dumps({"as_of": 1}))
    read = gradecheck._as_shown_snaps

    def mutate_once(part):
        snapshots = read(part)
        if part[0]["fid"] == "A":
            if change == "removed":
                shown.path().rename(shown.path().with_suffix(".moved"))
            elif change == "replaced":
                # An identical replacement will have the same sequence number.
                backup = shown.path().with_suffix(".restored")
                shutil.copyfile(shown.path(), backup)
                backup.replace(shown.path())
            elif change == "schema":
                db = sqlite3.connect(shown.path())
                try:
                    db.execute("DROP TABLE shown_as")
                finally:
                    db.close()
            elif change == "correction":
                shown.append_correction("A", "ud", _entry("A", "ud", side="over"), "newer side",
                                        "2026-12-04T12:01:00Z")
            else:
                shown.record_as_shown([_entry("pre-snapshot", "old")], "2026-12-04T12:01:00Z")
        return snapshots

    monkeypatch.setattr(gradecheck, "_as_shown_snaps", mutate_once)
    with pytest.raises(shown.AsShownReadError):
        gradecheck._daily_receipts(slate, "nba", tmp_path)
    assert json.loads(prior.read_text()) == {"as_of": 1}


def test_unrelated_board_writes_allow_the_same_historical_review(tmp_path, monkeypatch, slate):
    expected, _, count = _prior(slate)
    read = gradecheck._as_shown_snaps

    def append_other(part):
        snapshots = read(part)
        if part[0]["fid"] == "A":
            shown.record_as_shown([_entry("new-event", "fresh")], "2026-12-04T12:01:00Z")
        return snapshots

    monkeypatch.setattr(gradecheck, "_as_shown_snaps", append_other)
    assert gradecheck._daily_receipts(slate, "nba", tmp_path) == count
    assert slate == expected


@pytest.mark.parametrize("legacy", [False, True])
def test_consistently_missing_receipt_source_keeps_previous_rules(monkeypatch, legacy):
    monkeypatch.setattr(gradecheck, "_RECEIPT_BATCH", 1)
    if legacy:
        shown.record("nba", [("f", "points", 20.0, {"po": .6, "pu": .4, "pp": 0., "mode": "S"})],
                     "2026-12-03T12:00:00Z")
    rows = [{"fid": f, "platform": "underdog", "lean": "under"} for f in ("f", "g")]
    expected = [dict(row) for row in rows]
    assert gradecheck._daily_receipts(rows, "nba", None) == 0
    assert rows == expected
