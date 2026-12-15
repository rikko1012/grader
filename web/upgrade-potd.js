/* potd-1 (owner 2026-12-09: "Add a POTD tab to each sport like how we post POTD's on x and TikTok").
   Served at /upgrade/potd.js and added to the member pages ONLY while SCOUT_POTD is on (server.potd_page); off, nothing here exists.
   Display only: every value comes from /api/upgrade/potd - the pick potd.py froze for the day from a saved forecast (player, line,
   side, stat, letter, model estimate, projection, the grader's own one-line read, start time in Central time) and, once final, its
   result. Nothing is graded, ranked or chosen here; no units, no returns, no running record.
   The view sits inside the hub (#hub-center) as the Moneylines view does (web/v3/views.js): it opens on the hub's Tools section
   (#/tools?v3=potd) and covers it, so the hub's own routes, history and sections keep working. Entries: the v3 header ("POTD"), the
   More sheet and the classic hub's sidebar. One IIFE; a failure here leaves every page as it was. */
(function () {
  'use strict';
  if (window.scoutPotd) return;
  window.scoutPotd = true;
  var D = document, root = D.documentElement;
  var API = '/api/upgrade/potd', HASH = '#/tools?v3=potd', TOKEN = new URLSearchParams(location.search).get('token');
  var ORDER = ['cs2', 'lol', 'dota', 'nba', 'nfl', 'soccer', 'tennis'];
  var DASH = '—';
  var ST = {doc: null, at: 0, loading: false, err: false, sport: null, on: false};
  var sec = null, list = null;
  function $(id) { return D.getElementById(id); }
  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]; }); }
  function num(x) { return typeof x === 'number' && isFinite(x); }
  function pct(p) { return num(p) ? (p * 100).toFixed(1) + '%' : DASH; }
  function fmt(x) { return num(x) ? (Math.round(x * 10) / 10).toString() : DASH; }
  function side(s) { return s === 'over' ? 'Over' : s === 'under' ? 'Under' : DASH; }
  function v3() { return !!root.dataset.uiV3; }
  function initials(n) { var w = String(n || '').trim().split(/\s+/).filter(Boolean); return w.length ? (w.length > 1 ? w[0][0] + w[w.length - 1][0] : w[0].slice(0, 2)).toUpperCase() : ''; }
  function dayLabel(d) {
    var t = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(d || ''));
    if (!t) return '';
    var x = new Date(Date.UTC(+t[1], +t[2] - 1, +t[3], 12));
    return x.toLocaleDateString('en-US', {weekday: 'short', month: 'short', day: 'numeric', timeZone: 'UTC'});
  }

  /* ---------------------------------------------------------------- styles (scoped to the view) */
  var CSS = [
    '#potd-section{--pd-acc:#4CC8F0;--pd-bg:var(--sc-s1,var(--u-panel,#171b20));--pd-bg2:var(--sc-s2,var(--u-panel2,#20262e));--pd-line:var(--sc-edge,var(--u-line,#2b323c));',
    '--pd-text:var(--sc-text,var(--u-text,#f4f6fa));--pd-muted:var(--sc-muted,var(--u-muted,#b3becb));--pd-good:var(--sc-good,#5BD69A);--pd-poor:var(--sc-poor,#F0787A);',
    'font-family:Outfit,system-ui,sans-serif;color:var(--pd-text);padding:20px 24px 40px;max-width:980px}',
    '#potd-section[data-sport=nba]{--pd-acc:#F2924A}#potd-section[data-sport=nfl]{--pd-acc:#4FCF86}#potd-section[data-sport=soccer]{--pd-acc:#4CC7A0}',
    '#potd-section[data-sport=tennis]{--pd-acc:#C9E86A}#potd-section[data-sport=lol]{--pd-acc:#D8B46A}#potd-section[data-sport=dota]{--pd-acc:#E8705A}',
    'html[data-theme=light] #potd-section{--pd-acc:#00799A}html[data-theme=light] #potd-section[data-sport=nba]{--pd-acc:#B4500F}html[data-theme=light] #potd-section[data-sport=nfl]{--pd-acc:#0F7A3E}',
    'html[data-theme=light] #potd-section[data-sport=soccer]{--pd-acc:#047857}html[data-theme=light] #potd-section[data-sport=tennis]{--pd-acc:#4D7C0F}html[data-theme=light] #potd-section[data-sport=lol]{--pd-acc:#8A6516}html[data-theme=light] #potd-section[data-sport=dota]{--pd-acc:#B4361F}',
    '#u-hub.potd-on #hub-tools-section{display:none!important}#u-hub.potd-on #v3-ml-section{display:none!important}#u-hub.potd-on #hub-center>.h-top{display:none!important}',
    '#potd-section[hidden]{display:none!important}',
    '#potd-section .pd-head{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;flex-wrap:wrap;margin:0 0 16px}',
    '#potd-section .pd-eyebrow{font:600 11px/1 "DM Mono",ui-monospace,monospace;letter-spacing:.14em;text-transform:uppercase;color:var(--pd-acc)}',
    '#potd-section h1{font:600 30px/1.1 Outfit,system-ui,sans-serif;letter-spacing:-.02em;margin:6px 0 0;color:var(--pd-text)}',
    '#potd-section .pd-tabs{display:flex;gap:6px;flex-wrap:wrap;margin:0 0 18px}',
    '#potd-section .pd-tab{appearance:none;border:1px solid var(--pd-line);background:var(--pd-bg);color:var(--pd-muted);font:500 13px/1 Outfit,system-ui;padding:9px 14px;border-radius:999px;cursor:pointer;min-height:36px}',
    '#potd-section .pd-tab[aria-pressed=true]{color:var(--pd-text);border-color:var(--pd-acc);background:color-mix(in srgb,var(--pd-acc) 16%,var(--pd-bg));box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--pd-acc) 40%,transparent)}',
    '#potd-section .pd-tab i{display:inline-block;width:6px;height:6px;border-radius:50%;background:var(--pd-acc);margin-left:7px;vertical-align:middle}',
    '#potd-section .pd-card{position:relative;overflow:hidden;border-radius:18px;padding:24px;background:',
    'radial-gradient(120% 140% at 100% 0%,color-mix(in srgb,var(--pd-acc) 26%,transparent) 0%,transparent 55%),',
    'linear-gradient(160deg,color-mix(in srgb,var(--pd-acc) 10%,var(--pd-bg2)) 0%,var(--pd-bg) 60%);border:1px solid color-mix(in srgb,var(--pd-acc) 35%,var(--pd-line));',
    'box-shadow:0 1px 0 rgba(255,255,255,.05) inset,0 30px 60px -40px color-mix(in srgb,var(--pd-acc) 60%,transparent)}',
    '#potd-section .pd-card::before{content:"";position:absolute;left:0;top:0;bottom:0;width:4px;background:linear-gradient(180deg,var(--pd-acc),color-mix(in srgb,var(--pd-acc) 20%,transparent))}',
    '#potd-section .pd-top{display:flex;align-items:center;gap:16px}',
    '#potd-section .pd-face{position:relative;flex:none;width:72px;height:72px;border-radius:50%;display:grid;place-items:center;overflow:hidden;',
    'background:color-mix(in srgb,var(--pd-acc) 22%,var(--pd-bg2));border:2px solid color-mix(in srgb,var(--pd-acc) 55%,transparent);font:600 22px/1 Outfit,system-ui;color:var(--pd-text)}',
    '#potd-section .pd-face img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;opacity:0;transition:opacity .2s}#potd-section .pd-face img.is-in{opacity:1}',
    '#potd-section .pd-who{min-width:0;flex:1}#potd-section .pd-name{font:600 26px/1.1 Outfit,system-ui;letter-spacing:-.02em;margin:0;overflow-wrap:anywhere;color:var(--pd-text)}',
    '#potd-section .pd-sub{color:var(--pd-muted);font-size:13px;margin-top:4px}',
    '#potd-section .pd-grade{flex:none;min-width:64px;height:64px;padding:0 10px;border-radius:14px;display:grid;place-items:center;font:600 30px/1 Outfit,system-ui;',
    'color:#05121A;background:linear-gradient(150deg,color-mix(in srgb,var(--pd-acc) 80%,#fff),var(--pd-acc));box-shadow:0 10px 24px -12px var(--pd-acc)}',
    'html[data-theme=light] #potd-section .pd-grade{color:#fff}',
    /* qa-1210 tools-9: the OS light theme with no saved choice (html without data-theme, tokens.css) takes the same light accents;
       they keyed on the attribute only, so the eyebrow read #4CC8F0 on white (1.8:1) */
    '@media (prefers-color-scheme: light){html:not([data-theme]) #potd-section{--pd-acc:#00799A}html:not([data-theme]) #potd-section[data-sport=nba]{--pd-acc:#B4500F}',
    'html:not([data-theme]) #potd-section[data-sport=nfl]{--pd-acc:#0F7A3E}html:not([data-theme]) #potd-section[data-sport=soccer]{--pd-acc:#047857}',
    'html:not([data-theme]) #potd-section[data-sport=tennis]{--pd-acc:#4D7C0F}html:not([data-theme]) #potd-section[data-sport=lol]{--pd-acc:#8A6516}',
    'html:not([data-theme]) #potd-section[data-sport=dota]{--pd-acc:#B4361F}html:not([data-theme]) #potd-section .pd-grade{color:#fff}}',
    '#potd-section .pd-empty small{display:block;margin-top:8px;font-size:13px;color:var(--pd-muted)}#potd-section .pd-empty b{color:var(--pd-text);font-weight:600}',
    '#potd-section .pd-pick{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap;margin:22px 0 4px}',
    '#potd-section .pd-side{font:600 44px/1 Outfit,system-ui;letter-spacing:-.03em;color:var(--pd-acc)}',
    '#potd-section .pd-line{font:600 44px/1 Outfit,system-ui;letter-spacing:-.03em;font-variant-numeric:tabular-nums}',
    '#potd-section .pd-stat{font:500 18px/1.2 Outfit,system-ui;color:var(--pd-text)}',
    '#potd-section .pd-proof{margin-top:14px;border-top:1px solid var(--pd-line);font-size:14px;line-height:1.5}',
    '#potd-section .pd-proof summary{cursor:pointer;min-height:44px;padding-top:11px;box-sizing:border-box;font-weight:650;color:var(--pd-text)}',
    '#potd-section .pd-proof summary:focus-visible{outline:2px solid var(--pd-acc);outline-offset:3px}',
    '#potd-section .pd-proof p{margin:3px 0 8px;color:var(--pd-muted)}#potd-section .pd-proof b{font-weight:650;color:var(--pd-text);font-variant-numeric:tabular-nums}',
    '#potd-section .pd-dots{display:flex;gap:4px;width:100%;max-width:300px;margin:7px 0 9px}',
    '#potd-section .pd-dots i{flex:1;height:6px;border-radius:2px;background:var(--pd-muted);opacity:.35}',
    '#potd-section .pd-dots i.is-for{opacity:1;background:var(--pd-acc)}',
    '#potd-section .pd-tiles{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin:18px 0 0}',
    '#potd-section .pd-tile{background:color-mix(in srgb,var(--pd-bg2) 85%,transparent);border:1px solid var(--pd-line);border-radius:12px;padding:12px 14px}',
    '#potd-section .pd-tile span{display:block;font:500 11px/1.2 "DM Mono",ui-monospace,monospace;letter-spacing:.08em;text-transform:uppercase;color:var(--pd-muted)}',
    '#potd-section .pd-tile b{display:block;font:600 22px/1.2 Outfit,system-ui;margin-top:6px;font-variant-numeric:tabular-nums}',
    '#potd-section .pd-bar{height:4px;border-radius:4px;background:var(--pd-line);margin-top:8px;overflow:hidden}#potd-section .pd-bar i{display:block;height:100%;background:var(--pd-acc)}',
    '#potd-section .pd-maps,#potd-section .pd-read{margin:14px 0 0;font-size:14px;line-height:1.5;color:var(--pd-text)}',
    '#potd-section .pd-maps b,#potd-section .pd-read b{font:600 11px/1 "DM Mono",ui-monospace,monospace;letter-spacing:.1em;text-transform:uppercase;color:var(--pd-acc);margin-right:8px}',
    '#potd-section .pd-foot{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-top:18px;padding-top:14px;border-top:1px solid var(--pd-line);color:var(--pd-muted);font-size:12px}',
    '#potd-section .pd-res{font:600 13px/1 Outfit,system-ui;padding:7px 12px;border-radius:999px;border:1px solid var(--pd-line)}',
    '#potd-section .pd-res.is-w{color:var(--pd-good);border-color:color-mix(in srgb,var(--pd-good) 45%,transparent);background:color-mix(in srgb,var(--pd-good) 12%,transparent)}',
    '#potd-section .pd-res.is-l{color:var(--pd-poor);border-color:color-mix(in srgb,var(--pd-poor) 45%,transparent);background:color-mix(in srgb,var(--pd-poor) 12%,transparent)}',
    '#potd-section .pd-copy{appearance:none;cursor:pointer;font:600 13px/1 Outfit,system-ui;padding:10px 14px;border-radius:10px;border:1px solid var(--pd-acc);background:transparent;color:var(--pd-text);min-height:38px}',
    '#potd-section .pd-copy:hover{background:color-mix(in srgb,var(--pd-acc) 14%,transparent)}',
    '#potd-section .pd-empty{border:1px dashed var(--pd-line);border-radius:16px;padding:28px 22px;color:var(--pd-muted);font-size:15px;background:var(--pd-bg)}',
    '#potd-section h2{font:600 15px/1.2 Outfit,system-ui;margin:28px 0 10px;color:var(--pd-text)}',
    '#potd-section .pd-recent{list-style:none;margin:0;padding:0;border:1px solid var(--pd-line);border-radius:14px;overflow:hidden;background:var(--pd-bg)}',
    '#potd-section .pd-recent li{display:grid;grid-template-columns:92px minmax(0,1fr) 46px 64px;gap:10px;align-items:center;padding:11px 14px;border-top:1px solid var(--pd-line);font-size:13px}',
    '#potd-section .pd-recent li:first-child{border-top:0}#potd-section .pd-recent .pd-d{color:var(--pd-muted);font-variant-numeric:tabular-nums}',
    '#potd-section .pd-recent .pd-g{font-weight:600;text-align:center}#potd-section .pd-recent .pd-r{text-align:right;font-weight:600}',
    '#potd-section .pd-recent .pd-r.is-w{color:var(--pd-good)}#potd-section .pd-recent .pd-r.is-l{color:var(--pd-poor)}',
    '#potd-section .pd-rule{margin:22px 0 0;color:var(--pd-muted);font-size:12px;line-height:1.5;max-width:720px}',
    '@media (max-width:640px){#potd-section{padding:14px 12px 96px}#potd-section h1{font-size:24px}#potd-section .pd-card{padding:18px 16px;border-radius:16px}',
    '#potd-section .pd-face{width:56px;height:56px;font-size:18px}#potd-section .pd-name{font-size:21px}#potd-section .pd-grade{min-width:52px;height:52px;font-size:24px;border-radius:12px}',
    '#potd-section .pd-side,#potd-section .pd-line{font-size:34px}#potd-section .pd-tiles{grid-template-columns:repeat(2,minmax(0,1fr))}#potd-section .pd-tiles .pd-tile:last-child{grid-column:1/-1}',
    '#potd-section .pd-recent li{grid-template-columns:74px minmax(0,1fr) 34px 46px;padding:10px 12px;font-size:12.5px}}',
    '.h-sidebar nav [data-potd-open]{appearance:none}',
    '.sc-v3-bar .sc-nav [data-potd-nav][aria-current=page]{color:var(--sc-text)}'
  ].join('');
  function style() {
    if ($('potd-style')) return;
    var s = D.createElement('style'); s.id = 'potd-style'; s.textContent = CSS; D.head.appendChild(s);
  }

  /* ---------------------------------------------------------------- data */
  function load(force) {
    if (ST.loading || (!force && ST.doc && Date.now() - ST.at < 60000)) return;
    ST.loading = true;
    var h = TOKEN ? {'X-Admin-Token': TOKEN} : {};
    fetch(API, {credentials: 'same-origin', headers: h}).then(function (r) {
      if (!r.ok) throw new Error('potd ' + r.status);
      return r.json();
    }).then(function (d) {
      ST.loading = false; ST.err = false; ST.doc = d; ST.at = Date.now();
      paint();
    }, function () { ST.loading = false; ST.err = true; paint(); });
  }
  var IDX = {};
  function pics(sport) {
    if (!v3() || IDX[sport] !== undefined || !/^(cs2|nba|nfl|soccer|tennis)$/.test(sport)) return;
    IDX[sport] = null;
    fetch('/img/index/' + sport + '.json', {credentials: 'same-origin'}).then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) { if (d && d.p) { IDX[sport] = d; paint(); } }, function () { /* the monogram stays */ });
  }
  function photo(sport, c) {
    var d = IDX[sport];
    if (d && d.p) {
      var id = c.player_id != null && Object.prototype.hasOwnProperty.call(d.p, String(c.player_id)) ? String(c.player_id) : (d.n && d.n[c.player]) || '';
      var f = id && d.p[id];
      if (f && f[0]) return f[0];
    }
    if (!v3() && (sport === 'nba' || sport === 'nfl')) {          /* the classic hub's own ESPN headshot (upgrade.js faceHtml) */
      var m = /:espn:(\d+)$/.exec(String(c.player_id || ''));
      if (m) return 'https://a.espncdn.com/i/headshots/' + sport + '/players/full/' + m[1] + '.png';
    }
    return '';
  }

  /* ---------------------------------------------------------------- markup */
  function resClass(r) { return r === 'W' ? ' is-w' : r === 'L' ? ' is-l' : ''; }
  function explain(c) {
    var e = c.selection;
    if (!e || !num(e.eligible) || !num(e.rank)) return '';
    var total = e.eligible, n = e.decisions, k = e.support;
    var title = total === 1 ? 'One qualifying line' : 'Ranked ' + e.rank + ' of ' + total;
    var out = '<details class="pd-proof"><summary>Why this pick?</summary><p><b>' + esc(title) +
      '</b> on the standard board at posting. ' + (e.rank > 1 ? 'Higher-ranked lines failed the final check. ' : '') +
      (e.restricted ? 'Risk checks reduced the original stake.' : 'The pick cleared all stake checks.') + '</p>';
    if (num(n) && num(k) && n <= 10 && n > 0 && k >= 0 && k <= n) {
      var marks = '';
      for (var i = 0; i < n; i++) marks += '<i' + (i < k ? ' class="is-for"' : '') + '></i>';
      out += '<p>At this line, <b>' + esc(k) + ' of ' + esc(n) + '</b> recent decisions went ' +
        side(c.side) + '.' + (e.pushes ? ' ' + esc(e.pushes) + (e.pushes === 1 ? ' push excluded.' : ' pushes excluded.') : '') +
        '</p><div class="pd-dots" aria-hidden="true">' + marks + '</div>';
    }
    if (e.group_n && num(e.group_n)) out += '<p>Ranking used <b>' + esc(e.group_n) +
      '</b> settled lines in the same stat, map count, side and probability range.</p>';
    if (num(e.p_push) && e.p_push > 0) out += '<p>Estimated push chance <b>' + esc(pct(e.p_push)) +
      '</b>. A push does not count as a win.</p>';
    return out + '<p>PrizePicks sets the payout for the complete entry.</p></details>';
  }
  function cardHtml(s, c) {
    var img = photo(s.sport, c);
    var who = [c.team && c.opponent ? c.team + ' vs ' + c.opponent : c.matchup, c.competition].filter(Boolean).join(' · ');
    var tiles = '<div class="pd-tile"><span>Model estimate</span><b>' + pct(c.p) + '</b><div class="pd-bar" aria-hidden="true"><i style="width:' + (num(c.p) ? Math.round(c.p * 100) : 0) + '%"></i></div></div>' +
      '<div class="pd-tile"><span>Projection</span><b>' + fmt(c.projection) + '</b></div>' +
      '<div class="pd-tile"><span>Starts</span><b>' + esc(c.start_ct || DASH) + '</b></div>';
    var copy = c.post ? '<button type="button" class="pd-copy" data-potd-copy>Copy post</button>' : '';
    var res = c.result ? '<span class="pd-res' + resClass(c.result) + '">' + esc(c.result === 'W' ? 'Won' : c.result === 'L' ? 'Lost' : c.result) + (num(c.actual) ? ' · ' + esc(fmt(c.actual)) : '') + '</span>' : '';
    return '<article class="pd-card" aria-label="Pick of the Day">' +
      '<div class="pd-top"><div class="pd-face" aria-hidden="true">' + esc(initials(c.player)) + (img ? '<img alt="" src="' + esc(img) + '" referrerpolicy="no-referrer" decoding="async" data-potd-img>' : '') + '</div>' +
      '<div class="pd-who"><p class="pd-name">' + esc(c.player) + '</p><div class="pd-sub">' + esc(who) + '</div></div>' +
      (c.grade ? '<div class="pd-grade" aria-label="Grade ' + esc(c.grade) + '">' + esc(c.grade) + '</div>' : '') + '</div>' +
      '<div class="pd-pick"><span class="pd-side">' + side(c.side) + '</span><span class="pd-line">' + esc(fmt(c.line)) + '</span><span class="pd-stat">' + esc(c.stat_words || c.stat_label || '') + '</span></div>' +
      '<div class="pd-tiles">' + tiles + '</div>' +
      (c.maps && c.maps.length ? '<p class="pd-maps"><b>Maps</b>' + c.maps.map(esc).join(' / ') + '</p>' : '') +
      (c.read ? '<p class="pd-read"><b>Read</b>' + esc(c.read) + '</p>' : '') +
      explain(c) +
      '<div class="pd-foot"><span>' + esc(c.platform_label || 'PrizePicks') + ' · ' + esc(dayLabel(c.day)) + '</span>' + res + copy + '</div></article>';
  }
  function recentHtml(s) {
    if (!s.recent || !s.recent.length) return '';
    return '<h2>Last ' + s.recent.length + (s.recent.length === 1 ? ' pick' : ' picks') + '</h2><ul class="pd-recent">' + s.recent.map(function (c) {
      return '<li><span class="pd-d">' + esc(dayLabel(c.day)) + '</span><span>' + esc(c.player) + ' · ' + side(c.side) + ' ' + esc(fmt(c.line)) + ' ' + esc(c.stat_words || c.stat_label || '') + '</span>' +
        '<span class="pd-g">' + esc(c.grade || DASH) + '</span><span class="pd-r' + resClass(c.result) + '">' + esc(c.result || DASH) + '</span></li>';
    }).join('') + '</ul>';
  }
  /* qa-1210 tools-9: an empty sport says when its next pick is chosen (potd.py next_pick_at: 2 h before the first match of the next
     Central day the board lists for it), so a new tab never reads as unfinished. No time sent (no listed match, or the window is
     open and no line qualifies yet): the fixed rule alone. */
  function nextAt(iso) {
    var d = new Date(iso);
    if (isNaN(d) || d.getTime() <= Date.now()) return '';
    var key = function (x) { return x.getFullYear() + '-' + x.getMonth() + '-' + x.getDate(); };
    var now = new Date(), tmr = new Date(now.getTime() + 86400000);
    var t = d.toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'});
    return key(d) === key(now) ? 'today at ' + t : key(d) === key(tmr) ? 'tomorrow at ' + t : d.toLocaleDateString([], {weekday: 'short', month: 'short', day: 'numeric'}) + ' at ' + t;
  }
  function emptyHtml(s) {
    var at = s.next_pick_at ? nextAt(s.next_pick_at) : '';
    var why = {stake: 'Current graded lines have no approved stake.', none: 'No upcoming standard lines are listed.',
      standard: 'Only special lines are up. We check standard lines for this pick.', checks: 'No standard line currently meets all the checks.'};
    return '<div class="pd-empty" role="status">No Pick of the Day for ' + esc(s.label) + ' right now.' +
      (why[s.waiting] ? '<small>' + esc(why[s.waiting]) + '</small>' :
        at ? '<small>We check eligible lines from <b>' + esc(at) + '</b>, two hours before the first game with standard lines.</small>'
        : '<small>We check for a qualified line from two hours before the first game with standard lines.</small>') + '</div>';
  }
  function current() {
    var d = ST.doc, ss = (d && d.sports) || [];
    if (!ss.length) return null;
    var s = ss.filter(function (x) { return x.sport === ST.sport; })[0];
    if (!s) {
      var b = D.querySelector('#hub-sports [aria-pressed="true"]'), hs = b && b.getAttribute('data-id');
      s = ss.filter(function (x) { return x.sport === hs; })[0] || ss.filter(function (x) { return x.today; })[0] || ss[0];
      ST.sport = s.sport;
    }
    return s;
  }
  function paint() {
    if (!sec || sec.hidden) return;
    var d = ST.doc;
    if (!d) { list.innerHTML = '<div class="pd-empty" role="status">' + (ST.err ? 'Pick of the Day could not be loaded. Try again in a moment.' : 'Loading Pick of the Day…') + '</div>'; return; }
    var s = current();
    var ss = (d.sports || []).slice().sort(function (a, b) { return ORDER.indexOf(a.sport) - ORDER.indexOf(b.sport); });
    sec.querySelector('.pd-tabs').innerHTML = ss.map(function (x) {
      return '<button type="button" class="pd-tab" data-potd-sport="' + esc(x.sport) + '" aria-pressed="' + (s && x.sport === s.sport) + '">' + esc(x.label) + (x.today ? '<i aria-hidden="true"></i>' : '') + '</button>';
    }).join('');
    if (!s) { list.innerHTML = '<div class="pd-empty" role="status">No Pick of the Day right now.</div>'; return; }
    sec.setAttribute('data-sport', s.sport);
    pics(s.sport);
    list.innerHTML = (s.today ? cardHtml(s, s.today) : emptyHtml(s)) + recentHtml(s);
    list.querySelectorAll('img[data-potd-img]').forEach(function (im) {
      if (im.complete && im.naturalWidth) im.classList.add('is-in');
      im.addEventListener('load', function () { im.classList.add('is-in'); });
      im.addEventListener('error', function () { im.remove(); });
    });
    sec.querySelector('.pd-rule').textContent = d.rule || '';
  }

  /* ---------------------------------------------------------------- the view inside the hub */
  function hubBtn(id) { return D.querySelector('#u-hub .h-sidebar [data-hub="section"][data-id="' + id + '"]'); }
  function toolsSec() { return $('hub-tools-section'); }
  function onHash() { return /^#\/tools\?(?:.*&)?v3=potd(?:&|$)/.test(location.hash); }
  var opening = false;
  function build(h) {
    var center = h.querySelector('#hub-center');
    if (!center || $('potd-section')) return;
    style();
    sec = D.createElement('section');
    sec.id = 'potd-section'; sec.hidden = true; sec.setAttribute('aria-labelledby', 'potd-title');
    sec.innerHTML = '<div class="pd-head"><div><span class="pd-eyebrow">Grader · every sport</span><h1 id="potd-title" tabindex="-1">Pick of the Day</h1></div></div>' +
      '<div class="pd-tabs" role="group" aria-label="Sport"></div><div class="pd-list"></div><p class="pd-rule"></p>';
    center.appendChild(sec);
    list = sec.querySelector('.pd-list');
    sec.addEventListener('click', function (e) {
      var b = e.target.closest('[data-potd-sport]');
      if (b) { ST.sport = b.getAttribute('data-potd-sport'); paint(); return; }
      if (e.target.closest('[data-potd-copy]')) copyPost(e.target.closest('[data-potd-copy]'));
    });
    entries(h);
  }
  function copyPost(btn) {
    var s = current(), t = s && s.today && s.today.post;
    if (!t) return;
    var done = function () { btn.textContent = 'Copied'; setTimeout(function () { btn.textContent = 'Copy post'; }, 1600); };
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(t).then(done, function () { fallback(t); done(); });
    else { fallback(t); done(); }
  }
  function fallback(t) {
    var a = D.createElement('textarea'); a.value = t; a.setAttribute('readonly', ''); a.style.position = 'fixed'; a.style.opacity = '0';
    D.body.appendChild(a); a.select(); try { D.execCommand('copy'); } catch (e) { /* nothing to copy into */ } a.remove();
  }
  function entries(h) {
    var nav = h.querySelector('.h-sidebar nav'), board = hubBtn('board');
    if (nav && !nav.querySelector('[data-potd-open]')) {
      var b = D.createElement('button'); b.type = 'button'; b.setAttribute('data-potd-open', ''); b.textContent = 'POTD';
      if (board && board.nextSibling) nav.insertBefore(b, board.nextSibling); else nav.appendChild(b);
    }
    var more = $('hub-more');
    if (more && !more.querySelector('[data-potd-open]')) {
      var m = D.createElement('button'); m.type = 'button'; m.setAttribute('data-potd-open', ''); m.textContent = 'Pick of the Day';
      more.insertBefore(m, more.firstChild);
    }
    var bar = D.querySelector('.sc-v3-bar .sc-nav');
    if (bar && !bar.querySelector('[data-potd-nav]')) {
      var a = D.createElement('a'); a.className = 'sc-nav__a'; a.setAttribute('data-potd-nav', ''); a.href = HASH; a.textContent = 'POTD';
      var first = bar.querySelector('[data-v3-nav="board"]');
      if (first && first.nextSibling) bar.insertBefore(a, first.nextSibling); else bar.appendChild(a);
      new MutationObserver(mark).observe(bar, {subtree: true, attributes: true, attributeFilter: ['aria-current']});
    }
  }
  /* the v3 header marks the hub section on screen (Tools under this view): POTD is marked instead while it is open */
  var marking = false;
  function mark() {
    if (marking) return;
    marking = true;
    try {
      var bar = D.querySelector('.sc-v3-bar .sc-nav');
      if (bar) {
        var me = bar.querySelector('[data-potd-nav]'), tools = bar.querySelector('[data-v3-nav="tools"]');
        if (me && ST.on && me.getAttribute('aria-current') !== 'page') me.setAttribute('aria-current', 'page');
        else if (me && !ST.on && me.hasAttribute('aria-current')) me.removeAttribute('aria-current');
        if (ST.on && tools && tools.getAttribute('aria-current')) tools.removeAttribute('aria-current');
      }
      /* set only on a change: an attribute write is a mutation even when the value is the same, and the header observer calls mark() */
      D.querySelectorAll('#u-hub .h-sidebar [data-potd-open]').forEach(function (b) { var v = ST.on ? 'page' : 'false'; if (b.getAttribute('aria-current') !== v) b.setAttribute('aria-current', v); });
      if (ST.on) { var t = D.querySelector('#u-hub .h-sidebar [data-hub="section"][data-id="tools"]'); if (t && t.getAttribute('aria-current') !== 'false') t.setAttribute('aria-current', 'false'); }
    } finally { marking = false; }
  }
  function show(on, focus) {
    var h = $('u-hub');
    if (!h || !sec) return;
    on = !!on && !!toolsSec() && !toolsSec().hidden;
    ST.on = on;
    h.classList.toggle('potd-on', on);
    if (sec.hidden === on) sec.hidden = !on;
    mark();
    if (on) {
      paint(); load(false);
      if (focus) { var t = $('potd-title'); if (t) t.focus({preventScroll: true}); var c = $('hub-center'); if (c) c.scrollTop = 0; window.scrollTo(0, 0); }
    }
  }
  function open() {
    var tools = hubBtn('tools');
    if (!tools) { location.assign(location.pathname + HASH); return; }
    opening = true;
    try { if (toolsSec() && toolsSec().hidden) tools.click(); } finally { opening = false; }
    var want = location.pathname + location.search + HASH;
    if (!onHash()) { try { history.pushState(null, '', want); } catch (e) { /* history blocked */ } }
    show(true, true);
  }
  function route() { setTimeout(function () { show(onHash()); }, 0); }
  function mount(h) {
    build(h);
    new MutationObserver(function (ms) {
      var sw = null;
      ms.forEach(function (m) { if (m.type === 'attributes' && m.target.id === 'hub-tools-section') sw = m.target.hidden ? 'off' : 'on'; });
      if (sw === 'off' && ST.on) show(false);
      else if (sw === 'on' && !ST.on && onHash()) show(true);
      entries(h);
    }).observe(h, {subtree: true, childList: true, attributes: true, attributeFilter: ['hidden']});
    route();
  }
  D.addEventListener('click', function (e) {
    var o = e.target.closest && e.target.closest('[data-potd-open],[data-potd-nav]');
    if (o) {
      if (e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      e.preventDefault(); e.stopPropagation();
      var more = $('hub-more'); if (more && !more.hidden && o.closest('#hub-more')) { var mt = $('hub-more-toggle'); if (mt) mt.click(); }
      open();
      return;
    }
    if (!ST.on || opening) return;
    var nav = e.target.closest && e.target.closest('#u-hub [data-hub="section"], #u-hub [data-hub="view"], #u-hub [data-hub="close"], .sc-v3-bar [data-v3-nav], .sc-v3-tabs [data-v3-nav], .sc-v3-bar [data-v3="search"], #sc-v3-more a, #sc-v3-more button');
    if (nav) setTimeout(function () {
      if (!onHash()) show(false);
      else if (nav.getAttribute('data-id') === 'tools' || nav.getAttribute('data-v3-nav') === 'tools') { try { history.replaceState(null, '', location.pathname + location.search + '#/tools'); } catch (x) { /* blocked */ } show(false); }
    }, 0);
  }, true);
  window.addEventListener('hashchange', route);
  window.addEventListener('popstate', route);
  function boot() {
    var h = $('u-hub');
    if (h) { mount(h); return; }
    var mo = new MutationObserver(function () { var x = $('u-hub'); if (x && x.querySelector('#hub-center')) { mo.disconnect(); mount(x); } });
    mo.observe(D.body, {childList: true, subtree: true});
  }
  if (D.readyState === 'loading') D.addEventListener('DOMContentLoaded', boot); else boot();
  /* the v3 header is added by the shell after this script may have run: add the entry when it appears */
  new MutationObserver(function () { var h = $('u-hub'); if (h && !D.querySelector('.sc-v3-bar [data-potd-nav]') && D.querySelector('.sc-v3-bar .sc-nav')) entries(h); })
    .observe(D.body, {childList: true});
})();
