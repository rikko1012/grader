/* account-delete.js (delacct-1224; SCOUT_DELETE_ACCOUNT=0 takes it away): the way to "Delete account" (account_delete.py, /?account=delete). One quiet row at
   the foot of the account card in Tools (account.js), and one line under the sign-in gate for somebody signed in whose plan has ended: they
   never see Tools. A plain link, so it works before anything else on the page does. It writes nothing. */
(function () {
  'use strict';
  var V = window.ScoutV3, TO = '/?account=delete';
  if (!V) return;
  function link() { var a = document.createElement('a'); a.className = 'v3-del'; a.href = TO; a.textContent = 'Delete account'; return a; }
  function watch(el, run, options) {
    run();
    if (window.MutationObserver) new MutationObserver(run).observe(el, options);
  }
  V.onHub(function (hub) {
    var body = hub.querySelector('#hub-tools-body');
    watch(body || hub, function () {
      var card = hub.querySelector('#hub-tools-body .v3-acct');
      if (card && !card.querySelector('.v3-del')) card.appendChild(link());
    }, {childList: true, subtree: !body});
  });
  var gate = document.getElementById('gate');
  if (gate) watch(gate, function () {
    var out = !gate.hidden && gate.querySelector('a[href="/auth/logout"]');
    if (!out || gate.querySelector('.v3-del')) return;
    var line = document.createElement('div');
    line.className = 'small';
    line.appendChild(link());
    out.parentNode.insertAdjacentElement('afterend', line);
  }, {childList: true, attributes: true, attributeFilter: ['hidden']});
})();
