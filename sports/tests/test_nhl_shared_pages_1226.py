"""Keep hockey split, price and time contracts independent during cold reads."""
from copy import deepcopy
from datetime import datetime, timedelta

from sports.new_sports import member_research as mr, store
from sports.tests.test_nhl_exact_1226 import details, AT, ASOF, NEXT, PP, UD


def _one(book, pid, *, event="900", start=NEXT, scope="full_game"):
    offer = dict(sport="nhl", platform=book, event_id=f"nhl:{book}:{event}",
                 player_id=f"nhl:{book}:{pid}", start=start, player=f"Skater {pid}",
                 team="AAA", opponent="BBB", teams=["AAA", "BBB"], stat="shots_on_goal",
                 scope=scope, line=1.5, role="D", variant="standard")
    return dict(offer=offer, link=dict(event_id=f"nhl:nhl:{event}", player_id=f"nhl:nhl:{pid}"))


def test_group_only_exact_player_fixture_and_start():
    later = (datetime.fromisoformat(NEXT) + timedelta(days=1)).isoformat()
    rows = [_one(PP, 4), _one(PP, 3), _one(UD, 4, event="901"),
            _one(UD, 4, start=later), _one(UD, 4, scope="first_period"), _one(PP, 4)]
    rows[-1]["forecast"] = {"locked": True}
    original = deepcopy(rows)
    assert mr._nhl_order(rows) == [rows[i] for i in (0, 4, 1, 2, 3, 5)]
    assert original == rows


def test_current_links_do_not_substitute_period_role_or_team(tmp_path, monkeypatch):
    path = tmp_path / "nhl"
    boxes, split = details()
    store.append(path / "history.db", boxes)
    store.append(path / "splits" / "history.db", split)
    event = dict(sport="nhl", id="nhl:nhl:900", source="nhl", observed_at=AT, start=NEXT,
                 status="scheduled", teams=[dict(id=1, aliases=["AAA"]), dict(id=2, aliases=["BBB"])])
    players = [dict(sport="nhl", id=f"nhl:nhl:{pid}", name=f"Skater {pid}", team_id=1,
                    observed_at=AT, role="D") for pid in [4, *range(10, 115)]]
    monkeypatch.setattr(mr.discover, "load", lambda *args: ([event], players))
    later = (datetime.fromisoformat(NEXT) + timedelta(days=1)).isoformat()
    original = [_one(PP, 4), _one(UD, 4, scope="first_period"), _one(UD, 4, start=later),
                _one(UD, 4, scope="first_period"), _one(UD, 4, scope="first_period"),
                _one(UD, 4, scope="first_period"), _one(PP, 4, scope="first_period")]
    original[3]["offer"]["role"] = "F"
    original[4]["offer"]["team"] = "BBB"
    original[5]["link"]["player_id"] = "nhl:nhl:5"
    original.extend(_one(PP, p) for p in range(10, 115))
    original.extend(dict(_one(PP, 4), forecast={"frozen": True}) for _ in range(300))

    def run(enabled):
        monkeypatch.setenv("SPORTS_NHL_SHARED_PAGES_1226", enabled)
        data, metrics = deepcopy(original), {}
        mr.attach(path, "nhl", data, ASOF, 5_000_000, 40, metrics=metrics)
        return data, metrics

    ordinary, off = run("0")
    grouped, on = run("1")
    assert grouped == ordinary
    assert not off.get("nhl_box_reads") and on["nhl_box_reads"] == 106
    assert grouped[0]["research_log"]["games"][0][3] == 2
    assert grouped[1]["research_log"]["games"][0][3] == 1
    assert all("research_log" not in r for r in grouped[2:])
    assert grouped[-1]["forecast"] == {"frozen": True}
