"""Dec 23, 2026: the alert job held every sport's whole board each minute. It reads one board at a time, only the sports somebody has
alerts for and only the fields a rule reads. Every alert must stay the same: whole rows against slim rows."""
import copy
import glob
import itertools
import json
import os
import random
import types

import pytest

import workspace_alerts as wa

NOW = 1_766_500_000.0
START = "2025-12-23T18:00:00Z"
BOOKS = ("prizepicks", "underdog", "sleeper")


def row(i, rnd, sport):
    side = rnd.choice(["over", "under", None])
    r = {"sport": sport, "event": {"id": f"e{i % 7}", "start_utc": rnd.choice([START, "2025-12-23T14:40:00Z", "2025-12-22T01:00:00Z", None]),
                                   "label": f"A{i % 7} vs B", "teams": ["x"] * 9},
         "player": {"key": f"p{i % 11}", "name": f"Player {i % 11}", "team": rnd.choice(["AAA", None]), "photo": "u" * 80},
         "market": {"stat": f"s{i % 3}", "stat_label": f"Stat {i % 3}", "period": "game"},
         "offer": {"platform": BOOKS[i % 3], "line": rnd.choice([10.5, 11.5, 12.5]), "offer_id": f"o{i}", "revision": rnd.randrange(3),
                   "moved_from": rnd.choice([None, 9.5]), "over": {"offered": rnd.random() < .8, "price": -110},
                   "under": {"offered": rnd.random() < .8}, "books": [1] * 50},
         "state": {"kind": rnd.choice(["fresh", "ok", "ready", "live", "stale"]), "at": i},
         "scout": {"side": side, "grade": rnd.choice(["A+", "A", "B", "Lean", None]), "hold": rnd.choice([None, None, {"code": "x"}]),
                   "ga": rnd.choice([False, False, True]), "no_stake": rnd.choice([None, None, "grade_only"]), "reliability": rnd.choice([None, {"a": 1}]),
                   "chance_withheld": rnd.random() < .2, "offer_fact": rnd.choice([None, {"actionable": False, "x": 1}, {"actionable": True}, {}]),
                   "factors": ["f"] * 100},
         "research_only": rnd.random() < .2, "slip_ok": rnd.choice([True, False, None]), "history": list(range(200))}
    for path in rnd.sample(["event", "player", "scout.side", "offer.offer_id", "offer.revision", "market.stat_label", "state", "offer.over"], 1) if rnd.random() < .1 else ():
        a, _, b = path.partition(".")
        (r[a].pop(b, None) if b else r.pop(a))
    return r


RULES = [dict({"minGrade": g, "side": s}, **x) for g, s, x in itertools.product(
    ("all", "B", "A"), ("all", "over"), ({}, {"movedOnly": True}, {"soonOnly": True}, {"onlyDiff": True}, {"watched": True}, {"book": "underdog"},
                                         {"q": "player 3"}, {"stat": "nba|s1"}, {"game": "cs2|e2"}, {"sport": "nba"}))]


def answers(rows):
    diff = wa._different_lines(rows)
    out = []
    for f in RULES:
        got = [i for i, r in enumerate(rows) if wa.match(r, f, ["nba|p3", "cs2|p1"], rows, NOW, diff)]
        out.append(([(i, wa.prop_path(rows[i])) for i in got],
                    [wa.message("m", "x", rows[i], 2, "https://x") for i in got[:20] if rows[i]["market"].get("stat_label")]))
    return sorted(map(str, diff)), out


@pytest.mark.parametrize("seed", range(6))
def test_every_rule_matches_the_same_rows(monkeypatch, seed):
    monkeypatch.setenv("WHOP_API_KEY", "test")
    rnd = random.Random(seed)
    whole = [row(i, rnd, rnd.choice(["cs2", "nba"])) for i in range(600)]
    before, shared = copy.deepcopy(whole), {}
    slim = [wa.slim_row(r, shared) for r in whole]
    assert answers(whole) == answers(slim) and whole == before
    assert sum(len(x[0]) for x in answers(slim)[1]) > 200
    assert len(json.dumps(slim)) < len(json.dumps(whole)) / 2


@pytest.mark.parametrize("path", sorted(glob.glob(os.environ.get("SAVED_BOARDS", "none") + "/*.json")))
def test_the_saved_boards_give_the_same_alerts(path):
    from datetime import datetime
    doc = json.load(open(path, encoding="utf-8"))
    whole = doc.get("records") or []
    starts = sorted(datetime.fromisoformat(r["event"]["start_utc"].replace("Z", "+00:00")).timestamp() for r in whole if r["event"].get("start_utc"))
    sport = os.path.basename(path)[:-5]
    shared = {}
    slim = [wa.slim_row(r, shared) for r in whole]
    now = starts[0] - 1800 if starts else NOW
    da, db = wa._different_lines(whole), wa._different_lines(slim)
    assert da == db
    n = 0
    for f in RULES:
        f = dict(f, **({"sport": sport} if "sport" in f else {}))
        a = [i for i, r in enumerate(whole) if wa.match(r, f, [], whole, now, da)]
        assert a == [i for i, r in enumerate(slim) if wa.match(r, f, [], slim, now, db)]
        assert [wa.message("m", "x", whole[i], 1, "https://x") for i in a] == [wa.message("m", "x", slim[i], 1, "https://x") for i in a]
        n += len(a)
    print(sport, len(whole), "rows", n, "matches")


class Board:
    """A server with two boards; notes which one is parsed while another is still held."""

    def __init__(self, monkeypatch):
        import self_audit
        import workspace_api as api
        rnd = random.Random(3)
        docs = {s: {"records": [row(i, rnd, s) for i in range(50)], "feeds": {"prizepicks": {"state": "ok"}, "underdog": {"state": "ok"}}}
                for s in ("cs2", "soccer")}
        self.read, self.docs = [], docs
        monkeypatch.setattr(api, "SPORTS", ("cs2", "soccer"))
        for d in docs.values():
            for r in d["records"]:
                r.setdefault("offer", {}).setdefault("platform", "sleeper")
        snap = lambda s: (self.read.append(s), {"body": json.dumps(docs[s]).encode()})[1]
        monkeypatch.setattr(api, "snapshot", lambda srv: snap("cs2"))
        monkeypatch.setattr(api, "_adapter", lambda s: types.SimpleNamespace(snapshot=lambda srv, *a: snap(s)))
        monkeypatch.setattr(self_audit, "held_record", lambda sport, r: r["offer"].get("offer_id") == "o4")


def test_the_job_reads_only_boards_somebody_has_alerts_for(monkeypatch, tmp_path):
    b = Board(monkeypatch)
    monkeypatch.setenv("SCOUT_BACKGROUND_ALERTS", "1")
    monkeypatch.setenv("WHOP_API_KEY", "test")
    monkeypatch.setenv("WHOP_NOTIFICATION_EXPERIENCE_ID", "exp_test")
    assert wa.wanted_sports(tmp_path) == set() and wa.live_rows(None, wa.wanted_sports(tmp_path)) == [] and b.read == []
    wa.subscription(tmp_path, "m1", True, "user_test", ("soccer",), now=NOW)
    rows = wa.live_rows(None, wa.wanted_sports(tmp_path, NOW))
    assert b.read == ["soccer"] and rows and {r["sport"] for r in rows} == {"soccer"}
    assert wa.wanted_sports(tmp_path, NOW + 40 * 86400) == set()                 # an expired one reads nothing


def test_slim_rows_are_the_same_rows_in_the_same_order(monkeypatch):
    Board(monkeypatch)
    slim = wa.live_rows(None)
    monkeypatch.setenv("SCOUT_ALERT_SLIM", "0")
    whole = wa.live_rows(None)
    assert [(r["sport"], r["offer"].get("offer_id")) for r in slim] == [(r["sport"], r["offer"].get("offer_id")) for r in whole]
    assert all("history" not in r for r in slim) and all("history" in r for r in whole)
    assert not any(r["offer"].get("offer_id") == "o4" for r in slim) and answers(slim) == answers(whole)


def test_somebody_who_subscribes_while_the_boards_are_read_is_not_flooded(monkeypatch, tmp_path):
    """Their sport's board was not read this minute: no baseline without it, so its lines are no "new" matches a minute later."""
    b = Board(monkeypatch)
    for i, r in enumerate(b.docs["cs2"]["records"] + b.docs["soccer"]["records"]):
        r["offer"].update(offer_id=f"o{i + 100}", revision=1)
    for k, v in (("SCOUT_BACKGROUND_ALERTS", "1"), ("WHOP_API_KEY", "test"), ("WHOP_NOTIFICATION_EXPERIENCE_ID", "exp_test")):
        monkeypatch.setenv(k, v)
    state = lambda m: {"prefs": {"researchHub": {"alerts": [{"name": "All", "filters": {"minGrade": "all"}}]}}}
    sent = []

    def minute(at, late=None):
        sports = wa.wanted_sports(tmp_path, at)
        rows = wa.live_rows(None, sports)
        if late:
            wa.subscription(tmp_path, "m2", True, "user_two", (late,), now=at)
        return wa.tick(tmp_path, state, rows, lambda d: True, send=lambda *a, **k: sent.append(a) or "queued", now=at, sports=sports)
    wa.subscription(tmp_path, "m1", True, "user_one", ("soccer",), now=NOW)
    minute(NOW, late="cs2")
    minute(NOW + 60)
    minute(NOW + 120)
    assert sent == []
    with wa.connect(tmp_path) as db:
        assert {r[0] for r in db.execute("SELECT member FROM baselines")} == {"m1", "m2"}
        assert db.execute("SELECT count(*) FROM seen WHERE member='m2'").fetchone()[0] > 0
