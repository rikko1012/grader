"""Local member-only salary -> solver -> selected DK Edit Entries copy.
All identifiers, fees and rosters here are invented test data. No provider session.
"""
import csv
import io
import os
from pathlib import Path

import pytest

from tests.test_dfs_export_1231_browser import local_member  # noqa: F401
from tests.test_upgrade_browser import env  # noqa: F401


def template(salaries):
    grid=list(csv.reader(io.StringIO(salaries.decode('utf-8-sig'))))
    rows=[["Entry ID","Contest Name","Contest ID","Entry Fee","CPT",*(["UTIL"]*5),"","Instructions"]]
    for i in range(1,len(grid)+7):
        left=[""]*10
        if i in (1,2,3):
            left[:4]=[str(9007199254740992+i),"Friday, Night <A>" if i<3 else "Double", "721" if i<3 else "722", "$0.25"]
            if i==2:
                left[4:]=["205","300","301","302","303","304"]
        rows.append(left+[""]+(grid[i-7] if i>=7 else [str(i)+". Check entries" if i<6 else ""]))
    return rows


def file(rows):
    out=io.StringIO(newline="")
    csv.writer(out).writerows(rows)
    return {"name":"DKEntries.csv","mimeType":"text/csv","buffer":out.getvalue().encode()}


def lineup(local_member,engine,width):
    p,salary=local_member(engine,width)
    if not p.locator("[data-desk=solve]:visible").count():
        p.locator("[data-desk=right-pane][data-key=lineup]:visible").first.click()
    p.locator("[data-desk=solve]:visible").first.click()
    p.locator("[data-desk=handoff-open],.pgd-warn").first.wait_for()
    assert not p.locator(".pgd-warn").count(), p.locator(".pgd-warn").all_text_contents()
    p.locator("[data-desk=handoff-open]").click()
    return p,template(salary["buffer"])


def snap(p,name):
    folder=os.getenv("PG_DESK_SHOTS")
    if folder:
        p.screenshot(path=str(Path(folder)/f"{name}.png"))


@pytest.mark.parametrize("engine,width", [("chromium",1440),("webkit",320)])
def test_own_entries_pick_and_copy_local(local_member,engine,width):
    p,rows=lineup(local_member,engine,width)
    requests=[]
    p.on("request", lambda r: requests.append((r.url,r.post_data)))
    get=p.locator
    get("[data-field=entry-file]").set_input_files(file(rows))
    get("[data-field=entry-group],.pgd-handoff .pgd-warn").first.wait_for()
    assert not get(".pgd-handoff .pgd-warn").count(), get(".pgd-handoff").inner_text()
    assert not get("[data-desk=handoff-save]").count()
    get("[data-field=entry-group]").select_option("721")
    assert get(".pgd-entry-row").count()==2 and get(".pgd-entry-summary a").count()==0
    get("[data-desk=handoff-suggest]").click()
    assert get("[data-field=assign-0]").input_value()=="0"
    assert get("[data-field=assign-1]").input_value()==""
    assert get("[data-desk=handoff-save]").is_disabled()
    get("[data-desk=handoff-confirm]").click()
    assert get("[data-desk=handoff-save]").is_enabled()
    get("[data-field=entry-group]").select_option("722")
    assert not get("[data-desk=handoff-save]").count()
    get("[data-field=entry-group]").select_option("721")
    get("[data-field=assign-1]").select_option("0")
    assert 'replace 1 existing' in get(".pgd-handoff .pgd-warn").inner_text()
    assert get("[data-desk=handoff-save]").is_disabled()
    get(".pgd-handoff summary").click()
    get("[data-desk=handoff-confirm]").click()
    assert get(".pgd-handoff").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    snap(p,f"dk-confirm-{width}")
    with p.expect_download() as download:
        get("[data-desk=handoff-save]").click()
    f=download.value
    assert f.suggested_filename=="prop-grader-draftkings-nba-entries.csv"
    filled=list(csv.reader(io.StringIO(f.path().read_text(encoding="utf-8-sig"))))
    assert len(rows)==len(filled)
    assert filled[2][4]=="200" and set(filled[2][5:10])==set(map(str,range(301,306)))
    filled[2][4:10]=rows[2][4:10]
    assert filled==rows
    assert get("[data-desk=handoff-save]").is_disabled()
    assert not any("900719925474099" in str(x) or "Friday" in str(x) for x in requests)
    assert not p.evaluate("JSON.stringify([localStorage,sessionStorage]).includes('900719925474099')")
    get("[data-desk=handoff-close]").click()
    get("[data-desk=handoff-open]").click()
    assert get("[data-field=entry-file]").count()==1 and not get(".pgd-entry-row").count()
    assert not p.errors


def test_reject_modified_slate_and_clear_on_rebuild(local_member):
    p,rows=lineup(local_member,"chromium",1280)
    get=p.locator
    bad=[r[:] for r in rows]
    bad[8][16]="9000"
    get("[data-field=entry-file]").set_input_files(file(bad))
    get(".pgd-handoff .pgd-warn").wait_for()
    assert not get("[data-desk=handoff-save]").count()
    get("[data-field=entry-file]").set_input_files(file(rows))
    get("[data-field=entry-group]").select_option("722")
    get("[data-desk=handoff-suggest]").click()
    get("[data-desk=handoff-confirm]").click()
    get("[data-desk=solve]:visible").first.click()
    get("[data-desk=handoff-open]:visible").first.wait_for()
    assert not get(".pgd-handoff").count()
    assert not p.errors
