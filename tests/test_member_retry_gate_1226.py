"""The first page and warmed paths share the inner grader's retry deadline."""
from types import SimpleNamespace
import pytest
import board_first
import board_handoff
import grade_every as g
import league_ready as lr
import site_watch
import supplemental_quotes as sq
import workspace_ready as wr


@pytest.mark.parametrize("sport", ["nfl", "nba", "cfb", "dota"])
@pytest.mark.parametrize("extra", ["none", "base", "price"])
def test_outer_answer_and_preview_do_not_freeze_a_failed_grade(monkeypatch, sport, extra):
    now = 1_800_000_000.
    clock = SimpleNamespace(time=lambda: now, monotonic=lambda: 100.)
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    for module in (lr, wr, g):
        monkeypatch.setattr(module, "time", clock)
    monkeypatch.setattr(g, "_OUT", {})
    monkeypatch.setattr(sq, "CACHE", {})
    monkeypatch.setattr(lr, "_READY", {})
    monkeypatch.setattr(wr, "_READY", {})
    monkeypatch.setattr(lr, "_trim", lambda: None)
    monkeypatch.setattr(board_handoff, "drop", lambda s: None)
    deadlines = []
    monkeypatch.setattr(board_first, "note", lambda *a: deadlines.append(a[-1]))
    srv = SimpleNamespace(GZIP_MIN=2048, compress_br=lambda *_: ("etag", b"packed"))
    base = b'{"records":[]}'
    body = base if extra == "none" else base[:-1] + b',"comparison_rows":[]}'
    snap = dict(gen=1, at=now, body=base, built_at=now)
    if extra != "none":
        sq.CACHE[sport] = (base, 0, None, now, None, body, now + 300)
    hit = dict(src=(body if extra == "price" else base),
               body=(body if extra == "price" else base), failures=3, retry_at=104.)
    g._OUT[sport, "+" if extra=="price" else None] = hit
    assert g.failed_until(sport, b'{"a":"different board"}') == float("inf")
    src = ((), set(), ())
    e = (wr.keep(srv, sport, body, snap, None, src) if sport in ("nba", "nfl")
         else lr._keep(srv, sport, body, snap, src))
    assert e["until"] == now + 4
    assert deadlines == [now + 4]
    assert g.failed_until("lol", body) == float("inf")


def test_cold_observation_has_bounded_time_and_is_not_repeated(monkeypatch):
    seen = []
    class Observer:
        thread = None

        def read(self, fn, wait):
            seen.append(wait)
            return {"value": fn()} if wait >= 6 else {}
    monkeypatch.setattr(site_watch, "_side", lambda name: Observer())
    monkeypatch.setattr(site_watch.member_coverage, "collect", lambda now: {"read": now})
    monkeypatch.setenv("SCOUT_MEMBER_COVERAGE","1")
    # The cold observer gets the same budget as _startup_coverage.
    assert site_watch._board_totals(30, wait=18.) == {"read": 30}
    assert len(seen) == 1 and 6 <= seen[0] <= 20
    monkeypatch.setenv("SCOUT_MEMBER_COVERAGE","0")
    assert site_watch._board_totals(31) is False
    assert len(seen) == 1
