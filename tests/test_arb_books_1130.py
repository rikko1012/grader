"""Arbitrage book filter and eligible-book counts (owner 2026-11-30: "Books excluded from arbitrage eligibility should not
appear as selectable arbitrage sources or inflate the eligible-book count. If retained in general comparisons, label those
separately.").

Server: workspace_markets.arb_legs names the books that can be a both-sides leg (usable by US members, another family settles the
prop the same way); the sheet ships them as arb_books, marks every comparison / priced_by book with arb_leg, and the owner's lag
counts use those books only. Which pairs qualify, ARB_MAX_AGE_S and the arb_window are unchanged.
Client: the hub's Arbitrage Book list (mtArbBooks) reads arb_books and pair / near-miss legs only.

Every quote here is a FIXTURE on the REAL settlement table (no live opportunity is claimed)."""
import json
import re
import shutil
import subprocess
import types
from pathlib import Path

import pytest

import workspace_markets as wm
from gradecore import market_tools as mt
from tests.test_ev_arb_1130 import _sheet
from tests.test_phase4_markets import iso

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")


def _ids(rows):
    return [b["id"] for b in rows]


def test_age_limit_is_unchanged():
    assert mt.ARB_MAX_AGE_S == 300


def test_nfl_arb_books_are_the_books_that_can_pair(monkeypatch):
    """Real table, NFL: FanDuel and BetRivers void a sit-out (a pair can form). Bovada NFL settles a sit-out on the roster rule
    (no other book does), Unibet AU is not usable by US members: neither is an arbitrage book, both stay comparison rows."""
    s, _ = _sheet(monkeypatch, [("p1", 20.5, [("fanduel", 1.90, 1.90, 20), ("betrivers", 1.90, 1.90, 30),
                                              ("bovada", 1.90, 1.90, 30), ("unibet_au", 1.90, 1.90, 30)])], sport="nfl")
    assert _ids(s["arb_books"]) == ["betrivers", "fanduel"] and [b["label"] for b in s["arb_books"]] == ["BetRivers", "FanDuel"]
    legs = {r["book"]: r["arb_leg"] for r in s["comparisons"]}
    assert legs == {"fanduel": True, "betrivers": True, "bovada": False, "unibet_au": False}
    pb = {b["id"]: b["arb_leg"] for x in s["priced_by"] for b in x["books"]}
    assert pb["bovada"] is False and pb["unibet_au"] is False and pb["fanduel"] is True and pb["betrivers"] is True


def test_nba_unread_rules_never_an_arb_book(monkeypatch):
    """Bovada NBA's sit-out rule was not read: not an arbitrage book (and, as before, not a source)."""
    s, _ = _sheet(monkeypatch, [("p1", 20.5, [("fanduel", 1.90, 1.90, 20), ("betrivers", 1.90, 1.90, 30), ("bovada", 1.90, 1.90, 30)])])
    assert _ids(s["arb_books"]) == ["betrivers", "fanduel"]
    assert {r["book"]: r["arb_leg"] for r in s["comparisons"]}["bovada"] is False


def test_one_family_alone_is_no_arb_book(monkeypatch):
    """BetRivers and Unibet AU are one family (Kambi) and Unibet AU is not usable: FanDuel alone has no partner."""
    s, _ = _sheet(monkeypatch, [("p1", 20.5, [("fanduel", 1.90, 1.90, 20), ("unibet_au", 1.90, 1.90, 30)])])
    # review 2026-11-30 (finding 1): FanDuel has no partner quoted, so it is not an Arbitrage Book choice now, but it is still
    # ELIGIBLE (the label reads the settlement table, not a feed gap): only Unibet AU's row is "Comparison only"
    assert s["arb_books"] == []
    assert {r["book"]: r["arb_leg"] for r in s["comparisons"]} == {"fanduel": True, "unibet_au": False}
    assert s["lag"]["two_family_lines"] == 0 and s["lag"]["both_under_limit"] == 0


def test_feed_gap_never_labels_an_eligible_book(monkeypatch):
    """Review 2026-11-30 (finding 1): with no BetRivers NFL quote in (the books worker down, or props not posted), FanDuel was
    arb_leg False and members read "Comparison only - not an arbitrage leg" on FanDuel's rows - a temporary gap shown as a fixed
    fact. Now: FanDuel is eligible (label off), only off the Arbitrage Book list; Bovada NFL (roster rule) stays labelled."""
    s, now = _sheet(monkeypatch, [("p1", 20.5, [("fanduel", 1.90, 1.90, 20), ("bovada", 1.90, 1.90, 30)])], sport="nfl")
    body = json.dumps({"as_of": iso(now), "method": {}, "sports": {"nfl": s}}).encode()
    m = wm.for_member(body, {"nfl": True})["sports"]["nfl"]
    assert m["arb_books"] == []
    assert {r["book"]: r["arb_leg"] for r in m["comparisons"]} == {"fanduel": True, "bovada": False}
    assert {b["id"]: b["arb_leg"] for x in m["priced_by"] for b in x["books"]} == {"fanduel": True, "bovada": False}
    assert s["arbitrage"] == [] and s["closest_pairs"] == []                       # nothing is manufactured


@pytest.mark.parametrize("sport,expect", [
    ("nba", {"fanduel": True, "betrivers": True, "bovada": False, "unibet_au": False, "pointsbet_au": False, "draftkings": False,
             "kalshi": False}),
    ("nfl", {"fanduel": True, "betrivers": True, "bovada": False, "unibet_au": False, "pointsbet_au": False, "draftkings": False,
             "polymarket": False})])
def test_arb_eligible_reads_the_settlement_table(sport, expect):
    """The real table: FanDuel and BetRivers void a sit-out in both sports; Bovada NBA's sit-out rule was not read and Bovada NFL
    keeps a sit-out on the roster rule; Unibet / PointsBet AU are not usable by US members; DraftKings' rules were not read;
    a prediction market is never a both-sides leg."""
    assert {b: wm.arb_eligible(b, sport) for b in expect} == expect


def test_owner_lag_needs_a_pair_at_this_exact_line(monkeypatch):
    """Review 2026-11-30 (finding 2): a whole-number NBA line, FanDuel (push rule not read) x BetRivers, can form no pair, yet it
    counted as a two-family line 'under the limit'. The lag counts now use the pair builder's own per-line test. NFL (both books
    refund a push) still counts. No pair is added or removed."""
    q = [("fanduel", 1.90, 1.90, 20), ("betrivers", 1.90, 1.90, 30)]
    s, _ = _sheet(monkeypatch, [("p1", 20.0, q)])
    assert s["lag"] == {"two_family_lines": 0, "both_under_limit": 0, "same_rules_lines": 0, "same_rules_under_limit": 0, "limit_s": 300}
    s, _ = _sheet(monkeypatch, [("p1", 20.0, q)], sport="nfl")
    assert s["lag"] == {"two_family_lines": 1, "both_under_limit": 1, "same_rules_lines": 1, "same_rules_under_limit": 1, "limit_s": 300}


def test_arb_coverage_counts_leg_books_prices_only(monkeypatch):
    """Review 2026-11-30 (finding 3): #/arb printed the all-books price count beside the leg-book count ("Checked 7 prices ... /
    2 books that can be an arbitrage leg" with 3 of the 7 from Bovada NFL and Unibet AU). The sheet now counts the leg books'
    own prices and lines; quotes_checked (all books, #/ev) is unchanged."""
    s, now = _sheet(monkeypatch, [("p1", 20.5, [("fanduel", 2.25, 1.65, 20), ("betrivers", 1.80, 1.85, 30),
                                                ("bovada", 1.90, 1.90, 30), ("unibet_au", 1.75, 1.90, 20)]),
                                  ("p2", 21.5, [("fanduel", 1.90, 1.90, 40), ("betrivers", 1.90, 1.90, 50), ("bovada", 1.88, 1.92, 60)]),
                                  ("p3", 22.5, [("bovada", 1.90, 1.90, 30)])], sport="nfl")
    assert s["quotes_checked"] == 8 and s["markets_checked"] == 3
    assert s["arb_quotes_checked"] == 4 and s["arb_markets_checked"] == 2
    member = wm.for_member(json.dumps({"as_of": iso(now), "method": {}, "sports": {"nfl": s}}).encode(), {"nfl": True})["sports"]["nfl"]
    assert member["arb_quotes_checked"] == 4 and member["arb_markets_checked"] == 2


def test_owner_slip_dialog_keeps_the_owners_book_names(monkeypatch):
    """Review 2026-11-30 (finding 4): get_market_slips cut the doc as a member for every caller, so the owner's slip dialog said
    "Other books (BetRivers, DraftKings and 1 more)" while the owner's page named Unibet (AU). The owner's dialog now keeps the
    names; a member's never does; the rows a slip may use are the member cut either way."""
    import workspace_api
    import workspace_price_slips
    from tests.book_rules_fixture import like_the_app
    like_the_app(monkeypatch, ("fanduel", "betrivers", "draftkings"))
    s, now = _sheet(monkeypatch, [("p1", 20.5, [("fanduel", 2.40, 1.60, 20), ("betrivers", 1.90, 1.90, 30), ("unibet_au", 1.94, 1.86, 30),
                                                ("draftkings", 1.90, 1.90, 30)])])
    body = json.dumps({"as_of": iso(now), "method": {}, "sports": {"nba": s}}).encode()
    row = wm.for_member(body, {"nba": True}, owner=True)["sports"]["nba"]["ev"][0]
    assert row["chance_from"] == "Other books (BetRivers, Unibet (AU), DraftKings)"
    monkeypatch.setenv("SCOUT_MARKET_TOOLS", "1")
    monkeypatch.setattr(wm, "shared", lambda *a: (200, body))
    monkeypatch.setattr(workspace_api, "access", lambda h, srv, q: {"nba": True})
    monkeypatch.setattr(workspace_api, "_limited", lambda *a: False)
    monkeypatch.setattr(workspace_price_slips, "log_draft", lambda out: None)
    # one clock for both requests (CI 2026-11-30): draft() stamps checked_at = time.time() per request, so on Linux (microsecond
    # clock) the owner's and the member's slips differed by ~0.2 ms; on Windows both calls usually landed in one ~0.5 ms tick.
    # Only this module's clock is pinned (to the sheet's own time); checked_at is still compared.
    monkeypatch.setattr(workspace_price_slips, "time", types.SimpleNamespace(time=lambda: now))

    class H:
        def __init__(self, owner):
            self.owner, self.sent = owner, None

        def _sports_owner(self):
            return self.owner

        def send(self, code, body):
            self.sent = (code, body)

    q = {"mode": "ev", "leg": row["leg_id"], "books": row["book"] + ":" + row["side"], "stake": "100",
         "quote": json.dumps([[row["book"], row["side"], row["odds"]]])}
    got = {}
    for owner in (True, False):
        h = H(owner)
        workspace_api.get_market_slips(h, None, q, "m1", None, "n")
        assert h.sent[0] == 200, h.sent
        got[owner] = h.sent[1]
    assert got[True]["checked_at"] == got[False]["checked_at"] == now
    assert got[True]["basis"]["chance_from"] == "Other books (BetRivers, Unibet (AU), DraftKings)"
    assert got[False]["basis"]["chance_from"] == "Other books (BetRivers, DraftKings and 1 more)"
    assert "Unibet" not in json.dumps(got[False])

    def strip(d):
        return re.sub(r'Other books \([^"]*\)"', 'X"', json.dumps(d, sort_keys=True))
    assert strip(got[True]) == strip(got[False])                                    # the same slip: only the wording differs
    # the cut itself: name_books keeps the member's rows and drops only the rewrite
    a = wm.for_member(body, {"nba": True}, owner=False, name_books=True)
    b = wm.for_member(body, {"nba": True}, owner=False)
    assert a["owner"] is False and strip(a) == strip(b) and "Unibet (AU)" in json.dumps(a)


def test_owner_lag_counts_only_books_that_can_be_a_leg(monkeypatch):
    """Live 2026-11-30: Unibet AU (fresh) counted as the second family, so lag.both_under_limit read 406/457 'fresh' while no
    usable pair was. FanDuel 20 s, Unibet AU 20 s, BetRivers 600 s: the only usable pairing is 600 s old."""
    s, _ = _sheet(monkeypatch, [("p1", 20.5, [("fanduel", 2.25, 1.65, 20), ("unibet_au", 1.75, 1.90, 20), ("betrivers", 1.75, 1.90, 600)]),
                                ("p2", 21.5, [("fanduel", 1.90, 1.90, 20), ("betrivers", 1.90, 1.90, 40)])])
    assert s["lag"] == {"two_family_lines": 2, "both_under_limit": 1, "same_rules_lines": 2, "same_rules_under_limit": 1, "limit_s": 300}
    assert s["arb_window"]["lines"] == 2 and s["arb_window"]["met"] == 1


def test_pairs_are_unchanged_by_the_book_list(monkeypatch):
    """The pair builder is untouched: same pair, same legs, same margin as before this change; Unibet AU never a leg."""
    s, _ = _sheet(monkeypatch, [("p1", 20.5, [("fanduel", 2.25, 1.65, 20), ("unibet_au", 1.75, 1.90, 20), ("betrivers", 1.80, 1.85, 30)])])
    assert len(s["arbitrage"]) == 1
    a = s["arbitrage"][0]
    assert [l["book"] for l in a["legs"]] == ["fanduel", "betrivers"]
    assert a["margin_pct"] == pytest.approx(round(mt.arb_two_way(2.25, 1.85)["margin_pct"], 3))
    assert {l["book"] for r in s["arbitrage"] + s["closest_pairs"] for l in r["legs"]} <= set(_ids(s["arb_books"]))


def test_member_never_sees_books_us_members_cannot_use(monkeypatch):
    s, now = _sheet(monkeypatch, [("p1", 20.5, [("fanduel", 2.25, 1.65, 20), ("unibet_au", 1.75, 1.90, 20), ("betrivers", 1.80, 1.85, 30)])],
                    sport="nfl")
    body = json.dumps({"as_of": iso(now), "method": {}, "sports": {"nfl": s}}).encode()
    owner = wm.for_member(body, {"nfl": True}, owner=True)
    assert any(r["book"] == "unibet_au" and r["arb_leg"] is False for r in owner["sports"]["nfl"]["comparisons"])
    assert "unibet_au" not in _ids(owner["sports"]["nfl"]["arb_books"])
    member = wm.for_member(body, {"nfl": True})
    assert "unibet_au" not in json.dumps(member) and "Unibet" not in json.dumps(member)
    assert _ids(member["sports"]["nfl"]["arb_books"]) == ["betrivers", "fanduel"]
    # an arb_books entry that reaches the cut anyway (an older build) is dropped for a member
    s2 = dict(s, arb_books=s["arb_books"] + [{"id": "unibet_au", "label": "Unibet (AU)"}])
    member = wm.for_member(json.dumps({"as_of": iso(now), "method": {}, "sports": {"nfl": s2}}).encode(), {"nfl": True})
    assert "unibet_au" not in json.dumps(member)


def test_member_fair_chance_sources_never_name_books_us_members_cannot_use(monkeypatch):
    """A FanDuel price rated by BetRivers, Unibet AU and DraftKings: the row's "Other books (...)" named Unibet (AU) to members.
    The member copy drops the name and counts it; the fair chance and every number are unchanged; the owner keeps the name."""
    from tests.book_rules_fixture import like_the_app
    like_the_app(monkeypatch, ("fanduel", "betrivers", "draftkings"))
    s, now = _sheet(monkeypatch, [("p1", 20.5, [("fanduel", 2.40, 1.60, 20), ("betrivers", 1.90, 1.90, 30), ("unibet_au", 1.94, 1.86, 30),
                                                ("draftkings", 1.90, 1.90, 30)]),
                                  ("p2", 21.5, [("fanduel", 1.80, 2.00, 20), ("betrivers", 1.92, 1.88, 30), ("unibet_au", 1.90, 1.90, 30),
                                                ("draftkings", 1.91, 1.89, 30)])])
    rows = s["ev"] + s["closest"]
    assert any("Unibet (AU)" in (r.get("chance_from") or "") for r in rows)           # the shared build names it (owner)
    body = json.dumps({"as_of": iso(now), "method": {}, "sports": {"nba": s}}).encode()
    owner = wm.for_member(body, {"nba": True}, owner=True)
    assert "Unibet (AU)" in json.dumps(owner)
    member = wm.for_member(body, {"nba": True})
    assert "Unibet" not in json.dumps(member) and "unibet_au" not in json.dumps(member)
    m = member["sports"]["nba"]
    by = {(r["book"], r["side"], r["line"]): r for r in s["ev"] + s["closest"]}
    for r in m["ev"] + m["closest"]:
        src = by[(r["book"], r["side"], r["line"])]
        assert r["p_cal"] == src["p_cal"] and r["per_100"] == src["per_100"] and r["families"] == src["families"]
    froms = {r["chance_from"] for r in m["ev"] + m["closest"]}
    assert "Other books (BetRivers, DraftKings and 1 more)" in froms or "Other books (FanDuel, BetRivers and 1 more)" in froms
    assert wm._member_from("Other books (Unibet (AU), PointsBet (AU))") == "Other books (2 more)"
    assert wm._member_from("Grader") == "Grader" and wm._member_from("Other books (FanDuel, DraftKings)") == "Other books (FanDuel, DraftKings)"


# ------------------------------------------------------------------------------------------------- the hub's Arbitrage Book list

def _hub_fn(name):
    src = (ROOT / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    m = re.search(r"\n  function " + name + r"\(d\)\{\n.*?\n  \}\n", src, re.S)
    assert m, name
    return m.group(0)


ARB_JS = """
const mtSports=d=>Object.keys(d?.sports||{}).filter(s=>H.mt.league==='all'||H.mt.league===s);
let H={mt:{league:'all'}};
%s
const inp=JSON.parse(require('fs').readFileSync(process.argv[2],'utf8'));
console.log(JSON.stringify(inp.map(([league,doc])=>{H.mt.league=league;return mtArbBooks(doc);})));
"""


def _run_arb_books(tmp_path, cases):
    js = tmp_path / "arb_books.cjs"
    js.write_text(ARB_JS % _hub_fn("mtArbBooks"), encoding="utf-8")
    data = tmp_path / "cases.json"
    data.write_text(json.dumps(cases), encoding="utf-8")
    out = subprocess.run([NODE, str(js), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_hub_arbitrage_book_list_reads_leg_books_only(tmp_path):
    leg = lambda b, l: {"book": b, "book_label": l}
    nfl = {"arb_books": [{"id": "fanduel", "label": "FanDuel"}, {"id": "betrivers", "label": "BetRivers"}],
           "ev": [{"book": "bovada", "book_label": "Bovada", "kind": "sportsbook"}, {"book": "kalshi", "book_label": "Kalshi", "kind": "prediction"}],
           "closest": [{"book": "unibet_au", "book_label": "Unibet (AU)"}],
           "comparisons": [{"book": "bovada", "book_label": "Bovada"}, {"book": "unibet_au", "book_label": "Unibet (AU)"}],
           "flagged": [{"legs": [leg("fanduel", "FanDuel"), leg("kalshi", "Kalshi")]}],
           "arbitrage": [], "closest_pairs": [{"legs": [leg("fanduel", "FanDuel"), leg("betrivers", "BetRivers")]}]}
    nba = {"ev": [{"book": "alpha", "book_label": "Alpha"}], "arbitrage": [{"legs": [leg("alpha", "Alpha"), leg("beta", "Beta")]}]}   # an older doc: no arb_books
    doc = {"owner": True, "sports": {"nfl": nfl, "nba": nba, "cs2": {}}}
    allb, nflb, nbab, cs2b = _run_arb_books(tmp_path, [["all", doc], ["nfl", doc], ["nba", doc], ["cs2", doc]])
    assert [b["id"] for b in allb] == ["alpha", "beta", "betrivers", "fanduel"]           # sorted by label
    assert [b["id"] for b in nflb] == ["betrivers", "fanduel"]                            # never Bovada, Kalshi or Unibet AU
    assert [b["id"] for b in nbab] == ["alpha", "beta"] and cs2b == []


def test_hub_coverage_counts_the_arbitrage_list_on_arbitrage():
    src = (ROOT / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    assert "if(mtMode()==='arb')return mtArbBooks(d);" in src
    assert "that can be an arbitrage leg" in src and "const MT_CMP_ONLY='Comparison only - not an arbitrage leg';" in src
