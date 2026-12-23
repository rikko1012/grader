/* The recording in the phone (board-phone.css). The still under the video is the recording's own first frame and is all there is
   without script, with reduced motion, with a data-saving browser, or when no video can play. With script: the video is fetched
   only after the page has loaded, shown only once it is really playing, paused off screen, and has a Pause button. The touch dot
   and the colour of the strip under the app follow the recording's own clock. */
(function () {
  'use strict';
  /* seconds of the recording, from its log (footage/board_first_c/clip.json): set them again when the recording changes */
  var TAPS = [{ at: 2.0, lead: 0.55, x: 51, y: 11.68 },        /* the prop's row on the board */
    { at: 11.267, lead: 0.25, x: 11.19, y: 11.06 }];           /* the card's own Back */
  var RIPPLE = 0.6, BAR_UP = 7.15, BAR_DOWN = 10.083;          /* the card's action bar is at the bottom between these two */
  var D = document, W = window, C = navigator.connection;
  var v = D.getElementById('vid'), box = D.getElementById('vid-box'), b = D.getElementById('ph-pause');
  if (!v || !box || !v.canPlayType || (C && C.saveData) || (W.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches)) return;
  var home = D.getElementById('ph-home'), dot = D.getElementById('tap'), on = false, seen = true, paused = false, ready = false;

  function play() {
    if (!ready || !seen || paused || D.hidden) return;
    var p = v.play();
    if (p && p.catch) p.catch(function () {});
  }
  function reveal() { if (on) return; on = true; box.classList.add('on'); if (b) b.classList.add('on'); }
  function painted() {
    if (on || v.paused || v.readyState < 2 || !v.videoWidth) return;
    if (v.requestVideoFrameCallback) v.requestVideoFrameCallback(reveal);
    if (v.currentTime > 0.05) reveal();
  }
  function follow(t) {
    if (home) home.classList.toggle('act', on && t > BAR_UP && t < BAR_DOWN);
    if (!dot) return;
    var pre = false, hit = false;
    if (on) TAPS.forEach(function (k) {
      var d = t - k.at;
      if (d < -k.lead || d >= RIPPLE) return;
      if (d < 0) pre = true; else hit = true;
      dot.style.left = k.x + '%'; dot.style.top = k.y + '%';
    });
    dot.classList.toggle('pre', pre);
    dot.classList.toggle('hit', hit);
  }
  v.addEventListener('playing', painted);
  v.addEventListener('timeupdate', painted);
  v.addEventListener('pause', function () { if (dot) dot.classList.remove('pre', 'hit'); });
  if (v.requestVideoFrameCallback) {
    var each = function (n, m) { follow(m.mediaTime); v.requestVideoFrameCallback(each); };
    v.requestVideoFrameCallback(each);
  } else {
    var run = 0, poll = function () { follow(v.currentTime); run = v.paused ? 0 : W.requestAnimationFrame(poll); };
    v.addEventListener('playing', function () { if (!run) run = W.requestAnimationFrame(poll); });
  }
  if (b) b.addEventListener('click', function () {
    paused = !paused;
    b.setAttribute('aria-pressed', paused ? 'true' : 'false');
    b.lastElementChild.textContent = paused ? 'Play' : 'Pause';
    if (paused) v.pause(); else play();
  });
  /* a refused autoplay is tried again on the first touch or scroll */
  function kick() { play(); W.removeEventListener('touchstart', kick); W.removeEventListener('scroll', kick); }
  W.addEventListener('touchstart', kick, { passive: true });
  W.addEventListener('scroll', kick, { passive: true });
  D.addEventListener('visibilitychange', function () { if (D.hidden) v.pause(); else play(); });
  if ('IntersectionObserver' in W) new IntersectionObserver(function (es) {
    es.forEach(function (e) { seen = e.isIntersecting; if (seen) play(); else v.pause(); });
  }, { threshold: 0.05 }).observe(box);
  function start() { ready = true; play(); }
  if (D.readyState === 'complete') setTimeout(start, 0); else W.addEventListener('load', function () { setTimeout(start, 0); });
})();
