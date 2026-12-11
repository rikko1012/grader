/* Prop Grader multi-sport landing (SCOUT_LANDING_MULTI). Inlined by landing_multi.py. The only script of its own: the sport tabs of
   the saved-example board in the hero. Every row is in the page already (server-rendered from web/v3/landing-multi.json); nothing
   is fetched, nothing is stored. */
(() => {
  'use strict';
  const root = document.getElementById('board');
  if (!root) return;
  const tabs = [...root.querySelectorAll('[role="tab"]')], panels = [...root.querySelectorAll('[role="tabpanel"]')];
  const show = (i, focus) => {
    tabs.forEach((t, j) => {
      t.setAttribute('aria-selected', j === i ? 'true' : 'false');
      t.tabIndex = j === i ? 0 : -1;
      panels[j].hidden = j !== i;
    });
    if (focus) tabs[i].focus();
  };
  tabs.forEach((t, i) => {
    t.addEventListener('click', () => show(i, false));
    t.addEventListener('keydown', e => {
      const d = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
      if (!d) return;
      e.preventDefault();
      show((i + d + tabs.length) % tabs.length, true);
    });
  });
})();
