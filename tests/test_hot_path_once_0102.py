"""Work the site did over and over for the same result (Jan 2, 2027). Made-up names. No network."""
import json

import img_index
import major_portraits


def rec(n, team, event="e1", sport="nba", **more):
    return {"sport": sport, "player": {"id": f"{sport}:player:espn:{n}", "name": f"Player {n}", "team": team, "team_abbr": team,
                                       "role": "G", **more}, "event": {"id": event}, "offer": {"line": n}}


def listed(recs):
    return img_index._snapshot_records({"body": json.dumps({"records": recs}).encode()})[1]


def test_each_player_once_and_the_last_line_still_decides():
    recs = [rec(1, "AAA"), rec(2, "CCC"), rec(1, "BBB"), rec(1, "AAA"), rec(2, "CCC"), rec(1, "AAA")]
    out = listed(recs)
    assert [(r["player"]["id"][-1], r["player"]["team"]) for r in out] == [("1", "BBB"), ("2", "CCC"), ("1", "AAA")]
    last = lambda rows: {r["player"]["id"]: r["player"]["team"] for r in rows}
    assert last(out) == last(recs)
    assert set(map(major_portraits.row, out)) == set(map(major_portraits.row, recs))


def test_the_picture_list_is_the_same_as_from_every_line(monkeypatch):
    monkeypatch.setattr(img_index.ic, "register", lambda *a, **k: None)
    monkeypatch.setattr(img_index.ic, "ready", lambda key: ("v1",))
    monkeypatch.setattr(img_index.ic, "url_path", lambda key, v: "/img/" + "/".join(map(str, key)) + "?" + v)
    for sport in ("nba", "nfl"):
        recs = [rec(i % 7, "ABC"[i % 3] * 3, f"e{i % 4}", sport) for i in range(200)]
        snap = {"images": {}}
        assert img_index._picture_list(sport, img_index._once_each(recs), snap) == img_index._picture_list(sport, recs, snap)


def test_anything_the_short_form_cannot_say_is_read_line_by_line():
    odd = [rec(1, "AAA"), rec(2, "BBB", team_abbr=5)]
    assert listed(odd) == odd
    other = [rec(1, "AAA", sport="tennis"), rec(1, "AAA", sport="tennis")]
    assert listed(other) == other and listed([]) == []


def test_the_warm_up_asks_for_names_only(monkeypatch):
    import server
    asked = []
    monkeypatch.setattr(server, "_WARM", {"nickone": 3.0, "hltvp-7998": 2.0, "nicktwo": 1.0})
    monkeypatch.setattr(server, "WARM_START", {"done": 0, "total": 0, "finished": False})
    monkeypatch.setattr(server.cs2_scout, "grade", lambda k, *a, **kw: asked.append(k) or {})
    server.warm_start()
    assert asked == ["nickone", "nicktwo"] and server.WARM_START == {"done": 2, "total": 2, "finished": True}
