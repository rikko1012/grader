"""An affiliate gets the credit for a sale: whoever an affiliate or Whop sent pays on Whop's own page, everybody else on ours."""
import pytest

import pay
import plans
import whop_auth
from tests.test_pay_links_1223 import APP_UA, HOME, WHOP, get, hdr, live, plain, site, srv, unset  # noqa: F401


class H:
    def __init__(self, path="/", referer="", **cookies):
        self.path, self.headers, self._c = path, {"Referer": referer} if referer else {}, cookies

    def cookie(self, name):
        return self._c.get(name)


def test_what_is_remembered_and_what_is_not():
    c = lambda *a, **k: (pay.referral_cookie(H(*a, **k)) or "").split(";")[0]
    assert c("/?a=somebody&utm_source=x") == "pg_from=a:somebody"
    assert c("/start", "https://whop.com/") == c("/", "https://shop.whop.com/x") == "pg_from=whop"
    for bad in ("", "a b", "x" * 65, "%0d%0aSet-Cookie:x", "%22%3E"):
        assert c("/?a=" + bad) == "", bad
    assert c("/", "https://notwhop.com/") == c("/", "https://whop.com.evil.example/") == c("/") == ""
    assert c("/", "https://whop.com/", **{whop_auth.COOKIE: "x"}) == ""                    # back from Whop's sign-in
    assert c("/", "https://whop.com/", pg_from="a:somebody") == c("/?a=somebody", pg_from="a:somebody") == ""
    assert c("/?a=other", pg_from="a:somebody") == "pg_from=a:other"
    assert c("/api/board?a=somebody") == c("/pay?a=somebody") == ""


def test_whoever_was_sent_pays_on_whop_with_the_code_and_the_ads_tags(site):
    to = lambda path, **h: hdr(get(path, headers=h), "Location")
    assert to("/pay?plan=yearly&utm_source=ig", Cookie="pg_from=a:somebody") == [WHOP["yearly"] + "?a=somebody&utm_source=ig"]
    assert to("/pay?plan=weekly&a=somebody") == [WHOP["weekly"] + "?a=somebody"]
    assert to("/pay?plan=monthly", Cookie="pg_from=whop") == [WHOP["monthly"]]
    for plain in ("", "pg_from=", "pg_from=a:", "pg_from=a:x y", "pg_from=nonsense"):
        assert get("/pay?plan=monthly", headers={"Cookie": plain}).code == 200, plain
    assert get("/pay?plan=monthly", headers={"Cookie": "pg_from=whop", "User-Agent": APP_UA}).code == 200      # the app's own button


def test_the_code_survives_the_way_to_the_other_address_and_a_member_is_still_told(site):
    site.setattr(whop_auth, "enabled", lambda: True)
    site.setattr(whop_auth, "session", lambda v: {"user": "u", "name": "T", "ok": True} if v == "in" else None)
    site.setenv("PUBLIC_URL", HOME)
    to = lambda c: hdr(get("/pay?plan=weekly", headers={"Host": "propsgrader.com", "Cookie": c}), "Location")
    assert to("pg_from=a:somebody") == [HOME + "/pay?plan=weekly&a=somebody"] and to("pg_from=whop") == [HOME + "/pay?plan=weekly&via=whop"]
    assert get("/pay?plan=weekly&a=somebody", headers={"Host": HOME.split("//")[1], "Cookie": "cs2s=in"}).code == 200


def test_a_link_the_owner_put_there_keeps_its_own_code(site):
    mine = WHOP["monthly"] + "?a=owner"
    site.setenv("LANDING_MONTHLY_URL", mine)
    assert plans.checkout("monthly") == mine and hdr(get("/pay?plan=monthly&a=somebody"), "Location") == [mine]


@pytest.mark.parametrize("path", ["/", "/start", "/tour"])
def test_the_public_pages_set_it_once_and_only_then(live, path):  # noqa: F811
    from urllib.request import Request, urlopen
    got = lambda p, **h: [v for k, v in urlopen(Request(f"http://127.0.0.1:{live}{p}", headers=h), timeout=20).headers.items() if k.lower() == "set-cookie" and "pg_from" in v]
    assert len(got(path + "?a=somebody")) == 1 and "HttpOnly" in got(path + "?a=somebody")[0]
    assert got(path) == [] and got(path + "?a=somebody", Cookie="pg_from=a:somebody") == []
