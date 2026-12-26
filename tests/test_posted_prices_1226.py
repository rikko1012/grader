"""Secondary prices on EV are member-only comparisons, never inputs to EV or slips."""
from copy import deepcopy

import pytest

import card_books
import supplemental_quotes as sq
import workspace_books as wb
import workspace_ev as ev
import workspace_listings as listing
import workspace_market_research as research
from tests.test_comparison_prices_1221 import T, board, quote, seed


def pair(book="betrivers", kind="decimal", over=1.91, under=1.93, sport="nba"):
    anchor = seed(sport)[2]
    price = quote(sport, book=book, kind=kind, line=anchor["offer"]["line"], over=over, under=under)
    return anchor, sq._record(sport, anchor, price, T+100)


def sample(recs, rows, feeds=None):
    return research._pair_sample("nba", recs, feeds or {}, rows, T, sq._AGE, research._PAIR_UNITS)


@pytest.mark.parametrize("book,kind,a,b", [
    ("betrivers", "decimal", 1.98, 1.90), ("fanduel", "decimal", 1.92, 1.95),
    ("novig", "ask", .55, .48), ("sleeper", "multiplier", 1.75, 1.94),
    ("splash", "chance", .57, .48), ("hotstreak", "multiplier", 1.12, .84),
])
def test_pair_keeps_explicit_native_units_and_no_chance_or_ev(book, kind, a, b):
    r, p = pair(book, kind, a, b)
    before = deepcopy([r, p])
    got = sample([r], [p])["underdog"][0]
    assert got["reference_only"] and got["posted_only"]
    assert not {"key", "ev", "p_model", "p_market", "multiplier", "side", "units", "grade"}.intersection(got)
    q, = got["comparisons"]
    assert (q["kind"], q["over"], q["under"]) == (kind, a, b)
    assert [r, p] == before


@pytest.mark.parametrize("field,value", [
    ("sport", "nfl"), ("event.id", "wrong"), ("player.id", "other"), ("player.key", "other"),
    ("event.status", "started"), ("event.lock_utc", T), ("event.start_utc", T+4000),
    ("offer.revision_kind", "partial"), ("offer.source_period", "first_half"), ("offer.line", 5.0),
    ("offer.over.offered", False), ("offer.under.price", None), ("offer.over.price", 1.0),
    ("offer.expires_at", T), ("offer.seen_at", T+1), ("offer.seen_at", T-1201), ("offer.closed", True),
    ("slip_ok", True), ("offer.platform", "unibet_au"), ("offer.price_kind", "ask"),
    ("market.stat", "assists"), ("market.period", "second_half"), ("comparison_only", False),
])
def test_fail_closed_on_incomplete_or_wrong_secondary_price(field, value):
    r, p = pair()
    keys, obj = field.split("."), p
    for k in keys[:-1]:
        obj = obj[k]
    obj[keys[-1]] = value
    assert not sample([r], [p])


def test_ambiguity_fantasy_market_and_suspended_rows_do_not_match():
    r, p = pair()
    conflict = deepcopy(p)
    conflict["offer"]["under"]["price"] = 1.92
    assert not sample([r], [p, conflict])
    assert not sample([r, r], [p])
    assert not sample([r], [p], {"underdog": {"state": "paused"}})
    assert not sample([r], [pair("novig", "ask", .51, .48)[1]])
    for change in ({"seen_at": T-1800}, {"expires_at": "bad"}, {"suspended": True}, {"offer_id": ""}):
        assert not sample([dict(r, offer=dict(r["offer"], **change))], [p])
    for row in (r, p):
        row["market"].update(stat="fantasy_score", stat_label="Fantasy Score")
    assert not sample([r], [p])


@pytest.fixture
def publish(monkeypatch):
    for flag in (card_books.FLAG, "SCOUT_BOOK_BETRIVERS", "SCOUT_RESEARCH_1220", "SCOUT_PRICE_COMPARISON"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setattr(sq.novig_quotes, "snapshot", lambda *args: None)
    monkeypatch.setattr(sq, "CACHE", {})
    monkeypatch.setattr(card_books, "_BOARD", {})
    monkeypatch.setattr(wb, "_PARSED", {})
    monkeypatch.setattr(research, "_PAIR_CACHE", {})
    monkeypatch.setattr(listing, "LIVE", {})
    monkeypatch.setattr(listing, "enabled", lambda: True)

    def warm(sport):
        r, p = pair(sport=sport)
        body, snap = board(r)
        recs = [r]
        card_books._BOARD[sport] = (recs, snap, [], None)
        wb._PARSED[sport] = (body, recs, None, 1)
        sq._keep(sport, body, None, sq._inputs(sport, T), T, T+45, body, hard=T+120, tail=sq._tail([p]))
        return r["offer"]["offer_id"]
    return warm


def test_read_only_local_publication_cache_replacement_and_withdrawals(monkeypatch, publish):
    read = lambda now=T: research.posted("nba", now, "underdog")
    assert not read()
    oid = publish("nba")
    row, = read()
    assert "_offer" not in row and row["comparisons"][0]["label"] == "BetRivers"
    assert not read(T+45) and not read(T-1)
    assert not research.posted("nba", T, "prizepicks")
    for k in ("payouts", "omit"):
        listing.LIVE["nba"] = {k: {("underdog", oid)}}
        assert not read()
    listing.LIVE.clear()
    monkeypatch.setenv("SCOUT_BOOK_BETRIVERS", "0")
    assert not read()
    monkeypatch.setenv("SCOUT_BOOK_BETRIVERS", "1")
    assert read()
    wb._PARSED.clear()
    assert not read()


def test_sport_access_and_no_extra_ev_or_slip_legs(monkeypatch, publish):
    publish("nhl")
    monkeypatch.setattr(ev, "_priced", lambda *args, **kwargs: ([], {}, T))
    monkeypatch.setattr(ev, "_eligibility", lambda *args: None)
    params = ev.params({"app": "underdog"})
    sheet = lambda allowed: ev.build(None, params, {"nhl": allowed}, now=T)
    assert not sheet(False)["research_lines"]
    yes = sheet(True)
    assert [x["sport"] for x in yes["research_lines"]] == ["nhl"]
    assert not yes["sports"] and not yes["rows"] and not yes["model_only"]
    assert not any(yes["plays"].values())


def direct_fixture(sport="nba", book="bovada"):
    r, p = pair(book=book, sport=sport)
    for k in ("comparison_only", "exchange_only", "slip_ok"):
        p.pop(k)
    p["offer"].pop("price_kind")
    p["payout"] = {"basis": "price", "break_even": {s: round(1 / p["offer"][s]["price"], 4) for s in ("over", "under")}}
    snap = {"body": object(), "index": {}, "props": {}, "feeds": {"underdog": {"state": "ok"}}}
    for row in (r, p):
        o, e, m, player = (row[k] for k in ("offer", "event", "market", "player"))
        key = o["platform"], o["offer_id"]
        snap["index"][key] = dict(p=key[0], rid=key[1], rev=o["revision"], pid=player["id"], pkey=player["key"],
                                  l=o["line"], e=e["id"], st=m["stat"], scope=m["period"], variant="main", start=e["start_utc"])
        snap["props"].setdefault((e["id"], player["key"], m["stat"], m["period"]), []).append(key)
    return r, p, snap


@pytest.mark.parametrize("sport,book,warning", [
    ("nba", "fanduel", None), ("nba", "betrivers", None), ("nba", "bovada", "Settlement rules unverified"),
    ("nfl", "bovada", "Active roster may count without a snap"),
])
def test_exact_direct_pair_preserves_the_book_terms(sport, book, warning):
    r, p, snap = direct_fixture(sport, book)
    original = deepcopy([r, p])
    x = snap["index"]["underdog", r["offer"]["offer_id"]]
    m = research.direct_index(sport, [r, p], snap, {}, T, [book])
    q, = research.direct_prices(sport, r, x, m, [], T, [book])
    assert q.get("rule") == warning and q["over"] == 1.91 and q["under"] == 1.93
    assert q["line"] == r["offer"]["line"] and not {"p", "p_market", "ev", "key"}.intersection(q)
    assert [r, p] == original


@pytest.mark.parametrize("loses", ["name", "id", "side", "source", "scope", "price", "locked", "withdrawn", "conflict", "stale"])
def test_direct_pair_rejects_incomplete_or_changed_terms(loses):
    r, p, snap = direct_fixture()
    books = ["bovada"]
    records, groups = [r, p], {}
    x = snap["index"]["underdog", r["offer"]["offer_id"]]
    if loses == "name":
        p["player"]["name"] += " Jr"
    elif loses == "id":
        p["player"]["id"] = "other"
    elif loses == "side":
        p["offer"]["under"]["offered"] = False
    elif loses == "source":
        p["payout"]["basis"] = "entry"
    elif loses == "scope":
        p["market"]["period"] = "1h"
    elif loses == "price":
        p["payout"]["break_even"]["under"] = .99
    elif loses == "locked":
        p["event"]["lock_utc"] = T
    elif loses == "withdrawn":
        groups["bovada", p["event"]["id"]] = T, []
    elif loses == "conflict":
        blocked = deepcopy(p)
        blocked["offer"]["suspended"] = True
        records.append(blocked)
    elif loses == "stale":
        p["offer"]["seen_at"] = T-1201
    m = research.direct_index("nba", records, snap, groups, T, books)
    assert not research.direct_prices("nba", r, x, m, [], T, books)


def test_handoff_withdrawal_replaces_also_the_supplemental_comparison(monkeypatch, publish):
    import workspace_live_prices as live
    publish("nba")
    r = card_books._BOARD["nba"][0][0]
    assert research.posted("nba", T, "underdog")
    monkeypatch.setattr(live, "cached", lambda *args: {("betrivers", r["event"]["id"]): (T, [])})
    assert not research.posted("nba", T, "underdog")


def test_unconfirmed_pair_is_only_research_and_a_withdrawal_is_final(monkeypatch):
    import workspace_live_prices as live
    r, price, snap = direct_fixture()
    groups = {}
    monkeypatch.setenv("SCOUT_BOOK_BOVADA", "1")
    monkeypatch.setattr(ev.time, "time", lambda: T)
    monkeypatch.setattr(ev, "_LEGS", {})
    monkeypatch.setattr(ev, "_FAIR", {})
    monkeypatch.setattr(ev, "_eligibility", lambda *a: None)
    monkeypatch.setattr(wb, "records", lambda srv, sport: ([r, price], snap) if sport == "nba" else (None, None))
    monkeypatch.setattr(live, "active", lambda *args: groups)
    monkeypatch.setattr(listing, "enabled", lambda: False)
    monkeypatch.setattr(research, "posted", lambda *args, **kwargs: [])
    params = ev.params({"app": "underdog", "min_books": "1"})

    def read():
        doc = ev.build(None, params, {"nba": True}, now=T)
        assert not doc["rows"] and not any(doc["plays"].values())
        return [row for row in doc["research_lines"] if row.get("posted_only")]

    row, = read()
    assert row["reference_only"] and row["comparisons"][0].get("rule")
    monkeypatch.setenv("SCOUT_BOOK_BOVADA", "0")
    assert not read()
    monkeypatch.setenv("SCOUT_BOOK_BOVADA", "1")
    key = "bovada", r["event"]["id"]
    groups[key] = T-2, []
    assert not read()
    groups[key] = T-1, [[r["player"]["id"], "points", "full_game", r["offer"]["line"], 2.02, 1.83, "main"]]
    row, = read()
    assert row["comparisons"][0]["over"] == 2.02
    groups[key] = T, []
    assert not read()


def contract_pair(sport, book):
    r, p, snap = direct_fixture(sport, book)
    p["market"]["line_type"] = "standard"
    p["offer"]["seen_at"] = wb._iso(T - 899)
    for side, ask in (("over", .53), ("under", .51)):
        p["offer"][side].update(price=None, ask=ask)
        p["payout"]["break_even"][side] = ask
    return r, p, snap


@pytest.mark.parametrize("sport,book,rule", [
    ("nba", "polymarket", "Over loses if the player sits out"),
    ("nfl", "polymarket", "Over loses if the player sits out"),
    ("nba", "kalshi", "A sit-out settles at fair price"),
    ("nfl", "kalshi", "A sit-out settles at fair price"),
])
def test_exact_contract_ask_is_only_member_research_and_expires(monkeypatch, sport, book, rule):
    import workspace_live_prices as live
    import workspace_sports
    r, p, snap = contract_pair(sport, book)
    for k in ("SCOUT_RESEARCH_1220", "SCOUT_PRICE_COMPARISON", "SCOUT_SUPPLEMENTAL_EXCHANGES", "SCOUT_BOOK_" + book.upper()):
        monkeypatch.setenv(k, "1")
    monkeypatch.setattr(workspace_sports, "_exchange_on", lambda: True)
    monkeypatch.setattr(ev.time, "time", lambda: T)
    monkeypatch.setattr(ev, "_LEGS", {})
    monkeypatch.setattr(ev, "_FAIR", {})
    monkeypatch.setattr(ev, "_eligibility", lambda *a: None)
    monkeypatch.setattr(wb, "records", lambda srv, sp: ([r, p], snap) if sp == sport else (None, None))
    monkeypatch.setattr(live, "active", lambda *args: {})
    monkeypatch.setattr(listing, "enabled", lambda: False)
    monkeypatch.setattr(research, "posted", lambda *args, **kwargs: [])
    params = ev.params({"app": "underdog", "min_books": "1"})

    def read(now=T, allowed=True):
        doc = ev.build(None, params, {sport: allowed}, now=now)
        assert not doc["rows"] and not any(doc["plays"].values())
        return [row for row in doc["research_lines"] if row.get("posted_only")]

    assert not read(allowed=False)
    row, = read()
    assert row["reference_only"] and row["comparisons"] == [
        dict(label=p["offer"]["platform_label"], kind="ask", over=.53, under=.51, rule=rule,
             line=r["offer"]["line"], seen_at=wb._iso(T - 899), expires_at=wb._iso(T + 1))]
    assert not set(row).intersection(("key", "offer_id", "p_model", "p_market", "units", "ev", "grade"))
    assert not read(T+1)  # even if the cached legs have not rolled yet
    for flag in ("SCOUT_SUPPLEMENTAL_EXCHANGES", "SCOUT_BOOK_" + book.upper(), "SCOUT_PRICE_COMPARISON"):
        monkeypatch.setenv(flag, "0")
        assert not read()
        monkeypatch.setenv(flag, "1")
        assert read()
    monkeypatch.setattr(workspace_sports, "_exchange_on", lambda: False)
    assert not read()


@pytest.mark.parametrize("problem", [
    "crossed", "future", "expired", "under", "decimal", "factor", "stale", "moved", "other_period",
    "halted", "other_player", "other_team", "nearby", "line_type", "state", "feed", "conflict",
])
def test_no_stale_ambiguous_or_converted_contract_price(problem):
    r, p, snap = contract_pair("nba", "polymarket")
    book, o, rows = "polymarket", p["offer"], [r, p]
    if problem == "crossed":
        o["over"]["ask"] = p["payout"]["break_even"]["over"] = .48
    elif problem == "future":
        o["seen_at"] = T+1
    elif problem == "expired":
        o["expires_at"] = T
    elif problem == "under":
        o["under"]["offered"] = False
    elif problem == "decimal":
        o["over"]["price"] = 1.88
    elif problem == "factor":
        o["under"]["payout"] = .9
    elif problem == "stale":
        o["seen_at"] = T-900
    elif problem == "moved":
        p["payout"]["break_even"]["under"] = .57
    elif problem == "other_period":
        o["source_period"] = "first_half"
    elif problem == "halted":
        o["halted"] = True
    elif problem == "other_player":
        p["player"]["id"] += "2"
    elif problem == "other_team":
        p["player"]["team"] = "Other"
    elif problem == "nearby":
        p["exchange_only"] = True
    elif problem == "line_type":
        p["market"]["line_type"] = "alternate"
    elif problem == "state":
        p["state"]["kind"] = "closed"
    elif problem == "feed":
        snap["feeds"][book] = {"state": "unavailable"}
    elif problem == "conflict":
        rows.append(dict(p, offer=dict(o, suspended=True)))
    m = research.direct_index("nba", rows, snap, {}, T, [book])
    x = snap["index"]["underdog", r["offer"]["offer_id"]]
    assert not research.direct_prices("nba", r, x, m, [], T, [book])


def test_supplemental_ask_checks_native_provider_switches(monkeypatch, publish):
    import workspace_sports
    monkeypatch.setattr(workspace_sports, "_exchange_on", lambda: True)
    monkeypatch.setenv("SCOUT_BOOK_POLYMARKET", "1")
    monkeypatch.setenv("SCOUT_SUPPLEMENTAL_EXCHANGES", "1")
    publish("nba")
    r, p = pair("polymarket", "ask", .59, .47)
    c = sq.CACHE["nba"]
    sq._keep("nba", c[0], None, c[2], T, T+45, c[5], hard=T+120, tail=sq._tail([p]))
    row, = research.posted("nba", T, "underdog")
    assert row["reference_only"] and row["comparisons"][0]["kind"] == "ask"
    monkeypatch.setattr(workspace_sports, "_exchange_on", lambda: False)
    assert not research.posted("nba", T, "underdog")
    monkeypatch.setattr(workspace_sports, "_exchange_on", lambda: True)
    monkeypatch.setenv("SCOUT_BOOK_POLYMARKET", "0")
    assert not research.posted("nba", T, "underdog")


def test_hidden_league_cannot_populate_book_filters_or_requirements(monkeypatch):
    import workspace_live_prices as live
    r, p, snap = direct_fixture(book="fanduel")
    monkeypatch.setenv("SCOUT_BOOK_FANDUEL", "1")
    monkeypatch.setattr(ev.time, "time", lambda: T)
    for k in ("_LEGS", "_FAIR", "_KNOWN"):
        monkeypatch.setattr(ev, k, {})
    monkeypatch.setattr(ev, "_eligibility", lambda *a: None)
    monkeypatch.setattr(wb, "records", lambda srv, sport: ([r, p], snap) if sport == "nba" else (None, None))
    monkeypatch.setattr(live, "active", lambda *args: {})
    monkeypatch.setattr(listing, "enabled", lambda: False)
    monkeypatch.setattr(research, "posted", lambda *args, **kwargs: [])
    request = {"app": "underdog", "req": "fanduel"}
    for granted in (True, False, True):
        access = {"nba": granted, "nfl": False}
        params = ev.params(request, ev.known_books(None, access))
        doc = ev.build(None, params, access, now=T)
        assert doc["params"]["req"] == (["fanduel"] if granted else [])
        assert [b["id"] for b in doc["options"]["books"]] == doc["params"]["req"]
        if not granted:
            assert not any(doc[k] for k in ("rows", "model_only", "sports", "app_status", "research_lines"))


def test_keep_sportsbook_priority_and_use_only_full_lifetime_duplicates_for_new_cards():
    def row(i, kinds, lifetime=60):
        return dict(sport="nba", app="underdog", reference_only=True, posted_only=True,
                    start_utc=wb._iso(T+500), offer_until=wb._iso(T+120), line=8.5,
                    player=f"Fixture {i:02}", team="AAA", stat_label="Points", period_label="Full game",
                    event="AAA v BBB", comparisons=[dict(kind=k, expires_at=wb._iso(T+lifetime)) for k in kinds])

    rows = [row(i, ("decimal", "decimal")) for i in range(1, 61)]
    rows.append(row(0, ("decimal", "ask")))
    old = deepcopy(rows)
    duplicate = row(1, ("ask",), 45)
    outlasts = row(2, ("ask",), 61)
    other = dict(duplicate, team="CCC")
    main, extra = research.examples(rows, [duplicate, outlasts, other])
    assert main == rows[:60] and extra == [outlasts, other, rows[-1]]
    assert rows == old
    assert research.examples(rows, [outlasts])[1] == [outlasts]
    assert research.examples(rows, [duplicate])[1] == [rows[-1]]


def test_one_publication_change_does_not_erase_an_independent_fresh_pair(monkeypatch, publish):
    monkeypatch.setenv("SCOUT_PRICE_ROWS_KEEP", "1")
    publish("nba")
    c = sq.CACHE["nba"]
    generation = object()
    current = [generation, c[2]]
    monkeypatch.setattr(sq.novig_quotes, "snapshot", lambda *a: current[0])
    monkeypatch.setattr(sq, "_inputs", lambda *a: current[1])
    nv = pair("novig", "ask", .56, .48)[1]
    sq._keep("nba", c[0], generation, c[2], T, T+45, c[5], hard=T+120, tail=sq._tail([nv, pair()[1]]))

    def labels(now=T):
        return [q["label"] for r in research.posted("nba", now, "underdog") for q in r["comparisons"]]

    assert labels() == ["BetRivers", "Novig"]
    current[0] = None
    assert labels() == ["BetRivers"]
    current[0] = object()
    assert labels() == ["BetRivers"]
    current[0] = generation
    current[1] = c[2][:2] + (object(),) + c[2][3:]
    assert labels() == ["Novig"]
    assert not labels(T+45)
    monkeypatch.setenv("SCOUT_PRICE_ROWS_KEEP", "0")
    assert not labels()
    monkeypatch.setenv("SCOUT_PRICE_ROWS_KEEP", "1")
    current[1] = c[2][:4] + (("sleeper", 2),)
    assert labels() == ["BetRivers", "Novig"]
    current[1] = c[2][:1] + ((("dabble", T, ()),),) + c[2][2:]
    assert labels() == ["BetRivers", "Novig"]
    current[1] = c[2][:3] + ("disabled",) + c[2][4:]
    assert not labels()


def test_replacement_during_matching_cannot_escape_a_just_withdrawn_quote(monkeypatch, publish):
    publish("nba")
    c = sq.CACHE["nba"]
    current = [c[2]]
    monkeypatch.setattr(sq, "_inputs", lambda *a: current[0])
    original = research._pair_sample

    def refresh(*args, **kwargs):
        result = original(*args, **kwargs)
        assert result.get("underdog")
        current[0] = c[2][:2] + (object(),) + c[2][3:]
        return result

    monkeypatch.setattr(research, "_pair_sample", refresh)
    assert not research.posted("nba", T, "underdog")
    assert not research._PAIR_CACHE
