"""SCOUT_ADMIN_COVERAGE (default off): /admin/coverage, the health of every line and data source in one table (admin token only).

Read-only. No provider request is made by this page: each row reads the state a feed's own poller already keeps (PrizePicks,
Underdog, HLTV, Thunderpick, the moneyline sources, the LoL board, the sports service's NBA / NFL boards and every book row in
them, the extra book providers, the background alert job). One build every TTL s, shared by every admin view.

State words: ok / stale / failing / backoff / starting / off / unknown. Stale = older than the source's own limit (STALE_S unless the
source states one). Each row says how old its newest good read is, so the owner sees how fresh the board really is.
Also /admin/alerts_dryrun: the exact Whop payloads the next alert tick would send, computed without writing or sending."""
import html
import json
import os
import re
import statistics
import threading
import time
from datetime import datetime, timezone

TTL = 30
STALE_S = 30 * 60


def enabled():
    return os.environ.get("SCOUT_ADMIN_COVERAGE") == "1"


def _iso(t):
    if isinstance(t, (int, float)) and t > 0:
        return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")
    return t if isinstance(t, str) else None


def _ts(s):
    if isinstance(s, (int, float)):
        return float(s)
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp()


def _row(group, source, state, at=None, detail=None, now=None, count=None, stale_s=STALE_S, **extra):
    now = time.time() if now is None else now
    t = _ts(at)
    age = round(now - t, 1) if t else None
    if state == "ok" and age is not None and age > stale_s:
        state = "stale"
    return {"group": group, "source": source, "state": state, "last_good": _iso(t), "age_s": age, "count": count,
            "detail": detail, **extra}


def _safe(rows, group, source, fn):
    start, index = time.monotonic(), len(rows)
    try:
        got = fn()
        rows.extend(got if isinstance(got, list) else [got])
    except Exception as e:                         # noqa: BLE001 - one source failing never hides the rest
        rows.append({"group": group, "source": source, "state": "unknown", "detail": f"status read failed: {type(e).__name__}",
                     "last_good": None, "age_s": None, "count": None})
    elapsed = time.monotonic() - start
    if elapsed >= .1 and index < len(rows):
        rows[index]["read_ms"] = round(1000 * elapsed)   # owner only, first row of a slow section


def _cs2(srv, now):
    import workspace_api as api
    out = []
    snap = dict(api._SNAP)
    if snap.get("body") is None:
        return [_row("CS2", "PrizePicks / Underdog boards", "unknown", None, "board not read yet", now)]
    feeds = (snap or {}).get("feeds") or {}
    for bk in api.BOOKS:
        f = feeds.get(bk) or {}
        n = sum(1 for k in ((snap or {}).get("index") or {}) if k[0] == bk)
        st = {"ok": "ok", "stale": "stale", "failed": "failing"}.get(f.get("state"), f.get("state") or "unknown")
        out.append(_row("CS2", api.LABEL[bk] + " (board)", st, f.get("at"), f.get("error"), now, n))
    if snap:                                       # audit-refresh-1210: CS2's board is built here, so snapshot = page
        ats = [f.get("at") for f in feeds.values()]
        src = min(ats) if ats and all(ats) else None
        out.insert(0, freshness_row("CS2", src, snap.get("at"), snap.get("at"), now, source_stale_s=STALE_S,
                                    source_label="pick'em"))
    return out


def error_note(error, error_at, ok_at, now=None):
    """audit-refresh-1210: how an admin row words a source's last error. 'recovered' only when both times are known and
    a good read is newer than the error (a collector whose last good read is newer than its last error is not an
    outage); otherwise the error is current. -> (kind, text): kind None (no error) / 'recovered' / 'ongoing' /
    'time_unknown'. `error` is the text to show (callers pass a summary where the raw error may name a host)."""
    now = time.time() if now is None else now
    if not error:
        return None, None
    e, ok = _ts(error_at), _ts(ok_at)
    if e is None:
        return ("time_unknown" if ok else "ongoing"), f"last error (time not recorded): {error}"
    if ok is not None and ok > e:
        return "recovered", (f"recovered: good read {_age(now - ok)} ago ({_iso(ok)}), after an error "
                             f"{_age(now - e)} ago ({_iso(e)}): {error}")
    return "ongoing", f"error {_age(now - e)} ago ({_iso(e)}), no good read since: {error}"


def _hltv(now):
    import hltv
    # status() also opens the stored-copy database and scans every row. A nonempty
    # report dictionary never established that any cached answer was available.
    s = hltv.public_status()
    st = "off" if not s.get("configured") else "failing" if s.get("breaker_on") else "ok"
    last_err = (getattr(hltv, "_STATE", None) or {}).get("last_error_at")
    text = f"last error {round(max(0., now - last_err))}s ago" if last_err else "no recent error"
    return _row("CS2", "HLTV database", st, None, text, now)


_STATUS_WAIT = .20
_THUNDER_READ = threading.Lock()


def _thunderpick(now):
    import thunderpick as T
    # state() may wait on the gateway's SQLite lock. Never run two reads or
    # present a delayed result as current after the request has moved on.
    st = "unknown" if T.enabled() else "not_configured"
    if st == "unknown" and _THUNDER_READ.acquire(False):
        done, result = threading.Event(), []

        def read():
            try:
                result.append(T.POLLER.state(now))
            except Exception:
                pass
            finally:
                _THUNDER_READ.release()
                done.set()

        try:
            threading.Thread(target=read, name="coverage-thunderpick", daemon=True).start()
        except Exception:
            _THUNDER_READ.release()
            raise
        if done.wait(_STATUS_WAIT) and result:
            st = result[0]
    m = {"ok": "ok", "not_configured": "off", "paused": "off", "rate_limited": "backoff", "auth_failed": "failing",
         "unavailable": "failing", "empty": "ok", "starting": "starting"}
    return _row("CS2", "Thunderpick", m.get(st, "unknown"), now if st in ("ok", "empty") else None, st, now)


def _moneyline(now):
    import moneyline
    out = []
    for name, s in (moneyline.status() or {}).items():
        st = "ok" if s.get("ok") else ("failing" if s.get("consecutive_failures") else "stale" if s.get("last_success") else "starting")
        # audit-refresh-1210: the last attempt is the error's time only while failures are counted (a success resets
        # them and clears last_error); the row says whether a good read came after it
        kind, text = error_note(s.get("last_error"), s.get("last_attempt") if s.get("consecutive_failures") else None,
                                s.get("last_success"), now)
        out.append(_row("Moneylines", str(name), st, s.get("last_success"),
                        (text or s.get("note") or None), now, s.get("quotes"),
                        failures=s.get("consecutive_failures"), error_state=kind))
    return out


def _lol(srv, now):
    import workspace_api as api
    snap = dict(api._adapter("lol")._SNAP)
    if snap.get("body") is None:
        return [_row("LoL", "LoL board", "unknown", None, "board not read yet", now)]
    out = []
    for bk, f in (snap.get("feeds") or {}).items():
        st = {"ok": "ok", "stale": "stale", "failed": "failing"}.get((f or {}).get("state"), (f or {}).get("state") or "unknown")
        out.append(_row("LoL", f"{bk} (board)", st, (f or {}).get("at"), (f or {}).get("error"), now,
                        sum(1 for k in (snap.get("index") or {}) if k[0] == bk)))
    if out:                                        # audit-refresh-1210: the LoL board is built here, so snapshot = page
        ats = [(f or {}).get("at") for f in (snap.get("feeds") or {}).values()]
        src = min(ats) if ats and all(ats) else None
        out.insert(0, freshness_row("LoL", src, snap.get("at"), snap.get("at"), now, source_stale_s=STALE_S,
                                    source_label="pick'em"))
    return out or [_row("LoL", "LoL board", "unknown", None, "no feeds listed", now)]


PICKEM_SOURCE_STALE_S = 25 * 60        # sports/picks.py STALE_S: a pick'em line older than this is out of every pool
PAGE_STALE_S = 5 * 60                  # the hub re-checks its copy every BOARD_TTL (20 s) while anyone reads it
_SEEN = re.compile(rb'"seen_at":\s*"([^"]+)"')      # x["rec"]: the record's compact JSON (workspace_sports.record_of)


def _newest_seen(snap, platform):
    """The newest source read (offer.seen_at) of `platform` among the lines on the hub's copy of the board."""
    best = None
    for (p, _rid), x in (snap.get("index") or {}).items():
        if p != platform:
            continue
        m = _SEEN.search(x.get("rec") or b"")
        t = _ts(m.group(1).decode()) if m else None
        if t and (best is None or t > best):
            best = t
    return best


def freshness_row(group, source_at, snapshot_at, page_at, now, source_stale_s=PICKEM_SOURCE_STALE_S,
                  snapshot_stale_s=STALE_S, page_stale_s=PAGE_STALE_S, source_label="source"):
    """audit-refresh-1210: one sport's three ages, kept apart - source fetch (newest read of the source carried by the
    board), snapshot (the board build's own time) and page (when the server last refreshed the copy members are served).
    The 2026-12-10 audit saw an NBA board 8-11 min old whose PrizePicks / Underdog lines were last read 38 min before,
    shown as one 'ok, 13 min' row. State: the worst of the three against its own limit; a missing age is never fresh."""
    ages = {k: (round(now - t, 1) if t else None) for k, t in
            (("source_age_s", _ts(source_at)), ("snapshot_age_s", _ts(snapshot_at)), ("page_age_s", _ts(page_at)))}
    limits = {"source_age_s": source_stale_s, "snapshot_age_s": snapshot_stale_s, "page_age_s": page_stale_s}
    late = [k for k, a in ages.items() if a is None or a > limits[k]]
    detail = (f"{source_label} fetch {_age(ages['source_age_s'])} · snapshot {_age(ages['snapshot_age_s'])} · "
              f"page {_age(ages['page_age_s'])}")
    if late:
        detail += " · over limit: " + ", ".join(k[:-6].replace("_", " ") for k in late)
    return {"group": group, "source": "Freshness (source / snapshot / page)", "state": "stale" if late else "ok",
            "last_good": _iso(_ts(source_at)), "age_s": ages["source_age_s"], "count": None, "detail": detail,
            **ages, "limits_s": limits}


def _sports(srv, lg, now):
    import workspace_sports
    import workspace_books as wb
    # Never start a board build (or expire / re-encode one) for the diagnostic page.
    snap = workspace_sports._SNAP.get(lg) or {}
    if snap.get("body") is None:
        return [_row(lg.upper(), "Sports service board", "unknown", None, "board not read yet", now)]
    out = []
    newest = {}
    for p, f in (snap.get("feeds") or {}).items():
        # audit-refresh-1210: 'Last good read' is the newest read of this source on the board (offer.seen_at), no longer
        # the board build's time - a fresh build can carry old pick'em lines. The build's time is the Freshness row's
        newest[p] = _newest_seen(snap, p)
        st = "ok" if f.get("state") == "ok" else f.get("state") or "unknown"
        out.append(_row(lg.upper(), workspace_sports.book_label(p) + " (board)", st,
                        newest[p] or f.get("at") or snap.get("as_of"), None, now,
                        sum(1 for k in (snap.get("index") or {}) if k[0] == p), stale_s=PICKEM_SOURCE_STALE_S,
                        snapshot_at=snap.get("as_of")))
    got = [t for t in newest.values() if t]
    # the pick'em source that is furthest behind decides (a missing one leaves the source age unknown, never fresh)
    src = min(got) if got and len(got) == len(newest) else None
    out.insert(0, freshness_row(lg.upper(), src, snap.get("as_of"), snap.get("at"), now, source_label="pick'em"))
    quotes, _ = wb.book_quotes(snap)
    by = {}
    for (plat, *_), b, _x in quotes:
        t = _ts(b.get("seen_at"))
        by.setdefault(plat, []).append(t)
    for plat, ts in sorted(by.items()):
        good = [t for t in ts if t]
        newest = max(good) if good else None
        ages = [now - t for t in good]
        label = (workspace_sports.book_label(plat.split(":", 1)[1]) + " · The Odds API") if plat.startswith("oddsapi:") else workspace_sports.book_label(plat)
        out.append(_row(lg.upper(), label + " (book prices)", "ok" if newest else "unknown", newest, None, now, len(ts),
                        median_staleness_s=round(statistics.median(ages), 1) if ages else None))
    if not by:
        out.append(_row(lg.upper(), "Sportsbook prices", "stale", None, "no book price is attached to any line", now))
    return out


def _extra(srv, now):
    import book_providers as bp
    import workspace_books as wb
    cov = wb.coverage(srv, now=now) if bp.enabled_ids() else {}
    out = []
    import novig_quotes
    if novig_quotes.running():
        for sport, current in novig_quotes.health().items():
            out.append(_row(sport.upper(), "Novig", current["state"], current["at"],
                            current["error"] or "Two-sided catalog quotes before player matching",
                            now, current["count"], stale_s=novig_quotes.TTL,
                            next_poll_in_s=current["retry_in_s"], enabled=True))
    for h in bp.health(now):
        if h.get("id") == "novig" and novig_quotes.running():
            continue  # older, restricted app endpoints are not the public catalog
        st = h.get("state")
        st = {"via sports service": "ok"}.get(st, st)
        detail = h.get("last_error") or h.get("note") or ("flag " + h["flag"] + " is off" if not h["enabled"] and h.get("flag") else None)
        if st == "blocked":                         # no flag, no poller: the evidence the config records
            out.append(_row("Extra books", h["label"], st, None, h.get("note"), now, None, flag=None, enabled=False,
                            checked_at=h.get("checked_at"), evidence=h.get("evidence")))
            continue
        out.append(_row("Extra books", h["label"], st, h.get("last_ok"), detail, now, h.get("offers"),
                        stale_s=h.get("stale_after_s") or STALE_S, flag=h["flag"], enabled=h["enabled"],
                        median_staleness_s=h.get("median_staleness_s"), failures=h.get("failures"),
                        next_poll_in_s=h.get("next_poll_in_s"), backoff_until=_iso(h.get("backoff_until")),
                        requests=h.get("requests"), coverage=cov.get(h["id"]), skipped=h.get("skipped"),
                        **{k: h[k] for k in ("extra_rows", "extra_status", "resume_error", "read_phase") if k in h}))
    return out


def _alerts(now):
    import workspace_alerts as wa
    s = dict(wa._STATUS)
    st = "off" if not wa.configured() else {"running": "ok", "error": "failing"}.get(s.get("state"), "starting")
    return _row("Jobs", "Background alerts (Whop push)", st, s.get("checked_at"), s.get("error") or
                f"scanned {s.get('scanned', 0)}, queued {s.get('queued', 0)}, capped {s.get('capped', 0)} in the last tick", now,
                stale_s=10 * 60)


def build(srv, now=None):
    # A sport can publish while a preceding source is still being read.
    # Use the observation time for each section. A supplied replay clock stays fixed.
    clock = time.time if now is None else lambda: now
    started, start = clock(), time.monotonic()
    rows = []
    _safe(rows, "CS2", "PrizePicks / Underdog boards", lambda: _cs2(srv, clock()))
    _safe(rows, "CS2", "HLTV database", lambda: _hltv(clock()))
    _safe(rows, "CS2", "Thunderpick", lambda: _thunderpick(clock()))
    _safe(rows, "Moneylines", "Moneyline sources", lambda: _moneyline(clock()))
    _safe(rows, "LoL", "LoL board", lambda: _lol(srv, clock()))
    for lg in ("nba", "nfl"):
        _safe(rows, lg.upper(), "Sports service", lambda lg=lg: _sports(srv, lg, clock()))
    _safe(rows, "Extra books", "Extra book providers", lambda: _extra(srv, clock()))
    _safe(rows, "Jobs", "Background alerts", lambda: _alerts(clock()))
    counts = {}
    for r in rows:
        counts[r["state"]] = counts.get(r["state"], 0) + 1
    doc = {"at": _iso(started), "summary": counts, "rows": rows}
    try:
        import supplemental_quotes
        comparisons = supplemental_quotes.health(clock())
        if comparisons:
            doc["comparisons"] = comparisons
    except Exception:
        pass
    elapsed = time.monotonic() - start
    if elapsed >= .1:
        doc["build_ms"] = round(1000 * elapsed)
    return doc


def shared(srv):
    def compute():
        return 200, json.dumps(build(srv), default=str, separators=(",", ":")).encode()
    return srv.shared(("admin_coverage",), compute, ttl=TTL)


def _age(s):
    if s is None:
        return "—"
    s = float(s)
    return f"{int(s)}s" if s < 90 else f"{int(s // 60)}m" if s < 5400 else f"{s / 3600:.1f}h"


COLOR = {"ok": "#3FD07A", "stale": "#f5c842", "backoff": "#f5c842", "starting": "#8a8a8a", "off": "#8a8a8a", "blocked": "#8a8a8a",
         "refused": "#ff5a5a", "failing": "#ff5a5a",
         "unknown": "#ff5a5a"}


def page(doc):
    from dabble_resume import _phase

    e = html.escape
    rows = []
    for r in doc["rows"]:
        cov = r.get("coverage") or {}
        cov_txt = "; ".join(f"{s.upper()}: {c.get('covered_subjects', 0)}/{c.get('board_subjects', 0)} markets "
                            f"({c.get('coverage_pct') if c.get('coverage_pct') is not None else '—'}%), median {_age(c.get('median_staleness_s'))}"
                            for s, c in cov.items() if isinstance(c, dict) and "error" not in c)
        pending = [s.upper() for s, c in cov.items() if isinstance(c, dict) and "error" in c]
        phase = _phase(r.get("read_phase")) if r.get("source") == "Dabble" else None
        extra = " · ".join(x for x in (
            f"Stopped at {phase}" if phase and r.get("state") in ("backoff", "refused") else "",
            f"median staleness {_age(r['median_staleness_s'])}" if r.get("median_staleness_s") is not None else "",
            f"failures {r['failures']}" if r.get("failures") else "",
            f"backoff until {r['backoff_until']}" if r.get("backoff_until") else "",
            f"next poll in {_age(r['next_poll_in_s'])}" if r.get("next_poll_in_s") is not None else "",
            f"checked {r['checked_at']}, evidence {r.get('evidence') or '—'}" if r.get("checked_at") else "",
            cov_txt, "No recent tab summary for " + ", ".join(pending) if pending else "") if x)
        rows.append(f"<tr><td>{e(r['group'])}</td><td>{e(r['source'])}</td><td><b style='color:{COLOR.get(r['state'], '#ccc')}'>{e(r['state'])}</b></td>"
                    f"<td>{e(_age(r.get('age_s')))}</td><td>{e(str(r['count'])) if r.get('count') is not None else '—'}</td>"
                    f"<td>{e(str(r.get('detail') or ''))}{('<br><small>' + e(extra) + '</small>') if extra else ''}</td></tr>")
    summary = " · ".join(f"{e(k)} {v}" for k, v in sorted(doc["summary"].items()))
    return f"""<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Source health</title><style>body{{background:#000;color:#eee;font:14px/1.45 system-ui,sans-serif;margin:0;padding:16px}}
h1{{font-size:20px;margin:0 0 4px}}p{{color:#8a8a8a;margin:0 0 12px}}.wrap{{overflow-x:auto}}table{{border-collapse:collapse;width:100%;min-width:720px}}
th,td{{border-bottom:1px solid #1c1c1c;padding:8px 10px;text-align:left;vertical-align:top}}th{{color:#8a8a8a;font-weight:500;font-size:12px}}
small{{color:#8a8a8a}}</style></head><body><h1>Source health</h1><p>Built {e(doc['at'])} · {summary} · refreshes every {TTL}s, no provider is called by this page.</p>
<div class=wrap><table><thead><tr><th>Group</th><th>Source</th><th>State</th><th>Last good read</th><th>Lines</th><th>Detail</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></div></body></html>"""


def dryrun_page(doc):
    e = html.escape
    items = []
    for p in doc["payloads"]:
        body = f"<pre>{e(json.dumps(p.get('payload'), indent=2))}</pre>" if p.get("payload") else f"<p>Not sent: {e(p.get('why') or '')}</p>"
        items.append(f"<section><h3>{e(p['member'])} → {e(p['destination'])} ({e(p['status'])})</h3>{body}</section>")
    ex = f"<pre>{e(json.dumps(doc['example'], indent=2))}</pre>" if doc.get("example") else "<p>No current board row to build an example from.</p>"
    return f"""<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Alert dry run</title><style>body{{background:#000;color:#eee;font:14px/1.45 system-ui,sans-serif;margin:0;padding:16px}}
pre{{background:#0b0b0b;border:1px solid #1c1c1c;padding:10px;white-space:pre-wrap;word-break:break-word}}p{{color:#8a8a8a}}</style></head>
<body><h1>Alert dry run</h1><p>Nothing here is sent or written. Delivery configured: {'yes' if doc['configured'] else 'no (SCOUT_BACKGROUND_ALERTS, WHOP_API_KEY, WHOP_NOTIFICATION_EXPERIENCE_ID)'} ·
deep link {'on' if doc['deeplink'] else 'off'} · cooldown {doc['cooldown_s']}s · daily cap {doc['daily_cap']} · subscribers {doc['subscribers']}</p>
<h2>Example payload</h2>{ex}<h2>Next tick, per subscriber</h2>{''.join(items) or '<p>No subscribers.</p>'}</body></html>"""
