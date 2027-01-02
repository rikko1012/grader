"""One PostgreSQL instead of two (owner 2027-01-02, "Merge"): the LoL tables of lol-scout-db move into the HLTV database.

The LoL pages read the server's own disk (lol.db, history.db). PostgreSQL holds the inbox of the manual GitHub collector and a second
copy of the history. step() copies every table a little at a time, compares count and a hash over every row on both sides, and only
then notes the new home in lol.db. Until that note, and after any difference or error, everything stays on LOL_DB_DSN. The old
database is only read, never changed. After the move the second copy is written once a day, not on every build: the HLTV database
serves the CS2 pages. SCOUT_LOL_ONE_DB_0102=0 = LOL_DB_DSN and a copy on every build, as before."""
import os
import tempfile
import time
from datetime import datetime, timedelta, timezone

from . import store

INBOX = "lol_source_inbox"
SMALL = ("lol_games", "lol_player_games", "lol_sync_state", "lol_missing")
BATCH = 10000
STEP_S = 40.0                # one call of the worker's loop copies at most about this long
MIRROR_EVERY = timedelta(hours=20)


def on(env=None):
    return (os.environ if env is None else env).get("SCOUT_LOL_ONE_DB_0102", "1").strip().lower() not in ("0", "off", "no", "false")


def old_dsn():
    return (os.environ.get("LOL_DB_DSN") or "").strip()


def new_dsn():
    return (os.environ.get("HLTV_DB_DSN") or os.environ.get("HLTV_DATABASE_URL") or "").strip()


def moved(con):
    return bool(on() and new_dsn() and (store.get_meta(con, "pg_home") or {}).get("home") == "hltv")


def dsn(con):
    """The database that holds the LoL tables now ('' = none)."""
    return new_dsn() if moved(con) else old_dsn()


def mirror_due(con, now=None):
    """Before the move: every build. After it: when the last good copy is about a day old."""
    if not moved(con):
        return True
    try:
        last = datetime.fromisoformat(str(store.get_meta(con, "pg_mirror_at")).replace("Z", "+00:00"))
    except ValueError:
        return True
    return (now or datetime.now(timezone.utc)) - last >= MIRROR_EVERY


def _tables(cur):
    cur.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1")
    return [r[0] for r in cur.fetchall()]


def _cols(cur, table):
    cur.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = %s "
                "ORDER BY ordinal_position", (table,))
    return [r[0] for r in cur.fetchall()]


def _sum(cur, table, cols):
    cur.execute(f"SELECT COUNT(*), COALESCE(SUM(hashtextextended(ROW({', '.join(cols)})::text, 0)::numeric), 0) FROM {table}")
    n, h = cur.fetchone()
    return int(n), int(h)


def _copy(src, dst, table, cols, where=""):
    """Rows of one SELECT, as the server's own COPY text; the number copied."""
    names = ", ".join(cols)
    with tempfile.SpooledTemporaryFile(max_size=16_000_000) as buf:         # a whole history never sits in the worker's memory
        src.copy_expert(f"COPY (SELECT {names} FROM {table} {where}) TO STDOUT", buf)
        buf.seek(0)
        dst.copy_expert(f"COPY {table} ({names}) FROM STDIN", buf)
        return dst.rowcount


def _create(cur):
    from .. import history
    from . import handoff
    for stmt in list(history.SCHEMA) + [handoff.SCHEMA]:
        cur.execute(stmt)
    for tbl, cols in history.ADDED.items():
        for c, typ in cols.items():
            cur.execute(f"ALTER TABLE {tbl} ADD COLUMN IF NOT EXISTS {c} {typ}")


def step(con, budget_s=STEP_S):
    """One bounded piece of the move; safe to call on every loop, resumes by itself. -> a report for the status page, or None when
    there is nothing to do. Raises nothing: an error names only its type (a message can hold credentials)."""
    if not on() or moved(con) or not old_dsn() or not new_dsn() or old_dsn() == new_dsn():
        return None
    try:
        report = _step(con, time.monotonic() + budget_s)
    except Exception as exc:
        con.rollback()
        report = {"state": "error", "error": type(exc).__name__}
    report["at"] = store.now_iso()
    store.set_meta(con, "pg_move", dict(store.get_meta(con, "pg_move") or {}, **report))
    con.commit()
    return report


def _step(con, end):
    from . import handoff
    begun = bool((store.get_meta(con, "pg_move") or {}).get("begun"))
    a, b = handoff._connect(old_dsn()), None
    try:
        b = handoff._connect(new_dsn())
        a.set_session(readonly=True)
        src, dst = a.cursor(), b.cursor()
        for cur in (src, dst):
            cur.execute("SET statement_timeout = 120000")
        have = _tables(src)
        odd = [t for t in have if t not in SMALL + (INBOX,)]
        if odd:
            return {"state": "stopped", "why": "tables this move does not know", "tables": odd[:20]}
        if not begun:
            there = [t for t in _tables(dst) if t in SMALL + (INBOX,)]
            if there:
                return {"state": "stopped", "why": "the new home already has these tables", "tables": there}
            _create(dst)
            b.commit()
            store.set_meta(con, "pg_move", {"begun": True, "started": store.now_iso()})
            con.commit()
        copied = 0
        if INBOX in have:
            cols = _cols(src, INBOX)
            while True:
                dst.execute(f"SELECT COALESCE(MAX(id), 0) FROM {INBOX}")
                last = int(dst.fetchone()[0])
                n = _copy(src, dst, INBOX, cols, f"WHERE id > {last} ORDER BY id LIMIT {BATCH}")
                b.commit()
                a.rollback()
                copied += n
                if n < BATCH:
                    break
                if time.monotonic() > end:
                    return {"state": "copying", "inbox_through": last, "copied_now": copied}
            src.execute(f"SELECT last_value FROM {INBOX}_id_seq")
            dst.execute(f"SELECT setval('{INBOX}_id_seq', %s)", (int(src.fetchone()[0]),))
            b.commit()
        for t in SMALL:
            if t in have:
                dst.execute(f"DELETE FROM {t}")
                _copy(src, dst, t, _cols(src, t))
        b.commit()
        a.rollback()
        checks, same = {}, True
        for t in have:
            cols = _cols(src, t)
            x, y = _sum(src, t, cols), _sum(dst, t, cols)
            checks[t] = {"old": x[0], "new": y[0], "same": x == y}
            same = same and x == y
        b.rollback()
        if not same:
            # the collector wrote meanwhile, or a row was replaced: the inbox is copied again from the start
            dst.execute(f"DELETE FROM {INBOX}")
            b.commit()
            return {"state": "differs", "checks": checks}
        store.set_meta(con, "pg_home", {"home": "hltv", "at": store.now_iso(), "checks": checks})
        store.set_meta(con, "pg_mirror_at", store.now_iso())
        return {"state": "moved", "checks": checks, "error": None}
    finally:
        a.close()
        if b is not None:
            b.close()
