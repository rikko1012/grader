"""to-1: the player card's match odds (team_odds.py): the right team gets the right price, and a price that is old, started, tied to no
board event or not placeable by name is left out."""
import json
import threading
from datetime import datetime, timedelta, timezone

import pytest

import team_odds

NOW = datetime(2026, 12, 16, 21, 0, tzinfo=timezone.utc)
iso = lambda s: (NOW + timedelta(seconds=s)).isoformat()                                          # noqa: E731
norm = lambda x: "".join(c for c in str(x or "").lower() if c.isalnum())                          # noqa: E731
EV = {"hltv:1": (["Marsborne", "Iowa Stormboar"], NOW + timedelta(hours=3))}


def match(a="Marsborne", b="Iowa Stormboar", **kw):
    m = {"match_id": "hltv:1", "start": iso(10800), "teams": {"a": a, "b": b}, "thunderpick": None, "platforms": {}, "baseline": {}}
    m.update(kw)
    return m


def tp(**kw):
    return dict({"eligible": True, "odds_a": 1.5, "odds_b": 2.6, "retrieved_at": iso(-300), "max_age_s": 4500}, **kw)


def run(m, age=20):
    doc = {"at": NOW.isoformat(), "matches": [m], "sources": {p: {"age_s": age} for p in ("polymarket", "kalshi")}}
    return team_odds.cs2(EV, doc, norm, NOW).get("hltv:1")


def test_thunderpick_first_and_each_price_belongs_to_its_team():
    e = run(match(thunderpick=tp(), platforms={"polymarket": {"usable": True, "prob_a": .7, "team_a_name": "Marsborne", "team_b_name": "Iowa Stormboar"}}))
    assert (e["source"], e["kind"], e["teams"], e["prices"]) == ("Thunderpick", "decimal", ["Marsborne", "Iowa Stormboar"], [1.5, 2.6])
    assert run(match("Iowa Stormboar", "Marsborne", thunderpick=tp()))["prices"] == [2.6, 1.5]


def test_exchange_orientation_and_kalshi_own_contracts():
    poly = {"usable": True, "prob_a": .7, "team_a_name": "Iowa Stormboar", "team_b_name": "Marsborne"}
    assert run(match(platforms={"polymarket": poly}))["prices"] == [.3, .7]                       # the block lists the teams the other way round
    kal = {"usable": True, "prob_a": .7, "prob_b_yes": .33, "team_a_name": "Marsborne", "team_b_name": "Iowa Stormboar"}
    both = {"polymarket": poly, "kalshi": kal}
    e = run(match(platforms=both, baseline={"platform": "kalshi"}))
    assert (e["source"], e["prices"], e["kind"]) == ("Kalshi", [.7, .33], "chance")
    assert run(match("Iowa Stormboar", "Marsborne", platforms={"kalshi": kal}))["prices"] == [.7, .33]


@pytest.mark.parametrize("m,age", [
    (match(thunderpick=tp(eligible=False)), 20), (match(thunderpick=tp(retrieved_at=iso(-4600))), 20),
    (match(thunderpick=tp(), started=True), 20), (match(thunderpick=tp(), start=iso(-5)), 20), (match(thunderpick=tp(), tie_possible=True), 20),
    (match(thunderpick=tp(), match_id="hltv:2"), 20), (match(thunderpick=tp(), match_id=None), 20),
    (match("Other", "Names", thunderpick=tp()), 20), (match(thunderpick=tp(odds_b=None)), 20),
    (match(platforms={"polymarket": {"usable": True, "prob_a": .7, "team_a_name": "Marsborne", "team_b_name": "Iowa Stormboar"}}), 181),
    (match(platforms={"polymarket": {"usable": False, "prob_a": .7, "team_a_name": "Marsborne", "team_b_name": "Iowa Stormboar"}}), 20),
    (match(platforms={"kalshi": {"usable": True, "prob_a": .7, "team_a_name": "Marsborne", "team_b_name": "Iowa Stormboar"}}), 20)])
def test_nothing_is_shown_without_a_current_linked_price(m, age):
    assert run(m, age) is None


def game(teams, prices, start=7200, seen=-60, gid="1", source="DraftKings", kind="american", more=()):
    return {"id": gid, "teams": teams, "start": iso(start), "seen_at": iso(seen),
            "quotes": [*more, {"source": source, "kind": kind, "prices": prices}]}


FIT = team_odds.fits("soccer", norm)


def test_nfl_by_exact_event_id_and_age_limit():
    ev = {"nfl:espn:9": (["SF", "LAC"], NOW + timedelta(hours=2))}
    g = game(["San Francisco 49ers", "Los Angeles Chargers"], [-660, 482], gid="espn:9")
    e = team_odds.games("nfl", ev, {"games": [g]}, FIT, NOW)["nfl:espn:9"]
    assert (e["teams"], e["prices"], e["source"]) == (["SF", "LAC"], [-660, 482], "DraftKings")
    old = dict(g, seen_at=iso(-76 * 60))
    assert not team_odds.games("nfl", ev, {"games": [old]}, FIT, NOW)
    assert team_odds.games("nfl", ev, {"games": [dict(old, start=iso(3 * 86400))]}, FIT, NOW)     # days away: read a few times a day
    assert not team_odds.games("nfl", ev, {"games": [dict(g, id="espn:8")]}, FIT, NOW)


def test_soccer_draw_reversed_names_and_two_listings():
    ev = {"s:1": (["Napoli", "Fiorentina"], NOW + timedelta(hours=2))}
    g = game(["Fiorentina", "Draw", "Napoli"], [180, 230, 150])
    e = team_odds.games("soccer", ev, {"games": [g]}, FIT, NOW)["s:1"]
    assert (e["prices"], e["draw"]) == ([150, 180], 230)
    assert not team_odds.games("soccer", ev, {"games": [g, dict(g, start=iso(7300))]}, FIT, NOW)   # which one is it: neither
    assert not team_odds.games("soccer", ev, {"games": [game(["Fiorentina W", "Draw", "Napoli"], [1, 2, 3])]}, FIT, NOW)
    assert not team_odds.games("soccer", ev, {"games": [dict(g, start=iso(30 * 3600))]}, FIT, NOW)


def test_club_form_words_only():
    c = lambda x: team_odds.club(x, norm)                                                         # noqa: E731
    assert c("Arsenal FC") == c("Arsenal") and c("SSC Napoli") == c("Napoli")
    assert c("Arsenal FC Women") != c("Arsenal FC") and c("Chelsea U21") != c("Chelsea") and c("FC") == "fc"


def soccer(board, listed, gap=0):
    ev = {"s": (board, NOW + timedelta(hours=2))}
    g = game([listed[0], "Draw", listed[1]], [100, 200, 300], start=7200 + gap)
    e = team_odds.games("soccer", ev, {"games": [g]}, FIT, NOW).get("s")
    return e and e["prices"]


def test_other_spelling_needs_one_exact_team_at_the_same_kickoff():
    assert soccer(["Bayern M\u00fcnchen", "Werder Bremen"], ["Bayern Munich", "Werder Bremen"]) == [100, 300]
    assert soccer(["Werder Bremen", "Bayern M\u00fcnchen"], ["Bayern Munich", "Werder Bremen"]) == [300, 100]
    assert soccer(["Bayern M\u00fcnchen", "Werder Bremen"], ["Bayern Munich", "Werder Bremen"], gap=3600) is None
    assert soccer(["Manchester City", "Real Betis"], ["Hull City", "Real Madrid"]) is None                       # common words prove nothing
    assert soccer(["Inter Milan", "US Lecce"], ["AC Milan", "Lazio"]) is None


def test_boards_that_print_codes_use_their_full_names():
    ev = {"cfb:1": (["USA", "FRES"], NOW + timedelta(hours=2)), "cfb:2": (["TXST", "WMU"], NOW + timedelta(hours=2))}
    row = lambda e, t, n, o, on: {"rec": {"event": {"id": e, "teams": [t, o], "start_utc": "x"}}, "row": {"offer": {"team": t, "team_name": n, "opponent": o, "opponent_name": on}}}   # noqa: E731
    snap = {"index": dict(enumerate([row("cfb:1", "USA", "Jaguars", "FRES", "Fresno State Bulldogs"), row("cfb:1", "FRES", "Bulldogs", "USA", "South Alabama Jaguars"),
                                     row("cfb:2", "TXST", "Texas State Bobcats", "WMU", "Western Michigan Broncos")]))}
    snap["index"]["app"] = {"rec": {"event": {"id": "cfb:pp", "teams": ["FRES", "USA"], "start_utc": "x"}}, "row": {"offer": {}}}
    assert team_odds.board_names(snap)["cfb:pp"]["USA"] == {"Jaguars", "South Alabama Jaguars"}           # an app's own copy of the match
    fit, more = team_odds.fits("cfb", norm), team_odds.board_names(snap)
    run = lambda *n: team_odds.games("cfb", ev, {"games": [game(list(n), [.39, .61], kind="midpoint", source="Polymarket")]}, fit, NOW, more)   # noqa: E731
    out = run("Fresno State", "South Alabama")
    assert list(out) == ["cfb:1"] and out["cfb:1"]["prices"] == [.61, .39] and out["cfb:1"]["kind"] == "chance"
    assert not run("Texas", "Western Illinois") and not run("Alabama", "Georgia")


def test_esports_names_and_academies():
    f = team_odds.fits("valorant", norm)
    assert f({"YFP"}, "YFP Gaming") == 2 and f({"Spirit"}, "Team Spirit") == 2 and f({"Falcons"}, "Falcons Academy") == 0


def test_the_public_list_is_read_once_per_two_minutes_and_kept_on_a_failure(monkeypatch):
    calls = []
    start = (NOW + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S+00")
    mk = lambda i, q, bid=.6, ask=.62, **kw: dict({"id": i, "question": q, "outcomes": json.dumps(q.split(" (")[0].split(" vs ")), "gameStartTime": start, "bestBid": bid,   # noqa: E731
        "bestAsk": ask, "active": True, "acceptingOrders": True, "closed": False, "sportsMarketType": "moneyline", "events": [{}]}, **kw)

    class Http:
        def get(self, *a, **k):
            calls.append(k["params"])
            if len(calls) > 1:
                raise OSError("down")
            body = [mk(1, "Aurora vs Falcons (BO3)"), mk(2, "Tundra vs Spirit (BO2)"), mk(3, "OG vs Liquid (BO3)", bid=.2, ask=.6), mk(4, "A vs B (BO3)", events=[{"live": True}])]
            return type("R", (), {"raise_for_status": lambda s: None, "json": lambda s: body})()
    monkeypatch.setattr(team_odds, "_HTTP", Http()), monkeypatch.setattr(team_odds, "_POLY", {})
    assert [g["teams"] for g in team_odds.poly_games("dota", NOW)["games"]] == [["Aurora", "Falcons"]]
    team_odds.poly_games("dota", NOW + timedelta(seconds=100))
    assert len(calls) == 1
    old = team_odds.poly_games("dota", NOW + timedelta(seconds=130))                               # a failed read: the last list, its own age
    assert len(calls) == 2 and old["observed_at"].startswith("2026-12-16T21:00:00")
    ev = {"d": (["Falcons", "Aurora"], NOW + timedelta(hours=2))}
    fit = team_odds.fits("dota", norm)
    assert team_odds.games("dota", ev, old, fit, NOW + timedelta(seconds=130))["d"]["prices"] == pytest.approx([.39, .61])
    assert not team_odds.games("dota", ev, old, fit, NOW + timedelta(seconds=601))


def test_combos_have_no_one_price():
    rec = lambda x: {"event": x}                                                                  # noqa: E731
    snap = {"index": {1: {"id": "nfl:combo:a", "teams": ["SF", "LAC"], "start_utc": iso(60)}, 2: {"id": "nfl:espn:1", "teams": ["SF", "LAC"], "start_utc": iso(60)},
                      3: {"id": "x", "teams": ["SF"]}}}
    assert list(team_odds.board_events(snap, rec)) == ["nfl:espn:1"]


def test_700_open_cards_build_once_and_a_failed_read_is_a_503(monkeypatch):
    import server
    with server._RG:
        for k in [k for k in server._RESULTS if "ws_team_odds" in str(k) or k in (("moneylines",), ("!fail", ("moneylines",)))]:
            server._RESULTS.pop(k)
    built = []
    soon = datetime.now(timezone.utc) + timedelta(hours=1)
    monkeypatch.setattr(server, "moneylines_payload", lambda: built.append(1) or {
        "at": datetime.now(timezone.utc).isoformat(), "sources": {}, "matches": [match(start=soon.isoformat(), thunderpick=tp(retrieved_at=datetime.now(timezone.utc).isoformat()))]})
    snap = {"gen": 1, "at": 1, "index": {1: {"id": "hltv:1", "teams": ["Marsborne", "Iowa Stormboar"], "start_utc": soon.isoformat()}}}
    out, gate = [], threading.Barrier(100)

    def open_card():
        gate.wait()
        for _ in range(7):
            out.append(team_odds.shared(server, "cs2", lambda: snap, lambda x: {"event": x}))
    ts = [threading.Thread(target=open_card) for _ in range(100)]
    [t.start() for t in ts], [t.join() for t in ts]
    assert len(out) == 700 and {s for s, _ in out} == {200} and len(built) == 1
    assert json.loads(out[0][1])["events"]["hltv:1"]["prices"] == [1.5, 2.6]
    assert team_odds.shared(server, "nba", lambda: 1 / 0, None)[0] == 503


def test_lol_names_follow_the_shared_alias_file_without_importing_lol():
    same = [("Cloud9 Kia", "C9"), ("BNK FearX", "FOX"), ("Team Liquid", "Liquid"), ("FURIA Esports", "FURIA"), ("Team WE", "WE")]
    other = [("Karmine Corp Blue", "Karmine Corp"), ("The Secret Club", "Team Secret"), ("T1", "T2"), ("", "T1"), (None, None)]
    assert all(team_odds.lol_same(a, b) and team_odds.lol_same(b, a) for a, b in same)
    assert not any(team_odds.lol_same(a, b) for a, b in other)


def test_the_listing_reader_keeps_only_open_tight_two_team_markets():
    at = NOW.timestamp()
    m = {"id": "1", "outcomes": '["A", "B"]', "gameStartTime": (NOW + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S+00"),
         "bestBid": .60, "bestAsk": .64, "active": True, "acceptingOrders": True, "closed": False, "sportsMarketType": "moneyline"}
    got = team_odds.winners([{"markets": [m, m]}], at)["games"]
    assert len(got) == 1 and got[0]["teams"] == ["A", "B"] and abs(got[0]["quotes"][0]["prices"][0] - .62) < 1e-9
    bad = [{"closed": True}, {"closed": None}, {"active": False}, {"acceptingOrders": False}, {"bestAsk": .75}, {"bestBid": 0},
           {"outcomes": '["A", "A"]'}, {"outcomes": "broken"}, {"sportsMarketType": "totals"}, {"gameStartTime": "2020-01-01 00:00:00+00"}]
    assert not [x for x in bad if team_odds.winners([{"markets": [dict(m, **x)]}], at)["games"]]
    assert not team_odds.winners([{"live": True, "markets": [m]}], at)["games"]
