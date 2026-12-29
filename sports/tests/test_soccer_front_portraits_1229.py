"""Current approved images for exact soccer alternates, outside offers and price capacity."""
import json
from copy import deepcopy

import pytest

from sports import expansion_ladder as ladder
from sports.contracts import parse_utc
from sports.tests.test_expansion_offers import NOW, pp


AT = parse_utc(NOW).timestamp()
ACTOR = "soccer:prizepicks:11"
URL = "https://static.prizepicks.com/images/manual/Player2.png"


def source(url=URL):
    b = pp()
    quote, player, game = b["data"][0], b["included"][0], b["included"][2]
    quote["id"], player["id"] = "111", "11"
    quote["relationships"]["new_player"]["data"]["id"] = player["id"]
    quote["attributes"].update(odds_type="demon", in_game=False, is_live=False)
    player["attributes"].update(team="AAA", image_url=url, combo=False)
    teams = {"away":{"abbreviation":"AAA"},"home":{"abbreviation":"BBB"}}
    game["attributes"] = dict(start_time=quote["attributes"]["start_time"], status="scheduled", is_live=False,
                              metadata={"game_info":{"teams":teams}})
    return b


def publish(directory, b):
    cap = ladder.Capture("soccer", NOW)
    before = deepcopy(b)
    cap.add(b, 82)
    assert b == before
    status = cap.save(directory)
    assert status["groups"] == 1
    return dict(sport="soccer", offers=[], sources={"prizepicks":dict(ok=True, combined=True,
                                                                   checked_at=NOW, ladder=status)})


def read(path, doc):
    return json.loads(ladder.append(b'{}', path, "soccer", doc, AT + 2))["pp_ladder"]


def test_photo_yields_to_exact_active_quote_pages_and_limits(tmp_path, monkeypatch):
    base = read(tmp_path, publish(tmp_path, source(None)))
    doc = publish(tmp_path, source())
    extra = read(tmp_path, doc)
    assert extra.pop("portraits") == {ACTOR:URL}
    assert extra == base and "image_url" not in json.dumps(extra)
    monkeypatch.setattr(ladder, "MAX_APPEND", len(json.dumps(base, separators=(",", ":"))))
    assert read(tmp_path, doc) == base
    assert ladder.append(b'{}', tmp_path, "soccer", doc, AT + 300) == b'{}'
    doc["sources"]["prizepicks"]["carried"] = True
    assert ladder.append(b'{}', tmp_path, "soccer", doc, AT + 2) == b'{}'


@pytest.mark.parametrize("case", ["shared", "placeholder", "manual", "jersey", "unapproved", "ambiguous", "wrong_name",
                                  "wrong_club", "wrong_role"])
def test_invalid_art_cannot_remove_or_change_the_price(tmp_path, case):
    b = source()
    if case in ("shared", "ambiguous", "wrong_name", "wrong_club", "wrong_role"):
        other = deepcopy(b["included"][0])
        if case == "shared":
            other["id"] = "12"
        elif case == "ambiguous":
            other["attributes"]["image_url"] = URL.replace("Player2", "Player3")
        else:
            field = dict(wrong_name="name", wrong_club="team", wrong_role="position")[case]
            other["attributes"][field] = "Unrelated"
        b["included"].append(other)
    else:
        b["included"][0]["attributes"]["image_url"] = {
            "placeholder": URL.replace("Player2", "placeholder"),
            "manual": URL.replace("Player2", "A_Different_Player"), "jersey": URL.replace("/manual/", "/teams/"),
            "unapproved": URL.replace("static.prizepicks.com", "example.invalid")}[case]
    out = read(tmp_path, publish(tmp_path, b))
    assert "portraits" not in out and out["counts"]["extra_prices"] == 1
