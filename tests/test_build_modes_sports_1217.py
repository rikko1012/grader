"""bm-1 modes over several sports through the real route (the all-sports fixture): Mixed sports, and PrizePicks same-game slips that pass
the same recheck a member's slip gets."""
import slip_modes as sm
import workspace_build_modes as bm
from tests.test_workspace_all_sports import API, env  # noqa: F401  (env is the fixture)
from tests.test_workspace_api import call


def test_mixed_sports_builds_two_sports_on_every_slip(env):  # noqa: F811
    st, d = call(env, "GET", API + "generate?platform=prizepicks&type=power&slips=4&picks=2&sports=cs2,nba,nfl&mode=mixed", user="u1")
    assert st == 200 and d["mode"] == {"id": "mixed"} and (d["slips"] or d["shortage"])
    assert d["slips"], d["shortage"]
    assert all(len({l["sport"] for l in s["legs"]}) > 1 for s in d["slips"])


def test_the_page_is_told_which_app_takes_which_sport(env):  # noqa: F811
    st, d = call(env, "GET", API + "me", user="u1")
    f = d["features"]["build_modes"]
    assert f["pair_sports"]["prizepicks"] == ["nfl"] or f["pair_sports"]["prizepicks"] == ["nfl", "soccer"]
    assert {"cs2", "nfl"} <= set(f["pair_sports"]["underdog"]) and "nba" not in f["pair_sports"]["underdog"]
    assert f["modes"] == list(sm.MODES) and bm.table().version == "corr-1"


def test_nba_alone_is_told_plainly_it_has_no_correlated_picks(env):  # noqa: F811
    for app, kind in (("underdog", "standard"), ("prizepicks", "power")):
        st, d = call(env, "GET", API + f"generate?platform={app}&type={kind}&slips=4&picks=2&sports=nba&mode=corr", user="u1")
        assert st == 200 and not d["slips"] and d["shortage"].startswith("Grader has no correlated picks for NBA on ")
