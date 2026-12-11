"""ns-base-3 (forecast.population_rows reads live + archived source segments): with nothing archived it is numerically
identical to ns-base-2, and with segments it is identical to the unarchived store. ns-base-2 receipts are not relabelled.

The golden file sports/tests/fixtures/ns_base2_golden_1211.json was written by ns-base-2 (forecast.py at artifact
1c9dae34..., before this change) with write_golden() below, on the deterministic store of source_archive_fixtures.
"""
import hashlib
import json
import shutil
from datetime import timedelta
from pathlib import Path

import pytest

from gradecore import new_sports_protocol as proto
from sports.new_sports import forecast as fc, source_archive as sa
from sports.tests import source_archive_fixtures as fx

GOLDEN = Path(__file__).parent / "fixtures" / "ns_base2_golden_1211.json"
VERSIONED = ("version", "artifact_sha256", "inputs_hash")       # differ by construction between model versions
PLAYERS = ("big", "q0", "q3", "q7", "q19", "q21", "q24")
STATS = ("points", "rebounds", "pra", "threes")


def ident(pid, at, start):
    s = fx.SPORT
    return {"resolved": True, "sport": s, "event_id": f"{s}:espn:next", "player_id": f"{s}:espn:{pid}",
            "source_start": start, "checked_at": at, "source": "espn",
            "proof": {"provider_event_id": f"{s}:prizepicks:g", "provider_player_id": f"{s}:prizepicks:p",
                      "event_observed_at": at, "player_observed_at": at}}


def offer(stat, line, at, start):
    s = fx.SPORT
    return {"sport": s, "platform": "prizepicks", "offer_id": f"x-{stat}", "event_id": f"{s}:prizepicks:g",
            "player_id": f"{s}:prizepicks:p", "stat": stat, "scope": "full_game", "line": line, "start": start,
            "sides": {"over": {}, "under": {}}, "observed_at": at, "variant": "standard", "revision": "r1"}


def cases(root, instants=None):
    """-> {case: output} with the versioned fields removed. Forecasts at now-1h (live) and at two past instants (the
    population reaches archived rows there), plus raw population_rows in both modes."""
    out = {}
    path = Path(root) / fx.SPORT / "history.db"
    for at_dt in instants or (fx.NOW - timedelta(hours=1), fx.NOW - timedelta(days=500), fx.NOW - timedelta(days=800)):
        at, start = fx.iso(at_dt), fx.iso(at_dt + timedelta(days=1))
        fc._POP_CACHE.clear()
        for mode in fc.MODES:
            pop = fc.population_rows(path, fx.SPORT, at, mode=mode)
            out[f"population|{mode}|{at}"] = pop
        for pid in PLAYERS:
            for stat in STATS:
                for mode in fc.MODES:
                    r = fc.forecast_from_history(root, offer(stat, 14.5 if stat != "threes" else 1.5, at, start),
                                                 ident(pid, at, start), forecast_at=at, mode=mode)
                    out[f"forecast|{pid}|{stat}|{mode}|{at}"] = {k: v for k, v in r.items() if k not in VERSIONED}
    # sha256 of each case's canonical JSON (every row, input, prior and probability), plus status / row count to read
    return {k: {"sha256": hashlib.sha256(json.dumps(v, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
                "status": v.get("status") if isinstance(v, dict) else None,
                "rows": len(v) if isinstance(v, list) else None,
                "p_over": (v.get("outcome_probs") or {}).get("over") if isinstance(v, dict) else None}
            for k, v in out.items()}


def make_root(tmp):
    root = Path(tmp) / "root"
    fx.build_history(root / fx.SPORT / "history.db")
    return root


def write_golden(tmp):
    """Run ONCE on ns-base-2 to create the golden file (kept for the record; the test never rewrites it)."""
    GOLDEN.parent.mkdir(parents=True, exist_ok=True)
    data = {"model": {"version": fc.VERSION, "artifact_sha256": fc.ARTIFACT_SHA256}, "cases": cases(make_root(tmp))}
    GOLDEN.write_text(json.dumps(data, sort_keys=True, separators=(",", ":")), encoding="utf-8")


@pytest.fixture(scope="module")
def root(tmp_path_factory):
    return make_root(tmp_path_factory.mktemp("ns3"))


def test_golden_is_ns_base_2():
    g = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert g["model"] == {"version": "ns-base-2",
                          "artifact_sha256": "1c9dae34475bab456447676e98306827c0a744f1e6c689394be926c3e8f9dbe8"}
    oks = [v for k, v in g["cases"].items() if k.startswith("forecast|") and v["status"] == "ok"]
    assert all(c["rows"] > 900 for k, c in g["cases"].items() if k.startswith("population|"))
    assert len(oks) >= 60                                              # the comparison covers real forecasts


def test_ns_base_3_is_numerically_identical_to_ns_base_2_when_nothing_is_archived(root):
    assert fc.VERSION == "ns-base-3" and fc.ARTIFACT_SHA256 != proto.SUPERSEDED_ARTIFACT_SHA256
    assert sa.segments(root / fx.SPORT) == []
    assert cases(root) == json.loads(GOLDEN.read_text(encoding="utf-8"))["cases"]


def test_ns_base_3_is_identical_after_archiving(root, tmp_path):
    arch = tmp_path / "arch"
    shutil.copytree(root, arch)
    d = arch / fx.SPORT
    n = 0
    while sa.rotate(d, "history", now=fx.NOW, max_rows=700, archive_imported=True)["status"] == "archived":
        n += 1
    assert n >= 3 and sa.verify(d) == []
    assert cases(arch) == json.loads(GOLDEN.read_text(encoding="utf-8"))["cases"]


def test_receipts_and_registration():
    assert proto.MODEL_VERSION == fc.VERSION and proto.MODEL_ARTIFACT_SHA256 == fc.ARTIFACT_SHA256
    assert proto.PROTOCOL == "NS-REL-3"
    old = {"version": "ns-base-2", "artifact_sha256": proto.SUPERSEDED_ARTIFACT_SHA256, "availability_mode": "observed",
           "evidence": "prospective", "shadow": {"clock": "wall"}, "forecast_at": "2026-12-31T00:00:00+00:00",
           "captured_at": "2026-12-31T00:00:00+00:00", "start_at": "2027-01-02T00:00:00+00:00",
           "quote_known_at": "2026-12-31T00:00:00+00:00", "quote": {"fresh": True, "sides": {"over": {}}}}
    _, counts = proto.select_captures([old])
    assert counts.get("other_model") == 1 and counts["selected"] == 0           # ns-base-2 receipts never relabelled
    with pytest.raises(ValueError):                                             # capture refuses another version
        fc.capture(Path("unused.db"), {**old, "status": "ok"}, captured_at=old["captured_at"])
