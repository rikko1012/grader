"""site_watch_page.py (sw-1, Dec 23 2026): /admin/watch, the owner's plain status page. page(site_watch.status()) -> bytes.

Every row the watch looks at, green or red with its age, what is wrong now and since when, and the last repairs and messages. It is
plain HTML from the record in memory: no script, nothing is fetched, and it reloads itself once a minute. Behind the admin check in
server.py; every text on it is escaped. It never says that a message has arrived: only GitHub knows that."""
import time
from datetime import datetime
from html import escape

from site_watch import GROUPS, NEUTRAL, OUTSIDE, age_text

WORD = {"good": "OK", "look": "Late", "wrong": "Wrong", "unknown": "Not read", "refused": "Refused", "off": "Off"}
STOPPED_S = 20 * 60                                     # no look for this long = the watch itself is stuck

CSS = """
:root{--bg:#080c13;--panel:#101826;--line:#22304a;--text:#eef4fc;--muted:#a3b2c9;--good:#2fd67f;--look:#ffb63d;--wrong:#ff6b6f;--off:#6f7f98;--done:#7db4ff;--glow:#17345a}
@media(prefers-color-scheme:light){:root{--bg:#f3f6fb;--panel:#fff;--line:#d9e1ec;--text:#101a29;--muted:#51607a;--good:#0b7d45;--look:#8f5600;--wrong:#c4202d;--off:#66748c;--done:#1d5fc4;--glow:#dce8fb}}
*{box-sizing:border-box}
body{margin:0;background:radial-gradient(120% 340px at 85% 0,var(--glow),transparent),var(--bg);color:var(--text);font:14px/1.45 Inter,system-ui,-apple-system,"Segoe UI",sans-serif;-webkit-text-size-adjust:100%}
.wrap{max-width:1180px;margin:0 auto;padding:18px 14px 40px}
h1{font-size:22px;line-height:1.2;margin:0;letter-spacing:-.3px}
h2{font-size:14px;margin:0;display:flex;justify-content:space-between;gap:12px;align-items:baseline}
h2 small,.muted{color:var(--muted);font-weight:450;font-size:12px}
.top{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:12px}
.again{display:inline-flex;align-items:center;min-height:44px;padding:0 16px;border:1px solid var(--line);border-radius:12px;background:var(--panel);color:var(--text);text-decoration:none;font-weight:600}
.again:focus-visible{outline:2px solid var(--done);outline-offset:2px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:12px 14px}
.verdict{display:flex;gap:12px;align-items:center;border-left:4px solid var(--c)}
.verdict b{display:block;font-size:17px;line-height:1.25}
.lamp{flex:none;width:10px;height:10px;border-radius:50%;background:var(--c);box-shadow:0 0 0 3px color-mix(in srgb,var(--c) 22%,transparent)}
.good{--c:var(--good)}.look{--c:var(--look)}.wrong{--c:var(--wrong)}.off,.unknown,.refused{--c:var(--off)}.repair{--c:var(--done)}.over{--c:var(--good)}.restart{--c:var(--look)}
.now{display:grid;gap:8px;margin-top:10px}
.now .card{border-left:4px solid var(--c)}.now b{display:block;font-size:15px}
.groups{margin-top:12px}.groups .card{break-inside:avoid;margin-bottom:12px}.groups .card:last-child{margin-bottom:0}
@media(min-width:900px){.groups{columns:2;column-gap:12px}}
ul{list-style:none;margin:8px 0 0;padding:0}
li{display:grid;grid-template-columns:10px minmax(0,1fr) auto;gap:3px 12px;align-items:center;padding:6px 0;border-top:1px solid var(--line)}
li span,li div{min-width:0;overflow-wrap:anywhere}
li small{display:block;color:var(--muted);font-size:12px}
.age{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
.age b{color:var(--c);font-weight:650}
.log li{align-items:start}.log .lamp{margin-top:6px}
.foot{margin-top:12px}.foot p{margin:6px 0 0}
.coverage{margin-top:12px}.coverage summary{padding:12px 0;cursor:pointer;font-weight:650;overflow-wrap:anywhere}
.coverage details{border-top:1px solid var(--line)}.coverage summary small{font-weight:450;color:var(--muted)}
.coverage li{grid-template-columns:minmax(0,1fr) minmax(5em,auto)}.coverage li b{overflow-wrap:anywhere}
.coverage .num{font-variant-numeric:tabular-nums;text-align:right}.coverage summary:focus-visible{outline:2px solid var(--done)}
code{font:12px ui-monospace,Consolas,monospace;overflow-wrap:anywhere}
"""


def _ago(t, now):
    return f"{age_text(max(0, now - t))} ago" if t else ""


def _epoch(iso):
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _verdict(doc, now):
    looked, wrong = _epoch(doc.get("looked_at")), [p for p in doc["open"].values() if not p.get("good")]
    every = f"It looks every {doc['every_s'] // 60} minutes."
    if looked is None:
        return "unknown", "No look yet", "The first one comes about five minutes after a start."
    if now - looked > STOPPED_S:
        return "wrong", f"The watch has not looked for {age_text(now - looked)}", "What is below is old."
    said = f"Last look {_ago(looked, now)}. {every}" + (f" The last try failed ({doc['last_error']})." if doc.get("last_error") else "")
    if wrong:
        return "wrong", "1 thing is wrong" if len(wrong) == 1 else f"{len(wrong)} things are wrong", said
    rows = doc.get("rows") or []
    counts = [f"{n} {label}" for level, label in (("look", "to review"), ("unknown", "not read"), ("refused", "refused"))
              if (n := sum(r.get("level") == level for r in rows))]
    if counts or doc.get("last_error"):
        return "look", "Some checks need attention", said + (" " + ", ".join(counts) + "." if counts else "")
    return "good", "Everything the watch looks at is working", said


def _open(doc, now):
    out = []
    for rid, p in sorted(doc["open"].items(), key=lambda x: x[1]["since"]):
        if p.get("good"):
            what = f"No longer seen as wrong for {age_text(now - p['good'])}. It is over when that lasts."
        elif p.get("told"):                             # handed over, not delivered: that is all this service can know
            what = f"Handed to the job on GitHub {_ago(p['told'], now)}. Its next look after that sends the message."
            if rid in OUTSIDE:
                what += f" The message only says: {NEUTRAL[OUTSIDE[rid]]}."
        elif p.get("effect"):
            what = "It comes with a bigger problem. That one is the message."
        else:
            what = "You get a message if it lasts."
        out.append(f'<div class="card {"good" if p.get("good") else "wrong"}"><b>{escape(p["text"])}</b>'
                   f'<span class="muted">For {age_text(now - p["since"])}. {escape(what)}</span></div>')
    return f'<section class="now" aria-label="Wrong now">{"".join(out)}</section>' if out else ""


def _row(r):
    limits = [f"{word} after {age_text(r[k])}" for word, k in (("late", "look_s"), ("wrong", "wrong_s")) if r.get(k)]
    word = "Check" if r["level"] == "look" and r["age_s"] is None and not str(r["note"]).startswith("Late") else WORD.get(r["level"], "Not read")
    note = f"<small>{escape(str(r['note']))}</small>" if r["note"] else ""
    age = f"{age_text(r['age_s'])} " if r["age_s"] is not None else ""
    return (f'<li class="{escape(r["level"])}"{f" title={chr(34)}{escape(", ".join(limits).capitalize())}{chr(34)}" if limits else ""}>'
            f'<i class="lamp" aria-hidden="true"></i><div>{escape(r["name"])}{note}</div><span class="age">{age}<b>{word}</b></span></li>')


def _group(name, rows):
    n = {k: sum(r["level"] == k for r in rows) for k in ("good", "look", "wrong")}
    said = ", ".join(f"{n[k]} {w}" for k, w in (("wrong", "wrong"), ("look", "to check"), ("good", "OK")) if n[k])
    return f'<section class="card"><h2>{escape(name)} <small>{said}</small></h2><ul>{"".join(map(_row, rows))}</ul></section>'


def _log(entries, now):
    if not entries:
        return '<p class="muted">Nothing yet.</p>'
    kinds = {"repair": "Repair", "restart": "Restart", "wrong": "Message", "over": "Message", "refused": "Message", "off": "Message"}
    return "<ul>" + "".join(
        f'<li class="{escape(str(e.get("kind")))}"><i class="lamp" aria-hidden="true"></i><div>{escape(str(e.get("text")))}</div>'
        f'<span class="age">{_ago(e.get("t"), now)}<small>{kinds.get(e.get("kind"), "")}</small></span></li>' for e in entries[:20]) + "</ul>"


def _data(doc, now):
    from member_coverage import HARD, SPORTS
    report = doc.get("member_coverage") or {}
    if not report.get("sports"):
        return ""
    sections = []
    for sport, label in SPORTS.items():
        snap = report["sports"].get(sport) or {}
        n = snap.get("counts") or {}
        details = []
        for key, row in sorted((snap.get("markets") or {}).items()):
            needs = [f"{row[k]:,} {k.replace('_', ' ')}" for k in (*HARD, "history_absent", "no_games", "no_projection",
                     "no_decision", "no_estimate", "no_side", "no_quote_time", "population_only") if row.get(k)]
            if needs:
                title = " · ".join(str(key).split("|")).replace("_", " ")
                details.append(f'<li><div><b>{escape(title)}</b><small>{escape(", ".join(needs))}</small></div>'
                               f'<span class="num">{row.get("listed", 0):,} lines</span></li>')
        providers = []
        for key, row in sorted((snap.get("books") or {}).items()):
            providers.append(f'{escape(str(key))} {row.get("listed", 0):,}')
        prices = sum(sum(v.values()) for v in (snap.get("prices") or {}).values())
        if prices:
            providers.append(f"{prices:,} comparison price" + ("" if prices == 1 else "s"))
        if snap.get("price_pending"):
            details.append("<li>Comparison prices await a matching board.</li>")
        for key in ("missing_forecasts", "missing_prices", "changed_prices", "invalid_prices"):
            if n.get(key):
                label = key.replace("_", " ")
                details.append(f'<li>{n[key]:,} {label[:-1] if n[key] == 1 else label}</li>')
        state = escape(str(snap.get("state", "waiting")))
        totals = (f'{n.get("listed", 0):,} lines · {n.get("history_ready", 0):,} with games · '
                  f'{n.get("no_projection", 0):,} without projections') if state == "read" else "Waiting for a matching board"
        content = '<p class="muted">' + ' · '.join(providers) + '</p>' if providers else ''
        if details:
            content += '<ul>' + ''.join(details) + '</ul>'
        elif state != "read":
            content += '<p class="muted">A fresh source and its matching player cards have yet to be verified.</p>'
        else:
            content += '<p class="muted">No market gaps found in this snapshot.</p>'
        sections.append(f'<details><summary>{escape(label)} <small>{totals}</small></summary>{content}</details>')
    return ('<section class="card coverage"><h2>Player data by market'
            f'<small>{_ago(report.get("at"), now)}</small></h2>'
            '<p class="muted">Each line is counted once on its board. A missing projection and missing games can affect '
            'the same line. Comparison prices are separate. A new player may have no completed games.</p>'
            + ''.join(sections) + '</section>')


def _lost(doc, now):
    """What lost its data today: market, app, what is gone and what the line looks like without it. Counts only."""
    from member_coverage import SPORTS
    sections = []
    for sport, events in (doc.get("lost_lines") or {}).items():
        rows = []
        for e in reversed(events):
            built = f", board of {time.strftime('%H:%M:%S', time.gmtime(e['board_at']))} UTC" if e.get("board_at") else ""
            when = f"{_ago(e['last'], now)}, for {age_text(e['last'] - e['first'])}{built}"
            if e.get("lines", 0) > sum(r[-1] for r in e["rows"]):
                when += f". {e['lines']:,} lines at once, not all are named"
            rows += [f'<li><div><b>{escape(" · ".join((app, stat, period)).replace("_", " "))}</b>'
                     f'<small>{escape(f"{what}: {why}. {when}")}</small></div><span class="num">{n:,} lines</span></li>'
                     for app, stat, period, what, why, n in e["rows"]]
        sections.append(f'<details><summary>{escape(SPORTS.get(sport, sport))} <small>{len(events)} in the last day</small></summary>'
                        f'<ul>{"".join(rows)}</ul></details>')
    return ('<section class="card coverage"><h2>Lines that lost their data</h2><p class="muted">The largest number of each while it went on. '
            f'The reason is what the line looked like without its data.</p>{"".join(sections)}</section>') if sections else ""


def page(doc, now=None):
    now = time.time() if now is None else now
    if not doc.get("on"):
        body = ('<div class="card verdict off"><i class="lamp" aria-hidden="true"></i><div><b>The watch is switched off</b>'
                '<span class="muted">Take <code>SCOUT_SITE_WATCH=0</code> away on cs2-scout to switch it on again.</span></div></div>')
    else:
        level, head, said = _verdict(doc, now)
        outside = _epoch(doc.get("outside_look_at"))
        body = (f'<div class="card verdict {level}" role="status"><i class="lamp" aria-hidden="true"></i><div><b>{escape(head)}</b>'
                f'<span class="muted">{escape(said)}</span></div></div>{_open(doc, now)}'
                f'<div class="groups">{"".join(_group(g, [r for r in doc["rows"] if r["group"] == g]) for g in GROUPS)}'
                f'<section class="card log"><h2>Last repairs and messages <small>Repairs are {"on" if doc["repairs"] else "off"}</small></h2>'
                f'{_log(doc["log"], now)}</section></div>{_data(doc, now)}{_lost(doc, now)}'
                '<section class="card foot"><h2>How it works</h2><p class="muted">Red = members see it. When it lasts you get one message, one more '
                'each time it comes back, and one when it is over, as a GitHub issue in the grader repository. Late, Check and Refused = worth knowing, '
                'no message. Those issues can be read by anybody, so about memory, restarts, errors and storage they only say that the site or the '
                'storage needs attention.</p>'
                '<p class="muted">A job on GitHub reads this watch about every ten minutes and sends the messages, so you are also told when the whole '
                f'site is down.{f" The answer it reads was last read {_ago(outside, now)}, but anybody can read it." if outside else ""} Whether a '
                'message went out is only shown by the issues with the label site-watch. When that job stands still, nobody can send you a message, and '
                'the row &ldquo;The look from outside&rdquo; turns late.</p>'
                '<p class="muted">It does not see a grade that is wrong, or a page that looks wrong on a phone.</p>'
                '<p class="muted">Off switches on cs2-scout: <code>SCOUT_SITE_WATCH_REPAIR=0</code> stops the repairs, <code>SCOUT_SITE_WATCH=0</code> '
                'stops everything.</p></section>')
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta name="color-scheme" content="dark light"><meta name="robots" content="noindex"><meta http-equiv="refresh" content="60">'
            f'<title>Site watch</title><style>{CSS}</style></head><body><main class="wrap"><div class="top"><h1>Site watch</h1>'
            f'<a class="again" href="">Reload</a></div>{body}</main></body></html>').encode("utf-8")
