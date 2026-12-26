"""A busy NBA pairing batch gets spare time only within the old league budget."""
from types import SimpleNamespace

import pytest

from sports import listed_research as lr, paired_games as worker
from sports.tests.test_pair_games_1226 import NOW, PP, card, offers, run, send, slate


@pytest.mark.parametrize("remaining,elapsed,expected,cap", [
    (1., .24, True, 450), (.7, .44, True, 450), (.7, .46, False, 450),
    (.69, .24, False, 200), (.21, .17, False, 160), (.21, .15, True, 160),
    (.08, .01, False, None),
])
def test_spare_time_never_changes_the_receipt_or_adds_another_batch(
    slate, monkeypatch, remaining, elapsed, expected, cap
):
    root, db = slate
    rows = offers()
    send(root, PP, NOW, rows)
    proof = run(root, NOW)["research"]
    series = proof["series"]
    assert card(proof, rows)["common"]
    before = worker.extension(db, rows, series, NOW, worker.time.monotonic()+2, lr.team)
    assert before
    saved = worker._read
    calls = []
    clock = [0.]
    def read(*a):
        calls.append(1)
        clock[0] = elapsed
        return saved(*a)
    monkeypatch.setattr(worker, "_read", read)
    monkeypatch.setattr(worker, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    note = {}
    raw = worker.extension(db, rows, series, NOW, remaining, lr.team, report=note)
    assert len(calls) == int(cap is not None)
    assert note.get("pair_budget_ms") == cap
    assert raw == (before if expected else b"")
    assert note["pair_state"] == ("ready" if expected else "read_deadline" if cap else "reserve")
