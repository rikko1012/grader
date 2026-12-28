"""The outer response and first page must respect the price used by the inner grader."""
from types import SimpleNamespace

import pytest

import board_first
import board_handoff
import league_ready
import member_coverage
import supplemental_quotes
import workspace_ready
from tests.test_exchange_one_way_1228 import NOW, body, g, inspect, on, single


@pytest.mark.parametrize("sport", ["nba", "nfl", "nhl"])
@pytest.mark.parametrize("earlier", [True, False])
def test_proof_ends_even_if_the_board_is_in_grace(monkeypatch, sport, earlier):
    monkeypatch.setenv("SCOUT_BOARD_GRACE", "1")
    monkeypatch.setattr(workspace_ready, "_READY", {})
    monkeypatch.setattr(league_ready, "_READY", {})
    monkeypatch.setattr(supplemental_quotes, "CACHE", {})
    monkeypatch.setattr(board_handoff, "drop", lambda *a: None)
    monkeypatch.setattr(member_coverage, "bind", lambda *a: None)
    pages = []
    monkeypatch.setattr(board_first, "note", lambda *a: pages.append(a[-1]))
    ex = single(1, "polymarket", .97, age=299)
    ex["sport"] = sport
    raw = body(ex, sport=sport)
    out = g.board_body(sport, raw)
    assert g._OUT[sport, None]["funding"]["exchange_until"] == NOW+1
    assert g.failed_until(sport, b"different") == float("inf")
    srv = SimpleNamespace(compress_br=lambda *a: ("tag", b"bytes"), GZIP_MIN=99999)
    cut = NOW + (.5 if earlier else 20)
    snap = dict(at=NOW, built_at=NOW, gen=1, body=raw, history_until=cut)
    src = ((), frozenset(), ())
    if sport == "nhl":
        e = league_ready._keep(srv, sport, out, snap, src)
        deadline = e["hard"]
    else:
        listing = dict(stop=cut, proof_until=cut)
        e = workspace_ready.keep(srv, sport, out, snap, listing, src)
        deadline = e["until"]
    assert deadline == e["proof_until"] == pages[-1] == min(cut, NOW+1)
    assert not workspace_ready._late_ok(e, "price or list ended", deadline)
    assert g.failed_until(sport, out) == NOW+1
    assert g.failed_until(sport, b"tail", out) == NOW+1


def test_untimed_single_exchange_ask_does_not_drive_a_grade():
    ex = single(1, "kalshi", .97)
    ex["offer"].pop("seen_at")
    ex["offer"].pop("revision")
    s = inspect(ex)["o1"]
    assert s["ap"] == "form" and s["units"] == 0
