/* The research hub card's restored panels (owner 2026-11-09: "include all the factors in cards", "all odds on player props").
 * Every number is the server's, copied from what the classic card prints (workspace_api cs2_card / veto, workspace_lol lol_card,
 * workspace_sports sports_card, the line doc's books and market books). The only arithmetic here is the classic pages' own display
 * arithmetic, repeated so the hub and the classic card read the same: the sports splits and window summaries (web/sports/stats.js),
 * and a decimal price shown as American odds. Nothing here is a grade input: no grade, chance, stake or side reads it.
 * Hedge or status words are never shown; a panel with nothing definite to show is left out. */
/* audit-cards-1231: one printed name per sport, stat and period. The feeds name the same prop in several ways ("3PTM" and "3-pointers made"),
 * so the card and the board said both. market.stat_label itself stays as the feed sent it: code compares it. */
const COURT = {blocks: ['Blocks', 'Blocked Shots'], pa: ['Pts+Asts', 'Points + Assists'], pr: ['Pts+Rebs', 'Points + Rebounds'], ra: ['Rebs+Asts', 'Rebounds + Assists'],
  pra: ['Pts+Rebs+Asts', 'PRA'], threes: ['3-pointers made', '3PTM', '3-PT Made']};
const STAT_NAMES = {nba: COURT, cbb: COURT, wnba: COURT,
  nfl: {longest_reception: ['Longest Reception', 'Longest Rec'], pass_att: ['Pass attempts'], pass_cmp: ['Pass completions', 'Pass Comp'], pass_int: ['Interceptions thrown', 'INT'], pass_rush_yds: ['Pass+Rush yards', 'Pass+Rush Yds'],
    pass_yds: ['Pass yards'], rec: ['Receptions', 'Recs'], rec_yds: ['Receiving yards', 'Rec Yards'], rush_att: ['Rush attempts', 'Rush Atts'], rush_rec_td: ['Anytime TDs', 'Anytime TD', 'Rush + Rec TDs'], rush_yds: ['Rush yards'],
    tackles: ['Tackles + Assists', 'Tackles+Ast']},
  cfb: {extra_points: ['XP Made', 'PAT Made'], pass_cmp: ['Pass Completions', 'Completions'], pass_int: ['Interceptions thrown', 'INT', 'INTs Thrown'], pass_yds: ['Pass Yards'], rec_yds: ['Receiving Yards'], rush_yds: ['Rush Yards']},
  nhl: {goals: ['Goals', 'Anytime Goalscorer'], plus_minus: ['Plus/Minus'], shots_on_goal: ['Shots on Goal']},
  soccer: {goals_assists: ['Goals + Assists', 'Goal + Assist'], shots: ['Shots', 'Shots Attempted']}};
/* only a name on this list is changed, so "Points (Combo)" or a new prop keeps its own. A period inside the name ("1H Pass Yards") goes only
 * where the record carries the period itself, which is printed beside it. */
const nameKey = s => String(s || '').toLowerCase().replace(/[^a-z0-9(]/g, '');
export function statName(r) {
  const m = r?.market || {}, raw = String(m.stat_label || ''), names = STAT_NAMES[r?.sport]?.[m.stat];
  if (!names) return raw;
  const bare = nameKey(m.period_label && !/^full/i.test(m.period_label) ? raw.replace(/^(?:[12]H|[1-4]Q|1st Period)\s+/i, '') : raw);
  return names.some(x => nameKey(x) === bare) ? names[0] : raw;
}
/* a source's own field names, in words */
export const measureName = t => String(t).replace(/\bXgot\b/g, 'xGOT').replace(/\bXg\b/g, 'xG').replace(/\bXa\b/g, 'xA').replace(/\bFull Match Keeper Conceded\b/gi, 'Goals conceded').replace(/\bespn\b/g, 'ESPN').replace(/\bfotmob\b/g, 'FotMob')
  .replace(/^Own live misses on court$/, 'Team misses while on court').replace(/^Opponent live misses on court$/, 'Opponent misses while on court').replace(/^Plain jump shot attempts$/, 'Jump shot attempts');
if (typeof window !== 'undefined') window.scoutNames = {statName, measureName};      // the card's other files read them here
export function panels(X) {
  const {esc, pct, when, sideWord} = X;
  const num = v => typeof v === 'number' && Number.isFinite(v);
  const n = (v, d = 1) => num(v) ? v.toFixed(d) : '—';
  const sgn = (v, d = 1) => num(v) ? (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v).toFixed(d) : '—';
  const pc0 = v => num(v) ? Math.round(v * 100) + '%' : '—';
  const HEDGE = /\b(questionable|doubtful|probable|day[-_ ]to[-_ ]day|unconfirmed|uncertain|not validated|research)\b/i;
  const sec = (id, title, body, open = false, sub = '') => body ? `<details class="h-fx" data-fx="${id}"${open ? ' open' : ''}><summary><span>${esc(title)}</span>${sub ? `<small>${esc(sub)}</small>` : ''}</summary><div class="h-fx-body">${body}</div></details>` : '';
  const kv = rows => {const r = rows.filter(x => x && x[1] != null && x[1] !== '' && x[1] !== '—');
    return r.length ? `<dl class="h-fx-kv">${r.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join('')}</dl>` : '';};
  const table = (head, rows, cls = '') => rows.length ? `<div class="h-scroll-x"><table class="h-fx-table${cls ? ' ' + cls : ''}"><thead><tr>${head.map(h => `<th>${h}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>` : '';
  const note = t => t ? `<p class="h-history-note">${t}</p>` : '';
  const shortDate = iso => {const d = new Date(/^\d{4}-\d{2}-\d{2}$/.test(String(iso)) ? iso + 'T12:00:00' : iso);   /* a date-only string is a day, not UTC midnight (workspace.js) */return isNaN(d) ? esc(iso || '') : d.toLocaleDateString([], {month: 'short', day: 'numeric'});};
  const dayYear = iso => iso ? shortDate(iso) + (+String(iso).slice(0, 4) === new Date().getFullYear() ? '' : ', ' + esc(String(iso).slice(0, 4))) : '';   /* a day of another year says its year */
  /* the "every factor" list: what feeds this grade and what is shown at weight 0 (grading-factor rule) */
  const factorTable = (rows, showUse) => table(['Factor', 'Value', ...(showUse ? ['In this grade'] : [])],
    rows.filter(x => x && x[1] != null && x[1] !== '').map(([f, v, used]) => `<tr><td>${f}</td><td>${v}</td>${showUse ? `<td>${used === true ? '<b class="h-fx-used">Used</b>' : used ? esc(used) : '<span class="h-fx-w0">Weight 0</span>'}</td>` : ''}</tr>`), 'h-fx-factors');

  /* ---------------------------------------------------------------- CS2: the classic card's panels (web/index.html render) */
  const mapName = m => String(m || '').replace(/^de_/i, '').replace(/^dust2$/i, 'Dust 2').replace(/^./, c => c.toUpperCase());
  function teamMarketNote(doc, card = false) {
    const fc = doc?.forecast, market = fc?.team_market;
    if (!market || (card && !market.card_matches)) return '<small>At grading</small>';
    const time = at => typeof at === 'string' && num(Date.parse(at)) ? when(at) : '';
    const read = time(market.retrieved_at), made = time(fc.logged_at);
    const info = [made ? 'Forecast ' + made : 'At forecast time', market.source, read && read !== made ? 'read ' + read : ''].filter(Boolean);
    return '<small>' + esc(info.join(' · ')) + '</small>';
  }
  const lanWord = e => e === 'lan' ? 'LAN' : e === 'online' ? 'online' : '';
  function awpReading(note_) {
    const m = /^(?:AWPer|Rifler)\s*\((.+)\)\s*$/i.exec(note_ || '');
    return !m || HEDGE.test(note_) || /^Liquipedia/i.test(m[1]) || /\b(AWPer|Rifler)\b/i.test(m[1]) ? '' : m[1];
  }
  function vetoHtml(v, scope) {
    if (!v || !v.state) return '';
    const only = scope === '1' ? ['Map 1', 'Map'] : null;
    let h = '';
    if ((v.confirmed || []).length) h += `<p class="h-fx-lab">Confirmed</p><div class="h-fx-chips">${v.confirmed.map(c => `<span>${esc(c.slot)} <b>${esc(c.name)}</b>${c.by ? ` <small>(${esc(c.by)} pick)</small>` : ''}</span>`).join('')}</div>`;
    if ((v.bans || []).length) h += note(`Removed: ${v.bans.map(b => `${esc(b.name)}${b.by ? ' (' + esc(b.by) + ')' : ''}`).join(' · ')}`);
    const slots = (v.slots || []).filter(s => !only || only.includes(s.slot));
    for (const s of slots) h += `<p class="h-fx-lab">${esc(s.slot)} · predicted</p><div class="h-fx-chips">${(s.top || []).map(([, name, p]) => `<span>${esc(name)} <b>${pct(p)}</b></span>`).join('')}${s.other > 0.0005 ? `<span>Other maps <b>${pct(s.other)}</b></span>` : ''}</div>`;
    if (slots.length > 1) h += note('Each map slot’s chances are for that slot on its own – they do not add up to one series.');
    if ((v.combos || []).length) h += `<p class="h-fx-lab">Most likely full series</p><ol class="h-fx-ol">${v.combos.map(([maps, p]) => `<li>${maps.map(esc).join(' · ')} <b>${pct(p)}</b></li>`).join('')}</ol>`;
    if ((v.facts || []).length) h += `<ul class="h-fx-ul">${v.facts.filter(f => !HEDGE.test(f)).map(f => `<li>${esc(f)}</li>`).join('')}</ul>`;
    if (!h) return '';
    return h + note(`${v.state === 'confirmed' ? 'Updated' : 'Forecast'} ${esc(when(v.at))} · weight 0 in the grade.`);
  }
  function cs2(r, doc) {
    const c = doc?.cs2_card;
    const out = [];
    if (!c && !doc?.veto) return out;
    const s = c?.stats || {}, ck = c?.checks || {}, hl = c?.hltv, hc = c?.context || {}, rb = c?.rank_band, env = c?.environment;
    const used = new Set(c?.used || []), show = used.size > 0, u = k => used.has(k) || 0;
    const stat = r.market.stat === 'hs' ? 'headshots' : 'kills';
    const tonight = env?.tonight, tw = lanWord(tonight);
    const fw3 = s.form_windows?.['3m'];
    /* v3 HLTV only (the v3 player page rewrites the doc: hltvOnly, owner 2026-11-20): the doc carries no BO3.gg number; hv = his HLTV totals' rates */
    const ho = !!c?.hltv_only, hv = ho ? c.hltv_v3 || {} : null;
    const hl3 = t => `<small>HLTV, ${t}</small>`;
    /* every factor, with its weight in this grade (the classic card's "What this grade uses"); new factors at weight 0 */
    const rk = hc.ranking, ork = hc.opp_ranking;
    const rows = [
      ['Kills per round, official maps', ho ? (num(hv.kpr3) ? `${n(hv.kpr3, 3)} ${hl3(`3 months · ${esc(hv.maps3)} maps${num(hv.kpr12) ? ` · 12 months ${n(hv.kpr12, 3)}` : ''}`)}` : null) : num(fw3?.kpr) ? `${n(fw3.kpr, 3)} <small>3 months · ${esc(fw3.maps)} maps</small>` : num(s.kpr) ? n(s.kpr, 3) : null, u('kpr')],
      ['Tonight’s setting', tw ? `${tw === 'LAN' ? 'LAN' : 'Online'}${env?.[tonight]?.kpr != null ? ` · ${tw} KPR ${n(env[tonight].kpr, 2)} <small>(${esc(env[tonight].maps)} maps)</small>` : ''}` : null, u('environment')],
      ['Maps in the player’s sample', ho ? (num(hv.maps12) ? `${esc(hv.maps12)} ${hl3('12 months, every map')}` : null) : s.maps_played != null ? esc(s.maps_played) : null, u('sample')],
      ['Opponent', c?.match?.opponent ? esc(c.match.opponent) + (num(ork?.rank) ? ` <small>VRS #${esc(ork.rank)}</small>` : '') : null, u('opponent') ? 'Kills it gives up: used' : 0],
      ...(r.market.stat === 'hs' ? [['Headshot rate', ho ? (num(hv.hs3) ? `${n(hv.hs3, 1)}% ${hl3('3 months')}` : null) : num(fw3?.hs_pct) ? n(fw3.hs_pct, 1) + '%' : null, u('hs_per_kill')]] : []),
      ['Best of', c?.match?.bo ? 'BO' + esc(c.match.bo) : null, u('rounds') ? 'Expected rounds: used' : 0],
      ...(used.has('elo') ? [['Team strength', 'Elo ratings of both teams', true], ['Map length', 'Rounds each team’s maps usually last', true]] : []),
      ['Vs teams ranked like the opponent', rb && rb.maps ? `${sgn((rb.ratio - 1) * 100, 0)}% kills per round <small>(${esc(rb.maps)} maps vs #${Math.max(1, rb.opp_rank - (rb.band || 10))}–${rb.opp_rank + (rb.band || 10)})</small>` : null, 0],
      ['Team VRS rank', num(rk?.rank) ? `#${esc(rk.rank)}${rk.change ? ` <small>(${rk.change > 0 ? '▲' : '▼'}${Math.abs(rk.change)} in 4 weeks)</small>` : ''}` : null, 0],
      ['Opponent VRS rank', num(ork?.rank) ? `#${esc(ork.rank)}${ork.change ? ` <small>(${ork.change > 0 ? '▲' : '▼'}${Math.abs(ork.change)} in 4 weeks)</small>` : ''}` : null, 0],
      ['Rank gap', num(rk?.rank) && num(ork?.rank) ? `${rk.rank < ork.rank ? 'Team is ranked' : rk.rank > ork.rank ? 'Opponent is ranked' : 'Same rank'}${rk.rank !== ork.rank ? ` ${Math.abs(rk.rank - ork.rank)} places higher` : ''}` : null, 0],
      ['CT · T rating', hl && num(hl.ct_rating) ? `${n(hl.ct_rating, 2)} · ${n(hl.t_rating, 2)}` : null, 0],
      ['Round Swing', hl && num(hl.round_swing) ? sgn(hl.round_swing, 2) + '%' : null, 0],
      ['Recent kills per round', !ho && num(s.kpr_recent) ? `${n(s.kpr_recent, 3)}${num(s.trend_pct) ? ` <small>(${sgn(s.trend_pct, 0)}% vs the player’s window)</small>` : ''}` : null, 0],
      ['Head-to-head, team vs opponent', hc.h2h ? `${esc(hc.h2h.wins)}–${esc(hc.h2h.losses)} in series <small>12 months</small>` : null, 0],
      ['Win chance, betting markets', num(c?.p_win) ? `${pct(c.p_win)} ${teamMarketNote(doc, true)}` : null, 0],
      ['Opening kills', !ho && num(ck.opening?.kills_per_round) ? `${n(ck.opening.kills_per_round, 3)}/round · ${pc0(ck.opening.duel_win)} duels won` : null, 0],
      ['Trade kills', !ho && num(ck.trade_pr) ? n(ck.trade_pr, 3) + '/round' : null, 0],
      ho ? ['Days since last map', num(hv.days) ? `${esc(hv.days)} ${hl3(`last map ${shortDate(hv.newest)}`)}` : ck.rest_rule ? '30 or more' : null, ck.rest_rule ? 'Stake rule: max 1U' : 0]
        : ['Days since last map', num(ck.days_since_last_map) ? esc(ck.days_since_last_map) : null, num(ck.days_since_last_map) && ck.days_since_last_map >= 30 ? 'Stake rule: max 1U' : 0],
    ];
    out.push(sec('cs2-factors', 'Every factor', factorTable(rows, show) + (show ? note('Used = it moves this projection. Weight 0 = shown for context: a factor moves grades only after a chronological test.') : ''), true));
    if (rb && rb.maps) out.push(sec('cs2-rank-band', 'Vs similar-ranked opponents', kv([
      [`Vs teams ranked #${Math.max(1, rb.opp_rank - (rb.band || 10))}–${rb.opp_rank + (rb.band || 10)} <small>(opponent #${esc(rb.opp_rank)})</small>`, `${esc(rb.maps)} maps · ${n(rb.kpr * 22, 1)} kills/map`],
      ['Kills per round there', `${n(rb.kpr, 3)} <small>vs ${n(rb.kpr_all, 3)} overall</small>`],
      ['Difference', `<b class="${rb.ratio >= 1 ? 'h-fx-up' : 'h-fx-dn'}">${sgn((rb.ratio - 1) * 100, 0)}%</b> vs usual`],
      ['Teams', (rb.teams || []).length ? esc(rb.teams.slice(0, 8).join(', ')) : null]]) + note(`${esc(rb.source || 'HLTV')}, last 12 months · weight 0 in the grade.`), true));
    if (env && (env.lan || env.online)) out.push(sec('cs2-env', 'LAN vs online', kv([
      ['LAN', env.lan ? `${n(env.lan.kpr, 2)} KPR <small>(${esc(env.lan.maps)} maps)</small>` : null],
      ['Online', env.online ? `${n(env.online.kpr, 2)} KPR <small>(${esc(env.online.maps)} maps)</small>` : null],
      ['Tonight', tw ? `<b>${tw === 'LAN' ? 'LAN' : 'Online'}</b>${env.event ? ` <small>${esc(env.event)}</small>` : ''}` : null],
      ['Tonight vs overall average', num(env.ratio) ? `${sgn((env.ratio - 1) * 100, 0)}% kills per round` : null]]) + note('Last 12 months, every official map.'), true));
    if (!ho && s && (s.rating != null || s.form_windows)) {
      const tiles = ['3m', '6m', '12m'].filter(k => s.form_windows?.[k]).map(k => [`${k} KPR · HS%`, `${n(s.form_windows[k].kpr, 3)} <small>${s.form_windows[k].hs_pct ?? '–'}% HS · ${esc(s.form_windows[k].maps)} maps</small>`]);
      const win = esc(String(s.window || '').replace('last_', 'last ').replace(/_/g, ' '));
      out.push(sec('cs2-stats', `Stats · Maps 1–2${s.env ? ` · ${lanWord(s.env)} maps` : ''} · BO3.gg`, kv([...tiles,
        ['Rating', num(s.rating) ? `${n(s.rating, 2)} <small>${win}${s.maps_played != null ? ` · ${esc(s.maps_played)} maps` : ''}</small>` : null],
        ['KAST', num(s.kast) ? `${esc(s.kast)}% <small>${win}</small>` : null], ['Deaths / round', num(s.dpr) ? n(s.dpr, 3) : null],
        ['ADR', num(s.adr) ? esc(s.adr) : null],
        ['Recent KPR', num(s.kpr_recent) ? `${n(s.kpr_recent, 3)}${num(s.trend_pct) ? ` <small>${sgn(s.trend_pct, 0)}% vs window</small>` : ''}` : null]])));
    }
    const pm = (c?.per_map || []).filter(m => m.map);
    const props = hc.prop_maps || [];
    if (pm.length || props.length) out.push(sec('cs2-maps', 'Map pool', (pm.length ? table(['Map', 'KPR', 'Maps'], pm.map(m => `<tr><td>${esc(mapName(m.map))}</td><td>${n(m.kpr, 3)}</td><td>${esc(m.maps_played ?? 0)}</td></tr>`)) + note('BO3.gg, the player’s window.') : '')
      + (props.length ? `<p class="h-fx-lab">On the prop maps · last 6 months (HLTV)</p>` + table(['Map', 'Maps', 'KPR', 'Rating', 'ADR'], props.map(m => `<tr><td>${esc(m.map)}</td><td>${esc(m.maps)}</td><td>${n(m.kpr, 2)}</td><td>${n(m.rating, 2)}</td><td>${n(m.adr, 1)}</td></tr>`)) : '')));
    const vh = vetoHtml(doc?.veto, r.market.period === '1' || /map 1\b/i.test(r.market.period_label) && !/1.2|1.3/.test(r.market.period_label) ? '1' : null);
    const mt = c?.match || {};
    const matchBody = kv([['Opponent', mt.opponent ? esc(mt.opponent) + (mt.opponent_country ? ` <small>(${esc(mt.opponent_country)})</small>` : '') : null],
      ['Event', mt.event ? esc(mt.event) : null], ['Format', mt.bo ? 'Best of ' + esc(mt.bo) : null],
      ['Maps announced', (mt.maps || []).length ? mt.maps.map(x => esc(mapName(x))).join(' · ') : null],
      ['Team win chance', num(c?.p_win) ? `${pct(c.p_win)} ${teamMarketNote(doc, true)}` : null]]);
    if (matchBody || vh) out.push(sec('cs2-match', 'Match and map veto', matchBody + (vh ? `<p class="h-fx-lab">Map veto</p>${vh}` : '')));
    if (hl || hc.eco || hc.ranking || (hc.last5 || []).length) {
      const last = (hc.last5 || []).map(m => `<tr><td class="h-nw">${shortDate(m.date)}</td><td>${esc(m.map)}${m.number ? ` <small>M${esc(m.number)}</small>` : ''}</td><td>${esc(m.opponent)}</td><td class="h-nw">${esc(String(m.score ?? '–').replace(/-/g, '–'))}</td><td class="h-nw">${esc(String(m.kd ?? '–').replace(/-/g, '–'))}</td><td>${n(m.rating, 2)}</td></tr>`);
      const wr = x => x && x.played ? `${Math.round(100 * x.won / x.played)}% (${esc(x.played)})` : '–';
      out.push(sec('cs2-hltv', 'HLTV', kv([
        ['Rating 3.0', hl && num(hl.rating) ? `${n(hl.rating, 2)}${num(hl.ct_rating) ? ` <small>CT ${n(hl.ct_rating, 2)} · T ${n(hl.t_rating, 2)}</small>` : ''}` : null],
        ['Round Swing', hl && num(hl.round_swing) ? sgn(hl.round_swing, 2) + '%' : null],
        ['ADR · KAST · K/D', hl && num(hl.adr) ? `${n(hl.adr, 1)} · ${n(hl.kast, 1)}% · ${n(hl.kd, 2)}` : null],
        ['Eco-adjusted K/D · ADR · KAST', hc.eco ? `${n(hc.eco.ekd, 2)} · ${n(hc.eco.eadr, 1)} · ${n(hc.eco.ekast, 1)}%` : null],
        ['Team VRS rank', num(rk?.rank) ? `#${esc(rk.rank)}${rk.change ? ` (${rk.change > 0 ? '▲' : '▼'}${Math.abs(rk.change)} in 4 weeks)` : ''}` : null],
        ['Opponent VRS rank', num(ork?.rank) ? `#${esc(ork.rank)}` : null],
        ['Next match (HLTV)', hc.next_match ? `${esc(when(hc.next_match.time))} vs ${esc(hc.next_match.opponent)} · ${esc(hc.next_match.format || '')}` : null],
        ['Data up to', hl?.newest_map ? shortDate(hl.newest_map) : null]])
        + (hl?.window ? note(`Last ${esc(hl.window)} · ${esc(hl.maps)} maps.`) : '')
        + (hc.h2h ? `<p class="h-fx-lab">Team vs opponent · last 12 months: ${esc(hc.h2h.wins)}–${esc(hc.h2h.losses)} in series</p>` + table(['Map', 'Team win %', 'Opp win %'], (hc.h2h.map_win_rates || []).map(m => `<tr><td>${esc(m.map)}</td><td>${wr(m.team)}</td><td>${wr(m.opponent)}</td></tr>`)) : '')
        + (last.length ? `<p class="h-fx-lab">Last ${last.length} HLTV maps</p>` + table(['Date', 'Map', 'vs', 'Score', 'K–D', 'Rating'], last) : '')));
    }
    const mates = [...(c?.teammates || []), ...(c?.me?.n ? [{...c.me, me: true}] : [])].filter(m => m.n);
    if (mates.length > 1) {
      mates.sort((a, b) => (b.r || 0) - (a.r || 0));
      const maxR = Math.max(...mates.map(m => m.r || 0), 1.2);
      out.push(sec('cs2-mates', `Teammate ratings${num(c.team_kill_share) ? ` · ${pct(c.team_kill_share)} of team kills` : ''}`,
        `<ul class="h-fx-bars">${mates.map(m => `<li class="${m.me ? 'is-me' : ''}"><span>${esc(m.n)}</span><i><b style="width:${Math.round((m.r || 0) / maxR * 100)}%"></b></i><em>${n(m.r, 2)}</em></li>`).join('')}</ul>` + note('Active lineup only.')));
    }
    const awp = awpReading(ck.awp_note);
    const checks = kv([['Roster', ck.roster_confirmed ? `Confirmed${ck.standin_for ? ' · stand-in' : ''}` : ck.standin_for ? `Stand-in for ${esc(ck.standin_for)}` : null],
      ['AWP use', awp ? esc(awp) : null], ['Trade kills', num(ck.trade_pr) ? n(ck.trade_pr, 3) + '/round' : null],
      ['Opening kills', num(ck.opening?.kills_per_round) ? `${n(ck.opening.kills_per_round, 3)}/round · ${pc0(ck.opening.duel_win)} duels won` : null],
      ['Sample', (ck.sample || []).filter(f => !HEDGE.test(f)).length ? esc(ck.sample.filter(f => !HEDGE.test(f)).join('; ')) : null],
      ['Days since last map', num(ck.days_since_last_map) ? esc(ck.days_since_last_map) : null]]);
    if (checks) out.push(sec('cs2-checks', 'Checks', checks));
    const ca = c?.csapi;
    if (ca) out.push(sec('cs2-csapi', 'Second source check', kv([['Team (CS API)', `${esc(ca.team || '–')}${ca.vrs_rank ? ` · VRS #${esc(ca.vrs_rank)}` : ''}`],
      ['On that roster', ca.on_roster === true ? 'Yes' : ca.on_roster === false ? 'No' : null], ['Kills / map', `${n(ca.kills_per_map, 1)} · rating ${n(ca.rating, 2)}`],
      ['Round Swing', num(ca.swing) ? sgn(ca.swing, 2) + '%' : null], ['ADR · KAST', `${n(ca.adr, 1)} · ${n(ca.kast, 1)}%`],
      ['CT · T kills/map', `${n(ca.ct?.k, 1)} · ${n(ca.t?.k, 1)}`], ['Data up to', ca.newest_match ? esc(ca.newest_match) : null]]) + note(`All maps · last ${esc(ca.window || '')} · ${esc(ca.maps ?? '')} maps.`)));
    const fc = c?.faceit;
    if (fc) out.push(sec('cs2-faceit', 'FACEIT form', kv([['Account', `${esc(fc.nickname)} · lvl ${esc(fc.level)} · ${esc(fc.elo)} elo`],
      [`Last ${esc(fc.recent_n)} games`, `${esc(fc.avg_kills)} ${stat === 'headshots' ? 'kills' : 'kills'} · KPR ${esc(fc.kpr)}`], ['HS%', fc.avg_hs_pct != null ? esc(fc.avg_hs_pct) + '%' : null]]) + note('FACEIT games never count in the grade.')));
    return out;
  }

  /* ---------------------------------------------------------------- LoL: the classic card's panels (web/lol.html card + factorsHtml) */
  function lol(r, doc) {
    const L = doc?.lol_card;
    if (!L) return [];
    const out = [], tw = L.team_win || {}, m = tw.market || {}, F = L.factors;
    const pw = v => num(v) ? (v * 100).toFixed(1) + '%' : null;
    const win = kv([['Team win chance · model (Elo)', pw(tw.elo) ? `<b>${pw(tw.elo)}</b>` : null],
      ['Team win chance · market', m.found && num(m.p) ? `<b>${pw(m.p)}</b> <small>Polymarket${m.liquidity != null ? ' · $' + Number(m.liquidity).toLocaleString() + ' liquidity' : ''}</small>` : null]]);
    if (F && Array.isArray(F.factors)) {
      const inG = F.model === 'lol-1f';
      const rows = F.factors.filter(x => x.key !== 'no_history' && !/^lg_|_missing$/.test(x.key || ''));
      const eff = x => x.effect_pct == null || !inG ? '<span class="h-fx-w0">Weight 0</span>' : `<b class="${x.effect_pct >= 0 ? 'h-fx-up' : 'h-fx-dn'}">${x.effect_pct >= 0 ? '+' : '−'}${Math.abs(x.effect_pct).toFixed(1)}%</b>`;
      const tr = x => `<tr><td>${esc(x.factor)}</td><td>${x.value == null ? '–' : (+x.value).toFixed(2)}</td><td>${eff(x)}</td></tr>`;
      const head = ['Factor', 'Value', 'Effect'];
      out.push(sec('lol-factors', 'Every factor',
        note(inG && num(F.multiplier) ? `In this grade: the projection is ${F.multiplier >= 1 ? 'raised' : 'lowered'} ${Math.abs((F.multiplier - 1) * 100).toFixed(1)}% by these factors together.` : 'Measured for this stat at weight 0: the test against results did not pass, so they do not move this grade.')
        + table(head, rows.slice(0, 8).map(tr)) + (rows.length > 8 ? `<details class="h-fx-more"><summary>All ${rows.length} factors</summary>${table(head, rows.slice(8).map(tr))}</details>` : '')
        + note(`Values are this player’s numbers relative to the role average (log ratios; 0 = average).${(F.not_pre_match || []).length ? ` Not in any grade (decided after props close, or no data source yet): ${esc(F.not_pre_match.join('; '))}.` : ''}`), true));
    }
    if (win) out.push(sec('lol-win', 'Team win chance', win + note('The model’s win chance is in the projection. The market’s is saved with every forecast and is tested against results before it can count.'), true));
    const per = L.recent_per_game, games = {'game 1 only': 1, 'games 1 and 2 added': 2, 'games 1, 2 and 3 added': 3}[L.scope_games];
    out.push(sec('lol-model', 'The model', kv([['Projection (expected total)', num(r.scout.projection) ? n(r.scout.projection, 2) : null],
      ['Median · 80% range', L.median != null ? `${esc(L.median)} · ${(L.range80 || []).length ? L.range80.map(esc).join('–') : '–'}` : null],
      ['Recent average (not the projection)', num(per) ? `${n(per, 2)} a game over the last ${esc(L.recent_games)} games${games ? ` · ${n(per * games, 1)} over ${games} game${games > 1 ? 's' : ''}` : ''}` : null],
      ['Maps counted', L.scope_games ? esc(L.scope_games) : null], ['Line type', L.line_type_note ? esc(L.line_type_note) : null]])
      + ((L.drivers || []).length ? `<p class="h-fx-lab">What this projection uses</p><ul class="h-fx-ul">${L.drivers.map(d => `<li>${esc(d)}</li>`).join('')}</ul>` : '')
      + ((L.not_modelled || []).length ? `<p class="h-fx-lab">Not in this projection</p><p class="h-history-note">${esc(L.not_modelled.join('; '))}</p>` : '')));
    const t = L.times || {};
    out.push(sec('lol-times', 'Times', kv([['Line posted at this number', t.line_seen ? esc(when(t.line_seen)) : null], ['Line last checked', t.line_checked ? esc(when(t.line_checked)) : null],
      ['Forecast saved', t.forecast_at ? esc(when(t.forecast_at)) : null]])));
    return out;
  }

  /* ---------------------------------------------------------------- NBA / NFL: the classic player page (web/sports/app.js renderPlayer) */
  const median = xs => {const s = xs.slice().sort((a, b) => a - b), m = Math.floor(s.length / 2);return s.length ? (s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2) : null;};
  const sd = xs => {if (xs.length < 2) return null;const mu = xs.reduce((a, b) => a + b, 0) / xs.length;return Math.sqrt(xs.reduce((a, b) => a + (b - mu) * (b - mu), 0) / (xs.length - 1));};
  const outcome = (v, ln) => v > ln ? 'over' : v < ln ? 'under' : 'push';
  /* web/sports/stats.js windowSummary: the first n PLAYED games with a value (n null = all given) */
  function summary(games, ln, nn) {
    const played = games.filter(g => g.pl && num(g.v)), w = nn ? played.slice(0, nn) : played, vals = w.map(g => g.v);
    const o = {n: vals.length, mean: null, median: null, sd: null, min: null, max: null, over: 0, under: 0, push: 0, from: w.length ? w[w.length - 1].d : null, to: w.length ? w[0].d : null};
    if (!vals.length) return o;
    o.mean = vals.reduce((a, b) => a + b, 0) / vals.length;o.median = median(vals);o.sd = sd(vals);o.min = Math.min(...vals);o.max = Math.max(...vals);
    if (num(ln)) vals.forEach(v => {o[outcome(v, ln)] += 1;});
    return o;
  }
  /* web/sports/stats.js splits over the last 82 played games */
  function splits(games, ln, opp) {
    const g = games.filter(x => x.pl).slice(0, 82), rows = [];
    const add = (label, gs) => {const s = summary(gs, ln, null);if (s.n > 0) rows.push({label, ...s});};
    add('Home', g.filter(x => x.h === true));add('Away', g.filter(x => x.h === false));
    if (opp) add('vs ' + opp, g.filter(x => x.o === opp));
    add('Regular season', g.filter(x => x.t === 'regular'));add('Postseason', g.filter(x => x.t === 'postseason'));
    return rows;
  }
  const REASONS = {market_only_baseline: 'Market-only: the chance comes from Kalshi prices for this player and stat, not from the player’s own statistics.',
    kalshi_quote_time_unknown: 'Kalshi does not timestamp its quotes; their age is measured from when Grader observed them.',
    between_rungs: 'The line sits between two Kalshi rungs; the chance blends the reading from both.', same_line: 'Kalshi lists this exact line.',
    one_sided_shift: 'Read from the nearest Kalshi rung on one side of the line, moved to this line with the stat’s measured spread.',
    line_gap_beyond_fitted_range: 'The nearest Kalshi rung is far from this line, so the reading leans on the fitted shape.',
    statistical_only: 'Built from the player’s own game statistics; book prices are not an input.',
    deterministic_quadrature: 'Over, Under and Push are read exactly from the projected distribution at this line.'};
  const DVP = {dvp: 1, dvp_rank: 1, dvp_allowed_pg: 1, opp_pos_allowed: 1, opp_pos_rank: 1, opp_pos_allowed_pg: 1, opp_def_rank: 1};
  function sports(r, doc) {
    const S = doc?.sports_card;
    if (!S) return [];
    const out = [], ln = Number(r.offer.line), dp = ln === 0.5 ? 2 : 1, stat = esc(statName(r)), games = S.games || [], opp = S.next_opp || r.player.opponent || '';
    /* lw-1209: a card opened from a withheld row prints no chance - no distribution chart, no ladder - even when the doc it read
       is newer (the line moved and the moved line is unheld: same offer id) or its own record is withheld */
    const fc = S.forecast, det = r.scout?.chance_withheld || doc?.record?.scout?.chance_withheld ? null : S.detail;
    /* every factor: the forecast's own inputs (used) and the matchup engine's values (weight 0) */
    const eng = (S.engine?.rows || []).filter(x => x.label && !HEDGE.test(x.label) && x.value != null && !(typeof x.value === 'string' && HEDGE.test(x.value)));
    const val = v => typeof v === 'boolean' ? (v ? 'Yes' : 'No') : num(v) ? n(v, Math.abs(v) < 10 ? 2 : 1) : esc(String(v));
    const fRows = [...(fc?.inputs || []).filter(x => x.label && x.value != null).map(x => [esc(x.label), val(x.value), true]),
      ...eng.map(x => [`${esc(x.label)}${x.n ? ` <small>n=${esc(x.n)}</small>` : ''}`, val(x.value), 0])];
    const part = games.filter(g => g.pl && num(g.p)), pAvg = k => {const w = part.slice(0, k);return w.length ? w.reduce((a, g) => a + g.p, 0) / w.length : null;};
    if (part.length >= 3) fRows.push([`${esc(S.part_label)} per game <small>last 3 · last 10</small>`, `${n(pAvg(3), 1)} · ${n(pAvg(10), 1)}`, 0]);
    const venue = S.next_home === true ? 'Home' : S.next_home === false ? 'Away' : null;
    if (venue) fRows.push(['Venue', venue + (opp ? ' vs ' + esc(opp) : ''), 0]);
    out.push(sec('sp-factors', 'Every factor', factorTable(fRows, true) + note('Used = an input this forecast was computed from. Weight 0 = shown for context: a factor moves grades only after a chronological test.'), true));
    if (fc) {
      const interval = X.forecastRange?.(r.scout, fc.interval, fc.mean)
        && X.forecastRange(doc?.record?.scout, fc.interval, fc.mean);
      const remade = !!fc.at && !!fc.projection_at && Date.parse(fc.projection_at) !== Date.parse(fc.at);
      let h = kv([['Projected', num(fc.mean) ? `<b>${n(fc.mean, 1)}</b>` : null], ['80% range', interval ? `${esc(interval[0])}–${esc(interval[1])}${fc.median != null ? ` · median ${esc(fc.median)}` : ''}` : null],
        /* the chance and the projection can be made hours apart: each time has its own name */
        [remade ? 'Chance forecast made' : 'Forecast made', fc.at ? esc(when(fc.at)) : null],
        ['Projection updated', remade || !fc.at && fc.projection_at ? esc(when(fc.projection_at)) : null],
        /* fc-confirm-1204: the last forward run that re-made this forecast from the same inputs (only when later) */
        ['Re-checked with the same inputs', fc.confirmed_at && Date.parse(fc.confirmed_at) > Date.parse(fc.at || '') ? esc(when(fc.confirmed_at)) : null]]);
      const bins = (det?.bins || []).filter(b => b[2] > 0.0005);
      if (bins.length) {
        const mx = Math.max(...bins.map(b => b[2]));
        h += `<p class="h-fx-lab">Outcome distribution</p><div class="h-fx-dist" role="img" aria-label="Chance of each ${stat} total">${bins.map(b => {const mid = b[0] + (b[1] - 1) / 2;return `<i class="${mid > ln ? 'is-over' : mid < ln ? 'is-under' : 'is-push'}" style="height:${Math.max(2, Math.round(b[2] / mx * 100))}%" title="${esc(b[0] + (b[1] > 1 ? '–' + (b[0] + b[1] - 1) : ''))}: ${pct(b[2])}"></i>`;}).join('')}</div>`
          + `<details class="h-fx-more"><summary>Distribution as a table</summary>${table(['Value', 'Chance'], bins.filter(b => b[2] >= 0.005).map(b => `<tr><td>${esc(b[0])}${b[1] > 1 ? '–' + esc(b[0] + b[1] - 1) : ''}</td><td>${pct(b[2])}</td></tr>`))}</details>`;
      }
      /* sweep-1212: the rung at this line is the board's own chance; a calibrated board chance (ladder_scope "this_line") has no
         chance at other lines to print, so only this line is listed */
      const one = det?.ladder_scope === 'this_line';
      /* the card's chance can hold more than this model (book prices, recent form): then these numbers are the model's alone */
      const sc = r.scout || {}, rung = (det?.ladder || []).find(x => x.line === ln);
      /* NBA: the sport's own chance, and so the rung, is already the model and the book prices together (grade_every _together says so) */
      const mixed = sc.ap !== 'model+books' && (sc.validation?.books > 0 || (!sc.ap || sc.ap === 'model') && /^Our model and \d+ /.test(sc.validation?.detail || ''));
      const differs = sc.ap === 'model+books' || !!rung && num(rung.p_over) && num(sc.p_over) && Math.abs(rung.p_over - sc.p_over) >= 0.0005, apart = differs && !mixed;
      if ((det?.ladder || []).length) h += `<p class="h-fx-lab">${one ? 'At this line' : 'At another line'}</p>` + table(['Line', 'Over', 'Under', 'Push'], det.ladder.map(x => `<tr class="${x.line === ln ? 'is-selected' : ''}"><td>${esc(x.line)}${x.stored ? ' <small>this forecast</small>' : ''}</td><td>${pct(x.p_over)}</td><td>${pct(x.p_under)}</td><td>${pct(x.p_push)}</td></tr>`)) + note(apart ? 'This model’s own chance. The card’s chance at the top is a separate number.' : differs ? 'The card’s chance at the top is a separate number.' : one ? 'The chance shown on the board for this line. Each offered line’s chance is calibrated at that line, so other lines are not listed.' : 'Every line is read from this forecast’s one distribution. Other books may not offer these lines.');
      if ((fc.inputs || []).length) h += `<p class="h-fx-lab">Inputs the model used</p>` + table(['Input', 'Value'], fc.inputs.map(x => `<tr><td>${esc(x.label)}${x.definition ? `<small class="h-fx-def">${esc(x.definition)}</small>` : ''}</td><td>${x.value == null ? '–' : esc(String(x.value))}</td></tr>`));
      const why = (fc.reasons || []).filter(c => !/^gp_band:/.test(c) && !/^gp:/.test(c)).map(c => c !== 'statistical_only' || !apart && !mixed ? REASONS[c] : mixed ? 'The projection is built from the player’s own game statistics. The chance also holds book prices.' : 'Built from the player’s own game statistics.').filter(t => t && !HEDGE.test(t));
      if (why.length) h += `<p class="h-fx-lab">Why this number</p><ul class="h-fx-ul">${why.map(t => `<li>${esc(t)}</li>`).join('')}</ul>`;
      if ((fc.contributions || []).length) h += table(['Computed contribution', 'Effect'], fc.contributions.map(c => `<tr><td>${esc(c.label)}</td><td>${n(c.value, 2)}</td></tr>`));
      out.push(sec('sp-forecast', apart ? (/books/.test(sc.ap || '') ? 'Our model before prices' : 'Our model alone') : 'Grader projection', h, true));
    }
    if (games.length) {
      const seasons = games.filter(g => g.pl), season = seasons.length ? seasons[0].s : null, sg = games.filter(g => g.s === season);
      const w = [[5, summary(games, ln, 5)], [10, summary(games, ln, 10)], [20, summary(games, ln, 20)], ['Season', summary(sg, ln, null)]].filter(([, s]) => s.n);
      const dnp = games.slice(0, 20).filter(g => !g.pl).length;
      let h = table(['Window', 'Games', 'Mean', 'Median', 'Spread', `At ${esc(r.offer.line)}`], w.map(([k, s]) => `<tr><td>${k === 'Season' ? 'Season' : 'L' + k}</td><td>${s.n}</td><td>${n(s.mean, dp)}</td><td>${n(s.median, 1)}</td><td><span class="h-nw">sd ${n(s.sd, 1)}</span> · <span class="h-nw">${n(s.min, 0)}–${n(s.max, 0)}</span></td><td><span class="h-nw">Over ${s.over}</span> · <span class="h-nw">Under ${s.under}</span>${s.push ? ` · <span class="h-nw">Push ${s.push}</span>` : ''}</td></tr>`));
      if (dnp) h += note(`Did not play in ${dnp} of the team’s last 20 games (not counted).`);
      const sp = splits(games, ln, opp);
      if (sp.length) h += `<p class="h-fx-lab">Splits (last ${Math.min(82, games.filter(g => g.pl).length)} games held)</p>` + table(['Split', 'Games', 'Mean', 'Median', 'Over', 'Under', 'Push'], sp.map(x => `<tr><td>${esc(x.label)}</td><td>${x.n}</td><td>${n(x.mean, dp)}</td><td>${n(x.median, 1)}</td><td>${x.over}</td><td>${x.under}</td><td>${x.push}</td></tr>`)) + note('Descriptive only: splits move the projection only after a chronological test.');
      out.push(sec('sp-splits', `History and splits · ${statName(r)}`, h, true));
    }
    /* matchup: opponent defence vs position (the factor engine's rows) and his own games vs tonight's opponent */
    const dv = eng.filter(x => DVP[x.key]);
    const vs = games.filter(g => g.pl && num(g.v) && opp && g.o === opp), sm = vs.length ? summary(vs, ln, null) : null, dec = sm ? sm.over + sm.under : 0;
    const mu = (dv.length ? `<p class="h-fx-lab">${esc(opp || 'Opponent')} defense vs position</p><ul class="h-fx-ul">${dv.map(x => `<li>${esc(x.label)}: <b>${x.key === 'dvp' || x.key === 'opp_pos_allowed' ? n(x.value, 2) + '× the league average allowed' : /rank/.test(x.key) ? '#' + n(x.value, 0) : n(x.value, 1) + ' per game'}</b>${x.n ? ` <small>n=${esc(x.n)}</small>` : ''}</li>`).join('')}</ul>` : '')
      + (sm ? `<p class="h-fx-lab">${esc(r.player.name)} vs ${esc(opp)}</p>` + kv([['Games', `${sm.n} <small>${dayYear(sm.from)} – ${dayYear(sm.to)}</small>`], ['Average', `${n(sm.mean, dp)} ${stat.toLowerCase()} · median ${n(sm.median, 1)}`],
        [`At ${esc(r.offer.line)}`, `Over ${sm.over} · Under ${sm.under}${sm.push ? ` · Push ${sm.push}` : ''}${dec ? ` · Over in ${pct(sm.over / dec)} of ${dec} decided` : ''}`]]) : '');
    if (mu) out.push(sec('sp-matchup', `Matchup · ${statName(r)}`, mu + note('Descriptive: matchup numbers move the Grader projection only after a chronological test.')));
    /* minutes / opportunity trend and the opportunity averages by window */
    const tr = part.slice(0, 20).reverse();
    let oh = '';
    if (tr.length >= 2) {
      const mx = Math.max(...tr.map(g => g.p), 1);
      oh += `<div class="h-fx-spark" role="img" aria-label="${esc(S.part_label)} in the last ${tr.length} games">${tr.map(g => `<i style="height:${Math.max(4, Math.round(g.p / mx * 100))}%" title="${dayYear(g.d)}: ${esc(g.p)}"></i>`).join('')}</div>` + note(`${esc(S.part_label)}, last ${tr.length} games (oldest left). Last 3: ${n(pAvg(3), 1)} · last 10: ${n(pAvg(10), 1)}.`);
    }
    /* football: a workload that is 0 in every window is not this player's job (the Role tab's own rule) */
    const stats = (S.stats || []).filter(x => (x.windows || []).length && !(/^(nfl|cfb)$/.test(r.sport) && x.windows.every(w => w.mean === 0)));
    if (stats.length) oh += table(['Per game', ...stats[0].windows.map(w => esc(w.window))], stats.map(x => `<tr><td>${esc(x.label)}</td>${x.windows.map(w => `<td>${n(w.mean, 1)} <small>n=${esc(w.n)}</small></td>`).join('')}</tr>`));
    /* audit-cards-1210 (NBA): the minutes / role change leads this panel, and the panel is the first context panel (before the
       splits) whenever it has something to show. Values from the factor engine's own rows, weight 0. */
    if (r.sport === 'nba') {
      const ek = k => eng.find(x => x.key === k && num(x.value) && x.status !== 'proxy');
      const rc = ek('role_change'), sr = ek('starter_rate_l10');
      const rch = kv([['Minutes change <small>last 3 vs last 10</small>', rc ? `${rc.value > 0 ? '+' : rc.value < 0 ? '−' : ''}${Math.abs(rc.value).toFixed(1)} min` : null],
        ['Started <small>share of the last 10</small>', sr ? `${(sr.value * 100).toFixed(1)}%` : null]]);
      if (rch) oh = rch + oh;
    }
    if (oh) {
      const u = sec('sp-usage', `${S.part_label} and role`, oh), at = r.sport === 'nba' ? out.findIndex(h => h.includes('data-fx="sp-splits"')) : -1;
      if (at >= 0) out.splice(at, 0, u); else out.push(u);
    }
    if (eng.length) {
      const groups = new Map();eng.forEach(x => {const g = x.group || 'Context';if (!groups.has(g)) groups.set(g, []);groups.get(g).push(x);});
      out.push(sec('sp-engine', `${S.engine.label || 'Matchup and role context'} · ${eng.length} values`, `<div class="h-scroll-x"><table class="h-fx-table"><thead><tr><th>Factor</th><th>Value</th><th>Source</th></tr></thead><tbody>${[...groups].map(([g, xs]) => `<tr class="h-fx-group"><th colspan="3">${esc(g)}</th></tr>` + xs.map(x => `<tr><td>${esc(x.label)}${x.n ? ` <small>n=${esc(x.n)}</small>` : ''}</td><td>${val(x.value)}</td><td><small>${esc(x.source || '')}</small></td></tr>`).join('')).join('')}</tbody></table></div>`
        + note(`Values only, no weights${S.engine.as_of ? `. Only games finished and lines observed before ${esc(when(S.engine.as_of))} are used` : ''}.`)));
    }
    return out;
  }

  /* ---------------------------------------------------------------- every book's odds for this prop (owner 2026-11-09) */
  const amer = d => {if (!num(d) || d <= 1) return null;const a = d >= 2 ? Math.round((d - 1) * 100) : -Math.round(100 / (d - 1));return (a > 0 ? '+' : '−') + Math.abs(a);};
  function priceText(d, pref) {
    if (!num(d) || d <= 1) return null;
    const a = amer(d), dd = d.toFixed(2);
    return pref === 'decimal' ? `<b>${dd}</b> <small>${a}</small>` : `<b>${a}</b> <small>${dd}</small>`;
  }
  /* one side of a quote, as the site reads it: a sportsbook's decimal price (American beside it), an exchange's bid / ask, a pick'em
     app's payout modifier, or the app's standard payout */
  function sideCell(o, kind, pref) {
    if (!o) return {html: null};
    if (o.offered === false) return {html: null};
    if (num(o.dec)) return {html: priceText(o.dec, pref), dec: o.dec};
    if (o.bidask) return {html: esc(o.bidask)};
    if (num(o.mult) && o.mult !== 1) return {html: `<b>${o.mult.toFixed(2)}×</b> <small>payout</small>`, mult: o.mult};
    return {html: kind === 'pickem' ? 'Standard' : 'Listed'};
  }
  /* an exchange's bid and ask in cents; with one of them missing the other says which it is */
  const pairCents = v => String(v).replace(/^\s*(\S*)\s*\/\s*(\S*)\s*$/, (m, b, a) => {const c = x => Number(x) >= 0 && Number(x) <= 1 ? +(Number(x) * 100).toFixed(1) + '¢' : x;return b && a ? c(b) + ' / ' + c(a) : a ? 'ask ' + c(a) : b ? 'bid ' + c(b) : m;});
  function oddsRows(r, doc, ctx) {
    const rows = [], seen = new Set(), base = p => String(p || '').split(':').pop().toLowerCase();
    const add = x => {const k = base(x.platform) + '|' + x.line + '|' + (/^standard$/i.test(x.type || '') ? '' : x.type || '');   /* the app's own row and the player file's copy of it are one line */if (seen.has(k)) return;seen.add(k);rows.push(x);};
    const P = ctx.platforms || {};
    for (const b of doc?.books || []) {           // the board's own rows of this prop: every app and line, alternates included
      const pl = P[b.platform] || {}, kind = pl.kind === 'decimal' ? 'book' : 'pickem';
      const type = ctx.lineKind ? ctx.lineKind(b.platform, b.line_type) : (b.line_type && b.line_type !== 'standard' ? b.line_type : '');
      /* the hub's own Lines-tab reading (linesHtml quoteText): decimal books' payout is the price; an app's own price unit is never odds */
      const side = s => !s ? null : pl.price_comparable === false ? {offered: s.offered, text: num(s.price) ? `${pl.price_label || 'App price'} ${s.price.toFixed(2)}` : 'Listed'}
        : {offered: s.offered, dec: kind === 'book' ? (num(s.payout) && s.payout > 1 ? s.payout : null) : num(s.price) && s.price > 1 ? s.price : null, mult: kind === 'pickem' ? s.payout : null};
      add({platform: b.platform, label: b.platform_label, line: b.line, type: type || (b.line_type && b.line_type !== 'standard' ? b.line_type : ''), kind, over: side(b.over), under: side(b.under), seen: b.seen_at, mine: b.row_id === r.offer.offer_id});
    }
    for (const q of doc?.sports_card?.quotes || []) {   // NBA / NFL: every book quote the player file holds for this market
      const side = s => !s || !Object.keys(s).length ? null : {offered: s.offered !== false, dec: s.price_format === 'decimal' && num(s.price) ? s.price : null,
        bidask: s.bid != null || s.ask != null ? pairCents(`${s.bid ?? ''} / ${s.ask ?? ''}`) : null, mult: num(s.multiplier) ? s.multiplier : null};
      const v = q.variant && !['standard', 'balanced', 'main', 'ladder_rung'].includes(q.variant) ? String(q.variant).replace(/_/g, ' ') : '';
      add({platform: q.platform, label: q.label || (ctx.bookLabel ? ctx.bookLabel(q.platform) : q.platform), line: q.line, type: v, kind: q.over?.price_format === 'decimal' || q.under?.price_format === 'decimal' ? 'book' : 'pickem',
           over: side(q.over), under: side(q.under), seen: q.seen_at});
    }
    const mb = doc?.market_books;                 // sportsbooks and exchanges at this line and others
    for (const b of [...(mb?.same || []), ...(mb?.other || [])]) {
      const one = v => v == null ? null : typeof v === 'number' ? {offered: true, dec: v} : {offered: true, bidask: pairCents(v)};
      add({platform: b.platform, label: b.platform_label, line: b.line, type: b.kind === 'mid' ? 'exchange' : '', kind: 'book', over: one(b.over), under: one(b.under), seen: b.seen_at});
    }
    for (const [label, line, bk, o, u] of ctx.extra || []) add({platform: bk, label, line, type: '', kind: 'pickem', over: o == null ? null : {offered: true, text: o || 'Listed'}, under: u == null ? null : {offered: true, text: u || 'Listed'}, seen: null});
    const out = rows.filter(x => x.line != null && (x.over?.offered || x.under?.offered));
    /* qa-boards-1210 (boards-16): the market list repeats an app line the card already lists from its own feed (PrizePicks 17 as a
       bare "Listed" row beside "PrizePicks Standard 17", checked 2 min ago): "4 lines · 4 pick'em" over 3 shown books. Listed once. */
    return out.filter(x => !(x.seen == null && x.kind === 'pickem' && out.some(o => o !== x && o.seen != null && base(o.platform) === base(x.platform) && Number(o.line) === Number(x.line))));
  }
  /* best per side: the Over's lowest line, the Under's highest; at the same line the higher price (sportsbooks) or payout (apps) */
  function bestOf(rows, sd) {
    const val = x => x[sd]?.dec || x[sd]?.mult || 1;
    let best = null;
    for (const x of rows) {
      if (!x[sd]?.offered) continue;
      if (!best) {best = x;continue;}
      const l = Number(x.line), bl = Number(best.line);
      if (sd === 'over' ? l < bl : l > bl) best = x;
      else if (l === bl && val(x) > val(best)) best = x;
    }
    /* "Best" needs something worse beside it: one number everywhere at no better price is not a best line, on either side */
    const beats = y => y !== best && y[sd]?.offered && (Number(y.line) !== Number(best.line) || !!best[sd].dec && !!y[sd].dec && val(best) > val(y) || !!best[sd].mult && !!y[sd].mult && val(best) > val(y));
    return best && rows.some(beats) ? best : null;
  }
  function oddsHtml(r, doc, ctx) {
    // A price repeated in the player file belongs to its selectable board
    // row. Keep that row's own clock and both of its current side checks.
    // Distinct lines and variants stay available as read-only references.
    const fold = !!ctx.selectable?.length;
    const key = (platform, line, type) => JSON.stringify([String(platform).split(':').pop().toLowerCase(), line, String(type || 'standard').toLowerCase()]);
    const shown = new Set((ctx.selectable || []).map(q => key(q.offer.platform, q.offer.line, q.market.line_type)));
    const all = oddsRows(r, doc, ctx);
    if (!all.length) return '';
    const rows = all.filter(x => !shown.has(key(x.platform, x.line, x.type)))
      .sort((a, b) => Number(a.line) - Number(b.line) || String(a.label).localeCompare(String(b.label)));
    const ka = (doc?.sports_card?.kalshi || []);
    const ladder = ka.length ? `<details class="h-fx-more"><summary>Kalshi ladder · ${ka.length} ${ka.length === 1 ? 'rung' : 'rungs'}</summary>${table(['Rung (Over)', 'YES bid', 'YES ask', 'Volume', 'Open interest', 'Seen'], ka.map(k => `<tr><td>${esc(k.line)}</td><td>${k.bid != null ? Math.round(k.bid * 100) + '¢' : '–'}</td><td>${k.ask != null ? Math.round(k.ask * 100) + '¢' : '–'}</td><td>${k.volume != null ? esc(Math.round(k.volume)) : '–'}</td><td>${k.oi != null ? esc(Math.round(k.oi)) : '–'}</td><td>${k.seen_at ? esc(ctx.age ? ctx.age(k.seen_at) : when(k.seen_at)) : ''}</td></tr>`))}</details>` : '';
    if (!rows.length) return ladder;
    const pref = ctx.oddsPref === 'decimal' ? 'decimal' : 'american';
    // A subset of reference prices cannot establish the best board offer.
    const bo = fold ? null : bestOf(rows, 'over'), bu = fold ? null : bestOf(rows, 'under');
    const cell = (x, sd, best) => {
      const s = x[sd];
      const c = !s || s.offered === false ? {html: null} : s.text ? {html: esc(s.text)} : sideCell(s, x.kind, pref);
      if (!c.html) return '<td class="h-odds-na"></td>';
      return `<td class="${best ? 'is-best' : ''}">${c.html}${best ? ' <span class="h-odds-best">Best</span>' : ''}</td>`;
    };
    const line = x => x.line === r.offer.line ? `<b>${esc(x.line)}</b>` : esc(x.line);
    const kinds = rows.filter(x => x.kind === 'book').length, apps = rows.length - kinds;
    const tableHtml = `<section class="h-odds" aria-labelledby="hub-odds-h"><div class="h-sec-head"><h4 id="hub-odds-h">${fold ? 'Other prices' : 'All odds for this prop'}</h4><small>${rows.length} ${rows.length === 1 ? 'line' : 'lines'}${apps ? ` · ${apps} pick’em` : ''}${kinds ? ` · ${kinds} sportsbook` : ''}</small></div>
      <div class="h-scroll-x"><table class="h-odds-table"><thead><tr><th>Book</th><th>Line</th><th>Over</th><th>Under</th><th class="h-odds-seen">Seen</th></tr></thead><tbody>${rows.map(x => `<tr class="${x.mine ? 'is-selected' : ''}"><th scope="row">${esc(x.label || x.platform)}${x.type ? ` <small>${esc(x.type)}</small>` : ''}${x.seen ? `<small class="h-odds-seen-m">Seen ${esc(ctx.age ? ctx.age(x.seen) : when(x.seen))}</small>` : ''}</th><td>${line(x)}</td>${cell(x, 'over', x === bo)}${cell(x, 'under', x === bu)}<td class="h-odds-seen">${x.seen ? `<time datetime="${esc(x.seen)}" title="${esc(when(x.seen))}">${esc(ctx.age ? ctx.age(x.seen) : when(x.seen))}</time>` : ''}</td></tr>`).join('')}</tbody></table></div>
      <p class="h-history-note">${bo || bu ? 'Best marks the lowest Over line or highest Under line, then the better price at the same line. ' : ''}${kinds ? 'Sportsbook prices are ' + (pref === 'decimal' ? 'decimal with American odds' : 'American with decimal odds') + '. ' : ''}${apps ? 'Pick’em apps show payout modifiers. ' : ''}Comparing prices here doesn’t change this grade.</p>${fold ? '' : ladder}</section>`;
    return fold ? `<details class="h-fx-more h-price-references"><summary>More prices · ${rows.length} ${rows.length === 1 ? 'line' : 'lines'}</summary>${tableHtml}</details>${ladder}` : tableHtml;
  }

  /* the sample's unit agrees with its count: 1 game, 1 map */
  const giUnit = s => Number(s.n) === 1 ? ({games: 'game', maps: 'map'}[s.unit] || s.unit || '') : (s.unit || '');
  /* ---------------------------------------------------------------- "Behind the grade" (owner 2026-11-11: every input and rule behind a grade)
   * doc.grade_inputs is built on the server (card_grade_inputs.py) from the board record and the saved forecast: one shape for every
   * sport. This panel only prints it. The headline numbers are the board record's own (r.scout / r.offer); when the doc was read for
   * an earlier grade of this line (the doc is shared for a few seconds) only the record's numbers are printed, never a stale input. */
  const giP = v => (v * 100).toFixed(1) + '%';   /* chances to 0.1%, as on the board row and the card's headline */
  const gi1 = v => (+v).toFixed(1);                /* the projection as the board prints it */
  const giN = v => String(+(+v).toFixed(2));
  const giRow = (k, v) => v ? `<tr><th scope="row">${k}</th><td>${v}</td></tr>` : '';
  const giTable = (cls, caption, head, rows) => rows.length ? `<table class="h-gi-table ${cls}"><caption>${esc(caption)}</caption>${head ? `<thead><tr>${head.map((h, i) => `<th scope="col"${i ? ' class="h-gi-num"' : ''}>${esc(h)}</th>`).join('')}</tr></thead>` : ''}<tbody>${rows.join('')}</tbody></table>` : '';
  function giEffect(f) {
    if (!num(f.effect) || f.direction === 'none' || !f.direction) return '<span class="h-gi-used">Used</span>';
    const up = f.direction === 'up', a = Math.abs(f.effect);
    return `<span class="${up ? 'h-gi-up' : 'h-gi-dn'}"><span aria-hidden="true">${up ? '▲' : '▼'}</span> ${up ? '+' : '−'}${f.effect_unit === 'stat' ? a.toFixed(2) : a.toFixed(1) + '%'} <span class="h-gi-word">${up ? 'up' : 'down'}</span></span>`;
  }
  /* lu-1 "Line vs usual" (owner 2026-11-29: "if a line is higher than usual there must be a reason"): the server's member-safe item
   * (card_grade_inputs.line_vs_usual, kept ONCE by attach_line_vs_usual: grade_inputs when present, else the doc) or a raw
   * line_usual.block + headline. This guard is the Python one again (tests/test_card_line_vs_usual.py pins the code lists to
   * line_usual.CODES / UP / DOWN): shown only for a moved line whose numbers are THIS row's line (an extra book's row reads only
   * its own doc block, never the board line's grade_inputs); registered codes only, each pointing the way the line moved (an EITHER
   * code by its own "points"); a hedge word drops the headline (no item) or that reason; a closing-basis usual that differs from
   * the card's own "Avg closing line" tile shows nothing (never two numbers under one label); internal keys never reach the page.
   * Every reason is weight 0. No reason on file = the gap alone, never a made-up reason.
   * Item 5 (owner 2026-11-29): this is the USUAL-LINE block only (current line vs the closing lines of the player's PRIOR games,
   * dated "as of" the latest of those games: usual_as_of / last / the tile's newest closing mark, never a build time); the closing
   * comparison (this pick's original line vs this event's closing line) is admin only and never read here.
   * Item 6: the card calls it context ("Context only—not used in your grade"); the technical weight-0 wording sits in details. */
  const LVU_LABEL = 'Context only—not used in your grade';
  const LVU_HEDGE = /\b(unconfirmed|may|likely|pending|unknown|questionable|doubtful|probable|day[-_ ]to[-_ ]day|uncertain|not validated|no bet|not available|yet)\b/i;
  const LVU_CODES = ['teammate_out', 'player_returning', 'role_up', 'minutes_up', 'usage_up', 'format_longer', 'format_shorter', 'favourite_more', 'underdog_more', 'opponent_weaker', 'opponent_stronger', 'opponent_standin', 'team_changed', 'form_up', 'form_down', 'pace_up', 'pace_down', 'rest_change', 'slate_repriced'];
  const LVU_UP = ['teammate_out', 'player_returning', 'role_up', 'minutes_up', 'usage_up', 'format_longer', 'favourite_more', 'opponent_weaker', 'opponent_standin', 'form_up', 'pace_up'];
  const LVU_DOWN = ['format_shorter', 'underdog_more', 'opponent_stronger', 'form_down', 'pace_down'];
  const LVU_BASIS = {closing: 'Closing lines', closing_tile: 'Closing lines', pick_log: 'Board lines before start'};
  /* qa-boards-1210 (boards-10): producers write the raw platform key ("prizepicks standard closing lines"): the app's own name */
  /* qa-boards-1210 (boards-10): the Model row in members' words (the internal ids: card_grade_inputs model.name) */
  const modelWord = id => {const s = String(id || '').toLowerCase();
    return /^hs-/.test(s) ? 'Grader headshots model' : /^(perf|cm)/.test(s) ? 'Grader kills model' : /^(lpf|lol)/.test(s) ? 'Grader LoL model'
      : /^dota/.test(s) ? 'Grader Dota model' : /^expansion/.test(s) ? 'Grader match-count model' : 'Grader stat model';};
  const PLATFORM_WORD = {prizepicks: 'PrizePicks', underdog: 'Underdog', sleeper: 'Sleeper', dabble: 'Dabble', splash: 'Splash', epick: 'EPICK', hotstreak: 'HotStreak', betr: 'Betr', parlayplay: 'ParlayPlay', thunderpick: 'Thunderpick'};
  const LVU_WORDS = /\b(tonight|he|she|his|her|hers|him)\b/i;    /* lu-1: no 'tonight' (rows can be days ahead), no gendered generic text */
  const okStr = s => typeof s === 'string' && s.trim() !== '' && !LVU_HEDGE.test(s) && !LVU_WORDS.test(s);
  const lvuClosing = (basis, head) => (typeof basis === 'string' && /closing/i.test(basis)) || /closing line/i.test(head || '');
  /* lc-4 item 6 (card_grade_inputs.lvu_source_in_text): a source the reason text already names is printed once (the text's) */
  const lvuNorm = v => String(v || '').toLowerCase().split(/\s+/).filter(Boolean).join(' ');
  const lvuSrcIn = (src, text) => { const s = lvuNorm(src); return !!s && new RegExp('(?<![\\p{L}\\p{N}_])' + s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '(?![\\p{L}\\p{N}_])', 'u').test(lvuNorm(text)); };   /* whole words */
  const lvuDay = v => { const m = /^\d{4}-\d\d-\d\d/.exec(String(v || '')); return m ? m[0] : ''; };
  function lvuAsOf(b, lh, head, start) {      /* card_grade_inputs.lvu_usual_as_of again: the latest prior game's date in the mean */
    let d = lvuDay(b.usual_as_of) || lvuDay(b.last);
    if (!d && lh && num(lh.avg_closing_l10) && lvuClosing(b.basis, head) && Array.isArray(lh.closing_marks)) {
      const ms = num(lh.closing_n_l10) ? lh.closing_marks.slice(0, lh.closing_n_l10) : lh.closing_marks;
      d = ms.map(x => lvuDay(x && x.date)).filter(Boolean).sort().pop() || '';
    }
    const day = lvuDay(start);
    return d && day && d > day ? '' : d;
  }
  function lvuOf(r, doc) {
    const b = r?.extra ? doc?.line_vs_usual : (doc?.grade_inputs?.line_vs_usual || doc?.line_vs_usual), line = Number(r?.offer?.line);
    if (!b || typeof b !== 'object' || (b.dir !== 'above' && b.dir !== 'below')) return null;
    if (!num(b.line) || !num(b.usual) || !num(b.gap) || !num(b.n) || b.n < 3 || !Number.isFinite(line) || Math.abs(b.line - line) > 1e-9) return null;
    if (b.platform && r.offer?.platform && b.platform !== r.offer.platform) return null;
    const u1 = Math.round(b.usual * 10) / 10, neutral = `Line ${+b.line} is ${Math.round(Math.abs(b.line - u1) * 10) / 10} ${b.dir} usual ${u1} (avg closing line, last ${b.n})`;   /* qa-boards-1210 (boards-17): one decimal, as line_usual.gap_text */
    const given = typeof b.headline === 'string' && b.headline.trim() ? b.headline.trim() : '';
    if (given && LVU_HEDGE.test(given)) return null;     /* a hedged producer headline: nothing (never re-worded into a definite one) */
    const head = given && !LVU_WORDS.test(given) ? given : neutral;
    if (!okStr(head)) return null;
    const lh = doc?.history?.line_history;
    if (lh && num(lh.avg_closing_l10) && lvuClosing(b.basis, head)
      && (Math.abs(b.usual - lh.avg_closing_l10) >= 0.005 || (num(lh.closing_n_l10) && lh.closing_n_l10 !== b.n))) return null;
    const want = b.dir === 'above' ? 'up' : 'down', seen = new Set(), reasons = [];
    for (const x of Array.isArray(b.reasons) ? b.reasons : []) {
      if (!x || typeof x !== 'object' || !LVU_CODES.includes(x.code) || seen.has(x.code)) continue;
      const own = LVU_UP.includes(x.code) ? 'up' : LVU_DOWN.includes(x.code) ? 'down' : null;
      if (own && x.points != null && x.points !== own) continue;
      if ((own || x.points) !== want || !okStr(x.text)) continue;
      seen.add(x.code);
      reasons.push({text: x.text.trim(), source: okStr(x.source) && !lvuSrcIn(x.source, x.text) ? x.source.trim() : '', as_of: /^\d{4}-\d\d-\d\d/.test(String(x.as_of || '')) ? String(x.as_of).slice(0, 10) : ''});
      if (reasons.length === 4) break;
    }
    const bs = typeof b.basis === 'string' ? b.basis.trim() : '';
    return {comparison: 'usual_line', label: LVU_LABEL, headline: head, dir: b.dir, n: +b.n, asOf: lvuAsOf(b, lh, head, r?.event?.start_utc),
      basis: okStr(bs) ? (LVU_BASIS[bs] || (bs.includes(' ') ? bs.replace(/^(prizepicks|underdog|sleeper|dabble|splash|epick|hotstreak|betr|parlayplay|thunderpick)(?= )/i, w => PLATFORM_WORD[w.toLowerCase()]) : '')) : '', reasons};
  }
  function lvuTable(v, own) {     /* own: the panel's own heading names it (no second title) */
    const li = (text, src, when) => `<li><span>${esc(text)}</span>${src || when ? `<small>${[src ? esc(src) : '', when ? esc(when) : ''].filter(Boolean).join(' · ')}</small>` : ''}</li>`;
    return `<div class="h-gi-lvu" role="group" aria-labelledby="${own ? 'h-gi-lvu-h' : 'h-gi-lvu-cap'}">${own ? '' : '<p class="h-gi-lvu-cap" id="h-gi-lvu-cap">Line vs usual</p>'}`
      + `<p class="h-gi-lvu-ctx">${esc(v.label)}</p>`
      + `<p class="h-gi-lvu-what">This line compared with the average closing line of the player’s last ${esc(v.n)} games.</p>`
      + `<ul class="h-gi-lvu-list">${li(v.headline, v.basis || 'Closing lines', v.asOf ? 'as of ' + v.asOf : '')}${v.reasons.map(x => li(x.text, x.source, x.as_of)).join('')}</ul>`
      + '<details class="h-gi-lvu-more"><summary>Details</summary><p class="h-gi-note">Weight 0: this comparison and its reasons do not move this grade. A factor moves grades only after a chronological test.</p></details></div>';
  }
  function gradeHtml(r, doc, cx) {
    const g = doc?.grade_inputs, sc = r?.scout || {}, nf = !!cx?.notOffered;     /* bug 3: Grader's side not offered on this app */
    const lv = lvuOf(r, doc);
    if (!g || r.extra) return lv ? `<section class="h-gi h-gi-lvu-only" aria-labelledby="h-gi-lvu-h"><div class="h-gi-head"><h4 id="h-gi-lvu-h">Line vs usual</h4></div>${lvuTable(lv, true)}</section>` : '';
    const near = (a, b) => (a == null && b == null) || (num(a) && num(b) && Math.abs(a - b) < 1e-9);
    const side = sc.side === 'over' || sc.side === 'under' ? sc.side : null;
    /* the doc belongs to this grade only when its numbers are the record's */
    /* pb-2 (workspace_sports scout.shown): an "excl_push" record prints the chance excluding pushes, the push chance beside it */
    const D = sc.shown && sc.shown.basis === 'excl_push' && num(sc.shown.p_side) ? sc.shown : sc;
    const same = (g.side || null) === side && near(g.chance, side ? D.p_side : null) && near(g.projection, sc.projection) && near(g.line, r.offer?.line);
    const proj = sc.projection, line = r.offer?.line, gap = num(proj) && num(line) ? proj - line : null;
    const rule = same ? g.letter_rule : null, stake = same ? g.stake : null, model = same ? g.model : null, sample = same ? g.sample : null;
    /* CF-1 is the raw model's decision. A matching Lean can still carry the
       board's grade-based amount. Explain that amount without changing either. */
    const boardLean = stake?.units === 0 && g.sport === r.sport && (r.sport === 'nfl' || r.sport === 'nba')
      && sc.uncalibrated && sc.grade === 'Lean' && sc.units_model === 0 && sc.units > 0 && !sc.no_stake && !sc.stake_basis;
    const stakeText = boardLean ? 'The board sets this amount for a Lean. The model estimate is uncalibrated.' : stake?.rule;
    const letter = same ? (g.letter || g.lean || '') : '';
    const band = rule ? (rule.lower != null && rule.upper != null ? `${giP(rule.lower)} to below ${giP(rule.upper)}` : rule.lower != null ? `at least ${giP(rule.lower)}` : rule.upper != null ? `below ${giP(rule.upper)}` : '') : '';
    const gapNote = !gap ? '' : gi1(Math.abs(gap)) === '0.0'
      ? ' <small>Within 0.1 of the line</small>'
      : ` <small class="${gap > 0 ? 'h-gi-up' : 'h-gi-dn'}"><span aria-hidden="true">${gap > 0 ? '▲' : '▼'}</span> ${gi1(Math.abs(gap))} ${gap > 0 ? 'above' : 'below'} the line</small>`;
    const def = [
      giRow('Projection vs line', num(proj) && num(line) ? `<span class="h-gi-num">${gi1(proj)} vs ${esc(line)}</span>${gapNote}` : num(proj) ? `<span class="h-gi-num">${gi1(proj)}</span>` : ''),
      giRow('Chance', side && num(D.p_side) ? `<span class="h-gi-num">${giP(D.p_side)}</span>${same && g.chance_rule ? ` <small>${esc(g.chance_rule)}</small>` : D !== sc ? ` <small>${esc(D.label || 'Chance excluding pushes')} (push ${giP(D.p_push)})</small>` : ''}` : ''),
      giRow('Side', side ? `<b class="h-gi-side-${side}">${esc(sideWord(side))}</b>` : ''),
      giRow('Letter', nf ? `<b>Not offered</b> <small>${esc(cx.notOfferedWhy || '')}</small>` : letter ? `<b>${esc(letter)}</b>${band ? ` <small>Why this letter: chance${rule.basis === 'excl_push' ? ' excluding pushes' : ''} ${band}</small>` : ''}` : ''),
      giRow('Stake', !nf && side && num(sc.units) ? `<span class="h-gi-num">${giN(sc.units)}U</span>${sc.stake_reason && stakeText ? ` <small>${esc(stakeText)}</small>` : ''}${sc.units > 0 && stake && num(stake.band_units) && stake.band_units !== sc.units ? ` <small>This chance band stakes ${giN(stake.band_units)}U before stake rules</small>` : ''}` : ''),
      /* qa-boards-1210 (boards-10): members read what the model is, never its internal id or version hash ("Model hs-cm2 version
         78646dfa25", "sm-1", "expansion-count-predictive-v1.1"); ids, versions and calibration tags stay in the admin pages */
      giRow('Model', model?.name ? `<b>${esc(modelWord(model.name))}</b>` : ''),
      giRow('Sample', sample && num(sample.n) ? `<span class="h-gi-num">${esc(sample.n)}</span> ${esc(giUnit(sample))}${sample.first && sample.last ? ` <small>${esc(sample.first)} to ${esc(sample.last)}</small>` : sample.last ? ` <small>newest ${esc(sample.last)}</small>` : ''}${num(sample.window_days) ? ` <small>${esc(sample.window_days)}-day window</small>` : ''}` : ''),
    ].filter(Boolean);
    const fs = same && Array.isArray(g.factors) ? g.factors.filter(f => f && f.label && f.value != null) : [];
    const live = fs.filter(f => f.live === true), ctx = fs.filter(f => f.live !== true);
    const factorLabel = f => esc(f.label) + (r.sport === 'cs2' && f.id === 'p_team_market' ? ' ' + teamMarketNote(doc) : '');
    const liveT = giTable('h-gi-live', 'What moved the projection', ['Factor', 'Value', 'Effect'],
      live.map(f => `<tr><th scope="row">${factorLabel(f)}</th><td class="h-gi-num">${esc(f.value)}</td><td class="h-gi-num">${giEffect(f)}</td></tr>`));
    const ctxT = giTable('h-gi-ctx', 'Shown for context', ['Factor', 'Value'],
      ctx.map(f => `<tr><th scope="row">${factorLabel(f)}</th><td class="h-gi-num">${esc(f.value)}</td></tr>`));
    const mt = giTable('h-gi-matchup', 'Matchup', null, (Array.isArray(g.matchup) ? g.matchup : []).filter(m => m && m.label && m.value != null).map(m => `<tr><th scope="row">${esc(m.label)}</th><td>${esc(m.value)}</td></tr>`));
    const hold = same && g.hold && Array.isArray(g.hold.reasons) ? giTable('h-gi-hold', 'Hold reasons', null,
      [...g.hold.reasons.map(t => `<tr><th scope="row">Held</th><td>${esc(t)}</td></tr>`), ...(g.hold.rule ? [`<tr><th scope="row">Rule</th><td>${esc(g.hold.rule)}</td></tr>`] : [])]) : '';
    const body = (def.length ? `<table class="h-gi-table h-gi-def"><caption class="h-gi-sr">The numbers behind this grade</caption><tbody>${def.join('')}</tbody></table>` : '')
      + liveT + (liveT && g.effect_note ? `<p class="h-gi-note">${esc(g.effect_note)}</p>` : '')
      + (ctxT ? ctxT + '<p class="h-gi-note">Weight 0: these do not move this projection. A factor moves grades only after a chronological test.</p>' : '') + (lv ? lvuTable(lv) : '') + mt + hold;
    return body ? `<section class="h-gi" aria-labelledby="h-gi-h"><div class="h-gi-head"><h4 id="h-gi-h">Behind the grade</h4></div>${body}</section>` : '';
  }

  return {
    grade: gradeHtml,
    mapName,
    measureName,
    modelWord,        /* qa-boards-1210 (boards-10): the hub's Stats / Forecast "Model" row reads the same member words */
    lvu: lvuOf,       /* the hub's facts list reads the same checked item (Why: "Also good to know") */
    factors(r, doc) {
      const list = r.sport === 'cs2' ? cs2(r, doc) : r.sport === 'lol' ? lol(r, doc) : sports(r, doc);
      const body = list.filter(Boolean).join('');
      return body ? `<section class="h-fx-wrap" aria-labelledby="hub-fx-h"><div class="h-sec-head"><h4 id="hub-fx-h">Factors and matchup</h4><small>tap a section to open or close</small></div>${body}</section>` : '';
    },
    odds: oddsHtml,
    /* the hub's own facts list reads these (Why: "Also good to know") */
    cs2Facts(r, doc) {
      const c = doc?.cs2_card, out = [];
      const rb = c?.rank_band;
      if (rb && rb.maps) out.push({used: false, html: `Vs teams ranked like ${esc(r.player.opponent || 'the opponent')} (#${esc(rb.opp_rank)}): <b>${sgn((rb.ratio - 1) * 100, 0)}%</b> kills per round <small>(${esc(rb.maps)} maps)</small>`});
      /* tonight's LAN / online rate feeds the projection: it is in the Factors table (Used), not in this list of context facts */
      return out;
    },
  };
}
