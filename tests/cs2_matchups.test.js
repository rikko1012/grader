'use strict';
const assert = require('node:assert/strict');
const stats = require('../web/v3/duos.js');

const fields = 'date match mapId map team opponent score against k d hs adr rating number statsId bo3 rank lan'.split(' ');
const base = ['2026-12-10',1,7,'Mirage',1,2,13,5,12,8,6,80,1.2,1,100,true,12,true];
const other = ['2026-12-10',1,7,'Mirage',2,1,5,13,10,13,4,73,.8,1,100,true,52,true];
const next = ['2026-12-10',1,8,'Nuke',1,2,13,11,18,15,null,66,1.0,2,101,true,12,true];
const row = (id,team,role,maps) => ({id,team,role,source:'board',name:'alias'+id,maps});
const decode = (players) => stats.decode({players,fields,asOf:'2026-12-16',event:'hltv:99'});
const [a,b] = decode([row(1,'A','IGL · Support',[base,next]),row(2,'B','IGL',[other])]);
let s = stats.summary(a.maps);
assert.equal(s.kpr,30/42);
assert.equal(s.adr,(80*18+66*24)/42);
assert.equal(s.hsRate,50); // never divide one observed map by kills on both
assert.equal(s.hpm,6);
assert.equal(s.sample.hsRate,1);
assert.equal(s.kpm,15);
assert.equal(s.assists,null);
assert.equal(s.median,1.1);
assert.equal(stats.summary([]).rating,null);
assert.equal(stats.summary([]).kd,null);
assert.equal(stats.selection(a.maps,{days:6}).length,0);
assert.equal(stats.selection(a.maps,{days:7,scope:'top',map:'Nuke'}).length,1);
assert.equal(stats.selection(b.maps,{days:7,scope:'top'}).length,0);
assert.equal(stats.selection(a.maps,{days:7,scope:'online'}).length,0);
assert.equal(stats.opposing(a.maps,b.maps).length,1);
for(const bad of [{team:1},{opponent:2},{score:7},{statsId:2},{date:'2026-10-01'},{number:3},{map:'Inferno'}]) {
  assert.equal(stats.opposing(a.maps,[{...b.maps[0],...bad}]).length,0);
}
const duplicates = decode([row(1,'A','',[base,base,['2026-12-17',...next.slice(1)],[base[0],99,...base.slice(2)]])]);
assert.equal(duplicates[0].maps.length,0);
for (const [hero,against] of [['IGL · Support','IGL'],['Star rifler','Star rifler'],['Lurker','IGL · Lurker'],['AWPer','AWPer'],['Entry','IGL · Entry']]) {
  const result=stats.matchups(decode([row(1,'A',hero,[]),row(2,'B','Support',[]),row(3,'B','Rifler',[]),
    row(4,'B',against,[]),row(5,'A',hero,[])]),1);
  assert.equal(result.rivals.length,3);
  assert.equal(result.rivals[0].player.id,'4');
}
const sparse=stats.matchups([a,{...b,role:''}],'1');
assert.equal(sparse.rivals[0].gap,null);
assert.equal(sparse.rivals[0].shared,undefined);
assert.equal(stats.matchups([a,b],'3'),null);
const left=a.maps.find(m=>m.number===1), second=a.maps.find(m=>m.number===2);
const pairs=[[left,b.maps[0]],[second,{...b.maps[0],number:2,statsId:101}]];
const target={line:30,stat:'kills',period:'maps12',bestOf:3};
assert.deepEqual(stats.atLine(pairs,target),{totals:[30],series:1,over:0,under:0,push:1});
assert.equal(stats.atLine(pairs,{...target,line:29.5}).over,1);
assert.equal(stats.atLine(pairs,{...target,stat:'hs'}).totals.length,0);
assert.equal(stats.atLine(pairs,{...target,period:'map1'}).under,1);
assert.equal(stats.atLine(pairs,{...target,period:'maps13'}).totals.length,0);
const third={...left,number:3,statsId:102,mapId:9};
assert.deepEqual(stats.atLine([...pairs,[third,{...b.maps[0],number:3,statsId:102,mapId:9}]],{...target,period:'maps13',line:40}).totals,[42]);
assert.equal(stats.atLine(pairs,{...target,bestOf:5}),null);
assert.equal(stats.atLine(pairs.slice(0,1),target).totals.length,0);
assert.equal(stats.atLine([pairs[0],pairs[0],pairs[1]],target).totals.length,0);
assert.equal(stats.atLine([[{...left,bo3:false},b.maps[0]],pairs[1]],target).totals.length,0);
const form=stats.form([1,2,3,4,5,6,null].map(k=>({k})),'k');
assert.deepEqual(form.map(m=>m.value),[null,4,3]);
