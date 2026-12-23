/* Prop Grader member shell - the explicit interface Sports uses to sit inside the existing 1time / Prop Grader member shell.
   The esports pages (web/index.html, web/lol.html) are NOT changed or imported: this module re-creates the shared
   header (1time mark, product switch, member line) from one declared list, so the Sports page cannot alter them.

   ScoutShell.PRODUCTS  [{key, label, href}] - the destinations of the member shell (CS2, LoL, Sports)
   ScoutShell.mount(el, {active})            - renders the header into el (a <header>)
   ScoutShell.member()                       - GET /auth/me (the esports server's member check) -> {required, member, name, join, plans}
   ScoutShell.gate(el, info)                 - the sign-in / upgrade card for non-members (no data is ever fetched)
*/
(function (root) {
  "use strict";
  var PRODUCTS = [
    {key: "cs2", label: "CS2", href: "/"},
    {key: "lol", label: "LoL", href: "/lol"},
    {key: "sports", label: "Sports", href: "/sports"}
  ];
  function esc(s) {
    return String(s === null || s === undefined ? "" : s).replace(/[&<>"']/g, function (c) {
      return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c];
    });
  }
  var MARK = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#170b00" stroke-width="2.4" ' +
             'stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="7"/><path d="M12 2v5M12 17v5M2 12h5M17 12h5"/></svg>';

  function mount(el, opts) {
    var active = (opts && opts.active) || "sports";
    el.innerHTML =
      '<a class="sw-brand" href="/sports" aria-label="Prop Grader Sports home"><span class="sw-mark">' + MARK + '</span>' +
      '<span class="sw-word">Prop <em>Grader</em></span></a>' +
      '<nav class="sw-products" aria-label="Product">' + PRODUCTS.map(function (p) {
        var on = p.key === active;
        return '<a href="' + p.href + '"' + (on ? ' class="on" aria-current="page"' : "") + ">" + esc(p.label) + "</a>";
      }).join("") + "</nav>" +
      '<span class="sw-grow"></span><span class="sw-who" id="sw-who"></span>';
  }

  function member() {
    return fetch("/auth/me", {credentials: "same-origin"}).then(function (r) { return r.json(); })
      .catch(function () { return {}; });
  }

  function showMember(info) {
    var w = document.getElementById("sw-who");
    if (!w) return;
    if (info && info.name) w.innerHTML = esc(info.name) + ' · <a href="/auth/logout">Sign out</a>';
    else if (info && info.signed_in) w.innerHTML = '<a href="/auth/logout">Sign out</a>';
  }

  // owner 2026-11-30: a signed-in visitor without access also sees every plan (the esports server's /auth/me 'plans' list:
  // name, price, checkout link). Plain links to Whop checkout.
  function payPage(u) { return typeof u === "string" && /^\/pay\?plan=[a-z]+$/.test(u) ? u : ""; }       // our own pay page (Whop's form in it), when the server names it
  function planOpts(list) {
    var ps = (Array.isArray(list) ? list : []).filter(function (p) {
      return p && typeof p.checkout === "string" && /^https:\/\/whop\.com\/[^\s"<>]*$/.test(p.checkout);
    }).slice(0, 12);
    if (!ps.length) return "";
    return '<div class="sw-plans"><p>Or choose a plan on Whop</p><div class="sw-plans-l">' + ps.map(function (p) {
      return '<a class="sw-plan' + (p.featured ? " ft" : "") + '" href="' + esc(payPage(p.pay) || p.checkout) + '"><b>' + esc(p.name) + "</b><span>" +
        esc(p.price) + (p.per ? " <i>" + esc(p.per) + "</i>" : "") + "</span>" + (p.note ? "<small>" + esc(p.note) + "</small>" : "") + "</a>";
    }).join("") + "</div></div>";
  }

  function gate(el, info) {
    // review 2026-11-30: 'join' (the Monthly checkout), never 'upgrade' (the Whop app page); only a whop.com link is drawn
    var up = info && payPage(info.join_pay) || (info && typeof info.join === "string" && /^https:\/\/whop\.com\/[^\s"<>]*$/.test(info.join) ? info.join : "");
    el.innerHTML = '<section class="sw-gate" aria-labelledby="sw-gate-h"><h1 id="sw-gate-h">Prop Grader Sports is for members</h1>' +
      "<p>Sign in with your Prop Grader membership to open the NBA and NFL workspace.</p>" +
      '<p><a class="sw-btn sw-btn-primary" href="/auth/login">Sign in</a>' +
      (up ? ' <a class="sw-btn" href="' + esc(up) + '">Get membership</a>' : "") + "</p>" +
      (info && info.signed_in ? planOpts(info.plans) : "") + "</section>";
  }

  var api = {PRODUCTS: PRODUCTS, mount: mount, member: member, showMember: showMember, gate: gate, esc: esc};
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.ScoutShell = api;
})(this);
