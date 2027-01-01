"""A busy worker with new alt skater prices can still have all the exact games loaded."""
from collections import Counter
from datetime import timedelta
from time import monotonic

import pytest

from sports.new_sports import member, nhl_pp_relay, price_options, store
from sports.tests.test_nhl_pp_turns_1230 import board, clock, db  # noqa: F401
from sports.tests.test_pp_nhl_period_research_1226 import NOW, item, rows, wire

SWITCH = "SPORTS_NHL_PP_RELAY_0101"


def build(board):
    # 673 verified, 2 new power-play lines, 124 full games and 5 periods still waiting.
    start = len(board.boxes)
    for i in range(start, 179):
        board.offers.extend(board.skater(i))
    store.append(board.db / "history.db", board.boxes[start:])
    store.append(board.db / "splits" / "history.db", board.facts[start:])
    slots = {r["stat"]: j for j, r in enumerate(board.offers[:5]) if j}

    def market(stat, label, first, end, base):
        return [dict(board.offers[5*i], stat=stat, label=label, offer_id=str(base+i)) for i in range(first, end)]

    def periods(stat, first, end):
        return [board.offers[5*i+slots[stat]] for i in range(first, end)]

    offers = (board.offers[:875:5] + market("points", "Points", 0, 80, 30000)
              + market("assists", "Assists", 0, 68, 31000) + market("shots_on_goal", "Shots On Goal", 0, 113, 32000)
              + market("power_play_points", "Power Play Points", 21, 79, 33000)
              + periods("goals", 0, 78) + periods("shots_on_goal", 78, 135) + periods("points", 135, 179))
    board.price = 0
    assert len(board.work(0, offers)) == 673
    saved = {p: p.read_bytes() for p in board.db.glob(".nhl-pp-*.bin")}
    offers += (market("power_play_points", "Power Play Points", 0, 21, 33000)
               + board.offers[875::5] + market("points", "Points", 80, 135, 30000)
               + market("assists", "Assists", 68, 114, 31000) + periods("goals", 78, 83))

    return offers, saved


def run(board, offers, saved, *, delta=90):
    for path, data in saved.items():
        path.write_bytes(data)
    board.price = 1.55
    board.clock[0] = 0
    board.read.clear()
    now = NOW + timedelta(seconds=delta)
    at = member._iso(now)
    for p in board.roster:
        p["observed_at"] = wire.iso(now.timestamp()-5)
    seen = wire.iso(now.timestamp() - 1)
    block = dict(sport="nhl", platform=wire.PP, seen=seen, main={},
                 other=[item(dict(o, observed_at=seen)) for o in offers])
    doc = dict(sport="nhl", rows=[], counts={}, feeds={wire.PP:dict(at=seen, state="ok")})
    pages = {}
    pids = [r["player_id"] for r in board.boxes]
    with store.history_batch(reuse_nhl=True) as h:
        h.collect_nhl_splits(board.db / "splits" / "history.db", at)
        h.prime_nhl(board.db / "history.db", pids, at, monotonic() + 5)
        h.bind_nhl(pages, at, False)
    assert pages
    price_options.attach(doc, {wire.PP:block}, now, 12 * 1024 * 1024, directory=board.db, seconds=9, nhl_handoff=pages)
    assert not pages
    got = {r["offer"]["offer_id"]:r for r in rows(doc, now)}
    assert len(got) == len(offers)
    return doc, {k: v for k, v in got.items() if v.get("research_log")}


def test_skater_boxes(board, clock, monkeypatch):
    offers, saved = build(board)
    monkeypatch.setenv(SWITCH, "0")
    old, before = run(board, offers, saved)
    monkeypatch.setenv(SWITCH, "1")
    original = nhl_pp_relay.batch
    statements = []
    times = []

    def trace(inputs, history, path, primary, refs, bare, columns, seen, at, stop, tick, receipt, cpu_end):
        assert nhl_pp_relay.process_time() < cpu_end
        before = monotonic()
        con = history.nhl_fact_source(path, at)[3]
        con.set_trace_callback(statements.append)
        try:
            return original(inputs, history, path, primary, refs, bare, columns, seen, at, stop, tick, receipt, cpu_end)
        finally:
            con.set_trace_callback(None)
            times.append(monotonic() - before)

    monkeypatch.setattr(nhl_pp_relay, "batch", trace)
    doc, after = run(board, offers, saved)
    assert not statements and len(times) == 1
    assert len(before) == 675, old["counts"]
    assert len(after) == 780, (len(after), doc["counts"])
    assert all(after[k] == v for k, v in before.items())
    added = [r for k, r in after.items() if k not in before]
    assert Counter(r["offer"]["stat"] for r in added) == {"goals":4, "assists":46, "points":55}
    assert all(r["research_log"]["scope"] == "full_game" and not r.get("forecast")
               and "point" not in r["research_log"] for r in added)
    for name in ("nhl_pp_box_reads", "nhl_pp_detail_reads", "nhl_pp_1p_sent_logs", "nhl_pp_fact_hits"):
        assert old["counts"][name] == doc["counts"][name]
    assert doc["counts"]["nhl_pp_column_logs"] == 105
    assert doc["counts"]["nhl_pp_time_deferred"] == 24
    assert doc["counts"]["nhl_pp_1p_time_deferred"] == 5
    assert doc["counts"]["nhl_pp_1p_sent_logs"] == 179
    assert doc["counts"]["nhl_pp_box_reads"] == doc["counts"]["nhl_pp_detail_reads"] == 2
    assert len(price_options._encode(doc["research_prices"])) <= wire.MAX_WIRE
    print("Pinned box finish", round(times[0]*1000, 1), "ms")


def test_same_cutoff_binding_and_turn_limits(board, clock, monkeypatch):
    offers, saved = build(board)
    monkeypatch.setenv(SWITCH, "1")
    original = nhl_pp_relay.batch
    called = []

    def probe(inputs, history, path, primary, refs, bare, columns, seen, at, stop, tick, receipt, cpu_end):
        calls = dict(inputs=inputs, history=history, path=path, primary=primary, refs=refs, rows=bare,
                     previous=columns, seen=seen, checked=at, stop=stop, clock=tick, receipt=receipt, cpu_end=cpu_end)

        def run_case(**changes):
            return original(**dict(calls, **changes))

        broad = run_case()
        assert len(broad) == 105
        key, _, _, row, proof = broad[0]
        calls.update(refs=[key], rows=[row])
        assert len(run_case()) == 1
        assert not run_case(cpu_end=0)
        assert not run_case(primary=None)
        assert not run_case(primary=("other", *primary[1:]))
        assert not run_case(primary=(primary[0], seen, *primary[2:]))
        assert not run_case(stop=tick() + .005)
        assert not run_case(inputs=(inputs[0], [lambda: False], *inputs[2:]))
        assert not run_case(rows=[dict(row, _nhl_attempted=True)])
        assert not run_case(rows=[dict(row, forecast={})])
        assert not run_case(rows=[dict(row, link={"event_id":"nhl:nhl:1"})])
        assert not run_case(rows=[dict(row, source_lock=seen)])
        assert not run_case(rows=[dict(row, _ladder_key="b"*64)])
        assert not run_case(rows=[row, row], refs=[key, key])
        assert not run_case(previous=broad)
        assert not run_case(seen=wire.iso(wire.ts(at) - wire.LIFE))
        assert not run_case(refs=[[key[0], key[1], ["lock", seen, seen, None]]])
        assert not run_case(refs=[[[*key[0], None], key[1], None]])
        assert not run_case(inputs=(inputs[0], inputs[1], inputs[2], {id(row)}, *inputs[4:]))
        assert not run_case(inputs=(*inputs[:4], [], [], {}))
        for k, v in (("provider_event_id", "nhl:prizepicks:12345"), ("provider_player_id", "nhl:prizepicks:987"),
                     ("roster_basis", True), ("delayed_slot", True), ("player_observed_at", board.box["start"])):
            assert not nhl_pp_relay._valid(row["offer"], dict(proof, proof=dict(proof["proof"], **{k:v})), at)
        assert not nhl_pp_relay._valid(row["offer"], dict(proof, role="G"), at)
        assert not nhl_pp_relay._valid(row["offer"], dict(proof, source_start=seen), at)

        live = [True]
        def late_seal(*a):
            live[0] = False
            return receipt(*a)
        assert not run_case(inputs=(inputs[0], [lambda: live[0]], *inputs[2:]), receipt=late_seal)
        assert not live[0]
        start = tick()
        def pause(*a):
            clock[0] += 1.35
            return receipt(*a)
        assert not run_case(receipt=pause)
        clock[0] = start
        produce = nhl_pp_relay.research.nhl_price_reader()
        def slow_read(*args):
            clock[0] += .15
            return produce(*args)
        with monkeypatch.context() as m:
            m.setattr(nhl_pp_relay.research, "nhl_price_reader", lambda: slow_read)
            assert not run_case(receipt=lambda *a: pytest.fail("late seal"))
        clock[0] = start
        called.append(True)
        return []

    monkeypatch.setattr(nhl_pp_relay, "batch", probe)
    _, after = run(board, offers, saved)
    assert called == [True] and len(after) == 675


def test_box_requires_real_previously_known_completed_skater_game(board):
    r = board.box
    check = lambda row: nhl_pp_relay._skater([row], r["player_id"], NOW.timestamp(), NOW.timestamp() - 1)
    assert check(r)
    for changes in (dict(team=r["opponent"]), dict(source="other"), dict(sport="other"), dict(player_id="nhl:nhl:511"),
                    dict(scope="first_period"), dict(known_at=wire.iso(NOW.timestamp()+1)),
                    dict(observed_at=r["start"]), dict(event_id="not-an-event"), dict(start=wire.iso(NOW.timestamp()-1))):
        assert not check(dict(r, **changes))
    for changes in (dict(position="G"), dict(role="goalie"), dict(completed=False), dict(did_not_play=True),
                    dict(participation="did_not_play")):
        assert not check(dict(r, context=dict(r["context"], **changes)))
