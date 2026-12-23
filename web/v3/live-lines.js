/* live-1223 (SCOUT_LIVE_LINES): the page's half of live_lines.py. Plain data work: the board answer in hand (as the server sent it, parsed)
   plus the server's small steps = the next board answer, row for row what a full download would have brought. Nothing in hand is changed:
   a row that did not change is the same object, one that did is a new one. A step that does not fit throws, and the page then reads the
   whole board as it always did. */
(function (root) {
  'use strict';
  var LISTS = ['records', 'exchange_rows', 'novig_rows', 'comparison_rows'];
  var TIME = {
    seen: { get: function (r) { return r.offer.seen_at; }, set: function (r, v) { r.offer.seen_at = v; } },
    ends: { get: function (r) { return r.offer.expires_at; }, set: function (r, v) { r.offer.expires_at = v; } },
    until: { get: function (r) { return r.inventory_until; }, set: function (r, v) { r.inventory_until = Number(v); } }
  };
  function fail(why) { throw new Error('live step: ' + why); }
  var isInt = function (n) { return Number.isInteger(n) && n >= 0; };
  var isRow = function (r) { return !!r && typeof r === 'object' && !!r.offer; };

  function next(old, s, mine) {
    if (!isInt(s.n) || !isInt(s.m) || old.length !== s.n) fail('row count');
    var rows = old.slice(), gone = new Uint8Array(s.n), moved = new Uint8Array(s.n), i, k = 0, out = [];
    (s.gone || []).forEach(function (g) {
      if (!isInt(g[0]) || !isInt(g[1]) || g[0] + g[1] > s.n) fail('range');
      gone.fill(1, g[0], g[0] + g[1]);
    });
    (s.put || []).forEach(function (p) {
      if (!isInt(p[0]) || p[0] >= s.n || !isRow(p[1])) fail('row');
      rows[p[0]] = p[1]; mine.add(p[1]); gone[p[0]] = 2;                 /* complete as it is: the times below are not for it */
    });
    Object.keys(TIME).forEach(function (f) {
      if (!s[f] && !s[f + '_x']) return;
      var to = new Map(s[f] || []), own = new Map(s[f + '_x'] || []);
      for (i = 0; i < s.n; i++) {
        if (gone[i] || !isRow(rows[i])) continue;
        var was = TIME[f].get(old[i]), v = own.has(i) ? own.get(i) : was == null ? undefined : to.get(String(was));
        if (v === undefined) continue;
        if (!mine.has(rows[i])) { rows[i] = Object.assign({}, rows[i]); rows[i].offer = Object.assign({}, rows[i].offer); mine.add(rows[i]); }
        TIME[f].set(rows[i], v);
      }
    });
    /* add: [place, [new row, or the old place of a row the board now lists here]] */
    (s.add || []).forEach(function (a) {
      if (!isInt(a[0]) || !Array.isArray(a[1])) fail('position');
      a[1].forEach(function (x) { if (isInt(x)) { if (x >= s.n || gone[x] === 1 || moved[x]) fail('place'); moved[x] = 1; } else if (!isRow(x)) fail('row'); });
    });
    var stay = rows.filter(function (r, n) { return gone[n] !== 1 && !moved[n]; });
    (s.add || []).forEach(function (a) {
      while (out.length < a[0] && k < stay.length) out.push(stay[k++]);
      if (out.length !== a[0]) fail('position');
      a[1].forEach(function (x) { if (isInt(x)) out.push(rows[x]); else { mine.add(x); out.push(x); } });
    });
    while (k < stay.length) out.push(stay[k++]);
    if (out.length !== s.m) fail('new row count');
    return out;
  }

  /* base {v: version, doc: answer} + steps -> the next {v, doc} */
  function apply(base, steps) {
    var v = base.v, doc = base.doc, mine = new Set();
    if (!Array.isArray(steps) || !steps.length) fail('steps');
    steps.forEach(function (st) {
      if (!st || st.from !== v || typeof st.to !== 'string') fail('version');
      var to = Object.assign({}, st.head || doc);
      LISTS.forEach(function (name) {
        var s = st.lists && st.lists[name], have = Array.isArray(doc[name]) ? doc[name] : [];
        if (s) have = next(have, s, mine);
        if (Array.isArray(to[name])) to[name] = have; else if (have.length) fail('list');
      });
      doc = to; v = st.to;
    });
    return { v: v, doc: doc };
  }
  root.ScoutLiveSteps = { apply: apply, LISTS: LISTS };
  if (typeof module !== 'undefined' && module.exports) module.exports = root.ScoutLiveSteps;
})(typeof window !== 'undefined' ? window : globalThis);
