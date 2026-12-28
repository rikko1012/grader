"""Large NHL history passes share raw pages only and retain common stop times."""
from copy import deepcopy
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from sports.new_sports import member, member_research as mr, store
from sports.tests.test_nhl_exact_1226 import details, AT, ASOF, NEXT, UD
from sports.tests.test_nhl_shared_pages_1226 import _one
from sports.tests.test_nhl_research_1213 import EVENT, OFFER
from sports.tests.test_nhl_window_1213 import NOW, game


def test_keep_a_reader_page_not_a_match_or_result(tmp_path, monkeypatch):
    directory = tmp_path / "nhl"
    boxes, split = details()
    store.append(directory / "history.db", boxes)
    store.append(directory / "splits" / "history.db", split)
    later = (datetime.fromisoformat(NEXT) + timedelta(days=1)).isoformat()
    first = dict(sport="nhl", id="nhl:nhl:900", source="nhl", observed_at=AT, start=NEXT,
                 status="scheduled", teams=[dict(id=1, aliases=["AAA"]), dict(id=2, aliases=["BBB"])])
    second = dict(first, id="nhl:nhl:901", start=later)
    players = [dict(sport="nhl", id=f"nhl:nhl:{pid}", name=f"Skater {pid}", team_id=1,
                    observed_at=AT, role="D") for pid in [4, *range(500, 604)]]
    monkeypatch.setattr(mr.discover, "load", lambda *a: ([first, second], players))
    rows = [_one(UD, 4, scope="first_period")]
    rows.extend(_one(UD, pid, scope="first_period") for pid in range(500,604))
    for fault in ("none", "other_club", "other_role", "wrong_clock", "other_stat", "wrong_player"):
        row = _one(UD, 4, start=later, event="901", scope="first_period")
        del row["link"]["event_id"]
        if fault == "none":
            row["offer"]["scope"] = "full_game"
        elif fault == "other_club":
            row["offer"]["team"] = "BBB"
        elif fault == "other_role":
            row["offer"]["role"] = "F"
        elif fault == "wrong_clock":
            row["offer"]["start"] = (datetime.fromisoformat(later) + timedelta(days=1)).isoformat()
        elif fault == "other_stat":
            row["offer"]["stat"] = "invalid"
        else:
            row["link"]["player_id"] = "nhl:nhl:3"
        rows.append(row)
    more = _one(UD, 4, start=later, event="901", scope="first_period")
    del more["link"]["event_id"]
    rows.append(more)
    rows.extend(dict(_one(UD, 4), forecast={"frozen":True}) for _ in range(300))

    def run(active):
        data, metrics = deepcopy(rows), {}
        with monkeypatch.context() as m:
            m.setenv("SPORTS_NHL_SHARED_PAGES_1226", "1")
            if not active:
                m.setattr(mr, "_nhl_repeats", lambda ordered: ())
            mr.attach(directory, "nhl", data, ASOF, 1_000_000, 40., metrics=metrics)
        return data, metrics
    old, previous = run(False)
    current, stats = run(True)
    assert current == old
    assert stats["nhl_shared_slots"] == 1
    for k in ("nhl_box_reads", "nhl_detail_reads"):
        assert stats[k] == previous[k]-1
    assert current[0]["research_log"]["event_id"] == first["id"]
    assert current[0]["research_log"]["games"][0][3] == 1
    assert current[105]["research_log"]["event_id"] == second["id"]
    assert current[105]["research_log"]["games"][0][3] == 2
    assert all("research_log" not in r for r in current[106:111])
    assert current[111]["research_log"]["event_id"] == second["id"]
    assert current[111]["research_log"]["games"][0][3] == 1


def test_existing_page_limit_per_store_and_no_cross_batch_cache():
    rows = [_one(UD, n) for n in range(100)]
    later = deepcopy(rows)
    for row in later:
        row["link"].pop("event_id")
    pinned = mr._nhl_repeats(rows + later)
    assert len(pinned) == 32
    for current in ("first", "second"):
        fetch, caches = mr._nhl_readers(lambda pid: (current, pid), 96, pinned)
        for row in rows + later:
            pid = row["link"]["player_id"]
            assert fetch(pid) == (current, pid)
        assert sum(c.cache_info().maxsize for c in caches) == 96
        assert sum(c.cache_info().currsize for c in caches) <= 96


@pytest.mark.parametrize("at,wall,cpu,seconds,deadline,done", [
    (661, 18.2, 3.2, 60., 42., True),
    (377, 21.9, 4.0, 60., 22., True),
    (661, 19., 3.2, 60., 19., False),
    (661, 17.2, 3.2, 17.2, 42., False),
    (661, 17.2, 11., 60., 42., False),
    (661, 23., 3., 60., 42., False),
    (661, 17., 3., 60., None, False),
    (340, 17., 3., 60., 42., False),
])
def test_703_missing_histories_respect_every_deadline(tmp_path, monkeypatch, at, wall, cpu, seconds, deadline, done):
    directory = tmp_path / "nhl"
    player = dict(sport="nhl", id="nhl:nhl:300", team_id=14, name="Player Rink", observed_at=NOW)
    store.append(directory / "history.db", [game(player["id"], i) for i in range(4)])
    monkeypatch.setattr(mr.discover, "load", lambda *a: ([dict(EVENT,observed_at=NOW)], [player]))
    monkeypatch.setenv("SPORTS_NHL_SHARED_PAGES_1226", "1")
    rows = [dict(offer=dict(OFFER, player=player["name"], player_id="nhl:underdog:300", offer_id=str(n),
                            stat="shots_on_goal", scope="full_game", line=1.5)) for n in range(703)]
    rows += [dict(offer=rows[0]["offer"], forecast={"frozen":True}) for i in range(1045)]
    checked, clock = [0], [0., 0.]
    original = mr.identity.resolve
    def measured(*args, **kw):
        result = original(*args, **kw)
        checked[0] += 1
        if checked[0] == at:
            clock[:] = wall, cpu
        return result
    monkeypatch.setattr(mr.identity, "resolve", measured)
    monkeypatch.setattr(mr, "time", SimpleNamespace(monotonic=lambda:clock[0]))
    monkeypatch.setattr(mr, "process_time", lambda:clock[1])
    metrics = {}
    n = mr.attach(directory, "nhl", rows, NOW, 5_000_000, seconds, metrics=metrics, form_deadline=deadline)
    assert n == (703 if done else at)
    assert metrics.get("nhl_finish_checked", 0) == (703-at if done else 0)
    assert metrics["meetings_deferred"] == 1045
    assert metrics.get("history_time_deferred", 0) == 703-n
    assert not any("research_log" in row for row in rows[n:])
    assert all(row["forecast"] == {"frozen":True} for row in rows[703:])


@pytest.mark.parametrize("order,expected", [(("nhl", "cfb", "cod"), [17.,42.,42.]),
                                           (("cfb", "nhl", "cod"), [42.,42.,42.])])
def test_only_take_existing_spare_wait_with_a_sibling_reserved(tmp_path, monkeypatch, order, expected):
    seen = []
    for sport in order:
        (tmp_path/sport).mkdir()
    monkeypatch.setattr(member, "time", SimpleNamespace(monotonic=lambda:0.,time=lambda:1.))
    def empty(root, sport, **kw):
        seen.append(kw["form_deadline"])
        return dict(schema=member.SCHEMA, sport=sport, rows=[], counts={}, built_at=NOW,
                    source={"last_success": None}, feeds={})
    monkeypatch.setattr(member, "build", empty)
    report = member.run(tmp_path, now=NOW, sports=order, env={member.SNAPSHOT_ENV:"1"})
    assert report["status"] == "ok" and seen == expected
