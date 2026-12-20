"""ai-1 (SPORTS_ATTACH_IDENTITY, default ON since unpark-2 2026-12-20, =0 rolls back; audit 2026-11-28): the board attaches a forecast made for an OLDER
revision of an offer to the current revision only when the game and the player are also the same. A book that
re-links one projection id to another player kept showing the first player's forecast on the second player's line.
Off = the previous rule, byte for byte. Every name, line and probability is a TEST FIXTURE."""
import json
from dataclasses import replace

import pytest

from sports import config, snapshots, store
from sports.tests import slip_world as sw

NOW = "2026-10-23T20:05:00Z"
LATER = "2026-10-23T20:02:00Z"


def _board(con, base):
    snapshots.build(con, "nba", now=NOW, base=base, history=False)
    out = {}
    for n in ("board.json", "board_more.json"):
        p = base / "nba" / n
        if p.exists():
            for row in json.loads(p.read_text(encoding="utf-8"))["markets"]:
                for q in row["q"]:
                    out[q["r"]] = q.get("f")
    return out


@pytest.fixture
def relinked():
    con = store.connect()
    store.put(con, sw.ev(1))
    o = sw.offer("1", "A1", 1, platform="prizepicks")
    rid1 = store.put(con, o)["record_id"]
    f = sw.forecast(rid1, o, model="sm-1", research_only=True)
    store.put(con, f)
    yield con, o, f
    con.close()


def test_off_keeps_the_old_rule(relinked, monkeypatch, tmp_path):
    con, o, f = relinked
    monkeypatch.setenv("SPORTS_ATTACH_IDENTITY", "0")
    rid2 = store.put(con, replace(o, player_id="nba:player:espn:2", player_name="Player 2", player_key="player 2",
                                  observed_at=LATER, known_at=LATER))["record_id"]
    assert _board(con, tmp_path / "s")[rid2] == f.forecast_id            # the defect, pinned while the switch is off


def test_on_a_relinked_player_gets_no_forecast_of_the_other_player(relinked, monkeypatch, tmp_path):
    con, o, f = relinked
    monkeypatch.setenv("SPORTS_ATTACH_IDENTITY", "1")
    rid2 = store.put(con, replace(o, player_id="nba:player:espn:2", player_name="Player 2", player_key="player 2",
                                  observed_at=LATER, known_at=LATER))["record_id"]
    assert _board(con, tmp_path / "s")[rid2] is None


def test_on_a_same_player_price_revision_still_attaches(relinked, monkeypatch, tmp_path):
    con, o, f = relinked
    monkeypatch.setenv("SPORTS_ATTACH_IDENTITY", "1")
    rid2 = store.put(con, replace(o, team="H1", observed_at=LATER, known_at=LATER))["record_id"]
    assert rid2 != f.offer_snapshot_ids[0]
    assert _board(con, tmp_path / "s")[rid2] == f.forecast_id


def test_replay_script_counts_the_moved_quote(relinked):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "replay_ai1", Path(__file__).resolve().parents[2] / "scripts" / "replay_attach_ai1.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    con, o, f = relinked
    store.put(con, replace(o, player_id="nba:player:espn:2", player_name="Player 2", player_key="player 2",
                           observed_at=LATER, known_at=LATER))
    out = mod.replay(con, "nba", NOW)
    assert out["moved"] == 1 and out["moved_to_no_forecast"] == 1 and out["moved_by_model"] == {"sm-1": 1}
