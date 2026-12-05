"""rr-1205 (owner 2026-12-05: "You need to be reading this week of data"). The scraper reads each player's HLTV weapon page
for the last 7 days too (player_awp_recent). That share decides first - same bands as the 90-day share (>= 25% AWPer,
<= 10% rifler), at least 60 kills, read within 3 days. When it names the other role than the 90-day stats / Liquipedia, it is
a role change: the source starts "Role change", the role tag follows it and the player's headshot lines show no grade."""
from datetime import date, timedelta

import pytest

import role_display as rd
import roles
from tests.test_audit13_site import get, site  # noqa: F401  (site = the shared server fixture)

TODAY = date.today()


def hrow(team, roles_, share, kills=1800, wshare=None, wkills=None, wend=None):
    return dict(team=team, wiki="x", roles=list(roles_), igl=False, awper="awp" in roles_, team_match=True, updated=str(TODAY),
                kills=kills, awp_kills=int(share * kills), awp_share=share, end=str(TODAY),
                week_kills=wkills, week_share=wshare, week_end=str(wend or TODAY) if wshare is not None else None)


@pytest.fixture
def state(monkeypatch):
    monkeypatch.delenv("CS2_ROLE_LABELS", raising=False)
    monkeypatch.delenv("SCOUT_ROLE_FIX", raising=False)
    monkeypatch.setenv("SCOUT_ROLE_WEEK", "1")
    monkeypatch.setitem(roles._HLTV, "rows", {
        "swapawp": [hrow("Testers", ["rifle"], 0.13, wshare=0.36, wkills=150)],      # leen-like: rifler listed, AWPs this week
        "swaprif": [hrow("Testers", ["awp"], 0.29, wshare=0.02, wkills=170)],        # next1me-like: AWPer by 90 days, rifles now
        "steady": [hrow("Vitality", ["awp"], 0.37, wshare=0.41, wkills=120)],        # agrees: no change
        "thin": [hrow("Testers", ["rifle"], 0.05, wshare=0.40, wkills=40)],          # one series this week: too few kills
        "stale": [hrow("Testers", ["rifle"], 0.05, wshare=0.40, wkills=200, wend=TODAY - timedelta(days=4))],
        "middle": [hrow("Testers", ["rifle"], 0.05, wshare=0.18, wkills=200)],       # between the bands: not decided
        "noweek": [hrow("Testers", ["awp"], 0.33)]})
    monkeypatch.setitem(roles._STATE, "data", {"teams": {}, "players": {}})
    monkeypatch.setattr(roles, "refresh", lambda *a, **k: None)
    monkeypatch.setattr(roles, "refresh_hltv", lambda *a, **k: None)
    import cs2_roles
    monkeypatch.setattr(cs2_roles, "_STATE", {"art": None, "by_nick": {}, "at": 0.0, "tried": 0.0, "error": None, "loaded": True})
    return roles


def test_this_week_finds_both_swaps(state):
    awp, src = roles.awp_role("swapawp", "Testers")
    assert awp is True and src.startswith("Role change: HLTV weapon stats this week: 36% of 150 kills with the AWP (7 days to ")
    awp, src = roles.awp_role("swaprif", "Testers")
    assert awp is False and src.startswith("Role change: HLTV weapon stats this week: 2% of 170 kills")
    assert roles.changed_role("swapawp", "Testers")[0] is True and roles.changed_role("swaprif", "Testers")[0] is False


def test_agreeing_week_is_the_source_but_no_change(state):
    awp, src = roles.awp_role("steady", "Vitality")
    assert awp is True and src.startswith("HLTV weapon stats this week: 41%")
    assert roles.changed_role("steady", "Vitality") is None


@pytest.mark.parametrize("nick", ["thin", "stale", "middle", "noweek"])
def test_thin_stale_or_undecided_weeks_fall_back_to_90_days(state, nick):
    assert roles.week_role(nick, "Testers") is None and roles.changed_role(nick, "Testers") is None
    assert roles.awp_role(nick, "Testers") == roles._sources_role(nick, "Testers")
    assert "90 days to" in roles.awp_role(nick, "Testers")[1]


@pytest.mark.parametrize("val", [None, "0", ""])
def test_off_by_default_and_off_restores_90_days_and_liquipedia(state, monkeypatch, val):
    if val is None:
        monkeypatch.delenv("SCOUT_ROLE_WEEK", raising=False)
    else:
        monkeypatch.setenv("SCOUT_ROLE_WEEK", val)
    assert roles.changed_role("swapawp", "Testers") is None and roles.awp_role("swapawp", "Testers")[0] is False
    assert roles.awp_role("swaprif", "Testers")[0] is True and rd.cs2_label("swaprif", "Testers") == "AWPer"


def test_namesake_on_another_team_gets_nothing(state):
    assert roles.week_role("swapawp", "Other Org") is None and roles.changed_role("swapawp", "Other Org") is None


def test_confirmed_list_still_comes_first(state, monkeypatch):
    monkeypatch.setitem(roles._HLTV, "rows", {"leen": [hrow("Leo", ["rifle"], 0.13, wshare=0.02, wkills=150)]})
    monkeypatch.setattr(roles, "_FIX", {})
    assert roles.awp_role("leen", "Leo")[1].startswith("Role change on Leo: AWPer")


def test_role_tag_follows_a_change(state):
    assert rd.cs2_label("swapawp", "Testers") == "AWPer"
    assert rd.cs2_label("swaprif", "Testers") == "Rifler"
    assert rd.cs2_label("steady", "Vitality") == "AWPer"


def test_headshot_lines_of_a_detected_change_show_no_grade(state):
    import workspace_api
    src = roles.awp_role("swaprif", "Testers")[1]
    x = dict(nick="swaprif", prop="hs", scope="12", line=13.5, side="Less", p=0.69, proj=11.5, grade="A-", units=0.5,
             awp_src=src, team_name="Testers")
    sc = workspace_api.record_of(x)["scout"]
    assert sc["grade"] is None and sc["p_side"] is None and sc["hold"]["short"] == "Role change"
    assert sc["hold"]["reason"].startswith("Role change: HLTV weapon stats this week: 2% of 170 kills")
    steady = workspace_api.record_of(dict(x, nick="steady", awp_src=roles.awp_role("steady", "Vitality")[1]))["scout"]
    assert steady["grade"] == "A-" and steady["hold"] is None


class _Cur:
    def __init__(self, has_view):
        self.has_view, self.sql = has_view, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def execute(self, sql, *a):
        self.sql.append(sql)

    def fetchone(self):
        return (self.has_view,)

    def fetchall(self):
        row = ("swapawp", "Testers", "Swapawp", "rifle", False, False, True, "2026-12-05", 1800, 234, 0.13, "2026-12-05")
        return [row + ((150, 0.36, str(TODAY)) if self.has_view else (None, None, None))]


@pytest.mark.parametrize("has_view", [True, False])
def test_bulk_load_reads_the_week_when_the_scraper_has_it(monkeypatch, has_view):
    import hltv as h
    cur = _Cur(has_view)

    class Con:
        def cursor(self):
            return cur

        def close(self):
            pass

    monkeypatch.setattr(roles, "_HLTV", {"at": 0.0, "rows": {}})
    monkeypatch.setattr(roles, "_snapshot", lambda rows: None)
    monkeypatch.setattr(h, "dsn", lambda: "postgres://x")
    monkeypatch.setattr(h, "_connect", lambda: Con())
    roles.refresh_hltv()
    row = roles._HLTV["rows"]["swapawp"][0]
    assert row["awp_share"] == 0.13 and row["kills"] == 1800
    if has_view:
        assert "LEFT JOIN player_awp_recent w USING (playerid)" in cur.sql[-1]
        assert (row["week_kills"], row["week_share"], row["week_end"]) == (150, 0.36, str(TODAY))
    else:                                          # an older scraper database: no view, the 90-day rows load as before
        assert "player_awp_recent" not in cur.sql[-1]
        assert row["week_share"] is None



def test_held_line_card_doc_carries_no_saved_chance():
    """rf-1205 follow-up: the card doc of a held role-change headshot line (live next1me card on Dec 5 still had
    forecast.p_saved 0.69 and the books row's scout_side 'under' / p_side 0.69) carries neither"""
    import inspect
    import workspace_api
    src = inspect.getsource(workspace_api._line_body_timed)
    assert '"p_saved": None if rec["scout"].get("hold") else fc.get("p_pick")' in src
    assert '"scout_side": None if r["scout"].get("hold") else _side(o)' in src
    assert '"p_side": None if r["scout"].get("hold") else o.get("p")' in src


def test_admin_role_week_lists_the_real_flips_with_the_switch_off(state, site, monkeypatch):
    """/admin/role_week.json (admin only, read-only) shows what the week rule would change, even while SCOUT_ROLE_WEEK
    is off - the review before switching it on"""
    import server
    monkeypatch.delenv("SCOUT_ROLE_WEEK", raising=False)
    monkeypatch.setattr(server, "ADMIN_TOKEN", "tok123")
    assert get("/admin/role_week.json").code == 404
    b = get("/admin/role_week.json", headers={"X-Admin-Token": "tok123"}).body()
    assert b["switch_on"] is False and b["newest_week_end"] == str(TODAY)
    assert [(f["nick"], f["week"], f["now"]) for f in b["flips"]] == [("swapawp", "AWPer", "Rifler"), ("swaprif", "Rifler", "AWPer")]
    c = b["counts"]
    assert (c["flip"], c["agree"], c["thin"], c["stale"], c["between"], c["with_week"]) == (2, 1, 1, 1, 1, 6)
    assert roles.awp_role("swaprif", "Testers")[0] is True           # the page changes nothing
