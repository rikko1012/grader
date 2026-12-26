"""An absent shift report does not conceal a revised first-period scorer."""
from datetime import datetime, timedelta
import json

import pytest

from sports.new_sports import handoff, nhl_first_period as period, split_collect, store
from sports.tests.nhl_period_case import fixture
from sports.tests.test_verified_splits_1213 import ASOF, NEXT


@pytest.mark.parametrize("absent", [("home",), ("away",), ("home", "away")])
@pytest.mark.parametrize("case", ["corrected", "unchanged", "legacy"])
def test_period_correction_preserves_shots_and_prior_observation(tmp_path, monkeypatch, absent, case):
    game, boxes, feed, rail, reports = fixture()
    store.append(tmp_path / "nhl" / "history.db", boxes)
    db = tmp_path / "nhl" / "splits" / "history.db"
    missing = set()

    class Client:
        remaining = 7

        def get(self, url):
            self.remaining -= 1
            if "/score/" in url:
                return json.dumps(dict(currentDate=game["gameDate"], games=[game]))
            if "/skater/faceoffwins?" in url:
                return json.dumps(dict(total=0, data=[]))
            if url.endswith("/play-by-play"):
                return json.dumps(feed)
            if url.endswith("/right-rail"):
                return json.dumps(rail)
            assert url in rail["gameReports"].values()
            side = "home" if "TH020412" in url else "away"
            if side in missing:
                return ""
            return "<table>" + "".join("<tr><td>" + "</td><td>".join(r) + "</td></tr>" for r in reports[side]) + "</table>"

    def tick(stamp):
        client = Client()
        result = split_collect.batch("nhl", None, tmp_path, client=client, max_details=1,
                                     clock=lambda: datetime.fromisoformat(stamp))
        assert client.remaining == 1
        return result

    def at(stamp):
        return [store.history(db, "nhl", b["player_id"], as_of=stamp)[0] for b in boxes]

    def read(rows):
        return [[period.period_value(b, f, k) for k in ("shots_on_goal", *period.SCORING)]
                for b, f in zip(boxes, rows)]

    with monkeypatch.context() as mp:
        if case == "legacy":
            mp.setattr(period, "add_score", lambda *args: None)
        assert tick(ASOF)["new_rows"] == 3
    before = at(ASOF)
    shots = [[1, None, None, None], [0, None, None, None], ["void"] * 4]
    assert read(before) == (shots if case == "legacy" else [[1, 1, 0, 1], [0, 0, 1, 1], ["void"] * 4])

    # Same official shots, box totals and first scorer, but the goal was credited
    # on the later shot. The assist moves to the third period as well.
    if case != "unchanged":
        goal = game["goals"][0]
        goal.update(period=3, timeInPeriod="14:20")
        goal["periodDescriptor"]["number"] = 3
        first, third = feed["plays"][1], feed["plays"][-1]
        for key in ("typeCode", "typeDescKey", "details"):
            first[key], third[key] = third[key], first[key]
        third["details"]["assist1PlayerId"] = 3
    missing.update(absent)
    reported = tick(NEXT)
    after = at(NEXT)
    assert at(ASOF) == before and after[2] == before[2]
    assert reported["period_missing_skaters"] == 3
    if case == "corrected":
        assert reported["new_rows"] == 2 and read(after) == shots
        for i in (0, 1):
            assert after[i]["observed_at"] == NEXT
            assert after[i]["context"]["first_period_ice_at"] == before[i]["observed_at"]
        with store.open_store(db) as con:
            handoff.decode(handoff.pack("nhl", con.execute("SELECT * FROM observations").fetchall()))
    else:
        assert reported["new_rows"] == 0 and after == before
    missing.clear()
    restored = (datetime.fromisoformat(NEXT) + timedelta(days=1)).isoformat()
    assert tick(restored)["period_missing_skaters"] == 0
    assert read(at(restored)) == (read(before) if case == "unchanged"
                                  else [[1, 0, 0, 0], [0, 0, 0, 0], ["void"] * 4])
