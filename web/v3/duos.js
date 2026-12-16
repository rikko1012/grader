/* CS2 player comparisons. Deliberately independent of forecasts, sides and stake rules.
   Expose the same calculations to the browser and offline regression tests. */
(function (root) {
  'use strict';
  var dayMs = 86400000;
  function num(x) { return typeof x === 'number' && isFinite(x); }
  function sum(rows, key) { return rows.reduce(function (v, m) { return v + m[key]; }, 0); }
  function div(a, b) { return b > 0 ? a / b : null; }
  function withFields(rows, fields) {
    return rows.filter(function (r) { return fields.every(function (k) { return num(r[k]); }); });
  }
  function quantile(sorted, fraction) {
    if (!sorted.length) return null;
    var i = (sorted.length - 1) * fraction, l = Math.floor(i);
    return sorted[l] + (sorted[Math.ceil(i)] - sorted[l]) * (i - l);
  }

  function decode(doc) {
    var epoch = Date.parse(doc.asOf);
    if (!Array.isArray(doc.players) || !doc.players.length || !isFinite(epoch)) return [];
    return doc.players.map(function (p) {
      var seen = new Map(), maps = [];
      p.maps.forEach(function (raw) {
        var m = {};
        doc.fields.forEach(function (k, i) { m[k] = raw[i]; });
        m.age = (epoch - Date.parse(m.date)) / dayMs;
        m.key = m.match + '/' + m.mapId;
        if (!(m.age >= 0 && m.age < 365) || !m.match || !m.mapId || !m.map || !m.team || !m.opponent ||
            m.team === m.opponent || 'hltv:' + m.match === doc.event || !num(m.k) || !num(m.d) ||
            !num(m.score) || !num(m.against) || m.k < 0 || m.d < 0 ||
            Math.max(m.score, m.against) < 13 || Math.abs(m.score - m.against) < 2) return;
        m.rounds = m.score + m.against;
        m.won = m.score > m.against;
        if (num(m.ok) && num(m.od)) m.openings = m.ok + m.od;
        if (!num(m.hs) || m.hs < 0 || m.hs > m.k) m.hs = null;
        seen.set(m.key, seen.has(m.key) ? null : m);
      });
      seen.forEach(function (v) { if (v) maps.push(v); });
      maps.sort(function (a, b) { return a.age - b.age || b.match - a.match || (b.number || 0) - (a.number || 0); });
      return {id: String(p.id), name: p.name, team: p.team, role: p.role, source: p.source, seen: p.seen, limited: p.limited, maps: maps};
    });
  }
  function opposing(a, b) {
    var idx = new Map(), pairs = [];
    b.forEach(function (m) { idx.set(m.key, m); });
    a.forEach(function (l) {
      var r = idx.get(l.key);
      if (r && l.date === r.date && l.map === r.map && l.team === r.opponent && l.opponent === r.team &&
          l.score === r.against && l.against === r.score &&
          (!l.statsId || !r.statsId || l.statsId === r.statsId) &&
          (!l.number || !r.number || l.number === r.number)) pairs.push([l, r]);
    });
    return pairs;
  }
  /* Compare a CURRENT line to the selected player's own historical totals.
     Both players must have opposed each other on EVERY numbered map in
     the stated period. Missing headshots, substitutions and pushes are
     distinct. This is never a historical pick record or settlement. */
  function atLine(pairs, offer) {
    if (!num(offer.line) || offer.line < 0 || ['kills','hs'].indexOf(offer.stat)<0) return null;
    var count = {map1:1,maps12:2,maps123:3}[offer.period];
    if (!count || (count>1 && Number(offer.bestOf)!==3)) return null;
    var key = offer.stat === 'hs'?'hs':'k', matches = new Map(), over = 0, under = 0, totals = [];
    pairs.forEach(function (pair) {
      var left = pair[0], right = pair[1];
      if (!matches.has(left.match)) matches.set(left.match,[]);
      if (!left.number || right.number !== left.number || !left.statsId || !right.statsId ||
          (count>1 && (!left.bo3 || !right.bo3))) return;
      matches.get(left.match).push(left);
    });
    matches.forEach(function (maps) {
      var total = 0;
      for (var i=1;i<=count;i++) {
        var pos = maps.filter(function (m) { return m.number === i; });
        if (pos.length !== 1 || !num(pos[0][key]) || pos[0].team !== maps[0].team || pos[0].opponent !== maps[0].opponent) return;
        total += pos[0][key];
      }
      totals.push(total);
      if (total > offer.line) over++;
      else if (total < offer.line) under++;
    });
    return {over:over,under:under,push:totals.length-over-under,totals:totals,series:matches.size};
  }
  function selection(maps, opts) {
    return maps.filter(function (m) {
      return m.age < opts.days && (!opts.map || m.map === opts.map) &&
        (opts.scope !== 'lan' || m.lan === true) && (opts.scope !== 'online' || m.lan === false) &&
        (opts.scope !== 'top' || (m.rank >= 1 && m.rank <= 30));
    });
  }

  function summary(rows) {
    var n = rows.length, k = sum(rows, 'k'), d = sum(rows, 'd'), rounds = sum(rows, 'rounds');
    var s = {n:n, rounds:rounds, k:k, d:d, kpr:div(k, rounds), dpr:div(d, rounds), kd:div(k, d),
      kpm:div(k, n), wins:rows.filter(function (m) { return m.won; }).length, sample:{}};
    function subset(keys, fn) {
      var a = withFields(rows, keys);
      keys.forEach(function (k) { s.sample[k] = a.length; });
      fn(a);
    }
    subset(['hs'], function (a) {
      s.hs = a.length ? sum(a, 'hs') : null;
      s.hsRate = div(100 * s.hs, sum(a, 'k')); s.hpm = div(s.hs, a.length);
      s.sample.hsRate = s.sample.hpm = a.length;
    });
    subset(['openings'], function (a) {
      s.entry = div(100 * sum(a, 'openings'), sum(a, 'rounds'));
      s.success = div(100 * sum(a, 'ok'), sum(a, 'openings'));
      s.sample.entry = s.sample.success = a.length;
    });
    ['adr','kast','ecoAdr','swing'].forEach(function (k) {
      subset([k], function (a) {
        s[k] = div(a.reduce(function (v, m) { return v + m[k] * m.rounds; }, 0), sum(a, 'rounds'));
      });
    });
    ['assists','flash','multi','clutches','ecoKills'].forEach(function (k) {
      subset([k], function (a) { s[k] = div(sum(a, k), sum(a, 'rounds')); });
    });
    ['rating','ct','t'].forEach(function (k) {
      subset([k], function (a) { s[k] = div(sum(a, k), a.length); });
    });
    var dist = rows.map(function (m) { return m.rating; }).filter(num).sort(function (a,b) { return a-b; });
    s.ratingDist = dist; s.median = quantile(dist, .5); s.q1 = quantile(dist, .25); s.q3 = quantile(dist, .75);
    return s;
  }

  /* A single captain may also be listed as a lurker, support or AWPer.
     Prefer the primary role, then the secondary role. No role is inferred
     from output. Recent style breaks ties only with enough observed maps. */
  function roles(label) {
    var l = String(label || '').toLowerCase(), out = [];
    if (/\bigl\b|in.game leader/.test(l)) out.push('IGL');
    if (/\bstar\b/.test(l)) out.push('Star');
    if (/lurk/.test(l)) out.push('Lurker');
    if (/awp/.test(l)) out.push('AWPer');
    if (/entry|opener/.test(l)) out.push('Entry');
    if (/support/.test(l)) out.push('Support');
    if (/rifl/.test(l)) out.push('Rifler');
    return out;
  }
  function styleGap(x, y) {
    if (Math.min(x.n, y.n) < 8) return null;
    var scales = {kpr:.18, dpr:.16, entry:12, assists:.15, hsRate:22};
    var all = Object.keys(scales).filter(function (key) {
      return num(x[key]) && num(y[key]) && (x.sample[key] == null || Math.min(x.sample[key],y.sample[key]) >= 8);
    });
    if (all.length < 3) return null;
    return all.reduce(function (gap,key) { return gap + Math.abs(x[key]-y[key])/scales[key]; },0) / all.length;
  }
  function matchups(players, id) {
    var p = players.find(function (a) { return a.id === String(id) && a.source === 'board'; });
    if (!p) return null;
    var tags = roles(p.role), stats = summary(selection(p.maps, {days:90}));
    var rivals = players.filter(function (r) { return r.team !== p.team && r.id !== p.id; }).map(function (r) {
      var other = roles(r.role), shared = tags.find(function (t) { return other.indexOf(t) >= 0; });
      var gap = styleGap(stats, summary(selection(r.maps, {days:90})));
      var order = shared ? 2 * tags.indexOf(shared) + (other[0] === shared ? 0 : 1) : (gap == null ? 21 : 20);
      return {player:r, shared:shared, order:order, gap:gap, h2h:opposing(p.maps, r.maps)};
    });
    rivals.sort(function (l, r) {
      return l.order - r.order || (l.player.source === 'board' ? 0 : 1) - (r.player.source === 'board' ? 0 : 1) ||
        (l.gap == null ? 1e6 : l.gap) - (r.gap == null ? 1e6 : r.gap) ||
        r.h2h.length - l.h2h.length || r.player.maps.length - l.player.maps.length || Number(l.player.id)-Number(r.player.id);
    });
    return rivals.length && rivals.length <= 5 ? {player:p, rivals:rivals} : null;
  }
  function form(maps, key) {
    // Latest 20 rolling five-map means. Never bridge a missing value.
    var values = [];
    for (var j = 0; j < Math.min(20, maps.length - 4); j++) {
      var group = maps.slice(j,j+5);
      var avg = withFields(group,[key]).length === 5 ? sum(group,key)/5 : null;
      values.push({value:avg, end:group[0]});
    }
    return values.reverse();
  }
  var api = {decode:decode, selection:selection, summary:summary, opposing:opposing, atLine:atLine, roles:roles,
    matchups:matchups, form:form, num:num, quantile:quantile};
  if (root && root.ScoutV3) root.ScoutV3.duoStats = api;
  else if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? null : window);
