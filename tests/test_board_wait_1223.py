"""Dec 23, 2026: a quiet NBA / NFL board opened in 15 to 19 s now and then. A kept answer ended 45 s after its price sources published
again, and the warm pass only began its work at 45 s: whoever opened the board in between waited for the whole build."""
import time

import pytest

import self_audit
import supplemental_quotes as sq
import workspace_ready as wr
from tests.test_board_ready_1222 import SRV, _age, _settle, board  # noqa: F401


def test_the_next_answer_is_made_before_this_one_ends(board):
    first = wr.answer(SRV, "nba", board["make"])
    wr._READY["nba"]["until"] = time.time() + wr.LEAD_S - 2
    assert wr.answer(SRV, "nba", board["make"]) is first and board["n"] == 1         # made a moment ago: not again already
    _age(wr.LEAST_S)
    assert wr.answer(SRV, "nba", board["make"]) is first                             # the reader does not wait
    _settle()
    assert board["n"] == 2 and wr._READY["nba"]["until"] > time.time() + 100 and wr.STATS["inline"] >= 1


def test_short_deadlines_make_one_pass_in_five_seconds_however_many_read(board):
    wr.answer(SRV, "nba", board["make"])
    board["stop"] = time.time() + 6
    wr._READY["nba"]["until"] = board["stop"]
    _age(wr.LEAST_S)
    for _ in range(50):
        wr.answer(SRV, "nba", board["make"])
        _settle()
    assert board["n"] == 2


def test_a_quiet_board_never_reaches_its_end(board):
    """The warm pass: at its age, before a deadline, and at once when the kept answer cannot be served any more."""
    wr.answer(SRV, "nba", board["make"])
    assert wr.warm_once(SRV, board["make"]) == [] and board["n"] == 1                # fresh: nothing to do
    _age(wr.WARM_AGE_S)
    assert wr.warm_once(SRV, board["make"]) == ["nba"] and board["n"] == 2
    wr._READY["nba"]["until"] = time.time() - 1                                      # ended: not left for the next member
    assert wr.warm_once(SRV, board["make"]) == []                                    # but never pass after pass
    wr._ENDED["nba"] -= wr.AGAIN_S
    assert wr.warm_once(SRV, board["make"]) == ["nba"] and board["n"] == 3
    assert wr._why_not(SRV, "nba", wr._READY["nba"], time.time()) is None


def test_the_warm_pass_is_done_well_before_newer_prices_end_the_answer():
    assert wr.WARM_AGE_S + 4 * wr.WARM_EVERY_S + 30 < wr.PRICES_S                    # its age, the pause, and a slow pass of both boards
    assert wr.FRESH_S < wr.WARM_AGE_S


@pytest.mark.parametrize("reason", ["none yet", "price or list ended", "board too old", "switch or hold changed", "price source gone", "newer prices"])
def test_the_admin_page_tells_why_somebody_waited(board, monkeypatch, reason):
    board["inputs"] = ((), (("dabble", 1, ()),), None, None, ())
    if reason != "none yet":
        wr.answer(SRV, "nba", board["make"])
        wr.WAITED.clear()
        e = wr._READY["nba"]
        if reason == "price or list ended":
            e["until"] = time.time() - .01
        elif reason == "board too old":
            e["snap_at"] -= 200
        elif reason == "switch or hold changed":
            monkeypatch.setitem(self_audit._STATE, "gen", self_audit._STATE["gen"] + 1)
        else:
            board["inputs"] = ((), (("dabble", 2, ()),) if reason == "newer prices" else (), None, None, ())
            _age(wr.PRICES_S if reason == "newer prices" else 0)
        assert wr.state(SRV)["kept"]["nba"]["servable"] == reason
    wr.answer(SRV, "nba", board["make"])
    assert wr.WAITED == {reason: 1}
    now = wr.state(SRV)
    assert now["waited"] == {reason: 1} and now["kept"]["nba"]["servable"] == "yes" and now["kept"]["nba"]["ends_in_s"] > 0


def test_an_answer_that_cannot_be_kept_is_not_made_again_on_every_read(board):
    first = wr.answer(SRV, "nba", board["make"])
    board["body"] = b'{"records":[1],"novig_rows":[{"x":1}]}' + b" " * 3000            # price-only rows whose deadline nobody knows
    assert sq.CACHE == {}
    _age(wr.FRESH_S)
    for _ in range(30):
        assert wr.answer(SRV, "nba", board["make"]) is first
        _settle()
    assert board["n"] == 2
