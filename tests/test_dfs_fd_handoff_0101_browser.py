"""One signed-in browser, a synthetic salary list and private CSV Edit copy."""
import csv
import io
import time
from urllib.parse import urlsplit

import pytest

import workspace_api
import workspace_desk
from tests.test_desk_hub_1231_browser import sample
from tests.test_dfs_fd_entries_0101 import HEAD, encode
from tests.test_upgrade_browser import context, env, sync_api  # noqa: F401


def files(salaries):
    rows = []
    for player in csv.DictReader(io.StringIO(salaries.decode())):
        rows.append([player["Id"], player["Position"], "Player", player["Nickname"], "Sample", "16", "8",
                     player["Salary"], player["Game"], player["Team"], player["Opponent"],
                     "", "", "", "", "", player["Roster Position"]])
    template = [["entry_id", "contest_id", "contest_name", "entry_fee",
                 "PG", "PG", "SG", "SG", "SF", "SF", "PF", "PF", "C", "", "Instructions"]]
    for i in range(7):
        template.append([str(9100000456 + i), "123456-77", "PrivateCup,101", "0.05", *([""] * 10)])
    template[1].append("Row remains intact")
    template[1][4] = rows[0][0] + ":" + rows[0][3]
    template[6].extend(["Player ID + Player Name", *HEAD])
    for i, row in enumerate(rows):
        if len(template) <= 7+i:
            template.append([""] * 14)
        template[7+i].extend([row[0] + ":" + row[3], *row])
    return encode([HEAD, *rows]), template


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_fanduel_entry_copy_is_private_and_requires_live_roster(env, monkeypatch, engine):  # noqa: F811
    for k, v in {"SCOUT_UI_V3": "1", "SCOUT_TOOLS_NEW": "1", "SCOUT_BOARD_FIRST": "0"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(workspace_desk, "_UPLOADS", {})
    now = int(time.time()) // 60 * 60
    board, salary = sample(now)
    salary, entries = files(salary)
    original = workspace_api.GET["board"]

    def answer(h, srv, q, *rest):
        if q.get("sport") == "nba":
            return h.send(200, board, headers={"Cache-Control": "private, no-store"})
        return original(h, srv, q, *rest)

    def local(r):
        if not r.request.url.startswith(env.url + "/"):
            return r.abort()
        path = urlsplit(r.request.url).path
        if path == "/api/upgrade/game-books":
            return r.fulfill(json={"sport": "nba", "games": []})
        if path == "/api/upgrade/desk-prices":
            return r.fulfill(json={"sport": "nba", "v": 1, "groups": []})
        return r.continue_()

    def doc(text):
        return {"name": "sample.csv", "mimeType": "text/csv", "buffer": text.encode()}

    monkeypatch.setitem(workspace_api.GET, "board", answer)
    with sync_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch(timeout=75000)
        except sync_api.TimeoutError:
            raise
        except sync_api.Error as exc:
            pytest.skip(f"{engine} missing: {exc}")
        ctx = context(browser, env, {"width": 1440, "height": 960})
        try:
            ctx.route("**/*", local)
            ctx.add_init_script("try{localStorage.setItem('scout-tour-v1','seen')}catch{}")
            p = ctx.new_page()
            p.set_default_timeout(10000)
            get = p.locator
            errors, sent, downloads = [], [], []
            p.on("pageerror", lambda e: errors.append(str(e)))
            p.on("request", lambda r: sent.append((r.url, r.post_data or "")))
            p.on("download", lambda item: downloads.append(item))
            p.goto(env.url + "/#/tools?v3=dfs&lg=nba", wait_until="domcontentloaded", timeout=25000)
            get("[data-desk=site][data-key=fanduel]").click()
            get(".pgd-dfs-head [data-desk=import]").click()
            lock = p.evaluate("""ms=>{const d=new Date(ms);
                return new Date(ms-d.getTimezoneOffset()*60000).toISOString().slice(0,16)}""", (now + 7200) * 1000)
            get("[data-field=fdTime]").fill(lock)
            with p.expect_response(lambda r: "/api/upgrade/desk?" in r.url and r.request.method == "POST") as reply:
                get("[data-field=file]").set_input_files(doc(salary))
            assert reply.value.status == 200
            get("[data-desk=forget]").wait_for()
            if not get("[data-desk=solve]:visible").count():
                get("[data-desk=right-pane][data-key=lineup]:visible").first.click()
            get("[data-desk=solve]:visible").first.click()
            get("[data-desk=handoff-open]").click()
            slot_ids = get("[data-desk=slot]").evaluate_all("els=>els.map(x=>x.dataset.key)")
            assert len(set(slot_ids)) == 9
            field = get("[data-field=entry-file]")
            text = encode(entries)
            field.set_input_files(doc(text.replace("123456-77", "654321-77")))
            get(".pgd-handoff .pgd-warn").wait_for()
            assert not get("[data-desk=handoff-save]").count()
            field.set_input_files(doc(text))
            get("[data-field=assign-0], .pgd-handoff .pgd-warn").first.wait_for()
            assert not get(".pgd-handoff .pgd-warn").count(), get(".pgd-handoff").inner_text()
            get("[data-field=assign-0]").select_option("0")
            assert "replace" in get(".pgd-handoff .pgd-warn").inner_text().lower()
            confirm = get("[data-desk=handoff-confirm]")
            save = get("[data-desk=handoff-save]")
            assert save.is_disabled()
            confirm.click()
            get("[data-desk=handoff-clear]").click()
            get("[data-desk=handoff-next]").click()
            get("[data-field=assign-6]").select_option("0")
            assert save.is_disabled()
            confirm.click()
            with p.expect_download() as dl:
                save.click()
            assert dl.value.suggested_filename == "prop-grader-fanduel-nba-entries.csv"
            with dl.value.path().open(encoding="utf-8-sig", newline="") as f:
                checked = list(csv.reader(f))
            expected = [r.copy() for r in entries]
            expected[7][4:13] = slot_ids
            assert checked == expected
            assert save.is_disabled()
            assert p.evaluate("""() => !/PrivateCup|9100000456/.test(
                JSON.stringify([localStorage,sessionStorage,location.href]))""")
            get("[data-desk=handoff-close]").click()
            assert "PrivateCup" not in get("body").inner_text()
            get("[data-desk=handoff-open]").click()
            field.set_input_files(doc(text))
            get("[data-desk=handoff-suggest]").click()
            assert get("[data-field=assign-0]").input_value() == ""
            assert get("[data-field=assign-1]").input_value() == "0"
            confirm.click()
            # Cross the deadline immediately before download, before the next timer.
            p.evaluate("""() => {
                const real=Date.now;
                Date.now=()=>real()+10800000;
                document.querySelector('[data-desk=handoff-save]').click();
            }""")
            assert not save.count()
            assert len(downloads) == 1 and not errors
            assert not any("PrivateCup" in v or "9100000456" in v for req in sent for v in req)
        finally:
            ctx.close()
            browser.close()
