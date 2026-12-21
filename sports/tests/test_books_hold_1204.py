"""bd-1204 books-disagree hold (2026-12-04). Live case: Devin Singletary rush_yds 47.5 Under printed A 1U at 88.7% on
PrizePicks + Underdog (projection 23.86, books 50% at 47.5) at 21:07Z - rg-1203 missed it by 0.11 yd (half the line =
23.75) and held only the 49.5 lines. Evidence: C:/Users/tikic/cs2_scout_ops/logs/rg2_1204/disagree_hist.json."""
import pytest

from sports import board_view as bv
from sports.tests import cf1_golden_pipeline as pipe

IN = ["statistical_only", "deterministic_quadrature", "gp:unvalidated", "gp_band:A"]
OVP = IN + ["outside_validated_population"]
NOW = "2026-12-04T21:07:59Z"
BD_REPLAY_N = 7          # Dec 3 board (ue-1204's fixture) with ue-1204 OFF: the 7 A sides at >= 0.85 whose exact-line books <= 0.65
BOOKS50 = {"n": 1, "p_over": 0.5, "p_under": 0.5, "families": {"fanduel": 0.5}}
FLAGS = ("SPORTS_BOOKS_HOLD", "SPORTS_UNSUPPORTED_HOLD", "SPORTS_CHANCE_WITHHOLD", "SPORTS_ROLE_GUARD",
         "SPORTS_CW_ALL_HELD", "SPORTS_CONTAIN_NFL")


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    for k in FLAGS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SPORTS_BOOKS_HOLD", "1")        # shipped default OFF (sample bar); these tests pin the rule itself
    pipe.production_containment(monkeypatch)


def test_shipped_default_is_off(monkeypatch):
    monkeypatch.delenv("SPORTS_BOOKS_HOLD", raising=False)
    assert bv.books_hold_on() is False and bv.books_hold_wants("nfl", (0.1, 0.9)) is False
    off, code = _qx(0.113, 0.887, 23.86, 47.5)
    base, _ = _qx(0.113, 0.887, 23.86, 47.5, books=None)
    assert code is None and off == base


def _qx(po, pu, mu, line, lg="nfl", stat="rush_yds", codes=IN, books=BOOKS50, platform="prizepicks"):
    return bv.quote_x(lg, stat, po, pu, mu, line, None, platform=platform, model="sm-1", reason_codes=codes, books=books)


def test_singletary_live_row_is_held():
    po, pu, mu, line = 0.113, 0.887, 23.860064, 47.5
    assert bv.role_check(mu, line, (po, pu)) is None                 # the rg-1203 boundary miss itself
    base, _ = _qx(po, pu, mu, line, books=None)
    assert base.get("ln") == "under" and base.get("gr") == "A"       # what members saw
    x, code = _qx(po, pu, mu, line)
    assert code == "books_disagree" and x["b"] == "books_disagree" and x["v"] == "bd-1204"
    assert x["t"] == "Held: books price Under near 50%"
    assert x["wh"] == "cw-1204b"                                     # held NFL quote: no chance printed anywhere
    assert "ln" not in x and "gr" not in x and "e" not in x          # no side, letter, edge, stake or leg


def test_boundaries_reuse_existing_constants():
    assert bv.ROLE_P == 0.85 and bv.MAX_SIDE_MARKET == 0.65
    at = lambda p, b: bv.books_disagree("nfl", 1 - p, p, {"n": 1, "p_over": 1 - b, "p_under": b}, (1 - p, p))
    assert at(0.85, 0.65)[0] == "books_disagree"                     # both bounds inclusive
    assert at(0.8499, 0.5) is None                                   # below ROLE_P
    assert at(0.90, 0.6501) is None                                  # books agree enough
    over = bv.books_disagree("nfl", 0.9, 0.1, {"n": 2, "p_over": 0.55, "p_under": 0.45}, (0.9, 0.1))
    assert over == ("books_disagree", "over", 0.55)                  # an Over too
    raw = bv.books_disagree("nfl", 0.2, 0.8, {"n": 1, "p_over": 0.5, "p_under": 0.5}, (0.2, 0.8, 0.1, 0.9))
    assert raw and raw[1] == "under"                                 # the raw chance counts toward ROLE_P (like rg-1203)


def test_no_price_is_never_a_hold():
    for books in (None, {}, {"excl": "stale"}, {"excl": "no_exact_line_price"}, {"n": 0}):
        x, code = _qx(0.113, 0.887, 23.86, 47.5, books=books)
        assert code is None and x.get("gr") == "A", books


def test_nfl_only_and_rollback(monkeypatch):
    assert bv.books_hold_wants("nba", (0.1, 0.9)) is False
    assert bv.books_disagree("nba", 0.1, 0.9, BOOKS50, (0.1, 0.9)) is None
    assert bv.books_hold_wants("nfl", (0.16, 0.84)) is False
    assert bv.books_hold_wants("nfl", (0.1, 0.9)) is True
    monkeypatch.setenv("SPORTS_BOOKS_HOLD", "0")
    assert bv.books_hold_wants("nfl", (0.1, 0.9)) is False
    off, code = _qx(0.113, 0.887, 23.86, 47.5)
    base, _ = _qx(0.113, 0.887, 23.86, 47.5, books=None)
    assert code is None and off == base                              # rollback = main's quote exactly


def test_existing_holds_keep_their_code():
    x, code = _qx(0.113, 0.887, 23.0, 47.5)                          # under half the line: rg-1203 first
    assert code == "role_low" and x["v"] == "rg-1203"
    x, code = _qx(0.113, 0.887, 23.86, 47.5, codes=OVP)              # sm-1's own tag: ue-1204 first
    assert code == "unsupported" and x["v"] == "ue-1204"


def test_slip_reads_the_code():
    from sports.slips import pool

    class F:
        forecast_id, model_version, stat, projection_mean, line, chosen_side = "f1", "sm-1", "rush_yds", 23.86, 47.5, "under"
        p_over, p_under, reason_codes = 0.113, 0.887, IN
    assert pool.guard_reason(F(), "nfl", rid="r1", held={("r1", "f1"): "books_disagree"}) == \
        "held by the sanity guard: " + bv.BD_TEXT[6:]
    # the hub's short label is pinned in tests/test_sports_hold_reasons.py (sports/ never imports the hub)


def test_exact_line_books_feeds_the_hold():
    """Through exact_line_books as snapshots / sheets call it: a FanDuel pair at the same line, fresh."""
    t = {"platform": "prizepicks", "record_id": "pp", "line": 47.5}
    fd = {"platform": "fanduel", "record_id": "fd", "line": 47.5, "variant": "main", "availability": "open",
          "last_seen_at": "2026-12-04T21:05:00Z",
          "sides": [{"side": "over", "offered": True, "price_format": "decimal", "price": 1.87},
                    {"side": "under", "offered": True, "price_format": "decimal", "price": 1.95}]}
    bx = bv.exact_line_books(t, [t, fd], NOW, "nfl")
    assert bx["n"] == 1 and 0.48 < bx["p_under"] < 0.5
    x, code = _qx(0.113, 0.887, 23.86, 47.5, books=bx)
    assert code == "books_disagree" and x["t"] == "Held: books price Under near 49%"


# ------------------------------------------------------------- the served path on the Dec 3 live rows (ue-1204's golden)
def _replay(monkeypatch, tmp_path, ue, bd):
    import json
    from sports import config
    from sports.tests import ue1204_replay
    from sports.tests.test_unsupported_hold_1204 import FIX
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "nfl")
    monkeypatch.setenv("SPORTS_UNSUPPORTED_HOLD", ue)
    monkeypatch.setenv("SPORTS_CHANCE_WITHHOLD", "0")
    monkeypatch.setenv("SPORTS_CW_ALL_HELD", "0")
    monkeypatch.setenv("SPORTS_NFL_PA1", "0")           # saved Dec 3 board: before pa-1b (test_nflpa_1216.py)
    monkeypatch.setenv("SPORTS_BOOKS_HOLD", bd)
    return json.loads(json.dumps(ue1204_replay.run(FIX), sort_keys=True, default=str)), FIX


def test_replay_bd_alone_holds_only_extreme_sides_the_books_price_near_even(monkeypatch, tmp_path):
    out, fix = _replay(monkeypatch, tmp_path, "0", "1")
    gold = fix["golden_a3c58daf"]
    held = []
    for qo_row, qg_row in zip(out["quotes"], gold["quotes"]):
        for qo, qg in zip(qo_row, qg_row):
            if qo == qg:
                continue
            assert {k: v for k, v in qo.items() if k != "x"} == {k: v for k, v in qg.items() if k != "x"}
            f = fix["forecasts"][qo["f"]]
            assert qg["x"].get("ln") and not qg["x"].get("b") and max(f["p_over"], f["p_under"]) >= bv.ROLE_P
            assert set(qo["x"]) == {"b", "t", "v"} and qo["x"]["b"] == "books_disagree" and qo["x"]["v"] == "bd-1204"
            held.append(qo)
    new = [l for l in out["logs"] if l["reason"] == "books_disagree"]
    assert [l for l in out["logs"] if l["reason"] != "books_disagree"] == gold["logs"]
    assert len(new) == len(held) == BD_REPLAY_N and {l["rule"] for l in new} == {"bd-1204"}
    assert all(l["books"]["n"] >= 1 and min(l["books"]["p_over"], l["books"]["p_under"]) <= 0.65 for l in new)


def test_replay_ue_first_then_bd_adds_nothing_on_these_rows(monkeypatch, tmp_path):
    """Every extreme row of that board carries sm-1's own tag, so ue-1204 holds it first and bd-1204 never re-codes it."""
    on, _ = _replay(monkeypatch, tmp_path, "1", "1")
    off, _ = _replay(monkeypatch, tmp_path / "b", "1", "0")
    assert on == off


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
