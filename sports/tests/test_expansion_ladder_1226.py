"""Raw PrizePicks ingestion is orthogonal to standard offers and their forecasts."""
import base64
from copy import deepcopy
import json
import zlib

import pytest

from sports import expansion_ladder as ladder, expansion_offers as offers
from sports.contracts import parse_utc
from sports.tests.test_expansion_offers import pp_tennis, NOW


AT = parse_utc(NOW).timestamp()


def body():
    b = pp_tennis(allowed="over", odds="goblin")
    b["data"][0]["id"] = "77"
    a = b["data"][0]["attributes"]
    a.update(is_live=False, in_game=False)
    b["included"][2]["attributes"] = dict(start_time=a["start_time"], status="scheduled", is_live=False)
    return b


def doc():
    standard = body()
    standard["data"][0]["id"] = "34"
    standard["data"][0]["attributes"].update(odds_type="standard", line_score=3.5)
    return dict(sport="tennis", sources={"prizepicks":dict(ok=True, combined=True, checked_at=NOW)},
                offers=offers.prizepicks(standard, "tennis", NOW))


def save(path, *bodies):
    cap = ladder.Capture("tennis", NOW)
    for b in bodies:
        original = deepcopy(b)
        cap.add(b, 5)
        assert b == original
    cap.save(path)


def test_sibling_is_exact_and_public_board_is_unchanged(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_EXPANSION_PP_LADDER", "1")
    raw = body()
    save(tmp_path, raw, raw)
    d = doc()
    answer = ladder.selection(tmp_path, "tennis", d, AT+2)
    assert not answer["extra"]
    native, revision, choices = answer["linked"][0]
    assert native == "34" and revision == d["offers"][0]["revision"]
    assert choices == [["goblin", 2.5, 1, "77", offers.prizepicks(raw,"tennis",NOW)[0]["revision"]]]
    original = b'{"sport":"tennis"}'
    assert json.loads(ladder.append(original, tmp_path, "tennis", d, AT+2))["pp_ladder"] == answer
    for stamp in (AT-1, AT+300):
        assert ladder.append(original, tmp_path, "tennis", d, stamp) == original
    for edit in (dict(carried=1), dict(ok=False), dict(combined=False), dict(checked_at="2026-11-17T12:00:01Z")):
        changed = deepcopy(d)
        changed["sources"]["prizepicks"].update(edit)
        assert not ladder.selection(tmp_path, "tennis", changed, AT+2)
    for edit in (dict(opponent="Other"), dict(label="Sets"), dict(start="2026-11-21T20:00:00Z")):
        changed = deepcopy(d)
        changed["offers"][0].update(edit)
        assert not ladder.selection(tmp_path, "tennis", changed, AT+2)
    monkeypatch.setenv("SCOUT_EXPANSION_PP_LADDER", "0")
    assert ladder.append(original, tmp_path, "tennis", d, AT+2) == original


@pytest.mark.parametrize("bad", [dict(in_game=True), dict(is_live=True), dict(is_promo=True),
                                 dict(end_time="2026-11-18"), dict(flash_sale_line_score=1.5),
                                 dict(status="suspended"), dict(odds_type="other"), dict(allowed_wager_types=None)])
def test_no_live_promotional_or_closed_number(tmp_path, bad):
    b = body()
    b["data"][0]["attributes"].update(bad)
    save(tmp_path, b)
    assert not ladder.selection(tmp_path, "tennis", doc(), AT+1)


def test_game_and_projection_require_agreement_and_ambiguous_revisions_are_dropped(tmp_path):
    a, b = body(), body()
    for edit in (dict(status="live"), dict(is_live=True), dict(start_time="2026-11-18T18:00:00Z")):
        bad = deepcopy(b)
        bad["included"][2]["attributes"].update(edit)
        save(tmp_path, bad)
        assert not ladder.selection(tmp_path, "tennis", doc(), AT+1)
    b["data"][0]["attributes"]["line_score"] = 1.5
    save(tmp_path, a, b)
    assert not ladder.selection(tmp_path, "tennis", doc(), AT+1)


def test_page_rows_are_retained_above_the_card_cap(tmp_path, monkeypatch):
    docs = []
    for i, stat in enumerate(("Total Games Won", "Total Sets", "Total Tie Breaks")):
        b = body()
        b["data"][0]["id"] = str(100 + i)
        b["data"][0]["attributes"]["stat_type"] = stat
        docs.append(b)
    save(tmp_path, *docs)
    monkeypatch.setitem(ladder.MAX_EXTRAS, "tennis", 1)
    d = doc()
    answer = ladder.selection(tmp_path, "tennis", d, AT+2)
    assert len(answer["linked"]) == len(answer["extra"]) == 1
    raw, = zlib.decompress(base64.b64decode(answer["more"])).splitlines()
    assert {answer["extra"][0][0]["stat"], json.loads(raw)[0]["stat"]} == {"sets_played","tie_breakers_played"}
    monkeypatch.setattr(ladder, "MAX_APPEND", 5)
    assert ladder.append(b'{"base":true}', tmp_path, "tennis", d, AT+2) == b'{"base":true}'
