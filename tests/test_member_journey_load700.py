"""Load coverage 2026-12-03 (Codex decision G): 700 concurrent member JOURNEYS on the esports process, through the real
server.Handler on a running ThreadingHTTPServer (the in-process server tests/test_workspace_all_sports.py builds: real
workspace routes, the real sports hook and token path to a stub sports service, whop_auth stubbed to signed-in members).

Each member, on one kept-alive connection (a browser tab), with its own cookie:
  me -> NBA board -> NFL board -> NBA whole-line card -> NBA n4s-1 card -> NFL cf-1 card -> NBA Record -> NFL Record
  -> Auto-build generate (NBA + NFL legs; the band table reads every research sport's record, tennis included)
  -> POST recheck of an NBA pair -> POST track of that pair -> My Picks (mine).

The rows are the ones the pending / just-landed repairs touch:
  - NFL cf-1 (PR #109, on main since aace19f1): a quote Sports showed as Lean because the stat's calibration has no fitted
    parameters (x.cr): Lean, no stake ("Stakes remain 0."), no chance band on the card, no calibration named.
  - NBA whole line with a push chance (pb-1) and an NBA half line with no positive edge (n4s-1) (PR #110,
    claude/nba-n4-push-1203, NOT on main): on main they are ordinary lettered / Lean rows; once #110 lands the same
    requests must carry scout.no_stake, units 0 and (whole line) p_side_no_push / the card's chance_rule. Those
    assertions switch on by themselves when workspace_sports.NO_STAKE_TEXT exists (printed: which mode ran).
  - Auto-build's band table (workspace_api._slip_table -> workspace_sports.results for NBA / NFL, workspace_expansion.record
    -> /api/sports/expansion/record for soccer / tennis; the tennis record repair changes what that route returns).

Asserted: every answer 200 (a refused connect is retried client-side: Windows WinError 10061 when the accept backlog is
momentarily full - the server never saw it); one shared build per board / card / Record / band table / generate option
set per window (never one per member); the sports service sees bounded reads; every member's track lands once; the whole
crowd inside the bound the other load700 suites use (150 s). Fixture upstreams only (no network). Every name, id, line and
chance is a TEST FIXTURE."""
import gzip
import http.client
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import server
import whop_auth
import workspace_api
import workspace_expansion
import workspace_sports
from tests.test_workspace_all_sports import env, API  # noqa: F401
from tests.workspace_other_fixture import forecast, leg, market, nfl_board, nba_board, quote

N = 700
POST110 = hasattr(workspace_sports, "NO_STAKE_TEXT")       # PR #110 (n4s-1 / pb-1) merged into this tree

# PR #110's x literals (tests/test_n4_split_push_hub_1203.py on claude/nba-n4-push-1203; board_view.quote_x gives them)
X_N4 = {"c": 2, "cw": ["Grader chance >= 55%", "Grader chance >= 60%", "market prices the lean side at least as high (max 2)"],
        "e": -2.0, "g": -2.0, "gp": "sports-gp-1", "gr": "Lean", "ln": "over", "n": 3, "n4": "n4s-1", "pe": False,
        "pl": 0.6, "s": -402.0, "v": "cf-2"}             # Over 0.60 vs market 0.62 (half line): no positive edge
X_PB = {"c": 1, "cw": ["no market chance at this line"], "gp": "sports-gp-1", "gr": "C", "ln": "over", "n": 0, "n4": "n4s-1",
        "pb": True, "pl": 0.52, "pp": 0.05, "v": "cf-2"}   # whole line 0.52 / 0.43 / 0.05: C only if no push (0.547)
# PR #109's cf-1 literals (tests/test_cal_fit_provenance_stake_1203.py on main)
X_CF1 = {"v": "cf-2", "ln": "under", "pl": 0.7, "gr": "Lean", "gr0": "A", "gp": "sports-gp-1", "cr": "cf-1",
         "cfb": "identity-fallback:diverged",
         "mw": "Shown as Lean: this stat's calibration has no fitted parameters, so the chance shown is the model estimate"}
CA_CF1 = {"po": 0.30, "pu": 0.70, "pp": 0.0, "raw": [0.30, 0.70, 0.0], "v": "cal-mi-1:abc", "mode": "S", "src": "file",
          "f": "fc-dddddddd00000001", "calfb": "identity-fallback:diverged"}
# the tennis record the sports service would answer (expansion_settle.record shape)
TENNIS_RECORD = {"sport": "tennis", "forecasts": 40, "bands": [
    {"name": "50-55%", "wins": 6, "losses": 5, "pushes": 0, "printed": 0.527},
    {"name": "55-60%", "wins": 7, "losses": 6, "pushes": 1, "printed": 0.574},
    {"name": "60-65%", "wins": 5, "losses": 4, "pushes": 0, "printed": 0.621},
    {"name": "65%+", "wins": 4, "losses": 3, "pushes": 0, "printed": 0.701}]}
GEN = "generate?platform=underdog&type=standard&picks=2&slips=4&sports=nba,nfl"


@pytest.fixture
def big_queue(monkeypatch):
    """As the running server sets it (server.py __main__): hundreds of connections may wait to be accepted."""
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def _boards():
    """main's NBA / NFL fixture boards plus the three rows the repairs touch."""
    nba, nba_view = nba_board()
    whole = market("nba", "nba:espn:2", "nba:player:espn:305", "Wade Whole", "F", "CHI", "nba:team:espn:CHI", "points", [
        quote("underdog", "ud:w1", 20.0, "fc-aaaaaaaa00000008", mult=[1.0, 1.0], x=dict(X_PB))])
    n4 = market("nba", "nba:espn:2", "nba:player:espn:306", "Nate Four", "G", "MIA", "nba:team:espn:MIA", "points", [
        quote("prizepicks", "pp:n4", 20.5, "fc-aaaaaaaa00000009", x=dict(X_N4))],
        mk={"l": 20.5, "hp": "prizepicks", "c": {"po": 0.62, "pu": 0.38, "pp": 0.0, "n": 3, "used": ["fanduel"]}, "bk": [], "at": {}})
    plain = market("nba", "nba:espn:1", "nba:player:espn:307", "Gus Grade", "F", "NYK", "nba:team:espn:NYK", "rebounds", [
        quote("underdog", "ud:g1", 7.5, "fc-aaaaaaaa0000000a", mult=[1.0, 1.0],
              x={"v": "cf-2", "ln": "over", "pl": 0.61, "gr": "A", "gp": "sports-gp-1", "pe": True, "e": 4.0, "g": 4.0})])
    nba["markets"] += [whole, n4, plain]                    # plain: an ordinary staked A, so Auto-build has legs either way
    nba["fc"]["fc-aaaaaaaa0000000a"] = forecast(0.61, 0.39, 8.6, line=7.5)
    nba["fc"]["fc-aaaaaaaa00000008"] = forecast(0.52, 0.43, 20.4, pp=0.05, line=20.0)
    nba["fc"]["fc-aaaaaaaa00000009"] = forecast(0.60, 0.40, 22.0, line=20.5)
    nfl, nfl_view = nfl_board()
    cf1 = market("nfl", "nfl:espn:1", "nfl:player:espn:403", "Cal Fallback", "QB", "KC", "nfl:team:espn:KC", "pass_yds", [
        quote("underdog", "ud:cf1", 24.5, "fc-dddddddd00000001", mult=[1.0, 1.0], x=dict(X_CF1), ca=dict(CA_CF1))])
    nfl["markets"].append(cf1)
    nfl["fc"]["fc-dddddddd00000001"] = forecast(0.30, 0.70, 60.6, line=24.5)
    return {"nba": (nba, nba_view), "nfl": (nfl, nfl_view)}


def _send(port, conn, method, path, cookie, body=None, tries=8):
    """One request on the member's kept-alive connection; a refused or dropped connect is retried on a fresh one (the client OS
    refused before the server saw it). -> (status, decoded JSON or None, connection to keep using)."""
    for k in range(tries):
        try:
            if conn is None:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
            h = {"Cookie": cookie, "Accept-Encoding": "gzip"}
            if body is not None:
                h["Content-Type"] = "application/json"
            conn.request(method, API + path, body=body, headers=h)
            r = conn.getresponse()
            raw = r.read()
            if r.getheader("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            try:
                doc = json.loads(raw) if raw else None
            except ValueError:
                doc = None
            return r.status, doc, conn
        except (ConnectionRefusedError, ConnectionResetError, http.client.RemoteDisconnected):
            if conn is not None:
                conn.close()
            conn = None
            if k == tries - 1:
                raise
            time.sleep(min(2.0, 0.25 * (k + 1)))
    raise AssertionError("unreachable")


def _one(env, path, user="owner"):
    st, doc, c = _send(env.port, None, "GET", path, f"{whop_auth.COOKIE}=good-{user}")
    c.close()
    return st, doc


def test_700_member_journeys_on_the_repaired_sports_paths(big_queue, env, monkeypatch):
    for f in ("SCOUT_UPGRADE", "SPORTS_UI", "SCOUT_WORKSPACE_V2", "SCOUT_TENNIS_ENABLED", "SCOUT_SOCCER_ENABLED"):
        monkeypatch.setenv(f, "1")
    monkeypatch.delenv("SCOUT_UNITS_ALL", raising=False)       # live default: ua-1 stakes on
    env.sports.boards.update(_boards())
    workspace_api.reset(); workspace_sports.reset(); workspace_expansion.reset()
    workspace_api._LAST_BANDS.clear()
    lock = threading.Lock()
    reads = {"record": {}, "board_exp": 0}
    original = workspace_sports.call

    def call(srv, path, query=None, **kw):
        if path == "/api/sports/expansion/record":             # Auto-build's soccer / tennis band read (stub sports service has none)
            sp = (query or {}).get("sport")
            with lock:
                reads["record"][sp] = reads["record"].get(sp, 0) + 1
            time.sleep(0.05)                                    # a real round trip: concurrent members must share it
            return (dict(TENNIS_RECORD) if sp == "tennis" else {"sport": sp, "forecasts": 0, "bands": []}), None
        return original(srv, path, query, **kw)
    monkeypatch.setattr(workspace_sports, "call", call)

    # one owner pass first: the fixture rows exist and say what each repair says (a load test that never reached them is vacuous)
    st, nba = _one(env, "board?sport=nba")
    st2, nfl = _one(env, "board?sport=nfl")
    assert st == 200 and st2 == 200, (nba, nfl)
    nba_by = {(r["player"]["name"], r["offer"]["platform"]): r for r in nba["records"]}
    nfl_by = {(r["player"]["name"], r["offer"]["platform"]): r for r in nfl["records"]}
    whole, n4, cf1 = nba_by[("Wade Whole", "underdog")], nba_by[("Nate Four", "prizepicks")], nfl_by[("Cal Fallback", "underdog")]
    assert whole["offer"]["line"] == 20.0 and whole["scout"]["p_push"] == 0.05 and whole["scout"]["side"] == "over"
    s = cf1["scout"]                                            # #109 cf-1 (main): Lean, side + chance kept, no stake
    assert s["side"] == "under" and s["p_side"] == 0.7 and s["grade"] == "Lean"
    assert s["units"] == 0 and s["stake_reason"] == "Stakes remain 0." and "units_model" not in s
    if POST110:                                                 # #110: the 0U sides and the whole line's no-push chance
        assert whole["scout"]["no_stake"] == "push_basis" and whole["scout"]["units"] == 0
        assert whole["scout"]["p_side_no_push"] == round(0.52 / 0.95, 4)
        assert n4["scout"]["no_stake"] == "no_edge" and n4["scout"]["units"] == 0
    else:                                                       # main: ordinary ua-1 stakes (C 0.5U, Lean 0.5U)
        assert "no_stake" not in whole["scout"] and whole["scout"]["grade"] == "C" and whole["scout"]["units"] == 0.5
        assert "no_stake" not in n4["scout"] and n4["scout"]["grade"] == "Lean"
    cards = {"whole": f"line?sport=nba&book=underdog&id={whole['offer']['offer_id']}",
             "n4": f"line?sport=nba&book=prizepicks&id={n4['offer']['offer_id']}",
             "cf1": f"line?sport=nfl&book=underdog&id={cf1['offer']['offer_id']}"}
    for k, p in cards.items():
        st, doc = _one(env, p)
        assert st == 200 and doc["record"]["offer"]["offer_id"] in p, (k, st, doc)
    pair = [leg(nba_by[("Karl Anders", "underdog")], "under"), leg(nba_by[("Reed Lean", "underdog")], "over")]

    # cold again: every shared answer is rebuilt under the crowd
    workspace_api.reset(); workspace_sports.reset(); workspace_expansion.reset()
    workspace_api._LAST_BANDS.clear()
    server._RESULTS.clear()
    env.sports.calls.clear()
    reads["record"].clear()
    builds, lines, gens = {}, {}, {}
    real_build, real_line, real_gen = workspace_sports._build, workspace_sports.line_doc, workspace_api._generate

    def counted_build(srv, lg):
        with lock:
            builds[lg] = builds.get(lg, 0) + 1
        time.sleep(0.05)
        return real_build(srv, lg)

    def counted_line(srv, lg, book, rid):
        with lock:
            lines[(lg, rid)] = lines.get((lg, rid), 0) + 1
        return real_line(srv, lg, book, rid)

    def counted_gen(srv, o):
        k = (o["platform"], o["entry_type"], o["size"], o["count"], o["sports"])
        with lock:
            gens[k] = gens.get(k, 0) + 1
        time.sleep(0.05)
        return real_gen(srv, o)
    monkeypatch.setattr(workspace_sports, "_build", counted_build)
    monkeypatch.setattr(workspace_sports, "line_doc", counted_line)
    monkeypatch.setattr(workspace_api, "_generate", counted_gen)
    route = ["me", "board?sport=nba", "board?sport=nfl", cards["whole"], cards["n4"], cards["cf1"],
             "results?sport=nba", "results?sport=nfl", GEN]

    def member(i):
        cookie = f"{whop_auth.COOKIE}=good-m{i}"
        conn, out, keep = None, [], {}
        t0 = time.time()
        try:
            for p in route:
                st, doc, conn = _send(env.port, conn, "GET", p, cookie)
                out.append((p, st))
                if i % 100 == 0 and st == 200:
                    keep[p] = doc
            body = json.dumps({"idem": f"jr-chk-{i:05d}-aaaa", "legs": pair, "entry_types": {}}).encode()
            st, doc, conn = _send(env.port, conn, "POST", "recheck", cookie, body)
            out.append(("recheck", st))
            body = json.dumps({"idem": f"jr-trk-{i:05d}-aaaa", "entry_key": "underdog", "entry_type": "standard", "legs": pair}).encode()
            st, doc, conn = _send(env.port, conn, "POST", "track", cookie, body)
            out.append(("track", st))
            if st != 200:
                keep["track"] = doc
            st, doc, conn = _send(env.port, conn, "GET", "mine", cookie)
            out.append(("mine", st))
            if st == 200:
                keep["mine_n"] = len(doc.get("entries") or doc.get("slips") or [])
        finally:
            if conn is not None:
                conn.close()
        return out, keep, time.time() - t0
    t0 = time.time()
    codes, kept, lat = [], [], []
    with ThreadPoolExecutor(max_workers=N) as ex:
        for out, keep, took_i in ex.map(member, range(N)):
            codes.extend(out)
            kept.append(keep)
            lat.append(took_i)
    took = time.time() - t0
    lat.sort()
    by_route = {}
    for p, st in codes:
        by_route.setdefault(p.split("&id=")[0], {}).setdefault(st, 0)
        by_route[p.split("&id=")[0]][st] += 1
    print(f"\nload700 journeys ({'with #110' if POST110 else 'main, #110 assertions off'}): {took:.1f} s; member journey "
          f"p50 {lat[N // 2]:.1f} s p95 {lat[int(N * .95)]:.1f} s max {lat[-1]:.1f} s; builds {builds}; cards {lines}; "
          f"generate {gens}; sports calls {env.sports.calls}; expansion record reads {reads['record']}")
    bad = {p: c for p, c in by_route.items() if set(c) != {200}}
    assert not bad, (bad, [k.get("track") for k in kept if "track" in k][:2])
    assert len(codes) == N * (len(route) + 3)
    # one shared build per window (single flight), never one per member; a slow runner whose crowd outlasts a 20 s board window
    # may rebuild once per extra window (BOARD_TTL / GEN_TTL 20 s, the card's LINE_TTL 15 s)
    win = 2 + int(took // min(workspace_sports.BOARD_TTL, workspace_api.GEN_TTL))
    card_win = 2 + int(took // workspace_api.LINE_TTL)
    assert set(builds) == {"nba", "nfl"} and max(builds.values()) <= win, (builds, took)
    assert len(lines) == 3 and max(lines.values()) <= card_win, (lines, took)  # each card built once, then shared
    assert len(gens) == 1 and max(gens.values()) <= win, (gens, took)     # one generate build for the option set
    calls = env.sports.calls
    assert calls.get("/api/sports/results/public", 0) <= 2, calls        # Record + Auto-build bands share one read
    assert calls.get("/api/sports/board", 0) <= 2 * 3 * win, calls         # 2 leagues x 3 parts per board build
    assert calls.get("/api/sports/history", 0) <= 3 * card_win and calls.get("/api/sports/player", 0) <= 3 * card_win, calls   # 3 card players
    assert set(reads["record"]) <= {"soccer", "tennis"} and all(n <= 2 for n in reads["record"].values()), reads
    # every member's own track landed once
    with workspace_api.store().reader() as con:
        assert tuple(con.execute("SELECT COUNT(*), COUNT(DISTINCT member) FROM slips").fetchone()) == (N, N)
        assert con.execute("SELECT COUNT(*) FROM receipts").fetchone()[0] == 2 * N
    # the band table the crowd built carries every research sport's settled record (tennis via expansion/record)
    table = workspace_api._slip_table(server)
    bands = (table or {}).get("sport_bands") or {}
    assert {"nba", "nfl", "tennis"} <= set(bands), bands
    assert {b["name"] for b in bands["tennis"]} == {"50-55%", "55-60%", "60-65%", "65%+"}
    # what members read is the same answer for everyone and says what the repairs say
    assert all(k.get("mine_n") == 1 for k in kept), [k.get("mine_n") for k in kept][:5]     # My Picks: the member's own slip only
    docs = [k for k in kept if "me" in k]
    assert len(docs) == N // 100
    for k in docs:
        g = k[cards["cf1"]]["grade_inputs"]                             # #109 cf-1 card: no chance band for this Lean
        assert g["lean"] == "Lean Under" and "letter" not in g
        assert "upper" not in g["letter_rule"] and "lower" not in g["letter_rule"]
        assert k[cards["cf1"]]["record"]["scout"]["units"] == 0
        rec = {(r["player"]["name"], r["offer"]["platform"]): r for r in k["board?sport=nfl"]["records"]}
        assert rec[("Cal Fallback", "underdog")]["scout"]["stake_reason"] == "Stakes remain 0."
        gen = k[GEN]
        legs_ = [l for sl in gen["slips"] for l in sl["legs"]]
        assert gen["slips"] and all(cf1["offer"]["offer_id"] != l.get("row_id") for l in legs_)   # cf-1 Lean: never a leg
        if POST110:
            wg = k[cards["whole"]]["grade_inputs"]
            assert wg.get("chance_rule") == f"{0.52 / 0.95:.1%} if no push (push {0.05:.1%})", wg
            assert wg["letter_rule"].get("basis") == "no_push"
            assert "upper" not in k[cards["n4"]]["grade_inputs"]["letter_rule"]
            assert not {whole["offer"]["offer_id"], n4["offer"]["offer_id"]} & {l.get("row_id") for l in legs_}   # 0U: never a leg
        assert k["results?sport=nba"]["sport"] == "nba" and k["results?sport=nfl"]["totals"]["picks"] == 116
    assert len({json.dumps(k[cards["cf1"]], sort_keys=True) for k in docs}) == 1
    assert took < 150, took
