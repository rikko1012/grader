"""fx1204: GET /api/sports/admin/ro1_summary - ro-1 recorder counts readable with the ops token (same auth as
/admin/ops), never with a member token, learning stays bearer-admin only, flag 0 = the pre-change answer, index-only
per-league counts, single-flight cache, failures not cached. No network beyond 127.0.0.1."""
import http.client
import json
import sqlite3
import threading

import pytest

from sports import authtoken, config, service, web
from sports.model import ro1

SECRET = "s" * 40
ADMIN = "a" * 30


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("SPORTS_TOKEN_SECRET", SECRET)
    monkeypatch.delenv("SPORTS_TOKEN_SECRET_PREV", raising=False)
    monkeypatch.setenv("SPORTS_API", "1")
    monkeypatch.delenv("SPORTS_API_MODE", raising=False)
    monkeypatch.delenv("SPORTS_OPS_RO1_SUMMARY", raising=False)
    monkeypatch.setenv("ADMIN_TOKEN", ADMIN)
    monkeypatch.setattr(web, "_CACHE", {})
    yield


@pytest.fixture
def svc(monkeypatch):
    monkeypatch.setattr(service, "_STATE", {"draining": False})
    srv = service.Server(("127.0.0.1", 0), threads=4)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def _get(port, path, headers=None, method="GET"):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request(method, path, headers=headers or {})
    r = c.getresponse()
    data = r.read()
    c.close()
    try:
        data = json.loads(data) if data else None
    except ValueError:
        pass
    return r.status, data


def _auth(role="member"):
    return {"Authorization": "Bearer " + authtoken.mint("whop_user_1", role)["token"]}


def _seed(path):
    con = ro1.db(path)
    cols = ("league, event_id, start_at, player_id, stat, offer_key, platform, line, sm1_forecast_id, made_at, as_of, "
            "capture, recorded_at, inputs_sha, r_flags, base_chances, model_version, inputs_version, sm1_sha")
    rows = []
    for i, (lg, ev, rec) in enumerate([("nba", "e1", "2026-12-04T10:00:00Z"), ("nba", "e1", "2026-12-04T11:00:00Z"),
                                       ("nba", "e2", "2026-12-04T12:00:00Z"), ("nfl", "e9", "2026-12-03T09:00:00Z")]):
        rows.append((lg, ev, "2026-12-05T00:00:00Z", f"p{i}", "pts", f"k{i}", "prizepicks", 10.5, f"fc{i}",
                     rec, rec, "revision", rec, f"sha{i}", "{}", "{}", "ro-1", "ro1-inputs-2", "s"))
    con.executemany(f"INSERT INTO ro1_inputs ({cols}) VALUES ({','.join('?' * 19)})", rows)
    con.execute("INSERT INTO ro1_box_seen (league, game_id, start_utc, box_sha, n_rows, first_seen_at) "
                "VALUES ('nfl', 'g1', NULL, 'b', 3, '2026-12-03T08:00:00Z')")
    con.execute("INSERT INTO ro1_meta (k, v) VALUES ('bytes_written', '500000'), ('budget_skipped', '0')")
    con.commit()
    con.close()


def test_ops_token_reads_ro1_summary_counts(svc, monkeypatch):
    _seed(config.DATA_DIR / "model" / "shadow.db")
    monkeypatch.setenv("SPORTS_RO1_MAX_MB", "1")
    code, body = _get(svc, service.RO1_SUMMARY_PATH, {"X-Admin-Token": ADMIN})
    assert code == 200 and body["state"] == "ok"
    assert body["leagues"]["nba"]["rows"] == 3 and body["leagues"]["nba"]["events"] == 2
    assert body["leagues"]["nba"]["last_recorded_at"] == "2026-12-04T12:00:00Z"
    assert body["leagues"]["nba"]["first_recorded_at"] == "2026-12-04T10:00:00Z"
    assert body["leagues"]["nfl"]["rows"] == 1 and body["leagues"]["nfl"]["box_ledger_rows"] == 1
    assert body["rows_total"] == 4 and body["bytes_written_total"] == 500000
    assert body["budget_bytes"] == 1_000_000 and body["budget_used_share"] == 0.5
    assert body["file_bytes"]["shadow.db"] > 0
    # counts only: no player, offer, input or chance content leaves this route
    text = json.dumps(body)
    assert "p0" not in text and "k0" not in text and "fc0" not in text and "sha0" not in text
    assert _get(svc, service.RO1_SUMMARY_PATH, _auth("admin"))[0] == 200


def test_ro1_summary_auth_matches_ops_and_learning_is_unchanged(svc):
    assert _get(svc, service.RO1_SUMMARY_PATH)[0] == 403
    assert _get(svc, service.RO1_SUMMARY_PATH, _auth())[0] == 403                 # member token: admin only
    assert _get(svc, service.RO1_SUMMARY_PATH, {"X-Admin-Token": "b" * 30})[0] == 403
    code, body = _get(svc, "/api/sports/admin/model/learning", {"X-Admin-Token": ADMIN})
    assert code == 401 and body["error"] == "members_only"                       # learning auth not loosened
    assert _get(svc, "/api/sports/admin/model/learning", _auth())[0] == 403
    assert _get(svc, service.RO1_SUMMARY_PATH, {"X-Admin-Token": ADMIN}, method="POST")[0] == 401


def test_flag_off_restores_the_previous_answer(svc, monkeypatch):
    monkeypatch.setenv("SPORTS_OPS_RO1_SUMMARY", "0")
    code, body = _get(svc, service.RO1_SUMMARY_PATH, {"X-Admin-Token": ADMIN})
    assert code == 401 and body["error"] == "members_only"                       # exactly as before fx1204
    assert _get(svc, service.RO1_SUMMARY_PATH, _auth("admin"))[0] == 404


def test_missing_db_and_missing_tables_are_states_not_errors(tmp_path):
    assert service._ro1_summary_read(tmp_path / "none.db")["state"] == "no_shadow_db"
    sqlite3.connect(tmp_path / "other.db").execute("CREATE TABLE x (a)").connection.close()
    assert service._ro1_summary_read(tmp_path / "other.db")["state"] == "no_ro1_tables"


def test_per_league_counts_use_the_covering_indexes(tmp_path):
    p = tmp_path / "shadow.db"
    _seed(p)
    con = sqlite3.connect(p)
    plan = " ".join(r[-1] for r in con.execute(
        "EXPLAIN QUERY PLAN SELECT league, COUNT(*), COUNT(DISTINCT event_id), MIN(id), MAX(id) FROM ro1_inputs "
        "GROUP BY league"))
    assert "COVERING INDEX ro1_inputs_event" in plan, plan
    plan = " ".join(r[-1] for r in con.execute(
        "EXPLAIN QUERY PLAN SELECT league, COUNT(*), MAX(id) FROM ro1_box_seen GROUP BY league"))
    assert "COVERING INDEX ro1_box_seen_game" in plan, plan
    con.close()


def test_single_flight_one_read_for_many_callers_and_failures_not_cached(monkeypatch):
    calls, gate = {"n": 0}, threading.Event()

    def slow_read(path=None):
        calls["n"] += 1
        gate.wait(2)
        return {"state": "ok", "leagues": {}}

    monkeypatch.setattr(service, "_ro1_summary_read", slow_read)
    res = []
    ts = [threading.Thread(target=lambda: res.append(service.ro1_summary())) for _ in range(50)]
    for t in ts:
        t.start()
    gate.set()
    for t in ts:
        t.join(10)
    assert calls["n"] == 1 and len(res) == 50 and all(c == 200 for c, _ in res)

    monkeypatch.setattr(web, "_CACHE", {})

    def failing(path=None):
        calls["n"] += 1
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(service, "_ro1_summary_read", failing)
    assert service.ro1_summary() == (503, {"error": "ro1_summary_unavailable", "why": "OperationalError"})
    assert service.ro1_summary()[0] == 503 and calls["n"] == 3                   # re-read, never a cached failure
