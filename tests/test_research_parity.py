"""The member research UI and the importer use the same units, samples and stat keys."""
from pathlib import Path
import json
import shutil
import subprocess

import pytest

from offer_contracts import research

NOW = 1800000000


@pytest.mark.parametrize("sport", ["cs2", "lol", "dota", "cod", "valorant"])
def test_only_rank_after_ten_distinct_maps(sport):
    c = research.Catalog(sport, NOW, "Fixture")
    # The fifth opponent has 18 appearances, but only nine maps.
    for athlete in range(2):
        for i, rate in enumerate((10, 15, 20, 25, 100)):
            for day in range(9 if i == 4 else 10):
                c.add(str(athlete), f"Player {athlete}", "A", f"T{i}", "", f"{day}-{i}", NOW-day-1, {"kills": rate})
    doc = c.finish()
    assert doc["min_games"] == 10 and doc["unit"] == "map"
    assert [r[0] for r in doc["defense"]] == ["T3", "T2", "T1", "T0"]
    assert all(r[3:6] == [20, 10, 17.5] for r in doc["defense"])
    assert all(r[7] == 49 for r in doc["players"])
    assert json.loads(research.pack(doc)) == doc
    with pytest.raises(ValueError):
        research.pack(dict(doc, min_games=5))
    with pytest.raises(ValueError):
        research.pack(dict(doc, unit="game", min_games=5))
    doc["defense"][0][4] = 9
    with pytest.raises(ValueError):
        research.pack(doc)


@pytest.mark.skipif(not shutil.which("node"), reason="Node unavailable")
def test_defense_join_and_threshold_javascript():
    script = Path(__file__).with_name("research_defense.test.js")
    subprocess.run([shutil.which("node"), str(script)], check=True, timeout=10)
