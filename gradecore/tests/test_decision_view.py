from dataclasses import replace
import copy
import pytest

from gradecore.decision_view import compare, record_hash, surface, Facts
from gradecore.entry_price import Mass, Terms, price
from gradecore.recommendation import leg


def row(i=1):
    return dict(
        sport="cs2",
        event=dict(id=i, start_utc=200, lock_utc=180, status="scheduled"),
        player={"id": i, "team": "a"},
        market={"stat": "kills", "period": "maps12", "line_type": "standard"},
        offer=dict(
            platform="underdog",
            offer_id=f"u{i}",
            revision="r",
            seen_at=90,
            line=27.5,
            over=dict(offered=True, payout=1.0),
            under=dict(offered=True, payout=1.0),
        ),
        scout=dict(
            read_rev="f",
            forecast_at=95,
            model_version="m1",
            projection=29.6,
            units=0.5,
            units_model=1.0,
            grade="B",
            side="over",
            p_side=0.61,
            news_revision="n1",
        ),
        state={"kind": "ok"},
    )


def facts(r):
    return Facts(
        record_hash(r),
        "frozen",
        89,
        165,
        "artifact",
        "input",
        "cal",
        "policy",
        "rules",
        "validated",
        "decided",
        Mass(0.61, 0.39, 0.0, 0.0),
        2.0,
        news_revision="n1",
    )


def pair():
    ds = [compare(row(i), 110, facts=facts(row(i))) for i in [1, 2]]
    ll = [leg(d.identity, d.forecast) for d in ds]
    p = price(
        ll,
        Terms(
            "receipt",
            "ver",
            "underdog",
            "standard",
            tuple(item.key for item in ll),
            "rules",
            100,
            140,
            100,
            (("WW", 350), ("WL", 0), ("LW", 0), ("LL", 0)),
            True,
            True,
            "independent",
        ),
        110,
    )
    assert p.status == "verified"
    return p


def test_exact_receipt_and_most_restrictive_amount():
    d = compare(row(), 110, facts=facts(row()), price=pair())
    assert d.eligible and d.final == 0.5
    assert surface(d, "board")["decision_id"] == surface(d, "manual")["decision_id"]
    saved = d.summary()
    for now in (140, 179, 181):
        changed = compare(row(), now, facts=facts(row()), price=pair(), parent=d.decision_id)
        assert changed.parent_decision_id == d.decision_id and not changed.eligible
        assert d.summary() == saved
    assert not compare(row(), 110, facts=facts(row())).eligible


@pytest.mark.parametrize(
    "path,value",
    [
        ("scout.units_model", 0),
        ("scout.units", 0),
        ("scout.chance_withheld", True),
        ("scout.p_side", 0.7),
        ("scout.letter_held", True),
        ("scout.news_revision", "n2"),
        ("scout.read_rev", "f2"),
        ("state.kind", "held"),
        ("scout.hold", {"short": "Role"}),
        ("offer.revision", "r2"),
        ("offer.line", 28.5),
        ("offer.over", {"offered": False}),
        ("offer.over", {"offered": True, "payout": None}),
        ("market.period", "map1"),
        ("scout.model_version", "new"),
        ("event.status", "live"),
        ("player.team", "other"),
    ],
)
def test_changes_and_no_reactivation(path, value):
    r = row()
    a, b = path.split(".")
    r[a][b] = value
    original = copy.deepcopy(r)
    d = compare(r, 110, facts=facts(row()), price=pair())
    assert "evidence_changed" in d.reasons
    assert not d.eligible
    assert r == original
    for name in ("board", "card", "manual", "generated", "alert", "other_book", "ladder", "slip", "potd"):
        out = surface(d, name)
        assert not out["eligible"] and out["units_final"] == 0
        assert out["shown"] in (0, None)
    assert surface(d, "manual")["research"] == d.available


def test_stale_unverified_and_zero_not_forgotten():
    r = row()
    r["scout"]["units_model"] = 0
    f = replace(facts(r), validation="failed", expires=105)
    d = compare(r, 111, facts=f)
    assert {"stale_or_locked", "release_failed", "no_payout_snapshot", "no_model_stake"} <= set(d.reasons)
    assert surface(d, "board")["entry_ev"] is None and d.final == 0
    assert compare(row(), 110).final == 0
    assert (
        compare(
            row(), 110, facts=replace(facts(row()), probability=Mass(0.51, 0.49, 0, 0)), price=pair()
        ).final
        == 0
    )
    with pytest.raises(ValueError):
        surface(d, "new")
