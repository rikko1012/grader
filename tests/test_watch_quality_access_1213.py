"""Quality snapshots have a fixed source allow-list and owner-only read access."""

import json
from forecast_feedback import quality as q
from tests.test_audit13_site import get, site  # noqa: F401
import server


def test_watch_route(site, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(server, "ADMIN_TOKEN", "watch-test")
    monkeypatch.setattr(server, "LOL_CENTER", tmp_path)
    path = "/admin/grading-quality.json?sport="
    headers = {"X-Admin-Token": "watch-test"}
    assert get(path + "lol").code == 404
    assert get(path + "lol&token=watch-test").code == 404
    assert get(path + "nba", headers=headers).code == 400
    assert get(path + "lol", headers=headers).body() == {"state": "missing"}
    assert not list(tmp_path.glob("quality*"))
    assert q.write(tmp_path, "lol", lambda: iter([]))["state"] == "ready"
    doc = get(path + "lol", headers=headers).body()
    assert doc["source"] == "lol" and "watch-test" not in json.dumps(doc)
    assert get(path + "lol&page=-1", headers=headers).code == 400
    assert get(path + "lol&as_of=0", headers=headers).code == 409
    assert get(path + "../lol", headers=headers).code == 400


def test_date_pinning_and_incomplete_writer(tmp_path):
    def data():
        import time

        for i in range(100):
            yield dict(
                sport="lol",
                at=time.time() - 86400,
                event="m",
                market=str(i),
                version="L",
                provider="underdog",
                scope="12",
                variant="standard",
                record="row",
                result="win",
                p=0.6,
                side="under",
                grade="B",
            )

    assert q.write(tmp_path, "lol", data)["state"] == "ready"
    d = q.read(tmp_path, "lol")
    d2 = q.read(tmp_path, "lol", page=str(d["next_page"]), as_of=str(d["as_of"]))
    assert d2["next_page"] is None
    assert len(set(r["market"] for r in d["groups"] + d2["groups"])) == 100
    assert q.response(tmp_path, "lol", {"page": "-5"})[0] == 400
    assert q.response(tmp_path, "lol", {"page": 1, "as_of": 0})[0] == 409


def test_no_dangling_traces(tmp_path, monkeypatch):
    q.after_traces(tmp_path, "dota")
    assert list(tmp_path.iterdir()) == []
    monkeypatch.setenv("SCOUT_QUALITY_1213", "0")
    (tmp_path / "residual-v1.db").touch()
    q.after_traces(tmp_path, "dota")
    assert not list(tmp_path.glob("quality*"))
