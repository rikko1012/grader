"""start-live-1222 (owner 2026-12-21: "we need a high converting landing page"): the ad landing page at /start, drawn as design r12
"board first" (cs2_scout_ops/logs/landing_1221/design/r12, rules in ../../BRIEF.md). seo.py routes to it behind SCOUT_START_V2
(default on); "0", ?v=1 on the link, or any failure here serves the 2026-12-19 page (seo.start_page) byte for byte. That page's
template, style and builder are untouched; this one has web/seo/start2.html / .css / .js and its pictures, recording and fonts in
web/start.

- Headline: ?angle= (the ad's own URL parameter) picks one of ANGLES; anything else gets DEFAULT. It is printed by the server, so it
  needs no script. The query value is never printed and never part of a cache key: only one of five fixed keys is (angle_key). The
  rest of the ad's query string (utm_*, fbclid) stays in the address, where the Whop Pixel reads it; nothing redirects or strips it.
- Every fact prints from the one place that holds it: the rating from seo.WHOP_RATING (None = no rating on the page), prices, renewal
  and checkout links from plans.py, the Discord count from seo.DISCORD_MEMBERS, the sports from the member tabs that are on.
- Quotes: the four the brief approved, word for word. The two that are reviews on this site print only while each is still published
  exactly as it was read (review_digest).
- Pictures and the recording are the real member app, drawn from saved answers of Dec 22, 2026. They are served under names that carry
  a hash of their bytes (asset / serve), so a browser and the CDN keep them for a year and a new file is a new address.
- The page is whole without its script (web/seo/start2.js): the recording's first frame stands in the phone, nothing is hidden, there is
  only no join bar.
- SCOUT_LANDING_1223 (landing_1223.py, shared with the home page; "0" = without them): the sports in the line under the headline, the
  links to the free tour, and the three steps above the plans.

Capacity: one body per (angle key, inputs), built once and kept (seo._cached); files are read once and served from memory. 700
visitors build nothing. Display only: nothing here is read by the grader, stakes, forecasts or settlement."""
import functools
import hashlib
import json
import re

import landing_1223
import landing_craft
import landing_multi2 as m2
import landing_v3
import plans
import seo

FILES = {"html": seo.WEB / "start2.html", "CSS": seo.WEB / "start2.css", "JS": seo.WEB / "start2.js"}
MEDIA = seo.ROOT / "web" / "start"
ASSET_PATH = seo.START_PATH + "/a/"
TYPES = {".webp": "image/webp", ".mp4": "video/mp4", ".webm": "video/webm", ".woff2": "font/woff2"}
DISCORD = "https://discord.gg/EDS8SapbtH"          # the link the home page nav, footer and the 2026-12-19 page already use

# ad angle -> (headline line 1, line 2 (the cyan block)): the headlines of the ads that carry that angle.
ANGLES = {
    "v4_check": ("Stop tailing.", "Check it first."),
    "v4_byhand": ("By hand, or", "on one board."),
    "v4_proof": ("Stats and reasons", "behind each grade."),
}
DEFAULT = ("Check the numbers", "before you decide.")
SUB = "Tap a prop to see its projection and grade."
SAY = "Every prop gets a side, a chance and a grade."          # landing-1223: after the sports, in place of SUB

# The sports the brief checked, in the strip's order; each is named only while its member tab is on. (SAID = the same in sentence order.)
SPORTS = ("cs2", "nba", "lol", "nfl", "dota", "soccer", "valorant", "nhl", "cbb", "mlb", "tennis", "cfb", "wnba", "cod")
SAID = ("cs2", "lol", "dota", "valorant", "cod", "nba", "wnba", "nfl", "nhl", "mlb", "cbb", "cfb", "soccer", "tennis")
FIRST = ("nba", "nfl", "cs2")                       # the ones the first screen names
COUNT = ("", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve", "Thirteen",
         "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen", "Twenty")

# (words, byline, (site review id, review_digest of it as a person read it on 2026-12-21) or None for a review on Whop, read there
# 2026-12-22). The first is the large one beside the rating. To add one: read the whole review and check it against the brief first.
QUOTES = (
    ("The best tool in the world", "Whop review · Dec 12, 2026", None),
    ("Love the stats n reasons behind each prop.", "Review on this site · Nov 16, 2026", (5, "d7a5af122cdb07a0730c")),
    ("Not gonna ever find a tool like this anywhere else.", "Review on this site · Nov 16, 2026", (10, "a5594c3ee5ee1c76f000")),
    ("The best around! Insane value", "Whop review · Sep 10, 2026", None),
)
_MARK = re.compile(r"\{\{([A-Z_0-9]+)\}\}")
_ASSET = re.compile(r"asset:([a-z0-9-]+\.[a-z0-9]+)")
_ASSET_URL = re.compile(r"^([a-z0-9-]+)\.([0-9a-f]{12})(\.[a-z0-9]+)$")
_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


def angle_key(raw):
    """One of five fixed keys for any ?angle= value: the angle itself, 'none' (no value) or 'other' (anything else)."""
    if raw is None or raw == "":
        return "none"
    return raw if raw in ANGLES else "other"


def count(n):
    """The number of sports in words; a number past the list is printed in digits, it never stops the page."""
    return COUNT[n] if 0 < n < len(COUNT) else str(n)


def sub_line(on):
    """The line under the headline: which sports, then what each prop has. A visitor who follows one of them sees it at once."""
    first = [m2.LABEL[s] for s in FIRST if s in on]
    more = len(on) - len(first)
    if not first:
        return SAY
    return (f"{', '.join(first)} and {more} more {'sports' if more > 1 else 'sport'}. " if more > 0 else m2._list(first) + ". ") + SAY


# ------------------------------------------------------------------------------------------------------------------ files

@functools.lru_cache(maxsize=1)
def assets():
    """{file name: (address, bytes, content type, hash)} of web/start, read once per process (they change only with a deploy)."""
    out = {}
    for f in sorted(MEDIA.iterdir()):
        if f.suffix in TYPES:
            data = f.read_bytes()
            h = hashlib.sha256(data).hexdigest()[:12]
            out[f.name] = (f"{ASSET_PATH}{f.stem}.{h}{f.suffix}", data, TYPES[f.suffix], h)
    return out


def asset(name):
    return assets()[name][0]


def _span(header, size):
    """(start, end) of a one-range 'Range: bytes=...' header, None = send the whole file, 'bad' = nothing of the file is in it."""
    m = _RANGE.match((header or "").strip())
    if not m or not (m.group(1) or m.group(2)):
        return None
    if not m.group(1):                                      # the last n bytes
        n = int(m.group(2))
        return (max(0, size - n), size - 1) if n else "bad"
    a, b = int(m.group(1)), min(int(m.group(2)) if m.group(2) else size - 1, size - 1)
    if a >= size:
        return "bad"
    return (a, b) if a <= b else None


def serve(h, path):
    """GET ASSET_PATH<name>.<hash><ext>. The current file for a year; a page still open across a deploy asks for an older hash and gets
    the current file for a minute instead of a broken picture. Range requests get 206: iPhone Safari and the in-app browsers built on
    it play a video only from a server that answers them."""
    m = _ASSET_URL.match(path[len(ASSET_PATH):])
    hit = assets().get(m.group(1) + m.group(3)) if m else None
    if hit is None:
        return h.send(404, {"error": "not found"})
    _url, data, ctype, digest = hit
    etag = f'"{digest}"'
    head = {"Cache-Control": "public, max-age=31536000, immutable" if m.group(2) == digest else "public, max-age=60",
            "ETag": etag, "Accept-Ranges": "bytes"}
    if h.headers.get("If-None-Match") == etag:
        return h.send(304, b"", ctype, head)
    rng = _span(h.headers.get("Range"), len(data)) if h.headers.get("If-Range") in (None, etag) else None
    if rng == "bad":
        return h.send(416, b"", ctype, {"Content-Range": f"bytes */{len(data)}"})
    if rng:
        head["Content-Range"] = f"bytes {rng[0]}-{rng[1]}/{len(data)}"
        return h.send(206, data[rng[0]:rng[1] + 1], ctype, head)
    return h.send(200, data, ctype, head)


# ----------------------------------------------------------------------------------------------------------------- quotes

def review_digest(r):
    """What a quoted site review is compared by: its stars, title and text, exactly as published."""
    return hashlib.blake2b(f'{r.get("stars")}\n{r.get("title") or ""}\n{r.get("body") or ""}'.encode("utf-8"), digest_size=10).hexdigest()


def published(rows):
    """The digests of these published reviews that a quote may stand on: {(id, digest)}."""
    return frozenset((r.get("id"), review_digest(r)) for r in rows)


def gone(srv):
    """The site reviews in QUOTES that may no longer be quoted: the store was read and the review is hidden, removed or edited (or
    the reviews page is off). A read that fails, or no store, takes nothing away: the quotes stay as a person read them. One read by
    id per reviews generation, shared by every visitor."""
    want = {site for _q, _b, site in QUOTES if site}
    try:
        import reviews
        if not reviews.page_on():
            return frozenset(want)
        ids = tuple(sorted(i for i, _d in want))
        st, body = srv.shared(("start2_quotes", reviews.GEN[0], str(reviews.db_path()), ids),
                              lambda: (200, json.dumps(reviews.public_by_ids(ids)).encode()), ttl=300)
        rows = json.loads(body) if st == 200 and body else None
        return frozenset() if rows is None else frozenset(want - published(rows))
    except Exception:
        return frozenset()


def _quotes(esc, off):
    """(the large quote, the row of the others, how many are in the row)."""
    fig = lambda cls, q, by: (f'<figure class="{cls}"><blockquote>“{esc(landing_v3.curly(q))}”</blockquote>'   # noqa: E731
                              f'<figcaption>{esc(by)}</figcaption></figure>')
    keep = [(q, by) for q, by, site in QUOTES if site not in off or site is None]
    return fig("bigq", *keep[0]), "".join(fig("q", *x) for x in keep[1:]), len(keep) - 1


# ------------------------------------------------------------------------------------------------------------------ plans

def _offers(srv):
    """[(plan, checkout link)] the page asks for, Weekly first then Monthly, each only while it is offered (plans.visible)."""
    on = {p.key for p in plans.visible()}
    url = {"weekly": lambda: landing_v3.weekly_url(srv), "monthly": srv.landing_monthly_url}
    return [(plans.get(k), url[k]()) for k in ("weekly", "monthly") if k in on]


def _terms(esc, p):
    """'Renews weekly · Cancel anytime · Every sport included'; a narrow phone breaks it after the second part."""
    t, tail = plans.terms(p), " until you cancel."
    renew = t[:-len(tail)] if t.startswith("Renews") and t.endswith(tail) else t
    return (f'<span>{esc(renew)}</span><i> · </i><span>Cancel anytime</span><i class="d2"> · </i><span class="t3">Every sport included</span>')


def _join(esc, p, url, pos, cls, extra=""):
    return (f'<a class="btn {cls}" href="{esc(url)}" data-ev="join_click" data-pos="{pos}" data-plan="{p.key}"{extra}>'
            f'Join for {esc(plans.price_text(p))}</a>')


def _plan_cards(esc, offers):
    out = ""
    for i, (p, url) in enumerate(offers):
        name = f'<span class="plan-n">{esc(p.label)}</span>' if i else f'<span class="blk blk-s">{esc(p.label)}</span>'
        out += (f'<div class="plan {"plan-b" if i else "plan-a"} rv"><p class="plan-k">{name}</p>'
                f'<p class="price"><b>{esc(plans.money(p.price_cents))}</b> a {esc(p.period)}</p>'
                + _join(esc, p, url, f"plans_{p.key}", "btn-o" if i else "btn-w", f' id="plans-{p.key}"')
                + f'<p class="terms">{"Every sport included" if i else _terms(esc, p)}</p></div>')
    return out


# ------------------------------------------------------------------------------------------------------------------ build

def _file(name):
    """The style or script with its comments and indentation taken out (both are inlined: no extra request before the first paint)."""
    body = re.sub(r"(?s)/\*.*?\*/", "", FILES[name].read_text(encoding="utf-8"))
    return re.sub(r"\n\s*", "" if name == "CSS" else "\n", body).strip()


def build(srv, ak, off=frozenset()):
    """The page bytes for one angle key. Raises when no plan is offered, a file is missing or the template itself is broken (the caller
    then serves the page of before)."""
    esc = landing_v3.esc
    offers = _offers(srv)
    if not offers:
        raise ValueError("no plan to offer")
    p1, url1 = offers[0]
    on = m2.sports(landing_v3.sports_on())
    strip = [s for s in SPORTS if s in on]
    if len(strip) < 2:
        raise ValueError("no sports to name")
    a, b = ANGLES.get(ak, DEFAULT)
    new = landing_1223.flag_on()
    craft_css = landing_craft.start_css() if new else ""
    big, row, n = _quotes(esc, off)
    avg, reviews_n, read = seo.WHOP_RATING or ("", "", "")
    fill = {
        "TITLE": esc(f"Prop Grader · {a} {b}"), "URL": esc(seo.base() + seo.START_PATH), "BASE": esc(seo.base()), "ANGLE": ak,
        "DESC": esc("Prop Grader shows the projection, the model estimate, the grade and the reasons behind a player stat line. "
                    f"{count(len(strip))} sports, one membership."),
        "CSS": _file("CSS") + ("\n" + craft_css if craft_css else ""), "JS": _file("JS"), "H1_A": esc(a), "H1_B": esc(b), "SUB": esc(sub_line(strip) if new else SUB),
        "AVG": esc(avg), "REVIEWS_N": esc(reviews_n), "READ": esc(read).replace(" ", "&nbsp;"),
        "PROOF_LABEL": "The rating on Whop" if seo.WHOP_RATING else "A review",
        "JOIN_HERO": _join(esc, p1, url1, "hero", "btn-w", ' id="hero-join"'), "TERMS": _terms(esc, p1),
        "JOIN_CLOSE": _join(esc, p1, url1, "close", "btn-k", ' id="close-join"'),
        "JOIN_DOCK": _join(esc, p1, url1, "sticky", "btn-w btn-dock", ' tabindex="-1"'),
        "PLANS": _plan_cards(esc, offers), "BIG_QUOTE": big, "QUOTES": row, "QUOTES_N": str(n),
        "SPORTS_N": count(len(strip)), "SPORTS_LINE": esc(m2._list([m2._name(s) for s in SAID if s in strip])),
        "TAPE": "".join(f'<span{c}>{esc(m2.LONG[s])}</span>' for c in ("", ' class="dup"', ' class="dup"') for s in strip),
        "DISCORD": DISCORD, "DISCORD_N": esc(seo.DISCORD_MEMBERS),
    }
    tpl = re.sub(r"(?s)<!--(?!/?if:).*?-->\n?", "", FILES["html"].read_text(encoding="utf-8"))
    for name, show in (("RATING", bool(seo.WHOP_RATING)), ("QUOTES", bool(n)), ("NEW", new), ("OLD", not new)):
        tpl = re.sub(rf"<!--if:{name}-->(.*?)<!--/if:{name}-->", (lambda m: m.group(1)) if show else "", tpl, flags=re.S)
    marks = set(_MARK.findall(tpl))
    if marks - set(fill) or "{{" in _MARK.sub("", tpl) or "<!--if:" in tpl or "<!--/if:" in tpl:
        raise ValueError(f"start page template: unknown mark or unclosed block {sorted(marks - set(fill))[:5]}")
    out = _MARK.sub(lambda m: fill[m.group(1)], tpl)
    if craft_css:
        out = out.replace('<meta name="theme-color" content="#0c30bd">', '<meta name="theme-color" content="#060a12">', 1)
    return _ASSET.sub(lambda m: asset(m.group(1)), out).encode("utf-8")


def page(srv, raw=None):
    """(shared-response key, body) for one request. The key carries the angle key and everything else the body depends on, so one
    visitor's angle is never served to another; the body is built once per key (seo._cached, pixel added as on every public page)."""
    ak, off = angle_key(raw), gone(srv)
    key = ("start2", ak, seo.base(), tuple(u for _p, u in _offers(srv)), plans.cache_key(), tuple(m2.sports(landing_v3.sports_on())),
           seo.WHOP_RATING, seo.DISCORD_MEMBERS, off, tuple(seo._mt(f) for f in FILES.values()), landing_v3.whop_pixel_on(), landing_1223.flag_on(),
           landing_craft.flag_on(), landing_craft.start_mtime())
    return ("seo",) + key, seo._cached(key, lambda: landing_v3.pixel_page(build(srv, ak, off)))
