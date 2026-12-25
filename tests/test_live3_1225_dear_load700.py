"""live3-1225: the 700 members of test_live3_1225_load700 when a card's document costs 50 ms of processor time, not 20: the regrade with live lines on,
for the spread the page uses (READ_MS), and with them off. Measured on GitHub when it was chosen, p50 / p95 / max of the card's read: 8 s 11.3 / 15.0 / 16.8 s,
20 s 1.6 / 5.4 / 8.7 and 2.6 / 7.0 / 11.0 s, 30 s 0.1 / 1.1 / 1.8 s;
with the books' lines and the market comparison asked as the page does, 30 s 0.7 / 3.2 / 5.6 and 0.2 / 1.4 / 2.7 s (1.5 / 9.0 / 14.3 s
when each card also read its past games again: upgrade-hub.js stillOn)."""
import pytest

from tests.test_live3_1225_load700 import MEMBERS, fine, run, show


@pytest.mark.parametrize("spread", [30])
def test_dear_cards_on(tmp_path, spread):
    pytest.importorskip("brotli")
    got = run(True, spread=spread, cost=.05, restart=False, tmp=tmp_path)
    show(got)
    assert got["regrade"]["cards that say it"] == MEMBERS and fine(got["regrade"], True), got


def test_dear_cards_off(tmp_path):
    pytest.importorskip("brotli")
    got = run(False, cost=.05, restart=False, tmp=tmp_path)
    show(got)
    assert fine(got["regrade"]), got
