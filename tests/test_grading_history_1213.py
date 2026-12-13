import pytest
import json
from scripts.grading_history import _pages, SCHEMA, select, evaluate, parse
from gradecore.market_input import instant

AT = instant("2026-12-12T13:00:00Z")


def row(index=0):
    at = AT + index * 86400
    offer = dict(
        league="nba",
        stat="points",
        line=20.5,
        scope="full_game",
        event_id=str(index),
        player_id="p",
        platform="prizepicks",
        variant="standard",
        availability="open",
        promotional=False,
        known_at=at - 2,
        observed_at=at - 5,
        rule_version="pp2",
        sides=[dict(side=side, offered=True) for side in ("over", "under")],
    )
    sources = [
        dict(
            source=name,
            quote=dict(
                offer,
                platform=name,
                variant="main",
                sides=[
                    dict(side=side, price_format="decimal", price=price, offered=True)
                    for side, price in (("over", 1.88), ("under", 2.0))
                ],
            ),
        )
        for name in ("fanduel", "betrivers")
    ]
    return dict(
        **{k: offer[k] for k in ("league", "stat", "line", "scope", "event_id", "player_id", "platform")},
        seq=10 + index,
        forecast_id=f"forecast-{index}",
        settlement_id=f"settled-{index}",
        superseded=0,
        model_version="sm-1",
        artifact_version="sm-1:v1",
        reason_codes=["statistical_only"],
        sides_available=["over", "under"],
        p_over=0.57,
        p_under=0.43,
        p_push=0,
        offer=offer,
        forecast_at=at,
        start=at + 7200,
        revision=f"rev-{index}",
        value=21 if index % 3 else 17,
        outcome="over" if index % 3 else "under",
        settled_at=at + 10800,
        market=dict(sources=sources),
        display_evidence=dict(shown_at=at + 10, p_over=0.53, p_under=0.47, p_push=0, cal_version="M"),
    )


def test_regular_multiple_lines_and_exact_views():
    a = row()
    b = dict(a, offer=dict(a["offer"], line=22.5), line=22.5, forecast_id="other")
    assert not select([a, b])[0]
    assert len(select([a, b], True)[0]) == 2
    assert select([a, dict(b, forecast_at=AT + 5)])[1]["selected"] == 1


def test_same_replay_no_current_regrade_or_market_twice():
    rows = [row(i) for i in range(63)]
    rows[61]["artifact_version"] = "sm-1:v2"
    rows[62]["reason_codes"] = []
    counts, forecasts = evaluate(rows)
    z = {x["key"]: x for x in forecasts}
    assert counts["selected"] == 63
    results = z["forecast-60"]
    assert results["display_evidence"] == 0.53 and results["control"] == 0.57
    for name in ["hybrid", "market", "market_residual", "statistical", "calibrated"]:
        assert results["models"][name]["p"] is not None
    assert z["forecast-61"]["models"]["hybrid"]["why"] == "warmup"
    assert z["forecast-62"]["models"]["hybrid"]["why"] == "no_independent"
    assert results["entry_roi"] is None


def test_clock_side_identity_outcomes():
    a = row()
    for x in [
        dict(start=None),
        dict(sides_available=["over"]),
        dict(p_under=0.91),
        dict(line=30.5),
        dict(artifact_version="unknown"),
        dict(superseded=1),
        dict(forecast_at=AT + 5401),
    ]:
        with pytest.raises(ValueError):
            parse(dict(a, **x))
    t, p = evaluate([dict(a, outcome="over"), dict(row(1), status="void"), dict(row(2), settled_at=AT)])
    assert len(list(p)) == 3
    assert t["result_disputed"] == t["result_void"] == t["result_invalid_known"] == 1


def test_keep_page_continuity():
    a, b = row(1), row()
    page = dict(schema=SCHEMA, league="nba", band="all", rows=[a], next_before=11)
    nxt = dict(page, before=11, rows=[b], next_before=None)
    assert list(_pages(map(json.dumps, (page, nxt)))) == [a, b]
    for kw in (dict(band="high"), dict(league="nfl"), dict(before=10), dict(rows=[a])):
        with pytest.raises(ValueError):
            list(_pages(map(json.dumps, (page, dict(nxt, **kw)))))
