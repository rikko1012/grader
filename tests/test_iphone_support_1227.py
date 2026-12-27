"""The public support URL Apple lists should answer a customer without a Whop account."""
from html.parser import HTMLParser

import pytest

import apple_purchase
import legal
from tests.test_iphone_legal import APP, SAFARI, pages  # noqa: F401
from tests.test_seo_1210 import BRAND, RENDER, live, site  # noqa: F401
from tests.test_landing_v3 import srv  # noqa: F401


class ContactLinks(HTMLParser):
    def __init__(self, document):
        super().__init__()
        self.group, self.links = None, {}
        self.feed(document.decode("utf-8"))
        self.close()

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "section":
            self.group = fields.get("id")
        elif tag == "a":
            self.links.setdefault(self.group, []).append(fields["href"])

    def handle_endtag(self, tag):
        if tag == "section":
            self.group = None


@pytest.mark.parametrize("host", (BRAND, RENDER))
@pytest.mark.parametrize("ua", (APP, SAFARI))
def test_contact_separates_billing_paths_and_preserves_cache_boundaries(pages, host, ua, monkeypatch):
    monkeypatch.setattr(apple_purchase, "enabled", lambda: True)
    monkeypatch.setattr(apple_purchase, "testers_on", lambda: False)
    status, headers, body = pages("/contact", ua, host)
    assert status == 200 and "set-cookie" not in headers
    assert body.index(b"mailto:") < body.index(b"Paid through Apple?") < body.index(b"Joined through Whop?")
    groups = ContactLinks(body).links
    assert "mailto:" + legal.SUPPORT_EMAIL in groups[None]
    assert groups["apple"] == ["https://apps.apple.com/account/subscriptions", "https://reportaproblem.apple.com/"]
    assert groups["whop"] == ["https://whop.com/@me/settings/orders/", legal.WHOP_STORE]
    assert b"Open my board" in body and b"Restore purchases" in body and b"Apple Account" in body
    assert b"Prop Grader is sold through Whop." not in body
    assert all("/pay" not in link for targets in groups.values() for link in targets)
    assert b"1timeesports.com/" in body
    if ua == APP:
        assert b"<script" not in body and headers["cache-control"] == "private, no-store"
    monkeypatch.setattr(apple_purchase, "enabled", lambda: False)
    status, old_headers, old = pages("/contact", ua, host, **{"If-None-Match": headers["etag"]})
    assert status == 200 and old_headers["etag"] != headers["etag"]
    assert b"Restore purchases" not in old and b"reportaproblem.apple.com" not in old
    assert b"mailto:" + legal.SUPPORT_EMAIL.encode() in old and legal.WHOP_STORE.encode() in old
