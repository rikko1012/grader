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


same = lambda a, b: norm(a) == norm(b)                                                            # noqa: E731


def test_nfl_by_exact_event_id_and_age_limit():
    ev = {"nfl:espn:9": (["SF", "LAC"], NOW + timedelta(hours=2))}
    g = game(["San Francisco 49ers", "Los Angeles Chargers"], [-660, 482], gid="espn:9")
    e = team_odds.games("nfl", ev, {"games": [g]}, same, NOW)["nfl:espn:9"]
    assert (e["teams"], e["prices"], e["source"]) == (["SF", "LAC"], [-660, 482], "DraftKings")
    old = dict(g, seen_at=iso(-76 * 60))
    assert not team_odds.games("nfl", ev, {"games": [old]}, same, NOW)
    assert team_odds.games("nfl", ev, {"games": [dict(old, start=iso(3 * 86400))]}, same, NOW)     # days away: read a few times a day
    assert not team_odds.games("nfl", ev, {"games": [dict(g, id="espn:8")]}, same, NOW)


def test_soccer_draw_reversed_names_and_two_listings():
    ev = {"s:1": (["Napoli", "Fiorentina"], NOW + timedelta(hours=2))}
    g = game(["Fiorentina", "Draw", "Napoli"], [180, 230, 150])
    e = team_odds.games("soccer", ev, {"games": [g]}, same, NOW)["s:1"]
    assert (e["prices"], e["draw"]) == ([150, 180], 230)
    assert not team_odds.games("soccer", ev, {"games": [g, dict(g, start=iso(7300))]}, same, NOW)   # which one is it: neither
    assert not team_odds.games("soccer", ev, {"games": [game(["Fiorentina W", "Draw", "Napoli"], [1, 2, 3])]}, same, NOW)
    assert not team_odds.games("soccer", ev, {"games": [dict(g, start=iso(30 * 3600))]}, same, NOW)


def test_club_form_words_only():
    c = lambda x: team_odds.club(x, norm)                                                         # noqa: E731
    assert c("Arsenal FC") == c("Arsenal") and c("SSC Napoli") == c("Napoli")
    assert c("Arsenal FC Women") != c("Arsenal FC") and c("Chelsea U21") != c("Chelsea") and c("FC") == "fc"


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
