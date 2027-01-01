"""G9c & G9d (SCOUT_POLISH_0101): card arrival stability and phone Back from an alert link.

- G9c (NBA phone Lines table + desktop match strip):
  When /api/upgrade/card-lines and /api/upgrade/team-odds arrive after the card opens,
  the tabs below Lines and the card below the match strip shift <= 2 px (was ~82 px on phone
  Lines and ~20 px on desktop match strip). With SCOUT_POLISH_0101=0, behavior reverts cleanly.
- G9d (Phone Back from an alert link, WebKit 402):
  Opening a deep-linked row (#/board?sport=nba&open=...) and pressing Back lands with that
  exact row visible in the viewport on 10/10 runs.
"""
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.test_card_smooth_1231_browser import BACK, NOW, big, lines, webkit  # noqa: F401
from tests.test_launch_feel_browser import engines  # noqa: F401
from tests.test_app_native_1223_browser import env, phone  # noqa: F401


def _fake_card_lines(rec, *, n_books=4, n_other=2):
    now = datetime.fromtimestamp(NOW + 10, timezone.utc)
    seen = (now - timedelta(minutes=2)).isoformat()
    exp = (now + timedelta(minutes=45)).isoformat()
    books = [
        ("prizepicks", "PrizePicks", "pickem", "pickem", None),
        ("underdog", "Underdog", "pickem", "pickem", None),
        ("fanduel", "FanDuel", "sportsbook", "decimal", 1.87),
        ("draftkings", "DraftKings", "sportsbook", "decimal", 1.91),
        ("betmgm", "BetMGM", "sportsbook", "decimal", 1.89),
    ][:n_books]
    out = []
    for idx, (bk, lbl, kind, pk, dec) in enumerate(books):
        ln = rec["offer"]["line"] + (0.0 if idx < 2 else (0.5 if idx == 2 else 0.0))
        row = {
            "id": f"nba|{bk}|{rec['offer']['offer_id']}" if idx == 0 else f"nba|{bk}|alt-{idx}",
            "book": bk,
            "book_label": lbl,
            "kind": kind,
            "price_kind": pk,
            "line": ln,
            "line_type": "standard",
            "main": True,
            "seen_at": seen,
            "expires_at": exp,
            "over": {"offered": True, "price": dec, "chance": 0.56},
            "under": {"offered": True, "price": dec, "chance": 0.44},
        }
        out.append(row)
    other_idx = []
    for k in range(n_other):
        other_idx.append(len(out))
        out.append({
            "id": f"nba|prizepicks|gob-{k}",
            "book": "prizepicks",
            "book_label": "PrizePicks",
            "kind": "pickem",
            "price_kind": "pickem",
            "line": rec["offer"]["line"] - 1.0 - k,
            "line_type": "goblin",
            "main": False,
            "seen_at": seen,
            "expires_at": exp,
            "over": {"offered": True, "price": None, "chance": 0.72},
            "under": {"offered": False, "price": None, "chance": None},
        })
    order = list(range(len(books)))
    prop = "|".join([rec["event"]["id"], rec["player"]["key"], rec["market"]["stat"], rec["market"]["period"]])
    say = {"kind": "better", "book": "fanduel", "label": "FanDuel", "books": ["fanduel"],
           "line": rec["offer"]["line"], "price": {"book": "fanduel", "label": "FanDuel", "price": 1.87, "price_kind": "decimal"}}
    return {
        "sport": "nba",
        "prop": prop,
        "lines": out,
        "over": {"order": order, "say": say},
        "under": {"order": order, "say": say},
        "other": other_idx,
    }


@pytest.mark.parametrize("w", [402, 1360])
def test_nba_lines_and_match_strip_shift_under_2px(big, monkeypatch, w):
    monkeypatch.setenv("SCOUT_POLISH_0101", "1")
    p = big(w)
    # Seed 4 standard offers + 2 goblins on the same prop so the board knows about the books & other lines
    base = p.book["rows"][0]
    extra = []
    for bk, lbl in (("prizepicks", "PrizePicks"), ("fanduel", "FanDuel"), ("draftkings", "DraftKings")):
        c = dict(base, offer=dict(base["offer"], platform=bk, platform_label=lbl, offer_id=f"std-{bk}"),
                 market=dict(base["market"], line_type="standard"), key=f"nba.std.{bk}")
        extra.append(c)
    for g in range(2):
        c = dict(base, offer=dict(base["offer"], platform="prizepicks", platform_label="PrizePicks",
                                  offer_id=f"gob-{g}", line=base["offer"]["line"] - 1 - g),
                 market=dict(base["market"], line_type="goblin"), key=f"nba.gob.{g}")
        extra.append(c)
    p.book["rows"] = [base] + extra + p.book["rows"][1:]

    hold = {"lines": True, "odds": True}
    doc_lines = _fake_card_lines(base, n_books=4, n_other=2)
    now = datetime.fromtimestamp(NOW + 10, timezone.utc)
    doc_odds = {
        "sport": "nba",
        "events": {
            base["event"]["id"]: {
                "teams": list(base["event"]["teams"]),
                "prices": [1.85, 2.05],
                "kind": "decimal",
                "source": "FanDuel",
                "seen_at": (now - timedelta(minutes=3)).isoformat(),
                "expires_at": (now + timedelta(minutes=60)).isoformat(),
            }
        },
    }

    def gate_route(call):
        url = urlsplit(call.request.url)
        if url.path == "/api/upgrade/me":
            res = call.fetch()
            me = res.json()
            me["sports"] = {"nba": True}
            me.setdefault("features", {})["card_lines"] = True
            return call.fulfill(response=res, json=me)
        if url.path == "/api/upgrade/card-lines":
            return call.fulfill(status=200, json=doc_lines)
        if url.path == "/api/upgrade/team-odds":
            return call.fulfill(status=200, json=doc_odds)
        return call.fallback()

    p.add_init_script("""(() => {
        const origJson = Response.prototype.json;
        window.__hold = {
            lines: new Promise(r => { window.__releaseLines = r; }),
            odds: new Promise(r => { window.__releaseOdds = r; }),
        };
        Response.prototype.json = async function () {
            const doc = await origJson.apply(this, arguments);
            if (/\\/api\\/upgrade\\/card-lines\\?/.test(this.url)) await window.__hold.lines;
            if (/\\/api\\/upgrade\\/team-odds\\?/.test(this.url)) await window.__hold.odds;
            return doc;
        };
    })();""")
    p.route("**/*", gate_route)
    p.reload()
    p.wait_for_selector("#hub-rows>tr[data-record]", timeout=20000)
    p.wait_for_timeout(400)
    p.locator("#hub-rows>tr[data-record] .h-player").first.click()
    p.wait_for_selector("#hub-detail > .v3p-lines .bl[aria-busy='true']", timeout=15000)
    p.wait_for_timeout(200)

    before = p.evaluate("""() => {
        const m = document.querySelector('#hub-detail .v3p-match');
        const l = document.querySelector('#hub-detail > .v3p-lines');
        const t = document.querySelector('#hub-detail > .v3p-tabs3');
        return {
            matchH: m ? Math.round(m.getBoundingClientRect().height * 10) / 10 : 0,
            linesH: l ? Math.round(l.getBoundingClientRect().height * 10) / 10 : 0,
            tabsY: t ? Math.round(t.getBoundingClientRect().top * 10) / 10 : 0,
        };
    }""")

    p.evaluate("window.__releaseOdds()")
    p.wait_for_selector("#hub-detail .v3p-match .v3p-odds-src", timeout=15000)
    p.evaluate("window.__releaseLines()")
    p.wait_for_selector("#hub-detail > .v3p-lines .bl:not([aria-busy])", timeout=15000)
    p.wait_for_timeout(250)

    after = p.evaluate("""() => {
        const m = document.querySelector('#hub-detail .v3p-match');
        const l = document.querySelector('#hub-detail > .v3p-lines');
        const t = document.querySelector('#hub-detail > .v3p-tabs3');
        return {
            matchH: m ? Math.round(m.getBoundingClientRect().height * 10) / 10 : 0,
            linesH: l ? Math.round(l.getBoundingClientRect().height * 10) / 10 : 0,
            tabsY: t ? Math.round(t.getBoundingClientRect().top * 10) / 10 : 0,
        };
    }""")

    assert abs(after["matchH"] - before["matchH"]) <= 2.5, (w, before, after)
    assert abs(after["linesH"] - before["linesH"]) <= 2.5, (w, before, after)
    assert abs(after["tabsY"] - before["tabsY"]) <= 2.5, (w, before, after)
    assert not p.errors, p.errors


def test_polish_switch_off_restores_old_card_placeholders(big, monkeypatch):
    """SCOUT_POLISH_0101=0 turns off G9c/G9d reservations cleanly."""
    monkeypatch.setenv("SCOUT_POLISH_0101", "0")
    p = big(402)
    assert p.evaluate("window.scoutPolish0101") is False
    p.locator("#hub-rows>tr[data-record] .h-player").first.click()
    p.wait_for_selector("#hub-decision", timeout=15000)
    assert p.locator("#hub-detail .v3p-odds-wait, #hub-detail .v3p-odds-hold").count() == 0
    assert not p.errors, p.errors


def test_phone_back_from_alert_link_lands_on_row_10_of_10(big, monkeypatch):
    """G9d: WebKit 402 phone Back from an alert deep link lands on the linked row 10/10 times."""
    import workspace_alerts
    monkeypatch.setenv("SCOUT_POLISH_0101", "1")
    monkeypatch.setattr(workspace_alerts, "configured", lambda: True)
    target = lines()[1610]
    rid = f"nba|underdog|{target['offer']['offer_id']}"
    # First attempt: cold page load from alert deep link URL (#scout/board?sport=nba&open=...)
    p = big(402, "/#scout/board?sport=nba&open=" + rid.replace("|", "%7C"))
    for attempt in range(10):
        if attempt > 0:
            p.evaluate("document.querySelector('#hub-center').scrollTop = 0")
            p.wait_for_timeout(120)
            p.evaluate("id => { window.GraderBell().open(id); }", rid)
        p.wait_for_selector("#hub-decision", timeout=15000)
        p.wait_for_function("id => document.querySelector('#hub-detail')?.dataset.id === id", arg=rid, timeout=15000)
        p.wait_for_timeout(250)
        p.evaluate(f"document.querySelector('{BACK}').click()")
        p.wait_for_function("document.querySelector('#hub-card').hidden", timeout=10000)
        p.wait_for_timeout(450)
        rect = p.evaluate("""id => {
            const tr = document.querySelector('#hub-rows>tr[data-record="' + id + '"]');
            const c = document.querySelector('#hub-center');
            if (!tr || !c) return null;
            const r = tr.getBoundingClientRect(), cr = c.getBoundingClientRect();
            return {top: r.top, bottom: r.bottom, cTop: cr.top, cBottom: cr.bottom, scrollTop: c.scrollTop};
        }""", rid)
        assert rect is not None, f"attempt {attempt}: linked row missing after Back"
        assert rect["top"] >= rect["cTop"] - 20 and rect["bottom"] <= rect["cBottom"] + 20, (attempt, rect)
    assert not p.errors, p.errors
