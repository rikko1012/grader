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

    def replay(on=True, *, cut=1405.5, seconds=9, stale=None, pressure=True, limit=12*1024*1024, changed=False):
        # Simulate an ordinary time stop inside the final 149 periods.
        # Both source stores and all offer / identity checks are real.
        clock[0] = 0.
        for path, data in saved.items():
            path.write_bytes(data)
        issued = []

        def delay(directory, sport, pending, at, room, left, history, *args):
            assert room < len(pending)*2048 <= wire.MAX_WIRE
            clock[0] += 1.55
            approved = original(directory, sport, pending, at, room, left-1.55, history, *args)
            if stale == "seal":
                clock[0] = 3.55
            if stale == "lock":
                pending[-1]["source_lock"] = wire.iso(AT.timestamp()+60)
            return approved

        def checked(reader, row, proof, detail, warm):
            if pressure:
                clock[0] += 1.45/cut if clock[0] < 3 else .001
            result = lookup(reader, row, proof, detail, warm)
            if row.get("_nhl_period_finish"):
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
            result = attach(db, offers, now=AT, seconds=seconds, limit=limit)
        counts, block = result["counts"], result["research_prices"][wire.PP]
        assert len(block["other"]) == 1555 and len(price_options._encode(result)) <= limit
        assert len(price_options._encode(result["research_prices"])) <= wire.MAX_WIRE
        if not changed:
            assert counts["nhl_pp_box_reads"] == counts["nhl_pp_detail_reads"] == 0
        return block, counts, issued

    return replay, offers, roster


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
    _, counts, issued = replay(cut=960.5)
    assert counts["nhl_pp_1p_sent_logs"] == 13+400 and len(issued) == 400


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
    for name in ("SPORTS_NHL_PP_MIXED_1229", "SPORTS_NHL_PP_FINISH_1229", "SPORTS_NHL_PP_SEAL_1229",
                 wire.PROOF_SWITCH):
        with monkeypatch.context() as mp:
            mp.setenv(name, "0")
            assert replay()[2] == []
    for case in ({"seconds": 6}, {"cut": 800.5}, {"limit": wire.MAX_WIRE+1024}):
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
