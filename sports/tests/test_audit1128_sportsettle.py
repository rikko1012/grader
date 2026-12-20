"""audit 2026-11-28 (sportsettle): NBA / NFL settlement and learning-measurement correctness."""
from sports import adapters, settlement, store, worker
from sports.tests import helpers as h

KAT = "nba:player:espn:3134907"


def _fake_espn(monkeypatch, values):
    from sports import espn
    monkeypatch.setattr(espn, "summary_and_raw", lambda lg, eid, refresh=False: ({"completed": True}, None))

    def box(summ, lg, event_id, observed_at, **kw):
        b = adapters.Batch()
        if event_id in values:
            b.add(h.stat(pid=KAT, part="pts", value=values[event_id], eid=event_id, observed_at=observed_at))
        return b
    monkeypatch.setattr(adapters, "espn_box", box)


def _settled(con, oid):
    return [s for _, s in store.settlements(con) if s.offer_id == oid]


# ---------------------------------------------------------------- #1 superseded revision settled under its old event
def _moved_world(con):
    store.put(con, h.event(eid="nba:espn:A", start="2026-10-22T23:00:00Z"))
    store.put(con, h.event(eid="nba:espn:B", start="2026-10-23T23:00:00Z"))
    store.put(con, h.offer(oid="pp:1", event_id="nba:espn:A", line=20.5, observed_at="2026-10-22T20:00:00Z",
                           listed_start_utc="2026-10-22T23:00:00Z"))
    store.put(con, h.offer(oid="pp:1", event_id="nba:espn:B", line=22.5, observed_at="2026-10-22T21:00:00Z",
                           listed_start_utc="2026-10-23T23:00:00Z"))


def test_moved_offer_switch_off_settles_as_main_and_counts_it(monkeypatch):
    """SPORTS_SETTLE_CURRENT_REVISION=0 (the rollback; the pre-unpark-2 default): game A still settles the old revision and game B the
    new one (main's behaviour), but the run counts the moved offer with its old / new event ids for the owner."""
    monkeypatch.setenv("SPORTS_SETTLE_CURRENT_REVISION", "0")
    _fake_espn(monkeypatch, {"nba:espn:A": 30.0, "nba:espn:B": 10.0})
    with store.opened() as con:
        _moved_world(con)
        out = worker.settle_league(con, "nba", now="2026-10-24T06:00:00Z")
        sts = _settled(con, "pp:1")
    assert {s.event_id for s in sts} == {"nba:espn:A", "nba:espn:B"}          # both games settled it, as on main
    assert out["moved"] == 1 and out["moved_skipped"] == 0
    assert out["moved_examples"] == [{"platform": "prizepicks", "offer_id": "pp:1", "old_event": "nba:espn:A",
                                      "new_event": "nba:espn:B"}]


def test_moved_offer_count_failure_never_stops_settlement(monkeypatch):
    monkeypatch.setenv("SPORTS_SETTLE_CURRENT_REVISION", "0")
    _fake_espn(monkeypatch, {"nba:espn:A": 30.0, "nba:espn:B": 10.0})

    def boom(*a, **k):
        raise RuntimeError("db hiccup")
    monkeypatch.setattr(worker, "_current_offer_revisions", boom)
    with store.opened() as con:
        _moved_world(con)
        out = worker.settle_league(con, "nba", now="2026-10-24T06:00:00Z")
        sts = _settled(con, "pp:1")
    assert {s.event_id for s in sts} == {"nba:espn:A", "nba:espn:B"}
    assert out["moved"] == 0 and "db hiccup" in out["moved_error"]


def test_moved_offers_reach_the_settle_stages_file(monkeypatch):
    """admin ops serves settle_stages.json: the per-league moved count + examples ride along on both cmd_settle paths."""
    import argparse
    import json
    from sports import config
    monkeypatch.setenv("SPORTS_INGEST", "1")
    monkeypatch.setenv("SPORTS_SETTLE_CURRENT_REVISION", "0")
    ex = {"platform": "prizepicks", "offer_id": "pp:1", "old_event": "nba:espn:A", "new_event": "nba:espn:B"}
    monkeypatch.setattr(worker, "settle_league", lambda con, lg, ctx=None, **k: {
        "events": 1, "moved": 3, "moved_skipped": 0, "moved_examples": [ex] * 25, "moved_check_s": 0.1})
    from sports.model import learning
    monkeypatch.setattr(learning, "on_settled", lambda *a, **k: {})
    monkeypatch.setattr(worker, "_write_ledgers", lambda *a, **k: {})
    for i, no_post in enumerate((True, False)):
        with store.opened() as con:
            worker.cmd_settle(argparse.Namespace(leagues=["nba"], since=None, no_post=no_post, bucket_min=60 + i), con)
        st = json.loads((config.DATA_DIR / "settle_stages.json").read_text())
        m = st["moved_offers"]["nba"]
        assert m["moved"] == 3 and m["skip_on"] is False and len(m["examples"]) == worker.MOVED_EXAMPLES_MAX
        assert m["examples"][0] == ex


def test_offer_moved_to_another_game_settles_only_under_its_current_game(monkeypatch):
    """SPORTS_SETTLE_CURRENT_REVISION=1. pp:1 rev1 on game A (20.5), rev2 re-linked to game B (22.5). Both final. On
    main, game A still settled the old revision (store.offers(event_id=A) picks MAX(revision) among A's rows only), so
    the identity's settlement flipped between the two games' results."""
    monkeypatch.setenv("SPORTS_SETTLE_CURRENT_REVISION", "1")
    _fake_espn(monkeypatch, {"nba:espn:A": 30.0, "nba:espn:B": 10.0})
    with store.opened() as con:
        store.put(con, h.event(eid="nba:espn:A", start="2026-10-22T23:00:00Z"))
        store.put(con, h.event(eid="nba:espn:B", start="2026-10-23T23:00:00Z"))
        store.put(con, h.offer(oid="pp:1", event_id="nba:espn:A", line=20.5, observed_at="2026-10-22T20:00:00Z",
                               listed_start_utc="2026-10-22T23:00:00Z"))
        store.put(con, h.offer(oid="pp:1", event_id="nba:espn:B", line=22.5, observed_at="2026-10-22T21:00:00Z",
                               listed_start_utc="2026-10-23T23:00:00Z"))
        out = worker.settle_league(con, "nba", now="2026-10-24T06:00:00Z")
        sts = _settled(con, "pp:1")
    assert sts and {s.event_id for s in sts} == {"nba:espn:B"}
    assert {(s.side, s.status) for s in sts} == {("over", "loss"), ("under", "win")}
    assert out.get("moved") == 1 and out["moved_skipped"] == 1


def test_offer_that_stayed_on_its_game_still_settles(monkeypatch):
    monkeypatch.setenv("SPORTS_SETTLE_CURRENT_REVISION", "1")
    _fake_espn(monkeypatch, {"nba:espn:A": 30.0})
    with store.opened() as con:
        store.put(con, h.event(eid="nba:espn:A", start="2026-10-22T23:00:00Z"))
        store.put(con, h.offer(oid="pp:1", event_id="nba:espn:A", line=20.5, observed_at="2026-10-22T20:00:00Z"))
        store.put(con, h.offer(oid="pp:1", event_id="nba:espn:A", line=21.5, observed_at="2026-10-22T21:00:00Z"))
        out = worker.settle_league(con, "nba", now="2026-10-24T06:00:00Z")
        sts = _settled(con, "pp:1")
    assert {(s.side, s.status, s.line) for s in sts} == {("over", "win", 21.5), ("under", "loss", 21.5)}
    assert not out.get("moved")


def test_current_revision_check_reads_archived_offers(monkeypatch):
    """Catch-up settles games whose offers are archived (sports/archive.py): the current-revision check spans the
    archive (records_meta_all), so an archived moved offer is skipped and an archived unmoved one still settles."""
    from datetime import datetime, timezone
    from sports import archive
    monkeypatch.setenv("SPORTS_SETTLE_CURRENT_REVISION", "1")
    _fake_espn(monkeypatch, {"nba:espn:A": 30.0, "nba:espn:B": 10.0})
    with store.opened() as con:
        store.put(con, h.event(eid="nba:espn:A", start="2026-10-10T23:00:00Z"))
        store.put(con, h.event(eid="nba:espn:B", start="2026-10-11T23:00:00Z"))
        store.put(con, h.offer(oid="pp:1", event_id="nba:espn:A", line=20.5, observed_at="2026-10-10T20:00:00Z"))
        store.put(con, h.offer(oid="pp:1", event_id="nba:espn:B", line=22.5, observed_at="2026-10-10T21:00:00Z"))
        store.put(con, h.offer(oid="pp:2", event_id="nba:espn:A", line=25.5, observed_at="2026-10-10T20:00:00Z"))
        archive.run_pass(con, now=datetime(2026, 10, 24, 12, 0, tzinfo=timezone.utc))
        assert con.execute("SELECT COUNT(*) FROM records WHERE kind='offer'").fetchone()[0] == 0   # all archived
        worker.settle_league(con, "nba", now="2026-10-24T13:00:00Z", since="2026-10-01T00:00:00Z",
                             max_catchup=10 ** 6)
        one, two = _settled(con, "pp:1"), _settled(con, "pp:2")
    assert {s.event_id for s in one} == {"nba:espn:B"}
    assert {(s.side, s.status) for s in two} == {("over", "win"), ("under", "loss")}


# ---------------------------------------------------------------- #3 NBA zero-minute appearance voided as DNP
KEYS = ["minutes", "points", "fieldGoalsMade-fieldGoalsAttempted", "rebounds", "assists", "plusMinus"]


def _nba_body(rows):
    return {"header": {"competitions": [{"status": {"type": {"completed": True}}, "date": "2026-10-23T23:00Z"}]},
            "boxscore": {"players": [{"team": {"abbreviation": "OKC"}, "statistics": [{"keys": KEYS, "athletes": [
                {"athlete": {"id": aid, "displayName": nm}, "stats": st, **kw} for aid, nm, st, kw in rows]}]}]}}


def _settle_body(body, oid_lines):
    from sports import config, espn, identity
    lg = config.league("nba")
    summ = espn.parse_summary(body, "basketball")
    stored = adapters.espn_box(summ, lg, "nba:espn:1", "2026-10-24T06:00:00Z")
    settle = adapters.espn_box(summ, lg, "nba:espn:1", "2026-10-24T06:00:00Z", settle=True)
    ev = h.event(eid="nba:espn:1", status="final")
    out = {}
    for aid, stat, line in oid_lines:
        pid = identity.player_id("nba", aid)
        obs = {r.stat: r for r in settle.records if r.participant_id == pid}
        o = h.offer(oid=f"pp:{aid}:{stat}", player_id=pid, stat=stat, line=line)
        out[(aid, stat)] = {s.side: s.status for s in settlement.settle_offer(o, obs, ev, "2026-10-24T06:00:00Z")}
    return summ, stored, out


def test_zero_minute_appearance_settles_and_never_entered_still_voids():
    """Real ESPN shapes (2026-11 NBA boxes, checked against the play-by-play): Isaiah Joe MIN "0" with enter / exit
    plays (appeared: graded wherever the platform rule counts it), Dillon Jones MIN "--" with no plays (never entered:
    void)."""
    zeros = ["0", "0-0", "1", "0", "0"]
    body = _nba_body([("111", "Isaiah Joe", ["0"] + zeros, {}), ("222", "Dillon Jones", ["--"] + zeros[:1] +
                      ["0-0", "0", "0", "0"], {}), ("333", "Benched Guy", [], {"didNotPlay": True, "reason": "DNP"})])
    summ, stored, out = _settle_body(body, [("111", "rebounds", 0.5), ("111", "points", 1.5), ("222", "points", 1.5),
                                            ("333", "points", 1.5)])
    assert out[("111", "rebounds")] == {"over": "win", "under": "loss"}       # one rebound in 0 printed minutes
    assert out[("111", "points")] == {"over": "loss", "under": "win"}
    assert out[("222", "points")] == {"over": "void", "under": "void"}
    assert out[("333", "points")] == {"over": "void", "under": "void"}
    # the stored observations (history / board readers) are unchanged: the cameo is still typed did_not_play there
    joe = {r.participation for r in stored.records if r.participant_id.endswith(":111")}
    assert joe == {"did_not_play"}
    assert all(r["played"] is False for r in summ["players"]["isaiah joe"])


def _cameo_world(monkeypatch, con):
    from sports import espn, identity
    zeros = ["0", "0-0", "1", "0", "0"]
    summ = espn.parse_summary(_nba_body([("111", "Isaiah Joe", ["0"] + zeros, {}),
                                         ("444", "Starter", ["30", "12", "4-9", "5", "2", "3"], {})]), "basketball")
    monkeypatch.setattr(espn, "summary_and_raw", lambda lg, eid, refresh=False: (summ, None))
    joe, st = identity.player_id("nba", "111"), identity.player_id("nba", "444")
    store.put(con, h.event(eid="nba:espn:1", start="2026-10-23T23:00:00Z"))
    for plat, pre in (("prizepicks", "pp"), ("underdog", "ud"), ("kalshi", "kalshi")):
        store.put(con, h.offer(oid=f"{pre}:joe", platform=plat, player_id=joe, stat="rebounds", line=0.5))
        store.put(con, h.offer(oid=f"{pre}:st", platform=plat, player_id=st, stat="rebounds", line=4.5))
    worker.settle_league(con, "nba", now="2026-10-24T06:00:00Z")
    res = {}
    for oid in ("pp:joe", "ud:joe", "kalshi:joe", "pp:st", "ud:st", "kalshi:st"):
        cur = {}
        for s in _settled(con, oid):                    # oldest revision first: keep the current one per side
            cur[s.side] = (s.status, s.rule_version)
        res[oid] = cur
    return res


def test_settle_league_cameo_by_platform_default(monkeypatch):
    """Default (SPORTS_SETTLE_ENTERED_PP unset): Kalshi grades the 0-minute cameo (NBAPTS settles on the stats of anyone
    who played) with the entered suffix on its rule_version; PrizePicks (league chart unverified) and Underdog void,
    with their exact base rule. A normal player in the same game keeps the exact base rule on every platform."""
    monkeypatch.delenv("SPORTS_SETTLE_ENTERED_PP", raising=False)
    with store.opened() as con:
        r = _cameo_world(monkeypatch, con)
        stored = {store._rec(x).participation for x in con.execute("SELECT * FROM records WHERE kind='stat'")
                  if store._rec(x).participant_id.endswith(":111")}
    K, PP, UD = (settlement.SETTLE_RULES[p] for p in ("kalshi", "prizepicks", "underdog"))
    assert r["kalshi:joe"] == {"over": ("win", K + settlement.ENTERED_RULE["kalshi"]),
                               "under": ("loss", K + settlement.ENTERED_RULE["kalshi"])}
    assert r["pp:joe"] == {"over": ("void", PP), "under": ("void", PP)}
    assert r["ud:joe"] == {"over": ("void", UD), "under": ("void", UD)}
    assert r["kalshi:st"] == {"over": ("win", K), "under": ("loss", K)}
    assert r["pp:st"] == {"over": ("win", PP), "under": ("loss", PP)}
    assert r["ud:st"] == {"over": ("win", UD), "under": ("loss", UD)}
    assert stored == {"did_not_play"}                   # what the store keeps for history / board readers: unchanged


def test_settle_league_cameo_prizepicks_switch_on(monkeypatch):
    monkeypatch.setenv("SPORTS_SETTLE_ENTERED_PP", "1")
    with store.opened() as con:
        r = _cameo_world(monkeypatch, con)
    PP, UD = settlement.SETTLE_RULES["prizepicks"], settlement.SETTLE_RULES["underdog"]
    assert r["pp:joe"] == {"over": ("win", PP + settlement.ENTERED_RULE["prizepicks"]),
                           "under": ("loss", PP + settlement.ENTERED_RULE["prizepicks"])}
    assert r["ud:joe"] == {"over": ("void", UD), "under": ("void", UD)}
    assert r["pp:st"] == {"over": ("win", PP), "under": ("loss", PP)}


def test_cameo_regrade_appends_a_revision_that_names_the_rule(monkeypatch):
    """A Kalshi cameo first stored as a void (main's rule) gets a NEW revision under the entered rule - the suffix
    says why it changed; the void is kept."""
    monkeypatch.delenv("SPORTS_SETTLE_ENTERED_PP", raising=False)
    from sports import identity
    joe = identity.player_id("nba", "111")
    ev = h.event(eid="nba:espn:1", status="final")
    o = h.offer(oid="kalshi:joe", platform="kalshi", player_id=joe, stat="rebounds", line=0.5)
    dnp = {"reb": h.stat(pid=joe, part="reb", value=1.0, participation="did_not_play")}
    with store.opened() as con:
        settlement.record(con, settlement.settle_offer(o, dnp, ev, "2026-10-24T06:00:00Z"))
        r = _cameo_world(monkeypatch, con)
        over = [s for _, s in store.settlements(con, offer_id="kalshi:joe") if s.side == "over"]
    assert [s.status for s in over] == ["void", "win"]
    assert over[0].rule_version == settlement.SETTLE_RULES["kalshi"]
    assert over[1].rule_version.endswith(settlement.ENTERED_RULE["kalshi"]) and over[1].supersedes
    assert r["kalshi:joe"]["over"][0] == "win"


def test_entered_plays_switch_values():
    assert settlement.entered_plays("kalshi", {}) is True
    assert settlement.entered_plays("prizepicks", {}) is False
    assert settlement.entered_plays("prizepicks", {"SPORTS_SETTLE_ENTERED_PP": "0"}) is False
    assert settlement.entered_plays("prizepicks", {"SPORTS_SETTLE_ENTERED_PP": "1"}) is True
    assert settlement.entered_plays("underdog", {"SPORTS_SETTLE_ENTERED_PP": "1"}) is False
    assert worker.current_revision_on({}) is True                     # default ON since unpark-2 (2026-12-20)
    assert worker.current_revision_on({"SPORTS_SETTLE_CURRENT_REVISION": "0"}) is False   # rollback
    assert worker.current_revision_on({"SPORTS_SETTLE_CURRENT_REVISION": "1"}) is True


# ---------------------------------------------------------------- gradecheck: distinct props behind the A9 n
def test_gradecheck_prints_distinct_props_beside_the_a9_n():
    """Two platforms and two lines of one player-stat are 3 A9 rows but one prop; the verdict n is unchanged."""
    from sports.model import gradecheck
    rows = [{"event": "nba:espn:1", "player_id": "p1", "stat": "points", "fid": f"f{i}"} for i in range(3)] + \
        [{"event": "nba:espn:1", "player_id": "p2", "stat": "points", "fid": "f9"},
         {"event": "nba:espn:1", "player_id": None, "stat": "points", "fid": "f10"}]
    assert gradecheck.distinct_props(rows) == 3
