/* The header's Join button comes in once the hero's has scrolled away (home-hero.css .hero-past). */
(function () {
  'use strict';
  var act = document.getElementById('hero-cta'), R = document.documentElement;
  if (!act || !('IntersectionObserver' in window)) { R.classList.add('hero-past'); return; }
  new IntersectionObserver(function (es) {
    es.forEach(function (e) { R.classList.toggle('hero-past', !e.isIntersecting && e.boundingClientRect.top < 0); });
  }).observe(act);
})();
