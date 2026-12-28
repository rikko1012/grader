"""Supplementary isolated integration exercise across the two deployed services."""
from copy import deepcopy
from datetime import datetime, timedelta, UTC
import json

import pytest

import auto_build_evidence as ev
import slip_quality as sq
from sports import snapshots, store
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
