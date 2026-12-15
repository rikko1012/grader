from contextlib import closing
import json
import sqlite3

import pytest

from forecast_feedback import cs2_rounds, opportunity as op


LOCK = "2026-12-14T14:00:00Z"
DONE = "2026-12-14T16:34:10Z"
MATCH = "2401199"
FACT = dict(
    original=LOCK,
    original_from="prizepicks listing at the first forecast",
    start_lo=LOCK,
    start_hi=LOCK,
    source="HLTV schedule time of match " + MATCH,
    relisted=[],
    decision="unchanged",
    late_h=None,
    rule_verified=False,
)


@pytest.fixture
def db():
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("""CREATE TABLE picks(
            match_slug,book,market_id,player_id INTEGER,prop,line,scope,line_type,test,
            status,actual,result,settled_at,match_start,actual_maps)""")
        yield con


def insert(
    con,
    *,
    schedule=FACT,
    maps=("de_anubis", "de_ancient"),
    book="prizepicks",
    market="887",
    stat="kills",
    line=25.5,
    scope="12",
    extras=None,
    **changes,
):
    meta = ["hltv-" + MATCH, book, market, "507", stat, line]
    source = dict(
        scope=scope,
        line_type="standard",
        test=2,
        status="settled",
        actual=25,
        result=json.dumps(dict(schedule=schedule, **(extras or {}))),
        settled_at=DONE,
        match_start=LOCK,
        actual_maps=json.dumps(maps),
    )
    source.update(changes)
    con.execute("INSERT INTO picks VALUES(" + ",".join("?" * 15) + ")", [*meta, *source.values()])
    return [*meta, "hltv:" + MATCH, op.ts(LOCK)] + (["map1"] if scope == "1" else [])


@pytest.mark.parametrize(
    "changes,actual",
    [
        ({}, 25),
        (dict(scope="1", maps=["de_cache"], stat="hs", actual=0), 0),
        (dict(scope="12", stat="hs", actual=12, status="push", line=12), 12),
    ],
)
def test_same_time_box_scores_are_statistics_only(db, changes, actual):
    loc = insert(db, **changes)
    before = list(db.iterdump())
    result = cs2_rounds._resolve(db, loc)
    assert result == op.resolution("cs2", loc, actual, DONE)
    assert list(db.iterdump()) == before


@pytest.mark.parametrize(
    "patch",
    [
        {"original": "2026-12-14T13:00:00Z"},
        {"original": None},
        {"original_from": None},
        {"original_from": "fallback"},
        {"relisted": ["2026-12-14T14:01:00Z"]},
        {"relisted": None},
        {"late_h": 0.2},
        {"rule_verified": 0},
        {"rule_verified": None},
        {"decision": "grade"},
        {"decision": "pending"},
        {"source": "HLTV UTC date"},
        {"start_lo": DONE},
        {"start_hi": DONE},
    ],
)
def test_no_schedule_assumptions(db, patch):
    loc = insert(db, schedule={**FACT, **patch})
    assert cs2_rounds._resolve(db, loc) is None


@pytest.mark.parametrize(
    "options",
    [
        dict(book="underdog"),
        dict(status="open"),
        dict(status="void"),
        dict(status="push"),
        dict(actual=25.5),
        dict(line_type="demon"),
        dict(test=1),
        dict(actual=-1),
        dict(maps=["de_mirage"]),
        dict(maps=["de_nuke", "de_nuke"]),
        dict(maps=["de_nuke", "Nuke"]),
        dict(maps=["de_mirage", "TBD"]),
        dict(maps=["de_nuke", "de_default"]),
        dict(maps=["de_nuke", "  "]),
        dict(match_start=DONE),
        dict(settled_at="2026-12-14T13:40:00Z"),
        dict(extras={"rule_pending": {"rule": "forfeit_in_scope"}}),
        dict(extras={"unresolved": {"why": "no data"}}),
    ],
)
def test_no_uncertain_or_inconsistent_game_result(db, options):
    loc = insert(db, **options)
    assert cs2_rounds._resolve(db, loc) is None


def test_ambiguous_receipts_are_held(db):
    loc = insert(db)
    insert(db, actual=34)
    assert cs2_rounds._resolve(db, loc) is None


def test_underdog_verified_decision_still_works(db):
    loc = insert(
        db,
        book="underdog",
        schedule={
            **FACT,
            "rule_verified": True,
            "decision": "grade",
            "original_from": "underdog listing at the first forecast",
            "late_h": 0.0,
        },
    )
    assert cs2_rounds._resolve(db, loc) == op.resolution("cs2", loc, 25, DONE)


def test_raw_stat_audit_preserves_strict_report_and_capture(db):
    from scripts.cs2_peer_results import played_totals, settled

    insert(db)
    db.row_factory = sqlite3.Row
    base = dict(
        sport="cs2",
        period="maps12",
        stat="kills",
        platform="prizepicks",
        offer="pp:887",
        player="507",
        event="hltv:" + MATCH,
        line=25.5,
        revision="frozen",
        start=LOCK,
    )
    frozen = dict(forecasts=[base])
    before = op.digest(frozen)
    outcomes, excluded = played_totals(db, frozen)
    assert not excluded
    assert outcomes == [
        dict(
            {k: v for k, v in base.items() if k != "start"},
            actual=25,
            available=op.iso(op.ts(DONE)),
            status="played",
        )
    ]
    assert op.digest(frozen) == before
    assert not settled(frozen, list(db.execute("select * from picks")))[0]
    for changed in (
        dict(start=DONE),
        dict(line=27.5),
        dict(platform="underdog"),
        dict(player="508"),
        dict(event="hltv:00000"),
        dict(offer="pp:888"),
    ):
        a, b = played_totals(db, dict(forecasts=[dict(base, **changed)]))
        assert not a and sum(b.values()) == 1
    insert(db, actual=24)
    assert not played_totals(db, frozen)[0]
