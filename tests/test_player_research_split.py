"""Research calculations are scoped to the same current row and the exact chart sample."""
import copy
from datetime import datetime, timedelta, timezone
import json
import sys
from types import SimpleNamespace

import pytest

import dist_view
import line_chance
import player_research
import player_research_split as split
import workspace_api as api
import workspace_lol


class Handler:
    def send(self, status, body, **kwargs):
        return status, json.loads(body) if isinstance(body, bytes) else body


def make_row(sport, stat):
    start = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    raw = dict(id="s-1", book="underdog", player="Example", nick="Example", team_name="Home",
               opp_name="Away", match_id="hltv:234", line=32.5, prop=stat, scope="12", bo=3, start=start,
               higher=1, lower=1, perf_on=True, graded_line=32.5, player_id=155, grade="B", units=.5)
    if sport == "cs2":
        if stat == "hs":
            raw.update(dist=dict(kind="hs_bb", lam_kills=63., hs_per_kill=.5, scope="12", c=1.457))
        else:
            raw.update(dist=dict(kind="normal", lam=34., sd=8.))
        pmf = dist_view.pmf(raw["dist"])
        o, u, q = line_chance._three(pmf, raw["line"])
        mean = sum(k * v for k, v in pmf.items())
        side, p = line_chance._cs2_side(o, u, stat, mean, raw["line"])
        raw.update(side="More" if side == "over" else "Less", p=round(p if side == "over" else 1-p, 3),
                   model_outcomes=dict(over=o, under=u, push=q))
    else:
        o, u, q = line_chance.nb_probs(31.8, 18., raw["line"])
        raw.update(po=o, pu=u, nb=18., lam=31.8, side="Less", p=round(u, 4), fc_line=raw["line"])
    rec = api.record_of(raw)
    if sport == "lol":
        rec.update(sport="lol")
        raw.update(rec=json.dumps(rec).encode(), stat=stat, scope="Maps 1-2")
    return rec, raw


def history(rec):
    def game(i):
        k = 10 + i * 2
        maps = [dict(n=j, rounds=22, kills=k, hs=k//2, assists=k) for j in (1, 2)]
        return {"date": (datetime.now(timezone.utc)-timedelta(days=i+1)).date().isoformat(),
                "map_details": maps, "opponent": str(i), "value": sum(m[rec["market"]["stat"]] for m in maps)}
    return dict(identity=player_research.identity(rec), series=[game(i) for i in range(8)], comparable=True)


def harness(patch, sport="cs2", stat="kills"):
    rec, raw = make_row(sport, stat)
    doc = history(rec)
    srv = SimpleNamespace(WORKSPACE_API="/api/upgrade/", BOARD={raw["id"]: raw},
                          studio_rate_ok=lambda *a, **kw: kw['limit'] == 120,
                          shared=lambda k, run, **kwargs: run())
    patch.setenv("SCOUT_RESEARCH_1220", "1")
    patch.setenv("RESEARCH_TABS_1220", "1")
    patch.setitem(api._ST, "srv", srv)
    patch.setattr(api, "identity", lambda *a: ("sample", False, "player-split"))
    patch.setattr(api, "store", lambda: object())
    patch.setattr(api, "_v3_request", lambda h: True)
    patch.setattr(api, "_line_shared", lambda *a: (200, json.dumps(dict(record=rec)).encode()))
    patch.setattr(player_research, "for_line", lambda *a: copy.deepcopy(doc))
    patch.setattr(api if sport == "cs2" else workspace_lol, "_SNAP", {"index": {("underdog", raw["id"]): raw}})
    def get(endpoint="player-research", **kwargs):
        params = dict(sport=sport, book="underdog", id=raw["id"], rev=rec["offer"]["revision"])
        params.update(kwargs)
        return api.handle(Handler(), srv, "GET", srv.WORKSPACE_API+endpoint, params)
    return get, doc, raw, rec


@pytest.mark.parametrize("sport,stat", [("cs2", "kills"), ("cs2", "hs"), ("lol", "assists")])
def test_distribution_parity_and_filtered_support(monkeypatch, sport, stat):
    pytest.importorskip("research_"+sport, reason="optional split distribution module")
    get, data, x, rec = harness(monkeypatch, sport, stat)
    before = copy.deepcopy((data, x, rec))
    status, card = get()
    assert status == 200 and card["split_market"] == stat + ":12"
    ids = [r["research_id"] for r in card["series"]]
    assert len(set(ids)) == len(data["series"]) and all(r["split_maps"] == 2 for r in card["series"])
    for value in ("32.5", "30", "33.5"):
        code, full = get("player-split", ids=",".join(ids), line=value)
        assert code == 200 and full["n"] == 8 and full["maps"] == 16
        p = full["split_chance"]
        assert p["available"] and p["p_side"] == pytest.approx(p["official"]["at_this_line"]["p_side"], abs=.00051)
        assert p["official"]["p_side"] == pytest.approx(rec["scout"]["p_side"], abs=.00051)
    code, kept = get("player-split", ids=",".join(ids[3:]), line="32")
    assert code == 200 and kept["n"] == 5 and kept["maps"] == 10
    assert kept["split_chance"]["available"] and kept["split_chance"]["maps"] == 10
    assert kept["split_chance"]["projection"] != full["split_chance"]["projection"]
    assert kept["push"] == (1 if stat != "hs" else 0)
    thin = get("player-split", ids=",".join(ids[:3]), line="32")[1]
    assert thin["thin"] and not thin["split_chance"]["available"] and "p_side" not in thin["split_chance"]
    assert before == (data, x, rec)


def test_invalid_inputs_rejected_before_expensive_reads(monkeypatch):
    get, *_ = harness(monkeypatch)
    monkeypatch.setattr(api, "_line_shared", lambda *args: pytest.fail("read an invalid split"))
    valid = dict(ids="00000000000000.2", line="31.5")
    for bad in (dict(line="-1"), dict(line="nan"), dict(ids=valid["ids"]*2), dict(ids=valid["ids"]+","+valid["ids"]),
                dict(rev=""), dict(line="1e18"), dict(line="1001"), dict(sport="nba"), dict(ids=""), dict(ids="bad")):
        assert get("player-split", **{**valid, **bad})[0] == 400


def test_stale_samples_bad_maps_held_and_moved_offer(monkeypatch):
    # The binding and row checks run even on branches where the optional solver is absent.
    monkeypatch.setitem(sys.modules, "research_cs2", SimpleNamespace(split_chance=lambda *a: pytest.fail("old input")))
    get, data, raw, rec = harness(monkeypatch)
    code, card = get()
    assert code == 200
    token = card["series"][0]["research_id"]
    assert get(rev="obsolete")[0] == 409
    assert get("player-split", ids=token, line="25", rev="obsolete")[0] == 409
    assert get("player-split", ids=token, line="25", book="prizepicks")[0] == 409
    data["series"][-1]["opponent"] = "Revised"
    assert get("player-split", ids=token, line="25")[0] == 409
    sample = data["series"][1]["map_details"]
    sample.append(dict(n=3, kills=10, rounds=20))
    assert "split_market" not in get()[1]
    sample.pop()
    sample[0]["n"] = 2
    assert "split_market" not in get()[1]
    sample[0]["n"] = 1
    rec["scout"]["hold"] = {"label": "Role change"}
    assert "split_market" not in get()[1]
    rec["scout"]["hold"] = None
    raw["graded_line"] = 35.5
    assert "split_market" not in get()[1]
    raw["graded_line"] = 32.5
    monkeypatch.setenv("RESEARCH_TABS_1220", "0")
    assert "split_market" not in get()[1]


@pytest.mark.parametrize("stat", ["kills", "hs"])
def test_split_uses_exact_live_calibration_or_returns_no_estimate(monkeypatch, stat):
    import esports_cal as ec
    import research_cs2

    get, data, raw, rec = harness(monkeypatch, "cs2", stat)
    original = copy.deepcopy(raw)
    mapping = {"tag": "ct-1:live"}

    def translate(p):
        return round(.5 + (p - .5) * .5, 3)

    monkeypatch.setattr(ec, "_obj", lambda: mapping)
    monkeypatch.setattr(ec, "_tag", lambda obj: obj["tag"])
    monkeypatch.setattr(ec, "_side_chance", lambda obj, prop, scope, side, p: translate(p))
    raw.update(p_raw=raw["p"], p=translate(raw["p"]), cal_v=mapping["tag"])
    rec.update(api.record_of(raw))
    baseline = copy.deepcopy((raw, rec))
    card = get()[1]
    ids = [r["research_id"] for r in card["series"]]
    assert len(ids) == 8
    for test_line in ("32.5", "31", "36.5"):
        for selected in (ids, ids[1:]):
            res = get("player-split", ids=",".join(selected), line=test_line)[1]["split_chance"]
            assert res["available"] and res["calibration"] == mapping["tag"]
            rows = [dict(split._convert(r, "cs2", stat+":12", "12"), id=i) for i, r in enumerate(data["series"])]
            expected = research_cs2.split_chance(original, rows, rows[-len(selected):], float(test_line),
                                                 datetime.now(timezone.utc).date())
            assert res["p_side"] == translate(expected["p_side"])
            assert res["p_over"] + res["p_under"] == pytest.approx(1)
            assert res["p_push"] == expected["p_push"]
            assert res["official"]["p_side"] == raw["p"]
    assert (raw, rec) == baseline
    mapping["tag"] = "ct-1:other"
    assert "split_market" not in get()[1]
    direct = research_cs2.split_chance(raw, rows, rows, 32.5)
    assert not direct["available"] and "p_side" not in direct
    mapping["tag"] = raw["cal_v"]
    raw["p_raw"] = .99
    assert not research_cs2.split_chance(raw, rows, rows, 32.5)["available"]
