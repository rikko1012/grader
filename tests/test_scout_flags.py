"""scout_flags: the one list of default switches both Render services read at start.

- the values each service starts with are the ones it had before the list existed, for many starting environments;
- a switch may only be set on a service whose code reads it. The exceptions are named in UNREAD, each with its reason."""
import ast
import json
from functools import lru_cache
from pathlib import Path

import live_offer_controls
import scout_flags as sf
import server
from tests.test_audit13_site import H, site  # noqa: F401  (site = the shared fixture)

ROOT = Path(__file__).resolve().parents[1]

# From b2f81d9f2 (server.DEFAULT_ON, live_offer_controls.WEB); SCOUT_ROLE_WEEK joined 2026-12-22 (it was on in Render already).
WEB_START = """SCOUT_BOARD_H2H SCOUT_GENIE SCOUT_GENIE_AI SCOUT_SLIP_HEADER SCOUT_DRAFT_TERMS SCOUT_PUBLIC_RECORD SCOUT_PUBLIC_RECORD_SLIPS SCOUT_RECORD_RELIABILITY
SCOUT_RECORD_STATUS SCOUT_CLOSING_LINES SCOUT_ALERT_DEEPLINK SCOUT_POST_FILTER SCOUT_DELETE_ACCOUNT SCOUT_APPLE_LISTED SCOUT_APPLE_BACK SCOUT_APPLE_DIRECT SCOUT_BOOK_SLEEPER SCOUT_BOOK_DABBLE SCOUT_PICKEM_EXTRA SCOUT_BOOK_FANDUEL
SCOUT_BOOK_BETRIVERS SCOUT_MARKET_TOOLS SCOUT_BOOK_DRAFTKINGS SCOUT_BOOK_UNIBET_AU SCOUT_BOOK_BOVADA SCOUT_GENIE_PERSONA
SCOUT_ADMIN_COVERAGE SCOUT_WB_ONETIME SCOUT_DFS_SLEEPER SCOUT_DFS_DABBLE SCOUT_BOOK_SPLASH SCOUT_DFS_SPLASH SCOUT_BOOK_EPICK
SCOUT_DFS_EPICK SCOUT_BOOK_HOTSTREAK SCOUT_BOOK_KALSHI_PROPS SCOUT_DFS_KALSHI_PROPS SPORTS_KALSHI_FEED SCOUT_DFS_HOTSTREAK SCOUT_BOOK_THUNDERPICK SCOUT_PARITY_EDGE SCOUT_PARITY_EV_BAND
SCOUT_PARITY_HIT_SAMPLES SCOUT_PARITY_HIT_SORT SCOUT_PARITY_PLAYS SCOUT_PARITY_PREFS SCOUT_PARITY_REPORT SCOUT_LINE_HISTORY
SCOUT_PICKEM_EV SCOUT_SLIP_HEADER_V2 SCOUT_MARKET_EDGE SCOUT_LINE_MOVE_NOTES SCOUT_LINE_USUAL SCOUT_TWO_MAP_HISTORY SCOUT_CS2_UD_BALANCED SCOUT_CS2_QUOTE_PRIORITY SCOUT_CS2_UD_ACTIVE SCOUT_POTD SCOUT_TOOLS_NEW
SCOUT_SEO SCOUT_JEMALLOC SCOUT_JEMALLOC_REST SCOUT_AUTOBUILD_WARM SCOUT_REVIEW_ASK SCOUT_LANDING_MULTI SCOUT_LANDING_MULTI2 SCOUT_LANDING_MULTI3 CAL_TIER_1220
SCOUT_WB_POLISH SCOUT_WB_ALERTS SCOUT_NOTIFY SCOUT_ROLE_WEEK SCOUT_GRADE_EVERY SCOUT_SELECTION_PRICE SCOUT_GRADE_VALUE SCOUT_ENTRY_CHECK SCOUT_NBA_AGREE LOL_LPF3 NBA_ASSISTS_CAL2 SOCCER_GA_PRIOR TENNIS_POP_SHRINK TENNIS_THIN_LEAN_CAP SCOUT_GEN_ALL_SPORTS SCOUT_GEN_SOURCE_HOLDS SCOUT_AB_LETTERS_0101 SCOUT_GEN_BOARD_LETTERS SLIP_QUALITY_V2
SCOUT_AI_SHIELD SCOUT_HSTS SCOUT_SITE_WATCH SCOUT_SITE_WATCH_REPAIR SCOUT_ORDERLY_STOP SPORTS_PROJ_PERIOD_1227 SPORTS_PROJ_TD_1227""".split()
# 2026-12-22: the parts of SLIP_QUALITY_V2 each got their own switch; their code default was already on.
_i = WEB_START.index("SLIP_QUALITY_V2") + 1
WEB_START[_i:_i] = ["SLIP_DROP_C", "SLIP_SKIP_MARKETS", "SLIP_BOOK_CHECK", "SLIP_FILL_EMPTY", "SLIP_RANK_C1"]
WEB_RENDER = ["SCOUT_AUDIT1215_DOTAPLAT", "SCOUT_AUDIT1215_LOLCONFIRM", "SCOUT_AUDIT1215_POOLMATCH"]

# (service, switch) set where nothing reads it. Harmless today; a new one must not join without a reason.
UNREAD = {
    ("web", "NBA_ASSISTS_CAL2"): "only sports/ makes and shows NBA chances",
    ("web", "SOCCER_GA_PRIOR"): "only sports/ makes soccer forecasts",
    ("web", "TENNIS_POP_SHRINK"): "only sports/ makes tennis forecasts",
    ("web", "TENNIS_THIN_LEAN_CAP"): "only sports/ makes tennis forecasts",
    ("sports", "SCOUT_GRADE_EVERY"): "read there through grade_every.for_slips (sports/std_lines.py), not in a file of sports/",
}


def environments(names):
    bases = [{}, {"RENDER": "true"}, {"RENDER": " TRUE "}, {"RENDER": "false"}, {"RENDER": "1"}]
    yield from bases
    for b in bases[:2]:
        for k in names:
            for v in ("0", "", "off", "1"):
                yield {**b, k: v}
    for b in bases:
        yield {**b, **dict.fromkeys(names, "0")}


def test_web_starts_with_the_values_it_had_before_the_list():
    assert list(server.DEFAULT_ON) == WEB_START
    for env in environments(WEB_START + WEB_RENDER):
        on_render = env.get("RENDER", "").strip().lower() == "true"
        want = {**dict.fromkeys(WEB_START + (WEB_RENDER if on_render else []), "1"), **env}
        got = dict(env)
        live_offer_controls.start_render(got)               # server.py runs this before the CS2 modules load
        server.apply_default_flags(got)
        assert got == want, env


def test_owner_switches_are_never_set_and_shown_off_until_exactly_1():
    """SCOUT_APPLE_TESTERS lets purchases of Apple's test store in: only the owner turns it on, in Render."""
    assert [s.name for s in sf.OWNER_ONLY] == ["SCOUT_APPLE_TESTERS", "SCOUT_KALSHI_STD_1230", "SCOUT_KALSHI_NEWEST_1230", "SPORTS_KALSHI_FEED_GRADES"]
    for s in sf.OWNER_ONLY:
        assert s.what.endswith(".") and s.used_by and s.name not in sf.names() and s.name not in server.DEFAULT_ON
        for base in ({}, {"RENDER": "true"}):
            for service in sf.PROCESSES:
                env = dict(base)
                sf.apply(service, env)
                assert s.name not in env
        for service in sf.PROCESSES:
            for value, on in ((None, False), ("", False), ("0", False), ("true", False), ("on", False), ("1 ", False), ("1", True)):
                shown = {r["name"]: r["on"] for r in sf.effective(service, {} if value is None else {s.name: value})["switches"]}
                assert shown.get(s.name) == (on if service in s.used_by else None), (service, value)
        for service in s.used_by:                           # and it is read there, by its name
            assert any(s.name in texts(p) for d in ("*.py", "sports/*.py") for p in ROOT.glob(d) if service in services_of(p.relative_to(ROOT).as_posix())), s.name


def test_rows_are_complete_and_named_once():
    assert len(set(sf.names())) == len(sf.SWITCHES)
    for s in sf.SWITCHES:
        assert s.used_by and set(s.used_by) <= set(sf.PROCESSES) and s.when in (sf.START, sf.RENDER) and s.value == {"SCOUT_TENNIS_SIDES": "c6"}.get(s.name, "1")
        assert s.what.endswith(".") and "\n" not in s.what, s.name


def test_the_list_imports_only_the_standard_library():
    tree = ast.parse((ROOT / "scout_flags" / "__init__.py").read_text(encoding="utf-8"))
    mods = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | {
        n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert mods == {"os", "typing"}


# ---------------------------------------------------------------------------------------------- who reads a switch
SKIP = {"tests", "research", "scripts", "scout_flags", "node_modules", "docs", "scraper_repair"}
# Files that only name a switch while reporting on it, not to act on it.
REPORT_ONLY = {"live_offer_controls.py"}


def services_of(rel):
    """sports/ runs on the sports service, except the two files cs2-scout imports from it (test_isolation_server.py); root modules
    and lol/ run on cs2-scout; the shared packages (gradecore/ ...) run on both."""
    if rel == "sports/authtoken.py":
        return ("web", "sports")
    if rel == "sports/gateway.py":
        return ("web",)
    if rel.startswith("sports/"):
        return ("sports",)
    return ("web",) if "/" not in rel or rel.startswith("lol/") else ("web", "sports")


def texts(path):
    """Every whole string a source file holds, docstrings excluded."""
    if path.suffix == ".json":
        out, todo = set(), [json.loads(path.read_text(encoding="utf-8"))]
        while todo:
            x = todo.pop()
            if isinstance(x, str):
                out.add(x)
            elif isinstance(x, (list, dict)):
                todo.extend(x.values() if isinstance(x, dict) else x)
        return out
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    docs = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}
    return {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs}


@lru_cache(maxsize=1)
def readers():
    found = {}
    names = set(sf.names())
    for path in [*ROOT.rglob("*.py"), ROOT / "book_providers.json"]:
        rel = path.relative_to(ROOT)
        if SKIP & set(rel.parts[:-1]) or any(p.startswith(".") for p in rel.parts) or rel.as_posix() in REPORT_ONLY:
            continue
        for name in names & texts(path):
            for service in services_of(rel.as_posix()):
                found.setdefault((service, name), set()).add(rel.as_posix())
    return found


def test_no_switch_is_set_on_a_service_that_never_reads_it():
    found = readers()
    unread = {(service, s.name) for s in sf.SWITCHES for service in s.used_by if (service, s.name) not in found}
    new, gone = unread - set(UNREAD), set(UNREAD) - unread
    assert not new, "set on a service that never reads it: " + ", ".join(f"{n} on {p}" for p, n in sorted(new))
    assert not gone, "read or removed now, take it out of UNREAD: " + ", ".join(f"{n} on {p}" for p, n in sorted(gone))


# Read by a service that does not set it: there the reader's own default applies.
ELSEWHERE = {
    ("sports", "TENNIS_POP_SHRINK"): "off unless set, so the row for cs2-scout does nothing",
    ("sports", "SCOUT_MARKET_TOOLS"): "off unless set: the sports market-tools file and route stay off; no page asks for them",
    ("sports", "SCOUT_LINE_USUAL"): "on unless 0",
    ("sports", "SCOUT_LINE_MOVE_NOTES"): "on unless 0",
    ("sports", "SCOUT_HSTS"): "off unless set: the sports address answers without the https-only header",
    ("web", "SOCCER_FM_LINK_1203"): "on unless 0",
    ("web", "SPORTS_DISK_ROOM_1222"): "does nothing there: the trial journal limit only follows a disk named by SPORTS_DATA_DIR",
}


def test_every_reader_without_the_default_is_known():
    found = readers()
    missing = {(service, s.name) for s in sf.SWITCHES for service in sf.PROCESSES
               if service not in s.used_by and (service, s.name) in found}
    assert missing == set(ELSEWHERE), {k: sorted(found[k]) for k in missing ^ set(ELSEWHERE) if k in found}


def test_admin_switches_read_needs_the_token_and_never_prints_a_value(site, monkeypatch):  # noqa: F811
    monkeypatch.setattr(server, "ADMIN_TOKEN", "a" * 30)
    monkeypatch.setenv("SCOUT_POTD", "secret-looking-text")
    monkeypatch.setenv("SCOUT_SEO", "1")

    def read(headers):
        h = H("/admin/switches.json", headers=headers)
        h.do_GET()
        return h
    for headers in ({}, {"X-Admin-Token": "b" * 30}):
        assert read(headers).code in (403, 404)
    h = read({"X-Admin-Token": "a" * 30})
    on = {s["name"]: s["on"] for s in h.body()["switches"]}
    assert h.code == 200 and h.body()["service"] == "web" and on["SCOUT_SEO"] is True and on["SCOUT_POTD"] is False
    owners = {"SCOUT_APPLE_TESTERS", "SCOUT_KALSHI_STD_1230", "SCOUT_KALSHI_NEWEST_1230"}
    assert set(on) == set(sf.names("web")) | owners and not any(on[k] for k in owners) and "secret-looking-text" not in str(h.body()) and "a" * 30 not in str(h.body())
