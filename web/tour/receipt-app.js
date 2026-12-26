/* Only the chosen Auto-build belongs on this ticket. Each line, chance and
   grade comes from one leg of that replay, never from today's board. */
window.pgBuildReceipt = (t, build) => {
  'use strict';
  const {esc, logo, face, appName, Side, one, letter} = t;
  const {app, name, legs} = build;
  const line = l => {
    const stat = l.stat + (l.per && l.per !== 'Full game' ? ' · ' + l.per : '');
    return '<li>' + face(l) +
      '<span class="ticket-who"><b>' + esc(l.name) + '</b><small>' + esc(stat) + '</small></span>' +
      '<span class="ticket-side ' + esc(l.side) + '">' + Side(l.side) + ' ' + one(l.line) + '</span>' +
      '<span class="ticket-chance">' + one(l.p) + '%</span>' + letter(l.g) + '</li>';
  };
  return '<section class="replay-ticket recap" aria-label="' + esc(name) + ' replay, ' + legs.length + ' picks on ' + esc(appName(app)) + '">' +
    '<div class="ticket-top"><div class="ticket-faces" aria-hidden="true">' + legs.map(face).join('') + '</div>' +
      '<b><span>Your </span>replay</b><i aria-hidden="true"></i><span class="ticket-build">' + esc(name) + '</span>' +
      '<span class="ticket-app">' + logo(app) + '<span>' + esc(appName(app)) + '</span></span></div>' +
    '<ul class="ticket-lines">' + legs.map(line).join('') + '</ul></section>';
};
