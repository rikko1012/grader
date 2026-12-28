"""Cold Dota boards use exactly the current Underdog receipt and one nonblocking history read."""
import json
import threading
import time
from copy import deepcopy

import pytest

import dota_estimates
import dota_history
import dota_restart
import dota_underdog as ud
import workspace_dota as app
from tests.test_dota_cards import entry
from tests.test_workspace_dota_ud import isolated, join_ud_threads, one_line, pp_ok  # noqa: F401


@pytest.fixture
def receipt(tmp_path, monkeypatch, isolated):
    for flag in ("DOTA_ENABLED", "DOTA_UD", "DOTA_CARD_DATA", "DOTA_FORECAST_JOB", "DOTA_RESTART_WARM", "BOARD_H2H"):
        monkeypatch.setenv("SCOUT_" + flag, "1")
    monkeypatch.setenv("SCOUT_DOTA_FORECAST_SHOW", "0")
    monkeypatch.setenv("DOTA_FORECAST_DIR", str(tmp_path))
    monkeypatch.setattr(dota_estimates, "ready", lambda: True)
    body = one_line(stat=("kills_on_maps_1_2_3", "Kills on Maps 1+2+3"))
    body["games"][0].update(sport_id="DOTA", status="scheduled")
    fp = deepcopy(body["over_under_lines"][0])
    fp.update(id="L2", stat_value="95.5")
    fp["over_under"]["appearance_stat"].update(stat="fantasy_points_on_games_1_2_3",
                                                display_stat="Fantasy Points in Games 1+2+3")
    body["over_under_lines"].append(fp)
    dota_restart.save(body, ud.stamp(time.time() - 30))
    assert dota_restart.warm() is False and ud._B["warm"]
    yield body
    join_ud_threads()
    assert isolated["fetch"] == 0


def test_first_board_uses_completed_same_receipt_history_for_both_three_game_stats(receipt, monkeypatch):
    calls = []
    alias = dota_history.alias_key(("underdog", "P1"))
    hist = entry()

    def read(rows):
        if rows[0]["player"]["id"] == "pp-1":
            join_ud_threads()  # Simulate the independent PP query finishing second.
            return {"player": hist}
        calls.append((threading.current_thread().name, rows))
        return {alias: hist}

    pp_ok(monkeypatch, read=read)
    result = json.loads(app._build()[1])
    pp, kills, fantasy = result["records"]
    assert [r["history"]["l10"]["n"] for r in (pp, kills, fantasy)] == [10, 10, 10]
    assert [app._SNAP["histories"][r["offer"]["offer_id"]][0]["value"] for r in (pp, kills, fantasy)] == [11, 18, 107.4]
    assert not result["feeds"]["underdog"].get("history_pending")
    assert all(not r["slip_ok"] for r in result["records"])
    app._build()
    assert calls == [("dota-underdog-history", [{"player": {"name": "MidOne", "id": "ud-P1"}}])]


def test_blocked_history_never_delays_quotes_or_restarts_the_read(receipt, monkeypatch):
    release = threading.Event()
    calls = []

    def read(rows):
        if rows[0]["player"]["id"] == "pp-1":
            return {"player": entry()}
        calls.append(1)
        release.wait(5)
        return {"midone": entry()}

    pp_ok(monkeypatch, read=read)
    try:
        for _ in range(2):
            result = json.loads(app._build()[1])
            assert result["feeds"]["underdog"]["history_pending"] and app._SHORT[0]
            pp, *rows = result["records"]
            assert pp["history"]["l10"] and len(rows) == 2
            assert all(not r["history"]["l10"] and not r["slip_ok"] for r in rows)
    finally:
        release.set()
        join_ud_threads()
    assert all(r["history"]["l10"] for r in json.loads(app._build()[1])["records"])
    assert calls == [1]


@pytest.mark.parametrize("change", ["expired", "new_player", "revoked"])
def test_first_pass_rechecks_current_options_and_player_binding(receipt, monkeypatch, change):
    alias = dota_history.alias_key(("underdog", "P1"))
    calls = []
    stamp = ["old"]
    monkeypatch.setattr(dota_history, "alias_stamp", lambda: stamp[0])
    monkeypatch.setattr(dota_history, "verified_aliases", lambda keys: {("underdog", "P1"): None})

    def read(rows):
        if rows[0]["player"]["id"] == "pp-1":
            join_ud_threads()
            if change == "expired":
                ud._B["warm"][0] = time.time() - 1
            elif change == "new_player":
                body = deepcopy(receipt)
                body["appearances"][0]["player_id"] = body["players"][0]["id"] = "P2"
                ud._B.update(body=body, at=time.time(), warm=None)
            else:
                stamp[0] = "revoked"
            return {"player": entry()}
        calls.append(rows[0]["player"]["id"])
        if len(calls) > 1:
            raise OSError("new read not available")
        return {alias: entry(), "midone": entry()}

    pp_ok(monkeypatch, read=read)
    pp, *rows = json.loads(app._build()[1])["records"]
    join_ud_threads()
    assert pp["history"]["l10"] and calls[0] == "ud-P1"
    if change == "expired":
        assert len(rows) == 1 and rows[0]["market"]["stat"] == "MAPS 1-3 Fantasy Points"
        assert rows[0]["history"]["l10"]
    else:
        assert len(rows) == 2
        assert all(not r["history"]["l10"] and not r["player"].get("source_id") for r in rows)
        assert all(not r["slip_ok"] for r in rows)
