"""SCOUT_AB_LETTERS_0101: Auto-build builds from the letters the board shows (owner, Dec 31 2026: "something broke auto build fix it and
make sure it works for all sports"). With the offered-price switches on as live (SCOUT_PRICE_GUARD, SCOUT_SELECTION_PRICE, SCOUT_GRADE_VALUE)
every sport's pool was empty or near it. Real routes over HTTP: made slip -> recheck -> Track -> receipt; exactly "0" = the rule before."""
import json
from datetime import datetime, timedelta, timezone

import pytest

import autobuild_entry
import gen_sports
import offer_sizing as sz
import slip_quality as sq
import server
import workspace_api
from tests.test_every_track_1223 import mine
from tests.test_gen_board_letters_1224 import (  # noqa: F401
    env, make, nba, picks, put, recheck, rows, seen, wire,
)
from tests.test_gen_sports_1223 import board_row, every, gen, ns, up  # noqa: F401
from tests.test_gen_sports_1223 import make as make_new, recheck as recheck_new, wire as wire_new
from tests.test_workspace_all_sports import track

SWITCH = "SCOUT_AB_LETTERS_0101"


def flip(monkeypatch, value):
    """The switch is read at a start on Render; here the kept pools and answers of the other rule are dropped by hand."""
    monkeypatch.setenv(SWITCH, value)
    workspace_api._SLIP_POOL.clear()
    workspace_api._SLIP_RESERVE.clear()
    for k in [k for k in server._RESULTS if k[0] == "ws_gen"]:
        server._RESULTS.pop(k, None)


def said(checks, shown=()):
    return ([(p.get("code"), p.get("text")) for v in checks.values() for p in v["problems"]],
            [{k: r["scout"].get(k) for k in ("grade", "units", "units_model", "no_stake", "stake_basis", "ga", "ap", "stake_reason")} for r in shown])


@pytest.fixture
def live(monkeypatch):
    """The web service's offered-price switches, as they are on since Dec 28."""
    for k in ("SCOUT_PRICE_GUARD", "SCOUT_SELECTION_PRICE", "SCOUT_GRADE_VALUE"):
        monkeypatch.setenv(k, "1")
    monkeypatch.setenv(SWITCH, "1")


def zero(reason, text, **more):
    return dict(dict(side="over", grade="B", units=0., units_model=0., p_side=.6, p_over=.6, p_under=.4, no_stake=reason,
                     stake_reason=text + " Stake 0U.", sizing=dict(version=sz.VERSION, reason=reason, side="over")), **more)


PASS = [zero("price_pending", sz.PRICE_PENDING),
        zero("entry_price", "PrizePicks Power 2-pick reference needs 57.74%. The estimate is 56.88% excluding pushes."),
        zero("entry_price", "The original estimate of 56.10% does not clear 57.74% on this offer."),
        zero("model_hold", sq.ALLOCATED_ZERO),
        zero("price_pending", sz.PRICE_PENDING, ga="ga-1")]
STAY = [zero("model_hold", "Research only."), zero("model_hold", "The model has a hold on this offer."),
        zero("model_hold", "The original forecast favors the other side."),
        zero("comparison", sz.COMPARISON, ap="books"), zero("source_only", "This estimate lacks a priced forecast."),
        zero("price_pending", sz.PRICE_PENDING, ap="form"), zero("entry_price", "PrizePicks needs 57.7% per pick.", ap="model+books"),
        zero("price_old", "This offer or its supporting data is no longer current."),
        *(zero("price_pending", sz.PRICE_PENDING, **{k: True}) for k in sq._HELD_KEYS),
        zero("price_pending", sz.PRICE_PENDING, pe=False), zero("price_pending", sz.PRICE_PENDING, offer_fact={"actionable": False}),
        zero("price_pending", sz.PRICE_PENDING, sizing=dict(version=sz.VERSION, reason="price_pending", side="under")),
        zero("price_pending", "Research only."),
        *(dict(side="over", grade="A", units=0., no_stake=r, stake_reason="Research only. Stake 0U.")
          for r in ("grade_only", "unmatched_forecast", "missing_history", "pair_research", "model_zero", "cs2_history", "no_edge", "push_basis"))]


def test_only_a_zero_the_price_check_alone_wrote_is_set_aside(monkeypatch):
    monkeypatch.setenv(SWITCH, "1")
    assert sq.letters_on() and all(sq.price_zero(s) for s in PASS)
    assert not any(sq.price_zero(s) for s in STAY)
    for v in ("0",):
        monkeypatch.setenv(SWITCH, v)
        assert not sq.letters_on() and not any(sq.price_zero(s) for s in PASS)
    for v in ("", "1", "off", "false", " 1 "):                      # exactly "0" is the only way back
        monkeypatch.setenv(SWITCH, v)
        assert sq.letters_on()
    monkeypatch.delenv(SWITCH)
    assert sq.letters_on()


def rec_of(sc, sport="nfl", **more):
    start = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
    return dict(dict(sport=sport, state=dict(kind="ok"), scout=dict(sc, validation=dict(kind="research"), projection=60.),
                     offer=dict(platform="prizepicks", offer_id="o1", line=50.5, revision="r", over=dict(offered=True), under=dict(offered=True)),
                     event=dict(id="e1", start_utc=start), market=dict(stat="rec_yds", period="game", line_type="standard"),
                     player=dict(name="A Player", key="a-player", team="AAA")), **more)


@pytest.mark.parametrize("sc", PASS[:4])
def test_a_sports_own_letter_at_0u_is_a_leg_again_and_a_held_one_never(monkeypatch, sc):
    now = datetime.now(timezone.utc)
    for k in ("SCOUT_PRICE_GUARD", "SCOUT_SELECTION_PRICE", "SCOUT_GRADE_VALUE", "SLIP_QUALITY_V2"):
        monkeypatch.setenv(k, "1")
    monkeypatch.setenv(SWITCH, "1")
    native, newer = rec_of(sc), rec_of(dict(sc, ga="ga-1"), sport="nhl", pick_ok=True, result_ok=True)
    board = rec_of(dict(sc, ga="ga-1"), gen_board=True, pick_ok=True, result_ok=True)
    for r in (native, newer, board):
        assert not sq.stake_denied(r, letters=True) and sq.exclusion(r, now, None, True, letters=True) is None
        assert sq.exclusion(r, now, None, True) is not None          # no caller but Auto-build gets the letters rule
        assert sq.pool([r], now=now, research_ok=True)[0]
    assert gen_sports.letter_ok(board, letters=True) and not gen_sports.letter_ok(board)
    for bad in STAY:
        for r in (rec_of(bad), rec_of(bad, sport="nhl", pick_ok=True, result_ok=True), rec_of(bad, gen_board=True, pick_ok=True, result_ok=True)):
            assert sq.exclusion(r, now, None, True, letters=True) is not None, bad
            assert not sq.pool([r], now=now, research_ok=True)[0]
        assert not gen_sports.letter_ok(rec_of(bad), letters=True)
    monkeypatch.setenv(SWITCH, "0")
    for r in (native, newer, board):
        assert sq.exclusion(r, now, None, True, letters=True) == "no_stake" and not gen_sports.letter_ok(r, letters=True)


def test_the_price_screens_of_dec_27_28_are_under_the_switch(monkeypatch):
    for k in ("SCOUT_SELECTION_PRICE", "SCOUT_GRADE_VALUE"):
        monkeypatch.setenv(k, "1")
    monkeypatch.setenv(SWITCH, "1")
    assert not sq.priced(letters=True) and autobuild_entry.screen("prizepicks", "power", 2, []) is None
    assert sq.book_floor("nfl", "none", letters=True) == sq.SHARP_DISAGREE_FAIR_P
    assert sq.priced() and sq.book_floor("nfl", "none") == .5          # everyone else: today's pricing, whatever the switch says
    monkeypatch.setenv(SWITCH, "0")
    assert sq.priced(letters=True) and autobuild_entry.screen("prizepicks", "power", 2, []) is not None and sq.book_floor("nfl", "none", letters=True) == .5
    assert sq.priced() and sq.book_floor("nfl", "none") == .5
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "0")
    assert not sq.priced(letters=True) and not sq.priced()


# ------------------------------------------------------------------------------------------------------------- the whole way
@pytest.mark.parametrize("sport", ["nhl", "cfb"])
def test_a_board_stake_over_a_model_0u_builds_checks_and_tracks_at_the_boards_stake(gen, live, monkeypatch, sport):
    flip(monkeypatch, "0")
    up(gen, monkeypatch, sport, p_over=.7)
    st, doc = make_new(gen, sport)
    assert st == 200 and not doc["slips"], doc                       # Dec 28 - 31: the board prints A with a stake and no slip comes out
    flip(monkeypatch, "1")
    st, doc = make_new(gen, sport)
    assert st == 200 and len(doc["slips"]) == 2, doc
    slip = doc["slips"][0]
    shown = [board_row(gen, l) for l in slip["legs"]]
    assert all(r["scout"]["grade"] in sq.NEWER_GRADES and r["market"]["line_type"] == "standard" for r in shown)
    legs = [wire_new(gen, l) for l in slip["legs"]]
    chk = recheck_new(gen, legs)
    assert all(v["ok"] for v in chk["legs"].values()), said(chk["legs"], shown)
    for l, r in zip(legs, shown):
        assert chk["legs"][l["id"]]["current"]["shown"]["units"] == r["scout"]["units"]          # never a stake the board does not print
    st, got = track(gen, legs, "prizepicks", "power")
    if st != 200:                                                     # the whole refusal, not pytest's short form of it
        pytest.fail(f"Track {st}: " + json.dumps([said(got.get("legs") or {}, shown), got.get("entries"), got.get("error")], default=str)[:6000])
    kept = {x["id"]: x for x in mine(gen)["receipts"]}
    for rc, r in zip(got["receipts"], shown):
        assert (kept[rc["id"]]["grade"], kept[rc["id"]]["units"]) == (r["scout"]["grade"], r["scout"]["units"])   # the stake the board prints, 0U included
    flip(monkeypatch, "0")                                            # the way back: no slip again
    st, doc = make_new(gen, sport)
    assert st == 200 and not doc["slips"], doc


@pytest.mark.parametrize("app, kind", [("prizepicks", "power"), ("underdog", "standard")])
def test_a_sports_own_letter_the_price_check_put_at_0u_builds_and_checks(nba, live, monkeypatch, app, kind):
    monkeypatch.setenv(SWITCH, "0")
    put(nba, rows(own=6, p=.56 if app == "prizepicks" else .53))
    st, doc = make(nba, platform=app, type=kind)
    assert st == 200 and not picks(doc), doc
    was = [seen(nba, who=f"Player {i}", book=app) for i in range(10, 16)]
    assert all(r["scout"]["grade"] in ("A", "B") and r["scout"]["units"] == 0 and r["scout"]["no_stake"] == "entry_price" for r in was), said({}, was)
    flip(monkeypatch, "1")
    st, doc = make(nba, platform=app, type=kind)
    assert st == 200 and len(doc["slips"]) == 2, (doc, said({}, was))
    now = [seen(nba, l) for l in doc["slips"][0]["legs"]]
    assert [r["scout"] for r in now] == [next(w for w in was if w["offer"]["offer_id"] == r["offer"]["offer_id"])["scout"] for r in now]   # nothing on the board moved
    checks = recheck(nba, [wire(r) for r in now])
    assert len(checks) == 2 and all(v["ok"] for v in checks.values()), said(checks, now)
    put(nba, rows(x={"b": "av_out", "t": "Ruled out of this game"}))                     # a held pick stays out under the new rule
    st, doc = make(nba, platform=app, type=kind)
    assert st == 200 and not picks(doc)
