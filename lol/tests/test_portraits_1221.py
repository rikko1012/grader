import json, time
from pathlib import Path
import pytest

from lol.center import markets, portraits, store


@pytest.fixture
def center(tmp_path, monkeypatch):
    db = store.connect(tmp_path / "worker.db")
    monkeypatch.setattr(portraits, "_ROSTERS", {})
    monkeypatch.setattr(portraits, "_PP", [])
    yield db
    db.close()


def test_roster_must_verify_both_exact_team_and_exact_player(center):
    tid = store.entity(center, "team", "lolesports:team", "982", label="Team One")
    pid = store.entity(center, "player", "lolesports:player", "4009", label="example")
    center.execute("INSERT INTO market_state(platform,market_key,open) VALUES('underdog','key',1)")
    center.execute("INSERT INTO market_links(platform,market_key,status,pid,tid,linked_at) "
                   "VALUES('underdog','key','matched',?,?,?)", (pid,tid,store.now_iso()))
    url = "http://static.lolesports.com/players/id4009.png"
    rows = portraits.active(center)
    assert [tuple(row) for row in rows] == [("982","4009",pid,"Team One")]
    def attempt(team_id, player_id):
        portraits._ROSTERS = {}
        def team(key):
            return {"id":team_id, "players":[{"id":player_id, "summonerName":"example", "image":url}]}
        portraits.refresh(rows, team, time.monotonic())
        return portraits.sources(center)
    assert not attempt("999", "4009")
    assert not attempt("982", "9")
    assert attempt("982", "4009") == {"riot_ids":{pid:"4009"}, "riot":[("4009",url,True)]}
    center.execute("UPDATE market_links SET status='ambiguous'")
    assert not portraits.sources(center)
    center.execute("UPDATE market_links SET status='matched'")
    center.execute("UPDATE entity_sources SET active=0 WHERE kind='player'")
    assert not portraits.sources(center)


def test_pp_capture_leaves_event_fingerprints_untouched(center):
    fixture = Path(__file__).parent / "fixtures" / "prizepicks_lol_2026-10-17.json"
    body = json.loads(fixture.read_text(encoding="utf-8"))
    base = markets.parse_prizepicks(body)
    item = next(p for p in body["included"] if p["type"]=="new_player" and not p["attributes"]["combo"])
    url = "https://static.prizepicks.com/images/players/lol/real.webp"
    item["attributes"]["image_url"] = url
    data = markets._fetch_parse("prizepicks", lambda platform: (200, json.dumps(body).encode()))
    assert data[-1] == base
    pp = portraits.sources(center)["pp"]
    assert (str(item["id"]), url, True) in pp
    assert not any(ok for pid, _, ok in pp if pid != str(item["id"]))
    portraits.remember_pp({"included":[]})
    assert portraits.sources(center) == {}
