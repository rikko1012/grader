/* Member CS2 card. One lazy event read for all opponents and every filter.
   This surface never writes a pick, regrades a line or changes the map picker. */
(function () {
  'use strict';
  var V = window.ScoutV3;
  if (!V || !V.duoStats) return;
  var core = V.duoStats, num = core.num, esc = V.esc;
  var cache = new Map(), states = new Map(), last = null, ttl = 300000;
  var photoMaps = ['ancient','anubis','cache','dust2','inferno','mirage','nuke','overpass','train','vertigo'];
  function fmt(v, digs, unit) { return num(v) ? v.toFixed(digs) + (unit || '') : '—'; }
  function date(s, year) {
    var dt = new Date(s + 'T12:00:00Z');
    return dt.toLocaleDateString('en-US', {day:'numeric', month:'short', year:year?'numeric':undefined, timeZone:'UTC'});
  }
  function nMaps(n) { return n + (n === 1 ? ' map' : ' maps'); }
  function pairClass(i) { return i ? 'd-away' : 'd-home'; }
  function btn(k, val, label, on, extra) {
    return '<button type="button" data-duo="' + k + '" data-value="' + esc(String(val)) + '"' +
      (on == null ? '' : ' aria-pressed="' + String(!!on) + '"') + (extra || '') + '>' + label + '</button>';
  }
  function segment(label, kind, current, options) {
    return '<div class="d-seg" role="group" aria-label="' + label + '">' +
      options.map(function (pair) { return btn(kind,pair[0],pair[1],pair[0] === current); }).join('') + '</div>';
  }
  function dropdown(label, kind, current, options) {
    return '<label class="d-select"><select data-duo="' + kind + '" aria-label="' + label + '">' +
      options.map(function (pair) { return '<option value="' + esc(pair[0]) + '"' + (pair[0] === current?' selected':'')+'>'+esc(pair[1])+'</option>'; }).join('') +
      '</select></label>';
  }
  function mapImage(name) {
    var slug = name.toLowerCase().replace(/[^a-z0-9]/g,'');
    return photoMaps.indexOf(slug) < 0 ? '' :
      '<img loading="lazy" decoding="async" width="88" height="52" alt="" src="/v3/photo/map-' + slug + '-320.webp">';
  }
  function portrait(p, kind) {
    return '<span class="d-' + kind + '" aria-hidden="true" data-face="' + esc(p.id) + '" data-kind="' + kind + '">' +
      (kind === 'logo' ? '' : '<span>' + esc(p.name.substring(0,2).toUpperCase()) + '</span>') + '</span>';
  }
  function photos(ctx) {
    var again = V.pictureTries;                              /* faces.js: when a picture that failed is asked for again */
    if (!V.duoPhoto || !active(ctx) || !ctx.match) return;
    var roster = [ctx.match.player].concat(ctx.match.rivals.map(function (r) { return r.player; }));
    ctx.node.querySelectorAll('[data-face]').forEach(function (n) {
      var previous = n.querySelector('img');
      var p = roster.find(function (a) { return a.id === n.dataset.face; });
      if (!p) return;
      var img = V.duoPhoto(p.id,p.team), url = /^(logo|crest)$/.test(n.dataset.kind) ? img.logo : img.portrait;
      if (previous) {
        if (previous.getAttribute('src') === url) return;
        previous.remove();
        n.classList.remove('d-ready');
      }
      if (!url || !/^\/img\/[pt]\/cs2\/[1-9][0-9]{0,8}\.webp(?:\?v=[a-f0-9]{1,16})?$/i.test(url)) return;
      if (again.resting(url)) return;
      var before = again.tries(url);
      var im = document.createElement('img');
      im.alt = ''; im.decoding = 'async';
      im.onload = function () {
        if (im.parentNode !== n) return;
        delete n.dataset.missing;
        n.classList.add('d-ready');
      };
      im.onerror = function () {
        again.failed(url,before);
        if (im.parentNode !== n) return;
        n.dataset.missing = url;
        im.remove();
      };
      n.appendChild(im); im.src = url;
    });
  }
  function person(p,i) {
    // No role inference. Map counts come from the same deduplicated
    // 365-day data as this faceoff, independent of the form filters below.
    var context = p.role || (nMaps(p.maps.length) + (p.limited ? ' shown' : ' · 1 yr'));
    return '<div class="d-person ' + pairClass(i) + '">' + portrait(p,'crest') + portrait(p,'portrait') +
      '<div class="d-bio"><span class="d-team">' + portrait(p,'logo') + esc(p.team) + '</span><strong>' +
      esc(p.name) + '</strong><span class="d-role">' + esc(context) + '</span></div></div>';
  }
  function suggested(m) {
    if (m.shared) return m.shared + ' matchup';
    return m.gap == null ? 'Available opponent' : 'Similar style';
  }
  function stage(a, rival, match) {
    var b = rival.player, pairs = rival.h2h, count = pairs.length;
    var w = pairs.filter(function (p) { return p[0].won; }).length;
    var auto = match.rivals[0], sel = auto === rival, recent = match.rivals.filter(function (r) { return r.player.source === 'recent'; });
    var intro = sel ? suggested(rival) : 'Your matchup';
    return '<div class="d-stage">' +
      '<div class="d-tag">' + esc(intro) + '</div>' +
      '<div class="d-faceoff">' + person(a,0) +
      '<div class="d-score">' + (count ? '<span>Map wins</span><div><b class="d-home">'+ w +'</b><i>:</i><b class="d-away">' + (count-w) +
      '</b></div><small>Last 365 days</small>' : '<span>No maps</span><div><i>VS</i></div><small>Last 365 days</small>') + '</div>' + person(b,1) + '</div></div>' +
      '<div class="d-chooser"><div class="d-between"><strong>Choose opponent</strong>' +
      (sel ? '<span>' + esc(b.team) + ' · ' + match.rivals.length + ' of 5</span>' :
        btn('rival',auto.player.id,'Back to '+esc(auto.player.name),null,' class="d-link"')) + '</div>' +
      '<div class="d-roster" role="group" aria-label="Choose a player from ' + esc(b.team) + '">' +
      match.rivals.map(function (r) {
        var p = r.player, alt = p.source === 'recent';
        var meetings = r.h2h.length, label = p.role || (meetings ? meetings + ' H2H ' + (meetings === 1 ? 'map' : 'maps') : 'No H2H maps');
        return btn('rival',p.id,portrait(p,'mini')+'<b>'+esc(p.name)+(alt?'*':'')+'</b><small>'+esc(label)+'</small>',
          p.id === b.id,' aria-label="'+esc(p.name + ', ' + (p.role ? p.role + ', ' : '') + (alt?'latest lineup, ':'') + nMaps(meetings)+' against '+a.name)+'"');
      }).join('') + '</div>' +
      (recent.length ? '<p class="d-note">* From the ' + esc(date(recent[0].player.seen,false)) + ' lineup. Historical roster only.</p>' : '') +
      (match.rivals.length < 5 ? '<p class="d-note">Only linked opponents appear here.</p>' : '') +
      (sel && !rival.shared ? '<p class="d-note">' + (rival.gap == null ?
        'No role match and too few comparable maps to suggest a similar player.' :
        'Matched by play style over the last 90 days.') + '</p>' : '') +
      '</div>';
  }

  function replay(a, pairs, offer) {
    var s = core.atLine(pairs,offer);
    if (!s) return '';
    var label = a.name + ' at ' + offer.line + ' ' + (offer.stat === 'hs'?'headshots':'kills') + ' · ' + offer.label;
    return '<div class="d-replay"><b>' + esc(label) + '</b><p class="d-note">' +
      (s.totals.length ? '<strong>'+s.over+' over · '+s.under+' under'+(s.push?' · '+s.push+' push':'') + '</strong> at the current line. ' +
        'Totals, newest first · '+s.totals.join(', ')+'. ' : 'No complete matching periods. ') +
      s.totals.length+' of '+s.series+' series had both players on opposing sides with verified results for this period.</p></div>';
  }
  function meetings(a, b, pairs, state, offer) {
    if (!pairs.length) return '<div class="d-empty"><b>No opposing maps found</b><p>These players have no verified maps against each other in the past 365 days. Compare their individual form below.</p></div>';
    var summary = [0,1].map(function (i) { return core.summary(pairs.map(function (x) { return x[i]; })); });
    var k = state.hs ? 'hpm' : 'kpm', label = state.hs ? 'HS / map' : 'Kills / map';
    var stat = function (kind, title, digits) {
      var left = summary[0], right = summary[1], coverage = Math.min(left.sample[kind] == null ? left.n : left.sample[kind], right.sample[kind] == null ? right.n : right.sample[kind]);
      return '<span class="d-minirow"><b class="d-home">' + fmt(left[kind],digits) + '</b><span>' + title +
        (coverage < pairs.length ? ' · ' + (left.sample[kind] || 0) + '/' + (right.sample[kind] || 0) : '') + '</span><b class="d-away">' + fmt(right[kind],digits) + '</b></span>';
    };
    var series = new Set(pairs.map(function (m) { return m[0].match; })).size;
    return '<section class="d-meets"><div class="d-between"><h4>When they met</h4><span>' + nMaps(pairs.length) + ' · ' + series + ' series</span></div>' +
      '<div class="d-direct">' + stat(k,label,1) + stat('rating','Rating',2) + stat('adr','ADR',1) + '</div>' +
      '<details data-fold="games"' + (state.games?' open':'') + '><summary>Opposing map results</summary>' +
      replay(a,pairs,offer) + '<p class="d-note">Team scores and individual map totals over the past 365 days, including previous teams. Direct kills between players are unavailable.</p>' +
      '<div class="d-history"><div class="d-tablehead"><span>Map</span><span class="d-home">' + esc(a.name) + '</span><span>Score</span><span class="d-away">' + esc(b.name) + '</span></div>' +
      pairs.map(function (pair) {
        var m = pair[0], r = pair[1];
        function result(m, i) {
          return '<div><b class="'+pairClass(i)+'">'+m.k+'–'+m.d+'</b><small>' + fmt(m.hs,0) + ' HS</small><small>' + fmt(m.rating,2) + ' RTG</small></div>';
        }
        return '<div class="d-hrow"><div><span class="d-mapart">' + mapImage(m.map) + '</span><b>' + esc(m.map) + '</b><small>' + esc(date(m.date,true)) +
          '</small></div>' + result(m,0) + '<div class="d-scoreline"><strong class="' + (m.won?'d-home':'d-away') + '">' + m.score + '–' + m.against +
          '</strong><small>' + esc(r.opponentName) + ' vs ' + esc(m.opponentName) + '</small></div>' + result(r,1) + '</div>';
      }).join('') + '</div><p class="d-note">Player columns show kills–deaths, headshots and rating. Map wins belong to each player’s team.</p></details></section>';
  }

  function controls(players, state) {
    var allMaps = Array.from(new Set(players[0].maps.concat(players[1].maps).map(function (m) { return m.map; }))).sort();
    return '<div class="d-controls"><div class="d-between"><h4>Individual form</h4>' +
      segment('Time period','days',state.days,[[30,'30D'],[90,'90D'],[365,'1Y']]) + '</div>' +
      '<div class="d-filter">' + dropdown('Filter form by map','map',state.map,[['','All maps']].concat(allMaps.map(function (s) { return [s,s]; }))) +
      dropdown('Filter form by setting','scope',state.scope,[['','All matches'],['lan','LAN'],['online','Online'],['top','vs Top 30']]) + '</div>' +
      (state.scope === 'top' ? '<p class="d-note">Top 30 uses the opponent’s rank on the day before each match. Unranked and missing dates are excluded.</p>' : '') +
      '</div>';
  }
  function legend(players, stats) {
    return '<div class="d-legend">' + players.map(function (p,i) {
      return '<div class="' + pairClass(i) + '"><b>' + esc(p.name) + '</b><span>' + nMaps(stats[i].n) + ' · ' + stats[i].rounds.toLocaleString('en-US') + ' rounds</span></div>';
    }).join('') + '</div>';
  }
  /* The axes are raw units with a visible scale, not percentiles, win
     chances or grades. Extend each axis rather than clipping outliers. */
  var dims = {
    rating:['Rating',2,1.6], kpr:['Kills / round',2,1.1], adr:['ADR',1,115], kast:['KAST',1,100,'%'],
    multi:['Multi-kill rounds',3,.3], success:['Opening wins',1,100,'%'], entry:['Opening attempts',1,45,'%'],
    dpr:['Deaths / round',2,1], hsRate:['Headshot share',1,100,'%'], assists:['Assists / round',2,.5],
    flash:['Flash assists / round',3,.15], clutches:['Clutches / round',3,.06],
    kpm:['Kills / map',1,24], hpm:['Headshots / map',1,14], ct:['CT rating',2,1.6], t:['T rating',2,1.6],
    swing:['Round swing',2,6,'%'], kd:['K/D',2,2], ecoAdr:['Eco-adjusted ADR',1,115],
    ecoKills:['Eco kills / round',2,1]
  };
  var shorthand = {kpr:'KPR', multi:'Multi-kills', success:'Open wins', entry:'Openings', dpr:'DPR', hsRate:'HS %',
    assists:'Assists', flash:'Flash', clutches:'Clutches'};
  function ceiling(key,a,b) {
    return Math.max(dims[key][2], Math.ceil(Math.max(Math.abs(a || 0),Math.abs(b || 0))*100)/100);
  }
  function radar(stats, axes) {
    if (axes.some(function (k) { return !num(stats[0][k]) || !num(stats[1][k]); })) {
      return '<p class="d-note">The chart needs values on all six axes. Available stats are shown below.</p>';
    }
    function point(i, r) {
      var t = i * 2 * Math.PI / axes.length - Math.PI/2;
      return [(165 + r * Math.cos(t)).toFixed(2), (123 + r * Math.sin(t)).toFixed(2)];
    }
    function shape(arr, css) {
      return '<polygon class="' + css + '" points="' + arr.map(function (r,i) { return point(i,r).join(','); }).join(' ') + '"/>';
    }
    var limits = axes.map(function (k) { return ceiling(k,stats[0][k],stats[1][k]); });
    var grid = [1,.75,.5,.25].map(function (level) { return shape(axes.map(function () { return level*92; }), 'd-ring'); }).join('');
    var spokes = axes.map(function (key,i) {
      var p = point(i,92), l = point(i,109), align = i%3===0?'middle':(i<3?'start':'end');
      return '<line x1="165" y1="123" x2="'+p[0]+'" y2="'+p[1]+'"/><text x="'+l[0]+'" y="'+l[1]+'" text-anchor="'+align+'">' +
        esc(shorthand[key] || dims[key][0]) + '</text>';
    }).join('');
    return '<svg class="d-radar" viewBox="0 0 330 246" aria-hidden="true">' + grid + spokes + stats.map(function (s,i) {
      var radii = axes.map(function (k,j) { return 92 * s[k] / limits[j]; });
      return '<g class="' + pairClass(i) + '">' + shape(radii,'d-polygon') +
        radii.map(function (r,j) { var p = point(j,r); return '<circle cx="'+p[0]+'" cy="'+p[1]+'" r="2.8"/>'; }).join('') + '</g>';
    }).join('') + '</svg>';
  }
  function bars(stats, keys) {
    return '<div class="d-bars">' + keys.map(function (key) {
      var dim = dims[key], l = stats[0][key], r = stats[1][key], max = ceiling(key,l,r);
      function side(v,i) {
        return '<div class="'+pairClass(i)+'"><b>'+fmt(v,dim[1],dim[3])+'</b>' +
          (num(v) && key !== 'swing' ? '<span><i style="width:'+(100*v/max).toFixed(2)+'%"></i></span>' : '')+'</div>';
      }
      var n = stats.map(function (s) { return s.sample[key] == null ? s.n : s.sample[key]; });
      var note = n[0] < stats[0].n || n[1] < stats[1].n ? '<small>'+n[0]+' / '+n[1]+' maps</small>' : '';
      return '<div class="d-bar">' + side(l,0) + '<span>' + dim[0] + note + '</span>' + side(r,1) + '</div>';
    }).join('') + '</div>';
  }

  function performance(stats,state) {
    var axes = state.view === 'style' ? ['entry','hsRate','assists','flash','dpr','clutches'] : ['rating','kpr','multi','kast','success','adr'];
    var scale = axes.map(function (k) { return (shorthand[k] || dims[k][0])+' '+ceiling(k,stats[0][k],stats[1][k])+(dims[k][3] || ''); }).join(' · ');
    return '<section class="d-metrics">' + segment('Comparison metrics','view',state.view,[['impact','Performance'],['style','Play style']]) +
      '<div class="d-plot">' + radar(stats,axes) + bars(stats,axes) + '</div>' +
      '<details data-fold="more"' + (state.more?' open':'') + '><summary>Map averages, sides & economy</summary>' +
      bars(stats, state.hs ? ['hpm','kpm','ct','t','kd','swing','ecoAdr','ecoKills'] : ['kpm','hpm','ct','t','kd','swing','ecoAdr','ecoKills']) + '</details>' +
      '<details data-fold="definitions"' + (state.definitions?' open':'') + '><summary>How to read these stats</summary>' +
      '<p class="d-note">Scale from zero to the outer ring for each stat</p><p class="d-note">' + esc(scale) + '.</p>' +
      '<p class="d-note">Longer spokes show higher values. Play style describes tendencies. A high number of opening attempts or deaths doesn’t imply better play.</p>' +
      '<p class="d-note">KPR and DPR are kills and deaths per round. Multi-kills, clutches, assists and flash assists are per round. Opening attempts use all rounds. Opening wins use attempts. Headshot share uses kills with known headshot totals.</p>' +
      '<p class="d-note">ADR is damage per round. KAST is the share of rounds with a kill, assist, survival or trade. ADR, KAST and round swing are weighted by rounds. Ratings average rated maps. Economy adjustments use HLTV’s reported values.</p>' +
      '<p class="d-note">A dash means a metric is missing or undefined. Smaller samples appear below each metric, in left / right order.</p></details></section>';
  }

  function chart(rows,state,players) {
    var series = rows.map(function (ms) { return core.form(ms,state.trend); });
    var n = Math.max(series[0].length,series[1].length);
    var vals = series[0].concat(series[1]).map(function (x) { return x.value; }).filter(num);
    if (!vals.length || n < 2) return '<p class="d-note">A form trend needs at least six maps with this stat.</p>';
    var max = Math.max.apply(null,vals), min = Math.min.apply(null,vals);
    var pad = Math.max((max-min)*.16,state.trend === 'rating' ? .05 : .5);
    min = Math.max(0,min-pad); max += pad;
    var digs = state.trend === 'rating'?2:1;
    function x(i) { return (39 + 252 * i / (n-1)).toFixed(1); }
    function y(v) { return (108 - 93 * (v-min)/(max-min)).toFixed(1); }
    var index = n-1 - Math.min(n-1, state.back);
    var svg = '<svg aria-hidden="true" class="d-trend" viewBox="0 0 302 122">' +
      [min,(max+min)/2,max].map(function (v) { return '<line x1="39" x2="291" y1="'+y(v)+'" y2="'+y(v)+'"/><text x="32" y="'+y(v)+'" text-anchor="end">'+fmt(v,digs)+'</text>'; }).join('') +
      '<line class="d-cursor" x1="'+x(index)+'" x2="'+x(index)+'" y1="8" y2="115"/>' +
      series.map(function (ss,i) {
        var command = 'M', path = '', points = '';
        ss.forEach(function (m,j) {
          if (!num(m.value)) { command = 'M'; return; }
          var pos = n-ss.length+j;
          path += command + x(pos) + ' ' + y(m.value) + ' '; command = 'L';
          points += '<circle cx="'+x(pos)+'" cy="'+y(m.value)+'" r="'+(pos===index?'4.2':'1.7')+'"/>';
        });
        return '<g class="'+pairClass(i)+'"><path d="'+path+'"/>' + points + '</g>';
      }).join('') + '</svg>';
    var names = series.map(function (ss,i) {
      var m = ss[index-n+ss.length];
      return '<span class="'+pairClass(i)+'"><b>'+esc(players[i].name)+' · '+fmt(m && m.value,digs)+'</b><small>' +
        (m && num(m.value) ? 'Through ' + esc(date(m.end.date,false)) : 'No full window') + '</small></span>';
    }).join('');
    return '<div class="d-chart"><div class="d-legend" aria-live="polite">'+names+'</div>' + svg +
      '<input data-duo="timeline" type="range" min="0" max="'+(n-1)+'" step="1" value="'+index+'" aria-label="Choose a five-map window" aria-valuetext="'+(index === n-1?'Latest five maps':(n-1-index)+(n-1-index===1?' map ago':' maps ago'))+'">' +
      '<div class="d-between"><span>Earlier</span><span>Latest</span></div></div>';
  }
  function spread(players,stats) {
    var visible = stats[0].ratingDist.concat(stats[1].ratingDist);
    if (!visible.length) return '';
    var max = Math.max.apply(null,visible.concat([1.8]));
    function pos(value) { return (value/max*100).toFixed(3); }
    return '<div class="d-spread"><h4>Rating consistency</h4><p class="d-note">Each dot is a rated map. The band spans the middle half of ratings. A tighter band means less variation.</p>' +
      stats.map(function (s,i) {
        if (!s.ratingDist.length) return '<p class="d-note">'+esc(players[i].name)+' · No ratings</p>';
        return '<div class="'+pairClass(i)+'"><div class="d-between"><b>'+esc(players[i].name)+'</b><span>'+fmt(s.median,2)+' median · '+nMaps(s.ratingDist.length)+'</span></div>' +
          '<div class="d-strip" aria-hidden="true"><i style="left:'+pos(s.q1)+'%;width:'+pos(s.q3-s.q1)+'%"></i>' +
          s.ratingDist.map(function (v,j) { return '<u style="left:'+pos(v)+'%;top:'+(7+(j*7%5)*5)+'px"></u>'; }).join('') +
          '<b style="left:'+pos(s.median)+'%"></b></div><small>Middle 50% · '+fmt(s.q1,2)+'–'+fmt(s.q3,2)+'</small></div>';
      }).join('') + '</div>';
  }

  function form(players, rows, stats, state) {
    if (!stats[0].n && !stats[1].n) return '<div class="d-empty">No maps match this selection. ' + btn('reset','','Reset filters',null,' class="d-link"') + '</div>';
    return (!stats[0].n || !stats[1].n ? '<p class="d-note">Only '+esc(players[stats[0].n?0:1].name)+' has matching maps. Try a wider filter to compare both.</p>':'') +
      '<section class="d-research">' + legend(players,stats) +
      bars(stats,state.hs ? ['hpm','hsRate'] : ['kpm','kpr']) + performance(stats,state) + '</section>' +
      '<section class="d-path"><div class="d-between"><h4>Form trend</h4>' +
      segment('Trend stat','trend',state.trend,[['rating','Rating'],['k','Kills'],['hs','HS']]) + '</div>' +
      '<p class="d-note">Rolling five-map average. Each player’s latest map appears last, regardless of date.</p>' +
      '<div class="d-graph">' + chart(rows,state,players) + '</div>' + spread(players,stats) + '</section>';
  }
  function byMap(players, state) {
    var opts = {days:state.days,scope:state.scope};
    var lists = players.map(function (p) { return core.selection(p.maps,opts); });
    var names = Array.from(new Set(lists[0].concat(lists[1]).map(function (m) { return m.map; })));
    if (!names.length) return '';
    function each(list, name) { return core.summary(list.filter(function (m) { return m.map === name; })); }
    var mp = names.map(function (name) { return {name:name,a:each(lists[0],name),b:each(lists[1],name)}; });
    mp.sort(function (l,r) { return Math.min(r.a.n,r.b.n) - Math.min(l.a.n,l.b.n) || l.name.localeCompare(r.name); });
    function cell(s,i) {
      var v = state.hs ? s.hpm : s.kpm;
      return '<span class="'+pairClass(i)+'"><b>' + fmt(v,1) + '</b><small>' + nMaps(state.hs?s.sample.hpm:s.n) + '</small></span>';
    }
    return '<section class="d-pool"><div class="d-between"><h4>Map breakdown</h4><span>' + (state.hs ? 'Headshots' : 'Kills') + ' per map</span></div>' +
      '<p class="d-note">Choose a map to filter both players’ form. Your picks in Maps stay the same.</p>' +
      '<div class="d-poolhead"><b class="d-home">'+esc(players[0].name)+'</b><b class="d-away">'+esc(players[1].name)+'</b></div>' +
      mp.map(function (m) {
        return btn('map',m.name,cell(m.a,0)+'<span class="d-scene">'+mapImage(m.name)+'<b>'+esc(m.name)+'</b></span>'+cell(m.b,1),state.map===m.name);
      }).join('') + '</section>';
  }
  function active(ctx) { return ctx.node.__duo === ctx && ctx.node.isConnected; }
  function message(ctx, title, text, retry) {
    if (!active(ctx)) return;
    ctx.node.innerHTML = '<div class="d-empty" role="status"><b>'+esc(title)+'</b><p>'+esc(text)+'</p>' +
      (retry ? btn('retry','','Try again',null,' class="d-link"') : '') + '</div>';
    ctx.node.setAttribute('aria-busy','false');
  }
  function render(ctx) {
    if (!active(ctx)) return;
    var m = ctx.match, state = ctx.state, a = m.player;
    var rival = m.rivals.find(function (r) { return r.player.id === state.rival; }) || m.rivals[0];
    var b = rival.player, players = [a,b];
    if (state.map && !players.some(function (p) { return p.maps.some(function (r) { return r.map === state.map; }); })) state.map = '';
    var rows = players.map(function (p) { return core.selection(p.maps,state); });
    var stats = rows.map(core.summary);
    ctx.players = players; ctx.rows = rows;
    var html = '<div class="d-wrap">' +
      '<span class="d-sr" role="status">' + esc(a.name + ' versus ' + b.name + '. ' + nMaps(rival.h2h.length) + ' against each other. Individual samples ' + stats[0].n + ' and ' + stats[1].n + ' maps.') + '</span>' +
      stage(a,rival,m) + meetings(a,b,rival.h2h,state,ctx.offer) +
      controls(players,state) + form(players,rows,stats,state) + byMap(players,state) +
      '<p class="d-source">HLTV · Completed maps through '+esc(date(ctx.asOf,true))+'. ' +
      (a.limited || b.limited ? 'Limited to the most recent '+ctx.maxMaps+' maps per player. ' : '') +
      'Individual form includes all opponents in the selected sample. This comparison does not change the projection, side or stake.</p></div>';
    var mounted = ctx.node.querySelector(':scope > .d-wrap');
    if (mounted && V.player && V.player.updatePanel) {
      var template = document.createElement('template');
      template.innerHTML = html;
      V.player.updatePanel(mounted,template.content.firstElementChild);
    } else ctx.node.innerHTML = html;
    ctx.node.setAttribute('aria-busy','false');
    photos(ctx);
  }
  function bind(ctx) {
    var node = ctx.node;
    node.onclick = function (ev) {
      var t = ev.target.closest('button[data-duo]');
      if (!t || !node.contains(t) || !active(ctx)) return;
      if (t.dataset.duo === 'retry') { start(ctx,true); return; }
      change(ctx,t,true);
    };
    node.onchange = function (ev) {
      if (ev.target.matches('select[data-duo]')) change(ctx,ev.target,false);
    };
    node.oninput = function (ev) {
      var t = ev.target;
      if (!t.matches('[data-duo="timeline"]') || !active(ctx)) return;
      ctx.state.back = Number(t.max)-Number(t.value);
      var temp = document.createElement('div');
      temp.innerHTML = chart(ctx.rows,ctx.state,ctx.players);
      var parent = t.parentNode;
      parent.querySelector('svg').replaceWith(temp.querySelector('svg'));
      parent.querySelector('.d-legend').innerHTML = temp.querySelector('.d-legend').innerHTML;
      t.setAttribute('aria-valuetext',temp.querySelector('input').getAttribute('aria-valuetext'));
    };
  }
  function change(ctx,t,isButton) {
    var key = t.dataset.duo, val = isButton?t.dataset.value:t.value, s = ctx.state;
    if (isButton && t.getAttribute('aria-pressed') === 'true' && key !== 'map') return;
    var card = ctx.node.closest('#hub-detail'), before = t.getBoundingClientRect().top;
    ctx.node.querySelectorAll('details[data-fold]').forEach(function (n) { s[n.dataset.fold] = n.open; });
    if (key === 'reset') { s.map = ''; s.scope = ''; s.days = 365; }
    else if (key === 'days') s.days = Number(val);
    else if (key === 'map') s.map = isButton && s.map === val ? '' : val;
    else if (['scope','view','trend','rival'].indexOf(key)>=0) s[key] = val;
    else return;
    if (key !== 'view') s.back = 0;
    render(ctx);
    var target = Array.from(ctx.node.querySelectorAll('[data-duo]')).find(function (n) {
      return n.dataset.duo === key && (isButton ? n.tagName === 'BUTTON' && n.dataset.value === val && (!t.classList.contains('d-link') || n.ariaPressed === 'true') : n.tagName === 'SELECT');
    });
    if (key === 'rival' && t.classList.contains('d-link')) target = ctx.node.querySelector('.d-roster [aria-pressed=true]');
    if (!target) target = ctx.node.querySelector('select');
    if (target && target !== document.activeElement) target.focus({preventScroll:true});
    if (card && target && target.dataset.duo === key && !t.classList.contains('d-link')) {
      var shift = target.getBoundingClientRect().top - before;
      if (Math.abs(shift) > .5) card.scrollTop += shift;
    }
  }
  function remember(map,key,value,max) {
    map.delete(key); map.set(key,value);
    while (map.size > max) map.delete(map.keys().next().value);
    return value;
  }
  function request(ctx,force) {
    var key = ctx.event, found = cache.get(key);
    if (!force && found && Date.now() < found.until) return found.promise;
    var box = {until:Date.now()+ttl}, ac = typeof AbortController === 'function' ? new AbortController() : null;
    var timer;
    function read(owner) {
      if (ac) timer = setTimeout(function () { ac.abort(); },18000);
      return owner.fetcher.call(window,owner.url,{credentials:'same-origin',cache:'no-store',signal:ac?ac.signal:undefined});
    }
    // One server-requested retry stays inside the event's shared promise. Don't
    // re-open a closed tab, repeat a permanent failure or poll a busy source.
    box.promise = Promise.resolve().then(function () { return read(ctx); }).then(function (res) {
      var wait = res.status === 503 && res.headers && res.headers.get('Retry-After');
      if (!/^[1-8]$/.test(wait)) return res;
      if (timer) clearTimeout(timer);
      return new Promise(function (resolve) { setTimeout(resolve,Number(wait)*1000); }).then(function () {
        var owner = last;
        if (cache.get(key) !== box || document.hidden || !owner || !active(owner) ||
            owner.event !== key || !owner.url || !owner.fetcher || !owner.node.getClientRects().length) return res;
        return read(owner);
      });
    }).then(function (res) {
      if (!res.ok) { var e = new Error('compare'); e.status = res.status; throw e; }
      return res.json();
    }).then(function (d) {
      if (d.event !== ctx.event) throw new Error('mismatched event');
      return {asOf:d.asOf, maxMaps:d.maxMaps, players:core.decode(d)};
    }).then(function (data) {
      if (timer) clearTimeout(timer); return data;
    },function (err) {
      if (timer) clearTimeout(timer);
      if (cache.get(key) === box) cache.delete(key);
      throw err;
    });
    remember(cache,key,box,4);
    return box.promise;
  }
  function start(ctx,force) {
    if (!ctx.url || !ctx.pid || !ctx.event || !ctx.fetcher) {
      message(ctx,'Matchup not linked','The board needs a verified match and player for this comparison.',false);
      return;
    }
    ctx.node.setAttribute('aria-busy','true');
    ctx.node.innerHTML = '<div class="d-loading" role="status"><span>Matching opponents and shared maps…</span></div>';
    request(ctx,force).then(function (data) {
      if (!active(ctx)) return;
      ctx.match = core.matchups(data.players,ctx.pid);
      if (!ctx.match) {
        message(ctx,'No verified opponent','Head-to-head requires a matched opponent.',true);
        return;
      }
      ctx.asOf = data.asOf; ctx.maxMaps = data.maxMaps;
      render(ctx);
    }).catch(function (err) {
      if (err.status === 401 || err.status === 403) message(ctx,'Sign in again','Your session must be active to compare players.',true);
      else if (err.status === 404) message(ctx,'Offer unavailable','Return to the board to open an active line.',false);
      else message(ctx,'Comparison unavailable','Match history couldn’t load. Your card and map picks are unchanged.',true);
    });
  }
  function mount(node, r, url, fetcher) {
    var pid = r.player.id, eid = r.event.id, hs = /headshot|^hs$/i.test(r.market.stat || '');
    var offer = {stat:r.market.stat,period:r.market.period,bestOf:r.event.best_of,line:r.offer.line,label:r.market.period_label || r.market.period};
    var key = [eid,pid,hs].join('/'), sig = key + '|' + url + '|' + JSON.stringify(offer);
    if (node.__duo && node.__duo.sig === sig) return;
    var s = states.get(key) || {rival:'',days:90,map:'',scope:'',hs:hs,view:'impact',trend:hs?'hs':'rating',back:0};
    remember(states,key,s,24);
    var ctx = {node:node,sig:sig,event:eid,pid:pid,fetcher:fetcher,state:s,offer:offer,
      url:url && url.replace('/player-maps?', '/player-compare?')};
    node.__duo = ctx;
    last = ctx;
    node.setAttribute('role','region');
    node.setAttribute('aria-label','Player head-to-head');
    bind(ctx); start(ctx,false);
  }
  V.duos = {mount:mount, photosReady:function () { if (last) photos(last); }};
})();
