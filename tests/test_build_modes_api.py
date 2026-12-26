"""bm-1 over real HTTP with server.Handler: every build mode, the flag off = the answers of before byte for byte, the members' own
watchlists, the log, and 700 members with 700 different watchlists. Fixture CS2 board; no network and no production data.
LOAD700_MEMBERS=<n> shrinks the crowd; LOAD700_OUT=<path> writes the timings as JSON."""
import http.client
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

import pytest

import autobuild_log
import server
import slip_audit
import slip_modes as sm
import slip_quality as sq
import whop_auth
import workspace_api
import workspace_build_modes as bm
from tests.slip_modes_fixture import table_doc
from tests.test_slip_modes import BANNED
from tests.test_workspace_api import API, call, env, fresh, get, idem, post, records  # noqa: F401  (env is the fixture)
from tests.workspace_fixture import leg_of, row

N = int(os.environ.get("LOAD700_MEMBERS", "700"))


def uid(i):
    return f"11111111-0000-4000-8000-{i:012d}"


def board(start_h=(0.8, 2.5, 5, 8)):
    """Four matches, four players a side; each player on both apps. Sides mostly Over."""
    from datetime import datetime, timedelta, timezone
    out, n = [], 0
    for m, h in enumerate(start_h):
        start = (datetime.now(timezone.utc) + timedelta(hours=h)).isoformat(timespec="seconds")
        for i in range(8):
            team, opp = (f"Team{m}A", f"Team{m}B") if i < 4 else (f"Team{m}B", f"Team{m}A")
            n += 1
            side = "Less" if i in (3, 7) else "More"
            for k, book in enumerate(("underdog", "prizepicks")):
                out.append(row(uid(100 + n) if not k else f"pp:{7100 + n}", book, f"plr{m}{i}x", team, opp, 30.5 + i, side, round(0.58 + ((n * 7) % 10) / 100, 3), 900 + m, start))
    return out


@pytest.fixture
def fx(env, monkeypatch, tmp_path):                       # noqa: F811
    env.rows[:] = board()
    env.seed()
    f = tmp_path / "corr.json"
    f.write_text(json.dumps(table_doc()))
    monkeypatch.setattr(bm, "TABLE_PATH", f)
    monkeypatch.setattr(workspace_api, "GEN_PER_MIN", 10000)
    fresh()
    bm._KEPT.clear()
    return env


def gen(fx, user="u1", **q):
    q = dict({"platform": "underdog", "type": "standard", "slips": 4, "picks": 2, "sports": "cs2"}, **q)
    return get(fx, "generate?" + urlencode(q), user=user)


def recheck(fx, s):
    on = {(r["offer"]["platform"], r["offer"]["offer_id"]): r for r in records(fx).values()}
    legs = [leg_of(on[(l["book"], l["row_id"])], l["side"]) for l in s["legs"]]
    st, d = post(fx, "recheck", {"idem": idem(), "legs": legs, "entry_types": {s["platform"]: s["entry_type"]}})
    assert st == 200 and d["entries"][s["platform"]]["ok"], d


def test_me_names_the_modes_and_hides_the_pair_modes_without_a_table(fx, monkeypatch, tmp_path):
    f = get(fx, "me")[1]["features"]["build_modes"]
    assert f == {"modes": list(sm.MODES), "pair_sports": {"underdog": ["cs2"]}, "windows": [1, 3, 6]}     # only the sports this member sees
    for text in (None, "{broken", json.dumps({"version": "corr-1", "pairs": [{"sport": "cs2"}]}), json.dumps({"version": "corr-1", "pairs": []})):
        p = tmp_path / "other.json"
        p.unlink(missing_ok=True)
        if text:
            p.write_text(text)
        monkeypatch.setattr(bm, "TABLE_PATH", p)
        assert get(fx, "me")[1]["features"]["build_modes"]["modes"] == ["around", "soon", "watch", "mixed"]
        st, d = gen(fx, mode="corr")
        assert (st, d.get("error")) == (400, bm.NO_TABLE) or (st == 200 and not d["slips"] and d["shortage"])
    monkeypatch.setenv("SCOUT_BUILD_MODES", "0")
    assert "build_modes" not in get(fx, "me")[1]["features"]


def test_correlated_slips(fx):
    for size in (2, 3, 4):
        st, d = gen(fx, mode="corr", picks=size)
        assert st == 200 and d["mode"] == {"id": "corr", "table": "corr-test"} and len(d["slips"]) == 4, d
        for s in d["slips"]:
            assert s["mode"] == "corr" and s["same_match"] and "all_hit" not in s and "payout" not in s and "ev" not in s
            assert s["pairs"] and all("tend to" in p["text"] and not BANNED.search(p["text"]) for p in s["pairs"]) and s["payout_note"] == sm.PAYOUT_NOTE
            assert all(s["legs"][p["a"]]["event"] == s["legs"][p["b"]]["event"] for p in s["pairs"])
            recheck(fx, s)
    st, d = gen(fx, mode="corr", platform="prizepicks", type="power")
    assert st == 200 and not d["slips"] and d["shortage"] == "Grader has no correlated picks for CS2 on PrizePicks. Choose Underdog under Platform, where it does."
    st, d = gen(fx, platform="prizepicks", type="power", games="stacks")                    # the old Same match setting stays closed there
    assert st == 400 and "same-match limits" in d["error"]


def test_one_game_and_its_picker(fx):
    st, d = get(fx, "build-games?platform=underdog")
    assert st == 200 and [g["id"] for g in d["games"]] == [f"cs2|hltv:{900 + i}" for i in range(4)] and all(g["max"] == 6 and g["legs"] == 8 for g in d["games"])
    assert get(fx, "build-games?platform=prizepicks")[1]["games"] == []
    gid = d["games"][1]["id"]
    st, d = gen(fx, mode="game", game=gid, picks=3, slips=8)
    assert st == 200 and d["mode"]["game"] == gid and len(d["slips"]) == 8
    assert all({"cs2|" + l["event"] for l in s["legs"]} == {gid} for s in d["slips"])
    recheck(fx, d["slips"][0])
    st, d = gen(fx, mode="game", game="cs2|hltv:1")
    assert st == 200 and not d["slips"] and d["shortage"]
    for bad in ("", "cs2", "x" * 300):
        assert gen(fx, mode="game", game=bad)[0] == 400


def test_build_around_a_pick(fx):
    for pf, ty in (("underdog", "standard"), ("prizepicks", "power")):
        r = next(r for r in records(fx).values() if r["offer"]["platform"] == pf and r["player"]["name"] == "plr23x")
        a = f"cs2|{pf}|{r['offer']['offer_id']}"
        st, d = gen(fx, mode="around", around=a, platform=pf, type=ty, picks=3)
        assert st == 200 and d["mode"] == {"id": "around", "around": a} and len(d["slips"]) == 4
        for s in d["slips"]:
            assert [(l["side"]) for l in s["legs"] if l["row_id"] == r["offer"]["offer_id"]] == [r["scout"]["side"]]
            recheck(fx, s)
    for q, code, word in (({"side": "over"}, "side", "Either side"), ({"stats": "cs2:hs"}, "market", "unticked"),
                          ({"around": "cs2|prizepicks|nope"}, "gone", "no longer on the board")):
        st, d = gen(fx, **dict({"mode": "around", "around": a, "platform": "prizepicks", "type": "power"}, **q))
        assert st == 200 and not d["slips"] and d["mode"]["blocked"] == code and word in d["shortage"], d
    assert "another app" in gen(fx, mode="around", around=a)[1]["error"]
    fx.by("plr23x", "prizepicks").update(grade="LEAN", model_grade="LEAN", p=0.52, units=0.0)
    fresh()
    d = gen(fx, mode="around", around=a, platform="prizepicks", type="power")[1]
    assert d["mode"]["blocked"] == "grade" and "Lean" in d["shortage"] and not d["slips"]


def test_starting_soon(fx):
    seen = {}
    for w in (1, 3, 6):
        st, d = gen(fx, mode="soon", window=w, slips=12)
        assert st == 200 and d["mode"] == {"id": "soon", "window": w}
        seen[w] = {l["event"] for s in d["slips"] for l in s["legs"]}
        assert d["pool"]["excluded"]["mode_soon"] > 0
    assert seen[1] == set() and seen[3] == {"hltv:900", "hltv:901"} and seen[6] <= {"hltv:900", "hltv:901", "hltv:902"}
    assert gen(fx, mode="soon", window=2)[0] == 400 and gen(fx, mode="nope")[0] == 400


def watch(fx, user, names):
    keys = {r["player"]["name"]: "cs2|" + str(r["player"]["key"]) for r in records(fx).values()}
    rev = get(fx, "state", user=user)[1]["rev"]
    st, _d = post(fx, "state", {"rev": rev, "prefs": {"researchHub": {"watch": [keys[n] for n in names]}}}, user=user)
    assert st == 200


def test_watchlist_is_each_members_own(fx):
    mine, theirs = ["plr00x", "plr10x", "plr20x"], ["plr01x", "plr11x"]
    watch(fx, "u1", mine)
    watch(fx, "u2", theirs)
    for user, names in (("u1", mine), ("u2", theirs), ("u1", mine)):
        st, d = gen(fx, user=user, mode="watch")
        assert st == 200 and d["slips"] and {l["player"] for s in d["slips"] for l in s["legs"]} <= set(names)
        assert d["mode"] == {"id": "watch", "watched": len(names)} and not any(n in json.dumps(d["options"]) + json.dumps(d["mode"]) for n in mine + theirs)
    watch(fx, "u1", mine[:2])                                                             # a changed list is never answered from the old one
    assert {l["player"] for s in gen(fx, user="u1", mode="watch")[1]["slips"] for l in s["legs"]} == set(mine[:2])
    st, d = gen(fx, user="u3", mode="watch")
    assert st == 200 and not d["slips"] and "players you watch" in d["shortage"]
    assert all("plr" not in str(k) for k in list(bm._KEPT) + list(server._RESULTS))


def test_mixed_needs_prizepicks_and_two_sports(fx):
    assert "PrizePicks" in gen(fx, mode="mixed")[1]["error"]
    assert gen(fx, mode="mixed", platform="prizepicks", type="power")[1]["error"] == "Mixed sports needs at least two sports."


def test_the_flag_off_and_the_default_build_are_byte_identical(fx, monkeypatch):
    """The default build's answer with the flag on, with it off, and with a mode asked for while off: the same bytes but the clock. The
    default request also keeps the shared key and the two-argument build it always had."""
    import datetime as dt

    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed.astimezone(tz)
    fixed = dt.datetime.now(dt.timezone.utc)
    get(fx, "board")
    monkeypatch.setattr(workspace_api, "datetime", Clock)
    real, calls = workspace_api._generate, []
    monkeypatch.setattr(workspace_api, "_generate", lambda *a, **k: calls.append((len(a), k)) or real(*a, **k))

    def raw(q):
        for k in [k for k in server._RESULTS if k[0] == "ws_gen"]:
            server._RESULTS.pop(k)
        conn = http.client.HTTPConnection("127.0.0.1", fx.port, timeout=60)
        conn.request("GET", API + "generate?" + q, headers={"Cookie": f"{whop_auth.COOKIE}=good-u1"})
        r = conn.getresponse()
        body = r.read()
        conn.close()
        return r.status, body, [k for k in server._RESULTS if k[0] == "ws_gen"]
    for q in ("platform=prizepicks&type=power&slips=8&picks=2&sports=cs2", "platform=underdog&type=standard&slips=4&picks=3&sports=cs2&games=stacks",
              "platform=prizepicks&type=power&slips=4&picks=6&sports=cs2&repeats=none"):
        monkeypatch.delenv("SCOUT_BUILD_MODES", raising=False)
        on, top = raw(q), raw(q + "&mode=top")
        monkeypatch.setenv("SCOUT_BUILD_MODES", "0")
        off, asked = raw(q), raw(q + "&mode=corr&window=3")
        assert on[0] == 200 and on == off == top == asked and b'"mode"' not in on[1]
        # The source eligibility decision partitions builds independently of mode.
        assert len(on[2]) == 1 and len(on[2][0]) == 17 and on[2][0][-1] is sq.source_holds_on()
    assert calls and all(c == (2, {}) for c in calls)
    assert get(fx, "build-games?platform=underdog")[0] == 404


def test_the_log_names_the_mode_and_the_pairs(fx, tmp_path):
    path = workspace_api.data_dir() / autobuild_log.NAME
    before = len(path.read_text().splitlines()) if path.exists() else 0
    gen(fx, mode="corr", picks=3)
    watch(fx, "u1", ["plr00x", "plr10x"])
    gen(fx, mode="watch", slips=1)
    gen(fx, slips=1)
    rows = [json.loads(x) for x in path.read_text().splitlines()[before:]]
    corr = [r for r in rows if r.get("mode") == "corr"]
    assert len(corr) == 4 and corr[0]["options"]["mode"] == {"id": "corr", "table": "corr-test"}
    assert corr[0]["pairs"][0]["stats"] == ["kills", "kills"] and {"a", "b", "id", "rel", "rho", "table"} < set(corr[0]["pairs"][0])
    w = [r for r in rows if r.get("mode") == "watch"]
    assert len(w) == 1 and w[0]["options"]["mode"] == {"id": "watch"}
    assert [r for r in rows if "mode" not in r and "mode" not in r["options"]]
    got = slip_audit.page("autobuild", 3, 0, 50, paths={"autobuild": path})
    assert '"mode": "corr"' in json.dumps(got, default=str) and '"pairs"' in json.dumps(got, default=str)


def test_a_failed_watchlist_read_answers_nobody_elses(fx, monkeypatch):
    class Down:
        def get_state(self, m):
            raise OSError("down")
    monkeypatch.setattr(workspace_api, "store", lambda: Down())
    st, d = gen(fx, mode="watch")
    assert st == 503 and "watchlist" in d["error"]


# ---- 700 at once --------------------------------------------------------------------------------------------------------------------

@pytest.fixture
def big_queue(monkeypatch):
    """As the running server sets it (server.py __main__): hundreds of connections may wait to be accepted."""
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def test_700_members_with_700_watchlists_and_every_mode(big_queue, fx, monkeypatch):
    keys = sorted({"cs2|" + str(r["player"]["key"]) for r in records(fx).values()})
    import itertools
    lists = itertools.islice(itertools.combinations(keys, 5), 0, None, 37)
    mine = {}
    real = workspace_api.store()

    class Store:
        def __getattr__(self, k):
            return getattr(real, k)

        def get_state(self, member):
            real.get_state(member)                                                          # the read itself is part of the load
            return {"prefs": {"researchHub": {"watch": mine.setdefault(member, list(next(lists)))}}}
    monkeypatch.setattr(workspace_api, "store", lambda s=Store(): s)
    runs, lock, builds = [0, 0], threading.Lock(), []
    gen_real = workspace_api._generate

    def counted(*a, **k):
        with lock:
            runs[0] += 1
            runs[1] = max(runs[1], runs[0])
        builds.append(1)
        try:
            return gen_real(*a, **k)
        finally:
            with lock:
                runs[0] -= 1
    monkeypatch.setattr(workspace_api, "_generate", counted)
    base = "platform=underdog&type=standard&slips=8&picks=3&sports=cs2&mode="
    board = [r for r in records(fx).values() if r["offer"]["platform"] == "underdog"]
    paths = {"watch": lambda i: base + "watch", "corr": lambda i: base + "corr",
             "around": lambda i: base + "around&" + urlencode({"around": f"cs2|underdog|{board[i % len(board)]['offer']['offer_id']}"}),
             "game": lambda i: base + "game&" + urlencode({"game": f"cs2|hltv:{900 + i % 4}"}), "soon": lambda i: base + f"soon&window={(3, 6)[i % 2]}"}
    # audit 2026-12-17 item 3, measured: an exclude list per member (their tracked props) is a build and a stored answer per member. So the
    # page asks for the shared batch, skips tracked props itself, and sends a list only when that batch held one.
    paths["exclude_lists"] = lambda i: base.replace("&mode=", f"&exclude=underdog|tracked{i}|over")
    paths["top"] = lambda i: base.replace("&mode=", "")
    out = {"members": N}

    def one(a):
        i, path = a
        for k in range(6):
            c = http.client.HTTPConnection("127.0.0.1", fx.port, timeout=120)
            try:
                t = time.perf_counter()
                c.request("GET", API + "generate?" + path, headers={"Cookie": f"{whop_auth.COOKIE}=good-m{i}"})
                r = c.getresponse()
                body = r.read()
                return r.status, time.perf_counter() - t, body
            except (ConnectionError, OSError, http.client.HTTPException):
                time.sleep(0.25 * (k + 1))
            finally:
                c.close()
        return "harness", 0.0, b""
    for name, path in paths.items():
        gen(fx, user="warm", slips=1)                                                       # the board pool is warm, as the background pass keeps it
        kept0, n0 = len(server._RESULTS), len(builds)
        t = time.perf_counter()
        with ThreadPoolExecutor(N) as ex:
            got = list(ex.map(one, [(i, path(i)) for i in range(N)]))
        lat = sorted(g[1] for g in got)
        assert {g[0] for g in got} == {200}, sorted({str(g[0]) for g in got})
        assert all((json.loads(g[2]).get("mode") or {"id": name})["id"] == name for g in got)
        out[name] = {"p50_s": round(lat[N // 2], 3), "p95_s": round(lat[int(N * .95)], 3), "max_s": round(lat[-1], 3), "wall_s": round(time.perf_counter() - t, 3),
                     "builds": len(builds) - n0, "distinct": len({g[2] for g in got}), "shared_store_growth": len(server._RESULTS) - kept0}
        assert (len(server._RESULTS) - kept0 < 20 or name == "exclude_lists") and len(bm._KEPT) <= bm.KEEP and not bm._RUN
    assert len({tuple(v) for v in mine.values()}) == len(mine) >= N
    assert out["corr"]["builds"] <= 3 and out["soon"]["builds"] <= 6
    print(json.dumps(out, indent=1))
    if os.environ.get("LOAD700_OUT"):
        with open(os.environ["LOAD700_OUT"], "w") as f:
            json.dump(out, f, indent=1)
