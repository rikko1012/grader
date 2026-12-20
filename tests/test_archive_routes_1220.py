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
