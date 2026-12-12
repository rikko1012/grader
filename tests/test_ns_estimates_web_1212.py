"""ns-estimates-1212 web side: the member board shows every current new-sport line (live CBB 2,168 lines read exactly 2,000 on
da8ba3ca: the sports snapshot AND workspace_newsports both cut at 2,000). Real member.py over a tmp root, real HTTP (the
test_workspace_newsports_1211 harness). Fails on da8ba3ca."""
from datetime import timedelta

from tests.test_workspace_all_sports import env  # noqa: F401  (fixture)
from tests.test_workspace_newsports_1211 import _job, ns, offer, recs  # noqa: F401  (ns is the fixture)
from tests.test_audit_board_data_load700 import big_queue  # noqa: F401  (fixture)
import workspace_newsports as wn


def test_board_shows_every_current_cbb_line_past_2000(ns, monkeypatch):
    offers = [offer("cbb", oid=f"c{i}", line=10.5 + i % 9, player=f"Player {i}") for i in range(2168)]
    out = _job(ns, monkeypatch, "cbb", offers, [(offers[0], 0.6)])
    assert out["sports"]["cbb"]["rows"] == 2168
    rows = recs(ns, "cbb")
    assert len(rows) == 2168 and wn._SNAP["cbb"]["rows"] == 2168
    shown = sum(1 for r in rows.values() if r["scout"]["p_side"] is not None)
    assert shown == 1                                                        # one estimate; every other line is "No forecast"


def test_700_members_read_a_fully_joined_cbb_board_with_one_sports_read(big_queue, ns, monkeypatch):
    """The enlarged bound under the owner's load rule: 2,168 CBB lines, EVERY one with an estimate (20-game inputs, the
    largest rows; ~10 MB snapshot, over the old 8 MiB bound). 700 members open the board at once: all 200 with all 2,168
    lines, the sports service read once (the web's 20 s single flight), the member snapshot encoded once."""
    import json as _json
    import time as _time
    from concurrent.futures import ThreadPoolExecutor
    import whop_auth
    from sports.new_sports import forecast as fc, member
    from sports.tests import test_new_sports_member_1211 as S
    from tests.test_audit_board_data_load700 import _get

    offers = [offer("cbb", oid=f"c{i}", line=10.5 + i % 9, player=f"Player {i}") for i in range(2168)]
    S.offers_file(ns.root, "cbb", offers)
    con = fc._connect(ns.root / fc.DB_NAME)
    with con:
        for o in offers:
            r = S.receipt(o, p_over=0.62, inputs_hash="h-" + o["offer_id"])
            r["inputs"] = [dict(r["inputs"][0], event_id=f"cbb:espn:H{i}-{o['offer_id']}", value=10 + i) for i in range(20)]
            con.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        ("nsf-" + o["offer_id"][1:].zfill(32), r["version"], r["sport"], r["platform"], r["offer_id"], r["event_id"],
                         r["player_id"], r["market"], r["period"], r["line"], r["forecast_at"], r["start_at"], r["inputs_hash"],
                         r["status"], _json.dumps(r, sort_keys=True)))
    con.close()
    monkeypatch.setenv(member.SNAPSHOT_ENV, "1")
    out = member.run(ns.root, sports=["cbb"])
    assert out["sports"]["cbb"]["status"] == "ok" and out["sports"]["cbb"]["rows"] == 2168, out
    size = (ns.root / "cbb" / member.SNAPSHOT_NAME).stat().st_size
    assert 8 * 1024 * 1024 < size <= member.MAX_BYTES                          # the old bound would have clipped this board
    monkeypatch.setenv(wn.switch_name("cbb"), "1")
    ns.ns["calls"].clear()
    builds = []
    real = member.board
    monkeypatch.setattr(member, "board", lambda root, sport: builds.append(sport) or real(root, sport))

    t0 = _time.monotonic()
    with ThreadPoolExecutor(max_workers=700) as ex:
        res = list(ex.map(lambda i: _get(ns.port, "board?sport=cbb", f"{whop_auth.COOKIE}=good-m{i}"), range(700)))
    took = _time.monotonic() - t0
    assert [s for s, _ in res].count(200) == 700
    assert all(len(b["records"]) == 2168 for _, b in res)
    assert all(sum(1 for r in b["records"] if r["scout"]["p_side"] is not None) == 2168 for _, b in res[:5])
    reads = [c for c in ns.ns["calls"] if c[0].endswith("/board")]
    body = len(_json.dumps(res[0][1]).encode())
    print(f"\n700 members: {took:.1f} s, snapshot {size / 1048576:.1f} MiB, member response {body / 1048576:.1f} MiB, "
          f"sports reads {len(reads)}, member.board builds {len(builds)}")
    windows = int(took // wn.SNAP_TTL) + 1                                   # one shared read per sport per SNAP_TTL window
    assert 1 <= len(reads) <= windows and len(builds) == len(reads), (len(reads), len(builds), took)
