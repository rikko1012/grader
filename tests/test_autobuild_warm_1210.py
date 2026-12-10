"""ab-warm-1210: the first Auto-build after a deploy paid the shared slip table (three sequential sports-service reads + the P1
export + the LoL record), the CS2 snapshot / pool, the EV gate and the builder's imports - 21-23 s on live. The warm thread does
that same work in the background right after boot and builds the table again before it expires. Fixture board, fixture sports
service (tests/workspace_other_fixture.Sports) and fixture LoL center; no network, no production data. Counts, not wall clocks:
a warmed first build makes no sports read and no P1 read, and its slips are the cold build's slips."""
import json
import threading
import time

import pytest

import server
import workspace_api
import workspace_sports
from tests.test_workspace_all_sports import API, env  # noqa: F401  (env is the fixture)
from tests.test_workspace_api import call

GEN = "generate?platform=prizepicks&type=power&slips=2&picks=2&sports=cs2"
RECORD = {"bands": [{"name": "50-55%", "wins": 30, "losses": 25, "printed": 0.52}, {"name": "55-60%", "wins": 20, "losses": 15, "printed": 0.57}]}


class Stop(Exception):
    pass


@pytest.fixture
def fx(env, monkeypatch):
    """env + the sports service's soccer / tennis record route (the table's third and fourth read) + a P1 read counter."""
    real = env.sports.route
    env.delay = 0.0

    def route(path, q):
        if path in ("/api/sports/results/public", "/api/sports/expansion/record") and env.delay:
            time.sleep(env.delay)
        if path == "/api/sports/expansion/record":
            return dict(RECORD, sport=q.get("sport"))
        return real(path, q)
    env.sports.route = route
    env.p1 = [0]
    real_p1 = server._p1_export

    def p1():
        env.p1[0] += 1
        return real_p1()
    monkeypatch.setattr(server, "_p1_export", p1)
    monkeypatch.setattr(server, "_p1_export_printed", lambda: server.esports_cal.forward_export(server._p1_export()))
    monkeypatch.setenv("SCOUT_AUTOBUILD_WARM", "1")
    cold()
    yield env
    workspace_api.reset()


def cold():
    """A restarted process: every shared answer and workspace cache gone."""
    server._GB.clear()
    server._RESULTS.clear()
    server._INFLIGHT.clear()
    workspace_api.reset()


def table_reads(env):
    c = env.sports.calls
    return c.get("/api/sports/results/public", 0) + c.get("/api/sports/expansion/record", 0)


def gen(env, path=GEN, user="u1"):
    st, doc = call(env, "GET", API + path, user=user)
    assert st == 200, doc
    return doc


def same_build(doc):
    """The build without its clock: built_at and the snapshot build time are the only fields a later build may change."""
    d = json.loads(json.dumps(doc))
    d.pop("built_at", None)
    d["pool"].pop("snapshots", None)
    return d


def age(key, by):
    with server._RG:
        v = server._RESULTS[key]
        server._RESULTS[key] = (v[0] - by,) + tuple(v[1:3]) + (v[3] - by,) + tuple(v[4:])


def test_warmed_first_build_reads_nothing_and_builds_the_cold_slips(fx):
    fx.delay = 0.3                                             # SIMULATED sports-service latency per read
    t0 = time.perf_counter()
    cold_doc = gen(fx)
    cold_s = time.perf_counter() - t0
    cold_reads, cold_p1 = table_reads(fx), fx.p1[0]
    assert cold_reads == 3 and cold_p1 >= 1 and cold_s >= 0.9   # Results file + soccer + tennis records, one after another
    assert cold_doc["slips"]
    for other in ("picks=3", "slips=4"):                       # another option set shares the table: no read
        gen(fx, GEN.replace("picks=2", other) if other.startswith("picks") else GEN.replace("slips=2", other))
    assert table_reads(fx) == cold_reads

    cold()
    stages = workspace_api.autobuild_warm_once(server, board_wait_s=0)
    assert set(stages) >= {"table", "snapshot", "gate", "pool", "build"}
    assert table_reads(fx) == 2 * cold_reads                    # the warm made the table's reads, once
    reads, p1 = table_reads(fx), fx.p1[0]
    warm_doc = gen(fx, user="u2")
    assert table_reads(fx) == reads and fx.p1[0] == p1         # the member's first build read nothing (counts, not a clock)
    assert same_build(warm_doc) == same_build(cold_doc)         # the same slips, pool and words
    assert workspace_api.AUTOBUILD_WARM["boot_done"] and workspace_api.AUTOBUILD_WARM["boot_stages"]["table"] >= 0.9
    assert set(workspace_api._TABLE_READS["times"]) == {"p1", "lol", "nba", "nfl", "soccer", "tennis"}   # the boot log's per-read times


def test_warm_logs_nothing(fx, monkeypatch):
    logged = []
    monkeypatch.setattr(workspace_api, "_log_generated", lambda *a, **k: logged.append(a))
    workspace_api.autobuild_warm_once(server, board_wait_s=0)
    assert logged == []
    gen(fx)
    assert len(logged) == 1                                     # a member's build is still logged


def test_table_is_built_again_before_it_expires(fx):
    workspace_api.autobuild_warm_once(server, board_wait_s=0)
    key = workspace_api.SLIP_TABLE_KEY
    first = workspace_api._slip_table(server)
    reads = table_reads(fx)
    assert workspace_api.autobuild_warm_refresh(server) is False          # fresh: nothing to do
    age(key, workspace_api.CAL_TTL - workspace_api.AUTOBUILD_WARM_LEAD_S - 5)
    assert workspace_api.autobuild_warm_refresh(server) is False          # not yet within the lead
    age(key, 10)
    assert workspace_api.autobuild_warm_refresh(server) is True           # within the lead: built again in the background
    after = table_reads(fx)
    assert after == reads + 2                    # both records read again (the Results file is the sports adapter's own 300 s copy)
    second = workspace_api._slip_table(server)
    assert second is not first and second == first                         # a new copy of the same record
    age(key, workspace_api.CAL_TTL - workspace_api.AUTOBUILD_WARM_LEAD_S + 1)
    gen(fx, GEN.replace("picks=2", "picks=3"))                             # a member right at the old expiry: still warm
    assert table_reads(fx) == after
    assert workspace_api.AUTOBUILD_WARM["refreshes"] == 1
    assert workspace_api.autobuild_warm_refresh(server) is False           # never twice within BANDS_RETRY_S


def test_without_the_refresh_the_expired_table_is_paid_by_a_member(fx):
    """The cold path the refresh removes: a member arriving after CAL_TTL rebuilds the table (3 sports reads) in their request."""
    gen(fx)
    reads = table_reads(fx)
    age(workspace_api.SLIP_TABLE_KEY, workspace_api.CAL_TTL + 1)
    gen(fx, GEN.replace("picks=2", "picks=3"), user="u2")       # another option set (the per-option answer lives GEN_TTL)
    assert table_reads(fx) == reads + 2                         # in the member's request (the Results file: its own 300 s copy)


def test_a_failed_refresh_keeps_the_table_and_hands_out_no_failure(fx, monkeypatch):
    workspace_api.autobuild_warm_once(server, board_wait_s=0)
    first = workspace_api._slip_table(server)
    age(workspace_api.SLIP_TABLE_KEY, workspace_api.CAL_TTL - 60)

    def boom(srv):
        raise RuntimeError("P1 export unreadable")
    monkeypatch.setattr(workspace_api, "_slip_table_compute", boom)
    assert workspace_api.autobuild_warm_refresh(server) is False
    assert workspace_api._slip_table(server) is first
    assert ("!fail", workspace_api.SLIP_TABLE_KEY) not in server._RESULTS
    assert workspace_api.SLIP_TABLE_KEY not in server._INFLIGHT


def test_sports_down_at_boot_is_read_again_within_a_minute(fx):
    """A boot pass while the sports service is down builds the table without the leagues' bands (CAL_TTL, as a member's build
    would); the refresh reads it again after BANDS_RETRY_S instead of leaving it for 15 minutes."""
    fx.sports.down = True
    workspace_api.autobuild_warm_once(server, board_wait_s=0)
    t = workspace_api._slip_table(server)
    assert not t["sport_bands"] and set(workspace_api._TABLE_READS["failed"]) == {"nba", "nfl", "soccer", "tennis"}
    fx.sports.down = False
    time.sleep(workspace_sports.BREAK_S + 0.1)     # the sports breaker after the failed reads
    assert workspace_api.autobuild_warm_refresh(server) is False  # kept for BANDS_RETRY_S first
    age(workspace_api.SLIP_TABLE_KEY, workspace_api.BANDS_RETRY_S + 1)
    assert workspace_api.autobuild_warm_refresh(server) is True
    assert set(workspace_api._slip_table(server)["sport_bands"]) == {"nba", "nfl", "soccer", "tennis"}
    assert workspace_api._TABLE_READS["failed"] == () and workspace_api.AUTOBUILD_WARM["fail_streak"] == 0


def test_repeated_failures_back_off_to_the_normal_rhythm(fx, monkeypatch):
    """A league that never answers (no record yet) is not re-read every minute forever: 60, 120, 240 ... s, then the lead rhythm."""
    fx.sports.down = True
    monkeypatch.setattr(workspace_sports, "BREAK_S", 0.0)
    workspace_api.autobuild_warm_once(server, board_wait_s=0)
    gaps = []
    for _ in range(6):
        workspace_api.AUTOBUILD_WARM["tried_at"] = 0.0             # the throttle is tested above; here only the table's age counts
        waited = 0
        while not workspace_api.autobuild_warm_refresh(server):
            age(workspace_api.SLIP_TABLE_KEY, 1)                     # the kept table, one second older
            waited += 1
            assert waited <= workspace_api.CAL_TTL
        gaps.append(waited)
    lead = workspace_api.CAL_TTL - workspace_api.AUTOBUILD_WARM_LEAD_S
    r = workspace_api.BANDS_RETRY_S
    assert gaps == [r, 2 * r, 4 * r, 8 * r, lead, lead]


def test_flag_off_reads_nothing_and_flag_on_runs_the_boot_pass_then_refreshes(fx, monkeypatch):
    calls = []

    def sleeper(limit):
        def sleep(s):
            calls.append(s)
            if len(calls) >= limit:
                raise Stop
        return sleep
    monkeypatch.setenv("SCOUT_AUTOBUILD_WARM", "0")
    with pytest.raises(Stop):
        workspace_api.autobuild_warm_forever(server, sleep=sleeper(4))
    assert table_reads(fx) == 0 and fx.p1[0] == 0 and workspace_api.SLIP_TABLE_KEY not in server._RESULTS
    assert workspace_api.AUTOBUILD_WARM["boot_done"] is False
    monkeypatch.setenv("SCOUT_AUTOBUILD_WARM", "1")
    refresh = []
    monkeypatch.setattr(workspace_api, "autobuild_warm_refresh", lambda srv: refresh.append(1))
    calls.clear()
    with pytest.raises(Stop):
        workspace_api.autobuild_warm_forever(server, sleep=sleeper(4))
    assert calls[0] == workspace_api.AUTOBUILD_WARM_DELAY_S
    assert workspace_api.AUTOBUILD_WARM["boot_done"] and table_reads(fx) == 3
    assert len(refresh) == 2                                     # passes 2 and 3: the refresh, not another boot pass


def test_boot_pass_waits_for_the_first_board_rows(fx):
    rows = list(fx.rows)
    fx.rows.clear()
    slept = []

    def sleep(s):
        slept.append(s)
        if len(slept) == 2:
            fx.rows.extend(rows)                                 # the feeds' first read lands
            server._GB.clear()
            server._RESULTS.pop(("ws_board", workspace_api.units_all.key()), None)
    st = workspace_api.autobuild_warm_once(server, board_wait_s=60, sleep=sleep)
    assert slept == [workspace_api.AUTOBUILD_WARM_POLL_S] * 2 and "pool" in st and "build" in st
    cold()
    fx.rows.clear()
    st = workspace_api.autobuild_warm_once(server, board_wait_s=10, sleep=lambda s: None)
    assert "table" in st and "pool" not in st                    # no board within the wait: the table alone (the slow part)
    fx.rows.extend(rows)


def test_health_answers_while_the_warm_runs(fx):
    fx.delay = 1.0
    th = threading.Thread(target=workspace_api.autobuild_warm_once, args=(server,), kwargs={"board_wait_s": 0}, daemon=True)
    th.start()
    time.sleep(0.2)
    st, _ = call(fx, "GET", "/health", user=None)
    assert st == 200 and th.is_alive()                           # answered while the warm's 3 x 1 s table reads were still running
    th.join(30)
    assert not th.is_alive()


def test_running_server_starts_the_thread_and_the_flag_is_default_on():
    assert "SCOUT_AUTOBUILD_WARM" in server.DEFAULT_ON
    main = open(server.__file__, encoding="utf-8").read().split('if __name__ == "__main__":')[-1]
    assert 'autobuild_warm_forever, args=(sys.modules[__name__],), daemon=True, name="autobuild-warm"' in main
    env = {"SCOUT_AUTOBUILD_WARM": "0"}
    server.apply_default_flags(env)
    assert env["SCOUT_AUTOBUILD_WARM"] == "0"
