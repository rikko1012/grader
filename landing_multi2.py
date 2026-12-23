"""The multi-sport landing, second pass (owner 2026-12-12: "Upgrade/ Update the landing page with the new additions we added and
the new look"). SCOUT_LANDING_MULTI2 (on in the running server, server.DEFAULT_ON; Render "0" serves the 2026-12-10 multi page,
landing_multi.py, byte for byte). The first pass's module, template, pictures and saved examples are untouched: this page has its
own (web/v3/landing-multi2.*, web/landing/multi2-*.webp), and landing_v3 hands over to build() here only when ready() says so.

Rules (the first pass's, kept):
- everything the page names is read from the product's own lists, never typed in twice:
  sports     landing_multi.sports() (the four, soccer / tennis, Dota 2 by their switches) + each new sport board whose MEMBER switch
             is on (workspace_newsports.enabled(): SCOUT_NEWSPORT_MEMBER_<SPORT>, the switch the member tab reads). A new sport board
             lists every line; some rows carry a model estimate; none carries a letter grade. The page says "lines and results at
             the line, with a model estimate where the model has one" for them, never "graded";
  Dota 2     its kills are named as graded only while the owner's Dota letters switch is set (dota_letters(): the forecasts are
             shown and SCOUT_DOTA_GRADES_OWNER_ON names a model version, gradecore.dota_policy); else lines only;
  apps / sportsbooks   landing_multi.apps() / books() (LANDING_SKIP kept: one sportsbook is never named on a landing page);
  props      props(sport): "graded" = stats seen on the member board with a side, a model estimate and a letter or Lean (board
             reads of 2026-12-12; the claims log is cs2_scout_ops/logs/landing_1212/claims.md), "more" = stats the board lists with
             each app's line and the results at that line. Each name is tied to a code list (tests/test_landing_multi2.py);
- examples: web/v3/landing-multi2.json - dated rows copied from the member board, shown only after every game in the file has
  been played (played_by = the last kickoff in the file + the game + a margin), labelled "Saved example ... Not current lines".
  Never a current line, a result of the example, a win or a payout. Until played_by the 2026-12-10 page keeps serving;
- device pictures: web/landing/multi2-*.webp - the member app as it is on 2026-12-12 (grouped ESPORTS / SPORTS tabs, app chips with
  counts, player photos, the L5 / L10 / L20 / H2H / SZN columns), rendered by the app itself from its own answers saved read-only
  that day. Removed from the pictures, nothing added: stake labels, the Public Record tab, the long edge note, the "lines loaded"
  note, team marks, a notice a blocked save raised, and every line naming a word the landing never prints. Each file is
  hash-pinned in tests/test_landing_multi2.py after being read at full size.
Display only: nothing here is read by the grader, forecasts or settlement. No board, feed or database read: the request path
returns the bytes landing_v3.page() keeps."""
import json
import os
import re
from pathlib import Path

import landing_multi as lm
import plans

ROOT = Path(__file__).resolve().parent
TEMPLATE = ROOT / "web" / "v3" / "landing-multi2.html"
ASSETS = {"MULTI_CSS": lm.ASSETS["MULTI_CSS"], "MULTI2_CSS": ROOT / "web" / "v3" / "landing-multi2.css",
          "MULTI2_JS": ROOT / "web" / "v3" / "landing-multi2.js"}
DATA = ROOT / "web" / "v3" / "landing-multi2.json"
FLAG = "SCOUT_LANDING_MULTI2"
_CACHE = {}

NEW = ("cbb", "cfb", "nhl", "mlb", "wnba", "valorant", "cod")            # the new sport boards this page has copy for (workspace_newsports.NEW_SPORTS)
LONG = {**lm.LONG, "cbb": "College basketball", "cfb": "College football", "nhl": "NHL", "mlb": "MLB", "wnba": "WNBA", "valorant": "Valorant",
        "cod": "Call of Duty"}
LABEL = {**lm.LABEL, "cbb": "CBB", "cfb": "CFB", "nhl": "NHL", "mlb": "MLB", "wnba": "WNBA", "valorant": "Valorant", "cod": "CoD"}
ORDER = lm.ORDER + NEW                                    # the page leads with NBA and NFL; the new boards follow
ESPORTS = ("cs2", "lol", "dota", "valorant", "cod")       # the member tab strip's two groups: ESPORTS, then SPORTS
SHORT = {**lm.SHORT, "draftkings": "DK", "sleeper": "SL", "dabble": "DB", "splash": "SP", "epick": "EP", "hotstreak": "HS"}
ESTIMATE = "lines and results at the line, with a model estimate where the model has one"
# the owner's Dota letters switch, by name: gradecore.dota_policy.OWNER_ENV (pinned by tests/test_landing_multi2.py). Named here,
# not imported: only the forecast capture boundaries import gradecore (gradecore/tests/test_core.py)
DOTA_OWNER_ENV = "SCOUT_DOTA_GRADES_OWNER_ON"

# What each sport's board lists (see the module doc). Sources, each checked by tests/test_landing_multi2.py:
#   nba / nfl  landing_multi.PROPS (sports.capabilities.SUPPORTED / sports.markets.MARKETS), re-read on the board of 2026-12-12
#   cs2 / lol  landing_multi.PROPS
#   soccer     sports.expansion_offers.PP_MARKETS["soccer"] names. graded = stats with a letter or Lean on the member board
#              (2026-12-12: PrizePicks and Underdog rows; Tackles from the 2026-12-10 read, no tackles line was posted on the
#              12th). more = stats listed with the line only on the 12th
#   tennis     PP_MARKETS["tennis"] names. graded = stats with a letter or Lean on the board of 2026-12-12 (Underdog rows:
#              games played, sets played, sets won, tiebreakers played, first-set games played / won); more = the 2026-12-10 list's
#              other names
#   dota       kills (workspace_dota.py); graded only while dota_letters()
#   cbb / cfb  sports.markets.MARKETS labels + sports.new_sports.offers.PP_MARKETS["cfb"] names seen on the board of 2026-12-12
#   nhl / valorant / cod   sports.new_sports.offers.PP_MARKETS names seen on those boards on 2026-12-12 (map kills for the two esports)
#   mlb / wnba   the names those two boards list in season (offers.PP_MARKETS["mlb"], markets.MARKETS basketball labels); both sports
#              were between seasons on 2026-12-23, so no line of theirs was read on a board that day
PROPS = {
    **{k: lm.PROPS[k] for k in ("nba", "nfl", "cs2", "lol")},
    "soccer": {"graded": ("Shots", "Shots On Target", "Goals", "Assists", "Passes Attempted", "Goalie Saves", "Tackles", "Crosses",
                          "Clearances", "Attempted Dribbles"),
               "more": ("Goal + Assist", "Shots Assisted", "Outfield Fantasy Score", "Goalie Fantasy Score")},
    "tennis": {"graded": ("Total Games", "Total Sets", "Sets Won", "Total Tie Breaks", "1st Set Total Games", "1st Set Total Games Won"),
               "more": ("Games Won", "Break Points Won", "Aces", "Double Faults", "Fantasy Score")},
    "dota": lm.PROPS["dota"],
    "cbb": {"graded": (), "more": ("Points", "Rebounds", "Assists", "3-pointers made", "Pts+Rebs+Asts", "Pts+Rebs", "Pts+Asts",
                                   "Rebs+Asts", "Steals", "Blocks", "Turnovers")},
    "cfb": {"graded": (), "more": ("Pass yards", "Pass attempts", "Pass completions", "Pass TDs", "Interceptions thrown", "Rush yards",
                                   "Rush attempts", "Receiving yards", "Receptions", "Rush+Rec yards", "Pass+Rush yards",
                                   "Longest Rush", "Longest Reception", "Longest Completion", "Kicking Points", "FG Made", "PAT Made")},
    "nhl": {"graded": (), "more": ("Points", "Assists", "Shots On Goal", "Blocked Shots", "Plus/Minus")},
    "mlb": {"graded": (), "more": ("Hits", "Total Bases", "Home Runs", "Runs", "RBIs", "Hits+Runs+RBIs", "Stolen Bases", "Pitcher Strikeouts",
                                   "Pitching Outs", "Earned Runs Allowed", "Hits Allowed", "Walks Allowed")},
    "wnba": {"graded": (), "more": ("Points", "Rebounds", "Assists", "3-pointers made", "Pts+Rebs+Asts", "Pts+Rebs", "Pts+Asts",
                                    "Rebs+Asts", "Steals", "Blocks", "Turnovers")},
    "valorant": {"graded": (), "more": ("Kills",)},
    "cod": {"graded": (), "more": ("Kills",)},
}
# named after the others where every line is graded (sports_tabs(every=True), the newest page): the scorer props, in the boards' own words.
# On the boards of 2026-12-23, 16:45Z: NFL 1,118 of 7,745 lines, CFB 508 of 2,344, NHL 259 of 549
SCORERS = {"nfl": ("Anytime TD", "First TD Scorer", "Rush + Rec TDs"), "cfb": ("Anytime TD", "First TD Scorer"),
           "nhl": ("Anytime Goalscorer", "First Goalscorer")}
DOTA_GRADED = {"graded": ("Kills",), "more": ("Fantasy Points",)}
# one line per sport + what its player card adds (facts about the member card, read off one open card per sport on 2026-12-12;
# LoL and Dota 2 had no line posted that day: their lines are the first pass's)
SPORT_COPY = {
    **lm.SPORT_COPY,
    "nba": ("The nightly slate, every app and sportsbook on one row.",
            ("Last 5, 10 and 20 at the exact line", "Minutes, game by game", "Every app’s line and sportsbook price for the prop")),
    "nfl": ("Passing, rushing and receiving props for every game of the week.",
            ("Last 5, 10 and 20 at the exact line", "Targets, game by game", "Every app’s line and sportsbook price for the prop")),
    "soccer": ("Shooting, passing and keeper props across the leagues the apps post.",
               ("Last 5, 10 and 20 at the exact line", "The projection beside the line", "Each app’s line side by side")),
    "tennis": ("Match props for the tour events the apps post.",
               ("Results at the exact line", "Each player’s recent matches", "The projection beside the line")),
    "cbb": ("College basketball player props as the apps post them.",
            ("Each app’s line for the prop", "Results at the exact line", "A model estimate where the model has one")),
    "cfb": ("College football player props, bowl season included.",
            ("Each app’s line for the prop", "Results at the exact line", "A model estimate where the model has one")),
    "nhl": ("Points, assists and shots on goal for the night’s games.",
            ("Each app’s line for the prop", "Results at the exact line", "A model estimate where the model has one")),
    "mlb": ("Hitting and pitching props through the baseball season.",
            ("Each app’s line for the prop", "Results at the exact line", "A model estimate where the model has one")),
    "wnba": ("WNBA player props through the summer season.",
             ("Each app’s line for the prop", "Results at the exact line", "A model estimate where the model has one")),
    "valorant": ("Valorant map kills as the apps post them.",
                 ("Each app’s line for the prop", "Results at the exact line", "A model estimate where the model has one")),
    "cod": ("Call of Duty kills lines as the apps post them.",
            ("Each app’s line for the prop", "Results at the exact line", "A model estimate where the model has one")),
}
DOTA_COPY = ("Dota 2 series props as the apps post them.",
             ("Maps 1–2 kills with a letter grade or Lean", "Series history for kills", "Each app’s line side by side"))
GLYPH = {
    "cbb": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3v18M5.6 5.6c3.2 3.2 3.2 9.6 0 12.8M18.4 5.6c-3.2 3.2-3.2 9.6 0 12.8"/>',
    "cfb": '<path d="M4 20C2.3 12.2 12.2 2.3 20 4c1.7 7.8-8.2 17.7-16 16z"/><path d="M9 15l6-6M10.2 10.8l3 3M12 9l3 3M8.4 12.6l3 3"/>',
    "nhl": '<path d="M4 4l6.5 11.5h7M20 4l-3.5 6"/><ellipse cx="12" cy="19" rx="5" ry="1.8"/>',
    "mlb": '<circle cx="12" cy="12" r="9"/><path d="M6 5.3c2.6 3.7 2.6 9.7 0 13.4M18 5.3c-2.6 3.7-2.6 9.7 0 13.4"/>',
    "wnba": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3v18M5.6 5.6c3.2 3.2 3.2 9.6 0 12.8M18.4 5.6c-3.2 3.2-3.2 9.6 0 12.8"/>',
    "valorant": '<path d="M3 5l8 14h3L3 5zM21 5l-6 9h-4"/>',
    "cod": '<circle cx="12" cy="12" r="8"/><path d="M12 1.5v5M12 17.5v5M1.5 12h5M17.5 12h5"/>',
    "dota": '<path d="M5 4h4l10 12v4h-4L5 8zM15 4h4v4"/>',
}


def flag_on():
    return lm._flag(FLAG)


def data():
    """The saved examples of this pass, parsed once per file change; None when missing or unreadable."""
    mt = lm._mt(DATA)
    hit = _CACHE.get("data")
    if hit and hit[0] == mt:
        return hit[1]
    try:
        doc = json.loads(DATA.read_text(encoding="utf-8")) if mt is not None else None
    except Exception:
        doc = None
    _CACHE["data"] = (mt, doc)
    return doc


MOVES = "Lines move; the live board is inside."


def ready(now=None):
    """This page serves as soon as its flag is on and its saved examples can be read. Owner decision 2026-12-12 ("Make it LIKE
    now!"): no played_by wait for this pass - the saved rows and pictures may show games not yet played, so no caption says
    they are not current: each says when it was saved and that lines move (MOVES), which is true before and after the games.
    The file's played_by stays as a record of when the last game in it ends. SCOUT_LANDING_MULTI2=0, an unreadable examples
    file or a failed build = the 2026-12-10 page (landing_v3.multi2_enabled also needs that page's own gate)."""
    if not flag_on():
        return False
    doc = data()
    return bool(doc and (doc.get("sets") or {}) and (doc.get("screens") or {}).get("date"))


def mtimes():
    return ("multi2", lm._mt(TEMPLATE)) + tuple(lm._mt(f) for f in ASSETS.values()) + (lm._mt(DATA),)


def new_sports():
    """The new sport boards whose member tab switch is on (the same switch /me and the board read; env only, no I/O)."""
    try:
        import workspace_newsports as ns
        return [s for s in ns.enabled() if s in NEW]
    except Exception:
        return []


def dota_letters():
    """True while the owner's Dota letters switch is set AND the board's forecasts really carry letters. The switch names one exact
    model version, so a new model ends the letters while the switch stays set (live 2026-12-13 to 12-17: 38 Dota lines, no letter,
    and this page still said "graded"). Memory only, no I/O. The promotion path (SCOUT_DOTA_GRADES_PROMOTED) also needs
    a passing release look the landing cannot see without a read, so it alone never makes the page say "graded": the page may
    under-claim, never over-claim. Otherwise Dota 2 is lines and history only."""
    try:
        import dota_estimates
        return bool((os.environ.get(DOTA_OWNER_ENV) or "").strip() and dota_estimates.letters_published())
    except Exception:
        return False


def every_line():
    """True while the board members read gives every line a grade (grade_every, SCOUT_GRADE_EVERY, on in the running server). The page's
    sentences about which props are graded follow it: off = the careful version of before. Env only, no I/O."""
    try:
        import grade_every
        return bool(grade_every.enabled())
    except Exception:
        return False


def sports(sp):
    """The sports the page names: the first pass's list, then each new sport board that is on."""
    have = lm.sports(sp) + new_sports()
    return [s for s in ORDER if s in have and s in PROPS]


def props(s):
    return DOTA_GRADED if s == "dota" and dota_letters() else PROPS[s]


def copy(s):
    return DOTA_COPY if s == "dota" and dota_letters() else SPORT_COPY[s]


def prop_count(sp):
    return sum(len(props(s)["graded"]) + len(props(s)["more"]) for s in sp)


def switches():
    """What this page's text follows besides the first pass's inputs: part of landing_v3.page()'s cache key."""
    return (tuple(new_sports()), dota_letters(), every_line())


# ------------------------------------------------------------------------------------------------------------------ pieces

_num, _side, _grade, _gcls, _list = lm._num, lm._side, lm._grade, lm._gcls, lm._list


def _name(s):
    return LONG[s] if s in ("cs2", "lol", "nba", "nfl", "dota", "nhl", "mlb", "wnba", "valorant", "cod") else LONG[s].lower()


def _tone(k, n):
    """The board's own three tones for a results cell: 60%+ / 40-59% / under 40% on the Grader's side."""
    r = k / n if n else 0
    return "hi" if r >= 0.6 else "mid" if r >= 0.4 else "lo"


def _cell(r, win, lab):
    h = (r.get("hist") or {}).get(win) or {}
    if not h.get("n"):
        return f'<span class="b2-c" data-l="{lab}"><i class="none">—</i></span>'
    k = h.get("over") if r.get("side") == "over" else h.get("under")
    return f'<span class="b2-c" data-l="{lab}"><i class="{_tone(k, h["n"])}"><b>{k}</b>/{h["n"]}</i></span>'


def _initials(name):
    parts = [p for p in re.split(r"[\s.\-]+", str(name)) if p]
    return (parts[0][:1] + (parts[-1][:1] if len(parts) > 1 else "")).upper()


def _app(r):
    """The label of the app the row's own line is from (the label shown() gave it; the two base apps are always on)."""
    return next((x["label"] for x in r.get("lines") or [] if x["app"] == r["app"]), dict(lm.BASE_APPS).get(r["app"], str(r["app"])))


def shown(doc, ap, bk):
    """landing_multi.shown (each row's lines cut to the apps and sportsbooks that are on, under the provider's own label), and the
    same cut for each set's app chips. A switched-off or skipped name is never printed."""
    label = dict(ap + bk)
    out = lm.shown(doc, ap, bk)
    for st in out["sets"].values():
        st["chips"] = [dict(c, label=label[c["app"]]) for c in st.get("chips") or [] if c["app"] in label]
    return out


def _compare(esc, r):
    out = []
    for x in r.get("lines") or []:
        mv = f'<s>{esc(_num(x["from"]))}</s>' if x.get("from") is not None and x["from"] != x["line"] else ""
        df = ' class="df"' if x["line"] != r["line"] else ""
        out.append(f'<span title="{esc(x["label"])}"{df}><i>{esc(SHORT.get(x["app"], x["label"][:2].upper()))}</i>{mv}{esc(_num(x["line"]))}</span>')
    return "".join(out)


def board(esc, doc, sp):
    """(tab strip, panels) of the board window, laid out as the member board is: the ESPORTS / SPORTS strip, the app chips with
    the saved counts, and one row per saved prop (player, market, line, projection, Grader side and estimate, the five results
    columns, the gap to break-even, every app's line). NBA is the open tab."""
    sets = (doc or {}).get("sets") or {}
    keys = [s for s in ORDER if s in sets and s in sp and sets[s].get("rows")]
    if not keys:
        return "", ""
    first = "nba" if "nba" in keys else keys[0]
    strip, panels = [], []
    for grp, lab in ((True, "Esports"), (False, "Sports")):
        mine = [s for s in keys if (s in ESPORTS) == grp]
        if not mine:
            continue
        strip.append(f'<span class="b2-g" aria-hidden="true">{lab}</span>')
        for s in mine:
            on = s == first
            strip.append(f'<button type="button" role="tab" id="mb-t-{s}" aria-controls="mb-p-{s}" aria-selected="{"true" if on else "false"}"'
                         f'{"" if on else " tabindex=-1"} data-sp="{s}">{esc(LABEL[s])}<span>{len(sets[s]["rows"])}</span></button>')
    for s in [k for k in keys if k in ESPORTS] + [k for k in keys if k not in ESPORTS]:
        st = sets[s]
        chips = "".join(f'<li title="{esc(c["label"])}"><b>{esc(SHORT.get(c["app"], c["label"][:2].upper()))}</b>{int(c["n"]):,}</li>' for c in st.get("chips") or [])
        rows = []
        for r in st["rows"]:
            g = _grade(r.get("g"), r.get("side"))
            edge = r.get("edge")
            rows.append(
                f'<li class="b2-r"><span class="b2-who"><i class="b2-av" aria-hidden="true">{esc(_initials(r["name"]))}</i><span><b>{esc(r["name"])}</b>'
                f'<small>{f"<em>{esc(r["role"])}</em>" if r.get("role") else ""}{esc(r["match"])}</small></span></span>'
                f'<span class="b2-mk"><b>{esc(r["stat"])}</b><small>{esc(r["per"])}</small></span>'
                f'<span class="b2-ln"><b>{esc(_num(r["line"]))}</b><small>{esc(_app(r))}</small></span>'
                f'<span class="b2-pj" data-l="Proj.">{esc(_num(r.get("proj")))}</span>'
                f'<span class="b2-gr"><span class="b2-sd {r["side"]}"><i aria-hidden="true">{"▲" if r["side"] == "over" else "▼"}</i>{_side(r["side"])}</span><b>{esc(r["p"])}%</b>'
                f'<i class="mg {_gcls(r.get("g"))}">{esc(g)}</i></span>'
                f'<span class="b2-hs" aria-label="Results on the Grader’s side at this line">{_cell(r, "l5", "L5")}{_cell(r, "l10", "L10")}{_cell(r, "l20", "L20")}{_cell(r, "h2h", "H2H")}{_cell(r, "szn", "SZN")}</span>'
                f'<span class="b2-ed{"" if edge else " none"}" data-l="Edge">{f"<b>{esc(edge)}</b><small>pts</small>" if edge else "—"}</span>'
                f'<span class="b2-cp" aria-label="Line by app">{_compare(esc, r)}</span></li>')
        on = s == first
        panels.append(
            f'<div class="mb-panel b2-p" role="tabpanel" id="mb-p-{s}" aria-labelledby="mb-t-{s}" data-sp="{s}" tabindex="0"{"" if on else " hidden"}>'
            f'<div class="b2-top"><h3>{esc(LABEL[s])} player props</h3><p>{esc(st.get("match", ""))} · saved {esc(st.get("date", ""))}</p></div>'
            + (f'<ul class="b2-chips" aria-label="Apps on this saved board, with the number of lines each listed"><li class="on">All</li>{chips}</ul>' if chips else "")
            + '<p class="b2-lg">L5 · L10 · L20 · H2H · SZN: past games on the Grader’s side at this line <i class="hi"></i>60%+ <i class="mid"></i>40–59% <i class="lo"></i>under 40%</p>'
            '<div class="b2-h" aria-hidden="true"><span>Player</span><span>Market</span><span>Line</span><span>Proj.</span><span>Grader</span>'
            '<span class="b2-hs"><span>L5</span><span>L10</span><span>L20</span><span>H2H</span><span>SZN</span></span><span>Edge<small>vs break-even</small></span><span>Compare</span></div>'
            f'<ul>{"".join(rows)}</ul>'
            f'<p class="mb-cap">Saved example rows from the member board, {esc(st.get("date", ""))}. Not current lines. A model estimate is a chance, not a promise.</p></div>')
    return "".join(strip), "".join(panels)


def card(esc, doc, pick=None):
    """The player-card section's picture, laid out as the member card is: the selected line and side, the model estimate and
    letter, the projection against the line, and the Results tab - one bar per past game against the line, counted over the last
    5, 10 and 20. {} = no saved row with its games."""
    r, sets = None, (doc or {}).get("sets") or {}
    ok = lambda x: bool(x.get("g")) and x.get("g") != "Lean" and len(x.get("games") or []) >= 10   # noqa: E731
    if pick:                                                   # the card the tablet and the phone tour show (screens.card)
        r = next((x for x in (sets.get(pick.get("sport")) or {}).get("rows") or [] if x.get("name") == pick.get("name") and ok(x)), None)
    for s in ("nba", "nfl"):
        r = r or next((x for x in (sets.get(s) or {}).get("rows") or [] if ok(x)), None)
    if not r:
        return {}
    g = _grade(r.get("g"), r.get("side"))
    games = r["games"][-20:]                                   # oldest to newest, [label, value]
    line, over = float(r["line"]), r["side"] == "over"
    top = max([v for _d, v in games] + [line]) or 1
    bars = "".join(
        f'<li class="{"pu" if v == line else "on" if (v > line) == over else "off"}" style="--h:{max(0.02, v / top):.3f};--i:{i}">'
        f'<b>{esc(_num(v))}</b><i></i><small>{esc(d)}</small></li>' for i, (d, v) in enumerate(games))
    wins, say, lead = [], "", "l10"
    for w, n in (("l5", 5), ("l10", 10), ("l20", 20)):
        got = lm._on_side(r, w)
        if not got:
            continue
        on = w == lead
        if on:
            say = f"{got[0]} of {got[1]}"
        wins.append(f'<button type="button" class="c2-w{" on" if on else ""}" aria-pressed="{"true" if on else "false"}" data-k="{got[0]}" data-n="{got[1]}" data-w="{n}">L{n}</button>')
    st = sets.get(r["sport"]) or {}
    span = float(r.get("proj") or 0) - line
    lo, hi = min(line, float(r.get("proj") or line)), max(line, float(r.get("proj") or line))
    pad = (hi - lo) * 0.6 or 1
    pos = lambda v: f"{(v - (lo - pad)) / ((hi + pad) - (lo - pad)) * 100:.1f}"   # noqa: E731
    tabs = "".join(f'<span{" class=on" if i == 0 else ""}>{esc(t)}</span>' for i, t in enumerate(r.get("tabs") or ("Results", "Evidence", "Lines", "Stats")))
    return {"CARD_WHO": esc(r["name"]), "CARD_INI": esc(_initials(r["name"])),
            "CARD_SUB": esc(", ".join(x for x in (r.get("role"), r.get("team")) if x)), "CARD_MATCH": esc(r["match"]), "CARD_SPORT": esc(LABEL[r["sport"]]),
            "CARD_SP": r["sport"], "CARD_STAT": esc(r["stat"]), "CARD_PER": esc(r["per"]), "CARD_APP": esc(_app(r)),
            "CARD_SIDE": _side(r["side"]), "CARD_OTHER": "Under" if over else "Over", "CARD_SIDE_CLS": r["side"],
            "CARD_LINE": esc(_num(line)), "CARD_P": esc(r["p"]), "CARD_G": esc(g), "CARD_GCLS": _gcls(r.get("g")),
            "CARD_PROJ": esc(_num(r.get("proj"))), "CARD_GAP": esc(_num(round(abs(span), 1))), "CARD_DIR": "above" if span > 0 else "below",
            "CARD_PX": pos(float(r.get("proj") or line)), "CARD_LX": pos(line),
            "CARD_TABS": tabs, "CARD_BARS": bars, "CARD_WINS": "".join(wins), "CARD_SAY": esc(say), "CARD_NG": str(len(games)),
            "CARD_LY": f"{line / top:.3f}",
            "CARD_CAP": esc(f'Saved example from the member board, {st.get("date", "")}. Not a current line. A model estimate is a chance, not a promise.')}


def lines_panel(esc, doc):
    """The lines section's picture (the first pass's rule): the first saved NFL / NBA / CS2 row whose two pick'em apps list
    different lines, else the first whose apps and sportsbooks do."""
    return lm.lines_panel(esc, doc)


def sports_tabs(esc, sp, glyph, every=False):
    """(tab buttons, panels) of the sports switcher: every sport that is on, its graded stats and the other stats on its board.
    every: each line is graded (every_line()), so the stats are one list under one sentence."""
    tabs, panels = [], []
    for i, s in enumerate(sp):
        blurb, adds = copy(s)
        pr = props(s)
        lists = ""
        if every:
            adds = ["A side, a chance and a grade on every line" if "where the model has one" in a else a for a in adds]
            lists = ('<p class="sp-lab">On the board, every line with a side, a chance and a grade</p><ul class="sp-mk" aria-label="Props on the board">'
                     + "".join(f"<li>{esc(m)}</li>" for m in pr["graded"] + pr["more"] + SCORERS.get(s, ())) + "</ul>")
        elif pr["graded"]:
            lists += ('<p class="sp-lab">Graded: side, model estimate, letter grade or Lean</p><ul class="sp-mk" aria-label="Graded props">'
                      + "".join(f"<li>{esc(m)}</li>" for m in pr["graded"]) + "</ul>")
        if pr["more"] and not every:
            lab = ("On the board: " + ESTIMATE) if s in NEW else f'{"Also on" if pr["graded"] else "On"} the board: each app’s line and results at that line'
            lists += (f'<p class="sp-lab">{lab}</p><ul class="sp-mk more" aria-label="Lines and results">' + "".join(f"<li>{esc(m)}</li>" for m in pr["more"]) + "</ul>")
        tabs.append(f'<button type="button" role="tab" id="sp-t-{s}" aria-controls="sp-p-{s}" aria-selected="{"true" if not i else "false"}"'
                    f'{"" if not i else " tabindex=-1"} data-sp="{s}"><i aria-hidden="true"></i>'
                    + (f'<span class="lg">{esc(LONG[s])}</span><span class="sh">{esc(LABEL[s])}</span>' if LONG[s] != LABEL[s] else esc(LONG[s])) + '</button>')
        panels.append(f'<div class="sp-panel" role="tabpanel" id="sp-p-{s}" aria-labelledby="sp-t-{s}" data-sp="{s}" tabindex="0"{"" if not i else " hidden"}>'
                      f'<div class="sp-main"><svg class="sp-gl" viewBox="0 0 24 24" aria-hidden="true">{glyph.get(s, glyph.get("cs2", ""))}</svg><h3>{esc(LONG[s])}</h3><p>{esc(blurb)}</p>'
                      f'{lists}</div>'
                      f'<div class="sp-side"><p>On the {esc(LONG[s])} card</p><ul>{"".join(f"<li>{esc(a)}</li>" for a in adds)}</ul></div></div>')
    return "".join(tabs), "".join(panels)


def _template():
    mt = mtimes()
    hit = _CACHE.get("tpl")
    if hit and hit[0] == mt:
        return hit[1]
    import landing_v3 as lv
    text = TEMPLATE.read_text(encoding="utf-8")
    for k, f in {**lv.STORY_ASSETS, "HERO_CSS": lv.HERO_ASSETS["HERO_CSS"], **lv.PRO_ASSETS, **ASSETS}.items():
        body = f.read_text(encoding="utf-8")
        if f.suffix == ".css":
            body = re.sub(r"(?s)/\*.*?\*/", "", body)
        text = text.replace("{{" + k + "}}", body)
    _CACHE["tpl"] = (mt, text)
    return text


def build(srv, join_url, fetch=True):
    """The page bytes. Reads the reviews answer only (as the first pass does): no board, no feed. One prebuilt bytes object."""
    import landing_v3 as lv
    esc = lv.esc
    doc = data()
    inp = lv._inputs(srv, fetch, board=False)
    sp = sports(lv.sports_on())
    ap, bk = lm.named_apps(), lm.books()
    head, cards, nrv, avg = lv.wall(inp["reviews"], stars=True)
    base = lv.public_base()
    grid = plans.grid_html({"monthly": join_url, "weekly": lv.weekly_url(srv)})
    sp_tabs, sp_panels = sports_tabs(esc, sp, {**lv.PRO_GLYPH, **GLYPH})
    graded = [s for s in sp if props(s)["graded"]]
    est = [s for s in sp if s in NEW]
    rest = [s for s in sp if not props(s)["graded"] and s not in NEW]
    app_names, book_names = [b for _a, b in ap], [b for _a, b in bk]
    brands = app_names + book_names
    cs2_apps = [b for a_, b in ap if a_ in dict(lm.BASE_APPS) or "cs2" in lm._provider_sports(a_)]
    scr = (doc or {}).get("screens") or {}
    doc = shown(doc, ap, bk)
    mb_tabs, mb_panels = board(esc, doc, sp)
    cd, gp, hw = card(esc, doc, scr.get("card")), lines_panel(esc, doc), lm.slip(esc, doc)
    cover = f"Grades cover {_list([_name(s) for s in graded])}." if graded else ""
    if rest:
        cover += f" {_list([LONG[s] for s in rest])} {'show' if len(rest) > 1 else 'shows'} each app’s line with player history."
    if est:
        cover += f" {_list([LABEL[s] for s in est])} {'show' if len(est) > 1 else 'shows'} {ESTIMATE}, never a letter grade."
    lead = [_name(s) for s in sp[:3]]
    more = len(sp) - len(lead)
    sport_lead = (", ".join(lead) + f" and {more} more {'sports' if more > 1 else 'sport'}") if more > 0 else _list(lead)
    fill = {
        "JOIN_URL": esc(join_url), "WEEKLY_URL": esc(lv.weekly_url(srv)), "PRICE_M": esc(lv.PRICE_M), "PRICE_W": esc(lv.PRICE_W),
        "PLAN_GRID": grid, "PLAN_WORDS": esc(plans.words()), "BASE": esc(base),
        "SPORT_N": str(len(sp)), "APP_N": str(len(ap)), "BOOK_N": str(len(bk)), "PROP_N": str(prop_count(sp)),
        "SPORT_LONG": esc(_list([_name(s) for s in sp])), "SPORT_LEAD": esc(sport_lead),
        "GRADED_LONG": esc(_list([_name(s) for s in graded])),
        "NEW_LIST": esc(_list([LABEL[s] for s in est])), "NEW_LONG": esc(_list([_name(s) for s in est])), "ESTIMATE": esc(ESTIMATE),
        "SPORT_DOTS": "".join(f'<li data-sp="{s}"><i aria-hidden="true"></i>{esc(LABEL[s])}</li>' for s in sp),
        "APP_LIST": esc(_list(app_names)), "BOOK_LIST": esc(_list(book_names)),
        "APP_CHIPS": "".join(f"<li>{esc(b)}</li>" for b in app_names), "BOOK_CHIPS": "".join(f"<li>{esc(b)}</li>" for b in book_names),
        "BRANDS": esc(_list(brands) if len(brands) < 3 else ", ".join(brands[:-1]) + " or " + brands[-1]),
        "COVER": esc(cover), "CS2_APPS": esc(_list(cs2_apps)),
        "MB_TABS": mb_tabs, "MB_PANELS": mb_panels, "SP_TABS": sp_tabs, "SP_PANELS": sp_panels,
        "SCREEN_DATE": esc(scr.get("date", "")),
        **cd, **gp, **hw,
        "RV_HEAD": head, "RV_CARDS": cards, "RV_N": str(nrv), "RV_AVG": f"{avg:.1f}" if avg is not None else "",
        "RV_LINE": (f'<span aria-hidden="true"><span class="star">★</span>&nbsp;{avg:.1f} ·&nbsp;</span><span class="sr-only">Rated {avg:.1f} out of 5 from </span>'
                    f'{nrv} reviews, all published' if avg is not None else f"{nrv} reviews, all published"),
    }
    out = _template()
    for name, on in (("BASE", bool(base)), ("RATING", avg is not None and nrv > 0), ("REVIEWS", bool(nrv)), ("RVCARDS", bool(cards)),
                     ("PLANS", bool(grid)), ("BOOKS", bool(bk)), ("BOARD", bool(mb_tabs)), ("CARD", bool(cd)), ("GAP", bool(gp)),
                     ("SLIP", bool(hw)), ("SPORTS", bool(sp_tabs)), ("SCREENS", bool(scr.get("date"))), ("NEW", bool(est)),
                     ("DOTAG", "dota" in graded)):
        out = re.sub(rf"<!--if:{name}-->(.*?)<!--/if:{name}-->", (lambda m: m.group(1)) if on else "", out, flags=re.S)
    out = re.sub(r"\{\{([A-Z_0-9]+)\}\}", lambda m: fill.get(m.group(1), ""), out)
    # captions true while a saved game is still to be played (ready()): never "not current", always the save date + MOVES
    out = re.sub(r"Not (?:a )?current (?:lines?|picks)\.", MOVES, out)
    return lv._seo(out.encode("utf-8"))
