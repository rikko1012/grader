"""The multi-sport landing, second pass (landing_multi2.py, SCOUT_LANDING_MULTI2; owner 2026-12-12: "Upgrade/ Update the landing
page with the new additions we added and the new look").

- the switch "0" or unset, the clock before this pass's own played_by, or a build that fails: the 2026-12-10 page
  (landing_multi.py), byte for byte - never the page before it. On by default in the running server (server.DEFAULT_ON);
  landing_v3.page() changes over at played_by by itself;
- a new sport board (CBB, CFB, NHL, Valorant, CoD) is named only while its member tab switch is on, as lines and results at the
  line with a model estimate where the model has one - never as graded, never with a letter;
- Dota 2 kills are named as graded only while the owner's Dota letters switch is set; soccer and tennis as the board grades them;
- every prop name is tied to a code list; counts are computed; copy keeps the landing's word rules;
- the saved examples are dated, labelled, trimmed and shown only after every game in them has been played;
- the 13 device pictures are the checked ones (hash-pinned after being read at full size);
- one self-contained response, no board read.
No network: fixture reviews only."""
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone

import pytest

import landing_multi
import landing_multi2
import landing_v3
import server
from tests.test_landing_multi import AFTER, NEVER, _consts, _flags, visible
from tests.test_landing_v3 import JOIN, board, seed, srv, wait_builder  # noqa: F401
from tests.test_landing_words import hits, inline_js, strip_js_comments, words

ROOT = landing_v3.ROOT
DOC = json.loads(landing_multi2.DATA.read_text(encoding="utf-8"))
BY = landing_multi._ts(DOC["played_by"])
AFTER2 = BY + timedelta(hours=1)
STAGE_A = landing_multi._ts(DOC["stage_a"])          # the page serves from here without the NFL set; BY = the NFL set joins
SWITCHES = [f"SCOUT_NEWSPORT_MEMBER_{s.upper()}" for s in ("wnba", "cbb", "cfb", "mlb", "nhl", "valorant", "cod")]
DOTA_ENVS = ("SCOUT_DOTA_ENABLED", "SCOUT_DOTA_GRADES_OWNER_ON", "SCOUT_DOTA_GRADES_PROMOTED", "SCOUT_DOTA_FORECAST_SHOW")
NEW2 = 'class="hx-page pro multi multi2"'
OLD = 'class="hx-page pro multi"'


@pytest.fixture
def page(srv, monkeypatch):
    """The running server's landing switches (server.DEFAULT_ON), soccer and tennis on, no new sport board, no Dota 2, and the
    clock one hour after this pass's played_by. Tests move the clock and the switches from here."""
    monkeypatch.setenv("SCOUT_LANDING_STORY", "1")
    for k in ("SCOUT_LANDING_FEATURES", "SCOUT_LANDING_HERO", "SCOUT_LANDING_PRO", "SCOUT_LANDING_AD", "SCOUT_LANDING_MULTI",
              "SCOUT_LANDING_MULTI2", *DOTA_ENVS, *SWITCHES):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SCOUT_SOCCER_ENABLED", "1")
    monkeypatch.setenv("SCOUT_TENNIS_ENABLED", "1")
    _flags(monkeypatch)
    monkeypatch.setattr(landing_multi, "_now", lambda: AFTER2)
    seed(srv, monkeypatch, board())
    landing_v3.reset()
    yield srv
    wait_builder()
    landing_v3.reset()


def build(srv):
    return landing_v3.build(srv, JOIN, fetch=False)


def text(srv):
    landing_v3.reset()
    return build(srv).decode("utf-8")


def at(monkeypatch, when):
    monkeypatch.setattr(landing_multi, "_now", lambda: when)
    landing_v3.reset()


# ------------------------------------------------------------------------------------------------------------------ the switch

def test_default_on_for_the_running_server_and_render_zero_wins():
    assert "SCOUT_LANDING_MULTI2" in server.DEFAULT_ON and landing_multi2.FLAG == "SCOUT_LANDING_MULTI2"
    env = {"SCOUT_LANDING_MULTI2": "0"}
    server.apply_default_flags(env)
    assert env["SCOUT_LANDING_MULTI2"] == "0"                       # Render "0" wins


def test_the_first_pass_tests_run_before_this_pass_may_serve():
    # tests/test_landing_multi*.py copy every SCOUT_LANDING_ default (this switch included) and hold landing_multi._now at their
    # own date: that date is before this pass's played_by, so those suites keep testing the 2026-12-10 page whatever the wall clock
    assert AFTER < STAGE_A < BY and not landing_multi2.ready(AFTER) and datetime(2026, 12, 12, tzinfo=timezone.utc) < STAGE_A


def test_off_unset_or_not_yet_played_serves_the_first_pass_byte_for_byte(page, monkeypatch):
    new = build(page)
    assert NEW2.encode() in new and landing_v3.multi2_enabled()
    monkeypatch.delenv("SCOUT_LANDING_MULTI2")
    landing_v3.reset()
    old = build(page)                                               # the 2026-12-10 page: this pass's switch unset
    assert OLD.encode() in old and b"multi2" not in old and old != new and not landing_v3.multi2_enabled()
    for off in ("0", "", "off"):
        monkeypatch.setenv("SCOUT_LANDING_MULTI2", off)
        landing_v3.reset()
        assert build(page) == old, off
    monkeypatch.setenv("SCOUT_LANDING_MULTI2", "1")
    # before every game in this pass's examples and pictures has been played: still the 2026-12-10 page, to the byte
    for when in (AFTER, STAGE_A - timedelta(seconds=1)):
        at(monkeypatch, when)
        assert build(page) == old, when
    at(monkeypatch, BY)
    assert build(page) == new
    # the first pass's own switch off: the page before it, never this one
    monkeypatch.setenv("SCOUT_LANDING_MULTI", "0")
    landing_v3.reset()
    prior = build(page)
    assert b"body.multi" not in prior and b'class="hx-page pro"' in prior
    monkeypatch.setenv("SCOUT_LANDING_MULTI", "1")
    # a missing or unreadable examples file, or a build that fails: the 2026-12-10 page
    monkeypatch.setattr(landing_multi2, "build", lambda *a, **k: 1 / 0)
    landing_v3.reset()
    assert build(page) == old
    monkeypatch.undo()


def test_missing_examples_file_keeps_the_first_pass(page, monkeypatch, tmp_path):
    monkeypatch.delenv("SCOUT_LANDING_MULTI2")
    landing_v3.reset()
    old = build(page)
    monkeypatch.setenv("SCOUT_LANDING_MULTI2", "1")
    for body in (None, "{not json", json.dumps({**DOC, "played_by": ""}), json.dumps({**DOC, "stage_a": "x"}), json.dumps({**DOC, "sets": {}})):
        f = tmp_path / "x.json"
        if body is None:
            f = tmp_path / "missing.json"
        else:
            f.write_text(body, encoding="utf-8")
        monkeypatch.setattr(landing_multi2, "DATA", f)
        landing_multi2._CACHE.clear()
        landing_v3.reset()
        assert not landing_multi2.ready() and build(page) == old, body
    landing_multi2._CACHE.clear()


def test_request_path_changes_over_at_played_by_without_a_restart(page, monkeypatch):
    monkeypatch.setattr(landing_multi, "_now", lambda: STAGE_A - timedelta(seconds=1))
    landing_v3.reset()
    a = landing_v3.page(page, JOIN)
    wait_builder()
    assert landing_v3.page(page, JOIN) is a and OLD.encode() in a and b"multi2" not in a
    monkeypatch.setattr(landing_multi, "_now", lambda: STAGE_A)     # the clock passes stage_a: no reset(), no deploy
    mid = landing_v3.page(page, JOIN)
    wait_builder()
    assert mid is not a and NEW2.encode() in mid and b'id="mb-p-nfl"' not in mid and landing_v3.page(page, JOIN) is mid
    monkeypatch.setattr(landing_multi, "_now", lambda: BY)          # the clock passes played_by: the NFL set joins by itself
    b = landing_v3.page(page, JOIN)
    wait_builder()
    assert b is not a and b is not mid and NEW2.encode() in b and b'id="mb-p-nfl"' in b
    assert landing_v3.page(page, JOIN) is b                         # then one bytes object again: one gzip, one ETag
    # and it follows the member switches of the new sport boards and the Dota 2 letters switch
    monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_NHL", "1")
    c = landing_v3.page(page, JOIN)
    wait_builder()
    assert c is not b and b'id="sp-p-nhl"' in c and b'id="sp-p-nhl"' not in b


# ------------------------------------------------------------------------------------------------------------------ what it names

def test_a_new_sport_board_is_named_only_while_its_member_switch_is_on_and_never_as_graded(page, monkeypatch):
    s = text(page)
    t = visible(s)
    assert landing_multi2.sports(landing_v3.sports_on()) == ["nba", "nfl", "cs2", "lol", "soccer", "tennis"]
    for word in ("CBB", "College", "NHL", "Valorant", "Call of Duty", "CoD", "WNBA", "MLB", "More boards"):
        assert word not in t, word
    assert 'id="q11"' not in s and "<li><b>6</b><em>Sports and esports</em></li>" in s
    n0 = landing_multi2.prop_count(["nba", "nfl", "cs2", "lol", "soccer", "tennis"])
    assert f"<li><b>{n0}</b><em>Prop types</em></li>" in s
    # switches the page has no copy for (WNBA, MLB) never name a sport; one that is on names exactly that board
    monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_WNBA", "1")
    monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_MLB", "1")
    monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_NHL", "1")
    monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_CFB", "true")        # the member switch reads exactly "1": anything else is off
    assert landing_multi2.new_sports() == ["nhl"]
    s = text(page)
    t = visible(s)
    assert "WNBA" not in t and "MLB" not in t and "CFB" not in t and "College" not in t
    assert "NHL shows lines and results at the line, with a model estimate where the model has one, never a letter grade." in t
    assert "<li><b>7</b><em>Sports and esports</em></li>" in s
    assert f"<li><b>{n0 + len(landing_multi2.PROPS['nhl']['more'])}</b><em>Prop types</em></li>" in s
    for k in landing_multi2.NEW:
        monkeypatch.setenv(f"SCOUT_NEWSPORT_MEMBER_{k.upper()}", "1")
    s = text(page)
    t = visible(s)
    sp = landing_multi2.sports(landing_v3.sports_on())
    assert sp == ["nba", "nfl", "cs2", "lol", "soccer", "tennis", "cbb", "cfb", "nhl", "valorant", "cod"]
    assert "CBB, CFB, NHL, Valorant and CoD show lines and results at the line, with a model estimate where the model has one, never a letter grade." in t
    assert "What do the CBB, CFB, NHL, Valorant and CoD boards show?" in t and "These boards carry no letter grade." in t
    assert "NBA, NFL, CS2 and 8 more sports" in t
    for k in landing_multi2.NEW:
        assert not landing_multi2.PROPS[k]["graded"] and landing_multi2.PROPS[k]["more"]
        panel = re.search(rf'<div class="sp-panel" role="tabpanel" id="sp-p-{k}".*?</div></div>', s, re.S).group(0)
        low = visible(panel).lower()
        assert "graded" not in low and "letter" not in low and "lean" not in low and "grades" not in low, k
        assert "On the board: lines and results at the line, with a model estimate where the model has one" in visible(panel), k
        got = re.findall(r"<li>([^<]+)</li>", panel.split('<div class="sp-side">')[0])
        assert got == list(landing_multi2.PROPS[k]["more"]), k
    # a new sport board is never among the sports the page says are graded, and has no saved example rows
    cover = re.search(r"Grades cover ([^.]+)\.", t).group(1)
    assert cover == "NBA, NFL, CS2, League of Legends, soccer and tennis"
    assert set(DOC["sets"]) == {"nba", "nfl", "cs2"}
    body = re.sub(r"(?s)<(script|style)\b.*?</\1>", " ", s)
    for node in re.findall(r">([^<>]+)<", body):                    # no single piece of text puts a new board beside "graded" / a letter
        if re.search(r"(?i)\b(cbb|cfb|nhl|valorant|cod|college (basketball|football)|call of duty)\b", node):
            assert not re.search(r"(?i)\bgraded?\b|\bgrades\b|letter grade or lean", node) or "never a letter grade" in node or "carry no letter grade" in node, node


def test_new_sport_switch_names_are_the_member_tab_switches():
    ns = _consts("workspace_newsports.py", "NEW_SPORTS", "LABEL", "ESPORTS", "SWITCH_PREFIX")
    assert set(landing_multi2.NEW) <= set(ns.NEW_SPORTS) and ns.SWITCH_PREFIX == "SCOUT_NEWSPORT_MEMBER_"
    assert all(landing_multi2.LABEL[k] == ns.LABEL[k] for k in landing_multi2.NEW)
    assert set(ns.ESPORTS) <= set(landing_multi2.ESPORTS)
    src = (ROOT / "landing_multi2.py").read_text(encoding="utf-8")
    assert "ns.enabled()" in src                                    # the member module's own reader, not a second copy of the rule
    assert not any(k in server.DEFAULT_ON for k in SWITCHES)        # the boards are owner switches, never defaults


def test_dota_kills_are_graded_only_while_the_member_board_publishes_letters(page, monkeypatch):
    dota_policy = _consts("gradecore/dota_policy.py", "OWNER_ENV", "PROMOTE_ENV")     # read from source: nothing here imports gradecore
    assert (dota_policy.OWNER_ENV, dota_policy.PROMOTE_ENV) == ("SCOUT_DOTA_GRADES_OWNER_ON", "SCOUT_DOTA_GRADES_PROMOTED")
    assert landing_multi2.DOTA_OWNER_ENV == dota_policy.OWNER_ENV
    assert "gradecore" not in re.sub(r'(?s)""".*?"""|#[^\n]*', "", (ROOT / "landing_multi2.py").read_text(encoding="utf-8"))
    assert "Dota" not in visible(text(page))                        # the Dota 2 tab off: not named
    monkeypatch.setenv("SCOUT_DOTA_ENABLED", "1")
    s = text(page)
    assert not landing_multi2.dota_letters()
    assert "Grades cover NBA, NFL, CS2, League of Legends, soccer and tennis. Dota 2 shows each app’s line with player history." in s
    panel = re.search(r'<div class="sp-panel" role="tabpanel" id="sp-p-dota".*?</div></div>', s, re.S).group(0)
    assert "Graded" not in panel and "letter" not in panel
    # the promotion switch alone also needs a passing release look the landing cannot see: it never makes the page say "graded"
    monkeypatch.setenv(dota_policy.PROMOTE_ENV, "cohort-1")
    assert not landing_multi2.dota_letters() and "Dota 2 shows each app’s line with player history." in text(page)
    monkeypatch.delenv(dota_policy.PROMOTE_ENV)
    for env in (dota_policy.OWNER_ENV,):
        monkeypatch.setenv(env, "dota-x1")
        assert landing_multi2.dota_letters()
        s = text(page)
        assert "Grades cover NBA, NFL, CS2, League of Legends, soccer, tennis and Dota 2." in s and "Dota 2 shows each app" not in s
        panel = re.search(r'<div class="sp-panel" role="tabpanel" id="sp-p-dota".*?</div></div>', s, re.S).group(0)
        assert "Graded: side, model estimate, letter grade or Lean" in panel and "<li>Kills</li>" in panel
        assert "Maps 1–2 kills with a letter grade or Lean" in panel
        monkeypatch.setenv("SCOUT_DOTA_FORECAST_SHOW", "0")         # the forecasts hidden: no letters either
        assert not landing_multi2.dota_letters() and "Dota 2 shows each app’s line with player history." in text(page)
        monkeypatch.delenv("SCOUT_DOTA_FORECAST_SHOW")
        monkeypatch.delenv(env)
    assert landing_multi2.DOTA_GRADED["graded"] == ("Kills",)
    assert set(landing_multi2.DOTA_GRADED["graded"] + landing_multi2.DOTA_GRADED["more"]) == set(landing_multi.PROPS["dota"]["more"])


def test_every_prop_printed_exists_in_the_code_lists(page, monkeypatch):
    markets = _consts("sports/markets.py", "MARKETS")
    expansion = _consts("sports/expansion_offers.py", "PP_MARKETS")
    offers = (ROOT / "sports" / "new_sports" / "offers.py").read_text(encoding="utf-8")
    P = landing_multi2.PROPS
    for k in ("nba", "nfl", "cs2", "lol"):
        assert P[k] is landing_multi.PROPS[k]                       # tied to the code lists by tests/test_landing_multi.py
    for k in ("soccer", "tennis"):
        names = list(P[k]["graded"]) + list(P[k]["more"])
        assert set(names) <= set(expansion.PP_MARKETS[k]) and len(set(names)) == len(names) and P[k]["graded"], k
    ball = {v["label"] for v in markets.MARKETS["basketball"].values()}
    foot = {v["label"] for v in markets.MARKETS["football"].values()}
    assert set(P["cbb"]["more"]) <= ball
    cfb_own = set(P["cfb"]["more"]) - foot
    block = lambda k: re.search(rf"'{k}':\{{(.*?)\}}", offers, re.S).group(1)   # noqa: E731
    assert cfb_own and all(f"'{m}':" in block("cfb") for m in cfb_own)
    for k in ("nhl", "valorant", "cod"):
        assert all(f"'{m}':" in block(k) for m in P[k]["more"]), k
    assert set(landing_multi2.SPORT_COPY) >= set(P) == set(landing_multi2.LONG) == set(landing_multi2.LABEL) == set(landing_multi2.ORDER)
    # the page prints exactly those names, per sport, and the count is their sum
    monkeypatch.setenv("SCOUT_DOTA_ENABLED", "1")
    for k in landing_multi2.NEW:
        monkeypatch.setenv(f"SCOUT_NEWSPORT_MEMBER_{k.upper()}", "1")
    s = text(page)
    sp = landing_multi2.sports(landing_v3.sports_on())
    assert sp == list(landing_multi2.ORDER)
    for k in sp:
        panel = re.search(rf'<div class="sp-panel" role="tabpanel" id="sp-p-{k}".*?</div></div>', s, re.S).group(0)
        got = [m.replace("&#x27;", "'") for m in re.findall(r"<li>([^<]+)</li>", panel.split('<div class="sp-side">')[0])]
        assert got == list(P[k]["graded"]) + list(P[k]["more"]), k
        assert ("Graded: side, model estimate, letter grade or Lean" in panel) == bool(P[k]["graded"]), k
    n = sum(len(P[k]["graded"]) + len(P[k]["more"]) for k in sp)
    assert f"<li><b>{n}</b><em>Prop types</em></li>" in s and f"{n} prop types across {len(sp)} sports and esports" in s
    assert f"<li><b>{len(sp)}</b><em>Sports and esports</em></li>" in s


def test_copy_keeps_the_landing_word_rules(page, monkeypatch):
    monkeypatch.setenv("SCOUT_DOTA_ENABLED", "1")
    monkeypatch.setenv("SCOUT_DOTA_GRADES_OWNER_ON", "dota-x1")
    monkeypatch.setenv("LANDING_PUBLIC_URL", "https://grader.example")
    for k in landing_multi2.NEW:
        monkeypatch.setenv(f"SCOUT_NEWSPORT_MEMBER_{k.upper()}", "1")
    raw = build_fresh(page)
    s = raw.decode("utf-8")
    w = words(raw)
    assert hits(w) == [], hits(w)
    assert not NEVER.search(w), NEVER.search(w)
    js = strip_js_comments(inline_js(raw))
    assert hits(js) == []
    low = w.lower()
    for bad in ("sure thing", "most accurate", "lock of", "discord", "research estimate", "no forecast", "pending", "updating", "building",
                "every line gets a letter", "lines loaded", "members have won", "win rate"):
        assert bad not in low, bad
    assert not re.search(r"(?i)dec(ember)? 1[01], 2026", w)        # no date of the first pass's screens or examples is left
    assert "last 5, 10 and 20 at the exact line" in w and "letter grade or Lean" in w
    assert w.count("A model estimate is a chance, not a promise.") >= 3
    assert "Real member screens, saved Dec 12, 2026. Not current picks." in w
    for skip in landing_multi.LANDING_SKIP:                         # one sportsbook is never named on a landing page
        assert skip not in low
    assert "Open in Underdog" in w and "Open in PrizePicks" not in w   # only the link seen on a live member card is claimed
    assert "{{" not in s and "<!--if:" not in s
    src = strip_js_comments((ROOT / "web/v3/landing-multi2.js").read_text(encoding="utf-8"))
    assert hits(src) == [] and "fetch(" not in src and "localStorage" not in src and "XMLHttpRequest" not in src


def build_fresh(srv):
    landing_v3.reset()
    return build(srv)


# ------------------------------------------------------------------------------------------------------------------ saved examples

ROW_KEYS = {"sport", "match", "lock", "name", "team", "opp", "role", "stat", "per", "app", "line", "side", "p", "g", "proj", "hist", "lines",
            "edge", "games", "tabs"}


def test_saved_examples_are_trimmed_dated_and_played(page):
    raw = json.dumps(DOC["sets"]).lower()
    for word in ("units", "stake", "hold", "price", "payout", "member", "actual", "polymarket", "bovada", "hard rock", "kalshi", "odds"):
        assert word not in raw, word
    labels = {"prizepicks": "PrizePicks", "underdog": "Underdog", "fanduel": "FanDuel", "betrivers": "BetRivers", "unibet_au": "Unibet (AU)",
              "draftkings": "DraftKings", "sleeper": "Sleeper", "dabble": "Dabble", "splash": "Splash", "epick": "EPICK", "hotstreak": "HotStreak"}
    locks = []
    for sp, st in DOC["sets"].items():
        assert st["date"] == "Dec 12, 2026" and 3 <= len(st["rows"]) <= 7 and len({r["name"] for r in st["rows"]}) == len(st["rows"])
        assert len({r["match"] for r in st["rows"]}) == 1 and st["match"] == st["rows"][0]["match"]     # one game per sport
        assert all(labels[c["app"]] == c["label"] and c["n"] > 0 for c in st["chips"])
        for r in st["rows"]:
            assert set(r) <= ROW_KEYS and r["sport"] == sp, (r["name"], set(r) - ROW_KEYS)
            locks.append(landing_multi._ts(r["lock"]))
            assert r["side"] in ("over", "under") and 50 <= r["p"] < 100 and r["app"] in ("prizepicks", "underdog")
            assert r["g"] in ("A+", "A", "A-", "B+", "B", "B-", "C+", "C", "C-", "Lean") and r["proj"] is not None
            assert all(labels[x["app"]] == x["label"] for x in r["lines"]) and any(x["app"] == r["app"] and x["line"] == r["line"] for x in r["lines"])
            assert set(r["hist"]) <= {"l5", "l10", "l20", "h2h", "szn"} and all(h["over"] + h["under"] + h.get("push", 0) == h["n"] for h in r["hist"].values())
    # played: every game in the rows and in the pictures starts at least five hours before the page may show them
    locks.append(landing_multi._ts(DOC["screens"]["lock"]))
    assert BY - max(locks) >= timedelta(hours=5) and max(locks) == landing_multi._ts(DOC["screens"]["lock"])
    for sp, st in DOC["sets"].items():                              # each set joins five hours or more after its own game starts
        assert landing_multi._ts(st["played_by"]) - max(landing_multi._ts(r["lock"]) for r in st["rows"]) >= timedelta(hours=5), sp
    assert landing_multi._ts(DOC["screens"]["saved_at"]) < min(locks) and DOC["screens"]["date"] == "Dec 12, 2026"
    assert not landing_multi2.ready(STAGE_A - timedelta(seconds=1)) or not landing_multi2.flag_on()
    s = text(page)
    t = visible(s)
    for sp, st in DOC["sets"].items():
        assert t.count(f"Saved example rows from the member board, {st['date']}. Not current lines.") == 3
        for r in st["rows"]:
            assert r["name"] in t and f"{r['p']}%" in t
    assert t.count("Not current lines") + t.count("Not a current line") + t.count("Not current picks") >= 6 and "SAVED EXAMPLE" in t.upper()
    shown = visible(s[s.index('id="board"'):s.index('id="tools"')])   # the saved examples: board, card, lines, slip
    assert not re.search(r"(?i)\b(won|win|wins|lost|cashed|hit|final|settled|paid)\b", shown)   # an example's outcome is never printed


def test_board_window_rows_are_the_saved_rows(page, monkeypatch):
    s = text(page)
    strip = re.search(r'<div class="mb-tabs b2-tabs"[^>]*>(.*?)</div>', s, re.S).group(1)
    assert re.findall(r'<span class="b2-g" aria-hidden="true">(\w+)</span>|data-sp="(\w+)"', strip) == [("Esports", ""), ("", "cs2"), ("Sports", ""), ("", "nba"), ("", "nfl")]
    assert 'id="mb-t-nba" aria-controls="mb-p-nba" aria-selected="true"' in s          # NBA is the open board
    for sp, st in DOC["sets"].items():
        panel = s[s.index(f'id="mb-p-{sp}"'):]
        panel = panel[:panel.index('<p class="mb-cap">')]
        rows = re.findall(r'<li class="b2-r">(.*?)</li>', panel, re.S)
        assert len(rows) == len(st["rows"])
        for r, got in zip(st["rows"], rows):
            v = visible(got)
            assert r["name"] in v and r["stat"] in v and f"{r['p']}%" in v and ("Over" if r["side"] == "over" else "Under") in v
            assert f'<i class="mg {landing_multi._gcls(r["g"])}">' in got
            assert ("Lean" in v) == (r["g"] == "Lean")              # a Lean stays a Lean, a letter stays a letter
            for w, lab in (("l5", "L5"), ("l10", "L10"), ("l20", "L20"), ("h2h", "H2H"), ("szn", "SZN")):
                h = (r["hist"].get(w) or {})
                cell = re.search(rf'<span class="b2-c" data-l="{lab}">(.*?)</span>', got).group(1)
                assert (f'<b>{h[r["side"]]}</b>/{h["n"]}' in cell) if h.get("n") else ("—" in cell), (r["name"], w)
            assert (f'<b>{r.get("edge")}</b><small>pts</small>' in got) == bool(r.get("edge")) and ("pts" in visible(got)) == bool(r.get("edge"))
        # the app chips: only apps and sportsbooks that are on, each with the saved count
        chips = re.findall(r'<li title="([^"]+)"><b>(\w+)</b>([\d,]+)</li>', panel)
        on = dict(landing_multi.apps() + landing_multi.books())
        assert [c[0] for c in chips] == [on[c["app"]] for c in st["chips"] if c["app"] in on] and chips
    # a switched-off app or sportsbook leaves the chips and the compare cells
    monkeypatch.setenv("SCOUT_BOOK_FANDUEL", "0")
    monkeypatch.setenv("SCOUT_DFS_SLEEPER", "0")
    monkeypatch.setenv("SCOUT_BOOK_SLEEPER", "0")
    t = visible(text(page))
    assert "FanDuel" not in t and "Sleeper" not in t and 'title="FanDuel"' not in text(page)


def test_card_demo_is_the_pictured_card_and_its_bars_match_the_counts(page):
    s = text(page)
    pick = DOC["screens"]["card"]
    row = next(r for r in DOC["sets"][pick["sport"]]["rows"] if r["name"] == pick["name"])
    assert f'<b>{pick["name"]}</b>' in s[s.index('class="mc c2"'):][:400]
    assert row["g"] != "Lean" and len(row["games"]) == 20
    bars = re.findall(r'<li class="(on|off|pu)" style="--h:([\d.]+);--i:(\d+)"><b>([\d.]+)</b><i></i><small>([^<]+)</small></li>', s)
    assert [float(b[3]) for b in bars] == [float(v) for _d, v in row["games"]] and [b[4] for b in bars] == [d for d, _v in row["games"]]
    over = row["side"] == "over"
    for cls, _h, _i, v, _d in bars:
        v = float(v)
        assert cls == ("pu" if v == row["line"] else "on" if (v > row["line"]) == over else "off")
    wins = re.findall(r'<button type="button" class="c2-w( on)?" aria-pressed="(true|false)" data-k="(\d+)" data-n="(\d+)" data-w="(\d+)">L(\d+)</button>', s)
    assert [w[4] for w in wins] == ["5", "10", "20"] and [w[0] for w in wins] == ["", " on", ""]
    for _on, _p, k, n, w, _l in wins:                               # each button's count = the board's own cell = the bars it shows
        h = row["hist"][f"l{w}"]
        assert (int(k), int(n)) == (h[row["side"]], h["n"]) and int(n) == int(w)
        assert sum(1 for b in bars[-int(w):] if b[0] == "on") == int(k), w
    k10 = row["hist"]["l10"][row["side"]]
    assert f'<b id="mc-say">{k10} of 10</b>' in s and 'class="c2-bars w10"' in s
    card = s[s.index('class="mc c2"'):s.index("</article><!--", s.index('class="mc c2"')) if "</article><!--" in s else None]
    assert f'data-count="{row["p"]}"' in s and "Saved example from the member board, Dec 12, 2026. Not a current line." in visible(s)
    assert "Grader’s side" in card and "Model estimate" in card and "Selected line" in card


# ------------------------------------------------------------------------------------------------------------------ the response

def test_one_self_contained_page(page, monkeypatch):
    monkeypatch.setenv("SCOUT_DOTA_ENABLED", "1")
    for k in landing_multi2.NEW:
        monkeypatch.setenv(f"SCOUT_NEWSPORT_MEMBER_{k.upper()}", "1")
    raw = build_fresh(page)
    s = raw.decode("utf-8")
    ids = re.findall(r'\sid="([^"]+)"', s)
    assert len(ids) == len(set(ids)), [i for i in set(ids) if ids.count(i) > 1]
    for a in re.findall(r'href="#([^"]+)"', s):
        assert a in ids, a
    for a in re.findall(r'aria-(?:controls|labelledby)="([^"]+)"', s):
        assert all(x in ids for x in a.split()), a
    for href in re.findall(r'<a class="btn[^"]*" href="([^"]+)"', s):
        assert href == JOIN.replace("&", "&amp;")                   # every Join button: the Monthly checkout
    assert s.count('<a class="btn') >= 5 and 'class="dock"' in s and '<ul class="pk"' in s
    srcs = re.findall(r'<img[^>]*src="([^"]+)"', s)
    assert srcs == ["/landing/multi2-laptop.webp", "/landing/multi2-tablet.webp", "/landing/multi2-tour-bar.webp", "/landing/multi2-tour-nba.webp",
                    "/landing/multi2-tour-nav.webp"]
    assert "/landing/multi-" not in s and "/landing/pro-" not in s   # none of the first pass's pictures
    later = re.findall(r"pic\('([a-z0-9-]+)',", s) + ["card-" + k for k in re.findall(r"\['([a-z]+)', [\d.]+\]", s[s.index("const panes"):][:300])]
    assert sorted(later) == sorted(rel[24:-5] for rel in CHECKED_PICTURES if "tour-" in rel and rel[24:-5] not in ("bar", "nba", "nav"))
    # the tour's strips are the size the script was written for (2 px per CSS px)
    from PIL import Image
    size = lambda k: Image.open(ROOT / f"web/landing/multi2-tour-{k}.webp").size   # noqa: E731
    for k, w, h in re.findall(r"pic\('([a-z0-9-]+)', (\d+), (\d+)", s):
        assert size(k) == (int(w), int(h)), k
    for k, h in re.findall(r"\['([a-z]+)', ([\d.]+)\]", s[s.index("const panes"):][:300]):
        assert size("card-" + k) == (780, int(float(h) * 2)), k
    assert re.search(r'src="/landing/multi2-tour-nba.webp" width="780" height="3136"', s) and size("nba") == (780, 3136)
    assert len(raw) < 400_000
    assert "http://" not in re.sub(r'xmlns(:\w+)?="[^"]+"', "", s).replace("http://www.w3.org", "")   # nothing third-party is loaded


def test_page_reads_no_board_and_no_feed(page, monkeypatch):
    import workspace_api
    want = build_fresh(page)

    def boom(*a, **k):
        raise AssertionError("the landing read the board")
    monkeypatch.setattr(workspace_api, "snapshot", boom)
    monkeypatch.setattr(workspace_api, "_SNAP", {"body": None})
    monkeypatch.setattr(landing_v3, "open_only", boom)
    monkeypatch.setattr(landing_v3, "fallback_board", boom)
    landing_v3.reset()
    assert build(page) == want and landing_v3.build(page, JOIN, fetch=True) == want     # the background builder too
    src = (ROOT / "landing_multi2.py").read_text(encoding="utf-8")
    for word in ("requests", "urllib", "sqlite", "psycopg", "workspace_api", "workspace_sports", "prizepicks_api", "snapshot("):
        assert word not in src, word


def test_seo_layer_still_describes_the_page(page, monkeypatch):
    import seo
    monkeypatch.setenv("SCOUT_SEO", "1")
    s = text(page)
    assert f'<link rel="canonical" href="{seo.BRAND}/">' in s
    ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', s, re.S).group(1))
    kinds = {g["@type"]: g for g in ld["@graph"]}
    assert {"Organization", "WebSite", "SoftwareApplication", "FAQPage"} <= set(kinds)
    assert len(kinds["FAQPage"]["mainEntity"]) == 10
    monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_NHL", "1")
    ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', text(page), re.S).group(1))
    qs = [q["name"] for g in ld["@graph"] if g["@type"] == "FAQPage" for q in g["mainEntity"]]
    assert len(qs) == 11 and "What do the NHL boards show?" in qs
    assert "<title>Prop Grader · Every player prop, every app, one graded board</title>" in s


# ------------------------------------------------------------------------------------------------------------------ the device pictures
# The member app as it is on 2026-12-12 (grouped ESPORTS / SPORTS tabs, app chips with counts, player photos, the L5 / L10 / L20 /
# H2H / SZN columns, Edge vs break-even, the card's "Open in Underdog"), rendered by the app itself from its own answers saved
# read-only (GET only, the test identity) that day between 21:26 and 21:40 UTC, the clock held at 21:40:02. Laptop: the NBA board
# at 1280 px (Underdog, MIN at PHX, sorted by model estimate). Tablet: Devin Booker's card at 820 px. Phone tour at 390 px: the
# app bar and bottom tabs, the NBA board, the NFL board (HOU at WAS), the CS2 board (1win vs G2) and Devin Booker's card with its
# Results, Minutes, Lines and Stats tabs. The capture asserts that every row is from one of those three games (tips 02:00, 18:00
# and 06:30 UTC on Dec 13, all before played_by) and that nothing the landing never prints is left. Removed before saving, nothing
# added: stake labels, the Public Record tab, the long edge note, the lines-loaded note, team marks, the notice a blocked save
# raised, and every row or chip naming a book the landing never prints. Pixels are invisible to every text check here, so each
# file is pinned: a branch that swaps one reads the new picture at full size for the landing's banned words, for account
# details and for games that have not started, then updates its hash. Scripts: cs2_scout_ops/logs/landing_1212.
CHECKED_PICTURES = {"web/landing/multi2-laptop.webp": "90687810b680e3a8", "web/landing/multi2-tablet.webp": "49aacf10a0c0ea8f",
                    "web/landing/multi2-tour-bar.webp": "7594de99cd8a2395", "web/landing/multi2-tour-nav.webp": "fc046b9bed701dac",
                    "web/landing/multi2-tour-nba.webp": "bbb171b25c254604", "web/landing/multi2-tour-nfl.webp": "013736e443064949",
                    "web/landing/multi2-tour-cs2.webp": "561f5945247652b8", "web/landing/multi2-tour-card.webp": "7805eb8cd3e88609",
                    "web/landing/multi2-tour-tabs.webp": "b0d5a124b71dc000", "web/landing/multi2-tour-card-results.webp": "11071cf88bd2b343",
                    "web/landing/multi2-tour-card-minutes.webp": "f2333d1073272fcb", "web/landing/multi2-tour-card-lines.webp": "93973046982bc727",
                    "web/landing/multi2-tour-card-stats.webp": "b891894afd944b59"}


@pytest.mark.parametrize("rel", list(CHECKED_PICTURES))
def test_device_pictures_are_the_checked_ones(rel):
    body = (ROOT / rel).read_bytes()
    assert hashlib.sha256(body).hexdigest()[:16] == CHECKED_PICTURES[rel], rel
    assert body[:4] == b"RIFF" and len(body) < 130_000                # each under 130 KB; the tour strips load after the first frame
    assert "/" + rel[4:] in server.LANDING_IMAGES                      # served as public, cacheable landing images


def test_only_checked_pictures_ship_and_the_first_pass_keeps_its_own():
    assert sorted(f"web/landing/{f.name}" for f in (ROOT / "web" / "landing").glob("multi2-*")) == sorted(CHECKED_PICTURES)
    from tests.test_landing_multi import CHECKED_MULTI_PICTURES
    assert all((ROOT / rel).is_file() and "/" + rel[4:] in server.LANDING_IMAGES for rel in CHECKED_MULTI_PICTURES)


def test_stage_a_serves_without_anything_from_the_game_still_to_be_played(page, monkeypatch):
    """Owner 2026-12-13 ("Make the new one public"): the page serves from stage_a, when the NBA and CS2 games in its examples
    and pictures have been played, WITHOUT the NFL set (kickoff 18:00Z): no NFL row, tab, demo row, strip or alt text of that
    game anywhere in the body. The NFL set and the tour's NFL scene join at played_by. Before stage_a: the 2026-12-10 page."""
    sets = DOC["sets"]
    late = {k for k, st in sets.items() if landing_multi._ts(st["played_by"]) > STAGE_A}
    assert late == {"nfl"} and STAGE_A < BY == landing_multi._ts(sets["nfl"]["played_by"])     # the script can skip the NFL scene only
    assert DOC["screens"]["card"]["sport"] == "nba" and DOC["screens"]["match"] == sets["nba"]["match"]   # laptop, tablet, card: NBA
    assert landing_multi2.live(STAGE_A - timedelta(seconds=1)) == ["nba"] and not landing_multi2.ready(STAGE_A - timedelta(seconds=1))
    assert landing_multi2.live(STAGE_A) == ["nba", "cs2"] and landing_multi2.ready(STAGE_A)
    assert landing_multi2.live(BY - timedelta(seconds=1)) == ["nba", "cs2"] and landing_multi2.live(BY) == ["nba", "nfl", "cs2"]
    full = build(page).decode("utf-8")
    nfl_words = [r["name"] for r in sets["nfl"]["rows"]] + [sets["nfl"]["match"], "multi2-tour-nfl", 'id="mb-p-nfl"', 'id="mb-t-nfl"']
    assert all(w in full for w in nfl_words if w != "multi2-tour-nfl") and 'id="mtr" data-skip' not in full and 'id="mtr">' in full
    for when in (STAGE_A, BY - timedelta(seconds=1)):
        at(monkeypatch, when)
        a = build(page).decode("utf-8")
        assert NEW2 in a and landing_v3.multi2_enabled() and a != full
        assert [w for w in nfl_words if w in a] == [], when                      # nothing from the game still to be played
        assert not re.search(r"HOU\b.{0,12}\bWAS|WAS\b.{0,12}\bHOU", a)
        assert 'id="mtr" data-skip="nfl"' in a                                    # the tour is told to leave its NFL scene out
        assert 'id="mb-p-nba"' in a and 'id="mb-p-cs2"' in a and 'id="sp-p-nfl"' in a   # NFL stays in the sports list: not a line
        assert a.count("Not current lines") >= 2 and "Saved example" in a and "Dec 12, 2026" in a
        for k in ("nba", "cs2"):
            assert all(r["name"] in a for r in sets[k]["rows"])
        legs = re.findall(r'class="ms-leg[^>]*>(.*?)</li>', a, flags=re.S)
        assert legs and not any(r["name"] in x for x in legs for r in sets["nfl"]["rows"])
    at(monkeypatch, BY)
    assert build(page).decode("utf-8") == full
    at(monkeypatch, STAGE_A - timedelta(seconds=1))
    old = build(page)
    assert OLD.encode() in old and b"multi2" not in old
