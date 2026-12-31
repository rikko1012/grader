"""A complete slow modern read must not starve the independent pre-cutover receipt."""
from types import SimpleNamespace

import pytest

import cs2_peer_legacy as legacy
import research_cs2 as R
import research_focus as focus
from tests.test_cs2_peer_legacy_1231 import case  # noqa: F401
from tests.test_matchup_board_pair_1231 import GAME, PICK


@pytest.mark.parametrize("opened,primary,mode,allowance", [
    (0., .05, "warm", .32),
    (.02, .71, "nearly_spent", .32),
    (.04, 1.45, "slow", .32),
    (.25, 1.99, "absolute_cap", .11),
    (.25, 2.11, "exhausted", None),
    (.251, .75, "late_anchor", .05),
    (.02, .75, "disabled", .05),
    (.02, .75, "large", .05),
    (.02, .75, "unverified", .05),
    (.02, 1.45, "interrupted", .32),
])
def test_complete_primary_reserves_one_short_legacy_read(case, monkeypatch, opened, primary, mode, allowance):
    case.save()
    monkeypatch.setenv("SCOUT_CS2_PEER_IO_1231", "0" if mode == "disabled" else "1")
    count = 11 if mode == "large" else 2
    case.data["series"][:0] = [dict(GAME, id=123+i, player_id=32+i) for i in range(count)]
    tick, calls = [100. + opened], []
    original, fetch = legacy.restore, legacy.fetch

    def now():
        return tick[0]

    def picks(ids, **kw):
        assert len(ids) == count
        tick[0] += primary
        return [dict(PICK, opponent="Inner Circle", on_board=1, test=1 if mode == "unverified" else 2)]

    def read(path, want, deadline, clock):
        calls.append(deadline - clock())
        yield from fetch(path, want, deadline, clock)
        if mode == "interrupted":
            raise TimeoutError

    monkeypatch.setattr(focus, "time", SimpleNamespace(monotonic=now))
    monkeypatch.setattr(focus, "_picks", picks)
    monkeypatch.setattr(legacy, "restore", lambda *args: original(*args, clock=now))
    monkeypatch.setattr(legacy, "fetch", read)
    monkeypatch.setattr(R, "prices", lambda: {})
    monkeypatch.setattr(R, "opponent_rows", lambda name: case.data)
    doc = focus._peer_doc(None, None, case.x, started=100.)
    assert calls == ([] if allowance is None else [pytest.approx(allowance)])
    pending = mode in ("exhausted", "interrupted")
    assert bool(doc.get("archive_pending")) is pending
    lines = {r["id"]: r["line"] for r in doc["rows"]}
    assert len(lines) == count + 1
    assert lines[123] == (None if mode == "unverified" else 12.5)
    assert lines[2400283] == (None if pending else 16.5)
