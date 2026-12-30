"""Bounded scheduling of local PP history reads. Every market still needs its own proof."""
from copy import deepcopy
from functools import wraps
from types import SimpleNamespace
import time

import pytest

from offer_contracts import new_sports_prices as wire, nhl_period
from sports.new_sports import member, member_research as mr, nhl_pp_facts, nhl_pp_keep, price_options, splits, store
from sports.tests.nhl_period_case import details
from sports.tests.test_nhl_pp_facts_1227 import db  # noqa: F401
from sports.tests.test_pp_nhl_period_research_1226 import NOW, attach, item, offer, rows

FLAG = "SPORTS_NHL_PP_WINDOW_1229"


@pytest.fixture
def slate(db, monkeypatch, request):
    for flag in ("SPORTS_NHL_PP_KEEP_1227", "SPORTS_NHL_SHARED_PAGES_1226", "SPORTS_NHL_PP_BATCH_1226",
                 "SPORTS_NHL_PP_RESIDENT_1227", "SPORTS_NHL_PP_COMPANIONS_1226"):
        monkeypatch.setenv(flag, "1")
    _, roster = mr.discover.load()
    boxes, facts = details()
    src = next(b for b in boxes if b["player_id"] == roster[0]["id"])
    detail = next(b for b in facts if b["player_id"] == roster[0]["id"])
    base, extra, full, periods = [], [], [], []
    # 410 distinct skaters, 1,542 full games and 615 optional periods.
    for i in range(410):
        pid = "nhl:nhl:" + str(4000 + i)
        name = "Test Player" + chr(65 + i // 26) + chr(65 + i % 26)
        roster.append(dict(roster[0], id=pid, name=name))
        box = dict(src, player_id=pid)
        base.append(box)
        extra.append(dict(detail, player_id=pid, context=dict(detail["context"], base=splits.binding(box))))
        markets = ("goals", "assists", "shots_on_goal", "power_play_points")
        for j, stat in enumerate(markets[:4 if i < 312 else 3]):
            full.append(dict(offer("goals", scope="full_game"), stat=stat, label=stat.replace("_", " ").title(),
                             player_id="nhl:prizepicks:" + str(3000+i), player=name, offer_id=str(10000+i*10+j)))
        for j, stat in enumerate(("shots_on_goal", "goals")[:2 if i < 205 else 1]):
            periods.append(offer(stat, player_id="nhl:prizepicks:" + str(9000+i),
                                 player=name, offer_id=str(20000+i*10+j)))
    store.append(db / "history.db", base)
    store.append(db / "splits" / "history.db", extra)
    kept = getattr(request, "param", 57)
    if kept:
        seed = attach(db, full[:kept-17] + periods[:17])
        assert seed["counts"]["nhl_pp_facts_kept"] == kept
    at = member._iso(NOW)
    hot = [p["player_id"] for p in base[180:204]]
    pages = {}
    with store.history_batch(reuse_nhl=True) as read:
        for path in (db / "history.db", db / "splits" / "history.db"):
            read.prime_nhl(path, hot, at, time.monotonic()+5)
        read.bind_nhl(pages, at, False)
    assert len(pages) == 2
    before = {path: path.read_bytes() for path in db.rglob("*.bin")}
    original = mr._attach
    offers = full + periods
    seen = offers[0]["observed_at"]
    block = dict(sport="nhl", platform=wire.PP, seen=seen, main={}, other=[item(o) for o in offers])

    def run(on, *, pressure=True, stale=None, companion=.00040, seconds_left=3., lead=0., lag=0., stall=None):
        if not kept:
            (db / nhl_pp_facts.NAME).unlink(missing_ok=True)
        for path, blob in before.items():
            path.write_bytes(blob)
        handoff = deepcopy(pages)
        if stale:
            for path, saved in list(handoff.items()):
                if stale == "clock":
                    handoff[path] = (saved[0], seen, *saved[2:])
                elif stale == "stamp" or path.parent.name == "splits":
                    handoff[path] = (None, *saved[1:])
        start = time.monotonic()
        tick, cpu = [start], [0.]
        clock = SimpleNamespace(monotonic=lambda: tick[0])
        visits, hints, plan, late = [], [], [], []
        lookup = nhl_pp_keep.Kept.lookup

        def charge(seconds):
            cpu[0] += seconds
            tick[0] += seconds

        def checked(self, row, proof, detail, warm):
            # Charge the same work in both queues, including every added
            # local market. Keep the real 40 ms CPU and 80 ms wall cutoffs.
            charge(companion if warm else .00035)
            tick[0] += lag
            result = lookup(self, row, proof, detail, warm)
            if row.get("_nhl_pp_late"):
                late.append(row["offer"]["offer_id"])
            return result

        def observed(directory, sport, pending, as_of, room, seconds, history, *args):
            assert sport == "nhl" and as_of == at and len(pending) == 2157
            assert 400 * 2048 < room <= wire.MAX_WIRE < 2048 * len(pending)
            tick[0] += lead
            seconds -= lead

            @wraps(history)
            def traced(path, league, pid, limit, **lookup):
                assert tick[0] < start + 3
                visits.append((pid, path.parent.name == "splits"))
                result = history(path, league, pid, limit, **lookup)
                charge(.00020)
                if stall == "box" and path.parent.name != "splits":
                    tick[0] = start + 3.01
                if stall == "detail" and path.parent.name == "splits":
                    tick[0] = start + 3.01
                    raise ValueError("late decode failure")
                if pressure and pid not in hot:
                    # Simulated disk wait. Source data and validation are real.
                    tick[0] += .251
                return result

            def resident(path, cutoff):
                hints.append(path)
                return history.resident_nhl(path, cutoff)

            def planned(path, players, cutoff, deadline):
                plan.extend(players)
                return history.plan_nhl(path, players, cutoff, deadline)

            traced.resident_nhl, traced.plan_nhl = resident, planned
            if stall:
                traced.retry_nhl = lambda *a, **kw: pytest.fail("late split retry")
            return original(directory, sport, pending, as_of, room, seconds, traced, *args)

        doc = dict(sport="nhl", rows=[], counts={}, feeds={wire.PP: dict(at=seen, state="ok")})
        with monkeypatch.context() as patch:
            patch.setenv(FLAG, str(int(on)))
            for obj in (price_options, mr, nhl_pp_keep):
                patch.setattr(obj, "time", clock)
            patch.setattr(mr, "process_time", lambda: cpu[0])
            patch.setattr(nhl_pp_keep.Kept, "lookup", checked)
            patch.setattr(mr, "_attach", observed)
            price_options.attach(doc, {wire.PP: block}, NOW, member.MAX_BYTES, directory=db,
                                 seconds=seconds_left, nhl_handoff=handoff)
        assert not handoff
        assert doc["counts"]["nhl_pp_candidates"] == 2157
        if kept < 400:
            assert doc["counts"]["nhl_pp_fact_hits"] == kept
            assert doc["counts"]["nhl_pp_1p_fact_hits"] == (17 if kept else 0)
        assert len(price_options._encode(doc["research_prices"])) < wire.MAX_WIRE
        shown = rows(doc)
        assert [r["offer"]["offer_id"] for r in shown] == [o["offer_id"] for o in offers]
        logs = {r["row_id"]: r["research_log"] for r in shown if r.get("research_log")}
        assert len(logs) == doc["counts"]["nhl_pp_sent_logs"]
        assert not any("forecast" in r or "units" in r for r in shown)
        assert all(nhl_period.checked(r["offer"], r["research_log"], at) for r in shown
                   if r.get("research_log") and r["offer"]["scope"] == "first_period")
        return SimpleNamespace(logs=logs, visits=visits, hints=hints, hot=hot, plan=plan, counts=doc["counts"],
                               elapsed=tick[0] - start, raw=doc["research_prices"], late=late)
    return run


@pytest.mark.parametrize("slate", [1300], indirect=True)
def test_large_mixed_pass_finishes_pinned_games_without_an_extra_database_read(slate, monkeypatch):
    # 1,283 ready full-game lines and 17 ready period lines. The original
    # 2 KiB per candidate test can never fit 2,157 entries in the wire.
    args = dict(lead=1.95, lag=.00060, seconds_left=8.)
    with monkeypatch.context() as flags:
        flags.setenv("SPORTS_NHL_PP_MIXED_1229", "0")
        old = slate(True, **args)
    new = slate(True, **args)
    full = slate(True, pressure=False)
    assert old.counts["nhl_pp_1p_sent_logs"] == 0
    assert old.visits == new.visits == []
    assert old.logs.items() <= new.logs.items() <= full.logs.items()
    assert len(new.logs) == 1300
    assert new.counts["nhl_pp_1p_sent_logs"] == 17
    assert len(new.logs) + new.counts["nhl_pp_time_deferred"] == 2157
    assert 3 < new.elapsed <= 3.551
    assert new.counts["nhl_pp_finish_ms"] <= 550
    assert len(price_options._encode(new.raw)) <= wire.MAX_WIRE
    assert [v[:2] for v in new.raw[wire.PP]["other"]] == [v[:2] for v in old.raw[wire.PP]["other"]]


@pytest.mark.parametrize("slate", [1300], indirect=True)
def test_large_mixed_pass_obeys_spare_time_and_400_row_cap(slate):
    baseline = slate(True, lead=2.8)
    assert "nhl_pp_finish_ms" not in baseline.counts
    limited = slate(True, lead=2.8, seconds_left=8.)
    assert baseline.logs.items() <= limited.logs.items()
    # The lookup already underway at the cutoff counts toward the allowance.
    assert len(limited.late) == len(set(limited.late)) == 400
    assert len(limited.logs) - len(baseline.logs) == 399
    assert len(limited.logs) + limited.counts["nhl_pp_time_deferred"] == 2157
    assert limited.elapsed <= 3.551 and not limited.visits
    reserve = slate(True, lead=2.2, lag=.00060, seconds_left=6.04)
    assert 0 < reserve.counts["nhl_pp_finish_ms"] <= 40
    assert 3. <= reserve.elapsed <= 3.041 and not reserve.visits
    assert len(reserve.logs) + reserve.counts["nhl_pp_time_deferred"] == 2157
    spare = slate(True, lead=1.1, seconds_left=8.)
    assert "nhl_pp_finish_ms" not in spare.counts


@pytest.mark.parametrize("slate", [1300], indirect=True)
def test_mixed_late_pass_never_reopens_a_page_after_an_inflight_read(slate):
    args = dict(lead=1.5, lag=.00008, seconds_left=8., pressure=False)
    box = slate(True, stall="box", **args)
    assert box.counts["nhl_pp_finish_ms"] > 0
    assert len(box.visits) == 1 and not box.visits[0][1]
    detail = slate(True, stall="detail", **args)
    assert detail.counts["nhl_pp_finish_ms"] > 0
    assert detail.visits[-1][1] and detail.elapsed >= 3.009


def test_mixed_late_pass_requires_current_pins_and_existing_key():
    slot = object.__new__(nhl_pp_keep.Kept)
    slot.late_left, slot.late_stop = 1, 3.55
    slot.ready = {"exact": object()}
    row = {"_ladder_key": "exact"}
    slot.pinned = lambda: True, lambda: True
    assert slot.late_ready(row, 3.1)
    assert not slot.late_ready({"_ladder_key": "changed"}, 3.1)
    assert not slot.late_ready(row, 3.55)
    for good_box, good_rink in ((False, True), (True, False), (False, False)):
        slot.pinned = lambda: good_box, lambda: good_rink
        assert not slot.late_ready(row, 3.1)


@pytest.mark.parametrize("slate", [0, 57], indirect=True)
def test_cold_2157_with_kept_prefix_recovers_only_real_resident_lines(slate):
    old, new, full = slate(False), slate(True), slate(False, pressure=False)
    assert not old.hints and len(new.hints) == 2 and new.counts["nhl_pp_reordered"] > 0
    assert old.plan == new.plan == full.plan
    assert new.visits[0] == old.visits[0] and new.visits[0][0] not in new.hot
    assert [v for v in new.visits if v[0] not in new.hot] == old.visits
    assert old.logs.items() <= new.logs.items() <= full.logs.items()
    assert len(new.logs) >= len(old.logs) + 4 * len(new.hot)
    assert new.counts["nhl_pp_1p_sent_logs"] >= old.counts["nhl_pp_1p_sent_logs"]
    assert new.counts["nhl_pp_reused_box"] == new.counts["nhl_pp_reused_detail"] == len(new.hot)
    assert len(new.logs) + new.counts["nhl_pp_time_deferred"] == 2157
    assert len(full.logs) == 2157


@pytest.mark.parametrize("stale", ["stamp", "clock", "split"])
def test_changed_page_clock_or_missing_split_has_no_priority(slate, stale):
    old, new = slate(False, stale=stale), slate(True, stale=stale)
    assert new.hints and not new.counts.get("nhl_pp_reordered")
    assert new.plan == old.plan and new.visits == old.visits and new.logs == old.logs


@pytest.mark.parametrize("slate", [401], indirect=True)
def test_reserved_cold_turn_before_saved_periods_is_untouched(slate, monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_PP_TURNS_1230", "0")      # the later order has no such turn
    old, new = slate(False), slate(True)
    assert old.counts["nhl_pp_fact_hits"] >= 384
    assert not new.hints
    assert new.plan == old.plan and new.visits == old.visits and new.logs == old.logs


def test_ordinary_pass_does_not_use_window_or_reorder(slate):
    old, new = slate(False, pressure=False), slate(True, pressure=False)
    assert not new.hints and not new.counts.get("nhl_pp_reordered")
    assert new.plan == old.plan and new.visits == old.visits and new.logs == old.logs


def test_present_pages_never_replace_a_current_team_proof(slate):
    _, roster = mr.discover.load()
    target = "nhl:nhl:4180"
    next(p for p in roster if p["id"] == target)["team_id"] = 2
    new, full = slate(True), slate(False, pressure=False)
    assert len(new.hints) == 2 and new.counts["nhl_pp_reordered"]
    assert all(pid != target for pid, _ in new.visits)
    assert all(log["player_id"] != target for log in new.logs.values())
    assert new.logs.items() <= full.logs.items()


def test_saturated_optional_companions_keep_their_limits_and_regular_turns(slate):
    old, new = slate(False, companion=.0015), slate(True, companion=.0015)
    full = slate(False, pressure=False)
    assert new.plan == old.plan
    assert [v for v in new.visits if v[0] not in new.hot] == old.visits
    assert new.logs.items() <= full.logs.items()
    assert {k: r for k, r in old.logs.items() if r["scope"] == "full_game"}.items() <= new.logs.items()
    # At 1.5 ms per companion, the 27th check exhausts the 40 ms allowance.
    assert new.counts["nhl_pp_1p_warm"] == 27
    assert new.counts["nhl_pp_1p_sent_logs"] == 17 + 27
    assert new.counts["nhl_pp_1p_sent_logs"] >= old.counts["nhl_pp_1p_sent_logs"]


def test_window_boundaries_preserve_complete_players_and_saved_lines():
    from sports.tests.test_pp_nhl_priority_1226 import _entry
    saved = [_entry(1), _entry(2, period=True)]
    cold = [_entry(i, stat) for i in range(3, 153) for stat in ("goals", "assists", "shots_on_goal")]
    late = [_entry(601), _entry(602, period=True)]
    order, todo = saved + cold + late, cold + late
    ids = set(map(id, late))
    assert mr._pp_window(order, todo, ids, 399*2048) is None
    assert mr._pp_window(order, todo, ids, 900*2048) == (2, 452)
    assert mr._pp_window(order, todo, ids, 404*2048) == (2, 406)
    # The saved prefix consumes space. Stop before the last, partial skater.
    aliases = {id(r): r["offer"]["player_id"] for r in cold}
    assert mr._pp_window_end(order, aliases, 5, 406, 400*2048) == 404
    aliases.pop(id(cold[17]))
    assert mr._pp_window_end(order, aliases, 5, 406, 400*2048) == 5
    mixed = order.copy()
    mixed[7], mixed[1] = mixed[1], mixed[7]
    assert mr._pp_window(mixed, todo, ids, 450*2048) is None
    for edit in (dict(cold[0], forecast={}), _entry(7, platform="underdog")):
        assert mr._pp_window([edit] + cold, [edit] + cold, (), 450*2048) is None
