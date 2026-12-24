"""dfs-1 (owner 2026-12-09): Sleeper / Dabble rows graded as their own pick'em platform rows, SCOUT_DFS_<PLATFORM> (ON in the
running server via server.DEFAULT_ON, off in-process unless set; "0" = main). A side the platform's own payout prices past 65% is
held exactly as cap-3 holds a sportsbook side.

Off = main's code path exactly (the grading pass never runs). On = the same live read, letter and stake as the PrizePicks / Underdog
row of that player (same line), or the live CS2 letter scale at the chance read from the same saved distribution (other line);
a side the platform does not list is never lettered or staked; the rows stay off every slip; no PrizePicks / Underdog grade,
chance or stake changes. No network: every feed is a fake."""
import json
import time

import pytest

import book_providers as bp
import dfs_platforms as dp
import units_all
import workspace_books as wb
from tests.test_workspace_api import env, get, records  # noqa: F401

FLAGS = ("SCOUT_BOOK_SLEEPER", "SCOUT_BOOK_DABBLE", "SCOUT_DFS_SLEEPER", "SCOUT_DFS_DABBLE", "SCOUT_BOOK_FANDUEL",
         "SCOUT_BOOK_BETRIVERS", "SCOUT_BOOK_ODDSAPI", "SCOUT_UNITS_ALL", "SCOUT_SIDE_FACTS")


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for f in FLAGS:
        monkeypatch.delenv(f, raising=False)
    bp.reset()
    wb.reset()
    monkeypatch.setattr(bp, "start", lambda data_dir: False)
    yield
    bp.reset()
    wb.reset()


def rec(name="vargo", team="Halcyon", line_=38.5, platform="underdog", side="over", p=0.61, grade="B+", units=1.0, sport="cs2"):
    return {"sport": sport, "key": f"{sport}.e1.{name}.kills.maps12.{line_}", "event": {"id": "e1", "label": "A vs B", "start_utc": "2099-01-01T00:00:00+00:00"},
            "player": {"key": name, "name": name, "team": team},
            "market": {"stat": "kills", "stat_label": "Kills", "period": "maps12", "period_label": "Maps 1-2", "line_type": "standard"},
            "offer": {"platform": platform, "platform_label": platform.title(), "offer_id": "o1", "line": line_,
                      "over": {"offered": True, "payout": 1.0}, "under": {"offered": True, "payout": 1.0}},
            "scout": {"side": side, "p_side": p, "p_over": p if side == "over" else None, "p_under": p if side == "under" else None,
                      "p_push": 0.0, "projection": 40.0, "grade": grade, "units": units, "units_model": units,
                      "stake_reason": None, "hold": None, "model_version": "M", "read_rev": "r",
                      "validation": {"kind": "live"}},
            "history": {"l10": {"over": 6, "under": 4, "n": 10}}, "state": {"kind": "ok"}}


BOTH = ({"offered": True, "payout": 1.8, "price": None}, {"offered": True, "payout": 1.76, "price": None})


def _derive(base, line_, over=None, under=None, read=None, board_row=None, sport="cs2", pid="sleeper"):
    o, u = BOTH if over is None else (over, under)
    return wb.derive(pid, pid.title(), "pickem", sport, [base], line_, o, u, None, 1.0, "k", read=read, dfs=lambda b: board_row)


# ------------------------------------------------------------------------------------------------------------- flags

def test_flags_default_off_and_need_the_poller(monkeypatch):
    assert not dp.on("sleeper") and not dp.on("dabble") and dp.key("sleeper") == () and dp.key("dabble") == ()
    monkeypatch.setenv("SCOUT_DFS_SLEEPER", "1")
    assert dp.key("sleeper") == (dp.VERSION,) and not dp.on("sleeper")          # no poller, no lines: off
    monkeypatch.setenv("SCOUT_BOOK_SLEEPER", "1")
    assert dp.on("sleeper") and not dp.on("dabble")                            # one flag per platform
    for v in ("0", "", "no", "2"):
        monkeypatch.setenv("SCOUT_DFS_SLEEPER", v)
        assert not dp.on("sleeper")


# ------------------------------------------------------------------------------------------------------------- derive

def test_same_line_row_carries_the_board_rows_read_letter_and_stake(monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")  # Legacy comparison only.
    base = rec()
    r = _derive(base, 38.5)
    s, bs = r["scout"], base["scout"]
    assert (s["side"], s["p_side"], s["grade"], s["units"], s["units_model"]) == (bs["side"], bs["p_side"], "B+", 1.0, 1.0)
    assert s["stake_reason"] is None and "offer_fact" not in s
    assert r["offer"]["platform"] == "sleeper" and r["offer"]["slip"] is False and r["extra"]["graded"] == dp.VERSION
    assert r["extra"]["same_line_as"] == "Underdog"
    assert base["scout"]["units"] == 1.0 and "graded" not in json.dumps(base)       # the board's own record is untouched


def test_flag_off_derive_is_mains_display_line():
    """Without dfs (flag off) derive is unchanged: same line = the read without a stake (main's rule)."""
    r = wb.derive("sleeper", "Sleeper", "pickem", "cs2", [rec()], 38.5, *BOTH, None, 1.0, "k")
    assert r["scout"]["units"] is None and "stakes are set for that entry only" in r["scout"]["stake_reason"]
    assert "graded" not in r["extra"]


def test_other_line_cs2_gets_the_live_letter_at_its_own_chance_and_the_ua1_stake(monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")  # Legacy comparison only.
    from grader import grade_from_p
    chance = {"side": "over", "p_side": 0.664, "p_over": 0.664, "p_under": 0.336, "p_push": 0.0, "basis": "saved distribution"}
    r = _derive(rec(), 36.5, read=lambda b, ln: (chance, None), board_row={"ua_cap": None})
    s = r["scout"]
    assert grade_from_p(0.664) == "B+" and s["grade"] == "B+" and s["p_side"] == 0.664 and s["side"] == "over"
    assert s["units"] == units_all.ESPORTS["B+"] and s["units_model"] == 0.0 and "line_chance" not in s
    assert r["extra"]["same_line_as"] is None and r["extra"]["graded"] == dp.VERSION
    # the board row's stake cap binds (stand-in 1U, small sample 1.5U ...): never more than the PrizePicks / Underdog row may stake
    chance2 = dict(chance, p_side=0.81, p_over=0.81, p_under=0.19)
    r = _derive(rec(), 35.5, read=lambda b, ln: (chance2, None), board_row={"ua_cap": 1.0})
    assert r["scout"]["grade"] == "A+" and r["scout"]["units"] == 1.0
    # under 55%: a Lean (no letter), the ua-1 Lean stake
    chance3 = dict(chance, p_side=0.531, p_over=0.531, p_under=0.469)
    r = _derive(rec(), 37.5, read=lambda b, ln: (chance3, None))
    assert r["scout"]["grade"] is None and r["scout"]["side"] == "over" and r["scout"]["units"] == units_all.FLOOR
    monkeypatch.setenv("SCOUT_UNITS_ALL", "0")                                   # ua-1 off: the grader's own stake rule
    r = _derive(rec(), 36.5, read=lambda b, ln: (chance, None))
    assert r["scout"]["units"] == 0.0 and r["scout"]["grade"] == "B+"


def test_other_line_without_a_chance_stays_ungraded():
    """NBA / NFL (no chance at another line on this server), or a CS2 distribution that does not reproduce the board's chance."""
    r = _derive(rec(sport="nba"), 37.5, sport="nba")
    assert r["scout"]["grade"] is None and r["scout"]["side"] is None and r["scout"]["units"] is None
    r = _derive(rec(), 37.5, read=lambda b, ln: (None, None))
    assert r["scout"]["grade"] is None and r["scout"]["side"] is None and r["scout"]["units"] is None


def test_a_side_the_platform_does_not_list_is_never_lettered_or_staked(monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")  # Legacy comparison only.
    over_only = ({"offered": True, "payout": 1.8, "price": None}, {"offered": False, "payout": None, "price": None})
    r = _derive(rec(side="under", p=0.66, grade="B+"), 38.5, *over_only)
    s = r["scout"]
    assert s["grade"] is None and s["units"] is None and s["units_model"] == 0.0
    assert s["offer_fact"]["kind"] == "side_not_offered" and s["offer_fact"]["actionable"] is False
    assert s["side"] == "under" and s["p_side"] == 0.66                          # the model's read stays a read, never flipped
    # Grader's side IS the offered one: graded as usual, one-sided fact only
    r = _derive(rec(side="over", p=0.66, grade="B+"), 38.5, *over_only)
    assert r["scout"]["grade"] == "B+" and r["scout"]["units"] == 1.0 and r["scout"]["offer_fact"]["kind"] == "one_sided"


def test_a_copied_offer_fact_is_about_the_other_app_and_is_dropped():
    base = rec()
    base["scout"]["offer_fact"] = {"kind": "one_sided", "actionable": True, "text": "Only Over offered"}
    assert "offer_fact" not in _derive(base, 38.5)["scout"]


def test_held_letter_stays_held_on_a_graded_row(monkeypatch):
    import letter_containment as lc
    monkeypatch.setattr(lc, "contained", lambda sport, stat=None: sport == "cs2")
    r = _derive(rec(), 38.5)
    assert r["scout"]["grade"] is None and r["scout"]["letter_held"] is True


def test_a_chance_outside_the_shown_range_is_never_graded():
    chance = {"side": "under", "p_side": 0.999, "p_over": 0.001, "p_under": 0.999, "p_push": 0.0}
    assert _derive(rec(), 60.5, read=lambda b, ln: (chance, None))["scout"]["grade"] == "A+"
    for p in (1.0, 0.9995):
        far = dict(chance, p_side=p, p_under=p, p_over=round(1 - p, 4))
        s = _derive(rec(), 70.5, read=lambda b, ln: (far, None))["scout"]
        assert s["grade"] is None and s["units"] is None and s.get("line_chance") is True   # main's ungraded row


# ------------------------------------------------------------------------------------------------------------- HTTP

def _feed(now, pid="sleeper", line_=38.5):
    return [{"provider": pid, "book": pid, "sport": "cs2", "raw_stat": "kills_maps_1_2", "stat": "kills", "period": "maps12", "subject_id": "7",
             "player": "vargo", "player_norm": "vargo", "team": "Halcyon", "team_norm": "halcyon", "game_id": "g", "line": line_,
             "over": {"offered": True, "payout": 1.8, "price": None}, "under": {"offered": True, "payout": 1.76, "price": None},
             "source_at": now - 60, "observed_at": now}]


def _book_board(env, pid="sleeper"):
    import server
    server._RESULTS.clear()
    st, doc = get(env, f"book-board?sport=cs2&book={pid}")
    assert st == 200
    return doc


def test_flag_off_never_runs_the_grading_pass(env, monkeypatch):
    """Off: the pass is never called and the book board is the same bytes as with the pass made impossible."""
    monkeypatch.setenv("SCOUT_BOOK_SLEEPER", "1")
    bp.state("sleeper").update(at=time.time(), offers=_feed(time.time()))
    off = _book_board(env)
    monkeypatch.setattr(dp, "grade", lambda *a, **k: (_ for _ in ()).throw(AssertionError("ran while off")))
    monkeypatch.setattr(dp, "mark", lambda *a, **k: (_ for _ in ()).throw(AssertionError("ran while off")))
    wb.reset()
    again = _book_board(env)
    assert json.dumps(off, sort_keys=True) == json.dumps(again, sort_keys=True)
    v = off["records"][0]
    assert v["scout"]["units"] is None and "graded" not in v["extra"] and "graded" not in off["platforms"]["sleeper"]


def test_flag_on_grades_the_row_and_no_prizepicks_or_underdog_grade_changes(env, monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")  # Legacy comparison only.
    import server
    import workspace_api
    monkeypatch.setenv("SCOUT_BOOK_SLEEPER", "1")
    now = time.time()
    bp.state("sleeper").update(at=now, offers=_feed(now))
    before = records(env)
    snap_before = workspace_api.snapshot(server)["body"]
    board_before = json.dumps(server.BOARD, sort_keys=True, default=str)
    off = _book_board(env)
    monkeypatch.setenv("SCOUT_DFS_SLEEPER", "1")
    wb.reset()
    on = _book_board(env)
    v, ud = on["records"][0], before[("vargo", "underdog")]
    assert v["offer"]["platform"] == "sleeper" and v["offer"]["platform_label"] == "Sleeper" and v["offer"]["slip"] is False
    assert (v["scout"]["side"], v["scout"]["p_side"], v["scout"]["grade"]) == (ud["scout"]["side"], ud["scout"]["p_side"], ud["scout"]["grade"])
    assert v["scout"]["units"] == ud["scout"]["units"] and v["scout"].get("units_model") == ud["scout"].get("units_model")
    assert v["extra"]["graded"] == dp.VERSION and on["platforms"]["sleeper"]["graded"] is True
    assert off["records"][0]["scout"]["units"] is None                           # what main shows without the flag
    # no PrizePicks / Underdog grade, chance or stake changed: board records, snapshot bytes and the saved grades are identical
    assert records(env) == before
    assert workspace_api.snapshot(server)["body"] == snap_before
    assert json.dumps(server.BOARD, sort_keys=True, default=str) == board_before
    # the card (line doc) shows the same letter as the board row
    st, doc = get(env, f"line?sport=cs2&book=sleeper&id={v['offer']['offer_id']}")
    assert st == 200 and doc["record"]["scout"]["grade"] == v["scout"]["grade"]
    assert [b for b in doc["books"] if b["platform"] == "sleeper"][0]["grade"] == v["scout"]["grade"]


def test_graded_rows_never_enter_a_slip(env, monkeypatch):
    monkeypatch.setenv("SCOUT_BOOK_SLEEPER", "1")
    monkeypatch.setenv("SCOUT_DFS_SLEEPER", "1")
    now = time.time()
    bp.state("sleeper").update(at=now, offers=_feed(now))
    assert _book_board(env)["records"][0]["extra"]["graded"]
    st, doc = get(env, "generate?platform=underdog&type=standard&slips=4&picks=2&sports=cs2")
    assert st == 200 and "sleeper" not in json.dumps(doc).lower()


def test_cache_keys_read_as_main_while_off(monkeypatch):
    calls = []

    class Srv:
        def shared(self, key, fn, ttl=None, stale=0):
            calls.append(key)
            return 200, b"{}"
    wb.board(Srv(), "cs2", "sleeper")
    assert calls[-1] == ("ws_books", "cs2", "sleeper", units_all.key())
    monkeypatch.setenv("SCOUT_DFS_SLEEPER", "1")
    wb.board(Srv(), "cs2", "sleeper")
    assert calls[-1] == ("ws_books", "cs2", "sleeper", units_all.key(), dp.VERSION)


# ------------------------------------------------------------------------------------------------- price hold (cap-3 rule)

def _held(s):
    return (s["side"], s["p_side"], s["grade"], s["units"], s["hold"]) == (
        None, None, None, None, {"label": wb.CAP_HOLD_LABEL, "reason": wb.CAP_TEXT}) and "units_model" not in s


def test_sleeper_side_its_own_payout_prices_past_65_loses_letter_and_stake():
    """Live 2026-12-09: Sleeper NFL Cyrus Allen receptions 0.5 Over, Underdog A, Sleeper pays 1.35x Over / 2.53x Under
    (1 / 1.35 = 74.1% > 65%): the sportsbook path's held row - no side, letter or stake, 'Priced far from even'."""
    base = rec(name="cyrus allen", line_=0.5, side="over", p=0.71, grade="A", units=2.0, sport="nfl")
    pays = ({"offered": True, "payout": 1.35, "price": None}, {"offered": True, "payout": 2.53, "price": None})
    s = _derive(base, 0.5, *pays, sport="nfl")["scout"]
    assert _held(s) and s["validation"]["label"] == wb.CAP_HOLD_LABEL and "offer_fact" not in s
    assert s["projection"] == 40.0                                              # the research numbers stay
    assert base["scout"]["grade"] == "A" and base["scout"]["units"] == 2.0      # the Underdog row itself is untouched


def test_dabble_side_its_own_price_prices_past_65_loses_letter_and_stake():
    """Live 2026-12-09: Dabble NBA Isaac Okoro threes 0.5 Over, letter B, Dabble prices 1.53 / 2.92 (1 / 1.53 = 65.4% > 65%)."""
    base = rec(name="isaac okoro", line_=0.5, side="over", p=0.58, grade="B", units=1.0, sport="nba")
    prices = ({"offered": True, "payout": None, "price": 1.53}, {"offered": True, "payout": None, "price": 2.92})
    assert _held(_derive(base, 0.5, *prices, sport="nba", pid="dabble")["scout"])
    # Dabble's number is its price, never Sleeper's payout field (and the reverse)
    assert dp.own_implied("dabble", {"offer": {"over": prices[0]}}, "over") == pytest.approx(1 / 1.53)
    assert dp.own_implied("sleeper", {"offer": {"over": prices[0]}}, "over") is None


def test_a_side_at_or_under_65_keeps_the_copied_letter_and_stake(monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")  # Legacy comparison only.
    base = rec(side="over", p=0.61, grade="B+", units=1.0)
    for o, u in ((1.8, 1.76), (1 / 0.65, 2.6), (2.53, 1.35)):                    # normal; exactly 65%; the long side of a lopsided pair
        pays = ({"offered": True, "payout": o, "price": None}, {"offered": True, "payout": u, "price": None})
        s = _derive(base, 38.5, *pays)["scout"]
        assert (s["side"], s["p_side"], s["grade"], s["units"], s["hold"]) == ("over", 0.61, "B+", 1.0, None), (o, u)
    # an Under pick on the 1.35 / 2.53 pair: its own side pays 2.53x (39.5%), so it keeps the letter
    s = _derive(rec(side="under", p=0.64, grade="B+", units=1.0), 38.5,
                {"offered": True, "payout": 1.35, "price": None}, {"offered": True, "payout": 2.53, "price": None})["scout"]
    assert (s["side"], s["grade"], s["units"]) == ("under", "B+", 1.0)
    # no number for the side (flat-payout pick'em): nothing to hold on
    s = _derive(base, 38.5, {"offered": True, "payout": None, "price": None}, {"offered": True, "payout": None, "price": None})["scout"]
    assert (s["grade"], s["units"]) == ("B+", 1.0)


def test_price_hold_also_covers_a_cs2_other_line_letter():
    chance = {"side": "over", "p_side": 0.70, "p_over": 0.70, "p_under": 0.30, "p_push": 0.0}
    pays = ({"offered": True, "payout": None, "price": 1.4}, {"offered": True, "payout": None, "price": 3.2})
    assert _held(_derive(rec(), 36.5, *pays, read=lambda b, ln: (chance, None), pid="dabble")["scout"])


def test_price_hold_never_runs_with_the_flag_off():
    """Off: main's view-only line exactly - the copied letter shows (no stake), whatever the platform pays."""
    pays = ({"offered": True, "payout": 1.35, "price": None}, {"offered": True, "payout": 2.53, "price": None})
    s = wb.derive("sleeper", "Sleeper", "pickem", "cs2", [rec()], 38.5, *pays, None, 1.0, "k")["scout"]
    assert s["grade"] == "B+" and s["side"] == "over" and s["hold"] is None and s["units"] is None


def test_flags_are_default_on_in_the_running_server_and_zero_rolls_back():
    import server
    assert "SCOUT_DFS_SLEEPER" in server.DEFAULT_ON and "SCOUT_DFS_DABBLE" in server.DEFAULT_ON
    e = {"SCOUT_DFS_DABBLE": "0"}
    server.apply_default_flags(e)
    assert e["SCOUT_DFS_SLEEPER"] == "1" and e["SCOUT_DFS_DABBLE"] == "0"
    assert "SCOUT_BOOK_SLEEPER" in server.DEFAULT_ON and "SCOUT_BOOK_DABBLE" in server.DEFAULT_ON   # the pollers they need


def test_flag_on_held_row_and_prizepicks_underdog_bytes_unchanged(env, monkeypatch):
    import server
    import workspace_api
    monkeypatch.setenv("SCOUT_BOOK_SLEEPER", "1")
    now = time.time()
    feed = _feed(now)
    feed[0]["over"]["payout"] = feed[0]["under"]["payout"] = 1.35               # both sides priced at 74%: whichever side Grader takes
    bp.state("sleeper").update(at=now, offers=feed)
    before = records(env)
    snap_before = workspace_api.snapshot(server)["body"]
    monkeypatch.setenv("SCOUT_DFS_SLEEPER", "1")
    wb.reset()
    v = _book_board(env)["records"][0]
    assert _held(v["scout"]) and v["extra"]["graded"] == dp.VERSION
    assert records(env) == before and workspace_api.snapshot(server)["body"] == snap_before
