"""Freshness, source identity, clustered judgment and archive failure tests for the daily reader."""
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from gradecore import autotune as at
from sports import auto_tune_job as job
from sports.new_sports import forecast as fc, member, receipt_archive, settle

NOW = datetime(2026, 12, 21, 15, tzinfo=timezone.utc)


def _pair():
    made, start, done = NOW - timedelta(days=2), NOW - timedelta(days=1), NOW - timedelta(hours=1)
    seen = (made - timedelta(seconds=30)).isoformat()
    offer = dict(sport="cbb", platform="underdog", offer_id="o", event_id="cbb:underdog:e", player_id="cbb:underdog:p",
                 stat="points", scope="full_game", line=14.5, start=start.isoformat(), variant="standard", revision="r1",
                 observed_at=seen, sides={s: {"multiplier": 1.0} for s in ("over", "under")})
    proof = dict(provider_event_id=offer["event_id"], provider_player_id=offer["player_id"],
                 event_observed_at=seen, player_observed_at=seen)
    ident = dict(resolved=True, sport="cbb", source="espn", event_id="cbb:espn:e", player_id="cbb:espn:p",
                 checked_at=made.isoformat(), proof=proof, source_start=offer["start"])
    q, h, t = fc.quote_of(offer, made)
    f = dict(version=fc.VERSION, artifact_sha256=fc.ARTIFACT_SHA256, availability_mode="observed", evidence="prospective",
             sport="cbb", platform="underdog", offer_id="o", event_id=ident["event_id"], player_id=ident["player_id"],
             identity=ident, market="points", period="full_game", line=14.5, start_at=offer["start"], forecast_at=made.isoformat(),
             quote_known_at=t, quote=q, quote_hash=h, projection=15.2, outcome_probs={"over": .6, "under": .4, "push": 0.},
             status="ok", shadow={"clock": "wall"}, captured_at=made.isoformat())
    final = dict(sport="cbb", event_id=ident["event_id"], player_id=ident["player_id"], scope="full_game",
                 start=offer["start"], stats=dict(pts=16, min=27), known_at=done.isoformat(), observed_at=done.isoformat())
    rec = settle.settle(offer, ident, "over", [final], settled_at=done)
    assert rec["status"] == "win" and member.join_problem(offer, f, made) is None
    return f, rec


def test_only_exact_prospective_settled_pairs_are_admitted(monkeypatch, tmp_path):
    for name in (fc.DB_NAME, settle.DB_NAME):
        (tmp_path / name).touch()
    f, rec = _pair()
    def read(forecast, receipt):
        snapshots = iter([{"f": ("f", json.dumps(forecast))},
                          {"r": ("r", settle.offer_key(receipt), 1, json.dumps(receipt))}])
        monkeypatch.setattr(job, "_hot_and_sealed", lambda *a: next(snapshots))
        return job.new_sport_rows(tmp_path, "cbb", NOW)
    assert len(read(f, rec)) == 1
    for change in ({"shadow": {"clock": "replay"}}, {"availability_mode": "replay_event_start"},
                   {"evidence": "replay"}, {"version": "other"}, {"artifact_sha256": None}, {"quote_hash": "wrong"},
                   {"event_id": "cbb:espn:other"}, {"outcome_probs": {"over": .6, "under": .4, "push": 1}},
                   {"quote": dict(f["quote"], fresh=False)}, {"quote_known_at": f["start_at"]},
                   {"captured_at": f["start_at"]}, {"quote": dict(f["quote"], player_id="other")}):
        assert not read(dict(f, **change), rec), change
    for change in ({"provider_player_id": "other"}, {"provider_event_id": "other"},
                   {"settled_at": (NOW - timedelta(hours=25)).isoformat()},
                   {"settled_at": (NOW + timedelta(seconds=1)).isoformat()}):
        assert not read(f, dict(rec, **change)), change


def test_unreadable_archive_does_not_update_fit_or_seen(monkeypatch, tmp_path):
    root = tmp_path / "new_sports"
    root.mkdir()
    for name in (fc.DB_NAME, settle.DB_NAME):
        (root / name).touch()
    f, rec = _pair()
    def connect(path):
        c = sqlite3.connect(":memory:")
        c.execute("CREATE TABLE forecasts(id,payload,sport,status,forecast_at)")
        c.execute("INSERT INTO forecasts VALUES(?,?,?,?,?)", ("f", json.dumps(f), "cbb", "ok", f["forecast_at"]))
        c.execute("CREATE TABLE receipts(id,offer_key,seq,payload,settled_at)")
        c.execute("INSERT INTO receipts VALUES(?,?,?,?,?)", ("r", settle.offer_key(rec), 1, json.dumps(rec), rec["settled_at"]))
        c.commit()
        return c
    def broken(*args):
        raise receipt_archive.ArchiveCorrupt("unavailable segment")
    monkeypatch.setattr(job, "_ro", connect)
    monkeypatch.setattr(job, "_segment_rows", broken)
    monkeypatch.setattr(job, "_paths", lambda: (tmp_path, {}))
    monkeypatch.setattr(job, "sports_list", lambda: ["cbb"])
    d = tmp_path / "tune"
    monkeypatch.setenv("AUTO_TUNE_DIR", str(d))
    monkeypatch.setenv("AUTO_TUNE", "1")
    monkeypatch.setenv("AUTO_TUNE_CBB", "1")
    result = job.run(now=NOW, force=True, log=None)
    assert "error" in result["sports"]["cbb"]
    assert not (d / "current.json").exists() and not at._seen_path(d, "cbb").exists()


def test_future_results_never_enter_the_fit_and_late_receipts_remain_distinct(tmp_path):
    row = dict(key="points|full_game", side="over", p=.60, y=1, t=(NOW-timedelta(days=2)).isoformat(),
               known=(NOW-timedelta(hours=1)).isoformat(), ev="cbb:e", rid="receipt1")
    assert not at.window([dict(row, known=(NOW+timedelta(minutes=45)).isoformat())], at.game_day(NOW), now=NOW)
    at.daily("cbb", [row], d=tmp_path, now=NOW)
    # New receipts, same game, market, forecast timestamp, probability and outcome. One cluster, two new players.
    second = at.daily("cbb", [row, dict(row, rid="receipt2"), dict(row, rid="receipt3")], d=tmp_path,
                      now=NOW+timedelta(days=1))
    assert second["judge"]["n"] == 2 and second["judge"]["clusters"] == 1


def test_old_seen_ledger_upgrades_without_rejudging_old_rows(tmp_path):
    row = dict(key="points|full_game", side="over", p=.60, y=1, t=(NOW-timedelta(days=2)).isoformat(),
               known=(NOW-timedelta(hours=1)).isoformat(), ev="cbb:e", rid="receipt1")
    old = at._iso(NOW - timedelta(minutes=30))
    at._atomic(at._seen_path(tmp_path, "cbb"), {"h": {at._rid(row, legacy=True): old}})
    at.daily("cbb", [row], d=tmp_path, now=NOW)
    ledger = at._read_json(at._seen_path(tmp_path, "cbb"))
    assert ledger["receipt_ids"] and ledger["h"] == {at._rid(row): old}
    assert at._rid(row) != at._rid(dict(row, y=0))


@pytest.mark.parametrize("missing", ["learning", "inputs", "store", "soccer", "tennis", "forecast", "settlement"])
def test_missing_source_is_not_evidence_of_an_empty_window(tmp_path, monkeypatch, missing):
    from sports import expansion_board
    counts = {}
    if missing in ("learning", "inputs", "store"):
        def source(name):
            if name == missing:
                return None
            c = sqlite3.connect(":memory:")
            c.execute("CREATE TABLE scorecard(forecast_id, league, stat, event_id, platform, line, "
                      "p_over, p_under, status, value, forecast_at, settled_at, superseded, model_version)")
            return c
        monkeypatch.setattr(job, "_ro", source)
        rows = job.sm1_rows("learning", "inputs", "nba", NOW, store="store", counts=counts)
    elif missing in ("soccer", "tennis"):
        monkeypatch.setattr(expansion_board, "root", lambda sport: tmp_path)
        rows = job.expansion_rows(missing, NOW, counts=counts)
    else:
        (tmp_path / (fc.DB_NAME if missing == "settlement" else settle.DB_NAME)).touch()
        rows = job.new_sport_rows(tmp_path, "cbb", NOW, counts=counts)
    assert rows == [] and counts.get("source_unavailable")


def test_job_marks_complete_empty_reads_only_when_store_available(tmp_path, monkeypatch):
    monkeypatch.setattr(job, "_paths", lambda: (tmp_path, {}))
    monkeypatch.setattr(job, "sports_list", lambda: ["cbb", "nhl"])
    monkeypatch.setenv("AUTO_TUNE_DIR", str(tmp_path / "tune"))
    monkeypatch.setenv("AUTO_TUNE", "1")
    for sport in ("CBB", "NHL"):
        monkeypatch.setenv("AUTO_TUNE_" + sport, "1")
    seen = {}
    def read(root, sport, now, counts):
        counts["archive_mismatch"] = 0
        if sport == "nhl":
            counts["source_unavailable"] = 1
        return []
    def record(sport, rows, **kw):
        seen[sport] = kw.get("read_complete")
        return {"event": "skip"}
    monkeypatch.setattr(job, "new_sport_rows", read)
    monkeypatch.setattr(at, "daily", record)
    job.run(now=NOW, force=True, log=None)
    assert seen == {"cbb": True, "nhl": False}


def test_empty_read_cannot_erase_a_live_versions_seen_ledger(tmp_path):
    row = dict(key="points|full_game", side="over", p=.60, y=1, t=(NOW - timedelta(days=2)).isoformat(),
               known=(NOW - timedelta(hours=1)).isoformat(), ev="cbb:e", rid="receipt1")
    at.daily("cbb", [row], d=tmp_path, now=NOW)
    saved = at._seen_path(tmp_path, "cbb").read_bytes()
    result = at.daily("cbb", [], d=tmp_path, now=NOW + timedelta(days=1))
    assert result["event"] == "skip" and at._seen_path(tmp_path, "cbb").read_bytes() == saved
