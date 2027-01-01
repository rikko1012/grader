"""Price-only soccer refreshes preserve verified history within its original clocks."""
from copy import deepcopy
from datetime import datetime, timezone
import json

import pytest
import workspace_expansion as web
from offer_contracts import expansion_context
from tests.test_board_coverage_1212 import _Srv, _offer


@pytest.fixture(autouse=True)
def _without_kept_rows(monkeypatch):
    """The price-only board itself: what is left once keep-0101 (test_expansion_keep_0101.py) is over or off."""
    monkeypatch.setenv("SCOUT_EXP_KEEP_0101", "0")


NOW = datetime(2026, 12, 28, 20, tzinfo=timezone.utc).timestamp()


def at(seconds=0):
    return datetime.fromtimestamp(NOW + seconds, timezone.utc).isoformat()


@pytest.fixture
def recovery(monkeypatch):
    for name in ("_LINKED", "_SNAP", "_TAG", "_WATCH"):
        monkeypatch.setattr(web, name, {})
    monkeypatch.setenv("SCOUT_SOCCER_ENABLED", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    monkeypatch.setenv("EXPANSION_VIEW_ONLY", "1")
    clock = [NOW]
    monkeypatch.setattr(web.time, "time", lambda: clock[0])
    offer = _offer("soccer", "337", start=at(1200), observed_at=at(-10), role="Forward",
                   player_id="soccer:prizepicks:11", event_id="soccer:prizepicks:22")
    ident = dict(player_id="soccer:player:espn:33", event_id="soccer:espn:eng.1:44", competition="eng.1")
    games = [dict(date=at(-86400*i), known_at=at(-86400*i+7200), source="espn",
                  event_id=f"soccer:espn:eng.1:{100+i}", value=i % 5) for i in range(1, 16)]
    facts = dict(identity=ident, games=games, fixture_binding=expansion_context.binding(offer),
                 scope="regulation", checked_at=at(-60), stats_complete=True,
                 event=dict(event_id=ident["event_id"], start=at(900), status="scheduled"))
    doc = dict(sport="soccer", offers=[offer], research_at=at(-30), research={web._key(offer): facts},
               sources={"prizepicks": dict(ok=True, checked_at=at(-10))})

    def run(seconds=0, retry=False, srv=None):
        clock[0] = NOW + seconds
        if seconds:
            offer["observed_at"] = doc["sources"]["prizepicks"]["checked_at"] = at(seconds)

        def read(srv, path, query, **kw):
            if retry and "research" in query:
                raise web.Down("TimeoutError")
            return deepcopy(doc), None

        monkeypatch.setattr(web.remote, "call", read)
        snap = web.snapshot(srv or _Srv(), "soccer")
        assert snap
        body = json.loads(snap["body"])
        if retry:
            assert body["coverage"]["quote_only"] and not snap["index"] and not snap["props"]
            for r in body["records"]:
                assert r["view_only"] and r["inventory_only"] and not r["slip_ok"]
                assert r["event"]["id"] == offer["event_id"] and r["player"]["id"] == offer["player_id"]
                assert not any(r["scout"][k] is not None for k in ("grade", "side", "projection", "p_side", "units"))
        return snap, body["records"]

    return run, doc, offer, facts


@pytest.mark.parametrize("still_down", (False, True))
def test_cold_fallback_rechecks_once_on_demand_after_the_service_hold(recovery, monkeypatch, still_down):
    run, _, _, _ = recovery
    hold = {"until": NOW + 5}
    monkeypatch.setattr(web.remote, "_hold", lambda *a: hold)

    class Shared:
        results = {}
        builds = []

        def shared(self, key, fn, ttl, stale=None):
            now = web.time.time()
            if key not in self.results or now - self.results[key][0] >= ttl:
                self.builds.append((key, ttl, stale))
                self.results[key] = now, fn()
            return self.results[key][1]

    srv = Shared()
    run(0, True, srv)
    assert not run(4, True, srv)[1][0]["history"]["l10"] and len(srv.builds) == 1
    snap, (row,) = run(5, still_down, srv)
    assert bool(row["history"]["l10"]) == bool(snap["index"]) == (not still_down)
    key = srv.builds[0][0]
    assert srv.builds == [(key, 20, None), (key, web.remote.BREAK_S, 0)]
    run(12, still_down, srv)
    assert len(srv.builds) == 2
    assert run(25, False, srv)[1][0]["history"]["l10"]
    assert srv.builds[-1] == (key, 20, None)


def test_only_matching_log_survives_multiple_retries_without_renewing(recovery):
    run, _, _, _ = recovery
    first, (row,) = run()
    key, = first["index"]
    for t in (5, 50, 289):
        snap, (pending,) = run(t, True)
        assert pending["history"] == dict(row["history"], prior_only=True) and pending["offer"]["seen_at"] == at(t)
        assert snap["price_due"] == pending["inventory_until"] == NOW + 290
        code, card = web.line_doc(None, "soccer", *key, snap)
        assert code == 200 and not card["forecast"] and not card["books"]
        assert card["history"]["tally"] == row["history"]["l10"]
        assert len(card["history"]["series"]) == 15 and card["history"]["scope"] == "regulation"
    _, (expired,) = run(290, True)
    assert not expired["history"]["l10"] and web.line_doc(None, "soccer", *key, snap)[0] == 404
    assert key in run(291)[0]["index"]


@pytest.mark.parametrize("book", ["prizepicks", "underdog"])
@pytest.mark.parametrize("single", [True, False])
def test_displayed_log_cannot_change_chance_grade_or_allocation(recovery, monkeypatch, book, single):
    import grade_every as grades

    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY_WAIT", "1")
    run, doc, o, f = recovery
    o.update(platform=book, player_id=f"soccer:{book}:11", event_id=f"soccer:{book}:22",
             variant="standard" if book == "prizepicks" else "balanced")
    if book == "underdog":
        o["sides"] = dict(over=dict(multiplier=.8), under=dict(multiplier=1.2))
        doc["sources"][book] = doc["sources"]["prizepicks"]
    if single:
        del o["sides"]["under"]
    f["fixture_binding"] = expansion_context.binding(o)
    doc["research"] = {web._key(o): f}
    _, (regular,) = run()
    snap, (pending,) = run(1, True)
    assert grades._form(regular) and not grades._form(pending)
    assert pending["history"]["l10"]["n"] == 10 and pending["history"]["prior_only"]
    empty = web._waiting(o)["rec"]
    empty.update(inventory_only=True, inventory_until=pending["inventory_until"])
    assert grades._share(pending, "over") == grades._share(empty, "over")
    key, = snap["pending_cards"]
    code, card = web.line_doc(None, "soccer", *key, snap)
    assert code == 200 and card["history"]["series"]

    def delivered(item):
        grades.reset()
        body = json.dumps(dict(json.loads(snap["body"]), records=[item]), separators=(",", ":")).encode()
        cold = grades.member_row("soccer", item)
        board = json.loads(grades.board_body("soccer", body, wait=True))
        return cold, grades.view(item), board["records"][0], grades.member_row("soccer", item)

    for shown, before in zip(delivered(card["record"]), delivered(empty)):
        assert not shown["slip_ok"] and not shown["scout"].get("units")
        for field in ("projection", "grade", "p_side", "p_over", "p_under", "side", "units"):
            assert shown["scout"].get(field) == before["scout"].get(field)
    grades.reset()


@pytest.mark.parametrize("reissued", (False, True))
def test_earlier_verified_lock_survives_price_changes_and_repeat_reads(recovery, reissued):
    run, _, o, f = recovery
    f["event"]["start"] = at(20)
    run()
    o.update(revision="repriced", line=1.5)
    if reissued:
        o["offer_id"] = "new"
    snap, (r,) = run(19, True)
    assert r["event"]["lock_utc"] == at(20) and snap["price_due"] == NOW + 20
    assert not r["history"]["l10"]
    assert not run(20, True)[1] and not run(21, True)[1]


def test_history_recheck_and_withdrawal_are_hard_stops(recovery):
    run, doc, o, f = recovery
    f["checked_at"] = at(-598)
    run()
    snap, (r,) = run(1, True)
    assert r["history"]["l10"] and snap["price_due"] == NOW + 2
    assert not run(2, True)[1][0]["history"]["l10"]
    run(3)
    doc["offers"] = []
    assert not run(4, True)[1]
    doc["offers"] = [o]
    assert not run(5, True)[1][0]["history"]["l10"]


@pytest.mark.parametrize("change", ["player_id", "player", "team", "opponent", "start", "line",
                                     "revision", "stat", "scope", "event_id", "role", "platform",
                                     "source", "missing_binding", "failed", "future", "synthetic", "other_event"])
def test_unproven_or_changed_rows_remain_price_only(recovery, change):
    run, doc, o, f = recovery
    if change == "missing_binding":
        f.pop("fixture_binding")
    elif change == "failed":
        f["stats_complete"] = False
    elif change == "future":
        f["games"][0]["known_at"] = at(10)
    elif change == "synthetic":
        f["games"][0]["zero_filled"] = True
    elif change == "other_event":
        f["games"][0]["event_id"] = "soccer:espn:esp.1:447"
    run()
    if change == "source":
        doc["sources"]["prizepicks"].update(ok=False, carried=True)
    elif change in o:
        o[change] = {"start": at(1199), "line": 3.5, "scope": "first_half",
                     "stat": "goals", "platform": "underdog"}.get(change, o[change]+"1" if isinstance(o[change], str) else "")
    snap, (r,) = run(1, True)
    assert not r["history"]["l10"]
    key, = snap["pending_cards"]
    assert not web.line_doc(None, "soccer", *key, snap)[1]["history"]["series"]
