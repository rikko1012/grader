"""mcol-1: Prediction Markets column (Kalshi / Polymarket implied % at the exact line, graded like cap-3) and the fair % with its
5-pt disagreement flag (>= 2 independent book families, never called Pinnacle)."""
import json

import market_column as mc
import workspace_books as wb


NOW = 1_800_000_000.0
SEEN = "2027-01-15T08:00:00+00:00"               # ~ NOW - 0 s (1_800_000_000 = 2027-01-15T08:00:00Z)


def rec(side="over", p=0.60, key="nba.e1.p1.points.game.20.5", line=20.5, push=0.0):
    po = p if side == "over" else 1.0 - p - push
    pu = 1.0 - po - push
    return {"key": key, "offer": {"line": line},
            "scout": {"side": side, "p_side": p, "p_over": po, "p_under": pu, "p_push": push},
            # the board's market_chance (nearest-line consensus, shifted) is NOT what fair reads
            "market_chance": {"p_over": 0.99, "p_under": 0.01, "sources": 2}}


def bk(platform, chance, line=20.5, inc=True, over=None, kind="devig", seen=SEEN):
    return {"platform": platform, "platform_label": platform.title(), "line": line, "chance": chance, "in_consensus": inc,
            "over": over, "kind": kind, "seen_at": seen}


def test_prediction_market_implied_and_edge_on_graders_side():
    pm = mc.prediction_markets(rec(), [bk("kalshi", 0.55, over="0.54 / 0.56", kind="mid"), bk("fanduel", 0.5)], NOW)
    assert len(pm) == 1 and pm[0]["platform"] == "kalshi"
    assert pm[0]["implied_over"] == 0.55 and pm[0]["implied_under"] == 0.45 and abs(pm[0]["edge"] - 0.05) < 1e-9


def test_prediction_market_side_priced_past_65_is_held():
    pm = mc.prediction_markets(rec(side="under", p=0.8), [bk("polymarket", 0.25, over="0.24 / 0.26", kind="mid")], NOW)
    assert pm[0]["held"] is True and "edge" not in pm[0]


def test_wide_exchange_rung_is_not_a_price():
    assert mc.prediction_markets(rec(), [bk("kalshi", 0.49, over="0.01 / 0.97", kind="mid")], NOW) == []


def test_exchange_rung_without_bid_ask_or_stale_is_left_out():
    assert mc.prediction_markets(rec(), [bk("kalshi", 0.55, over=None, kind="mid")], NOW) == []
    old = bk("kalshi", 0.55, over="0.54 / 0.56", kind="mid", inc=False, seen="2027-01-15T07:30:00+00:00")
    assert mc.prediction_markets(rec(), [old], NOW) == []                           # refused by the filter and 30 min old
    assert len(mc.prediction_markets(rec(), [dict(old, seen_at=SEEN)], NOW)) == 1     # refused but seen just now: shown


def test_fair_needs_two_independent_families():
    f, why = mc.fair(rec(), [bk("betrivers", 0.52), bk("unibet_au", 0.52)])        # one Kambi family
    assert f is None and "two independent" in why
    f, why = mc.fair(rec(), [bk("betrivers", 0.52), bk("fanduel", 0.52), bk("bovada", 0.5, inc=False)])
    assert why is None and f["books"] == ["betrivers", "fanduel"] and f["families"] == 2 and f["sharp_book"] is False
    assert abs(f["p_over"] - 0.52) < 1e-9 and abs(f["gap"] - 0.08) < 1e-9 and f["disagree"] is True


def test_fair_is_built_from_the_exact_line_books_it_names_not_market_chance():
    """Review M2: market_chance (0.99 here) shifts nearest-line books; fair reads only the listed exact-line books."""
    f, _ = mc.fair(rec(), [bk("fanduel", 0.50), bk("draftkings", 0.60), bk("bovada", 0.9, line=21.5)])
    import math
    lo = (math.log(0.5 / 0.5) + math.log(0.6 / 0.4)) / 2
    assert abs(f["p_over"] - round(1 / (1 + math.exp(-lo)), 4)) < 1e-9 and f["books"] == ["draftkings", "fanduel"]


def test_one_family_counts_once():
    """Kambi's two books are one reading: their mean, then the mean with the other family."""
    import math
    f, _ = mc.fair(rec(), [bk("betrivers", 0.40), bk("unibet_au", 0.60), bk("fanduel", 0.70)])
    kambi = (math.log(0.4 / 0.6) + math.log(0.6 / 0.4)) / 2
    want = 1 / (1 + math.exp(-(kambi + math.log(0.7 / 0.3)) / 2))
    assert f["families"] == 2 and abs(f["p_over"] - round(want, 4)) < 1e-9


def test_whole_line_compares_on_the_no_push_basis():
    """NBA whole line: Grader 0.57 Over / 0.38 Under / 0.05 push -> 0.6 excluding pushes, the basis book readings are on."""
    r = rec(side="over", p=0.57, line=20.0, push=0.05)
    f, _ = mc.fair(r, [bk("fanduel", 0.55, line=20.0), bk("draftkings", 0.55, line=20.0)])
    assert f["excl_push"] is True and abs(f["gap"] - 0.05) < 1e-4 and f["disagree"] is True


def test_withheld_chance_gets_no_gap():
    r = rec()
    r["scout"]["chance_withheld"] = True
    f, _ = mc.fair(r, [bk("fanduel", 0.5), bk("draftkings", 0.5)])
    assert "gap" not in f and "disagree" not in f


def test_fair_under_five_points_is_not_flagged():
    f, _ = mc.fair(rec(p=0.55), [bk("fanduel", 0.52), bk("draftkings", 0.52)])
    assert f["disagree"] is False


def test_no_exact_line_book_no_fair():
    assert mc.fair(rec(), [bk("fanduel", 0.5, inc=False), bk("draftkings", 0.5, kind="one_sided")])[0] is None


def test_esports_answer_with_the_reason_not_a_number():
    st, doc = mc.build(object(), "cs2")
    assert st == 200 and doc["rows"] == {} and "series" in doc["note"]


def test_build_reads_the_snapshot_index(monkeypatch):
    r = rec()
    x = {"rec": json.dumps(r).encode(), "books": ([bk("kalshi", 0.55, over="0.54 / 0.56", kind="mid"), bk("fanduel", 0.52),
                                                   bk("draftkings", 0.52)], [])}
    monkeypatch.setattr(wb, "snap", lambda srv, sport: {"body": b"{}", "index": {("prizepicks", "r1"): x,
                                                                                 ("fanduel", "r2"): x}})
    monkeypatch.setattr(mc.time, "time", lambda: NOW)
    st, doc = mc.build(object(), "nba")
    assert st == 200 and doc["counts"]["records"] == 1 and doc["version"] == "mcol-1"
    row = doc["rows"][r["key"]]
    assert row["pm"][0]["platform"] == "kalshi" and row["fair"]["families"] == 3          # kalshi is in the consensus: its own family


def test_flag_zero(monkeypatch):
    monkeypatch.setenv("SCOUT_MARKET_COLUMN", "0")
    assert not mc.enabled()


def test_other_sports_answer_with_a_note_not_a_read(monkeypatch):
    monkeypatch.setattr(wb, "snap", lambda srv, sport: (_ for _ in ()).throw(AssertionError("no snapshot read")))
    for sp in ("soccer", "tennis", "dota", "valorant", "lol"):
        st, doc = mc.build(object(), sp)
        assert st == 200 and doc["rows"] == {} and doc["note"]
