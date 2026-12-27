"""notify-1227: what the independent check of fb635eb2b found (untrue or repeated messages), each with the run that showed it."""
import json

import pytest

import notify
import workspace_alerts as wa
from tests.test_notify import CURRY, FEEDS, JOKIC, LEBRON, NOW, box, drop, look, prefs, row, settle, slip, star  # noqa: F401


class Dev:
    def __init__(self, answer): self.answer, self.got = answer, []
    def configured(self): return {"web": True, "apns": False}
    def has(self, root, m): return True
    def send(self, root, m, note): self.got.append((m, note)); return self.answer


def test_c1_apple_plan_ended(box, monkeypatch):
    d = Dev({"sent": 1, "gone": 0, "failed": 0}); monkeypatch.setattr(notify, "_devices", lambda: d)
    notify.change(box.root, "a", "apple_1234", ["nba"], {"on": True}, NOW)
    notify.change(box.root, "w", "user_w", ["nba"], {"on": True}, NOW)
    drop(box, NOW + 10)
    notify.flush(box.root, box.store, lambda u: False, now=NOW + 300, gap=0, whop=box.whop)
    assert d.got == []


def test_c2_two_processes(box):
    for m in ("m1", "m2", "m3"): box.on(m)
    drop(box, NOW + 10)
    state = {"n": 0}
    def whop(user, member, note):
        box.sent.append(member)
        if state["n"] == 0:
            state["n"] = 1
            notify.flush(box.root, box.store, lambda u: True, now=NOW + 301, gap=0, whop=whop)
        return "queued"
    notify.flush(box.root, box.store, lambda u: True, now=NOW + 300, gap=0, whop=whop)
    assert sorted(box.sent) == ["m1", "m2", "m3"]


def test_c3_event_id_changes(box):
    box.on("m"); star(box, "nba|lebron")
    look(box, [row("Stephen Curry", 27.5)], NOW + 60)
    a = row("LeBron James", 25.5, offer="pp-1")
    b = json.loads(json.dumps(a)); b["event"]["id"] = "canonical-9"
    look(box, [a], NOW + 120)
    for t in range(180, 2400, 60): look(box, [b], NOW + t)
    assert len(box.sent) == 1


def test_c3b_event_id_of_an_old_line(box):
    box.on("m"); star(box, "nba|lebron")
    a = row("LeBron James", 25.5, offer="pp-1")
    b = json.loads(json.dumps(a)); b["event"]["id"] = "canonical-9"
    for t in range(60, 7200, 60): look(box, [a], NOW + t)
    look(box, [b], NOW + 7200)
    assert len(box.sent) == 0
    b["offer"]["line"] = 26.5; b["event"]["id"] = "canonical-10"
    look(box, [b], NOW + 7260)
    assert [(n["title"], n["body"]) for _, n in box.sent] == [("LeBron James moved", "Points 25.5 to 26.5 on PrizePicks.")]


def test_c6_old_job_with_an_empty_destination(box, monkeypatch):
    monkeypatch.setattr(notify, "_devices", lambda: Dev({}))
    notify.change(box.root, "a", "apple_1", ["nba"], {"on": True, "kinds": {"saved": True}}, NOW)
    asked = []
    wa.tick(box.root, box.store.get_state, [], lambda u: asked.append(u) or False, now=NOW + 60)
    assert asked == []


def test_c7_lock_during_access(box):
    import sqlite3
    for m in ("a", "b"):
        wa.subscription(box.root, m, True, "user_" + m, ["nba"], now=NOW)
        prefs(box, m, alerts=[{"name": "Mine", "filters": {"sport": "nba"}}])
    held = []
    def access(u):
        c = sqlite3.connect(box.root / "workspace_alerts.db", timeout=0)
        try: c.execute("BEGIN IMMEDIATE"); c.rollback(); held.append((u, "free"))
        except sqlite3.OperationalError as e: held.append((u, str(e)))
        finally: c.close()
        return True
    def go(rows, t):
        notify.before(box.root, box.store, t); sports, stars = notify.wanted(box.root, box.store, t)
        notify.look(box.root, box.store, rows, {"feeds": FEEDS}, stars, access, now=t, sports=sports)
    go([row("LeBron James", 25.5)], NOW + 60)
    with wa.connect(box.root) as db: db.executemany("INSERT INTO deliveries VALUES(?,?)", [("a", NOW)] * 12)
    held.clear(); go([row("LeBron James", 26.5, rev="2")], NOW + 120)
    assert [x for _, x in held] == ["free", "free"]


@pytest.mark.parametrize("legs, results, entry, title", [
    ((LEBRON, CURRY), ("hit", "void"), "power", "Your slip is finished"), ((LEBRON, CURRY), ("hit", "push"), "power", "Your slip is finished"),
    ((LEBRON, CURRY), ("hit", "hit"), "power", "Your slip won"), ((LEBRON, CURRY, JOKIC), ("hit", "hit", "void"), "power", "Your slip won")])
def test_a_slip_with_one_pick_left_did_not_win(box, legs, results, entry, title):  # noqa: F811
    box.on("m")
    _, ids = slip(box, "m", list(legs), entry)
    notify.before(box.root, box.store, NOW + 10)
    for r, x in zip(ids, results):
        settle(box, r, x, 30, NOW + 20)
    notify.before(box.root, box.store, NOW + 30)
    box.flush(NOW + 40)
    assert [n["title"] for _, n in box.sent] == [title]


@pytest.mark.parametrize("answer, calls", [({"sent": 0, "gone": 0, "failed": 1, "busy": 1}, 2), ({"sent": 0, "gone": 0, "failed": 1}, 1), ({"sent": 0, "gone": 0, "failed": 2, "busy": 1}, 1)])
def test_a_result_waits_while_the_push_service_is_busy(box, monkeypatch, answer, calls):  # noqa: F811
    """"Not now" (429, 5xx) = nothing went out: the result comes with a later message. No answer at all: it may have arrived, never twice."""
    d = Dev(answer)
    monkeypatch.setattr(notify, "_devices", lambda: d)
    box.on("m")
    _, ids = slip(box, "m", [LEBRON], "single")
    notify.before(box.root, box.store, NOW)
    settle(box, ids[0], "hit", 22, NOW + 10)
    notify.before(box.root, box.store, NOW + 60)
    box.flush(NOW + 70)
    box.flush(NOW + 130)                                                     # not in the very next minute: the usual gap holds
    assert len(d.got) == 1
    d.answer = {"sent": 1, "gone": 0, "failed": 0}
    for t in (1000, 2000, 3000):
        notify.before(box.root, box.store, NOW + t)
        box.flush(NOW + t)
    assert len(d.got) == calls and not box.sent


def test_the_boards_are_read_every_three_minutes_the_results_every_minute(monkeypatch):
    seen, clock = {"before": 0, "boards": 0, "flush": 0}, [1000.0]
    count = lambda k, v=None: lambda *a, **q: seen.__setitem__(k, seen[k] + 1) or v
    import workspace_api as api
    monkeypatch.setattr(api, "store", lambda: None)
    monkeypatch.setattr(wa, "live_rows", count("boards", []))
    monkeypatch.setattr(wa.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(wa, "_BOARDS", {"at": None})
    import membudget
    from contextlib import nullcontext
    monkeypatch.setattr(membudget, "optional_turn", lambda *a: nullcontext(True))
    monkeypatch.setattr(membudget, "optional_room", lambda *a: True)
    n = type("N", (), {"before": staticmethod(count("before")), "wanted": staticmethod(lambda *a: ({"nba"}, set())),
                       "look": staticmethod(lambda *a, **q: {"scanned": 1, "cursor": "m"}), "flush": staticmethod(count("flush", {"sent": 0, "left": 0}))})
    for _ in range(7):
        assert wa._round(None, api, n, "")[0] == "running"
        clock[0] += 60
    assert seen == {"before": 7, "boards": 3, "flush": 7}
    wa._round(None, api, n, "somebody")                                      # members still to be looked at: at once
    assert seen["boards"] == 4
    monkeypatch.setattr(membudget, "optional_room", lambda *a: False)         # no room: tried again at the next round, not three minutes later
    monkeypatch.setattr(wa, "_BOARDS", {"at": None})
    assert wa._round(None, api, n, "")[0] == "deferred" and wa._BOARDS["at"] is None


def test_the_pause_between_two_looks_never_outlasts_what_a_star_remembers(monkeypatch):
    for v, want in (("3600", 240.0), ("", 180.0), ("x", 180.0), ("60", 60.0)):
        monkeypatch.setenv("SCOUT_NOTIFY_BOARD_S", v)
        assert wa.board_gap_s() == want
    assert 240 + 60 < notify.STAR_STALE_S


def test_an_offer_id_used_for_two_matches_at_once_moves_nothing(box):  # noqa: F811
    box.on("m")
    star(box, "nba|lebron")
    a = row("LeBron James", 25.5, offer="pp-1")
    look(box, [a], NOW + 60)
    b = json.loads(json.dumps(a))
    b["event"]["id"], b["offer"]["line"] = "next-match", 27.5
    look(box, [a, b], NOW + 120)
    assert not any("moved" in n["title"] for _, n in box.sent)
