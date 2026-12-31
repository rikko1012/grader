"""A newer NBA/NFL pool completes while a mixed top request waits on that sport."""
from datetime import datetime, timezone
import json
import threading
import time
from types import SimpleNamespace

import pytest

import gen_sports
import grade_every
import self_audit
import workspace_api as api
import workspace_listings as listings
import workspace_sports as sports
from tests.test_autobuild_stages import _nba_snap, _opts, rec


def snap(sport, gen):
    now = datetime.now(timezone.utc)
    rows = [rec(sport, rid=f"k{gen}-{i}", player=f"pl{i}", event=f"e{i}", team=f"T{i}", now=now)
            for i in range(6)]
    return dict(_nba_snap([(row, "f", True) for row in rows]), gen=gen, at=time.time() - 6 + gen * 2,
                body=json.dumps({"records": rows}, separators=(",", ":")).encode())


def listing(board):
    now = board["at"]
    return dict(gen=board["gen"], at=now, full_at=now, cards={}, omit=set(), payouts={}, body=board["body"],
                stop=now + 100, hold=now + 95, proof_until=now + 90)


@pytest.fixture
def setup(monkeypatch, tmp_path):
    for k in ("SCOUT_GRADE_EVERY", "SCOUT_EVERY_TRACK", "SCOUT_GEN_ALL_SPORTS",
              "SCOUT_GEN_BOARD_LETTERS", "SCOUT_PERIOD_LISTINGS"):
        monkeypatch.setenv(k, "1")
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(api, "_SLIP_POOL", {})
    monkeypatch.setattr(api, "_SLIP_RESERVE", {})
    monkeypatch.setattr(api, "POOL_TIMES", {})
    monkeypatch.setattr(api, "GEN_STOPS", [])
    monkeypatch.setattr(grade_every, "_OUT", {})
    monkeypatch.setattr(self_audit, "gen", lambda: 1)
    monkeypatch.setattr(self_audit, "holds_of", lambda s: {})
    monkeypatch.setattr(api, "_slip_table", lambda srv: None)
    monkeypatch.setattr(sports, "_SNAP", {})
    monkeypatch.setattr(listings, "LIVE", {})

    def start(sport="nba", *, restore=True, complete=True, priced=None):
        other = "nfl" if sport == "nba" else "nba"
        first, current = snap(sport, 1), snap(sport, 2)
        sports._SNAP.update({sport: first, other: snap(other, 1)})
        listings.LIVE.update({s: listing(b) for s, b in sports._SNAP.items()})
        state = SimpleNamespace(reads=[], views=[], grades=[], logs=[], joined=False, searches=[],
                                after=lambda: None, before_check=lambda: None)
        state.listing = listing(current)
        real_grade = grade_every._make
        real_slips = grade_every.for_slips
        batch = api._gen_batch
        lock = api._SLIP_LOCKS[sport]

        def read(srv, s):
            state.reads.append(s)
            return sports._SNAP.get(s)

        def inventory(srv, s, source):
            state.views.append(s)
            return listings.LIVE.get(s)

        class Wait:
            def __enter__(self):
                # Deterministic lock handoff. Complete another reader on the
                # original lock after this caller has captured the old inputs.
                if not state.joined:
                    state.joined = True
                    sports._SNAP[sport] = current
                    listings.LIVE[sport] = state.listing
                    if complete:
                        cuts = getattr(api, "_MixedSources", dict)()
                        api._slip_pool(None, sport, priced, {}, {}, cuts)
                    state.after()
                return lock.__enter__()

            def __exit__(self, *args):
                return lock.__exit__(*args)

        def grade(key, body, *args, **kwargs):
            if key == (sport, None):
                state.grades.append(1 if body is first["body"] else 2)
            return real_grade(key, body, *args, **kwargs)

        def slips(s, rows, **kwargs):
            # The active board reclaims the correct grade if a waiter
            # overwrote it with old bytes before searching.
            if restore and s == sport and state.grades and state.grades[-1] == 1:
                grade_every.board_body(s, current["body"], wait=True)
            return real_slips(s, rows, **kwargs)

        def check(*a, **kw):
            state.searches.append(kw["selected_slips"])
            state.before_check()
            return batch(*a, **kw)

        monkeypatch.setattr(api, "_sport_snap", read)
        monkeypatch.setattr(api, "_log_generated", lambda srv, o, slips, *a, **k: state.logs.append(slips))
        monkeypatch.setattr(gen_sports, "laid_over", inventory)
        monkeypatch.setattr(grade_every, "_make", grade)
        monkeypatch.setattr(grade_every, "for_slips", slips)
        monkeypatch.setattr(api, "_gen_batch", check)
        monkeypatch.setitem(api._SLIP_LOCKS, sport, Wait())
        opts = _opts(sports=("nba", "nfl"), count=2, stats=(sport + ":points",))
        state.ask = lambda: api._generate(None, opts)
        state.current, state.first = current, first
        return state

    return start


@pytest.mark.parametrize("replacement", [None, "mixed", "ordinary"])
def test_joined_reserve_must_belong_to_the_adopted_pool(setup, monkeypatch, replacement):
    monkeypatch.setenv("SLIP_QUALITY_V2", "1")
    original = rec

    def reserve_only(sport, **kw):
        if sport == "nba":
            kw["grade"] = "C"
        return original(sport, **kw)

    monkeypatch.setitem(globals(), "rec", reserve_only)
    state = setup()
    read = api._reserve_legs
    observations = []

    def inspect(sources):
        before = api._SLIP_RESERVE["nba"]
        assert len(before[1]) == 6 and sources["nba"]["_joined_receipt"] is before[2]
        if replacement:
            other_table = {"sport_bands": {"nba": [
                dict(lo=.6, hi=.65, n=800, observed=.7, printed=.62, name="60-65")]}}
            cuts = api._MixedSources() if replacement == "mixed" else {}
            api._slip_pool(None, "nba", other_table, {}, {}, cuts)
            after = api._SLIP_RESERVE["nba"]
            assert before[1][0]["rank_p"] != after[1][0]["rank_p"]
        result = read(sources)
        observations.append([q for q in result if q["sport"] == "nba"])
        return result

    monkeypatch.setattr(api, "_reserve_legs", inspect)
    status, _ = state.ask()
    assert status == 200 and len(observations) == 1
    if replacement:
        assert observations == [[]]
        assert all(leg["sport"] != "nba" for slip in state.searches[0] for leg in slip["legs"])
    else:
        assert len(observations[0]) == 6
        assert all(leg["rank_p"] == pytest.approx(.56) for leg in observations[0])


@pytest.mark.parametrize("handoff", [False, True])
@pytest.mark.parametrize("replacement", ["ordinary", "mixed"])
def test_weak_signal_cannot_acquire_slip_eligibility_from_a_concurrent_table(
        setup, monkeypatch, handoff, replacement):
    for key in ("SLIP_QUALITY_V2", "SCOUT_SELECTION_PRICE", "SCOUT_GRADE_VALUE"):
        monkeypatch.setenv(key, "1")
    original = rec

    def priced(sport, **kw):
        if sport == "nba":
            kw["grade"] = "C"
        row = original(sport, **kw)
        row["scout"].update(p_side=.62, chance_basis="incl_push")
        return row

    monkeypatch.setitem(globals(), "rec", priced)
    state = setup(restore=handoff)
    state.joined = not handoff
    read = api._reserve_legs
    called = []

    def change_table(sources):
        assert api._SLIP_POOL["nba"][3]["weak_signal"] == 6
        assert sources["nba"]["_pool_table"] is None
        other = {"sport_bands": {"nba": [
            dict(lo=.6, hi=.65, n=800, observed=.7, printed=.62, name="60-65")]}}
        cuts = api._MixedSources() if replacement == "mixed" else {}
        api._slip_pool(None, "nba", other, {}, {}, cuts)
        assert len(api._SLIP_RESERVE["nba"][1]) == 6
        result = read(sources)
        called.append(True)
        assert all(leg["sport"] != "nba" for leg in result)
        return result

    monkeypatch.setattr(api, "_reserve_legs", change_table)
    status, body = state.ask()
    assert called and status == 200 and json.loads(body)["slips"] == []


def rejected(x, reason="pool"):
    status, raw = x.ask()
    assert status == 503 and json.loads(raw) == {"error": "These lines changed. Refresh and generate again."}
    assert [(r["sport"], r["reason"]) for r in api.GEN_STOPS] == [(None if reason == "deadline" else "nba", reason)]
    assert not x.logs and len(x.searches) == 1


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("restore", [False, True])
def test_join_already_complete_before_search_no_old_grade_or_second_read(setup, sport, restore):
    x = setup(sport, restore=restore)
    status, raw = x.ask()
    assert status == 200, (api.GEN_STOPS, x.grades)
    reply = json.loads(raw)
    selected = [leg for slip in reply["slips"] for leg in slip["legs"]]
    assert len(selected) == 4 and all(l["sport"] == sport and l["row_id"].startswith("k2-") for l in selected)
    assert reply["pool"]["snapshots"][sport] == api._iso(x.current["at"])
    assert x.grades == [2] and len(x.logs) == len(x.searches) == 1
    assert sorted(x.views) == sorted(x.reads) == sorted(["nba", "nfl", sport])
    assert api._SLIP_POOL[sport][5] is x.current["index"]
    assert api._gen_current(raw, ("nba", "nfl"))


@pytest.mark.parametrize("case", ["incomplete", "other_table", "other_board", "other_grade", "feed", "hold",
                                  "listing", "expiry", "price_due", "source_due", "exchange_due", "proof_until",
                                  "clock", "no_listing", "withdrawn", "repriced", "bad_clock", "no_clock", "future",
                                  "failed_grade", "changed_guard", "same_gen", "no_reserve", "switched"])
def test_no_connection_to_a_changed_or_expired_pool(setup, monkeypatch, case):
    x = setup(complete=case != "incomplete", priced={} if case == "other_table" else None)

    def change():
        if case == "other_board":
            sports._SNAP["nba"] = snap("nba", 3)
        if case == "other_grade":
            grade_every._OUT.pop(("nba", None))
        if case == "feed":
            x.current["feeds"]["prizepicks"]["state"] = "stale"
        if case == "hold":
            monkeypatch.setattr(self_audit, "gen", lambda: 2)
        if case == "listing":
            listings.LIVE["nba"] = dict(x.listing)
        if case == "expiry":
            x.listing["stop"] = time.time()
        if case in ("price_due", "source_due", "exchange_due"):
            x.current[case] = time.time()
        if case == "proof_until":
            x.listing["proof_until"] = time.time()
        if case == "clock":
            x.current["at"] += 1.
        if case == "no_listing":
            listings.LIVE.pop("nba")
        if case == "bad_clock":
            x.listing["hold"] = float("nan")
        if case == "no_clock":
            x.listing.pop("full_at")
        if case == "future":
            x.listing["at"] = time.time() + 5
        if case == "failed_grade":
            grade_every._OUT["nba", None]["failures"] = 1
        if case == "changed_guard":
            hit = grade_every._OUT["nba", None]
            hit["price_guard"] = not hit["price_guard"]
        if case == "same_gen":
            x.current["gen"] = 1
        if case == "no_reserve":
            api._SLIP_RESERVE.pop("nba")
        if case == "switched":
            monkeypatch.setenv("SCOUT_PERIOD_LISTINGS", "0")
        if case in ("withdrawn", "repriced"):
            key = "omit" if case == "withdrawn" else "payouts"
            x.listing[key] = {("prizepicks", "k2-0")}

    x.after = change
    rejected(x)
    assert 1 in x.grades
    assert len(x.reads) == len(x.views) == (2 if case == "incomplete" else 3)


@pytest.mark.parametrize("case, reason", [("withdrawn", "selected_offer"), ("repriced", "selected_offer"),
                                          ("hold", "selected_offer"), ("quote", "deadline"),
                                          ("grades", "pool"), ("board", "board")])
def test_selected_lines_still_checked_at_the_final_gate(setup, monkeypatch, case, reason):
    x = setup()

    def change():
        leg = x.searches[0][0]["legs"][0]
        assert leg["row_id"].startswith("k2-")
        key = leg["book"], leg["row_id"]
        if case == "withdrawn":
            x.listing["omit"] = {key}
        if case == "repriced":
            x.listing["payouts"] = {key: (.9, 1.)}
        if case == "hold":
            monkeypatch.setattr(self_audit, "drop_legs", lambda sport, legs: [] if sport == "nba" else legs)
        if case == "quote":
            monkeypatch.setattr(api.sq, "quote_end", lambda leg: time.time() - 1)
        if case == "grades":
            grade_every._OUT.pop(("nba", None))
        if case == "board":
            sports._SNAP["nba"] = snap("nba", 3)

    x.before_check = change
    rejected(x, reason)
    assert x.grades == [2] and len(x.reads) == len(x.views) == 3


@pytest.mark.parametrize("scope", ["private", "single", "smoke", "mode", "ev", "view", "pinned", "nolog"])
def test_only_the_shared_mixed_top_leader_may_join(setup, monkeypatch, scope):
    x = setup()
    seen = []
    original = api._slip_pool

    class Stop(Exception):
        pass

    def check(srv, sport, table, snap_at, stages, sources, **kwargs):
        seen.append(isinstance(sources, getattr(api, "_MixedSources", ())))
        if scope == "pinned":
            cuts = getattr(api, "_MixedSources", dict)()
            with monkeypatch.context() as m:
                m.setattr(api, "_slip_pool", original)
                original(srv, "nba", table, {}, {}, cuts, view_cuts={"nba": x.first})
            assert cuts["nba"]["gen"] == 1
        raise Stop

    opts = _opts(sports=("nba",) if scope == "single" else ("nba", "nfl"))
    if scope == "smoke":
        monkeypatch.setattr(api.smoke_ns, "active", lambda: True)
    monkeypatch.setattr(api, "_slip_pool", check)
    with pytest.raises(Stop):
        api._generate(None, opts, log=scope != "nolog", private=scope == "private",
                      mode={"mode": "watch"} if scope == "mode" else None,
                      ev_doc={} if scope == "ev" else None, view={} if scope == "view" else None,
                      view_cuts={"nba": x.first} if scope == "pinned" else None)
    assert seen == [False]


def test_overlapping_options_keep_their_own_filters_without_replaying_either_request(setup, monkeypatch):
    x = setup()
    monkeypatch.setitem(api._SLIP_LOCKS, "nba", threading.Lock())
    capture, done = threading.Event(), threading.Event()
    original = gen_sports.laid_over
    result = []

    def delay(srv, sport, snap):
        got = original(srv, sport, snap)
        if sport == "nba" and snap["gen"] == 1:
            capture.set()
            assert done.wait(5)
        return got

    monkeypatch.setattr(gen_sports, "laid_over", delay)
    waiter = threading.Thread(target=lambda: result.append(x.ask()))
    waiter.start()
    try:
        assert capture.wait(5)
        sports._SNAP["nba"] = x.current
        listings.LIVE["nba"] = x.listing
        leader = api._generate(None, _opts(sports=("nba", "nfl"), count=1, stats=("nfl:points",)))
    finally:
        done.set()
        waiter.join(5)
    assert not waiter.is_alive()
    assert len(result) == 1
    for pair, sport, size in ((leader, "nfl", 1), (result[0], "nba", 2)):
        status, raw = pair
        assert status == 200
        slips = json.loads(raw)["slips"]
        assert len(slips) == size and all(l["sport"] == sport for s in slips for l in s["legs"])
        if sport == "nba":
            assert all(l["row_id"].startswith("k2-") for s in slips for l in s["legs"])
    assert len(x.searches) == len(x.logs) == 2 and x.grades == [2]
    assert sorted(x.reads) == sorted(x.views) == ["nba", "nba", "nfl", "nfl"]
