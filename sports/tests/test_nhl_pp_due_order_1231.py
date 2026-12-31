"""Order evidence checks only, never upgrade a saved key to a verified result."""
from offer_contracts import new_sports_prices as wire
from sports.new_sports import nhl_pp_turns as turns, store
from sports.tests.test_nhl_pp_tight_marks_1231 import replay, seed
from sports.tests.test_nhl_pp_turns_1230 import NOW, board, clock, db  # noqa: F401

SWITCH = "SPORTS_NHL_PP_DUE_ORDER_1231"


def test_a_few_new_full_games_do_not_block_hundreds_of_equal_age_checks(board, monkeypatch):
    box, _ = seed(board, 305)
    # First 12 full-game keys are new on a board of 1,525.
    new = {o["offer_id"] for o in board.offers if o["scope"] == "full_game" and int(o["offer_id"]) < 20040}
    assert len(new) == 12
    assert len(board.work(0, [o for o in board.offers if o["offer_id"] not in new])) == 1513
    saved = {p: p.read_bytes() for p in board.db.glob(".nhl-pp-*.bin")}
    store.coverage(box, "2025020413", NOW.isoformat(), 40)
    source = box, saved
    expected, payload, _, _, _ = replay(board, monkeypatch, source, delay=0)
    slow = dict(lag=.00845, per_player=True, delay=.63, until=0.)
    monkeypatch.setenv(SWITCH, "0")
    baseline, data, old, _, _ = replay(board, monkeypatch, source, **slow)
    assert old["nhl_pp_facts_waiting"] > 400 and old["nhl_pp_sent_logs"] < 1000
    # A byte estimate cannot justify moving old checks ahead of new offers.
    # Without an explicit opt-in the worker must preserve the normal order.
    monkeypatch.delenv(SWITCH)
    rows, default_data, counters, _, _ = replay(board, monkeypatch, source, **slow)
    assert (rows, default_data) == (baseline, data)
    assert counters["nhl_pp_facts_waiting"] == old["nhl_pp_facts_waiting"]
    monkeypatch.setenv(SWITCH, "1")
    rows, _, counts, _, _ = replay(board, monkeypatch, source, **slow)
    assert counts["nhl_pp_fact_hits"] == 1513 and counts["nhl_pp_1p_sent_logs"] == 451
    assert counts["nhl_pp_facts_waiting"] == 0 and not counts.get("nhl_pp_spare_rows")
    assert board.read and rows.keys() == expected.keys()
    for key, row in rows.items():
        if row.get("research_log"):
            assert row == expected[key]
        else:
            assert key in new
    # With enough time even the new lines produce the unchanged publication.
    assert replay(board, monkeypatch, source, **dict(slow, delay=0))[1] == payload


def test_verified_first_then_older_then_earlier_before_breaking_a_tie(tmp_path):
    def row(i, *, hours=9, period=False):
        return dict(_ladder_key=f"{i:016x}" * 2, offer=dict(player_id=str(i),
                    scope="first_period" if period else "full_game", start=wire.iso(NOW.timestamp() + 3600 * hours)))

    order = turns.Turns(tmp_path, NOW.isoformat())
    same, older, earlier, due, saved = row(1), row(2, hours=10), row(3, hours=8), row(4, period=True), row(5)
    order.last[older["_ladder_key"][:16]] = order.at - 90
    ready, checks = {saved["_ladder_key"]}, {due["_ladder_key"]}
    rows = [same, older, earlier, due, saved]
    assert order.order(rows, ready, lambda o: None, checks) == [saved, older, earlier, due, same]
    many = rows + [row(i) for i in range(20, 20 + turns.FULL)]
    assert order.order(many, ready, lambda o: None, checks) == order.order(many, ready, lambda o: None)
