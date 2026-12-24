"""Dec 21, 2026: HLTV's map-stats pages shut, no headshot count came for three days, and the watch said nothing to anybody. Now: played
maps without a headshot count a day after their match page was read. No matches = nothing waits = no alarm."""
import ops_freshness as of
import site_watch as sw
from tests.test_site_watch_1223 import T0, facts, judged


class Con:
    autocommit = True

    def __init__(self, row=None, fail=False):
        self.row, self.fail, self.sql = row, fail, []

    def cursor(self):
        return self

    __enter__ = cursor

    def __exit__(self, *a):
        return False

    def execute(self, q, args=None):
        self.sql.append(q)
        if self.fail and "map_headshots" in q:
            raise RuntimeError("canceling statement due to statement timeout")

    def fetchone(self):
        return self.row

    def fetchall(self):
        return []


def seen(check):
    f = facts(T0)
    if check is None:
        f["checks"]["checks"].pop("hltv_headshots")
    else:
        f["checks"]["checks"]["hltv_headshots"] = check
    return judged(f)["cs2_headshots"]


def test_the_read_is_bounded_and_says_how_many_wait():
    con = Con((12, "2026-12-21T14:59:50+00:00"))
    got = of.read_hltv_watermarks(con)["headshots"]
    assert got == {"waiting": 12, "since": "2026-12-21T14:59:50+00:00"}
    q = " ".join(con.sql[-1].split())
    assert "ORDER BY mm.matchid DESC LIMIT 2000" in q and "24 hours" in q and "SET statement_timeout" in con.sql[-2]
    s = seen(of.headshots_check(got))
    assert s.level == "wrong" and s.note == "12 maps wait for theirs"


def test_no_matches_means_no_alarm_and_a_few_maps_only_a_look():
    for n, level in ((0, "good"), (2, "good"), (3, "look"), (9, "look"), (10, "wrong"), (600, "wrong")):
        c = of.headshots_check(of.read_hltv_watermarks(Con((n, None)))["headshots"])
        assert seen(c).level == level and c["state"] == ("ok" if n < 3 else "warn"), n


def test_an_unread_database_is_unknown_never_good():
    c = of.headshots_check(of.read_hltv_watermarks(Con(fail=True))["headshots"])
    assert c["state"] == "warn" and c["error"]
    for c in (c, of.headshots_check(None), None):
        assert seen(c).level == "unknown"


def test_a_failed_read_leaves_the_shared_connection_clean():
    con, undone = Con(fail=True), []
    con.autocommit, con.rollback = False, lambda: undone.append(1)
    assert of._read_headshots(con)["error"] and undone == [1]


def test_the_switch_and_a_site_without_hltv(monkeypatch):
    assert seen(of.headshots_check(None, on=False)).level == "off"
    monkeypatch.setenv(of.HS_FLAG, "0")
    con = Con((40, None))
    assert "headshots" not in of.read_hltv_watermarks(con) and not any("map_headshots" in q for q in con.sql)
    assert seen(of.headshots_check({"waiting": 40, "since": None})).level == "off"


def test_the_public_sentence_is_fixed():
    r = sw.BY_ID["cs2_headshots"]
    assert r.wrong == "CS2 headshot counts have not arrived for more than a day, although matches are being read"
    assert not any(ch.isdigit() for ch in r.wrong.replace("CS2", ""))


def test_health_carries_the_check(monkeypatch):
    from datetime import datetime, timezone
    from types import SimpleNamespace
    monkeypatch.setattr(of, "_hltv_configured", lambda: True)
    monkeypatch.setattr(of, "collector_watermarks", lambda now, **k: {"hltv": {"headshots": {"waiting": 14, "since": "x"}}})
    c = of.collect(SimpleNamespace(STATS={"since": T0}), datetime.fromtimestamp(T0, timezone.utc))["hltv_headshots"]
    assert (c["state"], c["waiting"], c["look"], c["wrong"]) == ("warn", 14, 3, 10)
