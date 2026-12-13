"""Regression for pre-game projections on the provider's newer fixture state."""

import pytest

from sports import listed, pp_slate
from sports.tests.test_period_inventory_1213 import ppdoc, chunks, read, NOW


@pytest.fixture(autouse=True)
def normal(monkeypatch):
    for flag in ("SCOUT_PERIOD_LISTINGS", "SCOUT_PP_COMBINED"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.delenv("SPORTS_PP_CREATED_1213", raising=False)


def observed():
    d = ppdoc()
    rel = {r["type"]: r["attributes"] for r in d["included"][-4:]}
    game = rel["game"]
    key = "NBA_game_1a"
    game.update(status="created", is_live=False, end_time=None, external_game_id=key)
    game["metadata"].update(game_id=key, league_name="NBA", status="created")
    rel["new_player"]["league"] = "NBA1Q"
    quote = d["data"][-1]["attributes"]
    quote.update(is_live=False, in_game=False, is_promo=False, end_time=None)
    return d, rel, game, quote


def publish(doc, path, league="nba"):
    pp_slate.save_stream(path / pp_slate.FILE, chunks(doc), NOW)
    return read(path, league, NOW)["books"][0]["rows"]


@pytest.mark.parametrize(("code", "suffix", "scope"), [
    ("NBA", "1Q", "q1"),
    ("NBA", "1H", "first_half"),
    ("NBA", "", "full_game"),
    ("NFL", "1Q", "q1"),
    ("NFL", "1H", "first_half"),
    ("NFL", "", "full_game"),
])
def test_scheduled_standard_quote_active_with_independent_game_proof(code, suffix, scope, tmp_path):
    doc, rel, game, quote = observed()
    rel["new_player"]["league"] = rel["league"]["name"] = code + suffix
    rel["duration"]["name"] = suffix or "Full"
    game["metadata"]["league_name"] = code
    game["external_game_id"] = game["metadata"]["game_id"] = code + "_game_1a"
    stat = "Points" if code == "NBA" else "Receiving Yards"
    quote["stat_type"] = (suffix + " " + stat).strip()
    r, = publish(doc, tmp_path, code.lower())
    assert r[0] == "new-id" and r[10:14] == [scope, 6.5, True, True]
    assert r[8] == ("points" if code == "NBA" else "rec_yds")


@pytest.mark.parametrize(("where", "field", "value"), [
    ("meta", "league_name", "NFL"), ("meta", "status", "complete"),
    ("meta", "game_id", "NBA_game_another"), ("meta", "game_id", ""),
    ("new_player", "league", "NFL1Q"), ("new_player", "team", "SAC"),
    ("game", "is_live", None), ("game", "is_live", True),
    ("game", "end_time", "2026-12-11T12:00:00Z"),
    ("game", "start_time", listed.iso(NOW + 600)), ("game", "status", "suspended"),
    ("quote", "in_game", True), ("quote", "is_live", True),
    ("quote", "end_time", "2026-12-11T12:00:00Z"),
    ("quote", "status", "in_game"), ("quote", "is_promo", True),
    ("quote", "odds_type", "goblin"), ("quote", "odds_type", "demon"),
    ("duration", "name", "Full"), ("quote", "stat_type", "1H Points"),
])
def test_uncorroborated_or_special_lines_stay_out(where, field, value, tmp_path):
    doc, rel, game, quote = observed()
    item = dict(rel, meta=game["metadata"], quote=quote)[where]
    item[field] = value
    assert not publish(doc, tmp_path)


def test_rollback_is_strict_and_keeps_older_feed_states(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_PP_CREATED_1213", "0")
    assert not publish(observed()[0], tmp_path)
    assert len(publish(ppdoc(), tmp_path)) == 1


@pytest.mark.parametrize("offset", [600, 599, -600, 1200])
def test_created_nba_tip_clock_only_with_exact_schedule_relation(offset, tmp_path):
    d, rel, game, quote = observed()
    quote["start_time"] = listed.iso(NOW + 3600 + offset)
    rows = publish(d, tmp_path)
    if offset == 600:
        assert len(rows) == 1 and rows[0][1] == NOW + 3600
    else:
        assert not rows


def test_extra_ten_minutes_does_not_reopen_event(tmp_path):
    d, rel, game, quote = observed()
    game["start_time"] = listed.iso(NOW - 5)
    quote["start_time"] = listed.iso(NOW + 595)
    assert not publish(d, tmp_path)


def test_nfl_clock_difference_remains_a_rejection(tmp_path):
    d, rel, game, quote = observed()
    rel["new_player"]["league"] = rel["league"]["name"] = "NFL1Q"
    game["metadata"]["league_name"] = "NFL"
    game["external_game_id"] = game["metadata"]["game_id"] = "NFL_game_1a"
    quote["start_time"] = listed.iso(NOW + 4200)
    assert not publish(d, tmp_path, "nfl")
