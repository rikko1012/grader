"""A CS2 comparison is an event-scoped, read-only view, including mixed lineups."""
import datetime as dt
import json
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import cs2_matchups as m
from tests.test_upgrade_browser import env  # noqa: F401
from tests.test_v3_player_maps import _cs2_row, _get


def fixture():
    return m.fixture("hltv:99", [(1, "captain", "Aces", "Foes", "IGL · Support"),
                                  (2, "chief", "Foes", "Aces Esports", "IGL")])


def test_same_match_only_no_team_or_nick_guess():
    fx = fixture()
    assert fx["teams"] == ["Aces", "Foes"]
    assert m.fixture("row-derived", [(1, "x", "A", "B", "")]) is None
    assert m.fixture("hltv:9", [(1, "x", "ABC", "ABC Academy", "")])["teams"] == ["ABC", "ABC Academy"]
    assert m.fixture("hltv:9", [(1, "x", "ABC", "DEF", ""), (1, "x", "DEF", "ABC", "")]) is None
    assert m.fixture("hltv:9", [(1, "x", "ABC", "DEF", ""), (1, "y", "ABC", "DEF", "")]) is None
    assert m.fixture("hltv:9", [(i+1, f"p{i}", "ABC", "DEF", "") for i in range(6)]) is None
    assert m.fixture("hltv:9", [(1, "x", "ABC", "DEF", ""), (2, "y", "ABC", "GHI", "")]) is None


def test_recent_team_members_never_displace_listed_players(monkeypatch):
    today = dt.date.today()
    def latest(team, *args):
        return [dict(id=i, name=f"r{i}", source="recent", team=team) for i in
                ([1, 3, 4, 5, 6] if team == "Aces" else [2, 6, 7, 8, 9])]
    monkeypatch.setattr(m, "_recent", latest)
    people = m._complete(fixture(), today, 99)
    assert {p["id"] for p in people} == {1, 2, 3, 4, 5, 7, 8, 9}
    assert [p["id"] for p in people if p["source"] == "board"] == [1, 2]
    monkeypatch.setattr(m, "_recent", lambda team, *a: [dict(id=i) for i in range(4, 9)])
    assert len(m._complete(fixture(), today, 99)) == 2
    monkeypatch.setattr(m, "_recent", lambda *a: 1 / 0)
    assert len(m._complete(fixture(), today, 99)) == 2


def test_only_verified_recent_players_receive_the_existing_display_label(monkeypatch):
    recent = dict(id=3, name="rookie", team="Aces", source="recent", role="")
    monkeypatch.setattr(m, "_recent", lambda team, *_: [recent.copy()] if team == "Aces" else [])
    monkeypatch.setattr(m.source, "_run", lambda f: f(None))
    calls = []

    def label(data):
        calls.append(data["player_block"])
        return "Entry"

    def read(cur, people, *args):
        assert not calls and people[-1]["role"] == ""
        return people

    monkeypatch.setattr(m, "_read", read)
    _, compute = m.job(fixture(), role_label=label)
    people = json.loads(compute()[1])["players"]
    assert calls == [{"player": {"nick": "rookie"}, "playing_for": "Aces"}]
    assert {p["id"]: p["role"] for p in people} == {1: "IGL · Support", 2: "IGL", 3: "Entry"}
    monkeypatch.setattr(m, "_read", lambda cur, people, *args: people[:-1])
    compute()
    assert len(calls) == 1


def test_recent_age_gate_and_status(monkeypatch):
    monkeypatch.setattr(m.source, "resolve_team", lambda team: 4)
    today = dt.date(2026, 12, 16)
    monkeypatch.setattr(m.source, "_roster", lambda _: [dict(id=i, nickname="a", status=i, is_coach=False) for i in (1, 2)])
    for mid, age, ok in [(1, -1, False), (99, 1, False), (1, 36, False), (1, 6, True)]:
        monkeypatch.setattr(m.source, "_team_series", lambda _: [(mid, (today-dt.timedelta(days=age)).isoformat())])
        assert len(m._recent("Aces", today, 99)) == int(ok)


def test_id_check_current_match_exclusion_dupes_and_missing_stats():
    today = dt.date(2026, 12, 16)

    class Cursor:
        def execute(self, sql, params):
            self.names = "FROM players" in sql
            if not self.names:
                assert params == dict(ids=[1], since=today-dt.timedelta(days=364), today=today, skip=99, limit=401)
                assert "mo.source='hltv'" in sql and "h.date-1" in sql and "ps.sideid=0" in sql
                assert "%(skip)s" in sql and "LIMIT %(limit)s" in sql

        def fetchall(self):
            if self.names:
                return [(1, "captain"), (2, "different")]
            def row(mid, hs, k=14):
                return [1, today, mid, 3, "Nuke", 7, 8, "Foes", 13, 6, k, 8, hs] + [None]*14 + [1, 567, .92, 1.18, "bo3", 2, 0, 0, [1, 2]]
            return [row(99, 3), row(2, 1), row(2, 1), row(3, 0), row(4, 0, 2), row(5, 1, 0), row(6, 8)]

    people = m._read(Cursor(), fixture()["listed"], today, 99)
    assert len(people) == 1
    assert all(len(x) == len(m.FIELDS) for x in people[0]["maps"])
    maps = [dict(zip(m.FIELDS, x)) for x in people[0]["maps"]]
    assert [(x["match"], x["hs"]) for x in maps] == [(3, None), (4, 0), (5, None), (6, 8)]
    assert maps[0]["adr"] is None and maps[0]["ct"] == .92 and maps[0]["bo3"]


def test_endpoint_uses_only_authorized_current_board_fixture(env, monkeypatch):
    book, rid = _cs2_row(env)
    path = f"/api/upgrade/player-compare?sport=cs2&book={book}&id={rid}"
    monkeypatch.setenv("SCOUT_UI_V3", "0")
    assert _get(env, path)[0] == 404
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    assert _get(env, path, cookie=False)[0] in (401, 404)  # member gate hides this route when signed out
    assert _get(env, path.replace("sport=cs2", "sport=nba"))[0] == 404
    assert _get(env, path.replace("id="+rid, "id=does-not-exist"))[0] == 404
    monkeypatch.setattr(m, "_recent", lambda *a: [])
    monkeypatch.setattr(m.source, "_run", lambda f: f(None))
    monkeypatch.setattr(m, "_read", lambda cur, people, *a: people)
    st, blob = _get(env, path + "&event=hltv:901&team=Kestrel&pid=822")
    doc = json.loads(blob)
    assert st == 200 and doc["event"] == "hltv:900"
    assert {p["name"] for p in doc["players"]} == {"vargo", "brandr"}


def test_700_member_comparisons_share_one_read_across_books_and_players(env, monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setattr(m, "_recent", lambda *a: [])
    monkeypatch.setattr(m.source, "_run", lambda f: f(None))
    reads = []
    def read(_, people, today, skip):
        reads.append(skip)
        time.sleep(.15)
        return [dict(p, maps=[]) for p in people]
    monkeypatch.setattr(m, "_read", read)
    paths = [f"/api/upgrade/player-compare?sport=cs2&book={r['book']}&id={r['id']}" for r in env.rows
             if r["match_id"] == "hltv:900"]
    assert len(paths) >= 3
    with ThreadPoolExecutor(max_workers=64) as pool:
        responses = list(pool.map(lambda i: _get(env, paths[i % len(paths)]), range(700)))
    assert all(st == 200 for st, _ in responses)
    assert len({body for _, body in responses}) == 1 and reads == [900]


def test_rollback_is_local_to_compare(env, monkeypatch):
    import ui_v3
    book, rid = _cs2_row(env)
    path = f"/api/upgrade/player-compare?sport=cs2&book={book}&id={rid}"
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_CS2_COMPARE", "0")
    assert _get(env, path)[0] == 404
    assert b"duo-card.js" not in ui_v3.bundle("member.js")
    assert b"player.js" in ui_v3.bundle("member.js")
    assert b"duos.css" not in ui_v3.bundle("member.css")
    monkeypatch.delenv("SCOUT_CS2_COMPARE")
    assert b"duo-card.js" in ui_v3.bundle("member.js")
    assert b"duos.css" in ui_v3.bundle("member.css")


def test_card_math():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is not installed")
    subprocess.run([node, str(Path(__file__).with_name("cs2_matchups.test.js"))], check=True, timeout=12)


def test_boot_warm_obeys_ui_switch_and_failure_is_isolated(monkeypatch):
    import img_index
    import server

    called = []
    monkeypatch.setattr(img_index, "warm_cs2", lambda srv: called.append(srv) or len(called) > 1)
    monkeypatch.setenv("SCOUT_UI_V3", "0")
    assert server._try_cs2_portraits() is True
    assert not called
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    assert server._try_cs2_portraits() is False
    assert server._try_cs2_portraits() is True
    assert called == [server, server]

    def fail(srv):
        raise OSError

    monkeypatch.setattr(img_index, "warm_cs2", fail)
    assert server._try_cs2_portraits() is False
