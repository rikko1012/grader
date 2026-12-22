"""start-v2-1221 (owner 2026-12-21: "we need a high converting landing page"): the rebuilt ad-entry page, /start. seo.py routes to
it behind SCOUT_START_V2 (default on); "0", ?v=1, or any failure here serves the 2026-12-19 page (seo.start_page) byte for byte.
That page's template, style and builder are untouched; this one has its own files (web/seo/start2.html / .css / .js).

What changed, and why (brief: cs2_scout_ops/logs/landing_1221/BRIEF.md):
- the headline is the ad the visitor clicked: ?angle= picks one of ANGLES; anything else gets DEFAULT. The query value is never
  printed and never part of a cache key - only one of five fixed keys is (angle_key);
- the first ask is Weekly (what new members buy most), its price in the button; Monthly is the second choice beside it. Both are
  plain checkout links from the existing plan helpers; every price and term prints from plans.py. A plan that is not offered
  (plans.visible) is not shown; with no plan to offer the build fails and the page of before is served;
- proof on the first screen: the membership's Whop rating (seo.WHOP_RATING, a dated constant, named as the membership's) and the
  site's own rating; one section down, members' own words. Only the reviews listed in seo.START_QUOTES are ever quoted, word for
  word, and only while each is still published exactly as it was read (review_bits): a new review never reaches this page;
- the product before the second ask: the saved member-board rows of 2026-12-19's page (seo.start_rows / seo._start_row, so the
  held groups stay out), the row that is the saved player card first, and under it that card's last 10 games as a bar chart drawn
  in HTML. No picture is used: the saved screens carry an athlete's name and face;
- the free Discord as the step for visitors not ready to pay; a click counter (landing_funnel.py) on every Join and Discord link.

Ad-page rules kept: research-tool wording, no athlete, team, app or book name, no result or return claim, "Lean Over / Lean
Under", chances to 0.1%, every number computed or a dated constant.

Capacity: one body per (angle key, inputs), built once and kept (seo._cached); a request reads the shared reviews answer (the
single-flight entry /api/reviews and the home page use), compares it by identity with the one already digested, and sends the kept
bytes. 700 visitors build nothing. Display only: nothing here is read by the grader, stakes, forecasts or settlement."""
import hashlib
import json
import re

import landing_multi as lm
import landing_multi2 as m2
import landing_multi3 as m3
import landing_v3
import plans
import seo

FILES = {"html": seo.WEB / "start2.html", "CSS": seo.WEB / "start2.css", "JS": seo.WEB / "start2.js"}
DISCORD = "https://discord.gg/EDS8SapbtH"          # the link the home page nav, footer and the 2026-12-19 page already use
TITLE = "Prop Grader · Player stat lines, projected and graded"                     # the same as the 2026-12-19 page
DESC = "A research tool for player stat lines: a projection, a model estimate and a letter grade or Lean on each graded line."

# ad angle -> (headline line 1, line 2 (the gradient span), subhead). v4_check and v4_byhand are their ads' own headlines
# (ads_v4/pg_check_4x5.png, pg_byhand_4x5.png); v4_proof is fixed copy and adds the member quote that is its ad's own headline
# (seo.START_HERO_QUOTE; review_bits), or no quote at all.
ANGLES = {
    "v4_check": ("Stop tailing.", "Check it first.",
                 "The projection, the model estimate and the grade behind a player stat line, before you trust anyone’s call."),
    "v4_byhand": ("By hand, or", "on one board.",
                  "One board for player stat lines: the projection, a model estimate and the last 5, 10 and 20 games at your exact line."),
    "v4_proof": ("Stats and reasons", "behind each grade.",
                 "A research tool for player stat lines: the projection, the model estimate and the reasons behind each grade."),
}
DEFAULT = ("Check the numbers", "before you decide.",
           "A research tool for player stat lines: a projection, a model estimate and a letter grade or Lean on each graded line.")
QUOTE_ANGLE = "v4_proof"
QUOTE_MAX = 90                                     # characters: the hero quote stays two lines on a phone
CARDS_N = 3
CHECK = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8.5l3.2 3L13 4.5"/></svg>'
COLOR = {"nba": "#ff9b54", "nfl": "#4fd18b", "cs2": "#39d0bb"}
_MARK = re.compile(r"\{\{([A-Z_0-9]+)\}\}")
_RV = [(object(), None, None)]                     # (the shared reviews body last digested, its review_bits, the list it was read with)


def angle_key(raw):
    """One of five fixed keys for any ?angle= value: the angle itself, 'none' (no value) or 'other' (anything else)."""
    if raw is None or raw == "":
        return "none"
    return raw if raw in ANGLES else "other"


# ----------------------------------------------------------------------------------------------------------------- reviews

def review_digest(r):
    """What a listed review is compared by (seo.START_QUOTES): its stars, title and text, exactly as published."""
    return hashlib.blake2b(f'{r.get("stars")}\n{r.get("title") or ""}\n{r.get("body") or ""}'.encode("utf-8"), digest_size=10).hexdigest()


def _listed(reviews):
    """[(review id, (stars, quote, date, cut))] for the seo.START_QUOTES entries that may print now, in the list's order, one per
    review. An entry prints only when a published review has its id, still has the digest it was read with (so not one word,
    star or title has changed), carries no photo, and the listed words are one run of whole sentences of its text. The listed
    words must also pass the ad word rule and the home page's own sentence rule. Nothing about any other review is looked at,
    so a new review changes nothing here."""
    by_id = {}
    for r in reviews or []:
        if isinstance(r, dict) and isinstance(r.get("id"), int):
            by_id.setdefault(r["id"], r)
    out = []
    for rid, quote, digest in seo.START_QUOTES:
        r = by_id.get(rid)
        if r is None or any(rid == x for x, _c in out) or r.get("photos") or review_digest(r) != digest or seo.AD_WORDS.search(quote) or landing_v3._MONEY.search(quote):
            continue
        sents = landing_v3._sentences(r.get("body"))
        runs = {" ".join(sents[i:j]) for i in range(len(sents)) for j in range(i + 1, len(sents) + 1)}
        if quote not in runs:
            continue
        stars = r["stars"] if isinstance(r.get("stars"), int) and 1 <= r["stars"] <= 5 else None
        out.append((rid, (stars, quote, landing_v3._date(landing_v3._ts(r.get("created"))), quote != " ".join(sents))))
    return out


def review_bits(doc, extra=()):
    """What the page prints from the site's published reviews (the /api/reviews page document, or None; extra = listed reviews
    read by id because they are older than that page): n, avg (from 10 reviews, landing_v3.wall's rule), cards
    [(stars, quote, date, cut)] in seo.START_QUOTES' order, and the v4_proof quote (quote, date): seo.START_HERO_QUOTE's entry
    while it may print and fits the hero (QUOTE_MAX), else None. Never another review in its place. Nothing is edited."""
    s = (doc or {}).get("summary") or {}
    try:
        n = int(s.get("count") or 0)
        avg = float(s["average"]) if n >= 10 and s.get("average") is not None else None
    except (TypeError, ValueError):
        n, avg = 0, None
    ok = _listed(list((doc or {}).get("reviews") or []) + list(extra or [])) if n else []
    hero = dict(ok).get(seo.START_HERO_QUOTE)
    bits = {"n": n, "avg": avg, "cards": [c for _rid, c in ok][:CARDS_N],
            "quote": (hero[1], hero[2]) if hero and len(hero[1]) <= QUOTE_MAX else None}
    bits["digest"] = hashlib.blake2b(repr(sorted(bits.items())).encode("utf-8"), digest_size=10).hexdigest()
    return bits


def _older(srv, doc):
    """The listed reviews that are not on the newest page (it holds reviews.PAGE_SIZE), read by id through the shared store: one
    read per reviews generation, shared by every visitor. [] when the page already holds them all, or when the read fails (those
    quotes are then simply not shown)."""
    have = {r.get("id") for r in (doc or {}).get("reviews") or [] if isinstance(r, dict)}
    need = tuple(sorted({rid for rid, _q, _d in seo.START_QUOTES} - have))
    if not need or not (doc or {}).get("more"):
        return []
    try:
        import reviews
        st, body = srv.shared(("start2_quotes", reviews.GEN[0], str(reviews.db_path()), need),
                              lambda: (200, json.dumps(reviews.public_by_ids(need)).encode()), ttl=300)
        return json.loads(body) if st == 200 and body else []
    except Exception:
        return []


def _reviews(srv):
    """review_bits of the shared reviews answer: digested once per answer (compared by identity), never per request. A read that
    fails keeps the last digested answer; the reviews page switched off = no reviews."""
    try:
        import reviews
        if not reviews.page_on():
            body = None
        else:
            st, body = srv.shared(landing_v3._reviews_key(), lambda: (200, json.dumps(reviews.public_page("new", 0)).encode()), ttl=300)
            if st != 200 or not body:
                raise ValueError("reviews unavailable")
    except Exception:
        last = _RV[0][1]
        return last if last is not None else review_bits(None)
    hit = _RV[0]
    if hit[0] is body and hit[1] is not None and hit[2] == seo.START_QUOTES:
        return hit[1]
    try:
        doc = json.loads(body) if body else None
    except ValueError:
        doc = None
    bits = review_bits(doc, _older(srv, doc) if isinstance(doc, dict) else ())
    _RV[0] = (body, bits, seo.START_QUOTES)
    return bits


def _card(esc, stars, quote, date, cut):
    """One review card: landing_v3.wall(stars=True)'s markup (tests/test_start_v2_1221.py holds the two equal)."""
    st = (f'<p class="rq-st"><span aria-hidden="true">{"★" * stars}<i>{"★" * (5 - stars)}</i></span>'
          f'<span class="sr-only">Rated {stars} out of 5</span></p>') if stars else ""
    more = ' <a class="tl" href="/reviews">Full review</a>' if cut else ""
    return (f'<li><figure class="rq">{st}<blockquote><p>&ldquo;{esc(landing_v3.curly(quote))}&rdquo;</p></blockquote>'
            f'<figcaption>Paying member, {esc(date)}{more}</figcaption></figure></li>')


def _pill(esc, avg, n, what, cls=""):
    return (f'<a class="pill{cls}" href="#reviews"><span class="star" aria-hidden="true">★</span><span class="sr-only">Rated {esc(avg)} out of 5 '
            f'from {esc(n)} {what}</span><span aria-hidden="true"><b>{esc(avg)}</b> · {esc(n)} {what}</span></a>')


def _reviews_html(esc, bits, quote=False):
    """(pills, tiles, cards, small print, site line) of the hero and the reviews section; each '' when there is nothing to show.
    The Whop figure is always named as the membership's (it rates the whole membership, not this tool alone). The site's own
    rating is the figure the ads print: it sits beside the Whop pill, or, when the hero carries a member's quote (quote=True),
    under that quote as on the ad (the site line), so the first screen of a phone still holds the whole ask."""
    whop, site = seo.WHOP_RATING, bits["avg"] is not None and bits["n"] > 0
    pill = tiles = fine = line = ""
    stars = '<p class="st" aria-hidden="true">★★★★★</p>'
    if whop:
        avg, n, read = (esc(x) for x in whop)
        pill = _pill(esc, avg, n, "membership reviews on Whop")
        tiles += (f'<li class="tile w">{stars}<p class="n"><b>{avg}</b><span>out of 5</span></p><p class="w1">{n} membership reviews on Whop</p>'
                  f'<p class="w2">Read {read}</p></li>')
        fine = "The Whop rating is for the whole membership, which includes Prop Grader."
    if site:
        avg, n = f'{bits["avg"]:.1f}', str(bits["n"])
        if not pill:                                    # the 2026-12-19 page's pill
            pill = (f'<a class="pill" href="#reviews"><span class="star" aria-hidden="true">★</span><span class="sr-only">Rated </span>'
                    f'<b>{avg}</b><span class="sr-only"> out of 5</span> from {n} member reviews</a>')
        elif quote:
            line = f"{avg} from {n} member reviews on this site"
        else:
            pill += _pill(esc, avg, n, "member reviews on this site", " p2")
        tiles += (f'<li class="tile">{stars}<p class="n"><b>{avg}</b><span>out of 5</span></p><p class="w1">{n} member reviews on this site</p>'
                  f'<p class="w2"><a href="/reviews">Read all {n} reviews</a></p></li>')
    cards = "".join(_card(esc, *c) for c in bits["cards"])
    if cards:
        fine += (" " if fine else "") + "Quotes are from this site’s published reviews, word for word."
    return (f'<p class="pills">{pill}</p>' if pill else "", f'<ul class="tiles">{tiles}</ul>' if tiles else "",
            f'<ul class="rvs">{cards}</ul>' if cards else "", fine, line)


# -------------------------------------------------------------------------------------------------------------------- demo

def _ordered(doc, sport):
    """(rows, card): the sport's rows seo.start_rows allows, the row that IS the saved player card first (same stat, period, line,
    side and chance); card is None when no row is."""
    rows = seo.start_rows(doc, sport)
    card = ((doc or {}).get("cards") or {}).get(sport) or {}
    same = next((r for r in rows if card and all(r.get(k) == card.get(k) for k in ("stat", "per", "line", "side", "p"))), None)
    if same is None:
        return rows, None
    return [same] + [r for r in rows if r is not same], card


def _chart(esc, row, card):
    """The saved card's last 10 games against its line, as HTML bars under the row it belongs to: oldest first, the value above
    each bar, a date under every second one, games on the model's side solid. '' unless the card has 10 saved games whose count on
    the model's side equals the row's own L10 cell (so the chart can never disagree with the row above it)."""
    games = (card or {}).get("games") or []
    side = "over" if str(row.get("side")).lower() == "over" else "under"
    l10 = (row.get("hist") or {}).get("l10") or {}
    try:
        line = float(row["line"])
        last = [(str(d), float(v)) for d, v in games[-10:]]
    except (KeyError, TypeError, ValueError):
        return ""
    vals = [v for _d, v in last]
    on = [(v > line) if side == "over" else (v < line) for v in vals]
    if len(last) != 10 or l10.get("n") != 10 or l10.get(side) != sum(on):
        return ""
    num, srt = lm._num, sorted(vals)
    top = max(vals + [line]) or 1
    bars = "".join(
        f'<li class="{"pu" if v == line else "on" if o else "off"}" style="--v:{max(0.03, v / top):.3f}"><b>{esc(num(v))}</b><i></i>'
        + (f"<small>{esc(d)}</small>" if j % 2 == 0 else "") + "</li>" for j, ((d, v), o) in enumerate(zip(last, on)))
    ln = esc(num(line))
    return (f'<li class="rp"><div class="rp-h"><p class="rp-k">Recent results</p><p class="rp-m">{esc(row.get("stat", ""))}, {esc(row.get("per", ""))}</p></div>'
            f'<p class="rp-s">{lm._side(side)} {ln} <b>{sum(on)} of 10</b> · Average <b>{esc(num(round(sum(vals) / 10, 1)))}</b> · '
            f'Median <b>{esc(num(round((srt[4] + srt[5]) / 2, 1)))}</b></p>'
            f'<ol class="bars" style="--ly:{line / top:.3f}" data-l="Line {ln}" aria-label="The last 10 games against the line {ln}, oldest first.">{bars}</ol>'
            f'<p class="rp-n"><i aria-hidden="true"></i>Solid bars: games on the model’s side of the line.</p></li>')


def _key(esc, row):
    """One line over a sport's rows that names the first row's own four figures (the row markup is the 2026-12-19 page's and
    carries no labels): the line, the projection, the model estimate for its side, and the letter or Lean."""
    side = "over" if str(row.get("side")).lower() == "over" else "under"
    g = lm._grade(row.get("g"), side)
    grade = (f"<b>{esc(g)}</b> means the estimate is short of the cut-off for a letter grade" if g.startswith("Lean")
             else f"<b>{esc(g)}</b> is the grade")
    return (f'<p class="key"><em>Reading the first row:</em> <b>{esc(lm._num(row.get("line")))}</b> is the line, '
            f'<b>Proj. {esc(lm._num(row.get("proj")))}</b> is where the model expects the stat, '
            f'<b>{lm._side(side)} {esc(row.get("p"))}%</b> is the model estimate for that side, and {grade}.</p>')


def _demo(esc, doc, sp):
    """(first sport key, tabs, panels, other sports) of the sport question."""
    keys = [s for s in seo.START_SPORTS if s in sp and seo.start_rows(doc, s)]
    tabs = panels = ""
    for i, s in enumerate(keys):
        tabs += (f'<button type="button" role="tab" id="st-t-{s}" aria-controls="st-p-{s}" aria-selected="{"false" if i else "true"}"'
                 f'{" tabindex=-1" if i else ""} data-sp="{s}" data-ev="sport_tap" style="--c:{COLOR[s]}"><i aria-hidden="true"></i>{esc(m2.LABEL[s])}</button>')
        rows, card = _ordered(doc, s)
        chart = _chart(esc, rows[0], card) if card else ""
        items = seo._start_row(esc, rows[0]) + chart + "".join(seo._start_row(esc, r) for r in rows[1:])
        more = (f'<button type="button" class="all-b" aria-expanded="false" aria-controls="st-r-{s}" data-ev="rows_more">Show {len(rows) - 3} more</button>'
                if len(rows) > 3 else "")                 # three rows first; script only (without script every row is there)
        panels += (f'<div role="tabpanel" id="st-p-{s}" aria-labelledby="st-t-{s}"{" hidden" if i else ""}>'
                   f'{_key(esc, rows[0])}<ul class="rows{" hp" if chart else ""}{"" if i else " in"}" id="st-r-{s}">{items}</ul>{more}</div>')
    return (keys[0] if keys else "cs2"), tabs, panels, [m2._name(x) for x in sp if x not in keys]


# ------------------------------------------------------------------------------------------------------------------- plans

def _renew(p):
    """'Renews weekly' from plans.terms ('Renews weekly until you cancel.'); any other wording prints whole."""
    t, tail = plans.terms(p), " until you cancel."
    return t[:-len(tail)] if t.startswith("Renews") and t.endswith(tail) else t


def _offers(srv):
    """[(plan, checkout link)] the page asks for, Weekly first then Monthly, each only while it is offered (plans.visible)."""
    on = {p.key for p in plans.visible()}
    url = {"weekly": lambda: landing_v3.weekly_url(srv), "monthly": srv.landing_monthly_url}
    return [(plans.get(k), url[k]()) for k in ("weekly", "monthly") if k in on]


def _plan_cards(esc, offers):
    out = ""
    for i, (p, url) in enumerate(offers):
        tag = '<span class="pl-tag">Lowest commitment</span>' if not i and len(offers) > 1 and p.key == "weekly" else ""
        out += (f'<li><div class="pl{"" if i else " ft"}">{tag}<h3 class="pl-n">{esc(p.label)}</h3>'
                f'<p class="pl-p"><b>{esc(plans.money(p.price_cents))}</b><span>{esc(plans.per_word(p))}</span></p><p class="pl-t">{esc(plans.terms(p))}</p>'
                f'<a class="btn" href="{esc(url)}" data-ev="join_click" data-pos="plans_{p.key}" data-plan="{p.key}">Join {esc(p.label.lower())}</a></div></li>')
    return out


# ------------------------------------------------------------------------------------------------------------------- build

def _asset(name):
    """A style or script file with its comments and indentation taken out (inlined, as the 2026-12-19 page inlines its own)."""
    body = re.sub(r"(?s)/\*.*?\*/", "", FILES[name].read_text(encoding="utf-8"))
    return re.sub(r"\n\s*", "" if name == "CSS" else "\n", body).strip()


def build(srv, ak, bits):
    """The page bytes for one angle key. Raises when no plan is offered or the template itself is broken: a mark with no value,
    or an unclosed block (the caller serves the page of before). The check is on the template, before it is filled, so nothing
    a member wrote can fail it."""
    esc = landing_v3.esc
    doc = m3.data() or {}
    sp = m2.sports(landing_v3.sports_on())
    offers = _offers(srv)
    if not offers:
        raise ValueError("no plan to offer")
    (p1, url1), second = offers[0], (offers[1] if len(offers) > 1 else None)
    a, b, sub = ANGLES.get(ak, DEFAULT)
    first, tabs, panels, other = _demo(esc, doc, sp)
    quote = bits["quote"] if ak == QUOTE_ANGLE else None
    pill, tiles, cards, fine, site_line = _reviews_html(esc, bits, bool(quote))
    names = [m2._name(x) for x in sp]
    graded = [m2._name(x) for x in sp if m2.props(x)["graded"]]
    app_n = len(lm.apps())
    labels = [p.label for p, _u in offers]
    if second:
        cost = (f"{p1.label} is {plans.price_text(p1)}. {second[0].label} is {plans.price_text(second[0])}. Both open the same Prop Grader "
                "with every sport, and each renews until you cancel.")
    else:
        cost = f"{p1.label} is {plans.price_text(p1)}. It opens the full Prop Grader with every sport, and it renews until you cancel."
    fill = {
        "TITLE": esc(TITLE), "DESC": esc(DESC), "URL": esc(seo.base() + seo.START_PATH), "BASE": esc(seo.base()),
        "CSS": _asset("CSS"), "JS": _asset("JS"), "ANGLE": ak, "FIRST": first, "PILL": pill,
        "H1_A": esc(a), "H1_B": esc(b), "SUB": esc(sub),
        "QUOTE": esc(landing_v3.curly(quote[0])) if quote else "", "QUOTE_DATE": esc(quote[1]) if quote else "",
        "QUOTE_SITE": f"<span>{esc(site_line)}</span>" if quote and site_line else "",
        "URL_1": esc(url1), "PLAN_1": p1.key, "TEXT_1": esc(plans.price_text(p1)), "RENEW_1": esc(_renew(p1)),
        "PRICE_1": esc(plans.money(p1.price_cents)), "PER_1": esc(plans.per_word(p1)), "LABEL_1": esc(p1.label.lower()),
        "URL_M": esc(second[1]) if second else "", "TEXT_M": esc(plans.price_text(second[0])) if second else "",
        "DATE": esc((doc.get("screens") or {}).get("date") or ""), "TABS": tabs, "PANELS": panels,
        "MOVES": esc(m3.MOVES), "CHANCE": esc(m3.CHANCE), "OTHER": esc(m2._list(other)) if other else "",
        "RV_TILES": tiles, "RV_CARDS": cards, "RV_FINE": esc(fine), "APP_N": str(app_n),
        "PLANS_LINE": esc(f"{labels[0]} and {labels[1]} open the same Prop Grader." if second else f"{labels[0]} opens the full Prop Grader."),
        "PLS_ONE": "" if second else " one", "PLAN_CARDS": _plan_cards(esc, offers), "STEP_PLANS": esc(" or ".join(labels)),
        "DISCORD": DISCORD, "DISCORD_N": esc(seo.DISCORD_MEMBERS), "FAQ_COST": esc(cost),
        "FAQ_GET": "The full Prop Grader on either plan." if second else "The full Prop Grader.",
        "SPORT_LINE": esc(m2._list(names) + ". Letter grades are on " + m2._list(graded) + "."),
    }
    tpl = FILES["html"].read_text(encoding="utf-8")
    for name, on in (("QUOTE", bool(quote)), ("SECOND", bool(second)), ("DEMO", bool(tabs)), ("OTHER", bool(other)),
                     ("REVIEWS", bool(tiles or cards)), ("APPS", app_n >= 2)):
        tpl = re.sub(rf"<!--if:{name}-->(.*?)<!--/if:{name}-->", (lambda m: m.group(1)) if on else "", tpl, flags=re.S)
    marks = set(_MARK.findall(tpl))
    if marks - set(fill) or "{{" in _MARK.sub("", tpl) or "}}" in _MARK.sub("", tpl) or "<!--if:" in tpl or "<!--/if:" in tpl:
        raise ValueError(f"start page template: unknown mark or unclosed block {sorted(marks - set(fill))[:5]}")
    return _MARK.sub(lambda m: fill[m.group(1)], tpl).encode("utf-8")     # one pass: a filled value is never read as a mark


def page(srv, raw=None):
    """(shared-response key, body) for one request. The key carries the angle key and everything else the body depends on, so one
    visitor's angle is never served to another; the body is built once per key (seo._cached, pixel added as on every public page)."""
    ak = angle_key(raw)
    bits = _reviews(srv)
    key = ("start2", ak, seo.base(), tuple(u for _p, u in _offers(srv)), plans.cache_key(), tuple(m2.sports(landing_v3.sports_on())),
           m2.switches(), len(lm.apps()), seo.WHOP_RATING, seo.DISCORD_MEMBERS, bits["digest"], tuple(seo._mt(f) for f in FILES.values()),
           seo._mt(m3.DATA), landing_v3.whop_pixel_on())
    return ("seo",) + key, seo._cached(key, lambda: landing_v3.pixel_page(build(srv, ak, bits)))
