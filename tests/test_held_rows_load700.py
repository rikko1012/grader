"""combined-1204 FIX 4: 700 members at once on boards that carry held / withheld / elig / one-sided rows (the request-path work the
branch added: workspace_sports.record_of + withhold_record, workspace_expansion._record + withhold_record, units_all.key() on
every request, the card's withheld_lines_of / ladder / bins filter, check_leg on a withheld leg). Fixture: tests/held_load_fixture
(NBA + NFL 560 markets x 3 books each, soccer + tennis 400 offers each; LABELLED TEST FIXTURES, no network, local servers only).

Each member keeps one keep-alive connection and reads, in order: the NBA, NFL, soccer and tennis boards, one NBA, one NFL and one
expansion card (spread over every record id, so the per-line cache cannot collapse them), a recheck of a withheld + an unheld NBA
leg, and an Auto-build generate. Crowd 1 starts from empty caches (every board build, every card), crowd 2 reads warm. Crowd 3
("cards") reads only the 3 cards with every player file cached and every card body dropped: line_doc in full for 2,100 cards.

Tree-agnostic: the same file times origin/main on the same rows (cs2_scout_ops/logs/combined_1204/LOAD700.md); LOAD700_BASELINE=1
skips the branch-only checks (main prints the chances it never withheld), LOAD700_OUT=<path> writes the timings as JSON,
LOAD700_RECHECK_LAST=1 moves the recheck after generate (the coupling check in LOAD700.md)."""
import http.client
import json
import os
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor

import pytest

import server
import whop_auth
import workspace_api
import workspace_expansion as adapter
import workspace_sports
from tests import held_load_fixture as hf
from tests.test_workspace_all_sports import env, API  # noqa: F401 (fixture)
from tests.workspace_other_fixture import leg

N = int(os.environ.get("LOAD700_MEMBERS", "700"))
FLAGS = ("SCOUT_CHANCE_WITHHOLD", "SCOUT_CW_ALL_HELD", "SCOUT_UNITS_ALL", "SCOUT_SIDE_FACTS", "SCOUT_ONESIDED_STAKE_RULE")


@pytest.fixture
def big_queue(monkeypatch):
    """As the running server sets it (server.py __main__): hundreds of connections may wait to be accepted."""
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def _pct(v, q):
    return round(v[min(len(v) - 1, int(len(v) * q))], 4) if v else None


def _summary(rows):
    out = {}
    for name in sorted({r[0] for r in rows}) + ["ALL"]:
        v = sorted(r[2] for r in rows if (name == "ALL" or r[0] == name) and isinstance(r[1], int))
        out[name] = {"n": len(v), "p50": _pct(v, .5), "p95": _pct(v, .95), "p99": _pct(v, .99), "max": round(v[-1], 4) if v else None}
    return out


CONNECT = []          # TCP connect seconds (the OS accept backlog: SYN retries at ~1 s / 2 s), kept apart from request latency


def _one(c, port, method, path, body, cookie):
    """-> (status or harness error name, seconds, body bytes, connection). A refused / reset client socket is the harness's
    (client OS) error, reconnected and retried, never counted as a server answer. The seconds are request -> response on an
    open connection; the connect itself goes to CONNECT."""
    errs = []
    for k in range(8):
        try:
            if c is None:
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=180)
                t0 = time.perf_counter()
                c.connect()
                CONNECT.append(time.perf_counter() - t0)
            t0 = time.perf_counter()
            h = {"Cookie": cookie}
            if body is not None:
                h["Content-Type"] = "application/json"
            c.request(method, API + path, body=body, headers=h)
            r = c.getresponse()
            raw = r.read()
            dt = time.perf_counter() - t0
            if r.will_close:
                c.close()
                c = None
            return r.status, dt, raw, c, errs
        except (ConnectionError, OSError, http.client.HTTPException) as e:   # noqa: PERF203
            errs.append(type(e).__name__ + (f":{e.winerror}" if getattr(e, "winerror", None) else ""))
            try:
                c and c.close()
            finally:
                c = None
            time.sleep(min(2.0, 0.25 * (k + 1)))
    return errs[-1], 0.0, b"", None, errs


def _rss():
    """(rss bytes, peak working set bytes) of this process; (0, 0) where psutil is not installed (CI's requirements-test.txt
    has no psutil: the timings and checks still run, only the memory numbers are absent)."""
    try:
        import psutil
    except ImportError:
        return 0, 0
    mi = psutil.Process().memory_info()
    return mi.rss, getattr(mi, "peak_wset", 0)


def _rss_sampler(stop, out):
    while not stop.is_set():
        out[0] = max(out[0], _rss()[0])
        time.sleep(0.02)


def test_700_members_on_held_withheld_elig_and_one_sided_rows(big_queue, env, monkeypatch):
    for k in list(os.environ):
        if k.startswith("EXPANSION_") or k in FLAGS:
            monkeypatch.delenv(k, raising=False)            # the shipped defaults of both trees
    for k in ("SCOUT_UPGRADE", "SPORTS_UI", "SCOUT_SOCCER_ENABLED", "SCOUT_TENNIS_ENABLED", "UI_NEXT"):
        monkeypatch.setenv(k, "1")
    baseline = os.environ.get("LOAD700_BASELINE") == "1"
    t_fx = time.time()
    for lg, n in (("nba", 560), ("nfl", 560)):
        board, players, hist = hf.sports_board(lg, n)
        env.sports.boards[lg] = board
        env.sports.players.update(players)
        env.sports.history.update(hist)
    docs = {s: hf.expansion_doc(s, 400, adapter._key) for s in ("soccer", "tennis")}
    original = workspace_sports.call

    def call(srv, path, query=None, **kwargs):
        if path == "/api/sports/expansion/board":
            return docs[query["sport"]], None
        return original(srv, path, query, **kwargs)
    monkeypatch.setattr(workspace_sports, "call", call)
    fx_s = time.time() - t_fx

    def reset():
        workspace_api.reset(); workspace_sports.reset(); adapter.reset(); server._RESULTS.clear()

    # ---- one member reads every board first: the record ids, the counts, the branch checks
    reset()
    boards, counts = {}, {}
    for sp in ("nba", "nfl", "soccer", "tennis"):
        st, _, raw, c, _ = _one(None, env.port, "GET", f"board?sport={sp}", None, f"{whop_auth.COOKIE}=good-probe")
        c and c.close()
        assert st == 200, (sp, st, raw[:200])
        recs = json.loads(raw)["records"]
        boards[sp] = recs
        counts[sp] = {"records": len(recs), "withheld": hf.withheld_count(recs), "withheld_printing": hf.chance_leaks(recs),
                      "held": sum(1 for r in recs if (r.get("scout") or {}).get("hold")),
                      "one_sided_fact": hf.one_sided_facts(recs)}
    cards = {sp: [(r["offer"]["platform"], str(r["offer"]["offer_id"])) for r in boards[sp]] for sp in boards}
    exp_cards = [("soccer", b, i) for b, i in cards["soccer"]] + [("tennis", b, i) for b, i in cards["tennis"]]
    wh_nba = [r for r in boards["nba"] if (r.get("scout") or {}).get("chance_withheld")] or \
        [r for r in boards["nba"] if (r.get("scout") or {}).get("hold")]
    free_nba = [r for r in boards["nba"] if (r.get("scout") or {}).get("p_side") is not None and not r["scout"].get("hold")]
    assert wh_nba and free_nba

    def plan(i):
        sp_e, bk_e, id_e = exp_cards[i % len(exp_cards)]
        bk_a, id_a = cards["nba"][(i * 7) % len(cards["nba"])]
        bk_f, id_f = cards["nfl"][(i * 11) % len(cards["nfl"])]
        legs = [leg(wh_nba[i % len(wh_nba)]), leg(free_nba[i % len(free_nba)])]
        out = [("board_nba", "GET", "board?sport=nba", None), ("board_nfl", "GET", "board?sport=nfl", None),
                ("board_soccer", "GET", "board?sport=soccer", None), ("board_tennis", "GET", "board?sport=tennis", None),
                ("card_nba", "GET", f"line?sport=nba&book={bk_a}&id={id_a}", None),
                ("card_nfl", "GET", f"line?sport=nfl&book={bk_f}&id={id_f}", None),
                ("card_exp", "GET", f"line?sport={sp_e}&book={bk_e}&id={id_e}", None),
                ("recheck", "POST", "recheck", {"legs": legs, "entry_types": {}}),
                ("generate", "GET", "generate?platform=prizepicks&type=power&slips=3&picks=2&sports=nba,nfl", None)]
        if os.environ.get("LOAD700_RECHECK_LAST") == "1":     # coupling check: recheck after generate (cards stay at 4:7)
            out.append(out.pop(7))
        return out

    def member(i, phase):
        out, harness, c, info = [], [], None, Counter()
        cookie = f"{whop_auth.COOKIE}=good-m{i}"
        for name, method, path, body in (plan(i)[4:7] if phase == "cards" else plan(i)):
            if body is not None:
                body = json.dumps(dict(body, idem=f"key-{phase}{i:06d}-load")).encode()
            st, dt, raw, c, errs = _one(c, env.port, method, path, body, cookie)
            harness += errs
            out.append((name, st, dt))
            if name in ("card_nba", "card_nfl") and st == 200:      # did the card carry the player file's ladder (real work)?
                det = (json.loads(raw).get("sports_card") or {}).get("detail")
                info[(name, "ladder" if det and det.get("ladder") else "detail_empty" if det else "no_detail")] += 1
        c and c.close()
        return out, harness, info

    def warm_players_drop_cards():
        """cards phase: every card's player files cached (as in steady production), every card body dropped, so 700 members
        x 3 cards run line_doc in full (the withheld_lines_of / ladder / bins filter) instead of reading a cached body."""
        def one(i):
            c = None
            for _, method, path, _ in plan(i)[4:7]:
                st, _, _, c, _ = _one(c, env.port, method, path, None, f"{whop_auth.COOKIE}=good-warm{i % 50}")
            c and c.close()
        with ThreadPoolExecutor(max_workers=8) as ex:
            list(ex.map(one, range(N)))
        with server._RG:
            for k in [k for k in server._RESULTS if isinstance(k, tuple) and "ws_line" in k]:
                del server._RESULTS[k]

    keep = ("grade", "side", "p_side", "units", "chance_withheld", "hold", "offer_fact")
    result = {"members": N, "fixture_build_s": round(fx_s, 2), "counts": counts, "phases": {},
              "samples": {sp: [[r["player"]["name"], r["offer"]["platform"], r["offer"]["line"],
                                {k: (r.get("scout") or {}).get(k) for k in keep}] for r in boards[sp][:24]] for sp in boards}}
    for phase in ("cold", "warm", "cards"):
        if phase == "cold":
            reset()
        if phase == "cards":
            warm_players_drop_cards()
        stop, peak = threading.Event(), [_rss()[0]]
        rss0 = peak[0]
        th = threading.Thread(target=_rss_sampler, args=(stop, peak), daemon=True)
        th.start()
        t0 = time.time()
        CONNECT.clear()
        with ThreadPoolExecutor(max_workers=N) as ex:
            res = list(ex.map(lambda i: member(i, phase), range(N)))
        took = time.time() - t0
        stop.set(); th.join()
        rows = [r for out, _, _ in res for r in out]
        harness = Counter(e for _, h, _ in res for e in h)
        info = sum((x for _, _, x in res), Counter())
        codes = defaultdict(Counter)
        for name, st, _ in rows:
            codes[name][str(st)] += 1
        cn = sorted(CONNECT)
        result["phases"][phase] = {"wall_s": round(took, 2), "latency_s": _summary(rows),
                                   "connect_s": {"n": len(cn), "p50": _pct(cn, .5), "p95": _pct(cn, .95), "p99": _pct(cn, .99)},
                                   "codes": {k: dict(v) for k, v in codes.items()},
                                   "server_errors": sum(1 for _, st, _ in rows if isinstance(st, int) and st >= 500),
                                   "non_200": sum(1 for _, st, _ in rows if st != 200),
                                   "harness_errors": dict(harness),
                                   "card_detail": {"|".join(k): v for k, v in sorted(info.items())},
                                   "rss_mb_start": round(rss0 / 2**20, 1), "rss_mb_peak": round(peak[0] / 2**20, 1)}
    result["peak_wset_mb"] = round(_rss()[1] / 2**20, 1)
    if os.environ.get("LOAD700_OUT"):
        with open(os.environ["LOAD700_OUT"], "w", encoding="utf-8") as f:
            json.dump(result, f, indent=1)
    print(json.dumps({p: {"wall_s": v["wall_s"], "ALL": v["latency_s"]["ALL"], "non_200": v["non_200"]}
                      for p, v in result["phases"].items()}))
    for phase, v in result["phases"].items():
        assert v["non_200"] == 0, (phase, v["codes"])
        assert v["wall_s"] < 240, (phase, v["wall_s"])
    cd = result["phases"]["cards"]["card_detail"]
    for c in ("card_nba", "card_nfl"):      # the player-file path really ran (a withheld record's own card: ladder [] by design)
        assert cd.get(c + "|ladder", 0) + cd.get(c + "|detail_empty", 0) > N // 2, cd
    if baseline:
        return
    # ---- branch checks: the rows the change touches are really on the board (the timing is not of an empty path)
    for sp in ("nba", "nfl", "soccer", "tennis"):
        assert counts[sp]["withheld"] > 0 and counts[sp]["withheld_printing"] == 0, (sp, counts[sp])
    assert all(counts[sp]["one_sided_fact"] > 0 for sp in counts), counts
    assert cd.get("card_nba|detail_empty", 0) > 0 and cd.get("card_nfl|detail_empty", 0) > 0, cd   # withheld cards: no ladder
    # a role-held NFL prop (kind 2: rg-1203 on its BetRivers line): the PrizePicks sibling's card keeps only unheld quoted rungs
    sib = next(r for r in boards["nfl"] if r["player"]["name"] == "NFL Player 0002" and r["offer"]["platform"] == "prizepicks")
    st, _, raw, c, _ = _one(None, env.port, "GET", f"line?sport=nfl&book=prizepicks&id={sib['offer']['offer_id']}", None,
                            f"{whop_auth.COOKIE}=good-probe")
    c and c.close()
    det = json.loads(raw)["sports_card"]["detail"]
    assert st == 200 and [r["line"] for r in det["ladder"]] == [sib["offer"]["line"]] and det["bins"] == [], det
    # combined-1204 review: the row-wide sub-rule is NFL only - an NBA role-held prop's sibling keeps its chart and every rung
    # except the withheld line (the BetRivers alt line)
    sib = next(r for r in boards["nba"] if r["player"]["name"] == "NBA Player 0002" and r["offer"]["platform"] == "prizepicks")
    st, _, raw, c, _ = _one(None, env.port, "GET", f"line?sport=nba&book=prizepicks&id={sib['offer']['offer_id']}", None,
                            f"{whop_auth.COOKIE}=good-probe")
    c and c.close()
    det = json.loads(raw)["sports_card"]["detail"]
    base = sib["offer"]["line"]
    assert st == 200 and [r["line"] for r in det["ladder"]] == [base - 2, base, base + 3] and len(det["bins"]) == 20, det
