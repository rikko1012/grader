"""sweep-1220 D7 follow-up (hub side): a listed row of a ruled-out player with NO primary-board quote reads "Ruled out" from
Sports' per-game av-1 list (board head "av_events"); a one-sided primary line of a ruled-out player reads "Ruled out" too.
Display only: no side, chance, letter, stake or slip changes. Every name is a TEST FIXTURE."""
import json
import time

import workspace_sports as ws

AV = {"b": "av_out", "t": "Ruled out (ESPN injury report)", "v": "av-1"}


def _first(built):
    return json.loads(next(iter(built["cards"].values()))[0])


def test_av_events_of_keeps_only_known_codes_and_tolerates_bad_input():
    head = {"av_events": {"nfl:espn:1": {"nfl:player:espn:9": AV, "nfl:player:espn:8": {"b": "cap"},
                                         "nfl:player:espn:7": "x", "nfl:player:espn:6": {"b": "av_nope"}},
                          "nfl:espn:2": [], 3: {}}}
    assert ws._av_events_of(head) == {"nfl:espn:1": {"nfl:player:espn:9": ("av_out", AV["t"])}}
    for bad in ({}, {"av_events": None}, {"av_events": []}, None):
        assert ws._av_events_of(bad) == {}


def test_listed_only_player_in_the_per_game_list_reads_ruled_out(monkeypatch):
    import workspace_listings as lists
    from tests.test_nfl_boxes_ui_1213 import source
    now = 1809000000
    monkeypatch.setattr(time, "time", lambda: now)
    plain = _first(lists.build("nfl", None, source(now), now))
    eid, pid = plain["event"]["id"], plain["player"]["id"]
    assert plain["scout"]["hold"]["short"] != "Ruled out"
    snap = {"index": {}, "av_events": ws._av_events_of({"av_events": {eid: {pid: AV}}})}
    rec = _first(lists.build("nfl", snap, source(now), now))
    assert rec["scout"]["hold"]["short"] == "Ruled out" and rec["scout"]["hold"]["reason"] == AV["t"]
    assert rec["scout"]["validation"]["label"] == "Ruled out" and rec["scout"]["validation"]["detail"] == AV["t"]
    assert not rec.get("point_estimate") and not rec.get("pair_form")
    assert all(rec["scout"][k] is None for k in ("side", "grade", "units", "p_side", "p_over"))
    assert rec["slip_ok"] is False
    # the same player in another game, or another player in this game, is untouched
    for other in ({"nfl:espn:other": {pid: AV}}, {eid: {"nfl:player:espn:999999": AV}}):
        snap2 = {"index": {}, "av_events": ws._av_events_of({"av_events": other})}
        assert _first(lists.build("nfl", snap2, source(now), now))["scout"]["hold"] == plain["scout"]["hold"]
    # an older Sports (no key) leaves the row as before
    assert _first(lists.build("nfl", {"index": {}}, source(now), now))["scout"]["hold"] == plain["scout"]["hold"]
    # rollback: SCOUT_LISTED_RULED_OUT=0 = the row's own wording
    monkeypatch.setenv("SCOUT_LISTED_RULED_OUT", "0")
    assert _first(lists.build("nfl", snap, source(now), now))["scout"]["hold"] == plain["scout"]["hold"]


def _one_sided(x):
    q = {"p": "underdog", "r": "offer:underdog:1", "l": 0.5, "o": [1, 0], "v": "one_sided", "f": None, "x": x}
    m = {"k": "nfl:e1|p1|rush_rec_td|full_game", "e": "nfl:e1", "pid": "nfl:player:espn:1", "n": "Sam Game",
         "st": "rush_rec_td", "mk": None}
    return ws.record_of("nfl", {"fc": {}}, m, q, {})


def test_one_sided_line_of_a_ruled_out_player_reads_ruled_out(monkeypatch):
    rec, x = _one_sided(dict(AV))
    h = rec["scout"]["hold"]
    assert h["label"] == "Over only" and h["short"] == "Ruled out" and h["reason"] == AV["t"]
    assert all(rec["scout"][k] is None for k in ("side", "grade", "units", "p_side"))
    assert x["av"] == "av_out"
    # no av-1 hold: the one-sided wording as before
    rec0, _ = _one_sided(None)
    assert rec0["scout"]["hold"]["short"] == "Over only" and "both sides" in rec0["scout"]["hold"]["reason"]
    # rollback
    monkeypatch.setenv("SCOUT_RULED_OUT_ONE_SIDED", "0")
    rec1, _ = _one_sided(dict(AV))
    assert rec1["scout"]["hold"] == rec0["scout"]["hold"]


def test_snapshot_store_reads_the_head_key():
    assert ws._empty()["av_events"] == {}


def test_malformed_per_game_list_never_breaks_the_listings_build(monkeypatch):
    # review 1220b: a snapshot whose av_events holds raw {"b", "t"} dicts (not _av_events_of pairs), a list, or junk must leave
    # every listed row as it was, never raise (an exception in build() costs the whole listings view: 503)
    import workspace_listings as lists
    from tests.test_nfl_boxes_ui_1213 import source
    now = 1809000000
    monkeypatch.setattr(time, "time", lambda: now)
    plain = _first(lists.build("nfl", None, source(now), now))
    eid, pid = plain["event"]["id"], plain["player"]["id"]
    for bad in ({eid: {pid: AV}}, {eid: [pid]}, {eid: {pid: ("av_out",)}}, {eid: {pid: None}}, [eid], "x"):
        rec = _first(lists.build("nfl", {"index": {}, "av_events": bad}, source(now), now))
        assert rec["scout"]["hold"] == plain["scout"]["hold"]
    # a list pair (a JSON round trip of the tuple) still reads as the fact
    rec = _first(lists.build("nfl", {"index": {}, "av_events": {eid: {pid: ["av_out", AV["t"]]}}}, source(now), now))
    assert rec["scout"]["hold"]["short"] == "Ruled out"
