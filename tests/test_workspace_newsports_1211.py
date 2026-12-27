"""ns-member-1 web side (workspace_newsports.py + workspace_api wiring), over real HTTP with server.Handler (test_workspace_all_sports'
env). The sports service is the REAL sports/new_sports/member.py over a tmp data root, reached through a stub of workspace_sports.call
(the same contract the private connection carries). Switches are set in this test env only."""
import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

import server
import workspace_api
import workspace_newsports as wn
import workspace_sports
import workspace_store
from gradecore import new_sports_policy as nsp
from sports.new_sports import forecast as fc, member, settle
from sports.tests import test_new_sports_member_1211 as S
from tests.test_workspace_all_sports import API, env  # noqa: F401  (env is the fixture)
from tests.test_workspace_api import call

SW = {s: wn.switch_name(s) for s in wn.NEW_SPORTS}


def now():
    return datetime.now(timezone.utc)


def offer(sport="wnba", oid="w1", **kw):
    kw.setdefault("seen", now() - timedelta(seconds=20))
    kw.setdefault("start", now() + timedelta(hours=6))
    return S.offer(sport, oid, **kw)


@pytest.fixture
def ns(env, monkeypatch, tmp_path):
    S.clock()                                    # the sports helpers' NOW / START: fresh for this test, not the import time
    for s in SW.values():
        monkeypatch.delenv(s, raising=False)
    monkeypatch.delenv(member.SNAPSHOT_ENV, raising=False)
    monkeypatch.delenv(nsp.ARTIFACT_ENV, raising=False)
    monkeypatch.setattr(server.Handler, "_sports_owner", lambda self: True)
    root = tmp_path / "ns_root"
    root.mkdir()
    state = {"calls": [], "down": False}
    original = workspace_sports.call

    def stub(srv, path, query=None, **kw):
        if not path.startswith("/api/sports/newsports/"):
            return original(srv, path, query, **kw)
        state["calls"].append((path, dict(query or {})))
        if state["down"]:
            raise workspace_sports.Down("down")
        q = dict(query or {})
        if path.endswith("/board"):
            st, body = member.board(root, q.get("sport", ""))
        elif path.endswith("/validate"):
            st, body = member.validate(root, q.get("sport", ""), q)
        elif path.endswith("/settle"):
            st, body = member.settle_route(root, q.get("sport", ""), q)
        else:
            raise workspace_sports.Down("unknown")
        if st != 200:
            raise workspace_sports.Down(str(st))
        return (json.loads(body) if isinstance(body, (bytes, bytearray)) else body), None
    monkeypatch.setattr(workspace_sports, "call", stub)
    nsp._cache.update(key=None, doc=None, t=0.0)
    member._READ.clear()
    member._BOARD.clear()
    wn.reset()
    workspace_api.reset()
    env.root, env.ns = root, state
    yield env
    nsp._cache.update(key=None, doc=None, t=0.0)
    member._READ.clear()
    member._BOARD.clear()
    wn.reset()


def publish(fx, monkeypatch, sport, offers, p_over=0.72, platform="prizepicks", art=None, *, identity_source=None):
    """The background job's output for `sport`: offers file + shadow receipts, then member.run (wall clock)."""
    S.offers_file(fx.root, sport, offers, platform=platform)
    for o in offers:
        ident = None
        if identity_source:
            # Keep provider-specific proofs inside this real member contract fixture.
            prefix = f"{sport}:{identity_source}"
            ident = dict(S.proof(o), source=identity_source, player_id=f"{prefix}:P-{o['offer_id']}",
                         event_id=f"{prefix}:E-{o['offer_id']}")
        S.put(fx.root, S.receipt(o, p_over=p_over, ident=ident, inputs_hash="h-" + o["offer_id"] + str(o["line"])))
    if art is not None:
        monkeypatch.setenv(nsp.ARTIFACT_ENV, str(art))
    monkeypatch.setenv(member.SNAPSHOT_ENV, "1")
    out = member.run(fx.root, sports=[sport])
    assert out["sports"][sport]["status"] == "ok", out
    fresh()
    return out


def fresh():
    """Tests only: forget every cached read (the web's single-flight answers included), as a new board build would."""
    member._BOARD.clear()
    wn.reset()
    workspace_api.reset()
    server._RESULTS.clear()


def board(fx, sport, user="u1"):
    return call(fx, "GET", API + f"board?sport={sport}", user=user)


def recs(fx, sport):
    st, b = board(fx, sport)
    assert st == 200, b
    return {r["offer"]["offer_id"]: r for r in b["records"]}


def wire(r, side):
    sc = r["scout"]
    return {"id": "|".join(str(x) for x in (r["sport"], r["event"]["id"], r["player"]["id"], r["market"]["stat"], r["market"]["period"],
                                            r["offer"]["platform"], side, r["offer"]["line"])),
            "sport": r["sport"], "book": r["offer"]["platform"], "row_id": r["offer"]["offer_id"], "side": side, "line": r["offer"]["line"],
            "rev": r["offer"]["revision"], "read_rev": sc["read_rev"], "shown_p": sc["p_side"] if side == sc["side"] else None,
            "team": r["player"]["team"], "player": r["player"]["name"], "event": r["event"]["id"]}


def recheck(fx, legs, idem="idem-ns-1"):
    return call(fx, "POST", API + "recheck", {"idem": idem, "legs": legs, "entry_types": {legs[0]["book"]: "power"}}, user="u1")


def codes(chk, leg):
    return {p["code"] for p in chk["legs"][leg["id"]]["problems"]}


# ---------------------------------------------------------------------------------------------------------------- switches off

READS = ("board?sport={s}", "line?sport={s}&book=prizepicks&id=n-" + "0" * 24, "results?sport={s}", "mine?sport={s}")


def test_switch_off_answers_exactly_like_an_unknown_sport(ns, monkeypatch, tmp_path):
    a = S.artifact(tmp_path)
    publish(ns, monkeypatch, "wnba", [offer()], art=a)             # a real, current, lettered snapshot exists on the sports side
    monkeypatch.delenv(member.SNAPSHOT_ENV)
    for path in READS:
        assert call(ns, "GET", API + path.format(s="wnba")) == call(ns, "GET", API + path.format(s="zzz"))
    st, me = call(ns, "GET", API + "me")
    assert "wnba" not in me["sports"] and "new_sports" not in me["features"]
    assert workspace_api.read_sports() == workspace_api.READ_SPORTS and workspace_api.slip_sports() == workspace_api.SLIP_SPORTS
    assert not ns.ns["calls"]                                        # all off: the sports service is never asked
    leg = {"id": "x", "sport": "wnba", "book": "prizepicks", "row_id": "n-" + "0" * 24, "side": "over", "line": 14.5}
    assert call(ns, "POST", API + "recheck", {"idem": "idem-ns-off", "legs": [leg]})[0] == 400        # as an unknown sport's leg
    assert call(ns, "POST", API + "recheck", {"idem": "idem-ns-off", "legs": [dict(leg, sport="zzz")]})[0] == 400


def test_one_switch_does_not_open_another_sport(ns, monkeypatch, tmp_path):
    publish(ns, monkeypatch, "wnba", [offer()])
    publish(ns, monkeypatch, "mlb", [offer("mlb", "m1", stat="hits", line=1.5)])
    monkeypatch.setenv(SW["wnba"], "1")
    for path in READS[:2]:
        assert call(ns, "GET", API + path.format(s="mlb")) == call(ns, "GET", API + path.format(s="zzz"))
    st, me = call(ns, "GET", API + "me")
    assert me["features"]["new_sports"] == {"wnba": "WNBA"} and me["sports"]["wnba"] is True and "mlb" not in me["sports"]


# ---------------------------------------------------------------------------------------------------------------- switch on

def test_board_rows_policy_and_member_wording(ns, monkeypatch, tmp_path):
    a = S.artifact(tmp_path)                                         # wnba / prizepicks / points / full_game only
    publish(ns, monkeypatch, "wnba", [offer(oid="pts"), offer(oid="reb", stat="rebounds", line=6.5)], art=a)
    monkeypatch.setenv(SW["wnba"], "1")
    rows = recs(ns, "wnba")
    pts = next(r for r in rows.values() if r["market"]["stat"] == "points")
    reb = next(r for r in rows.values() if r["market"]["stat"] == "rebounds")
    assert pts["scout"]["grade"] and pts["slip_ok"] and pts["scout"]["side"] == "over" and pts["scout"]["units"] is not None
    # ns-all-lines-1212: a joined row with no letter shows the model's side and chances (as soccer / tennis), never a letter / leg
    assert (reb["scout"]["grade"], reb["scout"]["units"], reb["slip_ok"], reb["scout"]["side"]) == (None, None, False, "over")
    assert reb["scout"]["p_side"] == pytest.approx(0.72) and reb["scout"]["p_under"] == pytest.approx(0.28)
    # member wording = main's soccer / tennis rows: "Model estimate"; the reason is a fact, never a status label
    assert reb["scout"]["hold"]["short"] == "Model estimate" and reb["scout"]["hold"]["reason"].startswith("Model estimate from ")
    assert reb["scout"]["validation"]["kind"] == "model_estimate" and reb["scout"]["validation"]["label"] == "Model estimate"
    text = json.dumps(rows)
    assert "Model estimate" in text
    for banned in ("hit rate", "Hit rate", "Player research", "No grade", "pending review", "not yet", "unvalidated",
                   "shadow", "pmf", "artifact_sha256", "identity_sha"):
        assert banned not in text, banned                            # no hedge / status words; the join block stays server-side
    st, doc = call(ns, "GET", API + f"line?sport=wnba&book=prizepicks&id={pts['offer']['offer_id']}")
    assert st == 200 and doc["record"]["offer"]["offer_id"] == pts["offer"]["offer_id"] and doc["forecast"]["grade"] == pts["scout"]["grade"]
    # the card prints a chance exactly where the board shows one
    assert doc["history"]["series"] and call(ns, "GET", API + f"line?sport=wnba&book=prizepicks&id={reb['offer']['offer_id']}")[1]["forecast"]["p_side"] == reb["scout"]["p_side"]


def test_no_tab_without_a_current_snapshot_and_board_degrades(ns, monkeypatch):
    monkeypatch.setenv(SW["nhl"], "1")
    st, me = call(ns, "GET", API + "me")
    assert "nhl" not in me["sports"] and "new_sports" not in me["features"]       # no snapshot: no tab
    assert board(ns, "nhl") == (503, {"error": "board_unavailable"})              # the direct read degrades as the other sports
    publish(ns, monkeypatch, "nhl", [offer("nhl", "h1", stat="shots_on_goal", line=2.5)])
    st, me = call(ns, "GET", API + "me")
    assert me["sports"]["nhl"] is True and me["features"]["new_sports"] == {"nhl": "NHL"}
    # the snapshot goes stale (the job stopped): the tab goes, the board is unavailable, a leg is refused
    r = next(iter(recs(ns, "nhl").values()))
    old = json.loads((ns.root / "nhl" / member.SNAPSHOT_NAME).read_text())
    old["built_at"] = (now() - timedelta(seconds=member.SNAPSHOT_MAX_AGE_S + 5)).isoformat()
    member.write(ns.root / "nhl" / member.SNAPSHOT_NAME, old)
    fresh()
    assert board(ns, "nhl") == (503, {"error": "board_unavailable"})
    st, me = call(ns, "GET", API + "me")
    assert "nhl" not in me["sports"]
    st, chk = recheck(ns, [wire(r, "over")])
    assert st == 200 and not chk["legs"][wire(r, "over")["id"]]["ok"]


def test_cross_sport_leg_and_mixed_identity_are_refused(ns, monkeypatch, tmp_path):
    a = S.artifact(tmp_path)
    publish(ns, monkeypatch, "wnba", [offer()], art=a)
    publish(ns, monkeypatch, "mlb", [offer("mlb", "m1", stat="hits", line=1.5)])
    monkeypatch.setenv(SW["wnba"], "1")
    monkeypatch.setenv(SW["mlb"], "1")
    w = next(iter(recs(ns, "wnba").values()))
    leg = dict(wire(w, "over"), sport="mlb")                         # a WNBA row sent on the MLB route
    st, chk = recheck(ns, [leg])
    assert st == 200 and codes(chk, leg) == {"gone"}
    # a snapshot row whose identity is another sport's never reaches a member (web structural check, remove only)
    snap = json.loads((ns.root / "mlb" / member.SNAPSHOT_NAME).read_text())
    snap["rows"][0]["identity"]["event_id"] = "wnba:espn:E-x"
    member.write(ns.root / "mlb" / member.SNAPSHOT_NAME, snap)
    fresh()
    assert recs(ns, "mlb") == {} and wn._SNAP["mlb"]["left"] == {"cross_sport": 1}


def test_changed_line_is_refused_at_slip_time(ns, monkeypatch, tmp_path):
    a = S.artifact(tmp_path)
    o = offer()
    publish(ns, monkeypatch, "wnba", [o], art=a)
    monkeypatch.setenv(SW["wnba"], "1")
    r = next(iter(recs(ns, "wnba").values()))
    leg = wire(r, "over")
    st, chk = recheck(ns, [leg])
    assert st == 200 and chk["legs"][leg["id"]]["ok"], chk
    publish(ns, monkeypatch, "wnba", [dict(o, line=15.5, revision="rev-moved")], art=a)   # the book moved the line; the job re-ran
    st, chk = recheck(ns, [leg], idem="idem-ns-2")
    assert "moved" in codes(chk, leg)
    st, tr = call(ns, "POST", API + "track", {"idem": "idem-t-moved", "legs": [leg], "entry_key": "prizepicks", "entry_type": "power"})
    assert st == 409 and not tr["ok"] and "moved" in codes(tr, leg)
    # the sports service is the authority even when the web's copy is a moment old: it refuses its own moved quote
    assert member.validate(ns.root, "wnba", {"id": leg["row_id"], "side": "over", "rev": leg["rev"], "line": "14.5"})[1]["problems"] == ["moved"]


def test_over_only_valorant_stays_over_only(ns, monkeypatch, tmp_path):
    a = S.artifact(tmp_path, sport="valorant", stat="kills", scope="maps1_2", platform="underdog")
    o = offer("valorant", "v1", stat="kills", scope="maps1_2", line=32.5, platform="underdog", sides=("over",))
    publish(ns, monkeypatch, "valorant", [o], p_over=0.74, platform="underdog", art=a)
    monkeypatch.setenv(SW["valorant"], "1")
    r = next(iter(recs(ns, "valorant").values()))
    assert r["offer"]["over"]["offered"] and not r["offer"]["under"]["offered"]
    assert r["market"]["period"] == "maps1_2" and r["market"]["period_label"] == "Maps 1-2"
    under = wire(r, "under")
    st, chk = recheck(ns, [under])
    assert st == 200 and "side" in codes(chk, under)
    st, tr = call(ns, "POST", API + "track", {"idem": "idem-t-under", "legs": [under], "entry_key": "underdog", "entry_type": "standard"})
    assert st == 409 and "side" in codes(tr, under)


def test_expired_evaluation_withholds_and_refuses(ns, monkeypatch, tmp_path):
    a = S.artifact(tmp_path)
    publish(ns, monkeypatch, "wnba", [offer()], art=a)
    monkeypatch.setenv(SW["wnba"], "1")
    r = next(iter(recs(ns, "wnba").values()))
    leg = wire(r, "over")
    a.unlink()                                                       # the evaluation is withdrawn after the board was read
    nsp._cache.update(key=None, doc=None, t=0.0)
    server._RESULTS.clear()
    st, chk = recheck(ns, [leg])
    assert st == 200 and "no_forecast" in codes(chk, leg)            # the sports service's slip-time policy check refuses it
    fresh()
    again = next(iter(recs(ns, "wnba").values()))
    assert again["scout"]["grade"] is None and not again["slip_ok"]  # and the board shows the row without a grade


def test_sports_service_down_fails_closed(ns, monkeypatch, tmp_path):
    a = S.artifact(tmp_path)
    publish(ns, monkeypatch, "wnba", [offer()], art=a)
    monkeypatch.setenv(SW["wnba"], "1")
    leg = wire(next(iter(recs(ns, "wnba").values())), "over")
    ns.ns["down"] = True
    st, chk = recheck(ns, [leg])
    assert st == 200 and not chk["legs"][leg["id"]]["ok"]


def test_track_settle_and_receipts_survive_the_switch_going_off(ns, monkeypatch, tmp_path):
    a = S.artifact(tmp_path)
    publish(ns, monkeypatch, "wnba", [offer(), offer(oid="w2", team="CCC", team_name="Lynx", opponent="DDD", teams=["CCC", "DDD"],
                                               match="CCC @ DDD")], art=a)
    monkeypatch.setenv(SW["wnba"], "1")
    rows = list(recs(ns, "wnba").values())
    r = next(x for x in rows if x["player"]["team"] == "AAA")
    legs = [wire(x, "over") for x in rows]
    st, tr = call(ns, "POST", API + "track", {"idem": "idem-t-ok", "legs": legs, "entry_key": "prizepicks", "entry_type": "power"})
    assert st == 200 and tr["ok"], tr
    with workspace_api.store().reader(wait=5.0) as c:
        rc = dict(c.execute("SELECT * FROM receipts WHERE row_id = ?", (r["offer"]["offer_id"],)).fetchone())
        assert c.execute("SELECT COUNT(*) FROM receipts").fetchone()[0] == 2
    fid = r["scout"]["read_rev"]
    assert rc["sport"] == "wnba" and rc["forecast_id"] == fid and rc["settle_key"] == f"wnba|{fid}|over|{r['offer']['line']}"
    pay = json.loads(rc["payload"])
    assert pay["grade"] == r["scout"]["grade"] and pay["join"]["forecast_receipt_id"] == fid and "pmf" not in rc["payload"]
    # the game is played; the shadow settler appends a settlement receipt; the member switch is now OFF
    monkeypatch.delenv(SW["wnba"])
    with sqlite3.connect(ns.root / fc.DB_NAME) as con:
        f = json.loads(con.execute("SELECT payload FROM forecasts WHERE id=?", (fid,)).fetchone()[0])
    base = {"settle_version": settle.VERSION, "sport": "wnba", "platform": f["platform"], "offer_id": f["offer_id"], "line": f["line"],
            "stat": f["market"], "scope": f["period"], "event_id": f["identity"]["event_id"], "player_id": f["identity"]["player_id"],
            "outcome": "over", "reason": None, "rule": None, "revisions": [], "rules_applied": [], "member_visible": False}
    settle.record(ns.root / settle.DB_NAME, dict(base, side="over", status="win", value=19.0, settled_at=now().isoformat()))
    con = sqlite3.connect(workspace_api.store().path)
    con.execute("UPDATE leg_watch SET start_utc = '2026-01-01T00:00:00Z'")
    con.commit()
    con.close()
    out = workspace_api.store().settle_once()
    assert out["first"] == 1, out                                    # the other leg has no settlement receipt: it stays pending
    with workspace_api.store().reader(wait=5.0) as c:
        s1 = [dict(x) for x in c.execute("SELECT * FROM settlements")]
    assert [(x["result"], x["actual"], x["revision"]) for x in s1] == [("hit", 19.0, 1)]
    # a late stat correction appends a new settlement receipt; the member's settlement appends revision 2, nothing rewritten
    settle.record(ns.root / settle.DB_NAME, dict(base, side="over", status="loss", value=12.0, outcome="under",
                                                  revisions=[{"scope": "full_game", "revision": "r2", "observed_at": now().isoformat()}],
                                                  settled_at=(now() + timedelta(seconds=1)).isoformat()))
    assert workspace_api.store().settle_once()["corrected"] == 1
    with workspace_api.store().reader(wait=5.0) as c:
        s2 = [dict(x) for x in c.execute("SELECT * FROM settlements ORDER BY revision")]
        assert dict(c.execute("SELECT * FROM receipts WHERE receipt_id = ?", (rc["receipt_id"],)).fetchone()) == rc   # never rewritten
    assert [(x["result"], x["revision"]) for x in s2] == [("hit", 1), ("miss", 2)] and s2[0] == s1[0]


def test_no_request_time_forecasting(ns, monkeypatch, tmp_path):
    a = S.artifact(tmp_path)
    publish(ns, monkeypatch, "wnba", [offer()], art=a)
    monkeypatch.setenv(SW["wnba"], "1")

    def never(*a_, **k):
        raise AssertionError("a request reached the forecaster")
    for name in ("forecast", "forecast_from_history", "population_rows", "capture"):
        monkeypatch.setattr(fc, name, never)
    monkeypatch.setattr(member, "build", never)
    monkeypatch.setattr(member, "run", never)
    r = next(iter(recs(ns, "wnba").values()))
    assert call(ns, "GET", API + "me")[0] == 200
    assert call(ns, "GET", API + f"line?sport=wnba&book=prizepicks&id={r['offer']['offer_id']}")[0] == 200
    st, chk = recheck(ns, [wire(r, "over")])
    assert st == 200 and chk["legs"][wire(r, "over")["id"]]["ok"], chk


def test_web_modules_import_no_sports_module():
    import ast
    from pathlib import Path
    for name in ("workspace_newsports.py", "workspace_api.py", "workspace_store.py", "workspace_rules.py"):
        tree = ast.parse((Path(__file__).resolve().parents[1] / name).read_text(encoding="utf-8"))
        mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module and n.level == 0}
        assert "sports" not in mods, name
        if name == "workspace_newsports.py":
            assert "gradecore" not in mods                    # no policy, no forecasting on the web: it only removes


def test_web_and_sports_constants_agree():
    assert wn.NEW_SPORTS == member.NEW_SPORTS == workspace_api.NEW_SPORTS
    assert wn.SNAPSHOT_MAX_AGE_S == member.SNAPSHOT_MAX_AGE_S and wn.QUOTE_MAX_AGE_S == member.QUOTE_MAX_AGE_S
    assert wn.SETTLE_IDS == member.SETTLE_IDS_MAX and wn.SCHEMA == member.SCHEMA
    assert [wn.switch_name(s) for s in wn.NEW_SPORTS] == [member.switch_name(s) for s in member.NEW_SPORTS]
    assert all(s in workspace_store.SPORTS for s in wn.NEW_SPORTS)
    assert workspace_api.READ_SPORTS == ("cs2", "lol", "nba", "nfl", "soccer", "tennis", "dota")
    assert all(s not in workspace_api.SLIP_SPORTS for s in wn.NEW_SPORTS)


def test_store_migrates_a_dota_era_receipts_table_without_losing_rows(tmp_path):
    """A workspace.db written while receipts took the seven released sports: opening it rebuilds the receipts table in one transaction
    (every receipt and its settlements kept, triggers back), and only then does it take a new-sport receipt."""
    old = workspace_store.RECEIPTS_DDL.replace(",'wnba','cbb','cfb','mlb','nhl','valorant','cod'", "")
    assert "'wnba'" not in old and "'dota'" in old
    path = tmp_path / "workspace.db"
    st = workspace_store.Store(path)
    st.close()
    con = sqlite3.connect(path)
    for t in ("receipts_no_update", "receipts_no_delete", "receipts_settle"):
        con.execute(f"DROP TRIGGER IF EXISTS {t}")
    con.execute("ALTER TABLE receipts RENAME TO receipts_new")
    con.execute(old)
    cols = ("receipt_id, member, slip_id, leg_no, tracked_at, sport, platform, row_id, offer_rev, side, line, line_type, "
            "forecast_id, match_slug, match_key, nick, prop, scope, payload, settle_key")
    con.execute(f"INSERT INTO receipts({cols}) VALUES('rc-1','m','sl-1',0,'2026-12-01T00:00:00Z','dota','underdog','r1','v1','over',"
                "20.5,'standard','f1','g1','g1','p1','kills','maps1_2','{}','dota|f1|over|20.5')")
    with pytest.raises(sqlite3.IntegrityError):
        con.execute(f"INSERT INTO receipts({cols}) VALUES('rc-2','m','sl-2',0,'2026-12-01T00:00:00Z','wnba','prizepicks','r2','v1','over',"
                    "14.5,'standard','f2','g2','g2','p2','points','full_game','{}','wnba|f2|over|14.5')")
    con.execute("DROP TABLE receipts_new")
    con.commit()
    settled = [r[1] for r in con.execute("PRAGMA table_info(settlements)")]
    con.close()
    st = workspace_store.Store(path)
    try:
        with st.reader(wait=5.0) as c:
            assert "'cod'" in c.execute("SELECT sql FROM sqlite_master WHERE name = 'receipts'").fetchone()[0]
            assert [r[0] for r in c.execute("SELECT receipt_id FROM receipts")] == ["rc-1"]
            names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type IN ('trigger', 'index') AND tbl_name = 'receipts'")}
        assert {"receipts_no_update", "receipts_no_delete"} <= names and settled
        c = sqlite3.connect(path)
        c.execute(f"INSERT INTO receipts({cols}) VALUES('rc-2','m','sl-2',0,'2026-12-01T00:00:00Z','wnba','prizepicks','r2','v1','over',"
                  "14.5,'standard','f2','g2','g2','p2','points','full_game','{}','wnba|f2|over|14.5')")
        c.commit()
        with pytest.raises(sqlite3.DatabaseError):
            c.execute("UPDATE receipts SET line = 1")
        c.close()
    finally:
        st.close()


# ---------------------------------------------------------------------------------------------------------------- review 2026-12-11

def test_logged_out_and_non_member_get_nothing_with_a_switch_on(ns, monkeypatch, tmp_path):
    """A current lettered WNBA snapshot and its switch on: a request with no session, or a session that is not a member, gets
    exactly what it gets for NBA (a released sport) - never a row, a card, a recheck or a tab - and the sports service is never asked."""
    import whop_auth
    a = S.artifact(tmp_path)
    publish(ns, monkeypatch, "wnba", [offer()], art=a)
    monkeypatch.setenv(SW["wnba"], "1")
    rid = next(iter(recs(ns, "wnba").values()))["offer"]["offer_id"]
    ns.ns["calls"].clear()
    fresh()
    monkeypatch.setattr(whop_auth, "session", lambda v: {"user": v[5:], "name": "Tester", "ok": True} if v and v.startswith("good-")
                        else {"user": v[3:], "name": "Lapsed", "ok": False} if v and v.startswith("nm-") else None)
    for who in (None, "nm-lapsed"):
        hdr = {"Cookie": f"{whop_auth.COOKIE}={who}"} if who else None
        for path in ("board?sport={s}", "line?sport={s}&book=prizepicks&id=" + rid, "me"):
            got = call(ns, "GET", API + path.format(s="wnba"), user=None, headers=hdr)
            ref = call(ns, "GET", API + path.format(s="nba"), user=None, headers=hdr)
            assert got[0] == ref[0] and got[0] in (401, 403), (who, path, got, ref)
            assert "wnba" not in json.dumps(got[1]).lower(), (who, path, got)
        leg = {"id": "x", "sport": "wnba", "book": "prizepicks", "row_id": rid, "side": "over", "line": 14.5}
        st, body = call(ns, "POST", API + "recheck", {"idem": "idem-anon", "legs": [leg]}, user=None, headers=hdr)
        assert st in (401, 403), (who, st, body)
    assert not ns.ns["calls"]


@pytest.mark.parametrize("owner", [True, False])
def test_owner_sees_exactly_what_a_member_sees_with_flags_off(ns, monkeypatch, tmp_path, owner):
    a = S.artifact(tmp_path)
    publish(ns, monkeypatch, "wnba", [offer()], art=a)
    monkeypatch.delenv(member.SNAPSHOT_ENV)
    monkeypatch.setattr(server.Handler, "_sports_owner", lambda self: owner)
    st, me = call(ns, "GET", API + "me")
    assert st == 200 and not set(me["sports"]) & set(wn.NEW_SPORTS) and "new_sports" not in me["features"]
    for s in wn.NEW_SPORTS:
        assert call(ns, "GET", API + f"board?sport={s}") == call(ns, "GET", API + "board?sport=zzz")
    assert not ns.ns["calls"]


@pytest.mark.parametrize("field,why", [("forecast_confirmed_at", "forecast_stale"), ("source_checked_at", "source_stale")])
def test_web_drops_a_row_whose_forecast_or_source_is_stale(ns, monkeypatch, tmp_path, field, why):
    """Defence in depth: the web re-checks each source's own timestamp in the snapshot row (old or missing -> left off)."""
    a = S.artifact(tmp_path)
    publish(ns, monkeypatch, "wnba", [offer(), offer(oid="w2")], art=a)
    monkeypatch.setenv(SW["wnba"], "1")
    snap = json.loads((ns.root / "wnba" / member.SNAPSHOT_NAME).read_text())
    snap["rows"][0]["join"][field] = (now() - timedelta(days=1)).isoformat()
    snap["rows"][1]["join"].pop(field)
    member.write(ns.root / "wnba" / member.SNAPSHOT_NAME, snap)
    fresh()
    assert recs(ns, "wnba") == {} and wn._SNAP["wnba"]["left"] == {why: 2}


def test_lean_stays_a_lean_and_a_line_off_the_model_side_is_a_model_estimate(ns, monkeypatch, tmp_path):
    """Owner rules: a sub-threshold pick on the model's own (offered) side stays "Lean Over" (0U, trackable like every sport);
    an Over-only line where the model favours Under (os-3 model_side_not_offered) is "Model estimate": no letter, no Lean, no
    stake, never a slip leg - also when an older snapshot row still carries "Lean Over" for it (the web re-checks)."""
    import offer_sides
    for po, pu in ((0.3, 0.7), (0.7, 0.3), (0.5, 0.5), (0.53, 0.47), (None, 0.4)):
        assert member.model_side(po, pu) == offer_sides.model_side({"p_over": po, "p_under": pu})[0]
    art = S.artifact(tmp_path, sport="valorant", stat="kills", scope="maps1_2", platform="underdog")
    mk = lambda oid, line: offer("valorant", oid, stat="kills", scope="maps1_2", line=line, platform="underdog", sides=("over",),
                                 player="P" + oid, team="Paper Rex", opponent="Sentinels", teams=["Paper Rex", "Sentinels"],
                                 match="Paper Rex vs Sentinels")
    lean, off = mk("v1", 30.5), mk("v2", 34.5)
    S.offers_file(ns.root, "valorant", [lean, off], platform="underdog")
    S.put(ns.root, S.receipt(lean, p_over=0.53, inputs_hash="h-v1"))
    S.put(ns.root, S.receipt(off, p_over=0.30, inputs_hash="h-v2"))
    monkeypatch.setenv(nsp.ARTIFACT_ENV, str(art))
    monkeypatch.setenv(member.SNAPSHOT_ENV, "1")
    assert member.run(ns.root, sports=["valorant"])["sports"]["valorant"]["status"] == "ok"
    monkeypatch.setenv(SW["valorant"], "1")
    fresh()
    rows = {r["player"]["name"]: r for r in recs(ns, "valorant").values()}
    a, b = rows["Pv1"], rows["Pv2"]
    assert (a["scout"]["grade"], a["scout"]["side"], a["scout"]["units"], a["slip_ok"]) == ("Lean", "over", 0.0, True)
    assert (b["scout"]["grade"], b["scout"]["side"], b["scout"]["units"], b["slip_ok"]) == (None, None, None, False)
    assert b["scout"]["hold"]["short"] == "Model estimate" and "Lean" not in json.dumps(b)
    st, chk = recheck(ns, [wire(b, "over")])
    assert st == 200 and "no_forecast" in codes(chk, wire(b, "over"))
    # an older snapshot row that still says "Lean Over" on the off-model-side line: the web withholds it too
    snap = json.loads((ns.root / "valorant" / member.SNAPSHOT_NAME).read_text())
    for row in snap["rows"]:
        if row["offer"]["offer_id"] == "v2":
            row["policy"].update(letters=True, letter="Lean", stake_units=0.0, slip_ok=True, chosen_side="over", chosen_p=0.3,
                                 label="Lean Over")
    member.write(ns.root / "valorant" / member.SNAPSHOT_NAME, snap)
    fresh()
    b = {r["player"]["name"]: r for r in recs(ns, "valorant").values()}["Pv2"]
    assert (b["scout"]["grade"], b["slip_ok"]) == (None, False) and "Lean" not in json.dumps(b)


# ---------------------------------------------------------------------------------------------------------------- ns-all-lines-1212

def _job(fx, monkeypatch, sport, offers, receipts, platform="prizepicks", art=None):
    """The sports job over `offers`, with shadow receipts for `receipts` only (most live offers have none)."""
    S.offers_file(fx.root, sport, offers, platform=platform)
    for o, p_over in receipts:
        S.put(fx.root, S.receipt(o, p_over=p_over, inputs_hash="h-" + o["offer_id"] + str(o["line"])))
    if art is not None:
        monkeypatch.setenv(nsp.ARTIFACT_ENV, str(art))
    monkeypatch.setenv(member.SNAPSHOT_ENV, "1")
    out = member.run(fx.root, sports=[sport])
    assert out["sports"][sport]["status"] == "ok", out
    monkeypatch.setenv(SW[sport], "1")
    fresh()
    return out


def test_an_unjoined_fresh_offer_shows_as_no_forecast(ns, monkeypatch, tmp_path):
    """Fails on the old code (an offer with no forecast receipt was no row). Wording = main's ungraded rows
    (workspace_sports.no_forecast); no chance, letter or stake; view only; recheck / track refuse it; its card opens."""
    a = S.artifact(tmp_path)
    j = offer(oid="j1", player="Lettered Player")
    n = offer(oid="n1", player="Bare Player", stat="rebounds", line=6.5)
    x = offer(oid="x1", player="Other Stat", stat="fantasy_score", label="Fantasy Score", line=30.5)
    stale = offer(oid="s1", player="Stale Quote", seen=now() - timedelta(seconds=member.QUOTE_MAX_AGE_S + 5))
    started = offer(oid="s2", player="Started Game", start=now() - timedelta(minutes=2))
    _job(ns, monkeypatch, "wnba", [j, n, x, stale, started], [(j, 0.72)], art=a)
    rows = {r["player"]["name"]: r for r in recs(ns, "wnba").values()}
    assert set(rows) == {"Lettered Player", "Bare Player", "Other Stat"}          # a stale or started offer never shows
    assert rows["Lettered Player"]["scout"]["grade"] and rows["Lettered Player"]["slip_ok"]
    for name, short, reason in (("Bare Player", "No forecast", "Grader has no forecast for this line."),
                                ("Other Stat", "Stat not graded", "Grader's model does not cover Fantasy Score.")):
        r = rows[name]
        sc = r["scout"]
        assert sc["hold"] == {"short": short, "reason": reason} and sc["validation"]["label"] == short
        assert (sc["side"], sc["p_side"], sc["p_over"], sc["p_under"], sc["grade"], sc["units"], sc["projection"]) == (None,) * 7
        assert r["research_only"] and r["slip_ok"] is False and r["offer"]["over"]["offered"] and r["offer"]["under"]["offered"]
        st, doc = call(ns, "GET", API + f"line?sport=wnba&book=prizepicks&id={r['offer']['offer_id']}")
        assert st == 200 and doc["forecast"] is None and doc["record"]["scout"]["hold"]["short"] == short
        for side in ("over", "under"):
            leg = wire(r, side)
            st, chk = recheck(ns, [leg], idem=f"idem-bare-{name[:3]}-{side}")
            assert st == 200 and not chk["legs"][leg["id"]]["ok"] and "no_forecast" in codes(chk, leg), chk
            st, tr = call(ns, "POST", API + "track", {"idem": f"idem-tb-{name[:3]}-{side}", "legs": [leg], "entry_key": "prizepicks",
                                                      "entry_type": "power"})
            assert st == 409 and not tr["ok"]
    text = json.dumps(rows)
    for banned in ("hit rate", "Hit rate", "Player research", "No grade", "pending review", "not yet", "unvalidated", "shadow"):
        assert banned not in text, banned
    assert wn._SNAP["wnba"]["rows"] == 3 and json.loads(wn._SNAP["wnba"]["body"])["coverage"]["with_history"] == 1
    # the web re-checks the offer itself: an unjoined row whose game has started is left off (defence in depth)
    snap = json.loads((ns.root / "wnba" / member.SNAPSHOT_NAME).read_text())
    for row in snap["rows"]:
        if row["offer"]["offer_id"] == "n1":
            row["offer"]["start"] = (now() - timedelta(minutes=1)).isoformat()
        if row["offer"]["offer_id"] == "x1":
            row["quote"]["expires_at"] = (now() - timedelta(seconds=1)).isoformat()
    member.write(ns.root / "wnba" / member.SNAPSHOT_NAME, snap)
    fresh()
    assert {r["player"]["name"] for r in recs(ns, "wnba").values()} == {"Lettered Player"} and wn._SNAP["wnba"]["left"] == {"expired": 2}


def test_model_estimate_rows_show_the_model_side_and_chances(ns, monkeypatch, tmp_path):
    """A joined row the policy gives no letter (no artifact) shows the model's side, its chance and P(Over) / P(Under) excluding
    pushes, shown 0.1% .. 99.9% - never a letter, a Lean, a stake or a leg. Letters come only with the passing artifact."""
    from gradecore import dota_policy
    assert (wn.DISPLAY_MIN, wn.DISPLAY_MAX) == (dota_policy.DISPLAY_MIN, dota_policy.DISPLAY_MAX)
    o1, o2, o3 = offer(oid="m1", player="Over Read"), offer(oid="m2", player="Under Read", line=20.5), offer(oid="m3", player="Sure")
    S.offers_file(ns.root, "wnba", [o1, o2, o3])
    S.put(ns.root, S.receipt(o1, p_over=0.54, p_push=0.1, inputs_hash="h1"))
    S.put(ns.root, S.receipt(o2, p_over=0.2, inputs_hash="h2"))
    S.put(ns.root, S.receipt(o3, p_over=0.99995, inputs_hash="h3"))
    _job(ns, monkeypatch, "wnba", [o1, o2, o3], [])
    rows = {r["player"]["name"]: r for r in recs(ns, "wnba").values()}
    a, b, c = rows["Over Read"]["scout"], rows["Under Read"]["scout"], rows["Sure"]["scout"]
    assert (a["side"], a["grade"], a["units"], rows["Over Read"]["slip_ok"]) == ("over", None, None, False)
    assert a["p_over"] == pytest.approx(0.6) and a["p_under"] == pytest.approx(0.4) and a["p_side"] == a["p_over"] and a["p_push"] == 0.1
    assert (b["side"], b["p_side"], b["p_under"]) == ("under", pytest.approx(0.8), pytest.approx(0.8))
    assert (c["side"], c["p_side"], c["p_over"], c["p_under"]) == ("over", 0.999, 0.999, 0.001)     # display clamp
    for sc in (a, b, c):
        assert sc["hold"]["short"] == "Model estimate" and sc["validation"]["kind"] == "model_estimate"
    assert "Lean" not in json.dumps(rows)
    leg = wire(rows["Over Read"], "over")                                 # the model's own side: still never a leg without a letter
    st, chk = recheck(ns, [leg])
    assert st == 200 and "no_forecast" in codes(chk, leg)
    # the same rows with the passing artifact named: letters (policy-gated, sports side), nothing else changes how they are read
    _job(ns, monkeypatch, "wnba", [o1, o2, o3], [], art=S.artifact(tmp_path))
    lettered = {r["player"]["name"]: r for r in recs(ns, "wnba").values()}
    assert lettered["Under Read"]["scout"]["grade"] and lettered["Under Read"]["scout"]["side"] == "under"
    assert lettered["Under Read"]["slip_ok"] and lettered["Under Read"]["scout"]["hold"] is None


def test_one_sided_line_off_the_model_side_has_no_side_and_no_leg(ns, monkeypatch, tmp_path):
    """Over-only line, the model favours Under (os-3 model_side_not_offered): no side, no p_side, no slip; the row reads the
    model's real estimate "Model: Under 70.0% · only Over offered", never a Lean."""
    o = offer("valorant", "v7", stat="kills", scope="maps1_2", line=34.5, platform="underdog", sides=("over",), player="Off Side",
              team="Paper Rex", opponent="Sentinels", teams=["Paper Rex", "Sentinels"], match="Paper Rex vs Sentinels")
    _job(ns, monkeypatch, "valorant", [o], [(o, 0.30)], platform="underdog")
    r = next(iter(recs(ns, "valorant").values()))
    sc = r["scout"]
    assert (sc["side"], sc["p_side"], sc["grade"], sc["units"], r["slip_ok"]) == (None, None, None, None, False)
    assert sc["p_under"] == pytest.approx(0.7) and sc["offer_fact"]["kind"] == "model_side_not_offered"
    assert sc["offer_fact"]["actionable"] is False and sc["offer_fact"]["label"] == "Model: Under 70.0% · only Over offered"
    assert "Lean" not in json.dumps(r)
    leg = wire(r, "over")
    st, chk = recheck(ns, [leg])
    assert st == 200 and "no_forecast" in codes(chk, leg)
    st, doc = call(ns, "GET", API + f"line?sport=valorant&book=underdog&id={r['offer']['offer_id']}")
    assert st == 200 and "p_side" not in doc["forecast"]                  # the card prints no side chance where the board shows none


def test_joined_rows_change_only_by_the_newly_shown_chance_fields(ns, monkeypatch, tmp_path):
    """Byte-for-byte: a lettered row's record is untouched, and a no-letter row's record differs from the old one (the same
    builder without the model-estimate step) only in side / p_side / p_over / p_under / p_push (+ the os-3 fact). Fails on the
    old code (no model-estimate step)."""
    a = S.artifact(tmp_path)
    rows = [offer(oid="g1"), offer(oid="g2", stat="rebounds", line=6.5),
            offer("wnba", "g3", platform="underdog", sides=("over",), line=12.5)]
    S.offers_file(ns.root, "wnba", rows[:2])
    _job(ns, monkeypatch, "wnba", rows[2:], [(rows[0], 0.72), (rows[1], 0.66), (rows[2], 0.58)], platform="underdog", art=a)
    snap = member.read_snapshot(ns.root, "wnba")
    assert snap and len(snap["rows"]) == 3

    def flat(d, p=""):
        out = {}
        for k, v in d.items():
            out.update(flat(v, p + k + ".") if isinstance(v, dict) else {p + k: v})
        return out
    new = {r["offer"]["offer_id"]: json.dumps(wn._record(r, "wnba"), sort_keys=True) for r in snap["rows"]}
    monkeypatch.setattr(wn, "_estimate", lambda rec, f, sides: rec)
    old = {r["offer"]["offer_id"]: json.dumps(wn._record(r, "wnba"), sort_keys=True) for r in snap["rows"]}
    assert new["g1"] == old["g1"] and json.loads(new["g1"])["scout"]["grade"]           # lettered: byte-identical
    allowed = {"scout.side", "scout.p_side", "scout.p_over", "scout.p_under", "scout.p_push"}
    for k in ("g2", "g3"):
        fn, fo = flat(json.loads(new[k])), flat(json.loads(old[k]))
        diff = {x for x in set(fn) | set(fo) if fn.get(x, "<none>") != fo.get(x, "<none>")}
        # E24 (default on): the newly shown chance is what the one-sided payout rule reads, so its stake fact may change with it
        assert allowed <= diff and diff - allowed <= {"scout.offer_fact.kind", "scout.offer_fact.actionable",
                                                      "scout.offer_fact.text", "scout.offer_fact.stake", "scout.stake_reason"}, (k, diff)


def test_unjoined_offer_groups_with_its_joined_game_and_player(ns, monkeypatch, tmp_path):
    """One game, one player, one key: an unjoined offer of the same provider game / player as a joined row reads that row's
    canonical event id and player key (the board groups them); the card's books list both lines of the player's game."""
    j = offer(oid="k1", player="Pat One", event_id="wnba:prizepicks:g-77", player_id="wnba:prizepicks:p-9")
    same = offer(oid="k2", player="Pat One", stat="rebounds", line=6.5, event_id="wnba:prizepicks:g-77",
                 player_id="wnba:prizepicks:p-9")
    _job(ns, monkeypatch, "wnba", [j, same], [(j, 0.7)])
    rows = {r["market"]["stat"]: r for r in recs(ns, "wnba").values()}
    a, b = rows["points"], rows["rebounds"]
    assert b["scout"]["hold"]["short"] == "No forecast" and a["scout"]["side"] == "over"
    assert (b["event"]["id"], b["player"]["key"]) == (a["event"]["id"], a["player"]["key"]) and b["event"]["id"].startswith("wnba:espn:")


def test_no_new_sport_row_without_a_letter_is_ever_a_generated_slip_leg(ns, monkeypatch, tmp_path):
    """Auto-build's pool (slip_quality.exclusion): every no-letter row (Model estimate, No forecast) is held - a side alone never makes
    a leg. gen-1: a new sport is a slip-pool sport; with the switch off it is not, as before."""
    import slip_quality as sq
    o1, o2 = offer(oid="p1", player="Model Est"), offer(oid="p2", player="No Fc", stat="rebounds", line=6.5)
    _job(ns, monkeypatch, "wnba", [o1, o2], [(o1, 0.7)])
    got = list(recs(ns, "wnba").values())
    assert len(got) == 2 and {r["scout"]["hold"]["short"] for r in got} == {"Model estimate", "No forecast"}
    legs, why = sq.pool(got, research_ok=True)
    assert legs == [] and why == {"held": 2}
    monkeypatch.setenv("SCOUT_GEN_ALL_SPORTS", "0")
    legs, why = sq.pool(got, research_ok=True)
    assert legs == [] and why == {"sport": 2}
    for r in got:
        assert sq.exclusion(dict(r, sport="nba"), datetime.now(timezone.utc), None, True) == "held"


def test_web_accepts_sports_snapshot_limits_and_labels_exact_scope():
    import workspace_newsports as wn
    import workspace_sports
    from sports.new_sports import member
    assert wn.MAX_ROWS == member.MAX_ROWS == workspace_sports.MAX_RECORDS
    assert member.MAX_BYTES < workspace_sports.RESP_MAX
    assert wn.period_label("maps1_3") == "Maps 1-3"


def test_fast_inventory_is_bounded_single_flight_and_recovers(monkeypatch):
    import threading
    import workspace_newsports as wn
    blocked = threading.Event()
    slow_started = threading.Event()
    calls = []
    def simulated(srv, sport):
        calls.append(sport)
        if sport == "cod":
            slow_started.set()
            assert blocked.wait(6)
        return {"rows": 2}
    monkeypatch.setattr(wn, "_SNAP", {})
    monkeypatch.setattr(wn, "_INVENTORY", {})
    monkeypatch.setattr(wn, "enabled", lambda: {"wnba", "cod"})
    monkeypatch.setattr(wn, "snapshot", simulated)
    monkeypatch.setattr(wn, "visible", lambda s: True)
    try:
        assert wn.inventory(None, ["cod", "wnba", "mlb"], .35) == ({"wnba"}, True)
        assert slow_started.is_set()
        assert wn.inventory(None, ["cod"], 0) == (set(), True)
        assert calls.count("cod") == 1 and "mlb" not in calls
    finally:
        blocked.set()
    assert wn.inventory(None, ["cod", "wnba"], 2) == ({"cod", "wnba"}, False)


def _cod_active_card(row,mp):
    from types import SimpleNamespace
    from sports.new_sports import identity
    from sports.tests.test_cod_active_1213 import AT
    ww = wn
    rec=ww._bare_record(row,"cod")
    mp.setattr(ww,"time",SimpleNamespace(time=lambda:identity.instant(AT).timestamp()))
    k=("prizepicks",row["row_id"])
    mp.setitem(ww._SNAP,"cod",{"index":{k:{"rec":rec,"row":row}}})
    code,doc=ww.line_doc(None,"cod",*k)
    assert code==200 and doc["forecast"] is None and not rec["slip_ok"]
    assert rec["scout"]["p_side"] is None and rec["scout"]["projection"] is None
    return doc



def test_active_cod_exact_games_on_card(tmp_path,monkeypatch):
    from sports.tests.test_cod_active_1213 import fixture, apply
    rows=fixture(tmp_path)
    assert apply(tmp_path,rows)==8
    doc=_cod_active_card(rows[0],monkeypatch)
    assert len(doc["history"]["series"])==4


def test_active_cod_map7_other_modes_stay_separate_on_card(tmp_path,monkeypatch):
    from sports.tests.test_cod_active_1213 import fixture, apply
    rows=fixture(tmp_path,scope="map7")
    assert apply(tmp_path,rows)==0
    doc=_cod_active_card(rows[0],monkeypatch)
    assert not doc["history"]["series"] and doc["history"]["scope"]=="map7"
    assert "12.0 kills per map" in str(doc["context"])
    rows[0]["prior_modes"]=rows[1]["prior_modes"]
    assert "12.0 kills per map" not in str(_cod_active_card(rows[0],monkeypatch)["context"])
    rows[0]["prior_modes"]["period"]="map5"
    assert "12.0 kills per map" not in str(_cod_active_card(rows[0],monkeypatch)["context"])



def test_current_valorant_research_cannot_turn_into_a_pick(tmp_path):
    from sports.tests.test_vlr_later_1213 import setup, vl, NOW, START
    rows=setup(tmp_path)
    assert vl.attach(tmp_path,rows,NOW,50000,4)==1
    x=rows[0]
    x["row_id"]="n-"+hashlib.sha256(b"valorant|prizepicks|0").hexdigest()[:24]
    x["offer"].update(label="MAP 4 Kills",sides={"over":{}},variant="standard",revision="1",match="Blue")
    rec=wn._bare_record(x,"valorant")
    games=wn._past_games(x,"valorant")
    assert len(games)==1 and rec["history"]["l10"]["n"]==1
    assert "2 maps" in str(wn._vlr_previous(x,games))
    assert not rec["slip_ok"] and rec["scout"]["projection"] is None
    assert rec["scout"]["p_side"] is None and rec["scout"]["units"] is None
    x["vlr_prior"]["player_id"]="valorant:prizepicks:5"
    assert not wn._vlr_previous(x,games)
    x["research_log"]["games"][0][1]=START
    assert not wn._past_games(x,"valorant")


@pytest.mark.parametrize("linked", [True, False])
def test_valorant_prior_only_contract(tmp_path, linked):
    """Drive the web adapter with the sports worker's actual history fixture."""
    from sports.tests import test_val_history_1214 as val

    r = val.prior_case(tmp_path, linked)
    AT, instant = val.AT, val.instant
    assert wn._bare_problem(r, "valorant", instant(AT).timestamp()) is None
    record = wn._bare_record(r, "valorant")
    assert not record["slip_ok"] and record["research_only"]
    assert "Previous series only" in record["scout"]["hold"]["reason"]
    assert record["history"]["avg"] == 23 and len(wn._past_games(r, "valorant")) == 1
    assert not any(record["scout"].get(k) for k in ("p_side", "grade", "units", "projection", "side"))
    assert not record.get("point_estimate")


def test_college_scoring_minutes_reach_only_verified_cbb_cards(tmp_path, monkeypatch):
    """The web adapter reads the real college worker output, including its fallback policy."""
    import copy
    from sports.tests.test_basketball_projection_1215 import college_world

    college_world(tmp_path)
    doc = member.build(tmp_path, "cbb", env=S.on("cbb"))
    off = member.build(tmp_path, "cbb", env=dict(S.on("cbb"), SPORTS_CBB_ROTATION="0"))
    assert sum("rotation" in row for row in doc["rows"]) == 4
    for row, old in zip(doc["rows"], off["rows"]):
        if not row.get("rotation"):
            continue
        live, base = wn._record(row, "cbb"), wn._record(old, "cbb")
        assert live["scout"]["projection"] == row["rotation"]["mean"]
        assert live["scout"]["projection_model"] == row["rotation"]["model"]
        assert live["scout"]["read_rev"] != base["scout"]["read_rev"]
        for key in ("grade", "side", "p_over", "p_under", "p_push", "p_side", "units"):
            assert live["scout"][key] == base["scout"][key]
        assert not live["slip_ok"]

    row = next(r for r in doc["rows"] if "rotation" in r)
    r = copy.deepcopy(row)
    side = "under" if r["forecast"]["p_over"] > r["forecast"]["p_under"] else "over"
    r["offer"]["sides"] = {side: r["offer"]["sides"][side]}
    rec = wn._record(r, "cbb")
    assert rec["scout"]["side"] is None and rec["scout"]["grade"] is None and not rec["slip_ok"]
    assert rec["scout"]["projection"] == row["rotation"]["mean"]
    for lg in ("wnba", "mlb", "cfb", "nhl", "cod", "valorant"):
        other = copy.deepcopy(row)
        other["offer"]["sport"] = lg
        assert "rotation" not in wn._record(other, lg)["scout"]
    for patch in ({"minutes": 0}, {"mean": float("inf")}, {"model": "future"}, {"games": 2}):
        r = dict(row, rotation=dict(row["rotation"], **patch))
        assert wn._record(r, "cbb")["scout"]["projection"] == row["forecast"]["projection"]
    monkeypatch.setitem(wn._SNAP, "cbb", {"props": {}, "index": {
        (row["offer"]["platform"], row["row_id"]): {"rec": wn._record(row, "cbb"), "row": row}}})
    code, card = wn.line_doc(None, "cbb", row["offer"]["platform"], row["row_id"])
    assert code == 200
    assert card["forecast"]["projection"] == card["record"]["scout"]["projection"] == row["rotation"]["mean"]
    assert card["forecast"]["rotation"]["minutes"] == row["rotation"]["minutes"]


def test_cbb_new_quote_does_not_redate_a_playing_time_projection(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from sports.new_sports import current_quotes
    from sports.tests.test_basketball_projection_1215 import college_world

    college_world(tmp_path)
    doc = member.build(tmp_path, "cbb", env=S.on("cbb"))
    row = next(r for r in doc["rows"] if r.get("rotation"))
    prior = wn._record(row, "cbb")["scout"]
    then = member._instant(row["join"]["evaluated_at"])
    updated = then + timedelta(seconds=2)
    offer = dict(row["offer"], observed_at=member._iso(updated))
    renewed = current_quotes._reconcile("cbb", row["row_id"], offer, row, None, updated)
    assert renewed["join"]["evaluated_at"] != row["join"]["evaluated_at"]
    assert renewed["join"]["quote_observed_at"] == offer["observed_at"]
    monkeypatch.setattr(wn, "time", SimpleNamespace(time=updated.timestamp))
    assert wn._row_problem(renewed, "cbb", updated.timestamp()) is None
    rec = wn._record(renewed, "cbb")
    key = (offer["platform"], row["row_id"])
    monkeypatch.setitem(wn._SNAP, "cbb", {"props": {}, "index": {key: {"rec": rec, "row": renewed}}})
    code, card = wn.line_doc(None, "cbb", *key)
    assert code == 200
    current = rec["scout"]
    for field in ("read_rev", "projection", "rotation", "grade", "units", "p_side"):
        assert prior[field] == current[field]
    assert prior["projection_at"] == current["projection_at"] == row["forecast"]["forecast_at"]
    assert card["forecast"]["projection_at"] == card["forecast"]["made_at"] == current["projection_at"]
    assert card["record"]["scout"]["projection_at"] == current["projection_at"]


@pytest.mark.parametrize("side,line,average,offered,split", [
    ("under", 18.5, 20.0, ("over", "under"), True),
    ("over", 19.5, 18.5, ("over",), True),
    ("under", 18.5, 18.51, ("over", "under"), True),
    ("over", 18.5, 18.5, ("over", "under"), False),
    ("under", 18.5, 18.3, ("over", "under"), False),
    ("under", 18.5, 20.0, ("over",), False),
])
def test_cbb_split_label_never_changes_the_model_or_offered_side(side, line, average, offered, split):
    sc = dict(side=side, rotation={"minutes": 32.0}, projection=average, p_side=.58,
              hold={"short": "Model estimate"}, validation={"kind": "model_estimate"}, grade=None, units=None)
    row = dict(scout=sc, offer=dict(line=line, over=dict(offered="over" in offered),
                                  under=dict(offered="under" in offered)), slip_ok=False)
    wn._college_split(row)
    assert bool(sc.get("rotation_split")) is split
    if split:
        assert sc["hold"]["short"] == "Models differ"
        assert str(average) in sc["hold"]["reason"] and side.title() in sc["hold"]["reason"]
    assert sc["side"] == side and sc["p_side"] == .58 and sc["projection"] == average
    assert not sc["grade"] and not sc["units"] and not row["slip_ok"]
    held = dict(sc, p_side=None, chance_withheld=True, hold={"short": "Withheld"})
    held.pop("rotation_split", None)
    wn._college_split(dict(row, scout=held))
    assert "rotation_split" not in held and held["hold"]["short"] == "Withheld"


@pytest.mark.parametrize("total,side,shown", [
    (5.536446, "under", "5.54 points"),
    (5.470512, "over", "5.47 points"),
    (5.500003, "under", "just above 5.5 points"),
    (5.499999, "over", "just below 5.5 points"),
])
def test_college_close_line_explains_direction_without_false_precision(total, side, shown):
    sc = dict(side=side, projection=total, rotation={"minutes": 20.0}, p_side=.51,
              hold={"short": "Model estimate"}, validation={"kind": "model_estimate"})
    wn._college_split(dict(scout=sc, offer=dict(line=5.5, under=dict(offered=True), over=dict(offered=True)),
                           market=dict(stat="points")))
    assert shown in sc["hold"]["reason"]
    assert str(total) not in sc["hold"]["reason"]
    assert sc["projection"] == total and sc["rotation_split"] and sc["p_side"] == .51


def test_worker_member_and_prior_receipt_unchanged(tmp_path, monkeypatch):
    from copy import deepcopy
    from history_point import cfb_usage as usage
    from sports.tests.test_cfb_usage_1217 import build, enable_usage, T
    enable_usage(monkeypatch)
    doc, fixtures = build(tmp_path, monkeypatch, dual=True)
    assert len(doc["rows"]) == 2
    source = deepcopy(doc)
    for row in doc["rows"]:
        assert wn._row_problem(row, "cfb", T.timestamp()) is None
        record = wn._record(row, "cfb")
        point = record["point_estimate"]
        control = row["research_log"]["point"]
        assert control["model"] == "history-p1" and point["reference"] == control
        assert point["model"] == usage.VERSION and point["projection"] != control["projection"]
        assert point["version"] == usage.VERSION_SHA and point["n"] == control["n"] == 7
        assert record["research_only"] and not record["slip_ok"] and "forecast" not in row
        assert all(
            record["scout"][key] is None
            for key in ("side", "grade", "units", "projection", "p_side", "p_over", "p_under", "forecast_at")
        )
    assert source == doc
    monkeypatch.setenv("SCOUT_CFB_USAGE_FORM", "0")
    without = member.build(tmp_path, "cfb", now=T)
    for r in source["rows"]:
        assert r["research_log"].pop("cfb_usage")
    assert without["rows"] == source["rows"]


@pytest.mark.parametrize("market", ["pass_yds", "pass_rush_yds"])
def test_usage_sample_included_without_changing_control(tmp_path, monkeypatch, market):
    from copy import deepcopy
    from sports.new_sports import period_model
    from sports.tests.test_cfb_usage_1217 import build, enable_usage
    enable_usage(monkeypatch)
    doc, fixtures = build(tmp_path, monkeypatch, market)
    (row,) = doc["rows"]
    prior = deepcopy(row)
    prior["research_log"].pop("cfb_usage")
    verify = period_model.history_pair(tmp_path / "cfb", "cfb", doc, known=fixtures)
    assert verify(row) == verify(prior)
    monkeypatch.setenv("SCOUT_CFB_USAGE_" + market.upper(), "0")
    assert wn._record(row, "cfb") == wn._record(prior, "cfb")


def test_rechecked_receipt_bound_to_exact_terms(tmp_path, monkeypatch):
    import time
    from history_point import cfb_usage as usage, cfb_form
    from sports.tests.test_cfb_usage_1217 import build, unpack, enable_usage, stamp
    enable_usage(monkeypatch)
    doc, _ = build(tmp_path, monkeypatch)
    (row,) = doc["rows"]
    proof, history = unpack(tmp_path, row)
    log = row["research_log"]
    row["link"] = {k: proof[k] for k in ("player_id", "event_id")}
    row["quote"]["missing_reason"] = "quote_differs"
    del log["cfb_usage"]
    assert "point_estimate" not in wn._record(row, "cfb")
    cfb_form.bind(row, log, stamp(0), proof)
    assert cfb_form.verified(row)
    assert usage.attach([(row, proof, history)], stamp(0), 5000, time.monotonic() + 2) == 1
    assert cfb_form.verified(row)
    previous = wn._record(row, "cfb")["point_estimate"]
    assert previous["model"] == usage.VERSION
    monkeypatch.setenv("SCOUT_CFB_PRICE_FORM", "0")
    assert "point_estimate" not in wn._record(row, "cfb")
    monkeypatch.setenv("SCOUT_CFB_PRICE_FORM", "1")
    row["offer"]["line"] += 0.5
    assert "point_estimate" not in wn._record(row, "cfb")
    cfb_form.bind(row, log, stamp(0), proof)
    assert wn._record(row, "cfb")["point_estimate"] == log["point"]
    assert usage.attach([(row, proof, history)], stamp(0), 5000, time.monotonic() + 2) == 1
    assert wn._record(row, "cfb")["point_estimate"]["projection"] == previous["projection"]


@pytest.mark.parametrize(
    "fault", ["measure", "model", "proof", "date", "start", "sides", "revision", "link", "expired"]
)
def test_tampering_never_shows_the_trial(tmp_path, monkeypatch, fault):
    from history_point import cfb_usage as usage
    from sports.tests.test_cfb_usage_1217 import build, enable_usage, stamp
    enable_usage(monkeypatch)
    doc, _ = build(tmp_path, monkeypatch)
    (row,) = doc["rows"]
    log = row["research_log"]
    if fault == "measure":
        log["cfb_usage"][2] += 10
    elif fault == "model":
        log["cfb_usage"][0] = "other"
    elif fault == "proof":
        log["cfb_usage"][3] = "other"
    elif fault == "date":
        log["cfb_usage"][1] = stamp(-24)
    elif fault == "start":
        row["offer"]["start"] = stamp(7)
    elif fault == "sides":
        del row["offer"]["sides"]["under"]
    elif fault == "revision":
        row["offer"]["revision"] = "b" * 64
    elif fault == "link":
        row["link"] = {"event_id": "cfb:espn:other"}
    elif fault == "expired":
        row["quote"]["expires_at"] = stamp(0)
    assert wn._record(row, "cfb").get("point_estimate", {}).get("model") != usage.VERSION


def test_stale_and_non_qb_do_not_capture(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_PROJ_CFBYARDS_1227", "0")      # the average itself; its projection stands in test_cfb_yards_1227
    from sports.tests.test_cfb_usage_1217 import build, enable_usage, T
    enable_usage(monkeypatch)
    d, _ = build(tmp_path, monkeypatch, market="rush_yds")
    (row,) = d["rows"]
    assert "cfb_usage" not in row["research_log"]
    assert wn._record(row, "cfb")["point_estimate"]["model"] == "history-p1"
    monkeypatch.setattr(member, "source_success", lambda *_: T.timestamp() - member.SOURCE_MAX_AGE_S - 1)
    (row,) = member.build(tmp_path, "cfb", now=T)["rows"]
    assert "research_log" not in row


@pytest.mark.parametrize(
    "sport,market",
    [
        ("cbb", "rebounds"),
        ("nhl", "shots_on_goal"),
        ("nhl", "points"),
        ("nhl", "goals"),
        ("nhl", "assists"),
    ],
)
def test_worker_to_member_estimate(tmp_path, sport, market, monkeypatch):
    from copy import deepcopy
    from history_point import rate_projection as contract
    from sports.new_sports import history_fit_1217
    from sports.tests import test_basketball_projection_1215 as hoops
    from sports.tests import test_new_sports_member_1211 as board
    from sports.tests.test_member_rate_1217 import hockey, result

    if sport == "nhl":
        hockey(tmp_path, market)
    else:
        hoops.college_world(tmp_path)
    env = board.on(sport)
    doc = member.build(tmp_path, sport, env=env)
    row = result(doc, market)
    assert "workload" in row, (doc["counts"], row.get("policy"))
    assert doc["counts"]["workload"]["display"] == 1
    assert doc["counts"]["workload"]["reads"] == 1
    raw = member.build(tmp_path, sport, env=dict(env, SCOUT_MEMBER_WORKLOAD="0"))
    base = result(raw, market)
    assert "workload" not in base
    assert base["forecast"] == row["forecast"]
    assert base["policy"] == row["policy"]
    assert base["history"] == row["history"]
    assert [x["row_id"] for x in doc["rows"]] == [x["row_id"] for x in raw["rows"]]
    original = deepcopy(row)
    sc = wn._record(json.loads(json.dumps(row)), sport)["scout"]
    value, n, digest = contract.checked(row, sport)
    assert row == original
    # Exercise the actual inter-service JSON round trip, rendered board and card cache.
    wire = json.dumps(doc, sort_keys=True, allow_nan=False)
    monkeypatch.setattr(wn, "_SNAP", {})
    monkeypatch.setattr(
        wn.remote, "call", lambda *args, **kwargs: (json.loads(wire), {})
    )
    status, body = wn._build(None, sport)
    assert status == 200
    played = next(
        x
        for x in json.loads(body)["records"]
        if x["offer"]["offer_id"] == row["row_id"]
    )
    assert played["scout"] == sc
    params = (None, sport, row["offer"]["platform"], row["row_id"])
    status, card = wn.line_doc(*params)
    assert status == 200
    for key in ("projection", "projection_at", "projection_model", "workload_games"):
        assert card["forecast"][key] == sc[key]
    assert card["record"]["scout"] == sc
    assert card["forecast"]["id"] == row["forecast"]["id"]
    stable = hashlib.sha256(json.dumps([sc["projection_model"], n, value], sort_keys=True).encode()).hexdigest()  # rr-1221
    assert sc["read_rev"].endswith(stable[:16])
    # With a stale offer the remembered card must not present any prospective forecast.
    from types import SimpleNamespace

    monkeypatch.setattr(
        wn,
        "time",
        SimpleNamespace(time=lambda: wn._ts(row["join"]["expires_at"]) + 1),
    )
    assert wn.line_doc(*params)[0] == 404

    assert sc["workload_games"] == n >= 5 and sc["projection"] == value
    if sport == "cbb":
        assert sc["projection_model"] == contract.ROTATION
    else:
        assert sc["projection_model"] == history_fit_1217.VERSION == contract.VERSION
    assert sc["read_rev"] == row["forecast"]["id"] + "-" + stable[:16]
    # rr-1221: a renewal of the unchanged quote (new join times, re-sealed point) keeps the card identity; a new
    # number changes it; SCOUT_NS_READREV_STABLE=0 is the old sealed digest exactly.
    renewed = deepcopy(row)
    for k in [k for k in renewed["join"] if k.endswith("_age_s")]:
        renewed["join"][k] = (renewed["join"][k] or 0) + 7
    renewed["join"]["rr_1221_renewal"] = 1
    renewed["workload"][1] = contract.seal(renewed, renewed["workload"][0])
    assert contract.checked(renewed, sport) and renewed["workload"][1] != digest
    assert wn._record(renewed, sport)["scout"]["read_rev"] == sc["read_rev"]
    moved = deepcopy(row)
    moved["workload"][0]["mean"] = round(moved["workload"][0]["mean"] + 0.5, 3)
    moved["workload"][1] = contract.seal(moved, moved["workload"][0])
    if contract.checked(moved, sport):
        assert wn._record(moved, sport)["scout"]["read_rev"] != sc["read_rev"]
    monkeypatch.setenv("SCOUT_NS_READREV_STABLE", "0")
    assert wn._record(json.loads(json.dumps(row)), sport)["scout"]["read_rev"] == row["forecast"]["id"] + "-" + digest[:16]
    monkeypatch.delenv("SCOUT_NS_READREV_STABLE")
    baseline = wn._record(base, sport)["scout"]
    for field in (
        "side",
        "p_side",
        "p_over",
        "p_under",
        "p_push",
        "grade",
        "units",
        "forecast_at",
    ):
        assert sc.get(field) == baseline.get(field)
    assert not sc["grade"] and not sc["units"]
    assert wn._record(row, sport)["slip_ok"] is False
    monkeypatch.setenv(
        "SCOUT_MEMBER_WORKLOAD_" + sport.upper() + "_" + market.upper(), "0"
    )
    assert wn._record(row, sport)["scout"] == baseline


# ---------------------------------------------------------------------------------------------------------------- sweep-1220 NS-4
# One CBB line, one forecast -> one projection on every book. Display only; chances never move. Here (not a separate file)
# because this contract test is the one tests/ file allowed to drive the real sports member build (test_sports_isolation).
from copy import deepcopy as _ns4_copy  # noqa: E402
from history_point import rate_projection as _ns4_contract  # noqa: E402

_NS4_CHANCE = ("side", "p_side", "p_over", "p_under", "p_push", "grade", "units", "forecast_at", "model_version",
               "stake_reason", "chance_withheld")


def _ns4_higher_only(row):
    """An earlier Underdog snapshot with only Higher and no attached point."""
    twin = _ns4_copy(row)
    o = twin["offer"]
    o.update(platform="underdog", offer_id="ud-" + str(o["offer_id"]), sides={"over": {"multiplier": 1.0}})
    twin["row_id"] = "n-" + hashlib.sha256(f"cbb|underdog|{o['offer_id']}".encode()).hexdigest()[:24]
    twin.pop("workload", None)
    return twin


@pytest.fixture
def ns4_world(tmp_path, monkeypatch):
    from sports.tests import test_basketball_projection_1215 as hoops
    from sports.tests import test_new_sports_member_1211 as board_fx
    from sports.tests.test_member_rate_1217 import result
    hoops.college_world(tmp_path)
    doc = member.build(tmp_path, "cbb", env=board_fx.on("cbb"))
    row = result(doc, "rebounds")
    assert "workload" in row and _ns4_contract.checked(row, "cbb")
    return doc, row


def _ns4_board(doc, monkeypatch):
    wire = json.dumps(doc, sort_keys=True, allow_nan=False)
    monkeypatch.setattr(wn, "_SNAP", {})
    monkeypatch.setattr(wn.remote, "call", lambda *a, **k: (json.loads(wire), {}))
    status, body = wn._build(None, "cbb")
    assert status == 200
    return {(r["offer"]["platform"], r["offer"]["offer_id"]): r for r in json.loads(body)["records"]}


def test_identical_line_and_forecast_show_one_projection(ns4_world, monkeypatch):
    doc, row = ns4_world
    twin = _ns4_higher_only(row)
    doc["rows"].append(twin)
    shown = _ns4_board(doc, monkeypatch)
    pp, ud = shown[(row["offer"]["platform"], row["row_id"])], shown[("underdog", twin["row_id"])]
    for k in ("projection", "projection_model", "projection_at", "workload_games"):
        assert ud["scout"][k] == pp["scout"][k], k
    assert ud["scout"]["hold"]["reason"] == pp["scout"]["hold"]["reason"]
    if ud["scout"]["side"] == pp["scout"]["side"]:
        assert ud["scout"]["hold"] == pp["scout"]["hold"]
    value, n, digest = _ns4_contract.checked(row, "cbb")
    assert ud["scout"]["projection"] == value and ud["scout"]["read_rev"] == twin["forecast"]["id"] + "-" + hashlib.sha256(json.dumps([row["workload"][0]["version"], n, value], sort_keys=True).encode()).hexdigest()[:16]  # rr-1221
    # Chance, side, letter, stake and slip state equal the Underdog row's own, unshared reading.
    monkeypatch.setenv("SCOUT_CBB_SHARED_WORKLOAD", "0")
    own = _ns4_board(doc, monkeypatch)[("underdog", twin["row_id"])]
    assert own["scout"]["projection"] == twin["forecast"]["projection"] and not own["scout"].get("workload_games")
    for k in _NS4_CHANCE:
        assert ud["scout"].get(k) == own["scout"].get(k), k
    assert ud["slip_ok"] is own["slip_ok"] is False and ud["offer"] == own["offer"]
    # The card prints the same projection as the board.
    monkeypatch.delenv("SCOUT_CBB_SHARED_WORKLOAD")
    _ns4_board(doc, monkeypatch)
    status, card = wn.line_doc(None, "cbb", "underdog", twin["row_id"])
    assert status == 200 and card["forecast"]["projection"] == value and card["record"]["scout"] == ud["scout"]


@pytest.mark.parametrize("change", [
    lambda f, o: f.update(p_over=f["p_over"] - 0.01, p_under=f["p_under"] + 0.01),
    lambda f, o: f.update(forecast_at="2026-12-17T15:20:00+00:00"),
    lambda f, o: f.update(projection=f["projection"] + 0.5),
    lambda f, o: o.update(line=o["line"] + 1),
    lambda f, o: o.update(stat="assists"),
])
def test_a_different_forecast_or_line_shares_nothing(ns4_world, monkeypatch, change):
    doc, row = ns4_world
    twin = _ns4_higher_only(row)
    change(twin["forecast"], twin["offer"])
    twin["join"]["offer_revision"] = twin["offer"]["revision"]
    doc["rows"].append(twin)
    ud = _ns4_board(doc, monkeypatch).get(("underdog", twin["row_id"]))
    assert ud is None or not ud["scout"].get("workload_games")


def test_never_on_lettered_rows_other_sports_or_two_points(ns4_world, monkeypatch):
    doc, row = ns4_world
    twin = _ns4_higher_only(row)
    assert wn._sibling_workload(twin, "nhl", {wn._line_key(row): object()}) is None
    shared = wn._shared_workload([row], "cbb")
    assert wn._sibling_workload(twin, "cbb", shared)
    lettered = _ns4_copy(twin)
    lettered["policy"]["letters"] = True
    assert wn._sibling_workload(lettered, "cbb", shared) is None
    # Two different verified points for one line: neither is shared.
    other = _ns4_copy(row)
    other["workload"][0]["mean"] += 1
    assert wn._shared_workload([row, other], "cbb") == {wn._line_key(row): shared[wn._line_key(row)]}
    monkeypatch.setattr(_ns4_contract, "checked", lambda r, s: (1.0, 9, "a" * 64) if r is row else (2.0, 9, "b" * 64))
    assert wn._shared_workload([row, other], "cbb") == {}
    monkeypatch.setenv("SCOUT_CBB_SHARED_WORKLOAD", "0")
    assert wn._shared_workload([row], "cbb") == {}


def test_pending_inventory_retains_only_still_open_tabs(ns, monkeypatch):
    from concurrent.futures import Future
    publish(ns, monkeypatch, "wnba", [offer()])
    monkeypatch.setenv(SW["wnba"], "1")
    assert recs(ns, "wnba")
    current = wn._SNAP["wnba"]
    t = wn.time.time()
    assert t < current["open_until"]
    pending = Future()
    monkeypatch.setattr(wn, "_INVENTORY", {"wnba": pending})
    monkeypatch.setattr(wn, "_SNAP", {})
    def check(**kw):
        wn._SNAP["wnba"] = {**current, "at": t - wn.SNAP_TTL - 1, **kw}
        return wn.inventory(None, ["wnba"], budget=0)
    assert check() == ({"wnba"}, False)                    # listed at once, read again behind (SCOUT_ME_NOWAIT): nothing to ask for again
    assert check(rows=0) == (set(), True)
    assert check(open_until=t) == (set(), True)
    assert check(open_until=t, at=t) == (set(), False)
    assert check(at=t - wn.SHOW_MAX_AGE_S - 1) == (set(), True)
    assert check(built_at=t - wn.SNAPSHOT_MAX_AGE_S - 1) == (set(), True)
    # A completed empty refresh wins, including over an earlier positive result.
    wn._SNAP["wnba"] = {**current, "at": t, "rows": 0, "open_until": 0}
    pending.set_result(wn._SNAP["wnba"])
    assert wn.inventory(None, ["wnba"], 0) == (set(), False)


def test_picker_uses_the_earliest_deadline_of_each_independent_offer():
    start = "2030-02-01T10:00:00Z"
    seen = "2030-02-01T09:50:00Z"
    stop = "2030-02-01T09:51:00Z"
    bare = {"offer": {"start": start, "observed_at": seen}, "quote": {"expires_at": start}}
    assert wn._tab_deadline(bare) == wn._ts(seen) + wn.QUOTE_MAX_AGE_S
    assert wn._tab_deadline(dict(bare, source_lock=stop)) == wn._ts(stop)
    assert wn._tab_deadline(dict(bare, quote={"expires_at": stop})) == wn._ts(stop)
    joined = dict(bare, forecast={}, join={"forecast_confirmed_at": "2030-02-01T06:51:00Z",
                                           "source_checked_at": seen, "expires_at": start})
    assert wn._tab_deadline(joined) == wn._ts(stop)


# Exact sample counts from current, prospective short-history receipts.
_REQUIREMENT_MARKETS = {
    "cfb": ("pass_td", "pass_td", "pass_att"),
    "cbb": ("points", "pts", "min"),
    "wnba": ("rebounds", "reb", "min"),
    "nhl": ("shots_on_goal", "shots_on_goal", "minutes"),
    "mlb": ("hits", "hits", "plate_appearances"),
    "cod": ("kills", "kills", "rounds"),
    "valorant": ("kills", "kills", "rounds"),
}


def _requirement_sample(sport, count, *, exposure=15):
    S.clock()
    stat, target, field = _REQUIREMENT_MARKETS[sport]
    scope = "map1" if sport in ("cod", "valorant") else "full_game"
    o = S.offer(sport=sport, stat=stat, scope=scope)
    proof = S.proof(o)
    now = S.NOW
    games = [{"sport": sport, "player_id": proof["player_id"], "event_id": f"{sport}:past:{i}",
              "scope": scope, "start": S.iso(now - timedelta(days=i + 2)),
              "known_at": S.iso(now - timedelta(days=i + 1)), "stats": {target: 1, field: exposure},
              "context": {"mode": fc.SND, "title_id": "A"}} for i in range(count)]
    r = fc.forecast(o, proof, games, [], forecast_at=now, title_id="A")
    r.update(shadow={"clock": "wall"}, captured_at=S.iso(now))
    return o, r


def _requirement_snapshot(tmp_path, o, *receipts, conflict=False):
    """Exercise the real receipt queries on small, in-memory SQLite S."""
    from contextlib import ExitStack, closing

    S.offers_file(tmp_path, o["sport"], [o], source=False)
    path = tmp_path / fc.DB_NAME
    path.touch()
    with ExitStack() as stack, pytest.MonkeyPatch.context() as mp:
        db = stack.enter_context(closing(fc._connect(":memory:")))
        stores = {path: db}
        for i, r in enumerate(receipts):
            db.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (str(i), r["version"], r["sport"], r["platform"], r["offer_id"], r["event_id"],
                        r["player_id"], r["market"], r["period"], r["line"], r["forecast_at"], r["start_at"],
                        r.get("inputs_hash"), r["status"], json.dumps(r)))
        if conflict:
            ledger = tmp_path / member.LEDGER_DB
            ledger.touch()
            con = stores[ledger] = stack.enter_context(closing(S.shadow._ledger(":memory:")))
            key = f"cfb|{o['platform']}|{o['offer_id']}|{o['line']}"
            con.execute("INSERT INTO capture_outcomes VALUES(?,?,?,?)",
                        (key, receipts[-1]["quote_hash"], "ok", S.iso(S.NOW)))
        mp.setattr(member, "source_success", lambda *_: S.NOW.timestamp())
        mp.setattr(member, "_ro", stores.__getitem__)
        return member.build(tmp_path, o["sport"], now=S.NOW, env={})


@pytest.mark.parametrize("sport", _REQUIREMENT_MARKETS)
def test_history_requirement_prospective_receipt_only_on_board_and_card(tmp_path, sport):
    n = 1 if sport in ("cbb", "valorant", "cod") else 3
    o, r = _requirement_sample(sport, n)
    assert r["status"] == "insufficient_history", r
    doc = _requirement_snapshot(tmp_path, o, r)
    row, = doc["rows"]
    assert row["quote"]["missing_reason"] == "forecast_not_ok"
    assert row["quote"]["history_requirement"]["usable_games"] == n
    unit = "map" if sport in ("cod", "valorant") else "game"
    where = "in one mode" if sport == "cod" else "for this stat"
    message = f"{n} usable {unit}{'s' if n != 1 else ''} {where}. The model needs {fc.MIN_GAMES}."
    rec = wn._record(row, sport)
    snap = {"index": {(o["platform"], row["row_id"]): {"row": row, "rec": rec}}}
    status, card = wn.line_doc(None, sport, o["platform"], row["row_id"], snap)
    assert status == 200 and card["forecast"] is None
    for view in (rec, card["record"]):
        scout = view["scout"]
        assert scout["hold"] == {"short": "No forecast", "reason": message}
        assert scout["validation"]["detail"] == message
        assert view["research_only"] and not view["slip_ok"]
        assert all(scout.get(k) is None for k in ("p_side", "side", "projection", "grade", "model_grade", "units"))


@pytest.mark.parametrize("case", ["event", "player", "proof", "identity", "period", "side", "clock",
                                  "stale", "future", "prior_model", "false_n", "minimum", "at_minimum",
                                  "negative", "inactive", "probability", "no_exposure"])
def test_history_requirement_cannot_explain_a_different_or_invalid_refusal(tmp_path, case):
    o, r = _requirement_sample("cfb", 3, exposure=None if case == "no_exposure" else 20)
    if case == "event":
        r["quote"]["event_id"] += "2"
    elif case == "player":
        r["quote"]["player_id"] += "2"
    elif case == "proof":
        r["identity"]["proof"]["provider_event_id"] += "2"
    elif case == "identity":
        r["identity"]["resolved"] = False
    elif case == "period":
        r["period"] = "q1"
    elif case == "side":
        r["quote"]["sides"] = {"over": {}}
    elif case == "clock":
        r["shadow"]["clock"] = "replay"
    elif case == "stale":
        r["forecast_at"] = S.iso(S.NOW - timedelta(seconds=member.FORECAST_MAX_AGE_S+1))
        r["identity"]["checked_at"] = r["forecast_at"]
        for k in ("event_observed_at", "player_observed_at"):
            r["identity"]["proof"][k] = r["forecast_at"]
    elif case == "future":
        r["forecast_at"] = S.iso(S.NOW + timedelta(seconds=1))
    elif case == "prior_model":
        r["artifact_sha256"] = "old"
    elif case == "false_n":
        r["usable_games"] = True
    elif case == "minimum":
        r["min_games"] += 1
    elif case == "at_minimum":
        r["usable_games"] = r["min_games"]
    elif case == "negative":
        r["usable_games"] = -1
    elif case == "inactive":
        o["start"] = S.iso(S.NOW)
    elif case == "probability":
        r["outcome_probs"] = {"over": .9}
    elif case == "no_exposure":
        assert r["status"] == "missing_exposure"
    doc = _requirement_snapshot(tmp_path, o, r)
    assert len(doc["rows"]) == (case != "inactive")
    assert all("history_requirement" not in row["quote"] for row in doc["rows"])


def test_history_requirement_newer_conflicting_refusal_wins(tmp_path):
    o, r = _requirement_sample("cfb", 3)
    newer = dict(r, status="missing_exposure")
    row, = _requirement_snapshot(tmp_path, o, r, newer)["rows"]
    assert row["quote"]["missing_reason"] == "forecast_not_ok"
    assert "history_requirement" not in row["quote"]


def test_history_requirement_quote_renewal_cannot_rejuvenate_detail_or_displace_a_line(tmp_path):
    o, r = _requirement_sample("cfb", 3)
    doc = _requirement_snapshot(tmp_path, o, r)
    original = json.loads(json.dumps(doc["rows"][0]))
    assert "history_requirement" in original["quote"]
    member.fit_rows(doc, 5, len(member._canon(doc).encode()) - 1)
    row, = doc["rows"]
    assert "history_requirement" not in row["quote"]
    original["quote"]["history_requirement"]["until"] = S.iso(S.NOW - timedelta(seconds=1))
    assert "usable" not in wn._record(original, "cfb")["scout"]["hold"]["reason"]


def test_history_requirement_conflicting_reconfirmation_is_not_evidence_of_this_count(tmp_path):
    o, r = _requirement_sample("cfb", 1)
    row, = _requirement_snapshot(tmp_path, o, r, conflict=True)["rows"]
    assert row["quote"]["missing_reason"] == "forecast_not_ok"
    assert "history_requirement" not in row["quote"]


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")


@pytest.mark.parametrize("sport,market", [
    ("cbb", "points"), ("nhl", "shots_on_goal"), ("nhl", "assists")
])
def test_open_research_grade_preserves_playing_time_and_rollback(tmp_path, sport, market, monkeypatch):
    """Run both UI states on the same worker receipts. No additional provider reads."""
    from sports.tests.test_basketball_projection_1215 import college_world
    from sports.tests.test_member_rate_1217 import hockey, result
    from sports.tests import test_new_sports_member_1211 as board
    from history_point import rate_projection

    if sport == "nhl":
        hockey(tmp_path, market)
    else:
        college_world(tmp_path)
    monkeypatch.setenv("GRADE_ALL_OPEN", "1")
    monkeypatch.setenv("SCOUT_NEWSPORTS_OPEN", "1")
    env = dict(board.on(sport), GRADE_ALL_OPEN="1", SCOUT_NEWSPORTS_OPEN="1")
    off = dict(env, GRADE_ALL_OPEN="0")
    doc = member.build(tmp_path, sport, env=env)
    closed = member.build(tmp_path, sport, env=off)
    wire = json.dumps(doc, sort_keys=True, allow_nan=False)
    reopened = json.loads(wire)
    row = result(reopened, market)
    assert row["policy"].get("ga") == "ga-1"
    rec = wn._record(row, sport)
    baseline = wn._record(result(closed, market), sport)
    sc, prior = rec["scout"], baseline["scout"]
    assert (sc.get("rotation") or sc.get("workload_games")) and sc.get("ga") == "ga-1"
    assert sc["units"] == 0 and rec["slip_ok"] is False and sc.get("model_grade") is None
    for key in ("projection", "projection_model", "projection_at", "rotation", "workload_games",
                "side", "p_side", "p_push", "p_over", "p_under", "rotation_split"):
        assert sc.get(key) == prior.get(key), key
    assert sc["projection"] != row["forecast"]["projection"]
    if sc.get("rotation_split"):
        assert sc["hold"]["short"] == "Models differ" and sc.get("grade") is None
    else:
        assert sc["grade"] == row["policy"]["letter"] and not sc.get("hold")
    if sport == "cbb":
        # An aligned scoring market must keep its extra context and letter.
        aligned = wn._record(result(reopened, "pra"), sport)["scout"]
        assert aligned.get("rotation") and aligned.get("grade") and aligned.get("units") == 0
    else:
        assert rate_projection.checked(row, sport)
        assert not rate_projection.supported(dict(row, policy=dict(row["policy"], stake_units=0.5)))
        assert not rate_projection.supported(dict(row, policy=dict(row["policy"], slip_ok=True)))
    monkeypatch.setattr(wn, "_SNAP", {})
    monkeypatch.setattr(wn.remote, "call", lambda *args, **kwargs: (json.loads(wire), {}))
    status, body = wn._build(None, sport)
    assert status == 200
    served = next(x for x in json.loads(body)["records"] if x["offer"]["offer_id"] == row["row_id"])
    status, card = wn.line_doc(None, sport, row["offer"]["platform"], row["row_id"])
    assert status == 200 and card["record"]["scout"] == served["scout"] == sc
    assert card["forecast"]["projection"] == sc["projection"]
    assert card["forecast"]["model_version"] == row["forecast"]["version"]
    rollback = result(member.regate(reopened, off), market)
    restored = wn._record(rollback, sport)["scout"]
    assert restored.get("grade") is None and not restored.get("ga")
    assert restored["projection"] == prior["projection"] and not restored.get("units")
    assert json.dumps(reopened, sort_keys=True, allow_nan=False) == wire
    if sport == "nhl":
        row["workload"][0]["mean"] += 0.1
        assert not rate_projection.checked(row, sport)
        reverted = result(member.regate(reopened, off), market)
        assert "workload" not in reverted
        assert wn._record(reverted, sport)["scout"]["projection"] == row["forecast"]["projection"]


# Joined one-sided quotes can independently carry the same workload total.
def _sided_scenario(path, sport, stat, *, games=10, opts=("over", "under")):
    from sports.new_sports import store
    from sports.tests import test_workload_1214 as past

    S.clock()
    now = S.NOW
    src = "nhl" if sport == "nhl" else "espn"
    prefix = f"{sport}:{src}:"
    at = now - timedelta(seconds=10)
    histories = past.data(sport)[1][:games]
    for n, g in enumerate(histories):
        start = now - timedelta(days=2 + n)
        stamp = S.iso(start + timedelta(hours=4))
        g.update(player_id=prefix+"777", event_id=prefix+str(900+n), start=S.iso(start), team="18", opponent="20",
                 source=src, known_at=stamp, observed_at=stamp)
        g["stats"].update(assists=n % 2, goals=int(n % 4 == 0), fg3m=n % 3)
        g["stats"]["points"] = g["stats"]["goals"] + g["stats"]["assists"]
    store.append(path / sport / "history.db", histories)
    specs = [("prizepicks", ("over", "under"))] + [("underdog", (side,)) for side in opts]
    offers = {}
    receipts = {}
    for i, (app, sides) in enumerate(specs):
        o = S.offer(sport, str(i), line=2.5 if i < 2 else 3.5, stat=stat, platform=app, sides=sides)
        if app == "underdog":
            o["sides"][sides[0]]["multiplier"] = 1.12
        ident = S.proof(o)
        ident.update(player_id=prefix+"777", event_id=prefix+"12345", team_id="18", opponent_id="20", source=src)
        r = S.receipt(o, .47, ident=ident, projection=2.25, prior=[{"shrunk_rate": .11}],
                       inputs_known_through=S.iso(now - timedelta(seconds=25)),
                       forecast_at=S.iso(at), captured_at=S.iso(now - timedelta(seconds=5)))
        r["quote"], r["quote_hash"], r["quote_known_at"] = fc.quote_of(o, at)
        receipts[o["offer_id"]] = r
        S.put(path, r)
        offers.setdefault(app, []).append(o)
    for app, listing in offers.items():
        S.offers_file(path, sport, listing, platform=app)
    return receipts


@pytest.mark.parametrize("sport,stat", [(s, m) for s, markets in _ns4_contract.LIMITS.items() for m in markets])
def test_under_over_and_two_way_quotes_agree_but_keep_their_own_sides(tmp_path, sport, stat):
    _sided_scenario(tmp_path, sport, stat)
    cfg = S.on(sport)
    base = member.build(tmp_path, sport, env=dict(cfg, SCOUT_MEMBER_WORKLOAD="0"), now=S.NOW)
    doc = member.build(tmp_path, sport, env=cfg, now=S.NOW)
    assert len(doc["rows"]) == len(base["rows"]) == 3
    assert doc["counts"]["workload"]["reads"] == 1
    assert doc["counts"]["workload"]["display"] == 3
    displayed = set()
    for row, prior in zip(doc["rows"], base["rows"]):
        assert {k: v for k, v in row.items() if k != "workload"} == prior
        point, n, _ = _ns4_contract.checked(row, sport)
        displayed.add(point)
        assert n == 10
        rec = wn._record(json.loads(json.dumps(row)), sport)
        s, o = rec["scout"], rec["offer"]
        assert s["projection"] == point and s["workload_games"] == 10
        assert (s["p_over"], s["p_under"]) == pytest.approx((.47, .53))
        assert rec["research_only"] and not rec["slip_ok"] and not s.get("units")
        assert o["over"]["offered"] == ("over" in row["offer"]["sides"])
        assert o["under"]["offered"] == ("under" in row["offer"]["sides"])
        if o["under"]["offered"]:
            assert s["side"] == "under"
        else:
            assert s["side"] is None
    assert len(displayed) == 1


def test_seal_and_receipt_bind_exact_single_side_and_multiplier(tmp_path):
    from sports.new_sports import member_rate

    receipts = _sided_scenario(tmp_path, "nhl", "points")
    doc = member.build(tmp_path, "nhl", env=S.on("nhl"))
    under = next(r for r in doc["rows"] if r["offer"]["offer_id"] == "2")
    assert _ns4_contract.checked(under, "nhl")
    for sides in ({"over": {"multiplier": 1.12}}, {"under": {"multiplier": 1.13}},
                  {"under": {"multiplier": 0}}, {"under": {}}, {"unknown": {}}, {}):
        bad = _ns4_copy(under)
        bad["offer"]["sides"] = sides
        assert _ns4_contract.checked(bad, "nhl") is None
        pending = {}
        member_rate.prepare(pending, bad, receipts["2"], S.NOW, S.on("nhl"))
        assert not pending
    for field, value in (("scope", "first_period"), ("platform", "prizepicks"), ("variant", "demon")):
        bad = _ns4_copy(under)
        bad["offer"][field] = value
        assert not _ns4_contract.supported(bad)
    bad = _ns4_copy(under)
    bad["policy"].update(slip_ok=True, stake_units=1)
    assert not _ns4_contract.supported(bad)


def test_one_sided_total_keeps_the_original_minimum_sample(tmp_path):
    _sided_scenario(tmp_path, "nhl", "points", games=4)
    doc = member.build(tmp_path, "nhl", env=S.on("nhl"))
    assert len(doc["rows"]) == 3 and all("forecast" in r and "workload" not in r for r in doc["rows"])


def test_single_sided_total_cannot_supply_a_sibling_or_hide_a_changed_clock(tmp_path):
    _sided_scenario(tmp_path, "cbb", "rebounds")
    doc = member.build(tmp_path, "cbb", env=S.on("cbb"), now=S.NOW)
    by_id = {r["offer"]["offer_id"]: r for r in doc["rows"]}
    base, other = by_id["0"], by_id["1"]
    assert _ns4_contract.checked(other, "cbb")
    assert wn._shared_workload([other], "cbb") == {}
    shared = wn._shared_workload([base], "cbb")
    other.pop("workload")
    assert wn._sibling_workload(other, "cbb", shared)
    for patch in ({"start": S.iso(S.START + timedelta(hours=1))}, {"sides": {"under": {"multiplier": 0}}},
                  {"sides": {"unknown": {}}}, {"scope": "first_half"}):
        modified = dict(other, offer=dict(other["offer"], **patch))
        assert wn._sibling_workload(modified, "cbb", shared) is None


@pytest.mark.parametrize("letter", ["1", "0"])
@pytest.mark.parametrize("sport,stat", [("cbb", "assists"), ("nhl", "goals")])
def test_workload_keeps_offered_direction_in_member_grading(tmp_path, monkeypatch, sport, stat, letter):
    import grade_every
    import units_all

    for flag in ("SCOUT_GRADE_EVERY", "SCOUT_ONE_CHANCE", "SCOUT_PRICE_GUARD"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("SCOUT_ONE_SIDED_LETTER", letter)
    _sided_scenario(tmp_path, sport, stat)
    doc = member.build(tmp_path, sport, env=S.on(sport), now=S.NOW)
    records = [wn._record(r, sport) for r in doc["rows"]]
    body = json.dumps({"sport": sport, "records": records}, separators=(",", ":")).encode()
    result = grade_every.build(sport, body, now=S.NOW.timestamp())[0]
    graded = json.loads(result)["records"]
    assert len(graded) == 3
    by_side = {}
    for r in graded:
        o, sc = r["offer"], r["scout"]
        if o["platform"] == "underdog":
            side, = [s for s in ("over", "under") if o[s]["offered"]]
            if side == "over":
                # This offer has no quote on the model's Under. Never replace
                # that restriction with a recommendation from its sibling.
                fact = sc["offer_fact"]
                assert fact["kind"] == "model_side_not_offered"
                assert fact["model_side"] == "under" and fact["actionable"] is False
                # os-l1: the one side sold is read at its own chance, D at 0U; still no pick
                want = ("over", pytest.approx(.47), "D") if letter == "1" else (None, None, None)
                assert (sc["side"], sc["p_side"], sc["grade"]) == want
                assert (sc["p_over"], sc["p_under"]) == pytest.approx((.47, .53))
                assert sc["units"] == sc["units_model"] == 0
            else:
                assert sc["side"] == side
            assert not units_all.approved(sc)
            by_side[side] = sc
        else:
            by_side["both"] = sc
    assert set(by_side) == {"over", "under", "both"}
    assert by_side["under"]["p_over"] == by_side["both"]["p_over"]
    assert by_side["over"]["projection"] == pytest.approx(by_side["both"]["projection"], abs=.01)
