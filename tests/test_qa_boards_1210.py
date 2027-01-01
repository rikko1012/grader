"""qa-boards-1210 unit tests (display data only: no grade, chance, side, stake or selection change).

boards-3: /book-lines names a kept last good count (the feed is stale / failing now) so the hub never shows a count for a tab it cannot
fill; the count itself still stands (transient-failure rule)."""
import time

import pytest

import book_providers as bp
import workspace_books as wb
from tests.test_workspace_api import env, get  # noqa: F401


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    bp.reset()
    wb.reset()
    monkeypatch.setattr(bp, "start", lambda data_dir: False)
    yield
    bp.reset()


def test_book_lines_names_a_kept_count(env, monkeypatch):  # noqa: F811
    """The route: a stale feed's last good count still stands (transient-failure rule) and is named under 'kept'; a fresh read is not."""
    import server
    import workspace_api
    from tests.test_phase4_books import _sleeper_cs2
    monkeypatch.setenv("SCOUT_BOOK_SLEEPER", "1")
    workspace_api._BOOK_LINES_GOOD.clear()
    now = time.time()
    bp.state("sleeper").update(at=now, offers=_sleeper_cs2(now))
    st, doc = get(env, "book-lines")
    assert st == 200 and doc["books"] == {"sleeper": {"cs2": 1}} and "kept" not in doc, doc
    bp.state("sleeper")["at"] = now - 3600
    server._RESULTS.clear()
    st, doc = get(env, "book-lines")
    assert st == 200 and doc["books"] == {"sleeper": {"cs2": 1}} and doc["kept"] == {"sleeper": ["cs2"]}, doc


# ---------------------------------------------------------------------------------------------------------------- JS helpers (node)
import json  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
NODE = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
HARNESS = r"""
const fs = require("fs");
const hub = fs.readFileSync(process.argv[2], "utf8").replace(/\r\n/g, "\n");
function block(src, start, end) { const i = src.indexOf(start); if (i < 0) throw new Error("no " + start); const j = src.indexOf(end, i); return src.slice(i, j + end.length); }
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const num = v => typeof v === "number" && Number.isFinite(v);
const code = block(hub, "  const sideWord = sd =>", ";\n") + block(hub, "  const pct1 = v =>", ";\n") + block(hub, "  function estimateBand(r) {", "\n  }\n") + block(hub, "  function gradeChip(r, detail=false) {", "\n  }\n");
const stub = new Proxy({}, {has: (t, k) => !(k in globalThis), get: (t, k) => (k === Symbol.unscopables ? undefined : t[k] !== undefined ? t[k] : () => "")});
const env = (o) => new Proxy(o, {has: (t, k) => k in t || !(k in globalThis), get: (t, k) => (k === Symbol.unscopables ? undefined : k in t ? t[k] : stub[k])});
const make = new Function("E", "with (E) {\n" + code + "\nreturn {gradeChip, pct1};\n}");
const F = make(env({SZ: {on: () => false, read: () => null, of: () => null, words: t => t}, esc, num, C: {oneSided: () => null}, notOffered: () => false, holdChip: s => "HOLD"}));
const rec = (grade, side) => ({scout: {grade, side}});
const demo = {sport: 'nhl', research_only: true, slip_ok: false, offer: {under: {offered: true}},
  scout: {side: 'under', p_side: 0.60, hold: {short: 'Model estimate'}, model_grade: 'B+', units: 0}};
const held = {...demo, scout: {...demo.scout, letter_held: true}};
console.log(JSON.stringify({band: F.gradeChip(demo), detail: F.gradeChip(demo,true), held: F.gradeChip(held), lean: [F.gradeChip(rec("Lean", "over")), F.gradeChip(rec("lean", "under"))], letter: F.gradeChip(rec("B+", "over")),
  noside: F.gradeChip(rec("Lean", null)), pct: [F.pct1(86), F.pct1("39"), F.pct1(45.06), F.pct1(null)]}));
"""


@NODE
def test_lean_never_prints_bare_and_source_percents_print_to_a_tenth(tmp_path):
    """boards-21: a published 'Lean' on any row (Bovada and the other extra books included) reads 'Lean Over' / 'Lean Under', the
    same element web/v3/board.js writes on the PrizePicks / Underdog rows; a letter is unchanged. boards-17: HLTV's map chances and
    its veto share (whole points at the source) print to 0.1%."""
    js = tmp_path / "h.js"
    js.write_text(HARNESS, encoding="utf-8")
    res = subprocess.run(["node", str(js), str(ROOT / "web" / "upgrade-hub.js")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["lean"] == ['<span class="h-grade h-grade-c sc-lean-word">Lean Over</span>', '<span class="h-grade h-grade-c sc-lean-word">Lean Under</span>']
    assert "<small>Model estimate</small><b class=\"h-band-b\">B+</b>" in out["band"]
    assert "<b class=\"h-band-b\">B+</b>" in out["detail"] and "No stake." in out["detail"]
    assert out["held"] == "HOLD"
    assert out["letter"].startswith('<span class="h-grade h-grade-b">B+</span>')
    assert "Lean" in out["noside"] and "Over" not in out["noside"]          # no side: the letter chip as before (nothing invented)
    assert out["pct"] == ["86.0", "39.0", "45.1", ""]


def test_cards_print_chances_to_a_tenth_and_never_say_hit_rate():
    """boards-17: the NBA / NFL matchup line read 'Over hit rate 50% (n = 2)': whole percent and the owner's banned 'hit rate'. The Maps
    tab's veto estimate and HLTV map chance print to 0.1% (the Evidence tab already said 45.1% for the same 45%)."""
    cards = (ROOT / "web" / "upgrade-cards.js").read_text(encoding="utf-8")
    assert "Over hit rate" not in cards and " · Over in ${pct(sm.over / dec)} of ${dec} decided" in cards
    player = (ROOT / "web" / "v3" / "player.js").read_text(encoding="utf-8")
    assert "'Veto estimate · ' + fx(m.inP, 1) + '% in '" in player and "'HLTV map chance · ' + fx(+m.chance, 1) + '%'" in player


def test_line_vs_usual_sentence_reads_one_decimal_and_adds_up():
    """boards-17: 'Line 23.5 is 5.71 above usual 17.79' -> 'Line 23.5 is 5.7 above usual 17.8'; the gap is taken from the printed
    usual (13.5 vs 12.25 reads 1.3 above 12.2, never 1.2); whole numbers stay whole; the sports / LoL copies are the same bytes."""
    import line_usual as lu
    assert lu.headline({"dir": "above", "line": 23.5, "usual": 17.79, "gap": 5.71, "n": 4}) == "Line 23.5 is 5.7 above usual 17.8 (avg closing line, last 4)"
    h = lu.headline({"dir": "above", "line": 13.5, "usual": 12.25, "gap": 1.25, "n": 4}, unit="headshots")
    u = float(h.split("usual ")[1].split(" ")[0]); g = float(h.split(" is ")[1].split(" ")[0])
    assert abs(13.5 - u - g) < 1e-9 and len(str(u).split(".")[1]) == 1, h
    assert lu.headline({"dir": "below", "line": 15.5, "usual": 18.5, "gap": -3, "n": 6}, unit="kills") == "Line 15.5 is 3 kills below usual 18.5 (avg closing line, last 6)"
    core = (ROOT / "line_usual.py").read_bytes()
    assert (ROOT / "sports" / "line_usual.py").read_bytes() == core and (ROOT / "lol" / "line_usual.py").read_bytes() == core


def test_tennis_lean_at_a_high_chance_says_why():
    """boards-6 (tennis): 87.5% Lean 0.5U beside 71.9% A 2U - the policy's Lean at that payout (no edge against break-even) now says
    so on the row. A capped Lean (lean_cap: its own reason) and a letter read exactly as before."""
    import workspace_expansion as we
    f = {"sport": "tennis", "grade": "Lean", "grade_reason": ["no edge against break-even"], "units": 0.0}
    assert we.member_stake_reason(f, 20, shown=0.5) == "Stake 0.5U · new model · Lean: no edge at this payout"
    assert we.member_stake_reason(dict(f, grade="A", grade_reason=[]), 20, shown=2) == "Stake 2U · new model"
    capped = dict(f, lean_cap={"version": "x", "model_letter": "A"})
    assert "no edge" not in we.member_stake_reason(capped, 20, shown=0.5)


def test_cf1_rows_sort_with_the_no_stake_rows():
    """boards-6 (NFL): a cf-1 row (scout.uncalibrated) sorts after every staked row in the Edge and Grader chance sorts."""
    hub = (ROOT / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    assert "const noStakeTier=r=>r.scout&&(r.scout.no_stake||r.scout.uncalibrated||r.scout.ga)?1:0;" in hub   # ga-1: opened letters (0U)
    # std-1: the chance sort's tier holds these rows and the sides that pay less than a standard pick
    assert "const chanceTier=r=>r.scout?.pays_less||noStakeTier(r)?1:0;" in hub
    assert hub.count("(edgeTier(a,x,asc)-edgeTier(b,y,asc))") == 1 and hub.count("(chanceTier(a)-chanceTier(b))") == 1
    assert "by==='edge'?edgeTier(r,edge,asc)" in hub


@NODE
def test_hub_edge_and_chance_tiers_in_both_sort_paths():
    """Run the two real hub comparators and check first-paint Edge tier parity."""
    from board_first import _edge_tier
    # name, points of edge, scout, expected first-paint tier
    cases = [
        ("ordinary", 2, {}, 0), ("below", -2, {}, 2),
        ("comparison", 7, {"no_stake": "comparison", "sizing": {"reason": "comparison"}}, 0),
        ("entry", 6, {"no_stake": "entry_price", "sizing": {"reason": "entry_price"}}, 0),
        ("cheap", 5, {"pays_less": True}, 0),
        ("research", 9, {"ga": True, "ap": True}, 1), ("ap_below", -1, {"ap": True}, 3),
        ("push", -8, {"no_stake": "push"}, 4), ("raw", 10, {"uncalibrated": True}, 4),
        ("opened", 11, {"ga": True}, 4),
        ("mismatch", 12, {"no_stake": "comparison", "sizing": {"reason": "entry_price"}}, 4),
        ("blank", None, {}, 0),
    ]
    for name, value, scout, tier in cases:
        assert _edge_tier(scout, value) == tier, name
    js = r"""
const fs=require('fs'), hub=fs.readFileSync(process.argv[1],'utf8');
const first=hub.indexOf('  function rows() {'), last=hub.indexOf('  const noStakeTier=',first);
if(first<0||last<0)throw Error('missing hub sort');
const run=new Function('FAST','H','list',`
  const SORT_KEYS=['edge','chance'],WINDOWS=new Set(),boardFilter=()=>({}),boardSource=()=>list;
  const liveOf=x=>x,matches=()=>true,gameKey=()=>'',P=()=>true,evOf=r=>r.ev,mxSide=()=>null;
  const playerAlternate=()=>false,includeAlternates=()=>false;
  let classicAltScope='';
  const edgeValue=r=>r.v,sortValue=r=>r.v==null?null:.5+r.v/100;
  ${hub.slice(first,hub.indexOf(';',last)+1)}
  return rows().map(r=>r.player.name).join(' ');
`);
const list=JSON.parse(fs.readFileSync(0,'utf8')).map(([name,v,scout,tier])=>
  ({player:{name},event:{start_utc:'2026-12-26T00:00:00Z'},scout,v,ev:tier===4}));
for(const fast of [false,true])for(const sort of ['edge','chance'])for(const sortDir of ['desc','asc'])
  console.log(run(fast,{sort,sortDir,sortChosen:true},list));
"""
    res = subprocess.run(["node", "-e", js, str(ROOT / "web" / "upgrade-hub.js")], input=json.dumps(cases),
                         capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert res.returncode == 0, res.stderr
    assert res.stdout.splitlines() == [
        "comparison entry cheap ordinary research below ap_below mismatch opened raw push blank",
        "below ap_below ordinary cheap entry comparison research push raw opened mismatch blank",
        "ordinary ap_below below mismatch opened raw research comparison entry cheap push blank",
        "below ap_below ordinary push cheap entry comparison research raw opened mismatch blank",
    ] * 2


HEADER_JS = r"""
const fs = require("fs");
const hub = fs.readFileSync(process.argv[2], "utf8").replace(/\r\n/g, "\n");
function block(src, start, end) { const i = src.indexOf(start); if (i < 0) throw new Error("no " + start); const j = src.indexOf(end, i); return src.slice(i, j + end.length); }
const code = block(hub, "  const cardRole = r =>", ";};\n") + block(hub, "  const cardMatch = r =>", ";};\n");
const F = new Function(code + "\nreturn {cardRole, cardMatch};")();
const rec = (name, team, opp, label, role) => ({player: {name, team, opponent: opp, role}, event: {label}});
console.log(JSON.stringify([
  F.cardMatch(rec("Nathaniel Atkinson", "Melbourne City", "", "Melbourne City · Perth", "")),
  F.cardMatch(rec("Martin Landaluce", "Martin Landaluce", "", "Pierluigi Basile", "Player")),
  F.cardMatch(rec("Felipe de Dios", "", "", "Gomez vs de Dios", "")),
  F.cardMatch(rec("Jalen Hurts", "PHI", "DAL", "DAL at PHI", "QB")),
  F.cardRole(rec("Martin Landaluce", "", "", "", "Player")), F.cardRole(rec("x", "", "", "", "QB"))]));
"""


@NODE
def test_card_header_says_each_fact_once(tmp_path):
    """boards-15: 'Melbourne City · Melbourne City · Perth', 'Martin Landaluce | Player | Martin Landaluce' and a header that began
    with a bare ' · ' read once each, nothing empty."""
    js = tmp_path / "hd.js"
    js.write_text(HEADER_JS, encoding="utf-8")
    res = subprocess.run(["node", str(js), str(ROOT / "web" / "upgrade-hub.js")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout) == ["Melbourne City · Perth", "vs Pierluigi Basile", "Gomez vs de Dios", "PHI vs DAL", "", "QB"]


def test_display_names_and_labels_in_member_words():
    """boards-10 / 11 / 15 / 22 (display only; keys, ids and joins unchanged)."""
    import card_grade_inputs as gi
    import workspace_dota as d
    import workspace_expansion as we
    assert gi._basis_label("prizepicks closing lines") == "PrizePicks closing lines"
    assert gi._basis_label("PrizePicks standard closing lines") == "PrizePicks standard closing lines"
    assert d.stat_word("MAPS 1-2 Kills", "Maps 1-2") == "Kills" and d.stat_word("MAPS 1-2 Fantasy Points", "MAPS 1-2") == "Fantasy Points"
    assert d.stat_word("Kills", "Maps 1-2") == "Kills" and d.period_word("MAPS 1-2") == "Maps 1-2" and d.period_word("Maps 1-2") == "Maps 1-2"
    assert we.shown_name("Kenta (2004) Miyoshi") == "Kenta Miyoshi" and we.shown_name("Jie Cui") == "Jie Cui"
    assert we.hold_of("zero", {}, "soccer")["short"] == "Model used 0 past games"
    cards = (ROOT / "web" / "upgrade-cards.js").read_text(encoding="utf-8")
    assert "<small>version ${esc(model.version)}</small>" not in cards and "`<b>${esc(modelWord(model.name))}</b>`" in cards
    hub = (ROOT / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    assert "<dd>${esc(PX().modelWord(doc?.forecast?.model_version||s.model_version))}</dd>" in hub
    assert "c.toLowerCase()!==String(r.sport).toLowerCase()" in hub                      # never the raw competition key 'dota'


ODDS_JS = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8").replace(/\r\n/g, "\n");
const i = src.indexOf("  function oddsRows(r, doc, ctx) {"), j = src.indexOf("\n  }\n", i);
const num = v => typeof v === "number" && Number.isFinite(v);
const oddsRows = new Function("num", src.slice(i, j + 4) + "\nreturn oddsRows;")(num);
const doc = {books: [{platform: "prizepicks", platform_label: "PrizePicks", line: 17, line_type: "standard", over: {offered: true}, under: {offered: true}, seen_at: "t", row_id: "a"},
                     {platform: "underdog", platform_label: "Underdog", line: 17.5, over: {offered: true, payout: 1.9}, under: {offered: true, payout: 1.9}, seen_at: "t", row_id: "b"}]};
const ctx = {platforms: {}, lineKind: () => "Standard", extra: [["Sleeper", 16.5, "sleeper", "1.62x", "1.98x"], ["PrizePicks", 17, "prizepicks", "", ""]]};
console.log(JSON.stringify(oddsRows({offer: {offer_id: "a"}}, doc, ctx).map(x => x.label + " " + x.line)));
"""


@NODE
def test_lines_tab_lists_an_app_line_once(tmp_path):
    """boards-16: '4 lines · 4 pick'em' over 3 shown books - the market list's bare PrizePicks 17 beside the card's own PrizePicks
    Standard 17 is listed once, so the count matches the rows; a book only the market list has (Sleeper 16.5) stays."""
    js = tmp_path / "odds.js"
    js.write_text(ODDS_JS, encoding="utf-8")
    res = subprocess.run(["node", str(js), str(ROOT / "web" / "upgrade-cards.js")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    assert sorted(json.loads(res.stdout)) == ["PrizePicks 17", "Sleeper 16.5", "Underdog 17.5"]


def test_no_side_card_opens_on_the_likelier_side_and_pickem_only_lines_keep_their_title():
    """boards-14: a 'No clear side' row (Over 45.8% / Under 54.2%) opened on Over; it opens on the higher printed chance.
    boards-16: 'Best sportsbook price per side' only when a sportsbook (a decimal-priced book) is in the table."""
    hub = (ROOT / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    assert "H.histSide=sd==='over'||sd==='under'?sd:hi||(r.offer.over.offered?'over':r.offer.under.offered?'under':'over');" in hub
    assert "(dd.p_under>dd.p_over?'under':'over')" in hub
    assert "['over','under'].some(sd=>sportsbookId(b?.[sd]?.book))" in hub and "x.kind!=='sportsbook'" in hub
    player = (ROOT / "web" / "v3" / "player.js").read_text(encoding="utf-8")
    assert "h.closest('.h-best-lines[data-sportsbook]')) h.textContent = 'Best sportsbook price per side';" in player


def test_shown_name_is_display_only_the_slip_rules_keep_the_feed_name():
    """rel-1210b review: shown_name stripped the feed's year tag from record.player.name, and the slip rules read that name (Underdog
    both-sides check, tennis 'team', check_leg's rule / EV keys), so "Kenta (2004) Miyoshi" and "Kenta Miyoshi" became one player there.
    The record keeps the feed's own name as feed_name (only when it differs); the rules read it, as on main."""
    import slip_quality as sq
    import workspace_expansion as we
    import workspace_rules as rules
    a = {"key": "p1", "name": we.shown_name("Kenta (2004) Miyoshi"), "feed_name": "Kenta (2004) Miyoshi", "team": ""}
    b = {"key": "p2", "name": "Kenta Miyoshi", "team": ""}
    assert a["name"] == b["name"] == "Kenta Miyoshi"
    assert we.rule_name(a) == "Kenta (2004) Miyoshi" and we.rule_name(b) == "Kenta Miyoshi"
    ta, tb = sq.slip_team({"sport": "tennis", "player": a}), sq.slip_team({"sport": "tennis", "player": b})
    assert ta != tb                                                     # two sides of the match, as on main
    legs = [{"sport": "tennis", "book": "underdog", "team": t, "player": p["name"], "nick": we.rule_name(p), "side": s, "event": "m1"}
            for p, t, s in ((a, ta, "over"), (b, tb, "under"))]
    st = rules.entry_status("underdog", [sq._rule_leg(l) for l in legs])
    assert not any("both sides" in str(x) for x in st["problems"]), st["problems"]
    # a leg with no nick (a saved / loose leg) reads its name, as before
    assert sq._rule_leg({**legs[1], "nick": None})["nick"] == "Kenta Miyoshi"


def test_expansion_record_keeps_the_feed_name_for_the_rules_and_dota_keeps_its_name():
    """The wiring: _record strips the year tag from the shown name of a soccer / tennis record and keeps feed_name; make_leg's rule
    name and tennis 'team' read the feed's name. A Dota record (its history / card-data joins match on the name) is never changed."""
    import slip_quality as sq
    import workspace_expansion as we

    def offer(sport):
        return {"sport": sport, "player": "Kenta (2004) Miyoshi", "offer_id": "x1", "stat": "shots", "label": "Shots", "scope": "match",
                "line": 1.5, "match": "A vs B", "team": "", "opponent": "", "start": "2026-12-11T00:00:00Z", "platform": "underdog",
                "revision": 1, "observed_at": "2026-12-10T00:00:00Z", "sides": {"over": {"multiplier": None}, "under": {"multiplier": None}}}
    research = {"identity": {"event_id": "e1", "player_id": "p1", "competition": "c1"}, "scope": "match", "games": []}
    r = we._record(offer("tennis"), research)
    assert r["player"]["name"] == "Kenta Miyoshi" and r["player"]["feed_name"] == "Kenta (2004) Miyoshi"
    r["scout"].update(side="over", p_over=0.6, p_under=0.4, grade="B")
    leg = sq.make_leg(r, {})
    assert leg["player"] == "Kenta Miyoshi" and leg["nick"] == "Kenta (2004) Miyoshi" and leg["team"] == "Kenta (2004) Miyoshi"
    assert sq._rule_leg(leg)["nick"] == "Kenta (2004) Miyoshi"
    d = we._record(offer("dota"), research)
    assert d["player"]["name"] == "Kenta (2004) Miyoshi" and "feed_name" not in d["player"]
    plain = we._record({**offer("soccer"), "player": "Jie Cui"}, research)
    assert plain["player"]["name"] == "Jie Cui" and "feed_name" not in plain["player"]
