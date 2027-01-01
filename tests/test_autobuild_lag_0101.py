"""ab-lag-0101: while the next pool of a sport is being made, members read the last finished one (workspace_api._lag_pool) instead of each
waiting for it. Live Jan 1: a new NFL board cost the next member 26-34 s, the page gave up after 15 s, and a finished build was refused
because the board had moved on. Real routes over HTTP on the stub NBA board; 'slow' = the second pool's search is held at a gate.
A small board is read exactly as before; the last pool is read only inside its bounds; 120 members at once start one build."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pytest

import server
import slip_quality as sq
import workspace_api as wa
from tests.test_gen_board_letters_1224 import make, nba, picks, put, rows  # noqa: F401
from tests.test_workspace_all_sports import env, fresh  # noqa: F401

WEB = Path(__file__).resolve().parent.parent / "web"


def publish(fx, *parts, batches=False):
    """The sports service lists a new board. Nothing is emptied but the short answer cache (put() restarts everything). batches: the
    Auto-build answers members were just sent stay in that cache, as on the site."""
    doc, view = fx.sports.boards["nba"]
    doc.update(markets=[m for p in parts for m in p[0]], events={k: v for p in parts for k, v in p[1].items()}, fc={k: v for p in parts for k, v in p[2].items()},
               built_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"))
    view["rows"] = {}
    if not batches:
        return fresh()
    for k in list(server._RESULTS):
        if not (isinstance(k, tuple) and k and k[0] == "ws_gen"):
            server._RESULTS.pop(k, None)


def names(doc):
    return {l["player"] for l in picks(doc)}


def idle():
    for _ in range(400):
        if wa._LAG_RUN[0] is None:
            return
        time.sleep(.05)
    raise AssertionError("the background pool never finished")


@pytest.fixture
def gate(nba, monkeypatch):  # noqa: F811
    """The first pool is made at once; every later one waits at the gate. -> (fixture, gate, the pools started)."""
    made, go, real = [], threading.Event(), sq.pool

    def held(*a, **k):
        made.append(threading.current_thread().name)
        if len(made) > 1:
            assert go.wait(60)
        return real(*a, **k)
    monkeypatch.setattr(sq, "pool", held)
    monkeypatch.setenv("AUTOBUILD_LAG_GRACE_S", "0.05")
    yield nba, go, made
    go.set()
    idle()


def test_a_small_board_is_read_exactly_as_before(nba, monkeypatch):  # noqa: F811
    made, real = [], sq.pool
    monkeypatch.setattr(sq, "pool", lambda *a, **k: (made.append(1), real(*a, **k))[1])
    st, doc = make(nba)
    assert st == 200 and doc["slips"] and names(doc) <= {f"Player {i}" for i in range(10, 16)}
    publish(nba, rows(6, first=40))
    st, doc = make(nba)
    assert st == 200 and doc["slips"] and names(doc) <= {f"Player {i}" for i in range(40, 46)}, names(doc)
    idle()
    assert len(made) == 2 and wa.LAG_STATS["served"] == 0 and wa.LAG_STATS["made"] == 1, (made, wa.LAG_STATS)


def test_members_read_the_last_pool_while_the_next_is_made_and_one_build_serves_a_crowd(gate):
    fx, go, made = gate
    base = rows(6)
    put(fx, base)
    st, first = make(fx)
    assert st == 200 and first["slips"] and first["pool"]["eligible"]["legs"] == 6
    publish(fx, base, rows(4, first=40))
    t = time.time()
    st, doc = make(fx)
    assert st == 200 and time.time() - t < 10, (st, doc, time.time() - t)
    assert doc["slips"] and names(doc) <= {f"Player {i}" for i in range(10, 16)} and doc["pool"]["eligible"]["legs"] == 6
    assert wa.LAG_STATS["served"] >= 1 and len(made) == 2 and made[1] == "autobuild-pools", (wa.LAG_STATS, made)

    def member(i):
        t0 = time.time()
        st, d = make(fx, user=f"m{i}", slips=1 + i % 3, picks=2 + i % 2, platform=("underdog", "prizepicks")[i % 2], type=("standard", "power")[i % 2])
        return st, time.time() - t0, bool(d.get("slips")), names(d) if st == 200 else d
    with ThreadPoolExecutor(120) as ex:
        got = list(ex.map(member, range(120)))
    assert {g[0] for g in got} == {200}, [g for g in got if g[0] != 200][:3]
    assert all(g[3] <= {f"Player {i}" for i in range(10, 16)} for g in got) and sum(g[2] for g in got) >= 40, sum(g[2] for g in got)
    assert max(g[1] for g in got) < 20 and len(made) == 2, (max(g[1] for g in got), made)      # nobody waited for the gate, nobody started a second build
    go.set()
    idle()
    st, doc = make(fx)
    assert st == 200 and doc["pool"]["eligible"]["legs"] == 10 and len(made) == 2, (doc["pool"], made)
    served = wa.LAG_STATS["served"]
    st, again = make(fx, user="u2")
    assert st == 200 and wa.LAG_STATS["served"] == served and wa.gen_timings()["lag"]["on"] is True


def test_a_pick_that_left_the_board_is_not_read_from_the_last_pool(gate):
    fx, go, made = gate
    base = rows(6)
    put(fx, base)
    st, first = make(fx, slips=3)
    assert st == 200 and "Player 10" in names(first), names(first)
    publish(fx, (base[0][1:], base[1], base[2]))            # Player 10's lines are gone
    st, doc = make(fx, slips=3)
    assert st == 200 and doc["slips"] and "Player 10" not in names(doc), names(doc)
    assert wa.LAG_STATS["served"] >= 1 and wa.LAG_STATS["dropped"] >= 1 and doc["pool"]["excluded"].get("stale"), (wa.LAG_STATS, doc["pool"]["excluded"])


def test_an_answer_made_before_the_new_board_is_not_handed_on_once_it_is_there(gate):
    """Inside the 20 s an answer is shared, a second member with the same settings got the first member's slips. With a new board in and
    its pool still in the making, those slips were never compared with that board: the answer is retired and made again from the last
    pool, without the pick that left."""
    fx, go, made = gate
    base = rows(6)
    put(fx, base)
    st, first = make(fx, slips=3)
    assert st == 200 and "Player 10" in names(first) and any(k[0] == "ws_gen" for k in server._RESULTS if isinstance(k, tuple))
    publish(fx, (base[0][1:], base[1], base[2]), batches=True)            # Player 10's lines are gone; the first answer is still kept
    assert wa._sport_snap(server, "nba")["gen"] == 2                      # the new board is in (somebody read the board)
    assert any(k[0] == "ws_gen" for k in server._RESULTS if isinstance(k, tuple))
    st, doc = make(fx, user="u2", slips=3)
    assert st == 200 and doc["slips"] and "Player 10" not in names(doc), names(doc)
    assert wa.LAG_STATS["served"] >= 1 and len(made) == 2
    publish(fx, (base[0][2:], base[1], base[2]), batches=True)            # and the next board, still before the pool is done: Player 11 too
    assert wa._sport_snap(server, "nba")["gen"] == 3
    st, doc = make(fx, user="u3", slips=3)
    assert st in (200, 503) and (st == 503 or not names(doc) & {"Player 10", "Player 11"}), (st, doc)


def test_the_new_pool_arriving_in_the_middle_of_a_crowd_costs_nobody_a_wrong_answer(gate):
    fx, go, made = gate
    base = rows(6)
    put(fx, base)
    assert make(fx)[0] == 200
    publish(fx, base, rows(4, first=40))
    threading.Timer(.4, go.set).start()

    def member(i):
        time.sleep((i % 12) * .08)                              # before, at and after the moment the new pool is there
        t0 = time.time()
        st, d = make(fx, user=f"s{i}", slips=1 + i % 3)
        return st, time.time() - t0, d
    with ThreadPoolExecutor(120) as ex:
        got = list(ex.map(member, range(120)))
    idle()
    bad = [g for g in got if g[0] != 200]
    assert all(g[0] == 503 and g[2].get("code") == "lines_changed" and g[1] < 15 for g in bad), bad[:3]      # a refusal is the fast, named one
    assert len(bad) <= 30 and all(g[2]["slips"] for g in got if g[0] == 200), len(bad)
    assert len(made) == 2                                       # the crowd started no pool of its own
    st, doc = make(fx, user="u9")
    assert st == 200 and doc["pool"]["eligible"]["legs"] == 10


@pytest.mark.parametrize("bound", ["switched off", "in the making too long", "board last seen too long ago", "an app stopped answering"])
def test_outside_its_bounds_the_last_pool_is_not_read_and_the_member_waits(gate, monkeypatch, bound):
    fx, go, made = gate
    base = rows(6)
    put(fx, base)
    assert make(fx)[0] == 200
    if bound == "switched off":
        monkeypatch.setenv("AUTOBUILD_LAG", "0")
    elif bound == "in the making too long":
        monkeypatch.setattr(wa, "LAG_MAX_S", -1)
    elif bound == "board last seen too long ago":
        monkeypatch.setattr(wa, "LAG_AGE_S", -1)
    else:
        real = wa._gen_feeds
        monkeypatch.setattr(wa, "_gen_feeds", lambda snap: ("failed", "failed") if "_ab_lag" not in snap and snap is not wa._LAG.get("nba", {}).get("snap") and snap.get("gen", 0) > 1 else real(snap))
    publish(fx, base, rows(4, first=40))
    out = []
    t = threading.Thread(target=lambda: out.append(make(fx)), daemon=True)
    t.start()
    t.join(1.5)
    assert t.is_alive() and not out and wa.LAG_STATS["served"] == 0          # waiting for the new pool, as before
    go.set()
    t.join(30)
    assert out and out[0][0] in (200, 503), out
    if bound != "an app stopped answering":
        assert out[0][0] == 200 and out[0][1]["pool"]["eligible"]["legs"] == 10, out[0]


def test_a_table_that_is_not_the_shared_one_gets_its_own_pool_as_before(gate):
    """Which legs stand in a pool depends on its table (tests/test_generate_waiter_1231.py). Only the shared table's next pool is waited
    out on the last one; a caller holding any other table is never handed a pool made with a different one."""
    fx, go, made = gate
    put(fx, rows(6))
    assert make(fx)[0] == 200 and len(made) == 1
    other = {"sport_bands": {"nba": [dict(lo=.6, hi=.65, n=800, observed=.7, printed=.62, name="60-65")]}}
    go.set()
    got = wa._slip_pool(server, "nba", other)
    assert got is not None and wa._SLIP_POOL["nba"][1] is other and len(made) == 2 and made[1] != "autobuild-pools"
    assert wa.LAG_STATS["served"] == 0 and wa.LAG_STATS["made"] == 0


def test_the_warm_thread_starts_the_next_pool_of_a_sport_members_build_from(nba):  # noqa: F811
    base = rows(6)
    put(nba, base)
    assert make(nba)[0] == 200 and wa.keep_lag_pools(server) == []          # current: nothing to do
    publish(nba, base, rows(4, first=40))
    assert wa._sport_snap(server, "nba") is not None                        # a member read the new board (no build asked)
    assert wa.keep_lag_pools(server) == ["nba"]
    idle()
    assert len(wa._SLIP_POOL["nba"][2]) > 0 and wa._pool_matches(wa._SLIP_POOL["nba"], wa._gen_slot("nba"), "nba") and wa.LAG_STATS["made"] == 1
    assert wa.keep_lag_pools(server) == []
    wa._LAG_WANT["nba"] -= wa.LAG_WANT_S + 1                                # nobody built from it for a while
    publish(nba, base)
    assert wa._sport_snap(server, "nba") is not None and wa.keep_lag_pools(server) == [] and "nba" not in wa._LAG      # and its earlier board is let go


def test_the_page_waits_for_a_running_build_and_says_the_servers_reason():
    page, hub = (WEB / "upgrade.js").read_text(encoding="utf8"), (WEB / "upgrade-hub.js").read_text(encoding="utf8")
    assert "slipBuild ? 45000" in page and 'const slipBuild = /^(?:generate|ev-slips)\\?/.test(path) || path.startsWith("generate-view?");' in page
    assert "Still building from the current lines" in page and "Grader waits up to 45 seconds" in page and page.count("slow.forEach(clearTimeout)") == 2
    assert "e.doc.error+' Your draft was kept.'" in hub and "The build took longer than 45 seconds" in hub
    assert ":e.status||['TypeError','AbortError','TimeoutError'].includes(e.name)?'Could not verify current offers." not in hub
    new = [l for text in (page, hub) for l in text.splitlines() if "slipBuild" in l or "Still building" in l or "longer than 45 seconds" in l or "Your draft was kept.'" in l]
    assert len(new) >= 5 and not any(w in l for l in new for w in ("/v3/", "ScoutV3", "hit rate", "No bet"))
