"""lu-1 on NBA / NFL (sports/line_vs_usual.py): closings index, usual line + reasons in the player file, side store, admin route.
Weight 0: a build with the feature on writes the same board / forecasts / view / marks / sanity files as with it off."""
import json
import re
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from sports import availability, line_usual, line_vs_usual as lvu, snapshots, store
from sports.contracts import Membership, Player, SideQuote, Team
from sports.tests import helpers as h

ROOT = Path(__file__).resolve().parents[2]
KAT = "nba:player:espn:3134907"
BRUNSON = "nba:player:espn:3934672"
NOW = "2026-11-20T18:00:00Z"
TONIGHT = "2026-11-20T23:00:00Z"


def _t(base, hours):
    return (datetime.fromisoformat(base.replace("Z", "+00:00")) + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------------------------------------------------ parity
def test_core_is_the_esports_line_usual_word_for_word():
    """sports never imports an esports module, so it keeps an identical copy of line_usual.py."""
    assert (ROOT / "sports" / "line_usual.py").read_bytes() == (ROOT / "line_usual.py").read_bytes()


def test_hedge_words_match_the_card():
    src = (ROOT / "card_grade_inputs.py").read_text(encoding="utf-8")
    m = re.search(r'^HEDGE = re\.compile\(r"(.+)", re\.I\)$', src, re.M)
    assert m and m.group(1) == lvu.HEDGE.pattern and lvu.HEDGE.flags & re.I


# ----------------------------------------------------------------------------------------------------- closings index
def _rows(*revs):
    """revs: (line, known_at, late)"""
    return [{"rid": i + 1, "revision": i + 1, "line": ln, "known_at": t, "late": late} for i, (ln, t, late) in enumerate(revs)]


def test_closing_is_the_last_non_late_revision_before_the_start():
    st = "2026-11-10T00:00:00Z"
    rows = _rows((20.5, _t(st, -8), 0), (21.5, _t(st, -2), 0), (25.5, _t(st, -1), 1))   # a late revision never closes
    c = lvu.closing_of(rows, st)
    assert c["line"] == 21.5 and c["revision"] == 2


def test_no_closing_when_a_different_line_shows_after_the_start_or_the_first_came_after_it():
    st = "2026-11-10T00:00:00Z"
    assert lvu.closing_of(_rows((20.5, _t(st, -8), 0), (24.5, _t(st, 1), 0)), st) is None
    assert lvu.closing_of(_rows((20.5, _t(st, 1), 0)), st) is None


def _seed_prior(con, n=4, lines=(20.5, 21.5, 20.5, 21.0), platform="prizepicks", variant="standard", pid=KAT, oid_pre="pp",
                stat="points"):
    """n past games (final), each with an offer whose revisions end before the start."""
    out = []
    for i in range(n):
        st = _t("2026-11-01T23:00:00Z", 48 * i)
        eid = f"nba:espn:9{i}"
        store.put(con, h.event(eid=eid, start=st, status="final", observed_at=_t(st, -30), known_at=_t(st, -30)))
        store.put(con, h.offer(oid=f"{oid_pre}:{i}", platform=platform, variant=variant, line=lines[i] - 1, event_id=eid,
                               player_id=pid, stat=stat, observed_at=_t(st, -10)))
        store.put(con, h.offer(oid=f"{oid_pre}:{i}", platform=platform, variant=variant, line=lines[i], event_id=eid,
                               player_id=pid, stat=stat, observed_at=_t(st, -3)))
        out.append((eid, st))
    con.commit()
    return out


def test_fill_writes_standard_closings_only_and_resumes():
    con = store.connect()
    evs = _seed_prior(con)
    # alternates on the same games: goblin, Kalshi rung, promotional - never a usual line
    for i, (eid, st) in enumerate(evs):
        store.put(con, h.offer(oid=f"gob:{i}", variant="goblin", line=15.5, event_id=eid, observed_at=_t(st, -5),
                               sides=(SideQuote("over", True), SideQuote("under", False))))
        store.put(con, h.offer(oid=f"promo:{i}", promotional=True, line=10.5, event_id=eid, observed_at=_t(st, -5)))
        store.put(con, h.kalshi_rung(19.5, 0.5, 0.55, oid=f"kalshi:K{i}", event_id=eid, observed_at=_t(st, -5)))
    con.commit()
    r = lvu.fill("nba", now=NOW, scon=con)
    assert r["events"] == 4 and r["closings"] == 4
    lcon = lvu.connect()
    got = [dict(x) for x in lcon.execute("SELECT offer_id, line, variant, start FROM closings ORDER BY start")]
    assert [g["line"] for g in got] == [20.5, 21.5, 20.5, 21.0] and {g["variant"] for g in got} == {"standard"}
    assert lvu.fill("nba", now=NOW, scon=con)["events"] == 0          # done events are not read again
    with pytest.raises(Exception):                                       # append-only
        lcon.execute("UPDATE closings SET line = 1")
    lcon.close()
    con.close()


def test_fill_skips_games_that_have_not_settled_and_stops_at_its_budget():
    con = store.connect()
    _seed_prior(con)
    store.put(con, h.event(eid="nba:espn:recent", start=_t(NOW, -1), status="in_progress"))
    con.commit()
    r = lvu.fill("nba", now=NOW, scon=con, budget_s=-1)
    assert r["events"] == 0 and r["stopped"] and r["pending"] == 4     # the 1-h-old game is not pending
    con.close()


def test_flag_off_fill_does_nothing(monkeypatch):
    monkeypatch.setenv("SCOUT_LINE_USUAL", "0")
    assert lvu.fill("nba", now=NOW) == {"league": "nba", "on": False}
    assert not lvu.db_path().exists()


# -------------------------------------------------------------------------------------------------- usual + reasons
def test_usual_events_are_exactly_the_games_behind_usual():
    prior = [{"event": f"e{i}", "start": f"2026-10-{i + 1:02d}T10:00:00Z", "line": 10.0 + i, "seen": "x", "line_type": "standard"}
             for i in range(14)] + [{"event": "cur", "start": "2026-10-20T10:00:00Z", "line": 30.0, "line_type": "standard"}]
    u = line_usual.usual(prior, "cur", NOW)
    evs = lvu.usual_events(prior, "cur", NOW)
    assert len(evs) == u["n"] == 10 and evs[0] == "e4" and evs[-1] == "e13"


class FakeGames:
    def __init__(self, rows=(), played=None, games=None, pc=None):
        self.rows, self._played, self._games, self._pc = list(rows), played or {}, games or {}, pc or {}

    def player_rows(self, pid, before, limit=40):
        return [r for r in self.rows if r["start"] < before]

    def played(self, athletes, events):
        return self._played

    def game(self, e):
        return self._games.get(e)

    def pickcenter(self, e, cut):
        r = self._pc.get(e)
        return r if r and r["observed_at"] <= cut else None

    def close(self):
        pass


def _pass(inj=None, desig=None, gs=None):
    ev = h.event(eid="nba:espn:tonight", start=TONIGHT)            # NY @ BOS
    p = lvu.BoardPass("nba", NOW, {"nba:espn:tonight": ("rid", ev, {})}, {}, {KAT: h.NY, BRUNSON: h.NY},
                      {h.NY: {KAT, BRUNSON}}, inj or {}, desig or {}, {}, lambda x: "Jalen Brunson")
    prior_starts = {f"nba:espn:9{i}": _t("2026-11-01T23:00:00Z", 48 * i) for i in range(4)}
    u = {"usual": 21.0, "n": 4, "lines": [20.5, 21.5, 20.5, 21.5]}
    p.keys[(KAT, "points", "full_game", "prizepicks", "nba:espn:tonight", 26.5)] = (u, list(prior_starts), prior_starts)
    p.gs = gs or FakeGames()
    return p


def _inj(observed_at, status="out"):
    return types.SimpleNamespace(present="yes", status=status, as_of="2026-11-19T15:00:00Z", observed_at=observed_at)


DESIG = {"fantasy_status": "OUT", "espn_date": "2026-11-19T15:00:00Z", "return_date": "2026-11-25"}


def _mate_played():
    return {("3934672", f"9{i}"): 1 for i in range(4)}


def test_teammate_ruled_out_who_played_in_those_games_is_a_reason():
    p = _pass({BRUNSON: _inj("2026-11-19T16:00:00Z")}, {BRUNSON: DESIG}, FakeGames(played=_mate_played()))
    p.played_idx = p.gs.played(None, None)
    out = p.player(KAT, [])
    b = out[0]["b"]
    assert b["dir"] == "above" and b["explained"] is True
    r = b["reasons"][0]
    assert r["code"] == "teammate_out" and "Jalen Brunson" in r["text"] and "4 of the 4 games" in r["text"]
    assert not lvu.HEDGE.search(r["text"])


def test_leakage_an_injury_first_seen_after_the_start_or_the_build_is_ignored():
    for seen in (_t(TONIGHT, 1), _t(NOW, 1)):
        p = _pass({BRUNSON: _inj(seen)}, {BRUNSON: DESIG}, FakeGames(played=_mate_played()))
        p.played_idx = p.gs.played(None, None)
        b = p.player(KAT, [])[0]["b"]
        assert b["dir"] == "above" and b["reasons"] == [] and b["explained"] is False


def test_questionable_or_undesignated_teammates_are_never_a_reason():
    for inj, desig in ((_inj("2026-11-19T16:00:00Z", "questionable"), DESIG),
                       (_inj("2026-11-19T16:00:00Z"), {"fantasy_status": "QUESTIONABLE", "espn_date": DESIG["espn_date"],
                                                       "return_date": "2026-11-25"})):
        p = _pass({BRUNSON: inj}, {BRUNSON: desig}, FakeGames(played=_mate_played()))
        p.played_idx = p.gs.played(None, None)
        assert p.player(KAT, [])[0]["b"]["reasons"] == []


def test_teammate_who_did_not_play_in_those_games_is_not_a_reason():
    p = _pass({BRUNSON: _inj("2026-11-19T16:00:00Z")}, {BRUNSON: DESIG},
              FakeGames(played={("3934672", "90"): 1, ("3934672", "91"): 0}))
    p.played_idx = p.gs.played(None, None)
    assert p.player(KAT, [])[0]["b"]["reasons"] == []


def _games(mins, pts, n=8):
    """His box scores before tonight, newest first: 3 recent games with no line, then the 4 usual-line games (nba:espn:90..93),
    then older ones."""
    out = []
    for i in range(n):
        if i < 3:
            eid, st = f"nba:espn:r{i}", _t("2026-11-14T23:00:00Z", -48 * i)
        elif i < 7:
            eid, st = f"nba:espn:9{6 - i}", _t("2026-11-01T23:00:00Z", 48 * (6 - i))
        else:
            eid, st = f"nba:espn:8{i}", _t("2026-10-20T23:00:00Z", -48 * i)
        out.append({"event_id": eid, "start_utc": st, "participation": "played", "parts": {"min": mins[i], "fga": 15,
                    "fta": 4, "tov": 2}, "values": {"points": pts[i]}, "team": {"team_id": h.NY}})
    return out


def test_minutes_and_form_reasons_compare_recent_games_with_those_games():
    p = _pass()
    games = _games([38, 38, 38, 24, 24, 24, 24, 24], [30, 29, 31, 28, 20, 20, 20, 20])
    b = p.player(KAT, games)[0]["b"]
    codes = [r["code"] for r in b["reasons"]]
    assert "form_up" in codes and "minutes_up" in codes
    mu = next(r for r in b["reasons"] if r["code"] == "minutes_up")
    assert mu["text"] == "38 minutes a game over his last 3 vs 24 in the games behind the usual line"


def test_reasons_pointing_the_other_way_are_dropped():
    p = _pass()
    b = p.player(KAT, _games([24] * 8, [10] * 8))[0]["b"]          # form_down on a line above usual: not a reason
    assert b["dir"] == "above" and b["reasons"] == []


def test_pace_and_favourite_from_pickcenter_as_of_each_start():
    games = {f"9{i}": {"home_id": "18", "away_id": "2", "start": _t("2026-11-01T23:00:00Z", 48 * i)} for i in range(4)}
    pc = {f"9{i}": {"total": 220.0, "home_ml": 110, "away_ml": -130, "observed_at": _t(games[f"9{i}"]["start"], -2),
                    "provider": "DraftKings"} for i in range(4)}
    pc["tonight"] = {"total": 234.5, "home_ml": 200, "away_ml": -250, "observed_at": _t(NOW, -1), "provider": "DraftKings"}
    rows = [{"event": f"9{i}", "start": games[f"9{i}"]["start"], "starter": 1, "played": 1, "team": "18"} for i in range(4)]
    p = _pass(gs=FakeGames(rows=rows, games=games, pc=pc))
    b = p.player(KAT, [])[0]["b"]
    codes = {r["code"]: r["text"] for r in b["reasons"]}
    assert codes["pace_up"] == "Game total 234.5 on 2026-11-20 (DraftKings) vs 220 median in the 4 games behind the usual line"
    assert codes["favourite_more"].startswith("Team win chance 68% on 2026-11-20 (moneyline, DraftKings) vs 46% median in the 4 games behind")


def test_a_pickcenter_row_seen_after_a_past_start_is_never_used():
    games = {f"9{i}": {"home_id": "18", "away_id": "2", "start": _t("2026-11-01T23:00:00Z", 48 * i)} for i in range(4)}
    pc = {f"9{i}": {"total": 220.0, "home_ml": 110, "away_ml": -130, "observed_at": _t(games[f"9{i}"]["start"], 1),
                    "provider": "DraftKings"} for i in range(4)}                  # each seen after its game started
    pc["tonight"] = {"total": 234.5, "home_ml": 200, "away_ml": -250, "observed_at": _t(NOW, -1), "provider": "DraftKings"}
    rows = [{"event": f"9{i}", "start": games[f"9{i}"]["start"], "starter": 1, "played": 1, "team": "18"} for i in range(4)]
    p = _pass(gs=FakeGames(rows=rows, games=games, pc=pc))
    assert not {r["code"] for r in p.player(KAT, [])[0]["b"]["reasons"]} & {"pace_up", "favourite_more"}


def test_slate_repriced_from_peers():
    p = _pass()
    p.peers[("nba:espn:tonight", "prizepicks")] = {**{f"x{i}": [0.12] for i in range(5)}, KAT: [0.26]}
    b = p.player(KAT, [])[0]["b"]
    assert [r["code"] for r in b["reasons"]] == ["slate_repriced"] and "5 other players" in b["reasons"][0]["text"]


def test_slate_peers_count_players_not_lines():
    """One teammate with four moved lines is one peer: below SLATE_MIN_PEERS, no slate reason."""
    p = _pass()
    p.peers[("nba:espn:tonight", "prizepicks")] = {"x1": [0.2, 0.3, 0.25, 0.4], "x2": [0.2], KAT: [0.26]}
    assert p.player(KAT, [])[0]["b"]["reasons"] == []


def test_facts_only_for_his_next_game():
    """A later game on the slate (NFL looks 8 days ahead) shows its gap with no recency / injury facts."""
    p = _pass({BRUNSON: _inj("2026-11-19T16:00:00Z")}, {BRUNSON: DESIG}, FakeGames(played=_mate_played()))
    p.played_idx = p.gs.played(None, None)
    later = h.event(eid="nba:espn:later", start="2026-11-22T23:00:00Z")
    p.events["nba:espn:later"] = ("rid", later, {})
    u, evs, starts = p.keys[(KAT, "points", "full_game", "prizepicks", "nba:espn:tonight", 26.5)]
    p.keys[(KAT, "points", "full_game", "prizepicks", "nba:espn:later", 26.5)] = (u, evs, starts)
    got = {e["e"]: e["b"] for e in p.player(KAT, [])}
    assert [r["code"] for r in got["nba:espn:tonight"]["reasons"]] == ["teammate_out"]
    assert got["nba:espn:later"]["dir"] == "above" and got["nba:espn:later"]["reasons"] == []


# --------------------------------------------------------------------------------------------------------- side store
def test_side_store_inserts_on_change_only():
    ev = {"nba:espn:tonight": ("rid", h.event(eid="nba:espn:tonight", start=TONIGHT), {})}
    k = (KAT, "points", "full_game", "prizepicks", "nba:espn:tonight", 26.5)
    u = {"usual": 21.0, "n": 4}
    b1 = line_usual.block(26.5, u, [])
    b2 = line_usual.block(26.5, u, [{"code": "form_up", "text": "Averaged 30 over his last 5", "source": "box"}])
    still = line_usual.block(21.5, u, [])
    k2 = k[:5] + (21.5,)
    assert lvu.write_side("nba", [(k, b1), (k2, still)], ev, NOW) == 2        # every line with a usual line, moved or not
    assert lvu.write_side("nba", [(k, b1), (k2, still)], ev, NOW) == 0
    assert lvu.write_side("nba", [(k, b2)], ev, NOW) == 1
    lcon = lvu.connect()
    rows = [dict(r) for r in lcon.execute("SELECT key, dir, explained, codes, start, at FROM side ORDER BY id")]
    assert rows[0] == {"key": f"prizepicks|{KAT}|points|full_game", "dir": "above", "explained": 0, "codes": "",
                       "start": TONIGHT, "at": NOW}
    assert rows[1]["dir"] is None and rows[1]["explained"] is None
    assert rows[2]["codes"] == "form_up" and rows[2]["explained"] == 1
    with pytest.raises(Exception):
        lcon.execute("DELETE FROM side")
    lcon.close()
    s = lvu.admin_summary()
    assert s["sports"]["nba"]["moved_rows"] == 2 and s["sports"]["nba"]["unexplained_rate"] == 0.5
    assert s["latest_unexplained"][0]["line"] == 26.5


def test_admin_route_is_admin_only():
    from sports import web
    assert web.ROUTES["/api/sports/admin/line_usual"][1] == web.ADMIN


# ------------------------------------------------------------------------------------------------- build integration
@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr(snapshots, "now_utc", lambda: "2026-11-20T18:00:05Z")
    con = store.connect()
    for t in h.NBA_TEAMS:
        store.put(con, Team(team_id=f"nba:team:espn:{t['id']}", league="nba", abbr=t["abbr"], name=t["name"],
                            observed_at=h.T0, known_at=h.T0))
    for pid, name in ((KAT, "Karl-Anthony Towns"), (BRUNSON, "Jalen Brunson")):
        store.put(con, Player(player_id=pid, league="nba", name=name, position="C", status="active", observed_at=h.T0,
                              known_at=h.T0))
        store.put(con, Membership(player_id=pid, team_id=h.NY, valid_from="2026-07-01T00:00:00Z", source="espn",
                                  observed_at=h.T0, known_at=h.T0))
    _seed_prior(con)
    _seed_prior(con, platform="underdog", variant="balanced", oid_pre="ud", lines=(20.5, 20.5, 20.5, 20.5))
    store.put(con, h.event(eid="nba:espn:tonight", start=TONIGHT, observed_at=_t(NOW, -5), known_at=_t(NOW, -5)))
    store.put(con, h.offer(oid="pp:t", line=26.5, event_id="nba:espn:tonight", observed_at=_t(NOW, -1), listed_start_utc=TONIGHT))
    store.put(con, h.offer(oid="ud:t", platform="underdog", variant="balanced", line=20.5, event_id="nba:espn:tonight",
                           observed_at=_t(NOW, -1), listed_start_utc=TONIGHT))
    store.put(con, h.offer(oid="pp:g", variant="goblin", line=22.5, event_id="nba:espn:tonight", observed_at=_t(NOW, -1),
                           sides=(SideQuote("over", True), SideQuote("under", False)), listed_start_utc=TONIGHT))
    con.commit()
    assert lvu.fill("nba", now=NOW, scon=con)["closings"] == 8
    yield con
    con.close()


def _files(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*.json"))}


def test_build_puts_the_block_in_the_player_file_and_changes_nothing_else(world, monkeypatch, tmp_path):
    root = snapshots.snap_root() / "nba"
    snapshots.build(world, "nba", now=NOW, results=False)
    on = _files(root)
    pf = json.loads(on[f"players/{snapshots.safe_name(KAT)}.json"])
    ents = {(e["p"], e["b"]["line"]): e for e in pf["line_vs_usual"]}
    assert set(ents) == {("prizepicks", 26.5), ("underdog", 20.5)}           # the goblin line gets no block
    pp = ents[("prizepicks", 26.5)]["b"]
    assert pp["usual"] == 20.88 and pp["n"] == 4 and pp["dir"] == "above"
    assert ents[("underdog", 20.5)]["b"]["dir"] is None and ents[("underdog", 20.5)]["b"]["usual"] == 20.5
    man = json.loads(on["manifest.json"])["line_usual"]
    assert man["with_usual"] == 2 and man["moved"] == 1 and man["side_rows"] == 2
    side = lvu.connect().execute("SELECT COUNT(*) FROM side").fetchone()[0]
    assert side == 2
    monkeypatch.setenv("SCOUT_LINE_USUAL", "0")
    for p in root.rglob("*.json"):
        p.unlink()
    snapshots.build(world, "nba", now=NOW, results=False)
    off = _files(root)
    assert set(on) == set(off)
    for name in on:                                                     # weight 0: only the player file + manifest differ
        if name.startswith("players/"):
            a, b = json.loads(on[name]), json.loads(off[name])
            a.pop("line_vs_usual", None)
            assert a == b and "line_vs_usual" not in b
            assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
        elif name == "manifest.json":
            a, b = json.loads(on[name]), json.loads(off[name])
            assert "line_usual" not in b
            for x in ("line_usual", "build_s", "build_rss_mb", "build_stage_s", "player_context"):   # timings
                a.pop(x, None), b.pop(x, None)
            assert a == b
        else:
            assert on[name] == off[name], name
    assert lvu.connect().execute("SELECT COUNT(*) FROM side").fetchone()[0] == 2   # off: no side row


def test_flag_off_player_file_is_byte_identical_to_a_build_without_closings(world, monkeypatch):
    """Off = today's output: the player file bytes equal a build where lu-1 had nothing to say."""
    root = snapshots.snap_root() / "nba"
    monkeypatch.setenv("SCOUT_LINE_USUAL", "0")
    snapshots.build(world, "nba", now=NOW, results=False)
    off = _files(root)
    lvu.db_path().unlink()
    for x in ("-wal", "-shm"):
        Path(str(lvu.db_path()) + x).unlink(missing_ok=True)
    monkeypatch.delenv("SCOUT_LINE_USUAL")
    snapshots.build(world, "nba", now=NOW, results=False)
    on_empty = _files(root)
    for name in off:
        if name.startswith("players/"):
            assert off[name] == on_empty[name], name


def test_settle_post_runs_the_bounded_closings_step(monkeypatch):
    import time
    from sports import worker
    from sports.model import learning
    monkeypatch.setattr(learning, "on_settled", lambda con, deadline=None: {})
    monkeypatch.setattr(lvu, "_events_to_fill", lambda con, lg, now, done, _f=lvu._events_to_fill: _f(con, lg, NOW, done))
    con = store.connect()
    _seed_prior(con)
    out = worker._post_settle(["nba"], con, [], time.time(), "settle_post_stages.json", budget_s=600, ledger=False)
    assert out["line_closings"]["nba"]["closings"] == 4
    monkeypatch.setenv("SCOUT_LINE_USUAL", "0")
    assert "line_closings" not in worker._post_settle(["nba"], con, [], time.time(), "settle_post_stages.json", budget_s=600,
                                                      ledger=False)
    con.close()
