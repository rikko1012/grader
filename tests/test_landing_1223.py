"""landing-1223: the improvement round of 2026-12-23 on / and /start (landing_1223.py).

- every public page counts the same sports and names no app whose feed is dead;
- while every line is graded no page says a board has no letters, and with grade_every off the careful sentences are back;
- SCOUT_LANDING_1223: on unless "0"; "0", a missing file or a moved anchor = the page without the round, whole;
- the free tour is linked from both pages, the ad's utm tags go on to checkout and tour, tour taps on /start are counted;
- reviews and plans come right after the first look, the weekly price stands beside the monthly one, both pages say what follows a payment;
- the saved examples name no app, sportsbook, player or team (SCOUT_LANDING_NAMES=1 = with the names), their numbers stay as saved, and no
  slip holds a pick Auto-build no longer takes."""
import html
import http.client
import json
import re
import threading
from http.server import ThreadingHTTPServer

import pytest

import iphone_welcome
import landing_1223
import landing_funnel
import landing_media
import landing_multi
import landing_multi2 as m2
import landing_multi3
import landing_v3
import plans
import seo
import server
import start_v2
from tests.test_landing_multi3 import build, everything_on, page  # noqa: F401
from tests.test_landing_v3 import JOIN, WEEK, srv  # noqa: F401

FLAG = landing_1223.FLAG


@pytest.fixture
def on(page, monkeypatch):  # noqa: F811
    """The page members of the public get: every switch as it is live."""
    monkeypatch.delenv(FLAG, raising=False)
    monkeypatch.delenv("SCOUT_HOME_HERO", raising=False)
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_SOCCER_ENABLED", "1")
    monkeypatch.setenv("SCOUT_TENNIS_ENABLED", "1")
    everything_on(monkeypatch)
    landing_multi3._CACHE.clear()
    yield page
    landing_multi3._CACHE.clear()


def home(srv):  # noqa: F811
    landing_multi3._CACHE.clear()
    return build(srv).decode("utf-8")


def start():
    return start_v2.build(server, "none").decode("utf-8")


def words(s):
    s = re.sub(r"(?s)<(script|style)\b.*?</\1>", " ", s)
    said = " ".join(re.findall(r'(?:alt|aria-label|content)="([^"]*)"', s))
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s) + " " + said))


# ------------------------------------------------------------------------------------------------------------------------ facts

def test_iphone_share_and_search_match_the_public_download(on, monkeypatch):
    monkeypatch.setenv("SCOUT_SEO", "1")
    monkeypatch.setenv("LANDING_PUBLIC_URL", "https://propsgrader.com/")
    monkeypatch.delenv("SCOUT_LAUNCH_OFF", raising=False)
    s = home(on)
    ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', s, re.S)[1])
    kinds = {n["@type"]: n for n in ld["@graph"]}
    web = kinds["SoftwareApplication"]
    related, iphone = kinds["WebSite"]["about"]
    assert related == {"@id": web["@id"]}
    assert web["operatingSystem"] == "Web" and "installUrl" not in web
    assert iphone == {"@type": "MobileApplication", "@id": "https://propsgrader.com/#iphone", "name": "Prop Grader",
                      "applicationCategory": "SportsApplication", "operatingSystem": "iOS", "installUrl": landing_multi3.STORE_URL}
    assert "App Store. Already a member?" in json.dumps(kinds["FAQPage"])
    assert "iPhone" in web["description"] and "pick’em apps" in web["description"]
    for key, prop in (("property", "og"), ("name", "twitter")):
        assert s.count(f'<meta {key}="{prop}:image" content="https://propsgrader.com/landing/iphone-1227.png">') == 1
        assert f'<meta {key}="{prop}:image:alt" content="{landing_multi3._SHARE_ALT}">' in s
        assert "iPhone" in re.search(fr'<meta {key}="{prop}:description" content="([^"]+)"', s)[1]
    assert "about" not in seo.landing_ld(s.replace(landing_multi3._STORE_META, ""))["@graph"][1]
    assert "about" not in seo.landing_ld(s.replace(landing_multi3.STORE_URL, "https://example.org/"))["@graph"][1]
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "store")
    old = home(on)
    assert "apps.apple.com" not in old and "iphone-1227.png" not in old and "/landing/og.png" in old


def test_public_launch_art_is_the_right_size_on_get_and_head(on):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        for method in ("GET", "HEAD"):
            c = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=15)
            c.request(method, landing_multi3._SHARE_IMAGE)
            r = c.getresponse()
            assert r.status == 200 and r.getheader("Content-Type") == "image/png"
            assert "public" in r.getheader("Cache-Control")
            assert 10000 < int(r.getheader("Content-Length")) < 1000000
            data = r.read()
            c.close()
            if method == "GET":
                assert data[:8] == b"\x89PNG\r\n\x1a\n"
                assert int.from_bytes(data[16:20], "big") == 1200 and int.from_bytes(data[20:24], "big") == 630
            else:
                assert not data
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_home_start_and_tour_count_the_same_fourteen_sports(on):
    tour = iphone_welcome.catalog()[0]
    sp = m2.sports(landing_v3.sports_on())
    assert set(sp) == set(tour) and len(sp) == 14
    assert "<li><b>14</b><em>sports and esports</em>" in home(on) and "Fourteen sports. " in start()
    assert "NBA, NFL, CS2 and 11 more sports." in words(start()) and "NBA, NFL, CS2 and 11 more sports." in words(home(on))


def test_every_sport_a_board_can_open_for_has_its_words():
    import workspace_newsports
    assert set(m2.NEW) == set(workspace_newsports.NEW_SPORTS)
    for s in m2.ORDER:
        assert s in m2.LONG and s in m2.LABEL and s in m2.PROPS and s in m2.SPORT_COPY and s in start_v2.SPORTS and s in start_v2.SAID, s
    for s in m2.NEW:
        assert s in m2.GLYPH, s


def test_mlb_and_wnba_props_are_the_boards_own_names():
    from sports import markets
    from sports.new_sports import offers
    assert set(m2.PROPS["mlb"]["more"]) <= set(offers.PP_MARKETS["mlb"])
    labels = {v["label"] for v in markets.MARKETS["basketball"].values()} if isinstance(markets.MARKETS, dict) and "basketball" in markets.MARKETS else set()
    assert set(m2.PROPS["wnba"]["more"]) <= set(m2.PROPS["nba"]["graded"] + m2.PROPS["nba"]["more"]) and (not labels or set(m2.PROPS["wnba"]["more"]) <= labels)


def test_a_count_past_the_word_list_never_stops_the_page():
    assert start_v2.count(14) == "Fourteen" and start_v2.count(len(start_v2.COUNT) + 3) == str(len(start_v2.COUNT) + 3)


def test_a_dead_feed_is_never_named_or_counted(on, monkeypatch):
    monkeypatch.setattr(landing_multi, "apps", lambda: [("prizepicks", "PrizePicks"), ("underdog", "Underdog"), ("dabble", "Dabble"), ("epick", "EPICK")])
    s = home(on)
    assert "<b>2</b><em>pick’em apps</em>" in s and not re.search(r"(?i)\b(dabble|epick)\b", s)
    import tour_v2
    data = json.loads(re.search(rb'(?s)<script[^>]*application/json[^>]*>(.*?)</script>', tour_v2.page(on))[1])
    assert not {a[0] for a in data["apps"]} & set(landing_multi.DEAD_FEEDS)


def test_every_line_graded_is_said_only_while_it_is_so(on, monkeypatch):
    s = words(home(on))
    for gone in ("never a letter grade", "carry no letter grade", "Also on the board", "Which props are graded? 1", "NBA and NFL props"):
        assert gone not in s, gone
    assert "Every prop on the board has a grade, and boards follow each sport’s season." in s and "prop has a grade" in s and 'id="q11"' not in home(on)
    assert "D means the app offers only one side and the model thinks that side is less likely than not." in s
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "0")
    s = words(home(on))
    assert "never a letter grade" in s and "graded board" in s and "prop has a grade" not in s and "every prop with a side" not in s


def test_the_facts_need_no_switch(on, monkeypatch):
    monkeypatch.setenv(FLAG, "0")
    s = words(home(on))
    assert "never a letter grade" not in s and "Every prop on the board has a grade" in s


def test_our_own_sentences_name_no_app(on):
    s = home(on)
    names = "|".join(b for _a, b in landing_multi.apps() + landing_multi.books())
    faq = s[s.index('id="faq"'):s.index('id="final"')]
    desc = re.search(r'<meta name="description" content="([^"]*)"', s)[1]
    panels = " ".join(re.findall(r'(?s)<div class="sp-panel".*?</div></div>', s))
    for part in (desc, words(faq), words(panels), re.search(r'(?s)class="sp-note">(.*?)</p>', s)[1]):
        assert part and not re.search(names, part, re.I), part[:300]


def test_start_says_no_banned_word_aloud(on):
    assert not re.search(r"(?i)\bstakes?\b|\bunits?\b|0\.5U|\brecord\b|\bprofit|guarantee|win rate", words(start()))


# ------------------------------------------------------------------------------------------------------- the saved examples, in our words

SOURCES = r"(?i)prizepicks|underdog|sleeper|\bsplash|hot ?streak|dabble|epick|draftkings|fanduel|betrivers|unibet|caesars|betmgm|bovada|pinnacle"


def saved_names():
    doc = landing_multi3.data()
    rows = [r for st in doc["sets"].values() for r in st["rows"]] + list(doc["cards"].values()) + [x for b in doc["builds"] for x in b.get("legs") or []]
    rows += json.loads(landing_1223.SOON.read_text(encoding="utf-8"))["soon"]["legs"]
    rows += [v for c in doc["cards"].values() for v in (c.get("duo") or {}).get("rivals", [])]
    return {n for r in rows for n in (r["name"], r.get("team"), r.get("opp")) if n} - set(landing_1223.POS)        # "SF" is a position here


def part(s, i):
    s = s[s.index(f'id="{i}"'):]
    return s[:s.index("</section>")]


def test_home_and_start_name_no_app_book_player_or_team(on, monkeypatch):
    who = re.compile(r"(?<![\w-])(" + "|".join(sorted(map(re.escape, saved_names()), key=len, reverse=True)) + r")(?![\w-])")
    assert len(saved_names()) > 40
    for s in (home(on), start()):                                       # the whole file: attributes and scripts too
        assert not re.search(SOURCES, s), re.search(SOURCES, s)
        assert not who.search(s), who.search(s)
    s = words(home(on))
    for said in ("Shooting guard", "Home team", "3 books", "lines read on one app", "Not affiliated with any pick’em app, sportsbook, league or team."):
        assert said in s, said
    monkeypatch.setenv(landing_1223.NAMES, "1")
    s = words(home(on))
    assert "LeBron James" in s and "PrizePicks" in s and landing_1223.MARK in home(on)


def test_the_examples_keep_every_saved_number(on, monkeypatch):
    def numbers(s):
        return [re.findall(p, part(s, i)) for i, p in (("board", r'<span class="ar.*?</li>|\b\d+\.\d%|/\d+<'), ("auto-build", r"\d+\.\d%|(?:Over|Under) [\d.]+|data-n=\"\d+\""),
                                                       ("inside", r"\d+\.\d%|--v:[\d.]+|[−+]\d{3}|--[xy]:[\d.]+|left:[\d.]+%"))]
    plain = numbers(home(on))
    monkeypatch.setenv(landing_1223.NAMES, "1")
    assert plain == numbers(home(on)) and all(len(x) > 15 for x in plain)


def test_auto_build_shows_no_pick_it_no_longer_takes(on):
    s = part(home(on), "auto-build")
    legs = re.findall(r'(?s)<li class="leg".*?</li>', s)
    assert len(legs) == 12 and not [x for x in legs if "Kills" in x]
    panels = re.findall(r'(?s)<div class="ab-p" id="ab-p-(\w+)"[^>]*?( hidden)?>(.*?)(?=<div class="ab-p"|$)', s)
    assert [p[0] for p in panels] == ["top", "corr", "game", "around", "soon", "watch", "mixed"]
    assert [p[0] for p in panels if not p[1]] == ["top"] and 'class="leg"' in panels[0][2]          # a real slip is open first
    for i in (1, 2):
        assert 'class="leg"' not in panels[i][2] and panels[i][2].count("<li>") == 3
    whole = home(on)
    assert ".ab-b[data-b=top]{" in whole and "[data-b=corr]" not in whole and "whose kills both tend" not in whole


def test_two_picks_on_a_slip_never_carry_the_same_label(on, monkeypatch):
    """Three CS2 players of three matches read as both sides of one line while all three said "CS2 player"."""
    def slips():
        panels = re.findall(r'(?s)<div class="ab-p" id="ab-p-(\w+)".*?(?=<div class="ab-p"|$)', part(home(on), "auto-build"))
        whole = re.split(r'<div class="ab-p" id="ab-p-', part(home(on), "auto-build"))[1:]
        return {i: re.findall(r'(?s)<li class="leg".*?<p><b>([^<]+)', x) for i, x in zip(panels, whole) if 'class="leg"' in x}
    got = slips()
    assert got["soon"] == ["CS2 player, match 1", "CS2 player, match 2", "CS2 player, match 3"]
    assert got["top"][:2] == ["Power forward, game 1", "Power forward, game 2"] and set(got) == {"top", "around", "soon", "mixed"}
    for i, said in got.items():
        assert len(said) == 3 == len(set(said)), i
    assert not re.search(r", (?:game|match) \d", " ".join(got["around"] + got["mixed"]))       # one of a kind needs no number
    monkeypatch.setenv(landing_1223.NAMES, "1")
    assert not re.search(r", (?:game|match) \d", " ".join(x for v in slips().values() for x in v))


def test_the_counters_never_say_that_only_some_lines_are_graded(on, monkeypatch):
    s = part(home(on), "auto-build")
    assert s.count("<span>fit this build</span>") == 4 and "eligible" not in s
    monkeypatch.setenv(landing_1223.NAMES, "1")
    assert part(home(on), "auto-build").count("<span>fit this build</span>") == 4
    monkeypatch.setenv(FLAG, "0")                                       # the page of before keeps its own words
    s = part(home(on), "auto-build")
    assert "<span>graded and eligible</span>" in s and "fit this build" not in s


def test_where_a_grade_comes_from_is_said_as_the_card_says_it(on, monkeypatch):
    """grade_every reads a chance from our model, from two-way prices, from both, from past games or from what a line pays."""
    s = words(home(on))
    assert ("From our own projection, sportsbook prices with the fees taken out, past results or what the line pays. The card says which ones a "
            "line uses.") in s and "What the grade is based on" in s
    assert "A model projects each player’s stat" not in s and "Every factor behind the grade" not in s
    src = landing_v3.ROOT.joinpath("grade_every.py").read_text(encoding="utf-8")
    for told in ("fees taken out", "Our model", "of the last", "what this line pays"):
        assert told in src, told                                        # the card's own sentences this answer sums up
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "0")
    s = words(home(on))
    assert "A model projects each player’s stat" in s and "Every factor behind the grade" in s


def test_touchdown_and_goal_scorers_are_named_and_the_list_is_called_the_main_props(on):
    import prop_lines_all
    from price_contracts import prop_labels
    s = home(on)
    assert "The Sports section lists the main props on each board." in words(s) and "lists the props on each board" not in words(s)
    want = {"nfl": ("Anytime TD", "First TD Scorer", "Rush + Rec TDs"), "cfb": ("Anytime TD", "First TD Scorer"),
            "nhl": ("Anytime Goalscorer", "First Goalscorer")}
    assert m2.SCORERS == want
    for sp, names in want.items():
        panel = re.search(rf'(?s)<div class="sp-panel" role="tabpanel" id="sp-p-{sp}".*?</ul>', s)[0]
        said = re.findall(r"<li>([^<]+)</li>", panel)
        assert said[-len(names):] == list(names) and len(said) == len(set(said)), sp
        code = {*prop_lines_all.LABELS[sp].values(), *(x.title() for x in prop_labels._ONCE.get(sp, {})), "Rush + Rec TDs"}
        assert set(names) <= code, sp                                   # each is a prop the boards' own code knows
    assert '"Rush + Rec TDs"' in landing_v3.ROOT.joinpath("card_books.py").read_text(encoding="utf-8")


def test_without_the_tours_slip_starting_soon_is_left_out(on, monkeypatch, tmp_path):
    monkeypatch.setattr(landing_1223, "SOON", tmp_path / "none")
    s = home(on)
    assert landing_1223.MARK in s and 'data-b="soon"' not in s and 'data-b="mixed"' in s


# -------------------------------------------------------------------------------------------------------------------- the switch

def test_on_unless_zero():
    assert landing_1223.flag_on({}) and landing_1223.flag_on({FLAG: "1"})
    assert not any(landing_1223.flag_on({FLAG: v}) for v in ("0", "off", " No "))
    assert landing_1223.names_on({landing_1223.NAMES: "1"}) and not any(landing_1223.names_on(e) for e in ({}, {landing_1223.NAMES: "0"}))


def test_zero_a_missing_file_or_a_moved_anchor_is_the_page_without_the_round(on, monkeypatch, tmp_path):
    new = home(on)
    assert landing_1223.MARK in new
    monkeypatch.setenv(FLAG, "0")
    old = home(on)
    for piece in (landing_1223.MARK, "/tour", "pk-go", "class=\"steps\"", "rv-big", "a week</a>"):
        assert piece not in old and piece in new, piece
    monkeypatch.delenv(FLAG)
    for name in ("PARTS", "CSS", "JS"):
        with monkeypatch.context() as m:
            m.setattr(landing_1223, name, tmp_path / "none")
            assert home(on) == old, name
    whole = landing_multi3.home_hero.apply(landing_multi3.TEMPLATE.read_text(encoding="utf-8"))
    assert landing_1223.apply(whole) != whole
    for a in ('<p class="micro">', "<!--if:BOARD-->", '<div class="fin-act">', '<div class="dock" id="dock">', "</footer>\n"):
        moved = whole.replace(a, "<!-- moved -->")
        assert landing_1223.apply(moved) == moved, a


def test_the_served_pages_follow_the_switch_with_no_restart(on, monkeypatch):
    landing_v3.reset()
    assert landing_1223.MARK.encode() in landing_v3.page(on, JOIN)
    monkeypatch.setenv(landing_1223.NAMES, "1")
    assert b"LeBron James" in landing_v3.page(on, JOIN)
    monkeypatch.delenv(landing_1223.NAMES)
    assert b"LeBron James" not in landing_v3.page(on, JOIN)
    monkeypatch.setattr(start_v2, "gone", lambda s: frozenset())
    assert b"hero-tour" in start_v2.page(server)[1]
    monkeypatch.setenv(FLAG, "0")
    assert b"hero-tour" not in start_v2.page(server)[1] and b"Tap a prop to see its projection and grade." in start_v2.page(server)[1]
    assert landing_1223.MARK.encode() not in landing_v3.page(on, JOIN)
    landing_v3.reset()


# --------------------------------------------------------------------------------------------------------------------- the pieces

def test_order_reviews_then_board_then_plans(on):
    s = home(on)
    ids = [i for i in re.findall(r'<section[^>]*?\bid="([\w-]+)"', s)]
    want = ["experience", "members", "board", "pricing", "auto-build", "inside", "sports", "why", "faq", "final"]
    assert [i for i in ids if i in want] == [i for i in want if i in ids] and {"board", "pricing", "auto-build"} <= set(ids)
    nav = re.search(r'(?s)<nav class="links".*?</nav>', s)[0]
    assert re.findall(r'href="#([\w-]+)"', nav) == ["board", "pricing", "auto-build", "sports", "faq"]
    for i in set(re.findall(r'href="#([\w-]+)"', s)):
        assert f'id="{i}"' in s, i                                      # every link inside the page still lands somewhere


def test_prices_on_the_buttons_are_the_registrys(on, monkeypatch):
    s = home(on)
    month, week = plans.price_text(plans.get("monthly")), plans.price_text(plans.get("weekly"))
    assert s.count(f"Join for {month}</a>") == 3                       # hero, last word, join bar
    assert len(re.findall(rf'<a href="{re.escape(html.escape(WEEK))}">(?:or )?{re.escape(week)}</a>', s)) == 3
    assert [html.unescape(x) for x in re.findall(r'<span class="pk-go">Join for ([^<]+)</span>', s)] == [plans.price_text(p) for p in plans.visible()]
    monkeypatch.setenv("PLANS_HIDE", "weekly")
    s = home(on)
    assert week not in s and f"Join for {month}</a>" in s              # a plan that is not offered is not advertised


def test_other_pages_plan_cards_are_unchanged():
    assert "pk-go" not in plans.grid_html() and "pk-go" in plans.grid_html(button=True)
    assert plans.grid_html(button=True).count("<a ") == len(plans.visible())        # the card stays one link


def test_rating_line_and_its_note(on):
    s = home(on)
    if 'id="members"' in s:
        a, n, day = seo.WHOP_RATING
        assert f"{a} · {n} reviews on Whop" in words(s[s.index('id="members"'):])
        assert f"Rating and count are for the whole 1Time Esports store on Whop, read {day}." in words(s)


def test_the_first_board_row_is_the_highest_chance(on):
    s = home(on)
    for sp in ("nba", "nfl", "cs2"):
        panel = re.search(rf'(?s)id="bd-p-{sp}".*?</ul>', s)[0]
        got = [float(x) for x in re.findall(r"<b>([\d.]+)%</b>", panel)]
        assert got and got == sorted(got, reverse=True), sp


def test_tour_links_and_steps_on_both_pages(on):
    for s in (home(on), start()):
        assert len(re.findall(r'<a [^>]*href="/tour"', s)) == 3
        steps = words(re.search(r'(?s)<ol class="steps".*?</ol>', s)[0])
        assert re.search(r"Join on Whop .*1Time Esports.* Sign in here .*same Whop account.* Open the board", steps)
    assert len(re.findall(r'href="/tour" data-ev="tour_click"', start())) == 3


def test_the_same_five_tags_go_on_and_nothing_else():
    root = landing_v3.ROOT / "web"
    five = "utm_(source|medium|campaign|term|content)"
    for f in ("v3/landing-1223.js", "seo/start2.js", "tour/plans.js"):
        js = (root / f).read_text(encoding="utf-8")
        assert five in js and "fbclid" not in js, f


def test_tour_click_is_counted_like_the_discord_click(monkeypatch, tmp_path):
    ev = {"e": "tour_click", "v": "v2", "a": "none", "pos": "", "plan": ""}
    assert landing_funnel.clean(ev) == ("v2", "none", "tour_click", "", "")
    assert landing_funnel.clean({**ev, "pos": "hero"}) is None
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    (tmp_path / landing_funnel.FILE).write_text(json.dumps({"days": {"2026-12-23": {"v2|none|tour_click||": 3}}}), encoding="utf-8")
    landing_funnel.reset()
    day = landing_funnel.admin_view()["days"][0]
    assert day["pages"][0]["tour_clicks"] == 3 and landing_funnel.admin_view()["totals"] == {"tour_click": 3}
    landing_funnel.reset()


def test_the_small_still_is_served_and_named(on):
    assert "/landing/board-first-poster-564.webp" in landing_media.FILES
    assert "/landing/board-first-poster-564.webp 564w" in home(on) and re.search(r"/start/a/board-first-poster-564\.[0-9a-f]{12}\.webp 564w", start())


def test_start_rows_are_cut_to_what_is_shown():
    files = start_v2.assets()
    rows = [n for n in files if n.endswith("-row.webp")]
    assert len(rows) == 3 and sum(len(files[n][1]) for n in rows) < 180_000 and not [n for n in files if "rows-780" in n]


def test_a_trailing_slash_keeps_the_ads_tags(on):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        for p in ("/start", "/tour"):
            for q in ("", "?utm_source=meta&angle=v4_check"):
                c = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=30)
                c.request("GET", p + "/" + q)
                r = c.getresponse()
                assert r.status == 302 and r.getheader("Location") == p + q
                c.close()
    finally:
        httpd.shutdown()
