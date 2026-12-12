"""ns-base-3 (forecast.population_rows reads live + archived source segments): with nothing archived it is numerically
identical to ns-base-2, and with segments it is identical to the unarchived store. ns-base-2 receipts are not relabelled.

The golden file sports/tests/fixtures/ns_base2_golden_1211.json was written by ns-base-2 (forecast.py at artifact
1c9dae34..., before this change) with write_golden() below, on the deterministic store of source_archive_fixtures.
"""
import gzip
import hashlib
import json
import math
import shutil
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from gradecore import new_sports_protocol as proto
from sports.new_sports import forecast as fc, source_archive as sa
from sports.tests import source_archive_fixtures as fx

GOLDEN = Path(__file__).parent / "fixtures" / "ns_base2_golden_1211.json"
# The full ns-base-2 forecast outputs behind GOLDEN's checksums (made from main's forecast.py at ns-base-2, Windows).
# test_full_outputs_are_the_golden_checksums proves they hash to GOLDEN exactly. The cross-version comparison uses
# these values, because libm / BLAS round the last bit differently on Linux and Windows (CI 48892268644: 7 cases
# differed only at ~1e-16, e.g. p_over 0.669272800884353 vs 0.6692728008843533), so a byte checksum fails there.
FULL = Path(__file__).parent / "fixtures" / "ns_base2_forecasts_1211.json.gz"
REL = 1e-12                                     # floats must agree to 12 significant digits; everything else exactly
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


def _canon(v):
    return hashlib.sha256(json.dumps(v, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _same(a, b, path="", out=None):
    """-> list of paths where a and b differ: floats beyond REL (relative, abs floor 1e-15), anything else unequal.
    A 'pmf' is cut by forecast.trim where its running total reaches 1 - TAIL, so a last-bit difference can move the cut
    by one bin (CI 48896615682: 140 vs 141 bins). Such a pmf may differ by ONE trailing bin, worth at most TAIL."""
    out = [] if out is None else out
    if path.endswith(".pmf") and isinstance(a, list) and isinstance(b, list) and abs(len(a) - len(b)) == 1:
        longer = a if len(a) > len(b) else b
        if longer[-1] > fc.TAIL + 1e-12:
            out.append(f"{path}: extra trailing bin {longer[-1]!r} > TAIL")
        n = min(len(a), len(b))
        return _same(a[:n], b[:n], path + "[:n]", out)
    if isinstance(a, bool) or isinstance(b, bool) or not (isinstance(a, (int, float)) and isinstance(b, (int, float))):
        if type(a) is not type(b):
            out.append(f"{path}: type {type(a).__name__} != {type(b).__name__}")
        elif isinstance(a, dict):
            if set(a) != set(b):
                out.append(f"{path}: keys {sorted(set(a) ^ set(b))[:5]}")
            for k in set(a) & set(b):
                _same(a[k], b[k], f"{path}.{k}", out)
        elif isinstance(a, list):
            if len(a) != len(b):
                out.append(f"{path}: len {len(a)} != {len(b)}")
            for i, (x, y) in enumerate(zip(a, b)):
                _same(x, y, f"{path}[{i}]", out)
        elif a != b:
            out.append(f"{path}: {a!r} != {b!r}")
    elif isinstance(a, int) and isinstance(b, int):
        if a != b:
            out.append(f"{path}: {a} != {b}")
    elif not math.isclose(a, b, rel_tol=REL, abs_tol=1e-15):
        out.append(f"{path}: {a!r} != {b!r}")
    return out


def raw_cases(root, instants=None):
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
    return json.loads(json.dumps(out))                                  # the same JSON types the fixtures hold


def cases(root, instants=None):
    out = raw_cases(root, instants)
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


def full():
    with gzip.open(FULL, "rt", encoding="utf-8") as f:
        return json.load(f)


def test_full_outputs_are_the_golden_checksums():
    g, f = json.loads(GOLDEN.read_text(encoding="utf-8")), full()
    assert f["model"] == g["model"]
    fc_keys = {k for k in g["cases"] if k.startswith("forecast|")}
    assert set(f["forecasts"]) == fc_keys and len(fc_keys) == 168
    assert all(_canon(v) == g["cases"][k]["sha256"] for k, v in f["forecasts"].items())


def diffs_vs_ns_base_2(root):
    """Populations: exact checksum (stored rows, no arithmetic). Forecasts: every field, floats to REL."""
    g, f, got = json.loads(GOLDEN.read_text(encoding="utf-8"))["cases"], full()["forecasts"], raw_cases(root)
    if set(got) != set(g):
        return [f"case keys differ: {sorted(set(got) ^ set(g))[:5]}"]
    diffs = [f"{k}: population checksum" for k, v in got.items() if k.startswith("population|") and _canon(v) != g[k]["sha256"]]
    for k, v in got.items():
        if k.startswith("forecast|"):
            diffs += [f"{k}{d}" for d in _same(v, f[k])]
    return diffs


def matches_ns_base_2(root):
    """Runs in a CHILD process: the comparison holds ~170 forecasts, 6 populations and the full fixture, and the shadow
    tests later in this pytest process guard on the process's own VmRSS (CI 48896615682: 'memory' stops after this file
    left the shared process above shadow.MAX_RSS_MB)."""
    code = ("import json, sys; from sports.tests import test_new_sports_forecast_ns3_1211 as t; "
            "print(json.dumps(t.diffs_vs_ns_base_2(sys.argv[1])))")
    r = subprocess.run([sys.executable, "-c", code, str(root)], capture_output=True, text=True, timeout=600,
                       cwd=str(Path(__file__).resolve().parents[2]))
    assert r.returncode == 0, r.stderr[-2000:]
    diffs = json.loads(r.stdout.strip().splitlines()[-1])
    assert diffs == [], diffs[:20]


def test_ns_base_3_is_numerically_identical_to_ns_base_2_when_nothing_is_archived(root):
    assert fc.VERSION == "ns-base-3" and fc.ARTIFACT_SHA256 != proto.SUPERSEDED_ARTIFACT_SHA256
    assert sa.segments(root / fx.SPORT) == []
    matches_ns_base_2(root)


def test_tolerance_still_catches_a_real_change():
    f = full()["forecasts"]
    k = next(k for k, v in f.items() if v.get("status") == "ok")
    v = json.loads(json.dumps(f[k]))
    v["outcome_probs"]["over"] = v["outcome_probs"]["over"] * (1 + 1e-9)
    assert _same(v, f[k]) and not _same(json.loads(json.dumps(f[k])), f[k])
    # pmf: one trailing bin within TAIL passes; a bigger extra bin, or two extra bins, fail
    pm = [x for x in v["pmf"]]
    assert not _same(pm + [fc.TAIL / 2], pm, ".pmf")
    assert _same(pm + [fc.TAIL * 10], pm, ".pmf") and _same(pm + [0.0, 0.0], pm, ".pmf")


def test_ns_base_3_is_identical_after_archiving(root, tmp_path):
    arch = tmp_path / "arch"
    shutil.copytree(root, arch)
    d = arch / fx.SPORT
    n = 0
    while sa.rotate(d, "history", now=fx.NOW, max_rows=700, archive_imported=True)["status"] == "archived":
        n += 1
    assert n >= 3 and sa.verify(d) == []
    matches_ns_base_2(arch)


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
