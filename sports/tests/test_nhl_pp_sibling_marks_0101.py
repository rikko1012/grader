"""A delayed pass can lose the second of two fresh, independently read power-play prices."""
from sports.new_sports import nhl_pp_keep as keep, price_options, store
from sports.tests.test_nhl_pp_turns_1230 import board, clock, db  # noqa: F401

SWITCH = "SPORTS_NHL_PP_SIBLING_MARKS_0101"


def test_two_new_markets_get_their_own_games_but_do_not_repeat_four_marks(board, clock, monkeypatch):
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

    one = keep.Source._one
    payloads = []
    for enabled, kept, count in (("0", 674, 2), ("1", 675, 0)):
        for path, data in saved.items():
            path.write_bytes(data)
        seeks = []

        def slow(source, sql, *args):
            if "MAX(rowid)" in sql:
                assert source.con.in_transaction
                seeks.append(args[0])
                clock[0] += .13
            return one(source, sql, *args)

        with monkeypatch.context() as m:
            m.setenv(SWITCH, enabled)
            m.setattr(keep.Source, "_one", slow)
            board.price = 1.55
            got = board.work(90, offers)
        counts = board.doc["counts"]
        assert len(got) == 675 and {"33000", "33001"} <= got
        assert counts["nhl_pp_fact_hits"] == 673 and counts["nhl_pp_1p_sent_logs"] == 179
        assert counts["nhl_pp_box_reads"] == counts["nhl_pp_detail_reads"] == 2
        assert counts["nhl_pp_time_deferred"] == 129 and len(seeks) == count
        assert counts["nhl_pp_facts_kept"] == kept and counts.get("nhl_pp_limited_keys", 0) == 675 - kept
        payloads.append(price_options._encode(board.doc["research_prices"]))
        board.price = 3.1
        board.work(180, offers)
        assert board.doc["counts"]["nhl_pp_fact_hits"] == kept
    assert payloads[0] == payloads[1]
