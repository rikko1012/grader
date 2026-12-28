"""Supplementary isolated integration exercise across the two deployed services."""
from copy import deepcopy
from datetime import datetime, timedelta, UTC
import json

import pytest

import auto_build_evidence as ev
import slip_quality as sq
from offer_contracts import ab_display
from sports import snapshots, store
from sports.model import nflpa
from sports.tests import test_auto_build_results_1215 as fixtures
from sports.tests.test_auto_build_results_1215 import CAL, NOW, _build, _seed
from tests.test_audit1128_autobuild import rec


@pytest.mark.parametrize("league", ["nba", "nfl"])
def test_sports_result_to_private_web_evidence(league, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromisoformat(NOW)
    monkeypatch.setattr(ev, "datetime", Clock)
    monkeypatch.setenv("SCOUT_SELECTION_PRICE","1")
    with store.opened() as con:
        pp = _seed(con,league,book="prizepicks",player=1,oid="pp1",value=52.)
        ud = _seed(con,league,book="underdog",player=2,oid="ud2",value=60.)
        payload = json.loads(json.dumps(_build(con,league)))
    assert len(payload["cells"]) == 2
    table = {"matched": {league: ev.index(payload,league,sq.SPORT_BANDS)}}
    assert len(table["matched"][league]["cells"]) == 2
    for fc, offer, shown, _ in (pp, ud):
        raw = dict(platform=offer.platform, line=offer.line, record_id=shown["record_id"], variant=offer.variant,
                   sides=[vars(s) for s in offer.sides], last_seen_at=offer.observed_at, source_updated_at=None,
                   gradable=True, forecast_id=fc.forecast_id, x={"v":"cf-2", "gp":"sports-gp-1"},
                   cal=dict(f=fc.forecast_id,v=CAL,po=.32,pu=.68))
        q = json.loads(json.dumps(snapshots.compact_quote(raw)))
        fcs = snapshots.compact_forecasts({fc.forecast_id:snapshots.forecast_view(fc,shown["record_id"])},
                    [{"quotes": [{"forecast_id": fc.forecast_id}], "kalshi_near": []}])
        x = {"fid":fc.forecast_id, "scope":fc.scope, "model":"sm-1"}
        proof = ev.profile(q, fcs[fc.forecast_id], x)
        assert proof is not None
        current = rec(sport=league,book=offer.platform,stat=offer.stat,p=.68,side="under",line=offer.line,now=Clock.now())
        current["_ab_profile"] = proof
        current["scout"].update(chance_basis="incl_push", model_version="sm-1")
        for side in ("over","under"):
            current["offer"][side]["payout"] = offer.side(side).multiplier
        before = deepcopy(current)
        prior = sq.make_leg(current, None)
        candidate = sq.make_leg(current, table)
        assert current == before
        assert {k:candidate[k] for k in prior} == prior
        assert candidate["selection_evidence"]["platform"] == offer.platform
        assert candidate["selection_evidence"]["observed"] == (1 if offer.platform == "prizepicks" else 0)
        assert sq.all_hit([candidate]) == sq.all_hit([prior])


@pytest.mark.parametrize("book", ["prizepicks", "underdog"])
def test_current_receiving_fit_is_bound_to_the_offer_and_reproduced(book, monkeypatch):
    for field in ("ROSTER", "OFFER", "FORECAST", "DISPLAY", "START", "FINAL", "NOW"):
        instant = datetime.fromisoformat(getattr(fixtures, field)) + timedelta(days=14)
        monkeypatch.setattr(fixtures, field, instant.isoformat().replace("+00:00", "Z"))

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromisoformat(fixtures.NOW)

    monkeypatch.setattr(ev, "datetime", Clock)
    corrected = nflpa.adjust("rec_yds", .08, .92, 0., 54., 55.5, True, ())
    assert corrected["v"] == ab_display.NFL_RECEIVING
    shown_p = corrected["pu"]
    raw_fc = dict(p_over=.08, p_under=.92, p_over_given_no_push=.08, p_under_given_no_push=.92)
    with store.opened() as con:
        fc, offer, seen, _ = _seed(con, "nfl", book=book, event=7, oid="valid", chance=shown_p,
                                   display=fixtures.DISPLAY, cal=corrected["v"], fc_changes=raw_fc)
        _seed(con, "nfl", book=book, event=8, oid="different", chance=shown_p + .08,
              display=fixtures.DISPLAY, cal=corrected["v"], fc_changes=raw_fc)
        _seed(con, "nfl", book=book, event=9, oid="version", chance=shown_p,
              display=fixtures.DISPLAY, cal="pa-1b:2026-12-15", fc_changes=raw_fc)
        payload = _build(con, "nfl", fixtures.NOW)
    assert payload["audit"]["accepted"] == 1, payload["audit"]
    assert payload["audit"]["rejected"] == {"display_correction": 1, "display_version": 1}
    assert len(payload["cells"]) == 1
    data = ev.index(payload, "nfl", sq.SPORT_BANDS)
    assert len(data["cells"]) == 1
    assert not ev.index(payload, "nba", sq.SPORT_BANDS)
    for changes in ({"stat":"pass_yds"}, {"stat":"rush_att"}, {"sm3":"sm3-2"},
                    {"display_cal":"pa-1b:2026-12-15"}, {"uncalibrated": True},
                    {"through":"2026-12-14T23:59:59Z"}):
        assert not ev.index(dict(payload, cells=[dict(payload["cells"][0], **changes)]), "nfl", sq.SPORT_BANDS)

    raw = dict(platform=offer.platform, line=offer.line, record_id=seen["record_id"], variant=offer.variant,
               last_seen_at=offer.observed_at, source_updated_at=None,
               sides=[vars(s) for s in offer.sides], gradable=True, forecast_id=fc.forecast_id,
               x={"v":"cf-2","gp":"sports-gp-1"}, cal=dict(corrected, f=fc.forecast_id))
    quote = json.loads(json.dumps(snapshots.compact_quote(raw)))
    fcs = snapshots.compact_forecasts({fc.forecast_id:snapshots.forecast_view(fc,seen["record_id"])},
              [{"quotes":[{"forecast_id":fc.forecast_id}], "kalshi_near":[]}])
    saved = fcs[fc.forecast_id]
    x = {"fid":fc.forecast_id, "scope":fc.scope, "model":"sm-1", "st":fc.stat, "at":saved["at"],
         "po":corrected["po"], "pu":corrected["pu"], "pp":0.}
    profile = ev.profile(quote, saved, x, sport="nfl")
    assert profile and profile[2] == corrected["v"]
    assert not ev.profile(quote, saved, x, sport="nba")
    assert not ev.profile(quote, saved, dict(x, st="pass_yds"), sport="nfl")
    assert not ev.profile(quote, saved, dict(x, pu=.82), sport="nfl")
    assert not ev.profile(quote, dict(saved, po=.55), x, sport="nfl")
    assert not ev.profile(quote, dict(saved, at=NOW), dict(x, at=NOW), sport="nfl")
    assert not ev.profile(dict(quote, ca=dict(quote["ca"], calfb="no-signal")), saved, x, sport="nfl")
    current = rec(sport="nfl", book=book, stat=fc.stat, p=shown_p, side="under", line=offer.line, now=Clock.now())
    current["_ab_profile"] = profile
    current["scout"].update(chance_basis="incl_push", model_version="sm-1")
    for side in ("over", "under"):
        current["offer"][side]["payout"] = offer.side(side).multiplier
    table = {"matched":{"nfl":data}}
    before = deepcopy(current)
    rank = ev.selection(current,table,sq.SPORT_BANDS,shown_p,.55,20)
    assert current == before and set(rank) == {"selection_score","selection_evidence"}
    assert rank["selection_evidence"]["versions"][2] == ab_display.NFL_RECEIVING
    current["scout"]["no_stake"] = "model_zero"
    assert ev.selection(current,table,sq.SPORT_BANDS,shown_p,.55,20) == {}


def test_no_signal_and_earlier_fits_do_not_share_receiving_history():
    assert set(k for k,v in nflpa.V.items() if v > nflpa.V_MIN) == {"rec", "rec_yds"}
    for stat in nflpa.W:
        assert ab_display.supported(ab_display.NFL_RECEIVING, "nfl", stat, None) == (stat in ("rec", "rec_yds"))
    with store.opened() as con:
        _seed(con, "nfl", cal=ab_display.NFL_RECEIVING)
        out = _build(con, "nfl")
    assert not out["cells"] and out["audit"]["rejected"] == {"display_correction":1}


def test_result_reuse_depends_on_shared_display_contract(tmp_path, monkeypatch):
    from sports import config, results_public as results

    path = tmp_path / "ab_display.py"
    monkeypatch.setattr(config, "PKG_DIR", tmp_path / "sports")
    monkeypatch.setattr(ab_display, "__file__", str(path))
    monkeypatch.setenv("SPORTS_RESULTS_KEEP", "1")
    fill = {league: {"inputs": "unchanged"} for league in snapshots.LEAGUES}
    path.write_text("first")
    old = results._inputs(fill, NOW)
    assert old and old == results._inputs(fill, NOW)
    path.write_text("newer")
    assert old != results._inputs(fill, NOW)
