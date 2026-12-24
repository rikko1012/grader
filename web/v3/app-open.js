/* app-open.js (app-native-1223): the last sport, app and tab are back when the installed app opens. app-live.js keeps them on this phone
   (localStorage "scout-app-place") while the member uses the app; this file puts them into the address before anything reads it, so the
   page asks for the right board from its first request. Left less than twenty minutes ago (app-like.js, "scout-app-left"), the sport is the
   one the member was on, and app-like.js puts row, search and card back once the first rows are there.
   It runs once per opening, and only when the app was opened plainly ("/" or
   "/#/board"): a shared link, a Home Screen shortcut, a sign-in step or a page that is loaded again keeps its own address.
   ui_v3 puts it into the head of the iPhone app's page (everything after this comment); a page opened from the home screen has it
   from the script bundle. */
(function () {
  'use strict';
  var L = location, p = null, left = null, first = false, at = '', chosen = '', mine = window.scoutMySports === true;
  if (!/(?:^|\s)PropGraderApp\/1\.0(?:\s|$)/.test(navigator.userAgent) && navigator.standalone !== true) return;
  try {
    first = !sessionStorage.getItem('scout-app-on');
    sessionStorage.setItem('scout-app-on', '1');
    p = JSON.parse(localStorage.getItem('scout-app-place') || 'null');
    /* my-sports-1223 (window.scoutMySports, ui_v3._app_copy: SCOUT_MY_SPORTS): the board opens on the member's first sport, or on the
       one they were reading less than half an hour ago */
    var my = mine && JSON.parse(localStorage.getItem('scout-my-sports') || 'null');
    if (my && my.v && my.v.length) {
      p = p && typeof p === 'object' ? p : {at: 'board', book: 'all'};
      p.sport = chosen = my.last && Date.now() - my.t >= 0 && Date.now() - my.t < 1800000 ? my.last : my.v[0];
    }
    left = JSON.parse(localStorage.getItem('scout-app-left') || 'null');
    if (!left || typeof left !== 'object' || !(Date.now() - left.at >= 0 && Date.now() - left.at < 1200000)) left = null;
    if (left && p && typeof p === 'object' && typeof left.sport === 'string' && /^[a-z0-9]{2,12}$/.test(left.sport)) { p.sport = left.sport; if (chosen) chosen = left.sport; }
  } catch (e) { return; }
  if (!first || !p || typeof p !== 'object' || L.pathname !== '/' || L.search || !/^(?:#\/board)?$/.test(L.hash) || document.getElementById('u-hub')) return;
  window.scoutAppLeft = left;
  window.scoutPlainOpen = true;   /* the address below gets a sport: the page still knows it was opened plainly (the sports question, the first sport of the account) */
  var sport = /^[a-z0-9]{2,12}$/.test(p.sport) ? p.sport : '', tab = /^(?:slip|build|tracked)$/.test(p.sub) ? p.sub : 'slip';
  var AT = {board: '#/board', moves: '#/board?v3=moves', differ: '#/board?v3=differ', moneylines: '#/tools?v3=moneylines', ev: '#/ev', arb: '#/arb', books: '#/books',
    picks: '#/picks', slips: '#/slips?tab=' + tab};
  at = AT.hasOwnProperty(p.at) ? AT[p.at] : '';
  if (!at || !sport && p.at === 'board') return;
  if (sport) at += (at.indexOf('?') < 0 ? '?' : '&') + 'sport=' + sport;
  try {
    /* the hub's own memory of the board for this visit: only the picked app comes back, never a search or a filter */
    if (/^scout-board-state:/.test(p.key) && /^[a-z][a-z0-9_]{0,31}$/.test(p.book) && !sessionStorage.getItem(p.key)) sessionStorage.setItem(p.key, JSON.stringify({book: p.book}));
    history.replaceState(history.state, '', at);
  } catch (e) { return; }
  if (chosen) window.scoutOpenSport = chosen;      /* the sport it opened on because the member chose it */
  window.scoutAppPlace = p;
})();
