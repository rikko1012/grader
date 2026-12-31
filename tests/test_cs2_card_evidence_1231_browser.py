"""CS2 member cards, fixture responses only. Keep the observed data, never guess missing prices."""
import pytest

import research_focus as focus
from tests import test_player_splits_browser as splits
from tests.test_player_splits_browser import fit, open_fixture, switches, tab3  # noqa: F401
from tests.test_upgrade_browser import browser, env  # noqa: F401


def setup_research(monkeypatch, script):
    marker = "if (window.qaCase==='slow')"
    assert marker in splits.FIXTURE
    monkeypatch.setattr(splits, "FIXTURE", splits.FIXTURE.replace(marker, script + marker))


@pytest.mark.parametrize("kind", ["verified", "missing", "changed"])
def test_one_player_table_with_maps_and_only_recorded_prices(browser, env, monkeypatch, kind):
    monkeypatch.setattr(focus, "enabled", lambda: True)
    setup_research(monkeypatch, """
      const old = {date:'2026-11-06', name:'River', team:'Five', maps:['Dust 2','Mirage'], result:'W', value:8};
      const ambiguous = {...old, name:'Twice'};
      out.matchup.similar = [old, ambiguous, {...ambiguous, maps:['Ancient','Nuke']}];
      rows.forEach(g=>{delete g.win_pct;});
    """)
    ctx, page = open_fixture(browser, env, monkeypatch, {"width": 320, "height": 844})
    try:
        card = "document.querySelector('#hub-detail .h-card-head').__v3Card.doc.record"
        r = page.evaluate(card)
        q = dict(sport="cs2", book=r["offer"]["platform"], id=str(r["offer"]["offer_id"]), revision=r["offer"]["revision"])
        anchor = focus._tag(r, q)
        assert anchor and r["market"]["period"] == "maps12"
        assert not page.locator(".v3p-tabs3 [data-v3p-tab=odds]").count()
        if kind == "changed":
            anchor["revision"] = "another"
        row = dict(date="2026-11-06", team="Five", player="River", value=8, result="W", spot=5, role="IGL", win_p=.615)
        peers = [row, dict(row, player="Twice", win_p=None),
                 dict(row, player="Zero", value=0, win_p=0, line=0, projection=0, role="Entry", book="prizepicks",
                      maps=["de_nuke", "de_anubis"])]
        reply = dict(anchor=anchor, tab="similar", data=dict(rows=peers, days=120))
        page.route("**/research-focus?*", lambda req: req.fulfill(json=reply if kind != "missing" else {"available": False}))
        tab3(page, "matchup")
        panel = page.locator("#hub-detail .v3p-extra")
        page.wait_for_function("!document.querySelector('.rf-panel [role=status]')")
        assert panel.locator("table").count() == 1
        assert panel.locator("thead th").all_inner_texts() == ["Player", "Series", "Result"]
        assert "—" not in panel.locator("tbody").inner_text()
        rows = panel.locator("tbody tr")
        assert "Dust 2 + Mirage" in rows.first.inner_text()
        if kind == "verified":
            assert "Other players vs." not in panel.inner_text()
            assert "Rank 5" in rows.first.inner_text() and "Team win" in rows.first.inner_text()
            assert "61.5%" in rows.first.inner_text()
            assert "Mirage" not in rows.nth(1).inner_text() and "Nuke" not in rows.nth(1).inner_text()
            assert "Nuke + Anubis" in rows.last.inner_text()
            assert all(v in rows.last.inner_text() for v in ("0.0%", "Push 0", "Proj 0", "Diff 0", "PrizePicks"))
            assert panel.locator(".rf-panel .rx-scroll").evaluate("s=>s.scrollWidth<=s.clientWidth+1")
            panel.locator("[data-rf-opt=role]").select_option("Entry")
            assert rows.count() == 1 and "Zero" in rows.first.inner_text()
        else:
            assert "Other players vs." in panel.inner_text()
            assert "No verified games" not in panel.inner_text()
            assert "61.5%" not in panel.inner_text() and "Zero" not in panel.inner_text()
        assert page.evaluate(card) == r
        fit(page)
    finally:
        ctx.close()


def test_small_odds_sample_shows_observations_and_matches_role_dates(browser, env, monkeypatch):
    setup_research(monkeypatch, """
      out.tonight.odds_source='Verified provider';
      out.tonight.odds_seen_at=new Date(Date.now()-30000).toISOString();
      rows.forEach((g,i)=>{g.win_pct=i<3?[50,72.1,55][i]:null});
      rows.reverse();
    """)
    ctx, page = open_fixture(browser, env, monkeypatch, {"width": 390, "height": 844})
    try:
        page.wait_for_function("document.querySelector('.v3s-count')?.textContent.includes('All since Nov 4')")
        tab3(page, "role")
        assert "24 series since Nov 4" in page.locator(".v3s-panel").inner_text()
        tab3(page, "odds")
        panel = page.locator(".v3s-panel")
        assert "Win chance now" in panel.inner_text() and "Verified provider" in panel.inner_text()
        assert panel.locator("tbody tr").count() == 3
        assert "72.1%" in panel.locator("tbody").inner_text()
        assert "—" not in panel.locator(".v3s-odds").inner_text()
        panel.locator(".v3s-buckets button:enabled").first.click()
        page.wait_for_function("document.querySelectorAll('.v3p-c2__bar').length===2")
        fit(page)
    finally:
        ctx.close()


def test_prior_team_requires_a_verified_current_core(browser, env, monkeypatch):
    ctx, page = open_fixture(browser, env, monkeypatch)
    try:
        notes = page.evaluate("""() => {
          const note = window.ScoutV3.splits.priorTeams;
          const core = {players:['one','two','three','four','five'],min:3};
          const game = {via:'roster', opponent:'Old Club', faced:core.players.slice(0,3)};
          return [game, {...game, via:'team'}, {...game, opponent:'Today'},
            {...game, faced:['one','one','two','other']}].map(g=>note({opponent:'Today', core, series:[g,g]}));
        }""")
        assert notes[0].count("Old Club") == 1 and "3+" in notes[0]
        assert notes[1:] == ["", "", ""]
    finally:
        ctx.close()
