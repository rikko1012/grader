"""Exercise the preview's actual renderers on saved-style offers, without starting a server."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

import offer_sides
from tests.test_offer_sides_1201 import rec

WEB = Path(__file__).resolve().parents[1] / "web"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

# Stop at the first event binding so the script never boots the client.
RENDER = r"""
const fs = require('fs');
global.window = {};
require(process.argv[1]);
const src = fs.readFileSync(process.argv[2], 'utf8');
const first = src.indexOf('  document.addEventListener("click"');
if (first < 0) throw Error("Preview boot boundary changed");
const api = eval(src.slice(0,first) + 'return {D,S,rows,renderRow,secForecast,secSides,secBooks,matches,makeLeg,wireLeg,renderLeg,addRefusal,rebuild};})();');
const {D,S,rows,renderRow,secForecast,secSides,secBooks,matches,makeLeg,wireLeg,renderLeg,addRefusal,rebuild}=api;
const {entries,at}=JSON.parse(fs.readFileSync(0,'utf8'));
Date.now = () => at;
let out=[];
for (const {r,other} of entries) {
  const old=JSON.stringify(r), sd=r.scout.side||"over", alt=sd==="under"?"over":"under";
  const group=other?[other,r]:[r];
  for (const x of group) D.platforms[x.offer.platform] ||= {label:x.offer.platform_label,short:x.offer.platform,kind:"decimal",slip:false};
  S.me={sports:{[r.sport]:true}};
  for (const k of Object.keys(S.boards)) S.boards[k].records=k===r.sport?group:[];
  S.f.book=r.offer.platform; S.f.day="all"; S.f.tier="all"; S.slip.legs=[];
  rebuild();
  const row=rows.get(r.key) || {id:r.key,offers:group,lead:group[0],siblings:[]};
  const board=renderRow(row,false);
  const card=secForecast(r,sd), flipped=secForecast(r,alt);
  const pick=makeLeg(r,sd), flip=makeLeg(r,alt);
  const wire=wireLeg(flip);
  const sibling=secBooks({...row,siblings:[{...row,lead:r,offers:[r]}]},r);
  const side=secSides(row,r,alt);
  const visible=matches(row);
  S.f.tier="graded"; const graded=matches(row);
  S.f.tier="lean"; const lean=matches(row);
  S.f.tier="estimate"; const estimate=matches(row);
  S.f.tier="all";
  const prev={...pick,shown_label:"B+ Under"};
  const draft=renderLeg(prev,"running",null);
  const otherDraft=renderLeg({...flip,shown_label:"A Over"},"running",null);
  const oldEvent=renderLeg({...prev,event_id:"different"},"running",null);
  const refusal=addRefusal(r,sd), opposite=addRefusal(r,alt);
  S.slip.legs=[prev];
  const remove=renderRow(row,false);
  out.push({board,card,flipped,sibling,side,wire,draft,otherDraft,oldEvent,visible,graded,lean,estimate,refusal,opposite,remove,
    unchanged:old===JSON.stringify(r)&&prev.shown_label==="B+ Under"});
}
console.log(JSON.stringify(out));
"""


def render(entries, script=WEB / "workspace.js", at=1797320100000):
    result = subprocess.run(
        ["node", "-e", RENDER, str(WEB / "workspace-data.js"), str(script)],
        input=json.dumps({"entries": entries, "at": at}),
        capture_output=True,
        check=False,
        text=True,
        encoding="utf8",
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def example(sport, **opts):
    r = rec(sport=sport, p_over=0.38, p_under=0.62, p_side=0.62, units_model=1.0, **opts)
    r["key"] = "fixture.one"
    r["market"].update(stat_label="Kills", period_label="Maps 1-2")
    r["offer"]["platform_label"] = r["offer"]["platform"]
    r["history"] = {"l10": None}
    return offer_sides.apply(r)


@pytest.mark.parametrize("sport", ["cs2", "lol", "nba", "nfl"])
def test_unavailable_model_read_in_board_card_draft_and_books(sport):
    r = example(sport)
    [out] = render([{"r": r}])
    for view in ("board", "card", "flipped", "sibling", "draft"):
        html = out[view]
        assert "Under not offered" in html
        assert "g-letter" not in html and "B Under" not in html and "B+ Under" not in html
        assert "Stake" not in html and "0U" not in html
    assert "62.0%" in out["board"] and "38.0%" in out["flipped"]
    assert 'data-act="row-choose"' in out["board"] and "Add Fixture Player Under" not in out["board"]
    assert out["visible"] and out["estimate"] and not out["graded"] and not out["lean"]
    assert out["refusal"] and not out["opposite"]
    assert out["wire"]["shown_p"] == 0.38 and out["wire"]["read_rev"] == "r-fixture"
    assert out["wire"]["side"] == "over" and out["wire"]["rev"] == "d-fixture"
    assert "B+ Under" in out["oldEvent"]
    assert "Remove Fixture Player Under" in out["remove"] and out["unchanged"]


def test_selected_book_fact_stays_separate_from_a_real_grade_at_the_same_line():
    absent = example("nfl", book="betrivers")
    active = example("nfl", book="prizepicks", under=True, under_pay=1.0, units=0.5)
    [a, b] = render([{"r": absent, "other": active}, {"r": active, "other": absent}])
    assert "Under not offered" in a["board"] and not a["graded"]
    assert "g-letter" in b["board"] and "Under not offered" not in b["board"] and b["graded"]
    assert "Add Fixture Player Under" in b["board"] and "Stake 0.5U" in b["card"]
    assert a["unchanged"] and b["unchanged"]


def test_legacy_unavailable_without_a_fact_and_an_offered_one_sided_read():
    denied = example("nba", grade=None)
    denied["scout"].pop("offer_fact")
    offered = example("nba", over=False, under=True, under_pay=1.0, units=0.5)
    a, b = render([{"r": denied}, {"r": offered}])
    assert "Under not offered" in a["board"] and "Lean Under" not in a["board"]
    assert not a["lean"] and a["visible"]
    assert "g-letter" in b["board"] and b["graded"] and not b["refusal"] and b["opposite"]


def test_previously_available_draft_side_disappeared_and_other_side_kept_its_grade():
    offered = example("nba", over=False, under=True, under_pay=1.0, units=0.5)
    [view] = render([{"r": offered}])
    assert "Over not offered" in view["otherDraft"] and "A Over" not in view["otherDraft"]
    assert view["graded"] and "g-letter" in view["board"]
    assert "Stake 0.5U" in view["card"] and "Stake" not in view["flipped"]


@pytest.mark.parametrize("sport", ["soccer", "tennis", "dota"])
def test_missing_model_side_cannot_label_the_offered_probability_as_a_lean(sport):
    r = example(sport, side="over", grade="Lean")
    [view] = render([{"r": r}])
    for k in ("board", "sibling"):
        assert "Model: Under 62.0%" in view[k] and "38.0%" not in view[k]
        assert "Lean Over" not in view[k] and "only Over offered" in view[k]
    assert "38.0%" in view["card"] and view["wire"]["shown_p"] == 0.62
    assert not view["graded"] and not view["lean"] and view["unchanged"]


def test_no_side_hold_preserves_the_reason_and_keeps_chances_withheld():
    held = example("nfl", side=None, book="polymarket", grade=None)
    held["scout"].update(
        p_side=None,
        p_over=None,
        p_under=None,
        chance_withheld=True,
        hold={"label": "Model estimate", "short": "Last 10 games disagree"},
        validation={"kind": "research", "detail": "Held: last 10 games disagree."},
        offer_fact={
            "actionable": False,
            "kind": "model_side_not_offered",
            "model_side": "under",
            "text": "Only Over offered",
            "label": "Model: Under · only Over offered",
        },
    )
    [view] = render([{"r": held}])
    assert "only Over offered" in view["board"] and "last 10 games disagree" in view["card"]
    for k in ("board", "card", "sibling", "draft"):
        assert "62.0%" not in view[k] and "38.0%" not in view[k]
    assert view["unchanged"] and not view["graded"] and not view["lean"]
