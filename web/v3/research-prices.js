/* Current offer evidence for Form and Model vs. market.
   The market-edge reply already contains a server-approved comparison. Never
   fetch another document, reuse a neighbouring line or substitute match odds. */
(function (root) {
  'use strict';

  const finite = Number.isFinite;
  const prob = v => finite(v) && v >= 0 && v <= 1;
  const offered = (r, side) => (side === 'over' || side === 'under') && r?.offer?.[side]?.offered === true;
  const labels = {prizepicks: 'PrizePicks Power 2-pick', underdog: 'Underdog standard 2-pick'};
  // These adapters already publish P(side | decided) while retaining the
  // unconditional push separately. Re-normalizing it would inflate the line.
  const decided = new Set(['soccer', 'tennis', 'dota', 'wnba', 'cbb', 'cfb', 'mlb', 'nhl', 'valorant', 'cod']);

  function eligible(r, side, now) {
    const s = r?.scout, ev = r?.event;
    if (!s || !offered(r, side) || !offered(r, s.side) || !finite(r.offer.line) ||
        s.hold || s.chance_withheld || s.letter_held || s.offer_fact?.actionable === false ||
        r.inventory_only || r.state?.kind && !['ok', 'fresh', 'ready', 'live'].includes(r.state.kind) ||
        ['started', 'locked', 'final', 'cancelled', 'canceled', 'postponed'].includes(ev?.status)) return false;
    if (now !== undefined) {
      if (!finite(now) || !(Date.parse(ev?.lock_utc || ev?.start_utc) > now)) return false;
      const seen = r.offer.seen_at;
      if (seen != null && !(Math.floor(Date.parse(seen) / 1000) * 1000 <= now)) return false;
    }
    return true;
  }

  // Fair prices and the default entry table are conditional on no push. Raw
  // model outcomes are unconditional. The board can also provide its explicit
  // no-push representation. Do not turn a missing side into 1 - the other side.
  function chance(r, side, now) {
    if (!eligible(r, side, now)) return null;
    const s = r.scout, key = 'p_' + side;
    const raw = s.side === side ? s.p_side : s[key];
    if (!prob(raw) || s[key] != null && (!prob(s[key]) || Math.abs(s[key] - raw) > .0002)) return null;
    const shown = s.shown?.basis === 'excl_push' ? s.shown : null;
    const push = s.p_push ?? shown?.p_push;
    if (push == null) {
      // The core CS2 counter can lack a push field. A half kill or half
      // headshot cannot be recorded. Do not assume this for a whole line.
      return r.sport === 'cs2' && ['kills', 'hs', 'headshots'].includes(r.market?.stat) &&
        Number.isInteger(r.offer.line * 2) && !Number.isInteger(r.offer.line) ? raw : null;
    }
    if (!prob(push) || push >= 1) return null;
    if (decided.has(r.sport)) {
      if (prob(s.p_over) && prob(s.p_under) && Math.abs(s.p_over + s.p_under - 1) > .0002) return null;
      return raw;
    }
    if (!['nba', 'nfl', 'cs2', 'lol'].includes(r.sport) || raw > 1 - push + .0002) return null;
    if (prob(s.p_over) && prob(s.p_under) && Math.abs(s.p_over + s.p_under + push - 1) > .0002) return null;
    const conditional = raw / (1 - push);
    if (!prob(conditional)) return null;
    if (shown) {
      const printed = side === s.side ? shown.p_side ?? shown[key] : shown[key];
      if (!prob(printed) || !prob(shown.p_push) || Math.abs(shown.p_push - push) > .0002 ||
          Math.abs(printed - conditional) > .0002) return null;
      return printed;
    }
    return conditional;
  }

  function standard(r) {
    return r?.market?.line_type === 'standard' && offered(r, 'over') && offered(r, 'under') &&
      Object.prototype.hasOwnProperty.call(labels, r.offer.platform);
  }

  function entry(r, side, now) {
    if (!standard(r) || !eligible(r, side, now) || side !== r.scout.side) return null;
    const offer = r.offer, table = r.parity, payout = offer[side].payout;
    // Missing multipliers are normal only for a two-direction PrizePicks
    // standard row. A side's decimal display price is not its entry payout.
    if (!(payout === 1 || offer.platform === 'prizepicks' && payout == null) ||
        !table || !prob(table.be) || table.be <= 0 || table.be >= 1 || table.entry !== labels[offer.platform]) return null;
    if (table.be_decimal != null && (!finite(table.be_decimal) || Math.abs(1 / table.be - table.be_decimal) > .0051)) return null;
    const p = chance(r, side, now);
    // No client-computed pick'em EV. Only board_parity's explicitly released
    // CS2 leg estimate may appear, on the very side and threshold it rated.
    const rated = r.sport === 'cs2' && !Number.isInteger(offer.line) && p != null && finite(table.ev)
      && Math.abs(p / table.be - 1 - table.ev) < .00002;
    return {be: table.be, label: table.entry, ev: rated ? table.ev : null};
  }

  function book(r, side, mx, now) {
    if (!finite(now) || !['nba', 'nfl'].includes(r?.sport) || !standard(r) || !eligible(r, side, now)) return null;
    const ev = mx?.evidence;
    if (!ev || !Number.isSafeInteger(ev.at) || !Number.isSafeInteger(ev.until) ||
        !(ev.at > 0 && ev.at <= now && now < ev.until) || !Number.isInteger(ev.n) || ev.n < 2 ||
        ![ev.over, ev.under].every(p => prob(p) && p > 0 && p < 1)) return null;
    // Same order and primitive types as workspace_ev.research_identity.
    const o = r.offer;
    const ids = [r.sport, o.platform, o.offer_id, o.revision, r.event?.id, r.player?.key,
      r.market.stat, r.market.period, o.line];
    if (!Array.isArray(ev.id) || ev.id.length !== ids.length ||
        !ids.every((x, i) => (typeof x === 'string' && x !== '' || finite(x)) && x === ev.id[i])) return null;
    return ev[side];
  }

  const api = {chance, entry, book};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (root) root.ScoutEvidence = api;
})(typeof window === 'undefined' ? null : window);
