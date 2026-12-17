"""Counts-1 independent regression tests. No downloads, market offers or writes."""

from copy import deepcopy
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from importlib.util import spec_from_file_location, module_from_spec

# Works standalone or as sports/tests/test_counts_1.py.
path = Path(__file__).with_name("counts_1.py")
if path.is_file():
    spec = spec_from_file_location("counts_1", path)
    counts = module_from_spec(spec)
    spec.loader.exec_module(counts)
else:
    from sports.new_sports import counts_1 as counts

CLOCK = "2026-12-20T12:00:00+00:00"
T = counts.sec(CLOCK)
D = counts.DY


def identifier(sport, n):
    return sport + ":" + counts.SOURCE[sport] + ":" + str(n)


def fixture(sport):
    rows = []
    size = 5 if sport == "valorant" else 4
    for game in range(10):
        t = T - (20 - game) * D
        for position in (1, 2):
            for p in range(4 * size):
                side = p // size
                event = identifier(sport, 500 + 2 * game + side // 2)
                player = identifier(sport, 100 + p)
                s = dict(kills=12 + p % 6, deaths=13 + p % 4, assists=6 + position)
                context = dict(completed=True)
                if sport == "valorant":
                    s.update(
                        adr=124.0 + p,
                        kast_pct=72,
                        first_kills=position,
                        first_deaths=1,
                        headshot_pct=31,
                        rating=1.08,
                        rounds=21,
                    )
                    context["agents"] = ["sage" if p % 3 == 0 else "neon"]
                else:
                    context.update(title_id=14, mode="Hardpoint" if position == 1 else "Search & Destroy")
                    s["damage"] = 1320.0
                    s.update(
                        dict(minutes=8, hill_time=34)
                        if position == 1
                        else dict(rounds=9, first_blood_count=1, first_death_count=1)
                    )
                rows.append(
                    dict(
                        sport=sport,
                        source=counts.SOURCE[sport],
                        event_id=event,
                        player_id=player,
                        scope="map" + str(position),
                        team=str(side),
                        opponent=str(side ^ 1),
                        start=counts.utc(t),
                        observed_at=counts.utc(t + 3600),
                        known_at=counts.utc(t + 3850),
                        _revision=str(len(rows)),
                        context=context,
                        stats=s,
                    )
                )
    return rows


def point(index, **kw):
    sp = index["sport"]
    params = dict(
        sport=sp,
        player_id=identifier(sp, 100),
        event_id=identifier(sp, 999),
        market="deaths",
        period="maps1_2",
        start=counts.utc(T + 3600),
        at=counts.utc(T + 5),
        title=14 if sp == "cod" else None,
    )
    params.update(kw)
    with patch.object(counts.time, "time", return_value=T + 6):
        return counts.candidate(index, **params)


def build(sp, rows=None, **kw):
    with patch.object(counts.time, "time", return_value=T + 1):
        return counts.build_index(
            sp, CLOCK, fixture(sp) if rows is None else rows, [identifier(sp, 100)], **kw
        )


class TestCounts(TestCase):
    def test_artifact_and_version(self):
        a = counts._artifact()
        self.assertEqual(a["protocol"], "46db7896c3812396479a4fdda2ec4f15973e6aee77589c9d290672c9bff7d9c3")
        for sp in ("cod", "valorant"):
            self.assertLess(
                counts.sec(a["sports"][sp]["last_start"]),
                counts.sec(a["sports"][sp]["training_end_exclusive"]),
            )
            self.assertLess(
                counts.sec(a["sports"][sp]["latest_source_observed"]), counts.sec(a["created_at"])
            )
        with patch.object(counts, "ARTIFACT_SHA", "0" * 64):
            with self.assertRaisesRegex(ValueError, "artifact"):
                build("cod")

    def test_roundtrip_no_decisions_or_prices(self):
        for sp in ("valorant", "cod"):
            idx = json.loads(json.dumps(build(sp), allow_nan=False))
            receipt = point(idx)
            self.assertGreater(receipt["mean"], 0)
            self.assertTrue(receipt["research_only"])
            self.assertEqual(receipt["version"], counts.TRIAL_ID)
            self.assertFalse(
                set(receipt).intersection({"side", "line", "units", "grade", "probability", "recommendation"})
            )
            self.assertEqual(receipt["history"], 20)
            self.assertGreater(counts.sec(receipt["issued_at"]), counts.sec(receipt["index_ready"]))
            for market in counts.TRIALS[sp]:
                self.assertIsNotNone(point(idx, market=market))
            for market in set(counts.MARKETS[sp]) - counts.TRIALS[sp]:
                self.assertIsNone(point(idx, market=market))
            self.assertIsNone(point(build(sp, replay=True)))

    def test_forbidden_quote_dates_players_and_periods(self):
        idx = build("cod")
        for bad in (
            dict(period="map1"),
            dict(period="maps1_3"),
            dict(sport="valorant"),
            dict(player_id=identifier("cod", 102)),
            dict(event_id=identifier("cod", 500)),
            dict(event_id="unbound"),
            dict(title=None),
            dict(title=15),
            dict(at=counts.utc(T - 1)),
            dict(at=counts.utc(T + 7)),
            dict(start=counts.utc(T + 6)),
            dict(at=None),
        ):
            self.assertIsNone(point(idx, **bad))
        self.assertIsNone(point(dict(idx, trial_id="different")))
        self.assertIsNone(point(dict(idx, artifact="different")))
        self.assertIsNone(point(dict(idx, as_of=counts.utc(T - 1900))))

    def test_rejects_future_import_or_source_missing(self):
        good = fixture("valorant")
        for fields in (
            dict(start=counts.utc(T - D + 1)),
            dict(start=counts.utc(T - D * 401)),
            dict(imported_at=counts.utc(T + 1)),
            dict(observed_at=counts.utc(T + 1)),
            dict(known_at=counts.utc(T + 1)),
            dict(known_at="2026-12-19"),
            dict(_revision=None),
            dict(source="breakingpoint"),
            dict(context={"completed": False}),
        ):
            changed = list(good)
            changed[-1] = dict(changed[-1], **fields)
            with self.assertRaises(ValueError):
                build("valorant", changed)
        with self.assertRaises(ValueError):
            build("valorant", good + [good[-1]])
        with self.assertRaises(ValueError):
            build("valorant", good[::-1])
        with self.assertRaises(ValueError):
            build("valorant", good, older=[good[0]])

    def test_personal_role_and_exact_revision_matter(self):
        raw = fixture("valorant")
        first = point(build("valorant", raw), market="kills")
        changed = deepcopy(raw)
        changed[-1]["_revision"] = "correction"
        second = point(build("valorant", changed), market="kills")
        self.assertNotEqual(first["source_sha"], second["source_sha"])
        self.assertEqual(first["mean"], second["mean"])
        for r in changed:
            if r["player_id"] == identifier("valorant", 100):
                r["stats"]["adr"] += 25
        role = point(build("valorant", changed), market="kills")
        self.assertNotEqual(role["mean"], second["mean"])

    def test_budgets_and_sparse_data(self):
        rows = fixture("cod")
        self.assertIsNone(point(build("cod", rows[:32])))
        with patch.object(counts, "MAX_POP", 12):
            with self.assertRaisesRegex(ValueError, "population limit"):
                build("cod", rows)
        with patch.object(counts, "MAX_PERSONAL", 4):
            with self.assertRaisesRegex(ValueError, "history size"):
                build("cod", rows)
        with self.assertRaises(TimeoutError):
            build("cod", rows, budget_s=-1)
