"""Dec 31 2026: a member's own hockey or college football pick whose line Grader put on hold after it was added. The check refuses it, as
it did, and its words name the hold, never the chance it hides. Made-up players only."""
import pytest

import self_audit
from tests.test_every_track_1223 import one
from tests.test_every_track_sports_1223 import every  # noqa: F401
from tests.test_gen_sports_1223 import CLUBS, NAMES
from tests.test_workspace_all_sports import env, get  # noqa: F401
from tests.test_workspace_newsports_1211 import SW, ns, offer, publish  # noqa: F401


@pytest.mark.parametrize("sport, stat, line", [("nhl", "points", .5), ("cfb", "rec", 2.5)])
def test_a_line_put_on_hold_is_refused_without_the_hidden_chance(ns, every, monkeypatch, sport, stat, line):  # noqa: F811
    rows = [offer(sport, str(91001 + i), stat=stat, line=line, team=a, team_name=a.title(), opponent=b, teams=[a, b], match=f"{a} @ {b}", player=NAMES[i])
            for i, (a, b) in enumerate(CLUBS[:2])]
    publish(ns, monkeypatch, sport, rows, p_over=.7)
    monkeypatch.setenv(SW[sport], "1")

    def row():
        return next(x for x in get(ns, f"board?sport={sport}")[1]["records"] if x["player"]["name"] == NAMES[0])
    r = row()
    assert one(ns, r)["ok"]
    monkeypatch.setattr(self_audit, "holds_of", lambda s: {("prizepicks", str(r["offer"]["offer_id"])): {}} if s == sport else {})
    got, shown = one(ns, r), row()["scout"]
    assert not got["ok"]
    said = " ".join(x["text"] for x in got["problems"])
    assert not any(x.get("swap") for x in got["problems"])       # nothing to use instead while it is held
    assert said == "This line is on hold.", (said, {k: shown.get(k) for k in ("grade", "units", "side", "p_side", "hold", "ga", "ap", "chance_withheld", "stake_reason")})
