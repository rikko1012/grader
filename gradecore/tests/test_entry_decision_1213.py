"""PG-02,03 exact arithmetic and containment, no platform claims from synthetic fixtures."""

from dataclasses import replace
from itertools import product

import pytest

from gradecore.entry_price import Mass, Terms, base_reference, price, reconcile
from gradecore.recommendation import Identity, Forecast, allocate, decide, leg, potd_order

NOW = 105


def offer(i=0, book="prizepicks"):
    return Identity(
        "cs2",
        f"e{i}",
        f"p{i}",
        "kills",
        "12",
        book,
        "standard",
        f"o{i}",
        "rev-1",
        24.5,
        ("over", "under"),
        100,
        125,
        160,
        "rule-1",
        1,
        "team",
    )


def forecast(i=0, p=0.56):
    return Forecast(
        "v1",
        "cm-2",
        f"features-{i}",
        "fit-1",
        "cal-1",
        "g-1",
        80,
        90,
        25.3,
        "over",
        "B-",
        "decided",
        0.5,
        Mass(p, 1 - p, 0, 0),
        release="validated",
    )


def entry(n=2, book="prizepicks", first=None, returns=None):
    pairs = [(offer(i, book), forecast(i)) for i in range(n)]
    if first:
        pairs[0] = first
    legs = tuple(leg(a, b) for a, b in pairs)
    if returns is None:
        returns = tuple(
            ("".join(out), (350 if book == "underdog" else 300) if all(c == "W" for c in out) else 0)
            for out in product("WL", repeat=n)
        )
    terms = Terms(
        "entry-1",
        "receipt-1",
        book,
        "power" if book == "prizepicks" else "standard",
        tuple(x.key for x in legs),
        "rule-1",
        102,
        120,
        100,
        returns,
        True,
        True,
        "independent",
    )
    return legs, terms


def decision(a=None, b=None, *, cap=2, cents=400):
    a = a or offer()
    b = b or forecast()
    legs, t = entry(first=(a, b))
    t = replace(t, returns=tuple((k, cents if k == "WW" else v) for k, v in t.returns))
    return decide(a, b, now=NOW, allocation=cap, price=price(legs, t, NOW))


def test_mass_basis():
    m = Mass(0.48, 0.32, 0.1, 0.1)
    assert m.decided("over") == pytest.approx(0.6)
    assert m.decided("under") == pytest.approx(0.4)
    assert Mass.given_play(0.48 / 0.9, 0.32 / 0.9, 0.1 / 0.9, 0.1).decided("over") == pytest.approx(0.6)
    assert Mass(0, 0, 0.4, 0.6).decided("over") is None
    with pytest.raises(ValueError):
        Mass.given_play(0.4, 0.6, 0, None)
    for v in [float("nan"), float("inf"), -0.1, 1.1, True, None, 0.1]:
        with pytest.raises(ValueError):
            Mass(v, 0.5, 0, 0)


@pytest.mark.parametrize("book,ev", [("prizepicks", -0.0592), ("underdog", 0.0976)])
def test_distinct_actual_prices(book, ev):
    legs, t = entry(book=book)
    q = price(legs, t, NOW)
    assert q.status == "verified" and q.expected_return == pytest.approx(ev)
    assert q.reference_break_even == pytest.approx((3 if book == "prizepicks" else 3.5) ** -0.5)
    assert q.valid(legs[0].key, 119) and not q.valid(legs[0].key, 120)
    assert reconcile(q, t, "WL", 100, 0) == -1
    assert reconcile(q, t, "WW", 100, 400) is None
    assert reconcile(q, replace(t, returns=(("WW", 400),)), "WW", 100, 400) is None
    assert reconcile(q, t, "WW", 500, 300) is None
    assert reconcile(q, t, "WW", 100, 300 if book == "prizepicks" else 350) == (
        2 if book == "prizepicks" else 2.5
    )


def test_flex_and_reversion():
    f = replace(forecast(), mass=Mass(0.5, 0.3, 0.1, 0.1))
    legs, t = entry(3, first=(offer(), f))
    combos = list(product("WLPV", "WL", "WL"))
    t = replace(
        t,
        kind="flex",
        returns=tuple(
            (
                "".join(c),
                100 if c[0] in "PV" else 225 if not c.count("L") else 125 if c.count("L") == 1 else 0,
            )
            for c in combos
        ),
    )
    q = price(legs, t, NOW)
    assert q.expected_return == pytest.approx(
        0.2 + 0.5 * 0.56**2 * 2.25 + (0.5 * 2 * 0.44 * 0.56 + 0.3 * 0.56**2) * 1.25 - 1
    )
    assert reconcile(q, t, "PLW", 100, 100) == 0
    assert price(legs, replace(t, returns=t.returns[:-1]), NOW).reasons == ("incomplete_return_matrix",)
    assert price(legs, replace(t, settlement_verified=False), NOW).expected_return is None


@pytest.mark.parametrize(
    "updates,reason",
    [
        ({"verified": False}, "terms_unverified"),
        ({"settlement_verified": None}, "settlement_unknown"),
        ({"expires": NOW}, "expired_or_future"),
        ({"observed": NOW + 1}, "expired_or_future"),
        ({"cost": 1.1}, "cost_unknown"),
        ({"cost": 0}, "cost_unknown"),
        ({"keys": ()}, "selection_changed"),
        ({"returns": (("WL", 100), ("WL", 150))}, "invalid_returns"),
        ({"returns": (("WV", -2),)}, "invalid_returns"),
        ({"returns": ()}, "incomplete_return_matrix"),
        ({"dependence": ""}, "dependence_unknown"),
        ({"rules_hash": ""}, "settlement_unknown"),
    ],
)
def test_refusal(updates, reason):
    legs, t = entry()
    q = price(legs, replace(t, **updates), NOW)
    assert q.expected_return is None and reason in q.reasons


def test_shared_risk_requires_verified_joint():
    legs, t = entry(first=(replace(offer(), event="e1"), forecast()))
    assert price(legs, t, NOW).reasons == ("same_event",)
    t = replace(
        t,
        dependence="joint",
        joint_version="joint-1",
        joint=(("WW", 0.4), ("WL", 0.16), ("LW", 0.16), ("LL", 0.28)),
    )
    assert price(legs, t, NOW).expected_return == pytest.approx(0.2)
    assert price(legs, replace(t, joint=(("WW", 1.0),)), NOW).reasons == ("joint_marginals",)
    legs, t = entry(first=(replace(offer(), player="p1"), forecast()))
    assert "duplicate_selection" in price(legs, t, NOW).reasons


def test_missing_modifier_special_and_rule_change():
    a = replace(offer(book="underdog"), modifier=None)
    legs, t = entry(book="underdog", first=(a, forecast()))
    assert "modifier_missing" in price(legs, t, NOW).reasons
    assert base_reference("prizepicks", "power", 2, standard=False, unmodified=True) is None
    legs, t = entry()
    q = price(legs, t, NOW)
    for a, b in [
        (replace(offer(), variant="demon"), forecast()),
        (replace(offer(), line=26.5), forecast()),
        (replace(offer(), revision="new"), forecast()),
        (offer(), replace(forecast(), news_revision="injury")),
        (offer(), replace(forecast(), artifact="fit2")),
    ]:
        assert price((leg(a, b), legs[1]), t, NOW).expected_return is None
        d = decide(a, b, now=NOW, allocation=1, price=q)
        assert d.final == 0 and d.status == "unknown"
    legs, t = entry(first=(replace(offer(), variant="demon"), forecast()))
    assert price(legs, t, NOW).reference_break_even is None


def test_model_stake_binding_and_revision():
    d = decision()
    assert d.final == 0.5 and d.eligible and d.status == "positive"
    assert decision(cap=0.25).final == 0.25
    for cap in (None, 0, False, -1, float("inf")):
        assert not decision(cap=cap).eligible
    for kw in (
        dict(release="failed"),
        dict(release="version_mismatch"),
        dict(blockers=("stand_in",)),
        dict(grade="Lean"),
        dict(display_grade="Lean"),
        dict(units=0),
        dict(units=None),
        dict(units=float("nan")),
        dict(as_of=91),
        dict(mass=None),
        dict(artifact=""),
    ):
        held = decision(b=replace(forecast(), **kw))
        assert held.final == 0 and not held.eligible and held.reasons
    other = decision(a=replace(offer(), offered=("under",)))
    assert other.displayed is None and other.final == 0 and other.forecast.side == "over"
    assert decision(cents=300).status == "nonpositive"
    assert decision(cents=405).decision_id != d.decision_id
    prior = d.summary()
    expired = decide(offer(), forecast(), now=120, allocation=2, price=d.price, parent=d.decision_id)
    assert expired.parent_decision_id == d.decision_id != expired.decision_id
    assert expired.summary()["entry_ev"] is None and not expired.eligible and d.summary() == prior
    assert d.decision_id == decide(offer(), forecast(), now=106, allocation=2, price=d.price).decision_id


def test_caps_and_potd():
    ds = [decision(a=replace(offer(i), event="shared"), b=forecast(i)) for i in range(2, 9)]
    # Companion leg always event e1, outside the cohort being budgeted here.
    allocated = list(allocate([(d, ["team", "match"]) for d in ds], {"team": 3, "match": 4}, NOW))
    assert [x for _, x in allocated] == [0.5] * 6 + [0.0]
    assert [n for _, n in allocate([(ds[0], ["team"])] * 2, {"team": 1}, NOW)] == [0.5, 0.0]
    assert [n for _, n in allocate([(ds[0], [])], {}, NOW)] == [0.0]
    better = decision(b=forecast(p=0.55), cents=500)
    assert potd_order([ds[0], better, decision(cap=0)], NOW) == [better, ds[0]]
    assert potd_order(ds, 120) == []


@pytest.mark.parametrize("offered", [None, "over", ("over", ["over"])])
def test_invalid_availability_always_abstains(offered):
    decision = decide(replace(offer(), offered=offered), forecast(), now=NOW, allocation=1)
    assert "unavailable" in decision.reasons


@pytest.mark.parametrize("unknown", ["unknown", "Missing", " N/A ", "unverified"])
def test_placeholder_evidence(unknown):
    decision = decide(
        replace(offer(), rules_hash=unknown), replace(forecast(), artifact=unknown), now=NOW, allocation=1
    )
    assert {"version_unverified", "rules_unknown"} <= set(decision.reasons)
