"""A conflicting DLTV account cannot supply a different player's stats or slip."""
from copy import deepcopy
from datetime import datetime, timezone
import time

import pytest

import dota_estimates as estimates
import dota_underdog as ud
import workspace_dota as app
from tests.test_workspace_dota_ud import one_line, rec_like


@pytest.fixture
def offer(monkeypatch):
    monkeypatch.setenv("SCOUT_DOTA_CARD_DATA", "1")
    monkeypatch.setenv("SCOUT_DOTA_FORECAST_SHOW", "1")
    monkeypatch.delenv("DOTA_CANDIDATE_JOURNAL", raising=False)
    for name in ("psrc", "pest", "portrait_sources", "trace_conflicts"):
        monkeypatch.setattr(app._TL, name, {}, raising=False)
    monkeypatch.setattr(estimates, "count_conflict", lambda: None)
    monkeypatch.setattr(estimates, "forecasts_fresh", lambda *a: True)
    monkeypatch.setattr(estimates, "platform_fresh", lambda *a: True)
    data = one_line(name="Player", choices=(("higher", "active"), ("lower", "active")))
    row, = app.ud_normalize(ud.parse(data, time.time()), ud.stamp(time.time()))
    row["player"].update(source_id="11", role="Mid")
    sample = dict(n=3, over=3, under=0, push=0)
    row["history"].update(avg=23, l5=sample, l10=sample, l20=sample, season=sample)
    view = dict(identity={"dltv_player_id": "11"}, made_at=datetime.now(timezone.utc).isoformat(),
                label="test", explanation="", chances={"over": .6, "under": .4}, decided={"over": .6, "under": .4},
                projection=17, median=17, range80=[10, 20], p_push=0, p_void=0,
                letter="B", offered_sides=["over", "under"], chosen_side="over", chosen_p=.6,
                forecast_id="example", stake_units=.5, slip_ok=True, model_version="example",
                settle=dict(series_id="42", dltv_player_id="11", scope="maps_1_2", graded_by="high_score", stat="kills"))
    monkeypatch.setattr(estimates, "current", lambda: ({"row": view}, False))
    monkeypatch.setattr(estimates, "estimate_for", lambda rec, index: index["row"])
    key = "underdog", row["offer"]["offer_id"]
    app._player_src([row], {"player": {"id": 11, "role": 2, "rows": []}})
    games = [dict(id=str(i), date=f"2025-12-0{i}T12:00:00Z", value=23) for i in (3, 2, 1)]
    snap = dict(at=time.time(), index={key: row}, feeds={"underdog": {"state": "ok"}},
                player_src=app._psrc(), histories={key[1]: games}, estimates=app._pest())
    return row, key, view, snap


def _clean_card(key, snap):
    before = deepcopy(snap)
    status, doc = app.line_doc(None, "dota", *key, snap=snap)
    assert status == 200 and snap == before
    assert not doc.get("player_data") and not doc.get("dota") and not doc.get("h2h")
    assert not doc["history"]["series"] and not doc["history"]["tally"] and doc["history"]["avg"] is None
    assert not doc["record"]["history"]["l10"] and not doc["record"]["player"].get("source_id")
    assert not doc["record"]["slip_ok"] and not doc["record"]["scout"].get("grade")
    assert len(doc["books"]) == 1 and not doc["books"][0]["grade"]
    assert [x["label"] for x in doc["context"]["rows"]] == ["Source", "Period"]
    assert doc["record"]["offer"] == snap["index"][key]["offer"]


def test_conflicting_history_cannot_return_as_a_point_projection(offer):
    row, key, view, snap = offer
    view["identity"]["dltv_player_id"] = view["settle"]["dltv_player_id"] = "22"
    app._apply_estimates([row])
    snap["conflicts"] = frozenset(app._TL.trace_conflicts)
    app._history_points([row], snap["feeds"], snap["histories"])
    assert key in snap["conflicts"] and "dota_estimate" not in row
    assert "point_estimate" not in row
    assert not row["player"].get("source_id") and not row["player"].get("role")
    assert not row["history"]["l10"] and not row["history"].get("season")
    _clean_card(key, snap)


@pytest.mark.parametrize("changed", ["entry", "board"])
def test_conflicting_identity_in_cached_snapshot_blocks_card_and_leg(offer, monkeypatch, changed):
    row, key, view, snap = offer
    app._apply_estimates([row])
    monkeypatch.setattr(app, "snapshot", lambda *_: snap)
    leg = dict(book=key[0], row_id=key[1], side="over", shown_p=.6,
               read_rev="example", line=row["offer"]["line"], rev=row["offer"]["revision"])

    def check():
        return app.check_leg(None, leg, "dota", datetime.now(timezone.utc))
    assert check()["ok"]
    if changed == "entry":
        snap["player_src"][key]["player"]["id"] = 22
    else:
        row["player"]["source_id"] = "22"
    check_result = check()
    assert not check_result["ok"] and check_result["current"] is None
    _clean_card(key, snap)


def test_same_nickname_is_not_a_cross_book_match_for_conflicting_ids():
    first, other = rec_like("prizepicks", name="Player"), rec_like("underdog", name="Player")
    first["player"]["source_id"] = "11"
    other["player"]["source_id"] = 22
    assert not app.same_prop(first, other)
    other["player"]["source_id"] = 11
    assert app.same_prop(first, other)


@pytest.mark.parametrize("stale", [False, True])
def test_confirmed_history_survives_forecast_expiry(offer, stale):
    row, key, _, snap = offer
    app._apply_estimates([row])
    if stale:
        row["stale"] = True
    status, doc = app.line_doc(None, "dota", *key, snap=snap)
    assert status == 200 and bool(doc.get("dota")) != stale
    assert doc["history"]["series"] == snap["histories"][key[1]]
    assert doc["record"]["history"]["avg"] == 23
    assert doc["record"]["player"]["source_id"] == "11" and doc["record"]["player"]["role"] == "Mid"
