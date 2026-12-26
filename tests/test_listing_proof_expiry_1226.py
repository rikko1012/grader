"""Historical bindings keep their deadline across direct, ready and carried answers."""
import json
from types import SimpleNamespace

import board_handoff as handoff
import workspace_listings as lists
import workspace_ready as ready
from history_point import offer_stats

NOW = 1809000000


def fixture(age):
    row = ["offer", NOW + 3600, "game", "a", "One Player", "SEA", "DAL", "WR",
           offer_stats.UD_POINTS, "Fantasy Points", "full_game", 8.5, 1, 1, 0]
    games = [["2026-12-0" + str(n), "DAL", 7.9] for n in (9, 8, 7)]
    series = {offer_stats.binding("nfl", row): ["123", games, None]}
    return dict(books=[dict(v=1, book="underdog", league="nfl", at=NOW, rows=[row])],
                research=dict(v=1, league="nfl", at=NOW-age, series=series))


def test_existing_view_and_304_expire_only_the_proof(monkeypatch):
    clock = [NOW]
    monkeypatch.setattr(lists.time, "time", lambda: clock[0])
    monkeypatch.setenv("SCOUT_LISTED_SKIP", "1")
    monkeypatch.setenv("SCOUT_PERIOD_LISTINGS", "1")
    monkeypatch.setattr(lists, "LIVE", {})
    monkeypatch.setattr(lists, "_SOURCES", {})
    src = fixture(2398)
    monkeypatch.setattr(lists.core, "call", lambda *a, **kw: (src, "same"))
    cache = {}

    def shared(key, make, ttl):
        return cache[key] if key in cache else cache.setdefault(key, make())

    srv = SimpleNamespace(shared=shared)
    snap = dict(gen=1, index={})
    v = lists.view(srv, "nfl", snap)
    leg, = v["cards"]
    before = json.loads(lists.line(v, *leg)[1])
    assert len(before["history"]["series"]) == 3
    again = lists._again(v, 1, "same", NOW+1)
    assert again["stop"] == v["stop"] == NOW+2
    clock[0] = NOW+2
    assert lists.line(v, *leg) is None and lists.line(again, *leg) is None
    assert lists._again(v, 1, "same", clock[0]) is None
    current = lists.view(srv, "nfl", snap)
    after = json.loads(lists.line(current, *leg)[1])
    assert not after["history"]["series"]
    assert before["record"]["offer"] == after["record"]["offer"]
    assert current["stop"] == clock[0] + lists.FRESH


def test_price_grace_cannot_extend_research_or_restart_it(monkeypatch):
    monkeypatch.setenv("SCOUT_BOARD_GRACE", "1")
    e = dict(at=NOW, snap_at=NOW, until=NOW, lock=None, same_at=NOW+2, proof_until=NOW+2)
    assert ready._late_ok(e, "price or list ended", NOW+1)
    assert handoff._why_not("nfl", e, NOW+1) is None
    assert not ready._late_ok(e, "price or list ended", NOW+2)
    assert handoff._why_not("nfl", e, NOW+2) == "research expired"
    e.pop("proof_until")
    assert ready._late_ok(e, "price or list ended", NOW+2)
    assert handoff._why_not("nfl", e, NOW+2) is None

def test_kept_answers_carry_the_original_deadline(monkeypatch, tmp_path):
    import board_first
    import league_ready
    import member_coverage
    import supplemental_quotes as sq

    monkeypatch.setattr(lists.time, "time", lambda: NOW)
    monkeypatch.setattr(ready, "_READY", {})
    monkeypatch.setattr(league_ready, "_READY", {})
    monkeypatch.setattr(sq, "CACHE", {})
    monkeypatch.setattr(member_coverage, "bind", lambda *a: None)
    monkeypatch.setattr(board_first, "note", lambda *a: None)
    monkeypatch.setattr(handoff, "_NOTED", {})
    monkeypatch.setattr(handoff, "on", lambda: True)
    monkeypatch.setattr(handoff, "drop", lambda *a: None)
    monkeypatch.setattr(handoff, "state_of", lambda *a: "unchanged")
    monkeypatch.setattr(handoff, "code", lambda: "test")
    monkeypatch.setattr(handoff, "STATS", dict(handoff.STATS))
    monkeypatch.setattr(ready, "STATS", dict(ready.STATS))
    v = lists.build("nfl", None, fixture(2398), NOW)
    srv = SimpleNamespace(compress_br=lambda *a: ("tag", b"bytes"))
    snap = dict(at=NOW, gen=1)
    e = ready.keep(srv, "nfl", v["body"], snap, v, (None, None, None))
    saved, = handoff.save(srv, tmp_path, NOW)
    assert e["until"] == e["proof_until"] == saved["proof_until"] == NOW+2
    assert handoff._why_not("nfl", saved, NOW+2) == "research expired"
