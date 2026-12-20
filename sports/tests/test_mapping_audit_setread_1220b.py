"""svc-1220b (SVC-2 follow-up): mapping-audit's offer read is set-based. The candidate rows come with their rid /
record_id / revision (no DISTINCT + per-identity records_current seek + record_id seek); each candidate's newest
revision comes from one covering records_offer_seen statement per 400 identities; only hits have their payload read.
Same offers, same order, same checks as the per-identity read (rollback SPORTS_MAPPING_AUDIT_SETREAD=0)."""
import pytest

from sports import mapping_audit, store
from sports.tests.test_market_view import book
from sports.tests.test_ui_snapshots import built  # noqa: F401 - shared fixture

NOW = "2026-10-23T21:00:00Z"
LATER = "2026-10-26T21:00:00Z"                                         # every fixture game started


def _seed(con):
    store.put(con, book("fanduel", "fd:ghost", player_id=None, observed_at="2026-10-23T20:55:00Z"))
    store.put(con, book("betrivers", "br:noev", event_id=None, observed_at="2026-10-23T20:55:00Z"))
    store.put(con, book("fanduel", "fd:wrongteam", team="BOS", observed_at="2026-10-23T20:55:00Z"))
    # newest revision moved from the game to no game (never resurrected on the game)
    store.put(con, book("fanduel", "fd:moved", observed_at="2026-10-23T20:50:00Z"))
    store.put(con, book("fanduel", "fd:moved", event_id=None, observed_at="2026-10-23T20:56:00Z"))
    # moved from no game onto the game
    store.put(con, book("betrivers", "br:found", event_id=None, observed_at="2026-10-23T20:40:00Z"))
    store.put(con, book("betrivers", "br:found", observed_at="2026-10-23T20:45:00Z"))
    # several line moves: only the newest revision counts
    for i, t in enumerate(("20:10", "20:20", "20:30")):
        store.put(con, book("fanduel", "fd:lines", line=20.5 + i, observed_at=f"2026-10-23T{t}:00Z"))
    # a LATE revision (older observation arriving after the current one) is never the newest
    store.put(con, book("fanduel", "fd:late", observed_at="2026-10-23T20:30:00Z"))
    late = store.put(con, book("fanduel", "fd:late", event_id=None, line=30.5, observed_at="2026-10-23T20:00:00Z"))
    assert late["status"] == "late"
    # a revision known only AFTER `now` (moved to no game at 22:00): at NOW the game revision is the newest
    store.put(con, book("betrivers", "br:future", observed_at="2026-10-23T20:30:00Z"))
    store.put(con, book("betrivers", "br:future", event_id=None, observed_at="2026-10-23T22:00:00Z"))
    # withdrawn: newest revision is not open
    store.put(con, book("fanduel", "fd:gone", observed_at="2026-10-23T20:10:00Z"))
    store.put(con, book("fanduel", "fd:gone", availability="removed", observed_at="2026-10-23T20:40:00Z"))
    # withdrawn while unmapped
    store.put(con, book("betrivers", "br:noev-gone", event_id=None, availability="removed",
                        observed_at="2026-10-23T20:40:00Z"))


def _both(con, monkeypatch, league, now):
    from sports.snapshots import _latest
    events = {e.event_id: e for _, e, _ in _latest(con, "event", "league = ?", [league], now)}
    monkeypatch.setenv(mapping_audit.SET_READ_FLAG, "0")
    c_old = mapping_audit._Clock(None)
    old = [(rid, o.to_dict()) for rid, o in mapping_audit._open_offers(con, league, events, now, c_old)]
    monkeypatch.delenv(mapping_audit.SET_READ_FLAG)
    c_new = mapping_audit._Clock(None)
    new = [(rid, o.to_dict()) for rid, o in mapping_audit._open_offers(con, league, events, now, c_new)]
    assert c_old.read == "per_identity" and c_new.read == "set"
    return old, new, c_old, c_new


@pytest.mark.parametrize("now", [NOW, "2026-10-23T20:35:00Z", "2026-10-23T22:30:00Z", LATER])
def test_set_read_returns_exactly_the_per_identity_offers_in_the_same_order(built, monkeypatch, now):
    con = store.connect()
    _seed(con)
    old, new, c_old, c_new = _both(con, monkeypatch, "nba", now)
    con.close()
    assert old                                                     # never a vacuous comparison
    assert new == old                                              # same record ids, same payloads, same order
    assert (c_new.slate_identities, c_new.pairs) == (c_old.slate_identities, c_old.pairs)
    assert set(c_new.close()) == set(c_old.close()) == {"slate_identities", "slate", "no_game_identities",
                                                         "no_game_offers"}


def test_set_read_edge_cases_at_now(built, monkeypatch):
    con = store.connect()
    _seed(con)
    _old, new, _c, _c2 = _both(con, monkeypatch, "nba", NOW)
    con.close()
    keys = {o["offer_id"]: o for _rid, o in new}
    assert keys["fd:moved"]["event_id"] is None                     # once, as its newest (no game)
    assert [o["offer_id"] for _r, o in new].count("fd:moved") == 1
    assert keys["br:found"]["event_id"] == "nba:espn:1"
    assert keys["fd:lines"]["line"] == 22.5                         # newest line only
    assert keys["fd:late"]["event_id"] == "nba:espn:1" and keys["fd:late"]["line"] == 20.5   # late revision ignored
    assert keys["br:future"]["event_id"] == "nba:espn:1"            # the 22:00 revision is not known at NOW
    assert "fd:gone" not in keys and "br:noev-gone" not in keys


def test_full_run_output_is_unchanged_by_the_set_read(built, monkeypatch):
    con = store.connect()
    _seed(con)
    monkeypatch.setenv(mapping_audit.SET_READ_FLAG, "0")
    a = mapping_audit.run(con, "nba", now=NOW)
    monkeypatch.delenv(mapping_audit.SET_READ_FLAG)
    b = mapping_audit.run(con, "nba", now=NOW)
    con.close()
    strip = lambda d: {k: v for k, v in d.items() if k not in ("stage_s", "read")}   # noqa: E731
    assert a["read"] == "per_identity" and b["read"] == "set"
    assert strip(a) == strip(b) and b["offers_checked"] >= 5 and b["complete"] is True


def test_newest_revision_read_is_index_only(built):
    """The per-identity newest-revision read never touches the table: SQLite's plan reads records_offer_seen as a
    covering index (no table row, no payload page)."""
    con = store.connect()
    _seed(con)
    sql = ("WITH p(s, k) AS (VALUES (?, ?)) SELECT p.s, p.k, (SELECT MAX(revision) FROM records INDEXED BY "
           "records_offer_seen WHERE kind = 'offer' AND source = p.s AND league = ? AND source_key = p.k "
           f"AND {store.CURRENT_SQL} AND known_at <= ?) FROM p")
    plan = " | ".join(r[-1] for r in con.execute("EXPLAIN QUERY PLAN " + sql, ("fanduel", "fd:lines", "nba", NOW)))
    got = mapping_audit._newest_revisions(con, "nba", [("fanduel", "fd:lines"), ("fanduel", "nope")], NOW,
                                          mapping_audit._Clock(None))
    con.close()
    assert "COVERING INDEX records_offer_seen" in plan, plan
    assert got == {("fanduel", "fd:lines"): 3}


def test_set_read_issues_a_fixed_number_of_statements_not_one_per_identity(built, monkeypatch):
    """The former read ran one records_current SELECT per candidate identity; the set read runs one statement per 400
    (here: a constant handful for 300 identities)."""
    con = store.connect()
    for i in range(300):
        store.put(con, book("fanduel", f"fd:bulk{i}", observed_at="2026-10-23T20:30:00Z"), commit=False)
    con.commit()
    counts = {}
    for flag in ("0", "1"):
        monkeypatch.setenv(mapping_audit.SET_READ_FLAG, flag)
        stmts = []
        con.set_trace_callback(lambda s: stmts.append(s) if s.lstrip().upper().startswith(("SELECT", "WITH")) else None)
        out = mapping_audit.run(con, "nba", now=NOW)
        con.set_trace_callback(None)
        counts[flag] = (len(stmts), out["offers_checked"])
    con.close()
    assert counts["1"][1] == counts["0"][1] >= 300
    assert counts["0"][0] >= 300 and counts["1"][0] <= 20, counts


def test_rollback_flag_and_old_store_use_the_per_identity_read(built, monkeypatch):
    con = store.connect()
    _seed(con)
    monkeypatch.setenv(mapping_audit.SET_READ_FLAG, "0")
    assert mapping_audit.run(con, "nba", now=NOW)["read"] == "per_identity"
    monkeypatch.delenv(mapping_audit.SET_READ_FLAG)
    assert mapping_audit.run(con, "nba", now=NOW)["read"] == "set"
    con.execute("DROP INDEX records_offer_seen")                     # a store before migration 8
    out = mapping_audit.run(con, "nba", now=NOW)
    con.close()
    assert out["read"] == "per_identity" and out["complete"] is True


def test_row_archived_between_reads_is_skipped_not_a_crash(built, monkeypatch):
    """review fix: the archive pass can delete an identity's rows between the newest-revision read and the payload
    read (no transaction spans them). That offer is skipped; the run completes and writes its file."""
    con = store.connect()
    _seed(con)
    real = mapping_audit._newest_revisions

    def newest_then_archive(c, league, pairs, now, clock):
        out = real(c, league, pairs, now, clock)
        if ("fanduel", "fd:lines") in out:
            c.execute("DELETE FROM records WHERE kind = 'offer' AND source = 'fanduel' AND source_key = 'fd:lines'")
            c.commit()
        return out
    monkeypatch.setattr(mapping_audit, "_newest_revisions", newest_then_archive)
    out = mapping_audit.run(con, "nba", now=NOW)
    con.close()
    assert out["read"] == "set" and out["complete"] is True and out["offers_checked"] >= 4


def test_deadline_still_stops_the_set_read_and_writes_the_file(built, monkeypatch):
    calls = []
    real = mapping_audit._Clock.check

    def check(self):
        calls.append(self.current)
        if self.current == "slate":
            raise mapping_audit.Deadline(self.current)
        return real(self)
    monkeypatch.setattr(mapping_audit._Clock, "check", check)
    con = store.connect()
    _seed(con)
    out = mapping_audit.run(con, "nba", now=NOW, deadline=10 ** 12)
    con.close()
    assert out["read"] == "set" and out["complete"] is False and out["stopped_in"] == "slate"
    assert out["offers_checked"] == 0 and "slate_identities" in calls
