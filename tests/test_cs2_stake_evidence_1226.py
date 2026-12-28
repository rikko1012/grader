"""A native CS2 read with a confirmed zero allocation needs an explanation."""
from pathlib import Path
import shutil
import subprocess

import pytest


def test_cs2_zero_allocation_evidence():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node required for the web evidence helper")
    result = subprocess.run([node, "-e", r"""
const assert = require('node:assert/strict');
const body = require('fs').readFileSync('web/v3/player.js','utf8');
const start = body.indexOf('  function gradePrice(');
const end = body.indexOf('  function ev3Html(', start);
assert(start >= 0 && end > start);
const num = Number.isFinite, esc = String;
const read = eval(body.slice(start, end) + '\ngradeRead');
const base = {sport:'cs2',state:{kind:'ok'},offer:{over:{offered:true},under:{offered:true}}};
const sc = {side:'over',p_side:.617,ga:'ga-1',grade:'B',no_stake:'model_zero',
  units:0,units_model:0,stake_reason:'Research only. Stake 0U.',validation:{kind:'live'}};
const render = (fields={}, row={}, side='over') => read({...base,...row,scout:{...sc,...fields}},side);
assert.match(render(), /grade describes/);
assert.match(render(), /No stake is recommended/);
assert.match(render(), />0U</);
assert.match(render({grade:null}), /lean shows/);
assert.match(render({ga:null,grade:null,side:'under'}, {}, 'under'), /lean shows/);
assert.equal(render({}, {}, 'under'), '');
for (const row of [{sport:'nba'}, {extra:true}, {state:{kind:'held'}}, {state:null},
                    {offer:{over:{offered:false}}}]) assert.equal(render({},row), '');
for (const fields of [{units:.5}, {units_model:.5}, {units_model:null}, {no_stake:null},
                      {p_side:null}, {p_side:1.2}, {ap:'form'}, {offer_fact:{}}, {std:true},
                      {letter_held:true}, {hold:true}, {chance_withheld:true}, {unavailable:true},
                      {side_unavailable:true}]) assert.equal(render(fields), '');
const app = render({ap:'form', validation:{detail:'Based on recent results.'}});
assert.match(app, /Based on recent results/);
assert.doesNotMatch(app, /No stake is recommended/);
const priced = render({sizing:{version:'value-1',side:'over',be:.556,basis:'Entry',reason:'comparison'},
                       stake_reason:'Existing price reason. Stake 0U.'});
assert.match(priced, /55\.6% break-even/);
assert.match(priced, /Existing price reason/);
assert.doesNotMatch(priced, /No stake is recommended/);
"""], cwd=Path(__file__).resolve().parents[1], capture_output=True, encoding="utf-8", timeout=15)
    assert result.returncode == 0, result.stderr
