/* Offline member-card contract. Run with node --test tests/test_line_inspector.js. */
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const test = require('node:test');
const V = {esc: x => String(x).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;')};
vm.runInNewContext(fs.readFileSync('web/v3/line-inspector.js', 'utf8'), {
  window: {ScoutV3: V}, document: {addEventListener() {}}
});

function input(sport, stat, label, period='full_game', line=10.5) {
  const r = {sport, player:{key:'p',name:'Test',opponent:'B',team:'A'}, market:{stat,period},
    event:{id:'match'}, offer:{line}, scout:{side:'over', projection:10.2}};
  const list = [0,7,15,10].map((value,i) => ({date:'2026-11-' + (27-i), opponent:'B', value}));
  return {r,doc:{history:{scope:period}},line,stat:label,period,side:'over',list,sel:-1};
}
function show(x) {
  const copy = JSON.stringify(x);
  const html = V.inspectLine(x);
  assert.equal(JSON.stringify(x),copy,'the offer, results, forecast and hold are read-only');
  assert.doesNotMatch(html,/NaN|Infinity|undefined|data-hub=|<script>|fetch\(/i);
  return html.replace(/<[^>]+>/g,' ').replace(/\s+/g,' ').trim();
}
function pro(sport,stat,label,key) {
  const x = input(sport,stat,label);
  x.doc.sports_card = {part:key,games:x.list.map((g,i) =>
    ({d:g.date, o:g.opponent, v:g.value, pl:true, p:10*(i+1)})).reverse()};
  return x;
}
test('NBA uses a ratio of totals, preserves real zeroes and follows the selected bar', () => {
  const x = pro('nba','points','Points','min');
  assert.match(show(x), /Average 25 min .*Sample rate 0.32 per minute Line rate 0.42 per minute Difference \+31.3%/);
  x.sel = 3;
  assert.match(show(x), /Selected 40 min .*Line rate 0.263 .*Selected result · 0.25 per minute/);
  x.r.offer.line = x.line = 8;
  x.side = 'under';
  assert.match(show(x), /Inspect Under 8 .*Line rate 0.2 .*Under needs less/);
  x.r.market.period = 'q1';
  assert.equal(show(x),'');
});
test('NBA requires a unique played date, opponent and stat. DNPs, missing and mismatched parts stay out', () => {
  for (const mutation of [{d:'wrong'},{o:'Z'},{v:399},{pl:false},{p:0},{p:null}]) {
    const x = pro('nba','points','Points','min');
    Object.assign(x.doc.sports_card.games[0],mutation);
    assert.match(show(x),/3 of 4 games.*Sample rate 0.367/);
  }
  const x = pro('nba','points','Points','min');
  x.doc.sports_card.games.push({...x.doc.sports_card.games[0]});
  assert.match(show(x),/3 of 4 games/);
  x.doc.sports_card.games[1].p=null;
  assert.doesNotMatch(show(x),/Sample rate/);
});
test('NFL volume must belong to the stat and period. Combined props cannot borrow pass attempts', () => {
  for(const [stat,key,unit] of [['rec_yds','targets','target'],['rush_yds','rush_att','carry'],['pass_yds','pass_att','pass attempt']]) {
    const x = pro('nfl',stat,'Yards',key);
    assert.ok(show(x).includes('Yards per '+unit));
    x.r.market.stat='pass_rush_yds';
    assert.doesNotMatch(show(x),/Sample rate/);
    x.r.market.period = x.doc.history.scope = 'first_half';
    x.r.market.stat=stat;
    assert.doesNotMatch(show(x),/Sample rate/);
  }
});
for(const [sport,stat,key,word] of [['wnba','points','min','minute'],['cbb','rebounds','min','minute'],
    ['nhl','saves','shots_against','shot faced'],['nhl','shots_on_goal','minutes','minute'],
    ['mlb','pitcher_strikeouts','batters_faced','batter faced'],['mlb','hits','plate_appearances','plate appearance'],
    ['cfb','rush_td','rush_att','carry'],['cfb','pass_cmp','pass_att','pass attempt']]) {
  test(sport + ' · ' + stat + ' uses receipt units only', () => {
    const x = input(sport,stat,'Stat');
    x.list.forEach((g,i)=>Object.assign(g,{volume:10+i,unit:key}));
    assert.ok(show(x).includes('Stat per '+word));
    x.list[0].unit='unknown';
    assert.match(show(x),/3 of 4 games/);
    x.list[1].unit='game';
    assert.doesNotMatch(show(x),/Sample rate/);
  });
}
test('CS2 uses only totals reproducible from the HLTV window. A held card never exposes market or model values', () => {
  const x=input('cs2','kills','Kills','maps12');
  x.list.forEach(g=>g.values=[g.value,0]);
  x.doc.market={available:true,p_over:0.6,p_under:0.4,source:'Book'};
  x.grade={sample:{n:34,unit:'maps'},factors:[
    {label:'Rounds per map',live:true,value:23.5},
    {id:'p_team_market',live:false,label:'Team win chance',value:'40.7%'}]};
  assert.match(show(x),/4 series · 2 maps each.*Forecast inputs · 34 maps.*Rounds per map 23.5.*Comparison only.*Team win price 40.7%.*Book-implied · Over 10.5 60.0%/);
  x.r.scout.chance_withheld = true;
  assert.doesNotMatch(show(x),/Book-implied|40.7%|Forecast inputs|23.5/);
  x.list[1].values=[1,1];x.list[0].values=null;
  assert.doesNotMatch(show(x),/Sample rate/);
});
test('LoL respects the series format and never confuses a signed feature with a count', () => {
  const x=input('lol','kills','Kills','maps13');
  x.list.forEach((g,i)=>g.values=i===0?[0,0]:[g.value,0,0]);
  x.grade={factors:[{label:'Team kills per game',value:-0.08,live:true,effect:-1.2,effect_unit:'pct'},
    {label:'League tempo',value:44,live:false,effect:91,effect_unit:'pct'}]};
  assert.match(show(x),/Average 2.75 games .*Team kills per game −1.2% Per-game projection effect/);
  assert.doesNotMatch(show(x),/League tempo|-0.08|91%/);
  x.r.event.best_of=5;
  assert.match(show(x),/3 of 4 series · 3 games each/);
  x.side='under';
  assert.doesNotMatch(show(x),/Forecast inputs/);
});
test('Dota map counts come from the scoped result. Old early-game context is excluded', () => {
  const x=input('dota','MAPS 1-2 Kills','Kills','MAPS 1-2');
  x.list.forEach(g=>g.heroes=['A','B']);
  x.doc.player_data={early:{status:'ok',newest:'2010-01-01',kills_10:5,kills_10_n:8}};
  assert.match(show(x),/Kills per map/);
  assert.doesNotMatch(show(x),/Team kills/);
  x.doc.player_data.early.newest=new Date().toISOString();
  assert.match(show(x),/Team kills at 10 min 5 8 maps/);
});
test('Valorant counts only complete in-position map sets and the same denominator', () => {
  const x=input('valorant','kills','Kills','maps1_2');
  x.list.forEach(g=>g.splits=[{position:1,value:g.value,unit:'rounds',volume:22},{position:2,value:0,unit:'rounds',volume:21}]);
  x.sel=1;
  assert.match(show(x),/Kills per round 4 series · 43 rounds each.*Map 1 · 7 in 22 rounds/);
  x.list[0].splits[0].position=3;
  assert.match(show(x), /3 of 4 series/);
  x.list[2].splits[1].unit='minutes';
  assert.doesNotMatch(show(x), /Sample rate/);
});
test('CoD never pools modes or a mixture of respawn minutes and search rounds', () => {
  const x=input('cod','kills','Kills','map2');
  x.list.forEach(g=>g.splits=[{position:2,value:g.value,unit:'rounds',volume:10,mode:'Search & Destroy'}]);
  assert.match(show(x),/Kills per round 4 series/);
  Object.assign(x.list[1].splits[0],{mode:'Hardpoint',unit:'minutes'});
  assert.doesNotMatch(show(x),/Sample rate/);
  x.r.market.period=x.doc.history.scope='maps1_2';
  x.list.forEach(g=>g.splits.unshift({position:1,value:0,unit:'minutes',volume:8,mode:'Hardpoint'}));
  x.sel=2;
  assert.match(show(x),/Map 1 · Hardpoint · 0 in 8 min \/ Map 2 · Search &amp; Destroy · 15 in 10 rounds/);
  assert.doesNotMatch(show(x),/Sample rate/);
});
test('Soccer keeps regulation time explicit, excludes aggregate minutes, and separates match and prop prices', () => {
  const x=input('soccer','saves','Saves');
  x.doc.history.scope='regulation';
  x.doc.context={rows:[{group:'Team form (football-data)',label:'B · Shots on target for / against · last 5',value:'8 / 6'},
    {group:'Match market (exchange)',label:'Match market (Kalshi, mid)',value:'A win 51¢ · checked 2 min ago'},
    {group:'Regulation time averages',label:'Minutes · last 5',value:88.3}]};
  x.doc.market={available:true,p_over:0.8,p_under:0.5,source:'Wrong'};
  assert.match(show(x),/Regulation time history.*Shots on target 8 \/ 6.*Kalshi, mid.*51¢/i);
  assert.doesNotMatch(show(x),/Book-implied|Sample rate|88.3/);
  x.doc.context.rows[1].value='A win 51¢ · checked 29 min ago';
  x.r.offer.over={offered:false};
  x.doc.market.p_under=0.2;
  assert.doesNotMatch(show(x),/Book-implied|Kalshi/);
  x.r.history={scope:'first_half'};
  assert.equal(show(x),'');
  x.doc.history.scope='first_half';
  assert.equal(show(x),'');
});
test('Tennis reports only stated conditions. H2H count excludes pushes and is checked against the current line', () => {
  const x=input('tennis','aces','Aces','set1',10);
  x.doc.context={rows:[{group:'Match',label:'Surface',value:'Grass'}]};
  x.doc.h2h={opponent:'B',series:x.list,n:4,over:1,under:2,push:1};
  assert.match(show(x),/Closest below 7 .*On the line 10 1 push.*Closest above 15 .*vs B Over in 1 of 3 4 meetings · 1 push.*Match conditions Grass/);
  x.r.offer.line=x.line=10.5;
  assert.doesNotMatch(show(x),/vs B/);
  x.doc.context.rows=[];
  assert.doesNotMatch(show(x),/Match conditions/);
});
test('No data, unsupported scope, extra lines and unsafe labels cannot leak signals', () => {
  const x=pro('nba','points','Points','min');
  x.grade={factors:[{live:true,label:'Minutes',value:'questionable'}]};
  x.doc.market={available:true,p_over:0.2,p_under:0.8,source:'Unsafe'};
  x.r.player.name='<script>';
  x.r.extra=true;
  assert.match(show(x),/&lt;script&gt;/);
  assert.doesNotMatch(show(x),/Book-implied|Forecast inputs|questionable/);
  x.list=[];
  assert.equal(show(x),'');
});

test('CoD multi-map residual uses one denominator at a time, keeping other maps at their averages or selected kills', () => {
  const x=input('cod','kills','Kills','maps1_2',30);
  x.list.forEach((g,i)=>{
    g.value=24+2*i;
    g.splits=[{position:1,mode:'Hardpoint',volume:10,unit:'minutes',value:20+i},
      {position:2,mode:'Search & Destroy',volume:8,unit:'rounds',value:4+i}];
  });
  assert.match(show(x),/Pace by mode .*Sample 2.15 per minute 10 min · Line rate 2.45 per minute.*Sample 0.688 per round 8 rounds · Line rate 1.063 per round/);
  x.sel=0;
  assert.match(show(x),/Line rate 2.6 per minute.*Line rate 1.25 per round/);
  x.list[0].splits[0].mode='Control';
  assert.doesNotMatch(show(x),/Pace by mode/);
  x.list[0].splits[0].mode='Hardpoint';
  x.list[0].splits[0].volume=0;
  assert.doesNotMatch(show(x),/Pace by mode/);
  x.list[0].splits[0].volume=10;
  x.r.market.stat='k_d';
  assert.doesNotMatch(show(x),/Pace by mode/);
});
test('Tennis matches both stated conditions and excludes other formats and missing surfaces', () => {
  const x=input('tennis','aces','Aces');
  x.doc.context={rows:[{group:'Match',label:'Surface',value:'Clay'},{group:'Match',label:'Match format',value:'Best of 3 sets'}]};
  x.list.forEach((g,i)=>Object.assign(g,{surface:i===0?null:i===1?'Grass':'Clay',best_of:i===3?5:3}));
  assert.match(show(x),/Clay · Best of 3 sets 15 avg 1 of 4 matches/);
  x.doc.context.rows=[];
  assert.doesNotMatch(show(x),/Clay|Best of/);
});
