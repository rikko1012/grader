"""tp-props-1: Thunderpick player kill markets -> priced Map 1 rows on the CS2 board's Thunderpick tab (no request, display only)."""
import threading

import book_providers as bp
import tp_props
import workspace_books as wb

NOW = 1_800_000_000.0


def _mk(name, line, o, u, main=None):
    return {"name": name, "base_line": line, "is_main_line": main,
            "selections": {"Over": (o, o), "Under": (u, u)}, "invalid_selections": 0}


EVENT = {"source_event_id": "thunderpick:fx:1", "team1": "Vitality", "team2": "Spirit", "problem": None, "url": None,
         "markets": [
             _mk("ZywOo Kills Over/Under (Incl. Overtime) - Map 1", "18.5", 1.85, 1.95),
             _mk("ZywOo Kills Over/Under (Incl. Overtime) - Map 1", "20.5", 2.6, 1.45),
             _mk("ZywOo Kills Over/Under (Incl. Overtime) - Map 2", "18.5", 1.9, 1.9),
             _mk("donk Kills (Incl. Overtime) - Map 1\t", "21.5", 1.0, 1.0),           # suspended rung
             _mk("apEX Kills - Map 1", "14.5", 1.9, 1.9),                              # overtime not stated
             _mk("Vitality Total Kills (Incl. Overtime) - Map 1", "80.5", 1.9, 1.9),   # team total
             _mk("ZywOo Total AWP kills 7.5 - map 1", None, 1.9, 1.9),
             _mk("ZywOo Deaths Over/Under (Incl. Overtime) - Map 1", "15.5", 1.9, 1.9),
             _mk("Total Rounds - Map 1", "21.5", 1.9, 1.9),
         ]}


class FakePoller:
    def __init__(self, events, matched, eligible=True):
        self.lock = threading.Lock()
        self.data = {"csgo": {"events": events, "at": NOW - 60, "sha": "abc"}}
        self.matched = matched
        self._eligible = eligible

    def clock(self):
        return NOW

    def carrying_endpoint(self):
        return "csgo"

    def endpoint_eligible(self, name, now=None):
        return self._eligible


def _poller(**kw):
    rec = {"event": dict(EVENT), "hltv_start": "2027-01-15T18:00:00+00:00"}
    return FakePoller([EVENT], {"hltv:1": rec}, **kw)


def setup_function():
    tp_props.reset()


def test_labels_read_only_player_kills_with_overtime_stated():
    assert tp_props.classify("ZywOo Kills Over/Under (Incl. Overtime) - Map 1") == ("ZywOo", 1)
    assert tp_props.classify("m0NESY Kills (Incl. Overtime) - Map 3 ") == ("m0NESY", 3)
    assert tp_props.classify("apEX Kills - Map 1") == (None, "overtime not stated")
    assert tp_props.classify("Aurora Gaming Total Kills (Incl. Overtime) - Map 1")[0] is None
    assert tp_props.classify("ZywOo Total AWP kills 7.5 - map 1")[0] is None
    assert tp_props.classify("9z Team total kills 0.5 in round 10 - map 1")[0] is None
    assert tp_props.classify("Duel of player kills handicap -1.5 - map 1")[0] is None
    assert tp_props.classify("Total Rounds - Map 1") == (None, "not a kills market")


def test_parse_skips_suspended_and_counts_reasons():
    cands, skip = tp_props.parse_event(EVENT)
    assert {(c["who"], c["map"], c["line"]) for c in cands} == {("ZywOo", 1, 18.5), ("ZywOo", 1, 20.5), ("ZywOo", 2, 18.5)}
    assert skip["suspended or invalid price"] == 1 and skip["overtime not stated"] == 1
    c = next(c for c in cands if c["line"] == 18.5 and c["map"] == 1)
    io, iu = 1 / 1.85, 1 / 1.95
    assert abs(c["p_over"] - io / (io + iu)) < 1e-6 and abs(c["margin"] - (io + iu - 1)) < 1e-6


def test_ladder_takes_main_line_else_nearest_even():
    cands, _ = tp_props.parse_event(EVENT)
    chosen, alts = tp_props.pick_rungs(cands)
    assert chosen[("zywoo", 1)]["line"] == 18.5 and chosen[("zywoo", 1)]["rungs"] == 2 and alts == 1
    marked = [dict(c, main=(c["line"] == 20.5)) for c in cands]
    assert tp_props.pick_rungs(marked)[0][("zywoo", 1)]["line"] == 20.5


def test_snapshot_only_map1_becomes_an_offer_and_never_combines_maps():
    offers, cov = tp_props.snapshot(_poller())
    assert [(o["player"], o["period"], o["line"], o["match_id"]) for o in offers] == [("ZywOo", "map1", 18.5, "hltv:1")]
    assert cov["skipped"]["no board scope for map 2"] == 1
    assert offers[0]["over"] == {"offered": True, "payout": 1.85, "price": 1.85}


def test_unlinked_or_stale_feed_gives_no_rows():
    assert tp_props.snapshot(_poller(eligible=False))[0] == []
    tp_props.reset()
    p = FakePoller([EVENT], {})
    offers, cov = tp_props.snapshot(p)
    assert offers == [] and cov["unlinked_events_with_player_markets"] == 1


def test_started_match_rows_drop():
    p = _poller()
    p.matched["hltv:1"]["hltv_start"] = "2020-01-01T00:00:00+00:00"
    assert tp_props.snapshot(p)[0] == []


def _board_rec(eid, name, period="map1", line=18.5):
    return {"sport": "cs2", "event": {"id": eid, "teams": ["Vitality", "Spirit"], "start_utc": "2027-01-15T18:00:00+00:00"},
            "player": {"key": name.lower(), "name": name, "team": "Vitality", "opponent": "Spirit"},
            "market": {"stat": "kills", "period": period, "line_type": "standard"},
            "offer": {"platform": "prizepicks", "platform_label": "PrizePicks", "offer_id": "pp1", "line": line},
            "scout": {"side": "over", "p_side": 0.6, "projection": 19.4, "grade": "B", "units": 1.0, "read_rev": "r",
                      "model_version": "m"}, "history": {}}


def test_match_needs_the_same_canonical_match():
    subj = wb.subjects([_board_rec("hltv:1", "ZywOo")])
    o = {"player_norm": "zywoo", "stat": "kills", "period": "map1", "match_id": "hltv:1"}
    assert tp_props.match_board(subj, o)[1] is None
    assert tp_props.match_board(subj, dict(o, match_id="hltv:2"))[1] == "board line is another match"
    assert tp_props.match_board(wb.subjects([_board_rec("hltv:1", "ZywOo", "maps12")]), o)[1] == "player has no Map 1 board line"


def test_build_rows_are_priced_display_rows_off_every_slip(monkeypatch):
    monkeypatch.setenv("SCOUT_BOOK_THUNDERPICK", "1")
    p = _poller()
    monkeypatch.setattr("thunderpick.POLLER", p)
    recs = [_board_rec("hltv:1", "ZywOo"), _board_rec("hltv:1", "ZywOo", "maps12", 37.5)]
    monkeypatch.setattr(wb, "records", lambda srv, sport: (recs, {"body": b"{}"}))
    monkeypatch.setattr(wb, "reader", lambda srv, sport, s: (lambda base, line: (None, None)))
    st, doc = wb.build(object(), "cs2", "thunderpick", now=NOW)
    assert st == 200 and doc["feed"]["state"] == "ok"
    assert len(doc["records"]) == 1
    r = doc["records"][0]
    assert r["offer"]["platform"] == "thunderpick" and r["offer"]["slip"] is False and r["offer"]["line"] == 18.5
    assert r["offer"]["over"]["price"] == 1.85 and r["scout"]["units"] is None
    assert r["market"]["period"] == "map1" and r["extra"]["tp_version"] == tp_props.VERSION
    assert doc["coverage"]["matched"] == 1 and doc["coverage"]["reasons"]["no board scope for map 2"] == 1


def test_build_cap3_holds_a_side_priced_past_65(monkeypatch):
    monkeypatch.setenv("SCOUT_BOOK_THUNDERPICK", "1")
    ev = dict(EVENT, markets=[_mk("ZywOo Kills Over/Under (Incl. Overtime) - Map 1", "18.5", 1.25, 3.9)])
    p = FakePoller([ev], {"hltv:1": {"event": ev, "hltv_start": "2027-01-15T18:00:00+00:00"}})
    monkeypatch.setattr("thunderpick.POLLER", p)
    recs = [_board_rec("hltv:1", "ZywOo")]                              # same line as the board: copies its "over" read
    monkeypatch.setattr(wb, "records", lambda srv, sport: (recs, {"body": b"{}"}))
    monkeypatch.setattr(wb, "reader", lambda srv, sport, s: (lambda base, line: (None, None)))
    st, doc = wb.build(object(), "cs2", "thunderpick", now=NOW)
    s = doc["records"][0]["scout"]
    assert s["side"] is None and s["grade"] is None and s["hold"]["reason"] == wb.CAP_TEXT


def test_provider_is_flagged_board_only_cs2_and_in_default_on():
    import server
    p = bp.providers()["thunderpick"]
    assert p["flag"] == "SCOUT_BOOK_THUNDERPICK" and p["sports"] == ["cs2"] and p["board_only"] is True
    assert p["kind"] == "sportsbook" and "SCOUT_BOOK_THUNDERPICK" in server.DEFAULT_ON


def test_flag_zero_turns_it_off(monkeypatch):
    monkeypatch.setenv("SCOUT_BOOK_THUNDERPICK", "0")
    assert not bp.enabled("thunderpick")
    row = next(r for r in bp.health(NOW) if r["id"] == "thunderpick")
    assert row["state"] == "off"


def test_admin_view_never_requests(monkeypatch):
    p = _poller()
    p.fetch_fns = None                                                   # any request attempt would raise
    v = tp_props.admin(p)
    assert v["offers"] == 1 and v["coverage"]["player_markets"] == 3


def test_skip_reasons_carry_label_samples():
    samples = {}
    e = {"markets": [_mk("s1mple Kills - Map 1", 18.5, 1.9, 1.9),
                     {"name": "s1mple Kills Over/Under (Incl. Overtime) - Map 1", "base_line": 18.5, "is_main_line": True,
                      "selections": {"Yes": (1.9, 1.9), "No": (1.9, 1.9)}}]}
    tp_props.parse_event(e, samples)
    assert samples["overtime not stated"] == ["s1mple Kills - Map 1"]
    assert "selections: Yes, No" in samples["selections are not exactly Over / Under"][0]
