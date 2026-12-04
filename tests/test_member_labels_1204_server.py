"""ml-1204 (sports/member_labels.py) through the real esports server: the default leaves the /sports page and /api/upgrade/me answer
exactly as before; SPORTS_MEMBER_LABELS_1204=0 / SCOUT_MEMBER_LABELS_1204=0 adds only <html data-ml="0"> (kept through ua-1, the
upgrade and the v3 page transforms) and features.old_member_labels. Root tests never import sports/ (isolation). No network."""
import json
import re

import pytest

import workspace_api
from tests.test_upgrade_gate import ROOT, env, get  # noqa: F401  (env: the shared in-process server fixture)

FLAGS = ("SPORTS_MEMBER_LABELS_1204", "SCOUT_MEMBER_LABELS_1204")


def _clear(monkeypatch):
    for k in FLAGS:
        monkeypatch.delenv(k, raising=False)


def test_flag_rule_matches_the_sports_module(monkeypatch):
    _clear(monkeypatch)
    assert workspace_api._member_labels_on() is True
    for k in FLAGS:
        for v in ("0", "false", "off", "no"):
            monkeypatch.setenv(k, v)
            assert workspace_api._member_labels_on() is False
        monkeypatch.setenv(k, "1")
        assert workspace_api._member_labels_on() is True
        monkeypatch.delenv(k)
    src = (ROOT / "sports" / "member_labels.py").read_text(encoding="utf-8")
    assert 'FLAGS = ("SPORTS_MEMBER_LABELS_1204", "SCOUT_MEMBER_LABELS_1204")' in src and '_OFF = ("0", "false", "off", "no")' in src


@pytest.mark.parametrize("upgrade,v3", [("off", "0"), ("1", "0"), ("1", "1")])
def test_sports_page_default_unchanged_and_rollback_mark_survives_every_transform(env, monkeypatch, upgrade, v3):  # noqa: F811
    monkeypatch.setenv("SPORTS_UI", "1")
    monkeypatch.setenv("SCOUT_UPGRADE", upgrade)
    monkeypatch.setenv("SCOUT_UI_V3", v3)
    _clear(monkeypatch)
    st, on_body, _ = get(env.base, "/sports", "good-u1")
    assert st == 200 and b"data-ml" not in on_body
    for k in FLAGS:
        _clear(monkeypatch)
        monkeypatch.setenv(k, "0")
        st, off_body, _ = get(env.base, "/sports", "good-u1")
        assert st == 200
        html_tag = re.search(rb"<html[^>]*>", off_body).group(0)
        assert b'data-ml="0"' in html_tag, html_tag
        assert off_body.replace(b' data-ml="0"', b"", 1) == on_body          # the mark and nothing else
    _clear(monkeypatch)


def test_me_features_carry_the_rollback_key_only_when_off(env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_UPGRADE", "1")
    _clear(monkeypatch)
    on = json.loads(get(env.base, "/api/upgrade/me", "good-u1")[1])["features"]
    assert "old_member_labels" not in on                                    # default: the /me answer as before
    monkeypatch.setenv("SCOUT_MEMBER_LABELS_1204", "0")
    workspace_api.reset()
    off = json.loads(get(env.base, "/api/upgrade/me", "good-u1")[1])["features"]
    assert off.get("old_member_labels") is True
    assert {k: v for k, v in off.items() if k != "old_member_labels"} == on
    _clear(monkeypatch)
    workspace_api.reset()
