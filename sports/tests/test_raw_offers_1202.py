"""rc-1 raw offer capture (sports/raw_offers.py): evidence only, off by default, change-only, capped, never in the way."""
import json
import sqlite3
import time
import types
from copy import deepcopy

import pytest

from sports import adapters, cache, raw_offers, store, web, worker
from sports.tests import helpers as h
from sports.tests.conftest import fixture

T1, T2 = "2026-12-02T10:00:00Z", "2026-12-02T10:03:00Z"


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.delenv("SPORTS_RAW_OFFER_CAPTURE", raising=False)
    for k in ("SPORTS_RAW_OFFER_DAY_MB", "SPORTS_RAW_OFFER_MAX_MB", "SPORTS_RAW_OFFER_FREE_MB",
              "SPORTS_RAW_OFFER_RESERVE_MB"):
        monkeypatch.delenv(k, raising=False)
    raw_offers.reset_headroom()
    monkeypatch.setattr(raw_offers, "store_headroom", lambda: (True, None))   # rc-1c: own tests below
    monkeypatch.setenv("SPORTS_RAW_OFFER_DIR", str(tmp_path / "raw_offers"))
    import shutil
    monkeypatch.setattr(shutil, "disk_usage", lambda p: types.SimpleNamespace(total=1e12, used=0, free=1e12))


def base(tmp_path):
    return tmp_path / "raw_offers"


def pp_body():
    """The NBA fixture plus a Fantasy Score projection (its own projection_type, as PrizePicks lists it) and a combo."""
    b = deepcopy(fixture("pp_nba.json"))
    p0 = b["data"][0]
    fs = deepcopy(p0)
    fs["id"] = "99000001"
    fs["attributes"].update(stat_type="Fantasy Score", stat_display_name="Fantasy Score", projection_type="Fantasy Score",
                            odds_type="standard", line_score=44.5)
    fs["relationships"]["projection_type"] = {"data": {"type": "projection_type", "id": "77"}}
    b["included"].append({"type": "projection_type", "id": "77", "attributes": {"name": "Fantasy Score"}})
    combo = deepcopy(p0)
    combo["id"] = "99000002"
    combo["relationships"]["new_player"] = {"data": {"type": "new_player", "id": "combo1"}}
    b["included"].append({"type": "new_player", "id": "combo1",
                          "attributes": {"combo": True, "display_name": "A + B", "team": "NYK"}})
    b["data"] += [fs, combo]
    return b


def rows(tmp_path, day="2026-12-02"):
    con = sqlite3.connect(str(raw_offers.day_path(day, base(tmp_path))))
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute("SELECT * FROM offers ORDER BY id")]
    finally:
        con.close()


# ---------------------------------------------------------------------------------------------- switch off / on
def _ingest(monkeypatch, pp, ud):
    con = store.connect()
    monkeypatch.setattr(worker, "build_resolver", lambda c, lg, at, out: h.resolver())
    monkeypatch.setattr(worker, "_check_budget", lambda: None)
    monkeypatch.setattr(cache, "fetch", lambda name, key, ttl, fn, refresh=False: deepcopy(pp if "prizepicks" in name
                                                                                             else ud))
    try:
        out = worker.ingest_league(con, "nba", sources=("pp", "ud"))
        offers = sorted((o.offer_id, o.line, o.stat, o.source_stat) for _, o in store.offers(con, league="nba"))
        quarantine = store.quarantine_counts(con)
    finally:
        con.close()
    out.pop("observed_at")
    return out, offers, quarantine


def test_switch_off_writes_nothing_and_poll_output_is_identical(monkeypatch, tmp_path):
    pp, ud = pp_body(), fixture("ud_nba.json")
    off = _ingest(monkeypatch, pp, ud)
    assert not base(tmp_path).exists()                          # off: no folder, no file
    assert raw_offers.hook("prizepicks", "nba", pp, T1) is None
    assert not base(tmp_path).exists()
    for f in list(tmp_path.glob("canonical.db*")):              # a fresh store for the second run
        f.unlink()
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    on = _ingest(monkeypatch, pp, ud)
    assert on == off                                            # canonical offers, quarantine and the poll's answer
    got = rows(tmp_path, raw_offers.days(base(tmp_path))[0]["day"])
    assert {r["platform"] for r in got} == {"prizepicks", "underdog"}
    assert sum(r["platform"] == "prizepicks" for r in got) == len(pp["data"])
    assert sum(r["platform"] == "underdog" for r in got) == len(ud["over_under_lines"])


def test_quarantined_fantasy_score_and_combo_are_captured_with_their_labels(monkeypatch, tmp_path):
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    body = pp_body()
    b = adapters.pp_offers(body, {"key": "nba", "family": "basketball"}, T1, h.resolver())
    q = {x["source_key"]: x for x in b.quarantine}
    assert q["99000001"]["reason"] == "multi_player_or_non_single_stat"
    assert q["99000001"]["payload"] == {"projection_type": "Fantasy Score"}      # all the canonical store keeps
    res = raw_offers.hook("prizepicks", "nba", body, T1)
    assert res["new"] == len(body["data"]) and res["unchanged"] == 0
    got = {r["offer_id"]: r for r in rows(tmp_path)}
    fs = got["pp:99000001"]
    assert (fs["stat_label"], fs["projection_type"], fs["line"], fs["player_name"], fs["team"]) == (
        "Fantasy Score", "Fantasy Score", 44.5, "Karl-Anthony Towns", "NYK")
    assert fs["start_at"] and fs["event_id"] and fs["source_updated_at"] and fs["board_time"]
    assert fs["captured_at"] == T1 and fs["change"] == "new" and fs["variant"] == "standard"
    assert json.loads(got["pp:99000002"]["flags"])["combo"] is True
    unmapped = [r for r in got.values() if r["stat_label"] == "Points (Combo)"]   # Single Stat, matches no market
    assert unmapped and unmapped[0]["projection_type"] == "Single Stat"
    demon = got["pp:16031168"]
    assert (demon["variant"], demon["sides"], demon["wager_raw"]) == ("demon", "over", "over")


def test_underdog_rows_keep_sides_variant_and_prices(monkeypatch, tmp_path):
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    body = deepcopy(fixture("ud_nba.json"))
    ln = body["over_under_lines"][0]
    ln["options"] = ln["options"][:1]                                             # higher only
    raw_offers.hook("underdog", "nba", body, T1)
    got = {r["offer_id"]: r for r in rows(tmp_path)}
    r = got[f"ud:{ln['id']}"]
    assert (r["variant"], r["sides"], r["stat_label"], r["stat_display"], r["projection_type"]) == (
        "one_sided", "over", "points", "Points", "player_prop")
    assert r["player_name"] == "Karl-Anthony Towns" and r["team"] == "NYK" and r["opponent"] == "BOS"
    assert json.loads(r["flags"])["options"]["higher"]["payout_multiplier"] == "0.9"
    assert len(got) == len(body["over_under_lines"])


# --------------------------------------------------------------------------------------------------- change-only
def test_rows_are_change_only_and_append_only(monkeypatch, tmp_path):
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    body = pp_body()
    n = len(body["data"])
    assert raw_offers.hook("prizepicks", "nba", body, T1)["new"] == n
    again = raw_offers.hook("prizepicks", "nba", body, T2)
    assert (again["new"], again["changed"], again["unchanged"]) == (0, 0, n)
    body["data"][0]["attributes"]["line_score"] = 52.5                           # a line move
    body["data"][1]["attributes"]["odds_type"] = "goblin"                        # a variant change
    body["data"][2]["attributes"]["updated_at"] = "2026-12-02T09:59:00Z"         # not a change key
    moved = raw_offers.hook("prizepicks", "nba", body, T2)
    assert (moved["new"], moved["changed"], moved["unchanged"]) == (0, 2, n - 2)
    got = rows(tmp_path)
    assert len(got) == n + 2 and [r["change"] for r in got[-2:]] == ["changed", "changed"]
    con = sqlite3.connect(str(raw_offers.day_path("2026-12-02", base(tmp_path))))
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        con.execute("UPDATE offers SET line = 1")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        con.execute("DELETE FROM offers")
    con.close()


def test_live_start_drift_is_not_a_change_but_a_pre_game_start_move_is(monkeypatch, tmp_path):
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    body = pp_body()
    body["data"][0]["attributes"].update(status="in_game", in_game=True)
    raw_offers.hook("prizepicks", "nba", body, T1)
    body["data"][0]["attributes"]["start_time"] = "2026-12-02T10:01:00.000-05:00"   # live start rolls forward
    body["data"][1]["attributes"]["start_time"] = "2026-12-03T19:30:00.000-05:00"   # a rescheduled pre-game line
    res = raw_offers.hook("prizepicks", "nba", body, T2)
    assert res["changed"] == 1
    assert rows(tmp_path)[-1]["offer_id"] == f"pp:{body['data'][1]['id']}"


def test_daily_rotation_starts_each_day_file_whole(monkeypatch, tmp_path):
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    body = pp_body()
    raw_offers.hook("prizepicks", "nba", body, "2026-12-02T23:59:00Z")
    res = raw_offers.hook("prizepicks", "nba", body, "2026-12-03T00:02:00Z")
    assert res["new"] == len(body["data"])                                         # self-contained day file
    assert [d["day"] for d in raw_offers.days(base(tmp_path))] == ["2026-12-03", "2026-12-02"]
    assert len(rows(tmp_path, "2026-12-02")) == len(rows(tmp_path, "2026-12-03")) == len(body["data"])


# ---------------------------------------------------------------------------------------------------------- caps
def test_size_cap_skips_and_counts_never_deletes(monkeypatch, tmp_path):
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    body = pp_body()
    raw_offers.hook("prizepicks", "nba", body, T1)
    before = len(rows(tmp_path))
    monkeypatch.setenv("SPORTS_RAW_OFFER_DAY_MB", "0.001")
    body["data"][0]["attributes"]["line_score"] = 60.5
    res = raw_offers.hook("prizepicks", "nba", body, T2)
    assert res["budget_skipped"] == 1 and res["reason"] == "size_cap"
    assert len(rows(tmp_path)) == before                                          # nothing new, nothing removed
    c = raw_offers.counts("2026-12-02", base=base(tmp_path))
    assert c["budget_skipped"] == 1 and c["budget_full_at"] == T2
    monkeypatch.delenv("SPORTS_RAW_OFFER_DAY_MB")
    monkeypatch.setenv("SPORTS_RAW_OFFER_MAX_MB", "0.001")                        # the whole-folder cap
    assert raw_offers.hook("prizepicks", "nba", body, T2)["reason"] == "size_cap"


def test_disk_free_floor_writes_nothing(monkeypatch, tmp_path):
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    import shutil
    monkeypatch.setattr(shutil, "disk_usage", lambda p: types.SimpleNamespace(total=1e10, used=0, free=1e9))
    res = raw_offers.hook("prizepicks", "nba", pp_body(), T1)
    assert res["reason"] == "disk_free_floor" and res["budget_skipped"] > 0
    assert not raw_offers.day_path("2026-12-02", base(tmp_path)).exists()


# ------------------------------------------------------------------------------------------ failure isolation
def test_capture_failures_never_reach_the_poll(monkeypatch, tmp_path):
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    pp, ud = pp_body(), fixture("ud_nba.json")
    baseline = _ingest(monkeypatch, pp, ud)
    for f in list(tmp_path.glob("canonical.db*")):
        f.unlink()

    def boom(*a, **k):
        raise MemoryError("capture blew up")
    monkeypatch.setattr(raw_offers, "capture", boom)
    assert _ingest(monkeypatch, pp, ud) == baseline
    assert raw_offers.hook("prizepicks", "nba", pp, T1)["ok"] is False


def test_garbage_bodies_never_raise(monkeypatch):
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    for body in (None, [], "x", {"data": "nope"}, {"data": [None, {"id": None}, {"id": 1, "attributes": None}]},
                 {"over_under_lines": [{"id": 2, "options": None, "over_under": None}]}):
        for plat in ("prizepicks", "underdog"):
            res = raw_offers.hook(plat, "nba", body, T1)
            assert res is None or "error" not in res or res["ok"] is False


def test_a_locked_file_is_skipped_quickly(monkeypatch, tmp_path):
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    body = pp_body()
    raw_offers.hook("prizepicks", "nba", body, T1)
    body["data"][0]["attributes"]["line_score"] = 70.5
    holder = sqlite3.connect(str(raw_offers.day_path("2026-12-02", base(tmp_path))), timeout=0)
    holder.execute("BEGIN EXCLUSIVE")
    try:
        t0 = time.monotonic()
        res = raw_offers.hook("prizepicks", "nba", body, T2)
        assert res["ok"] is False and time.monotonic() - t0 < 3
    finally:
        holder.rollback()
        holder.close()


def test_capture_is_fast_on_a_full_page(monkeypatch, tmp_path):
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    body = pp_body()
    tpl = body["data"][0]
    body["data"] = []
    for i in range(1000):                                                          # one per_page=1000 read
        p = deepcopy(tpl)
        p["id"] = str(50000000 + i)
        p["attributes"]["line_score"] = 10.5 + i % 30
        body["data"].append(p)
    t0 = time.monotonic()
    res = raw_offers.hook("prizepicks", "nba", body, T1)
    first = time.monotonic() - t0
    t0 = time.monotonic()
    again = raw_offers.hook("prizepicks", "nba", body, T2)
    assert res["new"] == 1000 and again["unchanged"] == 1000
    assert first < 5 and time.monotonic() - t0 < 5
    assert body["data"][0]["id"] == "50000000" and len(body["data"]) == 1000      # body untouched


# ------------------------------------------------------------------------------------------------- admin route
def _req(query, role="admin"):
    return web.Request(path="/api/sports/admin/raw_offers", query=query, role=role, member="m_owner")


def _call(req):
    code, b, _ = web.dispatch(req)
    return code, json.loads(b)


def test_admin_route_is_admin_only_read_only_and_paged(monkeypatch, tmp_path):
    assert web.ROUTES["/api/sports/admin/raw_offers"] == ("sports.api_raw_offers:admin", web.ADMIN, ("GET",))
    code, _ = _call(_req({"date": "2026-12-02"}, role="member"))
    assert code in (401, 403)
    code, b = _call(_req({"date": "2026-12-02"}))
    assert code == 200 and b["exists"] is False and b["enabled"] is False
    assert not base(tmp_path).exists()                                            # a read never creates the store
    assert _call(_req({"date": "../../etc"}))[0] == 400
    assert _call(_req({"date": "2026-12-02", "platform": "x"}))[0] == 400
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    raw_offers.hook("prizepicks", "nba", pp_body(), T1)
    raw_offers.hook("underdog", "nba", fixture("ud_nba.json"), T1)
    web._CACHE.clear()
    code, b = _call(_req({"date": "2026-12-02", "limit": "2"}))
    assert code == 200 and b["exists"] and b["enabled"] and len(b["groups"]) == 2 and b["next_offset"] == 2
    total = b["total_groups"]
    seen = list(b["groups"])
    off = 2
    while off is not None:
        code, p = _call(_req({"date": "2026-12-02", "limit": "2", "offset": str(off)}))
        seen += p["groups"]
        off = p["next_offset"]
    assert len(seen) == total and sum(g["rows"] for g in seen) == b["rows"]
    fs = [g for g in seen if g["stat_label"] == "Fantasy Score"]
    assert fs == [dict(fs[0], platform="prizepicks", league="nba", projection_type="Fantasy Score", rows=1, offers=1)]
    code, u = _call(_req({"date": "2026-12-02", "platform": "underdog"}))
    assert {g["platform"] for g in u["groups"]} == {"underdog"}
    code, d = _call(_req({"days": "1"}))
    assert [x["day"] for x in d["days"]] == ["2026-12-02"]


# ------------------------------------------------------------------------------------------ expansion (tennis)
def test_tennis_collect_captures_prizepicks_and_underdog_before_the_adapters(monkeypatch, tmp_path):
    from sports import expansion_board as board, expansion_odds
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path / "exp"))
    tennis_pp = pp_body()
    for p in tennis_pp["data"]:
        p["attributes"]["league_ppid"] = "TENNIS"
    ud = {"players": [{"id": "p1", "sport_id": "TENNIS", "first_name": "Frances", "last_name": "Tiafoe"}],
          "appearances": [{"id": "a1", "player_id": "p1", "match_id": "g1"}],
          "solo_games": [{"id": "g1", "scheduled_at": "2026-12-03T14:00:00Z", "title": "Tiafoe vs Jacquet",
                          "home_player_id": "p1", "away_player_id": "p2", "home_player_name": "Frances Tiafoe",
                          "away_player_name": "Kyrian Jacquet"}],
          "over_under_lines": [{"id": "l1", "status": "active", "stat_value": "33.5", "line_type": "balanced",
                                "over_under": {"category": "player_prop",
                                               "appearance_stat": {"appearance_id": "a1", "stat": "fantasy_points",
                                                                   "display_stat": "Fantasy Points"}},
                                "options": [{"choice": "higher", "status": "active", "payout_multiplier": "1.0"},
                                            {"choice": "lower", "status": "active", "payout_multiplier": "1.0"}]}]}

    def get_json(sport, url, params=None, **kw):
        if "prizepicks" in url:
            return deepcopy(tennis_pp)
        return deepcopy(ud)
    monkeypatch.setattr("sports.expansion_sources.get_json", get_json)
    monkeypatch.setattr(expansion_odds, "collect", lambda sport, get, directory: ([], {}))
    board.collect("tennis")
    assert not base(tmp_path).exists()                                            # off by default
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    board.collect("tennis")
    got = rows(tmp_path, raw_offers.days(base(tmp_path))[0]["day"])
    pp_rows = [r for r in got if r["platform"] == "prizepicks"]
    ud_rows = [r for r in got if r["platform"] == "underdog"]
    assert len(pp_rows) == len(tennis_pp["data"]) and {r["league"] for r in got} == {"tennis"}
    assert ud_rows[0]["stat_label"] == "fantasy_points" and ud_rows[0]["opponent"] == "Kyrian Jacquet"
    assert ud_rows[0]["source_league"] == "TENNIS" and pp_rows[0]["source_league"] == "TENNIS"


def test_unflagged_start_creep_is_not_a_change_but_a_real_move_is(monkeypatch, tmp_path):
    # PrizePicks rolls a started game's listed start forward every read while the row still says pre_game
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    body = pp_body()
    a = body["data"][0]["attributes"]
    a.update(status="pre_game", in_game=False, is_live=False, start_time="2026-12-02T19:00:00.000-05:00")
    raw_offers.hook("prizepicks", "nba", body, T1)
    for i, t in enumerate(("19:03", "19:06", "19:09", "19:20", "19:29")):
        a["start_time"] = f"2026-12-02T{t}:00.000-05:00"
        assert raw_offers.hook("prizepicks", "nba", body, f"2026-12-02T1{i}:10:00Z")["changed"] == 0
    a["start_time"] = "2026-12-02T19:45:00.000-05:00"                 # 45 min from the last written start
    assert raw_offers.hook("prizepicks", "nba", body, "2026-12-02T16:00:00Z")["changed"] == 1
    a["start_time"] = None                                               # a start that disappears counts too
    assert raw_offers.hook("prizepicks", "nba", body, "2026-12-02T16:05:00Z")["changed"] == 1


def test_one_bad_row_never_blanks_the_read(monkeypatch, tmp_path):
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    body = pp_body()
    body["data"][3]["relationships"] = "broken"                         # .get on a str raises inside extraction
    res = raw_offers.hook("prizepicks", "nba", body, T1)
    assert res["bad"] == 1 and res["new"] == len(body["data"]) - 1


def test_soccer_per_tab_reads_are_captured_with_their_tab(monkeypatch, tmp_path):
    from sports.tests import test_pp_soccer_leagues_1119 as sl
    env = sl.env.__wrapped__(monkeypatch, tmp_path / "exp") if hasattr(sl.env, "__wrapped__") else None
    if env is None:
        pytest.skip("soccer fixture not reusable")
    sl.run(env, 1)
    assert not base(tmp_path).exists()                                  # off by default
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    sl.run(env, 8)
    got = rows(tmp_path, raw_offers.days(base(tmp_path))[0]["day"])
    assert got and {r["league"] for r in got} == {"soccer"} and {r["platform"] for r in got} == {"prizepicks"}
    tabs = {r["source_league"] for r in got}
    assert tabs <= {"82", "14", "6", "536", "534"} and len(tabs) >= 2
    assert {"pp:536b", "pp:14a"} & {r["offer_id"] for r in got}         # demon / goblin rows are captured


# ------------------------------------------------------------------------- rc-1b material change key (review 2026-12-02)
def _pp_row(**kw):
    r = {"platform": "prizepicks", "player_id": "p1", "event_id": "g1", "stat_label": "Points", "projection_type": "Single Stat",
         "line": 24.5, "variant": "standard", "sides": "over,under", "wager_raw": "under_or_over", "status": "pre_game",
         "live": 0, "captured_at": T1, "source_updated_at": "2026-12-02T09:00:00Z", "board_time": "x", "start_at": "s",
         "player_name": "A", "flags": json.dumps({"adjusted_odds": None, "flash_sale_line_score": None})}
    r.update(kw)
    return r


def _ud_row(mult="1.0", live=0, **kw):
    r = {"platform": "underdog", "player_id": "p1", "event_id": "g1", "stat_label": "points", "projection_type": "player_prop",
         "line": 24.5, "variant": "balanced", "sides": "over,under", "wager_raw": None, "status": "active", "live": live,
         "captured_at": T1, "source_updated_at": "2026-12-02T09:00:00Z",
         "flags": json.dumps({"options": {"higher": {"status": "active", "payout_multiplier": mult, "american_price": None},
                                          "lower": {"status": "active", "payout_multiplier": "1.0", "american_price": None}},
                              "expires_at": "e1"})}
    r.update(kw)
    return r


@pytest.mark.parametrize("change", [
    {"player_id": "p2"}, {"event_id": "g2"}, {"stat_label": "Rebounds"}, {"projection_type": "Fantasy Score"},
    {"line": 25.5}, {"variant": "goblin"}, {"sides": "over"}, {"wager_raw": "over"}, {"status": "suspended"},
    {"live": 1}, {"flags": json.dumps({"adjusted_odds": True})}, {"flags": json.dumps({"flash_sale_line_score": 20.5})}])
def test_material_change_changes_the_prizepicks_key(change):
    assert raw_offers.fingerprint(_pp_row(**change)) != raw_offers.fingerprint(_pp_row())


@pytest.mark.parametrize("change", [
    {"mult": "1.08"}, {"status": "suspended"},
    {"flags": json.dumps({"options": {"higher": {"status": "suspended", "payout_multiplier": "1.0", "american_price": None},
                                      "lower": {"status": "active", "payout_multiplier": "1.0", "american_price": None}}})},
    {"flags": json.dumps({"boost": {"multiplier": 1.5}})}])
def test_material_change_changes_the_underdog_key(change):
    assert raw_offers.fingerprint(_ud_row(**change)) != raw_offers.fingerprint(_ud_row())


def test_clock_and_display_noise_is_not_a_change():
    for change in ({"captured_at": T2}, {"source_updated_at": "2026-12-02T09:05:00Z"}, {"board_time": "y"},
                   {"start_at": "s2"}, {"player_name": "B"}):
        assert raw_offers.fingerprint(_pp_row(**change)) == raw_offers.fingerprint(_pp_row())
    ud_exp = json.loads(_ud_row()["flags"])
    ud_exp["expires_at"] = "e2"
    assert raw_offers.fingerprint(_ud_row(flags=json.dumps(ud_exp))) == raw_offers.fingerprint(_ud_row())


def test_in_game_price_churn_is_not_a_change_but_in_game_line_moves_are():
    assert raw_offers.fingerprint(_ud_row(mult="1.3", live=1)) == raw_offers.fingerprint(_ud_row(mult="1.0", live=1))
    assert raw_offers.fingerprint(_ud_row(live=1, line=30.5)) != raw_offers.fingerprint(_ud_row(live=1))


def test_price_only_change_writes_a_row_end_to_end(monkeypatch, tmp_path):
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    body = deepcopy(fixture("ud_nba.json"))
    n = len(body["over_under_lines"])
    raw_offers.hook("underdog", "nba", body, T1)
    ln = body["over_under_lines"][0]
    ln["options"][0]["payout_multiplier"] = "1.07"                     # price only
    ln["updated_at"] = "2026-12-02T10:02:00Z"                          # clock noise rides along
    res = raw_offers.hook("underdog", "nba", body, T2)
    assert (res["changed"], res["unchanged"]) == (1, n - 1)


# ----------------------------------------------------------------------------------- rc-1c (Codex review, CHECK.md)
def _free(monkeypatch, mb):
    import shutil
    monkeypatch.setattr(shutil, "disk_usage", lambda p: types.SimpleNamespace(total=1e12, used=0, free=mb * 1e6))


@pytest.mark.parametrize("env_floor", [None, "2048", "100"])
def test_capture_floor_is_never_below_the_ingestion_floor_plus_reserve(monkeypatch, tmp_path, env_floor):
    # CHECK.md 2: at 4,000 MB free ingestion is paused (floor 5,000) - the archive must stop too, whatever FREE_MB says
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    if env_floor:
        monkeypatch.setenv("SPORTS_RAW_OFFER_FREE_MB", env_floor)
    assert raw_offers.free_floor_mb() == worker.DISK_FREE_FLOOR_MB + raw_offers.RESERVE_MB
    for free in (4000, worker.DISK_FREE_FLOOR_MB + 10):
        _free(monkeypatch, free)
        res = raw_offers.hook("prizepicks", "nba", pp_body(), T1)
        assert res["reason"] == "disk_free_floor" and res["new"] == 0
    assert not raw_offers.day_path("2026-12-02", base(tmp_path)).exists()
    _free(monkeypatch, worker.DISK_FREE_FLOOR_MB + raw_offers.RESERVE_MB + 10)
    assert raw_offers.hook("prizepicks", "nba", pp_body(), T1)["new"] > 0


def test_floor_setting_can_only_raise_it(monkeypatch):
    monkeypatch.setenv("SPORTS_RAW_OFFER_FREE_MB", "50000")
    assert raw_offers.free_floor_mb() == 50000
    monkeypatch.setenv("SPORTS_RAW_OFFER_RESERVE_MB", "-5")
    monkeypatch.delenv("SPORTS_RAW_OFFER_FREE_MB")
    assert raw_offers.free_floor_mb() == worker.DISK_FREE_FLOOR_MB       # a negative reserve never lowers it


def test_expansion_hooks_stop_at_the_same_floor(monkeypatch, tmp_path):
    # the soccer / tennis hooks run outside worker._check_budget; they go through the same capture() floor
    from sports import expansion_board
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    _free(monkeypatch, 4000)
    res = raw_offers.hook("prizepicks", "tennis", pp_body(), T1, source_league="5")
    assert res["reason"] == "disk_free_floor"
    import inspect
    src = inspect.getsource(expansion_board)
    assert src.count("raw_offers.hook(") == 2 and "raw_offers.capture(" not in src


def test_capture_stops_before_it_could_push_ingestion_over_the_store_cap(monkeypatch, tmp_path):
    monkeypatch.undo()                                   # the real store_headroom, with controlled measurements
    monkeypatch.setenv("SPORTS_RAW_OFFER_DIR", str(tmp_path / "raw_offers"))
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    _free(monkeypatch, 1e6)
    raw_offers.reset_headroom()
    calls = []
    monkeypatch.setattr(worker, "data_mb", lambda: calls.append(1) or 9500.0)
    monkeypatch.setattr(worker, "store_cap_mb", lambda *a, **k: (10000.0, 1e6))
    res = raw_offers.hook("prizepicks", "nba", pp_body(), T1)
    assert res["reason"] == "store_cap_headroom" and res["new"] == 0 and "store cap" in res["detail"]
    raw_offers.hook("prizepicks", "nba", pp_body(), T1)
    assert len(calls) == 1                               # cached: the data folder is walked once per HEADROOM_CHECK_S
    raw_offers.reset_headroom()
    monkeypatch.setattr(worker, "data_mb", lambda: 5000.0)
    assert raw_offers.hook("prizepicks", "nba", pp_body(), T1)["new"] > 0
    raw_offers.reset_headroom()
    monkeypatch.setattr(worker, "data_mb", lambda: (_ for _ in ()).throw(OSError("walk failed")))
    res = raw_offers.hook("prizepicks", "nba", pp_body(), T2)
    assert res["reason"] == "store_cap_headroom" and "unknown" in res["detail"]   # unmeasurable = no room
    raw_offers.reset_headroom()


def test_captured_at_is_the_fetch_completion_time_not_the_cycle_start(monkeypatch, tmp_path):
    # CHECK.md 5: the worker's observed_at is taken before the ESPN resolver reads; the raw row keeps when the body came
    # back, the canonical observed_at stays the cycle's
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    ticks = ["2026-12-02T23:59:58Z", "2026-12-03T00:00:04Z", "2026-12-03T00:00:09Z", "2026-12-03T00:00:12Z"]
    monkeypatch.setattr(worker, "now_utc", lambda: ticks.pop(0) if len(ticks) > 1 else ticks[0])
    con = store.connect()
    monkeypatch.setattr(worker, "build_resolver", lambda c, lg, at, out: h.resolver())
    monkeypatch.setattr(worker, "_check_budget", lambda: None)
    monkeypatch.setattr(cache, "fetch", lambda name, key, ttl, fn, refresh=False: deepcopy(
        pp_body() if "prizepicks" in name else fixture("ud_nba.json")))
    try:
        out = worker.ingest_league(con, "nba", sources=("pp", "ud"))
        seen = {o.observed_at for _, o in store.offers(con, league="nba")}
    finally:
        con.close()
    assert out["observed_at"] == "2026-12-02T23:59:58Z" and seen == {"2026-12-02T23:59:58Z"}   # canonical unchanged
    assert not raw_offers.day_path("2026-12-02", base(tmp_path)).exists()                      # filed by fetch time
    got = rows(tmp_path, "2026-12-03")
    assert {r["platform"]: r["captured_at"] for r in got} == {"prizepicks": "2026-12-03T00:00:04Z",
                                                              "underdog": "2026-12-03T00:00:09Z"}


def test_a_changed_malformed_start_is_a_raw_change_kept_as_given(monkeypatch, tmp_path):
    # CHECK.md 4: two different unparseable starts are a change; the stored start is the feed's string, never a parsed time
    assert raw_offers.start_moved({"start_at": "garbage-2", "live": 0}, "garbage-1") is True
    assert raw_offers.start_moved({"start_at": "garbage-1", "live": 0}, "garbage-1") is False
    assert raw_offers.start_moved({"start_at": "2026-12-02T19:00:00Z", "live": 0}, "garbage-1") is True
    assert raw_offers.start_moved({"start_at": "garbage-2", "live": 1}, "garbage-1") is False      # in-game: never
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    body = pp_body()
    a = body["data"][0]["attributes"]
    a.update(status="pre_game", in_game=False, is_live=False, start_time="TBD")
    raw_offers.hook("prizepicks", "nba", body, T1)
    a["start_time"] = "TBD-late"
    assert raw_offers.hook("prizepicks", "nba", body, T2)["changed"] == 1
    oid = body["data"][0]["id"]
    starts = [r["start_at"] for r in rows(tmp_path) if r["offer_id"].endswith(str(oid))]
    assert starts == ["TBD", "TBD-late"]


def _fill(monkeypatch, n_reads=6):
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    pp, ud = pp_body(), deepcopy(fixture("ud_nba.json"))
    for i in range(n_reads):
        pp["data"][0]["attributes"]["line_score"] = 10.5 + i
        ud["over_under_lines"][0]["options"][0]["payout_multiplier"] = str(1.0 + i / 100)
        raw_offers.hook("prizepicks", "nba", pp, f"2026-12-02T1{i}:00:00Z")
        raw_offers.hook("underdog", "nba", ud, f"2026-12-02T1{i}:01:00Z")


@pytest.mark.parametrize("flt", [{}, {"platform": "underdog"}, {"league": "nba"}, {"platform": "prizepicks", "league": "x"}])
def test_admin_counts_come_from_stored_aggregates_and_equal_a_full_scan(monkeypatch, tmp_path, flt):
    _fill(monkeypatch)
    stored = raw_offers.counts("2026-12-02", base=base(tmp_path), **flt)
    assert stored["source"] == "stored"
    path = raw_offers.day_path("2026-12-02", base(tmp_path))
    con = sqlite3.connect(str(path))
    con.execute("UPDATE meta SET v = '1' WHERE k = 'tally_from_id'")          # force the scan path on the same file
    con.commit()
    con.close()
    scan = raw_offers.counts("2026-12-02", base=base(tmp_path), **flt)
    assert scan["source"] == "scan"
    for k in ("rows", "offers", "groups", "budget_skipped", "cut_rows"):
        assert stored[k] == scan[k], k


def test_admin_counts_on_a_file_without_aggregates_stop_at_the_time_budget(monkeypatch, tmp_path):
    _fill(monkeypatch, 2)
    path = raw_offers.day_path("2026-12-02", base(tmp_path))
    con = sqlite3.connect(str(path))
    con.execute("UPDATE meta SET v = '1' WHERE k = 'tally_from_id'")   # a file without full aggregates (scan path)
    r = con.execute(f"SELECT {', '.join(raw_offers.COLS)}, change, fp, version FROM offers LIMIT 1").fetchone()
    con.executemany(f"INSERT INTO offers ({', '.join(raw_offers.COLS)}, change, fp, version) VALUES "
                    f"({', '.join('?' * (len(raw_offers.COLS) + 3))})",
                    [r[:4] + (f"big{i}",) + r[5:] for i in range(60000)])          # a large day file
    con.commit()
    con.close()
    t = time.monotonic()
    res = raw_offers.counts("2026-12-02", base=base(tmp_path), budget_s=0.0)
    assert res["partial"] is True and res["groups"] == [] and "stopped" in res["error"]
    assert time.monotonic() - t < 2.0


def test_stored_counts_are_written_in_the_same_transaction_as_the_rows(monkeypatch, tmp_path):
    _fill(monkeypatch, 3)
    con = sqlite3.connect(str(raw_offers.day_path("2026-12-02", base(tmp_path))))
    try:
        assert con.execute("SELECT SUM(rows) FROM tally").fetchone()[0] == con.execute("SELECT COUNT(*) FROM offers").fetchone()[0]
        assert con.execute("SELECT v FROM meta WHERE k = 'tally_from_id'").fetchone()[0] == "0"
    finally:
        con.close()


def test_admin_route_shows_the_effective_floor(monkeypatch, tmp_path):
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    raw_offers.hook("prizepicks", "nba", pp_body(), T1)
    web._CACHE.clear()
    code, b = _call(_req({"date": "2026-12-02"}))
    assert code == 200 and b["caps_mb"]["free_floor"] == round(worker.DISK_FREE_FLOOR_MB + raw_offers.RESERVE_MB)
    assert b["caps_mb"]["ingestion_floor"] == round(worker.DISK_FREE_FLOOR_MB) and b["source"] == "stored"


# ------------------------------------------------------------------- rc-1d (independent review wf_84d39e4d-e3b)
@pytest.mark.parametrize("val", ["nan", "inf", "-inf", "NaN"])
def test_a_non_finite_floor_setting_never_removes_the_floor(monkeypatch, tmp_path, val):
    # review: FREE_MB=nan made the floor nan and `free < nan` never skipped - the archive wrote below ingestion's floor
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    monkeypatch.setenv("SPORTS_RAW_OFFER_FREE_MB", val)
    monkeypatch.setenv("SPORTS_RAW_OFFER_RESERVE_MB", val)
    assert raw_offers.free_floor_mb() == worker.DISK_FREE_FLOOR_MB + raw_offers.RESERVE_MB
    assert raw_offers.hook("prizepicks", "nba", pp_body(), T1)["new"] > 0          # plenty free: a day file exists
    _free(monkeypatch, 100)
    assert raw_offers.hook("prizepicks", "nba", pp_body(), T2)["reason"] == "disk_free_floor"
    web._CACHE.clear()
    code, b = _call(_req({"date": "2026-12-02"}))                     # round(nan) used to break the admin answer
    assert code == 200 and b["caps_mb"]["free_floor"] == round(worker.DISK_FREE_FLOOR_MB + raw_offers.RESERVE_MB)


def test_an_unchanged_numeric_start_is_not_a_change(monkeypatch, tmp_path):
    # review: current.start_at is TEXT, so 1764705600 came back as '1764705600' and every read wrote a 'changed' row
    for v in (1764705600, 1764705600.5):
        assert raw_offers.start_moved({"start_at": v, "live": 0}, str(v)) is False
    assert raw_offers.start_moved({"start_at": 1764705601, "live": 0}, "1764705600") is True    # a real raw change
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    body = deepcopy(fixture("ud_nba.json"))
    for g in body.get("games") or ():
        g["scheduled_at"] = 1764705600
    n = len(body["over_under_lines"])
    assert raw_offers.hook("underdog", "nba", body, T1)["new"] == n
    for t in (T2, "2026-12-02T10:06:00Z"):
        res = raw_offers.hook("underdog", "nba", body, t)
        assert (res["changed"], res["unchanged"]) == (0, n)


def test_stored_counts_equal_the_scan_when_labels_or_players_are_empty(monkeypatch, tmp_path):
    # review: _tally keys '' and NULL together and never counts '' as a player; the scan must use the same keys
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    path = raw_offers.day_path("2026-12-02", base(tmp_path))
    con = raw_offers.connect(path)
    try:
        r1 = _ud_row(offer_id="o1", stat_label="", player_id="")
        r2 = _ud_row(offer_id="o2", stat_label=None, player_id=None)
        r3 = _ud_row(offer_id="o3", stat_label=None, player_id="p9")
        new_rows = []
        for r in (r1, r2, r3):
            r = dict({c: None for c in raw_offers.COLS}, **{k: v for k, v in r.items() if k in raw_offers.COLS})
            r.update(league="nba", offer_id=r["offer_id"] if r.get("offer_id") else "x", captured_at=T1)
            new_rows.append((r, "fp" + r["offer_id"], "new"))
        with con:
            con.executemany(f"INSERT INTO offers ({', '.join(raw_offers.COLS)}, change, fp, version) VALUES "
                            f"({', '.join('?' * (len(raw_offers.COLS) + 3))})",
                            [tuple(r[c] for c in raw_offers.COLS) + (w, fp, raw_offers.VERSION) for r, fp, w in new_rows])
            raw_offers._tally(con, "underdog", "nba", new_rows, T1)
    finally:
        con.close()
    stored = raw_offers.counts("2026-12-02", base=base(tmp_path))
    assert stored["source"] == "stored"
    con = sqlite3.connect(str(path))
    con.execute("UPDATE meta SET v = '1' WHERE k = 'tally_from_id'")
    con.commit()
    con.close()
    scan = raw_offers.counts("2026-12-02", base=base(tmp_path))
    assert scan["source"] == "scan"
    for k in ("rows", "offers", "groups"):
        assert stored[k] == scan[k], k
    assert [(g["stat_label"], g["rows"], g["offers"], g["players"]) for g in scan["groups"]] == [(None, 3, 3, 1)]


def test_rows_appended_without_aggregates_fall_back_to_the_scan(monkeypatch, tmp_path):
    # review: rc-1c creates the file, a rollback to rc-1 appends rows with no tally, rc-1c returns - counts must not
    # silently answer 'stored' with rows missing
    _fill(monkeypatch, 2)
    path = raw_offers.day_path("2026-12-02", base(tmp_path))
    con = sqlite3.connect(str(path))
    r = con.execute(f"SELECT {', '.join(raw_offers.COLS)}, change, fp, version FROM offers LIMIT 1").fetchone()
    con.executemany(f"INSERT INTO offers ({', '.join(raw_offers.COLS)}, change, fp, version) VALUES "
                    f"({', '.join('?' * (len(raw_offers.COLS) + 3))})", [r[:4] + (f"old{i}",) + r[5:] for i in range(5)])
    n = con.execute("SELECT COUNT(*) FROM offers").fetchone()[0]
    con.commit()
    con.close()
    res = raw_offers.counts("2026-12-02", base=base(tmp_path))
    assert res["source"] == "scan" and res["rows"] == n


def test_the_stored_path_over_budget_says_so(monkeypatch, tmp_path):
    # review: a stored-aggregate read that ran out of time claimed 'file has no stored aggregates'
    _fill(monkeypatch, 2)
    monkeypatch.setattr(raw_offers, "PROGRESS_OPS", 1)                  # check the deadline every VM step
    res = raw_offers.counts("2026-12-02", base=base(tmp_path), budget_s=-1.0)       # deadline already passed
    assert res["partial"] is True and res["source"] == "stored" and "no stored aggregates" not in res["error"]


def test_an_infinite_ingestion_floor_means_the_capture_never_writes(monkeypatch, tmp_path):
    # rc-1d re-review: worker floor inf = ingestion always paused; the archive must not fall back to 6024 and keep writing
    monkeypatch.setenv("SPORTS_RAW_OFFER_CAPTURE", "1")
    raw_offers.hook("prizepicks", "nba", pp_body(), T1)                # a day file for the admin answer
    monkeypatch.setattr(worker, "DISK_FREE_FLOOR_MB", float("inf"))
    _free(monkeypatch, 7000)
    assert raw_offers.free_floor_mb() == float("inf")
    body = pp_body()
    body["data"][0]["attributes"]["line_score"] = 99.5
    res = raw_offers.hook("prizepicks", "nba", body, T2)
    assert res["reason"] == "disk_free_floor" and res["new"] == res["changed"] == 0
    web._CACHE.clear()
    code, b = _call(_req({"date": "2026-12-02"}))
    assert code == 200 and b["caps_mb"]["free_floor"] == "inf" and b["caps_mb"]["ingestion_floor"] == "inf"
    monkeypatch.setattr(worker, "DISK_FREE_FLOOR_MB", float("nan"))   # nan: stricter default, never below it
    assert raw_offers.ingestion_floor_mb() == 5000.0
