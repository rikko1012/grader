"""EV and Arbitrage ad-readiness (2026-11-30, brief section 5): exact identity incl. the whole-number push rule, started games,
member cuts (unconfirmed books, books US members cannot use), the both-sides age window explained, standard / alternate line
labels, Grader-chance rows kept apart and never drafted, cent-exact stakes for any budget, structured refusals, EV slip expiry,
drafts on the existing record, ready-slip shortages, and the member cut made once per build for 700 readers.

Every quote here is a FIXTURE (no live opportunity is claimed); the real settlement table is used where a test says so."""
import json
import threading
import time
from decimal import Decimal

import pytest

import book_providers as bp
import workspace_auto as wa_auto
import workspace_books as wb
import workspace_ev as we
import workspace_markets as wm
import workspace_price_slips as wps
from gradecore import book_rules
from tests.book_rules_fixture import like_the_app
from tests.test_phase4_markets import iso, snap
from tests.test_price_slips import market, NOW
from tests.test_ev_two_books import board  # noqa: F401  (pytest fixture)
from tests.test_workspace_api import env  # noqa: F401  (pytest fixture: the real HTTP server on fixture data)


def _sheet(monkeypatch, groups, sport="nba", start=None, variants=None, now=None):
    """workspace_markets.sheet on a fixture snapshot. start: the game's start (epoch); variants: {book: variant}."""
    bp.reset(); wb.reset()
    now = time.time() if now is None else now
    s = snap(groups, now)
    for x in s["index"].values():
        r = json.loads(x["rec"])
        if start is not None:
            r["event"]["start_utc"] = iso(start)
        x["rec"] = json.dumps(r).encode()
        for row in x["books"][0]:
            if variants and row["platform"] in variants:
                row["variant"] = variants[row["platform"]]
    if start is not None:
        recs = [json.loads(x["rec"]) for x in s["index"].values()]
        s["body"] = json.dumps({"records": recs}).encode()
    monkeypatch.setattr(wb, "snap", lambda srv, sp: s if sp == sport else None)
    monkeypatch.setattr(wm, "model_released", lambda sp, stat: False)
    return wm.sheet(None, sport, now), now


# --------------------------------------------------------------------------------------------- C1 whole-number push rule

def test_whole_number_pair_needs_both_push_rules_read(monkeypatch):
    """Real settlement table: FanDuel NBA's push rule was not read, BetRivers NBA refunds. same_bet is True for the two, so
    before 2026-11-30 an NBA 20.0 line with FanDuel Over 2.10 / BetRivers Under 2.10 was listed as a 5% pair."""
    quotes = [("fanduel", 2.10, 1.75, 20), ("betrivers", 1.75, 2.10, 30)]
    s, _ = _sheet(monkeypatch, [("p1", 20.0, quotes)])
    assert s["arbitrage"] == [] and s["excluded"][wm.PAIR_PUSH] == 1
    assert s["sections_possible"]["arb"] is False                           # no compatible pair exists on that line at all
    s, _ = _sheet(monkeypatch, [("p1", 20.0, quotes)], sport="nfl")          # NFL: both books refund a push -> a pair
    assert len(s["arbitrage"]) == 1 and s["arbitrage"][0]["line"] == 20.0
    s, _ = _sheet(monkeypatch, [("p1", 20.5, quotes)])                        # a half point cannot push: a pair
    assert len(s["arbitrage"]) == 1
    # same_bet itself is unchanged, so the EV board's and Price check's fair-chance sources do not move
    assert book_rules.same_bet("fanduel", "betrivers", "nba") is True


def test_whole_number_near_miss_and_window_use_the_same_push_rule(monkeypatch):
    s, _ = _sheet(monkeypatch, [("p1", 20.0, [("fanduel", 1.90, 1.90, 20), ("betrivers", 1.90, 1.90, 30)])])
    assert s["closest_pairs"] == [] and s["arb_window"]["lines"] == 0


# --------------------------------------------------------------------------------------------- C2 started games

def test_started_games_are_never_priced_paired_or_compared(monkeypatch):
    like_the_app(monkeypatch, ("fanduel", "betrivers", "draftkings"))
    groups = [("p1", 20.5, [("fanduel", 2.30, 1.70, 20), ("betrivers", 1.95, 1.90, 30), ("draftkings", 1.70, 2.30, 20)])]
    now = time.time()
    live, _ = _sheet(monkeypatch, groups, start=now + 3600, now=now)          # control: the same prices before the start
    assert live["arbitrage"] and live["ev"] and live["comparisons"]
    s, _ = _sheet(monkeypatch, groups, start=now - 600, now=now)
    for k in ("ev", "ev_model", "arbitrage", "flagged", "closest", "comparisons", "closest_pairs"):
        assert s[k] == [], k
    assert s["excluded"][wm.STARTED] == 3 and s["excluded_lines"][wm.STARTED] == 1 and s["quotes_checked"] == 3
    logged = []
    monkeypatch.setattr("workspace_ev_log.record", lambda tool, rows, *a, **k: logged.append((tool, list(rows))) or 0)
    wm._log({"sports": {"nba": s}})
    assert logged and all(rows == [] for _, rows in logged)                  # nothing from a started game is on the record


def test_missing_start_time_is_never_priced(monkeypatch):
    like_the_app(monkeypatch, ("fanduel", "betrivers", "draftkings"))
    bp.reset(); wb.reset()
    now = time.time()
    s = snap([("p1", 20.5, [("fanduel", 2.30, 1.70, 20), ("betrivers", 1.95, 1.90, 30)])], now)
    for x in s["index"].values():
        r = json.loads(x["rec"]); r["event"].pop("start_utc"); x["rec"] = json.dumps(r).encode()
    monkeypatch.setattr(wb, "snap", lambda srv, sp: s if sp == "nba" else None)
    monkeypatch.setattr(wm, "model_released", lambda sp, stat: False)
    out = wm.sheet(None, "nba", now)
    assert out["arbitrage"] == [] and out["comparisons"] == [] and out["excluded"][wm.NO_START] == 2


# --------------------------------------------------------------------------------------------- C4 / S6 member cuts

def test_member_comparisons_list_only_books_with_confirmed_rules(monkeypatch):
    """Real table: Bovada NBA's sit-out rule is not stated (rules_confirmed False). Live 2026-11-30 07:18Z: 10 Bovada rows in
    the NBA comparisons. The owner keeps them; a member never sees an unconfirmed book."""
    s, now = _sheet(monkeypatch, [("p1", 20.5, [("fanduel", 1.90, 1.90, 20), ("bovada", 1.95, 1.85, 30)])])
    assert {r["book"] for r in s["comparisons"]} == {"fanduel", "bovada"}
    body = json.dumps({"as_of": iso(now), "method": {}, "sports": {"nba": s}}).encode()
    owner = wm.for_member(body, {"nba": True}, owner=True)
    assert any(r["book"] == "bovada" and r["rules_confirmed"] is False for r in owner["sports"]["nba"]["comparisons"])
    member = wm.for_member(body, {"nba": True})
    assert {r["book"] for r in member["sports"]["nba"]["comparisons"]} == {"fanduel"}
    assert "bovada" not in {b["id"] for b in member["books"]}


def test_books_us_members_cannot_use_are_never_a_member_row_or_a_pair_leg(monkeypatch):
    """Real table: Unibet (AU) settles like BetRivers (Kambi). Its Under 1.90 would make the better pair with FanDuel's Over;
    the pair uses BetRivers instead, and Unibet AU rows stay in the owner's view only. Its price still counts in the Kambi
    family's fair chance (unchanged)."""
    s, now = _sheet(monkeypatch, [("p1", 20.5, [("fanduel", 2.25, 1.65, 20), ("unibet_au", 1.75, 1.90, 20), ("betrivers", 1.80, 1.85, 30)])])
    assert s["arbitrage"] and all(l["book"] != "unibet_au" for a in s["arbitrage"] for l in a["legs"])
    assert [l["book"] for l in s["arbitrage"][0]["legs"]] == ["fanduel", "betrivers"]
    body = json.dumps({"as_of": iso(now), "method": {}, "sports": {"nba": s}}).encode()
    assert any(r["book"] == "unibet_au" for r in wm.for_member(body, {"nba": True}, owner=True)["sports"]["nba"]["comparisons"])
    m = wm.for_member(body, {"nba": True})["sports"]["nba"]
    txt = json.dumps({k: m[k] for k in ("ev", "closest", "comparisons", "arbitrage", "closest_pairs", "priced_by")})
    assert "unibet_au" not in txt


def test_age_window_counts_only_books_members_can_use(monkeypatch):
    """Review 2026-11-30 (AB-EV-2): the member age window counted pairings with Unibet AU, a book that is never a pair leg.
    FanDuel and Unibet AU both 20 s old, BetRivers 600 s old: the only pairing members can use is 600 s old, so the window
    must say 0 met and a freshest pairing of about 600 s (before the fix: met 1, freshest 21 s)."""
    s, now = _sheet(monkeypatch, [("p1", 20.5, [("fanduel", 2.25, 1.65, 20), ("unibet_au", 1.75, 1.90, 20), ("betrivers", 1.75, 1.90, 600)])])
    assert s["arbitrage"] == []
    w = s["arb_window"]
    assert w["lines"] == 1 and w["met"] == 0
    assert w["freshest_s"] == pytest.approx(600, abs=2) and w["median_s"] == pytest.approx(600, abs=2)
    m = wm.for_member(json.dumps({"as_of": iso(now), "method": {}, "sports": {"nba": s}}).encode(), {"nba": True})["sports"]["nba"]
    assert m["arb_window"]["met"] == 0 and "unibet_au" not in json.dumps(m["closest_pairs"])


# --------------------------------------------------------------------------------------------- C5 / C6 why nothing qualifies

def test_member_doc_says_when_no_pair_can_meet_the_age_rule(monkeypatch):
    """Live 2026-11-30: 84 NBA lines with two compatible books, 0 with both prices inside 300 s (quotes ~14-16 min old). The
    member doc carries the window in plain numbers (lag itself stays owner-only)."""
    s, now = _sheet(monkeypatch, [("p1", 20.5, [("fanduel", 2.25, 1.65, 840), ("betrivers", 1.65, 2.10, 900)]),
                                  ("p2", 21.5, [("fanduel", 1.90, 1.90, 600), ("betrivers", 1.90, 1.90, 700)])])
    assert s["arbitrage"] == [] and s["flagged"]                              # the profitable pair is old: flagged, never listed
    w = s["arb_window"]
    assert {k: w[k] for k in ("lines", "met", "limit_s")} == {"lines": 2, "met": 0, "limit_s": 300}
    assert w["freshest_s"] == pytest.approx(700, abs=2) and w["median_s"] == pytest.approx(900, abs=2)   # stamps are whole seconds
    m = wm.for_member(json.dumps({"as_of": iso(now), "method": {}, "sports": {"nba": s}}).encode(), {"nba": True})["sports"]["nba"]
    assert "lag" not in m and m["arb_window"] == w
    # the near misses carry their own ages and the reason; the old profitable pair is a near miss for its age
    near = {r["line"]: r for r in m["closest_pairs"]}
    assert near[20.5]["reason"] == "too_old" and near[20.5]["margin_pct"] > 0 and near[20.5]["oldest_leg_s"] == pytest.approx(900, abs=2)
    assert [l["age_s"] for l in near[20.5]["legs"]] == [pytest.approx(840, abs=2), pytest.approx(900, abs=2)]
    assert 21.5 not in near                                                    # an old pairing that returns less: not a near miss


def test_member_doc_names_the_books_that_can_set_a_fair_chance(monkeypatch):
    s, now = _sheet(monkeypatch, [("p1", 20.5, [("fanduel", 2.25, 1.65, 20), ("betrivers", 1.80, 1.85, 30), ("unibet_au", 1.8, 1.9, 30),
                                                ("bovada", 1.9, 1.9, 30)])])
    assert s["sections_possible"]["ev"] is False and s["min_books"] == 2
    assert [x["family"] for x in s["priced_by"]] == ["fanduel", "kambi"]       # Bovada NBA: rules not read, not a source
    m = wm.for_member(json.dumps({"as_of": iso(now), "method": {}, "sports": {"nba": s}}).encode(), {"nba": True})["sports"]["nba"]
    assert [[b["label"] for b in x["books"]] for x in m["priced_by"]] == [["FanDuel"], ["BetRivers"]]


# --------------------------------------------------------------------------------------------- C14 standard / alternate

def test_rows_carry_line_type_from_book_variant(monkeypatch):
    like_the_app(monkeypatch, ("fanduel", "betrivers", "draftkings"))
    s, _ = _sheet(monkeypatch, [("p1", 20.5, [("fanduel", 2.30, 1.70, 20), ("betrivers", 1.95, 1.90, 30), ("draftkings", 1.70, 2.30, 20)])],
                  variants={"fanduel": "main", "betrivers": "alternate", "draftkings": None})
    types = {r["book"]: r["line_type"] for r in s["comparisons"]}
    assert types == {"fanduel": "standard", "betrivers": "alternate", "draftkings": None}
    assert {r["book"]: r["line_type"] for r in s["ev"]}.get("fanduel") == "standard"
    a = s["arbitrage"][0]
    assert {l["book"]: l["line_type"] for l in a["legs"]} == {l["book"]: types[l["book"]] for l in a["legs"]}
    assert a["line_type"] == ("alternate" if "alternate" in [types[l["book"]] for l in a["legs"]] else
                              "standard" if all(types[l["book"]] == "standard" for l in a["legs"]) else None)
    assert [wm.line_type(v) for v in ("main", "standard", "balanced", "alternate", "ladder_rung", None, "one_sided")] == \
        ["standard", "standard", "standard", "alternate", "alternate", None, None]


# --------------------------------------------------------------------------------------------- C8 Grader-chance rows

def test_released_chance_rows_are_listed_apart_and_never_drafted(monkeypatch):
    like_the_app(monkeypatch, ("fanduel", "betrivers"))
    monkeypatch.setattr(wm, "_released_p", lambda g, sport, side: (0.70, 0.0, "cal-x") if side == "over" else None)
    s, now = _sheet(monkeypatch, [("p1", 20.5, [("fanduel", 2.10, 1.80, 20), ("betrivers", 1.95, 1.90, 30)])])
    assert s["ev_model"] and all(r["basis"] == "model" and r["chance_from"] == "Grader" for r in s["ev_model"])
    assert all(r.get("basis") == "market" for r in s["ev"] + s["closest"])
    body = json.dumps({"as_of": iso(now), "method": {"ev_stale_s": 1800, "arb_max_age_s": 300}, "sports": {"nba": s}}).encode()
    doc = wm.for_member(body, {"nba": True})
    r = doc["sports"]["nba"]["ev_model"][0]
    with pytest.raises(wps.DraftRefused) as e:
        wps.draft(doc, "ev", r["leg_id"], r["book"] + ":" + r["side"], 100, now=now)
    assert e.value.reason == "model"
    # even a model row placed in "ev" by an older build is refused
    doc["sports"]["nba"]["ev"].append(dict(r, basis="model"))
    with pytest.raises(wps.DraftRefused) as e:
        wps.draft(doc, "ev", r["leg_id"], r["book"] + ":" + r["side"], 100, now=now)
    assert e.value.reason == "model"


# --------------------------------------------------------------------------------------------- C3 cent-exact stakes

def _brute(total, a, b):
    t = int(round(total * 100))
    best = None
    for s in range(1, t):
        g = min(Decimal(s) * Decimal(str(a)), Decimal(t - s) * Decimal(str(b))) / 100
        if best is None or g > best[0]:
            best = (g, s)
    return best


@pytest.mark.parametrize("total,a,b,want", [
    (250, 2.06, 1.95, ("121.57", "128.43", "250.43")),       # the list used to show 121.58 + 128.43 = $250.01
    (1000, 2.08, 1.95, ("483.87", "516.13", "1006.44")),      # the list used to show $1006.50 back
    (13, 2.08, 1.93, None),                                   # the list used to show "+$0.01"; the draft refuses
    (101.01, 2.1, 2.1, ("50.50", "50.51", "106.05")),
])
def test_split_stakes_sum_to_budget_and_min_return_floors(total, a, b, want):
    got = wps.split_stakes(total, a, b)
    if want is None:
        assert got is None
        return
    (sa, sb), gross = got
    assert (str(sa), str(sb), str(gross)) == want and sa + sb == Decimal(str(total)).quantize(Decimal(".01"))


@pytest.mark.parametrize("total", [1, 1.01, 7.77, 13, 99.99, 250, 333.33, 1000.37])
@pytest.mark.parametrize("a,b", [(2.06, 1.95), (2.08, 1.93), (2.5, 1.7), (1.93, 2.12), (2.001, 2.001)])
def test_split_stakes_is_the_best_cent_split_and_never_overstates(total, a, b):
    got = wps.split_stakes(total, a, b)
    g, s = _brute(total, a, b)
    floored = (g * 100).to_integral_value(rounding="ROUND_FLOOR") / 100
    if floored <= Decimal(str(total)):
        assert got is None                                    # no margin left after rounding at this budget
        return
    (sa, sb), gross = got
    assert gross == floored and sa + sb == Decimal(str(total)).quantize(Decimal(".01"))
    assert gross <= sa * Decimal(str(a)) and gross <= sb * Decimal(str(b))


def test_draft_uses_split_stakes():
    d, r = market()
    for l, o in zip(r["legs"], (2.08, 1.93)):
        l["odds"] = o
    with pytest.raises(wps.DraftRefused) as e:
        wps.draft(d, "arb", r["leg_id"], "fanduel,betrivers", 13, now=NOW)
    assert e.value.reason == "no_margin"
    out = wps.draft(d, "arb", r["leg_id"], "fanduel,betrivers", 1000, now=NOW)
    (sa, sb), gross = wps.split_stakes(1000, 2.08, 1.93)
    assert [x["stake"] for x in out["slips"]] == [float(sa), float(sb)] and out["minimum_return"] == float(gross)


# --------------------------------------------------------------------------------------------- C9 / C16 refusals

def test_ev_draft_refuses_price_older_than_draft_limit():
    """The straight-bet draft uses the age the page lists the row under (method.ev_stale_s): listed = draftable."""
    d, r = market("ev")
    d["method"] = {"ev_stale_s": 1800}
    r["seen_at"] = iso(NOW - 1700)
    out = wps.draft(d, "ev", r["leg_id"], "fanduel:over", 25, now=NOW)
    assert out["slips"][0]["age_s"] == pytest.approx(1700) and out["age_limit_s"] == 1800
    assert out["basis"]["chance_from"] is None or isinstance(out["basis"], dict)
    r["seen_at"] = iso(NOW - 1900)
    with pytest.raises(wps.DraftRefused) as e:
        wps.draft(d, "ev", r["leg_id"], "fanduel:over", 25, now=NOW)
    assert e.value.reason == "stale" and e.value.legs[0]["age_s"] == pytest.approx(1900)


def test_changed_price_names_leg_and_new_odds():
    d, r = market()
    with pytest.raises(wps.DraftRefused) as e:
        wps.draft(d, "arb", r["leg_id"], "fanduel,betrivers", 100, now=NOW, expected=[["fanduel", "over", 2.2], ["betrivers", "under", 2.1]])
    assert e.value.reason == "price_changed"
    assert [(l["book"], l["side"], l["was"], l["now"]) for l in e.value.legs] == [("fanduel", "over", 2.2, 2.1)]
    with pytest.raises(wps.DraftRefused) as e:                               # the pair moved to other books
        wps.draft(d, "arb", r["leg_id"], "fanduel,bovada", 100, now=NOW, expected=[["fanduel", "over", 2.1], ["bovada", "under", 2.1]])
    assert e.value.reason == "changed" and {l["book"] for l in e.value.legs} == {"fanduel", "betrivers"}
    with pytest.raises(wps.DraftRefused) as e:
        wps.draft(d, "arb", "gone", "fanduel,betrivers", 100, now=NOW, expected=[["fanduel", "over", 2.1]])
    assert e.value.reason == "withdrawn" and e.value.legs == [{"book": "fanduel", "side": "over", "was": 2.1, "now": None}]
    r["start_utc"] = "2020-01-01T00:00:00Z"
    with pytest.raises(wps.DraftRefused) as e:
        wps.draft(d, "arb", r["leg_id"], "fanduel,betrivers", 100, now=NOW)
    assert e.value.reason == "started"


def test_drafts_go_to_the_existing_record(monkeypatch):
    got = []
    monkeypatch.setattr("workspace_ev_log.record", lambda tool, rows, summary=None, params="", now=None: got.append((tool, rows, params)) or 1)
    d, r = market()
    out = wps.draft(d, "arb", r["leg_id"], "fanduel,betrivers", 100, now=NOW)
    assert wps.log_draft(out) == 1
    tool, rows, params = got[0]
    assert tool == "arb" and params == "draft" and rows[0]["draft"] is True and rows[0]["total_stake"] == 100.0
    assert [q["book"] for q in rows[0]["quotes"]] == ["fanduel", "betrivers"] and "member" not in json.dumps(rows)
    d, r = market("ev")
    wps.log_draft(wps.draft(d, "ev", r["leg_id"], "fanduel:over", 25, now=NOW))
    assert got[1][0] == "price"


# --------------------------------------------------------------------------------------------- C10 EV slip expiry

def test_ev_expiry_is_the_oldest_source_past_its_limit():
    limits = we.price_limits()
    doc = {"as_of": 1000.0, "rows": [{"key": "nba|prizepicks|a", "side": "over", "sources": [{"kind": "sportsbook", "age_s": 30},
                                                                                           {"kind": "exchange", "age_s": 10}]},
                                     {"key": "nba|prizepicks|b", "side": "under", "sources": [{"kind": "sportsbook", "age_s": 90}]}]}
    legs = [{"sport": "nba", "book": "prizepicks", "row_id": "a", "side": "over"}, {"sport": "nba", "book": "prizepicks", "row_id": "b", "side": "under"}]
    want = min(1000 + limits["sportsbook"] - 30, 1000 + limits["exchange"] - 10, 1000 + limits["sportsbook"] - 90)
    assert wps.ev_expiry(legs, doc) == pytest.approx(want)
    assert wps.ev_expiry(legs, {"rows": []}) is None


# --------------------------------------------------------------------------------------------- C11 / C12 / C13 ready slips

def test_entry_without_enough_positive_legs_reports_how_many_more(monkeypatch):
    rows = [{"key": f"nba|prizepicks|{i}", "side": "over", "basis": "market", "ev": 0.05, "sport": "nba", "event": f"G{i}"} for i in range(2)]
    monkeypatch.setattr(we, "params", lambda q, known: ("prizepicks", "flex", 5))
    monkeypatch.setattr(we, "build", lambda srv, p, allowed, now=None, **_k: {"rows": rows, "rows_total": 112, "break_even": 0.54})
    head, _ = wa_auto._entry_slips(None, {"app": "prizepicks", "entry": "flex", "n": 5}, {"nba": True}, ["nba"], [])
    assert head["slips"] == [] and head["positive_legs"] == 2 and head["games"] == 2 and head["needed"] == 3
    rows.extend({"key": f"nba|prizepicks|x{i}", "side": "over", "basis": "market", "ev": 0.05, "sport": "nba", "event": "G0"} for i in range(4))
    head, _ = wa_auto._entry_slips(None, {"app": "prizepicks", "entry": "flex", "n": 5}, {"nba": True}, ["nba"], [])
    assert head["positive_legs"] == 6 and head["needed"] == 3                 # legs from one game count as one game


def test_priced_legs_are_per_app(monkeypatch):
    entries = [{"app": "prizepicks", "entry": "flex", "n": 6}, {"app": "underdog", "entry": "standard", "n": 2}]
    monkeypatch.setattr(wa_auto, "_ev_entries", lambda: entries)
    monkeypatch.setattr(we, "known_books", lambda srv: [])
    counts = {"prizepicks": 112, "underdog": 188}
    monkeypatch.setattr(wa_auto, "_entry_slips", lambda srv, e, *a: ({"app": e["app"], "entry": e["entry"], "n": e["n"], "slips": [],
                                                                      "priced_legs": counts[e["app"]]}, {}))
    out = wa_auto.ev_part(None, {"nba": True})
    assert out["priced_legs_by_app"] == counts and out["priced_legs"] == 188


def test_no_arb_part_built_by_default(monkeypatch):
    monkeypatch.setenv("SCOUT_MARKET_TOOLS", "1")
    monkeypatch.delenv("SCOUT_AUTO_ARB", raising=False)
    monkeypatch.delenv("SCOUT_PICKEM_EV", raising=False)
    assert wa_auto.part_keys(("nba",)) == [] and wa_auto.enabled() is False
    monkeypatch.setenv("SCOUT_AUTO_ARB", "1")
    assert wa_auto.part_keys(("nba",)) == [("arb", ("nba",))]


# --------------------------------------------------------------------------------------------- C17 EV sports

def test_sports_list_is_priced_sports_only(board):
    d = we.build(None, we.params({"app": "underdog"}, []), {"cs2": True, "nba": True, "soccer": True, "tennis": True, "nfl": False})
    assert d["sports"] == ["cs2", "nba"]


# --------------------------------------------------------------------------------------------- S1 700 readers, one cut

def test_700_market_tools_reads_parse_once_per_build(monkeypatch):
    body = json.dumps({"as_of": "x", "method": {}, "sports": {"nba": {"ev": [], "arbitrage": []}, "cs2": {"ev": [], "arbitrage": []}}}).encode()
    calls = []
    real = wm.for_member
    monkeypatch.setattr(wm, "for_member", lambda b, a, owner=False: calls.append(1) or real(b, a, owner))
    wm._CUT.clear()
    outs, start = [], threading.Event()

    def read(i):
        start.wait()
        outs.append(wm.member_bytes(body, {"nba": True, "cs2": i % 2 == 0}, owner=False))
    ts = [threading.Thread(target=read, args=(i,)) for i in range(700)]
    for t in ts:
        t.start()
    start.set()
    for t in ts:
        t.join()
    assert len(outs) == 700 and len(calls) == 2                               # two sport sets -> two cuts, not 700
    assert len({id(o) for o in outs}) == 2 and max(len(o) for o in outs) < 4096
    new = body + b" "                                                          # the next build is never served an old cut
    wm.member_bytes(new, {"nba": True, "cs2": True})
    assert len(calls) == 3


@pytest.fixture
def big_queue(monkeypatch):
    """The server's listen backlog must be raised before `env` builds the server (the backlog is fixed when it binds)."""
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def test_700_members_read_market_tools_over_http_with_one_cut(big_queue, env, monkeypatch):
    """700 signed-in members open #/arb at once (real HTTP server, gzip like a browser) on one shared build of about the live size
    (fixture rows): every answer is 200, the member cut is made once for their sport set, the body goes out gzipped, and the
    ETag lets a re-read come back 304."""
    import http.client
    from concurrent.futures import ThreadPoolExecutor
    import whop_auth
    from tests.test_hub_shell_browser import market_doc
    monkeypatch.setenv("SCOUT_MARKET_TOOLS", "1")
    monkeypatch.setattr("workspace_sports.on", lambda h, q, owner: True)      # members who see NBA / NFL too
    doc = market_doc()
    nba = doc["sports"]["nba"]
    nba["comparisons"] = [dict(nba["ev"][0], book=f"b{i}", book_label=f"Book {i}", rules_confirmed=i % 4 != 0,
                               prices={"over": {"odds": 1.91, "american": "-110"}, "under": {"odds": 1.95, "american": "-105"}})
                          for i in range(40)]
    nba["closest_pairs"] = [dict(nba["arbitrage"][0], reference_only=True, margin_pct=-1.0 - i / 10) for i in range(15)]
    body = json.dumps(doc).encode()
    assert len(body) > 30000                                               # about the live owner body (51 KB on 2026-11-30)
    monkeypatch.setattr(wm, "shared", lambda srv, view=False: (200, body))
    cuts = []
    real = wm.for_member
    monkeypatch.setattr(wm, "for_member", lambda b, a, owner=False: cuts.append(owner) or real(b, a, owner))
    wm._CUT.clear()

    def read(i, etag=None):
        for k in range(6):
            c = http.client.HTTPConnection("127.0.0.1", env.port, timeout=120)
            try:
                h = {"Cookie": f"{whop_auth.COOKIE}=good-m{i}", "Accept-Encoding": "gzip"}
                if etag:
                    h["If-None-Match"] = etag
                c.request("GET", "/api/upgrade/market-tools", headers=h)
                r = c.getresponse()
                data = r.read()
                return r.status, len(data), r.getheader("Content-Encoding"), r.getheader("ETag")
            except (ConnectionRefusedError, ConnectionResetError):
                time.sleep(0.2 * (k + 1))
            finally:
                c.close()
        return 0, 0, None, None
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=700) as ex:
        got = list(ex.map(read, range(700)))
    took = time.time() - t0
    codes = [g[0] for g in got]
    assert codes.count(200) == 700, {c: codes.count(c) for c in set(codes)}
    assert len(cuts) <= 2, len(cuts)                                       # one cut per (sport set, owner): not one per member
    assert all(g[2] == "gzip" for g in got) and max(g[1] for g in got) < 16000, max(g[1] for g in got)
    st, n, _, _ = read(1, etag=got[0][3])
    assert st == 304 and n == 0
    assert took < 120, took
    print(f"700 market-tools reads: {took:.1f} s, cuts {len(cuts)}, gzip body {max(g[1] for g in got)} B of {len(body)} B shared")
