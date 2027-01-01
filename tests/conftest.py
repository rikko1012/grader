import os

# No daemon may outlive its fixture and use another test's image or HLTV
# source. The image fixtures call fetch_one with local bytes. Worker tests
# explicitly enable startup around a controlled target.
os.environ["SCOUT_IMG_WARM"] = "0"
os.environ.setdefault("SCOUT_UI_V3", "0")   # tests pin the classic pages unless a test turns v3 on (live default is ON)
os.environ.setdefault("SCOUT_CLASSIC_BOARD", "1")   # the older tests read the old board (live: gone since Dec 24 2026, tests/test_no_classic_1224.py)
os.environ.setdefault("SCOUT_RECORD_PAGE", "1")   # the older tests read the Public Record (live: gone since Dec 24 2026, tests/test_no_record_1224.py)
os.environ.setdefault("SCOUT_BOARD_NOWAIT_1231", "0")   # the older tests pin "a withdrawal, a hold or a new panel retires the whole board" (live default is ON: tests/test_board_nowait_1231.py)
os.environ.setdefault("SCOUT_DOTA_FORECAST_SHOW", "0")   # tests pin Dota estimates off unless a test turns them on (live default is ON)
os.environ.setdefault("AUTOBUILD_LAG_GRACE_S", "30")   # tests read a new board's own pool (live: a member waits 1 s for it, then reads the last finished one; tests/test_autobuild_lag_0101.py)
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture(autouse=True)
def no_live_prizepicks(monkeypatch, tmp_path):
    """Tests never call PrizePicks itself: the direct read fails unless a test supplies a response."""
    # feeds-noblock-1221: the shared feed gate runs at its live default (ON); its store is private to each test
    import feedgate
    monkeypatch.setenv("FEEDGATE_DB", str(tmp_path / "feedgate-request-holds.db"))
    import membudget                                  # helper jobs one at a time: every test has its own turn
    monkeypatch.setenv("SCOUT_JOBS_DIR", str(tmp_path / "jobs-turn"))
    monkeypatch.setattr(membudget, "_WAITS", {})
    monkeypatch.setattr(feedgate, "_GATES", {})
    for k in ("FEEDGATE", "FEEDGATE_SHARE"):          # a workstation's saved rollback never leaks in: tests run the live default
        monkeypatch.delenv(k, raising=False)
    import prizepicks

    def offline():
        raise ConnectionError("network disabled in tests")
    monkeypatch.setattr(prizepicks, "_direct", offline)
    # The Dota board's own PrizePicks read: offline, private files, and the collector-snapshot path by default so the
    # existing Dota tests keep driving dota_history.board(); tests/test_dota_pp_direct.py turns the live path on itself.
    import dota_pp_direct
    monkeypatch.setattr(dota_pp_direct, "_fetch", offline)
    monkeypatch.setattr(dota_pp_direct, "SNAPSHOT", tmp_path / "dota_pp_last.json")
    monkeypatch.setattr(dota_pp_direct, "LINES", tmp_path / "dota_pp_lines.jsonl")
    monkeypatch.setenv("SCOUT_DOTA_PP_DIRECT", "0")
    import card_ready                                  # slow-1231: a test's slow reads never reach the repo folder
    monkeypatch.setattr(card_ready, "_slow_path", lambda: tmp_path / "slow_cards.json")
    monkeypatch.setenv("SCOUT_AB_LETTERS_0101", "0")   # Auto-build's letters rule (live default ON): tests/test_ab_letters_0101.py turns it on
    monkeypatch.setenv("SPORTS_SEL1", "0")      # sel-1 (live default ON): sports/tests/test_sel1_1217.py turns it on
    for k in ("SPORTS_SETTLE_CURRENT_REVISION", "SPORTS_FIX_PRIOR_GAMES", "SPORTS_FIX_PROJ_MEAN", "SPORTS_FIX_POS_ORDER",
              "SPORTS_FIX_CRAWL_RETRY", "SPORTS_NFL_SNAPS_KEEP", "SPORTS_ATTACH_IDENTITY", "SPORTS_POOL_BOARD_MODEL",
              "SPORTS_AUDIT1215_INPUTS_HEAL"):
        monkeypatch.setenv(k, "0")               # unpark-2 switches (live default ON): sports/tests/test_unpark2_defaults.py
    monkeypatch.setenv("CS2_SEL1", "0")         # the CS2 half: tests/test_sel1_cs2_1217.py turns it on
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "0")  # the landing's Whop Pixel (live default ON): tests/test_whop_pixel_1218.py turns it on
    dota_pp_direct.reset()


@pytest.fixture
def gate_clock(monkeypatch):
    """feeds-noblock-1221: the shared feed gate (live default ON) on a fake clock for a test that sends to a gated host
    more than once without faking time itself: its pacing waits advance this clock instead of really sleeping."""
    import time as _time
    import feedgate
    clock, gates = [_time.time()], {}

    def sleep(s):
        clock[0] += max(0.0, s)

    def gate(service="web", fallback=None):
        p = feedgate.path_for(service, fallback)          # still the test's private FEEDGATE_DB (tmp_path)
        k = (service, str(p))
        if k not in gates:
            gates[k] = feedgate.Gate(p, service, clock=lambda: clock[0], sleep=sleep)
        return gates[k]
    monkeypatch.setattr(feedgate, "gate", gate)
    return clock


@pytest.fixture(autouse=True)
def no_host_build(monkeypatch):
    """Tests never carry the host's deployed commit (a Render shell sets RENDER_GIT_COMMIT): server.BUILD_ID would stamp every member
    page and header (web/scout-build.js) and the byte-for-byte page tests would fail. Tests that need a build set it themselves."""
    monkeypatch.delenv("RENDER_GIT_COMMIT", raising=False)
    srv = sys.modules.get("server")
    if srv is not None and hasattr(srv, "BUILD_ID"):
        monkeypatch.setattr(srv, "BUILD_ID", "")


@pytest.fixture(autouse=True)
def private_hltv_store(monkeypatch, tmp_path):
    """Each test gets its own empty stored copy of HLTV answers (never the real one on disk)."""
    import hltv_store
    monkeypatch.setattr(hltv_store, "DB_PATH", tmp_path / "hltv_store.db")
    monkeypatch.setattr(hltv_store, "_local", __import__("threading").local())
    monkeypatch.setattr(hltv_store, "_LAST", {})


@pytest.fixture(autouse=True)
def private_letter_containment(tmp_path):
    """lc-1 (letter_containment.py): each test reads its own, empty containment state - never a DATA_DIR copy.
    SCOUT_LETTER_CONTAINMENT ships off (letters as before); tests/test_letter_containment.py turns it on itself."""
    from gradecore import containment as gc
    gc.set_path(tmp_path / "letter_containment.json")
    yield
    gc.set_path(None)


@pytest.fixture(autouse=True)
def private_map_chance_check(monkeypatch, tmp_path):
    """The HLTV map-chances check (mapchances.py, run by the veto-serve background thread) writes to the test's own folder,
    never to the repo root (a server-start test can let that thread run)."""
    import mapchances
    monkeypatch.setattr(mapchances, "CHECK_DB", tmp_path / "map_chance_check.db")
    monkeypatch.setattr(mapchances, "_DB_INIT", [None])


def pin_clock(monkeypatch, at, modules):
    """Run a test as if the wall clock read `at` (it keeps ticking from there). For tests built on market data recorded at a
    fixed moment: without this they fail once the recorded matches have started (2026-10-12 review)."""
    import time as _time, datetime as _dt
    real = _time.time
    offset = at.timestamp() - real()
    monkeypatch.setattr(_time, "time", lambda: real() + offset)

    class Clock(_dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return _dt.datetime.fromtimestamp(real() + offset, tz)

        @classmethod
        def utcnow(cls):
            return _dt.datetime.utcfromtimestamp(real() + offset)
    for m in modules:
        if getattr(m, "datetime", None) is _dt.datetime:
            monkeypatch.setattr(m, "datetime", Clock)


# v3 screenshot runs (web/UI_V3.md "Testing with the flag on"). Both switches are off by default, so every suite runs as before.
#   V3_FONTS=1  the v3 browser tests load Outfit / DM Mono from Google Fonts (normally aborted) and wait for them before each
#               screenshot, so shots compare with the approved mocks' typography.
#   V3_PROD=1   the v3 browser tests also run with the member features production has on (the /me features the approved mocks were
#               built from, design_1119/v3/A/data/me_features.json): Edge / H2H / SZN columns, n/N hit counts, EV, Arbitrage,
#               soccer and tennis tabs. Display flags only; nothing here grades.
V3_PROD_FLAGS = ("SCOUT_BOARD_H2H", "SCOUT_PARITY_EDGE", "SCOUT_PARITY_HIT_SAMPLES", "SCOUT_PARITY_HIT_SORT", "SCOUT_PARITY_EV_BAND",
                 "SCOUT_PARITY_PLAYS", "SCOUT_PICKEM_EV", "SCOUT_MARKET_EDGE", "SCOUT_MARKET_TOOLS", "SCOUT_SOCCER_ENABLED",
                 "SCOUT_TENNIS_ENABLED")


@pytest.fixture(autouse=True)
def v3_shot_run(request, monkeypatch):
    if not request.node.module.__name__.rsplit(".", 1)[-1].startswith("test_ui_v3_"):
        yield
        return
    if os.environ.get("V3_PROD") == "1":
        for k in V3_PROD_FLAGS:
            monkeypatch.setenv(k, "1")
    if os.environ.get("V3_FONTS") == "1":
        from playwright.sync_api import BrowserContext, Page
        route, shoot = BrowserContext.route, Page.screenshot

        def fonts_route(self, url, handler, *a, **k):
            if isinstance(url, str) and url.startswith("https://fonts."):
                handler = lambda r: r.continue_()          # noqa: E731  (fonts load; every other route stays as the test set it)
            return route(self, url, handler, *a, **k)

        def fonts_shot(self, *a, **k):
            try:
                self.evaluate("document.fonts.ready.then(() => 1)")
            except Exception:
                pass
            return shoot(self, *a, **k)
        monkeypatch.setattr(BrowserContext, "route", fonts_route)
        monkeypatch.setattr(Page, "screenshot", fonts_shot)
    yield


@pytest.fixture(autouse=True)
def quiet_landing_v3(monkeypatch):
    """The v3 landing (landing_v3.py) starts each test with no built page, and its background builder never reads the feeds."""
    import landing_v3
    landing_v3.reset()
    monkeypatch.setattr(landing_v3, "BOARD_READ", False)
    yield
    # A background builder a test started must finish under that test's env before the reset: one that outlived the teardown
    # cached the story template under the next test's story-off key (CI 46625877396, test_landing_v3 'Mover' missing, 2026-12-01).
    import time
    end = time.monotonic() + 30
    while landing_v3._BUILDER["busy"] and time.monotonic() < end:
        time.sleep(0.01)
    assert not landing_v3._BUILDER["busy"], "landing_v3 background builder still running after 30 s"
    landing_v3.reset()


@pytest.fixture(autouse=True)
def card_layout_one(monkeypatch):
    """The member default is card layout 3 since 2026-12-04 (ui_v3.card_layout). The suites written against the earlier card keep
    running on it through the rollback switch; tests/test_ui_v3_card_layout3_browser.py covers layout 3 and the default itself."""
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "1")


@pytest.fixture(autouse=True)
def tour_off(monkeypatch):
    """tour-1220: the walkthrough (web/v3/tour.js, SCOUT_TOUR, default ON) opens once over the board on a new device. Every suite
    written before it runs with it off (the member bundle then holds no tour code, byte for byte the earlier bundle);
    tests/test_tour_1220.py and tests/test_tour_1220_browser.py cover the default itself."""
    monkeypatch.setenv("SCOUT_TOUR", "0")


@pytest.fixture(autouse=True)
def sports_question_off(monkeypatch):
    """my-sports-1223: "Pick your sports" (SCOUT_MY_SPORTS_ASK, default ON) stands once over the foot of the board on a first visit;
    tests/test_my_sports_1223_browser.py turns it on and covers it. The feature itself (SCOUT_MY_SPORTS) stays on everywhere."""
    monkeypatch.setenv("SCOUT_MY_SPORTS_ASK", "0")


@pytest.fixture
def old_card(monkeypatch):
    """The phone board's card and head before cards-1223 (SCOUT_CARDS_1223=0, the way back). Only the tests that measure that layout
    ask for it; tests/test_cards_1223_browser.py measures the new one, and every other suite runs on the default."""
    monkeypatch.setenv("SCOUT_CARDS_1223", "0")


def board_tools(p, shut=False):
    """On a phone the sort, app pills, Filters, Views and Refresh sit under the tools button (cards-1223): open it, or shut it again."""
    b = p.locator(".pg-board-tools")
    if b.count() and b.is_visible() and (b.get_attribute("aria-expanded") == "true") == shut:
        b.click()
