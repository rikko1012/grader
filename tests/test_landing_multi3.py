"""The multi-sport landing, third pass (landing_multi3.py, SCOUT_LANDING_MULTI3; 2026-12-17): the member app's current look, the one-tap
Auto-build builds in the middle of the page, and every saved example and screen from after the NFL projection fix of 2026-12-16.

- the switch "0" or unset, an unreadable examples file, or a build that fails: the 2026-12-12 page (landing_multi2.py), byte for byte;
- sports, apps, books, props, counts and plans come from the same functions as the earlier pass: none is typed in again;
- the Auto-build names, lines, colours and icons are the member app's own, read from its source here;
- the saved examples are dated, keep no outcome, size, price to enter or rank, and are only shown for apps that are on;
- Correlated never claims more than the app does: linked picks tend to hit together and miss together, and the app sets the payout;
- the device pictures are the checked ones (hash-pinned after being read at full size);
- head, plans, checkout links and legal links are the earlier page's. No board read. No network: fixture reviews only."""
import hashlib
import json
import re

import pytest

import landing_multi
import landing_multi2
import landing_multi3
import landing_v3
import plans
import seo
import server
import workspace_api
from tests.test_landing_multi import NEVER, _flags
from tests.test_landing_multi2 import DOTA_ENVS, SWITCHES
from tests.test_landing_v3 import JOIN, board, seed, srv, wait_builder  # noqa: F401
from tests.test_landing_words import hits, inline_js, strip_js_comments, words

ROOT = landing_v3.ROOT
DOC = json.loads(landing_multi3.DATA.read_text(encoding="utf-8"))
NEW3 = '<body class="m3">'
OLD2 = 'class="hx-page pro multi multi2"'


@pytest.fixture
def page(srv, monkeypatch):
    """The running server's landing switches with this pass on; soccer and tennis on, no new sport board, no Dota 2."""
    monkeypatch.setenv("SCOUT_LANDING_STORY", "1")
    for k in ("SCOUT_LANDING_FEATURES", "SCOUT_LANDING_HERO", "SCOUT_LANDING_PRO", "SCOUT_LANDING_AD", "SCOUT_LANDING_MULTI", "SCOUT_LANDING_MULTI2",
              "SCOUT_LANDING_MULTI3", *DOTA_ENVS, *SWITCHES):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SCOUT_SOCCER_ENABLED", "1")
    monkeypatch.setenv("SCOUT_TENNIS_ENABLED", "1")
    monkeypatch.setenv("SCOUT_LANDING_1223", "0")                    # the round of 2026-12-23: tests/test_landing_1223.py
    monkeypatch.setenv("SCOUT_HOME_HERO", "0")                       # this pass's own hero; the centred one: tests/test_home_hero_1222.py
    _flags(monkeypatch, SCOUT_LANDING_MULTI2="1", SCOUT_LANDING_MULTI3="1")
    seed(srv, monkeypatch, board())
    landing_v3.reset()
    yield srv
    wait_builder()
    landing_v3.reset()


def build(srv):
    landing_v3.reset()
    return landing_v3.build(srv, JOIN, fetch=False)


def text(srv):
    return build(srv).decode("utf-8")


def everything_on(monkeypatch):
    monkeypatch.setenv("SCOUT_DOTA_ENABLED", "1")
    monkeypatch.setenv("LANDING_PUBLIC_URL", "https://grader.example")
    for k in landing_multi2.NEW:
        monkeypatch.setenv(f"SCOUT_NEWSPORT_MEMBER_{k.upper()}", "1")


# ------------------------------------------------------------------------------------------------------------------ the switch

def test_default_on_for_the_running_server_and_render_zero_wins():
    assert "SCOUT_LANDING_MULTI3" in server.DEFAULT_ON
    env = {"SCOUT_LANDING_MULTI3": "0"}
    server.apply_default_flags(env)
    assert env["SCOUT_LANDING_MULTI3"] == "0"
    env = {}
    server.apply_default_flags(env)
    assert env["SCOUT_LANDING_MULTI3"] == "1"


def test_off_unset_or_broken_serves_the_second_pass_byte_for_byte(page, monkeypatch, tmp_path):
    new = build(page)
    assert NEW3.encode() in new and landing_v3.multi3_enabled()
    monkeypatch.delenv("SCOUT_LANDING_MULTI3")
    old = build(page)
    assert OLD2.encode() in old and b"multi3" not in old and not landing_v3.multi3_enabled()
    assert old == landing_multi2.build(page, JOIN, fetch=False)     # exactly what that module builds
    for off in ("0", "", "off"):
        monkeypatch.setenv("SCOUT_LANDING_MULTI3", off)
        assert build(page) == old, off
    monkeypatch.setenv("SCOUT_LANDING_MULTI3", "1")
    for body in (None, "{not json", json.dumps({**DOC, "screens": {}}), json.dumps({**DOC, "builds": []})):
        f = tmp_path / "x.json"
        if body is None:
            f = tmp_path / "missing.json"
        else:
            f.write_text(body, encoding="utf-8")
        with monkeypatch.context() as m:
            m.setattr(landing_multi3, "DATA", f)
            landing_multi3._CACHE.clear()
            assert not landing_multi3.ready() and build(page) == old, body
        landing_multi3._CACHE.clear()
    with monkeypatch.context() as m:
        m.setattr(landing_multi3, "build", lambda *a, **k: 1 / 0)
        assert build(page) == old
    # the second pass's own switch off: the page before it, never this one
    monkeypatch.setenv("SCOUT_LANDING_MULTI2", "0")
    assert NEW3.encode() not in build(page) and not landing_v3.multi3_enabled()


def test_request_path_follows_the_switch_and_keeps_one_bytes_object(page, monkeypatch):
    monkeypatch.setenv("SCOUT_LANDING_MULTI3", "0")
    landing_v3.reset()
    a = landing_v3.page(page, JOIN)
    wait_builder()
    assert landing_v3.page(page, JOIN) is a and OLD2.encode() in a
    monkeypatch.setenv("SCOUT_LANDING_MULTI3", "1")
    b = landing_v3.page(page, JOIN)
    wait_builder()
    assert NEW3.encode() in b and landing_v3.page(page, JOIN) is b
    monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_NHL", "1")
    c = landing_v3.page(page, JOIN)
    wait_builder()
    assert b'id="sp-p-nhl"' in c and b'id="sp-p-nhl"' not in b


@pytest.mark.parametrize("round_1223", ["0", "1"], ids=["third-pass", "with-1223-and-hero"])
def test_the_app_store_link_is_there_and_its_switch_gives_the_page_before(page, monkeypatch, round_1223):
    """The app is in the App Store since Dec 27, 2026 (UTC): "nothing to install" is gone everywhere. SCOUT_LAUNCH_OFF=store = the page before, on the
    very next request."""
    monkeypatch.setenv("SCOUT_SEO", "1")
    monkeypatch.setenv("SCOUT_LANDING_1223", round_1223)
    monkeypatch.setenv("SCOUT_HOME_HERO", round_1223)
    for k in ("SCOUT_LAUNCH_ON", "SCOUT_LAUNCH_OFF"):
        monkeypatch.delenv(k, raising=False)
    landing_v3.reset()
    get = lambda: landing_v3.page(page, JOIN).decode("utf-8")
    raw = landing_multi3.TEMPLATE.read_text(encoding="utf-8")
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "store")
    off = get()
    assert NEW3.split('"')[0] in off and len(re.findall("(?i)nothing to install", words(off))) >= 2 and "App Store" not in off and "apps.apple.com" not in off
    monkeypatch.delenv("SCOUT_LAUNCH_OFF")
    on = get()                                                       # the kept page does not win
    assert re.findall(r'<a[^>]*href="(https://apps\.apple\.com[^"]*)"', on) == [landing_multi3.STORE_URL] * 3
    graph = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', on, re.S)[1])["@graph"]
    nodes = {n["@type"]: n for n in graph}
    assert nodes["WebSite"]["about"][1]["installUrl"] == landing_multi3.STORE_URL
    assert json.dumps(graph).count("apps.apple.com") == 1   # only installUrl, no links in the FAQ or web offers
    assert not re.search("(?i)to install", on) and all(raw.count(old) == 1 and on.count(now) >= 1 for old, now in landing_multi3.STORE)
    assert not hits(words(on)) and "App Store" in words(on)
    back = on.replace(',"about":' + seo.ld_json(nodes["WebSite"]["about"]), "")
    if round_1223 == "1":
        # Undo the launch metadata and matching SoftwareApplication description only.
        back = back.replace(f'<meta name="twitter:image:alt" content="{landing_multi3._SHARE_ALT}">', "")
        for tag in ("description", "og:description", "twitter:description", "og:image:alt", "og:image", "twitter:image"):
            expr = r'<meta (?:name|property)="' + tag + r'" content="([^"]+)">'
            before, after = re.findall(expr, off), re.findall(expr, on)
            assert len(before) == len(after) == 1 and before != after, tag
            back = back.replace(after[0], before[0])   # same URL and description in both sets of tags
    for old, now in landing_multi3.STORE:                            # nothing else changed (the questions for search engines follow the page)
        back = back.replace(now, old)
    bar, rules = landing_multi3._ios_header('data-hh="1"' in on)
    assert on.count(bar) == on.count(rules) == 1 and 'id="iphone-install"' in bar
    assert back.count(landing_multi3._STORE_META) == 0
    back = back.replace(rules, "").replace(bar, "")
    # The JSON-LD FAQ uses the same exact words as the phone and plan answers.
    back = back.replace(re.sub(r"<[^>]*>", "", landing_multi3._STORE_FAQ), landing_multi3._STORE_PHONE)
    assert back == off
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "store")
    assert get() == off


def test_page_reads_no_board_and_no_feed(page, monkeypatch):
    monkeypatch.setattr(workspace_api, "snapshot", lambda *a, **k: pytest.fail("the landing read a board"))
    assert NEW3 in text(page)


# ------------------------------------------------------------------------------------------------------------------ what it names

def test_sports_props_apps_and_counts_come_from_the_product_lists(page, monkeypatch):
    s = text(page)
    assert "Dota" not in words(s.encode()) and 'id="sp-p-nhl"' not in s
    everything_on(monkeypatch)
    s = text(page)
    sp = landing_multi2.sports(landing_v3.sports_on())
    for k in sp:
        panel = re.search(rf'<div class="sp-panel" role="tabpanel" id="sp-p-{k}".*?</div></div>', s, re.S).group(0)
        got = [m.replace("&#x27;", "'") for m in re.findall(r"<li>([^<]+)</li>", panel.split('<div class="sp-side">')[0])]
        pr = landing_multi2.props(k)
        assert got == list(pr["graded"]) + list(pr["more"]), k
    ap, bk = landing_multi.named_apps(), landing_multi.books()          # an app whose feed is dead is not named
    for n, what in ((len(sp), "Sports and esports"), (len(ap), "Pick’em apps"), (len(bk), "Sportsbooks"), (landing_multi2.prop_count(sp), "Prop types")):
        assert f"<li><b>{n}</b><em>{what}</em>" in s, what
    for _k, name in ap + bk:
        assert name in s
    src = re.sub(r'(?s)""".*?"""|#[^\n]*', "", (ROOT / "landing_multi3.py").read_text(encoding="utf-8"))
    assert "m2.sports_tabs(" in src and "m2.prop_count(" in src and "def dota" not in src and "DOTA" not in src     # reused, not repeated


def test_dota_is_named_as_graded_only_by_the_shared_rule(page, monkeypatch):
    monkeypatch.setenv("SCOUT_DOTA_ENABLED", "1")
    for letters in (False, True):
        monkeypatch.setattr(landing_multi2, "dota_letters", lambda letters=letters: letters)
        s = text(page)
        panel = re.search(r'<div class="sp-panel" role="tabpanel" id="sp-p-dota".*?</div></div>', s, re.S).group(0)
        assert ("Graded: side" in panel) == letters
        assert ("Dota 2 shows each app’s line with player history." in s) != letters


def test_auto_build_copy_is_the_member_apps_own(page):
    hub = (ROOT / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    css = (ROOT / "web" / "upgrade.css").read_text(encoding="utf-8")
    assert list(landing_multi3.BUILDS) == ["corr", "top", "game", "around", "soon", "watch", "mixed"]
    for k, (name, line, hue, icon) in landing_multi3.BUILDS.items():
        assert name in hub, name
        assert line in hub or line.replace("’", "'") in hub or all(w in hub for w in re.split(r"(?<=\.) ", line)), line
        assert icon in hub, k
        assert hue in css or hue in hub, (k, hue)
    import slip_modes
    assert landing_multi3.APP_SETS == slip_modes.PAYOUT_NOTE and landing_multi3.LINKED in hub
    s = text(page)
    ids = re.findall(r'class="ab-b" data-b="([a-z]+)"', s)
    assert ids == [b["id"] for b in DOC["builds"]] and ids[0] == "corr"                       # Correlated is the open one
    assert s.count('class="ab-p"') == len(ids) and s.count('class="ab-b"') == len(ids)
    assert re.search(r'data-b="corr"[^>]*aria-pressed="true"', s)
    for b in DOC["builds"]:
        p = re.search(rf'<div class="ab-p" id="ab-p-{b["id"]}".*?(?=<div class="ab-p"|</div></div>\n<p class="cap">)', s, re.S).group(0)
        assert all(landing_v3.esc(x["name"]) in p and f'{x["p"]}%' in p for x in b.get("legs") or []), b["id"]
        assert ("Why these go together" in p) == bool(b.get("pairs")), b["id"]
        if b.get("pairs"):
            assert landing_multi3.LINKED in p and landing_multi3.APP_SETS in p
            assert all(landing_v3.esc(x["text"]) in p for x in b["pairs"])


def test_correlated_never_claims_a_better_chance(page):
    w = words(text(page).encode())
    assert "Linked picks tend to hit together and miss together." in w and "That does not make a slip more likely to pay." in w
    for bad in (r"more likely to (?:hit|win|land|cash)", r"better (?:odds|chance)", r"higher (?:chance|payout)", r"boost", r"wins? more", r"pays? more"):
        assert not re.search(bad, w, re.I), bad


# ------------------------------------------------------------------------------------------------------------------ words

# what the earlier pass's rule refuses and this page says once on purpose: the app's own payout sentence (the brief asks for it)
SAID = (landing_multi3.APP_SETS, "That does not make a slip more likely to pay.")


def test_copy_keeps_the_landing_word_rules(page, monkeypatch):
    everything_on(monkeypatch)
    raw = build(page)
    w = words(raw)
    assert hits(w) == [], hits(w)
    rest = w
    for x in SAID:
        rest = rest.replace(x, "")
    assert not NEVER.search(rest), NEVER.search(rest)
    js = strip_js_comments(inline_js(raw))
    assert hits(js) == []
    low = w.lower()
    for bad in ("sure thing", "most accurate", "lock of", "hit rate", "guarantee", "free trial", "every line gets a letter", "win rate", "members have won",
                "hard rock", "research estimate", "pending", "updating", "thunderpick", "polymarket", "bovada"):
        assert bad not in low, bad
    for skip in landing_multi.LANDING_SKIP:
        assert skip not in low
    assert not re.search(r"\b(?:he|she|his|her|him|hers)\b", rest, re.I)
    assert "—" not in w                                              # no em dashes in copy
    dated = re.sub(r"Paying member, [A-Z][a-z]+ \d+, 2026", "", w)
    assert dated.count(f"on Whop, read {seo.WHOP_RATING[2]}.") == 1          # home-proof-1222: the day the Whop rating was read, said once
    assert set(re.findall(r"(?i)\b(?:dec|nov) \d{1,2}, 2026", dated.replace(f"on Whop, read {seo.WHOP_RATING[2]}.", ""))) == {"Dec 17, 2026"}
    assert w.count("Saved Dec 17, 2026. Lines move; the live board is inside.") >= 4
    assert w.count("A model estimate is a chance, not a promise.") >= 2 and "letter grade or Lean" in w
    s = raw.decode("utf-8")
    assert "{{" not in s and "<!--if:" not in s
    src = strip_js_comments((ROOT / "web/v3/landing-multi3.js").read_text(encoding="utf-8"))
    assert hits(src) == [] and not re.search(r"fetch\(|localStorage|sessionStorage|XMLHttpRequest|sendBeacon", src)


def test_head_plans_checkout_and_legal_links_are_the_earlier_pages(page, monkeypatch):
    monkeypatch.setenv("LANDING_PUBLIC_URL", "https://grader.example")
    new = text(page)
    monkeypatch.setenv("SCOUT_LANDING_MULTI3", "0")
    old = text(page)

    def head(s):
        h = s[:s.index("</head>")]
        return (re.findall(r"<title>.*?</title>", h), re.findall(r'<meta (?:name|property)="[^"]+" content="[^"]*">', h), re.findall(r'<link rel="(?:canonical|icon|manifest|apple-touch-icon)"[^>]*>', h))
    banner = '<meta name="apple-itunes-app" content="app-id=6849933534">'
    assert new.count(banner) == 1 and banner not in old
    assert head(new.replace(banner, "")) == head(old)
    grid = lambda s: re.search(r'<ul class="pk".*?</ul>', s, re.S).group(0)         # noqa: E731
    assert grid(new) == grid(old)
    foot = lambda s: re.search(r'<nav aria-label="Footer">.*?</nav>', s, re.S).group(0)  # noqa: E731
    # owner 2026-12-19: the third pass carries a "Free Discord" link (header + footer); everything else in the footer is the earlier page's
    DISCORD = '<a href="https://discord.gg/EDS8SapbtH" target="_blank" rel="noopener">Free Discord</a>'
    assert new.count(DISCORD) == 2 and DISCORD not in old
    APP = landing_multi3._APP % "iPhone app"
    assert foot(new).count(APP) == 1 and foot(new).replace(DISCORD, "").replace(APP, "") == foot(old) and "Not affiliated with" in new and "1-800-GAMBLER" in new
    assert set(re.findall(r'href="(https?://[^"]+)"', new)) - {"https://discord.gg/EDS8SapbtH", landing_multi3.STORE_URL} == set(re.findall(r'href="(https?://[^"]+)"', old)) - {u for u in re.findall(r'href="(https?://[^"]+)"', old) if "fonts.g" in u}
    assert plans.words() in re.sub(r"&#x27;", "'", new)


def test_seo_layer_reads_the_questions(page, monkeypatch):
    monkeypatch.setenv("SCOUT_SEO", "1")
    monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_NHL", "1")
    s = text(page)
    ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', s, re.S).group(1))
    kinds = {g["@type"]: g for g in ld["@graph"]}
    assert {"Organization", "WebSite", "SoftwareApplication", "FAQPage"} <= set(kinds)
    qs = [q["name"] for q in kinds["FAQPage"]["mainEntity"]]
    assert len(qs) == 13 and "What is Correlated?" in qs and "How does Auto-build work?" in qs and "What do the NHL boards show?" in qs


# ------------------------------------------------------------------------------------------------------------------ saved examples

def walk(x, path=""):
    if isinstance(x, dict):
        for k, v in x.items():
            yield f"{path}/{k}", v
            yield from walk(v, f"{path}/{k}")
    elif isinstance(x, list):
        for v in x:
            yield from walk(v, path)


def test_saved_examples_are_dated_after_the_fix_and_trimmed():
    assert DOC["screens"]["date"] == "Dec 17, 2026"
    assert {s["date"] for s in DOC["sets"].values()} == {"Dec 17, 2026"}
    keys = {k.rsplit("/", 1)[1] for k, _v in walk(DOC)}
    assert not keys & {"units", "stake", "record", "rank", "decision", "payout", "result", "outcome", "hit", "won_bet", "price", "multiplier", "all_hit", "ev"}
    rows = [r for s in DOC["sets"].values() for r in s["rows"]] + [x for b in DOC["builds"] for x in b.get("legs") or []] + list(DOC["cards"].values())
    for r in rows:
        assert 50 <= r["p"] < 64, (r["name"], r["p"])                  # ordinary examples, none of the numbers from before the fix
        assert r["side"] in ("over", "under") and r["g"] and r["line"] > 0
        assert not (r["sport"] == "nfl" and r["g"][0] == "A" and r["p"] > 62)
    assert {r["g"][0] for r in DOC["sets"]["nba"]["rows"]} >= {"A", "B", "C", "L"}        # letters and a Lean


def test_player_card_counts_match_its_bars_and_the_head_to_head_is_by_role(page):
    s = text(page)
    for k in ("nba", "nfl"):
        r = DOC["cards"][k]
        over = r["side"] == "over"
        for win, n in (("l5", 5), ("l10", 10), ("l20", 20)):
            last = [v for _d, v in r["games"]][-n:]
            got = sum((v > r["line"]) == over and v != r["line"] for v in last)
            assert got == r["hist"][win][r["side"]] and len(last) == r["hist"][win]["n"], (k, win)
    d = DOC["cards"]["cs2"]["duo"]
    assert len(d["rivals"]) == 5 and s.count('class="vs"') == 5
    assert landing_multi3.m2_role(d["role"]) & landing_multi3.m2_role(d["rivals"][0]["role"])       # the same role comes first
    assert f'>{DOC["cards"]["cs2"]["name"]}<' in s and "AWPer matchup" in s


def test_a_switched_off_app_leaves_no_line_slip_or_price(page, monkeypatch):
    ap, bk = landing_multi.apps(), landing_multi.books()
    monkeypatch.setattr(landing_multi, "apps", lambda: [a for a in ap if a[0] != "prizepicks"])
    monkeypatch.setattr(landing_multi, "books", lambda: [b for b in bk if b[0] != "draftkings"])
    s = text(page)
    assert '<button type="button" class="ab-b" data-b="top"' not in s and '<button type="button" class="ab-b" data-b="corr"' in s
    assert "<i>PP</i>" not in s and "DraftKings" not in words(s.encode())
    assert 'id="f-lines"' not in s                                    # its two graded tiles need both apps


# ------------------------------------------------------------------------------------------------------------------ the device pictures
# The member app as it is on 2026-12-17 (meter mark, matchup theme), rendered by the app itself from its own answers saved read-only
# (GET only) that day, the clock held at the last saved answer. Laptop: the NBA board at 1440 px (DAL at PHI, Underdog, the app's
# default order). Tablet: Ladd McConkey's card at 820 px. Phone tour at 390 px: the app bar and bottom tabs, the NBA board, LeBron
# James's card with Results, salazar's CS2 Head-to-head against the opposing AWPer, the Auto-build page. Removed before saving,
# nothing added: stake labels, notices, the break-even price, and every row or chip naming a book the landing never prints. The
# app's real menu tabs stay, "Public Record" among them. Pixels are invisible to the text checks here, so each file is pinned: a
# branch that swaps one reads the new picture at full size first. Scripts: cs2_scout_ops/logs/landing_1217 (render3.py, cut3.py).
CHECKED_PICTURES = {"web/landing/multi3-bar.webp": "34c544c148c9b331",
                    "web/landing/multi3-board.webp": "ebd25735266543c9",
                    "web/landing/multi3-build.webp": "d46dc3e547d3d7ba",
                    "web/landing/multi3-card.webp": "16d205743899c4bb",
                    "web/landing/multi3-h2h.webp": "112dcdc18afa4079",
                    "web/landing/multi3-laptop.webp": "84ab19c3a1faba67",
                    "web/landing/multi3-nav.webp": "f03323296c773350",
                    "web/landing/multi3-nav2.webp": "e808b72fd3247921",
                    "web/landing/multi3-tablet.webp": "83998de51657c907"}


@pytest.mark.parametrize("rel", list(CHECKED_PICTURES))
def test_device_pictures_are_the_checked_ones(rel):
    body = (ROOT / rel).read_bytes()
    assert hashlib.sha256(body).hexdigest()[:16] == CHECKED_PICTURES[rel], rel
    assert body[:4] == b"RIFF" and len(body) < 100_000
    assert "/" + rel[4:] in server.LANDING_IMAGES


def test_only_checked_pictures_ship_and_the_page_weighs_less_than_before(page):
    have = sorted(f"web/landing/{f.name}" for f in (ROOT / "web" / "landing").glob("multi3-*"))
    assert have == sorted(CHECKED_PICTURES)
    used = set(re.findall(r"/landing/(multi3-[a-z0-9-]+\.webp)", text(page)))
    assert used == {f.rsplit("/", 1)[1] for f in have}
    fonts = sum((ROOT / "web" / "v3" / "font" / f).stat().st_size for f in ("inter-latin.woff2", "manrope-latin.woff2"))
    total = sum((ROOT / f).stat().st_size for f in have) + fonts + len(build(page))
    assert total <= 762_000, total                                    # uncompressed page and all: under the earlier page's transfer


def test_one_self_contained_page(page):
    s = text(page)
    assert len(s.encode()) < 190_000
    assert not re.search(r"<script[^>]+src=|<link[^>]+stylesheet", s) and "fonts.googleapis" not in s and "fonts.gstatic" not in s
    ids = re.findall(r'\sid="([^"]+)"', s)
    assert len(ids) == len(set(ids))
    for ref in re.findall(r'aria-controls="([^"]+)"', s) + re.findall(r'aria-labelledby="([^"]+)"', s) + [h for h in re.findall(r'href="#([^"]+)"', s)]:
        assert ref in ids, ref
