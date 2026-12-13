"""PG-07. Stored outcomes are evidence, never permission to turn on letters."""

from __future__ import annotations
from datetime import date
from types import SimpleNamespace
from contextlib import closing
import hashlib
import json
import pytest
from sports import api_model, component_evidence as read
from sports.model import shadow
from scripts import grading_components as study


def fixture(tmp_path, n=9):
    directory = tmp_path / "model"
    directory.mkdir()
    db = directory / "shadow.db"
    with closing(shadow.db(db)) as c:
        for i in range(n):
            sid = f"{i:024x}"
            fac = {
                "variant": "standard",
                "prior_n": 7,
                "ew_min": 19.0,
                "l10_min": 17,
                "pos_g": "C",
                "in_pop": True,
                "mu": {"pts": 16, "ast": 2, "reb": 3},
                "extra": "secret omitted",
            }
            at = "2026-12-12T12:00:00Z"
            version = "sm-2" if i == 3 else read.VERSION
            scores = {
                "shadow": sid,
                "settlement": "s" + str(i),
                "version": version,
                "league": "nba",
                "stat": "pra",
                "event": "game1",
                "line": 21,
                "side": "over",
                "p": 0.54,
                "push": 0.1,
                "status": "win",
                "result": 24,
                "settled_at": "2026-12-12T22:00:00Z",
                "superseded": 0,
            }
            fields = (
                sid,
                version,
                "fixed-art",
                "nba",
                "pra",
                "game1",
                "athlete" + str(i),
                "revision" + str(i),
                "prizepicks",
                21,
                at,
                "2026-12-12T19:00:00Z",
                21.7,
                0.54,
                0.36,
                0.1,
                "under,over",
                "over",
                0.54,
                "B",
                json.dumps(fac),
                0,
                "pmf",
                None,
            )
            c.execute("INSERT INTO shadow_forecasts VALUES (" + ",".join("?" * 24) + ")", fields)

            def add_score(**kwargs):
                values = {**scores, **kwargs}
                c.execute(
                    "INSERT INTO shadow_scorecard VALUES (" + ",".join("?" * 14) + ")", tuple(values.values())
                )

            if i == 1:
                continue
            if i == 2:
                add_score(line=21.5)
            elif i == 4:
                add_score(status="void", result=None)
            elif i == 5:
                add_score(status="push", result=21)
            elif i == 6:
                add_score(superseded=1, status="loss", result=18)
                add_score(settlement="revised")
            elif i == 7:
                add_score()
                add_score(settlement="unresolved-clash")
            else:
                add_score()
        c.commit()
        for sql, params in (
            (read.FIRST, (read.VERSION, "2026-12-12", "2026-12-13", 11)),
            (read.MORE, (read.VERSION, at, "2026-12-12T19:00:00Z", "prizepicks", "0" * 24, "2026-12-13", 11)),
        ):
            plan = c.execute("EXPLAIN QUERY PLAN " + sql, params).fetchall()
            assert "SEARCH shadow_forecasts USING INDEX shadow_model_progress" in str(
                plan
            ) and "TEMP B-TREE" not in str(plan)
    return db


DAY = date(2026, 12, 12)
QUERY = {"day": DAY.isoformat()}


def archive(root):
    items = []
    q = QUERY
    while True:
        page = read.page(root, q)
        assert page["after"] == q.get("after")
        items.append(json.loads(json.dumps(page)))
        if not page["next_after"]:
            break
        q = {**QUERY, "after": page["next_after"]}
        assert len(items) < 100
    return items


def test_route_bound_and_reader_never_mutates_file(tmp_path, monkeypatch):
    db = fixture(tmp_path)
    monkeypatch.setattr(api_model.config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(read, "LIMIT", 2)

    def digest():
        return hashlib.sha256(db.read_bytes()).hexdigest()

    before = digest()

    def req(q, role="admin"):
        return api_model.admin_model(SimpleNamespace(query=q, role=role, rest="nba8-evidence"))

    assert req(QUERY, "member")[0] == 403
    assert req(QUERY)[0] == 200
    for q in (
        {},
        {"day": "bad"},
        {"day": "2026-02-30"},
        {**QUERY, "after": "query"},
        {**QUERY, "after": "e" * 24},
        {**QUERY, "path": "canonical.db"},
        {**QUERY, "version": "sm-2"},
    ):
        assert req(q)[0] == 400
    data = archive(tmp_path)
    assert len(data) == 4 and "secret omitted" not in str(data)
    assert all(len(d["rows"]) == 2 and len(json.dumps(d)) < read.MAX_BYTES for d in data)
    rows = list(study.pages(data, DAY, DAY))
    assert before == digest()
    assert len(rows) == 8
    n, selected = study.select(rows)
    assert n["kept"] == 8
    assert [s["result"] for s in selected] == [
        "win",
        "pending",
        "settlement_mismatch",
        "void",
        "push",
        "win",
        "competing_settlements",
        "win",
    ]
    assert selected[0]["control_over"] == pytest.approx(0.6)
    assert selected[5]["settlement_id"] == "revised"
    assert selected[-2]["value"] is None
    for changed in [data[1:], data[:2], data + [data[-1]], [dict(data[0], model="new")] + data[1:]]:
        with pytest.raises(ValueError):
            list(study.pages(changed, DAY, DAY))


def test_missing_db_and_no_unbounded_fallback(tmp_path):
    req = SimpleNamespace(query=QUERY, role="admin")
    assert read.admin(req, tmp_path)[0] == 503
    assert not (tmp_path / "model").exists()
    fixture(tmp_path)
    with closing(shadow.db(tmp_path / "model" / "shadow.db")) as c:
        c.execute("DROP INDEX shadow_model_progress")
        c.commit()
    assert read.admin(req, tmp_path)[0] == 503


def test_horizon_and_exclusions_no_picking_wins(tmp_path):
    fixture(tmp_path)
    a = next(study.pages(archive(tmp_path), DAY, DAY))
    late = dict(a, forecast_at="2026-12-12T18:30:01Z", value=11, status="loss")
    now = dict(late, forecast_at="2026-12-12T18:30:00Z")
    assert study.select([a, late])[1][0]["result"] == "win"
    assert study.select([a, late, now])[1][0]["result"] == "loss"
    assert not study.select([a, dict(a, line=22)])[1]
    assert len(study.select([a, dict(a, line=22)], exact=True)[1]) == 2
    assert not study.select([a, dict(a, platform="underdog", event_start="2026-12-12T12:25:00Z")])[1]
    assert not study.select([a, dict(now, sides="over")])[1]
    assert not study.select([dict(a, prior_n=3)])[1]
    assert not study.select([dict(a, p_push=0.2)])[1]
    assert not study.select([dict(a, p_side=0.64)])[1]
    assert not study.select([dict(a, variant="goblin")])[1]
    assert (
        study.select([dict(a, variant="balanced", platform="underdog", status="loss")])[1][0]["result"]
        == "result_conflict"
    )
    assert study.select([dict(a, settled_at="2026-12-14T00:00:00Z")])[1][0]["result"] == "late"
    assert study.select([dict(a, settled_at="2026-12-12T18:00:00Z")])[1][0]["result"] == "settlement_clock"


def test_missing_factor_stops_scoring_even_when_earlier_rows_usable(tmp_path):
    db = fixture(tmp_path)
    with closing(shadow.db(db)) as c:
        c.execute("UPDATE shadow_forecasts SET factors_json='{}' WHERE shadow_id=?", ("0" * 24,))
        c.commit()
    data = archive(tmp_path)
    assert data[0]["malformed"] == 1
    with pytest.raises(ValueError):
        list(study.pages(data, DAY, DAY))
