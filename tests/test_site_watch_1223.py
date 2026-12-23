"""sw-1 (Dec 23 2026): the watch inside the site (site_watch.py). A clock moved by hand, no network, no waiting.

facts() is one healthy look at both services. OLD makes exactly one thing old, BROKEN breaks one thing that has no age; together they
must cover every row of RULES, so a new row without a test fails here. The course of a problem runs through the real look().
Also: what survives a restart, what is never taken for good or bad, the limits of every repair, and that the watch cannot make
things worse (a read that hangs, a read that raises, a full disk, the off switches). The half on GitHub: test_site_watch_outside_1223.py."""
import json
import os
import subprocess
import sys
import threading
import time
from html import escape
from types import SimpleNamespace

import pytest

import site_watch as sw
import site_watch_page as page

M, H, D = 60, 3600, 86400
T0 = 1_798_000_000
LOOK = sw.LOOK_S
IDS = [r.id for r in sw.RULES]
JOBS = {"books": 60, "ingest-nba": 300, "ingest-nfl": 600, "ingest-kalshi": 3600, "model-forward": 1800, "settle": 900, "picks-settle": 900,
        "slips-settle": 900, "results-public": 1800, "soccer-quotes": 45, "tennis-quotes": 180, "new-sports-member": 60, "new-sports-shadow": 300,
        "archive-verify": 86400, "archive": 21600, "prebuilt": 600}


def facts(now, up_s=5 * H):
    """One look at two healthy services."""
    ago = lambda s=30: sw._iso(now - s)      # noqa: E731
    checks = {s: {"state": "ok", "age_s": 30, "warn_s": 3600} for s in (*sw.STAGE.values(), *(s for g in sw.STAGES.values() for s in g))}
    checks.update(odds_polymarket={"state": "ok", "age_s": 30}, odds_kalshi={"state": "ok", "age_s": 30}, odds_thunderpick={"state": "ok", "upstream_age_s": 30},
                  grading_backlog={"state": "ok", "listed": 20, "graded": 19, "oldest_grade_age_s": 600}, hltv_db={"state": "ok", "latest_match_day_age_d": 1},
                  settlement_lag={"state": "ok", "open_after_8h": 0, "unresolved": 0}, storage_runway={"state": "ok"})
    n = (now - T0) * 2 + 1000
    ops = {
        "scheduler": {"jobs": {k: {"enabled": True, "every_s": e, "last_ok_at": now - 30} for k, e in JOBS.items()}}, "scheduler_alive": True,
        "service": {"uptime_s": up_s, "requests": n, "errors_5xx": 0, "rejected_busy": 0},
        "board_builds": {lg: {"counts": {"events": 9, "offers": 900}, "freshness": {
            "snapshot": {"age_s": 300}, "source": {bk: {"age_s": 400} for bk in sw.PICKEM}}} for lg in sw.LEAGUES},
        "forward_leagues": {lg: {"ok_at": ago()} for lg in sw.LEAGUES}, "expansion_learning": {s: {"enabled": True, "forecasts_age_s": 60} for s in ("soccer", "tennis")},
        "new_sports_capture": [{"platform": bk, "sport": s, "age_s": 40} for bk in sw.PICKEM for s in ("nhl", "cbb", "cfb", "wnba", "mlb", "valorant", "cod")],
        "prebuilt": {"snapshots": {"slips_pool": {"age_s": 700}}}, "grades_daily": {"last_run_at": ago(5 * H)}, "settle_stages": {"at": ago()},
        "results_stages": {"last_ok": {"started_at": ago()}},
        "kalshi_pacing": {"props": {"sports": {lg: {"last_series_ok": now - 60} for lg in sw.LEAGUES}}},
        "feeds": {"books_worker": {"lease": {"expires_in_s": 200}, "providers": {
            k: {"last_ok_by_league": {lg: ago() for lg in sw.LEAGUES}, "blocked": False, "cooldown_until": None} for k in sw.SPORTSBOOKS}},
            "platforms": {"polymarket": {"age_min": 2}}, "disk": {"used_pct": 36.3}, "data_mb": {"canonical": 17800, "model": 17300, "books": 9100},
            "store_cap": {"cap_mb": 118226}},
        "storage_runway": {"stores": {"data_dir": {"state": "ok", "days_left": 50.8}, "disk": {"state": "ok", "days_left": 79}}},
        "expansion_storage": {s: {"state": "ok", "side_stores": {"quotes": {"live_mb": 238, "hard_mb": 512, "cap_mb": 250, "full": False}}} for s in ("soccer", "tennis")}}
    return {"up_s": up_s, "checks": {"checks": checks, "at": sw._iso(now)}, "checks_new": True, "sports": True, "ops": ops, "sports_up": True,
            "apps": [{"id": k, "enabled": True, "last_ok": ago(), "state": "ok"} for k in sw.OTHER_APPS],
            "jobs": {"member_alerts": (True, now - 30), "potd": (True, now - 30)},
            "counts": {"site": {"since": 1, "requests": n, "errors": 0}, "sports": {"since": 1, "requests": n, "errors": 0}},
            "failing": "", "audit_at": now - 600, "memory": memory(now, *[1700] * 12)}


def memory(now, *mb):
    """One sample a minute, the newest just now, on the real server's 4,295 MB."""
    return {"limit_mb": 4295.0, "samples": [(now - 60 * k, v) for k, v in enumerate(reversed(mb))]}


# ------------------------------------------------------------------------------------------------ one way to break each of the rows

def stage(f, name):
    return f["checks"]["checks"][name]


def job(f, name):
    return f["ops"]["scheduler"]["jobs"][name]


def _stage_old(name):
    return lambda f, now, age: stage(f, name).update(age_s=age)


def _jobs_old(*names):
    return lambda f, now, age: [job(f, n).update(last_ok_at=now - age) for n in names]


def _board_old(lg):
    return lambda f, now, age: f["ops"]["board_builds"][lg]["freshness"]["snapshot"].update(age_s=age)


def _pickem_old(lg, bk):
    return lambda f, now, age: f["ops"]["board_builds"][lg]["freshness"]["source"][bk].update(age_s=age)


def _book_old(*books):
    return lambda f, now, age: [f["ops"]["feeds"]["books_worker"]["providers"][k]["last_ok_by_league"].update(nba=sw._iso(now - age), nfl=sw._iso(now - age))
                                for k in books]


def _capture_old(bk):
    return lambda f, now, age: [r.update(age_s=age) for r in f["ops"]["new_sports_capture"] if r["platform"] == bk]


def _odds_old(f, now, age):
    stage(f, "odds_polymarket").update(age_s=age), stage(f, "odds_kalshi").update(age_s=age)


def _forward_old(lg):
    def go(f, now, age):
        f["ops"]["forward_leagues"][lg].update(ok_at=sw._iso(now - age))
    return go


def _saved_old(part, key, name):
    def go(f, now, age):
        part(f["ops"])[key] = sw._iso(now - age)
        job(f, name).update(last_ok_at=now - age)
    return go


OLD = {                                      # row id -> make exactly this `age` seconds old
    **{rid: _stage_old(s) for rid, s in sw.STAGE.items()},
    "cs2_odds": _odds_old,
    "cs2_grades": lambda f, now, age: stage(f, "grading_backlog").update(oldest_grade_age_s=age),
    "member_alerts": lambda f, now, age: f["jobs"].update(member_alerts=(True, now - age)),
    "potd": lambda f, now, age: f["jobs"].update(potd=(True, now - age)),
    "self_check": lambda f, now, age: f.update(audit_at=now - age),
    **{f"app_{k}": (lambda f, now, age, k=k: [r.update(last_ok=now - age) for r in f["apps"] if r["id"] == k]) for k in sw.OTHER_APPS},
    **{f"{lg}_board": _board_old(lg) for lg in sw.LEAGUES},
    **{f"{lg}_{bk}": _pickem_old(lg, bk) for lg in sw.LEAGUES for bk in sw.PICKEM},
    **{f"{lg}_grades": _forward_old(lg) for lg in sw.LEAGUES},
    **{f"kalshi_{lg}": (lambda f, now, age, lg=lg: f["ops"]["kalshi_pacing"]["props"]["sports"][lg].update(last_series_ok=now - age)) for lg in sw.LEAGUES},
    **{f"newer_{bk}": _capture_old(bk) for bk in sw.PICKEM},
    **{f"{s}_grades": (lambda f, now, age, s=s: f["ops"]["expansion_learning"][s].update(forecasts_age_s=age)) for s in ("soccer", "tennis")},
    "soccer_lines": _jobs_old("soccer-quotes"), "tennis_lines": _jobs_old("tennis-quotes"), "newer_boards": _jobs_old("new-sports-member"),
    "newer_grades": _jobs_old("new-sports-shadow"), "sports_slips": _jobs_old("picks-settle", "slips-settle"),
    "slip_list": lambda f, now, age: f["ops"]["prebuilt"]["snapshots"]["slips_pool"].update(age_s=age),
    "books_all": _book_old(*sw.SPORTSBOOKS), **{f"book_{k}": _book_old(k) for k in sw.SPORTSBOOKS},
    "polymarket": lambda f, now, age: f["ops"]["feeds"]["platforms"]["polymarket"].update(age_min=age / 60),
    "daily_check": lambda f, now, age: f["ops"]["grades_daily"].update(last_run_at=sw._iso(now - age)),
    "sports_results": _saved_old(lambda o: o["settle_stages"], "at", "settle"),
    "results_page": _saved_old(lambda o: o["results_stages"]["last_ok"], "started_at", "results-public"),
}
# these carry their clock in the record itself, so they have tests of their own further down
OWN_CLOCK = {"site_checks", "sports_checks", "outside_look"}
EVENTS = {"site_restarted"}                  # something that happened, not a state: tests of its own too


def _late_stage(name):
    return lambda f, now: stage(f, name).update(age_s=99 * D)


def _jobs_late(n):
    return lambda f, now, since=T0 - 3 * D: [job(f, k).update(last_ok_at=since) for k in ("ingest-nba", "ingest-nfl", "archive-verify", "prebuilt", "books", "settle")[:n]]


def _errors(service, bad):
    return lambda f, now: f["counts"][service].update(errors=(now - T0) // LOOK * bad)


BROKEN = {                                   # row id -> (how it becomes "look" or None, how it becomes "wrong" or None)
    "web_errors": (_errors("site", 5), _errors("site", 40)),
    "sports_errors": (_errors("sports", 5), _errors("sports", 40)),
    "sports_down": (lambda f, now: f.update(ops=None, sports_up=True), lambda f, now: f.update(ops=None, sports_up=False)),
    "sports_jobs": (None, lambda f, now: f["ops"].update(scheduler_alive=False)),
    "jobs_behind": (_jobs_late(4), _jobs_late(6)),
    "hltv_db": (lambda f, now: stage(f, "hltv_db").update(state="warn"), lambda f, now: stage(f, "hltv_db").update(state="fail")),
    "site_storage": (lambda f, now: stage(f, "storage_runway").update(state="warn"), lambda f, now: stage(f, "storage_runway").update(state="fail")),
    "sports_disk": (lambda f, now: f["ops"]["feeds"]["disk"].update(used_pct=81), lambda f, now: f["ops"]["feeds"]["disk"].update(used_pct=91)),
    "sports_store": (lambda f, now: f["ops"]["feeds"]["store_cap"].update(cap_mb=50000), lambda f, now: f["ops"]["feeds"]["store_cap"].update(cap_mb=45000)),
    "sports_runway": (lambda f, now: f["ops"]["storage_runway"]["stores"]["disk"].update(state="warn", days_left=20),
                      lambda f, now: f["ops"]["storage_runway"]["stores"]["disk"].update(state="page", days_left=3)),
    "history_stores": (lambda f, now: f["ops"]["expansion_storage"]["soccer"]["side_stores"]["quotes"].update(live_mb=420),
                       lambda f, now: f["ops"]["expansion_storage"]["soccer"]["side_stores"]["quotes"].update(live_mb=500)),
    "cs2_model": (_late_stage("cs2_learning"), None), "lol_model": (_late_stage("lol_ingest"), None), "dota_model": (_late_stage("dota_history"), None),
    "hltv_pages": (_late_stage("hltv_collector_mapstats"), None), "dota_pages": (_late_stage("dota_collector_series"), None),
    "old_picks": (lambda f, now: stage(f, "settlement_lag").update(state="warn", open_after_8h=143, unresolved=60), None),
    "site_memory": (lambda f, now: f.update(memory=memory(now, *[3500] * 12)), lambda f, now: f.update(memory=memory(now, *[3700] * 12))),
    "books_lease": (lambda f, now: f["ops"]["feeds"]["books_worker"]["lease"].update(expires_in_s=-20 * M), None),
}


def breaker(rid):
    """break_it(facts, now, since): this one thing stopped at `since`."""
    if rid in OLD:
        return lambda f, now, since: OLD[rid](f, now, now - since)
    if rid == "jobs_behind":
        return BROKEN[rid][1]
    return lambda f, now, since: (BROKEN[rid][1] or BROKEN[rid][0])(f, now)


class Watch:
    """The real look() every five minutes of a clock moved by hand; gather() is replaced by facts() plus what is broken."""

    def __init__(self, mp):
        self.now, self.up, self.srv, self.broken = T0, 5 * H, SimpleNamespace(), None
        mp.setattr(sw, "gather", lambda srv, now: self.facts())

    def facts(self):
        f = facts(self.now, self.up)
        if self.broken:
            self.broken(f, self.now)
        return f

    def look(self, n=1):
        for _ in range(n):
            seen = sw.look(self.srv, self.now)
            sw.note_outside(self.now)
            self.now, self.up = self.now + LOOK, self.up + LOOK
        return seen

    @staticmethod
    def told():
        return [(e["kind"], e["id"], e["t"]) for e in sw.state()["log"] if e.get("kind") in ("wrong", "over")]


@pytest.fixture(autouse=True)
def nobody_outside(monkeypatch):
    """No test here leaves this machine: the real checks would ask Underdog for a board that was never read. Yields what was tried."""
    import socket
    asked, connect = [], socket.socket.connect

    def only_here(self, address):
        if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1", "localhost"):
            asked.append(address)
            raise OSError("no network in tests")
        return connect(self, address)
    monkeypatch.setattr(socket.socket, "connect", only_here)
    yield asked


@pytest.fixture(autouse=True)
def alone(monkeypatch, tmp_path):
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path / "data"))
    for k in (sw.FLAG, sw.REPAIR_FLAG, "SPORTS_API_BASE"):
        monkeypatch.delenv(k, raising=False)
    sw.reset()
    yield
    sw.reset()


@pytest.fixture
def watch(monkeypatch):
    return Watch(monkeypatch)


def judged(f, now=T0, state=None):
    return sw.judge(f, state or sw.fresh_state(), now)


# ------------------------------------------------------------------------------------------------------------------------- the rules

def test_every_row_has_a_test_and_plain_words():
    assert set(OLD) | set(BROKEN) | OWN_CLOCK | EVENTS == set(IDS) and EVENTS == {r.id for r in sw.RULES if r.once} and len(set(IDS)) == len(IDS)
    for r in sw.RULES:
        assert r.group in sw.GROUPS and r.name, r.id
        assert r.look_s is None or r.wrong_s is None or r.look_s < r.wrong_s, r.id
        assert not r.wrong or (r.wrong[0].isupper() and r.wrong[-1] not in ".!" and len(r.wrong) < 100), r.id
        assert r.wrong_s is None or r.wrong, f"{r.id}: a second limit without a sentence tells nobody"
        assert r.wait_s >= 4 * M or r.id in {"site_memory", *EVENTS}, f"{r.id}: told only when it lasts for more than a few minutes"
    assert sw.MEM_WINDOW_S == 10 * M, "the ten minutes of site_memory are in its reading"
    assert {r.id for r in sw.RULES if r.group == sw.WATCH} == OWN_CLOCK


def test_two_healthy_services_give_no_alarm_all_day(watch):
    seen = watch.look(2)
    assert {k: s for k, s in seen.items() if s.level != "good"} == {}
    watch.look(D // LOOK)
    assert watch.told() == [] and sw.state()["open"] == {} and sw.public()["state"] == "ok"


@pytest.mark.parametrize("rid", sorted(OLD))
def test_a_row_with_an_age_turns_exactly_at_its_two_limits(rid):
    r = sw.BY_ID[rid]

    def level(age):
        f = facts(T0)
        OLD[rid](f, T0, age)
        return judged(f)[rid].level
    assert level(r.look_s) == "good" and level(r.look_s + 1) == "look"
    if r.wrong_s:
        assert level(r.wrong_s) == "look" and level(r.wrong_s + 1) == "wrong"
    else:
        assert level(400 * D) in ("look", "off")


@pytest.mark.parametrize("rid", sorted(BROKEN))
def test_a_row_without_an_age_turns(rid):
    look, wrong = BROKEN[rid]
    for change, want in ((look, "look"), (wrong, "wrong"), (lambda f, now: None, "good")):
        if change:
            f, state = facts(T0 + LOOK), sw.fresh_state()
            state["counts"] = facts(T0)["counts"]
            change(f, T0 + LOOK)
            assert judged(f, T0 + LOOK, state)[rid].level == want
    assert (wrong is None) == (not sw.BY_ID[rid].wrong)


@pytest.mark.parametrize("rid", sorted(({*OLD, *BROKEN}) & {r.id for r in sw.RULES if r.wrong}))
def test_the_owner_gets_one_message_and_one_when_it_is_over(watch, rid, monkeypatch):
    monkeypatch.setenv(sw.REPAIR_FLAG, "0")  # a repair makes the message wait: tested further down
    r, stopped = sw.BY_ID[rid], T0 + 2 * LOOK
    watch.look(2)
    watch.broken = lambda f, now: breaker(rid)(f, now, stopped)
    limit = r.wrong_s or (2 * H if rid == "jobs_behind" else 0)
    watch.look(int((limit + 4 * H) // LOOK))
    got = [x for x in watch.told() if x[1] == rid]
    assert [k for k, _, _ in got] == ["wrong"], "one message, however long it lasts"
    past = stopped + limit
    assert past + r.wait_s <= got[0][2] <= past + r.wait_s + 2 * LOOK, "not before it lasts, and not much later"
    assert {i for _, i, _ in watch.told()} == {rid}, "nothing else is said"
    assert rid in [w["id"] for w in sw.public(now=watch.now)["wrong"]]
    fixed, watch.broken = watch.now, None
    watch.look(20)
    got = [x for x in watch.told() if x[1] == rid]
    assert [k for k, _, _ in got] == ["wrong", "over"] and fixed + sw.CLEAR_S <= got[1][2] <= fixed + sw.CLEAR_S + LOOK
    assert sw.state()["open"] == {} and sw.public()["wrong"] == []


@pytest.mark.parametrize("rid", [r.id for r in sw.RULES if not r.wrong and r.id not in OWN_CLOCK])
def test_an_amber_row_never_sends_anything(watch, rid):
    watch.broken = lambda f, now: breaker(rid)(f, now, T0 - 300 * D)
    assert watch.look(6 * H // LOOK)[rid].level in ("look", "off")
    assert watch.told() == []


def test_a_short_problem_is_never_told(watch):
    watch.look(2)
    for _ in range(10):                      # wrong on one look, fine on the next: a hiccup, ten times
        watch.broken = lambda f, now: _stage_old("feed_prizepicks")(f, now, 2 * H)
        watch.look()
        watch.broken = None
        watch.look()
    assert watch.told() == []


def test_back_within_three_hours_has_to_last_longer(watch):
    def stop():
        watch.broken = lambda f, now, at=watch.now: breaker("slip_list")(f, now, at - H)
    stop()
    watch.look(3)
    watch.broken = None
    watch.look(6)
    assert [k for k, _, _ in watch.told()] == ["wrong", "over"]
    stop()                                   # back again
    again = watch.now
    watch.look(4)
    assert len(watch.told()) == 2, "a second message within three hours waits half an hour"
    watch.look(6)
    assert watch.told()[2][0] == "wrong" and watch.told()[2][2] - again >= sw.AGAIN_WAIT_S


def test_effects_of_a_bigger_problem_are_not_told_as_well(watch):
    def dead(f, now):                        # its job runner stopped: every board and feed of that service goes old with it
        f["ops"]["scheduler_alive"] = False
        for rid in ("nba_board", "nfl_board", "slip_list", "soccer_lines", "books_all", "sports_results"):
            OLD[rid](f, now, now - T0 + 3 * H)
    watch.broken = dead
    watch.look(24)
    assert [(k, i) for k, i, _ in watch.told()] == [("wrong", "sports_jobs")]
    assert len(sw.public()["watching"]) > 5, "seen, and shown to the owner, but not sent"

    def no_books(f, now):
        OLD["books_all"](f, now, now - T0 + 10 * H)
    watch.broken = no_books
    watch.look(30)
    assert [(k, i) for k, i, _ in watch.told()][1:] == [("over", "sports_jobs"), ("wrong", "books_all")] or \
        [(k, i) for k, i, _ in watch.told()][1:] == [("wrong", "books_all"), ("over", "sports_jobs")], "all books at once is one problem, not seven"


# --------------------------------------------------------------------------------------- what is neither good nor bad, and what is off

def test_a_service_that_does_not_answer_makes_its_rows_unknown_not_wrong():
    f = facts(T0)
    f.update(ops=None, sports_up=False)
    seen = judged(f)
    assert seen["sports_down"].level == "wrong"
    assert {seen[r.id].level for r in sw.RULES if r.side == "sports" and r.id != "sports_checks"} == {"unknown"}
    f.update(sports_up=True)
    assert judged(f)["sports_down"].level == "look", "it answers members; only its report did not load"


def test_unknown_neither_starts_nor_ends_a_problem(watch):
    watch.broken = lambda f, now: breaker("nba_board")(f, now, T0 - 3 * H)
    watch.look(3)
    assert [(k, i) for k, i, _ in watch.told()] == [("wrong", "nba_board")]
    watch.broken = lambda f, now: f.update(ops=None, sports_up=True)           # cannot be read for an hour
    watch.look(12)
    assert "nba_board" in sw.state()["open"] and not any(k == "over" for k, _, _ in watch.told())
    f = facts(T0)
    f["checks"] = None
    assert {judged(f)[k].level for k in sw.SITE_ROWS} == {"unknown"}


def test_off_means_nothing_is_expected():
    f = facts(T0)
    for s in sw.STAGE.values():
        stage(f, s).update(enabled=False, age_s=9 * D)
    for r in f["apps"]:
        r.update(enabled=False, last_ok=None)
    for j in f["ops"]["scheduler"]["jobs"].values():
        j.update(enabled=False, last_ok_at=None)
    for lg in sw.LEAGUES:
        f["ops"]["board_builds"][lg]["counts"].update(events=0, offers=0)
    f["jobs"] = {"member_alerts": (False, None), "potd": (False, None)}
    f["audit_at"] = None
    seen = judged(f)
    assert not [k for k, s in seen.items() if s.level == "wrong"]
    assert {seen[k].level for k in (*sw.STAGE, *(f"app_{k}" for k in sw.OTHER_APPS), "member_alerts", "potd", "self_check", "soccer_lines", "books_all",
                                    "kalshi_nba", "nba_prizepicks", "nfl_underdog", "book_fanduel", "sports_slips")} == {"off"}


def test_a_provider_that_refused_us_is_off_for_good(watch):
    def refused(f, now):
        for r in f["apps"]:
            if r["id"] in ("dabble", "epick"):
                r.update(state="refused", last_ok=sw._iso(T0 - 12 * D))
        f["ops"]["feeds"]["books_worker"]["providers"]["hardrockbet"].update(blocked=True, last_ok_by_league={"nba": sw._iso(T0 - 2 * D)})
    watch.broken = refused
    seen = watch.look(D // LOOK)
    assert {seen[k].level for k in ("app_dabble", "app_epick", "book_hardrockbet")} == {"off"} and watch.told() == []


def test_no_games_is_not_a_problem_but_games_without_lines_is():
    f = facts(T0)
    f["ops"]["board_builds"]["nfl"]["counts"].update(events=0, offers=0)
    f["ops"]["board_builds"]["nfl"]["freshness"]["source"] = {}
    _book_old("fanduel")(f, T0, 0)
    f["ops"]["feeds"]["books_worker"]["providers"]["fanduel"]["last_ok_by_league"]["nfl"] = sw._iso(T0 - 5 * D)
    seen = judged(f)
    assert seen["nfl_board"].level == "good" and seen["nfl_prizepicks"].level == "off" and seen["kalshi_nfl"].level == "off"
    assert seen["book_fanduel"].level == "good", "a league without games does not make a book old"
    f["ops"]["board_builds"]["nba"]["counts"].update(offers=0)
    assert judged(f)["nba_board"].level == "wrong"


def test_a_few_failed_answers_are_not_an_outage_and_a_restart_starts_the_count_over():
    at = lambda requests, errors, since=1: {"since": since, "requests": requests, "errors": errors}     # noqa: E731
    assert sw.errors_seen(at(1000, 0), at(1100, 9)).level == "look"
    assert sw.errors_seen(at(1000, 0), at(2000, 12)).level == "look", "12 of 1,000 is under two in a hundred"
    assert sw.errors_seen(at(1000, 0), at(1600, 12)).level == "wrong"
    assert sw.errors_seen(at(1000, 900), at(1100, 900)).level == "good", "old failures do not count again"
    assert sw.errors_seen(at(9000, 0), at(40, 40, since=2)).level == "unknown"
    assert sw.errors_seen(None, at(40, 40)).level == "unknown" and sw.errors_seen(at(1, 1), None).level == "unknown"


# ------------------------------------------------------------------------------------------------------------------------- restarts

def restart(watch, minutes=5):
    """A release: the memory is gone, the disk stays, the service has just started."""
    sw.reset()
    watch.now, watch.up = watch.now + minutes * M, sw.FIRST_S


def test_a_restart_neither_forgets_a_problem_nor_tells_it_twice(watch):
    since = watch.now - 2 * H
    watch.broken = lambda f, now: breaker("nba_grades")(f, now, since)
    watch.look(20)
    first = watch.told()
    assert [k for k, _, _ in first] == ["wrong"]
    for _ in range(4):
        restart(watch)
        watch.look(3)
    assert watch.told() == first
    pub = sw.public(now=watch.now)
    assert [w["id"] for w in pub["wrong"]] == ["nba_grades"] and pub["wrong"][0]["for_s"] >= 4 * H - 90 * M - 10 * M, "counted from when it began"
    watch.broken = None
    restart(watch)
    watch.look(4)
    assert [k for k, _, _ in watch.told()] == ["wrong", "over"]


def test_a_stamp_lost_with_a_restart_is_counted_on_from_where_it_was(watch):
    """Both services forget their jobs' last good runs at every release (about 35 a day): that must not hide a job that stopped."""
    stopped = watch.now

    def forgot(f, now):
        if now >= stopped + 20 * M:          # restarted since, and the job has not finished once
            stage(f, "cs2_settle").update(age_s=None, missing=True, starting=True)
            job(f, "tennis-quotes").update(last_ok_at=None)
        else:
            OLD["cs2_results"](f, now, now - stopped)
            OLD["tennis_lines"](f, now, now - stopped)
    watch.broken = forgot
    for _ in range(20):                      # a release every quarter of an hour, all evening
        watch.look(3)
        restart(watch, 0)
    told = {i: t - stopped for k, i, t in watch.told()}
    assert set(told) == {"cs2_results", "tennis_lines"}
    assert 3 * H <= told["cs2_results"] <= 3 * H + 20 * M and 45 * M <= told["tennis_lines"] <= 65 * M


def test_a_stamp_nobody_has_ever_seen_waits_for_the_start_up(watch):
    watch.up = 0

    def empty(f, now):
        stage(f, "feed_underdog").update(state="fail", age_s=None, missing=True)
    watch.broken = empty
    assert watch.look(8)["cs2_underdog"].level == "unknown"
    assert watch.look(3)["cs2_underdog"].level == "wrong"
    assert [i for _, i, _ in watch.told()] == ["cs2_underdog"]


def test_a_damaged_record_starts_empty_and_a_half_damaged_one_keeps_the_rest(watch):
    sw.path().parent.mkdir(parents=True, exist_ok=True)
    for raw in ("", "{", "[]", "null", '"x"', "\x00\x01"):
        sw.path().write_text(raw, encoding="utf-8")
        sw.reset()
        assert sw.state() == sw.fresh_state()
    good = {"first": T0 - H, "since": T0 - 2 * H, "told": T0 - H}
    sw.path().write_text(json.dumps({"open": {"slip_list": good, "gone_row": good, "potd": "x", "nba_board": {"first": "y"}}, "over": {"a": "b"}, "log": [1, {"t": 1}],
                                     "repairs": {"lol_worker": {"times": [T0, "x"]}, "z": 3}, "mem": [], "looks": "9", "looked_at": "soon"}), encoding="utf-8")
    sw.reset()
    st = sw.state()
    assert st["open"] == {"slip_list": good} and st["over"] == {} and st["log"] == [{"t": 1}] and st["mem"] == {} and st["looks"] == 0
    assert st["repairs"] == {"lol_worker": {"times": [T0]}, "z": {"times": []}} and st["looked_at"] is None
    watch.look(3)
    assert ("over", "slip_list") in [(k, i) for k, i, _ in watch.told()]


# --------------------------------------------------------------------------------------------------------------- the three own clocks

def test_checks_that_do_not_come_are_told_after_an_hour(watch):
    old = facts(T0)["checks"]
    watch.look(2)
    watch.broken = lambda f, now: f.update(checks=old, checks_new=False)
    seen = watch.look(3)
    assert seen["site_checks"].level == "good" and seen["cs2_underdog"].level == "good", "the last answer still counts for 20 minutes"
    seen = watch.look(3)
    assert seen["site_checks"].level == "look" and seen["cs2_underdog"].level == "unknown"
    watch.look(10)
    assert [(k, i) for k, i, _ in watch.told()] == [("wrong", "site_checks")]


def test_one_reading_is_never_taken_for_two(watch):
    f0 = facts(T0)
    _stage_old("feed_prizepicks")(f0, T0, 2 * H)
    watch.broken = lambda f, now: f.update(checks=f0["checks"], checks_new=now == T0)
    watch.look(4)
    assert watch.told() == [], "wrong on one reading that was looked at four times"


def test_a_report_that_does_not_load_is_told_after_an_hour_and_not_as_down(watch):
    watch.look(2)
    watch.broken = lambda f, now: f.update(ops=None, sports_up=True)
    watch.look(20)
    assert [(k, i) for k, i, _ in watch.told()] == [("wrong", "sports_checks")]


def test_the_row_for_the_look_from_github(watch, monkeypatch):
    assert watch.look(2)["outside_look"].level == "good"
    monkeypatch.setattr(sw, "note_outside", lambda now=None: None)             # GitHub stops coming
    assert watch.look(9)["outside_look"].level == "good"
    assert watch.look(3)["outside_look"].level == "look" and watch.told() == []


# ------------------------------------------------------------------------------------------------------------------------- repairs

@pytest.fixture
def lol(monkeypatch, watch, tmp_path):
    """A LoL worker with a fake process. tries: the repairs that reached it."""
    box = SimpleNamespace(tries=[], silent_since=None, worker_up=5 * H)

    class Proc:
        pid = 4242

        def poll(self):
            return None
    monkeypatch.setattr(sw, "end_worker", lambda proc: box.tries.append(watch.now) or True)
    watch.srv = SimpleNamespace(LOL_SUP={"proc": Proc(), "started_at": sw._iso(T0 - 5 * H)}, LOL_CENTER=tmp_path)
    watch.broken = lambda f, now: box.silent_since is not None and _stage_old("lol_worker")(f, now, now - box.silent_since)
    return box


def repairs_logged():
    return [e["text"] for e in sw.state()["log"] if e["kind"] == "repair"]


def test_a_hung_worker_is_ended_after_two_looks_and_once_an_hour(watch, lol):
    lol.silent_since = T0
    watch.look(4)                            # 15 minutes at most: not yet
    assert lol.tries == []
    watch.look(2)
    assert len(lol.tries) == 1 and lol.tries[0] - T0 > sw.SILENT_S + M
    watch.look(11)
    assert len(lol.tries) == 1
    watch.look(13)
    assert len(lol.tries) == 3 and all(b - a >= H for a, b in zip(lol.tries, lol.tries[1:]))
    assert repairs_logged() == ["LoL worker had not reported for 15 minutes: ended, and a fresh one starts by itself"] * 3
    watch.look(D // LOOK)
    assert len([t for t in lol.tries if t > watch.now - D]) == sw.REPAIRS_PER_DAY, "six a day and no more"


def test_no_repair_right_after_a_restart_or_on_one_reading_or_on_an_old_one(watch, lol):
    lol.silent_since = T0 - 9 * H
    watch.up = 0
    watch.look(4)
    assert lol.tries == [], "the first twenty minutes after a restart belong to the start-up"
    seen = {k: sw.Seen("good") for k in IDS}
    st = sw.fresh_state()
    st["seen"] = {"lol_worker": ["look", 1200, ""]}
    ask = lambda age, up=5 * H: sw.due_repairs({**seen, "lol_worker": sw.Seen("look", age)}, st, T0, 5 * H, {"lol_worker": up})      # noqa: E731
    assert ask(1500) == [("lol_worker", "silent")]
    assert ask(1200) == [] and ask(1230) == [], "the same reading again, or a rounding, is not still getting worse"
    assert ask(1500, up=50 * M) == [], "a worker younger than an hour is left alone"
    assert ask(1500, up=None) == [], "not running: its supervisor is already on it"
    st["seen"] = {}
    assert ask(9000) == [], "never on the first sight of it"


def test_a_worker_that_runs_but_makes_no_grades_is_ended_later(watch, lol):
    old = watch.broken
    watch.broken = lambda f, now: (old(f, now), _stage_old("lol_forecasts")(f, now, now - T0))
    watch.look(2 * H // LOOK)
    assert lol.tries == []
    watch.look(4)
    assert len(lol.tries) == 1 and repairs_logged()[0].startswith("LoL worker was running, but its grades were not being refreshed")


def test_a_worker_that_waits_for_free_memory_is_left_alone(watch, lol, tmp_path):
    from pathlib import Path
    assert '"room": ROOM' in Path(sw.__file__).with_name("lol").joinpath("center", "worker.py").read_text(encoding="utf-8")
    watch.broken = lambda f, now: _stage_old("lol_forecasts")(f, now, now - T0)
    (tmp_path / "status.json").write_text(json.dumps({"room": {"waited": 3, "since": "2026-12-23T17:30:00Z"}}), encoding="utf-8")
    watch.look(2 * H // LOOK + 4)
    assert lol.tries == [] and "waits until the server has memory free" in repairs_logged()[0]
    (tmp_path / "status.json").write_text(json.dumps({"room": {"waited": 3, "since": None}}), encoding="utf-8")
    watch.look(H // LOOK + 1)
    assert len(lol.tries) == 1, "not waiting any more, and still no grades"


def test_the_message_waits_for_the_repair_and_comes_when_it_did_not_help(watch, lol):
    old = watch.broken
    watch.broken = lambda f, now: (old(f, now), _stage_old("lol_forecasts")(f, now, now - T0))
    watch.look(2 * H // LOOK + 8)
    tried, told = lol.tries[0], {i: t for k, i, t in watch.told()}
    assert tried + sw.REPAIR_HOLD_S <= told["lol_grades"] <= tried + sw.REPAIR_HOLD_S + 2 * LOOK
    assert set(told) == {"lol_grades"}


def test_a_repair_that_works_sends_nothing(watch, lol):
    old, t = watch.broken, {}

    def f_(f, now):
        old(f, now)
        since = lol.tries[0] if lol.tries else T0
        _stage_old("lol_forecasts")(f, now, max(0, now - since - 600))
        t["age"] = now - since
    watch.broken = f_
    watch.look(3 * H // LOOK)
    assert len(lol.tries) == 1 and watch.told() == []


def test_repairs_off_looks_and_tells_and_repairs_nothing(watch, lol, monkeypatch):
    monkeypatch.setenv(sw.REPAIR_FLAG, "0")
    old = watch.broken
    lol.silent_since = T0
    watch.broken = lambda f, now: (old(f, now), _stage_old("lol_forecasts")(f, now, now - T0))
    watch.look(3 * H // LOOK)
    assert lol.tries == [] and [(k, i) for k, i, _ in watch.told()] == [("wrong", "lol_grades")]
    assert sw.public()["repairs"] is False


def test_a_repair_is_written_down_before_it_is_done_and_a_failed_one_waits_too(watch, lol, monkeypatch):
    tries = []

    def fails(proc):
        saved = json.loads(sw.path().read_text(encoding="utf-8"))
        tries.append(saved["repairs"]["lol_worker"]["times"][-1] == watch.now)
        raise OSError("no such process")
    monkeypatch.setattr(sw, "end_worker", fails)
    lol.silent_since = T0 - H
    watch.look(2)
    assert tries == [True], "on disk before it is tried: a crash in the middle cannot make it try again and again"
    assert repairs_logged() == ["LoL worker: the repair failed (OSError)"]
    restart(watch)
    watch.up = 5 * H
    watch.look(8)
    assert len(tries) == 1, "a restart does not reset the limit of one an hour"


def test_a_worker_that_reported_just_before_is_left_alone(lol, watch, tmp_path):
    (tmp_path / "status.json").write_text("{}")
    assert "nothing was done" in sw.repair(watch.srv, "lol_worker", "silent") and lol.tries == []
    os.utime(tmp_path / "status.json", (time.time() - H, time.time() - H))
    assert "ended" in sw.repair(watch.srv, "lol_worker", "silent") and len(lol.tries) == 1


def test_ending_a_worker_really_ends_it_and_the_job_it_had_started(monkeypatch):
    nap = [sys.executable, "-c", "import time; time.sleep(60)"]
    worker, kid = subprocess.Popen(nap), subprocess.Popen(nap)
    try:
        born = {kid.pid: "100", 999999: "7"}
        monkeypatch.setattr(sw, "_children_of", lambda pid: [(kid.pid, "100"), (999999, "8")] if pid == worker.pid else [])
        monkeypatch.setattr(sw, "_proc_stat", lambda pid: (worker.pid, born[pid]) if pid in born else None)
        killed, kill = [], os.kill
        monkeypatch.setattr(sw.os, "kill", lambda pid, sig: (killed.append(pid), kill(pid, sig)))
        assert sw.end_worker(worker) is True and worker.poll() is not None
        killed = [p for p in killed if p != worker.pid]  # on Linux ending the worker itself goes through os.kill too
        assert killed == [kid.pid], "a number that belongs to another process by now is left alone"
        assert kid.wait(10) is not None
        assert sw.end_worker(worker) is False and sw.end_worker(None) is False
    finally:
        for p in (worker, kid):
            if p.poll() is None:
                p.kill()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc, as on Render")
def test_on_linux_a_worker_and_its_real_job_both_end():
    code = "import subprocess, sys, time; print(subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']).pid, flush=True); time.sleep(60)"
    worker = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    try:
        kid = int(worker.stdout.readline())
        assert [p for p, _ in sw._children_of(worker.pid)] == [kid]
        assert sw.end_worker(worker) is True and worker.poll() is not None
        gone = lambda: not os.path.exists(f"/proc/{kid}") or open(f"/proc/{kid}/stat").read().rsplit(")", 1)[1].split()[0] == "Z"      # noqa: E731
        for _ in range(100):
            if gone():
                break
            time.sleep(.05)
        assert gone()
    finally:
        worker.kill()


def test_a_worker_that_ignores_the_request_is_ended_anyway(monkeypatch):
    calls = []

    class Deaf:
        pid = 1

        def poll(self):
            return None

        def terminate(self):
            calls.append("terminate")

        def kill(self):
            calls.append("kill")

        def wait(self, s):
            calls.append("wait")
            if "kill" not in calls:
                raise subprocess.TimeoutExpired("x", s)
    monkeypatch.setattr(sw, "_children_of", lambda pid: [])
    assert sw.end_worker(Deaf()) and calls == ["terminate", "wait", "kill", "wait"]


def test_children_are_read_from_proc(tmp_path):
    for pid, parent, born in ((10, 1, 5), (11, 10, 77), (12, 10, 78), (13, 9, 79)):
        (tmp_path / str(pid)).mkdir()
        after = ["S", str(parent), *["0"] * 17, str(born), "0"]
        (tmp_path / str(pid) / "stat").write_text(f"{pid} (py (worker) x) " + " ".join(after))
    (tmp_path / "self").mkdir()
    (tmp_path / "14").mkdir()                # gone again before it was read
    assert sorted(sw._children_of(10, tmp_path)) == [(11, "77"), (12, "78")]
    assert sw._proc_stat(11, tmp_path) == (10, "77") and sw._proc_stat(14, tmp_path) is None
    assert sw._children_of(10, tmp_path / "nope") == []


def test_a_missed_settling_run_is_asked_for_once(watch):
    ran, done = [], threading.Event()

    def settle_pass():
        ran.append(threading.current_thread().name)
        done.set()
        return 4
    watch.srv = SimpleNamespace(settle_pass=settle_pass)
    watch.broken = lambda f, now: breaker("cs2_results")(f, now, T0 - H)
    watch.look(3)
    assert done.wait(5) and ran == ["site-watch-settle"]
    for _ in range(100):
        if len(repairs_logged()) == 2:
            break
        time.sleep(.02)
    assert repairs_logged() == ["A CS2 settling run was missed: asking for one", "The CS2 settling run finished: 4 picks settled"]
    sw._settle_once(SimpleNamespace(settle_pass=lambda: None))
    sw._settle_once(SimpleNamespace(settle_pass=lambda: 1 / 0))
    assert repairs_logged()[3::2] == ["A CS2 settling run was going already", "The CS2 settling run failed (ZeroDivisionError)"]


def test_the_watch_can_repair_only_three_things():
    assert set(sw.HELPS) == {"lol_worker", "dota_worker", "cs2_results"} == {*sw.WORKERS, "cs2_results"}
    for rid in set(IDS) - set(sw.HELPS):
        with pytest.raises(KeyError):
            sw.repair(SimpleNamespace(), rid, "silent")


# ------------------------------------------------------------------------------------------------- it must not make things worse

class Site:
    """What the watch may touch on the server. Anything else is an error, and every use is written down."""
    ALLOWED = {"ops_checks", "STATS", "RECENT_5XX", "LOL_SUP", "LOL_CENTER", "settle_pass"}

    def __init__(self, ops_checks, tmp_path):
        self.used, self.have = [], {"ops_checks": ops_checks, "STATS": {"since": time.time() - 5 * H, "requests": 10, "errors_5xx": 0}, "RECENT_5XX": [],
                                    "LOL_SUP": {}, "LOL_CENTER": tmp_path, "settle_pass": lambda: None}

    def __getattr__(self, k):
        self.used.append(k)
        if k not in self.ALLOWED:
            raise AssertionError(f"the watch touched server.{k}")
        return self.have[k]


def checks_now():
    now = int(time.time())
    return facts(now)["checks"]


@pytest.fixture
def no_net(monkeypatch):
    import socket
    asked = []

    def refuse(*a, **k):
        asked.append(a)
        raise OSError("no network in tests")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    return asked


def test_a_real_look_touches_only_what_it_may(tmp_path, no_net):
    srv = Site(checks_now, tmp_path)
    seen = sw.look(srv)
    assert seen["cs2_underdog"].level == "good" and seen["sports_down"].level == "off"
    assert set(srv.used) <= Site.ALLOWED and no_net == [], "no feed, no book and no app is ever asked"
    assert sorted(p.name for p in sw.path().parent.iterdir()) == ["site_watch.json"]
    sw.note("repair", "lol_worker", "x")
    assert sorted(p.name for p in sw.path().parent.iterdir()) == ["site_watch.json", "site_watch_log.jsonl"], "its own two files and nothing else"


def test_checks_that_hang_hold_nothing_up_and_never_pile_up(tmp_path, monkeypatch, no_net):
    free, calls = threading.Event(), []

    def hangs():
        calls.append(1)
        free.wait(20)
        return checks_now()
    monkeypatch.setattr(sw, "CHECKS_WAIT_S", .05)
    srv, t0 = Site(hangs, tmp_path), time.monotonic()
    for _ in range(5):
        assert sw.look(srv)["cs2_underdog"].level == "unknown", "not read is not wrong"
    assert time.monotonic() - t0 < 5 and len(calls) == 1
    assert len([t for t in threading.enumerate() if t.name == "site-watch-checks"]) == 1, "one read at a time, however long it hangs"
    free.set()
    for _ in range(100):
        if sw.look(srv)["cs2_underdog"].level == "good":
            break
        time.sleep(.02)
    assert sw.status()["rows"][IDS.index("cs2_underdog")]["level"] == "good" and len(calls) == 1, "a late answer is used, not thrown away"


def test_a_report_is_let_go_after_the_look():
    side = sw._Side("x")
    assert side.read(lambda: ["a big report"], 5)["value"] == ["a big report"] and side.box is None and side.thread is None
    assert side.read(lambda: 1 / 0, 5)["error"] == "ZeroDivisionError" and side.box is None


def test_heavy_checks_are_asked_for_less_often(tmp_path, monkeypatch):
    calls = []
    clock = [1000.0]
    monkeypatch.setattr(sw.time, "monotonic", lambda: clock[0])

    def slow():
        calls.append(1)
        clock[0] += 50                       # a run of 50 seconds
        return {"checks": {}, "at": None}
    srv = SimpleNamespace(ops_checks=slow)
    for k in range(4):
        sw._read_checks_doc(srv, T0 + k * LOOK)
    assert len(calls) == 2, "at least ten times its own run time apart"


@pytest.mark.parametrize("bad", [ZeroDivisionError, MemoryError, OSError])
def test_reads_that_raise_never_stop_the_look(tmp_path, monkeypatch, bad):
    def boom(*a, **k):
        raise bad("x")
    monkeypatch.setenv("SPORTS_API_BASE", "https://sports.invalid")
    monkeypatch.setattr(sw, "read_sports", boom)
    for name in ("_site_jobs", "_audit_at", "_failing"):
        monkeypatch.setattr(sw, name, boom)
    import book_providers
    monkeypatch.setattr(book_providers, "health", boom)
    seen = sw.look(Site(boom, tmp_path))
    assert set(seen) == set(IDS) and seen["cs2_underdog"].level == "unknown" and seen["app_sleeper"].level == "unknown"
    assert sw.public()["wrong"] == []


@pytest.mark.parametrize("junk", [None, {}, [], "x", 5, {"checks": 1, "at": 2}, {"checks": {k: 7 for k in sw.STAGE.values()}, "at": "now"},
                                  {"checks": {k: {"age_s": "old", "state": []} for k in (*sw.STAGE.values(), "grading_backlog", "memory", "hltv_db")}, "at": sw._iso(T0)}])
def test_a_report_of_another_shape_is_unknown_not_a_crash(junk):
    f = facts(T0)
    f.update(checks=junk, ops=junk, apps=junk if isinstance(junk, list) else [junk], jobs=junk)
    assert set(judged(f)) == set(IDS)
    for part in ("scheduler", "board_builds", "feeds", "kalshi_pacing", "expansion_storage", "new_sports_capture", "prebuilt", "storage_runway", "forward_leagues"):
        f = facts(T0)
        f["ops"][part] = junk if part != "scheduler" else {"jobs": junk}
        assert set(judged(f)) == set(IDS)


def test_a_full_disk_changes_nothing_for_members_or_the_watch(watch, monkeypatch):
    monkeypatch.setattr(sw.os, "replace", lambda *a: (_ for _ in ()).throw(OSError(28, "No space left on device")))
    watch.broken = lambda f, now: breaker("site_storage")(f, now, T0)
    watch.look(8)
    assert sw.save() is False
    assert [w["id"] for w in sw.public()["wrong"]] == ["site_storage"], "it goes on from memory"


def test_the_thread_goes_on_after_a_crash_and_stops_with_the_switch(monkeypatch):
    looks = []

    def look(srv):
        looks.append(1)
        if len(looks) == 2:
            raise RuntimeError("x")
        if len(looks) == 4:
            monkeypatch.setenv(sw.FLAG, "0")
    slept = []
    monkeypatch.setattr(sw, "look", look)
    monkeypatch.setattr(sw.traceback, "print_exc", lambda: None)
    sw.forever(None, ready=lambda: len(slept) > 3, sleep=slept.append, clock=lambda: 0)
    assert len(looks) == 4 and slept == [10] * 4 + [sw.FIRST_S] + [LOOK] * 4 and sw._MEM["error"] == "RuntimeError"
    ticks = iter(range(0, 10 ** 6, 600))
    monkeypatch.delenv(sw.FLAG)
    looks[:], slept[:] = [1, 1, 1], []
    sw.forever(None, ready=lambda: False, sleep=slept.append, clock=lambda: next(ticks))
    assert len(looks) == 4, "a warm start that never ends does not keep the watch away"


def test_off_is_off(tmp_path, monkeypatch, no_net):
    monkeypatch.setenv(sw.FLAG, "0")
    srv = Site(checks_now, tmp_path)
    before = threading.active_count()
    assert sw.start(srv) is None and sw.look(srv) is None and srv.used == []
    assert sw.public() == {"on": False} == sw.status() and threading.active_count() == before and not sw.path().parent.exists()
    assert b"switched off" in page.page(sw.status())
    for v in ("0", "off", "FALSE", " no "):
        assert not sw.enabled({sw.FLAG: v}) and not sw.repairs_on({sw.FLAG: v}) and not sw.repairs_on({sw.REPAIR_FLAG: v})
    assert sw.enabled({}) and sw.enabled({sw.FLAG: ""}) and sw.repairs_on({sw.FLAG: "1"})


def test_start_makes_one_thread(monkeypatch):
    stop = threading.Event()
    monkeypatch.setattr(sw, "forever", lambda srv, ready: stop.wait(10))
    a, b = sw.start(None), sw.start(None)
    assert a is b and a.daemon and a.name == "site-watch" and sw.status()["running"]
    stop.set()
    a.join(5)
    sw.reset()
    monkeypatch.delenv("CS2_DATA_DIR")
    assert sw.start(None) is None, "a copy on a PC has no members to watch for"


def test_the_logs_stay_small(monkeypatch):
    monkeypatch.setattr(sw, "LOG_MAX_BYTES", 4000)
    for k in range(300):
        sw.note("repair", "lol_worker", f"entry {k} " + "x" * 400, T0 + k)
    assert len(sw.state()["log"]) == sw.KEEP_LOG and sw.log_path().stat().st_size < 4800
    last = json.loads(sw.log_path().read_text(encoding="utf-8").splitlines()[-1])
    assert last["text"].startswith("entry 299") and len(last["text"]) == 300


# --------------------------------------------------------------------------------------------------------- reading the sports service

@pytest.fixture
def sports_env(monkeypatch):
    import workspace_sports
    monkeypatch.setenv("SPORTS_API_BASE", "https://sports.example.test/")
    monkeypatch.setattr(workspace_sports, "internal_base", lambda: "http://inside:10000")
    monkeypatch.setattr(workspace_sports, "admin_token", lambda srv: "KEY")
    return workspace_sports


def test_the_sports_service_is_asked_politely(sports_env, monkeypatch):
    asked, answers = [], {}

    def get(url, token=None, timeout=0):
        asked.append((url, token))
        if url not in answers:
            raise OSError("no")
        return answers[url]
    ask = lambda: (asked.clear(), sw.read_sports(None, get))[1]      # noqa: E731
    answers["http://inside:10000/api/sports/admin/ops"] = {"a": 1}
    assert ask() == ({"a": 1}, True) and len(asked) == 1
    answers.clear()
    answers["https://sports.example.test/api/sports/admin/ops"] = {"b": 1}
    assert ask() == ({"b": 1}, True) and len(asked) == 2
    answers.clear()
    answers["https://sports.example.test/api/sports/health"] = {}
    assert ask() == (None, True)
    assert [t for u, t in asked if u.endswith("/health")] == [None, None], "the key goes only where it is needed"
    answers.clear()
    assert ask() == (None, False) and len(asked) == 4, "at most four short questions a look"

    def slow(url, token=None, timeout=0):
        asked.append((url, token))
        if token:
            clock[0] += 25
            raise TimeoutError
        return {}
    import urllib.error

    def refuses(url, token=None, timeout=0):
        asked.append((url, token))
        raise urllib.error.HTTPError(url, 503, "busy", {}, None)
    asked.clear()
    assert sw.read_sports(None, refuses) == (None, False)
    assert [u for u, t in asked if t] == ["http://inside:10000/api/sports/admin/ops"], "a refusal is an answer: the report is asked for once"
    clock = [0.0]
    asked.clear()
    with monkeypatch.context() as m:
        m.setattr(sw.time, "monotonic", lambda: clock[0])
        assert sw.read_sports(None, slow) == (None, True)
    assert [u for u, t in asked if t] == ["http://inside:10000/api/sports/admin/ops"], "a busy service is not asked for the same report twice"
    monkeypatch.setenv("SPORTS_API_BASE", "http://plain.example.test")
    ask()
    assert not any("plain" in u for u, _ in asked), "the key never goes over plain http outside the private network"


def test_the_key_never_follows_a_redirect_and_a_huge_answer_is_refused(monkeypatch):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    got = []

    class S(BaseHTTPRequestHandler):
        def do_GET(self):
            got.append((self.path, self.headers.get("Authorization")))
            if self.path == "/go":
                self.send_response(302)
                self.send_header("Location", "/elsewhere")
                self.end_headers()
                return
            import gzip
            raw = gzip.compress(b'{"x": 1}') if self.path == "/zip" else b'{"x": "' + b"y" * 5000 + b'"}'
            self.send_response(200)
            if self.path == "/zip":
                self.send_header("Content-Encoding", "gzip")
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *a):
            pass
    httpd = HTTPServer(("127.0.0.1", 0), S)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_port}"
    try:
        with pytest.raises(OSError):
            sw._http_json(base + "/go", "KEY", 5)
        assert got == [("/go", "Bearer KEY")]
        assert sw._http_json(base + "/zip", None, 5) == {"x": 1}
        monkeypatch.setattr(sw, "READ_MAX", 1000)
        with pytest.raises(ValueError):
            sw._http_json(base + "/big", None, 5)
    finally:
        httpd.shutdown()
        httpd.server_close()


# -------------------------------------------------------------------------------------------------------- what others and the owner see

def test_the_public_answer_holds_fixed_words_only(watch):
    def bad(f, now):
        breaker("web_errors")(f, now, T0)
        f["failing"] = "/api/secret?token=abc"
        breaker("slip_list")(f, now, T0 - 3 * H)
        breaker("lol_grades")(f, now, now - 2 * H - 30)
    watch.broken = bad
    watch.look(4)
    pub = sw.public(up_s=10.4, now=watch.now)
    assert set(pub) == {"on", "repairs", "looked_at", "look_age_s", "up_s", "state", "wrong", "watching"}
    assert {(w["id"], w["text"]) for w in pub["wrong"]} <= {(r.id, r.wrong) for r in sw.RULES} and pub["state"] == "wrong" and pub["up_s"] == 10
    assert {w["id"] for w in pub["wrong"]} == {"web_errors", "slip_list", "lol_grades"} and pub["look_age_s"] == LOOK
    assert "secret" not in json.dumps(pub) and "secret" in json.dumps(sw.status())


def test_the_page_says_what_the_record_says(watch):
    watch.look(2)
    good = page.page(sw.status(now=watch.now), watch.now).decode()
    assert "Everything members see is working" in good and "Nothing yet." in good and "<script" not in good and 'name="robots" content="noindex"' in good
    assert all(f"<div>{escape(r.name)}" in good for r in sw.RULES) and all(g in good for g in sw.GROUPS)
    assert "Repairs are on" in good and "SCOUT_SITE_WATCH=0" in good and "SCOUT_SITE_WATCH_REPAIR=0" in good
    watch.broken = lambda f, now: breaker("slip_list")(f, now, T0 - H)
    watch.look()
    doc = sw.status(now=watch.now)
    assert "You get a message if it lasts." in page.page(doc, watch.now).decode()
    watch.look()
    doc = sw.status(now=watch.now)
    told = page.page(doc, watch.now).decode()
    assert "1 thing is wrong" in told and "The ready-made slip list is old" in told and "You were told" in told
    doc["outside_look_at"] = sw._iso(watch.now - 2 * H)
    assert "goes out at the next look from GitHub" in page.page(doc, watch.now).decode(), "never says told before GitHub has read it"


def test_the_page_says_when_the_watch_itself_stands_still(watch):
    assert "No look yet" in page.page(sw.status(now=watch.now), watch.now).decode()
    watch.look()
    late = page.page(sw.status(now=watch.now + H), watch.now + H).decode()
    assert "The watch has not looked for 65 min" in late and "Everything members see is working" not in late


def test_the_page_escapes_everything(watch):
    watch.look()
    sw.note("repair", "x", "<img src=x onerror=alert(1)>", T0)
    doc = sw.status(now=watch.now)
    doc["rows"][0].update(note="<b>&\"'", name="<i>n")
    doc["last_error"] = "<u>e"
    html = page.page(doc, watch.now).decode()
    assert "<img" not in html and "<b>&\"" not in html and "<i>n" not in html and "<u>e" not in html and "&lt;img src=x" in html


# ------------------------------------------------------------------------------------------- memory, and a restart without a release

# the real one-minute samples of Dec 23 2026, 15:24 to 16:37 UTC, on 441ea939d: they swing by 700 MB because the site cleans up as it goes
REAL = [1291, 2084, 2118, 2489, 2671, 2693, 3762, 3347, 3012, 3316, 3442, 3487, 3219, 3194, 3222, 3280, 3191, 3204, 3300, 3480, 3435, 3489, 3606,
        3550, 3507, 3182, 3119, 3136, 3177, 3242, 3118, 3177, 3120, 3155, 3257, 3203, 3243, 3156, 3111, 3110, 3310, 3313, 3282, 3406, 3475, 3540,
        3512, 3608, 3638, 3610, 3469, 3580, 3583, 3626, 3690, 3795, 3710, 3859, 3964, 3879, 3923, 3574, 3534, 3510, 3490, 3474, 3537, 3492, 3371, 3494]


def test_memory_is_judged_by_ten_minutes_not_by_one_high_or_low_minute():
    level = lambda *mb, **k: sw.read_memory(memory(T0, *mb), T0, **k).level      # noqa: E731
    assert level(*[3650] * 11) == "look" and level(*[3652] * 11) == "wrong", "85% of 4,295 MB is 3,650.75"
    assert level(*[3436] * 11) == "good" and level(*[3437] * 11) == "look"
    assert level(*[3000] * 6, *[4200] * 4) == "good", "four high minutes are not ten"
    assert level(*[3900] * 5, 3100, *[3900] * 5) == "wrong", "one clean-up in between hides nothing"
    assert level(*[3500] * 11, was_wrong=True) == "wrong" and level(*[3400] * 11, was_wrong=True) == "good"
    assert level(*[4000] * 7) == "unknown", "just started"
    for doc in (None, {}, {"limit_mb": None, "samples": [(T0, 1)] * 12}, {"limit_mb": 4295, "samples": [(None, 1), (T0, None)] * 12}):
        assert sw.read_memory(doc, T0) == sw.UNKNOWN
    assert sw.read_memory(memory(T0 - 20 * M, *[4000] * 12), T0) == sw.UNKNOWN, "old samples say nothing about now"
    real = [sw.read_memory(memory(T0, *REAL[:k][-12:]), T0).level for k in range(1, len(REAL) + 1)]
    assert real.index("wrong") == 59 and set(real[:59]) == {"unknown", "good", "look"}, "told at 16:26, not in the 58 minutes before"


def test_high_memory_is_one_message_even_when_it_swings(watch):
    watch.look(2)
    for k in range(40):                                    # above, a little below, above ...
        watch.broken = lambda f, now, mb=3900 if k % 2 else 3550: f.update(memory=memory(now, *[mb] * 12))
        watch.look()
    assert [x[:2] for x in watch.told()] == [("wrong", "site_memory")]
    assert watch.told()[0][2] == T0 + 3 * LOOK, "told at the first look that sees the ten minutes"
    watch.broken = None
    watch.look(4)
    assert [x[0] for x in watch.told()] == ["wrong", "over"]


@pytest.fixture
def born(watch, monkeypatch):
    """born(commit): this process ends and a new one starts, as the real thread notes it."""
    def go(commit="aaa", at=None):
        sw.save()
        sw.reset()
        watch.up, watch.srv = 0, SimpleNamespace(STATS={"since": watch.now if at is None else at})
        monkeypatch.setenv("RENDER_GIT_COMMIT", commit)
        return sw.boot(watch.srv, watch.now + 5)
    return go


def test_a_release_or_the_first_start_is_no_news(watch, born):
    assert born("aaa") is False
    watch.look(12)
    assert born("bbb") is False and sw.boot(watch.srv, watch.now + 60) is False, "the same process twice is one start"
    watch.look(12)
    assert born("") is False and sw.state()["boot"]["commit"] == "bbb", "no release number: nothing is said, nothing is forgotten"
    assert watch.told() == [] and sw.state()["restarts"] == []


def test_a_restart_without_a_release_is_told_at_once_and_once(watch, born):
    born("aaa")
    watch.broken = lambda f, now: f.update(memory=memory(now, *[3600] * 12))
    watch.look(12)
    began, watch.broken = watch.now, None
    assert born("aaa") is True
    pub = sw.public(5, watch.now + 5)                      # before the first look of the new process
    assert pub["wrong"] == [{"id": "site_restarted", "text": "The site restarted without a release", "for_s": 0}]
    assert any("Memory at the last look before it: 84% of the limit" in e["text"] for e in sw.state()["log"] if e["kind"] == "restart")
    assert "84%" not in json.dumps(pub)
    for _ in range(3):                                     # it keeps restarting: still the same message
        watch.now += 10 * M
        assert born("aaa") is True
    watch.look(30)
    told = [x for x in watch.told() if x[1] == "site_restarted"]
    assert [k for k, _, _ in told] == ["wrong", "over"] and told[0][2] == began + 5
    assert began + 30 * M + H <= told[1][2] <= began + 30 * M + H + 4 * LOOK, "over once it has run for an hour"
    assert "4 in the last 24 hours" in sw.status(now=watch.now)["rows"][IDS.index("site_restarted")]["note"]
    watch.look(D // LOOK)
    assert born("bbb") is False and len(watch.told()) == 2


def test_the_page_shows_a_restart(watch, born):
    born("aaa")
    watch.look()
    born("aaa")
    html = page.page(sw.status(now=watch.now + 60), watch.now + 60).decode()
    assert "The site restarted without a release" in html and 'class="restart"' in html and "<small>Restart</small>" in html


def test_the_thread_notes_its_start_before_it_waits(monkeypatch):
    done = []
    monkeypatch.setattr(sw, "boot", lambda srv: done.append(srv) or 1 / 0)

    def ready():
        raise SystemExit
    with pytest.raises(SystemExit):
        sw.forever("srv", ready)
    assert done == ["srv"], "noted first, and a failure there stops nothing"


def test_off_notes_no_start(monkeypatch, born, tmp_path):
    monkeypatch.setenv(sw.FLAG, "0")
    monkeypatch.setenv("RENDER_GIT_COMMIT", "aaa")
    assert sw.boot(SimpleNamespace(STATS={"since": T0})) is False and not sw.path().exists()


def test_the_memory_numbers_are_the_ones_the_site_reports(monkeypatch):
    """The real sample() feeds the row: a renamed field would turn it to "not read" without a sound."""
    import collections

    import membudget
    monkeypatch.setattr(membudget, "processes", dict)
    for held, level in ((3900.0, "wrong"), (3000.0, "good")):        # the total is always near the limit: files the system keeps at hand
        monkeypatch.setattr(membudget, "HISTORY", collections.deque(maxlen=1440))
        monkeypatch.setattr(membudget, "process_memory", lambda: {"container_anon_mb": held, "container_mb": 4290.0, "container_limit_mb": 4295.0})
        for _ in range(20):
            membudget.sample()
        got = sw._memory()
        assert len(got["samples"]) == 12 and sw.read_memory(got, time.time()).level == level


def test_nothing_that_tidies_the_disk_touches_the_record(tmp_path):
    """The site's own clean-ups, for real, in a process of their own, over a data folder with both files made to look a year old."""
    code = """
import os, sys, time
from pathlib import Path
import site_watch as sw
sw.note("repair", "x", "kept"); assert sw.save()
mine = [sw.path(), sw.log_path()]
old = time.time() - 400 * 86400
junk = [Path(os.environ["CS2_DATA_DIR"]) / ".cache" / n for n in ("a.tmp", "b.json.gz")]
junk[0].parent.mkdir(parents=True, exist_ok=True)
for p in junk: p.write_bytes(b"x")
for p in mine + junk: os.utime(p, (old, old))
before = [p.read_bytes() for p in mine]
import bo3, cs2_scout, esports_backup, img_cache, kvstore, ml_store, storage_ops
cs2_scout.prune_misc(0); bo3.prune(); kvstore.migrate(); storage_ops._remove_stale_tmp(); ml_store._remove_stale_tmp()
esports_backup._sweep_leftovers(); img_cache.prune(0, 0)
assert not junk[0].exists(), "the clean-ups did run"
assert [p.read_bytes() for p in mine] == before
sw.reset(); assert sw.state()["log"][0]["text"] == "kept"
print("KEPT")
"""
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, cwd=os.path.dirname(sw.__file__),
                       env={**os.environ, "CS2_DATA_DIR": str(tmp_path / "disk")})
    assert r.stdout.strip().endswith("KEPT"), r.stderr[-800:]


# ------------------------------------------------------------------------------------------------------------------- the real server

from tests.test_workspace_api import ADMIN, call, env  # noqa: E402,F401


def raw(fx, path, headers=None):
    import http.client
    c = http.client.HTTPConnection("127.0.0.1", fx.port, timeout=30)
    c.request("GET", path, headers=headers or {})
    r = c.getresponse()
    body = r.read()
    c.close()
    return r, body


def test_routes_on_the_real_server(env, monkeypatch):      # noqa: F811
    r, body = raw(env, "/health/watch")
    doc = json.loads(body)
    assert r.status == 200 and doc["on"] is True and doc["state"] == "ok" and doc["look_age_s"] is None and r.getheader("Cache-Control") == "no-store"
    assert sw._MEM["outside_at"] is None
    raw(env, "/health/watch?from=outside")
    assert sw._MEM["outside_at"], "the look from GitHub is noted"
    for path in ("/admin/watch", "/admin/watch.json"):
        for key in (None, {"X-Admin-Token": "wrong"}):
            r, body = raw(env, path, key)
            assert r.status != 200 and b"site_checks" not in body and b"Site watch" not in body
    r, body = raw(env, "/admin/watch", {"X-Admin-Token": ADMIN})
    assert r.status == 200 and b"<h1>Site watch</h1>" in body and "text/html" in r.getheader("Content-Type") and r.getheader("Cache-Control") == "no-store"
    r, body = raw(env, "/admin/watch.json", {"X-Admin-Token": ADMIN})
    assert r.status == 200 and [x["id"] for x in json.loads(body)["rows"]] == IDS
    monkeypatch.setenv(sw.FLAG, "0")
    assert json.loads(raw(env, "/health/watch")[1]) == {"on": False}
    assert set(json.loads(raw(env, "/health")[1])) == {"ok", "commit", "preload", "warm_start"}, "the health check Render reads is as it was"


def test_seven_hundred_at_once_read_memory_only(env, monkeypatch):       # noqa: F811
    from concurrent.futures import ThreadPoolExecutor
    raw(env, "/health/watch")
    reads = []
    monkeypatch.setattr(sw, "state", lambda: reads.append(1))
    monkeypatch.setattr(sw, "path", lambda: reads.append(1))
    with sw._LOCK:                                         # a look is writing its record right now: nobody waits for it
        with ThreadPoolExecutor(100) as ex:
            got = list(ex.map(lambda _: raw(env, "/health/watch")[0].status, range(700)))
    assert got == [200] * 700 and reads == []


def test_the_server_starts_the_watch_and_never_dies_of_it():
    import ast
    from pathlib import Path
    src = (Path(sw.__file__).parent / "server.py").read_text(encoding="utf-8")
    main = [n for n in ast.parse(src).body if isinstance(n, ast.If) and "__main__" in ast.unparse(n.test)]
    hook = [n for m in main for n in m.body if isinstance(n, ast.Try) and "site_watch" in ast.unparse(n)]
    assert len(hook) == 1 and "Exception" in ast.unparse(hook[0].handlers[0].type) and "WARM_START" in ast.unparse(hook[0])


def boards_read(monkeypatch, **state):
    """The two CS2 boards as the server's own loop leaves them: read before the first look."""
    import server
    monkeypatch.setenv("SCOUT_STORAGE_RUNWAY", "0")       # it would save its sample file beside the code here
    monkeypatch.setitem(server._OPS, "out", None)
    monkeypatch.setitem(sw._MEM, "checks_next", 0.0)
    for module, name in ((server.underdog, "_BOARD"), (server.prizepicks, "_S")):
        monkeypatch.setattr(module, name, {**getattr(module, name), "tried": time.time(), **state})
    return server


def test_a_feed_that_asked_us_to_wait_is_left_alone(monkeypatch, nobody_outside):
    """The lines are six hours old, the last try was five minutes ago and the provider asked for ten: a look asks nobody."""
    now = time.time()
    for _ in range(3):
        server = boards_read(monkeypatch, at=now - 6 * H, tried=now - 5 * M, fails=4, retry_after=600.0)
        assert sw.look(server)["cs2_underdog"].level == "wrong"
    time.sleep(.2)
    assert nobody_outside == []
    sw.look(boards_read(monkeypatch, at=now - 6 * H, tried=now - 6 * H, fails=0, retry_after=0.0))
    for _ in range(100):                                 # and this test would see it: a board that is due by its own clock reads itself
        if nobody_outside:
            break
        time.sleep(.05)
    assert nobody_outside


def test_what_the_watch_uses_on_the_server_is_really_there(monkeypatch, nobody_outside):
    """These are read by name with a fallback: a renamed one would switch a repair or a row off without a sound."""
    import inspect

    import book_providers
    import dota_forecast_worker
    import potd
    import self_audit
    import workspace_alerts
    import workspace_sports
    server = boards_read(monkeypatch)
    assert all(hasattr(server, k) for k in Site.ALLOWED) and not inspect.signature(server.settle_pass).parameters
    assert {"since", "requests", "errors_5xx"} <= set(server.STATS)
    assert {"proc", "started_at"} <= set(server.LOL_SUP) & set(dota_forecast_worker.SUP) and callable(dota_forecast_worker.cap.journal_dir)
    assert all(v is not None for v in sw._site_jobs().values()) and "checked_at=" in inspect.getsource(workspace_alerts) and "last_at" in potd.STATUS
    assert callable(book_providers.health) and "last_run_at" in inspect.getsource(self_audit.status)
    assert callable(workspace_sports.internal_base) and callable(workspace_sports.admin_token)
    seen = sw.look(server)                               # one whole look at the real server module, with nothing running behind it
    time.sleep(.2)
    assert set(seen) == set(IDS) and seen["site_checks"].level == "good" and nobody_outside == []


def test_every_name_the_watch_reads_is_one_the_site_really_reports(monkeypatch):
    """The real ops_checks(): a stage that is renamed there turns a row to "not read" for good, so it has to fail here."""
    from datetime import datetime, timezone
    doc = boards_read(monkeypatch).ops_checks(now=datetime.now(timezone.utc))
    import ops_freshness
    dota = ops_freshness.dota_checks(True, {}, True, {}, True, time.time(), time.time())       # needs its worker, which no test has
    real = {*doc["checks"], *dota}
    names = {*sw.STAGE.values(), *(s for g in sw.STAGES.values() for s in g), "odds_polymarket", "odds_kalshi", "odds_thunderpick", "grading_backlog", "hltv_db",
             "settlement_lag"}
    assert names <= real, names - real
    seen = sw.read_checks(doc, {}, time.time(), 5 * H)
    assert set(seen) == {*sw.SITE_ROWS, "site_checks"}
