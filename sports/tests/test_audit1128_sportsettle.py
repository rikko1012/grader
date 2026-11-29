"""audit 2026-11-28 (sportsettle): NBA / NFL settlement and learning-measurement correctness."""
from sports import adapters, settlement, store, worker
from sports.tests import helpers as h

KAT = "nba:player:espn:3134907"


def _fake_espn(monkeypatch, values):
    from sports import espn
    monkeypatch.setattr(espn, "summary_and_raw", lambda lg, eid, refresh=False: ({"completed": True}, None))

    def box(summ, lg, event_id, observed_at, **kw):
        b = adapters.Batch()
        if event_id in values:
            b.add(h.stat(pid=KAT, part="pts", value=values[event_id], eid=event_id, observed_at=observed_at))
        return b
    monkeypatch.setattr(adapters, "espn_box", box)


def _settled(con, oid):
    return [s for _, s in store.settlements(con) if s.offer_id == oid]


# ---------------------------------------------------------------- #1 superseded revision settled under its old event
def test_offer_moved_to_another_game_settles_only_under_its_current_game(monkeypatch):
    """pp:1 rev1 on game A (20.5), rev2 re-linked to game B (22.5). Both final. On main, game A still settled the old
    revision (store.offers(event_id=A) picks MAX(revision) among A's rows only), so the identity's settlement flipped
    between the two games' results."""
    _fake_espn(monkeypatch, {"nba:espn:A": 30.0, "nba:espn:B": 10.0})
    with store.opened() as con:
        store.put(con, h.event(eid="nba:espn:A", start="2026-10-22T23:00:00Z"))
        store.put(con, h.event(eid="nba:espn:B", start="2026-10-23T23:00:00Z"))
        store.put(con, h.offer(oid="pp:1", event_id="nba:espn:A", line=20.5, observed_at="2026-10-22T20:00:00Z",
                               listed_start_utc="2026-10-22T23:00:00Z"))
        store.put(con, h.offer(oid="pp:1", event_id="nba:espn:B", line=22.5, observed_at="2026-10-22T21:00:00Z",
                               listed_start_utc="2026-10-23T23:00:00Z"))
        out = worker.settle_league(con, "nba", now="2026-10-24T06:00:00Z")
        sts = _settled(con, "pp:1")
    assert sts and {s.event_id for s in sts} == {"nba:espn:B"}
    assert {(s.side, s.status) for s in sts} == {("over", "loss"), ("under", "win")}
    assert out.get("moved") == 1


def test_offer_that_stayed_on_its_game_still_settles(monkeypatch):
    _fake_espn(monkeypatch, {"nba:espn:A": 30.0})
    with store.opened() as con:
        store.put(con, h.event(eid="nba:espn:A", start="2026-10-22T23:00:00Z"))
        store.put(con, h.offer(oid="pp:1", event_id="nba:espn:A", line=20.5, observed_at="2026-10-22T20:00:00Z"))
        store.put(con, h.offer(oid="pp:1", event_id="nba:espn:A", line=21.5, observed_at="2026-10-22T21:00:00Z"))
        out = worker.settle_league(con, "nba", now="2026-10-24T06:00:00Z")
        sts = _settled(con, "pp:1")
    assert {(s.side, s.status, s.line) for s in sts} == {("over", "win", 21.5), ("under", "loss", 21.5)}
    assert not out.get("moved")


def test_current_revision_check_reads_archived_offers(monkeypatch):
    """Catch-up settles games whose offers are archived (sports/archive.py): the current-revision check spans the
    archive (records_meta_all), so an archived moved offer is skipped and an archived unmoved one still settles."""
    from datetime import datetime, timezone
    from sports import archive
    _fake_espn(monkeypatch, {"nba:espn:A": 30.0, "nba:espn:B": 10.0})
    with store.opened() as con:
        store.put(con, h.event(eid="nba:espn:A", start="2026-10-10T23:00:00Z"))
        store.put(con, h.event(eid="nba:espn:B", start="2026-10-11T23:00:00Z"))
        store.put(con, h.offer(oid="pp:1", event_id="nba:espn:A", line=20.5, observed_at="2026-10-10T20:00:00Z"))
        store.put(con, h.offer(oid="pp:1", event_id="nba:espn:B", line=22.5, observed_at="2026-10-10T21:00:00Z"))
        store.put(con, h.offer(oid="pp:2", event_id="nba:espn:A", line=25.5, observed_at="2026-10-10T20:00:00Z"))
        archive.run_pass(con, now=datetime(2026, 10, 24, 12, 0, tzinfo=timezone.utc))
        assert con.execute("SELECT COUNT(*) FROM records WHERE kind='offer'").fetchone()[0] == 0   # all archived
        worker.settle_league(con, "nba", now="2026-10-24T13:00:00Z", since="2026-10-01T00:00:00Z",
                             max_catchup=10 ** 6)
        one, two = _settled(con, "pp:1"), _settled(con, "pp:2")
    assert {s.event_id for s in one} == {"nba:espn:B"}
    assert {(s.side, s.status) for s in two} == {("over", "win"), ("under", "loss")}
