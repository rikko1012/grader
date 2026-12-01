/* Prop Grader landing, the 2026-12-01 upgrade pass (landing_v3.pro_enabled): the sports switcher (WAI-ARIA tabs: click, arrow
   keys, Home / End) and the scroll reveals of the new blocks. No fetch, no storage; every panel is server-rendered, so with
   scripts off the first sport shows and the rest stay in the markup (hidden attribute). Reduced motion or no
   IntersectionObserver: everything is shown at once. */
(() => {
  'use strict';
  if (!document.body.classList.contains('pro')) return;
  const $$ = (s, r) => [...(r || document).querySelectorAll(s)];
  const RM = matchMedia('(prefers-reduced-motion: reduce)').matches || !('IntersectionObserver' in window);

  /* ---- sports switcher ---- */
  const sp = document.getElementById('sp');
  if (sp) {
    const tabs = $$('[role="tab"]', sp), panels = $$('[role="tabpanel"]', sp);
    const pick = (t, focus) => {
      tabs.forEach(x => { const on = x === t; x.setAttribute('aria-selected', on ? 'true' : 'false'); x.tabIndex = on ? 0 : -1; });
      panels.forEach(p => { const on = p.id === t.getAttribute('aria-controls'); p.hidden = !on; p.classList.toggle('in', on); });
      if (focus) t.focus();
      if (t.scrollIntoView && t.parentElement.scrollWidth > t.parentElement.clientWidth) t.scrollIntoView({block: 'nearest', inline: 'center', behavior: RM ? 'auto' : 'smooth'});
    };
    tabs.forEach((t, i) => {
      t.addEventListener('click', () => pick(t, false));
      t.addEventListener('keydown', e => {
        const k = e.key, n = tabs.length;
        const j = k === 'ArrowRight' ? (i + 1) % n : k === 'ArrowLeft' ? (i + n - 1) % n : k === 'Home' ? 0 : k === 'End' ? n - 1 : -1;
        if (j < 0) return;
        e.preventDefault(); pick(tabs[j], true);
      });
    });
  }

  /* ---- reveals ---- */
  const targets = $$('.pro-facts ul, .pro-hd, .tl-grid, .sp, .why-t, .why-cta');
  targets.forEach(el => el.classList.add('pro-rv'));
  if (RM) { targets.forEach(el => el.classList.add('seen', 'done')); return; }
  const io = new IntersectionObserver(es => es.forEach(e => {
    if (!e.isIntersecting) return;
    e.target.classList.add('seen'); io.unobserve(e.target);
    setTimeout(() => e.target.classList.add('done'), 1200);          /* hover transitions lose the stagger delay afterwards */
  }), {threshold: 0.12, rootMargin: '0px 0px -6% 0px'});
  targets.forEach(el => io.observe(el));
})();
