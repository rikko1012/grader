"""lu-1 "Line vs usual" card verification matrix, all six sports, in a real browser (real server.Handler, fixture data, no
network). Owner requirements 2026-11-29: alternates kept apart from line movement, nothing shown without a verified usual line,
reasons are context at weight 0, no hedge / gendered / "tonight" wording, no profitability wording.

Each sport's block goes in through that sport's own producer path as far as the harness allows; the card layers
(card_grade_inputs.attach_line_vs_usual, web/upgrade-cards.js lvuOf) then run unchanged:
  CS2     cs2_line_usual.refresh() (the background pass) with its two bulk reads, the tile and the context patched to fixtures;
          the card reads the pass index through workspace_api -> cs2_line_usual.card_block;
  LoL     the worker's lol.center.line_usual_store.attach_board() puts this cycle's blocks on board.json -> workspace_lol;
  NBA/NFL the Sports player file's line_vs_usual list (sports/line_vs_usual.py shape) -> workspace_sports.line_vs_usual;
  soccer/tennis the sports worker's research_line_usual map (sports/expansion_line_usual.py shape) -> workspace_expansion.
Blocks are built with the shared core (line_usual.usual / block) and each producer's own headline. For the hedge case the
non-CS2 blocks are built WITHOUT the producer's hedge filter, so the card layers alone must drop the hedged reason (CS2 runs its
real pass, which filters it first). For the thin-history case the CS2 pass sees a real 2-game tile; the other sports get a
forged n=2 block (a producer bug past line_usual.usual's MIN_EVENTS), which the card layer must refuse.

Cases: a moved + reason, b moved without a reason (gap only), c fewer than 3 events, d stale (the producer saw an older line),
e alternate line, f unsupported period / scope, g CS2 "Avg closing line" tile clash, h hedge text in a reason.
Every case at 1280 and 375, both designs. LVU_MATRIX_SHOTS=<folder> keeps a screenshot of every shown block.
lc-3 (owner 2026-11-29, items 5 + 6): every shown block and its Why line say "Context only\u2014not used in your grade"; the block
says in one plain sentence what the comparison is; "Weight 0" and the chronological-test note are only inside its closed details;
the headline is dated "as of" the latest prior game in the usual line (a date, never a build time)."""
import copy
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import card_grade_inputs
import cs2_line_usual
import line_usual as lu
import server
import whop_auth
import workspace_api
from tests import workspace_other_fixture as wof
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_upgrade_browser import OWNER, browser, env, context, open_page, no_h_scroll  # noqa: F401
from tests.workspace_fixture import row

DESK, PHONE = {"width": 1280, "height": 900}, {"width": 375, "height": 812}
SHOTS = Path(os.environ.get("LVU_MATRIX_SHOTS") or "")
SPORTS = ("cs2", "lol", "nba", "nfl", "soccer", "tennis")
CASES = ("a_reason", "b_gap_only", "c_thin_history", "d_line_changed", "e_alternate", "f_scope", "g_tile_clash", "h_hedge")
SHOWN = {"a_reason", "b_gap_only", "h_hedge"}
MATRIX = [(s, c) for s in SPORTS for c in CASES if c != "g_tile_clash" or s == "cs2"]

GENDERED = re.compile(r"\b(he|she|his|her|hers|him)\b", re.I)
MONEY = re.compile(r"\b(profit|profitable|profitability|beats? the close|closing line value|clv|roi)\b", re.I)
EDGE = re.compile(r"\bedge\b", re.I)
HEADLINE = re.compile(r"Line [\d.]+ is [\d.]+(?: \w+)? (above|below) usual [\d.]+")
LABEL = "Context only\u2014not used in your grade"
WHAT = re.compile(r"^This line compared with the average closing line of the player\u2019s last \d+ games\.$")
AS_OF = re.compile(r"\bas of (\d{4}-\d\d-\d\d)\b")


def today():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


HEDGED = {"code": "role_up", "text": "Expected to start and may play more minutes", "source": "Team notes", "used": False}


def reason(sport):
    """One definite, dated, pre-game fact in each producer's own wording (weight 0: used False)."""
    d = today()
    return {
        "lol": {"code": "format_longer", "points": "up", "source": "series format", "as_of": d, "used": False,
                "text": "Best of 5 for this match (all 3 maps played); the last 6 usual-line matches were best of 3"},
        "nba": {"code": "teammate_out", "source": "ESPN injury report", "as_of": d + "T12:00:00Z", "used": False,
                "text": f"Mitch Out: Ruled out (ESPN injury report), listed {d}; played in 6 of the 6 games behind the usual line"},
        "nfl": {"code": "pace_up", "source": "ESPN pickcenter", "as_of": d + "T12:00:00Z", "used": False,
                "text": f"Game total 51.5 on {d} (ESPN BET) vs 44.5 median in the 6 games behind the usual line"},
        "soccer": {"code": "opponent_weaker", "source": "theScore ranking", "as_of": d, "used": False,
                   "text": f"Opponent ranked 18 ({d}) vs a median rank of 9 for the opponents behind the usual"},
        "tennis": {"code": "format_longer", "source": "match format", "as_of": d, "used": False,
                   "text": "Best of 5 sets for this match; the last 6 usual-line matches were best of 3"},
    }[sport]


def shift_of(line):
    return max(1.5, round(line * 0.2, 1))          # always a move by the lx-1 thresholds (>= 1.0 and >= 10%)


def prior(usual, n=6):
    return [{"event": f"prior-{i}", "start": f"2026-11-{10 + i:02d}T18:00:00Z", "line": usual, "line_type": "standard"} for i in range(n)]


def block_for(sport, line, case, headline=None):
    """A producer block (shared core) for the line the producer saw; reasons per case; no producer hedge filter."""
    u = lu.usual(prior(line - shift_of(line)))
    facts = [] if case == "b_gap_only" else [reason(sport)] + ([HEDGED] if case == "h_hedge" else [])
    b = lu.block(line, u, facts)
    if headline:
        b["headline"] = headline(b)
    if case == "c_thin_history":
        assert lu.usual(prior(line - shift_of(line), 2)) is None          # the core states no usual line on 2 events
        b["n"] = 2                                                         # forged: the card layer must refuse it
    return b


# ---------------------------------------------------------------------------------------------------------------- producers

def board_records(env, sport):
    req = urllib.request.Request(env.url + "/api/upgrade/board" + ("" if sport == "cs2" else f"?sport={sport}"),
                                 headers={"Cookie": f"{whop_auth.COOKIE}=good-{OWNER}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())["records"]


def hub_id(rec):
    return f"{rec['sport']}|{rec['offer']['platform']}|{rec['offer']['offer_id']}"


def pick(env, sport, test):
    recs = [r for r in board_records(env, sport) if test(r)]
    assert recs, f"no {sport} record for this case"
    return recs[0]


def setup_cs2(env, monkeypatch, case):
    """The real background pass (refresh) over the fixture's board rows. Patched: the two bulk reads (an empty store), the
    tile (the card's own "Avg closing line" inputs, per row) and the match context (team win chance) - all fixtures."""
    cs2_line_usual.reset()
    start = next(r for r in env.rows if r["id"] == "pp:7001")["start"]
    if case == "f_scope":                                          # vargo kills Map 1: no Map 1 closing lines on file
        env.rows.append(row("pp:7020", "prizepicks", "vargo", "Halcyon", "Norrland", 19.5, "More", 0.6, 900, start, scope="1"))
        env.seed([env.rows[-1]])
    if case == "g_tile_clash":
        from tests.test_line_history_browser import seed
        seed(env, monkeypatch)                                     # the card shows an Avg closing line tile (39.5, 5 games)
    now = datetime.now(timezone.utc)
    usual = round(38.5 - shift_of(38.5), 2)
    n = 2 if case == "c_thin_history" else 6

    def tile_of(x):
        if x.get("player") != "vargo" or str(x.get("scope") or "12") != "12":
            return {"avg": None, "n": None, "events": []}
        return {"avg": usual, "n": n, "events": [f"hltv:{i}" for i in range(n)]}

    monkeypatch.setattr(cs2_line_usual, "_fold", lambda now_, *a, **k: cs2_line_usual._Store([], [], now_))
    monkeypatch.setattr(cs2_line_usual, "tile", lambda inp: inp["tile"])
    p_team = None if case == "b_gap_only" else 0.68
    monkeypatch.setattr(cs2_line_usual, "_ctx", lambda store, x, pr, now_: {
        "prop": x.get("prop"), "team": x.get("team_name"), "p_team": p_team, "p_team_at": (now - timedelta(hours=1)).isoformat(),
        "prior_p_team": [0.5] * 6, "form": [], "form_from": None, "form_to": None})
    if case == "h_hedge":
        real = cs2_line_usual.facts
        monkeypatch.setattr(cs2_line_usual, "facts", lambda ctx, u: real(ctx, u) + [dict(HEDGED)])
    rows = {}
    for x in env.rows:
        x = dict(x, line=37.5) if case == "d_line_changed" and x["player"] == "vargo" and x["line"] == 38.5 else x   # the pass saw 37.5
        rows.setdefault(x["book"], []).append(x)
    st = cs2_line_usual.refresh(rows, write=False, hist_fn=lambda x: {"tile": tile_of(x)})
    assert "error" not in st, st
    if case == "e_alternate":
        assert not any(k[1] in ("pp:7011", "pp:7012") for k in cs2_line_usual._IDX["rows"])   # the pass skips goblin / demon
        return pick(env, "cs2", lambda r: r["player"]["name"] == "vargo" and r["market"]["line_type"] == "goblin")
    if case == "f_scope":
        return pick(env, "cs2", lambda r: r["player"]["name"] == "vargo" and r["market"]["period"] == "map1")
    return pick(env, "cs2", lambda r: r["player"]["name"] == "vargo" and r["offer"]["platform"] == "underdog" and r["market"]["line_type"] == "standard")


LOL_ALT_OWN_KEY = False      # True = a block under the goblin's own key (the worker never builds one: line_usual_store.standard)


def setup_lol(env, monkeypatch, case):
    """This cycle's blocks (LAST) -> the worker's attach_board -> board.json -> workspace_lol."""
    import workspace_lol
    harky = [r for r in env.lol.rows if r["player"] == "Harky"]
    if case == "e_alternate":
        g = copy.deepcopy(next(r for r in harky if r["platform"] == "prizepicks"))
        g.update(market_key="pp:311958|MAPS 1-3 Kills|goblin|196456", odds_type="goblin", line=10.5)
        env.lol.rows.append(g)                                      # a goblin at the SAME line value as the standard
    if case == "f_scope":
        m1 = copy.deepcopy(next(r for r in harky if r["platform"] == "underdog"))
        m1.update(market_key="ud:harky-map1|balanced", scope="Map 1", stat_label="Kills on Map 1", line=10.5)
        env.lol.rows.append(m1)                                     # Map 1 at the same line value; history is Maps 1-3 only
    seen = 9.5 if case == "d_line_changed" else 10.5
    keyed = harky + ([env.lol.rows[-1]] if case == "e_alternate" and LOL_ALT_OWN_KEY else [])
    blocks = {f"{r['platform']}|{r['market_key']}": block_for("lol", seen, case, lu.headline) for r in keyed}
    # = lol.center.line_usual_store.attach_board (root tests may not import lol; that function is tested in lol/tests): this
    # cycle's block goes on each board.json row of the same market AND the same line
    for r in env.lol.rows:
        x = blocks.get(f"{r.get('platform')}|{r.get('market_key')}")
        if x and isinstance(r.get("line"), (int, float)) and float(r["line"]) == x["line"]:
            r["line_vs_usual"] = x
    env.lol.write()
    server._LOL_MEMBER.update(mtime=None, body=None)
    workspace_lol.reset()
    if case == "e_alternate":
        return pick(env, "lol", lambda r: r["player"]["name"] == "Harky" and r["market"]["line_type"] == "goblin")
    if case == "f_scope":
        return pick(env, "lol", lambda r: r["player"]["name"] == "Harky" and r["market"]["period"] == "map1")
    return pick(env, "lol", lambda r: r["player"]["name"] == "Harky" and r["offer"]["platform"] == "underdog")


SPORTS_TARGET = {"nba": ("nba:player:espn:301", "nba:espn:1", "points", 20.5, "C"),
                 "nfl": ("nfl:player:espn:401", "nfl:espn:1", "pass_yds", 264.5, "QB")}


def setup_sports(env, monkeypatch, case, lg):
    """The Sports player file's line_vs_usual entries (sports/line_vs_usual.py shape) -> workspace_sports.line_vs_usual."""
    pid, eid, stat, line, pos = SPORTS_TARGET[lg]
    doc, _ = env.sports.boards[lg]
    if case == "e_alternate":                                       # a goblin at a line of its own, block at that line
        m = next(m for m in doc["markets"] if m["pid"] == pid)
        m["q"].append(wof.quote("prizepicks", f"pp:{lg}g", line - 2, m["q"][0]["f"], v="goblin"))
    part = "q1" if lg == "nba" else "first_half"
    if case == "f_scope":                                           # a first-quarter / first-half line at a value of its own
        m = next(m for m in doc["markets"] if m["pid"] == pid)
        qm = copy.deepcopy(m)
        qm["k"] = m["k"].rsplit("|", 1)[0] + "|" + part
        qm["q"] = [wof.quote("prizepicks", f"pp:{lg}{part}", round(line / 4, 1) + 0.5 if lg == "nba" else round(line / 2, 1) + 0.5, m["q"][0]["f"])]
        doc["markets"].append(qm)
    seen = line - 1 if case == "d_line_changed" else line - 2 if case == "e_alternate" else line
    ents = [{"p": p, "e": eid, "stat": stat, "scope": "full_game", "b": block_for(lg, seen, case)} for p in ("prizepicks", "underdog")]
    if case == "f_scope":                                           # Sports holds full-game history only: its block is at the PERIOD
        qline = qm["q"][0]["l"]                                     # line's value, still scope full_game - it must not reach that card
        ents = [{"p": "prizepicks", "e": eid, "stat": stat, "scope": "full_game", "b": block_for(lg, qline, case)}]
    player = env.sports.players.get(pid) or wof.player(pos)
    env.sports.players[pid] = dict(player, line_vs_usual=ents)
    workspace_api.reset()
    if case == "e_alternate":
        return pick(env, lg, lambda r: r["market"]["stat"] == stat and r["market"]["line_type"] == "goblin")
    if case == "f_scope":                                           # quarter / half lines are never board rows (full_game_key):
        assert not [r for r in board_records(env, lg) if r["market"]["period"] != "full_game"]   # no period card exists, and the
        # full-game card does not take the full-game block a producer computed at the period line's value
    return pick(env, lg, lambda r: r["market"]["stat"] == stat and r["offer"]["platform"] == "underdog" and r["market"]["line_type"] == "standard")


def setup_expansion(env, monkeypatch, case, sport, docs):
    """The sports worker's research_line_usual map (sports/expansion_line_usual.py shape) -> workspace_expansion._line_usual."""
    import workspace_expansion as adapter
    d = docs[sport]
    full, half = d["offers"][0], d["offers"][2]
    if case == "e_alternate":                                       # same research key (the key has no variant), same line value
        gob = dict(full, offer_id="gob", revision="revg", variant="goblin", line=1.5)
        d["offers"].append(gob)
    if case == "f_scope" and sport == "tennis":                     # tennis set 2 (the fixture's own extra scope is set 1)
        half.update(scope="set2")
        d["research"][adapter._key(half)] = dict(d["research"][adapter._key(dict(half, scope="set1"))], scope="set2")
    seen = 3.5 if case == "d_line_changed" else 1.5 if case in ("e_alternate", "f_scope") else full["line"]
    d["research_line_usual"] = {adapter._key(full): block_for(sport, seen, case, lu.headline)}   # lu.headline == sports/expansion_line_usual.headline (same neutral sentence; root tests may not import sports)
    workspace_api.reset()
    adapter._SNAP.clear()
    if case == "e_alternate":                                       # alternates never reach the soccer / tennis board (_eligible):
        assert not [r for r in board_records(env, sport) if r["market"]["line_type"] != "standard"]   # no alternate card exists,
        # and the standard line's card does not take the block a producer keyed at the alternate's line value (same research key)
    if case == "f_scope":
        return pick(env, sport, lambda r: r["market"]["period"] != "full_game")
    return pick(env, sport, lambda r: r["market"]["period"] == "full_game" and r["market"]["line_type"] == "standard")


def setup(env, monkeypatch, docs, sport, case):
    if sport == "cs2":
        return setup_cs2(env, monkeypatch, case)
    if sport == "lol":
        return setup_lol(env, monkeypatch, case)
    if sport in ("nba", "nfl"):
        return setup_sports(env, monkeypatch, case, sport)
    return setup_expansion(env, monkeypatch, case, sport, docs)


# ---------------------------------------------------------------------------------------------------------------- the card

def open_card(c, env, rec, size):
    """The hub's own deep link (workspace_alerts.prop_path, read by upgrade-hub.js openPending): the card of exactly this record."""
    import workspace_alerts
    p = open_page(c, env, workspace_alerts.prop_path(rec), size)
    p.wait_for_selector("#hub-card:not([hidden]) #hub-detail .h-why", timeout=30000)
    p.wait_for_function("!document.querySelector('#hub-detail .h-detail-loading') || document.querySelector('#hub-detail .h-history-summary')", timeout=20000)
    p.wait_for_timeout(300)
    return p


def read_card(p):
    return p.evaluate("""() => { const d = document.querySelector('#hub-detail');
      const items = q => [...d.querySelectorAll(q)].map(li => ({text: (li.querySelector(':scope > span:last-child') || li).innerText.trim(),
        sr: li.querySelector('.u-sr')?.textContent || '', cls: li.className}));
      const lvu = d.querySelector('.h-gi-lvu'), det = lvu?.querySelector('details.h-gi-lvu-more');
      return {why: items('.h-why-lvu > li'), lvu: lvu ? lvu.innerText : '', rows: lvu ? lvu.querySelectorAll('li').length : 0,
              only: d.querySelectorAll('.h-gi-lvu-only').length, all: d.innerText, title: document.querySelector('#hub-card-title')?.innerText || '',
              ctx: lvu?.querySelector('.h-gi-lvu-ctx')?.innerText || '', what: lvu?.querySelector('.h-gi-lvu-what')?.innerText || '',
              det: det ? det.textContent : '', open: det ? det.open : null}; }""")


def context_only(got, sport):
    """lc-3 item 6 + 5 on one shown block: the label (block + Why line), the plain sentence, Weight 0 only in the closed details,
    the as-of date on the headline and the Why line (the same date). CS2: the pass's tile block carries no date of its own and this
    fixture's card has no "Avg closing line" tile (the tile is patched into the pass), so no date is known - and none is shown
    (the tile-derived date is tested in tests/test_card_line_vs_usual.py)."""
    assert got["ctx"] == LABEL and got["lvu"].count(LABEL) == 1 and got["why"][0]["text"].count(LABEL) == 1, got
    assert WHAT.match(got["what"]), got["what"]
    assert "Weight 0" not in got["lvu"] and "chronological" not in got["lvu"] and got["open"] is False, got["lvu"]
    assert got["det"].count("Weight 0") == 1 and "do not move this grade" in got["det"] and "chronological test" in got["det"]
    assert "Not used in the grade" not in got["why"][0]["sr"]
    d = AS_OF.findall(got["lvu"])
    if sport == "cs2":
        assert not d and "as of" not in got["why"][0]["text"], (got["lvu"], got["why"])
        return True
    assert len(d) == 1 and AS_OF.findall(got["why"][0]["text"]) == d, (got["lvu"], got["why"])
    return d[0]


RESULTS = {}


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    import workspace_alerts
    import workspace_expansion
    for k in ("SCOUT_WORKSPACE_V2", "SCOUT_BOARD_H2H", "SCOUT_CLOSING_LINES", "SCOUT_LINE_HISTORY", "SCOUT_LINE_USUAL"):
        monkeypatch.setenv(k, "1")
    monkeypatch.setattr(workspace_alerts, "configured", lambda: True)   # the page's deep-link feature bit only (no push, no network)
    yield
    cs2_line_usual.reset()
    workspace_expansion._SNAP.clear()                              # no fixture block outlives its test
    workspace_api.reset()


@pytest.mark.parametrize("design", ["previous", "next"])
@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1280", "375"])
@pytest.mark.parametrize("sport,case", MATRIX, ids=[f"{s}-{c}" for s, c in MATRIX])
def test_line_vs_usual_card_matrix(browser, env, expansion, monkeypatch, sport, case, size, design):  # noqa: F811
    monkeypatch.delenv("UI_NEXT", raising=False)                  # the expansion fixture forces the redesign; the cookie decides
    rec = setup(env, monkeypatch, expansion, sport, case)
    c = context(browser, env, size)
    if design == "next":
        c.add_cookies([{"name": server.UI_NEXT_COOKIE, "value": "next", "url": env.url}])
    try:
        p = open_card(c, env, rec, size)
        assert (p.locator("html").get_attribute("data-ui") == "next") == (design == "next")
        assert p.locator("#hub-card-line").input_value() == hub_id(rec)                              # this line's card, by its own line menu
        marked = p.evaluate("(document.querySelector('#hub-rows tr.is-open[data-line]') || document.querySelector('#hub-rows tr.is-expanded'))"
                            "?.dataset[document.querySelector('#hub-rows tr.is-open[data-line]') ? 'line' : 'record']")
        if design == "previous" and rec["market"]["line_type"] != "standard":
            # main lines lead the board (Dec 28): a goblin has no row of its own until "alternate lines" is asked for, and no other
            # player's or line's row may be marked as the open one
            assert marked is None and not p.locator(f'#hub-rows tr[data-record="{hub_id(rec)}"]').count(), marked
        else:
            assert marked == hub_id(rec)                                                              # and its row on the board
        got = read_card(p)
        if case == "g_tile_clash":
            assert re.search(r"avg closing line|average closing line", got["all"], re.I), [l for l in got["all"].splitlines() if "clos" in l.lower()]
        if case == "d_line_changed" and sport == "cs2":
            assert [e["line"] for k, e in cs2_line_usual._IDX["rows"].items() if k[1] == rec["offer"]["offer_id"]] == [37.5]
        lvu_text = got["lvu"] + " " + " ".join(x["text"] for x in got["why"])
        if case in SHOWN:
            assert got["rows"] >= 1 and HEADLINE.search(got["lvu"]), got["lvu"]
            assert len(got["why"]) == 1 and HEADLINE.match(got["why"][0]["text"]), got["why"]      # Also good to know: one item
            assert "is-for" not in got["why"][0]["cls"] and "is-against" not in got["why"][0]["cls"]   # neutral, weight 0
            assert context_only(got, sport)                                                              # item 6 + 5
            definite = reason(sport)["text"] if sport != "cs2" else "win chance for this match 68.0%"
            if case == "b_gap_only":
                assert got["rows"] == 1, got["lvu"]                                                 # the gap alone
                assert not re.search(r"no (known )?reason|unexplained|no cause|unknown", lvu_text, re.I)
            else:
                assert got["rows"] == 2 and definite in got["lvu"], got["lvu"]                      # headline + the definite reason
            assert HEDGED["text"] not in got["all"] and "may play" not in got["all"]
            assert got["only"] == (1 if sport in ("soccer", "tennis") else 0)                       # no grade_inputs: own panel
            if SHOTS.parts:
                SHOTS.mkdir(parents=True, exist_ok=True)
                p.locator("#hub-detail .h-gi-lvu").scroll_into_view_if_needed()
                p.screenshot(path=str(SHOTS / f"{sport}-{case}-{design}-{size['width']}.png"))
        else:
            assert not got["lvu"] and not got["why"] and not got["only"], got
            assert "Line vs usual" not in got["all"] and not HEADLINE.search(got["all"]), got["all"][:400]
            assert not re.search(r"usual line (unavailable|not available)|not enough (history|games)|no usual", got["all"], re.I)
        # wording (the block's own text; the whole card for profitability claims)
        assert not card_grade_inputs.HEDGE.search(lvu_text), lvu_text
        assert not GENDERED.search(lvu_text), lvu_text
        assert "tonight" not in lvu_text.lower(), lvu_text
        assert not EDGE.search(lvu_text), lvu_text
        assert not MONEY.search(got["all"]), MONEY.search(got["all"])
        no_h_scroll(p)
        assert not p.errors, p.errors
        RESULTS[(sport, case, design, size["width"])] = "shown" if case in SHOWN else "none"
    finally:
        c.close()


# ---------------------------------------------------------------------------------------------------------------- latent gap

def test_card_layer_drops_tonight_and_gendered_text():
    b = lu.block(26.5, lu.usual(prior(20.5)), [{"code": "teammate_out", "text": "His teammate is ruled out tonight", "source": "ESPN injury report"}])
    b["headline"] = "Line 26.5 is 6 above his usual 20.5 (avg closing line, last 6)"
    item = card_grade_inputs.line_vs_usual(b)
    shown = " ".join([item["headline"]] + [r["text"] for r in item.get("reasons") or []]) if item else ""
    assert not GENDERED.search(shown) and "tonight" not in shown.lower()


# ---------------------------------------------------------------------------------------------------------------- stale price

def iso_old():
    from tests.workspace_fixture import iso
    return iso(datetime.now(timezone.utc) - timedelta(hours=3))


def make_stale(env, sport, docs):
    """The harness's own staleness knobs: the board / feed read time an hour or more old."""
    import time as _t
    import workspace_expansion
    import workspace_lol
    if sport == "cs2":
        env.updated = _t.time() - 3600                            # Underdog feed read an hour ago (comparison.STALE_MIN = 15)
    elif sport == "lol":
        env.lol.write(checked=iso_old(), feed=iso_old())           # lines not re-read for 3 h (workspace_lol.QUOTE_MAX_AGE_S = 900)
        server._LOL_MEMBER.update(mtime=None, body=None)
        workspace_lol.reset()
    elif sport in ("nba", "nfl"):
        d, _ = env.sports.boards[sport]
        d["built_at"] = d["as_of"] = iso_old()                     # Sports board 3 h old (workspace_sports.STALE_S = 30 min)
    else:
        docs[sport]["offers"][0]["observed_at"] = iso_old()        # offer observed 3 h ago (workspace_expansion._eligible: < 300 s)
        workspace_expansion._SNAP.clear()
    workspace_api.reset()


def drop_block(env, sport, docs):
    import workspace_expansion
    import workspace_lol
    if sport == "cs2":
        cs2_line_usual.reset()
    elif sport == "lol":
        for r in env.lol.rows:
            r.pop("line_vs_usual", None)
        env.lol.write(checked=iso_old(), feed=iso_old())
        server._LOL_MEMBER.update(mtime=None, body=None)
        workspace_lol.reset()
    elif sport in ("nba", "nfl"):
        pid = SPORTS_TARGET[sport][0]
        env.sports.players[pid] = {k: v for k, v in env.sports.players[pid].items() if k != "line_vs_usual"}
    else:
        docs[sport].pop("research_line_usual", None)
        workspace_expansion._SNAP.clear()
    workspace_api.reset()


def warm(env, sport):
    """Read the board until it answers: the first reads after a reset say busy while it is built, and that wait is not what this test is
    about. NBA / NFL keep refusing a league read this old, so there is nothing to wait for."""
    import time as _t
    end = _t.monotonic() + 90
    while sport not in ("nba", "nfl"):
        try:
            return board_records(env, sport)
        except urllib.error.HTTPError as e:
            if e.code != 503 or _t.monotonic() > end:
                raise
            _t.sleep(0.5)


def stale_view(c, env, rec, size):
    """What a member gets for this stale line: the deep link's outcome, the board row's text, the card (opened from the row when
    the row is there) and the /line doc's lu-1 item."""
    import workspace_alerts
    warm(env, rec["sport"])
    rid = hub_id(rec)
    p = open_page(c, env, workspace_alerts.prop_path(rec), size)
    p.wait_for_selector("#hub-rows", state="attached", timeout=30000)
    if rec["sport"] in ("nba", "nfl"):
        # the whole league's read is old: its lines stay off, the page says so and the link keeps waiting for that read
        p.wait_for_function("said => document.querySelector('#hub-empty .h-empty-title')?.textContent.trim() === said",
                            arg="Reconnecting to " + rec["sport"].upper(), timeout=45000)
    else:
        # the link is answered once that sport's board has been read (a cold board answers busy first): then `open=` leaves the address
        p.wait_for_function("!location.hash.includes('open=')", timeout=45000)
    out = {"deep_open": p.evaluate("!document.getElementById('hub-card').hidden"),
           "gone_msg": "no longer on the board" in p.evaluate("document.body.innerText"), "waiting": p.evaluate("location.hash.includes('open=')")}
    p.wait_for_timeout(600)
    out["deep_open"] = out["deep_open"] or p.evaluate("!document.getElementById('hub-card').hidden")
    row_ = p.locator(f'#hub-rows tr[data-record="{rid}"]')
    out["row"] = re.sub(r"\d+", "#", row_.first.inner_text()) if row_.count() else None
    card = None
    if not out["deep_open"] and row_.count() and row_.first.locator(".h-player").is_visible():
        row_.first.locator(".h-player").click()
        try:
            p.wait_for_selector("#hub-card:not([hidden]) #hub-detail .h-why", timeout=8000)
            p.wait_for_timeout(500)
        except Exception:
            pass
    if p.evaluate("!document.getElementById('hub-card').hidden") and p.locator("#hub-detail .h-why").count():
        card = read_card(p)
    out["card_open"] = card is not None
    out["card_lvu_rows"] = card["rows"] if card else None
    q = ("" if rec["sport"] == "cs2" else f"sport={rec['sport']}&") + \
        f"book={urllib.parse.quote(rec['offer']['platform'])}&id={urllib.parse.quote(rec['offer']['offer_id'], safe='')}"
    doc = p.evaluate("u => fetch(u).then(r => r.status === 200 ? r.json() : {status: r.status})", f"/api/upgrade/line?{q}")
    out["doc_lvu"] = bool((doc.get("grade_inputs") or {}).get("line_vs_usual") or doc.get("line_vs_usual"))
    out["doc_status"] = doc.get("status", 200)
    no_h_scroll(p)
    assert not p.errors, p.errors
    p.close()
    return out


@pytest.mark.parametrize("design", ["previous", "next"])
@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1280", "375"])
@pytest.mark.parametrize("sport", SPORTS)
def test_stale_price_handling_is_unchanged_by_the_block(browser, env, expansion, monkeypatch, sport, size, design):  # noqa: F811
    """d2 (stale price / stale board row): with the moved-line block on file vs without it, the member sees the SAME stale
    handling (deep link refused or not, board row, card); a stale price's card shows no "Line vs usual"."""
    monkeypatch.delenv("UI_NEXT", raising=False)
    rec = setup(env, monkeypatch, expansion, sport, "a_reason")
    make_stale(env, sport, expansion)
    c = context(browser, env, size)
    if design == "next":
        c.add_cookies([{"name": server.UI_NEXT_COOKIE, "value": "next", "url": env.url}])
    try:
        with_block = stale_view(c, env, rec, size)
        drop_block(env, sport, expansion)
        without = stale_view(c, env, rec, size)
    finally:
        c.close()
    print(f"STALE {sport} {design} {size['width']}: with={with_block} without={without}")
    same = ("deep_open", "gone_msg", "waiting", "row", "card_open")   # member-visible handling (doc_status is reported, not compared)
    assert {k: with_block[k] for k in same} == {k: without[k] for k in same}, (with_block, without)
    assert not without["doc_lvu"] and not without["card_lvu_rows"]
    assert with_block["deep_open"] is False                         # a stale line's card is not opened from a link (existing rule)
    assert with_block["gone_msg"] is (sport not in ("nba", "nfl")) and with_block["waiting"] is (sport in ("nba", "nfl")), with_block   # and the member is told
    assert not with_block["card_lvu_rows"], with_block              # no "Line vs usual" on a stale price's card


# ---------------------------------------------------------------------------------------------------------------- latent gap (LoL)

def test_lol_card_refuses_a_block_on_an_alternate_line(browser, env, expansion, monkeypatch):  # noqa: F811
    monkeypatch.setattr(sys.modules[__name__], "LOL_ALT_OWN_KEY", True)
    test_line_vs_usual_card_matrix(browser, env, expansion, monkeypatch, "lol", "e_alternate", PHONE, "next")


# ---------------------------------------------------------------------------------------------------------------- v3 card

@pytest.mark.parametrize("case", ["a_reason", "c_thin_history"])
@pytest.mark.parametrize("sport", SPORTS)
def test_v3_player_card_keeps_the_same_rule(browser, env, expansion, monkeypatch, sport, case):  # noqa: F811
    """SCOUT_UI_V3 (owner preview, off by default) rewrites the hub card (web/v3/player.js): at a 375 phone the block shows for a
    moved line with a reason and nothing shows for thin history, with the same wording rules."""
    monkeypatch.delenv("UI_NEXT", raising=False)
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    rec = setup(env, monkeypatch, expansion, sport, case)
    c = context(browser, env, PHONE)
    c.add_cookies([{"name": server.UI_NEXT_COOKIE, "value": "next", "url": env.url}])
    try:
        p = open_card(c, env, rec, PHONE)
        got = read_card(p)
        text = got["lvu"] + " " + " ".join(x["text"] for x in got["why"])
        if case == "a_reason":
            assert got["rows"] == 2 and context_only(got, sport), got
        else:
            assert not got["lvu"] and not got["why"] and "Line vs usual" not in got["all"]
        assert not card_grade_inputs.HEDGE.search(text) and not GENDERED.search(text) and "tonight" not in text.lower()
        assert not MONEY.search(got["all"])
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
