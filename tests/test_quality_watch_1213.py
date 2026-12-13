"""PG-06 daily settlement evidence, including holds and paired coverage."""

import json
import math
import sqlite3

import pytest
from forecast_feedback import quality_sources as qs
from forecast_feedback import quality as q

T = 1797116400.0
DAY = 86400


def row(**k):
    return dict(
        dict(
            sport="nba",
            provider="prizepicks",
            version="sm1:123",
            market="points",
            scope="full",
            variant="standard",
            event="g",
            at=T - DAY,
            record="shown",
            p=0.6,
            side="under",
            grade="B",
            gate="zero",
            result="win",
            line=23,
            actual=21,
            base=20,
        ),
        **k,
    )


def make(tmp_path, rows, **kw):
    return q.write(tmp_path, "nba", lambda: iter(rows), now=T, **kw)


def group(d):
    assert len(d["groups"]) == 1
    return d["groups"][0]


def test_units_and_denominators(tmp_path):
    assert (
        make(
            tmp_path,
            [
                row(),
                row(result="loss", actual=26),
                row(result="push", actual=23),
                row(result="void", actual=None),
                row(result="pending", actual=None),
            ],
        )["state"]
        == "ready"
    )
    d = q.read(tmp_path, "nba", now=T)
    assert d["status_counts"] == {"win": 1, "loss": 1, "push": 1, "void": 1, "pending": 1}
    s = group(d)["recent"]
    assert s["n"] == 2 and s["events"] == 1 and s["chance"] == 0.6 and s["hit"] == 0.5
    assert (
        s["gap"] == 0.1
        and s["brier"] == 0.26
        and s["log_loss"] == pytest.approx(-math.log(0.24) / 2, abs=1e-6)
    )
    assert s["zero_would_win"] == s["zero_would_lose"] == 1 and s["mae"] == 3.5 and s["line_mae"] == 2.5
    assert d["roi"] is None and d["release_allowed"] is False


def test_same_version_pairs_and_drift(tmp_path):
    make(
        tmp_path,
        [
            row(at=T - 10 * DAY, p=0.8),
            row(p=0.7, rivals={"fit1": 0.9, "early": None}),
            row(p=0.7, actual=30, result="loss"),
            row(at=T - 31 * DAY),
            row(at=T + 1),
        ],
    )
    d = q.read(tmp_path, "nba", now=T)
    g = group(d)
    assert d["seen"] == 5 and d["outside"] == 2 and g["prior"]["n"] == 1 and g["recent"]["n"] == 2
    assert g["recent"]["pairs"]["fit1"]["n"] == 1
    assert g["recent"]["pairs"]["fit1"]["brier_change"] == pytest.approx(-0.08)
    assert "early" not in g["recent"]["pairs"]
    assert g["log_loss_change"] > 0
    assert g["recent"]["bands"]["70"]["hit"] == 0.5


def test_separate_routes_and_invalid_data(tmp_path):
    make(
        tmp_path,
        [
            row(),
            row(version="sm1:124"),
            row(scope="half"),
            row(variant="alt"),
            row(record="raw"),
            row(p=float("nan")),
            row(p=True),
            row(result="push", actual=0),
            row(result="win", actual=28),
            row(at="yesterday"),
            row(market=""),
        ],
    )
    d = q.read(tmp_path, "nba", now=T)
    assert len(d["groups"]) == 5 and d["rejected"] == 6
    assert "player" not in json.dumps(d)
    assert sum(g["recent"]["n"] for g in d["groups"]) == 5


def test_no_retention_of_stale_as_current_or_overwrite_on_failure(tmp_path, monkeypatch):
    assert q.read(tmp_path, "nba", now=T)["state"] == "missing"
    make(tmp_path, [row()])

    def trap():
        raise AssertionError("ran")

    assert q.write(tmp_path, "nba", trap, now=T + 1)["state"] == "current"
    assert q.write(tmp_path, "nba", trap, now=T + 2 * DAY)["state"] == "error"
    assert q.read(tmp_path, "nba", now=T + 2 * DAY)["state"] == "stale"
    assert q.write(tmp_path, "nba", lambda: iter([row()]), now=T + 2 * DAY, budget=0)["state"] == "deferred"
    assert q.read(tmp_path, "nba", now=T + 2 * DAY)["as_of"] == T
    monkeypatch.setenv("SCOUT_QUALITY_1213", "0")
    assert q.write(tmp_path, "nba", trap, now=T + 3 * DAY)["state"] == "off"
    assert q.read(tmp_path, "nba", now=T + 3 * DAY)["state"] == "off"
    assert q.read(tmp_path, "../nba")["state"] == "invalid"


def test_feedback_revisions_and_no_empty_calibrator(tmp_path):
    from forecast_feedback import settled_feedback as fb

    db = fb._open(tmp_path / "residual-v1.db")
    labels = [
        "residual-v1",
        "soccer",
        "prizepicks",
        "passes",
        "game",
        "sf1",
        "sf1",
        "count",
        "sf1",
        "eng.1",
        "regular",
    ]
    with db:
        db.execute("INSERT INTO groups_v1 values(?,?)", (b"c", json.dumps(labels)))
        for i, (actual, known) in enumerate(((24, T - 10), (24, T + 5), (None, None), (27, T - 1))):
            db.execute(
                "INSERT INTO trials VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    str(i),
                    b"c",
                    b"team",
                    b"s",
                    T - 2 * DAY,
                    T - DAY,
                    "over",
                    "B",
                    25,
                    30,
                    0.71,
                    27,
                    0.6,
                    i,
                    actual,
                    known,
                    None if actual is None else int(actual > 25),
                ),
            )
    db.close()
    path = tmp_path / "residual-v1.db"
    before = path.read_bytes()
    assert q.feedback(tmp_path, "soccer", now=T)["state"] == "ready"
    d = q.read(tmp_path, "soccer", now=T)
    assert d["status_counts"] == {"win": 1, "loss": 1, "pending": 2}
    g = group(d)
    assert g["recent"]["pairs"]["settled-residual"]["n"] == 1
    assert g["recent"]["pairs"]["settled-residual"]["mae_change"] == -3
    assert path.read_bytes() == before
    with pytest.raises(sqlite3.OperationalError):
        q._reader(path).execute("DELETE FROM trials")


def test_cs2_frozen_challenger_uses_only_saved_baseline():
    with sqlite3.connect(":memory:") as con:
        con.execute("create table forecast_copy(forecast_id,side,grade,line_type,units)")
        con.execute("insert into forecast_copy values(42,'Less','B','standard',0)")
        r = dict(
            start=T - DAY,
            logged=T - DAY - 3600,
            forecast_id=42,
            book="prizepicks",
            match=29,
            prop="kills",
            scope="12",
            version="cm2",
            p=0.42,
            line=25.5,
            actual=20,
            lam=23,
            challengers={
                k: dict(p=0.45, p_base=0.42 if k != "bad" else 0.35, lam=24) for k in ("bad", "late", "ok")
            },
        )
        doc = {
            "rows": [r, dict(r, logged=T - DAY - 60)],
            "challengers": [
                dict(id=k, frozen_at=T - 2 * DAY if k != "late" else T - DAY) for k in ("bad", "late", "ok")
            ],
        }
        a, b = list(qs.cs2(con, doc, T))
        assert a["p"] == pytest.approx(0.58) and a["result"] == "win" and a["gate"] == "zero"
        assert a["rivals"] == {"ok": (0.55, 24)} and b is None


def sm():
    r = dict(
        league="nfl",
        platform="prizepicks",
        stat="rush_yds",
        event="g",
        line=24,
        mean=12,
        value=30,
        start_utc=T - 500,
        rid="r",
        fid="f",
        forecast_at=T - 3000,
        sha="art",
        outcome="over",
        chosen="under",
        po=0.04,
        pu=0.86,
        offer_scope="game",
    )
    s = dict(
        league="nfl",
        platform="prizepicks",
        stat="rush_yds",
        line=24,
        record_id="r",
        forecast_id="f",
        shown_at=T - 2000,
        source="board",
        side="under",
        grade="A",
        offered=[True, True],
        chance=0.72,
        p_push=0.1,
        basis="incl_push",
    )
    return r, s


def test_sm_snapshot_side_printed_chance_and_holds():
    r, s = sm()
    x = qs._sm(r, s)
    assert x["result"] == "loss" and x["p"] == pytest.approx(0.8)
    assert qs._sm(r, dict(s, basis="excl_push"))["p"] == 0.72
    held = qs._sm(r, dict(s, side=None, grade=None, reason="hold:role"))
    assert (
        held["record"] == "held-model-only"
        and held["gate"] == "hold"
        and held["p"] == pytest.approx(0.86 / 0.90)
    )


def test_sm_reject_cross_book_wrong_line_late_offer_unoffered_and_join_fallback():
    r, s = sm()
    for wrong in (
        dict(platform="underdog"),
        dict(record_id="other"),
        dict(line=25),
        dict(offered=[True, False]),
        dict(shown_at=T),
        dict(chance=None),
    ):
        with pytest.raises(ValueError):
            qs._sm(r, dict(s, **wrong))
    assert list(qs.football_basketball([r], {}, T)) == [None]
    assert list(qs.football_basketball([dict(r, offer_scope=None)], {"f": s}, T)) == [None]


def test_league_skips_one_sided_and_separates_grade_from_probability(tmp_path):
    r = dict(
        series_start=T - DAY,
        forecast_at=T - 2 * DAY,
        stat="kills",
        scope="12",
        actual=8,
        over_hit=1,
        st="graded",
        sid="s",
        odds_type="standard",
        platform="prizepicks",
        line=7,
        model_version="v",
        fit_sha="fit",
        units=0,
    )
    sh = dict(p_over=0.6, p_under=0.2, side="over", grade_label="B", side_offered=1)

    def rows():
        return qs.league([r, dict(r, one=1)], lambda x: dict(sh, one_sided=x.get("one")))

    assert q.write(tmp_path, "lol", rows, now=T)["state"] == "ready"
    d = q.read(tmp_path, "lol", now=T)
    g = group(d)
    assert g["recent"]["n"] == 1 and g["recent"]["chance"] == 0.75 and g["grade"] == "B"
    assert d["exclusions"]["one_side"] == 1
