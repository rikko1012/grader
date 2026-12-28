"""cw-1204 on the member hub: a held NFL quote whose estimate Sports marked unsupported (q.x.wh) shows no chance anywhere a
member reads it - the record, the index entry (tracking / receipts), the os-3 'Model: x%' label and the card ladder - while
the read revision (computed from the forecast) and every unmarked quote stay byte-identical. SCOUT_CHANCE_WITHHOLD=0 rolls
the hub side back. Live case: Shedeur Sanders pass_yds PrizePicks 202.5, Under 86.1%, proj 115.9 (2026-12-03 board)."""
import json
from datetime import datetime, timezone

import pytest

import workspace_sports as ws

UE = {"b": "unsupported", "t": "Held: the model rates this player outside the range it was tested on", "v": "ue-1204"}
ROLE = {"b": "role_low", "t": "Held: the line is more than double the projection", "v": "rg-1203"}


@pytest.fixture(autouse=True)
def _flag(monkeypatch):
    monkeypatch.delenv("SCOUT_CHANCE_WITHHOLD", raising=False)


def _rec(x, o=(1, 1), lg="nfl"):
    q = {"p": "prizepicks", "r": "offer:prizepicks:1", "l": 202.5, "o": list(o), "f": "f1", "g": 1, "x": dict(x)}
    m = {"k": "ev|pl|pass_yds|full_game", "e": "ev", "pid": "nfl:player:espn:4432762", "n": "Shedeur Sanders",
         "st": "pass_yds", "mk": None}
    doc = {"fc": {"f1": {"m": "sm-1", "po": 0.139206, "pu": 0.860794, "pp": 0.0, "mu": 115.88414}},
           "events": {"ev": {"start_utc": "2099-12-06T18:00:00Z"}}}
    return ws.record_of(lg, doc, m, q, {})


def _pcts(o):
    """Every number in (0, 1) under a chance-like key anywhere in the structure."""
    out = []
    if isinstance(o, dict):
        for k, v in o.items():
            if k in ("p_side", "p_over", "p_under", "p_push", "po", "pu", "pp", "model_p") and isinstance(v, float):
                out.append((k, v))
            out += _pcts(v)
    elif isinstance(o, list):
        for v in o:
            out += _pcts(v)
    return out


def test_marked_hold_carries_no_chance():
    rec, x = _rec(dict(UE, wh="cw-1204"))
    s = rec["scout"]
    assert s["side"] is None and s["grade"] is None and s["units"] is None
    assert s["chance_withheld"] is True and s["hold"]["short"] == "Outside tested range"
    assert s["hold"]["reason"] == UE["t"] and s["projection"] == 115.88414          # the projection stays
    assert _pcts(rec) == [] and x["po"] is None and x["pu"] is None and x["pp"] is None and x["wh"] == 1
    assert "offer_fact" not in s and "shown" not in s


def test_os3_model_label_is_not_built_from_a_withheld_chance():
    """Only Over offered while the model favours Under: unmarked, os-3 prints 'Model: Under 86.1%'; marked (combined-1204
    fix 1a: withheld AFTER os-3), the same os-3 fact stays - 'Only Over offered', not actionable - with no chance in it."""
    plain, _ = _rec(ROLE, o=(1, 0))
    assert "86.1%" in plain["scout"]["offer_fact"]["label"]
    rec, _ = _rec(dict(ROLE, wh="cw-1204"), o=(1, 0))
    f = rec["scout"]["offer_fact"]
    assert f["kind"] == "model_side_not_offered" and f["actionable"] is False and f["text"] == "Only Over offered"
    assert f["label"] == "Model: Under · only Over offered" and "model_p" not in f and _pcts(rec) == []


_PCT = __import__("re").compile(r"\d\s*%")


@pytest.mark.parametrize("o", [(1, 0), (0, 1)])
@pytest.mark.parametrize("hold", [UE, ROLE])
def test_held_one_sided_line_keeps_its_os3_fact_and_prints_no_chance(monkeypatch, o, hold):
    """combined-1204 fix 1a: withholding never changes what os-3 decides (kind / actionable / 'Only X offered', alert
    eligibility) - only removes the chance from it: no model_p, no percent in the label, validation.detail or anywhere in scout."""
    import workspace_alerts
    on, _ = _rec(dict(hold, wh="cw-1204"), o=o)
    monkeypatch.setenv("SCOUT_CHANCE_WITHHOLD", "0")
    off, _ = _rec(dict(hold, wh="cw-1204"), o=o)
    fon, foff = on["scout"].get("offer_fact"), off["scout"].get("offer_fact")
    assert workspace_alerts.actionable(on) == workspace_alerts.actionable(off)
    assert not _PCT.search(json.dumps(on["scout"], ensure_ascii=False)) and _pcts(on) == []
    assert on["scout"]["hold"]["reason"] == hold["t"]            # the hold reason stays visible
    if o == (0, 1):                                           # Under only, model Under: no fact either way
        assert fon is None and foff is None
        return
    assert foff["kind"] == "model_side_not_offered" and "%" in foff["label"]   # flag off: Over only, model Under 86.1%
    assert (fon["kind"], fon["actionable"], fon["text"]) == (foff["kind"], foff["actionable"], foff["text"]) == (
        "model_side_not_offered", False, "Only Over offered")
    assert "model_p" not in fon and on["scout"]["validation"]["detail"].startswith(fon["label"])


def test_withhold_runs_after_os3_in_record_of():
    """The order itself (a sided held record whose model favours the unlisted side read one_sided / actionable when the
    chances were cleared first): os-3 classifies, then withhold_record scrubs."""
    import inspect
    src = inspect.getsource(ws.record_of)
    assert src.index("offer_sides.apply(rec)") < src.index("withhold_record(rec)")


def _sided(side="over", o=(1, 0), po=0.42, pu=0.58, shown=None):
    rec = {"offer": {"over": {"offered": bool(o[0])}, "under": {"offered": bool(o[1])}, "platform": "draftkings"},
           "market": {"line_type": "standard"},
           "scout": {"side": side, "p_side": po if side == "over" else pu, "p_over": po, "p_under": pu, "p_push": 0.0,
                     "units": None, "stake_reason": None, "validation": {"kind": "research", "detail": "x"}}}
    if shown:
        rec["scout"]["shown"] = shown
    return rec


def test_withhold_after_os3_keeps_a_sided_line_non_actionable_and_scrubs_every_chance():
    """The integration repro (side Over offered only, model Under 58%): os-3 says model_side_not_offered / not actionable;
    withholding afterwards keeps that and leaves no chance (also on a pb-2 excl_push record and a side_not_offered fact)."""
    import offer_sides
    for rec in (_sided(), _sided(shown={"basis": "excl_push", "p_over": 0.43, "p_under": 0.57, "p_push": 0.02, "p_side": 0.43})):
        offer_sides.apply(rec)
        assert rec["scout"]["offer_fact"]["kind"] == "model_side_not_offered" and "%" in rec["scout"]["offer_fact"]["label"]
        ws.withhold_record(rec)
        f = rec["scout"]["offer_fact"]
        assert f["kind"] == "model_side_not_offered" and f["actionable"] is False and "model_p" not in f
        assert f["label"] == "Model: Under · only Over offered" and rec["scout"]["validation"]["detail"].startswith(f["label"])
        assert not _PCT.search(json.dumps(rec["scout"])) and _pcts(rec) == [] and "shown" not in rec["scout"]
    rec = _sided(side="under", o=(1, 0))
    offer_sides.apply(rec)
    assert rec["scout"]["offer_fact"]["kind"] == "side_not_offered" and rec["scout"]["offer_fact"]["model_p"] == 0.58
    ws.withhold_record(rec)
    assert rec["scout"]["offer_fact"]["text"] == "Under not offered" and "model_p" not in rec["scout"]["offer_fact"]


def test_withhold_replaces_a_payout_cover_stake_text_that_names_the_chance(monkeypatch):
    import offer_sides
    monkeypatch.setenv("SCOUT_ONESIDED_STAKE_RULE", "1")
    rec = _sided(side="under", o=(0, 1), po=0.45, pu=0.55)
    rec["offer"]["under"]["price"] = 1.5                          # break-even 66.7% > 55%: no stake, the text names 55.0%
    offer_sides.apply(rec)
    assert "55.0%" in rec["scout"]["offer_fact"]["stake"] and rec["scout"]["stake_reason"] == rec["scout"]["offer_fact"]["stake"]
    ws.withhold_record(rec)
    assert rec["scout"]["offer_fact"]["stake"] == ws.WITHHELD_STAKE == rec["scout"]["stake_reason"]
    assert rec["scout"]["offer_fact"]["actionable"] is True and not _PCT.search(json.dumps(rec["scout"]))


def test_read_rev_and_unmarked_quotes_are_unchanged():
    a, xa = _rec(ROLE)
    b, xb = _rec(dict(ROLE, wh="cw-1204"))
    assert a["scout"]["read_rev"] == b["scout"]["read_rev"]             # tracked picks see no 'read changed'
    assert a["scout"]["p_under"] == 0.860794 and "chance_withheld" not in a["scout"] and "wh" not in xa


def test_rollback_reads_the_marker_as_absent(monkeypatch):
    monkeypatch.setenv("SCOUT_CHANCE_WITHHOLD", "0")
    a, xa = _rec(ROLE)
    b, xb = _rec(dict(ROLE, wh="cw-1204"))
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True) and xa == xb


def test_a_shown_side_is_never_withheld():
    """The marker only acts on a held quote (Sports stamps it on holds only; a stray one on a side is ignored)."""
    rec, x = _rec({"v": "cf-2", "ln": "under", "gr": "Lean", "wh": "cw-1204"})
    assert rec["scout"]["side"] == "under" and rec["scout"]["p_side"] == 0.860794 and x["po"] == 0.139206


def test_tracking_a_withheld_line_is_refused_without_printing_a_chance(monkeypatch):
    rec, x = _rec(dict(UE, wh="cw-1204"))
    x["rec"] = json.dumps(rec)
    now = datetime(2026, 12, 4, 0, 0, tzinfo=timezone.utc)
    snap = {"index": {("prizepicks", x["rid"]): x}, "feeds": {"prizepicks": {"state": "ok"}}, "at": now.timestamp()}
    monkeypatch.setattr(ws, "snapshot", lambda srv, lg: snap)
    leg = {"book": "prizepicks", "row_id": x["rid"], "side": "under", "line": 202.5, "rev": x["rev"],
           "read_rev": x["read_rev"], "shown_p": 0.860794}
    res = ws.check_leg(None, leg, "nfl", now)
    assert res["ok"] is False
    texts = " ".join(p.get("text") or p.get("message") or json.dumps(p) for p in res["problems"])
    assert "cannot be tracked" in texts and "%" not in texts
    assert res["current"]["p_side"] is None and res["_ev"]["p"] is None


# ------------------------------------------------------------------------ card ladders (review 2026-12-04, line_doc)
LADDER = [{"line": ln, "p_over": po, "p_under": round(1 - po, 6), "p_push": 0.0, "stored": ln == 174.5}
          for ln, po in ((174.5, 0.229), (199.5, 0.123), (202.5, 0.139), (207.5, 0.11))]


def _card(monkeypatch, wh_lines, opened=("polymarket", "pm-1745"), opened_wh=False):
    """A stubbed hub snapshot: one prop with records at 174.5 (Polymarket, unheld) and 199.5 / 202.5 / 207.5; `wh_lines`
    carry the withholding mark in the index. The cached player file holds ONE forecast ladder (the 174.5 forecast's)."""
    def ix(book, rid, line, wh):
        rec = {"player": {"opponent": "DAL"}, "history": {"l10": None}, "market_chance": None,
               "offer": {"platform_label": book, "over": {}, "under": {}, "seen_at": "2026-12-03T23:38:00Z"},
               "scout": {"p_side": None, "grade": None}, "key": f"k-{rid}"}
        return dict({"rec": json.dumps(rec), "st": "pass_yds", "scope": "full_game", "pid": "nfl:player:espn:4432762",
                     "l": line, "e": "ev", "pkey": "pk", "fid": "f1745", "books": ([], []), "at": None, "model": "sm-1",
                     "lean": None}, **({"wh": 1} if wh else
                                       # sweep-1212: an unheld record prints its own chance (the rung at its line = the board)
                                       {"po": r["p_over"], "pu": r["p_under"], "pp": 0.0} if (r := next((r for r in LADDER if r["line"] == line), None)) else {}))
    recs = {("polymarket", "pm-1745"): ix("polymarket", "pm-1745", 174.5, opened_wh),
            ("polymarket", "pm-1995"): ix("polymarket", "pm-1995", 199.5, 199.5 in wh_lines),
            ("prizepicks", "pp-2025"): ix("prizepicks", "pp-2025", 202.5, 202.5 in wh_lines),
            ("betrivers", "br-2075"): ix("betrivers", "br-2075", 207.5, 207.5 in wh_lines)}
    monkeypatch.setitem(ws._SNAP, "nfl", {"index": recs, "props": {("ev", "pk", "pass_yds", "full_game"): list(recs)}})
    player = {"markets": [], "forecasts": {"f1745": {"line": 174.5}},
              "details": {"f1745": {"bins": [[100, 10, 0.2]], "ladder": [dict(r) for r in LADDER]}}}
    monkeypatch.setattr(ws, "_player", lambda srv, lg, pid, path: None if path.endswith("history") else player)
    st, doc = ws.line_doc(object(), "nfl", *opened)
    assert st == 200
    return doc


def test_sibling_card_ladder_drops_withheld_rungs(monkeypatch):
    doc = _card(monkeypatch, {199.5, 202.5, 207.5})
    det = doc["sports_card"]["detail"]
    assert [r["line"] for r in det["ladder"]] == [174.5]                 # only the unheld line's own rung is printed
    assert det["bins"] == [[100, 10, 0.2]]                               # the chart of an unheld line stays


def test_sibling_card_ladder_unchanged_without_marks_or_switch(monkeypatch):
    doc = _card(monkeypatch, set())
    assert doc["sports_card"]["detail"]["ladder"] == LADDER             # nothing withheld: byte-identical ladder
    # the index carries wh only when the hub switch is on (record_of); with no mark nothing is dropped
    doc = _card(monkeypatch, {202.5})
    assert [r["line"] for r in doc["sports_card"]["detail"]["ladder"]] == [174.5, 199.5, 207.5]


def test_opened_withheld_line_card_has_no_ladder_or_chart(monkeypatch):
    doc = _card(monkeypatch, {202.5}, opened=("prizepicks", "pp-2025"))
    assert doc["sports_card"]["detail"] == {"bins": [], "ladder": [], "ladder_withheld": "cw-1204"}
    doc = _card(monkeypatch, set(), opened=("polymarket", "pm-1745"), opened_wh=True)
    assert doc["sports_card"]["detail"] == {"bins": [], "ladder": [], "ladder_withheld": "cw-1204"}


# --------------------------------------------------------------------------- guide / Genie text (review 2026-12-04)
def test_genie_never_says_no_chance_was_saved_on_a_withheld_line():
    import workspace_genie as g
    rec, _ = _rec(dict(UE, wh="cw-1204"))
    out = g._say("chance", {"record": rec}, "under", "what is the chance")
    assert out[0] == "Grader shows no chance on this line." and not any("No chance was saved" in s for s in out)
    assert not any("%" in s for s in out)
    plain, _ = _rec(ROLE)
    assert g._say("chance", {"record": plain}, "under", "chance")[0].startswith("The saved chance for Under 202.5 is 86.1%")


def test_hub_guide_branches_on_chance_withheld():
    src = open(ws.__file__.replace("workspace_sports.py", "web/upgrade-hub.js"), encoding="utf-8").read()
    assert "${s.chance_withheld?'Grader shows no chance on this line.':chance==null?'No probability was saved" in src
    src = open(ws.__file__.replace("workspace_sports.py", "web/upgrade.js"), encoding="utf-8").read()
    assert "${s.chance_withheld?'Grader shows no chance on this line.':printedChanceOf(rec,side)==null?" in src


def test_genie_chance_answer_names_the_hold_reason_with_one_period():
    """combined-1204 fix 1b: NFL / NBA hold reasons already end in '.' - the Genie printed '..' on 406 withheld rows."""
    import workspace_genie as g
    for t in ("Held: the line is more than double the projection.", "Held: the line is more than double the projection"):
        rec, _ = _rec(dict(ROLE, t=t, wh="cw-1204"))
        out = g._say("chance", {"record": rec}, "under", "what is the chance")
        assert out == ["Grader shows no chance on this line.", "Held: the line is more than double the projection."]
        assert not any(".." in s for s in out)


def test_held_card_guides_print_the_hold_reason_not_a_hedge():
    """combined-1204 fix 1b (owner: no hedge / status labels on member pages): the card guide of a held line prints its hold
    reason (one period) where it printed 'This is a research estimate; the validation gate has not released official grades.'
    (upgrade.js) and 'This line has no published grade.' (upgrade-hub.js)."""
    web = ws.__file__.replace("workspace_sports.py", "web/")
    up = open(web + "upgrade.js", encoding="utf-8").read()
    hub = open(web + "upgrade-hub.js", encoding="utf-8").read()
    for src in (up, hub):
        assert "validation gate has not released" not in src and "This line has no published grade" not in src
        assert "research estimate; the" not in src
    assert r"${s.hold&&s.hold.reason?esc(String(s.hold.reason).replace(/[.\s]+$/,''))+'.':''}" in up
    assert r"${s.hold&&s.hold.reason?' '+esc(String(s.hold.reason).replace(/[.\s]+$/,''))+'.':''}" in hub
    # a withheld os-3 row prints no chance node at all (pct(null) printed a dash beside "Model: Under")
    assert "${s.chance_withheld||!num(nfP(r))?'':`<span>${pct(nfP(r))}</span>`}" in hub
    assert "${s.chance_withheld||!num(nfP(r))?'':` <b>${pct(nfP(r))}</b>`}" in hub
    assert "${s.chance_withheld||!num(nfP(q))?'':`<b class=\"h-ld-p\">${pct(nfP(q))}</b>`}" in hub


# ------------------------------------------------------------------- receipts (combined-1204 fix 1c, owner correction 2)
def test_receipt_of_a_now_held_line_keeps_its_stored_chance_labelled_model_estimate_when_tracked(tmp_path):
    """Withholding applies to current recommendations only. A pick tracked while the line printed 86.1% keeps that stored
    chance on My Picks, labelled 'Model estimate when tracked', after the line is held; the live row prints no chance."""
    import sqlite3
    import workspace_store
    live, x = _rec(dict(UE, wh="cw-1204"))
    assert _pcts(live) == [] and x["po"] is None and x["pu"] is None          # the current row: no chance
    path = str(tmp_path / "picks.db")
    st = workspace_store.Store(path, start=False)
    con = sqlite3.connect(path)
    con.execute("INSERT INTO slips(slip_id,member,tracked_at,platform,entry_type,sports,legs,scratch) VALUES(?,?,?,?,?,?,?,?)",
                ("s1", "m", "2026-12-03T12:00:00Z", "prizepicks", "power", json.dumps(["nfl"]), 1, 0))
    payload = {"player": "Shedeur Sanders", "displayed_p": 0.860794, "grade": None, "scout_side": "under"}
    con.execute("INSERT INTO receipts(receipt_id,member,slip_id,leg_no,tracked_at,sport,platform,row_id,offer_rev,side,line,line_type,"
                "pick_id,forecast_id,match_slug,match_key,nick,prop,scope,scratch,payload,settle_key) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("rc1", "m", "s1", 1, "2026-12-03T12:00:00Z", "nfl", "prizepicks", x["rid"], x["rev"], "under", 202.5, "standard",
                 None, "f1", "ev", "ev", "shedeur", "pass_yds", "full_game", 0, json.dumps(payload), "sk"))
    con.commit()
    con.close()
    try:
        doc = st.mine("m")
    finally:
        st.close()
    (r,) = doc["receipts"]
    assert r["displayed_p"] == 0.860794 and r["chance_label"] == "Model estimate when tracked"
    assert r["timeline"][0]["text"] == "Tracked Under 202.5 · Model estimate when tracked 86.1%"


def test_receipt_renderers_label_the_stored_chance_and_never_read_the_withhold():
    """Every receipt renderer prints the stored displayed_p under 'Model estimate when tracked'; the receipt view never reads the
    live board or any withhold marker (so a later hold cannot blank or hide a receipt's chance)."""
    root = ws.__file__.replace("workspace_sports.py", "")
    src = {f: open(root + f, encoding="utf-8").read() for f in (
        "web/upgrade.js", "web/workspace.js", "web/v3/picks.js", "web/sports/picks.js", "workspace_store.py")}
    assert '[r.chance_label || "Model estimate when tracked", r.displayed_p == null' in src["web/upgrade.js"]
    assert '[r.chance_label || "Model estimate when tracked", r.displayed_p == null' in src["web/workspace.js"]
    assert "(m.chance_label || 'Model estimate when tracked') + ' ' + (num(m.displayed_p)" in src["web/v3/picks.js"]
    assert "<dt>Model estimate when tracked</dt><dd>" in src["web/sports/picks.js"]
    for f, s in src.items():
        assert "Chance you saw" not in s and "<dt>Chance shown</dt>" not in s, f
    store = src["workspace_store.py"]
    assert "chance_withheld" not in store and "workspace_sports" not in store and "withhold" not in store.replace(
        "Withholding (cw-1204 / ecw-1) applies to CURRENT recommendations only", "")
    # a draft (untracked) leg is a current surface: its line held since prints no chance (upgrade.js legPrinted)
    assert "if (r && r.event.id === l.event_id && r.scout && r.scout.chance_withheld) return null;" in src["web/upgrade.js"]
    js = src["web/upgrade.js"]
    assert "against || legWithheld(l) ? esc(label) : `${esc(label)} ${pct(legPrinted(l))}`" in js
    # The separate personal display requires an exact, current 0U record and no hold.
    assert "current.shown.p === info.row.scout.p_side && personalSide(info.row)" in js
    assert "s.units===0&&s.no_stake==='model_zero'&&!s.hold&&!s.grade&&!s.chance_withheld" in js


LEG_JS = r"""
const fs = require("fs");
const up = fs.readFileSync(process.argv[2], "utf8").replace(/\r\n/g, "\n");
function block(src, start, end) { const i = src.indexOf(start); if (i < 0) throw new Error("no " + start); const j = src.indexOf(end, i); return src.slice(i, j + end.length); }
const pct = p => (typeof p !== "number" ? "--" : (p * 100).toFixed(1) + "%"), isNum = v => typeof v === "number" && Number.isFinite(v);
const helpers = [block(up, "  const chanceOf = (rec, side) =>", ";\n"), block(up, "  const shownBasis = (rec) =>", "};\n"),
                 block(up, "  const printedChanceOf = (rec, side) =>", "};\n"), block(up, "  function legWithheld(l) {", "\n  }\n"),
                 block(up, "  function layerShown(l) {", "\n  }\n"), block(up, "  function legPrinted(l) {", "\n  }\n")].join("");
const rec = (wh) => ({event: {id: "ev"}, scout: wh ? {p_over: null, p_under: null, chance_withheld: true} : {p_over: 0.14, p_under: 0.86}});
const leg = {sport: "nfl", book: "prizepicks", row_id: "r", event_id: "ev", side: "under", shown_p: 0.86};
const run = (r) => new Function("pct", "isNum", "R", "offerKey", helpers + "\nreturn {legPrinted, legWithheld};")(
  pct, isNum, {boards: r ? {nfl: {recs: new Map([["k", r]])}} : {}}, () => "k");
const a = run(rec(true)), b = run(rec(false)), c = run(null);
console.log(JSON.stringify({held: a.legPrinted(leg), heldFlag: a.legWithheld(leg), live: b.legPrinted(leg), liveFlag: b.legWithheld(leg),
                            gone: c.legPrinted(leg), goneFlag: c.legWithheld(leg)}));
"""


def test_draft_leg_on_a_now_held_line_prints_no_saved_chance(tmp_path):
    """A draft (untracked) slip leg is a current surface: once its live record withholds the chance, the tray prints none
    (not the chance saved when it was added); an unheld line or a leg with no live record keeps today's reading."""
    import shutil
    import subprocess
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    js = tmp_path / "leg.js"
    js.write_text(LEG_JS, encoding="utf-8")
    res = subprocess.run(["node", str(js), ws.__file__.replace("workspace_sports.py", "web/upgrade.js")],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out == {"held": None, "heldFlag": True, "live": 0.86, "liveFlag": False, "gone": 0.86, "goneFlag": False}
