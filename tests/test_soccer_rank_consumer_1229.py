"""The automatic soccer ranking can exclude proven nonstarts without editing results."""
from copy import deepcopy

import pytest

import slip_quality as sq
import workspace_api
import workspace_expansion as adapter
from tests.test_slip_expansion_1126 import env, exp, gen  # noqa: F401


def document():
    bands = [dict(name=name, wins=0, losses=0, pushes=0, printed=None)
             for _, _, name in sq.SPORT_BANDS]
    bands[-1].update(wins=66, losses=35, pushes=4, printed=.717)
    scoped = deepcopy(bands)
    scoped[-1].update(wins=61, losses=34, pushes=3, printed=.716)
    return dict(sport="soccer", basis="unique_prop", bands=bands, ranking_bands=scoped,
                ranking_scope=dict(version="soccer-starter-1229", basis="unique_prop",
                                   excluded_nonstarters=7, games_verified=4))


def feed(monkeypatch, doc):
    fallback = adapter.remote.call

    def call(srv, path, query=None, **kw):
        if path == "/api/sports/expansion/record" and query["sport"] == "soccer":
            return doc, None
        return fallback(srv, path, query, **kw)

    monkeypatch.setattr(adapter.remote, "call", call)


def test_generation_ranks_the_original_chance_using_only_qualified_decisions(exp, monkeypatch):
    doc = document()
    original = deepcopy(doc)
    feed(monkeypatch, doc)
    workspace_api.reset()
    status, slips = gen(exp, sports="soccer", slips=2)
    assert status == 200
    picked = [leg for slip in slips["slips"] for leg in slip["legs"] if leg["p"] >= .65]
    assert picked
    for leg in picked:
        prior = .5 + (leg["p"] - .5) * sq.RESEARCH_WEIGHT
        assert leg["rank_p"] == pytest.approx((61 + sq.PRIOR_K * prior) / (95 + sq.PRIOR_K), abs=1e-4)
        assert "ranking_scope" not in leg
    assert doc == original


@pytest.mark.parametrize("edit", [
    lambda d: d.pop("ranking_scope"),
    lambda d: d.update(sport="tennis"),
    lambda d: d["ranking_scope"].update(version="unrecognized"),
    lambda d: d["ranking_scope"].update(basis="quote"),
    lambda d: d["ranking_scope"].update(excluded_nonstarters=6),
    lambda d: d["ranking_scope"].update(games_verified=False),
    lambda d: d["ranking_bands"].pop(0),
    lambda d: d["ranking_bands"].reverse(),
    lambda d: d["ranking_bands"][-1].update(wins=67, losses=28),
    lambda d: d["ranking_bands"][-1].update(losses=-1),
    lambda d: d["ranking_bands"][-1].update(printed=float("nan")),
    lambda d: d["ranking_bands"][-1].update(printed=.51),
    lambda d: d.update(ranking_bands=None),
    lambda d: d.pop("ranking_bands"),
])
def test_unverified_secondary_counts_cannot_replace_the_published_record(monkeypatch, edit):
    doc = document()
    edit(doc)
    feed(monkeypatch, doc)
    b = adapter.record(None, "soccer")["groups"]["chance"]
    assert b[-1] == dict(name="65%+", wins=66, losses=35, printed=.717)


def test_empty_corrected_band_cannot_restore_voided_results(monkeypatch):
    doc = document()
    doc["ranking_bands"][-1].update(wins=0, losses=0, pushes=0, printed=None)
    doc["ranking_scope"].update(excluded_nonstarters=105)
    feed(monkeypatch, doc)
    assert sq.sport_bands_from_results(adapter.record(None, "soccer")) == []


def test_tennis_never_uses_the_soccer_exclusions(monkeypatch):
    doc = document()
    doc["sport"] = "tennis"
    monkeypatch.setattr(adapter.remote, "call", lambda *a, **kw: (doc, None))
    assert adapter.record(None, "tennis")["groups"]["chance"][-1]["wins"] == 66
