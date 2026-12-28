from pathlib import Path
import json
import subprocess
import sys

import pytest

from scripts import astra_pregame as cli
from sports.tests.test_astra_phase4_receipts_1228 import receipt

ROOT = Path(__file__).resolve().parents[2]


def fixture(team):
    return json.loads((Path(__file__).parent / "fixtures" / f"phase4_{team}_1228.json").read_text())


def invoke(tmp_path, raw, capsys, expected):
    data = tmp_path / "request.json"
    data.write_bytes(raw if isinstance(raw, bytes) else json.dumps(raw).encode())
    assert cli.main([str(data)]) == expected
    body = json.loads(capsys.readouterr().out)
    assert body["available"] is (expected == 0)
    return body


def test_edge_comparison_and_post_event_key(tmp_path, capsys, receipt):
    request = {"kind":"edge","context":receipt}
    out = invoke(tmp_path, request, capsys, 0)
    assert out["comparison"] and not out["stake_allowed"]
    request["context"]["forecast"]["actual_stat"] = 44
    assert "comparison" not in invoke(tmp_path, request, capsys, 2)


def test_archived_joint_study_and_switch(tmp_path, capsys, monkeypatch):
    data = fixture("bkn")
    data.pop("component_means")
    data["legs"] = data.pop("targets")
    request = dict(kind="slip", context=data)
    monkeypatch.delenv("SPORTS_CORRELATION_ENGINE", raising=False)
    assert invoke(tmp_path, request, capsys, 1)["reason"] == "disabled"
    monkeypatch.setenv("SPORTS_CORRELATION_ENGINE", "1")
    out = invoke(tmp_path, request, capsys, 0)
    assert out["n_games"] == 11
    assert out["p_correlated"] == pytest.approx(.30972726)
    assert out["p_independent"] == pytest.approx(.26491890)
    assert not out["autobuild_eligible"]


def test_archived_player_projections_from_stdin(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_UNIVERSAL_PROJECTOR", "1")
    data = fixture("car")
    targets = data.pop("targets")
    for target in targets:
        rows = [g for g in data["observations"] if any(p["player_id"] == target["player_id"]
                 for p in g["players"])]
        request = dict(kind="projection",context=dict(data, target=target, observations=rows))
        cp = subprocess.run([sys.executable, "-B", str(ROOT / "scripts" / "astra_pregame.py"), "-"],
                            cwd=tmp_path, input=json.dumps(request).encode(), capture_output=True, timeout=20)
        assert cp.returncode == 0, (cp.stderr,cp.stdout)
        body = json.loads(cp.stdout)
        assert body["projected"] and not body["stake_allowed"] and body["point"]["n"] >= 3


@pytest.mark.parametrize("raw", [b'{"kind":"slip","kind":"edge","context":{}}', b'{"kind":NaN}',
    b'{"kind":1e900}', pytest.param(b" "*1_048_577, id="oversize"), b"[]", b"{", b"\xff", b'{"kind":"slip","context":{"token":"sensitive"}}'])
def test_rejects_bad_requests_without_echoing_them(tmp_path, capsys, raw):
    assert invoke(tmp_path, raw, capsys, 2) == {"available":False, "reason":"invalid_or_unreadable_pregame_record"}
