"""The multi-sport landing (landing_multi.py, SCOUT_LANDING_MULTI; owner 2026-12-10: "We have more books than just PrizePicks and
Underdog, we also have more props for games than listed ... You're focusing on CS2 instead of what the product actually is").

- off ("0" or unset) and before the saved examples' games are played: the prior page, byte for byte; on by default in the running
  server (server.DEFAULT_ON), and each older rollback switch still restores its page;
- every app, sportsbook and prop the page prints exists in the product's own lists (book_providers + the default flags, the
  sports / expansion / LoL stat registries); a switched-off app or book is not named; counts are computed from those lists;
- copy: none of the landing's banned words, no hedge label, no result / return claim, no book that is off;
- the saved examples carry no stake, hold, price or member field and are shown only after their games were played, labelled;
- one self-contained response: unique ids, every in-page link has its section, every Join opens the Monthly checkout, the SEO
  layer still adds the canonical JSON-LD (FAQ included) and the footer's sport links.
No network: fixture reviews only; the page reads no board."""
import json
import re
from datetime import datetime, timedelta, timezone

import pytest

import landing_multi
import landing_v3
import server
from tests.test_landing_v3 import JOIN, board, seed, srv, wait_builder  # noqa: F401
from tests.test_landing_words import hits, inline_js, strip_js_comments, words

ROOT = landing_v3.ROOT
AFTER = datetime(2026, 12, 12, tzinfo=timezone.utc)
# on a landing page never: the phrase the owner retired, hedge / status labels, result or return promises, and anything that is off
NEVER = re.compile(r"hit[ -]rate|\bbeta\b|coming soon|unconfirmed|not confirmed|guarantee|\blocks?\b|\bprofit|\broi\b|\breturns?\b|\bpayouts?\b|"
                   r"\bwinnings?\b|you(.ll| will) win|free trial|hard rock|pointsbet|odds api|polymarket|bovada|\bbetr\b|parlayplay", re.I)


def _flags(monkeypatch, **over):
    """The running server's defaults for the switches this page reads (server.apply_default_flags), then the overrides."""
    env = {}
    server.apply_default_flags(env)
    for k, v in env.items():
        if k.startswith(("SCOUT_BOOK_", "SCOUT_DFS_", "SCOUT_LANDING_")):
            monkeypatch.setenv(k, v)
    for k, v in over.items():
        monkeypatch.setenv(k, v)


@pytest.fixture
def page(srv, monkeypatch):
    monkeypatch.setenv("SCOUT_LANDING_STORY", "1")
    for k in ("SCOUT_LANDING_FEATURES", "SCOUT_LANDING_HERO", "SCOUT_LANDING_PRO", "SCOUT_LANDING_AD", "SCOUT_LANDING_MULTI", "SCOUT_DOTA_ENABLED"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SCOUT_SOCCER_ENABLED", "1")
    monkeypatch.setenv("SCOUT_TENNIS_ENABLED", "1")
    monkeypatch.setattr(landing_multi, "_now", lambda: AFTER)
    seed(srv, monkeypatch, board())
    landing_v3.reset()
    yield srv
    wait_builder()
    landing_v3.reset()


def build(srv):
    return landing_v3.build(srv, JOIN, fetch=False)


def visible(s):
    s = re.sub(r"(?s)<(script|style)\b.*?</\1>", " ", s)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s))


class _consts:
    """Named top-level literal constants of a source file, parsed without importing it."""
    def __init__(self, rel, *names):
        import ast
        tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and getattr(node.targets[0], "id", None) in names:
                setattr(self, node.targets[0].id, ast.literal_eval(node.value))
        assert all(hasattr(self, n) for n in names), (rel, names)


def chips(s, label):
    m = re.search(rf"<p>{label}</p><ul>(.*?)</ul>", s)
    return re.findall(r"<li>(.*?)</li>", m.group(1)) if m else []


# ------------------------------------------------------------------------------------------------------------------ the switch

def test_default_on_in_the_running_server_and_never_on_import():
    assert "SCOUT_LANDING_MULTI" in server.DEFAULT_ON
    env = {"SCOUT_LANDING_MULTI": "0"}
    server.apply_default_flags(env)
    assert env["SCOUT_LANDING_MULTI"] == "0"                       # Render "0" wins


def test_off_unset_or_not_yet_played_serves_the_prior_page_byte_for_byte(page, monkeypatch):
    prior = build(page)
    assert b"body.multi" not in prior and b'class="hx-page pro"' in prior
    monkeypatch.setenv("SCOUT_LANDING_MULTI", "0")
    landing_v3.reset()
    assert build(page) == prior
    monkeypatch.setenv("SCOUT_LANDING_MULTI", "1")
    landing_v3.reset()
    on = build(page)
    assert on != prior and b'class="hx-page pro multi"' in on
    # before every game in the saved examples has been played the prior page stays (no line someone can still play is printed)
    by = landing_multi._ts(landing_multi.data()["played_by"])
    monkeypatch.setattr(landing_multi, "_now", lambda: by - timedelta(seconds=1))
    landing_v3.reset()
    assert build(page) == prior
    monkeypatch.setattr(landing_multi, "_now", lambda: by)
    landing_v3.reset()
    assert build(page) == on


@pytest.mark.parametrize("flag", ["SCOUT_LANDING_PRO", "SCOUT_LANDING_HERO", "SCOUT_LANDING_STORY"])
def test_each_older_rollback_switch_still_restores_its_page(page, monkeypatch, flag):
    monkeypatch.setenv(flag, "0")
    landing_v3.reset()
    prior = build(page)
    monkeypatch.setenv("SCOUT_LANDING_MULTI", "1")
    landing_v3.reset()
    assert build(page) == prior


def test_the_ad_page_still_wins(page, monkeypatch):
    monkeypatch.setenv("SCOUT_LANDING_AD", "1")
    landing_v3.reset()
    ad = build(page)
    monkeypatch.setenv("SCOUT_LANDING_MULTI", "1")
    landing_v3.reset()
    assert build(page) == ad


# --------------------------------------------------------------------------------------------------- what the page may print

def test_every_app_and_sportsbook_printed_is_on_and_in_the_product_lists(page, monkeypatch):
    import book_providers as bp
    import dfs_platforms
    _flags(monkeypatch)
    landing_v3.reset()
    s = build(page).decode("utf-8")
    apps, books = chips(s, "Lines from"), chips(s, "Prices from")
    prov = bp.providers()
    assert apps[:2] == ["PrizePicks", "Underdog"]
    assert apps[2:] == [prov[p]["label"] for p in dfs_platforms.PLATFORMS]          # Sleeper, Dabble, Splash, EPICK, HotStreak
    for pid in dfs_platforms.PLATFORMS:                                               # each is a pick'em provider, both flags default on
        assert prov[pid]["kind"] == "pickem" and prov[pid]["flag"] in server.DEFAULT_ON and dfs_platforms.FLAG[pid] in server.DEFAULT_ON
    by_label = {p["label"]: (pid, p) for pid, p in prov.items()}
    assert books and len(books) == len(set(books))
    for b in books:
        pid, p = by_label[b]
        assert p["kind"] == "sportsbook" and bp.enabled(pid) and pid not in landing_multi.LANDING_SKIP
        assert p["flag"] in server.DEFAULT_ON or p.get("default_flag") in server.DEFAULT_ON
    assert set(books) == {"DraftKings", "FanDuel", "BetRivers", "Unibet (AU)"}
    # the counts are the lists' own lengths
    assert f"<li><b>{len(apps)}</b><em>Pick’em apps</em></li>" in s
    assert f"<li><b>{len(books)}</b><em>Sportsbooks</em></li>" in s
    assert f"props from {len(apps)} pick’em apps on one board" in s
    # the footer disclaims every brand named
    cmp = re.search(r'<p class="cmp">(.*?)</p>', s).group(1)
    assert all(b in cmp for b in apps + books)
    # a book or app that is off anywhere (Hard Rock, PointsBet, the paid feed) or banned on landing pages is never named
    assert not NEVER.search(visible(s)), NEVER.search(visible(s))


def test_a_switched_off_app_or_book_is_not_named(page, monkeypatch):
    _flags(monkeypatch, SCOUT_DFS_SPLASH="0", SCOUT_BOOK_FANDUEL="0", SCOUT_BOOK_HARDROCK="1", SCOUT_BOOK_BOVADA="1")
    landing_v3.reset()
    s = build(page).decode("utf-8")
    assert "FanDuel" not in s and "Bovada" not in s and "Splash" not in words(s) and "Sleeper" in words(s)
    assert "Hard Rock" not in visible(s)                          # Hard Rock's feed refuses the server (no lines): never named on the landing, even with its flag on
    # every flag unset (a bare import): the two board feeds only, and no sportsbook block
    for k in list(server.DEFAULT_ON) + ["SCOUT_BOOK_HARDROCK"]:
        if k.startswith(("SCOUT_BOOK_", "SCOUT_DFS_")):
            monkeypatch.delenv(k, raising=False)
    landing_v3.reset()
    s = build(page).decode("utf-8")
    assert chips(s, "Lines from") == ["PrizePicks", "Underdog"] and "Prices from" not in s and "Sportsbook" not in visible(s)
    assert "{{" not in s and "<!--if:" not in s


def test_every_prop_printed_exists_in_the_code_lists(page, monkeypatch):
    # the lists are read from the modules' source (a root test never imports the sports or LoL packages: isolation rule)
    markets = _consts("sports/markets.py", "MARKETS", "PP", "UD")
    capabilities = _consts("sports/capabilities.py", "SUPPORTED")
    expansion_offers = _consts("sports/expansion_offers.py", "PP_MARKETS")
    forecast = _consts("lol/center/forecast.py", "STATS")
    P = landing_multi.PROPS
    for sp, fam in (("nba", "basketball"), ("nfl", "football")):
        label = {k: v["label"] for k, v in markets.MARKETS[fam].items()}
        assert set(P[sp]["graded"]) == {label[k] for k in capabilities.SUPPORTED[sp]}          # graded = the model's own list
        assert set(P[sp]["more"]) == set(label.values()) - set(P[sp]["graded"])                # the rest of the board's stats
        assert set(markets.PP[fam].values()) == set(label) == set(markets.UD[fam].values())    # both apps list every one
    assert set(P["soccer"]["graded"]) <= set(expansion_offers.PP_MARKETS["soccer"]) and not P["soccer"]["more"]
    assert set(P["tennis"]["more"]) <= set(expansion_offers.PP_MARKETS["tennis"]) and not P["tennis"]["graded"]
    assert {x.lower() for x in P["lol"]["graded"]} == set(forecast.STATS)
    assert P["cs2"]["graded"] == ("Kills", "Headshots")
    dota = (ROOT / "workspace_dota.py").read_text(encoding="utf-8").lower()
    assert P["dota"]["graded"] == () and "kills" in dota and "fantasy" in dota               # lines only: letters are not published
    assert set(landing_multi.SPORT_COPY) == set(P) == set(landing_multi.LONG)
    # the page prints exactly those names, per sport, and the count is their sum
    monkeypatch.setenv("SCOUT_DOTA_ENABLED", "1")
    _flags(monkeypatch)
    landing_v3.reset()
    s = build(page).decode("utf-8")
    sp = landing_multi.sports(landing_v3.sports_on())
    assert sp == ["nba", "nfl", "cs2", "lol", "soccer", "tennis", "dota"]                     # NBA and NFL lead
    for k in sp:
        panel = re.search(rf'<div class="sp-panel" role="tabpanel" id="sp-p-{k}".*?</div></div>', s, re.S).group(0)
        got = [m.replace("&#x27;", "'") for m in re.findall(r"<li>([^<]+)</li>", panel.split('<div class="sp-side">')[0])]
        assert got == list(P[k]["graded"]) + list(P[k]["more"]), k
        assert ("Graded: side, model estimate, letter grade or Lean" in panel) == bool(P[k]["graded"]), k
    n = sum(len(P[k]["graded"]) + len(P[k]["more"]) for k in sp)
    assert f"<li><b>{n}</b><em>Prop types</em></li>" in s and f"{n} prop types across" in s
    assert "Grades cover NBA, NFL, CS2, League of Legends and soccer. Tennis and Dota 2 show each app’s line with player history." in s
    # Dota 2 off: not named anywhere
    monkeypatch.delenv("SCOUT_DOTA_ENABLED")
    landing_v3.reset()
    assert "Dota" not in build(page).decode("utf-8")


def test_saved_examples_are_trimmed_dated_and_played(page, monkeypatch):
    doc = json.loads(landing_multi.DATA.read_text(encoding="utf-8"))
    raw = json.dumps(doc["sets"]).lower()
    for word in ("units", "stake", "hold", "price", "payout", "member", "result", "actual", "polymarket", "bovada"):
        assert word not in raw, word
    by = landing_multi._ts(doc["played_by"])
    labels = {"prizepicks": "PrizePicks", "underdog": "Underdog", "fanduel": "FanDuel", "betrivers": "BetRivers", "unibet_au": "Unibet"}
    assert set(doc["sets"]) == {"nba", "nfl", "cs2"}
    for sp, st in doc["sets"].items():
        assert st["date"] and 3 <= len(st["rows"]) <= 6 and len({r["name"] for r in st["rows"]}) == len(st["rows"])
        for r in st["rows"]:
            if r.get("lock"):
                assert by > landing_multi._ts(r["lock"]), r["name"]     # the game has locked before the page shows it (owner 2026-12-10: live now)
            assert r["side"] in ("over", "under") and 0 < r["p"] < 100 and r["app"] in ("prizepicks", "underdog")
            assert all(labels[x["app"]] == x["label"] for x in r["lines"])
    monkeypatch.setenv("SCOUT_LANDING_MULTI", "1")
    landing_v3.reset()
    s = build(page).decode("utf-8")
    t = visible(s)
    for sp, st in doc["sets"].items():
        assert f"Saved example rows from the member board, {st['date']}. Not current lines." in t
        for r in st["rows"]:
            assert r["name"] in t and f"{r['p']}%" in t
    assert t.count("Not current lines") + t.count("Not a current line") >= 5 and "Saved example" in t
    # the slip demo is a PrizePicks slip, so it uses lettered PrizePicks rows of the NBA / NFL boards only (one day, one app) -
    # never an Underdog-only row, never the older CS2 example
    pp = {r["name"]: r for k in ("nba", "nfl") for r in doc["sets"][k]["rows"] if r["app"] == "prizepicks"}
    legs = re.findall(r'<li class="ms-leg" data-sp="\w+"><i aria-hidden="true"></i><span><b>([^<]+)</b><small>(Over|Under) ([\d.]+) [^<]*</small></span>'
                      r'<span class="ms-p">([\d.]+)%</span><em class="mg \w+">([^<]+)</em></li>', s)
    assert 2 <= len(legs) <= 3 and f'<em id="ms-n">{len(legs)}</em> picks' in s
    assert all(n in pp and pp[n]["g"] == g and pp[n]["side"] == sd.lower() and float(ln) == pp[n]["line"] and float(p) == pp[n]["p"] for n, sd, ln, p, g in legs)
    # the card demo: the three windows are the saved row's own tallies on the Grader's side, and the sentence is the open one
    rows = {r["name"]: r for k in ("nba", "nfl") for r in doc["sets"][k]["rows"]}
    who = re.search(r'<div class="mc-top"><div><b>([^<]+)</b>', s).group(1)
    wins = re.findall(r'data-k="(\d+)" data-n="(\d+)" data-w="last (\d+)"', s)
    assert [(int(k), int(n)) for k, n, _w in wins] == [(rows[who]["hist"][w][rows[who]["side"]], rows[who]["hist"][w]["n"]) for w in ("l5", "l10", "l20")]
    k10, n10 = rows[who]["hist"]["l10"][rows[who]["side"]], rows[who]["hist"]["l10"]["n"]
    assert f'<b id="mc-say">{k10} of the last {n10}</b>' in s
    # the lines demo: a tile says "Opened" only where the saved row has an opening line, and "Line differs" only off the common line
    gap = re.search(r'<ul class="ml-t">(.*?)</ul>', s).group(1)
    name = re.search(r'<p class="ml-who">([^<·]+) ·', s).group(1).strip()
    shown = re.findall(r"<span>([^<]+)</span><b>", gap)                # this build names the two board feeds only (no flag set)
    src = [x for x in rows[name]["lines"] if x["app"] in ("prizepicks", "underdog")]
    assert shown == ["PrizePicks", "Underdog"] and len(src) == 2 and src[0]["line"] != src[1]["line"]
    assert gap.count("Opened ") == sum(1 for x in src if x.get("from") not in (None, x["line"])) >= 1
    assert gap.count("Line differs") == 2                             # two apps, two lines: neither is the common one
    _flags(monkeypatch)                                               # with the sportsbooks on, the line most of them list is the common one
    landing_v3.reset()
    gap = re.search(r'<ul class="ml-t">(.*?)</ul>', build(page).decode("utf-8")).group(1)
    src = rows[name]["lines"]
    lines = [x["line"] for x in src]
    common = max(set(lines), key=lines.count)
    assert gap.count("<li") == len(src) > 2 and gap.count("Line differs") == sum(1 for x in lines if x != common) >= 1
    # NBA leads the board window and is the open tab; CS2 is one tab among them
    assert re.findall(r'id="mb-t-(\w+)" aria-controls="mb-p-\w+" aria-selected="(\w+)"', s) == [("nba", "true"), ("nfl", "false"), ("cs2", "false")]
    assert "Built for CS2" not in t and "HLTV" in t                 # the map tools are one sport highlight, not a headline section


def test_copy_rules_and_one_self_contained_response(page, monkeypatch):
    monkeypatch.setenv("LANDING_PUBLIC_URL", "https://grader.example")
    monkeypatch.setenv("SCOUT_DOTA_ENABLED", "1")
    _flags(monkeypatch)
    landing_v3.reset()
    raw = build(page)
    s = raw.decode("utf-8")
    assert hits(words(raw)) == [], hits(words(raw))                 # stake / units / +EV / record ... (tests/test_landing_words.py)
    js = strip_js_comments(inline_js(raw))
    assert hits(js) == [] and "fetch(" not in (ROOT / "web/v3/landing-multi.js").read_text(encoding="utf-8")
    assert not NEVER.search(words(raw)), NEVER.search(words(raw))
    assert "{{" not in s and "<!--if:" not in s and "<!--/if:" not in s
    t = visible(s)
    assert "<h1>Every player prop. Every app.<br><span>One graded board.</span></h1>" in s
    assert "model estimate" in t and "letter grade or Lean" in t and "Lean Over" in t
    assert "PrizePicks and Underdog." not in re.search(r'<p class="mu-sub">(.*?)</p>', s).group(1)
    ids = re.findall(r'\sid="([^"]+)"', s)
    assert len(ids) == len(set(ids)), [i for i in ids if ids.count(i) > 1]
    for a in set(re.findall(r'href="#([^"]+)"', s)):
        assert a in ids, a
    for href in re.findall(r'<a class="btn[^"]*" href="([^"]+)"', s):
        assert href == JOIN.replace("&", "&amp;")                   # every Join button: the Monthly checkout
    assert s.count('<a class="btn') >= 5 and 'class="dock"' in s    # the call to action repeats, and the phone bar is there
    assert '<ul class="pk"' in s                                    # the three plan cards (plans.grid_html)
    # the only pictures are the three checked member screens (below); nothing third-party: app and book names are text chips
    srcs = re.findall(r'<img[^>]*src="([^"]+)"', s)                  # in the markup: laptop, tablet and the phone tour's first frame (bar, board, tabs)
    assert srcs == ["/landing/multi-laptop.webp", "/landing/multi-tablet.webp", "/landing/multi-tour-bar.webp", "/landing/multi-tour-nba.webp", "/landing/multi-tour-nav.webp"]
    assert set(srcs) <= {"/" + rel[4:] for rel in CHECKED_MULTI_PICTURES} and "/landing/pro-" not in s
    later = re.findall(r"pic\('([a-z0-9-]+)',", s) + ["card-" + k for k in re.findall(r"\['([a-z]+)', [\d.]+\]", s[s.index("const panes"):][:300])]
    assert sorted(later) == sorted(rel[23:-5] for rel in CHECKED_MULTI_PICTURES if "tour-" in rel and rel[23:-5] not in ("bar", "nba", "nav"))   # the later strips, named by the page's script: checked pictures too
    assert len(raw) < 330_000                                       # lighter than the page it replaces (no demo engines)


def test_seo_layer_still_describes_the_page(page, monkeypatch):
    import seo
    monkeypatch.setenv("SCOUT_SEO", "1")
    _flags(monkeypatch)
    landing_v3.reset()
    s = build(page).decode("utf-8")
    assert f'<link rel="canonical" href="{seo.BRAND}/">' in s
    ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', s, re.S).group(1))
    kinds = {g["@type"]: g for g in ld["@graph"]}
    assert {"Organization", "WebSite", "SoftwareApplication", "FAQPage"} <= set(kinds)
    assert "PrizePicks, Underdog, Sleeper, Dabble, Splash, EPICK and HotStreak" in kinds["SoftwareApplication"]["description"]
    assert len(kinds["SoftwareApplication"]["offers"]) == 3
    qs = [q["name"] for q in kinds["FAQPage"]["mainEntity"]]
    assert len(qs) == 10 and qs[0] == "Which sports and apps are covered?"
    assert '<nav class="foot-sp" aria-label="Sports">' in s and 'href="/nba-props"' in s
    assert "<title>Prop Grader · Every player prop, every app, one graded board</title>" in s


def test_request_path_serves_one_body_and_follows_the_switches(page, monkeypatch):
    monkeypatch.setenv("SCOUT_LANDING_MULTI", "1")
    landing_v3.reset()
    a = landing_v3.page(page, JOIN)
    wait_builder()
    assert landing_v3.page(page, JOIN) is a and b"body.multi" in a  # the same bytes object: one gzip, one ETag
    monkeypatch.setenv("SCOUT_DFS_SLEEPER", "1")
    monkeypatch.setenv("SCOUT_BOOK_SLEEPER", "1")
    b = landing_v3.page(page, JOIN)
    assert b is not a and b"<li>Sleeper</li>" in b and b"<li>Sleeper</li>" not in a


# ------------------------------------------------------------------------------------------------------------------ the device pictures
# Three real member screens (owner 2026-12-10, on the prior page's laptop / tablet / phone group: "I like these with the
# animation too but UPGRADE THESE"): the member app's NBA board at 1120 px and at 390 px (All apps, "Starts within 1h", sorted by
# model estimate) and Alex Caruso's card at 820 px, rendered by the app itself from its own answers saved read-only (GET only,
# the test identity) on 2026-12-11 at 01:53 UTC, the clock held at that minute. Every row is from OKC at PHX, which tipped at
# 02:00 UTC, before the page may show them (played_by). Removed from the pictures before saving, nothing added: stake labels,
# the Public Record tab, the long edge note, the notice a blocked save raised, team marks, and two market names the landing
# never prints. Pixels are invisible to every text check here, so each file is pinned: a branch that swaps one reads the new
# picture at full size for the landing's banned words and for games that have not started, then updates its hash.
# tour-1211 (owner 2026-12-11: the hero phone is "a animated look at the inside of the project ... switching tabs scrolling down
# click a player showing everything we display"): the phone's one still became strips of the same real app at 390 px - the app bar
# and bottom tabs, the NBA board, the NFL board (its answer saved read-only 2026-12-10 23:52 UTC, clock held at 00:30; every row
# MIN at NE, kickoff 01:15 UTC), the CS2 board (every row LAG vs Voca, 02:00 UTC) and Alex Caruso's card with its Results, Minutes,
# Lines and Stats tabs. Same removals, plus two market rows of the Lines table, its line count and every line with a word the
# landing never prints. The capture asserts each row's game; scripts in cs2_scout_ops/logs/landing_1211.
CHECKED_MULTI_PICTURES = {"web/landing/multi-laptop.webp": "c5ba3c09f7d44acd", "web/landing/multi-tablet.webp": "96dc735e64f12cd3",
                          "web/landing/multi-tour-bar.webp": "7594de99cd8a2395", "web/landing/multi-tour-nav.webp": "33fbf29afa377222",
                          "web/landing/multi-tour-nba.webp": "05d22222f6a5b6ff", "web/landing/multi-tour-nfl.webp": "1749225867cb9d9f",
                          "web/landing/multi-tour-cs2.webp": "ea3bfbcc591a2fb1", "web/landing/multi-tour-card.webp": "6bf728fff30f2a7a",
                          "web/landing/multi-tour-tabs.webp": "b0d5a124b71dc000", "web/landing/multi-tour-card-results.webp": "fa6e62db5c255240",
                          "web/landing/multi-tour-card-minutes.webp": "1a26ec533653c462", "web/landing/multi-tour-card-lines.webp": "d37f9d121f0fcd3e",
                          "web/landing/multi-tour-card-stats.webp": "34984c51d7ca5f55"}


@pytest.mark.parametrize("rel", list(CHECKED_MULTI_PICTURES))
def test_device_pictures_are_the_checked_ones(rel):
    import hashlib
    body = (ROOT / rel).read_bytes()
    assert hashlib.sha256(body).hexdigest()[:16] == CHECKED_MULTI_PICTURES[rel], rel
    assert body[:4] == b"RIFF" and len(body) < 130_000                # each under 130 KB; the tour strips load after the first frame
    assert "/" + rel[4:] in server.LANDING_IMAGES                      # served as public, cacheable landing images


def test_device_pictures_markup_gate_and_flag_off(page, monkeypatch):
    doc = json.loads(landing_multi.DATA.read_text(encoding="utf-8"))
    scr = doc["screens"]
    # every game in the pictures has started before the page may be served at all
    assert landing_multi._ts(scr["lock"]) <= landing_multi._ts(doc["played_by"]) and landing_multi._ts(scr["saved_at"]) < landing_multi._ts(scr["lock"])
    monkeypatch.setenv("SCOUT_LANDING_MULTI", "1")
    landing_v3.reset()
    s = build(page).decode("utf-8")
    blk = s[s.index('<div class="mdv" id="mdv">'):s.index('<p class="mdv-cap">')]
    imgs = re.findall(r"<img[^>]*>", blk)
    assert [re.search(r'src="([^"]+)"', i).group(1) for i in imgs] == ["/landing/multi-laptop.webp", "/landing/multi-tablet.webp", "/landing/multi-tour-bar.webp", "/landing/multi-tour-nba.webp", "/landing/multi-tour-nav.webp"]
    assert 'id="mtr"' in blk and "mdv-pan\" src=\"/landing/multi-tour" not in blk   # the phone: the tour's first frame, never the old pan
    for i in imgs:                                                    # a reserved box (no shift), eager (the hero is the first screen), described
        assert re.search(r'width="\d+" height="\d+"', i) and 'loading="eager"' in i and 'decoding="async"' in i and re.search(r'alt="[^"]{20,}"', i)
    assert f"Real member screens, saved {scr['date']}. Not current picks." in visible(s)
    # just before the last game locks the prior page is served, and it has none of this
    monkeypatch.setattr(landing_multi, "_now", lambda: landing_multi._ts(scr["lock"]) - timedelta(seconds=1))
    landing_v3.reset()
    early = build(page).decode("utf-8")
    assert "body.multi" not in early and "/landing/multi-" not in early
    # the switch off: the prior page, with its own three pictures and none of these
    monkeypatch.setattr(landing_multi, "_now", lambda: AFTER)
    monkeypatch.setenv("SCOUT_LANDING_MULTI", "0")
    landing_v3.reset()
    off = build(page).decode("utf-8")
    assert "/landing/multi-" not in off and "mdv" not in off and "/landing/pro-laptop.webp" in off


def test_device_pictures_are_served(page):
    import hashlib
    import threading
    from http.server import ThreadingHTTPServer

    from tests.test_landing_v3 import get
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        for rel in CHECKED_MULTI_PICTURES:
            st, h, body = get(httpd.server_address[1], "/" + rel[4:])
            assert st == 200 and h["content-type"] == "image/webp" and "max-age=86400" in h["cache-control"], rel
            assert hashlib.sha256(body).hexdigest()[:16] == CHECKED_MULTI_PICTURES[rel]
    finally:
        httpd.shutdown(); httpd.server_close()


def test_practice_data_matches_the_saved_apps(page, monkeypatch):
    import html
    _flags(monkeypatch, SCOUT_GENIE="1", SCOUT_PICKEM_EV="1", SCOUT_NEWSPORT_MEMBER_CBB="1", SCOUT_NEWSPORT_MEMBER_CFB="0")
    landing_v3.reset()
    s = build(page).decode("utf-8")
    assert "Ask the Genie" in s and "Expected value (EV)" in s and "CBB" in visible(s) and "CFB" not in visible(s)
    doc = landing_multi.data()
    rows = {r["name"]: r for st in doc["sets"].values() for r in st["rows"]}
    studies = [json.loads(html.unescape(m)) for m in re.findall('data-study="([^"]+)"', s)]
    assert len(studies) == len(rows)
    for study in studies:
        r = rows[study["name"]]
        assert study["line"] == r["line"] and study["p"] == r["p"] and study["proj"] == r["proj"]
        assert study["hist"][1] == [r["hist"]["l10"][r["side"]], r["hist"]["l10"]["n"]]
        for _, line, side, chance, grade in study["lines"]:
            assert any([line, side, chance, grade] == [x["line"], x.get("side"), x.get("p"), x.get("g")] for x in r["lines"])
    for flag in ("SCOUT_GENIE", "SCOUT_PICKEM_EV", "SCOUT_NEWSPORT_MEMBER_CBB"):
        monkeypatch.setenv(flag, "0")
    landing_v3.reset()
    t = visible(build(page).decode("utf-8"))
    assert "Ask the Genie" not in t and "Expected value (EV)" not in t and "CBB" not in t
