"""Evidence for missing-period photos can never purchase a series or a projection."""
import hashlib
import json
import time

import pytest
from sports.tests.test_listing_continuity_1213 import base, line, run, send, NOW, PP, UD  # noqa: F401
from sports import listed_research as lr


def token(app, r):
    data = ["nba", app, *r[:9], r[10]]
    return hashlib.sha256(json.dumps(data, separators=(",", ":")).encode()).hexdigest()[:24]


@pytest.mark.parametrize("app", [PP, UD])
def test_missing_period_preserves_identity_only_for_matching_provider(base, app):
    root, _ = base
    row = line("points", "q1")
    send(root, app, NOW, [row])
    doc = run(root, NOW)["research"]
    assert doc.get("series") == {}
    assert doc["photo_ids"] == {token(app, row): "77"}
    assert "private-" not in json.dumps(doc["photo_ids"])
    assert token(UD if app == PP else PP, row) not in doc["photo_ids"]


def test_bound_or_unresolved_rows_never_create_a_photo_alias(base):
    root, _ = base
    unknown = line("points", "q1")
    unknown[4] = "Another player"
    send(root, PP, NOW, [line("points"), unknown])
    doc = run(root, NOW)["research"]
    assert len(doc["series"]) == 1 and "photo_ids" not in doc


@pytest.mark.parametrize("condition", ["deadline", "switch", "bytes", "malformed", "duo", "no-role"])
def test_optional_labels_never_replace_market_data(condition, monkeypatch):
    r = line("points", "q1")
    sources = {PP:[r]}
    end = time.monotonic() + 30
    original = b'{"series":{"elsewhere":[1]}}'
    if condition == "deadline":
        end = 0
    if condition == "switch":
        monkeypatch.setenv("SCOUT_PERIOD_PORTRAITS", "0")
    if condition == "bytes":
        monkeypatch.setattr(lr, "WIRE_LIMIT", len(original) + 1)
    if condition == "duo":
        r[14] = 1
    if condition == "no-role":
        r[7] = ""
    if condition == "malformed":
        sources = {UD:[None]}
    assert lr._photo_links(original, "nba", sources, {lr.binding("nba", r):"77"}, {}, end) is original
