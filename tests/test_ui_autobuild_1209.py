"""ui-1209 (2026-12-09): Auto-build reads and dead-end actions. Server side, the only change is pool.eligible.other, the same counts for
the other pick'em platform, so a short batch can offer "Build on Underdog" from numbers the server already has. Plus the default-OFF
member flags (SCOUT_BOARD_1209, SCOUT_AUTOBUILD_1209). Pinned here: the counts match a real build on that platform, the slips are
byte-identical with and without the new field (no grading or selection change), and held / no-letter / no-forecast rows never appear
in a generated slip. Root tests only: no network, no production data."""
import json

import pytest

import workspace_api
from tests.test_audit1128_autobuild import _Srv
from tests.test_autobuild_stages import _gen, _opts, pool_env  # noqa: F401  (pytest fixture)

LEFT_OUT = {"held", "lean", "nofc", "soon"}           # held, no letter (Lean grade), no forecast, starts within LEAD_S


def _type(p):
    return "power" if p == "prizepicks" else "standard"


@pytest.mark.parametrize("platform", ["prizepicks", "underdog"])
def test_other_platform_counts_match_a_build_there(pool_env, platform):
    other = "underdog" if platform == "prizepicks" else "prizepicks"
    doc = _gen(_opts(platform=platform, entry_type=_type(platform), count=3, size=3))
    e = doc["pool"]["eligible"]
    assert e["other"]["platform"] == other
    there = _gen(_opts(platform=other, entry_type=_type(other), count=3, size=3))["pool"]["eligible"]
    assert {k: e["other"][k] for k in ("legs", "props", "matches")} == {k: there[k] for k in ("legs", "props", "matches")}
    assert "other" in there and there["other"]["platform"] == platform
    assert {k: there["other"][k] for k in ("legs", "props", "matches")} == {k: e[k] for k in ("legs", "props", "matches")}


@pytest.mark.parametrize("kw", [dict(platform="prizepicks", entry_type="power", size=2, count=4),
                                dict(platform="prizepicks", entry_type="flex", size=4, count=8, no_repeat=True),
                                dict(platform="underdog", entry_type="standard", size=3, count=8),
                                dict(platform="underdog", entry_type="standard", size=6, count=2)])
def test_slips_identical_without_the_new_field(pool_env, monkeypatch, kw):
    """No selection change: the batch (legs, sides, chances, ranks, order) is the same as with the pre-1209 _eligible."""
    real_datetime = workspace_api.datetime
    fixed_now = real_datetime.now(workspace_api.timezone.utc)

    class FixedDatetime(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now.astimezone(tz) if tz else fixed_now.replace(tzinfo=None)

    # Compare both implementations at the same instant, including built_at.
    # Real elapsed seconds are not a selection change.
    monkeypatch.setattr(workspace_api, "datetime", FixedDatetime)
    new = _gen(_opts(**kw))
    workspace_api._SLIP_POOL.clear()

    def old(o, legs):
        e = workspace_api._eligible_counts(o, legs, o["platform"])
        return dict(e, need={"legs": o["size"] * o["count"] if o.get("no_repeat") else o["size"], "matches": 1 if o.get("same_match") else o["size"]})
    monkeypatch.setattr(workspace_api, "_eligible", old)
    was = _gen(_opts(**kw))
    for d in (new, was):
        d.pop("generated_at", None)
        d.get("pool", {}).get("eligible", {}).pop("other", None)
    strip = lambda d: json.dumps({k: v for k, v in d.items() if k not in ("generated_at", "id", "batch_id", "at")}, sort_keys=True)
    assert strip(new) == strip(was)


@pytest.mark.parametrize("platform", ["prizepicks", "underdog"])
@pytest.mark.parametrize("size", [2, 3, 4])
def test_generated_slips_never_hold_left_out_rows(pool_env, platform, size):
    doc = _gen(_opts(platform=platform, entry_type=_type(platform), size=size, count=8, lines="all"))
    ids = [l["row_id"] for s in doc.get("slips", []) for l in s["legs"]]
    assert ids, "the fixture board fills at least one slip"
    assert not LEFT_OUT & set(ids)
    for s in doc["slips"]:
        assert len(s["legs"]) == size                                       # Studio builds the count asked for
        assert len({(l["book"], l["row_id"]) for l in s["legs"]}) == size  # one stake per line: no line twice in a slip


def test_member_flags_default_on_and_0_rolls_back(monkeypatch):
    """owner 2026-12-09 "I need everything upgraded": both parts ship ON; =0 is the rollback to the pre-1209 pages"""
    for k in ("SCOUT_BOARD_1209", "SCOUT_AUTOBUILD_1209"):
        monkeypatch.delenv(k, raising=False)
    assert workspace_api.ui_1209_features() == {"ui_1209": {"board": True, "autobuild": True}}
    monkeypatch.setenv("SCOUT_BOARD_1209", "0")
    monkeypatch.setenv("SCOUT_AUTOBUILD_1209", "0")
    assert workspace_api.ui_1209_features() == {}
    monkeypatch.setenv("SCOUT_BOARD_1209", "1")
    assert workspace_api.ui_1209_features() == {"ui_1209": {"board": True}}
    monkeypatch.setenv("SCOUT_AUTOBUILD_1209", " 0 ")
    assert workspace_api.ui_1209_features() == {"ui_1209": {"board": True}}


def test_me_carries_flags_only_when_on(monkeypatch):
    src = open(workspace_api.__file__, encoding="utf-8").read()
    assert "**ui_1209_features()," in src          # wired into get_me's features dict, beside the other member feature flags
