"""back-1227 (owner, Dec 26: "It logged me out the app and I had to click [restore] purchase this should never happen"). The app was signed out of
an Apple subscription and the next start showed the sales screens. Now the first page says "Welcome back" with one button to the board."""
from urllib.parse import quote

import pytest

import server
import tour_v2
import whop_auth as w
from tests.test_upgrade_browser import env  # noqa: F401
from tests.test_stay_signed_in_1223 import APP, BRAND, MEMBER, SAFARI, attributes, cookie, site, whop  # noqa: F401

APPLE = "apple.a-sign-in.of-this-phone"


@pytest.fixture
def two(site, monkeypatch):  # noqa: F811
    monkeypatch.setattr(tour_v2, "restore_on", lambda: True)
    monkeypatch.setattr(tour_v2, "app_on", lambda: True)
    return site


# ---------------------------------------------------------------- the note
def test_a_sign_out_of_an_apple_plan_leaves_a_note_without_a_name(two):
    out = two.ask("/auth/logout", APPLE, ua=APP)
    note, had = attributes(out.sent[w.APPLE_NOTE])
    assert (out.status, out.to, note) == (302, "/", "1") and int(had["max-age"]) == w.STAY_DAYS * 86400
    assert {"httponly", "secure"} <= set(had) and "domain" not in had
    assert attributes(out.sent[w.COOKIE])[1]["max-age"] == "0"                     # and the sign-in is gone, as ever


def test_only_that_sign_out_leaves_it(two, monkeypatch):
    held = {"Cookie": f"{w.COOKIE}={cookie()}; {w.APPLE_NOTE}=1"}
    assert attributes(two.ask("/auth/logout", ua=APP, **held).sent[w.APPLE_NOTE])[1]["max-age"] == "0"      # Whop's member: Whop's way back
    assert w.APPLE_NOTE not in two.ask("/auth/logout", cookie(), ua=APP).sent
    assert w.APPLE_NOTE not in two.ask("/auth/logout", ua=APP, Cookie=f"{w.APPLE_NOTE}=1").sent             # asked twice: it stays
    monkeypatch.setenv("SCOUT_APPLE_BACK", "0")
    assert w.APPLE_NOTE not in two.ask("/auth/logout", APPLE, ua=APP).sent


# ---------------------------------------------------------------- the next start: propsgrader.com asks the member address
def test_the_next_start_ends_on_the_address_that_has_the_note(two, monkeypatch):
    first = two.ask("/", host=BRAND, ua=APP)
    assert first.to == f"https://{MEMBER}/auth/home"
    note = {"Cookie": f"{w.APPLE_NOTE}=1"}
    assert two.ask("/auth/home", ua=APP, **note).to == "/"
    away = f"https://{BRAND}/auth/home"
    assert two.ask("/auth/home", ua=APP).to == away and two.ask("/auth/home", ua=SAFARI, **note).to == away
    line = "/?sport=nba&player=A&stat=Points"                                      # a shared line keeps its own way
    assert two.ask("/auth/home?next=" + quote(line, safe=""), ua=APP, **note).to == away + "?next=" + quote(line, safe="")
    monkeypatch.setenv("SCOUT_APPLE_BACK", "0")
    assert two.ask("/auth/home", ua=APP, **note).to == away
    monkeypatch.delenv("SCOUT_APPLE_BACK")
    monkeypatch.setattr(tour_v2, "restore_on", lambda: False)
    assert two.ask("/auth/home", ua=APP, **note).to == away                        # Apple cannot be asked: no button that leads nowhere


# ---------------------------------------------------------------- the page
def test_only_this_page_has_the_words(monkeypatch):
    monkeypatch.setattr(tour_v2, "restore_on", lambda: True)
    back = tour_v2.app_page(server.web_file, "apple-back").decode()
    assert 'data-account="apple-back"' in back and back.count('class="cta aback" data-act="restore">Open my board</button>') == 1
    assert 'class="have rest"' not in back
    for account in (False, "none", "due"):
        page = tour_v2.app_page(server.web_file, account).decode()
        assert "does not charge you again" not in page.split('<script', 1)[0] and 'class="cta aback"' not in page and 'class="have rest"' in page
