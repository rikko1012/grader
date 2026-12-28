"""Offline tests using the same stores, clocks and offer joins as the candidate workers."""
from contextlib import closing

import pytest

import pregame_news
from scripts import grading_soccer
from sports import opportunity_expansion
from sports.model import dispersion, espn_features, ro1, soccer_bridge, tennis_bridge
from sports.projection_candidates import opportunity_soccer, opportunity_tennis
from sports.tests import test_opportunity_expansion_1214 as expansion, test_ro1 as roles
from sports.tests import test_soccer_minutes_1213 as pg05c


def test_dated_nfl_absences_use_distinct_latest_teammates():
    out = dict(player_id="two", team="KC", status="out", observed_at=expansion.KNOWN)
    def features(*reports):
        return espn_features.extract_nfl_features(
            "one", "KC", injuries=list(reports), forecast_at=expansion.NOW, start_at=expansion.START)
    assert features(out, out, dict(out, status="active", observed_at=expansion.NOW))["teammate_absence_confirmed"] == 0
    assert features(out, dict(out, status="doubtful"))["teammate_absence_confirmed"] == 0
    assert features(out, out, dict(out, player_id="one"), dict(out, player_id=""),
                    dict(out, player_id="three", status="doubtful"),
                    dict(out, player_id="four", observed_at=expansion.LATER),
                    dict(out, player_id="five", observed_at=None),
                    dict(out, player_id="six", team="LV"),
                    dict(out, player_id="seven", known_at=expansion.LATER))["teammate_absence_confirmed"] == 1


def test_nfl_actual_shadow_snapshot(tmp_path, monkeypatch):
    event = "nfl:espn:77"
    pid, mate = "nfl:player:espn:9", "nfl:player:espn:8"
    with closing(pregame_news.connect(tmp_path / "news.db")) as pg:
        pregame_news.observe(pg, "sports", "nfl", "depth", "team:nfl:KC",
                             {(pid, ""): dict(team="KC", pos="wr1", depth=1, role="WR1 backup #1"),
                              (mate, ""): dict(team="KC", pos="wr1", depth=0, role="WR1")},
                             observed_at=expansion.KNOWN, full=True)
        pregame_news.observe(pg, "sports", "nfl", "lineup", "event:nfl:77",
                             {(pid, "77"): dict(team="KC", starter=True, active=True),
                              (mate, "77"): dict(team="KC", active=False)},
                             observed_at=expansion.NOW, full=True)
    with closing(roles._nfl_hist(tmp_path / "hist.db")) as db, closing(ro1.news_con(tmp_path / "news.db")) as con:
        news, box = ro1.News(con, "nfl"), roles._box(db, "nfl")
        def read(at):
            return ro1.snapshot("nfl", news, box, pid, "G1", event, expansion.START, at, "KC")[3]
        monkeypatch.setenv("SPORTS_ESPN_FEATURES", "0")
        original = read(expansion.NOW)
        assert "astra_espn" not in original
        monkeypatch.setenv("SPORTS_ESPN_FEATURES", "1")
        assert read(expansion.KNOWN)["astra_espn"]["starter_today"] is None
        assert read(expansion.KNOWN)["astra_espn"]["teammate_absence_confirmed"] == 0
        current = read(expansion.NOW)
        assert current.pop("astra_espn") == dict(starter_today=True, teammate_absence_confirmed=1,
                                                 depth_role="WR1 backup #1", snap_share_source="espn_depth")
        assert current == original


@pytest.mark.parametrize("alias,canonical", [("total_games", "games_played"), ("break_points_won", "breakpoints_won")])
def test_tennis_aliases(alias, canonical):
    counts = dict(service_points=100, service_points_won=64)
    direct = tennis_bridge.project_offer(counts, counts, canonical, 5.5, draws=100)
    assert direct["projected"] and direct["projection"] > 0
    assert direct == tennis_bridge.project_offer(counts, counts, alias, 5.5, draws=100)


@pytest.mark.parametrize("stat", ["aces", "double_faults"])
def test_explicit_zero_is_different_from_missing(stat):
    counts = dict(service_points=100, service_points_won=64)
    for invalid in ({}, {stat: -1}, {stat: None}, {stat: True}, {stat: 101}, {stat: 4, "unit": "percent"}):
        assert not tennis_bridge.project_offer(counts | invalid, counts, stat, .5, draws=100)["projected"]
    assert tennis_bridge.project_offer(counts | {stat: 0}, counts, stat, .5, draws=100)["p_under"] == 1
    assert tennis_bridge.project_offer(counts, counts, "unknown", .5)["reason"] == "unsupported_stat"


def test_tennis_live_candidate_reuses_simulation(monkeypatch):
    _, f, _, game = expansion.example("tennis")
    data, catalog = expansion.history(True)
    monkeypatch.setenv("SPORTS_TENNIS_SIM", "0")
    before = opportunity_expansion.version("tennis")
    sim = expansion.sim(f, game, data, catalog)
    original = opportunity_tennis.projection(f, sim)
    assert "astra" not in original["evidence"]
    monkeypatch.setenv("SPORTS_TENNIS_SIM", "1")
    assert before != opportunity_expansion.version("tennis")
    projected = opportunity_tennis.projection(f, sim)
    proof = projected["evidence"].pop("astra")
    assert projected == original
    assert proof["draws"] == opportunity_tennis.DRAWS
    assert proof["p_complete"] is None and proof["autobuild_eligible"] is False
    assert proof["projection"] == pytest.approx(original["candidate"], abs=.0001)
    del data["P", "aces"]
    missing = opportunity_tennis.projection(f, expansion.sim(f, game, data, catalog))
    assert missing["missing"] == "missing_observed_aces" and missing["candidate"] is None


def test_soccer_verified_fit_reuses_receipts_and_preserves_draws(monkeypatch):
    study = grading_soccer.Evidence(pg05c._fixture())
    offer = pg05c._offer()
    monkeypatch.setenv("SPORTS_SOCCER_FIT", "0")
    original = study.forecast(offer)
    monkeypatch.setenv("SPORTS_SOCCER_FIT", "1")
    current = study.forecast(offer)
    assert current.pop("participation_eligible") is True and current.pop("participation_p") > .9
    assert current.pop("stake_allowed") is current.pop("autobuild_eligible") is False
    assert current == original
    with pytest.raises(grading_soccer.Excluded):
        study.forecast(pg05c._offer(made_at=pg05c._time(4, 12)))


def test_soccer_unfitted_worker_has_separate_participation(monkeypatch):
    _, f, facts, game = expansion.example("soccer")
    data, catalog = expansion.history()
    monkeypatch.setenv("SPORTS_SOCCER_FIT", "1")
    for time, eligible in ((expansion.KNOWN, True), (expansion.LATER, False)):
        info = dict(facts, context_rows=[dict(label="Starting lineup", value="Confirmed starter",
                                             known_at=time, source="official")])
        evidence = opportunity_soccer.project(f, info, game, catalog, lambda p, s, _: data[p, s], expansion.AT)
        proof = evidence["evidence"]["astra"]
        assert proof["participation_eligible"] is eligible and not proof["autobuild_eligible"]
        assert "projection" not in proof
        if not eligible:
            assert proof["participation_p"] is None


@pytest.mark.parametrize("bad", [True, float("nan"), float("inf"), -1, 1.1, "0.8"])
def test_invalid_probabilities(bad):
    with pytest.raises(ValueError):
        soccer_bridge.participation(confirmed_starter=True, prior_start_rate=bad)
    counts = dict(service_points=100, service_points_won=64, aces=4)
    assert not tennis_bridge.project_offer(counts, counts, "aces", 4.5, retirement_rate=bad)["projected"]


@pytest.mark.parametrize("sport,canonical,alias", [
    ("nhl", "shots_on_goal", "shots"), ("nhl", "shots_on_goal", "sog"), ("nhl", "points", "points"),
    ("nhl", "blocked_shots", "blocked_shots"), ("nfl", "rec", "receptions"), ("nfl", "targets", "receiving_tgts"),
    ("nba", "ra", "ra"), ("tennis", "breakpoints_won", "break_points_won"),
])
def test_count_aliases(sport, canonical, alias):
    price = dispersion.prob_over_under(2, 2, sport, canonical)
    assert price["distribution"] == "negative_binomial" and price["p_push"] > 0
    assert price == dispersion.prob_over_under(2, 2, sport, alias)
    assert price["variance"] == dispersion.gameday_variance(sport, alias, 2)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1, True, 1e50])
def test_invalid_count_prices(bad):
    with pytest.raises(ValueError):
        dispersion.prob_over_under(2, bad, "nhl", "shots_on_goal")
    with pytest.raises(ValueError):
        dispersion.gameday_variance("nhl", "shots_on_goal", 2, bad)
