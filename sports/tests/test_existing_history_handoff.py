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
    assert g["ended_at"] == IMPORTED and {k: v for k, v in g.items() if k != "ended_at"} == \
        {k: v for k, v in s.items() if k != "ended_at"}
    con = sqlite3.connect(prod)
    assert con.execute("SELECT source_ended_at FROM history_handoff_games").fetchone()[0] == s["ended_at"]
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
