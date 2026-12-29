"""The image cache encodes a provider path once and only shares a current sibling's ready file."""
import json

import pytest

import img_cache as cache
import img_index
import img_newsports as photos
from offer_contracts import new_sports_prices as wire
from sports.tests.test_nhl_named_art_1229 import NAMES, named_pair, switches  # noqa: F401
from tests.test_new_sports_images_1221 import _first_page_photo, isolated, png  # noqa: F401
from tests.test_period_portraits_1228_web import NOW, snapshot


@pytest.mark.parametrize("url,name", NAMES)
def test_identical_asset_on_board_and_card_until_receipt_retires(tmp_path, monkeypatch, url, name):
    named_pair(monkeypatch, url, name)
    snap = snapshot(tmp_path, monkeypatch, standard=False)
    (part, full), = snap["period_photo_refs"].items()
    records = [item["rec"] for item in snap["index"].values()]
    period = next(r for r in records if r["player"]["id"] == part)
    assert period["price_ladder_only"] and not period["slip_ok"]
    monkeypatch.setattr(img_index, "_records", lambda *_: (b"current", records, snap))
    assert not json.loads(img_index.build(None, "nhl")[1])["p"]
    expected = url.replace("'", "%27").replace("\u030a", "%CC%8A")
    key = "p", "nhl", "prizepicks88"
    assert cache._SRC == {key: (expected,)}
    fetched = []
    assert cache.fetch_one(key, get=lambda address: fetched.append(address) or png()) == "stored"
    assert fetched == [expected]
    found = json.loads(img_index.build(None, "nhl")[1])["p"]
    assert found[full][0] == found[part][0] == _first_page_photo(monkeypatch, "nhl", period, snap)
    assert found[full][0].startswith(cache.url_path(key) + "?v=")
    assert photos.period_siblings("nhl", snap, photos.sources("nhl", snap)) == {part: full}
    snap["feeds"][wire.PP]["at"] = wire.iso(NOW - wire.LIFE)
    assert set(json.loads(img_index.build(None, "nhl")[1])["p"]) == {full}
    snap["feeds"][wire.PP]["at"] = wire.iso(NOW)
    snap["index"] = {k: item for k, item in snap["index"].items() if item["rec"] is period}
    records[:] = [period]
    assert not json.loads(img_index.build(None, "nhl")[1])["p"]
    assert set(cache._SRC) == {key}
