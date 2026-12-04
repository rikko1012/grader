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
    # the game store's start of the same game may differ slightly from the canonical event's: still one game
    days, n4 = gfactors._rest(D, "18", CARD, "2026-01-18T00:10:00Z")
    assert days == pytest.approx(4.0) and n4 == 1


# ------------------------------------------------------------------- review fixes (2026-12-04, second commit)
def test_nfl_engine_short_week_and_off_bye_use_the_same_rest_as_rest_days(tmp_path):
    """Review major: on the NFL path short_week / off_bye came from the old rest while rest_days counted the started
    game -> one card read 'Rest 5.7 days', 'Off a bye: yes', 'Short week: no' together."""
    from datetime import datetime, timezone
    from sports.games import espn_game, store as gstore
    from sports.tests.conftest import fixture
    gm = espn_game.parse(fixture("games/espn_summary_nfl_401872996.json"), "nfl", "football",
                         core_plays=fixture("games/espn_core_plays_nfl_401872996.json"), venue={"indoor": False})
    gdb = gstore.connect(tmp_path / "games.db")
    try:
        gstore.save_game(gdb, gm)                                  # final 2026-10-18 13:30Z, home team 30
        g = gm["game"]
        data = gfactors.LeagueData(gdb, "nfl", datetime(2026, 10, 27, 2, 0, tzinfo=timezone.utc))
        nxt, mnf = "2026-11-01T17:00:00Z", "2026-10-27T01:15:00Z"    # Monday-night game in progress at as_of
        old = gfactors.compute(gdb, data, "4360310", g["home_id"], g["away_id"], "x", nxt, "pass_yds", home=True)
        new = gfactors.compute(gdb, data, "4360310", g["home_id"], g["away_id"], "x", nxt, "pass_yds", home=True,
                               team_started=mnf)
    finally:
        gdb.close()
    o, n = old["factors"], new["factors"]
    assert o["rest_days"] == pytest.approx(14.15, abs=0.01) and o["off_bye"] is True and o["short_week"] is False
    assert n["rest_days"] == pytest.approx(5.66, abs=0.01) and n["short_week"] is True and n["off_bye"] is False


def _older_world():
    """NY player; history: played 10-21 23:30Z (gamelog). The team's 10-22 23:00Z game started 22 h before NOW (off
    the slate: STARTED_KEEP_H = 4) and has no box score yet; the card's game is 10-23 23:00Z (back-to-back)."""
    from sports.contracts import Team as T
    from sports.tests.test_ui_snapshots import _gamelog_body
    con = store.connect()
    for t in h.NBA_TEAMS:
        store.put(con, T(team_id=f"nba:team:espn:{t['id']}", league="nba", abbr=t["abbr"], name=t["name"],
                         observed_at=h.T0, known_at=h.T0))
    kat = "nba:player:espn:3134907"
    store.put(con, Player(player_id=kat, league="nba", name="Karl-Anthony Towns", position="C", status="active",
                          observed_at=h.T0, known_at=h.T0))
    store.put(con, Membership(player_id=kat, team_id=h.NY, valid_from="2026-07-01T00:00:00Z", source="espn",
                              observed_at=h.T0, known_at=h.T0))
    evs, mems, stats = snapshots.gamelog_records("nba", "3134907", _gamelog_body(), h.T0)
    store.put_many(con, evs + mems + stats)
    store.put(con, h.event(eid="nba:espn:B2B", home=h.NY, away=h.CHI, start="2026-10-22T23:00:00Z", status="final"))
    store.put(con, h.event())                                  # the card's game: NY @ BOS 10-23 23:00Z
    store.put(con, h.offer())
    con.commit()
    return con, kat


def _built_rest(tmp_path, con, kat, now="2026-10-23T21:00:00Z"):
    import json
    snapshots.build(con, "nba", now=now, base=tmp_path, history=True, results=False)
    root = snapshots.snap_root(tmp_path) / "nba"
    pl = json.loads((root / "players" / f"{snapshots.safe_name(kat)}.json").read_text(encoding="utf-8"))
    ctx = {c["key"]: c for c in pl["factors"]["context"]}
    wanted = json.loads((root / "context_wanted.json").read_text(encoding="utf-8"))["wanted"].get(kat) or {}
    return pl, ctx, wanted


def test_started_game_off_the_slate_counts_until_its_box_score_is_collected(tmp_path, monkeypatch):
    """Review minor: after start + STARTED_KEEP_H the game left the snapshot's events, so the card fell back to the stale
    rest while the model (all store events) kept the started game. Now card + engine keep it until collected."""
    monkeypatch.delenv("SPORTS_CONTEXT_INLINE", raising=False)
    con, kat = _older_world()
    pl, ctx, wanted = _built_rest(tmp_path / "a", con, kat)
    assert pl["next_event"]["event_id"] == "nba:espn:1"
    assert ctx["rest_days"]["value"] == 1.0 and ctx["rest_days"]["from"] == "2026-10-22T23:00:00Z"
    assert ctx["back_to_back"]["value"] is True
    assert wanted["team_started"] == "2026-10-22T23:00:00Z"   # engine: _rest counts it (dedupes once the store has it)
    # another player's game log of that game is in (logs are re-read per player on a rotation): not the box score yet
    store.put(con, dataclasses.replace(h.stat(pid="nba:player:espn:8", eid="nba:espn:B2B",
                                              observed_at="2026-10-23T02:00:00Z"), source=snapshots.HISTORY_SOURCE))
    con.commit()
    pl, ctx, wanted = _built_rest(tmp_path / "a2", con, kat)
    assert ctx["rest_days"]["value"] == 1.0
    # box score collected (he is not in it: absent) -> his own history decides: 10-21 23:30Z -> 10-23 23:00Z
    store.put(con, h.stat(pid="nba:player:espn:9", eid="nba:espn:B2B", observed_at="2026-10-23T03:00:00Z"))
    con.commit()
    pl, ctx, wanted = _built_rest(tmp_path / "b", con, kat)
    assert ctx["rest_days"]["value"] == 2.0 and ctx["rest_days"]["from"] == "2026-10-21T23:30:00Z"
    assert ctx["back_to_back"]["value"] is False
    assert wanted["team_started"] == "2026-10-22T23:00:00Z"   # team-level engine rest still counts the team's game
    # flag off: the old values exactly (no started-game rest, no per-game map)
    monkeypatch.setenv("SPORTS_REST_STARTED_1204", "0")
    con2, kat = _older_world()
    pl, ctx, wanted = _built_rest(tmp_path / "c", con2, kat)
    assert ctx["rest_days"]["value"] == 2.0 and "team_started" not in wanted and "events" not in pl
    con.close()
    con2.close()


def test_player_file_lists_each_games_own_start_for_slip_legs(tmp_path, monkeypatch):
    """Review minor: player-card slip legs took start / opponent from next_event, not from the quote's own game."""
    monkeypatch.delenv("SPORTS_CONTEXT_INLINE", raising=False)
    con, kat = _older_world()
    pl, _, _ = _built_rest(tmp_path, con, kat)
    con.close()
    assert pl["events"]["nba:espn:1"]["start_utc"] == h.START and pl["events"]["nba:espn:1"]["opponent"]["abbr"] == "BOS"
    assert pl["events"]["nba:espn:1"]["home"] is False


def test_slip_leg_event_is_the_quotes_own_game():
    import json
    import shutil
    import subprocess
    from pathlib import Path
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    picks_js = Path(__file__).resolve().parents[2] / "web" / "sports" / "picks.js"
    P = {"next_event": {"event_id": "card", "start_utc": CARD, "home": True, "opponent": {"abbr": "MEM"}},
         "events": {"card": {"event_id": "card", "start_utc": CARD, "home": True, "opponent": {"abbr": "MEM"}},
                    "live": {"event_id": "live", "start_utc": LIVE, "home": False, "opponent": {"abbr": "UTAH"}}}}
    old_file = {"next_event": P["next_event"]}                 # a player file written before this change
    cases = [[P, {"event_id": "live"}, {"listed_start_utc": "2026-01-20T00:05:00Z"}],
             [P, {"event_id": "card"}, {}],
             [old_file, {"event_id": "live"}, {"listed_start_utc": "2026-01-20T00:05:00Z"}],
             [old_file, {"event_id": "card"}, {"listed_start_utc": None}]]
    js = ("const P = require(process.argv[1]); console.log(JSON.stringify(JSON.parse(process.argv[2])"
          ".map(c => P.legEvent(c[0], c[1], c[2]))));")
    r = subprocess.run(["node", "-e", js, str(picks_js), json.dumps(cases)], capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    live, card, old_live, old_card = json.loads(r.stdout)
    assert live == {"start_utc": LIVE, "event_ref": "@ UTAH"}           # never the later game's start
    assert card == {"start_utc": CARD, "event_ref": "vs MEM"}
    assert old_live == {"start_utc": "2026-01-20T00:05:00Z", "event_ref": None}   # the quote's own listed start
    assert old_card == {"start_utc": CARD, "event_ref": "vs MEM"}
