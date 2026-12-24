/* The ad's own utm tags go on to the checkout and to the tour, and nothing else of the address does (web/tour/plans.js has the same
   rule). Runs after the page's own script, so /save50 has already put its code on the Monthly links. */
(function () {
  'use strict';
  var tags = location.search.slice(1).split('&').filter(function (p) { return /^utm_(source|medium|campaign|term|content)=/.test(p); }).join('&');
  if (tags) [].forEach.call(document.querySelectorAll('a[href*="whop.com/checkout/"],a[href^="/pay?"],a[href="/tour"]'), function (a) {
    var h = a.getAttribute('href');
    a.setAttribute('href', h + (h.indexOf('?') < 0 ? '?' : '&') + tags);
  });
})();
