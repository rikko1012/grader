"""The multi-sport landing page (owner 2026-12-10: "We have more books than just PrizePicks and Underdog, we also have more props
for games than listed ... You're focusing on CS2 instead of what the product actually is"). SCOUT_LANDING_MULTI (on in the running
server, server.DEFAULT_ON; Render "0" serves the prior page byte for byte).

Its own template and assets (web/v3/landing-multi.*), as the ad page has; landing_v3.build hands over to build() here only when
ready() says so. Everything it names is read from the product's own lists, never typed in twice:
- sports: landing_v3.sports_on() (+ Dota 2 when SCOUT_DOTA_ENABLED=1, lines and history only: its letters are not published);
- pick'em apps: PrizePicks and Underdog (the board's two feeds) + dfs_platforms.PLATFORMS whose two flags are on;
- sportsbooks: book_providers "sportsbook" providers that are enabled, minus LANDING_SKIP (the landing word rule names one book
  that is never printed on a landing page; the paid odds feed is never named);
- props: PROPS below, each name tied to the code list it comes from (tests/test_landing_multi.py checks every one):
  "graded" = the stats the live model grades, "more" = stats the board lists with the line and the results at that line.
- examples: web/v3/landing-multi.json - dated rows copied from the member board, shown only after every game in the file has
  been played (played_by), labelled "Saved example ... Not current lines". Never a current line, a result, a win or a payout.
- device pictures: web/landing/multi-*.webp, three real member screens (the NBA board at 1120 px and 390 px, one NBA player card at
  820 px) rendered by the member app from its own answers saved read-only on 2026-12-11 01:53 UTC, every row from OKC at PHX
  (tip 02:00 UTC, "screens" in the examples file; played_by is past it). Removed from the pictures, nothing added: stake labels,
  the Public Record tab, the long edge note, team marks, two market names the landing never prints.
  The phone plays a tour of the app (web/landing/multi-tour-*.webp, 2026-12-11): the app bar and bottom tabs stay, the NBA, NFL
  (MIN at NE, saved 23:52 UTC before the 01:15 kickoff) and CS2 (LAG vs Voca, 02:00) boards and Alex Caruso's card with four of
  its tabs move between them, driven by landing-multi.js; same removals plus every line naming a landing-banned word. Hash-pinned in
  tests/test_landing_multi.py.
Display only: nothing here is read by the grader, forecasts or settlement. No board, feed or database read: the request path
returns the bytes landing_v3.page() keeps."""
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import plans

ROOT = Path(__file__).resolve().parent
TEMPLATE = ROOT / "web" / "v3" / "landing-multi.html"
ASSETS = {"MULTI_CSS": ROOT / "web" / "v3" / "landing-multi.css", "MULTI_JS": ROOT / "web" / "v3" / "landing-multi.js"}
DATA = ROOT / "web" / "v3" / "landing-multi.json"
_ON = ("1", "true", "on", "yes")
_CACHE = {}

LONG = {"cs2": "CS2", "lol": "League of Legends", "nba": "NBA", "nfl": "NFL", "soccer": "Soccer", "tennis": "Tennis", "dota": "Dota 2"}
LABEL = {"cs2": "CS2", "lol": "LoL", "nba": "NBA", "nfl": "NFL", "soccer": "Soccer", "tennis": "Tennis", "dota": "Dota 2"}
ORDER = ("nba", "nfl", "cs2", "lol", "soccer", "tennis", "dota")       # the page leads with NBA and NFL
BASE_APPS = (("prizepicks", "PrizePicks"), ("underdog", "Underdog"))   # the member board's own two feeds, every sport
SHORT = {"prizepicks": "PP", "underdog": "UD", "fanduel": "FD", "betrivers": "BR", "unibet_au": "UB"}
# never printed on a landing page: tests/test_landing_words.py bans the first by name; the second is a paid feed that is off
LANDING_SKIP = ("bovada", "oddsapi", "hardrockbet")

# What each sport's board lists. "graded": the stats that carry a side, a model estimate and a letter or Lean. "more": stats the
# board lists with each app's line and the last 5 / 10 / 20 results at that line, no grade. Sources (tests check each name):
#   nba / nfl  graded = sports.capabilities.SUPPORTED, more = the rest of sports.markets.MARKETS (labels from MARKETS)
#   cs2        kills and headshots (prizepicks.py / the board's two stats); lol = lol.center.forecast.STATS
#   soccer     sports.expansion_offers.PP_MARKETS["soccer"] stats seen with a letter or Lean on the member board (Dec 1 and Dec 10)
#   tennis     PP_MARKETS["tennis"] stats on the member board of Dec 10: lines and match history (no grade shown that day)
#   dota       kills and fantasy points (workspace_dota.py): lines; kills carry series history. Letters are not published.
PROPS = {
    "nba": {"graded": ("Points", "Rebounds", "Assists", "3-pointers made"),
            "more": ("Pts+Rebs+Asts", "Pts+Rebs", "Pts+Asts", "Rebs+Asts", "Steals", "Blocks", "Blks+Stls", "Turnovers")},
    "nfl": {"graded": ("Pass yards", "Rush yards", "Receiving yards", "Rush attempts", "Receptions"),
            "more": ("Pass attempts", "Pass completions", "Pass TDs", "Interceptions thrown", "Rush+Rec yards", "Pass+Rush yards", "Targets")},
    "cs2": {"graded": ("Kills", "Headshots"), "more": ()},
    "lol": {"graded": ("Kills", "Assists", "Deaths"), "more": ()},
    "soccer": {"graded": ("Shots", "Shots On Target", "Passes Attempted", "Goalie Saves", "Tackles", "Crosses", "Clearances",
                          "Attempted Dribbles", "Shots Assisted", "Outfield Fantasy Score", "Goalie Fantasy Score"), "more": ()},
    "tennis": {"graded": (), "more": ("Total Games", "Games Won", "Total Sets", "Total Tie Breaks", "Break Points Won", "Aces",
                                      "Double Faults", "Fantasy Score")},
    "dota": {"graded": (), "more": ("Kills", "Fantasy Points")},
}
# one line per sport + what its player card adds (facts about the member card, read off one open card per sport)
SPORT_COPY = {
    "nba": ("The nightly slate, every app and sportsbook on one row.",
            ("Last 5, 10 and 20 at the exact line", "Matchup: opponent pace and defense", "Head-to-head against tonight’s opponent")),
    "nfl": ("Passing, rushing and receiving props for every game of the week.",
            ("Last 5, 10 and 20 at the exact line", "Matchup: yards allowed to the position", "Today’s line beside the usual line")),
    "cs2": ("Kills and headshots for Maps 1–2 and single maps.",
            ("Map picker on HLTV history", "Likely veto from each team’s maps", "Results against the opponent’s current players")),
    "lol": ("Pro League of Legends series props.",
            ("Last 5, 10 and 20 at the exact line", "The projection beside the line", "Why the model leans Over or Under")),
    "soccer": ("Shooting, passing and keeper props across the leagues the apps post.",
               ("Last 5, 10 and 20 at the exact line", "Team shots and xG, for and against", "The projection beside the line")),
    "tennis": ("Match props for the tour events the apps post.",
               ("Results at the exact line", "Each player’s recent matches", "Lines as the apps post them")),
    "dota": ("Dota 2 series lines from PrizePicks and Underdog.",
             ("Maps 1–2 kills lines", "Series history for kills", "Both apps’ lines side by side")),
}

def _flag(name):
    return os.environ.get(name, "").strip().lower() in _ON


def flag_on():
    return _flag("SCOUT_LANDING_MULTI")


def _now():
    return datetime.now(timezone.utc)


def _ts(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _mt(f):
    try:
        return f.stat().st_mtime
    except OSError:
        return None


def data():
    """The saved examples, parsed once per file change; None when missing or unreadable."""
    mt = _mt(DATA)
    hit = _CACHE.get("data")
    if hit and hit[0] == mt:
        return hit[1]
    try:
        doc = json.loads(DATA.read_text(encoding="utf-8")) if mt is not None else None
    except Exception:
        doc = None
    _CACHE["data"] = (mt, doc)
    return doc


def ready(now=None):
    """The page is served only when the flag is on AND every game in the saved examples has been played (played_by): before
    that the prior page is served, so a line someone can still play is never printed on the free page."""
    if not flag_on():
        return False
    doc = data()
    by = _ts((doc or {}).get("played_by"))
    return bool(doc and by and (now or _now()) >= by and (doc.get("sets") or {}))


def mtimes():
    return ("multi", _mt(TEMPLATE)) + tuple(_mt(f) for f in ASSETS.values()) + (_mt(DATA),)


def sports(sp):
    """The sports the page names, NBA and NFL first: the landing's own list (+ Dota 2 when its board is on)."""
    have = list(sp) + (["dota"] if os.environ.get("SCOUT_DOTA_ENABLED") == "1" and "dota" not in sp else [])
    return [s for s in ORDER if s in have and s in PROPS]


def apps():
    """[(id, label)] of the pick'em apps on the member board: the two feeds + each extra platform whose flags are on."""
    out = list(BASE_APPS)
    try:
        import book_providers as bp
        import dfs_platforms
        for pid in dfs_platforms.PLATFORMS:
            if dfs_platforms.on(pid):
                out.append((pid, bp.providers()[pid]["label"]))
    except Exception:
        pass
    return out


def books():
    """[(id, label)] of the sportsbooks whose prices the member pages show (enabled providers of kind "sportsbook")."""
    out = []
    try:
        import book_providers as bp
        for pid, p in bp.providers().items():
            if p.get("kind") == "sportsbook" and pid not in LANDING_SKIP and bp.enabled(pid):
                out.append((pid, p["label"]))
    except Exception:
        pass
    return out


def _provider_sports(pid):
    try:
        import book_providers as bp
        return tuple(bp.providers()[pid].get("sports") or ())
    except Exception:
        return ()


def prop_count(sp):
    return sum(len(PROPS[s]["graded"]) + len(PROPS[s]["more"]) for s in sp)


# ------------------------------------------------------------------------------------------------------------------ pieces

def _num(x):
    try:
        f = float(x)
    except (TypeError, ValueError):
        return ""
    return str(int(f)) if f == int(f) else f"{f:g}"


def _side(s):
    return "Over" if str(s).lower() == "over" else "Under"


def _grade(g, side):
    """The badge words: the letter, else 'Lean Over' / 'Lean Under' (a line under the letter cut keeps Lean wording)."""
    return g if g and g != "Lean" else f"Lean {_side(side)}"


def _gcls(g):
    g = str(g or "")
    return "a" if g[:1] == "A" else "b" if g[:1] == "B" else "c" if g[:1] in ("C", "D") else "lean"


def _on_side(r, win="l10"):
    h = (r.get("hist") or {}).get(win) or {}
    if not h.get("n"):
        return None
    return (h.get("over") if r.get("side") == "over" else h.get("under")), h["n"]


def _chips(esc, r):
    out = []
    for x in r.get("lines") or []:
        mv = f'<s>{esc(_num(x["from"]))}</s>' if x.get("from") is not None and x["from"] != x["line"] else ""
        out.append(f'<span title="{esc(x["label"])}"><i>{esc(SHORT.get(x["app"], x["label"][:2].upper()))}</i>{mv}{esc(_num(x["line"]))}</span>')
    return "".join(out)


def board(esc, doc, sp):
    """(tabs, panels) of the hero board window: one panel of saved rows per sport that has them, NBA first."""
    sets = (doc or {}).get("sets") or {}
    keys = [s for s in ORDER if s in sets and s in sp and sets[s].get("rows")]
    tabs, panels = [], []
    for i, s in enumerate(keys):
        st = sets[s]
        tabs.append(f'<button type="button" role="tab" id="mb-t-{s}" aria-controls="mb-p-{s}" aria-selected="{"true" if not i else "false"}"'
                    f'{"" if not i else " tabindex=-1"} data-sp="{s}"><i aria-hidden="true"></i>{esc(LABEL[s])}</button>')
        rows = []
        for r in st["rows"]:
            g = _grade(r.get("g"), r.get("side"))
            rows.append(
                f'<li class="mb-r"><span class="mb-who"><b>{esc(r["name"])}</b><small>{esc(r["stat"])} · {esc(r["per"])} · {esc(r["match"])}</small></span>'
                f'<span class="mb-ln" aria-label="Line by app">{_chips(esc, r)}</span>'
                f'<span class="mb-sd">{_side(r["side"])} {esc(_num(r["line"]))}</span>'
                f'<span class="mb-p"><b>{esc(r["p"])}%</b><i aria-hidden="true"><u style="transform:scaleX({max(0.0, min(1.0, float(r["p"]) / 100)):.3f})"></u></i></span>'
                f'<span class="mb-g"><i class="mg {_gcls(r.get("g"))}">{esc(g)}</i></span></li>')
        panels.append(f'<div class="mb-panel" role="tabpanel" id="mb-p-{s}" aria-labelledby="mb-t-{s}" data-sp="{s}" tabindex="0"{"" if not i else " hidden"}>'
                      f'<div class="mb-h" aria-hidden="true"><span>Player and prop</span><span>Line by app</span><span>Side</span><span>Model estimate</span><span>Grade</span></div>'
                      f'<ul>{"".join(rows)}</ul>'
                      f'<p class="mb-cap">Saved example rows from the member board, {esc(st.get("date", ""))}. Not current lines. A model estimate is a chance, not a promise.</p></div>')
    return "".join(tabs), "".join(panels)


def _pick(doc, sport, want=None):
    """One saved row of a sport by a fixed rule: the first row with a letter that satisfies want (else the first row)."""
    rows = (((doc or {}).get("sets") or {}).get(sport) or {}).get("rows") or []
    for r in rows:
        if r.get("g") and r.get("g") != "Lean" and (want is None or want(r)):
            return r
    return rows[0] if rows else None


def spotlight(esc, doc, sp):
    """Reuse only completed, provider-filtered board examples. No request-time data reads."""
    controls, cards = [], []
    for sport in ORDER:
        if sport not in sp:
            continue
        row = _pick(doc, sport)
        if not row or row.get("proj") is None or not row.get("g"):
            continue
        book = next((x["label"] for x in row["lines"] if x["app"] == row["app"] and x["line"] == row["line"]), None)
        if not book or not _on_side(row):
            continue
        k, n = _on_side(row)
        side, line = _side(row["side"]), _num(row["line"])
        gap = row["proj"] - row["line"]
        position = ("above" if gap > 0 else "below") if gap else "at"
        delta = f"{_num(abs(gap))} " if gap else ""
        date = doc["sets"][sport]["date"]
        active = not cards
        controls.append(f'<button type="button" data-example="{sport}" aria-pressed="{str(active).lower()}">{esc(LABEL[sport])}</button>')
        cards.append(
            f'<article class="peek" data-game="{sport}"{"" if active else " hidden"}>'
            f'<div class="pk-player"><div><small>{esc(row["match"])} &nbsp;&middot;&nbsp; {esc(row["role"])}</small>'
            f'<h2>{esc(row["name"])}</h2></div><span>Grade<b>{esc(row["g"])}</b></span></div>'
            f'<div class="pk-line"><strong>{side} {line}</strong> {esc(row["stat"])}'
            f'<small>{esc(book)} &middot; {esc(row["per"])}</small></div>'
            f'<div class="pk-stats"><span>Model estimate<b>{esc(row["p"])}%</b></span>'
            f'<span>Projection<b>{_num(row["proj"])}</b></span><span>{side} {line}<b>{k}/{n}</b></span></div>'
            f'<div class="pk-bar" style="--count:{n};--share:{k / n:.4f}" aria-hidden="true"></div>'
            f'<p>The projection is <b>{delta}{position} the line</b>. {esc(row["name"].split()[-1])} went {side} in {k} of the last {n} {"series" if sport == "cs2" else "games"} at {line}.</p>'
            f'<small>Saved {esc(date)} &middot; Example only</small></article>')
    if not cards:
        return ""
    return ('<div id="preview"><div class="pk-switch" hidden><b>Try a sport</b>' + "".join(controls)
            + '</div><div aria-live="polite">' + "".join(cards) + '</div></div>')


def card(esc, doc):
    """The player-card section's picture: the first lettered NFL row (else NBA) with its projection, results at the line and
    every app's line. {} = no row."""
    r = _pick(doc, "nfl", lambda x: len(x.get("lines") or []) > 2) or _pick(doc, "nba")
    if not r:
        return {}
    g = _grade(r.get("g"), r.get("side"))
    wins, say = [], ""
    have = [(w, lab, _on_side(r, w)) for w, lab in (("l5", "last 5"), ("l10", "last 10"), ("l20", "last 20")) if _on_side(r, w)]
    lead = "l10" if any(w == "l10" for w, _l, _g in have) else (have[0][0] if have else "")
    for w, lab, got in have:
        on = w == lead
        if on:
            say = f"{got[0]} of the {lab if got[1] == int(lab.split()[1]) else f'last {got[1]}'}"
        wins.append(f'<li><button type="button" class="mc-t{" on" if on else ""}" aria-pressed="{"true" if on else "false"}" data-k="{got[0]}" data-n="{got[1]}" data-w="{lab}">'
                    f'<span>{lab.capitalize()}</span><b><em>{got[0]}</em><small>/{got[1]}</small></b><i aria-hidden="true"><u style="transform:scaleX({got[0] / got[1]:.3f})"></u></i></button></li>')
    lines = "".join(
        f'<li><span>{esc(x["label"])}</span><b>{esc(_num(x["line"]))}</b>'
        + (f'<em class="mg {_gcls(x.get("g"))}">{esc(_grade(x.get("g"), x.get("side")))}</em>' if x.get("side") else "<em></em>") + "</li>"
        for x in r.get("lines") or [])
    st = (((doc or {}).get("sets") or {}).get(r["sport"]) or {})
    return {"CARD_WHO": esc(r["name"]), "CARD_SUB": esc(f'{r.get("team") or ""} · {r["match"]} · {LABEL[r["sport"]]}'.strip(" ·")),
            "CARD_PROP": esc(f'{_side(r["side"])} {_num(r["line"])} {r["stat"]}'), "CARD_P": esc(r["p"]), "CARD_G": esc(g), "CARD_GCLS": _gcls(r.get("g")),
            "CARD_PROJ": esc(_num(r.get("proj"))), "CARD_LINE": esc(_num(r["line"])), "CARD_WINS": "".join(wins), "CARD_LINES": lines, "CARD_SAY": esc(say),
            "CARD_OFF": f'{100 - float(r["p"]):.1f}', "CARD_STAT": esc(r["stat"]),
            "CARD_SIDE": _side(r["side"]), "CARD_CAP": esc(f'Saved example from the member board, {st.get("date", "")}. Not a current line. A model estimate is a chance, not a promise.')}


def lines_panel(esc, doc):
    """The lines section's picture: the first saved NFL / NBA / CS2 row whose two pick'em apps list different lines, else the
    first whose apps and sportsbooks do."""
    pickem = {a for a, _l in BASE_APPS}
    for s, apps_only in (("nfl", True), ("nba", True), ("cs2", True), ("nfl", False), ("nba", False)):
        st = ((doc or {}).get("sets") or {}).get(s) or {}
        for r in st.get("rows") or []:
            ls = r.get("lines") or []
            if len({x["line"] for x in ls if not apps_only or x["app"] in pickem}) > 1:
                from collections import Counter
                top = Counter(x["line"] for x in ls).most_common(2)        # the line most apps list; a tie has none (every tile differs)
                common = top[0][0] if len(top) < 2 or top[0][1] > top[1][1] else None
                tiles = ""
                for x in ls:
                    moved = x.get("from") is not None and x["from"] != x["line"]
                    cls = " ".join(c for c in ("mv" if moved else "", "df" if x["line"] != common else "") if c)
                    attr = (f' class="{cls}"' if cls else "") + (f' data-from="{esc(_num(x["from"]))}"' if moved else "")
                    tiles += (f'<li{attr}><span>{esc(x["label"])}</span><b>{esc(_num(x["line"]))}</b>'
                              + (f'<small>Opened {esc(_num(x["from"]))}</small>' if moved else "")
                              + ('<i class="ml-d">Line differs</i>' if x["line"] != common else "")
                              + (f'<em class="mg {_gcls(x.get("g"))}">{esc(_grade(x.get("g"), x.get("side")))} · {esc(x["p"])}%</em>' if x.get("side") else "")
                              + "</li>")
                return {"GAP_WHO": esc(f'{r["name"]} · {r["stat"]} · {r["match"]}'), "GAP_TILES": tiles,
                        "GAP_CAP": esc(f'Saved example from the member board, {st.get("date", "")}. Not a current line.')}
    return {}


def slip(esc, doc):
    """The slip demo: PrizePicks rows of the same day only (NBA, NFL, NBA), each with a letter, so the slip never mixes dates or
    apps. {} = fewer than two such rows."""
    lettered = lambda x: x.get("app") == "prizepicks" and x.get("g") not in (None, "Lean")   # noqa: E731
    sets = (doc or {}).get("sets") or {}
    a_ = [r for r in (sets.get("nba") or {}).get("rows") or [] if lettered(r)]
    b_ = [r for r in (sets.get("nfl") or {}).get("rows") or [] if lettered(r)]
    legs = (a_[:1] + b_[:1] + a_[1:2])[:3]
    if len(legs) < 2:
        return {}
    html = "".join(
        f'<li class="ms-leg" data-sp="{x["sport"]}"><i aria-hidden="true"></i><span><b>{esc(x["name"])}</b>'
        f'<small>{_side(x["side"])} {esc(_num(x["line"]))} {esc(x["stat"])} · {esc(x["match"])}</small></span>'
        f'<span class="ms-p">{esc(x["p"])}%</span><em class="mg {_gcls(x["g"])}">{esc(x["g"])}</em></li>' for x in legs)
    date = (sets.get("nba") or {}).get("date", "")
    return {"SLIP_LEGS": html, "SLIP_N": str(len(legs)),
            "SLIP_CAP": esc(f"Saved examples from the member board, {date}. Not current lines. A model estimate is a chance, not a promise.")}


def sports_tabs(esc, sp, glyph):
    """(tab buttons, panels) of the sports switcher: every sport that is on, its graded stats and the other stats on its board."""
    tabs, panels = [], []
    for i, s in enumerate(sp):
        blurb, adds = SPORT_COPY[s]
        pr = PROPS[s]
        lists = ""
        if pr["graded"]:
            lists += (f'<p class="sp-lab">Graded: side, model estimate, letter grade or Lean</p><ul class="sp-mk" aria-label="Graded props">'
                      + "".join(f"<li>{esc(m)}</li>" for m in pr["graded"]) + "</ul>")
        if pr["more"]:
            lists += (f'<p class="sp-lab">{"Also on" if pr["graded"] else "On"} the board: each app’s line and results at that line</p>'
                      f'<ul class="sp-mk more" aria-label="Lines and results">' + "".join(f"<li>{esc(m)}</li>" for m in pr["more"]) + "</ul>")
        tabs.append(f'<button type="button" role="tab" id="sp-t-{s}" aria-controls="sp-p-{s}" aria-selected="{"true" if not i else "false"}"'
                    f'{"" if not i else " tabindex=-1"} data-sp="{s}"><i aria-hidden="true"></i>'
                    + (f'<span class="lg">{esc(LONG[s])}</span><span class="sh">{esc(LABEL[s])}</span>' if LONG[s] != LABEL[s] else esc(LONG[s])) + '</button>')
        panels.append(f'<div class="sp-panel" role="tabpanel" id="sp-p-{s}" aria-labelledby="sp-t-{s}" data-sp="{s}" tabindex="0"{"" if not i else " hidden"}>'
                      f'<div class="sp-main"><svg class="sp-gl" viewBox="0 0 24 24" aria-hidden="true">{glyph.get(s, glyph.get("cs2", ""))}</svg><h3>{esc(LONG[s])}</h3><p>{esc(blurb)}</p>'
                      f'{lists}</div>'
                      f'<div class="sp-side"><p>On the {esc(LONG[s])} card</p><ul>{"".join(f"<li>{esc(a)}</li>" for a in adds)}</ul></div></div>')
    return "".join(tabs), "".join(panels)


def shown(doc, ap, bk):
    """The saved examples with each row's lines cut to the apps and sportsbooks that are on (a switched-off name is never
    printed), each under the provider's own label."""
    label = dict(ap + bk)
    out = {"sets": {}}
    for k, st in ((doc or {}).get("sets") or {}).items():
        rows = [dict(r, lines=[dict(x, label=label[x["app"]]) for x in r.get("lines") or [] if x["app"] in label]) for r in st.get("rows") or []]
        out["sets"][k] = dict(st, rows=rows)
    return out


def _list(names):
    names = list(names)
    if not names:
        return ""
    return names[0] if len(names) < 2 else ", ".join(names[:-1]) + " and " + names[-1]


def _template():
    mt = mtimes()
    hit = _CACHE.get("tpl")
    if hit and hit[0] == mt:
        return hit[1]
    import landing_v3 as lv
    text = TEMPLATE.read_text(encoding="utf-8")
    for k, f in {**lv.STORY_ASSETS, "HERO_CSS": lv.HERO_ASSETS["HERO_CSS"], **lv.PRO_ASSETS, **ASSETS}.items():
        body = f.read_text(encoding="utf-8")
        # Only the shared page styles apply here. Skip the retired hero and its widgets.
        if k == "HERO_CSS" and "/* ==== CRO pass" in body:
            body = body[body.index("/* ==== CRO pass"):]
        if f.suffix == ".css":
            body = re.sub(r"(?s)/\*.*?\*/", "", body)
        text = text.replace("{{" + k + "}}", body)
    _CACHE["tpl"] = (mt, text)
    return text


def build(srv, join_url, fetch=True):
    """The page bytes. Reads the reviews answer only (as the ad page does): no board, no feed. One prebuilt bytes object."""
    import landing_v3 as lv
    esc = lv.esc
    doc = data()
    inp = lv._inputs(srv, fetch, board=False)
    sp = sports(lv.sports_on())
    ap, bk = apps(), books()
    head, cards, nrv, avg = lv.wall(inp["reviews"], stars=True)
    base = lv.public_base()
    grid = plans.grid_html({"monthly": join_url, "weekly": lv.weekly_url(srv)})
    sp_tabs, sp_panels = sports_tabs(esc, sp, lv.PRO_GLYPH)
    names = [LONG[s] if s in ("cs2", "lol", "nba", "nfl", "dota") else LONG[s].lower() for s in sp]
    graded = [s for s in sp if PROPS[s]["graded"]]
    rest = [s for s in sp if not PROPS[s]["graded"]]
    app_names, book_names = [b for _a, b in ap], [b for _a, b in bk]
    brands = app_names + book_names
    cs2_apps = [b for a_, b in ap if a_ in dict(BASE_APPS) or "cs2" in _provider_sports(a_)]
    scr = (doc or {}).get("screens") or {}
    doc = shown(doc, ap, bk)
    import workspace_newsports as ns
    extra = [ns.LABEL[k] for k in ns.enabled()]
    mb_tabs, mb_panels = board(esc, doc, sp)
    cd, gp, hw = card(esc, doc), lines_panel(esc, doc), slip(esc, doc)
    low = lambda s: LONG[s] if s in ("cs2", "lol", "nba", "nfl", "dota") else LONG[s].lower()   # noqa: E731
    cover = f"Grades cover {_list([low(s) for s in graded])}." if graded else ""
    if rest:
        cover += f" {_list([LONG[s] for s in rest])} {'show' if len(rest) > 1 else 'shows'} each app’s line with player history."
    fill = {
        "JOIN_URL": esc(join_url), "WEEKLY_URL": esc(lv.weekly_url(srv)), "PRICE_M": esc(lv.PRICE_M), "PRICE_W": esc(lv.PRICE_W),
        "PLAN_GRID": grid, "PLAN_WORDS": esc(plans.words()), "BASE": esc(base),
        "SPORT_N": str(len(sp)), "APP_N": str(len(ap)), "BOOK_N": str(len(bk)), "PROP_N": str(prop_count(sp)),
        "SPORT_LONG": esc(_list(names)),
        "SPORT_DOTS": "".join(f'<li data-sp="{s}"><i aria-hidden="true"></i>{esc(LABEL[s])}</li>' for s in sp),
        "APP_LIST": esc(_list(app_names)), "BOOK_LIST": esc(_list(book_names)),
        "APP_CHIPS": "".join(f"<li>{esc(b)}</li>" for b in app_names), "BOOK_CHIPS": "".join(f"<li>{esc(b)}</li>" for b in book_names),
        "BRANDS": esc(_list(brands) if len(brands) < 3 else ", ".join(brands[:-1]) + " or " + brands[-1]),
        "COVER": esc(cover), "CS2_APPS": esc(_list(cs2_apps)),
        "PREVIEW": spotlight(esc, doc, sp), "ADDITIONAL": esc(_list(extra)),
        "MB_TABS": mb_tabs, "MB_PANELS": mb_panels, "SP_TABS": sp_tabs, "SP_PANELS": sp_panels,
        "SCREEN_DATE": esc(scr.get("date", "")),
        **cd, **gp, **hw,
        "RV_HEAD": head, "RV_CARDS": cards, "RV_N": str(nrv), "RV_AVG": f"{avg:.1f}" if avg is not None else "",
        "RV_LINE": (f'<span aria-hidden="true"><span class="star">★</span>&nbsp;{avg:.1f} ·&nbsp;</span><span class="sr-only">Rated {avg:.1f} out of 5 from </span>'
                    f'{nrv} reviews, all published' if avg is not None else f"{nrv} reviews, all published"),
    }
    out = _template()
    for name, on in (("BASE", bool(base)), ("RATING", avg is not None and nrv > 0), ("REVIEWS", bool(nrv)), ("RVCARDS", bool(cards)),
                     ("ADDITIONAL", bool(extra)), ("GENIE", _flag("SCOUT_GENIE")), ("EV", _flag("SCOUT_PICKEM_EV")),
                     ("PLANS", bool(grid)), ("BOOKS", bool(bk)), ("BOARD", bool(mb_tabs)), ("CARD", bool(cd)), ("GAP", bool(gp)),
                     ("SLIP", bool(hw)), ("SPORTS", bool(sp_tabs)), ("SCREENS", bool(scr.get("date")))):
        out = re.sub(rf"<!--if:{name}-->(.*?)<!--/if:{name}-->", (lambda m: m.group(1)) if on else "", out, flags=re.S)
    out = re.sub(r"\{\{([A-Z_0-9]+)\}\}", lambda m: fill.get(m.group(1), ""), out)
    return lv._seo(out.encode("utf-8"))
