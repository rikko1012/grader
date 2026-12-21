"""Use real prospective capture and settlement formats to exercise the physical NS-REL-3 join."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from sports.new_sports import forecast, settle, shadow, valcod_release as release
from sports.tests import test_new_sports_member_1211 as member


AT = datetime(2026, 12, 19, 12, tzinfo=timezone.utc)
START = AT + timedelta(hours=1)
CUTOFF = (START + timedelta(hours=6)).timestamp()
STATS = {
    "cbb": ("pra", {"pts": 12, "reb": 4, "ast": 3, "min": 31}),
    "cfb": ("pass_att", {"pass_att": 30}),
    "nhl": ("shots_on_goal", {"shots_on_goal": 3, "minutes": 22}),
    "wnba": ("points", {"pts": 15, "min": 28}),
    "mlb": ("hits", {"hits": 1, "plate_appearances": 4}),
}


def market(sport="nhl", platform="underdog", *, push=False, goalie=False, pitcher=False):
    source = sport if sport in ("nhl", "mlb") else "espn"
    prefix = f"{sport}:{source}:"
    stat, stats = STATS[sport]
    if goalie:
        stat, stats = "saves", {"minutes": 60, "saves": 30, "shots_against": 33}
    if pitcher:
        stat, stats = "pitcher_strikeouts", {"pitcher_strikeouts": 5, "batters_faced": 20}
    value = sum(stats[k] for k in settle.MARKETS[sport][stat])
    o = member.offer(sport, stat=stat, platform=platform, start=START, seen=AT - timedelta(minutes=1),
                     line=float(value) if push else value - 0.5)
    ident = dict(member.proof(o), event_id=prefix + "E1", player_id=prefix + "P1",
                 source=source, checked_at=AT.isoformat())
    ident["proof"].update(event_observed_at=AT.isoformat(), player_observed_at=AT.isoformat())

    def row(event, player, start):
        seen = (start + timedelta(hours=4)).isoformat()
        return dict(sport=sport, source=source, event_id=event, player_id=player, start=start.isoformat(),
                    observed_at=seen, known_at=seen, scope="full_game", stats=stats, context={"completed": True,
                    **({"goalie_started": True, "role": "goalie"} if goalie else {})}, _revision=event + player)

    def games(player):
        return [row(prefix + f"old{i}", player, AT - timedelta(days=i)) for i in range(1, 7)]

    population = [r for p in range(12) for r in games(prefix + f"P{p}")]
    r = forecast.forecast(o, ident, games(ident["player_id"]), population, forecast_at=AT.isoformat())
    assert r["status"] == "ok"
    r["shadow"] = {"runner": shadow.RUNNER, "clock": "wall", "offer": {k: o.get(k) for k in shadow.OFFER_KEYS}}
    r["captured_at"] = (AT + timedelta(seconds=2)).isoformat()
    return r, row(ident["event_id"], ident["player_id"], START)


def joined(root, r, final):
    assert forecast.capture(root / forecast.DB_NAME, r, captured_at=r["captured_at"]) == "inserted"
    data = release.compact(r, "capture")[0][-1]
    assert data["status"] == "ok"
    path = root / settle.DB_NAME
    for side in data["sides"]:
        last = settle.settle(r["shadow"]["offer"], r["identity"], side, [final],
                             settled_at=(START + timedelta(hours=5)).isoformat())
        last["shadow"] = {"clock": "wall", "runner": shadow.RUNNER, "forecast_inputs_hash": r["inputs_hash"]}
        assert settle.record(path, last) == "inserted"
    return data, release.latest_receipts(path, [release.side_key(data, s) for s in data["sides"]])


@pytest.mark.parametrize("sport", list(STATS))
@pytest.mark.parametrize("platform", ["prizepicks", "underdog"])
def test_exact_full_game_including_combo_baseline(tmp_path, sport, platform):
    data, latest = joined(tmp_path, *market(sport, platform))
    assert data["baseline_values"] == [data["line"] + .5] * 6
    assert release.outcome_of(data, latest, as_of=CUTOFF) == ("decided", "over")


def test_physical_capture_rejects_stale_and_cross_model_claims():
    original, _ = market("cbb")
    for key, value, reason in (("version", "ns-base-2", "other_model"),
                               ("artifact_sha256", "wrong", "other_model"),
                               ("quote_known_at", (AT - timedelta(hours=1)).isoformat(), "stale_quote")):
        assert release.compact(dict(original, **{key: value}), "id") == (None, reason)
    for path, value in [(("identity", "source"), "nhl"), (("identity", "proof", "roster_basis"), "inferred"),
                        (("identity", "proof", "event_observed_at"), (AT - timedelta(hours=7)).isoformat()),
                        (("shadow", "offer", "revision"), "other"), (("inputs", 0, "scope"), "map1"),
                        (("inputs", 0, "event_id"), original["event_id"]), (("pmf", 0), 0.99),
                        (("prior", 0, "last_start"), START.isoformat()), (("inputs_hash",), "unrelated")]:
        r = deepcopy(original)
        obj = r
        for component in path[:-1]:
            obj = obj[component]
        obj[path[-1]] = value
        assert release.compact(r, "id")[0][-1]["status"] == "unverified_capture", path


def test_physical_receipts_reject_unrelated_or_inconsistent_corrections(tmp_path):
    data, latest = joined(tmp_path, *market())
    key = release.side_key(data, "under")
    old = latest[key]
    revision = old["revisions"][0]
    for change in ({"provider_event_id": "other"}, {"stat": "goals"}, {"scope": "map1"},
                   {"shadow": dict(old["shadow"], forecast_inputs_hash="stale")},
                   {"shadow": dict(old["shadow"], clock="supplied")}, {"settle_version": "old"},
                   {"revisions": []}, {"revisions": [dict(revision, scope="map1")]},
                   {"revisions": [dict(revision, revision="other")]},
                   {"revisions": [dict(revision, known_at=old["settled_at"])]},
                   {"revisions": [dict(revision, observed_at=AT.isoformat())]},
                   {"settle_overlay": "obsolete"}, {"rules_applied": old["rules_applied"][:-1]},
                   {"rules_applied": [x for x in old["rules_applied"] if x["rule"] != "nhl_shots_definition"]},
                   {"rules_applied": [dict(x, basis="other") for x in old["rules_applied"]]},
                   {"participation": {"status": "did_not_play"}}, {"rule": "start_changed"}):
        assert release.outcome_of(data, {**latest, key: {**old, **change}}, as_of=CUTOFF)[1] is None, change
    assert release.outcome_of(data, latest, as_of=START.timestamp())[1] is None


def test_push_and_goalie_require_their_own_rule_evidence(tmp_path):
    data, latest = joined(tmp_path, *market(goalie=True, push=True))
    assert release.outcome_of(data, latest, as_of=CUTOFF) == ("decided", "push")
    last = latest[release.side_key(data, "over")]
    last["rules_applied"] = [x for x in last["rules_applied"] if x["rule"] != "nhl_goalie_started"]
    assert release.outcome_of(data, latest, as_of=CUTOFF) == ("settlement_conflict", None)


def test_push_cannot_borrow_a_win_rule(tmp_path):
    data, latest = joined(tmp_path, *market("cfb", push=True))
    assert release.outcome_of(data, latest, as_of=CUTOFF) == ("decided", "push")
    latest[release.side_key(data, "over")]["rule_ref"] = "other"
    assert release.outcome_of(data, latest, as_of=CUTOFF) == ("settlement_conflict", None)


@pytest.mark.parametrize("sport", ["nhl", "mlb"])
def test_missing_starter_rules_cannot_be_graded(tmp_path, sport):
    data, latest = joined(tmp_path, *market(sport, "prizepicks", goalie=sport == "nhl", pitcher=sport == "mlb"))
    assert release.outcome_of(data, latest, as_of=CUTOFF) == ("rule_unverified", None)
