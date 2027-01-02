"""The LoL tables move from their own PostgreSQL database into the HLTV one (lol/center/pg_home.py)."""
import os
from datetime import datetime, timedelta, timezone

import pytest

from lol import history
from lol.center import export, handoff, pg_home, store


@pytest.fixture
def con(tmp_path, monkeypatch):
    for k in ("LOL_DB_DSN", "HLTV_DB_DSN", "HLTV_DATABASE_URL", "SCOUT_LOL_ONE_DB_0102"):
        monkeypatch.delenv(k, raising=False)
    c = store.connect(tmp_path / "lol.db")
    yield c
    c.close()


def _home(con):
    store.set_meta(con, "pg_home", {"home": "hltv"})


def test_old_home_until_the_move_is_noted_and_the_switch_goes_back(con, monkeypatch):
    monkeypatch.setenv("LOL_DB_DSN", "old")
    monkeypatch.setenv("HLTV_DB_DSN", "new")
    assert pg_home.dsn(con) == "old" and pg_home.mirror_due(con)
    _home(con)
    assert pg_home.dsn(con) == "new"
    monkeypatch.delenv("LOL_DB_DSN")                          # the old database is gone: still the new home
    assert pg_home.dsn(con) == "new" and pg_home.step(con) is None
    monkeypatch.setenv("LOL_DB_DSN", "old")
    monkeypatch.setenv("SCOUT_LOL_ONE_DB_0102", "0")
    assert pg_home.dsn(con) == "old" and pg_home.mirror_due(con) and pg_home.step(con) is None


def test_the_second_copy_is_written_once_a_day_after_the_move(con, monkeypatch):
    monkeypatch.setenv("HLTV_DB_DSN", "new")
    _home(con)
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    assert pg_home.mirror_due(con, now)                       # never written
    store.set_meta(con, "pg_mirror_at", "2027-01-02T03:00:00Z")
    assert not pg_home.mirror_due(con, now)
    assert pg_home.mirror_due(con, now + timedelta(hours=12))


def test_export_skips_the_copy_when_it_is_not_due(con, tmp_path, monkeypatch):
    monkeypatch.setenv("HLTV_DB_DSN", "new")
    _home(con)
    calls = []
    monkeypatch.setattr(export, "rows", lambda _c: ([], [], {}))
    monkeypatch.setattr(export, "_mirror_pg", lambda dsn, g, p: calls.append(dsn) or {"ok": True})
    assert export.export(con)["postgres"]["ok"] is True
    assert export.export(con)["postgres"]["ok"] is None
    assert calls == ["new"]


def test_a_dead_database_changes_nothing_and_names_only_the_error_type(con, monkeypatch):
    monkeypatch.setenv("LOL_DB_DSN", "host=127.0.0.1 port=1 user=u password=hidden dbname=x")
    monkeypatch.setenv("HLTV_DB_DSN", "host=127.0.0.1 port=1 user=u password=hidden2 dbname=y")
    r = pg_home.step(con)
    assert r["state"] == "error" and "hidden" not in str(r) and not pg_home.moved(con)


@pytest.fixture
def two(con, monkeypatch):
    base = os.environ.get("LOL_TEST_PG_DSN")
    if not base:
        pytest.skip("LOL_TEST_PG_DSN not set")
    import psycopg2
    admin = psycopg2.connect(base)
    admin.autocommit = True
    out = []
    for name in ("lol_move_old", "lol_move_new"):
        admin.cursor().execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        admin.cursor().execute(f"CREATE DATABASE {name}")
        out.append(base.rsplit("/", 1)[0] + "/" + name)
    admin.close()
    monkeypatch.setenv("LOL_DB_DSN", out[0])
    monkeypatch.setenv("HLTV_DB_DSN", out[1])
    return out


def _sql(dsn, q, rows=None):
    import psycopg2
    c = psycopg2.connect(dsn)
    with c, c.cursor() as cur:
        cur.executemany(q, rows) if rows else cur.execute(q)
        got = cur.fetchall() if not rows and cur.description else None
    c.close()
    return got


def _fill(dsn, n=25):
    history.DB(dsn=dsn).close()
    _sql(dsn, handoff.SCHEMA)
    _sql(dsn, "INSERT INTO lol_source_inbox (tbl,skey,sha,data,event_time,seen_at,producer,observation_key) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
         [("t", f"k{i}", "s", 'a\tb\\n\n"é😀"' + str(i), None, "2026-12-01T00:00:00Z", "p", f"o{i}") for i in range(n)])
    _sql(dsn, "DELETE FROM lol_source_inbox WHERE id IN (3, 4, 25)")            # gaps, and the sequence is ahead of MAX(id)
    _sql(dsn, "INSERT INTO lol_games (game_key,source,duration_s) VALUES (%s,%s,%s)", [("g1", "x", 1801.3), ("g2", "x", None)])
    _sql(dsn, "INSERT INTO lol_player_games (game_key,player_key,kills,damage) VALUES (%s,%s,%s,%s)", [("g1", "p", 3, 9), ("g1", "q", None, None)])


def test_every_row_moves_in_steps_and_ids_go_on(two, con, monkeypatch):
    old, new = two
    _fill(old)
    _sql(new, "CREATE TABLE matches (id int)")
    monkeypatch.setattr(pg_home, "BATCH", 10)
    seen = [pg_home.step(con, budget_s=-1)["state"]]
    assert seen == ["copying"] and pg_home.dsn(con) == old
    for _ in range(5):
        r = pg_home.step(con, budget_s=-1)
        seen.append(r["state"])
        if r["state"] == "moved":
            break
    assert seen[-1] == "moved" and pg_home.dsn(con) == new and all(c["same"] for c in r["checks"].values())
    for t, key in (("lol_source_inbox", "id"), ("lol_games", "1"), ("lol_player_games", "1,2")):
        assert _sql(old, f"SELECT * FROM {t} ORDER BY {key}") == _sql(new, f"SELECT * FROM {t} ORDER BY {key}")
    _sql(new, "INSERT INTO lol_source_inbox (tbl,skey,sha,data,seen_at,producer,observation_key) VALUES (%s,%s,%s,%s,%s,%s,%s)",
         [("t", "z", "s", "d", "2027-01-01T00:00:00Z", "p", "zz")])
    assert _sql(new, "SELECT MAX(id) FROM lol_source_inbox") == [(26,)]
    assert _sql(new, "SELECT COUNT(*) FROM matches") == [(0,)] and pg_home.step(con) is None


def test_a_row_changed_meanwhile_is_found_and_copied_again(two, con, monkeypatch):
    old, new = two
    _fill(old)
    monkeypatch.setattr(pg_home, "BATCH", 10)
    assert pg_home.step(con, budget_s=-1)["state"] == "copying"
    _sql(old, "DELETE FROM lol_source_inbox WHERE id = 1")
    assert pg_home.step(con)["state"] == "differs" and pg_home.dsn(con) == old
    assert pg_home.step(con)["state"] == "moved"
    assert _sql(new, "SELECT COUNT(*) FROM lol_source_inbox") == _sql(old, "SELECT COUNT(*) FROM lol_source_inbox")


def test_unknown_tables_or_a_used_new_home_stop_the_move(two, con):
    old, new = two
    _fill(old)
    _sql(new, "CREATE TABLE lol_games (x int)")
    assert pg_home.step(con)["state"] == "stopped" and _sql(new, "SELECT COUNT(*) FROM lol_games") == [(0,)]
    _sql(new, "DROP TABLE lol_games")
    _sql(old, "CREATE TABLE surprise (x int)")
    assert pg_home.step(con)["tables"] == ["surprise"] and not pg_home.moved(con)
