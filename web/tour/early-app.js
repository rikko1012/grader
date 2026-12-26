// Honor the last navigation tap on either opening screen while the tour code arrives.
// Subscriptions, restores, sign-out and authentication never go through this listener.
(() => {
  'use strict';
  let pending, requested, live, deck;
  const navigation = el => {
    const b = el.closest('button[data-act],a[data-act],a[data-login]');
    if (!b?.closest('#tour[data-app][data-stage=door] .frame') ||
        !(['edition','inspect','start','compare','auto','players','skip','question','reviews','tourInfo'].includes(b.dataset.act) ||
          b.matches('#dock a[data-login]'))) return null;
    return b;
  };
  const remember = b => {
    // An explicit tap after an early swipe belongs to the new player.
    if (!['inspect','question'].includes(b?.dataset.act)) requested = null;
    else if (pending?.dataset.act === 'edition') requested = pending;
    pending?.removeAttribute('aria-busy');
    pending = b;
    b?.setAttribute('aria-busy','true');
  };
  const clear = () => remember(null);
  const capture = e => {
    if (!e.isTrusted) return;
    // A dragged button may emit a compatibility click before the tour starts.
    if (e.detail && deck?.dragged() && e.target.closest('#cover .arena')) {
      e.preventDefault(); e.stopImmediatePropagation(); return;
    }
    const b = navigation(e.target);
    if (!b) return clear();
    e.preventDefault();
    e.stopImmediatePropagation();
    remember(b);
  };
  // The cover can be visible before the replay arrives. Bind one gesture
  // tracker on the very first press, then keep it if data arrives mid-swipe.
  const begin = e => {
    const cover = e.target.closest('#cover .arena')?.closest('#cover');
    if (cover?.querySelector('.storylink')) deck ??= bind(cover);
  };
  window.pgBindCover = (cover, controls) => {
    live = controls;
    deck ??= bind(cover);
    return deck.settle;
  };
  if (document.documentElement.dataset.open !== '') return;
  document.addEventListener('pointerdown',begin,true);
  document.addEventListener('click',capture,true);
  document.addEventListener('visibilitychange',clear);
  document.addEventListener('DOMContentLoaded',() => {
    document.removeEventListener('pointerdown',begin,true);
    document.removeEventListener('click',capture,true);
    document.removeEventListener('visibilitychange',clear);
    const b = pending, edition = requested;
    clear();
    // The app marks the sign-in panel inert once the opening screen is ready.
    const shown = el => el?.isConnected && el.offsetWidth && !el.closest('[inert]');
    if (document.hidden || !shown(b) || !document.querySelector('#tour[data-app][data-stage=door] #in[inert]')) return;
    if (edition) {
      if (!shown(edition)) return;
      edition.click();
      if (edition.getAttribute('aria-pressed') !== 'true' || !shown(b)) return;
    }
    b.click();
  },{once:true});

  function bind(cover) {
    // The card and its highlight track the finger. Let vertical scrolling and
    // edge gestures cancel the drag without changing the selected sport.
    const stack = cover.querySelector('.arena'), foil = cover.querySelector('.foil');
    const root = cover.closest('#tour');
    const choices = [...cover.querySelectorAll('[data-act=edition]')];
    const still = matchMedia('(prefers-reduced-motion: reduce)');
    const tilt = dx => 'translateX(' + dx + 'px) rotate(' + dx * .038 + 'deg)';
    let press, travel, shine, swiped = false, tapAfterSwipe = false;
    function settle(dx) {
      travel?.cancel(); shine?.cancel();
      stack.style.transform = foil.style.backgroundPosition = '';
      if (still.matches || !dx) return;
      const timing = {duration:280, easing:'cubic-bezier(.16,.78,.25,1)'};
      travel = stack.animate([{transform:tilt(dx)}, {transform:tilt(0)}],timing);
      shine = foil.animate([{backgroundPosition:(dx > 0 ? '85%' : '15%')}, {backgroundPosition:'50%'}],timing);
    }
    root.addEventListener('pointerdown', e => {
      tapAfterSwipe = false;
      if (!e.isPrimary || e.button !== 0) {
        if (press) press.nextTap = false;
        return;
      }
      const nextTap = swiped && e.pointerType === 'touch' && navigation(e.target);
      swiped = false;
      press = null;
      const onCard = stack.contains(e.target) && (live?.count ?? choices.length) > 1;
      if (!onCard && !nextTap) return;
      if (onCard) settle(0);
      press = {pointerId:e.pointerId, x:e.clientX, y:e.clientY, dx:0, onCard, nextTap, start:e.timeStamp};
    });
    root.addEventListener('pointermove', e => {
      if (press?.pointerId !== e.pointerId) return;
      const dx = e.clientX - press.x;
      if (Math.hypot(dx, e.clientY - press.y) >= 8) press.nextTap = false;
      if (!press.onCard) return;
      if (!swiped && Math.abs(dx) < Math.max(8,Math.abs(e.clientY - press.y))) return;
      if (!swiped && stack.hasPointerCapture !== undefined) stack.setPointerCapture(e.pointerId);
      swiped = true;
      if (still.matches) return;
      press.dx = Math.max(-96,Math.min(96,dx * .64));
      stack.style.transform = tilt(press.dx);
      foil.style.backgroundPosition = (50 + press.dx * .45) + '%';
    });
    function cancel(e) {
      if (press?.pointerId !== e.pointerId) return;
      settle(press.dx); press = null;
    }
    root.addEventListener('pointercancel', cancel);
    document.addEventListener('visibilitychange', () => {
      if (press) { swiped = true; cancel(press); }
      tapAfterSwipe = false;
    });
    // A touch already has implicit capture on the button. Its transfer to the
    // stack also fires lostpointercapture, but does not end the swipe.
    stack.addEventListener('lostpointercapture', e => { if (e.target === stack) cancel(e); });
    root.addEventListener('pointerup', e => {
      if (press?.pointerId !== e.pointerId) return;
      const delta = press.x - e.clientX;
      if (press.onCard && Math.abs(delta) > Math.max(42,Math.abs(press.y - e.clientY))) {
        swiped = true;
        const dir = Math.sign(delta);
        if (live) live.turn(dir);
        else {
          // A tap to inspect may already have queued a different player.
          const queued = pending?.matches('[data-act=edition]') ? pending : requested;
          const active = queued ?? choices.find(b => b.getAttribute('aria-pressed') === 'true');
          remember(choices[(choices.indexOf(active) + dir + choices.length) % choices.length]);
        }
        settle(36 * dir);
      } else {
        tapAfterSwipe = press.nextTap && !swiped && e.timeStamp - press.start < 450 &&
          Math.hypot(delta, e.clientY - press.y) < 8 && press.nextTap === navigation(e.target) && press.nextTap;
        settle(press.dx);
      }
      press = null;
    });
    // After a flick some browsers deliver the next tap without a click.
    // Accept only a separate short, stationary touch on the same navigation button.
    root.addEventListener('touchend', e => {
      const b = tapAfterSwipe;
      tapAfterSwipe = false;
      if (!b || !e.isTrusted || !e.cancelable || e.touches.length || document.hidden ||
          !b.isConnected || !b.offsetWidth || b.closest('[inert]') || b !== navigation(e.target)) return;
      e.preventDefault();
      if (live) b.click(); else remember(b);
    }, {passive:false});
    // A drag can send clicks to both the capture surface and the button.
    // Only a fresh pointerdown begins a tap. Keyboard clicks still work.
    cover.addEventListener('click', e => {
      if (!swiped || !e.detail || !e.target.closest('.arena')) return;
      e.preventDefault(); e.stopPropagation();
    },true);
    return { settle, dragged: () => swiped };
  }
})();
