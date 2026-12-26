"""Dota line comparison across different provider labels needs two current DLTV receipts."""
from copy import deepcopy
from datetime import datetime, timezone
import time

import pytest

import dota_estimates as estimates
import dota_underdog as ud
import workspace_dota as app
from tests.test_workspace_dota_ud import one_line


@pytest.fixture
def pair(monkeypatch):
    monkeypatch.setenv("SCOUT_DOTA_FORECAST_SHOW", "1")
    monkeypatch.setenv("SCOUT_DOTA_CARD_DATA", "1")
    monkeypatch.delenv("DOTA_CANDIDATE_JOURNAL", raising=False)
    now = time.time()
    raw = one_line(name="Alias", choices=(("higher", "active"), ("lower", "active")))
    line, = app.ud_normalize(ud.parse(raw, now), ud.stamp(now))
    snap = dict(at=now, index={}, estimates={}, feeds={})
    index = {}
    for book, prefix, team, opp, line_value in (
        ("underdog", "ud", "Blue Team", "Green Team", 15.5),
        ("prizepicks", "pp", "BLU", "GRN", 16.5),
    ):
        rec = deepcopy(line)
        player, market, offer, event = (rec[k] for k in ("player", "market", "offer", "event"))
        player.update(id=prefix + "-42", source_id="42", team=team, opponent=opp)
        event.update(id=prefix + "-123", id_kind=book, teams=[team, opp])
        market.update(period="MAPS 1-2" if prefix == "pp" else "Maps 1-2")
        offer.update(platform=book, offer_id=prefix, line=line_value, revision=prefix + "-revision")
        rec["scout"].update(read_rev=prefix + "-fc", grade="A" if prefix == "pp" else "B", side="over")
        identity = dict(platform=book, offer_key=prefix, revision=offer["revision"], line=line_value,
                        event_id=event["id"], player_id=player["id"], dltv_player_id="42",
                        stat=market["stat"], scope=market["period"])
        settle = dict(stat="kills", scope="maps_1_2", dltv_player_id="42", series_id="123",
                      start_utc=event["start_utc"], graded_by="high_score" if prefix == "ud" else None)
        receipt = dict(identity=identity, settle=settle, forecast_id=rec["scout"]["read_rev"],
                       made_at=datetime.now(timezone.utc).isoformat(), offered_sides=["over", "under"],
                       chances={"over": .6, "under": .4})
        snap["index"][book, prefix] = rec
        snap["estimates"][book, prefix] = receipt
        snap["feeds"][book] = {"state": "ok"}
        index[book, prefix, offer["revision"]] = deepcopy(receipt)
    monkeypatch.setattr(estimates, "_S", dict(estimates._S, index=index))
    monkeypatch.setattr(estimates, "journal_current", lambda x: x is index)
    monkeypatch.setattr(estimates, "forecasts_fresh", lambda: True)
    monkeypatch.setattr(estimates, "platform_fresh", lambda book: True)
    return snap


def books(snap, book="prizepicks", rid="pp"):
    before = deepcopy(snap)
    status, doc = app.line_doc(None, "dota", book, rid, snap=snap)
    assert status == 200 and snap == before
    return [(x["platform"], x["line"], x["grade"]) for x in doc["books"]]


def test_two_proven_offers_keep_their_own_line_and_grade(pair):
    expected = [("prizepicks", 16.5, "A"), ("underdog", 15.5, "B")]
    assert books(pair) == expected
    assert books(pair, "underdog", "ud") == expected[::-1]


@pytest.mark.parametrize("case", [
    "missing", "stale", "rewritten", "series", "player", "map", "time", "fantasy", "scoring", "feed", "held",
])
def test_different_labels_never_link_on_a_name_or_a_price_alone(pair, case):
    key = "underdog", "ud"
    rec, receipt = pair["index"][key], pair["estimates"][key]
    if case == "missing":
        pair["estimates"].pop(key)
    elif case == "stale":
        rec["stale"] = True
    elif case == "rewritten":
        rec["offer"]["revision"] = "new"
    elif case == "series":
        receipt["settle"]["series_id"] = "999"
    elif case == "player":
        rec["player"]["source_id"] = "43"
    elif case == "map":
        rec["market"]["period"] = "Maps 1-3"
    elif case == "time":
        receipt["settle"]["start_utc"] = "2026-01-01T00:00:00Z"
    elif case == "fantasy":
        rec["market"]["stat"] = "MAPS 1-2 Fantasy Points"
    elif case == "scoring":
        receipt["settle"]["graded_by"] = "low_score"
    elif case == "feed":
        pair["feeds"]["underdog"]["state"] = "stale"
    else:
        pair["conflicts"] = {key}
    assert books(pair) == [("prizepicks", 16.5, "A")]
