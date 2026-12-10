"""2026-10-21 member QoL (web/index.html, display and navigation only - no grade, chance, projection or stake changes):
the board row's Why panel, the last-10 chip and Hit rate sort, grade / chance floors and quick filters, Top plays, the
instant card headline, Single prop posted-line chips, saved / shared views, auto-refresh with marks, watchlist, and the
card's previous / next. The page's own script runs in node (tests.test_audit13_site_ui harness). Every row, name, team,
time and number below is a LABELLED TEST FIXTURE."""
import re
from datetime import datetime, timedelta, timezone

from tests.test_audit13_site_ui import needs_node, run_page

NOW = datetime.now(timezone.utc)


def _row(i, **kw):
    return dict({"id": f"ud:{i}", "book": "underdog", "player": f"p{i}", "nick": f"p{i}", "team": "Alpha", "team_name": "Alpha",
                 "opponent": "Bravo", "opp_name": "Bravo", "start": (NOW + timedelta(hours=5)).isoformat(), "prop": "kills", "scope": "12",
                 "line": 27.5, "side": "More", "grade": "B", "model_grade": "B", "p": 0.58, "units": 0.5, "state": "GRADE", "proj": 29.1,
                 "dstat": ["ok", ""], "graded_at": (NOW - timedelta(minutes=7)).isoformat(), "match_id": "hltv:1", "source": "HLTV",
                 "tonight": "lan", "l10_over": 7, "l10_n": 10, "l10_push": 0, "l10_avg": 29.4,
                 "support": {"text": "Projection 29.1 is 1.6 above the line", "basis": "model"},
                 "concern": {"text": "Opponent concedes few kills", "basis": "context"}}, **kw)


BOARD = """
  BK.underdog = {rows: INPUT.rows.filter(r => r.book === "underdog"), at: 1, ver: "", err: null, feed: null, total: 0, loaded: true};
  BK.prizepicks = {rows: INPUT.rows.filter(r => r.book === "prizepicks"), at: 1, ver: "", err: null, feed: null, total: 0, loaded: true};
  assignMatchKeys(INPUT.rows); bbook = "all"; boardRows = viewRows(bbook); bprop = "both"; bside = "both"; bscope = "12"; bview = "all";
"""
txt = lambda h: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h))


def page(tmp_path, body, data=None, board=True, sync=True):
    """The body runs inside a function after the board fixture is loaded (an async function when sync=False)."""
    return run_page(tmp_path, ("(() => {" if sync else "(async () => {") + (BOARD if board else "") + body + "})()", data)


# ------------------------------------------------------------------ 1. Why panel
@needs_node
def test_why_panel_shows_the_rows_own_reasons(tmp_path):
    rows = [_row(1), _row(2, side=None, grade=None, model_grade=None, p=None), _row(3, units=0.0, stake_reason="same-match exposure cap"),
            _row(4, units=1.0, model_grade="A-", grade="A-", p=0.69, cap_reason="long break"),
            _row(5, model_grade="LEAN", grade="LEAN", units=0.0, p=0.53, source="older model (HLTV unreachable)", dstat=["verify", "roster not confirmed"]),
            _row(6, side="Less", unavailable="Unavailable—side no longer offered")]
    out = page(tmp_path, """
      $("#bbets").checked = false; WHY_OPEN.add(blKey(boardRows.find(x => x.id === "ud:1"))); drawBoard();   // the row key carries the row id (2026-10-26 audit)
      const r = id => boardRows.find(x => x.id === id);
      return {html: $("#boardout").innerHTML, w1: whyHtml(r("ud:1")), w3: whyHtml(r("ud:3")), w4: whyHtml(r("ud:4")), w5: whyHtml(r("ud:5")),
              w6: whyHtml(r("ud:6")), bl: rowOfBl("p4|27.5|kills|12|standard|underdog").id};""", {"rows": rows})
    h = out["html"]
    assert h.count('data-bwhy="1"') == 5                                 # every graded row; never the row still grading
    assert h.count('class="c-why"') == 1 and 'aria-expanded="true"' in h  # the open panel survives a redraw
    w1 = txt(out["w1"])
    for s in ("Supports Projection 29.1 is 1.6 above the line (in the model)", "Concern Opponent concedes few kills (context",
              "Last 10 7/10 over · avg 29.4", "Stake B · 0.5U – the full stake for a B grade", "Data Data complete · projection from HLTV",
              "Setting LAN", "Graded "):
        assert s in w1, s
    assert "B · 0U — same-match exposure cap" in txt(out["w3"])
    assert "A- · 1U — A month or more since his last official map – stake limited." in txt(out["w4"])
    w5 = txt(out["w5"])                                                  # owner 2026-10-16: no hedge labels on member pages
    assert "Lean – the chance is under 55%, so 0 units" in w5 and "unreachable" not in w5 and "not confirmed" not in w5
    assert "not a bet" in txt(out["w6"]) and "Last 10" not in txt(out["w6"])    # no playable record for a side that is gone
    assert out["bl"] == "ud:4"


# ------------------------------------------------------------------ 2. last-10 chip + Hit rate sort
def _series(vals):
    return [{"date": "2026-10-1%d" % i, "opponent": "X", "maps": ["de_a", "de_b", "de_c"][:len(v)], "values": v, "total": sum(x for x in v if x is not None)}
            for i, v in enumerate(vals)]


@needs_node
def test_board_chip_agrees_with_the_cards_last_10_for_every_maps_scope(tmp_path):
    import comparison
    import server
    m1 = _series([[14, 12], [11, 13], [16, 15], [11, 9], [9, 12], [None, 10], [18, 11], [11, 14]])   # Map 1 = first value; 11 = push at 11
    pb = {"player": {"nick": "fixA"}, "current_team": "Alpha",
          "recent_form": {"matches": 10, "series": _series([[14, 13]] * 10), "overs": 6, "pushes": 1, "decided": 9, "avg_total": 27.1, "median_total": 27},
          "recent_form_map1": {"matches": 8, "series": m1},
          "recent_form_123": {"matches": 6, "series": _series([[14, 13, 12]] * 6), "overs": 2, "pushes": 0, "decided": 6, "avg_total": 39.0, "median_total": 39}}
    cases = []
    for sc, line in (("12", 27.0), ("1", 11.0), ("123", 40.5)):
        for side in ("More", "Less"):
            row = dict(_row(len(cases)), scope=sc, line=line, side=side, **server._board_l10(comparison.record_for_scope(pb, sc), {"scope": sc, "line": line}))
            card = {"grade": {"line": line, "prop": "kills", "scope": sc, "line_type": "standard", "p_more": 0.6, "p_less": 0.4, "lambda_final": line + 1},
                    "verdict": {"side": side, "p": 0.6, "units": 0.5, "grade": "B", "model_grade": "B", "state": "GRADE"}, "player_block": pb}
            cases.append({"row": row, "card": card})
    out = page(tmp_path, r"""
      return INPUT.cases.map(c => { try { render(c.card); } catch (e) { if (!/nextSibling/.test(e.message)) throw e; }
        const m = /Last \d+[^<]*<\/div><div class="v">[^]*?<div class="n">(\d+)\/(\d+) over/.exec($("#out").innerHTML);
        return {card: m ? [+m[1], +m[2]] : null, l: l10Of(c.row), chip: l10Chip(c.row)}; });""", {"cases": cases}, board=False)
    for c, o in zip(cases, out):
        over, dec = o["card"]
        assert (o["l"]["over"], o["l"]["n"]) == (over, dec), (c["row"]["scope"], o)
        k = over if c["row"]["side"] == "More" else dec - over
        assert o["l"]["k"] == k and f"L10 {k}/{dec}" in o["chip"]
    assert [tuple(o["card"]) for o in out[::2]] == [(6, 9), (3, 4), (2, 6)]   # Map 1: 14,11,16,11,9,18,11 (11 = push) -> 3 of 4 decided
    assert "push" in out[0]["chip"] and "Maps 1–3" in out[4]["chip"]


@needs_node
def test_no_chip_without_a_record_and_hit_rate_sort_puts_them_last(tmp_path):
    rows = [_row(1, l10_over=5, l10_n=10, p=0.70), _row(2, side="Less", l10_over=2, l10_n=10, p=0.56),       # Under 8/10
            _row(3, l10_over=None, l10_n=None, p=0.75), _row(4, l10_over=9, l10_n=9, p=0.57),
            _row(5, side="Less", unavailable="Unavailable—side no longer offered", l10_over=0, l10_n=10)]
    out = page(tmp_path, r"""
      $("#bbets").checked = false; $("#bsort").value = "h"; drawBoard();
      return {order: [...$("#boardout").innerHTML.matchAll(/data-bl="(p\d)\|/g)].map(m => m[1]), chips: $("#bchips").innerHTML,
              none: l10Chip(boardRows.find(x => x.id === "ud:3")), gone: l10Chip(boardRows.find(x => x.id === "ud:5"))};""", {"rows": rows})
    assert out["order"][:4] == ["p4", "p2", "p1", "p3"] and out["none"] == "" and out["gone"] == ""
    assert "Sorted by L10 % on the pick's side" in __import__("html").unescape(out["chips"]) and "hit rate" not in out["chips"]   # rel-1210b: no "hit rate" on member pages


# ------------------------------------------------------------------ 4. grade / chance floors + quick filters
@needs_node
def test_grade_and_chance_floors_use_the_shown_model_grade_and_chance(tmp_path):
    iso = lambda m: (NOW - timedelta(minutes=m)).isoformat()
    rows = [_row(1, model_grade="A-", grade="A-", p=0.69, units=1.5), _row(2, model_grade="B+", grade="B+", p=0.63, units=0.0, stake_reason="same-match exposure cap"),
            _row(3, model_grade="B", grade="B", p=0.58), _row(4, model_grade="LEAN", grade="LEAN", p=0.54, units=0.0),
            _row(5, model_grade="A", grade="A", p=0.75, unavailable="Unavailable—side no longer offered"),
            _row(6, open_line=26.5, first_seen=iso(30)), _row(7, first_seen=iso(90), open_line=27.5),
            _row(8, nick="p1", player="p1", book="prizepicks", id="pp:8", line=28.5)]             # p1 on PrizePicks at 28.5: lines differ
    out = page(tmp_path, r"""
      $("#bbets").checked = false; const shown = () => { drawBoard(); return [...$("#boardout").innerHTML.matchAll(/data-bl="(p\d)\|[^|]*\|[^|]*\|[^|]*\|[^|]*\|(\w+)/g)].map(m => m[1] + (m[2] === "prizepicks" ? "pp" : "")).sort(); };
      const r = {};
      $("#bgrade").value = "B+"; r.bplus = shown();
      $("#bgrade").value = ""; $("#bchance").value = "0.6"; r.c60 = shown(); r.chips = $("#bchips").innerHTML; r.n = activeFilters();
      $("#bchance").value = ""; bquick.bump = true; r.bump = shown(); bquick.bump = false;
      bquick.gap = true; r.gap = shown(); bquick.gap = false; bquick.fresh = true; r.fresh = shown(); r.qchips = $("#bchips").innerHTML;
      saveBFilters(); r.saved = JSON.parse(localStorage.getItem("cs2s_bf"));
      resetBFilters(); r.reset = [bquick.fresh, $("#bgrade").value, $("#bchance").value];
      return r;""", {"rows": rows})
    assert out["bplus"] == ["p1", "p2"]                       # the model grade, even at 0U (Bets only is the stake filter)
    assert out["c60"] == ["p1", "p2"] and "60%+ chance" in out["chips"] and out["n"] >= 2   # never an unavailable side's chance
    assert out["bump"] == ["p6"] and out["gap"] == ["p1", "p1pp"] and out["fresh"] == ["p6"]
    assert "New in the last hour" in out["qchips"] and out["saved"]["qk"] == ["fresh"]
    assert out["reset"] == [False, "", ""]


# ------------------------------------------------------------------ 8. Top plays strip
@needs_node
def test_top_plays_one_per_player_bets_only_never_unavailable_or_outage_rows(tmp_path):
    rows = [_row(1, p=0.80, units=0.0, model_grade="A+", grade="A+", stake_reason="same-match exposure cap"),   # 0U: not a bet
            _row(2, p=0.79, side="Less", unavailable="Unavailable—side no longer offered"),
            _row(3, p=0.78, hltv_retry=True), _row(4, p=0.77, stale=True), _row(5, p=0.76, state="SCOUT"),
            _row(6, p=0.75, start=(NOW - timedelta(minutes=5)).isoformat()),                                    # started
            _row(7, p=0.70, model_grade="A-", grade="A-", units=1.5), _row(17, nick="p7", player="p7", p=0.69, book="prizepicks", id="pp:17"),
            *[_row(i, p=0.60 - i / 1000) for i in range(8, 14)]]
    out = page(tmp_path, r"""
      $("#bbets").checked = false; drawBoard(); const h = $("#ot-board-overview").innerHTML;
      return {h, order: [...h.matchAll(/data-bl="(p\d+)\|/g)].map(m => m[1])};""", {"rows": rows})
    assert out["order"] == ["p7", "p8", "p9", "p10", "p11", "p12"]      # p7 once (its best line), 6 at most, highest chance first
    h = out["h"]
    assert "Top plays" in h and "Offers" not in h and "Markets" not in h
    assert "70.0%" in h and "A- · 1.5U" in h and "L10 7/10" in h        # the row's own chance, grade and stake


# ------------------------------------------------------------------ 6. instant card headline from the Board row
@needs_node
def test_instant_headline_is_the_rows_own_and_is_replaced_never_kept(tmp_path):
    rows = [_row(1, line=28.0, model_outcomes={"over": 0.55, "under": 0.38, "push": 0.07}, units=1.0, model_grade="B+", grade="B+", p=0.61,
                 cap_reason="bookmaker price")]
    out = page(tmp_path, r"""
      const row = boardRows[0], r = {html: instantHtml(row)};
      const go = async (key, fetchImpl) => { fetch = fetchImpl; instant = {key, html: r.html};
        $("#player").value = "p1"; $("#line").value = "28.0"; prop = "kills"; $("#lt").value = "standard"; $("#scope").value = "12";
        const p = $("#f").onsubmit({preventDefault() {}}); const during = $("#out").innerHTML; return {p, during}; };
      const a = await go(reqKey("p1", "28.0", "kills", "standard", "12"), () => new Promise(() => {}));
      r.pending = a.during; r.status = $("#status").innerHTML; r.cardOff = lastCard;
      const b = await go(reqKey("p1", "28.0", "kills", "standard", "12"), async () => ({ok: false, status: 500, json: async () => ({error: "boom"})}));
      await b.p; r.afterError = $("#out").innerHTML; r.err = $("#status").textContent;
      const c = await go(reqKey("p2", "28.0", "kills", "standard", "12"), () => new Promise(() => {}));
      r.otherKey = c.during;
      return r;""", {"rows": rows}, sync=False)
    t = txt(out["html"])
    for s in ("Over 28", "p1 · Alpha vs Bravo", "28 kills (Maps 1–2)", "61.0% model estimate, excluding pushes · push 7.0%", "1U", "capped: bookmaker price",
              "Underdog line (a betting line)"):
        assert s in t, s
    assert "B+" in out["html"] and not re.search(r"preview|provisional|not confirmed", out["html"], re.I)   # no hedge label
    assert out["pending"] == out["html"] and "Loading the full analysis" in out["status"] and out["cardOff"] is None
    assert out["afterError"] == "" and out["err"] == "boom"            # a failed full card never leaves the headline alone
    assert out["otherKey"] == ""                                        # only the exact line the row opened


# ------------------------------------------------------------------ 3. Single prop: the picked player's posted lines
@needs_node
def test_single_prop_posted_line_chips_fill_and_grade_with_the_boards_match(tmp_path):
    rows = [_row(1, nick="Spinx", player="Spinx", scope="1", line=14.5, team="Team Alpha", opponent="Bravo Gaming"),
            _row(2, nick="Spinx", player="Spinx", prop="hs", line=9.5, book="prizepicks", id="pp:2", line_type="goblin", odds_type="goblin"),
            _row(3, nick="Spinx", player="Spinx", line=30.5, start=(NOW - timedelta(minutes=2)).isoformat()),   # started: gone
            _row(4, nick="Spinx2", player="Spinx2")]                                                              # a namesake: never fuzzy
    out = page(tmp_path, r"""
      $("#cardpop").hidden = true; drawPosted("spinx", false); const html = $("#pickoffers").innerHTML, calls = [];
      gradeNow = (...a) => calls.push(a); gradePosted(0); gradePosted(1);
      return {html, n: POSTED.length, calls, inst: instant && instant.key};""", {"rows": rows})
    t = txt(out["html"])
    assert out["n"] == 2 and "Underdog 14.5 K · Map 1 vs Bravo" in t and "PrizePicks 9.5 HS · Maps 1–2 · goblin" in t and "30.5" not in t
    a, b = out["calls"]
    assert a[:6] == ["Spinx", "14.5", "kills", "standard", "1", False]
    assert a[6] == {"team": "Team Alpha", "opponent": "Bravo Gaming", "book": "underdog", "start": rows[0]["start"]}
    assert b[:5] == ["Spinx", "9.5", "hs", "goblin", "12"] and b[6]["book"] == "prizepicks"
    assert out["inst"] == "spinx|9.5|hs|goblin|12"                       # the chip's line opens with its instant headline


# ------------------------------------------------------------------ 9. saved + shareable views
@needs_node
def test_views_round_trip_through_the_link_and_storage(tmp_path):
    out = page(tmp_path, r"""
      bbook = "prizepicks"; bview = "matches"; bprop = "hs"; bside = "Less"; bscope = "1"; $("#bsort").value = "h"; $("#bbets").checked = true;
      $("#bflag").checked = true; $("#bsearch").value = "Vitality"; $("#bgrade").value = "A-"; $("#bchance").value = "0.6"; bquick.gap = true; bquick.fresh = true;
      const v = curView(), url = viewUrl(v), u = new URL(url);
      const back = viewFromParams(u.searchParams, u.hash);
      const junk = cleanView({bk: "moneylines", r: "x", p: "assists", sc: "5", sd: "Over", s: "zzz", b: "0", f: "7", q: "x".repeat(99), g: "C", c: "0.99", k: "gap,steal"});
      saveView("PP HS Unders"); const stored = JSON.parse(localStorage.getItem("cs2s_views"));
      saveView("PP HS Unders again");                           // the same filters under a new name: one entry, renamed
      const stored2 = JSON.parse(localStorage.getItem("cs2s_views"));
      return {v, url, back, junk, stored, stored2, name: viewName(v)};""", {"rows": []})
    assert out["back"] == out["v"]                                      # the link reproduces the exact filters
    assert out["url"].startswith("https://x/?bv=1&") and out["url"].endswith("#matches/prizepicks") and "vq=Vitality" in out["url"]
    assert out["junk"] == {"bk": "all", "r": "board", "p": "kills", "sc": "12", "sd": "both", "s": "g", "b": 0, "f": 0, "q": "x" * 40, "g": "", "c": "", "k": ["gap"]}
    assert [x["n"] for x in out["stored"]] == ["PP HS Unders"] and out["stored"][0]["v"] == out["v"]
    assert [x["n"] for x in out["stored2"]] == ["PP HS Unders again"]
    assert out["name"].startswith("PrizePicks · Headshots · Map 1 · Unders") and len(out["name"]) <= 40


# ------------------------------------------------------------------ 7. auto-refresh, marks since the last look, locks badge, started rows
@needs_node
def test_auto_refresh_is_jittered_and_paused_when_hidden(tmp_path):
    out = page(tmp_path, r"""
      const delays = [], calls = []; setTimeout = (f, ms) => { delays.push(ms); return 0; }; clearTimeout = () => {};
      loadBoard = async (force, quiet) => { calls.push([force, quiet]); };
      MODE = "board"; bbook = "all"; $("#board").hidden = false;
      for (let i = 0; i < 200; i++) autoSchedule();
      const r = {min: Math.min(...delays), max: Math.max(...delays), spread: new Set(delays.map(x => Math.round(x / 1000))).size};
      autoTick(); r.visible = calls.length;
      document.visibilityState = "hidden"; autoTick(); r.hidden = calls.length;
      document.visibilityState = "visible"; bbook = "moneylines"; autoTick(); r.ml = calls.length;
      bbook = "all"; MODE = "one"; autoTick(); r.other = calls.length; r.args = calls[0];
      return r;""", {"rows": []}, sync=False)
    assert out["min"] >= 60000 and out["max"] <= 90000 and out["spread"] > 10     # never faster than 60 s, spread out per member
    assert (out["visible"], out["hidden"], out["ml"], out["other"]) == (1, 1, 1, 1)   # only a visible Board refreshes
    assert out["args"] == [True, True]                                             # quiet: the list stays as it is meanwhile


@needs_node
def test_marks_since_the_last_look_lock_badge_and_started_rows_drop(tmp_path):
    rows = [_row(1), _row(2, line=28.5), _row(3, model_grade="A-", grade="A-", units=1.5, p=0.69), _row(4),
            _row(5), _row(6, start=(NOW - timedelta(minutes=1)).isoformat()),
            _row(7, line=27.5, open_line=26.5)]
    out = page(tmp_path, r"""
      BK.underdog.rows.find(x => x.id === "ud:5").start = new Date(Date.now() + 750000).toISOString();   // 12.5 min from now
      seenSave(["underdog"]); const snap = JSON.parse(localStorage.getItem("cs2s_seen"));
      const base = JSON.parse(JSON.stringify(snap)), k = r => markKey(boardRows.find(x => x.id === r));
      delete base.rows[k("ud:1")]; base.rows[k("ud:2")][0] = 27.5; base.rows[k("ud:3")][1] = "B"; base.rows[k("ud:7")][0] = 26.5;
      const m = id => sinceMark(boardRows.find(x => x.id === id), base);
      const r = {n: Object.keys(snap.rows).length, new: m("ud:1"), line: m("ud:2"), grade: m("ud:3"), same: m("ud:4"),
                 none: sinceMark(boardRows[0], null), otherBook: sinceMark(Object.assign({}, boardRows[3], {book: "prizepicks"}), base),
                 lock: lockChip(boardRows.find(x => x.id === "ud:5")), nolock: lockChip(boardRows[0])};
      $("#bbets").checked = false; drawBoard(); r.html = $("#boardout").innerHTML; r.count = $("#bcount").textContent;
      return r;""", {"rows": rows})
    assert out["n"] == 7
    assert out["new"] == {"kind": "new"} and out["line"] == {"kind": "line", "from": 27.5, "up": True} and out["grade"] == {"kind": "grade", "from": "B"}
    assert out["same"] is None and out["none"] is None and out["otherBook"] is None    # no baseline for a platform not loaded last time
    assert "locks in 13m" in out["lock"] and out["nolock"] == ""
    assert "data-bl=\"p6|" not in out["html"] and out["count"] == "6 of 6 lines"     # a started match drops off


# ------------------------------------------------------------------ 11. watchlist + in-tab alerts
@needs_node
def test_watchlist_star_filter_and_alerts_on_post_move_and_grade_change(tmp_path):
    rows = [_row(1, nick="ZywOo", player="ZywOo"), _row(2, nick="ropz", player="ropz"), _row(3)]
    out = page(tmp_path, r"""
      const msgs = []; toast = (m, ms) => msgs.push([m, ms]);
      const r = {on: toggleWatch("ZywOo")}; toggleWatch("ropz"); r.off = toggleWatch("ropz"); r.list = watchList();
      $("#bbets").checked = false; bquick.watch = true; drawBoard(); r.html = $("#boardout").innerHTML; bquick.watch = false;
      const prev = BK.underdog.rows.map(x => Object.assign({}, x));
      const cur = (over) => { BK.underdog.rows = prev.map(x => Object.assign({}, x, x.nick === "ZywOo" ? over : {})); };
      msgs.length = 0; cur({line: 28.5}); r.moved = watchAlerts({underdog: prev});
      cur({model_grade: "A-"}); r.grade = watchAlerts({underdog: prev});
      BK.underdog.rows = prev.slice(); r.posted = watchAlerts({underdog: prev.filter(x => x.nick !== "ZywOo")});
      r.first = watchAlerts({underdog: null}); r.quiet = (BK.underdog.rows = prev.map(x => Object.assign({}, x, {line: 30.5})), watchAlerts({underdog: prev}).filter(m => !/ZywOo/.test(m)));
      r.toasts = msgs; return r;""", {"rows": rows})
    assert out["on"] is True and out["off"] is False and out["list"] == ["zywoo"]
    assert out["html"].count('class="brow2 crow"') == 1 and 'class="bstar on"' in out["html"] and "★" in out["html"]
    assert out["moved"] == ["★ ZywOo kills on Underdog: line moved 27.5 → 28.5"]
    assert out["grade"] == ["★ ZywOo kills on Underdog: grade B → A-"]
    assert out["posted"] == ["★ ZywOo kills on Underdog: line posted at 27.5 – Over 58.0%"]
    assert out["first"] == [] and out["quiet"] == []                    # nothing on the first load; never a player not starred
    assert all(ms == 8000 for _, ms in out["toasts"])


# ------------------------------------------------------------------ 12. previous / next in the card
@needs_node
def test_previous_next_steps_the_board_order_and_requests_only_after_a_dwell(tmp_path):
    rows = [_row(i, p=0.70 - i / 100) for i in range(1, 6)]
    out = page(tmp_path, r"""
      const timers = [], calls = []; setTimeout = (f, ms) => { timers.push([f, ms]); return timers.length; }; clearTimeout = () => {};
      $("#bbets").checked = false; bview = "all"; drawBoard();
      const r = {order: NAV.order.map(k => k.split("|")[0])};
      const realGrade = gradeNow; gradeNow = (...a) => { calls.push(a); NAV.i = a[7] != null ? a[7] : -1; };
      $("#cardpop").hidden = false; NAV.i = 0;
      navStep(1); navStep(1); navStep(1); r.i = NAV.i; r.callsBefore = calls.length; r.head = $("#out").innerHTML;
      const dwell = timers.filter(t => t[1] === 600); r.dwells = dwell.length;
      dwell.slice(0, -1).forEach(t => t[0]()); r.staleFired = calls.length;          // a line already left: no request
      dwell[dwell.length - 1][0](); r.call = calls[calls.length - 1]; r.inst = instant && instant.key;
      navStep(-5); r.clamped = NAV.i;
      gradeNow = realGrade; realGrade("x", "20.5", "kills", "standard", "12", false, null); r.other = NAV.i;
      const s0 = REQ.seq; REQ.seq++; r.seqMoved = REQ.seq === s0 + 1;
      return r;""", {"rows": rows})
    assert out["order"] == ["p1", "p2", "p3", "p4", "p5"]
    assert out["i"] == 3 and out["callsBefore"] == 0 and "Over 27.5" in out["head"]   # steps draw the row's headline, no request
    assert out["dwells"] == 3 and out["staleFired"] == 0
    c = out["call"]
    assert c[:6] == ["p4", "27.5", "kills", "standard", "12", True] and c[7] == 3 and out["inst"] == "p4|27.5|kills|standard|12"
    assert out["clamped"] == 3                                          # past the first line: stays put
    assert out["other"] == -1                                           # a card opened any other way has no previous / next


@needs_node
def test_an_answer_for_a_line_already_left_is_never_drawn(tmp_path):
    out = page(tmp_path, r"""
      let resolve; fetch = () => new Promise(res => { resolve = res; });
      $("#player").value = "p1"; $("#line").value = "27.5"; $("#cardpop").hidden = false;
      const p = $("#f").onsubmit({preventDefault() {}});
      $("#out").innerHTML = "NEXT LINE"; REQ.seq++;                   // the member stepped on meanwhile
      resolve({ok: true, status: 200, json: async () => ({grade: {line: 27.5}, verdict: {}, player_block: {player: {nick: "p1"}}})});
      await p; return $("#out").innerHTML;""", {"rows": []}, board=False, sync=False)
    assert out == "NEXT LINE"
