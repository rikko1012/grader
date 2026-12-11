"""sched-launch-1210 hub side (workspace_sports._feeds; SPORTS_SCHED_LAUNCH_1210 on this service, default on, "0" = as before).

Live 2026-12-10/11: the NBA / NFL pick'em collectors went 45-70 min without a read while a freshly rebuilt board said
'ok' (feeds were stamped from the snapshot, never the source), so 70-min-old PrizePicks / Underdog lines kept letters,
stakes and Auto-build; and an NBA board whose ~7-minute build STARTED 30 min ago blanked as 'Source stale' although it
had finished only 23 min ago. Now: a pick'em feed is stale when its newest line on the board was read (offer seen_at)
more than STALE_S ago, and the board's own age counts from its build's finish (built_at)."""
import copy
import json
from datetime import datetime, timedelta, timezone

import pytest

import workspace_sports as ws
from tests.workspace_other_fixture import big_nba_board


def iso(minutes_ago):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def on(monkeypatch):
    monkeypatch.delenv("SPORTS_SCHED_LAUNCH_1210", raising=False)
    monkeypatch.setenv("SCOUT_FEED_SOURCE_AGE_1210", "1")             # rel-1210e: default off; these tests pin the rule itself


def test_the_board_age_counts_from_the_build_finish(on):
    f = ws._feeds(iso(33), ["prizepicks"], built_at=iso(26))
    assert f["prizepicks"]["state"] == "ok"
    assert ws._feeds(iso(40), ["prizepicks"], built_at=iso(31))["prizepicks"]["state"] == "stale"
    assert ws._feeds(iso(33), ["prizepicks"])["prizepicks"]["state"] == "stale"        # no built_at: as_of as before


def test_an_old_source_read_is_stale_on_a_fresh_board(on):
    as_of, pp = iso(2), iso(47)
    f = ws._feeds(as_of, ["prizepicks", "underdog"], built_at=iso(1), src={"prizepicks": pp, "underdog": iso(4)})
    assert f["prizepicks"] == {"state": "stale", "at": pp, "error": None}                 # 'checked 47 min ago'
    assert f["underdog"]["state"] == "ok" and f["underdog"]["at"] == as_of
    assert ws._feeds(iso(2), ["prizepicks"], built_at=iso(1), src={})["prizepicks"]["state"] == "ok"   # unknown: board rule


@pytest.mark.parametrize("flag", ["0", "off"])
def test_flag_off_is_the_old_rule(monkeypatch, flag):
    monkeypatch.setenv("SPORTS_SCHED_LAUNCH_1210", flag)
    assert ws._feeds(iso(33), ["prizepicks"], built_at=iso(26))["prizepicks"]["state"] == "stale"
    as_of = iso(2)
    f = ws._feeds(as_of, ["prizepicks"], built_at=iso(1), src={"prizepicks": iso(70)})
    assert f["prizepicks"] == {"state": "ok", "at": as_of, "error": None}


def test_source_reads_take_each_pickem_platforms_newest_line():
    t3, t40 = iso(3), iso(40)
    cands = [({}, {}, {"p": "prizepicks", "t": iso(50)}), ({}, {}, {"p": "prizepicks", "t": t3}),
             ({}, {}, {"p": "underdog", "t": t40}), ({}, {}, {"p": "fanduel", "t": iso(1)}),
             ({}, {}, {"p": "underdog", "t": None})]
    assert ws._source_reads(cands) == {"prizepicks": t3, "underdog": t40}


class Feed:
    def __init__(self):
        self.primary, self.view = big_nba_board(10)
        self.more = {"version": "ui-snap-1", "part": "secondary", "markets": [], "fc": {}}

    def __call__(self, srv, path, query=None, etag=None, timeout=None):
        doc = getattr(self, (query or {}).get("part") or "primary")
        return copy.deepcopy(doc), '"%d"' % (hash(json.dumps(doc, sort_keys=True)) & 0xffffff)


def _age_lines(doc, platform, minutes):
    for m in doc["markets"]:
        for q in m.get("q") or []:
            if q["p"] == platform:
                q["t"] = iso(minutes)


@pytest.fixture
def feed(monkeypatch, on):
    ws.reset()
    f = Feed()
    monkeypatch.setattr(ws, "call", f)
    yield f
    ws.reset()


def test_a_rebuilt_board_with_old_pickem_reads_is_stale_for_that_platform(feed):
    _age_lines(feed.primary, "prizepicks", 47)
    st, body = ws._build(None, "nba")
    feeds = json.loads(body)["feeds"]
    assert feeds["prizepicks"]["state"] == "stale" and feeds["underdog"]["state"] == "ok"
    assert ws._SNAP["nba"]["feeds"]["prizepicks"]["state"] == "stale"     # the slip / leg checks read this copy


def test_an_unchanged_board_turns_stale_once_its_source_ages(feed, monkeypatch):
    st, body = ws._build(None, "nba")
    assert json.loads(body)["feeds"]["prizepicks"]["state"] == "ok"
    ws._SNAP["nba"]["src"] = dict(ws._SNAP["nba"]["src"], prizepicks=iso(31))      # 30 min pass, no new read
    _age_lines(feed.primary, "prizepicks", 31)
    st, body = ws._build(None, "nba")                                    # the aging check forces a full re-read
    assert json.loads(body)["feeds"]["prizepicks"]["state"] == "stale"


def test_the_source_rule_has_its_own_switch(monkeypatch):
    monkeypatch.delenv("SPORTS_SCHED_LAUNCH_1210", raising=False)
    monkeypatch.setenv("SCOUT_FEED_SOURCE_AGE_1210", "0")
    as_of = iso(33)
    assert ws._feeds(as_of, ["prizepicks"], built_at=iso(26), src={"prizepicks": iso(70)})["prizepicks"] == \
        {"state": "ok", "at": as_of, "error": None}                    # built_at measure kept, source rule off


def test_the_source_rule_is_off_by_default(monkeypatch):
    monkeypatch.delenv("SPORTS_SCHED_LAUNCH_1210", raising=False)
    monkeypatch.delenv("SCOUT_FEED_SOURCE_AGE_1210", raising=False)
    as_of = iso(2)
    assert ws._feeds(as_of, ["prizepicks"], built_at=iso(1), src={"prizepicks": iso(47)})["prizepicks"]["state"] == "ok"
