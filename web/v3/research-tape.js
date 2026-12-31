/* The history tab receives only the current, accepted player document. An
   opening price is never inferred from the first change in the log. */
(function () {
  'use strict';
  const V = window.ScoutV3;
  if (!V) return;
  const states = new WeakMap();
  let serial = 0;
  const list = a => Array.isArray(a) ? a : [];
  const str = v => typeof v === 'string' ? v.trim() : '';
  const e = v => V.esc(String(v ?? ''));
  const num = Number.isFinite;
  const date = new Intl.DateTimeFormat(undefined, {month:'short', day:'numeric'});
  const hour = new Intl.DateTimeFormat(undefined, {hour:'numeric', minute:'2-digit'});
  const stamp = t => date.format(t) + ' · ' + hour.format(t);
  const pct = v => (v * 100).toFixed(1) + '%';
  const quote = v => num(v) ? String(+v.toFixed(4)) : '—';
  const moves = n => n + (n === 1 ? ' move' : ' moves');
  const sideName = side => side === 'over' ? 'Over' : side === 'under' ? 'Under' : '';
  const letter = v => /^(?:[ABCDF][+-]?|Lean)$/i.test(str(v)) ? str(v) : '';
  const lineType = k => str(k) || 'standard';
  const seriesKey = (app, kind) => JSON.stringify([app, lineType(kind)]);
  const byTime = (a, b) => a.t - b.t;
  const unique = xs => [...new Set(xs)];
  const when = at => {
    if (!/^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}/.test(str(at))) return null;
    const t = Date.parse(at);
    return num(t) ? t : null;
  };
  const button = (cmd, body, extra = '') => '<button type="button" data-rt="' + cmd + '" ' + extra + '>' + body + '</button>';
  const arrow = right => '<svg viewBox="0 0 24 24" width="20" height="20" stroke="currentColor" fill="none" stroke-linecap="round" stroke-linejoin="round" stroke-width="2" aria-hidden="true"><path d="'
    + (right ? 'm9 5 7 7-7 7' : 'm15 5-7 7 7 7') + '"/></svg>';

  function sidePrice(item, multiple, name) {
    if (num(multiple)) return name + ' ' + quote(multiple) + '×';
    if (num(item?.multiplier)) return name + ' ' + quote(item.multiplier) + '×';
    if (num(item?.price) && item.format === 'american') return name + ' ' + (item.price > 0 ? '+' : '') + quote(item.price);
    if (num(item?.price) && item.format === 'decimal') return name + ' ' + quote(item.price) + ' decimal';
    if (item?.format === 'exchange_yes_no') {
      const market = [num(item.bid) ? 'bid ' + quote(item.bid) : '', num(item.ask) ? 'ask ' + quote(item.ask) : ''].filter(Boolean);
      if (market.length) return name + ' ' + market.join(' / ');
    }
    return '';
  }
  function normalizeApp(app, index, now) {
    const book = str(app?.platform);
    if (!book) return null;
    const name = str(app.label) || book, kind = lineType(app.line_type);
    const events = list(app.points).map(p => {
      const t = when(p?.at);
      if (t == null || t > now || (p.kind !== 'pulled' && !num(p.line))) return null;
      const price = [sidePrice(p.over,p.higher,'Over'), sidePrice(p.under,p.lower,'Under')].filter(Boolean);
      return {t, app:index, book, name, kind:p.kind, line:p.kind === 'pulled' ? null : p.line, price:price.join(' · ')};
    }).filter(Boolean).sort(byTime);
    if (!events.length && !list(app.chance).length) return null;
    let previous = null, removed = false, changes = 0, opening = null;
    const openedAt = when(app.opened?.at);
    if (openedAt != null && num(app.opened.line) && openedAt < events[0]?.t) {
      opening = {t:openedAt, line:app.opened.line};
    }
    for (const x of events) {
      if (x.kind === 'pulled') {
        x.text = 'Removed'; removed = true;
      } else if (removed) {
        x.text = 'Listed again at ' + quote(x.line); removed = false;
      } else if (x.kind === 'open') {
        x.text = 'Opened at ' + quote(x.line);
        if (x === events[0]) opening ||= x;
      } else if (x.kind === 'payout') {
        x.text = 'Payout changed at ' + quote(x.line);
      } else if (x.kind === 'price') {
        x.text = 'Price changed at ' + quote(x.line);
      } else if (num(previous) && x.line !== previous && x.kind === 'move') {
        x.text = quote(previous) + ' → ' + quote(x.line);
        x.diff = x.line - previous; changes++;
      } else {
        x.text = (x.kind === 'move' ? 'Moved to ' : 'Recorded at ') + quote(x.line);
        if (x.kind === 'move') changes++;
      }
      previous = x.line;
    }
    const detailed = app.full_series === true || (app.full_series == null && ['prizepicks','underdog'].includes(book)
      && (events.length > 2 || events.some(x => x.kind === 'payout' || x.kind === 'pulled')));
    if (Number.isInteger(app.moves) && app.moves > changes && events.at(-1)?.t <= now) changes = app.moves;
    return {index, key:seriesKey(book, kind), book, kind, name, detailed, events, opening, changes,
      sportsbook:app.kind === 'book', exchange:app.kind === 'exchange', chance:list(app.chance)};
  }

  /* No joining on a player's display name alone. Use only the selected
     platform row for the same sport, event start, player, stat and period. */
  function tracked(ctx, selected, now) {
    if (!selected || typeof ctx.header.mine !== 'function') return [];
    const {r} = ctx, start = when(r.event.start_utc);
    if (start == null || !r.offer.offer_id || !r.market.stat_label || !r.market.period_label) return [];
    let mine;
    try { mine = list(ctx.header.mine()); } catch (_) { return []; }
    return mine.flatMap(p => {
      const t = when(p?.tracked_at);
      if (t == null || t > now || t > start || !num(p.line) || !sideName(p.side) || p.row_id !== r.offer.offer_id
          || p.sport !== r.sport || p.platform !== r.offer.platform || lineType(p.line_type) !== selected.kind
          || when(p.start_utc) !== start || p.player !== r.player.name || p.stat_label !== r.market.stat_label
          || p.period_label !== r.market.period_label || (p.player_key && p.player_key !== r.player.key)
          || (p.event_id && p.event_id !== r.event.id)) return [];
      return [{kind:'tracked', app:selected.index, t, line:p.line, name:selected.name, text:'You tracked ' + sideName(p.side) + ' ' + quote(p.line)}];
    });
  }
  function forecasts(ctx, selected, now, archive, original) {
    const {r, doc, head, side} = ctx, sc = r.scout || {};
    const trail = archive ? archive.chance_available === true && {version:'lt-1', chance:selected.chance}
      : original && r.sport === 'cs2' && doc.history?.line_timeline;
    if (!selected || trail?.version !== 'lt-1' || sc.hold || sc.chance_withheld || sc.line_chance
        || sc.offer_fact?.chance_withheld || sc.rotation_split || r.forecast_pending || r.research_only
        || (r.extra && r.extra.graded !== true) || r.state?.kind === 'held') return [];
    const make = (t, p, direction, line, grade, current = false) => ({
      t, p, line, app:selected.index, kind:'forecast', name:current ? 'Current card' : 'Grader at the time',
      side:direction, current, text:sideName(direction) + ' ' + quote(line) + ' · ' + pct(p) + (grade ? ' · ' + grade : '')
    });
    const points = list(trail.chance).flatMap(x => {
      const t = when(x?.at);
      return t != null && t <= now && num(x.line) && num(x.p) && x.p > 0 && x.p < 1 && sideName(x.side)
        ? [make(t, x.p, x.side, x.line, sc.letter_held ? '' : letter(x.grade))] : [];
    }).sort(byTime);
    if (!points.length) return [];
    const display = sc.shown?.basis === 'excl_push' && num(sc.shown.p_push) ? sc.shown : sc;
    const value = display['p_' + side], printed = head.parentElement.querySelector('#hub-decision .h-dec-chance>b');
    const active = [r.event.start_utc, r.event.lock_utc, r.offer.expires_at].filter(Boolean).map(when);
    if (original && sideName(side) && side === sc.side && num(value) && value >= 0 && value <= 1 && num(r.offer.line)
        && r.offer[side]?.offered === true && active.length && active.every(t => num(t) && t > now)
        && (!r.event.status || r.event.status === 'scheduled') && !['closed','removed','expired','unavailable'].includes(r.state?.kind)
        && sc.offer_fact?.actionable !== false
        && printed?.getClientRects().length && printed.textContent.trim() === pct(value)) {
      const read = printed.parentElement.querySelector('.h-dec-pick .h-grade,.h-dec-pick .h-grade-text,.v3p-lean');
      const grade = !sc.letter_held && read?.getClientRects().length ? letter(read.textContent) : '';
      points.push(make(now, value, side, r.offer.line, grade, true));
    }
    return points;
  }
  function archiveSeries(archive) {
    const books = archive?.books?.available === true ? list(archive.books.series).filter(a => a?.kind === 'book') : [];
    return [...list(archive?.apps), ...books];
  }
  function records(ctx, now, archive) {
    const apps = [], known = new Set(), ref = seriesKey(ctx.r.offer.platform, ctx.r.market.line_type);
    let rows = archive ? archiveSeries(archive) : list(ctx.doc.history?.line_history?.apps);
    if (rows.length > 6) {
      const lead = archive?.first_to_move;
      const match = key => rows.find(a => a && seriesKey(a.platform,a.line_type) === key);
      rows = unique([match(ref), lead && match(seriesKey(lead.platform,lead.line_type)),
        rows.find(a => a?.kind === 'book'), rows.find(a => a?.kind === 'exchange'), ...rows].filter(Boolean));
    }
    for (const raw of rows) {
      const app = normalizeApp(raw, apps.length, now);
      if (!app || known.has(app.key)) continue;
      known.add(app.key);
      // The server read only the newest part: the moves before it are not counted.
      app.partial = archive?.complete === false && !app.opening;
      apps.push(app);
    }
    const selected = apps.find(a => a.key === ref);
    const extra = tracked(ctx, selected, now);
    for (const app of apps) app.forecasts = forecasts(ctx, app, now, archive, selected === app);
    return {apps, selected, extra};
  }

  function selectedEvents(s) {
    const visible = s.apps.filter(a => !s.hidden.has(a.key));
    const sources = visible.filter(a => a.forecasts.length);
    const focused = sources.find(a => a.key === s.forecastKey) || sources.find(a => a === s.selected) || sources[0];
    const pinned = s.extra.filter(x => visible.some(a => a.index === x.app));
    const changes = [...visible.flatMap(a => a.events), ...pinned];
    const items = [...changes, ...visible.flatMap(a => a.forecasts)].sort(byTime);
    const events = [...changes, ...(focused?.forecasts || [])].sort(byTime);
    const times = unique(events.map(x => x.t));
    const first = times[0], last = times.at(-1);
    const prices = changes.map(x => x.line).filter(num);
    const lo = Math.min(...prices), hi = Math.max(...prices);
    const x = t => first === last ? 50 : 2 + 96 * (t - first) / (last - first);
    const y = line => hi === lo ? 50 : 6 + 88 * (hi - line) / (hi - lo);
    return {visible, sources, focused, pinned, items, events, times, first, last, lo, hi, x, y};
  }

  /* The plot's x coordinate is actual time, never event index. HTML dots
     keep their size as the inline SVG stretches between phone and desktop. */
  function plot(d) {
    const {first, last, lo, hi, x, y, visible, focused, pinned} = d;
    const lineX = t => (x(t) * 10).toFixed(2), lineY = p => y(p).toFixed(3);
    const point = (t, value, type, index, message) => '<span data-rt-at="' + t + '" class="rt-dot rt-c' + (index % 10) + ' ' + type
      + '" style="left:' + x(t).toFixed(3) + '%;top:' + value.toFixed(3) + '%" title="' + e(message) + '"></span>';
    const line = (app, key) => {
      let path = '', previous;
      for (const event of app.events) {
        const h = lineX(event.t);
        if (!num(event.line)) {
          if (previous) path += 'H' + h;
          previous = null;
          continue;
        }
        path += previous ? 'H' + h + 'V' + lineY(event.line) : 'M' + h + ' ' + lineY(event.line);
        previous = event;
      }
      if (key === 'path') return app.detailed && path
        ? '<path class="rt-c' + (app.index % 10) + '" d="' + path + '" vector-effect="non-scaling-stroke"/>' : '';
      return app.events.filter(v => num(v.line)).map((v, i) => point(v.t, y(v.line),
        (i === 0 || v.kind === 'open' ? 'is-start ' : '') + (app.detailed ? '' : 'is-observed'), app.index,
        app.name + ' · ' + stamp(v.t) + ' · ' + v.text)).join('');
    };
    const svg = content => '<svg viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true">' + content + '</svg>';
    const axis = (label, top) => '<span class="rt-axis" style="top:' + top + '%">' + e(label) + '</span>';
    const grid = !num(lo) ? '' : hi === lo ? axis(quote(lo),50) : axis(quote(hi),6) + axis(quote((hi + lo) / 2),50) + axis(quote(lo),94);
    const prices = !num(lo) ? '' : '<div aria-hidden="true" class="rt-prices' + (hi === lo ? ' is-flat' : '') + '">' + grid + svg(visible.map(a => line(a, 'path')).join(''))
      + visible.map(a => line(a, 'points')).join('')
      + pinned.map(v => point(v.t, y(v.line), 'is-pin', v.app, stamp(v.t) + ' · ' + v.text)).join('') + '</div>';
    let band = '';
    if (focused) {
      const points = focused.forecasts, probs = points.map(v => v.p), min = Math.min(...probs), max = Math.max(...probs);
      const py = p => min === max ? 50 : 12 + 76 * (max - p) / (max - min);
      let fills = '', strokes = '', marks = '', prev;
      for (const p of points) {
        const h = lineX(p.t), v = py(p.p).toFixed(3);
        if (prev) {
          const base = 'M' + lineX(prev.t) + ' ' + py(prev.p).toFixed(3) + 'H' + h;
          fills += '<path class="rt-fill is-' + prev.side + '" d="' + base + 'V100H' + lineX(prev.t) + 'Z"/>';
          strokes += '<path class="is-' + prev.side + '" d="' + base + (prev.side === p.side ? 'V' + v : '')
            + '" vector-effect="non-scaling-stroke"/>';
        }
        marks += point(p.t, py(p.p), 'is-' + p.side + (p.current ? ' is-now' : ''), focused.index, stamp(p.t) + ' · ' + p.text);
        prev = p;
      }
      const labels = min === max ? axis(pct(min),50) : axis(pct(max),12) + axis(pct(min),88);
      band = forecastButton(d) + '<div aria-hidden="true" class="rt-band">' + labels + svg(fills + strokes) + marks + '</div>';
    }
    const dateText = t => date.format(first) === date.format(last) ? hour.format(t) : date.format(t) + ' ' + hour.format(t);
    const time = first === last ? '<span>' + e(stamp(first)) + '</span>' : '<span>' + e(dateText(first)) + '</span><span>' + e(dateText(last)) + '</span>';
    return '<div class="rt-chart"><div class="rt-scale"><div class="rt-plot">' + prices + band
      + '<span class="rt-hair"></span></div>'
      + '<div role="slider" tabindex="0" class="rt-scrub" aria-label="Explore changes by time" aria-valuemin="1" aria-valuemax="'
      + d.times.length + '" aria-valuenow="1"></div></div><div class="rt-time' + (first === last ? ' is-single' : '') + '">' + time + '</div></div>';
  }
  function forecastButton(d) {
    if (!d.focused) return '';
    const app = d.focused;
    const choose = d.sources.length > 1 ? '<select data-rt-source aria-label="Source for Grader chance">'
      + d.sources.map(a => '<option value="' + a.index + '"' + (a === app ? ' selected' : '') + '>' + e(a.name) + '</option>').join('')
      + '</select>' : '<b>' + e(app.name) + '</b>';
    const sides = unique(app.forecasts.map(p => p.side));
    return '<div class="rt-caption"><span>Grader chance</span>' + choose + '<span class="rt-sides">'
      + sides.map(side => '<span class="is-' + side + '">' + sideName(side) + '</span>').join('') + '</span></div>';
  }
  function openings(d) {
    return '<div class="rt-openings">' + d.visible.map(a => {
      const latest = a.events.at(-1), open = a.opening;
      const start = open ? 'Opened ' + quote(open.line) + ' · ' + stamp(open.t) : 'Opening unknown';
      const text = latest?.kind === 'pulled' ? 'Removed' : latest ? 'Last ' + quote(latest.line) : 'No line record';
      const diff = open && num(latest?.line) ? latest.line - open.line : 0;
      return '<div class="rt-c' + (a.index % 10) + '"><div><strong>' + e(a.name) + '</strong><small>' + e(start) + '</small></div>'
        + '<div><b>' + e(text) + (diff ? ' (' + (diff > 0 ? '+' : '') + quote(diff) + ')' : '') + '</b><small>'
        + (a.partial ? 'Partial record' + (a.changes ? ' · ' + moves(a.changes) : '') : a.detailed ? moves(a.changes)
          : a.events.length > 1 ? open ? 'Open / last only' : 'Partial record' : 'One reading') + '</small></div></div>';
    }).join('') + '</div>';
  }
  // A board opening without a dated read belongs in the summary, never on
  // the time axis. Restrict comparisons to the same stat and period.
  function openingSummary({r,offers}, now) {
    const seen = new Set(), lines = [];
    for (const q of [r, ...list(offers)]) {
      const o = q?.offer;
      if (!num(o?.moved_from) || !num(o.line) || o.line === o.moved_from || !o.platform
          || q.sport !== r.sport || q.player?.key !== r.player.key || q.event?.id !== r.event.id
          || q.market?.stat !== r.market.stat || q.market?.period !== r.market.period
          || (r.player.id != null && q.player.id != null && q.player.id !== r.player.id)) continue;
      const type = lineType(q.market.line_type), key = seriesKey(o.platform,type);
      if (seen.has(key)) continue;
      seen.add(key);
      const at = when(o.seen_at), title = (str(o.platform_label) || o.platform) + (type === 'standard' ? '' : ' · ' + type);
      lines.push('<div><div><strong>' + e(title) + '</strong><small>Opened ' + quote(o.moved_from) + '</small></div>'
        + '<div><b>Last ' + quote(o.line) + '</b>' + (at != null && at <= now ? '<small>' + e(stamp(at)) + '</small>' : '') + '</div></div>');
    }
    return lines.length ? '<div class="rt-openings">' + lines.join('') + '</div>' : '';
  }
  function usualContext(ctx,now) {
    let item;
    try { item = ctx.header.usual?.(); } catch (_) { return ''; }
    if (item?.comparison !== 'usual_line' || !str(item.headline)) return '';
    const today = new Date(now).toISOString().slice(0,10);
    const reasons = list(item.reasons).flatMap(note => {
      const day = str(note?.as_of);
      if (!str(note?.text) || !/^\d{4}-\d\d-\d\d$/.test(day) || day > today) return [];
      const dateOnly = new Date(day + 'T00:00:00Z');
      if (!num(+dateOnly) || dateOnly.toISOString().slice(0,10) !== day) return [];
      return ['<li><time datetime="' + day + '">' + day + '</time><div>' + e(note.text)
        + (str(note.source) ? '<small>' + e(note.source) + '</small>' : '') + '</div></li>'];
    });
    return reasons.length ? '<section class="rt-usual"><h4>Line vs usual</h4><p>' + e(item.headline) + '</p><ul class="rt-log">'
      + reasons.join('') + '</ul><small>These facts add context and have no effect on the grade.</small></section>' : '';
  }
  function eventLog(s, d) {
    const rows = d.items.slice().reverse().slice(0, s.limit);
    return '<ol class="rt-log">' + rows.map(v => {
      const app = d.visible.find(a => a.index === v.app);
      const name = v.kind === 'forecast' ? app.name + ' · ' + v.name : v.name;
      return '<li class="rt-c' + (v.app % 10) + '"><time datetime="' + new Date(v.t).toISOString() + '">' + e(hour.format(v.t))
        + '<small>' + e(date.format(v.t)) + '</small></time><div><strong>' + e(name) + '</strong><span>' + e(v.text) + '</span>'
        + (v.price ? '<small>' + e(v.price) + '</small>' : '') + '</div></li>';
    }).join('') + '</ol>' + (rows.length < d.items.length ? button('more', 'Show more changes') : '');
  }

  function nearest(times, t) {
    let best = 0;
    for (let i = 1; i < times.length; i++) if (Math.abs(times[i] - t) < Math.abs(times[best] - t)) best = i;
    return best;
  }
  function selectTime(panel, s, index) {
    const d = s.graph;
    if (!d?.times.length || s.mode === 'list') return;
    index = Math.max(0, Math.min(index, d.times.length - 1));
    const t = d.times[index], here = d.events.filter(x => x.t === t);
    const label = x => x.kind === 'forecast' ? d.focused.name + ' · ' + x.name : x.name;
    const value = x => x.text + (x.price ? ' · ' + x.price : '');
    const main = here.map(x => label(x) + ' · ' + value(x));
    const cursor = panel.querySelector('.rt-scrub');
    s.at = t;
    s.follow = index === d.times.length - 1;
    panel.querySelector('.rt-hair').style.left = d.x(t).toFixed(3) + '%';
    panel.querySelectorAll('.rt-dot.is-selected').forEach(el => el.classList.remove('is-selected'));
    panel.querySelectorAll('[data-rt-at="' + t + '"]').forEach(el => el.classList.add('is-selected'));
    cursor.setAttribute('aria-valuenow', String(index + 1));
    cursor.setAttribute('aria-valuetext', [stamp(t), ...main].join('. '));
    panel.querySelector('[data-rt=back]').setAttribute('aria-disabled',String(index === 0));
    panel.querySelector('[data-rt=next]').setAttribute('aria-disabled',String(index === d.times.length - 1));
    // Keep the readout nodes stable while dragging. The card watches child
    // insertions for tab changes, so replacing HTML here would repaint it.
    panel.querySelector('.rt-read small').firstChild.data = stamp(t) + ' · ' + (index + 1) + ' of ' + d.times.length;
    panel.querySelector('.rt-read strong').firstChild.data = here.length === 1 ? label(here[0]) : main.join('\n');
    const detail = panel.querySelector('.rt-selected-value');
    detail.firstChild.data = here.length === 1 ? value(here[0]) : '';
    detail.hidden = here.length !== 1;
  }
  function restoreFocus(panel, prior) {
    if (!prior || prior.isConnected) return;
    const next = prior.matches('[data-rt-source]') ? panel.querySelector('[data-rt-source]')
      : prior.matches('.rt-scrub') ? panel.querySelector('.rt-scrub')
      : [...panel.querySelectorAll('[data-rt]')].find(b => b.dataset.rt === prior.dataset.rt && b.dataset.app === prior.dataset.app);
    (next || panel.querySelector('[data-rt=list]'))?.focus({preventScroll:true});
  }
  const nothing = s => s.status === 'gone' && !s.apps.length && !s.summary;
  function render(panel, s) {
    if (nothing(s)) { panel.hidden = true; panel.innerHTML = ''; return; }
    panel.hidden = false;
    const active = panel.contains(document.activeElement) ? document.activeElement : null;
    const offsets = [...panel.querySelectorAll('.rt-apps')].map(el => el.scrollLeft);
    const d = s.graph = selectedEvents(s);
    const ledger = s.mode === 'list', multiple = s.apps.length > 1;
    const controls = '<div class="rt-toggle" role="group" aria-label="Line movement view">'
      + button('chart','Chart','aria-pressed="' + !ledger + '"') + button('list','Log','aria-pressed="' + ledger + '"') + '</div>';
    const filters = (sources, title, named) => sources.length ? '<div class="rt-apps" role="group" aria-label="Filter '
      + title.toLowerCase() + '">' + (named ? '<small>' + title + '</small>' : '') + sources.map(a => {
      const on = !s.hidden.has(a.key);
      const attrs = 'class="rt-c' + (a.index % 10) + '" data-app="' + a.index + '" aria-pressed="' + on + '" aria-disabled="'
        + (on && d.visible.length === 1) + '"';
      return button('app', '<i aria-hidden="true"></i>' + e(a.name), attrs);
    }).join('') + '</div>' : '';
    const head = '<header><h3>Line movement</h3>' + (d.items.length ? controls : '') + '</header>';
    let html = head;
    if (d.items.length) {
      const apps = s.apps.filter(a => !a.sportsbook && !a.exchange);
      const books = s.apps.filter(a => a.sportsbook), exchanges = s.apps.filter(a => a.exchange);
      html += filters(apps,'Apps',books.length || exchanges.length) + filters(books,'Sportsbooks',true) + filters(exchanges,'Exchanges',true);
      const lead = s.firstMove, book = lead && d.visible.find(a => a.key === lead.key);
      if (book && multiple) html += '<p class="rt-first"><span>First recorded move · <b>' + e(book.name)
        + '</b></span><span>' + e(quote(lead.from) + ' → ' + quote(lead.to) + ' · ' + stamp(lead.t)) + '</span></p>';
      if (ledger) html += '<p class="rt-note">Newest first · Local time</p>' + eventLog(s,d);
      else {
        html += plot(d)
          + '<div class="rt-controls">' + button('back',arrow(false),'aria-label="Previous change"')
          + '<div class="rt-read" aria-live="polite" aria-atomic="true"><small> </small><strong> </strong><span class="rt-selected-value"> </span></div>' + button('next',arrow(true),'aria-label="Next change"') + '</div>'
          + '<p class="rt-note">' + (d.times.length > 1 ? 'Tap or drag to explore. ' : '') + 'Times are local.'
          + (d.focused ? ' Chances reflect the estimate at each reading.' : '')
          + (d.visible.some(a => !a.detailed) ? ' Unconnected dots indicate gaps in the records.' : '')
          + (d.pinned.length ? ' A diamond marks your tracked line.' : '') + '</p>' + openings(d);
      }
    }
    if (!d.items.length) html += s.summary;
    html += archiveStatus(s, d);
    if (s.selected && d.visible.includes(s.selected)) html += s.usual;
    panel.innerHTML = html;
    panel.querySelectorAll('.rt-apps').forEach((el,i) => { el.scrollLeft = offsets[i] || 0; });
    if (!ledger && d.times.length) selectTime(panel, s, s.follow || !num(s.at) ? d.times.length - 1 : nearest(d.times,s.at));
    restoreFocus(panel, active);
  }
  function bind(panel, s) {
    let pointer;
    const jump = step => selectTime(panel,s,s.graph.times.indexOf(s.at) + step);
    const scrub = (x, target) => {
      const {times, first, last} = s.graph, r = target.getBoundingClientRect();
      if (!times.length || r.width <= 0) return;
      const t = first + ((x - r.left) / r.width - .02) / .96 * (last - first);
      const index = nearest(times,t);
      if (times[index] !== s.at) selectTime(panel,s,index);
    };
    panel.addEventListener('pointerdown', event => {
      if (!event.target.matches('.rt-scrub') || event.button !== 0 || !event.isPrimary) return;
      pointer = event.pointerId;
      if (event.target.hasPointerCapture && !event.target.hasPointerCapture(pointer)) {
        try { event.target.setPointerCapture(pointer); } catch (_) {}
      }
      scrub(event.clientX, event.target);
    });
    panel.addEventListener('pointermove', event => {
      if (pointer === event.pointerId && event.target.matches('.rt-scrub')) scrub(event.clientX,event.target);
    });
    for (const name of ['pointercancel','lostpointercapture','pointerup']) panel.addEventListener(name, () => {pointer = null;});
    panel.addEventListener('keydown', event => {
      if (!event.target.matches('.rt-scrub') || event.altKey || event.metaKey || event.ctrlKey) return;
      const step = {ArrowLeft:-1, ArrowDown:-1, ArrowRight:1, ArrowUp:1, Home:-Infinity, End:Infinity, PageUp:5, PageDown:-5}[event.key];
      if (step == null) return;
      event.preventDefault(); event.stopPropagation(); jump(step);
    });
    panel.addEventListener('change', event => {
      if (!event.target.matches('[data-rt-source]')) return;
      const app = s.apps.find(a => a.index === +event.target.value && a.forecasts.length);
      if (app) { s.forecastKey = app.key; render(panel,s); }
    });
    panel.addEventListener('click', event => {
      const b = event.target.closest('[data-rt]');
      if (!b || b.getAttribute('aria-disabled') === 'true') return;
      const cmd = b.dataset.rt;
      if (cmd === 'back' || cmd === 'next') { jump(cmd === 'back' ? -1 : 1); return; }
      if (cmd === 'chart' || cmd === 'list') s.mode = cmd;
      else if (cmd === 'more') s.limit += 25;
      else if (cmd === 'app') {
        const app = s.apps.find(a => a.index === +b.dataset.app);
        if (!app) return;
        s.manual = true;
        if (s.hidden.has(app.key)) s.hidden.delete(app.key); else s.hidden.add(app.key);
      } else if (cmd === 'retry') { requestArchive(panel,s); return; }
      render(panel,s);
    });
  }

  function enabled(ctx) {
    const f = ctx.header.features?.archive_1220;
    return !!ctx.header.member && typeof ctx.header.api === 'function'
      && list(f?.tabs).includes('line') && list(f?.sports).includes(ctx.r.sport);
  }
  function sameOffer(r, answer) {
    const p = answer?.prop;
    return answer?.version === 'arch-1' && answer.tab === 'line' && answer.sport === r.sport && p
      && p.book === r.offer.platform && p.id === r.offer.offer_id && p.line === r.offer.line
      && lineType(p.line_type) === lineType(r.market.line_type)
      && p.event_id === r.event.id && p.stat === r.market.stat && p.period === r.market.period
      && p.player === r.player.name && (p.player_id == null || p.player_id === r.player.id)
      && when(p.start) != null && when(p.start) === when(r.event.start_utc)
      && (p.revision == null || p.revision === r.offer.revision);
  }
  function archiveStatus(s, d) {
    if (s.status === 'gone') return '';
    if (s.status === 'pending') return '<p class="rt-note" role="status">Loading earlier records…</p>';
    if (s.status === 'error') return '<div class="rt-error"><span>Earlier changes are unavailable.</span>' + button('retry','Retry') + '</div>';
    if (!d.items.length && !s.summary && s.status !== 'idle') return '<p class="rt-note">' + e(s.reason || 'No earlier line readings for this offer.') + '</p>';
    if (s.archive?.trimmed_for_size || s.archive?.complete === false) return '<p class="rt-note">Only part of the archive is available for this offer.</p>';
    return '';
  }
  function bindData(s) {
    const {ctx, archive} = s;
    const now = ctx.header.now?.() ?? Date.now();
    const {apps, selected, extra} = records(ctx, now, archive);
    s.apps = apps.filter(a => a.events.length || a.forecasts.length);
    s.summary = s.apps.length ? '' : openingSummary(ctx,now);
    s.usual = s.apps.length ? usualContext(ctx,now) : '';
    s.selected = selected;
    s.extra = extra;
    s.side = ctx.side;
    if (!s.apps.some(a => !s.hidden.has(a.key))) s.hidden.clear();
    s.firstMove = null;
    const lead = archive?.first_to_move;
    if (lead && !archive?.trimmed_for_size && archive?.complete !== false && s.apps.filter(a => a.detailed).length >= 2) {
      const key = seriesKey(lead.platform, lead.line_type), app = s.apps.find(a => a.key === key), t = when(lead.at);
      if (app?.detailed && num(lead.from) && num(lead.to) && lead.from !== lead.to
          && app.events.some(x => x.t === t && x.line === lead.to && x.kind === 'move' && num(x.diff)
            && Math.abs(x.line - x.diff - lead.from) < 1e-6)) s.firstMove = {key, t, from:lead.from, to:lead.to};
    }
    // Leave room for both app and sportsbook prices without covering the
    // chart in overlapping traces. Manual choices survive card redraws.
    if (!s.manual) {
      s.hidden = new Set(s.apps.slice(6).map(a => a.key));
    }
  }
  const identity = r => JSON.stringify([r.sport,r.player.key,r.event.id,r.market.stat,r.market.period,r.offer.platform,
    r.offer.offer_id,r.offer.revision,r.offer.line,r.market.line_type]);
  function current(s) {
    const {head, doc, r} = s.ctx, box = head.parentElement;
    if (!head.isConnected || head.__v3Card?.doc !== doc || head.__v3Card.member !== s.member
        || states.get(doc) !== s || identity(r) !== s.identity
        || box?.dataset.v3tab !== 'history') return null;
    return box.querySelector('.v3p-extra[data-panel=history] [data-rt-panel="' + s.token + '"]');
  }
  async function requestArchive(panel, s) {
    if (!enabled(s.ctx) || s.status === 'pending' || current(s) !== panel) return;
    const {r,header} = s.ctx;
    const query = new URLSearchParams({sport:r.sport, book:r.offer.platform, id:r.offer.offer_id, tab:'line'});
    s.status = 'pending';
    render(panel,s);
    let reply, missing = false;
    try { reply = await header.api('archive?' + query); } catch (e) { missing = e?.status === 404; }
    const node = current(s);
    if (!node || !enabled(s.ctx)) { s.status = 'idle'; return; }
    s.reason = reply?.available === false && typeof reply.reason === 'string' ? reply.reason : '';
    if (missing) s.status = 'gone';                 // no archive is kept for this listing: asking again cannot help
    else if (reply?.available === false) s.status = 'empty';
    else if (!sameOffer(s.ctx.r, reply)) s.status = 'error';
    else {
      try {
        const hasPoints = archiveSeries(reply).some(a => list(a?.points).length || list(a?.chance).length);
        s.archive = hasPoints ? reply : null;
        bindData(s);
        s.status = 'ready';
      } catch (_) {
        s.archive = null;
        bindData(s);
        s.status = 'error';
      }
    }
    s.fetched = Date.now();
    render(node,s);
  }
  V.researchTape = function(ctx) {
    const {doc, r, head, header} = ctx;
    if (!doc || head.__v3Card !== header || header.doc !== doc || !r?.event?.id || !r?.player?.key) return null;
    const key = identity(r);
    let s = states.get(doc);
    if (!s || s.identity !== key || s.member !== header.member || s.enabled !== enabled(ctx)) {
      s = {ctx, identity:key, member:header.member, enabled:enabled(ctx), token:++serial,
        mode:'chart', status:'idle', hidden:new Set(), limit:25};
      bindData(s);
      states.set(doc,s);
    }
    s.ctx = ctx;
    if (!s.apps.length && !s.enabled && !s.summary) return null;
    if (nothing(s)) return '';
    /* paint3 inserts only the active tab's HTML. A stable host lets the user
       scrub or filter without resetting replay controls in the same panel. */
    queueMicrotask(() => {
      const panel = current(s);
      if (!panel) return;
      const fresh = panel.__tape !== s;
      if (fresh) { panel.__tape = s; bind(panel,s); }
      if (fresh || s.side !== ctx.side) {
        bindData(s);
        render(panel,s);
      }
      if (s.enabled && (s.status === 'idle' || (fresh && s.status === 'ready' && Date.now() - s.fetched > 60000))) {
        requestArchive(panel,s);
      }
    });
    return '<section class="rx-panel rt-panel" data-rt-panel="' + s.token + '" aria-label="Line movement"></section>';
  };
})();
