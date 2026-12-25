"""community-1223: the Community tab's server side over real HTTP (server.Handler on 127.0.0.1, fixture board, no network).

Each protection has a test that fails without it: a phone cannot post its own grade, unknown offers and started games are refused by name,
no name / id leaks, three reports hide a slip for everyone, hide, delete, limits, the file sits on the persistent disk, 700 readers while
20 members write, the off switch, and practice sessions that read but never write."""
import gc
import http.client
import json
import re
import sqlite3
import threading
import time
import weakref
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import book_providers as bp
import community_slips as cs
import grade_every
import picklog
import server
import whop_auth
import workspace_api as wa
from tests.test_workspace_api import ADMIN, API, call, env, fresh, get, post, records  # noqa: F401

NAMES = {"jordan": "jordan smith", "mail": "jordan@example.com", "upper": "MCKENNA R", "digits": "Max99 Power", "link": "www.site.com", "short": "J",
         "long": "Abcdefghijklmnopqrs T", "boss": "Admin", "dash": "Anne-Marie K", "ugly": "Fuckface T", "accent": "José Luis", "none": ""}
ROUTE = "community-slips"


def signed_in(cookie):
    """As whop_auth.session answers: "name" is the Whop username, "first" the first word of a real name, there only when the profile had one."""
    if not cookie or not cookie.startswith("good-"):
        return None
    user = cookie[5:]
    first = NAMES.get(user, "Tester Person").split()[:1]
    return {"user": user, "name": "handle" + user, "ok": user != "lapsed", **({"first": first[0]} if first else {})}


@pytest.fixture
def fx(env, monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    for k in ("SCOUT_COMMUNITY_SLIPS", "SCOUT_RESEARCH_1220"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SPORTS_UI_ALLOW", server.sports_allow_id("owner"))
    monkeypatch.setattr(whop_auth, "session", signed_in)
    cs.reset()
    assert get(env, "board")[0] == 200
    return env


def origin(fx, **more):
    return {"Origin": f"http://127.0.0.1:{fx.port}", "Content-Type": "application/json", **more}


def say(fx, action, user="u1", headers=None, **body):
    return post(fx, ROUTE, dict(body, action=action), user=user, headers=headers or origin(fx))


def legs(fx, *picks, app="underdog"):
    r = records(fx)
    return [{"sport": "cs2", "app": app, "id": r[(n, app)]["offer"]["offer_id"], "side": side} for n, side in picks]


PAIR = (("vargo", "over"), ("orlo", "over"))


def share(fx, user="u1", picks=PAIR, app="underdog", first=False, ls=None):
    ls = ls or legs(fx, *picks, app=app)
    st, pre = say(fx, "preview", user, legs=ls)
    assert st == 200, pre
    st, out = say(fx, "share", user, legs=ls, proof=pre["proof"], first=first)
    assert st == 200, out
    return out["id"]


def feed(fx, user="u1", q="", **kw):
    st, d = get(fx, ROUTE + q, user=user, **kw)
    assert st == 200, d
    return d


def ids(d):
    return [s["id"] for s in d["slips"]]


def rebuild():
    """The next read builds the shared copy again and looks at the boards again."""
    fresh()
    st = cs._state()
    st.feed = None
    st.lines.clear()


def db(fx, sql, *a, write=False):
    con = sqlite3.connect(fx.tmp / "community.db", timeout=10)
    try:
        out = con.execute(sql, a).fetchall()
        if write:
            con.commit()
        return out
    finally:
        con.close()


# ---------------------------------------------------------------------------------------------------------------- truth

def test_a_forged_grade_chance_line_or_name_never_shows(fx):
    ls = [dict(l, player="Somebody Else", grade="A+", letter="A", chance=.99, p=.99, line=1.5, units=5, team="Fake", note="join my chat") for l in legs(fx, *PAIR)]
    sid = share(fx, ls=ls)
    raw = json.dumps(feed(fx, "u2"))
    slip, = feed(fx, "u2")["slips"]
    board = {r["player"]["name"]: r for r in records(fx).values() if r["offer"]["platform"] == "underdog"}
    assert slip["id"] == sid and [l["player"] for l in slip["legs"]] == ["vargo", "orlo"]
    for l in slip["legs"]:
        r = board[l["player"]]
        assert (l["line"], l["side"], l["grade"], l["chance"], l["units"]) == (r["offer"]["line"], "over", r["scout"]["grade"], r["scout"]["p_over"], r["scout"]["units"])
        assert (l["team"], l["opp"], l["stat_label"], l["period_label"]) == (r["player"]["team"], r["player"]["opponent"], "Kills", "Maps 1-2")
    assert not re.search(r"Somebody|\bA\+|0\.99|Fake|join my chat|1\.5", raw)
    assert not any("join my chat" in str(row) for t in ("slips", "people", "likes", "reports") for row in db(fx, f"SELECT * FROM {t}"))


def test_a_side_against_grader_shows_no_letter_and_no_made_up_number(fx):
    share(fx, picks=(("vargo", "under"), ("orlo", "over")))
    l = feed(fx)["slips"][0]["legs"][0]
    assert l["grader"] == "over" and not {"grade", "units", "chance"} & set(l)          # CS2 prints a chance on Grader's side only


def test_a_sub_letter_pick_says_lean(fx):
    fx.by("raiko").update(p=.531, grade="LEAN", model_grade="LEAN", units=0.0)
    fresh()
    share(fx, picks=(("raiko", "under"), ("vargo", "over")))
    l = feed(fx)["slips"][0]["legs"][0]
    assert l["grade"] == "Lean" and l["chance"] == .531 and "units" not in l


def test_with_every_line_graded_the_slip_carries_the_boards_stake_and_no_view_only_line(fx, monkeypatch):
    """ap-1 (SCOUT_GRADE_EVERY, on where members are): the board prints a stake beside a Lean, and a line only ap-1 graded goes on
    a slip with that grade (gen-2; for viewing only with the switch off). A shared slip says the same as that board."""
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY_WAIT", "1")
    grade_every.reset()
    fx.by("raiko").update(p=.531, grade="LEAN", model_grade="LEAN", units=0.0)
    board = records(fx)
    assert board[("raiko", "underdog")]["scout"]["units"] == .5
    share(fx, picks=(("raiko", "under"), ("vargo", "over")))
    lean, letter = feed(fx)["slips"][0]["legs"]
    assert (lean["grade"], lean["chance"], lean["units"]) == ("Lean", .531, .5)
    assert (letter["grade"], letter["units"]) == tuple(board[("vargo", "underdog")]["scout"][k] for k in ("grade", "units"))
    ls = legs(fx, *PAIR)
    fx.by("orlo").update(side=None)
    fresh()
    row = records(fx)[("orlo", "underdog")]
    assert row["scout"]["ap"] and row["scout"]["grade"] and row["slip_ok"] is False     # the board shows ap-1's own letter; its button adds it
    assert say(fx, "preview", legs=ls)[0] == 200
    monkeypatch.setenv("SCOUT_GEN_BOARD_LETTERS", "0")
    st, d = say(fx, "preview", legs=ls)
    assert st == 422 and d["message"] == "orlo: this line is for viewing only and cannot go on a slip."
    grade_every.reset()


def test_a_goblin_or_demon_on_a_slip_shows_its_chance_and_no_letter_stake_or_lean(monkeypatch):
    """std-1: the grade belongs to the standard line; a shared demon must not carry the letter the model printed for it."""
    import community_slips as cs
    import grade_every as g
    from tests.test_grade_every_1223 import NOW, body, row
    from tests.test_standard_line_1223 import own
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY_WAIT", "1")
    monkeypatch.setattr(g.time, "time", lambda: NOW)
    g.reset()
    std, demon = row(1, app="prizepicks", line=6.5, scout=own(.6, "B")), row(2, app="prizepicks", line=8.5, lt="demon", scout=own(.7, "A", "under"))
    g.board_body("nba", body(std, demon))
    a, b = cs._leg(std, "over"), cs._leg(demon, "under")
    assert (a["grade"], a["units"]) == ("B", 1.0) and b["chance"] == .7 and b["kind"] == "demon" and not {"grade", "units"} & set(b)
    g.reset()


def test_an_unknown_offer_is_refused_and_named(fx):
    ls = legs(fx, *PAIR)
    ls[1]["id"] = "00000000-dead-4000-8000-000000000000"
    for action in ("preview", "share"):
        st, d = say(fx, action, legs=ls)
        assert st == 422 and d["message"] == "Pick 2: this line is not on the board now." and d["problems"] == [
            {"pick": 1, "player": None, "code": "unknown", "text": "this line is not on the board now."}]
    assert feed(fx)["slips"] == []


def test_a_started_game_is_refused_by_the_players_name(fx):
    ls = legs(fx, *PAIR)
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(timespec="seconds")
    fx.by("orlo").update(start=past, match_start=past, lock_at=past)
    fresh()
    st, d = say(fx, "share", legs=ls)
    assert st == 422 and d["message"] == "orlo: the match has started." and d["problems"][0]["pick"] == 1
    assert not (fx.tmp / "community.db").exists()


def test_lines_the_slip_builder_refuses_are_refused(fx):
    ls = legs(fx, *PAIR)
    fx.by("orlo")["over_available"] = False
    fresh()
    assert say(fx, "preview", legs=ls)[1]["message"] == "orlo: Over is not offered on Underdog."
    fx.by("orlo").update(over_available=True, hltv_retry=True)
    fresh()
    assert say(fx, "preview", legs=ls)[1]["message"] == "orlo: the grade on this line is held right now."
    rec = dict(records(fx)[("vargo", "underdog")])
    now = time.time()
    assert cs._why_not(rec, "over", now) is None
    for change, code in (({"inventory_only": True}, "view_only"), ({"comparison_only": True}, "view_only"), ({"research_only": True}, "view_only"),
                         ({"scout": dict(rec["scout"], ga="ga-1"), "slip_ok": False}, "view_only"),
                         ({"sport": "soccer", "scout": dict(rec["scout"], chance_withheld=True)}, "view_only"),
                         ({"scout": dict(rec["scout"], hold={"label": "Over only"})}, "one_side"),
                         ({"event": dict(rec["event"], lock_utc=None, start_utc=None)}, "no_start"), ({"event": dict(rec["event"], status="started")}, "started")):
        assert cs._why_not(dict(rec, **change), "over", now)[0] == code, change
    own = dict(rec, research_only=True, slip_ok=False, manual_track=True, scout=dict(rec["scout"], ga="ga-1"))
    assert cs._why_not(own, "over", now) is None                                        # a line the member may track themselves


def test_a_generated_pick_of_a_newer_sport_can_be_shared(fx, monkeypatch):
    """gen-1 makes slips of lines the every-line layer graded (slip_ok False, no manual_track): the page offers Share, so the server takes them."""
    rec, now = dict(records(fx)[("vargo", "underdog")]), time.time()
    row = lambda sport, **s: dict(rec, sport=sport, slip_ok=False, scout=dict(rec["scout"], ga="ga-1", units=1.0, hold=None, **s))
    monkeypatch.setattr(cs.grade_every, "enabled", lambda: True)
    monkeypatch.setattr(cs.grade_every, "mark", lambda sport: 1)                           # the board's grades are made
    monkeypatch.setattr(cs.grade_every, "member_row", lambda sport, r: r)
    for sport in ("nhl", "cfb", "cbb", "valorant"):
        assert cs._why_not(row(sport), "over", now) is None, sport
    assert cs._why_not(row("nba"), "over", now)[0] == "view_only" and cs._why_not(row("nba", ap=1), "over", now) is None
    assert cs._why_not(row("nhl", std={"line": 5.5}), "over", now)[0] == "view_only"         # a goblin, demon or alternate line
    none = row("nhl")
    none["scout"]["units"] = 0
    assert cs._why_not(none, "over", now)[0] == "view_only"
    monkeypatch.setenv("SCOUT_EVERY_TRACK", "0")
    assert cs._why_not(row("nhl"), "over", now)[0] == "view_only"


@pytest.mark.parametrize("picks, app, words", [
    ((("vargo", "over"),), "underdog", "2 to 6 picks"),
    ((("vargo", "over"), ("vargo", "under")), "underdog", "vargo is on this slip twice"),
    ((("orlo", "over"), ("sable", "under")), "prizepicks", "one team"),
    ((("vargo", "over"), ("brandr", "under")), "prizepicks", "opposing players"),
])
def test_the_slip_builders_entry_rules_hold(fx, picks, app, words):
    st, d = say(fx, "preview", legs=legs(fx, *picks, app=app))
    assert st in (400, 422) and words in d["message"], d


def test_one_app_per_slip_seven_picks_and_junk_are_refused(fx):
    a, b = legs(fx, *PAIR), legs(fx, ("orlo", "over"), app="prizepicks")
    assert "in one app" in say(fx, "preview", legs=[a[0], b[0]])[1]["message"]
    assert say(fx, "preview", legs=a * 4)[0] == 400
    for bad in (None, {}, "x", [1, 2], [a[0], dict(a[1], side="both")], [a[0], dict(a[1], sport="chess")], [a[0], dict(a[1], app="fanduel")],
                [a[0], dict(a[1], id="x' OR 1=1")], [a[0], dict(a[1], id=7)], [a[0], dict(a[1], sport=["cs2"])]):
        assert say(fx, "preview", legs=bad)[0] == 400, bad


BUSY = {"error": "board", "message": "The board did not answer just now. Try again in a moment."}


def both(fx, ls, proof):
    """preview and share of the same picks."""
    return [say(fx, "preview", legs=ls), say(fx, "share", legs=ls, proof=proof)]


@pytest.mark.parametrize("how", ["stale", "failed", "old"])
def test_a_board_that_was_not_read_just_now_is_not_shared_from(fx, monkeypatch, how):
    """The slip builder's own recheck refuses the same picks at that moment; Community must not call an hour-old line "on the board now"."""
    import distinct_api
    ls, pp = legs(fx, *PAIR), legs(fx, *PAIR, app="prizepicks")
    proof = say(fx, "preview", legs=ls)[1]["proof"]
    real_payload, real_board = fx.payload, distinct_api.board
    if how == "stale":                                                                      # Underdog was last read an hour ago
        monkeypatch.setattr(server, "board_payload", lambda book="underdog": dict(real_payload(book), **({"updated": time.time() - 3600} if book == "underdog" else {})))
    elif how == "failed":
        monkeypatch.setattr(server, "board_payload", lambda book="underdog": dict(real_payload(book), **({"error": "down"} if book == "underdog" else {})))
    else:                                                                                   # every rebuild has failed for a while
        monkeypatch.setattr(distinct_api, "board", lambda *a, **k: (lambda b, s: (b, dict(s, at=time.time() - wa.SNAP_MAX_AGE_S - 5)))(*real_board(*a, **k)))
    fresh()
    assert both(fx, ls, proof) == [(503, BUSY)] * 2 and db(fx, "SELECT COUNT(*) FROM slips") == [(0,)]
    assert say(fx, "preview", "u2", legs=pp)[0] == (503 if how == "old" else 200)           # PrizePicks did answer: its slips go on
    monkeypatch.setattr(server, "board_payload", real_payload)
    monkeypatch.setattr(distinct_api, "board", real_board)
    fresh()
    assert [r[0] for r in both(fx, ls, proof)] == [200, 200]                                # the board is back: the same proof still holds


def test_each_sport_keeps_the_limits_of_its_own_slip_check():
    now, ok = 1e9, {"state": "ok"}
    for sport, limit in (("cs2", wa.SNAP_MAX_AGE_S), ("lol", 120), ("nba", 120), ("nfl", 120), ("dota", 120), ("soccer", 120), ("tennis", 120), ("wnba", 120), ("cod", 120)):
        said = lambda feeds, age=1: bool(cs._answered(sport, "underdog", {"at": now - age, "feeds": feeds}, now))
        assert said({"underdog": ok}, limit) and not said({"underdog": ok}, limit + 1), sport
        assert not any(said({"underdog": {"state": s}, "prizepicks": ok}) for s in ("stale", "failed", "loading")), sport
        assert said({"underdog": {"state": "empty"}}) and said({"prizepicks": ok}) is (sport == "lol"), sport
    assert not cs._answered("nba", "underdog", {"feeds": {"underdog": ok}}, now)            # no read time at all


def test_what_was_read_is_what_is_posted(fx):
    ls = legs(fx, *PAIR)
    st, pre = say(fx, "preview", legs=ls)
    assert st == 200 and pre["slip"]["legs"][0]["line"] == 38.5 and pre["shared"] is None
    assert say(fx, "share", legs=ls)[0] == 409 and say(fx, "share", legs=ls, proof="0" * 32)[0] == 409
    fx.by("vargo").update(line=39.5, graded_line=39.5)
    fresh()
    st, d = say(fx, "share", legs=ls, proof=pre["proof"])
    assert st == 409 and d["error"] == "changed" and d["preview"]["slip"]["legs"][0]["line"] == 39.5
    assert feed(fx)["slips"] == [] and d["preview"]["name"] == pre["name"]
    assert say(fx, "share", legs=ls, proof=d["preview"]["proof"])[0] == 200                # the new preview's own proof is good


def test_the_same_open_slip_is_not_posted_twice(fx):
    a = share(fx)
    st, pre = say(fx, "preview", legs=list(reversed(legs(fx, *PAIR))))
    assert pre["shared"] == a and share(fx) == a and share(fx, picks=tuple(reversed(PAIR))) == a
    assert len(ids(feed(fx))) == 1 and pre["left"] == {"hour": 2, "day": 9}


# ---------------------------------------------------------------------------------------------------------------- names

@pytest.mark.parametrize("user, shown", [("jordan", "Jordan"), ("upper", "Mckenna"), ("accent", "José"), ("mail", None), ("digits", None), ("link", None),
                                         ("short", None), ("long", None), ("boss", None), ("dash", None), ("ugly", None), ("none", None)])
def test_first_name_rules(fx, user, shown):
    st, pre = say(fx, "preview", user, legs=legs(fx, *PAIR))
    assert st == 200 and pre["first"] == shown and re.fullmatch(r"Member \d{4,6}", pre["name"])
    share(fx, user, first=True)
    assert feed(fx, "u2")["slips"][0]["by"] == (shown or pre["name"])


@pytest.mark.parametrize("name, shown", [
    ("Nazir", "Nazir"), ("NAZIM", "Nazim"), ("nazia k", "Nazia"), ("shital", "Shital"), ("Harshit Rao", "Harshit"),         # real first names
    ("José", "José"), ("Jose\u0301", "José"), ("ŁUKASZ", "Łukasz"), ("Søren", "Søren"), ("Nguyễn", "Nguyễn"), ("İSMAİL", "İsmail"), ("McKenna", "McKenna"),
    ("Ｊｏｒｄａｎ", "Jordan"),                                                                # full-width letters are the letters they stand for
    ("Аnna", None), ("Jоrdan", None), ("Ιvan", None), ("Иван", None), ("李雷", None), ("ɑnna", None),      # Cyrillic А and о, Greek Ι: they look like Latin letters
    ("Ａｄｍｉｎ", None), ("Ádmin", None), ("Admín", None), ("ówner", None), ("Štaff", None),                          # a reserved word in disguise
    ("TheAdmin", None), ("Administrators", None), ("PropGraderTeam", None), ("Graderbot", None), ("ScoutJay", None), ("Supporter", None), ("OfficialJay", None),
    ("Moderators", None), ("Módérator", None),
    ("Shit", None), ("shìt", None), ("Bullshit", None), ("Shithead", None), ("NAZI", None), ("Názi", None), ("Neonazi", None), ("Fück", None), ("ｆｕｃｋ", None),
    ("ß" + "a" * 15, None), ("ǰordan", None), ("a" * 16, "A" + "a" * 15), ("a" * 17, None), ("J", None), ("\ud800x", None), (None, None), ("", None)])
def test_first_names_are_latin_letters_and_no_reserved_or_foul_word_in_disguise(name, shown):
    """The eye reads "Аdmin" with a Cyrillic A as Admin; ß becomes two letters as a capital."""
    assert cs.first_name(name) == shown
    assert shown is None or (2 <= len(shown) <= 16 and shown.isalpha())


FOUL = ("Kike Chink Spic Coon Gook Wetback Tranny Dyke Fag Fags Faggy Faggot Twat Wank Wanker Cock Cocks Dicks Dickhead Prick Cum Cumslut Jizz Tits Boobs Anal Anus Arse Rape Raper Raped Rapist Dildo "
        "Blowjob Handjob Bastard Negro Nigger Nigga Paki Kkk Heil Hitler Nazi Phuck Fuk Fuq Fucc Fuck Fucker Motherfucker Biatch Bitch Nonce Slag Slut Whore Jerkoff Milf Sex Sexy Hoe Thot Kys Suicide "
        "Terrorist Killjews Gasthejews Whitepower Shit Shithead Bullshit Crap Cunt Penis Vagina Pussy Asshole Porn Pedo Retard "
        "KIKE kike Kìke Ｋｉｋｅ Kiike Kiiike Fuuck Fuuuuck Shiit Niigger Niiigga Cyka Kurwa Puta").split()
STAFF = ("TheOwner Owner Owners CoOwner Ceo CEO Founder Boss Mod Mods HeadMod TheMod Modteam Helper Helpdesk Verified OnetimeStaff OneTimeEsports Onetimesports OnetimeTeam Onetime Whop Whopteam WhopStaff "
         "PropG Pgrader Propgrader Propsgrader Prizepicks Prizepicksteam Underdog Underdogteam Employee Manager Billing Refunds Security Capper Guaranteed Guarantee Lock Locks Winner Free FreePicks Discordgg "
         "Telegramme DiscordMod OwnerOfPropG Admin Staff StaffAnna Team Support").split()


@pytest.mark.parametrize("words", [FOUL, STAFF], ids=["foul", "staff, brand, claim"])
def test_no_slur_foul_word_staff_name_or_claim_is_a_first_name(words):
    """The first name is the only word a member brings to Community (independent check, Dec 23: 58 foul and 35 staff words were shown)."""
    assert [w for w in words if cs.first_name(w)] == []


def test_real_first_names_that_contain_such_a_word_are_shown():
    """Dick, Isis, Adolf and Semen are real first names too: they are shown on purpose, and three reports or the owner take a name off."""
    real = ("Nazir Shital Harshit Jaap Tiit Whoopi Stafford STAFFORD Staffan Sheila Neil Analia Analise Janus Titus Fukuko Dickson Dickie Assane Cassandra Hassan Cumali Cumhur Kunta Randi Fanny Nigar Nigel Modou Modesto "
            "Mahmod Killian Spike Raphael Hoang Slaven Fagan Conn Arsen Arsène Winston Freeman Freddie Locksley Lockett Bosse Bossidy Manaeva Teamur Botond Propst Dick Isis Adolf Semen Jihad Pansy Gypsy Aaliyah").split()
    assert [w for w in real if cs.first_name(w) != (w.capitalize() if w.isupper() else w)] == []


def test_a_session_without_a_real_name_gets_no_switch_and_never_shows_the_username(fx):
    """Everybody signed in before this release, and everybody whose Whop profile has only a username."""
    st, pre = say(fx, "preview", "none", legs=legs(fx, *PAIR))
    assert st == 200 and pre["first"] is None
    share(fx, "none", first=True)                                                           # asked for all the same
    raw = json.dumps([feed(fx, u) for u in ("none", "u2")] + [pre])
    assert feed(fx, "u2")["slips"][0]["by"] == pre["name"] and "handle" not in raw.lower()
    assert db(fx, "SELECT first_name FROM slips") == [(None,)]


def sign_in(monkeypatch, profile):
    """The real sign-in with Whop's three answers made up. -> the session cookie."""
    class Answer:
        status_code, text = 200, ""

        def __init__(self, doc):
            self.json = lambda: doc
    for k, v in (("WHOP_CLIENT_ID", "app_x"), ("WHOP_API_KEY", "k"), ("SESSION_SECRET", "s")):
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(whop_auth.requests, "post", lambda *a, **k: Answer({"access_token": "t"}))
    monkeypatch.setattr(whop_auth.requests, "get", lambda *a, **k: Answer(dict(profile, sub="user_x")))
    monkeypatch.setattr(whop_auth, "has_access", lambda *a, **k: True)
    url, pkce = whop_auth.start_login()
    cookie, said = whop_auth.finish_login("code", re.search(r"[?&]state=([^&]+)", url)[1], pkce)
    assert said == "ok"
    return cookie


@pytest.mark.parametrize("profile, first", [
    ({"preferred_username": "vargofan", "name": "Jordan Smith"}, "Jordan"), ({"preferred_username": "vargofan", "name": " jordan "}, "jordan"),
    ({"preferred_username": "jordan23", "name": "Jordan Smith"}, "Jordan"), ({"name": "Jordan Smith"}, "Jordan"),
    ({"preferred_username": "vargofan"}, None), ({"preferred_username": "vargofan", "name": None}, None), ({"preferred_username": "vargofan", "name": ""}, None),
    ({"preferred_username": "vargofan", "name": "VargoFan"}, None), ({"preferred_username": "@vargo_fan7", "name": "Vargofan"}, None),       # the username again
    ({"preferred_username": "jordan", "name": "Jordan Smith"}, None), ({"name": "Vargofan"}, None),
    ({"preferred_username": "vargofan", "name": ["Jordan"]}, None), ({"preferred_username": "vargofan", "name": "J" * 200}, None), ({}, None)])
def test_sign_in_keeps_the_real_first_word_apart_from_the_username(monkeypatch, profile, first):
    cookie = sign_in(monkeypatch, profile)
    s = whop_auth.session(cookie)
    assert s == {"user": "user_x", "name": profile.get("preferred_username") or profile.get("name") or "", "ok": True, **({"first": first} if first else {})}
    chk = whop_auth._unsign(cookie)["chk"] + whop_auth.PAID_RECHECK_S + 5                    # later the cookie is renewed: the field stays
    monkeypatch.setattr(whop_auth.time, "time", lambda: chk)
    monkeypatch.setitem(whop_auth._ACCESS_CACHE, "user_x", (chk, True))
    again = whop_auth.session(whop_auth.session(cookie)["renew"][0])
    assert (again.get("first"), again["name"]) == (first, s["name"])


@pytest.mark.parametrize("off", ["SCOUT_COMMUNITY_SLIPS", "SCOUT_RESEARCH_1220"])
def test_with_community_off_the_session_cookie_is_the_one_of_before(monkeypatch, off):
    monkeypatch.setenv(off, "0")
    s = whop_auth._unsign(sign_in(monkeypatch, {"preferred_username": "vargofan", "name": "Jordan Smith"}))
    # "i" is the random id of the sign-in itself (signin-1223), "at" is when it was made (delacct-1224); Community adds nothing
    assert [k for k in s if k not in ("i", "at")] == ["u", "n", "exp", "chk", "ok"] and s["n"] == "vargofan"


def test_the_default_name_is_a_kept_random_number(fx):
    share(fx, "jordan")
    share(fx, "jordan", picks=(("brandr", "under"), ("orlo", "over")))
    share(fx, "u2")
    rebuild()
    by = [s["by"] for s in feed(fx, "u3")["slips"]]
    assert by[1] == by[2] != by[0] and all(re.fullmatch(r"Member \d{4}", b) for b in by)
    first = by[1]
    cs.reset()                                                                             # a release: the number stays
    assert say(fx, "preview", "jordan", legs=legs(fx, *PAIR))[1]["name"] == first
    n = {}
    for i in range(3):                                                                     # another data folder draws another number
        st = cs._State(fx.tmp / f"other{i}.db")
        with cs._writer(st) as con:
            n[i] = cs._number(con, "wm-same")
    assert len(set(n.values())) > 1


def test_no_answer_carries_an_id_an_email_or_a_full_name(fx):
    share(fx, "jordan", first=True)
    share(fx, "mail", first=True, picks=(("brandr", "under"), ("orlo", "over")))
    sid = ids(feed(fx, "u3"))[0]
    said = [say(fx, "report", "u3", slip=sid, reason="spam"), say(fx, "like", "u4", slip=sid), say(fx, "hide_member", "u5", slip=sid),
            say(fx, "preview", "jordan", legs=legs(fx, *PAIR)), call(fx, "GET", f"/admin/community.json?token={ADMIN}")]
    rebuild()
    text = json.dumps([feed(fx, u, q) for u in ("jordan", "mail", "u3") for q in ("", "?view=mine", f"?slip={sid}")] + [feed(fx, "owner", "?view=review")] + said)
    keys = [wa.member_key("whop:" + u) for u in ("jordan", "mail", "u3", "u4", "u5")]
    for private in keys + ["whop:", "wm-", "smith", "Smith", "example.com", "@", "Tester", "Person"]:
        assert private not in text, private
    rows = " ".join(str(r) for t in ("people", "slips", "likes", "reports", "hidden", "shares") for r in db(fx, f"SELECT * FROM {t}"))
    assert "smith" not in rows.lower() and "example.com" not in rows and "whop" not in rows


# ---------------------------------------------------------------------------------------------------------------- likes, reports, hide, delete

def test_likes_count_once_and_sort(fx):
    a, b = share(fx, "u1"), share(fx, "u2", picks=(("brandr", "under"), ("orlo", "over")))
    rebuild()
    assert ids(feed(fx, "u3")) == [b, a]
    assert say(fx, "like", "u1", slip=a)[0] == 400                                          # not their own
    for u in ("u3", "u4", "u4"):
        assert say(fx, "like", u, slip=a)[0] == 200
    d = feed(fx, "u3")
    assert d["likes"] == {a: 2} and d["liked"] == [a] and ids(feed(fx, "u3", "?sort=liked")) == [a, b]
    assert say(fx, "like", "u3", slip=a, on=False)[1] == {"ok": True, "liked": False, "likes": 1}
    rebuild()
    assert feed(fx, "u3")["liked"] == [] and feed(fx, "u3")["likes"] == {a: 1}
    assert say(fx, "like", "u3", slip="nosuchslip")[0] == 404


def test_a_report_hides_for_that_member_and_three_members_for_everyone(fx):
    a = share(fx)
    rebuild()
    assert say(fx, "report", "u2", slip=a, reason="because")[0] == 400
    assert say(fx, "report", "u1", slip=a, reason="spam")[0] == 400                         # not their own
    for _ in range(3):
        assert say(fx, "report", "u2", slip=a, reason="spam")[0] == 200                     # one member counts once
    assert ids(feed(fx, "u2")) == [] and ids(feed(fx, "u5")) == [a]
    assert say(fx, "report", "u3", slip=a, reason="name")[0] == 200
    assert ids(feed(fx, "u5")) == [a]
    assert say(fx, "report", "u4", slip=a, reason="name")[0] == 200
    assert ids(feed(fx, "u5")) == [] and ids(feed(fx, "u1")) == []                          # at once: the kept copy is not waited for
    rebuild()
    assert ids(feed(fx, "u5")) == [] and feed(fx, "u5", f"?slip={a}")["linked"] is None
    mine = feed(fx, "u1", "?view=mine")
    assert ids(mine) == [a] and mine["held"] == {a: "reports"}
    st, d = say(fx, "preview", legs=legs(fx, *PAIR))
    assert say(fx, "share", legs=legs(fx, *PAIR), proof=d["proof"])[0] == 403               # not posted again around the reports


def test_the_owner_restores_and_removes_and_old_reports_do_not_hide_again(fx):
    a = share(fx)
    for u in ("u2", "u3", "u4"):
        say(fx, "report", u, slip=a, reason="spam")
    assert get(fx, ROUTE + "?view=review", user="u2")[0] == 400
    for action in ("remove", "restore"):
        assert say(fx, action, "u2", slip=a)[0] == 403
        assert say(fx, action, "u2", slip=a, headers=origin(fx, **{"X-Admin-Token": ADMIN}))[0] == 403
    d = feed(fx, "owner", "?view=review")
    assert ids(d) == [a] and d["held"] == {a: "reports"} and d["why"] == {a: {"spam": 3}} and d["review"] == 1
    assert say(fx, "restore", "owner", slip=a)[0] == 200
    rebuild()
    assert ids(feed(fx, "u5")) == [a] and ids(feed(fx, "u2")) == [] and feed(fx, "owner", "?view=review")["slips"] == []
    say(fx, "report", "u5", slip=a, reason="spam")
    say(fx, "report", "u2", slip=a, reason="spam")                                          # an old reporter again: still one new report
    assert ids(feed(fx, "u6")) == [a]
    for u in ("u7", "u8"):
        say(fx, "report", u, slip=a, reason="spam")
    assert ids(feed(fx, "u6")) == []
    b = share(fx, "u2", picks=(("brandr", "under"), ("orlo", "over")))
    rebuild()
    assert say(fx, "remove", "owner", slip=b)[0] == 200
    assert ids(feed(fx, "u6")) == []
    st, adm = call(fx, "GET", f"/admin/community.json?token={ADMIN}")
    assert st == 200 and adm["removed"] == 1 and adm["hidden_by_reports"] == 1 and {r["id"] for r in adm["reported"]} == {a, b}
    assert call(fx, "GET", "/admin/community.json?token=nope")[0] != 200


@pytest.mark.parametrize("path, words", [("reports", "This slip is hidden after reports and cannot be shared again."),
                                         ("owner", "This slip was removed by the owner and cannot be shared again.")])
def test_a_slip_taken_away_stays_away_when_its_author_deletes_it_and_shares_the_same_picks(fx, path, words):
    def again():
        ls = list(reversed(legs(fx, *PAIR)))                                                # the same picks in another order
        return say(fx, "share", legs=ls, proof=say(fx, "preview", legs=ls)[1]["proof"])
    a = share(fx, first=True)
    if path == "reports":
        for u in ("u2", "u3", "u4"):
            say(fx, "report", u, slip=a, reason="spam")
    else:
        assert say(fx, "remove", "owner", slip=a)[0] == 200
    assert again() == (403, {"error": "held", "message": words})
    assert say(fx, "delete", slip=a)[0] == 200 and feed(fx, "u1", "?view=mine")["slips"] == []          # a member may always delete
    for _ in range(2):
        assert again() == (403, {"error": "held", "message": words})
        cs.reset()                                                                          # also after a release: it is in the file
    rebuild()
    assert [ids(feed(fx, u)) for u in ("u1", "u2", "u9")] == [[], [], []] and db(fx, "SELECT COUNT(*) FROM slips") == [(0,)]
    (member, same, state, until), = db(fx, "SELECT * FROM kept_away")
    assert member == wa.member_key("whop:u1") and re.fullmatch(r"[0-9a-f]{32}", same) and state == path and until > time.time()   # no pick, no name
    share(fx, "u2")                                                                         # the picks themselves are free for everybody else
    share(fx, picks=(("brandr", "under"), ("orlo", "over")))
    db(fx, "UPDATE kept_away SET last_lock = ?", time.time() - 1, write=True)               # its games have started: the marker has ended
    assert again()[0] == 200
    b = share(fx, "u3")
    assert say(fx, "delete", "u3", slip=b)[0] == 200 and db(fx, "SELECT * FROM kept_away") == []         # an ended marker is not stored for ever


def take_away(fx, how, sid):
    if how == "owner":
        assert say(fx, "remove", "owner", slip=sid)[0] == 200
    else:
        for u in ("u2", "u3", "u4"):
            assert say(fx, "report", u, slip=sid, reason="name")[0] == 200


@pytest.mark.parametrize("how", ["reports", "owner"])
def test_a_member_whose_slip_was_taken_away_has_no_first_name_for_30_days(fx, how):
    """The offensive name came back with the next picks, for the three who reported it too (independent check, Dec 23)."""
    a, b = share(fx, "jordan", first=True), share(fx, "jordan", first=True, picks=COMBOS[1])
    rebuild()
    assert [s["by"] for s in feed(fx, "u9")["slips"]] == ["Jordan", "Jordan"]
    take_away(fx, how, a)
    rebuild()
    left, = feed(fx, "u9")["slips"]
    number = left["by"]
    assert left["id"] == b and re.fullmatch(r"Member \d{4}", number)                         # off the slip that is still open, too
    assert feed(fx, "u9", f"?slip={b}")["linked"]["by"] == number and [s["by"] for s in feed(fx, "jordan", "?view=mine")["slips"]] == [number] * 2
    assert [s["by"] for s in feed(fx, "owner", "?view=review")["slips"]] == ["Jordan"]       # the owner sees the name that was reported
    ls = legs(fx, *COMBOS[2])
    st, pre = say(fx, "preview", "jordan", legs=ls)
    assert (st, pre["first"], pre["name"]) == (200, None, number)
    st, out = say(fx, "share", "jordan", legs=ls, proof=pre["proof"], first=True)            # asked for all the same, past the page
    assert st == 200 and out["slip"]["by"] == number and db(fx, "SELECT first_name FROM slips WHERE id = ?", out["id"]) == [(None,)]
    assert say(fx, "delete", "jordan", slip=a)[0] == 200                                     # deleting that slip brings nothing back,
    db(fx, "UPDATE kept_away SET last_lock = 1", write=True)                                 # nor does the start of its last game,
    assert say(fx, "delete", "jordan", slip=out["id"])[0] == 200 and db(fx, "SELECT * FROM kept_away") == []
    cs.reset()                                                                             # nor a release
    assert say(fx, "preview", "jordan", legs=ls)[1]["first"] is None
    assert not any(a in str(r) for r in db(fx, "SELECT * FROM taken"))                       # of a deleted slip not even its id is kept
    rebuild()
    assert [s["by"] for s in feed(fx, "u9")["slips"]] == [number]
    assert say(fx, "preview", "upper", legs=ls)[1]["first"] == "Mckenna"                     # nobody else loses theirs
    db(fx, "UPDATE taken SET at = at - ?", cs.NAME_OFF, write=True)                          # 30 days later
    rebuild()
    assert say(fx, "preview", "jordan", legs=ls)[1]["first"] == "Jordan" and feed(fx, "u9")["slips"][0]["by"] == "Jordan"


def test_the_first_name_stays_with_two_reports_and_is_back_when_the_owner_puts_the_slip_back(fx):
    ls, named = legs(fx, *COMBOS[1]), lambda: say(fx, "preview", "jordan", legs=ls)[1]["first"]
    a = share(fx, "jordan", first=True)
    for u in ("u2", "u3"):
        say(fx, "report", u, slip=a, reason="name")
    assert named() == "Jordan"
    say(fx, "report", "u4", slip=a, reason="name")
    assert named() is None
    assert say(fx, "restore", "owner", slip=a)[0] == 200 and named() == "Jordan" and db(fx, "SELECT * FROM taken") == []
    rebuild()
    assert feed(fx, "u9")["slips"][0]["by"] == "Jordan"


def test_the_owners_own_removed_slip_does_not_cost_the_owner_the_first_name(fx, monkeypatch):
    monkeypatch.setitem(NAMES, "owner", "Riley K")
    a = share(fx, "owner", first=True)
    assert say(fx, "remove", "owner", slip=a)[0] == say(fx, "delete", "owner", slip=a)[0] == 200
    assert say(fx, "preview", "owner", legs=legs(fx, *COMBOS[1]))[1]["first"] == "Riley"


def test_the_owner_stops_a_member_from_sharing_and_allows_it_again(fx):
    a, ls = share(fx, "jordan", first=True), legs(fx, *COMBOS[1])
    proof = say(fx, "preview", "jordan", legs=ls)[1]["proof"]
    for action in ("stop", "allow"):
        assert say(fx, action, "u2", slip=a)[0] == say(fx, action, "u2", slip=a, headers=origin(fx, **{"X-Admin-Token": ADMIN}))[0] == 403
    asked = lambda user="jordan": [say(fx, "preview", user, legs=ls)[0], say(fx, "share", user, legs=ls, proof=proof)[0]]
    assert say(fx, "stop", "owner", slip=a)[0] == 200
    assert say(fx, "preview", "jordan", legs=ls) == say(fx, "share", "jordan", legs=ls, proof=proof) == (
        403, {"error": "stopped", "message": "The owner has turned off sharing for you."})
    cs.reset()                                                                             # a release changes nothing
    assert asked() == [403, 403] and asked("u5") == [200, 409]                               # everybody else shares on
    rebuild()
    assert ids(feed(fx, "u2")) == [a] and say(fx, "like", "u2", slip=a)[0] == 200             # the slip that is there stays
    assert feed(fx, "owner")["stopped"] == [a] and not {"stopped", "off"} & set(feed(fx, "u2"))
    assert say(fx, "allow", "owner", slip=a)[0] == 200 and feed(fx, "owner")["stopped"] == []
    assert say(fx, "stop", "owner", slip=a)[0] == 200
    assert say(fx, "delete", "jordan", slip=a)[0] == 200                                     # no slip of theirs is left to open:
    number, = feed(fx, "owner", "?view=review")["off"]                                      # the owner still finds the member
    assert say(fx, "preview", "u5", legs=ls)[1]["name"] != f"Member {number}"
    for odd in (0, -1, 10 ** 30, 1.5, "7", True, None, [number]):
        assert say(fx, "allow", "owner", number=odd)[0] == 404, odd
    assert asked() == [403, 403]
    assert say(fx, "allow", "owner", number=number)[0] == 200 and feed(fx, "owner", "?view=review")["off"] == []
    assert say(fx, "preview", "jordan", legs=ls)[1]["name"] == f"Member {number}" and share(fx, "jordan", picks=COMBOS[1])
    own = share(fx, "owner")
    assert say(fx, "stop", "owner", slip=own)[0] == 400                                      # not themselves
    keys = [wa.member_key("whop:" + u) for u in ("jordan", "owner")]
    assert not any(k in json.dumps([feed(fx, "owner", q) for q in ("", "?view=review", "?view=mine")]) for k in keys)


@pytest.mark.parametrize("odd", [["spam"], {"a": 1}, [], None, True, 7, 1e300, "", "\ud800", "\udc00abc", "a\x00b", "x" * 300, "' OR 1=1 --"])
def test_an_odd_value_gets_a_clean_refusal_and_changes_nothing(fx, odd):
    a, ls = share(fx), legs(fx, *PAIR)
    rows = db(fx, "SELECT * FROM slips")
    st, out = say(fx, "report", "u2", slip=a, reason=odd)
    assert (st, out) == (400, {"error": "reason", "message": "Choose a reason."})
    for action, user in (("report", "u2"), ("like", "u2"), ("hide_member", "u2"), ("delete", "u1"), ("remove", "owner"), ("restore", "owner"), ("stop", "owner"), ("allow", "owner")):
        st, out = say(fx, action, user, slip=odd, reason="spam")
        assert (st, out) == (404, {"error": "gone", "message": "This slip is no longer shared."}), action
    assert say(fx, odd, slip=a)[0] == 400                                                   # the action itself
    for body in ({"legs": odd}, {"legs": [odd, odd]}, {"legs": [dict(ls[0], id=odd), ls[1]]}, {"legs": [dict(ls[0], side=odd), ls[1]]},
                 {"legs": [dict(ls[0], sport=odd), ls[1]]}, {"legs": [dict(ls[0], app=odd), ls[1]]}):
        assert say(fx, "preview", **body)[0] == 400 and say(fx, "share", **body)[0] == 400, body
    assert say(fx, "share", "u2", legs=ls, proof=odd)[0] == 409
    assert db(fx, "SELECT * FROM slips") == rows and db(fx, "SELECT COUNT(*) FROM reports") == [(0,)] and ids(feed(fx, "u2")) == [a]


def test_a_slip_nobody_took_away_can_be_deleted_and_shared_again(fx):
    a = share(fx)
    assert say(fx, "delete", slip=a)[0] == 200 and db(fx, "SELECT * FROM kept_away") == [] and share(fx) != a


def test_hide_this_member_hides_all_their_slips_for_me_only(fx):
    a, b = share(fx, "u1"), share(fx, "u1", picks=(("brandr", "under"), ("orlo", "over")), first=True)
    c = share(fx, "u2", picks=(("raiko", "under"), ("vargo", "over")))
    rebuild()
    assert say(fx, "hide_member", "u1", slip=a)[0] == 400
    assert say(fx, "hide_member", "u3", slip=a)[0] == 200
    d = feed(fx, "u3")
    assert ids(d) == [c] and d["hidden"] == 1 and feed(fx, "u3", f"?slip={b}")["linked"] is None and set(ids(feed(fx, "u4"))) == {a, b, c}
    assert say(fx, "show_hidden", "u3")[0] == 200 and set(ids(feed(fx, "u3"))) == {a, b, c}


def test_delete_is_the_authors_and_real(fx):
    a = share(fx, "jordan", first=True)
    rebuild()
    say(fx, "like", "u2", slip=a)
    say(fx, "report", "u3", slip=a, reason="other")
    assert say(fx, "delete", "u2", slip=a)[0] == 403
    assert say(fx, "delete", "jordan", slip=a)[0] == 200
    assert ids(feed(fx, "u2")) == [] and ids(feed(fx, "jordan")) == [] and ids(feed(fx, "jordan", "?view=mine")) == []
    assert feed(fx, "u2", f"?slip={a}")["linked"] is None and say(fx, "like", "u2", slip=a)[0] == 404
    for t in ("slips", "likes", "reports"):
        assert db(fx, f"SELECT COUNT(*) FROM {t}") == [(0,)]
    db(fx, "PRAGMA wal_checkpoint(TRUNCATE)")
    blob = b"".join(p.read_bytes() for p in fx.tmp.glob("community.db*"))
    assert a.encode() not in blob and b"Jordan" not in blob and b"vargo" not in blob


# ---------------------------------------------------------------------------------------------------------------- limits

COMBOS = [((a, s1), (b, s2)) for a in ("vargo", "brandr") for b in ("orlo", "raiko") for s1 in ("over", "under") for s2 in ("over", "under")]


def test_three_an_hour_ten_a_day_and_a_delete_gives_nothing_back(fx):
    made = [share(fx, picks=p) for p in COMBOS[:3]]
    st, pre = say(fx, "preview", legs=legs(fx, *COMBOS[3]))
    assert st == 200 and pre["left"]["hour"] == 0 and pre["left"]["next"] > pre["slip"]["legs"][0]["start"][:4]
    st, d = say(fx, "share", legs=legs(fx, *COMBOS[3]), proof=pre["proof"])
    assert st == 429 and d["message"] == "You have shared 3 slips in the past hour." and d["next"] == pre["left"]["next"]
    assert say(fx, "delete", slip=made[0])[0] == 200
    assert say(fx, "share", legs=legs(fx, *COMBOS[3]), proof=pre["proof"])[0] == 429
    for i in range(3, 10):
        db(fx, "UPDATE shares SET at = at - 3700", write=True)
        share(fx, picks=COMBOS[i])
    db(fx, "UPDATE shares SET at = at - 3700", write=True)
    st, pre = say(fx, "preview", legs=legs(fx, *COMBOS[10]))
    assert pre["left"]["day"] == 0
    st, d = say(fx, "share", legs=legs(fx, *COMBOS[10]), proof=pre["proof"])
    assert st == 429 and d["message"] == "You have shared 10 slips today."
    db(fx, "UPDATE shares SET at = at - 86400", write=True)
    share(fx, picks=COMBOS[10])


def test_ten_threads_cannot_pass_the_limit_together(fx):
    asks = [legs(fx, *p) for p in COMBOS[:10]]
    proofs = [say(fx, "preview", legs=ls)[1]["proof"] for ls in asks]
    with ThreadPoolExecutor(10) as pool:
        codes = [r[0] for r in pool.map(lambda x: say(fx, "share", legs=x[0], proof=x[1]), zip(asks, proofs))]
    assert sorted(codes) == [200] * 3 + [429] * 7 and db(fx, "SELECT COUNT(*) FROM slips") == [(3,)]


def test_reports_and_likes_have_limits(fx, monkeypatch):
    a, b = share(fx), share(fx, picks=COMBOS[4])
    monkeypatch.setattr(cs, "REPORTS_HOUR", 1)
    monkeypatch.setattr(cs, "LIKES_HOUR", 1)
    assert [say(fx, "report", "u2", slip=x, reason="spam")[0] for x in (a, b)] == [200, 429]
    assert [say(fx, "like", "u2", slip=x)[0] for x in (a, b)] == [200, 429]
    monkeypatch.setattr(cs, "POSTS_MIN", 3)
    assert [say(fx, "show_hidden", "u9")[0] for _ in range(5)] == [200, 200, 200, 429, 429]


def test_same_origin_json_and_size(fx):
    body = {"action": "preview", "legs": legs(fx, *PAIR)}
    assert post(fx, ROUTE, body)[0] == 403                                                  # neither Origin nor Referer
    assert post(fx, ROUTE, body, headers=origin(fx, Origin="https://elsewhere.invalid"))[0] == 403
    assert post(fx, ROUTE, body, headers=origin(fx, **{"Content-Type": "text/plain"}))[0] == 415
    assert post(fx, ROUTE, dict(body, pad="x" * 5000), headers=origin(fx))[0] == 413
    for bad in (b"{", b"[]", {"action": "drop"}, {"action": ["share"]}, {}):
        assert post(fx, ROUTE, bad, headers=origin(fx))[0] == 400
    assert say(fx, "preview", "u1", headers=origin(fx, **{"X-Upgrade-Member": "wm-other"}), legs=body["legs"])[0] == 409


# ---------------------------------------------------------------------------------------------------------------- the file

def test_slips_live_on_the_persistent_disk_and_survive_a_release(fx, monkeypatch, tmp_path):
    here = set(p.name for p in Path.cwd().glob("*.db"))
    a = share(fx)
    assert cs.db_path() == wa.data_dir() / "community.db" == fx.tmp / "community.db" and (fx.tmp / "community.db").exists()
    assert db(fx, "PRAGMA journal_mode") == [("wal",)] and set(p.name for p in Path.cwd().glob("*.db")) == here
    wa.reset()                                                                             # a new process: every copy in memory is gone
    assert not cs._STATES and ids(feed(fx, "u2")) == [a]
    monkeypatch.delenv("CS2_DATA_DIR")
    monkeypatch.setattr(picklog, "DB", tmp_path / "elsewhere" / "picks.db")
    assert cs.db_path() == tmp_path / "elsewhere" / "community.db"                          # beside the pick log, never "."


def test_tables_are_made_once_and_reads_never_make_the_file(fx, monkeypatch):
    assert feed(fx)["slips"] == [] and not (fx.tmp / "community.db").exists()
    made, real = [], sqlite3.connect

    class Con(sqlite3.Connection):
        def executescript(self, s):
            made.append(1)
            return super().executescript(s)
    monkeypatch.setattr(cs.sqlite3, "connect", lambda *a, **k: real(*a, **dict(k, factory=Con)))
    share(fx)
    for u in ("u2", "u3", "u4"):
        say(fx, "like", u, slip=ids(feed(fx))[0])
    assert made == [1]


def test_a_busy_file_answers_try_again_and_saves_nothing_by_half(fx, monkeypatch):
    a = share(fx)
    monkeypatch.setattr(cs, "WRITE_WAIT", .2)
    con = sqlite3.connect(fx.tmp / "community.db", isolation_level=None)
    con.execute("BEGIN IMMEDIATE")
    try:
        c = http.client.HTTPConnection("127.0.0.1", fx.port, timeout=30)
        c.request("POST", API + ROUTE, json.dumps({"action": "like", "slip": a}), dict(origin(fx), Cookie=f"{whop_auth.COOKIE}=good-u2"))
        r = c.getresponse()
        assert r.status == 503 and r.getheader("Retry-After") and json.loads(r.read())
        c.close()
        assert ids(feed(fx, "u3")) == [a]                                                   # readers are not held up by a writer
    finally:
        con.execute("ROLLBACK")
        con.close()
    assert say(fx, "like", "u2", slip=a)[0] == 200 and db(fx, "SELECT COUNT(*) FROM likes") == [(1,)]


# ---------------------------------------------------------------------------------------------------------------- the feed

def test_filters_and_a_closed_or_moved_leg(fx):
    a = share(fx)
    b = share(fx, "u2", picks=(("vargo", "over"), ("orlo", "over")), app="prizepicks")
    rebuild()
    d = feed(fx, "u3")
    assert ids(d) == [b, a] and d["have"] == {"sports": ["cs2"], "apps": ["prizepicks", "underdog"]} and d["total"] == 2
    assert ids(feed(fx, "u3", "?app=underdog")) == [a] and ids(feed(fx, "u3", "?sport=lol")) == [] and ids(feed(fx, "u3", "?sport=cs2&n=1")) == [b]
    assert feed(fx, "u3", "?n=1")["more"] is True
    assert get(fx, ROUTE + "?sport=chess")[1]["slips"] == []                                # a sport nobody has slips for: an empty page, not an error
    for bad in ("?app=fanduel", "?sport=ch'ess", "?sort=best", "?n=0", "?n=9999", "?n=x", "?view=all'", "?slip=../x"):
        assert get(fx, ROUTE + bad)[0] == 400, bad
    fx.by("vargo").update(line=39.5, graded_line=39.5)
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(timespec="seconds")
    fx.by("orlo", "prizepicks").update(start=past, match_start=past, lock_at=past)
    rebuild()
    d = {s["id"]: s for s in feed(fx, "u3")["slips"]}
    vargo = d[a]["legs"][0]
    assert vargo["line"] == 38.5 and vargo["st"] == "moved" and vargo["now"] == 39.5 and d[a]["legs"][1]["st"] == "open" and d[a]["open"] == 2
    assert d[b]["legs"][1]["st"] == "started" and d[b]["open"] == 1
    fx.rows = [r for r in fx.rows if r["id"] != vargo["id"]]
    rebuild()
    assert {s["id"]: s for s in feed(fx, "u3")["slips"]}[a]["legs"][0]["st"] == "closed"


def test_a_grade_held_for_a_moment_does_not_take_a_pick_off_the_board(fx):
    """Four of 70 live CS2 lines were held on Dec 23 at 21:18 UTC: their lines stood on every member's board."""
    a, ls = share(fx), legs(fx, *PAIR)
    for n in ("vargo", "orlo"):
        fx.by(n).update(hltv_retry=True)
    rebuild()
    board = records(fx)
    assert [(board[(n, "underdog")]["state"]["kind"], board[(n, "underdog")]["offer"]["line"]) for n in ("vargo", "orlo")] == [("held", 38.5), ("held", 33.5)]
    slip, = feed(fx, "u2")["slips"]
    assert slip["id"] == a and [l["st"] for l in slip["legs"]] == ["open", "open"] and slip["open"] == 2
    assert say(fx, "preview", "u3", legs=ls)[1]["message"] == "vargo: the grade on this line is held right now."     # still no new slip from it
    fx.rows = [r for r in fx.rows if r["id"] != ls[0]["id"]]
    rebuild()
    assert [l["st"] for l in feed(fx, "u2")["slips"][0]["legs"]] == ["closed", "open"]        # Underdog took this one down


def test_a_slip_leaves_when_every_game_has_started_and_its_member_keeps_it(fx):
    a = share(fx)
    db(fx, "UPDATE slips SET last_lock = ?", time.time() - 1, write=True)
    rebuild()
    d = feed(fx, "u2")
    assert d["slips"] == [] and d["total"] == 0 and ids(feed(fx, "u1", "?view=mine")) == [a]
    assert feed(fx, "u2", f"?slip={a}")["linked"]["id"] == a                                # an opened link still shows what was shared


def test_a_slip_from_a_sport_the_reader_cannot_open_is_not_sent(fx):
    a = share(fx)
    db(fx, "UPDATE slips SET sports = 'cs2,nba'", write=True)
    rebuild()
    d = feed(fx, "u2")
    assert d["slips"] == [] and "nba" not in json.dumps(d) and feed(fx, "u2", f"?slip={a}")["linked"] is None


def test_the_member_sees_their_share_and_delete_at_once(fx):
    assert feed(fx)["slips"] == []                                                          # a kept copy exists, 0 seconds old
    a = share(fx)
    assert ids(feed(fx)) == [a] and feed(fx)["mine"] == [a] and feed(fx)["own"] == 1
    assert say(fx, "delete", slip=a)[0] == 200 and ids(feed(fx)) == []


def test_a_board_that_does_not_answer_says_so_and_the_feed_still_opens(fx, monkeypatch):
    a, ls = share(fx), legs(fx, *PAIR)
    import distinct_api
    monkeypatch.setattr(distinct_api, "board", lambda *a, **k: (None, None))
    st, d = say(fx, "preview", "u2", legs=ls)
    assert st == 503 and "did not answer" in d["message"]
    rebuild()
    slip, = feed(fx, "u2")["slips"]
    assert slip["id"] == a and all("st" not in l and "now" not in l for l in slip["legs"])   # nothing is guessed about a line
    now, leg = time.time(), {"sport": "cs2", "lock": time.time() - 1}
    assert cs._leg_now(leg, {}, None, now) == {"st": "started"} and cs._leg_now(dict(leg, lock=now + 9), {}, None, now) == {}   # its saved start still counts


def test_answers_are_private_and_unchanged_ones_are_not_sent_again(fx):
    share(fx)
    c = http.client.HTTPConnection("127.0.0.1", fx.port, timeout=30)
    h = {"Cookie": f"{whop_auth.COOKIE}=good-u2", "Accept-Encoding": "gzip"}
    c.request("GET", API + ROUTE, headers=h)
    r = c.getresponse()
    r.read()
    assert r.status == 200 and "private" in r.getheader("Cache-Control") and r.getheader("ETag")
    c.request("GET", API + ROUTE, headers=dict(h, **{"If-None-Match": r.getheader("ETag")}))
    r2 = c.getresponse()
    assert r2.status == 304 and r2.read() == b""
    c.close()


# ---------------------------------------------------------------------------------------------------------------- built by Prop Grader

BUILD = "generate?platform=prizepicks&type=power&slips=2&picks=2&sports=cs2"


def bank(monkeypatch, fx):
    """An Auto-build answer as the route sends one, from the fixture board (the builder itself has its own tests)."""
    r = records(fx)
    leg = lambda n: {"sport": "cs2", "book": "prizepicks", "row_id": r[(n, "prizepicks")]["offer"]["offer_id"], "side": r[(n, "prizepicks")]["scout"]["side"],
                     "line": r[(n, "prizepicks")]["offer"]["line"], "player": n}
    built = []

    def fake(srv, o, *a, **k):
        built.append(o["platform"])
        return 200, json.dumps({"slips": [{"platform": "prizepicks", "legs": [leg("vargo"), leg("orlo")]}, {"platform": "prizepicks", "legs": [leg("brandr"), leg("orlo")]}]}).encode()
    monkeypatch.setattr(wa, "_generate", fake)
    return built


@pytest.mark.parametrize("name", ["", "   ", None])
def test_a_board_row_without_a_name_is_refused_and_does_not_break_the_tab(fx, monkeypatch, name):
    """Feeds do send one now and then. It cannot go on a slip, and one such row must not take Community away from everybody."""
    import distinct_api
    bank(monkeypatch, fx)
    assert get(fx, BUILD)[0] == 200                                                         # Prop Grader's slip: vargo and orlo
    a, b = share(fx, "u3"), share(fx, "u4", picks=(("brandr", "under"), ("raiko", "over")))
    ls = legs(fx, *PAIR)
    real = distinct_api.board

    def board(*args, **kw):
        held, snap = real(*args, **kw)
        for r in held.by_offer.values():
            if r["player"].get("name") == "vargo":
                r["player"]["name"] = name
        return held, snap
    monkeypatch.setattr(distinct_api, "board", board)
    rebuild()
    for action in ("preview", "share"):
        st, out = say(fx, action, legs=ls, proof="x")
        assert (st, out["message"]) == (422, "Pick 1: this line is not on the board now.") and out["problems"][0]["player"] is None
    d = feed(fx)
    assert ids(d) == [b, a] and [l["player"] for l in d["slips"][1]["legs"]] == ["vargo", "orlo"]
    assert [l["player"] for l in d["ours"]["legs"]] == ["brandr", "orlo"]                   # the next remembered slip whose rows are whole


def test_the_first_card_is_auto_builds_top_slip_and_no_visit_builds_one(fx, monkeypatch):
    built = bank(monkeypatch, fx)
    assert feed(fx)["ours"] is None and built == []                                         # nothing remembered: an honest empty tab, no build
    assert get(fx, BUILD)[0] == 200
    rebuild()
    for _ in range(3):
        d = feed(fx, "u2")
    ours = d["ours"]
    assert built == ["prizepicks"] and d["slips"] == [] and ours["by"] == "Prop Grader" and ours["ours"] is True and ours["app"] == "prizepicks"
    assert [l["player"] for l in ours["legs"]] == ["vargo", "orlo"] and ours["legs"][0]["grade"] == records(fx)[("vargo", "prizepicks")]["scout"]["grade"]
    assert feed(fx, "u2", "?app=underdog")["ours"] is None and feed(fx, "u2", "?view=mine")["ours"] is None
    for i, p in enumerate(COMBOS[:3]):
        share(fx, f"u{i}", picks=p)
    rebuild()
    assert feed(fx, "u2")["ours"] is None                                                   # members share enough: theirs only
    fx.by("vargo", "prizepicks").update(line=39.5, graded_line=39.5)
    rebuild()
    assert [l["player"] for l in feed(fx, "u2", "?app=prizepicks")["ours"]["legs"]] == ["brandr", "orlo"]   # a moved leg: the next slip that stands


def test_a_members_own_filters_and_a_practice_build_are_not_ours(fx, monkeypatch):
    bank(monkeypatch, fx)
    assert get(fx, BUILD + "&side=over")[0] == 200 and get(fx, BUILD + "&exclude=pp:1")[0] in (200, 400)
    assert get(fx, BUILD, user=None, headers={"X-Load-Test": ADMIN, "X-Test-Member": "smoke1"})[0] == 200
    rebuild()
    assert feed(fx)["ours"] is None


def test_the_warm_thread_builds_only_when_the_tab_is_read_and_has_none(fx, monkeypatch):
    built = bank(monkeypatch, fx)
    assert wa.community_keep(server) is False                                               # nobody looks at the tab
    feed(fx)
    assert wa.community_keep(server) is True and built == ["prizepicks"]
    rebuild()
    assert feed(fx)["ours"]["legs"] and wa.community_keep(server) is False and built == ["prizepicks"]


# ---------------------------------------------------------------------------------------------------------------- off switch and practice

@pytest.mark.parametrize("setting", ["SCOUT_COMMUNITY_SLIPS", "SCOUT_RESEARCH_1220", "SCOUT_UI_V3"])
def test_off_is_an_unknown_route_and_no_feature(fx, monkeypatch, setting):
    a = share(fx)
    assert get(fx, "me")[1]["features"]["community_slips"] is True
    monkeypatch.setenv(setting, "0")
    assert get(fx, ROUTE) == (404, {"error": "not found"}) and say(fx, "like", "u2", slip=a) == (403, {"error": "forbidden"})
    assert "community_slips" not in get(fx, "me")[1]["features"]
    monkeypatch.setenv(setting, "1")
    assert ids(feed(fx, "u2")) == [a]                                                       # the rows stayed


@pytest.mark.parametrize("headers", [{"X-Load-Test": ADMIN}, {"X-Load-Test": ADMIN, "X-Test-Member": "smoke1212ld02"}, {"X-Admin-Token": ADMIN}])
def test_practice_sessions_read_the_feed_and_write_nothing(fx, headers):
    a = share(fx)
    rebuild()
    before = {t: db(fx, f"SELECT * FROM {t}") for t in ("people", "slips", "likes", "reports", "hidden", "shares")}
    for user in (None, "u2"):                                                               # also with a real session cookie beside the header
        if user and "X-Load-Test" not in headers:
            continue
        d = feed(fx, user, headers=headers)
        assert ids(d) == [a] and d["can_share"] is False
        for action, body in (("preview", {"legs": legs(fx, *PAIR)}), ("share", {"legs": legs(fx, *PAIR), "proof": "x"}), ("like", {"slip": a}),
                             ("report", {"slip": a, "reason": "spam"}), ("hide_member", {"slip": a}), ("show_hidden", {}), ("delete", {"slip": a}),
                             ("remove", {"slip": a}), ("restore", {"slip": a})):
            assert say(fx, action, user, headers=origin(fx, **headers), **body)[0] == 403, action
    assert before == {t: db(fx, f"SELECT * FROM {t}") for t in before} and not (fx.tmp / "test_ns" / "community.db").exists()


def test_practice_reads_do_not_make_the_file_and_are_not_rate_limited(fx):
    h = {"X-Load-Test": ADMIN, "X-Test-Member": "smoke1212ld02"}
    assert all(get(fx, ROUTE, user=None, headers=h)[0] == 200 for _ in range(cs.READS_MIN + 5))
    assert not (fx.tmp / "community.db").exists()
    codes = [get(fx, ROUTE, user="fast")[0] for _ in range(cs.READS_MIN + 1)]
    assert codes[-1] == 429 and set(codes[:-1]) == {200}


def test_signed_out_and_ended_memberships_get_nothing(fx):
    share(fx)
    for user in (None, "lapsed"):
        assert get(fx, ROUTE, user=user)[0] in (401, 403, 404)
        assert say(fx, "share", user, legs=[])[0] in (401, 403)


# ---------------------------------------------------------------------------------------------------------------- 700 at once

def test_700_members_read_while_20_write(fx, monkeypatch):
    """Every answer is 200; the shared copy is built a handful of times, not 700; each member's part is one read; nothing is lost."""
    first = [share(fx, f"a{i}", picks=COMBOS[i]) for i in range(6)]
    asks = {i: legs(fx, *COMBOS[i % len(COMBOS)]) for i in range(20)}
    rebuild()
    st, real = cs._state(), cs._build
    base = st.builds

    def slow_build(srv, s):                                                                 # a cold board and a slow disk: a crowd waits on the first copy
        time.sleep(.3)
        return real(srv, s)
    monkeypatch.setattr(cs, "_build", slow_build)
    slow, lock, go = [], threading.Lock(), threading.Event()

    def reader(i):
        go.wait()
        t = time.perf_counter()
        code, d = get(fx, ROUTE, user=f"m{i}")
        with lock:
            slow.append(time.perf_counter() - t)
        return code, len(d.get("slips") or ()) if isinstance(d, dict) else 0

    def writer(i):
        go.wait()
        out = []
        code, pre = say(fx, "preview", f"w{i}", legs=asks[i])
        out.append(code)
        out.append(say(fx, "share", f"w{i}", legs=asks[i], proof=pre.get("proof"))[0])
        out.append(say(fx, "like", f"w{i}", slip=first[i % 6])[0])
        out.append(say(fx, "report", f"w{i}", slip=first[(i + 1) % 6], reason="spam")[0])
        return out
    with ThreadPoolExecutor(720) as pool:
        rs = [pool.submit(reader, i) for i in range(700)]
        ws = [pool.submit(writer, i) for i in range(20)]
        t0 = time.perf_counter()
        go.set()
        got, wrote = [r.result(120) for r in rs], [w.result(120) for w in ws]
        took = time.perf_counter() - t0
    assert {c for c, _ in got} == {200} and all(n >= 1 for _, n in got)
    assert {c for w in wrote for c in w[:2]} == {200} and {c for w in wrote for c in w[2:]} <= {200, 404}    # 404: three reports hid it meanwhile
    assert db(fx, "SELECT COUNT(*) FROM slips") == [(26,)] and st.builds - base <= took / 3 + 2       # at most one every 3 seconds
    print(f"700 readers + 20 writers: {took:.1f} s, p95 {sorted(slow)[665]:.2f} s, max {max(slow):.2f} s, {st.builds - base} builds")
    rebuild()
    assert len(feed(fx, "m1")["slips"]) >= 20


def test_many_stale_readers_share_one_rebuild(fx, monkeypatch):
    share(fx)
    st, real, running, most = cs._state(), cs._build, [0], [0]

    def slow(srv, s):
        running[0] += 1
        most[0] = max(most[0], running[0])
        time.sleep(.4)
        try:
            return real(srv, s)
        finally:
            running[0] -= 1
    feed(fx)
    monkeypatch.setattr(cs, "_build", slow)
    base = st.builds
    st.feed.at -= cs.FEED_TTL + 1                                                          # a copy 4 seconds old
    t = time.perf_counter()
    with ThreadPoolExecutor(40) as pool:
        took = list(pool.map(lambda i: (feed(fx, f"m{i}"), time.perf_counter() - t)[1], range(40)))
    assert st.builds - base == 1 and most[0] == 1 and sorted(took)[20] < .4                  # the rest read the copy before it


# ---------------------------------------------------------------------------------------------------------------- what stays in memory

def test_a_board_the_app_replaced_leaves_memory(fx):
    """The live web service has no room for a second board: neither this module nor the index it reads may hold the one before."""
    import distinct_api
    import workspace_books
    share(fx)
    rebuild()
    assert feed(fx)["slips"]
    old = weakref.ref(distinct_api.held("cs2"))
    assert old() is not None and all(set(v[1]) == {"at", "feeds"} for v in cs._state().lines.values())      # no board, no snapshot body
    fx.by("vargo", "underdog").update(line=39.5, graded_line=39.5)
    fresh()
    workspace_books.records(server, "cs2")                                                  # any other part of the app reads the new board
    end = time.time() + 5
    while old() is not None and time.time() < end:                                          # a request thread may still be on its way out
        gc.collect()
        time.sleep(.05)
    assert old() is None
    assert feed(fx)["slips"][0]["legs"]                                                     # and the tab still opens


def test_an_index_finished_after_the_board_changed_is_not_kept(fx, monkeypatch):
    """A slow index of the old body, a new body in the meantime: the old index must not move back in."""
    import distinct_api
    import distinct_core
    import workspace_books
    distinct_api.reset()
    fresh()
    real = distinct_core.Board

    def slow(recs):
        fx.by("vargo", "underdog").update(line=39.5, graded_line=39.5)
        fresh()
        monkeypatch.setattr(distinct_core, "Board", real)
        t = threading.Thread(target=workspace_books.records, args=(server, "cs2"))          # another part of the app reads the new body
        t.start()
        end = time.time() + 20
        while workspace_books._PARSED["cs2"][1] is recs and time.time() < end:
            time.sleep(.01)
        return real(recs)
    monkeypatch.setattr(distinct_core, "Board", slow)
    board, _ = distinct_api.board(server, "cs2")
    assert board.by_offer and distinct_api.held("cs2") is None
    assert distinct_api.board(server, "cs2")[0] is distinct_api.held("cs2") is not None


def test_twenty_shares_on_a_new_board_read_it_once(fx, monkeypatch):
    import distinct_api
    ls, real, running, most = legs(fx, *PAIR), distinct_api.board, [0], [0]
    lock = threading.Lock()

    def slow(srv, sport, *a, **k):
        with lock:
            running[0] += 1
            most[0] = max(most[0], running[0])
        time.sleep(.02)
        try:
            return real(srv, sport, *a, **k)
        finally:
            with lock:
                running[0] -= 1
    monkeypatch.setattr(distinct_api, "board", slow)
    with ThreadPoolExecutor(20) as pool:
        codes = list(pool.map(lambda i: say(fx, "preview", f"p{i}", legs=ls)[0], range(20)))
    assert codes == [200] * 20 and most[0] == 1


def test_auto_builds_answer_is_not_kept_and_ready_answers_have_a_byte_limit(fx, monkeypatch):
    bank(monkeypatch, fx)
    assert get(fx, BUILD)[0] == 200
    (at, digest, top), = cs._BUILDS.values()
    assert len(digest) == 16 and [len(x) for x in top] == [2, 2] and len(top[0][0]) == 4    # ids and lines, not the answer
    assert get(fx, BUILD)[0] == 200 and next(iter(cs._BUILDS.values()))[0] == at            # the same answer again is not a newer one
    st = cs._state()
    for i in range(12):
        st.answers.put(i, (b"x" * 1024 * 1024, True, "e", None))
    assert st.answers.size <= cs.ANSWERS_BYTES


def test_http_410_gone_uses_long_refused_backoff():
    """EPICK answers 410 for a removed feed: that is a refusal, not a blip (Gemini, 2026-12-23)."""
    st = bp._blank("epick")
    feed_ = {"poll_s": 300, "backoff_base_s": 120, "backoff_max_s": 3600, "refused_backoff_s": 21600}
    bp.on_failure(st, feed_, 1000000.0, bp.FetchError("HTTP 410", 410))
    assert st["backoff_until"] >= 1000000.0 + 21600
