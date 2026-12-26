"""Private CS2 watch. All provider and board activity in this module is in memory."""
from copy import deepcopy
from datetime import datetime, timezone
import json
import sys
from types import SimpleNamespace

import pytest

import cs2_line_watch as watch
import grade_every
import prizepicks
import server
import site_watch
import underdog
import workspace_api
from tests.test_cs2_balanced_1226 import feed
from tests.test_site_watch_1223 import facts
from tests.workspace_fixture import row


NOW = 1_790_000_000
UD, PP = watch.UD, watch.PP


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def raw_ud():
    raw = feed(oid="private-hs-id")
    raw["games"][0]["scheduled_at"] = iso(NOW + 7200)
    raw["over_under_lines"] += feed("kills", "kill-id", 29.5, "1", "1")["over_under_lines"]
    return raw


def raw_pp():
    return dict(data=[dict(id=i, type="projection", attributes=dict(status="pre_game", stat_type=label, line_score=value,
                     odds_type="standard", allowed_wager_types="over", start_time=iso(NOW + 7200)),
                     relationships=dict(league=dict(data=dict(id="265")), new_player=dict(data=dict(id="1234", type="new_player"))))
                      for i, label, value in [("111", "Maps 1-2 Headshots", 14.5), ("222", "Map 1 Kills", 17.5)]],
                included=[dict(type="new_player", id="1234", attributes=dict(name="Private player", team="Team A"))])


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(watch, "_CURRENT", {})
    monkeypatch.setattr(workspace_api, "_SNAP", {})
    monkeypatch.setattr(grade_every, "_OUT", {})
    monkeypatch.setenv("SCOUT_CS2_UD_BALANCED", "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_SITE_WATCH", "1")
    for module in (prizepicks, underdog):
        monkeypatch.setattr(module, "board", lambda *args, **kwargs: pytest.fail("no provider reads"))
    monkeypatch.setattr(server, "graded_board", lambda *args, **kwargs: pytest.fail("no rebuild"))
    monkeypatch.setattr(workspace_api, "snapshot", lambda *args, **kwargs: pytest.fail("no workspace read"))


def publish(book=UD, data=None, *, at=NOW - 20, missing_ids=False, no_parse=False, scrub=False, fallback=False):
    if book == UD:
        body = data or raw_ud()
        source, rows = underdog.ids_of(body), underdog.parse(body)
        if missing_ids:
            source.pop("private-hs-id", None)
        ud = SimpleNamespace(_BOARD=dict(at=at, rows=rows), _IDS=source)
        pp = None
    else:
        body = data or raw_pp()
        source = prizepicks.parse_direct(body, datetime.fromtimestamp(at, timezone.utc))
        rows = prizepicks.rows_from(source)
        if missing_ids:
            del source[0]
        pp = SimpleNamespace(_S=dict(at=at, rows=rows, status=dict(last_ok=at, ok=True)))
        ud = None
    if no_parse:
        rows[:] = [r for r in rows if r["prop"] != "hs"]
    if scrub:
        for r in rows:
            if r["prop"] == "hs":
                r["alt"] = True
    before = deepcopy((body, rows, source))
    watch.observe(book, None if fallback else body, rows, source)
    assert (body, rows, source) == before
    srv = SimpleNamespace(underdog=ud, prizepicks=pp, BOARD={}, board_gradable=server.board_gradable, side_opened=server.side_opened)
    graded = []
    for r in rows:
        if r["alt"]:
            continue
        x = row(r["id"], book, r["player"], "Team A", "Team B", r["line"], "More", .63, 900, r["start"],
                prop=r["prop"], scope=r["scope"], graded_at=iso(at + 1))
        x.update(r)
        srv.BOARD[r["id"]] = dict(side="More", graded_line=r["line"], graded_at=iso(at + 1), match_start=r["start"])
        graded.append(x)
    snap = workspace_api._SNAP
    snap.update(last={book: dict(rows=graded, updated=at)}, feeds={book: dict(state="ok", at=iso(at))}, at=at + 2,
                index={(book, r["id"]): r for r in graded}, body=b'snapshot')
    answer = json.dumps({"records": [workspace_api.record_of(x) for x in graded]}).encode()
    grade_every._OUT["cs2", None] = dict(src=snap["body"], body=answer)
    return srv


def counts(srv, book=UD, now=NOW):
    return watch.coverage(srv, now)[book][1]


@pytest.mark.parametrize("book,fallback", [(UD, False), (PP, False), (PP, True)])
def test_clean_read_at_each_stage_and_no_public_fields(book, fallback):
    srv = publish(book, fallback=fallback)
    stats = counts(srv, book)
    assert watch.summary(stats)[0] == 0
    assert all(c[stage] == 1 for c in stats.values() for stage in ("source", "ids", "parsed", "standard", "gradable", "graded", "board", "member"))
    report = str(watch.report(srv, NOW)).lower()
    assert all(x not in report for x in ("private", "team a", "kill-id", "14.5", "17.5", ".91"))


@pytest.mark.parametrize("book", [UD, PP])
@pytest.mark.parametrize("failure,key", [("missing_ids", "lost_id"), ("no_parse", "lost_parser"), ("scrub", "lost_standard")])
def test_loss_of_an_entire_stat_is_visible_even_with_a_healthy_feed(book, failure, key):
    got = counts(publish(book, **{failure: True}), book)
    assert got["hs"][key] == got["kills"]["member"] == 1
    assert watch.summary(got)[0] == 1


@pytest.mark.parametrize("stage", ["gate", "board", "index", "member", "member_type", "member_scope"])
def test_downstream_drop_does_not_hide_behind_an_earlier_good_count(stage):
    srv = publish()
    snap = workspace_api._SNAP
    if stage == "gate":
        srv.board_gradable = lambda *_: lambda r, t: r["prop"] != "hs"
    elif stage == "board":
        snap["last"][UD]["rows"].pop(0)
    elif stage == "index":
        snap["index"].pop((UD, "private-hs-id"))
    else:
        hit = grade_every._OUT["cs2", None]
        data = json.loads(hit["body"])
        if stage == "member_type":
            data["records"][0]["market"]["line_type"] = "alternate"
        elif stage == "member_scope":
            data["records"][0]["market"]["period"] = "map1"
        else:
            data["records"].pop(0)
        hit["body"] = json.dumps(data).encode()
    stats = counts(srv)
    assert stats["hs"]["lost_" + stage.split("_")[0]] == 1 and stats["kills"]["member"] == 1
    assert watch.summary(stats)[0] == 1


@pytest.mark.parametrize("issue", ["live", "unoffered", "alt", "not_cs", "scope", "different_stat", "stale_match",
                                    "bad_price", "duplicate_id", "expired", "promo", "wrong_appearance"])
def test_underdog_no_false_drop_for_an_ineligible_headshot(issue):
    raw = raw_ud()
    item = raw["over_under_lines"][0]
    stat = item["over_under"]["appearance_stat"]
    if issue == "live":
        item["live_event"] = True
    elif issue == "unoffered":
        for option in item["options"]:
            option["status"] = "inactive"
    elif issue == "alt":
        item["line_type"] = "alternate"
    elif issue == "not_cs":
        item["sport_id"] = "VAL"
    elif issue == "scope":
        stat["display_stat"] = "Headshots on Map 1"
    elif issue == "different_stat":
        stat.update(display_stat="Opening Kills on Maps 1+2", stat="opening_kills_on_maps_1_2")
    elif issue == "stale_match":
        stat["match_id"] = 22
    elif issue == "bad_price":
        item["options"][0]["payout_multiplier"] = "0"
    elif issue == "duplicate_id":
        raw["over_under_lines"].append(deepcopy(item))
    elif issue == "expired":
        item["expires_at"] = iso(NOW - 90)
    elif issue == "promo":
        item["non_discounted_stat_value"] = 16.5
    else:
        stat["appearance_id"] = "missing"
    got = counts(publish(data=raw))
    assert got["hs"]["source"] == 0 and got["kills"]["member"] == 1
    assert watch.summary(got)[0] == 0


@pytest.mark.parametrize("attrs", [dict(odds_type="demon"), dict(is_live=True), dict(allowed_wager_types=["over", "bogus"]),
                                   dict(stat_type="MAPS 1-2 AWP Kills"), dict(stat_type="MAP 2 Headshots"), dict(status="suspended")])
def test_no_pp_wrong_stat_adjusted_or_inactive_alert(attrs):
    data = raw_pp()
    data["data"][0]["attributes"].update(attrs)
    got = counts(publish(PP, data), PP)
    assert got["hs"]["source"] == 0 and got["kills"]["member"] == 1 and not watch.summary(got)[0]


def test_only_a_second_balanced_line_of_the_exact_same_market_can_replace_the_other():
    raw = raw_ud()
    raw["over_under_lines"] += feed(oid="other", line=15.5, hi=".96", lo="1.02")["over_under_lines"]
    assert counts(publish(data=raw))["hs"]["member"] == 1
    stat = raw["over_under_lines"][-1]["over_under"]["appearance_stat"]
    stat.update(stat="headshots_on_map_1", display_stat="Headshots on Map 1")
    assert counts(publish(data=raw))["hs"]["member"] == 2
    stat.update(stat="headshots_on_maps_1_2", display_stat="Headshots on Maps 1+2", appearance_id="away", match_id=9)
    raw["games"].append(dict(raw["games"][0], id=9))
    raw["appearances"].append(dict(raw["appearances"][0], id="away", match_id=9))
    assert counts(publish(data=raw))["hs"]["member"] == 2


@pytest.mark.parametrize("age", ["old_rows", "stale", "error", "clock_ahead"])
def test_feed_swaps_old_or_failed_reads_and_clock_errors_are_not_checked(age):
    srv = publish(scrub=True)
    feed = srv.underdog._BOARD
    if age == "old_rows":
        feed["rows"] = list(feed["rows"])
    elif age == "stale":
        feed["at"] = NOW - 601
    elif age == "error":
        feed["error"] = "provider unavailable"
    else:
        feed["at"] = NOW + 10
    assert watch.report(srv, NOW) == {}


@pytest.mark.parametrize("delayed", ["no_grade", "moved", "held", "new_under", "grade_later", "old_board", "old_workspace", "old_member", "no_member"])
def test_never_expect_a_member_row_from_an_unfinished_or_stale_build(delayed):
    srv = publish()
    snap = workspace_api._SNAP
    grade = srv.BOARD["private-hs-id"]
    grade_every._OUT["cs2", None]["body"] = b'{"records":[]}'
    if delayed == "no_grade":
        grade.clear()
    elif delayed == "moved":
        grade["graded_line"] = 15.5
    elif delayed == "held":
        grade.update(side=None, state="NOT FOUND")
    elif delayed == "new_under":
        grade["graded_sides"] = {"under": False}
    elif delayed == "grade_later":
        grade["graded_at"] = iso(NOW - 1)
    elif delayed == "old_board":
        snap["last"][UD].update(updated=NOW - 61, rows=[])
    elif delayed == "old_workspace":
        snap["feeds"][UD]["at"] = iso(NOW - 62)
    elif delayed == "old_member":
        grade_every._OUT["cs2", None]["src"] = b'another'
    else:
        grade_every._OUT.clear()
    stat = counts(srv)["hs"]
    assert stat["pending"] + stat["waiting"] == 1 and not any(k.startswith("lost") for k in stat)


def test_started_locked_and_empty_are_quiet():
    srv = publish(scrub=True)
    assert watch.summary(counts(srv, now=NOW + 1))[0] == 1
    srv.BOARD["private-hs-id"] = dict(match_start=iso(NOW - 30))
    assert not watch.summary(counts(srv))[0]
    raw = raw_ud()
    raw["games"][0]["scheduled_at"] = iso(NOW)
    assert not watch.summary(counts(publish(data=raw, scrub=True)))[0]
    for book, data in ((UD, {"games": []}), (PP, {"data": []})):
        stats = counts(publish(book, data), book)
        assert not any(stats.values()) and not watch.summary(stats)[0]


def test_existing_watch_waits_for_a_second_distinct_read_and_restores_in_private(monkeypatch):
    site_watch.reset()
    st = site_watch.fresh_state()
    monkeypatch.setitem(site_watch._MEM, "state", st)
    monkeypatch.setitem(site_watch._MEM, "public", None)
    rid = "cs2_underdog"

    def check(srv, t):
        data = facts(t)
        data["cs2_lines"] = watch.report(srv, t)
        read = site_watch.judge(data, st, t)[rid]
        events = site_watch.update(st, {rid: read}, t)
        return read, events

    srv = publish(scrub=True)
    read, events = check(srv, NOW)
    assert not events and read.level == "wrong" and "1 missing at standard" in read.note
    assert check(srv, NOW + 300)[0].level == "unknown"
    assert check(publish(scrub=True, at=NOW + 570), NOW + 600)[1] == [("wrong", rid)]
    site_watch._publish()
    public = site_watch.public(now=NOW + 600)
    assert public["wrong"][0]["text"] == site_watch.BY_ID[rid].wrong
    assert all(x not in json.dumps(public) for x in ("private", "grade", "Headshots", "14.5", "Team A"))
    assert check(publish(at=NOW + 860), NOW + 900)[0].level == "good"
    assert check(publish(at=NOW + 1460), NOW + 1500)[1] == [("over", rid)]


def test_a_bad_observation_never_invalidates_a_feed_and_its_earlier_read_is_not_reused():
    publish()
    watch.observe(UD, None, None, None)
    assert UD not in watch._CURRENT


def test_a_bare_ud_label_still_needs_exact_stat_and_scope_in_the_code():
    data = raw_ud()
    stat = data["over_under_lines"][0]["over_under"]["appearance_stat"]
    stat["display_stat"] = "Headshots"
    assert counts(publish(data=data, scrub=True))["hs"]["lost_standard"] == 1
    stat["display_stat"] = "Kills"
    assert counts(publish(data=data))["hs"]["source"] == 0


def test_pp_wrong_league_never_becomes_a_missing_cs2_headshot():
    data = raw_pp()
    data["data"][0]["relationships"]["league"]["data"]["id"] = "999"
    assert counts(publish(PP, data, no_parse=True), PP)["hs"]["source"] == 0


def test_source_evidence_survives_a_broken_member_snapshot():
    srv = publish(scrub=True)
    grade_every._OUT["cs2", None]["body"] = b'bad answer'
    assert counts(srv)["hs"]["lost_standard"] == 1


def test_grade_overlay_off_uses_the_unmodified_response(monkeypatch):
    srv = publish()
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "0")
    workspace_api._SNAP["body"] = grade_every._OUT.pop(("cs2", None))["body"]
    assert counts(srv)["hs"]["member"] == 1


def test_switch_off_skips_monitoring_and_retains_no_previous_read(monkeypatch):
    publish()
    monkeypatch.setenv("SCOUT_SITE_WATCH", "0")
    assert not watch.report(publish(), NOW)


def test_last_publication_must_match_the_exact_ud_match_and_type():
    srv = publish()
    srv.underdog._IDS["private-hs-id"] = ("private-hs-id", 8, "Game")
    assert counts(srv)["hs"]["lost_id"] == 1
    srv.underdog._IDS["private-hs-id"] = ("private-hs-id", 7, "Tournament")
    assert counts(srv)["hs"]["lost_id"] == 1


def test_the_scheduled_look_can_see_the_feed_read_during_its_own_checks(monkeypatch):
    monkeypatch.delenv("SPORTS_API_BASE", raising=False)
    monkeypatch.setattr(site_watch, "_read_checks_doc", lambda srv, now: {})
    monkeypatch.setitem(sys.modules, "book_providers", SimpleNamespace(health=lambda now: []))
    for name in ("_site_jobs", "_routes", "_failing", "_audit", "_memory", "_counts", "_people"):
        monkeypatch.setattr(site_watch, name, lambda *args: None)
    clock = iter((0, 30))
    monkeypatch.setattr(site_watch, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    srv = publish(at=NOW + 20, scrub=True)
    assert site_watch.gather(srv, NOW)["cs2_lines"][UD][1] == 1


@pytest.mark.parametrize("state", ["suspended", "deleted", "paused", "absent", "empty", "null", "duplicate", "bad_id"])
def test_closed_or_unverified_offers_never_raise_a_missing_line_alarm(state):
    raw = raw_ud()
    line = raw["over_under_lines"][0]
    if state in ("suspended", "deleted"):
        line["status"] = state
    elif state == "paused":
        for opt in line["options"]:
            opt.update(status="suspended", payout_multiplier="bad")
    elif state == "absent":
        del line["options"]
    elif state in ("empty", "null"):
        line["options"] = [] if state == "empty" else None
    elif state == "duplicate":
        line["options"].append(dict(line["options"][0]))
    else:
        line["options"][0]["over_under_line_id"] = "different"
    stats = counts(publish(data=raw, no_parse=True, missing_ids=True))
    assert not stats["hs"]["source"] and stats["kills"]["member"] == 1
    assert watch.summary(stats)[0] == 0


@pytest.mark.parametrize("closed", [0, 1])
@pytest.mark.parametrize("removed", [True, False])
def test_a_single_usable_side_is_a_standard_and_a_real_omission_is_detected(closed, removed):
    raw = raw_ud()
    options = raw["over_under_lines"][0]["options"]
    if removed:
        options.pop(closed)
    else:
        options[closed].update(status="suspended", payout_multiplier="bad")
    stats = counts(publish(data=raw))
    assert stats["hs"]["source"] == stats["hs"]["member"] == 1
    assert not watch.summary(stats)[0]
    # A lost classification now removes the direct link too. Report the cause.
    stats = counts(publish(data=raw, missing_ids=True, scrub=True))
    assert stats["hs"]["lost_standard"] == 1 and not stats["hs"]["lost_id"]
    stats = counts(publish(data=raw, missing_ids=True, no_parse=True))
    assert stats["hs"]["lost_parser"] == 1 and stats["kills"]["member"] == 1


@pytest.mark.parametrize("book", [UD, PP])
def test_successfully_empty_is_different_from_a_failed_or_held_read(book):
    srv = publish(book, {"over_under_lines": []} if book == UD else {"data": []})
    feed = srv.underdog._BOARD if book == UD else srv.prizepicks._S
    stamp, missing, detail, waiting = watch.report(srv, NOW)[book]
    assert stamp == NOW - 20 and not missing and not waiting and "Headshots 0 source" in detail
    for change in ({"held": True}, {"tried": NOW}, {"error": "failed"}):
        feed.update(change)
        assert book not in watch.report(srv, NOW)
        feed.pop(next(iter(change)))
    if book == PP:
        feed["status"].update(last_ok=NOW-100, checked_at=NOW)
        assert book not in watch.report(srv, NOW)


def test_an_unfinished_grade_or_missing_observation_cannot_clear_a_known_gap():
    st = site_watch.fresh_state()
    def judge(srv, t):
        data = facts(t)
        data["cs2_lines"] = watch.report(srv, t)
        return site_watch.judge(data, st, t)["cs2_underdog"].level
    assert judge(publish(scrub=True), NOW) == "wrong"
    srv = publish(at=NOW + 290)
    srv.BOARD.clear()
    assert judge(srv, NOW + 300) == "unknown"
    srv.underdog._BOARD["error"] = "failed"
    assert judge(srv, NOW + 301) == "unknown"
    assert judge(publish(at=NOW + 590), NOW + 600) == "good"


@pytest.mark.parametrize("broken", [False, True])
def test_worker_hooks_use_one_existing_read_each_and_cannot_invalidate_it(monkeypatch, broken):
    import feedgate
    calls = []
    for module in (underdog, prizepicks):
        monkeypatch.setattr(module, "time", SimpleNamespace(time=lambda: NOW - 20))
    def read_ud(*args, **kwargs):
        calls.append(UD)
        return SimpleNamespace(raise_for_status=lambda: None, json=raw_ud)
    def read_pp():
        calls.append(PP)
        return raw_pp()
    monkeypatch.setattr(underdog, "_BOARD", {})
    monkeypatch.setattr(underdog, "_BUSY", [False])
    monkeypatch.setattr(underdog, "_IDS", {})
    monkeypatch.setattr(underdog, "_log_moves", lambda *a: None)
    monkeypatch.setattr(underdog, "_opening", lambda *a: None)
    monkeypatch.setattr(feedgate, "wrap_get", lambda *a: read_ud)
    monkeypatch.setattr(prizepicks, "_S", dict(at=0, status={}, tried=0))
    monkeypatch.setattr(prizepicks, "_direct", read_pp)
    monkeypatch.setattr(prizepicks.hltv, "dsn", lambda: None)
    monkeypatch.setattr(prizepicks, "_first_seen", lambda rows, *a, **kw: rows)
    monkeypatch.setattr(prizepicks, "_history", lambda *a: [])
    monkeypatch.setattr(prizepicks, "_ingest_log", lambda *a: None)
    monkeypatch.setattr(server, "BOARD", {})
    if broken:
        def fail(*args):
            raise RuntimeError("diagnostic failure")
        monkeypatch.setattr(watch, "observe", fail)
    underdog._refresh()
    prizepicks._load()
    for feed in (underdog._BOARD, prizepicks._S):
        assert feed["error"] is None and len(feed["rows"]) == 2
    report = watch.report(server, NOW)
    if broken:
        assert report == {}
    else:
        assert set(report) == {UD, PP}
        assert all(not missing and "Headshots 1 source" in detail for _, missing, detail, _ in report.values())
    assert calls == [UD, PP]
