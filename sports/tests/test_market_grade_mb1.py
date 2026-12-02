"""mb-1 market-side grade (SPORTS_MARKET_GRADE, default OFF).

Flag off: every snapshot file is byte-identical to the one main (4b97fa1b) wrote for the same world (saved fixture
sports/tests/fixtures/mb1_flag_off/). Flag on: side / chance / letter bands from the market's no-vig chance, the
disagreement cap at C, 0U outside the tested NBA stats, no N4 on pick'em, books / exchanges / other variants unchanged.
"""
import json
import re
from pathlib import Path

import pytest

from sports import board_view, grade_rules, picks, snapshots, store
from sports.slips import pool
from sports.tests import slip_world as w

FIX = Path(__file__).resolve().parent / "fixtures" / "mb1_flag_off"
TIMING = ("build_s", "build_rss_mb", "build_stage_s")
_BUILT = re.compile(rb'"built_at": ?"[^"]*"')                    # wall-clock build time (the only non-input field)


def _norm(b):
    return _BUILT.sub(b'"built_at":"<built>"', b)


@pytest.fixture
def con():
    c = store.connect()
    yield c
    c.close()


@pytest.fixture(autouse=True)
def _flag_clean(monkeypatch):
    for k in ("SPORTS_MARKET_GRADE", "SPORTS_CONTAIN_NBA", "SPORTS_CONTAIN_NFL", "NBA_POINTS_NOLETTER"):
        monkeypatch.delenv(k, raising=False)


def mk(po, n=2):
    """A consensus market view (market_view via market.consensus): UNCONDITIONAL po / pu / pp, here at a half line
    (pp = 0)."""
    return {"po": po, "pu": round(1 - po, 6), "pp": 0.0, "n": n}


# ------------------------------------------------------------------------------------------------- switch
@pytest.mark.parametrize("v,nba,nfl", [("", False, False), ("0", False, False), ("off", False, False),
                                       ("garbage", False, False), ("1", True, True), ("on", True, True),
                                       ("nba", True, False), ("nba,nfl", True, True), ("nfl", False, True)])
def test_switch_values(monkeypatch, v, nba, nfl):
    monkeypatch.setenv("SPORTS_MARKET_GRADE", v)
    assert (board_view.market_grade_on("nba"), board_view.market_grade_on("nfl")) == (nba, nfl)
    assert board_view.market_grade_on("soccer") is False


def test_flag_off_mb_x_is_none():
    assert board_view.mb_x("nba", "points", "prizepicks", "standard", {"over", "under"}, mk(0.62), None) is None


# ------------------------------------------------------------------------------------------------- side / chance / letter
@pytest.mark.parametrize("po,side,pl,letter", [(0.62, "over", 0.62, "A"), (0.38, "under", 0.62, "A"),
                                               (0.60, "over", 0.60, "A"), (0.57, "over", 0.57, "B"),
                                               (0.5559, "over", 0.5559, "B"), (0.54, "over", 0.54, "C"),
                                               (0.46, "under", 0.54, "C"), (0.52, "over", 0.52, "Lean")])
def test_side_chance_and_bands(po, side, pl, letter):
    x = board_view.market_grade("nba", "points", mk(po))
    assert (x["ln"], x["pl"], x["gr"]) == (side, round(pl, 4), letter)
    assert x["v"] == board_view.CONF_VERSION and x["mb"] == "mb-1" and x["pm"] == x["pl"] and x["mn"] == 2
    assert x["gp"] == board_view.GRADE_POLICY and "e" not in x and "s" not in x and x["c"] is None
    assert x["mo"] is None and x["ms"] is None and "mx" not in x and x["mz"] == 1 and x["pp"] == 0.0


def test_letter_uses_the_shared_bands():
    from sports.model import grade_policy
    for p in (0.53, 0.5345, 0.55, 0.5559, 0.59, 0.60, 0.75):
        assert board_view.market_grade("nba", "points", mk(p))["gr"] == grade_policy.band(p)


def test_points_noletter_option_still_applies(monkeypatch):
    monkeypatch.setenv("NBA_POINTS_NOLETTER", "1")
    assert board_view.market_grade("nba", "points", mk(0.65))["gr"] == "Lean"
    assert board_view.market_grade("nba", "rebounds", mk(0.65))["gr"] == "A"


# ------------------------------------------------------------------------------------------------- disagreement cap
def test_model_agrees_keeps_letter_and_records_both_chances():
    x = board_view.market_grade("nba", "points", mk(0.63), po=0.58, pu=0.42, mu=21.0, line=20.5)
    assert (x["ln"], x["gr"], x["mo"], x["ms"]) == ("over", "A", 0.58, "over") and "mx" not in x


@pytest.mark.parametrize("pm,capped", [(0.63, "C"), (0.57, "C"), (0.54, "C"), (0.52, "Lean")])
def test_model_disagrees_caps_at_c_lean_stays_lean(pm, capped):
    x = board_view.market_grade("nba", "points", mk(pm), po=0.45, pu=0.55, mu=19.0, line=20.5)
    assert x["ms"] == "under" and x["ln"] == "over" and x["gr"] == capped and x["pl"] == round(pm, 4)
    assert x["mo"] == 0.45
    assert ("mx" in x) == (capped == "C" and pm >= 0.5559)


def test_model_side_without_lean_of_uses_higher_shown_chance():
    # lean_of is None (P(Over) > 50% but the mean sits under the line): the higher shown chance is the model's side
    assert board_view.lean_of(0.52, 0.48, 19.0, 20.5) is None
    x = board_view.market_grade("nba", "points", mk(0.37), po=0.52, pu=0.48, mu=19.0, line=20.5)
    assert x["ln"] == "under" and x["ms"] == "over" and x["gr"] == "C" and x["mx"] == 1


def test_model_exact_tie_has_no_side_and_no_cap():
    x = board_view.market_grade("nba", "points", mk(0.62), po=0.5, pu=0.5, mu=20.5, line=20.5)
    assert x["ms"] is None and x["gr"] == "A"


def test_sanity_held_model_is_not_read(monkeypatch):
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    x = board_view.mb_x("nba", "points", "prizepicks", "standard", {"over", "under"}, mk(0.62), None,
                        0.1, 0.9, 0.05, 20.5, model_held=True)
    assert x["gr"] == "A" and x["mo"] is None and x["ms"] is None


# ------------------------------------------------------------------------------------------------- stakes
@pytest.mark.parametrize("lg,stat", [("nba", "points"), ("nba", "rebounds"), ("nba", "assists"), ("nba", "threes"),
                                     ("nba", "pra"), ("nba", "steals"), ("nba", "stocks"), ("nfl", "rec"), ("nfl", "pass_yds")])
def test_every_mb_letter_is_zero_units(lg, stat):
    # Codex decision 2026-12-02: MB_STAKED is empty - experimental, every market-graded letter shows at 0U
    assert board_view.MB_STAKED == {} and not board_view.mb_staked(lg, stat)
    x = board_view.market_grade(lg, stat, mk(0.62))
    assert x["mz"] == 1 and x["gr"] == "A"


# ------------------------------------------------------------------------------------------------- eligibility
@pytest.mark.parametrize("plat,var,off,promo,ok", [
    ("prizepicks", "standard", {"over", "under"}, False, True),
    ("underdog", "balanced", {"over", "under"}, False, True),
    ("prizepicks", "goblin", {"over"}, False, False),
    ("prizepicks", "demon", {"over", "under"}, False, False),
    ("prizepicks", "standard", {"over"}, False, False),
    ("underdog", "one_sided", {"over"}, False, False),
    ("underdog", "alternate", {"over", "under"}, False, False),
    ("underdog", "balanced", {"over", "under"}, True, False),
    ("fanduel", "main", {"over", "under"}, False, False),
    ("polymarket", "ladder_rung", {"over", "under"}, False, False),
    ("kalshi", "ladder_rung", {"over", "under"}, False, False)])
def test_only_pickem_standard_two_sided_quotes(monkeypatch, plat, var, off, promo, ok):
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    x = board_view.mb_x("nba", "points", plat, var, off, mk(0.62), None, promotional=promo)
    assert (x is not None) == ok


def test_no_market_chance_no_mb(monkeypatch):
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    for c in (None, {}, {"po": 0.6, "pu": 0.4, "n": 0}, {"po": None, "pu": 0.4, "n": 2}):
        assert board_view.mb_x("nba", "points", "prizepicks", "standard", {"over", "under"}, c, None) is None


def test_containment_kill_switch_wins(monkeypatch):
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    monkeypatch.setenv("SPORTS_CONTAIN_NBA", "1")
    from sports import containment
    containment.reset_cache()
    try:
        prior, _ = board_view.quote_x("nba", "points", 0.6, 0.4, 22.0, 20.5, mk(0.62), platform="prizepicks")
        assert prior["b"] == "gate"
        assert board_view.mb_x("nba", "points", "prizepicks", "standard", {"over", "under"}, mk(0.62), prior) is None
    finally:
        containment.reset_cache()


# ------------------------------------------------------------------------------------------------- guard_row (snapshot)
def _row(platform="prizepicks", variant="standard", sides=("over", "under"), po_mk=0.63, fc=True, stat="points"):
    q = {"record_id": "r1", "platform": platform, "variant": variant, "line": 20.5, "promotional": False,
         "sides": [{"side": s, "offered": s in sides, "price_format": None, "price": None} for s in ("over", "under")]}
    if fc:
        q["forecast_id"] = "f1"
    row = {"key": "k", "event_id": "nba:espn:1", "player_id": "p", "player": "P", "stat": stat,
           "market": {"l": 20.5, "c": None, "at": {"r1": mk(po_mk, 3)}}, "quotes": [q], "kalshi": [], "alternates": []}
    forecasts = {"f1": {"forecast_id": "f1", "kind": "scout", "p_over": 0.58, "p_under": 0.42, "p_push": 0.0,
                        "projection_mean": 21.4, "model_version": "sm-x", "detail": {}}}
    return row, q, forecasts


def test_no_n4_on_pickem(monkeypatch):
    # the model leans Over 58% while the market prices Over 63%: N4 drops it today; mb-1 grades the market's Over
    row, q, fcs = _row()
    snapshots.guard_row("nba", row, fcs, None, "2026-02-01T00:00:00Z")
    assert q["x"]["ln"] is None and q["x"]["cw"] == ["No lean"]               # flag off: N4 as today
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    snapshots.guard_row("nba", row, fcs, None, "2026-02-01T00:00:00Z")
    x = q["x"]
    assert (x["ln"], x["pl"], x["gr"], x["mo"], x["ms"], x["mn"]) == ("over", 0.63, "A", 0.58, "over", 3)


def test_market_only_row_without_forecast(monkeypatch):
    # the shipped owner release (ct-1b) is on in production; the test world runs the legacy rule (NBA combos contained)
    from sports import containment
    monkeypatch.setattr(containment, "OWNER_RELEASE", {"nba": {"rule": "ct-1b"}})
    containment.reset_cache()
    row, q, fcs = _row(fc=False, stat="pra")
    snapshots.guard_row("nba", row, fcs, None, "2026-02-01T00:00:00Z")
    assert "x" not in q                                                      # flag off: no x, as today
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    snapshots.guard_row("nba", row, fcs, None, "2026-02-01T00:00:00Z")
    assert q["x"]["ln"] == "over" and q["x"]["gr"] == "A" and q["x"]["mz"] == 1 and q["x"]["mo"] is None


def test_availability_hold_still_wins(monkeypatch):
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    row, q, fcs = _row()
    snapshots.guard_row("nba", row, fcs, None, "2026-02-01T00:00:00Z", avail="av_out")
    assert q["x"].get("b") and not q["x"].get("ln")
    row, q, fcs = _row(fc=False)
    snapshots.guard_row("nba", row, fcs, None, "2026-02-01T00:00:00Z", avail="av_out")
    assert q["x"].get("b") and not q["x"].get("mb")


@pytest.mark.parametrize("plat,var", [("fanduel", "main"), ("prizepicks", "goblin")])
def test_books_and_other_variants_unchanged(monkeypatch, plat, var):
    row, q, fcs = _row(platform=plat, variant=var)
    snapshots.guard_row("nba", row, fcs, None, "2026-02-01T00:00:00Z")
    before = json.dumps(q.get("x"), sort_keys=True)
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    snapshots.guard_row("nba", row, fcs, None, "2026-02-01T00:00:00Z")
    assert json.dumps(q.get("x"), sort_keys=True) == before


def test_marks_carry_mb_only_when_on(monkeypatch):
    row, q, fcs = _row()
    snapshots.guard_row("nba", row, fcs, None, "2026-02-01T00:00:00Z")
    assert grade_rules.marks_of([row]) == {}
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    snapshots.guard_row("nba", row, fcs, None, "2026-02-01T00:00:00Z")
    assert grade_rules.marks_of([row]) == {"r1": {"gr": "A", "ln": "over", "mb": "mb-1", "pl": 0.63, "pp": 0.0, "mz": 1}}


# ------------------------------------------------------------------------------------------------- slip pool / picks
def test_pool_leg_takes_the_market_side_and_chance(con, monkeypatch):
    got = w.world(con, [("barnes", "TOR", 1, "over", 0.56), ("ok", "BOS", 3, "under", 0.60)])
    rb, rok = got["barnes"][0], got["ok"][0]
    boards = [{"markets": [{"mk": {"l": 20.5, "c": {"po": 0.663, "pu": 0.337, "n": 2}, "at": {}}, "q": [{"r": rb, "l": 20.5}]},
                           {"mk": {"l": 20.5, "c": {"po": 0.45, "pu": 0.55, "n": 1}, "at": {}}, "q": [{"r": rok, "l": 20.5}]}]}]
    m = pool.market_by_record(boards)
    p0 = pool.build(con, "nba", "underdog", now=w.NOW, market_at=m)
    assert {l["player_id"].split(":")[-1] for l in p0["legs"]} == {"ok"}          # flag off: N4 drops barnes
    marks = {rb: {"gr": "A", "ln": "over", "mb": "mb-1", "pl": 0.663, "pp": 0.0}}
    monkeypatch.setattr(grade_rules, "marks", lambda lg: marks)
    monkeypatch.setattr(board_view, "MB_STAKED", {"nba": ("points",)})            # a hypothetical staked mark: the leg path
    p1 = pool.build(con, "nba", "underdog", now=w.NOW, market_at=m)
    assert {l["player_id"].split(":")[-1] for l in p1["legs"]} == {"ok"}          # marks ignored while the switch is off
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    p2 = pool.build(con, "nba", "underdog", now=w.NOW, market_at=m)
    legs = {l["player_id"].split(":")[-1]: l for l in p2["legs"]}
    assert set(legs) == {"barnes", "ok"}
    b = legs["barnes"]
    assert (b["side"], round(b["p_win"], 3), round(b["p_loss"], 3), b["research_grade"]) == ("over", 0.663, 0.337, "A")


def test_tracked_pick_letter_follows_the_board_mark(monkeypatch):
    class F:
        p_over, p_under, projection_mean, line, stat, forecast_id, model_version = 0.45, 0.55, 19.0, 20.5, "points", "f", "sm-1"
    marks = {"r1": {"gr": "C", "ln": "over", "mb": "mb-1", "pl": 0.62}}
    monkeypatch.setattr(grade_rules, "marks", lambda lg: marks)
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    assert picks.research_grade(F, "over", "nba", rid="r1") == "C"
    assert picks.research_grade(F, "under", "nba", rid="r1") is None


# ------------------------------------------------------------------------------------------------- flag off = main's bytes
def _snapshot_files(root):
    out = {}
    for p in sorted(Path(root).rglob("*")):
        if p.is_file():
            rel = p.relative_to(root).as_posix()
            b = p.read_bytes()
            if rel.endswith("manifest.json"):
                d = json.loads(b)
                for k in TIMING:
                    d.pop(k, None)
                b = json.dumps(d, sort_keys=True).encode()
            out[rel] = b
    return out


def build_world_snapshot(tmp_path, monkeypatch):
    """The books end-to-end world (test_integration_books_e2e): a PrizePicks P00 points 17.5 quote with an sm-1 forecast
    and a FanDuel book quote at the same line -> a snapshot built at 21:05 (the book quote is 10 min old: mv-1 market
    chance at the PrizePicks line). -> the snapshot root."""
    from sports import net
    from sports.books import providers, sources
    from sports.books import worker as book_worker
    from sports import worker as canonical
    from sports.model import forward
    from sports.tests import test_integration_books_e2e as e2e
    from datetime import datetime, timezone
    hcon = e2e._fit(tmp_path, monkeypatch)
    monkeypatch.setattr(providers, "PROVIDERS", {"fanduel": e2e.OneBookFeed()})
    monkeypatch.setattr(providers, "BLOCKED", {})
    monkeypatch.setattr(book_worker.canon, "keys_for", lambda lg, prov, evs, now=None:
                        {e.provider_event_id: "espn:1" for e in evs})
    monkeypatch.setattr(book_worker, "_now", lambda: datetime(2026, 1, 31, 20, 55, tzinfo=timezone.utc))

    def no_network(*a, **k):
        raise ConnectionError("network disabled in this test")
    monkeypatch.setattr(net, "get", no_network)
    snap = tmp_path / "snap"
    with store.opened(tmp_path / "canonical.db") as scon:
        e2e._world(scon)
        resolver, _ = sources.resolver_from_store(scon, "nba")
        canonical._ingest_books(scon, {"key": "nba", "family": "basketball", "name": "NBA"}, resolver)
        forward.forecast_league(scon, hcon, "nba", e2e.FORECAST_AT, log=lambda *x: None)
        snapshots.build(scon, "nba", now="2026-01-31T21:05:00Z", base=snap, history=False)
    return snap / "nba"


@pytest.mark.parametrize("flag", [None, "0"])
def test_flag_off_snapshot_is_byte_identical_to_main(tmp_path, monkeypatch, flag):
    if flag is not None:
        monkeypatch.setenv("SPORTS_MARKET_GRADE", flag)
    got = _snapshot_files(build_world_snapshot(tmp_path, monkeypatch))
    want = {p.relative_to(FIX).as_posix(): p.read_bytes() for p in sorted(FIX.rglob("*")) if p.is_file()}
    assert sorted(got) == sorted(want)
    for k in want:
        assert _norm(got[k]) == _norm(want[k]), k


def test_flag_on_world_grades_the_pickem_quote_by_the_market(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "nba")
    root = build_world_snapshot(tmp_path, monkeypatch)
    board = json.loads((root / "board.json").read_text())
    qs = [q for m in board["markets"] for q in m["q"]]
    pp = [q for q in qs if q["p"] == "prizepicks"]
    fd = [q for q in qs if q["p"] == "fanduel"]
    assert pp and all(q["x"]["mb"] == "mb-1" and q["x"]["ln"] in ("over", "under") for q in pp)
    assert fd and all(not (q.get("x") or {}).get("mb") for q in fd)
    marks = json.loads((root / "grade_marks.json").read_text())["marks"]
    assert set(marks) == {q["r"] for q in pp}


def test_best_prop_never_features_a_zero_unit_market_row(monkeypatch):
    monkeypatch.setenv("NBA_BEST_PROP", "1")
    q0 = {"record_id": "a", "platform": "underdog", "sides": [{"side": "over", "offered": True}, {"side": "under", "offered": True}],
          "x": dict(board_view.market_grade("nba", "pra", mk(0.70)))}
    q1 = {"record_id": "b", "platform": "underdog", "sides": q0["sides"],
          "x": dict(board_view.market_grade("nba", "points", mk(0.58)))}
    rows = [{"event_id": "e", "player_id": "p", "quotes": [q0]}, {"event_id": "e", "player_id": "p", "quotes": [q1]}]
    assert grade_rules.feature_best("nba", rows) == 0                          # every mb-1 row is 0U: none featured
    assert "bp" not in q0["x"] and "bp" not in q1["x"]


# ------------------------------------------------------------------------------------------------- blocker fixes (Codex review 2026-12-02)
def test_containment_holds_market_only_rows_without_a_prior(monkeypatch):
    # reproduced defect: mb_x(..., prior=None) graded while contain_reason held the market
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    monkeypatch.setattr(board_view, "contain_reason", lambda lg, st: "held")
    for prior in (None, {"b": "gate"}, {"ln": "over"}):
        assert board_view.mb_x("nba", "pra", "prizepicks", "standard", {"over", "under"}, mk(0.62), prior) is None


def test_kill_switch_holds_the_no_forecast_snapshot_path(monkeypatch):
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    monkeypatch.setenv("SPORTS_CONTAIN_NBA", "1")
    from sports import containment
    containment.reset_cache()
    try:
        row, q, fcs = _row(fc=False, stat="pra")
        snapshots.guard_row("nba", row, fcs, None, "2026-02-01T00:00:00Z")
        assert not (q.get("x") or {}).get("mb")
    finally:
        containment.reset_cache()


@pytest.mark.parametrize("c", [
    {"po": 1.1, "pu": -0.1, "pp": 0.0, "n": 1}, {"po": 1.1, "pu": -0.1, "n": 1},          # reproduced: out of range
    {"po": 0.7, "pu": 0.4, "pp": 0.0, "n": 2}, {"po": 0.7, "pu": 0.4, "n": 2},             # sums off
    {"po": 0.5, "pu": 0.3, "pp": 0.05, "n": 2}, {"po": 0.6, "pu": 0.4, "pp": 1.0, "n": 2},
    {"po": float("nan"), "pu": 0.4, "pp": 0.0, "n": 2}, {"po": 0.6, "pu": float("inf"), "pp": 0.0, "n": 2},
    {"po": 0.6, "pu": 0.4, "pp": float("nan"), "n": 2}, {"po": 0.6, "pu": 0.4, "pp": 0.0},  # non-finite / no n
    {"po": 0.6, "pu": 0.4, "pp": 0.0, "n": 0}, {"po": "0.6", "pu": 0.4, "pp": 0.0, "n": 2},
    {"po": 0.6, "pu": 0.4, "n": 2, "l": 20.5, "why": "no book passed the 15-minute rule; books' own prices, display only"}])
def test_malformed_or_display_only_market_is_never_graded(monkeypatch, c):
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    assert board_view.market_grade("nba", "points", c, line=20.5, model_pp=0.0) is None
    assert board_view.mb_x("nba", "points", "prizepicks", "standard", {"over", "under"}, c, None, line=20.5) is None


def test_rounding_error_is_normalised_not_rejected():
    x = board_view.market_grade("nba", "points", {"po": 0.605, "pu": 0.4, "pp": 0.0, "n": 2}, line=20.5)
    assert x["ln"] == "over" and x["pl"] == round(0.605 / 1.005, 4) and x["pp"] == 0.0


def test_consensus_push_is_kept_and_the_other_side_is_not_one_minus_p():
    # unconditional consensus at a whole line: po + pu + pp = 1 with a real push chance
    x = board_view.market_grade("nba", "points", {"po": 0.54, "pu": 0.36, "pp": 0.10, "n": 2}, line=20.0)
    assert (x["ln"], x["pl"], x["pp"]) == ("over", 0.54, 0.1)
    assert round(1 - x["pl"] - x["pp"], 4) == 0.36                                  # not 0.46


def test_two_way_conditional_view_uses_the_model_push_on_a_whole_line():
    c = {"po": 0.6, "pu": 0.4, "n": 2}                                               # conditional: no pp
    half = board_view.market_grade("nba", "points", c, line=20.5)
    assert (half["pl"], half["pp"]) == (0.6, 0.0)
    whole = board_view.market_grade("nba", "points", c, line=20.0, model_pp=0.08)
    assert (whole["pl"], whole["pp"]) == (round(0.6 * 0.92, 4), 0.08)
    assert board_view.market_grade("nba", "points", c, line=20.0) is None          # push unknown: unsupported


def test_even_market_has_no_side():
    assert board_view.market_grade("nba", "points", mk(0.5)) is None


def _pool_marks(con, monkeypatch, mark, staked=True):
    got = w.world(con, [("barnes", "TOR", 1, "over", 0.56), ("ok", "BOS", 3, "under", 0.60)])
    rb = got["barnes"][0]
    boards = [{"markets": [{"mk": {"l": 20.5, "c": {"po": 0.663, "pu": 0.337, "n": 2}, "at": {}}, "q": [{"r": rb, "l": 20.5}]}]}]
    m = pool.market_by_record(boards)
    monkeypatch.setattr(grade_rules, "marks", lambda lg: {rb: mark})
    if staked:
        monkeypatch.setattr(board_view, "MB_STAKED", {"nba": ("points",)})
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    p = pool.build(con, "nba", "underdog", now=w.NOW, market_at=m)
    return {l["player_id"].split(":")[-1]: l for l in p["legs"]}, p["excluded"]


def test_pool_leg_keeps_the_push_chance(con, monkeypatch):
    legs, _ = _pool_marks(con, monkeypatch, {"gr": "B", "ln": "over", "mb": "mb-1", "pl": 0.54, "pp": 0.10})
    b = legs["barnes"]
    assert (round(b["p_win"], 3), round(b["p_loss"], 3)) == (0.54, 0.36)


def test_pool_refuses_a_mark_without_a_push_chance(con, monkeypatch):
    legs, excl = _pool_marks(con, monkeypatch, {"gr": "A", "ln": "over", "mb": "mb-1", "pl": 0.663})
    assert "barnes" not in legs and excl.get("market push chance unknown")


@pytest.mark.parametrize("mark", [{"gr": "A", "ln": "over", "mb": "mb-1", "pl": 0.663, "pp": 0.0, "mz": 1},
                                  {"gr": "A", "ln": "over", "mb": "mb-1", "pl": 0.663, "pp": 0.0}])
def test_zero_unit_market_mark_is_never_a_member_leg(con, monkeypatch, mark):
    # the real (empty) MB_STAKED: neither an mz mark nor a mark that lost its mz flag re-stakes through Auto-build
    legs, excl = _pool_marks(con, monkeypatch, mark, staked=False)
    assert "barnes" not in legs and excl.get("held stake (0U)")


# ------------------------------------------------------------------------- Codex code-check findings at dff79f8e (fixes)
def test_flag_off_marks_keep_mains_fields_on_bp1_and_mvlean_marks():
    # finding 1: grade_marks.json with the switch off is main's bytes - "pl" / "pp" / "mz" only on mb-1 marks
    rows = [{"quotes": [{"record_id": "r1", "x": {"ln": "over", "pl": 0.61, "gr": "A", "bp": 1}},
                        {"record_id": "r2", "x": {"ln": "under", "pl": 0.57, "gr": "Lean", "mr": "mvlean-1"}}]}]
    assert grade_rules.marks_of(rows) == {"r1": {"gr": "A", "bp": 1, "ln": "over"},
                                          "r2": {"gr": "Lean", "mr": "mvlean-1", "ln": "under"}}


def _sheet_pf(fc=False):
    from sports.tests.test_sheets import _fc, _q
    q = _q("r1", 20.5, fid="fc-a" if fc else None)
    return {"forecasts": {"fc-a": _fc("fc-a")} if fc else {}, "forecast_detail": {},
            "markets": [{"key": "nba:e1|p1|points|full_game", "event_id": "nba:e1", "player_id": "nba:p1", "player": "K",
                         "position": "C", "team": "NY", "stat": "points", "stat_label": "Points", "primary": True,
                         "capability": "supported", "quotes": [q], "alternates": [],
                         "market": {"l": 20.5, "c": {"po": 0.63, "pu": 0.37, "pp": 0.0, "n": 2, "used": []}, "bk": [],
                                    "at": {}}}]}


def test_sheet_grades_a_market_only_row_like_the_board(monkeypatch):
    # finding 5: a quote with no Grader read gets the board's no-forecast mb-1 grade on the sheet too
    from sports import sheets
    ev = {"nba:e1": {"start_utc": "2099-01-01T00:00:00Z"}}
    m, _, _ = sheets.sheet_markets(_sheet_pf(), [], "prizepicks", ev, "2026-10-23T21:00:00Z")
    assert not m[0]["q"][0].get("x")                                              # switch off: nothing, as main
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    m, _, _ = sheets.sheet_markets(_sheet_pf(), [], "prizepicks", ev, "2026-10-23T21:00:00Z")
    x = m[0]["q"][0]["x"]
    assert (x["mb"], x["ln"], x["pl"], x["gr"], x["mz"]) == ("mb-1", "over", 0.63, "A", 1)
    monkeypatch.setenv("SPORTS_CONTAIN_NBA", "1")                                 # the kill switch holds it here too
    from sports import containment
    containment.reset_cache()
    try:
        m, _, _ = sheets.sheet_markets(_sheet_pf(), [], "prizepicks", ev, "2026-10-23T21:00:00Z")
        assert not (m[0]["q"][0].get("x") or {}).get("mb")
    finally:
        containment.reset_cache()


def _copied(leg):
    side = leg["side"]
    return {"platform": leg["platform"], "record_id": leg["record_id"], "side": side, "forecast_id": leg["forecast_id"],
            "surface": "slip_copy", "grade": leg["research_grade"],
            "shown": {"p_over": leg["p_win"] if side == "over" else leg["p_loss"],
                      "p_under": leg["p_loss"] if side == "over" else leg["p_win"], "p_push": leg["p_push"]},
            **({"basis": "mb-1"} if leg.get("chance_src") == "mb-1" else {})}     # sb-1: as web/sports/slips.js copiedItem


def test_copied_market_leg_is_tracked_with_the_book_price(con, monkeypatch):
    # findings 3 + 4: a copied mb-1 leg (book price + push) is tracked, not refused as display_mismatch; the record keeps
    # the shown market chances and the board's letter, tagged mb-1; the page labels the chance "Book price"
    from sports.slips import builder
    legs, _ = _pool_marks(con, monkeypatch, {"gr": "B", "ln": "over", "mb": "mb-1", "pl": 0.58, "pp": 0.05})
    b = legs["barnes"]
    assert b["chance_src"] == "mb-1" and builder.leg_view(b)["chance_src"] == "mb-1"
    assert "chance_src" not in builder.leg_view(legs["ok"])                        # model legs: main's view exactly
    rec = picks.check(con, _copied(b), now=w.NOW)
    assert rec["displayed_source"] == "mb-1" and rec["grade_shown"] == "B" and "grade_not_recorded" not in rec
    assert {k: round(v, 3) for k, v in rec["displayed"].items()} == {"p_over": 0.58, "p_under": 0.37, "p_push": 0.05}
    # a basis-less item with the model's chance came from a page served before the row was market-graded: refresh (sb-1
    # stale-basis rule - every current surface now sends the basis it showed, see test_mb1_served_basis_1202.py)
    bad = {k: v for k, v in _copied(b).items() if k != "basis"}
    bad["shown"] = {"p_over": 0.56, "p_under": 0.44, "p_push": 0.0}
    with pytest.raises(picks.Refused) as e:
        picks.check(con, bad, now=w.NOW)
    assert "refresh" in e.value.text.lower()


def test_slip_page_labels_book_price_on_market_legs():
    js = (Path(__file__).resolve().parents[2] / "web" / "sports" / "slips.js").read_text(encoding="utf-8")
    assert 'l.chance_src === "mb-1" ? "Book price" : "Grader chance"' in js


def test_flag_off_leg_pickles_as_mains_tuple(con):
    import pickle
    base = {k: None for k in pool.LEG_FIELDS}
    plain = pool.Leg(**dict(base, leg_id="l1", record_id="r1"))
    _, (vals,) = plain.__reduce__()
    assert len(vals) == len(pool.LEG_FIELDS) - 2
    tagged = pool.Leg(**dict(base, leg_id="l2", chance_src="mb-1"))
    back = pickle.loads(pickle.dumps(tagged, protocol=5))
    assert back["chance_src"] == "mb-1" and back["featured"] is None
