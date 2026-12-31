"""Check displayed hard expiry while the board and its settings finish apart."""
import pytest

from tests.test_desk_sports_1231_browser import member, env, browser, TOOLS, ROW  # noqa: F401


@pytest.mark.parametrize("delayed", ["board", "rules", "fast-device"])
def test_settings_clock_covers_the_complete_refresh(member, delayed):  # noqa: F811
    p, url, _, _ = member
    p.goto(url + "/#/tools")
    p.locator(TOOLS).wait_for()
    p.evaluate("""delayed => {
        const clock = Date.now, fast = delayed === 'fast-device';
        Date.now = () => clock() + (fast ? 35000 : -120000);
        // A device without a valid Date header uses its wall clock in scoutNow.
        if (fast) window.scoutNow = () => Date.now();
        const rules = GraderBoard.deskRules, board = GraderBoard.desk;
        let resolve;
        const ready = new Promise(r => {resolve = r});
        const wait = () => new Promise(r => setTimeout(r, 1300));
        GraderBoard.deskRules = async (...args) => {
            const cfg = await rules(...args);
            resolve(cfg.now + (fast ? 15000 : 600));
            if (delayed === 'rules') await wait();
            return cfg;
        };
        GraderBoard.desk = async (...args) => {
            const body = await board(...args), end = await ready;
            const recs = new Map([...body.recs.entries()].map(([k, rec]) =>
                [k,{...rec,offer:{...rec.offer,expires_at:end}}]));
            if (delayed === 'board') await wait();
            return {...body,recs};
        };
    }""", delayed)
    p.goto(url + "/#/tools?v3=markets&lg=nba")
    p.locator(".pgd-header [data-desk=refresh]:enabled").wait_for()
    assert "Board unavailable" not in p.locator(".pgd").inner_text()
    assert p.locator(ROW).count() == (1 if delayed == "fast-device" else 0)
