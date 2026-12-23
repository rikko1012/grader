"""sports/board_keep.py: what a board build keeps never changes a byte of what the next one writes, and a build carries the
newest finished read of each app with that read's own time."""
import json
import shutil
from contextlib import closing
from dataclasses import replace

import pytest

from sports import board_keep, slate_read, snapshots, store
from sports.contracts import Membership, Player, Team
from sports.tests import helpers as h
from sports.tests.test_board_read_1217 import EV, EV2, OFF, _chains, _rebuilt, _store
from sports.tests.test_line_correctness import at, t
from sports.tests.test_ui_snapshots import BRUNSON, KAT, _fc_consistent

NEWCOMER = "nba:player:espn:77"


def _files(root):
    out = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file() and p.parent.name != "keep"}
    m = json.loads(out["nba/manifest.json"])
    m["player_context"].pop("build_s", None)
    steps = [x[0] for x in m["build_stage_s"]]
    out["nba/manifest.json"] = {k: v for k, v in m.items() if k not in ("build_s", "build_rss_mb", "build_stage_s")}
    return out, steps


@pytest.fixture
def world(tmp_path, monkeypatch):
    """con, and check(now, slate, games): a build on what earlier ones kept == a build from nothing, file for file."""
    clock = {"now": None}
    monkeypatch.setattr(snapshots, "now_utc", lambda: clock["now"])
    con = store.connect()
    _store(con)
    kept, n = tmp_path / "kept", [0]

    def check(now, slate="slate kept", games=None):
        clock["now"], n[0] = now, n[0] + 1
        if kept.exists():                                # both start from the same folder (a held prop is logged once, ...)
            shutil.copytree(kept, tmp_path / f"full{n[0]}", ignore=shutil.ignore_patterns("keep"))
        monkeypatch.setenv("SPORTS_BOARD_KEEP_1223", "0")
        snapshots.build(con, "nba", now=now, base=tmp_path / f"full{n[0]}")
        monkeypatch.setenv("SPORTS_BOARD_KEEP_1223", "1")
        snapshots.build(con, "nba", now=now, base=kept)
        (want, plain), (got, steps) = _files(tmp_path / f"full{n[0]}"), _files(kept)
        shown = got["nba/manifest.json"]["as_shown"]     # one shared store, first write wins: the second build has nothing new
        assert shown["new"] == 0 and shown == {**want["nba/manifest.json"]["as_shown"], "new": 0}
        got["nba/manifest.json"]["as_shown"] = want["nba/manifest.json"]["as_shown"]
        assert not any("kept" in s or "in full" in s for s in plain) and slate in steps, steps
        if games is not None:
            assert f"player games ({games} kept) took_s" in steps, steps
        assert got.keys() == want.keys() and len(want) > 10
        for name in want:
            assert got[name] == want[name], (n[0], name)
        shutil.rmtree(tmp_path / f"full{n[0]}")
        return {k: json.loads(v) if isinstance(v, bytes) else v for k, v in want.items() if k.endswith(".json")}
    yield con, check, kept / "nba"
    con.close()


def _offer(platform="prizepicks", pid=KAT, line=22.5, when="2026-10-23T21:01:00Z", **kw):
    variant = "balanced" if platform == "underdog" else "standard"
    return h.offer(platform=platform, oid=kw.pop("oid", f"{platform}:{pid[-3:]}"), line=line, variant=kw.pop("variant", variant),
                   player_id=pid, observed_at=when, **kw)


def _player(con, pid, name, team=h.NY, when="2026-10-23T21:02:00Z"):
    store.put(con, Player(player_id=pid, league="nba", name=name, position="G", status="active", observed_at=when, known_at=when))
    store.put(con, Membership(player_id=pid, team_id=team, valid_from="2026-07-01T00:00:00Z", source="espn", observed_at=when, known_at=when))


def test_every_file_is_the_same_through_a_night_of_changes(world):
    con, check, root = world
    check("2026-10-23T21:00:00Z", "slate read in full", "0 of 2")
    check("2026-10-23T21:00:30Z", games="2 of 2")                                       # nothing changed
    # a line moved, a price confirmed, a withdrawal; the rows _store dated 22:00 are still ahead of the clock
    store.put(con, _offer())
    store.put(con, _offer(line=20.5, pid=BRUNSON, when="2026-10-23T21:01:00Z"))         # seen again
    store.put(con, _offer("underdog", BRUNSON, 20.5, availability="removed"))
    got = check("2026-10-23T21:01:30Z", games="2 of 2")
    assert {q["line"] for r in json.loads((root / f"players/{snapshots.safe_name(KAT)}.json").read_bytes())["markets"]
            for q in r["quotes"] if q["platform"] == "prizepicks"} == {22.5}
    # an offer leaves the slate, one comes to it, a new player's first line, a forecast for the moved line
    rid = store.put(con, _offer(when="2026-10-23T21:02:00Z", line=23.5))["record_id"]
    store.put(con, _rebuilt(_fc_consistent(rid, line=23.5), player_id=KAT, model_version="sm-1", forecast_at="2026-10-23T21:02:10Z"))
    store.put(con, h.offer(oid="moved", event_id=EV, observed_at="2026-10-23T21:02:00Z"))
    store.put(con, _offer("fanduel", BRUNSON, 20.5, "2026-10-23T21:02:00Z", event_id=OFF, variant="main"))
    _player(con, NEWCOMER, "New Comer")
    store.put(con, _offer(pid=NEWCOMER, line=3.5, when="2026-10-23T21:02:00Z"))
    got = check("2026-10-23T21:03:00Z", games="2 of 3")
    assert got["nba/manifest.json"]["counts"]["players"] == 3
    # history: a new final, a corrected box score, a game's own record corrected - each for one player's games only
    day = "2026-10-22"
    store.put(con, h.event(eid="nba:espn:88", start=f"{day}T23:00:00Z", status="final", observed_at="2026-10-23T21:04:00Z", known_at="2026-10-23T21:04:00Z"))
    store.put(con, h.stat(pid=NEWCOMER, part="pts", value=31.0, eid="nba:espn:88", observed_at="2026-10-23T21:04:00Z"))
    got = check("2026-10-23T21:04:30Z", games="2 of 3")
    assert got[f"nba/history/{snapshots.safe_name(NEWCOMER)}.json"]["games"][0]["values"]["points"] == 31.0
    store.put(con, h.stat(pid=NEWCOMER, part="pts", value=32.0, eid="nba:espn:88", observed_at="2026-10-23T21:05:00Z"))
    got = check("2026-10-23T21:05:30Z", games="2 of 3")
    assert got[f"nba/history/{snapshots.safe_name(NEWCOMER)}.json"]["games"][0]["values"]["points"] == 32.0
    store.put(con, h.event(eid="nba:espn:88", home=h.CHI, start=f"{day}T22:00:00Z", status="final", observed_at="2026-10-23T21:06:00Z", known_at="2026-10-23T21:06:00Z"))
    got = check("2026-10-23T21:06:30Z", games="2 of 3")
    assert got[f"nba/history/{snapshots.safe_name(NEWCOMER)}.json"]["games"][0]["start_utc"] == f"{day}T22:00:00Z"
    # he was with that night's other team
    store.put(con, Membership(player_id=NEWCOMER, team_id=h.CHI, valid_from=f"{day}T22:00:00Z", valid_to=f"{day}T22:00:00Z",
                              source="espn_gamelog", observed_at="2026-10-23T21:07:00Z", known_at="2026-10-23T21:07:00Z"))
    check("2026-10-23T21:07:30Z", games="2 of 3")
    # the rows dated 22:00 become known: the line moves without a new row being stored
    got = check("2026-10-23T22:00:00Z", games="3 of 3")
    assert got["nba/manifest.json"]["counts"]["offers"] > 0
    lines = {q["platform"]: q["line"] for r in got[f"nba/players/{snapshots.safe_name(KAT)}.json"]["markets"] for q in r["quotes"]}
    assert lines["underdog"] == 30.5
    # a team renamed (its name stands in every game), a game added to the slate, the tip passed
    x = h.NBA_TEAMS[0]
    store.put(con, Team(team_id=h.NY, league="nba", abbr=x["abbr"], name="New Name", observed_at="2026-10-23T22:01:00Z", known_at="2026-10-23T22:01:00Z"))
    check("2026-10-23T22:01:30Z", games="0 of 3")
    store.put(con, h.event(eid=OFF, start="2026-10-24T00:30:00Z", observed_at="2026-10-23T22:02:00Z", known_at="2026-10-23T22:02:00Z"))
    check("2026-10-23T22:02:30Z", "slate read in full", "3 of 3")
    check("2026-10-23T23:00:30Z", games="3 of 3")                                      # started: off the board, still on the slate


def test_a_game_counts_from_its_start_on_without_a_new_row(world):
    con, check, root = world
    store.put(con, h.event(eid="nba:espn:66", start="2026-10-23T21:30:00Z", observed_at="2026-10-23T20:00:00Z"))
    store.put(con, h.stat(pid=KAT, part="pts", value=9.0, eid="nba:espn:66", observed_at="2026-10-23T20:30:00Z"))
    check("2026-10-23T21:00:00Z", "slate read in full", "0 of 2")
    check("2026-10-23T21:30:00Z", games="2 of 2")                                       # not before its start has passed
    got = check("2026-10-23T21:30:01Z", games="1 of 2")
    assert got[f"nba/history/{snapshots.safe_name(KAT)}.json"]["games"][0]["event_id"] == "nba:espn:66"


def test_what_was_kept_is_not_used_when_it_is_damaged_gone_old_or_from_other_code(world, monkeypatch):
    con, check, root = world
    keep = root / "keep"
    kat = root / "history" / f"{snapshots.safe_name(KAT)}.json"
    check("2026-10-23T21:00:00Z", "slate read in full", "0 of 2")
    for k, damage in enumerate((
            lambda: (keep / "slate.bin").write_bytes(b"odd"),
            lambda: (keep / "slate.bin").write_bytes((keep / "slate.bin").read_bytes()[:-3]),
            lambda: board_keep._save(keep / "slate.bin", ("another", "shape")),
            lambda: (keep / "slate.bin").unlink())):
        damage()
        check(f"2026-10-23T21:01:{k:02d}Z", "slate read in full", "2 of 2")
    (keep / "games.bin").write_bytes(b"")
    check("2026-10-23T21:02:00Z", games="0 of 2")
    kat.write_bytes(kat.read_bytes().replace(b'"home":false', b'"home":true ', 1))        # his own file changed under us
    check("2026-10-23T21:02:01Z", games="1 of 2")
    kat.unlink()
    check("2026-10-23T21:02:02Z", games="1 of 2")
    check("2026-10-23T21:02:03Z", games="2 of 2")
    monkeypatch.setenv("SPORTS_BOARD_KEEP_FULL_S", "0")                                  # the full run that comes every 3 h
    check("2026-10-23T21:02:04Z", "slate read in full", "0 of 2")
    monkeypatch.delenv("SPORTS_BOARD_KEEP_FULL_S")
    check("2026-10-23T21:02:05Z", games="2 of 2")
    monkeypatch.setattr(board_keep, "_code", lambda: "a new release")
    check("2026-10-23T21:02:06Z", "slate read in full", "0 of 2")
    check("2026-10-23T21:01:00Z", "slate read in full", "0 of 2")                        # an earlier time than the kept one
    check("2026-10-23T21:03:00Z", games="2 of 2")
    con.execute("DELETE FROM records WHERE kind = 'offer' AND source = 'fanduel'")       # archived: whole identities leave
    con.commit()
    check("2026-10-23T21:03:01Z", "slate read in full", "2 of 2")


def test_the_kept_slate_is_the_full_one_at_every_step(tmp_path):
    """The offer histories of the 1217 test, stored one row at a time and read while later rows are already there."""
    with closing(store.connect(tmp_path / "all.db")) as src, closing(store.connect(tmp_path / "grown.db")) as c:
        _chains(src, True)
        rows = [tuple(r) for r in src.execute("SELECT * FROM records ORDER BY rid")]
        used = []
        for step, cut in ((3, 1), (5, 1), (6, 6), (9, 6), (12, 9), (15, 13), (18, 13), (20, 19), (24, 21), (27, 24), (99, 26), (99, 40)):
            have = c.execute("SELECT COUNT(*) FROM records").fetchone()[0]
            c.executemany(f"INSERT INTO records VALUES ({','.join('?' * len(rows[0]))})", rows[have:step])
            c.commit()
            for league in ("nba", "nfl"):
                keep = board_keep.Slate(c, league, [EV, EV2], t(cut), tmp_path / league)
                got = slate_read.offers(c, league, [EV, EV2], t(cut), keep=keep)
                want = slate_read.offers(c, league, [EV, EV2], t(cut))
                assert got == want, (step, cut, league)
                keep.save()
                used.append(keep.used)
        assert used.count("kept") == len(used) - 2, used


def test_nothing_is_kept_without_the_1217_reader(world, monkeypatch, tmp_path):
    con, _, _ = world
    monkeypatch.setenv("SPORTS_BOARD_READ_1217", "0")
    snapshots.build(con, "nba", now="2026-10-23T21:00:00Z", base=tmp_path / "old")
    assert not (tmp_path / "old" / "nba" / "keep").exists()


# ------------------------------------------------------------------------------------------------- the newest finished read
def _read(when, line):
    """One Underdog read: KAT's line moved, Brunson's the same, stored in one transaction."""
    with closing(store.connect()) as c:
        store.put_many(c, [_offer("underdog", KAT, line, when), _offer("underdog", BRUNSON, 20.5, when)])


def _underdog(base):
    m = json.loads((base / "nba/manifest.json").read_bytes())
    card = json.loads((base / f"nba/players/{snapshots.safe_name(KAT)}.json").read_bytes())
    lines = [q["line"] for r in card["markets"] for q in r["quotes"] if q["platform"] == "underdog"]
    return m["sources"]["underdog"]["last_read_at"], lines, m


@pytest.fixture
def clock(monkeypatch):
    now = {"at": "2026-10-23T21:30:00Z"}
    monkeypatch.setattr(snapshots, "now_utc", lambda: now["at"])
    with closing(store.connect()) as con:
        _store(con)
        con.execute("DELETE FROM records WHERE known_at >= '2026-10-23T22:00:00Z'")
        con.commit()
        yield con, now


@pytest.mark.parametrize("on", ["1", "0"])
def test_a_read_that_finishes_while_the_build_runs_is_on_the_board(clock, tmp_path, monkeypatch, on):
    con, now = clock
    monkeypatch.setenv("SPORTS_BOARD_NEWEST_1223", on)
    real, calls = snapshots.forecast_detail.enrich, []

    def during(*a, **k):
        calls.append(1)
        now["at"] = f"2026-10-23T21:31:{len(calls):02d}Z"
        _read(now["at"], 24.5 + len(calls))                                             # one finishes during EVERY pass
        return real(*a, **k)
    monkeypatch.setattr(snapshots.forecast_detail, "enrich", during)
    snapshots.build(con, "nba", base=tmp_path / "b")
    stamp, lines, m = _underdog(tmp_path / "b")
    if on == "1":
        assert len(calls) == 2 and (stamp, lines) == ("2026-10-23T21:31:01Z", [25.5])    # once, never in a circle
        assert m["as_of"] == "2026-10-23T21:31:01Z"
    else:
        assert len(calls) == 1 and stamp < "2026-10-23T21:00:00Z" and lines == [20.5]


def test_a_fresh_board_is_not_started_again(clock, tmp_path, monkeypatch):
    con, now = clock
    _read("2026-10-23T21:29:00Z", 21.5)
    real, calls = snapshots.forecast_detail.enrich, []

    def during(*a, **k):
        calls.append(1)
        _read("2026-10-23T21:30:30Z", 25.5)
        return real(*a, **k)
    monkeypatch.setattr(snapshots.forecast_detail, "enrich", during)
    snapshots.build(con, "nba", base=tmp_path / "b")
    assert len(calls) == 1 and _underdog(tmp_path / "b")[:2] == ("2026-10-23T21:29:00Z", [21.5])
    monkeypatch.setenv("SPORTS_BOARD_NEWER_S", "10")
    monkeypatch.setenv("SPORTS_BOARD_NEWER_MAX_S", "0")                                 # too late in the run to start again
    snapshots.build(con, "nba", base=tmp_path / "b")
    assert len(calls) == 2


@pytest.mark.parametrize("on", ["1", "0"])
def test_the_stated_read_time_is_the_time_of_the_lines_shown(clock, tmp_path, monkeypatch, on):
    """A read stored between the build's clock and its offer read: before, the board stated that read's time and still showed
    the line the read had replaced."""
    con, now = clock
    monkeypatch.setenv("SPORTS_BOARD_NEWEST_1223", on)
    monkeypatch.setenv("SPORTS_BOARD_NEWER_S", "9999")
    real = snapshots._last_read

    def during(*a, **k):
        _read("2026-10-23T21:30:05Z", 25.5)
        return real(*a, **k)
    monkeypatch.setattr(snapshots, "_last_read", during)
    snapshots.build(con, "nba", base=tmp_path / "b")
    stamp, lines, _ = _underdog(tmp_path / "b")
    assert lines == [20.5]
    assert (stamp < "2026-10-23T21:00:00Z") is (on == "1")
    assert not con.in_transaction


def test_a_failed_build_lets_the_store_go(clock, tmp_path, monkeypatch):
    con, _ = clock

    def broken(*a, **k):
        raise RuntimeError("no")
    monkeypatch.setattr(snapshots, "_last_read", broken)
    with pytest.raises(RuntimeError):
        snapshots.build(con, "nba", base=tmp_path / "b")
    assert not con.in_transaction


def test_the_command_takes_its_time_from_the_store(clock, tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(snapshots, "build", lambda con, lg, now=None, **k: seen.append(now))
    monkeypatch.setattr(snapshots.flags, "require", lambda *_: None)
    snapshots.main(["build", "nba"])
    snapshots.main(["build", "nba", "--now", "2026-10-23T21:00:00Z"])
    monkeypatch.setenv("SPORTS_BOARD_NEWEST_1223", "0")
    snapshots.main(["build", "nba"])
    assert seen == [None, "2026-10-23T21:00:00Z", "2026-10-23T21:30:00Z"]


@pytest.mark.parametrize("strict", ["0", "1"])
@pytest.mark.parametrize("count_hardrock", ["0", "1"])
def test_a_row_with_several_lines_reads_each_book_quote_once_and_says_the_same(monkeypatch, strict, count_hardrock):
    import random
    from sports import market_view
    from sports.contracts import SideQuote
    from sports.model import market
    monkeypatch.setattr(market, "sighting_cap_on", lambda: strict == "1")
    monkeypatch.setenv("SPORTS_HARDROCK_COUNT", count_hardrock)
    rnd, asked, lines = random.Random(7), {"0": 0, "1": 0}, set()
    real, which = market.quote_prob, ["0"]

    def counted(*a, **k):
        asked[which[0]] += 1
        return real(*a, **k)
    monkeypatch.setattr(market, "quote_prob", counted)
    when = ["2026-10-23T19:30:00Z", "2026-10-23T19:55:00Z", "2026-10-23T20:00:00Z", "2026-10-23T20:02:00Z", "2026-10-23T20:09:00Z"]
    for _ in range(150):
        items = []
        for k in range(rnd.randint(1, 22)):
            pf = rnd.choice(["prizepicks", "underdog", "fanduel", "betrivers", "unibet_au", "bovada", "hardrockbet", "kalshi", "polymarket", "nobody"])
            line = rnd.choice([19.5, 20.5, 20.5, 21.5, 22.0, 24.5])
            if pf == "kalshi":
                o = h.kalshi_rung(line, 0.4, rnd.choice([0.43, 0.6]), oid=f"kalshi:{k}")
            else:
                price = {"price_format": "decimal", "price": rnd.choice([1.8, 1.9, 2.1])} if pf not in ("prizepicks", "underdog") else {}
                sides = (SideQuote("over", True, **price), SideQuote("under", rnd.random() < .8, **(price if rnd.random() < .8 else {})))
                variant = {"prizepicks": rnd.choice(["standard", "goblin"]), "underdog": rnd.choice(["balanced", "one_sided"])}.get(pf, "main")
                o = h.offer(platform=pf, oid=f"{pf}:{k}", line=line, sides=sides, variant=variant)
            seen, stored = rnd.choice(when), rnd.choice(when[:4])
            o = replace(o, observed_at=min(seen, stored), known_at=stored, source_updated_at=rnd.choice([None, *when]),
                        promotional=rnd.random() < .05, player_id=rnd.choice([o.player_id] * 9 + [BRUNSON]))
            items.append((f"r{k}", o, {"known_at": stored, "last_seen_at": rnd.choice([None, seen]), "last_source_updated_at": rnd.choice([None, *when])}))
        targets = [(rid, o) for rid, o, _ in items if o.platform != "kalshi" and rnd.random() < .7]
        lines.add(len({o.line for _, o in targets}))
        got = {}
        for flag in ("0", "1"):
            monkeypatch.setenv("SPORTS_BOARD_KEEP_1223", flag)
            which[0] = flag
            got[flag] = market_view.row_view(targets, items, h.event(), h.T0, "nba", 0.02, fallback=True)
        assert got["0"] == got["1"] and repr(got["0"]) == repr(got["1"])
    assert max(lines) >= 4 and 0 < asked["1"] < asked["0"] / 2
