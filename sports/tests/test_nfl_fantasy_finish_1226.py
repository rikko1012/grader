"""Budgeted breakdowns cannot substitute for a missing or conflicting series."""
import json
from types import SimpleNamespace
import pytest
from history_point import fantasy
from sports import listed, listed_research as lr
from sports.tests.test_listing_continuity_1213 import base, NOW
from sports.tests.test_fantasy_listed_1226 import line


def publish(root, monkeypatch, *, late=False, mismatch=False, enabled=True):
    clock = [0.]
    times = SimpleNamespace(monotonic=lambda: clock[0])
    monkeypatch.setattr(lr, "time", times)
    monkeypatch.setattr(fantasy, "time", times)
    monkeypatch.setenv("SPORTS_NFL_FANTASY_PROOF", "1" if enabled else "0")
    row = line()
    key = lr.binding("nfl", row)
    stamp = int(NOW) - 86400
    series = {key: ["42", [[listed.iso(stamp)[:10], "BUF", 1]], None]}
    source = dict(v=1, league="nfl", book="underdog", at=NOW, rows=[row])
    listed.write(root, "nfl", "underdog", source)

    def compute(db, lg, rows, at, deadline, **kw):
        assert clock[0] < deadline
        raw = [10 if fact == "rec_yds" else 0 for fact, _, _ in fantasy.UD_OFFENSE]
        if mismatch:
            raw[0] = 300
        kw["fantasy_parts"]["42", row[10], row[8]] = [["81", stamp, stamp + 600, *raw]]
        clock[0] = deadline if late else deadline - .1
        return series

    def pair(db, rows, projected, at, deadline, *args):
        clock[0] = deadline  # use the remaining optional time only
        return None

    monkeypatch.setattr(lr, "compute", compute)
    monkeypatch.setattr(lr.paired_games, "extension", pair)
    assert lr.run(root, NOW)["nfl"] == 1
    result = json.loads((root / "listed-nfl-stats.json").read_bytes())
    assert result["series"] == series and result["at"] == NOW
    return result, key


@pytest.mark.parametrize("enabled,mismatch,expected", [(True, False, True),(True, True, False),(False, False, False)])
def test_only_reconciled_parts_survive_near_deadline(base, monkeypatch, enabled, mismatch, expected):
    root, _ = base
    data, key = publish(root, monkeypatch, enabled=enabled, mismatch=mismatch)
    assert (key in data.get("fantasy_parts", {})) is expected
    assert data["token"]


def test_incomplete_breakdown_is_not_a_ten_minute_cache_hit(base, monkeypatch):
    root, _ = base
    data, key = publish(root, monkeypatch, late=True)
    assert "fantasy_parts" not in data and not data["token"]
    note = json.loads((root/"period-research.json").read_bytes())["leagues"]["nfl"]
    assert note["fantasy_deadline"] == 1
    # The next ordinary pass, on the identical line, can supply proof.
    fresh, again = publish(root, monkeypatch)
    assert again == key and key in fresh["fantasy_parts"] and fresh["token"]
