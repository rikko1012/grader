"""checker 6: what slip-explain and the Ask answers' `read` say of a row, against the board's row, for every row the fixtures have"""
import json, urllib.request
import pytest, whop_auth
from tests.live5_harness import Sport, env, world  # noqa
from tests.test_expansion_main_board import expansion  # noqa


def post(w, path, body):
    q = urllib.request.Request(f"{w.url}/api/upgrade/{path}", data=json.dumps(body).encode(), headers={"Cookie": f"{whop_auth.COOKIE}=good-c6", "Content-Type": "application/json", "Origin": w.url})
    try:
        with urllib.request.urlopen(q, timeout=20) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:200]


def printed(r):
    s = r["scout"]
    d = s.get("shown")
    if d and d.get("basis") == "excl_push" and d.get("p_push") is not None:
        return d["p_side"]
    return s["p_" + s["side"]] if s["side"] else None


@pytest.mark.parametrize("sport", ["cs2", "nba", "nfl", "lol", "soccer", "tennis", "dota"])
def test_same(world, expansion, sport, monkeypatch, capfd):
    monkeypatch.setenv("SCOUT_WB_SLIP_CHECK", "1"); monkeypatch.setenv("SCOUT_GENIE", "1"); monkeypatch.setenv("SCOUT_WB_GENIE_SLIP", "1"); monkeypatch.setenv("SCOUT_GENIE_DAILY", "500")
    import workspace_genie, distinct_api
    monkeypatch.setattr(workspace_genie, "PER_MIN", 99999)
    monkeypatch.setattr(distinct_api, "_limited", lambda *a, **k: False)
    if sport == "dota":
        from tests.test_dota_grades_on_browser import _board
        expansion = _board(monkeypatch)
        world.again = lambda: __import__("server")._RESULTS.clear()
    sp = Sport(world, sport, expansion)
    sp.put("A"); sp.settle("A", None)
    rows = sp.all()
    odd, bad, gb, n = [], [], [], 0
    for a, r in enumerate(rows):
        mate = rows[(a + 1) % len(rows)]
        legs = [{"id": f"l{i}", "sport": sport, "book": x["offer"]["platform"], "row_id": x["offer"]["offer_id"], "rev": x["offer"]["revision"], "read_rev": x["scout"]["read_rev"], "side": x["scout"]["side"] or "over", "line": x["offer"]["line"], "event_id": x["event"]["id"],
                 "player": x["player"]["name"], "player_key": x["player"]["key"], "stat": x["market"]["stat"], "period": x["market"]["period"], "stat_label": x["market"]["stat_label"]} for i, x in enumerate((r, mate))]
        st, d = post(world, "slip-explain", {"legs": legs})
        if st != 200:
            bad.append([r["key"], st, str(d)[:100]])
        else:
            f, n = d["legs"][0], n + 1
            p = printed(r)
            if f["line_now"] is not None and (f["line_now"] != r["offer"]["line"] or (f["grader_side"] or None) != r["scout"]["side"] or (f["chance"] is not None and p is not None and abs(f["chance"] - p) > 6e-4)):
                odd.append([r["key"], f["line_now"], f["grader_side"], f["chance"], r["scout"]["side"], p, (r["scout"].get("hold") or {}).get("short"), r["market"]["line_type"]])
        st, d = post(world, "genie", {"sport": sport, "book": r["offer"]["platform"], "id": r["offer"]["offer_id"], "revision": r["offer"]["revision"], "side": r["scout"]["side"] or "over", "question": "What is the chance?"})
        if st != 200:
            gb.append([r["key"], st, str(d)[:80]])
        else:
            s = d["read"]["scout"]
            diff = [k for k in ("side", "p_side", "p_over", "p_under", "p_push", "projection", "range80", "shown", "chance_withheld", "letter_held", "hold", "offer_fact", "grade", "units", "stake_reason") if s.get(k) != r["scout"].get(k)]
            if diff or d["read"]["offer"]["line"] != r["offer"]["line"]:
                gb.append([r["key"], diff, [[s.get(k), r["scout"].get(k)] for k in diff][:4]])
    with capfd.disabled():
        print("\nC6|" + json.dumps(["SAME", sport, len(rows), n, "odd", odd[:8], len(odd), "bad", bad[:4], len(bad), "genie", gb[:6], len(gb)]), flush=True)
