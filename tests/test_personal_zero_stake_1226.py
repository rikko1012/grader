"""Manual Add is a separate permission from a model allocation or generated slip."""
import pytest

import every_track as et
from tests.test_ga_guards_1221 import NODE, _client
from tests.test_gen_board_letters_page_1224 import row, run


def unsupported(sport):
    return row(sport, scout={"side": "over", "ap": "usual", "units": 0, "units_model": 0,
                             "no_stake": "missing_history", "projection": None})


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_zero_prior_has_a_member_add_without_unlocking_any_automatic_picker():
    sports = ["nba", "nfl", "soccer", "tennis", "cfb", "valorant", "dota"]
    rows = [unsupported(sport) for sport in sports]
    features = {"ga_guards": True, "gen_board": True, "gen_all": True,
                "new_sports": {"cfb": True, "valorant": True}, "every_track": True}
    for guards in (True, False):
        flags = dict(features, ga_guards=guards)
        assert run(rows, **flags) == [[False, True, False]] * len(rows)
        assert all(r["add"] is None and r["blocked"] and not r["build"] for r in _client(flags, rows))
        off = _client(dict(flags, every_track=False), rows)
        assert all(r["add"] and not r["build"] for r in off)


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_manual_tracks_only_documented_methods_and_never_generates():
    rows = []
    for method in ("usual", "model", "model+books", "books", "payout", "share", "form"):
        r = unsupported("nfl")
        r["scout"]["ap"] = method
        rows.append(r)
    assert all(et._personal_only(r) for r in rows)
    results = _client({"every_track": True, "ga_guards": True}, rows)
    assert all(r["add"] is None and r["blocked"] and not r["build"] for r in results)


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_browser_and_server_refuse_other_zero_unit_rows_holds_and_alternate_lines():
    bad = []
    for field, value in [("hold", {"reason": "held"}), ("letter_held", True), ("chance_withheld", True),
                         ("std", {"line": 0}), ("ap", "other"), ("no_stake", "grade_only"), ("ga", "other")]:
        r = unsupported("nfl")
        r["scout"][field] = value
        bad.append(r)
    bad.extend([dict(unsupported("nfl"), extra=True), dict(unsupported("nba"), research_only=False)])
    assert not any(et._personal_only(r) for r in bad)
    assert all(r["add"] for r in _client({"every_track": True, "ga_guards": True}, bad))
