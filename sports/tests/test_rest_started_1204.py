"""rs-1204 (sports/started_games.py): a game that has STARTED (in progress, or final but not yet in the history) is the
team's most recent game for the NEXT game's rest / back-to-back, and the player file's next game is the next game that
has not started.

Reproduces the 2026-12-04 POR window deterministically: last final game 2 days before an in-progress game, the card's
game 2 days after it. Before the fix the model's upcoming row read rest 4.0 (the in-progress game was in neither the
history nor the upcoming rows) while the card's next_event / Overview described the in-progress game.
SPORTS_REST_STARTED_1204=0 must restore the old values exactly."""
import dataclasses

import numpy as np
import pytest

from sports import identity, snapshots, started_games, store
from sports.contracts import Membership, Player, Team
from sports.games import factors as gfactors
from sports.model import featurize, forward
from sports.model.frame import Frame, group_starts
from sports.tests import helpers as h
from sports.tests.test_model import TEAMS, _hist

LAST_FINAL = "2026-01-18T00:00:00Z"        # _hist(): NY v BOS every 2 days from 2025-11-01, 40 games -> last one here
LIVE = "2026-01-20T00:00:00Z"              # in progress at forecast time, not in the history
CARD = "2026-01-22T00:00:00Z"              # the card's game (2 days after the live one; 4 after the last final)
FAT = "2026-01-20T01:00:00Z"               # forecast time: inside the live game


@pytest.fixture(autouse=True)
def _flag(monkeypatch):
    monkeypatch.delenv("SPORTS_REST_STARTED_1204", raising=False)


def _world(scon, live_status="in_progress", live_type="regular", live_start=LIVE):
    for abbr, eid in TEAMS:
        store.put(scon, Team(team_id=identity.team_id("nba", eid), league="nba", abbr=abbr, name=abbr,
                             observed_at=h.T0, known_at=h.T0))
    pid = "nba:player:espn:0"
    store.put(scon, Player(player_id=pid, league="nba", name="P00", observed_at=h.T0, known_at=h.T0))
    store.put(scon, Membership(player_id=pid, team_id=identity.team_id("nba", TEAMS[0][1]),
                               valid_from="2025-10-01T00:00:00Z", observed_at=h.T0, known_at=h.T0))
    store.put(scon, dataclasses.replace(h.event(eid="nba:espn:LIVE", start=live_start, status=live_status),
                                        season_type=live_type))
    store.put(scon, h.event(eid="nba:espn:1", start=CARD))
    store.put(scon, h.offer(line=17.5, player_id=pid, observed_at="2026-01-20T00:30:00Z", listed_start_utc=CARD))


def _rest(tmp_path, **kw):
    hcon = _hist(tmp_path)
    assert hcon.execute("SELECT MAX(start_utc) FROM games").fetchone()[0] == LAST_FINAL
    with store.opened(tmp_path / "canonical.db") as scon:
        _world(scon, **kw)
        up, idmap, skipped = forward.upcoming_rows(scon, hcon, "nba", FAT)
    assert len(up) == 1 and not skipped, skipped
    df = featurize.nba_frame(hcon, upcoming=up, as_of=FAT, with_lags=False)
    i = np.flatnonzero(df["is_up"] == 1)
    assert len(i) == 1
    return float(df["rest_days"][i[0]]), up[0]


def test_in_progress_game_is_the_previous_game_for_rest(tmp_path):
    rest, row = _rest(tmp_path)
    assert rest == pytest.approx(2.0)                        # true rest: live game -> card game
    assert row["prev_started_utc"] == LIVE and row["opp_prev_started_utc"] == LIVE


def test_flag_off_restores_the_old_rest_exactly(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_REST_STARTED_1204", "0")
    rest, row = _rest(tmp_path)
    assert rest == pytest.approx(4.0)                        # the defect: last FINAL game -> card game
    assert "prev_started_utc" not in row and "opp_prev_started_utc" not in row


def test_final_not_yet_known_game_counts_too(tmp_path):
    rest, _ = _rest(tmp_path, live_status="final")          # ended, but start + 4 h > forecast time: not in history
    assert rest == pytest.approx(2.0)


@pytest.mark.parametrize("kw", [{"live_status": "postponed"}, {"live_status": "cancelled"},
                                {"live_type": "preseason"}])
def test_postponed_cancelled_or_preseason_games_never_count(tmp_path, kw):
    rest, _ = _rest(tmp_path, **kw)
    assert rest == pytest.approx(4.0)


def test_scheduled_not_started_game_is_not_a_previous_game(tmp_path):
    # a game that has not started at forecast time is itself upcoming, never "the last game"
    rest, row = _rest(tmp_path, live_start="2026-01-20T02:00:00Z", live_status="scheduled")
    assert rest == pytest.approx(4.0) and row["prev_started_utc"] is None


def test_frame_rule_never_moves_history_rows_or_a_later_previous_game():
    ts = featurize.epoch(["2026-01-18T00:00:00Z", "2026-01-22T00:00:00Z", "2026-01-24T00:00:00Z"])
    tg = Frame({"game_id": np.array(["g0", "up1", "up2"], dtype=object),
                "team": np.array(["POR", "POR", "POR"], dtype=object), "ts": ts})
    tgs = group_starts(tg["team"])
    tg["rest_days"] = np.array([np.nan, 4.0, 2.0])
    up = [{"game_id": "up1", "team": "POR", "opp": "MEM", "prev_started_utc": LIVE, "opp_prev_started_utc": None},
          {"game_id": "up2", "team": "POR", "opp": "DEN", "prev_started_utc": LIVE, "opp_prev_started_utc": None}]
    featurize._started_rest(tg, tgs, up)
    r = list(tg["rest_days"])
    assert np.isnan(r[0]) and r[1] == pytest.approx(2.0)
    assert r[2] == pytest.approx(2.0)                        # up2's previous game is up1 (later than the live one)


# ------------------------------------------------------------------------------------------------- card side
def _ev(eid, start, status="scheduled"):
    return h.event(eid=eid, start=start, status=status)


def test_next_event_is_the_next_game_not_started(monkeypatch):
    evs = {"live": _ev("live", LIVE, "in_progress"), "card": _ev("card", CARD)}
    assert started_games.next_unstarted(["live", "card"], evs, FAT) == "card"
    assert started_games.next_unstarted(["live"], evs, FAT) == "live"          # only a started game: that game
    monkeypatch.setenv("SPORTS_REST_STARTED_1204", "0")
    assert started_games.next_unstarted(["live", "card"], evs, FAT) == "live"  # old behaviour exactly


def _games(*starts):
    return [{"event_id": f"g{i}", "start_utc": s, "participation": "played", "parts": {"min": 30.0}, "season": 2026}
            for i, s in enumerate(starts)]


def test_overview_rest_counts_the_started_game_and_matches_the_model(monkeypatch):
    events = {"live": ("r1", _ev("live", LIVE, "in_progress"), {}), "card": ("r2", _ev("card", CARD), {})}
    nxt = {"event_id": "card", "start_utc": CARD, "home": False, "opponent": None}
    games = _games(LAST_FINAL)
    ts = snapshots._team_started(events, h.NY, nxt, games, FAT)
    assert ts == LIVE
    ctx = {c["key"]: c for c in snapshots.factors("basketball", games, nxt, [], ts)["context"]}
    assert ctx["rest_days"]["value"] == 2.0 and ctx["rest_days"]["from"] == LIVE and ctx["rest_days"]["to"] == CARD
    assert ctx["back_to_back"]["value"] is False
    # a game the player's history already holds (final, box score in) is never counted twice / instead of his row
    assert snapshots._team_started(events, h.NY, nxt, games + [{"event_id": "live", "start_utc": LIVE}], FAT) is None
    monkeypatch.setenv("SPORTS_REST_STARTED_1204", "0")
    assert snapshots._team_started(events, h.NY, nxt, games, FAT) is None
    ctx = {c["key"]: c for c in snapshots.factors("basketball", games, nxt, [], None)["context"]}
    assert ctx["rest_days"]["value"] == 4.0                                       # old value exactly


def test_overview_back_to_back_when_the_live_game_was_last_night():
    events = {"live": ("r1", _ev("live", "2026-01-21T00:30:00Z", "in_progress"), {})}
    nxt = {"event_id": "card", "start_utc": CARD, "home": True, "opponent": None}
    ts = snapshots._team_started(events, h.NY, nxt, _games(LAST_FINAL), "2026-01-21T01:00:00Z")
    ctx = {c["key"]: c for c in snapshots.factors("basketball", _games(LAST_FINAL), nxt, [], ts)["context"]}
    assert ctx["back_to_back"]["value"] is True


def test_engine_rest_counts_the_started_game():
    class D:
        games = {"g0": {"start": LAST_FINAL, "home_id": "18", "away_id": "2"}}
    days, n4 = gfactors._rest(D, "18", CARD)
    assert days == pytest.approx(4.0) and n4 == 1
    days, n4 = gfactors._rest(D, "18", CARD, LIVE)
    assert days == pytest.approx(2.0) and n4 == 2
    days, n4 = gfactors._rest(D, "18", CARD, LAST_FINAL)                         # already held: not counted twice
    assert days == pytest.approx(4.0) and n4 == 1
