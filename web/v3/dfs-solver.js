/* Salary-cap lineup search. All site rules come from the selected slate. The
   optimizer has no network, betting, projection or persistence side effects. */
(function (root) {
  'use strict';

  // Rectangular Hungarian assignment (slots to players). Forbidden edges
  // cost Infinity. The dual prices also bound the later salary search.
  function assignment(cost, n) {
    const m = cost.length, u = new Float64Array(m + 1), v = new Float64Array(n + 1);
    const seat = new Int32Array(n + 1), from = new Int32Array(n + 1);
    const seen = new Uint8Array(n + 1), dist = new Float64Array(n + 1);
    for (let row = 1; row <= m; row++) {
      seat[0] = row;
      seen.fill(0);
      dist.fill(Infinity);
      let at = 0;
      do {
        seen[at] = 1;
        const s = seat[at], prices = cost[s - 1];
        let delta = Infinity, next = 0;
        for (let p = 1; p <= n; p++) {
          if (seen[p]) continue;
          const d = prices[p] - u[s] - v[p];
          if (d < dist[p]) {
            dist[p] = d;
            from[p] = at;
          }
          if (dist[p] < delta) {
            delta = dist[p];
            next = p;
          }
        }
        if (!Number.isFinite(delta)) return null;
        for (let p = 0; p <= n; p++) {
          if (seen[p]) {
            u[seat[p]] += delta;
            v[p] -= delta;
          } else dist[p] -= delta;
        }
        at = next;
      } while (seat[at]);
      do {
        const prev = from[at];
        seat[at] = seat[prev];
        at = prev;
      } while (at);
    }
    return {seat, u, v};
  }

  function fail(error) {
    return {ok: false, optimal: false, ids: [], points: 0, salary: 0, error};
  }

  const text = x => typeof x === 'string' && x.trim().length > 0;
  const money = x => Number.isSafeInteger(x) && x > 0 && x <= 1000000;
  const factor = x => x == null || (Number.isFinite(x) && x > 0 && x <= 10);
  const now = () => typeof performance !== 'undefined' ? performance.now() : Date.now();

  function solveDfsLineup(input) {
    const {players, slots, cap, lock = [], exclude = [], captain, minGames = 1,
      minTeams = 1, minSkaterTeams = 0, maxTeam = 12, maxMs = 350} = input || {};
    const deadline = now() + (Number.isFinite(maxMs) ? Math.min(3000, Math.max(0, maxMs)) : 350);
    const bad = 'Check the roster rules and salaries for this slate.';
    const timeout = 'No lineup found within the time limit. Try again or change the locks.';
    if (!Array.isArray(players) || players.length > 5000 || !Array.isArray(slots) ||
        !slots.length || slots.length > 12 || !money(cap) || !Array.isArray(lock) ||
        !Array.isArray(exclude) || ![minTeams, minGames, minSkaterTeams, maxTeam].every(
          x => Number.isInteger(x) && x >= 0) || !maxTeam) return fail(bad);
    const k = slots.length, locked = new Set(lock), blocked = new Set(exclude);
    if (captain) locked.add(captain);
    if (locked.size > k) return fail('There are more locks than roster spots.');
    for (const id of locked) if (blocked.has(id)) return fail('A locked player is also excluded.');

    const ids = new Set(), teams = new Map(), games = new Map(), pool = [];
    function key(map, id) {
      if (!map.has(id)) map.set(id, map.size);
      return map.get(id);
    }
    for (const p of players) {
      if (!p || !text(p.id)) continue;
      if (ids.has(p.id)) return fail('The slate lists a player twice. Refresh the player pool.');
      ids.add(p.id);
      if (p.out || blocked.has(p.id) || !Number.isFinite(p.points) || Math.abs(p.points) > 10000 ||
          !money(p.salary) || !text(p.team) || !text(p.game) ||
          !Array.isArray(p.positions) || !p.positions.length || !p.positions.every(text)) continue;
      pool.push({p, lock: locked.has(p.id), team: key(teams, p.team), game: key(games, p.game),
        skater: minSkaterTeams > 0 && !p.positions.includes('G')});
    }
    // Put locks first in the canonical order of interchangeable slots. This
    // avoids deferring a required RB until the last FLEX spot, for example.
    pool.sort((x, y) => y.lock - x.lock);
    pool.unshift(null); // Hungarian arrays are one-based.
    const n = pool.length - 1, mandatory = [], tc = new Int16Array(teams.size);
    for (let i = 1; i <= n; i++) if (pool[i].lock) {
      mandatory.push(i);
      if (++tc[pool[i].team] > maxTeam) return fail('Too many locked players from one team.');
    }
    if (mandatory.length !== locked.size) return fail('A locked player is unavailable. Unlock them to rebuild.');
    if (n < k) return fail('Too few players with projections to fill every spot.');
    if (Math.min(k, teams.size) < minTeams || teams.size * maxTeam < k ||
        Math.min(k, games.size) < minGames || minSkaterTeams > k) return fail('Too few teams or games for this roster.');

    const rows = [];
    let maxScore = 0;
    for (let s = 0; s < k; s++) {
      const slot = slots[s];
      if (!slot || !Array.isArray(slot.positions) || !slot.positions.every(text) ||
          !factor(slot.cost) || !factor(slot.multiplier)) return fail(bad);
      const list = [], byId = new Array(n + 1), cost = slot.cost || 1, mult = slot.multiplier || 1;
      for (let i = 1; i <= n; i++) {
        const {p} = pool[i];
        if (captain && s === 0 && p.id !== captain) continue;
        if (slot.positions.length && !p.positions.some(x => slot.positions.includes(x))) continue;
        const special = s === 0 && (cost !== 1 || mult !== 1);
        const salary = special && p.captain_salary != null ? p.captain_salary : p.salary * cost;
        if (!money(salary) || salary > cap) continue;
        const points = p.points * mult;
        maxScore = Math.max(maxScore, Math.abs(points));
        const edge = {i, s, salary, points};
        byId[i] = edge;
        list.push(edge);
      }
      if (!list.length) return fail('No available player fits ' + (slot.name || 'one required spot') + '.');
      rows.push({s, list, byId});
    }
    if (now() >= deadline) return fail(timeout);

    let best = null, bestPoints = -Infinity;
    function finish(optimal) {
      if (!best) return fail(optimal ? 'No legal lineup fits these locks and the salary cap.' : timeout);
      return {ok: true, optimal, ids: best.map(e => pool[e.i].p.id),
        salary: best.reduce((a, e) => a + e.salary, 0), points: bestPoints};
    }
    function consider(edges) {
      const usedGames = new Set(), usedSkaters = new Set();
      let teamCount = 0, score = 0, salary = 0;
      tc.fill(0);
      for (const e of edges) {
        const p = pool[e.i];
        if (++tc[p.team] > maxTeam) return;
        if (tc[p.team] === 1) teamCount++;
        usedGames.add(p.game);
        if (p.skater) usedSkaters.add(p.team);
        salary += e.salary;
        score += e.points;
      }
      if (salary <= cap && score > bestPoints && teamCount >= minTeams &&
          usedGames.size >= minGames && usedSkaters.size >= minSkaterTeams) {
        best = edges.slice();
        bestPoints = score;
      }
    }

    // Relax the cap at a price per salary dollar. This gives a legal seed
    // where possible, and an upper bound even when team rules do not fit.
    // One lock outweighs every possible change to the remaining objective.
    function match(rate, cheapest = false) {
      const bonus = k * (2 * maxScore + rate * cap + 1);
      const cost = rows.map(row => {
        const c = new Float64Array(n + 1).fill(Infinity);
        for (const e of row.list) c[e.i] = rate * e.salary - (cheapest ? 0 : e.points) -
          (pool[e.i].lock ? bonus : 0);
        return c;
      });
      const a = assignment(cost, n);
      if (!a || mandatory.some(i => !a.seat[i])) return null;
      const edges = new Array(k);
      for (let i = 1; i <= n; i++) if (a.seat[i]) {
        const s = a.seat[i] - 1;
        edges[s] = rows[s].byId[i];
      }
      const salary = edges.reduce((t, e) => t + e.salary, 0);
      const points = edges.reduce((t, e) => t + e.points, 0);
      if (salary <= cap) consider(edges);
      return {a, cost, points, salary, rate, bound: points + rate * (cap - salary)};
    }
    let high = match(0), dual = high;
    if (!high) return fail('Eligible players and locks cannot cover every roster spot.');
    if (high.salary > cap) {
      let low = match(1, true);
      if (!low || low.salary > cap) return fail('The least expensive lineup exceeds the cap.');
      // Each intersection either tightens the bound or proves both adjacent
      // assignments are tied at the same price. Early exits remain rigorous.
      for (let step = 0; step < 20; step++) {
        if (now() >= deadline) return finish(false);
        const rate = (high.points - low.points) / (high.salary - low.salary);
        if (rate <= 0) break;
        const next = match(rate);
        if (!next) break;
        if (next.bound < dual.bound) dual = next;
        if (next.salary === high.salary || next.salary === low.salary || next.salary === cap) break;
        if (next.salary > cap) high = next;
        else low = next;
      }
    }
    const eps = 1e-9;
    if (bestPoints >= dual.bound - eps) return finish(true);

    // Reduced costs are nonnegative. Each chosen edge spends its slack from
    // the upper bound. Skipping a player with positive dual value or leaving
    // salary unused can only reduce attainable points further.
    const {a, cost, bound, rate} = dual;
    for (const row of rows) {
      for (const e of row.list) e.slack = Math.max(0, cost[e.s][e.i] - a.u[e.s + 1] - a.v[e.i] - eps);
      row.list.sort((x, y) => x.slack - y.slack || pool[y.i].lock - pool[x.i].lock ||
        y.points - x.points || x.i - y.i);
      row.count = row.list.filter(e => e.slack < bound - bestPoints).length;
    }
    rows.sort((x, y) => x.count - y.count || x.list.length - y.list.length);
    const last = new Int16Array(n + 1).fill(-1), tracked = [], used = new Uint8Array(n + 1);
    const minCost = new Float64Array(k + 1), maxCost = new Float64Array(k + 1);
    for (let d = k - 1; d >= 0; d--) {
      let min = Infinity, max = 0;
      for (const e of rows[d].list) {
        if (last[e.i] < 0) last[e.i] = d;
        min = Math.min(min, e.salary);
        max = Math.max(max, e.salary);
      }
      minCost[d] = minCost[d + 1] + min;
      maxCost[d] = maxCost[d + 1] + max;
    }
    for (let i = 1; i <= n; i++) if (a.v[i] < 0 || pool[i].lock) tracked.push(i);
    const gc = new Int16Array(games.size), sc = new Int16Array(teams.size);
    const chosen = new Array(k);
    tc.fill(0);
    let ticks = 0, stopped = false;
    function visit(d, salary, slack, need, nt, ng, ns) {
      const remain = k - d;
      if (nt + remain < minTeams || ng + remain < minGames || ns + remain < minSkaterTeams) return;
      if (!remain) {
        const score = chosen.reduce((t, e) => t + e.points, 0);
        if (score > bestPoints) {
          best = chosen.slice();
          bestPoints = score;
        }
        return;
      }
      let ceiling = bound - slack - rate * Math.max(0, cap - salary - maxCost[d]);
      for (const i of tracked) {
        if (used[i] || (last[i] >= d && tc[pool[i].team] < maxTeam)) continue;
        if (pool[i].lock) return;
        ceiling += a.v[i];
      }
      const row = rows[d];
      next: for (const e of row.list) {
        if ((++ticks & 1023) === 0 && now() >= deadline) stopped = true;
        if (stopped || ceiling - e.slack <= bestPoints + eps) break;
        const i = e.i, p = pool[i];
        if (used[i] || tc[p.team] >= maxTeam || (need === remain && !p.lock) ||
            salary + e.salary + minCost[d + 1] > cap) continue;
        // Interchangeable slots including G/F/UTIL have many permutations.
        // A swap with identical salary and points preserves every rule.
        for (let prev = 0; prev < d; prev++) {
          const old = chosen[rows[prev].s];
          if (old.i <= i) continue;
          const x = row.byId[old.i], y = rows[prev].byId[i];
          if (x && y && x.salary === old.salary && y.salary === e.salary &&
              x.points === old.points && y.points === e.points) continue next;
        }
        chosen[e.s] = e;
        used[i] = 1;
        const team = ++tc[p.team], game = ++gc[p.game], skater = p.skater && ++sc[p.team];
        visit(d + 1, salary + e.salary, slack + e.slack, need - Number(p.lock),
          nt + (team === 1), ng + (game === 1), ns + (skater === 1));
        used[i] = 0;
        tc[p.team]--;
        gc[p.game]--;
        if (p.skater) sc[p.team]--;
      }
    }
    visit(0, 0, 0, mandatory.length, 0, 0, 0);
    return finish(!stopped);
  }

  root.solveDfsLineup = solveDfsLineup;
  if (typeof module === 'object' && module.exports) module.exports = {solveDfsLineup};
  if (typeof window === 'undefined' && typeof root.postMessage === 'function') {
    root.onmessage = event => {
      const data = event.data || {};
      root.postMessage({seq: data.seq, ...solveDfsLineup(data)});
    };
  }
})(globalThis);
