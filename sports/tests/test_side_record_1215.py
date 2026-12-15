"""One chosen side, corrections and a durable, bounded operations read."""

from __future__ import annotations

from copy import deepcopy
from datetime import timedelta
import hashlib
import json
import pytest

from sports.new_sports import side_record as sr, forecast, settle, shadow, receipt_archive, store
from sports.tests.test_early_finals_1214 import prepare, ENABLED, asof, START, iso


@pytest.fixture()
def case(tmp_path):
    t = tmp_path / "input"
    t.mkdir()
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
            return iso(sr.protocol._t(a) + off)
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
        row.update(settled_at=(sr.protocol._t(f["start_at"]) + timedelta(hours=5)).isoformat())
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
        v["settled_at"] = (sr.protocol._t(f["start_at"]) + timedelta(hours=4)).isoformat()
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
