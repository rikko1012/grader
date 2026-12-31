"""One reviewed PP game-cache transition. All fixtures use synthetic NHL sources."""
from datetime import timedelta
import hashlib
import json
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import member_research, nhl_pp_facts as facts, nhl_pp_keep as keep, nhl_sources
from sports.tests.test_nhl_pp_facts_1227 import blocked, db, publish  # noqa: F401
from sports.tests.test_nhl_pp_keep_1227 import box_correction, fresh, logs, split_correction
from sports.tests.test_pp_nhl_period_research_1226 import NOW, attach, rows


# SHA-256 of the six concatenated LF git blobs, in the reader's order.
R15 = "078ef5c267e0d3560071368b9bb4dacc9c00ebbc13d10351173e54e10634ce8f"  # 7f1215c1a
R16 = "e4185c55284577b0794296aeaff5a1a9f876be90f890954020bf92590e87c268"  # b5be6f99d
SWITCH = "SPORTS_NHL_PP_KEEP_R15_1231"


def version(digest):
    return "keep-1-" + digest[:12]


def reader(mp, digest, platform="linux"):
    # Exercise the exact production pair on non-Linux and CRLF checkouts too.
    mp.setattr(keep, "sys", SimpleNamespace(platform=platform))
    mp.setattr(keep, "_READER", digest)
    mp.setattr(keep, "VERSION", version(digest))


def header(db):
    data = (db / facts.NAME).read_bytes()
    assert hashlib.sha256(data[32:]).digest() == data[:32]
    return json.loads(data[32:].splitlines()[0])[0]


@pytest.fixture
def transition(db, monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_PP_KEEP_1227", "1")
    monkeypatch.delenv(SWITCH, raising=False)
    reader(monkeypatch, R15)
    _, old = publish(db)
    assert header(db) == version(R15) and len(old) == 5 and all(logs(old))
    reader(monkeypatch, R16)
    return old


def test_exact_linux_upgrade_revalidates_then_writes_only_current_header(db, transition, monkeypatch):
    monkeypatch.setattr(nhl_sources.Window, "single", blocked)
    for seconds in (100, 200):
        if seconds == 200:
            monkeypatch.setenv(SWITCH, "0")  # ordinary R16 -> R16 still works
        doc, new = publish(db, seconds)
        assert doc["counts"]["nhl_pp_fact_hits"] == 5
        assert doc["counts"]["nhl_pp_1p_fact_hits"] == 4
        assert logs(new) == logs(transition) and header(db) == version(R16)
        assert all("forecast" not in row and "units" not in row for row in new)


@pytest.mark.parametrize("reason", ["off", "other", "reverse", "source", "other_linux", "same_short", "platform",
                                    "corrupt", "expired", "future"])
def test_other_headers_and_unusable_files_take_normal_cold_path(db, transition, monkeypatch, reason):
    delta = 100
    if reason == "off":
        monkeypatch.setenv(SWITCH, "0")
    elif reason == "other":
        monkeypatch.setenv(SWITCH, "yes")
    elif reason == "reverse":
        publish(db, 50)
        assert header(db) == version(R16)
        reader(monkeypatch, R15)
    elif reason == "source":
        reader(monkeypatch, "f" * 64)
        publish(db, 50)
        assert header(db) == version("f" * 64)
        reader(monkeypatch, R16)
    elif reason == "other_linux":
        reader(monkeypatch, "0" * 64)
    elif reason == "same_short":
        reader(monkeypatch, R16[:12] + "0" * 52)
    elif reason == "platform":
        reader(monkeypatch, R16, "win32")
    elif reason == "corrupt":
        path = db / facts.NAME
        path.write_bytes(b"0" * 32 + path.read_bytes()[32:])
    elif reason == "expired":
        delta = keep.LIFE
    elif reason == "future":
        delta = -5
    doc, new = publish(db, delta)
    assert not doc["counts"].get("nhl_pp_fact_hits")
    # At -5 the period rows themselves have not been observed yet.
    assert logs(new) == logs(fresh(db, delta, monkeypatch) if delta < 0 else transition)


@pytest.mark.parametrize("correct", [box_correction, split_correction])
def test_old_header_still_requires_current_source_marks(db, transition, monkeypatch, correct):
    correct(db)
    _, new = publish(db, 100)
    assert logs(new) == logs(fresh(db, 100, monkeypatch)) != logs(transition)


@pytest.mark.parametrize("change", ["revision", "team", "ambiguous"])
def test_old_header_does_not_replace_offer_or_player_binding(db, transition, change):
    _, players = member_research.discover.load()
    now = NOW + timedelta(seconds=100)
    offer = dict(transition[1]["offer"], observed_at=wire.iso(now.timestamp() - 1))
    if change == "revision":
        offer["revision"] = "b" * 64
    elif change == "team":
        players[0]["team_id"] = 2
    else:
        players.append(dict(players[0], id="nhl:nhl:92"))
    doc = attach(db, [offer], now=now)
    assert not doc["counts"].get("nhl_pp_fact_hits")
    if change != "revision":
        assert "research_log" not in rows(doc, now)[0]
