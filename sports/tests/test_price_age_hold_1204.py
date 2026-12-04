"""po-1204 (repair R3, 2026-12-04; owner rule 2026-11-14 "a price too old to use is excluded"). Live 2026-12-04: 82 NFL
DAL at SEA sportsbook quotes last seen 3-12 h earlier still carried 25 A-C letters and 28 stakes - no grading path read a
quote's own age. A non-pick'em quote whose price Grader last observed more than gradecore.market_tools.EV_STALE_S (30 min)
before the build is held: no side, letter, stake or leg; chances and the forecast untouched; an existing hold keeps its code;
pick'em quotes are never touched. SPORTS_PRICE_AGE_HOLD_1204=0 restores the old behaviour exactly."""
import copy

import pytest

from gradecore import market_tools
from sports import board_view, containment, snapshots
from sports.model import chance_cal

SHIPPED = dict(containment.OWNER_RELEASE)
NOW = "2026-12-04T06:12:00Z"
OLD = "2026-12-04T01:27:34Z"                 # the live FanDuel DAL at SEA sighting (4.7 h before the build)
TEXT = "Held: this price was last checked more than 30 minutes ago"
L10 = [5, 5, 0, 10]


@pytest.fixture(autouse=True)
def released(monkeypatch):
    monkeypatch.setattr(containment, "OWNER_RELEASE", dict(SHIPPED))
    monkeypatch.delenv("SPORTS_CHANCE_CAL", raising=False)
    monkeypatch.delenv("SPORTS_PRICE_AGE_HOLD_1204", raising=False)
    containment.reset_cache()
    chance_cal.reset_cache()
    yield
    containment.reset_cache()
    chance_cal.reset_cache()


def _bk(o, u):
    return [{"side": "over", "offered": True, "price_format": "decimal", "price": o},
            {"side": "under", "offered": True, "price_format": "decimal", "price": u}]


PICK = [{"side": "over", "offered": True}, {"side": "under", "offered": True}]


def _q(rid, platform, fid, sides, seen, line=7.5):
    return {"record_id": rid, "platform": platform, "line": line, "variant": "main" if platform not in ("prizepicks", "underdog")
            else "standard", "promotional": False, "availability": "open", "sides": sides, "last_seen_at": seen,
            "source_updated_at": None, "gradable": True, "forecast_id": fid}


def _fc(fid, line=7.5, po=0.3367, pu=0.6633, mu=6.92):
    return {"forecast_id": fid, "kind": "scout", "model_version": "sm-1", "line": line, "p_over": po, "p_under": pu,
            "p_push": 0.0, "projection_mean": mu, "forecast_at": "2026-12-01T18:16:48Z", "detail": {}}


def _world(seen_book=OLD, seen_pick=OLD, book="fanduel"):
    """CeeDee Lamb receptions 7.5 (the live row): a near-even book price (2.10 / 1.68) and two pick'em lines."""
    forecasts = {k: _fc(k) for k in ("fbk", "fpp", "fud")}
    row = {"key": "nfl:e1|p1|rec|full_game", "event_id": "nfl:e1", "player_id": "p1", "player": "CeeDee Lamb", "stat": "rec",
           "quotes": [_q("bk", book, "fbk", _bk(2.10, 1.684932), seen_book),
                      _q("pp", "prizepicks", "fpp", PICK, seen_pick), _q("ud", "underdog", "fud", PICK, seen_pick)],
           "kalshi": [], "alternates": [], "market": {"at": {}}}
    view = {"lines": {"7.5": L10 + L10}, "played": 40, "to10": "2026-11-30T00:00:00Z"}
    return row, forecasts, view


def _x(league="nfl", **kw):
    row, forecasts, view = _world(**kw)
    log = snapshots.guard_row(league, row, forecasts, view, NOW)
    return {q["record_id"]: q["x"] for q in row["quotes"]}, log, row, forecasts


def test_limit_is_the_existing_sportsbook_constant():
    assert board_view.price_max_age_s() == float(market_tools.EV_STALE_S) == 1800.0
    assert board_view.PRICE_AGE_TEXT == TEXT and board_view.SANITY_TEXT["price_old"] == TEXT
    assert board_view.PRICE_AGE_VERSION == "po-1204"


def test_hub_copies_match_sports():
    """Sports' half of the hub == Sports check (workspace_sports keeps copies; tests/test_price_age_hold_hub_1204.py
    test_hub_constants_match_sports holds the hub to these same literals - tests/ never imports sports)."""
    assert (board_view.PRICE_AGE_CODE, board_view.PRICE_AGE_VERSION, board_view.PRICE_CLAMP_S) == ("price_old", "po-1204", 300)
    assert board_view.PRICE_AGE_TEXT == TEXT
    assert board_view.price_max_age_s() == float(board_view.PRICE_MAX_AGE_S) == float(market_tools.EV_STALE_S) == 1800.0
    assert set(board_view.N4_SPLIT_LEAGUES) == {"nba"}


@pytest.mark.parametrize("cw", ["1", "0"])
def test_old_book_price_is_held_and_pickem_is_untouched(cw, monkeypatch):
    # combined-1204 merge: cw-1204b (SPORTS_CW_ALL_HELD, default on) also stamps "wh" on every held NFL / NBA quote, a
    # price_old hold included (the hub withholds it either way); SPORTS_CHANCE_WITHHOLD=0 gives main's po-1204 stamp exactly.
    monkeypatch.setenv("SPORTS_CHANCE_WITHHOLD", cw)
    x, log, _, _ = _x()
    assert x["bk"] == {"b": "price_old", "t": TEXT, "v": "po-1204",          # NFL: no hs (as every NFL hold)
                       **({"wh": "cw-1204b"} if cw == "1" else {})}
    for k in ("ln", "gr", "e", "g"):
        assert k not in x["bk"]
    assert x["pp"].get("ln") == "under" and x["pp"].get("gr") in ("A", "B", "C") and "b" not in x["pp"]
    assert x["ud"].get("ln") == "under" and "b" not in x["ud"]
    assert [(e["record_id"], e["forecast_id"], e["reason"], e["rule"]) for e in log] == [("bk", "fbk", "price_old", "po-1204")]


def test_fresh_book_price_keeps_its_letter():
    x, log, _, _ = _x(seen_book="2026-12-04T06:02:00Z")
    assert "b" not in x["bk"] and x["bk"]["ln"] == "under" and x["bk"]["gr"] in ("A", "B", "C")
    assert log == []


@pytest.mark.parametrize("seen,held", [("2026-12-04T05:42:00Z", False),     # exactly 30 min: still usable
                                       ("2026-12-04T05:41:59Z", True),      # 30 min 1 s: too old
                                       ("2026-12-04T06:16:00Z", False),     # 4 min ahead (clock skew): fresh
                                       ("2026-12-04T06:20:00Z", True),      # beyond the 5-min clamp: unreadable
                                       (None, True), ("not a time", True)])
def test_age_boundaries(seen, held):
    x, _, _, _ = _x(seen_book=seen)
    assert (x["bk"].get("b") == "price_old") is held, x["bk"]


@pytest.mark.parametrize("book", ["betrivers", "unibet_au", "oddsapi:draftkings", "polymarket"])
def test_every_non_pickem_platform_is_covered(book):
    x, _, _, _ = _x(book=book)
    assert x["bk"]["b"] == "price_old"


def test_nba_hold_keeps_the_inspectable_side():
    x, _, _, _ = _x(league="nba")
    assert x["bk"]["b"] == "price_old" and x["bk"].get("hs") == "under" and "ln" not in x["bk"]


def test_an_existing_hold_keeps_its_code():
    row, forecasts, view = _world()
    row["quotes"][0]["sides"] = _bk(7.0, 1.10)                     # long odds: cap-3 holds it first
    snapshots.guard_row("nfl", row, forecasts, view, NOW)
    assert row["quotes"][0]["x"]["b"] == "cap"


def test_chances_and_forecasts_are_untouched_and_the_board_quote_carries_the_hold():
    row, forecasts, view = _world()
    before = copy.deepcopy(forecasts)
    snapshots.guard_row("nfl", row, forecasts, view, NOW)
    assert forecasts == before
    c = snapshots.compact_quote(row["quotes"][0])
    assert c["x"]["b"] == "price_old" and c["t"] == OLD and c["d"] == [2.10, 1.684932]


def test_as_shown_entry_records_the_hold_not_a_letter():
    row, forecasts, view = _world()
    snapshots.guard_row("nfl", row, forecasts, view, NOW)
    e = {a["record_id"]: a for a in snapshots.as_shown_entries("nfl", [row], forecasts, NOW)}
    assert e["bk"]["side"] is None and e["bk"]["grade"] is None and e["bk"]["chance"] is None
    assert e["bk"]["reason"] == "hold:price_old" and e["bk"]["versions"].get("hold") == "po-1204"
    assert e["pp"]["grade"] in ("A", "B", "C")


def test_sanity_keys_carry_the_hold_for_tracked_picks(tmp_path):
    x, log, row, _ = _x()
    snapshots.write_sanity(tmp_path, log, {"league": "nfl", "built_at": NOW}, [row])
    import json
    d = json.loads((tmp_path / "sanity.json").read_text(encoding="utf-8"))
    assert ["bk", "fbk", "price_old"] in d["keys"] and d["reasons"] == {"price_old": 1}


def test_rollback_restores_the_old_answer_exactly(monkeypatch):
    fresh, flog, _, _ = _x(seen_book=NOW, seen_pick=NOW)
    monkeypatch.setenv("SPORTS_PRICE_AGE_HOLD_1204", "0")
    old, olog, _, _ = _x()
    assert old == fresh and olog == flog == []
