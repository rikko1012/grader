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
    return { v: v, doc: doc, rows: rows };                               /* rows: 0 = only read times moved */
  }

  /* the refresh button's answer: when each app was last read, from the read times on the boards themselves. b: {board: {read: {app: time}}} */
  function told(b, now, label, first) {
    var at = {}, names = [], ago = function (t) {
      var m = Math.max(0, Math.floor((now - t) / 60000));
      return m < 1 ? 'just now' : m < 120 ? m + ' min ago' : Math.floor(m / 60) + ' h ago';
    };
    Object.keys(b || {}).forEach(function (k) {
      var read = b[k] && b[k].read || {};
      Object.keys(read).forEach(function (a) { var t = Date.parse(read[a]); if (Number.isFinite(t) && t > (at[a] || 0)) at[a] = t; });
    });
    first.forEach(function (a) { if (at[a] && names.indexOf(a) < 0) names.push(a); });
    var rest = Object.keys(at).filter(function (a) { return names.indexOf(a) < 0; }), out = names.map(function (a, i) { return label(a) + (i ? ' ' : ' read ') + ago(at[a]); });
    if (rest.length === 1) out.push(label(rest[0]) + (out.length ? ' ' : ' read ') + ago(at[rest[0]]));
    else if (rest.length) out.push(rest.length + (out.length ? ' more' : '') + ' books, latest ' + ago(Math.max.apply(null, rest.map(function (a) { return at[a]; }))));
    return out.length ? out.join(', ') + '.' : '';
  }

  /* the asking. h (the hub's hooks): api, on() = a board or a card is on screen, keys() = the boards it shows, held(key) = the version the
     page holds, take(keys) = bring these up to date, wait(key) = not to be asked now (an answer was lost a moment ago, or the server
     cannot lead this version on), stop() = switched off, say, label, books() = the apps the refresh answer names first.
     One small question every few seconds for all boards on screen; none while the page is hidden, one at once on return. A board the
     server cannot lead on from (too old, restarted) waits for the page's ordinary timed read, so pages never all download at once. */
  function start(h) {
    if (live) return;
    var every = 5000, timer = 0, busy = false, off = false, fails = 0;
    live = true;
    function later(ms) {
      clearTimeout(timer);
      if (!off && !document.hidden) timer = setTimeout(tick, ms === undefined ? every * (1 + Math.random() * .3) : ms);
    }
    var last = null;                                          /* the newest answer: {q, at, d} */
    function ask() {
      var q = h.keys().map(encodeURIComponent).join(',');
      return h.api('live?on=' + q).then(function (d) { last = {q: q, at: performance.now(), d: d}; return d; });
    }
    async function tick() {
      if (busy || off || document.hidden) return;
      var keys = h.on() ? h.keys().filter(h.held) : [];
      if (!keys.length) return later();
      busy = true;
      try {
        var d = await ask(), b = d && d.b || {};
        fails = 0;
        if (d && d.every >= 1 && d.every <= 120) every = d.every * 1000;
        var due = keys.filter(function (k) { return b[k] && b[k].v !== h.held(k) && !h.wait(k); });
        if (due.length && !document.hidden) await h.take(due);
      } catch (e) {
        if (e && e.status === 404) { off = true; h.stop(); }             /* switched off on the server */
        fails++;
      }
      busy = false;
      later(fails ? Math.min(60000, every * Math.pow(2, fails)) * (1 + Math.random() * .3) : undefined);
    }
    document.addEventListener('visibilitychange', function () { if (document.hidden) clearTimeout(timer); else later(50); });
    window.addEventListener('online', function () { later(50); });
    root.ScoutLive.tell = function () {
      if (off || !h.keys().length) return Promise.resolve('');
      /* what the page was told in the last seconds is said at once; otherwise the server is asked */
      var known = last && last.q === h.keys().map(encodeURIComponent).join(',') && performance.now() - last.at < 10000;
      return (known ? Promise.resolve(last.d) : ask()).then(function (d) {
        var t = told(d && d.b, h.now(), h.label, h.books());
        if (t) h.say(t);
        return t;
      }, function () { return ''; });
    };
    later(1500);
  }
  var live = false;
  root.ScoutLiveSteps = { apply: apply, LISTS: LISTS, told: told };
  if (typeof module !== 'undefined' && module.exports) { module.exports = root.ScoutLiveSteps; return; }
  root.ScoutLive = { start: start };
  if (root.scoutLiveHooks) start(root.scoutLiveHooks);
})(typeof window !== 'undefined' ? window : globalThis);
