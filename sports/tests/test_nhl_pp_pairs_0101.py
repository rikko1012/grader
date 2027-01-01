"""Two stamped sources, all 804 prices. No extra player or database reads."""
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
import json

from sports.tests.nhl_period_case import details
from sports.tests.test_pp_nhl_period_research_1226 import ASOF, AT, NEXT, QUOTED, item, offer

from offer_contracts import new_sports_prices as wire, nhl_period
from sports.new_sports import nhl_pp_pairs as pairs, nhl_pp_relay as relay, price_options, store
from sports.tests.test_nhl_pp_relay_0101 import build, run
from sports.tests.test_nhl_pp_turns_1230 import board, clock, db  # noqa: F401


def test_two_pinned_histories_complete_only_the_24_remaining_terms(board, clock, monkeypatch):
    offers, saved = build(board)
    monkeypatch.setenv(relay.SWITCH, "1")
    monkeypatch.setenv(pairs.SWITCH, "0")  # exercise the helper explicitly, just once
    original, batch = store.history_batch, relay.batch
    split_path = board.db / "splits" / "history.db"
    split, sql, elapsed = [], [], []

    @contextmanager
    def both(*args, **kwargs):
        with original(*args, **kwargs) as h:
            prime, bind = h.prime_nhl, h.bind_nhl

            def prepare(path, ids, at, deadline):
                prime(path, ids, at, deadline)
                if path == board.db / "history.db":
                    prime(split_path, ids, at, deadline)

            def save(pages, at, prices, *args):
                if prices:
                    split.append(pages[split_path])
                return bind(pages, at, prices, *args)

            h.prime_nhl, h.bind_nhl = prepare, save
            yield h

    def finish(inputs, history, path, primary, refs, rows, columns, seen, at, stop, tick, receipt, cpu_end):
        shared = min(stop, tick() + relay.SECONDS)
        box = batch(inputs, history, path, primary, refs, rows, columns, seen, at, stop, tick, receipt, cpu_end)
        assert len(box) == 105
        connections = [history.nhl_fact_source(p, at)[3] for p in (path, split_path)]
        for con in connections:
            con.set_trace_callback(sql.append)
        try:
            start = perf_counter()
            added = pairs.batch(inputs, history, path, primary, split[0], refs, rows, columns + box,
                                seen, at, shared, tick, receipt, cpu_end)
            elapsed.append(perf_counter() - start)
        finally:
            for con in connections:
                con.set_trace_callback(None)
        assert [extra[3]["scope"] for _, extra, *_ in added] == ["full_game"] * 19 + ["first_period"] * 5
        return box + added

    _, before = run(board, offers, saved)
    monkeypatch.setattr(store, "history_batch", both)
    monkeypatch.setattr(relay, "batch", finish)
    doc, after = run(board, offers, saved)
    counts = doc["counts"]
    assert len(before) == 780 and len(after) == 804, counts
    assert all(after[k] == v for k, v in before.items())
    assert not sql and len(elapsed) == 1
    assert counts["nhl_pp_box_reads"] == counts["nhl_pp_detail_reads"] == 2
    assert counts["nhl_pp_fact_hits"] == 673 and counts["nhl_pp_1p_sent_logs"] == 184
    assert counts["nhl_pp_time_deferred"] == counts["nhl_pp_1p_time_deferred"] == 0
    fresh = [row for k, row in after.items() if k not in before]
    assert Counter(r["offer"]["stat"] for r in fresh) == {"power_play_points":19, "goals":5}
    for r in fresh:
        o, log = r["offer"], r["research_log"]
        assert log["verified_splits"] is True and "point" not in log and "forecast" not in r
        if o["scope"] == "first_period":
            assert nhl_period.checked(o, log, r["quote"]["evaluated_at"])
    assert len(price_options._encode(doc["research_prices"])) <= wire.MAX_WIRE
    print("Pinned pair finish", round(elapsed[0]*1000, 2), "ms")


def test_warm_split_never_falls_through_and_unverified_period_is_never_zero():
    boxes, facts = details()
    pid = "nhl:nhl:4"
    b, f = (next(row for row in page if row["player_id"] == pid) for page in (boxes, facts))
    o = offer("goals")
    ref = item(o)
    row = dict(offer=o, price_ladder_only=True, _ladder_key=wire.digest([ref[0], ref[1][1]]))
    event = dict(sport="nhl", id="nhl:nhl:900", source="nhl", observed_at=AT, start=NEXT, status="scheduled",
                 teams=[dict(id=1, aliases=["AAA"]), dict(id=2, aliases=["BBB"])])
    player = dict(sport="nhl", id=pid, name=o["player"], team_id=1, observed_at=AT, role="D")
    path = Path("nhl/history.db")
    base = ("box", ASOF, {pid:[(json.dumps(b), None, "a"*64)]})
    detail = ("split", ASOF, {})
    live, reads, packet = [True], [], [f]
    alive = lambda: live[0]

    def warm(p, who, *, as_of, period):
        assert p == path.parent / "splits/history.db" and who == pid and as_of == ASOF and period is True
        reads.append(who)
        return packet

    history = SimpleNamespace(warm_nhl=warm, resident_nhl=lambda *_: {pid},
                              nhl_fact_source=lambda p, _: ("box" if p == path else "split", {}, alive))
    reader = SimpleNamespace(hits=673, at=ASOF, seen=wire.ts(QUOTED),
                             box=SimpleNamespace(stamp=wire.digest("box")), rink=SimpleNamespace(stamp=wire.digest("split")))
    waited = SimpleNamespace(had=set())
    args = dict(inputs=(reader, (alive, alive), waited, {}, [event], [player], {}), history=history, path=path,
                primary_boxes=base, primary_split=detail, refs=[ref], rows=[row], previous=[], seen=QUOTED,
                checked=ASOF, stop=.125, clock=lambda:0., receipt=price_options._full_receipt, cpu_end=float("inf"))

    def check(**changes):
        return pairs.batch(**dict(args, **changes))

    for changes in (dict(primary_split=None), dict(primary_split=("other", ASOF, {})),
                    dict(primary_boxes=("box", QUOTED, {})), dict(stop=0.), dict(cpu_end=0.),
                    dict(rows=[dict(row, source_lock=ASOF)]), dict(rows=[dict(row, _nhl_attempted=True)]),
                    dict(rows=[dict(row, _ladder_key="x")]), dict(rows=[row, row], refs=[ref, ref])):
        assert not check(**changes)
    assert not reads and not waited.had
    for bad in (dict(source="other"), dict(player_id="nhl:nhl:2"), dict(team=2),
                dict(known_at=NEXT), dict(observed_at=NEXT), dict(context=dict(f["context"], base="other")),
                dict(context=dict(f["context"], first_period_score=None)),
                dict(context=dict(f["context"], first_period=[0, 2, 6, "D"]))):
        packet[:] = [dict(f, **bad)]
        assert not check()
    packet[:] = []
    assert not check()
    packet[:] = [f]

    def closed(*values):
        live[0] = False
        return price_options._full_receipt(*values)

    assert not check(receipt=closed)
    assert not live[0] and not waited.had
    live[0] = True
    got = check()
    assert len(got) == 1 and got[0][1][3]["games"][0][3] == 1
    assert waited.had == {row["_ladder_key"][:16]}


def test_both_switches_use_same_deadline_and_preserve_all_existing_terms(board, clock, monkeypatch):
    offers, saved = build(board)
    original = store.history_batch
    split_path = board.db / "splits" / "history.db"

    @contextmanager
    def both(*args, **kwargs):
        with original(*args, **kwargs) as h:
            prime = h.prime_nhl

            def prepare(path, ids, at, deadline):
                prime(path, ids, at, deadline)
                if path == board.db / "history.db":
                    prime(split_path, ids, at, deadline)

            h.prime_nhl = prepare
            yield h

    monkeypatch.setattr(store, "history_batch", both)
    baseline = {}
    for boxes, scoring, expected in [("0", "1", 675), ("1", "0", 780), ("1", "1", 804)]:
        monkeypatch.setenv(relay.SWITCH, boxes)
        monkeypatch.setenv(pairs.SWITCH, scoring)
        doc, got = run(board, offers, saved)
        assert len(got) == expected and all(got[k] == v for k,v in baseline.items())
        assert doc["counts"]["nhl_pp_box_reads"] == doc["counts"]["nhl_pp_detail_reads"] == 2
        assert doc["counts"]["nhl_pp_time_deferred"] == 804 - expected
        assert doc["counts"]["nhl_pp_1p_sent_logs"] == (184 if expected == 804 else 179)
        assert doc["counts"].get("nhl_pp_column_logs", 0) == expected - 675
        if expected == 804:
            assert Counter(r["offer"]["stat"] for k,r in got.items() if k not in baseline) == {
                "goals":5, "power_play_points":19}
            assert all(r["research_log"]["verified_splits"] is True and not r.get("forecast")
                       and not r.get("slip_ok") and not r.get("units") for k,r in got.items() if k not in baseline)
        baseline = got
