"""Owner 2026-12-17 "Dota is graded": the letters ordered on 2026-12-11 ended when a memory-only edit renamed the model. The running
version must keep the owner's order while its numbers are the approved ones, and lose it when they are not."""
import pytest
import hashlib
import json
import random
from datetime import datetime, timedelta, timezone

import dota_forecast_worker as worker
from dota_projection import History, training_examples
from dota_projection_fit import distribution, evaluate, predict_map
from gradecore import dota_policy as dp

APPROVED = "dota-lane-2+9338c51d5391"            # the version the owner's switch names on the live service
# digest of every number below, computed with the approved version's own files (commit c757b2997)
NUMBERS = "8ecb3dbb9887f548092301a6c7a48a61350cfa635defdc218a26f5f4baad1c7b"


def _numbers():
    h, base = hashlib.sha256(), datetime(2026, 3, 1, tzinfo=timezone.utc)

    def add(x):                                  # 6 significant digits: the same on every CPU's linear algebra
        def r(v):
            if hasattr(v, "tolist"):
                v = v.tolist()
            if isinstance(v, float):
                return float(f"{v:.6g}") if abs(v) > 1e-9 else 0.0
            if isinstance(v, dict):
                return {str(k): r(y) for k, y in v.items()}
            return [r(y) for y in v] if isinstance(v, (list, tuple)) else v if isinstance(v, (int, str, bool, type(None))) else str(v)
        h.update(json.dumps(r(x), sort_keys=True).encode())
    rnd = random.Random(3)

    def team(t):
        return [dict(player_id=t * 10 + role if rnd.random() > .06 else t * 10 + role + 5000, team_id=t, role=role, nickname=f"P{t}{role}",
                     kills=None if rnd.random() < .02 else rnd.randint(0, 16), assists=rnd.randint(0, 25), deaths=rnd.randint(0, 12),
                     gpm=rnd.randint(200, 900), xpm=None if rnd.random() < .03 else rnd.randint(200, 900), damage=rnd.randint(1000, 60000),
                     hero_id=rnd.randint(1, 120)) for role in range(1, 6)]
    games = []
    for s in range(80):
        a, b = rnd.sample(range(1, 9), 2)
        for m in (1, 2):
            t = base + timedelta(days=s, hours=m)
            games.append(dict(map_id=s * 10 + m, series_id=s, number=m, started_at=t.isoformat(), ended_at=(t + timedelta(minutes=50)).isoformat(),
                              observed_at=(t + timedelta(hours=5)).isoformat(), duration_seconds=rnd.randint(1300, 4200),
                              winner_team_id=rnd.choice([a, b]), players=team(a) + team(b)))
    art, scored, _ = evaluate(training_examples(games))
    hist = History(games)
    for _ in range(25):
        a, b = rnd.sample(range(1, 9), 2)
        mine, theirs = team(a), team(b)
        f = hist.features(rnd.choice(mine), mine, theirs, (base + timedelta(days=100)).isoformat())
        add(predict_map(art, f))
        d = distribution(art, f, scored, [1, 2], "kills", rnd.randint(3, 30) + .5)
        add({k: d[k] for k in ("p_over", "p_under", "p_push")})
    return h.hexdigest()


def test_the_running_model_gives_the_approved_models_numbers():
    assert _numbers() == NUMBERS


def test_the_owner_order_follows_the_same_model_and_nothing_else():
    env = {dp.OWNER_ENV: APPROVED}
    assert dp.owner_override(APPROVED, env)
    for new, old in dp.SAME_MODEL.items():
        assert old == APPROVED and dp.owner_override(new, env) and not dp.owner_override(new, {}) and not dp.owner_override(new, {dp.OWNER_ENV: "x"})
    assert not any(dp.owner_override(v, env) for v in ("dota-lane-2+000000000000", "dota-lane-3+f66c4a53a572", "", None))


def test_a_renamed_model_never_drops_the_letters_silently():
    """Fails when an engine edit renames the model. Same numbers (the test above still passes): add the new name to
    dota_policy.SAME_MODEL. Different numbers: it is a new model, and the owner decides about its letters."""
    assert dp.owner_override(worker.model_version(), {dp.OWNER_ENV: APPROVED}), worker.model_version()


def test_letters_come_back_for_the_running_version():
    g = dp.grade(.62, .38, 0.0, ["over", "under"], "prizepicks", worker.model_version(), env={dp.OWNER_ENV: APPROVED})
    assert g["letters"] and g["letter"] and g["chosen_side"] == "over" and g["override"] == "owner"
    assert not dp.grade(.62, .38, 0.0, ["over", "under"], "prizepicks", worker.model_version(), env={})["letters"]


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
