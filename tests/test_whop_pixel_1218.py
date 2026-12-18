"""whop-pixel-1218 (owner 2026-12-18 "install it"): Whop Ads needs the Whop Pixel on propsgrader.com. It is on the public landing
page only (every landing build ends in landing_v3._seo), scoped to the owner's account, skipped for Global Privacy Control /
Do Not Track, and SCOUT_WHOP_PIXEL=0 serves the bytes of before. The Privacy Policy says so (tests/test_legal_1210.py)."""
import landing_v3
import legal
import server
from tests.test_landing_multi3 import NEW3, build, page, srv  # noqa: F401  (the real landing build and its fixtures)

PAGE = b"<html><head><title>x</title></head><body>hi</body></html>"


def test_flag_off_is_the_same_bytes(monkeypatch):
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "0")
    assert landing_v3._pixel(PAGE) == PAGE and not landing_v3.whop_pixel_on()


def test_pixel_is_whops_snippet_once_in_head_and_privacy_aware(monkeypatch):
    monkeypatch.delenv("SCOUT_WHOP_PIXEL", raising=False)            # unset = on (the live default)
    out = landing_v3._pixel(PAGE)
    assert out != PAGE and out.replace(landing_v3.WHOP_PIXEL.encode(), b"") == PAGE
    assert out.index(b"t.whop.tw") < out.index(b"</head>") and out.count(b"t.whop.tw") == 1
    assert landing_v3._pixel(out) == out                             # never twice
    snip = landing_v3.WHOP_PIXEL
    assert 'whop.setScope("biz_DUcXFafFOEEKqo");whop.track("page");' in snip and '"https://t.whop.tw","whop"' in snip
    assert snip.startswith('<script>if(!(navigator.globalPrivacyControl||navigator.doNotTrack==="1"')
    assert landing_v3._pixel(b"<p>no head</p>") == b"<p>no head</p>"


def test_every_landing_build_carries_it_and_member_pages_never(monkeypatch):
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "1")
    monkeypatch.setenv("SCOUT_SEO", "0")
    assert b"t.whop.tw" in landing_v3._seo(PAGE)
    import pathlib
    root = pathlib.Path(server.__file__).resolve().parent
    for f in (root / "web").rglob("*"):                               # no template or script ships the pixel: only the landing build adds it
        if f.suffix in (".html", ".js") and f.is_file():
            assert "whop.tw" not in f.read_text(encoding="utf-8", errors="ignore"), f
    for path in legal.PATHS:
        assert b"whop.tw" not in legal.page(path)


def test_csp_default_allows_the_pixel_host_only_when_on():
    on = dict(server.csp_headers({"SCOUT_CSP": "1"}))["Content-Security-Policy"]
    assert "script-src 'self' 'unsafe-inline' https://t.whop.tw;" in on and "https://t.whop.tw" in on.split("connect-src")[1].split(";")[0]
    off = dict(server.csp_headers({"SCOUT_CSP": "1", "SCOUT_WHOP_PIXEL": "0"}))["Content-Security-Policy"]
    assert "whop.tw" not in off


def test_the_real_landing_build_carries_it_once_in_head(page, monkeypatch):
    """The live default: the third-pass landing (the page '/' and '/save50' serve) with the pixel on."""
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "0")
    off = build(page)
    monkeypatch.delenv("SCOUT_WHOP_PIXEL", raising=False)
    on = build(page)
    assert NEW3.encode() in on and on.count(b"t.whop.tw") == 1 and on.index(b"t.whop.tw") < on.index(b"</head>")
    assert on.replace(landing_v3.WHOP_PIXEL.encode(), b"") == off      # nothing else on the page changes
