"""notify-1227 (notify.py): the choices, the planner, the ledger, the words and the background round. A fake sender everywhere: nothing here can
reach Whop. No network, no production data; the clock is a number."""
import json
import re
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

import bell_feed
import notify
import workspace_alerts as wa
import workspace_store as wstore

NOW = 1_798_243_200.0 + 18 * 3600                # 2026-12-26 18:00 UTC, noon in Chicago
BANNED = re.compile(r"hit rate|win rate|record|guarante|no bet|profit|unconfirmed|\b(?:he|him|his|she|her|hers)\b", re.I)


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")


@pytest.fixture
def box(tmp_path, monkeypatch):
    for k, v in (("SCOUT_NOTIFY", "1"), ("SCOUT_BACKGROUND_ALERTS", "1"), ("WHOP_API_KEY", "test"), ("WHOP_NOTIFICATION_EXPERIENCE_ID", "exp_test"),
                 ("SCOUT_WB_POLISH", "1"), ("SCOUT_WB_ALERTS", "1"), ("SCOUT_ALERT_DEEPLINK", "1")):
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(wa, "unsub_url", lambda m, base=None: "https://x.test/alerts/unsubscribe?m=" + m)
    monkeypatch.setattr(notify, "_potd_today", lambda now: [])
    monkeypatch.setattr(notify, "_devices", lambda: None)
    notify.reset()
    store = wstore.Store(tmp_path / "workspace.db")
    b = SimpleNamespace(root=tmp_path, store=store, sent=[], answer="queued")

    def whop(user, member, note):
        b.sent.append((member, note))
        return b.answer
    b.whop = whop
    b.flush = lambda now, **k: notify.flush(tmp_path, store, lambda u: True, now=now, gap=0, whop=whop, **k)
    b.on = lambda m, now=NOW, **d: notify.change(tmp_path, m, "user_" + m, ["cs2", "nba", "nfl"], {"on": True, **d}, now)
    yield b
    store.close()
    notify.reset()


def prefs(b, member, **hub):
    rev = b.store.state_rev(member)
    assert b.store.put_state(member, rev, {"prefs": {"researchHub": hub}})["ok"]


_N = [0]


def slip(b, member, legs, entry="power", scratch=0, at=NOW):
    """legs: [(player, side, line, stat)] -> (slip id, [receipt ids])"""
    _N[0] += 1
    sid = f"s{_N[0]}"
    ids = [f"{sid}-r{i}" for i in range(len(legs))]
    rows = [dict(receipt_id=ids[i], member=member, slip_id=sid, leg_no=i, tracked_at=iso(at), sport="nba", platform="prizepicks", row_id=ids[i], offer_rev="1", side=side,
                 line=line, line_type="standard", forecast_id=1, match_slug=f"{sid}-m{i}", match_key=f"{sid}-m{i}", nick=name.lower(), prop=stat, scope="full_game", scratch=scratch,
                 payload={"player": name, "stat_label": stat, "period_label": "Full game"}, settle_key=ids[i], settle_ref=None)
            for i, (name, side, line, stat) in enumerate(legs)]
    assert b.store.track({"slip_id": sid, "member": member, "tracked_at": iso(at), "platform": "prizepicks", "entry_type": entry, "sports": ["nba"], "scratch": scratch}, rows)["ok"]
    return sid, ids


def settle(b, receipt, result, actual=None, at=NOW, revision=1):
    b.store.submit(lambda con: con.execute("INSERT INTO settlements(receipt_id, revision, result, actual, recorded_at) VALUES(?,?,?,?,?)", (receipt, revision, result, actual, iso(at))))


LEBRON, CURRY, JOKIC = ("LeBron James", "under", 25.5, "Points"), ("Stephen Curry", "over", 4.5, "Threes"), ("Nikola Jokic", "over", 11.5, "Rebounds")


# ------------------------------------------------------------------------------------------------------------- the choices
def test_first_switch_on_has_three_kinds_and_quiet_nights(box):
    assert notify.settings(box.root, "m", "user_m", NOW)["on"] is False
    d = box.on("m", tz="America/Chicago")
    assert d["on"] and d["quiet"] and d["tz"] == "America/Chicago" and d["whop"] and not d["device"]
    assert {k for k, v in d["kinds"].items() if v} == {"drops", "starred", "results"}
    with wa.connect(box.root) as db:                                              # saved filters are off: the old job has nobody to write to
        assert not db.execute("SELECT * FROM subscriptions").fetchall()
    d = notify.change(box.root, "m", "user_m", ["cs2"], {"kinds": {"saved": True, "drops": False}}, NOW + 5)
    assert d["kinds"]["saved"] and not d["kinds"]["drops"] and wa.subscription(box.root, "m", now=NOW + 6)["enabled"]
    d = notify.change(box.root, "m", "user_m", ["cs2"], {"on": False}, NOW + 9)
    assert d["on"] is False and d["kinds"]["saved"] and not wa.subscription(box.root, "m", now=NOW + 9)["enabled"]
    with notify.connect(box.root) as db:
        assert db.execute("SELECT live, user FROM notify_people").fetchall()[0][:] == (0, "")      # the Whop id goes with the switch


@pytest.mark.parametrize("bad", [None, {}, [], {"on": 1}, {"kinds": {"spam": True}}, {"kinds": {"drops": "yes"}}, {"kinds": []}, {"quiet": "no"}, {"user": "user_x"}])
def test_only_known_choices_are_saved(bad):
    assert notify.clean(bad) is None


def test_a_zone_nobody_knows_is_left_out():
    assert notify.clean({"on": True, "tz": "Mars/Olympus"}) == {"on": True} and notify.clean({"tz": "../../etc"}) == {}
    assert notify.clean({"on": True, "tz": "Europe/Berlin"})["tz"] == "Europe/Berlin"


def test_todays_subscribers_keep_saved_filters_and_get_nothing_else(box):
    wa.subscription(box.root, "old", True, "user_old", ["nba"], now=NOW - 86400)
    d = notify.settings(box.root, "old", "user_old", NOW)
    assert d["on"] and d["kinds"] == {"drops": False, "starred": False, "results": False, "saved": True, "potd": False} and d["quiet"] is False
    prefs(box, "old", watch=["nba|lebron"], alerts=[{"name": "All", "filters": {"sport": "nba"}}])
    _, ids = slip(box, "old", [LEBRON])
    notify.before(box.root, box.store, NOW)
    settle(box, ids[0], "hit", 22, NOW + 10)
    drop(box, NOW + 10)
    notify.before(box.root, box.store, NOW + 60)
    box.flush(NOW + 400)
    assert box.sent == []


def test_switch_off_by_link_or_page_stops_everything_and_nobody_is_switched_on_again(box):
    box.on("m", kinds={"saved": True})
    _, ids = slip(box, "m", [LEBRON])
    notify.before(box.root, box.store, NOW)
    settle(box, ids[0], "hit", 22, NOW + 10)
    notify.before(box.root, box.store, NOW + 60)
    wa.subscription(box.root, "m", False)                                         # the link in a Whop message (server.unsubscribe_page)
    notify.opened(box.root, "m", "user_m", ["nba"], NOW + 86400)
    notify.before(box.root, box.store, NOW + 86400)
    box.flush(NOW + 86400)
    assert box.sent == [] and not notify.settings(box.root, "m", "user_m", NOW + 86400)["on"] and not notify.me(box.root, "m")["on"]
    box.on("m", NOW + 86500)                                                      # and on again: the old result is no news
    notify.before(box.root, box.store, NOW + 86600)
    box.flush(NOW + 86600)
    assert box.sent == []


def test_opening_the_app_renews_the_thirty_days_once_a_day(box):
    box.on("m", kinds={"saved": True})
    day = 86400
    for d in (20, 20.1, 45):
        notify.opened(box.root, "m", "user_m", ["cs2", "nba", "nfl"], NOW + d * day)
        assert len(notify._OPENED) == (0 if d == 20.1 else 1)
        notify.before(box.root, box.store, NOW + d * day)
    assert wa.subscription(box.root, "m", now=NOW + 74 * day)["enabled"]
    with notify.connect(box.root) as db:
        assert "m" in notify.people(db, NOW + 74 * day) and "m" not in notify.people(db, NOW + 76 * day)      # nothing after 30 days without a visit
    notify.opened(box.root, "stranger", "user_s", ["cs2"], NOW)
    assert not notify._OPENED


def test_the_switch_off_leaves_the_old_job_its_own_subscribers_only(box, monkeypatch):
    box.on("m")                                                                   # drops, starred, results: never the saved filters
    box.on("s", kinds={"saved": True})
    monkeypatch.setenv("SCOUT_NOTIFY", "0")
    state = {"prefs": {"researchHub": {"alerts": [{"name": "All", "filters": {"sport": "nba"}}]}}}
    out = []
    for t, rev in ((NOW, "1"), (NOW + 1000, "2")):
        wa.tick(box.root, lambda m: state, [row("LeBron James", 25.5, rev=rev)], lambda u: True, lambda *a, **k: out.append(a) or "queued", now=t)
    assert [a[0] for a in out] == ["user_s"]
    assert notify.features(None, "m", False, box.root) == {} and notify.route("GET", "notify") is None and not notify.possible()


# -------------------------------------------------------------------------------------------------------------- results
def test_one_pick_hit_is_told_once_with_its_final(box):
    box.on("m")
    _, ids = slip(box, "m", [LEBRON])
    notify.before(box.root, box.store, NOW)
    settle(box, ids[0], "hit", 22.0, NOW + 10)
    for t in (60, 1200, 5000):
        notify.before(box.root, box.store, NOW + t)
        box.flush(NOW + t)
    assert len(box.sent) == 1
    n = box.sent[0][1]
    assert (n["title"], n["body"], n["path"]) == ("Your pick hit", "LeBron James Under 25.5 points. Final: 22.", "/?#/picks")


def test_a_missing_final_is_left_out_and_a_push_and_a_miss_say_so(box):
    assert notify.results_note([{"player": "A", "side": "over", "line": 2, "stat": "Goals", "result": "miss", "final": None}], []) == ("Your pick missed", "A Over 2 goals.")
    assert notify.results_note([{"player": "A", "side": "over", "line": 2, "stat": "Goals", "result": "push", "final": 2.0}], []) == ("Your pick pushed", "A Over 2 goals. Final: 2.")
    assert notify.results_note([{"player": "A", "side": "over", "line": 2, "stat": "Goals", "result": "void", "final": None}], []) is None


def test_a_slip_of_three_goes_out_as_one_message(box):
    box.on("m")
    _, ids = slip(box, "m", [LEBRON, CURRY, JOKIC])
    notify.before(box.root, box.store, NOW)
    for r, a in zip(ids, (22, 6, 14)):
        settle(box, r, "hit", a, NOW + 10)
    notify.before(box.root, box.store, NOW + 60)
    box.flush(NOW + 60)
    assert [(n["title"], n["body"]) for _, n in box.sent] == [("Your slip won", "3 of 3 picks hit. LeBron James Under 25.5 points hit (22). Stephen Curry Over 4.5 threes hit (6). "
                                                                               "Nikola Jokic Over 11.5 rebounds hit (14).")]


def test_picks_of_an_open_slip_then_its_end(box):
    box.on("m")
    _, ids = slip(box, "m", [LEBRON, CURRY, JOKIC], entry="flex")
    notify.before(box.root, box.store, NOW)
    settle(box, ids[0], "hit", 22, NOW + 10)
    settle(box, ids[1], "miss", 3, NOW + 10)
    notify.before(box.root, box.store, NOW + 60)
    box.flush(NOW + 60)
    settle(box, ids[2], "hit", 14, NOW + 3000)
    notify.before(box.root, box.store, NOW + 3060)
    box.flush(NOW + 3060)
    assert [n["title"] for _, n in box.sent] == ["1 of 2 picks hit", "Your slip is finished"]
    assert box.sent[1][1]["body"].startswith("2 of 3 picks hit. Nikola Jokic Over 11.5 rebounds hit (14).")


def test_results_wait_through_night_cooldown_and_cap_and_come_as_one(box):
    box.on("m", tz="America/Chicago")
    slips = [slip(box, "m", [LEBRON], entry="single")[1][0], slip(box, "m", [CURRY], entry="single")[1][0], slip(box, "m", [JOKIC], entry="single")[1][0]]
    notify.before(box.root, box.store, NOW)
    night = NOW + 11 * 3600                                                       # 11 PM in Chicago
    for i, (r, res, a) in enumerate(zip(slips, ("hit", "miss", "hit"), (22, 3, 14))):
        settle(box, r, res, a, night + i * 600)
        notify.before(box.root, box.store, night + i * 600 + 30)
        box.flush(night + i * 600 + 30)
    box.flush(NOW + 19.9 * 3600)
    assert box.sent == []
    box.flush(NOW + 20 * 3600)                                                    # 8 AM
    assert [n["title"] for _, n in box.sent] == ["2 of 3 picks hit"]
    with wa.connect(box.root) as db:
        for i in range(12):
            db.execute("INSERT INTO deliveries VALUES('m', ?)", (NOW + 21 * 3600 + i,))
    r = slip(box, "m", [("Nikola Jokic", "under", 30.5, "Points")])[1][0]
    settle(box, r, "miss", 33, NOW + 22 * 3600)
    notify.before(box.root, box.store, NOW + 22 * 3600)
    box.flush(NOW + 23 * 3600)
    assert len(box.sent) == 1                                                     # the daily limit: kept, not lost
    box.flush(NOW + 45.1 * 3600)
    assert box.sent[-1][1]["title"] == "Your pick missed" and len(box.sent) == 2


def test_a_correction_changes_a_waiting_message_and_never_makes_a_second_one(box):
    box.on("m")
    a, b_, c = (slip(box, "m", [x], entry="single")[1][0] for x in (LEBRON, CURRY, JOKIC))
    notify.before(box.root, box.store, NOW)
    settle(box, a, "hit", 22, NOW + 10)
    notify.before(box.root, box.store, NOW + 20)
    settle(box, a, "miss", 26, NOW + 30, revision=2)                              # before it went out: the newest result counts
    box.flush(NOW + 60)
    assert box.sent[-1][1]["title"] == "Your pick missed" and "Final: 26" in box.sent[-1][1]["body"]
    settle(box, a, "hit", 22, NOW + 100, revision=3)                              # afterwards: silence, My picks shows it
    notify.before(box.root, box.store, NOW + 3000)
    box.flush(NOW + 3000)
    assert len(box.sent) == 1
    settle(box, b_, "hit", 6, NOW + 3100)
    settle(box, b_, "reopened", None, NOW + 3110, revision=2)
    notify.before(box.root, box.store, NOW + 3200)
    box.flush(NOW + 3200)
    assert len(box.sent) == 1                                                     # taken back: it waits for its result
    settle(box, b_, "miss", 4, NOW + 5000, revision=3)
    notify.before(box.root, box.store, NOW + 5100)
    box.flush(NOW + 5100)
    assert len(box.sent) == 2 and box.sent[-1][1]["title"] == "Your pick missed"
    settle(box, c, "void", None, NOW + 9000)                                      # not scored: no message of its own, now or later
    notify.before(box.root, box.store, NOW + 9100)
    box.flush(NOW + 9100)
    settle(box, c, "hit", 14, NOW + 9200, revision=2)
    notify.before(box.root, box.store, NOW + 12000)
    box.flush(NOW + 12000)
    assert len(box.sent) == 2


def test_results_of_before_scratch_picks_and_other_members_make_no_message(box):
    old = slip(box, "m", [LEBRON])[1][0]
    settle(box, old, "hit", 22, NOW - 60)
    notify.before(box.root, box.store, NOW)
    box.on("m")
    test_pick, other = slip(box, "m", [CURRY], scratch=1)[1][0], slip(box, "z", [CURRY])[1][0]
    for r in (test_pick, other):
        settle(box, r, "hit", 6, NOW + 10)
    notify.before(box.root, box.store, NOW + 60)
    box.flush(NOW + 60)
    assert box.sent == []


def test_rows_freed_by_an_account_deletion_lose_no_result(box):
    box.on("m")
    gone = slip(box, "z", [LEBRON, CURRY, JOKIC])[1]
    mine = slip(box, "m", [LEBRON])[1][0]
    for r in gone:
        settle(box, r, "hit", 1, NOW + 1)
    notify.before(box.root, box.store, NOW + 5)

    def wipe(con):
        con.execute("DROP TRIGGER settlements_no_delete")
        con.execute("DELETE FROM settlements WHERE receipt_id LIKE ?", (gone[0][:-1] + "%",))
    box.store.submit(wipe)
    settle(box, mine, "hit", 22, NOW + 10)                                        # takes a row number the job has already passed
    notify.before(box.root, box.store, NOW + 60)
    box.flush(NOW + 60)
    assert [n["title"] for _, n in box.sent] == ["Your pick hit"]


def test_a_read_that_fails_loses_nothing(box, monkeypatch):
    box.on("m")
    r = slip(box, "m", [LEBRON])[1][0]
    notify.before(box.root, box.store, NOW)
    settle(box, r, "hit", 22, NOW + 10)
    whole = box.store.reader
    monkeypatch.setattr(box.store, "reader", lambda wait=None: (_ for _ in ()).throw(wstore.Busy("no slot")))
    with pytest.raises(wstore.Busy):
        notify.read_results(box.root, box.store, NOW + 60)
    monkeypatch.setattr(box.store, "reader", whole)
    notify.before(box.root, box.store, NOW + 120)
    box.flush(NOW + 120)
    assert len(box.sent) == 1


# ---------------------------------------------------------------------------------------------------------------- drops
def drop(b, at, sport="nba", book="prizepicks", n=84, bplus=12, graded=30, did=None):
    did = did or f"{sport}{book}{at}"
    doc = {"id": did, "sport_label": bell_feed.SPORT_LABEL[sport], "book_label": bell_feed.BOOK_LABEL[book], "n": n, "graded": graded, "bplus": bplus}
    with bell_feed.connect(b.root) as db:
        db.execute("INSERT INTO drops VALUES(?,?,?,?,?,?)", (did, at, at, sport, book, json.dumps(doc)))


def test_a_drop_is_told_once_when_it_stopped_growing(box):
    box.on("m")
    drop(box, NOW + 10)
    box.flush(NOW + 60)
    assert box.sent == []                                                         # it may still grow
    box.flush(NOW + 200)
    box.flush(NOW + 1300)
    n = box.sent[0][1]
    assert len(box.sent) == 1 and (n["title"], n["body"], n["path"]) == ("PrizePicks: 84 new NBA lines", "12 are graded B+ or better.", "/?#/board?sport=nba")


def test_drops_follow_my_sports_and_my_apps_and_an_earlier_drop_is_a_baseline(box):
    drop(box, NOW - 30, did="before")
    box.on("m")
    prefs(box, "m", sports={"v": ["nfl"], "at": 1}, apps={"order": [], "hide": ["underdog"]})
    drop(box, NOW + 10, "nba")
    drop(box, NOW + 10, "nfl", "underdog")
    box.flush(NOW + 300)
    assert box.sent == []
    drop(box, NOW + 400, "nfl", n=9, bplus=0, graded=0)
    box.flush(NOW + 700)
    assert [(n["title"], n["body"]) for _, n in box.sent] == [("PrizePicks: 9 new NFL lines", "Open the board to see them.")]


def test_several_drops_are_one_message_and_the_same_board_waits_two_hours(box):
    box.on("m")
    drop(box, NOW + 10, "nba")
    drop(box, NOW + 10, "nfl", "underdog", n=40)
    box.flush(NOW + 300)
    assert [n["body"] for _, n in box.sent] == ["12 are graded B+ or better. Also new: 40 NFL on Underdog."]
    drop(box, NOW + 3000, "nba")
    box.flush(NOW + 3300)
    assert len(box.sent) == 1
    drop(box, NOW + 8000, "nba")
    box.flush(NOW + 8300)
    assert len(box.sent) == 2


def test_drops_of_the_night_and_over_the_limit_are_dropped(box):
    box.on("m", tz="America/Chicago")
    drop(box, NOW + 20 * 3600 - 400)                                              # 7:53 AM
    box.flush(NOW + 20 * 3600 + 60)
    assert box.sent == []
    for i in range(8):
        drop(box, NOW + (21 + i * 1.0) * 3600, ("nba", "nfl", "cs2")[i % 3], ("prizepicks", "underdog")[i % 2])
        box.flush(NOW + (21 + i) * 3600 + 300)
    assert len(box.sent) == notify.DROPS_A_DAY                                    # the rest of the day belongs to the results


# ------------------------------------------------------------------------------------------------------------- starred
def row(name, line, book="prizepicks", stat="Points", sport="nba", rev="1", offer=None, start=NOW + 90000, **kw):
    r = {"sport": sport, "event": {"id": "e1", "start_utc": iso(start).replace("+00:00", "Z"), "label": "A v B"},
         "offer": {"platform": book, "offer_id": offer or f"{name}{stat}{line}", "revision": rev, "line": line}, "player": {"key": name.lower().split()[0], "name": name},
         "market": {"stat": stat.lower(), "stat_label": stat, "period": "full_game", "period_label": "Full game", "line_type": "standard"}, "scout": {"side": "over"}, "state": {"kind": "fresh"}}
    r["market"].update(kw.pop("market", {}))
    r.update(kw)
    return r


FEEDS = {("nba", "prizepicks"): True, ("nba", "underdog"): True}


def look(b, rows, t, feeds=None, held=()):
    notify.before(b.root, b.store, t)
    sports, stars = notify.wanted(b.root, b.store, t)
    notify.look(b.root, b.store, rows, {"feeds": FEEDS if feeds is None else feeds, "held": list(held)}, stars, lambda u: True, now=t, sports=sports)
    b.flush(t + 1)


def star(b, *who, member="m"):
    prefs(b, member, watch=list(who))


def test_a_move_of_a_starred_player_is_told_with_both_lines(box):
    box.on("m")
    star(box, "nba|lebron")
    others = [row("Stephen Curry", 27.5)]
    look(box, [row("LeBron James", 24.5)] + others, NOW + 60)
    look(box, [row("LeBron James", 24.5)] + others, NOW + 120)
    assert box.sent == []
    look(box, [row("LeBron James", 25.5), row("Stephen Curry", 29.5)], NOW + 180)
    n = box.sent[0][1]
    assert len(box.sent) == 1 and (n["title"], n["body"]) == ("LeBron James moved", "Points 24.5 to 25.5 on PrizePicks.")
    assert n["path"].startswith("/?#scout/board?sport=nba&open=nba%7Cprizepicks%7C")
    look(box, [row("LeBron James", 25.5)], NOW + 5000)
    assert len(box.sent) == 1


def test_first_lines_are_one_message_and_come_only_after_the_feed_was_seen_without_them(box):
    box.on("m")
    star(box, "nba|lebron")
    look(box, [row("Stephen Curry", 27.5)], NOW + 60)
    look(box, [row("LeBron James", 25.5), row("LeBron James", 7.5, stat="Rebounds"), row("LeBron James", 8.5, stat="Assists"), row("LeBron James", 40.5, stat="Pts+Rebs+Asts"),
               row("LeBron James", 20.5, market={"line_type": "goblin"}), row("LeBron James", 30.5, extra=True), row("LeBron James", 27.5, side_line=True)], NOW + 120)
    assert [(n["title"], n["body"]) for _, n in box.sent] == [("LeBron James: new lines", "Points 25.5, Rebounds 7.5, Assists 8.5 and 1 more on PrizePicks.")]


def test_several_moves_inside_half_an_hour_are_told_as_the_whole_move(box):
    box.on("m")
    star(box, "nba|lebron")
    for t, line in ((60, 24.5), (120, 25.5), (600, 26.5), (1200, 27.5)):
        look(box, [row("LeBron James", line)], NOW + t)
        for k in range(t + 60, t + 480, 240):
            look(box, [row("LeBron James", line)], NOW + k)
    assert len(box.sent) == 1
    for t in range(1700, 2300, 200):
        look(box, [row("LeBron James", 27.5)], NOW + t)
    assert [n["body"] for _, n in box.sent] == ["Points 24.5 to 25.5 on PrizePicks.", "Points 25.5 to 27.5 on PrizePicks."]


def test_a_blip_a_restart_a_hold_and_a_new_star_tell_nothing(box):
    box.on("m")
    star(box, "nba|lebron")
    a, b_ = row("LeBron James", 24.5), row("LeBron James", 25.5)
    look(box, [a], NOW + 60)
    look(box, [], NOW + 120, feeds={("nba", "prizepicks"): False, ("nba", "underdog"): True})      # the feed is down ...
    look(box, [b_], NOW + 180)                                                                     # ... and back with another line: a baseline
    look(box, [], NOW + 240)                                                                       # a page is missing
    look(box, [b_], NOW + 300)                                                                     # and there again
    look(box, [], NOW + 360, held=[row("LeBron James", 30.5)])                                     # held by the self-audit
    look(box, [row("LeBron James", 30.5)], NOW + 420)                                              # and let go
    look(box, [row("LeBron James", 31.5)], NOW + 420 + notify.STAR_STALE_S + 60)                   # nobody looked for a while
    notify.STARS.clear()                                                                           # a restart
    look(box, [row("LeBron James", 32.5)], NOW + 900)
    star(box, "nba|lebron", "nba|stephen")
    look(box, [row("LeBron James", 32.5), row("Stephen Curry", 27.5)], NOW + 960)                  # starred just now: what is there is no news
    look(box, [row("LeBron James", 32.5, start=NOW + 1000), row("Stephen Curry", 27.5)], NOW + 1020)
    look(box, [row("LeBron James", 35.5, start=NOW + 1000), row("Stephen Curry", 27.5)], NOW + 1080)       # started
    look(box, [row("LeBron James", 35.5), row("LeBron James", 36.5), row("Stephen Curry", 27.5)], NOW + 1140)  # a ladder of lines moves nowhere
    assert box.sent == []


def test_a_starred_players_new_line_wins_over_the_drop_and_the_saved_filter(box):
    box.on("m", kinds={"saved": True})
    prefs(box, "m", watch=["nba|lebron"], alerts=[{"name": "NBA", "filters": {"sport": "nba"}}])
    look(box, [row("Stephen Curry", 27.5)], NOW + 60)
    drop(box, NOW + 90)
    new = [row("Stephen Curry", 27.5), row("LeBron James", 25.5)]
    look(box, new, NOW + 230)
    assert [n["kind"] for _, n in box.sent] == ["starred"]
    look(box, new, NOW + 500)
    assert len(box.sent) == 1                                                     # the drop had this line too: not a second message
    look(box, new, NOW + 1200)
    assert [n["kind"] for _, n in box.sent] == ["starred", "saved"]               # the filter is the member's own: it waits, as before


# ---------------------------------------------------------------------------------------------------------- saved filters
def test_a_saved_filter_sends_the_same_words_as_before(box):
    wa.subscription(box.root, "old", True, "user_old", ["nba"], now=NOW)
    prefs(box, "old", alerts=[{"name": "Mine", "filters": {"sport": "nba", "book": "prizepicks"}}])
    look(box, [row("LeBron James", 25.5)], NOW + 60)
    look(box, [row("LeBron James", 25.5, rev="2")], NOW + 120)
    assert len(box.sent) == 1
    m, n = box.sent[0]
    title, content, path = wa.message("old", "Mine", row("LeBron James", 25.5, rev="2"), 0)
    assert (m, n["title"], n["content"], n["path"]) == ("old", title, content, path) and "unsubscribe" in content and "unsubscribe" not in n["body"]
    look(box, [row("LeBron James", 25.5, rev="3")], NOW + 200)                    # cooldown: kept for a later look
    assert len(box.sent) == 1
    look(box, [row("LeBron James", 25.5, rev="3")], NOW + 1100)
    assert len(box.sent) == 2


def test_the_short_list_finds_what_the_whole_board_finds():
    rows = [row(f"P{i} N", 10.5 + i, book=("prizepicks", "underdog")[i % 2], sport=("nba", "nfl")[i % 3 == 0], stat=("Points", "Assists")[i % 5 == 0]) for i in range(60)]
    for r in rows:
        r["scout"]["side"] = ("over", "under")[int(r["offer"]["line"]) % 2]
    for f in ({}, {"sport": "nba"}, {"book": "underdog"}, {"sport": "nba", "stat": "nba|points"}, {"stat": "nfl|points", "side": "under"}, {"sport": "all", "book": "all", "q": "p1"}, {"sport": ["nba"]}):
        rule = {"name": "x", "filters": f}
        assert [r for r in notify._near(rows, [rule, None, {"filters": 3}], {}) if wa.match(r, f, [], rows, NOW, set())] == [r for r in rows if wa.match(r, f, [], rows, NOW, set())]


# ------------------------------------------------------------------------------------------------------------- the sends
def test_whop_answers(monkeypatch):
    monkeypatch.setenv("WHOP_API_KEY", "k")
    monkeypatch.setenv("WHOP_NOTIFICATION_EXPERIENCE_ID", "exp_t")

    def ask(code, body=None, headers=None):
        def bad():
            raise ValueError("no body")
        s = SimpleNamespace(post=lambda url, **kw: SimpleNamespace(status_code=code, headers=headers or {}, json=(lambda: body) if body is not None else bad))
        return wa.post("user_x", "t", "c", s)
    assert ask(202) == ("queued", 0) and ask(200, {"success": True}) == ("queued", 0) and ask(200, {"success": False}) == ("delivery_failed", 0)
    assert ask(429, headers={"Retry-After": "40"}) == ("delivery_failed", 40) and ask(429)[1] == 60 and ask(429, headers={"Retry-After": "soon"})[1] == 60
    assert ask(403) == ("delivery_refused", 0) and ask(500) == ("delivery_failed", 0)


def test_429_takes_the_message_back_and_an_unknown_end_does_not(box):
    box.on("m")
    r, r2 = slip(box, "m", [LEBRON], entry="single")[1][0], slip(box, "m", [CURRY], entry="single")[1][0]
    notify.before(box.root, box.store, NOW)
    settle(box, r, "hit", 22, NOW + 10)
    notify.before(box.root, box.store, NOW + 60)
    box.answer = "limited:90"
    box.flush(NOW + 60)
    box.answer = "queued"
    box.flush(NOW + 100)
    assert len(box.sent) == 1                                                     # Retry-After is kept
    box.flush(NOW + 151)
    assert [n["title"] for _, n in box.sent] == ["Your pick hit"] * 2             # the first never went out
    settle(box, r2, "hit", 6, NOW + 2000)
    notify.before(box.root, box.store, NOW + 2000)
    whole, box.whop = box.whop, None

    def broken(user, member, note):
        box.sent.append((member, note))
        raise TimeoutError()
    notify.flush(box.root, box.store, lambda u: True, now=NOW + 2000, gap=0, whop=broken)
    notify.flush(box.root, box.store, lambda u: True, now=NOW + 9000, gap=0, whop=whole)
    assert len(box.sent) == 3 and notify.settings(box.root, "m", "user_m", NOW + 9000)["status"] == "delivery_unknown"


def test_the_ledger_stands_before_the_send(box):
    box.on("m")
    r = slip(box, "m", [LEBRON])[1][0]
    notify.before(box.root, box.store, NOW)
    settle(box, r, "hit", 22, NOW + 10)
    notify.before(box.root, box.store, NOW + 60)
    seen = []

    def whop(user, member, note):
        import sqlite3
        con = sqlite3.connect(box.root / "workspace_alerts.db")
        seen.append((con.execute("SELECT ref FROM notify_told WHERE member='m' AND kind='pick'").fetchall(), con.execute("SELECT count(*) FROM notify_waiting").fetchone()[0]))
        con.close()
        return "queued"
    notify.flush(box.root, box.store, lambda u: True, now=NOW + 60, gap=0, whop=whop)
    assert seen == [([(r,)], 0)]


def test_no_plan_no_message_and_nothing_is_lost(box):
    box.on("m")
    r = slip(box, "m", [LEBRON])[1][0]
    notify.before(box.root, box.store, NOW)
    settle(box, r, "hit", 22, NOW + 10)
    notify.before(box.root, box.store, NOW + 60)
    notify.flush(box.root, box.store, lambda u: False, now=NOW + 60, gap=0, whop=box.whop)
    assert box.sent == []
    box.flush(NOW + 120)
    assert len(box.sent) == 1


def test_a_device_gets_it_instead_of_whop(box, monkeypatch):
    got = []
    nd = SimpleNamespace(has=lambda root, m: m == "m", send=lambda root, m, note: got.append((m, note)) or {"sent": 1, "gone": 0, "failed": 0}, configured=lambda: {"apns": True, "web": True})
    monkeypatch.setattr(notify, "_devices", lambda: nd)
    box.on("m")
    box.on("w")
    drop(box, NOW + 10)
    box.flush(NOW + 300)
    assert [m for m, _ in got] == ["m"] and [m for m, _ in box.sent] == ["w"]
    assert set(got[0][1]) == {"title", "body", "path", "tag", "kind"} and "unsubscribe" not in json.dumps(got)
    nd.send = lambda root, m, note: {"sent": 0, "gone": 1, "failed": 0}           # the browser said the address is gone: Whop has it this time
    drop(box, NOW + 9000)
    box.flush(NOW + 9300)
    assert sorted(m for m, _ in box.sent) == ["m", "w", "w"]


def test_send_a_test_is_the_members_own_and_once_a_minute(box):
    assert notify.test(box.root, "m", "user_m", box.whop, NOW)[0] == 409
    box.on("m")
    assert notify.test(box.root, "m", "user_m", box.whop, NOW) == (200, {"ok": True, "way": "whop"})
    assert notify.test(box.root, "m", "user_m", box.whop, NOW + 5)[0] == 429 and len(box.sent) == 1
    assert notify.test(box.root, "m", "apple:1", box.whop, NOW + 100)[0] == 409
    box.answer = "delivery_refused"
    assert notify.test(box.root, "m", "user_m", box.whop, NOW + 100)[0] == 502


def test_whop_text_keeps_the_stop_link_whole(box, monkeypatch):
    out = []
    monkeypatch.setattr(wa, "post", lambda *a, **k: out.append((a, k)) or ("queued", 0))
    assert notify.to_whop("user_m", "m", {"title": "T", "body": "x" * 600, "path": "/?#/picks"}) == "queued"
    text = out[0][0][2]
    assert len(text) == 500 and text.endswith("Stop these notifications: https://x.test/alerts/unsubscribe?m=m") and out[0][1] == {"rest_path": "/?#/picks"}


# ------------------------------------------------------------------------------------------------------ words, potd, deletion
def test_pick_of_the_day(box, monkeypatch):
    card = {"player": "LeBron James", "side": "under", "line": 25.5, "stat_words": "Points", "grade": "A", "day": "2026-12-26"}
    monkeypatch.setattr(notify, "_potd_today", lambda now: [{"sport": "nba", "label": "NBA", "day": "2026-12-26", "at": NOW + 100, "start": NOW + 7000, "card": card}])
    box.on("off")
    box.on("m", kinds={"potd": True})
    for t in (130, 1200, 3000):
        box.flush(NOW + t)
    assert [(m, n["title"], n["body"], n["path"]) for m, n in box.sent] == [("m", "Pick of the Day: NBA", "LeBron James Under 25.5 points, graded A.", "/?#/tools?v3=potd")]


def test_the_pick_of_the_day_is_the_shared_card(monkeypatch, tmp_path):
    import potd
    from tests.test_potd_browser import pick
    monkeypatch.setenv("SCOUT_POTD", "1")
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    potd.reset()
    try:
        assert notify._potd_today(time.time()) == []
        potd.freeze("cs2", dict(pick(), frozen_at=iso(time.time())))
        got = notify._potd_today(time.time())
        assert [x["sport"] for x in got] == ["cs2"] and time.time() - got[0]["at"] < 60 and got[0]["start"] > time.time()
        assert notify.potd_note([(got[0]["label"], got[0]["card"])]) == ("Pick of the Day: CS2", "vargo Over 38.5 kills (Maps 1-2), graded B.")
        assert notify._potd_today(time.time() + notify.POTD_LIFE_S + 60) == []
    finally:
        potd.reset()


def test_what_the_board_read_leaves_out_is_noted(monkeypatch):
    from tests.test_alert_rows_slim_1223 import Board
    b, seen = Board(monkeypatch), {}
    rows = wa.live_rows(None, {"cs2", "soccer"}, seen=seen)
    assert rows and rows == wa.live_rows(None, {"cs2", "soccer"})
    assert {r["offer"]["offer_id"] for r in seen["held"]} == {"o4"} and all("history" not in r for r in seen["held"])
    assert seen["feeds"] == {(s, k): v["state"] == "ok" for s in ("cs2", "soccer") for k, v in b.docs[s]["feeds"].items()}


def test_no_message_uses_a_word_we_never_use(box):
    x = {"player": "A B", "side": "over", "line": 1.5, "stat": "Kills (Maps 1-2)", "final": 2}
    notes = [notify.results_note([dict(x, result=r) for r in rs], sl) for rs in (("hit",), ("miss",), ("push",), ("hit",) * 5, ("push", "push"), ("hit", "miss", "push"))
             for sl in ([], [{"won": True, "results": ["hit", "push"]}], [{"won": False, "results": ["hit", "miss", "void"]}, {"won": True, "results": ["hit"]}], [{"won": True, "results": ["hit"]}] * 2)]
    ev = {"name": "A B", "app": "Underdog", "stat": "Kills (Maps 1-2)", "was": None, "line": 30.5}
    notes += [notify.stars_note(xs) for xs in ([ev], [ev] * 5, [dict(ev, was=29.5)], [ev, dict(ev, was=29.5, app="PrizePicks")], [dict(ev, name=n, was=w) for n in "ABCDE" for w in (None, 2.5)],
                                               [dict(ev, name="C D", was=1.0), dict(ev, was=2.0)])]
    d = {"sport_label": "NBA", "book_label": "PrizePicks", "n": 1, "bplus": 1, "graded": 1}
    notes += [notify.drops_note([d]), notify.drops_note([dict(d, bplus=0)] * 5), notify.drops_note([dict(d, bplus=0, graded=0)])]
    notes += [notify.potd_note([("NBA", dict(x, grade="Lean"))]), notify.potd_note([("NBA", x)] * 5)]
    for t, body in notes:
        assert t and body and len(t) <= 100 and not BANNED.search(t + " " + body), (t, body)
        assert "None" not in t + body and "nan" not in body and "  " not in t + body and not body.startswith(" "), (t, body)
        assert not body.endswith(".."), body
    assert notify.pick_text(x) == "A B Over 1.5 kills (Maps 1-2)" and notify.results_note([dict(x, result="hit")] * 5, [])[1].endswith("And 2 more.")


def test_deleting_the_account_takes_everything(box):
    box.on("m", kinds={"saved": True})
    r = slip(box, "m", [LEBRON])[1][0]
    notify.before(box.root, box.store, NOW)
    drop(box, NOW + 10)
    box.flush(NOW + 300)
    settle(box, r, "hit", 22, NOW + 310)
    notify.before(box.root, box.store, NOW + 360)
    tables = ("notify_people", "notify_told", "notify_waiting", "subscriptions", "seen", "baselines", "deliveries")
    with notify.connect(box.root) as db:
        assert db.execute("SELECT count(*) FROM notify_told").fetchone()[0] and db.execute("SELECT count(*) FROM notify_waiting").fetchone()[0]
        wa._forget(db, "m")
        notify.forget(db, "m", everything=True)
        for t in tables:
            assert db.execute(f"SELECT count(*) FROM {t} WHERE member='m'").fetchone()[0] == 0, t


def test_the_round_of_the_background_job(box, monkeypatch):
    """One round as the thread runs it: boards read once, given back before the first message, and a full memory skips the boards but not the results."""
    import contextlib

    import membudget
    import whop_auth
    api = SimpleNamespace(data_dir=lambda: box.root, store=lambda: box.store)
    monkeypatch.setattr(whop_auth, "has_access", lambda u: True)
    monkeypatch.setattr(notify, "to_whop", box.whop)
    monkeypatch.setattr(notify, "GAP_S", 0)
    monkeypatch.setenv("SCOUT_NOTIFY_BOARD_S", "0")                 # every round (the pause between two reads: test_notify_repairs_1227)
    reads, room = [], [True]
    monkeypatch.setattr(membudget, "optional_turn", lambda: contextlib.nullcontext(room[0]))
    monkeypatch.setattr(membudget, "optional_room", lambda: room[0])

    def rows(srv, sports, optional=False, seen=None):
        reads.append(set(sports))
        seen.update(feeds=dict(FEEDS), held=[])
        # This round uses the wall clock. Its game must still be upcoming, too.
        return [row("LeBron James", 24.5 + len(reads), start=t + 90000)]
    monkeypatch.setattr(wa, "live_rows", rows)
    t = time.time()
    assert wa._round(None, api, notify, "") == ("running", {"scanned": 0, "cursor": "", "queued": 0, "left": 0}) and not reads      # nobody: no board
    box.on("m", t - 5)
    star(box, "nba|lebron")
    r = slip(box, "z", [LEBRON])[1][0]
    assert wa._round(None, api, notify, "")[0] == "running" and reads == [{"nba"}] and not box.sent
    state, out = wa._round(None, api, notify, "")
    assert out["queued"] == 1 and box.sent[0][1]["title"] == "LeBron James moved"
    room[0] = False
    r = slip(box, "m", [CURRY])[1][0]
    settle(box, r, "hit", 6, t + 1)
    with wa.connect(box.root) as db:
        db.execute("DELETE FROM deliveries")
    assert wa._round(None, api, notify, "")[0] == "deferred" and len(reads) == 2 and box.sent[-1][1]["title"] == "Your pick hit"
