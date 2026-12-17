"""SPORTS_BOARD_READ_1217 (sports/board_read.py): the board build reads fewer pages and writes the same bytes."""
import sqlite3
from contextlib import closing
from dataclasses import fields, replace

import pytest

from sports import board_read, contracts, slate_read, snapshots, store
from sports.contracts import Membership, Player, SideQuote, Team
from sports.tests import helpers as h
from sports.tests.test_line_correctness import at, t
from sports.tests.test_ui_snapshots import BRUNSON, KAT, _fc_consistent

FLAG = "SPORTS_BOARD_READ_1217"
EV, EV2, OFF = "nba:espn:1", "nba:espn:2", "nba:espn:unlisted"


def _chains(c):
    """Every way an identity's current revision can differ from its newest slate revision."""
    root = h.offer()
    for oid in ("kept", "withdrawn", "reopened", "remap", "leaves", "late", "a:r2:0123456789", "nogame"):
        store.put(c, at(replace(root, offer_id=oid), 0))
    store.put(c, at(replace(root, offer_id="kept", line=15.5), 5))
    store.put(c, at(replace(root, offer_id="a:r2:0123456789", line=11.5), 6))         # a key that looks like a revision
    for oid in ("reopened", "withdrawn"):
        store.put(c, at(replace(root, offer_id=oid, availability="removed"), 5))
    store.put(c, at(replace(root, offer_id="reopened", line=3.5), 20))
    store.put(c, at(replace(root, offer_id="remap", event_id=OFF), 10))
    store.put(c, at(replace(root, offer_id="remap", event_id=EV2), 25))
    store.put(c, at(replace(root, offer_id="leaves", event_id=OFF), 12))
    store.put(c, at(replace(root, offer_id="nogame", event_id=None), 14))
    store.put(c, at(replace(root, offer_id="late", line=8), 15))
    assert store.put(c, at(replace(root, offer_id="late", line=9), 10))["status"] == "late"
    store.put(c, at(replace(root, platform="oddsapi", offer_id="x:y"), 3))            # these two ids read the same
    store.put(c, at(replace(root, platform="oddsapi:x", offer_id="y", line=2.5), 3))


@pytest.mark.parametrize("cut", [1, 5, 6, 11, 13, 19, 23, 28, 40])
@pytest.mark.parametrize("forward", [False, True])
def test_the_slate_read_is_the_previous_one_also_while_newer_rows_arrive(cut, forward, monkeypatch):
    """Every cut before 25 leaves rows known AFTER as_of in the store: what a collector beside the build writes."""
    with closing(store.connect()) as c:
        _chains(c)
        for slate in ([], [EV], [EV2], [EV, EV2], [EV, EV, EV2]):
            monkeypatch.setenv(FLAG, "0")
            assert slate_read.offers(c, "nba", slate, t(cut)) is None
            old, ledger = slate_read.current(c, "nba", slate, t(cut), forward=forward)
            monkeypatch.setenv(FLAG, "1")
            rows, rids = slate_read.offers(c, "nba", slate, t(cut), forward=forward)
            assert rows == old
            assert slate_read.current(c, "nba", slate, t(cut), forward=forward) == (old, ledger)
            if forward:
                continue
            now = {(o.platform, o.offer_id) for _, o, _ in old}
            older = board_read.Revisions(c, rids, sorted(now))
            for rid, in [tuple(r) for r in c.execute("SELECT record_id FROM records WHERE kind='offer'")] + [("offer:x:gone:r1:ab",), ("odd id",)]:
                want = ledger.get(rid)
                want = want if want and want[:2] in now else None
                got = older.current(rid)
                assert ((*got[0], got[1]) if got and older.holds(rid) else None) == want, rid


def test_a_historical_read_and_a_store_without_the_indexes_keep_the_previous_reader(monkeypatch):
    with closing(store.connect()) as c:
        _chains(c)
        monkeypatch.setattr(board_read, "FUTURE_MAX", 2)
        assert slate_read.offers(c, "nba", [EV], t(1)) is None
        assert len(slate_read.current(c, "nba", [EV], t(1), forward=True)[0]) == 8
        assert slate_read.offers(c, "nba", [EV], t(40)) is not None
        c.execute("DROP INDEX records_current_league")
        assert not board_read.ready(c) and slate_read.offers(c, "nba", [EV], t(40)) is None


def test_the_current_revision_is_found_without_visiting_a_stored_row():
    with closing(store.connect()) as c:
        _chains(c)
        seen = []
        c.set_trace_callback(seen.append)
        board_read.heads(c, "nba", board_read.slate_rids(c, [EV], t(40)), t(40))
        c.set_trace_callback(None)
        sql = [s for s in seen if "FROM records" in s]
        plans = [" ".join(r[3] for r in c.execute("EXPLAIN QUERY PLAN " + q)) for q in sql]
        assert "COVERING INDEX records_event" in plans[0] and "COVERING INDEX records_current_league" in plans[1]
        assert len(sql) == 3 and not any("SCAN records" in p or "TEMP B-TREE" in p for p in plans)


def test_record_is_from_dict():
    off = h.offer(sides=(SideQuote("over", True, "decimal", price=1.9), SideQuote("under", False)),
                  liquidity=(("volume", 3), ("open_interest", 4)), extras=(("ud", 1.5),))
    fc = h.forecast(distribution=(("family", "pmf"), ("pmf", (0.2, 0.8)), ("lo", 3)), reason_codes=("a", "b"))
    team = Team(team_id="nba:team:espn:1", league="nba", abbr="A", name="B", aliases=(contracts.Alias("x", "y"),),
                source_ids=(contracts.SourceId("espn", "1"),))
    import json
    for rec in (off, fc, team, h.event(), h.stat(), Player(player_id=KAT, league="nba", name="K")):
        d = json.loads(json.dumps(rec.to_dict(), default=str))
        assert board_read.record(d) == contracts.from_dict(d) and type(board_read.record(d)) is type(rec)
        assert repr(board_read.record(d)) == repr(contracts.from_dict(d))
    d = json.loads(json.dumps(off.to_dict()))
    for change in ({"extras": None}, {"event_ref": ["a", ["b"]]}, {"sides": []}, {"new_field": 1}):
        x = {**d, **change}
        assert repr(board_read.record(x)) == repr(contracts.from_dict(x))
    d.pop("extras")                                                            # a row from before the field existed
    assert board_read.record(d) == contracts.from_dict(d)
    raw = json.loads(json.dumps(fc.to_dict()))
    assert board_read.forecast_key(board_read.record(raw), raw) == store.forecast_key(contracts.from_dict(raw))
    raw.pop("research_only")
    assert board_read.forecast_key(contracts.from_dict(raw), raw) == store.forecast_key(contracts.from_dict(raw))


def _rebuilt(fc, **kw):
    """The same forecast under the id its own content gives."""
    kept = {f.name: getattr(fc, f.name) for f in fields(fc) if f.name not in ("forecast_id", "schema_version")}
    return type(fc).build(**{**kept, **kw})


def _store(con):
    for x in h.NBA_TEAMS:
        store.put(con, Team(team_id=f"nba:team:espn:{x['id']}", league="nba", abbr=x["abbr"], name=x["name"], observed_at=h.T0,
                            known_at=h.T0))
    store.put(con, h.event())
    store.put(con, h.event(eid=EV2, home=h.CHI, away=h.MIL))
    for pid, name in ((KAT, "Karl-Anthony Towns"), (BRUNSON, "Jalen Brunson")):
        store.put(con, Player(player_id=pid, league="nba", name=name, position="C", status="active", observed_at=h.T0, known_at=h.T0))
        store.put(con, Membership(player_id=pid, team_id=h.NY, valid_from="2026-07-01T00:00:00Z", source="espn", observed_at=h.T0,
                                  known_at=h.T0))
        for i in range(70):                                                     # more games than a card keeps
            eid, day = f"nba:espn:9{i:02d}", f"2026-{7 + i // 28:02d}-{i % 28 + 1:02d}"
            store.put(con, h.event(eid=eid, start=f"{day}T23:00:00Z", status="final", observed_at=f"{day}T23:30:00Z", known_at=f"{day}T23:30:00Z"))
            for part in ("reb", "pts", "ast"):
                s = h.stat(pid=pid, part=part, value=float(i % 9 + len(part)), eid=eid, observed_at=f"{day}T23:40:00Z")
                store.put(con, replace(s, source="espn_gamelog"))
                if i % 2:
                    store.put(con, replace(s, value=s.value + 1))                              # the box score beats the log
                    store.put(con, replace(s, value=s.value + 2, observed_at=f"{day}T23:50:00Z", known_at=f"{day}T23:50:00Z"))
                    store.put(con, replace(s, scope="q1", includes_overtime="no"))
                    if i % 3 == 0:                                                             # an older copy arriving late
                        assert store.put(con, replace(s, value=s.value + 30, observed_at=f"{day}T23:30:00Z",
                                                      known_at=f"{day}T23:30:00Z"))["status"] == "late"
                if i % 13 == 0:
                    store.put(con, replace(s, final=False, observed_at=f"{day}T23:55:00Z", known_at=f"{day}T23:55:00Z"))
    for platform, variant in (("prizepicks", "standard"), ("underdog", "balanced"), ("fanduel", "main")):
        for pid in (KAT, BRUNSON):
            for k, line in enumerate((20.5, 21.5, 20.5)):                         # A -> B -> A
                o = h.offer(platform=platform, oid=f"{platform}:{pid[-3:]}", line=line, variant=variant, player_id=pid,
                            observed_at=f"2026-10-23T20:0{k}:00Z")
                if platform == "fanduel":
                    o = replace(o, sides=(SideQuote("over", True, "decimal", price=1.9), SideQuote("under", True, "decimal", price=1.95)))
                rid = store.put(con, o)["record_id"]
                if platform != "fanduel":
                    for mv in ("sm-1", "mi-1"):
                        fc = replace(_fc_consistent(rid, line=line), player_id=pid, model_version=mv, forecast_at=f"2026-10-23T20:1{k}:00Z")
                        fc = _rebuilt(fc)
                        store.put(con, fc)
                        if k == 0:                                                # made again later: re-confirmed
                            store.put(con, _rebuilt(fc, forecast_at="2026-10-23T20:20:00Z"))
    for k, e in enumerate((EV, OFF)):
        store.put(con, h.offer(oid="moved", event_id=e, observed_at=f"2026-10-23T20:0{k}:00Z"))
    for rung in (19.5, 21.5):
        store.put(con, h.kalshi_rung(rung, 0.4, 0.44))
    store.put(con, h.offer(oid="after", observed_at="2026-10-23T22:00:00Z"))       # stored while the build runs
    store.put(con, h.offer(platform="underdog", oid=f"underdog:{KAT[-3:]}", line=30.5, variant="balanced", observed_at="2026-10-23T22:00:00Z"))


def test_every_file_of_a_build_is_byte_identical(tmp_path, monkeypatch):
    now = "2026-10-23T21:00:00Z"
    monkeypatch.setattr(snapshots, "now_utc", lambda: now)
    out, asked = {}, {}
    with closing(store.connect()) as con:
        _store(con)
        for flag in ("0", "1"):
            monkeypatch.setenv(FLAG, flag)
            stored, real = [], slate_read.offers
            monkeypatch.setattr(slate_read, "offers", lambda *a, **k: (stored.append(real(*a, **k)), stored[-1])[1])
            snapshots.build(con, "nba", now=now, base=tmp_path / flag)
            monkeypatch.setattr(slate_read, "offers", real)
            asked[flag] = [x is not None for x in stored]
            root = tmp_path / flag
            out[flag] = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert asked == {"0": [False], "1": [True]}
    import json
    for files in out.values():                                              # the build's own timings
        m = json.loads(files["nba/manifest.json"])
        m["player_context"].pop("build_s")
        files["nba/manifest.json"] = {k: v for k, v in m.items() if k not in ("build_s", "build_rss_mb", "build_stage_s")}
    assert out["0"].keys() == out["1"].keys() and len(out["0"]) > 10
    for name in out["0"]:
        assert out["0"][name] == out["1"][name], name
    card = json.loads(out["1"][f"nba/players/{snapshots.safe_name(KAT)}.json"])
    assert card["history"]["games"] == snapshots.MAX_GAMES and card["history"]["sources"] == ["espn", "espn_gamelog"]
    lines = {q["platform"]: (q["line"], q["forecast_id"]) for r in card["markets"] for q in r["quotes"]}
    assert lines["underdog"][0] == 20.5 and lines["prizepicks"][1]               # not the row stored after `now`
    assert any(f.get("confirmed_at") for f in card["forecasts"].values())
    assert any(f.get("for_revision") for f in json.loads(out["1"]["nba/forecasts.json"])["forecasts"].values())


def test_a_temp_view_store_is_not_read_by_row_id():
    c = sqlite3.connect(":memory:")
    assert not board_read.ready(c) and not board_read.ready(object())
    c.close()
