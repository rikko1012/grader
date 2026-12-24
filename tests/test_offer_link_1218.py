"""The win-back link /save50 (owner 2026-12-18: "make sure we are marketing propsgrader.com and not the whop directly ... make sure it's a
link that automatically applies the code"): the landing's own bytes for every visitor, signed in or not; '/' is unchanged; the page script
adds the owner's fixed Whop code to the Monthly buttons only and never reads a code from the URL."""
import re

import pytest

import server
from tests.test_landing import cookie, get, landing, srv  # noqa: F401
from tests.test_landing_words import strip_js_comments

JS = strip_js_comments((server.WEB / "v3" / "landing-multi3.js").read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", ["/save50", "/save50/"])
@pytest.mark.parametrize("hdr", [None, "member", "lapsed"])
def test_every_visitor_gets_the_landing_bytes(srv, path, hdr):
    h = {None: None, "member": cookie(True), "lapsed": cookie(False)}[hdr]
    st, head, body = get(srv, path, h)
    assert st == 200 and body == landing() and head["content-type"].startswith("text/html")


def test_root_is_unchanged_for_a_signed_in_visitor_and_other_paths_stay_unknown(srv):
    assert get(srv, "/", cookie(True))[2] != landing()
    assert get(srv, "/save5")[2] != landing() and get(srv, "/save50x")[2] != landing()


def test_script_adds_the_fixed_code_to_the_monthly_buttons_only():
    block = re.search(r"safe\(function \(\) \{\s*if \(location\.pathname[^\n]*'/save50'\) return;.*?\n  \}\);", JS, re.S).group(0)
    assert "promoCode=SAVE50" in block and block.count("promoCode") == 1
    assert "location.search" not in block and "URLSearchParams" not in block      # a fixed code, never text from the URL
    assert "a.getAttribute('href') === base" in block and "a.btn-nav[data-whop]" in block   # the Join button's own plan only, on Whop's own page: ours does not read a code
    assert server.OFFER_PATHS == ("/save50",)
