"""Compact panel for PG-05C must never reconstruct historical model inputs."""

import json
import hashlib

from sports import expansion_forecasts as store, expansion_settle as es
from sports.tests.test_expansion_settle import _seed, _f, _rv, _auth, _get, svc, env  # noqa: F401

URL = "/api/sports/admin/expansion/results?sport=tennis&paired=1"


def test_owner_only_exact_saved_context_no_current_data(svc, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    a = _f("a", 0.56, "over", "B", prop=("e1", "p1"))
    a.update(
        sport="tennis",
        scope="full_game",
        projection=4.28,
        offer_revision="orig",
        inputs=[{"private": "x" * 34000}],
        context_used={"best_of": 3, "unrequested": "y" * 10000},
        p_over=0.56,
        p_under=0.44,
        identity={"player_id": "p1", "event_id": "e1", "competition": "eng.1", "unused": "not exported"},
    )
    _seed("tennis", [("a", "ka", a, [_rv(1), _rv(4)])])
    assert _get(svc, URL)[0] == 401
    assert _get(svc, URL, _auth())[0] == 403
    code, doc, _ = _get(svc, URL, _auth("admin"))
    assert code == 200 and doc["through"] == "1-2" and not doc["next"]
    assert doc["version"] == "expansion-pairs-1"
    row = doc["rows"][0]
    assert row["projection"] == 4.28 and row["p_under"] == 0.44
    assert row["player_id"] == "p1" and row["id"] == "a" and row["offer_revision"] == "orig"
    assert row["best_of"] == 3 and row["surface"] is None
    assert row["review_id"] == "a-r1" and row["outcome"] == "over" and row["actual"] == 4
    assert row["payload_sha256"] == hashlib.sha256(json.dumps(a).encode()).hexdigest()
    assert row["identity_ok"] and "inputs" not in row and "context_used" not in row
    assert len(json.dumps(doc)) < 3200
    basic = es.export("tennis")
    assert "through" not in basic and "player_id" not in basic["rows"][0]
    assert "projection" not in basic["rows"][0]
    for p in (
        "&evidence=1",
        "&through=-1-5",
        "&through=1-3",
        "&through=0-0&after=4",
        "&through=9" * 4,
        "&through=1-x",
        "&through=" + "2" * 70 + "-1",
    ):
        assert _get(svc, URL + p, _auth("admin"))[0] == 400
    assert _get(svc, URL[:-1] + "yes", _auth("admin"))[0] == 400


def test_page_is_bounded_original_watermarks_preserve_old_review(monkeypatch, tmp_path):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    fixtures = [(str(i), str(i), _f(str(i), 0.7, "under", "A"), [_rv(4)]) for i in range(403)]
    _seed("soccer", fixtures)
    first = es.export("soccer", paired=True)
    assert len(first["rows"]) == 400 and first["through"] == "403-403"
    assert not first["rows"][0]["identity_ok"] and first["rows"][0]["projection"] is None
    _seed("soccer", [("later", "k", _f("later", 0.53, "over", "B"), [])])
    with store.connect("soccer") as c:
        c.execute(
            "INSERT INTO reviews VALUES (?,?,?,?)", ("new", "401", "2026-11-24T00:00:00Z", json.dumps(_rv(1)))
        )
        c.commit()
    rest = es.export("soccer", after=first["next"], paired=True, through=first["through"])
    assert [r["id"] for r in first["rows"] + rest["rows"]] == [f[0] for f in fixtures]
    assert rest["rows"][1]["actual"] == 4 and rest["next"] is None
    updated = es.export("soccer", after=first["next"], paired=True)
    assert updated["rows"][1]["actual"] == 1 and updated["rows"][-1]["id"] == "later"
    assert updated["rows"][-1]["review_id"] is None and updated["through"] == "404-404"


def test_malformed_identity_and_archive_are_visible_exclusions(monkeypatch, tmp_path):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    f = _f("z", 0.54, "over", "B")
    f.update(archived="private/file", identity=["bad"], context_used={"best_of": ["invalid"]})
    _seed("soccer", [("z", "id", f, [])])
    row = es.export("soccer", paired=True)["rows"][0]
    assert row["archived"] is True and not row["identity_ok"]
    assert row["best_of"] is None and "private/file" not in str(row)


def test_no_database_cannot_silently_end_a_pinned_run(svc, monkeypatch):  # noqa: F811
    monkeypatch.setattr(es, "_reader", lambda sport: None)
    status, doc, _ = _get(svc, URL, _auth("admin"))
    assert status == 200 and doc["through"] == "0-0" and doc["rows"] == []
    for term in ("&through=2-1", "&through=bad", "&after=1"):
        assert _get(svc, URL + term, _auth("admin"))[0] == 400
