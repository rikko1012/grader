"""Load coverage 2026-12-03 (Codex decision G): 700 concurrent member JOURNEYS on the esports process, through the real
server.Handler on a running ThreadingHTTPServer (the in-process server tests/test_workspace_all_sports.py builds: real
workspace routes, the real sports hook and token path to a stub sports service, whop_auth stubbed to signed-in members).

Each member, on one kept-alive connection (a browser tab), with its own cookie:
  me -> NBA board -> NFL board -> NBA whole-line card -> NBA n4s-1 card -> NFL cf-1 card -> NBA staked-A card
  -> NBA lettered whole-line card -> NBA Record -> NFL Record
  -> Auto-build generate (the band table reads every research sport's record, tennis included)
  -> POST recheck of a pair -> POST track of that pair -> My Picks (mine).
Every COHORT-th member's pair holds the NFL cf-1 row (beside another NFL leg); everyone else tracks an NBA pair.

The rows are the ones the pending / just-landed repairs touch:
  - NFL cf-1 (PR #109, on main since aace19f1): a quote Sports showed as Lean because the stat's calibration has no fitted
    parameters (x.cr): Lean, no stake ("Stakes remain 0."), no chance band on the card, no calibration named, never in
    Auto-build's pool, and its receipt freezes the side / Lean / 0U / chance the member was shown.
  - NBA whole line with a push chance (pb-2) and an NBA half line with no positive edge (n4s-1) (PR #110,
    claude/nba-n4-push-1203 @ b068b707, NOT on main). On main both are ordinary Leans on the unconditional chance. Once
    #110 lands (workspace_sports.PBASIS_EXCL exists) the same requests must carry Codex decision A's single basis: the
    whole line's record says chance_basis excl_push with scout.shown "Chance excluding pushes" (0.5474, push 0.05) and
    the raw P(win) 0.52 kept, Lean, 0U, no_stake push_basis; its card prints the chance excluding pushes with the push
    chance beside it and no band; the n4s-1 row is 0U no_edge with no band; neither is ever in Auto-build's pool.
  - Auto-build's band table (workspace_api._slip_table -> workspace_sports.results for NBA / NFL, workspace_expansion.record
    -> /api/sports/expansion/record for soccer / tennis), with the tennis record in the repaired shape (Codex F: unique-prop
    band counts plus quote counts); the table must rank on the unique-prop counts.

Asserted: every answer 200 (a refused connect is retried client-side: Windows WinError 10061 when the accept backlog is
momentarily full - the server never saw it); one shared build per board / card / Record / band table / generate option
set per window (never one per member); the sports service's board / history / player / results / pick-check reads are
bounded per window; Auto-build's pool (not only the legs a batch happened to pick) never holds a 0U row, beside an
eligible control row; no card shows a letter beside a chance outside its band (two lettered cards are in the route, one a
whole line read excluding pushes on #110); every member's track lands once; the whole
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
POST110 = hasattr(workspace_sports, "PBASIS_EXCL")        # PR #110 (n4s-1 + pb-2 probability basis) merged into this tree

# PR #110's x literals as board_view.quote_x gives them on its pb-2 head (tests/test_n4_split_push_hub_1203.py on
# claude/nba-n4-push-1203 @ b068b707; sports/tests/test_n4_split_push_1203.py pins them against quote_x). main's
# board_view never writes pbasis / pd / plo / pb / n4 and main's workspace_sports reads none of them, so on main both are
# ordinary Leans read on the unconditional chance (0.60 half line; 0.52 whole line, below the C band: Lean, never a C).
X_N4 = {"c": 2, "cw": ["Grader chance >= 55%", "Grader chance >= 60%", "market prices the lean side at least as high (max 2)"],
        "e": -2.0, "g": -2.0, "gp": "sports-gp-1", "gr": "Lean", "ln": "over", "n": 3, "n4": "n4s-1", "pe": False,
        "pbasis": "incl_push", "pl": 0.6, "s": -402.0, "v": "cf-2"}   # Over 0.60 vs market 0.62 (half line): no positive edge
X_PB = {"c": 1, "cw": ["no market chance at this line"], "gp": "sports-gp-1", "gr": "Lean", "gr0": "C", "ln": "over", "n": 0,
        "n4": "n4s-1", "pb": True, "pbasis": "excl_push", "pd": 0.5474, "pl": 0.52, "plo": 0.43, "pp": 0.05, "v": "cf-2",
        "mw": "Shown as Lean: this grade holds only when pushes are excluded"}   # whole line 0.52 / 0.43 / 0.05: C only excl. pushes
# a whole line whose letter holds on both bases (#110 hub test's xa literal): on #110 its card reads the A band on the chance
# excluding pushes (0.6875) and says so (letter_rule.basis excl_push); on main the unconditional 0.66 - either way the letter
# sits inside its own band
X_LET = {"c": 1, "cw": [], "gp": "sports-gp-1", "gr": "A", "ln": "over", "n": 0, "n4": "n4s-1", "pbasis": "excl_push",
         "pd": 0.6875, "pl": 0.66, "plo": 0.30, "pp": 0.04, "v": "cf-2"}
PB_EXCL = round(0.52 / 0.95, 4)                            # the chance excluding pushes the pb-2 record shows (0.5474)
# PR #109's cf-1 literals (tests/test_cal_fit_provenance_stake_1203.py on main)
X_CF1 = {"v": "cf-2", "ln": "under", "pl": 0.7, "gr": "Lean", "gr0": "A", "gp": "sports-gp-1", "cr": "cf-1",
         "cfb": "identity-fallback:diverged",
         "mw": "Shown as Lean: this stat's calibration has no fitted parameters, so the chance shown is the model estimate"}
CA_CF1 = {"po": 0.30, "pu": 0.70, "pp": 0.0, "raw": [0.30, 0.70, 0.0], "v": "cal-mi-1:abc", "mode": "S", "src": "file",
          "f": "fc-dddddddd00000001", "calfb": "identity-fallback:diverged"}
# the tennis record the sports service answers once the tennis repair lands (expansion_settle.record on
# claude/tennis-record-1203 @ 00794510, Codex F): band wins / losses count UNIQUE props, each band also carries its quote
# count, the totals carry both. main's record() answers the same keys minus quotes / basis / corrections, which
# workspace_expansion.record never reads; the band table must rank on the unique-prop counts, never the quote counts.
TENNIS_RECORD = {"sport": "tennis", "forecasts": 40, "quotes": 52, "basis": "unique_prop", "bands": [
    {"name": "50-55%", "wins": 6, "losses": 5, "pushes": 0, "printed": 0.527, "quotes": {"wins": 8, "losses": 7, "pushes": 0}},
    {"name": "55-60%", "wins": 7, "losses": 6, "pushes": 1, "printed": 0.574, "quotes": {"wins": 9, "losses": 8, "pushes": 1}},
    {"name": "60-65%", "wins": 5, "losses": 4, "pushes": 0, "printed": 0.621, "quotes": {"wins": 6, "losses": 5, "pushes": 0}},
    {"name": "65%+", "wins": 4, "losses": 3, "pushes": 0, "printed": 0.701, "quotes": {"wins": 5, "losses": 3, "pushes": 0}}],
    "corrections": {"identity_links": 0, "offer_relinks": 0, "applied": True, "hidden_filter": True,
                    "left_out_hidden": 9, "relinked_rekeyed": 0}}
COHORT = 10                                                 # members 0, 10, 20 ... track the cf-1 pair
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
    lettered = market("nba", "nba:espn:2", "nba:player:espn:308", "Lena Letter", "G", "CHI", "nba:team:espn:CHI", "points", [
        quote("underdog", "ud:l1", 20.0, "fc-aaaaaaaa0000000b", mult=[1.0, 1.0], x=dict(X_LET))])
    nba["markets"] += [whole, n4, plain, lettered]          # plain: an ordinary staked A, so Auto-build has legs either way
    nba["fc"]["fc-aaaaaaaa0000000a"] = forecast(0.61, 0.39, 8.6, line=7.5)
    nba["fc"]["fc-aaaaaaaa00000008"] = forecast(0.52, 0.43, 20.4, pp=0.05, line=20.0)
    nba["fc"]["fc-aaaaaaaa00000009"] = forecast(0.60, 0.40, 22.0, line=20.5)
    nba["fc"]["fc-aaaaaaaa0000000b"] = forecast(0.66, 0.30, 22.0, pp=0.04, line=20.0)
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
    plain_id = nba_by[("Gus Grade", "underdog")]["offer"]["offer_id"]
    let_id = nba_by[("Lena Letter", "underdog")]["offer"]["offer_id"]
    assert whole["offer"]["line"] == 20.0 and whole["scout"]["p_push"] == 0.05 and whole["scout"]["side"] == "over"
    s = cf1["scout"]                                            # #109 cf-1 (main): Lean, side + chance kept, no stake
    assert s["side"] == "under" and s["p_side"] == 0.7 and s["grade"] == "Lean"
    assert s["units"] == 0 and s["stake_reason"] == "Stakes remain 0." and "units_model" not in s
    w = whole["scout"]
    assert w["p_side"] == 0.52                                  # the raw unconditional P(win) stays what EV / break-even read
    if POST110:                                                 # #110 pb-2 (Codex A): one explicit basis, 0U, never staked
        assert w["grade"] == "Lean" and w["units"] == 0 and w["no_stake"] == "push_basis"
        assert w["stake_reason"] == workspace_sports.PB_STAKE_TEXT and "p_side_no_push" not in w
        assert w["chance_basis"] == workspace_sports.PBASIS_EXCL == "excl_push"
        assert w["shown"] == {"basis": "excl_push", "label": "Chance excluding pushes", "p_over": PB_EXCL,
                              "p_under": round(0.43 / 0.95, 4), "p_push": 0.05, "p_side": PB_EXCL}, w
        assert n4["scout"]["no_stake"] == "no_edge" and n4["scout"]["units"] == 0 and n4["scout"]["grade"] == "Lean"
        assert n4["scout"]["chance_basis"] == "incl_push" and "shown" not in n4["scout"]
    else:                                                       # main: both are ordinary Leans on the unconditional chance
        assert w["grade"] == "Lean" and "no_stake" not in w and "shown" not in w    # 0.52 is below the C band: never a C
        assert "no_stake" not in n4["scout"] and n4["scout"]["grade"] == "Lean"
    cards = {"whole": f"line?sport=nba&book=underdog&id={whole['offer']['offer_id']}",
             "n4": f"line?sport=nba&book=prizepicks&id={n4['offer']['offer_id']}",
             "cf1": f"line?sport=nfl&book=underdog&id={cf1['offer']['offer_id']}",
             "plain": f"line?sport=nba&book=underdog&id={plain_id}",          # lettered cards: the band check below
             "lettered": f"line?sport=nba&book=underdog&id={let_id}"}
    for k, p in cards.items():
        st, doc = _one(env, p)
        assert st == 200 and doc["record"]["offer"]["offer_id"] in p, (k, st, doc)
    pair = [leg(nba_by[("Karl Anders", "underdog")], "under"), leg(nba_by[("Reed Lean", "underdog")], "over")]
    # one cohort (every COHORT-th member) tracks the #109 cf-1 row beside another NFL leg: its receipt must freeze what was shown
    pair_cf = [leg(nfl_by[("Dee Route", "underdog")]), leg(cf1, "under")]          # one NFL game, two teams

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
    route = ["me", "board?sport=nba", "board?sport=nfl", *cards.values(),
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
            legs_i = pair_cf if i % COHORT == 0 else pair
            body = json.dumps({"idem": f"jr-chk-{i:05d}-aaaa", "legs": legs_i, "entry_types": {}}).encode()
            st, doc, conn = _send(env.port, conn, "POST", "recheck", cookie, body)
            out.append(("recheck", st))
            body = json.dumps({"idem": f"jr-trk-{i:05d}-aaaa", "entry_key": "underdog", "entry_type": "standard", "legs": legs_i}).encode()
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
    assert not bad, (bad, json.dumps([k.get("track") for k in kept if "track" in k][:1])[:3000])
    assert len(codes) == N * (len(route) + 3)
    # one shared build per window (single flight), never one per member; a slow runner whose crowd outlasts a 20 s board window
    # may rebuild once per extra window (BOARD_TTL / GEN_TTL 20 s, the card's LINE_TTL 15 s)
    win = 2 + int(took // min(workspace_sports.BOARD_TTL, workspace_api.GEN_TTL))
    card_win = 2 + int(took // workspace_api.LINE_TTL)
    assert set(builds) == {"nba", "nfl"} and max(builds.values()) <= win, (builds, took)
    assert len(lines) == len(cards) and max(lines.values()) <= card_win, (lines, took)  # each card built once, then shared
    assert len(gens) == 1 and max(gens.values()) <= win, (gens, took)     # one generate build for the option set
    calls = env.sports.calls
    assert calls.get("/api/sports/results/public", 0) <= 2, calls        # Record + Auto-build bands share one read
    assert calls.get("/api/sports/board", 0) <= 2 * 3 * win, calls         # 2 leagues x 3 parts per board build
    assert calls.get("/api/sports/history", 0) <= len(cards) * card_win, calls       # one card player each
    assert calls.get("/api/sports/player", 0) <= len(cards) * card_win, calls
    assert set(reads["record"]) <= {"soccer", "tennis"} and all(n <= 2 for n in reads["record"].values()), reads
    # every member's own track landed once
    with workspace_api.store().reader() as con:
        assert tuple(con.execute("SELECT COUNT(*), COUNT(DISTINCT member) FROM slips").fetchone()) == (N, N)
        assert con.execute("SELECT COUNT(*) FROM receipts").fetchone()[0] == 2 * N
        cf_rows = con.execute("SELECT side, line, sport, payload FROM receipts WHERE row_id = ?",
                              (str(cf1["offer"]["offer_id"]),)).fetchall()
    # the cf-1 receipts freeze what the member was shown: Grader's side, the Lean, 0U with its reason, the chance on the card
    assert len(cf_rows) == len(range(0, N, COHORT)), len(cf_rows)
    for side_, line_, sport_, pay in cf_rows:
        pay = json.loads(pay)
        assert (side_, line_, sport_) == ("under", 24.5, "nfl"), (side_, line_, sport_)
        assert pay["scout_side"] == "under" and pay["on_side"] is True and pay["displayed_p"] == 0.7, pay
        assert pay["grade"] == "Lean" and pay["units"] == 0 and pay["stake_reason"] == "Stakes remain 0.", pay
    # the sports service's pick check is shared per exact leg for CHECK_TTL s (workspace_sports.live_check): the 700 rechecks
    # and 700 tracks of one 2-leg pair cost a read per leg per window, never one per member
    chk_win = 2 + int(took // workspace_sports.CHECK_TTL)
    n_legs = len({json.dumps(l, sort_keys=True) for l in pair + pair_cf})          # 4 distinct legs across both pairs
    assert calls.get("/api/sports/picks/check", 0) <= n_legs * chk_win, (calls, took)
    # the band table the crowd built carries every research sport's settled record (tennis via expansion/record)
    table = workspace_api._slip_table(server)
    bands = (table or {}).get("sport_bands") or {}
    assert {"nba", "nfl", "tennis"} <= set(bands), bands
    assert {b["name"] for b in bands["tennis"]} == {"50-55%", "55-60%", "60-65%", "65%+"}
    # Codex F: the tennis bands rank on UNIQUE props (one real outcome per prop), never the per-platform quote counts
    assert {b["name"]: b["n"] for b in bands["tennis"]} == {b["name"]: b["wins"] + b["losses"] for b in TENNIS_RECORD["bands"]}
    # Auto-build's POOL (what generate may pick from), not only the legs a batch happened to choose: a 0U row must never be
    # eligible. A control row (Gus Grade, an ordinary staked A) must be in it, so the check can see an eligible row at all.
    pool_ids = {}
    for lg in ("nba", "nfl"):
        got = workspace_api._slip_pool(server, lg, table)
        assert got is not None, lg
        pool_ids[lg] = {(l["book"], l["row_id"]) for l in got[0]}
    assert ("underdog", str(plain_id)) in pool_ids["nba"], pool_ids               # control: an eligible row is seen
    assert ("underdog", str(cf1["offer"]["offer_id"])) not in pool_ids["nfl"], pool_ids  # #109 cf-1 Lean 0U: never eligible
    pb_n4 = {("underdog", str(whole["offer"]["offer_id"])), ("prizepicks", str(n4["offer"]["offer_id"]))}
    if POST110:
        assert not pb_n4 & pool_ids["nba"], pool_ids                                # #110 0U sides: never eligible
    print(f"pool: nba {len(pool_ids['nba'])} legs, nfl {len(pool_ids['nfl'])} legs; pb / n4 rows in the nba pool: "
          f"{sorted(pb_n4 & pool_ids['nba'])}")
    # what members read is the same answer for everyone and says what the repairs say
    assert all(k.get("mine_n") == 1 for k in kept), [k.get("mine_n") for k in kept][:5]     # My Picks: the member's own slip only
    docs = [k for k in kept if "me" in k]
    assert len(docs) == N // 100
    for k in docs:
        g = k[cards["cf1"]]["grade_inputs"]                             # #109 cf-1 card: no chance band for this Lean
        assert g["lean"] == "Lean Under" and "letter" not in g
        assert "upper" not in g["letter_rule"] and "lower" not in g["letter_rule"]
        assert g["model"]["grade_policy"] == "sports-gp-1" and "calibration" not in g["model"], g["model"]   # no calibration named
        assert k[cards["cf1"]]["record"]["scout"]["units"] == 0
        lettered_n = 0
        for c in cards.values():                                        # never a letter beside a chance outside its band
            gi = k[c]["grade_inputs"]
            if "letter" in gi:
                lettered_n += 1
                lr = gi["letter_rule"]
                assert "lower" in lr and lr["lower"] <= gi["chance"] and gi["chance"] < lr.get("upper", 1.01), (c, gi)
        assert lettered_n >= 2, lettered_n                              # the check saw lettered cards (Gus Grade, Lena Letter)
        lg_ = k[cards["lettered"]]["grade_inputs"]
        assert lg_["letter"] == "A", lg_
        if POST110:                                                     # pb-2: the A is read on the chance excluding pushes
            assert lg_["chance"] == 0.6875 and lg_["letter_rule"]["basis"] == "excl_push", lg_
        else:                                                           # main: the unconditional chance, no basis
            assert lg_["chance"] == 0.66 and "basis" not in lg_["letter_rule"], lg_
        rec = {(r["player"]["name"], r["offer"]["platform"]): r for r in k["board?sport=nfl"]["records"]}
        assert rec[("Cal Fallback", "underdog")]["scout"]["stake_reason"] == "Stakes remain 0."
        gen = k[GEN]
        legs_ = [l for sl in gen["slips"] for l in sl["legs"]]
        assert gen["slips"] and all(cf1["offer"]["offer_id"] != l.get("row_id") for l in legs_)   # cf-1 Lean: never a leg
        mk = {(m["sport"], m["stat"]) for m in gen["pool"]["markets"]}
        assert ("nba", "rebounds") in mk and ("nfl", "pass_yds") not in mk, gen["pool"]   # the member's pool: no cf-1 market
        wg, ng = k[cards["whole"]]["grade_inputs"], k[cards["n4"]]["grade_inputs"]
        if POST110:                                                     # pb-2 card: the chance the letter reads, labelled
            assert wg["chance"] == PB_EXCL and "letter" not in wg and wg["lean"] == "Lean Over", wg
            assert wg["chance_rule"] == "Chance excluding pushes (push 5.0%)", wg
            assert not {"lower", "upper", "basis"} & set(wg["letter_rule"]), wg
            assert wg["stake"] == {"units": 0, "rule": workspace_sports.PB_STAKE_TEXT}, wg
            assert ng["chance"] == 0.6 and "letter" not in ng and "chance_rule" not in ng, ng
            assert not {"lower", "upper"} & set(ng["letter_rule"]), ng
            assert ng["stake"] == {"units": 0, "rule": workspace_sports.N4_STAKE_TEXT}, ng
            assert not pb_n4 & {(l.get("book"), l.get("row_id")) for l in legs_}    # 0U: never a leg
        else:                                                           # main: the unconditional chance, no basis label
            assert wg["chance"] == 0.52 and "letter" not in wg and "chance_rule" not in wg, wg
        assert k["results?sport=nba"]["sport"] == "nba" and k["results?sport=nfl"]["totals"]["picks"] == 116
    assert len({json.dumps(k[cards["cf1"]], sort_keys=True) for k in docs}) == 1
    assert took < 150, took
