"""NHL app photos with apostrophes or a decomposed Latin accent."""
from copy import deepcopy
from types import SimpleNamespace
from unicodedata import normalize

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import player_images as images
from sports.tests import test_period_portraits_1228 as periods
from sports.tests.test_player_images_1221 import pp, row
from sports.tests.test_pp_period_prices_1226 import NOW, switches  # noqa: F401

ROOT = "https://static.prizepicks.com/images/"
EXTERNAL = "NHL_player_ABC0001"
DIRECT = ROOT + "players/NHL/Sam_O'Neil_" + EXTERNAL + ".webp"
MANUAL = ROOT + "manual/Sam_Winter-A\u030aland.png"
NAMES = [(DIRECT, "Sam O'Neil"), (DIRECT.replace("'", "%27"), "Sam O'Neil"), (MANUAL, "Sam Winter-Åland")]


def athlete(url, label, **changes):
    fields = dict(league="NHL", combo=False, name=label, display_name=label, ppid=EXTERNAL)
    fields.update(changes)
    return pp("88", url, "nhl", **fields)


def shown(tmp_path, *people):
    images.remember(tmp_path, "nhl", wire.PP, {"included": people})
    return images.for_board(tmp_path, "nhl", [row(88, sport="nhl"), row(89, sport="nhl")])


@pytest.mark.parametrize("url,name", NAMES)
def test_only_the_bound_player_and_exact_asset(tmp_path, url, name):
    player = athlete(url, name)
    assert shown(tmp_path, player) == {"nhl:prizepicks:88": url}
    for change in (dict(name="Other Player"), dict(display_name="Other Player"), dict(league="CFB"),
                   dict(combo=True), dict(ppid="OTHER_player_1")):
        assert not shown(tmp_path, athlete(url, name, **change))
    assert not shown(tmp_path, player, dict(athlete(None, "Other Player"), id="89"))
    alternate = normalize("NFC", url) if url == MANUAL else DIRECT if "%27" in url else DIRECT.replace("'", "%27")
    for other in (alternate, alternate + "?v=2"):
        assert not shown(tmp_path, player, dict(athlete(other, "Other Player", ppid="NHL_player_else"), id="89"))
    assert not images._valid("cfb", wire.PP, "88", url)
    assert not images._valid("nhl", "underdog", "88", url)


def test_wrong_external_id_and_path_tricks_fail_closed(tmp_path):
    name = NAMES[0][1]
    assert not shown(tmp_path, athlete(DIRECT, name, ppid="NHL_player_different"))
    for mark in ("%", "%2F", "%2527", "%2e%2e", "%00", "..", "!", "+", "’", "/", "\\", "?", "#", ":", " "):
        bad = DIRECT.replace("'", mark + "'")
        assert not shown(tmp_path, athlete(bad, name.replace("'", mark + "'")))
    for bad in (MANUAL + "#", MANUAL + "?v=1", MANUAL.replace("Sam", "Other"),
                MANUAL.replace("manual/", "manual/../manual/"), MANUAL.replace("Sam", "S\u0430m")):
        assert not shown(tmp_path, athlete(bad, NAMES[2][1]))


def named_pair(monkeypatch, url, name):
    pair = periods.pair

    def named(*args, **kwargs):
        full, part = pair(*args, **kwargs)
        for body in (full, part):
            a = periods.find(body, "new_player")["attributes"]
            a.update(name=name, display_name=name, ppid=EXTERNAL, image_url=url if body is full else None)
        return full, part
    monkeypatch.setattr(periods, "pair", named)


@pytest.mark.parametrize("url,name", NAMES)
def test_another_owner_in_the_period_tab_vetoes_equivalent_spelling(monkeypatch, url, name):
    named_pair(monkeypatch, url, name)
    main, second = periods.pair("nhl")
    snap = SimpleNamespace(header={"listed": {"227": ["NHL1P", 1]}, "counts": {"227": 1}}, observed=periods.AT,
                           league=lambda lid: second, portrait_teams=lambda: periods.TEAMS)

    def captured():
        board, art = periods.offers.prizepicks(main, "nhl", periods.AT), []
        periods.tabs.merge(board, "nhl", snap, main, periods.offers.prizepicks, art=art)
        return board, art

    before, proof = captured()
    assert proof
    rival = deepcopy(periods.find(second, "new_player"))
    rival["id"] = "89"
    alias = normalize("NFC", url) if url == MANUAL else DIRECT if "%27" in url else DIRECT.replace("'", "%27")
    rival["attributes"].update(image_url=alias + "?v=1", ppid="NHL_player_different")
    second["included"].append(rival)
    assert captured() == (before, [])


@pytest.mark.parametrize("url,name", NAMES)
def test_period_must_still_match_the_active_receipt(tmp_path, monkeypatch, url, name):
    named_pair(monkeypatch, url, name)
    doc = periods.published(tmp_path, monkeypatch, standard=False)
    assert doc["images"] == {"nhl:prizepicks:88": url}
    assert doc["period_photo_refs"] == {"nhl:prizepicks:99000": "nhl:prizepicks:88"}
    for offset, expected in ((1, True), (wire.LIFE - 1, True), (wire.LIFE, False), (wire.LIFE + 1, False)):
        before, refs = deepcopy(doc), {}
        result = images.for_board(tmp_path / "nhl", "nhl", doc["rows"], board=doc, at=NOW+offset, period_refs=refs)
        assert result == (doc["images"] if expected else {})
        assert refs == (doc["period_photo_refs"] if expected else {}) and doc == before
