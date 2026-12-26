"""Price coverage, comparison-only lines and live deadlines for the member tools."""
import copy
import json

import pytest

import workspace_books as wb
import workspace_ev as ev
import workspace_listings as listings
import workspace_live_prices as live
import workspace_market_research as research
import workspace_markets as markets
from tests.test_market_handoff_1215 import GAME, KEY, NOW, PID, board, row
from tests.test_phase4_markets import fake, fixture_books_settle_like_the_app, iso  # noqa: F401
from tests.test_pickem_ev import rec
from tests.test_price_slips import NOW as DRAFT_TIME, market
from workspace_price_slips import DraftRefused, draft


def direct(snapshot, line=22.5, age=20, over=2.155556, under=1.875123, suffix=""):
    r = rec(KEY, line, app="fanduel", start=iso(NOW + 1200))
    r["player"]["id"] = PID
    r["event"]["id"] = GAME
    o = r["offer"]
    o["offer_id"] += suffix
    o.update(seen_at=iso(NOW - age))
    for side, price in (("over", over), ("under", under)):
        o[side].update(price=price, offered=price is not None)
    k = "fanduel", o["offer_id"]
    snapshot["index"][k] = dict(p=k[0], pid=PID, pkey=KEY, e=GAME, st="points", scope="full_game", l=line,
                                rev=o["revision"], variant="main", rec=json.dumps(r), start=iso(NOW + 1200))
    snapshot["props"][GAME, KEY, "points", "full_game"].append(k)
    return r


def quotes(snapshot, *records):
    return [b for key, b, x in live.board_quotes("nba", snapshot, records)[0] if key[0] == "fanduel"]


def test_exact_revision_keeps_the_original_prices_without_rounding_a_line():
    s = board(age=20)
    slim = s["index"]["underdog", "u"]["books"][0][0]
    slim.update(kind="devig", over=2.1556, under=1.8751)
    r = direct(s)
    assert [(b["over"], b["under"]) for b in quotes(s, r)] == [(2.155556, 1.875123)]
    # A materially different reading invalidates the entire tied revision.
    other = direct(s, over=2.155557, suffix="2")
    assert not any(b["over"] or b["under"] for b in quotes(s, r, other))
    assert {b["line"] for b in quotes(s, r, direct(s, line=23.5, suffix="3"))} == {22.5, 23.5}
    assert slim["over"] == 2.1556


def test_latest_snapshot_or_withdrawal_supersedes_older_both_sides():
    s = board()
    r = direct(s, under=None)
    assert [(b["over"], b["under"]) for b in quotes(s, r)] == [(2.155556, None)]
    del s["index"]["underdog", "u"]
    batch, _ = live.board_quotes("nba", s, [r])
    def replace(rows):
        return live.freshen(None, "nba", s, batch, NOW, {("fanduel", GAME): (NOW - 1, rows)}, all_markets=True)
    assert [b["over"] for _, b, _ in replace([row(over=1.97)])] == [1.97]
    assert replace([]) == []
    assert replace([row(pid="unrelated")]) == []
    assert replace([row(scope="first_half")]) == []


@pytest.mark.parametrize("field", ["event", "player", "period", "revision", "inactive", "listing"])
def test_foreign_or_inactive_book_record_cannot_add_a_market(field):
    s = board()
    r = direct(s, line=23.5)
    if field in ("event", "player"):
        r[field]["id"] = "different"
    elif field == "period":
        r["market"]["period"] = "first_half"
    elif field == "revision":
        r["offer"]["revision"] = "moved"
    elif field == "inactive":
        r["event"]["status"] = "started"
    else:
        r["inventory_only"] = True
    assert [b["line"] for b in quotes(s, r)] == [22.5]


@pytest.mark.parametrize("field", ["suspended", "closed", "locked", "promotional", "expired", "cancelled", "feed"])
def test_latest_unavailable_book_cannot_fall_back_to_a_compact_quote(field):
    s = board()
    x = s["index"]["underdog", "u"]
    x["books"][0].pop()  # the FanDuel quote is the last price on the whole event
    active = direct(s, age=60)
    newer = direct(s, age=15, suffix="-newer")
    if field == "feed":
        s["feeds"] = {"fanduel": {"state": "stale"}}
    elif field == "expired":
        newer["offer"]["expires_at"] = iso(NOW)
    elif field == "cancelled":
        newer["event"]["status"] = "cancelled"
    else:
        newer["offer"][field] = True
    for rows in ([newer, active], [active, newer]):
        got = live.attached(None, "nba", s, {}, NOW, records=rows)
        assert live.rows_for(got, x) == []
    assert len(x["books"][0]) == 1


@pytest.mark.parametrize("field", ["suspended", "closed", "locked", "promotional", "expired", "cancelled", "single", "view_only"])
def test_explicit_app_closure_prevents_price_and_model_rows(monkeypatch, field):
    from tests.test_pickem_ev import snap
    r = rec("app", 15.5, start=iso(NOW + 2400))
    r["offer"]["seen_at"] = iso(NOW - 29)
    if field == "cancelled":
        r["event"]["status"] = "cancelled"
    elif field == "single":
        r["offer"]["over"]["offered"] = False
    elif field == "expired":
        r["offer"]["expires_at"] = iso(NOW)
    elif field == "view_only":
        r[field] = True
    else:
        r["offer"][field] = True
    s = snap([(r, [])])
    monkeypatch.setattr(ev.time, "time", lambda: NOW)
    monkeypatch.setattr(wb, "records", lambda srv, lg: ([r], s) if lg == "nba" else (None, None))
    monkeypatch.setattr(live, "active", lambda *args: {})
    monkeypatch.setattr(listings, "LIVE", {})
    monkeypatch.setattr(ev, "_LEGS", {})
    assert not ev._legs(None)[1]


@pytest.mark.parametrize("problem", ["wrong_side", "missing", "blocked", "underdog", "unspecified"])
def test_one_sided_reference_needs_an_explicit_matching_prizepicks_fact(problem):
    o = dict(platform="prizepicks", over={"offered": True}, under={"offered": False})
    sc = dict(side="over", offer_fact={"actionable": True, "kind": "one_sided"})
    assert ev._listed_sides(o, sc)
    if problem == "wrong_side":
        sc["side"] = "under"
    elif problem == "missing":
        del o["under"]
    elif problem == "blocked":
        sc["offer_fact"]["actionable"] = False
    elif problem == "underdog":
        o["platform"] = "underdog"
    elif problem == "unspecified":
        del sc["offer_fact"]
    assert not ev._listed_sides(o, sc)


def test_price_needs_its_other_books_until_the_moment_of_drafting(fake):  # noqa: F811
    sheet = markets.sheet(None, "nba", fake)
    r = next(r for r in sheet["ev"] if r["book"] == "oddsapi:draftkings" and r["line"] == 20.5)
    until = wb._ts(r["consensus_until"])
    assert until == pytest.approx(fake + markets.CONSENSUS_MAX_AGE_S - 40, abs=1)
    args = ({"sports": {"nba": sheet}, "method": {}}, "ev", r["leg_id"], r["book"] + ":" + r["side"], 100)
    assert len(draft(*args, now=until - 1)["slips"]) == 1
    with pytest.raises(DraftRefused, match="expired"):
        draft(*args, now=until)


def test_lock_time_can_precede_tipoff_for_a_pair():
    d, pair = market()
    pair["lock_utc"] = iso(DRAFT_TIME)
    with pytest.raises(DraftRefused, match="started"):
        draft(d, "arb", pair["leg_id"], "fanduel,betrivers", 100, now=DRAFT_TIME)


def test_pair_and_straight_stop_at_the_display_deadline():
    for mode, books, life in (("arb", "fanduel,betrivers", 300), ("ev", "fanduel:over", 1800)):
        d, row = market(mode)
        price = row["legs"][0] if mode == "arb" else row
        deadline = wb._ts(price["seen_at"]) + life
        assert draft(d, mode, row["leg_id"], books, 100, now=deadline - .001)
        with pytest.raises(DraftRefused, match="price"):
            draft(d, mode, row["leg_id"], books, 100, now=deadline)


def test_show_distinct_markets_without_inventing_probabilities():
    rows = [{"stat": "assists", "rank": i} for i in range(200)]
    rows.extend([{"stat": "points", "rank": 201}, {"stat": "rebounds", "rank": 202}])
    varied = research.varied(rows, 10, lambda r: r["rank"])
    assert len(varied) == 10 and {r["stat"] for r in varied} == {"assists", "points", "rebounds"}
    leg = dict(line=10.5, sport="nba", app="prizepicks", stat_label="Points")
    f = dict(sources=[dict(book="fanduel", kind="sportsbook", line=10.5, age_s=10)],
             dropped=[dict(book="betrivers", kind="sportsbook", line=11.5, age_s=13, reason="different line"),
                      dict(book="old", kind="sportsbook", line=9.5, age_s=601, reason="different line"),
                      dict(book="one", kind="sportsbook", line=10.5, age_s=2, reason="one-sided")])
    result = research.reference(leg, f, {}, NOW, {"sportsbook": 600})
    assert [v["line"] for v in result["comparisons"]] == [10.5, 11.5]
    assert result["reference_only"] and not {"p_market", "ev", "p_model", "key"} & result.keys()


def test_member_research_pages_preserve_current_modifiers_without_an_entry_price(tmp_path):
    from tests.test_ui_race_guards_1221 import NODE, _node, _slice, _src
    if not NODE:
        pytest.skip("Node is unavailable")
    source = _src("upgrade-ev.js")
    values = _node("""
const assert = require('node:assert/strict'), C={SPORTS:{nba:'NBA'},when:x=>x}, esc=String, appName=()=> 'Underdog';
const nowMs=()=> Date.parse("2026-12-26T02:40:00Z"),S={f:{sport:'nba',lo:'',hi:'',evOnly:true}};
""" + _slice(source, "const pct =", "function play(")
        + _slice(source, "function legOdds(", "function addBtn(")
        + _slice(source, "function offerDeadline(", "const legKey =")
        + _slice(source, "let browseMarket =", "function priceTools(") + """
const base={sport:'nba',line:4.5,app:'underdog',event:'Home game',start_utc:'2026-12-26T05:00:00Z',
            offer_until:'2026-12-26T02:41:00Z'};
const current={...base,player:'Active',stat_label:'Rebounds',side:'under',multiplier:1.043,p_market:.57,ev:null,be:null};
const d={research_lines:Array.from({length:9},(_,i)=>({...base,reference_only:true,stat_label:'Assists',player:'Test '+i}))};
const model=['over','under'].map(side=>({...base,player:'Back',side,stat_label:'Points',p_shown:.55}));
model.push({...model[0],player:'Expired',offer_until:'2026-12-26T02:39:59Z'});
const page=()=>lineResearch(d,[current],model,false);
const one=page();
assert(one.includes('Under')&&one.includes('1.043× pick · Entry payout needed'));
assert(one.includes('Back')&&!one.includes('Expired')&&one.includes('1 / 2'));
assert(legOdds(current).includes('1.043× pick')&&legOdds(current).includes('Check entry price'));
assert(!legOdds({...current,multiplier:null}).includes('× pick'));
assert(!one.includes('data-ev="add"')&&!one.includes('vs base'));
browsePage=1;
const two=page();
assert(two.includes('2 / 2')&&two.includes('Test 8')&&!two.includes('Active'));
S.f.q='Back';
assert(page().includes('Back')&&!page().includes('Active')&&!page().includes('Expired'));
console.log(JSON.stringify({count:(one.match(/<li>/g)||[]).length+(two.match(/<li>/g)||[]).length}));
""", tmp_path)
    assert values["count"] == 11


def test_inventory_stays_on_its_app_and_disappears_on_lock(monkeypatch):
    r = rec("person", 42.5, stat="fantasy_score", start=iso(NOW + 1800))
    r["market"]["stat_label"] = "Fantasy Score"
    r.update(inventory_only=True, inventory_until=NOW + 120)
    r["offer"]["seen_at"] = iso(NOW - 45)
    r["event"]["lock_utc"] = iso(NOW + 10)
    old = copy.deepcopy(r)
    old["offer"]["seen_at"] = iso(NOW - 600)
    cards = {("prizepicks", "current"): (json.dumps(r),), ("prizepicks", "old"): (json.dumps(old),)}
    monkeypatch.setattr(listings, "LIVE", {"nba": dict(cards=cards, at=NOW - 30, stop=NOW + 240, full_at=NOW - 30)})
    monkeypatch.setattr(listings, "enabled", lambda: True)
    monkeypatch.setattr(listings, "keep_s", lambda: 120)
    monkeypatch.setattr(research, "_CACHE", {})
    monkeypatch.setattr(ev, "_legs", lambda srv: ((), []))
    monkeypatch.setattr(ev, "_FAIR", {})
    d = ev.build(None, ev.params({"app": "prizepicks"}), {"nba": True}, NOW)
    assert not d["rows"] and not d["model_only"]
    entry, = d["research_lines"]
    assert entry["stat_label"] == "Fantasy Score" and entry["reference_only"]
    assert not {"ev", "p_market", "key", "revision", "side", "p_model"} & entry.keys()
    assert research.inventory("nba", NOW, "underdog") == []
    assert research.inventory("nba", NOW + 10, "prizepicks") == []
    assert not ev.build(None, ev.params({"app": "prizepicks"}), {"nba": False}, NOW)["research_lines"]


def test_app_feed_failure_and_stale_are_distinct_from_empty(monkeypatch):
    import time
    import workspace_auto

    now = time.time()
    r = rec("person", 3.5)
    r["offer"]["seen_at"] = iso(now - 30)
    snap = dict(body=b"board", index={}, feeds={"prizepicks": {"state": "stale"}})
    monkeypatch.setattr(wb, "records", lambda srv, s: ([r], snap) if s == "nba" else (None, None))
    monkeypatch.setattr(live, "active", lambda *args: {})
    monkeypatch.setattr(listings, "LIVE", {})
    monkeypatch.setattr(ev, "_LEGS", {})
    monkeypatch.setattr(ev, "_FAIR", {})
    p = ev.params({"app": "prizepicks"})
    d = ev.build(None, p, {"nba": True, "nfl": True}, now)
    assert d["app_status"] == {"nba": "stale", "nfl": "unavailable"} and not d["rows"]
    assert not workspace_auto._fresh_positive(d)
    snap["feeds"]["prizepicks"]["state"] = "ok"
    current = ev.build(None, p, {"nba": True}, now)
    assert current["app_status"] == {} and current["research_lines"]
    k = r["offer"]["platform"], r["offer"]["offer_id"]
    monkeypatch.setattr(listings, "enabled", lambda: True)
    monkeypatch.setitem(listings.LIVE, "nba", dict(at=now, stop=now + 60, omit={k}, cards={}))
    assert not ev.build(None, p, {"nba": True}, now)["research_lines"]


def test_inventory_cap_cannot_displace_a_market_or_period():
    cards = {}
    for j in range(7):
        for i in range(50):
            r = rec(f"player-{i}", 35.5, stat="fantasy_score", start=iso(NOW + 1800))
            r["market"].update(stat_label="Fantasy Score", period=f"period-{j}", period_label=f"Period {j}")
            r["offer"].update(seen_at=iso(NOW - 10))
            r.update(inventory_only=True, inventory_until=NOW + 100)
            cards["prizepicks", f"{j}-{i}"] = (json.dumps(r),)
    r["market"].update(stat_label="Steals", period="full_game", period_label="Full game")
    cards["prizepicks", "final"] = (json.dumps(r),)
    sample = research._inventory("nba", cards, NOW, 120)["prizepicks"]
    assert len(sample) == 240
    assert {r["stat_label"] for r in sample} == {"Steals", "Fantasy Score"}
    assert len({r["period_label"] for r in sample}) == 8


def test_inventory_uses_spare_room_but_drops_locked_expired_and_suspended_rows():
    cards = {}
    for i in range(15):
        r = rec(f"player-{i}", 2.5, stat="assists", start=iso(NOW + 1800))
        r["offer"].update(seen_at=iso(NOW - 10), expires_at=iso(NOW + (40 if i < 12 else 0)))
        r.update(inventory_only=True, inventory_until=NOW + 100)
        if i == 10:
            r["event"]["locked"] = True
        if i == 11:
            r["offer"]["suspended"] = True
        cards["prizepicks", str(i)] = (json.dumps(r),)
    sample = research._inventory("nba", cards, NOW, 120)["prizepicks"]
    assert len(sample) == 10 and {x["player"] for x in sample} == {f"Player player-{i}" for i in range(10)}
    assert all(x["reference_only"] and wb._ts(x["offer_until"]) == NOW + 40 for x in sample)
    assert not research._inventory("nba", cards, NOW + 40, 120)


def test_comparison_only_and_reused_offer_ids_can_never_generate_a_slip(monkeypatch):
    import workspace_price_slips as slips
    from types import SimpleNamespace
    monkeypatch.setattr(slips, "time", SimpleNamespace(time=lambda: NOW))
    leg = dict(sport="nba", book="prizepicks", row_id="a", side="over", line=2.5, rev="new", line_type="standard")
    row = dict(key="nba|prizepicks|a", side="over", line=2.5, revision="old", p_market=.62, ev=.08,
               basis="market", sources=[dict(kind="sportsbook", age_s=30)])
    doc = dict(as_of=iso(NOW), rows=[row])
    assert not slips.positive_pool([leg], doc)
    row["revision"] = "new"
    assert len(slips.positive_pool([leg], doc)) == 1
    row["reference_only"] = True
    assert not slips.positive_pool([leg], doc)
    d, pair = market()
    pair["reference_only"] = True
    with pytest.raises(DraftRefused, match="Comparison"):
        draft(d, "arb", pair["leg_id"], "fanduel,betrivers", 100, now=DRAFT_TIME)
