"""Offline Underdog offer -> scoped history -> receipt -> official game stats."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import sqlite3
from types import SimpleNamespace

import pytest

import dota_history
import dota_underdog
import every_track
import grade_every
import server
import workspace_dota as dota
import workspace_lol as league
import workspace_lol_fantasy as fantasy
import workspace_rechecks
from history_point import ud_esports
from tests.test_dota_cards import entry, snapshot, ud_records
from tests.test_dota_forecast_show import build_with, journal, loaded_index, show  # noqa: F401
from tests.test_dota_grades_on import OWNER, mv
from tests.test_workspace_dota_ud import SAMPLE_AT, isolated, one_line, sample  # noqa: F401


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY_WAIT", "1")
    monkeypatch.setenv("SCOUT_DOTA_CARD_DATA", "1")
    monkeypatch.setenv("SCOUT_DOTA_FORECAST_SHOW", "1")
    monkeypatch.setenv("SCOUT_EVERY_TRACK", "1")
    grade_every.reset()
    league.reset()
    yield
    league.reset()
    grade_every.reset()


def receipt(rec, snap, monkeypatch):
    sport = rec["sport"]
    adapter = dota if sport == "dota" else league
    monkeypatch.setattr(adapter, "snapshot", lambda *a: snap)
    # Match every_track.esport's personal research path. A fantasy score
    # without a native Dota forecast can be tracked but cannot fund a slip.
    shown = every_track.member_record(server, sport, rec, snap, personal=True)
    assert shown and shown["scout"]["ap"]
    if sport == "dota":
        assert shown["scout"]["units"] == 0 and shown["scout"]["no_stake"] == "unmatched_forecast"
        assert not shown["slip_ok"] and every_track.member_record(server, sport, rec, snap) is None
    else:
        assert shown["scout"]["units"] > 0
    sc, offer = shown["scout"], shown["offer"]
    leg = dict(sport=sport, book="underdog", row_id=offer["offer_id"], line=offer["line"],
               rev=offer["revision"], side=sc["side"], shown_p=sc["p_side"],
               shown_grade=sc["grade"], shown_units=sc["units"])
    args = ["dota"] if sport == "dota" else []
    raw = adapter.check_leg(server, leg, *args, datetime.now(timezone.utc))
    checked = every_track.esport(server, leg, raw)
    assert checked["ok"] and not checked["current"].get("no_result"), checked["problems"]
    fields = every_track.esport_fields(lambda: pytest.fail("No persisted model forecast"), leg, checked, {})
    assert fields["forecast_id"] == every_track.NO_ID and fields["payload"]["every"]["settles"]
    assert fields["payload"]["forecast_p"] is None
    watch = dict(sport=sport, ref=fields["settle_ref"], settle_key=fields["settle_key"], start_utc=fields["start_utc"])
    saved = dict(fields, platform="underdog")
    assert workspace_rechecks.same_leg(saved, watch)
    for changed in (dict(sport="nfl"), dict(platform="prizepicks"), dict(graded_by=None), dict(scope="map_1"),
                    dict(start_utc="2026-01-01T00:00:00Z"), dict(row_id="other"), dict(line=0),
                    dict(offer_event="other"), dict(offer_player="other"), dict(revision="changed")):
        assert not workspace_rechecks.same_leg(saved, dict(watch, ref=dict(watch["ref"], **changed)))
    return watch


def dota_board():
    kills, fp = rows = ud_records(fantasy_line="65.5")
    snap = snapshot(rows, entry())
    snap["feeds"]["underdog"] = {"state": "ok"}
    dota._history_points(rows, snap["feeds"], snap["histories"])
    snap["body"] = json.dumps(dict(sport="dota", records=rows, feeds=snap["feeds"])).encode()
    settle = dict(series_id=900, dltv_player_id=7, stat="kills", scope="maps_1_2", graded_by="high_score")
    estimates = {("underdog", kills["offer"]["offer_id"]): {"settle": settle}}
    grading = {fp["offer"]["offer_id"]: "high_score"}
    snap["fantasy_sources"] = dota._fantasy_sources(rows, estimates, grading)
    return rows, snap, estimates, grading


def test_dota_receipt_uses_its_own_two_maps_and_all_four_stats(monkeypatch):
    (_, fp), snap, _, _ = dota_board()
    assert fp["point_estimate"]["n"] == 12
    assert len(snap["fantasy_sources"]) == 1
    watch = receipt(fp, snap, monkeypatch)
    assert watch["ref"]["event"] == "dltv:series:900" and watch["ref"]["player"] == "dltv:player:7"
    assert watch["ref"]["stat"] == ud_esports.DOTA
    start = datetime.fromisoformat(watch["start_utc"])
    rows = dict(series=[dict(series_id=900, status="finished", started_at=start, score1=2, score2=1, best_of=3)],
                games=[dict(series_id=900, map_id=i, number=i, winner_team_id=1 if i != 2 else 2) for i in (1, 2, 3)],
                game_players=[dict(map_id=i, player_id=7, kills=5 if i != 3 else 77, deaths=2, assists=9, last_hits=201)
                              for i in (1, 2, 3)])

    def settle(w=watch):
        return dota.settle([w], now=start + timedelta(hours=4), source=SimpleNamespace(table=rows.get))

    result = settle()[watch["settle_key"]]
    assert result["actual"] == 70.04 and result["source"] == "dota-dltv"
    assert result["result"] == every_track.leg_result(70.04, watch["ref"]["side"], 65.5)
    rows["game_players"][0].update(kills=4, last_hits=124)
    assert settle()[watch["settle_key"]]["result"] == "void"  # exactly 65.50
    rows["game_players"][0].update(kills=5, last_hits=201)
    rows["series"][0]["started_at"] = start + timedelta(hours=37)
    assert settle()[watch["settle_key"]]["result"] == "void"
    rows["series"][0]["started_at"] = start
    for fields in (dict(platform="prizepicks"), dict(sport="lol"), dict(graded_by=None), dict(line=65.1)):
        assert not settle(dict(watch, ref=dict(watch["ref"], **fields)))
    rows["game_players"][1]["last_hits"] = None
    assert not settle()
    rows["game_players"][1]["last_hits"] = 0
    assert settle()[watch["settle_key"]]["actual"] == 66.02
    rows["game_players"].append(rows["game_players"][1])
    assert not settle()
    rows["game_players"].pop()
    rows["games"].pop(1)
    assert not settle()


def test_dota_same_name_or_another_sports_feed_cannot_supply_identity():
    rows, snap, estimates, grading = dota_board()
    assert not dota._fantasy_sources(rows, estimates, {})
    assert not dota._fantasy_sources(rows, {}, grading)
    for field, key, changed in [("player", "source_id", "8"), ("event", "id", "other"), ("player", "team", "other"),
                                ("player", "id", "other"), ("event", "start_utc", "2033-01-01T00:00:00Z")]:
        wrong = deepcopy(rows)
        wrong[0][field][key] = changed
        assert not dota._fantasy_sources(wrong, estimates, grading)
    assert not dota_history.is_ud_fantasy(dict(rows[1], sport="lol"))
    body = one_line()
    for key in ("players", "games", "appearances", "over_under_lines"):
        wrong = deepcopy(body)
        wrong[key][0]["sport_id"] = "LOL"
        assert not dota_underdog.parse(wrong, datetime.now(timezone.utc).timestamp())
    alt = deepcopy(rows[0])
    alt["offer"]["offer_id"] = "alternative"
    estimates["underdog", "alternative"] = dict(settle=dict(next(iter(estimates.values()))["settle"], series_id=992))
    assert not dota._fantasy_sources([*rows, alt], estimates, grading)


@pytest.mark.parametrize("revoke", range(4))
def test_dota_fantasy_without_own_kills_needs_four_live_aliases(tmp_path, monkeypatch, revoke):
    import dota_identity
    monkeypatch.setenv("DOTA_FORECAST_DIR", str(tmp_path / 'proofs #2'))
    (ud, fantasy), _, _, grading = dota_board()
    pp = deepcopy(ud)
    pp["offer"].update(platform="prizepicks", offer_id="pp-kills")
    pp["event"].update(id="pp-213353", id_kind="prizepicks")
    pp["player"].update(id="pp-150790")
    pp["market"].update(period="MAPS 1-2")
    start = pp["event"]["start_utc"]
    receipt = dict(series_id=900, dltv_player_id=7, stat="kills", scope="maps_1_2", start_utc=start)
    estimates = {("prizepicks", "pp-kills"): dict(forecast_id="native", settle=receipt)}

    def lookup(*others):
        return dota._fantasy_sources([fantasy, pp, *others], estimates, grading)

    assert not lookup() and not dota_history.alias_store_path().exists()
    ids = [("underdog", "player", "P1", 7), ("underdog", "event", "7", 900),
           ("prizepicks", "player", "150790", 7), ("prizepicks", "event", "213353", 900)]
    con = dota_identity.aliases_db()
    try:
        for alias in ids:
            assert not lookup()
            dota_identity.add_event(con, *alias, "proven", {})
        saved = deepcopy((fantasy, pp, estimates))
        result = lookup()["underdog", fantasy["offer"]["offer_id"]]
        assert ud_esports.ids(result) == ("900", "7")
        assert ud_esports.binds(fantasy, result) and not ud_esports.binds(pp, result)
        assert (fantasy, pp, estimates) == saved
        assert con.execute('SELECT count(*) FROM alias_events').fetchone()[0] == 4

        # A present but unsupported UD kills offer, even if withdrawn or
        # ambiguous, must not be replaced by a different book's evidence.
        assert not lookup(ud)
        for obj, field, changed in (
                (pp, "stale", True), (fantasy, "stale", True),
                (pp["player"], "id", "pp-999"), (fantasy["player"], "id", "ud-another"),
                (pp["player"], "source_id", "8"), (fantasy["player"], "source_id", "8"),
                (pp["event"], "id_kind", "underdog"), (fantasy["player"], "team", "another team"),
                (pp["event"], "teams", ["Team", "Team"]), (pp["player"], "opponent", "another team"),
                (pp["event"], "status", "live"), (fantasy["event"], "id", "ud-other"),
                (pp["event"], "start_utc", "2033-02-01T00:00:00Z"),
                (receipt, "start_utc", "2033-02-01T00:00:00Z"),
                (receipt, "series_id", 901), (receipt, "dltv_player_id", 8),
                (receipt, "scope", "maps_1"), (receipt, "stat", "assists")):
            original = dict(obj)
            obj[field] = changed
            assert not lookup()
            obj.clear()
            obj.update(original)
        later = "2033-02-01T01:00:00+00:00"
        pp["event"]["start_utc"] = fantasy["event"]["start_utc"] = later
        assert not lookup()  # stale forecast from before the reschedule
        receipt["start_utc"] = later
        assert next(iter(lookup().values()))["start_utc"] == later
        duplicate = deepcopy(pp)
        duplicate["event"]["id"] = "pp-999"
        assert not lookup(duplicate)
        dota_identity.add_event(con, *ids[revoke], "revoked" if revoke % 2 else "conflict", {})
        assert not lookup()
    finally:
        con.close()


def test_archived_dota_replay_and_explicit_unsupported_terms():
    body = sample()
    parsed = dota_underdog.parse(body, SAMPLE_AT.timestamp())
    assert len(parsed) == 212 and sum(r["stat"] == ud_esports.DOTA for r in parsed) == 105
    fp = one_line(stat=("fantasy_points_on_games_1_2", "Fantasy Points in Games 1+2"))
    fp["over_under_lines"][0]["over_under"]["appearance_stat"]["graded_by"] = "low_score"
    assert not dota_underdog.parse(fp, SAMPLE_AT.timestamp())


def test_dota_worker_identity_comes_through_the_board_only_with_the_own_original_grading(show, monkeypatch):
    """Native quote -> real fixture worker journal -> DLTV companion -> immutable fantasy watch."""
    monkeypatch.setenv(OWNER, mv())
    body = deepcopy(show["body"])
    line = deepcopy(body["over_under_lines"][0])
    line.update(id="L8", stat_value="65.5")
    line["over_under"]["id"] = "OU8"
    stat = line["over_under"]["appearance_stat"]
    stat.update(stat="fantasy_points_on_games_1_2", display_stat="Fantasy Points in Games 1+2")
    body["over_under_lines"].append(line)
    hist = entry()
    hist.update(id=11, rows=[(*r[:19], 11, r[20]) for r in hist["rows"]])
    monkeypatch.setattr(dota, "_ud_saved", lambda *a: ({"11": hist}, False))
    index = loaded_index(show)
    build_with(monkeypatch, body, index)
    assert not dota._SNAP.get("fantasy_sources")
    stat["graded_by"] = "high_score"
    board = build_with(monkeypatch, body, index)
    fp, = [r for r in board["records"] if r["market"]["stat"] == ud_esports.DOTA]
    assert "dota_estimate" not in fp and "fantasy_sources" not in board
    watch = receipt(fp, dota._SNAP, monkeypatch)
    assert ud_esports.ids(watch["ref"]) == ("900", "11")
    assert watch["ref"]["line"] == 65.5 and watch["ref"]["stat"] == ud_esports.DOTA


PID, TEAM, OPP, SID = "lol:player:000007", "lol:team:000101", "lol:team:000102", "lol:series:000900"


def add_final(con, sid, at, bo=3, wins=2, losses=1):
    con.execute("INSERT INTO c_series VALUES(?, 'complete', ?, ?, ?, ?, ?, 0, 0, ?)",
                (sid, bo, TEAM, OPP, wins, losses, at))
    for n in range(1, wins + losses + 1):
        gid = f"{sid}-{n}"
        con.execute("INSERT INTO c_games VALUES (?, ?, ?, ?, 0, 0, 10, '')", (gid, sid, n, at))
        con.execute("INSERT INTO c_player_games VALUES (?, ?, ?, ?, ?, ?, ?, 5, 2, 9, 201, 'Ahri')",
                    (gid, sid, n, PID, TEAM, OPP, at))
    con.commit()


@pytest.fixture
def lol_data(monkeypatch, tmp_path):
    now = datetime.now(timezone.utc)
    start = (now + timedelta(hours=2)).isoformat()
    con = sqlite3.connect(tmp_path / "lol.db")
    con.row_factory = sqlite3.Row
    con.executescript("""
        CREATE TABLE meta(k, v);
        CREATE TABLE entities(eid, label);
        CREATE TABLE c_series(sid, status, best_of, team1, team2, score1, score2, ff, nullified, first_game_utc);
        CREATE TABLE c_games(gid, sid, game_n, start_utc, remake, ff, n_players, flags);
        CREATE TABLE c_player_games(gid, sid, game_n, pid, tid, opp_tid, start_utc, kills, deaths, assists, cs, champion);
    """)
    con.execute("INSERT INTO entities VALUES (?, 'Other team')", (OPP,))
    for n in range(1, 6):
        add_final(con, f"lol:series:00000{n}", (now - timedelta(days=n)).isoformat())
    add_final(con, "lol:series:000100", (now - timedelta(days=8)).isoformat(), losses=0)
    stamp = now.isoformat()
    row = dict(platform="underdog", market_key="offer", player="Example", team="Team", opponent="Other team",
               competition="Test league", stat="fantasy_points", stat_label="Fantasy Points on Maps 1+2+3",
               market_type="single", odds_type="balanced", line=92.5, line_id="line", scope="Maps 1-3",
               series_start=start, quote_seen_at=stamp, quote_checked_at=stamp, best_of=5,
               sides={"higher": {"status": "active", "payout_multiplier": "1.0"}},
               ud_fantasy={"tid": TEAM, "posted": start}, link=dict(status="matched", pid=PID, sid=SID))
    board = dict(rows=[row], at=stamp, forecasts_at=stamp)
    (tmp_path / "board.json").write_text(json.dumps(board), encoding="utf-8")
    monkeypatch.setattr(server, "LOL_CENTER", tmp_path)
    monkeypatch.setattr(server, "_LOL_MEMBER", dict(server._LOL_MEMBER, mtime=None, body=None))
    yield con, row, board, now
    con.close()


@pytest.mark.parametrize("scope,label,period,bo,count,expected", [
    ("Map 1", "Fantasy Points on Map 1", "map1", 1, 1, 35.02),
    ("Maps 1-2", "Fantasy Points on Maps 1+2", "maps12", 3, 2, 70.04),
])
def test_lol_shorter_period_card_receipt_and_exact_game_result(lol_data, monkeypatch, scope, label, period, bo, count, expected):
    con, row, board, _ = lol_data
    row.update(scope=scope, stat_label=label, best_of=bo, line=expected - 2.5)
    (server.LOL_CENTER / "board.json").write_text(json.dumps(board), encoding="utf-8")
    st, body = league._build(server)
    assert st == 200 and SID.encode() not in body and PID.encode() not in body
    rec, = json.loads(body)["records"]
    assert rec["market"]["period"] == period and rec["research_only"] and not rec["slip_ok"]
    assert rec["point_estimate"]["projection"] == expected
    assert rec["offer"]["over"]["offered"] and not rec["offer"]["under"]["offered"]
    _, doc = league.line_doc(server, "underdog", rec["offer"]["offer_id"])
    assert all(r["values"] == [35.02] * count for r in doc["history"]["series"])
    watch = receipt(rec, league._SNAP, monkeypatch)
    assert watch["ref"]["scope"] == ("maps_1" if count == 1 else "maps_1_2")
    wrong = dict(watch["ref"], scope="maps_1_2_3")
    assert not ud_esports.binds(rec, wrong)
    add_final(con, SID, row["series_start"], bo=bo, wins=bo // 2 + 1, losses=bo // 2)
    con.execute("UPDATE c_player_games SET kills=90 WHERE sid=? AND game_n>?", (SID, count))
    con.commit()
    assert league.settle(server, [watch])[watch["settle_key"]]["actual"] == expected
    assert not league.settle(server, [dict(watch, ref=wrong)])
    con.execute("DELETE FROM c_games WHERE sid=? AND game_n=?", (SID, count))
    con.commit()
    assert not league.settle(server, [watch])


def test_lol_fantasy_without_verified_player_history_stays_research_only(lol_data):
    con, row, _, _ = lol_data
    con.execute("UPDATE c_games SET n_players=9")
    con.commit()
    _, body = league._build(server)
    rec, = json.loads(body)["records"]
    assert rec["research_only"] and not rec["slip_ok"] and "point_estimate" not in rec
    assert rec["scout"]["projection"] is None and rec["scout"]["grade"] is None
    _, doc = league.line_doc(server, "underdog", rec["offer"]["offer_id"])
    assert not doc["history"]["series"]


def test_lol_prices_only_reach_verified_current_card(lol_data):
    _, row, board, now = lol_data
    board["feeds"] = {"underdog": now.isoformat()}
    row["price_ladder"] = [dict(platform="underdog", line_type="alternate", line=80.5, over=True,
                                under=False, over_multiplier=.95, seen_at=now.isoformat(), grade="untrusted",
                                offer_id="no", expires_at=(now + timedelta(minutes=5)).isoformat())]
    (server.LOL_CENTER / "board.json").write_text(json.dumps(board), encoding="utf-8")
    _, body = league._build(server)
    rec, = json.loads(body)["records"]
    rid = rec["offer"]["offer_id"]
    assert "price_ladder" not in rec
    _, doc = league.line_doc(server, "underdog", rid)
    [price] = doc["price_ladder"]
    assert "grade" not in price and "offer_id" not in price
    assert price["line"] == 80.5 and not price["under"]
    stale = dict(league._SNAP, feeds={"underdog": {"state": "stale"}})
    assert "price_ladder" not in league.line_doc(server, "underdog", rid, stale)[1]


def test_lol_offer_board_history_receipt_and_settlement(lol_data, monkeypatch):
    con, row, _, _ = lol_data
    st, body = league._build(server)
    assert st == 200
    rec, = json.loads(body)["records"]
    assert SID.encode() not in body and PID.encode() not in body and TEAM.encode() not in body
    assert rec["point_estimate"]["projection"] == 105.06 and rec["point_estimate"]["n"] == 5
    assert rec["offer"]["over"]["offered"] and not rec["offer"]["under"]["offered"]
    assert not rec["slip_ok"] and rec["market"]["period"] == "maps13"
    _, doc = league.line_doc(server, "underdog", rec["offer"]["offer_id"])
    assert doc["forecast"] is None and doc["history"]["series"][0]["values"] == [35.02] * 3
    watch = receipt(rec, league._SNAP, monkeypatch)
    assert watch["ref"]["event"] == SID and watch["ref"]["player"] == PID
    assert not league.settle(server, [watch])
    add_final(con, SID, row["series_start"], bo=5, wins=3, losses=1)
    result = league.settle(server, [watch])[watch["settle_key"]]
    assert result["actual"] == 105.06 and result["source"] == "LoL final games"
    assert result["result"] == every_track.leg_result(105.06, watch["ref"]["side"], 92.5)
    for fields in (dict(sport="dota"), dict(team=OPP), dict(best_of=3), dict(platform="prizepicks"), dict(line=99)):
        assert not league.settle(server, [dict(watch, ref=dict(watch["ref"], **fields))])
    con.execute("UPDATE c_player_games SET kills=1, cs=173 WHERE sid=? AND game_n=2", (SID,))
    con.commit()
    assert league.settle(server, [watch])[watch["settle_key"]]["result"] == "void"  # exactly 92.50
    con.execute("UPDATE c_player_games SET cs=NULL WHERE sid=? AND game_n=2", (SID,))
    con.commit()
    assert not league.settle(server, [watch])
    con.execute("UPDATE c_player_games SET cs=201 WHERE sid=? AND game_n=2", (SID,))
    con.execute("DELETE FROM c_games WHERE sid=? AND game_n=2", (SID,))
    con.commit()
    assert not league.settle(server, [watch])


def test_lol_blocks_cross_sport_and_stale_or_unknown_offers(lol_data):
    _, row, board, now = lol_data
    for change in (dict(sport="dota"), dict(platform="prizepicks"), dict(stat="kills"), dict(scope="Maps 1-2"),
                   dict(ud_fantasy={}), dict(ud_fantasy=True), dict(hold="unconfirmed"), dict(link={"status": "unknown"}),
                   dict(quote_checked_at=(now - timedelta(hours=2)).isoformat()), dict(best_of=1)):
        assert not fantasy.candidate(server, dict(row, **change), "key", board, now.timestamp())
    row["link"]["pid"] = "dltv:player:7"
    ref = ud_esports.source("lol", SID, row["link"]["pid"], row["series_start"])
    ref.update(row_id="offer", line=92.5, posted=row["series_start"], team=TEAM, best_of=5,
               revision="rev", offer_event="event", offer_player="player")
    assert not ud_esports.valid(ref, "lol")
    assert ud_esports.valid(dict(ref, player=PID), "lol")


def test_lol_verified_absence_forfeit_and_reschedule(lol_data, monkeypatch):
    con, row, _, _ = lol_data
    _, body = league._build(server)
    watch = receipt(json.loads(body)["records"][0], league._SNAP, monkeypatch)
    start = datetime.fromisoformat(row["series_start"])
    add_final(con, SID, (start + timedelta(hours=37)).isoformat(), bo=5, wins=3, losses=0)
    assert league.settle(server, [watch])[watch["settle_key"]]["result"] == "void"
    con.execute("UPDATE c_series SET first_game_utc=?,ff=1 WHERE sid=?", (start.isoformat(), SID))
    con.commit()
    assert league.settle(server, [watch])[watch["settle_key"]]["result"] == "void"
    con.execute("UPDATE c_series SET ff=0 WHERE sid=?", (SID,))
    con.execute("DELETE FROM c_player_games WHERE sid=? AND game_n=1", (SID,))
    con.execute("UPDATE c_games SET n_players=9 WHERE sid=? AND game_n=1", (SID,))
    con.commit()
    assert not league.settle(server, [watch])
    con.execute("UPDATE c_games SET n_players=10 WHERE sid=? AND game_n=1", (SID,))
    con.commit()
    assert league.settle(server, [watch])[watch["settle_key"]]["result"] == "void"


def test_lol_read_does_not_invent_a_third_game_or_zeroes(lol_data):
    con, row, _, now = lol_data
    def history(bo=3):
        return fantasy.history(con, PID, SID, bo, now.timestamp(), lambda _: "Team")[0]
    assert history()[-1]["value"] == 70.04 and len(history(5)) == 5
    con.execute("UPDATE c_games SET n_players=9 WHERE sid='lol:series:000001'")
    con.execute("UPDATE c_games SET remake=1 WHERE sid='lol:series:000002'")
    con.execute("UPDATE c_player_games SET kills=NULL WHERE sid='lol:series:000003'")
    con.execute("UPDATE c_games SET game_n=1 WHERE sid='lol:series:000004'")
    con.execute("UPDATE c_player_games SET tid=? WHERE sid='lol:series:000005'", (OPP,))
    assert not history(5)
    assert len(history()) == 1


@pytest.mark.parametrize("change", ["sid='other'", "game_n=4", "gid='unrelated'"])
def test_lol_conflicting_game_is_not_proof_of_an_absence(lol_data, monkeypatch, change):
    con, row, _, _ = lol_data
    _, body = league._build(server)
    watch = receipt(json.loads(body)["records"][0], league._SNAP, monkeypatch)
    add_final(con, SID, row["series_start"], bo=5, wins=3, losses=1)
    con.execute(f"UPDATE c_player_games SET {change} WHERE sid=? AND game_n=2", (SID,))
    con.commit()
    assert not league.settle(server, [watch])


def test_lol_scoreboard_teams_need_to_match_but_can_switch_sides_or_merge(lol_data, monkeypatch):
    con, row, _, now = lol_data
    _, body = league._build(server)
    watch = receipt(json.loads(body)["records"][0], league._SNAP, monkeypatch)
    add_final(con, SID, row["series_start"], bo=5, wins=3, losses=1)
    con.execute("ALTER TABLE c_games ADD COLUMN team1")
    con.execute("ALTER TABLE c_games ADD COLUMN team2")
    con.execute("UPDATE c_games SET team1=?, team2=?", (TEAM, OPP))
    con.execute("UPDATE c_games SET team1=?, team2='team_before_rename' WHERE game_n=2", (OPP,))
    con.commit()

    def history():
        return fantasy.history(con, PID, SID, 5, now.timestamp(), lambda _: 'Team', canonical=league._canonical)[0]

    assert not league.settle(server, [watch]) and not history()
    assert not league.series_values(league.read_series(con, [PID])[PID], "kills", "Maps 1-2")
    assert len(league.series_values(league.read_series(con, [PID])[PID], "kills", "Map 1")) == 6
    con.execute("INSERT INTO meta VALUES('merged:team_before_rename', ?)", (json.dumps(TEAM),))
    con.commit()
    assert league.settle(server, [watch])[watch["settle_key"]]["actual"] == 105.06
    assert len(history()) == 5
    assert len(league.series_values(league.read_series(con, [PID])[PID], "kills", "Maps 1-2")) == 6
    con.execute("UPDATE c_series SET team1='team_before_rename' WHERE sid=?", (SID,))
    con.execute("UPDATE c_player_games SET tid='team_before_rename' WHERE sid=?", (SID,))
    con.execute("UPDATE c_games SET team1='team_before_rename' WHERE sid=? AND team1=?", (SID, TEAM))
    con.commit()
    assert league.settle(server, [watch])[watch["settle_key"]]["actual"] == 105.06
    con.execute("DELETE FROM c_player_games WHERE sid=? AND game_n=1", (SID,))
    con.execute("UPDATE c_player_games SET tid='other' WHERE sid=? AND game_n=2", (SID,))
    con.commit()
    assert not league.settle(server, [watch])


@pytest.mark.parametrize("fault", ["missing_2", "moved", "substitute", "repeated", "nullified", "own", "future"])
def test_lol_count_history_uses_the_exact_three_played_slots(lol_data, fault):
    con, _, _, now = lol_data
    sid = "lol:series:000001"
    def values(scope, bo=3):
        records = league.read_series(con, [PID])[PID]
        return [r["value"] for r in league.series_values(records, "kills", scope, bo)]

    assert values("Maps 1-3") == [15] * 5 + [10]
    assert values("Maps 1-3", 5) == [15] * 5
    if fault == "missing_2":
        con.execute("DELETE FROM c_player_games WHERE sid=? AND game_n=2", (sid,))
    elif fault == "moved":
        con.execute("UPDATE c_games SET sid='other' WHERE sid=? AND game_n=2", (sid,))
    elif fault == "substitute":
        con.execute("UPDATE c_player_games SET pid='sub' WHERE sid=? AND game_n=3", (sid,))
    elif fault == "repeated":
        con.execute("INSERT INTO c_games SELECT 'other_id',sid,game_n,start_utc,remake,ff,n_players,flags FROM c_games "
                    "WHERE sid=? AND game_n=2", (sid,))
        con.execute("INSERT INTO c_player_games SELECT 'other_id',sid,game_n,pid,tid,opp_tid,start_utc,50,2,9,201,champion "
                    "FROM c_player_games WHERE sid=? AND game_n=2", (sid,))
    elif fault == "nullified":
        con.execute("UPDATE c_series SET nullified=1 WHERE sid=?", (sid,))
    elif fault == "own":
        con.execute("UPDATE c_player_games SET opp_tid=tid WHERE sid=? AND game_n=2", (sid,))
    elif fault == "future":
        con.execute("UPDATE c_series SET first_game_utc=? WHERE sid=?", ((now + timedelta(hours=1)).isoformat(), sid))
    assert values("Maps 1-3") == [15] * 4 + [10]
    assert values("Maps 1-2") == [10] * (6 if fault == "substitute" else 5)
    assert values("Map 1") == [5] * (5 if fault in ("nullified", "future") else 6)
    # A missing game from a longer series cannot turn it into a best-of-three sweep.
    con.execute("UPDATE c_series SET best_of=5 WHERE score2=0")
    assert values("Maps 1-3") == [15] * 4


def _pending_count(row, board, platform="underdog"):
    row.pop("ud_fantasy")
    row.update(stat="kills", stat_label="Kills on Maps 1+2", scope="Maps 1-2", line=8.5, best_of=3,
               platform=platform, role="Mid",
               quote_only=dict(sport="lol", stat="kills", scope="Maps 1-2", posted=row["series_start"], changed=True),
               hold={"v": "lnk-1", "reason": "The market or lineup changed. Waiting for a matching forecast."})
    board["feeds"] = {platform: row["quote_checked_at"]}
    if platform == "prizepicks":
        row.update(odds_type="standard", stat_label="MAPS 1-2 Kills",
                   sides={"higher": {"offered": True}, "lower": {"offered": True}})


@pytest.mark.parametrize("platform", ["underdog", "prizepicks"])
def test_lol_current_research_quote_never_enters_a_slip_or_receipt(lol_data, monkeypatch, platform):
    _, row, board, now = lol_data
    _pending_count(row, board, platform)
    (server.LOL_CENTER / "board.json").write_text(json.dumps(board), encoding="utf-8")
    status, body = league._build(server)
    assert status == 200 and SID.encode() not in body and PID.encode() not in body
    rec, = json.loads(body)["records"]
    assert rec["inventory_only"] and rec["research_only"] and rec["view_only"] and not rec["slip_ok"]
    assert rec["market"]["period"] == "maps12" and rec["offer"]["line"] == 8.5
    assert rec["offer"]["over"]["offered"] and rec["offer"]["under"]["offered"] == (platform == "prizepicks")
    assert grade_every.closed(rec, now.timestamp())
    assert all(rec["scout"][k] is None for k in ("model_version", "grade", "side", "p_over", "p_under", "projection", "units"))
    assert rec["history"]["l10"]["n"] == 6
    snap = league._SNAP
    monkeypatch.setattr(league, "snapshot", lambda _: snap)
    rid = rec["offer"]["offer_id"]
    _, doc = league.line_doc(server, platform, rid)
    assert not doc["forecast"] and doc["history"]["series"][0]["value"] == 10
    assert not doc.get("grade_inputs") and not doc.get("line_vs_usual")
    shown = every_track.member_record(server, "lol", rec, snap)
    assert not shown or (not shown["scout"].get("ap") and not shown["scout"].get("grade"))
    leg = dict(sport="lol", book=platform, row_id=rid, side="over", line=8.5, rev=rec["offer"]["revision"])
    raw = league.check_leg(server, leg, now)
    checked = every_track.esport(server, leg, raw)
    assert not checked["ok"] and not checked.get("_settle")
    assert checked["problems"][0]["code"] == "not_gradable"
    monkeypatch.setattr(league.esports_stale, "clock", lambda: rec["inventory_until"] + 1)
    assert league.line_doc(server, platform, rid, snap)[0] == 404
    assert not json.loads(league._build(server)[1])["records"]


@pytest.mark.parametrize("fault", ["promo", "wrong_sport", "wrong_scope", "cycle", "future", "old", "held", "line", "sides", "clock"])
def test_lol_source_only_counts_fail_closed(lol_data, fault):
    _, row, board, now = lol_data
    _pending_count(row, board)
    get = lambda: league._inventory(server, row, "key", board, now.timestamp())
    assert get()
    if fault == "promo":
        row["odds_type"] = "promo"
    if fault == "wrong_sport":
        row["quote_only"]["sport"] = "dota"
    if fault == "wrong_scope":
        row["scope"] = "Map 1"
    if fault == "cycle":
        board["forecasts_at"] = None
    if fault == "future":
        board["forecasts_at"] = (now + timedelta(minutes=10)).isoformat()
    if fault == "old":
        board["feeds"]["underdog"] = row["quote_checked_at"] = (now - timedelta(minutes=16)).isoformat()
    if fault == "held":
        row["hold"]["v"] = "lav-1"
    if fault == "line":
        row["line"] = float("nan")
    if fault == "sides":
        row["sides"]["higher"]["status"] = "suspended"
    if fault == "clock":
        row["quote_only"]["posted"] = (now - timedelta(seconds=1)).isoformat()
    assert get() is None
