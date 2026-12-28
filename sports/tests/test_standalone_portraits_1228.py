"""Research-only alternate prices have an exact provider athlete too."""
from copy import deepcopy

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import player_images as images
from sports.tests.test_new_sports_prices_1226 import AT, CLOCK, PP, capture, current, source, standalone  # noqa: F401


def slate(root, sp):
    capture(root, sp)
    plain = current(root, sp)
    images.remember(root / sp, sp, PP, source("pp_" + sp))
    other, = plain["research_prices"][PP]["other"]
    entry, _ = wire.extra(sp, AT, other, CLOCK + 1)
    pid = entry["offer"]["player_id"]
    assert pid not in {r["offer"]["player_id"] for r in plain["rows"]}
    return plain, pid, images._read(images._path(root / sp, PP))[pid.split(":")[-1]]


@pytest.mark.parametrize("sp", ["nhl", "cbb"])
def test_provider_photo_only_no_new_offer_or_grade(tmp_path, monkeypatch, sp):
    original, pid, url = slate(tmp_path, sp)
    got = current(tmp_path, sp)
    assert got["images"][pid] == url
    assert {k: v for k, v in got.items() if k != "images"} == original
    # A rollback also invalidates the encoded response without a new slate.
    monkeypatch.setenv("SPORTS_PRICE_PORTRAITS_1228", "0")
    rolled = current(tmp_path, sp)
    assert pid not in rolled.get("images", {})
    assert {k: v for k, v in rolled.items() if k != "images"} == original
    monkeypatch.delenv("SPORTS_PRICE_PORTRAITS_1228")
    assert current(tmp_path, sp) == got


@pytest.mark.parametrize("issue", [
    "expired", "future", "digest", "malformed", "empty", "mismatch", "state", "other_sport",
    "source", "moved", "bad_id", "no_space", "duplicate", "disabled",
])
def test_standalone_rejects_mismatches_without_displacing_standard_art(tmp_path, issue, monkeypatch):
    plain, pid, url = slate(tmp_path, "cbb")
    batch = plain["research_prices"][PP]
    item, = batch["other"]
    at = CLOCK + 1
    d = tmp_path / "cbb"
    baseline = images.for_board(d, "cbb", plain["rows"])
    assert baseline and pid not in baseline and url not in baseline.values()
    if issue == "expired":
        at = CLOCK + wire.LIFE
    elif issue == "future":
        at = CLOCK - 1
    elif issue == "digest":
        item[1][0] = "invalid"
    elif issue == "malformed":
        batch["other"] = [[None], [[], {}, True], [11, 42, 53]]
    elif issue == "empty":
        batch["other"] = []
    elif issue == "mismatch":
        plain["feeds"][PP]["at"] = wire.iso(CLOCK - 1)
    elif issue == "state":
        plain["feeds"][PP]["state"] = "failed"
    elif issue == "other_sport":
        batch["sport"] = "cfb"
    elif issue == "source":
        batch["platform"] = wire.UD
    elif issue == "moved":
        item[0][wire.OFFER.index("line")] += 1
    elif issue == "bad_id":
        item[0][wire.OFFER.index("player_id")] = "cbb:prizepicks:191"
    elif issue == "no_space":
        monkeypatch.setattr(images, "MAX_RESPONSE", sum(len(k)+len(v)+6 for k,v in baseline.items()))
    elif issue == "duplicate":
        body = source("pp_cbb")
        player = next(x for x in body["included"] if x["type"] == "new_player" and
                      str(x["id"]) == pid.split(":")[-1])
        body["included"].append(dict(player, id="77777"))
        images.remember(d, "cbb", PP, body)
    elif issue == "disabled":
        monkeypatch.setenv("SCOUT_PP_LADDERS", "0")
    before = deepcopy(plain)
    assert images.for_board(d, "cbb", plain["rows"], board=plain, at=at) == baseline
    assert plain == before
