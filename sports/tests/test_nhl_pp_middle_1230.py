"""The Dec 30 PP queue had 948 full-game alternatives and 607 first periods."""
from datetime import timedelta

import pytest

from offer_contracts import new_sports_prices as wire, nhl_period
from sports.new_sports import member_research as mr, nhl_pp_keep as keep, price_options, splits, store
from sports.tests.nhl_period_case import details
from sports.tests.test_nhl_pp_facts_1227 import db  # noqa: F401
from sports.tests.test_nhl_pp_keep_1227 import clock  # noqa: F401
from sports.tests.test_pp_nhl_period_research_1226 import NOW, offer, attach

SWITCH = "SPORTS_NHL_PP_MIDDLE_1230"
GROUPS = "SPORTS_NHL_PP_PERIOD_FRAMES_1230"
ROOMY = "SPORTS_NHL_PP_ROOMY_1230"
EARLY = "SPORTS_NHL_PP_EARLY_1230"
AT = NOW + timedelta(seconds=82)


@pytest.fixture
def board(db, clock, monkeypatch):
    monkeypatch.setattr(keep, "time", mr.time)
    monkeypatch.setattr(price_options, "time", mr.time)
    _, roster = mr.discover.load()
    boxes, facts = details()
    template = next(x for x in boxes if x["player_id"] == roster[0]["id"])
    detail = next(x for x in facts if x["player_id"] == roster[0]["id"])
    full, periods, base, extra = [], [], [], []
    for i in range(316):
        pid, name = f"nhl:nhl:{4000+i}", "Player " + chr(65+i//26) + chr(65+i%26)
        roster.append(dict(roster[0], id=pid, name=name))
        box = dict(template, player_id=pid)
        base.append(box)
        extra.append(dict(detail, player_id=pid, context=dict(detail["context"], base=splits.binding(box))))
        for j, stat in enumerate(("goals", "assists", "shots_on_goal")):
            full.append(dict(offer(stat, scope="full_game"), player=name, player_id=f"nhl:prizepicks:{3000+i}",
                             offer_id=str(10000+i*10+j)))
        for j, stat in enumerate(("shots_on_goal", "goals")[:2 if i < 291 else 1]):
            periods.append(dict(offer(stat), player=name, player_id=f"nhl:prizepicks:{9000+i}",
                                offer_id=str(20000+i*10+j)))
    store.append(db / "history.db", base)
    store.append(db / "splits" / "history.db", extra)
    offers = full + periods
    assert len(full) == 948 and len(periods) == 607
    assert attach(db, offers, seconds=9)["counts"]["nhl_pp_facts_kept"] == 1555
    saved = {path: path.read_bytes() for path in db.glob(".nhl-pp-*.bin")}
    original, lookup = mr._attach, keep.Kept.lookup

    def replay(on=True, *, cut=1405.5, seconds=9, stale=None, pressure=True, limit=12*1024*1024,
               changed=False, cost=.001, grouped=True, roomy=False, lead=1.55):
        # Simulate an ordinary time stop inside the final 149 periods.
        # Both source stores and all offer / identity checks are real.
        clock[0] = 0.
        for path, data in saved.items():
            path.write_bytes(data)
        issued = []
        current = offers[:747] + offers[948:] if roomy else offers

        def delay(directory, sport, pending, at, room, left, history, *args):
            assert len(pending)*2048 <= wire.MAX_WIRE and (room >= len(pending)*2048) == roomy
            clock[0] += lead
            approved = original(directory, sport, pending, at, room, left-lead, history, *args)
            if stale == "seal":
                clock[0] = 3.55
            if stale == "lock":
                pending[-1]["source_lock"] = wire.iso(AT.timestamp()+60)
            if stale == "excluded":
                for row, key in zip(pending[-4:], ("schedule_difference", "participants", "late_roster_at", "prior_only")):
                    assert row["_nhl_period_finish"]
                    row["research_log"][key] = True
            return approved

        def checked(reader, row, proof, detail, warm):
            if pressure:
                clock[0] += (3-lead)/cut if clock[0] < 3 else cost
            result = lookup(reader, row, proof, detail, warm)
            if row.get("_nhl_period_finish") or row.get("_nhl_full_finish"):
                issued.append(row["offer"]["offer_id"])
                if stale == "pin":
                    reader.pinned = reader.pinned[0], lambda: False
                if stale == "deadline":
                    clock[0] = reader.late_stop
            return result

        with monkeypatch.context() as mp:
            mp.setattr(mr, "_attach", delay)
            mp.setattr(keep.Kept, "lookup", checked)
            mp.setenv(SWITCH, str(int(on)))
            mp.setenv(GROUPS, str(int(grouped)))
            result = attach(db, current, now=AT, seconds=seconds, limit=limit)
        counts, block = result["counts"], result["research_prices"][wire.PP]
        assert len(block["other"]) == len(current) and len(price_options._encode(result)) <= limit
        assert len(price_options._encode(result["research_prices"])) <= wire.MAX_WIRE
        if not changed:
            assert counts["nhl_pp_box_reads"] == counts["nhl_pp_detail_reads"] == 0
        return block, counts, issued

    return replay, offers, roster


def test_317_period_slate_can_complete_the_last_118_verified_rows(board, clock, monkeypatch):
    replay, offers, _ = board
    # Same interruption as the 07:40:25 worker. Keep the ordinary
    # first-period prefix at 199 successes, then run out of read time.
    del offers[948 + 317:]
    args = dict(roomy=True, cut=747 + 198.5, cost=.001)
    complete, _, _ = replay(pressure=False, **args)
    with monkeypatch.context() as mp:
        mp.setenv("SPORTS_NHL_PP_SMALL_1231", "0")
        before, prior, _ = replay(**args)
    assert prior["nhl_pp_1p_time_deferred"] == 118
    assert prior["nhl_pp_1p_sent_logs"] == 199
    fresh, counts, issued = replay(**args)
    assert len(issued) == 118
    assert counts["nhl_pp_1p_sent_logs"] == 317
    assert fresh == complete and clock[0] <= 3.55
    assert all(a[:2] == b[:2] and (not a[2] or a[2] == b[2])
               for a, b in zip(before["other"], fresh["other"], strict=True))
    for stale in ("pin", "deadline", "seal"):
        interrupted, _, _ = replay(stale=stale, **args)
        assert interrupted == before
    # A shortened slate with no verified period yet cannot use the
    # larger slate's early-start path, even after 400 full-game hits.
    assert not replay(roomy=True, cut=543.5)[2]


def test_only_verified_periods_finish_without_changing_any_ordinary_result_or_expiry(board, clock):
    replay, offers, _ = board
    normal, _, _ = replay(pressure=False)
    old, prior, _ = replay(False)
    fresh, counts, issued = replay()
    assert prior["nhl_pp_1p_time_deferred"] == len(issued) == 149
    assert prior["nhl_pp_1p_sent_logs"] == 458 and counts["nhl_pp_1p_sent_logs"] == 607
    assert 3 < clock[0] <= 3.55 and fresh == normal
    assert 0 < counts["nhl_pp_finish_ms"] <= 550
    seen = fresh["seen"]
    for before, current in zip(old["other"], fresh["other"], strict=True):
        assert before[:2] == current[:2]
        if before != current:
            assert before[2] is None
            offer_now = wire.unpack("nhl", seen, current[0])
            _, checked, lock, log = current[2]
            assert checked == AT.isoformat() and lock is None and offer_now["offer_id"] in issued
            assert offer_now["scope"] == "first_period" and nhl_period.checked(offer_now, log, checked)
            assert "point" not in log
            expires = wire.ts(seen) + wire.LIFE
            live = wire.extra("nhl", seen, current, expires-.01, wire.proof_life(fresh))[0]
            assert live["research_log"] == log and not live.get("forecast")
            assert not wire.extra("nhl", seen, current, expires, wire.proof_life(fresh))
    # In a second real sample the worker only reached 13 periods. A
    # productive pass must still stop at the existing 400-turn maximum.
    _, counts, issued = replay(cut=960.5, grouped=False)
    assert counts["nhl_pp_1p_sent_logs"] == 13+400 and len(issued) == 400


def test_the_open_skater_frame_can_finish_its_other_markets_before_cache_writes(board, monkeypatch, clock):
    replay, _, _ = board
    normal = replay(pressure=False)[0]
    save = keep.Kept.save

    def slow_cache(self, pending):
        clock[0] += .8
        return save(self, pending)

    monkeypatch.setattr(keep.Kept, "save", slow_cache)
    # Same relative cutoff as the 13/607 worker. Each late check still
    # consumes time, even if the previous market decoded this skater.
    old, m, _ = replay(False, cut=960.5, cost=.00055)
    assert m["nhl_pp_1p_sent_logs"] == 13
    _, m, _ = replay(cut=960.5, cost=.00055, grouped=False)
    assert m["nhl_pp_1p_sent_logs"] == 413
    complete, m, extra = replay(cut=960.5, cost=.00055)
    assert clock[0] > 3.55 and len(extra) == 594 and m["nhl_pp_1p_sent_logs"] == 607
    assert complete == normal and complete["other"][:948] == old["other"][:948]
    # Sharing an already open frame cannot buy more wall time.
    # Isolate the lookup deadline from the subsequent independent
    # column receipt pass. The latter does not use a lookup turn.
    with monkeypatch.context() as mp:
        mp.setenv("SPORTS_NHL_PP_COLUMNS_1230", "0")
        partial, m, _ = replay(cut=960.5, cost=.002)
    assert 13 < m["nhl_pp_1p_sent_logs"] <= 13+225
    assert all(not a[2] or a == b for a, b in zip(old["other"], partial["other"], strict=True))


def test_the_last_turn_is_one_frame_one_provider_and_one_offer_per_stat():
    reader = object.__new__(keep.Kept)
    reader.periods_only = True
    reader.late_left, reader.late_stop = 0, 3.45
    reader.ready = {"a": (True, 12), "other": (True, 13)}
    reader.open = 12, object()
    reader.pinned = lambda: True, lambda: True
    o = offer("goals")
    reader.period_group = reader.open, o["event_id"], o["player_id"], {"shots_on_goal"}
    row = dict(offer=o, price_ladder_only=True, _ladder_key="a")
    assert reader.late_ready(row, 3.1)
    assert not reader.late_ready(row, 3.45)
    assert not reader.late_ready(dict(row, source_lock="closed"), 3.1)
    assert not reader.late_ready(dict(row, _ladder_key="other"), 3.1)
    for name, value in (("event_id", "other"), ("player_id", "other"), ("scope", "full_game"),
                        ("stat", "shots_on_goal")):
        assert not reader.late_ready(dict(row, offer=dict(o, **{name: value})), 3.1)
    reader.open = 12, object()
    assert not reader.late_ready(row, 3.1)


def test_roomy_board_only_arms_when_the_original_finish_declines_for_time(board, monkeypatch, clock):
    replay, offers, _ = board
    args = dict(roomy=True, cut=759.5, cost=.00055)
    normal, _, _ = replay(pressure=False, **args)
    slow = dict(args, lead=2.15, cost=.002)
    with monkeypatch.context() as mp:
        mp.setenv(ROOMY, "0")
        ordinary, baseline, _ = replay(**args)
        active = replay(**slow)
    assert baseline["nhl_pp_1p_sent_logs"] == 13
    assert "nhl_pp_finish_ms" not in baseline
    for lead in (1.55, 2.0):
        current, counts, issued = replay(lead=lead, **args)
        assert current == normal and current["other"][:747] == ordinary["other"][:747]
        assert counts["nhl_pp_1p_sent_logs"] == 607 and len(issued) == 594
        assert 3 < clock[0] < 3.55 and 0 < counts["nhl_pp_finish_ms"] <= 450
    current, counts, issued = replay(**slow)
    assert current == active[0] and not issued and not active[2]
    assert 13 < counts["nhl_pp_1p_sent_logs"] < 607
    assert counts["nhl_pp_finish_ms"] == active[1]["nhl_pp_finish_ms"] > 0  # no second finish
    with monkeypatch.context() as mp:
        mp.setenv(EARLY, "0")
        assert replay(roomy=True, cut=700.5)[2] == []  # original policy without a period hit
    assert replay(False, **args)[0] == ordinary
    for case in ("pin", "deadline", "seal"):
        assert replay(stale=case, **args)[0] == ordinary
    # A prior full ledger contains 201 more full-game offers and one
    # removed period. The final active period has new terms.
    removed = offers.pop()
    offers[-1] = dict(offers[-1], revision="b"*64)
    changed, _, _ = replay(changed=True, **args)
    ids = {entry[0][wire.OFFER.index("offer_id")] for entry in changed["other"]}
    assert removed["offer_id"] not in ids and not changed["other"][-1][2]
    assert ids == {o["offer_id"] for o in offers[:747] + offers[948:]}


def test_roomy_board_keeps_the_original_total_readiness_gate(monkeypatch, clock):
    monkeypatch.setattr(keep, "time", mr.time)
    clock[0] = 1.55
    reader = object.__new__(keep.Kept)
    reader.at, reader.seen = AT.isoformat(), NOW.timestamp()
    reader.sound = reader.box = reader.rink = True
    reader.stale, reader.spare = 0, {}
    reader.pinned = lambda: True, lambda: True
    rows = [{"offer": {"scope": "full_game" if i < 800 else "first_period"}, "_ladder_key": i}
            for i in range(1400)]
    # 75% of full games and 449 periods, one short of 75% of all rows.
    reader.ready = set(range(600)) | set(range(800, 1249))
    metrics = {"_nhl_pp_finish_at": 4, "_nhl_pp_roomy_periods": (3.45, lambda: None)}
    assert reader.finish(rows, 3, metrics) == 3 and "_nhl_pp_finish_periods" not in metrics
    reader.ready.add(1249)
    metrics = {"_nhl_pp_finish_at": 4, "_nhl_pp_roomy_periods": (3.45, lambda: None)}
    assert reader.finish(rows, 3, metrics) == 3 and metrics["_nhl_pp_finish_periods"] == 3.45


def test_incomplete_pins_locks_terms_and_unproven_identities_never_gain_a_period(board, monkeypatch):
    replay, offers, roster = board
    base, _, _ = replay(False)
    for case in ("pin", "deadline"):
        current, _, issued = replay(stale=case)
        assert len(issued) == 1 and current == base
    current, _, issued = replay(stale="seal")
    assert issued and current == base
    current, _, _ = replay(stale="lock")
    assert current["other"][-1][2][2:] == [wire.iso(AT.timestamp()+60), None]
    current, _, _ = replay(stale="excluded")
    assert all(not entry[2] for entry in current["other"][-4:])
    for name in ("SPORTS_NHL_PP_MIXED_1229", "SPORTS_NHL_PP_FINISH_1229", "SPORTS_NHL_PP_SEAL_1229",
                 wire.PROOF_SWITCH):
        with monkeypatch.context() as mp:
            mp.setenv(name, "0")
            assert replay()[2] == []
    for case in ({"seconds": 6}, {"cut": 398.5}, {"limit": wire.MAX_WIRE+1024}):
        assert replay(**case)[2] == []
    # Three distinct late skaters. A term change, ambiguity and a changed
    # official role each prevent the corresponding current proof.
    offers[-1] = dict(offers[-1], revision="b"*64)
    roster.append(dict(roster[-2], id="nhl:nhl:99001"))
    roster[-4]["role"] = "C"
    ordinary, prior, _ = replay(False, changed=True)
    current, counts, issued = replay(changed=True)
    # A changed role can force the original full-game query before the
    # ordinary cutoff. No new query can be issued in the period finish.
    for key in ("nhl_pp_box_reads", "nhl_pp_detail_reads"):
        assert prior[key] == counts[key]
    assert ordinary["other"][:948] == current["other"][:948]
    assert issued and all(not item[2] for item in current["other"][-3:])
    assert current["other"][-1][0] != base["other"][-1][0]


def test_pinned_finish_at_544_full_hits_before_the_first_period(board, clock, monkeypatch):
    replay, _, _ = board
    # The observed interruption left 544 full-game alternatives and
    # no periods. The fixture has 948 and 607 available, respectively.
    args = dict(cut=543.5, cost=.00018)
    with monkeypatch.context() as mp:
        mp.setenv(EARLY, "0")
        old, before, extra = replay(**args)
        assert before["nhl_pp_sent_logs"] == 544 and before["nhl_pp_1p_sent_logs"] == 0 and not extra
        assert not replay(cut=800.5)[2]
    current, after, issued = replay(**args)
    assert after["nhl_pp_sent_logs"] == 948+530 and len(issued) == 404+530
    assert after["nhl_pp_1p_sent_logs"] == 530  # 135 full player turns, 265 two-stat period turns
    assert 3 < clock[0] < 3.55 and 0 < after["nhl_pp_finish_ms"] <= 450
    normal = replay(pressure=False)[0]
    for prior, sent, ordinary in zip(old["other"], current["other"], normal["other"], strict=True):
        assert prior[:2] == sent[:2]
        if prior[2] or not sent[2]:
            assert prior == sent
            continue
        _, checked, lock, log = sent[2]
        assert checked == AT.isoformat() and lock is None and "point" not in log
        assert log == {k:v for k,v in ordinary[2][3].items() if k != "point"}
        seen = current["seen"]
        row = wire.extra("nhl", seen, sent, AT.timestamp(), wire.proof_life(current))[0]
        assert row["research_log"] == log and not row.get("forecast")
        assert not wire.extra("nhl", seen, sent, wire.ts(seen)+wire.LIFE, wire.proof_life(current))
    # Per-offer mode uses exactly 400 turns across both scopes. A full
    # turn cannot continue after the last allowed frame or clock tick.
    plain, counts, plain_issued = replay(grouped=False, **args)
    assert len(plain_issued) == 400 and counts["nhl_pp_sent_logs"] == 944
    assert counts["nhl_pp_1p_sent_logs"] == 0 and all(not r[2] for r in plain["other"][948:])
    with monkeypatch.context() as mp:
        mp.setenv("SPORTS_NHL_PP_COLUMNS_1230", "0")
        assert 544 < replay(cut=543.5, cost=.002)[1]["nhl_pp_sent_logs"] <= 544+225


def test_early_finish_requires_current_pins_proof_and_clock(board):
    replay, offers, roster = board
    args = dict(cut=543.5, cost=.00018)
    base = replay(False, **args)[0]
    for stale in ("pin", "deadline", "seal"):
        assert replay(stale=stale, **args)[0] == base
    for case in ({"seconds": 6}, {"limit": wire.MAX_WIRE+1024}):
        assert not replay(**args, **case)[2]
    assert replay(cut=700.5, roomy=True, cost=.00018)[1]["nhl_pp_1p_sent_logs"] == 607
    # The final full-game skaters are beyond the ordinary turn. None
    # may import a proof for a changed line, role or ambiguous player.
    offers[947] = dict(offers[947], revision="b"*64)
    roster.append(dict(roster[-2], id="nhl:nhl:99001"))
    roster[-4]["role"] = "C"
    previous, before, _ = replay(False, changed=True, **args)
    current, after, issued = replay(changed=True, **args)
    assert issued and all(not r[2] for r in current["other"][939:945])
    assert not current["other"][947][2]
    assert all(not a[2] or a == b for a,b in zip(previous["other"], current["other"], strict=True))
    for key in ("nhl_pp_box_reads", "nhl_pp_detail_reads"):
        assert before[key] == after[key]


def test_last_full_frame_cannot_pay_for_another_scope_provider_or_locked_market():
    reader = object.__new__(keep.Kept)
    reader.periods_only = reader.early_full = True
    reader.late_left, reader.late_stop = 0, 3.45
    reader.ready = {"a": (False, 12), "b": (True, 12)}
    reader.open = 12, object()
    reader.pinned = lambda: True, lambda: True
    o = offer("goals", scope="full_game")
    reader.group_scope = "full_game"
    reader.period_group = reader.open, o["event_id"], o["player_id"], {"points"}
    row = dict(offer=o, _ladder_key="a")
    assert reader.late_ready(row, 3.1)
    assert not reader.late_ready(dict(row, source_lock="closed"), 3.1)
    assert not reader.late_ready(dict(row, offer=dict(o, player_id="other")), 3.1)
    assert not reader.late_ready(dict(row, offer=dict(o, stat="points")), 3.1)
    assert not reader.late_ready(dict(row, offer=offer("goals"), _ladder_key="b", price_ladder_only=True), 3.1)
    reader.period_group[3].update(("shots_on_goal", "hits", "assists"))
    assert not reader.late_ready(row, 3.1)
