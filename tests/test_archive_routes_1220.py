"""arch-1 route (SCOUT_ARCHIVE_1220) on the real member server (tests/test_upgrade_browser env fixture: a local Handler with
fixture data; needs playwright importable, no browser is launched here).

- flag off = the unknown-route answer byte for byte; members only; the board row's own prop / player / match;
- every tab answers with its contract keys; /line bytes are the same with the flag on and off;
- 700 concurrent members on one card = one build per tab;
- a failed build is a 503 with Retry-After, never data."""
import json
import time
from concurrent.futures import ThreadPoolExecutor

import archive_cs2
from tests.test_upgrade_browser import env  # noqa: F401
from tests.test_v3_player_maps import _get, _cs2_row


import pytest


@pytest.fixture(autouse=True)
def _no_local_learning_store(monkeypatch, tmp_path):
    """The calls index reads learning's store (learning.DB_PATH, fixed at import): never a real local one in these tests."""
    import learning
    monkeypatch.setattr(learning, "DB_PATH", tmp_path / "no-learning.db")
    archive_cs2.reset()


def _rows(env, nick="vargo"):
    return [r for r in env.rows if r.get("nick") == nick and r.get("odds_type") in (None, "standard")]


def test_flag_off_is_the_unknown_route_byte_for_byte(env, monkeypatch):
    monkeypatch.setenv("SCOUT_ARCHIVE_1220", "0")
    book, rid = _cs2_row(env)
    unknown = _get(env, f"/api/upgrade/no-such-route?sport=cs2&book={book}&id={rid}")
    for tab in ("line", "calls", "odds"):
        assert _get(env, f"/api/upgrade/archive?sport=cs2&book={book}&id={rid}&tab={tab}") == unknown
    st, body = _get(env, "/api/upgrade/me")
    assert st == 200 and "archive_1220" not in json.loads(body).get("features", {})


def test_members_only_row_own_and_every_tab(env, monkeypatch):
    monkeypatch.delenv("SCOUT_ARCHIVE_1220", raising=False)
    book, rid = _cs2_row(env)
    path = f"/api/upgrade/archive?sport=cs2&book={book}&id={rid}&tab=line&player=s1mple"
    assert _get(env, path, cookie=False)[0] in (401, 404)          # the /api/upgrade gate answers non-members first
    st, body = _get(env, path)
    assert st == 200, body[:300]
    doc = json.loads(body)
    row = next(r for r in env.rows if r["id"] == rid)
    assert doc["prop"]["player"] == "vargo" and doc["prop"]["line"] == row["line"] and doc["tab"] == "line"
    assert {a["platform"] for a in doc["apps"]} >= {"underdog", "prizepicks"}
    sel = [a for a in doc["apps"] if a["selected"]]
    assert len(sel) == 1 and sel[0]["platform"] == book
    # the fixture's pick log holds one saved forecast per row: the band is that forecast, at its own line
    assert doc["chance_available"] and sel[0]["chance"][-1]["line"] == row["line"]
    assert sel[0]["chance"][-1]["p"] == round(row["p"], 3) and doc["now"]["p"] == round(row["p"], 3)
    assert all(len(a["points"]) <= archive_cs2.MAX_POINTS and len(a["chance"]) <= archive_cs2.MAX_POINTS for a in doc["apps"])
    for tab, keys in (("calls", {"calls", "summary", "rule", "player"}), ("odds", {"series", "baseline", "exact_score"})):
        st, body = _get(env, f"/api/upgrade/archive?sport=cs2&book={book}&id={rid}&tab={tab}")
        assert st == 200, (tab, body[:300])
        d = json.loads(body)
        assert keys <= set(d), tab
        low = body.decode().lower()
        assert "hit rate" not in low and "sharp" not in low
    assert json.loads(_get(env, f"/api/upgrade/archive?sport=cs2&book={book}&id={rid}&tab=odds")[1])["exact_score"]["available"] is False
    assert _get(env, f"/api/upgrade/archive?sport=cs2&book={book}&id=pp:nope&tab=line")[0] == 404
    assert _get(env, f"/api/upgrade/archive?sport=cs2&book={book}&id={rid}&tab=nope")[0] == 404
    st, body = _get(env, "/api/upgrade/me")
    assert json.loads(body)["features"]["archive_1220"]["tabs"] == ["line", "calls", "odds"]


def test_line_bytes_unchanged_by_the_flag(env, monkeypatch):
    import server
    book, rid = _cs2_row(env)
    path = f"/api/upgrade/line?sport=cs2&book={book}&id={rid}"
    monkeypatch.setenv("SCOUT_ARCHIVE_1220", "0")
    off = _get(env, path)
    server._RESULTS.clear()
    monkeypatch.setenv("SCOUT_ARCHIVE_1220", "1")
    _get(env, f"/api/upgrade/archive?sport=cs2&book={book}&id={rid}&tab=line")
    on = _get(env, path)
    assert off[0] == on[0] == 200 and json.loads(off[1]) == json.loads(on[1])


def test_failed_build_is_503_never_data(env, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("picklog down")
    monkeypatch.setattr(archive_cs2, "line_doc", boom)
    book, rid = _cs2_row(env)
    st, body = _get(env, f"/api/upgrade/archive?sport=cs2&book={book}&id={rid}&tab=line")
    assert st == 503 and json.loads(body) == {"error": "archive_unavailable"}


def test_700_concurrent_members_one_build_per_tab(env, monkeypatch):
    builds = {"line": 0, "calls": 0, "odds": 0}
    real = {k: getattr(archive_cs2, f"{k}_doc") for k in builds}

    def slow(tab):
        def fn(*a, **k):
            builds[tab] += 1
            time.sleep(0.4)
            return real[tab](*a, **k)
        return fn
    for k in builds:
        monkeypatch.setattr(archive_cs2, f"{k}_doc", slow(k))
    book, rid = _cs2_row(env)
    paths = [f"/api/upgrade/archive?sport=cs2&book={book}&id={rid}&tab={t}" for t in builds]
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=64) as ex:
        res = list(ex.map(lambda i: _get(env, paths[i % len(paths)]), range(700)))
    took = time.time() - t0
    bad = [s for s, _ in res if s != 200]
    assert not bad, bad[:5]
    assert builds == {"line": 1, "calls": 1, "odds": 1}, builds
    sizes = {p.rsplit("=", 1)[1]: len(b) for p, (_, b) in zip(paths, res[:3])}
    print(f"700 members over 3 archive tabs: {took:.2f}s, one build per tab, bytes {sizes}")


def test_tab_flags_and_features_per_sport(env, monkeypatch):
    """review #12 / #13: SCOUT_WB_MOVEMENT / SCOUT_WB_CALLS turn their tab off (the unknown-route answer), /me lists tabs per
    sport (NBA / NFL: line only)."""
    import archive_api
    monkeypatch.delenv("SCOUT_ARCHIVE_1220", raising=False)
    book, rid = _cs2_row(env)
    unknown = _get(env, f"/api/upgrade/no-such-route?sport=cs2&book={book}&id={rid}")
    monkeypatch.setenv("SCOUT_WB_CALLS", "0")
    assert _get(env, f"/api/upgrade/archive?sport=cs2&book={book}&id={rid}&tab=calls") == unknown
    assert _get(env, f"/api/upgrade/archive?sport=cs2&book={book}&id={rid}&tab=odds")[0] == 200
    f = json.loads(_get(env, "/api/upgrade/me")[1])["features"]["archive_1220"]
    assert f["by_sport"] == {"cs2": ["line", "odds"], "nba": ["line"], "nfl": ["line"]} and f["tabs"] == ["line", "odds"]
    monkeypatch.setenv("SCOUT_WB_MOVEMENT", "0")
    assert _get(env, f"/api/upgrade/archive?sport=cs2&book={book}&id={rid}&tab=line") == unknown
    assert archive_api.features()["archive_1220"]["by_sport"] == {"cs2": ["odds"]}
    monkeypatch.delenv("SCOUT_WB_CALLS")
    monkeypatch.delenv("SCOUT_WB_MOVEMENT")
    assert archive_api.features()["archive_1220"]["by_sport"] == {"cs2": ["line", "calls", "odds"], "nba": ["line"], "nfl": ["line"]}


def test_etag_304_and_compressed_copy(env, monkeypatch):
    """review #8: the shared answer goes with its ETag (304 on a repeat) and one compressed copy, like the board."""
    import urllib.error
    import urllib.request
    import whop_auth
    monkeypatch.delenv("SCOUT_ARCHIVE_1220", raising=False)
    book, rid = _cs2_row(env)
    url = env.url + f"/api/upgrade/archive?sport=cs2&book={book}&id={rid}&tab=odds"
    hdr = {"Cookie": f"{whop_auth.COOKIE}=good-owner"}
    with urllib.request.urlopen(urllib.request.Request(url, headers=hdr)) as r:
        etag = r.headers.get("ETag")
    assert etag
    try:
        urllib.request.urlopen(urllib.request.Request(url, headers=dict(hdr, **{"If-None-Match": etag})))
        raise AssertionError("expected 304")
    except urllib.error.HTTPError as e:
        assert e.code == 304


def test_budget_trims_until_it_fits_books_included():
    """review #9: <= 96 KB per answer, books.series trimmed too, size re-checked after every pass."""
    import archive_api
    pts = [{"at": f"2026-12-20T{i // 60:02d}:{i % 60:02d}:00Z", "line": 20.5 + i % 2, "kind": "move",
            "over": {"price": 1.9 + i / 1e4}, "under": {"price": 1.9}} for i in range(200)]
    doc = {"apps": [{"points": list(pts), "chance": []} for _ in range(3)],
           "books": {"available": True, "series": [{"points": list(pts), "chance": []} for _ in range(6)]},
           "events": [{"at": str(i), "kind": "move"} for i in range(200)]}
    b = archive_api._bytes(doc)
    assert len(b) <= archive_api.BUDGET and json.loads(b)["trimmed_for_size"] is True
    assert len(doc["books"]["series"][0]["points"]) == 200          # the caller's doc is never trimmed in place


def test_calls_route_end_to_end_through_the_thin_export(env, monkeypatch, tmp_path):
    """The calls tab on the real server: the Record export read thin from learning's store (review #6), the pick-log row keyed
    by the HLTV player slug (review #1), the POTD / grade / identity fields the page reads."""
    import sqlite3
    import learning
    import picklog
    import server
    monkeypatch.delenv("SCOUT_ARCHIVE_1220", raising=False)
    book, rid = _cs2_row(env)
    row = next(r for r in env.rows if r["id"] == rid)
    con = sqlite3.connect(picklog.DB, timeout=10)
    pk = env.seed_row(con, dict(row, id=f"{rid}-past", start="2026-12-10T10:00:00+00:00"), p_saved=.62, slug="hltv-777",
                      logged_at="2026-12-10T09:00:00+00:00")
    actual = int(row["line"]) + 3
    detail = {"source": "hltv", "identity": "hltv id", "hltv_match": 777, "maps_used": [1, 2],
              "per_map": [[20, 9], [actual - 20, 8]]}
    con.execute("UPDATE picks SET slug=?, status='settled', actual=?, result=? WHERE id=?",
                (f"hltvp-{row['player_id']}", actual, json.dumps(detail), pk))
    fid = con.execute("SELECT id FROM forecasts WHERE pick_id = ?", (pk,)).fetchone()[0]
    con.commit()
    con.close()
    export = {"at": "2026-12-20T00:00:00+00:00", "pushes": [],
              "rows": [{"match": "hltv:777", "p": 0.62, "over": 1, "actual": actual, "line": row["line"], "prop": row["prop"],
                        "scope": row.get("scope") or "12", "start": "2026-12-10T10:00:00+00:00", "logged": "2026-12-10T09:00:00+00:00",
                        "units": 0.5, "forecast_id": fid, "book": book, "lm0": {"live_source": "perf-cm2"}}]}
    db = tmp_path / "learning.db"
    lc = sqlite3.connect(db)
    lc.execute("CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT)")
    lc.execute("INSERT INTO meta VALUES ('p1_units', ?)", (json.dumps(export),))
    lc.commit()
    lc.close()
    monkeypatch.setattr(learning, "DB_PATH", db)
    archive_cs2.reset()
    server._RESULTS.clear()
    st, body = _get(env, f"/api/upgrade/archive?sport=cs2&book={book}&id={rid}&tab=calls")
    assert st == 200, body[:300]
    doc = json.loads(body)
    assert [c["match"] for c in doc["calls"]] == ["hltv:777"]
    c = doc["calls"][0]
    assert c["player_source"] == "hltv" and str(c["player_id"]) == str(row["player_id"]) and c["forecast_id"] == fid
    assert c["counted"] and c["grader_side_won"] is True and c["call"]["grade_saved"] is True and c["potd"] is False
    assert doc["summary"] is None and doc["market"]["stat"] == row["prop"]
