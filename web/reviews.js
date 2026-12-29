/* Member reviews (/reviews). Member text is only ever placed with textContent, never parsed as HTML. */
(function () {
  "use strict";
  var S = { sort: "new", page: 0, me: null, photos: [], saved: [], busy: false, opener: null, seq: 0 };
  var $ = function (id) { return document.getElementById(id); };
  var demoPage = document.body.hasAttribute("data-private-review"), preview = null;

  function el(tag, attrs, kids) {
    var e = document.createElement(tag);
    if (attrs) Object.keys(attrs).forEach(function (k) {
      if (k === "text") e.textContent = attrs[k];
      else if (k === "class") e.className = attrs[k];
      else if (k.indexOf("on") === 0) e.addEventListener(k.slice(2), attrs[k]);
      else if (attrs[k] !== null && attrs[k] !== undefined && attrs[k] !== false) e.setAttribute(k, attrs[k] === true ? "" : attrs[k]);
    });
    (kids || []).forEach(function (c) { if (c) e.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return e;
  }

  function day(iso) {
    try { return new Date(iso).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" }); } catch (_) { return ""; }
  }

  function stars(n, label) {
    var s = el("span", { class: "stars", role: "img", "aria-label": label || (n + " out of 5 stars") }, [el("i")]);
    s.firstChild.style.width = Math.max(0, Math.min(100, (n / 5) * 100)) + "%";
    return s;
  }

  function api(path, opts) {
    opts = opts || {};
    opts.credentials = "same-origin";
    opts.cache = "no-store";
    return fetch(path, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) { d._status = r.status; return d; });
    });
  }

  function post(path, body) {
    if (demoPage || (S.me && S.me.private_preview)) return Promise.reject(new Error("Private preview"));
    return api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
  }

  /* Only opaque public references (of reviews and of photos) are saved. No names, addresses or sign-in details. */
  var HIDDEN = "pg.hidden-reviews.v1", hidden = new Set(), reported = new Set();
  var pendingControls = [], meReady = false, reporting = null, photoReview = null, photoNow = null, reportButtons = new WeakMap();
  /* Reporting is open to everybody who may read here, also while writing is not (an answer from before report_on: as it was) */
  function reportOn() { return !!S.me && (typeof S.me.report_on === "boolean" ? S.me.report_on : S.me.write_on); }
  function reference(value) { return typeof value === "string" && /^[0-9a-f]{32}$/.test(value); }
  try {
    var ids = demoPage ? [] : JSON.parse(localStorage.getItem(HIDDEN) || "[]");
    if (Array.isArray(ids)) hidden = new Set(ids.filter(reference));
  } catch (_) {}
  function own(r) { return !!(S.me && S.me.signed_in && S.me.review && S.me.review.report_id === r.report_id); }
  function setHidden(r, node, hide, photo) {
    var id = photo || r.report_id;
    if (hide) hidden.add(id); else hidden.delete(id);
    redraw(r, node);
  }
  /* A list drawn again meanwhile (another sort, "more") holds a new card of the same review, made from a new object: that one is updated. */
  var drawn = new Map(), gone = new Set();
  function redraw(r, node) {
    var saved = true;
    try { if (!demoPage) localStorage.setItem(HIDDEN, JSON.stringify(Array.from(hidden))); } catch (_) { saved = false; }
    if (!node.isConnected && drawn.has(r.report_id)) node = drawn.get(r.report_id);
    var next = card(r);
    node.replaceWith(next);
    if (!saved) next.appendChild(el("p", { role: "status", text: "This preference only applies until you reload the page." }));
    var target = next.querySelector(".rv-hide, .rv-undo");
    if (target) target.focus();
  }
  function hiddenCard(r) {
    var node = el("article", { class: "review local-hide" }, [
      el("p", { text: demoPage ? "Review and photos hidden for this visit." : "Review and photos hidden on this device." }),
      el("button", { type: "button", class: "rv-undo", text: "Undo", "aria-label": "Undo hiding this review",
        onclick: function () { setHidden(r, node, false); } })
    ]);
    return node;
  }
  function reportLabel(r) { return r.photos && r.photos.length ? "Report review or photo" : "Report review"; }
  function reviewControls(r, node) {
    if (!reference(r.report_id) || own(r)) return;
    var button = el("button", { type: "button", text: reportLabel(r), "aria-haspopup": "dialog",
      "aria-label": reportLabel(r) + " by " + r.name, onclick: function () { openReport(r, button); } });
    button.hidden = !reportOn();
    reportButtons.set(r, button);
    if (reported.has(r.report_id)) markReported(button);
    node.appendChild(el("div", { class: "review-tools" }, [
      button,
      el("button", { type: "button", class: "rv-hide", text: "Hide review", "aria-label": "Hide review by " + r.name + " on this device",
        onclick: function () { setHidden(r, node, true); } })
    ]));
  }
  function markReported(button) {
    button.textContent = "Reported";
    button.removeAttribute("aria-label");
    button.setAttribute("aria-disabled", "true");
  }
  function reportMessage(text, bad) {
    var status = $("report-status");
    status.textContent = text;
    status.className = "msg" + (bad ? " bad" : "");
  }
  function openReport(r, opener, photo) {
    if (reporting || !reportOn() || !reference(r.report_id) || own(r) || reported.has(photo ? photo.id : r.report_id)) return;
    reporting = { review: r, opener: opener, busy: false, photo: photo || null, held: null, node: (photo ? S.opener : opener).closest(".review") };
    $("report-form").reset();
    $("report-title").textContent = photo ? "Report photo" : reportLabel(r);
    $("report-reasons").disabled = false;
    $("report-cancel").textContent = "Cancel";
    $("report-send").disabled = false;
    var signed = S.me && S.me.signed_in;
    $("report-login").hidden = !!signed;
    $("report-reasons").hidden = $("report-send").hidden = !signed;
    reportMessage(signed ? "" : "Sign in to send a report.");
    $("report-dialog").showModal();
    (signed ? $("report-reasons").querySelector("input") : $("report-login")).focus();
  }
  function submitReport(ev) {
    ev.preventDefault();
    var state = reporting, reason = $("report-form").querySelector("input:checked");
    if (!state || state.busy || !reason || $("report-send").hidden || !S.me || !S.me.signed_in) return;
    var id = state.review.report_id, about = state.photo ? state.photo.id : id;
    state.busy = true;
    $("report-reasons").disabled = $("report-send").disabled = true;
    $("report-cancel").textContent = "Close";
    reportMessage("Sending report…");
    function result(d) {
      var ok = d._status === 200 && d.ok === true;
      if (ok) {
        reported.add(about);
        state.held = Array.isArray(d.held) ? d.held : [];
        if (state.opener.isConnected) markReported(state.opener);
        if (!state.photo && reportButtons.has(state.review)) markReported(reportButtons.get(state.review));
      }
      if (state !== reporting) { if (ok) settle(state); return; }
      state.busy = false;
      var login = d._status === 401, unavailable = d._status === 404 || d._status === 400;
      $("report-login").hidden = !login;
      $("report-reasons").disabled = $("report-send").disabled = false;
      $("report-reasons").hidden = $("report-send").hidden = ok || login || unavailable;
      $("report-cancel").textContent = ok ? "Done" : "Close";
      reportMessage(ok ? (d.duplicate ? "You already reported this review." : "Report sent. Thank you.") + (state.photo ? " This photo is hidden for you now." : " This review is hidden for you now.") :
        login ? "Sign in again to send a report." : unavailable ? "This review can no longer be reported." :
        d._status === 429 ? "Too many reports. Please try again later." : "Couldn’t send the report. Try again.", !ok);
      $("report-status").focus();
    }
    var sent = { report_id: id, reason: reason.value };
    if (state.photo) sent.photo = state.photo.id;
    post("/api/reviews/report", sent).then(result, function () { result({}); });
  }

  /* What was reported leaves this person's page at once. A photo the server holds for the moderator is gone for everybody; anything else is
     hidden on this device, with Undo. */
  function settle(state) {
    var r = state.review;
    state.held.forEach(function (id) { gone.add(id); });          // also for a list that was on its way when the photo went
    r.photos = (r.photos || []).filter(function (p) { return state.held.indexOf(p.id) < 0; });
    if (state.photo && photoNow === state.photo) closePhoto();
    if (!state.photo) hidden.add(r.report_id);
    else if (state.held.indexOf(state.photo.id) < 0) hidden.add(state.photo.id);
    redraw(r, state.node);
  }

  /* ---------------------------------------------------------------- summary + list */
  function showSummary(s) {
    var box = $("summary");
    if (!s || !s.count) { box.hidden = true; return; }
    box.hidden = false;
    $("avg").textContent = s.average.toFixed(1);
    var st = $("avg-stars");
    st.firstChild.style.width = (s.average / 5) * 100 + "%";
    st.setAttribute("aria-label", s.average.toFixed(1) + " out of 5 stars");
    $("count").textContent = s.count === 1 ? "from 1 member review" : "from " + s.count + " member reviews";
    var bars = $("bars");
    bars.textContent = "";
    ["5", "4", "3", "2", "1"].forEach(function (k) {
      var n = s.breakdown[k] || 0, fill = el("span", { class: "fill" });
      fill.style.width = (s.count ? (n / s.count) * 100 : 0) + "%";
      bars.appendChild(el("li", { "aria-label": k + " stars: " + n }, [el("span", { text: k + " ★", "aria-hidden": "true" }),
        el("span", { class: "track", "aria-hidden": "true" }, [fill]), el("span", { text: String(n), "aria-hidden": "true" })]));
    });
  }

  function card(r) {
    if (!own(r)) r.photos = (r.photos || []).filter(function (p) { return !gone.has(p.id); });
    if (hidden.has(r.report_id) && !own(r)) return hiddenCard(r);
    var when = el("span", { class: "when", text: day(r.created) + (r.edited ? " · edited " + day(r.edited) : "") });
    var head = el("header", null, [stars(r.stars), el("span", { class: "who", text: r.name }),
      r.verified ? el("span", { class: "badge", text: "Verified member" }) : null, when]);
    var kids = [head];
    if (r.title) kids.push(el("h3", { text: r.title }));
    kids.push(el("p", { class: "body", text: r.body }));
    var pics = (r.photos || []).filter(function (p) { return own(r) || !hidden.has(p.id); });
    if (pics.length) {
      kids.push(el("div", { class: "thumbs" }, pics.map(function (p, i) {
        return el("button", { type: "button", "aria-label": "Open photo " + (i + 1) + " of " + pics.length + " from " + r.name,
          onclick: function (ev) { openPhoto(p, ev.currentTarget, r); } },
          [el("img", { src: p.thumb, alt: "", loading: "lazy", decoding: "async", width: "96", height: "96" })]);
      })));
    }
    if (!own(r)) (r.photos || []).filter(function (p) { return hidden.has(p.id); }).forEach(function (p) {
      kids.push(el("div", { class: "local-hide" }, [el("p", { text: "Photo hidden on this device." }),
        el("button", { type: "button", class: "rv-undo", text: "Undo", "aria-label": "Undo hiding this photo by " + r.name, onclick: function () { setHidden(r, node, false, p.id); } })]));
    });
    if (r.reply && r.reply.text) kids.push(el("div", { class: "reply" }, [el("b", { text: r.reply.name + " replied" + (r.reply.at ? " · " + day(r.reply.at) : "") }), el("p", { text: r.reply.text })]));
    var node = el("article", { class: "review", "aria-label": r.stars + " star review by " + r.name }, kids);
    if (meReady) reviewControls(r, node);
    else pendingControls.push(function () { if (node.isConnected) reviewControls(r, node); });
    drawn.set(r.report_id, node);
    return node;
  }

  function load(append) {
    var seq = ++S.seq, list = $("list");
    $("reviews").setAttribute("aria-busy", "true");
    return api("/api/reviews?sort=" + S.sort + "&page=" + S.page).then(function (d) {
      if (seq !== S.seq) return;
      $("reviews").removeAttribute("aria-busy");
      if (d._status !== 200) { list.textContent = ""; list.appendChild(el("p", { class: "error", text: "Reviews couldn't load. Refresh to try again." })); return; }
      showSummary(d.summary);
      if (!append) list.textContent = "";
      if (!append && !d.reviews.length) {
        list.appendChild(el("p", { class: "empty", text: demoPage ? "No published reviews yet." : "No reviews yet. Members: be the first to write one." }));
      }
      d.reviews.forEach(function (r) { list.appendChild(card(r)); });
      $("more").hidden = !d.more;
    }).catch(function () {
      if (seq !== S.seq) return;
      $("reviews").removeAttribute("aria-busy");
      list.textContent = "";
      list.appendChild(el("p", { class: "error", text: "Reviews couldn't load. Refresh to try again." }));
    });
  }

  /* ---------------------------------------------------------------- lightbox */
  function openPhoto(photo, opener, review) {
    var d = $("lightbox");
    S.opener = opener || null;
    photoReview = review;
    photoNow = photo;
    var report = $("lb-report");
    report.hidden = !reportOn() || !reference(review.report_id) || !reference(photo.id) || own(review);
    report.removeAttribute("aria-disabled");
    report.textContent = "Report photo";
    if (reported.has(photo.id)) markReported(report);
    $("lb-img").src = photo.full;
    $("lb-img").alt = "Member photo";
    if (d.showModal) d.showModal(); else d.setAttribute("open", "");
    $("lb-close").focus();
  }
  function closePhoto() { var d = $("lightbox"); if (d.close) d.close(); else d.removeAttribute("open"); }

  /* ---------------------------------------------------------------- write form */
  function msg(text, bad) { var m = $("form-msg"); if (m) { m.textContent = text || ""; m.className = "msg" + (bad ? " bad" : ""); } }

  function reviewToolsError() {
    // The list is public. A failed account read should never look like a membership decision.
    $("write").hidden = false;
    $("write-title").textContent = "Review tools unavailable";
    var body = $("write-body");
    body.textContent = "";
    body.appendChild(el("p", { role: "status", text: "We couldn’t load your account. Reload to manage your review or send a report." }));
    body.appendChild(el("button", { id: "rv-retry-tools", type: "button", text: "Reload reviews", onclick: function () { location.reload(); } }));
  }

  // A private draft lives only in this document. It never enters member storage, public cards or totals.
  function privateBox(editing) {
    var body = $("write-body"), r = preview;
    $("write").hidden = false;
    $("write-title").textContent = "Private preview";
    body.textContent = "";
    body.appendChild(el("p", { text: "Only you can see this. It stays on this page and clears when you leave." }));
    if (!r || editing) {
      body.appendChild(form(S.me));
      if (editing) $("rv-body").focus();
      return;
    }
    var card = el("article", { class: "review", id: "rv-preview", tabindex: "-1", "aria-label": "Private preview" }, [
      stars(r.stars), r.title ? el("h3", { text: r.title }) : null, el("p", { class: "body", text: r.body })
    ]);
    body.appendChild(card);
    body.appendChild(el("div", { class: "actions" }, [
      el("button", { type: "button", class: "primary", id: "rv-edit", text: "Edit preview", onclick: function () { privateBox(true); } }),
      el("button", { type: "button", class: "danger", id: "rv-delete", text: "Delete preview", onclick: function () {
        preview = null;
        privateBox(false);
        msg("Preview deleted.");
        body.querySelector("input[name=stars]").focus();
      } })
    ]));
    card.focus();
  }

  function previewReview(ev) {
    ev.preventDefault();
    var st = ev.target.querySelector("input[name=stars]:checked"), body = $("rv-body").value.trim(), title = $("rv-title").value.trim();
    if (!st) { msg("Pick 1 to 5 stars.", true); return; }
    if (body.length < S.me.body_min) { msg("Write at least " + S.me.body_min + " characters.", true); $("rv-body").focus(); return; }
    if (title.length > S.me.title_max || body.length > S.me.body_max) { msg("Shorten your title or review.", true); return; }
    preview = { stars: +st.value, title: title, body: body };
    privateBox(false);
  }

  function writeBox() {
    var me = S.me, box = $("write"), body = $("write-body");
    if (me && me.private_preview) { privateBox(false); return; }
    body.textContent = "";
    $("write-title").textContent = "Write a review";
    if (!me || !me.write_on) { box.hidden = true; return; }
    box.hidden = false;
    if (!me.signed_in) {
      body.appendChild(el("p", { text: "Sign in with Whop to write a review, remove yours or report a problem." }));
      /* ra-1210: the direct link (/reviews#write) comes back to the open form after signing in (reviews.safe_next allows the fragment) */
      body.appendChild(el("a", { class: "btn primary", href: wantsWrite() ? "/auth/login?next=" + encodeURIComponent("/reviews#write") : me.sign_in, text: "Sign in with Whop" }));
      return;
    }
    if (!me.can_write && me.review && me.can_delete) {
      $("write-title").textContent = "Your review";
      body.appendChild(el("p", { text: me.publishing_blocked ? "Publishing is blocked. You can still delete your review." :
        "You can delete your review and photos even after your membership ends." }));
      body.appendChild(el("div", { class: "review" }, [stars(me.review.stars),
        me.review.title ? el("h3", { text: me.review.title }) : null, el("p", { class: "body", text: me.review.body }),
        me.review.hidden ? el("p", { text: "This review is no longer public." }) : null]));
      body.appendChild(el("div", { class: "actions" }, [deleteButton()]));
      body.appendChild(el("p", { class: "msg", id: "form-msg", role: "status" }));
    } else if (me.publishing_blocked) {
      $("write-title").textContent = "Review publishing";
      body.appendChild(el("p", { text: "Publishing reviews is blocked for this account." }));
    }
    if (!me.member) {
      body.appendChild(el("p", { class: "review-tools" }, [
        me.delete_account ? el("a", { href: "/?account=delete", text: "Delete account" }) :
          el("a", { href: "/contact", text: "Request account data deletion through support" })
      ]));
      body.appendChild(el("p", { text: "Reviews are written by paying Prop Grader members." }));
      body.appendChild(el("a", { class: "btn", href: payPage(me.join_pay) || me.join, text: "Join on Whop" }));
      planOpts(body, me.plans);
      return;
    }
    if (me.can_write) body.appendChild(form(me));
  }

  // owner 2026-11-30: a signed-in visitor without access also sees every plan (the server's plans.py list: name, price, checkout)
  function payPage(u) { return typeof u === "string" && /^\/pay\?plan=[a-z]+$/.test(u) ? u : ""; }       // our own pay page (Whop's form in it), when the server names it
  function planOpts(box, list) {
    var ps = (Array.isArray(list) ? list : []).filter(function (p) {
      return p && typeof p.checkout === "string" && /^https:\/\/whop\.com\/[^\s"<>]*$/.test(p.checkout);
    }).slice(0, 12);
    if (!ps.length) return;
    box.appendChild(el("p", { class: "rv-plans-h", text: "Or choose a plan on Whop" }));
    box.appendChild(el("div", { class: "rv-plans" }, ps.map(function (p) {
      return el("a", { class: "rv-plan" + (p.featured ? " ft" : ""), href: payPage(p.pay) || p.checkout }, [
        el("b", { text: p.name }), el("span", { text: p.price + (p.per ? " " + p.per : "") }),
        p.note ? el("small", { text: p.note }) : null]);
    })));
  }

  function form(me) {
    var r = me.private_preview ? preview : me.review, f = el("form", { id: "review-form", novalidate: true });
    if (!me.private_preview) $("write-title").textContent = r ? "Your review" : "Write a review";
    if (r && r.hidden) f.appendChild(el("p", { class: "msg bad", text: "Removed from the page" + (r.hidden_reason ? ": " + r.hidden_reason : "") + ". It stays saved here." }));
    var rate = el("div", { class: "rate" });
    [1, 2, 3, 4, 5].forEach(function (n) {
      var inp = el("input", { type: "radio", name: "stars", value: String(n), required: true, checked: r && r.stars === n });
      rate.appendChild(el("label", { "aria-label": n + (n === 1 ? " star" : " stars") }, [inp, el("span", { text: n + " ★", "aria-hidden": "true" })]));
    });
    f.appendChild(el("fieldset", null, [el("legend", { text: "Your rating" }), rate]));
    f.appendChild(el("div", null, [el("label", { class: "lbl", for: "rv-title", text: "Title (optional)" }),
      el("input", { type: "text", id: "rv-title", maxlength: String(me.title_max), value: r ? r.title : "", autocomplete: "off" })]));
    var ta = el("textarea", { id: "rv-body", maxlength: String(me.body_max), required: true, "aria-describedby": "rv-count" });
    ta.value = r ? r.body : "";
    var count = el("div", { class: "count", id: "rv-count", "aria-live": "polite" });
    function counter() { var n = ta.value.trim().length; count.textContent = n + " / " + me.body_max + (n && n < me.body_min ? " · at least " + me.body_min : ""); count.className = "count" + (n && n < me.body_min ? " bad" : ""); }
    ta.addEventListener("input", counter);
    counter();
    f.appendChild(el("div", null, [el("label", { class: "lbl", for: "rv-body", text: "Your review" }), ta, count]));
    if (me.private_preview) {
      f.autocomplete = "off";
      ta.autocomplete = "off";
      f.appendChild(el("div", { class: "actions" }, [
        el("button", { type: "submit", class: "primary", id: "rv-preview-submit", text: r ? "Update preview" : "Show preview" }),
        r ? el("button", { type: "button", text: "Cancel", onclick: function () { privateBox(false); } }) : null
      ]));
      f.appendChild(el("p", { class: "msg", id: "form-msg", role: "status" }));
      f.addEventListener("submit", previewReview);
      return f;
    }
    var style = r ? r.name_style : "short", nm = me.names || { short: "Prop Grader member", full: "Prop Grader member" };
    var namesBox = el("div", { class: "names" }, [["short", nm.short], ["full", nm.full]].filter(function (x, i, a) { return i === 0 || x[1] !== a[0][1]; }).map(function (x) {
      return el("label", null, [el("input", { type: "radio", name: "name_style", value: x[0], checked: style === x[0] || (x[0] === "short" && style !== "full") }), el("span", { text: x[1] })]);
    }));
    f.appendChild(el("fieldset", null, [el("legend", { text: "Show my name as" }), namesBox]));
    S.photos = r ? r.photos.slice() : [];
    S.saved = S.photos.map(function (p) { return p.id; });
    if (me.photos_on || S.photos.length) {
      var ph = el("div", { class: "photos", id: "rv-photos" });
      var add = el("label", { class: "btn addphoto", id: "rv-add" }, [el("input", { type: "file", id: "rv-file", accept: "image/jpeg,image/png,image/webp,image/*", multiple: true }), el("span", { text: "Add photos" })]);
      if (!me.photos_on) add.hidden = true;
      f.appendChild(el("div", null, [el("span", { class: "lbl", text: "Photos (optional, up to " + me.max_photos + ")" }), ph, el("div", { class: "actions" }, [add]),
        el("p", { class: "hint", text: "Photos are resized and their location data removed before they are saved." })]));
      add.querySelector("input").addEventListener("change", function (ev) { addFiles(ev.target.files); ev.target.value = ""; });
    }
    var postBtn = el("button", { type: "submit", class: "primary", id: "rv-post", text: r ? "Save changes" : "Post review" });
    var acts = el("div", { class: "actions" }, [postBtn]);
    if (r && me.can_delete) acts.appendChild(deleteButton());
    f.appendChild(acts);
    f.appendChild(el("p", { class: "msg", id: "form-msg", role: "status" }));
    f.addEventListener("submit", submit);
    setTimeout(drawPhotos, 0);
    return f;
  }

  function drawPhotos() {
    var box = $("rv-photos");
    if (!box) return;
    box.textContent = "";
    S.photos.forEach(function (p, i) {
      box.appendChild(el("figure", null, [p.held ? el("p", { class: "hint", text: "Reported. Hidden until we have looked at it." }) : el("img", { src: p.thumb, alt: "Photo " + (i + 1) }),
        el("button", { type: "button", text: "Remove", "aria-label": "Remove photo " + (i + 1), onclick: function () { removePhoto(p.id); } })]));
    });
    var add = $("rv-add");
    if (add) add.hidden = !S.me.photos_on || S.photos.length >= S.me.max_photos;
  }

  function removePhoto(id) {
    S.photos = S.photos.filter(function (p) { return p.id !== id; });
    if (S.saved.indexOf(id) < 0) post("/api/reviews/photo/delete", { id: id });   /* saved photos go when the review is saved */
    drawPhotos();
  }

  function shrink(file) {
    /* Downscale on a canvas to <= 1600 px and re-encode as JPEG (also drops the file's own metadata). No blob: URLs (CSP). */
    function viaDataUrl() {
      return new Promise(function (ok, bad) {
        var fr = new FileReader();
        fr.onerror = function () { bad(new Error("read")); };
        fr.onload = function () { var img = new Image(); img.onload = function () { ok(img); }; img.onerror = function () { bad(new Error("decode")); }; img.src = fr.result; };
        fr.readAsDataURL(file);
      });
    }
    var src = window.createImageBitmap ? createImageBitmap(file).catch(viaDataUrl) : viaDataUrl();
    return src.then(function (img) {
      var w = img.width, h = img.height, k = Math.min(1, 1600 / Math.max(w, h));
      var c = document.createElement("canvas");
      c.width = Math.max(1, Math.round(w * k)); c.height = Math.max(1, Math.round(h * k));
      c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
      if (img.close) img.close();
      return new Promise(function (ok, bad) { c.toBlob(function (b) { b ? ok(b) : bad(new Error("encode")); }, "image/jpeg", 0.85); });
    });
  }

  function addFiles(files) {
    var room = S.me.max_photos - S.photos.length, list = Array.prototype.slice.call(files || [], 0, Math.max(0, room));
    if (!list.length) { msg("Up to " + S.me.max_photos + " photos.", true); return; }
    var chain = Promise.resolve();
    list.forEach(function (file) {
      chain = chain.then(function () {
        msg("Adding photo…");
        return shrink(file).then(function (blob) {
          return api("/api/reviews/photo", { method: "POST", headers: { "Content-Type": "image/jpeg" }, body: blob });
        }).then(function (d) {
          if (d._status === 201 && d.photo) { S.photos.push(d.photo); drawPhotos(); msg(""); }
          else msg(d.message || "That photo couldn't be added.", true);
        }, function () { msg("That photo type can't be used here - pick a JPG, PNG or WEBP.", true); });
      });
    });
  }

  function submit(ev) {
    ev.preventDefault();
    if (S.busy || !S.me || !S.me.can_write) return;
    var f = ev.target, st = f.querySelector("input[name=stars]:checked"), body = $("rv-body").value.trim();
    if (!st) { msg("Pick 1 to 5 stars.", true); return; }
    if (body.length < S.me.body_min) { msg("Write at least " + S.me.body_min + " characters.", true); $("rv-body").focus(); return; }
    var ns = f.querySelector("input[name=name_style]:checked");
    S.busy = true; $("rv-post").disabled = true; msg("Posting…");
    post("/api/reviews", { stars: +st.value, title: $("rv-title").value, body: body, name_style: ns ? ns.value : "short",
      photos: S.photos.map(function (p) { return p.id; }) }).then(function (d) {
      S.busy = false;
      if (d._status === 200 || d._status === 201) {
        S.me.review = d.review; S.me.can_delete = true; $("rv-owner-status").textContent = "";
        writeBox(); msg(d._status === 201 ? "Thanks - your review is posted." : "Saved."); S.page = 0; load();
      } else { $("rv-post").disabled = false; msg(d.error && d.error !== "members_only" ? (d.message || d.error) : (d.message || "Sign in again to post."), true); }
    }, function () { S.busy = false; $("rv-post").disabled = false; msg("Couldn't post - check your connection and try again.", true); });
  }

  function deleteButton() {
    return el("button", { type: "button", class: "danger", id: "rv-delete", text: "Delete my review", onclick: del });
  }
  function del() {
    if (S.busy || !S.me || !S.me.signed_in || !S.me.can_delete || !S.me.review) return;
    if (!window.confirm("Delete your review and its photos? This can’t be undone.")) return;
    S.busy = true;
    $("rv-delete").disabled = true;
    if ($("rv-post")) $("rv-post").disabled = true;
    msg("Deleting…");
    function failed() {
      S.busy = false;
      $("rv-delete").disabled = false;
      if ($("rv-post")) $("rv-post").disabled = false;
      msg("Couldn’t delete your review. Sign in again or retry.", true);
    }
    post("/api/reviews/delete", {}).then(function (d) {
      if (d._status !== 200 || d.ok !== true) { failed(); return; }
      S.busy = false;
      S.me.review = null; S.me.can_delete = false; writeBox(); S.page = 0; load();
      $("rv-owner-status").textContent = d.deleted ? "Your review has been deleted." : "Your review is already gone.";
      $("rv-owner-status").focus();
    }, failed);
  }

  /* ---------------------------------------------------------------- direct link: /reviews#write opens the form */
  function wantsWrite() { return location.hash === "#write"; }

  /* ra-1210 (owner 2026-12-10, the in-app review request and a link to post anywhere): the write box only appears once
     /api/reviews/me answers, so the browser's own jump to #write finds nothing. This scrolls to it and puts focus on the
     rating (or, signed out / not a member, on the box's own button). Not behind SCOUT_REVIEW_ASK: a link the owner posted keeps
     working if the in-app card is switched off, and without #write the page behaves exactly as before. */
  function openWrite() {
    if (!wantsWrite() || !S.me) return;
    var box = $("write");
    if (!box || box.hidden) return;
    var reduce = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
    box.classList.add("deep");
    try { box.scrollIntoView({ block: "start", behavior: reduce ? "auto" : "smooth" }); } catch (_) { box.scrollIntoView(); }
    var target = box.querySelector("input[name=stars]:checked") || box.querySelector("input[name=stars]") || box.querySelector("#write-body a, #write-body button");
    if (target) { try { target.focus({ preventScroll: true }); } catch (_) { target.focus(); } }
  }

  /* ---------------------------------------------------------------- start */
  function start() {
    document.querySelectorAll("[data-sort]").forEach(function (b) {
      b.addEventListener("click", function () {
        S.sort = b.getAttribute("data-sort"); S.page = 0;
        document.querySelectorAll("[data-sort]").forEach(function (x) { x.setAttribute("aria-pressed", String(x === b)); });
        load();
      });
    });
    $("more").addEventListener("click", function () { S.page += 1; load(true); });
    $("lb-close").addEventListener("click", closePhoto);
    $("lb-report").addEventListener("click", function () { if (photoReview) openReport(photoReview, this, photoNow); });
    $("report-form").addEventListener("submit", submitReport);
    $("report-cancel").addEventListener("click", function () { $("report-dialog").close(); });
    $("report-dialog").addEventListener("close", function () {
      var state = reporting;
      reporting = null;
      if (state && state.held) settle(state);
      else if (state && state.opener.isConnected) state.opener.focus();
    });
    var d = $("lightbox");
    d.addEventListener("click", function (ev) { if (ev.target === d) closePhoto(); });
    d.addEventListener("close", function () { $("lb-img").removeAttribute("src"); if (S.opener && S.opener.isConnected) S.opener.focus(); S.opener = photoReview = photoNow = null; });
    if (demoPage) {
      document.querySelector(".rules").textContent = "Demo mode. You can preview a review here without publishing it.";
      document.querySelector("footer b").textContent = "How public member reviews work";
      window.addEventListener("pagehide", function () { preview = null; $("write-body").textContent = ""; });
      window.addEventListener("pageshow", function (e) { if (e.persisted) location.reload(); });
    }
    load();
    api("/api/reviews/me").then(function (me) {
      if (demoPage !== !!me.private_preview) { reviewToolsError(); return; }
      if (me._status !== 200 || typeof me.signed_in !== "boolean" || typeof me.write_on !== "boolean") {
        reviewToolsError();
        return;
      }
      S.me = me;
      writeBox();
      openWrite();
    }, reviewToolsError).then(function () {
      meReady = true;
      pendingControls.forEach(function (add) { add(); });
      pendingControls = [];
      if (photoReview) $("lb-report").hidden = !reportOn() || !reference(photoReview.report_id) || own(photoReview);
    });
    window.addEventListener("hashchange", function () { if (S.me && wantsWrite()) { if (!S.me.signed_in) writeBox(); openWrite(); } });   /* a typed review is never redrawn */
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
