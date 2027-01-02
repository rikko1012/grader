/* Upgraded member pages. Sent only behind Handler._upgrade_on (SCOUT_UPGRADE), and only as one more script on the existing pages:
   /, /lol, /sports and /sports/results keep every route, tool, filter and handler they have. This file adds to them:
     aligned board rows with column labels, a player's other lines under one row, hit-rate and book cells, the research drawer,
     one account slip across the three pages (saved on the account, checked by the server), and stated against observed Results.
   It never grades, never changes a stake and never decides a pass: every number comes from /api/upgrade/*, the workspace API, and a
   page row is only ever matched to its saved record. A failure here leaves the original page as it was. */
(function () {
  "use strict";
  const PAGE = (document.currentScript && document.currentScript.dataset.page) || document.documentElement.dataset.upgrade || "";
  const API = "/api/upgrade/";
  let HUB = null;
  const TOKEN = new URLSearchParams(location.search).get("token");   /* the owner's own link: the API takes it as a header, never in a URL */
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const pct = (p) => (typeof p !== "number" ? "--" : (p * 100).toFixed(1) + "%");   /* one decimal, from the unrounded chance */
  const cap = (s) => (s ? s[0].toUpperCase() + s.slice(1) : s);
  const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
  const tenth = (x) => Math.round(x * 10) / 10;
  const isObj = (v) => !!v && typeof v === "object" && !Array.isArray(v);
  const isStr = (v) => typeof v === "string";
  const isNum = (v) => typeof v === "number" && Number.isFinite(v);
  const own = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
  const launched = (part) => ` ${document.documentElement.dataset.launch || ""} `.includes(` ${part} `);   /* launch parts that are on (ui_v3.LAUNCH) */
  const guard = (fn) => function () { try { return fn.apply(this, arguments); } catch (e) { if (window.console) console.warn("upgrade", e); return undefined; } };
  const idem = () => Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 12);
  const debounce = (fn, ms) => { let t = null; return (...a) => { clearTimeout(t); t = setTimeout(() => { t = null; fn(...a); }, ms); }; };
  const X_ICON = '<svg class="u-ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18"/></svg>';

  const SPORTS = { cs2: "CS2", lol: "LoL", nba: "NBA", nfl: "NFL", soccer: "Soccer", tennis: "Tennis", dota: "Dota 2" };
  const PLATFORMS = {
    prizepicks: { label: "PrizePicks", short: "PP", slip: true, kind: "modifier", types: [["power", "Power"], ["flex", "Flex"]] },
    underdog: { label: "Underdog", short: "UD", slip: true, kind: "multiplier", types: [["standard", "Standard"], ["flex", "Flex"]] }
  };
  const STATUS = { hit: "Hit", miss: "Miss", push: "Push", void: "Void", pending: "Pending", none: "No result" };
  /* NBA / NFL faces (audit 2026-11-05): ESPN headshots and team logos, as the classic sports board shows them. The ESPN id is read
     from the player id ("nba:player:espn:4432194") or the normalized key the board and receipts carry ("nbaplayerespn4432194").
     Lazy images over the initials: a missing image hides itself and the initials show. Esports get no face. */
  const FACE_LG = { nba: 1, nfl: 1 };
  function espnIdOf(sport, id, key) {
    if (!FACE_LG[sport]) return null;
    const m = id ? /^(nba|nfl):player:espn:(\d+)$/.exec(String(id)) : /^(nba|nfl)playerespn(\d+)$/.exec(String(key || ""));
    return m && m[1] === sport ? m[2] : null;
  }
  const headshotUrl = (sport, id, key) => { const n = espnIdOf(sport, id, key); return n ? `https://a.espncdn.com/i/headshots/${sport}/players/full/${n}.png` : null; };
  const logoUrl = (sport, abbr) => (FACE_LG[sport] && /^[A-Za-z]{2,4}$/.test(String(abbr || "")) ? `https://a.espncdn.com/i/teamlogos/${sport}/500/${String(abbr).toLowerCase()}.png` : null);
  const initialsOf = (n) => String(n || "").split(/\s+/).filter(Boolean).map((x) => x[0]).slice(0, 2).join("").toUpperCase();
  function faceHtml(sport, o) {
    if (!FACE_LG[sport]) return "";
    // V3 resolves the exact id through its first-party image index. A src added even briefly
    // can start a third-party request before the board's MutationObserver can replace it.
    const local = document.documentElement.dataset.uiV3 === "1";
    const id = local && espnIdOf(sport, o.id, o.key);
    const pid = id ? ` data-v3f-pid="${sport}:player:espn:${id}"` : "";
    const size = o.size || 32, shot = !local && headshotUrl(sport, o.id, o.key), logo = !local && logoUrl(sport, o.team), team = String(o.team || "").toUpperCase();
    return `<span class="u-face${o.cls ? " " + o.cls : ""}"${pid} style="--face:${size}px"><i aria-hidden="true">${esc(initialsOf(o.name))}</i>`
      + (shot ? `<img class="u-face-shot" src="${esc(shot)}" alt="${esc(o.name)} headshot" width="${size}" height="${size}" loading="lazy" decoding="async" referrerpolicy="no-referrer" data-face>` : "")
      + (logo ? `<img class="u-face-logo" src="${esc(logo)}" alt="${esc(team)} logo" loading="lazy" decoding="async" referrerpolicy="no-referrer" data-face>` : "") + "</span>";
  }
  /* a face image that fails (no headshot, blocked, offline) hides itself; the initials under it stay. speed-1217: by its style, not the
     hidden attribute - the v3 sheet has :has(... [hidden]) rules, so each failed photo restyled every row in the middle of a scroll */
  document.addEventListener("load", (e) => { const t = e.target; if (t && t.tagName === "IMG" && t.hasAttribute("data-face")) t.classList.add("is-in"); }, true);
  document.addEventListener("error", (e) => { const t = e.target; if (t && t.tagName === "IMG" && t.hasAttribute("data-face")) { if (window.scoutFast === true) t.style.display = "none"; else t.hidden = true; t.closest(".u-face")?.classList.add(t.classList.contains("u-face-logo") ? "u-face-nologo" : "u-face-fb"); } }, true);
  /* a leg's face: its board row when loaded (team abbreviation from the event), else what the leg saved */
  const legFace = (l, size) => { const r = R.boards[l.sport] && R.boards[l.sport].recs.get(offerKey(l.book, l.row_id)); return faceHtml(l.sport, { id: r && r.player.id, key: l.player_key || l.nick, name: l.player, team: (r && r.player.team_abbr) || l.team, size }); };
  /* PrizePicks lines always say which kind they are (audit 2026-11-05, B3): Goblin, Demon or Standard */
  const lineKind = (book, lt) => (book !== "prizepicks" ? "" : lt === "goblin" ? "Goblin" : lt === "demon" ? "Demon" : "Standard");
  const lineKindHtml = (book, lt) => { const k = lineKind(book, lt); return k ? ` <em class="u-lt u-lt-${k.toLowerCase()}">${k}</em>` : ""; };
  const CHECKS = ["Game not started", "Offer available and unchanged", "Forecast belongs to this event, line and period", "Platform accepts this combination", "No duplicates or conflicts"];
  const MAX_LEGS = 8, BOARD_KEEP = 45000, HITS_RETRY = 10000, CHECK_DEBOUNCE = 350, SAVE_DEBOUNCE = 800, DRAFT_MAX_MS = 86400000;

  /* ---- requests ---- */
  class ApiError extends Error { constructor(status, doc) { super(status === 429 || status >= 500 ? "Grader did not answer just now. Try again in a moment." : "Grader could not finish this. Try again."); this.status = status; this.doc = doc; } }
  /* R1 2026-11-30: the server's clock, read from the Date header every API answer already carries (no extra request). A saved Auto-build
     batch is judged against it (batchStatus), so a device whose clock is wrong never shows a passed batch as current. */
  let SKEW = 0;
  let calibration = null;
  // Elapsed time still counts if the phone's wall clock gets set back.
  // Keep the wall clock too, since some devices pause the timer in sleep.
  const elapsedFloor = tick => calibration ? calibration.time + Math.floor(tick - calibration.tick) : -Infinity;
  const serverNow = () => Math.max(Date.now() + SKEW, elapsedFloor(performance.now()));
  window.scoutNow = serverNow;                                   /* the countdowns of My slip */
  function noteServerTime(r, requestedOrigin, path = "") {
    if (r && r.ok === false && r.status !== 304) return; // a gateway error is not an app clock
    const t = Date.parse((r && r.headers && r.headers.get("Date")) || "");
    if (!Number.isFinite(t) || (r.scoutAt && calibration && r.scoutAt <= calibration.wall)) return;
    const wall = Date.now(), tick = performance.now(), origin = wall - tick;
    // The first Date calibrates even a fast device. A queued answer is
    // relative to when it landed, not when the page consumed it.
    const offset = t - (r.scoutAt || wall);
    // The member page can start without a usable Date. After it opens,
    // a comparison may advance time, never set the first clock backwards
    // and reopen an expired action. Keep its own price receipt separate.
    if (!calibration && offset < 0 && path.startsWith("market-edge?") && R.me) return;
    if (calibration && offset < SKEW) {
      // A delayed Date cannot restore an expired price or stake. Correct a
      // forward device-clock change only on a request begun after that change,
      // and never by more than the jump relative to monotonic elapsed time.
      const jump = Math.floor(Math.min(requestedOrigin ?? calibration.origin, origin) - calibration.origin);
      // A short pause plus a slow response is not evidence of a device
      // correction. Only rebase a substantial forward clock change.
      if (jump < 60000) return;
      SKEW = Math.max(offset, SKEW - jump);
    } else SKEW = offset;
    SKEW = Math.max(SKEW, elapsedFloor(tick) - wall);
    calibration = { wall, tick, time: wall + SKEW, origin: r.scoutAt ? Math.min(origin, r.scoutAt) : origin };
  }
  function withRetryTime(r, err, gateway = false) {
    if (r.status === 429 || r.status === 503 || (gateway && (r.status === 502 || r.status === 504))) {
      const raw = (r.headers.get("Retry-After") || "").trim();
      const seen = r.scoutAt || Date.now();
      const wait = /^\d+$/.test(raw) ? Number(raw) * 1000 : Date.parse(raw) - (Date.parse(r.headers.get("Date")) || seen);
      if (Number.isFinite(wait) && wait > 0) err.retryAt = seen + wait;
      else if (r.status === 429) err.retryAt = Date.now() + 30000;
    }
    return err;
  }
  const discardBody = (r) => { if (r?.body && !r.bodyUsed) r.body.cancel().catch(() => {}); };
  /* speed-1217: an answer the page head already asked for (server.FAST_HEAD), taken once; null = ask as always */
  const early = async (path) => {
    const p = window.scoutFast === true && !TOKEN && window.scoutEarly ? window.scoutEarly(path) : null;
    const r = p ? await p : null;
    // The preloaded GET already counts as the first attempt. Keep its receipt time.
    const initial = path === "me" || path === "board" || path.startsWith("board?");
    if (r && (r.ok || (initial && [429, 502, 503, 504].includes(r.status)))) return r;
    discardBody(r);
    return null;
  };
  // Optional suggestions never outlive their tab. Keep the member's draft save independent.
  const adviceReads = new Set();
  // A history response can change independently of the board. Revalidate the
  // exact rows that were received, never a first-page seed or another account.
  const hitCopies = new WeakMap();
  // Keep the delivery time with this comparison only. Other responses can
  // arrive between its headers and its body with an earlier HTTP Date.
  const marketReceipts = new WeakMap();
  async function apiOnce(path, body, keepalive, teamClock) {
    // A signed-out page can still receive a question that was already on its way.
    const genie = path === "genie" || path === "genie-ask" || path === "genie-slip";
    const owner = (teamClock || genie) && R.me?.member;
    if (SESSION.changed) throw accountChanged();
    if (SESSION.ended) throw sessionError();
    // These two shared GETs can wait for a cold build. Price age checks still use the original timestamps.
    const prefs = body === undefined && path === "state" && PREFS.r ? await takePrefs() : null;
    const pre = body === undefined && path === "me" ? await early(path) : prefs?.r;
    if (SESSION.changed) throw accountChanged();
    if (SESSION.ended) throw sessionError();
    const priceRead = body === undefined && (path === "market-tools" || path === "auto-slips");
    const countRead = body === undefined && (path === "book-lines" || path.startsWith("book-lines?"));
    // A cold book tab can take longer than 15 seconds while the shared
    // board refreshes. Keep its first request open, without slowing pages,
    // quick hints, account actions or any writes.
    const fullBook = body === undefined && path.startsWith("book-board?") && !/[?&]cursor=/.test(path);
    // An Auto-build answer can wait for one shared build of a large board (live Jan 1: 26-34 s, given up on here after 15 s and shown
    // as offers that could not be verified). The build itself says when it is slow (generateBatch); nothing is asked twice.
    const slipBuild = /^(?:generate|ev-slips)\?/.test(path) || path.startsWith("generate-view?");
    const timeout = path.startsWith("sport-lines?") ? 7000 : slipBuild ? 45000 : (priceRead || fullBook) ? 30000 : 15000;
    const ctl = new AbortController(), t = setTimeout(() => ctl.abort(), timeout), headers = TOKEN ? { "X-Admin-Token": TOKEN } : {};
    try {
      const opt = { signal: ctl.signal, credentials: "same-origin", headers };
      if (teamClock && body === undefined) headers.Prefer = "respond-async";
      const hitsMember = path === "hits" && body === undefined && window.scoutFast === true && R.me?.member;
      const priorHits = hitsMember && hitCopies.get(R.hits);
      if (priorHits && priorHits.member === hitsMember) headers["If-None-Match"] = priorHits.tag;
      // The cookie still authenticates the request. Send only the opaque
      // account handle on the same-origin reads and writes that need it.
      const distinct = /^(?:pick-events|my-review|slip-explain|genie-slip)(?:\?|$)/.test(path);
      const expected = (teamClock || distinct || /^(?:state|mine|track|card-track|community-slips|desk|desk-prices)(?:\?|$)/.test(path)) && R.me?.member;
      if (expected) {
        headers["X-Upgrade-Member"] = expected;
        opt.redirect = "error";
      }
      if (body !== undefined) Object.assign(opt, { method: "POST", body: JSON.stringify(body), keepalive: !!keepalive, headers: Object.assign({ "Content-Type": "application/json" }, headers) });
      if (path === "slip-advice") adviceReads.add(ctl);
      const requestedOrigin = pre ? null : Date.now() - performance.now();
      const r = pre || await fetch(API + path, opt);
      // A card or book-link response can finish after kickoff carrying a
      // pre-kickoff Date. It may advance the board clock, never rewind it.
      const lineReply = path === "book-line" || path.startsWith("line?");
      if (!lineReply || Date.parse(r.headers.get("Date") || "") >= (r.scoutAt || Date.now()) + SKEW) noteServerTime(r, requestedOrigin, path);
      if (r.status === 304 && priorHits && priorHits.member === hitsMember) {
        if (SESSION.changed || R.me?.member !== hitsMember) throw accountChanged();
        if (SESSION.ended) throw sessionError();
        return priorHits.doc;
      }
      const receipt = teamClock && { at: Date.now(), served: Date.parse(r.headers.get("X-Served-At") || "") || serverNow() };
      const served = r.ok && path.startsWith("market-edge?") ? Date.parse(r.headers?.get("X-Served-At") || "") : NaN;
      const market = Number.isFinite(served) ? { at: Date.now(), served } : null;
      let doc = prefs?.doc ?? null;
      if (!prefs) {
        try { doc = await r.json(); } catch (e) {
          // The same deadline covers both headers and body. A timed out book
          // can rejoin its build once. Invalid JSON must not trigger a retry.
          if (r.ok && (priceRead || ((countRead || fullBook) && e?.name === "AbortError"))) throw e;
        }
      }
      if (SESSION.changed || (expected && (expected !== R.me?.member ||
          (r.status === 409 && doc?.error === "account_changed") ||
          (r.ok && doc?.member != null && doc.member !== expected)))) { firstClear(); throw accountChanged(); }
      if (!r.ok) {
        if (r.status === 401 || r.status === 403) firstClear();
        const err = await failed(r.status, doc);
        if (receipt) throw withRetryTime({status:r.status, headers:r.headers, scoutAt:receipt.at}, err);
        if (body === undefined && (path === "me" || path.startsWith("sport-lines?") || path.startsWith("more-props?") || path === "book-lines" || path.startsWith("book-lines?") || path.startsWith("book-board?") || path.startsWith("research-focus?"))) throw withRetryTime(r, err, true);
        throw distinct || path.startsWith("card-lines?") || path.startsWith("market-edge?") ? withRetryTime(r, err) : err;
      }
      if (hitsMember && isObj(doc?.rows)) {
        const tag = r.headers.get("ETag");
        if (tag) hitCopies.set(doc.rows, { member: hitsMember, tag, doc });
      }
      if (path === "me") askPrefs(doc?.member);
      if ((receipt || genie) && (SESSION.ended || owner !== R.me?.member)) throw sessionError();
      if (receipt && r.status === 202 && doc?.warming === true) {
        const wait = Number(r.headers.get("Retry-After"));
        const err = new ApiError(202, doc);
        err.retryAt = receipt.at + (Number.isFinite(wait) && wait > 0 ? wait : 2) * 1000;
        throw err;
      }
      if (receipt) return { ...receipt, doc };
      if (market && doc && typeof doc === "object") marketReceipts.set(doc, market);
      return doc;
    } finally { if (path === "slip-advice") adviceReads.delete(ctl); clearTimeout(t); }
  }
  /* board-first-1222: the first read of the account's own settings leaves the moment /me names the member, not after the hub is built, so
     the early first page is drawn by those settings (hidden apps, own order, saved sort) or not at all. The same one request, earlier */
  const PREFS = { r: null, asked: false };
  function askPrefs(member) {
    if (PREFS.asked || !FIRST_ON || typeof member !== "string") return;
    PREFS.asked = true;
    // A response can stall after the headers arrive. Bound the body on the
    // original fetch so takePrefs can fall back to one ordinary, checked GET.
    const ctl = new AbortController(), stop = setTimeout(() => ctl.abort(), 8000);
    PREFS.r = fetch(API + "state", { credentials: "same-origin", redirect: "error", signal: ctl.signal,
      headers: { "X-Upgrade-Member": member } }).then(async (r) => {
      if (!r.ok) return null;
      r.scoutAt = Date.now(); // Keep the server clock anchored to receipt, even if settings sit queued.
      const doc = await r.json();
      return doc && typeof doc === "object" && !Array.isArray(doc) ? { r, doc, member } : null;
    }).catch(() => null).finally(() => clearTimeout(stop));
    setTimeout(() => { PREFS.r = null; }, 10000);
  }
  async function takePrefs() {
    const p = PREFS.r;
    PREFS.r = null;
    const a = await Promise.race([p, new Promise((res) => setTimeout(res, 8000))]);
    return a && a.member === R.me?.member ? a : null;              /* failed, slow or not this member: asked again as before */
  }
  /* speed-1231: the page start read the account's saved state twice, once for its settings and once for its slip. The first checked answer
     now serves each of these two readers once: the same member, within ten seconds, and nothing saved in between. A second read by the same
     one, syncState, a save and anything after a conflict ask the server as before. */
  const START = { p: null, member: null, at: 0, had: new Set() };
  async function startState(reader) {
    const member = R.me?.member, p = START.had.has(reader) || START.member !== member ? null : START.p;
    const first = !START.had.size;
    START.had.add(reader);
    if (p) {
      const doc = await p.catch(() => null);
      const good = doc && START.p === p && R.me?.member === member && !SESSION.ended && !SESSION.changed && Date.now() - START.at < 10000;
      START.p = null;
      return good ? JSON.parse(JSON.stringify(doc)) : api("state");
    }
    if (!first) return api("state");
    START.member = member;
    return START.p = api("state").then((doc) => { START.at = Date.now(); return doc; });
  }
  async function api(path, body, keepalive, mode) {               /* a read told to wait by a busy server tries again; a press never repeats here */
    if (path === "state" && body !== undefined) START.p = null;
    for (let i = 0; ; i++) {
      try { return await apiOnce(path, body, keepalive); }
      catch (e) {
        // The visible card owns the two retries. Keep the generic busy loop out of this GET.
        if (mode === "focus-panel" && body === undefined && path.startsWith("research-focus?")) throw e;
        // The CS2 archive schedules its own background checks. A busy slot consumes this check.
        if (mode === "cs2-archive-recheck" && path.startsWith("research-focus?sport=cs2&tab=similar&")) throw e;
        if (body !== undefined || (path === "me" && !R.me) || path.startsWith("card-lines?") || path.startsWith("market-edge?") || path.startsWith("more-props?") || path === "book-lines" || path.startsWith("book-lines?") || path.startsWith("book-board?") || e?.retryAt || i >= 2 || !(e instanceof ApiError) || e.status !== 503 || !e.doc || e.doc.error !== "busy") throw e;
        await new Promise((r) => setTimeout(r, 2000 + Math.random() * 1500));
      }
    }
  }

  /* journey 2026-11-30: a sign-in that ends while the page is open (the 7-day session, a membership that ended) made the member API
     answer 401 / 403 / 404, which the page read as "no current lines" or "no longer on the board". After such an answer the page asks
     /auth/me once (single-flight, at most once a minute, never on a timer). When it says this browser is no longer a member, every
     later API call stops here (no request, so no polling goes on) and one banner says what happened, with a Whop sign-in link that
     returns to this exact page (/auth/login?next=, checked by the server). The slip stays saved (account copy + this browser). */
  const IN_APP = document.documentElement.hasAttribute("data-app-feel");                /* applike-1223: the installed app never speaks of a page or a browser */
  const SESSION = { ended: null, busy: null, at: 0 };
  function accountChanged() {
    if (!SESSION.changed) {
      SESSION.changed = true;
      try { document.dispatchEvent(new Event("scout:account-changed")); } catch (e) { /* keep blocking stale controls */ }
      window.scoutCardsReady = false;
      forgetMine();
      // Keep this tab's unsynced draft in its original account's storage.
      // A modal blocks stale controls and covers any previously drawn data.
      const notice = document.createElement("dialog");
      notice.id = "u-account-changed";
      notice.setAttribute("aria-labelledby", "u-account-title");
      notice.style.cssText = "position:fixed;inset:0;margin:0;border:0;width:100%;height:100%;max-width:none;max-height:none;padding:24px;background:#101520;color:#e8edf4;z-index:2147483647";
      notice.innerHTML = '<div style="max-width:420px;margin:20vh auto"><h2 id="u-account-title">Your account changed</h2>' +
        (IN_APP ? '<p>Continue with the account signed in now.</p><button type="button" style="min-height:44px;padding:8px 16px">Continue</button></div>'
          : '<p>Reload this page to see the account signed in now.</p><button type="button" style="min-height:44px;padding:8px 16px">Reload page</button></div>');
      notice.addEventListener("cancel", e => e.preventDefault());
      notice.querySelector("button").addEventListener("click", () => location.reload());
      document.body.append(notice);
      if (notice.showModal) notice.showModal();
      else notice.setAttribute("open", "");
      paintTray();
    }
    // Do not enter the state-revision merge or retry paths on an account change.
    return new ApiError(401, { error: "account_changed" });
  }
  const sessionError = () => {                                            /* a sentence, never "api 401", wherever a caller prints e.message */
    const text = SESSION.ended && SESSION.ended.apple ? "Your Apple subscription is not running. The notice at the top has the way back."
      : SESSION.ended && SESSION.ended.signedIn ? "Your Whop membership no longer includes Grader. The notice at the top has the way back."
      : "Your sign-in has ended. The notice at the top has the way back.";
    /* ar-r2 glue: the EV / Arbitrage callers (upgrade-ev.js, the hub's price-check dialog) print e.doc.error before e.message, so the
       doc carries the same sentence; the machine code stays in doc.code */
    const e = new ApiError(401, { error: text, code: "session_ended" });
    e.message = text;
    return e;
  };
  function sessionCheck() {
    if (SESSION.ended) return Promise.resolve(SESSION.ended);
    if (TOKEN || SESSION.busy) return SESSION.busy || Promise.resolve(null);       /* the owner's token link is not a Whop session */
    if (Date.now() - SESSION.at < 60000) return Promise.resolve(null);
    SESSION.at = Date.now();
    SESSION.busy = (async () => {
      /* review 2026-11-30 (JP-1): its own 8 s limit, so a slow /auth/me never holds the caller's error (or the callers waiting on it) */
      const ac = new AbortController(), stop = setTimeout(() => ac.abort(), 8000);
      try {
        const r = await fetch("/auth/me", { credentials: "same-origin", cache: "no-store", signal: ac.signal });
        const me = r.ok ? await r.json() : null;
        if (isObj(me) && me.required && !me.member) {
          SESSION.ended = { signedIn: !!me.signed_in, apple: me.billing === "apple", upgrade: isStr(me.upgrade) && /^https:\/\/whop\.com\//.test(me.upgrade) ? me.upgrade : "" };
          window.scoutCardsReady = false;
          sessionBanner();
        }
      } catch (e) { /* offline, busy or past 8 s: nothing is decided, the next failure asks again */ }
      finally { clearTimeout(stop); }
      SESSION.busy = null;
      return SESSION.ended;
    })();
    return SESSION.busy;
  }
  async function failed(status, doc) {                                  /* the error a failed member-API answer throws */
    if ((status === 401 || status === 403 || status === 404) && await sessionCheck()) return sessionError();
    return new ApiError(status, doc);
  }
  function signInHref() {
    const here = location.pathname + location.search + location.hash;
    return "/auth/login" + (here !== "/" ? "?next=" + encodeURIComponent(here) : "");
  }
  function sessionBanner() {
    const s = SESSION.ended;
    if (!s || $("u-session")) return;
    const box = document.createElement("div");
    box.id = "u-session"; box.className = "u-session"; box.setAttribute("role", "alert");
    const go = esc(signInHref());
    box.innerHTML = s.apple                                              /* bought in the iPhone app: its first page has the plans and Apple's own settings */
      ? `<p><b>Your Apple subscription is not running.</b> The next page has the way back. Your slip is kept on this phone.</p>` +
        `<div class="u-session-act"><a class="u-session-go" href="/">Open it</a></div>`
      : s.signedIn
      ? `<p><b>Your Whop membership no longer includes Grader.</b> Renew it on Whop, then press Check again to come back${IN_APP ? "" : " to this page"}. Your slip is kept on this ${IN_APP ? "phone" : "browser"}.</p>` +
        `<div class="u-session-act">${s.upgrade ? `<a class="u-session-go" href="${esc(s.upgrade)}">Renew on Whop</a>` : ""}<a href="${go}">Check again</a></div>`
      : `<p><b>Your sign-in has ended.</b> Sign in with Whop to come back${IN_APP ? "" : " to this page"}. Your slip is kept on this ${IN_APP ? "phone" : "browser"}.</p>` +
        `<div class="u-session-act"><a class="u-session-go" href="${go}">Sign in with Whop</a></div>`;
    if (!document.documentElement.dataset.uiV3) box.style.cssText = "position:fixed;z-index:1000;left:12px;right:12px;top:12px;max-width:560px;margin:0 auto;padding:14px 16px;border-radius:12px;background:#141925;color:#f4f6fb;box-shadow:0 8px 30px rgba(0,0,0,.4)";
    /* qol-1223: the way back is the page the member is on when the link is pressed, not the one the notice came up on */
    const back = (e) => { const a = e.target.closest?.('a[href^="/auth/login"]'); if (a) a.href = signInHref(); };
    for (const type of ["pointerdown", "click", "auxclick"]) box.addEventListener(type, back, true);
    const hubEl = $("u-hub");
    if (hubEl && !hubEl.hidden) hubEl.classList.add("has-session");      /* its css keeps the bar's room free */
    (hubEl && !hubEl.hidden ? hubEl : document.body).appendChild(box);   /* inside the open hub: the hub keeps its own children live */
    try { document.dispatchEvent(new CustomEvent("scout:session-ended", { detail: { signedIn: s.signedIn } })); } catch (e) { /* old browser */ }
  }

  /* ---- time ---- */
  const clock = (iso) => new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const dayKey = (d) => `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
  /* a start inside one of Genie's sentences comes as the server's UTC text: the member reads it in their own time zone, as on the card */
  const localSay = (x) => String(x).replace(/(?:\bat )?\b(\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d(?:\.\d+)?)?)(?:Z|\+00:00)?(?: UTC)?/g, (all, at) => { const t = new Date(at + "Z"); return isNaN(t) ? all : t.toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" }); });
  function when(iso) {
    if (!iso) return "";
    const d = new Date(iso), now = new Date(), next = new Date(now.getTime() + 86400000);
    if (dayKey(d) === dayKey(now)) return clock(iso);
    if (dayKey(d) === dayKey(next)) return "Tomorrow " + clock(iso);
    return d.toLocaleDateString([], { month: "short", day: "numeric" }) + ", " + clock(iso);
  }
  /* ct-1204c (card speed): one formatter, kept (toLocaleDateString built a new one per call: ~0.1 ms x every chart date). The
     same locale and options, so the same text. */
  let SHORT_FMT = null;
  const shortDate = (iso) => {
    const d = new Date(iso.length === 10 ? iso + "T12:00:00" : iso);
    try { SHORT_FMT = SHORT_FMT || new Intl.DateTimeFormat([], { month: "short", day: "numeric" }); return SHORT_FMT.format(d); }
    catch (e) { return d.toLocaleDateString([], { month: "short", day: "numeric" }); }
  };

  /* ---- saved records: the workspace board of each sport. One copy per sport, read at most once per BOARD_KEEP ---- */
  const R = {
    me: null, hits: {}, hitsAt: 0, hitsComplete: false, lines: {},
    boards: Object.fromEntries(Object.keys(SPORTS).map((k) => [k, { at: 0, busy: null, recs: new Map(), props: new Map(), keys: new Map() }]))
  };
  const offerKey = (book, id) => book + "|" + id;
  /* player.group: two apps' ids the server proved to be one athlete are one prop (upgrade-lines.js). own = the app's own id, to compare one offer with itself */
  const propKey = (r, own) => [r.event.id, !own && r.player.group || r.player.key, r.market.stat, r.market.period].join("|");
  const sportKey = (ev, pkey, stat, period, line, book) => [ev, pkey, stat, period, Number(line), book].join("|");
  /* a board read sends back the ETag of the copy it holds: an unchanged board answers 304 with no body (audit 2026-11-04, polling).
     Its own path, so a 304 is never an error and the browser cache never adds a second copy. A busy server is retried as api() does. */
  async function boardRead(path, etag, hold) {
    for (let i = 0; ; i++) {
      if (SESSION.ended) throw sessionError();                        /* signed out mid-visit: the board poll stops asking */
      const pre = !etag && i === 0 ? await early(path) : null;
      const ctl = new AbortController(), headers = Object.assign(TOKEN ? { "X-Admin-Token": TOKEN } : {}, etag ? { "If-None-Match": etag } : {});
      let t = setTimeout(() => ctl.abort(), 15000);
      try {
        const r = pre || await fetch(API + path, { signal: ctl.signal, credentials: "same-origin", headers, cache: "no-store" });
        if (r.status === 304 && etag) return { same: true };
        const wait = r.ok && hold ? hold() : null;                     /* board-first-1222: the first cards are on screen before the long parse */
        if (wait) { clearTimeout(t); await wait; t = setTimeout(() => ctl.abort(), 15000); }
        let doc = null;
        try { doc = await r.json(); } catch (e) { doc = null; }
        if (!r.ok) {
          if (r.status === 401 || r.status === 403) firstClear();
          const err = await failed(r.status, doc);
          throw withRetryTime(r, err, true);
        }
        return { doc, etag: r.headers.get("ETag") };
      } catch (e) {
        if (e?.retryAt || i >= 2 || !(e instanceof ApiError) || e.status !== 503 || !e.doc || e.doc.error !== "busy") throw e;
        await new Promise((res) => setTimeout(res, 2000 + Math.random() * 1500));
      } finally { clearTimeout(t); }
    }
  }
  document.addEventListener('scout-board-subscribed', () => Object.keys(R.boards).forEach(publishBoard));
  /* ---- board-first-1222 (owner 2026-12-22: "the whole board should be loaded soon as the app/site is loaded"; SCOUT_BOARD_FIRST, read as
     window.scoutFlags.first; SCOUT_FAST_PAGES=0 turns it off too). A small real piece of the finished board - every line of the props on page 1 -
     arrives with /me, long before the full board. The hub draws it only when it can prove it is its own page 1 (upgrade-hub.js firstProof);
     the full board then replaces it in place. Held in this page's memory only: never stored, dropped at its own `until`, when a game in it starts,
     and on any 401 / 403, sign-out or other member. It sits beside the board's own indexes (R.boards[s].first, never .recs), so slips,
     Auto-build, alerts, the bell and counts read what they always read: nothing until the full board is here. ---- */
  const FIRST_ON = window.scoutFast === true && !TOKEN && !!(window.scoutFlags && window.scoutFlags.first);
  // Only use the first-board route when the page head advertises it. Both layouts may still prefetch preferences and the full board.
  const FIRST = { packs: new Map(), busy: new Map(), asked: new Map(), holds: new Map(), gen: 0, off: window.scoutCardUI?.firstBoard !== true, timer: 0 };
  const FIRST_PAINT_MS = 4000, FIRST_FACES_MS = 1500;
  const firstValid = (p) => !!p && serverNow() < p.until && p.starts.every((e) => !started({ event: e }));
  function firstPack(sport, doc) {                                 /* one sport's document, checked by the full board's own rules; null = not usable */
    const f = isObj(doc) && isObj(doc.first) ? doc.first : null;
    if (!f || f.v !== 1 || doc.sport !== sport || !own(R.boards, sport) && !/^[a-z0-9]{2,12}$/.test(sport) || !Array.isArray(doc.records) || !(Number(f.until) > 0) ||
        !Number.isInteger(f.counts?.players) || !Number.isInteger(f.counts?.lines) || (doc.records.length ? !["edge", "start"].includes(f.sort) : f.counts.players !== 0)) return null;
    const ix = indexBoard(sport, doc);
    if (ix.invalid || ix.recs.size !== doc.records.length) return null;
    const starts = [...new Map(doc.records.map((r) => [[r.event.id, r.event.status, r.event.start_utc, r.event.lock_utc].join(), r.event])).values()];
    return { ...ix, sport, f, more: isObj(f.more) ? f.more : {}, starts, until: Number(f.until) * 1000, landed: Date.now(), feeds: doc.feeds || {}, coverage: doc.coverage || null, omitted: doc.omitted || null };
  }
  /* asks for one pack (or "all"), or takes the one the page head asked for. now = for the board on screen; false = ahead of a tap (idle) */
  function firstAsk(sport, now = true) {
    if (!FIRST_ON || FIRST.off || SESSION.ended || SESSION.changed) return Promise.resolve(false);
    const going = FIRST.busy.get(sport);
    if (going) return going;
    if (now && Date.now() - (FIRST.asked.get(sport) || 0) < 60000) return Promise.resolve(false);     /* no usable copy a moment ago: the full board is on its way */
    const gen = FIRST.gen, path = "board-first?sport=" + encodeURIComponent(sport);
    FIRST.asked.set(sport, Date.now());
    const p = (async () => {
      const ctl = new AbortController(), t = setTimeout(() => ctl.abort(), 15000);
      try {
        const head = window.scoutEarly ? window.scoutEarly(path) : null;
        const r = head ? await head : await fetch(API + path, Object.assign({ signal: ctl.signal, credentials: "same-origin", cache: "no-store" }, now ? {} : { priority: "low" }));
        if (!r) return false;
        if (!r.ok) discardBody(r);                                   /* only the status is used, also on a later sport switch */
        if (r.status === 401 || r.status === 403) { firstClear(); return false; }
        if (r.status === 404) FIRST.off = true;                    /* switched off on the server: never asked again in this visit */
        if (!r.ok) return false;
        noteServerTime(r);
        const doc = await r.json();
        if (gen !== FIRST.gen || SESSION.ended || SESSION.changed || !isObj(doc)) return false;
        const got = sport === "all" ? (isObj(doc.packs) ? Object.entries(doc.packs) : []) : [[sport, doc]];
        let any = false;
        for (const [s, d] of got) {
          const b = own(R.boards, s) ? R.boards[s] : null;
          if (b && (b.at && !b.error || b.early)) continue;           /* the full board is already here, or a copy of it is on screen */
          const pack = firstPack(s, d);
          if (!pack) continue;
          any = true;
          FIRST.packs.set(s, pack);
          if (isObj(pack.f.pics)) {
            (window.scoutFirstPics = window.scoutFirstPics || {})[s] = pack.f.pics;
            document.dispatchEvent(new CustomEvent("scout-first-pics", { detail: { sport: s, now } }));
          }
        }
        firstWatch();
        return any;
      } catch (e) { return false; }                                /* the board loads as it always did */
      finally { clearTimeout(t); FIRST.busy.delete(sport); }
    })();
    FIRST.busy.set(sport, p);
    return p;
  }
  function firstDoc(sport) {
    const p = FIRST.packs.get(sport);
    if (!p || !R.me?.member || !R.me.sports?.[sport] || SESSION.ended || SESSION.changed) return null;
    if (firstValid(p)) return p;
    FIRST.packs.delete(sport);
    return null;
  }
  function firstSeed(sport) {
    const b = R.boards[sport];
    if (!b || b.at || b.error || b.publishing) return false;
    if (b.early) return true;
    const p = firstDoc(sport);
    if (!p) return false;
    p.shown = new Promise((done) => { p.painted = done; });
    Object.assign(b, { early: true, etag: null, first: p, hurry: false });
    if (isObj(p.f.hits)) R.hits = Object.assign({}, p.f.hits, R.hits);
    publishBoard(sport);
    return true;
  }
  /* the short copy leaves the board. A read that already failed is then the failed first read it always was */
  function firstDrop(sports) {
    let any = false;
    for (const s of sports) {
      FIRST.packs.delete(s);
      const b = R.boards[s];
      if (!b?.early) continue;
      any = true;
      Object.assign(b, { early: false, first: null });
      if (b.refreshFailed) { b.error = true; b.at = b.at || Date.now() - BOARD_KEEP; }
      FIRST.holds.get(s)?.();
      publishBoard(s);
    }
    return any;
  }
  function firstClear() {                                          /* access gone or not this member's: nothing of a pack is left in the page */
    if (!FIRST_ON) return;
    FIRST.gen++;
    FIRST.packs.clear();
    delete window.scoutFirstPics;
    const any = firstDrop(Object.keys(R.boards));
    R.first.changed?.(any);
  }
  function firstWatch() {                                          /* each pack goes at its own time, also one already on screen */
    clearTimeout(FIRST.timer);
    const live = [...FIRST.packs.values(), ...Object.values(R.boards).map((b) => b.first).filter(Boolean)];
    if (!live.length) return;
    const next = Math.min(...live.map((p) => Math.min(p.until - serverNow(), ...p.starts.map((e) => Date.parse(e.lock_utc || e.start_utc) - Date.now()).filter((n) => n > 0))));
    FIRST.timer = setTimeout(firstSweep, Math.max(50, Math.min(2147480000, next + 5)));
  }
  function firstSweep() {
    for (const [s, p] of FIRST.packs) if (!firstValid(p)) FIRST.packs.delete(s);
    if (firstDrop(Object.keys(R.boards).filter((s) => R.boards[s].early && !firstValid(R.boards[s].first)))) R.first.changed?.(true);
    firstWatch();
  }
  /* the full board's answer waits, unread, until the first cards are painted and their pictures are in (or a press needs it) */
  function firstHold(sport) {
    const b = R.boards[sport];
    if (!b || !b.early && !b.soon || b.hurry || document.hidden) return null;
    return new Promise((res) => {
      let t = 0;
      const done = () => { clearTimeout(t); if (FIRST.holds.get(sport) === done) FIRST.holds.delete(sport); res(); };
      FIRST.holds.set(sport, done);
      t = setTimeout(done, FIRST_PAINT_MS);
      Promise.resolve(b.soon).then(() => b.first?.shown).then(() => {
        if (!b.early) return done();
        clearTimeout(t); t = setTimeout(done, FIRST_FACES_MS);
        Promise.resolve(window.scoutFacesSettled).then(done, done);
      });
    });
  }
  /* the first page is about to be drawn: a board answer that lands in between waits too. Returns the call that ends it */
  function firstSoon(sports) {
    let go;
    const p = new Promise((done) => { go = done; }), list = sports.map((s) => R.boards[s]).filter(Boolean);
    list.forEach((b) => { b.soon = p; });
    return () => { list.forEach((b) => { if (b.soon === p) b.soon = null; }); go(); };
  }
  function firstPainted(sports) {                                  /* after the frame that shows them */
    const on = sports.map((s) => R.boards[s]?.first).filter((p) => p?.painted);
    if (!on.length) return;
    const go = () => on.forEach((p) => p.painted());
    requestAnimationFrame(() => { const c = new MessageChannel(); c.port1.onmessage = () => { c.port1.close(); go(); }; c.port2.postMessage(0); });
  }
  function firstHurry(sports) {
    for (const s of sports) if (R.boards[s]?.early) { R.boards[s].hurry = true; FIRST.holds.get(s)?.(); }
  }
  async function firstFull(sport) {                                /* resolves when the full board is applied (true) or could not be read (false) */
    const list = (sport === "all" ? Object.keys(R.boards) : [sport]).filter((s) => R.boards[s]?.early);
    firstHurry(list);
    await Promise.all(list.map((s) => loadBoard(s)));
    return list.every((s) => R.boards[s].at && !R.boards[s].error);
  }
  R.first = { on: () => FIRST_ON && !FIRST.off, doc: firstDoc, seed: firstSeed, full: firstFull, clear: firstClear, ask: firstAsk, drop: firstDrop, soon: firstSoon, painted: firstPainted, hurry: firstHurry, changed: null };
  if (FIRST_ON) {
    document.addEventListener("scout:session-ended", firstClear);
    window.addEventListener("pagehide", firstClear);                /* a page kept for Back never comes back with an early board */
    document.addEventListener("visibilitychange", () => { if (document.hidden) firstHurry(Object.keys(R.boards)); else firstSweep(); });
    /* the pack the page head asked for, taken now: its pictures start before the hub is there. The same addresses as server.FAST_HEAD */
    const q = new URLSearchParams(location.search), h = location.hash, m = /^#(?:\/|scout\/)board(?:\?(.*))?$/.exec(h);
    const at = new URLSearchParams(m?.[1] || ""), s = q.has("player") ? null : m ? at.get("welcome") === "1" ? "all" : at.get("sport") || "all"
      : !h || /^#board(?:\/(?:all|prizepicks|underdog))?$/.test(h) ? { "/": "cs2", "/lol": "lol" }[location.pathname] : null;
    if (s && /^[a-z0-9]{2,12}$/.test(s)) firstAsk(s);
  }
  async function loadBoard(sport, force) {
    /* start-1223: every release stops the server for up to half a minute. NBA / NFL are read every two minutes, so a failed read found a
       copy older than BOARD_KEEP and the whole board went blank. The last board stays for four minutes while the page asks again (the
       hub's retryBoard). Nothing else is relaxed: a line whose price ended, whose game began or that is five minutes old still leaves. */
    const BOARD_HOLD = 240000, held = (b) => b.at && Date.now() >= b.at && Date.now() - b.at < BOARD_HOLD;
    const b = R.boards[sport];
    if (b.publishing) return b;
    if (b.busy) {
      if (force && !b.followed && !(b.retryAt > Date.now())) b.follow = true;
      return b.busy;
    }
    if (b.retryAt > Date.now()) {
      if (!held(b)) { b.error = true; b.etag = null; }
      if (b.error) publishBoard(sport);
      return b;
    }
    b.retryAt = 0;
    if (!force && !b.error && !b.refreshFailed && Date.now() - b.at < BOARD_KEEP) return b;
    const readOnce = async () => {
      try {
        const fetchBoard = () => boardRead(sport === "cs2" ? "board" : "board?sport=" + sport, b.at && !b.error ? b.etag : null, () => firstHold(sport));
        const read = await (R.readBoard ? R.readBoard(sport, fetchBoard) : fetchBoard());
        if (read.same) {
          Object.assign(b, { at: Date.now(), starting: 0, error: false, refreshFailed: false, retry: Boolean(b.coverage?.quote_only) });
          return b;
        }
        const doc = read.doc;
        /* site audit 2026-11-06 N2: the server keeps the last good NBA / NFL board when a refresh fails or comes back empty
           (workspace_sports._keep_last; CS2 / LoL keep their last rows when a read fails), so an answer is taken as it is here: an
           empty one is a slate that really emptied, never shown as a failed refresh */
        if (!doc || !Array.isArray(doc.records) || (doc.sport && doc.sport !== sport))
          throw new Error("Incomplete board");
        // Validate a whole replacement before retiring the previous indexes and ETag.
        // A malformed line cannot poison the other cards or become an empty slate.
        const { recs, props, keys, invalid } = indexBoard(sport, doc);
        if (invalid && !recs.size) throw new Error("No usable rows");
        // Supplemental exchange strikes travel outside records. Keep them out of
        // prop/sibling, card, slip and search indexes and out of publishBoard.
        const exchangeRows = R.me?.features?.exchange_filters === true && ["nba", "nfl"].includes(sport) &&
          Array.isArray(doc.exchange_rows) && doc.exchange_rows.length <= 1024 ? doc.exchange_rows : [];
        const novigRows = R.me?.features?.novig_quotes === true &&
          Array.isArray(doc.novig_rows) && doc.novig_rows.length <= 4096 ? doc.novig_rows : [];
        const comparisonRows = R.me?.features?.exchange_filters === true &&
          Array.isArray(doc.comparison_rows) && doc.comparison_rows.length <= 4096 ? doc.comparison_rows : [];
        Object.assign(b, { at: Date.now(), starting: 0, etag: invalid ? null : read.etag, invalid, exchangeRows, novigRows, comparisonRows,
          retry: Boolean(invalid || doc.coverage?.quote_only), refreshFailed: false, recs, props, keys, partial: doc.partial === 1, feeds: doc.feeds || {}, coverage: doc.coverage || null, omitted: doc.omitted || null, error: false, early: false, first: null });   /* audit-nbacap-1210: rows the row cap left out, counted */
      } catch (e) {
        const temporary = !(e instanceof ApiError) || e.status >= 500 || e.status === 408 || e.status === 429;
        if (temporary && e?.retryAt > Date.now()) b.retryAt = e.retryAt;
        b.starting = e?.status === 503 && ["board_starting", "temporarily_busy"].includes(e.doc?.error) ? (b.starting || 0) + 1 : 0;
        b.retry = temporary && b.starting <= 3;   // then normal polling or a deliberate refresh
        /* board-first-1222: the short copy on screen follows the rule below for rows already read (shown while recent, read-only, tried
           again); it goes at once when access failed or its own time is over */
        if (b.early && temporary && firstValid(b.first)) { b.refreshFailed = true; b.error = false; return b; }
        if (b.early) { b.early = false; b.first = null; }
        // One transient refresh cannot relabel fresh rows as gone. No TTL or
        // quote timestamp is ever reset on failure. Access errors fail closed.
        b.refreshFailed = true;
        b.error = !temporary || b.error || !held(b);
        if (!b.at) b.at = Date.now() - BOARD_KEEP;
        if (b.error) b.etag = null;
      }
      return b;
    };
    b.busy = (async () => {
      b.follow = false;
      b.followed = false;
      try {
        await readOnce();
        if (b.follow) {
          b.follow = false;
          b.followed = true;
          if (b.retryAt > Date.now()) {
            if (!held(b)) { b.error = true; b.etag = null; }
          } else if (!b.refreshFailed) {
            b.retryAt = 0;
            await readOnce();
          }
        }
      } finally {
        b.busy = null;
        b.follow = false;
        b.followed = false;
        publishBoard(sport);
      }
      return b;
    })();
    return b.busy;
  }
  // 1P evidence ends independently of the line. Apply the same cutoff to a
  // late response, the board in memory and an open card, without fetching.
  let nextHistory = Infinity, historyTimer;
  const formSports = new Set();
  function armHistory(end, t) {
    if (end < nextHistory) {
      nextHistory = end;
      clearTimeout(historyTimer);
      historyTimer = setTimeout(retireHistory, Math.max(1, Math.min(2147483600, Math.ceil(end - t))));
    }
  }
  // A player log, a quote and a regular forecast have independent lifetimes.
  // Never renew a form band just because a cached line was re-read.
  function formExpiry(r, doc, t = serverNow()) {
    const s = r?.scout;
    if (s?.exchange_until != null || s?.donor_until != null) {
      const deadline = value => value == null ? Infinity : isNum(value) ? value * 1000 : 0;
      const end = Math.min(deadline(s.exchange_until), deadline(s.donor_until),
        Date.parse(r.event.start_utc), Date.parse(r.event.lock_utc || r.event.start_utc),
        r.offer.expires_at == null ? Infinity : Date.parse(r.offer.expires_at));
      if (t < end) { formSports.add(r.sport); armHistory(end, t); }
      else {
        // A source quote can end while the selected offer remains open.
        const shared = deadline(s.donor_until) < deadline(s.exchange_until);
        const label = shared ? "Estimate expired" : "Price expired";
        const reason = shared ? "This shared estimate needs a fresh source quote." : "The exchange price needs a fresh check.";
        r.scout = {read_rev:s.read_rev, forecast_at:s.forecast_at, confirmed_at:s.confirmed_at,
          model_version:s.model_version, projection:s.exchange_projection ?? null,
          source_hold:s.source_hold, units:0, units_model:0, no_stake:s.no_stake || "price_old",
          grade:null, side:null, p_side:null, p_over:null, p_under:null, p_push:null,
          hold:{code:"price_old",short:label,label,reason},
          validation:{kind:"research",label,detail:reason}, stake_reason:reason};
        r.slip_ok = false;
        if (s.donor_until != null) {
          r.scout.donor_expired = true; // distinguish a fresh native read on the same revision
          r.scout.chance_withheld = true; // legacy generated slips retain their own copy of the probability
          if (doc) {
            delete doc.grade_inputs;
            if (doc.forecast) doc.forecast = {id:doc.forecast.id, model_version:doc.forecast.model_version};
          }
        }
        for (const q of doc?.books || []) if (q.platform === r.offer.platform && q.row_id === r.offer.offer_id)
          Object.assign(q, {grade:null,side:null,scout_side:null,p_side:null,units:0});
        return true;
      }
    }
    if (!s || s.alternate_until == null && !["alternate_history","alternate_model","player_form"].includes(s.validation?.kind)) return false;
    const end = Math.min(isNum(s.alternate_until) ? s.alternate_until * 1000 : 0,
      r.history_until == null ? Infinity : r.history_until * 1000,
      r.inventory_until == null ? Infinity : r.inventory_until * 1000,
      Date.parse(r.event.start_utc), Date.parse(r.event.lock_utc || r.event.start_utc),
      r.offer.expires_at == null ? Infinity : Date.parse(r.offer.expires_at));
    if (Number.isFinite(end) && Date.parse(r.offer.seen_at) <= t && t < end) {
      formSports.add(r.sport);
      armHistory(end, t);
      return false;
    }
    if ((r.sport === "soccer" && r.soccer_form) || (r.sport === "nfl" && r.nfl_period_form)) {
      // Remove just the recent-form number and preserve the original hold.
      delete r.soccer_form;
      delete r.nfl_period_form;
      delete r.point_estimate;
      delete r.history_until;
      delete s.alternate_until;
      return true;
    }
    if (s.offered_estimate) {
      // Its independent native hold survives the extra estimate.
      delete s.offered_estimate;
      delete s.alternate_until;
      delete r.offered_proof;
      return true;
    }
    const player = s.validation?.kind === "player_form";
    const reason = "Check the latest player log for this line.";
    r.scout = {read_rev:s.read_rev, grade:null, side:null, p_side:null, p_over:null, p_under:null,
      projection:null, p_push:null, units:0, units_model:0, stake_reason:reason,
      hold:{short:player ? "Player log" : "Alternate line", reason},
      validation:{kind:"history", label:"Player log", detail:reason}};
    delete r.point_estimate;
    delete r.research_sample;
    delete r.form_projection;
    if (doc && player) {
      doc.history = {scope:r.history.scope, series:[], tally:null, avg:null};
      if (doc.context?.rows) doc.context.rows = doc.context.rows.filter(x => x.group !== "Game log");
    }
    return true;
  }
  function offeredRead(r) {
    const s = r?.scout, v = s?.offered_estimate;
    if (!v || !isNum(s.alternate_until) || s.alternate_until !== v.until || formExpiry(r) ||
        !r.research_only || r.slip_ok !== false || r.extra || s.units || s.units_model > 0 ||
        s.reliability || s.rotation_split || s.chance_withheld || s.uncalibrated ||
        v.side !== "over" || r.offer.over?.offered !== true || r.offer.under?.offered !== false ||
        !Number.isInteger(v.n) || v.n < 5 || !isNum(v.p) || !(v.p > 0 && v.p < 1) || v.p === .5 ||
        !["A+","A","A-","B+","B","B-","C+","C","C-","D","Lean"].includes(v.model_grade)) return null;
    if (v.kind === "binary") {
      const h = r.history?.l20, m = r.market, triple = m.stat === "pp_81edc39ed44cc71a" && m.stat_label === "Triple-Double";
      if (r.sport !== "nba" || !(triple || m.stat === "pp_a8a21b1a15eddda6" && m.stat_label === "Double-Double") ||
          m.period !== "full_game" || m.line_type !== "demon" || r.offer.line !== .5 || !r.price_ladder_only ||
          !r.view_only || r.offer.platform !== "prizepicks" || h?.n !== v.n || v.n > 20 || h.push !== 0 ||
          !Number.isInteger(h.over) || !Number.isInteger(h.under) || h.over < 0 || h.under < 0 || h.over + h.under !== v.n) return null;
      const w = triple ? .5 : 4;
      return Math.abs((h.over + w) / (v.n + 2*w) - v.p) <= .000000500001 ? v : null;
    }
    return v.kind === "model" && v.p < .5 && v.model_grade === "D" && isNum(s.p_over) && Math.abs(s.p_over - v.p) <= .000000500001 &&
      s.offer_fact?.kind === "model_side_not_offered" && s.offer_fact.actionable === false &&
      s.offer_fact.model_side === "under" && r.offer.platform === "underdog" &&
      isNum(s.projection) && s.p_push === 0 ? v : null;
  }
  function formBand(r) {
    const s = r?.scout;
    if (!s || !["alternate_history","alternate_model","player_form"].includes(s.validation?.kind)
        || formExpiry(r) || !r.research_only || !r.view_only || r.slip_ok !== false || r.extra || s.grade
        || s.units !== 0 || s.units_model !== 0 || s.chance_withheld || s.offer_fact || s.rotation_split
        || !(r.price_ladder_only || r.sport === "tennis" && s.validation.kind === "player_form")
        || !["over","under"].includes(s.side) || r.offer[s.side]?.offered !== true
        || !isNum(s.p_side) || s.p_side <= 0 || s.p_side >= 1 || s.p_side === .5
        || s.p_side !== s["p_"+s.side] || !isNum(s.projection)
        || !["A+","A","A-","B+","B","B-","C+","C","C-","D","Lean"].includes(s.model_grade)) return "";
    return s.model_grade;
  }
  function periodHistory(r, doc, t = serverNow()) {
    if (r?.history_until == null || r.sport !== "nhl") return false;
    const linked = r.offer?.platform === "underdog" &&
      (r.history?.nhl_linked_games === true || r.history?.nhl_position_reference === true);
    if (!linked && (!r.price_ladder_only || r.offer?.platform !== "prizepicks" ||
        r.market.period !== "first_period")) return false;
    const end = r.history_until * 1000;
    if (Number.isFinite(end) && t < end) {
      armHistory(end, t);
      return false;
    }
    const {scope, scope_label, listed_ids} = r.history, old = r.key;
    if (!linked) {
      const [event, player] = listed_ids || ["", ""];
      r.event = {...r.event, id: event, id_kind: "provider"};
      r.player = {...r.player, id: player, key: player};
      r.key = [event, player, ...old.split("|").slice(2)].join("|");
      r.scout.validation = {...r.scout.validation, label: "Listed line", detail: "No matching game log for this market and period."};
    } else {
      // The comparison log did not supply this offer's identity or grade.
      const v = r.scout?.validation, prefix = "The NHL game log is shown for comparison. ";
      if (v?.detail?.startsWith(prefix)) r.scout.validation = {...v, detail: v.detail.slice(prefix.length)};
      else if (r.history.nhl_position_reference && v?.detail?.includes(", so game history is shown separately."))
        r.scout.validation = {...v, detail: v.detail.replace(", so game history is shown separately.", ".")};
    }
    r.history = {scope, scope_label, recent: null, avg: null, l5: null, l10: null, l20: null};
    delete r.history_until;
    if (doc) {
      doc.history = {scope, series: [], tally: null, avg: null};
      if (doc.context?.rows) doc.context.rows = doc.context.rows.filter(x =>
        !["NHL scoring log", "NHL game log", "Forward position", "Verified results"].includes(x.label));
      for (const b of doc.books || []) if (b.key === old) b.key = r.key;
    }
    return true;
  }
  function retireHistory() {
    const t = serverNow();
    if (t < nextHistory) {
      if (Number.isFinite(nextHistory)) historyTimer = setTimeout(retireHistory, Math.ceil(nextHistory - t));
      return;
    }
    nextHistory = Infinity;
    const sports = [...formSports];
    formSports.clear();
    for (const [k, x] of Object.entries(R.lines)) {
      const lost = formExpiry(x.doc?.record, x.doc, t);
      if (periodHistory(x.doc?.record, x.doc, t) || lost) delete R.lines[k];
    }
    formExpiry(P.doc?.record, P.doc, t);
    formExpiry(P.rec, null, t);
    for (const sport of sports) {
      const active = R.boards[sport];
      for (const board of [active, active?.first]) if (board?.recs) {
        for (const r of board.recs.values()) if (r.scout?.alternate_until != null || r.scout?.exchange_until != null || r.scout?.donor_until != null) formExpiry(r, null, t);
      }
    }
    periodHistory(P.doc?.record, P.doc, t);
    const b = R.boards.nhl;
    for (const board of [b, b?.first]) {
      if (!board?.recs) continue;
      let n = 0;
      for (const r of board.recs.values()) if (periodHistory(r, null, t)) n++;
      if (n) {
        // Rebuild secondary indexes from the unchanged set of exact offers.
        const {keys, props} = indexBoard("nhl", {records: [...board.recs.values()]});
        Object.assign(board, {keys, props});
        const c = board.coverage;
        if (c && Number.isFinite(c.with_history) && Number.isFinite(c.pending_history)) {
          c.with_history -= n; c.pending_history += n;
        }
      }
    }
    periodHistory(P.rec, null, t);
    if ((P.rec?.sport === "nhl" || sports.includes(P.rec?.sport)) && $("u-drawer")?.open) paintDrawer();
    HUB?.historyTick?.(sports);
  }
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && nextHistory <= serverNow()) { clearTimeout(historyTimer); retireHistory(); }
  });

  function indexBoard(sport, doc) {
    let invalid = 0;
    Object.entries(doc.platforms || {}).forEach(([p, v]) => { if (!own(PLATFORMS, p)) PLATFORMS[p] = v; });
    const recs = new Map(), props = new Map(), keys = new Map();
    doc.records.forEach((r) => {
      if (r?.exchange_only) return; // Never index a display-only contract as an ordinary offer.
      if (!r || r.sport !== sport || !r.offer?.platform || r.offer.offer_id == null ||
          !r.event || !r.player || !r.market || !r.state || !r.scout || !r.history) {
        invalid++; return;
      }
      if (r.scout.alternate_until != null || r.scout.exchange_until != null || r.scout.donor_until != null) formExpiry(r);
      if (r.history_until != null && periodHistory(r) && doc.coverage) {
        doc.coverage.with_history--; doc.coverage.pending_history++;
      }
      recs.set(offerKey(r.offer.platform, r.offer.offer_id), r);
      keys.set(sportKey(r.event.id, r.player.key, r.market.stat, r.market.period, r.offer.line, r.offer.platform), r);
      const k = propKey(r);
      if (!props.has(k)) props.set(k, []);
      props.get(k).push(r);
    });
    props.forEach((l) => l.sort((a, b2) => a.offer.line - b2.offer.line));
    return { recs, props, keys, invalid };
  }
  // Notify subscribers only after the page has accepted or rejected the response.
  // No subscriber (including the main layout) can hold the board's request lock.
  function publishBoard(sport) {
    const b = R.boards[sport];
    if (!b || b.publishing || typeof document === 'undefined' || typeof CustomEvent !== 'function') return;
    b.publishing = true;
    try {
      document.dispatchEvent(new CustomEvent('scout-board-committed', {detail: {
        sport, records: b.error || b.refreshFailed ? null : b.early ? b.first.recs : b.recs, ...(b.early ? { early: true } : {})
      }}));
    } finally {
      b.publishing = false;
    }
  }
  let hitsFailures = 0, hitsFlight = null;
  async function loadHits() {                                     /* CS2 only: a board row carries L10, the shared pass adds L5 and L20 */
    if (hitsFlight) return hitsFlight;
    if (Date.now() - R.hitsAt < (R.hitsComplete ? BOARD_KEEP : HITS_RETRY)) return;
    R.hitsAt = Date.now();
    hitsFlight = readHits();
    try { return await hitsFlight; } finally { hitsFlight = null; }
  }
  async function readHits() {
    try {
      const d = await api("hits");
      if (!d?.rows || typeof d.rows !== "object" || Array.isArray(d.rows)) throw new Error("invalid hits");
      R.hits = d.rows;
      R.hitsComplete = d.complete !== false;
      hitsFailures = 0;
    } catch (e) {
      // Keep the previous exact-line rows. Let the visible board's existing
      // timer try twice before falling back to the regular refresh interval.
      const temporary = !e?.status || [408,500,502,503,504].includes(e.status);
      R.hitsComplete = !temporary || ++hitsFailures > 2;
    }
  }
  function sameHits(rec, saved) {
    if (!saved || saved.line !== rec.offer.line) return false;
    if (R.me?.features?.draft_terms !== true) return true;
    return !!saved.revision && saved.revision === rec.offer.revision && saved.event === rec.event.id
      && saved.player === rec.player.key && saved.stat === rec.market.stat && saved.period === rec.market.period;
  }
  /* the shared pass has not reached this CS2 row yet (it fills a slice per request): a quiet placeholder, never a dash */
  const hitsPending = (rec) => {
    if (rec.sport === "dota") return !rec.player.source_id && !!(R.boards.dota?.first || R.boards.dota)?.feeds?.[rec.offer.platform]?.history_pending;
    if (rec.sport !== "cs2") return false;
    const saved = R.hits[offerKey(rec.offer.platform, rec.offer.offer_id)];
    return (!R.hitsAt || !R.hitsComplete) && !sameHits(rec, saved);
  };
  /* an extra book's line (Sleeper, Dabble) sits with the board's lines of that player and market, first, so its card can switch between them */
  const siblings = (rec) => { const b = R.boards[rec.sport].props.get(propKey(rec)) || R.boards[rec.sport].first?.props.get(propKey(rec)) || []; return rec.extra || rec.price_ladder_only ? [rec, ...b.filter((x) => x.offer.platform !== rec.offer.platform || x.offer.offer_id !== rec.offer.offer_id)] : (b.length ? b : [rec]); };
  /* v3 HLTV only (the v3 player script marks the page: data-hltv-only): a CS2 row's L10 is the shared pass's HLTV count (/hits l10, the same series the
     card counts), never the board's saved L10 (BO3.gg + HLTV) - so the row's L5 / L10 / L20 come from one series and match the card */
  const hltvL10 = (rec) => rec.sport === "cs2" && !rec.extra && document.documentElement.dataset.hltvOnly === "cs2";   /* an extra book's line (not in /hits) keeps its own counts */
  const tallies = (rec) => {
    const h = rec.history || {}, saved = rec.sport === "cs2" ? R.hits[offerKey(rec.offer.platform, rec.offer.offer_id)] : null, more = sameHits(rec, saved) ? saved : {};
    return { l5: h.l5 || more.l5 || null, l10: hltvL10(rec) ? more.l10 || null : h.l10 || null, l20: h.l20 || more.l20 || null, h2h: h.h2h || more.h2h || null, season: h.season || more.season || null };   /* h2h / season: SCOUT_BOARD_H2H only */
  };

  /* ---- offer helpers, the workspace's rules ---- */
  // Parse each event lock once. Always compare against the current clock, even on a cached tab.
  const locks = new WeakMap();
  const started = ({event}) => {
    if (event.started || event.locked || (event.status != null && !["scheduled","pregame","upcoming"].includes(event.status))) return true;
    const raw = event.lock_utc || event.start_utc;
    let lock = locks.get(event);
    if (!lock || lock.raw !== raw || lock.start !== event.start_utc) {
      const start = event.start_utc && event.start_utc !== raw ? new Date(event.start_utc).getTime() : Infinity;
      lock = { raw, start: event.start_utc, at: Math.min(start, new Date(raw).getTime()) };
      locks.set(event, lock);
    }
    if (raw && !Number.isFinite(lock.at)) return true;
    // The board, Auto-build sport counts and saved results share the service clock.
    return lock.at <= serverNow();
  };
  // The position badge is presentation only. Index one accepted board at a time.
  // Never write back to the player, the offer, or a role used by research or DFS.
  const positionBoards = new WeakMap();
  function positionKey(r) {
    const p = r?.player, e = r?.event, o = r?.offer;
    if (r?.sport !== "nhl" || r.extra || r.exchange_only || r.inventory_only || r.state?.kind !== "ok" ||
        e?.id_kind !== "canonical" || e.competition !== "NHL" || e.status !== "scheduled" || e.started || e.locked ||
        !/^nhl:nhl:[1-9]\d{0,19}$/.test(e.id) || !/^nhl:nhl:[1-9]\d{0,19}$/.test(p?.id) ||
        p.key !== p.id || p.id === e.id || !p.team || !p.opponent || p.team === p.opponent ||
        !Array.isArray(e.teams) || e.teams.length !== 2 || !e.teams.includes(p.team) || !e.teams.includes(p.opponent) ||
        !o?.platform || !o.offer_id || o.revision_kind !== "exact" || !/^[a-f0-9]{64}$/.test(o.revision) ||
        o.closed || o.locked || o.suspended || o.withdrawn || o.over?.offered !== true && o.under?.offered !== true) return "";
    return JSON.stringify([e.id, p.id, p.team, p.opponent, Date.parse(e.start_utc)]);
  }
  function positionEnd(r) {
    return Math.min(Date.parse(r.offer.expires_at), Date.parse(r.event.start_utc), Date.parse(r.event.lock_utc || r.event.start_utc));
  }
  function positionIndex(b, now) {
    const groups = new Map(), badges = new WeakMap();
    let next = b.at ? b.at + SKEW + 240000 : Infinity;
    for (const row of b.recs.values()) {
      const k = positionKey(row);
      if (!k) continue;
      const o = row.offer;
      if (b.feeds?.[o.platform]?.state !== "ok") continue;
      const seen = Date.parse(o.seen_at);
      const end = positionEnd(row);
      if (!(seen < end && now < end)) continue;
      if (now < seen) { next = Math.min(next, seen); continue; }
      next = Math.min(next, end);
      const role = String(row.player.role || "").trim();
      if (role === "F") { badges.set(row, k); continue; }
      if (!role) continue;
      const a = groups.get(k);
      if (!a) groups.set(k, {role, source:o.platform, mixed:false});
      else {
        if (a.role !== role) a.role = "";  // conflicting positions, including a goalie or defender
        if (a.source !== o.platform) a.mixed = true;
      }
    }
    const index = {groups, badges, next, at:now};
    positionBoards.set(b.recs, index);
    return index;
  }
  function cardPosition(r) {
    const role = r?.player?.role || "";
    if (r?.sport !== "nhl" || role !== "F") return role;
    const b = R.boards.nhl;
    if (!b?.recs || b.early || b.error || b.refreshFailed) return role;
    const now = serverNow();
    if (b.at && now >= b.at + SKEW + 240000) return role;
    let index = positionBoards.get(b.recs);
    if (!index || now >= index.next || now < index.at) index = positionIndex(b, now);
    HUB?.noteDeadline?.(index.next);
    const o = r.offer;
    let k = index.badges.get(r);
    if (!k) {
      // A detail response is a copy. Require its own live exact receipt on this board.
      k = positionKey(r);
      if (!k || !(Date.parse(o.seen_at) <= now && now < positionEnd(r))) return role;
      const record = b.recs.get(offerKey(o.platform, o.offer_id));
      if (!record || record.offer.revision !== o.revision || index.badges.get(record) !== k) return role;
    }
    const a = index.groups.get(k);
    if (!a || !/^(C|LW|RW)$/.test(a.role) || (a.source === o.platform && !a.mixed)) return role;
    return a.role;
  }
  globalThis.scoutCardPosition = cardPosition;

  const startWord = (r) => {
    const event = r.event, label = r.sport === "nba" || r.sport === "nfl" ? "Game" : "Match";
    if (event.status === "postponed") return label + " postponed";
    if (event.status === "cancelled" || event.status === "canceled") return label + " cancelled";
    const start = new Date(event.start_utc).getTime();
    if (!event.start_utc || start > serverNow() || !Number.isFinite(start)) return "Line closed";
    return label + " started at " + when(event.start_utc);
  };
  const held = (r) => r.state.kind === "held";
  const slipOffer = (r) => !!(PLATFORMS[r.offer.platform] || {}).slip;
  const chanceOf = (rec, side) => (side === "under" ? rec.scout.p_under : side === "over" ? rec.scout.p_over : null);
  /* pb-2 (Codex decision 2026-12-03 A; workspace_sports scout.shown): chanceOf stays the RAW chance (makeLeg.shown_p - the server's
     slip check compares it with the raw chance); every PRINTED chance goes through printedChanceOf: on an "excl_push" record (NBA
     whole line) the chance excluding pushes, with chanceNote ("Chance excluding pushes · push x%") beside it */
  const shownBasis = (rec) => { const d = rec && rec.scout && rec.scout.shown; return d && d.basis === "excl_push" && isNum(d.p_push) ? d : null; };
  const printedChanceOf = (rec, side) => { const d = shownBasis(rec); return d ? (side === "under" ? d.p_under : side === "over" ? d.p_over : null) : chanceOf(rec, side); };
  const printedSide = (rec) => { const d = shownBasis(rec); return d ? d.p_side : rec.scout.p_side; };
  const chanceNote = (rec) => { const d = shownBasis(rec); return d ? `${d.label || "Chance excluding pushes"} · push ${pct(d.p_push)}` : ""; };
  /* LoL os-1 / sports cap-2 (owner 2026-11-06): a line the book offers on one side only reads "Over only" / "Under only" with its
     line and price - no chance, side, letter, stake, slip or EV. The label is the server's (scout.hold.label), never worked out here */
  const ONE_SIDED = ["Over only", "Under only"];
  const oneSided = (rec) => { const l = rec && rec.scout && rec.scout.hold && rec.scout.hold.label; return ONE_SIDED.includes(l) ? l : null; };
  const oneSidedNote = (rec) => `${oneSided(rec)}: Grader grades lines that offer both sides.`;
  // Only an explicitly verified personal side has its own probability. The
  // original, unavailable model direction is still excluded from generated picks.
  function personalSide(r) {
    const s=r?.scout,d=s?.personal_side,f=s?.offer_fact;
    return !!((d==='over'||d==='under')&&s.side===d&&s.ga==='ga-1'&&s.ap==='model'&&
      s.units===0&&s.no_stake==='model_zero'&&!s.hold&&!s.grade&&!s.chance_withheld&&
      f?.kind==='side_not_offered'&&f.actionable===false&&!f.chance_withheld&&f.model_side!==d&&
      (r.sport==='soccer'||r.sport==='tennis')&&r.research_only&&r.slip_ok===false&&
      r.offer?.[d]?.offered===true&&r.offer?.[f.model_side]?.offered===false&&
      s.p_side>0&&s.p_side<1&&s.p_side===s['p_'+d]&&layerLeg(r));
  }
  /* everystake-0101 (owner, Jan 1, 2027: every prop has a unit and a grade). What the page PRINTS for a line. scout.units and every
     rule that picks, adds or checks keep the model's own number. Rollback SCOUT_EVERY_STAKE_0101=0. Sizes = grade_every.stake. */
  const SIZES = { sports: { "A+": 1, A: 1, "A-": 1, B: .5, C: .5 }, other: { "A+": 3, A: 2, "A-": 1.5, "B+": 1, B: .5, "B-": .5 } };
  const sizesOn = () => R.me?.features?.every_stake === true;
  /* everystake-0101: a line the models give no pick on still has a chance, a projection or finished games. The reading is that
     number against the line: a Lean, or a D where the only side on offer is the worse one. Never a letter, never above 0.5U. */
  function spareRead(r) {
    const s = r.scout, o = r.offer || {}, f = s.offer_fact || {}, out = /^Ruled out/.test(s.hold?.short || s.hold?.label || "");
    const open = ["over", "under"].filter((d) => o[d]?.offered === true), line = o.line;
    if (out || !open.length || !isNum(line)) return null;
    const h = r.history || {}, t = [h.l20, h.l10, h.l5].find((x) => x && x.n >= 5 && isNum(x.over) && isNum(x.under));
    const proj = [s.projection, r.point_estimate?.projection, r.form_projection?.projection].find(isNum);
    let best = null, basis = "";
    if (!s.chance_withheld && isNum(s.p_over) && isNum(s.p_under) && s.p_over !== s.p_under) [best, basis] = [s.p_over > s.p_under ? "over" : "under", "chance"];
    else if (!s.chance_withheld && !f.chance_withheld && ["over", "under"].includes(f.model_side)) [best, basis] = [f.model_side, "model"];
    else if (proj != null && proj !== line) [best, basis] = [proj > line ? "over" : "under", "projection"];
    else if (t && t.over !== t.under) [best, basis] = [t.over > t.under ? "over" : "under", "games"];
    if (!best) return null;
    const side = open.includes(best) ? best : open[0], low = side !== best, x = o[side];
    const pay = o.platform === "prizepicks" ? 1 : o.platform === "underdog" ? x.payout : (x.ask > 0 && x.ask < 1 ? 1 / x.ask : x.price > 1 ? x.price : x.payout > 1 ? x.payout : 1.87) / 1.87;
    return { side, letter: low ? "D" : "Lean", units: low || pay >= 3 ? .1 : pay >= 1.5 ? .25 : .5, basis, proj, games: basis === "games" ? t : null };
  }
  function sizeRead(r) {                                    // the side, letter and units a line prints, or null where no side can be taken
    const s = r?.scout;
    if (!sizesOn() || !s) return null;
    const v = offeredRead(r), side = v ? v.side : s.side, o = r.offer || {};
    if ((side !== "over" && side !== "under") || o[side]?.offered !== true || oneSided(r) || (!v && s.offer_fact?.actionable === false && !personalSide(r))) return spareRead(r);
    const p = v ? v.p : s.p_side, std = (r.market?.line_type || "standard") === "standard" && !s.std, low = isNum(p) && p < .5;
    const letter = low ? "D" : std && !s.letter_held && /^[ABCD][+-]?$/.test(s.grade || "") ? s.grade : "Lean";
    if (s.units > 0) {                                      // the model's own stake, while its price is current
      if (s.stake_until != null && !(isNum(s.stake_until) && serverNow() < s.stake_until * 1000)) return { side, letter, units: null };
      return { side, letter, units: s.units };
    }
    let u = letter === "D" ? .1 : (["nba", "nfl"].includes(r.sport) ? SIZES.sports : SIZES.other)[letter] ?? .5;
    if (r.sport === "cfb" || s.pe === false || ["no_edge", "push_basis", "price_old", "missing_history", "pair_research", "unmatched_forecast"].includes(s.no_stake)) u = Math.min(u, .5);
    const x = o[side], pay = o.platform === "prizepicks" ? 1 : o.platform === "underdog" ? x.payout : (x.ask > 0 && x.ask < 1 ? 1 / x.ask : x.price > 1 ? x.price : x.payout > 1 ? x.payout : 1.87) / 1.87;
    return { side, letter, units: pay >= 3 ? Math.min(u, .1) : pay >= 1.5 ? Math.min(u, .25) : u };
  }
  const plainWord = (r) => { const x = sizeRead(r); return !x ? "" : x.letter === "Lean" ? "Lean " + cap(x.side) : x.letter + " " + cap(x.side); };
  const sizeOf = (r) => sizeRead(r)?.units ?? null;
  const ZERO_WORDS = [[/(?:The sport model (?:allocated|assigned) 0U\.|The sport model has no stake for this line\.|The model (?:allocated 0U|assigned no stake)(?: to this line)?\.|(?:The|This) (?:offer|(?:soccer |tennis )?line) (?:has no stake|is shown without a stake)\.|No qualifying stake for this Lean\.|No stake is recommended(?: on this line)?\.|No stake on this grade\.|Board stake 0U\.|For your own slip only\. Stake 0U\.|Stake 0U\.?)/g, ""],
    [/No stake or Auto-build\./g, "Not in Auto-build."], [/No slip allocation\./g, "Not in Auto-build."], [/No pick or stake\./g, ""], [/, so there is no pick\./g, "."], [/: no pick on this line\./g, "."], [/No pick on this line\./g, ""], [/No grade or stake\./g, "No grade."],
    [/No stake: ([a-z])/g, (_, c) => c.toUpperCase()], [/Research only\.|No stake\./g, ""], [/ {2,}/g, " "]];
  const sizeWords = (t) => sizesOn() && typeof t === "string" ? ZERO_WORDS.reduce((a, [x, y]) => a.replace(x, y), t) : t;
  window.scoutSize = { on: sizesOn, read: sizeRead, of: sizeOf, words: sizeWords };
  function verdictText(rec, side) {
    const offered = offeredRead(rec);
    const alt = /^(?:goblin|demon|alternate|alt)$/.test(rec.market?.line_type || "");     /* letters stand on standard lines only */
    if (offered && (!side || side === offered.side)) return sizesOn() ? "Over only (" + sizeRead(rec)?.letter + ")" : alt ? "Over only (0U)" : "Over only (" + offered.model_grade + ", 0U)";
    const band = formBand(rec), s = rec.scout, sd = side || s.side;
    if (band && s.side === sd) return alt ? (sizesOn() ? plainWord(rec) : "No grade · " + cap(sd) + " (0U)") : (s.ap === "history" ? "Form " : "Model ") + band + " " + cap(sd) + (sizesOn() ? "" : " (0U)");
    if (s.reliability && s.chance_withheld) return 'No pick · History only';
    if (oneSided(rec)) return oneSided(rec);
    if (s.personal_side && sd === s.personal_side && personalSide(rec)) return "Model estimate " + cap(sd);
    if (s.offer_fact && s.offer_fact.actionable === false) return s.offer_fact.label || s.offer_fact.text;     /* os-3: no pick on this line */
    if (!sd) return "No lean";
    if (s.side && sd !== s.side) return `Grader side is ${cap(s.side)}`;
    if (s.chance_withheld && s.grade) return `${s.grade} ${cap(sd)}${s.hold && s.hold.short ? ` · ${s.hold.short}` : ""}`;     /* ecw-1: a held soccer / tennis Lean names its hold (= workspace_genie._verdict) */
    if (s.hold && sizeOf(rec) != null) return plainWord(rec);
    if (s.std && s.hold) return s.hold.short;     /* std-1: "Graded at 6.5 · C" */
    if (s.hold) return s.hold.short ? `No grade: ${s.hold.short}` : `Model estimate ${cap(sd)}`;     /* sports rows name why (owner 2026-11-12) */
    if (s.line_chance) return `Grader's chance at this line: ${cap(sd)}`;      /* another book's line, read from the saved distribution: no letter */
    if (s.grade) return `${s.grade} ${cap(sd)}`;      /* NBA / NFL letters are released (ct-1b, owner 2026-11-08): no research tag */
    return `Lean ${cap(sd)}`;
  }
  const decimalOf = (o, side) => { const v = o.offer[side], P = PLATFORMS[o.offer.platform] || {}; if (P.price_comparable === false) return null; /* Dabble: own unit, never odds */ return P.kind === "decimal" ? v.payout : v.price; };
  /* Underdog publishes two different numbers on some offers. A decimal
     reference price cannot substitute for a pick's payout multiplier. */
  function pickMultiplier(o, side) {
    if (o?.platform !== "underdog" || (side !== "over" && side !== "under") || !o.revision || !isNum(o.line)
        || o.closed || o.suspended || o.locked || o.promotional) return null;
    for (const sd of ["over", "under"]) {
      const v = o[sd];
      if (v?.offered !== true || (v.status != null && v.status !== "active")
          || (v.revision != null && v.revision !== o.revision) || (v.line != null && v.line !== o.line)
          || !isNum(v.payout) || v.payout <= 0 || v.payout >= 1e6) return null;
    }
    return o[side].payout;
  }
  function priceText(o, side) {
    const v = o.offer[side], dec = decimalOf(o, side);
    if (!v.offered) return null;
    if (R.me?.features?.draft_terms === true && o.offer.platform === "underdog") {
      const m = pickMultiplier(o.offer, side);
      return m == null ? "Check in app" : m !== 1 ? m + "× pick" : null;
    }
    if (dec != null) return dec.toFixed(2);
    return v.payout != null && v.payout !== 1 ? v.payout.toFixed(2) + "x" : null;
  }
  const lineLabel = (o) => (o.market.line_type !== "standard" ? cap(o.market.line_type) : "Standard");
  const legId = (r, side) => [r.sport, r.event.id, r.player.id || r.player.name, r.market.stat, r.market.period, r.offer.platform, side, r.offer.line].join("|");
  /* The CS2 offer revision covers both availability and multipliers. A saved pick can
     veto a match but only the current board can supply a payout, never decimal odds. */
  function cs2Pays(r, side, l, check) {
    if (r?.sport !== "cs2" || r.offer?.platform !== "underdog" || !["over", "under"].includes(side)) return "";
    const o = r.offer, m = o[side]?.payout, b = R.boards.cs2, e = r.event, s = r.scout;
    if (!isNum(m) || m === 1 || !o.offer_id || !o.revision || !isNum(o.line)
        || b?.recs?.get(offerKey(o.platform, o.offer_id)) !== r || b.early || b.error || b.refreshFailed
        || b.feeds?.underdog?.state !== "ok" || r.state?.kind !== "ok" || r.inventory_only || r.extra || r.view_only
        || o.closed || o.locked || o.suspended || o.promotional || (o.status != null && o.status !== "active")
        || e?.status !== "scheduled" || e.started || e.locked
        || !s || s.hold || s.chance_withheld || s.offer_fact?.actionable === false) return "";
    for (const sd of ["over", "under"]) {
      const v = o[sd];
      // A confirmed pause on the other side clears all of its terms. An
      // inconsistent or partial update must not bless a stale multiplier.
      if (sd !== side && v?.offered === false && v.payout === null && v.price === null
          && r.payout?.multiplier?.[sd] == null && (v.line == null || v.line === o.line)
          && (v.revision == null || v.revision === o.revision)) continue;
      if (v?.offered !== true || v.suspended || v.closed || v.locked || (v.status != null && v.status !== "active")
          || (v.line != null && v.line !== o.line) || (v.revision != null && v.revision !== o.revision)
          || (r.payout?.multiplier && r.payout.multiplier[sd] !== v.payout)
          || !isNum(v.payout) || v.payout <= 0 || v.payout >= 1e6) return "";
    }
    if (l && (l.sport !== r.sport || l.book !== o.platform || l.row_id !== o.offer_id || l.rev !== o.revision
        || l.line !== o.line || l.side !== side || l.id !== legId(r, side) || l.event_id !== e.id || l.player_key !== r.player.key
        || l.stat !== r.market.stat || l.period !== r.market.period || l.read_rev !== s.read_rev
        || (l.gen && side !== s.side) || (l.shown_side && l.shown_side !== s.side))) return "";
    const cur = check?.current;
    if (check && (!check.ok || cur?.rev !== o.revision || cur.row_id !== o.offer_id || cur.line !== o.line || cur.read_rev !== s.read_rev
        || (cur.shown?.side && cur.shown.side !== s.side))) return "";
    const now = serverNow(), seen = Date.parse(o.seen_at), until = Math.min(seen + 900000, b.at + SKEW + 240000,
      Date.parse(e.start_utc), r.inventory_until == null ? Infinity : r.inventory_until * 1000,
      ...[e.lock_utc, l?.start_utc, o.expires_at].filter(t => t != null).map(t => Date.parse(t)));
    if (!(seen <= now && now < until)) return "";
    HUB?.noteDeadline?.(until);
    return "Pays " + (Number(m.toFixed(2)) === m ? m.toFixed(2) : m) + "x";
  }
  /* et-1 (features.every_track; rollback SCOUT_EVERY_TRACK=0): a PrizePicks / Underdog line the every-line layer graded is a full slip
     leg: the server checks it (every_track.py) and answers with the board's grade, chance and stake. The member's own Add only -
     gaBlocked keeps every automated leg and alert to the tested grades. NBA / NFL letters of the model itself keep their own check. */
  const layerLeg = (r, late) => { const s = r && r.scout; return !!(R.me?.features?.every_track === true && s && (s.ga || r.sport === "soccer" && r.offer.platform === "underdog" && r.slip_ok === true && !s.chance_withheld && !!r.offer.over?.offered !== !!r.offer.under?.offered && r.offer[s.side]?.offered) && (s.units > 0 && !stakeExpired(r, late) || s.sizing?.manual === true || s.units === 0 && s.ga === "ga-1" && ["usual", "model", "model+books", "books", "payout", "share", "form"].includes(s.ap) && r.manual_track !== false && !r.price_ladder_only && ["missing_history", "pair_research", "unmatched_forecast", "model_zero"].includes(s.no_stake) && r.research_only === true && r.slip_ok === false && !s.std && !s.chance_withheld && !s.letter_held) && !s.hold && !r.extra && slipOffer(r) && (s.ap || !["nba", "nfl", "cs2", "lol", "dota"].includes(r.sport) || r.sport === "dota" && R.me.features.gen_board === true)); };
  /* A draft can outlive a row, and a provider can reuse a row ID and line.
     Never borrow a new side, a new price or another read for a saved pick.
     The board's offer revision includes its side availability and multipliers.
     Draft fields can veto a match but never supply the displayed terms. */
  function draftInfo(l, now = serverNow(), verify = false) {
    const legacy = !verify && R.me?.features?.draft_terms !== true;
    if (legacy && !l.gen) return null;
    const b = R.boards[l.sport], r = b?.recs?.get(offerKey(l.book, l.row_id));
    // A generated board allocation always needs its own active, matching offer,
    // even if the separate draft pricing display is turned off.
    if (legacy && r?.scout?.stake_basis !== "board" && !r?.scout?.no_stake) return null;
    const stop = (state, why) => ({ state, why, row: null, stake: null, term: "", withheld: true });
    const feed = b?.feeds?.[l.book]?.state;
    if (!b || b.error || b.refreshFailed || b.early || (feed && feed !== "ok") || !r)
      return stop("retry", "Recheck this pick");
    const o = r.offer, s = r.scout, e = r.event;
    if (!o || !s || !e || r.sport !== l.sport || !l.rev || l.rev !== o.revision || !isNum(l.line) || l.line !== o.line
        || o.platform !== l.book || o.offer_id !== l.row_id || e.id !== l.event_id || r.player?.key !== l.player_key
        || r.market?.stat !== l.stat || r.market?.period !== l.period || (l.side !== "over" && l.side !== "under") || l.id !== legId(r, l.side))
      return stop("moved", "Offer changed. Recheck this pick");
    if (o[l.side]?.offered !== true) return stop("side", cap(l.side) + " no longer offered");
    // An NBA or NFL line only the app's newest list has is no pick for Grader. The member's own one stays open while the board lets them add it.
    const listed = r.inventory_only && (l.gen || !["nba", "nfl"].includes(l.sport) || !handProof(l) || !layerLeg(r, true));
    if (o.closed || o.locked || o.suspended || o.promotional || e.started || e.locked || listed || r.sleeper_listing_only)
      return stop("retry", "Recheck this pick");
    const times = [e.lock_utc, e.start_utc, l.start_utc, o.expires_at].filter(t => t != null).map(t => Date.parse(t));
    if (r.inventory_until != null) times.push(Number(r.inventory_until) * 1000);
    if (b.at) times.push(b.at + 240000 + SKEW);   /* same four-minute display limit as loadBoard */
    if (l.book === "underdog" && o.seen_at) {
      const seen = Date.parse(o.seen_at);
      if (!(seen <= now)) return stop("retry", "Recheck this pick");
      if (l.sport === "cs2") times.push(seen + 900000);
      if (l.sport === "nba" || l.sport === "nfl") times.push(seen + 1800000);
    }
    const until = Math.min(...times);
    if (!Number.isFinite(until) || until <= now || e.status !== "scheduled" || !["ok","ready","fresh","live"].includes(r.state?.kind))
      return stop("retry", "Recheck this pick");
    const m = pickMultiplier(o, l.side), sameSide = s.side === l.side;
    if (l.book === "underdog" && (m == null || !o.seen_at || ("pick_multiplier" in l && l.pick_multiplier !== m)))
      return stop("retry", "Check this pick in Underdog");
    if ((l.read_rev != null && l.read_rev !== s.read_rev) || ("shown_side" in l && l.shown_side !== s.side) || (l.gen && !sameSide))
      return stop("refused", "Forecast changed. Recheck this pick");
    const withheld = !!(s.chance_withheld || s.offer_fact?.actionable === false || r.view_only || r.extra || s.hold);        /* the same as legShut below */
    const funded = (s.stake_basis !== "board" && s.stake_until == null) || (isNum(s.stake_until) && now < s.stake_until * 1000);
    const stake = funded && !withheld && sameSide && !s.letter_held && !s.no_stake && isNum(s.units) && s.units >= 0 ? s.units : null;
    return { state: "unchanged", row: r, stake, term: !withheld && m != null && m !== 1 ? m + "× pick" : "", withheld, until };
  }
  /* What keeps a line shut on the slip: shared by the draft, by Open, and by "Use current offer" */
  function legShut(r) { const s = r.scout; return !!(s.chance_withheld || s.offer_fact?.actionable === false || r.view_only || r.extra || s.hold); }
  /* view_only on a line only the app's list has says Grader has no game log for it. The member added it by hand at 0U; every other view-only row stays shut */
  function appOnly(r) { const s = r.scout; return !!(r.inventory_only && r.view_only && !s.chance_withheld && !s.hold && !r.extra && s.offer_fact?.actionable !== false); }
  function ownShut(r, l) { const s = r.scout; return !!(s.letter_held || s.personal_side || s.no_stake === "model_hold" || addRefusal(r, l.side, true)); }
  function currentEntry(e) {
    return R.me?.features?.draft_terms !== true || e.legs.every(l => !!draftInfo(l).row);
  }
  function checkedReady(check) {
    const vals = Object.values(check.entries);
    if (R.me?.features?.draft_terms !== true) return vals.filter(e => e.ok).length;
    return entries().filter(e => check.entries[e.key]?.ok && currentEntry(e)).length;
  }
  function makeLeg(r, side, addedAt) {
    return {
      ...(R.me?.features?.draft_terms ? { shown_side: r.scout.side } : {}),
      ...(R.me?.features?.draft_terms && r.offer.platform === "underdog" ? { pick_multiplier: pickMultiplier(r.offer, side) } : {}),
      id: legId(r, side), key: r.key, sport: r.sport, book: r.offer.platform, row_id: r.offer.offer_id, side, line: r.offer.line, rev: r.offer.revision, read_rev: r.scout.read_rev || null, shown_p: chanceOf(r, side),
      ...(layerLeg(r) || boardGen(r) ? { shown_grade: side === r.scout.side ? r.scout.grade || null : null, shown_units: side === r.scout.side ? r.scout.units : 0, shown_side: r.scout.side } : {}),
      ...(shownBasis(r) ? { shown_d: printedChanceOf(r, side) } : {}),     /* pb-2: the printed chance, display only (wireLeg never sends it) */
      event_id: r.event.id, event_label: r.event.label, player: r.player.name, player_key: r.player.key, team: r.player.team, stat: r.market.stat, stat_label: r.market.stat_label,
      period: r.market.period, period_label: r.market.period_label, platform_label: r.offer.platform_label, shown_label: verdictText(r, side), added_at: addedAt || new Date().toISOString(),
      start_utc: r.event.lock_utc || r.event.start_utc || null      /* audit 2026-11-05: the tray clears the leg once this has passed */
    };
  }
  const wireLeg = (l) => ({ id: l.id, sport: l.sport, book: l.book, row_id: l.row_id, side: l.side, line: l.line, rev: l.rev, read_rev: l.read_rev, shown_p: l.shown_p, ...("shown_units" in l ? { shown_grade: l.shown_grade, shown_units: l.shown_units } : {}), team: l.team, player: l.player, event: l.event_id });
  const LEG_TEXT = ["id", "key", "book", "row_id", "event_id", "event_label", "player", "player_key", "team", "stat", "stat_label", "period", "period_label", "platform_label", "rev", "shown_label"];
  const cleanLeg = (l) => isObj(l) && LEG_TEXT.every((k) => isStr(l[k])) && own(SPORTS, l.sport) && own(PLATFORMS, l.book) && (l.side === "over" || l.side === "under") && isNum(l.line)
    && (l.shown_p == null || isNum(l.shown_p)) && (l.read_rev == null || isStr(l.read_rev)) && isStr(l.added_at) && Number.isFinite(Date.parse(l.added_at))
    && (l.start_utc == null || isStr(l.start_utc))
    && (l.shown_units == null || isNum(l.shown_units)) && (l.shown_grade == null || isStr(l.shown_grade));

  /* ---- account slip: the workspace's saved slip. Every device merges three ways against the copy it last synced ---- */
  const T = {
    legs: [], types: {}, rev: 0, ready: false, synced: new Set(), pending: false, saving: false, saveFail: false, gen: 0, check: null, checkSig: "", checking: false, checkErr: null,
    tracked: null, trackIdem: {}, trackBusy: {}, copyBusy: false, mine: null, mineState: "idle", tab: "slip", open: new Set(), openPick: null, advice: null,
    awpHs: "out",             /* the member's AWPer-headshot rule (hub Slip Studio sets it from saved prefs); the adder never suggests one while "out" */
    slipLines: "no_goblins"   /* the member's goblin rule (hub Slip Studio sets it from saved prefs); the adder suggests only lines it allows */
  };
  const sig = () => T.legs.map((l) => [l.id, l.rev, l.read_rev, l.shown_p, ...("shown_units" in l ? [l.shown_grade, l.shown_units] : [])].join(":")).join(";") + "|" + JSON.stringify(T.types);
  const legIds = (legs) => new Set(legs.map((l) => l.id));
  const typeOf = (e) => T.types[e.platform] || PLATFORMS[e.platform].types[0][0];
  function freshCheck() {
    const c = T.check;
    if (!c || T.checkSig !== sig()) return null;
    const age = (serverNow() - Date.parse(c.checked_at)) / 1000;   /* checked_at is the server's time: judged on its clock (SKEW) */
    return age >= -60 && age < c.ttl_s ? c : null;
  }
  function entries() {
    const m = new Map();
    T.legs.forEach((l) => {
      if (!m.has(l.book)) m.set(l.book, { key: l.book, platform: l.book, label: PLATFORMS[l.book].label, legs: [] });
      m.get(l.book).legs.push(l);
    });
    const c = freshCheck();
    if (!qol()) { const bad = (e) => (c && c.entries[e.key] && c.entries[e.key].ok ? 1 : 0); return [...m.values()].sort((a, b) => bad(a) - bad(b)); }
    /* qol-1223: a real problem first, then the entries ready to track, then the ones that only need more picks. While the check runs
       every entry stays where it was. */
    const rank = (e) => { const x = c && c.entries[e.key]; if (x) T.ranks[e.key] = x.ok ? 1 : progressOf(e, x) ? 2 : 0; return T.ranks[e.key] ?? 1; };
    T.ranks = T.ranks || {};
    return [...m.values()].map((e) => [rank(e), e]).sort((a, b) => a[0] - b[0]).map((x) => x[1]);
  }
  function mergeLegs(theirs) {
    const t = (theirs || []).filter(cleanLeg), tIds = legIds(t), base = T.synced;
    const keep = T.legs.filter((l) => tIds.has(l.id) || !base.has(l.id));
    const mIds = legIds(keep);
    t.forEach((l) => { if (!mIds.has(l.id) && !base.has(l.id)) keep.push(l); });
    if (keep.length > MAX_LEGS) {
      const over = keep.length - MAX_LEGS;
      keep.sort((a, b) => tIds.has(b.id) - tIds.has(a.id));
      keep.length = MAX_LEGS;
      say(`A slip holds ${MAX_LEGS} picks. ${plural(over, "pick")} from this device did not fit.`);
    }
    T.legs = keep;
    T.synced = tIds;
    if (keep.length !== t.length || keep.some((l) => !tIds.has(l.id))) T.pending = true;
  }
  const draftKey = () => (R.me && R.me.member ? "scout-workspace-draft:" + R.me.member : null);    /* the same draft the workspace keeps */
  function saveDraft() { const k = draftKey(); if (k) try { localStorage.setItem(k, JSON.stringify({ legs: T.legs, types: T.types, base: [...T.synced], at: Date.now() })); } catch (e) { /* the account copy still saves */ } }
  function clearDraft() { const k = draftKey(); if (k) try { localStorage.removeItem(k); } catch (e) { /* nothing to clear */ } }
  function readDraft() {
    const k = draftKey();
    try {
      const d = k ? JSON.parse(localStorage.getItem(k) || "null") : null;
      return isObj(d) && Array.isArray(d.legs) && Array.isArray(d.base) && Date.now() - d.at < DRAFT_MAX_MS ? d : null;
    } catch (e) { return null; }
  }
  function adoptRemote(doc) {
    T.rev = doc.rev || 0;
    if (doc.slip && Array.isArray(doc.slip.legs)) {
      mergeLegs(doc.slip.legs);
      if (isObj(doc.slip.types)) T.types = Object.assign({}, doc.slip.types, T.pending ? T.types : {});
    }
    T.check = T.checkSig === sig() ? T.check : null;
    paintTray();
    if (T.legs.length) { scheduleCheck(); scheduleAdvice(); }
  }
  async function pushState(retried, leaving) {
    if (!T.ready || !T.pending || T.saving) return;
    T.saving = true;
    const gen = T.gen, sent = legIds(T.legs);
    let conflict = false;
    try {
      const doc = await api("state", { rev: T.rev, slip: { legs: T.legs, types: T.types } }, leaving);
      T.rev = doc.rev;
      T.synced = sent;
      if (gen === T.gen) { T.pending = false; clearDraft(); }
      T.saveFail = false; T.checkNext = 0;                         /* the server answers again: a check that failed is asked now */
    } catch (e) {
      if (e.status === 409 && e.doc) { adoptRemote(e.doc); conflict = retried !== true; T.saveFail = retried === true; } else T.saveFail = true;
    }
    T.saving = false;
    if (conflict) return pushState(true);
    if (T.pending && !T.saveFail) saveSoon();
    paintTray();
  }
  const saveSoon = debounce(pushState, SAVE_DEBOUNCE);
  function saveSlip() { T.pending = true; T.gen++; saveDraft(); saveSoon(); }
  async function syncState() {
    if (!T.ready || T.pending || T.saving) return;
    try { const doc = await api("state"); if (!T.pending && !T.saving && doc.rev !== T.rev) adoptRemote(doc); } catch (e) { /* the next look asks again */ }
  }
  async function loadState() {
    try {
      const doc = await startState("slip"), mine = T.legs;
      T.rev = doc.rev || 0;
      T.ready = true;
      if (doc.slip && Array.isArray(doc.slip.legs)) {
        T.legs = doc.slip.legs.filter(cleanLeg).slice(0, MAX_LEGS);
        T.types = isObj(doc.slip.types) ? doc.slip.types : {};
        T.synced = legIds(T.legs);
      }
      const draft = readDraft(), theirs = T.legs;
      if (mine.length || draft) {
        T.synced = new Set(draft ? draft.base : []);
        T.legs = mine.length ? mine : draft.legs.filter(cleanLeg);
        mergeLegs(theirs);
        if (draft && isObj(draft.types)) T.types = Object.assign({}, T.types, draft.types);
      }
      T.saveFail = false;
      if (T.pending) saveSoon();
      paintTray();
      removeStarted();                                  /* a leg left from an earlier day never reaches the tray */
      if (T.legs.length) { scheduleCheck(); scheduleAdvice(); }
    } catch (e) { T.saveFail = true; paintTray(); }
  }
  function slipChanged() {
    T.check = T.checkSig === sig() ? T.check : null;
    T.tracked = null;
    saveSlip();
    paintTray();
    markRows();
    if (T.legs.length) { scheduleCheck(); scheduleAdvice(); }
  }
  /* ga-guards-1221 (features.ga_guards; rollback SCOUT_GA_CLIENT_GUARD=0): a ga-1 opened letter, a grade-only 0U letter, or a
     research-only row that is not a slip pick - read from scout.ga too, so an NBA / NFL row whose slip_ok / research_only flags are
     missing still counts. Never an automated leg (Build from this view, Build around this) or an alert. The member's own Add stays
     open where the server tracks the row (manual_track, or a row with no flags at all): 0U, no EV (#499). manual_track is read
     whatever features.ga_guards says (it exists only under SCOUT_GA_ROW_FLAGS), so each rollback restores #499 on its own. */
  const gaGuards = () => R.me?.features?.ga_guards === true;
  /* cs2-personal-1231 (rollback SCOUT_CS2_PERSONAL_0U_1231=0 = no mark on the row): a CS2 pick shown at 0U that a member may put on an own
     slip. The mark only opens the member's own Add; the server proves the row again on every check and save. It never opens an
     automated path, an expected value or an app link. */
  const personal0u = (r) => { const s = r?.scout, o = r?.offer; return !!(r?.sport === "cs2" && r.personal_0u === true && s && s.ga === "ga-1" && s.units === 0
    && (s.side === "over" || s.side === "under") && r.research_only === true && r.slip_ok === false && !s.hold && !s.std && !s.letter_held && !s.chance_withheld
    && s.offer_fact?.actionable !== false && !r.extra && !r.view_only && !r.inventory_only && r.state?.kind === "ok" && (r.market?.line_type || "standard") === "standard"
    && o?.over?.offered === true && o.under?.offered === true && slipOffer(r)); };
  // Board and priced allocations can expire while the quote, grade and
  // personal tracking remain current. Use the service clock on every action.
  // late === true asks without the stake's own minutes: they end Grader's stake, never the member's own pick (draftOpenPlan).
  function stakeExpired(r, late) {
    const s = r?.scout;
    if (s?.stake_basis !== "board" && s?.stake_until == null) return false;
    const o = r.offer, now = serverNow();
    return !!s.no_stake || !Number.isFinite(s.stake_until) || (late !== true && !(now < s.stake_until * 1000))
      || !r.event?.start_utc || started(r) || !o || o.closed || o.suspended || o.locked || o.promotional
      || (o.expires_at != null && !(now < Date.parse(o.expires_at)));
  }
  const gaRow = (r) => { const s = (r && r.scout) || {}; return !!(s.ga || s.no_stake === 'grade_only' || (r && r.research_only && r.slip_ok !== true)); };
  const gaBlocked = (r) => stakeExpired(r) || ["cs2_history", "missing_history", "pair_research", "unmatched_forecast", "model_zero"].includes(r?.scout?.no_stake) || gaGuards() && gaRow(r);
  /* gen-1 (features.gen_all; rollback SCOUT_GEN_ALL_SPORTS=0): in the newer sports the generator picks from the board's own grades, so
     a slip takes these rows there. Alerts, highlights and the released sports keep gaBlocked. */
  const newerGen = (r) => R.me?.features?.gen_all === true && !!R.me.features.new_sports?.[r && r.sport];
  /* gen-2 (features.gen_board; rollback SCOUT_GEN_BOARD_LETTERS=0): in the released sports a standard line with both sides offered and a B or
     better with a stake on the board is a pick for the generator too. The server's pool and its check decide (gen_sports.board_row). A line
     only the app's newest list has (inventory_only) needs a box score behind it: every_track.settle_of's rule for it. */
  const boardGen = (r) => { const s = r && r.scout, o = (r && r.offer) || {}; return !!(R.me?.features?.gen_board === true && s && gaRow(r) && ["cs2", "lol", "nba", "nfl", "soccer", "tennis", "dota"].includes(r.sport)
    && ["A+", "A", "A-", "B+", "B"].includes(s.grade) && s.units > 0 && !stakeExpired(r) && !s.hold && !s.std && !s.letter_held && !s.chance_withheld && !r.extra && r.state?.kind === "ok"
    && (r.market?.line_type || "standard") === "standard" && o.over?.offered && o.under?.offered && slipOffer(r)
    && !(r.inventory_only && (r.view_only || !r.history?.l10 || !/^(nba|nfl):espn:\d+$/.test(String(r.event?.id))))); };
  const adviceBlocked = (r) => ["cs2_history", "missing_history", "pair_research", "unmatched_forecast", "model_zero"].includes(r?.scout?.no_stake) || !!(r?.scout?.sizing && r.scout.no_stake) || (gaBlocked(r) && !(newerGen(r) && layerLeg(r)) && !boardGen(r));
  // A verified Board allocation can be tracked personally. The separate
  // Auto-build check still requires model funding for these offers.
  const autoBlocked = (r) => adviceBlocked(r) || (R.me?.features?.selection_price === true && r?.scout?.stake_basis === "board" && r.scout.units_model === 0);
  /* ab-page-0101 (features.ab_letters; rollback SCOUT_AB_LETTERS_0101=0). Auto-build's pool takes a letter that the offered-price check alone
     put at 0U (slip_quality.price_zero) and a stake the board itself gives. The page refused both, so it threw away slips the server had
     made. The same rule here, for Auto-build only: alerts, highlights, a member's own add and every stake read keep their own checks, and
     every hold, other 0U and closed offer stays out. The server's recheck decides after this. */
  const PRICE_ZERO = ["price_pending", "entry_price", "model_hold"];
  const ZERO_HELD = ["hold", "std", "letter_held", "chance_withheld", "source_hold", "reliability", "uncalibrated", "unavailable", "side_unavailable", "shadow", "hltv_retry", "pb"];
  const priceZero = (r) => {
    const s = r?.scout, z = s?.sizing;
    if (R.me?.features?.ab_letters !== true || !isObj(z) || !PRICE_ZERO.includes(s.no_stake) || z.version !== "value-1" || z.reason !== s.no_stake || z.side !== s.side
        || s.ap || s.pe === false || ZERO_HELD.some((k) => s[k]) || s.offer_fact?.actionable === false || typeof s.stake_reason !== "string") return false;
    const text = s.stake_reason.replace(/Stake 0U\.$/, "").trim();
    return s.no_stake === "model_hold" ? text === "The model allocated 0U to this line."
      : s.no_stake === "price_pending" ? text === "Check the exact entry payout before sizing this pick."
      : text.includes(" needs ") || text.includes(" does not clear ");
  };
  const genBlocked = (r) => {
    if (R.me?.features?.ab_letters !== true) return autoBlocked(r);
    if (!priceZero(r)) return adviceBlocked(r);
    const o = r.offer || {};
    if (started(r) || o.closed || o.suspended || o.locked || o.promotional || (o.expires_at != null && !(serverNow() < Date.parse(o.expires_at)))
        || ((r.scout.stake_basis === "board" || r.scout.stake_until != null) && !(Number.isFinite(r.scout.stake_until) && serverNow() < r.scout.stake_until * 1000))) return true;
    /* every other rule, asked as if the price check had not spoken */
    return adviceBlocked({ ...r, scout: { ...r.scout, no_stake: null, sizing: null, stake_basis: null, stake_until: null, units: r.scout.units > 0 ? r.scout.units : 0.5 } });
  };
  function addRefusal(rec, side, late) {
    if (rec.cs2_research_only) return rec.scout.hold.reason;
    const open = layerLeg(rec, late) || personal0u(rec);                /* et-1: the every-line layer's grade is a slip pick; each older reason below stays for every other row */
    if (!open && rec.scout?.ga && rec.slip_ok === false && rec.manual_track !== true) return 'Model grade only. This line is excluded from slips.';
    if (R.boards[rec.sport]?.refreshFailed || R.boards[rec.sport]?.error || R.boards[rec.sport]?.early || R.sharedEarly === rec.sport)
      return "Rechecking this line. Try again when the board reconnects.";
    if (!open && rec.inventory_only) return 'Line for research only. No tracked slip for this market.';
    if (!open && rec.scout?.chance_withheld && (rec.sport === 'soccer' || rec.sport === 'tennis'))
      return rec.scout.hold?.reason || 'This line is available for research only.';
    if (!open && rec.scout?.reliability && rec.scout.hold?.reason) return rec.scout.hold.reason;
    if (!open && rec.research_only && !rec.slip_ok && rec.sport === 'dota') return 'View only.';     /* dw-1211: Dota letters are live; never "needs a released forecast" */
    if (!open && rec.research_only && !rec.slip_ok && rec.manual_track !== true) return 'This prop has verified history; tracked slips need a released forecast and settlement rules.';
    if (started(rec)) return `${startWord(rec)}.`;
    if (!slipOffer(rec)) return `${rec.offer.platform_label} is shown for comparison. Slips cover PrizePicks and Underdog.`;
    if (oneSided(rec)) return oneSidedNote(rec);
    if (!open && rec.sport==='soccer' && rec.offer.platform==='underdog' && (!rec.offer.over.offered || !rec.offer.under.offered)) return 'One side offered. Open this line in Underdog instead.';
    if (!side) return "Choose a side first.";
    if (!rec.offer[side]?.offered) return `${cap(side)} is not offered on ${rec.offer.platform_label}.`;
    if (held(rec)) return "The grade on this line is held.";
    const same = T.legs.find((l) => l.player_key === rec.player.key && l.stat === rec.market.stat && l.period === rec.market.period && l.book === rec.offer.platform && l.event_id === rec.event.id);
    if (same && !(same.side === side && same.line === rec.offer.line)) return `Conflict: ${cap(same.side)} ${same.line} on this prop is already on your ${rec.offer.platform_label} entry.`;
    /* sq-1 adder: one leg per player on an entry. PrizePicks counts a player once; Underdog refuses the same side and publishes nothing on both sides */
    const twin = !same && T.legs.find((l) => l.book === rec.offer.platform && l.sport === rec.sport && l.player_key === rec.player.key);
    if (twin) return `${rec.player.name} is already on your ${rec.offer.platform_label} entry (${cap(twin.side)} ${twin.line} ${twin.stat_label}, ${twin.period_label}). One leg per player: remove that pick first.`;
    if (T.legs.length >= MAX_LEGS && !same) return `A slip holds ${MAX_LEGS} picks.`;
    return null;
  }
  /* Facts about one leg against the rest of its entry, shown at once on the slip (the server's check stays the authority). */
  function legNotes(l, once) {
    const out = [], match = once ? T.legs.filter((o) => o.book === l.book && o.sport === l.sport && o.event_id === l.event_id) : null;
    T.legs.forEach((o) => {
      if (o.id === l.id || o.book !== l.book || o.sport !== l.sport) return;
      if (o.player_key === l.player_key) out.push(`${o.player} is on this entry twice. One leg per player.`);
      else if (once) return;
      else if (o.event_id === l.event_id) out.push(`Same match as ${o.player}: results can move together.${l.book === "prizepicks" && o.team !== l.team && !R.me?.features?.build_modes?.pair_sports?.prizepicks?.includes(l.sport) ? " PrizePicks keeps its same-match limits in its app; Grader does not offer opposing players here." : ""}`);
    });
    /* on the slip a match says it once, under its first pick, with every other name in it (launch 2.11) */
    if (once && match[0].id === l.id) {
      const mates = match.filter((o) => o.player_key !== l.player_key), names = [...new Set(mates.map((o) => o.player))];
      const told = freshCheck()?.entries[l.book]?.problems?.some((x) => /same-match limits/.test(x.text));      /* the entry itself says it already */
      const apart = !told && l.book === "prizepicks" && new Set(match.map((o) => o.team)).size > 1 && !R.me?.features?.build_modes?.pair_sports?.prizepicks?.includes(l.sport);
      if (names.length) out.push(`Same match as ${names.length > 1 ? names.slice(0, -1).join(", ") + " and " : ""}${names[names.length - 1]}: results can move together.${apart ? " PrizePicks keeps its same-match limits in its app; Grader does not offer opposing players here." : ""}`);
    }
    return [...new Set(out)];
  }
  /* qol-1223: the small helps are on (SCOUT_QOL_1223), on the v3 pages only */
  const qol = () => R.me?.features?.qol === true && !!document.documentElement.dataset.uiV3;
  const putBack = (leg, at) => {                                 /* a pick returns to its own place, unless the slip has since taken it, its player or its room */
    if (T.legs.some((l) => l.id === leg.id)) return;
    if (T.legs.some((l) => l.book === leg.book && l.sport === leg.sport && l.player_key === leg.player_key)) { say(`${leg.player} is already on your slip.`); return; }
    if (T.legs.length >= MAX_LEGS) { say(`A slip holds ${MAX_LEGS} picks.`); return; }
    T.legs.splice(Math.min(at, T.legs.length), 0, leg);
    slipChanged();
    say(`${leg.player} is back on your slip.`);
  };
  function dropLeg(id) {                                          /* the x on a pick: says what went, with an Undo */
    const at = T.legs.findIndex((l) => l.id === id), leg = T.legs[at];
    removeLeg(id);
    if (leg && qol()) say(`Removed ${leg.player} ${cap(leg.side)} ${leg.line}`, () => putBack(leg, at));
  }
  // Only an explicit board or card choice in this page establishes manual origin.
  // The pick carries a small seal of that choice (who, exactly what, until when), so the member's own pick is still theirs after a
  // reload. A generated pick has none, and a changed line, another member or an ended price breaks it: then the stricter check runs.
  const handPicked = new WeakMap();
  const choiceIdentity = l => JSON.stringify([wireLeg(l), l.key, l.player_key, l.stat, l.period, l.start_utc, l.pick_multiplier, l.shown_side]);
  /* 53 bits of the member, the choice and its end: the saved slip stays small and holds no account name */
  function handSeal(l, end) {
    const text = [R.me.member, end, choiceIdentity(l)].join("\n");
    let a = 0xdeadbeef, b = 0x41c6ce57;
    for (let i = 0; i < text.length; i++) { const c = text.charCodeAt(i); a = Math.imul(a ^ c, 2654435761); b = Math.imul(b ^ c, 1597334677); }
    a = Math.imul(a ^ (a >>> 16), 2246822507) ^ Math.imul(b ^ (b >>> 13), 3266489909);
    b = Math.imul(b ^ (b >>> 16), 2246822507) ^ Math.imul(a ^ (a >>> 13), 3266489909);
    return (4294967296 * (2097151 & b) + (a >>> 0)).toString(36);
  }
  function chosenLeg(rec, side, manual, addedAt) {
    const l = makeLeg(rec, side, addedAt);
    if (manual === true && R.me?.member) {
      const end = bookLineEnd(l, rec);
      handPicked.set(l, { member: R.me.member, identity: choiceIdentity(l), end });
      if (Number.isFinite(end)) l.hand = { id: handSeal(l, end), end };
    }
    return l;
  }
  /* what proves this member chose this pick by hand: {end}, or null. An object of this page answers for itself; only a saved one is read by its seal */
  function handProof(l) {
    if (!l || l.gen || !R.me?.member) return null;
    const p = handPicked.get(l);
    if (p) return p.member === R.me.member && p.identity === choiceIdentity(l) ? p : null;
    return isObj(l.hand) && Number.isFinite(l.hand.end) && l.hand.id === handSeal(l, l.hand.end) ? l.hand : null;
  }
  /* one leg per player: when the pick already there is the only thing in the way, the refusal carries a Swap */
  function swapOffer(rec, side, manual) {
    if (!qol()) return undefined;
    const find = () => T.legs.findIndex((l) => l.book === rec.offer.platform && l.sport === rec.sport && l.player_key === rec.player.key), at = find(), all = T.legs;
    if (at < 0) return undefined;
    T.legs = all.filter((l, i) => i !== at);
    const why = addRefusal(rec, side);
    T.legs = all;
    if (why) return undefined;
    return () => {
      const i = find(), old = T.legs[i];
      if (i < 0) { addLeg(rec, side, manual); return; }
      if (old.id !== all[at].id || started(rec)) { say("Your slip changed. Review it and try again."); return; }
      const next = chosenLeg(rec, side, manual), same = old.stat === next.stat && old.period === next.period;
      T.legs = T.legs.map((l, j) => (j === i ? next : l));
      slipChanged();
      const words = (l) => same ? `${cap(l.side)} ${l.line}` : l.stat === next.stat && l.stat === old.stat ? `${l.stat_label}, ${l.period_label}` : l.stat_label;
      say(`Swapped ${words(old)} for ${words(next)}`, () => {
        if (!T.legs.some((l) => l.id === next.id)) return;
        T.legs = T.legs.map((l) => (l.id === next.id ? old : l));
        slipChanged();
      });
    };
  }
  function addLeg(rec, side, manual = false) {
    const why = addRefusal(rec, side);
    if (why) { const swap = swapOffer(rec, side, manual); say(why, swap, "Swap"); return false; }
    const id = legId(rec, side);
    if (T.legs.some((l) => l.id === id)) return true;
    const leg = chosenLeg(rec, side, manual);
    T.legs.push(leg);
    T.justAdded = { key: rec.key, book: rec.offer.platform, at: Date.now(), press: T.press };   /* hub revealSlip: a double tap is one add */
    slipChanged();
    const notes = legNotes(leg);
    /* journey 2026-11-30: the add carries its own Undo (8 s, the T10 toast) that removes exactly this pick. The v3 board's Undo pressed
       the row's Add again, which only revealed the slip, and after a card add it could act on another row. v3 only: the page that offers it. */
    say(`Added ${rec.player.name} ${cap(side)} ${rec.offer.line} to your slip.${notes.length ? " " + notes[0] : ""}`, document.documentElement.dataset.uiV3 ? () => removeLeg(id) : undefined);
    return true;
  }
  /* sq-1 (slip_quality.py): the server ranks legs by their settled band record and builds each slip for the best all-hit chance,
     one leg per match, never repeating a prop when asked. This page maps each leg to the board record it already holds, rechecks
     every slip, and asks again without a leg that fails (at most GEN_ROUNDS asks, GEN_CHECKS rechecks). Nothing is invented here.
     2026-12-17: a slip that passed is kept. A later ask spends its rechecks on the missing slips only, and an ask or recheck the server
     refuses ends the batch with the slips that passed and the reason the rest are missing. tracked(leg): whether the member already
     tracks that prop (hub: C.trackedProps); recheck refuses it, so it is left out before one is spent. */
  const GEN_ROUNDS = 3, GEN_CHECKS = 16;
  /* why the builder refuses these settings, in one sentence, or null: said before any control is set too (hub: genieBuild) */
  function entryIssue({platform, count, size, entryType, mix, games}) {
    if (!PLATFORMS[platform] || !Number.isInteger(count) || count < 1 || count > 12 || !Number.isInteger(size) || size < 2 || size > 6)
      return ("Choose 1–12 slips and 2–6 picks per slip.");
    if (platform === "underdog" && entryType === "flex" && size < 3) return ("Underdog Flex needs at least 3 picks.");
    if (platform === "prizepicks" && entryType === "flex" && size < 3) return ("PrizePicks Flex needs at least 3 picks.");   /* W9: the server refuses it too */
    if (platform === "underdog" && mix === "mixed") return ("Underdog does not publish mixed-sport entries. Choose PrizePicks or one sport.");
    if (platform === "prizepicks" && games === "stacks") return ("PrizePicks keeps its same-match limits in its app. Same-match legs are built on Underdog only.");
    if (!PLATFORMS[platform].types.some((t) => t[0] === entryType)) return ("Choose a supported entry type.");
    return null;
  }
  async function generateBatch(_records, opts, progress, tracked, viewRows=null) {
    const {platform, count, size, entryType, mix, games} = opts;
    const issue = entryIssue(opts);
    if (issue) throw new Error(issue);
    /* audit 2026-11-28: a leg the page could not map (its board copy is older than the server pool) or one that failed only because the
       page's copy was out of date (moved / display_mismatch: the swap codes) is re-asked once after the board reloads instead of being
       left out for the whole batch; it is left out only if it fails again on the reloaded board. */
    const exclude = new Set(), stale = new Set();
    const staleOnly = (chk) => (chk?.problems || []).length > 0 && chk.problems.every((p) => p.swap && (p.code === "moved" || p.code === "display_mismatch"));
    let checks = 0, last = null, picked = [], note = "", stopped = "", reloaded = false;
    /* what the member's reuse rule counts across the batch; the pick of "Build around a pick" is on every slip by request */
    const isAnchor = (l) => !!opts.around && [l.sport, l.book, l.row_id].join("|") === opts.around;
    const reuseOf = (legs) => legs.filter((l) => !isAnchor(l)).map((l) => opts.noRepeatPlayers ? [l.sport, l.player_key].join("|") : [l.sport, l.event_id, l.player_key, l.stat, l.period].join("|"));
    const setOf = (legs) => legs.map((l) => l.id).sort().join("\n");
    const fits = (legs) => !picked.some((s) => setOf(s.legs) === setOf(legs))
      && !((opts.noRepeatProps || opts.noRepeatPlayers) && reuseOf(legs).some((k) => picked.some((s) => reuseOf(s.legs).includes(k))));
    for (let round = 0; round < GEN_ROUNDS; round++) {
      /* repeats allowed: the same batch size again (its other slips stand in for the missing ones); no repeats: only the missing slips,
         with the kept slips' own legs left out */
      const lean = picked.length && (opts.noRepeatProps || opts.noRepeatPlayers);
      const out = [...exclude, ...(lean ? picked.flatMap((s) => s.legs.filter((l) => !isAnchor(l)).map((l) => [l.book, l.row_id, l.side].join("|"))).filter((k) => !exclude.has(k)) : [])];
      const q = new URLSearchParams({ platform, type: entryType, slips: String(lean ? count - picked.length : count), picks: String(size), sports: opts.sports.join(","), mix, games,
        repeats: opts.noRepeatPlayers ? "players" : opts.noRepeatProps ? "none" : "allow", lines: opts.lines || "no_goblins", research: opts.research ? "1" : "0", side: opts.side || "any", awp_hs: opts.awpHs === "allow" ? "allow" : "out" });
      if (out.length) q.set("exclude", out.slice(0, 60).join(","));
      if (Array.isArray(opts.stats) && opts.stats.length) q.set("stats", opts.stats.slice(0, 200).join(","));   /* member market filter */
      if (opts.mode) { q.set("mode", opts.mode); for (const k of ["window", "game", "around"]) if (opts[k]) q.set(k, String(opts[k])); }   /* bm-1 */
      let doc;
      /* a build that is still running says so, and says for how long it will be waited for (api: 45 s), instead of ending as an error */
      const slow = progress ? [setTimeout(() => progress("Still building from the current lines…"), 6000),
        setTimeout(() => progress("Still building. A large board is being read; Grader waits up to 45 seconds for it."), 18000)] : [];
      try { if (opts.source === 'ev') {
        for (const [k,v] of new URLSearchParams(opts.evQuery || '')) q.set(k,v);
        q.set('app',platform);q.set('entry',entryType);q.set('n',String(size));
      }
      if (viewRows) {
        if (opts.mode || opts.source === 'ev' || !viewRows.length) throw new Error('Select lines from a single view.');
        doc = await api('generate-view?' + q.toString(), {rows:viewRows});
        if (doc?.view?.requested !== viewRows.length) throw new Error('Cannot verify the selected lines. Refresh the board.');
        const here = new Set(viewRows.map(row => JSON.stringify(row)));
        if (!Array.isArray(doc.slips) || doc.slips.some(s => !s.legs?.length || s.legs.some(l =>
            l.book !== platform || !here.has(JSON.stringify([l.sport,l.row_id,l.revision,l.read_rev,l.side,l.line])))))
          throw new Error('One or more lines have changed. Refresh the board to build again.');
      } else doc = await api((opts.source === 'ev' ? 'ev-slips?' : 'generate?') + q.toString()); }
      catch (e) {
        slow.forEach(clearTimeout);
        if (picked.length) { stopped = e.status === 429 ? "Grader builds a limited number of batches a minute. Generate again in a minute for the rest." : "Grader could not build the rest just now. Generate again for the rest."; break; }
        if (e.doc && e.doc.error && e.status === 400) throw new Error(e.doc.error); throw e;
      }
      slow.forEach(clearTimeout);
      /* bm-1: an answer that is not this build's is never shown as if it were */
      if (opts.mode && doc.mode?.id !== opts.mode && picked.length) { stopped = "That build is not available right now."; break; }
      if (opts.mode && doc.mode?.id !== opts.mode) throw new Error("That build is not available right now, so nothing was built. " + (IN_APP ? "Choose another build." : "Refresh the page or choose another build."));
      last = doc; let failed = false;
      for (const s of doc.slips || []) {
        if (picked.length >= count) break;
        const recs = s.legs.map((l) => {
          const r = R.boards[l.sport]?.recs?.get(offerKey(l.book, l.row_id));
          // An offer id can survive a move. A check of the replacement
          // would validate a different leg than Auto-build actually chose.
          if (!r || !Number.isFinite(l.line) || l.line !== r.offer.line || !r.offer[l.side]?.offered
              || (l.revision != null && r.offer.revision !== l.revision)
              || (l.read_rev != null && r.scout?.read_rev !== l.read_rev)
              || (l.event != null && String(l.source_event ?? l.event) !== String(r.event.id))
              || (l.stat != null && l.stat !== r.market.stat)
              || (l.period != null && l.period !== r.market.period)
              || (l.player_key != null && l.player_key !== r.player.key)
              || r.scout?.chance_withheld || (R.me?.features?.ga_guards ? genBlocked(r) : stakeExpired(r))) return null;
          return r;
        });
        if (recs.some((r) => !r)) {                       /* the page's board copy is older than the server's: reload, then ask again */
          s.legs.forEach((l, i) => { if (!recs[i]) { const k = [l.book, l.row_id, l.side].join("|"); if (reloaded && stale.has(k)) exclude.add(k); else stale.add(k); } });
          note = "A line or forecast changed during generation. Only matching legs were kept.";
          failed = true; continue;
        }
        const legs = recs.map((r, i) => makeLeg(r, s.legs[i].side));
        if (!fits(legs)) continue;
        const mine = tracked ? s.legs.filter((l, i) => tracked(legs[i])) : [];
        if (mine.some(isAnchor)) throw new Error("You already track that pick, so it cannot go on new slips. Choose another one to build around.");
        if (mine.length) {                                /* the recheck would refuse it: ask again without that prop instead */
          mine.forEach((l) => exclude.add([l.book, l.row_id, l.side].join("|")));
          note = "You already tracked one of those picks."; failed = true; continue;
        }
        if (checks >= GEN_CHECKS) { stopped = "The server could not finish checking more combinations."; break; }
        checks++;
        progress?.(`Checking slip ${picked.length + 1} of ${count}…`);
        let c;
        try { c = await api("recheck", { idem: idem(), automated: true, legs: legs.map(wireLeg), entry_types: { [platform]: entryType } }); }
        catch (e) { if (!picked.length) throw e; stopped = e.status === 429 ? "Grader checks a limited number of slips a minute. Generate again in a minute for the rest." : "The server could not finish checking more combinations."; break; }
        const bad = s.legs.filter((l, i) => !c.legs?.[legs[i].id]?.ok);
        if (bad.length || !c.entries?.[platform]?.ok) {
          (bad.length ? bad : s.legs).forEach((l) => {
            const k = [l.book, l.row_id, l.side].join("|"), chk = c.legs?.[legs[s.legs.indexOf(l)].id];
            if (bad.length && staleOnly(chk) && !(reloaded && stale.has(k))) stale.add(k); else exclude.add(k);
          });
          note = (bad.length ? c.legs?.[legs[s.legs.indexOf(bad[0])].id]?.problems?.[0]?.text : c.entries?.[platform]?.problems?.[0]?.text) || "Some current offers failed recheck.";
          failed = true; continue;
        }
        const meta = s.legs.map((l) => ({ rank: l.rank, ...(l.no_record ? { no_record: true } : {}), research: !!l.research, line_type: l.line_type, ...(l.source_event && l.event ? { group_event: l.event } : {}) }));
        /* R1 2026-11-30: the start / lock time the server built with backs up the board copy's, so a saved leg always knows when it starts */
        legs.forEach((l, i) => { if (typeof s.legs[i].start === "string" && Number.isFinite(Date.parse(s.legs[i].start))) l.start_utc = s.legs[i].start; });
        picked.push({ id: idem(), legs: legs.map((l, i) => Object.assign(l, { gen: meta[i] })), checked_at: (c && c.checked_at) || new Date().toISOString(), entry_type: entryType, platform,
          // A successful line recheck does not turn a research draft into a staked entry.
          ...(isObj(s.decision) ? { decision: s.decision } : {}),
          why: s.why, all_hit: s.all_hit == null ? null : s.all_hit, payout: s.payout ? { multiple: s.payout.multiple, entry_type: s.payout.entry_type } : null,
          ev: s.ev || null, same_match: !!s.same_match,
          ...(Array.isArray(s.pairs) && s.pairs.length ? { pairs: s.pairs.slice(0, 4).map((p) => String(p.text)), pair_n: s.pairs.length, payout_note: s.payout_note || null } : {}),   /* bm-1 */
          /* ar-r2 glue (2026-11-30): the server's per-slip price expiry (ev-slips only; null on plain generate) reaches upgrade-ev.js */
          expires_at: s.expires_at || null });
      }
      if (stopped || !failed || picked.length >= count) break;
      await Promise.allSettled(opts.sports.map((sp) => loadBoard(sp, true)));
      reloaded = true;
      /* a kept slip whose line or offer changed on the reloaded board is not kept: it is asked for and checked again */
      picked = picked.filter((s) => s.legs.every((l) => { const r = R.boards[l.sport]?.recs?.get(offerKey(l.book, l.row_id)); return !r || (r.offer.line === l.line && r.offer.revision === l.rev); }));
    }
    const missing = count - picked.length;
    const said = last && typeof last.note === "string" ? last.note.slice(0, 600) : "";      /* gen-1: the server's one sentence on a ticked sport that came up short */
    const short = missing > 0 ? (stopped ? `${missing} of ${count} slips ${missing === 1 ? "is" : "are"} missing. ${stopped}` : note || (last && last.shortage) || "Fewer valid slips than asked with these settings.") : "";
    /* R1 2026-11-30: built_at is the SERVER's build time and snapshots the board build each sport's pool came from, both kept with the
       saved batch so its status (batchStatus) never rests on this device's clock. created_at stays for batches saved before. */
    const P = last && last.pool;
    return { version: 1, generator: last ? last.version : null, created_at: new Date().toISOString(), built_at: (last && typeof last.built_at === "string") ? last.built_at : null,
      snapshots: P && isObj(P.snapshots) ? P.snapshots : null, options: opts, slips: picked, note: said && !picked.length ? said : [short, said].filter(Boolean).join(" "), ...(said ? { said } : {}), ...(!picked.length && last?.mode?.other_app ? { otherApp: last.mode.other_app } : {}), ...(!picked.length && last?.mode?.blocked ? { blocked: String(last.mode.blocked) } : {}),
      pool: P ? { legs: P.legs, matches: P.matches, markets: P.markets || [], ...(isObj(P.excluded) ? { excluded: P.excluded } : {}), ...(Array.isArray(P.unavailable) ? { unavailable: P.unavailable } : {}),
        ...(Array.isArray(P.stages) ? { stages: P.stages } : {}), ...(isObj(P.eligible) ? { eligible: P.eligible } : {}) } : null };
  }
  /* the member's open tracked props as a test for generateBatch: the receipt and the leg name the player, stat, maps, matchup and platform
     from the same board record, so only exact equals match (workspace_api._same_prop's rule). Receipts that cannot be read: no test, and
     the recheck still refuses a tracked prop. */
  async function trackedProps() {
    if (!mineDoc()) await loadMine();
    const key = (player, stat, period, matchup, platform) => JSON.stringify([player, stat, period, matchup, platform]);
    const open = new Map((mineDoc()?.receipts || []).filter((r) => r.status === "pending").map((r) => [key(r.player, r.stat_label, r.period_label, r.matchup, r.platform), Date.parse(r.start_utc || "")]));
    if (!open.size) return null;
    return (l) => {
      const k = key(l.player, l.stat_label, l.period_label, l.event_label, l.book);
      return open.has(k) && !(Math.abs(open.get(k) - Date.parse(l.start_utc || "")) > 6 * 3600000);       /* a rematch is another prop */
    };
  }
  /* R1 2026-11-30: THE answer shape of checkGenerated / openGenerated / useGenerated (web/upgrade-ev.js and the hub read it). Each returns
     it when the slip passes; on a refusal, or when the check itself fails, each THROWS an Error whose .check is this object (a failed
     request's .status / .doc stay on the error as before). Nothing here changes a chance, side or stake: it only names what the server found.
       { ok:         true when every leg and the platform entry passed,
         transport:  true when the check did not answer (network, 429, 5xx): nothing is known about the legs, so nothing is marked,
         doc:        the server's recheck document, or null on a transport failure
                     ({checked_at, snapshot_at, ttl_s, legs: {<leg id>: {ok, problems: [{code, text}], current}}, entries: {<platform>: {ok, problems}}}),
         checked_at: the server's time of the check (ISO) or null,
         entry:      doc.entries[slip.platform] or null,
         legs:       {<leg id>: {state, code, text, from, to}}  state: "unchanged" | "started" | "withdrawn" | "moved" | "side" | "refused" | "retry"
                     (from / to: the line at generation and the line now, on "moved" only),
         changed:    [{id, player, state, code, text, from, to}] every leg whose state is not "unchanged", in slip order,
         text:       the first problem in member words, or "" }                                                                          */
  const LEG_STATE_ORDER = ["started", "withdrawn", "side", "moved", "refused", "retry"];
  /* a problem the server marks retry (board_failed, retry, grade_held, stale quote) says nothing about the leg itself: it is never shown as a change */
  const LEG_STATE_OF = { locked: "started", gone: "withdrawn", side: "side", moved: "moved", display_mismatch: "moved", retry: "retry", board_failed: "retry", grade_held: "retry", stale: "retry" };
  function checkResult(slip, doc, transport) {
    const out = { ok: false, transport: !!transport, doc: doc || null, checked_at: (doc && doc.checked_at) || null, entry: (doc && doc.entries && doc.entries[slip.platform]) || null, legs: {}, changed: [], text: "" };
    if (!doc) return out;
    for (const l of slip.legs || []) {
      const c = doc.legs && doc.legs[l.id];
      if (!c) continue;
      let st = "unchanged", why = null;
      for (const pr of c.problems || []) {
        const s2 = pr.retry ? "retry" : LEG_STATE_OF[pr.code] || "refused";
        if (st === "unchanged" || LEG_STATE_ORDER.indexOf(s2) < LEG_STATE_ORDER.indexOf(st)) { st = s2; why = pr; }
      }
      if (st === "unchanged" && !c.ok) st = "refused";
      const now = c.current && isNum(c.current.line) ? c.current.line : null, lineMoved = st === "moved" && now != null && now !== l.line;
      /* from / to only when the LINE itself moved; a changed offer or chance at the same line keeps the server's own words */
      const row = { state: st, code: why ? why.code : null, text: why ? String(why.text || "") : "", from: lineMoved ? l.line : null, to: lineMoved ? now : null };
      out.legs[l.id] = row;
      if (st !== "unchanged") out.changed.push(Object.assign({ id: l.id, player: l.player }, row));
    }
    const legsOk = (slip.legs || []).every((l) => doc.legs && doc.legs[l.id] && doc.legs[l.id].ok);
    out.ok = legsOk && !!(out.entry && out.entry.ok);
    out.text = out.changed.length ? out.changed[0].text : out.entry && !out.entry.ok ? String(((out.entry.problems || [])[0] || {}).text || "") : "";
    return out;
  }
  async function recheckSlip(slip, legs, types, draft) {
    let doc;
    // Loading a generated slip retains the member's other platform draft.
    // Only the generated legs require an automated eligibility check.
    const automated = draft?.automated ?? (legs.length === slip.legs.length ? true : slip.legs.map(l => l.id));
    try { doc = await api("recheck", { idem: idem(), automated, legs: legs.map(wireLeg), entry_types: types }); }
    catch (e) { e.check = checkResult(slip, null, true); throw e; }
    return checkResult(slip, doc, false);
  }
  const refusal = (res, fallback) => { const e = new Error(res.text || fallback); e.check = res; return e; };
  /* R1 2026-11-30: a saved Auto-build batch's status, from what this page already holds (the boards it has loaded, the server's
     clock, the saved start times and any recheck answer of this visit) - never a new request, never a guess.
     -> { state, legs: {<leg id>: {state, text, from, to}}, slips: [{state, started, legs}], started, total, built_at, recheck_in }
     Leg state: "started" (its start / lock time has passed by the server's clock, or the board / recheck says so), "withdrawn"
     (the server's recheck said the line is gone; a row missing from this page's board alone is never called withdrawn: it can be a
     feed outage), "side" (the side is no longer offered), "moved" (from -> to), "refused" (another recheck refusal, its own words),
     "unchanged" (a loaded row or a recheck says so), "unknown" (nothing on hand says either way: shown as nothing).
     Batch / slip state: "historical" every leg started; "partly_started" some started; "current" no leg started, every leg has a
     start time, the server built the batch at most CURRENT_MS ago and nothing changed; otherwise "needs_recheck" (a batch saved
     before batches carried the server's build time counts here, never as historical by inference). */
  const CURRENT_MS = 10 * 60000;
  function batchStatus(b, now, checks) {
    now = Number.isFinite(now) ? now : serverNow();
    const built = Date.parse((b && b.built_at) || ""), legsOut = {}, slips = [];
    let nStarted = 0, total = 0, changed = 0, untimed = 0, next = Infinity;
    for (const [i, s] of ((b && b.slips) || []).entries()) {
      const chk = checks && checks[i], sl = { state: null, started: 0, legs: {} };
      for (const l of s.legs || []) {
        total++;
        const t = Date.parse(l.start_utc || ""), r = R.boards[l.sport] && R.boards[l.sport].recs.get(offerKey(l.book, l.row_id));
        const row = r && r.event.id === l.event_id ? r : null, got = chk && !chk.transport && chk.legs && chk.legs[l.id];
        let st = "unknown", from = null, to = null;
        const rowAt = row ? Date.parse(row.event.lock_utc || row.event.start_utc || "") : NaN;      /* the row's start by the SERVER's clock too */
        /* combined-1204 review: a leg whose live record withholds its chance (held since generation) is refused here, before
           any recheck: the slip reads needs_recheck and the hub / EV cards print no chance for it (owner: no unsupported
           percentage on held rows, Auto-build included). The held line keeps its line and the hold reason. */
        const held = !!(row && row.scout && row.scout.chance_withheld);
        const timed = row?.scout?.stake_basis === "board" || row?.scout?.stake_until != null;
        const terms = R.me?.features?.draft_terms === true ? draftInfo(l, now) : null;
        if (terms?.until > now) next = Math.min(next, terms.until);
        if ((Number.isFinite(t) && t <= now) || (row && (row.event.status === "started" || (Number.isFinite(rowAt) && rowAt <= now))) || (got && got.state === "started")) st = "started";
        else if (held || (timed && !priceZero(row) && stakeExpired(row)) || (row && R.me?.features?.ga_guards && genBlocked(row))) st = "refused";
        else if (terms && terms.state !== "unchanged" && (!got || got.state === "unchanged" || got.state === "retry")) {
          st = terms.state === "retry" ? "refused" : terms.state;
          if (st === "moved" && row && row.offer.line !== l.line) { from = l.line; to = row.offer.line; }
        }
        else if (terms && (chk?.transport || got?.state === "retry")) st = "refused";
        else if (got && got.state === "retry") st = "unknown";      /* the server could not check this leg: nothing is claimed either way */
        else if (got) { st = got.state; from = got.from; to = got.to; }
        else if (row) {
          if (row.offer.line !== l.line) { st = "moved"; from = l.line; to = row.offer.line; }
          else if (row.offer.revision !== l.rev) st = "moved";
          else if (!(row.offer[l.side] && row.offer[l.side].offered)) st = "side";
          else st = "unchanged";
        }
        if (!Number.isFinite(t)) untimed++; else if (t > now) next = Math.min(next, t);
        const text = st === "started" ? "Started" : st === "withdrawn" ? "No longer on the board" : st === "side" ? `${cap(l.side)} no longer offered`
          : st === "moved" ? (from != null && to != null ? `Line moved ${from} → ${to}` : (got && got.state === "moved" && got.text) || "Offer changed since generation")
          : st === "refused" ? (held ? ((row.scout.hold && (row.scout.hold.reason || row.scout.hold.short)) || "Grader shows no chance on this line") : (got && got.text) || "Did not pass recheck") : st === "unchanged" ? "Unchanged since generation" : "";
        legsOut[l.id] = sl.legs[l.id] = { state: st, text: st === "refused" && !held && terms?.why ? terms.why : text, from, to };
        if (st === "started") { nStarted++; sl.started++; } else if (st !== "unchanged" && st !== "unknown") changed++;
      }
      const n = (s.legs || []).length, changedHere = Object.values(sl.legs).some((x) => !["started", "unchanged", "unknown"].includes(x.state));
      sl.state = sl.started && sl.started === n ? "historical" : sl.started ? "partly_started" : changedHere ? "needs_recheck" : null;
      slips.push(sl);
    }
    const fresh = Number.isFinite(built) && now - built >= -60000 && now - built <= CURRENT_MS;
    const state = total && nStarted === total ? "historical" : nStarted ? "partly_started" : (!fresh || changed || untimed) ? "needs_recheck" : "current";
    for (const sl of slips) if (!sl.state) sl.state = state === "current" ? "current" : "needs_recheck";
    /* when to look again by itself: the next start, or the end of the current window (a client timer only, never a request) */
    const until = Math.min(next, state === "current" ? built + CURRENT_MS + 1000 : Infinity);
    return { state, legs: legsOut, slips, started: nStarted, total, built_at: Number.isFinite(built) ? b.built_at : null, recheck_in: Number.isFinite(until) ? Math.max(1000, until - now) : null };
  }
  async function useGenerated(slip, stillValid) {      /* -> the recheck answer (see checkResult); throws with .check on a refusal or a failed check */
    if(!slip||!Array.isArray(slip.legs)||slip.legs.some(l=>!cleanLeg(l)))throw new Error('This saved lineup is invalid. Generate again.');
    // Loading a generated entry creates new picks even if a caller reused objects from this draft.
    const before=sig(), proposed=[...T.legs.filter(l=>l.book!==slip.platform),...slip.legs.map(l=>({...l}))];
    if(proposed.length>MAX_LEGS)throw new Error('Your other platform entry leaves too little room. Remove picks there first.');
    const types={...T.types,[slip.platform]:slip.entry_type};
    let res;
    try{res=await recheckSlip(slip,proposed,types);}
    catch(err){if(typeof stillValid==='function'&&!stillValid())return null;throw err;}
    if(typeof stillValid==='function'&&!stillValid())return null;
    const doc=res.doc;
    if(sig()!==before)throw refusal(Object.assign({},res,{ok:false,text:'Your working draft changed. Review it and try again.'}),'');
    if(!res.ok)throw refusal(res,res.changed.length?'A line changed. Generate again.':'This entry no longer passes recheck.');
    T.legs=proposed;T.types=types;slipChanged();T.check=doc;T.checkSig=sig();T.checkErr=null;paintTray();
    return res;
  }
  function removeLeg(id) { T.legs = T.legs.filter((l) => l.id !== id); slipChanged(); }
  /* sq-1 adder: each leg's band record and the best replacement that fits the rest of its entry (slip_quality.advise). Read only:
     a replacement is applied only when the member presses Swap in, at the same position, so nothing is dropped or reordered. */
  async function runAdvice() {
    if (document.hidden) return;
    if (!T.legs.length) { T.advice = null; return; }
    const before = sig(), rule = (T.slipLines || "no_goblins") + "|" + (T.awpHs || "out");
    try {
      const doc = await api("slip-advice", { legs: T.legs.map((l) => Object.assign(wireLeg(l), { stat: l.stat, period: l.period, player_key: l.player_key,
        line_type: R.boards[l.sport]?.recs?.get(offerKey(l.book, l.row_id))?.market?.line_type || undefined })),
        entry_types: Object.fromEntries(entries().map((e) => [e.platform, typeOf(e)])), lines: T.slipLines || "no_goblins", awp_hs: T.awpHs === "allow" ? "allow" : "out" });
      if (sig() === before && rule === (T.slipLines || "no_goblins") + "|" + (T.awpHs || "out")) { T.advice = { sig: before, legs: Object.fromEntries((doc.legs || []).map((r) => [r.id, r])) }; paintTray(); }
    } catch (e) { /* advice is extra: the check stays the authority */ }
  }
  const scheduleAdvice = debounce(runAdvice, 900);
  async function replaceLeg(id) {
    const before = sig(), adv = T.advice && T.advice.sig === before ? T.advice.legs[id] : null, rep = adv && adv.replacement;
    if (!rep || !T.legs.some((l) => l.id === id)) return;
    await loadBoard(rep.sport);
    const i = T.legs.findIndex((l) => l.id === id);
    if (sig() !== before || i < 0 || !T.advice || T.advice.sig !== before) {
      say("Your slip changed. Review it and try again.");
      return;
    }
    const rec = R.boards[rep.sport]?.recs?.get(offerKey(rep.book, rep.row_id));
    if (!rec || started(rec)) { say("That line has left the board."); return; }
    if (stakeExpired(rec) || (gaGuards() && (adviceBlocked(rec) || !rec.offer[rep.side]?.offered || rec.scout?.offer_fact?.actionable === false))) {
      say("That replacement is no longer eligible. Refresh your slip."); return;
    }
    const old = T.legs[i], next = makeLeg(rec, rep.side);
    if (T.legs.some((l, j) => j !== i && (l.id === next.id || (l.book === next.book && l.sport === next.sport && l.player_key === next.player_key)))) { say(`${next.player} is already on your slip.`); return; }
    T.legs = T.legs.map((l, j) => (j === i ? next : l));
    slipChanged();
    say(`Swapped ${old.player} for ${next.player} ${cap(next.side)} ${next.line}.`);
  }
  const onSlip = (rec) => T.legs.some((l) => l.sport === rec.sport && l.key === rec.key && l.book === rec.offer.platform);

  const askCheck = () => api("recheck", { idem: idem(), legs: T.legs.map(wireLeg), entry_types: Object.fromEntries(entries().map((e) => [e.platform, typeOf(e)])) });
  async function runCheck() {
    if (!T.legs.length || T.checking) return;
    const before = sig();
    T.checking = true;
    if (R.me?.features?.draft_terms === true) {
      // A saved draft can reference another sport's unloaded board. Reuse
      // its existing single flight without holding up the server recheck.
      for (const sport of new Set(T.legs.filter(l => draftInfo(l).state === "retry").map(l => l.sport))) {
        if (R.boards[sport] && !R.boards[sport].busy) loadBoard(sport).catch(() => {});
      }
    }
    paintTray();
    try {
      const doc = await askCheck();
      if (sig() === before) { T.check = doc; T.checkSig = before; T.checkErr = null; }
      T.checkFails = 0;
    } catch (e) {
      T.checkErr = e.status === 429 ? "limit" : "down";
      /* qol-1223: a check that did not answer stayed that way until the member pressed Retry. Asked again after 15, 30, then every 60 s,
         and at once when the phone is back online or the page is looked at again (see the listeners in mountShell) */
      if (T.checkErr === "down") { T.checkFails = (T.checkFails || 0) + 1; T.checkNext = Date.now() + ([15, 30][T.checkFails - 1] || 60) * 1000 + Math.random() * 3000; }
    }
    T.checking = false;
    if (sig() !== before) scheduleCheck();
    paintTray();
    removeStarted();                                    /* a "started" answer clears that leg at once */
  }
  const scheduleCheck = debounce(runCheck, CHECK_DEBOUNCE);
  function slipPhase() {
    if (!T.legs.length) return "empty";
    if (T.checking && !freshCheck()) return "running";
    if (T.checkErr) return "down";
    return freshCheck() ? "fresh" : "running";
  }
  async function swapLeg(id) {
    const l = T.legs.find((x) => x.id === id), c = T.check && T.check.legs[id];
    if (l) await loadBoard(l.sport, true);
    const here = l && R.boards[l.sport].recs.get(offerKey(l.book, l.row_id)), named = !!(c && !c.ok && c.current);
    /* The server named a problem and the offer it has now: that one. Otherwise the button promised this same line, and the board was read again just now. */
    const same = here && here.offer.revision === l.rev && here.offer.line === l.line && legId(here, l.side) === l.id && here.offer[l.side]?.offered === true ? here : null;
    const cur = named ? R.boards[l.sport].recs.get(offerKey(l.book, c.current.row_id)) : same;
    if (!cur) {
      say(here && !named ? "This offer just changed. Check it before you use it." : "That offer has left the board.");
      if (here && !named) scheduleCheck();
      return;
    }
    T.legs = T.legs.map((x) => (x.id === id ? chosenLeg(cur, l.side, !!handProof(x), l.added_at) : x));   /* the member's own pick stays theirs at the new line */
    slipChanged();
    say(`Now ${cap(l.side)} ${cur.offer.line} at the current offer.`);
  }
  function safeBookLink(url,book){
    if(typeof url!=='string'||url.length>5000)return false;
    if(book==='prizepicks')return /^https:\/\/app\.prizepicks\.com\/board\?projections=\d{1,15}-[ou]-\d+(?:\.\d+)?(?:,\d{1,15}-[ou]-\d+(?:\.\d+)?){1,5}$/.test(url);
    return url==='https://app.underdogsports.com/pick-em/higher-lower/all/home'||
      /^https:\/\/underdogfantasy\.onelink\.me\/vgwg\?af_force_deeplink=true&af_dp=underdogfantasy%3A%2F%2Fmarket-details%2F[0-9a-f-]{36}(?:&af_web_dp=https%3A%2F%2Fapp\.underdogsports\.com%2Fpick-em%2Fhigher-lower%2Fall%2Ffeatured%3Fmatch_id%3D\d{1,12}%26match_type%3DGame)?$/.test(url);
  }
  function copyableBookLinks(dialog,book){
    // Only expose links already validated for this checked entry. A homepage is
    // not a prefilled slip; retain the anchor's original destination and label.
    for(const anchor of dialog.querySelectorAll('a[href]')){
      const url=anchor.getAttribute('href');
      if(!safeBookLink(url,book))continue;
      const button=document.createElement('button');
      button.type='button';button.className='u-btn';button.textContent='Copy link';
      button.setAttribute('aria-label','Copy link: '+anchor.textContent);
      const status=document.createElement('span');status.setAttribute('role','status');
      anchor.after(button,status);
      button.addEventListener('click',async()=>{
        button.disabled=true;
        try{await navigator.clipboard.writeText(url);status.textContent='Link copied';}
        catch(error){
          status.textContent='Select the link to copy manually.';
          let field=status.querySelector('input');
          if(!field){field=document.createElement('input');field.readOnly=true;field.setAttribute('aria-label','Book link');field.style.cssText='display:block;box-sizing:border-box;width:100%;min-width:0;margin-top:8px';status.append(field);}
          field.value=url;field.focus();field.select();
        }finally{button.disabled=false;}
      });
    }
  }
  function openLine(rec,side){
    if(rec&&rec.offer.platform==='underdog')return openBookLeg(makeLeg(rec,side),rec);
  }
  // Keep the original cutoff even when a later board moves the same row.
  // A saved slip may carry only the lock, while its game starts sooner.
  function bookLineEnd(l,source){
    const row=R.boards[l.sport]?.recs.get(offerKey(l.book,l.row_id));
    const times=[l.start_utc];
    for(const r of [source,row]){
      if(!r)continue;
      if(r.event.id!==l.event_id||r.offer.revision!==l.rev||r.offer.line!==l.line||started(r))return 0;
      times.push(r.event.start_utc,r.event.lock_utc,r.offer.expires_at);
    }
    return Math.min(...times.filter(t=>t!=null).map(t=>Date.parse(t)));
  }
  function watchBookLine(box,remaining,reason='This line has closed.'){
    const events=new AbortController(), signal=events.signal;
    let timer;
    function stop(){
      clearTimeout(timer);events.abort();box.remove();
    }
    function check(e){
      clearTimeout(timer);
      if(!box.open)return stop();
      const left=remaining();
      if(left>0){
        timer=setTimeout(check,Math.max(1,Math.min(2147483647,Math.ceil(left))));
        return;
      }
      if(e?.type==='click'){e.preventDefault();e.stopImmediatePropagation();}
      box.close();stop();say(typeof reason==='function'?reason():reason);
    }
    box.addEventListener('close',stop,{signal});
    box.addEventListener('click',check,{capture:true,signal});
    document.addEventListener('visibilitychange',check,{signal});
    window.addEventListener('pageshow',check,{signal});
    check();
  }
  async function openBookLeg(l,source){
    if(!l||l.book!=='underdog')return;
    const end=bookLineEnd(l,source);
    const remaining=()=>Math.min(end,bookLineEnd(l,source))-serverNow();
    if(!Number.isFinite(end)||!(end>serverNow()))return say('This line has closed.');
    try{
      const d=await api('book-line',{legs:[wireLeg(l)]});
      if(!(remaining()>0))return say('This line has closed.');
      if(!safeBookLink(d.url,'underdog'))throw Error('invalid link');
      if($('u-book-line')?.open)return;
      $('u-book-line')?.remove();
      const box=document.createElement('dialog');box.id='u-book-line';box.className='u-book-dialog';box.setAttribute('aria-label','Open book line');document.body.appendChild(box);
      box.innerHTML=`<form method="dialog"><button class="u-x" aria-label="Close book link">×</button></form><h2>${esc(l.player)}</h2><p>${cap(l.side)} ${esc(l.line)} ${esc(l.stat_label)} · ${esc(l.period_label)}</p><p>Choose the side in Underdog.</p><a class="u-btn u-gold" href="${esc(d.url)}" target="_blank" rel="noopener noreferrer">Open in Underdog</a>`;copyableBookLinks(box,"underdog");box.showModal();
      watchBookLine(box,remaining);
    }catch(e){say(e.status===409?'We could not verify this Underdog line. Refresh the board and check the current offer.':e.status===429?'Please wait a minute before opening another line.':'Could not open Underdog. Refresh and try again.');}
  }
  async function checkGenerated(slip){     /* -> the recheck answer (see checkResult); throws with .check on a refusal or a failed check */
    if(!slip||!Array.isArray(slip.legs)||!slip.legs.length)throw new Error('Generate a new slip first.');
    const res=await recheckSlip(slip,slip.legs,{[slip.platform]:slip.entry_type});
    if(!res.ok)throw refusal(res,'A line changed or is no longer available. Generate again.');
    return res;
  }
  // Recheck each member choice on Open. Generated or unrecognised legs, and a
  // saved pick whose price has ended, always retain the automated check. So does
  // a saved pick whose row the by-hand check would stop, when the row does not
  // say why itself (refusal): the server answers it.
  function draftOpenPlan(entry) {
    const legs = entry.legs, member = R.me?.member;
    const manual = (l) => {
      const proof = R.me?.member === member ? handProof(l) : null;
      return !!proof && (handPicked.has(l) || proof.end > serverNow());
    };
    const ends = new Map(legs.filter(manual).map(l => [l, handProof(l).end]));
    let chosen = [...ends.keys()];
    const end = Math.min(...legs.map(l => bookLineEnd(l)));
    const fit = (l, now) => {
      const info = draftInfo(l, now, true), r = info?.row;
      return !manual(l) || !r || ownShut(r, l) || info.withheld && !appOnly(r) ? null : info;
    };
    /* research_only alone is no reason here: it keeps a row from Grader's own picks. addRefusal says whether the member may hold it, and the
       server's check says whether it opens. What the row itself is stopped for, in its own words; "" for a clock, a price or a moved line */
    const said = (l, why) => `Not opened: ${l.player}. ${/[.!?]$/.test(why) ? why : why + "."} No picks were sent.`;
    function refusal() {
      for (const l of legs) {
        const b = R.boards[l.sport], r = b?.recs?.get(offerKey(l.book, l.row_id)), feed = b?.feeds?.[l.book]?.state;
        if (!b || b.error || b.refreshFailed || b.early || R.me?.member !== member || !handProof(l)) continue;
        if (!r && b.at && (!feed || feed === "ok")) return said(l, "This line is no longer on the board.");
        if (r && r.event.id === l.event_id && started(r)) return said(l, startWord(r));
        if (!r || r.offer.revision !== l.rev || r.offer.line !== l.line || !manual(l) || fit(l, serverNow())) continue;
        const o = r.offer, s = r.scout, own = addRefusal(r, l.side, true);
        const why = (o.closed || o.locked || o.suspended) && "This line is locked." || r.price_ladder_only && s.stake_reason || r.view_only && s.hold?.reason ||
          !(own && s.units > 0 && stakeExpired(r, true)) && own || s.hold?.reason || s.personal_side && s.stake_reason ||
          s.letter_held && "The grade on this line is held." || s.chance_withheld && "Grader shows no chance on this line.";
        if (why) return said(l, why);
      }
      return "";
    }
    /* small-1231: what refusal() leaves out, from the row on hand only: a line that moved, a price that ended, a line on hold. "" = not known */
    function cause() {
      const now = serverNow();
      if (!member || R.me?.member !== member || SESSION.ended || SESSION.changed) return "";
      for (const l of legs) {
        const b = R.boards[l.sport], r = b?.recs?.get(offerKey(l.book, l.row_id));
        if (!b || b.error || b.refreshFailed || b.early || !r || r.event.id !== l.event_id) continue;
        const o = r.offer, over = [Date.parse(o.expires_at || ""), r.inventory_until == null ? NaN : Number(r.inventory_until) * 1000].some(t => t <= now);
        const why = started(r) ? startWord(r)
          : o.line !== l.line ? (b.at && b.at + 240000 + SKEW > now && !over ? `This line moved from ${l.line} to ${o.line}.` : "This line moved.")
          : over ? "The price on this line has ended." : held(r) ? "This line is on hold." : o.revision !== l.rev ? "This offer changed." : "";
        if (why) return said(l, why);
      }
      return "";
    }
    function remaining(doc) {
      if (!member || R.me?.member !== member || SESSION.ended || SESSION.changed || legs.some(l => !T.legs.includes(l))) return 0;
      const now = serverNow();
      let until = Math.min(end, ...legs.map(l => bookLineEnd(l)), ...chosen.map(l => ends.get(l)));
      if (doc) {
        const checked = Date.parse(doc.checked_at);
        if (!isNum(doc.ttl_s) || doc.ttl_s <= 0 || checked > now + 60000) return 0;
        until = Math.min(until, checked + doc.ttl_s * 1000);
      }
      for (const l of chosen) {
        const info = fit(l, now);
        if (!info) return 0;
        const cur = doc?.legs?.[l.id]?.current;
        if (doc && (!cur || cur.row_id !== l.row_id || cur.rev !== l.rev || cur.line !== l.line ||
            (l.read_rev != null && cur.read_rev !== l.read_rev))) return 0;
        until = Math.min(until, info.until);
      }
      return Number.isFinite(until) ? until - now : 0;
    }
    /* just after a reload the board of a saved pick may still be on its way, and a stake the board gave ends within minutes: the next board
       renews it. null = every chosen pick can be judged now */
    function ready() {
      const wait = new Map();                                     /* sport -> true: a board just read is asked again */
      for (const l of chosen) {
        const b = R.boards[l.sport], i = draftInfo(l, serverNow(), true), over = i.row?.scout.units > 0 && stakeExpired(i.row);
        if (i.state === "retry" || over) wait.set(l.sport, wait.get(l.sport) || over || !!(b?.at && !b.recs?.has(offerKey(l.book, l.row_id))));
      }
      return wait.size ? Promise.allSettled([...wait].map(([s, again]) => loadBoard(s, again))) : null;
    }
    /* the boards are here: a saved pick the by-hand check would stop without a reason of its row goes to the strict one, which opens it or says why. A pick of this visit stays */
    function settle() { chosen = chosen.filter(l => handPicked.has(l) || fit(l, serverNow())); }
    return { get automated() { return !chosen.length || (chosen.length < legs.length && legs.filter(l => !chosen.includes(l)).map(l => l.id)); }, remaining, refusal, cause, ready, settle };
  }
  let openRun = null;
  function openGenerated(slip, stillValid) { return openChecked(slip, stillValid); }
  async function openChecked(slip, stillValid, draft){      /* -> the recheck answer once the book dialog is open; throws with .check (after saying why) otherwise */
    if(!slip)return null;
    if(T.openBusy&&(!openRun?.stillValid||openRun.stillValid()))return null;
    const run={stillValid};
    openRun=T.openLast=run;
    T.openBusy=true;
    try{
      let res;
      const expired='The entry needs a fresh check. Review the current lines.';
      const boards=draft?.ready?.();
      if(boards){await boards;if(openRun!==run||(typeof stillValid==='function'&&!stillValid()))return null;}
      const stopped=draft?.refusal();
      if(stopped){say(stopped);return null;}
      draft?.settle();
      if(draft&&!(draft.remaining()>0)){say(draft.cause()||expired);return null;}
      try{res=await recheckSlip(slip,slip.legs,{[slip.platform]:slip.entry_type},draft);}
      catch(err){if(openRun!==run||(typeof stillValid==='function'&&!stillValid()))return null;say('The line check failed. No book was opened. Try again.');throw err;}
      if(openRun!==run||(typeof stillValid==='function'&&!stillValid()))return null;
      const e=res.entry;
      if(!res.ok||!e?.open||!safeBookLink(e.open.url,slip.platform)){const own=!res.text||/generated slip/.test(res.text)?draft?.cause():'';   /* a saved pick of the member's own: what ended it, not a rule for built slips */
        const msg=own||(res.text?`Not opened: ${res.text} No picks were sent.`:'These picks could not be opened. Recheck the current lines; no picks were sent.');say(msg);throw refusal(res,msg);}
      if(draft&&!(draft.remaining(res.doc)>0)){say(draft.refusal()||draft.cause()||expired);return null;}
      let dialog=$('u-book-open');
      if(!dialog){dialog=document.createElement('dialog');dialog.id='u-book-open';dialog.className='u-book-dialog';dialog.setAttribute('aria-label','Open checked slip');document.body.appendChild(dialog);}
      dialog.innerHTML=`<form method="dialog"><button class="u-x" aria-label="Close book links">×</button></form><h2>${esc(e.open.label)}</h2><p>${slip.platform==='prizepicks'?'Your checked selections open in PrizePicks. Confirm its current lines before submitting.':'Underdog opens each market separately. Select Higher or Lower in the app; this does not prefill or place an entry.'}</p><a class="u-btn u-gold" href="${esc(e.open.url)}" target="_blank" rel="noopener noreferrer">${esc(e.open.label)}</a>${(e.open.legs||[]).map((url,i)=>safeBookLink(url,slip.platform)?`<p><a class="u-btn" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(slip.legs[i]?.player||'Pick '+(i+1))} · ${esc(cap(slip.legs[i]?.side||''))} ${esc(slip.legs[i]?.line)}</a></p>`:'').join('')}`;
      copyableBookLinks(dialog,slip.platform);
      dialog.showModal();
      if(draft)watchBookLine(dialog,()=>draft.remaining(res.doc),()=>draft.refusal()||draft.cause()||expired);
      return res;
    }
    finally{if(openRun===run){openRun=null;T.openBusy=false;}}
  }
  function entryText(e) {
    const lines = [`${e.label} entry`];
    e.legs.forEach((l, i) => lines.push(`${i + 1}. ${l.player} ${cap(l.side)} ${l.line} ${l.stat_label}, ${l.period_label} (${l.event_label})`));
    lines.push(`Checked ${clock(T.check.checked_at)}`);
    return lines.join("\n");
  }
  async function copyEntry(key) {                                 /* validate first: a refused, failed or timed-out check leaves the clipboard untouched */
    const e = entries().find((x) => x.key === key), before = sig();
    if (!e || T.copyBusy) return;
    T.copyBusy = true;
    paintTray();
    let c = null;
    try {
      const doc = await askCheck();
      if (sig() === before) { T.check = doc; T.checkSig = before; T.checkErr = null; c = doc.entries[key]; }
    } catch (err) { c = null; }
    T.copyBusy = false;
    paintTray();
    if (launched("slip") && sig() !== before) { say("Your slip changed. Press Copy again."); return; }
    if (!c || !c.ok || c.personal) { say(c?.personal ? (sizesOn() ? "This pick stays on your own slip." : "A 0U pick stays on your own slip.") : `The check did not pass. Nothing from the ${e.label} entry is on your clipboard.`); return; }
    const text = entryText(e), copied = () => say(`Copied ${e.label} entry as text`);
    try { await navigator.clipboard.writeText(text); copied(); } catch (err) {
      /* a phone lets a page copy only right after a tap: when the check took longer, one more tap copies the checked picks */
      if (launched("slip") && err?.name === "NotAllowedError") { say("Your entry is checked.", () => { if (sig() !== before) say("Your slip changed. Press Copy again."); else navigator.clipboard.writeText(text).then(copied, () => say("Copy failed. Allow this page to use the clipboard.")); }, "Copy"); return; }
      say(`Copy failed. Nothing from the ${e.label} entry is on your clipboard.`); }
  }
  async function trackEntry(key) {
    const e = entries().find((x) => x.key === key), c = freshCheck();
    if (T.trackBusy[key]) return;
    if (!e || !c || !c.entries[key] || !c.entries[key].trackable) { say("This entry cannot be tracked yet."); return; }
    const k = key + "|" + sig();
    T.trackIdem[k] = T.trackIdem[k] || idem();                    /* a retry of this press gets the same receipts */
    T.trackBusy[key] = true;
    paintTray();
    const ids = new Set(e.legs.map((l) => l.id)), n = e.legs.length;
    try {
      const doc = await api("track", { idem: T.trackIdem[k], entry_key: key, entry_type: typeOf(e), legs: e.legs.map(wireLeg) });
      T.legs = T.legs.filter((l) => !ids.has(l.id));
      T.trackIdem = {};
      T.check = null;
      saveSlip();
      T.tracked = { n, label: e.label, receipt: doc.receipts[0].id };
      say(`${plural(n, "pick")} tracked.`, qol() ? () => { if (HUB && !$("u-hub").hidden) location.hash = "#/picks"; else openTray("picks"); } : undefined, "View");
      loadMine(true);  // supersede any read started before this save
      if (T.legs.length) { scheduleCheck(); scheduleAdvice(); }
    } catch (err) {
      if (err.status === 409 && err.doc && err.doc.legs) { T.check = err.doc; T.checkSig = sig(); say("The check at Track found a change. Nothing was tracked."); }
      else if (err.status === 503) say("Grader is busy. Your slip is still here: press Track again.");
      else say("Track did not finish. Your slip is still here.");
    }
    T.trackBusy[key] = false;
    paintTray();
    markRows();
  }
  let mineRead = 0, minePending = null;
  function mineDoc() {
    return R.me?.member && T.mine?.member === R.me.member ? T.mine : null;
  }
  function forgetMine() {
    ++mineRead;
    T.mine = null; T.openPick = null; T.tracked = null; T.mineState = "unavailable";
  }
  function ownPage(member, page) {
    if (member !== R.me?.member) return false;
    if (!member || page?.member !== member || !Array.isArray(page?.receipts) || !Array.isArray(page?.slips)) {
      forgetMine();
      return false;
    }
    return true;
  }
  function loadMine(force = false) {
    const member = R.me?.member;
    if (!force && minePending && minePending.member === member) return minePending.promise;
    const current = {member};
    minePending = current;
    current.promise = readMine().finally(() => { if (minePending === current) minePending = null; });
    return current.promise;
  }
  async function readMine() {
    if (T.mine && !mineDoc()) forgetMine();
    const member = R.me?.member, read = ++mineRead;
    if (T.mineState === "idle") T.mineState = "loading";
    try {
      const doc = await api("mine"), prev = mineDoc();
      if (read !== mineRead || member !== R.me?.member) return;
      if (ownPage(member, doc)) {
        if (prev && prev.older && prev.rev === doc.rev) addOlder(doc, prev.older, prev.next_before);
        T.mine = doc; T.mineState = "ok";
      }
    } catch (e) {
      if (read !== mineRead || member !== R.me?.member) return;
      if ([401,403].includes(e.status) || e.doc?.error === "account_changed") forgetMine();
      else T.mineState = mineDoc() ? "stale" : "unavailable";
    }
    paintTray();
  }
  /* audit-1215 #40: My picks reads older receipts a page at a time (next_before), as the classic workspace.js does */
  function addOlder(doc, pages, next) {
    if (!doc.member || doc.member !== R.me?.member || pages.some(p => p.member !== doc.member || p.rev !== doc.rev)) return;
    const ids = new Set(doc.receipts.map((r) => r.id)), sids = new Set(doc.slips.map((t) => t.slip_id));
    for (const p of pages) {
      for (const r of p.receipts || []) if (!ids.has(r.id)) { ids.add(r.id); doc.receipts.push(r); }
      for (const t of p.slips || []) if (!sids.has(t.slip_id)) { sids.add(t.slip_id); doc.slips.push(t); }
    }
    doc.older = (doc.older || []).concat(pages); doc.next_before = next;
  }
  async function loadOlderMine() {
    const d = mineDoc(), member = R.me?.member;
    if (!d || !d.next_before || T.olderBusy) return;
    T.olderBusy = true;
    try {
      const page = await api("mine?before=" + encodeURIComponent(d.next_before));
      if (mineDoc() === d && ownPage(member, page)) {
        if (page.rev === d.rev) addOlder(d, [page], page.next_before);
        else await loadMine();
      }
    } catch (e) {
      if (mineDoc() === d && ([401,403].includes(e.status) || e.doc?.error === "account_changed")) forgetMine();
      else if (mineDoc() === d) say("Older picks did not load. Press again in a moment.");
    }
    T.olderBusy = false;
    paintTray();
  }

  /* audit 2026-11-05 S5/A9: a started or expired leg leaves every tray by itself (classic pages and the board's slip read this one
     account slip). It is identified positively: the leg's current row, else its saved start time, else the server check's "Match /
     Game started" answer. A missing row alone may be a feed outage and never removes a leg; only a leg saved before legs carried a
     start time, and older than LEG_EXPIRE_MS, is treated as expired. */
  const LEG_EXPIRE_MS = 4 * 86400000;
  /* -> "started" | "expired" | false (follow-up 2026-11-06: an expired pick is never announced as started) */
  function legGone(l, now) {
    const r = R.boards[l.sport] && R.boards[l.sport].recs.get(offerKey(l.book, l.row_id));
    if (r && r.event.id === l.event_id) return started(r) ? "started" : false;
    const t = Date.parse(l.start_utc || "");
    if (Number.isFinite(t)) return t <= now ? "started" : false;
    const c = T.check && T.check.legs && T.check.legs[l.id];
    if (c && (c.problems || []).some((p) => p.code === "locked")) return "started";
    const at = Date.parse(l.added_at);
    return Number.isFinite(at) && now - at > LEG_EXPIRE_MS ? "expired" : false;
  }
  const picksWord = (n, kind) => `${n} ${kind} ${n === 1 ? "pick" : "picks"}`;   /* the classic slip's wording: "Removed 1 started pick: X." */
  function removeStarted() {
    if (!T.ready || T.saving || T.checking) return;
    const now = serverNow(), why = new Map(T.legs.map((l) => [l.id, legGone(l, now)])), gone = T.legs.filter((l) => why.get(l.id));
    if (!gone.length) return;
    const ids = new Set(gone.map(l=>l.id));
    T.legs = T.legs.filter(l=>!ids.has(l.id));
    slipChanged();
    const st = gone.filter((l) => why.get(l.id) === "started"), ex = gone.filter((l) => why.get(l.id) === "expired");
    say([st.length ? `Removed ${picksWord(st.length, "started")}: ${st.map(l=>l.player).join(', ')}.` : "",
         ex.length ? `Removed ${picksWord(ex.length, "expired")} (added more than 4 days ago): ${ex.map(l=>l.player).join(', ')}.` : ""].filter(Boolean).join(" "));
  }

  /* ---- the slip as a picture (launch 2.12): the board's calm card, dark in either theme. Every word, letter and chance comes from the
     functions that print the slip, so the picture cannot say more than the slip does: no payout, no combined chance, no result. ---- */
  const PIC = { bg: "#0c0e11", card: "#15191f", hair: "rgba(255,255,255,.085)", ink: "#f2f5f9", soft: "#a7b1c1", disc: "#262d38",
    chip: { A: ["#41cd8c", "#04170e"], B: ["#5fadf8", "#04111f"], C: ["#e2b453", "#1c1303"] }, plain: ["#3a4352", "#e3e8f0"] };
  const picFont = (size, weight) => (weight === 600 ? `600 ${size}px PGBoardStrong,Inter,system-ui,sans-serif` : `${weight} ${size}px Inter,system-ui,sans-serif`);
  const soonest = (p, ms) => Promise.race([p, new Promise((res) => setTimeout(() => res(null), ms))]).catch(() => null);   /* a sheet opens only shortly after the tap: nothing is waited for longer */
  const picImage = (src) => (!src ? Promise.resolve(null) : new Promise((res) => { const im = new Image(); im.onload = () => res(im); im.onerror = () => res(null); im.src = src; }));
  const picRecord = (l) => { const r = R.boards[l.sport]?.recs?.get(offerKey(l.book, l.row_id)); return r && r.event.id === l.event_id ? r : null; };
  /* our own pictures only (an image from elsewhere would lock the canvas), by the player's exact id: a name alone never picks a face */
  const picLists = (legs) => new Map([...new Set(legs.map((l) => l.sport))].map((sport) => [sport,
    fetch(`/img/index/${sport}.json`, { credentials: "same-origin" }).then((r) => (r.ok ? r.json() : null)).then((d) => (isObj(d?.p) ? d.p : null)).catch(() => null)]));
  /* each picture on its own clock: one that is late, or one sport's list, costs only itself */
  function picFaces(legs, lists, ms) {
    return Promise.all(legs.map((l) => {
      const n = espnIdOf(l.sport, null, l.player_key), id = picRecord(l)?.player.id || (n ? `${l.sport}:player:espn:${n}` : null);
      const own1 = (u) => (isStr(u) && /^\/img\/[pt]\//.test(u) ? u : null), found = lists.get(l.sport).then((p) => (p && id != null && own(p, id) ? p[id] : null));
      return Promise.all([0, 1].map((i) => soonest(found.then((f) => picImage(own1(f?.[i]))), ms)));
    }));
  }
  /* a saved pick does not name its line's kind: only the board knows a goblin or demon. "" = not known, and then nothing is drawn */
  const picKind = (l) => { const r = picRecord(l); return l.line_type || (r ? r.market.line_type || "standard" : ""); };
  function picLeg(l) {
    const r = picRecord(l), label = legLabel(l), m = /^(?:([A-F][+-]?)|Lean) (?:Over|Under)$/.exec(label), kind = picKind(l);
    const against = /^(?:Grader|Scout) side/.test(label), p = against || legWithheld(l) ? null : legPrinted(l);
    /* a line whose letter is not out yet reads "Lean" on the slip too (v3/board.js leanOnly) */
    const lean = !!m && !m[1] || !!r && r.scout.side === l.side && !r.scout.grade && r.scout.hold?.short === "No grade yet" && !r.extra && r.offer[l.side]?.offered !== false && r.scout.offer_fact?.actionable !== false;
    const words = l.player.trim().split(/\s+/);
    return { name: l.player, two: (words.length > 1 ? words[0][0] + words[words.length - 1][0] : words[0].slice(0, 2)).toUpperCase(),
      bet: `${cap(l.side)} ${l.line}`, stat: l.stat_label, more: [/^full (?:game|match)$/i.test(l.period_label) ? "" : l.period_label, kind === "standard" ? "" : cap(kind).replace(/ /g, "\u00a0")].filter(Boolean).join(" ·\u00a0"),
      where: `${SPORTS[l.sport]} · ${l.event_label}`, chance: isNum(p) ? pct(p) : "", letter: m && m[1] && kind === "standard" ? m[1] : "", lean: lean ? `Lean ${cap(l.side)}` : "" };
  }
  /* what keeps a pick off a picture: the check refused it, or its line on the board is no longer the one on the slip */
  function picStop() {
    const c = freshCheck();
    for (const l of T.legs) {
      if (R.me?.features?.draft_terms === true && !draftInfo(l).row) return l.player + " needs a new offer check.";
      const x = c?.legs[l.id], r = picRecord(l), why = x && !x.ok ? x.problems[0]?.text || "This line changed." : r && r.offer.line !== l.line ? `The line is ${r.offer.line} now.` : "";
      if (why) return `${l.player}: ${why} Update your slip first.`;
    }
    return "";
  }
  function drawSlip(groups, faces, mark) {
    const canvas = document.createElement("canvas"), g = canvas.getContext("2d"), few = groups.reduce((n, e) => n + e.legs.length, 0) < 4;
    const W = few ? 376 : 402, S = 1080 / W, side = 12, pad = 14, face = 46, todo = [];
    let y = 0;
    const wide = (t, font) => { g.font = font; return g.measureText(t).width; };
    const put = (t, x, base, font, color, align = "left") => todo.push(() => { g.font = font; g.fillStyle = color; g.textAlign = align; g.fillText(t, x, base); });
    const shape = (x, top, w, h, r, fill, line) => () => { g.beginPath(); g.moveTo(x + r, top); g.arcTo(x + w, top, x + w, top + h, r); g.arcTo(x + w, top + h, x, top + h, r); g.arcTo(x, top + h, x, top, r); g.arcTo(x, top, x + w, top, r); g.closePath(); g.fillStyle = fill; g.fill(); if (line) { g.lineWidth = 1; g.strokeStyle = line; g.stroke(); } };
    /* words run on to the next line, a word wider than the line is broken: nothing is ever cut */
    const flow = (runs, max) => {
      const rows = [[]];
      let x = 0;
      for (const [text, font, color] of runs) for (const word of String(text).split(/[^\S\u00a0]+/).filter(Boolean)) {      /* "·\u00a0Demon" stays one word, and starts a line without its dot */
        let rest = word, w = wide(rest, font);
        const gap = x ? wide(" ", font) : 0;
        if (x && x + gap + w > max) { rows.push([]); x = 0; if (rest.startsWith("·\u00a0")) { rest = rest.slice(2); w = wide(rest, font); } } else x += gap;
        while (w > max && rest.length > 1) {
          let n = rest.length - 1;
          while (n > 1 && wide(rest.slice(0, n), font) > max) n--;
          n = rest.slice(0, n).lastIndexOf("-") + 1 || n;                    /* a double name turns at its hyphen */
          rows[rows.length - 1].push([rest.slice(0, n), 0, font, color]); rows.push([]); rest = rest.slice(n); w = wide(rest, font);
        }
        rows[rows.length - 1].push([rest, x, font, color]); x += w;
      }
      return rows;
    };
    const lines = (rows, x, top, lead) => { rows.forEach((row, i) => row.forEach(([t, dx, font, color]) => put(t, x + dx, top + i * lead, font, color))); return rows.length * lead; };
    const round = (im, cx, cy, d, inside, fill) => todo.push(() => {
      g.save(); g.beginPath(); g.arc(cx, cy, d / 2, 0, Math.PI * 2); g.fillStyle = fill; g.fill(); g.clip();
      const iw = im.naturalWidth || 1, ih = im.naturalHeight || 1, k = inside ? inside / Math.max(iw, ih) : d / Math.min(iw, ih);
      g.drawImage(im, cx - iw * k / 2, inside ? cy - ih * k / 2 : cy - d / 2, iw * k, ih * k); g.restore();
    });
    /* head: whose picture it is */
    y = 18;
    if (mark) todo.push(() => g.drawImage(mark, side + 4, 18, 28, 28));
    put("Prop Grader", side + (mark ? 40 : 4), y + 20, picFont(18, 600), PIC.ink);
    y += 28 + 14;
    let n = 0;
    for (const e of groups) {
      put(e.label, side + 4, y + 17, picFont(17, 600), PIC.ink);
      put(`${e.type} · ${plural(e.legs.length, "pick")}`, W - side - 4, y + 17, picFont(13, 500), PIC.soft, "right");
      y += 28;
      const top = y, box = todo.length;
      todo.push(null);
      e.legs.forEach((l, i) => {
        const [shot, badge] = faces?.[n++] || [];
        if (i) { const at0 = y; todo.push(() => { g.fillStyle = PIC.hair; g.fillRect(side + pad, at0, W - 2 * (side + pad), 1); }); }
        const right = W - side - pad, x = side + pad + face + 12, col = l.chance || l.letter || l.lean ? Math.max(l.lean ? wide(l.lean, picFont(12, 600)) : 0, wide(l.chance, picFont(18, 600)), 34) : 0;
        const max = right - x - (col ? col + 12 : 0);
        let size = 17;
        while (size > 14.5 && wide(l.name, picFont(size, 600)) > max) size -= .5;
        const name = flow([[l.name, picFont(size, 600), PIC.ink]], max), bet = flow([[l.bet, picFont(15, 600), PIC.ink], [l.stat, picFont(14, 500), PIC.ink], [l.more, picFont(14, 400), PIC.soft]], max), where = flow([[l.where, picFont(12.5, 400), PIC.soft]], max);
        const tall = name.length * 21 + bet.length * 20 + where.length * 17, high = Math.max(tall, 60) + 2 * 13, mid = y + high / 2;
        let ty = mid - tall / 2;
        ty += lines(name, x, ty + 16, 21); ty += lines(bet, x, ty + 14.5, 20); lines(where, x, ty + 12.5, 17);
        const cx = side + pad + face / 2;
        if (shot) round(shot, cx, mid, face, 0, PIC.disc);
        else { todo.push(() => { g.beginPath(); g.arc(cx, mid, face / 2, 0, Math.PI * 2); g.fillStyle = PIC.disc; g.fill(); }); put(l.two, cx, mid + 5.5, picFont(15, 600), PIC.soft, "center"); }
        if (badge) round(badge, cx + face / 2 - 7, mid + face / 2 - 7, 19, 14.5, "#f4f6f9");
        if (l.letter) {
          const [fill, ink] = PIC.chip[l.letter[0]] || PIC.plain, has = l.chance ? 24 : 0;
          todo.push(shape(right - 34, mid - (34 + has) / 2, 34, 34, 9, fill)); put(l.letter, right - 17, mid - (34 + has) / 2 + 23, picFont(17, 600), ink, "center");
          if (l.chance) put(l.chance, right, mid + (34 + has) / 2 - 1.5, picFont(17, 600), PIC.ink, "right");
        } else {
          if (l.chance) put(l.chance, right, mid + (l.lean ? -1 : 6), picFont(18, 600), PIC.ink, "right");
          if (l.lean) put(l.lean, right, mid + (l.chance ? 16 : 4.5), picFont(12, 600), PIC.soft, "right");
        }
        y += high;
      });
      todo[box] = shape(side + .5, top + .5, W - 2 * side - 1, y - top - 1, 14, PIC.card, PIC.hair);          /* under its picks, once its height is known */
      y += 16;
    }
    put("propsgrader.com", side + 4, y + 13, picFont(15, 600), PIC.ink);
    y += 13 + 20;
    canvas.width = 1080; canvas.height = Math.round(y * S);
    g.scale(S, S); g.fillStyle = PIC.bg; g.fillRect(0, 0, W, y + 1); g.textBaseline = "alphabetic"; g.imageSmoothingQuality = "high";
    todo.forEach((f) => f());
    return canvas;
  }
  let picBusy = false;
  /* the picture needs the board and the check. When both are here this takes no time; a press made before that asks for what is missing
     and waits, `until` at the latest. -> what to say instead of a picture, or "" */
  async function picReady(legs, until) {
    const out = new Set(), bare = () => legs.filter((l) => !picKind(l));
    for (const sport of new Set(bare().map((l) => l.sport))) {
      const b = R.boards[sport];
      out.add(sport);
      Promise.resolve(loadBoard(sport, !!b.at && !b.error && !b.early && !b.busy)).catch(() => null).then(() => out.delete(sport));
    }
    if (!freshCheck() && !T.checking && T.checkErr !== "limit") { T.checkErr = null; runCheck(); }
    const waits = () => (freshCheck() ? !picStop() && bare().some((l) => out.has(l.sport)) : !T.checkErr);
    while (waits() && Date.now() < until) await new Promise((r) => setTimeout(r, 40));
    if (!freshCheck()) return T.checkErr === "limit" ? "Too many checks this minute. Try again shortly." : T.checkErr ? "The check did not answer. Press again in a moment." : "Your picks are still loading. Press again in a moment.";
    const stop = picStop(), l = bare()[0], b = l && R.boards[l.sport];
    return stop || (!l ? "" : b.at && !b.error && !b.early && !out.has(l.sport) ? `${l.player}: This line is not on the board right now.` : "Your picks are still loading. Press again in a moment.");
  }
  async function slipPicture() {
    if (picBusy) return;
    if (!T.legs.length) return say("Add a pick first, then share your slip as a picture.");
    const stop = picStop();
    if (stop) return say(stop);
    picBusy = true;
    try {
      const at = Date.now(), before = sig(), changed = () => sig() !== before && (say("Your slip changed. Press again for its picture."), true), lists = picLists(T.legs);
      const not = await picReady(T.legs.slice(), at + 2000);
      if (changed()) return;
      if (not) return say(not);
      const list = entries(), ms = Math.max(at + 2500 - Date.now(), 1000);          /* the sheet opens only shortly after the tap */
      const groups = list.map((e) => ({ label: e.label, type: (PLATFORMS[e.platform].types.find(([v]) => v === typeOf(e)) || [])[1] || cap(typeOf(e)), legs: e.legs.map(picLeg) }));
      const [faces, mark] = await Promise.all([picFaces(list.flatMap((e) => e.legs), lists, ms), soonest(picImage("/icon-192.png"), ms),
        soonest(Promise.all(['600 17px PGBoardStrong', '400 13px Inter', '500 13px Inter'].map((f) => document.fonts.load(f))), 1000)]);
      if (changed()) return;
      const blob = await new Promise((res) => drawSlip(groups, faces, mark).toBlob(res, "image/png"));
      if (!blob) throw new Error("no picture");
      await givePicture(new File([blob], "prop-grader-slip.png", { type: "image/png" }));
    } catch (e) { console.warn("upgrade", e); say("The picture could not be made. Try again."); }
    finally { picBusy = false; }
  }
  /* a phone gets its own share sheet; a computer, or a phone without one, saves the file as before */
  async function givePicture(file) {
    const data = { files: [file] };
    if (matchMedia("(pointer: coarse)").matches && navigator.canShare?.(data)) {
      try { await navigator.share(data); return; } catch (e) {
        if (e?.name === "AbortError") return;                                    /* closed by the member: nothing went wrong */
        if (e?.name === "NotAllowedError") return say("Your slip picture is ready.", () => givePicture(file), "Share");   /* it took longer than the tap allows: one more tap */
      }
    }
    const url = URL.createObjectURL(file), a = document.createElement("a");
    a.href = url; a.download = file.name; document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 30000);
    say("Slip picture saved.");
  }
  async function shareSlip() {
    if(launched('slippic'))return slipPicture();
    const check=freshCheck(), list=entries();
    if (!R.me?.features?.workspace_v2 || !check || T.pending || T.saving || T.saveFail || list.length!==1 || !check.entries[list[0].key]?.ok)
      return say('Save and recheck one platform entry before making its share card.');
    const legs=list[0].legs;
    const canvas=document.createElement('canvas');canvas.width=1080;canvas.height=330+legs.length*140;
    const g=canvas.getContext('2d');
    g.fillStyle='#10151d';g.fillRect(0,0,canvas.width,canvas.height);
    g.fillStyle='#77adff';g.fillRect(0,0,canvas.width,8);
    const text=(value,y,size,color='#f4f7fc',x=60)=>{g.font=`${size}px sans-serif`;g.fillStyle=color;let s=String(value);while(s.length&&g.measureText(s).width>1020-x)s=s.slice(0,-1);g.fillText(s===String(value)?s:s.slice(0,-1)+'…',x,y);};
    /* NBA / NFL legs carry the player's headshot and team logo (audit 2026-11-05); an image that cannot load in time, or that ESPN
       does not share with this page, leaves the initials circle. Esports legs are drawn as before. */
    const loadImg=url=>!url?Promise.resolve(null):new Promise(res=>{const im=new Image();let done=false;const end=v=>{if(!done){done=true;res(v);}};im.crossOrigin='anonymous';im.referrerPolicy='no-referrer';im.onload=()=>end(im);im.onerror=()=>end(null);setTimeout(()=>end(null),2500);im.src=url;});
    const faces=await Promise.all(legs.map(l=>{if(!FACE_LG[l.sport])return null;const r=R.boards[l.sport].recs.get(offerKey(l.book,l.row_id));return Promise.all([loadImg(headshotUrl(l.sport,r&&r.player.id,l.player_key)),loadImg(logoUrl(l.sport,(r&&r.player.team_abbr)||l.team))]);}));
    text('PROP GRADER',74,34);text(`${list[0].label} · ${legs.length} picks · ${typeOf(list[0])}`,126,25,'#bbcee8');
    text('RESEARCH LINEUP',166,18,'#94a7bf');
    legs.forEach((l,i)=>{const y=220+i*140,f=faces[i],x=f?170:60;g.strokeStyle='#344153';g.beginPath();g.moveTo(60,y-22);g.lineTo(1020,y-22);g.stroke();
      if(f){const cx=105,cy=y+40,rad=44;g.save();g.beginPath();g.arc(cx,cy,rad,0,Math.PI*2);g.fillStyle='#1d242e';g.fill();g.clip();
        if(f[0]){try{g.drawImage(f[0],cx-rad*1.3,cy-rad*1.05,rad*2.6,rad*1.9);}catch(e){f[0]=null;}}
        g.restore();if(!f[0]){g.font='600 30px sans-serif';g.fillStyle='#dfe7f2';g.textAlign='center';g.fillText(initialsOf(l.player),cx,cy+11);g.textAlign='left';}
        if(f[1]){try{g.drawImage(f[1],cx+rad-30,cy+rad-30,34,34);}catch(e){}}}
      const lr=R.boards[l.sport].recs.get(offerKey(l.book,l.row_id)),kind=lineKind(l.book,l.line_type||(lr&&lr.market.line_type));
      text(`${SPORTS[l.sport]}  /  ${l.player}`,y+14,27,undefined,x);text(`${cap(l.side)} ${l.line} ${l.stat_label} · ${l.period_label}${kind?' · '+kind:''}`,y+53,24,'#c5dbfb',x);text(l.event_label,y+86,18,'#99acc4',x);});
    text(`Lines checked ${when(check.checked_at)}. Recheck in the app before use.`,canvas.height-65,18,'#aebed1');
    text('No stake, combined win chance or return is implied.',canvas.height-32,17,'#aebed1');
    const blob=await new Promise(resolve=>canvas.toBlob(resolve,'image/png'));
    if(!blob)return say('The share image could not be created. Try again.');
    const url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download='1Time-Grader-lineup.png';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
    say('Share card downloaded. Nothing was posted or placed.');
  }

  function keepFocus(box, fn) {                                   /* a repaint never drops the keyboard user */
    const a = document.activeElement, inside = a && a !== box && box.contains(a);
    const u = inside && a.dataset ? a.dataset.u : null, id = inside && a.dataset ? a.dataset.id : null;
    fn();
    if (!inside || a.isConnected) return;
    const sel = u ? `[data-u="${CSS.escape(u)}"]` + (id != null ? `[data-id="${CSS.escape(id)}"]` : "") : /^u-ask/.test(a.id) ? "#" + a.id : ".u-x";
    (box.querySelector(sel) || box.querySelector(".u-x") || box).focus({ preventScroll: true });
  }

  /* ---- account slip: drawing ---- */
  const det = (k) => `data-det="${esc(k)}"${T.open.has(k) ? " open" : ""}`;
  /* why an entry is not ready, in the words its own card uses further down; the app is named when the slip has several entries */
  function notReady() {
    const list = entries(), c = T.check;
    return list.map((e) => {
      const x = c.entries[e.key];
      if (!x || x.ok) return "";
      const bad = e.legs.find((l) => c.legs[l.id] && !c.legs[l.id].ok), next = progressOf(e, x);
      const said = next ? next.join(" · ") + "." : bad ? `${bad.player}: ${c.legs[bad.id].problems[0]?.text || "This line changed."}` : x.problems[0]?.text || "";
      return said && list.length > 1 ? `${e.label}: ${said}` : said;
    }).filter(Boolean).join(" ");
  }
  function statusLine(phase) {
    if (phase === "empty") return "";
    if (phase === "running") return "<b>Checking</b>";
    if (phase === "down") return T.checkErr === "limit" ? "<b>Too many checks this minute.</b> Grader will check again shortly." : "<b>The check did not answer.</b> Track and Copy stay off.";
    const vals = Object.values(T.check.entries), ready = checkedReady(T.check);
    const why = launched("slip") ? notReady() : "";
    return `<b>${ready} of ${vals.length} ${vals.length === 1 ? "entry" : "entries"} ready.${why ? ` <i class="u-why" style="font-style:normal;font-weight:400;color:var(--sc-muted,inherit)">${esc(why)}</i>` : ""}</b> <span style="white-space:nowrap">Checked ${clock(T.check.checked_at)}.</span>`;   /* UI 2026-11-09: the time no longer splits "7:30 / AM." in the slip column */
  }
  /* SCOUT_SLIP_HEADER_V2 (server flag, default off): spec 4.3. The server sends every entry type of the platform at once, so the
     Power / Flex toggle repaints from the last answer for the same legs at once, before the recheck returns. */
  const signed = (x) => (typeof x !== "number" ? "--" : (x > 0 ? "+" : x < 0 ? "−" : "") + (Math.abs(x) * 100).toFixed(1) + "%");
  const legsKey = (e) => e.platform + "|" + e.legs.map((l) => [l.id, l.rev, l.read_rev, l.shown_p].join(":")).join(";");
  function head2Of(e, c) {
    T.head2 = T.head2 || {};
    const k = legsKey(e);
    if (c) { if (c.slip_header) T.head2[k] = c.slip_header; else delete T.head2[k]; }   /* a fresh answer without one clears it */
    const h = T.head2[k];
    return h && h.types ? h.types[typeOf(e)] || null : null;
  }
  function head2Html(t) {
    const metric = (value, label, cls) => `<div><b${cls ? ` class="${cls}"` : ""}>${value}</b><span>${label}</span></div>`;
    const need = t.break_even != null ? `<p class="u-need">Each leg needs <b>≥ ${pct(t.break_even)}</b>${t.break_even_american != null ? ` (${t.break_even_american > 0 ? "+" : ""}${esc(t.break_even_american)})` : ""}</p>` : "";
    if (!t.rated) return `<div class="u-head2" data-entry="${esc(t.entry)}">${t.payout != null ? `<div class="u-slip-metrics u-slip-head">${metric(esc(t.payout) + "×", "Payout")}</div>` : ""}${need}<p class="u-cant">${esc(t.reason || "Can't rate this entry.")}</p></div>`;
    const values = metric(esc(t.payout) + "×", "Payout") + metric(pct(t.win), "Chance all hit")
      + metric(signed(t.ev), "Average return", t.ev > 0 ? "u-pos" : t.ev < 0 ? "u-neg" : "");
    return `<div class="u-head2" data-entry="${esc(t.entry)}"><div class="u-slip-metrics u-slip-head">${values}</div>${need}<p class="u-dim">From the chances Grader shows on each pick. Average return is per entry, not a win chance.</p></div>`;
  }
  /* audit 2026-11-05: the read a leg shows comes from its current row (a letter that is held now reads as held). With no current row
     the saved letter is not repeated, since it may since have been held; the side and the saved chance stay. Lean stays Lean. */
  /* pb-2: a leg's printed chance - the live record's printed chance while its raw chance is still the saved one, else the saved
     display copy (shown_d, excl_push legs only), else the saved raw chance */
  /* et-1: what the slip prints for a line the every-line layer graded: the server's own numbers once its check passed (current.shown),
     until then the ones on the board when it was added. A check that found another grade says so under the pick, with its swap. */
  function layerShown(l) {
    if (!("shown_units" in l)) return null;
    const c = freshCheck()?.legs?.[l.id], s = c && c.ok && c.current && c.current.shown;
    if (R.me?.features?.draft_terms === true) {
      const info = draftInfo(l), live = info.row?.scout;
      if (!live || info.withheld || live.side !== l.side || (c && !c.ok) || (s && s.side !== l.side)) return null;
      return { grade: live.grade, units: info.stake, side: live.side, p: printedChanceOf(info.row, l.side) };
    }
    return s ? { grade: s.grade, units: s.units, side: s.side, p: s.p } : { grade: l.shown_grade, units: l.shown_units, side: l.shown_side || l.side, p: l.shown_p };
  }
  function legPrinted(l) {
    if (R.me?.features?.draft_terms === true) {
      const info = draftInfo(l);
      return info.withheld ? null : printedChanceOf(info.row, l.side);
    }
    const r = R.boards[l.sport] && R.boards[l.sport].recs.get(offerKey(l.book, l.row_id)), now = r && r.event.id === l.event_id ? chanceOf(r, l.side) : null;
    /* combined-1204 fix 1c: a draft (untracked) leg is a current surface - its line held since it was added prints no chance
       (not the saved one); tracking it is refused (check_leg). Tracked receipts keep theirs ("Model estimate when tracked"). */
    if (r && r.event.id === l.event_id && r.scout && r.scout.chance_withheld) return null;
    const seen = layerShown(l);
    if (seen) return seen.p;
    if (isNum(now) && isNum(l.shown_p) && Math.abs(now - l.shown_p) < 1e-9) return printedChanceOf(r, l.side);
    return isNum(l.shown_d) ? l.shown_d : l.shown_p;
  }
  /* combined-1204 fix 1c: the draft leg's line is held now (its live record withholds the chance) */
  /* a pick Auto-build can put on a slip by its grade and stake (slip_quality.exclusion's own cut): what "Build around this" is offered on */
  const buildable = (r) => { const s = r && r.scout; if (!s || s.letter_held || s.hold || autoBlocked(r)) return false;
    if (gaGuards() && (!r.offer?.[s.side]?.offered || s.offer_fact?.actionable === false)) return false;
    /* the server's own stake cut (slip_quality.exclusion): CS2 needs a stake; elsewhere only a marked 0U side (no_stake) is out. Every NBA and
       NFL letter carries "Stakes remain 0", so reading units there hid Build around this on every one of them */
    const u = R.me?.features?.gen_board === true ? s.units : r.sport !== "cs2" ? (s.no_stake ? 0 : null) : "units_model" in s ? s.units_model : s.units;   /* gen-2: the stake on the board */
    if ((["soccer", "tennis", "dota"].includes(r.sport) || newerGen(r)) && !(r.offer?.over?.offered && r.offer?.under?.offered)) return false;   /* the server never uses a one-sided line there */
    const v2 = R.me?.features?.slip_rules, research = r.sport === "nba" || r.sport === "nfl";   /* slip_quality.page_rules: the server's own cut */
    if (v2) {
      if ((v2.skip || []).some(([sp, st, pr]) => sp === r.sport && st === r.market?.stat && (pr == null || pr === r.market?.period))) return false;
      const mc = r.market_chance || {}, bs = mc["p_" + s.side], bo = mc[s.side === "over" ? "p_under" : "p_over"], bp = isNum(bs) && isNum(bo) && bs > 0 && bo > 0 && bs + bo <= 1.001 ? bs / (bs + bo) : null, std = (r.market?.line_type || "standard") === "standard";
      if (bp !== null && bp < ((std && v2.book_floors?.[r.sport + "|" + r.offer?.platform]) || v2.book_floor || 0)) return false;
    }
    /* A user can anchor a research build on a price-checked, native NBA/NFL
       research letter. This leaves its allocation at 0U. Never infer eligibility
       from a missing allocation or a supplementary line grade. */
    const anchor = research && s.sizing?.reason === "research" && !s.no_stake && !s.ga
      && !s.ap && s.validation?.kind === "research" && s.units === 0 && !s.chance_withheld;
    return (research ? v2?.research_grades || ["A", "B", "C"] : ["A+", "A", "A-", "B+", "B"]).includes(String(s.grade || "").trim()) && (u !== 0 || anchor); };
  function legWithheld(l) {
    if (R.me?.features?.draft_terms === true) return draftInfo(l).withheld;
    const r = R.boards[l.sport] && R.boards[l.sport].recs.get(offerKey(l.book, l.row_id));
    return !!(r && r.event.id === l.event_id && r.scout && r.scout.chance_withheld);
  }
  function legLabel(l) {
    if (R.me?.features?.draft_terms === true) {
      const info = draftInfo(l);
      return info.row ? verdictText(info.row, l.side) : info.why;
    }
    const seen = layerShown(l);
    if (seen && seen.units === 0 && !seen.grade && seen.side === l.side && ["soccer", "tennis"].includes(l.sport)) {
      const source = R.boards[l.sport]?.recs.get(offerKey(l.book, l.row_id));
      if (source?.event.id === l.event_id && source.offer.revision === l.rev && source.offer.line === l.line &&
          source.scout.side === l.side && personalSide(source)) return "Model estimate " + cap(l.side);
    }
    if (seen) return seen.side !== l.side ? `Grader side is ${cap(seen.side)}` : seen.grade && seen.grade !== "Lean" ? `${seen.grade} ${cap(l.side)}` : `Lean ${cap(l.side)}`;
    const r = R.boards[l.sport] && R.boards[l.sport].recs.get(offerKey(l.book, l.row_id));
    if (r && r.event.id === l.event_id) return verdictText(r, l.side);
    return /^[A-F][+-]? /.test(l.shown_label) ? cap(l.side) : l.shown_label;
  }
  function legHtml(l, phase, link, position, legEv, leg2) {
    const c = phase === "fresh" ? T.check.legs[l.id] : null;
    const info = draftInfo(l);
    const current = c?.current;
    const refused = info && (info.withheld || (c && !c.ok) || (current?.shown?.side && current.shown.side !== l.side)
      || (current?.rev && current.rev !== l.rev) || (current?.line != null && current.line !== l.line)
      || (current?.read_rev && l.read_rev && current.read_rev !== l.read_rev));
    if (refused) { legEv = null; leg2 = null; link = null; }
    const evText = leg2 ? "" : legEv && c && c.ok && legEv.index === position - 1 && Number(legEv.line) === Number(l.line) ? ` · <span class="u-leg-ev">Pick EV ${pct(legEv.ev)}</span>` : "";
    const below = leg2 && leg2.below, need2 = below ? `<p class="u-below">Below the ${pct(leg2.need)} each leg needs</p>` : "";
    const problems = c && !c.ok ? `<div class="u-problems">${c.problems.map((p) => `<p>${esc(p.text)}${p.swap ? ` <button class="u-btn" type="button" data-u="swap" data-id="${esc(l.id)}">Use current offer</button>` : ""}${p.retry ? ` <button class="u-btn" type="button" data-u="check">Check again</button>` : ""}</p>`).join("")}</div>` : "";
    // The forecast was saved again and the offer is the same: the server has nothing to say, so the way on is offered here. The member's click, never by itself.
    const live = info?.state === "refused" && !l.gen && !(c && !c.ok) ? R.boards[l.sport].recs.get(offerKey(l.book, l.row_id)) : null;
    const reread = live && handProof(l) && !ownShut(live, l) && !live.price_ladder_only && (!legShut(live) || appOnly(live)) ? `<div class="u-problems"><p>Grader read this line again. <button class="u-btn" type="button" data-u="swap" data-id="${esc(l.id)}">Use current offer</button></p></div>` : "";
    // A checked personal estimate is display-only. Keep the draft withheld for EV, links and automated picks.
    const personal = info?.row?.scout?.personal_side === l.side && !l.gen && c?.ok === true &&
      current?.row_id === l.row_id && current.rev === l.rev && current.line === l.line && l.read_rev && current.read_rev === l.read_rev &&
      current.shown?.side === l.side && current.shown.units === 0 && !current.shown.grade &&
      current.shown.p === info.row.scout.p_side && personalSide(info.row);
    const label = refused && !info.withheld ? "Recheck this pick" : legLabel(l), against = refused || /^(?:Grader|Scout) side/.test(label);
    const read = personal ? `${esc(label)} ${pct(current.shown.p)}` : against || legWithheld(l) ? esc(label) : `${esc(label)} ${pct(legPrinted(l))}`;
    const zeroRow = info ? info.row : R.boards[l.sport]?.recs.get(offerKey(l.book, l.row_id));
    const zero = !refused && (!c || c.ok) && zeroRow?.event.id === l.event_id && zeroRow.offer.revision === l.rev && zeroRow.scout?.side === l.side && zeroRow.personal_0u === true && personal0u(zeroRow);
    const seen = info ? null : layerShown(l), owned = personal || zero ? 0 : info ? (refused ? null : info.stake) : seen && !against && seen.units ? seen.units : null,
      stake = owned > 0 || refused || against || !sizesOn() || zeroRow?.offer.revision !== l.rev || sizeRead(zeroRow)?.side !== l.side ? (sizesOn() && !owned ? null : owned) : sizeOf(zeroRow);
    const boardStake = owned > 0 && info?.row?.scout?.stake_basis === "board";
    const stakeUntil = owned > 0 && isNum(info?.row?.scout?.stake_until) ? Math.min(info.until, info.row.scout.stake_until * 1000) : null;
    if (stakeUntil != null) HUB?.noteDeadline?.(stakeUntil);
    const plain = stake != null && !document.documentElement.dataset.uiV3 ? ` · ${boardStake ? "Board stake" : "Stake"} ${esc(stake)}U` : "";     /* the v3 slip draws the stake itself (slips.js legStake) */
    const term = !refused && info?.term ? " · " + esc(info.term) : "";
    const stamp = info ? ` data-draft-terms="1" data-draft-lock="${esc(info.row?.event?.lock_utc || l.start_utc || "")}"${stakeUntil != null ? ` data-stake-until="${stakeUntil}"` : ""}${boardStake ? ' data-stake-basis="board"' : ''}` : "";
    const noResult = c && c.ok && c.current && c.current.no_result ? `<div class="u-leg-notes"><p>${esc(c.current.no_result)}</p></div>` : "";
    const notes = legNotes(l, launched("slip")), adv = T.advice && T.advice.sig === sig() ? T.advice.legs[l.id] : null, rep = adv && adv.replacement;
    const noteHtml = notes.length ? `<div class="u-leg-notes">${notes.map((t) => `<p>${esc(t)}</p>`).join("")}</div>` : "";
    const advHtml = rep ? `<p class="u-leg-advice">${rep ? `${adv.in_pool ? "Ranks higher here" : "Best replacement"}: ${esc(rep.player)} ${cap(rep.side)} ${esc(rep.line)} ${esc(rep.stat_label)}, ${esc(rep.period_label)} · ${pct(rep.p)}<button class="u-btn" type="button" data-u="replace" data-id="${esc(l.id)}">Swap in</button>` : ""}</p>` : "";
    const lr = info ? (refused ? null : info.row) : R.boards[l.sport] && R.boards[l.sport].recs.get(offerKey(l.book, l.row_id)), lt = l.line_type || (lr && lr.market.line_type);
    // Retry and slip edits can clear T.check. Its signature survives, so a rejected price stays hidden until rechecked.
    const firstCheck = phase === "running" && !T.checkSig && !T.check;
    const pay = !refused && (firstCheck || c) ? cs2Pays(lr, l.side, l, c) : "";
    return `<div class="u-leg${c && !c.ok ? " bad" : ""}${below ? " u-leg-below" : ""}${FACE_LG[l.sport] ? " u-leg-face" : ""}"${stamp}${stake != null ? ` data-stake="${esc(stake)}"` : ""}><span class="u-leg-index" aria-hidden="true">${String(position).padStart(2,'0')}</span><span class="u-leg-name"${HUB && qol() ? ` role="button" tabindex="0" data-hub="slip-card" data-id="${esc([l.sport, l.book, l.row_id].join("|"))}" aria-label="Open the card for ${esc(l.player)}"` : ""}>${legFace(l, 28)}${esc(l.player)}<i>${esc(SPORTS[l.sport])}</i></span>
      <span class="u-leg-pick">${cap(l.side)} <b>${esc(l.line)}</b> ${esc(l.stat_label)} · ${esc(l.period_label)}${lineKindHtml(l.book, lt)}${pay ? `<span class="u-pays"> · ${esc(pay)}</span>` : l.sport === "cs2" ? "" : term}</span>
      <span class="u-leg-meta">${read}${plain}${evText}${safeBookLink(link,l.book) ? ` · <button class="u-btn" data-u="open-leg" data-id="${esc(l.id)}">Open this line</button>` : ""}${R.me?.features?.build_modes && document.getElementById("hub-studio-section") && lr && lr.scout?.side === l.side && !legWithheld(l) && !started(lr) && buildable(lr) ? ` · <button class="u-btn" type="button" data-hub="build-around" data-id="${esc([l.sport, l.book, l.row_id].join("|"))}">Build around this</button>` : ""}</span>
      <button class="u-x" type="button" aria-label="Remove ${esc(l.player)} ${cap(l.side)} ${esc(l.line)}" data-u="leg-x" data-id="${esc(l.id)}">${X_ICON}</button>${need2}${noteHtml}${noResult}${advHtml}${problems}${reread}</div>`;
  }
  /* an entry that only needs more picks is in progress, not refused: its size and two-team rules read as the next step, in
     neutral text; red stays for real conflicts. null = at least one problem is a real conflict (or a leg did not pass). */
  function progressOf(e, c) {
    if (!c || c.ok || !c.problems.length || !e.legs.every((l) => T.check.legs[l.id] && T.check.legs[l.id].ok)) return null;
    const out = [];
    for (const p of c.problems) {
      const size = /entries take (\d+)-(\d+) picks \(this one has (\d+)\)/.exec(p.text || "");
      if (size && +size[3] < +size[1]) { const n = +size[1] - +size[3]; out.push(`Add ${n} more ${n === 1 ? "pick" : "picks"}`); continue; }
      if (/^All picks are from one team/.test(p.text || "")) { out.push("Add 1 pick from another team"); continue; }
      return null;
    }
    return out;
  }
  /* Entry check uses the total return shown at checkout. It never writes a slip,
     changes a probability, submits a quote, or substitutes for the server EV. */
  function quoteNumber(text) {
    const s = text.trim().replace(/\s*[x×]$/i, "").replace(",", ".");
    return /^(?:\d{1,6}(?:\.\d{1,6})?|\.\d{1,6})$/.test(s) ? Number(s) : null;
  }
  function quoteTarget(tiers) {
    // Gross multiples indexed by the number correct. A zero-hit entry pays zero.
    // Apply the binomial recurrence only to a confirmed, monotone, fixed ladder.
    const n = tiers.length - 1;
    if (n < 2 || n > 8 || tiers[0] !== 0 || !(tiers[n] > 1)
        || tiers.some((m,j) => !Number.isFinite(m) || m < 0 || (j && m < tiers[j-1]))) return null;
    let lo = 0, hi = 1;
    for (let pass = 0; pass < 50; pass++) {
      const p = (lo + hi) / 2;
      let total = 0, ways = 1;
      for (let j = 1; j <= n; j++) {
        ways = ways * (n - j + 1) / j;
        total += ways * p ** j * (1-p) ** (n-j) * tiers[j];
      }
      if (total >= 1) hi = p;
      else lo = p;
    }
    return hi;
  }
  let payoutView = null;
  function canPriceEntry(e) {
    if (R.me?.features?.entry_check !== true || !e || !["underdog","prizepicks"].includes(e.platform)) return false;
    const kind = typeOf(e), size = e.legs.length;
    return PLATFORMS[e.platform].types.some(([k]) => k === kind)
      && size >= (kind === "flex" ? 3 : 2) && size <= (e.platform === "underdog" ? 8 : 6);
  }
  function showPayoutCheck(key, opener) {
    const e = entries().find(x => x.key === key), base = sig();
    const valid = () => canPriceEntry(e) && sig() === base && slipPhase() === "fresh" && freshCheck()?.entries?.[key]?.ok === true && currentEntry(e);
    if (!valid() || payoutView) return;
    const kind = typeOf(e), n = e.legs.length, flex = kind === "flex";
    const d = document.createElement("dialog");
    d.className = "u-quote";
    d.setAttribute("aria-labelledby", "u-quote-title");
    const fields = Array.from({length: flex ? n : 1}, (_,i) =>
      `<label class="u-quote-row"><span>${flex ? (n-i)+" of "+n+" correct" : "All "+n+" correct"}</span><span class="u-quote-field"><input type="text" inputmode="decimal" autocomplete="off" autocapitalize="off" spellcheck="false" aria-label="Total payout for ${n-i} of ${n} correct" aria-describedby="u-quote-hint"><span aria-hidden="true">×</span></span></label>`).join("");
    d.innerHTML = `<div class="u-quote-top"><strong>${esc(e.label)} · ${cap(kind)} · ${n} picks</strong><button type="button" aria-label="Close payout check" autofocus><svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="m5 5 10 10M15 5 5 15"/></svg></button></div>
      <h2 id="u-quote-title">Check a payout</h2>
      <p id="u-quote-hint">Use the total return shown in ${esc(e.label)}, including your entry fee.${flex ? " Enter 0 for each unpaid tier." : ""}</p>
      ${flex ? '<label class="u-quote-ack"><input type="checkbox">I checked that the payout only depends on how many picks hit.</label><p class="u-quote-stop">If it depends on which picks hit, this calculation does not apply.</p>' : ""}
      <div class="u-quote-fields"${flex ? " hidden" : ""}>${fields}</div>
      <div class="u-quote-live" role="status" aria-live="polite" aria-atomic="true"></div>
      <p class="u-quote-note">This target assumes every pick has the same chance, picks are independent and there are no ties or voids. Your grades stay the same.</p>`;
    const pane = d.querySelector(".u-quote-live"), box = d.querySelector(".u-quote-fields"), ack = d.querySelector("[type=checkbox]");
    const inputs = Array.from(d.querySelectorAll("[inputmode]"));
    const close = () => d.close();
    const check = () => { if (!valid()) { close(); return false; } return true; };
    const painted = (p) => p < .0005 ? "&lt;0.1%" : p > .9995 ? "&gt;99.9%" : (100*p).toFixed(1)+"%";
    function update() {
      if (!check()) return;
      const locked = !!ack && !ack.checked;
      box.hidden = locked;
      pane.replaceChildren();
      const values = Array(n + 1).fill(0);
      let issue = "";
      inputs.forEach((input,i) => {
        if (locked) input.value = "";
        const raw = input.value.trim(), value = quoteNumber(raw);
        values[n-i] = value;
        const error = !raw ? "" : value === null ? "Enter a decimal multiplier such as 2.5." :
          !i && value <= 1 ? "The full payout must be above 1×." :
          i && values[n-i+1] !== null && value > values[n-i+1] ? "A lower tier cannot pay more than a higher one." : "";
        input.setAttribute("aria-invalid", String(!!error));
        if (error && !issue) issue = error;
      });
      if (locked) return;
      if (issue) { pane.innerHTML = `<p class="u-quote-error">${esc(issue)}</p>`; return; }
      const target = quoteTarget(values);
      if (target === null) return;
      pane.innerHTML = `<div class="u-quote-target">
        <span>Break-even per pick</span><b>${painted(target)}</b>
        <span class="u-quote-track" aria-hidden="true"><i style="width:${100*target}%"></i></span>
        <small>${flex ? "Includes the fixed payout at every tier." : "The entire entry needs to win "+painted(1/values[n])+" of the time."}</small></div>`;
    }
    const route = () => { if (location.hash !== start) close(); }, start = location.hash;
    d.addEventListener("input", update);
    d.querySelector("button").addEventListener("click", close);
    d.addEventListener("click", ev => {
      if (ev.target !== d) return;
      const r = d.getBoundingClientRect();
      if (ev.clientX < r.left || ev.clientX > r.right || ev.clientY < r.top || ev.clientY > r.bottom) close();
    });
    d.addEventListener("close", () => {
      clearInterval(timer);
      window.removeEventListener("hashchange", route);
      d.remove();
      payoutView = null;
      if (opener?.isConnected) opener.focus({preventScroll:true});
    }, {once:true});
    document.body.appendChild(d);
    d.showModal();
    payoutView = {check};
    window.addEventListener("hashchange", route);
    const timer = setInterval(check, 1000);
  }
  function entryHtml(e, phase) {
    const terms = R.me?.features?.draft_terms === true ? e.legs.map(l => draftInfo(l)) : [];
    const unverified = terms.some(d => !d.row);
    const check = phase === "fresh" ? T.check.entries[e.key] : null, c = unverified && check?.ok ? null : check;
    const ready = !!(c && c.ok), can = !!(c && c.trackable), busy = !!T.trackBusy[e.key];
    const types = PLATFORMS[e.platform].types, cur = typeOf(e), prog = progressOf(e, c);
    const seg = `<div class="u-seg" role="group" aria-label="${esc(e.label)} entry type">${types.map(([v, l]) => `<button type="button" aria-pressed="${cur === v}" data-u="etype" data-id="${esc(e.platform + ":" + v)}">${l}</button>`).join("")}</div>`;
    const more = prog && qol() && HUB && !$("u-hub").hidden, one = [...new Set(e.legs.map((l) => l.sport))];
    const entryP = more ? `<p class="u-progress"><button class="u-btn u-more" type="button" data-hub="slip-more" data-id="${esc(e.platform + "|" + (one.length === 1 ? one[0] : ""))}">${esc(prog.join(" · "))}</button></p>` : prog ? `<p class="u-progress">${esc(prog.join(" · "))}</p>` : c && c.problems.length ? `<div class="u-problems">${c.problems.map((p) => `<p>${esc(p.text)}</p>`).join("")}</div>` : "";
    const rules = c && c.rules && c.rules.length ? `<details class="u-det" ${det("rules:" + c.platform)}><summary>Platform rules checked</summary><ul>${c.rules.map((r) => `<li>${esc(r.label)}: ${esc(r.text)}.${r.note ? ` ${esc(r.note)}` : ""}${r.source ? ` <a href="${esc(r.source)}" target="_blank" rel="noopener">Source</a>${r.page_date ? `, ${esc(shortDate(r.page_date))}` : ""}` : ""}</li>`).join("")}</ul></details>` : "";
    const open = c && c.open && safeBookLink(c.open.url,e.platform) ? `<button class="u-btn u-gold" data-u="open-entry" data-id="${esc(e.key)}">${esc(c.open.label)}</button>` : "";
    const metric = (value, label) => `<div><b>${value}</b><span>${label}</span></div>`;
    const hidePrice = terms.some(d => d.term || d.withheld) || (terms.length && c && !c.ok);
    const ev = !hidePrice && c && c.ev, head = ev?.available && ev.header ? ev.header : null;   /* SCOUT_SLIP_HEADER: present only from the server */
    const values = head ? metric(esc(head.payout_multiple)+'×','All-hit payout')+metric(pct(head.p_all_win),'All picks win, pushes excluded')+metric(pct(head.expected_return),'Expected return')
      : (ev?.payout ? metric(esc(ev.payout.multiple)+'×',ev.payout.reference_only?'Base all-hit payout':'All-hit payout') : '')
      + (ev?.available ? metric(pct(ev.hit_chance),'Win chance')+metric(pct(ev.ev),'Expected return') : '');
    const tiers = ev?.payout?.reference_only&&ev.payout.tiers ? `<details class="u-det"><summary>Published payout tiers</summary><ul>${Object.entries(ev.payout.tiers).map(([losses,multiple])=>`<li>${e.legs.length-Number(losses)} of ${e.legs.length} correct: ${esc(multiple)}× entry fee</li>`).join('')}</ul><p>Base player-pick rates, checked ${esc(ev.payout.read_at)}. Ties, reboots and DNPs change the tier.</p><a href="https://www.prizepicks.com/help-center/payouts" target="_blank" rel="noopener">PrizePicks payout rules</a></details>` : '';
    const t2 = prog || hidePrice ? null : head2Of(e, c);
    const quote = ready && canPriceEntry(e) ? `<button class="u-quote-open" type="button" data-u="payout-check" data-id="${esc(e.key)}" aria-haspopup="dialog"><svg width="18" height="18" viewBox="0 0 18 18" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="9" cy="9" r="7.2"/><path d="m6.5 11.5 5-5M6 6h1.5m3 6H12"/></svg>Check a payout<svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="m6 3 5 5-5 5"/></svg></button>` : "";
    const math = prog ? "" : t2 ? `${head2Html(t2)}${tiers}` : `${values?`<div class="u-slip-metrics${head?' u-slip-head':''}">${values}</div>`:''}<p class="u-dim">${esc(ev ? ev.available ? 'Server-checked probabilities and payout. Expected return is not a win chance.' : ev.reason : 'Recheck to verify the payout and probability inputs.')}</p>${tiers}`;
    return `<section class="u-entry${ready ? " ready" : ""}${c && !c.ok && !prog ? " refused" : ""}${prog ? " building" : ""}" aria-label="${esc(e.label)} entry"><div class="u-entry-h"><span>${esc(e.label)}<small>${esc([...new Set(e.legs.map((l) => SPORTS[l.sport]))].join(" + "))} · ${plural(e.legs.length, "pick")}</small></span>${seg}</div>
      ${e.legs.map((l, i) => legHtml(l, phase, c && c.open && c.open.legs ? c.open.legs[i] : null, i + 1, head && head.legs ? head.legs[i] : null, t2 && t2.legs ? t2.legs[i] : null)).join("")}
      <div class="u-entry-foot">${unverified ? '<p class="u-dim">Refresh the board and recheck these picks.</p>' : terms.some(d => d.term) ? '<p class="u-dim">Pick multipliers apply to the selected sides. Confirm the final payout in Underdog.</p>' : ""}${math}${quote}${entryP}${rules}${open}
        <div class="u-acts"><button class="u-btn${!open && can ? " u-gold" : ""}" type="button" ${can && !busy ? "" : "disabled"} data-u="track" data-id="${esc(e.key)}">${busy ? "Tracking" : "Track"}</button>${c?.personal ? "" : `<button class="u-btn" type="button" ${ready ? "" : "disabled"} data-u="copy" data-id="${esc(e.key)}">${T.copyBusy ? "Checking" : "Copy"}</button>`}</div></div></section>`;
  }
  function slipTab() {
    const n = T.legs.length, phase = slipPhase();
    const done = T.tracked ? `<div class="u-note good"><b>${plural(T.tracked.n, "pick")} tracked on ${esc(T.tracked.label)}.</b> <button class="u-link" type="button" data-u="tab" data-id="picks">View receipts</button></div>` : "";
    const saved = T.saveFail ? '<p class="u-dim">Your changes will save when the connection returns.</p>' : "";
    if (!n) return `${done}${saved}<p class="u-empty">${HUB && !$("u-hub").hidden ? "No picks yet. Add a side from any board with + Add. Your slip follows your account across every sport." : "Add a line from any board with + Slip tray. It follows your account across CS2, LoL and Sports."}</p>`;
    const retry = phase === "down" ? `<button class="u-link" type="button" data-u="check">Retry</button>` : phase === "fresh" ? `<button class="u-link" type="button" data-u="check">Check again</button>` : "";
    const checks = phase === "fresh" ? `<details class="u-det" ${det("checks")}><summary>Check details</summary><ul>${CHECKS.map((t, i) => `<li><b class="${T.check.fails[i] ? "no" : "yes"}">${T.check.fails[i] ? "Refused" : "Pass"}</b> ${t}${T.check.fails[i] ? ` (${esc(T.check.fails[i])})` : ""}</li>`).join("")}</ul></details>` : "";
    return `${done}<div class="u-status"><p>${statusLine(phase)} ${retry}</p><button class="u-link" type="button" data-u="clear">Clear</button></div>${saved}${checks}${entries().map((e) => entryHtml(e, phase)).join("")}`;
  }
  const countsText = (c) => Object.entries(c || {}).filter(([, n]) => n).map(([k, n]) => `${n} ${STATUS[k] ? STATUS[k].toLowerCase() : k}`).join(" · ");
  /* SCOUT_LINE_MOVE_NOTES (owner 2026-11-07): a settled row whose line was bumped between opening and close says so, from the
     server's closing_lines.move_note - never worked out here. Both lines read differently: "▲ bumped Opened 15.5 (Over won) ·
     closed 16 (push)"; both the same: the board's own "▲ bumped from 15.5" chip. The result beside it is unchanged. */
  function moveHtml(m) {
    if (!m || !m.chip) return "";
    return `<span class="u-bump ${m.dir === "down" ? "down" : "up"}" title="${esc(m.tip)}">${esc(m.chip)}</span>${m.kind === "flip" ? ` <span class="u-move-t">${esc(m.text)}</span>` : ""}`;
  }
  /* date|opponent -> move for the card's past games (closing markers, else L10 vs closing). Past games carry a day, not a match id,
     so a day with two meetings of the same opponent (a group-stage rematch) gets NO note: never one game's note on the other. */
  function movesOf(doc) {
    const out = new Map(), h = doc && doc.history, key = (g) => g.date + "|" + g.opponent;
    const many = (list) => { const n = new Map(); (list || []).forEach((g) => { if (g) n.set(key(g), (n.get(key(g)) || 0) + 1); }); return n; };
    const seen = many(h && h.series), marks = h && h.line_history && h.line_history.closing_marks, games = h && h.closing && h.closing.games;
    const dup = new Set([seen, many(marks), many(games)].flatMap((n) => [...n].filter(([, c]) => c > 1).map(([k]) => k)));
    const put = (list) => (list || []).forEach((g) => { if (g && g.move && !dup.has(key(g)) && !out.has(key(g))) out.set(key(g), g.move); });
    put(marks);
    put(games);
    return out;
  }
  const moveRow = (m, cols, cls) => (m ? `<tr class="${cls || "u-moved"}"><td colspan="${cols}">${moveHtml(m)}</td></tr>` : "");
  /* et-1: a pick no box score carries says so from the start of its game on; it is never a pending pick without an end */
  const noScore = (r) => !!r.no_result && r.status === "pending" && Date.parse(r.start_utc) <= serverNow();
  function receiptHtml(r) {
    const st = noScore(r) ? "none" : r.status, open = T.openPick === r.id, scoutSide = cap(r.scout_side || ""), against = r.scout_side && r.side !== r.scout_side;
    const read = r.std && r.std.text ? r.std.text : `${r.grade || (r.hold === "Research estimate" ? "Model estimate" : r.hold) || (r.research ? "Model estimate" : "Lean")} ${scoutSide}`.trim();   /* sweep-1212: a receipt frozen before it keeps the old hold label; printed in the approved wording */
    const kv = [[r.chance_label || "Model estimate when tracked", r.displayed_p == null ? "None saved for this side" : pct(r.displayed_p)], ["Grader read", read],
      ...("units_model" in r && r.units != null && scoutSide && (r.units > 0 || !sizesOn()) ? [["Grader stake", `${r.units}U on ${scoutSide}`]] : []),   /* ua-1 receipts: the stake shown when tracked */
      ...(against ? [["Your side", `${cap(r.side)}, against Grader`]] : []),
      ["Projection", r.projection == null ? "--" : tenth(r.projection)], ["Book", r.platform_label], ...(r.no_result ? [["Result", r.no_result]] : []), ["Tracked", when(r.tracked_at)], ["Receipt", r.id]];
    const body = open ? `<div class="u-pick-body"><dl class="u-kv">${kv.map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join("")}</dl><ol class="u-time">${(r.timeline || []).map((t) => `<li><time>${esc(when(t.at))}</time>${esc(t.text)}</li>`).join("")}</ol></div>` : "";
    return `<article class="u-pick${FACE_LG[r.sport] ? " u-pick-face" : ""}"><button type="button" aria-expanded="${open}" data-u="pick" data-id="${esc(r.id)}">${faceHtml(r.sport, { key: r.nick, name: r.player, team: r.team, size: 32 })}<span><b>${esc(r.player)} ${cap(r.side)} ${esc(r.line)}</b><small>${esc(SPORTS[r.sport] || "")} · ${esc(r.stat_label)} · ${esc(r.period_label)}${r.platform === "prizepicks" ? " · " + lineKind(r.platform, r.line_type) : ""} · ${esc(r.matchup)}</small>${r.line_move ? `<small class="u-move">${moveHtml(r.line_move)}</small>` : ""}</span><span class="u-st ${esc(st)}">${esc(STATUS[st] || st)}${r.final != null ? ` ${esc(r.final)}` : ""}</span></button>${body}</article>`;
  }
  function picksTab() {
    const d = mineDoc();
    if (!d) return T.mineState === "unavailable" ? '<p class="u-empty">Your receipts are saved. Grader could not read them just now. <button class="u-btn" type="button" data-u="mine-retry">Try again</button></p>' : '<p class="u-empty">Loading receipts</p>';
    if (!d.receipts.length) return '<p class="u-empty">No tracked picks yet.</p>';
    return d.slips.map((t) => {
      const legs = d.receipts.filter((r) => r.slip_id === t.slip_id);
      return legs.length ? `<section class="u-slipcard"><div class="u-slip-h"><b>${esc((PLATFORMS[t.platform] || {}).label || legs[0].platform_label || t.platform)}${t.entry_type ? ` · ${esc(cap(t.entry_type))}` : ""}</b><span>${esc(when(t.tracked_at))}</span><span>${esc(countsText(t.counts))}</span></div>${legs.map(receiptHtml).join("")}</section>` : "";
    }).join("");
  }
  function recordTab() {
    const d = mineDoc();
    if (!d) return T.mineState === "unavailable" ? '<p class="u-empty">Grader could not read your picks just now.</p>' : '<p class="u-empty">Loading your picks</p>';
    const r = d.record, rate = r.hit_rate == null ? "--" : pct(r.hit_rate);
    const row = (g) => `<tr><th scope="row">${esc(g.name)}</th><td>${g.hit}-${g.miss}-${g.push}</td><td>${g.hit_rate == null ? "--" : pct(g.hit_rate)}</td></tr>`;
    return `<div class="u-tiles"><div><b>${r.hit}-${r.miss}-${r.push}</b><span>Hit, miss, push</span></div><div><b>${rate}</b><span>Won of ${r.decided} decided</span></div><div><b>${r.void}</b><span>Void</span></div><div><b>${r.pending}</b><span>Pending</span></div></div>
      <p class="u-dim">${esc(r.rule)} ${esc(r.scope)}.</p>${[...(d.by_sport || []), ...(d.by_platform || [])].length ? `<table class="u-tbl"><thead><tr><th scope="col">Group</th><th scope="col">Hit-miss-push</th><th scope="col">Share won</th></tr></thead><tbody>${[...(d.by_sport || []), ...(d.by_platform || [])].map(row).join("")}</tbody></table>` : ""}`;
  }
  /* Repaint at expiry or when a committed board changes the displayed
     terms. No additional network poll or work for an empty tray. */
  let trayTerms = "";
  function draftStamp() {
    return T.legs.map(l => {
      const d = draftInfo(l);
      if (!d) return "";
      return [d.state, d.term, d.stake, d.withheld, d.row?.scout.stake_basis, d.row?.scout.stake_until, d.row?.scout.grade, d.row?.scout.side, d.row?.event.lock_utc].join("/");
    }).join("|");
  }
  function refreshDraftTerms() {
    if (T.legs.length && (R.me?.features?.draft_terms === true || T.legs.some(l => l.gen)) && draftStamp() !== trayTerms) paintTray();
  }
  function paintTray() {
    if (R.me?.features?.draft_terms === true || T.legs.some(l => l.gen)) trayTerms = draftStamp();
    payoutView?.check();
    if (HUB) HUB.refreshSlip();
    const btn = $("u-tray-btn");
    if (!btn) return;
    const n = T.legs.length, c = freshCheck(), vals = c ? Object.values(c.entries) : [], ready = c ? checkedReady(c) : 0;
    btn.textContent = `Slip tray · ${n}${vals.length ? ` · ${ready} of ${vals.length} ready` : ""}`;
    const box = $("u-tray");
    if (!box.open) return;
    const body = $("u-tray-body"), top = body.scrollTop;
    const tabs = [["slip", `Slip · ${n}`], ["picks", "Receipts"], ["record", "My picks"]];
    keepFocus(box, () => {
      $("u-tray-tabs").innerHTML = tabs.map(([k, l]) => `<button type="button" role="tab" aria-selected="${T.tab === k}" data-u="tab" data-id="${k}">${esc(l)}</button>`).join("");
      body.innerHTML = T.tab === "slip" ? slipTab() : T.tab === "picks" ? picksTab() : recordTab();
    });
    body.scrollTop = top;
  }
  function openTray(tab) {
    if (tab) T.tab = tab;
    if (!$("u-tray").open) $("u-tray").showModal();
    paintTray();
    if (T.tab !== "slip" && T.mineState === "idle") loadMine();
    syncState();
    if (T.legs.length && !freshCheck()) scheduleCheck();
  }

  /* ---- research drawer ---- */
  const P = { rec: null, doc: null, state: "idle", tab: "overview", side: "over", histN: 10, seq: 0, only: null };
  const seriesOf = () => (P.doc && P.doc.history ? P.doc.history.series : null);
  function tallyOf(rec, n) {                                      /* past games at this line when they are here, else the board's own count */
    const res = seriesOf(), line = rec.offer.line, saved = tallies(rec)["l" + n];
    if (!res) return saved;
    const list = res.slice(0, n);
    if (list.length < Math.min(n, 5) || (n === 20 && list.length <= 10)) return saved;
    return { over: list.filter((g) => g.value > line).length, under: list.filter((g) => g.value < line).length, push: list.filter((g) => g.value === line).length, n: list.length };
  }
  function niceStep(x) { const p = Math.pow(10, Math.floor(Math.log10(x))), n = x / p; return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * p; }
  function chartSvg(results, line, side, w, opts) {
    line = Number(line);
    const median = opts && typeof opts.median === "number" && Number.isFinite(opts.median) ? opts.median : null;
    /* opts.dp (dota-cards-1203, an Underdog fantasy card): results, bar titles and the median with exactly that many decimals;
       without it every label is exactly as before */
    const dp = opts && Number.isInteger(opts.dp) ? opts.dp : null, fv = (v) => (dp != null && typeof v === "number" ? v.toFixed(dp) : v);
    /* opponent names in full where they fit, each game's date under its name (audit 2026-11-04); otherwise angled as one
       "name · date" label, so a name is never cut to "benche" */
    const dateOf = (d) => (d.date ? shortDate(String(d.date)) : "");
    const names = results.map((d) => String(d.opponent || "")), dates = results.map(dateOf);
    const flat = Math.max(0, ...names.map((x) => Math.min(x.length, 14)), ...dates.map((x) => x.length));
    const slot0 = (w - 36) / Math.max(1, results.length), angled = flat * 6.2 > slot0 - 4;
    const longest = angled ? Math.max(0, ...results.map((d, i) => Math.min(names[i].length, 14) + (dates[i] ? dates[i].length + 3 : 0))) : flat;
    /* #27: an angled label runs down-left from under its bar; the first one ("ATL · Oct 23") ran past the chart's left edge. The plot
       starts far enough right for the oldest game's label to fit (6.2px a character, cos 40deg = 0.77). */
    const firstLen = results.length ? Math.min(names[results.length - 1].length, 14) + (dates[results.length - 1] ? dates[results.length - 1].length + 3 : 0) : 0;
    const angledLeft = angled ? Math.max(30, Math.ceil(firstLen * 6.2 * 0.77) - Math.floor(Math.min(26, Math.max(6, slot0 * 0.62)) / 2) + 2) : 30;
    const data = results.slice().reverse(), h = angled ? 166 + Math.round(longest * 4.4) : 184, m = { l: angledLeft, r: 6, t: 22, b: angled ? Math.round(longest * 4.4) + 20 : 38 }, pw = w - m.l - m.r, ph = h - m.t - m.b;
    const vals = data.map((d) => d.value), closes = data.map((d) => d.closing).filter((c) => typeof c === "number"), top = Math.max(line, ...vals, ...closes, 1) * 1.12, y = (v) => m.t + ph - (v / top) * ph, base = m.t + ph;
    const slot = pw / data.length, bw = Math.min(26, Math.max(6, slot * 0.62)), step = niceStep(top / 3), every = angled ? Math.ceil(13 / slot) : Math.ceil(44 / slot);
    const label = (x) => (x.length > 14 ? x.slice(0, 13) + "…" : x);
    let out = `<svg viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" aria-hidden="true">`;
    const boxes = [], CH = 6.4;                                   /* bars and value labels: the "Line" label never sits on them */
    for (let t = 0; t <= top; t += step) out += `<line class="grid" x1="${m.l}" x2="${w - m.r}" y1="${y(t)}" y2="${y(t)}"/><text x="${m.l - 6}" y="${y(t) + 3.5}" text-anchor="end">${Math.round(t * 10) / 10}</text>`;
    data.forEach((d, i) => {
      const x = m.l + slot * i + (slot - bw) / 2, yv = y(d.value), push = d.value === line, over = d.value > line, cls = push ? "b-push" : (side === "over" ? over : !over) ? "b-hit" : "b-miss";
      out += `<rect class="${cls}" x="${x}" y="${yv}" width="${bw}" height="${Math.max(base - yv, 1)}" rx="3"><title>${esc(`${shortDate(d.date)} v ${d.opponent}: ${fv(d.value)}`)}</title></rect>`;
      boxes.push([x - 2, yv - 1, x + bw + 2, base]);
      if (i === data.length - 1) { const tw = String(fv(d.value)).length * CH; boxes.push([x + bw / 2 - tw / 2 - 2, yv - 15, x + bw / 2 + tw / 2 + 2, yv - 2]); }
      if (i === data.length - 1) out += `<text x="${x + bw / 2}" y="${yv - 5}" text-anchor="middle">${esc(fv(d.value))}</text>`;
      /* lh-1: the line this game closed at; SCOUT_LINE_MOVE_NOTES: where it opened when it was bumped, and the result at each */
      const mv = d.move, moveTxt = mv ? `opened ${mv.opened}, closed at ${d.closing}, finished ${d.value} (${mv.at_open === mv.at_close ? `${mv.at_open} at both lines` : `${mv.at_open} at ${mv.opened}, ${mv.at_close} at ${mv.closing}`})` : "";
      if (typeof d.closing === "number") out += `<line class="close-mark" x1="${x - 3}" x2="${x + bw + 3}" y1="${y(d.closing)}" y2="${y(d.closing)}"><title>${esc(`${shortDate(d.date)} v ${d.opponent}: ${mv ? moveTxt : `closed at ${d.closing}, finished ${d.value}`}`)}</title></line>`;
      const day = dateOf(d);
      if ((data.length - 1 - i) % every === 0) out += angled ? `<text class="opp" x="${x + bw / 2 + 3}" y="${base + 12}" text-anchor="end" transform="rotate(-40 ${x + bw / 2 + 3} ${base + 12})">${esc(label(String(d.opponent || "")) + (day ? " · " + day : ""))}</text>` : `<text class="opp" x="${x + bw / 2}" y="${h - 21}" text-anchor="middle">${esc(String(d.opponent || ""))}</text>${day ? `<text class="date" x="${x + bw / 2}" y="${h - 7}" text-anchor="middle">${esc(day)}</text>` : ""}`;
    });
    /* audit 2026-11-05 (B6): the dashed line IS the offered line, labelled on the line itself; the median of the games shown is its
       own dotted line with its own label, so the two never read as one */
    const ly = y(line), my = median != null ? y(median) : null, near = my != null && Math.abs(my - ly) < 13;
    const lyLab = Math.max(m.t - 4, ly - 4), myLab = my == null ? null : near && my >= ly ? Math.min(base - 3, my + 12) : Math.max(m.t - 4, my - 4);
    const medTxt = median == null ? "" : `Median ${dp != null ? median.toFixed(dp) : Math.round(median * 10) / 10}`;
    const med = my == null ? "" : `<line class="median-mark" x1="${m.l}" x2="${w - m.r}" y1="${my}" y2="${my}"/><text class="median-lab" x="${m.l + 4}" y="${myLab}">${esc(medTxt)}</text>`;
    if (my != null) boxes.push([m.l + 2, myLab - 11, m.l + 6 + medTxt.length * CH, myLab + 3]);
    /* follow-up 2026-11-06 (B6): the "Line" label goes on the line, right then left, above then below - the first spot that covers
       no bar, no value and no median label; when the bars fill every spot it sits in the top margin, over the plot */
    const lt = `Line ${line}`, lw = lt.length * CH, hits = (b) => boxes.some((q) => b[0] < q[2] && b[2] > q[0] && b[1] < q[3] && b[3] > q[1]);
    const spot = (anchor, yb) => { const x0 = anchor === "end" ? w - m.r - lw : m.l + 4; return { anchor, x: anchor === "end" ? w - m.r : m.l + 4, y: yb, box: [x0, yb - 10, x0 + lw, yb + 3] }; };
    const cands = [spot("end", lyLab), spot("end", ly + 12), spot("start", lyLab), spot("start", ly + 12)].filter((c) => c.box[1] >= m.t - 14 && c.box[3] <= base - 1);
    const pick = cands.find((c) => !hits(c.box)) || spot("end", m.t - 8);
    return out + med + `<line class="line-mark" x1="${m.l}" x2="${w - m.r}" y1="${ly}" y2="${ly}"/><text class="line-lab" x="${pick.x}" y="${pick.y}" text-anchor="${pick.anchor}">${esc(lt)}</text></svg>`;
  }
  function tilesHtml(rec, side) {
    const s = rec.scout, ln = P.doc, m = ln && ln.market && ln.market.available ? (side === "under" ? ln.market.p_under : ln.market.p_over) : null;
    const tile = (v, l, cls) => `<div${cls ? ` class="${cls}"` : ""}><b>${v}</b><span>${esc(l)}</span></div>`;
    const windows = [5, 10, 20].map((n) => [n, tallyOf(rec, n)]).filter(([, t]) => t);
    const hits = windows.length ? windows.map(([n, t]) => tile(`${side === "under" ? t.under : t.over}/${t.n}`, `L${n}, ${cap(side)}`)).join("") : tile("--", "No past results at this line");
    return `<div class="u-tiles">${hits}${tile(printedChanceOf(rec, side) != null ? pct(printedChanceOf(rec, side)) : "--", shownBasis(rec) ? `Chance excluding pushes, ${cap(side)} (push ${pct(shownBasis(rec).p_push)})` : `Grader chance (model estimate), ${cap(side)}`, "gold")}${m != null ? tile(pct(m), `Market chance, ${cap(side)}`) : ""}${tile(s.projection != null ? esc(tenth(s.projection)) : "--", "Projection")}${rec.history.avg != null ? tile(esc(rec.history.avg), "Recent average") : ""}</div>`;
  }
  function chartHtml(rec, side, full) {
    const res = seriesOf(), t = tallies(rec).l10;
    if (!res) {
      if (P.state === "loading") return '<div class="u-skel tall"></div>';
      return `<p class="u-dim">${t ? esc(`Last ${t.n} at this line: ${t.over} over, ${t.under} under, ${t.push} push.`) : "No past results at this line."}</p>`;
    }
    const n = full ? P.histN : 10, list = res.slice(0, n), line = rec.offer.line;
    const seg = full ? `<div class="u-seg" role="group" aria-label="Games shown">${[5, 10, 20].filter((v) => v <= Math.max(res.length, 5)).map((v) => `<button type="button" aria-pressed="${P.histN === v}" data-u="hist" data-id="${v}">L${v}</button>`).join("")}</div>` : `<button class="u-link" type="button" data-u="ptab" data-id="history">Open history</button>`;
    const table = full ? `<details class="u-det" open><summary>Results as a table</summary><table class="u-tbl"><thead><tr><th scope="col">Played</th><th scope="col">Opponent</th><th scope="col">Final</th><th scope="col">Against ${esc(line)}</th></tr></thead><tbody>${(() => { const mv = movesOf(P.doc); return list.map((g) => `<tr><td>${esc(shortDate(g.date))}</td><td>${esc(g.opponent)}</td><td>${esc(g.value)}</td><td>${g.value === line ? "Push" : g.value > line ? "Over" : "Under"}</td></tr>${moveRow(mv.get(g.date + "|" + g.opponent), 4)}`).join(""); })()}</tbody></table></details>` : "";
    return `<div class="u-sec-h"><h3>Past results at this line</h3>${seg}</div><div class="u-chart" data-chart data-n="${n}" role="img" aria-label="${list.length} past results against the line ${esc(line)}"></div><div class="u-legend"><span><i class="h"></i>Hit for ${cap(side)}</span><span><i></i>Miss</span><span><i class="p"></i>Push</span><span><i class="l"></i>Line ${esc(line)}</span></div>${table}`;
  }
  function mapsHtml() {
    const res = seriesOf(), by = new Map();
    (res || []).forEach((g) => (g.maps || []).forEach((name, i) => {
      if (!name || !g.values || g.values[i] == null) return;
      const e = by.get(name) || { n: 0, t: 0 };
      e.n++; e.t += g.values[i];
      by.set(name, e);
    }));
    if (!by.size) return "";
    return `<div class="u-sec-h"><h3>By map, last ${res.length} series</h3></div><table class="u-tbl"><thead><tr><th scope="col">Map</th><th scope="col">Played</th><th scope="col">Average per map</th></tr></thead><tbody>${[...by.entries()].sort((a, b) => b[1].n - a[1].n).map(([name, e]) => `<tr><td>${esc(name)}</td><td>${e.n}</td><td>${(e.t / e.n).toFixed(1)}</td></tr>`).join("")}</tbody></table>`;
  }
  function forecastRange(s, interval, nativeMean) {
    // A replacement estimate has no distribution of its own. A direct model
    // read can keep its interval when the mean is merely rounded for display.
    if (s?.source_hold || (s?.ap && s.ap !== "model")) return null;
    if (s?.ap === "model" && isNum(nativeMean) && isNum(s.projection) && Math.abs(nativeMean - s.projection) > .0050001) return null;
    return Array.isArray(interval) && interval.length === 2 && isNum(interval[0]) && isNum(interval[1])
      && interval[0] < interval[1] ? interval : null;
  }
  function forecastHtml(rec, side) {
    const range = forecastRange(rec.scout, rec.scout.range80);
    const s = rec.scout, p = printedChanceOf(rec, side), val = s.validation || {}, off = s.side && side !== s.side && p == null;
    const board = s.stake_basis === "board";
    const funded = (!board && s.stake_until == null) || (!s.no_stake && isNum(s.stake_until) && serverNow() < s.stake_until * 1000);
    if (funded && isNum(s.stake_until)) HUB?.noteDeadline?.(s.stake_until * 1000);
    const method = board ? (funded ? s.stake_reason : "Board stake expired. Refresh this line. Stake 0U.") : sizeWords(val.detail || s.stake_reason);
    const size = sizesOn() && side === sizeRead(rec)?.side ? sizeOf(rec) : null;
    const stake = size != null ? ` · Stake ${esc(size)}U` : !sizesOn() && side === s.side && funded && (!s.hold || "units_model" in s) && s.units > 0 ? ` · ${board ? "Board stake" : "Stake"} ${esc(s.units)}U` : '';   /* ua-1: a side with no letter yet shows its Lean stake */
    return `<div class="u-forecast"><div class="u-fc-num">${off ? "--" : pct(p)}</div><div><p>${off ? `Grader saved a chance for ${cap(s.side)} only` : `Grader chance (model estimate) of ${cap(side)} ${esc(rec.offer.line)}`}${!off && chanceNote(rec) ? ` <small>${esc(chanceNote(rec))}</small>` : ""}</p><p><b>${esc(verdictText(rec, side))}</b>${stake}</p></div></div>${range ? `<p class="u-dim">80% range ${esc(range[0])} to ${esc(range[1])}</p>` : ""}${method ? `<details class="u-det"><summary>Grade methodology</summary><p>${esc(method)}</p></details>` : ""}`;
  }
  function sidesHtml(rec, side) {
    const b = (sd) => {
      const v = rec.offer[sd];
      return `<button class="u-side" type="button" aria-pressed="${side === sd}" ${v.offered ? "" : "disabled"} data-u="pside" data-id="${sd}"><b>${cap(sd)} ${esc(rec.offer.line)}</b><span${chanceNote(rec) ? ` title="${esc(chanceNote(rec))}"` : ""}>${printedChanceOf(rec, sd) != null ? pct(printedChanceOf(rec, sd)) : "No saved chance"}</span><small>${v.offered ? esc(priceText(rec, sd) || lineLabel(rec)) : "Not offered on " + esc(rec.offer.platform_label)}</small></button>`;
    };
    return `<div class="u-sides">${b("over")}${b("under")}</div>`;
  }
  function booksTable(list, cur) {
    const best = (sd) => {
      const o = list.filter((x) => x.offer[sd].offered && decimalOf(x, sd) != null);
      return o.length < 2 ? null : o.reduce((a, b) => (decimalOf(b, sd) > decimalOf(a, sd) ? b : a));
    };
    const cell = (o, sd) => { const t = priceText(o, sd) || (o.offer[sd].offered ? lineLabel(o) : "Not offered"), top = best(sd) === o; return `<td${top ? ' class="best"' : ""}>${esc(t)}</td>`; };
    return `<table class="u-tbl"><thead><tr><th scope="col">Book</th><th scope="col">Line</th><th scope="col">Over</th><th scope="col">Under</th><th scope="col">Grader</th><th scope="col">Seen</th></tr></thead><tbody>${list.map((o) => {
      const here = o === cur, sp = printedSide(o);     /* pb-2: the printed chance */
      return `<tr${here ? ' class="on"' : ""}><td><button class="u-link" type="button" data-u="pline" data-id="${esc(offerKey(o.offer.platform, o.offer.offer_id))}">${esc(o.offer.platform_label)}</button></td><td>${esc(o.offer.line)}${o.market.line_type !== "standard" ? ` <small>${esc(cap(o.market.line_type))}</small>` : ""}</td>${cell(o, "over")}${cell(o, "under")}<td${chanceNote(o) ? ` title="${esc(chanceNote(o))}"` : ""}>${esc(verdictText(o))}${sp == null ? "" : ` ${pct(sp)}`}</td><td>${o.offer.seen_at ? esc(when(o.offer.seen_at)) : "--"}</td></tr>`;
    }).join("")}</tbody></table>`;
  }
  function booksHtml(rec) {
    const ln = P.doc, list = siblings(rec), same = list.filter((o) => o.offer.line === rec.offer.line), other = list.filter((o) => o.offer.line !== rec.offer.line);
    const market = ln && ln.market ? (ln.market.available ? `<p class="u-dim">Market chance from ${esc(ln.market.source)}: Over ${pct(ln.market.p_over)}, Under ${pct(ln.market.p_under)}.</p>` : `<p class="u-dim">${esc(ln.market.reason)}</p>`) : "";
    const mb = (ln && ln.market_books) || null, price = (v) => (v == null ? "--" : esc(String(v).replace(/^\s*(\S*)\s*\/\s*(\S*)\s*$/, (m, b, a) => { const c = (x) => (Number(x) >= 0 && Number(x) <= 1 ? +(Number(x) * 100).toFixed(1) + "¢" : x); return b && a ? c(b) + " / " + c(a) : a ? "ask " + c(a) : b ? "bid " + c(b) : m; })));
    const mbRow = (b, showLine) => `<tr><td>${esc(b.platform_label)}${showLine ? ` <small>${esc(b.line)}</small>` : ""}</td><td>${price(b.over)}</td><td>${price(b.under)}</td><td>${b.chance != null ? pct(b.chance) : "--"}</td></tr>`;
    const mbHead = '<thead><tr><th scope="col">Book</th><th scope="col">Over</th><th scope="col">Under</th><th scope="col">Its chance</th></tr></thead>';
    const extra = mb ? mb.same.filter((b) => !same.some((o) => o.offer.platform === b.platform)) : [];
    return `<div class="u-sec-h"><h3>Line ${esc(rec.offer.line)}</h3></div>${booksTable(same, rec)}${extra.length ? `<div class="u-sec-h"><h3>Market books at ${esc(rec.offer.line)}</h3></div><table class="u-tbl">${mbHead}<tbody>${extra.map((b) => mbRow(b, false)).join("")}</tbody></table>` : ""}${market}
      ${other.length ? `<div class="u-sec-h"><h3>Other lines</h3><span class="u-tag">Different line</span></div><p class="u-dim">Each line is its own bet with its own forecast.</p>${booksTable(other, rec)}` : ""}
      ${mb && mb.other.length ? `<div class="u-sec-h"><h3>Market books, other lines</h3></div><table class="u-tbl">${mbHead}<tbody>${mb.other.map((b) => mbRow(b, true)).join("")}</tbody></table>` : ""}`;
  }
  function contextHtml(rec) {
    if (!P.doc) return P.state === "loading" ? '<div class="u-skel"></div><div class="u-skel"></div>' : '<p class="u-dim">Context is unavailable right now.</p>';
    const list = (P.doc.context && P.doc.context.rows) || [], drivers = (P.doc.context && P.doc.context.drivers) || [], hh = P.doc.h2h, ln = rec.offer.line;
    const h2h = !hh || !hh.opponent ? "" : `<div class="u-sec-h"><h3>Head-to-head vs ${esc(hh.opponent)}</h3></div>${hh.n ? `<dl class="u-kv"><div><dt>Over ${esc(ln)}</dt><dd>${hh.over} of ${hh.n}</dd></div><div><dt>Under ${esc(ln)}</dt><dd>${hh.under} of ${hh.n}</dd></div><div><dt>Average</dt><dd>${hh.avg == null ? "—" : esc(hh.avg)}</dd></div>${(() => { const mv = movesOf(P.doc); return hh.series.map((g) => { const m = mv.get(g.date + "|" + (g.opponent || hh.opponent)); return `<div><dt>${esc(g.date)}</dt><dd>${esc(g.value)} · ${g.value === ln ? "Push" : g.value > ln ? "Over" : "Under"}${m ? `<small class="u-move">${moveHtml(m)}</small>` : ""}</dd></div>`; }).join(""); })()}</dl><p class="u-dim">Past meetings at today's line. Not a predicted chance.</p>` : `<p class="u-dim">No past meetings with ${esc(hh.opponent)} in this player's saved results.</p>`}`;
    return `${h2h}<div class="u-sec-h"><h3>${rec.sport === "cs2" ? "Player stats and saved inputs" : "Context"}</h3></div>${list.length ? `<dl class="u-kv">${list.map((r) => `<div><dt>${esc(r.label)}</dt><dd>${esc(r.value)}</dd></div>`).join("")}</dl>` : `<p class="u-dim">${rec.sport === "cs2" ? "This forecast saved no context inputs." : "No context is on file for this line."}</p>`}${drivers.length ? `<div class="u-sec-h"><h3>What moved this forecast</h3></div><ul class="u-list">${drivers.map((d) => `<li>${esc(d)}</li>`).join("")}</ul>` : ""}`;
  }
  /* SCOUT_GENIE (features.genie, owner switch): one question about this line, answered by the server from this line's payload only,
     every number checked there; a daily cap per member. Off, the tab is the evidence guide alone, unchanged. */
  /* seq: one number per question; a reply whose seq is no longer current is dropped (bug sweep 2026-11-06 #14: a line change
     mid-question left busy=true for good, a skeleton on every line until a reload) */
  const G = { key: null, q: "", busy: false, ans: null, err: null, quota: null, seq: 0, perm: null, unsaved: null, sent: 0 };
  /* genie-ai: the same question of permission as the card's (upgrade-hub.js permHtml, word for word): G.perm = {q}, or {q: null} for the switch alone */
  const permHtml = () => `<div class="u-gem" id="u-ask-perm" role="dialog" aria-labelledby="u-ask-perm-t" aria-describedby="u-ask-perm-d" tabindex="-1">
      <h4 id="u-ask-perm-t">Let Google’s Gemini read your questions?</h4>
      <div id="u-ask-perm-d"><p>Google’s AI works out what you mean. It gets only the question, not your name, email, account or slips.</p></div>
      <div class="u-gem-row"><button class="u-btn" type="button" data-u="genie-ok" data-id="0">Not now</button><button class="u-btn" type="button" data-u="genie-ok" data-id="1">Allow</button></div>
      <p class="u-gem-note"><a href="/privacy" target="_blank" rel="noopener">Privacy Policy</a></p></div>`;
  const permLine = () => { const s = R.me?.features?.genie_ai; return s !== "yes" && s !== "no" ? "" : `<p class="u-gem-line"><span id="u-ask-ai-s">Google’s Gemini ${s === "yes" ? "reads" : "does not read"} what you type here.</span> <button class="u-link" type="button" id="u-ask-ai" data-u="genie-ai" aria-describedby="u-ask-ai-s">${s === "yes" ? "Turn off" : "Change"}</button></p>`; };
  document.addEventListener('toggle', e => {
    if (e.target?.matches?.("#u-ask details.u-ai-settings")) G.settingsOpen = e.target.open;
  }, true);
  function clearChat(k) {
    Object.assign(G, { key: k, q: "", asked: "", ans: null, err: null, busy: false, perm: null, context: null, turns: [] });
    G.seq++;
  }
  /* a choice whose saving failed after another line was opened, as in upgrade-hub.js (lostLine, choiceLost, G.sent) */
  const lostLine = () => G.unsaved ? '<p class="u-gem-line" role="alert"><span>Your choice about Google’s Gemini was not saved.</span> <button class="u-link" type="button" data-u="genie-again">Try again</button></p>' : "";
  const choiceLost = (e) => ![404, 409].includes(e.status) && !["daily_limit_reached", "line_unavailable"].includes(e.doc?.error);
  const lost = (yes, tok) => { if (G.sent !== tok) return; G.unsaved = { yes }; if (!G.busy && !G.perm && P.tab === "genie") paintDrawer(); };
  function askHtml(rec) {
    const k = [rec.sport, rec.key, rec.offer.platform, rec.offer.offer_id, rec.offer.revision, rec.scout?.read_rev, P.side].join("|");
    if (G.key !== k) clearChat(k);
    const earlier = G.turns.slice(0, G.busy || G.err ? G.turns.length : -1);
    const history = earlier.length ? `<details class="u-talk-log"><summary>Earlier in this chat (${earlier.length})</summary>${earlier.map(x => `<p class="u-talk-q">${esc(x.q)}</p><p>${esc(x.reply.join(" "))}</p>`).join("")}</details>` : "";
    const left = G.quota ? `<p class="u-dim">${G.quota.remaining_questions} of ${G.quota.questions_limit} questions left today.</p>` : "";
    const scoring = /fantasy/i.test(rec.market?.stat_label || "") ? ["How is this fantasy score calculated?"] : [];
    const sugg = [...new Set([...(G.turns.at(-1)?.followups || []), ...scoring, "What is the projection?", "How often did this line hit?", "What is the head-to-head?", "Is there a better line elsewhere?"])];
    // SCOUT_\u{1F9DE}_PERSONA (features.genie_persona): a light genie voice in the intro and the answer opener; the checked sentences are unchanged
    const persona = R.me?.features?.genie_persona === true;
    const out = G.busy ? '<div class="u-skel"></div>' : G.err ? `<p>${esc(G.err)}</p>` : G.ans ? (persona && G.intro ? `<p class="u-genie-intro">${esc(G.intro)}</p>` : "") + G.ans.map((x) => `<p>${esc(x)}</p>`).join("") : "";
    const last = G.turns.at(-1);
    return `<form class="u-ask" id="u-ask" novalidate>
      ${G.perm ? "" : `<div class="u-talk-top">${history || "<strong>Ask Genie</strong>"}${last?'<button type="button" class="u-link" data-u="genie-clear">New chat</button>':""}</div>
      ${G.asked ? `<p class="u-talk-q">${esc(G.asked)}</p>` : ""}
      <div class="u-ask-out" id="u-ask-out" role="status" aria-live="polite" tabindex="-1">${out}${!G.busy && !G.err && last?.sources?.length ? `<p class="u-dim">${esc(last.sources.join(" · "))}</p>` : ""}</div>`}
      <label for="u-ask-q">${last ? "Ask a follow-up" : persona ? "Make a wish about this line" : "Ask about this line"}</label><div class="u-ask-row"><input id="u-ask-q" name="q" type="text" maxlength="300" autocomplete="off" enterkeyhint="send" value="${esc(G.q)}"><button class="u-btn u-gold" type="submit" data-u="genie-ask"${G.busy?' aria-disabled="true"':""}>Ask</button></div>
      ${G.perm ? permHtml() : `<div class="u-ask-sugg" role="group" aria-label="Suggested questions">${sugg.map((x) => `<button class="u-btn" type="button" data-u="genie-ask" data-id="${esc(x)}">${esc(x)}</button>`).join("")}</div>${left}${lostLine()}${permLine() ? `<details class="u-ai-settings"${G.settingsOpen ? " open" : ""}><summary>AI settings</summary>${permLine()}</details>` : ""}`}</form>`;
  }
  async function genieAsk(text, allow) {
    const rec = P.rec, box = $("u-ask-q"), q = (text || (box ? box.value : "") || "").trim();
    if (!rec || G.busy) return;
    G.q = q;
    if (!q) { G.err = "Type a question about this line first."; G.perm = null; paintDrawer(); return; }
    if (allow === undefined && G.perm?.q === q) return permShow(G.at);                 /* this question waits for its answer already */
    if (allow === undefined) G.at = $("u-ask")?.querySelector("[type=submit]").getBoundingClientRect();
    const tok = ++G.seq;
    if (allow !== undefined) Object.assign(G, { unsaved: null, sent: tok });
    Object.assign(G, { busy: true, err: null, ans: null, perm: null, asked: q }); paintDrawer();
    try {
      const d = await api("genie", { sport: rec.sport, book: rec.offer.platform, id: rec.offer.offer_id, revision: rec.offer.revision, read_rev: rec.scout?.read_rev, side: P.side, question: q, dialog: true, ...(G.context ? {context: G.context} : {}), ...(allow === undefined ? { ask_first: true } : { ai_permission: allow }) });
      // Only an explicit, still-latest permission choice follows a card switch.
      if (R.me?.features && (G.seq === tok || (allow !== undefined && G.sent === tok))) R.me.features.genie_ai = d.ai_permission;
      if (G.seq !== tok && allow !== undefined && d.ai_permission === "ask") return lost(allow, tok);   /* answered, not kept */
      if (G.seq !== tok) return void (!G.busy && !G.perm && P.tab === "genie" && paintDrawer());   /* another side or line by now: only the switch is new */
      if (d.ai_permission === "ask" && !d.sentences) { G.perm = { q }; return; }
      G.ans = (d.topics?.[0] === "projection" ? d.sentences : d.reply || d.sentences).map(localSay);
      G.context = d.context || null;
      G.turns = [...G.turns, {q, reply: G.ans, sources: d.sources, followups: d.followups}].slice(-6);
      G.quota = d.quota; G.intro = d.intro || null;
      if (G.q === q) G.q = "";
    } catch (e) {
      if (G.seq !== tok) return void (allow !== undefined && choiceLost(e) && lost(allow, tok));
      const c = e instanceof ApiError ? e.status : 0;
      if (c === 401) {
        Object.assign(G, { turns: [], context: null, q: "", asked: "", quota: null, intro: null, unsaved: null,
          err: "Check your account to continue with Genie." });
        return;
      }
      if (c === 429 && e.doc && e.doc.quota) G.quota = e.doc.quota;
      if (c === 409) {
        G.context = null; G.turns = [];
        loadBoard(rec.sport, true).catch(() => {});  // Never repeat the question on the next forecast.
      }
      G.err = c === 429 ? (e.doc && e.doc.error === "daily_limit_reached" ? (R.me?.features?.genie_persona ? "\u{1F9DE} Your wishes are spent for today. They reset at midnight UTC." : "You have used today's questions. They reset at midnight UTC.") : "Too many questions in a minute. Try again shortly.")
        : c === 409 ? "The line or forecast changed. Reopen the card to see the current offer." : c === 413 ? "Keep the question under 300 characters." : "The Genie is unavailable right now.";
    } finally { if (G.seq === tok) { G.busy = false; paintDrawer(); if (G.perm) permShow(G.at); } }
  }
  /* genie-ai: brings the panel of permission whole into sight with none of its buttons or links on `at`, the place (a rect) of the button just
     pressed: a second tap on that point must not give the answer. Moves the list as little as that needs, not at all when it is so already. */
  function showClear(el, at) {
    let c = el.parentElement;
    while (c && !(c.scrollHeight > c.clientHeight + 1 && /auto|scroll/.test(getComputedStyle(c).overflowY))) c = c.parentElement;
    c = c || document.scrollingElement;
    el.scrollIntoView({ block: "nearest" });
    const from = c.scrollTop, title = el.querySelector("h4"), taps = [...el.querySelectorAll("button, a")], all = [title, ...taps];
    /* the bar at the bottom of the card may come up only after this */
    const foot = c.getBoundingClientRect().bottom - Math.max(0, ...[...c.children].filter((n) => { const s = getComputedStyle(n); return s.position === "sticky" && s.bottom === "0px"; }).map((n) => n.offsetHeight));
    const clear = (n) => { const r = n.getBoundingClientRect(); return !at || r.right + 28 <= at.left || r.left - 28 >= at.right || r.bottom + 28 <= at.top || r.top - 28 >= at.bottom; };   /* 28: a phone gives a tap beside a button to the button */
    const seen = (n) => { const r = n.getBoundingClientRect(), x = (r.left + r.right) / 2; return r.bottom <= foot && [r.top + 1, r.bottom - 1].every((y) => n.contains(document.elementFromPoint(x, y))); };
    /* a list that ends too soon gets some room under the panel; on a low screen the policy's link, then the buttons, may be a scroll away */
    for (const [must, room] of [[all, ""], [all, "200px"], [all.filter((n) => n.tagName !== "A"), "200px"], [[title], "200px"]]) {
      el.style.marginBottom = room;
      for (let d = 0; d < c.clientHeight; d += 8) for (const to of d ? [from + d, from - d] : [from]) {
        if (to < 0 || to > c.scrollHeight - c.clientHeight + 1) continue;
        c.scrollTop = to;
        if (taps.every(clear) && must.every(seen)) return;
      }
    }
    el.scrollIntoView({ block: "center" });
  }
  /* at: the button just pressed. A press in the first moments is no answer (genie-ok) */
  function permShow(at) { const el = $("u-ask-perm"); if (!el || !G.perm) return; el.focus({ preventScroll: true }); showClear(el, at); G.perm.at = performance.now(); }
  /* Allow / Not now (Escape = Not now): the choice goes with the question that waited for it, or alone from the switch under the answer */
  async function genieAllow(yes) {
    const p = G.perm;
    if (!p || G.busy) return;
    if (p.q !== null) { const done = genieAsk(G.q.trim() || p.q, yes); $("u-ask-out")?.focus({ preventScroll: true }); return done; }
    G.perm = null;
    if (yes) return genieSwitch(true);
    paintDrawer(); $("u-ask-ai")?.focus({ preventScroll: true });
  }
  async function genieSwitch(yes) {
    if (G.busy) return;
    const tok = ++G.seq, again = !!G.unsaved;
    Object.assign(G, { busy: true, err: null, ans: null, unsaved: null, sent: tok }); paintDrawer();
    try { const d = await api("genie", { ai_permission: yes }); if (R.me?.features && G.sent === tok) R.me.features.genie_ai = d.ai_permission; }
    catch (e) { if (G.seq === tok && !again) G.err = "Your choice was not saved. Try again."; else if (G.sent === tok) G.unsaved = { yes }; }
    finally { if (G.seq === tok) { G.busy = false; paintDrawer(); $("u-ask-ai")?.focus({ preventScroll: true }); } else if (!G.busy && !G.perm && P.tab === "genie") paintDrawer(); }   /* another line by now: only the switch is new */
  }
  function genieHtml(rec) {
    const doc=P.doc, s=rec.scout, side=P.side, t=tallyOf(rec,10), list=siblings(rec), other=list.filter(r=>r.offer.platform!==rec.offer.platform);
    return `${R.me?.features?.genie ? askHtml(rec) : ""}<div class="u-genie"><span class="u-tag">Grader evidence guide</span><h3>What would you like to check?</h3><p class="u-dim">Answers use this offer's saved forecast and research data. No invented stats, web guesses or new predictions.</p>
      <details class="u-det" open><summary>What supports this pick?</summary><p>${esc(rec.player.name)} has a saved projection of ${s.projection==null?'unavailable':esc(tenth(s.projection))} for ${esc(rec.market.period_label)} ${esc(rec.market.stat_label)}. ${s.chance_withheld?'Grader shows no chance on this line.':printedChanceOf(rec,side)==null?'No probability was saved for the selected side.':`The saved chance for ${cap(side)} ${esc(rec.offer.line)}${shownBasis(rec)?', excluding pushes,':''} is ${pct(printedChanceOf(rec,side))}${shownBasis(rec)?` (push ${pct(shownBasis(rec).p_push)})`:''}.`} ${s.hold&&s.hold.reason?esc(String(s.hold.reason).replace(/[.\s]+$/,''))+'.':''}</p>${doc&&doc.forecast?`<p class="u-dim">Forecast ${esc(doc.forecast.id||'ID unavailable')} · model ${esc(doc.forecast.model_version||s.model_version||'unavailable')}</p>`:''}</details>
      <details class="u-det"><summary>How often did this line hit?</summary><p>${t?`${side==='under'?t.under:t.over} of ${rec.history_part?'':'the last '}${t.n} comparable results hit ${cap(side)} at today's line of ${esc(rec.offer.line)}; ${t.push||0} pushed. This is historical frequency, not a forecast.`:'Comparable past-game results are not available for this line.'}</p><button class="u-link" data-u="ptab" data-id="history">Inspect each result</button></details>
      <details class="u-det"><summary>Is there a better line elsewhere?</summary><p>${other.length?other.slice(0,8).map(r=>`${esc(r.offer.platform_label)} lists ${esc(r.offer.line)} (${esc(r.market.line_type)}), seen ${esc(when(r.offer.seen_at))}.`).join(' '):'No other platform offer is available for this exact event, player, stat and period.'}</p><p class="u-dim">Different lines and payout types are not interchangeable. Compare the actual offer before adding it.</p><button class="u-link" data-u="ptab" data-id="books">Compare sources</button></details>
      <details class="u-det"><summary>What should I verify before tracking?</summary><p>Confirm ${esc(rec.market.period_label)}, the ${esc(rec.offer.platform_label)} line and offered side, the start time, and any player context. Grader rechecks the exact revision when you track. ${esc(s.stake_reason||'Saved probabilities can be wrong; the performance record shows their measured accuracy.')}</p><button class="u-link" data-u="ptab" data-id="context">View saved context</button></details></div>`;
  }
  function paintDrawer() {
    const box = $("u-drawer"), rec = P.rec;
    if (!box.open || !rec) return;
    formExpiry(P.doc?.record, P.doc);
    if (P.doc?.record?.history_until != null) periodHistory(P.doc.record, P.doc);
    const side = P.side, body = P.tab === "genie" ? genieHtml(rec) : P.tab === "history" ? chartHtml(rec, side, true) + mapsHtml() : P.tab === "books" ? booksHtml(rec) : P.tab === "context" ? contextHtml(rec)
      : tilesHtml(rec, side) + chartHtml(rec, side, false) + forecastHtml(rec, side) + sidesHtml(rec, side);
    const tabs = (P.only || ["overview", "history", "books", "context", "genie"]).map((t) => `<button type="button" role="tab" aria-selected="${P.tab === t}" data-u="ptab" data-id="${t}">${t==='genie'?'Ask the Genie':cap(t)}</button>`).join("");
    const lines = siblings(rec), distinct = [...new Map(lines.map((o) => [o.offer.line, o])).values()];
    const picker = distinct.length > 1 ? `<span class="u-lines" role="group" aria-label="Lines on this prop">${distinct.map((o) => `<button type="button" aria-pressed="${o.offer.line === rec.offer.line}" data-u="pline" data-id="${esc(offerKey(o.offer.platform, o.offer.offer_id))}">${esc(o.offer.line)}</button>`).join("")}</span>` : `<b class="u-line">${esc(rec.offer.line)}</b>`;
    const refusal = addRefusal(rec, side), inSlip = T.legs.find((l) => l.id === legId(rec, side)), note = started(rec) ? `<p class="u-note">${esc(startWord(rec))}</p>` : "";
    const scroll = $("u-drawer-body") ? $("u-drawer-body").scrollTop : 0;
    /* bug #56: the drawer is modal, so its toasts live inside it (as the tray's do); the same node is kept across repaints so a
       toast raised just before a repaint (padd: say() then paintDrawer()) stays on screen */
    let toast = box.querySelector(".u-toast");
    if (!toast) { toast = document.createElement("div"); toast.className = "u-toast"; toast.setAttribute("role", "status"); toast.setAttribute("aria-live", "polite"); }
    keepFocus(box, () => { box.innerHTML = `<div class="u-d-head"><div><h2 id="u-drawer-title">${esc(rec.player.name)}</h2>${picker}<p>${esc(SPORTS[rec.sport])} · ${esc(rec.market.stat_label)} · ${esc(rec.market.period_label)} · ${esc(rec.offer.platform_label)}</p><p>${esc(rec.player.team)}${rec.player.role ? " " + esc(cardPosition(rec)) : ""} · ${esc(rec.event.label)}${rec.event.competition ? " · " + esc(rec.event.competition_label || rec.event.competition) : ""} · ${esc(when(rec.event.start_utc))}${rec.event.best_of ? ` · BO${esc(rec.event.best_of)}` : ""}${rec.offer.moved_from != null ? ` · Moved from ${esc(rec.offer.moved_from)}` : ""}</p></div><button class="u-x" type="button" aria-label="Close research" data-u="pclose">${X_ICON}</button></div>
      <div class="u-tabs" role="tablist" aria-label="Research sections">${tabs}</div><div class="u-d-body" id="u-drawer-body" tabindex="0">${note}${body}</div>
      <div class="u-d-foot">${refusal && !inSlip ? `<p class="u-dim" role="status">${esc(refusal)}</p>` : ""}<div class="u-acts">${R.me.features?.book_links&&(['cs2','lol','nba','nfl'].includes(rec.sport)||rec.offer.has_entry_link===true)&&rec.offer.platform==='underdog'&&!refusal?'<button class="u-btn" type="button" data-u="open-line">Open in Underdog</button>':''}<button class="u-btn" type="button" data-u="tray">Slip tray · ${T.legs.length}</button><button class="u-btn u-gold" type="button" ${refusal && !inSlip ? 'aria-disabled="true"' : ""} data-u="padd">${inSlip ? "Remove from slip tray" : `Add ${cap(side)} ${esc(rec.offer.line)} on ${esc(rec.offer.platform_label)}`}</button></div></div>`; });
    box.appendChild(toast);
    $("u-drawer-body").scrollTop = scroll;
    const res = seriesOf();
    if (res) box.querySelectorAll("[data-chart]").forEach((el) => { el.innerHTML = chartSvg(res.slice(0, +el.dataset.n), rec.offer.line, side, Math.max(240, Math.round(el.clientWidth))); });
  }
  /* cards-1222 (features.cards_ready, on unless the server sends false; SCOUT_FAST_PAGES=0 turns it off too): a card on screen is read
     before it is tapped. A copy is used for as long as the board itself is kept (BOARD_KEEP), and only while its row is the row it was
     read for: line, prices, side, chances, letter, stake, projection, hold. A row that changed drops the copy and the card reads again. */
  const cardsReady = () => window.scoutFast === true && !TOKEN && !SESSION.ended && !SESSION.changed && R.me?.features?.cards_ready !== false && !!window.scoutCards;
  const rowSig = (r) => JSON.stringify([r.offer.line, r.offer.revision, r.offer.moved_from, r.offer.over, r.offer.under, r.state, r.event.start_utc, r.event.status, r.slip_ok, r.personal_0u === true, !!r.history?.l5?.n,
    Object.entries(r.scout).filter(([f]) => f !== "forecast_at").sort(([a], [b]) => (a < b ? -1 : 1))]);
  const SHOWN = ["side", "p_side", "p_over", "p_under", "grade", "units", "projection", "hold", "exchange_until", "donor_until"];
  const sameShown = (a, b) => a.offer.line === b.offer.line && a.history_until === b.history_until && a.scout.alternate_until === b.scout.alternate_until && SHOWN.every((f) => JSON.stringify(a.scout[f] ?? null) === JSON.stringify(b.scout[f] ?? null));
  /* ct-1204 (card speed): one read per card at a time - a hover / press prefetch and the click that follows share it */
  const LINE_INFLIGHT = {};
  // A failed foreground tap may recheck one exact NBA inventory offer after its
  // board renews. Never use an earlier card or cache an unverified replacement.
  async function confirmAlternate(r) {
    if (r.sport !== "nba" || r.offer.platform !== "prizepicks" || !/^i-(?:v-)?[a-f0-9]{24}$/.test(r.offer.offer_id) ||
        !r.research_only || r.slip_ok !== false || r.scout.units !== 0 ||
        LINE_INFLIGHT[researchKey(r)]) return;
    window.scoutCards?.drop?.(r);
    return apiOnce("line?sport=nba&book=prizepicks&id=" + encodeURIComponent(r.offer.offer_id));
  }
  function researchDoc(rec, alone) {
    try { return researchShared(rec, false, alone === true); } catch (e) { return Promise.reject(e); }   /* always a promise, as when it was async */
  }
  // Inventory estimates can change under the literal "line-only" read revision.
  // This key belongs to the card, never to a quote, slip or saved pick.
  function lineOnlyRead(r) {
    const s = r?.scout;
    if (s?.read_rev !== "line-only" || !["nba", "nfl"].includes(r.sport) || r.extra || r.price_ladder_only ||
        r.inventory_only !== true || r.research_only !== true || r.slip_ok !== false ||
        !["prizepicks", "underdog"].includes(r.offer.platform) || !["standard", "over only"].includes(r.market.line_type)) return "";
    return "|" + JSON.stringify([r.market.line_type, s.side, s.grade, s.projection, s.p_side, s.p_over, s.p_under, s.p_push]);
  }
  // Same exact identity for prefetched, in-flight and already returned cards.
  const researchKey = rec => JSON.stringify([rec.sport, rec.offer.platform, rec.offer.offer_id, rec.offer.revision,
    rec.scout.read_rev, rec.event.id, rec.player.key, rec.market.stat, rec.market.period, rec.offer.line,
    // A warm board can have the same price and forecast as the cold response.
    rec.sport === "dota" && !!rec.history?.l5?.n, ...(rec.history_until == null ? [] : [rec.history_until]),
    ...(rec.scout.alternate_until == null ? [] : ["form", rec.scout.alternate_until]),
    ...(rec.scout.exchange_until == null ? [] : ["exchange", rec.scout.exchange_until]),
    ...(rec.scout.donor_until == null && !rec.scout.donor_expired ? [] : ["donor", rec.scout.donor_until])]) + lineOnlyRead(rec);
  function cachedResearch(rec, k = researchKey(rec)) {
    const had = R.lines[k], age = had && Date.now() - had.at;
    return had && age >= 0 && age < (had.early && cardsReady() ? BOARD_KEEP : 15000) && researchKey(had.doc.record) === k
      && (!had.sig || had.sig === rowSig(rec)) ? had.doc : null;
  }
  /* cardswitch-1223: the open player's other props are read ahead. The same revision and forecast is the same document, so it is shown
     at once for ten minutes; the hub reads it again quietly when it is older than a minute. */
  function keptResearch(rec) {
    const k = researchKey(rec), had = R.lines[k];
    return had && Date.now() - had.at < 600000 && researchKey(had.doc.record) === k && (!had.sig || had.sig === rowSig(rec)) ? had : null;
  }
  function researchShared(rec, again, alone) {              /* alone: the line only, without the research that leaves beside a tap */
    const k = researchKey(rec), doc = again ? null : cachedResearch(rec, k);
    if (doc) return Promise.resolve(doc);
    if (!again && LINE_INFLIGHT[k]) LINE_INFLIGHT[k].opened = true;
    if (LINE_INFLIGHT[k]) return LINE_INFLIGHT[k];
    const p = researchRead(rec, k, again, () => p.opened);
    if (!rec.cs2_research_only && cardsReady() && !again && !alone) try { window.scoutCards.beside(rec, stillRow(rec)); } catch (e) { /* the card asks for it itself */ }
    LINE_INFLIGHT[k] = p;
    const clear = () => { if (LINE_INFLIGHT[k] === p) delete LINE_INFLIGHT[k]; };
    p.then(clear, e => {
      // A quiet recheck must also retire the old card held for prop switching.
      if (LINE_INFLIGHT[k] === p && (e?.message === "offer_changed" ||
          (e?.status === 404 && e.doc?.error === "not found"))) delete R.lines[k];
      clear();
    });
    return p;
  }
  async function researchRead(rec, k, ahead, opened) {
    const doc = await api(`line?${rec.sport === "cs2" ? "" : "sport=" + rec.sport + "&"}book=${encodeURIComponent(rec.offer.platform)}&id=${encodeURIComponent(rec.offer.offer_id)}${rec.cs2_research_only ? "&facts=1" : ""}`);
    // A refresh may return a different revision. Never chart/add it as the selected offer.
    const now = doc.record, on = cardsReady();
    formExpiry(now, doc);
    formExpiry(rec);
    if (now?.history_until != null) periodHistory(now, doc);
    if (rec.history_until != null && serverNow() >= rec.history_until * 1000) { retireHistory(); periodHistory(rec); }
    /* a tap that was handed an early copy which is not what its row says: the copy goes and the card is read, once, as always */
    if (on && !ahead && !(now && now.scout && now.offer && now.offer.revision === rec.offer.revision && now.scout.read_rev === rec.scout.read_rev && sameShown(now, rec))
      && window.scoutCards.drop(rec)) return researchRead(rec, k, ahead);
    if (!now || now.sport !== rec.sport || now.offer.platform !== rec.offer.platform
      || now.offer.offer_id !== rec.offer.offer_id || now.offer.revision !== rec.offer.revision || now.offer.line !== rec.offer.line)
      throw new Error('offer_changed');
    if (propKey(now, true) !== propKey(rec, true)) {
      // A quote-only board can use source IDs instead of resolved player and
      // event IDs. Ask for the board again, never follow a different identity.
      const changed = new Error('offer_changed');
      changed.inventoryChanged = !!(rec.offer.revision && rec.offer.offer_id &&
        now.market.stat === rec.market.stat && now.market.period === rec.market.period &&
        now.market.line_type === rec.market.line_type && (now.inventory_only === true) !== (rec.inventory_only === true));
      throw changed;
    }
    const lineOnly = rec.scout.read_rev === "line-only" && now.scout.read_rev === "line-only";
    const before = lineOnly && lineOnlyRead(rec), after = lineOnly && lineOnlyRead(now);
    if (now.scout.read_rev !== rec.scout.read_rev || before !== after) {
      // Both records describe the exact same quote. This response is still
      // invalid for the row. Let a foreground tap refresh that sport once.
      const changed = new Error('offer_changed');
      // A tap can share an in-flight early read. Only the active selection
      // handles this signal. An early read alone cannot request a board.
      const active = !ahead || (opened?.() && ["nba", "nfl"].includes(rec.sport) &&
        ["prizepicks", "underdog"].includes(rec.offer.platform) && !rec.extra && !rec.price_ladder_only);
      const recheck = active && (!lineOnly || (before && after && now.market.line_type === rec.market.line_type));
      changed.researchUpdated = !!(recheck && now.scout.read_rev && rec.scout.read_rev && rec.offer.revision);
      throw changed;
    }
    if (ahead && !sameShown(now, rec)) throw Error("offer_changed");      /* read early and not what the row says: never kept, the tap reads */
    delete R.lines[k];                                            /* the newest read goes last: the oldest leaves first */
    R.lines[k] = {doc, at: Date.now(), sig: on ? rowSig(rec) : null, early: on && sameShown(now, rec)};
    const keys = Object.keys(R.lines);
    keys.slice(0, Math.max(0, keys.length - (on ? 48 : 32))).forEach(x => delete R.lines[x]);
    return doc;
  }
  /* true while the board still carries this row as it was read (the hub names the row: also an extra book's) */
  const AHEAD = { row: null, batch: null, stop: 0, tried: new Map(), asked: new Map() };
  function stillRow(rec) {
    const id = offerKey(rec.offer.platform, rec.offer.offer_id), sig = rowSig(rec);
    return () => { const r = AHEAD.row ? AHEAD.row(rec.sport + "|" + id) : R.boards[rec.sport]?.recs.get(id); return !!r && rowSig(r) === sig; };
  }
  /* how old this row's copy is (ms), or null when there is none the card could open on */
  function cardAge(rec) { const k = researchKey(rec); return cachedResearch(rec, k) && R.lines[k].early ? Date.now() - R.lines[k].at : null; }
  const itemOf = (r) => [r.sport, r.offer.platform, r.offer.offer_id].map(encodeURIComponent).join(":");
  const breath = () => new Promise((res) => setTimeout(res, 30));
  /* Reads these rows' cards ahead of the tap. One request for all of them (GET lines); where the server has no such route, one card
     after the other. Never retried, never an open or a view: the same shared answers a tap reads. go() false = the member is doing
     something: stop between cards. -> "ok" | "later" (some are still being made) | "stop" (server busy or no connection: nothing more for a minute) | "single" (no batch route) */
  async function cardsAhead(recs, go = () => true, renew = 0) {
    if (!cardsReady()) return "stop";
    if (Date.now() < AHEAD.stop) return "stop";
    const V = window.scoutCards;
    const due = recs.filter((r) => { if (r.cs2_research_only) return false; const a = cardAge(r), k = researchKey(r); return (a == null || (renew && a >= renew)) && !LINE_INFLIGHT[k] && AHEAD.tried.get(k) !== rowSig(r); });
    if (!due.length) return AHEAD.batch === false ? "single" : "ok";
    const rest = (ms) => { AHEAD.stop = Date.now() + ms; return "stop"; };
    new Set(due.map((r) => r.sport)).forEach((s) => V.odds(s));
    /* the held answer goes through the card's own read (record, revision and HLTV checks), one card at a time */
    const done = (r) => AHEAD.tried.set(researchKey(r), rowSig(r));
    const take = async (r) => { try { await researchShared(r, true); V.pictures(r); } catch (e) { V.drop(r); done(r); } };
    for (const m of [AHEAD.tried, AHEAD.asked]) if (m.size > 200) m.clear();
    if (AHEAD.batch !== false) {
      const list = due.slice(0, 8).map((r) => ({ rec: r, item: itemOf(r), good: stillRow(r) }));
      const ctl = new AbortController(), t = setTimeout(() => ctl.abort(), 15000);
      let st = 0, wait = 0, b = null;
      const p = fetch(API + "lines?items=" + encodeURIComponent(list.map((x) => x.item).join(",")), { signal: ctl.signal, credentials: "same-origin", cache: "no-store", priority: "low" })
        .then(async (r) => {
          st = r.status; wait = +(r.headers.get("Retry-After") || 0) * 1000 || 0;
          const at = Date.now(), doc = r.ok ? await r.json() : null;
          return isObj(doc) && isObj(doc.cards) ? (b = { doc, at, date: Date.parse(r.headers.get("Date") || ""), served: Date.parse(r.headers.get("X-Served-At") || "") || Date.parse(r.headers.get("Date") || "") }) : null;
        }).catch(() => null).finally(() => clearTimeout(t));
      const got = await V.many(list, p);
      if (!b) {
        if (st === 404 || st === 200) AHEAD.batch = false;        /* no such route here: single reads from now on */
        else return rest(st === 429 || st === 503 ? Math.max(60000, wait) : 60000);
      } else {
        AHEAD.batch = true;
        /* a card the server is still making (not_ready) is asked for again a little later, three times at most */
        const making = new Set(Array.isArray(b.doc.not_ready) ? b.doc.not_ready : []);
        let later = false;
        for (let i = 0; i < list.length; i++) {
          const r = list[i].rec;
          if (!got[i]) {
            const k = researchKey(r), n = (AHEAD.asked.get(k) || 0) + 1;
            AHEAD.asked.set(k, n);
            if (making.has(list[i].item) && n < 4) later = true; else done(r);
            continue;
          }
          AHEAD.asked.delete(researchKey(r));
          if (go()) { await take(r); await breath(); }  /* stopped: the answers stay held, a tap takes them */
        }
        return b.doc.busy === true ? rest(60000) : later || due.length > list.length ? "later" : "ok";
      }
    }
    for (const r of due.slice(0, 4)) {
      if (!go()) break;
      if (AHEAD.batch === false && cardAge(r) != null) continue;
      const st = await V.one(r, stillRow(r));
      if (st === 200) await take(r); else if (st === 429 || st === 503 || st === 0) return rest(60000);
      done(r);                                                    /* once per row: 700 phones never poll single cards */
      await breath();
    }
    return "single";
  }
  async function loadLine() {
    const rec = P.rec, seq = ++P.seq;
    P.doc = null; P.state = "loading";
    paintDrawer();
    try {
      const doc = await researchDoc(rec);
      if (seq === P.seq) { P.doc = doc; P.state = "ok"; }
    } catch (e) { if (seq === P.seq) P.state = "unavailable"; }
    if (seq === P.seq) paintDrawer();
  }
  /* only: the tabs to show. The Research hub card already shows the overview, history and context, so its drawer keeps the rest */
  function research(rec, tab, only, side) {
    P.only = Array.isArray(only) && only.length ? only : null;
    P.rec = rec; P.tab = tab || (P.only ? P.only[0] : "overview"); P.side = side || rec.scout.side || "over";
    if (!rec.offer[P.side].offered) P.side = P.side === "over" ? "under" : "over";
    if (!$("u-drawer").open) $("u-drawer").showModal();
    loadLine();
  }

  /* ---- feedback + shell ---- */
  let toastT;
  function say(msg, undo, label) {
    const box = document.querySelector("dialog[open].u-dialog"), t = (box && box.querySelector(".u-toast")) || $("u-toast");
    document.querySelectorAll(".u-toast").forEach((x) => { x.textContent = ""; x.classList.remove("on"); });
    t.textContent = msg; t.classList.add("on");
    /* T10: an action that empties the slip carries an Undo for as long as its note shows (8 s) */
    if (undo) { const b = document.createElement("button"); b.type = "button"; b.className = "u-toast-undo"; b.textContent = label || "Undo";
      b.addEventListener("click", () => { t.classList.remove("on"); undo(); }); t.append(" ", b); }
    clearTimeout(toastT);
    toastT = setTimeout(() => t.classList.remove("on"), undo ? 8000 : 3200);
  }
  /* desktop: dock the tray button in the page's own top bar (re-docked when a page redraws its header); phone: bottom corner */
  function dockTray() {
    const wide = matchMedia("(min-width:1025px)");
    const place = () => {
      const btn = $("u-tray-btn"), head = document.querySelector("header.sw-top") || document.querySelector("body header");
      if (!btn) return;
      if (wide.matches && head) {
        if (btn.parentNode !== head) head.appendChild(btn);
        btn.classList.add("u-docked");
      } else {
        if (btn.parentNode !== document.body) document.body.appendChild(btn);
        btn.classList.remove("u-docked");
      }
    };
    place();
    wide.addEventListener("change", place);
    /* phone: the bar sits on top of a fixed bottom nav (CS2 sections) or the Sports slip-draft bar when one is on screen */
    const lift = () => {
      let h = 0;
      for (const el of [$("modes"), $("sw-tray")]) {
        if (!el || el.hidden) continue;
        const cs = getComputedStyle(el), r = el.getBoundingClientRect();
        if (cs.position === "fixed" && cs.display !== "none" && r.height && r.bottom >= innerHeight - 2) h = Math.max(h, Math.round(r.height));
      }
      document.documentElement.style.setProperty("--u-tray-lift", h + "px");
    };
    lift();
    addEventListener("resize", guard(lift));
    new MutationObserver(guard(lift)).observe(document.body, { attributes: true, attributeFilter: ["class"] });
    document.addEventListener("scout-classic-mount", guard(lift));
    setInterval(guard(lift), 2000);
    const head = document.querySelector("header.sw-top");
    if (head) new MutationObserver(() => { if (wide.matches && !head.contains($("u-tray-btn"))) place(); }).observe(head, { childList: true });
  }
  function mountShell() {
    document.body.insertAdjacentHTML("beforeend", `<button class="u-tray-btn" id="u-tray-btn" type="button" aria-haspopup="dialog">Slip tray · 0</button>
      <dialog class="u-dialog u-right" id="u-drawer" aria-labelledby="u-drawer-title"></dialog>
      <dialog class="u-dialog u-right" id="u-tray" aria-labelledby="u-tray-title"><div class="u-d-head"><div><h2 id="u-tray-title">Slip tray</h2><p>One account slip across CS2, LoL and Sports. Your other slips stay where they are.</p></div><button class="u-x" type="button" aria-label="Close slip tray" data-u="tclose">${X_ICON}</button></div><div class="u-tabs" id="u-tray-tabs" role="tablist" aria-label="Slip tray sections"></div><div class="u-d-body" id="u-tray-body" tabindex="0"></div><div class="u-toast" role="status" aria-live="polite"></div></dialog>
      <div class="u-toast" id="u-toast" role="status" aria-live="polite"></div>`);
    document.documentElement.classList.add("sc-tray-on");                                   /* the button is shown (v3/shell.css) */
    $("u-tray-btn").addEventListener("click", () => openTray());
    dockTray();
    document.addEventListener("click", guard((e) => {
      const t = e.target.closest("[data-u]");
      if (t && !t.disabled && t.getAttribute("aria-disabled") !== "true" && ACT[t.dataset.u]) {
        e.preventDefault();
        e.stopPropagation();
        ACT[t.dataset.u](t.dataset.id, t);
        return;
      }
      if (e.target.classList && e.target.classList.contains("u-dialog")) e.target.close();    /* a click on the backdrop */
    }), true);
    document.addEventListener("submit", (e) => { if (e.target && e.target.id === "u-ask") { e.preventDefault(); guard(() => genieAsk())(); } }, true);
    document.addEventListener("input", (e) => { if (e.target && e.target.id === "u-ask-q") G.q = e.target.value; }, true);
    document.addEventListener("keydown", (e) => {                 /* Escape in the Ask tab's permission panel = Not now; the research sheet stays open */
      if (e.key !== "Escape" || !G.perm || [...document.querySelectorAll("dialog[open]")].pop() !== $("u-drawer") || !$("u-ask-perm")) return;
      e.preventDefault(); e.stopPropagation(); guard(() => genieAllow(false))();
    }, true);
    document.addEventListener("toggle", (e) => {
      const k = e.target.dataset ? e.target.dataset.det : null;
      if (k) { if (e.target.open) T.open.add(k); else T.open.delete(k); }
    }, true);
    window.addEventListener("focus", guard(() => { syncState(); if (T.mine) loadMine(); }));
    const cancelAdvice = () => { for (const read of adviceReads) read.abort(); };
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) cancelAdvice();
      else if (T.legs.length && !adviceReads.size && T.advice?.sig !== sig()) scheduleAdvice();
    });
    window.addEventListener("pagehide", () => { cancelAdvice(); if (T.pending) pushState(false, true); });
    setInterval(guard(() => {
      if (document.hidden) return;
      removeStarted();
      refreshDraftTerms();
      if (T.saveFail) { if (T.ready) pushState(); else loadState(); }
      if (T.legs.length && !T.checking && !freshCheck() && (T.checkErr !== "down" || Date.now() >= (T.checkNext || 0))) { T.checkErr = null; scheduleCheck(); }
    }), 5000);
    /* qol-1223: back online, or back on this page: whatever could not be read or saved while away is asked for again, once */
    const back = guard(() => {
      if (document.hidden || !R.me) return;
      refreshDraftTerms();
      if (T.saveFail) { if (T.ready) pushState(); else loadState(); }
      if (T.legs.length && !T.checking && T.checkErr === "down") { T.checkErr = null; T.checkNext = 0; scheduleCheck(); }
      if (T.mineState === "unavailable" || T.mineState === "stale") loadMine();
    });
    addEventListener("online", back);
    document.addEventListener("scout-board-committed", guard(refreshDraftTerms));
    document.addEventListener("visibilitychange", back);
  }
  const ACT = {
    research(id, el) { const rec = recOfEl(el); if (rec) research(rec); else say("Research for this line is not ready yet."); },
    "add-row"(id, el) {
      const rec = recOfEl(el);
      if (!rec) { say("This line is not ready for the slip tray yet."); return; }
      if (onSlip(rec)) { T.legs = T.legs.filter((l) => !(l.key === rec.key && l.book === rec.offer.platform)); slipChanged(); say(`Removed ${rec.player.name} ${rec.offer.line} from your slip tray`); return; }
      if (!rec.scout.side) { research(rec); return; }
      addLeg(rec, rec.scout.side, true);
    },
    alts(id, el) {
      const on = !ALTS.has(id);
      if (on) ALTS.add(id); else ALTS.delete(id);
      el.setAttribute("aria-expanded", String(on));
      const box = document.getElementById(el.getAttribute("aria-controls"));
      if (box) box.hidden = !on;
    },
    tray() { $("u-drawer").close(); openTray(); },
    tclose() { $("u-tray").close(); },
    pclose() { $("u-drawer").close(); },
    tab(id) { T.tab = id; if (id !== "slip") loadMine(); paintTray(); },
    check() { T.checkErr = null; T.check = null; runCheck(); },
    "mine-retry"() { T.mineState = "idle"; loadMine(true); paintTray(); },
    clear() { const was = T.legs.slice(); T.legs = []; slipChanged();
      say(HUB && !$("u-hub").hidden ? `Slip cleared (${plural(was.length, "pick")})` : "Slip tray cleared", () => { if (!T.legs.length) { T.legs = was; slipChanged(); say("Slip restored"); } }); },
    swap: swapLeg,
    replace: replaceLeg,
    "leg-x": dropLeg,
    etype(v) { const i = v.indexOf(":"); T.types[v.slice(0, i)] = v.slice(i + 1); slipChanged(); },
    track: trackEntry,
    copy: copyEntry,
    'payout-check':showPayoutCheck,
    'open-line':()=>openLine(P.rec,P.side),
    "genie-ask": (q) => genieAsk(q),
    "genie-clear": () => { clearChat(G.key); paintDrawer(); $("u-ask-q")?.focus({preventScroll: true}); },
    "genie-ok": (yes) => { if (performance.now() - G.perm?.at < 700) { G.perm.at = performance.now(); return; } return genieAllow(yes === "1"); },   /* the finger that pressed Ask, not an answer; Escape does not come this way */
    "genie-again": () => { if (G.unsaved && !G.busy) genieSwitch(G.unsaved.yes); },
    "genie-ai": () => { if (R.me?.features?.genie_ai === "yes") return genieSwitch(false); if (G.busy) return; const at = $("u-ask-ai")?.getBoundingClientRect(); G.perm = { q: null }; paintDrawer(); permShow(at); },
    'open-leg':id=>openBookLeg(T.legs.find(l=>l.id===id)),
    'open-entry':key=>{const e=entries().find(x=>x.key===key);if(!e)return;const before=sig(),same=()=>sig()===before;
      const going=openChecked({platform:e.platform,entry_type:typeOf(e),legs:e.legs},launched('slip')?same:undefined,draftOpenPlan(e)),run=T.openLast;   /* a newer Open speaks for itself */
      going.then(()=>{if(launched('slip')&&!same()&&T.openLast===run)say('Your slip changed. Press Open again.');}).catch(()=>{});},   /* the reason is already said */
    pick(id) { T.openPick = T.openPick === id ? null : id; paintTray(); },
    ptab(id) { if (P.only && !P.only.includes(id)) { $("u-drawer").close(); return; } P.tab = id; paintDrawer(); $("u-drawer-body").scrollTop = 0; },
    pside(sd) { P.side = sd; paintDrawer(); },
    pline(k) { const r = R.boards[P.rec.sport].recs.get(k); if (r) research(r, P.tab, P.only, P.side); },
    hist(n) { P.histN = +n; paintDrawer(); },
    padd() {
      const rec = P.rec, on = T.legs.find((l) => l.id === legId(rec, P.side));
      if (on) { removeLeg(on.id); say(`Removed ${on.player} ${cap(on.side)} ${on.line}`); } else addLeg(rec, P.side, true);
      paintDrawer();
    },
    "lol-results"() { LOL.results = true; lolAfterRender(); },
    "lol-layout"(id) { LOL.setRows(id === "rows"); }
  };

  /* ---- shared row cells ---- */
  const ALTS = new Set();                                         /* the groups a member opened, kept across redraws */
  let recOfEl = () => null;
  const markRows = guard(() => document.querySelectorAll(".u-add").forEach((b) => {
    const rec = recOfEl(b), on = !!(rec && onSlip(rec));
    b.classList.toggle("on", on);
    b.setAttribute("aria-pressed", String(on));
    b.textContent = on ? "On tray" : "+ Slip tray";
  }));
  function hitCell(n, t, side) {
    if (!t) return `<span class="u-hc none"><i>L${n}</i><b>--</b></span>`;
    const hits = side === "under" ? t.under : t.over, decided = t.n - t.push, rate = decided ? hits / decided : 0;
    const detail = `Last ${t.n} games at this line: ${hits} ${cap(side)} hits in ${decided} decided, ${t.push} pushes`;
    return `<span class="u-hc${rate >= 0.6 ? " up" : ""}" title="${esc(detail)}" aria-label="${esc(`L${n}: ${detail}`)}"><i>L${n}</i><b>${decided ? `${hits}/${decided}` : "—"}</b>${t.push ? `<small>${t.push} push${t.push === 1 ? "" : "es"}</small>` : ""}</span>`;
  }
  function hitsHtml(rec, side) {
    const t = rec ? tallies(rec) : {}, sd = side || (rec && rec.scout.side) || "over", windows = [5, 10, 20];
    return `<div class="u-hits"><span class="u-sr">Past results at this line for ${cap(sd)}</span>${windows.map((n) => hitCell(n, t["l" + n], sd)).join("")}</div>`;
  }
  function booksCell(rec) {
    if (!rec) return '<div class="u-books"><span class="u-bk none">--</span></div>';
    const list = siblings(rec), line = rec.offer.line, seen = new Set();
    const items = list.filter((o) => { const k = o.offer.platform + "|" + o.offer.line + "|" + o.market.line_type; if (seen.has(k)) return false; seen.add(k); return true; })
      .sort((a, b) => (a.offer.line === line ? 0 : 1) - (b.offer.line === line ? 0 : 1) || (slipOffer(b) ? 1 : 0) - (slipOffer(a) ? 1 : 0));
    const one = (o) => {
      const p = PLATFORMS[o.offer.platform] || { short: o.offer.platform_label }, price = [priceText(o, "over"), priceText(o, "under")].filter(Boolean).join(" / ");
      return `<span class="u-bk${o.offer.line === line ? "" : " diff"}" title="${esc(o.offer.platform_label)}: ${esc(o.offer.line)}${o.offer.line === line ? "" : ", a different line"}"><b>${esc(p.short)}</b>${esc(o.offer.line)}${o.market.line_type !== "standard" ? ` <em>${esc(cap(o.market.line_type))}</em>` : ""}${price ? ` <i>${esc(price)}</i>` : ""}</span>`;
    };
    return `<div class="u-books">${items.slice(0, 4).map(one).join("")}${items.length > 4 ? `<span class="u-bk more">+${items.length - 4}</span>` : ""}</div>`;
  }
  const trayBtn = (rec) => `<button class="u-add${rec && onSlip(rec) ? " on" : ""}" type="button" data-u="add-row" aria-pressed="${!!(rec && onSlip(rec))}" title="Your account slip">${rec && onSlip(rec) ? "On tray" : "+ Slip tray"}</button>`;
  const researchBtn = () => `<button class="u-res-btn" type="button" data-u="research" title="History, forecast, books and context">Research</button>`;

  /* ---- CS2: index.html draws its rows, and this adds to them. Every data attribute its own click handler reads stays on the row ---- */
  const CS2 = {
    rec(r) { return R.boards.cs2.recs.get(offerKey(r.book || "underdog", String(r.id))) || null; },
    decorate() {
      const out = $("boardout");
      if (!out) return;
      out.querySelectorAll(".clist").forEach((list) => {
        const head = list.querySelector(":scope > .crow-head");
        if (head && !head.dataset.u) {
          head.dataset.u = "1";
          head.setAttribute("aria-hidden", "false");
          head.innerHTML = "<span>Grade</span><span>Player</span><span>Market</span><span>Line</span><span>Proj</span><span title=\"Pick · Grader chance (model estimate)\">Pick · chance</span><span>History</span><span>Books</span><span>Stake</span><span></span>";
        }
        const groups = new Map();
        [...list.querySelectorAll(".brow2.crow[data-bl]")].forEach((el) => {
          const r = rowOfBl(el.dataset.bl);
          if (!r) return;
          const rec = CS2.rec(r), k = [matchKey(r), r.nick || r.player, r.prop, r.scope || "12"].join("|");
          CS2.cells(el, r, rec);
          if (!groups.has(k)) groups.set(k, []);
          groups.get(k).push(el);
        });
        groups.forEach((els, k) => CS2.group(els, k));
      });
    },
    cells(el, r, rec) {
      el.classList.add("u-decorated");
      const side = r.side === "Less" ? "under" : r.side === "More" ? "over" : null;
      let hit = el.querySelector(":scope > .u-hits-c"), books = el.querySelector(":scope > .u-books-c");
      if (!hit) {
        const stake = el.querySelector(":scope > .c-stake");
        stake.insertAdjacentHTML("beforebegin", '<div class="u-hits-c"></div><div class="u-books-c"></div>');
        hit = el.querySelector(":scope > .u-hits-c"); books = el.querySelector(":scope > .u-books-c");
        const act = el.querySelector(":scope > .c-act");
        if (act) act.insertAdjacentHTML("afterbegin", `<span class="u-row-acts"></span>`);
      }
      const meta = el.querySelector(":scope > .c-meta");
      if (meta && /^graded [^·]*$/.test(meta.textContent.trim())) { el.title = meta.textContent.trim(); meta.hidden = true; }
      hit.innerHTML = rec ? hitsHtml(rec, side) : CS2.savedHits(r, side);
      books.innerHTML = booksCell(rec);
      const acts = el.querySelector(":scope > .c-act .u-row-acts");
      // A late hits read only updates content. Replacing the active button
      // during this pass used to detach it between Enter and keyup.
      if (acts && !r.side) acts.replaceChildren();
      else if (acts) {
        const button = acts.querySelector(".u-add");
        if (!button) acts.innerHTML = researchBtn() + trayBtn(rec);
        else {
          const on = Boolean(rec && onSlip(rec));
          button.classList.toggle("on", on);
          button.setAttribute("aria-pressed", String(on));
          button.textContent = on ? "On tray" : "+ Slip tray";
        }
      }
    },
    savedHits(r, side) {
      const n = r.l10_n, o = r.l10_over, push = r.l10_push || 0, t = n && o != null ? { over: o, under: n - o, push, n: n + push } : null;
      return `<div class="u-hits">${hitCell(5, null, side || "over")}${hitCell(10, t, side || "over")}${hitCell(20, null, side || "over")}</div>`;
    },
    group(els, key) {
      if (els.length < 2) return;
      const lead = els[0], id = "u-alt-" + hash(key), open = ALTS.has(key);
      let box = document.getElementById(id);
      if (!box) { box = document.createElement("div"); box.id = id; box.className = "u-alts"; lead.after(box); }
      box.hidden = !open;
      els.slice(1).forEach((x) => { x.classList.add("u-sub"); if (x.parentNode !== box) box.appendChild(x); });
      const who = lead.querySelector(":scope > .c-who");
      if (who && !who.querySelector(".u-alt-btn")) who.insertAdjacentHTML("beforeend", altButton(key, id, els.length - 1, open));
    },
    run: guard(() => {
      CS2.decorate();
      Promise.all([loadBoard("cs2"), loadHits()]).then(guard(() => CS2.decorate()));
    })
  };
  function altButton(key, id, n, open) { return `<button class="u-alt-btn" type="button" data-u="alts" data-id="${esc(key)}" aria-expanded="${open}" aria-controls="${id}">+${n} more ${n === 1 ? "line" : "lines"}</button>`; }
  function hash(s) { let h = 0; for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0; return (h >>> 0).toString(36); }

  /* ---- LoL: lol.html keeps its Cards and Table layouts. Rows is one more layout, chosen on this device only ---- */
  const LOL = {
    results: false,
    rowsOn() { try { return localStorage.getItem("scout.upgrade.lol.rows") !== "0"; } catch (e) { return true; } },
    setRows(on) { try { localStorage.setItem("scout.upgrade.lol.rows", on ? "1" : "0"); } catch (e) { /* this visit only */ } lolAfterRender(); },
    rec(x) {
      const b = R.boards.lol, r = b.recs.get(offerKey(x.platform, x.key));
      // A native row and its research record arrive separately. An offer ID
      // can survive a line move, but a member action cannot cross the move.
      if (b.error || !r || x.line == null || r.offer.line == null || Number(r.offer.line) !== Number(x.line)) return null;
      return r;
    }
  };
  const lolGrade = (x) => (x.pick_offered && x.grade ? x.grade : "");
  function lolRow(x, sub, alts) {
    const rec = LOL.rec(x), side = x.pick_side === "Over" ? "over" : x.pick_side === "Under" ? "under" : null;
    const p = side === "under" ? x.p_under : x.p_over, letter = lolGrade(x), lean = /^Lean/.test(letter) || !letter;
    const actions = rec ? researchBtn() + trayBtn(rec)
      : `<span class="u-dim">${R.boards.lol.busy ? "Loading details..." : "Open player card"}</span>`;
    const pick = x.one_sided ? `<span class="u-dim" title="${esc(x.stake_reason || "")}">${esc(x.one_sided)}</span>`           /* os-1: never graded */
      : !x.pick_offered ? `<span class="u-dim">${esc(x.pick_side || "No pick")}${x.pick_side ? " not offered" : ""}</span>` : `${lean ? "Lean " : ""}${esc(x.pick_side)} <b>${pct(p)}</b>`;
    return `<div class="u-row u-lol${sub ? " u-sub" : ""}" data-k="${esc(x.key)}" tabindex="0" role="button" aria-label="${esc(x.player + " " + x.stat_name + " " + x.scope + " " + x.platform_label + " " + x.line)}">
      <span class="u-g${lean ? " lean" : ""}">${x.one_sided ? "--" : esc(lean ? "L" : letter)}</span>
      <div class="u-who"><b>${esc(x.player)}</b><small>${esc(x.team || "")}${x.role ? " · " + esc(x.role) : ""} vs ${esc(x.opponent || "")}</small><small>${esc(new Date(x.start).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" }))}</small>${alts || ""}</div>
      <div class="u-mkt">${esc(x.stat_name)}<small>${esc(x.scope)} · ${esc(x.platform_label)}${x.line_type !== "Standard" ? " · " + esc(x.line_type) : ""}</small></div>
      <div class="u-num"><span class="u-k">Line</span><b>${esc(x.line)}</b></div><div class="u-num"><span class="u-k">Proj</span>${x.projection == null ? "--" : Number(x.projection).toFixed(1)}</div>
      <div class="u-pick-c">${pick}</div>${hitsHtml(rec, side)}${booksCell(rec)}<div class="u-stake">${x.one_sided ? esc(x.one_sided) : `${esc(letter || "--")} · ${x.units == null ? "--" : esc(x.units) + "U"}`}</div>
      <div class="u-act">${actions}${typeof ctBtnHtml === "function" ? ctBtnHtml(x) : ""}</div></div>`;
  }
  function lolRows() {
    const shown = rows().slice(0, visibleLimit), groups = new Map();
    shown.forEach((x) => { const k = [matchKey(x), x.player, x.stat, x.scope].join("|"); if (!groups.has(k)) groups.set(k, []); groups.get(k).push(x); });
    const head = '<div class="u-row u-head"><span>Grade</span><span>Player</span><span>Market</span><span>Line</span><span>Proj</span><span title="Pick · Grader chance (model estimate)">Pick · chance</span><span>History</span><span>Books</span><span>Stake</span><span></span></div>';
    return `<div class="u-rows">${head}${[...groups.entries()].map(([k, g]) => {
      const id = "u-alt-" + hash(k), open = ALTS.has(k), more = g.length - 1;
      return lolRow(g[0], false, more ? altButton(k, id, more, open) : "") + (more ? `<div class="u-alts" id="${id}"${open ? "" : " hidden"}>${g.slice(1).map((x) => lolRow(x, true)).join("")}</div>` : "");
    }).join("")}</div>`;
  }
  let pendingLol = null;
  function requestLolRecords() {
    loadBoard("lol");
    const request = R.boards.lol.busy;
    if (!request || pendingLol === request) return;
    pendingLol = request;
    request.then(guard(() => {
      if (pendingLol !== request) return;
      pendingLol = null;
      // Refresh the latest native layout once, including after a filter
      // change. A failed read must not schedule itself again on redraw.
      lolAfterRender(true);
    }));
  }
  const lolAfterRender = guard((fromRead = false) => {
    const app = $("app"), nav = app && app.querySelector(".workspace-nav #v");
    if (!app || !nav || typeof D === "undefined" || !D) return;
    if (!fromRead) requestLolRecords();
    nav.querySelector("[data-u='lol-results']")?.remove();
    /* owner 2026-11-09: no member Results page - the LoL nav gets no Results button (any old one is removed above) */
    if (LOL.results) nav.querySelectorAll("button[data-v]").forEach((b) => { b.classList.remove("on"); b.setAttribute("aria-pressed", "false"); });
    app.querySelector(".u-lol-results")?.remove();
    app.querySelector(".u-board")?.remove();
    const views = [...app.children].filter((c) => !c.classList.contains("intro") && !c.classList.contains("workspace-nav") && !c.classList.contains("banner"));
    views.forEach((c) => { c.hidden = LOL.results && !c.classList.contains("workspace-nav"); });
    if (LOL.results) {
      app.querySelector(".workspace-nav").insertAdjacentHTML("afterend", '<section class="u-lol-results" aria-label="Results"></section>');
      resultsInto(app.querySelector(".u-lol-results"), "lol", "Results");
      return;
    }
    const table = app.querySelector(".tablebox.board"), cards = app.querySelector(".cards"), seg = $("layout");
    if (!table || !cards || !seg) return;
    const on = LOL.rowsOn();
    if (!seg.querySelector("[data-u='lol-layout']")) seg.insertAdjacentHTML("afterbegin", `<button type="button" data-u="lol-layout" data-id="rows" aria-pressed="${on}" class="${on ? "on" : ""}">Rows</button>`);
    seg.querySelectorAll("button[data-v]").forEach((b) => { if (on) { b.classList.remove("on"); b.setAttribute("aria-pressed", "false"); } });
    table.hidden = cards.hidden = on;
    if (on) {
      table.insertAdjacentHTML("beforebegin", `<div class="u-board">${lolRows()}</div>`);
      app.querySelectorAll(".u-board [data-k]").forEach((el) => {
        el.onclick = () => card(el.dataset.k, el);
        el.onkeydown = (e) => { if (e.target === el && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); card(el.dataset.k, el); } };
      });
      ctWire();
    }
  });

  /* ---- Sports: the page's own table draws the row and groups a player's stats; this adds books, research and the slip tray ---- */
  const SP = {
    lg() { return (window.ScoutSportsApp && window.ScoutSportsApp.state && window.ScoutSportsApp.state.lg) || "nba"; },
    norm: (s) => String(s || "").toLowerCase().replace(/[^a-z0-9]/g, ""),
    rec(lg, ev, pid, stat, scope, line, book) { return R.boards[lg].keys.get(sportKey(ev, SP.norm(pid), stat, scope, line, book)) || null; },
    fromKey(key, line, book, lg) {
      const k = String(key || "").split("|");
      return SP.rec(lg, k[0], k[1], k[2], k[3] || "full_game", line, book);
    },
    fromEl(el, lg) {
      const box = el.closest("[data-ukey]"), tr = el.closest("tr[data-rid]");
      return box ? SP.fromKey(box.dataset.ukey, box.dataset.uline, box.dataset.ubook, lg) : tr ? SP.fromKey(tr.dataset.key, tr.dataset.line, tr.dataset.book, lg) : null;
    },
    hookCards() {                                                 /* Cards view and the player card: the page's own after-actions hook */
      const H = window.ScoutSportsApp && window.ScoutSportsApp.hooks;
      if (!H || H.__upgraded) return;
      const prev = H.afterActions;
      H.__upgraded = true;
      H.afterActions = function (inner, c) {
        const out = prev ? prev(inner, c) : inner;
        try {
          const m = c.market, q = c.quote;
          if (!m || !q || q.l == null || !q.p) return out;
          const rec = SP.fromKey(m.k, q.l, q.p, SP.lg());
          return out + `<span class="u-row-acts" data-ukey="${esc(m.k)}" data-uline="${esc(q.l)}" data-ubook="${esc(q.p)}">${researchBtn()}${trayBtn(rec)}</span>`;
        } catch (e) { return out; }
      };
    },
    wrap() {
      const T0 = window.SportsTable;
      if (!T0 || T0.__upgraded) return;
      const orig = T0.html;
      T0.__upgraded = true;
      T0.html = function (opts, st) {
        const out = orig.call(this, opts, st);
        try { return SP.decorate(out, opts); } catch (e) { return out; }
      };
    },
    decorate(html, opts) {
      if (!html) return html;
      const tpl = document.createElement("template"), lg = opts.lg, byRid = new Map();
      tpl.innerHTML = html;
      (T0Rows(opts) || []).forEach((r) => byRid.set(r.rid, r));
      tpl.content.querySelectorAll("tr.sw-tb-row").forEach((tr) => {
        const r = byRid.get(tr.dataset.rid);
        if (!r) return;
        tr.dataset.line = r.line; tr.dataset.book = r.book;
        const rec = SP.rec(lg, r.m.e, r.pid, r.stat, String(r.key).split("|")[3] || "full_game", r.line, r.book);
        const line = tr.querySelector("td.sw-tb-line"), stat = tr.querySelector("td.sw-tb-stat");
        if (line && rec && siblings(rec).length > 1) {
          [...line.querySelectorAll(".sw-tb-note")].filter((n) => /^\d+ books$/.test(n.textContent)).forEach((n) => n.remove());
          line.insertAdjacentHTML("beforeend", booksCell(rec));
        }
        if (stat) stat.insertAdjacentHTML("beforeend", `<div class="u-row-acts">${researchBtn()}${trayBtn(rec)}</div>`);
      });
      if (R.me) loadBoard(lg);                                    /* the page's next draw picks it up */
      return tpl.innerHTML;
    },
    results: guard(() => {
      const main = $("sw-main");
      if (!main || !/^#\/results/.test(location.hash) || document.documentElement.classList.contains("hub-open") || main.querySelector(".u-res-box")) return;
      const sub = main.querySelector(".sw-sub");
      if (!sub) return;
      sub.insertAdjacentHTML("afterend", '<section class="u-res-box" aria-label="Stated and observed"></section>');
      resultsInto(main.querySelector(".u-res-box"), SP.lg(), null);
    })
  };
  function T0Rows(opts) { return window.SportsTable.build(opts); }

  /* ---- Results: stated against observed, by letter and market, sample sizes, pushes apart ---- */
  function dumb(st, ob) {
    const X = (v) => Math.max(0, Math.min(100, (v - 0.4) / 0.3 * 100)), left = Math.min(X(ob), X(st)), width = Math.abs(X(ob) - X(st));
    return `<span class="u-dumb" aria-hidden="true"><span class="u-d-tick" style="left:${X(0.5)}%"></span><span class="u-d-bar" style="left:${left}%;width:${width}%"></span><span class="u-d-st" style="left:${X(st)}%"></span><span class="u-d-ob" style="left:${X(ob)}%"></span></span>`;
  }
  function resTable(title, label, list) {
    const rows = (list || []).filter((x) => x.picks || x.pushes);
    if (!rows.length) return "";
    return `<h3>${esc(title)}</h3><div class="u-scroll"><table class="u-tbl u-res-tbl"><thead><tr><th scope="col">${esc(label)}</th><th scope="col">Sample</th><th scope="col">Won-lost</th><th scope="col">Pushes</th><th scope="col">Stated</th><th scope="col">Observed</th><th scope="col">Gap</th><th scope="col" class="w">Stated v observed, 40% to 70%</th></tr></thead><tbody>${rows.map((x) => {
      const gap = x.printed != null && x.observed != null ? (x.observed - x.printed) * 100 : null;
      return `<tr><th scope="row">${esc(x.name)}</th><td>${x.picks}</td><td>${x.wins == null ? "--" : `${x.wins}-${x.losses}`}</td><td>${x.pushes == null ? "--" : x.pushes}</td><td>${x.printed == null ? "--" : pct(x.printed)}</td><td>${x.observed == null ? "--" : pct(x.observed)}</td><td>${gap == null ? "--" : `${gap >= 0 ? "+" : ""}${gap.toFixed(1)} pts`}</td><td class="w">${gap == null ? "" : dumb(x.printed, x.observed)}</td></tr>`;
    }).join("")}</tbody></table></div>`;
  }
  async function resultsInto(box, sport, heading) {
    if (!box) return;
    box.classList.add("u-res");
    const h = heading ? `<h2>${esc(heading)}</h2>` : "<h2>Stated and observed</h2>";
    box.innerHTML = h + '<div class="u-skel tall"></div>';
    try {
      if (sport === "cs2") {
        const d = await api("stated"), t = d.totals || {};
        if (!t.picks) { box.innerHTML = `${h}<p class="u-dim">No settled picks meet this rule yet.</p>`; return; }
        box.innerHTML = `${h}<p class="u-dim">${esc(d.rule)}. Pushes are apart and left out of the rate. ${t.picks} picks in ${t.matches} matches, ${t.pushes} ${t.pushes === 1 ? "push" : "pushes"} apart.</p>${resTable("By letter", "Letter", d.by_letter)}${resTable("By market", "Market", d.by_market)}`;
        return;
      }
      const d = await api("results?sport=" + sport), g = d.groups || {}, t = d.totals || {};
      if (!t.picks) { box.innerHTML = `${h}<p class="u-dim">${esc(d.population)}</p><p class="u-dim">No settled forecasts meet this rule yet.</p>`; return; }
      const word = t.match_word || "matches";
      box.innerHTML = `${h}<p class="u-dim">${esc(d.population)}</p><p class="u-dim">${esc(d.rule)} ${t.picks} forecasts${t.matches == null ? "" : ` in ${t.matches} ${esc(word)}`}${t.pushes == null ? "" : `, ${t.pushes} ${t.pushes === 1 ? "push" : "pushes"} apart`}.</p>${resTable("By letter", "Letter", sport === "lol" ? g.chance : d.letters)}${sport === "lol" ? "" : resTable("By chance band", "Chance band", g.chance)}${resTable("By market", "Market", g.stat)}${resTable("By role", "Role", g.role)}`;
    } catch (e) { box.innerHTML = `${h}<p class="u-dim">Stated and observed are unavailable right now.</p>`; }
  }

  /* ---- start: one hook per page. A hook that fails leaves that page as it was ---- */
  function wrap(name, after, before) {
    const orig = window[name];
    if (typeof orig !== "function") return false;
    window[name] = function () {
      const restore = before?.();
      const out = orig.apply(this, arguments);
      after();
      restore?.();
      return out;
    };
    return true;
  }
  const cs2Results = guard(() => {
    const out = $("resultsout");
    if (!R.me || !out || !out.querySelector(".ot-summary") || out.querySelector(".u-res-box")) return;
    out.insertAdjacentHTML("afterbegin", '<section class="u-res-box" aria-label="Stated and observed"></section>');
    resultsInto(out.querySelector(".u-res-box"), "cs2", null);
  });
  function hookCs2() {
    recOfEl = (el) => { const row = el.closest("[data-bl]"), r = row && rowOfBl(row.dataset.bl); return r ? CS2.rec(r) : null; };
    wrap("drawBoard", () => { if (R.me) CS2.run(); }, () => {
      const active = document.activeElement;
      const row = active?.closest("#boardout .brow2.crow[data-bl]");
      if (!row || !active.matches(".u-add, .u-res-btn, .u-alt-btn")) return;
      const offer = row.dataset.bl, action = active.dataset.u;
      return () => {
        if (active.isConnected || document.activeElement !== document.body || !action) return;
        // Same action on this exact offer only. Never transfer keyboard
        // intent to a replacement player, line, period, or provider.
        const same = [...document.querySelectorAll("#boardout .brow2.crow[data-bl]")].find(el => el.dataset.bl === offer);
        const button = same && [...same.querySelectorAll("[data-u]")].find(el => el.dataset.u === action);
        if (button?.getClientRects().length) button.focus({ preventScroll: true });
      };
    });
    wrap("drawResults", cs2Results);
  }
  function startCs2() {
    CS2.run();
    cs2Results();
  }
  function hookLol() {
    recOfEl = (el) => { const row = el.closest("[data-k]"), k = row && row.dataset.k, x = k && (D.rows || []).find((y) => y.key === k); return x ? LOL.rec(x) : null; };
    wrap("render", () => { if (R.me) lolAfterRender(); });
    document.addEventListener("click", guard((e) => {             /* on the way down: the page's own buttons then redraw with this already set */
      if (e.target.closest("#v button[data-v]")) LOL.results = false;
      if (e.target.closest("#layout button[data-v]")) try { localStorage.setItem("scout.upgrade.lol.rows", "0"); } catch (err) { /* this visit only */ }
    }), true);
  }
  function startLol() {
    requestLolRecords();
    lolAfterRender(true);
  }
  function hookSports() {
    recOfEl = (el) => SP.fromEl(el, SP.lg());
    SP.wrap();
  }
  function startSports() {
    SP.hookCards();                                               /* after DOMContentLoaded: compare.js sets this hook again there */
    const seen = {};
    const load = guard(() => { const lg = SP.lg(); if (!seen[lg]) { seen[lg] = true; loadBoard(lg).then(guard(() => { if (location.hash.startsWith("#/board") && window.ScoutSportsApp) window.ScoutSportsApp.render(); })); } });
    const lgBox = $("sw-league");
    if (lgBox) lgBox.addEventListener("click", () => setTimeout(load, 0));
    load();
    if (window.ScoutSportsApp && location.hash.startsWith("#/board")) window.ScoutSportsApp.render();
  }
  function startSportsResults() {
    const main = $("rp-main");
    if (!main) return;
    main.insertAdjacentHTML("afterend", '<section class="u-res-box" aria-label="Stated and observed, NBA"></section><section class="u-res-box" aria-label="Stated and observed, NFL"></section>');
    const boxes = document.querySelectorAll(".u-res-box");
    resultsInto(boxes[0], "nba", "NBA stated and observed");
    resultsInto(boxes[1], "nfl", "NFL stated and observed");
  }
  function registerSports(me) {
    // Discovery can refresh the active policy while this tab stays open.
    if (me !== R.me && isObj(me.features) && isObj(R.me?.features)) R.me.features.selection_price = me.features.selection_price === true;
    const ns = me.features?.new_sports, added = [];
    if (isObj(ns)) Object.keys(ns).forEach((k) => {
      if (!me.sports?.[k] || !/^[a-z]{2,12}$/.test(k) || own(SPORTS, k) || !isStr(ns[k]) || ns[k].length > 24) return;
      SPORTS[k] = ns[k];
      R.me.sports[k] = true;
      (R.me.features.new_sports ||= {})[k] = ns[k];
      R.boards[k] = { at: 0, busy: null, recs: new Map(), props: new Map(), keys: new Map() };
      document.documentElement.setAttribute("data-new-sports", "");
      added.push(k);
    });
    return added;
  }
  /* qol-1223: one failed answer is not "not a member", and one lost file is not "no app". The page used to fall back to the old CS2
     page for the whole visit. Now only a real refusal (401 / 403 / 404 ...) does; a dropped connection, a busy or failing server is asked
     again after 1, 3 and 8 s, then every 30 s, and at once when the phone is back online or the page is looked at again. */
  const BOOT = { covered: document.documentElement.classList.contains("scout-boot"), wake: null };
  function bootCover(text, button, press) {                      /* only over a page that was going to open the app, never over classic */
    let box = $("u-boot-note");
    if (!text) { if (box) box.remove(); return; }
    if (!BOOT.covered || window.scoutClassic) return;
    clearTimeout(window.scoutBootTimer);                         /* the 8 s release would show the old page behind this */
    if (!box) {
      const mode = document.documentElement.dataset.theme, light = mode ? mode === "light" : matchMedia("(prefers-color-scheme: light)").matches;
      box = document.createElement("div");
      box.id = "u-boot-note"; box.setAttribute("role", "status");
      box.style.cssText = "position:fixed;inset:0;z-index:2147483601;visibility:visible;display:grid;place-content:center;justify-items:center;gap:16px;padding:24px;text-align:center;font:500 16px/1.45 Inter,system-ui,sans-serif;" + (light ? "background:#f6f7f9;color:#0e1320" : "background:#0c0e11;color:#f3f5f7");
      box.innerHTML = `<p style="margin:0;max-width:320px"></p><button type="button" style="min-height:44px;padding:0 22px;border:0;border-radius:12px;font:600 15px/1 Inter,system-ui,sans-serif;cursor:pointer;${light ? "background:#0e1320;color:#fff" : "background:#f3f5f7;color:#0c0e11"}"></button>`;
      document.body.appendChild(box);
    }
    const p = box.querySelector("p"), b = box.querySelector("button");
    if (p.textContent !== text) p.textContent = text;
    b.textContent = button; b.onclick = press;
  }
  const refused = (e) => e instanceof ApiError && e.status >= 400 && e.status < 500 && ![408, 425, 429].includes(e.status);
  async function askMe() {
    const again = () => { if (BOOT.wake && !document.hidden) BOOT.wake(); };
    addEventListener("online", again); document.addEventListener("visibilitychange", again);
    try {
      for (let i = 0; ; i++) {
        let retryAt = 0;
        try { const me = await api("me"); if (isObj(me)) return me; }
        catch (e) { if (refused(e)) return null; retryAt = e?.retryAt || 0; }
        const hold = Math.max(0, retryAt - Date.now());
        if (i || hold) bootCover(navigator.onLine === false ? "You are offline. The app opens as soon as you are back online." : "The app could not reach the server. It keeps trying.", "Try again", () => BOOT.wake?.());
        await new Promise((resolve) => {
          // A hidden tab resumes once on return. Even a tap or online event must respect Retry-After.
          const delay = [1000, 3000, 8000][i] || 27000 + Math.random() * 6000;
          const wake = () => {
            clearTimeout(timer);
            if (document.hidden) return;
            const left = retryAt - Date.now();
            if (left > 0) { timer = setTimeout(wake, Math.min(2147480000, left)); return; }
            BOOT.wake = null;
            resolve();
          };
          let timer = setTimeout(wake, Math.min(2147480000, Math.max(hold, delay) + (hold ? Math.random() * 500 : 0)));
          BOOT.wake = wake;
        });
      }
    } finally { BOOT.wake = null; removeEventListener("online", again); document.removeEventListener("visibilitychange", again); bootCover(""); }
  }
  /* the app's own files: asked for again under a fresh address (a browser remembers a module that failed), then one reload, then a line */
  function lostApp() {
    if (!BOOT.covered || window.scoutClassic) return false;
    let last = 0;
    try { last = Number(sessionStorage.getItem("scout.boot.reload")) || 0; sessionStorage.setItem("scout.boot.reload", String(Date.now())); } catch (e) { last = Date.now(); }
    if (navigator.onLine !== false && Date.now() - last > 60000) { location.reload(); return true; }
    bootCover("The app did not load.", IN_APP ? "Try again" : "Reload", () => location.reload());
    addEventListener("online", () => location.reload(), { once: true });
    return true;
  }
  /* start-1223: the app's file is asked for again after short, growing pauses with the loading screen up; the page gave up at once and
     showed the old one. How long the server may take to come back is askMe()'s part, above: it waits as long as that lasts. */
  const START_PAUSES = [1000, 2000, 4000];
  async function patiently(read, again) {
    for (let i = 0; ; i++) {
      try { return await read(i); }
      catch (e) {
        if (i >= START_PAUSES.length || !again(e)) throw e;
        clearTimeout(window.scoutBootTimer);                       /* scoutBootDone() below takes the loading screen away */
        await new Promise((r) => setTimeout(r, START_PAUSES[i] * (1 + Math.random() * .3)));
      }
    }
  }
  async function start() {
    document.documentElement.classList.add("scout-upgrade");
    if (PAGE === "sports-results") { startSportsResults(); return; }
    mountShell();
    (PAGE === "cs2" ? hookCs2 : PAGE === "lol" ? hookLol : hookSports)();     /* on before the first await: a draw in the meantime is not missed */
    R.me = await askMe();
    if (!R.me) { $("u-tray-btn").hidden = true; document.documentElement.classList.remove("sc-tray-on"); window.scoutClassicMount?.(); window.scoutBootDone?.(); return; }        /* not a member the API knows: the page stays as it is */
    /* ns-member-1: a hidden new sport (WNBA ... CoD) is named only when the server sends it (its SCOUT_NEWSPORT_MEMBER_<SPORT> switch is
       on and its snapshot is current); never a key the page already has */
    registerSports(R.me);
    // A display read shares one receipt between the card and research. Ticket checks still use their own API call.
    window.scoutTeamRead = sport => apiOnce("team-odds?sport=" + encodeURIComponent(sport), undefined, false, true);
    window.scoutCardsReady = R.me.features?.cards_ready !== false;      /* cards-1222: the card files follow the same switch */
    window.scoutPolish0101 = R.me.features?.polish_0101 !== false;      /* polish-0101: card shift & phone alert Back */
    try {
      await window.scoutStylesReady;
      /* a file that did not arrive is asked for under another address: a browser may remember that the first one failed */
      const hub = await patiently(async (n) => {
        try { return n ? await import("/upgrade/hub.js?r=" + n) : await import("/upgrade/hub.js"); }
        catch (e) { if (!n) window.scoutBuild?.assetFailed?.(); throw e; }
      }, (e) => e instanceof TypeError && navigator.onLine !== false).catch(() => null);
      if (!hub) { await askMe(); if (lostApp()) return; }          /* the reload waits until the server answers again */
      HUB = hub.mount({ api, startState, marketReceipt: doc => marketReceipts.get(doc), lockTime: event => locks.get(event)?.at,
        forecastRange, registerSports, R, T, SPORTS, PLATFORMS, esc, pct, when, localSay, loadBoard, loadHits, hitsPending, hltvL10, tallies, siblings, started, priceText, lineLabel, offerKey,
        showClear, research, researchDoc, confirmAlternate, cachedResearch, keptResearch, lineOnlyRead, periodHistory, formBand, formExpiry, offeredRead, cardsReady, cardsAhead, cardAge, cardsRow: (fn) => { AHEAD.row = fn; }, chartSvg, addLeg, addRefusal, removeLeg, makeLeg, generateBatch, entryIssue, trackedProps, batchStatus, legWithheld, serverNow, cs2Pays, draftInfo, pickMultiplier, buildable, layerLeg, personal0u, personalSide, noScore, gaRow, gaBlocked, autoBlocked, genBlocked, priceZero, checkGenerated, boardGen, refreshAdvice: runAdvice, useGenerated, openGenerated, openLine, cleanLeg, onSlip, slipTab, openTray, loadMine, loadOlderMine, picksTab, recordTab, receiptHtml, moveHtml, movesOf, moveRow, resultsInto, say, chanceOf, printedChanceOf, chanceNote, verdictText, oneSided, oneSidedNote, shareSlip, faceHtml, lineKind, lineKindHtml });
    } catch (e) { window.scoutClassicMount?.(); window.scoutBuild?.assetFailed?.(); console.warn("Research hub unavailable; original tools remain available"); }
    window.scoutBootDone?.();
    // Let the hub claim its routes first. The classic summary can then load
    // without waiting on a separate saved-slip request.
    if (PAGE === "sports") {
      const main = $("sw-main");
      if (main) new MutationObserver(SP.results).observe(main, { childList: true });
      window.addEventListener("hashchange", () => setTimeout(SP.results, 0));
      SP.results();
    }
    await loadState();
    paintTray();
    if (PAGE === "cs2") startCs2();
    else if (PAGE === "lol") startLol();
    else if (PAGE === "sports") startSports();
  }
  /* audit 2026-11-05: on the CS2 page the classic page is built only when it is shown (server.upgrade_page). Built later in this visit,
     it gets the same hooks the page start gives it. */
  let started2 = false;
  document.addEventListener("scout-classic-mount", guard(() => { if (PAGE !== "cs2") return; hookCs2(); if (started2) startCs2(); }));
  start().then(() => { started2 = true; }, () => { window.scoutClassicMount?.(); window.scoutBootDone?.(); console.warn("Workspace unavailable; original tools remain available"); });
})();
