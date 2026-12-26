"""LoL's pregame role input is reproducible on the live link and history paths."""
import itertools
import pytest

from lol.center import forecast, match, slips, line_usual_store
from lol.tests.test_avail_lav1 import con  # noqa: F401
from lol.tests.test_consolidation import _future_world


def stamp(index):
    return f"2026-11-{index:02d}T11:00:00Z"


def choices(con, sample):
    con.execute("DELETE FROM c_player_games WHERE pid = 'p'")
    h = object.__new__(forecast.History)
    h.by_player = {"p": []}
    for ix, (date, role) in enumerate(sample):
        con.execute("INSERT INTO c_player_games(gid, pid, start_utc, role) VALUES (?,?,?,?)",
                    (str(ix), "p", stamp(date), role))
        h.by_player["p"].append({"_day": date, "played_at": stamp(date), "role": role})
    return match.recent_role(con, "p", stamp(20)), h.role("p", 20)


def test_tie_uses_last_confirmed_role_even_when_table_order_changes(con):  # noqa: F811
    for rows in itertools.permutations([(4, "mid"), (5, "Bot"), (2, "adc"), (3, "Mid")]):
        # Neither an unparseable dual role nor games on / after the cutoff are votes.
        assert choices(con, [*rows, (6, "mid/bot"), (20, "Mid"), (21, "Mid")]) == ("Bot", "bot")
    assert choices(con, [(3, "Top"), (2, "Top"), (4, "Mid")]) == ("Top", "top")
    assert choices(con, [(1, "Top")] * 12 + [(i, "Mid") for i in range(2, 12)]) == ("Mid", "mid")


def test_same_time_conflicts_are_not_resolved_by_row_order(con):  # noqa: F811
    for rows in itertools.permutations([(1, "Jungle"), (2, "Top"), (3, "Jungle"), (3, "Top")]):
        assert choices(con, rows) == (None, None)
    assert choices(con, [(4, "Bot"), (4, "ADC")]) == ("Bot", "bot")
    # Two different candidates for the tenth vote at the exact same instant.
    window = [(i, "Top" if i % 2 else "Mid") for i in range(2, 11)]
    assert choices(con, window + [(1, "Top"), (1, "Mid")]) == (None, None)


def test_role_only_change_appends_one_receipt_and_preserves_the_prior_one(con, tmp_path, monkeypatch):  # noqa: F811
    db, *_ = _future_world(con, tmp_path, monkeypatch)
    original = forecast.forecast_one
    selected = ["bot"]

    def read(*args, **kwargs):
        # Deliberately hold every price, probability and input hash constant.
        return dict(original(*args, **kwargs), role=selected[0])

    monkeypatch.setattr(forecast, "forecast_one", read)
    assert forecast.run(con, db)["saved"] == 1
    first = dict(con.execute("SELECT * FROM lol_forecasts").fetchone())
    selected[0] = "ADC"
    assert forecast.run(con, db)["unchanged"] == 1
    selected[0] = "mid"
    assert forecast.run(con, db)["saved"] == 1
    assert forecast.run(con, db)["unchanged"] == 1
    old, new = [dict(r) for r in con.execute("SELECT * FROM lol_forecasts ORDER BY id")]
    assert old == first and old["role"] == "bot" and new["role"] == "mid"
    assert new["state_sha"] == first["state_sha"]


@pytest.mark.parametrize("change", ["role", "team", "scope", "stat", "series_format", "participant", "nullified", "forfeit"])
def test_contradictory_context_never_reuses_old_forecast(con, tmp_path, monkeypatch, change):  # noqa: F811
    db, *_ = _future_world(con, tmp_path, monkeypatch)
    assert forecast.run(con, db)["saved"] == 1
    original = dict(con.execute("SELECT * FROM lol_forecasts").fetchone())
    if change == "role":
        con.execute("UPDATE market_links SET role=?", ("Jungle" if original["role"] != "jungle" else "Bot",))
    elif change == "team":
        con.execute("UPDATE market_links SET tid=opp_tid, opp_tid=tid")
    elif change in ("participant", "nullified", "forfeit"):
        field = {"participant": "team2='replacement'", "nullified": "nullified=1", "forfeit": "ff=1"}[change]
        con.execute(f"UPDATE c_series SET {field} WHERE sid=?", (original["sid"],))
        assert forecast.run(con, db).get("skip: linked teams changed or series no longer valid") == 1
    elif change == "scope":
        con.execute("UPDATE market_events SET scope='maps_1'")
    elif change == "stat":
        con.execute("UPDATE market_events SET stat='assists'")
    else:
        con.execute("UPDATE c_series SET best_of=5 WHERE sid=?", (original["sid"],))
    con.commit()
    linked = dict(con.execute(line_usual_store.OPEN_Q).fetchone())
    linked["raw_pid"] = linked["pid"]
    assert not line_usual_store._shown_forecast(con, linked, {})
    row, = forecast.board(con)["rows"]
    assert row["hold"]["reason"] == forecast.INPUT_CHANGED_TEXT
    assert row["forecast"] is None and row["grade"] is None and row["line"] == original["line"]
    legs, left = slips.candidates(con, original["platform"], preview=True)
    assert not legs and forecast.INPUT_CHANGED_TEXT in left[original["id"]]
    assert dict(con.execute("SELECT * FROM lol_forecasts").fetchone()) == original


def test_equivalent_or_unknown_role_keeps_saved_forecast(con):  # noqa: F811
    saved = dict(sid="s", pid="p", role="bot", scope="12")
    for role in ["ADC", "Bot", None]:
        current = dict(sid="s", pid="p", role=role, scope="maps_1_2", link_status="matched")
        assert forecast.display_hold(con, current, saved, {}) is None


def test_team_only_change_keeps_receipts_distinct_even_at_the_same_numbers(con, tmp_path, monkeypatch):  # noqa: F811
    db, *_ = _future_world(con, tmp_path, monkeypatch)
    assert forecast.run(con, db)["saved"] == 1
    original = forecast.forecast_one
    def swap(*args, **kwargs):
        r = original(*args, **kwargs)
        return dict(r, tid=r["opp_tid"], opp_tid=r["tid"])
    monkeypatch.setattr(forecast, "forecast_one", swap)
    assert forecast.run(con, db)["saved"] == 1
    assert forecast.run(con, db)["unchanged"] == 1
    rows = con.execute("SELECT tid, opp_tid, state_sha FROM lol_forecasts ORDER BY id").fetchall()
    assert len(rows) == 2 and rows[0]["state_sha"] == rows[1]["state_sha"] and rows[0]["tid"] == rows[1]["opp_tid"]


@pytest.mark.parametrize("platform", ["underdog", "prizepicks"])
def test_only_unique_current_count_quotes_can_wait_for_a_new_read(con, tmp_path, monkeypatch, platform):  # noqa: F811
    import json
    from copy import deepcopy
    from lol.center import markets
    from lol.tests.test_offered_side_e2e_lol import _pp

    monkeypatch.setattr(markets, "_INVENTORY", {})
    db, start, raw = _future_world(con, tmp_path, monkeypatch)
    if platform == "underdog":
        raw = deepcopy(raw)
        app, player, game = raw["appearances"][0], raw["players"][0], raw["games"][0]
        app.update(match_type="Game", sport_id="LOL")
        player.update(sport_id="LOL", team_id=app["team_id"])
        game.update(sport_id="LOL", status="scheduled")
        ou = raw["over_under_lines"][0]["over_under"]
        ou.update(category="player_prop")
        ou["appearance_stat"].update(graded_by="high_score")
    else:
        raw = _pp(start, "over_or_under")

    def poll(body):
        assert markets.poll(con, platform, fetcher=lambda _: (200, json.dumps(body).encode()))["ok"]
        match.link_open_markets(con)
        return next(r for r in forecast.board(con)["rows"] if r["platform"] == platform)

    waiting = poll(raw)
    assert waiting["quote_only"]["stat"] == "kills" and waiting["quote_only"]["scope"] == "Maps 1-2"
    assert not waiting["forecast"] and not waiting["hold"]
    wrong = deepcopy(raw)
    if platform == "underdog":
        wrong["over_under_lines"][0]["over_under"]["appearance_stat"]["graded_by"] = "low_score"
    else:
        wrong["data"][0]["attributes"]["league_ppid"] = "Dota"
    assert "quote_only" not in poll(wrong)
    duplicate = deepcopy(raw)
    k = "over_under_lines" if platform == "underdog" else "data"
    duplicate[k] *= 2
    # The complete-response check now rejects an ambiguous publication before
    # parsing. No duplicate may replace the last verified market or create a quote.
    previous = list(con.execute("SELECT * FROM market_events ORDER BY rowid"))
    failed = markets.poll(con, platform, fetcher=lambda _: (200, json.dumps(duplicate).encode()))
    assert not failed["ok"] and "invalid market identity" in failed["error"]
    assert previous == list(con.execute("SELECT * FROM market_events ORDER BY rowid"))
    assert not any(r.get("quote_only") for r in forecast.board(con)["rows"] if r["platform"] == platform)
    assert "quote_only" in poll(raw)
    assert forecast.run(con, db)["saved"] >= 1
    shown = poll(raw)
    assert shown["forecast"] and "quote_only" not in shown
    current = dict(con.execute("SELECT * FROM lol_forecasts WHERE platform=?", (platform,)).fetchone())
    newrole = "Jungle" if current["role"] != "jungle" else "Bot"
    con.execute("UPDATE market_links SET role=? WHERE platform=?", (newrole, platform))
    def row():
        return next(r for r in forecast.board(con)["rows"] if r["platform"] == platform)
    pending = row()
    assert not pending["forecast"] and pending["quote_only"]["changed"]
    assert pending["hold"]["reason"] == forecast.INPUT_CHANGED_TEXT
    con.execute("UPDATE market_links SET opp_tid='wrong' WHERE platform=?", (platform,))
    assert "quote_only" not in row()
    con.execute("UPDATE market_links SET opp_tid=? WHERE platform=?", (current["opp_tid"], platform))
    con.execute("UPDATE market_state SET last_seen='2026-01-01' WHERE platform=?", (platform,))
    assert "quote_only" not in row()
    assert dict(con.execute("SELECT * FROM lol_forecasts WHERE platform=?", (platform,)).fetchone()) == current
