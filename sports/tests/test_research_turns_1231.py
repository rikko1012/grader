"""Research files and role averages share 27 idle seconds: neither may starve the other, whatever restarts or fails."""
from datetime import datetime, timedelta, timezone
import json
import os
import sqlite3
import time
from types import SimpleNamespace

import pytest

from offer_contracts.research import Catalog
from sports import research_catalog as reader, research_publish as pub, role_publish
from sports.new_sports import handoff, history, store

SWITCH = "SPORTS_RESEARCH_TURNS_1231"
T0 = 1_798_700_000
HOUR = 3600


class Killed(BaseException):
    """The process is gone: nothing after it runs, not even a finally block of the job."""


class World:
    """The import job on a fake clock. Only files survive from one pass to the next, as in a new process."""

    def __init__(self, monkeypatch, tmp_path):
        self.now, self.base = T0, time.monotonic() + 1e6
        self.role, self.cost, self.broken, self.kill, self.fails = 27, {}, {}, set(), 2
        self.passes, self.current = [], None
        clock = SimpleNamespace(time=lambda: self.now, time_ns=lambda: int(self.now * 1e9),
                                monotonic=lambda: self.base + self.now - T0)
        for m in (pub, role_publish, handoff, reader):
            monkeypatch.setattr(m, "time", clock)
        monkeypatch.setattr(reader.config, "DATA_DIR", tmp_path)
        for name, value in (("SCOUT_NEW_SPORTS_IMPORT", "1"), ("SCOUT_NEWSPORT_MEMBER_SNAPSHOT", "1"),
                            ("SCOUT_RESEARCH_1220", "1"), ("SCOUT_ROLE_AVERAGES", "1"), (SWITCH, "1"),
                            ("SPORTS_RESEARCH_STEPS_1231", "0")):       # test_research_steps_1231 turns it on
            monkeypatch.setenv(name, value)
        self.drained = dict(applied=0, errors=0, added=0)
        monkeypatch.setattr(handoff, "drain", lambda *_: dict(self.drained))
        monkeypatch.setattr(pub, "_rss_mb", lambda: 40)
        write = role_publish._write

        def stamped(path, data):
            write(path, data)
            os.utime(path, (self.now, self.now))
        monkeypatch.setattr(role_publish, "_write", stamped)
        monkeypatch.setattr(role_publish, "run", self._role)
        monkeypatch.setattr(reader, "build", self._build)
        end = pub._end if hasattr(pub, "_end") else None
        if end:
            monkeypatch.setattr(pub, "_end", lambda *a: None if self.dead else end(*a))
        self.dead = False

    def _role(self, seconds):
        self.current["order"].append("roles")
        self.now += min(self.role, seconds)
        return {}

    def _build(self, sport, at, deadline, zones=None, guard=None):
        self.current["order"].append(sport)
        if sport in self.kill:
            self.now += 5
            self.dead = True
            raise Killed
        if sport in self.broken:
            self.now += self.fails
            reader.failed = self.broken[sport]
            return None
        self.now += self.cost.get(sport, 8)
        if reader.time.monotonic() >= deadline:
            self.now = T0 + deadline - self.base
            reader.failed = "time"
            return None
        c = Catalog(sport, at, "Fixture")
        c.add("p", "Made Up", "A", "B", "", "g", at - HOUR, {"x": 1})
        return c.finish()

    def pass_(self, gap=60):
        self.current = {"order": [], "start": self.now}
        self.dead = False
        try:
            handoff.main()
        except Killed:
            pass
        self.current["took"] = self.now - self.current["start"]
        self.passes.append(self.current)
        self.now += gap
        return self.current

    def file(self, sport, age):
        pub.folder().mkdir(parents=True, exist_ok=True)
        path = pub.folder() / (sport + ".json")
        path.write_bytes(b"{}")
        os.utime(path, (self.now - age, self.now - age))

    def new(self):
        return {sp for sp in pub.SPORTS if (pub.folder() / (sp + ".json")).exists()
                and (pub.folder() / (sp + ".json")).stat().st_mtime >= T0}

    def last(self):
        return json.loads((pub.folder() / "turns.json").read_bytes())


@pytest.fixture
def world(monkeypatch, tmp_path):
    return World(monkeypatch, tmp_path)


def test_a_slow_role_job_cannot_starve_research_and_not_the_other_way_round(world, monkeypatch):
    for sp in pub.SPORTS:
        world.file(sp, 8 * HOUR)
    for _ in range(20):
        world.pass_()
    assert world.new() == set(pub.SPORTS)
    assert sum("roles" in p["order"] for p in world.passes) >= 10
    assert all("roles" in a["order"] + b["order"] for a, b in zip(world.passes, world.passes[1:]))
    assert max(p["took"] for p in world.passes) <= 27                    # both together, never more than today


def test_switch_off_is_the_former_job(world, monkeypatch):
    monkeypatch.setenv(SWITCH, "0")
    for sp in pub.SPORTS:
        world.file(sp, 8 * HOUR)
    for _ in range(20):
        assert world.pass_()["order"] == ["roles"]
    assert not world.new()
    world.role, world.broken = 0, {"nhl": "size"}
    out = pub.run(27)
    assert out == {"nba": "published", "nhl": "pending", "cbb": "pending"}      # 18 seconds, no reason named
    assert (pub.folder() / "cursor").read_text() == "3"
    assert not (pub.folder() / "turns.json").exists() and not (pub.folder() / "first").exists()
    assert "last" not in pub.diagnostics(out)


def test_the_file_nearest_to_its_end_goes_first(world):
    ages = dict(nhl=17, nba=10, soccer=9, tennis=8, nfl=7.9, valorant=7.8, cod=7.7, wnba=7.6, mlb=2)
    for sp, hours in ages.items():
        world.file(sp, hours * HOUR)                                     # cbb and cfb have none
    world.role = 0
    while len(world.new()) < 10:
        world.pass_()
        assert len(world.passes) < 12
    done = [sp for p in world.passes for sp in p["order"] if sp != "roles"]
    done = list(dict.fromkeys(done))
    assert done == ["nhl", "nba", "soccer", "tennis", "nfl", "valorant", "cod", "wnba", "cbb", "cfb"]
    assert "mlb" not in done                                             # two hours old: not due


def _researched(world, passes):
    return [sp for _ in range(passes) for sp in world.pass_()["order"] if sp != "roles"]


def test_a_file_still_in_use_but_near_its_end_goes_before_lost_ones_between_its_steps_too(world):
    for sp in pub.SPORTS:
        world.file(sp, 40 * HOUR)                                        # lost for the readers already
    os.unlink(pub.folder() / "cfb.json")
    world.file("nhl", 19 * HOUR)
    world.file("mlb", 18 * HOUR - 1800)                                  # not near its end yet
    world.cost, world.fails = dict.fromkeys(pub.SPORTS, 25), 25
    world.broken = {"nhl": "step"}
    # Three steps, then a turn of another sport, whatever restarts between the passes.
    assert _researched(world, 16) == ["nhl", "nhl", "nhl", "nba", "nhl", "nhl", "nhl", "cbb"]
    world.broken = {}
    assert _researched(world, 4) == ["nhl", "nfl"] and "nhl" in world.new()
    assert "rush" not in str(world.last())                               # the turn of another sport ends the count


def test_the_oldest_file_in_use_leads_and_a_lost_one_has_no_privilege(world):
    for sp in pub.SPORTS:
        world.file(sp, 1)
    for sp, hours in dict(nba=18.5, nhl=23, wnba=20, tennis=24.5, cod=9).items():
        world.file(sp, hours * HOUR)
    world.cost = dict.fromkeys(pub.SPORTS, 25)
    assert _researched(world, 10) == ["nhl", "wnba", "nba", "tennis", "cod"]


def test_a_file_near_its_end_waits_after_a_failure_and_goes_on_alone_when_nobody_else_is_due(world):
    for sp in pub.SPORTS:
        world.file(sp, 1)
    world.file("nhl", 19 * HOUR)
    world.broken = {"nhl": "bad_row"}
    assert _researched(world, 8) == ["nhl"]                              # 900 seconds, near its end or not
    world.now += 900
    world.broken = {"nhl": "step"}
    assert _researched(world, 14) == ["nhl"] * 7
    ledger = world.last()
    ledger["nhl"]["rush"] = ledger["mlb"] = {"rush": "x", "turn": 1}
    (pub.folder() / "turns.json").write_text(json.dumps(ledger))
    world.broken = {}
    assert _researched(world, 2) == ["nhl"] and "nhl" in world.new()


def test_restarts_never_reset_the_order(world):
    for i, sp in enumerate(pub.SPORTS):
        world.file(sp, (20 - i) * HOUR)
    world.kill = {"nba"}                                                 # a stop (or the memory limit) in every nba build
    for _ in range(26):
        world.pass_()
    assert world.new() == set(pub.SPORTS) - {"nba"}
    first = [p["order"][0] for p in world.passes]
    assert first[:4] == ["roles", "nba", "roles", "nhl"]                 # its turn is spent, the next sport follows
    assert first.count("nba") <= 4 and first.count("roles") >= 13
    assert pub.diagnostics({})["last"]["nba"]["result"] in ("interrupted", "started")
    world.kill = set()
    world.now += 1000
    world.pass_(), world.pass_()
    assert "nba" in world.new()


def test_a_sport_that_always_fails_blocks_nobody_and_is_not_repeated_every_pass(world):
    for sp in pub.SPORTS:
        world.file(sp, 8 * HOUR)
    os.unlink(pub.folder() / "cfb.json")
    world.file("nba", 23 * HOUR)
    world.broken = {"cfb": "size", "nba": "bad_row"}
    for _ in range(20):
        world.pass_()
    assert world.new() == set(pub.SPORTS) - {"cfb", "nba"}
    tried = [p["order"] for p in world.passes]
    assert 1 <= sum("nba" in o for o in tried) <= 3
    last = world.last()
    assert last["cfb"]["result"] == "size" and last["nba"]["result"] == "bad_row"
    assert (pub.folder() / "nba.json").read_bytes() == b"{}"             # the earlier file stays
    journal = pub.diagnostics({})["last"]
    assert journal["cfb"]["result"] == "size" and set(journal["cfb"]) == {"at", "result", "seconds", "mb"}


def test_a_build_cut_by_a_short_rest_keeps_its_place_for_a_turn_of_its_own(world):
    for sp in pub.SPORTS:
        world.file(sp, 1)
    world.file("nhl", 17 * HOUR)
    world.file("wnba", 9 * HOUR)
    world.role, world.cost = 18, {"nhl": 20, "wnba": 6}                  # role averages leave 9 seconds
    assert world.pass_()["order"] == ["roles", "nhl"]
    assert world.last()["nhl"]["result"] == "time" and world.last()["nhl"]["held"]
    assert world.pass_()["order"][0] == "nhl"
    assert "nhl" in world.new()                                          # 20 seconds fit: more than the former 18
    world.cost["nhl"] = 40
    world.file("nhl", 17 * HOUR)
    world.file("wnba", 9 * HOUR)
    world.role = 27
    orders = [world.pass_()["order"] for _ in range(4)]
    assert orders == [["roles"], ["nhl"], ["roles"], ["wnba"]]           # a full turn that was not enough is a turn


def test_every_long_build_gets_a_whole_turn_in_the_order_of_waiting(world):
    for i, sp in enumerate(pub.SPORTS):
        world.file(sp, (20 - i) * HOUR)
    world.role, world.cost = 5, dict.fromkeys(pub.SPORTS, 24)            # fits only into a turn of its own
    order = []
    for _ in range(22):
        before = world.new()
        world.pass_()
        order += sorted(world.new() - before)
    assert order == list(pub.SPORTS)


def test_an_import_uses_no_turn_and_role_averages_have_the_pass_when_nothing_is_due(world):
    for sp in pub.SPORTS:
        world.file(sp, 8 * HOUR)
    world.pass_()
    world.drained["applied"] = 2
    for _ in range(5):
        assert world.pass_()["order"] == []
    world.drained["applied"] = 0
    assert world.pass_()["order"][0] != "roles"
    for sp in pub.SPORTS:
        world.file(sp, 1)
    assert world.pass_()["order"] == ["roles"] and world.pass_()["order"] == ["roles"]


def test_unreadable_order_files_start_a_new_round(world):
    for sp in pub.SPORTS:
        world.file(sp, 8 * HOUR)
    for bad in (b"", b"[1]", b'{"nba":{"turn":"x"},"nhl":7,"other":{"turn":1}}', b"\xff\xfe", b"9" * 20000):
        (pub.folder() / "turns.json").write_bytes(bad)
        (pub.folder() / "first").write_bytes(bad)
        assert pub._ledger() == {}
        world.pass_(), world.pass_()
    assert len(world.new()) == len(pub.SPORTS)


# ------------------------------------------------------------------------------- why a build failed

@pytest.fixture
def league(monkeypatch, tmp_path):
    monkeypatch.setattr(reader.config, "DATA_DIR", tmp_path)
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setenv(SWITCH, "1")
    monkeypatch.setattr(pub, "SPORTS", ("wnba",))
    now = datetime.now(timezone.utc)
    path = tmp_path / "new_sports" / "wnba" / "history.db"
    store.append(path, [history._row("wnba", "espn", 3, 7, "Made Up", "AAA", "BBB", (now - timedelta(days=2)).isoformat(),
                                     (now - timedelta(days=1)).isoformat(), {"pts": 8, "min": 23}, completed=True)])
    return path


def _bad_row(path):
    con = sqlite3.connect(path)
    con.execute("UPDATE observations SET payload='{\"private\": '")
    con.commit()
    con.close()


@pytest.mark.parametrize("word", ["time", "size", "archive", "bad_row", "storage", "skipped_memory", "no_players",
                                  "no_file", "published"])
def test_the_reason_of_a_failed_build_is_kept_as_a_fixed_word(league, monkeypatch, word):
    if word == "time":
        # As the progress handler ends a long read: a database error once the time is over.
        def slow(*a):
            clock = time.monotonic() + 100
            monkeypatch.setattr(reader, "time", SimpleNamespace(monotonic=lambda: clock))
            raise sqlite3.OperationalError("interrupted")
        monkeypatch.setattr(reader, "_other", slow)
    elif word == "size":
        monkeypatch.setattr(reader, "_MAX_RECORDS", 0)
    elif word == "archive":
        monkeypatch.setattr(reader.source_archive, "_relevant", lambda *a: [object()])
    elif word == "bad_row":
        _bad_row(league)
    elif word == "storage":
        monkeypatch.setattr(reader, "_reader", lambda *a: (_ for _ in ()).throw(sqlite3.DatabaseError("private")))
    elif word == "skipped_memory":
        monkeypatch.setattr(reader, "_other", lambda *a: (_ for _ in ()).throw(MemoryError()))
    elif word == "no_players":
        monkeypatch.setattr(reader, "_other", lambda *a: None)
    elif word == "no_file":
        os.unlink(league)
    assert pub.run(9) == {"wnba": word}
    row = json.loads((pub.folder() / "turns.json").read_bytes())["wnba"]
    assert row["result"] == word and "private" not in str(row)
    assert (pub.folder() / "wnba.json").exists() is (word == "published")
