"""audit-1215 cluster "cs2server" (server.py): one regression test per fixed finding. Every upstream is a stub - no network,
no database. Every player and team here is a TEST FIXTURE."""
import json
import os
import sys
import time
import types
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest

import comparison
import cs2_scout
import perf_shadow
import picklog
import prizepicks
import server
import underdog
from tests.test_audit13_site import START, _grade_stub, card, get, iso, site  # noqa: F401 (fixtures)


def _run_board_once(site, row, res, probe):
    """One board_forever pass over one feed row with cs2_scout.grade stubbed (the av-cs2-1 harness); probe() runs inside
    perf_shadow.attach - the window between the first store and the end of one()."""
    site.setattr(underdog, "board", lambda wait=False: {"at": time.time(), "rows": [dict(row)], "error": None})
    site.setattr(prizepicks, "board", lambda wait=False, now=None: {"state": "ok", "at": time.time(), "rows": [], "error": None})
    site.setattr(server, "_board_load", lambda: None)
    site.setattr(server, "_board_save", lambda: None)
    for name in ("maybe_batch", "settle_all"):
        site.setattr(server.slip_batches, name, lambda *a, **k: None)
    site.setattr(server.slips, "log_recommended", lambda *a, **k: None)
    site.setattr(server.roles, "refresh_hltv", lambda *a, **k: None)
    site.setattr(server.roles, "refresh", lambda *a, **k: None)
    site.setattr(comparison, "snapshot", lambda *a, **k: None)
    site.setattr(cs2_scout, "grade", lambda *a, **k: json.loads(json.dumps(res)))
    site.setattr(picklog, "log_async", lambda *a, **k: None)
    site.setattr(perf_shadow, "attach", lambda *a, **k: probe())

    class Stop(BaseException):
        pass
    n = [0]

    def fake_sleep(s):
        n[0] += 1
        if n[0] > 1:
            raise Stop()
    site.setattr(server, "time", types.SimpleNamespace(time=time.time, sleep=fake_sleep))
    with pytest.raises(Stop):
        server.board_forever()


# ------------------------------------------------------------------ #1 / #50 sr-bo3-2 shadow row from the first store
def test_1_50_bo3_shadow_grade_never_stored_as_a_member_row(site):
    fut = iso(datetime.now(timezone.utc) + timedelta(hours=3))
    row = {"id": "ud-bo3", "scope": "12", "player": "s0und", "team": "T", "opponent": "O", "matchup": "T vs O",
           "start": fut, "prop": "kills", "line": 36.5, "alt": False, "under_available": True, "over_available": True}
    res = _grade_stub(line=36.5, projection_source="perf-2-bo3")
    res["next_match"]["start"] = fut
    seen = []

    def probe():                    # mid-flight: what a member board build reads at this moment
        seen.append((dict(server.BOARD.get("ud-bo3") or {}), server.board_payload("underdog")["rows"]))
    _run_board_once(site, row, res, probe)
    assert len(seen) == 1                                            # the window was actually probed
    mid, payload = seen[0]
    assert mid.get("state") == "SHADOW" and not mid.get("side") and mid.get("grade") is None and mid.get("p") is None
    assert mid.get("units") is None and payload == []
    b = server.BOARD["ud-bo3"]
    assert b["state"] == "SHADOW" and not b.get("side") and b["shadow_grade"]["side"] == "Less"
    # #50: the hidden grade's own model / match travel with it (not an "older model" row, started-match drop applies)
    assert b["graded_model"] == picklog.MODEL_VERSION and b["match_start"] == fut
    # #50 follow-up: no player identity on a shadow row (other_anchor / ud_id_map skip rows without it)
    assert "player_id" not in b and "nick" not in b


def test_1_hltv_route_row_is_stored_unchanged(site):
    fut = iso(datetime.now(timezone.utc) + timedelta(hours=3))
    row = {"id": "ud-hl", "scope": "12", "player": "s0und", "team": "T", "opponent": "O", "matchup": "T vs O",
           "start": fut, "prop": "kills", "line": 36.5, "alt": False, "under_available": True, "over_available": True}
    res = _grade_stub(line=36.5)
    res["next_match"]["start"] = fut
    seen = []
    _run_board_once(site, row, res, lambda: seen.append(dict(server.BOARD.get("ud-hl") or {})))
    assert len(seen) == 1 and seen[0]["side"] == "Less" and seen[0]["grade"] and "shadow" not in seen[0]
    b = server.BOARD["ud-hl"]
    assert b["side"] == "Less" and b["p"] == 0.64 and b["units"] == 1.0 and b["graded_model"] == picklog.MODEL_VERSION


# ------------------------------------------------------------------ #32 memory growth: one spike at an end is not growth
def _mem(monkeypatch, hist):
    import collections
    import membudget
    monkeypatch.setattr(membudget, "process_memory", lambda: {"container_limit_mb": 4295.0, "container_anon_mb": 1022.9,
                                                             "container_mb": 4200.0, "container_events": {"oom_kill": 0, "max": 5}})
    monkeypatch.setattr(membudget, "HISTORY", collections.deque(hist, maxlen=1440))
    return server.ops_checks(now=datetime(2026, 12, 14, 4, 6, tzinfo=timezone.utc))["checks"]["memory"]


def test_32_one_transient_sample_is_not_growth(monkeypatch):
    warm = [{"anon": 30.0 * i} for i in range(server.MEM_WARMUP_MIN)]
    flat = [{"anon": 1000.0} for _ in range(23)]
    spike = _mem(monkeypatch, warm + flat[:-1] + [{"anon": 1490.0}])     # a 490 MB build allocation in the last sample
    assert spike["state"] == "ok" and spike["anon_growth_mb_per_h"] == 0.0 and spike["growth_window_min"] == 23
    trim = _mem(monkeypatch, warm + [{"anon": 1000.0 + 2.5 * i} for i in range(22)] + [{"anon": 600.0}])   # 150 MB/h, then a trim
    assert 140 <= trim["anon_growth_mb_per_h"] <= 160                    # still read (endpoints: -1,091 MB/h)
    leak = _mem(monkeypatch, warm + [{"anon": 600.0 + 5 * i} for i in range(40)])   # a steady 300 MB/h still warns
    assert leak["state"] == "warn" and leak["anon_growth_mb_per_h"] == 300.0


# ------------------------------------------------------------------ #38 the content book's results line: pushes apart
def test_38_content_book_never_says_a_push_counts_as_won(monkeypatch):
    import content_book
    import posts
    monkeypatch.setattr(server, "board_payload", lambda bk="underdog": {"rows": []})
    monkeypatch.setattr(posts, "drafts", lambda *a, **k: {"drafts": [], "skipped": []})
    monkeypatch.setattr(server, "results_payload", lambda: {"picks": {"picks": 10, "matches": 4, "printed": 0.61, "observed": 0.5},
                                                           "as_of": "x"})
    page = server.content_book_page()
    page = page if isinstance(page, str) else page.decode() if isinstance(page, bytes) else json.dumps(page)
    assert "won 50.0% (pushes counted separately, not in the rate)" in page
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    md = open(os.path.join(root, "content", "CONTENT_BOOK.md"), encoding="utf-8").read()
    for text in (page, md, "\n".join(content_book.__dict__.get("PRODUCT_GUIDE", []) or [])):
        assert "a push counts as won" not in text
    assert "a push counts as won" not in open(os.path.join(root, "content_book.py"), encoding="utf-8").read()


# ------------------------------------------------------------------ #54 board_stake: the card's own market type only
def test_54_card_never_takes_another_market_types_capped_stake(site):
    from tests.test_audit13_site import _pp_cut_row
    demon = _pp_cut_row(id="pp-d", line=36.5, line_type="demon", odds_type="demon", units=0.5, units_full=1.0, cap_n=4)
    std = _pp_cut_row(id="pp-s", line=36.5, line_type="standard", odds_type="standard", units=1.0)
    for k in ("units_full", "cap_n"):
        std.pop(k)
    site.setattr(server, "_bs_rows", lambda: [demon, std])            # the demon row first, cap-cut from 1.0U to 0.5U
    res = _grade_stub(line=36.5)
    res["verdict"] = {"side": "Less", "grade": "B+", "p": 0.64, "units": 1.0}
    v = server.board_stake(res, "kills", "12", 36.5, "standard", book="prizepicks")
    assert v["units"] == 1.0 and "cap_n" not in v                      # the standard card keeps the standard row's stake
    d = server.board_stake(res, "kills", "12", 36.5, "demon", book="prizepicks")
    assert d["units"] == 0.5 and d["cap_n"] == 4 and d["units_full"] == 1.0   # the demon card still gets its own cap


# ------------------------------------------------------------------ #63 search: a query longer than any name is not scanned
def test_63_long_search_query_is_not_prefix_scanned(site):
    import hltv

    class Counting(dict):
        n = 0

        def get(self, k, d=None):
            Counting.n += 1
            return super().get(k, d)

    class NoData:
        def __init__(self, *a, **k):
            pass

        def search_players(self, q, n):
            return {"results": []}

        def close(self):
            pass
    site.setattr(hltv, "search_players", lambda q, n: None)           # the HLTV index is loading / failed: falls through
    site.setattr(server, "_SEARCH", Counting())
    site.setattr(server, "CS2Data", NoData)
    h = get("/api/search?q=" + "a" * 5000)
    assert h.code == 200 and h.body()["results"] == []
    assert Counting.n <= 64                                           # was 4,999 lookups (one per prefix length)
    Counting.n = 0
    h = get("/api/search?q=s0und")                                    # a real query still searches
    assert h.code == 200 and Counting.n >= 1


# ------------------------------------------------------------------ #5 verify: an outage is "retry", a real change is not
def test_5_verify_marks_outage_only_answers_transient():
    import slip_builder as sb
    from tests.test_slip_builder import M, NOW, _boards, board
    rows = board(4, per_match=1, seed=21)
    slip = sb.build(rows, {"sizes": [2], "count": 1}, model=M, now=NOW)["slips"][2][0]
    ok = sb.verify_before_copy(slip, _boards(rows, NOW.timestamp()), now=NOW, model=M)
    assert ok["ok"] and ok["transient"] is False
    err = _boards(rows, NOW.timestamp())
    err["underdog"]["feed"]["error"] = "HTTP 503"                      # the latest Underdog refresh failed
    v = sb.verify_before_copy(slip, err, now=NOW, model=M)
    assert v["ok"] is False and v["action"] == "rebuild" and v["transient"] is True   # action / changes unchanged
    retry = [dict(r, hltv_retry=True) if r["id"] == slip["legs"][0]["row_id"] else r for r in rows]
    assert sb.verify_before_copy(slip, _boards(retry, NOW.timestamp()), now=NOW, model=M)["transient"] is True
    moved = [dict(r, line=r["line"] + 1, graded_line=r["line"] + 1) if r["id"] == slip["legs"][0]["row_id"] else r for r in rows]
    mixed = _boards(moved, NOW.timestamp())
    mixed["underdog"]["feed"]["error"] = "HTTP 503"                    # an outage AND a real line move: a real change
    assert sb.verify_before_copy(slip, mixed, now=NOW, model=M)["transient"] is False
    gone = [r for r in rows if r["id"] != slip["legs"][0]["row_id"]]   # the line was pulled: a real change
    assert sb.verify_before_copy(slip, _boards(gone, NOW.timestamp()), now=NOW, model=M)["transient"] is False
    bad = dict(slip, legs=[dict(slip["legs"][0], team=None, book_team=None)] + slip["legs"][1:])
    assert sb.verify_before_copy(bad, _boards(rows, NOW.timestamp()), now=NOW, model=M)["transient"] is False   # a leg defect


@pytest.mark.skipif(__import__("shutil").which("node") is None, reason="node not installed")
def test_5_studio_page_keeps_the_slip_on_retry(tmp_path):
    from tests.test_pplink import CUR, STUDIO_OPEN, run_file
    body = STUDIO_OPEN.replace("label: btn.textContent,", "label: btn.textContent, disabled: btn.disabled,")
    assert body != STUDIO_OPEN
    out = run_file(tmp_path, CUR("index.html"), body, {"d": {"ok": False, "action": "retry", "book": "prizepicks",
                                                              "changes": ["x kills 30.5 Over: Underdog feed not fresh"]}})
    assert "rebuild" not in out["T"] and out["OPENED"] == [] and "b1/s1" not in (out["notes"] or {})   # never 'Changed'
    assert out["label"] == "Open in PrizePicks" and out["disabled"] is False                         # Verify stays usable
    assert any("verify again in a moment" in t for t in out["T"])
    out = run_file(tmp_path, CUR("index.html"), STUDIO_OPEN, {"d": {"ok": False, "action": "rebuild", "book": "prizepicks",
                                                                     "changes": ["line moved"]}})
    assert "rebuild" in out["T"]                                        # a real change is still rebuilt
