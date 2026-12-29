"""The account deletion link also explains the process before sign-in."""
import html
import re
from urllib.parse import parse_qs, urlsplit

import account_delete as delete


def rendered(state):
    body, _ = delete._page(state)
    return body.decode().split("<main>")[1].split("</main>")[0]


def test_public_explains_removal_without_exposing_the_action():
    page = rendered("out")
    assert "Prop Grader by 1Time Esports" in page
    assert "You are signed out." in page
    assert f"Within {delete.RECENT_S // 60} minutes" in page
    assert delete.WORD in page and "Delete my account data" in page
    assert "does not cancel your subscription" in page and "cannot be undone" in page
    assert "Subscribed through Apple?" in page and "More, then All tools, then Delete account" in page
    assert "<form" not in page and "<input" not in page and delete.ROUTE not in page
    assert "{{" not in page and "<!--[" not in page
    assert page.count("<section>") == page.count("</section>")


def test_public_scope_and_retention_match_the_authenticated_disclosure():
    page = rendered("out")
    signed = rendered("form-whop")
    assert f"about {delete.KEEP_S // 86400} days" in page
    assert "backups and server logs" in page
    assert "Your Whop account stays open" in page
    for item in re.findall(r"<li>(.*?)</li>", signed):
        if delete.WHOP_ACCOUNT not in item:
            assert item in page
    assert "What is deleted" in page and "What stays, and why" in page


def test_public_has_only_local_help_and_fresh_sign_in():
    links = [html.unescape(url) for url in re.findall(r'href="([^"]+)"', rendered("out"))]
    assert sorted(links) == sorted(["/", delete.AGAIN, "/contact", "/privacy"])
    auth = urlsplit(delete.AGAIN)
    assert auth.path == "/auth/login"
    assert parse_qs(auth.query) == {"fresh": ["1"], "next": [delete.PAGE]}


def test_public_instructions_do_not_enter_other_states():
    for state in ("form-whop", "form-apple", "again-whop way-plan", "again-apple", "finishing", "done"):
        page = rendered(state)
        assert "How to delete your Prop Grader account" not in page
        assert "Contact support" not in page
        assert page.count("<section>") == page.count("</section>")
