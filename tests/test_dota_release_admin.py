"""DOTA-REL-1 progress lives in owner tools only: /admin/diagnostics.json reads the saved summary file (never evaluates on
a request) and diagnostics.html draws it. No member page or member script mentions it."""
import json
from pathlib import Path

import server

ROOT = Path(__file__).resolve().parents[1]


def test_status_reads_the_saved_summary_only(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "DOTA_RELEASE_DIR", tmp_path)
    server._DOTA_RELEASE.update(key=None, doc=None)
    assert server.dota_release_status()["state"] == "not_run"
    (tmp_path / "latest.json").write_text(json.dumps({"protocol": "DOTA-REL-1", "verdict": "not_evaluable_yet",
                                                      "coverage": {"props_seen_30min_before_start": 10}}), encoding="utf-8")
    st = server.dota_release_status()
    assert st["state"] == "ok" and st["verdict"] == "not_evaluable_yet" and st["coverage"]["props_seen_30min_before_start"] == 10
    (tmp_path / "latest.json").write_text("{broken", encoding="utf-8")
    assert server.dota_release_status()["state"] == "unreadable"


def test_status_never_runs_the_evaluation():
    src = Path(server.__file__).read_text(encoding="utf-8")
    start = src.index("def dota_release_status")
    body = src[start:src.index("\ndef ", start + 10)]
    assert "dota_release." not in body.replace("dota_release_status", "") and "gradecore" not in body


def test_diagnostics_page_draws_progress_and_member_pages_do_not():
    html = (ROOT / "web" / "diagnostics.html").read_text(encoding="utf-8")
    assert "drawDota" in html and "dota_release" in html and 'id="dotarelease"' in html
    for p in list((ROOT / "web").rglob("*.js")) + [x for x in (ROOT / "web").rglob("*.html") if x.name != "diagnostics.html"]:
        text = p.read_text(encoding="utf-8", errors="ignore")
        assert "dota_release" not in text and "DOTA-REL-1" not in text, p.name


def test_health_payload_does_not_carry_it():
    src = Path(server.__file__).read_text(encoding="utf-8")
    start = src.index("def _health_diagnostics")
    body = src[start:src.index("\ndef ", start + 10)]
    assert "dota_release" not in body


def test_estimate_loader_status_is_in_owner_tools_only(monkeypatch):
    """The identity-conflict count (an estimate withheld because the card's DLTV player differs) reaches /admin/diagnostics.json;
    memory only; off with the SHOW flag."""
    import dota_estimates as est
    monkeypatch.delenv("SCOUT_DOTA_FORECAST_SHOW", raising=False)
    assert server.dota_estimates_status() is None
    monkeypatch.setenv("SCOUT_DOTA_FORECAST_SHOW", "1")
    est.reset()
    est.count_conflict()
    st = server.dota_estimates_status()
    assert st["identity_conflicts"] == 1 and "stats" in st
    est.reset()
    src = Path(server.__file__).read_text(encoding="utf-8")
    assert "dota_estimates=dota_estimates_status()" in src
    start = src.index("def _health_diagnostics")
    assert "dota_estimates" not in src[start:src.index("\ndef ", start + 10)]
