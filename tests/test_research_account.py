"""Private upgrade pages stay bound to one signed-in account across tab changes."""

import pytest

from tests.test_workspace_api import env, get, pair, post, track  # noqa: F401


def handle(env, account):
    status, doc = get(env, "me", user=account)
    assert status == 200
    return doc["member"]


def test_mine_tags_cached_and_older_pages_when_revisions_match(env):
    legs = pair(env)
    handles = [handle(env, u) for u in ("one", "two")]
    assert len(set(handles)) == 2
    for user in ("one", "two"):
        assert track(env, legs, user=user)[0] == 200
    ids = {}
    for user, member in zip(("one", "two"), handles):
        for route in ("mine", "mine", "mine?limit=1", "mine?before=2099-01-01T00:00:00Z"):
            status, doc = get(env, route, user=user)
            assert status == 200 and doc["member"] == member and doc["rev"] == 1
            rows = {r["id"] for r in doc["receipts"]}
            assert len(rows) == 2 and ids.setdefault(user, rows) == rows
    assert ids["one"].isdisjoint(ids["two"])


@pytest.mark.parametrize("route", ["mine", "mine?before=2099-01-01T00:00:00Z", "state"])
def test_old_tab_cannot_read_a_new_account(env, route):
    owner = handle(env, "one")
    headers = {"X-Upgrade-Member": owner}
    assert get(env, route, user="one", headers=headers)[0] == 200
    assert get(env, route, user="two", headers=headers) == (409, {"error": "account_changed"})
    assert get(env, route, user="two")[0] == 200  # Existing clients omit the optional check.
    assert get(env, route, user=None, headers=headers)[0] != 200


def test_expected_account_cannot_authorize_or_retarget_writes(env):
    original, current = (handle(env, u) for u in ("one", "two"))
    headers = {"X-Upgrade-Member": original}
    before = get(env, "state", user="two")[1]
    state = {"rev": before["rev"], "prefs": {"board": "sports"}}
    ticket = {"idem": "example-picks-123", "legs": pair(env),
              "entry_key": "underdog", "entry_type": "standard"}
    for name, body in (("state", state), ("track", ticket)):
        assert post(env, name, body, user="two", headers=headers) == (409, {"error": "account_changed"})
    for user in ("one", "two"):
        assert get(env, "state", user=user)[1]["rev"] == before["rev"]
        assert get(env, "mine", user=user)[1]["receipts"] == []
    ok = {"X-Upgrade-Member": current}
    assert post(env, "state", state, user="two", headers=ok)[0] == 200
    assert post(env, "track", ticket, user="two", headers=ok)[0] == 200
    assert get(env, "mine", user="one")[1]["receipts"] == []
    assert len(get(env, "mine", user="two")[1]["receipts"]) == 2
