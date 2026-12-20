"""The board may narrow eligibility, never invent an eligible leg."""
import math

import pytest

import research_pool as pool


ROW = ["nba", "p-1", "offer-1", "read-1", "under", 16.5]
OTHER = ["cs2", "p-1", "offer-2", "read-2", "over", 30.]
OPTIONS = {"sports": ("cs2", "nba")}
LEG = dict(sport="nba", book="prizepicks", row_id="p-1", line=16.5, side="under", revision="offer-1", read_rev="read-1")


@pytest.mark.parametrize("rows", [
    [], "not an array", None, [[]], [ROW, ROW], [ROW[:-1]], [ROW+["A"]],
    [ROW[:2]+[""]+ROW[3:]], [ROW[:1]+[[]]+ROW[2:]], [ROW[:-1]+[True]],
    [ROW[:-1]+[math.nan]], [ROW[:-1]+[math.inf]], [ROW[:-1]+["16.5"]], [ROW[:-2]+["bad", 17.5]],
    [["tennis"]+ROW[1:]], [ROW[:2]+["a"*181]+ROW[3:]], [ROW, ROW[:-1]+[17.5]]
])
def test_no_ambiguous_or_injected_lines(rows):
    assert pool.parse({"rows": rows}, {"sports": ["nba"]}) is None


def test_config_and_revision_are_bound_to_every_offer():
    rows = pool.parse({"rows": [OTHER, ROW]}, OPTIONS)
    assert pool.fingerprint(rows) == pool.fingerprint(pool.parse({"rows": [ROW, OTHER]}, OPTIONS))
    assert pool.fingerprint(rows) != pool.fingerprint(pool.parse({"rows": [ROW]}, {"sports": ["nba"]}))
    assert pool.accepts(rows,"prizepicks",LEG)
    for key, value in (("sport","lol"),("book","underdog"),("row_id","different"),("read_rev",None),
                       ("revision","new"),("read_rev","changed"),("side","over"),("line",16.0)):
        assert not pool.accepts(rows, "prizepicks", {**LEG, key:value})
    assert not pool.accepts(rows,"underdog",LEG)


def test_sports_must_be_exactly_those_in_the_view():
    assert pool.parse({"rows": [ROW]}, OPTIONS) is None
    assert pool.parse(["rows"], OPTIONS) is None
    assert len(pool.parse({"rows": [ROW]}, {"sports": ["nba"]})) == 1


def test_view_does_not_queue_behind_saturated_regular_slips(monkeypatch):
    import workspace_build_modes as modes
    waits = []

    class Crowded:
        def acquire(self, *, timeout):
            waits.append(timeout)
            return False

    monkeypatch.setattr(modes, "_SLOTS", Crowded())
    key = ("busy_view", object())
    with pytest.raises(modes.Busy):
        modes.kept(key, lambda: None, 30, wait_s=1.25)
    assert waits == [1.25]
    assert key not in modes._RUN and key not in modes._KEPT
    with pytest.raises(modes.Busy):
        modes.kept(key, lambda: None, 30)
    assert waits[-1] == modes.WAIT_S
