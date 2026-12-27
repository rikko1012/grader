"""dota-grading-1203: 700 members at once on the Dota board and Dota line cards with SCOUT_DOTA_FORECAST_SHOW=1, a forecast for
every Underdog kills offer of the real 2026-12-03 sample, and the forecast journal changing underneath (a writer thread appends
forecasts the way the worker does while the shared board is expired every 0.1 s and the estimate loader re-checks every 0.5 s).
No 5xx; every board answer carries the estimates; every kills card carries the estimate for its offered side only; the journal
is read only by the background loader thread (never by a member request or the board build)."""
import http.client
import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

import dota_estimates as est
import dota_forecast_worker as w
import dota_history
import dota_underdog as du
import server
import whop_auth
import workspace_api
import workspace_dota as wd
from tests.test_workspace_all_sports import env, API  # noqa: F401
from tests.test_workspace_dota import feed
from tests.test_workspace_dota_ud import shifted

# The production artifact's 77 keys (cost_job.json, 6-month fit): the loader's real per-forecast cost (request-path lens major 1
# measured 4.5 ms a forecast with O(keys^2) reasons; a 2-key artifact hid it).
KEYS = ['hero_comfort_assists', 'hero_comfort_kills', 'hero_sample', 'lane_h2h_games', 'lane_opponent_assists_per_min', 'lane_opponent_coverage', 'lane_opponent_deaths_per_min', 'lane_opponent_gpm', 'lane_opponent_kills_per_min', 'lane_opponent_won', 'lane_opponent_xpm', 'lane_partner_assists_per_min', 'lane_partner_coverage', 'lane_partner_deaths_per_min', 'lane_partner_gpm', 'lane_partner_kills_per_min', 'lane_partner_won', 'lane_partner_xpm', 'opponent_allowed_assists', 'opponent_allowed_deaths', 'opponent_allowed_kills', 'opponent_duration', 'opponent_opponent_kills', 'opponent_role_sample', 'opponent_team_kills', 'opponent_won', 'player_assist_share', 'player_assists', 'player_assists_per_min', 'player_damage', 'player_death_share', 'player_deaths', 'player_deaths_per_min', 'player_duration', 'player_gpm', 'player_kill_participation', 'player_kill_share', 'player_kills', 'player_kills_per_min', 'player_lane_observed_maps', 'player_opponent_kills', 'player_team_kills', 'player_won', 'player_xpm', 'recent_assists', 'recent_deaths', 'recent_kills', 'role', 'role_assist_share', 'role_assists', 'role_assists_per_min', 'role_damage', 'role_death_share', 'role_deaths', 'role_deaths_per_min', 'role_duration', 'role_gpm', 'role_kill_participation', 'role_kill_share', 'role_kills', 'role_kills_per_min', 'role_opponent_kills', 'role_team_kills', 'role_won', 'role_xpm', 'same_role_opponent_assists_per_min', 'same_role_opponent_coverage', 'same_role_opponent_deaths_per_min', 'same_role_opponent_gpm', 'same_role_opponent_kills_per_min', 'same_role_opponent_won', 'same_role_opponent_xpm', 'sample_maps', 'team_duration', 'team_opponent_kills', 'team_team_kills', 'team_won']
ART = {'id': 'art-load', 'version': 'dota-lane-2', 'keys': KEYS, 'median': [1.0] * len(KEYS), 'scale': [2.0] * len(KEYS),
       'coefficients': [[1.7, 1.2, 1.5]] + [[0.02 * ((i % 5) - 2), 0.01, 0.0] for i in range(len(KEYS))] + [[0.0, 0.0, 0.0]] * len(KEYS),
       'trained_through': '2026-11-01T00:00:00+00:00', 'training_series': []}
INDEXED = 400                   # revisions in the two-day window (the review's ~400-revision measurement)
MV = 'dota-lane-2+loadtest'


@pytest.fixture
def big_queue(monkeypatch):
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def body_for(rec, made_at, bump=0.0):
    vals = {k: 1.0 + (i % 7) * 0.5 + bump for i, k in enumerate(KEYS)}
    base = sum(est._means(ART, vals)[c] for c in (0,)) * 2
    p_over = 0.55 + bump / 100
    ident = {'platform': rec['offer']['platform'], 'offer_id': rec['offer']['offer_id'], 'offer_key': rec['offer']['offer_id'],
             'revision': rec['offer']['revision'], 'player_id': rec['player']['id'], 'platform_player_key': rec['player']['id'],
             'event_id': rec['event']['id'], 'stat': rec['market']['stat'], 'scope': rec['market']['period'],
             'line': rec['offer']['line'], 'model_version': MV, 'artifact_id': ART['id']}
    doc = {'kind': 'dota_prematch_forecast_v1', 'identity': ident, 'identity_key': w.cap.digest(ident), 'made_at': made_at,
           'start_utc': rec['event']['start_utc'], 'offered_sides': [s for s in ('over', 'under') if rec['offer'][s]['offered']],
           'p_over': p_over, 'p_under': 1 - p_over - 0.0, 'p_push': 0.0, 'p_void': 0.04, 'projection': base, 'median': round(base),
           'range80': [round(base) - 4, round(base) + 4], 'base_projection': base, 'inputs': {'values': vals},
           'inputs_digest': w.cap.digest([vals, made_at]), 'provenance': {'not_consumed': list(w.NOT_CONSUMED)},
           'dltv': {'series_id': 1, 'player_id': 1}}
    doc['id'] = w.cap.digest(doc)
    return doc


@pytest.mark.parametrize('owner_on', [False, True], ids=['estimates', 'owner-letters'])
def test_700_members_with_estimates_and_a_refreshing_journal(big_queue, env, monkeypatch, tmp_path, owner_on):
    # owner-letters (dota-grades-on-1211): SCOUT_DOTA_GRADES_OWNER_ON = the cohort, every kills card carries the shared policy's letter
    monkeypatch.setenv("SCOUT_DOTA_ENABLED", "1")
    monkeypatch.setenv("SCOUT_DOTA_CARD_DATA", "1")
    monkeypatch.setenv("SCOUT_DOTA_FORECAST_SHOW", "1")
    monkeypatch.setenv("DOTA_FORECAST_DIR", str(tmp_path / "forecast"))
    monkeypatch.setenv("DOTA_RELEASE_DIR", str(tmp_path / "release"))
    monkeypatch.delenv("SCOUT_DOTA_UD", raising=False)
    if owner_on:
        monkeypatch.setenv("SCOUT_DOTA_GRADES_OWNER_ON", MV)
    else:
        monkeypatch.delenv("SCOUT_DOTA_GRADES_OWNER_ON", raising=False)
    monkeypatch.setattr(est, "CHECK_S", 0.5)
    import dota_pp_direct
    monkeypatch.setattr(dota_pp_direct, "enabled", lambda: False)
    doc = feed()
    monkeypatch.setattr(dota_history, "board", lambda max_age=0: (json.loads(json.dumps(doc)), datetime.now(timezone.utc).isoformat()))
    monkeypatch.setattr(dota_history, "read", lambda rows: {})
    monkeypatch.setattr(du, "_fetch", lambda: shifted())
    # the journal the worker would write, for every Underdog kills offer on today's sample
    now = time.time()
    ud = [r for r in wd.ud_normalize(du.parse(shifted(), now), du.stamp(now)) if 'Kills' in r['market']['stat']]
    assert len(ud) > 100
    # The historical board includes one account with an explicit roster
    # binding. The simulated worker writes DLTV player 1 for everybody
    # and the history stub supplies no proof. That player's offer must
    # stay on the board without a grade even during a journal refresh.
    all_ids = {r["offer"]["offer_id"] for r in ud}
    held_id, = [r["offer"]["offer_id"] for r in ud if r["player"]["id"] == "ud-b6ce54f4-4ae2-417d-a1fb-813e1a92bf03"]
    expected = all_ids - {held_id}
    assert len(all_ids) == len(ud) and len(expected) > 100
    con = w.forecasts_db()
    with con:
        con.execute('INSERT INTO models VALUES(?,?,?,?)', (ART['id'], MV, '2026-12-03T00:00:00+00:00', json.dumps({'artifact': ART})))
    made = datetime.now(timezone.utc) - timedelta(minutes=30)
    for r in ud:
        assert w.write_forecast(con, body_for(r, made.isoformat()), now=time.time()) == 'written'
    for i in range(INDEXED - len(ud)):                         # older revisions of the same offers: indexed, never on the board
        r = ud[i % len(ud)]
        old = {**r, 'offer': {**r['offer'], 'revision': f'old-{i}'}}
        assert w.write_forecast(con, body_for(old, made.isoformat()), now=time.time()) == 'written'
    con.close()
    # es-stale-1211: the worker's last successful pass (a real pass writes it beside the journal) - estimates are handed out only
    # while it is within esports_stale.DOTA_PASS_MAX_AGE_S
    ok = datetime.now(timezone.utc).isoformat()
    w._write_json(w.cap.journal_dir() / 'pass_status.json', {'started_at': ok, 'finished_at': ok, 'ok_at': ok})
    # who opens the journal: only the loader thread
    opened = []
    real_connect = sqlite3.connect

    def spy(path, *a, **k):
        if 'forecasts.db' in str(path):                        # any mode: a plain (read-write) open on a member path counts too
            opened.append(threading.current_thread().name)
        return real_connect(path, *a, **k)
    monkeypatch.setattr(sqlite3, "connect", spy)
    wd.reset()
    for _ in range(3):                                         # warm: Underdog board, then the first estimate load
        server._RESULTS.clear()
        st, b = _get(env.port, "board?sport=dota")
        for t in threading.enumerate():
            if t.name.startswith(("dota-underdog", "dota-estimates")):
                t.join(20)
    server._RESULTS.clear()
    st, b = _get(env.port, "board?sport=dota")
    recs = json.loads(b)["records"]
    shown = [r for r in recs if r.get("dota_estimate")]
    assert st == 200 and len(shown) == len(expected)
    assert {r["offer"]["offer_id"] for r in shown} == expected
    held, = [r for r in recs if r["offer"]["offer_id"] == held_id]
    assert not held.get("dota_estimate") and not held["scout"]["grade"] and not held["scout"]["units"]
    assert all(set(r["dota_estimate"]["chances"]) == {"over"} for r in shown)      # Over-only lines: the Over only
    if owner_on:                                               # lettered: the shared policy's side and letter on every estimate row
        assert all(r["scout"]["side"] == "over" and r["scout"]["grade"] for r in shown)
        assert all(r["scout"]["grade"] is None for r in recs if not r.get("dota_estimate"))
    else:
        assert all(r["scout"]["side"] is None and r["scout"]["grade"] is None and r["slip_ok"] is False for r in recs)
    kills = [r for r in shown][:3]
    fantasy = next(r for r in recs if "Fantasy" in r["market"]["stat"])
    paths = ["board?sport=dota"] + [f"line?sport=dota&book=underdog&id={r['offer']['offer_id']}" for r in kills + [fantasy, held]]
    stop = threading.Event()
    writes = [0]

    def swing():
        while not stop.is_set():
            server._RESULTS.clear()
            time.sleep(0.1)

    def writer():                                              # the worker keeps appending new forecasts (changed inputs)
        c = w.forecasts_db()
        k = 0
        try:
            while not stop.is_set():
                k += 1
                r = ud[k % len(ud)]
                m = (datetime.now(timezone.utc) - timedelta(minutes=29) + timedelta(seconds=k)).isoformat()
                if w.write_forecast(c, body_for(r, m, bump=k % 3 * 0.1), now=time.time() + 4000 * k) == 'written':
                    writes[0] += 1
                time.sleep(0.5)
        finally:
            c.close()

    refused = []

    def member(i):
        out = []
        h = http.client.HTTPConnection("127.0.0.1", env.port, timeout=120)
        try:
            # Windows may briefly refuse loopback sockets during the initial
            # 700-way connect burst. Count refusals separately. Never retry
            # a sent request, an HTTP response, or a server-side error.
            for attempt in range(6):
                try:
                    h.connect()
                    break
                except ConnectionRefusedError as exc:
                    if getattr(exc, "winerror", None) != 10061 or attempt == 5:
                        raise
                    refused.append(i)
                    time.sleep(0.25 * (attempt + 1))
            for p in paths:
                h.request("GET", API + p, headers={"Cookie": f"{whop_auth.COOKIE}=good-m{i}", "Accept-Encoding": "identity"})
                x = h.getresponse()
                body = x.read()
                ok = x.status
                if x.status == 200 and p.startswith("board"):
                    # a byte count, not a parse: 700 client threads parsing the whole board would starve the server's accept loop
                    ok = 200 if body.count(b'"dota_estimate"') == len(expected) and held_id.encode() in body else 598
                elif x.status == 200 and p.startswith("line"):
                    d = json.loads(body)
                    e = (d.get("dota") or {}).get("estimate")
                    if d["record"]["offer"]["offer_id"] == held_id:
                        ok = 200 if not e and not d["record"]["scout"]["grade"] and not d["record"]["scout"]["units"] else 596
                    elif "Fantasy" in d["record"]["market"]["stat"]:
                        ok = 200 if e is None and "dota" not in d else 597
                    else:
                        ok = 200 if e and set(e["chances"]) == {"over"} and (e["letter"] is not None) == owner_on else 599
                out.append(ok)
        finally:
            h.close()
        return out
    opened.clear()
    threads = [threading.Thread(target=swing, daemon=True), threading.Thread(target=writer, daemon=True, name='journal-writer')]
    t1 = time.time()
    for t in threads:
        t.start()
    codes = []
    try:
        with ThreadPoolExecutor(max_workers=700) as ex:
            for out in ex.map(member, range(700)):
                codes.extend(out)
    finally:
        stop.set()
        for t in threads:
            t.join(5)
    took = time.time() - t1
    loads = opened.count('dota-estimates')
    print(f"\nload700 dota estimates: {dict((k, codes.count(k)) for k in set(codes))} offers {len(ud)} journal writes {writes[0]} "
          f"journal loads {loads} took {took:.1f}s")
    print(f"Pre-request loopback refusals {len(refused)}, members affected {len(set(refused))}")
    assert len(codes) == 700 * len(paths)
    assert set(codes) == {200}, {k: codes.count(k) for k in set(codes)}
    assert writes[0] > 0 and loads >= 1                         # the journal did change and was re-read during the run
    assert set(opened) <= {"dota-estimates", "journal-writer"}, set(opened)   # never a member request thread, never the board build
    st_est = est.status()
    assert st_est['indexed'] >= INDEXED, st_est                # the full window was indexed under load
    assert st_est['stats']['reasons_computed'] <= writes[0] + 5, st_est   # a reload computes only the new forecasts' reasons
    assert loads <= took / est.CHECK_S + 3, (loads, took)       # at most one load per check interval
    assert took < 55, took
    workspace_api.reset()


def _get(port, path, user="owner"):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    c.request("GET", API + path, headers={"Cookie": f"{whop_auth.COOKIE}=good-{user}"})
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, body


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
