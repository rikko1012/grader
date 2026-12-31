"""The worker publishes separate clocks for original and quote-only rows."""
from sports.new_sports import current_quotes, member
from sports.tests.test_nhl_position_1227 import NOW, UD, build, fixture


def test_worker_publication_and_quote_only_have_distinct_clocks(tmp_path, monkeypatch):
    fixture(tmp_path, monkeypatch, book="C", official="C")
    raw = build(tmp_path, on="0")
    monkeypatch.setattr(member, "_load_snapshot", lambda *args: raw)
    monkeypatch.setattr(current_quotes, "_CACHE", {})
    first = current_quotes.current(tmp_path, "nhl", {member.SNAPSHOT_ENV: "1"}, now=NOW)
    assert first is raw and "analysis_at" not in first
    witness, target = first["rows"][:2]
    assert witness["join"]["evaluated_at"] == target["quote"]["evaluated_at"] == first["built_at"]
    only = current_quotes._combine("nhl", None, None, {UD: (NOW, {})}, NOW)
    assert "analysis_at" in only and only["analysis_at"] is None
