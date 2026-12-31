"""ct-1204 (card speed): the card build's step timings (memory only, admin report), 700 members opening cards at once with the
timer on, the layout-3 font preload, and the client wiring (one shared read per card; prefetch on hover / press; the BO3 list read
starts with the doc). Display / speed only: the /line bytes are unchanged."""
import http.client
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import ui_v3
import whop_auth
import workspace_api
from tests.test_workspace_api import env, API, ADMIN  # noqa: F401

WEB = Path(__file__).resolve().parent.parent / "web"


@pytest.fixture
def big_queue(monkeypatch):
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def _get(port, path, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    try:
        c.request("GET", path, headers=headers or {})
        r = c.getresponse()
        return r.status, r.read()
    finally:
        c.close()


def test_steps_timer_records_each_step_and_report_percentiles():
    workspace_api._LINE_TIMES.clear()
    for i in range(10):
        t = workspace_api._Steps()
        t.mark("forecast")
        t.mark("history")
        t.done("cs2")
    rep = workspace_api.line_timing()
    assert rep["n"] == 10 and set(rep["steps"]) == {"forecast", "history"}
    assert rep["steps"]["history"]["n"] == 10 and rep["total"]["p50"] is not None
    assert len(rep["slowest"]) == 10
    workspace_api._LINE_TIMES.clear()
    rep = workspace_api.line_timing()
    assert rep["card_warm"]["on"] is True
    rep.pop("card_warm")
    assert rep == {"n": 0, "total": {"p50": None, "p90": None, "max": None}, "by_history": {}, "steps": {}, "slowest": []}


def test_timer_never_changes_the_line_bytes_and_admin_report_is_token_only(env):  # noqa: F811
    workspace_api._LINE_TIMES.clear()
    rid = [r["id"] for r in env.rows if r["book"] == "underdog"][0]
    st, body = _get(env.port, API + f"line?book=underdog&id={rid}", {"Cookie": f"{whop_auth.COOKIE}=good-m1"})
    assert st == 200
    doc = json.loads(body)
    assert "record" in doc and "timing" not in body.decode() and "steps" not in doc
    st, raw = _get(env.port, "/admin/line_timing.json", {"X-Admin-Token": ADMIN})
    assert st == 200
    rep = json.loads(raw)
    assert rep["n"] >= 1
    names = {n for n, _ in rep["slowest"][0]["steps"]}
    assert {"forecast", "saved", "history", "h2h", "map_chances", "encode"} <= names, names
    assert rep["slowest"][0]["bytes"] == len(body)
    st, _ = _get(env.port, "/admin/line_timing.json")
    assert st != 200                                   # no token: never the report


def test_700_members_open_cards_with_the_timer_on(big_queue, env):  # noqa: F811
    workspace_api._LINE_TIMES.clear()
    cards = [r["id"] for r in env.rows if r["book"] == "underdog"][:4]

    def member(i):
        return _get(env.port, API + f"line?book=underdog&id={cards[i % len(cards)]}", {"Cookie": f"{whop_auth.COOKIE}=good-m{i}"})
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=700) as ex:
        got = list(ex.map(member, range(700)))
    took = time.time() - t0
    codes = [s for s, _ in got]
    assert codes.count(200) == 700, {c: codes.count(c) for c in set(codes)}
    by = {}
    for i, (_, b) in enumerate(got):
        by.setdefault(cards[i % len(cards)], set()).add(b)
    assert all(len(v) <= 2 for v in by.values())      # shared single flight: one build per card per window
    assert len(workspace_api._LINE_TIMES) <= 2 * len(cards)
    assert took < 120, took


def test_layout3_member_pages_preload_the_card_fonts(monkeypatch):
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
    h, _, _ = ui_v3.head("cs2")
    assert b'rel="preload" href="/v3/font/manrope-latin.woff2" as="font" type="font/woff2" crossorigin' in h
    assert b'/v3/font/inter-latin.woff2' in h
    assert b"preload" not in ui_v3.head("landing")[0]
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "1")
    assert b"preload" not in ui_v3.head("cs2")[0]        # rollback layout: as before
    for f in ("manrope-latin", "inter-latin"):
        assert f in ui_v3.FONT and (WEB / "v3" / "font" / f"{f}.woff2").exists()


def test_client_shares_one_read_per_card_and_prefetches():
    up = (WEB / "upgrade.js").read_text(encoding="utf-8")
    assert "LINE_INFLIGHT[k] = p" in up and "if (LINE_INFLIGHT[k]) return LINE_INFLIGHT[k];" in up
    hub = (WEB / "upgrade-hub.js").read_text(encoding="utf-8")
    assert re.search(r"document\.addEventListener\('pointerover'.*setTimeout\(\(\)=>pre\(id\),120\)", hub)
    assert "t.dataset.hub==='expand'" in hub and "r.sport!=='cs2'" in hub       # the opening control only; CS2 only
    assert "pressT=setTimeout(()=>{press=null;pre(id);},60)" in hub and "addEventListener('pointercancel',unpress" in hub
    pl = (WEB / "v3" / "player.js").read_text(encoding="utf-8")
    i = pl.index("var hu = hmUrl(d.record, d), e = hu ? hmStart(hu) : null;")
    early = pl[i:i + 1200]
    assert "e.doc.tmh === 1 && bx && bx.dataset.id === keyOf(d.record)" in early and "tmStart(tu, tmKey(d.record))" in early
    assert "var i = ORDER[0] === open ? 1 : 0;" in pl and "if (!open || open === k) schedule();" in pl


def test_700_members_on_distinct_cards_with_slow_history_reads(big_queue, env, monkeypatch):  # noqa: F811
    """Prefetch means many distinct cold builds at once: every member gets a 200, a doc built while every history slot was busy is
    kept 2 s (not 15), and once the reads land every card carries its history."""
    import hltv
    import server
    from tests.test_ui_v3_player_browser import maps_fixture
    with server._RG:
        server._RESULTS.clear()
    def slow(*a, **k):
        time.sleep(0.7)                                # longer than the 0.5 s slot wait: the 4th+ concurrent read finds no slot
        return maps_fixture()
    monkeypatch.setattr(hltv, "recent_series", slow)
    workspace_api._LINE_TIMES.clear()
    cards = [(r["book"], r["id"]) for r in env.rows]

    def member(i):
        bk, rid = cards[i % len(cards)]
        return _get(env.port, API + f"line?book={bk}&id={rid}", {"Cookie": f"{whop_auth.COOKIE}=good-m{i}"})
    with ThreadPoolExecutor(max_workers=700) as ex:
        got = list(ex.map(member, range(700)))
    codes = [s_ for s_, _ in got]
    assert codes.count(200) == 700, {c: codes.count(c) for c in set(codes)}
    hist = [r.get("history") for r in workspace_api._LINE_TIMES]
    assert "busy" in hist, hist                        # the case this test is for did happen
    time.sleep(workspace_api.LINE_BUSY_TTL + 0.5)
    for bk, rid in cards:
        st, body = member(cards.index((bk, rid)))
        doc = json.loads(body)
        h = doc.get("history") or {}
        assert st == 200 and (h.get("series") or h.get("hltv_series")), (bk, rid, list(h))


def test_card_warm_reads_each_year_once_then_keeps_them_fresh(env, monkeypatch):  # noqa: F811
    import hltv
    import server
    from tests.test_ui_v3_player_browser import maps_fixture
    with server._RG:
        server._RESULTS.clear()
    calls = []
    monkeypatch.setattr(hltv, "recent_series", lambda *a, **k: calls.append(a) or maps_fixture())
    rid = [r["id"] for r in env.rows if r["book"] == "underdog"][0]
    _get(env.port, API + f"line?book=underdog&id={rid}", {"Cookie": f"{whop_auth.COOKIE}=good-m1"})   # builds the snapshot
    with server._RG:
        server._RESULTS.clear()
    workspace_api.snapshot(server)
    keys = {("ws_hist", workspace_api._norm(workspace_api._nick(x)), workspace_api._norm(x.get("team_name") or x.get("team")), x.get("prop"),
             x.get("scope") or "12") for x in workspace_api._SNAP["index"].values() if workspace_api.STAT_COL.get(x.get("prop"))}
    r0 = workspace_api.CARD_WARM["reads"]
    workspace_api.card_warm_pass(server, sleep=lambda s: None)
    assert workspace_api.CARD_WARM["reads"] - r0 == len(keys) > 0
    assert all(workspace_api._shared_age(server, k) is not None for k in keys)
    r0 = workspace_api.CARD_WARM["reads"]
    workspace_api.card_warm_pass(server, sleep=lambda s: None)
    assert workspace_api.CARD_WARM["reads"] == r0                                   # all years fresh: no HLTV read
    # a card opened now is served from the warm year (no read of its own)
    workspace_api._LINE_TIMES.clear()
    with server._RG:
        for k in [k for k in server._RESULTS if isinstance(k, tuple) and k and k[0] == "ws_line"]:
            server._RESULTS.pop(k)
    st, body = _get(env.port, API + f"line?book=underdog&id={rid}", {"Cookie": f"{whop_auth.COOKIE}=good-m2"})
    assert st == 200 and workspace_api._LINE_TIMES[-1]["history"] == "cache"
    # older than the warm age: read again in place, the cached year never dropped first
    monkeypatch.setattr(workspace_api, "CARD_WARM_AGE_S", 0)
    before, r0 = len(calls), workspace_api.CARD_WARM["reads"]
    workspace_api.card_warm_pass(server, sleep=lambda s: None)
    assert workspace_api.CARD_WARM["reads"] - r0 == len(keys)
    assert len(calls) > before and all(workspace_api._shared_age(server, k) is not None for k in keys)
    # the switch off: nothing read
    monkeypatch.setenv("SCOUT_CARD_WARM", "0")
    monkeypatch.setattr(workspace_api, "CARD_WARM_AGE_S", 0)
    assert workspace_api.card_warm_pass(server, sleep=lambda s: None) == 0
    assert workspace_api.line_timing()["card_warm"]["on"] is False


def test_card_warm_gives_way_to_members(env, monkeypatch):  # noqa: F811
    import server
    with server._RG:
        server._RESULTS.clear()
    rid = [r["id"] for r in env.rows if r["book"] == "underdog"][0]
    _get(env.port, API + f"line?book=underdog&id={rid}", {"Cookie": f"{whop_auth.COOKIE}=good-m1"})
    with server._RG:
        server._RESULTS.clear()
    workspace_api.snapshot(server)
    held = [workspace_api._HIST_SLOTS.acquire(timeout=1) for _ in range(2)]        # two members reading: one slot left
    try:
        skipped, r0 = workspace_api.CARD_WARM["skipped_busy"], workspace_api.CARD_WARM["reads"]
        workspace_api.card_warm_pass(server, sleep=lambda s: None)
        assert workspace_api.CARD_WARM["reads"] == r0          # no HLTV read while members hold the slots
        assert workspace_api.CARD_WARM["skipped_busy"] > skipped
    finally:
        for ok in held:
            if ok:
                workspace_api._HIST_SLOTS.release()


def test_board_thread_starts_the_card_warm(monkeypatch):
    src = (Path(__file__).resolve().parent.parent / "server.py").read_text(encoding="utf-8")
    i = src.index("def board_forever():")
    body = src[i:i + 4000]
    assert 'card_warm_forever' in body and 'name="card-warm", daemon=True' in body and 'WARM_START["finished"]' in body


def test_saved_forecast_parts_are_kept_by_id_and_warmed(env, monkeypatch):  # noqa: F811
    """ct-1204b: the saved forecast row (written once) is read once per id and shared; a busy read is kept 1 s only; the warm pass
    keeps every board row's copy (and closing rows) fresh without the card reading."""
    import server
    with server._RG:
        server._RESULTS.clear()
    workspace_api._WARM_FC.clear()
    reads = []
    real = workspace_api._saved_read
    monkeypatch.setattr(workspace_api, "_saved_read", lambda srv, fc: reads.append(fc["id"]) or real(srv, fc))
    rid = [r["id"] for r in env.rows if r["book"] == "underdog"][0]
    st, body = _get(env.port, API + f"line?book=underdog&id={rid}", {"Cookie": f"{whop_auth.COOKIE}=good-m1"})
    assert st == 200
    doc = json.loads(body)
    fid = (doc.get("forecast") or {}).get("id")
    if fid is None:
        pytest.skip("fixture row has no saved forecast")
    first = workspace_api._saved(server, {"id": fid})
    n = len(reads)
    assert workspace_api._saved(server, {"id": fid}) is first and len(reads) == n       # shared by id, no second read
    # a busy read is kept 1 s only
    monkeypatch.setattr(workspace_api, "_saved_read", lambda srv, fc: None)
    assert workspace_api._saved(server, {"id": 99999991}) == {}
    assert workspace_api._shared_age(server, ("ws_saved", 99999991)) is not None
    with server._RG:
        exp = server._RESULTS[("ws_saved", 99999991)][3]
    assert exp - time.time() <= 1.01
    monkeypatch.setattr(workspace_api, "_saved_read", lambda srv, fc: reads.append(fc["id"]) or real(srv, fc))
    # the warm pass: copies older than SAVED_WARM_AGE_S are read again in place, fresh ones are left
    s0 = workspace_api.CARD_WARM["saved"]
    workspace_api.card_warm_pass(server, sleep=lambda s: None)
    assert workspace_api.CARD_WARM["saved"] - s0 >= 0
    monkeypatch.setattr(workspace_api, "SAVED_WARM_AGE_S", 0)
    s1, n1 = workspace_api.CARD_WARM["saved"], len(reads)
    workspace_api.card_warm_pass(server, sleep=lambda s: None)
    assert workspace_api.CARD_WARM["saved"] > s1 and len(reads) > n1
    assert workspace_api._shared_age(server, ("ws_saved", fid)) is not None
    # the card's bytes are the same with the kept copy
    with server._RG:
        for k in [k for k in server._RESULTS if isinstance(k, tuple) and k and k[0] == "ws_line"]:
            server._RESULTS.pop(k)
    st2, body2 = _get(env.port, API + f"line?book=underdog&id={rid}", {"Cookie": f"{whop_auth.COOKIE}=good-m2"})
    d2 = json.loads(body2)
    assert st2 == 200 and d2.get("grade_inputs") == doc.get("grade_inputs") and d2.get("context") == doc.get("context")


def test_card_warm_keeps_player_maps_fresh_with_the_same_bytes(env, monkeypatch):  # noqa: F811
    """ct-1204b: the warm pass keeps each row's player-maps answer (ws_pmaps) fresh; a member then gets the same bytes the card's
    own read gives, with no read of its own; a failed HLTV read never replaces a kept answer."""
    import hltv
    import hltv_maps
    import server
    import hltv_store
    from tests import hltv_maps_fixture as HF
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setattr(hltv, "_CACHE", {})
    monkeypatch.setattr(hltv, "_META", {})
    monkeypatch.setattr(hltv, "_FLIGHTS", {})
    monkeypatch.setattr(hltv_store, "save", lambda *a, **k: None)
    monkeypatch.setattr(hltv_store, "load", lambda *a, **k: None)
    loads = []
    monkeypatch.setattr(hltv_maps, "LOADER", lambda *a: loads.append(a) or HF.loader(*a))
    with server._RG:
        server._RESULTS.clear()
    book, rid = [(r["book"], r["id"]) for r in env.rows if r["book"] == "underdog"][0]
    path = API.replace("/preview/workspace/api/", "/api/upgrade/") + f"player-maps?sport=cs2&book={book}&id={rid}"
    st, direct = _get(env.port, path, {"Cookie": f"{whop_auth.COOKIE}=good-m1"})
    assert st == 200
    with server._RG:
        server._RESULTS.clear()
    workspace_api.snapshot(server)
    p0 = workspace_api.CARD_WARM["pmaps"]
    workspace_api.card_warm_pass(server, sleep=lambda s: None)
    assert workspace_api.CARD_WARM["pmaps"] > p0
    n = len(loads)
    st, warm = _get(env.port, path, {"Cookie": f"{whop_auth.COOKIE}=good-m2"})
    assert st == 200 and warm == direct and len(loads) == n          # served from the warm copy, same bytes
    # a failing HLTV read during a warm never replaces the kept answer
    monkeypatch.setattr(hltv, "_CACHE", {})
    monkeypatch.setattr(hltv_maps, "LOADER", lambda *a: (_ for _ in ()).throw(RuntimeError("down")))
    monkeypatch.setattr(workspace_api, "PMAPS_TTL", workspace_api.CARD_WARM_EVERY_S + 1)   # every kept answer is "old"
    workspace_api.card_warm_pass(server, sleep=lambda s: None)
    monkeypatch.setattr(workspace_api, "PMAPS_TTL", 120)
    st, after = _get(env.port, path, {"Cookie": f"{whop_auth.COOKIE}=good-m3"})
    assert st == 200 and after == direct


def test_client_paint_does_one_layout_and_reads_first():
    """ct-1204c: the card read starts before the board / card repaint; the dock check and the name fit run on the next frame (one
    layout per card paint, not one per reader); one kept date formatter; researchDoc is always a promise."""
    hub = (WEB / "upgrade-hub.js").read_text(encoding="utf-8")
    i = hub.index("async function selectDetail(id)")
    body = hub[i:i + 1100]
    assert body.index("const pending=C.researchDoc(r)") < body.index("markOpen();paintDetail();")          # another prop marks its row, the board is not painted for it
    pl = (WEB / "v3" / "player.js").read_text(encoding="utf-8")
    w = pl[pl.index("function watchAdd(box)"):]
    w = w[:w.index("\n  }\n")]
    assert "dockCheck();" not in w and "requestAnimationFrame(dockCheck)" in w
    assert "      fitName(h3);" not in pl and "refitSoon();          /* ct-1204c" in pl
    up = (WEB / "upgrade.js").read_text(encoding="utf-8")
    assert "SHORT_FMT = SHORT_FMT || new Intl.DateTimeFormat([], { month: \"short\", day: \"numeric\" })" in up
    assert "try { return researchShared(rec, false, alone === true); } catch (e) { return Promise.reject(e); }" in up
