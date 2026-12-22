/* /start v2 (start_v2.py): the sport tabs, "Show n more", the phone Join bar and the page's own event counter. The counter sends
   anonymous events to this site only (landing_funnel.py keeps daily totals); with Global Privacy Control or Do Not Track on it
   sends nothing. Join stays a plain link: nothing here stops or changes a click. */
(function () {
  var d = document, B = d.body;
  var quiet = !!(navigator.globalPrivacyControl || navigator.doNotTrack === '1' || window.doNotTrack === '1');
  function send(e, pos, plan) {
    if (quiet || !navigator.sendBeacon) return;
    try {
      navigator.sendBeacon('/api/landing_funnel', JSON.stringify({e: e, v: B.getAttribute('data-v') || 'v2',
        a: B.getAttribute('data-angle') || 'none', pos: pos || '', plan: plan || ''}));
    } catch (x) {}
  }
  d.addEventListener('click', function (ev) {
    var a = ev.target && ev.target.closest ? ev.target.closest('[data-ev]') : null;
    if (a) send(a.getAttribute('data-ev'), a.getAttribute('data-pos'), a.getAttribute('data-plan'));
  }, true);
  function seen() { send('view'); }
  if (d.visibilityState === 'hidden') {
    d.addEventListener('visibilitychange', function once() {
      if (d.visibilityState === 'hidden') return;
      d.removeEventListener('visibilitychange', once);
      seen();
    });
  } else seen();

  var t = [].slice.call(d.querySelectorAll('.tabs [role=tab]'));
  function on(s, f) {
    t.forEach(function (b) {
      var y = b.getAttribute('data-sp') === s, p = d.getElementById('st-p-' + b.getAttribute('data-sp'));
      b.setAttribute('aria-selected', y ? 'true' : 'false');
      b.tabIndex = y ? 0 : -1;
      p.hidden = !y;
      if (y) {
        var u = p.querySelector('.rows');
        u.classList.remove('in');
        void u.offsetWidth;
        u.classList.add('in');
        if (f) b.focus();
      }
    });
    B.setAttribute('data-sp', s);
  }
  t.forEach(function (b, i) {
    b.addEventListener('click', function () { on(b.getAttribute('data-sp')); });
    b.addEventListener('keydown', function (e) {
      var k = e.key, j = k === 'ArrowRight' ? i + 1 : k === 'ArrowLeft' ? i - 1 : null;
      if (j === null) return;
      e.preventDefault();
      on(t[(j + t.length) % t.length].getAttribute('data-sp'), 1);
    });
  });
  [].forEach.call(d.querySelectorAll('.all-b'), function (b) {
    b.addEventListener('click', function () {
      b.previousElementSibling.classList.add('all');
      b.setAttribute('aria-expanded', 'true');
    });
  });
  var m = /[?&]sp=([a-z0-9]+)/.exec(location.search);
  if (m && d.getElementById('st-p-' + m[1])) on(m[1]);

  /* the phone Join bar: hidden until the hero button has scrolled off the top, hidden again while another Join button
     (a plan card's or the last one) is on screen, so two never stack */
  var dock = d.getElementById('dock'), hero = d.getElementById('hero-join');
  if (dock && hero && 'IntersectionObserver' in window) {
    var past = false, near = 0, others = [].slice.call(d.querySelectorAll('.pl .btn, #fin-join'));
    var paint = function () { dock.classList.toggle('off', !past || near > 0); };
    new IntersectionObserver(function (e) {
      past = !(e[0].isIntersecting || e[0].boundingClientRect.top > 0);
      paint();
    }).observe(hero);
    var io = new IntersectionObserver(function (es) {
      es.forEach(function (x) { x.target._on = x.isIntersecting; });
      near = others.filter(function (o) { return o._on; }).length;
      paint();
    });
    others.forEach(function (o) { io.observe(o); });
  } else if (dock) dock.classList.remove('off');
})();
