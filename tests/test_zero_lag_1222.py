"""Zero-lag regression checks (2026-12-22):
1. Static /v3/* and /upgrade/* assets carry max-age + stale-while-revalidate (or immutable for fonts/art/photo)
   so repeat opens never send 19 blocking conditional revalidations.
2. Warm img_index.index() serves immediately (< 50 ms) while refreshing in a background thread instead of
   blocking a member's HTTP request on a multi-MB board JSON parse.
3. server._board_stale covers ws_period_listings so warm NBA/NFL period listings refresh in background.
4. FAST_HEAD prefetches /img/index/<sport>.json in parallel with the board, and faces.js consumes it and
   starts /img/index/<sport>.json immediately on /api/upgrade/board fetches (no waterfall).
5. Fixed/sticky member chrome has no GPU-heavy backdrop-filter blur, and offscreen board rows use
   content-visibility: auto.
"""
import time
from pathlib import Path

import img_index as ix
import server

WEB_V3 = Path(__file__).resolve().parent.parent / "web" / "v3"


def test_ws_period_listings_uses_stale_while_revalidate():
    assert "ws_period_listings" in server.STALE_BOARDS
    assert server._board_stale(("ws_period_listings", "nba")) == 60
    assert server._board_stale(("ws_period_listings", "nfl")) == 60


def test_warm_img_index_never_blocks_member_request_on_slow_rebuild(monkeypatch):
    good = b'{"n":{"Al Pha":"nba:player:espn:11"},"p":{"nba:player:espn:11":["/img/p/nba/11.webp","","LAL"]},"tn":{}}'
    updated = b'{"n":{"Al Pha":"nba:player:espn:11"},"p":{"nba:player:espn:11":["/img/p/nba/11b.webp","","LAL"]},"tn":{}}'
    started = []

    def slow_build(srv, sport):
        started.append(sport)
        time.sleep(0.25)
        return b"board2", updated

    monkeypatch.setattr(ix.ic, "start_warmer", lambda: None)
    monkeypatch.setattr(ix.ic, "version", lambda: 2)
    monkeypatch.setattr(ix, "_MEMO", {"nba": (123, 1, 0.0, good)})
    monkeypatch.setattr(ix, "build", slow_build)
    monkeypatch.setattr(ix, "_body_id", lambda srv, sport: 456)

    t0 = time.perf_counter()
    out = ix.index(None, "nba")
    dt = time.perf_counter() - t0
    assert out == good
    assert dt < 0.1, f"warm img_index blocked for {dt:.3f}s"

    # Background thread completes and updates _MEMO without blocking caller
    deadline = time.time() + 2.0
    while time.time() < deadline and ix._MEMO["nba"][3] != updated:
        time.sleep(0.02)
    assert started == ["nba"]
    assert ix._MEMO["nba"][3] == updated


def test_fast_head_and_faces_js_prefetch_img_index_in_parallel():
    assert b"scoutEarlyImg" in server.FAST_HEAD
    assert b"/img/index/" in server.FAST_HEAD
    faces = (WEB_V3 / "faces.js").read_text(encoding="utf-8")
    assert "window.scoutEarlyImg" in faces
    assert r"\/api\/upgrade\/board" in faces


def test_css_removes_sticky_blur_and_enables_row_content_visibility():
    comp = (WEB_V3 / "components.css").read_text(encoding="utf-8")
    slips = (WEB_V3 / "slips.css").read_text(encoding="utf-8")
    player = (WEB_V3 / "player.css").read_text(encoding="utf-8")
    board = (WEB_V3 / "board.css").read_text(encoding="utf-8")
    assert "backdrop-filter:blur(" not in comp
    assert "backdrop-filter:saturate(1.2) blur(" not in comp
    assert "backdrop-filter:blur(" not in slips
    assert "backdrop-filter:blur(" not in player
    assert "content-visibility:auto" in board


def test_static_v3_and_upgrade_cache_headers():
    src = (Path(__file__).resolve().parent.parent / "server.py").read_text(encoding="utf-8")
    assert '"public, max-age=604800, immutable"' in src
    assert '"public, max-age=120, stale-while-revalidate=86400"' in src
    assert '"private, max-age=15, stale-while-revalidate=60"' in src
