/* live-lines.js (live-1230, in the page only with SCOUT_LIVE_LINES=1): an open board takes the rows that moved every 15 to 20 seconds
   instead of waiting one or two minutes for the next whole board.

   The page keeps the last whole answer of each board beside the one it draws. The server's small steps (live_lines.py) make the next whole
   answer out of it, row for row what a download would have brought, and that answer goes in where a download goes in (R.readBoard) and is
   drawn by the hub's own load(): row, card and Add change together, and every rule about ended prices, started games and late answers is
   the page's own. A step that does not come, or does not fit, does nothing: the page's ordinary timed reads go on as they always did. */
(function (root) {
  'use strict';
  var LISTS = ['records', 'exchange_rows', 'novig_rows', 'comparison_rows'];
  var TIME = {
    seen: { get: function (r) { return r.offer.seen_at; }, set: function (r, v) { r.offer.seen_at = v; } },
    ends: { get: function (r) { return r.offer.expires_at; }, set: function (r, v) { r.offer.expires_at = v; } },
    /* a number on the board: the server names it as it was written ("1798013952.0"), the page has read it as 1798013952 */
    until: { get: function (r) { return r.inventory_until; }, set: function (r, v) { r.inventory_until = Number(v); }, key: Number },
    /* the end of a stake the board itself gives (grade_every): it moves with every read */
    stake: { get: function (r) { return r.scout ? r.scout.stake_until : undefined; },
      set: function (r, v) { r.scout = Object.assign({}, r.scout, { stake_until: Number(v) }); }, key: Number }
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
      var name = TIME[f].key || String, to = new Map((s[f] || []).map(function (p) { return [name(p[0]), p[1]]; })), own = new Map(s[f + '_x'] || []), n = 0;
      for (i = 0; i < s.n; i++) {
        if (gone[i] || !isRow(rows[i])) continue;
        var was = TIME[f].get(old[i]), v = own.has(i) ? own.get(i) : was == null ? undefined : to.get(name(was));
        if (v === undefined) continue;
        n++;
        if (!mine.has(rows[i])) { rows[i] = Object.assign({}, rows[i]); rows[i].offer = Object.assign({}, rows[i].offer); mine.add(rows[i]); }
        TIME[f].set(rows[i], v);
      }
      if (n !== s[f + '_n']) fail('times');                               /* a row whose time the page does not know by that name would keep an old end */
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
    var v = base.v, doc = base.doc, mine = new Set(), rows = 0;
    if (!Array.isArray(steps) || !steps.length) fail('steps');
    steps.forEach(function (st) {
      if (!st || st.from !== v || typeof st.to !== 'string') fail('version');
      var to = Object.assign({}, st.head || doc);
      LISTS.forEach(function (name) {
        var s = st.lists && st.lists[name], have = Array.isArray(doc[name]) ? doc[name] : [];
        if (s) {
          have = next(have, s, mine);
          rows += (s.put || []).length + (s.gone || []).length + (s.add || []).length;
        }
        if (Array.isArray(to[name])) to[name] = have; else if (have.length) fail('list');
      });
      doc = to; v = st.to;
    });
    return { v: v, doc: doc, rows: rows };
  }

  /* the page changes rows of its own answer (a price that ended, a game log that is over): never the ones kept here */
  function mine(doc) {
    var out = Object.assign({}, doc);
    if (out.coverage && typeof out.coverage === 'object') out.coverage = Object.assign({}, out.coverage);
    LISTS.forEach(function (k) {
      if (Array.isArray(out[k])) out[k] = out[k].map(function (r) { return !r || typeof r !== 'object' ? r : r.scout ? Object.assign({}, r, { scout: Object.assign({}, r.scout) }) : Object.assign({}, r); });
    });
    return out;
  }
  function version(etag) { return (/[0-9a-f]{24}/.exec(etag || '') || [null])[0]; }

  /* h (one line of upgrade-hub.js): R, H = the page's boards and the hub's state; load = its own refresh; sports() = the boards on screen
     that are not being read, [] when no board is */
  function start() {
    var h = root.scoutLiveHooks;
    if (!h || h.on) return;                                   /* this file and the hub load side by side: whoever is second starts it */
    h.on = true;
    var R = h.R, H = h.H, held = {}, ready = {}, parked = {}, every = 15000, timer = 0, busy = false, off = false, fails = 0;
    var WHOLE = 60000;            /* a followed board is still read whole this long after the page's own time for it */
    var whole = R.readBoard;
    /* the version the page shows, null when something is wrong with its board; base: the same one as it is kept here (a board that was read
       before the hub was there is not kept) */
    function shows(s) { var b = R.boards[s]; return b && b.at && !b.error && !b.early && !b.refreshFailed ? version(b.etag) : null; }
    function base(s) { var a = held[s]; return a && a.v === shows(s) ? a : null; }
    function read(sport, fetchBoard) {
      var n = ready[sport];
      delete ready[sport];
      if (n && !off && n.from === base(sport)) {
        held[sport] = { v: n.v, doc: n.doc, at: n.from.at };
        return Promise.resolve({ doc: mine(n.doc), etag: '"' + n.v + '"' });
      }
      return whole(sport, fetchBoard).then(function (got) {
        if (off || !got) return got;
        if (got.same) { if (base(sport)) held[sport].at = Date.now(); return got; }
        var v = version(got.etag);
        if (v && got.doc && Array.isArray(got.doc.records)) held[sport] = { v: v, doc: mine(got.doc), at: Date.now() }; else delete held[sport];
        return got;
      });
    }
    read.drain = function () { return whole.drain(); };
    R.readBoard = read;

    function later(ms) {
      clearTimeout(timer);
      if (!off && !document.hidden) timer = setTimeout(tick, ms === undefined ? every * (1 + Math.random() / 3) : ms);
    }
    function ask(q) {
      var ctl = new AbortController(), t = setTimeout(function () { ctl.abort(); }, 8000);
      return fetch('/api/upgrade/live?' + q, { signal: ctl.signal, credentials: 'same-origin', cache: 'no-store' }).then(function (r) {
        if (!r.ok) { var e = new Error('live ' + r.status); e.status = r.status; throw e; }
        return r.json();
      }).finally(function () { clearTimeout(t); });
    }
    function due() {
      return h.sports().filter(function (s) { var b = R.boards[s], v = shows(s); return v && !b.busy && !(b.retryAt > Date.now()) && parked[s] !== v; });
    }
    async function step(s) {
      var v = shows(s), d = await ask('board=' + encodeURIComponent(s) + '&since=' + v), from = base(s);
      if (d.same || d.wait || shows(s) !== v) return;
      if (!from && !d.full) { ready[s] = {}; return; }         /* it changed and is not kept here: read whole now, followed from then on */
      try {
        var n = d.full ? null : apply(from, d.steps);
        if (n && n.v === d.to) { ready[s] = { from: from, v: n.v, doc: n.doc }; return; }
      } catch (e) { /* a step that does not fit */ }
      parked[s] = v;                                          /* not asked about again before the page has read another version whole */
    }
    async function tick() {
      if (busy || off || document.hidden) return;
      busy = true;
      try {
        var list = due();
        if (list.length > 1) {
          var d = await ask('on=' + list.map(encodeURIComponent).join(','));
          if (d.every >= 5 && d.every <= 120) every = d.every * 1000;
          list = list.filter(function (s) { return d.b[s] && d.b[s] !== shows(s); });
        }
        await Promise.all(list.map(step));
        fails = 0;
      } catch (e) {
        fails++;
        if (e && e.status === 404) { off = true; held = {}; ready = {}; R.readBoard = whole; }             /* switched off on the server */
      }
      var now = due().filter(function (s) { return ready[s]; });
      if (now.length && !document.hidden) {
        var at = {};
        now.forEach(function (s) { at[s] = ready[s].from ? held[s].at : Date.now(); });
        try { await h.load(true, now, false, true); } catch (e) { /* the hub's own business */ }
        now.forEach(function (s) { if (H.polledAt[s]) H.polledAt[s] = Math.min(H.polledAt[s], at[s] + WHOLE); });
      }
      ready = {};
      busy = false;
      later(fails ? Math.min(120000, every * Math.pow(2, fails)) * (1 + Math.random() / 3) : undefined);
    }
    document.addEventListener('visibilitychange', function () { if (document.hidden) clearTimeout(timer); else later(1000 + Math.random() * 2000); });
    later();
  }
  root.ScoutLiveSteps = { apply: apply, LISTS: LISTS, mine: mine };
  if (typeof module !== 'undefined' && module.exports) { module.exports = root.ScoutLiveSteps; return; }
  root.ScoutLive = { start: start };
  start();
})(typeof window !== 'undefined' ? window : globalThis);
