"""The automatic soccer ranking can exclude proven nonstarts without editing results."""
from copy import deepcopy
from types import SimpleNamespace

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


def _read_table(monkeypatch, sport):
    monkeypatch.setenv("AUTOBUILD_BANDS_KEEP", "1")
    monkeypatch.setattr(sq, "RESEARCH_SPORTS", (sport,))
    monkeypatch.setattr(workspace_api, "_lol_settled", lambda srv: [])
    monkeypatch.setattr(workspace_api, "_LAST_BANDS", {})
    monkeypatch.setattr(workspace_api, "_TABLE_READS", {})

    def read(doc):
        def response(srv, path, query):
            assert path == "/api/sports/expansion/record" and query == {"sport": sport}
            if doc is None:
                raise adapter.remote.Down(path + " 503")
            return deepcopy(doc), None

        monkeypatch.setattr(adapter.remote, "call", response)
        return workspace_api._slip_table_compute(SimpleNamespace(_p1_export=lambda: {}))
    return read


def _empty_record(sport):
    bands = [dict(name=name, wins=0, losses=0, pushes=0, printed=None) for _, _, name in sq.SPORT_BANDS]
    return dict(sport=sport, basis="unique_prop", forecasts=0, bands=bands)


@pytest.mark.parametrize("sport,kind", [
    ("soccer", "corrected"), ("soccer", "corrected_legacy"), ("tennis", "published"), ("soccer", "pushes"),
])
def test_confirmed_empty_record_prevents_a_later_503_from_restoring_old_bands(monkeypatch, sport, kind):
    read = _read_table(monkeypatch, sport)
    previous = dict(document(), sport=sport, forecasts=105)
    bands = read(previous)[1]["sport_bands"]
    assert bands[sport]
    failed = read(None)
    assert failed[0] == 200 and failed[1]["sport_bands"] == bands and failed[2] == workspace_api.BANDS_RETRY_S
    current = _empty_record(sport)
    if kind.startswith("corrected"):
        current = deepcopy(previous)
        current["ranking_bands"][-1].update(wins=0, losses=0, pushes=0, printed=None)
        current["ranking_scope"]["excluded_nonstarters"] = 105
        if kind == "corrected_legacy":
            current.pop("forecasts")
    elif kind == "pushes":
        current["bands"][0]["pushes"] = current["forecasts"] = 2
    workspace_api._LAST_BANDS["nba"] = bands[sport]
    table = read(current)[1]
    assert not table["sport_bands"] and "_confirmed_empty_bands" not in table
    assert workspace_api._LAST_BANDS == {"nba": bands[sport]}
    failed = read(None)
    assert failed[0] == 200 and not failed[1]["sport_bands"]
    assert workspace_api._TABLE_READS["failed"] == (sport,)
    assert read(previous)[1]["sport_bands"] == bands


@pytest.mark.parametrize("damage", [
    lambda d: d.update(bands=[]),                 # No database is not a verified withdrawal.
    lambda d: d.update(error="record_not_ready"),
    lambda d: d.update(sport="tennis"),
    lambda d: d.update(basis="quote"),
    lambda d: d.pop("forecasts"),
    lambda d: d.update(forecasts=1),
    lambda d: d.update(forecasts=False),
    lambda d: d["bands"].pop(),
    lambda d: d["bands"].reverse(),
    lambda d: d["bands"][0].pop("losses"),
    lambda d: d["bands"][0].update(wins=False),
    lambda d: d["bands"][0].update(pushes=-1),
    lambda d: d["bands"][0].pop("printed"),
    lambda d: d["bands"][0].update(printed=.51),
])
def test_unconfirmed_empty_record_cannot_retire_a_good_outage_fallback(monkeypatch, damage):
    read = _read_table(monkeypatch, "soccer")
    known = read(document())[1]["sport_bands"]
    assert known["soccer"]
    broken = _empty_record("soccer")
    damage(broken)
    read(broken)
    failed = read(None)
    assert failed[0] == 200 and failed[1]["sport_bands"] == known and failed[2] == workspace_api.BANDS_RETRY_S
