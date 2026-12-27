"""sw-1 (Dec 23 2026): the watch inside the site (site_watch.py). A clock moved by hand, no network, no waiting.

facts() is one healthy look at both services. OLD makes exactly one thing old, BROKEN breaks one thing that has no age; together they
must cover every row of RULES, so a new row without a test fails here. The course of a problem runs through the real look().
Also: what survives a restart, what is never taken for good or bad, the limits of every repair, and that the watch cannot make
things worse (a read that hangs, a read that raises, a full disk, the off switches). The half on GitHub: test_site_watch_outside_1223.py."""
import json
import os
import re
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
T0 = 1_790_000_000                           # long ago: the record drops times that the real clock has not reached yet
LOOK = sw.LOOK_S
IDS = [r.id for r in sw.RULES]
JOBS = {"books": 60, "ingest-nba": 300, "ingest-nfl": 600, "ingest-kalshi": 3600, "model-forward": 1800, "settle": 900, "picks-settle": 900,
        "slips-settle": 900, "results-public": 1800, "soccer-quotes": 45, "tennis-quotes": 180, "new-sports-member": 60, "new-sports-import": 60, "new-sports-shadow": 300,
        "archive-verify": 86400, "archive": 21600, "prebuilt": 600}


def facts(now, up_s=5 * H):
    """One look at two healthy services."""
    ago = lambda s=30: sw._iso(now - s)      # noqa: E731
    checks = {s: {"state": "ok", "age_s": 30, "warn_s": 3600} for s in (*sw.STAGE.values(), *(s for g in sw.STAGES.values() for s in g))}
    for feed in ("feed_underdog", "feed_prizepicks"):
        checks[feed]["lines"] = 200
    checks.update(odds_polymarket={"state": "ok", "age_s": 30}, odds_kalshi={"state": "ok", "age_s": 30}, odds_thunderpick={"state": "ok", "upstream_age_s": 30},
                  hltv_headshots={"state": "ok", "waiting": 0, "look": 3, "wrong": 10},
                  grading_backlog={"state": "ok", "listed": 20, "graded": 19, "oldest_grade_age_s": 600}, hltv_db={"state": "ok", "latest_match_day_age_d": 1},
                  settlement_lag={"state": "ok", "open_after_8h": 0, "unresolved": 0}, storage_runway={"state": "ok"})
    n = (now - T0) * 2 + 1000
    ops = {
        "scheduler": {"jobs": {k: {"enabled": True, "every_s": e, "last_ok_at": now - 30} for k, e in JOBS.items()}}, "scheduler_alive": True,
        "service": {"uptime_s": up_s, "requests": n, "errors_5xx": 0, "rejected_busy": 0},
        "restarts": [{"at": ago(30 * H), "commit": "aaa", "previous_exit": "x"}, {"at": ago(9 * H), "commit": "bbb", "previous_exit": "x"}],
        "board_builds": {lg: {"counts": {"events": 9, "markets": 900, "offers": 9000}, "freshness": {
            "snapshot": {"age_s": 300}, "source": {bk: {"age_s": 400, "offers": 300} for bk in sw.PICKEM}}} for lg in sw.LEAGUES},
        "forward_leagues": {lg: {"ok_at": ago()} for lg in sw.LEAGUES}, "expansion_learning": {s: {"enabled": True, "forecasts_age_s": 60} for s in ("soccer", "tennis")},
        "new_sports_capture": [{"platform": bk, "sport": s, "age_s": 40} for bk in sw.PICKEM for s in ("nhl", "cbb", "cfb", "wnba", "mlb", "valorant", "cod")],
        "prebuilt": {"snapshots": {"slips_pool": {"age_s": 700}}}, "grades_daily": {"last_run_at": ago(5 * H)}, "settle_stages": {"at": ago()},
        "results_stages": {"last_ok": {"started_at": ago()}},
        "kalshi_pacing": {"props": {"sports": {lg: {"last_series_ok": now - 60} for lg in sw.LEAGUES}}},
        "ingest_sources": {lg: {k: {"inserted": 1, "at": ago(400)} for k in ("prizepicks", "underdog", "injuries", "polymarket")} for lg in sw.LEAGUES},
        "feeds": {"books_worker": {"lease": {"expires_in_s": 200}, "providers": {
            k: {"last_ok_by_league": {lg: ago() for lg in sw.LEAGUES}, "blocked": False, "cooldown_until": None} for k in sw.SPORTSBOOKS}},
            "platforms": {"polymarket": {"age_min": 2}}, "disk": {"used_pct": 36.3}, "data_mb": {"canonical": 17800, "model": 17300, "books": 9100},
            "store_cap": {"cap_mb": 118226}},
        "storage_runway": {"stores": {"data_dir": {"state": "ok", "days_left": 50.8}, "disk": {"state": "ok", "days_left": 79}}},
        "expansion_storage": {s: {"state": "ok", "side_stores": {"quotes": {"live_mb": 238, "hard_mb": 512, "cap_mb": 250, "full": False}}} for s in ("soccer", "tennis")}}
    ops["scheduler"]["jobs"]["new-sports-import"]["delivery"] = {"at": now, "pending": 0, "oldest_at": None, "unread": False}
    return {"up_s": up_s, "checks": {"checks": checks, "at": sw._iso(now)}, "checks_new": True, "sports": True, "ops": ops, "sports_up": True,
            "coverage": {s: {"state": "read", "at": now, "index_checked": True, "counts": {"listed": 100, "history_ready": 100},
                             "source_times": {bk: now - 60 for bk in sw.PICKEM}} for s in sw.member_coverage.SPORTS},
            "map_coverage": {"level": "good", "at": now, "archive": {"level": "good"}},
            "apps": [{"id": k, "enabled": True, "last_ok": ago(), "state": "ok"} for k in sw.OTHER_APPS],
            "jobs": {"member_alerts": (True, now - 30), "potd": (True, now - 30)},
            "counts": {k: {"since": 1, "requests": n, "errors": 0} for k in ("site", "sports", "pace")},
            "failing": "", "audit": {"on": True, "at": ago(600), "held": 2, "unread": [[], []]}, "reports": (0, None), "memory": memory(now, *[1700] * 12),
            "pulses": pulses(now, *[.02] * 5), "people": {"all": 40, "away": 2}}


def pulses(now, *took):
    """The smallest answer once a minute, the newest just now: how many seconds each took."""
    return [(now - 60 * k, s) for k, s in enumerate(reversed(took))]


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
    "self_check": lambda f, now, age: f["audit"].update(at=now - age),
    **{f"app_{k}": (lambda f, now, age, k=k: [r.update(last_ok=now - age) for r in f["apps"] if r["id"] == k]) for k in sw.OTHER_APPS},
    **{f"{lg}_board": _board_old(lg) for lg in sw.LEAGUES},
    **{f"{lg}_{bk}": _pickem_old(lg, bk) for lg in sw.LEAGUES for bk in sw.PICKEM},
    **{f"{lg}_grades": _forward_old(lg) for lg in sw.LEAGUES},
    **{f"kalshi_{lg}": (lambda f, now, age, lg=lg: f["ops"]["kalshi_pacing"]["props"]["sports"][lg].update(last_series_ok=now - age)) for lg in sw.LEAGUES},
    **{f"newer_{bk}": _capture_old(bk) for bk in sw.PICKEM},
    **{f"{s}_grades": (lambda f, now, age, s=s: f["ops"]["expansion_learning"][s].update(forecasts_age_s=age)) for s in ("soccer", "tennis")},
    "soccer_lines": _jobs_old("soccer-quotes"), "tennis_lines": _jobs_old("tennis-quotes"), "newer_boards": _jobs_old("new-sports-member"),
    "newer_delivery": _jobs_old("new-sports-import"), "newer_grades": _jobs_old("new-sports-shadow"), "sports_slips": _jobs_old("picks-settle", "slips-settle"),
    "slip_list": lambda f, now, age: f["ops"]["prebuilt"]["snapshots"]["slips_pool"].update(age_s=age),
    "books_all": _book_old(*sw.SPORTSBOOKS), **{f"book_{k}": _book_old(k) for k in sw.SPORTSBOOKS},
    **{k: (lambda f, now, age, k=k: [x[k].update(at=sw._iso(now - age)) for x in f["ops"]["ingest_sources"].values()]) for k in ("injuries", "polymarket")},
    "daily_check": lambda f, now, age: f["ops"]["grades_daily"].update(last_run_at=sw._iso(now - age)),
    "sports_results": _saved_old(lambda o: o["settle_stages"], "at", "settle"),
    "results_page": _saved_old(lambda o: o["results_stages"]["last_ok"], "started_at", "results-public"),
}
# these carry their clock in the record itself, so they have tests of their own further down
OWN_CLOCK = {"site_checks", "sports_checks", "outside_look"}
EVENTS = {"site_restarted", "sports_restarted"}                  # something that happened, not a state: tests of their own too
MEMORY = {"old_picks"}                       # wrong only next to what the record remembers: the same


def _late_stage(name):
    return lambda f, now: stage(f, name).update(age_s=99 * D)


def _jobs_late(n):
    return lambda f, now, since=T0 - 3 * D: [job(f, k).update(last_ok_at=since) for k in ("ingest-nba", "ingest-nfl", "archive-verify", "prebuilt", "books", "settle")[:n]]


def _errors(service, bad):
    return lambda f, now: f["counts"][service].update(errors=(now - T0) // LOOK * bad)


BROKEN = {                                   # row id -> (how it becomes "look" or None, how it becomes "wrong" or None)
    **{f"coverage_{sport}": (lambda f, now, s=sport: f["coverage"][s]["counts"].update(no_games=1),
                             lambda f, now, s=sport: f["coverage"][s]["counts"].update(missing=1))
       for sport in sw.member_coverage.SPORTS},
    "cs2_map_data": (lambda f, now: f["map_coverage"].update(level="look"), lambda f, now: f["map_coverage"].update(level="wrong")),
    "cs2_map_source": (lambda f, now: f["map_coverage"]["archive"].update(level="look"),
                       lambda f, now: f["map_coverage"]["archive"].update(level="wrong")),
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
    "cs2_headshots": (lambda f, now: stage(f, "hltv_headshots").update(waiting=3), lambda f, now: stage(f, "hltv_headshots").update(waiting=10)),
    "hltv_pages": (_late_stage("hltv_collector_mapstats"), None), "dota_pages": (_late_stage("dota_collector_series"), None),
    "site_slow": (lambda f, now: f.update(pulses=pulses(now, *[2.5] * 5)), lambda f, now: f.update(pulses=pulses(now, *[9] * 5))),
    "web_refused": (lambda f, now: f.update(people={"all": 40, "away": 18}), lambda f, now: f.update(people={"all": 40, "away": 38})),
    "site_memory": (lambda f, now: f.update(memory=memory(now, *[3500] * 12)), lambda f, now: f.update(memory=memory(now, *[3700] * 12))),
    "reported_review": (None, lambda f, now: f.update(reports=(1, now - 60))),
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
        return [(e["kind"], e["id"], e["t"]) for e in sw.state()["log"] if e.get("kind") in ("wrong", "over", "refused", "off")]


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
    assert set(OLD) | set(BROKEN) | OWN_CLOCK | EVENTS | MEMORY == set(IDS) and EVENTS == {r.id for r in sw.RULES if r.once} and len(set(IDS)) == len(IDS)
    for r in sw.RULES:
        assert r.group in sw.GROUPS and r.name, r.id
        assert r.look_s is None or r.wrong_s is None or r.look_s < r.wrong_s, r.id
        assert not r.wrong or (r.wrong[0].isupper() and r.wrong[-1] not in ".!" and len(r.wrong) < 100), r.id
        assert r.wrong_s is None or r.wrong, f"{r.id}: a second limit without a sentence tells nobody"
        assert r.wait_s >= 4 * M or r.id in {"site_memory", "site_slow", *EVENTS}, f"{r.id}: told only when it lasts for more than a few minutes"
    assert sw.MEM_WINDOW_S == 10 * M and sw.PACE_KEEP_S >= 5 * M, "the minutes of these two are in their readings"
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
            state["mem"]["served"] = [T0, 40]               # people who were served up to the look before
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
    assert [w["id"] for w in sw.public(now=watch.now)["wrong"]] == [sw.OUTSIDE.get(rid, rid)]
    fixed, watch.broken = watch.now, None
    watch.look(20)
    got = [x for x in watch.told() if x[1] == rid]
    assert [k for k, _, _ in got] == ["wrong", "over"] and fixed + sw.CLEAR_S[0] <= got[1][2] <= fixed + sw.CLEAR_S[0] + LOOK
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


def swinging(watch, rid, bad, good, hours):
    """This row is wrong for `bad` seconds, then fine for `good` seconds, over and over."""
    t0 = watch.now
    watch.broken = lambda f, now: (now - t0) % (bad + good) < bad and breaker(rid)(f, now, now - sw.BY_ID[rid].wrong_s - 60)
    watch.look(int(hours * H // LOOK))
    watch.broken = None


@pytest.mark.parametrize("bad, good, most", [(H, 140 * M, 3), (15 * M, 15 * M, 2), (20 * M, 40 * M, 2), (H, 5 * H, 4)])
def test_a_row_that_swings_around_its_limit_is_a_few_messages_and_not_fifty(watch, bad, good, most):
    """Dec 23's review: a board that is slow every three hours was seven messages a day. Each time it comes back it has to be fine longer."""
    swinging(watch, "nba_board", bad, good, 24)
    kinds = [k for k, i, _ in watch.told() if i == "nba_board"]
    assert 1 <= kinds.count("wrong") <= most and kinds == (["wrong", "over"] * most)[:len(kinds)]
    watch.look(4 * H // LOOK)
    assert watch.told()[-1][0] == "over" and sw.state()["open"] == {}
    watch.look(D // LOOK)
    swinging(watch, "nba_board", H, 23 * H, 1)
    watch.look(3)
    assert watch.told()[-1][0] == "over", "a day later it is news like any other: over after three good looks"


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
    f["audit"] = {"on": False, "at": None}
    seen = judged(f)
    assert not [k for k, s in seen.items() if s.level == "wrong"]
    assert {seen[k].level for k in (*sw.STAGE, *(f"app_{k}" for k in sw.OTHER_APPS), "member_alerts", "potd", "self_check", "soccer_lines", "books_all",
                                    "kalshi_nba", "nba_prizepicks", "nfl_underdog", "book_fanduel", "sports_slips")} == {"off"}


def test_a_provider_that_refuses_us_is_never_waited_for(watch):
    def refused(f, now):
        for r in f["apps"]:
            if r["id"] in ("dabble", "epick"):
                r.update(state="refused", last_ok=sw._iso(T0 - 12 * D))
        f["ops"]["feeds"]["books_worker"]["providers"]["hardrockbet"].update(blocked=True, last_ok_by_league={"nba": sw._iso(T0 - 2 * D)})
    watch.broken = refused
    seen = watch.look(D // LOOK)
    assert {seen[k].level for k in ("app_dabble", "app_epick", "book_hardrockbet")} == {"refused"} and watch.told() == []
    assert sw.public(now=watch.now)["ended"] == {}, "nobody was told anything, so there is nothing to close and nothing to show to strangers"


def test_a_pause_after_a_fault_is_not_a_refusal():
    f = facts(T0)
    f["apps"][0].update(state="backoff", last_status=503, last_ok=sw._iso(T0 - 2 * D))
    f["apps"][1].update(state="backoff", last_status=429, last_ok=sw._iso(T0 - 2 * D))
    seen = judged(f)
    assert seen["app_sleeper"].level == "wrong" and seen["app_splash"].level == "refused"


# ------------------------------------------------------------------------------------------ how a problem the owner knows about may end

def test_a_refusal_closes_it_in_those_words_and_never_as_over(watch):
    """Dec 23's review: Sleeper and FanDuel were told as "Over" although nobody could read them any more."""
    def refuses(f, now):
        for r in f["apps"]:
            if r["id"] == "sleeper":
                r.update(state="refused", last_status=403, last_ok=sw._iso(T0))
        p = f["ops"]["feeds"]["books_worker"]["providers"]["fanduel"]
        p.update(blocked=now > T0 + 5 * H, last_ok_by_league={lg: sw._iso(T0) for lg in sw.LEAGUES})
    watch.broken = refuses
    watch.look(30 * H // LOOK)
    assert sorted((i, k) for k, i, _ in watch.told()) == [("app_sleeper", "refused"), ("app_sleeper", "wrong"), ("book_fanduel", "refused"), ("book_fanduel", "wrong")]
    said = [e["text"] for e in sw.state()["log"] if e["kind"] == "refused"]
    assert set(said) == {"Sleeper refuses our reads, so its lines are not shown.", "FanDuel refuses our reads, so its prices are not shown."}
    pub = sw.public(now=watch.now)
    assert pub["wrong"] == [] and pub["ended"] == {"app_sleeper": "refused", "book_fanduel": "refused"}
    restart(watch)
    assert sw.public(now=watch.now)["ended"] == pub["ended"], "GitHub may come later than the next release"
    watch.broken = None
    watch.look()
    assert sw.public(now=watch.now)["ended"] == {}, "it is read again: from here on it is really over"


def test_a_part_that_is_missing_from_the_report_ends_nothing(watch):
    """Dec 23's review: a league without a report, and an empty list of jobs, closed what the owner had been told as "over"."""
    since = T0 - 5 * H

    def stopped(f, now):
        for rid in ("nba_board", "soccer_lines", "sports_slips", "kalshi_nba", "book_fanduel"):
            OLD[rid](f, now, now - since)
    watch.broken = stopped
    watch.look(20)
    open_ = {"nba_board", "soccer_lines", "sports_slips", "kalshi_nba", "book_fanduel"}
    assert {i for k, i, _ in watch.told()} == open_

    def gone(f, now):
        f["ops"]["board_builds"] = {"nba": None, "nfl": None} if now % (2 * LOOK) else {}
        f["ops"]["scheduler"]["jobs"] = {}
        f["ops"]["kalshi_pacing"] = f["ops"]["feeds"]["books_worker"] = None
    watch.broken = gone
    seen = watch.look(5 * H // LOOK)
    assert {k for k, _, _ in watch.told()} == {"wrong"} and open_ <= set(sw.state()["open"])
    assert {seen[k].level for k in open_ - {"nba_board"}} == {"unknown"} and seen["jobs_behind"].level == "unknown"
    assert seen["nba_board"].level == seen["nfl_board"].level == "wrong", "the board we knew goes on getting older"
    assert seen["nfl_board"].age_s > 4 * H


def test_a_row_that_only_falls_silent_stays_open_for_a_day(watch):
    def late(f, now):
        OLD["nba_underdog"](f, now, now - T0 + 3 * H)
    watch.broken = late
    watch.look(3)

    def silent(f, now):
        f["ops"]["board_builds"]["nba"]["counts"].update(events=2, markets=40)      # a few lines of others: too few to say that its list was cut off
        del f["ops"]["board_builds"]["nba"]["freshness"]["source"]["underdog"]
    watch.broken, at = silent, watch.now
    assert watch.look(D // LOOK - 1)["nba_underdog"] == sw.Seen("off", None, "No lines listed")
    assert [k for k, _, _ in watch.told()] == ["wrong"], "nothing is listed: that is not the same as fine"
    watch.look(3)
    assert [k for k, _, _ in watch.told()] == ["wrong", "off"] and watch.told()[1][2] - at >= D
    assert sw.public(now=watch.now)["ended"] == {"nba_underdog": "off"}
    assert "NBA lines from Underdog: nothing is listed any more, so it is not watched" in sw.state()["log"][-1]["text"]


def test_switched_off_or_no_games_left_is_over(watch):
    watch.broken = lambda f, now: (OLD["app_sleeper"](f, now, now - T0 + 5 * H), OLD["nfl_prizepicks"](f, now, now - T0 + 5 * H))
    watch.look(3)
    assert {(k, i) for k, i, _ in watch.told()} == {("wrong", "app_sleeper"), ("wrong", "nfl_prizepicks")}

    def off(f, now):
        f["apps"][0].update(enabled=False)
        f["ops"]["board_builds"]["nfl"]["counts"].update(events=0, offers=0)
    watch.broken = lambda f, now: (f["ops"]["board_builds"]["nfl"]["counts"].update(events=2), OLD["nfl_prizepicks"](f, now, 5 * H))
    watch.look()                             # the last games of the season ...
    watch.broken = off
    watch.look(4)
    assert {(k, i) for k, i, _ in watch.told()[2:]} == {("over", "app_sleeper"), ("over", "nfl_prizepicks")}


def test_no_games_is_not_a_problem():
    f = facts(T0)
    f["ops"]["board_builds"]["nfl"]["counts"].update(events=0, offers=0)
    f["ops"]["board_builds"]["nfl"]["freshness"]["source"] = {}
    _book_old("fanduel")(f, T0, 0)
    f["ops"]["feeds"]["books_worker"]["providers"]["fanduel"]["last_ok_by_league"]["nfl"] = sw._iso(T0 - 5 * D)
    seen = judged(f)
    assert seen["nfl_board"].level == "good" and seen["nfl_prizepicks"].level == "off" and seen["kalshi_nfl"].level == "off"
    assert seen["book_fanduel"].level == "good", "a league without games does not make a book old"


def test_a_kalshi_price_counts_when_the_latest_series_read_is_old():
    """A recent player price can coexist with a 13-hour-old market series read."""
    f = facts(T0)
    p = f["ops"]["kalshi_pacing"]["props"]["sports"]
    p["nfl"].update(last_series_ok=T0 - 13 * H, last_player_price=T0 - 79 * 60)
    p["nba"].update(last_series_ok=T0 - 60, last_player_price=T0 - 26 * H)
    seen = judged(f)
    assert seen["kalshi_nfl"] == sw.Seen("look", 79 * 60, "Latest successful market series read was 13 h ago") and seen["kalshi_nba"].level == "good"
    p["nfl"].update(last_player_price=T0 - 6 * H - 60)
    assert judged(f)["kalshi_nfl"].level == "wrong" and judged(f)["kalshi_nfl"].age_s == 6 * H + 60
    p["nfl"].update(last_series_ok=None, last_player_price=T0 - 60)
    assert judged(f)["kalshi_nfl"] == sw.Seen("look", 60, "No successful market series read recorded")
    p["nfl"].update(last_player_price=None)
    assert judged(f)["kalshi_nfl"].level == "unknown"


def test_kalshi_incomplete_coverage_never_erases_a_real_price_or_an_outage():
    f = facts(T0)
    p = f["ops"]["kalshi_pacing"]["props"]["sports"]["nfl"]
    p.update(last_series_ok=T0 - 30, series_6h=dict(at=T0, read=2, expected=10))
    assert judged(f)["kalshi_nfl"] == sw.Seen("look", 30, "2 of 10 market series refreshed in the past 6 hours")
    for bad in (dict(read=10), dict(read=True), dict(expected=100), dict(at=T0 - H)):
        p["series_6h"] = dict({"at": T0, "read": 2, "expected": 10}, **bad)
        assert judged(f)["kalshi_nfl"].level == "good"
    p.update(last_series_ok=T0 - 7 * H, series_6h=dict(at=T0, read=0, expected=10))
    assert judged(f)["kalshi_nfl"].level == "wrong"
    f["ops"]["scheduler"]["jobs"]["ingest-kalshi"]["enabled"] = False
    assert judged(f)["kalshi_nfl"].level == "off"


def test_a_source_that_one_league_does_not_get_is_seen(watch):
    """Dec 23, 13:45Z to 21:20Z: the NBA pass ended half way, so no Polymarket and no injury report for it, and the NFL's kept the rows green."""
    watch.look(2)
    at = watch.now

    def half(f, now):
        for k in ("injuries", "polymarket"):
            f["ops"]["ingest_sources"]["nba"][k].update(at=sw._iso(at))
    watch.broken = half
    seen = watch.look(5 * H // LOOK)
    assert {(seen[k].level, seen[k].note) for k in ("injuries", "polymarket")} == {("look", "Oldest: NBA")} and watch.told() == []
    watch.look(H // LOOK + 4)
    assert [(k, i) for k, i, _ in watch.told()] == [("wrong", "injuries")], "Polymarket is on the page only"
    watch.broken = None
    watch.look(4)
    assert [k for k, _, _ in watch.told()] == ["wrong", "over"]


def test_a_source_whose_every_try_fails_gets_older(watch):
    def failing(f, now):
        f["ops"]["ingest_sources"]["nfl"]["injuries"] = {"ok": False, "error": "HTTP 403", "at": sw._iso(now - 60)}
    watch.look(2)
    watch.broken = failing
    assert watch.look(2 * H // LOOK - 2)["injuries"].level == "good" and watch.look(3)["injuries"].level == "look"
    seen = watch.look(4 * H // LOOK + 1)
    assert (seen["injuries"].level, seen["injuries"].note) == ("wrong", "Oldest: NFL")
    fresh = {}                                              # a record that knows of no good try counts from the first one it sees
    f = facts(T0)
    failing(f, T0)
    assert sw.read_sports_doc(f["ops"], fresh, T0, True)["injuries"].age_s == 400 and fresh["reads"]["nfl_injuries"] == T0 - 60
    failing(f, T0 + 3 * H)
    assert fresh["reads"]["nfl_injuries"] == T0 - 60 and sw.read_sports_doc(f["ops"], fresh, T0 + 3 * H, True)["injuries"].age_s == 3 * H + 400


def test_without_the_collectors_own_notes_nothing_is_said_to_be_fine():
    f = facts(T0)
    f["ops"]["ingest_sources"] = {}
    f["ops"]["feeds"]["platforms"]["polymarket"].update(age_min=130)
    assert judged(f)["injuries"].level == "unknown" and judged(f)["polymarket"].level == "look", "Polymarket has a stamp of its own"
    f = facts(T0)                                           # the switch SPORTS_INGEST_ISOLATE=0: the notes stay as they were, the reads go on
    for x in f["ops"]["ingest_sources"].values():
        [r.update(at=sw._iso(T0 - 9 * H)) for r in x.values()]
    assert (judged(f)["injuries"].level, judged(f)["polymarket"].level) == ("unknown", "good")
    [job(f, f"ingest-{lg}").update(last_ok_at=sw._iso(T0 - 9 * H)) for lg in sw.LEAGUES]
    assert judged(f)["injuries"].level == "wrong", "the collector has not ended well since either"
    [job(f, f"ingest-{lg}").update(last_ok_at=None) for lg in sw.LEAGUES]
    assert judged(f)["injuries"].level == "wrong", "nor since the service started again"
    f = facts(T0)
    job(f, "ingest-nba").update(enabled=False)
    f["ops"]["ingest_sources"]["nba"]["injuries"].update(at=sw._iso(T0 - 3 * D))
    assert judged(f)["injuries"].level == "good", "what is switched off is not waited for"
    job(f, "ingest-nfl").update(enabled=False)
    assert judged(f)["injuries"] == sw.SWITCHED_OFF


# ------------------------------------------------------------------------------------------------------------------------ empty boards

def listed(lg, events, lines, sources=("prizepicks", "underdog"), offers=None):
    """A freshly built board: games, the player lines on it, the apps that have some."""
    def go(f, now):
        b = f["ops"]["board_builds"][lg]
        b["counts"].update(events=events, markets=lines, offers=lines * 10 if offers is None else offers)
        b["freshness"]["source"] = {k: v for k, v in b["freshness"]["source"].items() if k in sources}
    return go


def tip_off(watch):
    """02:00 UTC: an hour in which the last games of a day begin. The clock of these tests starts at 14:13."""
    watch.now += (2 * H - watch.now % D) % D


def test_a_board_that_empties_in_one_step_is_wrong_and_one_that_ends_game_by_game_is_not(watch):
    """Dec 23's review: an empty board, freshly built, counted as healthy."""
    watch.look(2)
    watch.broken = listed("nba", 0, 0, ())
    seen = watch.look(3)
    assert seen["nba_board"].level == "wrong" and "All 9 games went from the board in one step" in seen["nba_board"].note
    assert [(k, i) for k, i, _ in watch.told()] == [("wrong", "nba_board")] and sw.BY_ID["nba_board"].wrong == "The NBA board is old or empty"
    assert {seen[k].level for k in ("nba_prizepicks", "nba_underdog", "kalshi_nba")} <= {"unknown", "good"}, "no games listed is not believed here"
    restart(watch)
    assert watch.look()["nba_board"].level == "wrong", "remembered over a release"
    watch.broken = None
    watch.look(4)
    assert [k for k, _, _ in watch.told()] == ["wrong", "over"]


def test_the_last_games_of_a_season_are_no_alarm(watch):
    """Four games begin at once: every line goes with them. Four hours later they leave the board, all in one step."""
    tip_off(watch)
    watch.now -= 4 * H
    for games, lines, offers in ((7, 1300, 30000), (4, 900, 25000), (4, 0, 24000), (4, 0, 24000), (0, 0, 0), (0, 0, 0)):
        watch.broken = listed("nba", games, lines, ("prizepicks", "underdog") if games else (), offers)
        seen = watch.look(2 * H // LOOK)
        assert seen["nba_board"].level == ("look" if games and not lines else "good") and watch.told() == []
    assert (seen["nba_board"].note, seen["nba_underdog"]) == ("No games listed", sw.NO_GAMES)


def test_an_empty_board_whose_report_does_not_load_is_not_over(watch):
    watch.look(2)
    watch.broken = listed("nba", 0, 0, ())
    watch.look(3)
    watch.broken = lambda f, now: f["ops"]["board_builds"].update(nba=None)
    assert watch.look(4)["nba_board"].level == "unknown" and [k for k, _, _ in watch.told()] == ["wrong"]
    assert watch.look(4)["nba_board"].level == "look", "half an hour later it is late as well"


def test_a_list_that_stays_empty_is_closed_in_those_words_and_never_as_over(watch):
    """After a whole day without a game there are none to list. Nothing got better, so nobody is told that it did."""
    watch.look(2)
    empty = watch.broken = lambda f, now: (listed("nba", 0, 0, ())(f, now), stage(f, "feed_underdog").update(lines=0))
    seen = watch.look(D // LOOK - 1)
    assert {seen[k].level for k in ("nba_board", "cs2_underdog")} == {"wrong"} and [(k, i) for k, i, _ in watch.told()] == [
        ("wrong", "nba_board"), ("wrong", "cs2_underdog")]
    seen = watch.look(2)
    assert [(seen[k].level, seen[k].note) for k in ("nba_board", "cs2_underdog")] == [("off", "No games listed for a day"), ("off", "No lines listed for a day")]
    assert {seen[k].level for k in ("nba_prizepicks", "nba_underdog", "kalshi_nba")} == {"off"}
    restart(watch)
    watch.look(D // LOOK - 4)
    assert len(watch.told()) == 2, "a day of silence before it is closed"
    watch.look(4)
    assert sorted((k, i) for k, i, _ in watch.told()[2:]) == [("off", "cs2_underdog"), ("off", "nba_board")]
    assert sw.off_text("nba_board") == "NBA board: nothing is listed any more, so it is not watched"
    watch.broken = lambda f, now: (empty(f, now), breaker("nba_board")(f, now, now - 2 * H))
    assert watch.look()["nba_board"].level == "wrong", "an empty board that is not even made any more is no silence"
    watch.broken = lambda f, now: (empty(f, now), OLD["cs2_underdog"](f, now, 11 * M))
    assert watch.look()["cs2_underdog"].level == "look", "a read that is a little late says no more than that about a list that ended"
    watch.broken = None
    assert watch.look()["nba_board"].level == "good"


def test_games_that_lose_their_lines_are_wrong_and_games_nobody_has_lines_for_yet_are_not(watch):
    """Dec 23's review: a new slate without lines was told as "the board is old", with a fresh board on the page."""
    watch.broken = listed("nfl", 0, 0, ())
    watch.look(3)
    watch.broken = listed("nfl", 6, 0, ())                 # the week's games are up, the first lines come tomorrow
    seen = watch.look(3 * D // LOOK)
    assert seen["nfl_board"].level == "look" and "there are no lines for them yet" in seen["nfl_board"].note and watch.told() == []
    assert {(seen[k].level, seen[k].note) for k in ("nfl_prizepicks", "nfl_underdog")} == {("unknown", "The board itself has no lines")}
    watch.broken = listed("nfl", 6, 500)
    watch.look(2)
    watch.broken = listed("nfl", 6, 0, (), offers=800)      # what is left are the offers of games that have started: none of them is on the board
    seen = watch.look(3)
    assert seen["nfl_board"].level == "wrong" and "all 500 lines went in one step" in seen["nfl_board"].note
    watch.look(3 * D // LOOK)
    assert [(k, i) for k, i, _ in watch.told()] == [("wrong", "nfl_board")], "it stays wrong until they are back"
    tip_off(watch)
    watch.broken = listed("nba", 9, 700)
    watch.look(2)
    watch.broken = listed("nba", 9, 0, offers=14000)
    assert watch.look()["nba_board"].level == "look", "as many as an evening's last games may take with them"
    watch.broken = listed("nba", 9, 0, ())
    assert watch.look()["nba_board"].level == "wrong", "the offers of games that began stay for hours: these were lost"


def test_lines_that_go_at_an_hour_when_no_last_game_begins_were_lost(watch):
    """575 lines on December 22: fewer than an evening's last games may take with them. At noon there are no last games."""
    for hour, level in ((12, "wrong"), (20, "wrong"), (22, "look"), (3, "look"), (6, "wrong")):
        watch.now += (hour * H - watch.now % D) % D
        watch.broken = listed("nba", 9, 575)
        watch.look(2)
        watch.broken = listed("nba", 9, 0, offers=9000)
        assert watch.look()["nba_board"].level == level, hour


def test_a_reading_that_is_no_better_never_ends_what_the_owner_knows(watch):
    """December 23: "late" ended a problem ten minutes later as over, also where the board was as empty as before."""
    def goes_on(*ids):
        n = len(watch.told())
        seen = watch.look(8)                                # forty minutes: far longer than fine has to last
        assert {seen[k].level for k in ids} == {"look"} and all(seen[k].still for k in ids)
        assert len(watch.told()) == n and set(ids) <= set(sw.state()["open"]), "nothing new to say, and not over"
        said = sw.public(now=watch.now)                     # GitHub closes an issue when its problem leaves this list
        assert set(ids) <= {p["id"] for p in said["wrong"]} and not set(ids) & set(said["ended"])

    def ends(*ids):
        watch.broken = None
        watch.look(20)
        assert {(k, i) for k, i, _ in watch.told()[-len(ids):]} == {("over", i) for i in ids}
    # an old board, and then a fresh one without a line
    watch.broken = lambda f, now, at=watch.now: OLD["nba_board"](f, now, now - at + H)
    watch.look(3)
    assert watch.told()[-1][:2] == ("wrong", "nba_board")
    tip_off(watch)
    watch.look()
    watch.broken = listed("nba", 9, 0, offers=9000)
    goes_on("nba_board")
    ends("nba_board")
    # lines and offers went together, and then the offers are back without a line
    tip_off(watch)
    watch.broken = listed("nba", 9, 700)
    watch.look(2)
    watch.broken = listed("nba", 9, 0, ())
    watch.look(3)
    assert watch.told()[-1][:2] == ("wrong", "nba_board")
    watch.broken = listed("nba", 9, 0, offers=9000)
    goes_on("nba_board")
    ends("nba_board")
    # an app's old lines, and then hardly a line of anybody
    at = watch.now
    old = lambda f, now: OLD["nba_underdog"](f, now, now - at + 80 * M)      # noqa: E731
    watch.broken = old
    watch.look(3)
    assert watch.told()[-1][:2] == ("wrong", "nba_underdog")
    watch.broken = lambda f, now: (listed("nba", 2, 40)(f, now), old(f, now))
    goes_on("nba_underdog")
    ends("nba_underdog")
    # ... and an app that comes back for one look and is gone from a full board at the next
    watch.broken = lambda f, now, at=watch.now: OLD["nba_underdog"](f, now, now - at + 80 * M)
    watch.look(3)
    watch.broken = None
    watch.look()
    watch.broken = listed("nba", 9, 900, ("prizepicks",))
    goes_on("nba_underdog")
    ends("nba_underdog")
    # one app's CS2 lines went, and hours later the other's end by themselves
    watch.broken = _cs2(240, 90)
    watch.look(2)
    watch.broken = _cs2(0, 90)
    watch.look(2 * H // LOOK)
    assert watch.told()[-1][:2] == ("wrong", "cs2_underdog")
    watch.broken, n = _cs2(0, 0), len(watch.told())
    assert watch.look(8)["cs2_underdog"].level == "wrong" and len(watch.told()) == n
    ends("cs2_underdog")
    # one app's old CS2 list, and then a fresh one without a line at the end of a day
    watch.broken = lambda f, now, at=watch.now: (_cs2(240, 220)(f, now), OLD["cs2_underdog"](f, now, now - at + 2 * H))
    watch.look(3)
    assert watch.told()[-1][:2] == ("wrong", "cs2_underdog")
    watch.broken = _cs2(0, 0)
    goes_on("cs2_underdog")
    ends("cs2_underdog")
    # old grades, and then none at all
    watch.broken = lambda f, now, at=watch.now: OLD["cs2_grades"](f, now, now - at + 4 * H)
    watch.look(4)
    assert watch.told()[-1][:2] == ("wrong", "cs2_grades")
    watch.broken = lambda f, now: stage(f, "grading_backlog").update(oldest_grade_age_s=None, graded=0)
    goes_on("cs2_grades")
    ends("cs2_grades")


def test_a_warning_without_one_good_read_ends_nothing(watch):
    """A feed that never worked since the watch began has no age. Its check may go from failed to a warning without a single read."""
    never = lambda state: lambda f, now: stage(f, "feed_underdog").update(age_s=None, lines=None, state=state)      # noqa: E731
    watch.broken = never("fail")
    watch.look(H // LOOK)
    assert [(k, i) for k, i, _ in watch.told()] == [("wrong", "cs2_underdog")]
    watch.broken = never("warn")
    assert watch.look(8)["cs2_underdog"].level == "look" and len(watch.told()) == 1 and "cs2_underdog" in sw.state()["open"]
    watch.broken = None
    watch.look(8)
    assert [k for k, _, _ in watch.told()] == ["wrong", "over"]


def test_one_app_that_is_off_does_not_silence_the_other(watch):
    def only(n):
        return lambda f, now: (_cs2(n, None)(f, now), stage(f, "feed_prizepicks").update(enabled=False))
    watch.broken = only(240)
    watch.look(2)
    watch.broken = only(0)
    seen = watch.look(H // LOOK)
    assert seen["cs2_underdog"].level == "wrong" and [(k, i) for k, i, _ in watch.told()] == [("wrong", "cs2_underdog")]


def test_a_board_that_loses_its_lines_and_then_its_games_is_not_over(watch):
    """Games stay for four hours after their start. An hour after the lines they did not end, whatever took them."""
    watch.look(2)
    watch.broken = listed("nba", 9, 0, offers=9000)
    watch.look(H // LOOK)
    watch.broken = listed("nba", 0, 0, ())
    assert watch.look(4)["nba_board"].level == "wrong" and [(k, i) for k, i, _ in watch.told()] == [("wrong", "nba_board")]


def test_the_end_of_an_evening_is_no_alarm_and_a_day_and_a_half_without_a_line_is(watch):
    """The last tip-offs take the last lines with them; their offers are in the report for four hours more. On December 17 the NBA board was
    down to 85 lines at 04:28Z. The next lines come in the night, or the next day when nobody plays."""
    def evening(lines, dark):
        tip_off(watch)
        watch.broken = listed("nba", 9, lines)
        watch.look(3)
        watch.broken = listed("nba", 9, 0, offers=lines * 20)
        watch.look(4 * H // LOOK)
        watch.broken = listed("nba", 5, 0, ())
        return watch.look((dark - 4 * H) // LOOK)
    for lines in (900, 300):
        assert evening(lines, 30 * H)["nba_board"].level == "look" and watch.told() == []
        watch.broken = None
        watch.look(3)
    seen = evening(300, 36 * H + 5 * LOOK)
    assert seen["nba_board"].level == "wrong" and "there has been no line for 36 h" in seen["nba_board"].note
    watch.look(3 * D // LOOK)
    assert [(k, i) for k, i, _ in watch.told()] == [("wrong", "nba_board")]
    watch.broken = None
    watch.look(4)
    assert [k for k, _, _ in watch.told()] == ["wrong", "over"]


def test_between_two_game_days_an_app_may_have_no_lines_yet(watch):
    """The lines of a game that began get older for the four hours it stays in the report. Forty lines of others for the next game are no
    reason to expect every app's."""
    watch.look(2)
    at = watch.now
    watch.broken = lambda f, now: (listed("nba", 2, 40)(f, now), OLD["nba_underdog"](f, now, now - at))
    seen = watch.look(4 * H // LOOK)
    assert (seen["nba_board"].level, seen["nba_underdog"].level, seen["nba_prizepicks"].level) == ("good", "look", "good") and watch.told() == []
    watch.look(H // LOOK + 3)
    assert [(k, i) for k, i, _ in watch.told()] == [("wrong", "nba_underdog")], "five hours old: not the lines of a game that has just begun"
    watch.broken = listed("nba", 2, 40, ("prizepicks",))
    assert watch.look()["nba_underdog"] == sw.Seen("off", None, "No lines listed")


def test_the_first_games_after_a_break_have_no_lines_for_days(watch):
    tip_off(watch)
    watch.look(2)
    for games, lines, offers, for_s in ((3, 200, 4000, H), (3, 0, 4000, 4 * H), (0, 0, 0, H)):
        watch.broken = listed("nba", games, lines, (), offers)
        watch.look(for_s // LOOK)
    watch.look(5 * D // LOOK)
    watch.broken = listed("nba", 7, 0, ())
    assert watch.look(40 * H // LOOK)["nba_board"].level == "look" and watch.told() == []


def _cs2(underdog, prizepicks):
    return lambda f, now: (stage(f, "feed_underdog").update(lines=underdog), stage(f, "feed_prizepicks").update(lines=prizepicks))


def test_the_last_cs2_matches_of_a_day_are_no_alarm(watch):
    """Four matches begin at once and nobody knows tomorrow's: both apps end together. No message, not even after a release that evening."""
    watch.broken = _cs2(240, 220)
    watch.look(3)
    watch.broken = _cs2(0, 0)
    seen = watch.look(3 * H // LOOK)
    assert {seen[k].level for k in ("cs2_underdog", "cs2_prizepicks")} == {"look"} and "All 240 lines went at once" in seen["cs2_underdog"].note
    restart(watch)
    assert watch.look(9 * H // LOOK)["cs2_underdog"].level == "look" and watch.told() == []
    seen = watch.look(12 * H // LOOK)
    assert seen["cs2_underdog"] == sw.Seen("off", None, "No lines listed for a day") and watch.told() == []
    watch.broken = _cs2(90, 0)
    watch.look()
    assert "cs2_underdog" not in sw.state()["mem"]["first"] and watch.look()["cs2_underdog"].level == "good"


def test_cs2_lines_that_are_gone_after_a_release_are_told(watch):
    """Both apps at once here too, but between the last lines and none the site started again."""
    watch.broken = _cs2(240, 220)
    watch.look(3)
    restart(watch)
    watch.broken = _cs2(0, 0)
    assert watch.look(2)["cs2_underdog"].level == "look", "the first reads of a new process may take their time"
    watch.look(H // LOOK)
    assert [(k, i) for k, i, _ in watch.told()] == [("wrong", "cs2_underdog"), ("wrong", "cs2_prizepicks")]
    restart(watch)
    watch.look(2 * H // LOOK)
    assert len(watch.told()) == 2 and set(sw.state()["open"]) >= {"cs2_underdog", "cs2_prizepicks"}, "the next release does not make it fine"
    watch.broken = None
    watch.look(4)
    assert [k for k, _, _ in watch.told()] == ["wrong", "wrong", "over", "over"]


def test_an_app_whose_lines_leave_the_board_is_late_and_then_wrong(watch):
    watch.look(2)
    watch.broken = listed("nba", 9, 500, ("prizepicks",))
    assert watch.look(5)["nba_underdog"].level == "look"
    seen = watch.look(12)
    assert seen["nba_underdog"].level == "wrong" and seen["nba_board"].level == "good" and "None of its lines is on the board" in seen["nba_underdog"].note
    assert [(k, i) for k, i, _ in watch.told()] == [("wrong", "nba_underdog")] and "old or missing" in sw.BY_ID["nba_underdog"].wrong
    watch.broken = lambda f, now: f["ops"]["board_builds"]["nba"]["freshness"]["source"]["underdog"].update(offers=0)      # named, with nothing on it
    assert watch.look()["nba_underdog"].level == "wrong"


def test_cs2_lines_that_go_all_at_once_are_told_and_the_end_of_a_day_is_not(watch):
    lines = lambda n: lambda f, now: stage(f, "feed_underdog").update(lines=n)      # noqa: E731
    for n in (200, 73, 19, 0, 0, 0, 0, 0, 0, 0, 0, 0):     # Dec 23 2026, the evening before a holiday
        watch.broken = lines(n)
        seen = watch.look()
    assert seen["cs2_underdog"].level == "good" and watch.told() == []
    watch.broken = lines(210)
    watch.look()
    watch.broken = lines(0)
    assert watch.look()["cs2_underdog"].level == "look"
    seen = watch.look(8)
    assert seen["cs2_underdog"].level == "wrong" and "All 210 lines went at once" in seen["cs2_underdog"].note
    assert [(k, i) for k, i, _ in watch.told()] == [("wrong", "cs2_underdog")] and sw.BY_ID["cs2_underdog"].wrong.endswith("are old or missing")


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
    sw.path().write_text(json.dumps({"open": {"slip_list": good, "gone_row": good, "potd": "x", "nba_board": {"first": "y"}}, "told": {"slip_list": [T0 - H], "x": 1}, "log": [1, {"t": 1}],
                                     "ended": {"app_epick": ["refused", T0], "y": "z"},
                                     "repairs": {"lol_worker": {"times": [T0, "x"]}, "z": 3}, "mem": [], "looks": "9", "looked_at": "soon"}), encoding="utf-8")
    sw.reset()
    st = sw.state()
    assert st["open"] == {"slip_list": good} and st["told"] == {"slip_list": [T0 - H]} and st["log"] == [{"t": 1}] and st["mem"] == {} and st["looks"] == 0
    assert st["ended"] == {"app_epick": ["refused", T0]}
    assert st["repairs"] == {"lol_worker": {"times": [T0]}, "z": {"times": []}} and st["looked_at"] is None
    watch.look(3)
    assert ("over", "slip_list") in [(k, i) for k, i, _ in watch.told()]


def test_times_from_a_clock_that_was_wrong_are_dropped_at_every_look(watch):
    """Dec 23's review: one look with a clock two days ahead kept rows green, and repairs away, until those days had passed."""
    def ahead(f, now):
        for rid in ("soccer_lines", "sports_slips", "app_sleeper", "cs2_results", "potd", "daily_check", "nba_grades"):
            OLD[rid](f, now, -2 * D)
        f["ops"]["board_builds"]["nba"]["freshness"]["snapshot"].update(age_s=-2 * D)
    watch.look()
    watch.broken = ahead
    seen = watch.look()
    assert seen["soccer_lines"].level == "good", "the last time that had already been is what counts"
    st = sw.state()
    st["repairs"] = {"lol_worker": {"times": [T0 - H, T0 + 2 * D]}}
    st["told"], st["restarts"] = {"slip_list": [T0 - H, T0 + 2 * D]}, [T0 - H, T0 + 2 * D]
    st["open"] = {"slip_list": {"first": T0 + 2 * D, "since": T0 + D, "told": T0 + 2 * D, "good": None}}
    st["mem"]["had"], st["mem"]["reads"] = {"nba": [T0 + 2 * D, 9]}, {"nba_injuries": T0 + 2 * D}
    st["outside_at"], st["mem"]["sports_read"] = T0 + 2 * D, T0 + 2 * D
    stopped = watch.now
    watch.broken = lambda f, now: (f["ops"]["ingest_sources"]["nba"]["injuries"].update(ok=False),
                                   [OLD[rid](f, now, now - stopped) for rid in ("soccer_lines", "sports_slips", "app_sleeper", "cs2_results")])
    watch.look()
    st = sw.state()

    def times(x):
        return [t for v in (x.values() if isinstance(x, dict) else x if isinstance(x, (list, tuple)) else ()) for t in times(v)] + (
            [x] if isinstance(x, float | int) and x > T0 - 9 * D else [])
    assert max(times({k: v for k, v in st.items() if k not in ("log", "seen", "counts")})) <= watch.now, "nothing the record keeps is ahead of the clock"
    assert st["repairs"]["lol_worker"]["times"] == [T0 - H] and st["restarts"] == [T0 - H]
    watch.look(4 * H // LOOK)
    assert {"soccer_lines", "sports_slips", "app_sleeper", "cs2_results"} <= {i for k, i, _ in watch.told() if k == "wrong"}, "told as on any other day"


def test_times_from_a_clock_that_was_wrong_are_dropped_when_the_record_is_loaded():
    now = time.time()
    sw.path().parent.mkdir(parents=True, exist_ok=True)
    sw.path().write_text(json.dumps({"mem": {"ok": {"settle": now + D, "books": now - 60}, "site": {"app_sleeper": now + 90}}, "looked_at": now + D,
                                     "restarts": [now + D], "repairs": {"cs2_results": {"times": [now + D]}}, "outside_at": now + D}), encoding="utf-8")
    st = sw.state()
    assert st["mem"] == {"ok": {"books": now - 60}, "site": {"app_sleeper": now + 90}}, "two clocks may differ by a minute or two"
    assert st["looked_at"] is None and st["outside_at"] is None and st["restarts"] == [] and st["repairs"] == {"cs2_results": {"times": []}}
    assert sw.public()["looked_at"] is None


def test_two_processes_never_write_into_one_half_made_file(monkeypatch):
    """A release runs the old and the new process side by side for a minute."""
    used, replace = [], os.replace
    monkeypatch.setattr(sw.os, "replace", lambda a, b: (used.append(str(a)), replace(a, b)))
    for pid in (11, 12):
        monkeypatch.setattr(sw.os, "getpid", lambda pid=pid: pid)
        assert sw.save()
    ts = [threading.Thread(target=sw.save) for _ in range(20)]
    [t.start() for t in ts], [t.join() for t in ts]
    assert len(set(used)) >= 3 and all(".tmp" in u for u in used) and json.loads(sw.path().read_text(encoding="utf-8"))["version"] == sw.VERSION
    assert [p.name for p in sw.path().parent.iterdir()] == ["site_watch.json"], "nothing half-made stays behind"
    monkeypatch.setattr(sw.os, "replace", lambda *a: (_ for _ in ()).throw(OSError(28, "No space left on device")))
    assert sw.save() is False and [p.name for p in sw.path().parent.iterdir()] == ["site_watch.json"]
    old, new = (sw.path().with_name(f"site_watch.json.{k}.tmp") for k in ("9.9", "8.8"))
    old.write_text("{"), new.write_text("{")
    os.utime(old, (time.time() - 2 * H,) * 2)
    monkeypatch.setenv("RENDER_GIT_COMMIT", "aaa")
    sw.boot(SimpleNamespace(STATS={"since": time.time()}))
    assert not old.exists() and new.exists(), "a leftover of a process that was ended goes at the next start; one being written now stays"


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
    watch.look(5 * H // LOOK)
    assert lol.tries == [] and set(repairs_logged()) == {"LoL worker: waits until the server has memory free, so nothing was done"}
    assert 2 <= len(repairs_logged()) <= 4 and sw.state()["repairs"] == {}, "said once an hour, and none of the day's six is used up"
    told = {i: t - T0 for k, i, t in watch.told()}
    assert 2 * H < told["lol_grades"] <= 2 * H + 3 * LOOK, "nothing was repaired, so the message waits for nothing"
    (tmp_path / "status.json").write_text(json.dumps({"room": {"waited": 3, "since": None}}), encoding="utf-8")
    watch.look(2)
    assert len(lol.tries) == 1, "not waiting any more, and still no grades"


@pytest.fixture
def dota(monkeypatch, watch, tmp_path):
    """A Dota worker with a fake process and the report the real one writes (its shape is checked against the real code further down)."""
    box = SimpleNamespace(tries=[], doc={"at": None, "state": "ok", "worker": {"started_at": None, "passes": 3, "pass_timeouts": 0, "pass_refused": 0, "pid": 7,
                                                                             "admission": {"allowed": True, "headroom_mb": 900.0, "required_mb": 450}},
                                         "last_pass": {"at": None}})

    def save(**change):
        box.doc["worker"].update(change)
        (tmp_path / "status.json").write_text(json.dumps(box.doc), encoding="utf-8")
    box.save = save
    save()
    proc = SimpleNamespace(pid=77, poll=lambda: None)
    monkeypatch.setitem(sys.modules, "dota_forecast_worker", SimpleNamespace(
        SUP={"proc": proc, "started_at": sw._iso(T0 - 9 * H)}, cap=SimpleNamespace(journal_dir=lambda: tmp_path)))
    monkeypatch.setattr(sw, "end_worker", lambda p: box.tries.append(watch.now) or True)
    watch.broken = lambda f, now: breaker("dota_grades")(f, now, T0)
    return box


def test_a_dota_worker_that_waits_for_free_memory_is_left_alone(watch, dota):
    """Dec 23's review: it was ended six times on a night without memory, and the CS2 and LoL repairs of that day were gone with it."""
    dota.save(admission={"allowed": False, "headroom_mb": 120.0, "required_mb": 450, "reason": "memory"}, pass_refused=40)
    watch.look(8 * H // LOOK)
    assert dota.tries == [] and sw.state()["repairs"] == {}
    assert set(repairs_logged()) == {"Dota worker: waits until the server has memory free, so nothing was done"} and len(repairs_logged()) <= 7
    assert [(k, i) for k, i, _ in watch.told()] == [("wrong", "dota_grades")]
    dota.doc["last_pass"]["refused"] = "memory_admission"        # the check before the pass was fine, the pass's own was not
    dota.save(admission={"allowed": True})
    watch.look(3)
    assert dota.tries == []
    dota.doc["last_pass"].pop("refused")
    dota.save()
    watch.look(2)
    assert len(dota.tries) == 1 and "Dota worker was running, but its grades were not being refreshed: ended" in repairs_logged()[-1]


def test_the_dota_report_really_has_these_fields():
    import inspect

    import dota_forecast_worker as real
    src = inspect.getsource(real)
    assert "worker['admission'] = adm" in src and "st['refused'] = 'memory_admission'" in src and "'last_pass': _read_json(" in src
    assert "allowed" in real.admission(1) and real.admission(10 ** 9)["allowed"] is not None


@pytest.fixture
def turns(monkeypatch, tmp_path):
    """The server's real rule for helper jobs (one at a time), with its files in a folder of this test."""
    import membudget
    monkeypatch.setenv("SCOUT_JOBS_DIR", str(tmp_path / "jobs"))
    monkeypatch.setattr(membudget, "_WAITS", {})
    monkeypatch.setattr(membudget, "room_for", lambda mb: {"allowed": True})
    return membudget


def test_a_dota_worker_that_waits_for_its_turn_or_is_at_work_is_left_alone(watch, dota, turns):
    """One helper job runs at a time since Dec 23. A pass that waits behind another one is late, but its worker does not hang: ending it would
    only put it at the end of the line again, and ending it in the middle of the pass would throw away the grades it is making."""
    other = turns.take_turn("learning", 500)
    assert turns.take_turn("dota-pass", 450, urgent=True) is None, "it has to wait"
    watch.look(3 * H // LOOK)
    assert dota.tries == [] and sw.state()["repairs"] == {}
    assert set(repairs_logged()) == {"Dota worker: waits for its turn behind another job, so nothing was done"}
    assert [(k, i) for k, i, _ in watch.told()] == [("wrong", "dota_grades")], "the owner still hears that the grades are old"
    other.release()
    mine = turns.take_turn("dota-pass", 450, urgent=True)
    watch.look(H // LOOK)
    assert dota.tries == [] and repairs_logged()[-1] == "Dota worker: its grades are being made right now, so nothing was done"
    mine.release()
    watch.look(2)
    assert len(dota.tries) == 1, "neither waiting nor at work, and still no grades"


def test_a_lol_worker_whose_grades_wait_for_their_turn_is_left_alone(watch, lol, turns):
    watch.broken = lambda f, now: _stage_old("lol_forecasts")(f, now, now - T0)
    other = turns.take_turn("dota-pass", 450)
    assert turns.take_turn("lol-lpf1", 300, urgent=True) is None
    watch.look(3 * H // LOOK)
    assert lol.tries == [] and set(repairs_logged()) == {"LoL worker: waits for its turn behind another job, so nothing was done"}
    other.release()
    mine = turns.take_turn("lol-lpf1", 300, urgent=True)
    mine.release()
    build = turns.take_turn("lol-build", 400)                    # a rebuild has no time limit of its own: this one may well be what hangs
    watch.look(2)
    assert len(lol.tries) == 1
    build.release()


def test_the_helper_jobs_really_have_these_names():
    import ast
    from pathlib import Path

    def jobs(path, fn):
        # Check real calls across the service boundary without importing the workers.
        tree = ast.parse((Path(__file__).resolve().parents[1] / path).read_text(encoding="utf-8"))
        return {call.args[0].value for call in ast.walk(tree)
                if isinstance(call, ast.Call) and ast.unparse(call.func) == fn and call.args
                and isinstance(call.args[0], ast.Constant)}

    assert sw.TURNS["dota_worker"] in jobs("dota_forecast_worker.py", "_take_turn")
    assert sw.TURNS["lol_worker"] in jobs("lol/lpf1_client.py", "membudget.job")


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
    lol.silent_since = T0 - H
    watch.look(3)
    assert lol.tries == [] and repairs_logged() == ["LoL worker: reported again just before the repair, so nothing was done"] and sw.state()["repairs"] == {}
    os.utime(tmp_path / "status.json", (time.time() - H, time.time() - H))
    watch.look()
    assert len(lol.tries) == 1 and "ended, and a fresh one starts by itself" in repairs_logged()[-1]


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
    ALLOWED = {"ops_checks", "STATS", "RECENT_5XX", "LOL_SUP", "LOL_CENTER", "settle_pass", "PORT"}

    def __init__(self, ops_checks, tmp_path):
        self.used, self.have = [], {"ops_checks": ops_checks, "STATS": {"since": time.time() - 5 * H, "requests": 10, "errors_5xx": 0}, "RECENT_5XX": [],
                                    "LOL_SUP": {}, "LOL_CENTER": tmp_path, "settle_pass": lambda: None, "PORT": None}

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
    sw.pulse(srv)
    assert not sw._MEM["pulses"] and no_net == [], "without a port of its own there is no front door to ask at"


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
    for name in ("_site_jobs", "_audit", "_failing", "_routes", "_memory"):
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
    f.update(checks=junk, ops=junk, apps=junk if isinstance(junk, list) else [junk], jobs=junk, audit=junk, people=junk, memory=junk, pulses=junk)
    assert set(judged(f)) == set(IDS)
    for part in ("scheduler", "board_builds", "feeds", "kalshi_pacing", "expansion_storage", "new_sports_capture", "prebuilt", "storage_runway", "forward_leagues",
                 "restarts"):
        f = facts(T0)
        f["ops"][part] = junk if part != "scheduler" else {"jobs": junk}
        assert set(judged(f)) == set(IDS)


def test_a_full_disk_changes_nothing_for_members_or_the_watch(watch, monkeypatch):
    monkeypatch.setattr(sw.os, "replace", lambda *a: (_ for _ in ()).throw(OSError(28, "No space left on device")))
    watch.broken = lambda f, now: breaker("site_storage")(f, now, T0)
    watch.look(8)
    assert sw.save() is False
    assert [w["id"] for w in sw.public()["wrong"]] == ["storage_attention"], "it goes on from memory"


def test_the_thread_goes_on_after_a_crash_and_stops_with_the_switch(monkeypatch):
    looks, slept, clock, pulsed = [], [], [0.0], []

    def look(srv):
        looks.append(clock[0])
        clock[0] += 40                                     # a look takes a while ...
        if len(looks) == 2:
            raise RuntimeError("x")
        if len(looks) == 4:
            monkeypatch.setenv(sw.FLAG, "0")

    def sleep(s):
        slept.append(s)
        clock[0] += s

    def pulse(srv):
        pulsed.append(clock[0])
        clock[0] += 5                                      # ... and so does an answer of a busy site
        if len(pulsed) == 3:
            raise RuntimeError("y")
    monkeypatch.setattr(sw, "look", look)
    monkeypatch.setattr(sw, "pulse", pulse)
    monkeypatch.setattr(sw.traceback, "print_exc", lambda: None)
    sw.forever(None, ready=lambda: len(slept) > 3, sleep=sleep, clock=lambda: clock[0])
    assert slept[:5] == [10] * 4 + [sw.FIRST_S] and sw._MEM["error"] == "RuntimeError"
    assert [b - a for a, b in zip(looks, looks[1:])] == [LOOK] * 3, "every five minutes from start to start, however long a look takes"
    assert len(pulsed) == 12 and max(slept[5:]) == sw.PULSE_S, "one small question a minute in between, and none once it is switched off"
    monkeypatch.delenv(sw.FLAG)
    looks[:], slept[:], clock[0] = [1, 1, 1], [], 0.0
    sw.forever(None, ready=lambda: False, sleep=sleep, clock=lambda: clock[0])
    assert len(looks) == 4, "a warm start that never ends does not keep the watch away"


def test_a_clock_that_stands_still_or_jumps_does_not_stop_the_looks(monkeypatch):
    looks = []

    def look(srv):
        looks.append(1)
        if len(looks) == 5:
            monkeypatch.setenv(sw.FLAG, "0")
    monkeypatch.setattr(sw, "look", look)
    monkeypatch.setattr(sw, "pulse", lambda srv: None)
    for clock in (lambda: 0, lambda t=iter(range(10 ** 9, 0, -3600)): next(t)):
        slept, looks[:] = [], []
        monkeypatch.delenv(sw.FLAG, raising=False)
        sw.forever(None, sleep=slept.append, clock=clock)
        assert len(looks) == 5 and sum(slept) == sw.FIRST_S + 4 * LOOK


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

def test_a_reported_review_reaches_the_owner_until_it_was_looked_at(watch, monkeypatch, tmp_path):
    """afterreview-1225: a member reported a review and nobody was told. The real reviews.db, through the real look()."""
    import reviews
    monkeypatch.setattr(reviews, "data_dir", lambda: tmp_path)
    watch.broken = lambda f, now: f.update(reports=sw._reports())
    assert reviews.waiting_reports() == (0, None) and not list(tmp_path.glob("reviews.db*")), "a look makes no database"
    for who, body in (("user_AUTHORSECRET", "The board loads fast and the grades are easy to read. ZQXTEXT"), ("user_OTHER", "Another review with enough words in it.")):
        reviews.upsert(who, "Nametag Secret", {"stars": 4, "title": "", "body": body, "photos": []})
    watch.look(2)
    assert watch.told() == [] and sw.public()["state"] == "ok"
    first, second = [r["report_id"] for r in reviews.public_page()["reviews"]]
    reviews.report_review("user_REPORTER", {"report_id": first, "reason": "abuse"})
    reviews.report_review("user_REPORTER2", {"report_id": first, "reason": "spam"})
    reviews.report_review("user_REPORTER", {"report_id": second, "reason": "spam"})
    assert reviews.waiting_reports()[0] == 2
    watch.look(3)
    assert [k for k, i, _ in watch.told() if i == "reported_review"] == ["wrong"]
    pub = sw.public(now=watch.now)
    assert [(w["id"], w["text"]) for w in pub["wrong"]] == [("reported_review", "A review that a member reported is waiting for the owner")]
    said = json.dumps([pub, sw.status(now=watch.now), sw.state()["log"]])
    assert not re.search(r"SECRET|Secret|ZQXTEXT|REPORTER|abuse|spam", said), "never the review, a name or the reason, not even on the owner's page"
    ids = {r["report_id"]: r["id"] for r in reviews.admin_list()["reviews"]}
    reviews.admin_action({"action": "resolve_reports", "id": ids[first]})
    assert reviews.waiting_reports()[0] == 1, "one is still waiting"
    reviews.admin_action({"action": "hide", "id": ids[second], "reason": "spam"})
    assert reviews.waiting_reports()[0] == 0, "a hidden review was looked at"
    watch.look(4)
    assert [k for k, i, _ in watch.told() if i == "reported_review"] == ["wrong", "over"] and sw.public()["wrong"] == []


def test_reviews_that_cannot_be_read_neither_start_nor_end_it(tmp_path, monkeypatch):
    import reviews
    monkeypatch.setattr(reviews, "data_dir", lambda: tmp_path)
    (tmp_path / "reviews.db").write_bytes(b"not a database at all, but long enough to be one" * 40)
    assert sw._quiet(sw._reports) is None and judged({**facts(T0), "reports": None})["reported_review"].level == "unknown"


def test_the_public_answer_holds_fixed_words_only(watch):
    def bad(f, now):
        breaker("web_errors")(f, now, T0)
        f["failing"] = "/api/secret?token=abc"
        breaker("slip_list")(f, now, T0 - 3 * H)
        breaker("lol_grades")(f, now, now - 2 * H - 30)
    watch.broken = bad
    watch.look(4)
    pub = sw.public(up_s=10.4, now=watch.now)
    assert set(pub) == {"on", "repairs", "looked_at", "look_age_s", "starting", "state", "wrong", "watching", "ended"}
    fixed = {(r.id, r.wrong) for r in sw.RULES if r.id not in sw.OUTSIDE} | set(sw.NEUTRAL.items())
    assert {(w["id"], w["text"]) for w in pub["wrong"]} <= fixed and pub["state"] == "wrong"
    assert all(set(w) == {"id", "text", "for_s", "last_s", "read_s", "times"} for w in pub["wrong"])
    assert {w["id"] for w in pub["wrong"]} == {"site_attention", "slip_list", "lol_grades"} and pub["look_age_s"] == LOOK
    assert "secret" not in json.dumps(pub) and "secret" in json.dumps(sw.status())


def test_strangers_never_read_how_close_a_server_is_to_its_limits(watch):
    """Dec 23's review: /health stopped showing memory and uptime on Dec 10, and this answer and the public issues showed them again."""
    inside = [rid for rids in sw.BEHIND.values() for rid in rids]
    tells = r"memory|restart|errors|disk|store|room|slowly|turned away"
    assert sorted(inside) == sorted(r.id for r in sw.RULES if r.wrong and re.search(tells, (r.name + r.wrong).lower()))
    broken = [rid for rid in inside if rid in BROKEN]

    def everything(f, now):
        for rid in broken:
            BROKEN[rid][1](f, now)
        f["ops"]["restarts"] = [{"at": sw._iso(now - H), "commit": "bbb"}, {"at": sw._iso(now - 60), "commit": "bbb"}]
    watch.look()
    watch.broken = everything
    watch.look(8)
    pub = sw.public(60, watch.now)
    assert [w["id"] for w in pub["wrong"]] == ["site_attention", "storage_attention"] and pub["watching"] == [] and pub["ended"] == {}
    assert [w["text"] for w in pub["wrong"]] == ["The site needs attention", "The storage needs attention"]
    said = json.dumps({k: v for k, v in pub.items() if k != "looked_at"}).lower()
    assert not re.search(r"memor|restart|error|disk|slow|full|%|uptime|up_s", said)
    rows = {x["id"]: x for x in sw.status(60, watch.now)["rows"]}
    assert all(rows[rid]["level"] == "wrong" for rid in broken) and "% of the limit" in rows["site_memory"]["note"], "the owner sees all of it"
    sw.state()["ended"] = {"sports_disk": ["off", watch.now], "nba_underdog": ["off", watch.now]}
    sw._publish()
    assert sw.public(60, watch.now)["ended"] == {"nba_underdog": "off"}, "nor which of them is not measured any more"


def test_a_start_is_given_time_and_then_no_more(watch):
    assert sw.public(60, T0)["starting"] is True and sw.public(sw.YOUNG_S + 1, T0)["starting"] is False
    watch.look()
    assert sw.public(5 * H, watch.now)["starting"] is False
    assert sw.public(60, watch.now)["starting"] is True, "the last look was made by the process before this one"
    assert sw.public(LOOK + 10, watch.now)["starting"] is False, "this process has looked"
    assert sw.public(None, watch.now)["starting"] is False


def test_the_page_says_what_the_record_says(watch):
    watch.look(2)
    good = page.page(sw.status(now=watch.now), watch.now).decode()
    assert "Everything the watch looks at is working" in good and "Nothing yet." in good and "<script" not in good and 'name="robots" content="noindex"' in good
    assert all(f"<div>{escape(r.name)}" in good for r in sw.RULES) and all(g in good for g in sw.GROUPS)
    assert "Repairs are on" in good and "SCOUT_SITE_WATCH=0" in good and "SCOUT_SITE_WATCH_REPAIR=0" in good
    watch.broken = lambda f, now: breaker("slip_list")(f, now, T0 - H)
    watch.look()
    doc = sw.status(now=watch.now)
    assert "You get a message if it lasts." in page.page(doc, watch.now).decode()
    watch.look()
    doc = sw.status(now=watch.now)
    told = page.page(doc, watch.now).decode()
    assert "1 thing is wrong" in told and "The ready-made slip list is old" in told and "Handed to the job on GitHub 5 min ago" in told
    watch.broken = lambda f, now: BROKEN["site_memory"][1](f, now)
    watch.look()
    both = page.page(sw.status(now=watch.now), watch.now).decode()
    assert "The message only says: The site needs attention." in both and "No longer seen as wrong for 5 min" in both


def test_the_page_never_says_that_a_message_arrived(watch):
    """Dec 23's review: anybody who opens the address GitHub reads turned the page to "You were told"."""
    watch.broken = lambda f, now: breaker("slip_list")(f, now, T0 - H)
    watch.look(3)
    sw.note_outside(watch.now)
    html = page.page(sw.status(now=watch.now + 30), watch.now + 30).decode()
    assert "You were told" not in html and "you were told" not in html.lower() and "Its next look after that sends the message" in html
    assert "was last read 30 s ago, but anybody can read it" in html and "the issues with the label site-watch" in html
    assert "It does not see a grade that is wrong, or a page that looks wrong on a phone." in html
    assert "nobody can send you a message" in html


def test_the_page_names_what_is_only_an_effect(watch):
    def dead(f, now):
        f["ops"]["scheduler_alive"] = False
        OLD["slip_list"](f, now, now - T0 + 3 * H)
    watch.broken = dead
    watch.look(4)
    assert "It comes with a bigger problem. That one is the message." in page.page(sw.status(now=watch.now), watch.now).decode()


def test_the_page_says_when_the_watch_itself_stands_still(watch):
    assert "No look yet" in page.page(sw.status(now=watch.now), watch.now).decode()
    watch.look()
    late = page.page(sw.status(now=watch.now + H), watch.now + H).decode()
    assert "The watch has not looked for 65 min" in late and "is working" not in late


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
    assert level(*[3000] * 6, *[4050] * 4) == "good", "four high minutes are not ten"
    assert level(*[3000] * 6, *[4200] * 4) == "look", "the peak warns below the emergency threshold"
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


def test_every_restart_without_a_release_is_told_with_its_number(watch, born):
    """The four of Dec 23 2026 (14:15, 15:23, 16:44, 17:30 UTC): the watch of that morning told the first one and closed it an hour after the last."""
    born("aaa")
    watch.broken = lambda f, now: f.update(memory=memory(now, *[3600] * 12))
    watch.look(12)
    first, watch.broken = watch.now, None
    for k, minutes in enumerate((0, 68, 149, 195), 1):
        while watch.now < first + minutes * M:
            watch.look()
        watch.now = first + minutes * M
        assert born("aaa") is True
        pub = sw.public(5, watch.now + 5)                  # before the first look of the new process
        assert [(w["id"], w["text"], w["last_s"], w["times"]) for w in pub["wrong"]] == [("site_attention", "The site needs attention", 0, k)]
        assert "84%" not in json.dumps(pub)
        assert sw.state()["log"][-1]["text"] == "The site restarted without a release" + (f" ({k} times in 24 hours)" if k > 1 else "") + ". A message is due."
        watch.look(8)
    assert any("Memory at the last look before it: 84% of the limit" in e["text"] for e in sw.state()["log"] if e["kind"] == "restart")
    assert [k for k, i, _ in watch.told() if i == "site_restarted"].count("wrong") == 4
    assert "4 in the last 24 hours" in sw.status(now=watch.now)["rows"][IDS.index("site_restarted")]["note"]
    last = first + 195 * M
    watch.look(20)
    assert watch.told()[-1][:2] == ("over", "site_restarted") and last + H <= watch.told()[-1][2] <= last + H + 4 * LOOK, "over once it has run for an hour"
    told = len(watch.told())
    watch.look(D // LOOK)
    assert born("bbb") is False and len(watch.told()) == told


def test_a_site_that_restarts_every_ten_minutes_tells_each_one_without_a_single_look(watch, born):
    born("aaa")
    watch.look(12)
    for k in range(1, 10):
        watch.now += 10 * M
        assert born("aaa") is True
        w = sw.public(5, watch.now + 5)["wrong"]
        assert [(x["id"], x["times"], x["last_s"]) for x in w] == [("site_attention", k, 0)] and w[0]["for_s"] == 5, "each one with its own time"


def test_a_restart_is_told_while_the_memory_alarm_is_still_open(watch, born):
    """Both say the same neutral sentence outside: the second one has to be seen as a new one, or it would be swallowed."""
    born("aaa")
    watch.broken = lambda f, now: f.update(memory=memory(now, *[3900] * 12))
    watch.look(12)
    one = sw.public(H, watch.now)["wrong"]
    assert [(w["id"], w["times"]) for w in one] == [("site_attention", 1)] and one[0]["last_s"] >= 55 * M
    assert born("aaa") is True
    two = sw.public(5, watch.now + 5)["wrong"]
    assert [(w["id"], w["times"], w["last_s"]) for w in two] == [("site_attention", 2, 0)] and two[0]["for_s"] >= one[0]["for_s"], "since the first of them"
    watch.broken = None
    watch.look(30)
    assert sw.public(3 * H, watch.now)["wrong"] == [] and sw.state()["open"] == {}


def orderly(monkeypatch, doubt=""):
    """The process before this one was asked to stop (in these tests every process has the same ID)."""
    import orderly_stop
    monkeypatch.setitem(orderly_stop._ME, "before", {"ids": [orderly_stop.ID], "at": T0, "doubt": doubt})


def test_a_new_problem_is_never_told_as_the_old_one_lasting_longer(watch, born):
    """Dec 25 2026: memory told 03:36:59, fine since 03:48:30, a restart 03:52:51, and the mail said "for 23 min, since 03:36 UTC"."""
    born("aaa")
    watch.look(3)
    watch.broken = lambda f, now: f.update(memory=memory(now, *[3900] * 12))
    watch.look(3)
    watch.broken = None
    watch.look()                                           # fine once: it only waits to be over
    assert sw.public(H, watch.now)["wrong"][0]["for_s"] == 4 * LOOK, "alone it is as old as it is"
    assert born("aaa") is True
    w = sw.public(5, watch.now + 5)["wrong"]
    assert [(x["id"], x["times"], x["last_s"], x["for_s"]) for x in w] == [("site_attention", 2, 0, 5)]
    watch.look()
    assert sw.public(H, watch.now)["wrong"][0]["for_s"] <= LOOK + 5
    watch.broken = lambda f, now: f.update(memory=memory(now, *[3900] * 12))
    watch.look()
    assert sw.public(H, watch.now)["wrong"][0]["for_s"] == 6 * LOOK, "wrong again before it was over: the same alarm goes on"


def test_the_answer_says_when_a_problem_was_last_read_as_wrong(watch, born):
    """What tells a problem that is there from an old record of it (scripts/site_watch_outside.py, Desk.one)."""
    read = lambda: [w["read_s"] for w in sw.public(H, watch.now)["wrong"]]      # noqa: E731
    born("aaa")
    watch.broken = lambda f, now: f.update(memory=memory(now, *[3900] * 12))
    watch.look(4)
    assert read() == [LOOK]
    watch.broken = None
    watch.look()
    assert read() == [2 * LOOK], "read as fine: only waiting to be over"
    sw.state()["open"]["site_memory"].pop("read")
    sw._publish()
    assert read() == [None], "a record from before this was kept"
    watch.look(20)
    born("aaa")
    watch.look()
    assert read() == [None], "a restart is something that happened: it is not read as wrong again and again"


def test_the_saved_setting_of_december_25_is_no_alarm(watch, born, monkeypatch):
    born("aaa")
    watch.look(3)
    watch.broken = lambda f, now: f.update(memory=memory(now, *[3900] * 12))
    watch.look(3)
    watch.broken = None
    watch.look()
    before, told = sw.public(H, watch.now)["wrong"], watch.told()
    orderly(monkeypatch)
    assert born("aaa") is False
    assert sw.public(H, watch.now)["wrong"] == before and watch.told() == told and sw.state()["restarts"] == []
    last = sw.state()["log"][-1]
    assert last["kind"] == "restart" and "saved setting" in last["text"] and "saved setting" not in json.dumps(sw.public(5, watch.now))
    assert "saved setting" in page.page(sw.status(now=watch.now), watch.now).decode()
    watch.look(20)
    assert [k for k, _, _ in watch.told()] == ["wrong", "over"], "the memory alarm runs its own course"


def test_an_orderly_stop_that_is_not_proven_is_told(watch, born, monkeypatch):
    born("aaa")
    watch.now += M
    orderly(monkeypatch, "it did not answer the health check when it was asked to stop")
    assert born("aaa") is True and "asked to stop, but it did not answer" in sw.state()["log"][-2]["text"]
    orderly(monkeypatch)
    monkeypatch.setenv("SCOUT_ORDERLY_STOP", "0")
    watch.now += M
    assert born("aaa") is True, "switched off: every restart, as before"
    monkeypatch.delenv("SCOUT_ORDERLY_STOP")
    sw.state()["boot"]["id"] = "another process"
    watch.now += M
    assert born("aaa") is True, "a note of another process excuses nobody"


def test_a_sports_service_that_was_asked_to_stop_while_it_answered_is_no_news(monkeypatch):
    row = lambda end: sw._own_restarts([{"at": sw._iso(T0 - H), "commit": "a"}, {"at": sw._iso(T0 - 600), "commit": "a", "previous_exit": end}], T0).level     # noqa: E731
    assert row({"reason": "sigterm", "doubt": ""}) == "good"
    for end in ("unclean", None, [], {"reason": "rss_over_max"}, {"reason": "rss_over_max", "doubt": ""}, {"reason": "sigterm"},
                {"reason": "sigterm", "doubt": None}, {"reason": "sigterm", "doubt": "it had not been answering the health check"}):
        assert row(end) == "wrong", end
    monkeypatch.setenv("SCOUT_ORDERLY_STOP", "0")
    assert row({"reason": "sigterm", "doubt": ""}) == "wrong"


def test_restarts_of_the_sports_service_are_seen_in_the_list_it_keeps(watch):
    """Twelve of its 147 starts from Dec 12 to Dec 23 had the release of the start before: it ended itself, and nobody was told."""
    boot = lambda ago, commit: {"at": sw._iso(T0 - ago), "commit": commit, "previous_exit": {"reason": "rss_over_max"}}      # noqa: E731
    row = lambda *boots, now=T0: sw._own_restarts(boots, now)      # noqa: E731
    assert row(boot(9 * H, "a"), boot(5 * H, "b"), boot(600, "c")).level == "good", "releases"
    assert row(boot(9 * H, "a"), boot(600, "a")) == sw.Seen("wrong", None, "1 in the last 24 hours, the last one 10 min ago", (T0 - 600.0,))
    assert row(boot(9 * H, "a"), boot(2 * H, "a")).level == "good" and row(boot(40 * H, "a"), boot(30 * H, "a")).note == ""
    assert row() == sw.UNKNOWN == sw._own_restarts(None, T0) and row({"at": 1}, "x").level == "unknown"
    boots = [boot(9 * H, "bbb")]
    watch.broken = lambda f, now: f["ops"].update(restarts=list(boots))
    watch.look(3)
    for k in (1, 2):
        boots.append({"at": sw._iso(watch.now - 60), "commit": "bbb"})
        watch.look(2)
        assert [i for _, i, _ in watch.told()] == ["sports_restarted"] * k and sw.public(now=watch.now)["wrong"][0]["times"] == k
    watch.look(20)
    assert [k for k, _, _ in watch.told()] == ["wrong", "wrong", "over"]


# ------------------------------------------------------------------------------- up but too slow, people turned away, the self-check

def test_up_but_too_slow(watch):
    """Dec 23 2026, 18:16 to 18:23 UTC: /health took over 50 seconds, and not one row of the watch said so."""
    level = lambda took, n=0, slow=0: sw.read_pace({"pulses": pulses(T0, *took), "before": {"since": 1, "requests": 0, "errors": 0},      # noqa: E731
                                                    "after": {"since": 1, "requests": n, "errors": slow}}, T0).level
    assert level([30, 30, 30, 30, 30]) == level([.02, 6, .03, 9, 6]) == "wrong" and level([.02, .03, 9, 9, .02]) == "good", "more than half of them"
    assert level([3] * 5) == "look" and level([30, 30]) == "unknown" and level([.02] * 5, 600, 84) == "good", "14% over 1.5 s is a busy evening of Dec 23"
    assert level([.02] * 5, 600, 200) == "look" and level([.02] * 5, 600, 400) == "wrong" and level([.02] * 5, 39, 39) == "good", "too few answers to say"
    assert sw.read_pace({"pulses": pulses(T0 - 20 * M, *[30] * 5)}, T0).level == "unknown" and sw.read_pace(None, T0).level == "unknown"
    watch.look(3)
    slow = watch.now
    watch.broken = lambda f, now: f.update(pulses=pulses(now, *[.02] * 3, 30, 30) if now == slow else pulses(now, *[30] * 5))
    watch.look(2)
    assert [(k, i, t) for k, i, t in watch.told()] == [("wrong", "site_slow", slow + LOOK)], "the first look with five slow minutes behind it"
    assert "The smallest answer takes 30.0 s" in sw.status(now=watch.now)["rows"][IDS.index("site_slow")]["note"]


def test_one_bad_moment_is_shown_and_ten_bad_minutes_are_told(watch):
    """The hour from 19:12 UTC on Dec 23 as it was: (API answers, those over 1.5 s) of every five minutes. The sixth was bad, the seventh not."""
    hour = [(164, 23), (87, 5), (70, 9), (99, 64), (107, 22), (137, 15), (208, 35), (187, 6), (198, 25), (192, 22)]
    total = {"since": 1, "requests": 622, "errors": 85}

    def broken(f, now):
        n, slow = hour[0]
        total.update(requests=total["requests"] + n, errors=total["errors"] + slow)
        f["counts"]["pace"] = dict(total)
    watch.broken, levels = broken, []
    while hour:
        levels.append(watch.look()["site_slow"].level)
        hour.pop(0)
    assert levels[4] == "look" and "wrong" not in levels and watch.told() == []
    hour[:] = [(107, 22), *[(99, 64)] * 6]
    for _ in range(4):
        watch.look()
        hour.pop(0)
    assert [(k, i) for k, i, _ in watch.told()] == [("wrong", "site_slow")]
    assert "of 198 answers took over 1.5 s" in sw.status(now=watch.now)["rows"][IDS.index("site_slow")]["note"]


def test_the_pulse_is_a_real_question_at_the_front_door(monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    asked, wait = [], [0.0]

    class S(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            time.sleep(wait[0])
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a):
            pass
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), S)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    srv = SimpleNamespace(PORT=httpd.server_port)
    try:
        monkeypatch.setattr(sw, "PULSE_WAIT_S", 5)
        sw.pulse(srv)
        wait[0] = .4
        sw.pulse(srv)
        monkeypatch.setattr(sw, "PULSE_WAIT_S", .2)
        sw.pulse(srv)
    finally:
        httpd.shutdown()
        httpd.server_close()
    took = [s for _, s in sw._MEM["pulses"]]
    assert asked == ["/health/watch"] * 3 and took[0] < .3 and .35 < took[1] < 3 and took[2] == .2, "no answer in time counts as the whole time"
    monkeypatch.setattr(sw, "PULSE_WAIT_S", 9)              # Windows knocks for two seconds before it says that nobody is there
    sw.pulse(srv)
    assert len(sw._MEM["pulses"]) == 3, "nobody listens (the service is starting or ending): that is not slow"


def test_people_who_are_turned_away_are_counted_as_people():
    level = lambda n, away, had=40, t=T0 - LOOK: sw.read_away({"all": n, "away": away}, {"served": [t, had]}, T0).level      # noqa: E731
    assert level(40, 2) == "good" and level(40, 16) == "look" and level(40, 32) == "wrong" and level(7, 7) == "good", "seven people say nothing"
    assert level(40, 32, had=30) == "look" and level(40, 40, had=7) == "look" and level(40, 40, t=T0 - 2 * D) == "look", "nobody was served before either"
    assert sw.read_away(None, {}, T0).level == "unknown"
    sw.answered("a", 401)
    assert sw._people() is None, "nothing is counted before the watch runs"
    for _ in range(500):
        sw.answered("one tab that asks all night", 401)
    for who, code in (("b", 200), ("b", 403), ("c", 429), ("d", 304), ("e", 500)):
        sw.answered(who, code)
    assert all(isinstance(x, int) for side in sw._MEM["people"] for x in side), "a number for each of them, never the sign-in"
    assert sw._people() == {"all": 5, "away": 2}, "b got answers as well, and one tab is one person"
    assert sw._people() == {"all": 0, "away": 0}


def test_old_sign_ins_at_night_are_no_alarm_and_a_release_that_breaks_the_sign_in_is(watch):
    """Twelve people with an old sign-in stay on the site all night while the members go to bed. Then a release turns everybody away."""
    box = SimpleNamespace(served=60)
    watch.broken = lambda f, now: f.update(people=box.served if isinstance(box.served, (dict, type(None))) else {"all": box.served + 12, "away": 12})
    for box.served in (60, 40, 25, 14, 9, 6, 3, 1, 0, 0, 1, 2, 5, 9, 20, 45, 80):
        assert watch.look()["web_refused"].level in ("good", "look")
    sw.reset()                                              # the release: a new process, its record comes from the disk
    box.served = None                                       # ... whose first look only begins to count
    assert watch.look()["web_refused"].level == "unknown"
    box.served = {"all": 75, "away": 74}
    watch.look(3)
    assert [(k, i) for k, i, _ in watch.told()] == [("wrong", "web_refused")]
    box.served = 70
    watch.look(3)
    assert [(k, i) for k, i, _ in watch.told()] == [("wrong", "web_refused"), ("over", "web_refused")]


def test_seven_hundred_people_at_once_are_counted_right_and_cost_nothing():
    from concurrent.futures import ThreadPoolExecutor
    sw._people()
    seen = []

    def person(k):
        for _ in range(20):
            sw.answered(f"cs2s-cookie-{k}", 401 if k % 7 == 0 else 200)
        if k % 50 == 0:
            seen.append(sw._people())                      # a look in the middle of it
    t0 = time.perf_counter()
    with ThreadPoolExecutor(100) as ex:
        list(ex.map(person, range(700)))
    took = time.perf_counter() - t0
    assert took / 14000 < .001, "the lock-free counter is far under a millisecond an answer"
    last = sw._people()
    assert all(x["away"] <= x["all"] <= 700 for x in (*seen, last))
    for k in range(700):
        sw.answered(f"cs2s-cookie-{k}", 401 if k % 7 == 0 else 200)
    assert sw._people() == {"all": 700, "away": 100}
    for k in range(sw.PEOPLE_MAX + 500):
        sw.answered(f"x{k}", 200)
    assert sw._people()["all"] == sw.PEOPLE_MAX, "it cannot grow without an end"


def test_the_self_check_tells_when_it_cannot_read_a_sport_twice_or_holds_a_lot(watch):
    """Dec 23 2026: three runs in a row could not read CS2. A few held lines are its daily work, and so is one missed read."""
    doc = lambda held=2, *unread: {"on": True, "at": T0 - 600, "held": held, "unread": [list(u) for u in unread]}      # noqa: E731
    assert sw.read_audit(doc(3, [], []), T0).level == "good" and sw.read_audit(doc(0), T0).level == "good"
    once = sw.read_audit(doc(2, ["dota", "lol", "tennis"], ["nba"]), T0)
    assert once.level == "look" and once.note == "Could not read Dota, LoL, Tennis at the last run"
    twice = sw.read_audit(doc(2, ["cs2"], ["cs2", "nba"]), T0)
    assert twice.level == "wrong" and twice.note == "Could not read CS2 at the last two runs"
    assert sw.read_audit(doc(25), T0).level == "wrong" and sw.read_audit(doc(24), T0).level == "good"
    assert sw.read_audit({"on": True, "at": None}, T0) == sw.UNKNOWN == sw.read_audit(None, T0)
    watch.broken = lambda f, now: f["audit"].update(unread=[["cs2"], ["cs2"]])
    watch.look(4)
    assert [(k, i) for k, i, _ in watch.told()] == [("wrong", "self_check")] and sw.BY_ID["self_check"].wrong


def test_picks_that_never_settle_are_told_when_their_number_grows(watch):
    """12 for days, then 37, then 60 (Nov 29 to Dec 23): each step was a match that never settled, and the row only ever said "check"."""
    old = {"n": 12}
    watch.broken = lambda f, now: stage(f, "settlement_lag").update(state="warn", open_after_8h=150, unresolved=old["n"])
    watch.look(9 * D // LOOK)
    assert watch.told() == [] and sw.state()["seen"]["old_picks"][0] == "look"
    old["n"] = 21
    watch.look(D // LOOK)
    assert watch.told() == [], "nine more is one or two players"
    old["n"] = 37
    watch.look(8)
    assert [(k, i) for k, i, _ in watch.told()] == [("wrong", "old_picks")] and "25 more than a week ago" in sw.state()["seen"]["old_picks"][2]
    watch.look(9 * D // LOOK)
    assert [k for k, _, _ in watch.told()] == ["wrong", "over"], "a week later the number is no news any more"
    assert len(sw.state()["mem"]["old_open"]) <= 8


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
mine = [sw.path(), sw.log_path(), sw.path().with_name("site_stop.json")]
mine[2].write_text("{}")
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
    assert "up_s" not in doc and doc["starting"] is True and json.loads(body)["up_s"] >= 0, "how long it has run is for the owner only"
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


def test_the_server_counts_people_with_our_sign_in_and_nobody_else(env, monkeypatch):       # noqa: F811
    """Through the real server from many threads: strangers, people with a sign-in, and what is not an /api/ call."""
    from concurrent.futures import ThreadPoolExecutor

    import whop_auth
    sw._people()
    who = lambda k: {"Cookie": f"theme=dark; {whop_auth.COOKIE}=signed-{k}; x=1"}      # noqa: E731
    codes = {}

    def ask(k):
        codes[k] = raw(env, "/api/this-does-not-exist", who(k) if k % 2 else None)[0].status
        raw(env, "/health/watch", who(f"page-{k}"))
    with ThreadPoolExecutor(50) as ex:
        list(ex.map(ask, range(200)))
    got = sw._people()
    assert got["all"] == 100 and got["away"] == sum(codes[k] in (401, 403, 429) for k in range(1, 200, 2)), "one number per person, and only /api/ calls"
    monkeypatch.setattr(sw, "answered", lambda *a: 1 / 0)
    assert raw(env, "/api/this-does-not-exist", who(1))[0].status == codes[1], "a counter that fails never costs anybody an answer"


def test_the_shield_always_lets_the_look_from_github_through(monkeypatch):
    """GitHub's machines share their addresses with everybody's scanners there."""
    import ai_shield
    monkeypatch.setattr(ai_shield, "_STATE", {})
    ip = "20.1.2.3"
    for k in range(60):
        ai_shield.check(ip, "/.env", now=T0 + k)
        ai_shield.record_status(ip, f"/x{k}", 404, now=T0 + k)
    assert ai_shield.check(ip, "/api/board", now=T0 + 61)[0] is False, "this address is locked out"
    assert ai_shield.check(ip, "/health/watch", now=T0 + 61) == ai_shield.check(ip, "/health", now=T0 + 61) == (True, 0, "")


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
    # Count at the actual transport after admission. DNS lookup can fail
    # before socket.connect, and this test must never need real DNS.
    import underdog
    calls = []
    def offline(url, **kwargs):
        calls.append(url)
        raise OSError("offline")
    monkeypatch.setattr(underdog, "_http_get", offline)
    now = time.time()
    for _ in range(3):
        server = boards_read(monkeypatch, at=now - 6 * H, tried=now - 5 * M, fails=4, retry_after=600.0)
        assert sw.look(server)["cs2_underdog"].level == "wrong"
    time.sleep(.2)
    assert nobody_outside == [] and calls == []
    sw.look(boards_read(monkeypatch, at=now - 6 * H, tried=now - 6 * H, fails=0, retry_after=0.0))
    for _ in range(100):                                 # and this test would see it: a board that is due by its own clock reads itself
        if calls:
            break
        time.sleep(.05)
    assert calls == [underdog.URL] and nobody_outside == []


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
    assert callable(book_providers.health) and server.PORT and "last_status" in inspect.getsource(book_providers)
    import cpumap
    cpumap.answer("GET", "/api/x?sport=nba", 200, time.time() - 2, 1.0)
    pace = sw._counts(server.STATS, None, time.time(), sw._routes())["pace"]
    assert pace["requests"] >= pace["errors"] >= 1, "cpumap counts every answer of the site and those over 1.5 s"
    monkeypatch.setattr(self_audit, "_STATE", {**self_audit._STATE, "loaded": True, "last_run_at": T0, "holds": {"nba": {"a": {}}}, "history": [
        {"at": 1, "held": 0, "unread": {}, "clean": True, "seconds": 1}, {"at": 2, "held": 1, "unread": {"cs2": "index_mismatch"}, "clean": False, "seconds": 1}]})
    audit = sw._audit()
    assert sw._ts(audit.pop("at")) == T0 and audit == {"on": True, "held": 1, "unread": [["cs2"], []]}, "the newest run first"
    assert callable(workspace_sports.internal_base) and callable(workspace_sports.admin_token)
    seen = sw.look(server)                               # one whole look at the real server module, with nothing running behind it
    time.sleep(.2)
    assert set(seen) == set(IDS) and seen["site_checks"].level == "good" and nobody_outside == []


def test_every_name_the_watch_reads_is_one_the_site_really_reports(monkeypatch):
    """The real ops_checks(): a stage that is renamed there turns a row to "not read" for good, so it has to fail here."""
    import inspect
    from datetime import datetime, timezone
    doc = boards_read(monkeypatch).ops_checks(now=datetime.now(timezone.utc))
    import ops_freshness
    import picklog
    dota = ops_freshness.dota_checks(True, {}, True, {}, True, time.time(), time.time())       # needs its worker, which no test has
    real = {*doc["checks"], *dota}
    names = {*sw.STAGE.values(), *(s for g in sw.STAGES.values() for s in g), "odds_polymarket", "odds_kalshi", "odds_thunderpick", "grading_backlog", "hltv_db",
             "settlement_lag"}
    assert names <= real, names - real
    assert "lines" in doc["checks"]["feed_underdog"] and "lines" in doc["checks"]["feed_prizepicks"], "an empty list is seen by this number"
    assert all(f'"{k}":' in inspect.getsource(picklog.settlement_lag) for k in ("open_after_8h", "unresolved")), "what old_picks reads"
    seen = sw.read_checks(doc, {}, time.time(), 5 * H)
    assert set(seen) == {*sw.SITE_ROWS, "site_checks"}
