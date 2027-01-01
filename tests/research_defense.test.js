'use strict';
const assert = require('node:assert/strict');
const d = require('../web/v3/research-defense.js');
const row = ['Team B','headshots',7,50,10,6,1,4,'','','1'];
const thin = [...row]; thin[4]=9;
const c = {unit:'map',sport:'cs2',defense:[row],min_games:10};
const rec = {sport:'cs2',player:{opponent:'Team B'},event:{competition:'Open'},market:{stat:'hs',period:'maps12'}};
assert.equal(d.comparable(thin,c),false);
assert.equal(d.comparable(thin,{...c,min_games:5}),false);
assert.equal(d.comparable(thin,{unit:'game',sport:'nba',min_games:5}),true);
assert.equal(d.comparable(row,c),true);
assert.equal(d.clubIndex(c)(rec),row);
assert.equal(d.clubIndex({...c,defense:[thin]})(rec),null);
assert.equal(d.clubIndex(c)({...rec,market:{stat:'hs',period:'full_game'}}),null);
assert.equal(d.clubIndex(c)({...rec,player:{opponent:'Team B',opponent_id:2}}),null);
assert.equal(d.clubIndex({...c,defense:[row,row]})(rec),null);
assert.equal(d.clubIndex({...c,sport:'lol'})({...rec,sport:'lol'}),null);
assert.deepEqual(d.spokes([thin],thin,c),[]);

// Soccer (Dec 31): regulation-time rows, a full match only where the server says it settles on regulation time, the team by id.
const team = ['Wolverhampton Wanderers','shots',.9,60,6,1,5,20,'','eng.2','soccer:team:espn:380'];
const soc = {unit:'game',sport:'soccer',scope:'regulation',min_games:5,defense:[team,['Wolves','shots',2,60,6,1,1,20,'','aus.1','soccer:team:espn:9']]};
const line = (more={}) => ({sport:'soccer',player:{opponent:'Wolves',opponent_id:'soccer:team:espn:380'},event:{competition:'eng.2'},
  market:{stat:'shots',period:'full_game'},history:{scope:'regulation',settles_line:true},...more});
const got = (r,c=soc) => d.allowedTo(c,r)?.rate ?? null;
assert.equal(got(line()),.9);
assert.equal(got(line({market:{stat:'shots',period:'regulation'},history:null})),.9);
for (const bad of [{history:{scope:'regulation'}},{history:null},{market:{stat:'shots',period:'first_half'}},{event:{competition:'eng.fa'}},
  {event:{competition:'aus.1'}},{market:{stat:'saves',period:'full_game'}},{player:{opponent:'Wolves'}},
  {player:{opponent:'Wolverhampton Wanderers',opponent_id:'soccer:team:espn:1'}}]) assert.equal(got(line(bad)),null,JSON.stringify(bad));
assert.equal(got(line({player:{opponent:'Wolverhampton Wanderers'}})),.9);
assert.equal(got(line(),{...soc,scope:undefined}),null);
