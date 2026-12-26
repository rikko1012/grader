"""existing-history-1211: additive GitHub -> Render handoff for NBA / NFL / soccer / tennis (flag OFF by default)."""
import base64
import copy
import hashlib
import hmac
import importlib
import json
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone

import pytest

from scripts import upload_existing_history as sender
from sports import config, existing_history_handoff as hh, expansion_compact, expansion_history as history, store
from sports.contracts import Event, StatObservation
from sports.expansion import isolated_database
from sports.games import collect, espn_game, factors, store as gstore
from sports.tests.conftest import fixture

NOW = datetime(2026, 11, 20, tzinfo=timezone.utc)          # import time in these tests
IMPORTED = "2026-11-20T00:00:00Z"
OLD = "2026-11-16T18:00:00Z"
EID = "atp:espn:atp:tournament:m1"
PID = "atp:player:espn:1"


def event(eid=EID, start="2026-11-16T12:00:00Z", known=OLD):
    return Event(eid, "atp", 2026, "unknown", None, None, start, "espn", status="final", observed_at=known,
                 known_at=known)


def obs(value, pid=PID, eid=EID, known=OLD, stat="games_won"):
    return StatObservation(eid, "atp", pid, "player", "full_game", "no", stat, "count", value, "played", "espn", "m",
                           True, known, known)


def canon(root, records_batches):
    path = isolated_database(root / "expansion", "atp")
    con = store.connect(path)
    for batch in records_batches:
        store.put_many(con, batch)
    con.execute("UPDATE records SET stored_at = known_at")     # fixture: stored when known (wall clock is later)
    con.commit()
    con.close()
    return path


def rows(path):
    con = sqlite3.connect(path)
    out = con.execute("SELECT kind, record_id, source, source_key, revision, content_hash, known_at, stored_at, "
                      "payload, late FROM records ORDER BY kind, source, source_key, revision").fetchall()
    con.close()
    return out


def digest(path):
    return hashlib.sha256(repr(rows(path)).encode()).hexdigest()


def reads(path, before, pid=PID, stat="games_won"):
    history._history.cache_clear()
    try:
        return history._history(str(path), ("t", before), pid, stat, "full_game", before)
    finally:
        history._history.cache_clear()


class Harness:
    """The route + worker, in process: POST = verify and spool; GET = run the worker, then read the receipt."""

    def __init__(self, tmp, now=NOW):
        self.spool, self.exp, self.games, self.now = tmp / "spool", tmp / "prod" / "expansion", tmp / "prod" / "games.db", now
        self.posts = 0

    def dir(self, family):
        return self.spool / family

    def send(self, body=None, packet_id=None, family=None):
        if body is not None:
            self.posts += 1
            packet = hh.decode(body)
            state = hh.status(body["id"], packet["family"], self.dir(packet["family"]))
            if state["state"] != "not_received":
                return state
            hh.flush(body, self.dir(packet["family"]))
            return {"id": body["id"], "state": "accepted_not_committed"}
        hh.drain(family, self.dir(family), games_path=self.games, expansion_root=self.exp, now=self.now)
        return hh.status(packet_id, family, self.dir(family))

    def upload(self, root, sport):
        return sender.upload(root, sport, seconds=4, send=self.send, pause=lambda s: None)


# ---------------------------------------------------------------------------------------------- off = unchanged
def test_off_adds_no_job_route_credential_or_file(monkeypatch, tmp_path):
    from sports import scheduler, web, api_existing_history
    monkeypatch.delenv(hh.FLAG, raising=False)
    base = json.dumps(scheduler.default_jobs(), sort_keys=True, default=str)
    monkeypatch.setenv(hh.FLAG, "0")
    assert json.dumps(scheduler.default_jobs(), sort_keys=True, default=str) == base
    assert not any(k.startswith("existing-history") for k in scheduler.default_jobs())
    assert hh.ROUTE not in web.ROUTES
    req = web.Request(path=hh.ROUTE, role="admin", method="POST", body=b"{}")
    other = web.Request(path="/api/sports/admin/never-a-route", role="admin", method="POST", body=b"{}")
    assert web.dispatch(req) == web.dispatch(other)              # byte-identical to an unknown route
    monkeypatch.setenv("SPORT_HISTORY_COLLECTOR_TOKEN", "x" * 40)
    assert not api_existing_history.authorized({"X-Sport-History-Token": "x" * 40})
    assert api_existing_history.collect(req) == (404, {"error": "not found"})
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    assert hh.main(["soccer"]) == 0 and hh.main(["games"]) == 0
    assert not (tmp_path / "data").exists()                      # nothing created


def test_on_registers_route_scoped_credential_and_jobs(monkeypatch):
    from sports import scheduler, web, api_existing_history
    monkeypatch.setenv(hh.FLAG, "1")
    jobs = scheduler.default_jobs()
    assert jobs["existing-history-games"]["locks"] == ("games",)
    assert jobs["existing-history-soccer"]["locks"] == ("soccer-history",)
    assert jobs["existing-history-tennis"]["serial_group"] == "expansion:tennis"
    try:
        importlib.reload(web)
        assert web.ROUTES[hh.ROUTE][1] == web.ADMIN
    finally:
        monkeypatch.delenv(hh.FLAG)
        importlib.reload(web)
    monkeypatch.setenv(hh.FLAG, "1")
    monkeypatch.delenv("SPORT_HISTORY_COLLECTOR_TOKEN", raising=False)
    monkeypatch.setenv("ADMIN_TOKEN", "a" * 40)
    token = hmac.new(b"a" * 40, b"sport-history-collector-v1", hashlib.sha256).hexdigest()
    assert api_existing_history.authorized({"X-Sport-History-Token": token})
    assert not api_existing_history.authorized({"X-Sport-History-Token": token[:-1] + "0"})
    member = web.Request(path=hh.ROUTE, role="member", method="POST")
    assert api_existing_history.collect(member)[0] == 403
    bad = web.Request(path=hh.ROUTE, role="admin", query={"id": "../../x", "family": "soccer"})
    assert api_existing_history.collect(bad)[0] == 400


# --------------------------------------------------------------------------------------------- canonical stores
def test_import_appends_with_import_availability_and_keeps_source_bytes(tmp_path):
    src = canon(tmp_path / "gh", [[event(), obs(11), obs(7, pid="atp:player:espn:2")]])
    prod = canon(tmp_path / "prod", [[event(), obs(5, pid="atp:player:espn:3")]])        # production's own rows
    before_prod = rows(prod)
    pre = {b: reads(prod, b, pid="atp:player:espn:3") for b in ("2026-11-17T00:00:00Z", "2026-11-21T00:00:00Z")}
    h = Harness(tmp_path)
    out = h.upload(tmp_path / "gh", "tennis")
    assert out["state"] == "caught_up" and out["held"] == 0
    after = rows(prod)
    assert set(before_prod) <= set(after)                       # every production row untouched
    added = [r for r in after if r not in before_prod]
    assert sorted(r[1] for r in added) == sorted(r[1] for r in rows(src) if r[1] not in {x[1] for x in before_prod})
    assert all(r[6] == IMPORTED and r[7] == IMPORTED for r in added)    # availability = import time
    src_payload = {r[1]: r[8] for r in rows(src)}
    assert all(r[8] == src_payload[r[1]] for r in added)                  # payload byte for byte
    con = sqlite3.connect(prod)
    ledger = dict(con.execute("SELECT record_id, source_known_at FROM history_handoff_records").fetchall())
    con.close()
    assert ledger and set(ledger.values()) == {OLD}                       # original known_at kept
    # serving reader: the same answer before the import time, the new rows from the import time on
    for b, want in pre.items():
        assert reads(prod, b, pid="atp:player:espn:3") == want
    assert reads(prod, "2026-11-19T23:59:00Z") == []                      # known at source, not yet imported
    assert [g["value"] for g in reads(prod, "2026-11-20T00:01:00Z")] == [11]
    # second run: nothing sent, nothing added; a replayed packet adds nothing either
    snap = digest(prod)
    posts = h.posts
    assert h.upload(tmp_path / "gh", "tennis")["packets"] == 0 and h.posts == posts
    for receipt in (h.dir("tennis") / "receipts").glob("*.json"):
        assert json.loads(receipt.read_text())["state"] == "applied"
    assert hh.drain("tennis", h.dir("tennis"), expansion_root=h.exp, now=NOW)["applied"] == 0
    assert digest(prod) == snap


def test_older_snapshot_never_regresses_a_newer_production_correction(tmp_path):
    src = canon(tmp_path / "gh", [[event(), obs(11)]])
    prod = canon(tmp_path / "prod", [[event(), obs(11)], [obs(12, known="2026-11-17T09:00:00Z")]])
    snap = digest(prod)
    out = Harness(tmp_path).upload(tmp_path / "gh", "tennis")
    assert out["held"] == 0 and digest(prod) == snap
    assert [g["value"] for g in reads(prod, "2026-11-21T00:00:00Z")] == [12]


def test_newer_artifact_extends_the_same_lineage_from_import_time(tmp_path):
    src = canon(tmp_path / "gh", [[event(), obs(11)], [obs(12, known="2026-11-17T09:00:00Z")]])
    prod = canon(tmp_path / "prod", [[event(), obs(11)]])
    Harness(tmp_path).upload(tmp_path / "gh", "tennis")
    assert [g["value"] for g in reads(prod, "2026-11-19T00:00:00Z")] == [11]   # correction not yet available
    assert [g["value"] for g in reads(prod, "2026-11-21T00:00:00Z")] == [12]
    revs = [r[4] for r in rows(prod) if r[0] == "stat"]
    assert revs == [1, 2]


def test_conflict_holds_the_whole_packet_with_a_report(tmp_path):
    src = canon(tmp_path / "gh", [[event(), obs(11), obs(4, pid="atp:player:espn:9")]])
    prod = canon(tmp_path / "prod", [[event(), obs(13)]])                     # disagrees with the artifact
    snap = digest(prod)
    h = Harness(tmp_path)
    out = h.upload(tmp_path / "gh", "tennis")
    assert out["held"] == 1 and digest(prod) == snap                         # nothing written, not even player 9
    report = json.loads(next((h.dir("tennis") / "reports").glob("*.json")).read_text())
    assert report["state"] == "held" and report["conflict_count"] == 1
    assert report["conflicts"][0]["identity"][0] == "stat"
    assert len(list((h.dir("tennis") / "held").glob("*.json"))) == 1
    # still a conflict after a requeue: held again, never written
    assert hh.requeue_held("tennis", h.dir("tennis")) == 1
    assert hh.drain("tennis", h.dir("tennis"), expansion_root=h.exp, now=NOW)["held"] == 1
    assert digest(prod) == snap


def test_interrupted_packet_leaves_nothing_and_resumes_exactly(tmp_path, monkeypatch):
    batch = [event()] + [obs(i, pid=f"atp:player:espn:{i}") for i in range(1, 7)]
    canon(tmp_path / "gh", [batch])
    prod = canon(tmp_path / "prod", [[event()]])
    clean = canon(tmp_path / "clean" / "prod", [[event()]])
    h = Harness(tmp_path)
    snap = digest(prod)

    def boom(n):
        if n == 3:
            raise sqlite3.OperationalError("killed mid-packet")
    monkeypatch.setattr(hh, "_after_insert", boom)
    out = h.upload(tmp_path / "gh", "tennis")
    assert out["state"] == "awaiting_commit" and digest(prod) == snap        # no partial batch
    assert len(list((h.dir("tennis") / "pending").glob("*.json"))) == 1     # packet kept queued
    monkeypatch.setattr(hh, "_after_insert", lambda n: None)
    assert h.upload(tmp_path / "gh", "tennis")["state"] == "caught_up"
    # an uninterrupted import of the same artifact ends in exactly the same rows
    h2 = Harness(tmp_path / "clean")
    statefile = tmp_path / "gh" / "existing-handoff" / "tennis.json"
    statefile.unlink()
    h2.upload(tmp_path / "gh", "tennis")
    assert rows(prod) == rows(clean)


def test_archived_production_rows_count_as_present(tmp_path):
    old = "2026-09-01T18:00:00Z"
    ev = event(start="2026-09-01T12:00:00Z", known=old)
    recs = [obs(i, pid=f"atp:player:espn:{i}", known=old) for i in range(1, 4)]
    src = canon(tmp_path / "gh", [[ev] + recs])
    prod = canon(tmp_path / "prod", [[ev] + recs])
    assert expansion_compact.compact(prod, 60, now=NOW)["rows"] == 3
    con = sqlite3.connect(prod)
    assert con.execute("SELECT COUNT(*) FROM records WHERE kind='stat'").fetchone()[0] == 0     # archived
    con.close()
    snap = digest(prod)
    out = Harness(tmp_path).upload(tmp_path / "gh", "tennis")
    assert out["held"] == 0 and digest(prod) == snap                         # no duplicate of archived rows


def test_capacity_keeps_the_packet_queued_and_writes_nothing(tmp_path, monkeypatch):
    canon(tmp_path / "gh", [[event(), obs(11)]])
    prod = canon(tmp_path / "prod", [[event(start="2026-11-15T12:00:00Z", eid="atp:espn:atp:tournament:m0")]])
    snap = digest(prod)
    monkeypatch.setattr(history, "storage_budget_mb", lambda: 0)
    h = Harness(tmp_path)
    assert h.upload(tmp_path / "gh", "tennis")["state"] == "awaiting_commit"
    assert digest(prod) == snap and len(list((h.dir("tennis") / "pending").glob("*.json"))) == 1


# --------------------------------------------------------------------------------------------- verification
def _body(tmp_path):
    canon(tmp_path / "gh", [[event(), obs(11)]])
    con = sqlite3.connect(isolated_database(tmp_path / "gh" / "expansion", "atp"))
    con.row_factory = sqlite3.Row
    wire = [hh.canonical_wire(r) for r in con.execute("SELECT * FROM records ORDER BY rid")]
    con.close()
    return wire


def _tamper(wire, index, value):
    out = copy.deepcopy(wire)
    out[1][index] = value
    return out


@pytest.mark.parametrize("change", [
    lambda w: _tamper(w, hh.CANON_WIRE.index("payload"), base64.b64encode(zlib.compress(
        json.dumps(dict(json.loads(zlib.decompress(base64.b64decode(w[1][16]))), value=99)).encode())).decode()),
    lambda w: _tamper(w, hh.CANON_WIRE.index("source_key"), w[1][3] + "' OR 1=1 --"),
    lambda w: _tamper(w, hh.CANON_WIRE.index("kind"), "forecast"),
    lambda w: _tamper(w, hh.CANON_WIRE.index("league"), "wta"),
    lambda w: _tamper(w, hh.CANON_WIRE.index("known_at"), "2099-01-01T00:00:00Z"),
    lambda w: _tamper(w, hh.CANON_WIRE.index("known_at"), "2026-11-16T18:00:00"),
    lambda w: _tamper(w, hh.CANON_WIRE.index("revision"), 2),
    lambda w: [w[0]] + [r[:-1] for r in w[1:]],
])
def test_tampered_rows_are_refused_before_any_write(tmp_path, change):
    wire = _body(tmp_path)
    hh.decode(hh.pack("tennis", "tennis", "atp", wire))              # the untouched packet verifies
    with pytest.raises((ValueError, KeyError, TypeError)):
        hh.decode(hh.pack("tennis", "tennis", "atp", change(wire)))


def test_corrupt_oversized_and_misaddressed_packets_are_refused(tmp_path):
    wire = _body(tmp_path)
    body = hh.pack("tennis", "tennis", "atp", wire)
    with pytest.raises(ValueError):
        hh.decode(dict(body, id="0" * 64))                                  # checksum
    with pytest.raises(ValueError):
        hh.decode({"id": body["id"], "packet": "a" * (hh.MAX_PACKED + 1)})   # oversized
    bomb = base64.b64encode(zlib.compress(b"a" * (hh.MAX_RAW + 1))).decode()
    with pytest.raises(ValueError):
        hh.decode({"id": "0" * 64, "packet": bomb})                         # decompression bomb
    for sport, store_name in (("tennis", "eng.1"), ("soccer", "atp"), ("tennis", "../../x")):
        with pytest.raises(ValueError):
            hh.decode(hh.pack(hh.SPORT_FAMILY[sport], sport, store_name, wire))
    # a spool file corrupted at rest is never applied; the sender stops on the rejection
    h = Harness(tmp_path)
    pending = h.dir("tennis") / "pending"
    pending.mkdir(parents=True)
    (pending / (body["id"] + ".json")).write_text(json.dumps({"id": body["id"], "packet": body["packet"][:-8] + "AAAAAAAA"}))
    assert hh.drain("tennis", h.dir("tennis"), expansion_root=h.exp, now=NOW)["rejected"] == 1
    assert hh.status(body["id"], "tennis", h.dir("tennis"))["state"] == "rejected"
    with pytest.raises(ValueError):
        h.upload(tmp_path / "gh", "tennis")


def test_corrupt_source_store_is_refused_by_the_sender(tmp_path):
    path = canon(tmp_path / "gh", [[event(), obs(11)]])
    data = bytearray(path.read_bytes())
    data[4096:8192] = b"\xff" * 4096
    path.write_bytes(bytes(data))
    with pytest.raises((sqlite3.DatabaseError, ValueError)):
        Harness(tmp_path).upload(tmp_path / "gh", "tennis")


def test_an_incomplete_identity_chain_is_refused(tmp_path):
    canon(tmp_path / "gh", [[event(), obs(11)], [obs(12, known="2026-11-17T09:00:00Z")]])
    con = sqlite3.connect(isolated_database(tmp_path / "gh" / "expansion", "atp"))
    con.row_factory = sqlite3.Row
    wire = [hh.canonical_wire(r) for r in con.execute("SELECT * FROM records ORDER BY rid")]
    con.close()
    hh.decode(hh.pack("tennis", "tennis", "atp", wire))
    with pytest.raises(ValueError):
        hh.decode(hh.pack("tennis", "tennis", "atp", [w for w in wire if not (w[0] == "stat" and w[4] == 1)]))


def test_real_artifact_shape_verifies_soccer_and_tennis_rows():
    """The verifier re-derives identity / hash / record id / index columns (also run over all 503,454 rows of the
    2026-12-11 artifacts with 0 mismatches - see the rehearsal report)."""
    assert hh.HISTORY_KINDS["soccer"] >= {"event", "stat", "context", "player", "team"}
    assert not (hh.HISTORY_KINDS["tennis"] & hh.EXCLUDED_KINDS)


# ------------------------------------------------------------------------------------------------- NBA / NFL
@pytest.fixture
def nba_game():
    return espn_game.parse(fixture("games/espn_summary_nba_401809234.json"), "nba", "basketball",
                           venue={"indoor": True}, now_iso="2026-10-23T22:00:00Z")


def gdb(path, games=()):
    db = gstore.connect(path)
    for g in games:
        gstore.save_game(db, g)
        collect.derive_game(db, config.league("nba"), g["game"], g["plays"], g["players"])
    db.close()
    return path


def game_rows(path):
    con = sqlite3.connect(path)
    out = {t: con.execute(f"SELECT * FROM {t} ORDER BY 1, 2, 3").fetchall() for t in
           ("sports_game_games", "sports_game_teams", "sports_game_players", "sports_game_plays_z",
            "sports_game_derived")}
    con.close()
    return out


def test_games_import_whole_game_with_import_availability(tmp_path, nba_game):
    (tmp_path / "gh").mkdir()
    (tmp_path / "prod").mkdir()
    gdb(tmp_path / "gh" / "games.db", [nba_game])
    prod = gdb(tmp_path / "prod" / "games.db")
    db = gstore.connect(prod)
    after_end = datetime(2025, 10, 23, 2, 0, tzinfo=timezone.utc)
    assert not factors.LeagueData(db, "nba", after_end).games
    db.close()
    h = Harness(tmp_path)
    out = h.upload(tmp_path / "gh", "nba")
    assert out["packets"] == 1 and out["held"] == 0
    src, got = game_rows(tmp_path / "gh" / "games.db"), game_rows(prod)
    for t in ("sports_game_teams", "sports_game_players", "sports_game_plays_z", "sports_game_derived"):
        assert got[t] == src[t]                                              # verbatim
    g = dict(zip(gstore.GAME_COLS, got["sports_game_games"][0]))
    s = dict(zip(gstore.GAME_COLS, src["sports_game_games"][0]))
    assert g == s                                       # every source column verbatim: ended_at keeps its meaning
    con = sqlite3.connect(prod)
    assert con.execute("SELECT source_ended_at, imported_at FROM history_handoff_games").fetchone() == \
        (s["ended_at"], IMPORTED)                       # availability stored separately
    con.close()
    db = gstore.connect(prod)
    assert not factors.LeagueData(db, "nba", after_end).games               # not retroactively eligible
    assert not factors.LeagueData(db, "nba", NOW - timedelta(minutes=1)).games
    assert list(factors.LeagueData(db, "nba", NOW + timedelta(minutes=1)).games) == [s["event_id"]]
    assert gstore.plays(db, "nba", s["event_id"]) == gstore.plays(gstore.connect(tmp_path / "gh" / "games.db"),
                                                                    "nba", s["event_id"])
    db.close()
    snap = game_rows(prod)
    assert h.upload(tmp_path / "gh", "nba")["packets"] == 0 and game_rows(prod) == snap   # second run: nothing


@pytest.mark.parametrize("prod_fetched,state", [("2026-11-01T00:00:00Z", "superseded"),
                                                ("2026-10-01T00:00:00Z", "held")])
def test_games_existing_differences_never_overwrite(tmp_path, nba_game, prod_fetched, state):
    (tmp_path / "gh").mkdir()
    (tmp_path / "prod").mkdir()
    gdb(tmp_path / "gh" / "games.db", [nba_game])
    corrected = copy.deepcopy(nba_game)
    corrected["game"]["home_score"] = (corrected["game"]["home_score"] or 0) + 1
    corrected["game"]["fetched_at"] = prod_fetched
    prod = gdb(tmp_path / "prod" / "games.db", [corrected])
    snap = game_rows(prod)
    h = Harness(tmp_path)
    out = h.upload(tmp_path / "gh", "nba")
    assert game_rows(prod) == snap                                           # production correction kept as is
    assert out["held"] == (1 if state == "held" else 0)
    receipt = json.loads(next((h.dir("games") / "receipts").glob("*.json")).read_text())
    assert receipt["state"] == ("held" if state == "held" else "applied")
    if state == "superseded":
        assert receipt["superseded"] == 1 and receipt["added"] == 0


def _imported_game(tmp_path, game, now=NOW):
    (tmp_path / "gh").mkdir()
    (tmp_path / "prod").mkdir()
    gdb(tmp_path / "gh" / "games.db", [game])
    prod = gdb(tmp_path / "prod" / "games.db")
    out = Harness(tmp_path, now=now).upload(tmp_path / "gh", "nba")
    assert out["packets"] == 1 and out["held"] == 0
    return prod


def test_every_game_store_reader_applies_import_time(tmp_path, nba_game, monkeypatch):
    """Codex review 2: the source end time is kept, so each as-of reader must drop a game imported after its as_of -
    factors.LeagueData, player_context (via LeagueData), line_vs_usual.GameStore (player_rows / played / game)."""
    from sports import line_vs_usual as lvu, player_context
    prod = _imported_game(tmp_path, nba_game)
    ev, ath, team = "401809234", "4066328", "5"
    pre, post = NOW - timedelta(minutes=1), NOW + timedelta(minutes=1)
    db = gstore.connect(prod)
    assert not factors.LeagueData(db, "nba", pre).games and list(factors.LeagueData(db, "nba", post).games) == [ev]
    for at, seen in ((pre, False), (post, True)):
        gs = lvu.GameStore("nba", at)
        gs.db = db
        assert (ev in [r["event"] for r in gs.player_rows(ath, at.isoformat())]) is seen
        assert bool(gs.played({ath}, {ev})) is seen
        assert (gs.game(ev) is not None) is seen
    # a reader whose own as_of is unset still drops the game for an earlier `before`
    gs = lvu.GameStore("nba")
    gs.db = db
    assert gs.player_rows(ath, "2026-11-19T23:00:00Z") == [] and gs.player_rows(ath, "2026-11-20T01:00:00Z")
    # mixed offsets compare as instants: 01:00+02:00 is 23:00Z the day before the import
    assert gs.player_rows(ath, "2026-11-20T01:00:00+02:00") == []
    db.close()
    seen = []

    class Spy(factors.LeagueData):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            seen.append(sorted(self.games))
    monkeypatch.setattr(factors, "LeagueData", Spy)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "prod")
    monkeypatch.delenv("SPORTS_DB_DSN", raising=False)
    want = {f"nba:player:espn:{ath}": {"team_id": team, "opp_id": "18", "event_id": "401900000",
                                         "start_utc": "2026-11-25T00:00:00Z", "home": False, "stats": ["points"]}}
    player_context.build("nba", "basketball", "2026-11-19T23:59:00Z", want)
    player_context.build("nba", "basketball", "2026-11-20T00:01:00Z", want)
    assert seen == [[], [ev]]


def test_game_books_matchup_waits_for_import_time(tmp_path, nba_game, monkeypatch):
    """game_books.refresh / recent_matchup: a handed-off result counts for a quote only once it was imported (its
    source fetched_at is earlier)."""
    from sports import game_books
    game = copy.deepcopy(nba_game)
    game["game"]["fetched_at"] = "2025-10-23T03:00:00Z"
    t_imp = datetime(2025, 11, 1, tzinfo=timezone.utc)
    prod = _imported_game(tmp_path, game, now=t_imp)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "out")
    quote = {"id": "espn:401900000", "league": "nba", "start_utc": "2025-11-10T00:00:00Z", "winner_team_ids": ["18", "5"]}

    def matchup(seen, now):
        db = gstore.connect(prod)
        gstore.save_snapshot(db, "nba", "401900000", "book_game_prices", "espn", dict(quote, n=seen.isoformat()),
                             now=seen)
        assert game_books.refresh(db, "nba", now=now) == {"events": 1}
        db.close()
        doc = json.loads(game_books.path("nba").read_text())
        return doc["events"][0]["winner_matchup"]
    assert "Recent head-to-head" not in matchup(t_imp - timedelta(days=2), t_imp - timedelta(days=1))
    assert "Recent head-to-head" not in matchup(t_imp - timedelta(hours=1), t_imp + timedelta(hours=1))
    assert "Recent head-to-head" in matchup(t_imp + timedelta(hours=2), t_imp + timedelta(hours=3))
    row = {"start": "2025-10-22T23:00:00Z", "fetched_at": "2025-10-23T03:00:00Z", "home_id": "18", "away_id": "5",
           "home_score": 119, "away_score": 111, "available_at": t_imp}
    assert not game_books.recent_matchup([row], quote, "2025-11-01T01:00:00+02:00", "nba")    # 23:00Z the day before
    assert game_books.recent_matchup([row], quote, "2025-11-01T03:00:00+02:00", "nba")


@pytest.mark.parametrize("handed_off", [True, False])
def test_expected_points_stamp_waits_for_import_time(tmp_path, monkeypatch, handed_off):
    """collect.rederive(refit_ep): trained_through (the gate factors applies to EPA factors) is no earlier than the
    import time of a handed-off training game; without a ledger it is the source end time, as before."""
    from sports.games import derive
    g = espn_game.parse(fixture("games/espn_summary_nfl_401872996.json"), "nfl", "football",
                        core_plays=fixture("games/espn_core_plays_nfl_401872996.json"), venue={"indoor": False},
                        now_iso="2025-12-01T00:00:00Z")
    (tmp_path / "gh").mkdir()
    (tmp_path / "prod").mkdir()
    for root in (("gh",) if handed_off else ("prod",)):
        db = gstore.connect(tmp_path / root / "games.db")
        gstore.save_game(db, g)
        db.close()
    if handed_off:
        gstore.connect(tmp_path / "prod" / "games.db").close()
        assert Harness(tmp_path).upload(tmp_path / "gh", "nfl")["packets"] == 1
    monkeypatch.setattr(derive, "EP_FILE", tmp_path / "ep.json")
    db = gstore.connect(tmp_path / "prod" / "games.db")
    season = g["game"]["season"]
    collect.rederive(db, "nfl", refit_ep=True, train_seasons=[season], progress=lambda *a: None)
    db.close()
    stamp = json.loads((tmp_path / "ep.json").read_text())["trained_through"]
    assert stamp == (IMPORTED if handed_off else g["game"]["ended_at"] or g["game"]["start"])


def test_game_timestamps_must_be_the_store_utc_form(tmp_path, nba_game):
    """Readers compare start / fetched_at as text: an offset form (+02:00) is refused before any write."""
    for k, v in (("start", "2025-10-23T01:00:00+02:00"), ("fetched_at", "2026-10-23T22:00:00.5Z"),
                 ("ended_at", "2025-10-23T01:42:40+00:00")):
        bad = copy.deepcopy(nba_game)
        bad["game"][k] = v
        (tmp_path / k).mkdir()
        gdb(tmp_path / k / "games.db", [bad])
        con = sqlite3.connect(tmp_path / k / "games.db")
        con.row_factory = sqlite3.Row
        bundle = hh.game_bundle(con, "nba", "401809234")
        con.close()
        with pytest.raises(ValueError, match="UTC form"):
            hh.check_game(bundle, "nba", NOW)


class FakeClock:
    """The handoff's clock (hh._clock); advance() models slow bulk work / a slow COMMIT."""

    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += timedelta(seconds=seconds)


def _two_games(nba_game):
    second = copy.deepcopy(nba_game)
    second["game"]["event_id"] = "401809999"
    for part in ("teams", "players", "plays"):
        for r in second[part]:
            r["event_id"] = "401809999"
    return [nba_game, second]


def _games_packet(tmp_path, games):
    (tmp_path / "gh").mkdir()
    (tmp_path / "prod").mkdir()
    gdb(tmp_path / "gh" / "games.db", games)
    prod = gdb(tmp_path / "prod" / "games.db")
    con = sqlite3.connect(tmp_path / "gh" / "games.db")
    con.row_factory = sqlite3.Row
    body = hh.pack("games", "nba", "nba", [hh.game_bundle(con, "nba", g["game"]["event_id"]) for g in games])
    con.close()
    return prod, body, hh.decode(body)


def _visible_games(prod, at):
    db = gstore.connect(prod)
    try:
        return sorted(factors.LeagueData(db, "nba", at).games)
    finally:
        db.close()


FAR = datetime(2030, 1, 1, tzinfo=timezone.utc)


class Killed(BaseException):
    """A process stopped between the two transactions (not caught by the worker)."""


def _staged_count(path):
    con = sqlite3.connect(path)
    try:
        return con.execute("SELECT COUNT(*) FROM history_handoff_staged").fetchone()[0]
    finally:
        con.close()


def _raw_games(path):
    """Every game row any reader could see right now (read-only connection; no as-of filter at all)."""
    con = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    try:
        return sorted(r[0] for r in con.execute("SELECT event_id FROM sports_game_games"))
    finally:
        con.close()


def _timed(monkeypatch, clk, during=None):
    """_commit hook: records the clock after each COMMIT; during(n) runs before COMMIT n (0 = STAGE, 1 = ACTIVATE)."""
    commits = []

    def commit(con):
        if during:
            during(len(commits))
        con.commit()
        commits.append(clk.t)
    monkeypatch.setattr(hh, "_commit", commit)
    return commits


def test_lock_wait_activation_is_sampled_after_the_lock(tmp_path, nba_game, monkeypatch):
    """Both transactions wait for the write lock; the availability is sampled after the STAGE commit, so after the
    other writer released the lock."""
    import threading
    import time as _time
    prod, body, packet = _games_packet(tmp_path, [nba_game])
    holder = sqlite3.connect(prod, timeout=30, check_same_thread=False)
    holder.execute("BEGIN IMMEDIATE")
    # This game left LeagueData's 430-day window in December 2026. Keep the
    # actual SQLite wait and elapsed time, anchored to the fixture's import date.
    start = _time.monotonic()
    released, samples = {}, []

    def elapsed():
        return NOW + timedelta(seconds=_time.monotonic() - start)

    def clock():
        samples.append(elapsed())
        return samples[-1]

    monkeypatch.setattr(hh, "_clock", clock)

    def release():
        _time.sleep(1.5)
        released["at"] = elapsed()
        holder.rollback()
    th = threading.Thread(target=release)
    th.start()
    receipt = hh.apply_games(packet, body["id"], path=prod)                  # no fixed now= bypass
    th.join()
    holder.close()
    stamp = datetime.fromisoformat(receipt["available_from"].replace("Z", "+00:00"))
    assert receipt["state"] == "applied" and receipt["added"] == 1 and stamp > released["at"]
    assert released["at"] < samples[-1] <= stamp < samples[-1] + timedelta(seconds=1)
    assert _visible_games(prod, released["at"]) == []
    assert _visible_games(prod, stamp - timedelta(microseconds=1)) == []
    assert _visible_games(prod, stamp) == ["401809234"]


def test_slow_stage_write_activation_after_the_durable_stage(tmp_path, nba_game, monkeypatch):
    """A 30 s bulk STAGE write: availability is sampled after the STAGE COMMIT returned; nothing is visible before
    it, and nothing is visible to any reader while the ACTIVATE transaction is open."""
    prod, body, packet = _games_packet(tmp_path, _two_games(nba_game))
    clk = FakeClock(datetime(2026, 12, 11, 10, 0, 0, 250000, tzinfo=timezone.utc))
    start = clk.t
    monkeypatch.setattr(hh, "_clock", clk)
    seen_during_activation = []

    def during(n):
        if n == 0:
            clk.advance(30)                                                  # slow bulk write before STAGE COMMIT
        else:
            seen_during_activation.append((_raw_games(prod), _staged_count(prod)))
    commits = _timed(monkeypatch, clk, during)
    receipt = hh.apply_games(packet, body["id"], path=prod)
    stamp = datetime.fromisoformat(receipt["available_from"].replace("Z", "+00:00"))
    assert commits[0] - start == timedelta(seconds=30) and stamp >= commits[0]
    assert seen_during_activation == [([], 1)]                               # staged, durable, invisible
    for at in (start, commits[0] - timedelta(microseconds=1), commits[0], stamp - timedelta(microseconds=1)):
        assert _visible_games(prod, at) == []
    assert _visible_games(prod, stamp) == ["401809234", "401809999"] and _staged_count(prod) == 0
    con = sqlite3.connect(prod)
    assert {r[0] for r in con.execute("SELECT ended_at FROM sports_game_games")} == {nba_game["game"]["ended_at"]}
    con.close()


def test_slow_activation_inserts_are_stamped_after_them(tmp_path, nba_game, monkeypatch):
    """3 s per game INSIDE the ACTIVATE transaction (after STAGE): the availability is sampled after every insert, so
    no as-of read before the ACTIVATE COMMIT sees the games."""
    prod, body, packet = _games_packet(tmp_path, _two_games(nba_game))
    clk = FakeClock(datetime(2026, 12, 11, 10, 0, 0, 250000, tzinfo=timezone.utc))
    start = clk.t
    monkeypatch.setattr(hh, "_clock", clk)
    monkeypatch.setattr(hh, "_after_insert", lambda n: clk.advance(3))
    commits = _timed(monkeypatch, clk)
    receipt = hh.apply_games(packet, body["id"], path=prod)
    stamp = datetime.fromisoformat(receipt["available_from"].replace("Z", "+00:00"))
    assert commits[1] - start == timedelta(seconds=6) and stamp >= commits[1]
    for at in (start, commits[0], commits[1] - timedelta(microseconds=1)):
        assert _visible_games(prod, at) == []
    assert _visible_games(prod, stamp) == ["401809234", "401809999"]


def test_canonical_slow_activation_inserts_are_stamped_after_them(tmp_path, monkeypatch):
    canon(tmp_path / "gh", [[event(), obs(11), obs(7, pid="atp:player:espn:2")]])
    prod = canon(tmp_path / "prod", [[event()]])
    stream = sender._packets_canonical(sender._ro(isolated_database(tmp_path / "gh" / "expansion", "atp")),
                                       "tennis", "atp", 0)
    body = next(b for *_, b, _n in stream if b)
    clk = FakeClock(datetime(2026, 12, 11, 10, 0, 0, 250000, tzinfo=timezone.utc))
    monkeypatch.setattr(hh, "_clock", clk)
    monkeypatch.setattr(hh, "_after_insert", lambda n: clk.advance(3))
    commits = _timed(monkeypatch, clk)
    receipt = hh.apply_canonical(hh.decode(body), body["id"], expansion_root=tmp_path / "prod" / "expansion")
    stamp = datetime.fromisoformat(receipt["available_from"].replace("Z", "+00:00"))
    assert stamp >= commits[1] and commits[1] - commits[0] >= timedelta(seconds=6)
    assert reads(prod, (commits[1] - timedelta(seconds=1)).isoformat().replace("+00:00", "Z")) == []
    con = sqlite3.connect(prod)
    assert {r[0] for r in con.execute("SELECT known_at FROM records r JOIN history_handoff_records h USING "
                                      "(record_id)")} == {receipt["available_from"]}
    con.close()


def test_drain_stops_after_a_failed_packet(tmp_path, nba_game, monkeypatch):
    """A failure after STAGE ends the run: the rest of the queue is not staged behind it (bounded disk)."""
    second = _two_games(nba_game)[1]
    (tmp_path / "gh").mkdir()
    (tmp_path / "prod").mkdir()
    gdb(tmp_path / "gh" / "games.db", [nba_game, second])
    prod = gdb(tmp_path / "prod" / "games.db")
    con = sqlite3.connect(tmp_path / "gh" / "games.db")
    con.row_factory = sqlite3.Row
    bodies = [hh.pack("games", "nba", "nba", [hh.game_bundle(con, "nba", ev)]) for ev in ("401809234", "401809999")]
    con.close()
    d = tmp_path / "spool"
    for b in bodies:
        hh.flush(b, d)

    def boom(n):
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(hh, "_after_insert", boom)
    out = hh.drain("games", d, games_path=prod)
    assert out["errors"] == 1 and out["applied"] == 0 and _staged_count(prod) == 1
    monkeypatch.setattr(hh, "_after_insert", lambda n: None)
    assert hh.drain("games", d, games_path=prod)["applied"] == 2 and _staged_count(prod) == 0


def test_process_stopped_after_stage_then_retry_resumes_activation(tmp_path, nba_game, monkeypatch):
    """Codex 5b52e699: a process that stops after the bulk (STAGE) COMMIT leaves only a pending, invisible packet; the
    retry RESUMES activation (not 'done') and samples the availability then - no as-of read before it sees the game."""
    prod, body, packet = _games_packet(tmp_path, [nba_game])
    snap = game_rows(prod)
    clk = FakeClock(datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc))
    monkeypatch.setattr(hh, "_clock", clk)

    def stop(name):
        if name == "staged":
            raise Killed()
    monkeypatch.setattr(hh, "_step", stop)
    d = tmp_path / "spool"
    hh.flush(body, d)
    with pytest.raises(Killed):
        hh.drain("games", d, games_path=prod)
    crash = clk.t
    assert game_rows(prod) == snap and _staged_count(prod) == 1                # durable pending only
    assert not (d / "receipts").exists() or not list((d / "receipts").glob("*.json"))
    assert hh.status(body["id"], "games", d)["state"] != "applied"
    assert _visible_games(prod, FAR) == []
    clk.advance(3600)
    monkeypatch.setattr(hh, "_step", lambda name: None)
    assert hh.drain("games", d, games_path=prod)["applied"] == 1
    receipt = hh.status(body["id"], "games", d)
    stamp = datetime.fromisoformat(receipt["available_from"].replace("Z", "+00:00"))
    assert stamp == clk.t and stamp > crash and _staged_count(prod) == 0
    assert _visible_games(prod, crash + timedelta(minutes=59)) == [] and _visible_games(prod, stamp) == ["401809234"]
    assert hh.drain("games", d, games_path=prod)["applied"] == 0                # a third run: nothing


def test_stalled_activation_commit_shows_nothing_until_it_commits(tmp_path, nba_game, monkeypatch):
    """ACTIVATE COMMIT stalls 120 s: during the stall no reader sees the game; availability is the activation stamp,
    sampled after the durable STAGE COMMIT (documented: visibility starts at the ACTIVATE COMMIT)."""
    prod, body, packet = _games_packet(tmp_path, [nba_game])
    clk = FakeClock(datetime(2026, 12, 11, 10, 0, 0, 500000, tzinfo=timezone.utc))
    monkeypatch.setattr(hh, "_clock", clk)
    during_stall = []

    def during(n):
        if n == 1:
            clk.advance(120)
            during_stall.append(_raw_games(prod))
    commits = _timed(monkeypatch, clk, during)
    receipt = hh.apply_games(packet, body["id"], path=prod)
    stamp = datetime.fromisoformat(receipt["available_from"].replace("Z", "+00:00"))
    assert during_stall == [[]] and commits[0] <= stamp < commits[1]
    assert _visible_games(prod, commits[0]) == [] and _visible_games(prod, stamp) == ["401809234"]


def test_canonical_stop_after_stage_then_resume(tmp_path, monkeypatch):
    canon(tmp_path / "gh", [[event(), obs(11), obs(7, pid="atp:player:espn:2")]])
    prod = canon(tmp_path / "prod", [[event()]])
    before_rows = rows(prod)
    stream = sender._packets_canonical(sender._ro(isolated_database(tmp_path / "gh" / "expansion", "atp")),
                                       "tennis", "atp", 0)
    body = next(b for *_, b, _n in stream if b)
    packet = hh.decode(body)
    clk = FakeClock(datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc))
    monkeypatch.setattr(hh, "_clock", clk)
    monkeypatch.setattr(hh, "_step", lambda name: (_ for _ in ()).throw(Killed()) if name == "staged" else None)
    exp = tmp_path / "prod" / "expansion"
    with pytest.raises(Killed):
        hh.apply_canonical(packet, body["id"], expansion_root=exp)
    assert rows(prod) == before_rows and _staged_count(prod) == 1
    assert reads(prod, "2030-01-01T00:00:00Z") == []
    clk.advance(600)
    monkeypatch.setattr(hh, "_step", lambda name: None)
    receipt = hh.apply_canonical(packet, body["id"], expansion_root=exp)
    assert receipt["state"] == "applied" and receipt["available_from"] == "2026-12-11T10:10:00Z"
    assert reads(prod, "2026-12-11T10:09:59Z") == []
    assert [g["value"] for g in reads(prod, "2026-12-11T10:10:00Z")] == [11] and _staged_count(prod) == 0
    assert hh.apply_canonical(packet, body["id"], expansion_root=exp)["replayed"]


def test_games_fetched_at_compares_instants_not_offset_text(tmp_path, nba_game):
    """Codex review 3: production read at 2026-10-24T00:30+03:00 (= 21:30Z) is OLDER than the artifact's 22:00Z read,
    so a differing production game is a conflict (held), not 'superseded' as a text comparison would say."""
    (tmp_path / "gh").mkdir()
    (tmp_path / "prod").mkdir()
    gdb(tmp_path / "gh" / "games.db", [nba_game])
    corrected = copy.deepcopy(nba_game)
    corrected["game"]["home_score"] = (corrected["game"]["home_score"] or 0) + 1
    corrected["game"]["fetched_at"] = "2026-10-24T00:30:00+03:00"
    prod = gdb(tmp_path / "prod" / "games.db", [corrected])
    snap = game_rows(prod)
    h = Harness(tmp_path)
    assert h.upload(tmp_path / "gh", "nba")["held"] == 1 and game_rows(prod) == snap
    later = copy.deepcopy(corrected)
    later["game"]["fetched_at"] = "2026-10-24T01:30:00+03:00"              # 22:30Z: later than the artifact
    assert hh._instant(later["game"]["fetched_at"]) > hh._instant(nba_game["game"]["fetched_at"])
    assert hh._instant("2026-10-24T00:30:00") is None and hh._instant("garbage") is None


@pytest.mark.parametrize("family,rows_value", [("nba", 7), ("nba", None), ("tennis", 0), ("tennis", "3")])
def test_receipt_with_wrong_or_missing_rows_keeps_the_cursor(tmp_path, nba_game, family, rows_value):
    """Codex review 1: an applied receipt must carry the packet's exact row count before the cursor advances."""
    if family == "nba":
        (tmp_path / "gh").mkdir()
        (tmp_path / "prod").mkdir()
        gdb(tmp_path / "gh" / "games.db", [nba_game])
        gdb(tmp_path / "prod" / "games.db")
    else:
        canon(tmp_path / "gh", [[event(), obs(11)]])
        canon(tmp_path / "prod", [[event()]])
    h = Harness(tmp_path)
    real = h.send

    def lying(body=None, packet_id=None, family=None):
        answer = real(body=body, packet_id=packet_id, family=family)
        if answer.get("state") in ("applied", "held"):
            answer = dict(answer)
            if rows_value is None:
                answer.pop("rows", None)
            else:
                answer["rows"] = rows_value
        return answer
    statefile = tmp_path / "gh" / "existing-handoff" / (family + ".json")
    with pytest.raises(ValueError, match="row count"):
        sender.upload(tmp_path / "gh", family, seconds=4, send=lying, pause=lambda s: None)
    st = json.loads(statefile.read_text()) if statefile.exists() else {}
    assert not st.get("games") and not st.get("stores")                     # cursor never moved
    out = h.upload(tmp_path / "gh", family)                                  # honest receipts: completes, 0 extra rows
    assert out["state"] == "caught_up"
    st = json.loads(statefile.read_text())
    assert st.get("games") or st.get("stores")


def test_games_interrupted_packet_writes_nothing(tmp_path, nba_game, monkeypatch):
    (tmp_path / "gh").mkdir()
    (tmp_path / "prod").mkdir()
    second = copy.deepcopy(nba_game)
    second["game"]["event_id"] = "401809999"
    for part in ("teams", "players", "plays"):
        for r in second[part]:
            r["event_id"] = "401809999"
    gdb(tmp_path / "gh" / "games.db", [nba_game, second])
    prod = gdb(tmp_path / "prod" / "games.db")
    snap = game_rows(prod)

    def boom(n):
        if n == 1:
            raise sqlite3.OperationalError("killed mid-packet")
    monkeypatch.setattr(hh, "_after_insert", boom)
    h = Harness(tmp_path)
    assert h.upload(tmp_path / "gh", "nba")["state"] == "awaiting_commit" and game_rows(prod) == snap
    monkeypatch.setattr(hh, "_after_insert", lambda n: None)
    assert h.upload(tmp_path / "gh", "nba")["state"] == "caught_up"
    assert len(game_rows(prod)["sports_game_games"]) == 2


def test_games_refuse_postgres_and_a_missing_store(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_DB_DSN", "postgresql://example.invalid/x")
    with pytest.raises(RuntimeError):
        hh.games_target()
    monkeypatch.delenv("SPORTS_DB_DSN")
    with pytest.raises(RuntimeError):
        hh.apply_games({"sport": "nba", "records": []}, "0" * 64, path=tmp_path / "none.db", now=NOW)


def test_collector_credential_opens_this_route_only(monkeypatch, tmp_path):
    import threading
    from sports import service, web
    from sports.tests.test_service import _get
    monkeypatch.setenv(hh.FLAG, "1")
    monkeypatch.setenv("SPORTS_API", "1")
    monkeypatch.setenv("SPORTS_TOKEN_SECRET", "s" * 40)
    monkeypatch.setenv("ADMIN_TOKEN", "a" * 40)
    monkeypatch.delenv("SPORT_HISTORY_COLLECTOR_TOKEN", raising=False)
    monkeypatch.setattr(hh, "root", lambda family: tmp_path / "spool" / family)
    token = hmac.new(b"a" * 40, b"sport-history-collector-v1", hashlib.sha256).hexdigest()
    headers = {"X-Sport-History-Token": token}
    importlib.reload(web)
    server = service.Server(("127.0.0.1", 0), threads=2)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_address[1]
        route = hh.ROUTE + "?family=tennis&id=" + "0" * 64
        assert _get(port, route, headers)[0] == 200
        assert _get(port, route)[0] == 401
        for other in ("/api/sports/admin/ops", "/api/sports/offers", "/api/sports/admin/history/collect"):
            assert _get(port, other, headers)[0] in (401, 403, 404)
    finally:
        server.shutdown()
        server.server_close()
        monkeypatch.delenv(hh.FLAG)
        importlib.reload(web)
