"""Slip Studio in the owner's smoke-test namespace (smoke_ns, 2026-12-01) over real HTTP with server.Handler: a build with
X-Load-Test (admin token) + X-Test-Member lands in <studio dir>/test_ns/slip_studio.db, never in the members' slip_studio.db,
and POST /admin/test_ns/purge deletes it while a member's batches stay. Recorded fixtures only (tests/test_api_moneyline_slips)."""
import sqlite3

import slip_builder
from tests.test_api_moneyline_slips import build, call, env  # noqa: F401  (env is the fixture)

SMOKE = {"X-Test-Member": "smoke1"}


def rows(path):
    if not path.exists():
        return {}
    con = sqlite3.connect(path)
    try:
        return {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("batches", "builds", "slips")}
    finally:
        con.close()


def sbuild(env, idem, settings=None, **kw):
    return call(env, "POST", "/api/slip_studio/build", dict({"settings": settings or {"book": "underdog", "sizes": [2, 3], "count": 2},
                                                             "idem": idem}, **kw), load_test=True, headers=SMOKE)


def test_studio_batches_in_the_namespace_never_reach_the_members_file_and_purge_removes_them(env):
    prod = env["tmp"] / "slip_studio.db"
    st, a = build(env, "alice", "alice-req-0001")                         # a real member's batch
    assert st == 200
    real = rows(prod)
    st, t1 = sbuild(env, "smoke-req-0001")
    assert st == 200 and any(t1["slips"].values()), t1
    st, t2 = sbuild(env, "smoke-req-0002", batch_id=t1["batch_id"])       # a second Build in the same batch
    assert st == 200 and t2["batch_id"] == t1["batch_id"]
    assert rows(prod) == real                                             # the members' file is untouched
    test_db = slip_builder.test_db_path()
    assert rows(test_db)["batches"] == 1 and rows(test_db)["builds"] == 2
    st, b = call(env, "GET", "/api/slip_studio/batch", load_test=True, headers=SMOKE)
    assert st == 200 and b["batch_id"] == t1["batch_id"]
    st, b = call(env, "GET", "/api/slip_studio/batch", member="alice")
    assert st == 200 and b["batch_id"] == a["batch_id"]
    st, p = call(env, "POST", "/admin/test_ns/purge", admin=True)
    assert st == 200 and p["ok"] and p["before"]["studio"]["rows"]["batches"] == 1 and "studio/slip_studio.db" in p["removed"]
    assert p["after"]["studio"]["files"] == [] and not test_db.exists()
    assert rows(prod) == real
    st, b = call(env, "GET", "/api/slip_studio/batch", member="alice")
    assert st == 200 and b["batch_id"] == a["batch_id"]


def test_a_plain_load_test_still_builds_in_the_members_file(env):
    st, r = call(env, "POST", "/api/slip_studio/build", {"settings": {"book": "underdog", "sizes": [2], "count": 1}, "idem": "plain-req-0001"},
                  load_test=True)
    assert st == 200 and rows(env["tmp"] / "slip_studio.db")["batches"] >= 1 and not slip_builder.test_db_path().exists()
