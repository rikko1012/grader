"""start-v2-1221 (owner 2026-12-21: "we need a high converting landing page"): the rebuilt /start (start_v2.py) and its click
counter (landing_funnel.py).

- SCOUT_START_V2=0 or ?v=1 serves the 2026-12-19 page byte for byte, and those bytes are origin/main's (pinned below, read at
  a8f308fb9 before anything was changed); a failed v2 build serves it too;
- ?angle= picks one of a fixed set of headline pairs; the value is never printed, never part of a key; one body per angle key;
- Weekly first with its price in the button, Monthly second, both plain checkout links; a plan that is not offered is not shown;
- research wording only: no banned word anywhere in the served page (markup, labels, script and style included), no athlete,
  team, app or book name, every % is a saved row's own chance to 0.1%;
- the saved rows shown carry the letter today's cut-offs give their chance, and none is in a group the live model holds (sel-1);
- reviews: the Whop rating is a dated constant, the site's rating and quotes come from the published reviews, word for word;
- the counter keeps daily totals only, drops Global Privacy Control / Do Not Track, unknown values, other origins and floods,
  survives a corrupt file and a read-only data dir, and never loses a count under 700 at once;
- 700 visitors at once get one body per angle and build nothing."""
import hashlib
import http.client
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

import landing_funnel
import landing_multi as lm
import landing_multi2 as m2
import landing_multi3 as m3
import landing_v3
import legal
import plans
import seo
import server
import start_v2
import workspace_api
from tests.test_ad_page_1218 import WORDS
from tests.test_landing_v3 import JOIN, WEEK, get, review, seed, srv  # noqa: F401

V1_JOIN = "https://whop.com/checkout/plan_x"
REAL_SCHEDULE = landing_funnel._schedule
ANGLES = ("v4_check", "v4_byhand", "v4_proof")
# The 2026-12-19 page at origin/main a8f308fb9, built in pinned_v1() before this change touched anything: (bytes, sha256) of
# seo._build_start(V1_JOIN, (15, 5.0)), of the same with no reviews, and of seo.start_page(...) with the Whop Pixel on; then the
# template and style themselves (newlines normalised). They move only when someone changes that page on purpose.
V1_PIN = {"rated": (31179, "172fac8d094d86762bed8d48c1136bc8ad245f8956f93f2bb5c369221bbde150"),
          "plain": (30980, "19711584ae7c3f676da02dd7646ea0f75d6214fb2d466db3f751f3fa88d98114"),
          "pixel": (31972, "bab43cbe0c00631d3017a318c6c245ec377f95284c4f6742d9bbe7891cdc4d61"),
          "start.html": "60c99a5e121f5ddc0dfa1272af24a4df0737bda644e3f21aeef30c31448f634a",
          "start.css": "46fd554f17d07554d695796dfcef2c37bebc2c924927fd526fe3c0a7b62154a4"}

# Published-review shaped fixtures: one complete review the ad word rule drops, two that pass, one excerpt, one with markup.
RV = {"summary": {"count": 15, "average": 5.0, "breakdown": {"5": 15, "4": 0, "3": 0, "2": 0, "1": 0}}, "reviews": [
    review(1, "dropped", "This is the tool I was looking for. Nothing is perfect when it comes to gambling, but the stats and breakdowns are great."),
    review(2, "plain", "Never going to find a tool like this anywhere else."),
    review(3, "excerpt", "Love the stats and reasons behind each prop. Nothing guaranteed but my go to when you need a slip!"),
    review(4, "markup", "The cards explain every lean and the map numbers are easy to read on my phone. <script>x</script>", stars=4),
]}
QUOTE = "Love the stats and reasons behind each prop."


class Srv:
    """What the builder reads from the server module: the two checkout links."""
    landing_monthly_url = staticmethod(lambda: JOIN)
    landing_weekly_url = staticmethod(lambda: WEEK)


def production_flags(monkeypatch):
    """The running server's switches for what this page counts (apps, sports), as tests/test_landing_multi3.py sets them."""
    env = {}
    server.apply_default_flags(env)
    for k, v in env.items():
        if k.startswith(("SCOUT_BOOK_", "SCOUT_DFS_", "SCOUT_SEO")):
            monkeypatch.setenv(k, v)
    for k in ("SCOUT_SOCCER_ENABLED", "SCOUT_TENNIS_ENABLED", "SCOUT_DOTA_ENABLED", *(f"SCOUT_NEWSPORT_MEMBER_{s.upper()}" for s in m2.NEW)):
        monkeypatch.setenv(k, "1")


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    for k in ("SCOUT_START_V2", "SCOUT_START_PAGE", "PLANS_SHOW", "PLANS_HIDE", "LANDING_PUBLIC_URL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SCOUT_SEO", "1")
    monkeypatch.setenv("LANDING_MONTHLY_URL", JOIN)
    monkeypatch.setenv("LANDING_WEEKLY_URL", WEEK)
    monkeypatch.setattr(seo, "_CACHE", {})
    monkeypatch.setattr(seo, "_START2_FAIL", [0.0, 0.0])
    monkeypatch.setattr(start_v2, "_RV", [(object(), None)])
    monkeypatch.setattr(landing_funnel, "_schedule", lambda: None)      # no timer threads in tests; flush() is called by hand
    landing_funnel.reset()
    yield
    landing_funnel.reset()


def build(angle=None, doc=RV):
    return seo._build_start2(Srv, angle, doc).decode("utf-8")


def text(s):
    s = re.sub(r"(?s)<(script|style)\b.*?</\1>", " ", s)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s)).replace("&ldquo;", "“").replace("&rdquo;", "”").replace("&amp;", "&")


@pytest.fixture
def live(srv, monkeypatch):  # noqa: F811
    """The real server on a local port, signed-out visitor, fixture reviews in the shared store."""
    monkeypatch.setenv("SCOUT_SEO", "1")
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)
    monkeypatch.setattr(server, "ADMIN_TOKEN", "admin-token-1221")
    seed(srv, monkeypatch, None, rv=RV, recs=False)
    import reviews                                                       # the page of before reads the summary answer
    srv._store_result(("reviews_summary", reviews.GEN[0], str(reviews.db_path())), 200, json.dumps({"summary": RV["summary"]}).encode(), 600, 600)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()


def post(port, body, headers=None, path=landing_funnel.PATH):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    c.request("POST", path, body=body if isinstance(body, bytes) else json.dumps(body).encode(), headers=headers or {})
    r = c.getresponse()
    out = r.status, r.read()
    c.close()
    return out


def ev(e="view", a="none", pos="", plan="", v="v2"):
    return {"e": e, "v": v, "a": a, "pos": pos, "plan": plan}


def total(event=None):
    t = landing_funnel.admin_view()["totals"]
    return t.get(event, 0) if event else sum(t.values())


# ------------------------------------------------------------------------------------------ the page of before stays the page

def pinned_v1(monkeypatch):
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "0")
    monkeypatch.delenv("LANDING_PUBLIC_URL", raising=False)
    monkeypatch.setattr(landing_v3, "sports_on", lambda: ["cs2", "lol", "nba", "nfl"])
    monkeypatch.setattr(m2, "new_sports", lambda: [])


def test_v1_builder_output_is_origin_mains_byte_for_byte(monkeypatch):
    pinned_v1(monkeypatch)
    sha = lambda b: (len(b), hashlib.sha256(b).hexdigest())             # noqa: E731
    assert sha(seo._build_start(V1_JOIN, (15, 5.0))) == V1_PIN["rated"]
    assert sha(seo._build_start(V1_JOIN, None)) == V1_PIN["plain"]
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "1")
    assert sha(seo.start_page(V1_JOIN, (15, 5.0))) == V1_PIN["pixel"]
    for f in ("start.html", "start.css"):                                # the files v2 must leave alone
        assert hashlib.sha256((seo.WEB / f).read_bytes().replace(b"\r\n", b"\n")).hexdigest() == V1_PIN[f], f


def test_flag_off_or_v1_link_or_a_failed_build_serves_the_page_of_before(live, monkeypatch):
    v1 = seo.start_page(JOIN, (15, 5.0))                                 # the route's own v1 call: Monthly link, the site rating
    assert b"Every player stat line." in v1 and b"data-v=" not in v1
    st, _h, v2 = get(live, "/start")
    assert st == 200 and v2 != v1 and b'data-v="v2"' in v2
    for path in ("/start?v=1", "/start?v=1&angle=v4_check", "/start?angle=v4_check&v=1"):
        assert get(live, path)[2] == v1, path
    assert get(live, "/start?v=2")[2] == v2 and get(live, "/start?v=")[2] == v2
    monkeypatch.setenv("SCOUT_START_V2", "0")
    for path in ("/start", "/start?angle=v4_check"):
        assert get(live, path)[2] == v1, path
    monkeypatch.delenv("SCOUT_START_V2")
    assert get(live, "/start")[2] == v2
    monkeypatch.setattr(seo, "_CACHE", {})

    def broken(*a, **k):
        raise RuntimeError("template missing")
    tries, real = [], start_v2.build
    monkeypatch.setattr(start_v2, "build", lambda *a, **k: tries.append(1) or broken())
    st, h, body = get(live, "/start?angle=v4_check")
    assert st == 200 and body == v1 and "noindex" in h.get("x-robots-tag", "") and tries == [1]
    assert get(live, "/start?angle=v4_byhand")[2] == v1 and tries == [1]     # no new try for a few seconds: nothing piles up
    monkeypatch.setattr(start_v2, "build", real)                             # mended: the new page is back after the wait
    assert get(live, "/start")[2] == v1
    monkeypatch.setattr(seo, "_START2_FAIL", [0.0, 0.0])
    assert get(live, "/start")[2] == v2


def test_no_plan_to_offer_fails_the_build_so_the_page_of_before_serves(monkeypatch):
    monkeypatch.setenv("PLANS_SHOW", "yearly")
    with pytest.raises(ValueError):
        build()


# -------------------------------------------------------------------------------------------------------------- the angles

@pytest.mark.parametrize("angle", ANGLES + (None, "", "nope", "V4_CHECK", "none", "other", '"><script>alert(1)</script>'))
def test_headline_follows_the_angle_and_the_query_value_is_never_printed(angle):
    s = build(angle)
    t = text(s)
    a, b, sub = start_v2.ANGLES.get(angle, start_v2.DEFAULT)
    assert f'<h1 id="h1">{a} <span>{b}</span></h1>' in s and landing_v3.esc(sub) in s
    assert max(len(a), len(b)) <= 18                                     # each headline line fits a 390 px screen at 36 px
    key = angle if angle in ANGLES else "none" if angle in (None, "") else "other"
    assert f'data-angle="{key}"' in s and start_v2.angle_key(angle) == key
    if angle not in ANGLES and angle:
        assert s.replace('data-angle="other"', 'data-angle="none"') == build(None)   # nothing else differs: the value is nowhere
        assert "alert(1)" not in s
    assert (f"“{QUOTE}” Paying member, Nov 16, 2026" in t.split("Join for")[0]) == (angle == "v4_proof")
    assert "{{" not in s and "<!--if:" not in s
    assert f"<title>{start_v2.TITLE}</title>" in s and '<meta name="robots" content="noindex">' in s


def test_title_and_description_are_the_2026_12_19_pages(monkeypatch):
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "0")
    head = lambda s: re.search(r"(?s)<title>.*?<meta name=\"description\"[^>]*>", s).group(0)   # noqa: E731
    foot = lambda s: re.search(r"(?s)<footer\b.*?</footer>", s).group(0)                        # noqa: E731
    before = seo._build_start(JOIN, None).decode("utf-8")
    assert head(build()) == head(before)
    assert foot(build()) == foot(before) and "18+ only (21+ where local law requires)." in foot(before)   # the legal line, unchanged


# ------------------------------------------------------------------------------------------------------------------ wording

def test_no_banned_word_name_or_claim_anywhere_in_the_served_page(monkeypatch):
    production_flags(monkeypatch)
    assert (seo.AD_WORDS.pattern, seo.AD_WORDS.flags) == (WORDS.pattern, WORDS.flags)   # one word rule, kept in two places
    doc = m3.data()
    import book_providers as bp
    names = {r[k] for st in doc["sets"].values() for r in st["rows"] for k in ("name", "team", "match")}
    names |= {c[k] for c in doc["cards"].values() for k in ("name", "team", "match") if c.get(k)}
    names |= {x["label"] for st in doc["sets"].values() for r in st["rows"] for x in r.get("lines") or []}
    names |= {p["label"] for p in bp.providers().values()} | {lab for _a, lab in lm.apps() + lm.books()}
    names = {n for n in names if n and len(n) > 2}
    assert {"PrizePicks", "Underdog"} <= names and len(names) > 30
    codes = {r["opp"] for st in doc["sets"].values() for r in st["rows"]} | {c["opp"] for c in doc["cards"].values() if c.get("opp")}
    shown = {f'{r["p"]}%' for sp in seo.START_SPORTS for r in seo.start_rows(doc, sp)}
    for angle in ANGLES + (None,):
        s = build(angle)                                                  # the whole document: markup, labels, style, script
        t = text(s)
        assert not WORDS.search(s), (angle, WORDS.search(s))
        for bad in ("hit rate", "hit-rate", "no bet", "guarantee", "free money", "win rate", "roi", "units", "record",
                    "accura", "profit", "income", "21+", "1-800", "trial", "yearly", "promo", "refund"):
            assert bad not in t.split("18+ only")[0].lower(), (angle, bad)
        assert "18+ only (21+ where local law requires)." in t            # the legal line stays, in the footer only
        assert not re.search(r"\btry\b", t, re.I)
        for n in names:
            assert n not in s, (angle, n)                                 # no athlete, team, matchup, app or book
        for c in codes:
            assert not re.search(rf"\b{re.escape(c)}\b", t), (angle, c)
        pcts = re.findall(r"\d+(?:\.\d+)?\s?%", t)
        assert pcts and set(pcts) <= shown and all(re.fullmatch(r"\d+\.\d%", p) for p in pcts), set(pcts) - shown
        assert "Lean Over" in t or "Lean Under" in t
        assert "<img" not in s and ".webp" not in s and "multi3-" not in s   # no saved screen: they carry a name and a face


# -------------------------------------------------------------------------------------------------------------- the offer

def links(s):
    return [(m.group(1), m.group(0)) for m in re.finditer(r'<a\b[^>]*\bhref="([^"]+)"[^>]*>', s)]


def test_weekly_is_the_first_ask_monthly_the_second_and_every_link_is_plain_and_counted():
    s = build("v4_check")
    t = text(s)
    wk, mo = landing_v3.esc(WEEK), landing_v3.esc(JOIN)
    pos = lambda tag: (re.search(r'data-pos="([^"]*)"', tag).group(1), re.search(r'data-plan="([^"]*)"', tag).group(1))   # noqa: E731
    out = links(s)
    assert sorted(pos(tag) for href, tag in out if href == wk) == [("final", "weekly"), ("hero", "weekly"), ("plans_weekly", "weekly"), ("sticky", "weekly")]
    assert sorted(pos(tag) for href, tag in out if href == mo) == [("final", "monthly"), ("hero", "monthly"), ("plans_monthly", "monthly")]
    assert all('data-ev="join_click"' in tag for href, tag in out if href in (wk, mo))
    disc = [tag for href, tag in out if href == start_v2.DISCORD]
    assert len(disc) == 3 and all('data-ev="discord_click"' in tag and 'target="_blank"' in tag and 'rel="noopener"' in tag for tag in disc)
    # nothing else leaves the site, and nothing but those links is counted as a Join or Discord click
    assert {href for href, _t in out if href.startswith("http")} == {wk, mo, start_v2.DISCORD}
    assert s.count('data-ev="join_click"') == 7 and s.count('data-ev="discord_click"') == 3
    assert "onclick" not in s and "preventDefault()" not in s.split("keydown")[0]          # Join is a plain link
    w, m = plans.get("weekly"), plans.get("monthly")
    assert plans.price_text(w) == "$9.99 a week" and plans.price_text(m) == "$24.99 a month"
    assert t.count("Join for $9.99 a week →") == 2 and t.count("Prefer monthly? $24.99 a month →") == 2
    assert "Renews weekly · Cancel anytime · Every sport included" in t and "Renews weekly · Cancel anytime Prefer" in t
    assert "Lowest commitment Weekly $9.99 /week Renews weekly until you cancel. Join weekly" in t
    assert "Monthly $24.99 /month Renews monthly until you cancel. Join monthly" in t
    assert "$9.99/week · Cancel anytime Join weekly" in t                                  # the phone bar
    assert "Weekly is $9.99 a week. Monthly is $24.99 a month. Both open the same Prop Grader" in t
    assert "Check out on Whop Weekly or Monthly. Cancel anytime from your Whop account." in t
    assert f"The 1Time Esports Discord is free to join. {seo.DISCORD_MEMBERS} members. Open the free Discord" in t
    assert set(re.findall(r"\$\d[\d,.]*", t)) == {"$9.99", "$24.99"}                       # no other price, no per-day figure
    for p in plans.PLANS:
        if p.key not in ("weekly", "monthly"):
            assert p.plan_id not in s, p.key                                               # never the trial or any other plan
    assert s.index('id="hero-join"') < s.index('id="demo"') < s.index('id="reviews"') < s.index('id="plans"') < s.index('id="fin-join"')
    assert 'class="top"' in s and ">Sign in</a>" in s and "Join" not in s[s.index('<header class="top">'):s.index("</header>")]


@pytest.mark.parametrize("hide,first,gone", [("weekly", "monthly", "weekly"), ("monthly", "weekly", "monthly")])
def test_a_plan_that_is_not_offered_is_not_shown(monkeypatch, hide, first, gone):
    monkeypatch.setenv("PLANS_HIDE", hide)
    s = build("v4_check")
    t = text(s)
    p, url = plans.get(first), {"weekly": WEEK, "monthly": JOIN}
    assert landing_v3.esc(url[gone]) not in s and f'data-plan="{gone}"' not in s and "Prefer monthly" not in t
    assert s.count(f'href="{landing_v3.esc(url[first])}"') == 4 and s.count('data-ev="join_click"') == 4
    assert t.count(f"Join for {plans.price_text(p)} →") == 2 and f"Renews {first} · Cancel anytime · Every sport included" in t
    assert "Lowest commitment" not in t and s.count('<div class="pl') == 1 and plans.get(gone).label not in t
    assert f"{p.label} is {plans.price_text(p)}. It opens the full Prop Grader" in t and "The full Prop Grader. For each graded line" in t
    assert f"{plans.money(p.price_cents)}/{p.period} · Cancel anytime Join {first}" in t


# ---------------------------------------------------------------------------------------------------------------- the demo

def test_rows_are_the_saved_rows_the_card_row_first_with_its_own_last_ten_games():
    doc = m3.data()
    s = build()
    t = text(s)
    for sp, n, more in (("nba", 5, "Show 2 more"), ("nfl", 3, None), ("cs2", 3, None)):
        start = s.index(f'id="st-p-{sp}"')
        panel = s[start:min(s.index(x, start + 1) for x in ('role="tabpanel"', '<p class="leg">') if x in s[start + 1:])]
        rows = seo.start_rows(doc, sp)
        assert len(rows) == n == panel.count('<li class="r">') and all((sp, r["stat"]) not in seo.START_HELD for r in rows)
        assert (more in panel) if more else ("all-b" not in panel)
        assert all(seo._start_row(landing_v3.esc, r) in panel for r in rows)               # the 2026-12-19 row markup, unchanged
        card = doc["cards"][sp]
        ordered, same = start_v2._ordered(doc, sp)
        if sp == "cs2":                                                                    # its saved card is a Kills line (held)
            assert same is None and ordered == rows and 'class="rp"' not in panel and "bars" not in panel and 'class="rows hp' not in panel
            continue
        first = panel[panel.index('<li class="r">'):]
        assert first.startswith(seo._start_row(landing_v3.esc, ordered[0]) + '<li class="rp">')
        assert all(ordered[0][k] == card[k] for k in ("stat", "per", "line", "side", "p", "g", "proj"))
        vals = [v for _d, v in card["games"][-10:]]
        over = card["side"] == "over"
        k = sum((v > card["line"]) if over else (v < card["line"]) for v in vals)
        assert k == ordered[0]["hist"]["l10"][card["side"]]                                 # the chart agrees with the row's L10
        srt = sorted(vals)
        say = (f'{"Over" if over else "Under"} {lm._num(card["line"])} {k} of 10 · Average {lm._num(round(sum(vals) / 10, 1))} · '
               f'Median {lm._num((srt[4] + srt[5]) / 2)}')
        assert say in text(panel) and f'{card["stat"]}, {card["per"]}' in text(panel)
        assert re.findall(r"<li class=\"(?:on|off|pu)\"[^>]*><b>([^<]+)</b>", panel) == [lm._num(v) for v in vals]   # oldest first
        chart = panel[panel.index('<li class="rp">'):panel.index("</ol>")]
        assert chart.count('<li class="on"') == k and chart.count('<li class="off"') == 10 - k
        assert re.findall(r"<small>([^<]+)</small></li>", chart) == [d for d, _v in card["games"][-10:]][::2]   # a date under every second bar
        assert f'data-l="Line {lm._num(card["line"])}"' in chart and "Solid bars: games on the model’s side of the line." in text(panel)
        assert f'aria-label="The last 10 games against the line {lm._num(card["line"])}, oldest first."' in panel
    assert "Over 5.5 6 of 10 · Average 5.9 · Median 6" in t and "Under 5.5 8 of 10 · Average 3.6 · Median 4" in t
    assert f'Examples from the member board, {doc["screens"]["date"]}. Player and team names are left off this page; members see the full row. ' \
           f'{m3.MOVES} {m3.CHANCE}' in t
    assert "Which sport do you follow most?" in t and "L5 · L10 · L20: recent games on the model’s side of the line." in t


def test_chart_is_left_out_when_it_could_disagree_with_its_row():
    doc = m3.data()
    rows, card = start_v2._ordered(doc, "nba")
    esc = landing_v3.esc
    assert start_v2._chart(esc, rows[0], card)
    assert start_v2._chart(esc, rows[0], dict(card, games=card["games"][-9:])) == ""          # fewer than 10 saved games
    assert start_v2._chart(esc, rows[0], dict(card, games=card["games"][:-1] + [["Dec 15", 1.0]])) == ""   # count differs from L10
    assert start_v2._chart(esc, rows[0], dict(card, games=None)) == "" and start_v2._chart(esc, rows[0], None) == ""
    other = dict(doc, cards=dict(doc["cards"], nba=dict(card, line=6.5)))                    # the card is no longer one of the rows
    assert start_v2._ordered(other, "nba") == (seo.start_rows(doc, "nba"), None)


def test_every_shown_letter_is_what_todays_cut_offs_give_its_saved_chance():
    """The saved rows must not disagree with the label the live board prints today. Held groups (sel-1) are not shown at all
    (tests/test_start_page_1219.py ties seo.START_HELD to the live sel-1 lists); every other shown row's letter is recomputed
    here from its saved chance with the live cut-offs. The sports cut-offs are read as text: tests never import the sports package."""
    import grader
    src = (Path(seo.__file__).parent / "sports" / "model" / "grade_policy.py").read_text(encoding="utf-8")
    lo, hi = (float(x) for x in re.search(r"^BE_LOW, BE_HIGH = ([\d.]+), ([\d.]+)$", src, re.M).groups())
    assert re.search(r'^BANDS = \(\("A", 0\.60\), \("B", BE_HIGH\), \("C", BE_LOW\)\)$', src, re.M)
    sports = lambda p: "A" if p >= 0.60 else "B" if p >= hi else "C" if p >= lo else "Lean"   # noqa: E731
    cs2 = lambda p: (lambda g: "Lean" if g == "C" else g)(grader.grade_from_p(p))            # noqa: E731  (under 55%: no letter)
    seen = 0
    for sp in seo.START_SPORTS:
        for r in seo.start_rows(m3.data(), sp):
            want = (cs2 if sp == "cs2" else sports)(r["p"] / 100)
            assert r["g"] == want, (sp, r["stat"], r["p"], r["g"], want)
            assert r["p"] < 85                                                               # far under the self-audit hold (85%+)
            seen += 1
    assert seen == 11


# ----------------------------------------------------------------------------------------------------------------- reviews

def test_review_quotes_follow_the_rule_and_print_word_for_word():
    bits = start_v2.review_bits(RV)
    assert bits["n"] == 15 and bits["avg"] == 5.0
    assert [c[1] for c in bits["cards"]] == ["The cards explain every lean and the map numbers are easy to read on my phone. <script>x</script>",
                                              "Never going to find a tool like this anywhere else.", QUOTE]
    assert [c[3] for c in bits["cards"]] == [False, False, True] and bits["quote"] == (QUOTE, "Nov 16, 2026")
    assert all(not WORDS.search(c[1]) for c in bits["cards"])
    s = build("v4_proof")
    t = text(s[s.index('id="reviews"') - 20:s.index("</section>", s.index('id="reviews"'))])
    assert "<script>x</script>" not in s and "&lt;script&gt;x&lt;/script&gt;" in s          # a member's text is escaped, never run
    assert "gambling" not in s
    assert "Member reviews What members say. ★★★★★ 4.83 out of 5 670 reviews on Whop Read Dec 21, 2026" in t
    assert "★★★★★ 5.0 out of 5 15 member reviews on this site Read all 15 reviews" in t
    assert f"Rated 5 out of 5 “{QUOTE}” Paying member, Nov 16, 2026 Full review" in t and "Rated 4 out of 5 “The cards explain" in t
    assert t.rstrip().endswith("The Whop rating is for the whole membership, which includes Prop Grader. Quotes are from this site’s "
                               "published reviews, word for word.")
    pill = text(s[s.index('class="pill"') - 3:s.index("<h1")])
    assert pill.strip() == "★ Rated 4.83 out of 5 from 670 reviews on Whop 4.83 · 670 reviews on Whop" and 'class="pill" href="#reviews"' in s
    # with nothing dropped by the word rule, the cards are landing_v3.wall's own markup
    plain = {"summary": RV["summary"], "reviews": RV["reviews"][1:]}
    cards = "".join(start_v2._card(landing_v3.esc, *c) for c in start_v2.review_bits(plain)["cards"])
    assert cards == landing_v3.wall(plain, stars=True)[1] and cards.count("<li>") == 3
    # the hero quote: the most product words among quotes of 90 characters or fewer; none qualifies = no line
    long = {"summary": RV["summary"], "reviews": [RV["reviews"][3]]}
    assert start_v2.review_bits(long)["quote"] is None and 'class="hq"' not in build("v4_proof", long)
    assert 'class="hq"' not in build("v4_check")


def test_review_empty_states(monkeypatch):
    few = {"summary": {"count": 4, "average": 5.0}, "reviews": RV["reviews"]}
    s, t = build(doc=few), text(build(doc=few))                                              # under 10 reviews: no site average
    assert "670 reviews on Whop" in t and "member reviews on this site" not in t and "Never going to find" in t
    s, t = build(doc=None), text(build(doc=None))                                            # no reviews at all: the Whop tile only
    assert 'id="reviews"' in s and "670 reviews on Whop" in t and "Paying member" not in t and "word for word" not in t
    assert t.count("The Whop rating is for the whole membership, which includes Prop Grader.") == 1
    monkeypatch.setattr(seo, "WHOP_RATING", None)
    s = build(doc=RV)
    t = text(s)                                                                              # no Whop constant: the 2026-12-19 pill
    assert "on Whop Read" not in t and "Whop rating" not in t and "★ Rated 5.0 out of 5 from 15 member reviews" in t
    assert "15 member reviews on this site" in t and "Quotes are from this site’s published reviews, word for word." in t
    s = build("v4_proof", None)                                                              # nothing at all: no pill, no section
    assert 'id="reviews"' not in s and 'class="pill"' not in s and 'class="hq"' not in s and "Check the numbers first." in s


# ------------------------------------------------------------------------------------------------- one body per angle, kept

def test_one_kept_body_per_angle_key_and_a_new_one_when_the_reviews_change(srv, monkeypatch):  # noqa: F811
    seed(srv, monkeypatch, None, rv=RV, recs=False)
    ranked, real = [], landing_v3._ranked
    monkeypatch.setattr(landing_v3, "_ranked", lambda doc: ranked.append(1) or real(doc))
    k1, b1 = seo.start2_page(srv, "v4_check")
    k2, b2 = seo.start2_page(srv, "v4_proof")
    assert b1 != b2 and k1 != k2 and seo.start2_page(srv, "v4_check")[1] is b1
    assert b'data-angle="v4_check"' in b1 and b'data-angle="v4_proof"' in b2 and QUOTE.encode() in b2
    seen = {seo.start2_page(srv, raw) for raw in ("x", "y" * 500, "<b>", "V4_PROOF")}        # any unknown value: one key, one body
    assert len(seen) == 1 and b'data-angle="other"' in next(iter(seen))[1]
    assert all("yyyy" not in str(k) and "<b>" not in str(k) and "V4_PROOF" not in str(k) for k, _b in seen)
    assert seo.start2_page(srv, None)[0] == seo.start2_page(srv, "")[0] != next(iter(seen))[0]
    assert len(ranked) == 1 and len(seo._CACHE) == 4                                         # reviews digested once, four bodies
    # a new review (the shared answer is replaced): a new key and body; the old angle bodies are not served again
    more = {"summary": {"count": 16, "average": 4.9}, "reviews": RV["reviews"]}
    srv._store_result(landing_v3._reviews_key(), 200, json.dumps(more).encode(), 600, 600)
    k3, b3 = seo.start2_page(srv, "v4_check")
    assert k3 != k1 and b"16 member reviews on this site" in b3 and len(ranked) == 2
    # the pixel is added once, as on every public page
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "1")
    k4, b4 = seo.start2_page(srv, "v4_check")
    assert k4 != k3 and b4.count(landing_v3.WHOP_PIXEL.encode()) == 1 and b4.replace(landing_v3.WHOP_PIXEL.encode(), b"") == b3


def test_700_visitors_across_the_angles_get_one_body_each_and_build_nothing(live, monkeypatch):
    builds, ranked, reads, real, rk = [], [], [], start_v2.build, landing_v3._ranked
    monkeypatch.setattr(start_v2, "build", lambda *a, **k: builds.append(1) or real(*a, **k))
    monkeypatch.setattr(landing_v3, "_ranked", lambda doc: ranked.append(1) or rk(doc))
    monkeypatch.setattr(workspace_api, "snapshot", lambda *a, **k: reads.append(1) or {"body": None})
    paths = ["/start", "/start?angle=v4_check", "/start?angle=v4_byhand", "/start?angle=v4_proof", "/start?angle=zzz"]
    want = {}
    for p in paths:
        st, h, want[p] = get(live, p)
        assert st == 200 and b"Which sport do you follow most?" in want[p] and "noindex" in h.get("x-robots-tag", "")
    assert len(set(want.values())) == 5 and len(builds) == 5 and len(ranked) == 1
    for p in paths[1:4]:
        assert f'data-angle="{p.split("=")[1]}"'.encode() in want[p]

    def one(i):
        p = paths[i % 5] if i % 7 else f"/start?angle=junk{i}"                               # a spread of made-up values too
        for attempt in range(3):
            try:
                return p, get(live, p)
            except OSError:
                time.sleep(0.2 * (attempt + 1))
        return p, get(live, p)

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=700) as pool:
        out = list(pool.map(one, range(700)))
    took = time.time() - t0
    assert all(st == 200 for _p, (st, _h, _b) in out)
    for p, (_st, _h, body) in out:
        assert body == want[p if p in want else "/start?angle=zzz"], p                       # never another visitor's angle
    assert len(builds) == 5 and len(ranked) == 1 and reads == []                             # built nothing, read no board
    assert len(seo._CACHE) <= 6 and took < 60, took
    etag = out[1][1][1].get("etag")
    assert etag and get(live, out[1][0], {"If-None-Match": etag})[0] == 304


# ------------------------------------------------------------------------------------------------------------ the counter

@pytest.mark.parametrize("doc,ok", [
    (ev("view"), True), (ev("sport_tap", "v4_check"), True), (ev("rows_more", "other"), True), (ev("discord_click", "v4_proof"), True),
    (ev("join_click", "v4_byhand", "hero", "weekly"), True), (ev("join_click", "none", "sticky", "monthly"), True),
    (ev("join_click", "none", "plans_weekly", "weekly"), True), (ev("join_click", "none", "plans_monthly", "monthly"), True),
    (ev("join_click", "none", "final", "monthly"), True), (ev("view", v="v1"), True),
    (ev("join_click", "none", "plans_weekly", "monthly"), False), (ev("join_click", "none", "", "weekly"), False),
    (ev("join_click", "none", "hero", ""), False), (ev("join_click", "none", "hero", "yearly"), False),
    (ev("join_click", "none", "header", "weekly"), False), (ev("view", "none", "hero", "weekly"), False),
    (ev("view", "v4_new"), False), (ev("view", "<script>"), False), (ev("purchase"), False), (ev("view", v="v3"), False),
    ({**ev("view"), "ip": "1.2.3.4"}, False), ({**ev("view"), "ua": "x"}, False), ({"e": "view"}, False),
    ({"e": ["view"], "v": "v2", "a": "none"}, False), ({"e": "view", "v": "v2", "a": "none", "pos": 1}, False),
    ([ev("view")], False), ("view", False), (None, False), (7, False)])
def test_only_whitelisted_values_are_counted(doc, ok):
    assert (landing_funnel.clean(doc) is not None) == ok
    assert landing_funnel.record(json.dumps(doc).encode(), "10.0.0.1", {}) == ("ok" if ok else "bad")
    assert total() == (1 if ok else 0)


def test_daily_totals_only_and_privacy_signals_origins_and_junk_are_dropped(tmp_path):
    rec = landing_funnel.record
    for _ in range(3):
        assert rec(json.dumps(ev("view", "v4_check")).encode(), "10.0.0.1", {"Host": "propsgrader.com", "Origin": "https://propsgrader.com"}) == "ok"
    assert rec(json.dumps(ev("join_click", "v4_check", "hero", "weekly")).encode(), "10.0.0.2", {"User-Agent": "UA-secret", "Cookie": "c=secret",
                                                                                                  "Referer": "https://ref.example/secret"}) == "ok"
    assert rec(json.dumps(ev("view")).encode(), "10.0.0.3", {"Sec-GPC": "1"}) == "private"
    assert rec(json.dumps(ev("view")).encode(), "10.0.0.3", {"DNT": "1"}) == "private"
    assert rec(json.dumps(ev("view")).encode(), "10.0.0.3", {"DNT": "0"}) == "ok"
    assert rec(json.dumps(ev("view")).encode(), "10.0.0.3", {"Host": "propsgrader.com", "Origin": "https://evil.example"}) == "origin"
    assert rec(json.dumps(ev("view")).encode(), "10.0.0.3", {"Sec-Fetch-Site": "cross-site"}) == "origin"
    # the same site under its other names is not "another origin": the canonical host, a port-443 or mixed-case Host, a proxy's Host
    for hdr in ({"Host": "cs2-scout.onrender.com", "Origin": "https://propsgrader.com"}, {"Host": "PropsGrader.com:443", "Origin": "https://propsgrader.com"},
                {"Host": "10.2.3.4:10000", "X-Forwarded-Host": "cs2-scout.onrender.com", "Origin": "https://cs2-scout.onrender.com"}):
        assert landing_funnel.same_origin(hdr), hdr
    for hdr in ({"Host": "propsgrader.com", "Origin": "https://propsgrader.com.evil.example"}, {"Host": "propsgrader.com", "Origin": "null"},
                {"Host": "propsgrader.com", "Origin": "https://[bad"}):
        assert not landing_funnel.same_origin(hdr), hdr
    for junk in (b"", b"{", b"\xff\xfe", b"[" * 200, b'{"e":"view","v":"v2","a":"none","pos":"","plan":"","x":"' + b"y" * 100 + b'"}'):
        assert rec(junk, "10.0.0.4", {}) == "bad"
    assert landing_funnel.flush() is True
    raw = (tmp_path / landing_funnel.FILE).read_text(encoding="utf-8")
    day = time.strftime("%Y-%m-%d", time.gmtime())
    assert json.loads(raw)["days"] == {day: {"v2|none|view||": 1, "v2|v4_check|join_click|hero|weekly": 1, "v2|v4_check|view||": 3}}
    for secret in ("10.0.0", "UA-secret", "secret", "ref.example", "propsgrader.com"):
        assert secret not in raw                                         # no address, user agent, cookie, referrer or host
    assert list(tmp_path.glob("*.tmp")) == []                            # the temp file was renamed into place
    view = landing_funnel.admin_view()
    assert view["totals"] == {"view": 4, "join_click": 1} and view["storage"]["pending"] is False and view["storage"]["error"] is None
    [d] = view["days"]
    pg = {(p["variant"], p["angle"]): p for p in d["pages"]}[("v2", "v4_check")]
    assert d["date"] == day and pg["views"] == 3 and pg["join_weekly"] == 1 and pg["join_by_position"] == {"hero": 1}
    assert "10.0.0" not in json.dumps(view)


def test_rate_limit_is_per_address_in_memory_and_resets_each_minute(monkeypatch):
    now = [1_000_000.0]
    monkeypatch.setattr(landing_funnel, "_minute", lambda: int(now[0] // 60))
    body = json.dumps(ev("sport_tap")).encode()
    got = [landing_funnel.record(body, "10.9.9.9", {}) for _ in range(landing_funnel.PER_MIN + 25)]
    assert got.count("ok") == landing_funnel.PER_MIN and got[-25:] == ["rate"] * 25
    assert landing_funnel.record(body, "10.9.9.8", {}) == "ok"            # another address is not held back
    now[0] += 61
    assert landing_funnel.record(body, "10.9.9.9", {}) == "ok" and list(landing_funnel._RATE["hits"]) == ["10.9.9.9"]
    assert total() == landing_funnel.PER_MIN + 2
    monkeypatch.setattr(landing_funnel, "RATE_MAX", 3)                    # the address table is bounded
    now[0] += 61
    assert [landing_funnel.record(body, f"10.1.1.{i}", {}) for i in range(5)] == ["ok", "ok", "ok", "rate", "rate"]


def test_corrupt_file_read_only_dir_and_restart(tmp_path, monkeypatch):
    f = tmp_path / landing_funnel.FILE
    body = json.dumps(ev("view")).encode()
    f.write_bytes(b'{"days": {"2026-12-20": {"v2|none|view||": 5')        # cut off mid-write by something else
    assert landing_funnel.record(body, "10.0.0.1", {}) == "ok" and total() == 1
    assert not f.exists() and (tmp_path / (landing_funnel.FILE + ".corrupt")).exists()       # set aside, never fatal
    assert landing_funnel.flush() is True and json.loads(f.read_text())["days"]
    # a tampered file: unknown days, keys and counts are left out when it is read back
    day = time.strftime("%Y-%m-%d", time.gmtime())
    f.write_text(json.dumps({"days": {day: {"v2|none|view||": 4, "v2|<b>|view||": 9, "v2|none|view||x": 2, "v2|none|rows_more||": -3,
                                            "v2|none|sport_tap||": "7"}, "yesterday": {"v2|none|view||": 1}, "2026-12-01": "x"}}))
    landing_funnel.reset()                                                # a restart: the file's totals are read back first
    assert landing_funnel.record(body, "10.0.0.1", {}) == "ok"
    assert landing_funnel.admin_view()["days"][0]["rows"] == [{"variant": "v2", "angle": "none", "event": "view", "position": "", "plan": "", "count": 5}]
    # a data dir that cannot be written: counting goes on in memory, the admin answer says so, nothing raises
    real = landing_funnel.os.replace

    def denied(*a, **k):
        raise PermissionError("read-only file system")
    monkeypatch.setattr(landing_funnel.os, "replace", denied)
    assert landing_funnel.flush() is False and landing_funnel.record(body, "10.0.0.1", {}) == "ok"
    view = landing_funnel.admin_view()
    assert view["totals"] == {"view": 6} and view["storage"]["pending"] is True and "PermissionError" in view["storage"]["error"]
    assert list(tmp_path.glob("*.tmp")) == [] and json.loads(f.read_text())["days"][day]["v2|none|view||"] == 4   # the old file is whole
    monkeypatch.setattr(landing_funnel.os, "replace", real)
    assert landing_funnel.flush() is True and json.loads(f.read_text())["days"][day] == {"v2|none|view||": 6}
    # a file that exists but cannot be read is never written over; once it reads again its totals are added, none lost
    landing_funnel.reset()
    read = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda self: (_ for _ in ()).throw(PermissionError("denied")))
    assert landing_funnel.record(body, "10.0.0.1", {}) == "ok" and landing_funnel.flush() is False and total() == 1
    monkeypatch.setattr(Path, "read_bytes", read)
    assert json.loads(f.read_text())["days"][day] == {"v2|none|view||": 6}
    assert landing_funnel.flush() is False                               # the read is tried again only after a wait
    landing_funnel._ST["read_after"] = 0.0
    assert landing_funnel.flush() is True and json.loads(f.read_text())["days"][day] == {"v2|none|view||": 7}


def test_the_timer_writes_the_file_once_after_counting(tmp_path, monkeypatch):
    monkeypatch.setattr(landing_funnel, "_schedule", REAL_SCHEDULE)       # the real one-shot timer
    monkeypatch.setattr(landing_funnel, "FLUSH_S", 0.05)
    started = threading.active_count()
    for _ in range(20):
        assert landing_funnel.record(json.dumps(ev("view")).encode(), "10.0.0.1", {}) == "ok"
    assert threading.active_count() <= started + 1                        # one pending write, however many events
    for _ in range(100):
        if (tmp_path / landing_funnel.FILE).exists():
            break
        time.sleep(0.02)
    assert sum(json.loads((tmp_path / landing_funnel.FILE).read_text())["days"].popitem()[1].values()) == 20
    landing_funnel.reset()


def test_post_route_body_cap_switches_privacy_headers_and_admin_read(live, monkeypatch):
    assert post(live, ev("view", "v4_check")) == (204, b"")
    assert post(live, ev("join_click", "v4_check", "hero", "weekly"), {"Origin": f"http://127.0.0.1:{live}"}) == (204, b"")
    assert total() == 2
    for hdr in ({"Sec-GPC": "1"}, {"DNT": "1"}, {"Origin": "https://evil.example"}, {"X-Load-Test": "admin-token-1221"}):
        assert post(live, ev("view"), hdr) == (204, b"")                 # the same answer, nothing counted
    assert post(live, b"not json") == (204, b"") and post(live, ev("view", "made_up")) == (204, b"") and post(live, b"") == (204, b"")
    assert total() == 2
    st, body = post(live, b"x" * (landing_funnel.MAX_BODY + 1))
    assert st == 413 and total() == 2                                    # over the cap: refused unread
    assert post(live, json.dumps(ev("view")).encode().ljust(landing_funnel.MAX_BODY))[0] == 204 and total() == 3
    # the admin read: the token every /admin route takes; nothing without it
    assert get(live, landing_funnel.ADMIN_PATH)[0] != 200 and get(live, landing_funnel.ADMIN_PATH + "?token=wrong")[0] != 200
    st, _h, body = get(live, landing_funnel.ADMIN_PATH, {"X-Admin-Token": "admin-token-1221"})
    doc = json.loads(body)
    assert st == 200 and doc["totals"] == {"view": 2, "join_click": 1}
    pages = {p["angle"]: p for p in doc["days"][0]["pages"]}
    assert pages["v4_check"]["join_by_position"] == {"hero": 1} and pages["v4_check"]["views"] == 1 and pages["none"]["views"] == 1
    assert "127.0.0.1" not in body.decode()
    # switched off (the page of before sends nothing): the route is the unknown POST it was
    for k in ("SCOUT_START_V2", "SCOUT_START_PAGE", "SCOUT_SEO"):
        monkeypatch.setenv(k, "0")
        assert post(live, ev("view"))[0] == 403 and total() == 3
        monkeypatch.delenv(k) if k != "SCOUT_SEO" else monkeypatch.setenv(k, "1")
    assert post(live, ev("view"))[0] == 204 and total() == 4


def test_700_posts_at_once_lose_no_count_and_the_page_still_serves(live, tmp_path, monkeypatch):
    positions = [("hero", "weekly"), ("sticky", "weekly"), ("plans_weekly", "weekly"), ("plans_monthly", "monthly"), ("final", "monthly")]

    def one(i):
        doc = ev("join_click", ANGLES[i % 3], *positions[i % 5]) if i % 2 else ev("view", ANGLES[i % 3])
        hdr = {"X-Forwarded-For": f"10.{i // 250}.{i % 250}.7"}           # 700 visitors: the last hop is the address counted
        for attempt in range(3):
            try:
                return post(live, doc, hdr)[0]
            except OSError:
                time.sleep(0.2 * (attempt + 1))
        return post(live, doc, hdr)[0]

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=700) as pool:
        out = list(pool.map(one, range(700)))
    took = time.time() - t0
    assert out == [204] * 700 and took < 60, took
    view = landing_funnel.admin_view()
    assert view["totals"] == {"view": 350, "join_click": 350}             # every one counted once
    assert sum(r["count"] for d in view["days"] for r in d["rows"]) == 700
    assert landing_funnel.flush() is True
    saved = json.loads((tmp_path / landing_funnel.FILE).read_text())["days"]
    assert sum(n for ks in saved.values() for n in ks.values()) == 700 and len(next(iter(saved.values()))) <= 18
    assert get(live, "/start?angle=v4_check")[0] == 200
    # one address flooding is cut off at the limit; everyone else is still counted
    monkeypatch.setattr(landing_funnel, "_minute", lambda: 1)
    flood = [post(live, ev("view"), {"X-Forwarded-For": "10.250.0.1"})[0] for _ in range(landing_funnel.PER_MIN + 10)]
    assert flood == [204] * len(flood) and total() == 700 + landing_funnel.PER_MIN


def test_the_page_and_its_counter_work_under_the_content_security_policy(live, monkeypatch):
    monkeypatch.setenv("SCOUT_CSP", "1")
    st, h, body = get(live, "/start?angle=v4_check")
    policy = h["content-security-policy"]
    s = body.decode("utf-8")
    assert st == 200 and "script-src 'self' 'unsafe-inline'" in policy and "connect-src 'self'" in policy
    assert not re.search(r"<script[^>]+src=", s) and not re.search(r'<link[^>]+rel="stylesheet"', s)   # inline, as the page of before
    assert "sendBeacon('/api/landing_funnel'" in s and landing_funnel.PATH == "/api/landing_funnel"   # same origin: connect-src 'self'
    assert "navigator.globalPrivacyControl||navigator.doNotTrack===" in s.replace(" ", "")              # the Whop Pixel's own rule
    assert set(re.findall(r"url\(([^)]+)\)", s)) == {"/v3/font/inter-latin.woff2", "/v3/font/manrope-latin.woff2", "/favicon-96.png"}
    assert post(live, ev("view", "v4_check"))[0] == 204 and total() == 1


def test_privacy_page_says_what_the_counter_keeps():
    t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", legal.page("/privacy").decode("utf-8")))
    assert "no third-party analytics scripts" in t and "no analytics scripts." not in t   # the old sentence would now be untrue
    assert "Our offer page counts page views and button taps as anonymous daily totals: no IP address, cookie or per-visit record is saved, " \
           "and nothing is counted when your browser sends a Global Privacy Control or Do Not Track signal." in t
