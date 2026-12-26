"""Verified history never supplies a new forecast or stake on missing regular offers."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from history_point import paired, paired_games as games
from history_point.offer_stats import binding
import workspace_listings as wl

NOW = 1_798_272_919
START = NOW + 7200


def slate():
    rows = [
        ["304", START, "422", "21", "One Punter", "JAC", "DAL", "P", "punts", "Punts", "full_game",
         3.5, True, True, 0],
        ["305", START, "422", "22", "Two Punter", "DAL", "JAC", "P", "punts", "Punts", "full_game",
         4, True, True, 0],
        ["306", START, "422", "23", "One Punter + Two Punter", "JAC/DAL", "JAC @ DAL", "P",
         "pp_combo_9bb0c4cbae603046", "Punts (Combo)", "full_game", 7.5, True, True, 1],
    ]
    members = [["21", "101"], ["22", "102"]]
    observed = [
        [["511", NOW - 86400, NOW - 76000, "JAX", "NYG", 4]],
        [["512", NOW - 86400, NOW - 76000, "DAL", "CIN", 3]],
    ]
    event = dict(id="nfl:espn:118", id_kind="canonical", start_utc=wl._iso(START), lock_utc=wl._iso(START),
                 teams=["JAX", "DAL"], status="scheduled")
    series, index = {}, {}
    for i, r in enumerate(rows[:2]):
        pid = members[i][1]
        series[binding("nfl", r)] = [pid, [["2026-12-20", r[6], 5]], None]
        index["prizepicks", str(i)] = dict(e=event["id"], pid="nfl:player:espn:" + pid, name=r[4], team=r[5],
                                             start=event["start_utc"], rec=wl._dump(dict(event=event)))
    book = dict(book="prizepicks", v=1, league="nfl", at=NOW - 5, rows=rows)
    key = games.key(rows[-1], "nfl")
    proof = dict(v=1, league="nfl", at=NOW - 1, series=series,
                 pair_games={key: games.pack(key, NOW - 1, members, observed) + [members]})
    terms = [dict(name=p[4], team=p[5], n=5, through="2026-12-20", mean=i + 3.5) for i, p in enumerate(rows[:2])]
    item = dict(stat="punts", seen=NOW - 5, total=8, players=terms)
    forms = dict(v=paired.VERSION, sport="nfl", at=NOW - 1, pairs={paired.signature("nfl", rows[-1]): item})
    return dict(index=index), dict(books=[book], research=proof, pair_forms=forms)


def read(snap, source):
    view = wl.build("nfl", snap, source, NOW)
    row, = [json.loads(raw) for raw, _, native in view["cards"].values() if native == "306"]
    return row


def test_exact_alias_joins_after_both_player_slots_are_verified(monkeypatch):
    monkeypatch.setenv("SPORTS_PAIRED_FORMS", "1")
    snap, src = slate()
    got = read(snap, src)
    assert got["player"]["team"] == "JAX/DAL"
    assert got["pair_form"]["revision"] == got["offer"]["revision"]
    assert got["pair_form"]["market"] == got["market"]["stat"]
    assert got["pair_form"]["offer_id"] == got["offer"]["offer_id"]
    assert got["scout"]["projection"] is None and not got["slip_ok"]
    src["research"].pop("pair_games")
    unchanged = read(snap, src)
    assert unchanged["player"]["team"] == "JAC/DAL"
    assert unchanged["offer"] == got["offer"] and unchanged["event"] == got["event"]
    assert unchanged["key"] == got["key"] and unchanged["history"] == got["history"]


def test_history_only_when_exact_current_default_is_held(monkeypatch):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node required for rendering")
    monkeypatch.setenv("SPORTS_PAIRED_FORMS", "1")
    row = read(*slate())
    row["scout"].update(grade="Lean", side="under", ga="ga-1", ap="usual", units=0, units_model=0,
                        no_stake="pair_research", hold=None)
    js = (Path(__file__).resolve().parents[1] / "web/upgrade-hub.js").read_text(encoding="utf8")
    start = js.index("  function pairedForm(")
    end = js.index("\n  function ", js.index("  function historyProjection(", start) + 4)
    logic = js[start:end]
    script = """
const assert=require('node:assert/strict'), window={},esc=String,num=Number.isFinite;
const C={serverNow:()=>1798272919000};
const r=""" + json.dumps(row) + ";\n" + logic + """
const before=JSON.stringify(r);
assert.equal(pairedForm(r).projection,8);
assert(historyProjection(r).includes('History only'));
assert(pairedBreakdown(r).includes('Verified history'));
assert.equal(JSON.stringify(r),before);
for(const change of [
  x=>x.slip_ok=true, x=>x.view_only=false, x=>x.scout.hold={code:'off'},
  x=>x.scout.grade='A',x=>x.scout.ap='model',x=>x.scout.projection=2,
  x=>x.scout.units=0.5,x=>x.scout.units_model=1,x=>x.scout.chance_withheld=true,
  x=>x.offer.revision+='x',x=>x.offer.line+=1,x=>x.offer.offer_id+='x',
  x=>x.offer.under.offered=false,x=>x.market.period='first_half',x=>x.market.stat+='x',
  x=>x.event.id+='x',x=>x.event.status='final',x=>x.stale=true,
  x=>x.pair_form.valid_until=0,x=>x.pair_form.components[0].team='KC',
  x=>x.pair_form.components[0].n=2,x=>x.pair_form.components[0].mean=1,
  x=>x.pair_form.components[0].name='Other',x=>x.scout.no_stake=null,x=>x.scout.no_stake="other",x=>x.event.lock_utc="2025-01-01"
]){
  const bad=JSON.parse(before);
  change(bad);
  assert.equal(pairedForm(bad),null);
}
"""
    subprocess.run([node, "-"], input=script, text=True, capture_output=True, check=True, timeout=12)
