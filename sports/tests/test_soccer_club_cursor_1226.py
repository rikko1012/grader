"""Only a fresh persisted per-player minute receipt under the new link counts."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import json

import pytest

from sports import expansion_research as research, expansion_soccer_detail as detail, soccer_club_cursor as clubs
from sports.tests.test_soccer_club_links_1226 import docs

T = datetime.now(timezone.utc).replace(microsecond=0)
BEFORE = (T - timedelta(days=10)).isoformat()
AT = (T - timedelta(days=1)).isoformat()
AFTER = T.isoformat()
PLAYER = "soccer:player:espn:236322"


@pytest.fixture(autouse=True)
def switches(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_SOCCER_CLUB_PRIORITY", "1")
    monkeypatch.setenv("SOCCER_FM_LINK_1203", "1")
    monkeypatch.setattr(research.boards, "root", lambda sport:tmp_path)


def match(key="795179"):
    m, d, _, _ = docs(key)
    m["start"] = d["general"]["matchTimeUTCDate"] = d["header"]["status"]["utcTime"] = (
        T - timedelta(days=4)).isoformat()
    return m, d


def test_original_window_and_pre_activation_reads_cannot_prove_new_players(tmp_path):
    m, d = match()
    eid = m["event_id"]
    detail.write_gated_since(tmp_path, True, BEFORE)
    (tmp_path / "detail-history-state.json").write_text(json.dumps({eid:BEFORE}))
    doc = clubs.begin(tmp_path, True, AT)
    assert clubs.begin(tmp_path, True, AFTER)["since"] == AT
    assert detail.load_gated_cursor(tmp_path) == (BEFORE, {eid:BEFORE})
    stored = [dict(event_id=eid, source="fotmob", value=79)]
    espn = [dict(event_id=eid, date=m["start"], source="espn")]
    store = SimpleNamespace(_file_signature=lambda _:1, _history=lambda p,s,who,stat,*a:stored if stat=="minutes" else espn)
    def accepted():
        games, mark = research.gated_link_games(store, "p", PLAYER, AFTER, stored)
        assert bool(games) == mark["complete"]
        return bool(games)
    assert not accepted()
    (tmp_path / "detail-history-state.json").write_text(json.dumps({eid:AFTER}))
    assert not accepted()
    rows = detail.parse_detail(d, "eng.1", [m], AFTER)
    assert not clubs.record(doc, m, rows, False, AFTER)
    assert not clubs.record(doc, m, rows, None, AFTER)
    assert clubs.record(doc, m, rows, True, AFTER)
    (tmp_path / clubs.FILE).write_text(json.dumps(doc))
    assert accepted()
    stored[0]["value"] = 78
    assert not accepted()
    stored[0]["value"] = 79
    assert clubs.cursor(tmp_path, "soccer:player:espn:297370", AFTER)[1] == {}
    clubs.begin(tmp_path, False, AFTER)
    assert not accepted()
    assert clubs.begin(tmp_path, True, AFTER)["players"] == {}
    assert not accepted()
    assert detail.load_gated_cursor(tmp_path)[0] == BEFORE


@pytest.mark.parametrize("damage", ["{}", "invalid", "x" * 32769], ids=["empty","broken","over-limit"])
def test_bad_file_is_unverified_and_restarts_fresh(tmp_path, damage):
    (tmp_path / clubs.FILE).write_text(damage)
    assert clubs.cursor(tmp_path, PLAYER, AFTER) == (None, {})
    assert clubs.begin(tmp_path, True, AFTER)["players"] == {}


def test_real_rotation_selects_a_due_newer_league_without_new_calls_or_retries(tmp_path):
    m, d = match("1573122")
    rival, _ = match()
    rival["players"] = []
    catalog = {"eng.2":{"one":m},"eng.1":{"other":rival}}
    (tmp_path / "detail-history-state.json").write_text(json.dumps({m["event_id"]:BEFORE, rival["event_id"]:BEFORE}))
    seen = []
    def get(url, params, page=None):
        seen.append(url)
        if "/match/" in url:
            return d
        listing = {"id":44, "home":d["header"]["teams"][0], "away":d["header"]["teams"][1],
                   "status":d["header"]["status"]}
        return {"leagues":[dict(primaryId=48,matches=[listing])]}
    assert detail.collect_details(catalog, get, lambda *a:True, tmp_path, recent={"eng.2"}) == []
    assert [url.split("/")[-2:] for url in seen] == [["48","fixtures"], ["match","44"]]
    doc = json.loads((tmp_path / clubs.FILE).read_text())
    assert doc["players"]["soccer:player:espn:395625"][m["event_id"]][1] == 79
    seen.clear()
    assert detail.collect_details({"eng.2":{"one":m}}, get, lambda *a:True, tmp_path, recent={"eng.2"}) == []
    assert seen == []


def test_one_due_match_only_and_never_outside_history_horizon(monkeypatch):
    m, _ = match("1573122")
    other, _ = match()
    third, _ = match("1047676")
    third["event_id"] = "soccer:espn:eng.1:23:11"
    other["players"] = []
    third["start"] = (T - timedelta(days=96)).isoformat()
    doc = {"players": {}}
    due = [other, third, m]
    clubs.priority(due, doc, T, 95, {})
    assert due == [m,other,third]
    doc["players"] = {"soccer:player:espn:395625":{m["event_id"]:[AFTER,79]}}
    due = [other, third, m]
    clubs.priority(due, doc, T, 95, {})
    assert due == [other,third,m]
    monkeypatch.setenv("SCOUT_SOCCER_CLUB_PRIORITY", "0")
    clubs.priority(due, {"players":{}}, T, 95, {})
    assert due == [other,third,m]
