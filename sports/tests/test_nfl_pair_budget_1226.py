"""An NFL optional pair batch can finish only inside the same hard league budget."""
from types import SimpleNamespace

import pytest

from sports import listed_research, paired_games
from sports.tests.test_nfl_pair_history_1226 import NOW, feed, render


@pytest.mark.parametrize("enable,remaining,elapsed,expect", [
    ("1", 1, .24, True),
    ("0", 1, .24, False),
    ("1", .25, .21, False),  # still reserve 50ms at the league deadline
    ("1", .08, 0, False),
    ("1", 1, .46, False),
])
def test_nfl_bounded_pair_tail(monkeypatch, feed, enable, remaining, elapsed, expect):
    db, rows, series = feed
    monkeypatch.setenv("SPORTS_NFL_PAIR_BUDGET_1226", enable)
    clock = [0.]
    original = paired_games._read

    def read(*args):
        clock[0] = elapsed
        return original(*args)

    monkeypatch.setattr(paired_games, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(paired_games, "_read", read)
    ext = paired_games.extension(db, rows, series, NOW, remaining, listed_research.team, "nfl")
    assert bool(ext) is expect
    if ext:
        import json
        proof = dict(v=1, league="nfl", at=NOW, series=series, **json.loads(b'{"ok":1' + ext))
        assert len(render(rows, proof)) == 2
        assert not render(rows, proof, at=NOW + 2400)
        assert not render(rows, proof, event={"id_kind": "provider"})
        clock[0] = 0.
        monkeypatch.setenv("SPORTS_NFL_PAIR_BUDGET_1226", "0")
        monkeypatch.setattr(paired_games, "_read", original)
        assert paired_games.extension(db, rows, series, NOW, remaining, listed_research.team, "nfl") == ext
