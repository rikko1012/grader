"""Only existing, independently approved soccer alternate cards can supply a portrait."""
from copy import deepcopy
import json
import time

import pytest

import img_cache as ic
import img_index as ix
import workspace_expansion as view
from tests.test_expansion_ladder_1226 import data  # noqa: F401
from tests.test_img_cache import cache, png  # noqa: F401


SOURCE = "soccer:prizepicks:102"
URL = "https://static.prizepicks.com/images/players/soccer/Second.webp"


def test_front_card_gets_one_approved_url_without_changing_board_or_slip(cache, data):
    doc, _, build = data
    doc["research"].clear()
    normal, before = build()
    doc["pp_ladder"]["portraits"] = {SOURCE: URL}
    snap, after = build()
    assert before == after and snap["index"] == normal["index"]
    extra = after["records"][1]
    assert extra["price_ladder_only"] and not extra["slip_ok"] and not extra["scout"]["grade"]
    assert b"portrait" not in snap["body"] and URL.encode() not in snap["body"]
    code, detail = view.line_doc(None, "soccer", "prizepicks", extra["offer"]["offer_id"], snap)
    assert code == 200 and URL not in json.dumps(detail)
    pid = extra["player"]["id"]
    assert ix._expansion_extra(snap, after["records"])[pid] == [(SOURCE, URL)]
    assert ix.build(None,"soccer",snapshot=snap)[1] == ix.EMPTY
    key = "p", "soccer", "pp102"
    assert ic._SRC[key] == (URL,)
    assert ic.fetch_one(key, get=lambda _:png()) == "stored"
    face = ic.url_path(key, ic.ready(key)[0])
    assert json.loads(ix.build(None,"soccer",snapshot=snap)[1])["p"][pid][0] == face
    assert ix.first(None, "soccer", [extra], snap)["p"][pid][0] == face


@pytest.mark.parametrize("case", ["role", "club", "player", "event", "quote", "clock", "rev", "source", "closed", "binding",
                                  "owner", "team_art", "off", "competing", "source_art"])
def test_mismatched_or_unavailable_front_quote_is_ineligible(data, monkeypatch, case):
    doc, now, build = data
    doc["research"][view._key(doc["pp_ladder"]["extra"][0][0])]["identity"]["player_id"] = "soccer:player:espn:102"
    doc["pp_ladder"]["portraits"] = {SOURCE: URL}
    snap, board = build()
    r = board["records"][1]
    key = "prizepicks", r["offer"]["offer_id"]
    card = snap["pending_cards"][key]
    assert ix._expansion_extra(snap, board["records"]) == {"soccer:player:espn:102": [(SOURCE, URL)]}
    if case in ("role", "club", "player"):
        r["player"][dict(role="role", club="team", player="id")[case]] = "wrong"
    elif case == "event":
        r["event"]["id"] = "wrong"
    elif case == "quote":
        r["offer"]["line"] += 1
    elif case == "clock":
        r["event"]["lock_utc"] = "2025-01-01T00:00:00Z"
    elif case == "rev":
        card["offer"]["revision"] = "other"
    elif case == "source":
        card["offer"]["player_id"] = "soccer:underdog:102"
    elif case == "binding":
        card["research"]["fixture_binding"] = "other"
    elif case == "closed":
        monkeypatch.setattr(time, "time", lambda:now+100)
    elif case == "owner":
        card["research"]["identity"]["player_id"] = "soccer:player:espn:123"
    elif case == "team_art":
        card["portrait"] = URL.replace("/players/", "/teams/")
    elif case == "off":
        monkeypatch.setenv("SCOUT_EXPANSION_PP_LADDER", "0")
    elif case == "competing":
        snap["index"][key] = deepcopy(card)
    elif case == "source_art":
        snap["images"] = {SOURCE: URL.replace("Second", "Different")}
    assert not ix._expansion_extra(snap, board["records"])


def test_deadline_inside_a_hot_memo_never_serves_a_locked_actor(cache, data, monkeypatch):
    doc, now, build = data
    doc["research"][view._key(doc["pp_ladder"]["extra"][0][0])]["identity"]["player_id"] = "soccer:player:espn:102"
    doc["pp_ladder"]["portraits"] = {SOURCE: URL}
    snap, board = build()
    r = board["records"][1]
    actor = r["player"]["id"]
    key = "p", "soccer", "e102"
    ic._write(key, png())
    monkeypatch.setattr(ix, "_snap", lambda *a:snap)
    monkeypatch.setattr(time, "time", lambda:now+99)
    assert actor in json.loads(ix.index(None, "soccer", wait=True))["p"]
    monkeypatch.setattr(time, "time", lambda:now+100)
    with ix._SPORT_LOCKS["soccer"]:
        assert actor not in json.loads(ix.index(None, "soccer"))["p"]
    assert actor not in json.loads(ix.index(None, "soccer", wait=True))["p"]
    assert ix.first(None, "soccer", [r], snap) == {}
