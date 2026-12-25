"""live3-1225: the 700 members of test_live3_1225_load700 when a card's document costs 50 ms of processor time, not 20: the regrade with live lines on,
for the spread the page uses and for others, and with them off."""
import pytest

from tests.test_live3_1225_load700 import MEMBERS, fine, run, show


@pytest.mark.parametrize("spread", [20, 30])
def test_dear_cards_on(tmp_path, spread):
    pytest.importorskip("brotli")
    got = run(True, spread=spread, cost=.05, restart=False, regrade=60, tmp=tmp_path)
    show(got)
    assert got["regrade"]["cards that say it"] == MEMBERS and fine(got["regrade"]), got


def test_dear_cards_off(tmp_path):
    pytest.importorskip("brotli")
    got = run(False, cost=.05, restart=False, regrade=60, tmp=tmp_path)
    show(got)
    assert fine(got["regrade"]), got
