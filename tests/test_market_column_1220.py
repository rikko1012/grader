"""mc-1: Prediction Markets column (Kalshi / Polymarket implied % at the exact line, graded like cap-3) and the fair % with its
5-pt disagreement flag (>= 2 independent book families, never called Pinnacle)."""
import json

import market_column as mc
import workspace_books as wb


def rec(side="over", p=0.60, mkc=(0.52, 0.48), key="nba.e1.p1.points.game.20.5"):
    return {"key": key, "scout": {"side": side, "p_side": p},
            "market_chance": {"p_over": mkc[0], "p_under": mkc[1], "sources": 2} if mkc else None}


def bk(platform, chance, line=20.5, inc=True, over=None):
    return {"platform": platform, "platform_label": platform.title(), "line": line, "chance": chance, "in_consensus": inc,
            "over": over, "seen_at": "2026-12-20T20:00:00Z"}


def test_prediction_market_implied_and_edge_on_graders_side():
    pm = mc.prediction_markets(rec(), [bk("kalshi", 0.55, over="0.54 / 0.56"), bk("fanduel", 0.5)])
    assert len(pm) == 1 and pm[0]["platform"] == "kalshi"
    assert pm[0]["implied_over"] == 0.55 and pm[0]["implied_under"] == 0.45 and abs(pm[0]["edge"] - 0.05) < 1e-9


def test_prediction_market_side_priced_past_65_is_held():
    pm = mc.prediction_markets(rec(side="under", p=0.8), [bk("polymarket", 0.25)])
    assert pm[0]["held"] is True and "edge" not in pm[0]


def test_wide_exchange_rung_is_not_a_price():
    assert mc.prediction_markets(rec(), [bk("kalshi", 0.49, over="0.01 / 0.97")]) == []


def test_fair_needs_two_independent_families():
    f, why = mc.fair(rec(), [bk("betrivers", 0.52), bk("unibet_au", 0.52)])        # one Kambi family
    assert f is None and "two independent" in why
    f, why = mc.fair(rec(), [bk("betrivers", 0.52), bk("fanduel", 0.52), bk("bovada", 0.5, inc=False)])
    assert why is None and f["books"] == ["betrivers", "fanduel"] and f["families"] == 2 and f["sharp_book"] is False
    assert abs(f["gap"] - 0.08) < 1e-9 and f["disagree"] is True


def test_fair_under_five_points_is_not_flagged():
    f, _ = mc.fair(rec(p=0.55), [bk("fanduel", 0.52), bk("draftkings", 0.52)])
    assert f["disagree"] is False


def test_no_consensus_no_fair():
    assert mc.fair(rec(mkc=None), [bk("fanduel", 0.5), bk("draftkings", 0.5)])[0] is None


def test_esports_answer_with_the_reason_not_a_number():
    st, doc = mc.build(object(), "cs2")
    assert st == 200 and doc["rows"] == {} and "series" in doc["note"]


def test_build_reads_the_snapshot_index(monkeypatch):
    r = rec()
    x = {"rec": json.dumps(r).encode(), "books": ([bk("kalshi", 0.55), bk("fanduel", 0.52), bk("draftkings", 0.52)], [])}
    monkeypatch.setattr(wb, "snap", lambda srv, sport: {"body": b"{}", "index": {("prizepicks", "r1"): x,
                                                                                 ("fanduel", "r2"): x}})
    st, doc = mc.build(object(), "nba")
    assert st == 200 and doc["counts"]["records"] == 1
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
