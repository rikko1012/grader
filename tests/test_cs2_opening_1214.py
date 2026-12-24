"""Single-map trials never inherit the series market from a multi-map match."""

from __future__ import annotations

from contextlib import closing
from datetime import date
from pathlib import Path
import copy
import json
import sqlite3
import pytest
import perf_shadow as fh
import perf
from forecast_feedback import cs2_opening as m, cs2_rounds, opportunity as op

NOW = "2026-12-17T05:10:00Z"
READ = "2026-12-17T05:09:30Z"
START = "2026-12-17T06:00:00Z"


def example(stat="kills", price=0.61, line=13.5):
    day = date(2026, 12, 17).toordinal()
    history = dict(
        player=dict(
            live_id=[7654],
            id=[7654],
            live=[[day - 22, 18, 22, 8, True, True]],
            extra=[[day - 6, 12, 21, 7, True, True]],
        ),
        opp=dict(id=456, live_id=456, live=[[day - 20, 80, 24]], extra=[[day - 1, 61, 22]]),
        opponent="Opp",
        day=day,
        prop=stat,
        scope="1",
        lan=True,
    )
    pv = dict(
        selected="thunderpick",
        source="thunderpick",
        canonical_start=START,
        series_format="bo1",
        availability="current",
        market="Match Winner",
        p_team=price,
        p_opp=1 - price,
        blip=False,
        draws_possible=False,
        fixture_id=100,
        retrieved_at=READ,
        selected_at=READ,
        quote_age_s=0,
    )
    gi = dict(
        bo=1, line=line, prop=stat, scope="1", p_team_market=price, odds_provenance=pv, line_type="standard"
    )
    live = fh.project_arm("live", history)
    full = fh.project_arm("fh1", history)
    sha = fh.sha(history)
    rec = dict(
        scope="1",
        line=line,
        day=day,
        prop=stat,
        challenger="fh-1",
        computed_at=READ,
        gi_sha=fh.sha(gi),
        inputs_sha=sha,
        n0_check=dict(exact=True),
        published=dict(proj_version=live["version"], p_more=0.502, **{"lambda": live["lambda"]}),
        read_at=dict(player=READ, opp=READ),
        fh1=dict(lambda_perf=full["lambda"]),
        adds=dict(player_maps=1),
    )
    return dict(
        grader_inputs=dict(gi, perf=live),
        grade=dict(
            prop=stat,
            line=line,
            scope="1",
            p_more=0.502,
            lambda_final=live["lambda"],
            probs_raw=dict(over=0.502, under=0.498, push=0),
            projection_source=live["version"],
            line_type="standard",
        ),
        _fh1=dict(rec=rec, bodies={sha: ("snapshot", fh.pack(history))}),
        player_block={"player": {"id": 7654}},
        next_match=dict(bo=1, start=START, hltv_match=123),
        book=dict(
            book="underdog",
            market_id="ud:2",
            start=START,
            quote=dict(feed_odds_type="standard", board_at=READ, over_available=True, under_available=True),
        ),
    )


def run(r):
    return m.predict(r, dict(state="GRADE"), "control", NOW, "hltv:123")


def test_registered():
    doc = json.loads(
        (Path(__file__).resolve().parents[1] / "gradecore" / "cs2_opening_map_1214.json").read_text()
    )
    assert doc["registered"] == m.REGISTERED and op.digest(doc) == m.PROTOCOL


@pytest.mark.parametrize("stat", ["kills", "hs"])
def test_independent_rate_and_market(stat):
    original = example(stat)
    snap = copy.deepcopy(original)
    a, b = run(original)
    assert original == snap
    assert a["period"] == b["period"] == "map1"
    assert op.identity(a) != op.identity(b)
    assert a["ref"] == b["ref"] and a["candidate_version"] != b["candidate_version"]
    assert a["evidence"]["additional_maps"] == 1 and a["evidence"]["sample_maps"] == 2
    assert a["evidence"]["expected_rounds"] == perf.PARAMS["base_r"]
    assert b["evidence"]["expected_rounds"] == pytest.approx(cs2_rounds.round_expectation(0.61)[0])
    assert a["candidate"] != b["candidate"] and a["candidate"] != a["baseline"]
    assert 0 < a["raw_candidate_over"] < 1 and 0 < b["raw_candidate_over"] < 1
    d, e = run(example(stat, price=0.95))
    assert a["candidate"] == d["candidate"] and b["candidate"] > e["candidate"]
    f, g = run(example(stat, line=18))
    assert f["candidate"] == a["candidate"] and g["candidate"] == b["candidate"]
    assert 0 < f["raw_candidate_push"] < 1 and g["raw_candidate_push"] > 0
    assert a["raw_candidate_push"] == b["raw_candidate_push"] == 0
    assert run(original) == [a, b]


@pytest.mark.parametrize(
    "key,value",
    [
        ("selected_at", START),
        ("retrieved_at", "2026-12-17T04:39:59Z"),
        ("series_format", "bo3"),
        ("blip", True),
        ("market", "Map 2 Winner"),
        ("p_opp", 0.82),
        ("canonical_start", NOW),
        ("draws_possible", True),
        ("quote_age_s", 1771),
        ("availability", "stale"),
        ("source", "other"),
        ("fixture_id", None),
    ],
)
def test_market_held_only(key, value):
    r = example()
    gi = r["grader_inputs"]
    gi["odds_provenance"][key] = value
    r["_fh1"]["rec"]["gi_sha"] = fh.sha({k: v for k, v in gi.items() if k != "perf"})
    a, b = run(r)
    assert b["missing"] == "no_fresh_bo1_price"
    assert a["candidate"] > 0 and b["candidate"] is None


def test_no_mix_or_backdating(monkeypatch):
    r = example()
    for where, key, value in [
        ("grade", "scope", "12"),
        ("grade", "prop", "hs"),
        ("next_match", "hltv_match", 999),
        ("next_match", "bo", 3),
        ("grader_inputs", "bo", 3),
        ("grade", "line_type", "demon"),
    ]:
        changed = copy.deepcopy(r)
        changed[where][key] = value
        assert not run(changed)
    for section, key, value in [
        ("n0_check", "exact", False),
        ("read_at", "opp", START),
        ("published", "p_more", 0.4),
        ("published", "proj_version", "perf-cm2"),
        ("fh1", "lambda_perf", 19),
    ]:
        changed = copy.deepcopy(r)
        changed["_fh1"]["rec"][section][key] = value
        assert all(x["candidate"] is None for x in run(changed))
    bad = copy.deepcopy(r)
    bad["_fh1"]["bodies"].clear()
    assert all(x["candidate"] is None for x in run(bad))
    assert not m.predict(r, dict(state="HOLD"), "control", NOW, "hltv:123")
    assert not m.predict(r, dict(state="GRADE"), "control", "2026-12-14T19:00:00Z", "hltv:123")
    r["book"]["quote"]["under_available"] = False
    assert not run(r)
    monkeypatch.setenv("SCOUT_CS2_OPENING_TRIAL", "0")
    assert not run(example())


def test_first_map_receipt_and_resolution(tmp_path, monkeypatch):
    import veto_serve

    monkeypatch.setattr(veto_serve, "match_id_of", lambda _: "hltv:123")
    monkeypatch.setattr(op, "now", lambda: NOW)
    rows = []
    cs2_rounds.collect(rows, example(), dict(state="GRADE"), "control")
    assert len(rows) == 2
    loc = rows[0]["locator"]
    assert loc[-1] == "map1"
    written = op.write(tmp_path, rows, clock=lambda: op.ts(NOW), budget=1.0)
    assert written.get("forecast") == 2
    with closing(sqlite3.connect(tmp_path / "picks.db")) as db:
        db.execute("""CREATE TABLE picks(match_slug,book,market_id,player_id INTEGER,prop,line,scope,line_type,test,
         status,actual,result,settled_at,match_start,actual_maps)""")
        detail = dict(identity="hltv id", source="hltv", hltv_match=123, maps_used=[1], per_map=[[14, 6]])
        db.execute(
            "INSERT INTO picks VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                *loc[:6],
                "1",
                "standard",
                2,
                "settled",
                14,
                json.dumps(detail),
                "2026-12-17T07:50:00Z",
                START,
                '["Mirage"]',
            ),
        )
        assert cs2_rounds._resolve(db, loc)[2] == 14
        assert cs2_rounds._resolve(db, loc[:8]) is None
        assert cs2_rounds._resolve(db, loc[:8] + ["map2"]) is None
        for bad in (
            dict(identity="name match"),
            dict(maps_used=[1, 2]),
            dict(per_map=[[7, 1], [7, 5]]),
            dict(hltv_match=456),
        ):
            db.execute("UPDATE picks SET result=?", (json.dumps({**detail, **bad}),))
            assert cs2_rounds._resolve(db, loc) is None
        schedule = dict(
            source="HLTV schedule time of match 123",
            rule_verified=True,
            decision="grade",
            start_lo=START,
            start_hi=START,
        )
        db.execute("UPDATE picks SET result=?", (json.dumps(dict(schedule=schedule)),))
        assert cs2_rounds._resolve(db, loc)[2] == 14
        db.execute("UPDATE picks SET actual_maps=?", ('["Mirage","Cache"]',))
        assert cs2_rounds._resolve(db, loc) is None
