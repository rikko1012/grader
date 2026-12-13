"""Busy boards must make progress without changing the as-of cutoff or replaying receipts."""

from contextlib import closing
from types import SimpleNamespace
import json
from sports import expansion_learning as learn
from sports.expansion_history import atomic_json
from sports.tests.test_expansion_learning import NOW, setup  # noqa: F401


def budget(monkeypatch, n):
    ticks = iter(range(1, n + 2))
    monkeypatch.setattr(learn, "time", SimpleNamespace(monotonic=lambda: next(ticks, n + 1)))
    return n + 0.5


def test_short_runs_advance_past_ineligible_prefix_across_processes(setup, monkeypatch):  # noqa: F811
    root, _, _, offer = setup
    rows = [dict(offer, offer_id="a", stat="unseen"), dict(offer, offer_id="b"), dict(offer, offer_id="c")]
    atomic_json(root / "board.json", {"offers": rows})

    def run(n):
        with closing(learn.connect("tennis")) as con:
            return learn.capture(con, "tennis", NOW, budget(monkeypatch, n))

    assert run(1)["insufficient_history"] == 1
    assert run(0)["partial"]
    assert run(1)["saved"] == 1
    # Reorder and remove the anchor, and insert an earlier item while the job is down.
    atomic_json(root / "board.json", {"offers": [rows[2], dict(offer, offer_id="0"), rows[0]]})
    assert run(1)["saved"] == 1
    assert run(1)["saved"] == 1
    with closing(learn.connect("tennis")) as con:
        receipts = [json.loads(r[0]) for r in con.execute("SELECT payload FROM predictions ORDER BY rowid")]
        assert [r["offer"]["offer_id"] for r in receipts] == ["b", "c", "0"]
        assert all(r["release_allowed"] is False and r["made_at"] == NOW for r in receipts)
    assert run(10)["saved"] == 0


def test_resume_reads_current_offer_and_never_backdates(setup, monkeypatch):  # noqa: F811
    root, _, _, offer = setup
    rows = [dict(offer, offer_id=str(i)) for i in range(4)]
    atomic_json(root / "board.json", {"offers": rows})
    with closing(learn.connect("tennis")) as con:
        assert learn.capture(con, "tennis", NOW, budget(monkeypatch, 1))["saved"] == 1
        rows[1].update(observed_at="2026-11-17T21:00:01Z")
        rows[2].update(observed_at="2026-11-17T20:51:00Z")
        rows[3].update(revision="changed", line=9.5)
        atomic_json(root / "board.json", {"offers": rows})
        tick = learn.capture(con, "tennis", NOW, budget(monkeypatch, 3))
        assert tick["expired"] == 2 and tick["saved"] == 1
        assert tick["resumed"] and tick["visited"] == 3
        assert con.execute("SELECT COUNT(*) FROM predictions").fetchone()[0] == 2
        latest = json.loads(
            con.execute("SELECT payload FROM predictions ORDER BY rowid DESC LIMIT 1").fetchone()[0]
        )
        assert latest["offer"]["revision"] == "changed" and latest["offer"]["line"] == 9.5
