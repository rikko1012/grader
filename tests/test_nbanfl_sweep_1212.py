"""sweep-1212 (production bug sweep of f08a9ae3, NBA / NFL member surfaces). Every name / number is a TEST FIXTURE shaped on
the live cases.
  1  NBA card vs board: the card's forecast ladder printed the RAW forecast chance at the row's own line (Miles Bridges rebounds
     6.5 BetRivers: board Under 54.6% C, card ladder Under 63.8% with the raw band code gp_band:A). The rung at the row's own
     line now prints the board's own chance; a calibrated board chance (cal-mi-1 on the quote) lists no other line (the
     calibration reads each quote); the raw band codes leave the card doc. NFL (no cal-mi on the quote) keeps every rung.
  2  NFL duplicate row: two PrizePicks feed offers of one line (Kyle Pitts Sr. receptions 2.5) were two rows. One row per
     platform + record key + line type, the most recently seen kept (ties by feed offer id); a leg naming the dropped row
     still resolves (check_leg -> the kept row, offered as a swap); settlement reads the feed offer id, never the snapshot.
  3  "Research estimate" -> "Model estimate" (approved owner wording) on NBA / NFL rows; old receipts reworded where printed.
"""
import copy
import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

import workspace_sports as ws

ROOT = Path(__file__).resolve().parents[1]
PROP = ("nba:espn:401910095", "nba:player:espn:4066383", "rebounds", "full_game")
# the live Bridges ladder (raw sm-1 distribution reads) and the board's calibrated chance at 6.5
LADDER = [{"line": 4.5, "p_over": 0.637944, "p_under": 0.362056, "p_push": 0.0, "stored": False},
          {"line": 5.5, "p_over": 0.494221, "p_under": 0.505779, "p_push": 0.0, "stored": False},
          {"line": 6.5, "p_over": 0.3618326967874715, "p_under": 0.6381673032125285, "p_push": 0.0, "stored": True},
          {"line": 7.5, "p_over": 0.251463, "p_under": 0.748537, "p_push": 0.0, "stored": False}]
BINS = [[5, 1, 0.143724], [6, 1, 0.132388]]
REASONS = ["statistical_only", "deterministic_quadrature", "gp:history-validated", "gp_band:A"]
BOARD = {"p_over": 0.45383, "p_under": 0.54617, "p_push": 0.0}


def _ix(book, rid, line, cal, scout=None):
    sc = dict(BOARD if scout is None else scout, side="under", grade="C", p_side=(BOARD if scout is None else scout)["p_under"])
    rec = {"player": {"opponent": "MIN"}, "history": {"l10": None}, "market_chance": None, "key": f"k-{rid}",
           "offer": {"platform": book, "platform_label": book, "line": line, "over": {}, "under": {}, "seen_at": "2026-12-12T15:22:29Z",
                     "revision": f"d-{rid}"},
           "scout": sc}
    d = {"rec": json.dumps(rec), "st": PROP[2], "scope": PROP[3], "pid": PROP[1], "l": line, "e": PROP[0], "pkey": "pk", "fid": "f1",
         "books": ([], []), "at": None, "model": "sm-1", "lean": "under", "po": sc["p_over"], "pu": sc["p_under"], "pp": sc["p_push"],
         "rev": f"d-{rid}", "read_rev": f"r-{rid}"}
    if cal:
        d["cal"] = "cal-mi-1:063459c8445d6256"
    return d


def _snap(entries):
    idx = {(e[0], e[1]): _ix(*e) for e in entries}
    return {"index": idx, "props": {(PROP[0], "pk", PROP[2], PROP[3]): list(idx)}, "body": b"{}", "gen": 1}


@pytest.fixture
def player(monkeypatch):
    pl = {"markets": [], "forecasts": {"f1": {"line": 6.5, "mean": 5.84, "reasons": list(REASONS)}},
          "details": {"f1": {"bins": BINS, "ladder": copy.deepcopy(LADDER)}}}
    monkeypatch.setattr(ws, "_player", lambda srv, lg, pid, path: None if path.endswith("history") else pl)
    monkeypatch.delenv("SCOUT_CW_ALL_HELD", raising=False)
    return pl


def _card(monkeypatch, lg, entries, book, rid):
    monkeypatch.setitem(ws._SNAP, lg, _snap(entries))
    st, doc = ws.line_doc(object(), lg, book, rid)
    assert st == 200
    return doc


# ------------------------------------------------------------------------------------------------ 1 card ladder = board
def test_calibrated_card_prints_the_board_chance_at_its_line_and_no_raw_rung(monkeypatch, player):
    before = copy.deepcopy(player)
    doc = _card(monkeypatch, "nba", [("betrivers", "s-br", 6.5, True)], "betrivers", "s-br")
    det = doc["sports_card"]["detail"]
    # f08a9ae3: four raw rungs, 6.5 printed Under 63.8% while the board printed 54.6%
    assert det["ladder"] == [dict(LADDER[2], **BOARD)] and det["ladder_scope"] == "this_line"
    assert det["ladder"][0]["p_under"] == doc["record"]["scout"]["p_under"] == 0.54617
    assert det["bins"] == BINS                                         # the distribution chart is unchanged
    assert not any(str(c).startswith(("gp:", "gp_band:")) for c in doc["sports_card"]["forecast"]["reasons"])
    assert doc["sports_card"]["forecast"]["reasons"] == ["statistical_only", "deterministic_quadrature"]
    assert player == before                                            # the shared cached player file is never edited


def test_uncalibrated_card_keeps_every_rung_and_its_own_rung_is_the_board(monkeypatch, player):
    # NFL today: no cal-mi on the quote (no q.ca -> no x.cal), the board prints the forecast's own chance
    raw = {"p_over": LADDER[2]["p_over"], "p_under": LADDER[2]["p_under"], "p_push": 0.0}
    doc = _card(monkeypatch, "nfl", [("prizepicks", "s-pp", 6.5, False, raw)], "prizepicks", "s-pp")
    det = doc["sports_card"]["detail"]
    assert det["ladder"] == LADDER and "ladder_scope" not in det


def test_push_basis_record_prints_its_shown_chances_at_its_line(monkeypatch, player):
    # pb-2: an NBA whole line prints the chance excluding pushes (scout.shown); the rung at that line prints the same numbers
    player["details"]["f1"]["ladder"].append({"line": 7.0, "p_over": 0.2, "p_under": 0.68, "p_push": 0.12, "stored": False})
    shown = {"basis": "excl_push", "p_over": 0.2273, "p_under": 0.7727, "p_push": 0.12, "p_side": 0.7727}
    sc = {"p_over": 0.2, "p_under": 0.68, "p_push": 0.12, "shown": shown}
    doc = _card(monkeypatch, "nba", [("fanduel", "s-fd", 7.0, False, sc)], "fanduel", "s-fd")
    own = [r for r in doc["sports_card"]["detail"]["ladder"] if r["line"] == 7.0]
    assert own == [{"line": 7.0, "p_over": 0.2273, "p_under": 0.7727, "p_push": 0.12, "stored": False}]


def test_withheld_card_still_prints_no_ladder(monkeypatch, player):
    snap = _snap([("betrivers", "s-br", 6.5, True)])
    snap["index"][("betrivers", "s-br")].update(wh=1, hv="ue-1204", po=None, pu=None, pp=None)
    monkeypatch.setitem(ws._SNAP, "nba", snap)
    st, doc = ws.line_doc(object(), "nba", "betrivers", "s-br")
    assert st == 200 and doc["sports_card"]["detail"]["ladder"] == [] and doc["sports_card"]["detail"]["bins"] == []


CARDS = """
import {panels} from %s;
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const P = panels({esc, pct: v => v == null ? '–' : (v * 100).toFixed(1) + '%%', when: x => 'W(' + x + ')', sideWord: s => s});
const docs = JSON.parse(process.argv[2]);
console.log(JSON.stringify(docs.map(d => P.factors(
  {sport: 'nba', offer: {line: 6.5}, market: {stat_label: 'Rebounds'}, player: {}, scout: {}}, d))));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_hub_card_prints_the_board_chance_and_says_why_other_lines_are_not_listed(monkeypatch, player, tmp_path):
    cal = _card(monkeypatch, "nba", [("betrivers", "s-br", 6.5, True)], "betrivers", "s-br")
    raw = {"p_over": LADDER[2]["p_over"], "p_under": LADDER[2]["p_under"], "p_push": 0.0}
    unc = _card(monkeypatch, "nfl", [("prizepicks", "s-pp", 6.5, False, raw)], "prizepicks", "s-pp")
    js = tmp_path / "cards.mjs"
    js.write_text(CARDS % json.dumps((ROOT / "web" / "upgrade-cards.js").as_uri()), encoding="utf-8")
    docs = [{k: d[k] for k in ("record", "sports_card")} for d in (cal, unc)]
    out = subprocess.run(["node", str(js), json.dumps(docs)], capture_output=True, text=True, encoding="utf-8", check=True)
    hc, hu = json.loads(out.stdout)
    assert "At this line" in hc and "54.6%" in hc and "63.8%" not in hc and "At another line" not in hc
    assert "other lines are not listed" in hc and "one distribution" not in hc
    assert "At another line" in hu and "63.8%" in hu and "50.6%" in hu and "one distribution" in hu


# ------------------------------------------------------------------------------------------------ 2 one row per line
def _q(r, t, line=2.5, v="standard"):
    return {"r": f"offer:prizepicks:{r}", "p": "prizepicks", "l": line, "v": v, "o": [1, 1], "t": t, "g": 1}


def _head(quotes):
    return {"events": {"nfl:espn:401873110": {"start_utc": "2026-12-14T18:00:00Z"}},
            "markets": [{"k": "nfl:espn:401873110|nfl:player:espn:4360248|rec|full_game", "e": "nfl:espn:401873110",
                         "pid": "nfl:player:espn:4360248", "st": "rec", "n": "Kyle Pitts Sr.", "q": quotes}]}


def test_two_feed_offers_of_one_line_make_one_row_the_latest_seen():
    a, b = _q("9001", "2026-12-12T14:53:35Z"), _q("9002", "2026-12-12T14:58:00Z")
    for order in ([a, b], [b, a]):
        alias = {}
        cands, seen = ws._candidates(_head(order), None, alias)
        assert [c[2]["r"] for c in cands] == ["offer:prizepicks:9002"]          # f08a9ae3: both rows (the Pitts duplicate)
        assert alias == {("prizepicks", ws.row_id_of("prizepicks", a["r"])): ws.row_id_of("prizepicks", b["r"])}
        assert sum(seen.values()) == 1                                           # one standard line, not a "doubled" one


def test_tie_on_seen_at_keeps_one_row_whatever_the_feed_order():
    a, b = _q("9001", "2026-12-12T14:53:35Z"), _q("10007", "2026-12-12T14:53:35Z")
    kept = {ws._candidates(_head(o), None, {})[0][0][2]["r"] for o in ([a, b], [b, a])}
    assert kept == {"offer:prizepicks:10007"}                                    # the larger feed id (numeric by value)


def test_different_lines_or_line_types_stay_separate_rows():
    quotes = [_q("1", "2026-12-12T14:00:00Z"), _q("2", "2026-12-12T14:00:00Z", line=3.5),
              _q("3", "2026-12-12T14:00:00Z", v="goblin")]
    alias = {}
    cands, _ = ws._candidates(_head(quotes), None, alias)
    assert len(cands) == 3 and alias == {}


def test_three_copies_point_every_dropped_row_at_the_kept_one():
    qs = [_q("1", "2026-12-12T14:00:00Z"), _q("2", "2026-12-12T14:01:00Z"), _q("3", "2026-12-12T14:02:00Z")]
    alias = {}
    cands, _ = ws._candidates(_head(qs), None, alias)
    keep = ws.row_id_of("prizepicks", qs[2]["r"])
    assert [c[2]["r"] for c in cands] == [qs[2]["r"]] and set(alias.values()) == {keep} and len(alias) == 2


NOW = datetime(2026, 12, 13, tzinfo=timezone.utc)


def test_leg_naming_the_dropped_row_resolves_to_the_kept_row(monkeypatch):
    kept = {"r": "offer:prizepicks:9002", "p": "prizepicks", "l": 2.5, "o": [1, 1], "m": None, "g": 1, "fid": "f1", "po": 0.4, "pu": 0.6, "pp": 0.0,
            "lean": "under", "start": "2026-12-14T18:00:00Z", "started": False, "e": "nfl:espn:401873110", "name": "Kyle Pitts Sr.", "team": "ATL",
            "st": "rec", "scope": "full_game", "rev": "d-new", "read_rev": "r-1", "rid": "s-kept", "pkey": "pk", "variant": "standard", "mu": 2.1,
            "model": "sm-1", "at": None}
    snap = {"index": {("prizepicks", "s-kept"): kept}, "alias": {("prizepicks", "s-dropped"): "s-kept"},
            "feeds": {"prizepicks": {"state": "ok"}}, "at": NOW.timestamp(), "body": b"{}"}
    monkeypatch.setattr(ws, "snapshot", lambda srv, lg: snap)
    leg = {"book": "prizepicks", "row_id": "s-dropped", "side": "under", "line": 2.5, "rev": "d-old", "read_rev": "r-1", "shown_p": 0.6}
    res = ws.check_leg(object(), leg, "nfl", NOW)
    # f08a9ae3 would say "This line is no longer on the board." (gone); now: the kept row, offered as a swap
    assert res["current"]["row_id"] == "s-kept"
    assert [p["code"] for p in res["problems"]] == ["moved"] and res["problems"][0].get("swap") is True
    leg_gone = dict(leg, row_id="s-unknown")
    assert ws.check_leg(object(), leg_gone, "nfl", NOW)["problems"][0]["code"] == "gone"


def test_settle_identity_reads_the_feed_offer_id_not_the_board_row():
    # a receipt tracked on the dropped offer settles by its own feed offer id (settle_key / settle_ref), never via the snapshot
    x = {"r": "offer:prizepicks:9001", "p": "prizepicks", "l": 2.5, "m": None, "rid": "s-x", "rev": "d", "fid": "f1", "e": "nfl:espn:401873110",
         "pkey": "pk", "st": "rec", "scope": "full_game", "start": "2026-12-14T18:00:00Z", "model": "sm-1", "team": "ATL", "lean": "under",
         "po": 0.4, "pu": 0.6, "mu": 2.1, "at": None,
         "rec": json.dumps({"player": {"name": "K", "team": "ATL", "opponent": "TB"}, "event": {"label": "TB at ATL", "competition": "NFL"},
                            "market": {"stat_label": "Receptions", "period_label": "Full game"}, "offer": {"platform_label": "PrizePicks", "seen_at": None},
                            "scout": {"grade": "B", "hold": None}, "history": {"l10": None}})}
    f = ws.receipt_fields(x, {"side": "under"}, "nfl", None, {})
    assert f["settle_key"] == "nfl|prizepicks|9001|under|2.5" and f["settle_ref"]["offer_id"] == "9001"


# ------------------------------------------------------------------------------------------------ 3 wording
def test_nba_nfl_rows_say_model_estimate():
    import workspace_books as wb
    assert ws.HOLD_LABEL == "Model estimate" and wb.CAP_HOLD_LABEL == ws.HOLD_LABEL
    for f in ("web/upgrade.js", "web/workspace.js"):
        txt = (ROOT / f).read_text(encoding="utf-8")
        # the only "Research estimate" left is the comparison that rewords a receipt frozen before this release
        assert txt.count("Research estimate") == txt.count('r.hold === "Research estimate"'), f
