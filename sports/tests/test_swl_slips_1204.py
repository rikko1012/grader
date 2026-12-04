"""swl-1204 (owner 2026-12-04: "Remove unsupported percentages from held rows everywhere - board, cards, comparisons, alerts
and Auto-build - while preserving the original forecasts and historical records. Keep the line, available stats and a clear
hold reason visible.") - the classic Slip Studio / Auto-build and the alert paths.

Traced: the member slip pool already refuses a marked (cw-1204 / cw-1204b) leg, so Build never picks one and the joint chance /
payout / expected return of a batch never multiply a withheld chance in. The one leak was the Slip Studio DRAFT: a leg added
before its line was held keeps its chance in the member's browser (localStorage) and legRow printed it ("Grader chance 61.0%")
beside the refusal. The check answer now names such legs ("withheld"), refuses them even when the cached pool predates the mark,
and the page drops the saved chance. SPORTS_SLIP_WITHHELD_LEGS=0 rolls back. Every name / number here is a TEST FIXTURE."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from sports import grade_rules, snapshots, store, web
from sports.slips import builder, log, pool, validate
from sports.tests import slip_world as w

ROOT = Path(__file__).resolve().parents[2]
FLAGS = ("SPORTS_CHANCE_WITHHOLD", "SPORTS_CW_ALL_HELD", "SPORTS_SLIP_WITHHELD_LEGS")


@pytest.fixture(autouse=True)
def _flags(monkeypatch, tmp_path):
    for k in FLAGS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(grade_rules, "_WH", {})
    root = tmp_path / "snaps"
    (root / "nba").mkdir(parents=True)
    monkeypatch.setattr(snapshots, "snap_root", lambda: root)
    return root


@pytest.fixture
def con():
    c = store.connect()
    yield c
    c.close()


def _world(con):
    return w.world(con, [("g1", "H1", 1, "over", 0.62), ("g2", "H2", 2, "over", 0.61), ("g3", "H3", 3, "over", 0.60)])


def _mark(root, rid, wh="cw-1204b", b="cap"):
    grade_rules._WH.clear()
    snapshots.write_grade_marks(root / "nba", {"league": "nba"}, [{"quotes": [{"record_id": rid, "x": {"b": b, "wh": wh}}]}])


def _slip(p, pid_first):
    """A 2-pick slip built from the pool, the leg of `pid_first` first."""
    b = builder.build(p, {"sides": "both", "sizes": {2: 1}})
    s = b["slips"][0]
    legs = sorted(s["legs"], key=lambda l: not l["player_id"].endswith(":" + pid_first))
    assert legs[0]["player_id"].endswith(":" + pid_first)
    return {"platform": s["platform"], "league": "nba", "entry_type": s["entry_type"], "legs": legs,
            "payout_key": validate.payout_key(s["payout"]), "slip_id": s["slip_id"]}


# ------------------------------------------------------------------------------------------------ server: the check
def test_a_leg_held_since_it_was_added_is_named_and_never_carries_a_chance(con, _flags):
    legs = _world(con)
    p0 = pool.build(con, "nba", "underdog", now=w.NOW)
    slip = _slip(p0, "g1")
    assert validate.check(slip, p0, "copy", now=w.NOW)["ok"]                 # unmarked: main's answer, copyable
    _mark(_flags, legs["g1"][0])
    p1 = pool.build(con, "nba", "underdog", now=w.NOW)                       # the next pool refuses the leg (cw-1204b)
    r = validate.check(slip, p1, "copy", now=w.NOW)
    assert r["withheld"] == [0] and not r["ok"] and "copy_text" not in r
    assert r["current"][0] is None and r["current"][1] is not None          # the other leg keeps its current version
    assert r["joint"] is None and r["payout"] is None                        # no combined chance / payout includes it
    assert any(x["leg"] == 0 and "chance withheld on this held line" in x["text"] for x in r["problems"])
    assert "%" not in json.dumps([x["text"] for x in r["problems"]])


def test_a_pool_built_before_the_mark_still_refuses_the_leg(con, _flags):
    """The pool is cached (POOL_TTL / prebuilt); the mark can be newer. The check refuses the leg at once, so the copy text,
    the joint chance and the payout never include its chance (on main this slip was copyable with a joint chance)."""
    legs = _world(con)
    p0 = pool.build(con, "nba", "underdog", now=w.NOW)
    slip = _slip(p0, "g1")
    _mark(_flags, legs["g1"][0])
    r = validate.check(slip, p0, "copy", now=w.NOW)
    assert r["withheld"] == [0] and not r["ok"] and r["joint"] is None and r["payout"] is None
    assert r["current"][0] is None and "copy_text" not in r
    assert any(x["code"] == "policy" and x["leg"] == 0 for x in r["problems"])


def test_a_guard_refused_marked_leg_is_named_too(con, _flags):
    """The pool's reason is the guard's (av-1 'not playing') - the marker is keyed on the mark, not the reason text."""
    legs = _world(con)
    p0 = pool.build(con, "nba", "underdog", now=w.NOW)
    slip = _slip(p0, "g1")
    rid, f = legs["g1"]
    (_flags / "nba" / "sanity.json").write_text(json.dumps({"keys": [[rid, f.forecast_id, "av_out"]]}), encoding="utf-8")
    _mark(_flags, rid, b="av_out")
    p1 = pool.build(con, "nba", "underdog", now=w.NOW)
    st = pool.offer_state(p1, slip["legs"][0]["offer_id"])
    assert not st[3] and st[4].startswith("not playing")                     # refused by the guard, before the wh check
    r = validate.check(slip, p1, "load", now=w.NOW)
    assert r["withheld"] == [0] and r["current"][0] is None and r["joint"] is None


def test_rollbacks_and_unmarked_answers_are_unchanged(con, _flags, monkeypatch):
    legs = _world(con)
    p0 = pool.build(con, "nba", "underdog", now=w.NOW)
    slip = _slip(p0, "g1")
    on = validate.check(slip, p0, "copy", now=w.NOW)
    monkeypatch.setenv("SPORTS_SLIP_WITHHELD_LEGS", "0")
    off = validate.check(slip, p0, "copy", now=w.NOW)
    assert on == off and "withheld" not in on                                 # nothing marked: byte-identical answer
    _mark(_flags, legs["g1"][0])
    r = validate.check(slip, p0, "copy", now=w.NOW)                           # flag off: main's answer exactly
    assert "withheld" not in r and r["ok"] and r == off
    monkeypatch.delenv("SPORTS_SLIP_WITHHELD_LEGS")
    monkeypatch.setenv("SPORTS_CHANCE_WITHHOLD", "0")                         # the board stamps / honours no mark
    assert "withheld" not in validate.check(slip, p0, "copy", now=w.NOW)
    monkeypatch.delenv("SPORTS_CHANCE_WITHHOLD")
    monkeypatch.setenv("SPORTS_CW_ALL_HELD", "0")                             # a cw-1204b mark is not honoured ...
    assert "withheld" not in validate.check(slip, p0, "copy", now=w.NOW)
    monkeypatch.delenv("SPORTS_CW_ALL_HELD")
    _mark(_flags, legs["g1"][0], wh="cw-1204")                                # ... a round-1 mark still is (= the pool)
    monkeypatch.setenv("SPORTS_CW_ALL_HELD", "0")
    assert validate.check(slip, p0, "copy", now=w.NOW)["withheld"] == [0]


def test_a_pool_and_slip_naming_no_league_never_break_the_check():
    """A pool / slip without a league (older callers, test pools) reads no mark file and answers as main."""
    p = {"platform": "underdog", "snapshot_at": "t", "snapshot_id": "ps-1", "legs": [],
         "state": {"ud:x": ("offer:ud:x:r1", 1, 20.5, False, "started / locked", -1)}}
    slip = {"platform": "underdog", "entry_type": "standard", "legs": [
        {"platform": "underdog", "offer_id": "ud:x", "record_id": "offer:ud:x:r1", "side": "over", "line": 20.5,
         "start_utc": "2099-01-01T00:00:00Z", "team": "T1"}]}
    r = validate.check(slip, p, mode="copy", now=w.NOW)
    assert "withheld" not in r and not r["ok"]


def test_validate_route_answers_withheld_read_only(con, _flags, monkeypatch):
    """Step 5 proof on the member route (web.dispatch, read-only store pool): the answer names the leg."""
    monkeypatch.setattr(web, "_CACHE", {})
    monkeypatch.setattr(log, "_SEEN", {})
    real = pool.build
    monkeypatch.setattr(pool, "build", lambda c, lg, pf, now=None, policy="member", **kw: real(c, lg, pf, now=w.NOW,
                                                                                                policy=policy, **kw))
    real_check = validate.check
    monkeypatch.setattr(validate, "check", lambda slip, p, mode="load", now=None, **kw: real_check(slip, p, mode, now=w.NOW, **kw))
    legs = _world(con)
    slip = _slip(pool.build(con, "nba", "underdog"), "g1")
    _mark(_flags, legs["g1"][0])
    req = web.Request(path="/api/sports/slips/validate", method="POST", query={},
                      body=json.dumps({"mode": "load", "slip": slip}).encode(), member="m_test", role="member")
    code, body, _ = web.dispatch(req)
    r = json.loads(body)
    assert code == 200 and r["withheld"] == [0] and r["joint"] is None and r["current"][0] is None


def _route(path, body):
    req = web.Request(path=path, method="POST", query={}, body=json.dumps(body).encode(), member="m_test", role="member")
    code, raw, _ = web.dispatch(req)
    return code, json.loads(raw)


@pytest.fixture
def routes(con, monkeypatch):
    from sports import api_slips
    monkeypatch.setattr(api_slips, "WH_TTL", 0)          # live: a new mark is honoured within 15 s; here at once
    monkeypatch.setattr(web, "_CACHE", {})
    monkeypatch.setattr(log, "_SEEN", {})
    real = pool.build
    monkeypatch.setattr(pool, "build", lambda c, lg, pf, now=None, policy="member", **kw: real(c, lg, pf, now=w.NOW,
                                                                                                policy=policy, **kw))
    return _world(con)


BUILD = {"league": "nba", "platform": "underdog", "settings": {"sides": "both", "sizes": {2: 3}}}


def test_build_and_pool_routes_drop_a_leg_marked_after_the_cached_pool(routes, _flags, monkeypatch):
    """The member pool is cached / prebuilt (up to 1,200 s old); a line the board marks after it was built must not be a
    Build leg (its p_win would print and enter the joint chance / expected return). Served from the SAME cached pool."""
    code, b0 = _route("/api/sports/slips/build", BUILD)
    assert code == 200 and any(l["record_id"] == routes["g1"][0] for s in b0["slips"] for l in s["legs"])
    _mark(_flags, routes["g1"][0])
    code, b1 = _route("/api/sports/slips/build", BUILD)
    assert code == 200 and b1["slips"]
    assert not any(l["record_id"] == routes["g1"][0] for s in b1["slips"] for l in s["legs"])
    assert b1["snapshot_id"] != b0["snapshot_id"] and b1["excluded"].get("chance withheld on this held line") == 1
    req = web.Request(path="/api/sports/slips/pool", method="GET", query={"league": "nba", "platform": "underdog"},
                      body=b"", member="m_test", role="member")          # the pool route is GET-only (web.py ROUTES)
    code, raw, _ = web.dispatch(req)
    pv = json.loads(raw)
    assert code == 200, pv
    assert pv["eligible"] == 2 and pv["excluded"].get("chance withheld on this held line") == 1
    assert routes["g1"][0] not in {l["record_id"] for l in pv["legs"]}
    monkeypatch.setenv("SPORTS_SLIP_WITHHELD_LEGS", "0")                       # rollback: main's cached pool exactly
    code, b2 = _route("/api/sports/slips/build", BUILD)
    assert b2 == b0


def test_unmarked_pool_is_served_as_the_same_object(routes, _flags):
    from sports import api_slips
    p = api_slips._pool("nba", "underdog")
    assert api_slips._member_pool("nba", "underdog") is p                     # nothing marked: byte-identical answers
    _mark(_flags, routes["g2"][0])
    q = api_slips._member_pool("nba", "underdog")
    assert q is not p and [l["record_id"] for l in q["legs"]] == [l["record_id"] for l in p["legs"] if l["record_id"] != routes["g2"][0]]
    st = {oid: s for oid, s in q["state"].items()}
    for oid, s in p["state"].items():                                         # every other offer keeps its leg (re-indexed)
        if s[pool.ST_LEG] >= 0 and p["legs"][s[pool.ST_LEG]]["record_id"] != routes["g2"][0]:
            assert q["legs"][st[oid][pool.ST_LEG]] is p["legs"][s[pool.ST_LEG]]
        elif s[pool.ST_LEG] >= 0:
            assert st[oid][3:] == (False, "chance withheld on this held line", -1)
    assert len(p["legs"]) == 3                                                # the cached pool itself is never changed


# ------------------------------------------------------------------------------------------------ client: slips.js
JS = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[1], "utf8").replace(/\r\n/g, "\n");
function grab(head, end) { const i = src.indexOf(head); if (i < 0) throw new Error("missing " + head); const j = src.indexOf(end, i); return src.slice(i, j + end.length); }
const consts = grab("  var WITHHELD_TEXT =", "var whOffers = {};");
const apply = grab("  function applyWithheld(d, r, sent) {", "\n    return changed;\n  }");
const legRow = grab("  function legRow(platform, l, extra) {", "\n  }\n");
const stub = new Proxy({}, {has: (t, k) => !(k in globalThis), get: (t, k) => (k === Symbol.unscopables ? undefined : () => "")});
const E = new Proxy({esc: s => String(s ?? ""), pct: p => (p * 100).toFixed(1) + "%", L: {statOf: () => "Points", gradeHtml: g => "<i>" + g + "</i>"},
                     ctx: () => ({league: "nba"}), RESEARCH_TEXT: ""},
                    {has: (t, k) => k in t || !(k in globalThis), get: (t, k) => (k === Symbol.unscopables ? undefined : k in t ? t[k] : stub[k])});
const M = new Function("E", "with (E) {\n" + consts + "\n" + apply + "\n" + legRow + "\nreturn {applyWithheld, legRow};\n}")(E);
const legs = JSON.parse(process.argv[2]);
const d = {legs: JSON.parse(JSON.stringify(legs))};
const sent = d.legs.map(l => l.offer_id);
const out = {};
out.before = d.legs.map(l => M.legRow("underdog", l, ""));
out.changed = M.applyWithheld(d, {withheld: [0], current: [null, legs[1]]}, sent);
out.held = JSON.parse(JSON.stringify(d.legs[0]));
out.after = d.legs.map(l => M.legRow("underdog", l, ""));
out.again = M.applyWithheld(d, {withheld: [0], current: [null, legs[1]]}, sent);
out.defensive = M.legRow("underdog", Object.assign({}, legs[0], {chance_withheld: true}), "");
const back = Object.assign({}, legs[0]);                              // the hold lifted: a passing check restores the chance
out.restored = M.applyWithheld(d, {current: [back, legs[1]]}, sent);
out.restoredRow = M.legRow("underdog", d.legs[0], "");
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_slip_studio_draft_leg_held_since_added_prints_no_chance():
    base = {"platform": "underdog", "offer_id": "ud:g1", "record_id": "r1", "forecast_id": "fc-1", "player": "Player G1",
            "team": "H1", "side": "over", "line": 20.5, "stat": "points", "league": "nba", "p_win": 0.873, "p_loss": 0.127,
            "p_push": 0.0, "research_grade": "A"}
    other = dict(base, offer_id="ud:g2", record_id="r2", forecast_id="fc-2", player="Player G2", team="H2", p_win=0.61,
                 p_loss=0.39, research_grade="B")
    res = subprocess.run(["node", "-e", JS, str(ROOT / "web" / "sports" / "slips.js"), json.dumps([base, other])],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    o = json.loads(res.stdout)
    assert "87.3%" in o["before"][0]                                           # main printed the saved chance
    assert o["changed"] is True and o["held"]["chance_withheld"] is True
    assert not any(k in o["held"] for k in ("p_win", "p_loss", "p_push", "p_shown", "chance_basis", "research_grade"))
    assert o["held"]["line"] == 20.5 and o["held"]["side"] == "over" and o["held"]["forecast_id"] == "fc-1"   # the pick stays
    row = o["after"][0]
    assert "%" not in row and "Grader shows no chance on this line" in row and "<i>A</i>" not in row and "20.5" in row
    assert "61.0%" in o["after"][1] and "<i>B</i>" in o["after"][1]           # the unheld leg is untouched
    assert o["again"] is False                                                # idempotent: no rewrite of the draft
    assert "%" not in o["defensive"]                                          # a marked leg never prints a stored chance
    assert o["restored"] is True and "87.3%" in o["restoredRow"]


def test_slip_studio_wiring():
    """The check applies the answer to the stored draft (persisted: a reload prints no chance), suggestions on screen holding
    such a line print no chance and no all-hit chance / expected return, and Use this slip copies no chance for it."""
    s = (ROOT / "web" / "sports" / "slips.js").read_text(encoding="utf-8")
    chk = s[s.index("  async function check(mode) {"):s.index("  async function copy() {")]
    assert "applyWithheld(wd, r, sent)) store(draftKey(), wd)" in chk
    assert chk.index("applyWithheld(") < chk.index("renderDraft()")
    rb = s[s.index("  function renderBatch(b) {"):s.index("  function useSlip(i) {")]
    assert "slipWithheld(s)" in rb and "chance_withheld: true" in rb
    assert rb.index("wh ?") < rb.index("returnText(s.expected_return") < rb.index("jointText(s.joint)")
    us = s[s.index("  function useSlip(i) {"):s.index("  /* ---------------------------------------------------------------- draft */")]
    assert "whOffers[l.offer_id]" in us and "CHANCE_KEYS.forEach" in us


# ------------------------------------------------------------------------------------------------ pinned surfaces
def test_hub_autobuild_pool_never_takes_a_withheld_record():
    """Hub Auto-build (workspace_api._slip_pool -> slip_quality.pool): a record the hub withheld (workspace_sports.withhold_record:
    hold set, chances cleared) is never a leg, so no generated slip / all-hit chance / EV slip carries its chance."""
    import slip_quality as sq
    import workspace_sports as ws
    from datetime import datetime, timedelta, timezone
    now = datetime(2026, 12, 4, 17, 0, tzinfo=timezone.utc)
    start = (now + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def rec(oid, withheld):
        r = {"sport": "nfl", "state": {"kind": "ok"},
             "offer": {"platform": "prizepicks", "offer_id": oid, "line": 202.5, "revision": "r1",
                       "over": {"offered": True}, "under": {"offered": True}},
             "event": {"id": "e" + oid, "start_utc": start, "label": "A @ B"},
             "player": {"name": "P" + oid, "key": "p" + oid, "team": "T" + oid},
             "market": {"stat": "pass_yds", "stat_label": "Pass Yards", "period": "full_game"},
             "scout": {"side": "under", "p_over": 0.13, "p_under": 0.87, "p_push": 0.0, "grade": "A", "projection": 180.0,
                       "model_version": "m"}}
        if withheld:
            r["scout"]["hold"] = {"label": "Held", "reason": "Priced far from even", "short": "Priced far from even"}
            ws.withhold_record(r)
        return r
    legs, why = sq.pool([rec("1", True), rec("2", False)], now=now, research_ok=True)
    assert [l["row_id"] for l in legs] == ["2"] and sum(why.values()) == 1


def test_alert_message_names_no_chance():
    """Background alerts (workspace_alerts.message) and the hub's Live highlight notices name player, line, stat and app only -
    no chance is ever printed, held or not (pinned; no code change was needed)."""
    import workspace_alerts as wa
    r = {"sport": "nfl", "player": {"name": "Backup Qb"}, "offer": {"line": 202.5, "platform": "prizepicks", "offer_id": "1"},
         "market": {"stat_label": "Pass Yards"}, "scout": {"p_side": 0.873, "p_under": 0.873}}
    title, content, _ = wa.message("m1", "My filter", r, 0, base="https://example.invalid")
    assert "%" not in title + content and "87" not in content and "202.5" in content
    hub = (ROOT / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    notice = hub[hub.index("H.notices.unshift("):hub.index("H.seen.set(alert.id,now)")]
    assert "pct(" not in notice and "p_side" not in notice and "chance" not in notice
