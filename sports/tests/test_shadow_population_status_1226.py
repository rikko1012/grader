"""The owner report can diagnose slow population loads without exposing the ledger."""
import json

from sports.new_sports.capture_health import MAX_BYTES, shadow_status


def test_last_complete_population_report_suppresses_private_fields(tmp_path):
    report = dict(now="2026-12-26T23:53:16Z", status="ok", prior_cache_mb=18.38473, population={
        "nhl": dict(loads=0, key_s=0.93415, load_s=0, cache="hit", priors_seeded=14,
                    priors_computed=2, stored=True, known_player="private"),
        "cfb": dict(cache="unknown_rows", changed_mid_run=True, cache_error="private/path"),
        "private": dict(key_s=99, loads=5),
    })
    (tmp_path / "shadow-runs.jsonl").write_text("x"*MAX_BYTES + "\n" + json.dumps(report) + "\n{")
    doc = shadow_status(tmp_path)
    assert doc["prior_cache_mb"] == 18.385
    assert doc["population"] == {
        "nhl": dict(loads=0, key_s=0.934, load_s=0, cache="hit", priors_seeded=14, priors_computed=2, stored=True),
        "cfb": dict(cache="unknown_rows", cache_failed=True, changed_mid_run=True)}
    assert "private" not in json.dumps(doc)


def test_untrusted_cache_metrics_cannot_escape_allowlist(tmp_path):
    report = dict(now="2026-12-26T23:53:16Z", status="ok", prior_cache_mb=1e30, population={
        "nhl": dict(loads=-10, key_s=True, load_s=float("nan"), cache="private",
                    priors_seeded=1e25, priors_computed="private", stored="private", changed_mid_run=1),
        "valorant": dict(cache=["private"], key_s=21.4),
        "cfb": "private",
    })
    file = tmp_path / "shadow-runs.jsonl"
    file.write_text(json.dumps(report) + "\n")
    doc = shadow_status(tmp_path)
    assert doc["population"] == {"valorant": {"key_s": 21.4}}
    assert "prior_cache_mb" not in doc and "private" not in json.dumps(doc)
    for data in [None, [], {}, "private"]:
        file.write_text(json.dumps(dict(report, population=data)) + "\n")
        assert "population" not in shadow_status(tmp_path)
