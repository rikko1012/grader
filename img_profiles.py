"""Exact VLR and Breaking Point portraits. Only the image warmer reads public profile pages."""
import json
import re
import threading
import time
import unicodedata
from collections import OrderedDict
from html.parser import HTMLParser

import img_cache as ic

_LOCK = threading.Lock()
_WANT = OrderedDict()
_SEEN = OrderedDict()
_NEXT = {}
QUEUE_LIMIT, CACHE_LIMIT = 192, 1024
HIT_S, MISS_S, GAP_S = 86400, 10800, 3
_VLR = re.compile(r"https://owcdn\.net/img/[0-9a-fA-F]{8,40}\.(?:png|jpg|webp)")
_BP = re.compile(r"https://dfpiiufxcciujugzjvgx\.supabase\.co/storage/v1/object/public/players/"
                 r"(?:[A-Za-z0-9_-]+/){1,5}[A-Za-z0-9_%.-]+\.(?:png|jpg|webp)")


class _Header(HTMLParser):
    def __init__(self):
        super().__init__()
        self.canonical = self.picture = None
        self.images = set()

    def handle_starttag(self, tag, pairs):
        a = dict(pairs)
        if tag == "link" and a.get("rel") == "canonical":
            self.canonical = a.get("href")
        elif tag == "meta" and a.get("property") == "og:image":
            self.picture = a.get("content")
        elif tag == "img" and a.get("src") and a.get("alt"):
            src = a["src"]
            self.images.add((a["alt"].strip().casefold(), "https:" + src if src.startswith("//") else src))


def _bp_player(text):
    # The stats below the player's own photo can span megabytes. Decode only direct player fields.
    match = re.search(r'<script\s+id="__NEXT_DATA__"[^>]*>\s*\{\s*"props"\s*:\s*\{\s*"pageProps"\s*:\s*'
                      r'\{\s*"player"\s*:\s*\{', text)
    if not match:
        return {}
    decoder, fields = json.JSONDecoder(), {}
    rest = text[match.end():match.end() + 8192].lstrip()
    for _ in range(32):
        k, end = decoder.raw_decode(rest)
        rest = rest[end:].lstrip()
        if not isinstance(k, str) or not rest.startswith(":") or k in fields:
            return {}
        rest = rest[1:].lstrip()
        fields[k], end = decoder.raw_decode(rest)
        if {"id", "tag", "headshot"} <= fields.keys():
            return fields
        rest = rest[end:].lstrip()
        if not rest.startswith(","):
            break
        rest = rest[1:].lstrip()
    return {}


def _vlr_name(offered, displayed):
    """Some books drop accents from an otherwise identical VLR alias. The exact
    canonical ID and the same portrait in both page locations are still required."""
    if offered.casefold() == displayed:
        return True
    if not offered.isascii() or not offered.strip():
        return False
    plain = "".join(c for c in unicodedata.normalize("NFD", displayed) if not unicodedata.combining(c))
    return plain.isascii() and offered.casefold() == plain


def extract(sport, ident, name, text):
    h = _Header()
    h.feed(text[:49152])
    if sport == "valorant":
        if (re.fullmatch(rf"https://www\.vlr\.gg/player/{ident}/[^/?#]+/?", h.canonical or "")
                and _VLR.fullmatch(h.picture or "")
                and any(src == h.picture and _vlr_name(name, alt) for alt, src in h.images)):
            return h.picture
    elif sport == "cod":
        try:
            p = _bp_player(text)
        except (ValueError, RecursionError):
            return None
        url = p.get("headshot")
        if (str(p.get("id")) == ident and str(p.get("tag") or "").casefold() == name.casefold()
                and url and url == h.picture and _BP.fullmatch(url)
                and not re.search(r"/(?:default|placeholder|silhouette|avatar|unknown|generic)[.]", url, re.I)):
            # The native 3840px WebP exceeds the warmer's byte and decoded-pixel caps.
            return url.replace("/object/public/", "/render/image/public/") + "?width=384&quality=85"
    return None


def _read(url, limit):
    import requests
    end = time.monotonic() + 5
    with requests.get(url, stream=True, timeout=(2, 3), allow_redirects=False,
                      headers={"User-Agent": ic.UA, "Accept": "text/html"}) as response:
        if response.status_code != 200 or "text/html" not in response.headers.get("Content-Type", "").lower():
            return ""
        raw, start = bytearray(), -1
        for chunk in response.iter_content(16384):
            raw.extend(chunk[:limit - len(raw)])
            if start < 0:
                start = raw.find(b'id="__NEXT_DATA__"', max(0, len(raw) - len(chunk) - 20))
            if len(raw) >= limit or time.monotonic() >= end or (start >= 0 and len(raw) - start >= 8192):
                break
        return raw.decode("utf-8", "replace")


def lookup(key, ident, name, preferred):
    """A memory lookup and a bounded queue insertion only. The profile never supplies a player identity."""
    sport = key[1]
    name = str(name or "").strip()
    if not re.fullmatch(r"[1-9][0-9]{0,11}", ident) or not name or len(name) > 64:
        return None
    if sport == "valorant":
        url = f"https://www.vlr.gg/player/{ident}"
    elif sport == "cod" and re.fullmatch(r"[A-Za-z0-9_-]{1,48}", name):
        url = f"https://breakingpoint.gg/players/{ident}/{name}"
    else:
        return None
    with _LOCK:
        hit = _SEEN.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        if len(_WANT) < QUEUE_LIMIT or key in _WANT:
            _WANT[key] = (ident, name, url, tuple(preferred))
    return None


def run_due():
    """At most one profile per warmer step. No redirects, no retry loop, one cooldown per host."""
    now = time.monotonic()
    with _LOCK:
        key = next((k for k in _WANT if _NEXT.get(k[1], 0) <= now), None)
        if key is None:
            return
        ident, name, page, preferred = _WANT.pop(key)
        sport = key[1]
        _NEXT[sport] = now + GAP_S
    url = None
    try:
        if not ic.ready(key) or ic._stale(key):
            text = _read(page, 49152 if sport == "valorant" else 524288)
            url = ic.safe_url(extract(sport, ident, name, text))
    except Exception:
        pass  # optional metadata, cached briefly even on failed reads
    with _LOCK:
        _WANT.pop(key, None)
        _SEEN[key] = (now + (HIT_S if url else MISS_S), url)
        _SEEN.move_to_end(key)
        while len(_SEEN) > CACHE_LIMIT:
            _SEEN.popitem(last=False)
    if url:
        ic.register(key, [*preferred, url])


def reset():
    with _LOCK:
        _NEXT.clear()
        _WANT.clear()
        _SEEN.clear()


if run_due not in ic.STEPS:
    ic.STEPS.append(run_due)
