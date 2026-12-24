"""R1 2026-11-30, finding A (saved Auto-build batches looked current after their games had passed), server side, over real HTTP with
server.Handler on the fixture board (tests/workspace_fixture.py): every generated leg carries the start / lock time, event, stat and
period it was built with; the generate answer carries the server's build time and each sport's snapshot time; a saved batch may keep
them (old batches without them still save); Track still rechecks on the server and refuses a started leg. No grading change: the
chances, sides, ranks and payouts of the answer are untouched. No network, no production data."""
from datetime import datetime, timedelta, timezone

import workspace_api
from tests.test_slip_generate_api import gen, keys_on_board
from tests.test_workspace_api import env, fresh, get, idem, post, records  # noqa: F401  (env is the fixture)
from tests.workspace_fixture import iso, leg_of


def _t(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def test_generated_legs_carry_start_event_and_stat(env):
    board = keys_on_board(env)
    st, doc = gen(env)
    assert st == 200 and doc["slips"], doc
    for s in doc["slips"]:
        for l in s["legs"]:
            r = board[(l["book"], l["row_id"])]
            assert l["start"] and _t(l["start"]) == _t(r["event"]["lock_utc"] or r["event"]["start_utc"])     # the board's own lock / start
            assert l["event"] == str(r["event"]["id"]) and l["stat"] == r["market"]["stat"] and l["period"] == r["market"]["period"]


def test_generate_answer_carries_server_build_time_and_snapshot_identity(env):
    before = datetime.now(timezone.utc) - timedelta(seconds=2)
    st, doc = gen(env)
    assert st == 200
    built = _t(doc["built_at"])
    assert before <= built <= datetime.now(timezone.utc) + timedelta(seconds=2)
    snaps = doc["pool"]["snapshots"]
    assert set(snaps) == {"cs2"} and _t(snaps["cs2"]) <= built + timedelta(seconds=1)


def test_provenance_changes_no_chance_side_rank_or_payout(env, monkeypatch):
    """The added fields are display facts: the slips (legs, sides, chances, ranks, payouts) are byte-identical without them."""
    st, doc = gen(env, slips=4)
    keep = ("sport", "book", "row_id", "side", "line", "line_type", "player", "p", "rank", "rank_p", "research", "no_record")
    with_new = [[{k: l.get(k) for k in keep} for l in s["legs"]] + [s.get("all_hit"), s.get("payout"), s["why"]] for s in doc["slips"]]
    real = workspace_api._wire_slip

    def old_wire(s, srv, now):
        out = real(s, srv, now)
        for l in out["legs"]:
            for k in ("start", "event", "stat", "period"):
                l.pop(k)
        return out
    monkeypatch.setattr(workspace_api, "_wire_slip", old_wire)
    st2, doc2 = gen(env, slips=4, exclude="no-such-line")        # another shared-build key: this build runs the patched wire
    assert all("start" not in l for s in doc2["slips"] for l in s["legs"])
    without = [[{k: l.get(k) for k in keep} for l in s["legs"]] + [s.get("all_hit"), s.get("payout"), s["why"]] for s in doc2["slips"]]
    assert st == st2 == 200 and with_new == without


def _batch(fx, **extra):
    st, doc = gen(fx, slips=1)
    board = keys_on_board(fx)
    legs = []
    for l in doc["slips"][0]["legs"]:
        x = leg_of(board[(l["book"], l["row_id"])], l["side"])
        x.update(start_utc=l["start"], added_at=iso(datetime.now(timezone.utc)))
        legs.append(x)
    return dict({"version": 1, "generator": "sq-1", "created_at": iso(datetime.now(timezone.utc)), "options": {},
                 "slips": [{"id": "s1", "platform": "prizepicks", "entry_type": "power", "legs": legs}]}, **extra)


def _save(fx, studio):
    st, state = get(fx, "state")
    return post(fx, "state", {"rev": state["rev"], "studio": studio})


def test_saved_batch_keeps_server_time_snapshots_and_starts(env):
    st, doc = gen(env, slips=1)
    b = _batch(env, built_at=doc["built_at"], snapshots=doc["pool"]["snapshots"])
    assert _save(env, b)[0] == 200
    got = get(env, "state")[1]["studio"]
    assert got["built_at"] == doc["built_at"] and got["snapshots"] == doc["pool"]["snapshots"]
    assert all(l["start_utc"] for l in got["slips"][0]["legs"])


def test_saved_batch_without_new_fields_still_saves(env):
    b = _batch(env)
    for l in b["slips"][0]["legs"]:
        l.pop("start_utc")                       # legs saved before 2026-11-05 carried no start time
    b.pop("created_at")
    assert _save(env, b)[0] == 200
    assert get(env, "state")[1]["studio"]["slips"][0]["legs"][0]["id"] == b["slips"][0]["legs"][0]["id"]


def test_saved_batch_with_a_bad_time_is_refused(env):
    for bad in ({"built_at": "yesterday"}, {"built_at": 5}, {"snapshots": {"cs2": "soon"}}, {"snapshots": ["cs2"]}, {"created_at": "x" * 41}):
        st, doc = _save(env, _batch(env, **bad))
        assert st == 400 and doc["error"] == "bad studio batch", bad
    b = _batch(env)
    b["slips"][0]["legs"][0]["start_utc"] = "not a time"
    assert _save(env, b)[0] == 400


def test_track_still_rechecks_on_the_server_and_refuses_a_started_leg(env):
    """Revalidation before track: a saved slip whose game has started is refused by the server (409, code locked), whatever the page shows."""
    r = records(env)
    legs = [leg_of(r[("vargo", "underdog")]), leg_of(r[("orlo", "underdog")])]
    past = iso(datetime.now(timezone.utc) - timedelta(minutes=2))
    env.by("vargo").update(lock_at=past, start=past, match_start=past)
    fresh()
    st, doc = post(env, "track", {"idem": idem(), "entry_key": "underdog", "entry_type": "standard", "legs": legs})
    assert st == 409
    assert "locked" in [p["code"] for p in doc["legs"][legs[0]["id"]]["problems"]]


def test_a_full_batch_with_its_provenance_still_fits_the_state_limit(env):
    """12 slips x 6 picks with every field a generated batch now saves (built_at, snapshots, start times, pool counts) stays under the
    128 KB post_state limit, so a member's largest batch is never refused for size."""
    st, doc = gen(env, slips=1)
    one = _batch(env, built_at=doc["built_at"], snapshots={s: doc["built_at"] for s in ("cs2", "nba", "nfl", "lol", "soccer", "tennis")})
    leg = one["slips"][0]["legs"][0]
    leg.update(event_label="A very long event label " * 3, stat_label="Kills + assists (combined)", period_label="Maps 1-3",
               shown_label="Grader leans Over strongly", gen={"rank": 12, "record": "Over in the 55-60% band: 1,450-1,247 since Oct", "research": True,
                                                          "line_type": "standard"})
    slips = [{"id": f"s{i:02d}", "platform": "prizepicks", "entry_type": "power", "checked_at": doc["built_at"], "why": "Ranked first " * 6,
              "all_hit": 0.1234, "payout": {"multiple": 37.5, "entry_type": "power"}, "ev": None, "same_match": False,
              "legs": [dict(leg, id=f"{leg['id']}-{i}-{j}") for j in range(6)]} for i in range(12)]
    big = dict(one, slips=slips, note="", pool={"legs": 60, "matches": 30, "markets": [{"sport": "nba", "stat": f"s{k}", "label": "Points + rebounds",
                                                                                  "legs": 9} for k in range(24)],
                                               "excluded": {r: 999 for r in ("held", "grade", "side", "started", "feed", "chance", "research", "stake")},
                                               "unavailable": ["soccer", "tennis"]})
    n = len(__import__("json").dumps(big).encode())
    assert n < 128 * 1024, n
    assert _save(env, big)[0] == 200
