"""Sealed experiments can learn on receipt arrival without bypassing proof checks."""

from contextlib import closing
import json
import pytest

from forecast_feedback import opportunity as op, single_offer, published_offer as pub
from sports.model import fwd
from sports.new_sports import capture_health, store, workload_recovery as wr
from sports.tests.test_forecast_price_refresh_1214 import T, source, captured, save_result


def stage(root, side, *, published=False):
    single = side != "two"
    f, rows = source(side=side if single else "over")
    if not single:
        f["quote"]["sides"]["under"] = {"multiplier": 1}
    store.append(root / "cbb" / "history.db", rows)
    first = captured(root, f, 0, 1.1)
    assert wr.recover(root, budget=5, clock=lambda: T + 45, single=single)["capture"]["forecast"] == 1
    later = captured(root, f, 90, 0.91)
    folder = root / single_offer.STORE if single else root
    with closing(wr.settle._connect(root / wr.settle.DB_NAME)):
        pass
    # An immediately preceding poll cannot see an outcome. The ordinary
    # fallback would have to wait 30 minutes before checking this key again.
    assert wr.recover(root, budget=5, clock=lambda: T + 3800, single=single)["results"]["checked"] == 1
    assert not op.due(folder, "cbb", clock=lambda: T + 4000)
    if published:
        target = root / pub.STORES["published_side" if single else "published"]
        target.mkdir()
        # Emulate the published journal's reference to that identical sealed offer.
        import sqlite3

        with closing(op.reader(folder)) as src, closing(sqlite3.connect(target / op.FILE)) as dest:
            src.backup(dest)
        folder = target
    assert later["inputs_hash"] != first["inputs_hash"]
    return folder, later, side if single else "over"


def scores(folder):
    with closing(op.reader(folder)) as db:
        return db.execute("SELECT actual FROM results ORDER BY id").fetchall()


@pytest.mark.parametrize("side,published", [("over", False), ("under", False), ("two", True), ("under", True)])
def test_final_after_recent_poll_is_scored_now(tmp_path, side, published):
    folder, f, offered = stage(tmp_path, side, published=published)
    save_result(tmp_path, f, offered, 16, 3900)
    hint = wr.arrival(f, offered, "inserted")
    assert hint
    stat = wr.link_arrivals(tmp_path, [hint, hint], clock=lambda: T + 4000, budget=1.0)
    assert stat.get("settled") == 1 + int(published and side != "two")
    assert scores(folder) == [(16,)]
    assert not wr.link_arrivals(tmp_path, [hint], clock=lambda: T + 4050, budget=1.0).get("settled")
    save_result(tmp_path, f, offered, 0, 4100)
    assert (
        wr.link_arrivals(tmp_path, [wr.arrival(f, offered, "correction")], clock=lambda: T + 4200, budget=1.0)[
            "corrected"
        ]
        >= 1
    )
    assert scores(folder) == [(16,), (0,)]


@pytest.mark.parametrize(
    "reason", ["other_revision", "different_points", "changed_clock", "unknown_inputs", "other_player"]
)
def test_hint_is_never_proof(tmp_path, reason):
    folder, f, side = stage(tmp_path, "under")
    hint = wr.arrival(f, side, "inserted")
    assert not wr.link_arrivals(tmp_path, [hint], clock=lambda: T + 4000).get("settled")
    save_result(tmp_path, f, side, 13, 3900, mismatch=reason)
    assert not wr.link_arrivals(tmp_path, [hint], clock=lambda: T + 4000).get("settled")
    assert not scores(folder)


def test_isolation_and_budget(tmp_path, monkeypatch):
    folder, f, side = stage(tmp_path, "under")
    save_result(tmp_path, f, side, 13, 3900)
    assert not wr.arrival(f, "over", "inserted")
    assert not wr.arrival(f, side, "kept")
    assert not wr.arrival(f, side, "unchanged")
    assert not wr.arrival(dict(f, shadow=dict(f["shadow"], clock="supplied")), side, "correction")
    h = wr.arrival(f, side, "correction")
    for hint in [("cbb", "0" * 64, True), ("cfb", h[1], True), ("cbb", h[1], False)]:
        wr.link_arrivals(tmp_path, [hint], clock=lambda: T + 4000)
    assert not scores(folder)
    assert not wr.link_arrivals(tmp_path, [h], budget=0.0, clock=lambda: T + 4000)
    monkeypatch.setenv("SCOUT_OPPORTUNITY_CBB", "0")
    wr.link_arrivals(tmp_path, [h], clock=lambda: T + 4000)
    assert not scores(folder)


def test_published_off_does_not_link(tmp_path, monkeypatch):
    folder, f, side = stage(tmp_path, "two", published=True)
    save_result(tmp_path, f, side, 0, 3900)
    assert not wr.arrival(f, "under", "inserted")
    monkeypatch.setenv("SCOUT_PUBLISHED_TRIALS", "0")
    wr.link_arrivals(tmp_path, [wr.arrival(f, side, "inserted")], clock=lambda: T + 4000)
    assert not scores(folder)


def test_safe_summary(tmp_path):
    data = dict(
        screen=10,
        written=3,
        unavailable=-1,
        one_independent_price=4,
        outside_population=1,
        wrong="private",
        error="private",
        changed_quote=1.2,
    )
    assert fwd._workload_counts({"market_recheck": data})["market_recheck"] == dict(
        screen=10, written=3, one_independent_price=4, outside_population=1, errors=1
    )
    report = {
        "now": "2026-12-15T02:01Z",
        "status": "ok",
        "linked_results": {"checked": 54, "settled": 52, "corrected": 1, "untrusted": "private", "raw": 1},
    }
    (tmp_path / "shadow-runs.jsonl").write_text(json.dumps(report) + "\n")
    assert capture_health.shadow_status(tmp_path)["linked_results"] == dict(checked=54, settled=52, corrected=1)
