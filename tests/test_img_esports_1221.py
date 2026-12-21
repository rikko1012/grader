"""Exact identity and private image data through the real member adapters."""
import json
from datetime import datetime, timezone

import pytest

import dota_history
import img_esports as images
import workspace_dota
import workspace_lol
from tests.test_workspace_all_sports import env, fresh, recs  # noqa: F401
from tests.test_workspace_dota import feed

PP = "https://static.prizepicks.com/images/players/lol/id-01.webp"
RIOT = "https://static.lolesports.com/players/1769083424311_image6-2026-01-22T130312.532.png"


def test_dota_reads_only_the_exact_private_source_and_keeps_the_board_unchanged(monkeypatch):
    doc, now = feed(), datetime.now(timezone.utc).isoformat()
    monkeypatch.setattr(dota_history, "board", lambda **kw: (doc, now))
    monkeypatch.setattr(dota_history, "read", lambda rows: {})
    monkeypatch.setattr(workspace_dota, "_SNAP", None)
    monkeypatch.setenv("SCOUT_DOTA_UD", "0")
    before = workspace_dota._build()[1]
    url = PP.replace("/lol/", "/dota/")
    doc["included"][0]["attributes"].update(image_url=url, league_id=174)
    assert workspace_dota._build()[1] == before
    rows = json.loads(before)["records"]
    def candidates():
        return images.candidates("dota", workspace_dota._SNAP, rows)
    assert candidates() == {"pp-1": (("p", "dota", "pp1"), [url])}
    doc["included"].append({"type": "new_player", "id": "2", "attributes": {"image_url": url + "?v=2"}})
    workspace_dota._build()
    assert candidates() == {}
    doc["included"].pop()
    for bad in ({"combo": True}, {"league_id": 121}, {"image_url": None}):
        doc["included"][0]["attributes"].update({"league_id": 174, "combo": False, "image_url": url, **bad})
        workspace_dota._build()
        assert not candidates()


def test_dota_cross_book_requires_an_exact_source_id():
    def row(book, pid, source):
        return {"sport": "dota", "offer": {"offer_id": pid, "platform": book},
                "player": {"id": pid, "source_id": source, "name": "Same Name"}}
    rows = [row("prizepicks", "pp-123", "7"), row("underdog", "ud-1", "7"),
            row("underdog", "ud-2", "8"), row("underdog", "ud-3", None)]
    snap = {"portrait_sources": {"pp": [("123", PP, True)]},
            "index": {(r["offer"]["platform"], r["offer"]["offer_id"]): r for r in rows}}
    assert set(images.candidates("dota", snap, rows)) == {"pp-123"}
    snap["portrait_sources"]["verified"] = {"pp-123": "7", "ud-1": "7", "ud-2": "8"}
    assert set(images.candidates("dota", snap, rows)) == {"pp-123", "ud-1"}


def test_lol_real_matched_board_prefer_exact_riot_and_fallback_by_pp_id(env):
    path = env.lol.dir / "board.json"
    b = json.loads(path.read_text())
    baseline = recs(env, "lol")
    src = b["portrait_sources"] = {"pp": [["226022", PP, True]],
                                   "riot_ids": {"lol:player:000036": "123456"},
                                   "riot": [["123456", RIOT.replace("https:", "http:"), True]]}

    def publish():
        path.write_text(json.dumps(b))
        env.lol.mtime_bump(path)
        fresh()
        records = recs(env, "lol")
        assert records == baseline
        assert b"static." not in workspace_lol._SNAP["body"]
        return images.candidates("lol", workspace_lol._SNAP, list(records.values()))

    output = publish()
    assert list(output.values()) == [(("p", "lol", "riot123456"), [RIOT])]
    src.pop("riot_ids")
    assert list(publish().values()) == [(("p", "lol", "pp226022"), [PP])]
    src["pp"] = []
    assert publish() == {}


@pytest.mark.parametrize("url", [
    "https://static.prizepicks.com@wrong.example/images/players/p.jpg",
    "http://static.prizepicks.com/images/players/t.jpg",
    "https://static.prizepicks.com/images/teams/t.webp",
    "https://static.prizepicks.com/images/manual/WE_LoL.png",  # a team logo unique to one listed player
    PP.replace("id-01", "CMBO_group_001"), PP.replace("id-01", "Player_Avatar"),
    PP.replace("id-01", "jersey"), PP.replace("id-01", "%2e%2e/m"),
    PP.replace("id-01", "%2564efault"), RIOT, "https://[", None, 33,
])
def test_refuse_untrusted_generic_or_shared_images(url):
    assert not images._image("pp", url)


def test_unresolved_or_ambiguous_lol_player_is_not_a_face():
    row = {"sport": "lol", "player": {"id": "pid"}, "offer": {"offer_id": "a", "platform": "prizepicks"}}
    entry = {"pkey": "pid", "pid": "worker1", "market_key": "pp:10|kills|std|5", "portrait_linked": False}
    snap = {"portrait_sources": {"pp": [("10", PP, True)]}, "index": {("prizepicks", "a"): entry}}
    assert images.candidates("lol", snap, [row]) == {}
    entry["portrait_linked"] = True
    assert "pid" in images.candidates("lol", snap, [row])
    snap["portrait_sources"]["pp"].append(("10", PP.replace("01", "02"), True))
    assert not images.candidates("lol", snap, [row])
    assert not images.candidates("dota", snap, [row])
