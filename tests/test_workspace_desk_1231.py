"""Local handlers, fixed clocks, isolated requests. No service, account or payment calls."""
import io
import json
import math
import threading
from datetime import datetime
from types import SimpleNamespace

import pytest

from dfs_sources import draftkings, fanduel
from gradecore import book_rules, fair, market_tools, payouts
import server
import ui_v3
import workspace_api as api
import workspace_desk as desk
import workspace_markets as markets
import workspace_sports


NOW = "2032-01-12T17:59:59Z"
START = "2032-01-12T18:00:00Z"
EPOCH = datetime.fromisoformat(NOW.replace("Z", "+00:00")).timestamp()
DK = ("Position,Name + ID,Name,ID,Roster Position,Salary,Game Info,TeamAbbrev,AvgPointsPerGame\n"
      "WR,First One (17),First One,17,WR/FLEX,5100,PIT@BUF 01/12/2032 01:00PM ET,BUF,15\n"
      "RB,Second Two (18),Second Two,18,RB/FLEX,6200,NE@NYJ 01/12/2032 04:00PM ET,NYJ,17\n")
FD = ("Id,Position,Nickname,FPPG,Played,Salary,Game,Team,Opponent,Injury Indicator,Roster Position\n"
      "11-101,WR,First One,12,6,6500,PIT@BUF,BUF,PIT,Q,WR/FLEX\n"
      "11-102,RB,Second Two,6,4,6000,NE@NYJ,NYJ,NE,OUT,RB/FLEX\n")
DK_DOC = {"csv": DK, "site": "draftkings"}
FD_DOC = {"csv": FD, "site": "fanduel", "start": START}
MEMBER = api.member_key("whop:member-1")
UPGRADE = server.UPGRADE_API
PREVIEW = server.WORKSPACE_API


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_TOOLS_NEW", "1")
    monkeypatch.setenv("SCOUT_UPGRADE", "1")
    monkeypatch.setenv("SCOUT_WORKSPACE_PREVIEW", "1")
    monkeypatch.delenv("SPORTS_UI_ALLOW", raising=False)
    monkeypatch.setattr(server.whop_auth, "enabled", lambda: True)
    monkeypatch.setattr(server.whop_auth, "public_url", lambda: "https://grader.test")
    monkeypatch.setattr(server, "REQUESTS_SEEN", [0])
    monkeypatch.setattr(api, "_ST", dict(api._ST))
    monkeypatch.setattr(api, "_new_on", lambda: ("cbb", "cfb", "nhl"))
    monkeypatch.setattr(workspace_sports, "on", lambda h, q, owner: h.leagues)
    monkeypatch.setattr(desk, "_READS", {})
    monkeypatch.setattr(desk, "_UPLOADS", {})
    monkeypatch.setattr(desk, "_IMPORTS", threading.BoundedSemaphore(1))
    monkeypatch.setattr(desk, "time", SimpleNamespace(time=lambda: EPOCH))
    for module in (draftkings, fanduel):
        monkeypatch.setattr(module, "_now", lambda: NOW)


def request(payload=None, *, member="member-1", paid=True, leagues=True, prefix=UPGRADE, sport="nfl",
            route="desk", expected=None, headers=None):
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode() if payload is not None else b""
    h = server.Handler.__new__(server.Handler)
    h.command = "GET" if payload is None else "POST"
    h.path = prefix + route + "?sport=" + sport
    h.headers = {"Content-Type": "application/json; charset=UTF-8", "Content-Length": str(len(body)),
                 "Host": "grader.test", "Origin": "https://grader.test", **(headers or {})}
    if expected is not None:
        h.headers["X-Upgrade-Member"] = expected
    h.rfile = io.BytesIO(body)
    h.close_connection = False
    h.leagues = leagues
    h.authed = lambda token: False
    h.cookie = lambda name: None
    h.load_test = h._sports_owner = lambda: False
    session = dict(user=member, ok=paid) if member else None
    if member and member.startswith("demo_"):
        session.update(reviewer=True, billing_provider="demo")
    h.member = lambda: session
    h.send_shared = lambda *a, **kw: pytest.fail("member replies must never enter the shared response cache")
    h.send = lambda code, doc, *a, headers=None: (code, doc, headers or {})
    return h


@pytest.mark.parametrize("prefix", [UPGRADE, PREVIEW])
@pytest.mark.parametrize("source", [DK_DOC, FD_DOC], ids=["dk", "fd"])
def test_salary_route_is_private_and_retains_only_normalized_fields(prefix, source):
    h = request(source, prefix=prefix, expected=MEMBER)
    status, data, headers = h._do_post()
    assert status == 200 and headers["Cache-Control"] == "private, no-store"
    assert set(data) == {"players", "slate", "now"} and data["now"] == int(EPOCH*1000)
    assert data["slate"]["site"] == source["site"] and data["slate"]["start"] == START
    assert data["slate"]["sport"] == "nfl" and len(data["players"]) == 2
    assert all(not set(p) & {"units","stake","projection","csv","member"} for p in data["players"])
    assert h.rfile.tell() == len(h.rfile.getvalue()) and MEMBER not in json.dumps(data)
    if source is FD_DOC:
        assert all(g["start"] is None for g in data["slate"]["games"])
        assert data["players"][1]["out"] is True


@pytest.mark.parametrize("prefix", [UPGRADE, PREVIEW])
def test_unauthorized_request_is_closed_before_body_or_form_processing(prefix):
    for member, paid in [(None, False), ("inactive", False)]:
        h = request(DK_DOC, prefix=prefix, member=member, paid=paid, expected=MEMBER)
        assert h._do_post()[0] == 403
        assert h.close_connection and h.rfile.tell() == 0
    assert not desk._UPLOADS


def test_authentication_is_rechecked_at_dispatch_and_account_switch_refuses_both_reads_and_writes():
    h = request(DK_DOC, member=None)
    assert api.handle(h, server, "POST", UPGRADE+"desk", {"sport":"nfl"}, len(h.rfile.getvalue()), UPGRADE)[0] == 401
    assert h.close_connection and h.rfile.tell() == 0
    q = request(expected=MEMBER, member="member-2")
    assert q._do_get()[:2] == (409, {"error":"account_changed"})
    p = request(DK_DOC, expected=MEMBER, member="member-2")
    assert p._do_post()[:2] == (409, {"error":"account_changed"})
    assert p.close_connection and p.rfile.tell() == 0
    assert request(expected=MEMBER)._do_get()[0] == 200
    assert not desk._UPLOADS


def test_review_account_cannot_import_an_export():
    demo_id = "demo_"+"1"*32
    h = request(DK_DOC, member=demo_id)
    response = h._do_post()
    assert response[0] == 403 and response[1]["error"] == "read_only"
    assert h.close_connection and h.rfile.tell() == 0


@pytest.mark.parametrize("flag", ["SCOUT_UI_V3","SCOUT_TOOLS_NEW"])
def test_disabled_desk_feature_get_and_post_do_not_process_upload(monkeypatch, flag):
    monkeypatch.setenv(flag, "0")
    assert request()._do_get()[0] == 404
    h = request(DK_DOC)
    assert h._do_post()[0] == 403 and h.rfile.tell() == 0 and h.close_connection


def test_sport_and_upload_authorization_are_separate():
    assert request(leagues=False)._do_get()[0] == 404
    assert request(leagues=False, sport="cs2")._do_get()[0] == 200
    assert request(sport="mlb")._do_get()[0] == 404
    for sport, access in [("nfl",False), ("cs2",True), ("not-a-sport",True)]:
        h = request(DK_DOC, sport=sport, leagues=access)
        assert h._do_post()[0] == 404 and h.rfile.tell() == 0 and h.close_connection


@pytest.mark.parametrize("headers,status", [
    ({"Content-Length":"0"},413), ({"Content-Length":"-2"},400),
    ({"Content-Length":str(desk.MAX_BYTES+1)},413), ({"Content-Type":"text/plain"},415),
    ({"Origin":"https://another.test"},403), ({"Origin":"https://[invalid"},403),
    ({"Origin":"", "Referer":""},403), ({"Sec-Fetch-Site":"cross-site"},403),
])
def test_preflight_errors_do_not_read_upload(headers,status):
    h = request(DK_DOC,headers=headers)
    assert h._do_post()[0] == status and h.rfile.tell() == 0 and h.close_connection


def test_large_upload_exception_is_scoped_to_exact_path_and_complete_body():
    too_big = str(server.POST_MAX+1)
    for route in ("desk/", "market-tools", "unknown"):
        h = request(DK_DOC, route=route, headers={"Content-Length":too_big})
        assert h._do_post()[0] == 413 and not h.rfile.tell()
    h = request(DK_DOC, headers={"Content-Length":too_big})
    assert h._do_post()[0] == 400 and h.close_connection
    h = request(dict(DK_DOC,csv=DK+("\n"*server.POST_MAX)))
    assert h._do_post()[0] == 200


@pytest.mark.parametrize("malformed", [
    b"\xff", b"[", b"null", b"[]", b'{"site":"bad","site":"draftkings","csv":"sample"}',
    b'{"site":"draftkings","csv":3,"csv":"sample"}',
    {"site":"other","csv":"sample"}, {"site":"draftkings","csv":[]},
    {"site":"fanduel","csv":FD,"start":{"x":"test"}}, dict(DK_DOC,member="another"),
    {"site":"draftkings","csv":"sample","remote":True},
])
def test_invalid_json_or_protocol_is_rejected_without_reflection(malformed):
    status, data, headers = request(malformed)._do_post()
    assert status == 400 and headers["Cache-Control"] == "private, no-store"
    assert "sample" not in json.dumps(data) and DK not in json.dumps(data)


@pytest.mark.parametrize("bad", [
    dict(DK_DOC, csv="secret.invalid"), dict(DK_DOC, csv=DK.replace("2032","2029")),
    dict(DK_DOC, start=NOW), dict(DK_DOC, csv=DK.replace("First One", "=2*4")),
    dict(FD_DOC, start=None), dict(FD_DOC, start=NOW), dict(FD_DOC, start="2032-01-12T18:00:00"),
])
def test_invalid_or_past_salary_sheet_is_not_echoed(bad):
    status, data, _ = request(bad)._do_post()
    assert status == 422 and set(data) == {"error"} and "secret.invalid" not in data["error"]


def test_lock_crossed_during_parse_blocks_publication(monkeypatch):
    monkeypatch.setattr(desk, "time", SimpleNamespace(time=lambda:EPOCH+1))
    assert request(DK_DOC)._do_post()[0] == 422
    assert request(FD_DOC)._do_post()[0] == 422


@pytest.mark.parametrize("sport,position", [("nhl","C"),("cfb","RB"),("cbb","F")])
def test_unsupported_solver_formats_still_allow_reading_fanduel_salary_sheets(sport,position):
    rows = ("Id,Position,Nickname,Salary,Game,Team,Opponent\n"
            f"22-5,{position},One,5700,PIT@BUF,PIT,BUF\n"
            f"22-6,{position},Two,7100,DAL@NE,NE,DAL\n")
    code, answer, _ = request(dict(FD_DOC, csv=rows), sport=sport)._do_post()
    assert code == 200
    assert (answer["slate"]["sport"],answer["slate"]["site"]) == (sport,"fanduel")
    assert "rules" not in answer and "lineup" not in answer and not answer["slate"].get("cap")


def test_busy_importer_closes_unread_and_does_not_block_settings_or_leak_capacity():
    with desk._IMPORTS:
        busy = request(DK_DOC)
        status, _, headers = busy._do_post()
        assert status == 429 and headers["Retry-After"] == "2" and busy.close_connection
        assert busy.rfile.tell() == 0 and request()._do_get()[0] == 200
    failed = request(DK_DOC)
    failed.rfile = SimpleNamespace(read=lambda n: (_ for _ in ()).throw(ConnectionResetError()))
    with pytest.raises(ConnectionResetError):
        failed._do_post()
    assert request(b"[")._do_post()[0] == 400
    assert request(DK_DOC)._do_post()[0] == 200


def test_rate_limit_is_separate_for_upload_and_rules_and_per_account(monkeypatch):
    monkeypatch.setattr(desk, "READS_PER_MINUTE", 1)
    monkeypatch.setattr(desk, "UPLOADS_PER_MINUTE", 1)
    assert request()._do_get()[0] == 200
    assert request()._do_get()[0] == 429
    assert request(DK_DOC)._do_post()[0] == 200
    denied = request(DK_DOC,prefix=PREVIEW)
    status, _, headers = denied._do_post()
    assert status == 429 and headers["Retry-After"] == "60" and denied.close_connection and not denied.rfile.tell()
    assert request(DK_DOC,member="member-2")._do_post()[0] == 200
    assert request(member="member-2")._do_get()[0] == 200
    assert set(desk._UPLOADS) == {MEMBER, api.member_key("whop:member-2")}


def test_settlement_freshness_and_entry_calculation_match_the_server():
    for sport in (*api.READ_SPORTS, *api.NEW_SPORTS):
        data = desk.settings(sport)
        assert data["sport"] == sport and data["now"] == int(EPOCH*1000)
        assert data["arbMs"] == market_tools.ARB_MAX_AGE_S * 1000
        assert data["maxAgeMs"] == market_tools.EV_STALE_S * 1000
        assert data["fairMs"] == markets.CONSENSUS_MAX_AGE_S * 1000
        assert data["maxVig"] == fair.MAX_WIDTH
        for book, row in data["books"].items():
            known = book_rules.confirmed(book,sport) and book_rules.family_of(book) != book_rules.UNLISTED
            assert row["known"] is known
            assert row["arb"] == (known and markets.arb_eligible(book,sport))
            assert row["family"] == book_rules.family_of(book)
            assert row["compareOnly"] == (book in markets.NOT_FOR_US or book in markets.PREDICTION)
            match, adjustment, _ = book_rules.for_pickem(book,sport)
            assert row["pickem"] == (known and match and not adjustment)
            if not known:
                assert not row["refund"] and row["rule"] == ""
        for plan in data["plans"]:
            book, kind, n = plan["book"], plan["type"], plan["n"]
            assert payouts.in_app(book,kind,n)
            expected = {n-int(k):v for k,v in plan["tiers"].items()}
            assert expected == payouts.tiers(book,kind,n)
            assert math.isclose(payouts.tier_return(expected,n,plan["be"]),1,abs_tol=1e-8)


def test_fixed_lazy_assets_and_worker_have_no_member_data():
    js = ui_v3.route("/v3/market-desk.js")
    css = ui_v3.route("/v3/market-desk.css")
    worker = ui_v3.route("/v3/dfs-solver.js")
    assert js[1].startswith("text/javascript") and css[1].startswith("text/css")
    assert len({js[2],css[2],worker[2]}) == 3
    assert worker[0] in js[0] and b"solveDfsLineup" in worker[0]
    assert b"PGDeskGames" in js[0] and b"PGDfsScore" in js[0] and MEMBER.encode() not in js[0]
    assert all(b"/* ---- web/v3/"+name.encode()+b" */" in js[0] for name in ui_v3.BUNDLES["market-desk.js"])
    assert "desk.js" not in ui_v3.BUNDLES["member.js"]
    for path in ("/v3/desk.js","/v3/desk-games.js","/v3/dfs-solver.css","/v3/market-desk.json","/v3/market-desk.js/"):
        assert ui_v3.route(path) is None
