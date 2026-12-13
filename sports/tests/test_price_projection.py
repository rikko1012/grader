"""The price refresh can salvage a point, never a grade or an executable pick."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from sports import expansion_forecasts as fc, expansion_learning as learn, expansion_research as research
from sports.expansion_history import atomic_json
from sports.expansion_offers import finish
from sports.tests.test_expansion_forecasts import NOW, fixture

LATER = "2026-11-17T23:02:00Z"


def quote(offer, **changes):
    out = dict(offer, **changes)
    out.pop("revision", None)
    return finish(out)


def _case(tmp_path, monkeypatch, sport="soccer", sides=("over",)):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SPORTS_FORECAST", "1")
    monkeypatch.delenv("SCOUT_PRICE_REFRESH_PROJECTION", raising=False)
    o, facts = fixture(sport)
    o = quote(
        o,
        platform="underdog",
        variant="balanced",
        observed_at=NOW,
        sides={s: {"multiplier": 0.92} for s in sides},
    )
    root = tmp_path / sport
    root.mkdir()
    source = dict(sport=sport, offers=[o])
    monkeypatch.setattr(fc.boards, "board", lambda req: (200, source))
    monkeypatch.setattr(research, "saved", lambda s: {"players": {research.key(o): facts}, "at": NOW})
    monkeypatch.setattr(learn, "settle_reviews", lambda *a, **k: {})
    monkeypatch.setattr(learn, "capture", lambda *a, **k: {})
    result = learn.cycle(sport, NOW)
    prior = fc.attach(sport, source)["forecasts"][fc.offer_key(o)]
    assert prior.get("grade") and prior.get("sample")
    new = quote(o, observed_at=LATER, sides={s: {"multiplier": 1.1} for s in sides})
    assert fc.offer_key(new) != fc.offer_key(o)
    data = {"sport": sport, "offers": [new], "research": {research.key(new): facts}}
    return SimpleNamespace(
        root=root, prior=prior, old=o, new=new, data=data, facts=facts, source=source, result=result
    )


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
@pytest.mark.parametrize("sides", [("over",), ("under",), ("over", "under")])
def test_real_publish_reprice_and_recovery(tmp_path, monkeypatch, sport, sides):
    case = _case(tmp_path, monkeypatch, sport, sides)
    assert case.result["upkeep"]["projection_index"]["indexed"] == 1
    from sports import price_projection as pp

    monkeypatch.setattr(pp, "now_utc", lambda: LATER)
    original = (case.root / "forecasts.json").read_bytes()
    attached = research.attach(sport, dict(sport=sport, offers=[case.new]))
    k = fc.offer_key(case.new)
    assert not attached["forecasts"]
    assert attached["model_points"] == {
        k: {
            **{
                a: case.prior[a]
                for a in (
                    "identity",
                    "projection",
                    "model_version",
                    "made_at",
                    "line",
                    "stat",
                    "scope",
                    "start",
                )
            },
            "offer_revision": case.new["revision"],
            "published_at": NOW,
        }
    }
    assert (case.root / "forecasts.json").read_bytes() == original
    case.source.update(offers=[case.new])
    fc.publish(sport, LATER)
    restored = research.attach(sport, case.source)
    assert restored["forecasts"][k]["projection"] == case.prior["projection"]
    assert restored["forecasts"][k]["id"] != case.prior["id"]
    assert not restored.get("model_points")


@pytest.mark.parametrize(
    "bad",
    [
        {"line": 3.5},
        {"start": "2026-11-18T18:01:00Z"},
        {"scope": "first_half"},
        {"sides": {"under": {"multiplier": 1.1}}},
        {"variant": "alternate"},
        {"event_id": "other"},
        {"player_id": "other"},
        {"stat": "goals"},
        {"role": "other"},
        {"offer_id": "other"},
        {"team": "other"},
        {"platform": "prizepicks"},
        {"observed_at": NOW},
        {"observed_at": "2026-11-17T23:02:01Z"},
        {"sides": {"over": {"multiplier": None}}},
        {"sides": {"over": {"multiplier": True}}},
        {"sides": {"over": {"multiplier": 0}}},
        {"sides": {"over": {"multiplier": 1.1, "promo": True}}},
        {"sides": {"over": {"multiplier": 1.1}, "under": {"multiplier": 1.0}}},
        "identity",
        "games",
        "event",
        "context",
        "badhash",
        "file",
        "age",
        "receipt",
        "clock",
        "sport",
        "expiry",
        "off",
        "exact",
    ],
)
def test_any_other_change_expires_the_pending_point(tmp_path, monkeypatch, bad):
    from sports import price_projection as pp

    c = _case(tmp_path, monkeypatch)
    data = fc.attach("soccer", deepcopy(c.data))
    assert pp.attach("soccer", data, LATER).get("model_points")
    now = LATER
    fact = data["research"][research.key(c.new)]
    if isinstance(bad, dict):
        o = quote(c.new, **bad)
        data.update(offers=[o], research={research.key(o): fact})
    elif bad == "identity":
        fact["identity"]["player_id"] = "wrong"
    elif bad == "context":
        fact["context"]["lineup"] = "changed"
    elif bad == "games":
        fact["games"][0]["value"] += 1
    elif bad == "event":
        fact["event"]["status"] = "postponed"
    elif bad == "clock":
        now = "2026-11-17T22:59:59Z"
    elif bad == "age":
        now = "2026-11-17T23:10:00Z"
        data["offers"][0]["observed_at"] = now
    elif bad == "expiry":
        now = "2026-11-17T23:07:00Z"
    elif bad == "badhash":
        data["offers"][0]["revision"] = "xxx"
    elif bad == "file":
        (c.root / pp.NAME).write_bytes(b"{")
    elif bad == "sport":
        data["sport"] = "tennis"
    elif bad == "receipt":
        atomic_json(
            c.root / "forecasts.json",
            {"sport": "soccer", "at": NOW, "forecasts": {fc.offer_key(c.old): dict(c.prior, id="wrong")}},
        )
    elif bad == "off":
        monkeypatch.setenv(pp.FLAG, "0")
    elif bad == "exact":
        data["forecasts"][fc.offer_key(c.new)] = {"id": "exact"}
    else:
        raise AssertionError(bad)
    assert pp.attach("soccer", data, now) is data
